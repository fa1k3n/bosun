"""The plans queue runs on a backend (#147). A planner round is placed as a session is: on the backend it is pinned to
(bosun plan --on), else the first in the file's order with a free session slot that may take work; a running round
takes one of that backend's session slots. Its window is opened there, in its checkout; its job asks there, over ssh,
for the round's exit status and for its window; its record, <label>-p<id>.round, names the backend and its host, so that
the watcher closes its window there, bosun attach, out and the page reach it there, and its idleness is read there. A
record of before, with no host, is this machine's; with no file of backends nothing changes. task-spooler, tmux, ssh, wb
and gh are stand-ins, but for the round run end to end, which has a real task-spooler and real tmux servers of the
test's own, "the laptop" reached through a stand-in ssh that runs its line here. No host is reached."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from helpers import CONFIG, NOW, on_samples, server
import outside
import test_backends_ui
import test_session_window
from test_backends_bosun import BOSUN, SSH, Base
from test_outside import fake_proc
from test_planner_round_ends import FINISHED, GH, GIT, LIST, PLAN, RUNNING, Watched, end, stand_in
from test_plan import GH as PLAN_GH, VIEW, WB as PLAN_WB

FILE = 'nuc.host=local\nnuc.sessions=0\nlaptop.host=me@laptop\nlaptop.sessions=1\nlaptop.checkouts=/srv\n'
# ssh: what it was asked, a line; a host awake answers from the test's files of "there", one asleep does not (255)
THERE = '''#!/bin/sh
printf 'ssh %s\\n' "$*" | head -n 1 >> "$BOSUN_ROOT/acts"
while :; do case $1 in -o) shift 2 ;; -t) shift ;; *) break ;; esac; done
h=$1; shift; c="$*"
[ "$(cat "$BOSUN_TEST_HOSTS/$h" 2>/dev/null)" = awake ] || { echo "ssh: connect to host ${h#*@} port 22: No route to host" >&2; exit 255; }
case $c in
  "cat "*) sh -c "$c" 2>/dev/null ;;   # the round's status, there as here
  *new-window*) echo "@7 4242 4000" ;;   # the window, its pane's pid and the server's
  *send-keys*) echo "$c" >> "$BOSUN_ROOT/there/typed"; [ ! -e "$BOSUN_ROOT/there/no-keys" ] || exit 1 ;;
  *"list-windows -a"*) if [ -e "$BOSUN_ROOT/there/end-on-look" ]; then   # the round ends, and its window closes, just now
                         mkdir -p "$BOSUN_REPORTS"; echo 3 > "$BOSUN_REPORTS/plan-20-p7.status"; rm "$BOSUN_ROOT/there/end-on-look"; exit 0; fi
                       cat "$BOSUN_ROOT/there/list-windows" 2>/dev/null ;;
  *"list-panes -a"*) cat "$BOSUN_ROOT/there/list-panes" 2>/dev/null ;;
  "ps "*) cat "$BOSUN_ROOT/there/ps" ;;
  *capture-pane*) echo "the round there" ;;
  *kill-window*) : > "$BOSUN_ROOT/there/list-windows" ;;
esac
exit 0
'''
# tmux here: what it was asked, and its windows and panes from the test's files
HERE = '''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
case $1 in
  list-windows|list-panes) cat "$BOSUN_ROOT/$1" 2>/dev/null ;;
  kill-window) : > "$BOSUN_ROOT/list-windows" ;;
  capture-pane) echo "the round here" ;;
esac
'''
QUEUED = LIST + '8    queued     (file)                                       [plan-21]/home/user/.local/bin/bosun run-plan plan-21 21-other-plan\n'


class Placing(Base):
    """bosun plan: where the round would go, and its pin kept in its job's command. The plan 827-view-builds holds 827."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        stand_in(cls, wb=PLAN_WB, gh=PLAN_GH)

    def setUp(self):
        super().setUp()
        show = (f'plan {VIEW[:12]}\njob 1: {827:040x}  from github 827  kept  level public  by A Person <a@example.org>  '
                '2026-12-14T05:34:35Z\nstate: accepted\n\n')
        for word in (VIEW, '827-view-builds'):
            self.write(os.path.join(self.checkout, 'show-' + word), show)
        self.write(os.path.join(self.checkout, 'list'), '827-view-builds\n')
        self.env['BOSUN_TEST_TSP'] = os.path.join(self.root, 'tsp')

    def plan(self, *args):
        r = self.bosun('plan', *args)
        return r.returncode, r.stdout, r.stderr

    def queued(self):
        try:
            with open(os.path.join(self.root, 'queued')) as f:
                return f.read().splitlines()
        except OSError:
            return None

    def laptop(self, text=FILE):
        self.backends(text)
        self.host('me@laptop')
        self.checked('laptop')

    def test_with_no_session_slot_here_the_round_goes_to_the_backend_with_one(self):
        self.laptop()
        self.assertEqual(self.plan('-n', '827'), (0, 'would: queue in plans: window plan-827, wb start planner '
                                                     '827-view-builds, on laptop in /srv/watchbill\n', ''))
        self.assertIsNone(self.queued())
        r = self.plan('827')
        self.assertEqual(r[0], 0, r[2])
        self.assertEqual(self.queued(), [BOSUN, 'run-plan', 'plan-827', '827-view-builds'])

    def test_where_none_can_take_it_now_it_waits(self):
        self.laptop()
        self.placed('p7', 'laptop')   # a round runs there, in its one session slot
        self.write(os.path.join(self.root, 'tsp', 'plans-l.txt'), RUNNING)
        self.assertEqual(self.plan('-n', '827'), (0, 'would: queue in plans: window plan-827, wb start planner '
                                                     '827-view-builds; it waits for a backend: no backend has a free '
                                                     'session slot\n', ''))
        laptop = [x for x in self.bosun('backend').stdout.splitlines() if x.startswith('laptop')]
        self.assertRegex(laptop[0], r' 1/1 ')   # the round counts in its session slots

    def test_a_round_pinned_to_a_backend(self):
        self.laptop(FILE.replace('nuc.sessions=0', 'nuc.sessions=2'))
        self.assertEqual(self.plan('-n', '--on', 'laptop', '827')[1],
                         'would: queue in plans: window plan-827, wb start planner 827-view-builds, on laptop in '
                         '/srv/watchbill\n')
        self.assertEqual(self.plan('-n', '827')[1], 'would: queue in plans: window plan-827, wb start planner '
                                                    f'827-view-builds, on nuc in {self.checkout}\n')
        r = self.plan('--on', 'laptop', '827')
        self.assertEqual(r[0], 0, r[2])
        self.assertEqual(self.queued(), [BOSUN, 'run-plan', '--on', 'laptop', 'plan-827', '827-view-builds'])

    def test_an_unknown_backend_is_refused_and_nothing_taken_in(self):
        self.laptop()
        code, out, err = self.plan('--on', 'nowhere', '827')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('no backend nowhere', err)
        self.assertIsNone(self.queued())
        self.assertFalse(os.path.exists(os.path.join(self.root, 'wb-asked')))

    def test_with_no_file_it_is_as_before(self):
        self.assertEqual(self.plan('-n', '827'), (0, 'would: queue in plans: window plan-827, wb start planner '
                                                     f'827-view-builds, in {self.checkout}\n', ''))
        r = self.plan('827')
        self.assertEqual(r[0], 0, r[2])
        self.assertEqual(self.queued(), [BOSUN, 'run-plan', 'plan-827', '827-view-builds'])
        self.assertFalse(os.path.exists(os.path.join(self.root, 'backends')))


