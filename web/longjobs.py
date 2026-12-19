#!/usr/bin/env python3
"""A person's long-running jobs (#143): a command that runs until it is stopped, outside the work slots, started with
`bosun run --detach --label <label> [--pin] [--restart] -- <command...>`. The one place their rules are kept: bosun runs it, and the
dashboard (server.py) imports it. Python's standard library only; it asks no network.

A long-running job is a person's (the user bosun run takes, BOSUN_USER or id -un: [A-Za-z0-9._-]+, not starting with a
dot) and has a label, a plain word with no dot ([A-Za-z0-9_-]+). It runs on this host as a transient systemd user
service, its unit bosun-long-<user>:<label> (a colon is in neither), under the pool's memory cap and no swap, in the
caller's folder. It never takes a slot of a queue. The pool is IT's, in the resources settings (resources.py):
long_per_person running at once for each person, long_total running at once in all, and long_memory_gb the cap of each.

No state is kept, only data. Each start, each pin or unpin, its mark to restart and its stop are records, written once,
in $BOSUN_ROOT/long:
  <ns>-start-<pid>.json   kind, user, label, command, cwd, start (epoch), backend, unit, ns
  <ns>-pin-<pid>.json     kind, user, label, ns; and the same of an unpin
  <ns>-restart-<pid>.json kind, user, label, ns, path (the PATH it was started with): started again after a boot (#151)
  <ns>-stop-<pid>.json    kind, user, label, ns: stopped by bosun stop, so not started again after a boot
A job is its user and label; its newest start is what it is. It is pinned where the newest pin or unpin record since
that start is a pin: a new start is unpinned until it is pinned again. It restarts after a boot where a restart record
follows that start, and it was stopped where a stop record does. Whether it runs, and its memory and CPU time, are
read from the process table each time (/proc, BOSUN_PROC for another): a process whose cgroup is the job's unit is
the job's. So it works the same for any person's job, whatever systemd user manager it runs in.

Run as a program:
  longjobs.py check <user> <label>    exit 0 where the pool takes it now; else 1, and which limit and what holds it
  longjobs.py record start <user> <label> <backend> -- <command...>
                                      write the record of a start (its folder the current one)
  longjobs.py record pin|unpin|restart|stop <user> <label>
                                      write a pin, an unpin, a mark to restart or a stop; refused (1) where the job has
                                      no start
  longjobs.py boot <btime> <user> <bosun> [-n]
                                      after a boot at <btime>: each job started before it that does not run and was not
                                      stopped, a line each for the watcher's log; the user's own marked to restart are
                                      started again, with bosun run --detach, under the pool's limits, with their pin
  longjobs.py state <user> <label>    "running <unit>" or "not running <unit>"; exit 1 where there is no such job
  longjobs.py list [<word>]           a line each, for bosun's listing; with a word, only the lines that hold it
  longjobs.py mine <user> [json]      the user's own, for bosun queue --mine: lines under a heading, or a JSON list
"""
import json
import os
import re
import shlex
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import outside  # noqa: E402  the process table, read one way
import resources as res  # noqa: E402  the pool's settings

PREFIX = 'bosun-long-'
# No dot: a label ending in a unit's suffix (web.service) would make a unit name systemd keeps as it is (#145 f1).
LABEL_RE = re.compile(r'^[A-Za-z0-9_-]+$')
# A user may have a dot (john.doe), not at its start; no colon, which parts the user from the label in a unit (#145 f8).
USER_RE = re.compile(r'^[A-Za-z0-9_-][A-Za-z0-9._-]*$')
KINDS = ('start', 'pin', 'unpin', 'restart', 'stop')


def root():
    return os.environ.get('BOSUN_ROOT') or '/var/tmp/bosun'


def label_ok(s):
    return isinstance(s, str) and bool(LABEL_RE.match(s))


def user_ok(s):
    return isinstance(s, str) and bool(USER_RE.match(s))


def unit(user, label):
    return f'{PREFIX}{user}:{label}'


def of_cgroup(text):
    """(user, label) of the long-running job whose unit a process's cgroup (/proc/<pid>/cgroup) is in; None for any other."""
    return outside.long_unit(text)


# ---- the records ----

def record(rt, kind, user, label, ns=None, **more):
    """Write a record, once: its path. A record already there is never written over (FileExistsError)."""
    if kind not in KINDS or not user_ok(user) or not label_ok(label):
        raise ValueError(f'a record of {kind!r} for {user!r} and {label!r}')
    ns = ns if ns is not None else time.time_ns()
    d = os.path.join(rt, 'long')
    os.makedirs(d, exist_ok=True)
    rec = {'kind': kind, 'user': user, 'label': label, 'ns': ns, **more}
    if kind == 'start':
        rec['unit'] = unit(user, label)
    p = os.path.join(d, f'{ns}-{kind}-{os.getpid()}.json')
    with open(p, 'x', encoding='utf-8') as f:
        json.dump(rec, f)
    return p


