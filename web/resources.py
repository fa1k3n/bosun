#!/usr/bin/env python3
"""The resources of the build server: what each kind of job needs, what the host keeps back, the slots that fit, and
Claude's usage. The one place these rules are kept: the dashboard (server.py) imports it, and bosun runs it. Python's
standard library only; it asks no network.

The settings are in ~/.config/bosun/resources (BOSUN_CONFIG for the folder), key=value lines, so the script can read them;
a key that is missing takes its default:
  builds_memory_gb, builds_cores       a build's need (6, 4); its memory is also its cap, where bosun wraps it
  sessions_memory_gb, sessions_cores   a session's need (2, 1); its cores may be a fraction (0.5, 0.25), as a session
                                       waits on its model and its builds run in the builds queue
  plans_memory_gb, plans_cores         a planner round's need (2, 1); its cores may be a fraction too
  reserve_memory_gb, reserve_cores     what the host keeps back for itself (4, 1)
  builds_slots, sessions_slots, plans_slots
                                       a queue's slots set by hand; empty, the slots are what fits
  claude_budget_5h, claude_budget_7d   tokens: Claude's budget, where Claude Code does not say the plan's own usage
  warn_load_pct                        a warning when the 5-minute load is over this per cent of the cores (90)
  warn_available_pct                   a warning when memory available is under this per cent of the total (15);
                                       red under 5 %
  warn_swapin_per_s                    a warning when pages are swapped back in faster than this, pages a second,
                                       over each of the last two samples, so that one spike does not warn (100)
  warn_claude_pct                      a warning when the 5-hour window or the week is over this per cent (80)
  warn_wait_min                        a warning when a job has waited longer than this for a slot, minutes (30)
  long_per_person, long_total          the pool of long-running jobs (#143): how many each person may run at once (1),
                                       and how many may run at once in all (4); 0 closes it
  long_memory_gb                       the memory cap of each long-running job, with no swap (2)

A warning only shows: it starts and stops nothing. It is yellow over its threshold, and red at or past 100 % (the
load at or over the cores, memory under 5 % available, Claude's limit reached). The amount of swap in use does not warn:
on zram it holds idle pages, harmless where they sit; what slows the host is pages swapped back in because they are
needed now (pswpin of /proc/vmstat).

This machine's own (#189), its slots, what it keeps back and its warnings (the load, the memory available, the
swapping), are its backend's: the first backend of ~/.config/bosun/backends that is this machine, where it sets them
(<name>.sessions, .builds, .plans, .reserve_memory_gb, .reserve_cores, .warn_load_pct, .warn_available_pct,
.warn_swapin_per_s; backends.py). read() takes them over the keys of this file that held them before, which stay this
machine's where its backend has none, so that an install of before keeps working; a change of one through bosun backend
moves it there. The rest of this file is of the whole Bosun.

A key the file has that is not one of these, as warn_memory_pct and warn_swap_gb of before, or the First Mate's
interval (#143), is ignored.

What fits: each queue has one slot, or its count set by hand; then a slot more is given to each queue in turn (builds,
sessions, plans) while every slot's need still fits in the host less its reserve, in memory and in cores. A queue is
never left with none, but the sessions queue by the sessions running outside the queues (#66): what they use is taken
from the host first, and where the slots no longer fit beside them, sessions give theirs up; a count set by hand
only where the cores no longer fit.

A session outside counts by what it uses (#150), not by a session's need: the resident memory of its tree, and the
cores its tree uses now, the CPU time it added between two reads of the process table (outside.py's sample); a
suspended one its memory alone. Each one's cores are rounded to whole cores, half up, and their memory together to
whole GiB: a Claude session waits on its model nearly all its time, and uses a few per cent of a core and a few hundred
MiB, a quarter of a core while it streams an answer; counted as it is, idle sessions would knock off a slot that their
use does not take, on a host whose slots fill its cores exactly (4 + 1 + 1 + 1 of 7 by default), and a sample of one
second would flap the slots from pass to pass. Half a core or more of one session is a core: a session that builds on
its own lowers the slots by what it uses. Where the slots were past the host with none outside already (the one slot
each on a small host, a count set by hand), the sessions give up a slot only for what the sessions outside use past
that.

Run as a program:
  resources.py slots                 the slots of each queue, "<queue> <n>" a line, from this host's memory and cores,
                                     less what the sessions outside the queues hold (outside.py)
  resources.py room <running>        exit 0 where a session of the queue may start, <running> sessions of the queue
                                     running with it; else 1, and why: what the sessions outside hold
  resources.py why                   for people: a line for each queue that has fewer slots than with none outside,
                                     and what the sessions outside hold; nothing where none has
  resources.py get <key>             a setting, its default where it is not set (empty for none)
  resources.py check <key> <value>   exit 0 where the value is good for the key; else 1, and why
  resources.py statusline <file>     a status line command for Claude Code: it reads the status line's input on
                                     standard input, keeps of it only rate_limits (the plan's usage of the 5-hour and
                                     7-day windows and when they reset), in <file>, and prints a short line
  resources.py written <file>        exit 0 where a status line has written <file>: its time and a window; else 1
  resources.py unwritten <file> <now> [<none since>]
                                     where no status line has written <file> for a day (with none, a day from <none
                                     since>), what to put in Claude Code's settings; else nothing (#188)
"""
import hmac
import json
import math
import os
import sys
import time

