"""What a running session does, in a few words (#89, #153): its own heavy build, its wait for a build of the queue, for
checks or for time, found among the processes under its window, on a process table of the tests' own; never the
command's text, and nothing where it cannot be told. tmux is a stand-in; nothing real is asked or signalled."""
import os
import shutil
import unittest
from unittest import mock

from helpers import NOW, on_samples, server
from test_outside import fake_proc
import outside

# Claude Code's preamble of a tool call, as it ran on the host on 2026-12-10, with the home folder made general.
PREAMBLE = (
    "source /home/user/.claude/shell-snapshots/snapshot-bash-1796923615589-36oqig.sh 2>/dev/null || true && "
    "\\builtin shopt -u extglob failglob 2>/dev/null || true && { \\builtin unalias -- 'which'; \\builtin unset -f -- "
    "'which'; } >/dev/null 2>&1 || true && { \\builtin unalias -- 'unsetenv'; \\builtin unset -f -- 'unsetenv'; } "
    ">/dev/null 2>&1 || true && { 'eval' 'case \":${LD_LIBRARY_PATH:-/}:\" in *[:\\;[:cntrl:]][!/]*) "
    "__cc_lib_rest=\"${LD_LIBRARY_PATH}:\"; __cc_lib_kept=; __cc_lib_drop=; while :; do case \"$__cc_lib_rest\" in "
    "'\"'\"''\"'\"') break;; esac; done;; esac' 2>/dev/null || :; } && eval ")


def tool_call(cmd):
    """The script of the shell Claude Code runs for a command."""
    return PREAMBLE + "'" + cmd.replace("'", "'\"'\"'") + "' < /dev/null && pwd -P >| /tmp/claude-2c90-cwd"


def shell(cmd):
    return ['/bin/bash', '-c', tool_call(cmd)]


LOOP = 'until gh pr checks 753 --watch; do sleep 15; done'
T39 = NOW - 39 * 60
# the windows of the samples' running session issue-11 (waits 39m on a loop), issue-12 (runs a script of its own,
# with a sleep left in the background) and planner round plan-20 (waits 10m on gh), each a pane's shell, its claude, and the shells of its tool calls
TREE = [
    (1, 0, ['/usr/lib/systemd/systemd'], 'S', NOW - 86400, 10, None, 1),
    (600, 1, ['tmux', 'new-session', '-d', '-s', 'watchbill'], 'S', NOW - 7200, 8, None, 0),
    (610, 600, ['/bin/sh', '/home/user/.local/bin/bosun', 'run-session', 'issue-11', '/b'], 'S', NOW - 3600, 2, 4, 0),
    (611, 610, ['claude', '--model', 'opus', '--settings', '/var/tmp/bosun/claude-settings.json'], 'S', NOW - 3600, 900, 4, 30),
    (612, 611, ['sh', '-c', 'exec node /opt/mcp/server.js'], 'S', NOW - 3590, 50, None, 1),   # a server of claude's
    (613, 611, shell(LOOP), 'S', T39, 4, None, 0),
    (614, 613, ['gh', 'pr', 'checks', '753', '--watch'], 'S', NOW - 20, 20, None, 0),
    (620, 600, ['/bin/sh', '/home/user/.local/bin/bosun', 'run-session', 'issue-12', '/b'], 'S', NOW - 3000, 2, 5, 0),
    (621, 620, ['claude', '--model', 'sonnet'], 'S', NOW - 3000, 700, 5, 30),
    (622, 621, shell('sleep 3000'), 'S', NOW - 2400, 4, None, 0),   # run in the background
    (624, 622, ['sleep', '3000'], 'S', NOW - 2400, 1, None, 0),
    (623, 621, shell('python3 long.py'), 'S', NOW - 1200, 4, None, 0),
    (625, 623, ['python3', 'long.py'], 'S', NOW - 1200, 4, None, 0),
    (630, 600, ['/bin/sh', '/home/user/.local/bin/bosun', 'run-plan', 'plan-20', '20-sample-plan'], 'S', NOW - 2400, 2, 6, 0),
    (631, 630, ['claude', '--model', 'opus'], 'S', NOW - 2400, 700, 6, 30),
    (632, 631, shell('gh pr checks 21\n  --watch'), 'S', NOW - 600, 4, None, 0),
    (633, 632, ['gh', 'pr', 'checks', '21', '--watch'], 'S', NOW - 600, 4, None, 0),
]
PANES = 'watchbill:issue-11 /dev/pts/4\nwatchbill:issue-12 /dev/pts/5\nwatchbill:plan-20 /dev/pts/6\n'


