"""What the page is sent, on the samples at a fixed now: the rows of each group, the history's outcome, tokens."""
import unittest
from unittest import mock

from helpers import NOW, on_samples, server

A = 'a1b2c3d4-0000-4000-8000-00000000000a'


class Collect(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        back = on_samples()
        try:
            with mock.patch('time.time', return_value=NOW):
                cls.s = server.collect()
                cls.d49 = server.detail('sessions', 49)
                cls.held = server.detail('held', 14)
        finally:
            back()

    def rows(self, group):
        return [(r['queue'], r['id'], r['label']) for r in self.s[group]]

    def test_running_holds_every_kind(self):
        self.assertEqual(self.rows('running'), [('sessions', 49, 'issue-11'), ('sessions', 50, 'issue-12'),
                                                ('plans', 3, 'plan-20'), ('builds', 7, 'issue-11/suite')])
        r = self.s['running']
        self.assertEqual((r[0]['state'], r[0]['eta'], r[0]['over'], r[0]['median'], r[0]['window']),
                         ('running', NOW + 1800, False, 5400, True))
        self.assertEqual((r[1]['over'], r[1]['window']), (True, False))
        self.assertEqual(r[3]['icons'], ['container'])
        self.assertNotIn('eta', r[2])   # a planner round has no ETA

    def test_queued_and_held(self):
        self.assertEqual(self.rows('queued'), [('sessions', 51, 'issue-13')])
        q = self.s['queued'][0]
        self.assertEqual((q['eta_start'], q['eta'], q['enqueued']), (NOW, NOW + 3600, NOW - 1800))
        self.assertEqual([(h['issue'], h['start'], h['end']) for h in self.s['held']],
                         [(14, NOW + 3600, NOW + 7200), (15, None, None)])
        self.assertEqual(self.s['held'][0]['labels'], ['defect'])

    def test_history_and_its_outcome(self):
        rows = {(r['queue'], r['id']): r for r in self.s['history']}
        self.assertEqual(list(rows)[:4], [('sessions', 47), ('builds', 6), ('sessions', 48), ('builds', 5)])
        s47, s48, b6 = rows[('sessions', 47)], rows[('sessions', 48)], rows[('builds', 6)]
        self.assertEqual((s47['outcome'], s47['failed'], s47['pr']['number']),
                         ('PR #109 approved at 9a8b7c6', False, 109))
        self.assertEqual((s48['outcome'], s48['failed'], s48['exit']), (None, True, '1'))
        self.assertEqual((b6['failed'], b6['outcome'], b6['pr']), (False, None, None))   # exit 2: its tests, not the machine (#78)
        # sessions the queue no longer keeps, from the watcher's log, short ones included
        logged = [(r['label'], r['outcome']) for r in self.s['history'] if r.get('source') == 'log']
        self.assertEqual(logged, [('issue-6', 'report'), ('issue-5', 'PR #105 changes requested'),
                                  ('issue-4', '#4 waits for the owner'), ('issue-3', 'report'),
                                  ('issue-2', 'PR #102 MERGED'), ('issue-1', 'PR #101 approved at 1a2b3c4')])

    def test_tokens_of_a_job(self):
        r = self.s['running'][0]
        self.assertEqual((r['tokens'], r['cache_read']), (1362 + 84, 11400))
        self.assertEqual(r['models'], ['claude-opus-5-5', 'claude-haiku-4-5'])
        s47 = next(r for r in self.s['history'] if r['id'] == 47 and r['queue'] == 'sessions')
        self.assertEqual(s47['tokens'], 63)
        self.assertNotIn('tokens', self.s['running'][1])   # no transcript began near s50's start

    def test_medians_and_lengths(self):
        self.assertEqual(self.s['medians']['feature'], {'median': 5400, 'count': 3})
        self.assertEqual([(x['label'], x['median'], x['count']) for x in self.s['charts']['lengths']],
                         [('feature', 5400, 3), ('enhancement', None, 0), ('defect', 2100, 2), ('other', None, 0)])

    def test_detail(self):
        d = self.d49
        self.assertEqual((d['state'], d['issue'], d['pr']['number'], d['transcript_start']),
                         ('running', 11, 111, NOW - 3600 + 20))
        self.assertEqual(d['tokens']['claude-opus-5-5'], {'input': 12, 'cache_write': 1200, 'cache_read': 11000,
                                                          'output': 150})
        self.assertEqual([b['id'] for b in d['builds']], [7])
        self.assertEqual((self.held['state'], self.held['blockers']), ('held', [13]))


if __name__ == '__main__':
    unittest.main()