# Its folder is where backends.py and outside.py are, imported where they are needed: added to the path once, as the
# server reads the settings for each state it builds
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

QUEUES = ('builds', 'sessions', 'plans')
GIB = 2 ** 30
MAX_SLOTS = 16
# key: (default, least allowed, empty allowed)
KEYS = {
    'builds_memory_gb': (6, 1, False), 'builds_cores': (4, 1, False),
    'sessions_memory_gb': (2, 1, False), 'sessions_cores': (1, 1, False),
    'plans_memory_gb': (2, 1, False), 'plans_cores': (1, 1, False),
    'reserve_memory_gb': (4, 0, False), 'reserve_cores': (1, 0, False),
    'builds_slots': (None, 0, True), 'sessions_slots': (None, 0, True), 'plans_slots': (None, 0, True),
    'claude_budget_5h': (None, 1, True), 'claude_budget_7d': (None, 1, True),
    'warn_load_pct': (90, 1, False), 'warn_available_pct': (15, 1, False), 'warn_swapin_per_s': (100, 0, False),
    'warn_claude_pct': (80, 1, False), 'warn_wait_min': (30, 1, False),
    'long_per_person': (1, 0, False), 'long_total': (4, 0, False), 'long_memory_gb': (2, 1, False),
}
MOST = {'warn_available_pct': 100}   # a key's most allowed, where it has one
FRACTION = ('sessions_cores', 'plans_cores')   # keys that may be a fraction, greater than 0 (#150); the others are whole
EPS = 1e-9   # the slack of a sum of fractions
UNIT = {}   # the unit a refusal names with the range, where it has one
RED_AVAILABLE_PCT = 5
WINDOWS = ('five_hour', 'seven_day')
STALE_S = 3600        # Claude's use read longer ago than this is no longer of now: the page shows it grey, with its time
UNWRITTEN_S = 86400   # no status line has written it for this long: what to set is said (#188)
STATUS_LINE = '"statusLine": {"type": "command", "command": "bosun statusline"}'


def config_dir():
    return os.environ.get('BOSUN_CONFIG') or os.path.expanduser('~/.config/bosun')


def path():
    return os.path.join(config_dir(), 'resources')


