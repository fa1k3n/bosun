"""The load of a running job (#159): its CPU and memory over the last minutes, from samples of its own processes, here
and on a backend over ssh. On process tables of the tests' own and a stand-in ssh: no host is reached, and no process of
the machine is read, but for one that a test starts itself. What is tested: which processes are a job's, the CPU between
two samples as processes come, end and give their pid to another, the samples kept of a job (taken, capped, dropped when
it ends), one ssh per backend and sample, a backend that does not answer, and the event the page is sent."""
import http.client
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from helpers import CONFIG, NOW, on_samples, server

import load

HZ, PAGE = 100, 4096
TMUX, APP = '/user.slice/tmux-spawn-aa.scope', '/user.slice/app.slice/run-p1.scope'
POD = '/user.slice/libpod-cc.scope'


def stat(pid, ppid, own=0, kids=0, start=1000, pages=10, name='x'):
    return f'{pid} ({name}) S {ppid} {pid} {pid} 0 -1 0 0 0 0 0 {own} 0 {kids} 0 20 0 1 0 {start} 0 {pages} 0'


def table(procs, up=100.0, scopes=(), panes=(), env=()):
    """What the script prints: procs each stat()'s arguments, scopes (pid, path), panes (pid, window), env (name, pid)."""
    return '\n'.join([f'hz {HZ}', f'page {PAGE}', f'up {up}', *(stat(*p) if isinstance(p, tuple) else stat(**p) for p in procs),
                      *(f'scope {p} 0::{s}' for p, s in scopes), *(f'pane {p} {w}' for p, w in panes),
                      *(f'env {p} {n}' for n, p in env)]) + '\n'


def of(out, **wants):
    return load.members(load.parse(out), wants)


