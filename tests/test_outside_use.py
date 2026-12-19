"""The sessions outside the queues counted by what they use (#150): the resident memory of their tree and the cores their
tree uses now, from the CPU time it added between two reads of the process table; a suspended one its memory alone.
Idle Claude sessions, which wait on their model, then leave the slots as they are with none outside; one that does use
CPU, a build of its own, still lowers them. sessions_cores and plans_cores may be a fraction. And what bosun, room and
place say of them."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import NOW, server
import backends
import outside
import resources as res

GIB = 2 ** 30
MIB = 2 ** 20
NUC = (32 * GIB, 8)   # the NUC of #150: 8 threads, 32 GB


def entry(pid=7, state='running', rss=200 * MIB, cpu=10.0, kind='claude', start=NOW - 3600):
    return {'pid': pid, 'kind': kind, 'cmd': 'claude', 'start': start, 'rss': rss, 'cpu': cpu, 'state': state,
            'terminal': 'no terminal', 'slot': kind != 'ollama'}


IDLE = [(0.2, 0.01), (0.2, 0.0)]   # the First Mate and a planner round, waiting on the model (#150)


class Fit(unittest.TestCase):
    """What fits, the sessions outside held as (memory GiB, cores) they use."""
    def test_two_idle_sessions_leave_the_slots_as_with_none_outside(self):
        c = res.parse('')
        self.assertEqual(res.fits(c, *NUC, IDLE), res.fits(c, *NUC))
        self.assertEqual(res.fits(c, *NUC, IDLE), {'builds': 1, 'sessions': 2, 'plans': 1})
        self.assertEqual(res.tsp_slots(c, *NUC, IDLE), res.tsp_slots(c, *NUC))

    def test_on_the_nuc_two_builds_and_two_sessions(self):
        c = res.parse('builds_cores=2\n')
        self.assertEqual(res.fits(c, *NUC, IDLE), {'builds': 2, 'sessions': 2, 'plans': 1})
        self.assertEqual(res.fits(c, *NUC, IDLE), res.fits(c, *NUC))
        self.assertTrue(res.room(2, c, *NUC, IDLE))

    def test_a_session_outside_that_uses_about_3_cores_lowers_the_slots(self):
        c = res.parse('builds_cores=2\n')
        # 8 - 1 - 3 = 4 cores: the one slot each, 2 + 1 + 1, and no more
        self.assertEqual(res.fits(c, *NUC, [(0.5, 2.9)]), {'builds': 1, 'sessions': 1, 'plans': 1})
        self.assertFalse(res.room(2, c, *NUC, [(0.5, 2.9)]))
        # with the default needs, 4 cores no longer hold the one slot each: the sessions give theirs up
        self.assertEqual(res.fits(res.parse(''), *NUC, [(0.5, 2.9)])['sessions'], 0)

    def test_a_little_cpu_is_no_core_but_more_than_half_of_one_is(self):
        c = res.parse('builds_cores=2\n')
        self.assertEqual(res.fits(c, *NUC, [(0.2, 0.4), (0.2, 0.05)])['sessions'], 2)
        self.assertEqual(res.fits(c, *NUC, [(0.2, 0.6)])['sessions'], 1)   # 0.6 rounds to a core

    def test_each_session_is_rounded_on_its_own(self):
        # review 1, f2: two sessions streaming an answer, a quarter of a core each, are no core together; else the
        # watcher's one-second sample flaps the slots from pass to pass
        c = res.parse('builds_cores=2\n')
        self.assertEqual(res.fits(c, *NUC, [(0.3, 0.25), (0.3, 0.25)]), res.fits(c, *NUC))
        self.assertEqual(res.fits(c, *NUC, [(0.3, 0.45)] * 3), res.fits(c, *NUC))
        self.assertEqual(res.held_whole([(0.3, 0.45)] * 3), (1, 0))
        self.assertEqual(res.holding([(0.3, 0.25), (0.3, 0.25)]), '2 sessions outside the queues hold 0 cores and 0.6 GiB')

    def test_a_suspended_one_holds_its_memory_alone(self):
        c = res.parse('')
        self.assertEqual(outside.held([entry(state='suspended', rss=3 * GIB)], {(7, NOW - 3600): 3.0}), [(3.0, 0)])
        # its cores are none, so on a host with room it changes nothing; where memory is short, its memory counts
        self.assertEqual(res.fits(c, *NUC, [(3.0, 0)]), res.fits(c, *NUC))
        self.assertEqual(res.fits(c, 14 * GIB, 8, [])['sessions'], 1)
        self.assertEqual(res.fits(c, 14 * GIB, 8, [(3.0, 0)])['sessions'], 0)

    def test_a_host_too_small_for_one_slot_each_gives_none_up_for_idle_ones(self):
        c = res.parse('')
        # 4 cores less one kept back: the one slot each already does not fit; idle sessions outside change nothing
        self.assertEqual(res.fits(c, 16 * GIB, 4, IDLE), res.fits(c, 16 * GIB, 4))
        self.assertEqual(res.fits(c, 16 * GIB, 4, [(0.2, 1.0)])['sessions'], 0)

    def test_a_count_set_by_hand_gives_up_slots_for_the_cores_used(self):
        c = res.parse('sessions_slots=3\n')
        self.assertEqual(res.fits(c, *NUC, IDLE)['sessions'], 3)
        # 4 + 3 + 1 = 8 declared of 7, one past the host already: two cores used outside leave room for one session
        self.assertEqual(res.fits(c, *NUC, [(0.5, 2.0)])['sessions'], 1)

    def test_a_count_set_by_hand_holds_over_the_memory_they_use(self):
        # CI, review 1: a host of 16 GiB, where 6 + 2 + 2 + 2 of 12 GiB is past it already; 1.6 GiB used outside, two
        # counted, cost a count set by hand no slot, as before #150: only cores do
        c = res.parse('sessions_slots=2\n')
        self.assertEqual(res.fits(c, 16 * GIB, 8, [(1.5, 0.0), (0.1, 0)])['sessions'], 2)
        self.assertEqual(res.fits(c, 16 * GIB, 8, [(1.5, 1.0)])['sessions'], 1)

    def test_a_count_set_by_hand_gives_up_only_what_no_longer_fits(self):
        # review 1, f1: quarter-core sessions, 4 + 1 + 1 = 6 declared of 7; half a core used outside is one core, which
        # still fits beside them: no slot is given up, never four
        c = res.parse('sessions_cores=0.25\nsessions_slots=4\n')
        self.assertEqual(res.fits(c, *NUC, [(0.3, 0.5)])['sessions'], 4)
        self.assertEqual(res.fits(c, *NUC, [(0.3, 1.2)])['sessions'], 4)   # still one core
        # two cores: 4 + 1 + 1 + 2 = 8, one past the 7; the four quarter-core sessions make that core
        self.assertEqual(res.fits(c, *NUC, [(0.3, 1.6)])['sessions'], 0)
        self.assertEqual(res.fits(c, *NUC, [(0.3, 1.6), (0.3, 0.1)])['sessions'], 0)


class Held(unittest.TestCase):
    """What each session outside holds, from the sessions found and the cores each used."""
    def test_its_memory_and_its_cores_used(self):
        found = [entry(), entry(pid=8, rss=GIB // 2, start=NOW - 60), entry(pid=9, state='suspended'),
                 entry(pid=10, kind='ollama', rss=5 * GIB)]
        using = {(7, NOW - 3600): 0.02, (8, NOW - 60): 2.9, (9, NOW - 3600): 1.0, (10, NOW - 3600): 1.0}
        self.assertEqual(outside.held(found, using), [(200 / 1024, 0.02), (0.5, 2.9), (200 / 1024, 0)])
        # a session whose use is not known uses no core
        self.assertEqual(outside.held([entry()]), [(200 / 1024, 0)])

    def test_the_cores_used_from_two_reads(self):
        before = [entry(cpu=10.0), entry(pid=8, cpu=100.0)]
        after = [entry(cpu=10.02), entry(pid=8, cpu=106.0), entry(pid=9, cpu=50.0)]
        u = outside.using(before, after, 2.0)
        self.assertAlmostEqual(u[(7, NOW - 3600)], 0.01)
        self.assertAlmostEqual(u[(8, NOW - 3600)], 3.0)
        self.assertNotIn((9, NOW - 3600), u)   # not there at the first read: not known
        # a tree that lost a process whose time its parent did not take shows less: no use below none
        self.assertEqual(outside.using([entry(cpu=9.0)], [entry(cpu=8.0)], 1.0), {(7, NOW - 3600): 0.0})


class Sample(unittest.TestCase):
    """outside_held reads the process table twice, a moment apart, and counts the CPU time each tree added."""
    def table(self, cpu):
        return {1: {'pid': 1, 'ppid': 0, 'state': 'S', 'tty': None, 'cpu': 0.0, 'start': NOW - 9000, 'rss': 0,
                    'argv': ['systemd']},
                7: {'pid': 7, 'ppid': 1, 'state': 'S', 'tty': None, 'cpu': cpu, 'start': NOW - 3600, 'rss': 300 * MIB,
                    'argv': ['claude', '--model', 'x']}}

    def held(self, first, second):
        with mock.patch.object(outside, 'read', side_effect=[self.table(first), self.table(second)]), \
                mock.patch.object(outside, 'queue_side', return_value=(set(), set())), \
                mock.patch.object(outside, 'panes_default', return_value=''), \
                mock.patch('time.sleep') as sleep, mock.patch('time.monotonic', side_effect=[100.0, 101.0]):
            h = res.outside_held(res.parse(''))
        sleep.assert_called_once()
        return h

    def test_an_idle_one(self):
        self.assertEqual(self.held(10.0, 10.01), [(300 / 1024, 0.01)])

    def test_one_that_builds(self):
        self.assertEqual(self.held(10.0, 13.0), [(300 / 1024, 3.0)])

    def test_with_none_outside_nothing_is_waited_for(self):
        empty = {1: self.table(0)[1]}
        with mock.patch.object(outside, 'read', return_value=empty), \
                mock.patch.object(outside, 'queue_side', return_value=(set(), set())), \
                mock.patch.object(outside, 'panes_default', return_value=''), mock.patch('time.sleep') as sleep:
            self.assertEqual(res.outside_held(res.parse('')), [])
        sleep.assert_not_called()


class Tracked(unittest.TestCase):
    """The server's tracker: the cores used between its passes, and before a second pass the average of its life."""
    def test_between_passes(self):
        t = outside.Tracker()
        t.observe([entry(cpu=1800.0)], NOW)
        self.assertEqual(t.using([entry(cpu=1800.0)], NOW), {(7, NOW - 3600): 0.5})   # half a core over its hour
        t.observe([entry(cpu=1830.0)], NOW + 10)
        self.assertEqual(t.using([entry(cpu=1830.0)], NOW + 10), {(7, NOW - 3600): 3.0})
        t.observe([entry(cpu=1830.0)], NOW + 20)
        self.assertEqual(t.using([entry(cpu=1830.0)], NOW + 20), {(7, NOW - 3600): 0.0})

    def test_no_key_is_added_to_what_the_page_is_sent(self):
        t = outside.Tracker()
        t.observe([entry()], NOW)
        t.observe([entry(cpu=20.0)], NOW + 10)
        self.assertEqual(set(t.add([entry(cpu=20.0)])[0]), set(entry()) | {'idle_since'})