def value(key, raw):
    """A setting's value, or ValueError: a whole number, at least its least, a slot count at most MAX_SLOTS;
    empty is None where the key allows it. sessions_cores and plans_cores may be a fraction greater than 0: a whole one is
    kept whole, so it is written and said as before (1, not 1.0)."""
    _, least, may_be_empty = KEYS[key]
    raw = str(raw).strip() if raw is not None else ''
    if raw == '':
        if may_be_empty:
            return None
        raise ValueError(f'{key} needs a value')
    if key in FRACTION:
        try:
            x = float(raw)
        except ValueError:
            raise ValueError(f'{key}: a number') from None
        if not math.isfinite(x):
            raise ValueError(f'{key}: a number') from None
        if x <= 0:
            raise ValueError(f'{key}: {raw} is out of range ({span(key)})')
        return int(x) if x == int(x) else x
    try:
        n = int(raw)
    except ValueError:
        raise ValueError(f'{key}: a whole number') from None
    most = MAX_SLOTS if key.endswith('_slots') else MOST.get(key)
    if n < least or (most is not None and n > most):
        raise ValueError(f'{key}: {n} is out of range ({span(key)})')
    return n


def span(key):
    """The range of a key's values, in words: "2 to 30 minutes", or "at least 1" where it has no most."""
    if key in FRACTION:
        return 'greater than 0'
    least = KEYS[key][1]
    most = MAX_SLOTS if key.endswith('_slots') else MOST.get(key)
    return f'{least} to {most}{UNIT.get(key, "")}' if most is not None else f'at least {least}'


def refusal(key, raw):
    """Why a value is refused for a key, its range named; None where it is good."""
    try:
        value(key, raw)
    except ValueError as e:
        return str(e) if 'out of range' in str(e) else f'{e} ({span(key)})'
    return None


def parse(text):
    """The settings of the file's text, over the defaults. A line that is not a known key with a good value is left out."""
    c = {k: d for k, (d, _, _) in KEYS.items()}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, _, v = line.partition('=')
        k = k.strip()
        if k in KEYS:
            try:
                c[k] = value(k, v)
            except ValueError:
                pass
    return c


def read_file(p=None):
    """The settings of the resources file alone, as the page's settings change it."""
    try:
        with open(p or path(), encoding='utf-8') as f:
            return parse(f.read())
    except OSError:
        return parse('')


# A key of this machine's backend (#189), and the key of this file that held it before
MACHINE = {'sessions': 'sessions_slots', 'builds': 'builds_slots', 'plans': 'plans_slots',
           'reserve_memory_gb': 'reserve_memory_gb', 'reserve_cores': 'reserve_cores', 'warn_load_pct': 'warn_load_pct',
           'warn_available_pct': 'warn_available_pct', 'warn_swapin_per_s': 'warn_swapin_per_s'}


def this_machine(c):
    """The settings with this machine's own over them, as its backend sets them (backends.py, beside this file); where
    it sets none, or there is no file of backends, they are as they were."""
    import backends
    raw = (backends.home_entry() or (None, {}))[1]
    out = dict(c)
    for k, old in MACHINE.items():
        try:
            if k in raw:
                out[old] = value(old, raw[k])
        except ValueError:
            pass
    return out


def read(p=None):
    """The settings: the resources file's, with this machine's own as its backend sets them."""
    return this_machine(read_file(p))


def change(c, new):
    """The settings with the changes of new, or the reason they are refused: (settings, None) or (None, reason)."""
    out = dict(c)
    for k, v in new.items():
        if k not in KEYS:
            return None, f'no setting {k}'
        try:
            out[k] = value(k, v)
        except ValueError as e:
            return None, str(e)
    return out, None


def write(p, c):
    """The settings into the file, whole: written beside it and moved over it, so a reader never sees half."""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    lines = ['# bosun: what each kind of job needs, what the host keeps back, the slots, Claude\'s budget, the warnings.',
             '# Written by the settings of bosun web; see web/resources.py for each key. Empty: the default or none.']
    lines += [f'{k}={"" if c.get(k) is None else c[k]}' for k in KEYS]
    tmp = p + '.new'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    os.replace(tmp, p)


# ---- slots ----

def whole(x):
    """A use rounded to a whole unit, half up (0.5 is 1, 0.49 none)."""
    return int(math.floor(x + 0.5 + EPS))


