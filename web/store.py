#!/usr/bin/env python3
"""Bosun's history, kept in one SQLite database (#166, #187): the load of every job and of this host, so that History has a
job's line and graph after any restart, and all else Bosun keeps of what was done, so that a move to another host is this
file and the settings folder (~/.config/bosun). Python's standard library only. The server writes the load and History in
batches (Store); load.py and the server's samples give it what to keep, and go on from memory whatever becomes of it. Every
other writer (bosun through history.py, push.py, the server's own acts) writes a row or two at a time through Kept, and waits
WAIT seconds at most for another's lock.

  jobs      each run of a job: its queue and id (builds/7), its start and label, its line once it ended, and, for 30 days
            more, the buckets the line is made of (load.py), from which a running job goes on after a restart
  samples   each sample taken of it, at full rate: when, cores, bytes; for 30 days
  host      the host's samples, as JSON: at full rate for 7 days, then one an hour, the highest of it
  meta      what was done once: samples.jsonl, where the host's samples were before, read in, and the files of #187
  log       the watcher's log, a line a row, as it was written: "<ISO time> <name>: <words>"
  records   the watcher's records of what it did, by name: assigned-<n> (when the issue was assigned to the bot, as the
            watcher queued it), blocked-<n> (its open blockers), <label>-assigned-<n> and <label>-blocked-<n> of another
            tracker, <label>-<n>.enqueued, told-<pr>-<head>, uplift-<pr>-<head>; and push-subscriptions, push.py's
  builds    the log of each build that ended (bosun run-build puts it in at its end; while it runs it is a file), by its id,
            its start and its label, for as long as History holds the build
  finished  each finished job as its queue listed it, for History, which shows the newest BOSUN_KEEP of each queue: task-
            spooler forgets them when its server ends, and a fresh BOSUN_ROOT has none

What was in files before #187 is read in once into each database, as samples.jsonl was, said once, and the files are removed
(read_in): the watcher's records and log of BOSUN_ROOT/watch, the logs of the builds that ended in BOSUN_ROOT/logs, and
push-subscriptions.json of the settings folder.

task-spooler's ids begin again when its server does, after a reboot, so a run is its queue and id, its start and its label
together, never the id alone.

What is to be written waits in memory, and goes in as one batch, one transaction, every WRITE_EVERY seconds and as the
server ends: a crash costs that much at most. Where the database cannot be written (it is locked, the disk is full, the
folder is read-only) that is said once, and what waits is tried again, up to WAITING rows of each kind. A file that is
corrupt, or no database, is moved aside with its -wal and -shm, never removed, and a new one begun, with one line in the
log; so is one begun where the file was removed. One begun anew where there was one (bosun.db.made beside it says so) is
marked in meta (anew), as it has none of the watcher's records: the watcher's next pass records what is assigned and
queues none of it (bosun's watch). Kept follows the file at its path: one moved aside or removed is never written to. One that another Bosun has open is not touched: a lock beside it says so.
SQLite does not see damage inside a value, so each value read is looked at here: a row with one that cannot be read is left
out, said once, and costs itself alone.

Nothing kept is replaced by something with less in it. Where a run is in the database and, sampled anew as that could not be
read, in what waits too, the two are joined (fuller() and Loads.adopt), and until they are the one that waits is not written.
"""
import fcntl
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time

VERSION = 2          # of the schema, the file's user_version
WRITE_EVERY = 30     # seconds between two batches
WAITING = 100_000    # rows of a kind that wait at most for a database that cannot be written: more than a day of one job
BUSY = 2             # seconds to wait for a lock of another program's (a person's sqlite3)
WAIT = 5             # seconds a writer other than the server's batch waits for a lock; BOSUN_DB_WAIT sets another
THIN_EVERY = 3600    # seconds between two looks for what is past its time
SCHEMA = ('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)',
          'CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, job TEXT NOT NULL, start REAL NOT NULL, label TEXT NOT NULL, '
          'late REAL, ended REAL, buckets TEXT, line TEXT, UNIQUE (job, start, label))',
          'CREATE TABLE IF NOT EXISTS samples (job INTEGER NOT NULL, t REAL NOT NULL, cores REAL, mem INTEGER, '
          'PRIMARY KEY (job, t)) WITHOUT ROWID',
          'CREATE TABLE IF NOT EXISTS host (t INTEGER PRIMARY KEY, data TEXT NOT NULL, thin INTEGER NOT NULL DEFAULT 0)',
          'CREATE TABLE IF NOT EXISTS log (n INTEGER PRIMARY KEY AUTOINCREMENT, line TEXT NOT NULL)',
          'CREATE TABLE IF NOT EXISTS records (key TEXT PRIMARY KEY, value TEXT NOT NULL)',
          'CREATE TABLE IF NOT EXISTS builds (id INTEGER NOT NULL, start REAL NOT NULL, label TEXT NOT NULL, ended REAL NOT NULL, '
          'log BLOB NOT NULL, PRIMARY KEY (id, start, label))',
          'CREATE TABLE IF NOT EXISTS finished (queue TEXT NOT NULL, id INTEGER NOT NULL, start REAL NOT NULL, label TEXT NOT NULL, '
          'ended REAL, data TEXT NOT NULL, PRIMARY KEY (queue, id, start, label))')
