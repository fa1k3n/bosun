#!/usr/bin/env python3
"""The trackers (#132): where work is queued from. A tracker is read for issues assigned to its bot and reviews requested
from it; its work is built in one repository or more. With GitHub the two coincide; a Jira or a GitLab board may feed
several repositories, read as wb's adapters read a tracker. The one reader of their file: bosun runs it, the watcher
asks it, and the First Mate (delegate.py) and the dashboard (server.py) import it. Python's standard library only; it
asks nothing of the network.

The file is ~/.config/bosun/trackers (BOSUN_CONFIG for the folder), key=value lines, keyed by the tracker's name
([a-z0-9-]+); the order of the file is the order of the trackers:
  <name>.kind=github             the only kind now; others come later
  <name>.tracker=<owner/name>    for github, the repository whose issues are read
  <name>.builds_in=<owner/name>,...
                                 the repositories its work is built in (the tracker's own where not set)
  <name>.bot=<account>           the account issues are assigned to and reviews requested from (BOSUN_BOT, fa1k3n-bot)
  <name>.account=<account>       the GitHub account connected for it on the page (Connect with GitHub), whose
                                 repositories are listed there (its bot where not set)
  <name>.issues=on|off           queue the issues assigned to the bot (on)
  <name>.reviews=on|off          queue the reviews requested from the bot on the pull requests of builds_in (on)
  <name>.mate=on|off             the First Mate watches the pull requests of builds_in (on)
  <name>.brief=<file>            the brief a queued issue's session gets, {n} its number and {repo} its tracker's
                                 owner/name (<config>/briefs/<name>.md; a file not from / is in the config folder)
  <name>.needs=word,...          where its sessions may run, words of the backends' has (#126)
  <name>.label=<word>            its sessions are <label>-<n> (the name). The label issue keeps the rules of
                                 issue-<n>: its report wb-<n>-report.md, its branch issue-<n>-...
With no file there is one tracker, as Bosun was before trackers: watchbill, its tracker BOSUN_REPO (fa1k3n/watchbill),
labelled issue, its brief <config>/enqueue.md.

The file is read strictly: a tracker with a line that is not a known key and a good value is left out whole, and said,
rather than watched with a switch it did not mean; so is one with no tracker, or whose label or tracker is an earlier
one's. A line that names no tracker is said, and kept as it is.

Run as a program:
  trackers.py list                       the trackers, one a line: name, kind, tracker, builds in, what is queued,
                                         mate, brief; then what is left out, and why
  trackers.py add <owner/name> [<name>]  add one (github; the name the repository's, lowercased)
  trackers.py set <name> <key=value>...  change one
  trackers.py remove <name>              remove one; refused while a session of it is queued or running
                                         (BOSUN_ACTIVE: s<id>:<label> of each, as bosun gives them)
  trackers.py watch                      for the watcher, a line a tracker, tab-separated: name, label, kind, tracker,
                                         bot, issues, reviews, mate, brief, needs (- for none), builds_in (spaces)
  trackers.py why                        what is left out, and why, a line each
  trackers.py find <n>|<name>#<n>|<owner/name>#<n>
                                         for bosun enqueue: label, n, tracker, bot, brief, needs (-), name
  trackers.py job <session>              the tracker of a session <label>-<n>: label, n, tracker, bot, name; exit 1
                                         where none
  trackers.py main                       the tracker labelled issue: its tracker and bot; exit 1 where none
  trackers.py mate                       the First Mate's repositories, one a line
  trackers.py migrate <repo> <repos>     install.sh's, once: where there is no file, one tracker for <repo> (the
                                         label issue, its brief enqueue.md) and one for each other of <repos>, which
                                         the First Mate watches and nothing is queued from
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resources as res  # noqa: E402

NAME_RE = re.compile(r'^[a-z0-9-]+$')
REPO_RE = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
ACCOUNT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9-]*$')
WORD_RE = re.compile(r'^[A-Za-z0-9._ -]+$')
FILE_RE = re.compile(r'^[A-Za-z0-9._/-]+$')
LABEL_RE = re.compile(r'^[a-z0-9][a-z0-9-]*$')
SESSION_RE = re.compile(r'^([a-z0-9][a-z0-9-]*)-(\d+)$')
KEYS = ('kind', 'tracker', 'builds_in', 'bot', 'account', 'issues', 'reviews', 'mate', 'brief', 'needs', 'label')
KINDS = ('github',)
# Labels whose <label>-<n> is another's: plan-<n> a planner round, wb-<n> the report of issue-<n>, the windows home and
# delegate.
TAKEN = ('plan', 'wb', 'home', 'delegate')
MAIN = 'issue'   # the label of the tracker that bosun enqueue <n> and the issues of bosun's ETA are of
USAGE = 'bosun tracker [list|add <owner/name> [<name>]|set <name> <key=value>...|remove <name>]'


def path():
    return os.path.join(res.config_dir(), 'trackers')


def default_bot():
    return os.environ.get('BOSUN_BOT') or 'fa1k3n-bot'


def name_of(repo):
    """A tracker's name from its repository: the name, lowercased, a dash for what is not [a-z0-9-]."""
    return re.sub(r'[^a-z0-9-]', '-', repo.rsplit('/', 1)[-1].lower())


