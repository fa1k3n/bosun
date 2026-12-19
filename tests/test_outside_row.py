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


ELSEWHERE = '/home/user/elsewhere'   # where the earlier round's claude ran
EARLIER_LOG = [(EARLIER + 10, f'outside: wb start planner {ROUND} (pid 700 from {EARLIER}): seen'),
               (EARLIER + 10, f'outside: wb start planner {ROUND} (pid 700 from {EARLIER}): its claude from {EARLIER + 3} in {ELSEWHERE}'),
               (EARLIER + 3000, f'outside: wb start planner {ROUND} (pid 700 from {EARLIER}): ended; planner ran 2990s')]
REUSED = EARLIER + 20000   # pid 103, the running planner's, was an earlier round's too
NO_FOLDER = EARLIER + 30000   # a round logged before its folder was (#179's review): no tokens, rather than a guess
TWO = EARLIER + 40000   # two rounds started from VS Code in two checkouts a second apart, the second slower to begin
OPTS = '/home/user/src/opts'   # where a wb start with options runs its claude, five minutes after it began
MORE_LOG = [(REUSED + 10, f'outside: wb start planner old-round (pid 103 from {REUSED}): seen'),
            (REUSED + 10, f'outside: wb start planner old-round (pid 103 from {REUSED}): its claude from {REUSED + 2} in {ELSEWHERE}'),
            (REUSED + 900, f'outside: wb start planner old-round (pid 103 from {REUSED}): ended; planner ran 890s'),
            (NO_FOLDER + 10, f'outside: wb start coder nf (pid 702 from {NO_FOLDER}): seen'),
            (NO_FOLDER + 900, f'outside: wb start coder nf (pid 702 from {NO_FOLDER}): ended; coder ran 890s'),
            (TWO + 10, f'outside: wb start planner a (pid 720 from {TWO}): its claude from {TWO} in /home/user/src/a'),
            (TWO + 10, f'outside: wb start planner b (pid 721 from {TWO + 1}): its claude from {TWO + 1} in /home/user/src/b'),
            (TWO + 900, f'outside: wb start planner a (pid 720 from {TWO}): ended; planner ran 890s'),
            (TWO + 900, f'outside: wb start planner b (pid 721 from {TWO + 1}): ended; planner ran 890s'),
            (NO_FOLDER + 2000, f'outside: wb start --runner local --unattended planner 822-opts (pid 710 from {NO_FOLDER + 1000}): ended; planner ran 900s')]


def transcript(projects, path, sid, at, output):
    """A transcript of a session started in path, its first line at the time given, of opus."""
    d = os.path.join(projects, re.sub(r'[^A-Za-z0-9]', '-', path))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, sid + '.jsonl'), 'w') as f:
        f.write(json.dumps({'timestamp': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(at)), 'sessionId': sid,
                            'message': {'model': 'claude-opus-5-5', 'usage': {
                                'input_tokens': 0, 'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 0,
                                'output_tokens': output}}}) + '\n')


# a wb start with options before its role, whose claude began five minutes after it (fetch, worktree, checks)
WITH_OPTIONS = [(600, 1, ['wb', 'start', '--runner', 'local', '--unattended', 'planner', '822-opts', '--prompt'], 'S', T + 50, 10, None, 1),
                (601, 600, ['claude', '--model', 'opus'], 'S', T + 350, 100, None, 1)]


def host_proc():
    """The tests' host, with the folders the outside planners and their claudes run in."""
    proc = fake_proc(HOST + WITH_OPTIONS)
    os.symlink('/home/user', os.path.join(proc, '103', 'cwd'))   # wb start, where it was typed
    os.symlink(CHECKOUT, os.path.join(proc, '104', 'cwd'))       # its claude, in the checkout
    os.symlink(OPTS, os.path.join(proc, '601', 'cwd'))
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
        self.assertEqual(got, [{'pid': 700, 'start': EARLIER, 'end': EARLIER + 3000, 'cmd': f'wb start planner {ROUND}',
                                'claude': EARLIER + 3, 'folder': ELSEWHERE}])
        # a run logged before the folder was has none
        self.assertEqual(outside.ended(log(EARLIER_LOG[0], EARLIER_LOG[2])),
                         [{'pid': 700, 'start': EARLIER, 'end': EARLIER + 3000, 'cmd': f'wb start planner {ROUND}'}])

    def test_the_claude_and_its_start(self):
        self.assertEqual((self.by[103]['claude'], self.by[600]['claude'], self.by[600]['folder']), (T + 5, T + 350, OPTS))
        self.assertEqual(self.by[202]['claude'], T - 190)   # node with claude-code's script
        self.assertEqual(self.by[401]['claude'], None)        # an Ollama runner has none

    def test_options_before_the_role(self):
        argv = ['wb', 'start', '--runner', 'local', '--unattended', 'planner', '822-opts', '--prompt']
        self.assertEqual((outside.role_of(argv), outside.plan_of(argv)), ('planner', '822-opts'))
        self.assertEqual(self.by[600]['cmd'], 'wb start --runner local --unattended planner 822-opts')   # as it is logged
        self.assertEqual(outside.activity(self.by[600]), ('plan', '822-opts · planner'))
        self.assertEqual(outside.role_of(['wb', 'start', '--format=json', 'coder', 'x']), 'coder')


