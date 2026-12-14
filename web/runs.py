#!/usr/bin/env python3
"""The jobs of bosun run (#128): a command a person runs in their own terminal, which waits in the sessions queue for a
session slot. The one place their rules are kept: bosun runs it, and the dashboard (server.py) imports it. Python's
standard library only; it asks no network.

A run job is a job of the sessions queue labelled run:<user>:<label>, whose command is `bosun run-hold --on <backend>
[--needs <words>] --pid <pid> --key <key>`: a placeholder that holds the slot while the caller's command runs. A
session's label is a plain name, which holds no colon, so no session is read as a run. Its files are under
$BOSUN_ROOT/run, each written once:
  <key>.json      its record: id, user, pid and pgid of the caller, label, backend, cwd, command, queued (epoch)
  <key>.granted   the slot is held: "s<id> <name> <host|-> <checkout> <build_memory_gb>", as backends.py place says
  <key>.done      the caller's command has ended: its exit status
<key> is <epoch>-<pid> of the caller: a queue started anew gives its ids again, a key is never given twice.

Its place is its position among the waiting jobs of the sessions queue that can go to its backend, every user's
counted, 1 the next: a job waits before it where it is pinned to the same backend, or is a session pinned to none. A
run job that task-spooler has started but whose backend has not taken it yet waits first. Its time is the ETA of a
queued session (eta.py), in whole minutes from now.

Run as a program, it reads bosun's facts on standard input (eta.py's lines, and "Q <id> <state> <seconds> <command>"
for each running or queued job of the sessions queue, its command as task-spooler lists it, label first):
  runs.py status <id> <sizes>         the state of a run job for its caller: "queued", the line and the title, tab
                                      apart; "held" where its slot is granted; "gone" where the queue no longer has it;
                                      "unknown" where the queue did not answer
  runs.py mine <user> <sizes> [json]  the user's run jobs, queued and running, with their place; and their
                                      long-running jobs (longjobs.py), under a heading, or "long" of the JSON
  runs.py record <file> <id> <user> <pid> <label> <backend> -- <command...>
                                      write a run's record, once
  runs.py get <file> <field>...       the fields of a record, one a line
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eta  # noqa: E402

RUN_RE = re.compile(r'^run:([^:]+):(.+)$')
HOLD_RE = re.compile(r'\brun-hold --on (\S+)\b.* --pid (\d+) --key (\S+)\s*$')
ON_RE = re.compile(r'\brun-session --on (\S+)')
LABEL_RE = re.compile(r'^\[([^\]]*)\]')


def root():
    return os.environ.get('BOSUN_ROOT') or '/var/tmp/bosun'


def ordinal(n):
    if 10 <= n % 100 <= 20:
        return f'{n}th'
    return f'{n}' + {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')


def wait_line(backend, place, minutes):
    return f'⏳ queued on {backend}: {ordinal(place)} in line' + (f', about {minutes} min' if minutes is not None else '')


def title(label, place):
    return f'{label} · queued #{place}'


def of_label(label):
    """(user, label) of a run job's label; None for any other job's."""
    m = RUN_RE.match(label or '')
    return (m.group(1), m.group(2)) if m else None


def hold_of(cmd):
    """(backend, pid, key) of a run job's command; None for another."""
    m = HOLD_RE.search(cmd or '')
    return (m.group(1), int(m.group(2)), m.group(3)) if m else None


def target(label, cmd):
    """The backend a job is pinned to; None where it may go to any."""
    if of_label(label):
        h = hold_of(cmd)
        return h[0] if h else None
    m = ON_RE.search(cmd or '')
    return m.group(1) if m else None


def granted(key):
    """What the placeholder wrote when its backend took it: s<id>, the backend's name, host, checkout and cap."""
    try:
        with open(os.path.join(root(), 'run', f'{key}.granted'), encoding='utf-8') as f:
            return f.read().split()
    except OSError:
        return None


