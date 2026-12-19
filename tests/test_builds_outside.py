"""The heavy builds that run on the host outside the builds queue (#153), whoever started them: found on a process table
of the tests' own by what each program is, counted in this machine's builds on the page and in bosun backend, and
respected where a build is placed. task-spooler is a stand-in; nothing real is asked, started or signalled."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from helpers import CONFIG, NO_PROC, NOW, WEB, on_samples, server
from test_backends import resolved
from test_outside import NODE, fake_proc
import backends as bk
import outside

T = NOW - 3600
BOSUN = '/home/user/.local/bin/bosun'


class What(unittest.TestCase):
    """What one command line is: judged by its program and its words, never by a shell's text."""
    def of(self, *argv):
        return outside.build_of(list(argv))

    def test_cargo_that_compiles(self):
        self.assertEqual(self.of('cargo', 'test', '--workspace'), ('cargo test', 'running tests'))
        self.assertEqual(self.of('/home/u/.cargo/bin/cargo', '+nightly', '--color', 'always', '-q', 'build'),
                         ('cargo build', 'building'))
        for sub in ('t', 'nextest', 'bench'):
            self.assertEqual(self.of('cargo', sub)[1], 'running tests', sub)
        for sub in ('b', 'check', 'clippy', 'run', 'doc', 'install', 'rustc'):
            self.assertEqual(self.of('cargo', sub)[1], 'building', sub)
        # cargo becomes the program of a subcommand that is not its own
        self.assertEqual(self.of('/home/u/.cargo/bin/cargo-nextest', 'nextest', 'run'), ('cargo nextest', 'running tests'))

    def test_cargo_that_does_not(self):
        for words in (['fmt'], ['metadata', '--format-version', '1'], ['--version'], ['tree'], [], ['+stable', '-V'],
                      ['add', 'test'], ['--config', 'build', 'fmt']):
            self.assertIsNone(self.of('cargo', *words), words)
        self.assertIsNone(self.of('cargo-fmt', 'fmt'))

    def test_rustc_that_compiles_and_one_that_is_only_asked(self):
        self.assertEqual(self.of('rustc', '--crate-name', 'x', 'src/lib.rs'), ('rustc', 'building'))
        for w in ('-vV', '--version', '--print=cfg'):
            self.assertIsNone(self.of('rustc', w), w)

    def test_containers(self):
        self.assertEqual(self.of('podman', 'run', '--rm', '-e', 'TOKEN=secret', 'img', 'cargo', 'test'),
                         ('podman run', 'running a container'))   # its words are not shown: they may hold a secret
        self.assertEqual(self.of('/usr/bin/docker', '--context', 'x', 'build', '.'), ('docker build', 'building a container'))
        self.assertEqual(self.of('docker', 'buildx', 'build', '.')[1], 'building a container')
        self.assertEqual(self.of('podman', 'container', 'run', 'img')[1], 'running a container')
        self.assertEqual(self.of('buildah', 'bud', '.')[1], 'building a container')
        for argv in (['podman', 'ps'], ['podman', 'exec', 'c', 'run'], ['docker', 'pull', 'build'], ['podman', 'images']):
            self.assertIsNone(self.of(*argv), argv)

    def test_packaging(self):
        self.assertEqual(self.of('/bin/bash', './packaging/rpm.sh', '0.14.0'), ('rpm.sh', 'packaging'))
        self.assertEqual(self.of('bash', '-eu', '-o', 'pipefail', 'rpm.sh'), ('rpm.sh', 'packaging'))
        self.assertEqual(self.of('./rpm.sh'), ('rpm.sh', 'packaging'))
        self.assertEqual(self.of('rpmbuild', '-ba', 'x.spec'), ('rpmbuild', 'packaging'))
        self.assertIsNone(self.of('rpmbuild', '--eval', '%{_topdir}'))

    def test_a_shells_text_is_no_build(self):
        for argv in (['bash', '-c', 'until ! pgrep -x cargo; do sleep 5; done; cargo test'], ['/bin/bash', '-lc', 'rpm.sh'],
                     ['/bin/sh', BOSUN, 'buildwait', 'x', 'cargo', 'test'], ['pgrep', '-x', 'cargo'],
                     ['vim', 'rpm.sh'], ['grep', '-r', 'cargo', 'test'], []):
            self.assertIsNone(self.of(*argv), argv)


