"""Waits for you (#83): a group at the top of the page holds every finished session that stopped for the owner, until
its piece moves on. Three ways in: its report says so in its first lines (#76), it ended on a review that requests
changes, or the issue's last "[session]" comment starts "[session] waits for the owner". Three ways out: a newer session
of the same label or issue started, the issue's pull request merged, the issue closed. Nothing is kept: it is worked out
each time from the watcher's log, the reports and what the watcher keeps of GitHub (prs.tsv, issues, kpi/comments.json).
The comments' last "[session]" line is kept by kpi.py's pass, with the issue's other marks, read again only when the
issue's updatedAt moves. Stand-ins only; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import NOW, WEB, eta, on_samples, server

import kpi

H = 3600
URL = 'https://github.com/owner/sample/issues/40#issuecomment-1'


def row(label, ident=70, start=NOW - 4 * H, end=NOW - 3 * H, outcome='report', waits=None):
    return {'queue': 'sessions', 'id': ident, 'label': label, 'issue': server.issue_of(label), 'start': start,
            'end': end, 'outcome': outcome, **({'waits': waits} if waits is not None else {})}


def pr(number, state='OPEN', merged=None):
    return {'number': number, 'state': state, 'merged': merged, 'url': f'https://github.com/owner/sample/pull/{number}'}


def wait_comment(t=NOW - 3 * H, first='[session] waits for the owner: which of the two readings? The first is shorter.'):
    return {'session': {'t': t, 'first': first, 'url': URL}}


def for_you(done, starts=(), issues=None, comments=None, prs=None):
    prs = prs or {}
    return server.for_you(done, list(starts), issues or {}, comments or {}, lambda n: prs.get(n), now=NOW)


class WaysIn(unittest.TestCase):
    def test_a_report_that_waits_for_the_owner(self):
        [w] = for_you([row('vsc-93', waits='# vsc-93\n\nWaits for the owner: which colour?\nline 4\n')])
        self.assertEqual((w['label'], w['why'], w['text'], w['stopped']),
                         ('vsc-93', 'report', 'Waits for the owner: which colour?', NOW - 3 * H))
        self.assertIsNone(w['url'])   # no issue, no comment, no pull request

    def test_a_review_that_requests_changes(self):
        [w] = for_you([row('issue-40', outcome='PR #140 changes requested')], prs={40: pr(140)})
        self.assertEqual((w['issue'], w['why'], w['text']), (40, 'changes requested', 'PR #140 changes requested'))
        self.assertEqual((w['url'], w['link']), ('https://github.com/owner/sample/pull/140', 'PR #140'))

    def test_the_issues_last_session_comment(self):
        # the session ended on its report, which does not wait; its last [session] comment does
        [w] = for_you([row('issue-40')], comments={'40': wait_comment()}, prs={40: pr(140)})
        self.assertEqual((w['why'], w['text'], w['url'], w['link']),
                         ('comment', 'waits for the owner: which of the two readings?', URL, 'comment'))

    def test_the_watchers_own_line_of_that_comment(self):
        # the watcher saw the comment and said so ("#40 waits for the owner"): in, even before the comments are read
        [w] = for_you([row('issue-40', outcome='#40 waits for the owner')], prs={40: pr(140)})
        self.assertEqual((w['why'], w['url']), ('comment', 'https://github.com/owner/sample/pull/140'))

    def test_not_in(self):
        self.assertEqual(for_you([
            row('issue-40', outcome='PR #140 approved at 1a2b3c4'),
            row('issue-41', ident=71, outcome='report'),
            # the last [session] comment is not a wait (the owner's word, given by a session)
            row('issue-42', ident=72), row('issue-43', ident=73),
            {**row('issue-44', ident=74), 'queue': 'builds'}],
            comments={'42': wait_comment(first='[session] The owner, 2026-12-09: the first.'),
                      # a wait said before this session began is an earlier session's
                      '43': wait_comment(t=NOW - 5 * H)}), [])


class WaysOut(unittest.TestCase):
    def test_a_newer_session_of_the_same_label_started(self):
        done = [row('vsc-93', waits='waits for the owner')]
        self.assertEqual(len(for_you(done, starts=[{'label': 'vsc-93', 'issue': None, 'start': NOW - 4 * H}])), 1)
        self.assertEqual(for_you(done, starts=[{'label': 'vsc-93', 'issue': None, 'start': NOW - H}]), [])

    def test_a_newer_session_of_the_same_issue_started(self):
        done = [row('issue-40', outcome='PR #140 changes requested')]
        self.assertEqual(for_you(done, starts=[{'label': 'issue-40', 'issue': 40, 'start': NOW - H}]), [])

    def test_a_session_of_the_same_issue_queued_again(self):
        # the owner answered and the piece is queued again: it no longer waits for the owner, though it has not started
        done = [row('issue-40', outcome='PR #140 changes requested')]
        self.assertEqual(for_you(done, starts=[{'id': 90, 'label': 'issue-40', 'issue': 40, 'start': None,
                                                'queued': True}]), [])

    def test_its_pull_request_merged(self):
        done = [row('issue-40', outcome='PR #140 changes requested')]
        self.assertEqual(for_you(done, prs={40: pr(140, 'MERGED', NOW - H)}), [])
        # merged before the session began: an earlier piece's
        self.assertEqual(len(for_you(done, prs={40: pr(140, 'MERGED', NOW - 5 * H)})), 1)

    def test_the_issue_closed(self):
        done = [row('issue-40', outcome='#40 waits for the owner')]
        self.assertEqual(for_you(done, issues={'40': {'state': 'CLOSED'}}), [])
        self.assertEqual(len(for_you(done, issues={'40': {'state': 'OPEN'}})), 1)

    def test_the_newest_stop_first(self):
        got = for_you([row('vsc-1', ident=1, end=NOW - 3 * H, waits='waits for the owner'),
                       row('vsc-2', ident=2, end=NOW - H, waits='waits for the owner')])
        self.assertEqual([w['label'] for w in got], ['vsc-2', 'vsc-1'])


class OneLine(unittest.TestCase):
    def test_the_reports_line_that_waits(self):
        self.assertEqual(server.decision('# 722\n\n**Waits for the owner**: merge #701 first?\nmore\n'),
                         'Waits for the owner: merge #701 first?')
        self.assertEqual(server.decision('## The piece is done but one thing\n\nmore\n'),
                         'The piece is done but one thing')   # its first line, where none says it
        self.assertEqual(server.decision(''), '')

    def test_the_comments_first_sentence(self):
        self.assertEqual(server.first_sentence('[session] waits for the owner: A or B? A is shorter.'),
                         'waits for the owner: A or B?')
        self.assertEqual(server.first_sentence('[session] **Waits for the owner: which of the two.** More.'),
                         'Waits for the owner: which of the two.')
        self.assertEqual(server.first_sentence('[session] waits for the owner, v0.1.2 or v0.2.0'),
                         'waits for the owner, v0.1.2 or v0.2.0')   # a dot inside a word ends no sentence

    def test_one_line_is_short(self):
        self.assertLessEqual(len(server.decision('waits for the owner ' + 'x' * 500)), 200)


class Kept(unittest.TestCase):
    """kpi.py keeps the issue's last [session] comment: its time, first line and link, read with the other marks."""
    TSV = ('2026-12-08T09:00:00Z\towner\t[session] waits for the owner: a choice.\thttps://x/c1\n'
           '2026-12-08T10:00:00Z\tthe-bot\t[started] issue-25 has a slot\thttps://x/c2\n'
           '2026-12-08T11:00:00Z\towner\tThe owner: the first.\thttps://x/c3\n')

    def test_the_last_session_comment(self):
        self.assertEqual(kpi.last_session(self.TSV),
                         {'t': eta.iso_epoch('2026-12-08T09:00:00Z'), 'first': '[session] waits for the owner: a choice.',
                          'url': 'https://x/c1'})
        self.assertIsNone(kpi.last_session('2026-12-08T11:00:00Z\towner\tThe owner: the first.\thttps://x/c3\n'))
        # the marks are as before, with the link beside them
        self.assertEqual([k for _, k in kpi.marks(self.TSV, 'owner', 'the-bot')], ['wait', 'started', 'owner'])

    def test_kept_and_read_again_only_when_needed(self):
        w = tempfile.mkdtemp(prefix='bosun-test-waits-')
        try:
            issues = [{'number': 40, 'state': 'OPEN', 'title': 't', 'milestone': None, 'updatedAt': 'a', 'labels': []},
                      {'number': 41, 'state': 'OPEN', 'title': 't', 'milestone': None, 'updatedAt': 'a', 'labels': []},
                      {'number': 42, 'state': 'CLOSED', 'title': 't', 'milestone': None, 'updatedAt': 'a', 'labels': []}]
            with open(os.path.join(w, 'watch.log'), 'w') as f:   # sessions ran #40 and #42; none ran #41
                f.write('2026-12-08T08:00:00+00:00 issue-40: started as s9; said [started] on #40\n'
                        '2026-12-08T08:00:00+00:00 issue-42: started as s8; said [started] on #42\n')
            asked = []

            def gh(*args):
                if args[0] == 'issue':
                    return json.dumps(issues)
                if args[0] == 'project':
                    return '{"items": []}'
                asked.append(args[2].split('/')[4])
                return self.TSV
            fetch = lambda at: kpi.fetch(w, 'owner/sample', 'the-bot', '/nowhere', now=at, gh=gh, git=lambda *a: True)
            fetch(NOW)
            self.assertEqual(asked, ['40'])   # open, and a session of it ran; outside the milestones of the charts
            with open(os.path.join(w, 'kpi', 'comments.json')) as f:
                kept = json.load(f)
            self.assertEqual(kept['40']['session']['url'], 'https://x/c1')
            self.assertEqual(kept['40']['marks'], [])   # no milestone of the charts: no marks for them
            asked.clear()
            fetch(NOW + 60)
            self.assertEqual(asked, [])   # its updatedAt did not move
        finally:
            shutil.rmtree(w)


