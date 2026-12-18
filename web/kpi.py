#!/usr/bin/env python3
"""The figures of the dashboard's charts of quality (#45): the defects by the release they were found in, and the stops
for a person and what they cost. Python's standard library only.

Two halves. The watcher runs `kpi.py fetch` on each pass, which asks GitHub and keeps what it needs in $W/kpi/, so that
the dashboard asks no network:
  issues.json     every issue: number, state, title, milestone, updatedAt, labels (each pass)
  found-in.json   the issues labelled defect on the project (BOSUN_PROJECT, 4, of the repository's owner): number, state,
                  "Found in", labels, milestone. The project is asked at most every 15 minutes, as it is a heavy call;
                  where a call fails, the last good copy is kept
  comments.json   of each issue of the milestones from 0.13.0 on, the marks of its comments: the time and the kind only
                  (a comment whose first line starts "[session] waits for the owner", the bot's "[started]", and the
                  owner's own), never a comment's text; and, for Waits for you (#83), the issue's last comment that
                  starts "[session]": its time, its first line and its link. Also read: an open issue outside those
                  milestones that a session of the watcher's log ran (its marks are not kept, only that comment). An
                  issue's comments are read again only when its updatedAt moves (or, open, it has no such entry yet)
  asked.json      when the project and the plans' refs were last asked
The plans' refs (refs/watchbill/plans/*) are fetched from origin into the checkout at the project's pace.

The dashboard (server.py) works the figures out from those files, the watcher's log, prs.tsv and the plans' refs, with
quality() below. It reads the subjects of the plans' records only, and the fields written in them.
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime

PROJECT = os.environ.get('BOSUN_PROJECT', '4')
PROJECT_EVERY = 900          # seconds between two asks of the project, and of the plans' refs
FROM = (0, 13, 0)            # the first milestone whose comments are read
ROLES = ('planner', 'tester', 'coder', 'reviewer', 'fixer', 'session')
TYPES = ('feature', 'enhancement', 'defect')
SAME_WAIT = 600              # a log line of a wait this soon after the comment of it is the same stop
# "[session] waits for the owner", also as a session of 0.13.0 wrote it: "[session] **Waits for the owner: ...**"
WAIT = re.compile(r'^\[session\] \**waits for the owner', re.I)
COMMENT_MARKS = '.[]|[.created_at, .user.login, ((.body // "")|split("\\n")[0]), .html_url]|@tsv'


def iso_epoch(s):
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()
    except (ValueError, AttributeError):
        return None


def version_key(v):
    """A release's place: by its numbers; a name with none goes last."""
    nums = re.findall(r'\d+', v or '')
    return (0, tuple(int(x) for x in nums), v or '') if nums else (1, (), v or '')


def from_milestone(m):
    nums = re.findall(r'\d+', m or '')
    return bool(nums) and tuple(int(x) for x in nums) >= FROM


# ---- what the watcher keeps ----

def trim_issues(raw):
    return sorted(({'number': i['number'], 'state': i.get('state'), 'title': i.get('title') or '',
                    'milestone': (i.get('milestone') or {}).get('title') or None, 'updated': i.get('updatedAt'),
                    'labels': [x['name'] for x in i.get('labels') or []]} for i in raw), key=lambda i: i['number'])


def trim_items(raw, repo, states):
    """The project's items that are issues of the repository labelled defect: number, state, Found in, labels and
    milestone, and nothing else of them."""
    out = []
    for it in raw.get('items') or []:
        c = it.get('content') or {}
        labels = it.get('labels') or []
        if c.get('type') != 'Issue' or c.get('repository') != repo or 'defect' not in labels:
            continue
        n = c.get('number')
        out.append({'number': n, 'state': states.get(n), 'found_in': it.get('found in'), 'labels': labels,
                    'milestone': (it.get('milestone') or {}).get('title')})
    return sorted(out, key=lambda x: x['number'])


def marks(text, owner, bot):
    """The marks of an issue's comments, from lines "<created_at>\\t<login>\\t<first line>": [time, kind], kind one of
    wait, started (the bot's), owner (the owner's own: not a mark of a session or a tool, or a session's that gives
    the owner's word)."""
    out = []
    for line in text.splitlines():
        f = line.split('\t')   # @tsv escapes a tab inside a field
        if len(f) < 3:
            continue
        t, who, first = iso_epoch(f[0]), f[1], f[2].strip()
        if t is None:
            continue
        if WAIT.match(first):
            k = 'wait'
        elif who == bot and first.startswith('[started]'):
            k = 'started'
        elif who == owner and (not first.startswith('[') or first.startswith('[session] The owner')):
            k = 'owner'
        else:
            continue
        out.append([int(t), k])
    return out


