"""The words bash completes for bosun stop (#174): each job it would stop, so a planner job only while it is queued.
task-spooler and systemctl are stand-ins."""
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import REPO

TSP = '''#!/bin/sh
echo 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/1]'
case $TS_SOCKET in
  */builds.sock) echo '7    running    /o  [a]x'; echo '8    finished   /o 0 1/1/1 [b]x' ;;
  */sessions.sock) echo '51   queued     (file)  [issue-13]x' ;;
  */plans.sock) echo '3    running    /o  [plan-20]x'; echo '4    queued     (file)  [plan-21]x'
                echo '2    finished   /o 0 1/1/1 [plan-19]x' ;;
esac
'''


@unittest.skipUnless(shutil.which('bash'), 'bash is not installed')
class Completion(unittest.TestCase):
    def test_bosun_stop_is_offered_the_jobs_it_stops(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (('tsp', TSP), ('systemctl', '#!/bin/sh\n')):
                with open(os.path.join(d, name), 'w') as f:
                    f.write(text)
                os.chmod(os.path.join(d, name), 0o755)
            r = subprocess.run(['bash', '-c', '. "$1"; COMP_WORDS=(bosun stop ""); COMP_CWORD=2; _bosun; printf "%s\\n" "${COMPREPLY[@]}"',
                                'bash', os.path.join(REPO, 'bosun.bash')], capture_output=True, text=True, timeout=20,
                               env={'PATH': d + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': d})
        self.assertEqual((r.stdout.split(), r.stderr), (['b7', 's51', 'p4'], ''))


if __name__ == '__main__':
    unittest.main()
