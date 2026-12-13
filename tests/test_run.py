"""bosun run and bosun queue --mine (#128): an interactive job that waits for a session slot in the sessions queue and
then runs in the caller's terminal, and the caller's own jobs with their place. The queue is a real task-spooler, a
private server whose socket is under the test's own BOSUN_ROOT, killed after each test; tmux, gh, ssh and hostname are
stand-ins (hostname says nuc, so this machine's backend is nuc). The user is BOSUN_USER, which bosun takes in place of
`id -un` where it is set."""
import json
import os
import pty
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unittest

from helpers import NO_PROC, REPO, WEB

import runs  # noqa: E402  web/, on the path by helpers

BOSUN = os.path.join(REPO, 'bosun')
FAKES = {
    'tmux': '#!/bin/sh\necho "tmux $*" >> "$BOSUN_ROOT/acts"\nexit 1\n',
    'gh': '#!/bin/sh\nexit 1\n',
    'hostname': '#!/bin/sh\necho nuc\n',
    'ssh': '#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done > "$BOSUN_ROOT/ssh-args"\nexit 4\n',
}
WAIT = re.compile(r'^⏳ queued on (\S+): (\d+)(st|nd|rd|th) in line(, about (\d+) min)?$')


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix='bosun-run-')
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
        self.config = os.path.join(self.root, 'config')
        os.makedirs(self.config)
        with open(os.path.join(self.config, 'resources'), 'w') as f:
            f.write('builds_slots=1\nsessions_slots=1\nplans_slots=1\n')
        self.env = {'PATH': self.bin + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': self.root, 'TZ': 'UTC',
                    'LC_ALL': 'C.UTF-8', 'BOSUN_WEB_DIR': WEB, 'BOSUN_REPO': 'example/repo', 'BOSUN_BOT': 'the-bot',
                    'BOSUN_CONFIG': self.config, 'BOSUN_ROOT': self.root, 'BOSUN_PROC': NO_PROC,
                    'BOSUN_CHECKOUT': os.path.join(self.root, 'checkout'), 'BOSUN_REPORTS': os.path.join(self.root, 'r'),
                    'BOSUN_RUN_POLL': '0.2', 'BOSUN_POLL': '0.2', 'BOSUN_USER': 'alice'}
        self.tsp('-S', '1')   # the sessions queue's server, before bosun starts one: one slot
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
                p.wait()
        # task-spooler's server outlives -K while a job of it runs: each job is taken out or killed first, the waiting
        # ones before the running, so that none starts; a bosun started by a queue starts the queues it does not find,
        # so the sweep is made again until no socket is left
        for _ in range(5):
            socks = [q for q in ('sessions', 'plans', 'builds') if os.path.exists(os.path.join(self.root, f'{q}.sock'))]
            if not socks:
                break
            for q in socks:
                for _ in range(50):
                    left = {i: st for i, (st, _) in self.listing(q).items() if st in ('queued', 'running')}
                    if not left:
                        break
                    for i in sorted(left, key=lambda i: left[i] != 'queued'):
                        self.tsp('-r' if left[i] == 'queued' else '-k', str(i), queue=q)
                    time.sleep(0.1)
                self.tsp('-K', queue=q)
            time.sleep(0.2)
        for p in self.procs:
            for f in (p.stdout, p.stderr):
                if f:
                    f.close()

    def tsp(self, *args, queue='sessions'):
        r = subprocess.run(['tsp', *args], env={**os.environ, 'TS_SOCKET': os.path.join(self.root, f'{queue}.sock'),
                                                'TMPDIR': self.root}, capture_output=True, text=True, timeout=10)
        return r.stdout.strip()

    def listing(self, queue='sessions'):
        """A queue's jobs: {id: (state, the rest of its line)}."""
        out = {}
        for ln in self.tsp('-l', queue=queue).splitlines()[1:]:
            m = re.match(r'^(\d+)\s+(\w+)\s+(.*)$', ln)
            if m:
                out[int(m.group(1))] = (m.group(2), m.group(3))
        return out

    def block(self, label):
        """A job of the sessions queue that holds a slot, or waits for one, until it is killed."""
        return int(self.tsp('-L', label, 'sleep', '120'))

    def bosun(self, *args, env=None):
        return subprocess.run([BOSUN, *args], env={**self.env, **(env or {})}, capture_output=True, text=True,
                              timeout=60)

    def start(self, *args, env=None, stderr=None):
        """bosun run in the background, in a session of its own (a stop signals its process group), its standard error
        read as it comes."""
        p = subprocess.Popen([BOSUN, 'run', *args], env={**self.env, **(env or {})}, stdout=subprocess.PIPE,
                             stderr=stderr if stderr is not None else subprocess.PIPE, start_new_session=True)
        self.procs.append(p)
        p.err = []
        if stderr is None:
            def read():
                for line in iter(p.stderr.readline, b''):
                    p.err.append(line.decode('utf-8', 'replace').rstrip('\n'))
            p.reader = threading.Thread(target=read, daemon=True)
            p.reader.start()
        return p

    def until(self, what, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            v = what()
            if v:
                return v
            time.sleep(0.05)
        self.fail(f'not within {timeout}s')

    def mine(self, user='alice'):
        r = self.bosun('queue', '--mine', '--format', 'json', env={'BOSUN_USER': user})
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(len(lines), 1, r.stdout)
        d = json.loads(lines[0])
        self.assertEqual(d['format'], 1)
        return d['jobs']

    def script(self, body):
        p = os.path.join(self.root, 'cmd.sh')
        with open(p, 'w') as f:
            f.write('#!/bin/sh\n' + body)
        os.chmod(p, 0o755)
        return p


class Words(unittest.TestCase):
    def test_ordinals(self):
        self.assertEqual([runs.ordinal(n) for n in (1, 2, 3, 4, 10, 11, 12, 13, 14, 21, 22, 23, 101, 111, 112, 113)],
                         ['1st', '2nd', '3rd', '4th', '10th', '11th', '12th', '13th', '14th', '21st', '22nd', '23rd',
                          '101st', '111th', '112th', '113th'])

    def test_the_line_and_the_title(self):
        self.assertEqual(runs.wait_line('nuc', 2, 8), '⏳ queued on nuc: 2nd in line, about 8 min')
        self.assertEqual(runs.wait_line('nuc', 2, None), '⏳ queued on nuc: 2nd in line')
        self.assertEqual(runs.title('ring-clear', 2), 'ring-clear · queued #2')

    def test_a_queue_that_does_not_answer_is_asked_again(self):
        self.assertEqual(runs.status(['N 1796810400 1'], 3, ['defect']), 'unknown')
        self.assertEqual(runs.status(['N 1796810400 1', 'S ok'], 3, ['defect']), 'gone')

    def test_the_label_of_a_run_job(self):
        self.assertEqual(runs.of_label('run:alice:ring-clear'), ('alice', 'ring-clear'))
        self.assertIsNone(runs.of_label('issue-12'))
        self.assertIsNone(runs.of_label('ring-clear'))


class Usage(Base):
    def test_no_command_is_a_usage_error(self):
        for args in ((), ('--',), ('sleep', '1'), ('--on',), ('--on', 'nuc')):
            r = self.bosun('run', *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn('bosun run', r.stderr)
        self.assertEqual(self.listing(), {})

    def test_an_unknown_backend_is_refused(self):
        r = self.bosun('run', '--on', 'nowhere', '--', 'true')
        self.assertEqual(r.returncode, 2)
        self.assertIn('no backend nowhere', r.stderr)
        self.assertEqual(self.listing(), {})

    def test_a_word_the_backend_lacks_is_refused(self):
        with open(os.path.join(self.config, 'backends'), 'w') as f:
            f.write('nuc.host=local\nnuc.has=podman\n')
        r = self.bosun('run', '--needs', 'gpu', '--', 'true')
        self.assertEqual(r.returncode, 1)
        self.assertIn('nuc has no gpu', r.stderr)
        self.assertEqual(self.listing(), {})


class Run(Base):
    def test_it_waits_says_its_place_then_runs_with_its_job(self):
        a = self.block('issue-1')   # runs: the one slot is full
        b = self.block('issue-2')   # waits, before the run
        out = os.path.join(self.root, 'job')
        go = os.path.join(self.root, 'go')
        cmd = self.script(f'echo "$BOSUN_JOB" > {out}\nwhile [ ! -e {go} ]; do sleep 0.1; done\nsleep 1\nexit 3\n')
        p = self.start('--', cmd)
        first = self.until(lambda: [m for m in map(WAIT.match, p.err) if m])[0]
        self.assertEqual((first.group(1), first.group(2) + first.group(3)), ('nuc', '2nd'))
        self.assertIsNotNone(first.group(5), p.err)   # with an ETA, in minutes
        jobs = self.mine()
        self.assertEqual(len(jobs), 1, jobs)
        j = jobs[0]
        self.assertEqual({k: j[k] for k in ('label', 'queue', 'state', 'place', 'backend', 'user')},
                         {'label': 'cmd.sh', 'queue': 'sessions', 'state': 'queued', 'place': 2, 'backend': 'nuc',
                          'user': 'alice'})
        self.assertIsInstance(j['eta_min'], int)
        self.assertEqual(self.listing()[j['id']][0], 'queued')
        self.tsp('-r', str(b))   # the job before it leaves: it is next
        self.until(lambda: any(ln.startswith('⏳ queued on nuc: 1st in line') for ln in p.err))
        self.tsp('-k', str(a))   # the slot comes
        self.until(lambda: '▶ started on nuc' in p.err)
        self.until(lambda: os.path.exists(out))
        with open(out) as f:
            self.assertEqual(f.read().strip(), f's{j["id"]}')
        jobs = self.mine()
        self.assertEqual([(x['id'], x['state'], x['place'], x['backend'], x['eta_min']) for x in jobs],
                         [(j['id'], 'running', None, 'nuc', None)])
        open(go, 'w').close()
        self.assertEqual(p.wait(timeout=20), 3)
        p.reader.join(5)
        # not a terminal: no title, nothing kept in place, and a line only when its text changes
        self.assertFalse([ln for ln in p.err if '\x1b' in ln or '\r' in ln], p.err)
        self.assertFalse([x for x, y in zip(p.err, p.err[1:]) if x == y], p.err)
        # the slot is given back, and the job ends as its command did
        self.until(lambda: self.listing()[j['id']][0] == 'finished')
        self.assertEqual(self.listing()[j['id']][1].split()[1], '3')
        self.assertEqual(self.mine(), [])

    def test_another_users_job_counts_in_the_place_and_is_not_listed(self):
        self.block('issue-1')
        bob = self.start('--', 'sleep', '1', env={'BOSUN_USER': 'bob'})
        self.until(lambda: any(WAIT.match(ln) for ln in bob.err))
        me = self.start('--', 'wb', 'start', 'coder', 'ring-clear')
        self.until(lambda: any(ln.startswith('⏳ queued on nuc: 2nd in line') for ln in me.err))
        jobs = self.mine()
        self.assertEqual([(x['label'], x['place'], x['user']) for x in jobs], [('ring-clear', 2, 'alice')])
        self.assertEqual([(x['label'], x['place']) for x in self.mine('bob')], [('1', 1)])   # sleep 1: its last word
        r = self.bosun('queue', '--mine')
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [ln for ln in r.stdout.splitlines()[1:] if ln.strip()]
        self.assertEqual(len(rows), 1, r.stdout)
        self.assertRegex(rows[0], rf'^sessions\s+{jobs[0]["id"]}\s+queued\s+ring-clear\s+#2\s+nuc\b')

    def test_none_of_mine(self):
        self.assertEqual(self.mine(), [])
        r = self.bosun('queue', '--mine')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_interrupted_while_it_waits_it_leaves_the_queue(self):
        self.block('issue-1')
        for sig, code in ((signal.SIGINT, 130), (signal.SIGTERM, 143), (signal.SIGHUP, 129)):
            with self.subTest(sig=sig):
                p = self.start('--', 'true')
                self.until(lambda: any(WAIT.match(ln) for ln in p.err))
                ident = self.mine()[0]['id']
                os.kill(p.pid, sig)
                self.assertEqual(p.wait(timeout=10), code)
                self.assertNotIn(ident, self.listing())
                self.assertEqual(self.mine(), [])

    def test_the_slot_of_a_caller_that_died_is_given_back_at_once(self):
        a = self.block('issue-1')
        p = self.start('--', 'true')
        self.until(lambda: any(WAIT.match(ln) for ln in p.err))
        ident = self.mine()[0]['id']
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        self.tsp('-k', str(a))
        self.until(lambda: self.listing()[ident][0] == 'finished', timeout=5)
        self.assertFalse([f for f in os.listdir(os.path.join(self.root, 'run')) if f.endswith('.granted')])

    def test_on_a_terminal_the_line_is_kept_in_place_and_the_title_set(self):
        self.block('issue-1')
        master, slave = pty.openpty()
        p = self.start('--', 'wb', 'start', 'coder', 'ring-clear', stderr=slave)
        os.close(slave)
        got = b''
        end = time.time() + 20
        while time.time() < end and b'queued #1' not in got:
            try:
                got += os.read(master, 4096)
            except OSError:
                break
        os.close(master)
        text = got.decode('utf-8', 'replace')
        self.assertIn('\x1b]0;ring-clear · queued #1\x07', text)
        self.assertIn('\r\x1b[K⏳ queued on nuc: 1st in line', text)


class Backends(Base):
    def test_a_run_on_a_backend_over_ssh_runs_there_in_the_terminal(self):
        with open(os.path.join(self.config, 'backends'), 'w') as f:
            f.write('nuc.host=local\nlaptop.host=me@laptop\nlaptop.checkouts=/srv\n')
        t = int(time.time())
        d = os.path.join(self.root, 'backends', 'laptop')
        os.makedirs(d)
        with open(os.path.join(d, f'check-{t}.json'), 'w') as f:
            json.dump({'t': t, 'reachable': True, 'wb': 'wb 0.14.0', 'matches': True, 'os': 'fedora 45',
                       'found': ['claude'], 'load': 0.1, 'cores': 4}, f)
        p = self.start('--on', 'laptop', '--', 'wb', 'start', 'coder', "it's")
        self.assertEqual(p.wait(timeout=20), 4)   # the stand-in ssh's exit
        self.assertIn('▶ started on laptop', p.err)
        with open(os.path.join(self.root, 'ssh-args')) as f:
            args = f.read().splitlines()
        ident = [i for i, (st, rest) in self.listing().items() if 'run:alice:' in rest][0]
        self.assertEqual(args, ['-t', 'me@laptop',
                                f"cd /srv/watchbill && BOSUN_JOB=s{ident} exec wb start coder 'it'\\''s'"])


class Stop(Base):
    def test_stop_of_a_running_run_signals_its_command(self):
        cmd = self.script(f'trap "echo stopped > {self.root}/sig; exit 7" TERM\nwhile :; do sleep 0.1; done\n')
        p = self.start('--', cmd)
        self.until(lambda: '▶ started on nuc' in p.err)
        ident = self.mine()[0]['id']
        r = self.bosun('stop', f's{ident}')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('SIGTERM', r.stdout)
        self.assertNotEqual(p.wait(timeout=10), 0)
        self.until(lambda: os.path.exists(os.path.join(self.root, 'sig')))
        self.until(lambda: self.listing()[ident][0] == 'finished', timeout=5)
        acts = []
        if os.path.exists(os.path.join(self.root, 'acts')):
            with open(os.path.join(self.root, 'acts')) as f:
                acts = f.read().splitlines()
        self.assertFalse([a for a in acts if 'send-keys' in a or 'kill-window' in a], acts)

    def test_a_run_has_no_window_to_read_or_attach(self):
        self.block('issue-1')
        p = self.start('--', 'true')
        self.until(lambda: any(WAIT.match(ln) for ln in p.err))
        ident = self.mine()[0]['id']
        r = self.bosun('out', f's{ident}')
        self.assertEqual(r.returncode, 1)
        self.assertIn('no window', r.stderr)


if __name__ == '__main__':
    unittest.main()