TABLES = {q.replace('IF NOT EXISTS ', '') for q in SCHEMA}
KEEP = int(os.environ.get('BOSUN_KEEP', '50') or 50)   # the finished jobs of each queue History holds, as bosun's


def days(name, default):
    """A setting of how long something is kept, in days; the default where it is not a number above 0."""
    try:
        v = float(os.environ.get(name) or '')
    except ValueError:
        return default
    return v if 0 < v <= 36500 else default


def dumps(x):
    return json.dumps(x, separators=(',', ':'))


# What is read is looked at before it is used: a damaged value is NULL where it is no UTF-8 (text), else of any kind.
def text(b):
    try:
        return b.decode()
    except UnicodeDecodeError:
        return None


def loads(s):
    """What a value's JSON holds; None where it is none."""
    try:
        return json.loads(s) if isinstance(s, str) else None
    except (ValueError, RecursionError):
        return None


def number(x, most=1e18):
    return type(x) in (int, float) and math.isfinite(x) and abs(x) <= most


def is_time(x):
    return number(x, 1e12) and x >= 0


def buckets_of(s):
    """A run's buckets from their JSON; None where that cannot be read or has none."""
    x = loads(s)
    return x if isinstance(x, list) and x and all(
        isinstance(b, list) and len(b) == 6 and is_time(b[0]) and is_time(b[1]) and all(number(v, 1e12) and v >= 0 for v in b[2:4]) and
        (b[3] == 0 or b[3] >= 1e-6) and number(b[4]) and b[4] >= 0 and isinstance(b[5], bool) for b in x) else None


def line_of(s):
    """A run's line from its JSON; None where that cannot be read or has none."""
    x = loads(s)
    return x if isinstance(x, list) and x and all(
        isinstance(p, list) and len(p) == 3 and is_time(p[0]) and all(v is None or number(v) and v >= 0 for v in p[1:]) and
        (p[2] is not None or p[1] is None) for p in x) else None


def from_line(line):
    """The buckets a line was drawn from, as near as it says: for a run whose own are past their time."""
    out, start, gap = [], None, False
    for t, cores, mem in line:
        if mem is None:
            start, gap = None, bool(out)
        elif cores is None or start is None:
            out.append([t, t, 0, 0, mem, gap])
            start, gap = t, False
        else:
            secs = max(0, t - start)
            out.append([start, t, cores * secs if secs >= 1e-6 else 0, secs if secs >= 1e-6 else 0, mem, False])
            start = t
    return out


def span(buckets, line):
    """When what is kept of a run begins and ends; None where nothing is."""
    ts = [t for b in buckets or () for t in b[:2]] or [p[0] for p in line or () if p[2] is not None]
    return (ts[0], ts[-1]) if ts else None


def sample_of(line):
    """A sample of the host from its line of JSON: its time, and figures, or figures by name. None where it is none."""
    s = loads(line)
    ok = isinstance(s, dict) and is_time(s.get('t')) and all(
        number(v) or isinstance(v, dict) and all(number(n) for n in v.values()) for v in s.values())
    return s if ok else None


def merged(rows):
    """The samples of an hour as one, at the last one's time: the highest of each figure, but of the memory available the
    lowest, and of what only counts up, or does not change, the last."""
    out = dict(rows[-1])
    for k in {k for s in rows for k in s} - {'t', 'pswpin', 'pswpout', 'mem_total', 'swap_total'}:
        vs = [s[k] for s in rows if s.get(k) is not None]
        if vs and all(isinstance(v, dict) for v in vs):   # the slots and the uses, each by its name
            out[k] = {q: max(v[q] for v in vs if q in v) for q in sorted({q for v in vs for q in v})}
        elif vs and all(isinstance(v, (int, float)) for v in vs):
            out[k] = min(vs) if k == 'mem_available' else max(vs)
    return out


class Corrupt(sqlite3.DatabaseError):
    """The file's own check found it broken."""


def is_corrupt(e):
    """Whether an error says that the file is broken or no database, and not that it is locked, full or out of reach."""
    code = getattr(e, 'sqlite_errorcode', None)
    return isinstance(e, (Corrupt, UnicodeDecodeError)) or (code & 0xff in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB) if code is not None else False)


def default_path():
    """Where the database is: BOSUN_DB; else, for a trial with a root or a state of its own, bosun.db there (the server's
    state folder, BOSUN_WEB_STATE or BOSUN_ROOT/web); else ~/.local/state/bosun/bosun.db, outside /var/tmp, which is cleaned."""
    e = os.environ
    state = e.get('BOSUN_WEB_STATE') or (e.get('BOSUN_ROOT') or '/var/tmp/bosun') + '/web'
    return os.path.abspath(os.path.expanduser(e.get('BOSUN_DB') or (
        state + '/bosun.db' if e.get('BOSUN_ROOT') or e.get('BOSUN_WEB_STATE') else '~/.local/state/bosun/bosun.db')))


def default_root():
    return os.environ.get('BOSUN_ROOT') or '/var/tmp/bosun'


def default_config():
    return os.environ.get('BOSUN_CONFIG') or os.path.expanduser('~/.config/bosun')