def record(key, rt=None):
    """A run's record, or None."""
    try:
        with open(os.path.join(rt or root(), 'run', f'{key}.json'), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def parse_q(line):
    """A "Q <id> <state> <seconds> <command>" line: {id, state, ran, label, cmd}."""
    f = line.split(None, 4)
    if len(f) < 4 or not f[1].isdigit() or f[2] not in ('queued', 'running'):
        return None
    rest = f[4] if len(f) > 4 else ''
    m = LABEL_RE.match(rest)
    return {'id': int(f[1]), 'state': f[2], 'ran': int(f[3]) if f[3].isdigit() else 0,
            'label': m.group(1) if m else '', 'cmd': rest[m.end():] if m else rest}


def jobs_of(lines):
    return [j for j in (parse_q(ln) for ln in lines if ln.startswith('Q ')) if j]


def waits_for_backend(j):
    """A run job task-spooler has started whose backend has not taken it yet."""
    h = hold_of(j['cmd'])
    return j['state'] == 'running' and of_label(j['label']) is not None and h is not None and granted(h[2]) is None


def places(jobs):
    """{id: place} of every waiting job: a run job started but not yet granted, then the queued ones, in order."""
    waiting = [j for j in jobs if waits_for_backend(j)] + [j for j in jobs if j['state'] == 'queued']
    out = {}
    for i, j in enumerate(waiting):
        t = target(j['label'], j['cmd'])
        out[j['id']] = 1 + sum(1 for x in waiting[:i] if t is None or target(x['label'], x['cmd']) in (None, t))
    return out


def minutes(lines, jobs, sizes):
    """{id: whole minutes until it starts, one at least} of each queued job, from eta.py's forecast; a run job's label
    is made its own, as two runs may share one."""
    now, nslots, issues, log, _, blk = eta.facts(lines)
    key = {j['id']: (f"{j['label']}#{j['id']}" if of_label(j['label']) else j['label']) for j in jobs}
    sessions = [{'state': j['state'], 'label': key[j['id']], 'start': now - j['ran']} for j in jobs]
    e, _, _ = eta.forecast(now, sessions, nslots, eta.history(log), issues, blk, sizes)
    out = {}
    for j in jobs:
        x = e.get(key[j['id']])
        if j['state'] == 'queued' and x and x.get('start') is not None:
            out[j['id']] = max(round((x['start'] - now) / 60), 1)
    return out


def mine(lines, user, sizes):
    """The user's run jobs, queued and running, in the queue's order."""
    jobs = jobs_of(lines)
    pl = places(jobs)
    mins = minutes(lines, jobs, sizes)
    out = []
    for j in jobs:
        who, h = of_label(j['label']), hold_of(j['cmd'])
        if not who or who[0] != user or not h:
            continue
        g = granted(h[2]) if j['state'] == 'running' else None
        out.append({'id': j['id'], 'label': who[1], 'queue': 'sessions', 'state': 'running' if g else 'queued',
                    'place': None if g else pl.get(j['id']), 'backend': g[1] if g and len(g) > 1 else h[0],
                    'user': who[0], 'eta_min': None if g else mins.get(j['id'])})
    return out


def status(lines, ident, sizes):
    if 'S ok' not in lines:
        return 'unknown'   # the queue did not answer: asked again at the next look
    jobs = jobs_of(lines)
    j = next((x for x in jobs if x['id'] == ident), None)
    h = hold_of(j['cmd']) if j else None
    if not j or not h:
        return 'gone'
    if j['state'] == 'running' and granted(h[2]) is not None:
        return 'held'
    place = places(jobs).get(ident, 1)
    m = minutes(lines, jobs, sizes).get(ident) if j['state'] == 'queued' else None
    label = (of_label(j['label']) or ('', j['label']))[1]
    return '\t'.join(('queued', wait_line(h[0], place, m), title(label, place)))


def text(jobs):
    out = [f'{"QUEUE":<8} {"ID":<4} {"STATE":<10} {"LABEL":<24} {"PLACE":<5} {"BACKEND":<12} ETA']
    for j in jobs:
        place = f'#{j["place"]}' if j['place'] else ''
        when = f'about {j["eta_min"]} min' if j['eta_min'] is not None else ''
        out.append(f'{j["queue"]:<8} {j["id"]:<4} {j["state"]:<10} {j["label"]:<24} {place:<5} {j["backend"]:<12} '
                   f'{when}'.rstrip())
    return out


def main(argv):
    word = argv[0] if argv else ''
    if word == 'record' and len(argv) >= 9 and argv[7] == '--':
        path, ident, user, pid, label, backend = argv[1:7]
        try:
            pgid = os.getpgid(int(pid))
        except (OSError, ValueError):
            pgid = None
        rec = {'id': int(ident), 'user': user, 'pid': int(pid), 'pgid': pgid, 'label': label, 'backend': backend,
               'cwd': os.getcwd(), 'command': argv[8:], 'queued': int(time.time())}
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'x', encoding='utf-8') as f:
            json.dump(rec, f)
        return 0
    if word == 'get' and len(argv) >= 3:
        try:
            with open(argv[1], encoding='utf-8') as f:
                rec = json.load(f)
        except (OSError, ValueError):
            return 1
        for k in argv[2:]:
            v = rec.get(k)
            print('' if v is None else v)
        return 0
    sizes = (argv[2] if len(argv) > 2 else 'feature enhancement defect').split()
    if word == 'status' and len(argv) >= 2 and argv[1].isdigit():
        print(status(sys.stdin.read().splitlines(), int(argv[1]), sizes))
        return 0
    if word == 'mine' and len(argv) >= 2:
        jobs = mine(sys.stdin.read().splitlines(), argv[1], sizes)
        import longjobs   # beside this file: the user's long-running jobs (#143), which no queue holds
        long = [j for j in longjobs.now_jobs() if j['user'] == argv[1]]
        if argv[3:4] == ['json']:
            print(json.dumps({'format': 1, 'jobs': jobs, 'long': longjobs.mine_json(long, argv[1])},
                             separators=(',', ':'), ensure_ascii=False))
        else:
            print('\n'.join(text(jobs) + (['', 'long-running jobs:'] + [longjobs.line(j) for j in long] if long else [])))
        return 0
    print('runs.py status|mine|record|get: see the top of web/runs.py', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
