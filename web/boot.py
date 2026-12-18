#!/usr/bin/env python3
"""What Bosun runs comes back after a boot (#151). task-spooler's queues are in memory: a boot empties them. So each
session and each planner round is recorded when it is queued, and the watcher's first pass after a boot queues again
every one that was queued or running and has no report and no end, once each. The one place the rules are kept: bosun
runs it, and the dashboard (server.py) imports it. Python's standard library only; it asks no network.

A boot is told by its id, /proc/sys/kernel/random/boot_id (BOSUN_PROC for another /proc), else by btime of /proc/stat;
the host is up since btime.

No state is kept, only data. Each record is written once, in $BOSUN_ROOT/boot:
  <ns>-queued-<pid>.json  queue (sessions or plans), id, label, boot (its id), at (epoch); a session's on, needs and
                          command (the words bosun session was given), a round's plan
  <ns>-end-<pid>.json     queue, id, boot: the job of that queue, id and boot has ended; why, and where it was queued
                          again after a boot, again (its new id) and now (the boot it came back after)
  <ns>-back-<pid>.json    queue, label, boot: a job came back after that boot; id (its new one) or, for a long-running
                          job (longjobs.py), user
A job of the boot running now has ended once its queue no longer holds it (settle). One of an earlier boot with no end
was lost to a boot (lost). A job ended more than a week ago is forgotten, its records removed.

Run as a program:
  boot.py id                          the boot's id
  boot.py since                       since when the host is up (epoch)
  boot.py record sessions <id> <label> <on|-> <needs|-> -- <command...>
  boot.py record plans <id> <label> <plan>
                                      write the record of a job queued, in this boot
  boot.py end <queue> <id> <why>      the job of this boot has ended (bosun stop, the watcher's dequeue)
  boot.py settle <queue> <ns>         read "<id> <label>" of each job the queue holds, queued or running, from standard
                                      input; each job of this boot queued before <ns> that it does not hold has ended
  boot.py lost                        the jobs lost to a boot, oldest first, a line each: queue, id, label, at, record,
                                      plan (- for a session), between tabs
  boot.py again <record> <bosun>      queue a session lost again (bosun session, with its words); its new id, or why not
                                      (exit 1). Either way its record is ended
  boot.py ended <record> <why> [<id>] the job of a record has ended; with an id it was queued again, as that id
  boot.py show                        "host up since <time>", and which jobs came back after the boot
"""
import json
import os
import subprocess
import sys
import time

KINDS = ('queued', 'end', 'back')
QUEUES = ('sessions', 'plans', 'long')
LETTER = {'sessions': 's', 'plans': 'p'}
FORGET = 7 * 86400


def root():
    return os.environ.get('BOSUN_ROOT') or '/var/tmp/bosun'


def proc_dir():
    return os.environ.get('BOSUN_PROC') or '/proc'


def since(proc=None):
    """Since when the host is up, btime of /proc/stat; None where it cannot be read."""
    try:
        with open(os.path.join(proc or proc_dir(), 'stat')) as f:
            for line in f:
                if line.startswith('btime '):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def boot_id(proc=None):
    """The boot's id: the kernel's, else from its btime."""
    proc = proc or proc_dir()
    try:
        with open(os.path.join(proc, 'sys', 'kernel', 'random', 'boot_id')) as f:
            b = f.read().strip()
        if b:
            return b
    except OSError:
        pass
    return f'btime-{since(proc)}'


# ---- the records ----

def record(rt, kind, ns=None, **fields):
    """Write a record, once: its path. A record already there is never written over (FileExistsError)."""
    if kind not in KINDS or fields.get('queue') not in QUEUES:
        raise ValueError(f'a record of {kind!r} in {fields.get("queue")!r}')
    ns = ns if ns is not None else time.time_ns()
    d = os.path.join(rt, 'boot')
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f'{ns}-{kind}-{os.getpid()}.json')
    with open(p, 'x', encoding='utf-8') as f:
        json.dump({'kind': kind, 'ns': ns, **fields}, f)
    return p


def load(p):
    with open(p, encoding='utf-8') as f:
        r = json.load(f)
    r['path'] = p
    return r


def records(rt):
    """Every record, oldest first, each with its path; one that cannot be read is left out."""
    d = os.path.join(rt, 'boot')
    try:
        names = os.listdir(d)
    except OSError:
        return []
    out = []
    for n in names:
        if not n.endswith('.json'):
            continue
        try:
            r = load(os.path.join(d, n))
        except (OSError, ValueError):
            continue
        if isinstance(r, dict) and r.get('kind') in KINDS and r.get('queue') in QUEUES and isinstance(r.get('ns'), int):
            out.append(r)
    return sorted(out, key=lambda r: r['ns'])


def key(r):
    return (r.get('queue'), r.get('id'), r.get('boot'))


def ends(recs):
    return {key(r) for r in recs if r['kind'] == 'end'}


def lost(recs, now):
    """The jobs queued in a boot before this one (now) that have no end, oldest first."""
    done = ends(recs)
    return [r for r in recs if r['kind'] == 'queued' and r.get('boot') != now and key(r) not in done]


def ended(rt, r, why, again=None, now=None):
    """The job of the queued record r has ended; where it was queued again after the boot now, as the id again, it came
    back after that boot."""
    more = {'again': again, 'now': now} if again is not None else {}
    record(rt, 'end', queue=r['queue'], id=r['id'], boot=r['boot'], label=r.get('label'), why=why, **more)
    if again is not None:
        record(rt, 'back', queue=r['queue'], id=again, label=r.get('label'), boot=now)


