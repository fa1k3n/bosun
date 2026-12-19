#!/usr/bin/env python3
"""The backends (#126): the machines Bosun sends sessions and builds to, this one or one reached over ssh. The one
reader of their file: bosun runs it, and the dashboard (server.py) imports it. Python's standard library only; it reaches
a backend only for its check, and nothing else of the network.

The file is ~/.config/bosun/backends (BOSUN_CONFIG for the folder), key=value lines, keyed by the backend's name
([a-z0-9-]+); the order of the file is the order of the backends, the order a job is offered to them:
  <name>.host=user@host        reached over ssh; absent or local, this machine
  <name>.sessions=<n>          its slots for sessions, 0 to 16 (over ssh 1; this machine, what fits)
  <name>.builds=<n>            its slots for builds, 0 to 16, 0 for none (over ssh 0; this machine, what fits)
  <name>.build_memory_gb=<n>   a build's cap there (builds_memory_gb of the resources)
  <name>.available=always|reachable
                               always: it should answer, and is said in the watcher's log when it does not;
                               reachable: asleep or away, it is skipped with no error (over ssh reachable; here always)
  <name>.has=word,word         what it has, in the owner's words, beside what its check finds
  <name>.checkouts=<folder>    where its checkout of the repository is, <folder>/watchbill (over ssh /var/tmp);
                               this machine's is BOSUN_CHECKOUT
  <name>.drain=1               what runs there finishes; nothing new is sent
  <name>.plans=<n>             this machine's slots for planner rounds, 0 to 16, as the plans queue is its (what fits)
  <name>.reserve_memory_gb=<n>, <name>.reserve_cores=<n>
                               what it keeps back for itself (4, 1)
  <name>.warn_load_pct=<n>, <name>.warn_available_pct=<n>, <name>.warn_swapin_per_s=<n>
                               its warnings: the 5-minute load over this per cent of its cores (90), the memory available
                               under this per cent (15), pages swapped in a second over this (100); see resources.py
With no file there is one backend, this machine, named by its short host name, as Bosun was before backends.
This machine's slots, what it keeps back and its warnings (#189) are its backend's where it sets them, else the keys of
the resources file that held them before (resources.py's read); a change of one with bosun backend set moves it here,
and clears that key there. With no file they are set there, and no file is made: it would turn on the placement. An empty value (sessions=) unsets one: this machine's slots are then what fits.

What holds of a backend is its latest check, a record $BOSUN_ROOT/backends/<name>/check-<epoch>.json, written once and
never changed; where a job was placed, a record $BOSUN_ROOT/backends/placed/<s|b|p><id>.<epoch> holding the backend's name.
A planner round (p<id>, #147) is placed as a session is, and takes one of its backend's session slots while it runs; one
from before, with no record, takes none. With no file a round runs on this machine, and nothing is recorded. A heavy build that runs on this machine outside the queue (#153, outside.py) takes
one of its slots for builds: in what is used, and where a build is placed.

Run as a program (BOSUN_RUNNING: the running jobs, s<id> and b<id>, as bosun gives them):
  backends.py list                      the backends, one a line: name, reached by, state, slots in use, has
  backends.py add <name> <user@host>    add one, and check it
  backends.py set <name> <key=value>…   change one; drain <name>; check <name>; remove <name>
  backends.py slots                     the slots of each queue, "<queue> <n>" a line, for the watcher's tsp -S
  backends.py pass [-n]                 the watcher's checks, of the backends whose latest is over 10 minutes old
  backends.py place <s|b|p><id> <on|-> <needs|->
                                        where a job goes now: "<name> <host|-> <checkout> <build_memory_gb>", and its
                                        record; else exit 1 and why. p, with no id, says where a round would go
  backends.py where <s|b|p><id>         "<name> <host>" where the job was placed over ssh; nothing where here
  backends.py known <name>              exit 0 where the backend is in the file (or is this machine with no file)
  backends.py file                      exit 0 where there is a file of backends
  backends.py home                      the name of this machine's backend; exit 1 where the file has none
  backends.py can <name> <needs|->      exit 0 where the backend runs sessions and has every word; else 1, and why
  backends.py needs <word>,…            exit 0 where the words are good words of has
"""
import fcntl
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resources as res  # noqa: E402