class Processes(unittest.TestCase):
    """Which processes are a job's."""

    def test_what_is_under_the_pid_the_queue_gives(self):
        out = table([(10, 1), (11, 10), (12, 11), (20, 1), (21, 20)])
        self.assertEqual(of(out, a={'pid': 10}, b={'pid': 20}), {'a': {10, 11, 12}, 'b': {20, 21}})

    def test_a_name_with_spaces_and_brackets_is_read(self):
        t = load.parse(table([dict(pid=10, ppid=1, own=7, name='a) S 9 (b')]))
        self.assertEqual((t['procs'][10]['ppid'], t['procs'][10]['own']), (1, 7))

    def test_a_containers_processes_which_podman_starts_beside_its_command(self):
        # bosun run-build 10 in the queue's own scope; its cap's scope: podman 11 and, its parent gone, conmon 12; the
        # container 13 in a scope of its own, under conmon
        out = table([(5, 1), (10, 5), (11, 10), (12, 1), (13, 12), (14, 13), (30, 1)],
                    scopes=[(5, TMUX), (10, TMUX), (30, TMUX), (11, APP), (12, APP), (13, POD + '/container'), (14, POD + '/container')])
        self.assertEqual(of(out, a={'pid': 10, 'env': 'BOSUN_JOB=b7'}), {'a': {10, 11, 12, 13, 14}})   # not 5 nor 30, of the queue's scope

    def test_a_container_with_a_cap_of_its_own_is_found_by_the_jobs_name(self):
        # no scope of the cap: conmon is in the queue's, and only its environment says whose it is
        out = table([(5, 1), (10, 5, 0, 0, 2000), (11, 10, 0, 0, 2000), (12, 1, 0, 0, 2001, 1, 'conmon'), (13, 12, 0, 0, 2002),
                     (40, 1, 0, 0, 900, 1, 'conmon')],
                    scopes=[(5, TMUX), (10, TMUX), (11, TMUX), (12, TMUX), (40, TMUX), (13, POD)], env=[('BOSUN_JOB=b7', 12), ('BOSUN_JOB=b7', 40)])
        # 40 has the name too, from an earlier job: it began before this one
        self.assertEqual(of(out, a={'pid': 10, 'env': 'BOSUN_JOB=b7'}), {'a': {10, 11, 12, 13}})
        # and with its own start not found, nothing tells the two apart: none
        self.assertEqual(of(out, a={'pid': 99, 'env': 'BOSUN_JOB=b7'}), {'a': set()})

    def test_a_sessions_are_its_windows_and_its_windows_scope(self):
        out = table([(3, 1), (10, 3), (11, 10), (12, 1), (20, 3)], panes=[(10, 'watchbill:issue-11'), (20, 'watchbill:issue-12')],
                    scopes=[(3, '/s/tmux-spawn-server.scope'), (10, TMUX), (11, TMUX), (12, TMUX), (20, '/s/tmux-spawn-bb.scope')])
        self.assertEqual(of(out, a={'window': 'watchbill:issue-11'}, b={'window': 'watchbill:issue-12'}),
                         {'a': {10, 11, 12}, 'b': {20}})

    def test_a_job_whose_queue_was_started_in_a_sessions_window_is_its_own(self):
        out = table([(3, 1), (10, 3), (50, 1), (51, 50), (52, 51)], panes=[(10, 'watchbill:issue-11')],
                    scopes=[(10, TMUX), (50, TMUX), (51, TMUX), (52, TMUX)])
        got = of(out, a={'window': 'watchbill:issue-11'}, b={'pid': 51})
        self.assertEqual(got['b'], {51, 52})
        self.assertFalse(got['a'] & {51, 52})

    def test_a_builds_container_is_not_its_sessions_too(self):
        # queued from the session's window 10: the queue's client 50 and the build 51 are in the window's scope, and so is
        # conmon 12, which only its name ties to the build (#161 f1)
        out = table([(3, 1), (10, 3), (50, 1), (51, 50), (12, 1, 0, 0, 1000, 1, 'conmon'), (13, 12)], panes=[(10, 'watchbill:a')],
                    scopes=[(10, TMUX), (50, TMUX), (51, TMUX), (12, TMUX), (13, POD)], env=[('BOSUN_JOB=b7', 12), ('BOSUN_SESSION=a', 12)])
        want = {'a': {10, 50}, 'b': {51, 12, 13}}
        for session in ({'window': 'watchbill:a'}, {'window': 'watchbill:a', 'env': 'BOSUN_SESSION=a'}):
            build = {'pid': 51, 'env': 'BOSUN_JOB=b7'}
            self.assertEqual(of(out, a=session, b=build), want)
            self.assertEqual(of(out, b=build, a=session), want)   # whichever is asked first

    def test_a_runs_container_beside_its_caller(self):
        # bosun run 20 in a terminal 19 beside other work 22; conmon 12 in the terminal's scope, the next in its own (#161 f2)
        for scope in (TMUX, '/user.slice/libpod-conmon-cc.scope'):
            out = table([(19, 1), (20, 19), (21, 20), (22, 19), (12, 1, 0, 0, 1000, 1, 'conmon'), (13, 12)],
                        scopes=[(19, TMUX), (20, TMUX), (21, TMUX), (22, TMUX), (12, scope), (13, POD)], env=[('BOSUN_JOB=s12', 12), ('BOSUN_JOB=s12', 21)])
            self.assertEqual(of(out, a={'pid': 20, 'env': 'BOSUN_JOB=s12'}), {'a': {20, 21, 12, 13}}, scope)

    def test_a_sessions_own_container_out_of_its_scope(self):
        # conmon in a scope of its own, with no parent: the window's name leads to it (#161 f3), but not to a server that
        # has the name because the session started it: what runs under that is others'
        out = table([(3, 1), (10, 3), (12, 1, 0, 0, 1000, 1, 'conmon'), (13, 12), (70, 1), (71, 70)], panes=[(10, 'watchbill:a')],
                    scopes=[(10, TMUX), (12, '/user.slice/libpod-conmon-cc.scope'), (13, POD)], env=[('BOSUN_SESSION=a', p) for p in (10, 12, 70)])
        self.assertEqual(of(out, a={'window': 'watchbill:a', 'env': 'BOSUN_SESSION=a'}), {'a': {10, 12, 13}})

    def test_there_a_build_is_its_scope_and_a_run_its_name(self):
        out = table([(8, 1), (9, 8), (10, 1), (11, 1), (12, 1)], scopes=[(8, '/a/bosun-b7.scope'), (9, '/a/bosun-b7.scope'), (10, '/a/bosun-b71.scope')],
                    env=[('BOSUN_JOB=s12', 11)])
        self.assertEqual(of(out, a={'unit': 'bosun-b7.scope'}, b={'env': 'BOSUN_JOB=s12'}), {'a': {8, 9}, 'b': {11}})

    def test_none_found_is_none(self):
        out = table([(1, 0), (10, 1)])
        self.assertEqual(of(out, a={'pid': 99}, b={'window': 'watchbill:x'}, c={'pid': None}, d={'pid': 1}),
                         {'a': set(), 'b': set(), 'c': set(), 'd': set()})

    def test_an_answer_that_is_no_table_is_none(self):
        for out in (None, '', 'hz 100\npage 4096\nup 5\n', stat(10, 1)):
            self.assertIsNone(load.parse(out))

    def test_the_script_reads_no_more_than_a_jobs_name_of_an_environment(self):
        s = load.script({'a': {'env': 'BOSUN_JOB=b7'}, 'b': {'env': 'BOSUN_JOB=s1; rm -rf x'}, 'c': {'env': 'BOSUN_SESSION=$(rm x)'},
                         'd': {'window': 'watchbill:y', 'env': 'BOSUN_SESSION=issue-11'}, 'e': {'env': 'HOME=/x'}, 'f': {'window': 'watchbill:z'}})
        # whole lines, and words of ours alone are put in it
        self.assertIn('grep -aHszxF -e BOSUN_JOB=b7 -e BOSUN_SESSION=issue-11 "$p"/[0-9]*/environ', s)
        self.assertNotIn('rm', s)
        self.assertNotIn('HOME', s)
        self.assertNotIn('environ', load.script({'a': {'window': 'watchbill:y'}}))


