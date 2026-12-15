"""A session, or a planner round, that the kernel's out-of-memory killer took (#155). Each tmux window has a systemd scope
of its own, which systemd ends whole once the kernel kills a process in it: the window is gone, as after a clean end. Its
job asks the journal how the scope ended, says so in the watcher's log and exits 137, so that it shows as failed. Where
there is no such scope, or nothing in the journal, it exits 0 as before. tmux, systemctl, journalctl and ssh are stand-ins."""
import os
import subprocess
import unittest

from helpers import eta, server
from test_backends_bosun import BOSUN, Base

SCOPE = 'tmux-spawn-8074244e-3fbe-4e7e-a8d7-6b23112ac306.scope'
SERVER = 'tmux-spawn-c3d529cb-ac04-41a8-a24c-84f80942d401.scope'   # a tmux server started in a window of another
CGROUP = '0::/user.slice/user-1000.slice/user@1000.service/'
UNREAD = 'look-1: how its window ended could not be read, me@laptop does not answer; its job ends as done'
FAKES = {
    'tmux': '''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
case $1 in new-window) echo "@3 4242 4000" ;; esac
''',
    # the window is gone a moment before systemd sees it: the scope is active, then being stopped, then gone
    'systemctl': '''#!/bin/sh
echo "systemctl $*" >> "$BOSUN_ROOT/acts"
n=$(grep -c '^systemctl' "$BOSUN_ROOT/acts")
if [ -e "$BOSUN_ROOT/stays" ] || [ "$n" -le 2 ]; then echo active
elif [ "$n" -le 40 ]; then echo deactivating; exit 3
else : > "$BOSUN_ROOT/stopped"; echo inactive; exit 3; fi
''',
    'journalctl': '''#!/bin/sh
echo "journalctl $*" >> "$BOSUN_ROOT/acts"
[ -e "$BOSUN_ROOT/stopped" ] && cat "$BOSUN_ROOT/journal" 2>/dev/null
''',
    # tmux moves the pane into its scope a moment after it answers: done by the first sleep
    'sleep': '''#!/bin/sh
echo "sleep $*" >> "$BOSUN_ROOT/acts"
[ ! -e "$BOSUN_ROOT/moved" ] || cp "$BOSUN_ROOT/moved" "$BOSUN_PROC/4242/cgroup"
''',
    'ssh': '''#!/bin/sh
while :; do case $1 in -o) shift 2 ;; *) break ;; esac; done
shift; c="$*"
printf 'ssh %s\\n' "$c" | head -n 1 >> "$BOSUN_ROOT/acts"
# away: "<a word of the command> <how many times>" ssh does not reach the host for it
if read -r word n 2>/dev/null < "$BOSUN_ROOT/away" && [ "$n" -gt 0 ]; then
  case $c in *"$word"*) echo "$word $((n - 1))" > "$BOSUN_ROOT/away"; exit 255 ;; esac
fi
case $c in
  *new-window*) echo "@7 4242 4000" ;;
  *list-windows*|*send-keys*) ;;
  *) sh -c "$c" ;;
esac
''',
}