class Command(unittest.TestCase):
    def test_the_command_after_the_preamble(self):
        self.assertEqual(outside.waited_on(['/bin/bash', '-c', tool_call(LOOP)]), LOOP)

    def test_quotes_in_the_command_are_its_own(self):
        cmd = "git log --format='%h %s' | grep -c 'x y'"
        self.assertEqual(outside.waited_on(['/bin/zsh', '-c', tool_call(cmd)]), cmd)

    def test_one_line_cut_to_a_width(self):
        self.assertEqual(outside.waited_on(shell('gh pr checks 21\n  --watch')), 'gh pr checks 21 --watch')
        long = 'echo ' + 'x' * 200
        got = outside.waited_on(shell(long))
        self.assertEqual(len(got), outside.WAIT_WIDTH)
        self.assertEqual(got, long[:outside.WAIT_WIDTH - 1] + '…')

    def test_a_shell_that_is_no_tool_call_is_none(self):
        self.assertIsNone(outside.waited_on(['sh', '-c', 'exec node /opt/mcp/server.js']))
        self.assertIsNone(outside.waited_on(['gh', 'pr', 'checks', '753']))
        self.assertIsNone(outside.waited_on(['bash', '-c', "eval 'unclosed"]))


SAID = {'text': 'waiting for checks', 'since': T39}


class Text(unittest.TestCase):
    """A command Claude Code gives its shell in the environment, not its words, as it does where one names pgrep."""
    HIDDEN = ['/bin/bash', '-c', '\\eval "\\builtin unset -v __CLAUDE_CC_COMMAND_TEXT; ${__CLAUDE_CC_COMMAND_TEXT?}"']

    def test_it_is_read_from_there_and_nothing_else_is(self):
        loop = 'until ! pgrep -x cargo; do sleep 5; done'
        proc = fake_proc([(7, 1, self.HIDDEN, 'S', T39, 1, None, 0), (8, 1, ['bash', '-c', 'x'], 'S', T39, 1, None, 0)])
        self.addCleanup(shutil.rmtree, proc)
        for pid in ('7', '8'):
            with open(os.path.join(proc, pid, 'environ'), 'wb') as f:
                f.write(b'TOKEN=secret\0__CLAUDE_CC_COMMAND_TEXT=' + tool_call(loop).encode() + b'\0HOME=/x\0')
        procs = outside.read(proc)
        self.assertEqual(outside.waited_on(procs[7]['argv']), loop)
        self.assertEqual(procs[8]['argv'], ['bash', '-c', 'x'])
        self.assertNotIn('secret', repr(procs))

    def test_what_comes_from_there_is_not_given_out(self):
        loop = "until curl -H 'Authorization: Bearer ghp_x' https://x/y; do sleep 20; done"
        tree = TREE[:4] + [(620, 611, self.HIDDEN, 'S', T39, 1, None, 0), (621, 620, ['sleep', '20'], 'S', NOW - 2, 1, None, 0)]
        proc = fake_proc(tree)
        self.addCleanup(shutil.rmtree, proc)
        with open(os.path.join(proc, '620', 'environ'), 'wb') as f:
            f.write(b'__CLAUDE_CC_COMMAND_TEXT=' + tool_call(loop).encode() + b'\0')
        got = outside.doing(outside.read(proc), outside.parse_panes(PANES), [], [], NOW)
        self.assertEqual(got, {'watchbill:issue-11': {'doing': {'text': 'waiting', 'since': T39}}})   # no wait: its cmd

    def test_one_that_cannot_be_read_is_a_call_of_unknown_text(self):
        proc = fake_proc([(7, 1, self.HIDDEN, 'S', T39, 1, None, 0)])
        self.addCleanup(shutil.rmtree, proc)
        self.assertNotIn('until', outside.waited_on(outside.read(proc)[7]['argv']) or '')


