#!/usr/bin/env python3
"""The load of each running job (#159): the CPU and memory of its own processes over its whole run (#162), for the thin
line in its row. Python's standard library only. The samples of a running job are in memory, at most MOST points of each;
where a database is given (store.py, #166) they are written beside it, with the points as they are, so that a restart of
Bosun goes on from there, and the job's line is kept as it ends.

One script of sh reads a machine's process table, here as it is and on a backend over ssh (one call per backend and
sample, whatever runs there), and one parser reads what it prints: of each process its parent, start, CPU time and memory
(/proc/<pid>/stat) and the systemd scope it is in (/proc/<pid>/cgroup), the windows of tmux with their shells' pids, and
which processes have the name of a job wanted in their environment, BOSUN_JOB=<id> or BOSUN_SESSION=<label>: nothing else
of an environment is read out. A tmux that does not answer costs the windows alone.

A job's processes are found from where it starts:
  a build here           the pid task-spooler gives (tsp -p), and the conmon with BOSUN_JOB=b<id>
  a build on a backend   its scope there, bosun-b<id>.scope
  a session or a round   the shell of its window, watchbill:<label>, here or there, and the conmon with BOSUN_SESSION=<label>
  a job of bosun run     its caller's process here, and the conmon with BOSUN_JOB=s<id>; there, what has that name
  a session outside      its pid (outside.py, #179): the queues did not start it
and from there every process under them, and every process of a scope entered on the way (a build's cap, a window's own
scope), with what is under those: so a container's processes count, which podman starts under a conmon beside its command,
not under it. A process that is another job's is that job's alone.

CPU is in cores, from the CPU time used between two samples over the time between them, by that machine's own clock. A
process is its pid and its start, so a pid used again is another process. One that came in between counts whole; one that
ended is counted by what its parent was given of it, less what was counted before. One seen for the first time that
began before the last sample counts from now on.

A job's points are buckets of time, at most MOST however long it runs. The last SPAN seconds keep every sample; older
ones are joined two by two, and those two by two again, as room is needed, each a small share of the run and the oldest
the widest. A bucket has the CPU time used in it and the time it is of, and the highest memory. Where the time between
two samples is not known (the machine did not answer, the processes were not found, Bosun or the machine slept or
started again) the line has a gap, which no bucket is joined across but where that is too short to show and the room is
needed.
"""
import os
import re
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backends  # noqa: E402  how a backend is reached

SPAN = 300          # seconds in which every sample of a job is kept; older ones are joined
MOST = 100          # points kept of a job, however long it runs
WIDE = 288          # the units a job's pane draws its line in (app.js, CW), whatever its size on the screen: how long a gap shows
LAPSE = 45          # seconds between two samples, over which the time between them is not known
EVERY = 5           # seconds between two samples of this machine
EVERY_REMOTE = 10   # and of a backend: each is an ssh
RETRY = 60          # seconds before a backend that did not answer is asked again
TIMEOUT = 10        # seconds a sample may take
GONE = 60           # seconds a job may be missing from its queue, nothing saying that it ended, before that is taken to be so
SCRIPT = ''': bosun-load
p=${{BOSUN_PROC:-/proc}}
echo "hz $(getconf CLK_TCK)"; echo "page $(getconf PAGESIZE)"
read -r u _ < "$p/uptime" && echo "up $u"
cat "$p"/[0-9]*/stat 2>/dev/null
grep -sH '[.]scope' "$p"/[0-9]*/cgroup | sed 's|^.*/\\([0-9]*\\)/cgroup:|scope \\1 |'
timeout --foreground -s KILL 5 tmux list-panes -a -F 'pane #{{pane_pid}} #S:#W' 2>/dev/null
{env}:'''
NAMED = '''grep -aHszxF{names} "$p"/[0-9]*/environ | tr '\\0' '\\n' | sed 's|^.*/\\([0-9]*\\)/environ:|env \\1 |'
'''
NAME = re.compile(r'BOSUN_JOB=[sb][0-9]+|BOSUN_SESSION=[A-Za-z0-9._-]+')   # what may be asked for: plain words, no quoting


