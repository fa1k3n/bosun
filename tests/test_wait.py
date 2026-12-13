"""What a running session waits on (#89): the command of the shell its claude runs for a tool call, after Claude Code's
preamble, and for how long, where it is longer than a few minutes; on a process table of the tests' own. tmux is a
stand-in; nothing real is asked or signalled."""
import json
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

from helpers import NOW, on_samples, server
from test_outside import NODE, fake_proc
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
# the windows of the samples' running session issue-11 (waits 39m on a loop), issue-12 (runs a build of 2m) and
# planner round plan-20 (waits 10m on gh), each a pane's shell, its claude, and the shells of its tool calls
TREE = [
    (1, 0, ['/usr/lib/systemd/systemd'], 'S', NOW - 86400, 10, None, 1),
    (600, 1, ['tmux', 'new-session', '-d', '-s', 'watchbill'], 'S', NOW - 7200, 8, None, 0),
    (610, 600, ['/bin/sh', '/home/user/.local/bin/bosun', 'run-session', 'issue-11', '/b'], 'S', NOW - 3600, 2, 4, 0),
    (611, 610, ['claude', '--model', 'opus', '--settings', '/var/tmp/bosun/claude-settings.json'], 'S', NOW - 3600, 900, 4, 30),
    (612, 611, ['sh', '-c', 'exec node /opt/mcp/server.js'], 'S', NOW - 3590, 50, None, 1),   # a server of claude's
    (613, 611, shell(LOOP), 'S', T39, 4, None, 0),
    (614, 613, ['gh', 'pr', 'checks', '753', '--watch'], 'S', NOW - 20, 20, None, 0),
    (615, 613, ['sleep', '15'], 'S', NOW - 5, 1, None, 0),
    (620, 600, ['/bin/sh', '/home/user/.local/bin/bosun', 'run-session', 'issue-12', '/b'], 'S', NOW - 3000, 2, 5, 0),
    (621, 620, ['claude', '--model', 'sonnet'], 'S', NOW - 3000, 700, 5, 30),
    (622, 621, shell('bosun buildwait 12-suite cargo test'), 'S', NOW - 2400, 4, None, 0),   # run in the background
    (623, 621, shell('cargo build'), 'S', NOW - 120, 4, None, 0),
    (630, 600, ['/bin/sh', '/home/user/.local/bin/bosun', 'run-plan', 'plan-20', '20-sample-plan'], 'S', NOW - 2400, 2, 6, 0),
    (631, 630, ['claude', '--model', 'opus'], 'S', NOW - 2400, 700, 6, 30),
    (632, 631, shell('gh pr checks 21\n  --watch'), 'S', NOW - 600, 4, None, 0),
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


class Found(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc(TREE)
        cls.waits = outside.waits(outside.read(cls.proc), outside.parse_panes(PANES), NOW)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_the_loop_and_since_when(self):
        # the shell's own words: its sleep and its gh are shown as its loop
        self.assertEqual(self.waits['watchbill:issue-11'], {'cmd': LOOP, 'since': T39})

    def test_a_planner_rounds_wait(self):
        self.assertEqual(self.waits['watchbill:plan-20'], {'cmd': 'gh pr checks 21 --watch', 'since': NOW - 600})

    def test_the_newest_tool_call_alone_and_only_past_the_threshold(self):
        # issue-12's newest call has run 2m: an older one in the background is not what it waits on
        self.assertNotIn('watchbill:issue-12', self.waits)

    def test_the_threshold(self):
        procs = outside.read(self.proc)
        panes = outside.parse_panes(PANES)
        self.assertNotIn('watchbill:issue-11', outside.waits(procs, panes, T39 + outside.WAIT_SHOWN - 1))
        self.assertIn('watchbill:issue-11', outside.waits(procs, panes, T39 + outside.WAIT_SHOWN))

    def test_no_window_no_wait(self):
        self.assertEqual(outside.waits(outside.read(self.proc), {}, NOW), {})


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

    def test_the_rows(self):
        self.assertEqual(self.by['issue-11']['wait'], {'cmd': LOOP, 'since': T39})
        self.assertEqual(self.by['plan-20']['wait'], {'cmd': 'gh pr checks 21 --watch', 'since': NOW - 600})
        self.assertNotIn('wait', self.by['issue-12'])
        self.assertNotIn('wait', self.by['issue-11/suite'])

    def test_the_detail(self):
        self.assertEqual(self.d['wait'], {'cmd': LOOP, 'since': T39})
        self.assertNotIn('wait', self.d12)


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    """The row's words, run in node."""
    @classmethod
    def setUpClass(cls):
        from test_motion import const, function, read
        js = read('app.js')
        cls.lib = '\n'.join([const(js, 'esc'), function(js, 'waitNote')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_waiting_since_on_the_command(self):
        t = int(time.time()) - 39 * 60
        html = self.run_js(f'waitNote({{cmd: "until a <b> & c; do sleep 15; done", since: {t}}})')
        self.assertIn(f'waiting <span data-since="{t}"', html)
        self.assertIn('on until a &lt;b&gt; &amp; c; do sleep 15; done', html)
        self.assertEqual(self.run_js('[waitNote(undefined), waitNote(null)]'), ['', ''])


if __name__ == '__main__':
    unittest.main()
