#!/usr/bin/env python3
"""The sessions running on the host outside Bosun's queues (#66): a `wb start <role> <plan>` run by hand, a `claude` run
by hand, an Ollama runner. They hold memory, cores and Claude, and the queues did not start them, so they are found
here, shown and counted. Python's standard library only; it asks no network.

They are found by the process table alone, /proc (BOSUN_PROC for another folder; the tests give a tree of their own): each
process's command line, its state, start time, resident memory, CPU time, terminal and parent. Nothing of wb's records
and no transcript is read. A process is a queue's, and so not outside, where it or one of its parents is a running job
of a queue (tsp -p of the job), or where its terminal is a pane of a window Bosun made for a running session or planner
round (watchbill:<label>, as tmux list-panes -a says). Of the processes found, only the top one of a tree is a session: a
`claude` under a `wb start` is that wb's, and its memory and CPU time count in it.

The First Mate's own session (#123), the claude that bosun delegate start opened in the window watchbill:delegate, or one
with BOSUN_SESSION=delegate in its environment, is not outside either: its state is the Mate's symbol and pane on the page.
Only the top one of such claudes is the Mate. What it runs is not the Mate's: a wb start or a claude under it is a
session outside, the top of its own tree.

The same table tells what a session in a window of Bosun's waits on (#89): the shell its claude runs for its newest tool
call, its command after Claude Code's preamble, and since when it runs, where that is longer than a few minutes. It is
worked out on each pass and nothing of it is kept.

A session outside the queue takes a slot of the sessions queue, and its declared need (sessions_memory_gb and
sessions_cores) is held on the host before the slots are fitted (resources.py's fits). A suspended one (state T, as
after Ctrl-Z) holds its memory but not its cores. An Ollama runner is shown with its memory, and takes no slot: it is a
model's server, used by a session, not a session of its own.

An outside `wb start <role> …` is watched for the length of its run (#109): the watcher's pass (outside.py pass) says in
its log when it first sees one, "outside: <command> (pid <pid> from <start>): seen", and when it no longer sees it,
"…: ended; <role> ran <seconds>s", from its first sight. The log is all that is kept; eta.py reads the lengths, and the
page gives the row of a role with three runs or more the bar of its median and an ETA. Other outside commands are not
watched.

Run as a program:
  outside.py list        a line each: the command, its state, since when, its time, its memory, its terminal, its pid
  outside.py pass [-n]   the watcher's lines of the outside wb starts first seen or ended since its last pass
"""
import os
import re
import shlex
import subprocess
import sys
import time

GIB = 2 ** 30
HZ = os.sysconf('SC_CLK_TCK') if hasattr(os, 'sysconf') else 100
PAGE = os.sysconf('SC_PAGE_SIZE') if hasattr(os, 'sysconf') else 4096
QUEUES = ('builds', 'sessions', 'plans')
SUSPENDED_WARN = 600   # seconds suspended before a warning
IDLE_WARN = 3600       # seconds with no CPU time added before a warning
KNOWN = 90             # a suspension's start is known where the process was last seen running at most this long before
WAIT_SHOWN = 300       # seconds a session waits on one command before its row says so (#89)
WAIT_WIDTH = 120       # the most characters of the command waited on that are shown
SHELLS = ('bash', 'zsh', 'sh')
MATE_WINDOW = 'watchbill:delegate'   # the First Mate's window, as bosun delegate start opens it (#113, #123)
MATE_ENV = b'BOSUN_SESSION=delegate'
JOB_RE = re.compile(r'^(\d+)\s+(running)\s+\S+\s+(?:\[([^\]]*)\])?')


def proc_dir():
    return os.environ.get('BOSUN_PROC') or '/proc'


def root_dir():
    return os.environ.get('BOSUN_ROOT') or '/var/tmp/bosun'


# ---- the process table ----