class Page(unittest.TestCase):
    """collect() sends the group: a session of the samples ended on a review that requests changes, its issue open."""

    def test_collect_sends_the_group(self):
        back = on_samples()
        try:
            log = server.LOG.get
            # s48 of issue-10 (open, no pull request in the samples) ended on a review that requests changes
            extra = eta.parse_log('2026-12-08T20:30:00+00:00 issue-10: finished (PR #110 changes requested); '
                                  'closed its window\n')
            with mock.patch.object(server.LOG, 'get', lambda: sorted(log() + extra, key=lambda x: x['t'])), \
                    mock.patch('time.time', return_value=NOW):
                server._info_cache.clear()
                s = server.collect()
        finally:
            back()
        # the samples' issue-4 and issue-5 waited too, but their issues are closed
        self.assertEqual([w['label'] for w in s['waits_for_you']], ['issue-10'])
        [w] = s['waits_for_you']
        self.assertEqual((w['queue'], w['id'], w['why'], w['text'], w['link'], w['stopped']),
                         ('sessions', 48, 'changes requested', 'PR #110 changes requested', '#10',
                          eta.iso_epoch('2026-12-08T20:30:00Z')))
        self.assertTrue(w['url'].endswith('/issues/10'))
        # History keeps the row too
        self.assertIn(('sessions', 48), [(r['queue'], r['id']) for r in s['history']])


NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class Group(unittest.TestCase):
    """The page: the group's rows, its amber count, and the tab's title."""

    def run_js(self, expr):
        with open(os.path.join(WEB, 'app.js'), encoding='utf-8') as f:
            js = f.read()
        lib = '\n'.join(re.search(p, js, re.S | re.M).group(0) for p in (
            r'^const esc = .*?;$', r'^function at\(.*?^\}', r'^const ID = .*?;$', r'^const idOf = .*?;$', r'^const name = .*?;$', r'^function issueRef\(.*?^\}', r'^function refOfUrl\(.*?^\}',
            r'^const WHY = .*?;$',
            r'^function waitsRows\(.*?^\}', r'^function waitsCount\(.*?^\}', r'^function tabTitle\(.*?^\}'))
        out = subprocess.run([NODE, '-e', 'const now = () => 1796810400;\n' + lib +
                              f'\nprocess.stdout.write(JSON.stringify({expr}));'], capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_a_row_says_the_decision_links_it_and_when(self):
        got = self.run_js('waitsRows([{queue: "sessions", id: 70, label: "issue-40", why: "comment", '
                          'text: "waits for the owner: <a> or b?", url: "https://x/c1", link: "comment", stopped: 1796799600}])')
        self.assertIn('data-open-job="sessions/70"', got)
        self.assertIn('issue-40', got)
        self.assertIn('waits for the owner: &lt;a&gt; or b?', got)
        self.assertIn('href="https://x/c1"', got)
        self.assertIn('>comment<', got)
        self.assertIn('data-since="1796799600"', got)

    def test_a_row_without_a_link(self):
        got = self.run_js('waitsRows([{queue: "sessions", id: 71, label: "vsc-93", why: "report", text: "which colour?", '
                          'url: null, link: null, stopped: 1796799600}])')
        self.assertNotIn('href', got)

    def test_the_count_is_amber(self):
        self.assertIn('amber', self.run_js('waitsCount(2)'))
        self.assertIn('>2<', self.run_js('waitsCount(2)'))
        self.assertEqual(self.run_js('waitsCount(0)'), '')

    def test_the_tab_title(self):
        self.assertEqual(self.run_js('[tabTitle(2), tabTitle(1), tabTitle(0)]'), ['(2) Bosun', '(1) Bosun', 'Bosun'])

    def test_the_group_is_above_running(self):
        with open(os.path.join(WEB, 'index.html'), encoding='utf-8') as f:
            html = f.read()
        self.assertLess(html.index('data-fold="waits"'), html.index('data-fold="running"'))
        self.assertIn('Waits for you', html)


if __name__ == '__main__':
    unittest.main()
