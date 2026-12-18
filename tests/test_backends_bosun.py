"""Backends in bosun (#126): bosun backend and its words, the options of a session and a build, where run-session and
run-build place a job and how they run it on a backend reached over ssh, bosun stop and attach of a job placed there, and
the watcher's checks and slots. task-spooler, tmux, ssh, wb and gh are stand-ins that write what they were asked to a
file; ssh answers as a host awake or asleep (exit 255), from the test's own files; no host is reached."""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timezone

import helpers
from helpers import NO_PROC, NOW, REPO, SAMPLES, WEB
from test_outside import fake_proc

BOSUN = os.path.join(REPO, 'bosun')
FAKES = {
    'tsp': '''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock); s=${BOSUN_TEST_TSP:-$BOSUN_TEST_SAMPLES/tsp}
case $1 in
  -l) cat "$s/$q-l.txt" 2>/dev/null || echo 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]' ;;
  -i) cat "$s/$q-i-$2.txt" 2>/dev/null ;;
  -S) [ $# = 1 ] && { cat "$s/$q-S.txt" 2>/dev/null || echo 2; } ;;
  -L) shift 2; printf '%s\\n' "$@" > "$BOSUN_ROOT/queued"; echo 9 ;;
  -p) [ "$q $2" = "${BOSUN_TEST_ME:-}" ] && echo "$BOSUN_TEST_PID" || echo 1 ;;
  -k|-r) echo "tsp $q $*" >> "$BOSUN_ROOT/acts" ;;
  *) ;;
esac
''',
    'tmux': '''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
case $1 in new-window) echo @3 ;; display-message) echo bash ;; capture-pane) echo "a window" ;; esac
''',
    'ssh': '''#!/bin/sh
printf 'ssh %s\\n' "$*" | head -n 1 >> "$BOSUN_ROOT/acts"
while :; do case $1 in -o) shift 2 ;; -t) shift ;; *) break ;; esac; done
h=$1; shift; c="$*"
[ "$(cat "$BOSUN_TEST_HOSTS/$h" 2>/dev/null)" = awake ] || { echo "ssh: connect to host ${h#*@} port 22: No route to host" >&2; exit 255; }
case $c in
  *bosun-check*) printf '%s\\n' "$c" > "$BOSUN_ROOT/check-script"; cat "$BOSUN_TEST_HOSTS/$h.check" ;;
  "cat > "*) cat > "$BOSUN_ROOT/copied" ;;
  *new-window*) echo "@7 4242 4000" ;;   # the window, its pane's pid and the server's
  *4242/cgroup*) echo tmux-spawn-1.scope ;;   # the pane's scope, which ends well: the journal has nothing of it
  *4000/cgroup*|*journalctl*) ;;
  *"list-windows -a"*) [ -e "$BOSUN_ROOT/gone" ] || { : > "$BOSUN_ROOT/gone"; echo "4000 @7"; } ;;
  *display-message*) echo bash ;;
  *"stat -c %Y"*) sh -c "$c" ;;
  *) echo "on $h: $c" ;;
esac
''',
    'wb': '#!/bin/sh\ncase $1 in --version) echo "wb 0.14.0" ;; check) exit 0 ;; esac\n',
    'hostname': '#!/bin/sh\necho buildhost\n',
    'systemd-run': '#!/bin/sh\nexit 0\n',
    'gh': '#!/bin/sh\ncase "$1 $2" in "auth token") echo bot-token ;; esac\nexit "${BOSUN_TEST_GH:-1}"\n',
    'git': '#!/bin/sh\nexit 1\n',
}
AWAKE = 'checked=1\nwb=wb 0.14.0\nwb_check=0\nos=fedora 45\nfound= podman claude\nload=0.20\ncores=4\n'
SSH = 'ssh -o BatchMode=yes -o ConnectTimeout=5'


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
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
        self.hosts = os.path.join(self.root, 'hosts')
        self.checkout = os.path.join(self.root, 'checkout')
        for d in (self.config, self.hosts, self.checkout):
            os.makedirs(d)
        shutil.copytree(os.path.join(SAMPLES, 'watch'), os.path.join(self.root, 'watch'))
        # this machine's slots set by hand, so that they do not hang on the memory of the machine the tests run on
        self.write(os.path.join(self.config, 'resources'), 'builds_slots=1\nsessions_slots=2\nplans_slots=1\n')
        self.env = {'PATH': self.bin + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': self.root, 'TZ': 'UTC',
                    'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_TEST_SAMPLES': SAMPLES, 'BOSUN_REPO': 'example/repo',
                    'BOSUN_BOT': 'the-bot', 'BOSUN_CONFIG': self.config, 'BOSUN_ROOT': self.root, 'BOSUN_PROC': NO_PROC,
                    'BOSUN_TEST_HOSTS': self.hosts, 'BOSUN_CHECKOUT': self.checkout,
                    'BOSUN_REPORTS': os.path.join(self.root, 'reports'), 'BOSUN_POLL': '0'}
        helpers.opened(self.env)   # the samples' records and log read into its database (#187) before the test

    @staticmethod
    def write(p, text):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w') as f:
            f.write(text)

    def backends(self, text):
        self.write(os.path.join(self.config, 'backends'), text)

    def host(self, h, state='awake', check=AWAKE):
        self.write(os.path.join(self.hosts, h), state + '\n')
        self.write(os.path.join(self.hosts, h + '.check'), check)

    def checked(self, name, t=None, **rec):
        t = t or int(datetime.now(timezone.utc).timestamp())
        r = {'t': t, 'reachable': True, 'wb': 'wb 0.14.0', 'matches': True, 'os': 'fedora 45',
             'found': ['podman', 'claude'], 'load': 0.2, 'cores': 4, **rec}
        self.write(os.path.join(self.root, 'backends', name, f'check-{t}.json'), json.dumps(r))

    def placed(self, job, name):
        self.write(os.path.join(self.root, 'backends', 'placed', f'{job}.{NOW}'), name + '\n')

    def bosun(self, *args, env=None, timeout=60, stdin=None):
        return subprocess.run([BOSUN, *args], env={**self.env, **(env or {})}, capture_output=True, text=True,
                              timeout=timeout, input=stdin)

    def acts(self):
        try:
            with open(os.path.join(self.root, 'acts')) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def logged(self):
        return helpers.logged(helpers.db_of(self.root))   # the watcher's log is in the database (#187)

    def file(self):
        with open(os.path.join(self.config, 'backends')) as f:
            return [ln for ln in f.read().splitlines() if ln and not ln.startswith('#')]


