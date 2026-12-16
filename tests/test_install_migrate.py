"""The rename of wbq to bosun (#128): no file is named after wbq, and the word is left only in install.sh, which moves an
old install's config and state once, and in these tests of that move. install.sh runs against a home of the tests' own,
an old and a new root of their own, and stand-ins of systemctl and tsp that record what they are asked; nothing real is
touched."""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import unittest

from helpers import REPO
from pushstub import no_cryptography

SYSTEMCTL = '''#!/bin/sh
echo "$*" >> "$T/systemctl.log"
verb=""; unit=""
for a in "$@"; do case $a in --user|-q|--now) ;; *) if [ -z "$verb" ]; then verb=$a; else unit=$a; fi ;; esac; done
case $verb in
  is-active) case " ${T_ACTIVE:-} " in *" $unit "*) exit 0 ;; esac; exit 3 ;;
  is-enabled) case " ${T_ENABLED:-} " in *" $unit "*) exit 0 ;; esac; exit 1 ;;
esac
exit 0
'''
TSP = '''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock)
echo "$q $*" >> "$T/tsp.log"
[ "$*" = -l ] || { echo "the stand-in tsp is asked only -l, not $*" >&2; exit 1; }
cat "$T/tsp-$q.txt" 2>/dev/null || echo 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]'
'''
HEAD = 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]\n'
RUNNING = HEAD + '49   running    /var/tmp/wbq/ts-out.AAAAAA                         [issue-11]/h/.local/bin/wbq run-session x\n'
QUEUED = HEAD + '51   queued     (file)                                       [issue-13]/h/.local/bin/wbq run-session x\n'
FINISHED = HEAD + '48   finished   /var/tmp/wbq/ts-out.CCCCCC 0        1.00/0.20/0.30 [issue-10]/h/.local/bin/wbq run-session x\n'


