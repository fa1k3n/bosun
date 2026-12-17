"""The window of a session and of a planner round where no tmux server runs (#152): the job makes the tmux session
watchbill, with its window home in the checkout, here and on a backend over ssh alike; and a window that cannot be opened
is said on the job's line and by bosun out. The queues are real task-spoolers under the test's own BOSUN_ROOT, as in
test_run.py. Made runs against a real tmux, whose servers have their sockets under the test's own folder (TMUX_TMPDIR),
TMUX unset: the server of the person who runs the tests is never asked. Refused has a stand-in of tmux that fails. ssh is
a stand-in that runs its line here, with a tmux of its own ("the laptop"); no host is reached."""
import json
import os
import shutil
import subprocess
import time
import unittest

import test_run
from test_run import BOSUN

# Not skipped in silence: the checks of a pull request install tmux, and fail here where they do not.
TMUX = shutil.which('tmux') or os.environ.get('CI')
SSH = '''#!/bin/sh
while :; do case $1 in -o) shift 2 ;; *) break ;; esac; done
shift
[ ! -e "$BOSUN_ROOT/asleep" ] || { echo "ssh: connect to host laptop port 22: No route to host" >&2; exit 255; }
TMUX_TMPDIR=$BOSUN_ROOT/laptop; export TMUX_TMPDIR
exec sh -c "$*"
'''
# tmux as it answers: $BOSUN_ROOT/tmux-<command> holds the message a command fails with, taken away by the file
# tmux-<command>.once after the first time. Where has-session fails and no new-session went well, no server runs.
FAILS = '''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
f=$BOSUN_ROOT/tmux-$1
if [ -e "$f" ]; then cat "$f" >&2; [ ! -e "$f.once" ] || rm "$f"; exit 1; fi
case $1 in
  new-session) : > "$BOSUN_ROOT/made" ;;
  new-window) [ ! -e "$BOSUN_ROOT/tmux-has-session" ] || [ -e "$BOSUN_ROOT/made" ] || { cat "$BOSUN_ROOT/tmux-has-session" >&2; exit 1; }
              echo "@3 4242 4000" ;;
esac
'''
# wb start planner: it says what it was asked, and the round runs until its window is gone, or the file round-ends holds its
# exit status (#173).
WB = '''#!/bin/sh
echo "wb $*" > "$BOSUN_ROOT/wb-ran"
until [ -s "$BOSUN_ROOT/round-ends" ]; do sleep 0.1; done
exit "$(cat "$BOSUN_ROOT/round-ends")"
'''
GONE = 'no server running on /tmp/tmux-1000/default'
DENIED = 'error connecting to /tmp/tmux-1000/default (Permission denied)'