def last_session(text):
    """The issue's last comment that starts "[session]", from the lines of marks(): its time, first line and link
    (Waits for you, #83, reads whether it waits for the owner); None where there is none."""
    out = None
    for line in text.splitlines():
        f = line.split('\t')
        t = iso_epoch(f[0]) if len(f) >= 3 else None
        if t is not None and f[2].strip().startswith('[session]'):
            out = {'t': int(t), 'first': f[2].strip(), 'url': f[3].strip() if len(f) > 3 else None}
    return out


SESSION_RAN = re.compile(r'^\S+ issue-(\d+): started as s\d+')


def ran(lines=None):
    """The issues a session of the watcher's log ran: of these lines, else of the log in Bosun's database (#187)."""
    if lines is None:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import store   # beside this file
        try:
            with store.Kept() as k:
                lines = k.lines()
        except store.Unavailable as e:
            print(f"bosun kpi: the watcher's log cannot be read: {e}", file=sys.stderr)
            lines = []
    return {int(m.group(1)) for m in map(SESSION_RAN.match, lines) if m}


def run_gh(*args):
    r = subprocess.run(['gh', *args], capture_output=True, text=True, errors='replace', timeout=180)
    if r.returncode:
        raise RuntimeError(f'gh {" ".join(args[:2])}: {r.stderr.strip()[:200]}')
    return r.stdout


def run_git(checkout, *args):
    return subprocess.run(['git', '-C', checkout, *args], capture_output=True, timeout=120).returncode == 0