def held_whole(held):
    """What the sessions outside hold together, as fits counts it: (whole GiB, whole cores). The memory is their sum,
    rounded half up; the cores are each session's, rounded half up, then added: a session counts a core only where it
    uses half of one on its own, so sessions that stream an answer at a quarter of a core each do not, together, flap
    the slots from one second's sample to the next."""
    return whole(sum(m for m, _ in held)), sum(whole(k) for _, k in held)


def fits(c, mem_total, cores, held=()):
    """The slots of each queue: those set by hand, and for the others what fits the host (see the rule above).
    held: what the sessions outside the queues use, (memory GiB, cores) each (outside.py's held), taken from the host
    first, rounded to whole GiB and whole cores (held_whole): so idle ones take nothing. Where the slots no longer fit
    beside them, the sessions queue gives its up, down to none; a count set by hand only where the cores no longer fit,
    as a count set by hand holds over the memory. Where the slots were past the host with none outside already (the one
    slot each on a small host, a count set by hand), they give up only for what the sessions outside use past that."""
    hm, hc = held_whole(held)
    mem0 = mem_total / GIB - c['reserve_memory_gb']
    cpu0 = cores - c['reserve_cores']
    mem, cpu = mem0 - hm, cpu0 - hc
    need = {q: (c[f'{q}_memory_gb'], c[f'{q}_cores']) for q in QUEUES}
    n = {q: c[f'{q}_slots'] if c[f'{q}_slots'] is not None else 1 for q in QUEUES}
    free = [q for q in QUEUES if c[f'{q}_slots'] is None]
    n.update({q: max(1, n[q]) for q in free})

    def used():
        return (sum(n[q] * need[q][0] for q in QUEUES), sum(n[q] * need[q][1] for q in QUEUES))
    over = (max(0, used()[0] - mem0), max(0, used()[1] - cpu0))   # the one slot each past the host, none outside
    grew = True
    while grew:
        grew = False
        for q in free:
            m, k = used()
            if m + need[q][0] <= mem + EPS and k + need[q][1] <= cpu + EPS and n[q] < MAX_SLOTS:
                n[q] += 1
                grew = True
    by_memory = 'sessions' in free   # a count set by hand gives up slots for the cores used alone, as before #150
    while n['sessions'] > 0 and ((by_memory and used()[0] > mem + over[0] + EPS) or used()[1] > cpu + over[1] + EPS):
        n['sessions'] -= 1
    return n


def tsp_slots(c, mem_total, cores, held=()):
    """The slots the watcher sets with tsp -S: what fits, but a sessions queue the sessions outside left with none
    keeps one, as task-spooler needs one; its job waits for room before it starts (room)."""
    n = fits(c, mem_total, cores, held)
    if held and n['sessions'] < 1 <= fits(c, mem_total, cores)['sessions']:
        n['sessions'] = 1
    return n


def room(running, c, mem_total, cores, held=()):
    """Whether a session of the queue may start, with running sessions of the queue running (itself among them): the
    sessions' slots that fit beside the sessions outside, at least as many as run."""
    return running <= fits(c, mem_total, cores, held)['sessions']


def host():
    """This host's memory (bytes) and cores."""
    mem = 0
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                if line.startswith('MemTotal:'):
                    mem = int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return mem, os.cpu_count() or 1


# ---- web.env: the token, and who the owners are (access.py) ----

def read_env(text, name):
    """A setting of web.env's text (KEY=value lines, as systemd's EnvironmentFile), or None."""
    out = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith(name + '='):
            v = line.split('=', 1)[1].strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'':
                v = v[1:-1]
            out = v or None
    return out


def read_token(text):
    """BOSUN_WEB_TOKEN of web.env's text, or None."""
    return read_env(text, 'BOSUN_WEB_TOKEN')