class Fractions(unittest.TestCase):
    """sessions_cores and plans_cores may be a fraction, greater than 0; the other keys stay whole numbers."""
    def test_a_fraction_parses_and_fits(self):
        c = res.parse('sessions_cores=0.5\nplans_cores=0.25\n')
        self.assertEqual((c['sessions_cores'], c['plans_cores']), (0.5, 0.25))
        # 7 cores: 4 + 0.5 + 0.25, then sessions and plans in turn until 7
        self.assertEqual(res.fits(c, *NUC), {'builds': 1, 'sessions': 4, 'plans': 4})
        self.assertEqual(res.fits(res.parse('sessions_cores=0.5\n'), *NUC), {'builds': 1, 'sessions': 2, 'plans': 2})

    def test_a_whole_one_stays_whole(self):
        self.assertEqual(res.value('sessions_cores', '2'), 2)
        self.assertIsInstance(res.value('sessions_cores', '2'), int)

    def test_refused(self):
        for bad in ('0', '-1', 'x', '0.0', 'nan', 'inf', ''):
            self.assertIsNotNone(res.refusal('sessions_cores', bad), bad)
            self.assertIsNotNone(res.change(res.parse(''), {'plans_cores': bad})[1], bad)
        self.assertEqual(res.refusal('sessions_cores', '0'), 'sessions_cores: 0 is out of range (greater than 0)')
        self.assertEqual(res.refusal('sessions_cores', '-1'), 'sessions_cores: -1 is out of range (greater than 0)')
        self.assertEqual(res.refusal('sessions_cores', 'x'), 'sessions_cores: a number (greater than 0)')
        self.assertEqual(res.parse('sessions_cores=0\n')['sessions_cores'], 1)   # a bad line is left out

    def test_the_other_keys_stay_whole(self):
        for key in ('builds_cores', 'reserve_cores', 'sessions_memory_gb', 'sessions_slots'):
            self.assertIsNotNone(res.refusal(key, '1.5'), key)

    def test_checked_written_and_read_back(self):
        self.assertIsNone(res.refusal('sessions_cores', '0.5'))
        new, err = res.change(res.parse(''), {'sessions_cores': '0.5', 'plans_cores': 0.25})
        self.assertIsNone(err)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'resources')
            res.write(p, new)
            with open(p) as f:
                text = f.read()
            self.assertIn('sessions_cores=0.5\n', text)
            self.assertIn('plans_cores=0.25\n', text)
            self.assertIn('builds_cores=4\n', text)
            self.assertEqual(res.read(p), new)

    def test_the_check_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(res.main(['check', 'sessions_cores', '0.5']), 0)
            self.assertEqual(res.main(['check', 'sessions_cores', '0']), 1)
        self.assertEqual(out.getvalue(), 'sessions_cores: 0 is out of range (greater than 0)\n')


