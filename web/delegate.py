#!/usr/bin/env python3
"""Agent delegation (#113): while the owner is away, a Claude session in the tmux window "delegate" of the session
"watchbill" acts for them (the skill delegate): the Mate (#116). Bosun's watcher does its waiting: while it is on, it
checks GitHub every n minutes, and wakes the session only on a change, with one line "[bosun] <what changed>" typed
into its window. The interval (#115) is the one given at the start (wbq delegate start --every), else the setting
delegate_every_min of the resources file (4 minutes by default), read at each pass; the check runs at the watcher's
passes, every 2 minutes, so an interval under 2 minutes means a check at each pass.

The state is one file, $WBQ_ROOT/delegate.json, and nothing else is kept: on or off, since when (and until when), the
issues awaited, the last check that read GitHub and the result of the last one tried, what it saw (to tell a change),
and the last changes sent (for the page). wbq delegate start, stop and check, and the watcher's pass, change it; the
page reads it and asks no network.

What a check reads, of each of the repositories (WBQ_DELEGATE_REPOS; fa1k3n/watchbill, fa1k3n/bosun and
fa1k3n/watchbill-vscode):
- the open pull requests: draft or not, mergeable (CONFLICTING), the checks' state, an approval of the bot (WBQ_BOT);
- the issues awaited (of the first repository): open or closed;
- the issues opened since the delegation started;
- each comment of the bot whose first line starts "[decide]", and the comments after it by the owner's account
  (WBQ_OWNER, fa1k3n) alone: a comment by any other account is never an answer. A [decide] with no comment of the owner
  after it is an open question; one the owner answered stays in the list, marked answered, until the session's reply
  (a comment of the bot after the owner's) is there. The items looked in are those the bot commented on, updated in the 7 days before the
  delegation started or since.
The first check says only what needs acting on (a pull request that does not merge, red checks, an awaited issue
closed, a new issue, an answer); a later one says what changed since the one before. Where the window is not there, a
check sends nothing and keeps what it saw before, so the change is sent once the window is back.

Commands (the watcher and wbq delegate run them; each line printed is a change, for wbq to type):
  delegate.py start [--every <minutes>] <issue>...
                                 on, from now; --every: the interval for this start, over the setting
  delegate.py stop               off
  delegate.py check [-n]         check now
  delegate.py pass [-n]          check where one is due (the watcher's pass)
  delegate.py show               the state, in words
Python's standard library only.
"""
import calendar
import fcntl
import json
import os
import re
import subprocess
import sys
import time

import resources

ROOT = os.environ.get('WBQ_ROOT', '/var/tmp/wbq')
FILE = ROOT + '/delegate.json'
WINDOW = 'delegate'   # the tmux window of the session "watchbill" that the delegate session runs in
EVERY = 'delegate_every_min'   # the setting of the interval, minutes (resources.py)
EARLY = 30            # a check this much before its time is on time: the watcher's timer runs every 2 minutes
SENT_KEPT = 20        # the last changes sent that the page shows
LOOK_BACK = 7 * 86400  # how far before the start the bot's [decide] comments are looked for
RED = {'FAILURE', 'ERROR', 'CANCELLED', 'TIMED_OUT', 'ACTION_REQUIRED', 'STARTUP_FAILURE'}
GREEN = {'SUCCESS', 'NEUTRAL', 'SKIPPED'}


class GhError(Exception):
    pass


def repos():
    return os.environ.get('WBQ_DELEGATE_REPOS', 'fa1k3n/watchbill fa1k3n/bosun fa1k3n/watchbill-vscode').split()


def bot():
    return os.environ.get('WBQ_BOT', 'fa1k3n-bot')


def owner():
    return os.environ.get('WBQ_OWNER', 'fa1k3n')


def short(repo):
    return repo.split('/')[-1]


def iso(t):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t))


def epoch(s):
    try:
        return calendar.timegm(time.strptime(s, '%Y-%m-%dT%H:%M:%SZ'))
    except (TypeError, ValueError):
        return 0


def issues_of(text):
    """The issue numbers of a text of digits and spaces only, or None for any other text."""
    if not isinstance(text, str) or not re.fullmatch(r'[0-9 ]*', text):
        return None
    return [int(x) for x in text.split()]


def load(path=FILE):
    try:
        with open(path, encoding='utf-8') as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path, st):
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, path)


