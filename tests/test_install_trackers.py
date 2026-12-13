"""install.sh and the trackers (#132): once, where there is no file of trackers, the settings Bosun had before them,
BOSUN_REPO and BOSUN_DELEGATE_REPOS, are read from the env files of the config folder (else their defaults) and become
the file: a tracker for BOSUN_REPO that queues as before, and one for each other repository of the First Mate's, which
it watches and which queues nothing. The two lines leave the env files, each kept first in a dated copy. install.sh runs
against a home of the tests' own, with stand-ins of systemctl and tsp; nothing real is touched."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from helpers import REPO

SYSTEMCTL = '#!/bin/sh\necho "$*" >> "$T/systemctl.log"\ncase $* in *is-active*|*is-enabled*) exit 3 ;; esac\nexit 0\n'
TSP = '#!/bin/sh\nexit 0\n'


class Install(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix='bosun-trk-')
        self.home = os.path.join(self.t, 'home')
        self.bin = os.path.join(self.t, 'bin')
        self.config = os.path.join(self.home, '.config', 'bosun')
        os.makedirs(self.home)
        os.makedirs(self.bin)
        for name, text in (('systemctl', SYSTEMCTL), ('tsp', TSP)):
            with open(os.path.join(self.bin, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(self.bin, name), 0o755)

    def tearDown(self):
        shutil.rmtree(self.t)

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(text)

    def read(self, *p):
        with open(os.path.join(*p)) as f:
            return f.read()

    def install(self):
        env = {'PATH': self.bin + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': self.home, 'T': self.t,
               'BOSUN_ROOT': os.path.join(self.t, 'new'), 'BOSUN_OLD_ROOT': os.path.join(self.t, 'old'), 'LC_ALL': 'C'}
        r = subprocess.run(['sh', os.path.join(REPO, 'install.sh')], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stderr), (0, ''), r.stdout)
        return r.stdout.splitlines()

    def trackers(self):
        out = {}
        for line in self.read(self.config, 'trackers').splitlines():
            if line and not line.startswith('#'):
                k, _, v = line.partition('=')
                name, _, key = k.rpartition('.')
                out.setdefault(name, {})[key] = v
        return out

    def copies(self, name):
        return sorted(f for f in os.listdir(self.config) if re.fullmatch(re.escape(name) + r'\.\d{14}', f))

    def test_the_settings_of_the_env_file_become_trackers_and_leave_it(self):
        env = ('BOSUN_WEB_BIND=0.0.0.0\nBOSUN_REPO=example/watchbill\n'
               'BOSUN_DELEGATE_REPOS="example/watchbill example/bosun"\nBOSUN_WEB_TOKEN=s3cret\n')
        self.write(os.path.join(self.config, 'web.env'), env)
        out = self.install()
        p = os.path.join(self.config, 'trackers')
        enq = os.path.join(self.config, 'enqueue.md')
        self.assertEqual(self.trackers(), {
            'watchbill': {'kind': 'github', 'tracker': 'example/watchbill', 'issues': 'on', 'reviews': 'on',
                          'mate': 'on', 'brief': enq, 'label': 'issue'},
            'bosun': {'kind': 'github', 'tracker': 'example/bosun', 'issues': 'off', 'reviews': 'off', 'mate': 'on'}})
        self.assertIn(f'wrote {p}: watchbill (queues issues and reviews), bosun (the First Mate watches it; nothing '
                      f'is queued from it)', out)
        self.assertEqual(self.read(self.config, 'web.env'), 'BOSUN_WEB_BIND=0.0.0.0\nBOSUN_WEB_TOKEN=s3cret\n')
        copy, = self.copies('web.env')
        self.assertEqual(self.read(self.config, copy), env)
        self.assertIn(f'moved BOSUN_REPO and BOSUN_DELEGATE_REPOS out of {self.config}/web.env (kept as it was in '
                      f'{self.config}/{copy})', out)

    def test_with_no_settings_the_defaults_become_trackers(self):
        self.install()
        t = self.trackers()
        self.assertEqual(list(t), ['watchbill', 'bosun', 'watchbill-vscode'])
        self.assertEqual([(x['tracker'], x.get('label'), x['issues'], x['mate']) for x in t.values()],
                         [('fa1k3n/watchbill', 'issue', 'on', 'on'), ('fa1k3n/bosun', None, 'off', 'on'),
                          ('fa1k3n/watchbill-vscode', None, 'off', 'on')])

    def test_a_second_run_changes_nothing(self):
        self.write(os.path.join(self.config, 'web.env'), 'BOSUN_REPO=example/repo\nBOSUN_DELEGATE_REPOS=example/bosun\n')
        self.install()
        before = self.read(self.config, 'trackers')
        out = self.install()
        self.assertEqual(self.read(self.config, 'trackers'), before)
        self.assertEqual([x for x in out if 'trackers' in x or 'BOSUN_REPO' in x], [])
        self.assertEqual(len(self.copies('web.env')), 1)
        self.assertEqual([(n, x['mate']) for n, x in self.trackers().items()], [('repo', 'off'), ('bosun', 'on')])

    def test_a_file_of_trackers_there_is_left_and_so_are_the_env_files(self):
        self.write(os.path.join(self.config, 'trackers'), 'a.tracker=x/a\n')
        self.write(os.path.join(self.config, 'web.env'), 'BOSUN_REPO=example/repo\n')
        self.install()
        self.assertEqual(self.read(self.config, 'trackers'), 'a.tracker=x/a\n')
        self.assertEqual(self.read(self.config, 'web.env'), 'BOSUN_REPO=example/repo\n')

    def test_the_reader_of_the_trackers_is_installed(self):
        self.install()
        self.assertTrue(os.path.isfile(os.path.join(self.home, '.local', 'share', 'bosun', 'web', 'trackers.py')))


if __name__ == '__main__':
    unittest.main()
