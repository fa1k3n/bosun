"""The charts of quality (#45), on hand-written samples in tests/samples/kpi: a project's item list, the issues, a
watcher's log, the comments' first lines, a plan's ref, prs.tsv. The defects by the release found in, the stops and
their ends, before and during the build, the lead time, per milestone, and the watcher's 15-minute cache of the
project."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from helpers import NOW, eta, on_samples, sample, server

import kpi

T0 = 1796700000   # the plan's first record
H = 3600


def comments():
    return {n: {'updated': 'x', 'marks': kpi.marks(sample('kpi', f'comments-{n}.tsv'), 'owner', 'the-bot')}
            for n in ('25', '31')}


def found():
    issues = kpi.trim_issues(json.loads(sample('kpi', 'issues.json')))
    items = kpi.trim_items(json.loads(sample('kpi', 'items.json')), 'owner/sample',
                           {i['number']: i['state'] for i in issues})
    return issues, {'t': NOW - 60, 'items': items}


def quality():
    issues, f = found()
    plans = {p: kpi.parse_plan(sample('kpi', f'plan-{p}.txt')) for p in ('26-sample-plan', 'issue-26')}
    return kpi.quality(eta.parse_log(sample('kpi', 'watch.log')), issues, f, comments(), plans,
                       server.parse_prs(sample('kpi', 'prs.tsv')), NOW)


class Kept(unittest.TestCase):
    def test_the_project_keeps_the_repositorys_defects_and_five_fields(self):
        issues, f = found()
        self.assertEqual([i['number'] for i in f['items']], [21, 22, 23, 24, 28, 29])
        self.assertEqual(f['items'][1], {'number': 22, 'state': 'OPEN', 'found_in': '0.13.0',
                                         'labels': ['product', 'defect'], 'milestone': '0.14.0'})
        self.assertIsNone(f['items'][3]['found_in'])
        self.assertNotIn('body', json.dumps(f))

    def test_the_issues_keep_milestone_and_title(self):
        issues, _ = found()
        self.assertEqual(issues[4], {'number': 25, 'state': 'CLOSED', 'title': 'A sample feature built by a session',
                                     'milestone': '0.14.0', 'updated': '2026-12-08T15:00:00Z',
                                     'labels': ['feature', 'product']})
        self.assertIsNone(issues[3]['milestone'])

    def test_marks_of_the_comments(self):
        e = eta.iso_epoch
        self.assertEqual(comments()['25']['marks'], [
            [e('2026-12-08T08:00:10Z'), 'started'], [e('2026-12-08T09:00:00Z'), 'wait'],
            [e('2026-12-08T11:00:00Z'), 'owner'], [e('2026-12-08T12:00:05Z'), 'started']])
        # as a session of 0.13.0 wrote its wait, and the owner's word given by a session
        self.assertEqual([k for _, k in comments()['31']['marks']], ['wait', 'owner'])

    def test_a_plans_records_their_roles_and_questions(self):
        recs = kpi.parse_plan(sample('kpi', 'plan-26-sample-plan.txt'))
        self.assertEqual([(r['kind'], r['role'], r['count']) for r in recs if r['kind'] != 'stamp'], [
            ('questions', 'planner', 3), ('answers', 'planner', 0), ('questions', 'tester', 1),
            ('needs_person', 'tester', 0), ('answers', 'tester', 0), ('needs_person', 'coder', 0), ('removed', None, 0)])
        self.assertEqual(kpi.plan_issue('26-sample-plan', recs), 26)
        self.assertEqual(kpi.parse_plan(sample('kpi', 'plan-issue-26.txt'))[-1]['kind'], 'removed')


class Defects(unittest.TestCase):
    def test_per_release_in_version_order_open_and_closed(self):
        d = quality()['defects']
        self.assertEqual(d['releases'], ['0.9.1', '0.10.0', '0.12.0', '0.13.0'])
        self.assertEqual(d['open'], [0, 0, 0, 1])
        self.assertEqual(d['closed'], [1, 1, 1, 1])
        self.assertEqual((d['without'], d['asked']), (1, NOW - 60))

    def test_a_bar_lists_its_issues_with_titles(self):
        q = quality()
        self.assertEqual(q['lists']['defects/0.13.0/open'], [22])
        self.assertEqual(q['lists']['defects/0.13.0/closed'], [23])
        self.assertEqual(q['titles']['22'], 'A sample defect still open')


class Stops(unittest.TestCase):
    def test_a_sessions_stop_ends_at_the_owners_comment(self):
        ev = kpi.session_events(eta.parse_log(sample('kpi', 'watch.log')), comments())
        s = {x['issue']: x for x in kpi.session_stops(ev)}
        # 25: the comment at 09:00, its log line at 09:01 is the same stop; the owner answers at 11:00, before the start
        self.assertEqual((s[25]['from'], s[25]['to']), (eta.iso_epoch('2026-12-08T09:00:00Z'), eta.iso_epoch('2026-12-08T11:00:00Z')))
        # 30: from the log alone, and still waiting
        self.assertEqual((s[30]['from'], s[30]['to']), (eta.iso_epoch('2026-12-09T07:00:00Z'), None))
        self.assertEqual(sorted(s), [25, 30, 31])

    def test_a_stop_ends_at_the_next_start_where_no_owner_comment_comes_first(self):
        log = eta.parse_log('2026-12-08T09:00:00+00:00 issue-40: finished (#40 waits for the owner); closed its window\n'
                            '2026-12-08T10:00:00+00:00 issue-40: started as s9; said [started] on #40\n')
        late = {'40': {'marks': [[eta.iso_epoch('2026-12-08T10:30:00Z'), 'owner']]}}
        [s] = kpi.session_stops(kpi.session_events(log, late))
        self.assertEqual(s['to'] - s['from'], H)

    def test_a_stop_still_open_ends_at_the_merge(self):
        issues, f = found()
        log = eta.parse_log('2026-12-08T08:00:00+00:00 issue-25: started as s30; said [started] on #25\n'
                            '2026-12-08T13:30:00+00:00 issue-25: finished (#25 waits for the owner); closed its window\n')
        [k] = kpi.quality(log, issues, f, {}, {}, server.parse_prs(sample('kpi', 'prs.tsv')), NOW)['stops']['kpis']
        self.assertEqual((k['milestone'], k['stopped'], k['open']), ('0.14.0', 1.5 * H, 0))   # merged at 15:00

    def test_a_plans_stops_before_and_during_the_build(self):
        build, stops, questions = kpi.plan_figures(kpi.parse_plan(sample('kpi', 'plan-26-sample-plan.txt')))
        self.assertEqual(build, T0 + 20000)
        self.assertEqual([(s['role'], s['from'], s['to'], s['during']) for s in stops], [
            ('planner', T0 + 1000, T0 + 4600, False), ('tester', T0 + 21000, T0 + 22800, True),
            ('coder', T0 + 23000, T0 + 25000, True)])
        self.assertEqual([(q['role'], q['n'], q['during']) for q in questions], [('planner', 3, False), ('tester', 1, True)])


class PerMilestone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        q = quality()
        cls.s = q['stops']
        cls.k = {x['milestone']: x for x in q['stops']['kpis']}
        cls.q = q

    def test_a_plan_removed_after_its_build_keeps_its_stops(self):
        self.assertEqual(self.k['0.15.0']['stops'], 2)   # plan-26-sample-plan ends with "plan remove"

    def test_the_milestones_from_0_13_0_in_order(self):
        self.assertEqual(self.s['milestones'], ['0.13.0', '0.14.0', '0.15.0'])

    def test_the_share_of_questions_before_the_build(self):
        self.assertEqual((self.k['0.15.0']['before'], self.k['0.15.0']['questions'], self.k['0.15.0']['share']), (3, 4, 0.75))
        self.assertEqual(self.k['0.14.0']['share'], 0.0)   # a session's wait is a question during the build

    def test_stops_during_the_build_per_piece_and_the_median_time(self):
        k = self.k['0.14.0']
        self.assertEqual((k['pieces'], k['stops'], k['per_piece'], k['open']), (3, 2, 2 / 3, 1))
        # the median of the pieces that stopped (23 did not): 25 stopped 2 hours; 30 has waited 3 hours by now
        self.assertEqual((k['stopped'], k['stopped_pieces']), ((2 * H + 3 * H) / 2, 2))
        k = self.k['0.15.0']
        self.assertEqual((k['pieces'], k['stops'], k['per_piece'], k['stopped']), (1, 2, 2.0, 1800 + 2000))
        self.assertEqual((self.k['0.13.0']['pieces'], self.k['0.13.0']['stopped']), (1, 2 * H))

    def test_the_lead_time_by_label(self):
        self.assertEqual(self.k['0.14.0']['lead']['feature'], {'median': 7 * H, 'count': 1})   # 08:00 to 15:00
        self.assertEqual(self.k['0.14.0']['lead']['defect'], {'median': None, 'count': 0})
        self.assertEqual(self.k['0.15.0']['lead']['enhancement'], {'median': 10000, 'count': 1})   # tester to merge

    def test_stops_by_role(self):
        self.assertEqual(self.s['roles'], ['planner', 'tester', 'coder', 'session'])
        self.assertEqual(self.s['by_role'], {'planner': [0, 0, 1], 'tester': [0, 0, 1], 'coder': [0, 0, 1],
                                             'session': [1, 2, 0]})
        self.assertEqual(self.q['lists']['stops/0.14.0/session'], [25, 30])

    def test_where_the_history_reaches(self):
        r = self.q['reach']
        self.assertEqual((r['log'], r['comments_from'], r['plans']),
                         (eta.iso_epoch('2026-12-08T07:00:00Z'), '0.13.0', T0 + 10))   # the first stamp


class Cache(unittest.TestCase):
    """The watcher's pass: the project at most every 15 minutes, the last good copy kept, comments read again only
    when an issue's updatedAt moves, and nothing written with -n."""
    def setUp(self):
        self.w = tempfile.mkdtemp(prefix='bosun-test-kpi-')
        self.asked, self.fail, self.issues = [], False, json.loads(sample('kpi', 'issues.json'))

    def tearDown(self):
        shutil.rmtree(self.w)

    def gh(self, *args):
        self.asked.append(args[:2] if args[0] != 'api' else ('api', args[2].split('/')[4]))
        if args[0] == 'issue':
            return json.dumps(self.issues)
        if args[0] == 'project':
            if self.fail:
                raise RuntimeError('no scope')
            return sample('kpi', 'items.json')
        n = args[2].split('/')[4]
        return sample('kpi', f'comments-{n}.tsv') if n in ('25', '31') else ''

    def fetch(self, at, dry=False):
        self.asked.clear()
        return kpi.fetch(self.w, 'owner/sample', 'the-bot', '/nowhere', dry=dry, now=at, gh=self.gh,
                         git=lambda *a: True)

    def kept(self, name):
        with open(os.path.join(self.w, 'kpi', name)) as f:
            return json.load(f)

    def test_the_project_at_most_every_15_minutes(self):
        self.fetch(NOW)
        self.assertIn(('project', 'item-list'), self.asked)
        self.assertEqual(sorted(n for a, n in self.asked if a == 'api'), ['21', '22', '23', '25', '26', '30', '31'])
        self.fetch(NOW + 14 * 60)
        self.assertEqual(self.asked, [('issue', 'list')])
        self.fetch(NOW + 15 * 60)
        self.assertIn(('project', 'item-list'), self.asked)

    def test_a_failed_call_keeps_the_last_good_copy(self):
        self.fetch(NOW)
        self.fail = True
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.fetch(NOW + 900)
        self.assertIn('the last copy is kept', err.getvalue())
        f = self.kept('found-in.json')
        self.assertEqual((f['t'], len(f['items'])), (NOW, 6))

    def test_comments_read_again_when_updated_moves(self):
        self.fetch(NOW)
        self.issues[4]['updatedAt'] = '2026-12-09T09:00:00Z'
        self.fetch(NOW + 120)
        self.assertEqual([n for a, n in self.asked if a == 'api'], ['25'])
        self.assertEqual(self.kept('comments.json')['25']['updated'], '2026-12-09T09:00:00Z')
        self.assertEqual(len(self.kept('comments.json')['31']['marks']), 2)

    def test_dry_writes_nothing(self):
        said = self.fetch(NOW, dry=True)
        self.assertFalse(os.path.exists(os.path.join(self.w, 'kpi')))
        self.assertEqual(said[0], '11 issues with their milestones and titles')


class Page(unittest.TestCase):
    def test_collect_sends_the_quality_charts(self):
        back = on_samples()
        try:
            with mock.patch('time.time', return_value=NOW):
                s = server.collect()
        finally:
            back()
        q = s['charts']['quality']
        self.assertEqual((q['defects']['releases'], q['stops']['milestones']), ([], []))

    def test_the_page_draws_both_charts_and_a_bars_pane(self):
        with open(os.path.join(os.path.dirname(server.__file__), 'app.js')) as f:
            js = f.read()
        for text in ('Defects by release found in', 'Stops for a person', 'data-kpi', "'kpi/'"):
            self.assertTrue(text in js, f'app.js has no {text}')


if __name__ == '__main__':
    unittest.main()