class There(Watched, Base):
    """A round of plan-20, p7, on the laptop: its window @7 of the server 4000 there."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        stand_in(cls, git=GIT, gh=GH, ssh=THERE, tmux=HERE)

    def setUp(self):
        super().setUp()
        self.env['BOSUN_TEST_TSP'] = os.path.join(self.root, 'tsp')
        self.now = int(time.time())
        self.backends(FILE)
        self.host('me@laptop')
        self.checked('nuc')
        self.checked('laptop')
        self.put('there/list-windows', '4000 @7\n')
        self.put('tsp/plans-i-7.txt', 'Start time: ' + time.strftime('%a %b %e %H:%M:%S %Y', time.gmtime(self.now - 3600)) + '\n')
        self.put('ref', end(self.now - 60))

    def job(self, listing, *record):
        self.put('tsp/plans-l.txt', listing)
        if record:
            self.put('watch/plan-20-p7.round', ' '.join(str(x) for x in record) + '\n')

    def ended_there(self):
        self.placed('p7', 'laptop')
        self.job(FINISHED, self.now - 3600, 4000, '@7', PLAN, self.now - 50, 'laptop', 'me@laptop')

    def running_there(self):
        self.placed('p7', 'laptop')
        self.job(RUNNING, self.now - 3600, 4000, '@7', PLAN, '-', 'laptop', 'me@laptop')

    def remote(self):
        return [a[len(SSH) + 1:] for a in self.acts() if a.startswith(SSH)]

    def here(self):
        return [a for a in self.acts() if a.startswith('tmux ')]

    def test_the_watcher_closes_its_window_there_and_says_planned(self):
        self.ended_there()
        self.watch()
        self.assertIn('me@laptop tmux kill-window -t @7', self.remote())
        self.assertEqual([a for a in self.here() if 'kill-window' in a], [])
        self.assertEqual(len(self.said()), 1)
        self.assertIn(f'[planned] {PLAN} round 3', self.said()[0])
        self.assertIn(f'plan-20: round 3 of {PLAN} ended (cancelled); closed its window; said [planned] on #20', self.logged())

    def test_its_line_says_its_window_is_left_open_there(self):
        self.ended_there()
        [ln] = [x for x in self.bosun('plans', 'done').stdout.splitlines() if ' plan-20 ' in x]
        self.assertTrue(ln.endswith('ended, window left open'), ln)
        self.assertTrue(any('list-windows -a' in a for a in self.remote()), self.acts())
        self.put('there/list-windows', '')
        [ln] = [x for x in self.bosun('plans', 'done').stdout.splitlines() if ' plan-20 ' in x]
        self.assertNotIn('left open', ln)

    def test_another_round_is_refused_while_its_window_is_open_there(self):
        self.ended_there()
        r = self.bosun('plan', '-n', '20', PLAN)
        self.assertEqual((r.returncode, r.stdout), (1, ''))
        self.assertIn("the window of plan-20's last round is still open", r.stderr)

    def test_a_backend_that_does_not_answer_has_no_window_left_open(self):
        self.ended_there()
        self.host('me@laptop', 'asleep')
        [ln] = [x for x in self.bosun('plans', 'done').stdout.splitlines() if ' plan-20 ' in x]
        self.assertNotIn('left open', ln)

    def test_a_record_of_before_with_no_host_is_this_machines(self):
        self.put('list-windows', '4000 @3\n')
        self.job(FINISHED, self.now - 3600, 4000, '@3', PLAN, self.now - 50)
        self.watch()
        self.assertIn('tmux kill-window -t @3', self.here())
        self.assertFalse([a for a in self.remote() if 'tmux' in a], self.acts())
        self.assertEqual(len(self.said()), 1)

    def test_a_job_killed_there_has_ended_and_keeps_its_host(self):
        self.placed('p7', 'laptop')
        self.job(LIST, self.now - 3600, 4000, '@7', PLAN, '-', 'laptop', 'me@laptop')   # no longer listed, no end
        self.watch()
        self.assertRegex(self.read('watch/plan-20-p7.round'), rf'^\d+ 4000 @7 {PLAN} \d+ laptop me@laptop\n$')
        self.assertIn('me@laptop tmux kill-window -t @7', self.remote())

    def test_its_idleness_is_read_there(self):
        self.running_there()
        self.put('ref', '')
        self.put('there/list-panes', '4000 @7 /dev/pts/30 watchbill:plan-20\n')
        self.put('there/ps', '-sh\n')
        self.watch()
        self.assertTrue(self.has('watch/plan-20-p7.quiet'))
        self.assertTrue(any(a.startswith('me@laptop ps ') and 'pts/30' in a for a in self.remote()), self.acts())
        self.put('watch/plan-20-p7.quiet', f'{self.now - 660}\n')
        self.watch()
        self.assertTrue(self.has('watch/plan-20-p7.idle'))
        self.put('there/ps', f'-sh\nwb start planner {PLAN}\n')
        self.watch()
        self.assertFalse(self.has('watch/plan-20-p7.idle') or self.has('watch/plan-20-p7.quiet'))

    def test_where_the_backend_does_not_answer_nothing_is_said_of_its_idleness(self):
        self.running_there()
        self.put('ref', '')
        self.host('me@laptop', 'asleep')
        self.put('watch/plan-20-p7.quiet', f'{self.now - 3600}\n')
        self.watch()
        self.assertFalse(self.has('watch/plan-20-p7.idle'))

    def test_attach_reaches_it_there(self):
        self.running_there()
        r = self.bosun('attach', 'plan-20')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.acts()[-1], 'ssh -t me@laptop tmux attach -t watchbill:plan-20')
        self.assertEqual(self.here(), [])

    def test_attach_reaches_a_window_left_open_there(self):
        self.ended_there()
        r = self.bosun('attach', 'plan-20')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.acts()[-1], 'ssh -t me@laptop tmux attach -t watchbill:plan-20')

    def test_out_reads_its_pane_there(self):
        self.running_there()
        r = self.bosun('out', 'p7')
        self.assertEqual((r.returncode, r.stdout), (0, 'the round there\n'), r.stderr)
        self.assertIn('me@laptop tmux capture-pane -p -t watchbill:plan-20', self.remote())
        self.ended_there()
        r = self.bosun('out', 'p7')
        self.assertEqual((r.returncode, r.stdout), (0, 'the round there\n'), r.stderr)
        self.assertIn('me@laptop tmux capture-pane -p -t @7', self.remote())
        self.assertEqual([a for a in self.here() if 'capture-pane' in a], [])

    # ---- the review of #186 ----

    def test_f1_a_window_that_could_not_be_closed_there_is_closed_when_its_backend_answers(self):
        self.ended_there()
        self.host('me@laptop', 'asleep')
        self.watch()
        self.assertEqual(len(self.said()), 1)   # the round is said, as before
        self.assertTrue(self.has('watch/plan-20-p7.unclosed'))
        self.assertIn(f'plan-20: round 3 of {PLAN} ended (cancelled); its window could not be closed yet, laptop (me@laptop) '
                      'does not answer; it is closed when it does; said [planned] on #20', self.logged())
        self.watch()
        self.assertTrue(self.has('watch/plan-20-p7.unclosed'))
        self.host('me@laptop')
        self.watch()
        self.assertIn('me@laptop tmux kill-window -t @7', self.remote())
        self.assertFalse(self.has('watch/plan-20-p7.unclosed'))
        self.assertIn('plan-20: closed the window of p7 on laptop, which answers again', self.logged())
        self.assertEqual(len(self.said()), 1)

    def test_f2_a_round_that_waits_for_a_backend_is_stopped(self):
        self.job(RUNNING)   # running in the queue, with no record and its mark: it waits for a backend, with no window yet
        self.put('watch/plan-20-p7.waiting', '')
        r = self.bosun('stop', 'p7')
        self.assertEqual((r.returncode, r.stdout), (0, 'stopped p7 plan-20: it waited for a backend, with no window; tsp -k\n'),
                         r.stderr)
        self.assertIn('tsp plans -k 7', self.acts())
        self.assertIn('plan-20: p7 stopped by the owner, from the command line: it waited for a backend, with no window; tsp -k',
                      self.logged())
        self.assertFalse(self.has('watch/plan-20-p7.waiting'))

    def test_f2_one_that_waits_has_its_mark_till_it_is_placed(self):
        self.backends(FILE.replace('laptop.sessions=1', 'laptop.sessions=0'))   # none can take it
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_plan(timeout=4)
        self.assertTrue(self.has('watch/plan-20-p7.waiting'))
        self.backends(FILE)
        self.put('there/list-windows', '')
        self.assertEqual(self.run_plan().returncode, 0)
        self.assertFalse(self.has('watch/plan-20-p7.waiting'))

    def run_plan(self, timeout=15):
        self.put('tsp/plans-l.txt', RUNNING)
        return subprocess.run(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-plan plan-20 "$1"',
                               BOSUN, PLAN], env={**self.env, 'BOSUN_TEST_ME': 'plans 7'}, capture_output=True, text=True,
                              timeout=timeout)

    def test_f3_a_round_not_typed_into_its_window_there_fails_and_its_window_is_closed(self):
        self.put('there/no-keys', '')
        r = self.run_plan()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('bosun: no window: ', r.stderr)
        self.assertIn('me@laptop tmux kill-window -t @7', self.remote())

    def test_f4_a_round_that_ends_as_its_window_closes_ends_with_its_status(self):
        self.put('there/list-windows', '4000 @7\n')
        self.put('there/end-on-look', '')
        r = self.run_plan()
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_f7_the_plans_refs_are_fetched_in_its_checkout_there_first(self):
        self.put('there/list-windows', '')
        self.run_plan()
        remote = self.remote()
        fetch = [i for i, a in enumerate(remote) if 'git -C /srv/watchbill fetch' in a and 'refs/watchbill/plans/' in a]
        typed = [i for i, a in enumerate(remote) if 'send-keys' in a]
        self.assertTrue(fetch and typed and fetch[0] < typed[0], remote)

    def test_f5_another_round_is_refused_while_whether_its_window_is_open_there_is_not_known(self):
        self.ended_there()
        self.host('me@laptop', 'asleep')
        r = self.bosun('plan', '-n', '20', PLAN)
        self.assertEqual((r.returncode, r.stdout), (1, ''))
        self.assertIn("whether the window of plan-20's last round is still open on laptop (me@laptop) is not known", r.stderr)

    def test_f6_a_record_of_a_backend_that_has_not_answered_for_a_day_goes(self):
        self.placed('p7', 'laptop')
        self.job(FINISHED, self.now - 3 * 86400, 4000, '@7', PLAN, self.now - 2 * 86400, 'laptop', 'me@laptop')
        self.put('watch/plan-20-p7.planned', '')
        self.host('me@laptop', 'asleep')
        self.watch()
        self.assertFalse(self.has('watch/plan-20-p7.round'))

    def test_stop_takes_a_queued_one_out_and_refuses_a_running_one(self):
        self.job(QUEUED)
        r = self.bosun('stop', 'p8')
        self.assertEqual((r.returncode, r.stdout), (0, 'stopped p8 plan-21: taken out of the queue\n'), r.stderr)
        self.assertIn('tsp plans -r 8', self.acts())
        self.running_there()
        r = self.bosun('stop', 'p7')
        self.assertEqual(r.returncode, 1)
        self.assertIn('bosun attach plan-20, then /exit', r.stderr)


class Page(unittest.TestCase):
    """What the page has of the samples' running round, p3 plan-20, placed on the laptop."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.bin = os.path.join(self.dir, 'bin')
        os.makedirs(self.bin)
        self.asked = os.path.join(self.dir, 'asked')
        self.answer = os.path.join(self.dir, 'answer')
        with open(os.path.join(self.bin, 'ssh'), 'w') as f:
            f.write('#!/bin/sh\necho "$*" >> "$BOSUN_TEST_ASKED"\n[ -f "$BOSUN_TEST_PANE" ] || exit 255\n'
                    'cat "$BOSUN_TEST_PANE"\n')
        os.chmod(os.path.join(self.bin, 'ssh'), 0o755)
        e = mock.patch.dict(os.environ, {'BOSUN_TEST_ASKED': self.asked, 'BOSUN_TEST_PANE': self.answer,
                                         'PATH': self.bin + os.pathsep + os.environ['PATH']})
        e.start()
        self.addCleanup(e.stop)
        p = os.path.join(CONFIG, 'backends')
        with open(p, 'w') as f:
            f.write(FILE)
        self.addCleanup(os.remove, p)
        self.addCleanup(on_samples())
        self.root = os.path.join(self.dir, 'root')
        server.BACKENDS_ROOT = self.root
        server._remote_panes.clear()
        self.addCleanup(server._remote_panes.clear)
        self.w = os.path.join(self.dir, 'watch')
        shutil.copytree(server.W, self.w)
        server.W = self.w

    def place(self):
        d = os.path.join(self.root, 'backends', 'placed')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f'p3.{NOW - 3600}'), 'w') as f:
            f.write('laptop\n')

    def say(self, text):
        with open(self.answer, 'w') as f:
            f.write(text)

    def asked_(self):
        try:
            with open(self.asked) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def collect(self):
        with mock.patch('time.time', return_value=NOW):
            return server.collect()

    def test_its_running_row_names_its_backend(self):
        self.place()
        s = self.collect()
        [run] = [r for r in s['running'] if r['queue'] == 'plans']
        self.assertEqual((run['backend'], run['window']), ('laptop', None))
        [laptop] = [b for b in s['backends'] if b['name'] == 'laptop']
        self.assertEqual(laptop['sessions'], {'slots': 1, 'used': 1})
        self.assertEqual(laptop['jobs'], [{'queue': 'plans', 'id': 3, 'label': 'plan-20'}])
        self.assertEqual(self.asked_(), [])   # the state asks nothing over ssh for a running round

    def test_a_round_not_placed_is_this_machines(self):
        s = self.collect()
        [run] = [r for r in s['running'] if r['queue'] == 'plans']
        self.assertEqual(run['backend'], 'nuc')
        [nuc] = [b for b in s['backends'] if b['name'] == 'nuc']
        self.assertEqual(nuc['sessions']['used'], 2)   # the samples' two sessions; a round of before takes no session slot
        self.assertNotIn('plans', [j['queue'] for j in nuc['jobs']])

    def test_its_pane_and_its_terminal_line_are_there(self):
        self.place()
        self.assertEqual(server.remote_of('plans', 3), ('laptop', 'me@laptop'))
        self.say('thinking\n')
        d = server.detail('plans', 3)
        self.assertEqual((d['backend'], d['attach'], d['window_open']),
                         ('laptop', 'ssh -t me@laptop tmux attach -t watchbill:plan-20', True))
        self.assertEqual(server.job_log('plans', 3)['lines'], ['thinking'])

    def ended(self):
        was = server.tsp
        line = ('ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/1]\n'
                '3    finished   /var/tmp/bosun/ts-out.H 0        60.00/0.00/0.00 '
                '[plan-20]/home/user/.local/bin/bosun run-plan plan-20 20-sample-plan\n')
        server.tsp = lambda q, *a: line if (q, a) == ('plans', ('-l',)) else was(q, *a)
        with open(os.path.join(self.w, 'plan-20-p3.round'), 'w') as f:
            f.write(f'{NOW - 900} 4000 @7 20-sample-plan {NOW - 60} laptop me@laptop\n')

    def test_f8_its_load_and_transcript_are_there(self):
        self.place()
        w = server.load_wants()
        self.assertEqual(w['plans/3']['host'], 'me@laptop')
        self.assertIn(('plans', 3), server.elsewhere())

    def test_a_window_left_open_there_is_read_there(self):
        self.ended()
        self.say('4000 @7\n')
        with mock.patch.object(server, 'window_ids', lambda: set()):
            [row] = [d for d in self.collect()['history'] if d['queue'] == 'plans']
            self.assertTrue(row.get('window_open'))
            self.assertTrue(server.detail('plans', 3)['window_open'])
            self.assertTrue(any('list-windows -a' in a for a in self.asked_()), self.asked_())
            server._remote_panes.clear()
            self.say('the round there\n')
            self.assertEqual(server.capture_on('me@laptop', 'plan-20', '@7'), ['the round there', ''])
            self.assertTrue(self.asked_()[-1].endswith("tmux capture-pane -p -e -t '@7'"), self.asked_())

    def test_nor_one_whose_backend_does_not_answer(self):
        self.ended()
        with mock.patch.object(server, 'window_ids', lambda: {'4000 @7'}):   # a window of that number here is not its
            [row] = [d for d in self.collect()['history'] if d['queue'] == 'plans']
            self.assertNotIn('window_open', row)


