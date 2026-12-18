"""A session outside the queues is a row of Running, not a table of its own (#179): a `wb start` run by hand, from VS Code
or a terminal, has the row of a session, among the queue's, in the same columns: its kind (plan for a planner, session
for another role) with a tag "outside" beside it, its plan's name and its role as its activity, its model and tokens from
its transcript (#170), found in the folder its claude runs in, its time, median and ETA, and its load line (#159, #162).
It has no Stop: the cell says "outside". A click opens its pane: its command, terminal, pid, load and tokens. When it
ends it goes into History, marked outside, from the watcher's log of it (#109). The process table, task-spooler, tmux
and the transcripts are the tests' own; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from helpers import NOW, WEB, eta, on_samples, server
from test_outside import HOST, PANES, T, fake_proc, stand_in_tsp
import outside

NODE = shutil.which('node')
CHECKOUT = '/home/user/src/watchbill'   # where the planner's claude runs: the folder open in VS Code
OTHER = '/home/user/Documents/github/other'
EARLIER = NOW - 86400   # an earlier planner round started by hand, which ran 50 minutes
ROUND = '821-status-says-what'


def stamp(t):
    return time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(t))


def log(*lines):
    return eta.parse_log(''.join(f'{stamp(t)} {text}\n' for t, text in lines))


EARLIER_LOG = [(EARLIER + 10, f'outside: wb start planner {ROUND} (pid 700 from {EARLIER}): seen'),
               (EARLIER + 3000, f'outside: wb start planner {ROUND} (pid 700 from {EARLIER}): ended; planner ran 2990s')]


def transcript(projects, path, sid, at, output):
    """A transcript of a session started in path, its first line at the time given, of opus."""
    d = os.path.join(projects, re.sub(r'[^A-Za-z0-9]', '-', path))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, sid + '.jsonl'), 'w') as f:
        f.write(json.dumps({'timestamp': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(at)), 'sessionId': sid,
                            'message': {'model': 'claude-opus-5-5', 'usage': {
                                'input_tokens': 0, 'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 0,
                                'output_tokens': output}}}) + '\n')


def host_proc():
    """The tests' host, with the folders the outside planner and its claude run in."""
    proc = fake_proc(HOST)
    os.symlink('/home/user', os.path.join(proc, '103', 'cwd'))   # wb start, where it was typed
    os.symlink(CHECKOUT, os.path.join(proc, '104', 'cwd'))       # its claude, in the checkout
    return proc


class Found(unittest.TestCase):
    """outside.py: of a wb start, its plan; of each, the folder its claude runs in; its kind and activity on the page."""

    @classmethod
    def setUpClass(cls):
        cls.proc = host_proc()
        cls.by = {e['pid']: e for e in outside.scan(cls.proc, tsp=stand_in_tsp, panes=lambda: PANES)}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_the_plan_of_a_wb_start(self):
        self.assertEqual((self.by[103]['plan'], self.by[202]['plan']), ('410-build-once-promote', '371-tests-held'))
        self.assertIsNone(self.by[500].get('plan'))
        self.assertEqual(outside.plan_of(['wb', 'start', '--unattended', 'reviewer', '--x', 'p9']), 'p9')
        self.assertIsNone(outside.plan_of(['wb', 'start', 'planner']))

    def test_the_folder_is_its_claudes(self):
        self.assertEqual(self.by[103]['folder'], CHECKOUT)   # not the wb's own, /home/user
        self.assertIsNone(self.by[202]['folder'])           # the table does not say it

    def test_its_kind_and_activity(self):
        self.assertEqual(outside.activity(self.by[103]), ('plan', '410-build-once-promote · planner'))
        self.assertEqual(outside.activity(self.by[202]), ('session', '371-tests-held · coder'))
        self.assertEqual(outside.activity(self.by[500]), ('session', 'claude --model x'))
        self.assertEqual(outside.activity({'kind': 'wb', 'role': 'planner', 'cmd': 'wb start planner'}), ('plan', 'planner'))

    def test_the_runs_that_ended_from_the_watchers_log(self):
        got = outside.ended(log(*EARLIER_LOG, (NOW - 60, f'outside: wb start coder x (pid 701 from {NOW - 900}): seen')))
        self.assertEqual(got, [{'pid': 700, 'start': EARLIER, 'end': EARLIER + 3000, 'cmd': f'wb start planner {ROUND}'}])


def tried(f):
    """What f gives, or what it raised, for the test that reads it to raise again."""
    try:
        return f()
    except Exception as e:   # noqa: BLE001
        return e


def given(x):
    if isinstance(x, Exception):
        raise x
    return x


