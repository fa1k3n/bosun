#!/usr/bin/env python3
"""A report that waits for the owner, and the pull request it names (#99). Python's standard library only.

A report waits where one of its first 5 lines begins with "waits for the owner", case ignored, after any marks of
Markdown (#, *, >, _, backticks, spaces): the form every brief asks for. "nothing waits for the owner" does not. The
watcher (bosun's finished(), through `waits.py head`) and the page (server.py) read it from LINE, here alone.

A session whose label names no issue (bosun-89, vsc-101) leaves Waits for you when the pull request its report names is
merged or closed. Its report names it with its first link https://github.com/<owner>/<repo>/pull/<n>, else its first
<owner>/<repo>#<n>, else its first "PR #<n>", in the watcher's repository. The watcher's pass runs `waits.py fetch`,
which asks GitHub the state of those pull requests, for the rows of Waits for you with no issue only, and keeps it in
$W/report-prs.tsv, a line each: repository, number, state, mergedAt, closedAt. One known merged or closed is not asked
again. The page reads that file, and asks no network.

A label that names no issue but ends with a number (look-727, fix2-727, main-727) is read as an issue or pull request of
the watched repository where its report names that number as #<n> (#727), not another repository's (#109): the row
leaves when that pull request is merged or closed after the session began, or that issue is closed, as an issue-<n> row
does. The page reads their states from the watcher's issues file and its list of pull requests, and asks no network.
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime

HEAD = 5   # the lines of a report read for it
LINE = re.compile(r'^[#*>_`\s]*waits for the owner', re.I)
PR_LINK = re.compile(r'https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)')
PR_REF = re.compile(r'(?<![\w./#-])([\w.-]+/[\w.-]+)#(\d+)\b')
PR_N = re.compile(r'\bPR #(\d+)\b')
FILE = 'report-prs.tsv'


def line(head):
    """The first of a report's first 5 lines that begins with "waits for the owner"; None where none does."""
    return next((x for x in (head or '').splitlines()[:HEAD] if LINE.match(x)), None)


def waits(head):
    return line(head) is not None


def report_pr(text, repo):
    """The pull request a report names, (repository, number); repo is the watcher's, for "PR #<n>". None where none."""
    for rx in (PR_LINK, PR_REF):
        m = rx.search(text or '')
        if m:
            return m.group(1), int(m.group(2))
    m = PR_N.search(text or '')
    return (repo, int(m.group(1))) if m else None


def label_number(label, text):
    """The number at the end of a label (look-727: 727) where its report names it as #<n> of the watched repository;
    None where the label ends with no number or the report does not name it so."""
    m = re.search(r'-(\d+)$', label or '')
    if not m or not re.search(r'(?<![\w/.#-])#%s\b' % m.group(1), text or ''):
        return None
    return int(m.group(1))


def iso_epoch(s):
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp() if s else None
    except ValueError:
        return None


def lines_of(text):
    out = {}
    for ln in (text or '').splitlines():
        f = ln.split('\t')
        if len(f) >= 5 and f[1].isdigit():
            out[(f[0], int(f[1]))] = f[2:5]
    return out


def parse(text):
    """report-prs.tsv: {(repository, number): {state, merged, closed}}, the times as epochs."""
    return {k: {'state': s, 'merged': iso_epoch(m), 'closed': iso_epoch(c)} for k, (s, m, c) in lines_of(text).items()}


def run_gh(*args):
    r = subprocess.run(['gh', *args], capture_output=True, text=True, errors='replace', timeout=60)
    if r.returncode:
        raise RuntimeError(f'gh {" ".join(args[:2])}: {r.stderr.strip()[:200]}')
    return r.stdout


def fetch(w, refs, dry=False, gh=run_gh):
    """Asks the state of each pull request of refs not yet known merged or closed, and keeps it in <w>/report-prs.tsv,
    with what the file held; written through a temporary file. With dry, it asks the same and writes nothing. It
    returns what it found, "<repo>#<n> <state>" each."""
    p = os.path.join(w, FILE)
    try:
        with open(p, encoding='utf-8') as f:
            kept = lines_of(f.read())
    except OSError:
        kept = {}
    said = []
    for repo, n in dict.fromkeys(refs):
        if (kept.get((repo, n)) or [''])[0] in ('MERGED', 'CLOSED'):
            continue
        try:
            v = json.loads(gh('pr', 'view', str(n), '-R', repo, '--json', 'state,mergedAt,closedAt'))
        except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as e:
            print(f'bosun waits: {repo}#{n} was not read ({e}); the last state is kept', file=sys.stderr)
            continue
        kept[(repo, n)] = [str(v.get('state') or ''), v.get('mergedAt') or '', v.get('closedAt') or '']
        said.append(f'{repo}#{n} {kept[(repo, n)][0]}')
    if said and not dry:
        with open(p + '.new', 'w', encoding='utf-8') as f:
            f.write(''.join(f'{r}\t{n}\t' + '\t'.join(v) + '\n' for (r, n), v in sorted(kept.items())))
        os.replace(p + '.new', p)
    return said


def main(argv):
    if argv[:1] == ['head']:   # a report's first lines on standard input: 0 where it waits, 1 where not
        return 0 if waits(sys.stdin.read()) else 1
    if argv[:1] == ['fetch'] and len(argv) >= 2:
        import server   # the rows of Waits for you, as the page has them (server.py imports this file)
        refs = [server.report_pr_of(r['label']) for r in server.for_you_now() if r.get('issue') is None]
        dry = '-n' in argv[2:]
        for s in fetch(argv[1], [x for x in refs if x], dry=dry):
            if dry:
                print('would: report-prs.tsv: ' + s)
        return 0
    print('usage: waits.py head < report | waits.py fetch <watch dir> [-n]', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