class Outside(unittest.TestCase):
    """A round placed on the laptop has its window there: a pane of this machine of its name is not its."""

    def test_a_claude_here_in_a_window_of_the_rounds_name_is_outside(self):
        d = fake_proc([(30, 1, ['-sh'], 'S', NOW - 900, 4, 30, 0), (31, 30, ['claude'], 'S', NOW - 800, 400, 30, 9)])
        self.addCleanup(shutil.rmtree, d)
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        p = os.path.join(CONFIG, 'backends')
        with open(p, 'w') as f:
            f.write(FILE)
        self.addCleanup(os.remove, p)
        tsp = lambda q, *a: {'-l': RUNNING if q == 'plans' else '', '-p': '4\n'}[a[0]]
        panes = lambda: 'watchbill:plan-20 /dev/pts/30\n'
        with mock.patch.dict(os.environ, {'BOSUN_ROOT': root}):
            self.assertEqual(outside.scan(d, tsp=tsp, panes=panes), [])   # not placed: here, its own
            os.makedirs(os.path.join(root, 'backends', 'placed'))
            with open(os.path.join(root, 'backends', 'placed', f'p7.{NOW}'), 'w') as f:
                f.write('laptop\n')
            got = outside.scan(d, tsp=tsp, panes=panes)
        self.assertEqual([(e['pid'], e['terminal']) for e in got], [(31, 'watchbill:plan-20')])


