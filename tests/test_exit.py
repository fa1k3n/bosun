"""A build's exit status is shown plainly; only a fault of the machine is red (#78). A build's tests that fail are its
session's; a build ended by a signal, out of memory, stopped, timed out, or that task-spooler could not run is the
machine's. History's "failed" filter and the counts of failures take machine faults and sessions that wait for the owner.
task-spooler is a stand-in that reads the samples and the lines below; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import helpers
from helpers import NOW, REPO, SAMPLES, WEB, on_samples, server

CAP = '/usr/bin/systemd-run --user --scope -q -p MemoryMax=8G -p MemorySwapMax=0 -- '
START = 'Start time: Wed Dec  9 08:00:00 2026\nEnd time: Wed Dec  9 08:10:00 2026\n'
# Finished builds, as tsp -l prints them, and the first line of each one's tsp -i: tests that fail (101); killed by
# the kernel under its cap (137, through bosun run-build's shell); bosun run-build itself killed by a signal (-1, tsp -i
# tells which); not run (-1, tsp -i "died with exit code -1"); timed out (124); stopped by bosun stop (tsp -k: signal 15).
BUILDS = {
    20: ('101', '[issue-30/test]/home/user/.local/bin/bosun run-build ' + CAP + 'cargo test', 'died with exit code 101'),
    21: ('137', '[issue-30/suite]/home/user/.local/bin/bosun run-build ' + CAP + 'cargo test', 'died with exit code 137'),
    22: ('-1', '[issue-30/lint]/home/user/.local/bin/bosun run-build cargo clippy', 'killed by signal 9'),
    23: ('-1', '[issue-30/fmt]/no/such/thing', 'died with exit code -1'),
    24: ('124', '[issue-30/hang]/home/user/.local/bin/bosun run-build timeout 600 cargo test', 'died with exit code 124'),
    25: ('-1', '[issue-30/rpm]/home/user/.local/bin/bosun run-build sh rpm.sh', 'killed by signal 15'),
    26: ('143', '[issue-30/doc]/home/user/.local/bin/bosun run-build cargo doc', 'died with exit code 143'),
}
LIST = ''.join(f'{i}   finished   /var/tmp/bosun/ts-out.X{i} {e}        600.00/1.00/1.00 {c}\n'
               for i, (e, c, _) in BUILDS.items())
STOPPED = '2026-12-09T08:09:00+00:00 issue-30/rpm: b25 stopped by the owner, from 10.0.0.2: tsp -k; its log is kept\n'


def job(ident, **more):
    e, c, s = BUILDS[ident]
    label = c[1:c.index(']')]
    return {'queue': 'builds', 'id': ident, 'label': label, 'state': 'finished', 'exit': e, 'exit_status': s,
            'cmd': server.WRAPPER_RE.sub('', c[c.index(']') + 1:]), 'start': NOW - 7200, **more}


class Fault(unittest.TestCase):
    """server.fault: what of the machine ended a finished build, in words; None where its command ended by itself."""

    def fault(self, ident, log='', **more):
        return server.fault(job(ident, **more), server.eta.parse_log(log))

    def test_tests_that_fail_are_no_fault(self):
        self.assertIsNone(self.fault(20))
        for e in ('0', '1', '2', '101', '127'):
            self.assertIsNone(self.fault(20, exit=e, exit_status=f'died with exit code {e}'), e)

    def test_a_signal_is_a_fault_and_a_kill_under_a_cap_is_out_of_memory(self):
        self.assertEqual(self.fault(21), 'killed (OOM)')
        self.assertEqual(self.fault(22), 'killed by signal 9')   # no cap: it cannot be told what killed it
        self.assertEqual(self.fault(26), 'killed by signal 15')
        self.assertEqual(self.fault(20, exit='130', exit_status=None), 'killed by signal 2')

    def test_not_run_timed_out_and_stopped(self):
        self.assertEqual(self.fault(23), 'could not run')
        self.assertEqual(self.fault(24), 'timed out')
        self.assertEqual(self.fault(25), 'killed by signal 15')
        self.assertEqual(self.fault(25, STOPPED), 'stopped')

    def test_a_stop_of_another_build_or_before_this_one_is_not_its(self):
        self.assertEqual(self.fault(25, STOPPED.replace('b25', 'b26')), 'killed by signal 15')
        self.assertEqual(self.fault(25, STOPPED.replace('issue-30/rpm', 'issue-31/rpm')), 'killed by signal 15')
        self.assertEqual(self.fault(25, STOPPED, start=NOW), 'killed by signal 15')


class Collect(unittest.TestCase):
    """What the page is sent: a build's fault, and failed only for a fault of the machine or a session that waits for
    the owner."""

    @classmethod
    def setUpClass(cls):
        back = on_samples()
        try:
            tsp, log = server.tsp, server.LOG.get

            def fake(queue, *args):
                if queue == 'builds' and args == ('-l',):
                    return tsp(queue, *args) + LIST
                if queue == 'builds' and args[0] == '-i' and int(args[1]) in BUILDS:
                    return f'Exit status: {BUILDS[int(args[1])][2]}\nCommand: x\nSlots required: 1\n' + START
                return tsp(queue, *args)
            extra = server.eta.parse_log(STOPPED)
            with mock.patch.object(server, 'tsp', fake), mock.patch.object(server.LOG, 'get', lambda: log() + extra), \
                    mock.patch('time.time', return_value=NOW):
                server._info_cache.clear()
                cls.s = server.collect()
                cls.d = {i: server.detail('builds', i) for i in (20, 21)}
        finally:
            back()
        cls.rows = {(r['queue'], r['id']): r for r in cls.s['history']}

    def test_a_build_that_exits_101_is_not_failed(self):
        b = self.rows[('builds', 20)]
        self.assertEqual((b['exit'], b['fault'], b['failed']), ('101', None, False))
        b6 = self.rows[('builds', 6)]   # the samples' make check, exit 2
        self.assertEqual((b6['exit'], b6['fault'], b6['failed']), ('2', None, False))
        self.assertEqual((self.d[20]['exit'], self.d[20]['fault']), ('101', None))

    def test_a_fault_of_the_machine_is_failed_with_its_reason(self):
        got = {i: (self.rows[('builds', i)]['fault'], self.rows[('builds', i)]['failed']) for i in range(21, 27)}
        self.assertEqual(got, {21: ('killed (OOM)', True), 22: ('killed by signal 9', True), 23: ('could not run', True),
                               24: ('timed out', True), 25: ('stopped', True), 26: ('killed by signal 15', True)})
        self.assertEqual(self.d[21]['fault'], 'killed (OOM)')

    def test_sessions_keep_their_outcomes_and_one_that_waits_for_the_owner_is_failed(self):
        r = self.rows
        self.assertEqual((r[('sessions', 47)]['outcome'], r[('sessions', 47)]['failed']), ('PR #109 approved at 9a8b7c6', False))
        self.assertEqual((r[('sessions', 48)]['exit'], r[('sessions', 48)]['failed']), ('1', True))   # as before
        logged = {x['label']: x['failed'] for x in self.s['history'] if x.get('source') == 'log'}
        self.assertEqual(logged, {'issue-1': False, 'issue-2': False, 'issue-3': False, 'issue-4': True,
                                  'issue-5': False, 'issue-6': False})


NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class Page(unittest.TestCase):
    """The page: a build's exit status as grey text, red only with its fault; the fold line counts the faults."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(WEB, 'app.js'), encoding='utf-8') as f:
            js = f.read()
        cls.lib = '\n'.join(re.search(p, js, re.S | re.M).group(0) for p in
                            (r'^const esc = .*?;$', r'^const pill = .*?;$', r'^function buildEnd\(.*?^\}',
                             r'^function outcomePill\(.*?^\}', r'^function failedOf\(.*?^\}', r'^function foldEarlier\(.*?^\}'))

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_exit_101_is_grey_text(self):
        got = self.run_js('outcomePill({queue: "builds", id: 20, exit: "101", fault: null, failed: false})')
        self.assertIn('>exit 101<', got)
        self.assertIn('text-slate-400', got)
        self.assertNotRegex(got, r'rose|red|emerald|green|failed|done')
        self.assertIn('>exit 0<', self.run_js('outcomePill({queue: "builds", id: 5, exit: "0", failed: false})'))

    def test_a_fault_is_red_with_its_reason(self):
        for f in ('killed (OOM)', 'stopped', 'could not run', 'timed out', 'killed by signal 15'):
            got = self.run_js(f'outcomePill({{queue: "builds", id: 21, exit: "-1", fault: {json.dumps(f)}, failed: true}})')
            self.assertIn(f'>{f}<', got)
            self.assertIn('rose', got)
            self.assertNotIn('exit -1', got)

    def test_a_session_keeps_its_outcome(self):
        self.assertIn('>PR #9 merged<', self.run_js('outcomePill({queue: "sessions", outcome: "PR #9 merged", exit: "0"})'))
        self.assertIn('>failed(1)<', self.run_js('outcomePill({queue: "sessions", exit: "1", failed: true})'))

    def test_a_session_killed_for_memory_is_red_with_or_without_its_exit(self):
        for e in ('137', None):   # None: the queue has dropped its job, and the log tells no exit (#155)
            got = self.run_js(f'outcomePill({{queue: "sessions", id: 48, exit: {json.dumps(e)}, outcome: "killed (OOM)", failed: true}})')
            self.assertIn('bg-rose-950', got)
            self.assertIn('killed (OOM)', got)
        self.assertNotIn('bg-rose-950', self.run_js('outcomePill({queue: "sessions", id: 48, exit: null, outcome: "report", failed: false})'))
        # one that ended well, given the words of a later session of its label
        self.assertNotIn('bg-rose-950', self.run_js('outcomePill({queue: "sessions", id: 48, exit: "0", outcome: "killed (OOM)", failed: false})'))

    def test_the_fold_counts_faults_not_exit_statuses(self):
        kids = [{'j': {'queue': 'builds', 'id': 30, 'label': 'x/run'}, 'where': 'running'}] + [
            {'j': {'queue': 'builds', 'id': i, 'label': f'x/t{i}', 'exit': '101' if i != 27 else '-1',
                   'fault': 'killed (OOM)' if i == 27 else None, 'failed': i == 27}, 'where': 'history'}
            for i in (29, 28, 27)]
        got = self.run_js(f'foldEarlier({json.dumps(kids)}, false)')
        self.assertEqual([x if x.get('fold') else x['j']['id'] for x in got],
                         [30, {'fold': True, 'n': 3, 'failed': 1, 'open': False}, 27])