BUSY = [(0.3, 2.9), (0.1, 0.0)]   # one builds on its own, about 3 cores; one waits on its model


class Said(unittest.TestCase):
    """What the people's commands say of the sessions outside: what they hold, where a queue got fewer slots."""
    def run_main(self, argv, held, conf='builds_cores=2\n'):
        out = io.StringIO()
        with mock.patch.object(res, 'outside_held', return_value=held), mock.patch.object(res, 'host', return_value=NUC), \
                mock.patch.object(res, 'read', return_value=res.parse(conf)), contextlib.redirect_stdout(out):
            rc = res.main(argv)
        return rc, out.getvalue()

    def test_what_they_hold(self):
        self.assertEqual(res.holding(BUSY), '2 sessions outside the queues hold 3 cores and 0.4 GiB')
        self.assertEqual(res.holding([(1.5, 1.2)]), '1 session outside the queues holds 1 core and 1.5 GiB')
        self.assertEqual(res.holding(IDLE), '2 sessions outside the queues hold 0 cores and 0.4 GiB')

    def test_why_a_queue_got_fewer_slots(self):
        self.assertEqual(self.run_main(['why'], BUSY),
                         (0, 'builds: 1 slot, not 2: 2 sessions outside the queues hold 3 cores and 0.4 GiB\n'
                             'sessions: 1 slot, not 2: 2 sessions outside the queues hold 3 cores and 0.4 GiB\n'))
        self.assertEqual(self.run_main(['why'], IDLE), (0, ''))
        self.assertEqual(self.run_main(['why'], []), (0, ''))

    def test_the_slots_stay_a_queue_and_a_number_a_line(self):
        self.assertEqual(self.run_main(['slots'], BUSY), (0, 'builds 1\nsessions 1\nplans 1\n'))
        self.assertEqual(self.run_main(['slots'], IDLE), (0, 'builds 2\nsessions 2\nplans 1\n'))

    def test_room_does_not_blame_sessions_outside_that_take_nothing(self):
        # review 1, f3: the slots are full of the queue's own sessions; the idle ones outside are not the cause
        self.assertEqual(self.run_main(['room', '3'], IDLE),
                         (1, 'the host has no room for another session: its 2 session slots are taken\n'))

    def test_place_does_not_blame_sessions_outside_that_take_nothing(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {'BOSUN_ROOT': d, 'BOSUN_CONFIG': d, 'BOSUN_RUNNING': 's3 s4'}), \
                mock.patch.object(res, 'outside_held', return_value=IDLE), mock.patch.object(res, 'host', return_value=NUC), \
                mock.patch.object(res, 'read', return_value=res.parse('builds_cores=2\n')), \
                mock.patch.object(backends, 'outside_builds', return_value=[]), contextlib.redirect_stdout(out):
            rc = backends.main(['place', 's5', '-', '-'])
        self.assertEqual(rc, 1)
        self.assertNotIn('outside the queues', out.getvalue())

    def test_placing_a_build_on_this_machine_alone_reads_no_sample(self):
        # review 1, f4: with no file of backends and no heavy build outside, a build goes where task-spooler runs it
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {'BOSUN_ROOT': d, 'BOSUN_CONFIG': d, 'BOSUN_RUNNING': ''}), \
                mock.patch.object(res, 'outside_held', return_value=BUSY) as held, \
                mock.patch.object(res, 'host', return_value=NUC), \
                mock.patch.object(backends, 'outside_builds', return_value=[]), contextlib.redirect_stdout(out):
            rc = backends.main(['place', 'b5', '-', '-'])
        self.assertEqual(rc, 0)
        held.assert_not_called()

    def test_room_says_what_they_hold(self):
        self.assertEqual(self.run_main(['room', '2'], IDLE), (0, ''))
        self.assertEqual(self.run_main(['room', '2'], BUSY),
                         (1, 'the host has no room for another session: 2 sessions outside the queues hold 3 cores and '
                             '0.4 GiB\n'))

    def test_place_says_what_they_hold(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {'BOSUN_ROOT': d, 'BOSUN_CONFIG': d, 'BOSUN_RUNNING': 's4'}), \
                mock.patch.object(res, 'outside_held', return_value=BUSY), mock.patch.object(res, 'host', return_value=NUC), \
                mock.patch.object(res, 'read', return_value=res.parse('builds_cores=2\n')), \
                mock.patch.object(backends, 'outside_builds', return_value=[]), contextlib.redirect_stdout(out):
            rc = backends.main(['place', 's5', '-', '-'])
        self.assertEqual((rc, out.getvalue()),
                         (1, 'the host has no room for another session: 2 sessions outside the queues hold 3 cores and '
                             '0.4 GiB\n'))