def script(wants):
    """The script for the jobs wanted; the words put in it are the names of NAME alone."""
    names = sorted({w['env'] for w in wants.values() if NAME.fullmatch(w.get('env') or '')})
    return SCRIPT.format(env=NAMED.format(names=''.join(f' -e {n}' for n in names)) if names else '')


def parse(out):
    """A machine's process table from what the script printed; None where it did not read one. A line it does not know,
    or that a command's name broke in two, is left out."""
    t = {'procs': {}, 'scopes': {}, 'panes': {}, 'env': {}}
    for line in (out or '').splitlines():
        word, _, rest = line.partition(' ')
        try:
            if word.isdigit():
                f = line[line.rindex(')') + 2:].split()   # the command's name in () may hold spaces
                t['procs'][int(word)] = {'name': line[line.index('(') + 1:line.rindex(')')], 'ppid': int(f[1]),
                                         'own': int(f[11]) + int(f[12]), 'kids': int(f[13]) + int(f[14]),
                                         'start': int(f[19]), 'pages': int(f[21])}
            elif word in ('hz', 'page', 'up'):
                t[word] = float(rest)
            elif word == 'scope':
                pid, _, path = rest.partition(' ')
                t['scopes'][int(pid)] = re.match(r'(.*\.scope)(?:/|$)', path.split(':', 2)[-1]).group(1)
            elif word == 'pane':
                pid, _, name = rest.partition(' ')
                t['panes'].setdefault(name, int(pid))
            elif word == 'env':
                pid, _, name = rest.partition(' ')
                t['env'].setdefault(name, set()).add(int(pid))
        except (ValueError, IndexError, AttributeError):
            continue
    return t if t.get('hz') and t.get('page') and t.get('up') and t['procs'] else None


def members(t, wants):
    """{job: the pids of its processes} of the jobs wanted ({job: where it starts}) in a machine's process table. A job
    none of whose processes is there has none."""
    procs, scopes, kids = t['procs'], t['scopes'], {}
    for pid, p in procs.items():
        kids.setdefault(p['ppid'], []).append(pid)

    def under(pids):
        out, todo = set(), [p for p in pids if p in procs]
        while todo:
            x = todo.pop()
            if x not in out:
                out.add(x)
                todo.extend(kids.get(x, ()))
        return out

    first, roots = {}, {}
    for job, w in wants.items():
        roots[job] = {w['pid']} if w.get('pid') else {t['panes'].get(w['window'])} if w.get('window') else set()
        roots[job] = {p for p in roots[job] if p in procs and p > 1}   # never init: everything is under it
        first[job] = under(roots[job])
    taken = {}   # a process of two trees is the nearer root's: a job that runs under another is its own
    for job in sorted(first, key=lambda j: len(first[j]), reverse=True):
        taken.update(dict.fromkeys(first[job], job))
    # Then what a job's unit or its name leads to, before any scope is followed: a build's conmon is in the scope of the
    # window it was queued from, and a window's own is everything there that is no other job's. A process may have both
    # names, as a build inherits the one of the session that queued it: BOSUN_JOB is the nearer.
    for job, w in sorted(wants.items(), key=lambda jw: (jw[1].get('env') or '').startswith('BOSUN_SESSION=')):
        found = {p for p, s in scopes.items() if p in procs and s.rsplit('/', 1)[-1] == w['unit']} if w.get('unit') else set()
        if w.get('env'):
            named = {p for p in t['env'].get(w['env'], ()) if p in procs}
            if 'pid' in w or w.get('window'):
                # a name is inherited far, by a server the job started too, under which others' work runs: here it is for
                # a container alone, and never one from before the job's own start
                since = min((procs[p]['start'] for p in roots[job]), default=float('inf'))
                named = {p for p in named if procs[p]['name'] == 'conmon' and procs[p]['start'] >= since}
            found |= named
        for p in under(found):
            taken.setdefault(p, job)
    out = {}
    for job, w in wants.items():
        got = {p for p, j in taken.items() if j == job}
        # a scope entered by one of its processes: its parent is in none, or in another. The scope the job was started in
        # (a terminal's, a service's) is not its own, but for a window's and a build's there.
        done = set() if w.get('window') or w.get('unit') else {scopes.get(p) for p in roots[job] or got}
        while True:
            new = {scopes[p] for p in got if p in scopes and scopes[p] != scopes.get(procs[p]['ppid'])} - done
            done |= new
            more = under(got | {p for p, s in scopes.items() if s in new})
            more = {p for p in more if taken.get(p, job) == job}
            if more == got:
                break
            got = more
        out[job] = got
    return out


