#!/usr/bin/env python3
"""The sessions running on the host outside Bosun's queues (#66): a `wb start <role> <plan>` run by hand, a `claude` run
by hand, an Ollama runner. They hold memory, cores and Claude, and the queues did not start them, so they are found
here, shown and counted. Python's standard library only; it asks no network.

They are found by the process table alone, /proc (BOSUN_PROC for another folder; the tests give a tree of their own): each
process's command line, its state, start time, resident memory, CPU time, terminal and parent, and of each session found
the folder its claude runs in (/proc/<pid>/cwd), where Claude Code keeps its transcript, which the server reads for its
model and tokens (#170, #179). Nothing of wb's records and no transcript is read here. A process is a queue's, and so not outside, where it or one of its parents is a running job
of a queue (tsp -p of the job), or where its terminal is a pane of a window Bosun made for a running session or planner
round (watchbill:<label>, as tmux list-panes -a says; a window left open after its round ended is no running one's, so a
claude in it is outside, #173; nor is a window of that name here a job's placed on a backend over ssh, whose window is
there, #147), or where it runs under a person's long-running job (#143), whose
unit its cgroup names (/proc/<pid>/cgroup). Of the processes found, only the top one of a tree is a session: a
`claude` under a `wb start` is that wb's, and its memory and CPU time count in it.

The same table tells the heavy builds that run on the host, whoever started them (#153): cargo where it compiles, rustc,
a container run or built by podman, docker or buildah, rpm.sh and rpmbuild, each judged by its program and its words,
never by a shell's text. One counts once, by the top of its tree; what runs under a job of the builds queue is counted
by the queue, and what runs under a container's monitor, daemon or runtime (conmon, dockerd, buildkitd, runc and the like)
by the container's client. So a detached container, whose client has ended, is not counted. A rustc that an sccache
server runs is the cargo's that asked for it.

And it tells what a session in a window of Bosun's does, in a few words (#89, #153): a heavy build of its own, its wait
for a build it queued, or its wait for checks or for time, where that is longer than a few minutes. Where none of these
holds, nothing is said. It is worked out on each pass and nothing of it is kept. Claude Code gives its shell the command
of a tool call in the shell's words, or, where the command names pgrep, in its environment: of that shell that one name,
__CLAUDE_CC_COMMAND_TEXT, is read, and no other name of an environment. What is read there is looked at here and given to
no one: a wait whose command came from it has no 'wait'.

A session outside the queue is shown in a slot of the sessions queue, and what it uses is held on the host before the
slots are fitted (resources.py's fits), not a session's need (#150): the resident memory of its tree, and the cores its
tree uses now. A suspended one (state T, as after Ctrl-Z) holds its memory but not its cores. An Ollama runner is shown
with its memory, and takes no slot: it is a model's server, used by a session, not a session of its own.

The cores used now are the CPU time a tree added over a while, a rate, so one read of the table does not tell them.
resources.py's slots, room and why, and backends.py, run once and end: they read the table twice, SAMPLE seconds apart
(sample), and only where a session runs outside, so the watcher's pass and bosun's commands wait that second only then.
A second shows a compile or a test run at work; the slots then hold for the watcher's next pass. A second is noisy
(a session streaming an answer uses a quarter of a core): resources.py rounds each session's cores on its own, so only
one that uses half a core or more of its own takes a core. A build placed on this machine alone, beside no heavy build
outside, is not sampled: the watcher set its slots. Nothing is kept
between runs. The server, which runs on, takes the rate between its own passes instead, at least RATE_GAP seconds
apart (Tracker), and before its second pass of a session the average of the session's life.

An outside `wb start <role> …` is watched for the length of its run (#109): the watcher's pass (outside.py pass) says in
its log when it first sees one, "outside: <command> (pid <pid> from <start>): seen", once its claude is seen, "…: its
claude from <start> in <folder>" (#179: where its transcript is, and from when, for History once it ended), and when it
no longer sees it, "…: ended; <role> ran <seconds>s", from its first sight. The log is all that is kept; eta.py reads the lengths, and the
page gives the row of a role with three runs or more the bar of its median and an ETA. Other outside commands are not
watched.

On the page each is a row of Running, as a session of the queues is (#179): its kind (plan for a wb start planner,
session for another role, a claude or an Ollama runner) and its activity (the plan's name and the role,
"821-status-says-what · planner"; else its command), from activity(). An outside wb start that ended is an entry of
History, from the "ended" line of the watcher's log (ended()).

Run as a program:
  outside.py list        a line each: the command, its state, since when, its time, its memory, its terminal, its pid
  outside.py pass [-n]   the watcher's lines of the outside wb starts first seen or ended since its last pass
  outside.py round <terminal>...   "runs" where a wb start planner or a claude runs on one of them, else "none" (#173)
  outside.py round -               the same of the command lines on standard input, a line each, as ps -o args= gives
                                   them of a window's terminals on a backend over ssh (#147)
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
SAMPLE = 1.0           # seconds between the two reads of the table that tell the cores a session outside uses (#150)
RATE_GAP = 5           # the least seconds between the server's two passes that a session's cores used are taken from
KNOWN = 90             # a suspension's start is known where the process was last seen running at most this long before
WAIT_SHOWN = 300       # seconds a session waits for checks or for time before its row says so (#89)
WAIT_WIDTH = 120       # the most characters kept of the command waited on
SHELLS = ('bash', 'zsh', 'sh')
CALL_TEXT = '__CLAUDE_CC_COMMAND_TEXT'   # the environment's name of a tool call's command, where its shell's words lack it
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
            with open(os.path.join(proc, name, 'stat'), encoding='utf-8', errors='replace') as f:   # a name cut within a letter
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
        argv = out[int(name)]['argv']
        if len(argv) > 2 and os.path.basename(argv[0]) in SHELLS and argv[1] == '-c' and CALL_TEXT in argv[2]:
            text = call_text(os.path.join(proc, name))
            if text:
                argv[2], out[int(name)]['from_env'] = text, True
    return out


def call_text(d):
    """The command Claude Code gave a shell in its environment (d: its folder of the table); None where it has none."""
    try:
        with open(os.path.join(d, 'environ'), 'rb') as f:
            for x in f.read().split(b'\0'):
                if x.startswith(CALL_TEXT.encode() + b'='):
                    return x.split(b'=', 1)[1].decode('utf-8', 'replace')
    except OSError:
        pass
    return None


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


# the options of wb start that take the next word as their value: its own, and "the options of prompt" it lists (wb start
# and wb prompt usage); --name=value is one word, and any other option is a flag
WB_VALUED = {'--runner', '--format', '--plan', '--change', '--requirements', '--round', '--checkout', '--branch',
             '--issue_address', '--change_address', '--classed', '--classed_touched', '--description', '--brought',
             '--questions', '--change_comment', '--needs_person'}


def start_words(argv):
    """The words of a wb start that are no option, after start: its role, then its plan, as (index in argv, word)
    each. The one parser of both, for the process table and for the command the watcher's log keeps (#179)."""
    out, i = [], 2
    while i < len(argv):
        a = argv[i]
        if a.startswith('-'):
            i += 2 if a in WB_VALUED else 1
            continue
        out.append((i, a))
        i += 1
    return out


