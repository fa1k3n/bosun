#!/usr/bin/env python3
"""bosun web: a live dashboard of the build server, read-only but for its settings of the resources, its Stop
and its drag of a waiting job (#72).

It serves on BOSUN_WEB_BIND (127.0.0.1 by default: reached through a forwarded port) and BOSUN_WEB_PORT (8642).
On another address, the host's firewall decides who reaches it: there is no login. The page is read-only, but for
the settings of the resources and the Stop of a build or a session, which need the token BOSUN_WEB_TOKEN of
~/.config/bosun/web.env; without one set, the settings are shown and cannot be changed, and there is no Stop. Where the
page is behind Cloudflare Access and web.env names the team, the application and the owners, an owner who is logged in there
needs no token (#168, access.py); a device on the home network is given it by a code that works once. A waiting
job's row in Queued is dragged to its place in its queue with the same token; the drop runs `bosun move`.
It reads what bosun reads: the three task-spooler queues, the watcher's files in /var/tmp/bosun/watch (with what it keeps
for the charts of quality in kpi/, see kpi.py),
the sessions' reports (/var/tmp/wb-<n>-report.md for issue-<n>, /var/tmp/<label>-report.md for another), each build's log (/var/tmp/bosun/logs/b<id>.log, else task-spooler's output file
of the job in /var/tmp/bosun, and nothing else: see buildlog.py), a session's window (tmux capture-pane), the plans' refs in the checkout, /etc/watchbill/organisation.yml,
the token counts of Claude Code's transcripts (see Tokens below for what it reads of them), the plan's usage that
`bosun statusline` keeps (/var/tmp/bosun/claude-limits.json) and the settings of the resources (~/.config/bosun/resources).

It reads the process table, /proc, for the sessions running on the host outside the queues (outside.py): their command
lines, states, start times, memory, CPU time, terminals and the folders their claude runs in, and tmux list-panes for the
windows they run in; each is a row of Running, with the tokens of its transcript, and once the watcher's log says it
ended, of History (#179). From the
same table it reads the heavy builds that run outside the builds queue, which count in the builds, and what a running
session or planner round does, in a few words, and since when (#89, #153). It does nothing to the session.
Every few seconds it reads the CPU time and memory of each running job's processes (#159, load.py), here and, for the jobs
on a backend, over one ssh to it; a job's whole run is in memory, in at most 100 points (#162), while it runs, and kept in
a database beside it (#166, store.py): its samples, and its line for good once it ended, for History.
It changes no job itself: task-spooler is asked only with -l, -i, -p (a running job's pid, for outside.py and load.py) and -S, and a
queue whose socket is not there is not asked at all (tsp would start a server for it). It shows its own version, which
`bosun --version` gives, read once at its start (an install restarts it), and the watchbill package installed, which
`rpm -q` gives, read again only when the rpm database has changed (#122). A Stop runs `bosun stop`, which does the stopping, and a drop `bosun move`. It writes the samples of the host and of the jobs
to that database, ~/.local/state/bosun/bosun.db (BOSUN_DB), and, from its settings page with the token, ~/.config/bosun/resources; the watcher applies the slots
with tsp -S on its next pass. Settings → Trackers (#132) runs `bosun tracker`, writes a tracker's brief (only inside the
config folder), and runs gh for Connect with GitHub (github.py), which never holds a token. A person's long-running jobs
(#143) are read from their records and /proc (longjobs.py); their Stop runs `bosun stop l:<user>:<label>`, and Pin and
Unpin write a record of their own, each with the token. Settings → Notifications (#158) keeps, with the token, the
address of a browser's push service in ~/.config/bosun/push-subscriptions.json, and the key a push is signed with is
made once there (push.py); the watcher's pass sends. Others ask for a notification too, by POST /api/notify with the token
(#169): the server sends that push itself, holds the words in memory for the service worker, and writes one line with none of
them to the watcher's log. Python's standard library only, but for that key and the check of an
owner's login, which need python3-cryptography: without it the page runs, and says so.
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import eta  # noqa: E402  the ETA's rule, kept in one place, beside this file; bosun runs it too
import access  # noqa: E402  an owner by Cloudflare Access, and pairing a device (#168)
import resources as res  # noqa: E402  the resources' rules: needs, what fits, Claude's usage, a box's fill
import kpi  # noqa: E402  the charts of quality: defects by the release found in, the stops for a person
import buildlog  # noqa: E402  a build's log: where it may be read from, what failed, its sections (#59)
import outside  # noqa: E402  the sessions running on the host outside the queues, from /proc (#66)
import waits as wait_rule  # noqa: E402  a report that waits for the owner, and the pull request it names (#99)
import question  # noqa: E402  Claude Code's question dialog in a session's window (#124)
import backends  # noqa: E402  the backends sessions and builds are sent to, their checks and placements (#126)
import runs  # noqa: E402  the jobs of bosun run, which run in their caller's terminal (#128)
import trackers  # noqa: E402  the trackers, where work is queued from (#132)
import longjobs  # noqa: E402  a person's long-running jobs, outside the slots, their records and their pins (#143)
import boot  # noqa: E402  since when the host is up, and what came back after its boot (#151)
import load  # noqa: E402  the CPU and memory of each running job over its run (#159)
import store  # noqa: E402  the database the load is kept in (#166)
import push  # noqa: E402  Web Push: its key and the browsers subscribed (#158)
import github  # noqa: E402  Connect with GitHub: gh's device flow, its accounts, the repositories one sees (#132)

PORT = int(os.environ.get('BOSUN_WEB_PORT', '8642'))
BIND = os.environ.get('BOSUN_WEB_BIND', '127.0.0.1')
ROOT = os.environ.get('BOSUN_ROOT', '/var/tmp/bosun')   # as bosun's
W = ROOT + '/watch'
REPORTS = os.environ.get('BOSUN_REPORTS', '/var/tmp')   # where the sessions write their reports, as bosun's
BACKENDS_ROOT = ROOT   # where the backends' checks and the jobs' placements are recorded, under backends/ (#126)
LOGS = ROOT + '/logs'   # each build's own log, b<id>.log, as `bosun run-build` writes it (#59)
STATE_DIR = os.environ.get('BOSUN_WEB_STATE', ROOT + '/web')  # a trial may point it elsewhere
# The database of the load (#166), outside /var/tmp, which is cleaned. A trial, which has a root or a state of its own, has a
# database there too: only BOSUN_DB names another. Importing this file opens nothing: main() does.
DB = os.path.abspath(os.path.expanduser(os.environ.get('BOSUN_DB') or (
    STATE_DIR + '/bosun.db' if os.environ.get('BOSUN_ROOT') or os.environ.get('BOSUN_WEB_STATE') else '~/.local/state/bosun/bosun.db')))
SOCKS = {q: f'{ROOT}/{q}.sock' for q in ('builds', 'sessions', 'plans')}
CHECKOUT = os.environ.get('BOSUN_CHECKOUT', os.path.expanduser('~/Documents/github/watchbill'))
SIZES = os.environ.get('BOSUN_SIZES', 'feature enhancement defect').split()
KEEP = int(os.environ.get('BOSUN_KEEP', '50') or 50)   # finished jobs a queue keeps, as bosun's
HISTORY_ROWS = 300   # the newest finished activities the page is sent
# Claude Code keeps a session's transcript in a folder named after the path it was started in, all under PROJECTS (#170).
PROJECTS = os.path.expanduser('~/.claude/projects')
TRANSCRIPTS = os.environ.get('BOSUN_TRANSCRIPTS')   # one folder of transcripts, read in place of them all
ORG = '/etc/watchbill/organisation.yml'
LIMITS = ROOT + '/claude-limits.json'   # the plan's usage, as `bosun statusline` keeps it
PROC = os.environ.get('BOSUN_PROC') or '/proc'   # the process table the sessions outside the queues are found in
host = res.host   # this host's memory and cores; the tests set their own
SAMPLE_EVERY = 30
KEEP_DAYS = 7   # the longest range of the resource page
LOADS_MOST = 300   # the ended jobs whose lines one request of the page may ask for
TICK = 3
LOG_TICK = 1   # seconds between two reads of a log that is followed
KEEPALIVE = 15

ID_OF = {'builds': 'b', 'sessions': 's', 'plans': 'p'}
# bosun itself, which the page's Stop runs (bosun web says where it is)
BOSUN = os.environ.get('BOSUN_BIN') or shutil.which('bosun') or os.path.expanduser('~/.local/bin/bosun')
# The rpm command and the folder of its database, whose change (dnf installed or removed a package) has the wb installed
# read again; a trial may point them elsewhere.
RPM = os.environ.get('BOSUN_RPM') or 'rpm'
RPMDB = os.environ.get('BOSUN_RPMDB') or '/usr/lib/sysimage/rpm'
BOSUN_COMMIT = 'https://github.com/fa1k3n/bosun/commit/'
STOP_ANSWER = 8   # seconds the page waits for bosun stop; a session's clean end may take up to a minute more
JOB_RE = re.compile(r'^(\d+)\s+(queued|running|finished|skipped|allocating)\s+(.*)$')
LABEL_RE = re.compile(r'\[([^\]]*)\]')
WRAPPER_RE = re.compile(r'^\S*/bosun run-build ')   # bosun build runs a command under bosun run-build, which keeps its log


def day_of(t):
    return datetime.fromtimestamp(t).date().isoformat()


iso_epoch = eta.iso_epoch


def run_fields(j):
    """A job of bosun run (#128): the label the page shows, "<name> · <user>", its caller's user and its name, and its
    command as its record has it; {} for any other job. It runs in its caller's terminal: it has no window and no report."""
    who = runs.of_label(j.get('label'))
    if not who:
        return {}
    h = runs.hold_of(j.get('cmd'))
    rec = runs.record(h[2], ROOT) if h else None
    cmd = ' '.join(shlex.quote(str(x)) for x in rec['command']) if rec and isinstance(rec.get('command'), list) \
        else j.get('cmd', '')
    return {'label': f'{who[1]} · {who[0]}', 'caller': {'user': who[0], 'name': who[1]}, 'cmd': cmd}


def issue_of(label):
    """The issue a job is for: issue-<n>, plan-<n>, or a build <session>/<label> of one."""
    m = re.match(r'^(?:issue|plan)-(\d+)(?:/|$)', label)
    return int(m.group(1)) if m else None


_trackers = {'sig': None, 'ts': []}


def tracker_list():
    """The trackers (#132), read again when their file changes."""
    try:
        st = os.stat(trackers.path())
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = ('no file', os.environ.get('BOSUN_REPO'), os.environ.get('BOSUN_BOT'), trackers.path())
    if sig != _trackers['sig']:
        _trackers.update(sig=sig, ts=trackers.read()[0])
    return _trackers['ts']


def main_repo():
    """The repository of the tracker labelled issue: the issues of issue-<n> and plan-<n>, and the pull requests the
    watcher keeps (prs.tsv). None where no tracker is labelled issue."""
    t = trackers.main_of(tracker_list())
    return t['tracker'] if t else None


def tracker_of(label):
    """The tracker a job is of (#132), and the link to its issue: issue-<n>, plan-<n> and a build of either are the
    tracker labelled issue's; <label>-<n>, or a build of it, the tracker of that label's. (None, None) where none."""
    head = (label or '').split('/', 1)[0]
    ts = tracker_list()
    m = re.fullmatch(r'plan-(\d+)', head)
    t, n = (trackers.main_of(ts), int(m.group(1))) if m else trackers.of_session(ts, head)
    if not t:
        return None, None
    return t['tracker'], f"https://github.com/{t['tracker']}/issues/{n}"


def report_path(label):
    """A session's report, as the watcher reads it: wb-<n>-report.md for issue-<n>, <label>-report.md for another; None
    for a label that is no plain name ([A-Za-z0-9._-]+, not starting with a dot), from which no path is built."""
    if not re.fullmatch(r'[A-Za-z0-9._-]+', label or '') or label.startswith('.') or label == 'home':
        return None
    m = re.fullmatch(r'issue-(.*)', label)
    return f'{REPORTS}/wb-{m.group(1)}-report.md' if m else f'{REPORTS}/{label}-report.md'


def report_head(label, lines):
    """The first lines of a session's report, or None where there is none."""
    p = report_path(label)
    if not p:
        return None
    try:
        with open(p, encoding='utf-8', errors='replace') as f:
            return ''.join(x for x in (next(f, None) for _ in range(lines)) if x)
    except OSError:
        return None


WAITS_HEAD = wait_rule.HEAD   # the lines of a report the watcher reads for "waits for the owner", and the hover shows


def report_pr_of(label):
    """The pull request a session's report names, (repository, number), as waits.py reads it; None where none."""
    p = report_path(label)
    try:
        with open(p, encoding='utf-8', errors='replace') as f:
            return wait_rule.report_pr(f.read(), main_repo())
    except (OSError, TypeError):
        return None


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
    """The jobs of a queue as task-spooler lists them, None where it does not answer. A build it runs that still waits for
    room (backends.held_build, #153) is queued, with waiting: it has not started, and takes no slot."""
    out = tsp(queue, '-l')
    if out is None:
        return None
    jobs = parse_tsp_list(out, queue)
    for j in jobs:
        if queue == 'builds' and j['state'] == 'running' and backends.held_build(BACKENDS_ROOT, f"b{j['id']}") is not None:
            j.update(state='queued', waiting=True)
    return jobs


def parse_tsp_list(out, queue):
    """The jobs of tsp -l: id, state, label and command; a finished one's exit and time run."""
    jobs = []
    for line in out.splitlines()[1:]:
        m = JOB_RE.match(line)
        if not m:
            continue   # a command of several lines spans several; only a line with an id and a state is a job
        # The label is the [...] that opens the command column, right after the times column: a finished job has its
        # output, exit and times before it, a running or queued one only its output. A command may hold [ ... ] of
        # its own ([ "$i" = 30 ]), and a job queued with no label has none, so it is never looked for further on.
        n = 3 if m.group(2) == 'finished' else 1
        f = m.group(3).split(None, n)
        pre, rest = f[:n], f[n] if len(f) > n else ''
        lm = LABEL_RE.match(rest)
        label = lm.group(1) if lm else ''
        cmd = WRAPPER_RE.sub('', rest[lm.end():] if lm else rest)
        j = {'queue': queue, 'id': int(m.group(1)), 'state': m.group(2), 'label': label, 'cmd': cmd}
        if pre and pre[0].startswith('/'):
            j['out'] = pre[0]   # task-spooler's output file of the job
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


def parse_tsp_info(out):
    """tsp -i of a job: when it was queued, started and ended, and its exit status."""
    info = {}
    for line in out.splitlines():
        k, sep, v = line.partition(': ')
        if sep and k in ('Command', 'Enqueue time', 'Start time', 'End time', 'Exit status'):
            info.setdefault(k, v.strip())
    return {'enqueued': tsp_time(info.get('Enqueue time', '')), 'start': tsp_time(info.get('Start time', '')),
            'end': tsp_time(info.get('End time', '')), 'exit_status': info.get('Exit status')}


def tsp_info(j):
    """tsp -i of a job, kept while the job stays in the same state."""
    key = (j['queue'], j['id'], j['state'], j['label'], j['cmd'])
    with _info_lock:
        if key in _info_cache:
            return _info_cache[key]
    out = tsp(j['queue'], '-i', str(j['id']))
    res = parse_tsp_info(out or '')
    if out is None:   # no answer: nothing is known, and it is asked again
        return {**res, 'lost': True}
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


def capture(label, at=None):
    """The lines of a session's window, with their colours, as tmux shows them; None where it has none. at: the window's
    number, where its name may be another's."""
    try:
        r = subprocess.run(['tmux', 'capture-pane', '-p', '-e', '-t', at or f'watchbill:{label}'],
                           capture_output=True, text=True, errors='replace', timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.split('\n') if r.returncode == 0 else None


# A session on a backend over ssh (#126): its pane is read there, and kept a few seconds, as the page asks again at
# each update while the pane is open; an answer of none (the backend asleep or away) is kept as long.
REMOTE_PANE_KEEP = 10   # seconds
_remote_panes = {}


def capture_on(host, label, at=None):
    """The lines of a session's window on a backend over ssh, as capture() gives this machine's; None where the backend
    does not answer or the window is not there. at: the window's number, where its name may be another's."""
    key, t = (host, at or label), time.time()
    got = _remote_panes.get(key)
    if got and t - got[0] < REMOTE_PANE_KEEP:
        return got[1]
    try:
        r = subprocess.run([*backends.SSH, host, 'tmux', 'capture-pane', '-p', '-e', '-t',
                            backends.quote(at or f'watchbill:{label}')], capture_output=True, text=True, errors='replace',
                           timeout=10, stdin=subprocess.DEVNULL)
        lines = r.stdout.split('\n') if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        lines = None
    if len(_remote_panes) > 200:
        _remote_panes.clear()
    _remote_panes[key] = (t, lines)
    return lines


def remote_of(queue, ident):
    """The backend over ssh a session, build or planner round (#147) was placed on: (name, user@host), or None where it
    runs here."""
    if queue not in ('sessions', 'builds', 'plans'):
        return None
    entries, there = backends.load()
    if not there:
        return None
    name = backends.placed(BACKENDS_ROOT).get(f"{queue[0]}{ident}")
    raw = dict(entries).get(name)
    return None if raw is None or backends.is_local(raw) else (name, raw['host'])


def attach_line(host, label):
    """The command that reaches a session's window from a terminal: ssh to where it runs, and tmux attach there."""
    return f'ssh -t {host} tmux attach -t watchbill:{label}'


def ssh_host():
    """This host's short name, as the page shows it: where a session's window is reached over ssh."""
    return os.uname().nodename.split('.')[0]


def windows():
    try:
        r = subprocess.run(['tmux', 'list-windows', '-t', 'watchbill', '-F', '#{window_name}'],
                           capture_output=True, text=True, timeout=5)
        return set(r.stdout.split())
    except (OSError, subprocess.TimeoutExpired):
        return set()


def window_ids():
    """The windows of tmux's server, "<its pid> <window's number>" each, as bosun's window_there reads them."""
    try:
        r = subprocess.run(['tmux', 'list-windows', '-a', '-F', '#{pid} #{window_id}'], capture_output=True, text=True,
                           timeout=5)
        return set(r.stdout.splitlines())
    except (OSError, subprocess.TimeoutExpired):
        return set()


def left_open(plans):
    """The finished jobs of the plans queue whose window is still open (#173), {id: the window's number}, from the record
    bosun keeps of a round, <label>-p<id>.round: "<start> <tmux server's pid> <window> <plan> <when its job ended>", and
    after them, for a round on a backend over ssh (#147), the backend's name and its host; its window is looked for there
    (remote_open). A record of before, with no host, is this machine's."""
    kept, far = {}, {}
    for j in plans:
        if j['state'] != 'finished' or not PLAIN_LABEL.match(j['label'] or ''):
            continue
        try:
            with open(f"{W}/{j['label']}-p{j['id']}.round", encoding='utf-8', errors='replace') as f:
                r = f.read().split()
        except OSError:
            continue
        if len(r) == 5:
            kept[j['id']] = (f'{r[1]} {r[2]}', r[2])
        elif len(r) == 7 and r[4] != '-':
            far[j['id']] = (r[6], f'{r[1]} {r[2]}', r[2])
    there = window_ids() if kept else ()
    out = {i: w for i, (key, w) in kept.items() if key in there}
    out.update({i: w for i, (host, key, w) in far.items() if key in remote_windows(host)})
    return out


def round_host(j):
    """The host over ssh of a finished planner round's window, from its record (#147); None where it is this machine's."""
    try:
        with open(f"{W}/{j['label']}-p{j['id']}.round", encoding='utf-8', errors='replace') as f:
            r = f.read().split()
    except (OSError, TypeError):
        return None
    return r[6] if len(r) == 7 else None


def remote_windows(host):
    """The windows of tmux's server on a backend over ssh, as window_ids() gives this machine's; kept as a pane is, and
    none where the backend does not answer."""
    key, t = (host, None), time.time()
    got = _remote_panes.get(key)
    if got and t - got[0] < REMOTE_PANE_KEEP:
        return got[1]
    try:
        r = subprocess.run([*backends.SSH, host, 'tmux', 'list-windows', '-a', '-F', backends.quote('#{pid} #{window_id}')],
                           capture_output=True, text=True, errors='replace', timeout=10, stdin=subprocess.DEVNULL)
        ids = set(r.stdout.splitlines()) if r.returncode == 0 else set()
    except (OSError, subprocess.TimeoutExpired):
        ids = set()
    _remote_panes[key] = (t, ids)
    return ids


def tmux_panes():
    return outside.panes_default()


# ---- the sessions outside the queues (#66) ----

OUTSIDE = outside.Tracker()
_outside_lock = threading.Lock()


def outside_now(now):
    """The sessions running outside the queues, with what the server has seen of them over time (since when idle, since
    when suspended). Each pass of the page and of the sampler looks."""
    e = outside.scan(PROC, tsp=lambda *a: tsp(*a), panes=lambda: tmux_panes())
    with _outside_lock:
        OUTSIDE.observe(e, now)
        OUTSIDE.last = OUTSIDE.add(e)   # for the load and a pane, with what is known over time, and the warnings collect adds
        return OUTSIDE.last


def doing_now(jobs, now):
    """(what each running session and planner round does, by its window (watchbill:<label>); the heavy builds outside the
    builds queue), from the process table and tmux's panes as they are now (outside.py, #153). jobs: the builds queue's.
    Nothing is kept between passes."""
    procs = outside.read(PROC)
    heavy = outside.builds_now(tsp=lambda *a: tsp(*a), procs=procs)
    return outside.doing(procs, outside.parse_panes(tmux_panes()), heavy, jobs, now), heavy


def build_ref(b):
    return {'key': f"outside/{b['pid']}", 'queue': 'outside', 'id': b['pid'], 'label': b['cmd'], 'state': 'running',
            'icons': []}


def outside_ref(o):
    return {'key': f"outside/{o['pid']}", 'queue': 'outside', 'id': o['pid'], 'label': o['cmd'], 'state': o['state'],
            'icons': ['ollama'] if o['kind'] == 'ollama' else ['claude'], 'rss': o['rss']}


# ---- a person's long-running jobs (#143): their records under ROOT/long, and whether each runs, from the process table ----

def long_now():
    """Each long-running job as the page shows it: its person, label, command, since when, backend, unit, whether it
    runs, its memory and CPU time, and whether it is pinned. Worked out from the records and /proc on each pass."""
    out = []
    for j in longjobs.jobs(longjobs.records(ROOT), longjobs.running(PROC)):
        out.append({'user': j['user'], 'label': j['label'], 'cmd': longjobs.shown_command(j), 'cwd': j['cwd'],
                    'start': j['start'], 'backend': j['backend'], 'unit': j['unit'], 'running': j['running'],
                    'rss': j['rss'], 'cpu': j['cpu'], 'pinned': j['pinned'], 'restart': j['restart'],
                    'log': os.path.join(ROOT, 'logs', j['unit'] + '.log')})   # beside the builds' logs
    return out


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


def parse_prs(text):
    prs = []
    for line in text.splitlines():
        f = line.split('\t')
        if len(f) >= 6:
            prs.append({'number': int(f[0]), 'branch': f[1], 'head': f[2], 'state': f[3],
                        'merged': iso_epoch(f[4]) if f[4] else None, 'closed': iso_epoch(f[5]) if f[5] else None})
    return prs


LOG = Reread(W + '/watch.log', eta.parse_log)
ISSUES = Reread(W + '/issues', eta.parse_issues)
PRS = Reread(W + '/prs.tsv', parse_prs)
REPORT_PRS = Reread(W + '/' + wait_rule.FILE, wait_rule.parse)   # the pull requests the waiting reports name (#99)


def json_or(default):
    def parse(text):
        try:
            return json.loads(text) if text.strip() else default
        except ValueError:
            return default
    return parse


# What the watcher keeps for the charts of quality (web/kpi.py says what each holds).
KPI_ISSUES = Reread(W + '/kpi/issues.json', json_or([]))
KPI_FOUND = Reread(W + '/kpi/found-in.json', json_or({}))
KPI_COMMENTS = Reread(W + '/kpi/comments.json', json_or({}))


def pr_of_report(label):
    """The pull request a session's report names, with its state as the watcher's pass keeps it in report-prs.tsv
    (waits.py); None where the report names none. Its state is None until the watcher has asked."""
    ref = report_pr_of(label)
    if not ref:
        return None
    return {'repo': ref[0], 'number': ref[1], 'state': (REPORT_PRS.get().get(ref) or {}).get('state')}


def number_gone(label, start):
    """A label that names no issue but ends with a number its report names (look-727, "#727"; waits.py): that pull
    request of the watched repository was merged or closed after the session began, or that issue is closed (#109).
    From the watcher's list of pull requests and its issues file; False where neither knows the number."""
    p = report_path(label)
    try:
        with open(p, encoding='utf-8', errors='replace') as f:
            n = wait_rule.label_number(label, f.read())
    except (OSError, TypeError):
        return False
    if n is None:
        return False
    for pr in PRS.get():
        if pr['number'] == n:
            return pr['state'] in ('MERGED', 'CLOSED') and (pr['merged'] or pr['closed'] or 0) > (start or 0)
    return (ISSUES.get().get(str(n)) or {}).get('state') == 'CLOSED'


def pr_of(n):
    """As bosun's pr_of: the first pull request (the newest) whose branch is issue-<n>-…."""
    for p in PRS.get():
        if p['branch'].startswith(f'issue-{n}-'):
            return {**p, 'url': f'https://github.com/{main_repo()}/pull/{p["number"]}'}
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


# ---- the sessions of the log (the forecast's rule is in eta.py) ----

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
    def __init__(self, root, every=False):
        """The transcripts of one folder, or with every=True those of each folder in it, as ~/.claude/projects has them."""
        self.root, self.every = root, every
        self.files = {}      # path -> {offset, sid, sub, folder, first, last, days{(day, model): [4]}, hours{(hour, model): n},
        #                              models{model: [4]}}
        self.lock = threading.Lock()
        self.ready = False
        self.scanned = 0

    def paths(self):
        """(path, session, whether a subagent's, folder) of each transcript; the folder is None where one alone is read."""
        if not self.every:
            return self.paths_in(self.root, None)
        try:
            folders = [(e.path, e.name) for e in os.scandir(self.root) if e.is_dir()]
        except OSError:
            return []
        return [x for path, name in folders for x in self.paths_in(path, name)]

    def paths_in(self, root, folder):
        out = []
        try:
            for e in os.scandir(root):
                if e.is_file() and e.name.endswith('.jsonl'):
                    out.append((e.path, e.name[:-6], False, folder))
                elif e.is_dir():
                    sub = os.path.join(e.path, 'subagents')
                    if os.path.isdir(sub):
                        for s in os.scandir(sub):
                            if s.is_file() and s.name.endswith('.jsonl'):
                                out.append((s.path, e.name, True, folder))   # a subagent's tokens are its session's
        except OSError:
            pass
        return out

    def scan(self):
        for path, sid, sub, folder in self.paths():
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            f = self.files.get(path)
            if f is None or size < f['offset']:
                f = {'offset': 0, 'sid': sid, 'sub': sub, 'folder': folder, 'first': None, 'last': None, 'days': {},
                     'hours': {}, 'models': {}}
            if size == f['offset']:
                with self.lock:
                    self.files[path] = f
                continue
            # Work on a copy, so that summary() never sees a file's counts half added.
            f = {**f, 'days': {k: v[:] for k, v in f['days'].items()}, 'hours': dict(f['hours']),
                 'models': {k: v[:] for k, v in f['models'].items()}}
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
                        h = (int(t // 3600 * 3600), x['model'])
                        f['hours'][h] = f['hours'].get(h, 0) + billed(x['usage'])
            except OSError:
                continue
            with self.lock:
                self.files[path] = f
        with self.lock:
            self.ready = True
            self.scanned = len(self.files)

    def window(self, now, seconds):
        """The tokens (input, cache writes, output) by model of the hours that began within the last seconds: a
        window of whole hours, so up to an hour more than it says."""
        cut = (now - seconds) // 3600 * 3600
        out = {}
        with self.lock:
            for f in self.files.values():
                for (h, m), n in f['hours'].items():
                    if h >= cut:
                        out[m] = out.get(m, 0) + n
        return out

    def summary(self):
        """Tokens per day and model, and per session: its first timestamp, its folder and its tokens by model."""
        days, sessions = {}, {}
        with self.lock:
            for f in self.files.values():
                for (d, m), v in f['days'].items():
                    acc = days.setdefault(d, {}).setdefault(m, [0, 0, 0, 0])
                    for i in range(4):
                        acc[i] += v[i]
                s = sessions.setdefault(f['sid'], {'first': None, 'folder': f['folder'], 'models': {}})
                if not f['sub']:
                    s['first'] = f['first']
                for m, v in f['models'].items():
                    acc = s['models'].setdefault(m, [0, 0, 0, 0])
                    for i in range(4):
                        acc[i] += v[i]
        return days, sessions


TOKENS = Tokens(TRANSCRIPTS) if TRANSCRIPTS else Tokens(PROJECTS, every=True)

SH_RE = re.compile(r'^\S*/?bosun run-session .*? -- (?:\S*/)?(?:ba|da|z)?sh -l?c (.*)$', re.S)   # a session's line of shell
CD_RE = re.compile(r'\s*cd\s+("[^"]*"|\'[^\']*\'|[^\s;&|"\']+)\s*(?:&&|;)')   # the cd it begins with
# a later cd, or another way to another folder; one in a prompt's words only makes it less sure
CD_LATER_RE = re.compile(r'(?<![\w./-])(?:cd|pushd)(?=[\s;&|)]|$)|\benv\s[^;&|]*(?:-C|--chdir)|\s(?:--worktree|-w)\b')


def started_in(j):
    """Where a job's Claude Code starts: (path, whether it is sure), or (None, False) where it is not known. A window opens
    in the checkout, and the pane says no more than that; a session of another repository goes to its own with the cd its
    command begins with (a tracker's command, `cd <repository> && ...`), which is what is read here. A session with no cd
    is in the checkout unless what it runs goes elsewhere, so that is not sure."""
    cmd = j.get('cmd') or ''
    if j.get('queue') == 'plans':
        return CHECKOUT, True
    if not re.match(r'\S*/?bosun run-session ', cmd):
        return None, False   # known from the log alone, or run in its caller's terminal (#128)
    m = SH_RE.match(cmd)
    line = m.group(1) if m else ''
    cd = CD_RE.match(line)
    if CD_LATER_RE.search(line[cd.end():] if cd else line):
        return None, False   # it goes on to another folder, or to one this does not read
    if not cd:
        return CHECKOUT, False
    path = cd.group(1)
    if path[0] != "'":
        path = re.sub(r'^"?(?:\$HOME|\$\{HOME\})(?=/|"|$)', lambda _: os.path.expanduser('~'), path).strip('"')
        if '$' in path or '`' in path:
            return None, False
        if cd.group(1)[0] != '"':
            path = os.path.expanduser(path)
    return os.path.join(CHECKOUT, path.strip("'")), True


def folder_of(path):
    """The name of the folder Claude Code keeps the transcripts of a path in."""
    return re.sub(r'[^A-Za-z0-9]', '-', os.path.realpath(path))


def elsewhere():
    """The sessions and planner rounds (#147) placed on a backend over ssh (#126), as (queue, id): their transcripts are
    there, not here. One placed on a backend the file no longer names is taken to have run there too."""
    here = {name for name, raw in backends.load()[0] if backends.is_local(raw)} | {backends.this_host()}
    queue = {'s': 'sessions', 'p': 'plans'}
    return {(queue[job[0]], int(job[1:])) for job, name in backends.placed(BACKENDS_ROOT).items()
            if job[0] in queue and name not in here}


def transcripts_of(sessions_, plans, logged, sessions, outs=()):
    """The transcript of each job that ran here: {(queue, id): session}, and of each session outside the queues (outs,
    outside_jobs), {('outside', pid, start): session}. All the jobs are matched at once, so that one's transcript is
    never shown as another's."""
    away, jobs = elsewhere(), []
    for j, late in [(j, False) for j in [*sessions_, *plans]] + [(j, True) for j in logged]:
        if j['state'] in ('running', 'finished') and (j['queue'], j['id']) not in away:
            path, sure = started_in(j)
            jobs.append(((j['queue'], j['id']), j.get('start'), folder_of(path) if path else None, sure, late))
    # a session outside: in the folder its claude runs in, alone, from its claude's start (outside_jobs)
    jobs += [(key, at, folder_of(path), True, False) for key, at, path in outs if path]
    return match_sessions(jobs, sessions)


def outside_jobs(outs, gone):
    """The sessions outside the queues as transcripts_of takes them (#179): (key, from when, folder) each, of those that
    run (outs, outside.py's) and those that ended (gone, outside.ended's). Its transcript begins after its claude, and is
    in the folder its claude runs in: from the process table while it runs (before its claude is seen, the wb's own start
    and folder), from the watcher's log once it ended. A run whose folder is not known (an Ollama runner, a run logged
    before the folder was) is matched to none: no tokens rather than another's."""
    return [(('outside', o['pid'], o['start']), o.get('claude') or o['start'], o.get('folder')) for o in outs
            if o['kind'] != 'ollama'] + \
        [(('outside', g['pid'], g['start']), g.get('claude') or g['start'], g.get('folder')) for g in gone]


def outside_job(e, matched, sessions):
    """A session outside the queues as a job of the page (#179), running or ended (e: outside.py's, or of the watcher's
    log): its kind (plan for a wb start planner, else session) and its activity, as outside.activity says them, and the
    models and tokens of its transcript."""
    kind, label = outside.activity(e)
    key = ('outside', e['pid'], e['start'])
    ms = sessions[matched[key]]['models'] if key in matched else None
    j = {'queue': 'outside', 'id': f"{e['pid']}@{e['start']}", 'pid': e['pid'], 'kind': kind, 'outside': True, 'label': label, 'cmd': e['cmd'], 'issue': None,
         'tracker': None, 'labels': [], 'start': e['start'], 'icons': ['ollama'] if e['kind'] == 'ollama' else ['claude'],
         'models': by_use(ms or {})}
    if ms is not None:
        j['tokens'] = sum(billed(v) for v in ms.values())
        j['cache_read'] = sum(v[2] for v in ms.values())
    return j


def outside_running(o, matched, sessions):
    """The row in Running of a session outside the queues (#179): a session's, with its terminal, its memory, whether it
    is suspended, its warnings, and of a wb start of a role seen three times its median and ETA (#109). No Stop: it is not
    Bosun's to stop (#66)."""
    r = {**outside_job(o, matched, sessions), 'state': 'running', 'terminal': o['terminal'], 'rss': o['rss'],
         'folder': o.get('folder'), 'window': None, 'warnings': o.get('warnings', [])}
    r.update({k: o[k] for k in ('median', 'eta', 'over', 'suspended_since') if k in o})
    if o['state'] == 'suspended':
        r['suspended'] = True
    return r


def outside_ended(g, matched, sessions):
    """The entry in History of an outside wb start that ended (#179), from the watcher's log (outside.ended): from its
    start to the pass that saw it gone. Its exit is not known: it "ended"."""
    argv = outside.words_of(g['cmd'])
    e = {'pid': g['pid'], 'start': g['start'], 'cmd': g['cmd'], 'kind': 'wb', 'role': outside.role_of(argv),
         'plan': outside.plan_of(argv)}
    return {**outside_job(e, matched, sessions), 'state': 'finished', 'end': g['end'], 'run': max(0, g['end'] - g['start']),
            'exit': None, 'outcome': 'ended'}


def match_sessions(jobs, sessions):
    """A transcript is a job's when its first timestamp is within 2 minutes after the job's start. A session's
    transcript begins some seconds after its job (its command starts, then is given its first words; 1 to 3 seconds for
    nearly all), so where two could match, the pair nearest 2 seconds after is taken; a transcript is one job's at most.
    A job is (key, start), or (key, start, folder, sure, late) (#170). Where the folder of its transcript is known, one
    there is taken before any elsewhere, by a job that is sure of it first, which takes none elsewhere. Of jobs whose
    transcripts are in one folder, the one that started first has the one that began first. late is a job known from the
    watcher's log alone: its start is that of the watcher's pass, some time after its own, so its transcript may begin 2
    minutes before it as well, it is put in order only with others of the log, and it is served last; one sure of its folder only with others that are."""
    pairs, start, kind = [], {}, {}
    for key, at, *where in jobs:
        folder, sure, is_late = where or (None, False, False)
        if at is None:
            continue
        start[key] = at
        kind[key] = 'late' if is_late else 'sure' if sure else 'presumed'
        for sid, s in sessions.items():
            # a start is in whole seconds: a second or two before it may be rounding
            if s['first'] is not None and (-120 if is_late else -2) <= s['first'] - at <= 120:
                own = folder is not None and s.get('folder') in (folder, None)   # None: one folder alone is read
                if own or not sure:
                    rank = 3 if is_late else 2 if not own else 0 if sure else 1
                    pairs.append((rank, abs(s['first'] - at - 2), key, sid))
    pairs.sort()
    got, used = {}, set()
    for _, _, key, sid in pairs:
        if key not in got and sid not in used:
            got[key] = sid
            used.add(sid)
    # Two started within seconds of each other may have each other's by the nearness alone: they are put in order.
    first = {sid: s['first'] for sid, s in sessions.items()}
    order = sorted(got, key=lambda k: start[k])

    def near(key, sid):
        return (-120 if kind[key] == 'late' else -2) <= first[sid] - start[key] <= 120

    crossed = True
    while crossed:   # each swap puts two in order, so it ends
        crossed = False
        for i, a in enumerate(order):
            for b in order[i + 1:]:
                if start[b] - start[a] > 240:
                    break   # no transcript is near both
                x, y = got[a], got[b]
                same = kind[a] == kind[b] and sessions[x].get('folder') == sessions[y].get('folder')
                if same and start[a] < start[b] and first[x] > first[y] and near(a, y) and near(b, x):
                    got[a], got[b] = y, x
                    crossed = True
    return got


def billed(v):
    """The tokens a table shows: input, cache writes and output; cache reads are shown apart."""
    return v[0] + v[1] + v[3]


# ---- runners and resources ----

def read_org():
    """The runners of organisation.yml: whether each is local, its uses: list and its planner's model. A small
    reader of this one shape; bosun takes no YAML library."""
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
    is a container; a bosun session is Claude; a planner round takes its runner from its plan's newest stamp (else the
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


# ---- the resources ----

def kind_of(label):
    """A build's kind: its label's last part, its numbers as # (issue-11/suite is a suite, wb-704-review a wb-#-review)."""
    return re.sub(r'\d+', '#', label.rsplit('/', 1)[-1])


def job_medians(queues):
    """The median of a build of each kind, from the runs of its kind that ended well, and of a planner round, from
    every round that ended, of the finished jobs the queues keep. A build of a kind with none has no median: the
    builds differ too much for the median of all of them to say anything of one."""
    kinds = {}
    for j in queues['builds']:
        if j['state'] == 'finished' and j.get('exit') == '0' and j.get('run'):
            kinds.setdefault(kind_of(j['label']), []).append(j['run'])
    rounds = [j['run'] for j in queues['plans'] if j['state'] == 'finished' and j.get('run')]
    return {k: eta.median(v) for k, v in kinds.items()}, eta.median(rounds) if rounds else None


def box(job, median, now):
    """How far a running job is, for its box: the fill (in steps of 5 per cent, so the state changes only as often:
    the page moves it on between pushes by the same rule), whether it is past its median, the median and the ETA."""
    f, over = res.fill(job.get('start'), median, now)
    return {'fill': None if f is None else round(f * 20) / 20, 'over': over, 'median': median,
            'eta': job['start'] + median if f is not None else None}


def resource_list(running, queued, sl, fit, conf, last, claude, now, recent=(), outs=(), room=None, heavy=()):
    """Each resource: its capacity, what holds it now, what waits for it, and its warning where it is over a
    threshold of the settings (resources.py's warn_*; the host's from the last sample, its 5-minute load, and the
    swap-in rates of the last three samples). The host's
    memory and cores are held by the needs the jobs declare; Claude by the jobs that use it; each queue's slots by its
    running jobs; Ollama, a GPU and a HIL rig, where a job or a runner names them, by the jobs that use them
    (capacity 1). The sessions outside the queues (outs) hold memory, cores (but a suspended one), Claude, and a slot
    of the sessions queue each; an Ollama runner outside, its memory and Ollama. room: the sessions' slots that fit beside
    them. heavy: the heavy builds outside the queue (#153), each in a slot of the builds queue."""
    mem_total, cpus = host()
    ref = lambda j: {'key': f"{j['queue']}/{j['id']}", 'queue': j['queue'], 'id': j['id'], 'label': j['label'],
                     'icons': j.get('icons', [])}

    def need(j, what):
        return conf[f"{j['queue']}_{what}"]
    out = []
    total = last.get('mem_total') or mem_total
    avail = last.get('mem_available', total - last['mem_used'] if last.get('mem_used') is not None else None)
    rates = res.swapin_rates(list(recent))
    for name, title, what, cap, unit, use in (
            ('memory', 'Memory', 'memory_gb', round(mem_total / res.GIB, 1), 'GiB',
             round(last['mem_used'] / res.GIB, 1) if last.get('mem_used') is not None else None),
            ('cores', 'Cores', 'cores', cpus, 'cores', last.get('load5'))):
        hold = [{**ref(j), 'need': need(j, what)} for j in running]
        hold += [{**outside_ref(o), 'need': conf[f'sessions_{what}'] if o['slot'] else None} for o in outs
                 if name == 'memory' or (o['slot'] and o['state'] == 'running')]
        warn = (res.warn_memory(avail, total, rates, conf)
                if name == 'memory' else res.warn_cores(last.get('load5'), cpus, conf))
        out.append({'name': name, 'title': title, 'kind': 'host', 'unit': unit, 'capacity': cap,
                    'reserve': conf[f'reserve_{what}'], 'declared': conf[f'reserve_{what}'] + sum(h['need'] or 0 for h in hold),
                    'use': use, 'holders': hold, 'waiters': [{**ref(j), 'need': need(j, what)} for j in queued],
                    'warning': warn})
        if name == 'memory':
            out[-1].update(available=round(avail / res.GIB, 1) if avail is not None else None,
                           swapin=round(rates[-1], 1) if rates and rates[-1] is not None else None,
                           warn_swapin_per_s=conf['warn_swapin_per_s'])
    uses = lambda j, n: n in j.get('icons', [])
    out.append({'name': 'claude', 'title': 'Claude', 'kind': 'claude', 'unit': '%', 'capacity': 100, **claude,
                'warning': res.warn_claude(claude, conf),
                'holders': [ref(j) for j in running if uses(j, 'claude')] + [outside_ref(o) for o in outs if o['slot']],
                'waiters': [ref(j) for j in queued if uses(j, 'claude')]})
    for q in SOCKS:
        out.append({'name': q, 'title': f'{q.capitalize()} slots', 'kind': 'slots', 'unit': 'slots', 'capacity': sl.get(q),
                    'fits': fit.get(q), 'by_hand': conf[f'{q}_slots'] is not None,
                    'need': {'memory_gb': conf[f'{q}_memory_gb'], 'cores': conf[f'{q}_cores']},
                    'holders': [ref(j) for j in running if j['queue'] == q],
                    'waiters': [ref(j) for j in queued if j['queue'] == q],
                    'warning': res.warn_queue([j for j in queued if j['queue'] == q], conf, now)})
        if q == 'sessions':
            ws = [{'level': 'warn', 'text': t} for o in outs for t in o.get('warnings', [])]
            out[-1].update(outside=[outside_ref(o) for o in outs if o['slot']], room=room,
                           warning=res.worst(out[-1]['warning'], *ws))
        if q == 'builds':
            out[-1].update(outside=[build_ref(b) for b in heavy], room=max(0, (sl.get(q) or 0) - len(heavy)))
    runners, _ = org()
    named = {u.lower() for r in runners.values() for u in r.get('uses', [])}
    if any(r.get('local') for r in runners.values()) or any(o['kind'] == 'ollama' for o in outs):
        named.add('ollama')
    named |= {n for j in running + queued for n in j.get('icons', []) if n not in ('claude', 'container')}
    for n in sorted(named):
        out.append({'name': n, 'title': {'ollama': 'Ollama', 'gpu': 'GPU', 'hil': 'HIL rig'}.get(n, n), 'kind': 'use',
                    'unit': 'jobs', 'capacity': 1, 'warning': None,
                'holders': [ref(j) for j in running if uses(j, n)] + [outside_ref(o) for o in outs if n == 'ollama' and
                                                                      o['kind'] == 'ollama'],
                    'waiters': [ref(j) for j in queued if uses(j, n)]})
    return out


def claude_use(conf, now):
    """Claude's usage: the plan's own per cent of each window where `bosun statusline` kept it, else the tokens of each
    window against the budget of the settings. The tokens of each window by model are given either way. Where the plan's
    was written over a day ago, what to set to have it again (#188); with none, the page says what to set beside the budget."""
    t5, t7 = TOKENS.window(now, 5 * 3600), TOKENS.window(now, 7 * 86400)
    kept = res.read_limits(LIMITS)
    plan = res.limits(kept, now)
    out = {'source': 'plan' if plan else 'budget', 'tokens_5h': t5, 'tokens_7d': t7,
           'budget_5h': conf['claude_budget_5h'], 'budget_7d': conf['claude_budget_7d'],
           'unwritten': res.unwritten(kept, now)}
    if plan:
        out['five_hour'] = plan.get('five_hour')
        out['seven_day'] = plan.get('seven_day')
    else:
        out['five_hour'] = {'used': res.budget_share(sum(t5.values()), conf['claude_budget_5h'])}
        out['seven_day'] = {'used': res.budget_share(sum(t7.values()), conf['claude_budget_7d'])}
    return out


# ---- samples ----

def claude_sample(r, now):
    """Claude's figures of a sample, of the last state's resource. That state is built only while the page is open, so
    a figure's age is judged here, against now: one read over an hour ago is of then, not of this sample (#188)."""
    out = {}
    for k, w in (('claude5', 'five_hour'), ('claude7', 'seven_day')):
        x = r.get(w) or {}
        if x.get('used') is not None and not (x.get('as_of') is not None and now - x['as_of'] > res.STALE_S):
            out[k] = x['used']
    return out


class Samples:
    """The host's samples of the last 7 days, in memory, and kept in the database (#166). Where that cannot be opened, they
    begin with those of samples.jsonl, where they were before."""
    def __init__(self, kept):
        self.store, self.lock = kept, threading.Lock()
        self.data = deque()
        self.adopt()
        if not self.data:
            try:
                self.data.extend(kept.file(time.time() - KEEP_DAYS * 86400))
            except OSError as e:
                print(f'bosun web: {e}', file=sys.stderr)

    def adopt(self):
        """Take what the database has, and give it what it has not: it may have been opened late, or be a new one."""
        now = time.time()
        kept = {s['t']: s for s in self.store.hosts(now - KEEP_DAYS * 86400)}
        with self.lock:
            mine = {s['t']: s for s in self.data}
            self.data = deque(s for _, s in sorted({**kept, **mine}.items()))
        for t in sorted(set(mine) - set(kept)):
            if t >= now - self.store.host_days * 86400:
                self.store.host(mine[t])

    def take(self, counts, more=None):
        s = {'t': int(time.time()), **(more or {})}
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
            s['mem_available'] = mem['MemAvailable']
            s['mem_total'] = mem['MemTotal']
            s['swap_used'] = mem['SwapTotal'] - mem['SwapFree']
            s['swap_total'] = mem['SwapTotal']
        except (OSError, KeyError, ValueError, IndexError):
            pass
        try:   # the pages swapped in and out since the host started: their rate is worked out between samples
            with open('/proc/vmstat') as f:
                for line in f:
                    k, _, v = line.partition(' ')
                    if k in ('pswpin', 'pswpout'):
                        s[k] = int(v)
        except (OSError, ValueError):
            pass
        s['slots'] = counts
        self.store.host(s)
        with self.lock:
            self.data.append(s)
            cut = time.time() - KEEP_DAYS * 86400
            while self.data and self.data[0]['t'] < cut:
                self.data.popleft()

    def series(self, hours):
        """The samples of the last hours, in at most 300 buckets, each holding the highest value in it; but memory
        available, the lowest (a sample of before it was kept: the total less used). The swap-in rate (pages a second,
        res.swapin_rate) is a sample's against the one before, the highest of the bucket; a sample with no pswpin (of
        before it was kept) has none, so the chart's line starts at the second sample that has it. Also the last
        sample, and the last three, of which the memory's warning takes the last two rates."""
        step = max(SAMPLE_EVERY, int(hours * 3600 / 300))
        cut = (time.time() - hours * 3600) // step * step   # buckets on fixed bounds, so a bucket changes only when a sample lands in it
        buckets = {}
        with self.lock:
            rows = [s for s in self.data if s['t'] >= cut]
        prev = None
        for s in rows:
            b = buckets.setdefault(int((s['t'] - cut) // step), {'t': int(cut + (s['t'] - cut) // step * step)})
            avail = s.get('mem_available', s['mem_total'] - s['mem_used'] if 'mem_total' in s and 'mem_used' in s else None)
            if avail is not None:
                b['mem_available'] = min(b.get('mem_available', avail), avail)
            rate = res.swapin_rate(prev, s) if prev else None
            if rate is not None:
                b['swapin'] = round(max(b.get('swapin', 0), rate), 1)
            prev = s
            for k in ('load1', 'load5', 'mem_used', 'swap_used', 'claude5', 'claude7'):
                if k in s:
                    b[k] = max(b.get(k, 0), s[k])
            for k in ('mem_total', 'swap_total'):
                if k in s:
                    b[k] = s[k]
            for kind in ('slots', 'uses'):
                for q, n in (s.get(kind) or {}).items():
                    b.setdefault(kind, {})[q] = max(b.get(kind, {}).get(q, 0), n)
        out = [buckets[k] for k in sorted(buckets)]
        last = rows[-1] if rows else None
        return {'hours': hours, 'step': step, 'points': out, 'last': last, 'recent': rows[-3:]}


SAMPLES = None


# ---- the state of the page ----

def waits(log):
    """Time waiting for a person: from "issue-<n>: finished (#<n> waits for the owner)", or from its report that waits
    for the owner, to the next start of issue-<n>."""
    open_, done = {}, []
    for ln in log:
        m = re.match(r'^issue-(\d+): (finished \((?:#\d+|report\):) waits for the owner|started as)', ln['text'])
        if not m:
            continue
        n = int(m.group(1))
        if m.group(2).startswith('finished'):
            open_[n] = ln['t']
        elif n in open_:
            done.append({'issue': n, 'from': open_.pop(n), 'to': ln['t']})
    return done, [{'issue': n, 'from': t} for n, t in sorted(open_.items())]


WAITS_RE = re.compile(r'^\S+: finished \(report\): waits for the owner;')


def waits_for_you(job, log):
    """Where the watcher ended a session on a report that waits for the owner: the report's first lines; else None.
    A report read there that does not wait by waits.py's rule is not (the watcher before #99 read "nothing waits for
    the owner" as a wait)."""
    st = job.get('start') or 0
    for ln in log:
        if ln['t'] >= st and ln['name'] == job['label'] and re.match(r'^\S+: finished ', ln['text']):
            if not WAITS_RE.match(ln['text']):
                return None
            head = report_head(job['label'], WAITS_HEAD)
            return None if head is not None and not wait_rule.waits(head) else (head or '')
    return None


# ---- Waits for you (#83): every finished session that stopped for the owner, until its piece moves on ----

ONE_LINE = 200   # the most characters of a row's decision
AGED = 7 * 86400   # a row whose label names no issue leaves after this long from its end (#99)
CHANGES_RE = re.compile(r'^PR #\d+ changes requested$')
COMMENT_RE = re.compile(r'^#\d+ waits for the owner$')   # the watcher's line of the comment (bosun's finished())


def plain_line(line):
    """A line of markdown as plain words: no heading marks, quotes, bold or backticks."""
    return re.sub(r'\*\*|__|`', '', re.sub(r'^\s*(?:#+|>)\s*', '', line)).strip()


def decision(head):
    """The one line of a report that waits for the owner: its first line that begins so (waits.py's rule), else its
    first line that has words."""
    said = wait_rule.line(head)
    lines = [x for x in (plain_line(y) for y in (head or '').splitlines()) if x]
    line = plain_line(said) if said else lines[0] if lines else ''
    return line[:ONE_LINE]


def aged(d, now):
    """A finished session whose label names no issue, ended 7 days ago or more: it has left Waits for you (#99)."""
    t = d.get('end') or d.get('start')
    return d.get('issue') is None and t is not None and now - t >= AGED


def first_sentence(line):
    """The first sentence of a comment's first line, without its "[session]" mark."""
    text = plain_line(re.sub(r'^\[session\]\s*', '', line or ''))
    m = re.search(r'[.!?](?=\s|$)', text)
    return (text[:m.end()] if m else text)[:ONE_LINE]


def for_you(done, starts, issues, comments, pr_of_issue, pr_of_report=lambda label: None, now=None,
            number_gone=lambda label, start: False):
    """The rows of Waits for you, the newest stop first. done: the finished rows of History; starts: every session
    started ({id, label, issue, start}: the queue's and the watcher's log's; the log says a start a few seconds after
    the queue, so a session's own id is never newer than itself); issues: the watcher's issues file;
    comments: kpi/comments.json, whose "session" is the issue's last [session] comment; pr_of_issue(n): its pull
    request; pr_of_report(label): the pull request its report names, with its state (#99); now: the time.
    A session is in where its report waits for the owner (#76), it ended on a review that requests changes, or
    the issue's last [session] comment, said after it began, waits for the owner (or the watcher said it ended on one).
    It leaves where a session of its label or issue started after it or waits in the queue (#85), its issue's pull request was merged after it
    began, or its issue is closed. A session whose label names no issue leaves where the pull request its report names
    is merged or closed, whenever that was, or where its label ends with a number its report names and that issue or
    pull request is closed or merged (number_gone, #109), and 7 days after it ended in any case (#99).
    Nothing is kept: it is worked out from these each time."""
    now = time.time() if now is None else now
    out = []
    for d in done:
        if d.get('queue') != 'sessions' or d.get('start') is None:
            continue
        n, st, o = d.get('issue'), d['start'], d.get('outcome') or ''
        last = (comments.get(str(n)) or {}).get('session') if n else None
        said = last if last and kpi.WAIT.match(last.get('first') or '') and last['t'] >= st else None
        if d.get('waits') is not None:
            why, text = 'report', decision(d['waits'])
        elif said or COMMENT_RE.match(o):
            why, text = 'comment', first_sentence(said['first']) if said else o
        elif CHANGES_RE.match(o):
            why, text = 'changes requested', o
        else:
            continue
        if any((x.get('queued') or (x['start'] is not None and x['start'] > st)) and x.get('id') != d['id'] and
               (x['label'] == d['label'] or (n and x.get('issue') == n)) for x in starts):
            continue
        if n and (issues.get(str(n)) or {}).get('state') == 'CLOSED':
            continue
        if not n and (aged(d, now) or ((pr_of_report(d['label']) or {}).get('state') in ('MERGED', 'CLOSED')) or
                      number_gone(d['label'], st)):
            continue
        pr = pr_of_issue(n) if n else None
        if pr and pr['state'] == 'MERGED' and (pr.get('merged') or 0) > st:
            continue
        if said:
            url, link = said.get('url'), 'comment'
        elif pr:
            url, link = pr['url'], f"PR #{pr['number']}"
        elif n:
            url, link = tracker_of(d['label'])[1], f'#{n}'
        else:
            url, link = None, None
        out.append({'queue': d['queue'], 'id': d['id'], 'label': d['label'], 'issue': n, 'why': why, 'text': text,
                    'url': url, 'link': link, 'stopped': d.get('end')})
    out.sort(key=lambda w: (w['stopped'] or 0, w['id']), reverse=True)
    return out


def read_queue(q):
    """The jobs of a queue, with when each was queued, started and ended (tsp -i)."""
    jobs = tsp_jobs(q) or []
    for j in jobs:
        if j['state'] in ('running', 'finished', 'queued'):
            info = tsp_info(j)
            j.update(start=None if j.get('waiting') else info['start'], end=info['end'], enqueued=info['enqueued'], exit_status=info['exit_status'])
    return jobs


def logged_only(sessions, log):
    """The sessions the watcher's log saw end whose job the queue no longer keeps (past BOSUN_KEEP)."""
    in_tsp = {j['id'] for j in sessions}
    return [dict(x, queue='sessions', state='finished', cmd='', source='log')
            for x in logged_sessions(log) if x['id'] not in in_tsp]


# A session the watcher took out of the queue (#91), in its line of a fixed form, "<label>: taken out of the queue
# (s<id>): <reason>"; and one bosun stop took out while it was queued, "<label>: s<id> stopped by the owner, from ...:
# taken out of the queue".
TAKEN_OUT_RE = re.compile(r'^(\S+): taken out of the queue \(s(\d+)\): (.+)$')
STOPPED_QUEUED_RE = re.compile(r'^(\S+): s(\d+) (stopped by the owner.*): taken out of the queue$')


def removed_sessions(log):
    """Every session the watcher's log says was taken out of the queue before it started (#91): its id, label, when, and
    the reason. One said twice in the same boot (a watcher before #91 logged before it took it out) is one, at its last
    line. task-spooler numbers jobs from 0 again after a boot, which the log marks "host: booted" (#182): the same id in
    another boot is another session. Each carries its boot's number, and whether the same label started as the same id
    later in that boot: then it was not taken out (a watcher before #91 logged before tsp -r, which fails where the job
    has just started)."""
    out, boot = {}, 0
    for ln in log:
        if ln['text'].startswith('host: booted'):
            boot += 1
            continue
        m = TAKEN_OUT_RE.match(ln['text']) or STOPPED_QUEUED_RE.match(ln['text'])
        if m:
            out[(boot, int(m.group(2)))] = {'id': int(m.group(2)), 'label': m.group(1), 'start': None, 'end': ln['t'],
                                            'why': 'removed: ' + m.group(3), 'boot': boot, 'started': False}
            continue
        m = re.match(r'^\S+: started as s(\d+)', ln['text'])
        x = m and out.get((boot, int(m.group(1))))
        if x and x['label'] == ln['name']:
            x['started'] = True
    return sorted(out.values(), key=lambda x: x['end'])


def removed_only(sessions, log):
    """The sessions taken out of the queue (#91) that did not start after: of the same label, as the same id, in the
    same boot (removed_sessions); and whose id the queue does not hold. The page shows them in History as removed,
    with the reason; nothing is kept but the log."""
    held = {j['id'] for j in sessions}
    return [dict({k: v for k, v in x.items() if k not in ('boot', 'started')},
                 queue='sessions', state='removed', cmd='', source='log')
            for x in removed_sessions(log) if not x['started'] and x['id'] not in held]


PLAIN_LABEL = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')   # as bosun's plain(): no path is built from another


def questions(sessions):
    """The running sessions whose window shows a question (#124), as the watcher's pass found it and keeps it in
    <label>-s<id>.question until the dialog is gone: {(label, id): (the question, since when)}."""
    out = {}
    for j in sessions:
        if j.get('state') != 'running' or not PLAIN_LABEL.match(j.get('label') or ''):
            continue
        p = f"{W}/{j['label']}-s{j['id']}.question"
        try:
            with open(p, encoding='utf-8', errors='replace') as f:
                text = f.read().strip()
            t = int(os.path.getmtime(p))   # whole seconds: the log's line that it was notified is never before it
        except OSError:
            continue
        out[(j['label'], j['id'])] = (text[:ONE_LINE] or 'a question', t)
    return out


def question_rows(sessions):
    """A row of Waits for you for each running session at a question (#124), linked to its issue where it names one."""
    rows = []
    for (label, ident), (text, t) in questions(sessions).items():
        n = issue_of(label)
        rows.append({'queue': 'sessions', 'id': ident, 'label': label, 'issue': n, 'why': 'question', 'text': text,
                     'url': tracker_of(label)[1] if n else None, 'link': f'#{n}' if n else None,
                     'stopped': t})
    return rows


def idles(plans):
    """The running planner rounds whose window has shown no wb start planner and no claude for 10 minutes (#173), as the
    watcher's pass found it and keeps it in <label>-p<id>.idle until one is seen: {id: since when}."""
    out = {}
    for j in plans:
        if j['state'] != 'running' or not PLAIN_LABEL.match(j['label'] or ''):
            continue
        try:
            with open(f"{W}/{j['label']}-p{j['id']}.idle", encoding='utf-8') as f:
                out[j['id']] = int(f.read())
        except (OSError, ValueError):
            continue
    return out


def idle_rows(plans):
    """A row of Waits for you for each idle planner round (#173), linked to its issue: its job holds the plans queue."""
    since, rows = idles(plans), []
    for j in plans:
        if j['state'] != 'running' or j['id'] not in since:
            continue
        n = issue_of(j['label'])
        rows.append({'queue': 'plans', 'id': j['id'], 'label': j['label'], 'issue': n, 'why': 'idle',
                     'text': f"idle: no wb start planner runs in its window; look at it: bosun attach {j['label']}",
                     'url': tracker_of(j['label'])[1] if n else None, 'link': f'#{n}' if n else None,
                     'stopped': since[j['id']]})
    return rows


def waiting(sessions, done, log, issues, now=None, plans=()):
    """The rows of Waits for you, from the sessions' queue, the finished rows (done: of any queue, the sessions' with
    their outcome), the watcher's log and its issues file. Sets "waits" on each finished session that waits, and
    "waits_aged" on one that has left after 7 days (#99), which History says. A running session at a question in its
    window (#124) is a row too, from when the watcher saw it, until the dialog is gone; and so is an idle planner round
    (#173; plans: the plans queue's jobs), until a round is seen in its window or its job ends."""
    now = time.time() if now is None else now
    for d in done:
        if d['queue'] == 'sessions':
            w = waits_for_you(d, log)
            if w is not None:
                d['waits'] = w
                if aged(d, now):
                    d['waits_aged'] = True
    starts = [{'id': j['id'], 'label': j['label'], 'issue': issue_of(j['label']), 'start': j.get('start')}
              for j in sessions if j['state'] in ('running', 'finished')] + \
        [{'id': j['id'], 'label': j['label'], 'issue': issue_of(j['label']), 'start': None, 'queued': True}
         for j in sessions if j['state'] == 'queued'] + \
        [{'id': x['id'], 'label': x['label'], 'issue': x['issue'], 'start': x['start']}
         for x in done if x['queue'] == 'sessions']
    for ln in log:
        m = re.match(r'^\S+: started as s(\d+)', ln['text'])
        if m:
            starts.append({'id': int(m.group(1)), 'label': ln['name'], 'issue': issue_of(ln['name']), 'start': ln['t']})
    out = for_you(done, starts, issues, KPI_COMMENTS.get(), pr_of, pr_of_report, now, number_gone) + \
        question_rows(sessions) + idle_rows(plans)
    out.sort(key=lambda w: (w['stopped'] or 0, w['id']), reverse=True)
    return out


def for_you_now():
    """The rows of Waits for you as the page has them, without the rest of the page: the sessions' queue, the watcher's
    log and files, and the reports. The watcher's pass reads them for the notification to the owner's phone (#90), and
    the page's service worker is given them on its push (#158)."""
    log, issues = LOG.get(), ISSUES.get()
    sessions = read_queue('sessions')
    done = [{'queue': 'sessions', 'id': j['id'], 'label': j['label'], 'issue': issue_of(j['label']),
             'start': j.get('start'), 'end': j.get('end'), 'outcome': outcome(j, log)}
            for j in sessions if j['state'] == 'finished'] + \
        [{'queue': 'sessions', 'id': x['id'], 'label': x['label'], 'issue': issue_of(x['label']), 'start': x['start'],
          'end': x['end'], 'outcome': x['why']} for x in logged_only(sessions, log)]
    return waiting(sessions, done, log, issues, plans=tsp_jobs('plans') or [])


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
        if re.match(r'^\S+: [bs]\d+ stopped by the owner', ln['text']) and f"{ID_OF[job['queue']]}{job['id']} " in ln['text']:
            return 'stopped by the owner'
    return None


CAP_RE = re.compile(r'MemoryMax=|(^|\s)--memory[=\s]')   # a command with a cap of memory, as bosun's cap_of reads it
SIGNAL_RE = re.compile(r'^killed by signal (\d+)')


def fault(job, log):
    """What of the machine ended a finished build, in words (#78); None where its command ended by itself, whatever its
    exit status: tests that fail are the session's. Stopped (bosun stop, in the watcher's log after the build began);
    killed by a signal (task-spooler's "killed by signal N", or an exit of 128 and above, as bosun run-build's shell gives
    for its command), a kill (9) under a cap of memory being out of memory; timed out (124, timeout(1)'s); could not run
    (task-spooler's -1 with no signal, as for "Failed to find executable"); ended abnormally (128, or 193 and above: 255 is
    also what ssh gives where it loses a backend)."""
    st = job.get('start') or 0
    for ln in log:
        if ln['t'] >= st and ln['name'] == job['label'] and \
                re.match(rf"^\S+: b{job['id']} stopped by the owner", ln['text']):
            return 'stopped'
    m = SIGNAL_RE.match(job.get('exit_status') or '')
    try:
        e = int(job.get('exit'))
    except (TypeError, ValueError):
        return None
    sig = int(m.group(1)) if m else e - 128 if 129 <= e <= 192 else None
    if sig == 9 and CAP_RE.search(job.get('cmd') or ''):
        return 'killed (OOM)'
    if sig is not None:
        return f'killed by signal {sig}'
    if e == -1:
        return 'could not run'
    if e == 124:
        return 'timed out'
    if e >= 128:
        return f'ended abnormally (exit {e})'
    return None


def failed(d):
    """A History row that counts as failed (#78): a build ended by a fault of the machine; a session or planner round
    that did not end well (a non-zero exit, as before, or killed for memory, which the log tells also once the queue has
    dropped the job and its exit, #155) or that waits for the owner."""
    if d['queue'] == 'builds':
        return d.get('fault') is not None
    # the words count only where there is no exit: a later session's of its label may be read as an earlier one's
    return (d.get('outcome') == eta.KILLED if d['exit'] is None else d['exit'] != '0') or \
        d.get('waits') is not None or 'waits for the owner' in (d.get('outcome') or '')


# ---- a session's builds under it ----

_plans = {'t': 0, 'refs': {}}


def plan_records():
    """Every plan's records, from the subjects on its ref (web/kpi.py reads them), each ref read again only when it
    moves; the refs are listed at most once a minute."""
    if time.time() - _plans['t'] >= 60:
        _plans['t'] = time.time()
        refs = {}
        for line in git('for-each-ref', '--format=%(objectname) %(refname)', 'refs/watchbill/plans/').splitlines():
            sha, _, ref = line.partition(' ')
            name = ref[len('refs/watchbill/plans/'):]
            old = _plans['refs'].get(name)
            refs[name] = old if old and old[0] == sha else (
                sha, kpi.parse_plan(git('log', '--reverse', '--format=%ct%x09%s', ref)))
        _plans['refs'] = refs
    return {name: v[1] for name, v in _plans['refs'].items()}


def run_of(build, runs):
    """The session or planner round a build belongs to, as its key, else None. Its label begins with the run's label
    and a slash (issue-655/issue-655-tB is issue-655's). Of the runs of that label (the same label started more than
    once), it is the run whose start..end (a running one's has no end) holds the build's start, or, for a queued build,
    the time it was queued; where none holds it (a build queued in a run and started after it ended), the newest run
    that began before it. A build that began before every run of its label belongs to none."""
    head, sep, _ = build['label'].partition('/')
    t = build.get('start') or build.get('enqueued')
    if not sep or t is None:
        return None
    mine = [r for r in runs if r['label'] == head and r['start'] is not None and r['start'] <= t]
    inside = [r for r in mine if r['end'] is None or t <= r['end']]
    pick = inside or mine
    return max(pick, key=lambda r: r['start'])['key'] if pick else None


def nest(running, queued, done):
    """The rows of each group as the page shows them: each session, planner round, or build of no session, at the top,
    in the group's order, with the keys of its builds (the newest first). A build sits under its run in the run's
    group, whatever its own state: a running session's finished build is in Running. Its builds are open where the run
    is running or one of them is; else folded."""
    groups = (('running', running), ('queued', queued), ('history', done))
    key = lambda r: f"{r['queue']}/{r['id']}"
    runs = [{'key': key(r), 'label': r['label'], 'start': r.get('start'), 'end': r.get('end') if g == 'history' else None,
             'group': g} for g, rows in groups for r in rows if r['queue'] != 'builds']
    out, entries, kids = {g: [] for g, _ in groups}, {}, {}
    for g, rows in groups:
        for r in rows:
            p = run_of(r, runs) if r['queue'] == 'builds' else None
            if p:
                kids.setdefault(p, []).append((r['id'], key(r), g))
                continue
            entries[key(r)] = {'key': key(r), 'builds': [], 'open': False}
            out[g].append(entries[key(r)])
    group_of = {r['key']: r['group'] for r in runs}
    for p, ks in kids.items():
        ks.sort(reverse=True)
        entries[p]['builds'] = [k for _, k, _ in ks]
        entries[p]['open'] = group_of[p] == 'running' or any(g == 'running' for _, _, g in ks)
    return out


def shown(entries, keep, pick=lambda k: True):
    """The filter's rule, as the page (app.js) follows it: the Kind filter (pick) picks the rows of the groups, the
    sessions, planner rounds and lone builds; the builds of a session come with it whatever their kind (#69). Of those,
    a row shows where it matches the words, outcome and time (keep), and a session or planner round also where one of
    its builds matches, above the builds that match. As (key, depth)."""
    out = []
    for e in entries:
        if not pick(e['key']):
            continue
        ks = [k for k in e['builds'] if keep(k)]
        if keep(e['key']) or ks:
            out += [(e['key'], 0)] + [(k, 1) for k in ks]
    return out


def collect():
    """Everything the page shows, but the samples' longer ranges."""
    now = time.time()
    log, issues = LOG.get(), ISSUES.get()
    queues, sl = {q: read_queue(q) for q in SOCKS}, slots()
    hist = eta.history(log)
    etas, held, meds = eta.forecast(int(now // 60 * 60), queues['sessions'], sl.get('sessions', 2), hist, issues,
                                    blocked(), SIZES)
    days, sessions = TOKENS.summary()
    # Sessions the watcher saw end whose job the queue no longer keeps (past BOSUN_KEEP): history from its log alone.
    logged = logged_only(queues['sessions'], log)
    # The sessions outside the queues (#66): rows of Running and, once ended, of History (#179), their transcripts
    # matched with the queues' jobs'
    # of the runs that ended, only those History can still hold (the log keeps every one, f5 of #180's review)
    outs, gone = outside_now(now), sorted(outside.ended(log), key=lambda g: g['end'])[-HISTORY_ROWS:]
    matched = transcripts_of(queues['sessions'], queues['plans'], logged, sessions, outside_jobs(outs, gone))
    with _outside_lock:   # for a pane, which takes them as they are (outside_detail)
        OUTSIDE.matched = {k: v for k, v in matched.items() if k[0] == 'outside'}
    wins = windows()

    def base(j):
        n = issue_of(j['label'])
        ms = sessions[matched[(j['queue'], j['id'])]]['models'] if (j['queue'], j['id']) in matched else None
        b = {'queue': j['queue'], 'id': j['id'], 'label': j['label'], 'issue': n, 'tracker': tracker_of(j['label'])[0],
             'cmd': j.get('cmd', ''),
             'labels': issues.get(str(n), {}).get('labels', []) if n else [], **resources(j, by_use(ms or {})),
             **(run_fields(j) if j['queue'] == 'sessions' else {})}
        if ms is not None:
            b['tokens'] = sum(billed(v) for v in ms.values())
            b['cache_read'] = sum(v[2] for v in ms.values())
        return b

    # Every kind of activity (session, planner round, build) in each group: running, queued, finished.
    running, queued, done = [], [], []
    build_kinds, plan_median = job_medians(queues)
    does, heavy = doing_now(queues['builds'], now)
    asks = questions(queues['sessions'])
    idle, opened = idles(queues['plans']), left_open(queues['plans'])
    for q in ('sessions', 'plans', 'builds'):
        for j in queues[q]:
            if j['state'] == 'running':
                stalled = os.path.exists(f"{W}/{j['label']}-s{j['id']}.stalled")
                r = {**base(j), 'state': 'stalled' if stalled else 'running', 'start': j.get('start'),
                     'window': j['label'] in wins if q != 'builds' else None}
                if q == 'sessions' and (j['label'], j['id']) in asks:
                    r['question'] = asks[(j['label'], j['id'])][0]   # it waits for the owner (#124)
                if q == 'plans' and j['id'] in idle:
                    r['idle'] = idle[j['id']]   # no round runs in its window, since when (#173)
                if q != 'builds' and 'caller' not in r:
                    r.update(does.get(f"watchbill:{j['label']}", {}))   # doing: in a few words (#153); wait: #89
                if 'caller' in r:
                    r['window'] = None   # a run (#128) is in its caller's terminal: no window is looked for
                if q == 'sessions' and j['label'] in etas:
                    r.update(median=etas[j['label']]['median'], eta=etas[j['label']]['end'], over=etas[j['label']]['over'])
                med = (r.get('median') if q == 'sessions' else plan_median if q == 'plans'
                       else build_kinds.get(kind_of(j['label'])))
                if r.get('start') is not None:
                    r['box'] = box(r, med, now)
                running.append(r)
            elif j['state'] == 'queued':
                r = {**base(j), 'enqueued': j.get('enqueued'), **({'waiting': True} if j.get('waiting') else {})}
                if q == 'sessions' and j['label'] in etas:
                    r.update(eta_start=etas[j['label']]['start'], eta=etas[j['label']]['end'])
                queued.append(r)
            elif j['state'] == 'finished':
                done.append({**base(j), 'start': j.get('start'), 'end': j.get('end'), 'run': j.get('run'),
                             'exit': j.get('exit'), 'outcome': outcome(j, log) if q != 'builds' else None,
                             **({'fault': fault(j, log)} if q == 'builds' else {}),
                             **({'window_open': True} if q == 'plans' and j['id'] in opened else {})})
    for x in logged:
        done.append({**base(x), 'start': x['start'], 'end': x['end'], 'run': int(x['end'] - x['start']),
                     'exit': None, 'outcome': x['why'], 'source': 'log'})
    done += [outside_ended(g, matched, sessions) for g in gone]
    # Waits for you (#83): of every finished session, before History is cut to its rows; History keeps them too.
    for_you_ = waiting(queues['sessions'], done, log, issues, now, queues['plans'])
    # A session taken out of the queue (#91): removed, with the reason, from the watcher's log. It never ran: it has no
    # start, never waits for you, and is never failed.
    for x in removed_only(queues['sessions'], log):
        done.append({**base(x), 'state': 'removed', 'start': None, 'end': x['end'], 'run': None, 'exit': None,
                     'outcome': x['why'], 'source': 'log'})
    # an outside run's id is a string, the queues' an int: on a tie each kind is ordered by itself (#179's review, f8)
    done.sort(key=lambda x: (x.get('end') or 0, isinstance(x['id'], str),
                             0 if isinstance(x['id'], str) else x['id'], str(x['id'])), reverse=True)
    done = done[:HISTORY_ROWS]
    for d in done:
        d['failed'] = failed(d)   # the log tells no exit: a session it saw end is done, unless it was killed or waits for the owner
        pr = pr_of(d['issue']) if d['issue'] and d['queue'] != 'builds' else None
        d['pr'] = {'number': pr['number'], 'state': pr['state'], 'url': pr['url']} if pr else None
    oldest = {q: min((j.get('end') or j.get('start') or now for j in queues[q] if j['state'] == 'finished'), default=None)
              for q in SOCKS}
    for h in held:
        h['tracker'] = main_repo()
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
    by = eta.medians(hist, issues, SIZES)
    # each label's median, and the middle half of its sessions (25th to 75th percentile), for the panel's spread (#109)
    lengths = [{'label': g, 'median': eta.median(by.get(g, [])), 'p25': eta.quantile(by.get(g, []), 0.25),
                'p75': eta.quantile(by.get(g, []), 0.75), 'count': len(by.get(g, [])), 'total': sum(by.get(g, []))}
               for g in SIZES + ['other']]
    conf = res.read()
    mem_total, cpus = host()
    # The sessions outside the queues: each warned of past the longest session or planner round of the queues' history
    longest = max([h['len'] for h in hist] + [d['run'] for d in done if d['queue'] in ('sessions', 'plans') and d.get('run')],
                  default=None)
    roles = eta.outside_runs(log)
    for o in outs:
        o['warnings'] = outside.warnings(o, longest, now)
        med = eta.role_median(roles, o['role']) if o.get('role') else None
        if med:   # an outside wb start: the bar and the ETA of a session, from its role's earlier runs (#109)
            o.update(median=med, eta=o['start'] + med, over=now - o['start'] > med)
    holds = outside.held(outs, conf)
    fit = res.tsp_slots(conf, mem_total, cpus, holds)
    samples = SAMPLES.series(24)
    fits_now = res.fits(conf, mem_total, cpus, holds)
    resources_ = resource_list(running, queued, sl, fit, conf, samples['last'] or {}, claude_use(conf, now), now,
                               samples.get('recent') or (), outs, fits_now['sessions'], heavy)
    # The backends (#126), and the backend each running job is on: this machine's slots, where the file does not set
    # them, are what fits now.
    backends_, on = backends.page(running, conf, fits_now, BACKENDS_ROOT, this=ssh_host(),
                                  outs=[build_ref(b) for b in heavy])
    remote = {b['name'] for b in backends_ if not b['local']}
    long_ = long_now()   # IT's machines view finds each on its backend by name
    for r in running:
        r['backend'] = on.get((r['queue'], r['id']))
        if r['backend'] in remote and r['queue'] in ('sessions', 'plans'):
            r['window'] = None   # its window is in the backend's tmux, not this machine's: not asked here
    # each session outside the queues is a row of Running too (#179), after what holds the resources and backends was
    # worked out from the queues' jobs: it is counted there as outside
    running += [outside_running(o, matched, sessions) for o in outs]
    wdone, wopen = waits(log)
    wdays = [day_of(now - 86400 * i) for i in range(29, -1, -1)]
    whours = {d: 0.0 for d in wdays}
    for w in wdone:
        d = day_of(w['to'])
        if d in whours:
            whours[d] += (w['to'] - w['from']) / 3600
    return {
        'host': ssh_host(), 'repo': main_repo(), 'cpus': os.cpu_count(),
        # a heavy build outside the queue counts in the builds (#153)
        'slots': {q: {'used': counts[q] + (len(heavy) if q == 'builds' else 0), 'total': sl.get(q),
                      **({'outside': sum(1 for o in outs if o['slot'])} if q == 'sessions' else {})} for q in SOCKS},
        'outside': outs,
        'about': about(),   # which Bosun runs, and the wb it watches (#122)
        'stop': res.token() is not None,   # the Stop buttons show only where a token is set, or to an owner (Handler.told)
        'waits_for_you': for_you_,
        'backends': backends_,
        'long': long_,   # a person's long-running jobs (#143), each person's together
        'long_pool': {'per_person': conf['long_per_person'], 'total': conf['long_total'],
                      'memory_gb': conf['long_memory_gb']},
        'boot': boot.state(ROOT, PROC),   # since when the host is up, and which jobs came back after its boot (#151)
        'running': running, 'queued': queued, 'held': held, 'history': done, 'nest': nest(running, queued, done),
        'history_from': {'keep': KEEP, 'rows': HISTORY_ROWS, 'oldest': oldest,
                         'log_since': log[0]['t'] if log else None},
        'medians': meds,
        'resources': resources_,
        'charts': {
            'samples': samples,
            'tokens': tokens,
            'merged': {'days': mdays, 'counts': [merged.get(d, 0) for d in mdays]},
            'lengths': lengths,
            'waits': {'days': wdays, 'hours': [round(whours[d], 2) for d in wdays], 'open': wopen,
                      'source': 'watch.log'},
            'quality': kpi.quality(log, KPI_ISSUES.get(), KPI_FOUND.get(), KPI_COMMENTS.get(), plan_records(),
                                   PRS.get(), now),
        },
    }


def outside_detail(pid, start):
    """The pane of a run of a session outside the queues (#179), its pid and its start: its row, running or ended, with
    its tokens by model; None where there is none. It takes what the page's last pass found (the process table, the
    transcripts matched), and works them out only where there was none yet."""
    log = LOG.get()
    with _outside_lock:
        outs, cached = list(OUTSIDE.last), getattr(OUTSIDE, 'matched', None)
    o = next((o for o in outs if (o['pid'], o['start']) == (pid, start)), None)
    g = None if o else next((g for g in outside.ended(log) if (g['pid'], g['start']) == (pid, start)), None)
    if o is None and g is None:
        return None
    _, sessions = TOKENS.summary()
    matched = cached
    if matched is None:
        held = read_queue('sessions')
        matched = transcripts_of(held, read_queue('plans'), logged_only(held, log), sessions,
                                 outside_jobs(outs, [g] if g else []))
    matched = {k: v for k, v in matched.items() if v in sessions}
    job = outside_running(o, matched, sessions) if o else outside_ended(g, matched, sessions)
    sid = matched.get(('outside', pid, start))
    if sid:
        job['tokens'] = {mo: {'input': v[0], 'cache_write': v[1], 'cache_read': v[2], 'output': v[3]}
                         for mo, v in sessions[sid]['models'].items()}
        job['transcript_start'] = sessions[sid]['first']
    return job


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
            if x:   # a session past BOSUN_KEEP: what the watcher's log holds of it
                j = {'queue': queue, 'id': ident, 'label': x['label'], 'state': 'finished', 'cmd': '', 'logged': x}
        if j is None and queue == 'sessions':
            x = next((x for x in removed_only(jobs, log) if x['id'] == ident), None)
            if x:   # taken out of the queue (#91): it never ran, so it has no window, builds, tokens nor outcome of a run
                return about_job({'queue': queue, 'id': ident, 'label': x['label'], 'state': 'removed', 'cmd': '',
                                  'exit': None, 'run': None, 'enqueued': None, 'start': None, 'end': x['end'],
                                  'issue': issue_of(x['label']), 'outcome': x['why'], 'window': None, 'source': 'log',
                                  'builds': [], **resources(x)}, queue, log)
        if j is None:
            return None
        if 'logged' in j:
            info = {'start': j['logged']['start'], 'end': j['logged']['end']}
        else:
            info = tsp_info(j) if j['state'] in ('running', 'finished', 'queued') else {}
            if j.get('waiting'):   # task-spooler's start is not the build's
                info = {**info, 'start': None}
        job = {'queue': queue, 'id': ident, 'label': j['label'], 'state': j['state'], 'cmd': j['cmd'],
               'exit': j.get('exit'), 'run': j.get('run'), 'enqueued': info.get('enqueued'), 'start': info.get('start'),
               'end': info.get('end'), 'issue': issue_of(j['label']), **resources(j)}
        if queue == 'builds' and j['state'] == 'finished':
            job['fault'] = fault({**j, 'start': info.get('start'), 'exit_status': info.get('exit_status')}, log)
        if j['state'] == 'running' and os.path.exists(f"{W}/{j['label']}-s{ident}.stalled"):
            job['state'] = 'stalled'
        head, sep, _ = j['label'].partition('/')
        if queue == 'builds' and sep:   # the session or planner round the build is of, as the rows nest it
            runs = []
            for q in ('sessions', 'plans'):
                for r in tsp_jobs(q) or []:
                    if r['label'] == head and r['state'] in ('running', 'finished'):
                        ri = tsp_info(r)
                        runs.append({'key': f"{q}/{r['id']}", 'label': head, 'start': ri['start'], 'end': ri['end']})
            k = run_of({'label': j['label'], 'start': info.get('start'), 'enqueued': info.get('enqueued')}, runs)
            if k:
                job['session'] = {'key': k, 'label': head}
        run = run_fields(j) if queue == 'sessions' else {}
        job.update(run)
        if run:   # a run (#128): in its caller's terminal, with no window and no report
            job['window'] = None
            job['outcome'] = outcome({**j, 'start': info.get('start')}, log) if j['state'] == 'finished' else None
        elif queue != 'builds':
            job['window'] = j['label']
            remote = remote_of(queue, ident) if j['state'] == 'running' else None
            if remote:   # its window is on a backend over ssh (#126): reached there
                job['backend'] = remote[0]
                job['attach'] = attach_line(remote[1], j['label'])
                job['window_open'] = capture_on(remote[1], j['label']) is not None
            elif queue == 'plans' and j['state'] == 'finished':   # a later round's window has the same name (#173)
                job['window_open'] = ident in left_open([j])
            else:
                job['window_open'] = j['label'] in windows()
            if j['state'] == 'running':
                bs = [{**b, **tsp_info(b)} for b in tsp_jobs('builds') or [] if b['state'] in ('running', 'queued')]
                job.update(doing_now(bs, time.time())[0].get(f"watchbill:{j['label']}", {}))
            job['outcome'] = outcome({**j, 'start': info.get('start')}, log) if j['state'] == 'finished' else None
            w = waits_for_you({**j, 'start': info.get('start')}, log) if j['state'] == 'finished' else None
            if w is not None:
                job['waits'] = w
                if aged(job, time.time()):
                    job['waits_aged'] = True
            if 'logged' in j:
                job['source'] = 'log'
            job['builds'] = []
            for b in tsp_jobs('builds') or []:
                if b['label'].startswith(j['label'] + '/'):
                    bi = tsp_info(b) if b['state'] in ('running', 'finished') else {}
                    job['builds'].append({'id': b['id'], 'label': b['label'], 'state': b['state'], 'exit': b.get('exit'),
                                          'run': b.get('run'), 'start': bi.get('start'),
                                          'fault': fault({**b, 'start': bi.get('start'), 'exit_status': bi.get('exit_status')},
                                                         log) if b['state'] == 'finished' else None})
            _, sessions = TOKENS.summary()
            held = read_queue('sessions')
            sid = transcripts_of(held, read_queue('plans'), logged_only(held, log), sessions).get((queue, ident))
            if sid:
                job['tokens'] = {mo: {'input': v[0], 'cache_write': v[1], 'cache_read': v[2], 'output': v[3]}
                                 for mo, v in sessions[sid]['models'].items()}
                job['transcript_start'] = sessions[sid]['first']
                job.update(resources(j, by_use(sessions[sid]['models'])))
        if queue == 'plans':
            job['plan'] = plan_of(j)
            job['rounds'] = plan_rounds(job['plan'] or '')[:30]
    return about_job(job, queue, log)


def about_job(job, queue, log):
    """What the pane shows of any job beside its own: its tracker, issue and pull request, the watcher's lines on it,
    and its report."""
    job['tracker'], url = tracker_of(job['label'])
    if url:
        job['issue_url'] = url   # of its own tracker (#132), for any tracker's label
    n = job.get('issue')
    if n:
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
    if 'caller' in job:
        job['report'] = None
    elif n or queue == 'sessions':
        rp = f'{REPORTS}/wb-{n}-report.md' if n else report_path(job['label'])
        try:
            with open(rp, encoding='utf-8', errors='replace') as f:
                head = [next(f, None) for _ in range(40)]
            job['report'] = {'path': rp, 'mtime': os.path.getmtime(rp), 'head': ''.join(x for x in head if x)}
        except (OSError, TypeError):
            job['report'] = None
    return job


# ---- a job's log (#59): a build's own, else its output file of task-spooler; a session's window ----

LOG_LINES = 20000   # the newest lines of a log the page is sent; the raw log has them all
WINDOW_LINES = 30   # the last lines of a session's window, as `bosun out s<id>`


def log_source(j):
    """The file a build's log is read from, and which: ('log', path), ('output', path), or (None, None). Only a file
    of the logs folder, or task-spooler's output file in bosun's folder, is ever read; never a path a command names."""
    p = buildlog.log_file(LOGS, j['id'])
    if p:
        return 'log', p
    p = buildlog.output_file(ROOT, j.get('out'))
    return ('output', p) if p else (None, None)


def _job(queue, ident):
    return next((x for x in tsp_jobs(queue) or [] if x['id'] == ident), None)


def job_log(queue, ident, start=0):
    """What the pane shows of a job's log, from line start on: its lines (a running build's whole lines only), the
    failure and the sections (of the whole log), and where it was read from. None where there is no such job."""
    j = _job(queue, ident)
    if j is None:
        return None
    d = {'queue': queue, 'id': ident, 'state': j['state'], 'exit': j.get('exit'), 'source': None, 'kind': None,
         'first': 0, 'total': 0, 'lines': [], 'failure': [], 'sections': []}
    if queue != 'builds' and runs.of_label(j['label']):
        return d   # a run (#128): its output is in its caller's terminal, not in a window
    if queue != 'builds':
        remote = remote_of(queue, ident) if j['state'] == 'running' else None   # on a backend over ssh (#126)
        at = left_open([j]).get(ident) if queue == 'plans' else None   # its round ended, its window did not (#173)
        far = round_host(j) if at else None   # there, on a backend over ssh (#147)
        got = (capture_on(far, j['label'], at) if far else capture(j['label'], at)) if at else \
            None if j['state'] != 'running' else capture_on(remote[1], j['label']) if remote else capture(j['label'])
        ask = question.find(got) if got is not None else None
        if ask is not None:   # a question waits (#124): the dialog as the window shows it, and how to answer it
            got = got[ask['top']:ask['foot'] + 1]
            d.update(source='window', lines=got, total=len(got), question={
                'text': ask['text'], 'attach': attach_line(remote[1] if remote else ssh_host(), j['label'])})
        elif got is not None:
            got = [x for x in got if buildlog.plain(x).strip()][-WINDOW_LINES:]
            d.update(source='window', lines=got, total=len(got))
        return d
    if j['state'] not in ('running', 'finished'):
        return d
    src, path = log_source(j)
    if not src:
        return d
    try:
        with open(path, 'rb') as f:
            text = f.read().decode('utf-8', errors='replace')
    except OSError:
        return d
    lines = text.split('\n')
    if lines[-1] == '' or j['state'] == 'running':
        lines.pop()   # the end of the last line, or a line still being written
    a = buildlog.analyse(lines, failed=j['state'] == 'finished' and j.get('exit') not in (None, '0'))
    first = max(start, len(lines) - LOG_LINES, 0)
    d.update(source=src, kind=a['kind'], failure=a['failure'], sections=a['sections'], first=first, total=len(lines),
             lines=lines[first:])
    return d


def log_raw(queue, ident):
    """A build's whole log, as it is; None where there is none."""
    j = _job(queue, ident) if queue == 'builds' else None
    src, path = log_source(j) if j and j['state'] in ('running', 'finished') else (None, None)
    if not src:
        return None
    try:
        with open(path, 'rb') as f:
            return f.read()
    except OSError:
        return None


# ---- who may act (#168): one question, asked by every act ----

def bearer(auth):
    """Whether the request gives the token, and it is right. auth: the request's headers, or an Authorization alone."""
    given = auth if auth is None or isinstance(auth, str) else auth.get('Authorization')
    return res.token_ok(given[7:] if given and given.startswith('Bearer ') else None, res.token())


def owner(auth):
    """Whether the request is of an owner by Cloudflare Access."""
    return auth is not None and not isinstance(auth, str) and access.is_owner(auth)


def allowed(auth):
    """Whether a request may act: it gives the right token, whatever sent it; or it is the page's own, of an owner."""
    return bearer(auth) or (owner(auth) and access.own_page(auth))


def writable(auth):
    """Whether whoever asks could act at all, so that the page shows its Stop and its fields: a token is set, which they
    may have, or they are an owner."""
    return res.token() is not None or owner(auth)


def token_refusal(auth, what, unset=None, ok=allowed):
    """None where the request may act; else (HTTP status, answer)."""
    if ok(auth):
        return None
    if res.token() is None:
        return 403, {'error': f'{unset or what + " needs the token"}: no BOSUN_WEB_TOKEN in ~/.config/bosun/web.env'}
    return 401, {'error': 'the token is not right'}


def who(auth):
    """GET /api/who: whether the request's person is an owner, who is asked for no token; and whether a token is set."""
    return {'owner': owner(auth), 'token': res.token() is not None}


def pair_new(auth, body):
    """POST /api/pair/new: a code that gives another device the token, for 5 minutes and one use: (HTTP status, answer).
    Only the token makes one, as it is what the code gives: an owner's login does not."""
    no = token_refusal(auth, 'pairing a device', ok=bearer)
    if no:
        return no
    return 200, {'code': access.PAIRS.new(res.token() or ''), 'seconds': access.PAIR_SECONDS}


def pair_use(auth, body):
    """POST /api/pair {"code": …}: the token, for a code that is good: (HTTP status, answer). One used, one out of time and
    one never made get the same answer."""
    try:
        d = json.loads(body)
    except (ValueError, RecursionError):
        return 400, {'error': 'not JSON'}
    code = d.get('code') if isinstance(d, dict) else None
    if not isinstance(code, str):
        return 400, {'error': 'pairing needs a code'}
    token = res.token()
    if token is None or not access.PAIRS.use(code, token):
        return 410, {'error': 'the code is used, or out of time'}
    return 200, {'token': token}


# ---- the settings of the resources ----

def settings(auth=None):
    """The settings of the resources file, as the page shows and changes them; what fits, with this machine's own as its
    backend sets them (#189)."""
    mem_total, cpus = host()
    return {'values': res.read_file(), 'defaults': {k: d for k, (d, _, _) in res.KEYS.items()}, 'keys': list(res.KEYS),
            'fits': res.fits(res.read(), mem_total, cpus), 'host': {'memory_gb': round(mem_total / res.GIB, 1), 'cores': cpus},
            'writable': writable(auth), 'path': res.path()}


def change_settings(auth, body):
    """A change of the settings: (HTTP status, answer). It needs the token, as "Bearer <token>", or an owner
    (token_refusal); without either nothing is changed. It writes only the resources file."""
    no = token_refusal(auth, 'changing the settings', 'the settings are read-only')
    if no:
        return no
    try:
        new = json.loads(body)
    except ValueError:
        return 400, {'error': 'not JSON'}
    if not isinstance(new, dict):
        return 400, {'error': 'a JSON object of settings'}
    # this machine's own (#189) are its backend's where the backends file has it: set there, not here, where they would
    # not hold; with no file, or none of it this machine, they live here
    mine = [k for k in new if k in res.MACHINE.values()]
    home = backends.home_entry() if mine else None
    if home:
        to = {v: k for k, v in res.MACHINE.items()}
        return 400, {'error': f'{", ".join(mine)}: this machine\'s own, which its backend {home[0]} keeps: set it in Settings '
                              f'→ Backends, or POST /api/backend/set {{"name": "{home[0]}", "set": {{"{to[mine[0]]}": …}}}}'}
    conf, err = res.change(res.read_file(), new)   # the file's own: never this machine's as its backend has them
    if err:
        return 400, {'error': err}
    res.write(res.path(), conf)
    return 200, settings(auth)


# ---- which Bosun runs, and the wb it watches (#122) ----

VERSION_RE = re.compile(r'(?:^|-g)([0-9a-f]{7,40})(?:-dirty)?$')   # the commit of `git describe --tags --always --dirty`
_bosun = {}   # Bosun's version, once read
_wb = {}      # the wb installed, with the signature of the rpm database it was read at


def commit_url(v):
    """The commit on GitHub of a version as install.sh writes it (v0.1.0-90-g34955e1, or 34955e1 with no tag; -dirty
    where it was built with changes, from that commit); None for dev, unknown, or a tag alone."""
    m = VERSION_RE.search(v or '')
    return BOSUN_COMMIT + m.group(1) if m else None


def bosun_version():
    """bosun's version, as install.sh writes it into the bosun it installs: read once, as an install restarts this server."""
    if 'v' not in _bosun:
        try:
            out = subprocess.run([BOSUN, '--version'], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            out = ''
        m = re.fullmatch(r'bosun (\S+)\s*', out)
        _bosun['v'] = m.group(1) if m else 'unknown'
    return _bosun['v']


def rpmdb_sig():
    """When the rpm database last changed: the times of its files (the sqlite database and its journal, or the older
    Packages), so that a query, which touches only the shared memory file, does not count."""
    sig = []
    for n in ('rpmdb.sqlite', 'rpmdb.sqlite-wal', 'Packages'):
        try:
            sig.append((n, os.stat(os.path.join(RPMDB, n)).st_mtime_ns))
        except OSError:
            pass
    return tuple(sig)


def wb_installed():
    """The watchbill package installed, `rpm -q watchbill`: (its version-release, None), or (None, why not). Read again
    only when the rpm database has changed, not on each state."""
    sig = rpmdb_sig()
    if _wb.get('sig') != sig or 'v' not in _wb:
        try:
            p = subprocess.run([RPM, '-q', '--qf', '%{VERSION}-%{RELEASE}', 'watchbill'], capture_output=True,
                               text=True, timeout=10)
            v = re.sub(r'\.(fc|el)\d+(_\d+)?$', '', p.stdout.strip())  # the dist tag says nothing of which wb
            _wb['v'] = (v, None) if p.returncode == 0 and v else (None, 'not installed')
        except OSError:
            _wb['v'] = (None, 'unknown: there is no rpm here')
        except subprocess.SubprocessError:
            _wb['v'] = (None, 'unknown: rpm did not answer')
        _wb['sig'] = sig
    return _wb['v']


def about():
    v = bosun_version()
    wb, note = wb_installed()
    return {'bosun': v, 'bosun_url': commit_url(v), 'wb': wb, 'wb_note': note}


# ---- stopping a job: the page runs `bosun stop`, the same code as the command line ----

def stop_job(auth, queue, ident, addr):
    """Stop a build or a session, running or queued, with bosun stop: (HTTP status, answer). It needs the token, as the
    settings do. bosun stop writes the stop to the watcher's log, with the address it came from; a planner job is
    taken out of the queue while it is queued, and a running round is refused there (#174). A session's clean end can take
    up to a minute: past STOP_ANSWER seconds, the page is told it is under way, and bosun stop goes on."""
    no = token_refusal(auth, 'stopping')
    if no:
        return no
    job = f'{ID_OF[queue]}{ident}'
    try:
        p = subprocess.Popen([BOSUN, 'stop', job], env={**os.environ, 'BOSUN_STOP_FROM': f'the page at {addr}'},
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             errors='replace', start_new_session=True)
    except OSError as e:
        return 500, {'error': f'bosun stop could not run: {e}'}
    try:
        out, _ = p.communicate(timeout=STOP_ANSWER)
    except subprocess.TimeoutExpired:
        threading.Thread(target=p.communicate, daemon=True).start()   # it goes on, and is reaped when it ends
        return 202, {'message': f'{job}: /exit was sent to its window; it is stopped hard if it has not ended within a minute.'}
    out = out.strip()
    if p.returncode == 0:
        return 200, {'message': out}
    return (409 if p.returncode == 1 else 400), {'error': out or f'bosun stop ended with {p.returncode}'}


def stop_long(auth, user, label, addr):
    """Stop a person's long-running job with bosun stop l:<user>:<label>, as the other Stops: (HTTP status, answer)."""
    if not (longjobs.user_ok(user) and longjobs.label_ok(label)):
        return 404, {'error': 'no such job'}
    refused = token_refusal(auth, 'stopping')
    if refused:
        return refused
    job = f'l:{user}:{label}'
    try:
        p = subprocess.Popen([BOSUN, 'stop', job], env={**os.environ, 'BOSUN_STOP_FROM': f'the page at {addr}'},
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             errors='replace', start_new_session=True)
    except OSError as e:
        return 500, {'error': f'bosun stop could not run: {e}'}
    try:
        out, _ = p.communicate(timeout=STOP_ANSWER)
    except subprocess.TimeoutExpired:
        threading.Thread(target=p.communicate, daemon=True).start()   # it goes on, and is reaped when it ends
        return 202, {'message': f'{job}: its unit is being stopped.'}
    out = out.strip()
    if p.returncode == 0:
        return 200, {'message': out}
    return (409 if p.returncode == 1 else 400), {'error': out or f'bosun stop ended with {p.returncode}'}


def long_action(auth, action, body):
    """Pin or unpin a person's long-running job: a record of its own, written once; the newest since its start wins.
    The body is JSON, {"user": …, "label": …}. It needs the token, as Stop does: (HTTP status, answer)."""
    if action not in ('pin', 'unpin'):
        return 404, {'error': 'no such action'}
    refused = token_refusal(auth, 'pinning')
    if refused:
        return refused
    try:
        d = json.loads(body or b'{}')
    except ValueError:
        return 400, {'error': 'not JSON'}
    if not isinstance(d, dict) or not longjobs.user_ok(d.get('user')) or not longjobs.label_ok(d.get('label')):
        return 400, {'error': 'a long-running job\'s user, [A-Za-z0-9._-]+, and its label, [A-Za-z0-9_-]+'}
    u, lb = d['user'], d['label']
    if not any(r['kind'] == 'start' and (r['user'], r['label']) == (u, lb) for r in longjobs.records(ROOT)):
        return 404, {'error': f'no long-running job {lb} of {u}'}
    try:
        longjobs.record(ROOT, action, u, lb)
    except OSError as e:
        return 500, {'error': f'the {action} could not be written: {e}'}
    return 200, {'message': f'{action}ned {lb} · {u}'}


# ---- moving a waiting job: the page's drag runs `bosun move`, the same code as the command line ----

MOVE_LOCK = threading.Lock()   # one move at a time: two moves of one queue would interleave their swaps


def move_job(auth, queue, ident, where, other, addr):
    """Move a waiting job just before or after another waiting job of its own queue, with bosun move: (HTTP status,
    answer). It needs the token, as Stop and the settings do. bosun move takes the jobs by name, so a job with no name, or
    whose name another waiting job has, is refused here; bosun move writes the move to the watcher's log, with the
    address it came from."""
    no = token_refusal(auth, 'moving')
    if no:
        return no
    i = ID_OF[queue]
    with MOVE_LOCK:
        waiting = {q: [j for j in (tsp_jobs(q) or []) if j['state'] == 'queued' and not j.get('waiting')] for q in SOCKS}
        mine = {j['id']: j for j in waiting[queue]}
        if ident == other:
            return 409, {'error': f'{i}{ident} cannot go {where} itself'}
        for n in (ident, other):
            if n not in mine:
                return 409, {'error': f'{i}{n} is not waiting in {queue}: only a waiting job moves, among the waiting jobs of its queue'}
        names = [j['label'] for q in SOCKS for j in waiting[q]]
        for n in (ident, other):
            label = mine[n]['label']
            if not label:
                return 409, {'error': f'{i}{n} has no name for bosun move to take it by'}
            if names.count(label) > 1:
                return 409, {'error': f'{label} names more than one waiting job: move it with bosun move by hand'}
        a, b = mine[ident]['label'], mine[other]['label']
        try:
            r = subprocess.run([BOSUN, 'move', a, where, b], env={**os.environ, 'BOSUN_MOVE_FROM': f'the page at {addr}'},
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                               errors='replace', timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            return 500, {'error': f'bosun move could not run: {e}'}
    if r.returncode == 0:
        return 200, {'message': f'{a} moved {where} {b}'}
    return (409 if r.returncode == 1 else 400), {'error': r.stderr.strip() or f'bosun move ended with {r.returncode}'}


# ---- backends (#126): the page's changes run `bosun backend …`, the same code as the command line ----

BACKEND_ACTS = ('add', 'set', 'drain', 'check', 'remove')


def backend_action(auth, action, body):
    """Run bosun backend add, set, drain, check or remove: (HTTP status, answer). It needs the token, as Stop does. The
    body is JSON: {"name": <backend>}, with "host" for add ("user@host") and "set" for set ({key: value}, the keys of
    web/backends.py); each is checked here before bosun is run, and bosun checks it again. A check reaches the backend:
    past STOP_ANSWER seconds, the page is told it is under way, and bosun goes on."""
    no = token_refusal(auth, 'changing the backends')
    if no:
        return no
    if action not in BACKEND_ACTS:
        return 404, {'error': 'no such action'}
    try:
        d = json.loads(body or b'{}')
    except ValueError:
        return 400, {'error': 'not JSON'}
    if not isinstance(d, dict) or not isinstance(d.get('name'), str) or not backends.NAME_RE.match(d['name']):
        return 400, {'error': 'a backend\'s name, [a-z0-9-]+'}
    args = [d['name']]
    if action == 'add':
        host = d.get('host')
        if not isinstance(host, str) or host == 'local' or backends.refusal('host', host):
            return 400, {'error': 'add needs a host, user@host'}
        args.append(host)
    if action == 'set':
        new = d.get('set')
        if not isinstance(new, dict) or not new:
            return 400, {'error': 'set needs settings, {key: value}'}
        for k, v in new.items():
            v = str(v) if isinstance(v, (str, int)) and not isinstance(v, bool) else None
            why = backends.set_refusal(k, v) if v is not None and '\n' not in v else f'{k}: a value'
            if why:
                return 400, {'error': why}
            args.append(f'{k}={v}')
    try:
        p = subprocess.Popen([BOSUN, 'backend', action, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, errors='replace', start_new_session=True)
    except OSError as e:
        return 500, {'error': f'bosun backend could not run: {e}'}
    try:
        out, _ = p.communicate(timeout=STOP_ANSWER)
    except subprocess.TimeoutExpired:
        threading.Thread(target=p.communicate, daemon=True).start()
        return 202, {'message': f'bosun backend {action} {d["name"]} is under way.'}
    out = (out or '').strip()
    if p.returncode == 0:
        return 200, {'message': out}
    return (409 if p.returncode == 1 else 400), {'error': out or f'bosun backend {action} ended with {p.returncode}'}


# ---- trackers (#132): Settings → Trackers. The page's changes run `bosun tracker …`, as Backends runs bosun backend;
# a tracker's brief is read and written here, only inside the config folder; Connect with GitHub runs gh (github.py) ----

TRACKER_ACTS = ('add', 'set', 'remove')
# The keys the page sets. The kind, the tracker and the brief's file are set with bosun tracker on the command line:
# a brief the page writes is the file the tracker names, and the page never names another.
TRACKER_PAGE_KEYS = ('builds_in', 'bot', 'account', 'issues', 'reviews', 'needs', 'label', 'command')
BRIEF_MAX = 64 * 1024   # bytes of a brief


def brief_place(t):
    """A tracker's brief: (its path, the real path where it is inside the config folder, else None)."""
    conf = os.path.realpath(res.config_dir())
    real = os.path.realpath(t['brief'])
    return t['brief'], (real if real.startswith(conf + os.sep) else None)


def trackers_page(auth=None):
    """GET /api/trackers: the trackers, each with where its brief is and whether it is there, and what is left out of
    the file, and why."""
    ts, problems = trackers.read()
    out = []
    for t in ts:
        _, real = brief_place(t)
        out.append({**t, 'brief_here': real is not None, 'brief_there': bool(real and os.path.isfile(real))})
    return {'trackers': out, 'left_out': problems, 'path': trackers.path(), 'writable': writable(auth),
            'bot': trackers.default_bot()}


def tracker_by_name(name):
    if not isinstance(name, str) or not trackers.NAME_RE.match(name):
        return None
    return next((t for t in trackers.read()[0] if t['name'] == name), None)


def brief_read(name):
    """GET /api/tracker/brief?name=<name>: (HTTP status, answer). A brief outside the config folder is not read."""
    t = tracker_by_name(name)
    if t is None:
        return 404, {'error': f'no tracker {name}'}
    path, real = brief_place(t)
    if real is None:
        return 200, {'name': name, 'path': path, 'there': None, 'here': False, 'text': None}
    try:
        with open(real, encoding='utf-8', errors='replace') as f:
            return 200, {'name': name, 'path': path, 'there': True, 'here': True, 'text': f.read(BRIEF_MAX)}
    except FileNotFoundError:
        return 200, {'name': name, 'path': path, 'there': False, 'here': True, 'text': ''}
    except OSError as e:
        return 500, {'error': f'the brief could not be read: {e.strerror}'}


def brief_write(auth, body):
    """POST /api/tracker/brief {name, text}: write a tracker's brief, with the token: (HTTP status, answer). Only to
    the file its brief key names, and only inside the config folder. The text before is kept beside it, dated, as
    install.sh keeps enqueue.md's; the new text is written beside it and moved over it, so a reader never sees half."""
    no = token_refusal(auth, 'changing a brief')
    if no:
        return no
    try:
        d = json.loads(body or b'{}')
    except ValueError:
        return 400, {'error': 'not JSON'}
    if not isinstance(d, dict) or not isinstance(d.get('text'), str):
        return 400, {'error': 'a brief is {"name": <tracker>, "text": <its text>}'}
    t = tracker_by_name(d.get('name'))
    if t is None:
        return 404, {'error': f'no tracker {d.get("name")}'}
    text = d['text'].replace('\r\n', '\n')
    if len(text.encode()) > BRIEF_MAX:
        return 400, {'error': f'a brief is at most {BRIEF_MAX // 1024} KiB'}
    path, real = brief_place(t)
    if real is None:
        return 400, {'error': f'{path} is not in the config folder: change it there'}
    folder = os.path.dirname(real)
    try:
        os.makedirs(folder, exist_ok=True)
        if os.path.realpath(folder) != folder:
            return 400, {'error': f'{path} is not in the config folder: change it there'}
        try:
            with open(real, encoding='utf-8') as f:
                old = f.read()
        except FileNotFoundError:
            old = None
        if old == text:
            return 200, {'message': f'{path} is unchanged'}
        kept = None
        if old is not None:
            stamp, k = datetime.now().strftime('%Y%m%d%H%M%S'), 1
            kept = f'{real}.{stamp}'
            while os.path.lexists(kept):
                k += 1
                kept = f'{real}.{stamp}-{k}'
            with open(kept, 'x', encoding='utf-8') as f:
                f.write(old)
        tmp = f'{real}.new-{os.getpid()}-{threading.get_ident()}'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, real)
    except OSError as e:
        return 500, {'error': f'the brief could not be written: {e.strerror}'}
    return 200, {'message': f'wrote {path}' + (f'; the text before is kept in {os.path.basename(kept)}' if kept else '')}


def run_bosun(words):
    """bosun with its words: (HTTP status, answer), as backend_action runs it."""
    try:
        p = subprocess.Popen([BOSUN, *words], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, errors='replace', start_new_session=True)
    except OSError as e:
        return 500, {'error': f'bosun {words[0]} could not run: {e}'}
    try:
        out, _ = p.communicate(timeout=STOP_ANSWER)
    except subprocess.TimeoutExpired:
        threading.Thread(target=p.communicate, daemon=True).start()
        return 202, {'message': f'bosun {" ".join(words[:2])} is under way.'}
    out = (out or '').strip()
    if p.returncode == 0:
        return 200, {'message': out}
    return (409 if p.returncode == 1 else 400), {'error': out or f'bosun {" ".join(words[:2])} ended with {p.returncode}'}


def tracker_settings(new):
    """The page's {key: value} of a tracker as bosun tracker set's words; (None, why) where one is refused."""
    if not isinstance(new, dict) or not new:
        return None, 'set needs settings, {key: value}'
    words = []
    for k, v in new.items():
        if k not in TRACKER_PAGE_KEYS:
            return None, f'{k}: not set from the page ({", ".join(TRACKER_PAGE_KEYS)})'
        if not isinstance(v, str) or '\n' in v or '\r' in v:
            return None, f'{k}: a value'
        why = trackers.refusal(k, v)
        if why:
            return None, why
        words.append(f'{k}={v.strip()}')
    return words, None


def tracker_action(auth, action, body):
    """Run bosun tracker add, set or remove: (HTTP status, answer). It needs the token, as Backends does. The body is
    JSON: {"name": <tracker>} with "set" for set ({key: value}, of TRACKER_PAGE_KEYS), or for add {"repo":
    <owner/name>, "name": <its name, the repository's where not given>, "set": {...}}, the set run after the add.
    Each is checked here before bosun runs, and bosun checks it again."""
    no = token_refusal(auth, 'changing the trackers')
    if no:
        return no
    if action not in TRACKER_ACTS:
        return 404, {'error': 'no such action'}
    try:
        d = json.loads(body or b'{}')
    except ValueError:
        return 400, {'error': 'not JSON'}
    if not isinstance(d, dict):
        return 400, {'error': 'not {…}'}
    if action == 'add':
        repo, name = d.get('repo'), d.get('name')
        if not isinstance(repo, str) or not trackers.REPO_RE.match(repo):
            return 400, {'error': 'add needs a repository, owner/name'}
        if name is not None and (not isinstance(name, str) or not trackers.NAME_RE.match(name)):
            return 400, {'error': 'a tracker\'s name, [a-z0-9-]+'}
        words = None
        if d.get('set') is not None:
            words, why = tracker_settings(d['set'])
            if why:
                return 400, {'error': why}
        code, a = run_bosun(['tracker', 'add', repo] + ([name] if name else []))
        if code != 200 or not words:
            return code, a
        code2, a2 = run_bosun(['tracker', 'set', name or trackers.name_of(repo), *words])
        if code2 != 200:
            return code2, {'error': f"{a['message']}; but its settings were not set: {a2.get('error', '')}"}
        return 200, {'message': a['message'] + '\n' + a2['message']}
    name = d.get('name')
    if not isinstance(name, str) or not trackers.NAME_RE.match(name):
        return 400, {'error': 'a tracker\'s name, [a-z0-9-]+'}
    if action == 'set':
        words, why = tracker_settings(d.get('set'))
        if why:
            return 400, {'error': why}
        return run_bosun(['tracker', 'set', name, *words])
    return run_bosun(['tracker', 'remove', name])


FLOW = github.Flow()   # Connect with GitHub's device flow: one at a time
ACCOUNTS = {'t': 0, 'v': None}   # gh's accounts, kept a minute: gh auth status asks GitHub of each
ACCOUNTS_KEEP = 60


def github_accounts(fresh=False):
    """GET /api/github/accounts: the accounts gh holds, their scopes, and the active one (the live sessions')."""
    if fresh or ACCOUNTS['v'] is None or time.time() - ACCOUNTS['t'] > ACCOUNTS_KEEP:
        accs, why = github.accounts()
        v = {'accounts': accs or [], 'active': github.active_of(accs)}
        if why:
            v['error'] = why
        ACCOUNTS.update(t=time.time(), v=v)
    return ACCOUNTS['v']


def github_action(auth, method, action, body):
    """Connect with GitHub's changes, each with the token: (HTTP status, answer). POST connect starts the device flow
    (409 where one is under way) and GET connect says how it stands; cancel ends it; repos lists the repositories an
    account sees ({"account": …}); disconnect logs an account out of gh ({"account": …})."""
    no = token_refusal(auth, 'Connect with GitHub')
    if no:
        return no
    if method == 'GET':
        if action != 'connect':
            return 404, {'error': 'no such action'}
        s = FLOW.status()
        if s['state'] == 'done':
            ACCOUNTS.update(v=None)
        return 200, s
    try:
        d = json.loads(body or b'{}')
    except ValueError:
        return 400, {'error': 'not JSON'}
    if not isinstance(d, dict):
        return 400, {'error': 'not {…}'}
    if action == 'connect':
        ok, why = FLOW.start()
        return (202, FLOW.status()) if ok else (409 if FLOW.status()['state'] in github.Flow.BUSY else 500,
                                                {'error': why})
    if action == 'cancel':
        FLOW.cancel()
        return 200, {'message': 'cancelled'}
    account = d.get('account')
    if not isinstance(account, str) or not github.ACCOUNT_RE.match(account):
        return 400, {'error': 'an account, of letters, digits and dashes'}
    if action == 'repos':
        names, why = github.repos(account)
        return (200, {'account': account, 'repos': names}) if names is not None else (409, {'error': why})
    if action == 'disconnect':
        accs, why = github.logout(account)
        ACCOUNTS.update(v=None)
        if accs is None:
            return 409, {'error': why}
        return 200, {'message': f'{account} is disconnected', 'accounts': accs, 'active': github.active_of(accs)}
    return 404, {'error': 'no such action'}


# ---- the notifications of the page itself, by Web Push (#158) ----

def push_page(auth=None):
    """GET /api/push: the public key a browser subscribes with, made at the first ask, or why there is none; and whether
    whoever asks could subscribe one: the token is set, or they are an owner."""
    out = {'key': None, 'writable': writable(auth)}
    try:
        out['key'] = push.public_key()
    except push.Trouble as e:
        out['error'] = str(e)
    return out


def stop_id(w):
    """What names a row of Waits for you among the pushes: its session and when it stopped, as one stop is told once."""
    return f"{w['queue']}/{w['id']}/{w['stopped']}"


def push_waiting():
    """GET /api/push/waiting: what the service worker shows on a push, the rows of Waits for you, the newest first, each
    with when the watcher first sent it, or null: the push a browser has just had is of the one sent last. Beside them the
    notices held (#169), in a list of their own, which a worker from before them does not read, each with the browsers that
    were sent it (push.mark). The rows are
    worked out at the request: the page's own state may be from before the row came. An id is of one stop alone, so that
    a browser shows each once."""
    try:
        sent = push.sent()
    except push.Trouble:   # the watcher's log says it; the rows are still to be shown
        sent = {}
    rows = []
    for w in rows_in_time() if NOTICES.held() else for_you_now():
        rows.append({'key': f"{w['queue']}/{w['id']}", 'id': stop_id(w), 'text': w['text'], 'sent': sent.get(stop_id(w)),
                     'title': f"Question: {w['label']}" if w['why'] == 'question' else w['label']})
    return {'rows': rows, 'notices': NOTICES.held()}


NOTICES = push.Notices()   # what POST /api/notify took (#169), for the service worker
ROWS_WAIT = 6   # seconds the rows may take where a notice is held: the worker waits 8 for the answer (ASK_MS of sw.js)


def rows_in_time():
    """The rows of Waits for you, or none where they cannot be worked out, or not in time: no notice is lost with them."""
    got = []

    def work():
        try:
            got.append(for_you_now())
        except Exception as e:   # noqa: BLE001  whatever it is, the notices are still to be shown
            print(f'bosun web: the rows for a push: {type(e).__name__}', file=sys.stderr)
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(ROWS_WAIT)
    return got[0] if got else []


def log_notice(auth, addr, went):
    """One line of the watcher's log for a notice taken: who asked, from where, and to how many browsers it went; never a word
    of the notice. It begins with words and no name before a colon, so no reader of the log takes it for a job's."""
    by = 'the token' if bearer(auth) else "an owner's login"
    line = f"{datetime.now().astimezone().isoformat(timespec='seconds')} a notice by {by}, from {addr}, went to {went}\n"
    try:
        with open(W + '/watch.log', 'a', encoding='utf-8') as f:
            f.write(line)
    except OSError as e:
        print(f'bosun web: a notice could not be logged: {type(e).__name__}', file=sys.stderr)


def push_notice(auth, body, addr):
    """POST /api/notify {"title": …, "message": …, "url": …}: a push to every browser subscribed, whose service worker then
    shows these words, and a tap opens the address: (HTTP status, answer). It needs the token, or an owner. A success says
    that a browser took it, and how many; where none did, it is an error, so that a script knows that nobody was told, and
    the notice is not held. It is not sent again later."""
    no = token_refusal(auth, 'asking for a notification')
    if no:
        return no
    try:
        d = json.loads(body)
    except (ValueError, RecursionError):
        return 400, {'error': 'not JSON'}
    why = push.notice_refusal(d) if isinstance(d, dict) else 'a JSON object, {"title": …, "message": …, "url": …}'
    if why:
        return 400, {'error': why}
    try:
        to = push.endpoints()
        key = push.private_key() if to else None
    except push.Trouble as e:
        log_notice(auth, addr, f'no browser ({e})')
        return 500, {'error': str(e)}
    held = NOTICES.add(d['title'], d['message'], d['url'], to)   # before the pushes: a browser asks for it as it wakes
    said = push.tell(key, to, lambda e: NOTICES.missed(held, e))
    took, gone = said.count(None), said.count(push.GONE)
    why = sorted({x for x in said if x not in (None, push.GONE)})
    out = {'browsers': len(to), 'took': took, 'failed': len(to) - took - gone, 'gone': gone, 'why': why}
    notes = [f"{out['failed']} failed, {', '.join(why)}"] * bool(why) + [f'{gone} gone, removed'] * bool(gone)
    log_notice(auth, addr, f"{took} of {len(to)} browser{'' if len(to) == 1 else 's'}" + (f" ({'; '.join(notes)})" if notes else ''))
    if took:
        return 200, out
    NOTICES.drop(held)
    if why:
        return 503, {'error': f"no browser took it: {', '.join(why)}", **out}
    return 409, {'error': 'no browser has notifications turned on', **out}


def push_subscribe(auth, body):
    """Keep a browser's subscription, of which only its endpoint: (HTTP status, answer). It needs the token. No endpoint
    is in an answer."""
    no = token_refusal(auth, 'turning notifications on')
    if no:
        return no
    try:
        d = json.loads(body)
    except ValueError:
        return 400, {'error': 'not JSON'}
    endpoint = d.get('endpoint') if isinstance(d, dict) else None
    why = push.refusal(endpoint)
    if why:
        return 400, {'error': why}
    try:
        push.add(endpoint)
    except push.Trouble as e:
        return 500, {'error': str(e)}
    return 200, {'ok': True}


# ---- the server ----

class Hub:
    """The state, worked out every few seconds while someone looks, and pushed when it changes."""
    def __init__(self):
        self.cond = threading.Condition()
        self.state, self.digest, self.version = None, None, 0
        self.demand = time.time()
        self.loads = 0   # counts the samples of the jobs' load: they go apart from the state, which they do not change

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
                    print(f'bosun web: {type(e).__name__}: {e}', file=sys.stderr)
            time.sleep(TICK)

    def wake(self):
        """The streams look again: a job's load has a new sample."""
        with self.cond:
            self.loads += 1
            self.cond.notify_all()

    def get(self):
        self.demand = time.time()
        with self.cond:
            if self.state is None:
                self.cond.wait(timeout=20)
            return self.state, self.version


HUB = Hub()


# ---- the load of each running job (#159): sampled every few seconds, in memory, and kept in the database (#166) ----

_listed = {}   # queue -> the ids its last list had, in any state


def load_over(job):
    """Whether a job that does not run is known to have ended: its queue lists its id, as finished or as another job's. One
    that is not listed may be of a queue that answered with nothing, or began anew."""
    q, _, ident = job.partition('/')
    if q == 'outside':
        return True   # a session outside the queues that the process table no longer has has ended (#179)
    return int(ident) in _listed.get(q, ())


LOADS = load.Loads(read=lambda host, text: load.read(host, text, PROC), changed=HUB.wake, over=load_over)
STORE = None   # the database, which main() opens


def load_wants():
    """Each running job and where its processes start (load.py), here or on the backend it was placed on; None where a
    queue that is there does not answer, as nothing is then known to have ended."""
    entries, there = backends.load()
    where, raw = backends.placed(BACKENDS_ROOT) if there else {}, dict(entries)
    out = {}
    for q in SOCKS:
        jobs = tsp_jobs(q)
        if jobs is None and os.path.exists(SOCKS[q]):
            return None
        _listed[q] = {j['id'] for j in jobs or []}
        for j in jobs or []:
            if j['state'] != 'running':
                continue
            ident = f"{ID_OF[q]}{j['id']}"
            b = raw.get(where.get(ident))   # a planner round too, placed as a session is (#147)
            host = None if b is None or backends.is_local(b) else b['host']
            info = tsp_info(j)
            if info.get('lost'):
                return None
            run = (info['start'], j['label'])   # both are the queue's own words, the same after a restart of Bosun
            if run[0] is None:   # the queue did not say it this time: a job that is known has the start it had
                known = LOADS.run_of(f"{q}/{j['id']}")
                run = known if known and known[1] == j['label'] else run
            w, name = {'host': host, 'run': run, 'start': run[0]}, f'BOSUN_JOB={ident}'
            if q == 'builds':
                w.update({'pid': job_pid(j), 'env': name} if host is None else {'unit': f'bosun-{ident}.scope'})
            elif runs.of_label(j['label']):   # a job of bosun run: in its caller's terminal, or over ssh from there
                h = runs.hold_of(j['cmd'])   # the caller's pid
                w.update({'pid': h[1] if h else None, 'env': name} if host is None else {'env': name})
            else:
                w.update({'window': f"watchbill:{j['label']}", 'env': f"BOSUN_SESSION={j['label']}"})
            out[f"{q}/{j['id']}"] = w
    # each session outside the queues (#179), from its pid, as the last look at the process table found it
    with _outside_lock:
        outs = list(OUTSIDE.last)
    for o in outs:
        out[f"outside/{o['pid']}"] = {'host': None, 'run': (o['start'], outside.activity(o)[1]), 'start': o['start'],
                                      'pid': o['pid']}
    return out


_job_pids = {}


def job_pid(j):
    """The pid of a running job of a queue (tsp -p), asked once while it runs; None where there is none."""
    key = (j['queue'], j['id'], tsp_info(j)['start'], j['label'])
    if key not in _job_pids:
        try:
            pid = int((tsp(j['queue'], '-p', str(j['id'])) or '').strip())
        except ValueError:
            return None
        if len(_job_pids) > 200:
            _job_pids.clear()
        _job_pids[key] = pid
    return _job_pids[key]


def load_sampler():
    while True:
        try:
            wants = load_wants()
            if wants is not None:
                LOADS.step(wants, time.time())
        except Exception as e:
            print(f'bosun web: load: {type(e).__name__}: {e}', file=sys.stderr)
        time.sleep(load.EVERY)


def store_pass():
    """One batch to the database. Where it was not open (a file that was away, corrupt or removed is begun anew at once) what it
    has is taken first, and what it has not is given to it."""
    for _ in range(2):
        STORE.open()
        if STORE.fresh:
            kept = STORE.unfinished()
            if kept is not None:   # else it is asked again at the next pass
                LOADS.adopt(kept)
                SAMPLES.adopt()
                STORE.fresh = False
        LOADS.save()
        kept = STORE.fuller()
        if kept:   # of a run sampled anew while the database could not be read, it has the part before
            LOADS.adopt(kept)
            LOADS.save()
        if STORE.flush() or STORE.db is not None:
            return


def store_try():
    """A pass that stops the server for nothing."""
    try:
        store_pass()
    except Exception as e:
        print(f'bosun web: database: {type(e).__name__}: {e}', file=sys.stderr)


def store_writer():
    while True:
        time.sleep(store.WRITE_EVERY)
        store_try()


def ended_loads(asked):
    """GET /api/loads?jobs=<queue>/<id>@<start>,…: the lines of jobs that ended (#166), as the event load has those that run,
    by the words asked with: null where nothing is kept of a job, for good; a job left out is not known to have ended yet, or
    the database is not open, and may be asked again. The start tells the runs of an id apart. Of a session that only the
    watcher's log has, the start is when the log says it was started, as it was queued: its run is the one of its label
    within the log's times."""
    out, logged = {}, None
    for word in asked[:LOADS_MOST]:
        m = re.fullmatch(r'(builds|sessions|plans|outside)/(\d{1,9})@(\d{1,12}(?:\.\d{1,9})?)', word)
        if not m:
            continue
        job, start, x = f'{m.group(1)}/{int(m.group(2))}', float(m.group(3)), None
        runs_ = [(*run, None, None) for run in [LOADS.run_of(job)] if run and run[0] is not None]
        kept, sure = STORE.runs(job) if STORE else ((), False)
        for r in kept:
            if r[:2] not in [y[:2] for y in runs_]:   # one that is sampled has no line, whatever was written before
                runs_.append(r)
        got = [r for r in runs_ if abs(r[0] - start) < 1]
        if not got and m.group(1) == 'sessions':
            logged = logged_sessions(LOG.get()) if logged is None else logged
            x = next((x for x in logged if x['id'] == int(m.group(2)) and abs(x['start'] - start) < 1), None)
            got = [r for r in runs_ if x and r[1] == x['label'] and r[0] <= x['end'] and (r[2] is None or r[2] >= x['start'])]
        if got:
            line = max(got, key=lambda r: r[0])[3]
            if line is not None:
                out[word] = line or None
        elif sure:
            out[word] = None
    return {'jobs': out, 'open': STORE is not None and STORE.db is not None}


def sampler():
    while True:
        try:
            counts = {}
            for q in SOCKS:
                js = tsp_jobs(q)
                counts[q] = sum(1 for j in js if j['state'] == 'running') if js is not None else 0
            more = {}
            st = HUB.state
            for r in (st or {}).get('resources', []):
                if r['name'] == 'claude':
                    more.update(claude_sample(r, time.time()))
                elif r['kind'] == 'use':
                    more.setdefault('uses', {})[r['name']] = len(r['holders'])
            SAMPLES.take(counts, more)
            outside_now(time.time())   # so that since when one is idle or suspended is seen while no one looks
        except Exception as e:
            print(f'bosun web: sample: {type(e).__name__}: {e}', file=sys.stderr)
        time.sleep(SAMPLE_EVERY)


def token_scanner():
    while True:
        try:
            TOKENS.scan()
        except Exception as e:
            print(f'bosun web: tokens: {type(e).__name__}: {e}', file=sys.stderr)
        time.sleep(60)


STATIC = {'/': ('index.html', 'text/html; charset=utf-8'), '/index.html': ('index.html', 'text/html; charset=utf-8'),
          '/qr.js': ('qr.js', 'text/javascript; charset=utf-8'),   # the QR code of a pairing link (#168)
          '/app.css': ('app.css', 'text/css; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          # the home screen's icon and the manifest (#104): made once from docs/bosun.svg, see the README
          '/icon-180.png': ('icon-180.png', 'image/png'), '/icon-512.png': ('icon-512.png', 'image/png'),
          '/manifest.webmanifest': ('manifest.webmanifest', 'application/manifest+json; charset=utf-8'),
          # the service worker, at the root so that it is the whole page's (#158)
          '/sw.js': ('sw.js', 'text/javascript; charset=utf-8')}


class Handler(BaseHTTPRequestHandler):
    server_version = 'bosun-web'

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype='application/json', headers=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        """Every answer, a stream's and an error's too, forbids showing it in a frame: another site could lay the page unseen
        under its own, and lead an owner whose login the frame has to click there (#168)."""
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "frame-ancestors 'none'")
        super().end_headers()

    def json(self, obj, code=200):
        self.send(code, json.dumps(obj, separators=(',', ':')).encode())

    def told(self, s):
        """The state, which all share, as this request's person is told it: an owner may stop a job with no token set (#168)."""
        return s if s.get('stop') or not owner(self.headers) else {**s, 'stop': True}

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
            return self.json(self.told(s or {}))
        if p == '/api/samples':
            try:
                h = min(max(float(parse_qs(u.query).get('hours', ['24'])[0]), 0.25), KEEP_DAYS * 24)
            except ValueError:
                h = 24
            return self.json(SAMPLES.series(h))
        if p == '/api/loads':
            return self.json(ended_loads(parse_qs(u.query).get('jobs', [''])[0].split(',')))
        m = re.fullmatch(r'/api/log/(builds|sessions|plans)/(\d{1,9})(/raw|/events)?', p)
        if m:
            q, ident = m.group(1), int(m.group(2))
            if m.group(3) == '/raw':
                raw = log_raw(q, ident)
                if raw is None:
                    return self.send(404, b'no log', 'text/plain')
                return self.send(200, raw, 'text/plain; charset=utf-8',
                                 {'Content-Disposition': f'attachment; filename="{ID_OF[q]}{ident}.log"'})
            try:
                start = max(0, int(parse_qs(u.query).get('from', ['0'])[0]))
            except ValueError:
                start = 0
            if m.group(3) == '/events':
                return self.log_events(q, ident, start)
            d = job_log(q, ident, start)
            return self.json(d) if d else self.json({'error': 'no such job'}, 404)
        m = re.fullmatch(r'/api/job/outside/(\d+)@(\d+)', p)   # a run of a session outside the queues (#179)
        if m:
            d = outside_detail(int(m.group(1)), int(m.group(2)))
            return self.json(d) if d else self.json({'error': 'no such job'}, 404)
        m = re.fullmatch(r'/api/job/(builds|sessions|plans|held)/(\d+)', p)
        if m:
            d = detail(m.group(1), int(m.group(2)))
            return self.json(d) if d else self.json({'error': 'no such job'}, 404)
        if p == '/events':
            return self.events()
        if p == '/api/who':
            return self.json(who(self.headers))
        if p == '/api/settings':
            return self.json(settings(self.headers))
        if p == '/api/push':
            return self.json(push_page(self.headers))
        if p == '/api/push/waiting':
            return self.json(push_waiting())
        if p == '/api/trackers':
            return self.json(trackers_page(self.headers))
        if p == '/api/tracker/brief':
            code, obj = brief_read(parse_qs(u.query).get('name', [''])[0])
            return self.json(obj, code)
        if p == '/api/github/accounts':
            return self.json(github_accounts())
        if p == '/api/github/connect':
            code, obj = github_action(self.headers, 'GET', 'connect', None)
            return self.json(obj, code)
        self.send(404, b'not found', 'text/plain')

    def do_POST(self):
        m = re.fullmatch(r'/api/move/(builds|sessions|plans)/(\d{1,9})/(before|after)/(\d{1,9})', urlparse(self.path).path)
        if m:
            code, obj = move_job(self.headers, m.group(1), int(m.group(2)), m.group(3),
                                 int(m.group(4)), self.client_address[0])
            return self.json(obj, code)
        m = re.fullmatch(r'/api/stop/long/([^/]{1,64})/([^/]{1,64})', urlparse(self.path).path)
        if m:
            code, obj = stop_long(self.headers, m.group(1), m.group(2), self.client_address[0])
            return self.json(obj, code)
        m = re.fullmatch(r'/api/long/([a-z]{1,16})', urlparse(self.path).path)
        if m:
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 4096:
                return self.json({'error': 'too long'}, 413)
            code, obj = long_action(self.headers, m.group(1), self.rfile.read(n))
            return self.json(obj, code)
        m = re.fullmatch(r'/api/stop/(builds|sessions|plans)/(\d{1,9})', urlparse(self.path).path)
        if m:
            code, obj = stop_job(self.headers, m.group(1), int(m.group(2)), self.client_address[0])
            return self.json(obj, code)
        m = re.fullmatch(r'/api/backend/([a-z]+)', urlparse(self.path).path)
        if m:
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 4096:
                return self.json({'error': 'too long'}, 413)
            code, obj = backend_action(self.headers, m.group(1), self.rfile.read(n))
            return self.json(obj, code)
        m = re.fullmatch(r'/api/(tracker|github)/([a-z]+)', urlparse(self.path).path)
        if m:
            big = m.group(2) == 'brief'
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= (6 * BRIEF_MAX + 1024 if big else 4096):   # a brief JSON-escaped
                return self.json({'error': 'too long'}, 413)
            auth, data = self.headers, self.rfile.read(n)
            if m.group(1) == 'github':
                code, obj = github_action(auth, 'POST', m.group(2), data)
            elif big:
                code, obj = brief_write(auth, data)
            else:
                code, obj = tracker_action(auth, m.group(2), data)
            return self.json(obj, code)
        p = urlparse(self.path).path
        act = {'/api/settings': change_settings, '/api/push/subscribe': push_subscribe, '/api/pair': pair_use,
               '/api/pair/new': pair_new, '/api/notify': lambda auth, body: push_notice(auth, body, self.client_address[0])}.get(p)
        if act is None:
            return self.send(404, b'not found', 'text/plain')
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= 4096:
            return self.json({'error': 'too long'}, 413)
        code, obj = act(self.headers, self.rfile.read(n))
        self.json(obj, code)

    def events(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            # the stream's id says which Bosun this is: after a restart the page drops the load it kept of finished jobs (#162),
            # and asks for the lines the database has (#166)
            self.wfile.write(f'retry: 3000\nid: {LOADS.began}\n\n'.encode())
            seen, loads, last = -1, -1, time.time()
            while True:
                s, v = HUB.get()
                n = HUB.loads
                if n != loads and s is not None:   # the jobs' load (#159), an event of its own, before a state that shows it
                    self.wfile.write(b'event: load\ndata: ' + json.dumps(LOADS.series(), separators=(',', ':')).encode() + b'\n\n')
                    self.wfile.flush()
                    loads, last = n, time.time()
                if s is not None and v != seen:
                    self.wfile.write(b'data: ' + json.dumps(self.told(s), separators=(',', ':')).encode() + b'\n\n')
                    self.wfile.flush()
                    seen, last = v, time.time()
                elif time.time() - last >= KEEPALIVE:
                    self.wfile.write(b': keep-alive\n\n')
                    self.wfile.flush()
                    last = time.time()
                with HUB.cond:
                    if HUB.version == seen and HUB.loads == loads:
                        HUB.cond.wait(timeout=KEEPALIVE)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


    def log_events(self, queue, ident, start):
        """A job's log as it grows: the new lines of a build (with the failure and sections of the whole), a session's
        window when it changes; it ends when the job does not run any more, after its last lines."""
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(b'retry: 3000\n\n')
            seen, last = None, time.time()
            while True:
                d = job_log(queue, ident, start)
                if d is None:
                    self.wfile.write(b'event: end\ndata: {}\n\n')
                    self.wfile.flush()
                    return
                sig = (d['state'], d['total'], d['lines'] if queue != 'builds' else None)
                if sig != seen:
                    self.wfile.write(b'data: ' + json.dumps(d, separators=(',', ':')).encode() + b'\n\n')
                    self.wfile.flush()
                    seen, last = sig, time.time()
                    if queue == 'builds':
                        start = d['total']
                if d['state'] not in ('running', 'queued'):
                    self.wfile.write(b'event: end\ndata: {}\n\n')
                    self.wfile.flush()
                    return
                if time.time() - last >= KEEPALIVE:
                    self.wfile.write(b': keep-alive\n\n')
                    self.wfile.flush()
                    last = time.time()
                time.sleep(LOG_TICK)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    global SAMPLES, STORE
    srv = Server((BIND, PORT), Handler)   # first: where the port is taken, nothing is begun
    STORE = store.Store(DB, os.path.join(STATE_DIR, 'samples.jsonl'), store.days('BOSUN_LOAD_DAYS', 30), store.days('BOSUN_HOST_DAYS', 7))
    LOADS.store = STORE
    before = signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))   # systemd's stop: the last batch is written below
    try:
        STORE.open()
        SAMPLES = Samples(STORE)
        store_try()   # the jobs the database has are taken before the first sample
        for f in (HUB.loop, sampler, token_scanner, load_sampler, store_writer):
            threading.Thread(target=f, daemon=True).start()
        access.settings()   # says what is wrong in them, before anyone asks
        print(f'bosun web: http://{BIND}:{PORT}/ (Ctrl-c to stop)', file=sys.stderr)
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            if SAMPLES is not None:
                store_try()
        finally:
            STORE.close()
            signal.signal(signal.SIGTERM, before)


if __name__ == '__main__':
    main()
