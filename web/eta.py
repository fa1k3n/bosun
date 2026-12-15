#!/usr/bin/env python3
"""The ETA of the sessions queue: the one place its rule is kept. The dashboard (server.py) imports it, and bosun runs it
for its ETA column and the medians of bosun -v. It changes nothing and asks no network. Python's standard library only.

The rule. A session runs from its "started as" line to its "finished" line in the watcher's log; one under 5 minutes
did no work and is left out. A piece is sized by the first of BOSUN_SIZES among its issue's labels, else "other"; a label
with under 3 sessions takes the median of all, and with no history at all 2 hours. A running session ends at its
median; a queued one takes the slot that is free first; a blocked piece assigned to the bot follows its blockers, the
earliest ready first, and a piece whose blockers have no ETA has none.

An outside `wb start <role>` (#109) takes the median of that role's earlier runs the watcher saw, from its "ended" lines
of the log (outside.py), and has no ETA under 3 of them.

Run as a program, it reads bosun's lines on standard input, one fact a line:
  N <now> <slots>                     the time (epoch) and the sessions queue's slots
  L <issue> <state> <bot> <labels...> a line of the watcher's issues file
  H <time> <name>: <text>             a line of the watcher's log
  J <state> <label> <seconds>         a running or queued session, with the time it has run
  B issue-<n> <blockers...>           a blocked piece, not queued or running, and the issues it waits for
and writes "E <label> <eta>" for each running or queued session, "W <label> <blockers> <eta>" for each blocked piece
assigned to the bot, and "M <medians>".
"""
import locale
import re
import sys
import time
from datetime import datetime

NONE_YET = 7200   # the length taken with no history at all
SHORT = 300       # a session shorter than this did no work
FEW = 3           # a label with fewer sessions takes the median of all


def iso_epoch(s):
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def parse_log(text):
    """The watcher's log: each line its time, the name before its first colon, and the text after the time."""
    lines = []
    for line in text.splitlines():
        ts, _, rest = line.partition(' ')
        t = iso_epoch(ts)
        if t is None:
            continue
        name = rest.split(':', 1)[0] if ':' in rest else ''
        lines.append({'t': t, 'name': name, 'text': rest})
    return lines


def parse_issues(text):
    """The watcher's issues file: "<n> <state> <bot assigned> <labels...>" a line."""
    issues = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 3:
            issues[f[0]] = {'state': f[1], 'bot': f[2] == 'true', 'labels': f[3:]}
    return issues


KILLED = 'killed (OOM)'   # what the log says ended a session the out-of-memory killer cut off (bosun's oom_ended, #155)


def history(log):
    """The sessions the log saw start and finish, of 5 minutes or more: name, start, end, length, why it ended. One the
    out-of-memory killer cut off (#155) is left out: its length says nothing of how long such a session takes."""
    st, hist = {}, []
    for ln in log:
        m = re.match(r'^(\S+): (started as s\d+|finished)(?: \((.*)\))?', ln['text'])
        if not m:
            continue
        name = m.group(1)
        if m.group(2).startswith('started'):
            st[name] = ln['t']
        elif name in st:
            d = int(ln['t'] - st.pop(name))
            if d >= SHORT and m.group(3) != KILLED:
                hist.append({'name': name, 'start': ln['t'] - d, 'end': ln['t'], 'len': d, 'why': m.group(3)})
    return hist


OUTSIDE_RE = re.compile(r'^outside: .* \(pid \d+ from \d+\): ended; (\S+) ran (\d+)s$')


def outside_runs(log):
    """The lengths of the outside wb starts the watcher saw (#109), by role, from its first sight to its end, as its
    log says them (outside.py); one under 5 minutes did no work and is left out, as a session's."""
    by = {}
    for ln in log:
        m = OUTSIDE_RE.match(ln['text'])
        if m and int(m.group(2)) >= SHORT:
            by.setdefault(m.group(1), []).append(int(m.group(2)))
    return by


def role_median(by, role):
    """The median of a role's runs; None under 3, as for a label with too few sessions (no bar, no ETA)."""
    xs = by.get(role) or []
    return median(xs) if len(xs) >= FEW else None