def role_of(argv):
    """The role of a wb start: its first word after start that is no option (wb start --unattended reviewer x)."""
    w = start_words(argv)
    return w[0][1] if w else None


def plan_of(argv):
    """The plan of a wb start: its second word after start that is no option (wb start planner 821-x); None where it has
    none."""
    w = start_words(argv)
    return w[1][1] if len(w) > 1 else None


def activity(e):
    """What the page calls a session outside (#179), as (kind, activity): a wb start planner is a plan, any other a
    session; a wb start's activity is its plan and its role, "821-status-says-what · planner", else its command."""
    if e['kind'] != 'wb':
        return 'session', e['cmd']
    role, plan = e.get('role'), e.get('plan')
    return ('plan' if role == 'planner' else 'session'), (f'{plan} · {role}' if plan and role else role or e['cmd'])


def folder(proc, pid):
    """The folder a process runs in, from its link in the table; None where it cannot be read (another user's)."""
    try:
        return os.readlink(os.path.join(proc, str(pid), 'cwd'))
    except OSError:
        return None


# what str.splitlines, and so the reading of the watcher's log, takes for the end of a line: no logged word holds one
BREAKS = re.compile('[\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029]')
VALUE_WIDTH = 40   # the most characters kept of each option of a wb start, with its value, in the command logged