class Jobs(unittest.TestCase):
    """The samples of one job."""

    def setUp(self):
        self.out, self.asked, self.said, self.changes = {}, [], [], 0
        self.loads = load.Loads(read=self.read, changed=self.change, say=self.said.append)

    def read(self, host, text):
        self.asked.append(host)
        return self.out.get(host)

    def change(self):
        self.changes += 1

    def take(self, at=NOW, wants=None, **kw):
        """One sample of this machine, its table as table()'s."""
        self.out[None] = table(**kw)
        w = wants or {'builds/7': {'host': None, 'run': 1, 'pid': 10}}
        self.loads.keep(w)
        self.loads.hosts.setdefault(None, {'next': 0, 'busy': False, 'lost': False})
        with mock.patch('time.time', return_value=at):
            self.loads.ask(None, w)
        return self.loads.series(at).get('builds/7')

    def test_the_first_sample_has_the_memory_and_no_cpu(self):
        self.assertEqual(self.take(procs=[(10, 1, 500), (11, 10, 900)]), [[NOW, None, 20 * PAGE]])
        self.assertEqual(self.changes, 1)

    def test_the_cpu_is_what_was_used_between_two_samples(self):
        self.take(procs=[(10, 1, 500), (11, 10, 900)], up=100)
        got = self.take(NOW + 5, procs=[(10, 1, 550), (11, 10, 1600)], up=105)   # 7.5 s of CPU in 5 s
        self.assertEqual(got[-1], [NOW + 5, 1.5, 20 * PAGE])

    def test_the_time_between_is_the_machines_own(self):
        self.take(procs=[(10, 1, 0)], up=100)
        self.assertEqual(self.take(NOW + 60, procs=[(10, 1, 500)], up=105)[-1][1], 1.0)   # its answer came late

    def test_a_process_that_came_in_between_counts_whole(self):
        self.take(procs=[(10, 1)], up=100)
        self.assertEqual(self.take(NOW + 5, procs=[(10, 1), (11, 10, 250, 0, 10100)], up=105)[-1][1], 0.5)

    def test_one_seen_late_counts_from_now_on(self):
        self.take(procs=[(10, 1)], up=100)
        self.assertEqual(self.take(NOW + 5, procs=[(10, 1), (11, 10, 99999, 0, 1000)], up=105)[-1][1], 0.0)

    def test_one_that_ended_counts_what_it_had_not_yet(self):
        # 11 and, under it, 12 had used 9 s; they end, and 10 is given all they used, 9.5 s
        self.take(procs=[(10, 1, 0, 0), (11, 10, 400), (12, 11, 500)], up=100)
        self.assertEqual(self.take(NOW + 5, procs=[(10, 1, 0, 950)], up=105)[-1][1], 0.1)

    def test_one_that_ended_and_was_not_waited_for_takes_nothing_back(self):
        self.take(procs=[(10, 1, 0, 0), (11, 10, 900)], up=100)
        self.assertEqual(self.take(NOW + 5, procs=[(10, 1, 50, 0)], up=105)[-1][1], 0.1)

    def test_a_pid_used_again_is_another_process(self):
        self.take(procs=[(10, 1), (11, 10, 40000, 0, 1000)], up=100)
        got = self.take(NOW + 5, procs=[(10, 1), (11, 10, 100, 0, 10300)], up=105)
        self.assertEqual(got[-1][1], 0.2)

    def test_they_are_capped_in_length(self):
        for i in range(200):
            got = self.take(NOW + i * 5, procs=[(10, 1)], up=100 + i * 5)
        self.assertLessEqual(len(got), load.SPAN // load.EVERY + 1)
        self.assertGreaterEqual(len(got), load.SPAN // load.EVERY)
        self.assertEqual(got[-1][0], NOW + 199 * 5)
        self.assertGreater(got[0][0], NOW + 199 * 5 - load.SPAN)
        self.assertLessEqual(len(self.loads.jobs['builds/7']['points']), load.SPAN // load.EVERY + 1)

    def test_they_are_dropped_when_the_job_ends(self):
        self.take(procs=[(10, 1)])
        n = self.changes
        self.loads.keep({})
        self.assertEqual((self.loads.series(NOW), self.loads.jobs, self.changes), ({}, {}, n + 1))

    def test_a_pass_drops_what_is_no_longer_wanted(self):
        self.take(procs=[(10, 1)])
        self.loads.step({}, NOW + 5)   # what the sampler calls
        self.assertEqual((self.loads.series(NOW), self.loads.jobs), ({}, {}))

    def test_an_id_that_is_another_job_begins_anew(self):
        self.take(procs=[(10, 1)], up=100)
        got = self.take(NOW + 5, wants={'builds/7': {'host': None, 'run': 2, 'pid': 10}}, procs=[(10, 1, 100)], up=105)
        self.assertEqual(got, [[NOW + 5, None, 10 * PAGE]])

    def test_a_job_whose_processes_are_not_found_has_no_sample(self):
        self.assertIsNone(self.take(procs=[(20, 1)]))
        self.take(NOW + 5, procs=[(10, 1)], up=105)
        self.take(NOW + 10, procs=[(20, 1)], up=110)
        got = self.take(NOW + 15, procs=[(10, 1, 800)], up=115)   # found again: from then on, not across the gap
        self.assertEqual([p[1] for p in got], [None, None])

    # ---- the backends ----
    WANTS = {'sessions/1': {'host': 'me@laptop', 'run': 1, 'window': 'watchbill:a'},
             'sessions/2': {'host': 'me@laptop', 'run': 1, 'window': 'watchbill:b'},
             'builds/7': {'host': None, 'run': 1, 'pid': 10}}

    def settle(self):
        end = time.monotonic() + 5
        while any(h['busy'] for h in self.loads.hosts.values()) and time.monotonic() < end:
            time.sleep(0.005)

    def test_a_backend_is_asked_once_for_all_its_jobs(self):
        self.out[None] = table([(10, 1)])
        self.out['me@laptop'] = table([(5, 1), (6, 1)], panes=[(5, 'watchbill:a'), (6, 'watchbill:b')])
        self.loads.step(self.WANTS, time.time())
        self.settle()
        self.assertEqual(sorted(self.asked, key=str), [None, 'me@laptop'])
        self.assertEqual(sorted(self.loads.series(time.time())), ['builds/7', 'sessions/1', 'sessions/2'])

    def test_each_machine_has_its_own_pace(self):
        self.out = {None: table([(10, 1)]), 'me@laptop': table([(5, 1)])}
        t = time.time()
        for now in (t, t + load.EVERY + 1):
            self.loads.step(self.WANTS, now)
            self.settle()
        self.assertEqual((self.asked.count(None), self.asked.count('me@laptop')), (2, 1))

    def test_a_slow_backend_holds_up_no_other(self):
        go = threading.Event()
        self.addCleanup(go.set)

        def slow(host, text):
            self.asked.append(host)
            if host:
                go.wait(10)
                return None
            return table([(10, 1)])
        self.loads.read = slow
        t, began = time.time(), time.monotonic()
        for i in range(4):
            self.loads.step(self.WANTS, t + 100 * i)
            end = time.monotonic() + 5
            while self.loads.hosts[None]['busy'] and time.monotonic() < end:
                time.sleep(0.005)
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual((self.asked.count(None), self.asked.count('me@laptop')), (4, 1))   # asked still: not asked again

    def test_one_that_does_not_answer_is_said_once_and_left_alone_a_while(self):
        self.out[None] = table([(10, 1)])
        t = time.time()
        for i in range(4):
            self.loads.step(self.WANTS, t + i * 5)
            self.settle()
        self.assertEqual(self.asked.count('me@laptop'), 1)
        for i in range(1, 4):
            self.loads.step(self.WANTS, t + i * (load.RETRY + load.EVERY))
            with self.loads.lock:
                self.loads.hosts['me@laptop']['next'] = 0
            self.settle()
        self.assertGreater(self.asked.count('me@laptop'), 1)
        self.assertEqual(len(self.said), 1, self.said)
        self.assertIn('me@laptop does not answer', self.said[0])
        self.assertEqual(list(self.loads.series(time.time())), ['builds/7'])


SSH = '#!/bin/sh\necho "$*" | head -n 1 >> "$BOSUN_TEST_ASKED"\n[ ! -e "$BOSUN_TEST_ASLEEP" ] || exit 255\nfor last; do :; done\nexec sh -c "$last"\n'


class Reached(unittest.TestCase):
    """The script itself, here and over a stand-in ssh that runs the line it is given as a login shell would."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        bin_ = os.path.join(self.dir, 'bin')
        os.makedirs(bin_)
        for name, text in (('ssh', SSH), ('tmux', '#!/bin/sh\n[ "$1" = list-panes ] && echo "pane 10 watchbill:issue-11"\n')):
            with open(os.path.join(bin_, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(bin_, name), 0o755)
        self.proc, self.asked = os.path.join(self.dir, 'proc'), os.path.join(self.dir, 'asked')
        for pid, ppid, scope, env in ((10, 3, TMUX, 'A=\udcff\0BOSUN_SESSION=issue-11\0'), (11, 10, TMUX, 'X=1\0BOSUN_JOB=b7\0Y=2\0'), (12, 1, None, 'BOSUN_JOB=b77\0')):
            d = os.path.join(self.proc, str(pid))
            os.makedirs(d)
            for name, text in (('stat', stat(pid, ppid, own=pid) + '\n'), ('environ', env),
                               ('cgroup', f'0::{scope or "/init"}\n')):
                with open(os.path.join(d, name), 'w', encoding='utf-8', errors='surrogateescape') as f:
                    f.write(text)
        with open(os.path.join(self.proc, 'uptime'), 'w') as f:
            f.write('321.50 99.00\n')
        e = mock.patch.dict(os.environ, {'PATH': bin_ + os.pathsep + os.environ['PATH'], 'BOSUN_TEST_ASKED': self.asked,
                                         'BOSUN_TEST_ASLEEP': os.path.join(self.dir, 'asleep'), 'BOSUN_PROC': self.proc})
        e.start()
        self.addCleanup(e.stop)

    def check(self, host):
        t = load.parse(load.read(host, load.script({'a': {'env': 'BOSUN_JOB=b7'}, 'b': {'env': 'BOSUN_SESSION=issue-11'}})))
        self.assertEqual(sorted(t['procs']), [10, 11, 12])
        self.assertEqual((t['up'], t['panes'], t['env']), (321.5, {'watchbill:issue-11': 10}, {'BOSUN_JOB=b7': {11}, 'BOSUN_SESSION=issue-11': {10}}))
        self.assertEqual(t['scopes'], {10: TMUX, 11: TMUX})

    def test_here(self):
        self.check(None)
        self.assertFalse(os.path.exists(self.asked))

    def test_on_a_backend_in_one_call_that_asks_no_password_and_gives_up(self):
        self.check('me@laptop')
        with open(self.asked) as f:
            lines = f.read().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('-o BatchMode=yes -o ConnectTimeout=5 me@laptop sh -c '), lines)

    def test_a_backend_asleep_is_none(self):
        open(os.environ['BOSUN_TEST_ASLEEP'], 'w').close()
        self.assertIsNone(load.read('me@laptop', load.script({})))

    def test_a_tmux_that_hangs_costs_the_windows_alone_and_leaves_nothing(self):
        pid = os.path.join(self.dir, 'tmux.pid')
        with open(os.path.join(self.dir, 'bin', 'tmux'), 'w') as f:
            f.write(f'#!/bin/sh\necho $$ > {pid}\ntrap "" TERM\nexec sleep 30\n')
        began = time.monotonic()
        t = load.parse(load.read(None, load.script({'a': {'env': 'BOSUN_JOB=b7'}})))
        with open(pid) as f:
            left = int(f.read())
        try:
            self.assertLess(time.monotonic() - began, load.TIMEOUT)
            self.assertIsNotNone(t, 'the process table is lost')
            self.assertEqual((sorted(t['procs']), t['panes'], t['env']), ([10, 11, 12], {}, {'BOSUN_JOB=b7': {11}}))
            self.assertRaises(ProcessLookupError, os.kill, left, 0)
        finally:
            try:
                os.kill(left, 9)
            except ProcessLookupError:
                pass

    def test_one_that_hangs_is_given_up(self):
        with mock.patch.object(load, 'TIMEOUT', 0.2):
            began = time.monotonic()
            self.assertIsNone(load.read(None, 'exec sleep 20'))
            self.assertLess(time.monotonic() - began, 5)


@unittest.skipUnless(os.path.exists('/proc/self/stat'), 'no /proc')
class Real(unittest.TestCase):
    def test_a_busy_process_of_the_tests_own_is_seen_busy(self):
        p = subprocess.Popen(['sh', '-c', 'while :; do :; done'])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        loads = load.Loads(read=lambda host, text: load.read(host, text, '/proc'))
        wants = {'builds/1': {'host': None, 'run': 1, 'pid': p.pid}}
        for _ in range(2):
            loads.hosts[None] = {'next': 0, 'busy': True, 'lost': False}
            loads.ask(None, wants)
            time.sleep(0.5)
        first, second = loads.series(time.time())['builds/1']
        self.assertIsNone(first[1])
        self.assertGreater(second[1], 0.2)
        self.assertLess(second[1], 1.2)
        self.assertGreater(second[2], 100_000)


class Server(unittest.TestCase):
    def setUp(self):
        self.addCleanup(on_samples())
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        server.BACKENDS_ROOT = self.root

    def test_where_each_running_job_starts(self):
        w = server.load_wants()
        self.assertEqual({k: {a: b for a, b in v.items() if a != 'run'} for k, v in w.items()}, {
            'sessions/49': {'host': None, 'window': 'watchbill:issue-11', 'env': 'BOSUN_SESSION=issue-11'},
            'sessions/50': {'host': None, 'window': 'watchbill:issue-12', 'env': 'BOSUN_SESSION=issue-12'},
            'plans/3': {'host': None, 'window': 'watchbill:plan-20', 'env': 'BOSUN_SESSION=plan-20'},
            'builds/7': {'host': None, 'pid': 999999, 'env': 'BOSUN_JOB=b7'}})

    def test_on_the_backend_it_was_placed_on(self):
        p = os.path.join(CONFIG, 'backends')
        with open(p, 'w') as f:
            f.write('nuc.host=local\nlaptop.host=me@laptop\nlaptop.builds=1\n')
        self.addCleanup(os.remove, p)
        os.makedirs(os.path.join(self.root, 'backends', 'placed'))
        for job, name in (('s49', 'laptop'), ('b7', 'laptop'), ('s50', 'nuc')):
            with open(os.path.join(self.root, 'backends', 'placed', f'{job}.{NOW - 60}'), 'w') as f:
                f.write(name + '\n')
        w = server.load_wants()
        self.assertEqual({k: v['host'] for k, v in w.items()},
                         {'sessions/49': 'me@laptop', 'sessions/50': None, 'plans/3': None, 'builds/7': 'me@laptop'})
        self.assertEqual((w['sessions/49']['window'], w['builds/7']['unit']), ('watchbill:issue-11', 'bosun-b7.scope'))
        self.assertNotIn('pid', w['builds/7'])   # its pid here is ssh's

    def test_a_job_of_bosun_run_is_its_callers(self):
        line = ('12   running    /var/tmp/bosun/ts-out.X                         [run:alice:tests]/x/bosun run-hold --on nuc '
                '--pid 4242 --key 1796810000-4242\n')
        with mock.patch.object(server, 'tsp', lambda q, *a: 'ID State\n' + line if (q, a) == ('sessions', ('-l',)) else ''):
            here = server.load_wants()
            with mock.patch.object(server.backends, 'load', lambda: ([('laptop', {'host': 'me@laptop'})], True)), \
                    mock.patch.object(server.backends, 'placed', lambda root: {'s12': 'laptop'}):
                there = server.load_wants()
        del here['sessions/12']['run'], there['sessions/12']['run']
        self.assertEqual(here, {'sessions/12': {'host': None, 'pid': 4242, 'env': 'BOSUN_JOB=s12'}})
        self.assertEqual(there, {'sessions/12': {'host': 'me@laptop', 'env': 'BOSUN_JOB=s12'}})   # the pid is ssh's, here

    def test_the_server_starts_the_sampler_which_takes_a_pass_of_what_runs(self):
        class Over(BaseException):
            pass
        started, passes = [], []
        with mock.patch.object(server.threading, 'Thread', lambda target, **k: mock.Mock(start=lambda: started.append(target))), \
                mock.patch.object(server, 'Samples'), mock.patch.object(server, 'Server'), mock.patch('sys.stderr'):
            server.main()
        self.assertIn(server.load_sampler, started)
        with mock.patch.object(server, 'LOADS', mock.Mock(step=lambda wants, now: passes.append(sorted(wants)))), \
                mock.patch.object(server.time, 'sleep', side_effect=Over):
            self.assertRaises(Over, server.load_sampler)
        self.assertEqual(passes, [['builds/7', 'plans/3', 'sessions/49', 'sessions/50']])

    def test_a_queue_that_does_not_answer_ends_no_job(self):
        with mock.patch.object(server, 'tsp', lambda *a: None), mock.patch.object(server, 'SOCKS', {'builds': self.root}):
            self.assertIsNone(server.load_wants())
        with mock.patch.object(server, 'tsp', lambda *a: None), mock.patch.object(server, 'SOCKS', {'builds': self.root + '/none'}):
            self.assertEqual(server.load_wants(), {})

    def test_the_page_is_sent_it_as_an_event_of_its_own_and_the_state_holds_none(self):
        hub = server.Hub()
        loads = load.Loads(read=lambda host, text: table([(10, 1)]), changed=hub.wake)
        loads.hosts[None] = {'next': 0, 'busy': True, 'lost': False}
        with mock.patch.object(server, 'HUB', hub), mock.patch.object(server, 'LOADS', loads):
            hub.refresh()
            self.assertNotIn('"load"', json.dumps(hub.state))
            srv = server.Server(('127.0.0.1', 0), server.Handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=5)
            self.addCleanup(c.close)
            c.request('GET', '/events')
            r = c.getresponse()

            def event():
                lines = []
                while True:
                    ln = r.readline().decode().rstrip('\n')
                    if ln:
                        lines.append(ln)
                    elif lines and not lines[0].startswith(('retry', ':')):
                        return lines
                    else:
                        lines = []
            self.assertEqual(event(), ['event: load', 'data: {}'])
            self.assertTrue(event()[0].startswith('data: {"host"'))
            version = hub.version
            loads.ask(None, {'builds/7': {'host': None, 'run': 1, 'pid': 10}})
            name, data = event()
            self.assertEqual(name, 'event: load')
            (job, points), = json.loads(data[6:]).items()
            self.assertEqual((job, points[0][1:]), ('builds/7', [None, 10 * PAGE]))
            self.assertEqual(hub.version, version)   # the whole state is not sent again for it


if __name__ == '__main__':
    unittest.main()