def records(rt):
    """Every record, oldest first; one that cannot be read is left out."""
    d = os.path.join(rt, 'long')
    try:
        names = os.listdir(d)
    except OSError:
        return []
    out = []
    for n in names:
        if not n.endswith('.json'):
            continue
        try:
            with open(os.path.join(d, n), encoding='utf-8') as f:
                r = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(r, dict) and r.get('kind') in KINDS and user_ok(r.get('user')) and label_ok(r.get('label')) \
                and isinstance(r.get('ns'), int):
            out.append(r)
    return sorted(out, key=lambda r: r['ns'])


# ---- what runs now ----

def cgroups(proc, pids):
    out = {}
    for pid in pids:
        try:
            with open(os.path.join(proc, str(pid), 'cgroup'), encoding='utf-8', errors='replace') as f:
                out[pid] = f.read()
        except OSError:
            continue
    return out


def running(proc=None, procs=None):
    """{(user, label): {pids, rss, cpu}} of the long-running jobs that have a process now: their memory (resident, in
    bytes) and CPU time (seconds) summed over the processes of their unit. proc: the process table's folder."""
    proc = proc or outside.proc_dir()
    procs = procs if procs is not None else outside.read(proc)
    out = {}
    for pid, text in sorted(cgroups(proc, procs).items()):
        who = of_cgroup(text)
        if not who:
            continue
        j = out.setdefault(who, {'pids': [], 'rss': 0, 'cpu': 0.0})
        j['pids'].append(pid)
        j['rss'] += procs[pid]['rss']
        j['cpu'] = round(j['cpu'] + procs[pid]['cpu'], 2)
    return out


def jobs(recs, run):
    """Each job, by its user then its label: its newest start, whether it is pinned, and whether it runs now (run:
    running()), with its memory and CPU time where it does."""
    start, pin, restart, stopped = {}, {}, {}, {}
    for r in recs:
        k = (r['user'], r['label'])
        if r['kind'] == 'start':
            start[k] = r
            for d in (pin, restart, stopped):
                d.pop(k, None)
        elif k not in start:
            continue
        elif r['kind'] in ('pin', 'unpin'):
            pin[k] = r['kind'] == 'pin'
        elif r['kind'] == 'restart':
            restart[k] = r
        else:
            stopped[k] = True
    out = []
    for k in sorted(start):
        r, now = start[k], run.get(k)
        out.append({'user': k[0], 'label': k[1], 'command': r.get('command') or [], 'cwd': r.get('cwd'),
                    'start': r.get('start'), 'backend': r.get('backend'), 'unit': r.get('unit') or unit(*k),
                    'pinned': pin.get(k, False), 'restart': k in restart, 'stopped': stopped.get(k, False),
                    'path': restart[k].get('path') if k in restart else None, 'running': now is not None,
                    'rss': now['rss'] if now else None, 'cpu': now['cpu'] if now else None,
                    'pids': now['pids'] if now else []})
    return out


def now_jobs(rt=None, proc=None):
    return jobs(records(rt or root()), running(proc))


def refusal(js, user, label, conf):
    """Why the pool does not take user's job label now, naming the limit and what holds it; None where it does."""
    run = [j for j in js if j['running']]
    same = next((j for j in run if (j['user'], j['label']) == (user, label)), None)
    if same:
        return (f'{user} already runs {label} ({same["unit"]}, since {hm(same["start"])}); '
                f'bosun stop l:{label} stops it')
    mine = [j['label'] for j in run if j['user'] == user]
    n = conf['long_per_person']
    if len(mine) >= n:
        return (f'the pool allows {n} long-running job{"" if n == 1 else "s"} per person (long_per_person), and '
                f'{user} runs {len(mine)}' + (f': {", ".join(mine)}' if mine else ''))
    n = conf['long_total']
    if len(run) >= n:
        return (f'the pool allows {n} long-running job{"" if n == 1 else "s"} in all (long_total), and {len(run)} run'
                + (f': {", ".join(j["label"] + " · " + j["user"] for j in run)}' if run else ''))
    return None


# ---- the listing ----

def hm(t):
    return time.strftime('%H:%M', time.localtime(t)) if t else '?'


def line(j):
    """A job, in one line of bosun's listing."""
    words = [f'  {j["label"] + " · " + j["user"]:<28}', f'{"running" if j["running"] else "not running":<12}',
             f'since {hm(j["start"])}', f'on {j["backend"] or "?"}']
    if j['running']:
        words += [f'{outside.memory(j["rss"]):>9}', f'cpu {outside.dur(j["cpu"])}']
    if j['pinned']:
        words.append('pinned')
    if j.get('restart'):
        words.append('restart')
    return ' '.join(words).rstrip()