def used(was, now, procs, up):
    """The clock ticks of CPU a job used between two samples: was and now its processes ({pid: as parse gives}), procs
    every process of the second, up when the first was taken, in ticks."""
    ended = {}   # what a parent was given of its children that ended, as far as it was counted before
    for pid, p in was.items():
        if pid in procs and procs[pid]['start'] == p['start']:
            continue
        a, seen = p['ppid'], {pid}
        while a in was and a not in seen and not (a in now and now[a]['start'] == was[a]['start']):
            seen.add(a)
            a = was[a]['ppid']
        ended[a] = ended.get(a, 0) + p['own'] + p['kids']
    n = 0
    for pid, p in now.items():
        b = was.get(pid)
        if b and b['start'] == p['start']:
            n += max(0, p['own'] - b['own']) + max(0, p['kids'] - b['kids'] - ended.get(pid, 0))
        elif p['start'] >= up:
            n += p['own'] + p['kids']
    return n


def read(host, text, proc=None):
    """What the script prints on a machine: here (host None), where proc is its process table, or over ssh. None where it
    does not answer in time."""
    argv = ['sh', '-c', text] if host is None else backends.SSH + [host, 'sh -c ' + backends.quote(text)]
    try:
        r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True,
                           errors='replace', timeout=TIMEOUT, env={**os.environ, 'BOSUN_PROC': proc} if proc else None)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


class Bucket:
    """The load of a job over a stretch of its run: one sample, from the one before it, or several joined."""
    __slots__ = ('start', 'end', 'used', 'secs', 'mem', 'gap')

    def __init__(self, start, end, used, secs, mem, gap=False):
        self.start, self.end = start, end
        self.used, self.secs = used, secs   # seconds of CPU, and the seconds they were used in, by the machine's own clock
        self.mem = mem        # bytes, the highest
        self.gap = gap        # whether the time before it is not known

    def joined(self, b):
        """This one and the next, b, as one."""
        return Bucket(self.start, b.end, self.used + b.used, self.secs + b.secs, max(self.mem, b.mem), self.gap)

    def kept(self):
        """What Bucket(*kept) makes again."""
        return [self.start, self.end, self.used, self.secs, self.mem, self.gap]


def compact(points, now):
    """Join the samples older than SPAN, in place, while there are more than MOST points: each time the two beside each
    other whose joining shows least in the line, which has the whole run across it. That is by how wide the two are, in
    the older half of the run for their age, so that the oldest grow to about twice the others; and, where a gap is
    between them, which is then lost, by how long it is on the line: one under a pixel costs next to nothing, one of two
    pixels more than any detail, so it goes only where such gaps and the last SPAN seconds take more than MOST points."""
    old, run = sum(b.end <= now - SPAN for b in points), max(1, now - points[0].start)

    def cost(i):
        a, b = points[i], points[i + 1]
        gap = (b.start - a.end) / run * WIDE if b.gap else 0
        return (b.end - a.start) / max(now - a.start, run / 2) + 0.02 * gap ** 4

    while len(points) > MOST and old > 1:
        i = min(range(old - 1), key=cost)
        points[i:i + 2] = [points[i].joined(points[i + 1])]
        old -= 1