NAME_RE = re.compile(r'^[a-z0-9-]+$')
HOST_RE = re.compile(r'^([A-Za-z0-9._-]+@)?[A-Za-z0-9._-]+$')
WORD_RE = re.compile(r'^[A-Za-z0-9._ -]+$')
FOLDER_RE = re.compile(r'^/[A-Za-z0-9._/-]*$')
KEYS = ('host', 'sessions', 'builds', 'plans', 'build_memory_gb', 'available', 'has', 'checkouts', 'drain',
        'reserve_memory_gb', 'reserve_cores', 'warn_load_pct', 'warn_available_pct', 'warn_swapin_per_s')
OWN = ('reserve_memory_gb', 'reserve_cores', 'warn_load_pct', 'warn_available_pct', 'warn_swapin_per_s')   # of a machine (#189)
CHECK_EVERY = 600   # seconds: a check older than this is due
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5']
KIND = {'s': 'sessions', 'b': 'builds'}
SLOT = {**KIND, 'p': 'sessions'}   # a planner round takes a session slot (#147)
ONE = {'sessions': 'session', 'builds': 'build'}
# One call finds all a check needs; the first line says the shell ran there. wb check, in the checkout, exits 0 where
# its wb matches the pin of the repository.
SCRIPT = ''': bosun-check
echo checked=1
echo "wb=$(wb --version 2>/dev/null | head -n 1)"
if [ -d {co} ]; then (cd {co} && wb check >/dev/null 2>&1); echo "wb_check=$?"; else echo wb_check=no-checkout; fi
(. /etc/os-release 2>/dev/null && echo "os=$ID $VERSION_ID")
f=""; for c in podman claude ollama; do command -v "$c" >/dev/null 2>&1 && f="$f $c"; done; echo "found=$f"
read -r l _ < /proc/loadavg 2>/dev/null && echo "load=$l"
echo "cores=$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN)"
'''


def path():
    return os.path.join(res.config_dir(), 'backends')


def root():
    return os.environ.get('BOSUN_ROOT') or '/var/tmp/bosun'


def checkout():
    return os.environ.get('BOSUN_CHECKOUT') or os.path.expanduser('~/Documents/github/watchbill')