def command_of(argv, kind, width=120):
    """The command as it is shown: the program's name and its words, wb start's role and plan alone."""
    if kind == 'wb':   # up to its plan, options before it and all: what role_of and plan_of read again from the log
        w = start_words(argv)
        keep = {i for i, _ in w[:2]}   # its role and plan, never cut
        end = w[min(1, len(w) - 1)][0] + 1 if w else 2
        words = [BREAKS.sub(' ', 'wb' if i == 0 else a) for i, a in enumerate(argv[:end])]
        words = [x if i in keep or len(x) <= VALUE_WIDTH else x[:VALUE_WIDTH - 1] + '…' for i, x in enumerate(words)]
        return ' '.join(shlex.quote(x) for x in words)   # each word one again, as words_of reads it
    if kind == 'claude':
        words = ['claude'] + argv[2 if os.path.basename(argv[0]) in ('node', 'bun') else 1:]
    else:
        words = ['ollama'] + argv[1:]
    s = ' '.join(words)
    return s if len(s) <= width else s[:width - 1] + '…'


def words_of(cmd):
    """The words of a wb start's command as the watcher logged it (command_of): quoted each; a line logged before they
    were, which may hold a lone quote, is split at its spaces."""
    try:
        return shlex.split(cmd)
    except ValueError:
        return cmd.split()


def ancestors(procs, pid):
    """The parents of a process, nearest first (a loop in the table ends the chain)."""
    seen, out = {pid}, []
    p = procs.get(pid, {}).get('ppid')
    while p and p in procs and p not in seen:
        out.append(p)
        seen.add(p)
        p = procs[p]['ppid']
    return out


def find(procs, queue_pids=(), queue_ttys=(), panes=None, proc=None):
    """The sessions outside the queues, the oldest first: each a dict of pid, kind, cmd, start, rss (of its tree), cpu
    (of its tree), state (running or suspended), terminal, slot (whether it takes a session slot), claude (the start of
    the first claude of its tree, from which its transcript begins; None before there is one), folder (where that claude
    runs, else where it runs itself; None where proc, the table's folder, is not given or does not say), and of a wb
    start its role and plan."""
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
    found = []
    for p in procs.values():
        k = kind_of(p['argv'])
        if not k:
            continue
        up = ancestors(procs, p['pid'])
        if p['pid'] in queue_pids or queue_pids.intersection(up) or (p['tty'] and p['tty'] in queue_ttys):
            continue
        if any(kind_of(procs[a]['argv']) for a in up):
            continue   # a claude under a wb start is that wb's
        t = tree(p['pid'])
        if p['tty'] in panes:
            term = panes[p['tty']]
        elif p['tty'] and any(os.path.basename((procs[a]['argv'] or [''])[0]).startswith('sshd') for a in up):
            term = 'an ssh terminal'
        else:
            term = p['tty'] or 'no terminal'
        claude = min((x for x in t if kind_of(procs[x]['argv']) == 'claude'), key=lambda x: (procs[x]['start'], x),
                     default=None)
        found.append({'pid': p['pid'], 'kind': k, 'cmd': command_of(p['argv'], k), 'start': round(p['start']),
                      'rss': sum(procs[x]['rss'] for x in t), 'cpu': round(sum(procs[x]['cpu'] for x in t), 2),
                      'state': 'suspended' if p['state'] == 'T' else 'running', 'terminal': term, 'slot': k != 'ollama',
                      'claude': round(procs[claude]['start']) if claude else None,
                      'folder': folder(proc, claude or p['pid']) if proc else None,
                      **({'role': role_of(p['argv']), 'plan': plan_of(p['argv'])} if k == 'wb' else {})})
    return sorted(found, key=lambda e: (e['start'], e['pid']))


# ---- the heavy builds on the host, whoever started them (#153) ----

TESTS = {'test', 't', 'nextest', 'bench', 'llvm-cov', 'tarpaulin'}
COMPILES = {'build', 'b', 'check', 'c', 'clippy', 'run', 'r', 'doc', 'd', 'install', 'rustc', 'rustdoc', 'fix', 'package',
            'publish', 'miri'}
CONTAINER = {'run': 'running a container', 'build': 'building a container', 'bud': 'building a container'}
# the options before a subcommand that take the next word as their value
VALUED = {'--color', '--config', '-Z', '-C',   # cargo's, then podman's, docker's and buildah's
          '--context', '--connection', '-c', '--host', '-H', '--url', '--log-level', '-l', '--identity', '--root', '--runroot',
          '--storage-driver', '--storage-opt', '--tmpdir', '--runtime', '--runtime-flag', '--cgroup-manager', '--module'}
