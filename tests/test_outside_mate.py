"""The First Mate's own session is not outside the queue (#123): the claude that bosun delegate start opened in the window
delegate, or one with BOSUN_SESSION=delegate in its environment, is left out of the sessions outside, on the page, in its
counts and in bosun sessions. What it runs is not: a wb start or a claude it runs outside the queue is a session outside,
and a session it queued is the queue's, as before. The process table, task-spooler and tmux are stand-ins."""
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

from helpers import NOW, REPO, on_samples, server
import outside
from test_outside import BTIME, SESSIONS_L, fake_proc

T = NOW - 3600
SHELL = ['/bin/bash', '-c', "source /home/user/.claude/shell-snapshots/s.sh && eval 'wb start reviewer 122-x' < /dev/null"]
HOST = [
    (1, 0, ['/usr/lib/systemd/systemd'], 'S', BTIME, 10, None, 1),
    (10, 1, ['tmux', 'new-session', '-d', '-s', 'watchbill'], 'S', BTIME, 8, None, 0),
    # the window delegate: the Mate's claude, a wb start and a claude it runs through its shells
    (11, 10, ['-bash'], 'S', T - 600, 4, 5, 0),
    (12, 11, ['claude', '--model', 'opus', '--settings', '/var/tmp/bosun/claude-settings.json'], 'S', T - 500, 800, 5, 60),
    (13, 12, SHELL, 'S', T, 4, None, 0),
    (14, 13, ['wb', 'start', 'reviewer', '122-x'], 'S', T + 1, 30, None, 1),
    (15, 14, ['claude', '--model', 'sonnet', '-p', 'review'], 'S', T + 2, 600, None, 20),
    (16, 12, ['/bin/bash', '-c', "eval 'claude -p fix'"], 'S', T + 10, 4, None, 0),
    (17, 16, ['claude', '-p', 'fix'], 'S', T + 11, 400, None, 5),
    # a session the Mate queued: its window watchbill:issue-11, the queue's running job
    (20, 10, ['-bash'], 'S', T - 300, 4, 4, 0),
    (21, 20, ['claude', '--model', 'opus'], 'S', T - 290, 900, 4, 30),
    # a claude run by hand in another window
    (30, 10, ['-bash'], 'S', T - 100, 4, 6, 0),
    (31, 30, ['claude', '--model', 'x'], 'S', T - 90, 300, 6, 3),
]
PANES = 'watchbill:delegate /dev/pts/5\nwatchbill:issue-11 /dev/pts/4\nwatchbill:scratch /dev/pts/6\n'


def tsp(queue, *args):
    if args == ('-l',):
        return SESSIONS_L if queue == 'sessions' else 'ID   State\n'
    if args[0] == '-p':
        return '9999\n'
    raise AssertionError(f'tsp asked {args}')


def environ(proc, pid, **env):
    with open(os.path.join(proc, str(pid), 'environ'), 'wb') as f:
        f.write(b''.join(f'{k}={v}'.encode() + b'\0' for k, v in env.items()))


