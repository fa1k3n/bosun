"""A row Outside the queue whose command is `wb start <role> …` gets the bar "of its median" and an ETA, as a session
does, from the median length of that role's earlier runs as Bosun has seen them (#109). The watcher's pass says in its
log when it first sees an outside `wb start <role>`, and when it no longer sees it, with how long it ran from its first
sight; eta.py reads those lengths. A role with fewer than three runs has no bar and no ETA; another outside command none.
task-spooler and tmux are stand-ins, the process table is the tests' own; nothing real is asked."""
import json
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

from helpers import NOW, REPO, eta, on_samples, server
from test_outside import HOST, PANES, T, fake_proc, stand_in_tsp
import outside

NODE = shutil.which('node')


def stamp(t):
    return time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(t))


def log(*lines):
    return eta.parse_log(''.join(f'{stamp(t)} {text}\n' for t, text in lines))


def wb(pid, role, start, plan='p', state='running'):
    return {'pid': pid, 'kind': 'wb', 'role': role, 'cmd': f'wb start {role} {plan}', 'start': start, 'rss': 2 ** 30,
            'cpu': 1.0, 'state': state, 'terminal': 'an ssh terminal', 'slot': True}


class Role(unittest.TestCase):
    def test_the_role_of_an_outside_wb_start(self):
        proc = fake_proc(HOST + [(600, 1, ['wb', 'start', '--unattended', 'reviewer', 'x'], 'S', T, 10, None, 0)])
        self.addCleanup(shutil.rmtree, proc)
        by = {e['pid']: e for e in outside.scan(proc, tsp=stand_in_tsp, panes=lambda: PANES)}
        self.assertEqual((by[103]['role'], by[202]['role'], by[600]['role']), ('planner', 'coder', 'reviewer'))
        self.assertIsNone(by[500].get('role'))   # a claude
        self.assertIsNone(by[401].get('role'))   # an Ollama runner


class Watched(unittest.TestCase):
    """The lines of the watcher's pass: one at first sight, one at the end."""

    def test_first_sight(self):
        self.assertEqual(outside.watch_lines([wb(103, 'planner', T, '410-x')], [], NOW),
                         [f'outside: wb start planner 410-x (pid 103 from {T}): seen'])

    def test_seen_and_still_there_says_nothing(self):
        seen = log((NOW - 600, f'outside: wb start planner 410-x (pid 103 from {T}): seen'))
        self.assertEqual(outside.watch_lines([wb(103, 'planner', T, '410-x')], seen, NOW), [])

    def test_its_end_from_its_first_sight(self):
        seen = log((NOW - 3720, f'outside: wb start planner 410-x (pid 103 from {T}): seen'))
        self.assertEqual(outside.watch_lines([], seen, NOW),
                         [f'outside: wb start planner 410-x (pid 103 from {T}): ended; planner ran 3720s'])
        ended = seen + log((NOW, f'outside: wb start planner 410-x (pid 103 from {T}): ended; planner ran 3720s'))
        self.assertEqual(outside.watch_lines([], ended, NOW + 120), [])

    def test_a_new_process_of_the_same_pid_is_another_run(self):
        seen = log((NOW - 3720, f'outside: wb start planner 410-x (pid 103 from {T}): seen'))
        self.assertEqual(outside.watch_lines([wb(103, 'coder', NOW - 60, 'y')], seen, NOW), [
            f'outside: wb start planner 410-x (pid 103 from {T}): ended; planner ran 3720s',
            f'outside: wb start coder y (pid 103 from {NOW - 60}): seen'])

    def test_other_commands_are_not_watched(self):
        others = [dict(wb(500, None, T), kind='claude', cmd='claude --model x'),
                  dict(wb(401, None, T), kind='ollama', cmd='ollama runner', slot=False)]
        self.assertEqual(outside.watch_lines(others, [], NOW), [])

    def test_a_suspended_one_is_still_there(self):
        seen = log((NOW - 600, f'outside: wb start planner 410-x (pid 103 from {T}): seen'))
        self.assertEqual(outside.watch_lines([wb(103, 'planner', T, '410-x', 'suspended')], seen, NOW), [])


def runs(role, *lengths, pid=700):
    out = []
    for i, n in enumerate(lengths):
        start = NOW - 86400 + i * 10000
        out.append((start + n, f'outside: wb start {role} p{i} (pid {pid + i} from {start - 30}): ended; {role} ran {n}s'))
    return out


class Lengths(unittest.TestCase):
    def test_the_lengths_by_role(self):
        got = eta.outside_runs(log(*runs('planner', 1200, 3600, 2400), *runs('coder', 900, pid=800),
                                   (NOW, 'issue-11: finished (report); closed its window')))
        self.assertEqual(got, {'planner': [1200, 3600, 2400], 'coder': [900]})

    def test_a_run_under_5_minutes_did_no_work(self):
        self.assertEqual(eta.outside_runs(log(*runs('planner', 120, 1200))), {'planner': [1200]})

    def test_the_median_of_a_role_with_three_runs_or_more(self):
        by = {'planner': [1200, 3600, 2400], 'coder': [900, 1000]}
        self.assertEqual((eta.role_median(by, 'planner'), eta.role_median(by, 'coder'), eta.role_median(by, 'x')),
                         (2400, None, None))