# ---- the file ----

def refusal(key, v):
    """Why a value is refused for a key; None where it is good."""
    v = str(v).strip()
    if key == 'kind':
        return None if v in KINDS else 'kind: github (others come later)'
    if key == 'tracker':
        return None if REPO_RE.match(v) else 'tracker: owner/name'
    if key == 'builds_in':
        return None if v and all(REPO_RE.match(r.strip()) for r in v.split(',')) else \
            'builds_in: owner/name, between commas'
    if key in ('bot', 'account'):
        return None if ACCOUNT_RE.match(v) else f'{key}: an account, of letters, digits and dashes'
    if key in ('issues', 'reviews', 'mate'):
        return None if v in ('on', 'off') else f'{key}: on or off'
    if key == 'brief':
        return None if FILE_RE.match(v) and '..' not in v.split('/') else \
            'brief: a file, from / or in the config folder, with no ..'
    if key == 'needs':
        return None if v == '' or all(WORD_RE.match(w.strip()) for w in v.split(',')) else \
            'needs: words of letters, digits, spaces, dots, dashes, between commas'
    if key == 'label':
        if not LABEL_RE.match(v):
            return 'label: [a-z0-9-]+, starting with a letter or digit'
        return f'label: {v} is taken ({", ".join(TAKEN)})' if v in TAKEN else None
    return f'no key {key} ({", ".join(KEYS)})'


def parse(text):
    """The file's text: (entries, bad, stray). entries: [(name, {key: value})] in the file's order, every line of a
    good name kept as it is written, a bad one too, so that a write keeps it; bad: {name: why} of the first bad line of
    a tracker; stray: [(line number, line)] of the lines that name no tracker."""
    out, bad, stray = {}, {}, []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith('#'):
            continue
        k, eq, v = s.partition('=')
        name, dot, key = k.strip().rpartition('.')
        if not eq or not dot or not NAME_RE.match(name) or not key:
            stray.append((i, s))
            continue
        v = v.strip()
        out.setdefault(name, {})[key] = v
        why = refusal(key, v)
        if why and name not in bad:
            bad[name] = f'line {i}: {why}' + (f', not {v}' if key in KEYS else '')
    return list(out.items()), bad, stray


def default_entries():
    return [('watchbill', {'kind': 'github', 'tracker': os.environ.get('BOSUN_REPO') or 'fa1k3n/watchbill',
                           'label': MAIN, 'brief': os.path.join(res.config_dir(), 'enqueue.md')})]


def load(p=None):
    """The file's trackers: (entries, bad, stray, there). With no file, the one tracker as Bosun was before."""
    try:
        with open(p or path(), encoding='utf-8') as f:
            return (*parse(f.read()), True)
    except OSError:
        return default_entries(), {}, [], False


def brief_of(name, v):
    if not v:
        return os.path.join(res.config_dir(), 'briefs', f'{name}.md')
    return v if v.startswith('/') else os.path.join(res.config_dir(), v)


