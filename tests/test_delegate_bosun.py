"""bosun delegate (#113): start opens the window delegate (as run-session opens one) and types the brief; check runs the
check now and types each change into that window once, as a line of the watcher's log too; the watcher's pass checks
when one is due; stop sets it off and closes the window; `bosun delegate` says the state. tmux, gh and task-spooler are
stand-ins: tmux writes what it was asked to a file, gh answers from files of the test's own; nothing real is asked."""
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
case $1 in
  -l) echo 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]' ;;
  -S) [ $# = 1 ] && echo 2 ;;
esac
''',
    'tmux': '''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
case $1 in
  list-windows) cat "$BOSUN_ROOT/windows" 2>/dev/null ;;
  new-window) echo delegate >> "$BOSUN_ROOT/windows"; echo @7 ;;
  kill-window) : > "$BOSUN_ROOT/windows" ;;
  display-message) exit 1 ;;
esac
''',
    'hostname': '#!/bin/sh\necho buildhost\n',
    # gh: the open pull requests of a repository from prs-<name>.json; everything else answers nothing
    'gh': '''#!/bin/sh
echo "gh $*" >> "$BOSUN_ROOT/gh-asked"
case "$1 $2" in
  "auth token") echo bot-token; exit 0 ;;
  "pr list") for a; do case $prev in -R) r=${a##*/} ;; esac; prev=$a; done
             case "$*" in *statusCheckRollup*) cat "$BOSUN_ROOT/prs-$r.json" 2>/dev/null || echo '[]' ;; esac; exit 0 ;;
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
                   'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_REPO': 'example/watchbill', 'BOSUN_BOT': 'the-bot',
                   'BOSUN_CONFIG': os.path.join(cls.dir, 'config'), 'BOSUN_PROC': NO_PROC, 'BOSUN_DELEGATE_WAIT': '0',
                   'BOSUN_STOP_WAIT': '0', 'BOSUN_CHECKOUT': os.path.join(cls.dir, 'no-checkout')}
        # the First Mate's repositories are the trackers' (#132)
        with open(os.path.join(cls.dir, 'config', 'trackers'), 'w') as f:
            f.write('watchbill.tracker=example/watchbill\nwatchbill.label=issue\n'
                    'bosun.tracker=example/bosun\nbosun.issues=off\nbosun.reviews=off\n'
                    'watchbill-vscode.tracker=example/watchbill-vscode\nwatchbill-vscode.issues=off\n'
                    'watchbill-vscode.reviews=off\n')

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

    def bosun(self, *args):
        return subprocess.run([BOSUN, *args], env={**self.env, 'BOSUN_ROOT': self.root, 'BOSUN_REPORTS': self.reports},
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
        r = self.bosun('delegate', 'start', '757', '758')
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
        r = self.bosun('delegate', 'start', '757;x')
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'delegate.json')))
        self.assertEqual(self.acts(), [])

    def test_start_is_refused_without_its_brief(self):
        os.remove(os.path.join(self.reports, 'delegate-brief.md'))
        r = self.bosun('delegate', 'start', '757')
        self.assertEqual(r.returncode, 1)
        self.assertIn('delegate-brief.md', r.stderr)
        self.assertEqual(self.acts(), [])

    def test_start_is_refused_where_a_window_delegate_is_open(self):
        with open(os.path.join(self.root, 'windows'), 'w') as f:
            f.write('delegate\n')
        r = self.bosun('delegate', 'start', '757')
        self.assertEqual(r.returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'delegate.json')))

    def test_check_types_a_change_into_the_window_once(self):
        self.bosun('delegate', 'start', '757')
        self.prs('watchbill', CONFLICTING)
        start = len(self.typed())
        r = self.bosun('delegate', 'check')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.typed()[start:], ['tmux send-keys -t watchbill:delegate -l [bosun] watchbill#769 CONFLICTING',
                                                'tmux send-keys -t watchbill:delegate Enter'])
        self.assertIn('delegate: sent [bosun] watchbill#769 CONFLICTING', self.logged())
        self.bosun('delegate', 'check')
        self.assertEqual(len(self.typed()), start + 2)

    def test_with_no_window_nothing_is_typed(self):
        self.bosun('delegate', 'start', '757')
        open(os.path.join(self.root, 'windows'), 'w').close()
        self.prs('watchbill', CONFLICTING)
        start = len(self.typed())
        self.bosun('delegate', 'check')
        self.assertEqual(self.typed()[start:], [])
        self.assertIn('not there', self.state()['result'])

    def test_the_watchers_pass_checks_when_one_is_due(self):
        self.bosun('delegate', 'start', '757')
        self.prs('watchbill', CONFLICTING)
        start = len(self.typed())
        self.bosun('watch')
        self.assertEqual(self.typed()[start:][0], 'tmux send-keys -t watchbill:delegate -l [bosun] watchbill#769 CONFLICTING')
        os.remove(os.path.join(self.root, 'gh-asked'))
        self.bosun('watch')   # not due again for 4 minutes: GitHub is not asked for it
        with open(os.path.join(self.root, 'gh-asked')) as f:
            self.assertNotIn('statusCheckRollup', f.read())

    def test_the_watchers_pass_does_nothing_while_it_is_off(self):
        self.prs('watchbill', CONFLICTING)
        self.bosun('watch')
        self.assertEqual(self.typed(), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, 'delegate.json')))

    def test_a_dry_pass_types_and_writes_nothing(self):
        self.bosun('delegate', 'start', '757')
        self.prs('watchbill', CONFLICTING)
        before, start = self.state(), len(self.typed())
        r = self.bosun('watch', '-n')
        self.assertIn('would: delegate: sent [bosun] watchbill#769 CONFLICTING', r.stdout.splitlines())
        self.assertEqual(self.typed()[start:], [])
        self.assertEqual(self.state(), before)

    def test_stop_sets_it_off_and_closes_the_window(self):
        self.bosun('delegate', 'start', '757')
        r = self.bosun('delegate', 'stop')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.state()['on'])
        self.assertTrue(any(a.startswith('tmux kill-window -t watchbill:delegate') for a in self.acts()), self.acts())
        self.assertIn('tmux send-keys -t watchbill:delegate -l /exit', self.acts())

    def test_bosun_delegate_says_the_state(self):
        r = self.bosun('delegate')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], 'Mate: off')
        self.bosun('delegate', 'start', '757')
        self.assertIn('Mate: on since', self.bosun('delegate').stdout)

    def test_a_word_it_does_not_know_is_refused(self):
        self.assertEqual(self.bosun('delegate', 'begin').returncode, 2)


if __name__ == '__main__':
    unittest.main()
