"""A job's label as tsp -l prints it: the [...] that opens the command column, right after the times column. A command
that holds [ ... ] of its own does not give the label, nor does a job queued with no label have one."""
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import NOW, REPO, SAMPLES, WEB, server

# a finished build whose command holds [ "$i" = 30 ], and a queued one with no label whose command holds [ -e /x ]
MORE = ('8    finished   /var/tmp/wbq/ts-out.HHHHHH 0        12.00/1.00/1.00 [issue-11/loop]sh -c for i in 1 2; do '
        '[ "$i" = 30 ] && break; done\n'
        '9    queued     (file)                                       sh -c [ -e /x ] || true\n'
        '10   running    /var/tmp/wbq/ts-out.IIIIII                         [issue-12/check]sh -c [ -n "$x" ] && make\n')


class Parse(unittest.TestCase):
    def test_the_label_is_the_first_bracket_after_the_times(self):
        jobs = server.parse_tsp_list('ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/2]\n' + MORE,
                                     'builds')
        self.assertEqual([(j['id'], j['label'], j['cmd']) for j in jobs], [
            (8, 'issue-11/loop', 'sh -c for i in 1 2; do [ "$i" = 30 ] && break; done'),
            (9, '', 'sh -c [ -e /x ] || true'),
            (10, 'issue-12/check', 'sh -c [ -n "$x" ] && make')])
        self.assertEqual((jobs[0]['exit'], jobs[0]['run']), ('0', 12))


class Wbq(unittest.TestCase):
    def test_wbq_lists_the_label_as_tsp_prints_it(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        shutil.copytree(os.path.join(SAMPLES, 'tsp'), os.path.join(d, 'tsp'))
        with open(os.path.join(d, 'tsp', 'builds-l.txt'), 'a') as f:
            f.write(MORE)
        bin_ = os.path.join(d, 'bin')
        os.makedirs(bin_)
        with open(os.path.join(bin_, 'tsp'), 'w') as f:
            f.write('#!/bin/sh\nq=$(basename "$TS_SOCKET" .sock); s=$WBQ_TEST_SAMPLES/tsp\n'
                    'case $1 in -l) cat "$s/$q-l.txt" ;; -i) cat "$s/$q-i-$2.txt" 2>/dev/null ;; '
                    '-S) [ $# = 1 ] && cat "$s/$q-S.txt" ;; esac\n')
        os.chmod(os.path.join(bin_, 'tsp'), 0o755)
        root = os.path.join(d, 'root')
        shutil.copytree(os.path.join(SAMPLES, 'watch'), os.path.join(root, 'watch'))
        env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': d, 'TZ': 'UTC', 'LC_ALL': 'C',
               'WBQ_ROOT': root, 'WBQ_WEB_DIR': WEB, 'WBQ_TEST_SAMPLES': d, 'WBQ_TEST_NOW': str(NOW),
               'WBQ_CONFIG': os.path.join(d, 'config')}

        def wbq(*args):
            r = subprocess.run([os.path.join(REPO, 'wbq'), *args], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual((r.returncode, r.stderr), (0, ''))
            return [line.rstrip() for line in r.stdout.splitlines()]
        out = wbq('-v', 'builds', 'done')
        self.assertIn('builds   8    exit 0     issue-11/loop            0h00m', out)
        self.assertIn('         sh -c for i in 1 2; do [ "$i" = 30 ] && break; done', out)
        self.assertIn('builds   9    queued', wbq('builds', 'queued'))
        self.assertIn('builds   10   running    issue-12/check', wbq('builds', 'running'))


if __name__ == '__main__':
    unittest.main()