def start(st, issues, now, every=None):
    """(new state, None), or (None, why it is refused). every: minutes between two checks for this start, over the
    setting; None, the setting."""
    if st.get('on'):
        return None, f"Agent delegation is already on, since {time.strftime('%Y-%m-%d %H:%M', time.localtime(st['since']))}"
    if every is not None:
        try:
            every = resources.value(EVERY, every)
        except ValueError as e:
            return None, str(e)
    new = {'on': True, 'since': now, 'issues': list(issues), 'last_check': None, 'tried': None, 'result': None,
           'seen': None, 'sent': []}
    if every is not None:
        new['every'] = every
    return new, None


def stop(st, now):
    return {**st, 'on': False, 'until': now}


def every(st, conf=None):
    """The interval in effect, in minutes, and where it came from: (minutes, 'start') where the start gave one and it is
    on, else (minutes, 'setting'), the setting of conf, the resources file read now where none is given."""
    if st.get('on') and isinstance(st.get('every'), int) and not isinstance(st['every'], bool):
        try:
            return resources.value(EVERY, st['every']), 'start'
        except ValueError:
            pass
    return (conf or resources.read())[EVERY], 'setting'


def due(st, now, conf=None):
    if not st.get('on'):
        return False
    return st.get('last_check') is None or now - st['last_check'] >= every(st, conf)[0] * 60 - EARLY


# ---- what GitHub says ----