def mine_json(js, user):
    """The user's own, as bosun queue --mine --format json gives them under "long"."""
    return [{'label': j['label'], 'user': j['user'], 'state': 'running' if j['running'] else 'not running',
             'since': j['start'], 'backend': j['backend'], 'unit': j['unit'], 'pinned': j['pinned'],
             'rss': j['rss'], 'cpu': j['cpu']} for j in js if j['user'] == user]


def main(argv):
    rt = root()
    word = argv[0] if argv else ''
    if word == 'check' and len(argv) == 3:
        why = refusal(now_jobs(rt), argv[1], argv[2], res.read())
        if why:
            print(why)
            return 1
        return 0
    if word == 'record' and len(argv) >= 6 and argv[1] == 'start' and argv[5] == '--' and len(argv) > 6:
        record(rt, 'start', argv[2], argv[3], command=argv[6:], cwd=os.getcwd(), start=int(time.time()),
               backend=argv[4])
        return 0
    if word == 'record' and len(argv) == 4 and argv[1] in ('pin', 'unpin', 'restart', 'stop'):
        if not any(r['kind'] == 'start' and (r['user'], r['label']) == (argv[2], argv[3]) for r in records(rt)):
            print(f'no long-running job {argv[3]} of {argv[2]}', file=sys.stderr)
            return 1
        more = {'path': os.environ.get('PATH', '')} if argv[1] == 'restart' else {}
        record(rt, argv[1], argv[2], argv[3], **more)
        return 0
    if word == 'boot' and len(argv) in (4, 5) and argv[1].isdigit() and argv[4:] in ([], ['-n']):
        for ln in after_boot(rt, int(argv[1]), argv[2], argv[3], dry=argv[4:] == ['-n']):
            print(ln)
        return 0
    if word == 'state' and len(argv) == 3:
        j = next((j for j in now_jobs(rt) if (j['user'], j['label']) == (argv[1], argv[2])), None)
        if not j:
            return 1
        print(f'{"running" if j["running"] else "not running"} {j["unit"]}')
        return 0
    if word == 'list' and len(argv) <= 2:
        for j in now_jobs(rt):
            ln = line(j)
            if len(argv) < 2 or argv[1] in ln:
                print(ln)
        return 0
    if word == 'mine' and len(argv) in (2, 3):
        js = now_jobs(rt)
        if argv[2:] == ['json']:
            print(json.dumps(mine_json(js, argv[1]), separators=(',', ':'), ensure_ascii=False))
        else:
            for j in js:
                if j['user'] == argv[1]:
                    print(line(j))
        return 0
    print('longjobs.py check|record|state|list|mine: see the top of web/longjobs.py', file=sys.stderr)
    return 2


# ---- after a boot (#151) ----

def after_boot(rt, btime, me, bosun, dry=False, proc=None):
    """The lines of the watcher's log after a boot at btime: of each job started before it that does not run and was not
    stopped by bosun stop. The user me's own marked to restart are started again, as bosun run --detach in their folder,
    with the PATH they were marked with, so under the pool's limits; with --pin where they were pinned. Each that came
    back is a record of boot.py's. Another person's job is theirs to start: it is said, and left."""
    import boot  # noqa: E402  the records of what came back after a boot
    out = []
    for j in now_jobs(rt, proc):
        if j['running'] or j['stopped'] or not j['start'] or j['start'] >= btime:
            continue
        who = f'l:{j["user"]}:{j["label"]}'
        if not j['restart']:
            out.append(f'{who}: not running after the boot, and not marked --restart; it stays stopped')
            continue
        if j['user'] != me:
            out.append(f'{who}: marked --restart, but the watcher runs as {me}; it stays stopped')
            continue
        if dry:
            out.append(f'{who}: started again after the boot')   # the log says would
            continue
        env = {**os.environ, 'BOSUN_USER': j['user']}
        if j.get('path'):
            env['PATH'] = j['path']
        args = [bosun, 'run', '--detach', '--restart', *(['--pin'] if j['pinned'] else []), '--label', j['label'], '--',
                *j['command']]
        try:
            p = subprocess.run(args, cwd=j['cwd'] or '/', env=env, capture_output=True, text=True, timeout=120)
            ok, why = p.returncode == 0, (p.stderr.strip().splitlines() or [f'exit {p.returncode}'])[-1]
        except (OSError, subprocess.SubprocessError) as e:
            ok, why = False, str(e)
        if ok:
            boot.record(rt, 'back', queue='long', label=j['label'], user=j['user'], boot=boot.boot_id(proc))
            out.append(f'{who}: started again after the boot')
        else:
            out.append(f'{who}: not started again after the boot: {why}')
    return out


def shown_command(j):
    """The command as one line of sh, as the page shows it."""
    return ' '.join(shlex.quote(str(x)) for x in j['command'])


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