def tty_name(nr):
    """A terminal's name from stat's tty_nr: /dev/pts/<n>, /dev/tty<n>, or None for none."""
    major = (nr >> 8) & 0xfff
    minor = (nr & 0xff) | ((nr >> 12) & 0xfff00)
    if 136 <= major <= 143:
        return f'/dev/pts/{(major - 136) * 256 + minor}'
    if major == 4:
        return f'/dev/tty{minor}' if minor < 64 else f'/dev/ttyS{minor - 64}'
    return None if nr == 0 else f'tty {major}:{minor}'


def read(proc=None):
    """Every process of the table: pid, parent, state, start (epoch), resident memory (bytes), CPU time (seconds, its
    own and its children's that ended), terminal and command line. A process that ends while it is read is left out."""
    proc = proc or proc_dir()
    btime = 0
    try:
        with open(os.path.join(proc, 'stat')) as f:
            for line in f:
                if line.startswith('btime '):
                    btime = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    out = {}
    try:
        names = os.listdir(proc)
    except OSError:
        return out
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(proc, name, 'stat')) as f:
                stat = f.read()
            with open(os.path.join(proc, name, 'cmdline'), 'rb') as f:
                raw = f.read()
        except OSError:
            continue
        try:
            f = stat[stat.rindex(')') + 2:].split()   # the command's name in () may hold spaces
            out[int(name)] = {
                'pid': int(name), 'ppid': int(f[1]), 'state': f[0], 'tty': tty_name(int(f[4])),
                'cpu': sum(int(x) for x in f[11:15]) / HZ, 'start': btime + int(f[19]) / HZ, 'rss': int(f[21]) * PAGE,
                'argv': [a.decode('utf-8', 'replace') for a in raw.split(b'\0') if a]}
        except (ValueError, IndexError):
            continue
        if kind_of(out[int(name)]['argv']) == 'claude':   # the Mate's mark (#123): its environment, read for a claude alone
            try:
                with open(os.path.join(proc, name, 'environ'), 'rb') as f:
                    out[int(name)]['mate'] = MATE_ENV in f.read().split(b'\0')
            except OSError:
                pass
    return out


def kind_of(argv):
    """What a command line is: 'wb' (wb start), 'claude', 'ollama' (a runner), else None."""
    if not argv:
        return None
    base = os.path.basename(argv[0])
    if base == 'wb' and argv[1:2] == ['start']:
        return 'wb'
    if base == 'claude' or (base in ('node', 'bun') and len(argv) > 1 and
                            (os.path.basename(argv[1]) == 'claude' or '/claude-code/' in argv[1])):
        return 'claude'
    if base == 'ollama' and argv[1:2] == ['runner']:
        return 'ollama'
    return None


def role_of(argv):
    """The role of a wb start: its first word after start that is no option (wb start --unattended reviewer x)."""
    return next((a for a in argv[2:] if not a.startswith('-')), None)


def command_of(argv, kind, width=120):
    """The command as it is shown: the program's name and its words, wb start's role and plan alone."""
    if kind == 'wb':
        words = ['wb'] + argv[1:4]
    elif kind == 'claude':
        words = ['claude'] + argv[2 if os.path.basename(argv[0]) in ('node', 'bun') else 1:]
    else:
        words = ['ollama'] + argv[1:]
    s = ' '.join(words)
    return s if len(s) <= width else s[:width - 1] + '…'


def ancestors(procs, pid):
    """The parents of a process, nearest first (a loop in the table ends the chain)."""
    seen, out = {pid}, []
    p = procs.get(pid, {}).get('ppid')
    while p and p in procs and p not in seen:
        out.append(p)
        seen.add(p)
        p = procs[p]['ppid']
    return out


def mate_pids(procs, panes):
    """The First Mate's own session (#123): each claude in the window delegate or with BOSUN_SESSION=delegate, but one
    under another such claude (what the Mate runs has its window's terminal or its environment too)."""
    marked = {p['pid'] for p in procs.values() if kind_of(p['argv']) == 'claude' and
              (p.get('mate') or (p['tty'] and panes.get(p['tty']) == MATE_WINDOW))}
    return {x for x in marked if not marked.intersection(ancestors(procs, x))}