# The watcher's records, by the names their files had in BOSUN_ROOT/watch (bosun's state_of, tracked, watch_issues).
RECORD_RE = re.compile(r'(?:[A-Za-z0-9._-]+-)?(?:assigned|blocked)-\d+|[A-Za-z0-9._-]+-\d+\.enqueued|(?:told|uplift)-\d+-[0-9a-f]+')
BUILD_LOG_RE = re.compile(r'b(\d{1,9})\.log')
SUBSCRIPTIONS = 'push-subscriptions'   # push.py's record


def _read(path, mode='r'):
    with open(path, mode, **({} if 'b' in mode else {'encoding': 'utf-8', 'errors': 'replace'})) as f:
        return f.read()


def _listed(d, said):
    """The names in folder d; none where there is no such folder, or it cannot be read, which is said."""
    try:
        return os.listdir(d) if os.path.isdir(d) else []
    except OSError as e:
        said.append(f'not {d}: {e.strerror or e}; it is left as it is')
        return []


def _each(path, said, mode='r'):
    """The text of a file read in, or None where it cannot be read: said, and left as it is (#187 f2). One removed since
    the folder was listed (bosun's prune_logs) is gone, and nothing is said of it."""
    try:
        return _read(path, mode), os.stat(path).st_mtime
    except FileNotFoundError:
        return None, None
    except (OSError, UnicodeDecodeError) as e:
        said.append(f'not {path}: {getattr(e, "strerror", None) or e}; it is left as it is')
        return None, None


def read_in(db, root=None, config=None):
    """Read in, once into each database, what Bosun kept in files before #187: of root, the watcher's records and log
    (root/watch) and the logs of the builds that ended (root/logs; one that runs has its mark .b<id>.start or .b<id>.waiting
    beside it, and is put in by bosun run-build at its end); of config, push-subscriptions.json. In the transaction the
    caller holds, with the marks in meta that each was done. Gives (what was read in, in words; the files to remove once
    the transaction is written). Each file is read on its own: one that cannot be read is said, left as it is, and not
    asked again, and the rest is read in."""
    done = {k for k, in db.execute("SELECT key FROM meta WHERE key IN ('watch', 'logs', 'push-subscriptions.json')")}
    said, gone, now = [], [], int(time.time())
    if root is not None and 'watch' not in done:
        w = os.path.join(root, 'watch')
        names = sorted(_listed(w, said))
        recs = []
        for name in names:
            p = os.path.join(w, name)
            if not RECORD_RE.fullmatch(name) or not os.path.isfile(p):
                continue
            text, _ = _each(p, said)
            if text is not None:
                db.execute('INSERT OR REPLACE INTO records VALUES (?, ?)', (name, text.rstrip('\n')))
                recs.append(name)
                gone.append(p)
        lines = []
        if 'watch.log' in names:
            text, _ = _each(os.path.join(w, 'watch.log'), said)
            if text is not None:
                lines = text.splitlines()
                gone.append(os.path.join(w, 'watch.log'))
        db.executemany('INSERT INTO log (line) VALUES (?)', [(x,) for x in lines if x.strip()])
        db.execute("INSERT INTO meta VALUES ('watch', ?)",
                   (f'read in from {w}: {len(recs)} records, {len(lines)} lines of the log, at {now}',))
        if recs or lines:
            said.insert(0, f"{len(recs)} records of the watcher and {len(lines)} lines of its log from {w}")
    if root is not None and 'logs' not in done:
        d = os.path.join(root, 'logs')
        names = set(_listed(d, said))
        n = 0
        for name in sorted(names):
            m = BUILD_LOG_RE.fullmatch(name)
            p = os.path.join(d, name)
            if not m or f'.b{m.group(1)}.start' in names or f'.b{m.group(1)}.waiting' in names or not os.path.isfile(p):
                continue
            data, t = _each(p, said, 'rb')
            if data is None:
                continue
            db.execute('INSERT OR REPLACE INTO builds VALUES (?, ?, ?, ?, ?)', (int(m.group(1)), t, '', t, data))
            gone.append(p)
            n += 1
        db.execute("INSERT INTO meta VALUES ('logs', ?)", (f'read in from {d}: {n} logs of builds, at {now}',))
        if n:
            said.append(f'{n} logs of builds that ended from {d}')
    if config is not None and 'push-subscriptions.json' not in done:
        p = os.path.join(config, 'push-subscriptions.json')
        how = 'none there'
        if os.path.exists(p):
            try:
                d = json.loads(_read(p))
                if not isinstance(d, dict) or not isinstance(d.get('subscriptions'), list):
                    raise ValueError
                db.execute('INSERT OR REPLACE INTO records VALUES (?, ?)', (SUBSCRIPTIONS, dumps(d)))
                gone += [p, os.path.join(config, 'push-subscriptions.lock')]
                how = f"{len(d['subscriptions'])} subscriptions"
                said.append(f'the push subscriptions from {p}')
            except (OSError, ValueError, RecursionError):
                how = 'it cannot be read, and is left as it is'
                said.append(f'not {p}: it cannot be read, and is left as it is')
        db.execute("INSERT INTO meta VALUES ('push-subscriptions.json', ?)", (f'read in: {how}, at {now}',))
    return said, gone


MADE = '.made'   # beside the database, once one was made there: one begun anew where it is lost the watcher's records