class Watched(unittest.TestCase):
    """The watcher's lines keep the start and folder of a run's claude, once it is seen, for its transcript after it ended."""

    def wb(self, claude=None, folder=None):
        return {'pid': 103, 'kind': 'wb', 'role': 'planner', 'plan': '410-x', 'cmd': 'wb start planner 410-x', 'start': T,
                'state': 'running', 'claude': claude, 'folder': folder}

    def test_first_seen_with_its_claude(self):
        self.assertEqual(outside.watch_lines([self.wb(T + 5, CHECKOUT)], [], NOW), [
            f'outside: wb start planner 410-x (pid 103 from {T}): seen',
            f'outside: wb start planner 410-x (pid 103 from {T}): its claude from {T + 5} in {CHECKOUT}'])

    def test_its_claude_seen_later_and_once(self):
        seen = log((NOW - 600, f'outside: wb start planner 410-x (pid 103 from {T}): seen'))
        self.assertEqual(outside.watch_lines([self.wb(None, '/home/user')], seen, NOW), [])   # no claude yet
        line = f'outside: wb start planner 410-x (pid 103 from {T}): its claude from {T + 400} in {CHECKOUT}'
        self.assertEqual(outside.watch_lines([self.wb(T + 400, CHECKOUT)], seen, NOW), [line])
        self.assertEqual(outside.watch_lines([self.wb(T + 400, CHECKOUT)], seen + log((NOW, line)), NOW + 120), [])
        # the lines of before read as they did
        self.assertEqual(eta.outside_runs(log((NOW, line), (NOW + 600, f'outside: wb start planner 410-x (pid 103 from {T}): ended; planner ran 4200s'))),
                         {'planner': [4200]})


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
        transcript(cls.projects, ELSEWHERE, 'earlier', EARLIER + 9, 77)      # its claude began at EARLIER + 3
        transcript(cls.projects, OTHER, 'nearer-earlier', EARLIER + 5, 8)     # nearer, in another folder, once it ended
        transcript(cls.projects, ELSEWHERE, 'reused', REUSED + 4, 66)
        transcript(cls.projects, OTHER, 'no-folder', NO_FOLDER + 3, 5)       # near the round of no folder, which takes none
        transcript(cls.projects, '/home/user/src/a', 'a', TWO + 3, 11)
        transcript(cls.projects, '/home/user/src/b', 'b', TWO + 30, 22)    # b's own: further from its start than a's
        transcript(cls.projects, OPTS, 'opts', T + 352, 40)                  # its claude began five minutes after the wb
        back = on_samples()
        try:
            server.PROC = cls.proc
            server.tmux_panes = lambda: PANES
            server.TOKENS = server.Tokens(cls.projects, every=True)
            server.TOKENS.scan()
            more = log(*EARLIER_LOG, *MORE_LOG)
            logged = server.LOG.get
            with mock.patch.object(server.LOG, 'get', lambda: logged() + more), mock.patch('time.time', return_value=NOW):
                cls.s = server.collect()
                # the pane takes what the last pass found: the table is not read again for it (#179's review, f5)
                with mock.patch.object(server.outside, 'scan', side_effect=AssertionError('the table is read again')):
                    cls.d, cls.h, cls.r, cls.none, cls.wants = (tried(lambda: server.outside_detail(103, T)),
                                                                tried(lambda: server.outside_detail(700, EARLIER)),
                                                                tried(lambda: server.outside_detail(103, REUSED)),
                                                                tried(lambda: server.outside_detail(99999, T)),
                                                                tried(server.load_wants))
        finally:
            back()
        cls.run_ = {(r['queue'], r.get('pid', r['id'])): r for r in cls.s['running']}
        cls.hist = {(r['queue'], r['id']): r for r in cls.s['history']}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)
        shutil.rmtree(cls.projects)

    def test_an_outside_planner_is_a_row_of_running(self):
        r = self.run_[('outside', 103)]
        self.assertEqual((r['kind'], r['outside'], r['label'], r['start'], r['cmd']),
                         ('plan', True, '410-build-once-promote · planner', T, 'wb start planner 410-build-once-promote'))
        self.assertEqual((r['id'], r['pid']), (f'103@{T}', 103))   # a run is its pid and its start
        self.assertIn(f'outside/103@{T}', [e['key'] for e in self.s['nest']['running']])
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
        self.assertEqual([o['pid'] for o in self.s['outside']], [202, 103, 302, 600, 401, 500])   # the boxes' list stays

    def test_its_entry_in_history_when_it_ended(self):
        h = self.hist[('outside', f'700@{EARLIER}')]
        self.assertEqual((h['kind'], h['outside'], h['label'], h['start'], h['end'], h['run'], h['pid']),
                         ('plan', True, f'{ROUND} · planner', EARLIER, EARLIER + 3000, 3000, 700))
        self.assertEqual((h['outcome'], h['failed']), ('ended', False))
        self.assertIn(f'outside/700@{EARLIER}', [e['key'] for e in self.s['nest']['history']])

    def test_an_ended_run_keeps_the_transcript_of_its_own_folder(self):
        # not the nearer one of another folder, as while it ran
        self.assertEqual(self.hist[('outside', f'700@{EARLIER}')]['tokens'], 77)
        self.assertEqual(self.hist[('outside', f'103@{REUSED}')]['tokens'], 66)

    def test_two_rounds_close_in_time_in_two_folders_keep_their_own(self):
        self.assertEqual((self.hist[('outside', f'720@{TWO}')]['tokens'], self.hist[('outside', f'721@{TWO + 1}')]['tokens']),
                         (11, 22))

    def test_one_whose_folder_was_not_logged_has_no_tokens(self):
        self.assertNotIn('tokens', self.hist[('outside', f'702@{NO_FOLDER}')])

    def test_a_pid_used_again_is_another_run(self):
        self.assertEqual(self.hist[('outside', f'103@{REUSED}')]['label'], 'old-round · planner')
        keys = [e['key'] for g in ('running', 'history') for e in self.s['nest'][g]]
        self.assertEqual(len(keys), len(set(keys)))
        r = given(self.r)
        self.assertEqual((r['state'], r['label'], r['start']), ('finished', 'old-round · planner', REUSED))

    def test_options_before_the_role_give_one_label_in_running_and_history(self):
        self.assertEqual(self.run_[('outside', 600)]['label'], '822-opts · planner')
        self.assertEqual(self.hist[('outside', f'710@{NO_FOLDER + 1000}')]['label'], '822-opts · planner')

    def test_its_tokens_from_its_claudes_start(self):
        # its claude began five minutes after the wb start: its transcript is matched from the claude's start
        self.assertEqual(self.run_[('outside', 600)]['tokens'], 40)

    def test_its_pane(self):
        d = given(self.d)
        self.assertEqual((d['queue'], d['id'], d['state'], d['label'], d['cmd'], d['terminal'], d['start']),
                         ('outside', f'103@{T}', 'running', '410-build-once-promote · planner',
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
        self.assertIn(r"/api/job/outside/(\d+)@(\d+)", src)


class Review2(unittest.TestCase):
    """The second look at #180: History's order with two kinds of id (f8), a folder with a newline (f9), the options of
    wb start and of wb prompt that take a value (f10)."""

    def test_f8_an_outside_run_and_a_logged_session_ending_in_the_same_second(self):
        end = EARLIER + 3000   # the outside run of EARLIER_LOG ends at this second
        lines = [(end - 500, 'issue-9: started as s9'), (end, 'issue-9: finished (report)')]
        back = on_samples()
        try:
            logged = server.LOG.get
            with mock.patch.object(server.LOG, 'get', lambda: logged() + log(*EARLIER_LOG, *lines)), \
                    mock.patch('time.time', return_value=NOW):
                s = server.collect()
        finally:
            back()
        same = [h for h in s['history'] if h.get('end') == end]
        self.assertEqual(sorted(str(h['id']) for h in same), sorted(['9', f'700@{EARLIER}']))

    def test_f9_a_folder_with_a_newline_is_not_logged(self):
        e = {'pid': 103, 'kind': 'wb', 'role': 'planner', 'plan': '410-x', 'cmd': 'wb start planner 410-x', 'start': T,
             'state': 'running', 'claude': T + 5, 'folder': f'/x\n{stamp(T)} issue-12: finished (forged)'}
        lines = outside.watch_lines([e], [], NOW)
        self.assertEqual(lines, [f'outside: wb start planner 410-x (pid 103 from {T}): seen'])
        self.assertFalse([x for x in lines if '\n' in x or '\r' in x])
        e['folder'] = '/x\ry'
        self.assertEqual(len(outside.watch_lines([e], [], NOW)), 1)

    def test_f10_the_options_that_take_a_value_are_those_of_wb_start_and_prompt(self):
        argv = ['wb', 'start', '--checkout', '/x', '--needs_person', 'a text', 'planner', '821']
        self.assertEqual((outside.role_of(argv), outside.plan_of(argv)), ('planner', '821'))
        argv = ['wb', 'start', '--runner', 'local', '--plan=p', 'coder', '822']
        self.assertEqual((outside.role_of(argv), outside.plan_of(argv)), ('coder', '822'))
        # --model and --effort are no option of wb start: a word after one is a word
        self.assertEqual(outside.role_of(['wb', 'start', '--model', 'opus', 'planner', 'x']), 'opus')


def wb_entry(argv, pid=900):
    """A wb start run by hand with the words given, as the process table shows it."""
    procs = {pid: {'pid': pid, 'ppid': 1, 'argv': argv, 'start': T, 'rss': 1, 'cpu': 0.0, 'state': 'S', 'tty': None}}
    return outside.find(procs)[0]


def through_the_log(e, ran=2000):
    """What the watcher logs of a run seen at T + 10 and gone ran seconds later, as a log, and the lines alone."""
    seen = outside.watch_lines([e], [], T + 10)
    gone = outside.watch_lines([], log(*[(T + 10, x) for x in seen]), T + 10 + ran)
    lines = [(T + 10, x) for x in seen] + [(T + 10 + ran, x) for x in gone]
    return log(*lines), [x for _, x in lines]


class Review3(unittest.TestCase):
    """The third look at #180: the command the watcher logs reads back as the process table reads it, whatever its
    options' values hold (f11), and none of them breaks a line of the log (f12)."""

    def history(self, lg):
        return [server.outside_ended(g, {}, {}) for g in outside.ended(lg)]

    def test_f11_a_value_of_several_words_gives_one_activity_in_running_and_history(self):
        e = wb_entry(['wb', 'start', '--checkout', '/x', '--needs_person', 'a text', 'planner', '821'])
        self.assertEqual(outside.activity(e), ('plan', '821 · planner'))   # Running
        lg, lines = through_the_log(e)
        self.assertTrue(lines[-1].endswith(': ended; planner ran 2000s'), lines)
        self.assertEqual(eta.outside_runs(lg), {'planner': [2000]})   # in the planner's median
        h, = self.history(lg)
        self.assertEqual((h['kind'], h['label']), ('plan', '821 · planner'))   # History

    def test_f11_a_long_description_keeps_the_role_and_the_plan(self):
        e = wb_entry(['wb', 'start', '--description', 'word ' * 60, '--runner', 'local', 'coder', '822-a-long-one'])
        self.assertEqual(outside.activity(e), ('session', '822-a-long-one · coder'))
        lg, lines = through_the_log(e)
        self.assertTrue(lines[-1].endswith(': ended; coder ran 2000s'), lines)
        h, = self.history(lg)
        self.assertEqual(h['label'], '822-a-long-one · coder')

    def test_f12_a_value_with_a_line_break_forges_no_line(self):
        for brk in ('\n', '\r', '\r\n', '\u2028', '\x0b'):
            forged = f'x{brk}{stamp(T)} issue-12: finished (forged)'
            e = wb_entry(['wb', 'start', '--description', forged, 'planner', '823'])
            e.update(claude=T + 5, folder=CHECKOUT)
            lg, lines = through_the_log(e)
            self.assertEqual(len(lines), 3, lines)   # seen, its claude, ended
            for x in lines:
                self.assertEqual(x.splitlines(), [x], repr(x))
            text = ''.join(f'{stamp(T)} {x}\n' for x in lines)
            self.assertFalse([ln for ln in eta.parse_log(text) if ln['name'] == 'issue-12'])
            h, = self.history(lg)
            self.assertEqual(h['label'], '823 · planner')

    def test_a_line_of_before_reads_as_it_did(self):
        old = [(T + 10, 'outside: wb start --runner local planner 824-old (pid 901 from 1000): seen'),
               (T + 900, 'outside: wb start --description it\'s planner 825-old (pid 902 from 1000): seen')]
        lg = log(*old)
        gone = outside.watch_lines([], lg, T + 2010)
        self.assertEqual([x.rsplit(': ended; ', 1)[1] for x in gone], ['planner ran 2000s', 'planner ran 1110s'])
        h = self.history(log(*old, *[(T + 2010, x) for x in gone]))
        self.assertEqual([x['label'] for x in h], ['824-old · planner', '825-old · planner'])


class Cost(unittest.TestCase):
    """Of the runs that ended, only those that can still be among History's rows are matched with the transcripts and
    built into rows: the log holds every one since it began (#179's review, f5)."""

    def test_only_the_newest_that_history_can_hold(self):
        lines = [line for i in range(5) for line in (
            (EARLIER + i * 4000 + 10, f'outside: wb start coder p{i} (pid {800 + i} from {EARLIER + i * 4000}): its claude from {EARLIER + i * 4000 + 2} in {ELSEWHERE}'),
            (EARLIER + i * 4000 + 900, f'outside: wb start coder p{i} (pid {800 + i} from {EARLIER + i * 4000}): ended; coder ran 890s'))]
        asked = []
        match = server.match_sessions
        back = on_samples()
        try:
            logged = server.LOG.get
            with mock.patch.object(server.LOG, 'get', lambda: logged() + log(*lines)), mock.patch('time.time', return_value=NOW), \
                    mock.patch.object(server, 'HISTORY_ROWS', 2), \
                    mock.patch.object(server, 'match_sessions', lambda jobs, sessions: asked.extend(jobs) or match(jobs, sessions)):
                s = server.collect()
        finally:
            back()
        self.assertEqual(sorted(k[1] for k, *_ in asked if k[0] == 'outside'), [803, 804])
        self.assertLessEqual({r['pid'] for r in s['history'] if r['queue'] == 'outside'}, {803, 804})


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
            'dur', 'at', 'whyCell', 'prLink', 'outcomePill', 'badge', 'lengthOf'))
        def part(take, name):   # one the script lacks fails the tests that run it, each on its own
            try:
                return take(js, name)
            except AssertionError:
                return ''
        cls.lib = '\n'.join(
            [ESC, 'let skew = 0, state = { stop: true };', stubs] +
            [part(const, n) for n in ('now', 'QUEUE', 'OUTSIDE', 'KIND', 'kindOf', 'pill', 'rowStop', 'ID', 'idOf', 'filter', 'runKey', 'loadKey')] +
            [part(function, n) for n in ('kindTag', 'outsideState', 'outsideMark', 'stopButton', 'withStop', 'runningCells', 'historyCells',
                                         'picks', 'matches', 'narrowing')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}) ?? "null");'],
                             capture_output=True, text=True, check=True, env={'TZ': 'UTC'})
        return json.loads(out.stdout)

    ROW = {'queue': 'outside', 'id': f'530036@{NOW - 600}', 'pid': 530036, 'kind': 'plan', 'outside': True, 'label': f'{ROUND} · planner',
           'cmd': f'wb start planner {ROUND}', 'state': 'running', 'start': NOW - 600, 'terminal': 'an ssh terminal'}

    def x(self, where='running', **kw):
        return json.dumps({'where': where, 'key': f'outside/530036@{NOW - 600}', 'j': {**self.ROW, **kw}})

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

    def test_its_run_and_its_load(self):
        # its run is its key, and its load is sampled by its pid, as the server keeps it
        self.assertEqual(self.run_js(f'[runKey({json.dumps(self.ROW)}), loadKey({json.dumps(self.ROW)})]'),
                         [f'outside/530036@{NOW - 600}', 'outside/530036'])
        self.assertEqual(self.run_js('[runKey({queue: "builds", id: 7, start: 5}), loadKey({queue: "builds", id: 7})]'),
                         ['builds/7@5', 'builds/7'])

    def test_a_click_opens_its_pane(self):
        from test_motion import function
        self.assertIn(r'outside\/\d+@\d+', function(self.js, 'fromHash'))
        pane = function(self.js, 'renderDetail')
        self.assertIn('d.terminal', pane)   # its terminal and pid; its load and tokens as a session's


if __name__ == '__main__':
    unittest.main()
