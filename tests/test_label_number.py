"""A row of Waits for you whose label names no issue but ends with a number (look-727, fix2-727, main-727, tests-727)
leaves when its report names that number (#727) and that issue or pull request of the watched repository is merged or
closed, as an issue-<n> row does (#109). The 7 days of #99 stay. The page reads the watcher's issues file and its list
of pull requests, and asks no network. Stand-ins only; nothing real is asked."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from helpers import NOW, eta, on_samples, server
from test_report_waits import finished_line

import waits

H = 3600
DAY = 86400
LOOK_727 = '# look-727\n\nWaits for the owner: decision asked on #727.\n'


class TheNumber(unittest.TestCase):
    def test_the_last_number_of_a_label_its_report_names(self):
        for label in ('look-727', 'fix2-727', 'main-727', 'tests-727'):
            self.assertEqual(waits.label_number(label, LOOK_727), 727, label)
        self.assertEqual(waits.label_number('look-727', 'see PR #727 and #12'), 727)
        self.assertEqual(waits.label_number('look-727', '#727'), 727)

    def test_none_where_the_report_does_not_name_it(self):
        self.assertIsNone(waits.label_number('look-727', '# look-727\nWaits for the owner: A or B?\n'))
        self.assertIsNone(waits.label_number('look-727', 'decision asked on #7270'))
        self.assertIsNone(waits.label_number('look-727', 'decision asked on fa1k3n/bosun#727'))   # another repository
        self.assertIsNone(waits.label_number('look-727', 'issue 727'))
        self.assertIsNone(waits.label_number('look-727', None))

    def test_none_where_the_label_ends_with_no_number(self):
        self.assertIsNone(waits.label_number('look', 'decision asked on #727'))
        self.assertIsNone(waits.label_number('727-look', 'decision asked on #727'))


class Page(unittest.TestCase):
    """collect(): the row of look-727 leaves once #727 is merged or closed after it began, or #727 is a closed issue."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.start, self.end = NOW - 4 * H, NOW - 3 * H

    def collect(self, label, text, prs_tsv='', issues='', now=NOW):
        with open(os.path.join(self.dir, f'{label}-report.md'), 'w') as f:
            f.write(text)
        for name, body in (('prs.tsv', prs_tsv), ('issues', issues)):
            with open(os.path.join(self.dir, name), 'w') as f:
                f.write(body)
        line, info = finished_line(label, 70, self.start, self.end)
        back = on_samples()
        try:
            tsp, log = server.tsp, server.LOG.get

            def fake(queue, *args):
                if queue == 'sessions' and args == ('-l',):
                    return tsp(queue, *args) + line
                if queue == 'sessions' and args == ('-i', '70'):
                    return info
                return tsp(queue, *args)
            extra = eta.parse_log(f'{time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(self.end + 30))} {label}: '
                                  f'finished (report): waits for the owner; closed its window\n')
            with mock.patch.object(server, 'REPORTS', self.dir), mock.patch.object(server, 'tsp', fake), \
                    mock.patch.object(server.LOG, 'get', lambda: log() + extra), \
                    mock.patch.object(server, 'PRS', server.Reread(os.path.join(self.dir, 'prs.tsv'), server.parse_prs)), \
                    mock.patch.object(server, 'ISSUES', server.Reread(os.path.join(self.dir, 'issues'), eta.parse_issues)), \
                    mock.patch('time.time', return_value=now):
                server._info_cache.clear()
                s = server.collect()
        finally:
            back()
        return [w['label'] for w in s['waits_for_you']]

    def pr(self, state, at):
        t = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(at)) if at else ''
        return f'727\tissue-371-tests-held\tabc\t{state}\t{t if state == "MERGED" else ""}\t{t}\n'

    def test_look_727_leaves_once_727_is_merged(self):
        self.assertIn('look-727', self.collect('look-727', LOOK_727, self.pr('OPEN', None)))
        self.assertNotIn('look-727', self.collect('look-727', LOOK_727, self.pr('MERGED', NOW - H)))

    def test_or_closed(self):
        self.assertNotIn('fix2-727', self.collect('fix2-727', LOOK_727, self.pr('CLOSED', NOW - H)))

    def test_a_pull_request_merged_before_it_began_is_an_earlier_pieces(self):
        self.assertIn('main-727', self.collect('main-727', LOOK_727, self.pr('MERGED', self.start - DAY)))

    def test_an_issue_of_that_number_closed(self):
        self.assertIn('tests-727', self.collect('tests-727', LOOK_727, issues='727 OPEN false defect\n'))
        self.assertNotIn('tests-727', self.collect('tests-727', LOOK_727, issues='727 CLOSED false defect\n'))

    def test_it_stays_where_its_report_does_not_name_the_number(self):
        text = '# look-727\n\nWaits for the owner: A or B?\n'
        self.assertIn('look-727', self.collect('look-727', text, self.pr('MERGED', NOW - H)))

    def test_and_leaves_after_7_days_in_any_case(self):
        self.assertNotIn('look-727', self.collect('look-727', LOOK_727, self.pr('OPEN', None), now=NOW + 8 * DAY))


if __name__ == '__main__':
    unittest.main()