def anew(db, path, had):
    """Mark a database begun anew where there was one before (the server moved a corrupt file aside, or the file was
    removed): it has none of the watcher's records, so the watcher's next pass records what is assigned and queues none of
    it (bosun's watch, #187 f1). A first database, with no mark beside it, or one whose records were read in, is not."""
    if had or not os.path.exists(path + MADE):
        return False
    if db.execute('SELECT 1 FROM records WHERE key != ? LIMIT 1', (SUBSCRIPTIONS,)).fetchone():
        return False
    db.execute("INSERT OR REPLACE INTO meta VALUES ('anew', ?)",
               (f"begun anew at {time.strftime('%Y-%m-%d %H:%M', time.localtime())}, as the one before was lost",))
    return True


def made(path):
    """The mark beside the database that one was made there; one that cannot be made is passed over."""
    if not os.path.exists(path + MADE):
        try:
            os.close(os.open(path + MADE, os.O_CREAT | os.O_WRONLY, 0o600))
        except OSError:
            pass


def tables(db):
    return db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]


def remove(paths):
    for p in paths:
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
        except OSError as e:
            print(f'bosun: {p} was read in, and cannot be removed: {e}', file=sys.stderr)


class Store:
    def __init__(self, path, jsonl=None, load_days=30, host_days=7, say=lambda s: print(s, file=sys.stderr), root=None,
                 config=None, keep=KEEP):
        self.path, self.jsonl, self.load_days, self.host_days, self.say = path, jsonl, load_days, host_days, say
        self.root, self.config, self.keep = root, config, keep   # what is read in once (read_in); History's rows a queue
        self.db, self.inode = None, None
        self.lock = threading.RLock()     # the connection's: held while it is read or written
        self.held, self.closed = None, False   # the lock file, which says that this Bosun writes
        self.told = None                  # the trouble said last, until a batch is written again
        self.thinned = 0
        self.fresh = False                # whether it was opened and unfinished() is still to be taken
        self.unread = False               # whether it was said that a row cannot be read
        self.waits = threading.Lock()     # of what is to be written, below: never held for long
        self.jobs = {}                    # (job, run) -> the newest of it: {'late', 'buckets', 'line', 'ended'}
        self.samples = []                 # ((job, run), when, cores, bytes)
        self.host_rows = []
        self.done = {}                    # (queue, id, start, label) -> (ended, the job as its queue listed it)
        self.asided = False               # a corrupt file was moved aside, which was said, and a new one is to be begun

    # ---- the file ----
    def open(self):
        """Open the database, made where there is none: whether it is open. Else why not is said, once."""
        with self.lock:
            if self.db is not None or self.closed:
                return self.db is not None
            try:
                os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
                if not self._hold():
                    self._say(f'another Bosun writes {self.path}; this one keeps its load in memory alone')
                    return False
                for again in (False, True):
                    try:
                        self._connect()
                        break
                    except (sqlite3.Error, UnicodeDecodeError) as e:   # SQLite's words on a damaged file may be no UTF-8
                        if again or not is_corrupt(e):
                            raise
                        self._aside(e)
            except Exception as e:
                self._drop()
                self._say(f'{self.path}: {e}; the load is kept in memory alone until it can be written')
                return False
            except BaseException:
                self._drop()
                self._let_go()
                raise
            return True

    def _hold(self):
        """Whether this Bosun has the lock file, which one server at a time does. It is a file of its own, as a lock on the
        database itself would be in the way of SQLite's."""
        if self.held is None:
            fd = os.open(self.path + '.lock', os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                return False
            except OSError:
                os.close(fd)
                raise
            self.held = fd
        return True

    def _let_go(self):
        if self.held is not None:
            os.close(self.held)
            self.held = None

    def _connect(self):
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)   # for its user alone; the -wal and -shm are as it is
        st = os.fstat(fd)
        os.close(fd)
        db = self.db = sqlite3.connect(self.path, timeout=BUSY, isolation_level=None, check_same_thread=False)
        db.text_factory = text
        self.inode = (st.st_dev, st.st_ino)
        found = db.execute('PRAGMA quick_check(1)').fetchone()[0]
        if found != 'ok':
            raise Corrupt((found or 'its check failed').replace('\n', ' '))
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version > VERSION:
            raise sqlite3.NotSupportedError(f'it is of a later Bosun (schema {version})')
        db.execute('PRAGMA journal_mode = WAL')
        db.execute('PRAGMA synchronous = NORMAL')   # of a power cut, a batch may be lost, and the file is whole
        db.execute('BEGIN IMMEDIATE')
        had = tables(db)
        for q in SCHEMA:
            db.execute(q)
        there = {q for q, in db.execute("SELECT sql FROM sqlite_master WHERE type = 'table'")}
        if not TABLES <= there:   # a name in the schema is a value too
            raise Corrupt('its tables are damaged') if version else sqlite3.NotSupportedError("it is not Bosun's")
        gone = self._read_in(db)
        said, more = read_in(db, self.root, self.config)
        lost = anew(db, self.path, had)
        db.execute(f'PRAGMA user_version = {VERSION}')
        db.execute('COMMIT')
        made(self.path)
        remove(gone + more)
        self.fresh, asided, self.asided = True, self.asided, False
        if lost and not asided:   # after a file moved aside, that line says it
            self.say(f"bosun web: {self.path} is begun anew: the watcher's next pass records what is assigned, and queues none of it")
        if not st.st_size and not self.told:
            self.say(f'bosun web: the load is kept in {self.path}, a new database')
        if said:
            self.say(f"bosun web: read into {self.path}: {'; '.join(said)}; the files read in are removed")

    def _read_in(self, db):
        """Read samples.jsonl in, once into each database: its rows and that it was done are one transaction, so a crash half way leaves none of
        it. The file is removed once that is written (#187), and so is one a database has read in before: what to remove."""
        if self.jsonl is None:
            return []
        if db.execute("SELECT 1 FROM meta WHERE key = 'samples.jsonl'").fetchone():
            return [self.jsonl] if os.path.exists(self.jsonl) else []
        try:
            rows = [(int(s['t']), dumps(s)) for s in self.file()]
        except OSError as e:   # asked again at the next start
            self.say(f'bosun web: {e}; its samples are not read in')
            return []
        db.executemany('INSERT OR IGNORE INTO host (t, data) VALUES (?, ?)', rows)
        db.execute("INSERT INTO meta VALUES ('samples.jsonl', ?)", (f'read in, {len(rows)} samples, at {int(time.time())}',))
        return [self.jsonl] if os.path.exists(self.jsonl) else []

    def file(self, since=0):
        """The samples of samples.jsonl; none where there is no such file."""
        try:
            with open(self.jsonl or os.devnull, encoding='utf-8', errors='replace') as f:
                return [s for s in map(sample_of, f) if s and s['t'] >= since]
        except FileNotFoundError:
            return []

    def _aside(self, e):
        """Move a corrupt file away, with its -wal and -shm: those first, so that a new database never finds them."""
        to = f"{self.path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
        n = 1
        while any(os.path.exists(f'{to}{x}') for x in ('', '-wal', '-shm')):
            to, n = f"{to.split('~')[0]}~{n}", n + 1
        try:
            for x in ('-wal', '-shm', ''):
                try:
                    os.rename(self.path + x, to + x)
                except FileNotFoundError:
                    pass
        finally:
            self._drop()   # after they are moved: SQLite removes the -wal as it closes
        self.told, self.asided = None, True
        self._say(f'{self.path} is corrupt ({e}); it is moved to {to}, and a new one is begun')

    def _drop(self):
        """Close the connection; a batch half written is undone."""
        db, self.db = self.db, None
        if db is not None:
            try:
                db.close()
            except sqlite3.Error:
                pass

    def close(self):
        with self.lock:
            self.closed = True
            self._drop()
            self._let_go()

    def _say(self, text):
        """Say a trouble in the log once, until it is over."""
        if self.told is None:
            self.told = text
            self.say(f'bosun web: {text}')

    def _do(self, act, default):
        """What act gives of the database; the default where it is not open or fails, which is said. Whatever it fails of, no
        transaction of it is left open."""
        with self.lock:
            if self.db is None:
                return default
            try:
                return act(self.db)
            except Exception as e:
                try:
                    if is_corrupt(e):
                        self._aside(e)
                    else:
                        if self.db.in_transaction:
                            self.db.execute('ROLLBACK')
                        self._say(f'{self.path}: {type(e).__name__}: {e}; the load is kept in memory until it can be written')
                except Exception as e2:
                    self._drop()
                    self._say(f'{self.path}: {e}; {e2}')
                return default
            except BaseException:   # the server ends
                self._drop()
                raise

    def _left_out(self, what):
        """Say once that rows cannot be read."""
        if not self.unread:
            self.unread = True
            self.say(f'bosun web: {self.path}: {what} cannot be read; it is left out, and any other like it')

    # ---- what is to be written ----
    def job(self, job, run, late, buckets, samples, line=None, ended=None):
        """Keep a job's buckets as they are now, with its samples since the last time; and once it ended, its line and when."""
        with self.waits:
            self.jobs.pop((job, run), None)
            self.jobs[(job, run)] = {'late': late, 'buckets': buckets, 'line': line, 'ended': ended}
            self.samples += [((job, run), *s) for s in samples]

    def host(self, s):
        with self.waits:
            self.host_rows.append(s)

    def finished(self, queue, job):
        """Keep a finished job for History, as its queue listed it, with its start and end (server.read_queue)."""
        with self.waits:
            self.done[(queue, job['id'], job.get('start') or 0, job.get('label') or '')] = (job.get('end'), dumps(job))

    def flush(self):
        """Write what waits, as one transaction: whether that is done. What could not be written waits on."""
        with self.lock:
            if self.db is not None and not self._there():
                self._drop()
                self._say(f'{self.path} is gone; a new one is begun')
            with self.waits:
                jobs, samples, hosts, done_ = dict(self.jobs), list(self.samples), list(self.host_rows), dict(self.done)

            left = {}

            def write(db):
                if jobs or samples or hosts or done_:
                    db.execute('BEGIN IMMEDIATE')
                    left.update(self._fuller(db, jobs))
                    self._write(db, {k: p for k, p in jobs.items() if k not in left}, samples, hosts)
                    self._write_done(db, done_)
                    db.execute('COMMIT')
                return True
            done = self._do(write, False)
            with self.waits:
                if done:
                    for k, v in jobs.items():
                        if k not in left and self.jobs.get(k) is v:
                            del self.jobs[k]
                    del self.samples[:len(samples)], self.host_rows[:len(hosts)]
                    for k, v in done_.items():
                        if self.done.get(k) is v:
                            del self.done[k]
                else:   # the oldest go
                    del self.samples[:-WAITING], self.host_rows[:-WAITING]
                    for k in list(self.done)[:-WAITING]:
                        del self.done[k]
                    for k in list(self.jobs)[:-WAITING]:
                        del self.jobs[k]
            if done:
                self.told = None
                if not 0 <= time.time() - self.thinned < THIN_EVERY:
                    self.thinned = time.time()
                    self.thin(self.thinned)
            return done

    def _there(self):
        try:
            st = os.stat(self.path)
        except OSError:
            return False
        return (st.st_dev, st.st_ino) == self.inode

    def _fuller(self, db, jobs):
        """Of the runs that wait, what the database has of each that they have not: {(job, run): (late, buckets)}."""
        out = {}
        for (job, run), p in jobs.items():
            row = db.execute('SELECT late, buckets, line FROM jobs WHERE job = ? AND start = ? AND label = ?', (job, *run)).fetchone()
            kept = row and self._buckets(*row)
            has, had = span(p['buckets'], p['line']), span(kept, None)
            if had and not (has and has[0] <= had[0] and has[1] >= had[1]):
                out[(job, run)] = (row[0] if is_time(row[0]) else None, kept)
        return out

    @staticmethod
    def _buckets(late, buckets, line):
        """The buckets of a row, else those its line says; None where neither can be read."""
        return buckets_of(buckets) or from_line(line_of(line) or ()) or None

    def fuller(self):
        """What the database has of the runs that wait and they have not, as unfinished() gives it: it is to be joined to
        them (Loads.adopt) before they are written."""
        with self.waits:
            jobs = dict(self.jobs)
        return [(job, run, *had) for (job, run), had in self._do(lambda db: self._fuller(db, jobs), {}).items()]

    def waiting(self, job, run):
        """What waits to be written of a run that ended: (late, buckets); None where nothing does."""
        with self.waits:
            p = self.jobs.get((job, run))
            return (p['late'], p['buckets'] or from_line(p['line'])) if p and p['line'] is not None else None

    def _write(self, db, jobs, samples, hosts):
        db.executemany('INSERT INTO jobs (job, start, label, late, ended, buckets, line) VALUES (?, ?, ?, ?, ?, ?, ?) '
                       'ON CONFLICT (job, start, label) DO UPDATE SET late = excluded.late, ended = excluded.ended, '
                       'buckets = excluded.buckets, line = excluded.line',
                       [(job, *run, p['late'], p['ended'], dumps(p['buckets']), dumps(p['line']) if p['line'] is not None else None)
                        for (job, run), p in jobs.items()])
        ids = {}
        for key in {s[0] for s in samples}:
            row = db.execute('SELECT id FROM jobs WHERE job = ? AND start = ? AND label = ?', (key[0], *key[1])).fetchone()
            ids[key] = row and row[0]
        db.executemany('INSERT OR IGNORE INTO samples VALUES (?, ?, ?, ?)', [(ids[k], *s) for k, *s in samples if ids[k] is not None])
        db.executemany('INSERT OR REPLACE INTO host (t, data) VALUES (?, ?)', [(int(s['t']), dumps(s)) for s in hosts])

    def _write_done(self, db, done_):
        """History's rows, and of each queue the newest keep of them alone, by their end."""
        if not done_:
            return
        db.executemany('INSERT OR REPLACE INTO finished VALUES (?, ?, ?, ?, ?, ?)',
                       [(*k, ended, data) for k, (ended, data) in done_.items()])
        for q in {k[0] for k in done_}:
            db.execute('DELETE FROM finished WHERE queue = ? AND rowid NOT IN (SELECT rowid FROM finished WHERE queue = ? '
                       'ORDER BY ended DESC, id DESC LIMIT ?)', (q, q, self.keep))

    # ---- what is read back ----
    def unfinished(self):
        """The runs with no line yet, the oldest first: (job, run, late, buckets); None where the database did not answer."""
        rows = self._do(lambda db: db.execute(
            'SELECT job, start, label, late, buckets FROM jobs WHERE line IS NULL AND buckets IS NOT NULL').fetchall(), None)
        if rows is None:
            return None
        out = []
        for job, start, label, late, b in rows:
            b = buckets_of(b)
            if b and isinstance(job, str) and re.fullmatch(r'[a-z]+/[0-9]{1,9}', job) and is_time(start) and isinstance(label, str):
                out.append((job, (start, label), late if is_time(late) else None, b))
            else:
                self._left_out('the row of a job')
        return sorted(out, key=lambda r: r[1])

    def find(self, job, run):
        """The (late, buckets) kept of a run, whether it was taken to have ended or not; None where there is none."""
        with self.waits:
            p = self.jobs.get((job, run))
            if p:
                return p['late'], p['buckets']
        row = self._do(lambda db: db.execute('SELECT late, buckets, line FROM jobs WHERE job = ? AND start = ? AND label = ?',
                                             (job, *run)).fetchone(), None)
        b = row and self._buckets(*row)
        return (row[0] if is_time(row[0]) else None, b) if b else None

    def runs(self, job):
        """Every run kept of a queue's id: (start, label, when it ended, its line: None where it has none yet, [] where it
        cannot be read); and whether that is all, which it is not where the database did not answer. What waits is looked at
        first: a batch written meanwhile is then in the database."""
        with self.waits:
            wait = {run: (*run, p['ended'], p['line']) for (j, run), p in self.jobs.items() if j == job}
        rows = self._do(lambda db: db.execute('SELECT start, label, ended, line, line IS NULL, CASE WHEN line IS NULL THEN buckets END '
                                              'FROM jobs WHERE job = ?', (job,)).fetchall(), None)
        out = {}
        for start, label, ended, line, open_, b in rows or ():
            if is_time(start) and isinstance(label, str):
                ok = buckets_of(b) if open_ else line_of(line)
                if not ok:
                    self._left_out(f'the load of {job}')
                out[(start, label)] = (start, label, ended if is_time(ended) else None, [] if not ok else None if open_ else ok)
        return list({**out, **wait}.values()), rows is not None

    def hosts(self, since):
        """The host's samples from a time on, the oldest first."""
        return self._hosts(self._do(lambda db: db.execute('SELECT t, data FROM host WHERE t >= ? ORDER BY t', (since,)).fetchall(), []))

    def _hosts(self, rows):
        out = []
        for t, data in rows:
            s = sample_of(data)
            if s and int(s['t']) == t:
                out.append(s)
            else:
                self._left_out('a sample of the host')
        return out

    # ---- what is past its time ----
    def thin(self, now):
        """Drop the samples of a job past load_days, and the buckets of one that ended before; make the host's of each whole
        hour past host_days one."""
        old, hour = now - self.load_days * 86400, int((now - self.host_days * 86400) // 3600 * 3600)

        def jobs(db):
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM samples WHERE t < ? AND job IN (SELECT id FROM jobs WHERE start < ?)', (old, old))
            db.execute('UPDATE jobs SET buckets = NULL WHERE line IS NOT NULL AND ended < ? AND buckets IS NOT NULL', (old,))
            db.execute('COMMIT')

        def host(db):
            db.execute('BEGIN IMMEDIATE')
            for h in sorted({t // 3600 * 3600 for t, in db.execute('SELECT t FROM host WHERE t < ? AND thin = 0', (hour,))}):
                rows = self._hosts(db.execute('SELECT t, data FROM host WHERE t >= ? AND t < ? ORDER BY t', (h, h + 3600)).fetchall())
                db.execute('DELETE FROM host WHERE t >= ? AND t < ?', (h, h + 3600))   # those that cannot be read go here
                if rows:
                    one = merged(rows)
                    db.execute('INSERT INTO host VALUES (?, ?, 1)', (int(one['t']), dumps(one)))
            db.execute('COMMIT')
        def builds(db):   # the logs of the builds that History holds, the newest keep
            db.execute('DELETE FROM builds WHERE rowid NOT IN (SELECT rowid FROM builds ORDER BY ended DESC LIMIT ?)', (self.keep,))
        self._do(jobs, None)   # each a transaction of its own: one that fails is not in the way of the other
        self._do(host, None)
        self._do(builds, None)


# ---- every writer but the server's batch ----

class Unavailable(Exception):
    """The database cannot be read or written now: why, in words that name the file."""


class Kept:
    """The database for every program but the server's batch: bosun through history.py, push.py, the server's reads and
    its own acts. A row or two at a time, each act a transaction of its own, waiting WAIT seconds for another's lock. It
    makes the database where there is none, and reads in once what root and config held before (read_in), but never
    moves a file aside: a file that is corrupt, of a later Bosun, or that cannot be read or written is Unavailable, which
    its caller says, and the server's Store deals with. Its connection is opened at the first act and kept."""

    def __init__(self, path=None, root=None, config=None, say=lambda s: print(s, file=sys.stderr), wait=None):
        self.path = path or default_path()
        self.root, self.config, self.say = root, config, say
        self.wait = wait if wait is not None else days('BOSUN_DB_WAIT', WAIT)
        self.db, self.inode = None, None
        self.opens = 0   # how many times it was opened: a reader that counts on its file reads anew where this changed
        self.lock = threading.RLock()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        with self.lock:
            db, self.db = self.db, None
            if db is not None:
                try:
                    db.close()
                except sqlite3.Error:
                    pass

    def _moved(self):
        """Whether the file it has open is no longer the one at its path: moved aside by the server's Store, or removed."""
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return True
        return (st.st_dev, st.st_ino) != self.inode

    def _open(self):
        if self.db is not None:
            if not self._moved():
                return self.db
            self.close()   # what it writes goes to the file at its path, never to one moved aside (#187 f1, f5)
        if not os.path.exists(self.path):
            os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))   # for its user alone
        db = sqlite3.connect(self.path, timeout=self.wait, isolation_level=None, check_same_thread=False)
        try:
            db.text_factory = text
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version > VERSION:
                raise sqlite3.NotSupportedError(f'it is of a later Bosun (schema {version})')
            sources = ({'watch', 'logs'} if self.root is not None else set()) | \
                ({'push-subscriptions.json'} if self.config is not None else set())
            todo = version < VERSION or bool(sources - {k for k, in db.execute(
                "SELECT key FROM meta WHERE key IN ('watch', 'logs', 'push-subscriptions.json')")})
            if todo:
                if version < VERSION:
                    db.execute('PRAGMA journal_mode = WAL')
                db.execute('BEGIN IMMEDIATE')
                had = tables(db)
                for q in SCHEMA:
                    db.execute(q)
                if not TABLES <= {q for q, in db.execute("SELECT sql FROM sqlite_master WHERE type = 'table'")}:
                    raise sqlite3.NotSupportedError("its tables are not Bosun's")
                said, gone = read_in(db, self.root, self.config)
                lost = anew(db, self.path, had)
                if version < VERSION:
                    db.execute(f'PRAGMA user_version = {VERSION}')
                db.execute('COMMIT')
                remove(gone)
                if said:
                    self.say(f"bosun: read into {self.path}: {'; '.join(said)}; the files read in are removed")
                if lost:
                    self.say(f"bosun: {self.path} is begun anew: the watcher's next pass records what is assigned, and queues none of it")
            db.execute('PRAGMA synchronous = NORMAL')
            st = os.stat(self.path)
        except BaseException:
            db.close()
            raise
        made(self.path)
        self.db, self.inode = db, (st.st_dev, st.st_ino)
        self.opens += 1
        return db

    def run(self, act):
        """What act gives of the database, opened where it is not; Unavailable where it cannot be read or written."""
        with self.lock:
            try:
                return act(self._open())
            except (sqlite3.Error, OSError, UnicodeDecodeError) as e:
                self.close()   # a transaction half done is undone
                raise Unavailable(f'{self.path}: {e}') from None

    def transaction(self, act):
        """act(db) in one transaction of its own, which is written where it returns, and undone where it raises."""
        def go(db):
            db.execute('BEGIN IMMEDIATE')
            try:
                out = act(db)
            except BaseException:
                db.execute('ROLLBACK')
                raise
            db.execute('COMMIT')
            return out
        return self.run(go)

    # the watcher's log
    def append(self, line):
        self.run(lambda db: db.execute('INSERT INTO log (line) VALUES (?)', (line,)))

    def since(self, n=0):
        """The lines of the log after the n-th: [(n, line)], the oldest first."""
        return self.run(lambda db: db.execute('SELECT n, line FROM log WHERE n > ? ORDER BY n', (n,)).fetchall())

    def lines(self, having=None):
        """The log's lines, the oldest first; with having, those that hold it alone, as the database finds them."""
        if having is None:
            return [x if isinstance(x, str) else '' for _, x in self.since()]
        return [x for x, in self.run(lambda db: db.execute(
            'SELECT line FROM log WHERE instr(line, ?) > 0 ORDER BY n', (having,)).fetchall()) if isinstance(x, str)]

    # a database begun anew where one was lost (anew)
    def anew(self):
        """Why the database was begun anew, until the watcher has recorded what is assigned (anew_done); else None."""
        row = self.run(lambda db: db.execute("SELECT value FROM meta WHERE key = 'anew'").fetchone())
        return (row[0] if isinstance(row[0], str) else 'begun anew') if row else None

    def anew_done(self):
        self.run(lambda db: db.execute("DELETE FROM meta WHERE key = 'anew'"))

    # the records, by name
    def get(self, key):
        row = self.run(lambda db: db.execute('SELECT value FROM records WHERE key = ?', (key,)).fetchone())
        return row[0] if row and isinstance(row[0], str) else None

    def set(self, key, value):
        self.run(lambda db: db.execute('INSERT OR REPLACE INTO records VALUES (?, ?)', (key, value)))

    def delete(self, *keys):
        self.run(lambda db: db.executemany('DELETE FROM records WHERE key = ?', [(k,) for k in keys]))

    def items(self, prefix=''):
        """The records whose name begins so, by name: [(name, value)]."""
        return [(k, v) for k, v in self.run(lambda db: db.execute(
            'SELECT key, value FROM records WHERE substr(key, 1, ?) = ? ORDER BY key', (len(prefix), prefix)).fetchall())
            if isinstance(k, str) and isinstance(v, str)]

    # the builds' logs
    def put_build(self, ident, start, label, ended, data):
        self.run(lambda db: db.execute('INSERT OR REPLACE INTO builds VALUES (?, ?, ?, ?, ?)', (ident, start, label, ended, data)))

    def build(self, ident, near=None):
        """The log of build <ident>, as bytes: of the builds of that id (a queue begun anew gives its ids again), the one that
        started nearest to near, within a day of it, else the newest; None where there is none."""
        rows = self.run(lambda db: db.execute('SELECT start, ended, log FROM builds WHERE id = ?', (ident,)).fetchall())
        if near is not None:
            rows = [r for r in rows if number(r[0]) and abs(r[0] - near) <= 86400]
        if not rows:
            return None
        if near is None:
            row = max(rows, key=lambda r: r[1] if number(r[1]) else 0)
        else:
            row = min(rows, key=lambda r: abs(r[0] - near))
        data = row[2]
        return data if isinstance(data, bytes) else data.encode() if isinstance(data, str) else None

    # History's rows
    def finished(self):
        """The finished jobs History holds, as their queues listed them, the newest first."""
        out = []
        for q, data in self.run(lambda db: db.execute('SELECT queue, data FROM finished ORDER BY ended DESC').fetchall()):
            j = loads(data)
            if isinstance(j, dict) and j.get('queue') == q and isinstance(j.get('id'), int) and isinstance(j.get('label'), str):
                out.append(j)
        return out

    def forget(self):
        """bosun clear: the finished jobs and the builds' logs."""
        self.transaction(lambda db: (db.execute('DELETE FROM finished'), db.execute('DELETE FROM builds')))