ASKED = ('-vV', '-V', '--version', '-h', '--help', '--print', '--explain', '--eval', '-E', '--showrc')   # it does no work


# what runs a container beside its client: a daemon of it, its monitor, its runtime
RUNS_CONTAINERS = re.compile(r'conmon|containerd|dockerd$|buildkitd$|(?:buildkit-)?runc$|crun$')


def program(argv):
    """What runs, as (name, its words): a script a shell runs by name is the program; a shell given a text (-c) is itself,
    its text unread."""
    if not argv:
        return '', []
    base = os.path.basename(argv[0])
    i = 1
    while base in SHELLS and i < len(argv):
        w = argv[i]
        if w[:1] not in '-+':
            return os.path.basename(w), argv[i + 1:]
        if w[:1] == '-' and w[:2] != '--' and 'c' in w:
            break
        i += 2 if w in ('-o', '+o', '-O', '+O') else 1
    return base, argv[1:]


def subcommands(words):
    """A command's words without its options before them and a +toolchain: its subcommand first."""
    i = 0
    while i < len(words) and words[i][:1] in '-+':
        i += 2 if words[i] in VALUED else 1
    return words[i:]


def build_of(argv):
    """A heavy build, as (its command in short, what it does in a few words); None for any other command line. In short,
    as the words of a podman run may hold a secret."""
    name, words = program(argv)
    if name == 'cargo' or name.startswith('cargo-'):   # cargo becomes cargo-<sub> for a subcommand not its own
        sub = name[6:] or next(iter(subcommands(words)), '')
        return (f'cargo {sub}', 'running tests' if sub in TESTS else 'building') if sub in TESTS | COMPILES else None
    if name in ('podman', 'docker', 'buildah'):
        sub = subcommands(words)
        if sub[:1] and sub[0] in ('container', 'image', 'buildx', 'builder'):
            sub = subcommands(sub[1:])
        return (f'{name} {sub[0]}', CONTAINER[sub[0]]) if sub and sub[0] in CONTAINER else None
    if name == 'rpm.sh':
        return name, 'packaging'
    if name in ('rustc', 'rpmbuild') and not any(w.split('=')[0] in ASKED for w in words):
        return name, 'building' if name == 'rustc' else 'packaging'
    return None


def builds(procs, queue_pids=()):
    """The heavy builds on the host that no job of the builds queue runs (queue_pids: those jobs' pids), the oldest
    first, one a tree: each its pid, its command in short, what it does and its start."""
    queue_pids = {p for p in queue_pids if p and p > 1}   # never init: everything descends from it
    base = {pid: program(p['argv'])[0] for pid, p in procs.items()}
    out = {}
    for pid, p in procs.items():
        if not build_of(p['argv']):
            continue
        up = ancestors(procs, pid)
        if queue_pids.intersection([pid, *up]) or any(RUNS_CONTAINERS.match(base[a]) for a in up):
            continue
        if base[pid] == 'rustc' and any(base[a] == 'sccache' for a in up):
            continue   # its server runs the rustcs of every cargo, and each cargo counts
        # a cargo that is none by its words (an alias, as cargo xtask) is one by the rustc under it
        tops = [a for a in up if build_of(procs[a]['argv'])] or [a for a in up if base[a] == 'cargo'] or [pid]
        cmd, does = build_of(procs[tops[-1]]['argv']) or ('cargo', 'building')
        out[tops[-1]] = {'pid': tops[-1], 'cmd': cmd, 'doing': does, 'start': round(procs[tops[-1]]['start'])}
    return sorted(out.values(), key=lambda b: (b['start'], b['pid']))


# ---- what a session in a window of Bosun does (#89, #153) ----

# A command that only waits: after any cd, one until or while loop whose body only sleeps or watches checks, to its end.
_WATCH = r'gh\s+(?:run\s+watch\b|pr\s+(?:-\S+\s+\S+\s+)?checks\b(?=[^;&|\n]*\s--watch\b))(?:[^;&|\n]|>&\d)*'
_WAITS = rf'(?:sleep\s+[\w.]+|{_WATCH})'
ONLY_WAITS = re.compile(rf"""\s*(?:cd\s+(?:"[^"]*"|'[^']*'|[^\s;&|]+)\s*(?:&&|;|\n)\s*)*(?:until|while)\s
                             (?:(?!\b(?:do|done)\b).)*[;\n]\s*do\s+
                             {_WAITS}\s*(?:(?:;|&&|\n)\s*{_WAITS}\s*)*[;\n]\s*done\s*;?\s*""", re.S | re.X)
