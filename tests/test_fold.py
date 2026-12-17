"""A running session's earlier builds fold into one line (#59's last comment), and the page's Stop (#62): the
script's pure parts run in node where it is installed, the rest read as text, as tests/test_motion.py does."""
import json
import os
import shutil
import subprocess
import unittest

from test_motion import function, read

NODE = shutil.which('node')


def kid(ident, where, exit_=None, fault=None):
    j = {'queue': 'builds', 'id': ident, 'label': f'issue-660/t{ident}'}
    if exit_ is not None:
        j['exit'] = exit_
        j['fault'], j['failed'] = fault, fault is not None   # as server.py sends a finished build (#78)
    return {'j': j, 'where': where}


@unittest.skipUnless(NODE, 'node is not installed')
class Fold(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([function(js, 'failedOf'), function(js, 'foldEarlier')])

    def fold(self, kids, unfolded=False):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify(foldEarlier({json.dumps(kids)}, '
                                                     f'{json.dumps(unfolded)})));'], capture_output=True, text=True, check=True)
        return [x if x.get('fold') else x['j']['id'] for x in json.loads(out.stdout)]

    def test_the_earlier_builds_fold_under_the_running_one(self):
        kids = [kid(20, 'running')] + [kid(i, 'history', '0') for i in range(19, 13, -1)]
        self.assertEqual(self.fold(kids), [20, {'fold': True, 'n': 6, 'failed': 0, 'open': False}])
        self.assertEqual(self.fold(kids, True), [20, {'fold': True, 'n': 6, 'failed': 0, 'open': True}, 19, 18, 17, 16, 15, 14])

    def test_a_failed_build_stays_in_sight(self):
        # failed: a fault of the machine (#78); a build whose tests fail (exit 101) is not
        kids = [kid(20, 'running')] + [kid(i, 'history', '-1', 'killed (OOM)') if i in (18, 15) else
                                       kid(i, 'history', '101' if i == 17 else '0') for i in range(19, 13, -1)]
        self.assertEqual(self.fold(kids), [20, {'fold': True, 'n': 6, 'failed': 2, 'open': False}, 18, 15])

    def test_with_none_running_the_newest_is_shown(self):
        kids = [kid(21, 'queued')] + [kid(i, 'history', '0') for i in (19, 18)]
        self.assertEqual(self.fold(kids), [21, {'fold': True, 'n': 2, 'failed': 0, 'open': False}])
        kids = [kid(i, 'history', '0') for i in (19, 18, 17)]
        self.assertEqual(self.fold(kids), [19, {'fold': True, 'n': 2, 'failed': 0, 'open': False}])

    def test_one_earlier_build_is_not_folded(self):
        kids = [kid(20, 'running'), kid(19, 'history', '1')]
        self.assertEqual(self.fold(kids), [20, 19])
        self.assertEqual(self.fold([kid(19, 'history', '0'), kid(18, 'history', '0')]), [19, 18])


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read('app.js')

    def test_the_fold_line_says_its_counts(self):
        self.assertIn("`${x.n} earlier builds, ${x.failed ? x.failed + ' failed' : 'all ok'}`", function(self.js, 'foldRow'))
        self.assertIn('foldEarlier(', function(self.js, 'arrange'))

    @unittest.skipUnless(NODE, 'node is not installed')
    def test_stop_shows_only_with_a_token_set_and_for_a_planner_job_only_while_it_is_queued(self):
        lib = 'const esc = String;\n' + function(self.js, 'stopButton')
        jobs = [(q, w) for q in ('builds', 'sessions', 'plans', 'held') for w in ('running', 'queued', 'history', '')]
        for token in (True, False):
            out = subprocess.run([NODE, '-e', f'let state = {{ stop: {json.dumps(token)} }};\n{lib}\nprocess.stdout.write(JSON.stringify('
                                  f'{json.dumps(jobs)}.filter(([q, w]) => stopButton(q + "/4", q, w))))'],
                                 capture_output=True, text=True, check=True).stdout
            self.assertEqual([tuple(j) for j in json.loads(out)],
                             [('builds', 'running'), ('builds', 'queued'), ('sessions', 'running'), ('sessions', 'queued'),
                              ('plans', 'queued')] if token else [])

    def test_stop_asks_the_server(self):
        do = function(self.js.replace('async function doStop', 'function doStop'), 'doStop')
        self.assertIn("await ask('POST', '/api/stop/' + s.key, t)", do)
        self.assertIn("'/api/stop/' + s.key", do)
        self.assertIn('id="stop-dialog"', read('index.html'))

    def test_the_dialog_names_what_is_lost(self):
        t = function(self.js, 'stopText')
        self.assertIn('what it has not committed is lost', t)
        self.assertIn('Its log is kept', t)


if __name__ == '__main__':
    unittest.main()
