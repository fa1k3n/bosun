"""wbq delegate (#113): start opens the window delegate (as run-session opens one) and types the brief; check runs the
check now and types each change into that window once, as a line of the watcher's log too; the watcher's pass checks
when one is due; stop sets it off and closes the window; `wbq delegate` says the state. tmux, gh and task-spooler are
stand-ins: tmux writes what it was asked to a file, gh answers from files of the test's own; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from helpers import NO_PROC, REPO, WEB

WBQ = os.path.join(REPO, 'wbq')
FAKES = {
    'tsp': '''#!/bin/sh
case $1 in
  -l) echo 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]' ;;
  -S) [ $# = 1 ] && echo 2 ;;
esac
''',
    'tmux': '''#!/bin/sh
echo "tmux $*" >> "$WBQ_ROOT/acts"
case $1 in
  list-windows) cat "$WBQ_ROOT/windows" 2>/dev/null ;;
  new-window) echo delegate >> "$WBQ_ROOT/windows"; echo @7 ;;
  kill-window) : > "$WBQ_ROOT/windows" ;;
  display-message) exit 1 ;;
esac
''',
    'hostname': '#!/bin/sh\necho buildhost\n',
    # gh: the open pull requests of a repository from prs-<name>.json; everything else answers nothing
    'gh': '''#!/bin/sh
echo "gh $*" >> "$WBQ_ROOT/gh-asked"
case "$1 $2" in
  "auth token") echo bot-token; exit 0 ;;
  "pr list") for a; do case $prev in -R) r=${a##*/} ;; esac; prev=$a; done
             case "$*" in *statusCheckRollup*) cat "$WBQ_ROOT/prs-$r.json" 2>/dev/null || echo '[]' ;; esac; exit 0 ;;
  "issue view") echo '{"state": "OPEN"}'; exit 0 ;;
  "issue list") case "$*" in *createdAt*) echo '[]' ;; esac; exit 0 ;;
  "api -X") echo '{"items": []}'; exit 0 ;;
esac
exit 0
''',
    'git': '#!/bin/sh\nexit 1\n',
}
CONFLICTING = [{'number': 769, 'isDraft': True, 'mergeable': 'CONFLICTING', 'url': 'u', 'statusCheckRollup': [],
                'latestReviews': []}]


class Delegate(unittest.TestCase):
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
        cls.env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': cls.dir, 'TZ': 'UTC',
                   'LC_ALL': 'C', 'WBQ_WEB_DIR': WEB, 'WBQ_REPO': 'example/watchbill', 'WBQ_BOT': 'the-bot',
                   'WBQ_CONFIG': os.path.join(cls.dir, 'config'), 'WBQ_PROC': NO_PROC, 'WBQ_DELEGATE_WAIT': '0',
                   'WBQ_STOP_WAIT': '0', 'WBQ_CHECKOUT': os.path.join(cls.dir, 'no-checkout'),
                   'WBQ_DELEGATE_REPOS': 'example/watchbill example/bosun example/watchbill-vscode'}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.root = tempfile.mkdtemp(dir=self.dir)
        self.reports = os.path.join(self.root, 'reports')
        os.makedirs(self.reports)
        os.makedirs(os.path.join(self.root, 'watch'))
        with open(os.path.join(self.root, 'watch', 'since'), 'w') as f:
            f.write('2026-12-09T08:00:00+00:00\n')
        with open(os.path.join(self.reports, 'delegate-brief.md'), 'w') as f:
            f.write('the brief\n')

    def wbq(self, *args):
        return subprocess.run([WBQ, *args], env={**self.env, 'WBQ_ROOT': self.root, 'WBQ_REPORTS': self.reports},
                              capture_output=True, text=True, timeout=60)

    def acts(self):
        try:
            with open(os.path.join(self.root, 'acts')) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def typed(self):
        return [a for a in self.acts() if a.startswith('tmux send-keys')]

    def state(self):
        with open(os.path.join(self.root, 'delegate.json')) as f:
            return json.load(f)

    def logged(self):
        try:
            with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
                return [ln.split(' ', 1)[1] for ln in f.read().splitlines() if re.match(r'^\d{4}-\d\d-\d\dT', ln)]
        except OSError:
            return []

    def prs(self, name, prs):
        with open(os.path.join(self.root, f'prs-{name}.json'), 'w') as f:
            json.dump(prs, f)

    def test_start_opens_the_window_and_types_the_brief(self):
        r = self.wbq('delegate', 'start', '757', '758')
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        self.assertTrue(st['on'])
        self.assertEqual(st['issues'], [757, 758])
        acts = self.acts()
        self.assertTrue(any(a.startswith('tmux new-window') and '-n delegate' in a for a in acts), acts)
        self.assertIn('tmux send-keys -t @7 -l Read ' + os.path.join(self.reports, 'delegate-brief.md') + ' and run it.', acts)
        self.assertTrue(any('claude --model opus' in a for a in acts), acts)
        self.assertTrue(any(ln.startswith('delegate: on') for ln in self.logged()), self.logged())

    def test_start_is_refused_for_issues_other_than_numbers(self):
        r = self.wbq('delegate', 'start', '757;x')
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'delegate.json')))
        self.assertEqual(self.acts(), [])

    def test_start_is_refused_without_its_brief(self):
        os.remove(os.path.join(self.reports, 'delegate-brief.md'))
        r = self.wbq('delegate', 'start', '757')
        self.assertEqual(r.returncode, 1)
        self.assertIn('delegate-brief.md', r.stderr)
        self.assertEqual(self.acts(), [])

    def test_start_is_refused_where_a_window_delegate_is_open(self):
        with open(os.path.join(self.root, 'windows'), 'w') as f:
            f.write('delegate\n')
        r = self.wbq('delegate', 'start', '757')
        self.assertEqual(r.returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'delegate.json')))

    def test_check_types_a_change_into_the_window_once(self):
        self.wbq('delegate', 'start', '757')
        self.prs('watchbill', CONFLICTING)
        start = len(self.typed())
        r = self.wbq('delegate', 'check')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.typed()[start:], ['tmux send-keys -t watchbill:delegate -l [bosun] watchbill#769 CONFLICTING',
                                                'tmux send-keys -t watchbill:delegate Enter'])
        self.assertIn('delegate: sent [bosun] watchbill#769 CONFLICTING', self.logged())
        self.wbq('delegate', 'check')
        self.assertEqual(len(self.typed()), start + 2)

    def test_with_no_window_nothing_is_typed(self):
        self.wbq('delegate', 'start', '757')
        open(os.path.join(self.root, 'windows'), 'w').close()
        self.prs('watchbill', CONFLICTING)
        start = len(self.typed())
        self.wbq('delegate', 'check')
        self.assertEqual(self.typed()[start:], [])
        self.assertIn('not there', self.state()['result'])

    def test_the_watchers_pass_checks_when_one_is_due(self):
        self.wbq('delegate', 'start', '757')
        self.prs('watchbill', CONFLICTING)
        start = len(self.typed())
        self.wbq('watch')
        self.assertEqual(self.typed()[start:][0], 'tmux send-keys -t watchbill:delegate -l [bosun] watchbill#769 CONFLICTING')
        os.remove(os.path.join(self.root, 'gh-asked'))
        self.wbq('watch')   # not due again for 4 minutes: GitHub is not asked for it
        with open(os.path.join(self.root, 'gh-asked')) as f:
            self.assertNotIn('statusCheckRollup', f.read())

    def test_the_watchers_pass_does_nothing_while_it_is_off(self):
        self.prs('watchbill', CONFLICTING)
        self.wbq('watch')
        self.assertEqual(self.typed(), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, 'delegate.json')))

    def test_a_dry_pass_types_and_writes_nothing(self):
        self.wbq('delegate', 'start', '757')
        self.prs('watchbill', CONFLICTING)
        before, start = self.state(), len(self.typed())
        r = self.wbq('watch', '-n')
        self.assertIn('would: delegate: sent [bosun] watchbill#769 CONFLICTING', r.stdout.splitlines())
        self.assertEqual(self.typed()[start:], [])
        self.assertEqual(self.state(), before)

    def test_stop_sets_it_off_and_closes_the_window(self):
        self.wbq('delegate', 'start', '757')
        r = self.wbq('delegate', 'stop')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.state()['on'])
        self.assertTrue(any(a.startswith('tmux kill-window -t watchbill:delegate') for a in self.acts()), self.acts())
        self.assertIn('tmux send-keys -t watchbill:delegate -l /exit', self.acts())

    def test_wbq_delegate_says_the_state(self):
        r = self.wbq('delegate')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], 'Agent delegation: off')
        self.wbq('delegate', 'start', '757')
        self.assertIn('Agent delegation: on since', self.wbq('delegate').stdout)

    def test_a_word_it_does_not_know_is_refused(self):
        self.assertEqual(self.wbq('delegate', 'begin').returncode, 2)


if __name__ == '__main__':
    unittest.main()