READERS = {'cat', 'grep', 'head', 'sed', 'tail', 'tee'}   # at a pipe's end: they read, and wait as what they read does


def call_command(argv):
    """The command of a shell Claude Code runs for a tool call, as it is: the words it evals after its preamble. None for a
    process that is no such shell (a server claude started, say)."""
    if len(argv) < 3 or os.path.basename(argv[0]) not in SHELLS or argv[1] != '-c':
        return None
    try:
        words = shlex.split(argv[2])
    except ValueError:
        return None
    at = [i for i, w in enumerate(words[:-1]) if w == 'eval']
    return words[at[-1] + 1] if at else None


def waited_on(argv, width=None):
    """The command of a tool call's shell in one line, cut to a width; None for a process that is no such shell."""
    width = width or WAIT_WIDTH
    s = call_command(argv)
    if s is None:
        return None
    s = ' '.join(s.split())
    return s if len(s) <= width else s[:width - 1] + '…'


def waited_build(argv):
    """The label of the build a live `bosun buildwait` waits for; None for any other command line."""
    name, words = program(argv)
    if name != 'bosun' or words[:1] != ['buildwait']:
        return None
    i = 1
    while words[i:i + 1] and words[i] in ('--on', '--needs'):
        i += 2
    return words[i] if i < len(words) else None


def watches_checks(argv):
    """gh pr checks --watch, or gh run watch."""
    if not argv or os.path.basename(argv[0]) != 'gh':
        return False
    words, skip = [], False
    for w in argv[1:]:
        if not skip and not w.startswith('-'):
            words.append(w)
        skip = w in ('-R', '--repo')
    return words[:2] == ['run', 'watch'] or (words[:2] == ['pr', 'checks'] and '--watch' in argv)


def sleeps(argv):
    """sleep, or tail --pid: it waits for time, or for a process."""
    base = os.path.basename(argv[0]) if argv else ''
    return base == 'sleep' or (base == 'tail' and any(w.split('=')[0] == '--pid' for w in argv))


def call_wait(call, under):
    """The wait that holds in a tool call, as (its words, since when); None where none does. call: its shell; under: the
    live processes under it. Beside a sleep nothing else may run but shells and what reads at a pipe's end: where work
    goes on too, it cannot be told which the session waits for."""
    live = [p for p in under if p['argv']]   # a process that ended and is not yet reaped has no words
    checks = [p for p in live if watches_checks(p['argv'])]
    asleep = [p for p in live if sleeps(p['argv'])]
    parents = {p['ppid'] for p in live}
    work = [p for p in live if p['pid'] not in parents and not sleeps(p['argv']) and
            os.path.basename(p['argv'][0]) not in READERS.union(SHELLS)]
    if not checks and (not asleep or work):
        return None
    # a loop starts its sleep or its gh again and again: where the command is that and no more, the wait began with its shell
    start = call['start'] if ONLY_WAITS.fullmatch(call_command(call['argv'])) else min(p['start'] for p in checks or asleep)
    return 'waiting for checks' if checks else 'waiting', round(start)


def build_wait(label, client, window, jobs):
    """What a live `bosun buildwait <label>` waits for, by the job's state in the builds queue, as (its words, since
    when); None where it neither waits nor runs there. A build queued from a session is labelled <session>/<label>."""
    for name in (f'{window.partition(":")[2]}/{label}', label):
        mine = {j['state']: j for j in jobs if j['label'] == name}
        if 'running' in mine:
            return 'waiting for its build', round(mine['running'].get('start') or client['start'])
        if 'queued' in mine:
            return 'waiting for a build slot', round(mine['queued'].get('enqueued') or client['start'])
    return None


