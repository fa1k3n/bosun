"""A planner round that ends frees the plans queue, its window left open or not (#173). The job types wb start planner into
its window under a small sh that writes the exit status to a file, and ends with it; the window may stay for the person,
and the row says so. The watcher still closes the window of a round whose [end] is on the plan's ref, and says [planned]
once, for a job that has ended as for one that runs, by the window's own number. A running job whose window shows no wb
start planner and no claude for 10 minutes is idle: a row of Waits for you. Ends runs against a real task-spooler and a
real tmux, each the test's own, as test_session_window.py; the rest has stand-ins. Nothing real is asked."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from helpers import NOW, eta, on_samples, server
import notify
import outside
import test_backends_bosun
import test_session_window
from test_backends_bosun import BOSUN
from test_motion import const, function, read
from test_outside import fake_proc
from test_session_oom import CGROUP, FAKES as OOM, SCOPE, SERVER

PLAN = '20-some-plan'
NODE = shutil.which('node')
# git has one plan's ref: $BOSUN_ROOT/ref holds its log, "<epoch> <subject>" a line, the oldest first.
GIT = '''#!/bin/sh
[ "$1" = -C ] && shift 2
case "$1" in
  for-each-ref) [ ! -e "$BOSUN_ROOT/ref" ] || echo "abc commit $2" ;;
  log) case $2 in --reverse) cat "$BOSUN_ROOT/ref" ;; *) echo "[stamp] planner round 3 x" ;; esac ;;
  fetch) echo "$*" >> "$BOSUN_ROOT/fetched" ;;
  *) exit 1 ;;
esac
'''
GH = '''#!/bin/sh
echo "gh $*" >> "$BOSUN_ROOT/gh-acts"
case "$1 $2" in "auth token") echo t ;; "issue comment") exit "$(cat "$BOSUN_ROOT/gh-fails" 2>/dev/null || echo 0)" ;; esac
'''


def end(t, how='cancelled'):
    return f'{int(t)} [end] 1a2b3c4 end: {how} x\n'


class Watched:
    """What both kinds of test ask of the watcher."""

    def put(self, name, text):
        p = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w') as f:
            f.write(text)

    def read(self, name):
        try:
            with open(os.path.join(self.root, name)) as f:
                return f.read()
        except OSError:
            return ''

    def has(self, name):
        return os.path.exists(os.path.join(self.root, name))

    def said(self):
        """The [planned] comments."""
        return [ln for ln in self.read('gh-acts').splitlines() if 'issue comment' in ln]

    def watch(self, *args):
        r = subprocess.run([BOSUN, 'watch', *args], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout


def stand_in(cls, **texts):
    for name, text in texts.items():
        with open(os.path.join(cls.bin, name), 'w') as f:
            f.write(text)
        os.chmod(os.path.join(cls.bin, name), 0o755)


@unittest.skipUnless(test_session_window.TMUX, 'tmux is not installed')
class Ends(Watched, test_session_window.Real):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        stand_in(cls, git=GIT, gh=GH)

    def began(self, n=20, plan=PLAN):
        job = self.plan(n, plan)
        self.assertEqual(self.ran('wb-ran', job, 'plans'), f'wb start planner {plan}\n')
        return job

    def test_a_round_that_ends_frees_the_queue_and_its_window_stays(self):
        first = self.began()
        second = self.plan(21, '21-other-plan')
        time.sleep(1)   # several looks of the job: it does not end while its round runs
        self.assertEqual([self.listing('plans')[j][0] for j in (first, second)], ['running', 'queued'])
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(first, 'plans'), '0')
        self.until(lambda: self.read('wb-ran') == 'wb start planner 21-other-plan\n')
        self.assertIn('plan-20', self.windows())

    def test_the_jobs_outcome_is_the_rounds_exit_status(self):
        job = self.began()
        self.put('round-ends', '3\n')
        self.assertEqual(self.exit_of(job, 'plans'), '3')
        self.assertIn('plan-20', self.windows())

    def test_an_interrupted_round_ends_the_job_too(self):
        stand_in(self, wb='#!/bin/sh\necho "wb $*" > "$BOSUN_ROOT/wb-ran"\nexec sleep 100\n')
        self.addCleanup(stand_in, self, wb=test_session_window.WB)
        job = self.began()
        self.tmux('send-keys', '-t', '=watchbill:=plan-20', 'C-c')
        self.assertIn(self.exit_of(job, 'plans'), ('130', '-126'))   # task-spooler 1.0.3 gives a byte with a sign
        self.assertIn('plan-20', self.windows())

    def test_a_round_that_goes_on_after_an_interrupt_is_not_ended(self):
        stand_in(self, wb=test_session_window.WB.replace('#!/bin/sh\n', '#!/bin/sh\ntrap ": > \\$BOSUN_ROOT/int" INT\n'))
        self.addCleanup(stand_in, self, wb=test_session_window.WB)
        job = self.began()
        self.tmux('send-keys', '-t', '=watchbill:=plan-20', 'C-c')
        self.until(lambda: self.has('int'))
        time.sleep(1)
        self.assertEqual(self.listing('plans')[job][0], 'running')
        self.put('round-ends', '4\n')
        self.assertEqual(self.exit_of(job, 'plans'), '4')

    def test_the_line_says_the_window_is_left_open_until_it_is_closed(self):
        job = self.began()
        self.put('round-ends', '0\n')
        self.exit_of(job, 'plans')
        line = lambda: [ln for ln in self.bosun('plans', 'done').stdout.splitlines() if ' plan-20 ' in ln]
        [ln] = line()
        self.assertRegex(ln, r'^plans +\d+ +done +plan-20 .* ended, window left open$')
        self.assertIn('wb start planner', self.bosun('out', f'p{job}').stdout)   # what was typed in it
        self.tmux('kill-window', '-t', '=watchbill:=plan-20')
        [ln] = line()
        self.assertNotIn('left open', ln)

    def test_the_watcher_closes_the_window_of_a_round_that_ended_and_says_planned_once(self):
        job = self.began()
        self.put('ref', end(time.time() + 1))
        time.sleep(1)
        self.put('round-ends', '0\n')
        self.exit_of(job, 'plans')
        self.watch()
        self.assertEqual(self.windows(), ['home'])
        self.assertEqual(len(self.said()), 1, self.said())
        self.assertIn(f'issue comment 20 -R example/repo --body [planned] {PLAN} round 3: ended cancelled', self.said()[0])
        self.watch()
        self.watch()
        self.assertEqual(len(self.said()), 1)

    def test_a_round_again_is_refused_while_the_window_of_the_last_is_open(self):
        job = self.began()
        self.put('round-ends', '0\n')
        self.exit_of(job, 'plans')
        r = self.bosun('plan', '-n', '20', PLAN)
        self.assertEqual((r.returncode, r.stdout), (1, ''))
        self.assertIn("the window of plan-20's last round is still open", r.stderr)


LIST = 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/1]\n'
CMD = f'[plan-20]/home/user/.local/bin/bosun run-plan plan-20 {PLAN}\n'
RUNNING = LIST + '7    running    /var/tmp/bosun/ts-out.A                              ' + CMD
FINISHED = LIST + '7    finished   /var/tmp/bosun/ts-out.A 0        60.00/0.00/0.00 ' + CMD


class Watcher(Watched, test_backends_bosun.Base):
    """The watcher's pass on one job of the plans queue, p7, whose round has the window @3 of the server 4000. Its record
    is <label>-p<id>.round: when it began, the server's pid, the window, the plan, and, once it has ended, when."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        stand_in(cls, git=GIT, gh=GH, tmux='''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
