#!/usr/bin/env python3
"""The resources of the build server: what each kind of job needs, what the host keeps back, the slots that fit, and
Claude's usage. The one place these rules are kept: the dashboard (server.py) imports it, and wbq runs it. Python's
standard library only; it asks no network.

The settings are in ~/.config/wbq/resources (WBQ_CONFIG for the folder), key=value lines, so the script can read them;
a key that is missing takes its default:
  builds_memory_gb, builds_cores       a build's need (6, 4); its memory is also its cap, where wbq wraps it
  sessions_memory_gb, sessions_cores   a session's need (2, 1)
  plans_memory_gb, plans_cores         a planner round's need (2, 1)
  reserve_memory_gb, reserve_cores     what the host keeps back for itself (4, 1)
  builds_slots, sessions_slots, plans_slots
                                       a queue's slots set by hand; empty, the slots are what fits
  claude_budget_5h, claude_budget_7d   tokens: Claude's budget, where Claude Code does not say the plan's own usage
  warn_load_pct                        a warning when the 5-minute load is over this per cent of the cores (90)
  warn_memory_pct, warn_swap_gb        a warning when memory used is over this per cent (85), or swap over this (1)
  warn_claude_pct                      a warning when the 5-hour window or the week is over this per cent (80)
  warn_wait_min                        a warning when a job has waited longer than this for a slot, minutes (30)

A warning only shows: it starts and stops nothing. It is yellow over its threshold, and red at or past 100 % (the
load at or over the cores, memory full, Claude's limit reached).

What fits: each queue has one slot, or its count set by hand; then a slot more is given to each queue in turn (builds,
sessions, plans) while every slot's need still fits in the host less its reserve, in memory and in cores. A queue is
never left with none.

Run as a program:
  resources.py slots                 the slots of each queue, "<queue> <n>" a line, from this host's memory and cores
  resources.py get <key>             a setting, its default where it is not set (empty for none)
  resources.py statusline <file>     a status line command for Claude Code: it reads the status line's input on
                                     standard input, keeps of it only rate_limits (the plan's usage of the 5-hour and
                                     7-day windows and when they reset), in <file>, and prints a short line
"""
import hmac
import json
import os
import sys
import time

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
    'warn_load_pct': (90, 1, False), 'warn_memory_pct': (85, 1, False), 'warn_swap_gb': (1, 0, False),
    'warn_claude_pct': (80, 1, False), 'warn_wait_min': (30, 1, False),
}
WINDOWS = ('five_hour', 'seven_day')


def config_dir():
    return os.environ.get('WBQ_CONFIG') or os.path.expanduser('~/.config/wbq')


def path():
    return os.path.join(config_dir(), 'resources')


def value(key, raw):
    """A setting's value, or ValueError: a whole number, at least its least, a slot count at most MAX_SLOTS;
    empty is None where the key allows it."""
    _, least, may_be_empty = KEYS[key]
    raw = str(raw).strip() if raw is not None else ''
    if raw == '':
        if may_be_empty:
            return None
        raise ValueError(f'{key} needs a value')
    try:
        n = int(raw)
    except ValueError:
        raise ValueError(f'{key}: a whole number') from None
    if n < least or (key.endswith('_slots') and n > MAX_SLOTS):
        raise ValueError(f'{key}: {n} is out of range')
    return n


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


def read(p=None):
    try:
        with open(p or path(), encoding='utf-8') as f:
            return parse(f.read())
    except OSError:
        return parse('')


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
    lines = ['# wbq: what each kind of job needs, what the host keeps back, the slots, Claude\'s budget, the warnings.',
             '# Written by the settings of wbq web; see web/resources.py for each key. Empty: the default or none.']
    lines += [f'{k}={"" if c.get(k) is None else c[k]}' for k in KEYS]
    tmp = p + '.new'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    os.replace(tmp, p)


# ---- slots ----

def fits(c, mem_total, cores):
    """The slots of each queue: those set by hand, and for the others what fits the host (see the rule above)."""
    mem = mem_total / GIB - c['reserve_memory_gb']
    cpu = cores - c['reserve_cores']
    need = {q: (c[f'{q}_memory_gb'], c[f'{q}_cores']) for q in QUEUES}
    n = {q: c[f'{q}_slots'] if c[f'{q}_slots'] is not None else 1 for q in QUEUES}
    free = [q for q in QUEUES if c[f'{q}_slots'] is None]
    n.update({q: max(1, n[q]) for q in free})

    def used():
        return (sum(n[q] * need[q][0] for q in QUEUES), sum(n[q] * need[q][1] for q in QUEUES))
    grew = True
    while grew:
        grew = False
        for q in free:
            m, k = used()
            if m + need[q][0] <= mem and k + need[q][1] <= cpu and n[q] < MAX_SLOTS:
                n[q] += 1
                grew = True
    return n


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


# ---- the settings' token ----

def read_token(text):
    """WBQ_WEB_TOKEN of web.env's text (KEY=value lines, as systemd's EnvironmentFile), or None."""
    tok = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('WBQ_WEB_TOKEN='):
            v = line.split('=', 1)[1].strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'':
                v = v[1:-1]
            tok = v or None
    return tok


def token():
    """The token of ~/.config/wbq/web.env, read each time (a change needs no restart), else the environment's."""
    try:
        with open(os.path.join(config_dir(), 'web.env'), encoding='utf-8') as f:
            t = read_token(f.read())
        if t:
            return t
    except OSError:
        pass
    return os.environ.get('WBQ_WEB_TOKEN') or None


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
    since it was read has a use no longer known."""
    if not kept:
        return None
    out = {}
    for w in WINDOWS:
        x = kept.get(w)
        if not x:
            continue
        reset = x['resets_at'] is not None and x['resets_at'] <= now
        out[w] = {'used': None if reset else x['used_percentage'], 'resets_at': x['resets_at'], 'as_of': kept['t'],
                  'reset': reset}
    return out or None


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


def warn_memory(used, total, swap_used, c):
    """The host's memory: used against the total, and swap in use."""
    mem = None
    if used is not None and total:
        share = used / total * 100
        mem = warning(share, c['warn_memory_pct'], f'Memory used is {used / GIB:.1f} GiB, {share:.0f} % of '
                                                   f'{total / GIB:.1f} GiB, over {c["warn_memory_pct"]} %.')
    swap = None
    if swap_used is not None and swap_used > c['warn_swap_gb'] * GIB:
        swap = {'level': 'warn', 'text': f'Swap in use is {swap_used / GIB:.1f} GiB, over {c["warn_swap_gb"]} GiB.'}
    return worst(mem, swap)


def warn_claude(claude, c):
    """Claude: the 5-hour window or the week, each its per cent used."""
    out = []
    for w, name in (('five_hour', '5 hours'), ('seven_day', '7 days')):
        used = (claude.get(w) or {}).get('used')
        if used is not None:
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


def main(argv):
    if argv[:1] == ['slots']:
        mem, cores = host()
        for q, n in fits(read(), mem, cores).items():
            print(q, n)
        return 0
    if len(argv) == 2 and argv[0] == 'get' and argv[1] in KEYS:
        v = read()[argv[1]]
        print('' if v is None else v)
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
    print('resources.py slots | get <key> | statusline <file>', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