def doing(procs, panes, heavy, jobs, now):
    """What the sessions in tmux's windows do, by window (session:window), where it can be told: {'doing': {text, since}},
    and while a wait has held WAIT_SHOWN or longer 'wait', {cmd, since}, with the command of its tool call (#89). In this
    order, as what runs beats a wait: the newest heavy build under the window (heavy: builds()'s), a build of the queue
    it waits for (jobs: the queue's), the wait of its claude's newest tool call. Nothing is kept: each pass looks again."""
    window, chain = {}, {}
    for pid in procs:
        chain[pid] = [pid, *ancestors(procs, pid)]
        w = next((panes[procs[a]['tty']] for a in chain[pid] if procs[a]['tty'] in panes), None)
        if w:
            window[pid] = w
    under = {}   # the processes under a tool call's shell, by its pid
    calls = {}   # window: the shells of its claude's tool calls
    for pid, w in window.items():
        up = chain[pid]
        for i, a in enumerate(up[1:]):
            # a tool call is a child of the window's claude, not of a claude under it
            if kind_of(procs[a]['argv']) == 'claude' and not any(kind_of(procs[b]['argv']) == 'claude' for b in up[i + 2:]):
                if waited_on(procs[up[i]]['argv']):
                    calls.setdefault(w, set()).add(up[i])
                    if i:
                        under.setdefault(up[i], []).append(procs[pid])
    said = {}
    for b in heavy:   # the oldest first: the newest is said
        if b['pid'] in window:
            said[window[b['pid']]] = (b['doing'], b['start'], None)
    waited = {}
    for pid, w in window.items():
        label = waited_build(procs[pid]['argv'])
        got = label and build_wait(label, procs[pid], w, jobs)
        if got:
            call = next((a for a in chain[pid] if a in calls.get(w, ())), None)
            waited.setdefault(w, []).append((got[0] == 'waiting for its build', got[1], got[0], call or 0))
    for w, found in waited.items():
        _, since, text, call = max(found)
        said.setdefault(w, (text, since, call or None))
    for w, shells in calls.items():
        newest = max(shells, key=lambda x: (procs[x]['start'], x))
        got = call_wait(procs[newest], under.get(newest, []))
        if got and now - got[1] >= WAIT_SHOWN:
            said.setdefault(w, (*got, newest))
    out = {}
    for w, (text, since, call) in said.items():
        out[w] = {'doing': {'text': text, 'since': since}}
        if call and now - since >= WAIT_SHOWN and not procs[call].get('from_env'):   # what is read there is not given out
            out[w]['wait'] = {'cmd': waited_on(procs[call]['argv']), 'since': since}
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


def running_jobs(tsp, q):
    """A queue's running jobs, as (pid, label, id): the pid as tsp -p gives it, kept while the job runs, None where it
    does not."""
    out, live = [], set()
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
                pass
        out.append((_pids.get(key), m.group(3), int(m.group(1))))
    for k in [k for k in list(_pids) if k[0] == q and k not in live]:
        _pids.pop(k, None)
    return out


def placed_away():
    """The jobs placed on a backend over ssh (#126, #147), s<id> and p<id>: their windows are there, not here. None where
    there is no file of backends, or it cannot be read."""
    try:
        import backends
        entries, there = backends.load()
        if not there:
            return set()
        raw = dict(entries)
        return {j for j, n in backends.placed(root_dir()).items() if n in raw and not backends.is_local(raw[n])}
    except Exception:   # noqa: BLE001  a fault there leaves every window here a job's, as before
        return set()


def queue_side(tsp, panes):
    """The pids of the queues' running jobs and the terminals of the windows Bosun made here for its running sessions and
    planner rounds."""
    pids, labels, away = set(), set(), None
    for q in QUEUES:
        for pid, label, ident in running_jobs(tsp, q):
            if pid is None:
                continue
            pids.add(pid)
            if q != 'builds' and label:
                away = placed_away() if away is None else away
                if f'{q[0]}{ident}' not in away:
                    labels.add(f'watchbill:{label}')
    return pids, {tty for tty, w in panes.items() if w in labels}


def round_in_args(lines):
    """Whether a planner round runs, of the command lines of a window's terminals on a backend over ssh (#147), as
    round_in judges a process here: a wb start planner or a claude."""
    for line in lines:
        argv = line.split()
        k = kind_of(argv)
        if k == 'claude' or (k == 'wb' and role_of(argv) == 'planner'):
            return True
    return False