def load(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.new', 'w', encoding='utf-8') as f:
        json.dump(value, f, separators=(',', ':'))
    os.replace(path + '.new', path)


def fetch(w, repo, bot, checkout, dry=False, now=None, gh=run_gh, git=run_git, log=None):
    """One pass of the watcher. With dry, it asks the same and writes nothing; it returns what it would do."""
    now = time.time() if now is None else now
    d, owner, said = os.path.join(w, 'kpi'), repo.split('/')[0], []
    put = (lambda name, v: None) if dry else (lambda name, v: save(os.path.join(d, name), v))
    issues = trim_issues(json.loads(gh('issue', 'list', '-R', repo, '--state', 'all', '--limit', '1000', '--json',
                                       'number,state,title,milestone,updatedAt,labels')))
    put('issues.json', issues)
    said.append(f'{len(issues)} issues with their milestones and titles')
    asked = load(os.path.join(d, 'asked.json'), {})
    if now - asked.get('project', 0) >= PROJECT_EVERY:
        asked['project'] = now
        put('asked.json', asked)
        try:
            raw = json.loads(gh('project', 'item-list', PROJECT, '--owner', owner, '--format', 'json', '--limit', '1000'))
            items = trim_items(raw, repo, {i['number']: i['state'] for i in issues})
            put('found-in.json', {'t': now, 'items': items})
            said.append(f'{len(items)} defects of project {PROJECT}, {sum(1 for i in items if i["found_in"])} with Found in')
        except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as e:
            print(f'bosun kpi: project {PROJECT} was not read ({e}); the last copy is kept', file=sys.stderr)
            said.append(f'project {PROJECT} not read; the last copy kept')
    if now - asked.get('plans', 0) >= PROJECT_EVERY:
        if dry:
            said.append("the plans' refs would be fetched")
        else:
            asked['plans'] = now
            put('asked.json', asked)
            git(checkout, 'fetch', '-q', 'origin', 'refs/watchbill/plans/*:refs/watchbill/plans/*')
    comments = load(os.path.join(d, 'comments.json'), {})
    k, sessions = 0, ran(log)
    for i in issues:
        key, ours, was = str(i['number']), from_milestone(i['milestone']), comments.get(str(i['number']), {})
        if not ours and not (i['state'] == 'OPEN' and i['number'] in sessions):
            continue
        if was.get('updated') == i['updated'] and ('session' in was or i['state'] != 'OPEN'):
            continue
        try:
            text = gh('api', '--paginate', f'repos/{repo}/issues/{i["number"]}/comments?per_page=100', '-q', COMMENT_MARKS)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            print(f'bosun kpi: the comments of #{key} were not read ({e})', file=sys.stderr)
            continue
        comments[key] = {'updated': i['updated'], 'marks': marks(text, owner, bot) if ours else [],
                         'session': last_session(text)}
        k += 1
    if k:
        put('comments.json', comments)
    said.append(f'the comments of {k} issues read again')
    return said


# ---- what the dashboard works out ----

def parse_plan(text):
    """A plan's ref, from `git log --reverse --format=%ct%x09%s`: its records, oldest first. Of each, the kind, the role
    (a stamp's, or the role after the plan's name: "<plan>.tester"; none is the planner) and, of a [questions], how many
    it asks (q1 q2 ...). A removed plan has a record "removed"."""
    recs = []
    for line in text.splitlines():
        t, _, s = line.partition('\t')
        if not t.isdigit():
            continue
        m = re.match(r'^\[(stamp|questions|answers|needs_person)\] (\S+)', s)
        if m:
            kind, word = m.group(1), m.group(2)
            if kind == 'stamp':
                role = word
            else:
                _, dot, r = word.rpartition('.')
                role = r if dot and r in ROLES else 'planner'
            n = len(re.findall(r'\bq\d+\b', s.split(' plan: ')[0])) if kind == 'questions' else 0
            recs.append({'t': int(t), 'kind': kind, 'role': role, 'count': n})
        elif s.startswith('plan remove'):
            recs.append({'t': int(t), 'kind': 'removed', 'role': None, 'count': 0})
        m = re.search(r'\bbranch: issue-(\d+)-', s)
        if m and recs and 'issue' not in recs[0]:
            recs[0]['issue'] = int(m.group(1))
    return recs


def plan_issue(name, recs):
    m = re.match(r'^(\d+)-', name)
    if m:
        return int(m.group(1))
    return recs[0].get('issue') if recs else None


def plan_figures(recs):
    """The build's start (the first stamp of a role other than the planner's: the plan was accepted before it), the
    stops (a [questions] or [needs_person], to the next [answers] or stamp) and the questions, each before or during
    the build."""
    build = next((r['t'] for r in recs if r['kind'] == 'stamp' and r['role'] != 'planner'), None)
    stops, questions, cur = [], [], None
    for r in recs:
        during = build is not None and r['t'] >= build
        if r['kind'] in ('questions', 'needs_person'):
            if r['kind'] == 'questions':
                questions.append({'role': r['role'], 'n': r['count'], 't': r['t'], 'during': during})
            if cur is None:
                cur = {'role': r['role'], 'from': r['t'], 'to': None, 'during': during}
                stops.append(cur)
        elif r['kind'] in ('answers', 'stamp') and cur is not None:
            cur['to'] = r['t']
            cur = None
    return build, stops, questions


def session_events(log, comments):
    """Of each issue, its waits and what ends them, from the watcher's log and the marks of the comments."""
    ev, said = {}, {}
    for key, v in comments.items():
        for t, k in v.get('marks', []):
            ev.setdefault(int(key), []).append((t, k))
            if k == 'wait':
                said.setdefault(int(key), []).append(t)
    for ln in log:
        m = re.match(r'^issue-(\d+): (finished \(#\d+ waits for the owner\)|started as s\d+)', ln['text'])
        if not m:
            continue
        n, t = int(m.group(1)), ln['t']
        if m.group(2).startswith('finished'):
            if any(0 <= t - c <= SAME_WAIT for c in said.get(n, [])):
                continue   # the watcher's line of a wait the comment already marks
            ev.setdefault(n, []).append((t, 'wait'))
        else:
            ev.setdefault(n, []).append((t, 'started'))
    return ev


def session_stops(ev):
    """A session's stop: from its wait to the owner's next comment or the next start, whichever comes first."""
    out = []
    for n, es in ev.items():
        cur = None
        for t, k in sorted(es):
            if k == 'wait':
                if cur is None:
                    cur = {'issue': n, 'role': 'session', 'from': t, 'to': None, 'during': True}
                    out.append(cur)
            elif cur is not None and t > cur['from']:
                cur['to'] = t
                cur = None
    return out


def median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def type_of(labels):
    return next((t for t in TYPES if t in labels), 'other')


def merges(prs):
    """The merge of each issue's pull request, as bosun's pr_of: the first (newest) whose branch is issue-<n>-...."""
    out = {}
    for p in prs:
        m = re.match(r'^issue-(\d+)-', p['branch'])
        if m and int(m.group(1)) not in out:
            out[int(m.group(1))] = p['merged'] if p['state'] == 'MERGED' else None
    return out


def quality(log, issues, found, comments, plans, prs, now):
    """The two charts' figures. issues: the list of issues.json; found: found-in.json; comments: comments.json;
    plans: {plan: its records}; prs: parsed prs.tsv."""
    by = {i['number']: i for i in issues}
    lists, titles = {}, {}

    def listed(key, ns):
        ns = sorted(set(ns))
        lists[key] = ns
        for n in ns:
            titles[n] = by.get(n, {}).get('title', '')

    # Defects by the release they were found in, open and closed.
    items = (found or {}).get('items') or []
    rel = {}
    for it in items:
        if not it.get('found_in'):
            continue
        st = by.get(it['number'], {}).get('state') or it.get('state') or 'OPEN'
        rel.setdefault(it['found_in'], {'open': [], 'closed': []})['closed' if st == 'CLOSED' else 'open'].append(it['number'])
    releases = sorted(rel, key=version_key)
    for r in releases:
        listed(f'defects/{r}/open', rel[r]['open'])
        listed(f'defects/{r}/closed', rel[r]['closed'])
    defects = {'releases': releases, 'open': [len(rel[r]['open']) for r in releases],
               'closed': [len(rel[r]['closed']) for r in releases],
               'without': sum(1 for it in items if not it.get('found_in')), 'asked': (found or {}).get('t')}

    # The stops, the questions, the starts.
    ev = session_events(log, comments)
    stops = session_stops(ev)
    questions = [{'issue': s['issue'], 'role': 'session', 'n': 1, 'during': True} for s in stops]
    start = {}
    for n, es in ev.items():
        ts = [t for t, k in es if k == 'started']
        if ts:
            start[n] = min(ts)
    plan_from = None
    for name, recs in plans.items():
        recs = [r for r in recs if r['kind'] != 'removed']   # a plan removed after its build keeps its records
        n = plan_issue(name, recs)
        if not recs or n is None:
            continue
        plan_from = min(plan_from or recs[0]['t'], recs[0]['t'])
        build, ps, qs = plan_figures(recs)
        stops += [dict(s, issue=n) for s in ps]
        questions += [dict(q, issue=n) for q in qs]
        if build is not None:
            start[n] = min(start.get(n, build), build)
    merged = merges(prs)
    for s in stops:   # a stop no one answered ends where its piece was merged
        mt = merged.get(s['issue'])
        if s['to'] is None and mt and mt > s['from']:
            s['to'] = mt

    ms = {}
    def of(n):
        m = by.get(n, {}).get('milestone')
        return ms.setdefault(m, {'pieces': set(), 'stops': [], 'questions': []}) if from_milestone(m) else None
    for n in start:
        if of(n) is not None:
            of(n)['pieces'].add(n)
    for s in stops:
        g = of(s['issue'])
        if g is not None:
            g['stops'].append(s)
            if s['during']:
                g['pieces'].add(s['issue'])
    for q in questions:
        g = of(q['issue'])
        if g is not None:
            g['questions'].append(q)

    milestones = sorted(ms, key=version_key)
    kpis, by_role = [], {r: [] for r in ROLES}
    for m in milestones:
        g = ms[m]
        during = [s for s in g['stops'] if s['during']]
        stopped = {}
        for s in during:
            stopped[s['issue']] = stopped.get(s['issue'], 0) + ((s['to'] or now) - s['from'])
        asked = sum(q['n'] for q in g['questions'])
        before = sum(q['n'] for q in g['questions'] if not q['during'])
        lead = {}
        for n in g['pieces']:
            mt = merged.get(n)
            if mt and n in start and mt > start[n]:
                lead.setdefault(type_of(by.get(n, {}).get('labels', [])), []).append(mt - start[n])
        kpis.append({'milestone': m, 'pieces': len(g['pieces']), 'questions': asked, 'before': before,
                     'share': before / asked if asked else None, 'stops': len(during),
                     'per_piece': len(during) / len(g['pieces']) if g['pieces'] else None,
                     'stopped': median(list(stopped.values())), 'stopped_pieces': len(stopped),
                     'open': sum(1 for s in during if s['to'] is None),
                     'lead': {t: {'median': median(lead.get(t, [])), 'count': len(lead.get(t, []))}
                              for t in TYPES + ('other',)}})
        listed(f'pieces/{m}', g['pieces'])
        for r in ROLES:
            mine = [s['issue'] for s in g['stops'] if s['role'] == r]
            by_role[r].append(len(mine))
            if mine:
                listed(f'stops/{m}/{r}', mine)
    roles = [r for r in ROLES if any(by_role[r])]
    marks_from = min((t for v in comments.values() for t, _ in v.get('marks', [])), default=None)
    return {'defects': defects,
            'stops': {'milestones': milestones, 'kpis': kpis, 'roles': roles, 'by_role': {r: by_role[r] for r in roles}},
            'reach': {'log': log[0]['t'] if log else None, 'comments_from': '.'.join(map(str, FROM)),
                      'comments': marks_from, 'plans': plan_from},
            'lists': lists, 'titles': {str(n): t for n, t in titles.items()}}


def main(argv):
    if len(argv) >= 5 and argv[0] == 'fetch':
        w, repo, bot, checkout = argv[1:5]
        dry = '-n' in argv[5:]
        try:
            said = fetch(w, repo, bot, checkout, dry=dry)
        except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as e:
            print(f'bosun kpi: {e}', file=sys.stderr)
            return 1
        if dry:
            for s in said:
                print('would: kpi: ' + s)
        return 0
    print('usage: kpi.py fetch <watch dir> <owner/repo> <bot> <checkout> [-n]', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
