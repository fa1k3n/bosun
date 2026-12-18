"""A person's long-running jobs (#143, points 2 and 3): `bosun run --detach --label <label> [--pin] -- <command...>` starts
a job that runs until stopped, outside the work slots, as a transient systemd user service under the pool's memory cap;
the pool (a count per person, a count in all, a memory cap each) is IT's, in the resources settings. Each start and each
pin or unpin is a record, written once; what runs now is worked out from the process table each time, never kept.
systemd-run, systemctl, task-spooler, tmux and hostname are stand-ins that write what they were asked to a file; the
process table is a folder of the tests' own, whose processes name their cgroup. Nothing real is started or stopped."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import helpers
from helpers import NOW, REPO, SAMPLES, WEB
import longjobs
import resources as res
from test_bosun import FAKES as BOSUN_FAKES
from test_outside import fake_proc

BOSUN = os.path.join(REPO, 'bosun')
T = NOW - 3600
SLICE = '0::/user.slice/user-1000.slice/user@1000.service/app.slice/'
FAKES = {**BOSUN_FAKES,
         'systemd-run': '#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done > "$BOSUN_ROOT/systemd-run.args"\n'
                        'exit "${BOSUN_TEST_RUN_FAIL:-0}"\n',
         'systemctl': '#!/bin/sh\necho "$*" >> "$BOSUN_ROOT/systemctl.log"\nexit 0\n',
         'hostname': '#!/bin/sh\necho nuc\n'}


def table(units):
    """A process table: init, and for each (unit, pid, rss MiB, cpu seconds) a process in that unit's cgroup; a unit of
    None is a process of no unit of Bosun's."""
    procs = [(1, 0, ['/usr/lib/systemd/systemd'], 'S', NOW - 86400, 10, None, 1)]
    cg = {1: '0::/init.scope'}
    for unit, pid, rss, cpu in units:
        procs.append((pid, 1, ['/usr/bin/sleep', 'infinity'], 'S', T, rss, None, cpu))
        cg[pid] = SLICE + (f'{unit}.service' if unit else 'vte-spawn-1.scope')
    d = fake_proc(procs)
    for pid, text in cg.items():
        with open(os.path.join(d, str(pid), 'cgroup'), 'w') as f:
            f.write(text + '\n')
    return d


