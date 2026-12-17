"""bosun stop and the page's Stop (#62): a running build, a running session (cleanly, and hard after the wait), a queued
job (and a queued issue's bot unassigned, with its comment), a planner round refused while it runs and taken out while it
is queued (#174), by the command and by the page; each stop in the watcher's log.
task-spooler, tmux and gh are stand-ins that write what they were asked to a file; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from helpers import CONFIG, NOW, REPO, SAMPLES, WEB, on_samples, server

BOSUN = os.path.join(REPO, 'bosun')
FAKES = {
    'tsp': '''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock); s=$BOSUN_TEST_SAMPLES/tsp
case $1 in
  -l) cat "$s/$q-l.txt" ;;
  -i) cat "$s/$q-i-$2.txt" 2>/dev/null ;;
  -S) [ $# = 1 ] && cat "$s/$q-S.txt" ;;
  -k|-r) echo "tsp $q $*" >> "$BOSUN_ROOT/acts" ;;
  *) echo "the stand-in tsp is not asked $*" >&2; exit 1 ;;
esac
''',
    'tmux': '''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
case $1 in display-message) [ -n "${BOSUN_TEST_PANE:-}" ] || exit 1; echo "$BOSUN_TEST_PANE" ;; esac
''',
    'hostname': '#!/bin/sh\necho buildhost\n',
    'gh': '''#!/bin/sh
case "$1 $2" in "auth token") echo bot-token; exit 0 ;; esac
echo "gh $* (token ${GH_TOKEN:-none})" >> "$BOSUN_ROOT/acts"
''',
}


# A tracker whose sessions are plan-<n>, as a planner job is named.
TRACKER_PLAN = 'plans.tracker=example/plans\nplans.label=plan\nplans.bot=the-bot\n'


def with_plans(to, *jobs):
    """A copy of the samples in the folder to, its plans queue holding the jobs given as (id, state, label)."""
    shutil.copytree(SAMPLES, to)
    with open(os.path.join(to, 'tsp', 'plans-l.txt'), 'w') as f:
        f.write('ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/1]\n')
        for i, state, label in jobs:
            out = {'queued': '(file)', 'running': '/var/tmp/bosun/ts-out.P'}.get(state, '/var/tmp/bosun/ts-out.P 0 9.00/0.10/0.20')
            f.write(f'{i:<4} {state:<10} {out} [{label}]/home/user/.local/bin/bosun run-plan {label} {label[5:]}-sample-plan\n')
    return to


class Stop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        bin_ = os.path.join(cls.dir, 'bin')
        os.makedirs(bin_)
        for name, text in FAKES.items():
            with open(os.path.join(bin_, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(bin_, name), 0o755)
        cls.env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': cls.dir, 'TZ': 'UTC',
                   'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_TEST_SAMPLES': SAMPLES, 'BOSUN_REPO': 'example/repo',
                   'BOSUN_BOT': 'the-bot', 'BOSUN_CONFIG': os.path.join(cls.dir, 'config')}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.root = tempfile.mkdtemp(dir=self.dir)
        shutil.copytree(os.path.join(SAMPLES, 'watch'), os.path.join(self.root, 'watch'))

    def stop(self, job, **env):
        return subprocess.run([BOSUN, 'stop', job], env={**self.env, 'BOSUN_ROOT': self.root, **env}, capture_output=True,
                              text=True, timeout=60)

    def acts(self):
        try:
            with open(os.path.join(self.root, 'acts')) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def logged(self):
        with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
            return [line.split(' ', 1)[1] for line in f.read().splitlines()[-2:] if re.match(r'^\d{4}-\d\d-\d\dT', line)]

    def test_a_running_build_is_stopped_at_once_and_its_log_says_so(self):
        os.makedirs(os.path.join(self.root, 'logs'))
        with open(os.path.join(self.root, 'logs', 'b7.log'), 'w') as f:
            f.write('compiling\n')
        r = self.stop('b7')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'stopped b7 issue-11/suite; its log is kept: bosun out b7\n', ''))
        self.assertEqual(self.acts(), ['tsp builds -k 7'])
        with open(os.path.join(self.root, 'logs', 'b7.log')) as f:
            log = f.read()
        self.assertRegex(log, r'^compiling\nbosun: stopped by the owner, from the command line at \d{4}-\d\d-\d\dT\S+ \(bosun stop\)\n$')
        self.assertEqual(self.logged()[-1], 'issue-11/suite: b7 stopped by the owner, from the command line: tsp -k; its log is kept')

    def test_a_running_session_ends_cleanly_after_exit(self):
        r = self.stop('s49', BOSUN_TEST_PANE='bash', BOSUN_STOP_FROM='the page at 10.0.0.5')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.acts(), ['tmux send-keys -t watchbill:issue-11 Escape',
                                       'tmux send-keys -t watchbill:issue-11 -l /exit',
                                       'tmux send-keys -t watchbill:issue-11 Enter',
                                       'tmux display-message -p -t watchbill:issue-11 #{pane_current_command}',
                                       'tmux kill-window -t watchbill:issue-11'])
        self.assertEqual(self.logged(), ['issue-11: s49 stopped by the owner, from the page at 10.0.0.5: /exit sent to its window',
                                         'issue-11: s49 ended after /exit; closed its window'])

    def test_a_session_that_does_not_end_is_stopped_hard(self):
        r = self.stop('s49', BOSUN_TEST_PANE='claude', BOSUN_STOP_WAIT='0')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.acts()[-3:], ['tmux display-message -p -t watchbill:issue-11 #{pane_current_command}',
                                            'tsp sessions -k 49', 'tmux kill-window -t watchbill:issue-11'])
        self.assertEqual(self.logged()[-1], 'issue-11: s49 had not ended 0 seconds after /exit; stopped hard (tsp -k, its window killed)')

    def test_a_queued_issue_leaves_the_queue_and_the_bot(self):
        r = self.stop('s51', BOSUN_STOP_FROM='the page at 10.0.0.5')
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        self.assertEqual(self.acts(), [
            'tsp sessions -r 51',
            'gh issue edit 13 -R example/repo --remove-assignee the-bot (token none)',
            'gh issue comment 13 -R example/repo --body [dequeued] issue-13 was taken out of the queue on buildhost, '
            'session s51: stopped by the owner. (token bot-token)'])
        self.assertEqual(self.logged()[-1], 'issue-13: s51 stopped by the owner, from the page at 10.0.0.5: taken out of the queue')
        self.assertEqual(r.stdout, 'stopped s51 issue-13: taken out of the queue\nunassigned the-bot from example/repo#13\n')

    def test_a_planner_round_is_refused(self):
        before = self.logged()
        r = self.stop('p3')
        self.assertEqual(r.returncode, 1)
        self.assertIn('wb stop (fa1k3n/watchbill#534)', r.stderr)
        self.assertIn('bosun attach plan-20, then /exit', r.stderr)
        self.assertIn('plan-20 is a running planner round of wb', r.stderr)
        self.assertEqual((self.acts(), self.logged()), ([], before))

    def plans(self, *jobs):
        return with_plans(os.path.join(self.root, 'samples'), *jobs)

    def test_a_queued_planner_job_is_taken_out_of_the_queue(self):
        s = self.plans((3, 'running', 'plan-20'), (4, 'queued', 'plan-21'))
        r = self.stop('p4', BOSUN_TEST_SAMPLES=s)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'stopped p4 plan-21: taken out of the queue\n', ''))
        self.assertEqual(self.acts(), ['tsp plans -r 4'])
        self.assertEqual(self.logged()[-1], 'plan-21: p4 stopped by the owner, from the command line: taken out of the queue')

    def test_a_queued_planner_job_is_no_session_of_a_tracker_labelled_plan(self):
        conf = os.path.join(self.root, 'config')
        os.makedirs(conf)
        with open(os.path.join(conf, 'trackers'), 'w') as f:
            f.write(TRACKER_PLAN)
        with open(os.path.join(self.root, 'watch', 'plan-assigned-21'), 'w'):
            pass   # the watcher saw that tracker's issue 21 assigned to its bot
        r = self.stop('p4', BOSUN_TEST_SAMPLES=self.plans((4, 'queued', 'plan-21')), BOSUN_CONFIG=conf)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        self.assertEqual(self.acts(), ['tsp plans -r 4'])   # no issue unassigned, none commented on

    def test_a_finished_planner_job_is_said_to_be_finished(self):
        r = self.stop('p2', BOSUN_TEST_SAMPLES=self.plans((2, 'finished', 'plan-19')))
        self.assertEqual((r.returncode, r.stderr), (1, 'bosun stop: p2 plan-19 is finished, not running or queued\n'))
        self.assertEqual(self.acts(), [])

    def test_a_finished_job_or_none_or_a_wrong_word(self):
        self.assertEqual(self.stop('b6').returncode, 1)
        self.assertEqual(self.stop('b99').returncode, 1)
        self.assertEqual(self.stop('x3').returncode, 2)
        self.assertEqual(self.stop('s').returncode, 2)
        self.assertEqual(self.acts(), [])


STAND_IN = '''#!/bin/sh
echo "$* | $BOSUN_STOP_FROM" >> "$BOSUN_TEST_ASKED"
case $2 in
  p*) echo "bosun stop: $2 plan-20 is a planner round of wb: it is stopped through wb stop" >&2; exit 1 ;;
  s49) sleep 3; echo "s49 issue-11 ended" ;;
  *) echo "stopped $2" ;;
esac
'''


class StopOverHttp(unittest.TestCase):
    """The page's Stop runs bosun stop, only with the token, as the settings: a Bearer header, compared in constant time."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.asked = os.path.join(cls.dir, 'asked')
        cls.bosun = os.path.join(cls.dir, 'bosun')
        with open(cls.bosun, 'w') as f:
            f.write(STAND_IN)
        os.chmod(cls.bosun, 0o755)
        cls.srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.dir)

    def setUp(self):
        p = mock.patch.multiple(server, BOSUN=self.bosun, STOP_ANSWER=1)
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {'BOSUN_TEST_ASKED': self.asked})
        e.start()
        self.addCleanup(e.stop)
        if os.path.exists(self.asked):
            os.remove(self.asked)

    def token(self, t):
        f = os.path.join(CONFIG, 'web.env')
        with open(f, 'w') as h:
            h.write(f'BOSUN_WEB_TOKEN={t}\n')
        self.addCleanup(os.remove, f)

    def post(self, path, auth=None):
        req = urllib.request.Request(f'http://127.0.0.1:{self.srv.server_address[1]}{path}', data=b'', method='POST',
                                     headers={'Authorization': auth} if auth else {})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def asked_(self):
        try:
            with open(self.asked) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def test_without_a_token_set_nothing_is_stopped(self):
        code, a = self.post('/api/stop/sessions/51', 'Bearer anything')
        self.assertEqual(code, 403)
        self.assertIn('BOSUN_WEB_TOKEN', a['error'])
        self.assertEqual(self.asked_(), [])

    def test_the_token_is_required(self):
        self.token('sekret')
        for auth in (None, 'Bearer wrong', 'sekret', 'Bearer sekret2'):
            self.assertEqual(self.post('/api/stop/sessions/51', auth)[0], 401, auth)
        self.assertEqual(self.asked_(), [])

    def test_with_the_token_it_runs_bosun_stop_saying_from_where(self):
        self.token('sekret')
        self.assertEqual(self.post('/api/stop/sessions/51', 'Bearer sekret'), (200, {'message': 'stopped s51'}))
        self.assertEqual(self.post('/api/stop/builds/7', 'Bearer sekret'), (200, {'message': 'stopped b7'}))
        self.assertEqual(self.asked_(), ['stop s51 | the page at 127.0.0.1', 'stop b7 | the page at 127.0.0.1'])

    def test_a_planner_round_is_refused_by_bosun_stop(self):
        self.token('sekret')
        code, a = self.post('/api/stop/plans/3', 'Bearer sekret')
        self.assertEqual(code, 409)
        self.assertIn('wb stop', a['error'])

    def test_bosun_stop_itself_takes_a_queued_planner_job_out_and_refuses_a_running_one(self):
        # bosun itself, not a stand-in, over a task-spooler that is one.
        d = tempfile.mkdtemp(dir=self.dir)
        for name, text in FAKES.items():
            os.makedirs(os.path.join(d, 'bin'), exist_ok=True)
            with open(os.path.join(d, 'bin', name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(d, 'bin', name), 0o755)
        root = os.path.join(d, 'root')
        shutil.copytree(os.path.join(SAMPLES, 'watch'), os.path.join(root, 'watch'))
        self.token('sekret')
        env = {'PATH': os.path.join(d, 'bin') + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': d, 'BOSUN_ROOT': root,
               'BOSUN_WEB_DIR': WEB, 'BOSUN_REPO': 'example/repo', 'BOSUN_BOT': 'the-bot',
               'BOSUN_TEST_SAMPLES': with_plans(os.path.join(d, 'samples'), (3, 'running', 'plan-20'), (4, 'queued', 'plan-21'))}
        with mock.patch.object(server, 'BOSUN', BOSUN), mock.patch.object(server, 'STOP_ANSWER', 20), mock.patch.dict(os.environ, env):
            self.assertEqual(self.post('/api/stop/plans/4', 'Bearer sekret'),
                             (200, {'message': 'stopped p4 plan-21: taken out of the queue'}))
            code, a = self.post('/api/stop/plans/3', 'Bearer sekret')
        self.assertEqual(code, 409)
        self.assertIn('p3 plan-20 is a running planner round of wb', a['error'])
        with open(os.path.join(root, 'acts')) as f:
            self.assertEqual(f.read(), 'tsp plans -r 4\n')
        with open(os.path.join(root, 'watch', 'watch.log')) as f:
            self.assertRegex(f.read().splitlines()[-1], r'plan-21: p4 stopped by the owner, from the page at 127\.0\.0\.1: taken out of the queue$')

    def test_a_session_still_ending_is_said_to_be_under_way(self):
        self.token('sekret')
        code, a = self.post('/api/stop/sessions/49', 'Bearer sekret')
        self.assertEqual(code, 202)
        self.assertIn('/exit', a['message'])

    def test_the_page_is_told_whether_it_may_show_stop(self):
        back = on_samples()
        try:
            with mock.patch('time.time', return_value=NOW):
                self.assertFalse(server.collect()['stop'])
                self.token('sekret')
                self.assertTrue(server.collect()['stop'])
        finally:
            back()


class Outcome(unittest.TestCase):
    def test_a_stopped_session_says_so_in_the_history(self):
        log = [{'t': NOW, 'name': 'issue-11', 'text': 'issue-11: s49 stopped by the owner, from the page at 10.0.0.5: /exit sent to its window'}]
        self.assertEqual(server.outcome({'queue': 'sessions', 'id': 49, 'label': 'issue-11', 'start': NOW - 60}, log),
                         'stopped by the owner')
        self.assertIsNone(server.outcome({'queue': 'sessions', 'id': 50, 'label': 'issue-11', 'start': NOW - 60}, log))


if __name__ == '__main__':
    unittest.main()