def find(procs, queue_pids=(), queue_ttys=(), panes=None):
    """The sessions outside the queues, the oldest first: each a dict of pid, kind, cmd, start, rss (of its tree), cpu
    (of its tree), state (running or suspended), terminal, and slot (whether it takes a session slot)."""
    panes = panes or {}
    queue_pids = {p for p in queue_pids if p and p > 1}   # never init: everything descends from it
    kids = {}
    for p in procs.values():
        kids.setdefault(p['ppid'], []).append(p['pid'])

    def tree(pid):
        out, todo = [], [pid]
        while todo:
            x = todo.pop()
            out.append(x)
            todo.extend(k for k in kids.get(x, []) if k not in out)
        return out
    mates = mate_pids(procs, panes)
    found = []
    for p in procs.values():
        k = kind_of(p['argv'])
        if not k or p['pid'] in mates:
            continue
        up = ancestors(procs, p['pid'])
        if p['pid'] in queue_pids or queue_pids.intersection(up) or (p['tty'] and p['tty'] in queue_ttys):
            continue
        if any(kind_of(procs[a]['argv']) and a not in mates for a in up):
            continue   # a claude under a wb start is that wb's; what the Mate runs is not the Mate's
        t = tree(p['pid'])
        if p['tty'] in panes:
            term = panes[p['tty']]
        elif p['tty'] and any(os.path.basename((procs[a]['argv'] or [''])[0]).startswith('sshd') for a in up):
            term = 'an ssh terminal'
        else:
            term = p['tty'] or 'no terminal'
        found.append({'pid': p['pid'], 'kind': k, 'cmd': command_of(p['argv'], k), 'start': round(p['start']),
                      'rss': sum(procs[x]['rss'] for x in t), 'cpu': round(sum(procs[x]['cpu'] for x in t), 2),
                      'state': 'suspended' if p['state'] == 'T' else 'running', 'terminal': term, 'slot': k != 'ollama',
                      **({'role': role_of(p['argv'])} if k == 'wb' else {})})
    return sorted(found, key=lambda e: (e['start'], e['pid']))


# ---- what a session in a window of Bosun waits on (#89) ----

def waited_on(argv, width=None):
    """The command of a shell Claude Code runs for a tool call, in one line cut to a width: the words it evals after its
    preamble. None for a process that is no such shell (a server claude started, say)."""
    width = width or WAIT_WIDTH
    if len(argv) < 3 or os.path.basename(argv[0]) not in SHELLS or argv[1] != '-c':
        return None
    try:
        words = shlex.split(argv[2])
    except ValueError:
        return None
    at = [i for i, w in enumerate(words[:-1]) if w == 'eval']
    if not at:
        return None
    s = ' '.join(words[at[-1] + 1].split())
    return s if len(s) <= width else s[:width - 1] + '…'


def waits(procs, panes, now):
    """What the sessions in tmux's windows wait on, by window (session:window): for the claude on a window's terminal,
    its newest tool call's command and since when it runs, where it has run WAIT_SHOWN or longer. The shell's own words
    are shown, so a sleep or a gh under its loop is shown as the loop. Nothing is kept: each pass looks again."""
    kids = {}
    for p in procs.values():
        kids.setdefault(p['ppid'], []).append(p)
    out = {}
    for p in procs.values():
        w = panes.get(p['tty'])
        if not w or kind_of(p['argv']) != 'claude' or any(kind_of(procs[a]['argv']) == 'claude'
                                                          for a in ancestors(procs, p['pid'])):
            continue
        calls = [(k['start'], k['pid'], c) for k in kids.get(p['pid'], []) for c in [waited_on(k['argv'])] if c]
        if not calls:
            continue
        start, _, cmd = max(calls)
        if now - start >= WAIT_SHOWN and (w not in out or out[w]['since'] < round(start)):
            out[w] = {'cmd': cmd, 'since': round(start)}
    return out


# ---- the queues' side: what is theirs ----

