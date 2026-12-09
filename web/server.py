#!/usr/bin/env python3
"""wbq web: a live, read-only dashboard of the build server.

It serves on WBQ_WEB_BIND (127.0.0.1 by default: reached through a forwarded port) and WBQ_WEB_PORT (8642).
On another address, the host's firewall decides who reaches it: there is no login, and the page is read-only.
It reads what wbq reads: the three task-spooler queues, the watcher's files in /var/tmp/wbq/watch,
the reports /var/tmp/wb-<n>-report.md, the plans' refs in the checkout, /etc/watchbill/organisation.yml,
and the token counts of Claude Code's transcripts (see Tokens below for what it reads of them).

It changes no job: task-spooler is asked only with -l, -i and -S, and a queue whose socket is not there
is not asked at all (tsp would start a server for it). It writes only its samples, to
/var/tmp/wbq/web/samples.jsonl, keeping 7 days. Python's standard library only.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get('WBQ_WEB_PORT', '8642'))
BIND = os.environ.get('WBQ_WEB_BIND', '127.0.0.1')
ROOT = '/var/tmp/wbq'
W = ROOT + '/watch'
STATE_DIR = os.environ.get('WBQ_WEB_STATE', ROOT + '/web')  # a trial may point it elsewhere
SOCKS = {q: f'{ROOT}/{q}.sock' for q in ('builds', 'sessions', 'plans')}
REPO = os.environ.get('WBQ_REPO', 'fa1k3n/watchbill')
CHECKOUT = os.environ.get('WBQ_CHECKOUT', os.path.expanduser('~/Documents/github/watchbill'))
SIZES = os.environ.get('WBQ_SIZES', 'feature enhancement defect').split()
KEEP = int(os.environ.get('WBQ_KEEP', '50') or 50)   # finished jobs a queue keeps, as wbq's
HISTORY_ROWS = 300   # the newest finished activities the page is sent
# Claude Code keeps a project's transcripts in a folder named after the project's path.
TRANSCRIPTS = os.environ.get('WBQ_TRANSCRIPTS') or os.path.expanduser(
    '~/.claude/projects/' + re.sub(r'[^A-Za-z0-9]', '-', CHECKOUT))
ORG = '/etc/watchbill/organisation.yml'
SAMPLE_EVERY = 30
KEEP_DAYS = 7
TICK = 3
KEEPALIVE = 15

JOB_RE = re.compile(r'^(\d+)\s+(queued|running|finished|skipped|allocating)\s+(.*)$')
LABEL_RE = re.compile(r'\[([^\]]*)\]')


def day_of(t):
    return datetime.fromtimestamp(t).date().isoformat()


def iso_epoch(s):
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def issue_of(label):
    """The issue a job is for: issue-<n>, plan-<n>, or a build <session>/<label> of one."""
    m = re.match(r'^(?:issue|plan)-(\d+)(?:/|$)', label)
    return int(m.group(1)) if m else None


# ---- task-spooler, read whole, within 10 seconds (a reader that stops freezes a queue's server) ----

def tsp(queue, *args):
    sock = SOCKS[queue]
    if not os.path.exists(sock):
        return None
    try:
        r = subprocess.run(['tsp', *args], env={**os.environ, 'TS_SOCKET': sock},
                           capture_output=True, text=True, errors='replace', timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout


def tsp_jobs(queue):
    out = tsp(queue, '-l')
    if out is None:
        return None
    jobs = []
    for line in out.splitlines()[1:]:
        m = JOB_RE.match(line)
        if not m:
            continue   # a command of several lines spans several; only a line with an id and a state is a job
        rest = m.group(3)
        lm = LABEL_RE.search(rest)
        label = lm.group(1) if lm else ''
        cmd = rest[lm.end():] if lm else rest
        pre = rest[:lm.start()].split() if lm else []
        j = {'queue': queue, 'id': int(m.group(1)), 'state': m.group(2), 'label': label, 'cmd': cmd}
        if j['state'] == 'finished' and len(pre) >= 3:
            j['exit'] = pre[1]
            try:
                j['run'] = int(float(pre[2].split('/')[0]))
            except ValueError:
                pass
        jobs.append(j)
    return jobs


_info_cache = {}
_info_lock = threading.Lock()


def tsp_time(s):
    try:
        return time.mktime(time.strptime(' '.join(s.split()), '%a %b %d %H:%M:%S %Y'))
    except ValueError:
        return None


def tsp_info(j):
    """tsp -i of a job, kept while the job stays in the same state."""
    key = (j['queue'], j['id'], j['state'], j['label'], j['cmd'])
    with _info_lock:
        if key in _info_cache:
            return _info_cache[key]
    out = tsp(j['queue'], '-i', str(j['id'])) or ''
    info = {}
    for line in out.splitlines():
        k, sep, v = line.partition(': ')
        if sep and k in ('Command', 'Enqueue time', 'Start time', 'End time', 'Exit status'):
            info.setdefault(k, v.strip())
    res = {'enqueued': tsp_time(info.get('Enqueue time', '')), 'start': tsp_time(info.get('Start time', '')),
           'end': tsp_time(info.get('End time', '')), 'exit_status': info.get('Exit status')}
    with _info_lock:
        if len(_info_cache) > 2000:
            _info_cache.clear()
        _info_cache[key] = res
    return res


_slots = {'t': 0, 'v': {}}


def slots():
    if time.time() - _slots['t'] > 60:
        v = {}
        for q in SOCKS:
            out = tsp(q, '-S')
            try:
                v[q] = int(out.strip())
            except (AttributeError, ValueError):
                v[q] = {'builds': 2, 'sessions': 2, 'plans': 1}[q]
        _slots.update(t=time.time(), v=v)
    return _slots['v']


def windows():
    try:
        r = subprocess.run(['tmux', 'list-windows', '-t', 'watchbill', '-F', '#{window_name}'],
                           capture_output=True, text=True, timeout=5)
        return set(r.stdout.split())
    except (OSError, subprocess.TimeoutExpired):
        return set()


# ---- the watcher's files ----

class Reread:
    """A file read again only when its size or time changes."""
    def __init__(self, path, parse):
        self.path, self.parse, self.sig, self.value = path, parse, None, parse('')
        self.lock = threading.Lock()

    def get(self):
        with self.lock:
            try:
                st = os.stat(self.path)
                sig = (st.st_size, st.st_mtime_ns)
            except OSError:
                sig = None
            if sig != self.sig:
                try:
                    with open(self.path, encoding='utf-8', errors='replace') as f:
                        text = f.read()
                except OSError:
                    text = ''
                self.value, self.sig = self.parse(text), sig
            return self.value


def parse_log(text):
    lines = []
    for line in text.splitlines():
        ts, _, rest = line.partition(' ')
        t = iso_epoch(ts)
        if t is None:
            continue
        name = rest.split(':', 1)[0] if ':' in rest else ''
        lines.append({'t': t, 'name': name, 'text': rest})
    return lines


def parse_issues(text):
    issues = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 3:
            issues[f[0]] = {'state': f[1], 'bot': f[2] == 'true', 'labels': f[3:]}
    return issues


def parse_prs(text):
    prs = []
    for line in text.splitlines():
        f = line.split('\t')
        if len(f) >= 6:
            prs.append({'number': int(f[0]), 'branch': f[1], 'head': f[2], 'state': f[3],
                        'merged': iso_epoch(f[4]) if f[4] else None, 'closed': iso_epoch(f[5]) if f[5] else None})
    return prs


LOG = Reread(W + '/watch.log', parse_log)
ISSUES = Reread(W + '/issues', parse_issues)
PRS = Reread(W + '/prs.tsv', parse_prs)


def pr_of(n):
    """As wbq's pr_of: the first pull request (the newest) whose branch is issue-<n>-…."""
    for p in PRS.get():
        if p['branch'].startswith(f'issue-{n}-'):
            return {**p, 'url': f'https://github.com/{REPO}/pull/{p["number"]}'}
    return None


