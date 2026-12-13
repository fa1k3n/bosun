"""Agent delegation (#113): the watcher checks the three repositories every 4 minutes while it is on, and wakes the
delegate session only on a change, one line "[bosun] <what changed>" a change. These are the rule's pure parts
(web/delegate.py): what a check reads of GitHub, what is a change, when a check is due, what the page is given; the
page's Start, Stop and Check now (they run the fixed `bosun delegate …`); and the header's words and colours, in node.
gh is a stand-in that answers from a table; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import CONFIG, NOW, server
from test_motion import const, function, read

import delegate  # noqa: E402  (helpers puts web/ on the path)

NODE = shutil.which('node')
REPOS = ('example/watchbill', 'example/bosun', 'example/watchbill-vscode')
SINCE = NOW - 3600


def pr(n, mergeable='MERGEABLE', draft=True, checks=('SUCCESS',), approved=False):
    return {'number': n, 'isDraft': draft, 'mergeable': mergeable, 'url': f'https://github.com/example/watchbill/pull/{n}',
            'statusCheckRollup': [{'__typename': 'CheckRun', 'status': 'COMPLETED', 'conclusion': c} for c in checks],
            'latestReviews': [{'author': {'login': 'the-bot'}, 'state': 'APPROVED'}] if approved else []}


def comment(i, login, body, at):
    return {'id': i, 'login': login, 'body': body, 'url': f'https://github.com/example/watchbill/issues/771#c{i}',
            'at': at}


class FakeGh:
    """gh as a table: the open pull requests of each repository, the awaited issues' states, the new issues, the
    items the bot commented on, and their comments."""
    def __init__(self, prs=None, issues=None, new=None, commented=(), comments=None):
        self.prs, self.issues, self.new = prs or {}, issues or {}, new or {}
        self.commented, self.comments = commented, comments or {}
        self.asked = []

    def __call__(self, args):
        self.asked.append(args)
        if args[:2] == ['pr', 'list']:
            return json.dumps(self.prs.get(args[args.index('-R') + 1], []))
        if args[:2] == ['issue', 'view']:
            return json.dumps({'state': self.issues.get(int(args[2]), 'OPEN')})
        if args[:2] == ['issue', 'list']:
            return json.dumps(self.new.get(args[args.index('-R') + 1], []))
        if args[0] == 'api' and 'search/issues' in args:
            return json.dumps({'items': [{'number': n, 'repository_url': f'https://api.github.com/repos/{r}',
                                          'html_url': f'https://github.com/{r}/issues/{n}'} for r, n in self.commented]})
        if args[0] == 'api':
            path = next(a for a in args if a.startswith('repos/'))
            r, n = path.split('/issues/')[0][len('repos/'):], int(path.split('/issues/')[1].split('/')[0])
            return ''.join(json.dumps(c) + '\n' for c in self.comments.get((r, n), []))
        raise AssertionError(f'gh asked {args}')


def iso(t):
    return delegate.iso(t)


def mate_trackers(folder, repos):
    """A trackers file (#132) whose trackers the First Mate watches, these repositories in order."""
    with open(os.path.join(folder, 'trackers'), 'w') as f:
        f.write(''.join(f"{r.split('/')[-1]}.tracker={r}\n" for r in repos))


class Rule(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'delegate.json')
        mate_trackers(self.dir, REPOS)
        self.env = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.dir, 'BOSUN_BOT': 'the-bot',
                                                'BOSUN_OWNER': 'the-owner'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir)

    def started(self, issues=(757, 758)):
        st, err = delegate.start(delegate.load(self.path), list(issues), SINCE)
        self.assertIsNone(err)
        delegate.save(self.path, st)

    def check(self, gh, window=True, t=NOW):
        return delegate.check(self.path, gh, window, t)

    # ---- start, stop, due ----
    def test_start_sets_it_on_with_the_issues_and_stop_sets_it_off(self):
        self.started()
        st = delegate.load(self.path)
        self.assertTrue(st['on'])
        self.assertEqual(st['since'], SINCE)
        self.assertEqual(st['issues'], [757, 758])
        st = delegate.stop(st, NOW)
        self.assertFalse(st['on'])
        self.assertEqual(st['until'], NOW)

    def test_start_is_refused_while_it_is_on(self):
        self.started()
        _, err = delegate.start(delegate.load(self.path), [1], NOW)
        self.assertIn('already on', err)

    def test_the_issues_are_digits_and_spaces_only(self):
        self.assertEqual(delegate.issues_of('757 758'), [757, 758])
        self.assertEqual(delegate.issues_of(''), [])
        for bad in ('757;rm', '757,758', 'abc', '-1', '757\n758', '#757'):
            self.assertIsNone(delegate.issues_of(bad), bad)

    def test_a_check_is_due_every_4_minutes_while_it_is_on(self):
        self.assertFalse(delegate.due({}, NOW))
        self.started()
        st = delegate.load(self.path)
        self.assertTrue(delegate.due(st, NOW))   # never checked
        st['last_check'] = NOW - 100
        self.assertFalse(delegate.due(st, NOW))
        st['last_check'] = NOW - 230   # the watcher's timer runs every 2 minutes: a little early is on time
        self.assertTrue(delegate.due(st, NOW))
        self.assertFalse(delegate.due(delegate.stop(st, NOW), NOW))

    # ---- what a check finds ----
    def test_the_first_check_says_what_needs_acting_on_and_no_more(self):
        self.started()
        gh = FakeGh(prs={'example/watchbill': [pr(769, 'CONFLICTING'), pr(770)], 'example/bosun': [pr(5, checks=('FAILURE',))]},
                    issues={757: 'CLOSED'},
                    new={'example/bosun': [{'number': 113, 'url': 'u', 'createdAt': iso(SINCE + 60)},
                                           {'number': 112, 'url': 'u', 'createdAt': iso(SINCE - 60)}]})
        self.assertEqual(self.check(gh), ['watchbill#769 CONFLICTING', 'bosun#5 checks red', 'watchbill#757 closed',
                                          'new issue bosun#113'])

    def test_a_change_is_said_once(self):
        self.started()
        gh = FakeGh(prs={'example/watchbill': [pr(769), pr(770)]})
        self.assertEqual(self.check(gh), [])
        gh.prs = {'example/watchbill': [pr(769, 'CONFLICTING'), pr(771)]}
        gh.issues = {758: 'CLOSED'}
        self.assertEqual(self.check(gh, t=NOW + 240), ['watchbill#769 CONFLICTING', 'new pull request watchbill#771',
                                                       'watchbill#770 no longer open', 'watchbill#758 closed'])
        self.assertEqual(self.check(gh, t=NOW + 480), [])

    def test_draft_ready_checks_and_the_bots_approval(self):
        self.started()
        gh = FakeGh(prs={'example/watchbill': [pr(769, 'CONFLICTING', checks=('IN_PROGRESS',))]})
        self.check(gh)
        gh.prs = {'example/watchbill': [pr(769, 'MERGEABLE', draft=False, checks=('FAILURE',), approved=True)]}
        self.assertEqual(self.check(gh, t=NOW + 240), ['watchbill#769 merges again', 'watchbill#769 ready for review',
                                                       'watchbill#769 checks red', 'watchbill#769 approved by the-bot'])
        gh.prs = {'example/watchbill': [pr(769, 'MERGEABLE', draft=True, checks=('SUCCESS',))]}
        self.assertEqual(self.check(gh, t=NOW + 480), ['watchbill#769 back to draft', 'watchbill#769 checks green'])

    def test_only_the_owners_comment_after_a_decide_is_an_answer(self):
        self.started()
        c = [comment(1, 'the-bot', '[decide] Which way?\n**Decide** ...', iso(SINCE + 10)),
             comment(2, 'someone', 'b, says I', iso(SINCE + 20)),
             comment(3, 'the-bot', 'not a question', iso(SINCE + 30))]
        gh = FakeGh(commented=[('example/watchbill', 771)], comments={('example/watchbill', 771): c})
        self.assertEqual(self.check(gh), [])
        st = delegate.load(self.path)
        q = {'where': 'watchbill#771', 'url': c[0]['url'], 'title': 'Which way?', 'answered': False}
        self.assertEqual(st['seen']['questions'], [q])
        c += [comment(4, 'the-owner', 'a', iso(SINCE + 300))]
        gh.comments = {('example/watchbill', 771): c}
        self.assertEqual(self.check(gh, t=NOW + 240), [f'answer by the-owner on watchbill#771: {c[0]["url"][:-3]}#c4'])
        self.assertEqual(delegate.load(self.path)['seen']['questions'], [{**q, 'answered': True}])
        self.assertEqual(self.check(gh, t=NOW + 480), [])

    def test_an_answered_question_leaves_the_list_with_the_sessions_reply(self):
        self.started()
        c = [comment(1, 'the-bot', '[decide] Which way?', iso(SINCE + 10)),
             comment(4, 'the-owner', 'a', iso(SINCE + 300)),
             comment(5, 'the-bot', 'Done: a, as you said.', iso(SINCE + 400))]
        gh = FakeGh(commented=[('example/watchbill', 771)], comments={('example/watchbill', 771): c})
        self.check(gh)
        self.assertEqual(delegate.load(self.path)['seen']['questions'], [])
        c.append(comment(6, 'the-bot', '[decide] And now?', iso(SINCE + 500)))
        self.check(gh, t=NOW + 240)
        self.assertEqual([x['title'] for x in delegate.load(self.path)['seen']['questions']], ['And now?'])

    def test_with_no_window_nothing_is_sent_and_the_change_waits(self):
        self.started()
        gh = FakeGh(prs={'example/watchbill': [pr(769)]})
        self.check(gh)
        gh.prs = {'example/watchbill': [pr(769, 'CONFLICTING')]}
        self.assertEqual(self.check(gh, window=False, t=NOW + 240), [])
        st = delegate.load(self.path)
        self.assertIn('the window delegate is not there', st['result'])
        self.assertEqual(st['last_check'], NOW + 240)
        self.assertEqual(self.check(gh, t=NOW + 480), ['watchbill#769 CONFLICTING'])

    def test_a_failed_call_keeps_what_was_seen(self):
        self.started()
        gh = FakeGh(prs={'example/watchbill': [pr(769)]})
        self.check(gh)

        def broken(args):
            raise delegate.GhError('gh: HTTP 502')
        self.assertEqual(self.check(broken, t=NOW + 240), [])
        st = delegate.load(self.path)
        self.assertIn('HTTP 502', st['result'])
        self.assertEqual(st['last_check'], NOW)   # the last check that read GitHub
        self.assertIn('watchbill#769', st['seen']['prs'])

    def test_the_changes_sent_are_kept_for_the_pane_the_newest_last(self):
        self.started()
        self.check(FakeGh(prs={'example/watchbill': [pr(769, 'CONFLICTING')]}))
        sent = delegate.load(self.path)['sent']
        self.assertEqual(sent, [{'t': NOW, 'line': '[bosun] watchbill#769 CONFLICTING'}])

    def test_the_page_is_given_the_state_and_the_window(self):
        self.started()
        self.check(FakeGh(issues={757: 'CLOSED'}))
        p = delegate.page(delegate.load(self.path), True)
        self.assertTrue(p['on'])
        self.assertTrue(p['window'])
        self.assertEqual(p['period'], 240)
        self.assertEqual(p['issues'], [{'where': 'watchbill#757', 'state': 'CLOSED'}, {'where': 'watchbill#758', 'state': 'OPEN'}])
        self.assertEqual(delegate.page({}, False), {'on': False, 'window': False, 'period': 240, 'every': 4,
                                                    'every_from': 'setting', 'autonomy': delegate.autonomy_of({})})

    def test_bosun_delegate_says_the_state_in_words(self):
        self.assertEqual(delegate.show({}, NOW, False).splitlines()[0], 'Mate: off')
        self.started()
        self.check(FakeGh())
        text = delegate.show(delegate.load(self.path), NOW + 120, True)
        self.assertIn('Mate: on since', text)
        self.assertIn('checked 2m ago', text)
        self.assertIn('watchbill#757 open', text)