class Page(unittest.TestCase):
    """What the page is sent: the row in Running, the entry in History, their panes, and the load sampled."""

    @classmethod
    def setUpClass(cls):
        cls.proc = host_proc()
        cls.projects = tempfile.mkdtemp(prefix='bosun-test-projects-')
        transcript(cls.projects, CHECKOUT, 'round', T + 7, 500)       # the planner's claude began at T + 5
        transcript(cls.projects, OTHER, 'nearer', T + 2, 9)           # nearer its start, in another folder
        transcript(cls.projects, '/home/user/elsewhere', 'earlier', EARLIER + 5, 77)
        back = on_samples()
        try:
            server.PROC = cls.proc
            server.tmux_panes = lambda: PANES
            server.TOKENS = server.Tokens(cls.projects, every=True)
            server.TOKENS.scan()
            more = log(*EARLIER_LOG)
            logged = server.LOG.get
            with mock.patch.object(server.LOG, 'get', lambda: logged() + more), mock.patch('time.time', return_value=NOW):
                cls.s = server.collect()
                cls.d, cls.h, cls.none, cls.wants = (tried(lambda: server.detail('outside', 103)),
                                                     tried(lambda: server.detail('outside', 700)),
                                                     tried(lambda: server.detail('outside', 99999)),
                                                     tried(server.load_wants))
        finally:
            back()
        cls.run_ = {(r['queue'], r['id']): r for r in cls.s['running']}
        cls.hist = {(r['queue'], r['id']): r for r in cls.s['history']}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)
        shutil.rmtree(cls.projects)

    def test_an_outside_planner_is_a_row_of_running(self):
        r = self.run_[('outside', 103)]
        self.assertEqual((r['kind'], r['outside'], r['label'], r['start'], r['cmd']),
                         ('plan', True, '410-build-once-promote · planner', T, 'wb start planner 410-build-once-promote'))
        self.assertIn('outside/103', [e['key'] for e in self.s['nest']['running']])
        self.assertTrue(r['suspended'])   # Ctrl-Z in its terminal

    def test_another_role_and_a_claude_are_sessions(self):
        self.assertEqual((self.run_[('outside', 202)]['kind'], self.run_[('outside', 202)]['label']),
                         ('session', '371-tests-held · coder'))
        self.assertEqual((self.run_[('outside', 500)]['kind'], self.run_[('outside', 500)]['label']),
                         ('session', 'claude --model x'))

    def test_its_model_and_tokens_are_of_its_claudes_folder(self):
        r = self.run_[('outside', 103)]
        self.assertEqual((r['models'], r['tokens']), (['claude-opus-5-5'], 500))   # not the nearer one of another folder

    def test_the_queues_rows_are_as_they_were(self):
        self.assertEqual([k for k in self.run_ if k[0] != 'outside'],
                         [('sessions', 49), ('sessions', 50), ('plans', 3), ('builds', 7)])
        self.assertEqual([o['pid'] for o in self.s['outside']], [202, 103, 302, 401, 500])   # the boxes' list stays

    def test_its_entry_in_history_when_it_ended(self):
        h = self.hist[('outside', 700)]
        self.assertEqual((h['kind'], h['outside'], h['label'], h['start'], h['end'], h['run']),
                         ('plan', True, f'{ROUND} · planner', EARLIER, EARLIER + 3000, 3000))
        self.assertEqual((h['outcome'], h['failed'], h['tokens']), ('ended', False, 77))
        self.assertIn('outside/700', [e['key'] for e in self.s['nest']['history']])

    def test_its_pane(self):
        d = given(self.d)
        self.assertEqual((d['queue'], d['id'], d['state'], d['label'], d['cmd'], d['terminal'], d['start']),
                         ('outside', 103, 'running', '410-build-once-promote · planner',
                          'wb start planner 410-build-once-promote', 'an ssh terminal', T))
        self.assertEqual(d['tokens']['claude-opus-5-5']['output'], 500)
        self.assertTrue(d['suspended'])

    def test_its_pane_once_it_ended(self):
        h = given(self.h)
        self.assertEqual((h['state'], h['label'], h['start'], h['end'], h['outcome']),
                         ('finished', f'{ROUND} · planner', EARLIER, EARLIER + 3000, 'ended'))
        self.assertEqual(h['tokens']['claude-opus-5-5']['output'], 77)
        self.assertIsNone(given(self.none))

    def test_its_load_is_sampled_from_its_pid(self):
        self.assertEqual(given(self.wants)['outside/103'], {'host': None, 'run': (T, '410-build-once-promote · planner'),
                                                     'start': T, 'pid': 103})
        self.assertTrue(server.load_over('outside/103'))   # one the table no longer has has ended

    def test_its_kept_load_is_given_once_it_ended(self):
        line = [[EARLIER + 60, None, 2 ** 30], [EARLIER + 120, 1.0, 2 ** 30]]
        store = mock.Mock(db=object(), runs=lambda job: (([(EARLIER, f'{ROUND} · planner', EARLIER + 3000, line)], True)
                                                       if job == 'outside/700' else ((), True)))
        with mock.patch.object(server, 'STORE', store):
            got = server.ended_loads([f'outside/700@{EARLIER}'])
        self.assertEqual(got['jobs'], {f'outside/700@{EARLIER}': line})

    def test_the_server_answers_for_its_pane(self):
        with open(os.path.join(WEB, 'server.py'), encoding='utf-8') as f:
            src = f.read()
        self.assertIn(r"/api/job/(builds|sessions|plans|held|outside)/(\d+)", src)