def one(name, raw):
    """A tracker with every field: what is set, else its default."""
    tracker = raw['tracker']
    return {'name': name, 'kind': raw.get('kind') or 'github', 'tracker': tracker,
            'builds_in': [r.strip() for r in (raw.get('builds_in') or tracker).split(',') if r.strip()],
            'bot': raw.get('bot') or default_bot(), 'account': raw.get('account') or raw.get('bot') or default_bot(),
            'issues': raw.get('issues', 'on') == 'on', 'reviews': raw.get('reviews', 'on') == 'on',
            'mate': raw.get('mate', 'on') == 'on', 'brief': brief_of(name, raw.get('brief')),
            'needs': ','.join(w.strip() for w in (raw.get('needs') or '').split(',') if w.strip()),
            'label': raw.get('label') or name}


def clash(ts, t):
    """Why a tracker cannot stand beside the trackers ts (the earlier ones): its label or its tracker is one's."""
    for o in ts:
        if o['label'] == t['label']:
            return f"its label {t['label']} is tracker {o['name']}'s"
        if (o['kind'], o['tracker'].lower()) == (t['kind'], t['tracker'].lower()):
            return f"{t['kind']} {t['tracker']} is tracker {o['name']}'s"
    return None


def resolve(entries, bad, stray=()):
    """The trackers that are watched, and what is left out, and why."""
    ts, problems = [], [f'line {i}: not <name>.<key>=<value>' for i, _ in stray]
    for name, raw in entries:
        why = bad.get(name)
        if why is None and not raw.get('tracker'):
            why = 'it has no tracker=<owner/name>'
        if why is None and 'label' not in raw:
            why = refusal('label', name)
        if why is None:
            t = one(name, raw)
            why = clash(ts, t)
            if why is None:
                ts.append(t)
                continue
        problems.append(f'tracker {name} is left out: {why}')
    return ts, problems


def read(p=None):
    """The trackers that are watched, and what is left out of the file."""
    entries, bad, stray, _ = load(p)
    return resolve(entries, bad, stray)


def write(p, entries, stray=()):
    """The trackers into the file, whole: written beside it and moved over it, so a reader never sees half. A line
    the reader leaves out is written as it was."""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    lines = ['# bosun: the trackers, where work is queued from, in their order.',
             '# Written by bosun tracker; see web/trackers.py for each key.']
    lines += [s for _, s in stray]
    for name, raw in entries:
        lines += [f'{name}.{k}={raw[k]}' for k in KEYS if k in raw]
        lines += [f'{name}.{k}={v}' for k, v in raw.items() if k not in KEYS]
    tmp = p + '.new'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    os.replace(tmp, p)


# ---- what bosun, the watcher, the First Mate and the page ask ----

def by_label(ts, label):
    return next((t for t in ts if t['label'] == label), None)


def main_of(ts):
    """The tracker labelled issue, or None."""
    return by_label(ts, MAIN)


def of_session(ts, session):
    """The tracker of a session <label>-<n>, and n; (None, None) where its name is no tracker's label and a number."""
    m = SESSION_RE.match(session or '')
    t = by_label(ts, m.group(1)) if m else None
    return (t, int(m.group(2))) if t else (None, None)


def find(ts, word):
    """The tracker of an issue given as <n> (the tracker labelled issue), <name>#<n> or <owner/name>#<n>, and n; else
    (None, why)."""
    word = (word or '').strip()
    if re.fullmatch(r'\d+', word):
        t = main_of(ts)
        return (t, int(word)) if t else (None, f'no tracker is labelled {MAIN}; name one: <name>#{word}')
    m = re.fullmatch(r'([a-z0-9-]+)#(\d+)', word)
    if m:
        t = next((t for t in ts if t['name'] == m.group(1)), None)
        return (t, int(m.group(2))) if t else (None, f'no tracker {m.group(1)} (bosun tracker lists them)')
    m = re.fullmatch(r'([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(\d+)', word)
    if m:
        t = next((t for t in ts if t['tracker'].lower() == m.group(1).lower()), None)
        return (t, int(m.group(2))) if t else (None, f'no tracker of {m.group(1)} (bosun tracker lists them)')
    return None, 'an issue is <n>, <name>#<n> or <owner/name>#<n>'


