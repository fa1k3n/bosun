#!/usr/bin/env python3
"""The load of every job and of this host, kept in one SQLite database (#166), so that History has a job's line and graph
after any restart. Python's standard library only. The server is its one writer; load.py and the server's samples give it
what to keep, and go on from memory whatever becomes of it.

  jobs      each run of a job: its queue and id (builds/7), its start and label, its line once it ended, and, for 30 days
            more, the buckets the line is made of (load.py), from which a running job goes on after a restart
  samples   each sample taken of it, at full rate: when, cores, bytes; for 30 days
  host      the host's samples, as JSON: at full rate for 7 days, then one an hour, the highest of it
  meta      what was done once: samples.jsonl, where the host's samples were before, read in

task-spooler's ids begin again when its server does, after a reboot, so a run is its queue and id, its start and its label
together, never the id alone.

What is to be written waits in memory, and goes in as one batch, one transaction, every WRITE_EVERY seconds and as the
server ends: a crash costs that much at most. Where the database cannot be written (it is locked, the disk is full, the
folder is read-only) that is said once, and what waits is tried again, up to WAITING rows of each kind. A file that is
corrupt, or no database, is moved aside with its -wal and -shm, never removed, and a new one begun, with one line in the
log; so is one begun where the file was removed. One that another Bosun has open is not touched: a lock beside it says so.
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

VERSION = 1          # of the schema, the file's user_version
WRITE_EVERY = 30     # seconds between two batches
WAITING = 100_000    # rows of a kind that wait at most for a database that cannot be written: more than a day of one job
BUSY = 2             # seconds to wait for a lock of another program's (a person's sqlite3)
THIN_EVERY = 3600    # seconds between two looks for what is past its time
SCHEMA = ('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)',
          'CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, job TEXT NOT NULL, start REAL NOT NULL, label TEXT NOT NULL, '
          'late REAL, ended REAL, buckets TEXT, line TEXT, UNIQUE (job, start, label))',
          'CREATE TABLE IF NOT EXISTS samples (job INTEGER NOT NULL, t REAL NOT NULL, cores REAL, mem INTEGER, '
          'PRIMARY KEY (job, t)) WITHOUT ROWID',
          'CREATE TABLE IF NOT EXISTS host (t INTEGER PRIMARY KEY, data TEXT NOT NULL, thin INTEGER NOT NULL DEFAULT 0)')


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


class Store:
    def __init__(self, path, jsonl=None, load_days=30, host_days=7, say=lambda s: print(s, file=sys.stderr)):
        self.path, self.jsonl, self.load_days, self.host_days, self.say = path, jsonl, load_days, host_days, say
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
        for q in SCHEMA:
            db.execute(q)
        made = {q for q, in db.execute("SELECT sql FROM sqlite_master WHERE type = 'table'")}
        if not {q.replace('IF NOT EXISTS ', '') for q in SCHEMA} <= made:   # a name in the schema is a value too
            raise Corrupt('its tables are damaged') if version else sqlite3.NotSupportedError("it is not Bosun's")
        self._read_in(db)
        db.execute(f'PRAGMA user_version = {VERSION}')
        db.execute('COMMIT')
        self.fresh = True
        if not st.st_size and not self.told:
            self.say(f'bosun web: the load is kept in {self.path}, a new database')

    def _read_in(self, db):
        """Read samples.jsonl in, once into each database: its rows and that it was done are one transaction, so a crash half way leaves none of
        it. The file is left as it is."""
        if self.jsonl is None or db.execute("SELECT 1 FROM meta WHERE key = 'samples.jsonl'").fetchone():
            return
        try:
            rows = [(int(s['t']), dumps(s)) for s in self.file()]
        except OSError as e:   # asked again at the next start
            self.say(f'bosun web: {e}; its samples are not read in')
            return
        db.executemany('INSERT OR IGNORE INTO host (t, data) VALUES (?, ?)', rows)
        db.execute("INSERT INTO meta VALUES ('samples.jsonl', ?)", (f'read in, {len(rows)} samples, at {int(time.time())}',))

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
        self.told = None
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

    def flush(self):
        """Write what waits, as one transaction: whether that is done. What could not be written waits on."""
        with self.lock:
            if self.db is not None and not self._there():
                self._drop()
                self._say(f'{self.path} is gone; a new one is begun')
            with self.waits:
                jobs, samples, hosts = dict(self.jobs), list(self.samples), list(self.host_rows)

            left = {}

            def write(db):
                if jobs or samples or hosts:
                    db.execute('BEGIN IMMEDIATE')
                    left.update(self._fuller(db, jobs))
                    self._write(db, {k: p for k, p in jobs.items() if k not in left}, samples, hosts)
                    db.execute('COMMIT')
                return True
            done = self._do(write, False)
            with self.waits:
                if done:
                    for k, v in jobs.items():
                        if k not in left and self.jobs.get(k) is v:
                            del self.jobs[k]
                    del self.samples[:len(samples)], self.host_rows[:len(hosts)]
                else:   # the oldest go
                    del self.samples[:-WAITING], self.host_rows[:-WAITING]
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
        self._do(jobs, None)   # each a transaction of its own: one that fails is not in the way of the other
        self._do(host, None)
