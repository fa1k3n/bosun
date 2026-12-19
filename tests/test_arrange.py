"""The rows a group shows under the filter (#69): the Kind filter picks the rows of the groups (sessions, planner rounds,
lone builds), and a shown session's builds come with it when it is unfolded, whatever the Kind filter. The page's
arrange() runs in node where it is installed, as tests/test_motion.py does."""
import json
import re
import shutil
import subprocess
import unittest

from test_motion import const, function, read

NODE = shutil.which('node')
STUBS = '''
let state = {}, nestChoice = {};
const earlierOpen = new Set(), now = () => 2000000000;
const filter = { kinds: new Set(), q: '', outcome: '', when: '' };
'''


def job(queue, ident, label, **more):
    return {'queue': queue, 'id': ident, 'label': label, **more}


# A running session with a running build and three finished ones, a finished session with two finished builds, and a
# lone build in each group.
ROWS = {
    'running': [job('sessions', 59, 'pr-727'), job('builds', 20, 'pr-727/suite'), job('builds', 30, 'tidy')],
    'queued': [],
    'history': [job('sessions', 58, 'issue-660', exit='0', end=1999999000),
                job('builds', 19, 'pr-727/lint', exit='0', end=1999999900),
                job('builds', 18, 'pr-727/fmt', exit='0', end=1999999800),
                job('builds', 17, 'pr-727/doc', exit='0', end=1999999700),
                job('builds', 12, 'issue-660/suite', exit='0', end=1999998000),
                job('builds', 11, 'issue-660/lint', exit='0', end=1999997000),
                job('builds', 31, 'tidy-old', exit='0', end=1999996000)],
}
NEST = {
    'running': [{'key': 'sessions/59', 'builds': ['builds/20', 'builds/19', 'builds/18', 'builds/17'], 'open': True},
                {'key': 'builds/30', 'builds': [], 'open': False}],
    'queued': [],
    'history': [{'key': 'sessions/58', 'builds': ['builds/12', 'builds/11'], 'open': False},
                {'key': 'builds/31', 'builds': [], 'open': False}],
}


@unittest.skipUnless(NODE, 'node is not installed')
class Arrange(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        names = [n for n in ('failedOf', 'foldEarlier', 'filtering', 'narrowing', 'picks', 'matches', 'shows', 'arrange')
                 if re.search(r'^function %s\(' % n, js, re.M)]
        cls.lib = '\n'.join([STUBS, const(js, 'ID'), const(js, 'KIND'), const(js, 'kindOf'), const(js, 'idOf')] + [function(js, n) for n in names])

    def arrange(self, group, kinds=(), q='', choice=None):
        setup = (f'state = {{ nest: {json.dumps(NEST)} }}; nestChoice = {json.dumps(choice or {})};'
                 f'filter.kinds = new Set({json.dumps(list(kinds))}); filter.q = {json.dumps(q)};'
                 f'const byKey = new Map(); for (const [where, rows] of Object.entries({json.dumps(ROWS)}))'
                 f' for (const j of rows) byKey.set(`${{j.queue}}/${{j.id}}`, {{ j, where }});')
        out = subprocess.run([NODE, '-e', self.lib + setup + f'\nprocess.stdout.write(JSON.stringify(arrange({json.dumps(group)}, byKey)));'],
                             capture_output=True, text=True, check=True)
        got = json.loads(out.stdout)
        return [(r['key'], r.get('parent'), r.get('kids'), r.get('open')) if not r.get('fold') else ('fold', r['n'])
                for r in got['rows']]

    def test_with_kind_session_an_unfolded_session_shows_its_builds(self):
        rows = self.arrange('history', kinds=['session'], choice={'sessions/58': True})
        self.assertEqual(rows, [('sessions/58', None, 2, True), ('builds/12', 'sessions/58', None, None),
                                ('builds/11', 'sessions/58', None, None)])
        # folded, the session alone; the lone build is not of the kind
        self.assertEqual(self.arrange('history', kinds=['session']), [('sessions/58', None, 2, False)])

    def test_with_kind_session_a_running_session_folds_its_earlier_builds(self):
        self.assertEqual(self.arrange('running', kinds=['session']),
                         [('sessions/59', None, 4, True), ('builds/20', 'sessions/59', None, None), ('fold', 3)])

    def test_the_kind_filter_picks_the_rows_of_the_groups(self):
        self.assertEqual(self.arrange('running', kinds=['build']), [('builds/30', None, 0, False)])
        self.assertEqual(self.arrange('history', kinds=['build']), [('builds/31', None, 0, False)])

    def test_a_word_still_opens_a_session_on_the_builds_that_match(self):
        want = [('sessions/58', None, 2, True), ('builds/11', 'sessions/58', None, None)]
        self.assertEqual(self.arrange('history', q='issue-660/lint'), want)
        self.assertEqual(self.arrange('history', kinds=['session'], q='issue-660/lint'), want)

    def test_a_word_keeps_the_earlier_builds_unfolded(self):
        self.assertEqual(self.arrange('running', q='pr-727'),
                         [('sessions/59', None, 4, True)] + [(f'builds/{i}', 'sessions/59', None, None) for i in (20, 19, 18, 17)])


if __name__ == '__main__':
    unittest.main()