def mate(ts):
    """The First Mate's repositories, with the bot each is watched by: the builds_in of the trackers with mate on, in
    order, each once."""
    out, seen = [], set()
    for t in ts:
        if not t['mate']:
            continue
        for r in t['builds_in']:
            if r.lower() not in seen:
                seen.add(r.lower())
                out.append((r, t['bot']))
    return out


def queues(t):
    return ','.join(w for w in ('issues', 'reviews') if t[w]) or 'nothing'


def active():
    """The sessions queued or running, (s<id>, label), as bosun gives them in BOSUN_ACTIVE."""
    out = []
    for x in os.environ.get('BOSUN_ACTIVE', '').split():
        job, _, label = x.partition(':')
        if re.fullmatch(r's\d+', job) and label:
            out.append((job, label))
    return out


def busy(name, raw):
    label = raw.get('label') or name
    return [f'{j} {lb}' for j, lb in active() if (SESSION_RE.match(lb) or [None, None])[1] == label]


def migrate(repo, repos):
    """install.sh's, once: the file from the settings Bosun had before trackers (BOSUN_REPO, BOSUN_DELEGATE_REPOS).
    The line to say, or None where the file is there."""
    p = path()
    if os.path.exists(p):
        return None
    names = set()

    def unique(r):
        n, k = name_of(r), 2
        while n in names or n in TAKEN:
            n, k = f'{name_of(r)}-{k}', k + 1
        names.add(n)
        return n

    main = unique(repo)
    on = any(r.lower() == repo.lower() for r in repos)
    entries = [(main, {'kind': 'github', 'tracker': repo, 'issues': 'on', 'reviews': 'on', 'mate': 'on' if on else 'off',
                       'brief': os.path.join(res.config_dir(), 'enqueue.md'), 'label': MAIN})]
    others = []
    for r in repos:
        if r.lower() == repo.lower() or any(raw['tracker'].lower() == r.lower() for _, raw in entries):
            continue
        n = unique(r)
        others.append(n)
        entries.append((n, {'kind': 'github', 'tracker': r, 'issues': 'off', 'reviews': 'off', 'mate': 'on'}))
    write(p, entries)
    line = f'wrote {p}: {main} (queues issues and reviews)'
    if others:
        names_ = others[0] if len(others) == 1 else ', '.join(others[:-1]) + ' and ' + others[-1]
        them = 'it' if len(others) == 1 else 'them'
        line += f', {names_} (the First Mate watches {them}; nothing is queued from {them})'
    return line


# ---- the program ----

def table(rows):
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]) - 1)]
    return ['  '.join(c.ljust(w[i]) for i, c in enumerate(r[:-1])) + '  ' + r[-1] for r in rows]