class Doing(unittest.TestCase):
    """One session's window, its claude, and what runs under its tool calls."""
    W = 'watchbill:issue-11'

    def of(self, *under, jobs=(), queue_pids=()):
        tree = TREE[:4] + list(under)
        proc = fake_proc(tree)
        self.addCleanup(shutil.rmtree, proc)
        procs = outside.read(proc)
        got = outside.doing(procs, outside.parse_panes(PANES), outside.builds(procs, queue_pids), list(jobs), NOW)
        self.assertLessEqual(set(got), {self.W})
        self.got = got.get(self.W, {})
        d = self.got.get('doing')
        return d and (d['text'], NOW - d['since'])

    @staticmethod
    def p(pid, ppid, argv, ago):
        return (pid, ppid, argv, 'S', NOW - ago, 4, None, 0)

    def test_the_issues_own_case_a_loop_that_ended_and_went_on_to_cargo(self):
        cmd = 'cd /var/tmp/x; until ! pgrep -x cargo >/dev/null && ! pgrep -x rustc; do sleep 10; done; cargo test'
        call = self.p(620, 611, shell(cmd), 900)
        self.assertEqual(self.of(call, self.p(621, 620, ['cargo', 'test'], 300), self.p(622, 621, ['rustc', 'x.rs'], 20),
                                 self.p(623, 620, ['sleep', '10'], 400)), ('running tests', 300))
        self.assertNotIn('wait', self.got)
        # while the loop still held, only that its sleep began 4 s ago is known, as more follows the loop
        self.assertIsNone(self.of(call, self.p(621, 620, ['sleep', '10'], 4)))

    def test_a_build_of_its_own_is_said_at_once(self):
        for argv, text in ((['cargo', 'nextest', 'run'], 'running tests'), (['cargo', 'build'], 'building'),
                           (['podman', 'run', 'x'], 'running a container'), (['podman', 'build', '.'], 'building a container'),
                           (['bash', './rpm.sh'], 'packaging')):
            self.assertEqual(self.of(self.p(620, 611, shell('x'), 5), self.p(621, 620, argv, 3)), (text, 3))

    def test_the_newest_of_two_builds(self):
        self.assertEqual(self.of(self.p(620, 611, shell('a'), 900), self.p(621, 620, ['podman', 'run', 'db'], 900),
                                 self.p(630, 611, shell('b'), 60), self.p(631, 630, ['cargo', 'test'], 60)), ('running tests', 60))

    def test_a_build_that_is_no_windows_is_no_sessions(self):
        self.assertIsNone(self.of(self.p(700, 1, ['cargo', 'test'], 60)))

    CLIENT = ['/bin/sh', '/home/user/.local/bin/bosun', 'buildwait', '--on', 'nuc', '--needs', 'podman', 'suite', 'cargo', 'test']

    def client(self, jobs, *more, argv=None):
        return self.of(self.p(620, 611, shell('bosun buildwait suite cargo test'), 100),
                       self.p(621, 620, argv or self.CLIENT, 99), self.p(622, 621, ['tsp', '-w', '8'], 98), *more, jobs=jobs)

    def test_a_wait_for_a_build_of_the_queue(self):
        queued = {'label': 'issue-11/suite', 'state': 'queued', 'enqueued': NOW - 90, 'start': None}
        self.assertEqual(self.client([queued]), ('waiting for a build slot', 90))
        self.assertNotIn('wait', self.got)   # the key of #89 comes after some minutes, as before
        running = {**queued, 'state': 'running', 'start': NOW - 40}
        self.assertEqual(self.client([running]), ('waiting for its build', 40))
        self.assertEqual(self.client([queued, running]), ('waiting for its build', 40))
        # one task-spooler runs that waits for room is given as queued (server.tsp_jobs)
        self.assertEqual(self.client([{**running, 'state': 'queued', 'waiting': True}]), ('waiting for a build slot', 90))
        # a build queued with no BOSUN_SESSION has its label alone; one of another session is not its
        self.assertEqual(self.client([{**queued, 'label': 'suite'}]), ('waiting for a build slot', 90))
        self.assertIsNone(self.client([{**queued, 'label': 'issue-12/suite'}]))
        # a time that is not known is the client's
        self.assertEqual(self.client([{**queued, 'enqueued': None}]), ('waiting for a build slot', 99))

    def test_a_build_that_ended_or_is_not_there_is_nothing(self):
        self.assertIsNone(self.client([]))
        self.assertIsNone(self.client([{'label': 'issue-11/suite', 'state': 'finished', 'start': NOW - 90}]))
        self.assertIsNone(self.client([{'label': 'issue-11/suite', 'state': 'queued'}], argv=['/bin/sh', '/x/bosun', 'build', 'suite', 'x']))

    def test_what_runs_beats_a_wait(self):
        job = {'label': 'issue-11/suite', 'state': 'queued', 'enqueued': NOW - 90}
        self.assertEqual(self.client([job], self.p(630, 611, shell('cargo test'), 700), self.p(631, 630, ['cargo', 'test'], 700)),
                         ('running tests', 700))
        # and a wait for a build one for checks
        self.assertEqual(self.client([job], self.p(640, 611, shell('gh run watch 5'), 50), self.p(641, 640, ['gh', 'run', 'watch', '5'], 50)),
                         ('waiting for a build slot', 90))

    def call(self, cmd, ago, *argvs):
        return self.of(self.p(620, 611, shell(cmd), ago), *(self.p(621 + i, 620, a, t) for i, (a, t) in enumerate(argvs)))

    def test_checks(self):
        self.assertEqual(self.call('gh run watch 5', 400, (['gh', 'run', 'watch', '5'], 399)), ('waiting for checks', 399))
        self.assertEqual(self.call('x', 400, (['gh', 'pr', '-R', 'o/r', 'checks', '5', '--watch'], 399), (['tail', '-5'], 399)),
                         ('waiting for checks', 399))
        self.assertIsNone(self.call('gh pr checks 5', 400, (['gh', 'pr', 'checks', '5'], 399)))
        self.assertIsNone(self.call('gh run watch 5', 100, (['gh', 'run', 'watch', '5'], 99)))

    def test_a_sleep(self):
        self.assertEqual(self.call('make x; sleep 900', 2000, (['sleep', '900'], 400)), ('waiting', 400))   # not since the make
        self.assertEqual(self.call('tail --pid=5 -f /dev/null', 400, (['tail', '--pid=5', '-f', '/dev/null'], 400)), ('waiting', 400))
        self.assertIsNone(self.call('tail -f x', 400, (['tail', '-f', 'x'], 400)))
        self.assertIsNone(self.call('make x; sleep 900', 2000, (['sleep', '900'], 200)))

    def test_a_sleep_beside_work_is_no_wait(self):
        self.assertIsNone(self.call('npm test & sleep 900', 400, (['sleep', '900'], 400), (['node', 'test.js'], 400)))

    def test_the_reader_at_a_pipes_end_is_no_work(self):
        self.assertEqual(self.call('sleep 900 | tail -3', 400, (['sleep', '900'], 399), (['tail', '-3'], 400)), ('waiting', 399))

    def test_a_loop_that_only_waits_has_waited_since_its_shell_began(self):
        for cmd in ('until ! pgrep -x cargo; do sleep 5; done', 'cd /var/tmp/x && while ! [ -e "a b" ]; do sleep 5; done',
                    'cd /x; cd y; until curl -sf https://x/y\ndo\n  sleep 5\ndone\n', 'while true; do gh pr checks 5 --watch; sleep 5; done',
                    'until ' + 'test -e a/long/name && ' * 9 + 'true; do sleep 5; done'):   # longer than what is kept of it
            self.assertEqual(self.call(cmd, 2400, (['sleep', '5'], 2)), ('waiting', 2400), cmd)

    def test_a_loop_that_works_or_goes_on_has_waited_since_its_sleep(self):
        for cmd in ('for p in a b c; do ./deploy.sh $p; sleep 10; done', 'for i in 1 2 3; do sleep 10; done',
                    'until test -e x; do sleep 1; done; make all; sleep 30', 'while true; do ./work.sh; sleep 10; done',
                    'until a; do make; done; until b; do sleep 5; done', 'make; until b; do sleep 5; done',
                    'until a; do sleep 5; done && make', 'until a; do sleep 5; done\nmake', 'until a; do sleep 5 && make; done',
                    'while true; do gh pr checks 5 --watch && make; done', 'while true; do gh pr checks 5; sleep 5; done'):
            self.assertIsNone(self.call(cmd, 2400, (['sleep', '10'], 3)), cmd)
            self.assertEqual(self.call(cmd, 2400, (['sleep', '900'], 301)), ('waiting', 301), cmd)

    def test_a_shell_alone_is_nothing(self):
        self.assertIsNone(self.call('until false; do :; done', 4000))