class Oom(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, text in FAKES.items():
            with open(os.path.join(cls.bin, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(cls.bin, name), 0o755)

    def setUp(self):
        super().setUp()
        self.proc = os.path.join(self.root, 'proc')
        self.write(os.path.join(self.proc, 'stat'), 'btime 1796700000\n')
        self.env['BOSUN_PROC'] = self.proc
        self.cgroup(SERVER, '4000')
        self.cgroup(SCOPE)
        self.before = len(self.logged())

    def cgroup(self, unit, pid='4242'):
        self.write(os.path.join(self.proc, pid, 'cgroup'), CGROUP + unit + '\n')

    def killed(self):
        self.write(os.path.join(self.root, 'journal'), f"{SCOPE}: Failed with result 'oom-kill'.\n")

    def run_session(self):
        return subprocess.run(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-session "$@"', BOSUN,
                               'look-1', '--', 'echo', 'hi'], env={**self.env, 'BOSUN_TEST_ME': 'sessions 50'},
                              capture_output=True, text=True, timeout=60)

    def said(self):
        return self.logged()[self.before:]

    def test_a_session_killed_ends_137_and_says_so_once(self):
        self.killed()
        r = self.run_session()
        self.assertEqual(r.returncode, 137, r.stderr)
        self.assertEqual(self.said(), ['look-1: finished (killed (OOM)); its window is gone'])
        asked = [a for a in self.acts() if a.startswith('journalctl')]
        self.assertEqual(len(asked), 1, asked)   # once the scope has stopped
        for part in ('--user', f'USER_UNIT={SCOPE}', 'UNIT_RESULT=oom-kill'):
            self.assertIn(part, asked[0].split())

    def test_a_planner_round_killed_ends_137_too(self):
        self.killed()
        r = self.bosun('run-plan', 'plan-20', '20-some-plan')
        self.assertEqual(r.returncode, 137, r.stderr)
        self.assertEqual(self.said(), ['plan-20: finished (killed (OOM)); its window is gone'])

    def on_the_laptop(self, away=None):
        self.backends('nuc.host=local\nnuc.sessions=0\nlaptop.host=me@laptop\nlaptop.checkouts=/srv\n')
        self.checked('laptop')
        self.killed()
        if away:
            self.write(os.path.join(self.root, 'away'), away + '\n')
        return self.run_session()

    def test_a_backend_that_misses_a_connection_is_asked_again(self):
        for word in ('systemctl', 'journalctl'):
            with self.subTest(word):
                self.setUp()
                r = self.on_the_laptop(f'{word} 3')
                self.assertEqual(r.returncode, 137, r.stderr)
                self.assertEqual(self.said(), ['look-1: finished (killed (OOM)); its window is gone'])

    def test_a_backend_that_stays_away_is_given_up_and_the_log_says_so(self):
        for word in ('systemctl', 'journalctl'):
            with self.subTest(word):
                self.setUp()
                r = self.on_the_laptop(f'{word} 999')
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.said(), [UNREAD])
                self.assertEqual(len([a for a in self.acts() if a.startswith('ssh') and word in a]), 21)

    def test_a_session_killed_on_a_backend_over_ssh_ends_137(self):
        r = self.on_the_laptop()
        self.assertEqual(r.returncode, 137, r.stderr)
        self.assertEqual(self.said(), ['look-1: finished (killed (OOM)); its window is gone'])
        self.assertTrue([a for a in self.acts() if a.startswith('ssh') and 'UNIT_RESULT=oom-kill' in a], self.acts())

    def test_a_session_that_ends_by_itself_ends_0_as_before(self):
        r = self.run_session()
        self.assertEqual((r.returncode, self.said()), (0, []), r.stderr)

    def test_the_scope_is_the_panes_own_and_not_the_servers_it_starts_in(self):
        self.killed()
        self.cgroup(SERVER)   # as new-window answers, the pane is still in the server's
        self.write(os.path.join(self.root, 'moved'), CGROUP + SCOPE + '\n')
        r = self.run_session()
        self.assertEqual(r.returncode, 137, r.stderr)
        acts = self.acts()
        self.assertFalse([a for a in acts if SERVER in a], acts)
        self.assertLess(acts.index('sleep 1'), acts.index('tmux send-keys -t @3 Enter'))   # known before it runs

    def test_the_servers_scope_is_never_taken_for_the_panes(self):
        self.killed()
        self.cgroup(SERVER)
        r = self.run_session()
        self.assertEqual((r.returncode, self.said()), (0, []), r.stderr)
        self.assertFalse([a for a in self.acts() if a.startswith('journalctl')])

    def test_a_process_left_behind_in_the_scope_holds_the_slot_for_seconds_only(self):
        self.write(os.path.join(self.root, 'stays'), '')
        r = self.run_session()
        self.assertEqual((r.returncode, self.said()), (0, []), r.stderr)
        self.assertEqual(self.acts().count('sleep 1'), 10)

    def test_a_window_with_no_scope_of_its_own_ends_0_and_asks_nothing(self):
        self.killed()
        self.cgroup('tmux.service')   # the server's, which holds every window
        r = self.run_session()
        self.assertEqual((r.returncode, self.said()), (0, []), r.stderr)
        self.assertFalse([a for a in self.acts() if a.startswith('journalctl')])


class Readers(unittest.TestCase):
    """What reads the watcher's log: the outcome and History say it, and the forecast's medians leave it out."""
    LOG = eta.parse_log('2026-12-09T08:00:00+00:00 issue-12: started as s50; said [started] on example/repo#12\n'
                        '2026-12-09T08:40:00+00:00 issue-12: finished (killed (OOM)); its window is gone\n')

    def test_its_outcome_and_history(self):
        job = {'queue': 'sessions', 'id': 50, 'label': 'issue-12', 'start': self.LOG[0]['t'] - 1}
        self.assertEqual(server.outcome(job, self.LOG), 'killed (OOM)')
        self.assertEqual([x['why'] for x in server.logged_sessions(self.LOG)], ['killed (OOM)'])

    def test_it_is_failed_once_the_queue_has_dropped_its_job(self):
        x = server.logged_only([], self.LOG)[0]   # as collect makes its row: the log tells no exit
        row = {'queue': 'sessions', 'exit': None, 'outcome': x['why']}
        self.assertTrue(server.failed(row))
        self.assertFalse(server.failed({**row, 'outcome': 'report'}))
        self.assertFalse(server.failed({**row, 'outcome': None}))
        # an earlier session of its label that ended well, with no end of its own in the log, is given the same words
        self.assertFalse(server.failed({**row, 'exit': '0'}))

    def test_an_end_that_could_not_be_read_is_no_outcome(self):
        started = '2026-12-09T08:00:00+00:00 look-1: started as s50\n'
        log = eta.parse_log(started + f'2026-12-09T08:40:00+00:00 {UNREAD}\n')
        job = {'queue': 'sessions', 'id': 50, 'label': 'look-1', 'start': log[0]['t'] - 1}
        self.assertIsNone(server.outcome(job, log))
        self.assertEqual((server.logged_sessions(log), eta.history(log)), ([], []))
        n = UNREAD.replace('look-1', 'issue-12')
        self.assertNotRegex(n, r'finished|started as|stopped by|waits for')   # the words eta, kpi and bosun read

    def test_a_session_cut_off_is_no_length_of_a_session(self):
        self.assertEqual(eta.history(self.LOG), [])


if __name__ == '__main__':
    unittest.main()