def web_env(*names):
    """Settings of ~/.config/bosun/web.env, read each time (a change needs no restart). The environment's count only where
    there is no file: systemd gave the server the file as it was at its start, and what is taken out of it is to end."""
    try:
        with open(os.path.join(config_dir(), 'web.env'), encoding='utf-8') as f:
            text = f.read()
    except FileNotFoundError:
        return tuple(os.environ.get(n) or None for n in names)
    except (OSError, ValueError):
        return (None,) * len(names)
    return tuple(read_env(text, n) for n in names)


def token():
    """The token of ~/.config/bosun/web.env, read each time (a change needs no restart), else the environment's."""
    try:
        with open(os.path.join(config_dir(), 'web.env'), encoding='utf-8') as f:
            t = read_token(f.read())
        if t:
            return t
    except OSError:
        pass
    return os.environ.get('BOSUN_WEB_TOKEN') or None


def token_ok(given, expected):
    """True only when a token is set and the one given is the same, compared in constant time."""
    if not expected or not isinstance(given, str):
        return False
    return hmac.compare_digest(given.encode(), expected.encode())


# ---- Claude ----

def from_status(text, now):
    """Of a status line's input, only rate_limits: each window's used_percentage and resets_at, and when it was read.
    None where it has none (Claude Code gives it after the session's first answer, to a plan's subscriber)."""
    try:
        d = json.loads(text)
    except ValueError:
        return None
    rl = d.get('rate_limits') if isinstance(d, dict) else None
    del d
    if not isinstance(rl, dict):
        return None
    out = {'t': now}
    for w in WINDOWS:
        x = rl.get(w)
        if isinstance(x, dict) and isinstance(x.get('used_percentage'), (int, float)):
            r = x.get('resets_at')
            out[w] = {'used_percentage': x['used_percentage'], 'resets_at': r if isinstance(r, (int, float)) else None}
    return out if len(out) > 1 else None


def status_line(kept):
    if not kept:
        return ''
    names = {'five_hour': '5h', 'seven_day': '7d'}
    return 'Claude ' + ' · '.join(f'{names[w]} {kept[w]["used_percentage"]:g}%' for w in WINDOWS if w in kept)


def limits(kept, now):
    """Each window as the page shows it: the per cent used, when it resets, when it was read; a window that has reset
    since it was read has a use no longer known. Read over an hour ago it is stale (#188): of then, not of now."""
    if not kept:
        return None
    out = {}
    for w in WINDOWS:
        x = kept.get(w)
        if not x:
            continue
        reset = x['resets_at'] is not None and x['resets_at'] <= now
        out[w] = {'used': None if reset else x['used_percentage'], 'resets_at': x['resets_at'], 'as_of': kept['t'],
                  'reset': reset, 'stale': now - kept['t'] > STALE_S}
    return out or None


def written_at(kept):
    """When a status line wrote what is kept, where it holds its time and a window; else None, a file of no use."""
    t = kept.get('t') if isinstance(kept, dict) else None
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not any(isinstance(kept.get(w), dict) for w in WINDOWS):
        return None
    return t


def unwritten(kept, now, none_since=None):
    """Where no status line has written Claude's use for a day, what to set, else None (#188). Kept, the day counts
    from when it was written; with none (or a file of no use), from none_since, when the watcher first found none."""
    t = written_at(kept)
    if t is not None:
        if now - t <= UNWRITTEN_S:
            return None
        when = 'since ' + time.strftime('%Y-%m-%d %H:%M', time.localtime(t))
    elif none_since is not None and now - none_since > UNWRITTEN_S:
        when = 'for a day'
    else:
        return None
    return (f"Claude: no status line has written its use {when}; to have it, put {STATUS_LINE} in your Claude Code "
            "settings (~/.claude/settings.json)")