def size_of(issues, name, sizes):
    n = name[6:] if name.startswith('issue-') else name
    labels = issues.get(n, {}).get('labels', [])
    for s in sizes:
        if s in labels:
            return s
    return 'other'


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return None
    return xs[(n - 1) // 2] if n % 2 else int((xs[n // 2 - 1] + xs[n // 2]) / 2)


def quantile(xs, q):
    """The q-quantile of xs (0 to 1), read between the two lengths beside it; the median at 0.5. None of nothing."""
    xs = sorted(xs)
    if not xs:
        return None
    at = (len(xs) - 1) * q
    lo = int(at)
    hi = min(lo + 1, len(xs) - 1)
    return int(xs[lo] + (xs[hi] - xs[lo]) * (at - lo))


def medians(hist, issues, sizes):
    """The lengths of the sessions, by size and all together."""
    by = {'all': []}
    for h in hist:
        by.setdefault(size_of(issues, h['name'], sizes), []).append(h['len'])
        by['all'].append(h['len'])
    return by


def med_for(by, group):
    xs = by.get(group, [])
    if len(xs) < FEW:
        xs = by['all']
    return median(xs) if xs else NONE_YET


def forecast(now, sessions, nslots, hist, issues, blk, sizes):
    """sessions: the jobs of the sessions queue, each {state, label, start}; blk: {issue: [blockers]}.
    Returns the ETA by label ({end, over, median} running, {start, end, median} queued), the held pieces in the order
    they follow, and the medians by size ({median: None under 3 sessions, count})."""
    by = medians(hist, issues, sizes)
    free = [now] * max(nslots, 1)
    end, eta, held = {}, {}, []
    k = 0
    for j in sessions:
        if j['state'] != 'running':
            continue
        med = med_for(by, size_of(issues, j['label'], sizes))
        left = med - (now - (j.get('start') or now))
        e = now + left if left > 0 else now
        if k < len(free):
            free[k] = e
        k += 1
        end[j['label']] = e
        eta[j['label']] = {'end': e, 'over': left <= 0, 'median': med}
    for j in sessions:
        if j['state'] != 'queued':
            continue
        med = med_for(by, size_of(issues, j['label'], sizes))
        i = min(range(len(free)), key=lambda x: free[x])
        start = free[i]
        free[i] = end[j['label']] = start + med
        eta[j['label']] = {'start': start, 'end': free[i], 'median': med}
    active = {j['label'] for j in sessions if j['state'] in ('running', 'queued')}
    waiting = {n: b for n, b in blk.items() if f'issue-{n}' not in active
               and issues.get(str(n), {}).get('state') == 'OPEN' and issues.get(str(n), {}).get('bot')}
    done = set()
    while True:   # a blocked piece follows its blockers, the earliest ready first
        best, bready = None, None
        for n, b in sorted(waiting.items()):
            if n in done:
                continue
            if all(f'issue-{x}' in end for x in b):
                ready = max([now] + [end[f'issue-{x}'] for x in b])
                if best is None or ready < bready:
                    best, bready = n, ready
        if best is None:
            break
        done.add(best)
        i = min(range(len(free)), key=lambda x: free[x])
        start = max(free[i], bready)
        med = med_for(by, size_of(issues, f'issue-{best}', sizes))
        free[i] = end[f'issue-{best}'] = start + med
        held.append({'issue': best, 'label': f'issue-{best}', 'blockers': waiting[best], 'start': start, 'end': free[i]})
    for n, b in sorted(waiting.items()):
        if n not in done:
            held.append({'issue': n, 'label': f'issue-{n}', 'blockers': b, 'start': None, 'end': None})
    meds = {g: {'median': med_for(by, g) if len(by.get(g, [])) >= FEW else None, 'count': len(by.get(g, []))}
            for g in sizes + ['other', 'all']}
    meds['all']['median'] = median(by['all'])
    return eta, held, meds


# ---- bosun's lines ----

def hm(s):
    s = int(s)
    return f'{s // 3600}h{s % 3600 // 60:02d}m'


def at(t, now):
    lt = time.localtime(t)
    same = time.strftime('%F', lt) == time.strftime('%F', time.localtime(now))
    return time.strftime('%H:%M' if same else '%a %H:%M', lt)


def facts(lines):
    """bosun's input lines read: (now, slots, issues, log, sessions, blocked). A line of another kind is passed over
    (runs.py reads the same lines, and more)."""
    now, nslots, issues, log, sessions, blk = int(time.time()), 2, {}, [], [], {}
    for line in lines:
        f = line.split()
        if not f:
            continue
        if f[0] == 'N' and len(f) >= 2:
            now = int(f[1])
            nslots = int(f[2]) if len(f) >= 3 and f[2].isdigit() and int(f[2]) else 2
        elif f[0] == 'L':
            issues.update(parse_issues(line[2:]))
        elif f[0] == 'H':
            log += parse_log(line[2:])
        elif f[0] == 'J' and len(f) >= 3:
            ran = int(f[3]) if len(f) >= 4 and f[3].isdigit() else 0
            sessions.append({'state': f[1], 'label': f[2], 'start': now - ran})
        elif f[0] == 'B' and len(f) >= 2 and f[1].startswith('issue-') and f[1][6:].isdigit():
            blk[int(f[1][6:])] = [int(x) for x in f[2:] if x.isdigit()]
    return now, nslots, issues, log, sessions, blk


def bosun_lines(lines, sizes):
    """bosun's input lines in, its output lines out (see the top of this file)."""
    now, nslots, issues, log, sessions, blk = facts(lines)
    hist = history(log)
    eta, held, _ = forecast(now, sessions, nslots, hist, issues, blk, sizes)
    out = []
    for j in sessions:
        e = eta.get(j['label'])
        if j['state'] == 'running' and e and 'over' in e:
            out.append(f"E {j['label']} " + ('over its median' if e['over'] else '~' + at(e['end'], now)))
    for j in sessions:
        e = eta.get(j['label'])
        if j['state'] == 'queued' and e and 'start' in e:
            out.append(f"E {j['label']} ~{at(e['start'], now)} → ~{at(e['end'], now)}")
    for h in held:
        w = ','.join(f'#{b}' for b in h['blockers'])
        out.append(f"W {h['label']} {w} " + (f"~{at(h['start'], now)} → ~{at(h['end'], now)}" if h['start'] else ''))
    by = medians(hist, issues, sizes)
    line = ''.join(f'{s} {hm(med_for(by, s))} ({len(by[s])}), ' for s in sizes + ['other'] if by.get(s))
    al = by['all']
    out.append(f"M {line}all {hm(med_for(by, 'all')) if al else '2h00m, none yet'} ({len(al)} sessions)")
    return out


def main():
    try:
        locale.setlocale(locale.LC_TIME, '')   # the day's name as the host's locale writes it
    except locale.Error:
        pass
    sizes = (sys.argv[1] if len(sys.argv) > 1 else 'feature enhancement defect').split()
    for line in bosun_lines(sys.stdin.read().splitlines(), sizes):
        print(line)


if __name__ == '__main__':
    main()