class Watcher(unittest.TestCase):
    """Review 1, f6: the watcher's own path, backends.py slots, on a process table whose CPU time grows between its two
    reads: the real reads and finds, the table's stat files rewritten in place of the wait."""
    def slots(self, cpu_added):
        from test_outside import fake_proc
        start = NOW - 3600
        table = lambda cpu: [(1, 0, ['systemd'], 'S', NOW - 9000, 1, None, 0),
                             (7, 1, ['claude', '--model', 'x'], 'S', start, 300, None, cpu)]
        proc, later = fake_proc(table(100)), fake_proc(table(100 + cpu_added))
        real = __import__('time').sleep

        def wait(s):   # the table as it is a moment later
            with open(os.path.join(later, '7', 'stat')) as f, open(os.path.join(proc, '7', 'stat'), 'w') as g:
                g.write(f.read())
            real(s)
        out = io.StringIO()
        try:
            with tempfile.TemporaryDirectory() as d, \
                    mock.patch.dict(os.environ, {'BOSUN_PROC': proc, 'BOSUN_ROOT': d, 'BOSUN_CONFIG': d}), \
                    mock.patch.object(outside, 'SAMPLE', 0.5), mock.patch.object(outside, 'panes_default', return_value=''), \
                    mock.patch.object(res, 'host', return_value=NUC), \
                    mock.patch.object(res, 'read', return_value=res.parse('builds_cores=2\n')), \
                    mock.patch('time.sleep', side_effect=wait), contextlib.redirect_stdout(out):
                self.assertEqual(backends.main(['slots']), 0)
        finally:
            for x in (proc, later):
                shutil.rmtree(x)
        return out.getvalue()

    def test_an_idle_session_outside_leaves_the_slots(self):
        self.assertEqual(self.slots(0.005), 'builds 2\nsessions 2\nplans 1\n')

    def test_a_session_outside_that_builds_lowers_them(self):
        # 1.5 s of CPU time in about half a second: about 3 cores
        self.assertEqual(self.slots(1.5), 'builds 1\nsessions 1\nplans 1\n')