class Page(unittest.TestCase):
    """The page's buttons run the fixed `bosun delegate …` with the token, and nothing given as free text."""
    def setUp(self):
        with open(os.path.join(CONFIG, 'web.env'), 'w') as f:
            f.write('BOSUN_WEB_TOKEN=secret\n')

    def tearDown(self):
        os.remove(os.path.join(CONFIG, 'web.env'))

    def run_(self, action, body=b'', auth='Bearer secret'):
        p = mock.MagicMock()
        p.communicate.return_value = ('done', None)
        p.returncode = 0
        with mock.patch.object(server.subprocess, 'Popen', return_value=p) as popen:
            code, obj = server.delegate_action(auth, action, body, '10.0.0.2')
        return code, obj, popen

    def test_start_runs_bosun_delegate_start_with_the_issues(self):
        code, _, popen = self.run_('start', b'{"issues": "757 758"}')
        self.assertEqual(code, 200)
        self.assertEqual(popen.call_args[0][0], [server.BOSUN, 'delegate', 'start', '757', '758'])

    def test_check_and_stop_run_their_command(self):
        for a in ('check', 'stop'):
            code, _, popen = self.run_(a)
            self.assertEqual(code, 200)
            self.assertEqual(popen.call_args[0][0], [server.BOSUN, 'delegate', a])

    def test_issues_other_than_digits_and_spaces_are_refused(self):
        for body in (b'{"issues": "757; rm -rf ~"}', b'{"issues": 757}', b'not json', b'{"issues": "--help"}'):
            code, obj, popen = self.run_('start', body)
            self.assertEqual(code, 400, body)
            popen.assert_not_called()

    def test_without_the_token_nothing_runs(self):
        code, _, popen = self.run_('check', auth='Bearer wrong')
        self.assertEqual(code, 401)
        popen.assert_not_called()

    def test_the_state_carries_the_delegation(self):
        from helpers import on_samples
        back = on_samples()
        try:
            with mock.patch.object(server, 'DELEGATE', os.path.join(tempfile.mkdtemp(), 'none.json')):
                s = server.collect()
        finally:
            back()
        self.assertEqual(s['delegate'], {'on': False, 'window': False, 'period': 240, 'every': 4, 'every_from': 'setting',
                                         'autonomy': delegate.autonomy_of({})})