# a session's own cargo test, a cargo the queue runs, a container with its monitor, and a build under neither
HOST = [
    (1, 0, ['/usr/lib/systemd/systemd'], 'S', NOW - 86400, 10, None, 1),
    (600, 1, ['tmux'], 'S', T, 8, None, 0),
    (610, 600, ['-bash'], 'S', T, 2, 4, 0),
    (611, 610, ['claude', '--model', 'opus'], 'S', T, 900, 4, 30),
    (612, 611, ['bash', '-c', 'cargo test'], 'S', NOW - 300, 4, None, 0),
    (613, 612, ['cargo', 'test'], 'S', NOW - 299, 90, None, 9),
    (614, 613, ['rustc', '--crate-name', 'a', 'src/lib.rs'], 'R', NOW - 9, 900, None, 9),
    (615, 613, ['rustc', '--crate-name', 'b', 'src/lib.rs'], 'R', NOW - 8, 900, None, 8),
    # the queue's build b7 (tsp -p 701)
    (700, 1, ['tsp'], 'S', T, 2, None, 0),
    (701, 700, ['/bin/sh', BOSUN, 'run-build', 'cargo', 'build'], 'S', NOW - 200, 2, None, 0),
    (702, 701, ['cargo', 'build'], 'S', NOW - 199, 90, None, 9),
    (703, 702, ['rustc', 'x.rs'], 'R', NOW - 100, 900, None, 9),
    # a container run in the foreground: its client, its client's second self, and under its monitor what it runs
    (800, 1, ['-bash'], 'S', T, 2, 7, 0),
    (801, 800, ['podman', 'run', '--rm', 'img', 'cargo', 'test'], 'S', NOW - 500, 40, 7, 0),
    (802, 801, ['podman', 'run', '--rm', 'img', 'cargo', 'test'], 'S', NOW - 499, 40, 7, 0),
    (810, 1, ['/usr/bin/conmon', '-c', 'abc'], 'S', NOW - 498, 2, None, 0),
    (811, 810, ['cargo', 'test'], 'S', NOW - 497, 90, None, 9),
    (820, 1, ['/usr/bin/containerd-shim-runc-v2', '-id', 'd'], 'S', NOW - 498, 2, None, 0),
    (821, 820, ['rustc', 'y.rs'], 'S', NOW - 497, 90, None, 9),
    # an alias of cargo's, known by the rustc under it: one build
    (900, 1, ['cargo', 'xtask'], 'S', NOW - 50, 40, 8, 0),
    (901, 900, ['rustc', 'p.rs'], 'R', NOW - 40, 90, 8, 9),
    (902, 900, ['rustc', 'q.rs'], 'R', NOW - 39, 90, 8, 9),
    (903, 1, [], 'Z', NOW - 39, 0, None, 0),
]