def tsp_default(queue, *args):
    sock = os.path.join(root_dir(), f'{queue}.sock')
    if not os.path.exists(sock):   # tsp would start a server for it
        return None
    try:
        r = subprocess.run(['tsp', *args], env={**os.environ, 'TS_SOCKET': sock}, capture_output=True, text=True,
                           errors='replace', timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout


def panes_default():
    try:
        r = subprocess.run(['tmux', 'list-panes', '-a', '-F', '#S:#W #{pane_tty}'], capture_output=True, text=True,
                           errors='replace', timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ''
    return r.stdout if r.returncode == 0 else ''


def parse_panes(text):
    """tmux list-panes -a -F '#S:#W #{pane_tty}': each pane's terminal and its session:window."""
    out = {}
    for line in text.splitlines():
        w, _, tty = line.rpartition(' ')
        if w and tty.startswith('/dev/'):
            out[tty] = w
    return out


_pids = {}


def queue_side(tsp, panes):
    """The pids of the queues' running jobs (tsp -p, kept while the job runs) and the terminals of the windows Bosun made
    for its running sessions and planner rounds."""
    pids, labels, live = set(), set(), set()
    for q in QUEUES:
        for line in (tsp(q, '-l') or '').splitlines()[1:]:
            m = JOB_RE.match(line)
            if not m:
                continue
            key = (q, int(m.group(1)), line)
            live.add(key)
            if key not in _pids:
                try:
                    _pids[key] = int((tsp(q, '-p', m.group(1)) or '').strip())
                except ValueError:
                    continue
            pids.add(_pids[key])
            if q != 'builds' and m.group(3):
                labels.add(f'watchbill:{m.group(3)}')
    for k in [k for k in _pids if k not in live]:
        del _pids[k]
    return pids, {tty for tty, w in panes.items() if w in labels}


def scan(proc=None, tsp=None, panes=None):
    """The sessions outside the queues on this host now."""
    pn = parse_panes((panes or panes_default)())
    pids, ttys = queue_side(tsp or tsp_default, pn)
    return find(read(proc), pids, ttys, pn)


def held(entries, conf):
    """The needs the sessions outside hold on the host, as (memory GiB, cores): a session's need, a suspended one's
    memory alone."""
    return [(conf['sessions_memory_gb'], conf['sessions_cores'] if e['state'] == 'running' else 0)
            for e in entries if e['slot']]


# ---- what is known only over time: since when suspended, since when idle ----

class Tracker:
    """What the server sees of each session outside over its passes: since when its CPU time has not grown, and since
    when it is suspended. Kept in memory only; a session that is gone is forgotten. A suspension's start is known only
    where the session was seen running shortly before (KNOWN); else it is only known to be suspended since it was seen."""
    def __init__(self):
        self.seen = {}

    def observe(self, entries, now):
        keep = {}
        for e in entries:
            k = (e['pid'], e['start'])
            o = self.seen.get(k)
            if o is None:
                o = {'cpu': e['cpu'], 'cpu_t': now, 'stop_t': now if e['state'] == 'suspended' else None,
                     'stop_known': False}
            else:
                if e['cpu'] != o['cpu']:
                    o['cpu'], o['cpu_t'] = e['cpu'], now
                if e['state'] != 'suspended':
                    o['stop_t'], o['stop_known'] = None, False
                elif o['stop_t'] is None:
                    o['stop_t'], o['stop_known'] = now, now - o['last'] <= KNOWN
            o['last'] = now
            keep[k] = o
        self.seen = keep

    def add(self, entries):
        """The entries with what is known of them over time: idle_since, and for a suspended one suspended_seen (since
        when it is seen suspended) and suspended_since (where its start is known)."""
        out = []
        for e in entries:
            o = self.seen.get((e['pid'], e['start']))
            e = dict(e)
            if o:
                e['idle_since'] = o['cpu_t']
                if e['state'] == 'suspended' and o['stop_t'] is not None:
                    e['suspended_seen'] = o['stop_t']
                    if o['stop_known']:
                        e['suspended_since'] = o['stop_t']
            out.append(e)
        return out


def dur(s):
    s = max(0, int(s))
    h, m = divmod(s // 60, 60)
    return f'{h}h{m:02d}m' if h else f'{m}m'


def warnings(e, longest, now):
    """The warnings of a session outside: run longer than the longest session of the queues' history, suspended over 10
    minutes, no CPU time added for an hour. An Ollama runner has none: it is a server, idle between uses."""
    if not e['slot']:
        return []
    out = []
    if longest and now - e['start'] > longest:
        out.append(f'{e["cmd"]} has run {dur(now - e["start"])}, longer than the longest session of the queues\' '
                   f'history ({dur(longest)}).')
    if e['state'] == 'suspended' and e.get('suspended_seen') is not None and now - e['suspended_seen'] > SUSPENDED_WARN:
        out.append(f'{e["cmd"]} has been suspended {"for" if e.get("suspended_since") else "for at least"} '
                   f'{dur(now - e["suspended_seen"])}: it holds its memory; fg in its terminal goes on with it.')
    if e['state'] == 'running' and e.get('idle_since') is not None and now - e['idle_since'] >= IDLE_WARN:
        out.append(f'{e["cmd"]} has added no CPU time for {dur(now - e["idle_since"])}.')
    return out


# ---- the lengths of the outside wb starts, in the watcher's log (#109) ----

WATCH_RE = re.compile(r'^outside: (.*) \(pid (\d+) from (\d+)\): (seen|ended)')


def watch_lines(entries, log, now):
    """The lines the watcher's pass logs of the outside wb starts: "seen" for each it has not seen before, and for each
    it saw and no longer sees, "ended" with its role and how long it ran from the time of its "seen" line. log: the
    watcher's log, parsed (eta.parse_log). A run is its pid and its start: a pid used again is another run."""
    open_ = {}
    for ln in log:
        m = WATCH_RE.match(ln['text'])
        if not m:
            continue
        key = (int(m.group(2)), int(m.group(3)))
        if m.group(4) == 'seen':
            open_[key] = (ln['t'], m.group(1))
        else:
            open_.pop(key, None)
    now_ = {(e['pid'], e['start']): e for e in entries if e['kind'] == 'wb' and e.get('role')}
    out = []
    for (pid, start), (t, cmd) in open_.items():
        if (pid, start) not in now_:
            role = role_of(cmd.split()) or '?'
            out.append(f'outside: {cmd} (pid {pid} from {start}): ended; {role} ran {max(0, int(now - t))}s')
    for (pid, start), e in now_.items():
        if (pid, start) not in open_:
            out.append(f"outside: {e['cmd']} (pid {pid} from {start}): seen")
    return out


def watch_pass():
    """The watcher's pass: the lines of watch_lines, on the process table and the watcher's log as they are now."""
    import eta   # beside this file: the log's reading
    try:
        with open(os.path.join(root_dir(), 'watch', 'watch.log'), encoding='utf-8', errors='replace') as f:
            log = eta.parse_log(f.read())
    except OSError:
        log = []
    return watch_lines(scan(), log, time.time())


# ---- the listing of bosun ----

def memory(b):
    return f'{b / GIB:.1f} GiB' if b >= GIB / 10 else f'{b / 2 ** 20:.0f} MiB'


def line(e, now):
    since = time.strftime('%H:%M', time.localtime(e['start']))
    return (f'  {e["cmd"][:40]:<40} {e["state"]:<10} since {since} {dur(now - e["start"]):>6} {memory(e["rss"]):>9}  '
            f'{e["terminal"]:<20} pid {e["pid"]}').rstrip()


def main(argv):
    if argv == ['list']:
        now = time.time()
        for e in scan():
            print(line(e, now))
        return 0
    if argv in (['pass'], ['pass', '-n']):   # it writes nothing itself: bosun logs each line, or with -n says it
        for x in watch_pass():
            print(x)
        return 0
    print('outside.py list | outside.py pass [-n]', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