class Module(unittest.TestCase):
    """The rules, in web/longjobs.py: the unit's name, the records, what runs now, and the pool's refusals."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='bosun-long-')
        self.procs = []

    def tearDown(self):
        shutil.rmtree(self.root)
        for d in self.procs:
            shutil.rmtree(d)

    def proc(self, units):
        d = table(units)
        self.procs.append(d)
        return d

    def test_its_unit_is_bosuns_from_the_user_and_the_label(self):
        self.assertEqual(longjobs.unit('alice', 'mate'), 'bosun-long-alice:mate')
        self.assertEqual(longjobs.of_cgroup(SLICE + 'bosun-long-alice:mate.service\n'), ('alice', 'mate'))
        self.assertEqual(longjobs.of_cgroup(SLICE + 'bosun-long-a-b:c.d-e.service'), ('a-b', 'c.d-e'))
        self.assertIsNone(longjobs.of_cgroup(SLICE + 'vte-spawn-1.scope'))
        self.assertIsNone(longjobs.of_cgroup(''))

    def test_a_label_is_a_plain_word(self):
        for ok in ('mate', 'a_c-d', '-x', 'X9'):
            self.assertTrue(longjobs.label_ok(ok), ok)
        # no dot: a label ending in a unit's suffix (web.service) would make a unit systemd keeps as it is (#145 f1)
        for bad in ('', '.hidden', 'a b', 'a:b', 'a/b', 'é', 'a.b', 'web.service', 'x.timer'):
            self.assertFalse(longjobs.label_ok(bad), bad)

    def test_a_user_may_have_a_dot_where_a_label_may_not(self):
        # A person's name often has one (john.doe); only the label is kept from a unit's suffix (#145 f8).
        for ok in ('alice', 'john.doe', 'a_b-c.d', 'X9'):
            self.assertTrue(longjobs.user_ok(ok), ok)
        for bad in ('', '.hidden', 'a b', 'a:b', 'a/b', 'é', None):
            self.assertFalse(longjobs.user_ok(bad), bad)
        longjobs.record(self.root, 'start', 'john.doe', 'x', ns=1, command=['x'], cwd='/', backend='nuc', start=T)
        longjobs.record(self.root, 'pin', 'john.doe', 'x', ns=2)
        self.assertEqual([(r['kind'], r['user'], r['label']) for r in longjobs.records(self.root)],
                         [('start', 'john.doe', 'x'), ('pin', 'john.doe', 'x')])
        self.assertEqual(longjobs.records(self.root)[0]['unit'], 'bosun-long-john.doe:x')
        for user, label in (('john.doe', 'a.b'), ('.x', 'x'), ('a:b', 'x')):
            with self.assertRaises(ValueError):
                longjobs.record(self.root, 'start', user, label, command=['x'], cwd='/', backend='nuc', start=T)

    def test_a_job_is_its_newest_start_and_runs_where_its_unit_has_a_process(self):
        longjobs.record(self.root, 'start', 'alice', 'mate', ns=1, command=['old'], cwd='/a', backend='nuc', start=T - 99)
        longjobs.record(self.root, 'start', 'alice', 'mate', ns=2, command=['mate', 'watch'], cwd='/home/alice',
                        backend='nuc', start=T)
        longjobs.record(self.root, 'start', 'bob', 'feed', ns=3, command=['feed'], cwd='/home/bob', backend='nuc', start=T)
        procs = self.proc([('bosun-long-alice:mate', 10, 300, 40), ('bosun-long-alice:mate', 11, 200, 2),
                           (None, 12, 999, 9)])
        jobs = longjobs.jobs(longjobs.records(self.root), longjobs.running(procs))
        self.assertEqual([(j['user'], j['label'], j['running']) for j in jobs], [('alice', 'mate', True), ('bob', 'feed', False)])
        a = jobs[0]
        self.assertEqual((a['command'], a['cwd'], a['start'], a['backend'], a['unit']),
                         (['mate', 'watch'], '/home/alice', T, 'nuc', 'bosun-long-alice:mate'))
        self.assertEqual((a['rss'], a['cpu'], a['pids']), (500 * 2 ** 20, 42.0, [10, 11]))
        self.assertEqual((jobs[1]['rss'], jobs[1]['cpu'], jobs[1]['pids']), (None, None, []))

    def test_newest_pin_or_unpin_since_its_start_wins(self):
        longjobs.record(self.root, 'pin', 'alice', 'mate', ns=1)      # before its start: of an earlier run
        longjobs.record(self.root, 'start', 'alice', 'mate', ns=2, command=['m'], cwd='/', backend='nuc', start=T)
        j = lambda: longjobs.jobs(longjobs.records(self.root), {})[0]['pinned']   # noqa: E731
        self.assertFalse(j())
        longjobs.record(self.root, 'pin', 'alice', 'mate', ns=3)
        self.assertTrue(j())
        longjobs.record(self.root, 'unpin', 'alice', 'mate', ns=4)
        self.assertFalse(j())
        longjobs.record(self.root, 'pin', 'alice', 'mate', ns=5)
        self.assertTrue(j())

    def test_a_record_is_written_once(self):
        p = longjobs.record(self.root, 'pin', 'alice', 'mate', ns=7)
        with self.assertRaises(FileExistsError):
            longjobs.record(self.root, 'pin', 'alice', 'mate', ns=7)
        with open(p) as f:
            self.assertEqual(json.load(f)['kind'], 'pin')

    def test_the_pool_refuses_the_same_label_the_persons_count_and_the_count_in_all(self):
        conf = res.parse('long_per_person=2\nlong_total=3\n')
        for u, l in (('alice', 'mate'), ('bob', 'a'), ('bob', 'b')):
            longjobs.record(self.root, 'start', u, l, command=['x'], cwd='/', backend='nuc', start=T)
        procs = self.proc([('bosun-long-alice:mate', 10, 1, 1), ('bosun-long-bob:a', 11, 1, 1), ('bosun-long-bob:b', 12, 1, 1)])
        jobs = longjobs.jobs(longjobs.records(self.root), longjobs.running(procs))
        same = longjobs.refusal(jobs, 'alice', 'mate', conf)
        self.assertIn('alice already runs mate', same)
        self.assertIn('bosun stop l:mate', same)
        self.assertIn('long_total', longjobs.refusal(jobs, 'carol', 'x', conf))
        self.assertIn('mate · alice', longjobs.refusal(jobs, 'carol', 'x', conf))
        conf = res.parse('long_per_person=2\nlong_total=9\n')
        person = longjobs.refusal(jobs, 'bob', 'c', conf)
        self.assertIn('2 long-running jobs per person (long_per_person)', person)
        self.assertIn('bob runs 2: a, b', person)
        self.assertIsNone(longjobs.refusal(jobs, 'alice', 'other', conf))
        self.assertIsNone(longjobs.refusal(jobs, 'carol', 'mate', conf))   # a label is a person's own

    def test_a_job_not_running_counts_for_nothing(self):
        longjobs.record(self.root, 'start', 'alice', 'mate', command=['x'], cwd='/', backend='nuc', start=T)
        jobs = longjobs.jobs(longjobs.records(self.root), {})
        self.assertIsNone(longjobs.refusal(jobs, 'alice', 'mate', res.parse('')))


class Pool(unittest.TestCase):
    def test_the_pools_settings_and_their_defaults(self):
        c = res.parse('')
        self.assertEqual((c['long_per_person'], c['long_total'], c['long_memory_gb']), (1, 4, 2))
        self.assertIsNone(res.refusal('long_per_person', '0'))   # none at all: IT may close the pool
        self.assertIsNotNone(res.refusal('long_memory_gb', '0'))
        self.assertIsNotNone(res.refusal('long_total', '-1'))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix='bosun-long-')
        cls.bin = os.path.join(cls.dir, 'bin')
        os.makedirs(cls.bin)
        for name, text in FAKES.items():
            with open(os.path.join(cls.bin, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(cls.bin, name), 0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.root = tempfile.mkdtemp(dir=self.dir)
        shutil.copytree(os.path.join(SAMPLES, 'watch'), os.path.join(self.root, 'watch'))
        self.config = os.path.join(self.root, 'config')
        os.makedirs(self.config)
        self.cwd = os.path.join(self.root, 'work')
        os.makedirs(self.cwd)
        self.proc = table([])
        self.env = {'PATH': self.bin + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': self.root, 'TZ': 'UTC',
                    'LC_ALL': 'C', 'BOSUN_ROOT': self.root, 'BOSUN_WEB_DIR': WEB, 'BOSUN_TEST_SAMPLES': SAMPLES,
                    'BOSUN_TEST_NOW': str(NOW), 'BOSUN_CONFIG': self.config, 'BOSUN_PROC': self.proc,
                    'BOSUN_USER': 'alice'}

    def tearDown(self):
        shutil.rmtree(self.proc)

    def running(self, units):
        shutil.rmtree(self.proc)
        self.proc = self.env['BOSUN_PROC'] = table(units)

    def bosun(self, *args, env=None):
        return subprocess.run([BOSUN, *args], env={**self.env, **(env or {})}, capture_output=True, text=True,
                              timeout=60, cwd=self.cwd)

    def started(self):
        try:
            with open(os.path.join(self.root, 'systemd-run.args')) as f:
                return f.read().splitlines()
        except OSError:
            return None

    def stops(self):
        try:
            with open(os.path.join(self.root, 'systemctl.log')) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def jobs(self):
        return longjobs.jobs(longjobs.records(self.root), longjobs.running(self.proc))


class Start(Base):
    def test_it_runs_as_a_user_service_of_bosuns_under_the_pools_cap_in_the_callers_folder(self):
        r = self.bosun('run', '--detach', '--label', 'mate', '--', 'mate', 'watch', '--every', '5')
        self.assertEqual(r.returncode, 0, r.stderr)
        log = os.path.join(self.root, 'logs', 'bosun-long-alice:mate.log')
        self.assertEqual(r.stdout, f'started mate on nuc: bosun-long-alice:mate, its output in {log}\n')
        a = self.started()
        self.assertEqual(a[:2], ['--user', '--collect'])
        for want in ('--unit=bosun-long-alice:mate', 'MemoryMax=2G', 'MemorySwapMax=0', f'--working-directory={self.cwd}',
                     f'StandardOutput=append:{log}', f'StandardError=append:{log}', '--setenv=BOSUN_JOB=l:alice:mate'):
            self.assertIn(want, a)
        self.assertEqual(a[a.index('--'):], ['--', 'mate', 'watch', '--every', '5'])
        self.assertFalse(os.path.exists(os.path.join(self.root, 'queued')))   # no queue was asked to take it
        [j] = self.jobs()
        self.assertEqual((j['user'], j['label'], j['command'], j['cwd'], j['backend'], j['unit'], j['pinned']),
                         ('alice', 'mate', ['mate', 'watch', '--every', '5'], self.cwd, 'nuc', 'bosun-long-alice:mate', False))

    def test_the_cap_is_the_pools(self):
        with open(os.path.join(self.config, 'resources'), 'w') as f:
            f.write('long_memory_gb=5\n')
        self.assertEqual(self.bosun('run', '--detach', '--label', 'x', '--', 'sleep', '1').returncode, 0)
        self.assertIn('MemoryMax=5G', self.started())

    def test_pin_at_its_start_is_a_record_of_its_own(self):
        r = self.bosun('run', '--detach', '--pin', '--label', 'mate', '--', 'mate')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(', pinned', r.stdout)
        kinds = sorted(longjobs.records(self.root), key=lambda x: x['ns'])
        self.assertEqual([x['kind'] for x in kinds], ['start', 'pin'])
        self.assertTrue(self.jobs()[0]['pinned'])

    def test_on_and_needs_are_refused_with_detach(self):
        for opt in (('--on', 'nuc'), ('--needs', 'podman')):
            r = self.bosun('run', '--detach', *opt, '--label', 'x', '--', 'sleep', '1')
            self.assertEqual(r.returncode, 2, opt)
            self.assertIn('long-running jobs run on this host for now', r.stderr)
        self.assertIsNone(self.started())

    def test_a_label_and_a_command_are_needed_and_the_label_is_a_plain_word(self):
        for args in (('--detach', '--', 'x'), ('--detach', '--label', 'x'), ('--detach', '--label', '.x', '--', 'y'),
                     ('--detach', '--label', 'a:b', '--', 'y'),
                     ('--detach', '--label', 'web.service', '--', 'y'), ('--label', 'x', '--', 'y'), ('--pin', '--', 'y')):
            r = self.bosun('run', *args)
            self.assertEqual(r.returncode, 2, args)
        self.assertIsNone(self.started())

    def test_the_same_label_running_is_refused(self):
        self.bosun('run', '--detach', '--label', 'mate', '--', 'mate')
        os.remove(os.path.join(self.root, 'systemd-run.args'))
        self.running([('bosun-long-alice:mate', 10, 100, 1)])
        r = self.bosun('run', '--detach', '--label', 'mate', '--', 'mate')
        self.assertEqual(r.returncode, 1)
        self.assertIn('alice already runs mate', r.stderr)
        self.assertIsNone(self.started())

    def test_the_persons_count_is_refused_at_the_pools_limit(self):
        self.bosun('run', '--detach', '--label', 'one', '--', 'x')
        self.running([('bosun-long-alice:one', 10, 100, 1)])
        r = self.bosun('run', '--detach', '--label', 'two', '--', 'x')
        self.assertEqual(r.returncode, 1)
        self.assertIn('1 long-running job per person (long_per_person), and alice runs 1: one', r.stderr)
        # another person is not held by alice's
        self.assertEqual(self.bosun('run', '--detach', '--label', 'two', '--', 'x', env={'BOSUN_USER': 'bob'}).returncode, 0)

    def test_the_count_in_all_is_refused_at_the_pools_limit(self):
        with open(os.path.join(self.config, 'resources'), 'w') as f:
            f.write('long_total=2\n')
        for u in ('bob', 'carol'):
            self.bosun('run', '--detach', '--label', 'x', '--', 'x', env={'BOSUN_USER': u})
        self.running([('bosun-long-bob:x', 10, 1, 1), ('bosun-long-carol:x', 11, 1, 1)])
        r = self.bosun('run', '--detach', '--label', 'x', '--', 'x')
        self.assertEqual(r.returncode, 1)
        self.assertIn('2 long-running jobs in all (long_total), and 2 run: x · bob, x · carol', r.stderr)

    def test_a_start_waits_for_another_start_and_is_refused_when_it_holds_too_long(self):
        # The pool's check, the start and its record are one step (#145 f2): two at once cannot both pass the limit.
        os.makedirs(os.path.join(self.root, 'long', 'lock'))
        r = self.bosun('run', '--detach', '--label', 'x', '--', 'x', env={'BOSUN_LONG_LOCK_WAIT': '1'})
        self.assertEqual(r.returncode, 1)
        self.assertIn('another start', r.stderr)
        self.assertIsNone(self.started())
        os.rmdir(os.path.join(self.root, 'long', 'lock'))
        r = self.bosun('run', '--detach', '--label', 'x', '--', 'x')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'long', 'lock')))

    def test_a_unit_that_does_not_start_writes_no_record(self):
        r = self.bosun('run', '--detach', '--label', 'x', '--', 'x', env={'BOSUN_TEST_RUN_FAIL': '1'})
        self.assertEqual(r.returncode, 1)
        self.assertIn('did not start', r.stderr)
        self.assertEqual(longjobs.records(self.root), [])


class Stop(Base):
    def setUp(self):
        super().setUp()
        self.bosun('run', '--detach', '--label', 'mate', '--', 'mate')

    def test_stop_takes_the_callers_job_by_its_label(self):
        self.running([('bosun-long-alice:mate', 10, 100, 1)])
        r = self.bosun('stop', 'l:mate')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), ['--user stop bosun-long-alice:mate.service'])
        self.assertIn('stopped l:alice:mate', r.stdout)
        self.assertIn('mate: l:alice:mate stopped by the owner, from the command line',
                      '\n'.join(helpers.logged(helpers.db_of(self.root))))
        self.assertEqual(len(self.jobs()), 1)   # the record stays

    def test_stop_takes_another_persons_job_by_user_and_label(self):
        self.bosun('run', '--detach', '--label', 'feed', '--', 'feed', env={'BOSUN_USER': 'bob'})
        self.running([('bosun-long-bob:feed', 10, 100, 1)])
        self.assertEqual(self.bosun('stop', 'l:bob:feed').returncode, 0)
        self.assertEqual(self.stops(), ['--user stop bosun-long-bob:feed.service'])

    def test_a_job_not_running_or_unknown_is_refused(self):
        r = self.bosun('stop', 'l:mate')
        self.assertEqual(r.returncode, 1)
        self.assertIn('l:alice:mate is not running', r.stderr)
        r = self.bosun('stop', 'l:nothing')
        self.assertEqual(r.returncode, 1)
        self.assertIn('no long-running job nothing of alice', r.stderr)
        self.assertEqual(self.bosun('stop', 'l:.x').returncode, 2)
        self.assertEqual(self.stops(), [])


class DottedUser(Base):
    """A person whose name has a dot (#145 f8): their job is started, listed and stopped as anyone's."""

    def test_a_person_whose_name_has_a_dot_starts_lists_and_stops_their_job(self):
        me = {'BOSUN_USER': 'john.doe'}
        r = self.bosun('run', '--detach', '--label', 'feed', '--', 'feed', env=me)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, '')
        self.assertIn('--unit=bosun-long-john.doe:feed', self.started())
        self.running([('bosun-long-john.doe:feed', 10, 100, 1)])
        [j] = self.jobs()
        self.assertEqual((j['user'], j['label'], j['running']), ('john.doe', 'feed', True))
        self.assertRegex(self.bosun().stdout, r'\n  feed · john\.doe +running ')
        d = json.loads(self.bosun('queue', '--mine', '--format', 'json', env=me).stdout)
        self.assertEqual([(m['label'], m['user']) for m in d['long']], [('feed', 'john.doe')])
        r = self.bosun('stop', 'l:feed', env=me)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.bosun('stop', 'l:john.doe:feed').returncode, 0)
        self.assertEqual(self.stops(), ['--user stop bosun-long-john.doe:feed.service'] * 2)

    def test_a_user_starting_with_a_dot_is_refused_before_anything_runs(self):
        r = self.bosun('run', '--detach', '--label', 'feed', '--', 'feed', env={'BOSUN_USER': '.x'})
        self.assertEqual(r.returncode, 2)
        self.assertIn('not starting with a dot', r.stderr)
        self.assertIsNone(self.started())