class Bosun(unittest.TestCase):
    """bosun says why, under the sessions outside the queues, by resources.py why."""
    def test_it_asks_why(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'bosun')) as f:
            text = f.read()
        show = text[text.index('\nshow() {'):text.index('\n}\n', text.index('\nshow() {'))]
        self.assertIn('resources.py" why', show)


class Page(unittest.TestCase):
    """The page: an outside session's need is what it uses, in the same key."""
    def test_the_need_is_what_it_uses(self):
        outs = [{**entry(rss=GIB // 2), 'warnings': []}, {**entry(pid=8, state='suspended', rss=GIB), 'warnings': []}]
        with mock.patch.object(server, 'host', return_value=NUC), mock.patch.object(server, 'org', return_value=({}, None)):
            r = {x['name']: x for x in server.resource_list([], [], {'sessions': 2}, {'sessions': 2}, res.parse(''),
                                                           {}, {}, NOW, outs=outs, room=2, using={(7, NOW - 3600): 2.5})}
        self.assertEqual([(h['id'], h['need']) for h in r['memory']['holders']], [(7, 0.5), (8, 1.0)])
        self.assertEqual([(h['id'], h['need']) for h in r['cores']['holders']], [(7, 2.5)])
        self.assertEqual(r['cores']['declared'], 1 + 2.5)


NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class PageWords(unittest.TestCase):
    """The page says what the sessions outside hold, from the needs of the holders it is sent; a fraction of a core is
    a quarter of a core a step on its slider."""
    @classmethod
    def setUpClass(cls):
        from test_motion import const, function, read
        js = read('app.js')
        cls.lib = '\n'.join([const(js, 'RANGE')] +
                             [function(js, f) for f in ('outsideCores', 'outsideHolds', 'settingRange')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_what_they_hold(self):
        rs = ('[{name: "memory", holders: [{queue: "outside", need: 0.3}, {queue: "sessions", need: 2}, '
              '{queue: "outside", need: 0.1}, {queue: "outside", need: null}]}, '
              '{name: "cores", holders: [{queue: "outside", need: 2.9}, {queue: "sessions", need: 1}]}]')
        self.assertEqual(self.run_js(f'outsideHolds({rs})'), '2 sessions outside the queues hold 3 cores and 0.4 GiB')
        one = '[{name: "memory", holders: [{queue: "outside", need: 1.5}]}, {name: "cores", holders: []}]'
        self.assertEqual(self.run_js(f'outsideHolds({one})'), '1 session outside the queues holds 0 cores and 1.5 GiB')

    def test_each_session_is_rounded_on_its_own(self):
        rs = ('[{name: "memory", holders: [{queue: "outside", need: 0.3}, {queue: "outside", need: 0.3}]}, '
              '{name: "cores", holders: [{queue: "outside", need: 0.25}, {queue: "outside", need: 0.25}]}]')
        self.assertEqual(self.run_js(f'outsideHolds({rs})'), '2 sessions outside the queues hold 0 cores and 0.6 GiB')
        self.assertEqual(self.run_js(f'outsideCores({rs})'), 0)

    def test_the_fractions_are_a_quarter_of_a_core_a_step(self):
        # the settings are sliders since #189: a session's and a planner round's cores go by quarters, from a quarter;
        # a builds' stay whole; a smaller fraction set in the file widens the bottom
        h = '{memory_gb: 32, cores: 8}'
        self.assertEqual(self.run_js(f'[settingRange("sessions_cores", 0.5, {h}), settingRange("plans_cores", null, {h}),'
                                     f' settingRange("builds_cores", 2, {h}), settingRange("sessions_cores", 0.1, {h})]'),
                         [{'min': 0.25, 'max': 8, 'step': 0.25}, {'min': 0.25, 'max': 8, 'step': 0.25},
                          {'min': 1, 'max': 8, 'step': 1}, {'min': 0.1, 'max': 8, 'step': 0.25}])


@unittest.skipUnless(NODE, 'node is not installed')
class PageSlotFacts(unittest.TestCase):
    """A slots box's facts of what runs outside (f7 of review 2 of #183): a heavy build is the builds box's, the sessions'
    room and count the sessions box's alone; the builds and plans boxes add what the sessions outside hold when they use
    a counted core."""
    @classmethod
    def setUpClass(cls):
        from test_motion import const, function, read
        js = read('app.js')
        cls.lib = '\n'.join([const(js, 'esc')] + [function(js, f) for f in ('outsideCores', 'outsideHolds', 'slotsOutsideFacts')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    # f7 of review 2 of #183: the sessions' fact belongs to the sessions box alone
    IDLE = ('[{name: "memory", holders: [{queue: "outside", need: 0.3}]}, '
            '{name: "cores", holders: [{queue: "outside", need: 0.02}]}]')
    BUSY = ('[{name: "memory", holders: [{queue: "outside", need: 0.3}]}, '
            '{name: "cores", holders: [{queue: "outside", need: 2.6}]}]')

    def facts(self, box, rs):
        return self.run_js(f'slotsOutsideFacts({box}, {rs})')

    def test_a_heavy_build_outside_is_no_session(self):
        box = '{name: "builds", outside: [{queue: "outside", kind: "build"}], room: 1}'
        for rs in (self.IDLE, '[]'):
            facts = self.facts(box, rs)
            self.assertEqual([k for k, _ in facts], ['Outside the queue'])
            self.assertIn('1 heavy build runs on the host that the builds queue did not start', facts[0][1])
            self.assertNotIn('session', facts[0][1])

    def test_a_heavy_build_and_sessions_that_use_cores(self):
        box = '{name: "builds", outside: [{queue: "outside", kind: "build"}], room: 1}'
        facts = self.facts(box, self.BUSY)
        self.assertEqual([k for k, _ in facts], ['Outside the queue', 'Sessions outside'])
        self.assertIn('1 session outside the queues holds 3 cores and 0.3 GiB', facts[1][1])

    def test_builds_and_plans_with_nothing_outside_say_nothing_of_it(self):
        for name in ('builds', 'plans'):
            self.assertEqual(self.facts(f'{{name: "{name}", outside: [], room: 2}}', self.IDLE), [])

    def test_the_sessions_box_says_what_the_sessions_outside_hold(self):
        box = '{name: "sessions", outside: [{queue: "outside"}], room: 1}'
        for rs in (self.IDLE, self.BUSY):
            facts = self.facts(box, rs)
            self.assertEqual([k for k, _ in facts], ['Outside the queue'])
            self.assertIn('1 session run on the host that no queue started', facts[0][1])
            self.assertIn('Room beside them: 1 slot.', facts[0][1])


if __name__ == '__main__':
    unittest.main()