def round_in(procs, ttys):
    """Whether a planner round runs in a window, by its panes' terminals (#173): a wb start planner or a claude, on one of
    them or under a process on one. A suspended one is there too."""
    for pid, p in procs.items():
        k = kind_of(p['argv'])
        if (k == 'claude' or (k == 'wb' and role_of(p['argv']) == 'planner')) and \
                any(procs[a]['tty'] in ttys for a in [pid, *ancestors(procs, pid)]):
            return True
    return False


def builds_now(proc=None, tsp=None, procs=None):
    """The heavy builds on this host now that the builds queue did not start (#153). procs: the table, where it is read."""
    procs = read(proc) if procs is None else procs
    return builds(procs, {pid for pid, _, _ in running_jobs(tsp or tsp_default, 'builds')})


# A person's long-running job (#143) runs as a systemd user service of Bosun's, bosun-long-<user>:<label>: a process in
# its cgroup is that job's, and not outside the queues (longjobs.py keeps their rules).
LONG_UNIT_RE = re.compile(r'^bosun-long-([A-Za-z0-9._-]+):([A-Za-z0-9._-]+)\.service$')


def long_unit(cgroup):
    """(user, label) of the long-running job whose unit a process's cgroup (/proc/<pid>/cgroup) is in; else None."""
    for ln in (cgroup or '').splitlines():
        for part in ln.split(':', 2)[-1].split('/'):   # hierarchy:controllers:path; a unit's name holds a colon
            m = LONG_UNIT_RE.match(part)
            if m:
                return m.group(1), m.group(2)
    return None


def long_pids(procs, proc=None):
    """The pids of the commands found (wb start, claude, ollama) that run under a long-running job's unit."""
    proc = proc or proc_dir()
    out = set()
    for pid, p in procs.items():
        if not kind_of(p['argv']):
            continue
        try:
            with open(os.path.join(proc, str(pid), 'cgroup'), encoding='utf-8', errors='replace') as f:
                if long_unit(f.read()):
                    out.add(pid)
        except OSError:
            continue
    return out


def scan(proc=None, tsp=None, panes=None):
    """The sessions outside the queues on this host now: not a queue's, and not a long-running job's."""
    pn = parse_panes((panes or panes_default)())
    pids, ttys = queue_side(tsp or tsp_default, pn)
    procs = read(proc)
    return find(procs, pids | long_pids(procs, proc), ttys, pn, proc or proc_dir())


def using(before, after, seconds):
    """The cores each session outside uses, by (pid, start): the CPU time its tree added between two finds, seconds
    apart, to a hundredth. One not found the first time is not known; a tree whose time went back uses none."""
    was = {(e['pid'], e['start']): e['cpu'] for e in before}
    return {(e['pid'], e['start']): round(max(0.0, e['cpu'] - was[(e['pid'], e['start'])]) / seconds, 2)
            for e in after if (e['pid'], e['start']) in was}


def sample(proc=None, tsp=None, panes=None, seconds=None):
    """The sessions outside the queues now, and the cores each uses (using): the process table is read twice, seconds
    apart (SAMPLE), the queues and tmux asked once. Where no session runs outside, it is read once, and nothing waited."""
    pn = parse_panes((panes or panes_default)())
    pids, ttys = queue_side(tsp or tsp_default, pn)

    def found():
        procs = read(proc)
        return find(procs, pids | long_pids(procs, proc), ttys, pn)
    first = found()
    if not any(e['slot'] and e['state'] == 'running' for e in first):
        return first, {}
    t = time.monotonic()
    time.sleep(SAMPLE if seconds is None else seconds)
    second = found()
    return second, using(first, second, max(time.monotonic() - t, 0.001))


def held(entries, used=None):
    """What the sessions outside hold on the host, as (memory GiB, cores) each: the resident memory of its tree, and the
    cores it uses (used, by (pid, start), as using gives them; none where not known); a suspended one its memory alone.
    An Ollama runner holds no slot and is left out."""
    used = used or {}
    return [(e['rss'] / GIB, used.get((e['pid'], e['start']), 0.0) if e['state'] == 'running' else 0)
            for e in entries if e['slot']]


# ---- what is known only over time: since when suspended, since when idle ----