class Command(Base):
    def rows(self, r):
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        return [ln.split() for ln in r.stdout.splitlines()]

    def test_with_no_file_one_backend_this_machine(self):
        rows = self.rows(self.bosun('backend'))
        self.assertEqual(rows[0], ['NAME', 'REACHED', 'BY', 'STATE', 'SESSIONS', 'BUILDS', 'HAS'])
        # the samples' two running sessions and one running build are this machine's
        self.assertEqual(rows[1:], [['buildhost', 'this', 'machine', 'unchecked', '2/2', '1/1']])
        self.assertFalse(os.path.exists(os.path.join(self.config, 'backends')))   # a read writes nothing

    def test_add_writes_this_machine_first_then_checks_the_new_one(self):
        self.host('me@laptop')
        r = self.bosun('backend', 'add', 'laptop', 'me@laptop')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], f'added backend laptop (me@laptop) to {self.config}/backends')
        self.assertIn('laptop: online, wb 0.14.0 matches the pin, fedora 45, has podman, claude', r.stdout)
        self.assertEqual(self.file(), ['buildhost.host=local', 'laptop.host=me@laptop', 'laptop.sessions=1',
                                       'laptop.builds=0', 'laptop.available=reachable', 'laptop.checkouts=/var/tmp'])
        self.assertTrue(any(a.startswith(f'{SSH} me@laptop') for a in self.acts()))
        self.assertEqual(len(os.listdir(os.path.join(self.root, 'backends', 'laptop'))), 1)   # its check's record
        self.assertEqual(self.bosun('backend', 'add', 'laptop', 'me@laptop').returncode, 1)
        for bad in (('add', 'Lap Top', 'me@laptop'), ('add', 'x', 'me@lap top'), ('add', 'x')):
            self.assertEqual(self.bosun('backend', *bad).returncode, 2, bad)

    def test_set_drain_and_their_refusals(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\n')
        r = self.bosun('backend', 'set', 'laptop', 'sessions=2', 'has=quiet,gpu')
        self.assertEqual((r.returncode, r.stdout), (0, f'set laptop sessions=2 has=quiet,gpu in {self.config}/backends\n'))
        self.assertEqual(self.file(), ['nuc.host=local', 'laptop.host=me@laptop', 'laptop.sessions=2', 'laptop.has=quiet,gpu'])
        for bad in (('laptop', 'colour=blue'), ('laptop', 'sessions=many'), ('laptop', 'available=sometimes'),
                    ('nowhere', 'sessions=1'), ('laptop',)):
            r = self.bosun('backend', 'set', *bad)
            self.assertEqual(r.returncode, 2, bad)
        r = self.bosun('backend', 'drain', 'laptop')
        self.assertEqual((r.returncode, r.stdout.splitlines()[0]),
                         (0, f'drained laptop in {self.config}/backends: what runs there finishes; it takes nothing new'))
        self.assertIn('laptop.drain=1', self.file())
        self.assertEqual(self.rows(self.bosun('backend'))[2][:4], ['laptop', 'me@laptop', 'drained', '0/2'])
        self.assertEqual(self.bosun('backend', 'set', 'laptop', 'drain=0').returncode, 0)
        self.assertIn('laptop.drain=0', self.file())

    def test_remove_is_refused_while_a_job_runs_there(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\n')
        self.placed('s49', 'laptop')   # s49 runs in the samples
        r = self.bosun('backend', 'remove', 'laptop')
        self.assertEqual(r.returncode, 1)
        self.assertIn('s49', r.stderr)
        self.placed('s49', 'nuc')   # a newer record of the same id: placed on nuc
        r = self.bosun('backend', 'remove', 'laptop')
        self.assertEqual((r.returncode, r.stdout), (0, f'removed backend laptop from {self.config}/backends\n'))
        self.assertEqual(self.file(), ['nuc.host=local'])

    def test_check_of_one_asleep(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\n')
        self.host('me@laptop', 'asleep')
        r = self.bosun('backend', 'check', 'laptop')
        self.assertEqual((r.returncode, r.stdout), (1, 'laptop: asleep (me@laptop does not answer)\n'))
        self.assertEqual(self.rows(self.bosun('backend'))[2][:3], ['laptop', 'me@laptop', 'asleep'])

    def test_check_of_one_whose_wb_differs(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\nlaptop.checkouts=/srv\n')
        self.host('me@laptop', check=AWAKE.replace('wb_check=0', 'wb_check=1').replace('0.14.0', '0.13.0'))
        r = self.bosun('backend', 'check', 'laptop')
        self.assertEqual(r.returncode, 1)
        self.assertIn('laptop: wb differs, wb 0.13.0 does not match the pin', r.stdout)
        self.assertEqual([a for a in self.acts() if a.startswith(SSH)], [f'{SSH} me@laptop : bosun-check'])
        with open(os.path.join(self.root, 'check-script')) as f:
            self.assertIn("[ -d '/srv/watchbill' ]", f.read())

    def test_this_machine_is_checked_here_without_ssh(self):
        self.backends('nuc.host=local\n')
        r = self.bosun('backend', 'check', 'nuc')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(r.stdout.startswith('nuc: online, wb 0.14.0 matches the pin'), r.stdout)
        self.assertEqual(self.acts(), [])


class Queue(Base):
    def queued(self):
        with open(os.path.join(self.root, 'queued')) as f:
            return f.read().splitlines()

    def test_a_session_keeps_its_options_in_its_command(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\n')
        r = self.bosun('session', 'issue-20', '--on', 'laptop', '--needs', 'podman,quiet', '--', 'my-agent', '/var/tmp/b.md')
        self.assertEqual((r.returncode, r.stdout), (0, '9\n'), r.stderr)
        self.assertEqual(self.queued(), [BOSUN, 'run-session', '--on', 'laptop', '--needs', 'podman,quiet', 'issue-20',
                                         '--', 'my-agent', '/var/tmp/b.md'])

    def test_an_unknown_backend_is_refused_at_once(self):
        r = self.bosun('session', 'issue-20', '--on', 'nowhere', '--', 'echo', 'hi')
        self.assertEqual(r.returncode, 2)
        self.assertIn('no backend nowhere', r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'queued')))
        self.assertEqual(self.bosun('build', '--on', 'nowhere', 'suite', 'make').returncode, 2)
        self.assertEqual(self.bosun('session', 'issue-20', '--needs', 'a;b', '--', 'echo', 'hi').returncode, 2)

    def test_a_build_takes_them_before_its_label(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\n')
        r = self.bosun('build', '--on', 'laptop', '--needs', 'podman', 'suite', 'make', 'check')
        self.assertEqual((r.returncode, r.stdout), (0, '9\n'), r.stderr)
        self.assertEqual(self.queued(), [BOSUN, 'run-build', '--on', 'laptop', '--needs', 'podman', 'systemd-run',
                                         '--user', '--scope', '-q', '-p', 'MemoryMax=6G', '-p', 'MemorySwapMax=0', '--',
                                         'make', 'check'])


class RunSession(Base):
    """The samples run s49 and s50; the session run here is s50, so s49 is the other running one."""

    def run_session(self, *args, timeout=60):
        return subprocess.run(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-session "$@"', BOSUN, *args],
                              env={**self.env, 'BOSUN_TEST_ME': 'sessions 50'}, capture_output=True, text=True,
                              timeout=timeout)

    def placement(self, job):
        d = os.path.join(self.root, 'backends', 'placed')
        fs = sorted(f for f in os.listdir(d) if f.split('.')[0] == job)
        with open(os.path.join(d, fs[-1])) as f:
            return f.read().strip()

    def test_a_session_goes_to_the_laptop_when_this_machine_is_full(self):
        self.backends('nuc.host=local\nnuc.sessions=1\nlaptop.host=me@laptop\nlaptop.checkouts=/srv\n')
        self.host('me@laptop')
        self.checked('laptop')
        brief = os.path.join(self.root, 'reports', 'wb-12-brief.md')   # as bosun enqueue writes it for issue-12
        self.write(brief, 'Do the thing.\n')
        r = self.run_session('issue-12', '--', 'my-agent', brief)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.placement('s50'), 'laptop')
        with open(os.path.join(self.root, 'copied')) as f:
            self.assertEqual(f.read(), 'Do the thing.\n')   # the brief, at the same path there
        acts = self.acts()
        self.assertFalse([a for a in acts if a.startswith(('tmux new-window', 'tmux send-keys'))], acts)   # no window here
        remote = [a for a in acts if a.startswith(f'{SSH} me@laptop ')]
        self.assertTrue(remote[0].endswith(f"cat > {brief}"), remote)
        opened = [a for a in remote if 'new-window' in a][0]
        for part in ('new-session -d -s watchbill', '-n issue-12', '-c /srv/watchbill', 'BOSUN_SESSION=issue-12'):
            self.assertIn(part, opened)
        self.assertTrue(any(f"send-keys -t @7 -l 'my-agent {brief}'" in a for a in remote), remote)   # its command
        self.assertEqual(sum('list-windows -a' in a for a in remote), 2)   # there, then gone

    def test_an_asleep_laptop_is_skipped(self):
        self.backends('laptop.host=me@laptop\nnuc.host=local\n')
        self.host('me@laptop', 'asleep')
        self.checked('laptop', reachable=False)
        r = self.run_session('issue-12', '--', 'echo', 'hi')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.placement('s50'), 'nuc')
        self.assertEqual([a for a in self.acts() if a.startswith('ssh')], [])
        self.assertTrue(any(a.startswith('tmux new-window') for a in self.acts()))
        self.assertFalse([x for x in self.logged() if 'waits for a backend' in x])

    def test_a_pinned_backend_away_waits_and_says_so_once(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\n')
        self.checked('laptop', reachable=False)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_session('--on', 'laptop', 'issue-12', '--', 'echo', 'hi', timeout=4)
        self.assertEqual([x for x in self.logged() if 'waits for a backend' in x],
                         ['issue-12: s50 waits for a backend: laptop is asleep'])
        self.assertFalse(os.path.exists(os.path.join(self.root, 'backends', 'placed')))


class RunBuild(Base):
    def test_a_build_on_the_laptop_runs_there_under_its_cap_and_keeps_its_log_here(self):
        self.backends('nuc.host=local\nnuc.builds=0\nlaptop.host=me@laptop\nlaptop.builds=1\nlaptop.build_memory_gb=5\n')
        self.host('me@laptop')
        self.checked('laptop')
        r = subprocess.run(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-build "$@"', BOSUN,
                            'systemd-run', '--user', '--scope', '-q', '-p', 'MemoryMax=6G', '-p', 'MemorySwapMax=0', '--',
                            'sh', '-c', "make 'check'"],
                           env={**self.env, 'BOSUN_TEST_ME': 'builds 7'}, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        want = (f"{SSH} me@laptop cd /var/tmp/watchbill && systemd-run --user --scope -q --unit=bosun-b7 -p MemoryMax=5G "
                f"-p MemorySwapMax=0 -- sh -c 'make '\\''check'\\'''")
        self.assertEqual([a for a in self.acts() if a.startswith('ssh')], [want])
        self.assertTrue(helpers.build_log(helpers.db_of(self.root), 7).startswith('on me@laptop: cd /var/tmp/watchbill'))


class HeldBuild(Base):
    """A build that has task-spooler's slot and waits for room says so by a mark, logs/.b<id>.waiting, for as long (#153)."""
    def setUp(self):
        super().setUp()
        self.proc = os.path.join(self.root, 'proc')
        shutil.copytree(fake_proc([(1, 0, ['systemd'], 'S', NOW, 1, None, 0), (613, 1, ['cargo', 'test'], 'S', NOW, 1, None, 0)]), self.proc)
        self.env.update(BOSUN_PROC=self.proc, BOSUN_POLL='0.1')

    def mark(self, name):
        return os.path.join(self.root, 'logs', name)

    def build(self, *opts):
        p = subprocess.Popen(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-build "$@"', BOSUN, *opts,
                              'sh', '-c', 'echo ran'], env={**self.env, 'BOSUN_TEST_ME': 'builds 7'}, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(p.communicate)
        self.addCleanup(lambda: p.poll() is None and os.killpg(p.pid, signal.SIGKILL))
        return p

    def until(self, what, p):
        end = time.monotonic() + 20
        while not what():
            self.assertLess(time.monotonic(), end, 'it did not come')
            self.assertIsNone(p.poll(), 'the build ended')
            time.sleep(0.05)

    def test_held_it_has_the_mark_and_none_of_an_earlier_build_of_its_id(self):
        for old in ('.b7.start', '.b7.exit'):
            self.write(self.mark(old), '0\n')
        p = self.build()
        self.until(lambda: os.path.exists(self.mark('.b7.waiting')) and (self.logged() or [''])[-1].startswith('issue-11/suite: b7 waits'), p)
        self.assertIn('1 taken by a build outside the queue', self.logged()[-1])
        self.assertEqual([f for f in os.listdir(self.mark('')) if f.startswith('.b7')], ['.b7.waiting'])
        with open(self.mark('.b7.waiting')) as f:
            self.assertEqual(f.read(), '-\n')   # pinned to no backend
        shutil.rmtree(os.path.join(self.proc, '613'))   # the one outside ends: it goes, and its mark with it
        out, err = p.communicate(timeout=20)
        self.assertEqual((p.returncode, out), (0, 'ran\n'), err)
        self.assertEqual(os.listdir(self.mark('')), [])   # its log is in the database (#187)

    def test_one_placed_at_once_drops_an_old_mark(self):
        shutil.rmtree(os.path.join(self.proc, '613'))
        self.write(self.mark('.b7.waiting'), '-\n')
        p = self.build()
        out, err = p.communicate(timeout=20)
        self.assertEqual((p.returncode, out), (0, 'ran\n'), err)
        self.assertEqual(os.listdir(self.mark('')), [])   # its log is in the database (#187)

    def test_the_mark_names_the_backend_it_waits_for(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\nlaptop.builds=1\n')
        p = self.build('--on', 'laptop')
        self.until(lambda: os.path.exists(self.mark('.b7.waiting')) and os.path.getsize(self.mark('.b7.waiting')), p)
        with open(self.mark('.b7.waiting')) as f:
            self.assertEqual(f.read(), 'laptop\n')

    def test_a_stop_takes_its_marks_away(self):
        for m in ('.b7.waiting', '.b7.start', '.b8.waiting'):
            self.write(self.mark(m), '')
        r = self.bosun('stop', 'b7')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(self.mark('')), ['.b8.waiting'])

    def test_a_clear_takes_away_those_of_builds_the_queue_has_not(self):
        helpers.opened(self.env)   # what was in files before #187 is read in already
        for m in ('.b7.waiting', '.b70.waiting', '.b70.start', '.b70.exit', 'b70.log', 'b6.log', 'bosun-long-me:x.log'):
            self.write(self.mark(m), '')
        self.assertEqual(self.bosun('clear').returncode, 0)
        self.assertEqual(sorted(os.listdir(self.mark(''))), ['.b7.waiting', 'b6.log', 'bosun-long-me:x.log'])


class StopAndAttach(Base):
    def setUp(self):
        super().setUp()
        self.backends('nuc.host=local\nlaptop.host=me@laptop\nlaptop.builds=1\n')
        self.host('me@laptop')

    def test_a_session_there_is_stopped_there(self):
        self.placed('s49', 'laptop')
        r = self.bosun('stop', 's49', env={'BOSUN_STOP_WAIT': '0'})
        self.assertEqual(r.returncode, 0, r.stderr)
        acts = self.acts()
        self.assertFalse([a for a in acts if a.startswith('tmux')], acts)
        self.assertEqual([a[len(SSH) + 1:] for a in acts if a.startswith(SSH)], [
            'me@laptop tmux send-keys -t watchbill:issue-11 Escape',
            'me@laptop tmux send-keys -t watchbill:issue-11 -l /exit',
            'me@laptop tmux send-keys -t watchbill:issue-11 Enter',
            "me@laptop tmux display-message -p -t watchbill:issue-11 '#{pane_current_command}'",
            'me@laptop tmux kill-window -t watchbill:issue-11'])

    def test_a_build_there_is_stopped_there(self):
        self.placed('b7', 'laptop')
        r = self.bosun('stop', 'b7')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.acts(), [f'{SSH} me@laptop systemctl --user stop bosun-b7.scope', 'tsp builds -k 7'])

    def test_attach_goes_there(self):
        self.placed('s49', 'laptop')
        r = self.bosun('attach', 'issue-11')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.acts(), ['ssh -t me@laptop tmux attach -t watchbill:issue-11'])
        self.bosun('attach', 'issue-12')   # s50, not placed: here
        self.assertEqual(self.acts()[-1], 'tmux attach -t watchbill:issue-12')


class Watch(Base):
    def test_the_slots_are_the_sum_of_those_that_may_take_work(self):
        self.backends('nuc.host=local\nnuc.sessions=2\nnuc.builds=2\nlaptop.host=me@laptop\nlaptop.sessions=1\n'
                      'laptop.builds=1\n')
        self.checked('nuc')
        self.checked('laptop')
        r = self.bosun('watch', '-n')
        self.assertIn('would: sessions: 3 slots (were 2)', r.stdout.splitlines())
        self.assertIn('would: builds: 3 slots (were 2)', r.stdout.splitlines())
        self.checked('laptop', t=int(datetime.now(timezone.utc).timestamp()) + 1, reachable=False)
        r = self.bosun('watch', '-n')
        self.assertNotIn('would: sessions: 3 slots (were 2)', r.stdout.splitlines())

    def test_a_dry_pass_says_which_checks_are_due(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\n')
        self.checked('nuc')
        r = self.bosun('watch', '-n')
        self.assertIn('would: check backend laptop', r.stdout.splitlines())
        self.assertNotIn('would: check backend nuc', r.stdout.splitlines())
        self.assertEqual([a for a in self.acts() if a.startswith('ssh')], [])

    def test_with_no_file_no_check(self):
        self.bosun('watch')
        self.assertFalse(os.path.exists(os.path.join(self.root, 'backends')))
        self.assertEqual([a for a in self.acts() if a.startswith('ssh')], [])

    def test_one_always_available_that_cannot_be_reached_is_said_once(self):
        self.backends('nuc.host=local\nbig.host=me@big\nbig.available=always\nlaptop.host=me@laptop\n')
        self.checked('nuc')
        self.host('me@big', 'asleep')
        self.host('me@laptop', 'asleep')
        self.bosun('watch')
        self.assertEqual([x for x in self.logged() if 'backend' in x],
                         ['backend big: cannot be reached (me@big); it takes no work until it answers'])
        old = int(datetime.now(timezone.utc).timestamp()) - 3600   # its record is old: checked again, still away
        for name in ('big', 'laptop'):
            d = os.path.join(self.root, 'backends', name)
            for f in os.listdir(d):
                os.rename(os.path.join(d, f), os.path.join(d, f'check-{old}.json'))
                with open(os.path.join(d, f'check-{old}.json')) as h:
                    rec = json.load(h)
                rec['t'] = old
                self.write(os.path.join(d, f'check-{old}.json'), json.dumps(rec))
        self.bosun('watch')
        self.assertEqual(len([x for x in self.logged() if 'backend' in x]), 1)
        self.assertEqual(len(os.listdir(os.path.join(self.root, 'backends', 'big'))), 2)

    def test_a_session_there_is_ended_on_its_report_read_over_ssh(self):
        self.backends('nuc.host=local\nlaptop.host=me@laptop\n')
        self.checked('nuc')
        self.checked('laptop')
        self.host('me@laptop')
        self.placed('s49', 'laptop')
        self.write(os.path.join(self.root, 'watch', 'since'), '2026-12-09T08:00:00+00:00\n')
        p = os.path.join(self.root, 'reports', 'wb-11-report.md')
        self.write(p, '# The report\n\nDone.\n')
        when = int(datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc).timestamp())   # after s49 began, at 9:00
        os.utime(p, (when, when))
        self.bosun('watch', env={'BOSUN_TEST_GH': '0'})
        self.assertIn('issue-11: finished (report); closed its window', self.logged())
        acts = self.acts()
        self.assertIn(f'{SSH} me@laptop tmux kill-window -t watchbill:issue-11', acts)
        self.assertNotIn('tmux kill-window -t watchbill:issue-11', acts)
        self.assertTrue(any(a.startswith(f'{SSH} me@laptop stat -c %Y') for a in acts), acts)


if __name__ == '__main__':
    unittest.main()
