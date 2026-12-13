"""The heading "Running (n)" counts what runs (#109): the sessions, planner rounds and builds whose state is running (a
stalled session runs too), not the finished builds folded under a running session ("6 earlier builds, all ok"), nor a
build that waits. The script's arrange runs in node where it is installed, with stand-ins for the page around it."""
import json
import shutil
import subprocess
import unittest

from test_motion import function, read

NODE = shutil.which('node')
STUBS = '''
const matches = (j) => !globalThis.WORD || `${j.queue} ${j.label}`.includes(globalThis.WORD);
const picks = () => true, narrowing = () => !!globalThis.WORD, nestChoice = {}, earlierOpen = new Set();
'''


def job(queue, ident, label, state):
    return {'queue': queue, 'id': ident, 'label': label, 'state': state}


def two_sessions():
    """Two sessions run, each with one build running and six finished under it; a third build of the first waits."""
    running = [job('sessions', 1, 'issue-11', 'running'), job('sessions', 2, 'issue-12', 'stalled'),
               job('builds', 31, 'issue-11/suite', 'running'), job('builds', 41, 'issue-12/suite', 'running')]
    queued = [job('builds', 32, 'issue-11/check', 'queued')]
    history = [job('builds', 20 + i, 'issue-11/t', 'finished') for i in range(6)] + \
        [job('builds', 50 + i, 'issue-12/t', 'finished') for i in range(6)]
    nest = {'running': [{'key': 'sessions/1', 'open': True,
                         'builds': ['builds/32', 'builds/31'] + [f'builds/{20 + i}' for i in range(6)]},
                        {'key': 'sessions/2', 'open': True,
                         'builds': ['builds/41'] + [f'builds/{50 + i}' for i in range(6)]}]}
    return {'running': running, 'queued': queued, 'history': history, 'nest': nest}


@unittest.skipUnless(NODE, 'node is not installed')
class Count(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([STUBS, function(js, 'rowsByKey'), function(js, 'arrange'), function(js, 'failedOf'),
                             function(js, 'foldEarlier')])

    def arrange(self, s, word=''):
        expr = f'(() => {{ const r = arrange("running", rowsByKey(state)); return {{ runs: r.runs, rows: r.rows.length }}; }})()'
        out = subprocess.run([NODE, '-e', self.lib + f'\nglobalThis.WORD = {json.dumps(word)};\n'
                                                     f'const state = {json.dumps(s)};\n'
                                                     f'process.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_the_folded_builds_are_not_counted(self):
        # two sessions, each with one build running: four run; the twelve finished and the one waiting do not
        self.assertEqual(self.arrange(two_sessions())['runs'], {'hits': 4, 'all': 4})

    def test_under_a_filter_of_what_runs_and_matches(self):
        # the word picks issue-12's rows: its session and its running build of the four that run
        self.assertEqual(self.arrange(two_sessions(), 'issue-12')['runs'], {'hits': 2, 'all': 4})

    def test_a_lone_build_and_a_planner_round(self):
        s = {'running': [job('builds', 7, 'bosun-rpm', 'running'), job('plans', 3, 'plan-20', 'running')],
             'queued': [], 'history': [],
             'nest': {'running': [{'key': 'builds/7', 'open': False, 'builds': []},
                                  {'key': 'plans/3', 'open': False, 'builds': []}]}}
        self.assertEqual(self.arrange(s)['runs'], {'hits': 2, 'all': 2})


class Heading(unittest.TestCase):
    def test_the_heading_of_running_says_what_runs(self):
        js = read('app.js')
        f = function(js, 'drawTables')
        self.assertIn("['running', run.runs.hits, run.runs.all]", f)


if __name__ == '__main__':
    unittest.main()