class Tracker:
    """What the server sees of each session outside over its passes: since when its CPU time has not grown, since
    when it is suspended, and the cores it uses (using). Kept in memory only; a session that is gone is forgotten. A
    suspension's start is known only where the session was seen running shortly before (KNOWN); else it is only known
    to be suspended since it was seen."""
    def __init__(self):
        self.seen = {}
        self.last = []   # the sessions of the last pass, whose load the server samples (#179)

    def observe(self, entries, now):
        self.last = list(entries)
        keep = {}
        for e in entries:
            k = (e['pid'], e['start'])
            o = self.seen.get(k)
            if o is None:
                o = {'cpu': e['cpu'], 'cpu_t': now, 'stop_t': now if e['state'] == 'suspended' else None,
                     'stop_known': False, 'at': (e['cpu'], now), 'rate': None}
            else:
                cpu0, t0 = o['at']
                if now - t0 >= RATE_GAP:
                    o['rate'], o['at'] = round(max(0.0, e['cpu'] - cpu0) / (now - t0), 2), (e['cpu'], now)
                if e['cpu'] != o['cpu']:
                    o['cpu'], o['cpu_t'] = e['cpu'], now
                if e['state'] != 'suspended':
                    o['stop_t'], o['stop_known'] = None, False
                elif o['stop_t'] is None:
                    o['stop_t'], o['stop_known'] = now, now - o['last'] <= KNOWN
            o['last'] = now
            keep[k] = o
        self.seen = keep

    def using(self, entries, now):
        """The cores each session uses, by (pid, start), as held takes them: its CPU time between the passes it was seen
        at, at least RATE_GAP apart; before that, its CPU time over its life."""
        out = {}
        for e in entries:
            o = self.seen.get((e['pid'], e['start']))
            rate = o['rate'] if o else None
            out[(e['pid'], e['start'])] = rate if rate is not None else round(e['cpu'] / max(1, now - e['start']), 2)
        return out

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
# the start and folder of its claude, once it is seen (#179): where its transcript is, and from when, after it ended
CLAUDE_RE = re.compile(r'^outside: .* \(pid (\d+) from (\d+)\): its claude from (\d+) in (.+)$')


def watch_lines(entries, log, now):
    """The lines the watcher's pass logs of the outside wb starts: "seen" for each it has not seen before, and for each
    it saw and no longer sees, "ended" with its role and how long it ran from the time of its "seen" line; and once, where
    its claude is seen with its folder, "its claude from <start> in <folder>". log: the
    watcher's log, parsed (eta.parse_log). A run is its pid and its start: a pid used again is another run."""
    open_, told = {}, set()
    for ln in log:
        c = CLAUDE_RE.match(ln['text'])
        if c:
            told.add((int(c.group(1)), int(c.group(2))))
            continue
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
            role = role_of(words_of(cmd)) or '?'
            out.append(f'outside: {cmd} (pid {pid} from {start}): ended; {role} ran {max(0, int(now - t))}s')
    for (pid, start), e in now_.items():
        if (pid, start) not in open_:
            out.append(f"outside: {e['cmd']} (pid {pid} from {start}): seen")
        # a folder with a line break would break the line in two, the second read as a line of its own: it is not logged
        # (the command has none: command_of)
        if e.get('claude') and e.get('folder') and not BREAKS.search(e['folder']) and (pid, start) not in told:
            out.append(f"outside: {e['cmd']} (pid {pid} from {start}): its claude from {e['claude']} in {e['folder']}")
    return out


def ended(log):
    """The outside wb starts that ended, as the watcher's log says them (#179): each its pid, its start, when the line
    said it ended (the watcher's pass after it), and its command, the oldest first; and the start and folder of its
    claude where a line said them (not of a run logged before they were)."""
    out, claude = [], {}
    for ln in log:
        c = CLAUDE_RE.match(ln['text'])
        if c:
            claude[(int(c.group(1)), int(c.group(2)))] = {'claude': int(c.group(3)), 'folder': c.group(4)}
            continue
        m = WATCH_RE.match(ln['text'])
        if m and m.group(4) == 'ended':
            key = (int(m.group(2)), int(m.group(3)))
            out.append({'pid': key[0], 'start': key[1], 'end': int(ln['t']), 'cmd': m.group(1), **claude.pop(key, {})})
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
    if argv == ['round', '-']:
        print('runs' if round_in_args(sys.stdin.read().splitlines()) else 'none')
        return 0
    if argv[:1] == ['round'] and len(argv) > 1:
        procs = read()
        if procs:   # a table that could not be read says nothing
            print('runs' if round_in(procs, set(argv[1:])) else 'none')
        return 0
    print('outside.py list | outside.py pass [-n] | outside.py round <terminal>...|-', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