def this_host():
    """This machine's short host name, as bosun's hostname -s."""
    try:
        r = subprocess.run(['hostname', '-s'], capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return os.uname().nodename.split('.')[0]


# ---- the file ----

def refusal(key, v):
    """Why a value is refused for a key; None where it is good."""
    v = str(v).strip()
    if key in ('sessions', 'builds', 'plans'):
        return None if v.isdigit() and int(v) <= res.MAX_SLOTS else f'{key}: a whole number, 0 to {res.MAX_SLOTS}'
    if key in OWN:
        return res.refusal(key, v) if v else f'{key} needs a value'
    if key == 'build_memory_gb':
        return None if v.isdigit() and int(v) >= 1 else f'{key}: a whole number, at least 1'
    if key == 'available':
        return None if v in ('always', 'reachable') else f'{key}: always or reachable'
    if key == 'has':
        return None if v == '' or all(WORD_RE.match(w.strip()) for w in v.split(',')) else \
            f'{key}: words of letters, digits, spaces, dots, dashes, between commas'
    if key == 'checkouts':
        return None if FOLDER_RE.match(v) else f'{key}: a folder, from /'
    if key == 'host':
        return None if v == 'local' or HOST_RE.match(v) else f'{key}: user@host, or local'
    if key == 'drain':
        return None if v in ('0', '1') else f'{key}: 0 or 1'
    return f'no key {key} ({", ".join(KEYS)})'


def set_refusal(key, v):
    """Why a value is refused for a key in bosun backend set; None where it is good. An empty value unsets a machine's
    slots, what it keeps back or a warning of its (#189): then this machine's are what fits, or the resources' of before."""
    if str(v).strip() == '' and (key in res.MACHINE):
        return None
    return refusal(key, v)


def parse(text):
    """The backends of the file's text: [(name, {key: value})] in the file's order. A line that is not a good name, a
    known key and a good value is left out."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, _, v = line.partition('=')
        name, dot, key = k.strip().rpartition('.')
        v = v.strip()
        if not dot or not NAME_RE.match(name) or key not in KEYS or refusal(key, v):
            continue
        out.setdefault(name, {})[key] = v
    return list(out.items())


def load(p=None, this=None):
    """The backends of the file, and whether there is one: with none, this machine alone."""
    try:
        with open(p or path(), encoding='utf-8') as f:
            return parse(f.read()), True
    except OSError:
        return [(this or this_host(), {'host': 'local'})], False


def home_entry(p=None):
    """(name, {key: value}) of this machine's backend in the file, the first that is this machine; None where there is
    no file, or none in it is this machine."""
    try:
        with open(p or path(), encoding='utf-8') as f:
            entries = parse(f.read())
    except OSError:
        return None
    return next(((n, r) for n, r in entries if is_local(r)), None)


def write(p, entries):
    """The backends into the file, whole: written beside it and moved over it, so a reader never sees half."""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    lines = ['# bosun: the backends, the machines sessions and builds are sent to, in the order a job is offered to them.',
             '# Written by bosun backend; see web/backends.py for each key.']
    for name, raw in entries:
        lines += [f'{name}.{k}={raw[k]}' for k in KEYS if k in raw]
    tmp = p + '.new'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    os.replace(tmp, p)


def is_local(raw):
    return raw.get('host', 'local') == 'local'


def resolve(entries, c, fit):
    """Each backend with every field: what is set, else its default. fit: this machine's slots that fit now
    ({'sessions': n, 'builds': n}), which its slots are where the file does not set them."""
    out = []
    for name, raw in entries:
        local = is_local(raw)
        b = {'name': name, 'local': local, 'host': None if local else raw['host']}
        for q in ('sessions', 'builds'):
            b[q] = int(raw[q]) if q in raw else (fit[q] if local else (1 if q == 'sessions' else 0))
        b['build_memory_gb'] = int(raw.get('build_memory_gb') or c['builds_memory_gb'])
        b['available'] = raw.get('available') or ('always' if local else 'reachable')
        b['has'] = [w.strip() for w in raw.get('has', '').split(',') if w.strip()]
        b['checkouts'] = raw.get('checkouts') or (None if local else '/var/tmp')
        b['checkout'] = (b['checkouts'].rstrip('/') + '/watchbill') if b['checkouts'] else checkout()
        b['drain'] = raw.get('drain') == '1'
        # what it keeps back and its warnings (#189): this machine's as read for it (its backend's, else the resources'
        # of before, resources.py's read); another's, its own, else the defaults
        for k in OWN:
            b[k] = c[k] if local else int(raw[k]) if k in raw else res.KEYS[k][0]
        b['set'] = set(raw)
        out.append(b)
    return out


# ---- the checks ----

def parse_check(out, rc, now):
    """The record of a check from what it printed and its exit: not reachable where ssh failed or the shell did not
    run there."""
    kv = {}
    for line in (out or '').splitlines():
        k, sep, v = line.partition('=')
        if sep:
            kv[k.strip()] = v.strip()
    if rc != 0 or kv.get('checked') != '1':
        return {'t': now, 'reachable': False}
    rec = {'t': now, 'reachable': True, 'wb': kv.get('wb') or None, 'matches': kv.get('wb_check') == '0',
           'os': kv.get('os') or None, 'found': kv.get('found', '').split()}
    try:
        rec['load'] = float(kv['load'])
    except (KeyError, ValueError):
        rec['load'] = None
    try:
        rec['cores'] = int(kv['cores'])
    except (KeyError, ValueError):
        rec['cores'] = None
    return rec


def quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def run_check(b, now=None):
    """Reach the backend, here or over ssh, and find what holds of it, in one call."""
    script = SCRIPT.format(co=quote(b['checkout']))
    argv = ['sh', '-c', script] if b['local'] else SSH + [b['host'], script]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, errors='replace', timeout=30,
                           stdin=subprocess.DEVNULL)
        out, rc = r.stdout, r.returncode
    except (OSError, subprocess.TimeoutExpired):
        out, rc = '', 255
    return parse_check(out, rc, int(now if now is not None else time.time()))


def keep(rt, name, rec):
    """A check's record, written once: a record of the same second already there is left as it is."""
    d = os.path.join(rt, 'backends', name)
    os.makedirs(d, exist_ok=True)
    try:
        with open(os.path.join(d, f'check-{int(rec["t"])}.json'), 'x', encoding='utf-8') as f:
            json.dump(rec, f)
    except FileExistsError:
        pass


def latest(rt, name):
    """The newest check's record of a backend, or None."""
    d = os.path.join(rt, 'backends', name)
    try:
        ts = [int(f[6:-5]) for f in os.listdir(d) if re.fullmatch(r'check-\d+\.json', f)]
    except OSError:
        return None
    for t in sorted(ts, reverse=True):
        try:
            with open(os.path.join(d, f'check-{t}.json'), encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return None


def due(rec, now):
    return rec is None or now - rec.get('t', 0) >= CHECK_EVERY


def ready(b, rec):
    """Whether the backend may take work now: not drained, and its latest check found it and its wb matching the pin.
    This machine takes work before its first check, as it did before backends."""
    if b['drain']:
        return False
    if rec is None:
        return b['local']
    return bool(rec.get('reachable') and rec.get('matches'))


def state(b, rec):
    if b['drain']:
        return 'drained'
    return checked_state(rec)


def checked_state(rec):
    if rec is None:
        return 'unchecked'
    if not rec.get('reachable'):
        return 'asleep'
    return 'online' if rec.get('matches') else 'wb differs'


def found(rec):
    if not rec or not rec.get('reachable'):
        return []
    return ([rec['os']] if rec.get('os') else []) + list(rec.get('found') or [])


def has(b, rec):
    """What a backend has: what its check found, and the owner's words."""
    f = found(rec)
    return f + [w for w in b['has'] if w not in f]


def sums(bs, recs):
    """The slots of the sessions and builds queues: the sum, over the backends that may take work now, of their slots
    of that kind; one at least, as task-spooler keeps one (its job then waits for a backend)."""
    return {q: max(1, sum(b[q] for b in bs if ready(b, recs.get(b['name'])))) for q in ('sessions', 'builds')}


# ---- placement ----

def record_place(rt, job, name, now):
    """Where a job was placed: a record written once. A queue started anew gives its ids again, so the newest record
    of an id is its job's."""
    d = os.path.join(rt, 'backends', 'placed')
    os.makedirs(d, exist_ok=True)
    t = int(now)
    while True:
        try:
            with open(os.path.join(d, f'{job}.{t}'), 'x', encoding='utf-8') as f:
                f.write(name + '\n')
            return
        except FileExistsError:
            t += 1


def placed(rt):
    """{job: backend's name}, the newest record of each job."""
    d = os.path.join(rt, 'backends', 'placed')
    newest = {}
    try:
        fs = os.listdir(d)
    except OSError:
        return {}
    for f in fs:
        m = re.fullmatch(r'([sbp]\d+)\.(\d+)', f)
        if m and int(m.group(2)) >= newest.get(m.group(1), (-1, ''))[0]:
            newest[m.group(1)] = (int(m.group(2)), f)
    out = {}
    for job, (_, f) in newest.items():
        try:
            with open(os.path.join(d, f), encoding='utf-8') as h:
                out[job] = h.read().strip()
        except OSError:
            pass
    return out


def home(bs):
    """The name of this machine's backend: the first local one, or None."""
    return next((b['name'] for b in bs if b['local']), None)


def on_of(job, bs, where):
    """The backend a running job is on: its record, else this machine (a job from before backends). A planner round
    with no record ran on this machine outside the backends' slots, as before #147: it is on none."""
    return where.get(job) or (None if job[:1] == 'p' else home(bs))


def in_use(name, kind, bs, where, running, me=None):
    """The running jobs on a backend that take a slot of the kind's: a session's slots are taken by sessions and rounds."""
    return sum(1 for j in running if SLOT.get(j[:1]) == SLOT[kind] and j != me and on_of(j, bs, where) == name)


def choose(kind, me, on, needs, bs, recs, where, running, outs=0):
    """Where a job of the kind (s, b, or p for a planner round, which takes a session slot) goes now: (backend, None), or
    (None, why). The backend it is pinned to, else the first in the file's order that may take work, runs that kind, has
    a slot free and has every word needed.
    outs: the heavy builds on this machine outside the queue (#153), each of which takes one of its slots for builds."""
    q = SLOT[kind]
    tried = [b for b in bs if b['name'] == on] if on else bs
    if on and not tried:
        return None, f'no backend {on}'
    for b in tried:
        rec = recs.get(b['name'])
        why = None
        if b[q] < 1 and (not b['local'] or q in b['set']):
            why = f'{b["name"]} runs no {q}'
        elif not ready(b, rec):
            why = f'{b["name"]} is {state(b, rec)}'
        elif [w for w in needs if w not in has(b, rec)]:
            why = f'{b["name"]} has no {", ".join(w for w in needs if w not in has(b, rec))}'
        else:
            n = outs if kind == 'b' and b['name'] == home(bs) else 0
            used = in_use(b['name'], kind, bs, where, running, me) + n
            if used + 1 > b[q]:
                why = f'{b["name"]} is full: {used} of {b[q]} {ONE[q]} slots in use' + (
                    f', {n} by {"a build" if n == 1 else "builds"} outside the queue' if n else '')
        if why is None:
            return b, None
        if on:
            return None, why
    by = f', {outs} taken by {"a build" if outs == 1 else "builds"} outside the queue' if outs and kind == 'b' else ''
    return None, f'no backend has a free {ONE[q]} slot' + (f' and {", ".join(needs)}' if needs else '') + by


def outside_builds():
    """The heavy builds on this machine that the builds queue did not start (outside.py, beside this file). Where they
    cannot be read, none is counted, and that is said: a fault there never holds a queue."""
    try:
        import outside
        return outside.builds_now()
    except Exception as e:   # noqa: BLE001
        print(f'backends.py: the builds outside the queue could not be read: {type(e).__name__}: {e}', file=sys.stderr)
        return []


def held_build(rt, job):
    """Whether a build that task-spooler runs waits for room (#153), by the mark run-build keeps while place refuses it,
    logs/.b<id>.waiting: the backend it waits for, '-' for any; None where it has no mark. It is placed nowhere, whatever
    an old record of its id says. Only a running job's mark means anything: one that was killed may leave it."""
    try:
        with open(os.path.join(rt, 'logs', f'.{job}.waiting'), encoding='utf-8', errors='replace') as f:
            return f.read().strip() or '-'
    except OSError:
        return None


def beside(me, running, where, rt):
    """The running jobs and their placements, as a build (me) is placed beside them: one held for room and queued later is
    left out, so that two that wait do not hold each other out of a free slot; one queued earlier goes first, and counts
    where it waits to go."""
    out, where = [], dict(where)
    for j in running:
        on = held_build(rt, j) if j != me and re.fullmatch(r'b\d+', j) else None
        if on is not None:
            if me and int(j[1:]) > int(me[1:]):
                continue
            where.pop(j, None)
            if on != '-':
                where[j] = on
        out.append(j)
    return out, where


# ---- what the program and the page read ----

def page(running, c, fit, rt, this=None, outs=()):
    """The backends as the page reads them, and each running job's backend: (list, {(queue, id): name}).
    running: the running jobs of the queues, each {'queue', 'id', 'label'}; this: this machine's name, with no file;
    outs: the heavy builds on this machine outside the queue, as the page refers to them."""
    entries, there = load(this=this)
    bs = resolve(entries, c, fit)
    where = placed(rt) if there else {}
    key = {'sessions': 's', 'builds': 'b', 'plans': 'p'}
    jobs = [(f'{key[j["queue"]]}{j["id"]}', j) for j in running if j['queue'] in key]
    # a planner round is on the backend it was placed on (#147); one with no record, on this machine, in no slot
    jobs = [(k, j) for k, j in jobs if k[0] != 'p' or k in where]
    on = {(j['queue'], j['id']): on_of(k, bs, where) for k, j in jobs}
    here = home(bs) or this or this_host()
    on.update({(j['queue'], j['id']): here for j in running if (j['queue'], j['id']) not in on})
    out = []
    for b in bs:
        rec = latest(rt, b['name'])
        mine = [{'queue': j['queue'], 'id': j['id'], 'label': j['label']} for k, j in jobs if on[(j['queue'], j['id'])] == b['name']]
        theirs = list(outs) if b['name'] == home(bs) else []
        out.append({
            'name': b['name'], 'host': b['host'], 'reached_by': 'this machine' if b['local'] else b['host'],
            'local': b['local'], 'available': b['available'], 'drain': b['drain'],
            'sessions': {'slots': b['sessions'], 'used': sum(1 for j in mine if j['queue'] in ('sessions', 'plans'))},
            'builds': {'slots': b['builds'], 'used': sum(1 for j in mine if j['queue'] == 'builds') + len(theirs),
                       **({'outside': theirs} if theirs else {})},
            'build_memory_gb': b['build_memory_gb'],
            'has': {'found': found(rec), 'added': list(b['has'])},
            'checkouts': b['checkouts'], 'checkout': b['checkout'],
            'check': None if rec is None else {k: rec.get(k) for k in ('t', 'reachable', 'wb', 'matches', 'os', 'load', 'cores')},
            'state': state(b, rec), 'jobs': mine,
            # its own (#189): the plans queue's slots, this machine's; which of its slots are what fits; what it keeps
            # back; its warnings, and the load's at its latest check against its own
            'plans': {'slots': fit.get('plans'), 'used': sum(1 for j in running if j['queue'] == 'plans')}
            if b['name'] == home(bs) else None,
            'what_fits': [q for q in res.QUEUES if c[f'{q}_slots'] is None] if b['name'] == home(bs) else [],
            'reserve': {'memory_gb': b['reserve_memory_gb'], 'cores': b['reserve_cores']},
            'warn': {'load_pct': b['warn_load_pct'], 'available_pct': b['warn_available_pct'],
                     'swapin_per_s': b['warn_swapin_per_s']},
            'warning': res.warn_cores(rec.get('load'), rec.get('cores'), b)
            if rec and rec.get('reachable') else None})
    return out, on


def running_env(rt=None):
    """The running jobs bosun gives; with rt, without the builds held for room, which run nowhere yet."""
    ids = [j for j in os.environ.get('BOSUN_RUNNING', '').split() if re.fullmatch(r'[sbp]\d+', j)]
    return ids if rt is None else [j for j in ids if j[0] != 'b' or held_build(rt, j) is None]


def said(b, rec):
    """A check's result, in one line."""
    st = checked_state(rec)
    if st == 'asleep':
        line = f'{b["name"]}: asleep ({b["host"] or "this machine"} does not answer)'
    elif st == 'wb differs':
        line = f'{b["name"]}: wb differs, {rec.get("wb") or "no wb"} does not match the pin in {b["checkout"]}'
    else:
        line = f'{b["name"]}: online, {rec.get("wb")} matches the pin'
    if rec and rec.get('reachable'):
        if rec.get('os'):
            line += f', {rec["os"]}'
        if rec.get('found'):
            line += f', has {", ".join(rec["found"])}'
        if rec.get('load') is not None and rec.get('cores'):
            line += f', load {rec["load"]:g} on {rec["cores"]} cores'
    return line + ('; drained' if b['drain'] else '')


def moved(new):
    """This machine's own, set on its backend (#189): the keys of the resources file that held them before are cleared
    where the file has them, so that they no longer hold. The rest of that file is left as it is."""
    keys = {res.MACHINE[k] for k in new if k in res.MACHINE}
    try:
        with open(res.path(), encoding='utf-8') as f:
            held = {k.strip() for k, _, v in (ln.partition('=') for ln in f.read().splitlines()
                                             if not ln.lstrip().startswith('#')) if v.strip()}
    except OSError:
        return
    if keys & held:
        res.write(res.path(), {**res.read_file(), **{k: None for k in keys & held}})


def check_one(b, rt, now=None):
    rec = run_check(b, now)
    keep(rt, b['name'], rec)
    return rec


def main(argv):
    rt = root()
    word = argv[0] if argv else 'list'
    args = argv[1:]
    usage = 'bosun backend [list|add <name> <user@host>|set <name> <key=value>...|drain <name>|check <name>|remove <name>]'

    if word == 'slots':
        c = res.read()
        mem, cores = res.host()
        held = res.outside_held(c)
        tsp = res.tsp_slots(c, mem, cores, held)
        entries, there = load()
        if there:
            bs = resolve(entries, c, tsp)
            tsp.update(sums(bs, {b['name']: latest(rt, b['name']) for b in bs}))
        for q in res.QUEUES:
            print(q, tsp[q])
        return 0
    if word == 'file' and not args:
        return 0 if load()[1] else 1
    if word == 'known' and len(args) == 1:
        return 0 if any(n == args[0] for n, _ in load()[0]) else 2
    if word == 'needs' and len(args) == 1:
        return 0 if refusal('has', args[0]) is None and args[0].strip() else 2
    if word == 'home' and not args:   # this machine's backend, where bosun run sends a job not pinned (#128)
        bs = resolve(load()[0], res.parse(''), {'sessions': 0, 'builds': 0})
        h = home(bs)
        if h:
            print(h)
        return 0 if h else 1
    if word == 'can' and len(args) == 2:   # whether a backend may ever take a session needing these words (#128)
        entries, there = load()
        if not there:   # one backend, this machine: nothing it lacks
            return 0
        bs = resolve(entries, res.parse(''), {'sessions': 1, 'builds': 1})
        b = next((x for x in bs if x['name'] == args[0]), None)
        if b is None:
            print(f'no backend {args[0]}')
            return 1
        if b['sessions'] < 1 and (not b['local'] or 'sessions' in b['set']):
            print(f'{b["name"]} runs no sessions')
            return 1
        needs = [] if args[1] in ('-', '') else [w.strip() for w in args[1].split(',') if w.strip()]
        lacks = [w for w in needs if w not in has(b, latest(rt, b['name']))]
        if lacks:
            print(f'{b["name"]} has no {", ".join(lacks)}')
            return 1
        return 0
    if word == 'where' and len(args) == 1:
        entries, there = load()
        if not there:
            return 0
        name = placed(rt).get(args[0]) if held_build(rt, args[0]) is None else None
        b = next((x for x in resolve(entries, res.parse(''), {'sessions': 0, 'builds': 0}) if x['name'] == name), None)
        if b and not b['local']:
            print(b['name'], b['host'])
        return 0
    if word == 'place' and len(args) == 3:
        job, on, needs = args
        kind = job[:1]
        if kind not in SLOT:
            print('place: s<id>, b<id> or p<id>')
            return 2
        on = None if on in ('-', '') else on
        needs = [] if needs in ('-', '') else [w.strip() for w in needs.split(',') if w.strip()]
        c = res.read()
        mem, cores = res.host()
        outs = len(outside_builds()) if kind == 'b' else 0
        # A build on this machine alone, beside no heavy build outside, goes where task-spooler runs it: the slots it
        # has were set by the watcher, so the sessions outside are not sampled again for it (#150, a second's wait).
        held = [] if kind == 'b' and not outs and not load()[1] else res.outside_held(c)
        fit = res.fits(c, mem, cores, held)
        d = os.path.join(rt, 'backends')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, '.place.lock'), 'w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            entries, there = load()
            bs = resolve(entries, c, fit)
            recs = {b['name']: latest(rt, b['name']) for b in bs}
            running = running_env()
            me = job if job[1:] else None
            if me and me not in running:
                running.append(me)
            if not me:   # its own id unknown: it is one of the running, counted among them
                running.append(kind + '?')
            if not there:   # one backend, this machine: nothing to choose between, and nothing it lacks
                needs = []
            where = placed(rt) if there else {}
            if kind == 'b':
                running, where = beside(me, running, where, rt)
            # with no file, a build runs here when task-spooler starts it, as before, but beside a build outside the queue;
            # and a planner round, as before #147
            if not there and kind != 's' and not outs:
                b, why = bs[0], None
            else:
                b, why = choose(kind, me or kind + '?', on, needs, bs, recs if there or kind == 's' else {}, where, running, outs)
            if b is None:
                # the sessions outside are named only where they cost the sessions a slot (#150): else the slots are
                # taken by the queue's own, as choose says
                if not there and held and kind == 's' and fit['sessions'] < res.fits(c, mem, cores)['sessions']:
                    why = f'the host has no room for another session: {res.holding(held)}'
                print(why)
                return 1
            if me and there:
                record_place(rt, me, b['name'], time.time())
        print(b['name'], b['host'] or '-', b['checkout'], b['build_memory_gb'])
        return 0
    if word == 'pass':
        dry = args[:1] == ['-n']
        entries, there = load()
        if not there:
            return 0
        bs = resolve(entries, res.read(), {'sessions': 0, 'builds': 0})
        now = time.time()
        for b in bs:
            before = latest(rt, b['name'])
            if not due(before, now):
                continue
            if dry:
                print(f'check backend {b["name"]}')
                continue
            rec = check_one(b, rt, now)
            st, was = checked_state(rec), (checked_state(before) if before else None)
            if st == was:
                continue
            if st == 'asleep' and b['available'] == 'always':
                print(f'backend {b["name"]}: cannot be reached ({b["host"] or "this machine"}); it takes no work until it answers')
            elif st == 'wb differs':
                print(f'backend {b["name"]}: {rec.get("wb") or "no wb"} does not match the pin; it takes no work')
            elif st == 'online' and was in ('asleep', 'wb differs') and (was != 'asleep' or b['available'] == 'always'):
                print(f'backend {b["name"]}: online again; it takes work')
        return 0

    # the words of bosun backend
    c = res.read()
    if word == 'list' and not args:
        mem, cores = res.host()
        fit = res.fits(c, mem, cores, res.outside_held(c))
        entries, there = load()
        bs = resolve(entries, c, fit)
        where = placed(rt) if there else {}
        running, outs = running_env(rt), len(outside_builds())
        rows = [('NAME', 'REACHED BY', 'STATE', 'SESSIONS', 'BUILDS', 'HAS')]
        for b in bs:
            rec = latest(rt, b['name'])
            u = {q: in_use(b['name'], k, bs, where, running) for k, q in KIND.items()}
            u['builds'] += outs if b['name'] == home(bs) else 0
            rows.append((b['name'], 'this machine' if b['local'] else b['host'], state(b, rec),
                         f'{u["sessions"]}/{b["sessions"]}', f'{u["builds"]}/{b["builds"]}' if b['builds'] or u['builds'] else 'off',
                         ', '.join(has(b, rec))))
        for r in rows:
            print(f'{r[0]:<12} {r[1]:<22} {r[2]:<11} {r[3]:<9} {r[4]:<7} {r[5]}'.rstrip())
        return 0
    entries, there = load()
    p = path()
    if word == 'add':
        if len(args) != 2:
            print(usage, file=sys.stderr)
            return 2
        name, host = args
        if not NAME_RE.match(name):
            print(f'bosun backend add: a name is [a-z0-9-]+, not {name}', file=sys.stderr)
            return 2
        if refusal('host', host) or host == 'local':
            print(f'bosun backend add: {host} is not user@host', file=sys.stderr)
            return 2
        if any(n == name for n, _ in entries):
            print(f'bosun backend add: there is a backend {name} already', file=sys.stderr)
            return 1
        entries.append((name, {'host': host, 'sessions': '1', 'builds': '0', 'available': 'reachable',
                               'checkouts': '/var/tmp'}))
        write(p, entries)
        print(f'added backend {name} ({host}) to {p}')
        b = resolve([entries[-1]], c, {'sessions': 0, 'builds': 0})[0]
        print(said(b, check_one(b, rt)))
        return 0
    if not args:
        print(usage, file=sys.stderr)
        return 2
    name = args[0]
    i = next((k for k, (n, _) in enumerate(entries) if n == name), None)
    if i is None:
        print(f'bosun backend {word}: no backend {name}', file=sys.stderr)
        return 2
    if word == 'set':
        new = {}
        here = next((n for n, r in entries if is_local(r)), None) == name
        for kv in args[1:]:
            k, sep, v = kv.partition('=')
            why = set_refusal(k, v) if sep else f'{kv}: key=value'
            if not why and k == 'plans' and not here:
                why = "plans: the plans queue is this machine's"
            if why:
                print(f'bosun backend set: {why}', file=sys.stderr)
                return 2
            new[k] = v.strip()
        if not new:
            print(usage, file=sys.stderr)
            return 2
        if not there and all(k in res.MACHINE for k in new):
            # no file of backends: this machine's own stay in the resources file, where they were, and no file is
            # made, which would turn on the placement by backends (the review of #192)
            r = res.read_file()
            for k, v in new.items():
                r[res.MACHINE[k]] = res.value(res.MACHINE[k], v) if v else None
            res.write(res.path(), r)
            print(f'set {name} {" ".join(f"{k}={v}" for k, v in new.items())}'
                  f'{" (what fits)" if any(not v and k in res.QUEUES for k, v in new.items()) else ""} in {res.path()}')
            return 0
        for k, v in new.items():
            if v:
                entries[i][1][k] = v
            else:
                entries[i][1].pop(k, None)
        write(p, entries)
        if here:   # this machine's own are its backend's now (#189): the resources' of before no longer hold
            moved(new)
        print(f'set {name} {" ".join(f"{k}={v}" for k, v in new.items())}'
              f'{" (what fits)" if here and any(not v and k in res.QUEUES for k, v in new.items()) else ""} in {p}')
        return 0
    if len(args) != 1:
        print(usage, file=sys.stderr)
        return 2
    if word == 'drain':
        entries[i][1]['drain'] = '1'
        write(p, entries)
        print(f'drained {name} in {p}: what runs there finishes; it takes nothing new')
        return 0
    if word == 'check':
        b = resolve([entries[i]], c, {'sessions': 0, 'builds': 0})[0]
        rec = check_one(b, rt)
        print(said(b, rec))
        return 0 if checked_state(rec) == 'online' else 1
    if word == 'remove':
        bs = resolve(entries, c, {'sessions': 0, 'builds': 0})
        where = placed(rt) if there else {}
        busy = [j for j in running_env(rt) if on_of(j, bs, where) == name]
        if busy:
            print(f'bosun backend remove: {name} runs {" ".join(busy)}; remove it when they have ended', file=sys.stderr)
            return 1
        del entries[i]
        write(p, entries)
        print(f'removed backend {name} from {p}')
        return 0
    print(usage, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