class Loads:
    """The samples of every running job. wants, of each call: {job: {'host': None for this machine or user@host, 'run':
    what tells this run of the id from another, 'start': when it began, if that is known, and where its processes start: 'pid',
    'window', 'unit', 'env'}}. store: the database the load is kept in (#166), for which a run is its (start, label); a job
    whose start is not known is in memory alone. over(job): whether its queue says that a job missing from wants does not run;
    where nothing says so (the queue answered with nothing) it is kept GONE seconds more."""
    def __init__(self, read=read, changed=lambda: None, say=lambda s: print(s, file=sys.stderr), store=None, over=lambda job: True):
        self.read, self.changed, self.say, self.store, self.over = read, changed, say, store, over
        self.lock = threading.Lock()
        self.began = time.time()   # when Bosun started: nothing is known of a job before it, but what the database has
        # job -> {'run', 'late': when Bosun started, of a job that began before and is not known from its start, 'points': its
        # Buckets, 'last': the sample before, 'new': the samples and 'dirty': whether there is more to write, 'missing': since when}
        self.jobs = {}
        self.wants = None  # the jobs that run, as keep() was told last
        self.hosts = {}    # host -> {'next': when it may be asked, 'busy', 'lost'}

    def keep(self, wants, now=None):
        """Drop the samples of the jobs that ended, and of an id that is another job now; their lines go to the database."""
        now, gone = time.time() if now is None else now, False
        with self.lock:
            self.wants = wants
            for j, k in list(self.jobs.items()):
                if j in wants and wants[j]['run'] == k['run']:
                    k['missing'] = None
                    continue
                if j not in wants and not self.over(j):
                    k['missing'] = now if k['missing'] is None else k['missing']
                    if 0 <= now - k['missing'] < GONE:
                        continue
                self.end(j, k)
                del self.jobs[j]
                gone = True
        if gone:
            self.changed()

    def end(self, job, k):
        """Give the database the line of a job that ended, as it was sent last, and what was not written of it."""
        if k['points']:
            self.write(job, k, self.line(k), k['points'][-1].end)

    def write(self, job, k, *ended):
        if self.store and isinstance(k['run'], tuple) and k['run'][0] is not None:
            self.store.job(job, k['run'], k['late'], [b.kept() for b in k['points']], k['new'], *ended)
        k['new'], k['dirty'] = [], False

    def save(self):
        """Give the database what is new of each running job."""
        with self.lock:
            for job, k in self.jobs.items():
                if k['dirty'] and k['points']:
                    self.write(job, k)

    def adopt(self, kept):
        """Go on with what the database has, (job, run, late, buckets) each, the oldest first: the jobs that run still, and
        those that ended while Bosun was down, which the next keep() ends. Of a run sampled already, or ended and not written
        yet, as where the database could not be read before, the two are joined. All are written anew, as the database may be
        a new one."""
        with self.lock:
            for job, run, late, buckets in kept:
                was, k = self.jobs.get(job), self.job(run, late, buckets)
                ended = self.store.waiting(job, run) if self.store else None
                if was and was['run'] == run:
                    self.join(was, k)
                elif ended:
                    self.join(k, self.job(run, *ended))
                    self.end(job, k)
                elif was is None:
                    self.jobs[job] = k
                else:   # two runs of one id: the one that began first has ended
                    first = was['run'][0] is not None and was['run'][0] < run[0]
                    self.end(job, was if first else k)
                    if first:
                        self.jobs[job] = k
            for k in self.jobs.values():
                k['dirty'] = True

    @staticmethod
    def join(k, other):
        """Make k the whole of a run of which each has a part: the one that begins first, then, after a gap, what the other
        has from after it."""
        a, b = sorted((x for x in (k, other) if x['points']), key=lambda x: (x['points'][0].start, -x['points'][-1].end)) \
            if k['points'] and other['points'] else (k if k['points'] else other, None)
        points = list(a['points'])
        if b:
            new = [p for p in b['points'] if p.end > points[-1].end]
            if new:
                new[0] = Bucket(max(new[0].start, points[-1].end), *new[0].kept()[1:5], gap=True)
                points += new
        k['points'], k['late'] = points, a['late']
        if points:
            compact(points, points[-1].end)

    @staticmethod
    def job(run, late, buckets=()):
        return {'run': run, 'late': late, 'points': [Bucket(*b) for b in buckets], 'last': None, 'new': [], 'dirty': False, 'missing': None}

    def run_of(self, job):
        """The run of a job that is sampled; None where none is."""
        with self.lock:
            return self.jobs[job]['run'] if job in self.jobs else None

    def due(self, wants, now):
        """The machines to ask now, each marked as being asked: one that is still being asked is not asked again."""
        out = []
        with self.lock:
            for host in {w['host'] for w in wants.values()}:
                h = self.hosts.setdefault(host, {'next': 0, 'busy': False, 'lost': False})
                if not h['busy'] and now >= h['next']:
                    h['busy'] = True
                    out.append(host)
        return out

    def ask(self, host, wants):
        """Take one sample of a machine, for every job on it."""
        mine = {j: w for j, w in wants.items() if w['host'] == host}
        began, ok = time.time(), False
        try:
            t = parse(self.read(host, script(mine)))
            if t:
                ok = True
                self.add(t, mine, time.time())
        finally:
            with self.lock:
                if not ok:   # what its jobs do until it answers is not known
                    for j in mine:
                        if j in self.jobs:
                            self.jobs[j]['last'] = None
                h = self.hosts[host]
                lost, h['lost'] = h['lost'], not ok
                h['next'] = began + (RETRY if not ok else EVERY if host is None else EVERY_REMOTE)
                h['busy'] = False
        if not ok and not lost:   # once, until it answers again
            self.say(f'bosun web: load: {host or "this machine"} does not answer; its jobs show no new load until it does')
        self.changed()   # an answer that did not come is news too: what it had ages

    def add(self, t, wants, now):
        with self.lock:
            if self.wants is not None:   # an answer that came late: what has ended since is not begun again
                wants = {j: w for j, w in wants.items() if j in self.wants and self.wants[j]['run'] == w['run']}
            new = [j for j, w in wants.items() if j not in self.jobs or self.jobs[j]['run'] != w['run']]
        # a job that was taken to have ended, and runs, goes on with what is kept of it
        found = {j: self.store.find(j, wants[j]['run']) for j in new if self.store and wants[j].get('start') is not None}
        for job, pids in members(t, wants).items():
            procs = {p: t['procs'][p] for p in pids}
            with self.lock:
                k = self.jobs.get(job)
                if k is None or k['run'] != wants[job]['run']:
                    late = self.began if (wants[job].get('start') or self.began) < self.began else None
                    k = self.jobs[job] = self.job(wants[job]['run'], *(found.get(job) or (late,)))
                if not procs:   # not found: no figure, and the next one found begins anew
                    k['last'] = None
                    continue
                last, points, at = k['last'], k['points'], round(now, 1)
                mem = int(sum(p['pages'] for p in procs.values()) * t['page'])
                if last and 0 < t['up'] - last['up'] <= LAPSE:
                    n, secs = used(last['procs'], procs, t['procs'], last['up'] * t['hz']) / t['hz'], t['up'] - last['up']
                    points.append(Bucket(points[-1].end, at, n, secs, mem))
                else:
                    n, secs = 0, 0
                    points.append(Bucket(at, at, 0, 0, mem, gap=bool(points)))
                if self.store:
                    k['new'].append((at, round(n / secs, 3) if secs else None, mem))
                k['last'], k['dirty'] = {'up': t['up'], 'procs': procs}, True
                compact(points, now)

    def step(self, wants, now):
        """One pass: what ended is dropped, and each machine whose time it is is asked, in a thread of its own, so one
        that is slow or away holds up no other."""
        self.keep(wants, now)
        for host in self.due(wants, now):
            threading.Thread(target=self.ask, args=(host, wants), daemon=True).start()

    def series(self):
        """{job: the points of its run, [when, cores, bytes] each}, of each job that has one. A point's figures are those
        of the time from the point before to its own. The first after a gap has no cores: it is where the line begins
        again. A gap is [when, None, None], from that time to the next point; a job that began before Bosun, and of which the
        database has nothing from before, opens with one, from when Bosun started. So a bucket after a gap takes three
        entries, and a job at most three times MOST."""
        with self.lock:
            return {job: self.line(k) for job, k in self.jobs.items() if k['points']}

    @staticmethod
    def line(k):
        ps = []
        for i, b in enumerate(k['points']):
            if b.gap:
                ps.append([k['points'][i - 1].end, None, None])
            elif i == 0 and k['late'] is not None:
                ps.append([round(k['late'], 1), None, None])
            if (b.gap or i == 0) and b.end > b.start:
                ps.append([b.start, None, b.mem])
            ps.append([b.end, round(b.used / b.secs, 2) if b.secs else None, b.mem])
        return ps