case $1 in
  list-windows|list-panes) cat "$BOSUN_ROOT/$1" 2>/dev/null ;;
  kill-window) : > "$BOSUN_ROOT/list-windows" ;;
esac
''')

    def setUp(self):
        super().setUp()
        self.env['BOSUN_TEST_TSP'] = os.path.join(self.root, 'tsp')
        self.now = int(time.time())
        self.put('list-windows', '4000 @3\n')
        self.put('list-panes', '4000 @3 /dev/pts/30 watchbill:plan-20\n')
        self.put('tsp/plans-i-7.txt', 'Start time: ' + time.strftime('%a %b %e %H:%M:%S %Y', time.gmtime(self.now - 3600)) + '\n')
        self.put('ref', end(self.now - 60))

    def job(self, listing, *record):
        self.put('tsp/plans-l.txt', listing)
        if record:
            self.put('watch/plan-20-p7.round', ' '.join(str(x) for x in record) + '\n')

    def killed(self):
        return [a for a in self.acts() if 'kill-window' in a]

    def test_a_job_that_has_ended_has_its_window_closed_by_its_number(self):
        self.job(FINISHED, self.now - 3600, 4000, '@3', PLAN, self.now - 50)
        self.assertIn('would: plan-20: round 3 of 20-some-plan ended (cancelled)', self.watch('-n'))
        self.assertEqual((self.killed(), self.said()), ([], []))
        self.watch()
        self.assertEqual((self.killed(), len(self.said())), (['tmux kill-window -t @3'], 1))

    def test_an_old_job_in_the_list_is_not_commented_on(self):
        self.job(FINISHED)   # it ended before Bosun kept a record of a round
        self.watch()
        self.assertEqual((self.killed(), self.said()), ([], []))

    def test_a_job_that_began_before_the_record_is_ended_as_before(self):
        self.job(RUNNING)
        self.watch()
        self.assertEqual((self.killed(), len(self.said())), (['tmux kill-window -t watchbill:plan-20'], 1))

    def test_a_later_rounds_window_is_left(self):
        self.put('list-windows', '4000 @8\n5000 @3\n')   # the next round's, and one of a new server with the same number
        self.job(FINISHED, self.now - 3600, 4000, '@3', PLAN, self.now - 50)
        self.watch()
        self.assertEqual((self.killed(), len(self.said())), ([], 1))

    def test_a_later_rounds_end_is_not_taken_for_this_ones(self):
        self.job(FINISHED, self.now - 3600, 4000, '@3', PLAN, self.now - 1800)   # it ended with no [end]
        self.watch()
        self.assertEqual((self.killed(), self.said()), ([], []))

    def two_rounds(self, *ends, ago=1000):
        """p7 ended 1000 s ago with no [end] of its own; p8, of the same plan, began 10 s later, and is over too."""
        t = self.now - ago
        self.job(FINISHED + FINISHED.splitlines(True)[1].replace('7 ', '8 ', 1), t - 600, 4000, '@3', PLAN, t)
        self.put('watch/plan-20-p8.round', f'{t + 10} 4000 @4 {PLAN} {t + 50}\n')
        self.put('ref', ''.join(end(t + x) for x in ends))
        self.watch()
        return [k for k in ('p7', 'p8') if self.has(f'watch/plan-20-{k}.planned')], len(self.said())

    def test_the_end_of_a_round_soon_after_is_said_once_and_is_that_rounds(self):
        self.assertEqual(self.two_rounds(40), (['p8'], 1))

    def test_nor_is_it_said_for_the_first_round_on_a_later_pass(self):
        for ago in (1000, 3560):   # p7's hour is nearly over, and p8's is not
            with self.subTest(ago=ago):
                self.setUp()
                self.two_rounds(40, ago=ago)
                self.watch()
                self.watch()
                self.assertEqual((len(self.said()), len(self.lines())), (1, 1))
                self.assertFalse(self.has('watch/plan-20-p7.planned'))

    def test_both_records_go_after_their_hour(self):
        self.put('list-windows', '')
        self.two_rounds(40, ago=3700)
        self.assertFalse(self.has('watch/plan-20-p7.round') or self.has('watch/plan-20-p8.round'))
        self.assertEqual(self.said(), [])

    def test_the_record_of_a_round_that_is_said_stays_its_hour_and_does_nothing(self):
        self.job(FINISHED, self.now - 3600, 4000, '@3', PLAN, self.now - 50)
        for _ in range(3):
            self.watch()
        self.assertTrue(self.has('watch/plan-20-p7.round'))
        self.assertEqual((len(self.killed()), len(self.said()), len(self.lines()), len(self.read('fetched').splitlines())),
                         (1, 1, 1, 1))
        self.assertNotIn('left open', self.bosun('plans', 'done').stdout)
        r = self.bosun('plan', '-n', '20', PLAN)
        self.assertEqual((r.returncode, r.stdout.startswith('would: queue in plans')), (0, True), r.stderr)

    def test_an_end_written_late_is_still_the_first_rounds(self):
        self.assertEqual(self.two_rounds(5), (['p7'], 1))

    def test_an_end_in_the_second_the_next_round_begins_is_not_lost(self):
        self.assertEqual(self.two_rounds(10, 40), (['p7', 'p8'], 2))

    def test_a_round_beside_another_of_its_plan_keeps_its_end(self):
        self.job(FINISHED, self.now - 3600, 4000, '@3', PLAN, self.now - 50)
        self.put('watch/plan-21-p8.round', f'{self.now - 1800} 4000 @4 {PLAN} {self.now - 1700}\n')   # began and ended meanwhile
        self.watch()
        self.assertTrue(self.has('watch/plan-20-p7.planned'))

    def test_nothing_to_look_for_fetches_nothing(self):
        self.job(LIST)
        self.watch()
        self.assertEqual(self.read('fetched'), '')
        self.job(FINISHED)
        self.watch()
        self.assertEqual(self.read('fetched'), '')
        self.job(RUNNING)
        self.watch()
        self.assertEqual(len(self.read('fetched').splitlines()), 1)

    def lines(self):
        return [x for x in self.logged() if x.startswith('plan-20: ') and 'planned' in x]

    def test_the_log_says_the_comment_once_it_is_made(self):
        self.put('gh-fails', '1\n')
        self.job(FINISHED, self.now - 3600, 4000, '@3', PLAN, self.now - 50)
        first = f'plan-20: round 3 of {PLAN} ended (cancelled); closed its window; [planned] could not be said on #20'
        for _ in range(3):
            self.watch()
            self.assertEqual(self.lines(), [first])
        self.put('gh-fails', '0\n')
        self.watch()
        self.watch()
        self.assertEqual(self.lines(), [first, f'plan-20: said [planned] on #20, of round 3 of {PLAN}'])

    def test_the_log_does_not_say_it_closed_a_window_that_was_gone(self):
        self.put('list-windows', '')
        self.job(FINISHED, self.now - 3600, 4000, '@3', PLAN, self.now - 50)
        self.watch()
        self.assertEqual(self.lines(), [
            f'plan-20: round 3 of {PLAN} ended (cancelled); its window was closed already; said [planned] on #20'])

    def test_a_comment_that_failed_is_made_on_the_next_pass(self):
        self.put('gh-fails', '1\n')
        self.job(FINISHED, self.now - 3600, 4000, '@3', PLAN, self.now - 50)
        self.watch()
        self.put('gh-fails', '0\n')
        self.watch()
        self.watch()
        self.assertEqual(len(self.said()), 2)   # the one that failed, and the one that did not

    def test_a_job_that_was_killed_has_ended_by_the_next_pass(self):
        self.job(LIST, self.now - 3600, 4000, '@3', PLAN)   # task-spooler no longer lists it, and it wrote no end
        self.watch()
        self.assertEqual((self.killed(), len(self.said())), (['tmux kill-window -t @3'], 1))
        self.assertRegex(self.read('watch/plan-20-p7.round'), r'^\d+ 4000 @3 20-some-plan \d+\n$')

    def test_a_job_begun_after_the_queue_was_listed_has_not_ended(self):
        record = f'{self.now + 600} 4000 @3 {PLAN}'
        self.job(LIST, record)
        self.watch()
        self.assertEqual(self.read('watch/plan-20-p7.round'), record + '\n')
        self.assertEqual((self.killed(), self.said()), ([], []))

    def test_the_record_goes_with_the_window(self):
        self.job(FINISHED, self.now - 9000, 4000, '@3', PLAN, self.now - 7200)
        self.watch()
        self.assertTrue(self.has('watch/plan-20-p7.round'))   # its window is open: the row says so
        self.put('list-windows', '')
        self.watch()
        self.assertFalse(self.has('watch/plan-20-p7.round'))

    def table(self, *procs):
        d = fake_proc([(30, 1, ['-sh'], 'S', self.now - 900, 4, 30, 0), *procs], btime=self.now - 86400)
        self.addCleanup(shutil.rmtree, d)
        self.env['BOSUN_PROC'] = d

    def running(self):
        self.put('ref', '')
        self.job(RUNNING, self.now - 3600, 4000, '@3', PLAN)

    def quiet_for(self, minutes):
        self.put('watch/plan-20-p7.quiet', f'{self.now - minutes * 60}\n')

    def test_a_window_with_no_round_for_ten_minutes_is_idle(self):
        self.running()
        self.table((90, 1, ['wb', 'start', 'planner', 'x'], 'S', self.now, 4, 9, 0))   # another window's
        self.watch()
        self.assertFalse(self.has('watch/plan-20-p7.idle'))
        self.assertTrue(self.has('watch/plan-20-p7.quiet'))
        self.quiet_for(9)
        self.watch()
        self.assertFalse(self.has('watch/plan-20-p7.idle'))
        self.quiet_for(11)
        self.watch('-n')
        self.assertFalse(self.has('watch/plan-20-p7.idle'))
        self.watch()
        self.watch()
        self.assertEqual(self.read('watch/plan-20-p7.idle'), f'{self.now - 660}\n')   # since when
        self.assertEqual(len([x for x in self.logged() if x.startswith('plan-20: p7 is idle')]), 1)
        # the round runs again in it: it leaves
        self.table((31, 30, ['wb', 'start', 'planner', PLAN], 'S', self.now, 4, 30, 0))
        self.watch()
        self.assertFalse(self.has('watch/plan-20-p7.idle') or self.has('watch/plan-20-p7.quiet'))

    def test_a_round_or_a_claude_in_the_window_is_not_idle(self):
        self.running()
        for argv in (['wb', 'start', 'planner', PLAN], ['claude', '--model', 'x']):
            for tty in (30, None):   # on the window's terminal, or under its shell with none
                with self.subTest(argv=argv[0], tty=tty):
                    self.table((31, 30, argv, 'S', self.now, 4, tty, 0))
                    self.quiet_for(60)
                    self.watch()
                    self.assertFalse(self.has('watch/plan-20-p7.idle'))

    def test_where_tmux_does_not_answer_nothing_is_said(self):
        self.running()
        self.table()
        self.put('list-panes', '')
        self.quiet_for(60)
        self.watch()
        self.assertFalse(self.has('watch/plan-20-p7.idle'))


class Oom(test_backends_bosun.Base):
    """The kernel takes the round's wb: the sh over it writes 137 before systemd ends the window."""

    def test_a_round_killed_for_memory_is_still_said_so(self):
        stand_in(self, **OOM)
        stand_in(self, wb='#!/bin/sh\nkill -9 $$\n', tmux='''#!/bin/sh