class Found(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc(HOST)
        cls.found = outside.scan(cls.proc, tsp=tsp, panes=lambda: PANES)
        cls.by = {e['pid']: e for e in cls.found}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_the_mates_own_session_is_not_outside(self):
        self.assertNotIn(12, self.by)
        # it is known by its window: without the window delegate, it is outside as before, and a wb start under it its
        found = [e['pid'] for e in outside.find(outside.read(self.proc), set(), set(), {})]
        self.assertIn(12, found)
        self.assertNotIn(14, found)

    def test_what_it_runs_outside_the_queue_is(self):
        # its wb start, with its claude under it, and a claude it runs; the session it queued is the queue's
        self.assertEqual([e['pid'] for e in self.found], [31, 14, 17])
        e = self.by[14]
        self.assertEqual((e['kind'], e['cmd'], e['role'], e['rss']),
                         ('wb', 'wb start reviewer 122-x', 'reviewer', (30 + 600) * 2 ** 20))

    def test_a_wb_start_in_the_window_delegate_by_hand_is_outside(self):
        found = outside.find(outside.read(self.proc) | {
            40: {'pid': 40, 'ppid': 11, 'state': 'S', 'tty': '/dev/pts/5', 'cpu': 0, 'start': T + 20, 'rss': 0,
                 'argv': ['wb', 'start', 'coder', 'y']}}, set(), set(), outside.parse_panes(PANES))
        self.assertIn(40, [e['pid'] for e in found])
        self.assertNotIn(12, [e['pid'] for e in found])


class ByItsEnvironment(unittest.TestCase):
    """With no tmux pane to tell it, the Mate is known by BOSUN_SESSION=delegate; its children have it too."""
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc([
            (1, 0, ['systemd'], 'S', BTIME, 1, None, 0),
            (50, 1, ['claude', '--model', 'opus'], 'S', T, 800, None, 9),
            (51, 50, SHELL, 'S', T + 5, 4, None, 0),
            (52, 51, ['wb', 'start', 'reviewer', '122-x'], 'S', T + 6, 30, None, 1),
            (60, 1, ['claude', '--model', 'opus'], 'S', T + 9, 700, None, 2)])
        environ(cls.proc, 50, HOME='/home/user', BOSUN_SESSION='delegate')
        environ(cls.proc, 51, BOSUN_SESSION='delegate')
        environ(cls.proc, 52, BOSUN_SESSION='delegate')
        environ(cls.proc, 60, BOSUN_SESSION='issue-12')
        cls.found = [e['pid'] for e in outside.scan(cls.proc, tsp=tsp, panes=lambda: '')]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_the_mate_is_known_by_its_environment(self):
        self.assertNotIn(50, self.found)

    def test_what_it_runs_and_another_session_are_outside(self):
        self.assertEqual(self.found, [52, 60])


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc(HOST)
        back = on_samples()
        try:
            server.PROC = cls.proc
            server.tmux_panes = lambda: PANES
            with mock.patch('time.time', return_value=NOW):
                cls.s = server.collect()
        finally:
            back()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_outside_the_queue_leaves_the_mate_out_and_the_session_it_queued_is_listed_as_usual(self):
        self.assertEqual([o['pid'] for o in self.s['outside']], [31, 14, 17])
        self.assertIn('issue-11', [j.get('label') for j in self.s['running']])

    def test_the_header_does_not_count_it(self):
        self.assertEqual(self.s['slots']['sessions']['outside'], 3)
        r = {r['name']: r for r in self.s['resources']}
        self.assertNotIn('outside/12', [h['key'] for h in r['claude']['holders']])


@unittest.skipUnless(shutil.which('sh'), 'no sh')
class Bosun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_bosun import Base
        Base.setUpClass.__func__(cls)
        start = int(time.time()) - 600
        cls.proc = fake_proc([
            (1, 0, ['systemd'], 'S', start - 9000, 1, None, 0),
            (10, 1, ['tmux'], 'S', start - 9000, 1, None, 0),
            (11, 10, ['bash'], 'S', start, 1, 5, 0),
            (12, 11, ['claude', '--model', 'opus'], 'S', start, 800, 5, 0),
            (13, 12, SHELL, 'S', start + 60, 1, None, 0),
            (14, 13, ['wb', 'start', 'reviewer', '122-x'], 'S', start + 61, 30, None, 0)], btime=start - 9000)
        cls.panes = os.path.join(cls.dir, 'panes')
        with open(cls.panes, 'w') as f:
            f.write('watchbill:delegate /dev/pts/5\n')
        cls.env.update(BOSUN_PROC=cls.proc, BOSUN_TEST_PANES=cls.panes)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)
        shutil.rmtree(cls.proc)

    def test_bosun_sessions_does_not_list_the_mate(self):
        r = subprocess.run([os.path.join(REPO, 'bosun'), 'sessions'], env=self.env, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.stderr, '')
        lines = r.stdout.splitlines()
        i = lines.index('outside the queues:')
        out = [x for x in lines[i + 1:] if x.startswith('  ') and ' pid ' in x]
        self.assertEqual([x.split()[-1] for x in out], ['14'])
        self.assertTrue(lines[1].startswith('sessions 49   running'), lines)   # the queue's sessions as before


if __name__ == '__main__':
    unittest.main()