@unittest.skipUnless(NODE, 'node is not installed')
class Header(unittest.TestCase):
    """The header shows Agent delegation as a small agent symbol beside the live dot (the owner, on #114): green when on,
    grey and ghosted (an outline, low opacity) when off, amber where a check is late, red where the window is gone; the
    words in its tooltip and aria-label alone; the open questions as a badge on it."""
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([function(js, 'dur'), function(js, 'delegateMark'), const(js, 'DELEGATE_COLOUR'),
                             function(js, 'delegateIcon'),
                             function(js, 'issuesOk')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def mark(self, d, t=NOW):
        return self.run_js(f'delegateMark({json.dumps(d)}, {t})')

    def on(self, **more):
        return {'on': True, 'window': True, 'period': 240, 'since': NOW - 3600, 'last_check': NOW - 120, **more}

    def test_off_is_grey(self):
        self.assertEqual(self.mark({'on': False, 'window': False, 'period': 240}),
                         {'label': 'Mate: off', 'state': 'off', 'count': 0})

    def test_on_is_green_and_the_words_are_its_label(self):
        q = [{'where': 'watchbill#771', 'url': 'u'}]
        self.assertEqual(self.mark(self.on(questions=q)),
                         {'label': 'Mate: on · checked 2m ago · 1 question open', 'state': 'on', 'count': 1})
        self.assertEqual(self.mark(self.on(questions=q * 2))['label'],
                         'Mate: on · checked 2m ago · 2 questions open')
        m = self.mark(self.on(questions=[{'where': 'watchbill#771', 'url': 'u', 'answered': True}]))
        self.assertEqual((m['label'], m['count']), ('Mate: on · checked 2m ago', 0))   # answered: waits for the reply
        self.assertEqual(self.mark(self.on(last_check=None, since=NOW - 100)),
                         {'label': 'Mate: on · not checked yet', 'state': 'on', 'count': 0})

    def test_amber_where_a_check_is_late(self):
        self.assertEqual(self.mark(self.on(last_check=NOW - 481))['state'], 'late')

    def test_red_where_the_window_is_gone_while_it_is_on(self):
        m = self.mark(self.on(window=False, last_check=NOW - 481))
        self.assertEqual(m['state'], 'gone')
        self.assertIn('window is gone', m['label'])

    def test_the_symbol_is_filled_when_on_an_outline_when_off_and_coloured_by_its_state(self):
        icon = lambda st, n=0: self.run_js(f'delegateIcon({json.dumps(st)}, {n})')
        on, off, late, gone = icon('on'), icon('off'), icon('late'), icon('gone')
        self.assertIn('<svg', on)
        self.assertIn('#34d399', on)        # the live dot's green
        self.assertIn('#f59e0b', late)      # amber
        self.assertIn('#f43f5e', gone)      # red
        self.assertIn('#64748b', off)       # grey
        self.assertIn('opacity:0.5', off)   # ghosted
        self.assertNotIn('opacity', on)
        self.assertIn('data-head fill="none"', off)
        self.assertIn('data-head fill="currentColor"', on)
        self.assertNotIn('data-badge', on)
        self.assertIn('>2<', icon('on', 2))
        self.assertIn('data-badge', icon('on', 2))
        self.assertIn('>9+<', icon('on', 12))

    def test_the_field_of_issues_takes_digits_and_spaces_only(self):
        self.assertTrue(self.run_js("issuesOk('757 758')"))
        self.assertTrue(self.run_js("issuesOk('')"))
        for bad in ('757;x', '757,758', 'abc', '#757'):
            self.assertFalse(self.run_js(f'issuesOk({json.dumps(bad)})'), bad)

    def test_the_symbol_sits_beside_the_live_dot_with_no_words(self):
        html = read('index.html')
        m = re.search(r'<span class="ml-auto[^"]*">(.*?)</span>\n</header>', html, re.S)
        self.assertIsNotNone(m)
        self.assertIn('id="delegate"', m.group(1))
        self.assertLess(m.group(1).index('id="delegate"'), m.group(1).index('id="dot"'))
        button = re.search(r'<button[^>]*id="delegate"[^>]*>(.*?)</button>', html, re.S)
        self.assertIn('aria-label="Mate: off"', button.group(0))
        self.assertNotRegex(re.sub(r'<[^>]+>', '', button.group(1)).strip(), r'\w')   # no words, the symbol alone
        js = read('app.js')
        for what in ("'/api/delegate/'", 'renderDelegatePane', 'data-delegate-act', "setAttribute('aria-label'"):
            self.assertIn(what, js)


if __name__ == '__main__':
    unittest.main()