class Bosun(unittest.TestCase):
    """bosun's own list: a finished build's exit status, plainly, or the fault that ended it."""

    def test_bosun_shows_the_exit_status_or_the_fault(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        shutil.copytree(os.path.join(SAMPLES, 'tsp'), os.path.join(d, 'tsp'))
        with open(os.path.join(d, 'tsp', 'builds-l.txt'), 'a') as f:
            f.write(LIST)
        for i, (_, _, s) in BUILDS.items():
            with open(os.path.join(d, 'tsp', f'builds-i-{i}.txt'), 'w') as f:
                f.write(f'Exit status: {s}\nCommand: x\nSlots required: 1\n' + START)
        bin_ = os.path.join(d, 'bin')
        os.makedirs(bin_)
        with open(os.path.join(bin_, 'tsp'), 'w') as f:
            f.write('#!/bin/sh\nq=$(basename "$TS_SOCKET" .sock); s=$BOSUN_TEST_SAMPLES/tsp\n'
                    'case $1 in -l) cat "$s/$q-l.txt" ;; -i) cat "$s/$q-i-$2.txt" 2>/dev/null ;; '
                    '-S) [ $# = 1 ] && cat "$s/$q-S.txt" ;; esac\n')
        os.chmod(os.path.join(bin_, 'tsp'), 0o755)
        root = os.path.join(d, 'root')
        shutil.copytree(os.path.join(SAMPLES, 'watch'), os.path.join(root, 'watch'))
        helpers.add_log(helpers.db_of(root), STOPPED)   # the watcher's log is in the database (#187)
        env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': d, 'TZ': 'UTC', 'LC_ALL': 'C',
               'BOSUN_ROOT': root, 'BOSUN_WEB_DIR': WEB, 'BOSUN_TEST_SAMPLES': d, 'BOSUN_TEST_NOW': str(NOW),
               'BOSUN_CONFIG': os.path.join(d, 'config')}
        r = subprocess.run([os.path.join(REPO, 'bosun'), 'builds', 'done'], env=env, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        got = {int(x.split()[1]): x[14:24].rstrip() for x in r.stdout.splitlines()[1:]}
        self.assertEqual(got, {5: 'exit 0', 6: 'exit 2', 20: 'exit 101', 21: 'signal 9', 22: 'signal 9',
                               23: 'not run', 24: 'timed out', 25: 'stopped', 26: 'signal 15'})
        self.assertNotRegex(r.stdout, r'failed|done')
        r = subprocess.run([os.path.join(REPO, 'bosun'), 'builds'], env=env, capture_output=True, text=True, timeout=60)
        self.assertNotIn('exit 101', r.stdout)   # finished jobs only when asked, as before


if __name__ == '__main__':
    unittest.main()