class Base(test_run.Base):
    TMUX = None   # a stand-in's text, or None for the real one

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, text in (('ssh', SSH), ('wb', WB), ('tmux', cls.TMUX)):
            p = os.path.join(cls.bin, name)
            if text is None:
                os.unlink(p)
                continue
            with open(p, 'w') as f:
                f.write(text)
            os.chmod(p, 0o755)

    def setUp(self):
        super().setUp()
        self.checkout = self.env['BOSUN_CHECKOUT']
        self.there = os.path.join(self.root, 'srv', 'watchbill')
        for d in (self.checkout, self.there, os.path.join(self.root, 'here'), os.path.join(self.root, 'laptop')):
            os.makedirs(d)
        self.write('config/resources', 'builds_slots=1\nsessions_slots=2\nplans_slots=1\n')
        self.tsp('-S', '2')
        self.env['TMUX_TMPDIR'] = os.path.join(self.root, 'here')
        self.assertNotIn('TMUX', self.env)

    def write(self, name, text):
        with open(os.path.join(self.root, name), 'w') as f:
            f.write(text)

    def laptop(self):
        """Every session goes to the backend laptop, over ssh."""
        self.write('config/backends', f'nuc.host=local\nnuc.sessions=0\nlaptop.host=me@laptop\nlaptop.sessions=2\n'
                                      f'laptop.checkouts={self.root}/srv\n')
        d = os.path.join(self.root, 'backends', 'laptop')
        os.makedirs(d)
        t = int(time.time())
        self.write(f'backends/laptop/check-{t}.json', json.dumps({'t': t, 'reachable': True, 'wb': 'wb 0.14.0',
                                                                  'matches': True, 'os': 'fedora 45', 'found': [],
                                                                  'load': 0.2, 'cores': 4}))

    def session(self, name, *command, env=None):
        r = self.bosun('session', name, '--', *command, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return int(r.stdout)

    def plan(self, n, plan):
        r = subprocess.run(['tsp', '-L', f'plan-{n}', BOSUN, 'run-plan', f'plan-{n}', plan], capture_output=True,
                           text=True, timeout=10,
                           env={**self.env, 'TS_SOCKET': os.path.join(self.root, 'plans.sock'), 'TMPDIR': self.root})
        self.assertEqual(r.returncode, 0, r.stderr)
        return int(r.stdout)

    def exit_of(self, job, queue='sessions'):
        """The exit status of a job, once it has ended."""
        def ended():
            state, rest = self.listing(queue)[job]
            return state == 'finished' and rest.split()[1]
        return self.until(ended)

    def output(self, job, queue='sessions'):
        with open(self.listing(queue)[job][1].split()[0]) as f:
            return f.read()


class Real(Base):
    """Against a real tmux, with servers of the test's own."""

    def tearDown(self):
        # the servers of this test alone, each by its socket; their windows gone, the jobs end
        for where in ('here', 'laptop'):
            if os.path.exists(self.socket(where)):
                self.tmux('kill-server', where=where)
        super().tearDown()

    def socket(self, where='here'):
        return os.path.join(self.root, where, f'tmux-{os.getuid()}', 'default')

    def tmux(self, *args, where='here'):
        env = {**self.env, 'TMUX_TMPDIR': os.path.join(self.root, where)}
        return subprocess.run(['tmux', '-S', self.socket(where), *args], env=env, capture_output=True, text=True,
                              timeout=10)

    def setUp(self):
        super().setUp()
        self.write('.tmux.conf', 'set -g default-command "exec sh"\n')   # no profile of the machine's moves the PATH
        for where in ('here', 'laptop'):
            self.assertLess(len(self.socket(where)), 100)   # a socket's path holds 107
            os.makedirs(os.path.dirname(self.socket(where)), 0o700)   # tmux -S makes no folder

    def own(self, session):
        """A session of the person's, with a window mine, there before the job."""
        r = self.tmux('new-session', '-d', '-s', session, '-n', 'mine', '-c', self.root)
        self.assertEqual(r.returncode, 0, r.stderr)

    def windows(self, session='watchbill', where='here'):
        r = self.tmux('list-windows', '-t', f'={session}', '-F', '#{window_name}', where=where)
        return r.stdout.split()

    def ran(self, name, job, queue='sessions'):
        """What the window's command wrote to the file, or the failure of its job at once, with why."""
        p = os.path.join(self.root, name)

        def there():
            state, rest = self.listing(queue)[job]
            if state == 'finished':
                self.fail(f'the job ended, exit {rest.split()[1]}: {self.output(job, queue)}')
            return os.path.exists(p) and os.path.getsize(p)
        self.until(there)
        with open(p) as f:
            return f.read()


@unittest.skipUnless(TMUX, 'tmux is not installed')
class Made(Real):
    def test_with_no_server_a_session_makes_watchbill_with_home_and_runs(self):
        self.assertFalse(os.path.exists(self.socket()))
        job = self.session('look-1', 'sh', '-c', 'echo "$BOSUN_SESSION in $(pwd)" > "$HOME/ran"')
        self.assertEqual(self.ran('ran', job), f'look-1 in {self.checkout}\n')
        self.assertIn('watchbill: 2 windows', self.tmux('ls').stdout)
        self.assertEqual(self.windows(), ['home', 'look-1'])
        self.assertEqual(self.tmux('display-message', '-p', '-t', '=watchbill:home', '#{pane_current_path}').stdout,
                         self.checkout + '\n')
        # its window closed, the job ends well, and the server it started outlives it
        self.tmux('kill-window', '-t', '=watchbill:=look-1')
        self.assertEqual(self.exit_of(job), '0')
        self.assertEqual(self.windows(), ['home'])

    def test_the_persons_later_windows_have_nothing_of_the_jobs_environment(self):
        # queued from inside another session's window, which a build's label and the page's load are read from
        job = self.session('look-1', 'sh', '-c', 'echo "$BOSUN_SESSION" > "$HOME/ran"',
                           env={'BOSUN_SESSION': 'other', 'BOSUN_JOB': 's7'})
        self.assertEqual(self.ran('ran', job), 'look-1\n')
        self.tmux('new-window', '-d', '-t', '=watchbill:', 'env > "$HOME/later.part"; mv "$HOME/later.part" "$HOME/later"')
        names = {x.split('=', 1)[0] for x in self.ran('later', job).splitlines()}
        self.assertIn('HOME', names)
        self.assertEqual(names & {'TS_SOCKET', 'TMPDIR', 'BOSUN_SESSION', 'BOSUN_JOB'}, set())

    def test_a_session_watchbill_that_is_there_is_left_as_it_is(self):
        self.own('watchbill')
        before = self.tmux('list-windows', '-a', '-F', '#{session_id} #{window_id} #{window_name} #{pane_pid}').stdout
        job = self.session('look-1', 'sh', '-c', 'echo hi > "$HOME/ran"')
        self.assertEqual(self.ran('ran', job), 'hi\n')
        after = self.tmux('list-windows', '-a', '-F', '#{session_id} #{window_id} #{window_name} #{pane_pid}').stdout
        self.assertTrue(before and after.startswith(before), (before, after))
        self.assertEqual(self.windows(), ['mine', 'look-1'])

    def test_a_session_of_a_longer_name_is_not_watchbill(self):
        self.own('watchbill-x')
        job = self.session('look-1', 'sh', '-c', 'echo hi > "$HOME/ran"')
        self.assertEqual(self.ran('ran', job), 'hi\n')
        self.assertEqual((self.windows(), self.windows('watchbill-x')), (['home', 'look-1'], ['mine']))

    def test_two_sessions_at_once_with_no_server_both_run(self):
        jobs = [self.session(f'look-{i}', 'sh', '-c', f'echo {i} > "$HOME/ran-{i}"') for i in (1, 2)]
        for i, job in zip((1, 2), jobs):
            self.assertEqual(self.ran(f'ran-{i}', job), f'{i}\n')
        self.assertEqual(sorted(self.windows()), ['home', 'look-1', 'look-2'])

    def test_a_planner_round_makes_it_too(self):
        job = self.plan(20, '20-some-plan')
        self.assertEqual(self.ran('wb-ran', job, 'plans'), 'wb start planner 20-some-plan\n')
        self.assertEqual(self.windows(), ['home', 'plan-20'])
        self.tmux('kill-window', '-t', '=watchbill:=plan-20')
        self.assertEqual(self.exit_of(job, 'plans'), '0')

    def test_on_a_backend_over_ssh_it_is_made_there_with_home_in_its_checkout(self):
        self.laptop()
        job = self.session('look-1', 'sh', '-c', 'pwd > "$HOME/ran"')
        self.assertEqual(self.ran('ran', job), self.there + '\n')
        self.assertFalse(os.path.exists(self.socket()))   # nothing here
        self.assertEqual(self.windows(where='laptop'), ['home', 'look-1'])
        self.assertEqual(self.tmux('display-message', '-p', '-t', '=watchbill:home', '#{pane_current_path}',
                                   where='laptop').stdout, self.there + '\n')
        self.tmux('kill-window', '-t', '=watchbill:=look-1', where='laptop')
        self.assertEqual(self.exit_of(job), '0')

    def taken_again(self, first, queue='sessions', where='here'):
        """The server gone while the first job sleeps between two looks, and the next job's window, on a new server, with
        the number the first one's had: the first job ends, and the next goes on."""
        ids = '#{window_id} #{window_name}'
        was = self.tmux('list-windows', '-a', '-F', ids, where=where).stdout.splitlines()[-1].split()
        self.assertEqual(self.tmux('kill-server', where=where).returncode, 0)
        job = self.session('look-b', 'sh', '-c', 'echo b > "$HOME/ran-b"')
        self.assertEqual(self.ran('ran-b', job), 'b\n')
        now = self.tmux('list-windows', '-a', '-F', ids, where=where).stdout.splitlines()[-1].split()
        self.assertEqual(now, [was[0], 'look-b'])
        self.assertEqual(self.exit_of(first, queue), '0')
        self.assertEqual(self.listing()[job][0], 'running')
        self.assertEqual(self.windows(where=where), ['home', 'look-b'])

    def test_a_window_of_a_new_server_with_its_number_is_not_the_sessions(self):
        job = self.session('look-a', 'sh', '-c', 'echo a > "$HOME/ran-a"', env={'BOSUN_POLL': '5'})
        self.ran('ran-a', job)
        self.taken_again(job)

    def test_nor_a_planner_rounds(self):
        self.env['BOSUN_POLL'] = '5'
        job = self.plan(20, '20-some-plan')
        self.env['BOSUN_POLL'] = '0.2'
        self.ran('wb-ran', job, 'plans')
        self.taken_again(job, 'plans')

    def test_nor_a_sessions_on_a_backend_over_ssh(self):
        self.laptop()
        job = self.session('look-a', 'sh', '-c', 'echo a > "$HOME/ran-a"', env={'BOSUN_POLL': '5'})
        self.ran('ran-a', job)
        self.taken_again(job, where='laptop')


class Refused(Base):
    TMUX = FAILS

    def setUp(self):
        super().setUp()
        self.write('tmux-has-session', GONE + '\n')

    def line(self, label, *words):
        """The one line of bosun's with the label."""
        out = [ln for ln in self.bosun(*words).stdout.splitlines() if f' {label} ' in ln]
        self.assertEqual(len(out), 1, out)
        return out[0]

    def says(self, queue, job, label, why):
        self.assertEqual(self.exit_of(job, queue), '1')
        for words in ((queue, 'done'), ('done', label)):
            ln = self.line(label, *words)
            self.assertRegex(ln[:57], rf'^{queue:<8} {job:<4} failed\(1\)  {label:<24} 0h00m  $')   # its columns, as any line's
            self.assertEqual(ln[57:], f' failed: no window: {why}')
        for how in ([], ['-f']):
            r = self.bosun('out', *how, f'{queue[0]}{job}')
            self.assertEqual((r.returncode, r.stdout), (0, f'failed: no window: {why}\n'), r.stderr)

    def test_no_session_could_be_made(self):
        self.write('tmux-new-session', DENIED + '\n')
        self.says('sessions', self.session('look-1', 'echo', 'hi'), 'look-1', DENIED)
        self.says('plans', self.plan(20, '20-some-plan'), 'plan-20', DENIED)

    def test_no_window_could_be_made_its_message_on_one_line(self):
        self.write('tmux-new-window', 'create window failed:\nfork failed\n')
        self.says('sessions', self.session('look-1', 'echo', 'hi'), 'look-1', 'create window failed: fork failed')

    def test_a_window_of_its_name_is_open(self):
        with open(os.path.join(self.bin, 'tmux')) as f:
            text = f.read()
        self.addCleanup(self.write, os.path.join(self.bin, 'tmux'), text)
        self.write(os.path.join(self.bin, 'tmux'), text + 'case $1 in list-windows) echo look-1 ;; esac\n')
        self.says('sessions', self.session('look-1', 'echo', 'hi'), 'look-1',
                  'a window look-1 is already open; close it first')

    def test_on_a_backend_over_ssh(self):
        self.laptop()
        self.write('tmux-new-session', DENIED + '\n')
        self.says('sessions', self.session('look-1', 'echo', 'hi'), 'look-1', DENIED)
        self.write('asleep', '')
        self.says('sessions', self.session('look-2', 'echo', 'hi'), 'look-2', 'laptop (me@laptop) does not answer')

    def test_a_session_made_by_another_job_meanwhile_is_taken(self):
        self.write('tmux-has-session.once', '')   # not there when first asked, then there
        self.write('tmux-new-session', 'duplicate session: watchbill\n')
        job = self.session('look-1', 'echo', 'hi')
        self.assertEqual(self.exit_of(job), '0', self.output(job))
        with open(os.path.join(self.root, 'acts')) as f:
            self.assertIn('tmux send-keys -t @3 -l echo hi\n', f.readlines())

    def test_the_same_name_queued_again_leaves_the_reason_on_the_line_that_failed(self):
        self.write('tmux-new-session', DENIED + '\n')
        job = self.session('look-1', 'echo', 'hi')
        self.assertEqual(self.exit_of(job), '1')
        self.block('a')
        self.block('b')
        self.session('look-1', 'echo', 'hi')
        out = [ln for ln in self.bosun('sessions', 'done').stdout.splitlines() if ' look-1 ' in ln]
        self.assertEqual([ln[57:] for ln in out], [f' failed: no window: {DENIED}'])

    def test_the_reason_is_never_another_jobs_of_the_same_id(self):
        self.write('tmux-new-session', DENIED + '\n')
        job = self.session('look-1', 'echo', 'hi')
        self.says('sessions', job, 'look-1', DENIED)
        self.tsp('-K')   # the queue's server starts anew, and gives its ids again
        self.until(lambda: not os.path.exists(os.path.join(self.root, 'sessions.sock')))
        self.assertEqual(int(self.tsp('-L', 'look-1', 'false')), job)
        self.assertEqual(self.exit_of(job), '1')
        self.assertNotIn('no window', self.line('look-1', 'sessions', 'done'))
        self.assertNotIn('no window', self.bosun('out', f's{job}').stdout)


if __name__ == '__main__':
    unittest.main()
