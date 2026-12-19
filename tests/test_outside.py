"""The sessions running on the host outside the queues (#66), on a process table of the tests' own: found and not found
(a queue's job and its children are not outside), the tmux window named, suspended, the counts in the slots, the
warnings, and the listing of bosun. task-spooler and tmux are stand-ins; nothing real is asked or signalled."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from helpers import NOW, REPO, WEB, on_samples, server
import outside
import resources as res

BTIME = NOW - 86400


def pts(n):
    """stat's tty_nr of /dev/pts/<n>."""
    major, minor = 136 + n // 256, n % 256
    return (major << 8) | (minor & 0xff) | ((minor & ~0xff) << 12)


def fake_proc(procs, btime=BTIME):
    """A /proc of the given processes: (pid, ppid, argv, state, start epoch, rss MiB, pts or None, cpu seconds)."""
    d = tempfile.mkdtemp(prefix='bosun-test-proc-')
    with open(os.path.join(d, 'stat'), 'w') as f:
        f.write('cpu  1 2 3 4\nbtime %d\nprocesses 9\n' % btime)
    os.makedirs(os.path.join(d, 'self'))   # not a process: no digits
    for pid, ppid, argv, state, start, rss, tty, cpu in procs:
        p = os.path.join(d, str(pid))
        os.makedirs(p)
        with open(os.path.join(p, 'cmdline'), 'wb') as f:
            f.write(b''.join(a.encode() + b'\0' for a in argv))
        comm = os.path.basename(argv[0])[:15] if argv else 'kworker/0:1'
        ticks = int(cpu * outside.HZ)
        fields = [state, ppid, pid, pid, pts(tty) if tty is not None else 0, -1, 0, 0, 0, 0, 0,
                  ticks, 0, 0, 0, 20, 0, 1, 0, int((start - btime) * outside.HZ), 0, rss * 2 ** 20 // outside.PAGE]
        with open(os.path.join(p, 'stat'), 'w') as f:
            f.write(f'{pid} ({comm} x) ' + ' '.join(str(x) for x in fields) + ' 0 0 0\n')
    return d


T = NOW - 3600   # an hour before now
HOST = [
    (1, 0, ['/usr/lib/systemd/systemd', '--switched-root'], 'S', BTIME, 10, None, 1),
    (2, 0, [], 'S', BTIME, 0, None, 0),                                           # a kernel thread: no command line
    # a wb start run by hand in an ssh terminal, its claude under it, both suspended (Ctrl-Z)
    (100, 1, ['sshd-session: user [priv]'], 'S', T - 600, 5, None, 0),
    (101, 100, ['sshd-session: user@pts/1'], 'S', T - 600, 5, None, 0),
    (102, 101, ['-bash'], 'S', T - 600, 4, 1, 0),
    (103, 102, ['/usr/bin/wb', 'start', 'planner', '410-build-once-promote'], 'T', T, 30, 1, 2),
    (104, 103, ['claude', '--model', 'opus', '-p', 'a long prompt'], 'T', T + 5, 500, 1, 40),
    # tmux: a window made by hand, with a wb start; and a window of the queue (watchbill:issue-11), with its claude
    (200, 1, ['tmux', 'new-session', '-d', '-s', 'work'], 'S', T - 7200, 8, None, 0),
    (201, 200, ['-bash'], 'S', T - 300, 4, 3, 0),
    (202, 201, ['wb', 'start', 'coder', '371-tests-held'], 'S', T - 200, 40, 3, 5),
    (203, 202, ['node', '/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js', '--model', 'sonnet'], 'R', T - 190, 700, 3, 90),
    (211, 200, ['-bash'], 'S', T, 4, 4, 0),
    (212, 211, ['claude', '--model', 'opus', '--settings', '/var/tmp/bosun/claude-settings.json'], 'S', T + 10, 900, 4, 30),
    # task-spooler's job of build 7 (tsp -p), and a wb start under it: the queue's
    (300, 1, ['tsp'], 'S', BTIME, 2, None, 0),
    (301, 300, ['/bin/sh', '/home/user/.local/bin/bosun', 'run-build', 'sh', '-c', 'x'], 'S', T, 3, None, 0),
    (302, 301, ['wb', 'start', 'tester', 'x'], 'S', T + 1, 20, None, 1),
    # an Ollama runner under ollama serve, and a claude run with no terminal
    (400, 1, ['/usr/local/bin/ollama', 'serve'], 'S', BTIME, 100, None, 50),
    (401, 400, ['/usr/local/bin/ollama', 'runner', '--model', '/m/blob', '--port', '4000'], 'S', T + 100, 5000, None, 9),
    (500, 1, ['claude', '--model', 'x'], 'S', T + 200, 300, None, 3),
]
PANES = 'work:main /dev/pts/3\nwatchbill:issue-11 /dev/pts/4\nwatchbill:scratch /dev/pts/9\n'
SESSIONS_L = ('ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/2]\n'
              '49   running    /var/tmp/bosun/ts-out.AAAAAA                         [issue-11]/x/bosun run-session issue-11 /b\n')
BUILDS_L = ('ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/2]\n'
            '7    running    /var/tmp/bosun/ts-out.EEEEEE                         [issue-11/suite]/x/bosun run-build sh -c x\n')


def stand_in_tsp(queue, *args):
    lists = {'sessions': SESSIONS_L, 'builds': BUILDS_L, 'plans': 'ID   State\n'}
    if args == ('-l',):
        return lists[queue]
    if args[0] == '-p':
        return {('builds', '7'): '301\n', ('sessions', '49'): '9999\n'}.get((queue, args[1]), '')
    raise AssertionError(f'tsp asked {args}')


class Found(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc(HOST)
        cls.found = outside.scan(cls.proc, tsp=stand_in_tsp, panes=lambda: PANES)
        cls.by = {e['pid']: e for e in cls.found}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_the_sessions_outside_are_the_tops_of_their_trees(self):
        # 104 is 103's, 203 is 202's; 212 runs in the queue's window, 302 under the queue's build; 1, 2, 400 are none
        self.assertEqual([e['pid'] for e in self.found], [202, 103, 401, 500])

    def test_a_queues_job_and_its_children_are_not_outside(self):
        found = outside.find(outside.read(self.proc), {301}, set(), {})
        self.assertNotIn(302, [e['pid'] for e in found])
        found = outside.find(outside.read(self.proc), set(), set(), {})
        self.assertIn(302, [e['pid'] for e in found])   # without its job's pid, it is outside
        self.assertIn(212, [e['pid'] for e in found])   # without its window, too

    def test_init_is_never_a_queues_job(self):
        found = outside.find(outside.read(self.proc), {1, 301}, set(), {})
        self.assertIn(103, [e['pid'] for e in found])

    def test_the_command_since_when_its_memory_and_its_tree(self):
        e = self.by[103]
        self.assertEqual((e['kind'], e['cmd'], e['start']), ('wb', 'wb start planner 410-build-once-promote', T))
        self.assertEqual(e['rss'], (30 + 500) * 2 ** 20)   # its claude's memory with its own
        self.assertEqual(e['cpu'], 42)
        self.assertEqual(self.by[202]['cmd'], 'wb start coder 371-tests-held')
        self.assertEqual(self.by[500]['cmd'], 'claude --model x')
        self.assertEqual(self.by[401]['cmd'], 'ollama runner --model /m/blob --port 4000')

    def test_the_terminal(self):
        self.assertEqual(self.by[202]['terminal'], 'work:main')        # its tmux session:window
        self.assertEqual(self.by[103]['terminal'], 'an ssh terminal')
        self.assertEqual(self.by[500]['terminal'], 'no terminal')

    def test_suspended(self):
        self.assertEqual(self.by[103]['state'], 'suspended')
        self.assertEqual(self.by[202]['state'], 'running')

    def test_an_ollama_runner_takes_no_slot(self):
        self.assertEqual([e['pid'] for e in self.found if e['slot']], [202, 103, 500])

    def test_the_terminal_names(self):
        self.assertEqual([outside.tty_name(pts(n)) for n in (0, 3, 300)], ['/dev/pts/0', '/dev/pts/3', '/dev/pts/300'])
        self.assertEqual(outside.tty_name(0), None)

    def test_a_missing_table_finds_none(self):
        self.assertEqual(outside.read('/nonexistent/proc'), {})


def entry(**kw):
    e = {'pid': 7, 'kind': 'wb', 'cmd': 'wb start coder p', 'start': NOW - 3600, 'rss': 2 ** 30, 'cpu': 10.0,
         'state': 'running', 'terminal': 'an ssh terminal', 'slot': True}
    e.update(kw)
    return e


class OverTime(unittest.TestCase):
    def test_since_when_suspended_is_known_where_it_was_seen_running_just_before(self):
        t = outside.Tracker()
        t.observe([entry()], NOW - 900)
        t.observe([entry(state='suspended')], NOW - 870)
        e = t.add([entry(state='suspended')])[0]
        self.assertEqual((e['suspended_seen'], e['suspended_since']), (NOW - 870, NOW - 870))

    def test_first_seen_suspended_it_is_only_suspended(self):
        t = outside.Tracker()
        t.observe([entry(state='suspended')], NOW - 900)
        e = t.add([entry(state='suspended')])[0]
        self.assertEqual(e['suspended_seen'], NOW - 900)
        self.assertNotIn('suspended_since', e)

    def test_idle_since_its_cpu_time_last_grew(self):
        t = outside.Tracker()
        t.observe([entry(cpu=1)], NOW - 7200)
        t.observe([entry(cpu=2)], NOW - 4000)
        t.observe([entry(cpu=2)], NOW - 10)
        self.assertEqual(t.add([entry(cpu=2)])[0]['idle_since'], NOW - 4000)

    def test_a_session_gone_is_forgotten(self):
        t = outside.Tracker()
        t.observe([entry()], NOW - 60)
        t.observe([], NOW)
        self.assertEqual(t.seen, {})


class Warnings(unittest.TestCase):
    def test_none(self):
        self.assertEqual(outside.warnings(entry(idle_since=NOW - 60), 7200, NOW), [])

    def test_longer_than_the_longest_of_the_queues(self):
        self.assertEqual(outside.warnings(entry(), 1800, NOW),
                         ["wb start coder p has run 1h00m, longer than the longest session of the queues' history (30m)."])

    def test_suspended_over_ten_minutes(self):
        e = entry(state='suspended', suspended_seen=NOW - 660, suspended_since=NOW - 660)
        self.assertEqual(outside.warnings(e, None, NOW), [
            'wb start coder p has been suspended for 11m: it holds its memory; fg in its terminal goes on with it.'])
        e = entry(state='suspended', suspended_seen=NOW - 660)
        self.assertIn('for at least 11m', outside.warnings(e, None, NOW)[0])
        self.assertEqual(outside.warnings(entry(state='suspended', suspended_seen=NOW - 540), None, NOW), [])

    def test_idle_for_an_hour(self):
        self.assertEqual(outside.warnings(entry(idle_since=NOW - 3700), None, NOW),
                         ['wb start coder p has added no CPU time for 1h01m.'])
        self.assertEqual(outside.warnings(entry(idle_since=NOW - 3500), None, NOW), [])

    def test_an_ollama_runner_warns_of_nothing(self):
        self.assertEqual(outside.warnings(entry(kind='ollama', slot=False, idle_since=NOW - 9999), 60, NOW), [])


GIB = 2 ** 30


class Slots(unittest.TestCase):
    """The fit rule with the sessions outside held first (the build server: 31 GiB, 8 cores; builds 1, sessions 2,
    plans 1 by default)."""
    c = res.parse('')

    def test_none_held_is_as_before(self):
        self.assertEqual(res.fits(self.c, 31 * GIB, 8, []), {'builds': 1, 'sessions': 2, 'plans': 1})

    def test_one_running_outside_using_a_core_takes_a_session_slot(self):
        self.assertEqual(res.fits(self.c, 31 * GIB, 8, [(2, 1)]), {'builds': 1, 'sessions': 1, 'plans': 1})

    def test_two_leave_the_sessions_none(self):
        self.assertEqual(res.fits(self.c, 31 * GIB, 8, [(2, 1), (2, 1)])['sessions'], 0)
        # task-spooler needs one slot: the watcher sets one, and the job waits for room
        self.assertEqual(res.tsp_slots(self.c, 31 * GIB, 8, [(2, 1), (2, 1)])['sessions'], 1)
        self.assertFalse(res.room(1, self.c, 31 * GIB, 8, [(2, 1), (2, 1)]))
        self.assertTrue(res.room(1, self.c, 31 * GIB, 8, [(2, 1)]))
        self.assertFalse(res.room(2, self.c, 31 * GIB, 8, [(2, 1)]))

    def test_a_suspended_one_holds_its_memory_not_its_cores(self):
        self.assertEqual(res.fits(self.c, 31 * GIB, 8, [(2, 0)]), {'builds': 1, 'sessions': 2, 'plans': 1})
        # but where memory is short, its memory counts
        self.assertEqual(res.fits(self.c, 14 * GIB, 8, [])['sessions'], 1)
        self.assertEqual(res.fits(self.c, 14 * GIB, 8, [(2, 0), (2, 0)])['sessions'], 0)

    def test_slots_set_by_hand_give_one_up_for_each_core_used_outside(self):
        c = res.parse('sessions_slots=3\n')
        self.assertEqual(res.fits(c, 31 * GIB, 8, [(2, 1), (2, 0)])['sessions'], 2)

    def test_held_from_the_sessions_found(self):
        # what each uses (#150): its tree's memory, and the cores it used; a suspended one its memory alone
        found = [entry(), entry(pid=8, state='suspended'), entry(pid=9, kind='ollama', slot=False)]
        using = {(7, NOW - 3600): 1.5, (8, NOW - 3600): 1.0, (9, NOW - 3600): 1.0}
        self.assertEqual(outside.held(found, using), [(1.0, 1.5), (1.0, 0)])


class Page(unittest.TestCase):
    """What the dashboard is sent of them, on the samples with the host's table of the tests."""
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc(HOST)
        back = on_samples()
        try:
            server.PROC = cls.proc
            server.tmux_panes = lambda: PANES
            with mock.patch('time.time', return_value=NOW - 900):
                server.collect()   # seen once a quarter before: 103 already suspended, 500's CPU time since
            with mock.patch('time.time', return_value=NOW):
                cls.s = server.collect()
        finally:
            back()
        cls.r = {r['name']: r for r in cls.s['resources']}
        cls.by = {o['pid']: o for o in cls.s['outside']}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_each_is_sent_under_running_with_its_fields(self):
        # the samples' build runs as no process of the table, so 302 is outside here; 212 is in the window of the
        # samples' running session issue-11, so it is the queue's
        self.assertEqual([o['pid'] for o in self.s['outside']], [202, 103, 302, 401, 500])
        o = self.by[202]
        self.assertEqual((o['cmd'], o['start'], o['terminal'], o['state'], o['rss']),
                         ('wb start coder 371-tests-held', T - 200, 'work:main', 'running', 740 * 2 ** 20))
        self.assertEqual(self.by[103]['suspended_seen'], NOW - 900)

    def test_the_session_slots_show_them_taken(self):
        s = self.r['sessions']
        self.assertEqual([h['key'] for h in s['outside']],
                         ['outside/202', 'outside/103', 'outside/302', 'outside/500'])
        # three running outside and one suspended, all idle (#150): they leave the build server its room
        self.assertEqual(s['room'], 2)
        self.assertEqual(self.s['slots']['sessions'], {'used': 2, 'total': 2, 'outside': 4})

    def test_their_memory_and_cores_are_held(self):
        m, c = self.r['memory'], self.r['cores']
        out = [h for h in m['holders'] if h['queue'] == 'outside']
        # what each uses (#150): the resident memory of its tree, GiB; the cores it used between the passes, none here
        self.assertEqual([(h['id'], h['need']) for h in out],
                         [(202, 0.72), (103, 0.52), (302, 0.02), (401, None), (500, 0.29)])
        self.assertAlmostEqual(m['declared'], 16 + 0.72 + 0.52 + 0.02 + 0.29)
        # a suspended one holds no core, an Ollama runner none
        self.assertEqual([(h['id'], h['need']) for h in c['holders'] if h['queue'] == 'outside'],
                         [(202, 0.0), (302, 0.0), (500, 0.0)])
        self.assertEqual(c['declared'], 8)

    def test_claude_and_ollama(self):
        self.assertEqual([h['key'] for h in self.r['claude']['holders'] if h['queue'] == 'outside'],
                         ['outside/202', 'outside/103', 'outside/302', 'outside/500'])
        self.assertIn('outside/401', [h['key'] for h in self.r['ollama']['holders']])

    def test_the_warnings(self):
        w = self.r['sessions']['warning']
        self.assertEqual(w['level'], 'warn')
        # the longest session of the samples' history is 3h00m (s50 runs, s48 30m): none of these has run longer;
        # 103 has been seen suspended a quarter of an hour
        self.assertIn('wb start planner 410-build-once-promote has been suspended for at least 15m', w['text'])
        self.assertEqual(self.by[103]['warnings'], [w['text'].split('\n')[-1]])
        self.assertEqual(self.by[202]['warnings'], [])


@unittest.skipUnless(shutil.which('sh'), 'no sh')
class Bosun(unittest.TestCase):
    """bosun lists them, and its watcher counts them in the slots."""
    @classmethod
    def setUpClass(cls):
        from test_bosun import Base
        Base.setUpClass.__func__(cls)
        cls.start = int(time.time()) - 9000 - 20   # 2h30m and some seconds ago
        cls.proc = fake_proc([
            (1, 0, ['systemd'], 'S', cls.start - 9000, 1, None, 0),
            (10, 1, ['tmux'], 'S', cls.start - 9000, 1, None, 0),
            (11, 10, ['bash'], 'S', cls.start, 1, 3, 0),
            (12, 11, ['wb', 'start', 'coder', 'demo-plan'], 'S', cls.start, 1536, 3, 0),
            (13, 1, ['claude', '--model', 'x'], 'T', cls.start + 60, 100, None, 0)], btime=cls.start - 9000)
        cls.pids = os.path.join(cls.dir, 'pids')
        with open(cls.pids, 'w') as f:
            f.write('builds 7 777\n')
        cls.panes = os.path.join(cls.dir, 'panes')
        with open(cls.panes, 'w') as f:
            f.write('demo:work /dev/pts/3\n')
        cls.env.update(BOSUN_PROC=cls.proc, BOSUN_TEST_PIDS=cls.pids, BOSUN_TEST_PANES=cls.panes)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)
        shutil.rmtree(cls.proc)

    def run_bosun(self, *args):
        return subprocess.run([os.path.join(REPO, 'bosun'), *args], env=self.env, capture_output=True, text=True, timeout=60)

    def test_the_listing(self):
        # every count set by hand: what bosun says of the slots does not hang on the memory of the machine of the tests
        with open(os.path.join(self.env['BOSUN_CONFIG'], 'resources'), 'w') as f:
            f.write('builds_slots=2\nsessions_slots=2\nplans_slots=1\n')
        r = self.run_bosun('running')
        self.assertEqual(r.stderr, '')
        lines = r.stdout.splitlines()
        i = lines.index('outside the queues:')
        hm = lambda t: time.strftime('%H:%M', time.localtime(t))
        self.assertEqual([x.rstrip() for x in lines[i:]], [
            'outside the queues:',
            f'  wb start coder demo-plan                 running    since {hm(self.start)}  2h30m   1.5 GiB  '
            'demo:work            pid 12',
            f'  claude --model x                         suspended  since {hm(self.start + 60)}  2h29m   100 MiB  '
            'no terminal          pid 13'])

    def test_a_word_picks_among_them_and_a_filter_of_waiting_jobs_leaves_them_out(self):
        self.assertEqual([x for x in self.run_bosun('demo-plan').stdout.splitlines() if 'pid' in x][0][-6:], 'pid 12')
        self.assertNotIn('outside the queues:', self.run_bosun('queued').stdout)
        self.assertNotIn('outside the queues:', self.run_bosun('builds').stdout)

    def test_the_watcher_counts_them_in_the_slots(self):
        with open(os.path.join(self.env['BOSUN_CONFIG'], 'resources'), 'w') as f:
            f.write('builds_slots=2\nsessions_slots=2\nplans_slots=1\n')
        r = self.run_bosun('watch', '-n')
        # the running one uses no core, the suspended one holds none (#150): the counts set by hand stay, and no line
        # of the slots is logged (review 1, f6: the pass itself is seen to run, its line of the outside wb start)
        self.assertEqual([x for x in r.stdout.splitlines() if 'slots' in x], [])
        self.assertNotIn('resources.py', r.stderr)   # the slots were read, not skipped for a fault
        self.assertIn('would: outside: wb start coder demo-plan (pid 12 from ', r.stdout)

    def test_room(self):
        with open(os.path.join(self.env['BOSUN_CONFIG'], 'resources'), 'w') as f:
            f.write('sessions_slots=2\n')
        room = lambda n: subprocess.run(['python3', os.path.join(WEB, 'resources.py'), 'room', n], env=self.env,
                                        capture_output=True, text=True, timeout=60)
        self.assertEqual(room('1').returncode, 0)
        # idle, the sessions outside take no slot set by hand (#150); test_outside_use has the refusal's words
        self.assertEqual((room('2').returncode, room('2').stdout), (0, ''))


NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    """The page's pure parts of the sessions outside, run in node."""
    @classmethod
    def setUpClass(cls):
        from test_motion import const, function, read
        js = read('app.js')
        cls.lib = '\n'.join(['let skew = 0;', const(js, 'now'), function(js, 'at'), function(js, 'freeSlots'),
                             function(js, 'memText'), function(js, 'outsideState')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True, env={**os.environ, 'TZ': 'UTC'})
        return json.loads(out.stdout)

    def test_the_free_boxes_are_the_room_beside_them(self):
        # two slots, room for one beside the sessions outside, one running: none free
        self.assertEqual(self.run_js('[freeSlots(2, 1, 1), freeSlots(2, 2, 1), freeSlots(2, null, 0), freeSlots(1, 0, 0)]'),
                         [0, 1, 2, 0])

    def test_memory(self):
        self.assertEqual(self.run_js('[memText(1610612736), memText(104857600), memText(null)]'),
                         ['1.5 GiB', '100 MiB', ''])

    def test_the_state(self):
        t = int(time.time()) - 600
        hm = time.strftime('%H:%M', time.gmtime(t))
        self.assertEqual(self.run_js(f'[outsideState({{state: "running"}}), outsideState({{state: "suspended"}}), '
                                     f'outsideState({{state: "suspended", suspended_since: {t}}})]'),
                         ['running', 'suspended', f'suspended since {hm}'])


if __name__ == '__main__':
    unittest.main()
