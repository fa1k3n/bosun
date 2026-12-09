"""wbq itself, the shell, on the samples: its reading of tsp -l and tsp -i, its filters, and the ETA column it asks of
eta.py, at a fixed now. task-spooler, tmux and date are stand-ins that read the samples; nothing real is asked."""
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import NOW, REPO, SAMPLES, WEB

FAKES = {
    'tsp': '''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock); s=$WBQ_TEST_SAMPLES/tsp
case $1 in
  -l) cat "$s/$q-l.txt" ;;
  -i) cat "$s/$q-i-$2.txt" 2>/dev/null ;;
  -S) [ $# = 1 ] && cat "$s/$q-S.txt" ;;
  *) echo "the stand-in tsp is not asked $*" >&2; exit 1 ;;
esac
''',
    'date': '''#!/bin/sh
[ "$*" = +%s ] && { echo "$WBQ_TEST_NOW"; exit 0; }
exec /usr/bin/date "$@"
''',
    'tmux': '#!/bin/sh\nexit 1\n',
}

HEAD = 'QUEUE    ID   STATE      LABEL                    TIME    ETA'
S49 = 'sessions 49   running    issue-11                 1h00m   ~10:30'
S50 = 'sessions 50   running    issue-12                 3h00m   over its median'
S51 = 'sessions 51   queued     issue-13                         ~10:00 → ~11:00'
H14 = 'held          waits      issue-14                         after #13 ~11:00 → ~12:00'
H15 = 'held          waits      issue-15                         after #99'
S48 = 'sessions 48   failed(1)  issue-10                 0h30m   '
S47 = 'sessions 47   done       issue-9                  0h04m   '
B7 = 'builds   7    running    issue-11/suite           0h15m   '
B6 = 'builds   6    failed(2)  issue-9/check            0h01m   '
P3 = 'plans    3    running    plan-20                  0h39m   '


class Wbq(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        bin_ = os.path.join(cls.dir, 'bin')
        os.makedirs(bin_)
        for name, text in FAKES.items():
            with open(os.path.join(bin_, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(bin_, name), 0o755)
        shutil.copytree(os.path.join(SAMPLES, 'watch'), os.path.join(cls.dir, 'root', 'watch'))
        cls.env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': cls.dir, 'TZ': 'UTC',
                   'LC_ALL': 'C', 'WBQ_ROOT': os.path.join(cls.dir, 'root'), 'WBQ_WEB_DIR': WEB,
                   'WBQ_TEST_SAMPLES': SAMPLES, 'WBQ_TEST_NOW': str(NOW)}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def wbq(self, *args, env=None):
        r = subprocess.run([os.path.join(REPO, 'wbq'), *args], env={**self.env, **(env or {})}, capture_output=True,
                           text=True, timeout=60)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        return [line.rstrip() for line in r.stdout.splitlines()]

    def test_sessions(self):
        self.assertEqual(self.wbq('sessions'), [HEAD, S49, S50, S51, H14, H15, '', 'windows:'])

    def test_verbose_gives_the_commands_and_the_medians(self):
        self.assertEqual(self.wbq('-v', 'sessions', 'running'), [
            HEAD, S49, '         /home/user/.local/bin/wbq run-session issue-11 /var/tmp/wb-11-brief.md',
            S50, '         /home/user/.local/bin/wbq run-session issue-12 /var/tmp/wb-12-brief.md', '',
            'medians: feature 1h30m (3), defect 1h00m (2), all 1h00m (5 sessions)',
            'The ETA leaves out the time a person takes to answer or merge.'])

    def test_the_sizes_are_wbqs(self):
        self.assertEqual(self.wbq('-v', 'sessions', 'running', env={'WBQ_SIZES': 'defect feature'}), [
            HEAD, S49[:57] + ' over its median',
            '         /home/user/.local/bin/wbq run-session issue-11 /var/tmp/wb-11-brief.md',
            S50, '         /home/user/.local/bin/wbq run-session issue-12 /var/tmp/wb-12-brief.md', '',
            'medians: defect 0h40m (3), feature 1h00m (2), all 1h00m (5 sessions)',
            'The ETA leaves out the time a person takes to answer or merge.'])

    def test_every_queue(self):
        self.assertEqual(self.wbq(), [HEAD, B7.rstrip(), S49, S50, S51, P3.rstrip(), H14, H15, '', 'windows:'])

    def test_filters(self):
        self.assertEqual(self.wbq('done'), [HEAD, B6.rstrip(), 'builds   5    done       tidy                     0h00m',
                                            S48.rstrip(), S47.rstrip()])
        self.assertEqual(self.wbq('queued'), [HEAD, S51, H14, H15])
        self.assertEqual(self.wbq('issue-11'), [HEAD, B7.rstrip(), S49])
        self.assertEqual(self.wbq('builds', 'running'), [HEAD, B7.rstrip()])


if __name__ == '__main__':
    unittest.main()