@unittest.skipUnless(test_backends_ui.NODE, 'node is not installed')
class Boxes(unittest.TestCase):
    """The left panel: a round placed on the laptop holds a box of its session slots, marked as a round; one of before,
    with no record, holds none of this machine's."""

    def run_js(self, expr):
        js = test_backends_ui.read('app.js')
        lib = '\n'.join([test_backends_ui.const(js, 'QUEUE'), test_backends_ui.const(js, 'ID'),
                         test_backends_ui.function(js, 'slotsOf')])
        out = subprocess.run([test_backends_ui.NODE, '-e', lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_a_round_there_holds_a_session_box(self):
        run = [{'queue': 'plans', 'id': 3, 'label': 'plan-20', 'backend': 'laptop'},
               {'queue': 'plans', 'id': 2, 'label': 'plan-19', 'backend': 'nuc'},
               {'queue': 'sessions', 'id': 50, 'label': 'issue-12', 'backend': 'nuc'}]
        lap = test_backends_ui.backend('laptop', s=(1, 1), jobs=[{'queue': 'plans', 'id': 3, 'label': 'plan-20'}])
        nuc = test_backends_ui.backend('nuc', True, s=(1, 2), jobs=[{'queue': 'sessions', 'id': 50, 'label': 'issue-12'}])
        got = lambda b: self.run_js(f'slotsOf({json.dumps(b)}, "sessions", {json.dumps(run)}).map((j) => j && j.queue + j.id)')
        self.assertEqual(got(lap), ['plans3'])
        self.assertEqual(got(nuc), ['sessions50', None])

    def test_its_box_is_a_rounds(self):
        js = test_backends_ui.read('app.js')
        lib = '\n'.join([test_backends_ui.const(js, 'QUEUE'), test_backends_ui.const(js, 'ID'),
                         test_backends_ui.function(js, 'slotBoxes'), 'const esc = (x) => String(x), icons = () => "", '
                         'fillOf = () => [null, false], boxFill = () => "", now = () => 0, detailKey = null, '
                         'state = {running: []}, freeSlots = () => 0, outsideBox = () => "";'])
        box = lambda q: subprocess.run([test_backends_ui.NODE, '-e', lib + '\nprocess.stdout.write(slotBoxes({name: "sessions", '
                                        f'capacity: 1, jobs: [{{queue: "{q}", id: 3, label: "plan-20"}}]}}));'],
                                       capture_output=True, text=True, check=True).stdout
        self.assertIn('title="p3 plan-20"', box('plans'))
        self.assertIn('title="s3 plan-20"', box('sessions'))
        self.assertNotEqual(re.search('data-colour="([^"]*)"', box('plans')).group(1),
                            re.search('data-colour="([^"]*)"', box('sessions')).group(1))


@unittest.skipUnless(test_session_window.TMUX, 'tmux is not installed')
class DoneWhen(Watched, test_session_window.Real):
    """Bosun's host with 0 session slots and the laptop over ssh with one: a queued round runs there, in its window in
    its checkout, its job ends with its round, and the watcher closes its window there after its [end] and says
    [planned]."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        stand_in(cls, git=GIT, gh=GH)

    def setUp(self):
        super().setUp()
        self.laptop()
        self.write('config/backends', f'nuc.host=local\nnuc.sessions=0\nlaptop.host=me@laptop\nlaptop.sessions=1\n'
                                      f'laptop.checkouts={self.root}/srv\n')
        t = int(time.time())
        d = os.path.join(self.root, 'backends', 'nuc')
        os.makedirs(d)
        self.write(f'backends/nuc/check-{t}.json', json.dumps({'t': t, 'reachable': True, 'wb': 'wb 0.14.0',
                                                               'matches': True, 'os': 'fedora 45', 'found': [],
                                                               'load': 0.2, 'cores': 4}))

    def test_a_round_runs_there_in_its_window_and_is_planned(self):
        job = self.plan(20, PLAN)
        self.assertEqual(self.ran('wb-ran', job, 'plans'), f'wb start planner {PLAN}\n')
        self.assertFalse(os.path.exists(self.socket()))   # no window here
        self.assertEqual(self.windows(where='laptop'), ['home', 'plan-20'])
        self.assertEqual(self.tmux('display-message', '-p', '-t', '=watchbill:=plan-20', '#{pane_current_path}',
                                   where='laptop').stdout, self.there + '\n')
        with open(os.path.join(self.root, 'backends', 'placed', os.listdir(os.path.join(self.root, 'backends', 'placed'))[0])) as f:
            self.assertEqual(f.read(), 'laptop\n')
        self.put('ref', end(time.time() + 1))
        time.sleep(1)
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(job, 'plans'), '0')   # the job ends with its round, read there
        self.assertEqual(self.windows(where='laptop'), ['home', 'plan-20'])   # its window stays
        self.assertRegex(self.read(f'watch/plan-20-p{job}.round'), rf' {PLAN} \d+ laptop me@laptop\n$')
        self.watch()
        self.assertEqual(self.windows(where='laptop'), ['home'])
        self.assertEqual(len(self.said()), 1, self.said())
        self.assertIn(f'issue comment 20 -R example/repo --body [planned] {PLAN} round 3: ended cancelled', self.said()[0])


if __name__ == '__main__':
    unittest.main()