def end(rt, queue, ident, why, now):
    """The job of this boot (now) of the queue and id, the newest with no end, has ended."""
    recs = records(rt)
    done = ends(recs)
    for r in reversed(recs):
        if r['kind'] == 'queued' and key(r) == (queue, ident, now) and key(r) not in done:
            ended(rt, r, why)
            return True
    return False


def settle(rt, queue, live, before, now):
    """Each job of this boot (now) of the queue, queued before the listing (ns before), that the queue does not hold (live:
    {(id, label)} of its jobs queued or running) has ended. Then what ended over a week ago is forgotten."""
    recs = records(rt)
    done = ends(recs)
    for r in recs:
        if r['kind'] == 'queued' and r['queue'] == queue and r.get('boot') == now and r['ns'] < before \
                and key(r) not in done and (r.get('id'), r.get('label')) not in live:
            ended(rt, r, 'left the queue')
    forget(rt, records(rt), now)


def forget(rt, recs, now):
    old = time.time_ns() - FORGET * 10 ** 9
    gone = {key(r) for r in recs if r['kind'] == 'end' and r['ns'] < old}
    for r in recs:
        if (r['kind'] in ('queued', 'end') and key(r) in gone) or (r['kind'] == 'back' and r.get('boot') != now
                                                                     and r['ns'] < old):
            try:
                os.remove(r['path'])
            except OSError:
                pass


def came_back(recs, now):
    """What came back after the boot now: '<label> as <s|p><id>', or '<label> · <user>' for a long-running job."""
    out = []
    for r in recs:
        if r['kind'] != 'back' or r.get('boot') != now:
            continue
        if r['queue'] == 'long':
            out.append(f'{r.get("label")} · {r.get("user")}')
        else:
            out.append(f'{r.get("label")} as {LETTER[r["queue"]]}{r.get("id")}')
    return out


def state(rt=None, proc=None):
    """For the page: since when the host is up, and what came back after its boot."""
    proc = proc or proc_dir()
    return {'since': since(proc), 'back': came_back(records(rt or root()), boot_id(proc))}


def show(rt, proc):
    s = state(rt, proc)
    if s['since'] is None:
        return ''
    line = 'host up since ' + time.strftime('%Y-%m-%d %H:%M', time.localtime(s['since']))
    if s['back']:
        line += '; came back after the boot: ' + ', '.join(s['back'])
    return line


def again(rt, r, bosun, now):
    """Queue the session of r again, with the words it was queued with: (new id, None), or (None, why not). Its record
    is ended either way: it is queued again once."""
    words = [r['label']]
    if r.get('on'):
        words += ['--on', r['on']]
    if r.get('needs'):
        words += ['--needs', r['needs']]
    words += ['--', *(r.get('command') or [])]
    p = subprocess.run([bosun, 'session', *words], capture_output=True, text=True)
    out = p.stdout.strip()
    if p.returncode == 0 and out.isdigit():
        ended(rt, r, 'requeued', again=int(out), now=now)
        return int(out), None
    why = (p.stderr.strip().splitlines() or [f'bosun session exited {p.returncode}'])[-1]
    ended(rt, r, f'not queued again: {why}')
    return None, why


def main(argv):
    rt, proc = root(), proc_dir()
    word = argv[0] if argv else ''
    if word == 'id' and len(argv) == 1:
        print(boot_id(proc))
        return 0
    if word == 'since' and len(argv) == 1:
        s = since(proc)
        if s is None:
            return 1
        print(s)
        return 0
    if word == 'record' and len(argv) >= 8 and argv[1] == 'sessions' and argv[6] == '--':
        record(rt, 'queued', queue='sessions', id=int(argv[2]), label=argv[3], boot=boot_id(proc), at=int(time.time()),
               on=None if argv[4] == '-' else argv[4], needs=None if argv[5] == '-' else argv[5], command=argv[7:])
        return 0
    if word == 'record' and len(argv) == 5 and argv[1] == 'plans':
        record(rt, 'queued', queue='plans', id=int(argv[2]), label=argv[3], boot=boot_id(proc), at=int(time.time()),
               plan=argv[4])
        return 0
    if word == 'end' and len(argv) == 4 and argv[1] in LETTER and argv[2].isdigit():
        end(rt, argv[1], int(argv[2]), argv[3], boot_id(proc))
        return 0
    if word == 'settle' and len(argv) == 3 and argv[1] in LETTER and argv[2].isdigit():
        live = set()
        for line in sys.stdin:
            f = line.split()
            if len(f) == 2 and f[0].isdigit():
                live.add((int(f[0]), f[1]))
        settle(rt, argv[1], live, int(argv[2]), boot_id(proc))
        return 0
    if word == 'lost' and len(argv) == 1:
        for r in lost(records(rt), boot_id(proc)):
            print('\t'.join(str(x) for x in (r['queue'], r.get('id'), r.get('label'), r.get('at') or 0, r['path'],
                                              r.get('plan') or '-')))
        return 0
    if word == 'again' and len(argv) == 3:
        r = load(argv[1])
        new, why = again(rt, r, argv[2], boot_id(proc))
        print(new if new is not None else why)
        return 0 if new is not None else 1
    if word == 'ended' and len(argv) in (3, 4):
        r = load(argv[1])
        if len(argv) == 4:
            ended(rt, r, argv[2], again=int(argv[3]), now=boot_id(proc))
        else:
            ended(rt, r, argv[2])
        return 0
    if word == 'show' and len(argv) == 1:
        s = show(rt, proc)
        if s:
            print(s)
        return 0
    print('boot.py id|since|record|end|settle|lost|again|ended|show: see the top of web/boot.py', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