class Found(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc(TREE)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def at(self, now, panes=PANES):
        return outside.doing(outside.read(self.proc), outside.parse_panes(panes), [], [], now)

    def test_the_loop_and_since_when(self):
        self.assertEqual(self.at(NOW)['watchbill:issue-11'], {'doing': SAID, 'wait': {'cmd': LOOP, 'since': T39}})

    def test_a_planner_rounds_wait(self):
        self.assertEqual(self.at(NOW)['watchbill:plan-20'], {
            'doing': {'text': 'waiting for checks', 'since': NOW - 600}, 'wait': {'cmd': 'gh pr checks 21 --watch', 'since': NOW - 600}})

    def test_the_newest_tool_call_alone(self):
        # issue-12's newest call runs a script: the older sleep in the background is not what it waits on
        self.assertNotIn('watchbill:issue-12', self.at(NOW))

    def test_the_threshold(self):
        self.assertNotIn('watchbill:issue-11', self.at(T39 + outside.WAIT_SHOWN - 1))
        self.assertIn('watchbill:issue-11', self.at(T39 + outside.WAIT_SHOWN))

    def test_no_window_nothing(self):
        self.assertEqual(self.at(NOW, ''), {})


class Page(unittest.TestCase):
    """The running rows and the job's detail say it."""
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc(TREE)
        back = on_samples()
        try:
            server.PROC = cls.proc
            server.tmux_panes = lambda: PANES
            with mock.patch('time.time', return_value=NOW):
                cls.s = server.collect()
                cls.d = server.detail('sessions', 49)
                cls.d12 = server.detail('sessions', 50)
        finally:
            back()
        cls.by = {r['label']: r for r in cls.s['running']}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_the_rows_say_what_it_does(self):
        self.assertEqual(self.by['issue-11']['doing'], SAID)
        self.assertEqual(self.by['plan-20']['doing'], {'text': 'waiting for checks', 'since': NOW - 600})
        self.assertNotIn('doing', self.by['issue-12'])
        self.assertNotIn('doing', self.by['issue-11/suite'])

    def test_the_rows_keep_the_wait(self):
        self.assertEqual(self.by['issue-11']['wait'], {'cmd': LOOP, 'since': T39})
        self.assertEqual(self.by['plan-20']['wait'], {'cmd': 'gh pr checks 21 --watch', 'since': NOW - 600})
        self.assertNotIn('wait', self.by['issue-12'])
        self.assertNotIn('wait', self.by['issue-11/suite'])

    def test_the_detail(self):
        self.assertEqual(self.d['wait'], {'cmd': LOOP, 'since': T39})
        self.assertEqual(self.d['doing'], SAID)
        self.assertNotIn('wait', self.d12)
        self.assertNotIn('doing', self.d12)


if __name__ == '__main__':
    unittest.main()
