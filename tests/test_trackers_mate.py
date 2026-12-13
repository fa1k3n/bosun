"""The First Mate and the trackers (#132): a check of Agent delegation reads the repositories the work of each tracker
with mate=on is built in, in their order, each once, and the approvals of each tracker's own bot; BOSUN_DELEGATE_REPOS
is no setting any more. The page links a job to its own tracker. gh is a stand-in that answers from a table; nothing
real is asked."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from helpers import NOW

import delegate  # noqa: E402
import trackers  # noqa: E402
from test_delegate import FakeGh, pr

SINCE = NOW - 3600


class Mate(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'delegate.json')
        with open(os.path.join(self.dir, 'trackers'), 'w') as f:
            f.write('watchbill.tracker=example/watchbill\nwatchbill.label=issue\n'
                    'bosun.tracker=example/bosun\nbosun.issues=off\nbosun.reviews=off\n'
                    'vsc.tracker=example/watchbill-vscode\nvsc.builds_in=example/watchbill-vscode,example/bosun\n'
                    'vsc.bot=vsc-bot\n'
                    'quiet.tracker=example/quiet\nquiet.mate=off\n')
        self.env = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.dir, 'BOSUN_BOT': 'the-bot',
                                                'BOSUN_OWNER': 'the-owner',
                                                'BOSUN_DELEGATE_REPOS': 'old/one old/two'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir)

    def test_the_repositories_are_the_trackers_with_mate_on_and_not_the_old_setting(self):
        self.assertEqual(delegate.repos(), ['example/watchbill', 'example/bosun', 'example/watchbill-vscode'])

    def test_a_check_reads_each_repository_once(self):
        st, _ = delegate.start({}, [], SINCE)
        gh = FakeGh()
        delegate.snapshot(gh, st)
        listed = [a[a.index('-R') + 1] for a in gh.asked if a[:2] == ['pr', 'list']]
        self.assertEqual(listed, ['example/watchbill', 'example/bosun', 'example/watchbill-vscode'])

    def test_an_approval_is_the_trackers_own_bots(self):
        st, _ = delegate.start({}, [], SINCE)
        vsc_ok = {**pr(3), 'latestReviews': [{'author': {'login': 'vsc-bot'}, 'state': 'APPROVED'}]}
        vsc_other = {**pr(4), 'latestReviews': [{'author': {'login': 'the-bot'}, 'state': 'APPROVED'}]}
        gh = FakeGh(prs={'example/watchbill-vscode': [vsc_ok, vsc_other], 'example/watchbill': [pr(7, approved=True)]})
        snap = delegate.snapshot(gh, st)
        self.assertEqual((snap['prs']['watchbill-vscode#3']['approved'], snap['prs']['watchbill-vscode#4']['approved'],
                          snap['prs']['watchbill#7']['approved']), (True, False, True))
        before = json.loads(json.dumps(snap))
        before['prs']['watchbill-vscode#3']['approved'] = False
        self.assertIn('watchbill-vscode#3 approved by vsc-bot', delegate.changes(before, snap))

    def test_the_comments_are_searched_for_each_bot_of_its_repositories(self):
        st, _ = delegate.start({}, [], SINCE)
        gh = FakeGh()
        delegate.snapshot(gh, st)
        qs = [next(x for x in a if x.startswith('q=')) for a in gh.asked if 'search/issues' in a]
        self.assertEqual(len(qs), 2, qs)
        self.assertTrue(qs[0].startswith('q=repo:example/watchbill repo:example/bosun commenter:the-bot '), qs)
        self.assertTrue(qs[1].startswith('q=repo:example/watchbill-vscode commenter:vsc-bot '), qs)


class Page(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, 'trackers'), 'w') as f:
            f.write('watchbill.tracker=example/watchbill\nwatchbill.label=issue\nbosun.tracker=example/bosun\n')
        self.env = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.dir})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir)

    def test_a_job_of_a_tracker_carries_its_tracker_and_its_issues_link(self):
        import server
        for label, want in (('issue-5', ('example/watchbill', 'https://github.com/example/watchbill/issues/5')),
                            ('plan-5', ('example/watchbill', 'https://github.com/example/watchbill/issues/5')),
                            ('issue-5/suite', ('example/watchbill', 'https://github.com/example/watchbill/issues/5')),
                            ('bosun-12', ('example/bosun', 'https://github.com/example/bosun/issues/12')),
                            ('bosun-12/suite', ('example/bosun', 'https://github.com/example/bosun/issues/12')),
                            ('look-727', (None, None))):
            self.assertEqual(server.tracker_of(label), want, label)


if __name__ == '__main__':
    unittest.main()