class Found(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc(HOST)
        cls.procs = outside.read(cls.proc)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_one_a_tree_whoever_started_it_but_the_queues_and_a_containers(self):
        self.assertEqual(outside.builds(self.procs, {701}), [
            {'pid': 801, 'cmd': 'podman run', 'doing': 'running a container', 'start': NOW - 500},
            {'pid': 613, 'cmd': 'cargo test', 'doing': 'running tests', 'start': NOW - 299},
            {'pid': 900, 'cmd': 'cargo', 'doing': 'building', 'start': NOW - 50}])

    def of(self, *tree):
        proc = fake_proc([(1, 0, ['systemd'], 'S', T, 1, None, 0)] + [(pid, up, argv, 'S', T + pid, 1, None, 0) for pid, up, argv in tree])
        self.addCleanup(shutil.rmtree, proc)
        return [(b['pid'], b['cmd']) for b in outside.builds(outside.read(proc), {700})]

    def test_what_a_daemon_or_a_runtime_runs_counts_by_its_client_alone(self):
        for up in (['/usr/bin/dockerd'], ['/usr/bin/containerd'], ['buildkitd'], ['runc', 'run', 'x'], ['/usr/bin/crun', 'run', 'x'],
                   ['conmon', '-c', 'x'], ['containerd-shim-runc-v2']):
            self.assertEqual(self.of((10, 1, ['docker', 'build', '.']), (20, 1, up), (21, 20, ['/bin/sh', '-c', 'cargo build']),
                                     (22, 21, ['cargo', 'build']), (23, 22, ['rustc', 'x.rs'])), [(10, 'docker build')], up)
        # podman has no daemon: the step of its build runs under the client
        self.assertEqual(self.of((10, 1, ['podman', 'build', '.']), (11, 10, ['crun', 'run', 'x']), (12, 11, ['cargo', 'build'])),
                         [(10, 'podman build')])

    def test_the_rustcs_of_an_sccache_server_are_the_cargos(self):
        server_ = [(30, 1, ['/usr/bin/sccache']), *((31 + i, 30, ['rustc', f'{i}.rs']) for i in range(4))]
        self.assertEqual(self.of((10, 1, ['cargo', 'build']), (11, 10, ['sccache', 'rustc', '0.rs']), *server_), [(10, 'cargo build')])
        # the queue's own build, whose rustcs the server runs, is none outside
        self.assertEqual(self.of((700, 1, ['sh', 'bosun', 'run-build']), (701, 700, ['cargo', 'build']), *server_), [])

    def test_a_name_cut_within_a_letter_does_not_end_the_reading(self):
        proc = fake_proc(CARGO)
        self.addCleanup(shutil.rmtree, proc)
        p = os.path.join(proc, '613', 'stat')
        with open(p, 'rb') as f:
            raw = f.read()
        with open(p, 'wb') as f:
            f.write(raw.replace(b'(cargo x)', b'(a-name-of-ten\xc3)'))   # 15 bytes, the last half of an ö
        self.assertEqual([b['pid'] for b in outside.builds(outside.read(proc))], [613])

    def test_the_queues_is_known_by_its_jobs_pid_and_never_by_init(self):
        self.assertIn(702, [b['pid'] for b in outside.builds(self.procs, set())])
        self.assertIn(613, [b['pid'] for b in outside.builds(self.procs, {1, 701})])

    def test_only_the_builds_queues_pids_are_asked(self):
        asked = []

        def tsp(q, *args):
            asked.append(q)
            return ('ID   State\n7    running    /o                         [issue-11/suite]x\n' if args == ('-l',) else '701\n')
        self.assertEqual([b['pid'] for b in outside.builds_now(self.proc, tsp)], [801, 613, 900])
        self.assertEqual(set(asked), {'builds'})

    def test_a_table_that_cannot_be_read_has_none(self):
        self.assertEqual(outside.builds_now('/nonexistent/proc', lambda *a: None), [])


CARGO = [(1, 0, ['systemd'], 'S', T, 1, None, 0), (613, 1, ['cargo', 'test'], 'S', NOW - 299, 90, None, 9)]
FILE = 'nuc.host=local\nnuc.sessions=2\nnuc.builds=2\nlaptop.host=me@laptop\nlaptop.builds=1\n'


class Page(unittest.TestCase):
    """One cargo test a session started itself, beside no build of the queue: builds 1/2."""
    def collect(self, file=None, queue=True, root=None, ask=None):
        proc, back = fake_proc(CARGO), on_samples()
        server.BACKENDS_ROOT = root or server.BACKENDS_ROOT
        p = os.path.join(CONFIG, 'backends')
        if file:
            with open(p, 'w') as f:
                f.write(file)
        tsp = server.tsp
        try:
            server.PROC = proc
            server.tsp = lambda q, *a: ('2\n' if a == ('-S',) and q == 'builds' else
                                        'ID   State\n' if a == ('-l',) and q == 'builds' and not queue else tsp(q, *a))
            with mock.patch('time.time', return_value=NOW):
                return ask() if ask else server.collect()
        finally:
            back()
            shutil.rmtree(proc)
            if file:
                os.remove(p)

    def test_the_slots_the_backend_and_the_resource(self):
        s = self.collect(queue=False)
        self.assertEqual(s['slots']['builds'], {'used': 1, 'total': 2})
        ref = {'key': 'outside/613', 'queue': 'outside', 'id': 613, 'label': 'cargo test', 'icons': [], 'state': 'running'}
        b = s['backends'][0]['builds']
        self.assertEqual((b['used'], b['outside']), (1, [ref]))
        r = next(r for r in s['resources'] if r['name'] == 'builds')
        self.assertEqual((r['holders'], r['outside'], r['room']), ([], [ref], 1))
        self.assertEqual(s['outside'], [])   # no session
        self.assertEqual(s['slots']['sessions']['outside'], 0)

    def test_beside_a_build_of_the_queue(self):
        self.assertEqual(self.collect()['slots']['builds'], {'used': 2, 'total': 2})

    def held(self):
        """A root where b7 waits for room, with a record of where an earlier b7 was placed."""
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        for p, text in (('logs/.b7.waiting', '-\n'), ('backends/placed/b7.1700000000', 'laptop\n')):
            os.makedirs(os.path.join(root, os.path.dirname(p)), exist_ok=True)
            with open(os.path.join(root, p), 'w') as f:
                f.write(text)
        return root

    def test_a_build_held_for_room_waits_in_queued_and_takes_no_slot(self):
        for file in (None, FILE):
            s = self.collect(file, root=self.held())
            self.assertEqual(s['slots']['builds'], {'used': 1, 'total': 2})   # the one outside
            self.assertNotIn(('builds', 7), [(j['queue'], j['id']) for j in s['running']])
            j = next(j for j in s['queued'] if (j['queue'], j['id']) == ('builds', 7))
            self.assertIs(j['waiting'], True)
            self.assertIsNotNone(j['enqueued'])
            self.assertEqual([b['builds']['used'] for b in s['backends']], [1, 0][:len(s['backends'])])
            self.assertNotIn('builds/7', json.dumps([b['jobs'] for b in s['backends']]))
            r = next(r for r in s['resources'] if r['name'] == 'builds')
            self.assertEqual(([h['key'] for h in r['holders']], [w['key'] for w in r['waiters']]), ([], ['builds/7']))
            self.assertNotIn('builds/7', [h['key'] for r in s['resources'] for h in r.get('holders', [])])

    def test_its_pane_says_it_waits(self):
        d = self.collect(root=self.held(), ask=lambda: server.detail('builds', 7))
        self.assertEqual((d['state'], d['start']), ('queued', None))
        self.assertEqual(self.collect(ask=lambda: server.detail('builds', 7))['state'], 'running')

    def test_with_more_backends_it_is_this_machines(self):
        s = self.collect(FILE, queue=False)
        by = {b['name']: b['builds'] for b in s['backends']}
        self.assertEqual((by['nuc']['used'], by['laptop']), (1, {'slots': 1, 'used': 0}))


class Choose(unittest.TestCase):
    """Where a build goes beside builds outside the queue."""
    def choose(self, outs, running=('b8',), me='b8', kind='b', on=None, text=FILE):
        b, why = bk.choose(kind, me, on, [], resolved(text), {'laptop': {
            't': NOW, 'reachable': True, 'matches': True}}, {}, list(running), outs)
        return (b['name'] if b else None), why

    def test_they_take_this_machines_slots(self):
        self.assertEqual(self.choose(1), ('nuc', None))
        self.assertEqual(self.choose(1, ['b7', 'b8']), ('laptop', None))
        self.assertEqual(self.choose(2), ('laptop', None))

    def test_why_it_waits(self):
        self.assertEqual(self.choose(1, ['b7', 'b8'], on='nuc'),
                         (None, 'nuc is full: 2 of 2 build slots in use, 1 by a build outside the queue'))
        self.assertEqual(self.choose(2, on='nuc'),
                         (None, 'nuc is full: 2 of 2 build slots in use, 2 by builds outside the queue'))

    def test_a_session_and_another_machine_are_not_held_by_them(self):
        self.assertEqual(self.choose(5, ['s52'], 's52', 's'), ('nuc', None))
        self.assertEqual(self.choose(5, on='laptop'), ('laptop', None))


class Place(unittest.TestCase):
    """backends.py place and list, as bosun runs them."""
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.proc = fake_proc(CARGO)
        self.addCleanup(shutil.rmtree, self.proc)
        self.write('resources', 'builds_slots=2\nsessions_slots=2\nplans_slots=1\n')

    def write(self, name, text):
        p = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w') as f:
            f.write(text)

    def run_it(self, *args, running='', proc=None):
        r = subprocess.run([sys.executable, os.path.join(WEB, 'backends.py'), *args], capture_output=True, text=True, timeout=60,
                           env={**os.environ, 'BOSUN_CONFIG': self.dir, 'BOSUN_ROOT': os.path.join(self.dir, 'root'), 'BOSUN_RUNNING': running,
                                'BOSUN_PROC': proc or self.proc})
        self.assertEqual(r.stderr, '')
        return r.returncode, r.stdout.strip()

    def test_with_no_file_it_waits_where_the_slots_are_full_with_them(self):
        self.assertEqual(self.run_it('place', 'b8', '-', '-', running='b8')[0], 0)
        self.assertEqual(self.run_it('place', 'b8', '-', 'podman', running='b7 b8'),
                         (1, 'no backend has a free build slot, 1 taken by a build outside the queue'))

    def test_with_no_file_and_none_outside_it_starts_at_once_as_before(self):
        self.assertEqual(self.run_it('place', 'b9', '-', '-', running='b7 b8 b9', proc=NO_PROC)[0], 0)
        self.assertEqual(self.run_it('place', 'b9', '-', '-', running='b7 b8 b9', proc='/nonexistent')[0], 0)

    def test_with_a_file(self):
        self.write('backends', 'nuc.host=local\nnuc.builds=1\n')
        self.assertEqual(self.run_it('place', 'b8', '-', '-', running='b8'), (1, 'no backend has a free build slot, 1 taken by a build outside the queue'))
        self.assertEqual(self.run_it('place', 'b8', '-', '-', running='b8', proc=NO_PROC)[0], 0)

    def test_two_that_wait_do_not_hold_each_other(self):
        # b8 and b9 both have a slot of task-spooler's and wait for room; one outside build left: b8 goes, b9 waits on
        for file in (None, 'nuc.host=local\nnuc.builds=2\n'):
            if file:
                self.write('backends', file)
            for i in '89':
                self.write(f'root/logs/.b{i}.waiting', '-\n')
                self.write(f'root/logs/.b{i}.start', '')   # an earlier build of the id, stopped, left these
                self.write(f'root/backends/placed/b{i}.1700000000', 'nuc\n')
            self.assertEqual(self.run_it('place', 'b9', '-', '-', running='b8 b9')[0], 1, file)
            self.assertEqual(self.run_it('place', 'b8', '-', '-', running='b8 b9')[0], 0, file)
            os.remove(os.path.join(self.dir, 'root/logs/.b9.waiting'))   # but b9 started, moved before b8
            self.assertEqual(self.run_it('place', 'b8', '-', '-', running='b8 b9')[0], 1, file)

    def test_one_that_waits_for_another_machine_holds_none_here(self):
        self.write('backends', 'nuc.host=local\nnuc.builds=2\nlaptop.host=me@laptop\nlaptop.builds=1\n')
        self.write('root/logs/.b8.waiting', 'laptop\n')
        self.write('root/backends/placed/b8.1700000000', 'nuc\n')
        self.assertEqual(self.run_it('place', 'b9', '-', '-', running='b8 b9')[0], 0)

    def test_one_that_waits_is_placed_nowhere(self):
        self.write('backends', 'nuc.host=local\nnuc.builds=2\nlaptop.host=me@laptop\nlaptop.builds=1\n')
        self.write('root/backends/placed/b9.1700000000', 'laptop\n')
        self.assertEqual(self.run_it('where', 'b9'), (0, 'laptop me@laptop'))
        self.write('root/logs/.b9.waiting', '-\n')
        self.assertEqual(self.run_it('where', 'b9'), (0, ''))
        rows = self.run_it('list', running='b8 b9')[1].splitlines()
        self.assertIn(' 2/2 ', rows[1] + ' ')   # b8 and the one outside
        self.assertIn(' 0/1 ', rows[2] + ' ')

    def test_the_listing_counts_them(self):
        self.assertIn(' 1/2 ', self.run_it('list')[1].splitlines()[1] + ' ')

    def test_a_fault_in_the_table_holds_no_queue(self):
        err = io.StringIO()
        with mock.patch.object(outside, 'builds_now', side_effect=ValueError('broken')), contextlib.redirect_stderr(err):
            self.assertEqual(bk.outside_builds(), [])
        self.assertIn('ValueError: broken', err.getvalue())


@unittest.skipUnless(NODE, 'node is not installed')
class Script(unittest.TestCase):
    """The page's counts and boxes."""
    @classmethod
    def setUpClass(cls):
        from test_motion import const, function, read
        cls.js = js = read('app.js')
        cls.function = staticmethod(function)
        cls.lib = '\n'.join(['const badge = () => "", at = () => "", icons = () => "";', const(js, 'esc'), const(js, 'QUEUE'), const(js, 'OUTSIDE'),
                             const(js, 'ID'), const(js, 'BACKEND_TONE'), const(js, 'fmtNum'), *(function(js, n) for n in (
                                 'resLine', 'slotsOf', 'backendPanel', 'backendState', 'slotBoxes', 'freeSlots', 'outsideBox',
                                 'outsideTitle', 'outsideState')),
                             'let detailKey = null; const now = () => 0, state = { running: [], outside: [] };'])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    REF = {'key': 'outside/613', 'queue': 'outside', 'id': 613, 'label': 'cargo test', 'icons': [], 'state': 'running'}

    def test_the_builds_line_counts_them(self):
        r = {'name': 'builds', 'kind': 'slots', 'capacity': 2, 'holders': [], 'outside': [self.REF], 'room': 1}
        self.assertEqual(self.run_js(f'resLine({json.dumps(r)})'), '1/2')
        # a session outside is said beside the sessions, as before
        self.assertIn('+1 outside', self.run_js(f'resLine({json.dumps({**r, "name": "sessions"})})'))

    def test_a_taken_box_and_one_free(self):
        r = {'name': 'builds', 'capacity': 2, 'outside': [self.REF], 'room': 1}
        html = self.run_js(f'slotBoxes({json.dumps(r)})')
        self.assertEqual((html.count('>free<'), html.count('data-key="outside/613"'), html.count('outside · cargo test')), (1, 1, 1))

    def test_a_backends_boxes(self):
        b = {'name': 'nuc', 'state': 'online', 'check': None, 'sessions': {'slots': 0, 'used': 0},
             'builds': {'slots': 2, 'used': 1, 'outside': [self.REF]}}
        html = self.run_js(f'backendPanel({json.dumps(b)})')
        self.assertIn('builds 1/2', html)
        self.assertEqual((html.count('>free<'), html.count('outside · cargo test')), (1, 1))
        self.assertEqual(self.run_js(f'slotsOf({json.dumps(b)}, "builds", []).map((j) => j && j.label)'), ['cargo test', None])
        self.assertIn('OUTSIDE', self.function(self.js, 'backendCard'))

    def test_the_resources_pane_says_what_they_are(self):
        # the facts of what runs outside a slots box are slotsOutsideFacts, which resourceBody adds (f7 of #183)
        self.assertIn('slotsOutsideFacts(r, ', self.function(self.js, 'resourceBody'))
        self.assertIn('the builds queue did not start', self.function(self.js, 'slotsOutsideFacts'))


if __name__ == '__main__':
    unittest.main()
