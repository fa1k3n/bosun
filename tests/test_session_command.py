"""Bosun never starts a model (#143): `bosun session <name> [--on <backend>] [--needs <w>,...] -- <command...>` queues a
session whose window runs the person's command, typed into the window's shell with each word shell-quoted, here or on a
backend over ssh in its checkout; the old form `bosun session <name> <brief>` is refused. Bosun writes no claude settings.
The plans queue runs `wb start planner <plan>` and nothing else. task-spooler, tmux and ssh are test_backends_bosun.py's
stand-ins; no host is reached."""
import os
import subprocess
import unittest

from test_backends_bosun import BOSUN, SSH, Base


class Queue(Base):
    def queued(self):
        with open(os.path.join(self.root, 'queued')) as f:
            return f.read().splitlines()

    def test_the_command_after_the_dashes_is_the_sessions(self):
        r = self.bosun('session', 'look-1', '--', 'my-agent', '--brief', '/var/tmp/b.md', 'two words')
        self.assertEqual((r.returncode, r.stdout), (0, '9\n'), r.stderr)
        self.assertEqual(self.queued(), [BOSUN, 'run-session', 'look-1', '--', 'my-agent', '--brief', '/var/tmp/b.md',
                                         'two words'])

    def test_the_old_form_with_a_brief_is_refused_with_a_usage_line(self):
        r = self.bosun('session', 'issue-20', '/var/tmp/b.md')
        self.assertEqual(r.returncode, 2)
        self.assertIn('bosun session <name> [--on <backend>] [--needs <word>,...] -- <command...>', r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'queued')))

    def test_no_command_after_the_dashes_is_refused(self):
        r = self.bosun('session', 'issue-20', '--')
        self.assertEqual(r.returncode, 2)
        self.assertIn('-- <command...>', r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'queued')))


class RunHere(Base):
    def run_session(self, *args):
        return subprocess.run(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-session "$@"', BOSUN, *args],
                              env={**self.env, 'BOSUN_TEST_ME': 'sessions 50'}, capture_output=True, text=True,
                              timeout=60)

    def test_the_window_runs_the_command_each_word_quoted_and_nothing_else(self):
        r = self.run_session('look-1', '--', 'echo', 'hi there', "it's")
        self.assertEqual(r.returncode, 0, r.stderr)
        acts = self.acts()
        opened = [a for a in acts if a.startswith('tmux new-window')]
        self.assertEqual(len(opened), 1, acts)
        for part in ('-e BOSUN_SESSION=look-1', '-n look-1', f'-c {self.checkout}'):
            self.assertIn(part, opened[0])
        typed = [a for a in acts if a.startswith('tmux send-keys')]
        self.assertEqual(typed, ["tmux send-keys -t @3 -l echo 'hi there' 'it'\\''s'", 'tmux send-keys -t @3 Enter'])
        self.assertFalse([a for a in acts if 'claude' in a], acts)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'claude-settings.json')))


class RunThere(Base):
    def test_on_a_backend_over_ssh_the_command_runs_in_its_checkout_and_the_brief_is_copied(self):
        self.backends('nuc.host=local\nnuc.sessions=1\nlaptop.host=me@laptop\nlaptop.checkouts=/srv\n')
        self.host('me@laptop')
        self.checked('laptop')
        brief = os.path.join(self.root, 'reports', 'look-1-brief.md')   # as bosun enqueue writes it
        self.write(brief, 'Do the thing.\n')
        r = subprocess.run(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-session "$@"', BOSUN,
                            'look-1', '--', 'my-agent', brief], env={**self.env, 'BOSUN_TEST_ME': 'sessions 50'},
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.root, 'copied')) as f:
            self.assertEqual(f.read(), 'Do the thing.\n')
        remote = [a for a in self.acts() if a.startswith(f'{SSH} me@laptop ')]
        self.assertTrue(remote[0].endswith(f'cat > {brief}'), remote)
        opened = [a for a in remote if 'new-window' in a][0]
        self.assertIn('-c /srv/watchbill', opened)
        self.assertTrue(any(f'send-keys -t @7 -l \'my-agent {brief}\'' in a for a in remote), remote)
        self.assertFalse([a for a in remote if 'claude' in a], remote)

    def test_a_session_with_no_brief_copies_nothing(self):
        self.backends('nuc.host=local\nnuc.sessions=1\nlaptop.host=me@laptop\nlaptop.checkouts=/srv\n')
        self.host('me@laptop')
        self.checked('laptop')
        r = subprocess.run(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-session "$@"', BOSUN,
                            'look-2', '--', 'echo', 'hi'], env={**self.env, 'BOSUN_TEST_ME': 'sessions 50'},
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse([a for a in self.acts() if 'cat >' in a])
        self.assertTrue(any("send-keys -t @7 -l 'echo hi'" in a for a in self.acts()), self.acts())


class Plans(Base):
    def test_a_planner_round_runs_wb_start_planner_and_nothing_else(self):
        r = self.bosun('run-plan', 'plan-20', '20-some-plan')
        self.assertEqual(r.returncode, 0, r.stderr)
        typed = [a for a in self.acts() if a.startswith('tmux send-keys')]
        self.assertEqual(len(typed), 2, typed)
        self.assertEqual(typed[1], 'tmux send-keys -t @3 Enter')
        # under a sh that writes its exit status down (#173), and nothing else
        self.assertRegex(typed[0], r"^tmux send-keys -t @3 -l sh -c '[^']*' \S+ wb start planner 20-some-plan$")


class Help(Base):
    def test_statusline_is_for_a_persons_own_claude_code_settings(self):
        r = self.bosun('--help')
        line = next(x for x in r.stdout.splitlines() if x.startswith('bosun statusline'))
        rest = r.stdout[r.stdout.index(line):].split('\nbosun ', 1)[0]
        self.assertIn('your own Claude Code settings', ' '.join(rest.split()))
        self.assertNotIn('the sessions bosun starts use it', ' '.join(rest.split()))


if __name__ == '__main__':
    unittest.main()