def blocked():
    out = {}
    try:
        names = os.listdir(W)
    except OSError:
        return out
    for f in names:
        if f.startswith('blocked-') and f[8:].isdigit():
            try:
                with open(os.path.join(W, f)) as fh:
                    out[int(f[8:])] = [int(x) for x in re.findall(r'\d+', fh.read())]
            except OSError:
                pass
    return out


# ---- the forecast: wbq's eta(), in Python ----
# This follows eta() in wbq; a change to its rule is made in both. A session runs from its "started as" line to
# its "finished" line in the watcher's log; one under 5 minutes did no work and is left out. A piece is sized by the
# first of WBQ_SIZES among its issue's labels, else "other"; a label with under 3 sessions takes the median of all,
# and with no history at all 2 hours.

def history(log):
    st, hist = {}, []
    for ln in log:
        m = re.match(r'^(\S+): (started as s\d+|finished)(?: \((.*)\))?', ln['text'])
        if not m:
            continue
        name = m.group(1)
        if m.group(2).startswith('started'):
            st[name] = ln['t']
        elif name in st:
            d = int(ln['t'] - st.pop(name))
            if d >= 300:
                hist.append({'name': name, 'start': ln['t'] - d, 'end': ln['t'], 'len': d, 'why': m.group(3)})
    return hist


def logged_sessions(log):
    """Every session the watcher's log saw end: its id (from "started as s<id>"), label, start, end and what ended it.
    Unlike history(), a short one is kept: this is the page's history, not the forecast's."""
    st, out = {}, []
    for ln in log:
        m = re.match(r'^(\S+): (?:started as s(\d+)|finished(?: \((.*)\))?)', ln['text'])
        if not m:
            continue
        if m.group(2):
            st[m.group(1)] = (ln['t'], int(m.group(2)))
        elif m.group(1) in st:
            t, ident = st.pop(m.group(1))
            out.append({'id': ident, 'label': m.group(1), 'start': t, 'end': ln['t'], 'why': m.group(3)})
    return out