def read_limits(p):
    try:
        with open(p, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def budget_share(tokens, budget):
    return round(tokens / budget * 100, 1) if budget else None


# ---- warnings: a resource over its threshold; they only show ----

def warning(share, limit, text):
    """A share (per cent) over its limit: red ("over") at or past 100, yellow ("warn") over the limit, else None."""
    if share is None or (share <= limit and share < 100):
        return None
    return {'level': 'over' if share >= 100 else 'warn', 'text': text}


def worst(*ws):
    """The warnings of one resource as one: red where one is red, their texts a line each."""
    ws = [w for w in ws if w]
    if not ws:
        return None
    return {'level': 'over' if any(w['level'] == 'over' for w in ws) else 'warn', 'text': '\n'.join(w['text'] for w in ws)}


def warn_cores(load5, cores, c):
    """The host's cores, by the 5-minute load against them."""
    if load5 is None or not cores:
        return None
    share = load5 / cores * 100
    return warning(share, c['warn_load_pct'], f'The 5-minute load {load5:.2f} is {share:.0f} % of the {cores} cores, '
                                              f'over {c["warn_load_pct"]} %.')


def swapin_rate(a, b):
    """Pages swapped in a second between two samples, from their pswpin; None where one has none (a sample of before
    it was kept), no time passed, or the counter went back (the host restarted)."""
    x, y = a.get('pswpin'), b.get('pswpin')
    if x is None or y is None or b['t'] <= a['t'] or y < x:
        return None
    return (y - x) / (b['t'] - a['t'])


def swapin_rates(samples):
    """The swap-in rate between each sample and the next, oldest first."""
    return [swapin_rate(a, b) for a, b in zip(samples, samples[1:])]


def warn_memory(available, total, rates, c):
    """The host's memory: available against the total, and pages swapped in, over each of the last two rates."""
    mem = None
    if available is not None and total:
        share = available / total * 100
        red = share < RED_AVAILABLE_PCT
        if red or share < c['warn_available_pct']:
            mem = {'level': 'over' if red else 'warn',
                   'text': f'Memory available is {available / GIB:.1f} GiB, {share:.0f} % of {total / GIB:.1f} GiB, '
                           f'under {RED_AVAILABLE_PCT if red else c["warn_available_pct"]} %.'}
    swap = None
    last = list(rates)[-2:]
    if len(last) == 2 and all(r is not None and r > c['warn_swapin_per_s'] for r in last):
        swap = {'level': 'warn', 'text': f'Pages are swapped in at {last[-1]:.0f} pages a second, over '
                                         f'{c["warn_swapin_per_s"]} for the last two samples.'}
    return worst(mem, swap)


def warn_claude(claude, c):
    """Claude: the 5-hour window or the week, each its per cent used; and no status line that has written it for a day.
    A stale window's per cent is of then, not of now, and does not warn (#188)."""
    out = [{'level': 'warn', 'text': claude['unwritten']}] if claude.get('unwritten') else []
    for w, name in (('five_hour', '5 hours'), ('seven_day', '7 days')):
        x = claude.get(w) or {}
        used = x.get('used')
        if used is not None and not x.get('stale'):
            out.append(warning(used, c['warn_claude_pct'], f'Claude: {name} at {used:.0f} %, over '
                                                           f'{c["warn_claude_pct"]} %'
                                                           + (', the limit reached.' if used >= 100 else '.')))
    return worst(*out)


def warn_queue(waiters, c, now):
    """A queue: a job waiting for a slot longer than warn_wait_min, from when it was queued; the longest is named."""
    limit = c['warn_wait_min'] * 60
    late = sorted((j for j in waiters if j.get('enqueued') is not None and now - j['enqueued'] > limit),
                  key=lambda j: j['enqueued'])
    if not late:
        return None
    waited = int(now - late[0]['enqueued']) // 60
    h, m = divmod(waited, 60)
    more = f' ({len(late)} jobs are over it)' if len(late) > 1 else ''
    return {'level': 'warn', 'text': f'{late[0]["label"]} has waited {f"{h}h{m:02d}m" if h else f"{m}m"} for a slot, '
                                     f'over {c["warn_wait_min"]} minutes{more}.'}


# ---- a job's box ----

def fill(start, median, now):
    """How full a running job's box is: its time run against its median, 0 to 1, and whether it is past its median."""
    if start is None or not median:
        return None, False
    f = max(0.0, (now - start) / median)
    return (1.0, True) if f > 1 else (round(f, 3), False)


def holding(held):
    """What the sessions outside hold, in words: "2 sessions outside the queues hold 3 cores and 0.4 GiB"; the cores as
    fits counts them, whole, the memory as they use it."""
    n, k = len(held), held_whole(held)[1]
    return (f'{n} session{"" if n == 1 else "s"} outside the queues hold{"s" if n == 1 else ""} '
            f'{k} core{"" if k == 1 else "s"} and {sum(m for m, _ in held):.1f} GiB')


def fewer(c, mem_total, cores, held):
    """Why a queue has fewer slots than it would have with none outside: a line each such queue, none where none has."""
    now, none = fits(c, mem_total, cores, held), fits(c, mem_total, cores)
    return [f'{q}: {now[q]} slot{"" if now[q] == 1 else "s"}, not {none[q]}: {holding(held)}'
            for q in QUEUES if now[q] < none[q]]


def no_room(c, mem_total, cores, held):
    """Why a session of the queue has no room, in words: what the sessions outside hold, where they cost the sessions
    queue a slot; else that its slots are taken."""
    if fits(c, mem_total, cores, held)['sessions'] < fits(c, mem_total, cores)['sessions']:
        return holding(held)
    n = fits(c, mem_total, cores, held)['sessions']
    return f'its {n} session slot{"" if n == 1 else "s"} {"is" if n == 1 else "are"} taken'


def outside_held(c=None):
    """What the sessions outside the queues use now, (memory GiB, cores) each (outside.py, beside this file): the process
    table is read twice, outside.SAMPLE seconds apart, where one runs outside (outside.sample). Where they cannot be
    read, none is held, and that is said: a fault there never holds a queue."""
    try:
        import outside
        return outside.held(*outside.sample())
    except Exception as e:   # noqa: BLE001
        print(f'resources.py: the sessions outside the queues could not be read: {type(e).__name__}: {e}', file=sys.stderr)
        return []


def main(argv):
    if argv[:1] == ['slots']:
        mem, cores = host()
        c = read()
        for q, n in tsp_slots(c, mem, cores, outside_held(c)).items():
            print(q, n)
        return 0
    if len(argv) == 2 and argv[0] == 'room' and argv[1].isdigit():
        mem, cores = host()
        c = read()
        h = outside_held(c)
        if room(int(argv[1]), c, mem, cores, h):
            return 0
        print(f'the host has no room for another session: {no_room(c, mem, cores, h)}')
        return 1
    if argv == ['why']:
        mem, cores = host()
        c = read()
        for line in fewer(c, mem, cores, outside_held(c)):
            print(line)
        return 0
    if len(argv) == 2 and argv[0] == 'get' and argv[1] in KEYS:
        v = read()[argv[1]]
        print('' if v is None else v)
        return 0
    if len(argv) == 3 and argv[0] == 'check' and argv[1] in KEYS:
        why = refusal(argv[1], argv[2])
        if why:
            print(why)
            return 1
        return 0
    if len(argv) == 2 and argv[0] == 'statusline':
        kept = from_status(sys.stdin.read(), int(time.time()))
        if kept:
            try:
                os.makedirs(os.path.dirname(argv[1]) or '.', exist_ok=True)
                tmp = argv[1] + '.new'
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(kept, f)
                os.replace(tmp, argv[1])
            except OSError:
                pass
        print(status_line(kept))
        return 0
    if len(argv) == 2 and argv[0] == 'written':
        return 0 if written_at(read_limits(argv[1])) is not None else 1
    if len(argv) in (3, 4) and argv[0] == 'unwritten' and argv[2].isdigit():
        since = argv[3] if len(argv) == 4 and argv[3].isdigit() else None
        why = unwritten(read_limits(argv[1]), int(argv[2]), since and int(since))
        if why:
            print(why)
        return 0
    print('resources.py slots | room <running> | why | get <key> | check <key> <value> | statusline <file> | '
          'written <file> | unwritten <file> <now> [<none since>]', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