class Install(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix='bosun-mig-')
        self.home = os.path.join(self.t, 'home')
        self.old = os.path.join(self.t, 'old')
        self.new = os.path.join(self.t, 'new')
        self.bin = os.path.join(self.t, 'bin')
        os.makedirs(self.home)
        os.makedirs(self.bin)
        for name, text in (('systemctl', SYSTEMCTL), ('tsp', TSP)):
            with open(os.path.join(self.bin, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(self.bin, name), 0o755)
        self.socks = []

    def tearDown(self):
        for s in self.socks:
            s.close()
        shutil.rmtree(self.t)

    def p(self, *parts):
        return os.path.join(self.home, *parts)

    def write(self, path, text=''):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(text)

    def read(self, path):
        with open(path) as f:
            return f.read()

    def sock(self, queue, listing=None):
        """A real socket in the old root, as a queue's server has, and what the stand-in tsp lists for it."""
        os.makedirs(self.old, exist_ok=True)
        s = socket.socket(socket.AF_UNIX)
        s.bind(os.path.join(self.old, queue + '.sock'))
        self.socks.append(s)
        if listing is not None:
            self.write(os.path.join(self.t, f'tsp-{queue}.txt'), listing)

    def calls(self, name):
        try:
            return self.read(os.path.join(self.t, name + '.log')).splitlines()
        except OSError:
            return []

    def install(self, active='', enabled='', more=None):
        env = {'PATH': self.bin + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': self.home, 'T': self.t,
               'T_ACTIVE': active, 'T_ENABLED': enabled, 'BOSUN_ROOT': self.new, 'BOSUN_OLD_ROOT': self.old,
               'LC_ALL': 'C', **(more or {})}
        return subprocess.run(['sh', os.path.join(REPO, 'install.sh')], env=env, capture_output=True, text=True,
                              timeout=60)

    def ok(self, **kw):
        r = self.install(**kw)
        self.assertEqual((r.returncode, r.stderr), (0, ''), r.stdout)
        return r.stdout.splitlines()

    # ---- the config ----
    def test_old_config_is_moved_and_its_names_rewritten(self):
        self.write(self.p('.config', 'wbq', 'web.env'), 'WBQ_WEB_BIND=0.0.0.0\nWBQ_WEB_TOKEN=s3cret\n')
        self.write(self.p('.config', 'wbq', 'watch.env'), 'WBQ_STALL=45\nWBQ_KEEP=80\n')
        self.write(self.p('.config', 'wbq', 'resources'), 'sessions=2\n')
        self.write(self.p('.config', 'wbq', 'backends'), 'laptop.host=me@laptop\n')
        out = self.ok()
        self.assertFalse(os.path.exists(self.p('.config', 'wbq')))
        new = self.p('.config', 'bosun')
        self.assertEqual(self.read(os.path.join(new, 'web.env')), 'BOSUN_WEB_BIND=0.0.0.0\nBOSUN_WEB_TOKEN=s3cret\n')
        self.assertEqual(self.read(os.path.join(new, 'watch.env')), 'BOSUN_STALL=45\nBOSUN_KEEP=80\n')
        self.assertEqual(self.read(os.path.join(new, 'resources')), 'sessions=2\n')
        self.assertEqual(self.read(os.path.join(new, 'backends')), 'laptop.host=me@laptop\n')
        self.assertIn(f'moved {self.home}/.config/wbq to {self.home}/.config/bosun', out)

    def test_old_config_is_left_where_a_new_one_is_there(self):
        self.write(self.p('.config', 'wbq', 'web.env'), 'WBQ_WEB_BIND=0.0.0.0\n')
        self.write(self.p('.config', 'bosun', 'web.env'), 'BOSUN_WEB_BIND=127.0.0.1\n')
        out = self.ok()
        self.assertEqual(self.read(self.p('.config', 'wbq', 'web.env')), 'WBQ_WEB_BIND=0.0.0.0\n')
        self.assertEqual(self.read(self.p('.config', 'bosun', 'web.env')), 'BOSUN_WEB_BIND=127.0.0.1\n')
        self.assertTrue(any(line.startswith(f'left {self.home}/.config/wbq') for line in out), out)

    # ---- the notifications (#158) ----
    def test_where_python3_cannot_sign_a_push_the_package_is_named_and_the_install_goes_on(self):
        advice = [x for x in self.ok() if 'python3-cryptography' in x]
        self.assertEqual(advice, [])
        none = no_cryptography(os.path.join(self.t, 'none'))
        advice = [x for x in self.ok(more={'PYTHONPATH': none}) if 'python3-cryptography' in x]
        self.assertEqual(len(advice), 1, advice)
        self.assertIn('sudo dnf install python3-cryptography', advice[0])

    def test_the_settings_of_ntfy_are_left_as_they_are(self):
        self.write(self.p('.config', 'bosun', 'notify.env'), 'BOSUN_NOTIFY_TOPIC=abc\n')
        self.ok()
        self.assertEqual(self.read(self.p('.config', 'bosun', 'notify.env')), 'BOSUN_NOTIFY_TOPIC=abc\n')

    # ---- the state ----
    def test_old_state_is_moved(self):
        self.write(os.path.join(self.old, 'watch', 'watch.log'), 'a line\n')
        self.sock('sessions', FINISHED)
        out = self.ok()
        self.assertFalse(os.path.exists(self.old))
        self.assertEqual(self.read(os.path.join(self.new, 'watch', 'watch.log')), 'a line\n')
        self.assertIn(f'moved {self.old} to {self.new}', out)

    def test_refused_while_a_job_runs_or_waits_in_an_old_queue(self):
        for queue, listing in (('sessions', RUNNING), ('builds', QUEUED)):
            with self.subTest(queue=queue):
                self.tearDown()
                self.setUp()
                self.write(self.p('.config', 'wbq', 'web.env'), 'WBQ_WEB_BIND=0.0.0.0\n')
                self.write(self.p('.local', 'bin', 'wbq'), '#!/bin/sh\n')
                self.write(self.p('.config', 'systemd', 'user', 'wbq-watch.timer'))
                self.sock(queue, listing)
                r = self.install(active='wbq-watch.timer', enabled='wbq-watch.timer')
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(queue, r.stderr)
                self.assertIn('run it again', r.stderr)
                # nothing is changed: the old config, state, command and unit are where they were, nothing new is
                # installed and no unit is stopped
                self.assertTrue(os.path.exists(self.p('.config', 'wbq', 'web.env')))
                self.assertFalse(os.path.exists(self.p('.config', 'bosun')))
                self.assertTrue(os.path.exists(os.path.join(self.old, queue + '.sock')))
                self.assertFalse(os.path.exists(self.new))
                self.assertTrue(os.path.exists(self.p('.local', 'bin', 'wbq')))
                self.assertFalse(os.path.exists(self.p('.local', 'bin', 'bosun')))
                self.assertTrue(os.path.exists(self.p('.config', 'systemd', 'user', 'wbq-watch.timer')))
                self.assertEqual([c for c in self.calls('systemctl') if not c.split()[-2].startswith('is-')], [])

    def test_only_an_existing_socket_is_asked(self):
        self.sock('plans', FINISHED)
        os.makedirs(os.path.join(self.old, 'watch'))
        self.ok()
        self.assertEqual(self.calls('tsp'), ['plans -l'])

    def test_the_first_mates_state_no_longer_holds_the_move(self):
        # the First Mate left Bosun (#143): a delegate.json of the old state, on or off, is moved with it as any file
        self.write(os.path.join(self.old, 'delegate.json'), json.dumps({'on': True, 'since': 1}))
        self.ok()
        self.assertTrue(os.path.exists(os.path.join(self.new, 'delegate.json')))

    # ---- the units ----
    def unit_files(self):
        for u in ('wbq-watch.service', 'wbq-watch.timer', 'wbq-web.service'):
            self.write(self.p('.config', 'systemd', 'user', u), '[Unit]\n')

    def test_enabled_old_units_are_replaced_by_the_new_ones_enabled(self):
        self.unit_files()
        out = self.ok(active='wbq-watch.timer wbq-web.service', enabled='wbq-watch.timer wbq-web.service')
        units = self.p('.config', 'systemd', 'user')
        self.assertEqual(sorted(os.listdir(units)), ['bosun-watch.service', 'bosun-watch.timer', 'bosun-web.service'])
        calls = self.calls('systemctl')
        for c in ('--user stop wbq-watch.timer', '--user stop wbq-web.service', '--user disable wbq-watch.timer',
                  '--user disable wbq-web.service', '--user enable bosun-watch.timer', '--user enable bosun-web.service',
                  '--user start bosun-watch.timer', '--user start bosun-web.service'):
            self.assertIn(c, calls)
        # the old ones are stopped before the state moves, the new ones started after the install's daemon-reload
        self.assertLess(calls.index('--user stop wbq-watch.timer'), calls.index('--user daemon-reload'))
        self.assertLess(calls.index('--user daemon-reload'), calls.index('--user start bosun-watch.timer'))
        self.assertIn('replaced wbq-watch.timer by bosun-watch.timer (enabled, started)', out)
        self.assertIn('replaced wbq-web.service by bosun-web.service (enabled, started)', out)

    def test_an_active_unit_not_enabled_is_started_and_not_enabled(self):
        self.unit_files()
        self.ok(active='wbq-web.service')
        calls = self.calls('systemctl')
        self.assertIn('--user start bosun-web.service', calls)
        self.assertNotIn('--user enable bosun-web.service', calls)
        self.assertFalse([c for c in calls if 'bosun-watch' in c and not c.split()[-2].startswith('is-')], calls)

    def test_old_units_neither_enabled_nor_active_are_removed_and_the_new_ones_not_started(self):
        self.unit_files()
        out = self.ok()
        units = self.p('.config', 'systemd', 'user')
        self.assertEqual(sorted(os.listdir(units)), ['bosun-watch.service', 'bosun-watch.timer', 'bosun-web.service'])
        calls = self.calls('systemctl')
        self.assertEqual([c for c in calls if c.split()[1] in ('enable', 'start', 'stop', 'disable', 'restart')], [])
        self.assertIn('removed wbq-watch.timer', out)

    # ---- the old command ----
    def test_old_command_and_its_completion_and_page_are_removed(self):
        self.write(self.p('.local', 'bin', 'wbq'), '#!/bin/sh\n')
        self.write(self.p('.local', 'share', 'bash-completion', 'completions', 'wbq'), '')
        self.write(self.p('.local', 'share', 'wbq', 'web', 'server.py'), '')
        out = self.ok()
        self.assertFalse(os.path.exists(self.p('.local', 'bin', 'wbq')))
        self.assertFalse(os.path.exists(self.p('.local', 'share', 'bash-completion', 'completions', 'wbq')))
        self.assertFalse(os.path.exists(self.p('.local', 'share', 'wbq')))
        self.assertTrue(os.access(self.p('.local', 'bin', 'bosun'), os.X_OK))
        self.assertTrue(os.path.exists(self.p('.local', 'share', 'bash-completion', 'completions', 'bosun')))
        self.assertTrue(os.path.exists(self.p('.local', 'share', 'bosun', 'web', 'server.py')))
        self.assertIn(f'removed {self.home}/.local/bin/wbq', out)

    # ---- once ----
    def test_a_second_run_does_nothing_of_the_move(self):
        self.write(self.p('.config', 'wbq', 'web.env'), 'WBQ_WEB_BIND=0.0.0.0\n')
        self.write(os.path.join(self.old, 'watch', 'watch.log'), 'a line\n')
        self.write(self.p('.local', 'bin', 'wbq'), '#!/bin/sh\n')
        self.unit_files()
        first = self.ok(enabled='wbq-watch.timer')
        self.assertTrue([line for line in first if line.startswith(('moved', 'removed', 'replaced'))])
        os.remove(os.path.join(self.t, 'systemctl.log'))
        second = self.ok(active='bosun-watch.timer', enabled='bosun-watch.timer')
        self.assertEqual([line for line in second if line.startswith(('moved', 'removed', 'replaced', 'left'))], [])
        self.assertEqual([c for c in self.calls('systemctl') if 'wbq' in c], [])
        self.assertEqual([c for c in self.calls('systemctl') if c.split()[1] in ('enable', 'start', 'stop', 'disable')],
                         [])
        self.assertEqual(self.read(self.p('.config', 'bosun', 'web.env')), 'BOSUN_WEB_BIND=0.0.0.0\n')

    def test_a_fresh_install_says_nothing_of_a_move(self):
        out = self.ok()
        self.assertEqual([line for line in out if line.startswith(('moved', 'removed', 'replaced', 'left'))], [])
        self.assertTrue(out[-1].startswith('installed bosun '), out)

    def test_the_old_config_is_moved_before_its_repository_becomes_a_tracker(self):
        # #132: WBQ_REPO is BOSUN_REPO once moved, and then the tracker labelled issue
        self.write(self.p('.config', 'wbq', 'web.env'), 'WBQ_REPO=example/old\n')
        self.ok()
        self.assertIn('old.tracker=example/old\n', self.read(self.p('.config', 'bosun', 'trackers')))
        self.assertEqual(self.read(self.p('.config', 'bosun', 'web.env')), '')


class Rename(unittest.TestCase):
    def git(self, *args):
        r = subprocess.run(['git', '-C', REPO, *args], capture_output=True, text=True, timeout=60)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return r.stdout.splitlines()

    def test_no_file_is_named_after_wbq(self):
        files = self.git('ls-files', '--cached', '--others', '--exclude-standard')
        self.assertEqual([f for f in files if 'wbq' in f.lower()], [])

    def test_wbq_is_said_only_by_the_move_and_its_tests(self):
        # the files of the working tree, as they are now, tracked or new
        hits = self.git('grep', '-il', '--untracked', 'wbq')
        self.assertEqual(sorted(hits), ['install.sh', 'tests/test_install_migrate.py'])


if __name__ == '__main__':
    unittest.main()
