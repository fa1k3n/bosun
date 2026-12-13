"""The ETA's rule (web/eta.py), at a fixed now: the medians, a running, a queued and a held session; and the lines
bosun reads of it."""
import os
import subprocess
import sys
import unittest

from helpers import NOW, WEB, eta, sample, server

SIZES = ['feature', 'enhancement', 'defect']
H = 3600


def inputs():
    log = eta.parse_log(sample('watch', 'watch.log'))
    issues = eta.parse_issues(sample('watch', 'issues'))
    sessions = server.parse_tsp_list(sample('tsp', 'sessions-l.txt'), 'sessions')
    for j in sessions:
        j['start'] = server.parse_tsp_info(sample('tsp', f"sessions-i-{j['id']}.txt"))['start']
    return log, issues, sessions, {12: [11], 14: [13], 15: [99], 16: [13]}


class Medians(unittest.TestCase):
    def test_history_leaves_out_a_short_session_and_one_not_finished(self):
        hist = eta.history(eta.parse_log(sample('watch', 'watch.log')))
        self.assertEqual([(h['name'], h['len']) for h in hist],
                         [('issue-1', H), ('issue-2', 5400), ('issue-3', 2 * H), ('issue-4', 1800), ('issue-5', 2400)])
        self.assertEqual(hist[0]['why'], 'PR #101 approved at 1a2b3c4')

    def test_a_piece_is_sized_by_the_first_of_the_sizes(self):
        issues = eta.parse_issues(sample('watch', 'issues'))
        self.assertEqual(eta.size_of(issues, 'issue-3', SIZES), 'feature')   # labels: defect feature
        self.assertEqual(eta.size_of(issues, 'issue-3', ['defect', 'feature']), 'defect')
        self.assertEqual(eta.size_of(issues, 'issue-15', SIZES), 'other')
        self.assertEqual(eta.size_of(issues, 'issue-1000', SIZES), 'other')

    def test_median(self):
        self.assertEqual(eta.median([3, 1, 2]), 2)
        self.assertEqual(eta.median([4, 1, 2, 3]), 2)   # the mean of the middle two, rounded down
        self.assertIsNone(eta.median([]))

    def test_under_three_takes_all_and_none_takes_two_hours(self):
        log, issues, _, _ = inputs()
        by = eta.medians(eta.history(log), issues, SIZES)
        self.assertEqual(eta.med_for(by, 'feature'), 5400)
        self.assertEqual(eta.med_for(by, 'defect'), H)   # 2 sessions: the median of all 5
        self.assertEqual(eta.med_for({'all': []}, 'feature'), 2 * H)


class Forecast(unittest.TestCase):
    def setUp(self):
        log, issues, sessions, blk = inputs()
        self.eta, self.held, self.meds = eta.forecast(NOW, sessions, 2, eta.history(log), issues, blk, SIZES)

    def test_running(self):
        self.assertEqual(self.eta['issue-11'], {'end': NOW + 1800, 'over': False, 'median': 5400})
        self.assertEqual(self.eta['issue-12'], {'end': NOW, 'over': True, 'median': H})

    def test_queued_takes_the_slot_free_first(self):
        self.assertEqual(self.eta['issue-13'], {'start': NOW, 'end': NOW + H, 'median': H})

    def test_held_follows_its_blockers(self):
        self.assertEqual([(h['issue'], h['blockers'], h['start'], h['end']) for h in self.held],
                         [(14, [13], NOW + H, NOW + 2 * H), (15, [99], None, None)])
        # 12 runs already, and 16 is not assigned to the bot

    def test_medians(self):
        self.assertEqual(self.meds['feature'], {'median': 5400, 'count': 3})
        self.assertEqual(self.meds['defect'], {'median': None, 'count': 2})
        self.assertEqual(self.meds['enhancement'], {'median': None, 'count': 0})
        self.assertEqual(self.meds['all'], {'median': H, 'count': 5})


class BosunLines(unittest.TestCase):
    """What bosun gives eta.py and reads back: its lines, as the program prints them."""
    IN = [f'N {NOW} 2', *('L ' + x for x in sample('watch', 'issues').splitlines()),
          *('H ' + x for x in sample('watch', 'watch.log').splitlines() if ': started as s' in x or ': finished' in x),
          'J running issue-11 3600', 'J running issue-12 10800', 'J queued issue-13 0',
          'B issue-14 13', 'B issue-15 99', 'B issue-16 13']
    OUT = ['E issue-11 ~10:30', 'E issue-12 over its median', 'E issue-13 ~10:00 → ~11:00',
           'W issue-14 #13 ~11:00 → ~12:00', 'W issue-15 #99 ',
           'M feature 1h30m (3), defect 1h00m (2), all 1h00m (5 sessions)']

    def test_lines(self):
        self.assertEqual(eta.bosun_lines(self.IN, SIZES), self.OUT)

    def test_another_day_is_named(self):
        out = eta.bosun_lines([f'N {NOW - 12 * H} 1', 'J queued issue-1 0', 'J queued issue-2 0'], SIZES)
        self.assertEqual(out, ['E issue-1 ~22:00 → ~Wed 00:00', 'E issue-2 ~Wed 00:00 → ~Wed 02:00',
                               'M all 2h00m, none yet (0 sessions)'])

    def test_the_program(self):
        r = subprocess.run([sys.executable, os.path.join(WEB, 'eta.py'), ' '.join(SIZES)], input='\n'.join(self.IN),
                           capture_output=True, text=True, env={**os.environ, 'TZ': 'UTC', 'LC_ALL': 'C'})
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        self.assertEqual(r.stdout.splitlines(), self.OUT)


if __name__ == '__main__':
    unittest.main()