@unittest.skipUnless(NODE, 'node is not installed')
class Row(unittest.TestCase):
    """The page's row of a session outside, run in node: its kind with the tag outside, no Stop, the cell "outside"."""

    @classmethod
    def setUpClass(cls):
        from test_motion import const, function, read
        from test_phone import ESC
        js = cls.js = read('app.js')
        stubs = ''.join(f'const {n} = () => "{n}";\n' for n in (
            'activity', 'icons', 'onBackend', 'since', 'barCell', 'etaCell', 'modelCell', 'tokensCell', 'loadCell', 'doingNote',
            'dur', 'at', 'whyCell', 'prLink', 'outcomePill', 'badge'))
        def part(take, name):   # one the script lacks fails the tests that run it, each on its own
            try:
                return take(js, name)
            except AssertionError:
                return ''
        cls.lib = '\n'.join(
            [ESC, 'let skew = 0, state = { stop: true };', stubs] +
            [part(const, n) for n in ('now', 'QUEUE', 'OUTSIDE', 'KIND', 'kindOf', 'pill', 'rowStop', 'ID', 'filter')] +
            [part(function, n) for n in ('kindTag', 'outsideState', 'outsideMark', 'stopButton', 'withStop', 'runningCells', 'historyCells',
                                         'picks', 'matches', 'narrowing')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}) ?? "null");'],
                             capture_output=True, text=True, check=True, env={'TZ': 'UTC'})
        return json.loads(out.stdout)

    ROW = {'queue': 'outside', 'id': 530036, 'kind': 'plan', 'outside': True, 'label': f'{ROUND} · planner',
           'cmd': f'wb start planner {ROUND}', 'state': 'running', 'start': NOW - 600, 'terminal': 'an ssh terminal'}

    def x(self, where='running', **kw):
        return json.dumps({'where': where, 'key': 'outside/530036', 'j': {**self.ROW, **kw}})

    def test_the_row_of_an_outside_wb_start_has_no_stop(self):
        cells = self.run_js(f'withStop(runningCells({self.x()}), {self.x()})')
        self.assertRegex(cells[0], r'>plan</span>.*>outside</span>')   # its kind, and the tag beside it
        self.assertIn('>outside<', cells[-1])
        self.assertNotIn('data-stop', ''.join(cells))
        session = json.dumps({'where': 'running', 'key': 'sessions/49', 'j': {'queue': 'sessions', 'id': 49, 'label': 'issue-11', 'state': 'running'}})
        self.assertIn('data-stop', self.run_js(f'withStop(runningCells({session}), {session})')[-1])   # a queue's has one

    def test_a_suspended_one_says_so(self):
        last = self.run_js(f'runningCells({self.x(suspended=True)}).at(-1)')
        self.assertIn('>outside<', last)
        self.assertIn('suspended', last)

    def test_another_role_is_a_session(self):
        self.assertIn('>session</span>', self.run_js(f'runningCells({self.x(kind="session")})[0]'))

    def test_its_entry_in_history_is_marked_outside(self):
        cells = self.run_js(f'historyCells({self.x("history", state="finished", end=NOW, outcome="ended")})')
        self.assertRegex(cells[0], r'>plan</span>.*>outside</span>')

    def test_the_filter_takes_it_by_its_kind_and_by_the_word_outside(self):
        j = json.dumps(self.ROW)
        self.assertEqual(self.run_js(f'[(filter.kinds = new Set(["plan"]), picks({j})), (filter.kinds = new Set(["build"]), picks({j}))]'),
                         [True, False])
        self.assertEqual(self.run_js(f'[(filter.q = "outside 821", matches({j})), (filter.q = "builds", matches({j}))]'), [True, False])

    def test_the_table_of_its_own_is_gone(self):
        from test_motion import function
        self.assertNotIn('outsideTable', self.js)
        self.assertNotIn('Outside the queue (', function(self.js, 'drawTables'))

    def test_a_click_opens_its_pane(self):
        from test_motion import function
        self.assertIn('builds|sessions|plans|held|outside', function(self.js, 'fromHash'))
        pane = function(self.js, 'renderDetail')
        self.assertIn('d.terminal', pane)   # its terminal and pid; its load and tokens as a session's


if __name__ == '__main__':
    unittest.main()