def size_of(issues, name):
    n = name[6:] if name.startswith('issue-') else name
    labels = issues.get(n, {}).get('labels', [])
    for s in SIZES:
        if s in labels:
            return s
    return 'other'


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return None
    return xs[(n - 1) // 2] if n % 2 else int((xs[n // 2 - 1] + xs[n // 2]) / 2)


def medians(hist, issues):
    by = {'all': []}
    for h in hist:
        by.setdefault(size_of(issues, h['name']), []).append(h['len'])
        by['all'].append(h['len'])
    return by


def med_for(by, group):
    xs = by.get(group, [])
    if len(xs) < 3:
        xs = by['all']
    return median(xs) if xs else 7200


def forecast(now, sessions, nslots, hist, issues, blk):
    by = medians(hist, issues)
    free = [now] * max(nslots, 1)
    end, eta, held = {}, {}, []
    k = 0
    for j in sessions:
        if j['state'] != 'running':
            continue
        med = med_for(by, size_of(issues, j['label']))
        left = med - (now - (j.get('start') or now))
        e = now + left if left > 0 else now
        if k < len(free):
            free[k] = e
        k += 1
        end[j['label']] = e
        eta[j['label']] = {'end': e, 'over': left <= 0, 'median': med}
    for j in sessions:
        if j['state'] != 'queued':
            continue
        med = med_for(by, size_of(issues, j['label']))
        i = min(range(len(free)), key=lambda x: free[x])
        start = free[i]
        free[i] = end[j['label']] = start + med
        eta[j['label']] = {'start': start, 'end': free[i], 'median': med}
    active = {j['label'] for j in sessions if j['state'] in ('running', 'queued')}
    waiting = {n: b for n, b in blk.items() if f'issue-{n}' not in active
               and issues.get(str(n), {}).get('state') == 'OPEN' and issues.get(str(n), {}).get('bot')}
    done = set()
    while True:   # a blocked piece follows its blockers, the earliest ready first
        best, bready = None, None
        for n, b in sorted(waiting.items()):
            if n in done:
                continue
            if all(f'issue-{x}' in end for x in b):
                ready = max([now] + [end[f'issue-{x}'] for x in b])
                if best is None or ready < bready:
                    best, bready = n, ready
        if best is None:
            break
        done.add(best)
        i = min(range(len(free)), key=lambda x: free[x])
        start = max(free[i], bready)
        med = med_for(by, size_of(issues, f'issue-{best}'))
        free[i] = end[f'issue-{best}'] = start + med
        held.append({'issue': best, 'label': f'issue-{best}', 'blockers': waiting[best], 'start': start, 'end': free[i]})
    for n, b in sorted(waiting.items()):
        if n not in done:
            held.append({'issue': n, 'label': f'issue-{n}', 'blockers': b, 'start': None, 'end': None})
    meds = {g: {'median': med_for(by, g) if len(by.get(g, [])) >= 3 else None, 'count': len(by.get(g, []))}
            for g in SIZES + ['other', 'all']}
    meds['all']['median'] = median(by['all'])
    return eta, held, meds


# ---- tokens ----
# What this reads of Claude Code's transcripts, and nothing more: of each line, only "timestamp", "sessionId",
# "message.model" and "message.usage" (input_tokens, cache_creation_input_tokens, cache_read_input_tokens,
# output_tokens). Each line is parsed, those fields are taken, and the rest is dropped at once: no message's
# content, no tool's input or output, and no other field is kept, logged or served. A line that does not name
# "usage" is not even parsed, but for the first "timestamp" of a session.
# A message streamed as several lines repeats its usage on each; a usage the same as the line before is counted once.
# Each file is read from where the last read stopped, so a refresh reads only what was added.

USAGE_FIELDS = ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens')


def take_fields(raw):
    """The allowed fields of one transcript line; everything else of it is dropped here."""
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    msg = d.get('message')
    model = msg.get('model') if isinstance(msg, dict) else None
    usage = msg.get('usage') if isinstance(msg, dict) else None
    out = {'timestamp': d.get('timestamp'), 'sessionId': d.get('sessionId'), 'model': model, 'usage': None}
    if isinstance(usage, dict):
        out['usage'] = tuple(int(usage.get(k) or 0) for k in USAGE_FIELDS)
    del d, msg, usage
    return out


class Tokens:
    def __init__(self, root):
        self.root = root
        self.files = {}      # path -> {offset, sid, sub, first, last, days{(day, model): [4]}, models{model: [4]}}
        self.lock = threading.Lock()
        self.ready = False
        self.scanned = 0

    def paths(self):
        out = []
        try:
            for e in os.scandir(self.root):
                if e.is_file() and e.name.endswith('.jsonl'):
                    out.append((e.path, e.name[:-6], False))
                elif e.is_dir():
                    sub = os.path.join(e.path, 'subagents')
                    if os.path.isdir(sub):
                        for s in os.scandir(sub):
                            if s.is_file() and s.name.endswith('.jsonl'):
                                out.append((s.path, e.name, True))   # a subagent's tokens are its session's
        except OSError:
            pass
        return out

    def scan(self):
        for path, sid, sub in self.paths():
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            f = self.files.get(path)
            if f is None or size < f['offset']:
                f = {'offset': 0, 'sid': sid, 'sub': sub, 'first': None, 'last': None, 'days': {}, 'models': {}}
            if size == f['offset']:
                with self.lock:
                    self.files[path] = f
                continue
            # Work on a copy, so that summary() never sees a file's counts half added.
            f = {**f, 'days': {k: v[:] for k, v in f['days'].items()}, 'models': {k: v[:] for k, v in f['models'].items()}}
            try:
                with open(path, 'rb') as fh:
                    fh.seek(f['offset'])
                    for raw in fh:
                        if not raw.endswith(b'\n'):
                            break   # a line still being written is read next time
                        f['offset'] += len(raw)
                        if b'"usage"' not in raw and (f['first'] is not None or b'"timestamp"' not in raw):
                            continue
                        x = take_fields(raw)
                        del raw
                        if x is None:
                            continue
                        t = iso_epoch(x['timestamp']) if isinstance(x['timestamp'], str) else None
                        if t is not None and f['first'] is None:
                            f['first'] = t
                        if x['usage'] is None or not isinstance(x['model'], str) or x['model'].startswith('<'):
                            continue
                        key = (x['model'], x['usage'])
                        if key == f['last']:
                            continue
                        f['last'] = key
                        t = t or f['first'] or time.time()
                        for acc in (f['days'].setdefault((day_of(t), x['model']), [0, 0, 0, 0]),
                                    f['models'].setdefault(x['model'], [0, 0, 0, 0])):
                            for i in range(4):
                                acc[i] += x['usage'][i]
            except OSError:
                continue
            with self.lock:
                self.files[path] = f
        with self.lock:
            self.ready = True
            self.scanned = len(self.files)

    def summary(self):
        """Tokens per day and model, and per session: its first timestamp and its tokens by model."""
        days, sessions = {}, {}
        with self.lock:
            for f in self.files.values():
                for (d, m), v in f['days'].items():
                    acc = days.setdefault(d, {}).setdefault(m, [0, 0, 0, 0])
                    for i in range(4):
                        acc[i] += v[i]
                s = sessions.setdefault(f['sid'], {'first': None, 'models': {}})
                if not f['sub']:
                    s['first'] = f['first']
                for m, v in f['models'].items():
                    acc = s['models'].setdefault(m, [0, 0, 0, 0])
                    for i in range(4):
                        acc[i] += v[i]
        return days, sessions


TOKENS = Tokens(TRANSCRIPTS)


def match_sessions(jobs, sessions):
    """A transcript is a job's when its first timestamp is within 2 minutes of the job's start. A session's
    transcript begins about 15 seconds after its job (wbq waits that long before it sends the brief), so where
    two could match, the pair nearest that is taken; a transcript is one job's at most."""
    pairs = []
    for key, start in jobs:
        if start is None:
            continue
        for sid, s in sessions.items():
            if s['first'] is not None and abs(s['first'] - start) <= 120:
                pairs.append((abs(s['first'] - start - 15), key, sid))
    pairs.sort()
    got, used = {}, set()
    for _, key, sid in pairs:
        if key not in got and sid not in used:
            got[key] = sid
            used.add(sid)
    return got


def billed(v):
    """The tokens a table shows: input, cache writes and output; cache reads are shown apart."""
    return v[0] + v[1] + v[3]


# ---- runners and resources ----

def read_org():
    """The runners of organisation.yml: whether each is local, its uses: list and its planner's model. A small
    reader of this one shape; wbq takes no YAML library."""
    runners, default, cur, in_runners, in_uses, in_planner = {}, None, None, False, False, False
    try:
        with open(ORG, encoding='utf-8') as f:
            lines = f.read().splitlines()
    except OSError:
        return {}, None
    for line in lines:
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        ind = len(line) - len(line.lstrip())
        s = line.strip()
        if ind == 0:
            in_runners = s.startswith('runners:')
            if s.startswith('default:'):
                default = s.split(':', 1)[1].strip().strip('\'"')
            continue
        if not in_runners:
            continue
        if ind == 2 and s.endswith(':'):
            cur = s[:-1].strip('\'"')
            runners[cur] = {'local': False, 'uses': [], 'model': None}
            in_uses = in_planner = False
        elif cur and ind == 4:
            k, _, v = s.partition(':')
            v = v.strip()
            in_uses = k == 'uses' and not v
            in_planner = k == 'planner' and not v
            if k == 'local':
                runners[cur]['local'] = v == 'true'
            elif k == 'uses' and v:
                runners[cur]['uses'] = [x.strip().strip('\'"') for x in v.strip('[]').split(',') if x.strip()]
        elif cur and in_uses and ind >= 6 and s.startswith('- '):
            runners[cur]['uses'].append(s[2:].strip().strip('\'"'))
        elif cur and in_planner and ind == 6 and s.startswith('model:'):
            runners[cur]['model'] = s.split(':', 1)[1].strip().strip('\'"') or None
    return runners, default


ORG_CACHE = {'sig': None, 'v': ({}, None)}


def org():
    try:
        sig = os.stat(ORG).st_mtime_ns
    except OSError:
        sig = None
    if sig != ORG_CACHE['sig']:
        ORG_CACHE.update(sig=sig, v=read_org())
    return ORG_CACHE['v']


def git(*args):
    try:
        r = subprocess.run(['git', '-C', CHECKOUT, *args], capture_output=True, text=True, errors='replace', timeout=10)
        return r.stdout if r.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        return ''


_plan_cache = {}


def plan_rounds(plan):
    """The stamps and ends on a plan's ref, newest first: role, round, model, runner, time."""
    if not re.fullmatch(r'[A-Za-z0-9._-]+', plan or ''):
        return []
    ref = f'refs/watchbill/plans/{plan}'
    head = git('rev-parse', '-q', '--verify', ref).strip()
    if not head:
        return []
    if plan in _plan_cache and _plan_cache[plan][0] == head:
        return _plan_cache[plan][1]
    rounds = []
    for line in git('log', '-n', '200', '--format=%ct%x09%s', ref).splitlines():
        t, _, s = line.partition('\t')
        m = re.match(r'^\[stamp\] (\S+) round (\d+)', s)
        if m:
            f = dict(re.findall(r'\b(role|model|runner|effort): (\S+)', s))
            rounds.append({'t': int(t), 'kind': 'stamp', 'role': m.group(1), 'round': int(m.group(2)),
                           'model': f.get('model'), 'runner': f.get('runner'), 'effort': f.get('effort')})
        elif s.startswith('[end]'):
            m = re.search(r' end: (\S+)', s)
            rounds.append({'t': int(t), 'kind': 'end', 'how': m.group(1) if m else None})
        elif s.startswith(('[questions]', '[answers]', '[needs_person]')):
            rounds.append({'t': int(t), 'kind': s[1:s.index(']')]})
    _plan_cache[plan] = (head, rounds)
    return rounds


def plan_of(job):
    if job['queue'] != 'plans':
        return None
    w = job['cmd'].split()
    return w[-1] if len(w) >= 3 and 'run-plan' in w else None


def resources(job, models=None):
    """The resources a job needs, as the names of their icons, with the runner and the models behind them: a build
    is a container; a wbq session is Claude; a planner round takes its runner from its plan's newest stamp (else the
    organisation's default), Ollama where the runner is local, and the runner's uses: (a GPU, a HIL rig).
    The models are those of the job's tokens, the most first; a planner round with none takes its stamp's model,
    else its runner's planner model."""
    if job['queue'] == 'builds':
        return {'icons': ['container']}
    if job['queue'] == 'sessions':
        return {'icons': ['claude'], 'models': models or []}
    runners, default = org()
    runner, model = None, None
    for r in plan_rounds(plan_of(job) or ''):
        if r['kind'] == 'stamp' and r.get('runner'):
            runner, model = r['runner'], r.get('model')
            break
    runner = runner or default
    info = runners.get(runner, {})
    if not model and info.get('model'):
        model = info['model']
    return {'icons': (['ollama'] if info.get('local') else ['claude']) + [u.lower() for u in info.get('uses', [])],
            'runner': runner, 'models': models or ([model] if model else [])}


def by_use(ms):
    """The models of a job's tokens, the one that took the most first."""
    return sorted(ms, key=lambda m: -billed(ms[m]))


# ---- samples ----

class Samples:
    def __init__(self):
        self.path = os.path.join(STATE_DIR, 'samples.jsonl')
        self.data = deque()
        self.lock = threading.Lock()
        self.compacted = time.time()
        cut = time.time() - KEEP_DAYS * 86400
        try:
            with open(self.path, encoding='utf-8') as f:
                for line in f:
                    try:
                        s = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(s, dict) and s.get('t', 0) >= cut:
                        self.data.append(s)
        except OSError:
            pass

    def take(self, counts):
        s = {'t': int(time.time())}
        try:
            with open('/proc/loadavg') as f:
                la = f.read().split()
            s['load1'], s['load5'] = float(la[0]), float(la[1])
            mem = {}
            with open('/proc/meminfo') as f:
                for line in f:
                    k, _, v = line.partition(':')
                    mem[k] = int(v.split()[0]) * 1024
            s['mem_used'] = mem['MemTotal'] - mem['MemAvailable']
            s['mem_total'] = mem['MemTotal']
            s['swap_used'] = mem['SwapTotal'] - mem['SwapFree']
            s['swap_total'] = mem['SwapTotal']
        except (OSError, KeyError, ValueError, IndexError):
            pass
        s['slots'] = counts
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(s, separators=(',', ':')) + '\n')
        with self.lock:
            self.data.append(s)
            cut = time.time() - KEEP_DAYS * 86400
            while self.data and self.data[0]['t'] < cut:
                self.data.popleft()
            if time.time() - self.compacted > 3600:   # the file keeps 7 days too
                tmp = self.path + '.new'
                with open(tmp, 'w', encoding='utf-8') as f:
                    for x in self.data:
                        f.write(json.dumps(x, separators=(',', ':')) + '\n')
                os.replace(tmp, self.path)
                self.compacted = time.time()

    def series(self, hours):
        """The samples of the last hours, in at most 300 buckets, each holding the highest value in it."""
        step = max(SAMPLE_EVERY, int(hours * 3600 / 300))
        cut = (time.time() - hours * 3600) // step * step   # buckets on fixed bounds, so a bucket changes only when a sample lands in it
        buckets = {}
        with self.lock:
            rows = [s for s in self.data if s['t'] >= cut]
        for s in rows:
            b = buckets.setdefault(int((s['t'] - cut) // step), {'t': int(cut + (s['t'] - cut) // step * step)})
            for k in ('load1', 'load5', 'mem_used', 'swap_used'):
                if k in s:
                    b[k] = max(b.get(k, 0), s[k])
            for k in ('mem_total', 'swap_total'):
                if k in s:
                    b[k] = s[k]
            for q, n in (s.get('slots') or {}).items():
                b.setdefault('slots', {})[q] = max(b.get('slots', {}).get(q, 0), n)
        out = [buckets[k] for k in sorted(buckets)]
        last = rows[-1] if rows else None
        return {'hours': hours, 'step': step, 'points': out, 'last': last}


SAMPLES = None


# ---- the state of the page ----

def waits(log):
    """Time waiting for a person: from "issue-<n>: finished (#<n> waits for the owner)" to the next start of issue-<n>."""
    open_, done = {}, []
    for ln in log:
        m = re.match(r'^issue-(\d+): (finished \(#\d+ waits for the owner\)|started as)', ln['text'])
        if not m:
            continue
        n = int(m.group(1))
        if m.group(2).startswith('finished'):
            open_[n] = ln['t']
        elif n in open_:
            done.append({'issue': n, 'from': open_.pop(n), 'to': ln['t']})
    return done, [{'issue': n, 'from': t} for n, t in sorted(open_.items())]


def outcome(job, log):
    """What the watcher said ended a session or a planner round, after it began."""
    st = job.get('start') or 0
    for ln in log:
        if ln['t'] < st or ln['name'] != job['label']:
            continue
        m = re.match(r'^\S+: finished \((.*)\)', ln['text'])
        if m:
            return m.group(1)
        m = re.match(r'^\S+: round (\S+) of (\S+) ended \((.*?)\)', ln['text'])
        if m:
            return f'round {m.group(1)} {m.group(3)}'
    return None


def collect():
    """Everything the page shows, but the samples' longer ranges."""
    now = time.time()
    log, issues = LOG.get(), ISSUES.get()
    queues, sl = {}, slots()
    for q in SOCKS:
        queues[q] = tsp_jobs(q) or []
        for j in queues[q]:
            if j['state'] in ('running', 'finished', 'queued'):
                info = tsp_info(j)
                j.update(start=info['start'], end=info['end'], enqueued=info['enqueued'])
    hist = history(log)
    eta, held, meds = forecast(int(now // 60 * 60), queues['sessions'], sl.get('sessions', 2), hist, issues, blocked())
    days, sessions = TOKENS.summary()
    # Sessions the watcher saw end whose job the queue no longer keeps (past WBQ_KEEP): history from its log alone.
    in_tsp = {j['id'] for j in queues['sessions']}
    logged = [dict(x, queue='sessions', state='finished', cmd='', source='log')
              for x in logged_sessions(log) if x['id'] not in in_tsp]
    keyed = [((j['queue'], j['id']), j.get('start')) for q in ('sessions', 'plans') for j in queues[q]
             if j['state'] in ('running', 'finished')] + [(('sessions', x['id']), x['start']) for x in logged]
    matched = match_sessions(keyed, sessions)
    wins = windows()

    def base(j):
        n = issue_of(j['label'])
        ms = sessions[matched[(j['queue'], j['id'])]]['models'] if (j['queue'], j['id']) in matched else None
        b = {'queue': j['queue'], 'id': j['id'], 'label': j['label'], 'issue': n, 'cmd': j.get('cmd', ''),
             'labels': issues.get(str(n), {}).get('labels', []) if n else [], **resources(j, by_use(ms or {}))}
        if ms is not None:
            b['tokens'] = sum(billed(v) for v in ms.values())
            b['cache_read'] = sum(v[2] for v in ms.values())
        return b

    # Every kind of activity (session, planner round, build) in each group: running, queued, finished.
    running, queued, done = [], [], []
    for q in ('sessions', 'plans', 'builds'):
        for j in queues[q]:
            if j['state'] == 'running':
                stalled = os.path.exists(f"{W}/{j['label']}-s{j['id']}.stalled")
                r = {**base(j), 'state': 'stalled' if stalled else 'running', 'start': j.get('start'),
                     'window': j['label'] in wins if q != 'builds' else None}
                if q == 'sessions' and j['label'] in eta:
                    r.update(median=eta[j['label']]['median'], eta=eta[j['label']]['end'], over=eta[j['label']]['over'])
                running.append(r)
            elif j['state'] == 'queued':
                r = {**base(j), 'enqueued': j.get('enqueued')}
                if q == 'sessions' and j['label'] in eta:
                    r.update(eta_start=eta[j['label']]['start'], eta=eta[j['label']]['end'])
                queued.append(r)
            elif j['state'] == 'finished':
                done.append({**base(j), 'start': j.get('start'), 'end': j.get('end'), 'run': j.get('run'),
                             'exit': j.get('exit'), 'outcome': outcome(j, log) if q != 'builds' else None})
    for x in logged:
        done.append({**base(x), 'start': x['start'], 'end': x['end'], 'run': int(x['end'] - x['start']),
                     'exit': None, 'outcome': x['why'], 'source': 'log'})
    done.sort(key=lambda x: (x.get('end') or 0, x['id']), reverse=True)
    done = done[:HISTORY_ROWS]
    for d in done:
        d['failed'] = d['exit'] is not None and d['exit'] != '0'   # the log tells no exit: a session it saw end is done
        pr = pr_of(d['issue']) if d['issue'] and d['queue'] != 'builds' else None
        d['pr'] = {'number': pr['number'], 'state': pr['state'], 'url': pr['url']} if pr else None
    oldest = {q: min((j.get('end') or j.get('start') or now for j in queues[q] if j['state'] == 'finished'), default=None)
              for q in SOCKS}
    for h in held:
        h['labels'] = issues.get(str(h['issue']), {}).get('labels', [])
        pr = pr_of(h['issue'])
        h['pr'] = {'number': pr['number'], 'state': pr['state'], 'url': pr['url']} if pr else None
    counts = {q: sum(1 for j in queues[q] if j['state'] == 'running') for q in SOCKS}

    # charts
    tok_days = sorted(days)[-14:]
    models = sorted({m for d in tok_days for m in days[d]})
    tokens = {'days': tok_days, 'models': {m: [billed(days[d].get(m, [0] * 4)) for d in tok_days] for m in models},
              'cache_read': [sum(v[2] for v in days[d].values()) for d in tok_days], 'ready': TOKENS.ready}
    merged = {}
    for p in PRS.get():
        if p['state'] == 'MERGED' and p['merged']:
            merged[day_of(p['merged'])] = merged.get(day_of(p['merged']), 0) + 1
    mdays = [day_of(now - 86400 * i) for i in range(29, -1, -1)]
    over_time = {'days': [], 'groups': {}}
    hs = sorted(hist, key=lambda h: h['end'])
    if hs:
        first = datetime.fromtimestamp(hs[0]['end']).date().toordinal()
        last = datetime.fromtimestamp(now).date().toordinal()
        for o in range(max(first, last - 59), last + 1):
            d = datetime.fromordinal(o).date().isoformat()
            upto = [h for h in hs if day_of(h['end']) <= d]
            by = medians(upto, issues)
            over_time['days'].append(d)
            for g in SIZES + ['other', 'all']:
                over_time['groups'].setdefault(g, []).append(median(by.get(g, [])) if by.get(g) else None)
    by = medians(hist, issues)
    lengths = [{'label': g, 'median': median(by.get(g, [])), 'count': len(by.get(g, [])), 'total': sum(by.get(g, []))}
               for g in SIZES + ['other']]
    wdone, wopen = waits(log)
    wdays = [day_of(now - 86400 * i) for i in range(29, -1, -1)]
    whours = {d: 0.0 for d in wdays}
    for w in wdone:
        d = day_of(w['to'])
        if d in whours:
            whours[d] += (w['to'] - w['from']) / 3600
    return {
        'host': os.uname().nodename.split('.')[0], 'repo': REPO, 'cpus': os.cpu_count(),
        'slots': {q: {'used': counts[q], 'total': sl.get(q)} for q in SOCKS},
        'running': running, 'queued': queued, 'held': held, 'history': done,
        'history_from': {'keep': KEEP, 'rows': HISTORY_ROWS, 'oldest': oldest,
                         'log_since': log[0]['t'] if log else None},
        'medians': meds,
        'charts': {
            'samples': SAMPLES.series(24),
            'tokens': tokens,
            'merged': {'days': mdays, 'counts': [merged.get(d, 0) for d in mdays]},
            'medians': over_time,
            'lengths': lengths,
            'waits': {'days': wdays, 'hours': [round(whours[d], 2) for d in wdays], 'open': wopen,
                      'source': 'watch.log'},
        },
    }


def detail(queue, ident):
    log = LOG.get()
    if queue == 'held':
        n = ident
        job = {'queue': 'held', 'id': n, 'label': f'issue-{n}', 'state': 'held', 'issue': n,
               'blockers': blocked().get(n, []), 'icons': ['claude'], 'models': []}
    else:
        jobs = tsp_jobs(queue) or []
        j = next((x for x in jobs if x['id'] == ident), None)
        if j is None and queue == 'sessions':
            x = next((x for x in logged_sessions(log) if x['id'] == ident), None)
            if x:   # a session past WBQ_KEEP: what the watcher's log holds of it
                j = {'queue': queue, 'id': ident, 'label': x['label'], 'state': 'finished', 'cmd': '', 'logged': x}
        if j is None:
            return None
        if 'logged' in j:
            info = {'start': j['logged']['start'], 'end': j['logged']['end']}
        else:
            info = tsp_info(j) if j['state'] in ('running', 'finished', 'queued') else {}
        job = {'queue': queue, 'id': ident, 'label': j['label'], 'state': j['state'], 'cmd': j['cmd'],
               'exit': j.get('exit'), 'run': j.get('run'), 'enqueued': info.get('enqueued'), 'start': info.get('start'),
               'end': info.get('end'), 'issue': issue_of(j['label']), **resources(j)}
        if j['state'] == 'running' and os.path.exists(f"{W}/{j['label']}-s{ident}.stalled"):
            job['state'] = 'stalled'
        if queue != 'builds':
            job['window'] = j['label']
            job['window_open'] = j['label'] in windows()
            job['outcome'] = outcome({**j, 'start': info.get('start')}, log) if j['state'] == 'finished' else None
            if 'logged' in j:
                job['source'] = 'log'
            job['builds'] = []
            for b in tsp_jobs('builds') or []:
                if b['label'].startswith(j['label'] + '/'):
                    bi = tsp_info(b) if b['state'] in ('running', 'finished') else {}
                    job['builds'].append({'id': b['id'], 'label': b['label'], 'state': b['state'], 'exit': b.get('exit'),
                                          'run': b.get('run'), 'start': bi.get('start')})
            _, sessions = TOKENS.summary()
            m = match_sessions([((queue, ident), info.get('start'))], sessions) if info.get('start') else {}
            if m:
                sid = m[(queue, ident)]
                job['tokens'] = {mo: {'input': v[0], 'cache_write': v[1], 'cache_read': v[2], 'output': v[3]}
                                 for mo, v in sessions[sid]['models'].items()}
                job['transcript_start'] = sessions[sid]['first']
                job.update(resources(j, by_use(sessions[sid]['models'])))
        if queue == 'plans':
            job['plan'] = plan_of(j)
            job['rounds'] = plan_rounds(job['plan'] or '')[:30]
    n = job.get('issue')
    if n:
        job['issue_url'] = f'https://github.com/{REPO}/issues/{n}'
        pr = pr_of(n)
        job['pr'] = pr
        names = {f'issue-{n}', f'plan-{n}', f'#{n}'}
        tl, leftovers = [], 0
        for ln in log:
            if ln['name'] in names or re.search(rf'\bissue-{n}$', ln['text']):
                if 'is left over' in ln['text']:
                    leftovers += 1
                else:
                    tl.append({'t': ln['t'], 'text': ln['text']})
        job['timeline'] = tl[-60:]
        job['leftovers'] = leftovers
        rp = f'/var/tmp/wb-{n}-report.md'
        try:
            with open(rp, encoding='utf-8', errors='replace') as f:
                head = [next(f, None) for _ in range(40)]
            job['report'] = {'path': rp, 'mtime': os.path.getmtime(rp), 'head': ''.join(x for x in head if x)}
        except OSError:
            job['report'] = None
    return job


# ---- the server ----

class Hub:
    """The state, worked out every few seconds while someone looks, and pushed when it changes."""
    def __init__(self):
        self.cond = threading.Condition()
        self.state, self.digest, self.version = None, None, 0
        self.demand = time.time()

    def refresh(self):
        s = collect()
        d = hashlib.sha256(json.dumps(s, sort_keys=True, default=str).encode()).hexdigest()
        with self.cond:
            if d != self.digest:
                s['now'] = time.time()
                self.state, self.digest = s, d
                self.version += 1
                self.cond.notify_all()

    def loop(self):
        while True:
            if time.time() - self.demand < 120 or self.state is None:
                try:
                    self.refresh()
                except Exception as e:   # one bad read must not stop the page
                    print(f'wbq web: {type(e).__name__}: {e}', file=sys.stderr)
            time.sleep(TICK)

    def get(self):
        self.demand = time.time()
        with self.cond:
            if self.state is None:
                self.cond.wait(timeout=20)
            return self.state, self.version


HUB = Hub()


def sampler():
    while True:
        try:
            counts = {}
            for q in SOCKS:
                js = tsp_jobs(q)
                counts[q] = sum(1 for j in js if j['state'] == 'running') if js is not None else 0
            SAMPLES.take(counts)
        except Exception as e:
            print(f'wbq web: sample: {type(e).__name__}: {e}', file=sys.stderr)
        time.sleep(SAMPLE_EVERY)


def token_scanner():
    while True:
        try:
            TOKENS.scan()
        except Exception as e:
            print(f'wbq web: tokens: {type(e).__name__}: {e}', file=sys.stderr)
        time.sleep(60)


STATIC = {'/': ('index.html', 'text/html; charset=utf-8'), '/index.html': ('index.html', 'text/html; charset=utf-8'),
          '/app.css': ('app.css', 'text/css; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8')}


class Handler(BaseHTTPRequestHandler):
    server_version = 'wbq-web'

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype='application/json'):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj, code=200):
        self.send(code, json.dumps(obj, separators=(',', ':')).encode())

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        if p in STATIC:
            name, ctype = STATIC[p]
            try:
                with open(os.path.join(HERE, name), 'rb') as f:
                    return self.send(200, f.read(), ctype)
            except OSError:
                return self.send(404, b'not found', 'text/plain')
        if p == '/api/state':
            s, _ = HUB.get()
            return self.json(s or {})
        if p == '/api/samples':
            try:
                h = min(max(float(parse_qs(u.query).get('hours', ['24'])[0]), 0.25), KEEP_DAYS * 24)
            except ValueError:
                h = 24
            return self.json(SAMPLES.series(h))
        m = re.fullmatch(r'/api/job/(builds|sessions|plans|held)/(\d+)', p)
        if m:
            d = detail(m.group(1), int(m.group(2)))
            return self.json(d) if d else self.json({'error': 'no such job'}, 404)
        if p == '/events':
            return self.events()
        self.send(404, b'not found', 'text/plain')

    def events(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(b'retry: 3000\n\n')
            seen, last = -1, time.time()
            while True:
                s, v = HUB.get()
                if s is not None and v != seen:
                    self.wfile.write(b'data: ' + json.dumps(s, separators=(',', ':')).encode() + b'\n\n')
                    self.wfile.flush()
                    seen, last = v, time.time()
                elif time.time() - last >= KEEPALIVE:
                    self.wfile.write(b': keep-alive\n\n')
                    self.wfile.flush()
                    last = time.time()
                with HUB.cond:
                    if HUB.version == seen:
                        HUB.cond.wait(timeout=KEEPALIVE)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    global SAMPLES
    SAMPLES = Samples()
    for f in (HUB.loop, sampler, token_scanner):
        threading.Thread(target=f, daemon=True).start()
    srv = Server((BIND, PORT), Handler)
    print(f'wbq web: http://{BIND}:{PORT}/ (read-only; Ctrl-c to stop)', file=sys.stderr)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
