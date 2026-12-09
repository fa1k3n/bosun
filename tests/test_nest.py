"""A session's builds under it: which session (and which run of it) a build belongs to, the rows of each group,
which are open, and the filter's rule (the page's, in app.js, follows the same). Hand-written rows."""
import unittest
from unittest import mock

from helpers import NOW, on_samples, server


def row(queue, ident, label, start=None, end=None, enqueued=None):
    r = {'queue': queue, 'id': ident, 'label': label}
    for k, v in (('start', start), ('end', end), ('enqueued', enqueued)):
        if v is not None:
            r[k] = v
    return r


def s(ident, label, start=None, end=None):
    return row('sessions', ident, label, start, end)


def b(ident, label, start=None, end=None, enqueued=None):
    return row('builds', ident, label, start, end, enqueued)


class Nest(unittest.TestCase):
    def test_a_build_sits_under_its_session(self):
        n = server.nest(running=[s(49, 'issue-11', 1000), b(7, 'issue-11/suite', 1200)], queued=[],
                        done=[b(6, 'issue-11/check', 1050, 1100)])
        # the finished build sits under its running session too, in Running
        self.assertEqual(n['running'], [{'key': 'sessions/49', 'builds': ['builds/7', 'builds/6'], 'open': True}])
        self.assertEqual((n['queued'], n['history']), ([], []))

    def test_a_planner_rounds_builds(self):
        n = server.nest(running=[row('plans', 3, 'plan-20', 1000), b(8, 'plan-20/check', 1100)], queued=[], done=[])
        self.assertEqual(n['running'], [{'key': 'plans/3', 'builds': ['builds/8'], 'open': True}])

    def test_the_run_whose_window_holds_its_start(self):
        # issue-5 ran three times: 100..200, 300..400, and from 500 on
        n = server.nest(running=[s(5, 'issue-5', 500), b(13, 'issue-5/c', 550)], queued=[b(14, 'issue-5/d', enqueued=600)],
                        done=[s(3, 'issue-5', 300, 400), b(12, 'issue-5/b', 350, 390), b(11, 'issue-5/a', 150, 160),
                              s(1, 'issue-5', 100, 200)])
        self.assertEqual(n['running'], [{'key': 'sessions/5', 'builds': ['builds/14', 'builds/13'], 'open': True}])
        self.assertEqual(n['history'], [{'key': 'sessions/3', 'builds': ['builds/12'], 'open': False},
                                        {'key': 'sessions/1', 'builds': ['builds/11'], 'open': False}])

    def test_a_build_queued_in_a_run_and_started_after_it(self):
        # no window holds its start: it is the newest run's that began before it
        n = server.nest(running=[], queued=[], done=[b(12, 'issue-5/b', 450, 470), s(3, 'issue-5', 300, 400),
                                                     s(1, 'issue-5', 100, 200)])
        self.assertEqual(n['history'][0], {'key': 'sessions/3', 'builds': ['builds/12'], 'open': False})

    def test_a_build_of_no_session(self):
        n = server.nest(running=[s(49, 'issue-11', 1000), b(7, 'tidy', 1100), b(8, 'issue-77/suite', 1100),
                                 b(9, 'issue-11/early', 900)], queued=[], done=[])
        self.assertEqual([e['key'] for e in n['running']], ['sessions/49', 'builds/7', 'builds/8', 'builds/9'])
        self.assertEqual([e['builds'] for e in n['running']], [[], [], [], []])

    def test_a_running_build_opens_a_finished_session(self):
        n = server.nest(running=[b(7, 'issue-9/suite', 150)], queued=[], done=[s(47, 'issue-9', 100, 200)])
        self.assertEqual(n['history'], [{'key': 'sessions/47', 'builds': ['builds/7'], 'open': True}])
        self.assertEqual(n['running'], [])

    def test_the_filter_keeps_a_matching_build_with_its_session(self):
        entries = [{'key': 'sessions/49', 'builds': ['builds/7', 'builds/6'], 'open': True},
                   {'key': 'sessions/50', 'builds': ['builds/9'], 'open': True},
                   {'key': 'builds/8', 'builds': [], 'open': False}]
        self.assertEqual(server.shown(entries, lambda k: k == 'builds/7'), [('sessions/49', 0), ('builds/7', 1)])
        # a session that matches shows the builds that match, and only those
        self.assertEqual(server.shown(entries, lambda k: k in ('sessions/50', 'builds/8')),
                         [('sessions/50', 0), ('builds/8', 0)])
        self.assertEqual(server.shown(entries, lambda k: True),
                         [('sessions/49', 0), ('builds/7', 1), ('builds/6', 1), ('sessions/50', 0), ('builds/9', 1),
                          ('builds/8', 0)])

    def test_the_kind_picks_the_rows_of_the_groups_and_a_session_brings_its_builds(self):
        # #69: with the Kind filter on session, a session shows with all its builds, and a lone build does not
        entries = [{'key': 'sessions/49', 'builds': ['builds/7', 'builds/6'], 'open': True},
                   {'key': 'builds/8', 'builds': [], 'open': False}]
        session = lambda k: k.startswith('sessions/')
        self.assertEqual(server.shown(entries, lambda k: True, session),
                         [('sessions/49', 0), ('builds/7', 1), ('builds/6', 1)])
        # a word still opens the session on the builds that match
        self.assertEqual(server.shown(entries, lambda k: k == 'builds/7', session), [('sessions/49', 0), ('builds/7', 1)])
        self.assertEqual(server.shown(entries, lambda k: True, lambda k: k.startswith('builds/')), [('builds/8', 0)])


class OnSamples(unittest.TestCase):
    def test_the_page_is_sent_the_nesting(self):
        back = on_samples()
        try:
            with mock.patch('time.time', return_value=NOW):
                st = server.collect()
        finally:
            back()
        n = st['nest']
        self.assertEqual(n['running'][0], {'key': 'sessions/49', 'builds': ['builds/7'], 'open': True})
        self.assertNotIn('builds/7', [e['key'] for e in n['running']])
        h = {e['key']: e for e in n['history']}
        self.assertEqual(h['sessions/47'], {'key': 'sessions/47', 'builds': ['builds/6'], 'open': False})
        self.assertEqual(h['builds/5'], {'key': 'builds/5', 'builds': [], 'open': False})   # tidy: no session


if __name__ == '__main__':
    unittest.main()