def gh_default(args):
    try:
        r = subprocess.run(['gh', *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GhError(f'gh {args[0]} {args[1]}: {e}')
    if r.returncode != 0:
        raise GhError(f"gh {args[0]} {args[1]}: {(r.stderr.strip().splitlines() or ['failed'])[-1]}")
    return r.stdout


def gh_json(gh, args):
    try:
        return json.loads(gh(args) or 'null')
    except ValueError:
        raise GhError(f'gh {args[0]} {args[1]}: not JSON')


def checks_of(rollup):
    """The state of a pull request's checks: red, pending, green, or none."""
    states = []
    for c in rollup or []:
        if c.get('__typename') == 'StatusContext':
            states.append({'SUCCESS': 'SUCCESS', 'PENDING': 'PENDING', 'EXPECTED': 'PENDING'}.get(c.get('state'), 'FAILURE'))
        elif c.get('status') != 'COMPLETED':
            states.append('PENDING')
        else:
            states.append(c.get('conclusion') or 'PENDING')
    if not states:
        return 'none'
    if any(s in RED for s in states):
        return 'red'
    if all(s in GREEN for s in states):
        return 'green'
    return 'pending'


def first_line(body):
    return (body or '').split('\n', 1)[0].strip()


def snapshot(gh, st):
    """What a check sees: the open pull requests, the awaited issues, the new issues, the answers and the open
    questions."""
    rs, b, o = repos(), bot(), owner()
    since = st['since']
    prs, issues, new, answers, questions = {}, {}, {}, {}, []
    for r in rs:
        for p in gh_json(gh, ['pr', 'list', '-R', r, '--state', 'open', '--limit', '100', '--json',
                              'number,isDraft,mergeable,statusCheckRollup,latestReviews,url']) or []:
            prs[f"{short(r)}#{p['number']}"] = {
                'draft': bool(p.get('isDraft')), 'mergeable': p.get('mergeable') or 'UNKNOWN',
                'checks': checks_of(p.get('statusCheckRollup')),
                'approved': any((v.get('author') or {}).get('login') == b and v.get('state') == 'APPROVED'
                                for v in p.get('latestReviews') or []),
                'url': p.get('url', '')}
    for n in st.get('issues') or []:
        v = gh_json(gh, ['issue', 'view', str(n), '-R', rs[0], '--json', 'state'])
        issues[f'{short(rs[0])}#{n}'] = (v or {}).get('state', 'OPEN')
    for r in rs:
        for i in gh_json(gh, ['issue', 'list', '-R', r, '--state', 'all', '--limit', '100', '--search',
                              f'created:>={iso(since)}', '--json', 'number,url,createdAt']) or []:
            if epoch(i.get('createdAt')) >= since:
                new[f"{short(r)}#{i['number']}"] = i.get('url', '')
    q = ' '.join(f'repo:{r}' for r in rs) + f' commenter:{b} updated:>={iso(since - LOOK_BACK)}'
    found = gh_json(gh, ['api', '-X', 'GET', 'search/issues', '-f', f'q={q}', '-f', 'per_page=100']) or {}
    for it in found.get('items') or []:
        r = it.get('repository_url', '').split('/repos/')[-1]
        if r not in rs:
            continue
        where = f"{short(r)}#{it['number']}"
        out = gh(['api', '--paginate', f"repos/{r}/issues/{it['number']}/comments?per_page=100", '-q',
                  '.[]|{id, login: .user.login, body, url: .html_url, at: .created_at}'])
        cs = []
        for line in out.splitlines():
            try:
                cs.append(json.loads(line))
            except ValueError:
                continue
        cs.sort(key=lambda c: (c.get('at') or '', c.get('id') or 0))
        asked = False   # a [decide] of the bot so far
        for c in cs:
            if c.get('login') == b and first_line(c.get('body')).startswith('[decide]'):
                asked = True
                questions.append({'where': where, 'url': c.get('url', ''), 'answered': False,
                                  'title': first_line(c.get('body'))[len('[decide]'):].strip()})
            elif c.get('login') == b:
                # the session's reply to an answer: the answered questions of the item leave the list
                questions = [x for x in questions if not (x['where'] == where and x['answered'])]
            elif c.get('login') == o and asked:
                for x in questions:
                    if x['where'] == where:
                        x['answered'] = True
                if epoch(c.get('at')) >= since:
                    answers[str(c.get('id'))] = {'where': where, 'url': c.get('url', '')}
    return {'prs': prs, 'issues': issues, 'new': new, 'answers': answers, 'questions': questions}


def changes(before, now):
    """The lines of what changed from before (None at the first check) to now."""
    out = []
    first = before is None
    bp = (before or {}).get('prs', {})
    for k, p in now['prs'].items():
        was = bp.get(k)
        if was is None:
            if first:
                if p['mergeable'] == 'CONFLICTING':
                    out.append(f'{k} CONFLICTING')
                if p['checks'] == 'red':
                    out.append(f'{k} checks red')
            else:
                out.append(f'new pull request {k}')
                if p['mergeable'] == 'CONFLICTING':
                    out.append(f'{k} CONFLICTING')
            continue
        if p['mergeable'] != was['mergeable']:
            if p['mergeable'] == 'CONFLICTING':
                out.append(f'{k} CONFLICTING')
            elif was['mergeable'] == 'CONFLICTING' and p['mergeable'] == 'MERGEABLE':
                out.append(f'{k} merges again')
        if p['draft'] != was['draft']:
            out.append(f'{k} back to draft' if p['draft'] else f'{k} ready for review')
        if p['checks'] != was['checks']:
            if p['checks'] == 'red':
                out.append(f'{k} checks red')
            elif p['checks'] == 'green' and was['checks'] == 'red':
                out.append(f'{k} checks green')
        if p['approved'] and not was['approved']:
            out.append(f'{k} approved by {bot()}')
    if not first:
        out += [f'{k} no longer open' for k in bp if k not in now['prs']]
    bi = (before or {}).get('issues', {})
    for k, s in now['issues'].items():
        if s != bi.get(k, 'OPEN'):
            out.append(f'{k} closed' if s == 'CLOSED' else f'{k} reopened')
    bn = (before or {}).get('new', {})
    out += [f'new issue {k}' for k in now['new'] if k not in bn]
    ba = (before or {}).get('answers', {})
    out += [f"answer by {owner()} on {a['where']}: {a['url']}" for i, a in now['answers'].items() if i not in ba]
    return out


def check(path, gh, window, now, dry=False):
    """Check now: the lines to send, each without its "[bosun] ". The state is written but with dry. One check at a
    time: the watcher's and the command line's are taken in turn."""
    with open(path + '.lock', 'a') as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        st = load(path)
        if not st.get('on'):
            return []
        st['tried'] = now
        try:
            snap = snapshot(gh, st)
        except GhError as e:
            st['result'] = f'failed: {e}'
            if not dry:
                save(path, st)
            return []
        st['last_check'] = now
        lines = changes(st.get('seen'), snap)
        if not window:
            st['result'] = f'the window {WINDOW} is not there: nothing sent' + (f' ({len(lines)} waiting)' if lines else '')
            # what was seen before is kept, so that the change is sent once the window is back; the questions are new
            if st.get('seen') is not None:
                st['seen']['questions'] = snap['questions']
            if not dry:
                save(path, st)
            return []
        st['seen'] = snap
        st['result'] = f"{len(lines)} change{'' if len(lines) == 1 else 's'} sent" if lines else 'no change'
        st['sent'] = (st.get('sent') or []) + [{'t': now, 'line': '[bosun] ' + x} for x in lines]
        st['sent'] = st['sent'][-SENT_KEPT:]
        if not dry:
            save(path, st)
        return lines


def page(st, window, conf=None):
    """What the page is given: times as they are (the page says how long ago), so the state changes only when the
    file does; the interval in effect, in seconds (period) and minutes (every), and where it came from."""
    n, src = every(st, conf)
    if not st.get('on'):
        out = {'on': False, 'window': bool(window), 'period': n * 60, 'every': n, 'every_from': src}
        if st.get('until'):
            out.update(since=st.get('since'), until=st['until'], sent=st.get('sent') or [])
        return out
    seen = st.get('seen') or {}
    return {'on': True, 'window': bool(window), 'period': n * 60, 'every': n, 'every_from': src, 'since': st.get('since'),
            'last_check': st.get('last_check'), 'tried': st.get('tried'), 'result': st.get('result'),
            'issues': [{'where': k, 'state': seen.get('issues', {}).get(k, 'OPEN')}
                       for k in (f'{short(repos()[0])}#{n}' for n in st.get('issues') or [])],
            'questions': seen.get('questions', []), 'sent': st.get('sent') or []}


def ago(s):
    s = max(0, int(s))
    return f'{s}s' if s < 60 else f'{s // 60}m' if s < 3600 else f'{s // 3600}h{s % 3600 // 60:02d}m'


def every_words(p):
    return (f"checks every {p['every']} minute{'' if p['every'] == 1 else 's'} "
            f"({'set at the start' if p['every_from'] == 'start' else 'the setting'})")


def show(st, now, window, conf=None):
    """The state in words; the Mate is the session that acts for the owner (#116)."""
    p = page(st, window, conf)
    if not st.get('on'):
        lines = ['Mate: off']
        if st.get('until'):
            lines.append(f"last on from {time.strftime('%Y-%m-%d %H:%M', time.localtime(st['since']))} "
                         f"to {time.strftime('%Y-%m-%d %H:%M', time.localtime(st['until']))}")
        lines.append(every_words(p))
        return '\n'.join(lines) + '\n'
    head = f"Mate: on since {time.strftime('%Y-%m-%d %H:%M', time.localtime(p['since']))}, "
    head += f"checked {ago(now - p['last_check'])} ago" if p['last_check'] else 'not checked yet'
    lines = [head, every_words(p)]
    if p['result']:
        lines.append(f"last check: {p['result']}")
    lines.append(f"window {WINDOW}: {'there' if window else 'gone'}")
    lines.append('issues awaited: ' + (', '.join(f"{i['where']} {i['state'].lower()}" for i in p['issues']) or 'none'))
    lines.append(f"questions open: {sum(1 for x in p['questions'] if not x.get('answered'))}")
    lines += [f"  {x['where']} {x['url']}" + (' (answered; waits for the reply)' if x.get('answered') else '')
              for x in p['questions']]
    if p['sent']:
        lines.append('last changes sent:')
        lines += [f"  {time.strftime('%H:%M', time.localtime(x['t']))} {x['line']}" for x in p['sent'][-5:]]
    return '\n'.join(lines) + '\n'


def window_there():
    try:
        r = subprocess.run(['tmux', 'list-windows', '-t', 'watchbill', '-F', '#{window_name}'],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and WINDOW in r.stdout.split()


def main(argv):
    cmd, rest = (argv[0] if argv else 'show'), argv[1:]
    now = time.time()
    if cmd == 'start':
        n = None
        if rest[:1] == ['--every']:
            if len(rest) < 2:
                print('wbq delegate start: --every needs minutes', file=sys.stderr)
                return 2
            why = resources.refusal(EVERY, rest[1])
            if why:
                print(f'wbq delegate start: --every: {why}', file=sys.stderr)
                return 2
            n, rest = resources.value(EVERY, rest[1]), rest[2:]
        ns = issues_of(' '.join(rest))
        if ns is None:
            print('wbq delegate start: the issues are numbers', file=sys.stderr)
            return 2
        new, err = start(load(), ns, now, n)
        if err:
            print(f'wbq delegate start: {err}', file=sys.stderr)
            return 1
        save(FILE, new)
        return 0
    if cmd == 'stop':
        st = load()
        if not st.get('on'):
            print('wbq delegate stop: Agent delegation is off', file=sys.stderr)
            return 1
        save(FILE, stop(st, now))
        return 0
    if cmd in ('check', 'pass'):
        dry = '-n' in rest
        st = load()
        if not st.get('on'):
            if cmd == 'check':
                print('wbq delegate check: Agent delegation is off', file=sys.stderr)
                return 1
            return 0
        if cmd == 'pass' and not due(st, now):
            return 0
        for line in check(FILE, gh_default, window_there(), now, dry):
            print('[bosun] ' + line)
        return 0
    if cmd == 'show':
        sys.stdout.write(show(load(), now, window_there()))
        return 0
    print('delegate.py start|stop|check|pass|show', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