def main(argv):
    word = argv[0] if argv else 'list'
    args = argv[1:]
    err = sys.stderr
    if word in ('watch', 'why', 'mate', 'main', 'find', 'job'):
        ts, problems = read()
        if word == 'watch' and not args:
            for t in ts:
                print('\t'.join([t['name'], t['label'], t['kind'], t['tracker'], t['bot'],
                                 *('on' if t[k] else 'off' for k in ('issues', 'reviews', 'mate')),
                                 t['brief'], t['needs'] or '-', ' '.join(t['builds_in'])]))
            return 0
        if word == 'why' and not args:
            for x in problems:
                print(x)
            return 0
        if word == 'mate' and not args:
            for r, _ in mate(ts):
                print(r)
            return 0
        if word == 'main' and not args:
            t = main_of(ts)
            if t:
                print(f"{t['tracker']}\t{t['bot']}")
            return 0 if t else 1
        if word == 'find' and len(args) == 1:
            t, n = find(ts, args[0])
            if t is None:
                print(n, file=err)
                return 2
            print('\t'.join([t['label'], str(n), t['tracker'], t['bot'], t['brief'], t['needs'] or '-', t['name']]))
            return 0
        if word == 'job' and len(args) == 1:
            t, n = of_session(ts, args[0])
            if t is None:
                return 1
            print('\t'.join([t['label'], str(n), t['tracker'], t['bot'], t['name']]))
            return 0
        print(USAGE, file=err)
        return 2
    if word == 'migrate' and len(args) == 2:
        if not REPO_RE.match(args[0]) or not all(REPO_RE.match(r) for r in args[1].split()):
            print(f'trackers.py migrate: owner/name, not {args[0]} {args[1]}', file=err)
            return 2
        line = migrate(args[0], args[1].split())
        if line:
            print(line)
        return 0

    # the words of bosun tracker
    if word == 'list' and not args:
        ts, problems = read()
        rows = [('NAME', 'KIND', 'TRACKER', 'BUILDS IN', 'QUEUES', 'MATE', 'BRIEF')]
        rows += [(t['name'], t['kind'], t['tracker'], ','.join(t['builds_in']), queues(t), 'on' if t['mate'] else 'off',
                  t['brief']) for t in ts]
        for line in table(rows):
            print(line.rstrip())
        if problems:
            print('\nleft out:')
            for x in problems:
                print(f'  {x}')
        return 0
    entries, bad, stray, _ = load()
    p = path()
    if word == 'add':
        if len(args) not in (1, 2):
            print(USAGE, file=err)
            return 2
        repo = args[0]
        if not REPO_RE.match(repo):
            print(f'bosun tracker add: {repo} is not owner/name', file=err)
            return 2
        name = args[1] if len(args) == 2 else name_of(repo)
        if not NAME_RE.match(name):
            print(f'bosun tracker add: a name is [a-z0-9-]+, not {name}', file=err)
            return 2
        why = refusal('label', name)
        if why:
            print(f'bosun tracker add: {why}', file=err)
            return 2
        if any(n == name for n, _ in entries):
            print(f'bosun tracker add: there is a tracker {name} already', file=err)
            return 1
        ts, _ = resolve(entries, bad)
        why = clash(ts, one(name, {'kind': 'github', 'tracker': repo}))
        if why:
            print(f'bosun tracker add: {why.replace("its label", "the label", 1)}', file=err)
            return 1
        entries.append((name, {'kind': 'github', 'tracker': repo}))
        write(p, entries, stray)
        print(f'added tracker {name} (github {repo}) to {p}')
        t = one(name, entries[-1][1])
        if not os.path.isfile(t['brief']):
            print(f"its brief {t['brief']} is not there: nothing is queued from it until it is")
        return 0
    if not args:
        print(USAGE, file=err)
        return 2
    name = args[0]
    i = next((k for k, (n, _) in enumerate(entries) if n == name), None)
    if i is None:
        print(f'bosun tracker {word}: no tracker {name}', file=err)
        return 2
    if word == 'set':
        new = {}
        for kv in args[1:]:
            k, sep, v = kv.partition('=')
            why = refusal(k, v) if sep else f'{kv}: key=value'
            if why:
                print(f'bosun tracker set: {why}', file=err)
                return 2
            new[k] = v.strip()
        if not new:
            print(USAGE, file=err)
            return 2
        if 'label' in new and new['label'] != (entries[i][1].get('label') or name):
            b = busy(name, entries[i][1])
            if b:
                print(f'bosun tracker set: {name} has {", ".join(b)} queued or running; change its label when they '
                      f'have ended', file=err)
                return 1
        raw = {**entries[i][1], **new}
        if raw.get('tracker'):
            others, _ = resolve([e for e in entries if e[0] != name], bad)
            why = clash(others, one(name, raw))
            if why:
                print(f'bosun tracker set: {why.replace("its label", "the label", 1)}', file=err)
                return 1
        entries[i] = (name, raw)
        write(p, entries, stray)
        print(f'set {name} {" ".join(f"{k}={v}" for k, v in new.items())} in {p}')
        return 0
    if word == 'remove' and len(args) == 1:
        b = busy(name, entries[i][1])
        if b:
            print(f'bosun tracker remove: {name} has {", ".join(b)} queued or running; remove it when they have '
                  f'ended', file=err)
            return 1
        del entries[i]
        write(p, entries, stray)
        print(f'removed tracker {name} from {p}')
        return 0
    print(USAGE, file=err)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