echo "tmux $1" >> "$BOSUN_ROOT/acts"
case $1 in new-window) echo "@3 4242 4000" ;; list-windows) echo "4000 @3" ;; send-keys) [ "$4" != -l ] || sh -c "$5" ;; esac
''')
        for pid, unit in (('4000', SERVER), ('4242', SCOPE)):
            self.write(os.path.join(self.root, 'proc', pid, 'cgroup'), CGROUP + unit + '\n')
        self.env['BOSUN_PROC'] = os.path.join(self.root, 'proc')
        self.write(os.path.join(self.root, 'journal'), 'killed\n')
        before = len(self.logged())
        r = self.bosun('run-plan', 'plan-20', PLAN)
        self.assertEqual(r.returncode, 137, r.stderr)
        self.assertEqual(self.logged()[before:], ['plan-20: finished (killed (OOM)); its window is gone'])


class Outside(unittest.TestCase):
    """A claude left in the window of a job that has ended holds memory and Claude that no queue's job answers for: it is
    outside the queues, with its window named, and takes a slot as any other there."""

    def test_a_claude_in_the_window_of_an_ended_job_is_outside(self):
        d = fake_proc([(30, 1, ['-sh'], 'S', NOW - 900, 4, 30, 0), (31, 30, ['claude'], 'S', NOW - 800, 400, 30, 9)])
        self.addCleanup(shutil.rmtree, d)
        for listing, want in ((RUNNING, []), (FINISHED, [(31, 'watchbill:plan-20', True)])):
            tsp = lambda q, *a: {'-l': listing if q == 'plans' else '', '-p': '4\n'}[a[0]]
            got = outside.scan(d, tsp=tsp, panes=lambda: 'watchbill:plan-20 /dev/pts/30\n')
            self.assertEqual([(e['pid'], e['terminal'], e['slot']) for e in got], want)


class Page(unittest.TestCase):
    """What the server sends: the samples' plans queue runs p3, plan-20."""

    def setUp(self):
        self.addCleanup(on_samples())
        self.w = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.w)
        shutil.rmtree(self.w)
        shutil.copytree(server.W, self.w)
        server.W = self.w

    def put(self, name, text):
        with open(os.path.join(self.w, name), 'w') as f:
            f.write(text)

    def collect(self):
        with mock.patch('time.time', return_value=NOW):
            return server.collect()

    def ended(self):
        """p3 has ended, and its window @3 is there."""
        was = server.tsp
        line = ('ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/1]\n'
                '3    finished   /var/tmp/bosun/ts-out.H 0        60.00/0.00/0.00 '
                '[plan-20]/home/user/.local/bin/bosun run-plan plan-20 20-sample-plan\n')
        server.tsp = lambda q, *a: line if (q, a) == ('plans', ('-l',)) else was(q, *a)
        self.put('plan-20-p3.round', f'{NOW - 900} 4000 @3 20-sample-plan {NOW - 60}\n')
        p = mock.patch.object(server, 'window_ids', lambda: {'4000 @3'}, create=True)
        p.start()
        self.addCleanup(p.stop)

    def test_an_idle_job_waits_for_you(self):
        self.put('plan-20-p3.idle', f'{NOW - 700}\n')
        rows = [w for w in self.collect()['waits_for_you'] if w['queue'] == 'plans']
        self.assertEqual(rows, [{
            'queue': 'plans', 'id': 3, 'label': 'plan-20', 'issue': 20, 'why': 'idle',
            'text': 'idle: no wb start planner runs in its window; look at it: bosun attach plan-20',
            'url': 'https://github.com/fa1k3n/watchbill/issues/20', 'link': '#20', 'stopped': NOW - 700}])
        [run] = [r for r in self.collect()['running'] if r['queue'] == 'plans']
        self.assertEqual(run['idle'], NOW - 700)
        with mock.patch('time.time', return_value=NOW):
            self.assertIn('plans/3', [r['key'] for r in server.push_waiting()['rows']])

    def test_one_that_is_not_idle_does_not(self):
        s = self.collect()
        self.assertFalse([w for w in s['waits_for_you'] if w['queue'] == 'plans'])
        self.assertNotIn('idle', [r for r in s['running'] if r['queue'] == 'plans'][0])

    def test_nor_one_that_has_ended(self):
        self.put('plan-20-p3.idle', f'{NOW - 700}\n')
        self.ended()
        self.assertFalse([w for w in self.collect()['waits_for_you'] if w['queue'] == 'plans'])

    def test_an_ended_job_says_its_window_is_open(self):
        self.ended()
        [row] = [d for d in self.collect()['history'] if d['queue'] == 'plans']
        self.assertEqual((row['window_open'], row['exit']), (True, '0'))
        self.assertTrue(server.detail('plans', 3)['window_open'])
        with mock.patch.object(server, 'capture', lambda label, at=None: ['$ ' + str(at)]):
            self.assertEqual(server.job_log('plans', 3)['lines'], ['$ @3'])

    def test_a_later_window_of_its_name_is_not_its_own(self):
        self.ended()
        server.windows = lambda: {'plan-20'}
        with mock.patch.object(server, 'window_ids', lambda: {'4000 @9'}, create=True):
            [row] = [d for d in self.collect()['history'] if d['queue'] == 'plans']
            self.assertNotIn('window_open', row)
            self.assertFalse(server.detail('plans', 3)['window_open'])

    def test_it_is_notified_once(self):
        row = {'queue': 'plans', 'label': 'plan-20', 'id': 3, 'stopped': NOW - 600}
        log = eta.parse_log("2026-12-09T09:55:00+00:00 plan-20: p3 waits for you; notified the owner's phone\n")
        self.assertTrue(notify.told(row, log))
        self.assertFalse(notify.told({**row, 'queue': 'sessions'}, log))


@unittest.skipUnless(NODE, 'node is not installed')
class Script(unittest.TestCase):
    def js(self, expr):
        js = read('app.js')
        lib = '\n'.join([const(js, 'esc'), const(js, 'pill'), function(js, 'buildEnd'), function(js, 'outcomePill'), const(js, 'WHY')])
        r = subprocess.run([NODE, '-e', f'{lib}\nprocess.stdout.write(String({expr}))'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_the_row_of_an_ended_job_says_its_window_is_left_open(self):
        self.assertIn('>ended, window left open<', self.js("outcomePill({queue: 'plans', exit: '0', window_open: true})"))
        self.assertNotIn('left open', self.js("outcomePill({queue: 'plans', exit: '0'})"))

    def test_an_idle_row_says_where_it_is_from(self):
        self.assertIn('window', self.js('WHY.idle'))
        self.assertIn('j.idle', function(read('app.js'), 'runningCells'))


if __name__ == '__main__':
    unittest.main()