class Page(unittest.TestCase):
    """collect(): the planner outside, of a role with three runs, has its median, its ETA and whether it is past it;
    the coder, with two, and the claude have none."""

    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc(HOST)
        back = on_samples()
        try:
            server.PROC = cls.proc
            server.tmux_panes = lambda: PANES
            more = log(*runs('planner', 1200, 3600, 2400), *runs('coder', 900, 1000, pid=800))
            logged = server.LOG.get
            with mock.patch.object(server.LOG, 'get', lambda: logged() + more), \
                    mock.patch('time.time', return_value=NOW):
                cls.s = server.collect()
        finally:
            back()
        cls.by = {o['pid']: o for o in cls.s['outside']}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_a_role_with_three_runs(self):
        o = self.by[103]   # wb start planner, an hour: past its median of 40 minutes
        self.assertEqual((o['median'], o['eta'], o['over']), (2400, T + 2400, True))

    def test_a_role_with_fewer_has_none(self):
        self.assertNotIn('median', self.by[202])   # wb start coder: two runs
        self.assertNotIn('eta', self.by[202])

    def test_another_command_has_none(self):
        self.assertNotIn('median', self.by[500])
        self.assertNotIn('eta', self.by[401])


@unittest.skipUnless(shutil.which('sh'), 'no sh')
class Bosun(unittest.TestCase):
    """The watcher's pass writes the lines to its log; with -n it says them and writes nothing."""

    @classmethod
    def setUpClass(cls):
        from test_bosun import Base
        Base.setUpClass.__func__(cls)
        cls.start = int(time.time()) - 600
        cls.proc = fake_proc([
            (1, 0, ['systemd'], 'S', cls.start - 9000, 1, None, 0),
            (10, 1, ['tmux'], 'S', cls.start - 9000, 1, None, 0),
            (11, 10, ['bash'], 'S', cls.start, 1, 3, 0),
            (12, 11, ['wb', 'start', 'coder', 'demo-plan'], 'S', cls.start, 1536, 3, 0)], btime=cls.start - 9000)
        cls.env.update(BOSUN_PROC=cls.proc)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)
        shutil.rmtree(cls.proc)

    def run_bosun(self, *args, env=None):
        return subprocess.run([os.path.join(REPO, 'bosun'), *args], env={**self.env, **(env or {})}, capture_output=True,
                              text=True, timeout=60)

    def test_a_dry_pass_says_it(self):
        r = self.run_bosun('watch', '-n')
        self.assertIn(f'would: outside: wb start coder demo-plan (pid 12 from {self.start}): seen', r.stdout.splitlines())

    def test_a_pass_writes_it_to_the_log(self):
        root = os.path.join(self.dir, 'root-real-pass')   # a copy: a real pass writes its log
        shutil.copytree(self.env['BOSUN_ROOT'], root)
        self.run_bosun('watch', env={'BOSUN_ROOT': root})   # the stand-in gh fails: the pass stops at the network, after this
        with open(os.path.join(root, 'watch', 'watch.log')) as f:
            lines = [ln.split(' ', 1)[1] for ln in f.read().splitlines()]
        self.assertIn(f'outside: wb start coder demo-plan (pid 12 from {self.start}): seen', lines)


@unittest.skipUnless(NODE, 'node is not installed')
class Row(unittest.TestCase):
    """The row of a session outside shows the bar and the ETA as a session's row does."""

    @classmethod
    def setUpClass(cls):
        from test_motion import const, function, read
        js = read('app.js')
        cls.js = js
        cls.lib = '\n'.join(['let skew = 0;', const(js, 'now'), function(js, 'at'), const(js, 'barStyle'),
                             function(js, 'progress'), function(js, 'etaCell')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True, env={**os.environ, 'TZ': 'UTC'})
        return json.loads(out.stdout)

    def test_the_bar_and_the_eta(self):
        t = int(time.time())
        o = {'start': t - 1200, 'median': 2400, 'eta': t + 1200, 'over': False}
        bar, cell = self.run_js(f'[progress({json.dumps(o)}), etaCell({json.dumps(o)})]')
        self.assertIn(f'data-bar="{t - 1200}" data-median="2400"', bar)
        self.assertEqual(cell, '~' + time.strftime('%H:%M', time.gmtime(t + 1200)))
        self.assertIn('over its median', self.run_js(f'etaCell({json.dumps({**o, "over": True})})'))

    def test_none_without_a_median(self):
        self.assertEqual(self.run_js('[progress({start: 1}), etaCell({start: 1})]'), ['', ''])

    def test_the_row_of_the_outside_has_them(self):
        # a session outside is a row of Running (#179), whose cells are a session's: the bar, or on a phone the time
        # where there is none (#111), and the ETA
        from test_motion import function
        self.assertIn('barCell(j), etaCell(j)', function(self.js, 'runningCells'))
        self.assertNotIn('function outsideTable', self.js)


if __name__ == '__main__':
    unittest.main()