class Listing(Base):
    def setUp(self):
        super().setUp()
        self.bosun('run', '--detach', '--pin', '--label', 'mate', '--', 'mate')
        self.bosun('run', '--detach', '--label', 'feed', '--', 'feed', env={'BOSUN_USER': 'bob'})
        self.running([('bosun-long-alice:mate', 10, 300, 125)])

    def test_bosun_lists_them_under_a_heading_of_their_own(self):
        r = self.bosun()
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout.split('\nlong-running jobs:\n', 1)
        self.assertEqual(len(out), 2, r.stdout)
        lines = out[1].split('\n\n')[0].splitlines()
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r'^  mate · alice +running +since \d\d:\d\d +on nuc +0.3 GiB +cpu 2m +pinned$')
        self.assertRegex(lines[1], r'^  feed · bob +not running +since \d\d:\d\d +on nuc$')

    def test_a_word_picks_among_them_and_a_filter_of_the_queues_leaves_them_out(self):
        self.assertNotIn('feed · bob', self.bosun('mate').stdout)
        self.assertIn('mate · alice', self.bosun('mate').stdout)
        self.assertNotIn('long-running jobs:', self.bosun('builds').stdout)
        self.assertNotIn('long-running jobs:', self.bosun('queued').stdout)

    def test_none_and_no_heading(self):
        shutil.rmtree(os.path.join(self.root, 'long'))
        self.assertNotIn('long-running jobs:', self.bosun().stdout)

    def test_queue_mine_has_the_callers_own(self):
        r = self.bosun('queue', '--mine', '--format', 'json')
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d['format'], 1)
        self.assertIn('jobs', d)
        [m] = d['long']
        self.assertEqual({k: m[k] for k in ('label', 'user', 'state', 'backend', 'unit', 'pinned', 'rss', 'cpu')},
                         {'label': 'mate', 'user': 'alice', 'state': 'running', 'backend': 'nuc',
                          'unit': 'bosun-long-alice:mate', 'pinned': True, 'rss': 300 * 2 ** 20, 'cpu': 125.0})
        self.assertIsInstance(m['since'], int)
        d = json.loads(self.bosun('queue', '--mine', '--format', 'json', env={'BOSUN_USER': 'bob'}).stdout)
        self.assertEqual([(m['label'], m['state'], m['rss']) for m in d['long']], [('feed', 'not running', None)])
        text = self.bosun('queue', '--mine').stdout
        self.assertIn('\nlong-running jobs:\n  mate · alice', text)


if __name__ == '__main__':
    unittest.main()
