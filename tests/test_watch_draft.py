"""The watcher and a draft pull request that no longer merges with main (#87): where a session of its issue is running
in a window, one line is typed into that window, once for each head, and the log says so. Where none runs, the draft
waits for its next session. A ready pull request that no longer merges still queues its issue, as before.
task-spooler, tmux and gh are stand-ins: gh answers the open pull requests that no longer merge from a file of the test's own,
and tmux writes what it was asked to a file; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from helpers import NO_PROC, REPO, WEB

BOSUN = os.path.join(REPO, 'bosun')
FAKES = {
    'tsp': '''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock); s=$BOSUN_ROOT/tsp
case $1 in
  -l) cat "$s/$q-l.txt" 2>/dev/null || echo 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]' ;;
  -i) cat "$s/$q-i-$2.txt" 2>/dev/null ;;
  -S) [ $# = 1 ] && echo 2 ;;
  *) echo "tsp $q $*" >> "$BOSUN_ROOT/acts" ;;
esac
''',
    'tmux': '''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
case $1 in
  list-windows) cat "$BOSUN_ROOT/windows" 2>/dev/null ;;
  capture-pane) echo "a window" ;;
esac
''',
    'hostname': '#!/bin/sh\necho buildhost\n',
    'gh': '''#!/bin/sh
case "$1 $2" in
  "auth token") echo bot-token; exit 0 ;;
  "issue view") echo "OPEN the-bot"; exit 0 ;;
esac
case "$*" in *isDraft*) ;; *) exit 0 ;; esac
[ -f "$BOSUN_ROOT/open-prs.json" ] || exit 0
exec python3 -c 'import json, sys
for p in json.load(open(sys.argv[1])):
    if p["mergeable"] == "CONFLICTING":
        print(p["number"], p["headRefName"], p["headRefOid"], str(p["isDraft"]).lower())' "$BOSUN_ROOT/open-prs.json"
''',
    'git': '#!/bin/sh\nexit 1\n',
}
INFO = 'Command: <the command>\nSlots required: 1\nEnqueue time: Wed Dec  9 08:50:00 2026\n' \
       'Start time: Wed Dec  9 09:00:00 2026\nTime running: 3600.250000s\n'
TOLD = ('From the watcher: PR #{pr} no longer merges with main, so no checks will run on it. Merge origin/main into '
        '{br} (never rebase), resolve keeping both sides, test, push, then wait for CI. A conflict whose right result '
        'is not clear goes to the owner.')


class Draft(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        bin_ = os.path.join(cls.dir, 'bin')
        os.makedirs(bin_)
        for name, text in FAKES.items():
            with open(os.path.join(bin_, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(bin_, name), 0o755)
        os.makedirs(os.path.join(cls.dir, 'config'))
        with open(os.path.join(cls.dir, 'config', 'enqueue.md'), 'w') as f:   # the tracker's brief (#132): it queues
            f.write('Issue {n}.\n')
        # the tracker as there is none, with the command its sessions run: Bosun supplies none (#143)
        with open(os.path.join(cls.dir, 'config', 'trackers'), 'w') as f:
            f.write('repo.tracker=example/repo\nrepo.label=issue\nrepo.brief=enqueue.md\nrepo.command=echo {brief}\n')
        cls.env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': cls.dir, 'TZ': 'UTC',
                   'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_REPO': 'example/repo', 'BOSUN_BOT': 'the-bot',
                   'BOSUN_CONFIG': os.path.join(cls.dir, 'config'), 'BOSUN_PROC': NO_PROC,
                   'BOSUN_CHECKOUT': os.path.join(cls.dir, 'no-checkout')}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.root = tempfile.mkdtemp(dir=self.dir)
        for d in ('tsp', 'reports', 'watch'):
            os.makedirs(os.path.join(self.root, d))
        # the watcher has run before: it lists no merged piece's leftovers on this pass
        with open(os.path.join(self.root, 'watch', 'since'), 'w') as f:
            f.write('2026-12-09T08:00:00+00:00\n')

    def sessions(self, *jobs):
        """Sessions s60, s61, ... of these (label, state), each with a window when it runs."""
        lines = ['ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/2]']
        windows = []
        for i, (label, state) in enumerate(jobs):
            out = f'/var/tmp/bosun/ts-out.A{i}                        ' if state == 'running' else '(file)' + ' ' * 39
            lines.append(f'{60 + i}   {state:<10} {out}[{label}]/home/user/.local/bin/bosun run-session {label} '
                         f'/var/tmp/{label}-brief.md')
            with open(os.path.join(self.root, 'tsp', f'sessions-i-{60 + i}.txt'), 'w') as f:
                f.write(INFO)
            if state == 'running':
                windows.append(label)
        with open(os.path.join(self.root, 'tsp', 'sessions-l.txt'), 'w') as f:
            f.write('\n'.join(lines) + '\n')
        with open(os.path.join(self.root, 'windows'), 'w') as f:
            f.write(''.join(w + '\n' for w in ['home', *windows]))

    def prs(self, *prs):
        """The open pull requests, as gh pr list --json gives them: (number, branch, head, draft, mergeable)."""
        with open(os.path.join(self.root, 'open-prs.json'), 'w') as f:
            json.dump([{'number': n, 'headRefName': br, 'headRefOid': head, 'isDraft': draft, 'mergeable': m}
                       for n, br, head, draft, m in prs], f)

    def watch(self, *args):
        r = subprocess.run([BOSUN, 'watch', *args], env={**self.env, 'BOSUN_ROOT': self.root,
                           'BOSUN_REPORTS': os.path.join(self.root, 'reports')}, capture_output=True, text=True,
                           timeout=60)
        return r

    def typed(self):
        """What was typed into a window: send-keys, in order."""
        try:
            with open(os.path.join(self.root, 'acts')) as f:
                return [a for a in f.read().splitlines() if a.startswith('tmux send-keys')]
        except OSError:
            return []

    def logged(self):
        try:
            with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
                return [ln.split(' ', 1)[1] for ln in f.read().splitlines()
                        if re.match(r'^\d{4}-\d\d-\d\dT', ln) and ' PR #' in ln]
        except OSError:
            return []

    def told(self, pr, br, n):
        return [f'tmux send-keys -t watchbill:issue-{n} -l {TOLD.format(pr=pr, br=br)}',
                f'tmux send-keys -t watchbill:issue-{n} Enter']

    def test_a_running_session_is_told_its_draft_no_longer_merges(self):
        self.sessions(('issue-5', 'running'))
        self.prs((41, 'issue-5-some-words', 'a' * 40, True, 'CONFLICTING'))
        self.watch()
        self.assertEqual(self.typed(), self.told(41, 'issue-5-some-words', 5))
        self.assertEqual(self.logged(), ['example/repo PR #41: no longer merges with main; told issue-5'])

    def test_it_is_told_once_for_each_head(self):
        self.sessions(('issue-5', 'running'))
        self.prs((41, 'issue-5-some-words', 'a' * 40, True, 'CONFLICTING'))
        self.watch()
        self.watch()
        self.assertEqual(self.typed(), self.told(41, 'issue-5-some-words', 5))
        self.assertEqual(len(self.logged()), 1)
        self.prs((41, 'issue-5-some-words', 'b' * 40, True, 'CONFLICTING'))   # a new head that still does not merge
        self.watch()
        self.assertEqual(self.typed(), self.told(41, 'issue-5-some-words', 5) * 2)
        self.assertEqual(len(self.logged()), 2)

    def test_a_draft_with_no_running_session_waits(self):
        for jobs in ((), (('issue-5', 'queued'),), (('issue-6', 'running'),)):
            with self.subTest(jobs=jobs):
                self.setUp()
                self.sessions(*jobs)
                self.prs((41, 'issue-5-some-words', 'a' * 40, True, 'CONFLICTING'))
                self.watch()
                self.assertEqual(self.typed(), [])
                self.assertEqual(self.logged(), [])

    def test_a_draft_that_merges_is_not_told(self):
        self.sessions(('issue-5', 'running'))
        self.prs((41, 'issue-5-some-words', 'a' * 40, True, 'MERGEABLE'))
        self.watch()
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.logged(), [])

    def test_a_dry_pass_types_and_writes_nothing(self):
        self.sessions(('issue-5', 'running'))
        self.prs((41, 'issue-5-some-words', 'a' * 40, True, 'CONFLICTING'))
        w = os.path.join(self.root, 'watch')
        before = sorted(os.listdir(w))
        r = self.watch('-n')
        self.assertIn('would: example/repo PR #41: no longer merges with main; told issue-5', r.stdout.splitlines())
        self.assertEqual(self.typed(), [])
        self.assertEqual(sorted(os.listdir(w)), before)

    def test_a_ready_pull_request_still_queues_its_issue(self):
        self.sessions()
        self.prs((42, 'issue-7-other-words', 'c' * 40, False, 'CONFLICTING'))
        r = self.watch('-n')
        self.assertIn('would: example/repo PR #42: no longer merges with main; queued issue-7 to bring main in', r.stdout.splitlines())
        self.assertNotIn('told', r.stdout)
        self.assertEqual(self.typed(), [])

    def test_a_ready_pull_request_whose_session_runs_is_not_told(self):
        self.sessions(('issue-7', 'running'))
        self.prs((42, 'issue-7-other-words', 'c' * 40, False, 'CONFLICTING'))
        self.watch()
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.logged(), [])


if __name__ == '__main__':
    unittest.main()
