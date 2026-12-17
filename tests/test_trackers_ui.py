"""Settings → Trackers on the page (#132): a card per tracker and the chosen one's settings, its brief in an editor,
Connect with GitHub (the device flow's code and link, then the repositories the account sees), the account's scopes and
Disconnect; and each job's tracker on its row and in its pane. CI has no browser: the script is read as text, and its
pure parts run in node, as test_motion.py runs them."""
import json
import re
import shutil
import subprocess
import unittest

from test_motion import const, function, read

NODE = shutil.which('node')


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.html, cls.css = read('app.js').replace('async function ', 'function '), read('index.html'), read('app.css')

    def test_settings_has_a_section_of_trackers_beside_backends(self):
        s = function(self.js, 'renderSettings')
        self.assertIn('data-section="trackers"', s)
        self.assertIn('href="#settings/trackers"', s)
        self.assertIn('renderTrackers(', s)
        self.assertIn("'trackers'", function(self.js, 'fromHash'))

    def test_the_trackers_are_patched_live(self):
        r = function(self.js, 'renderTrackers')
        self.assertIn('morph(', r)
        self.assertNotIn('.innerHTML =', r)
        self.assertIn('max-md:grid-cols-1', r)   # on a phone the cards stand over the settings

    def test_a_card_says_its_name_kind_repository_and_account(self):
        c = function(self.js, 'trackerCard')
        for text in ('GITHUB_MARK', 't.tracker', 'accountOf(', 'not connected', 'data-tracker='):
            self.assertIn(text, c)

    def test_the_settings_of_the_chosen_one_are_the_keys_of_trackers_py(self):
        f = function(self.js, 'trackerSettings')
        for key in ('issues', 'reviews'):
            self.assertIn(f"trackerToggle(t, '{key}'", f)
        self.assertNotIn('mate', f)   # the First Mate left Bosun (#143)
        self.assertIn('data-tracker-set="${k}"', function(self.js, 'trackerToggle'))
        for key in ('bot', 'builds_in', 'needs', 'label', 'command'):
            self.assertIn(f"text('{key}'", f)
        self.assertIn('data-tracker-set="${k}"', f)
        for text in ('Disconnect', 'Remove', 'data-tracker-remove-go', 'scopes', 'active'):
            self.assertIn(text, f)

    def test_the_command_its_sessions_run_says_what_is_replaced_and_that_none_queues_nothing(self):
        f = function(self.js, 'trackerSettings')
        for text in ("row('command'", '{brief}', '{n}', '{repo}', 'nothing is queued'):
            self.assertIn(text, f)
        self.assertIn('no command', function(self.js, 'trackerCard'))
        self.assertNotIn('First Mate', function(self.js, 'trackerCard'))

    def test_the_brief_is_shown_and_saved(self):
        b = function(self.js, 'briefEditor')
        for text in ('<textarea', 'data-brief-save', '{n}', '{repo}', 'not there yet'):
            self.assertIn(text, b)
        self.assertIn("'/api/tracker/brief'", function(self.js, 'saveBrief'))

    def test_each_change_posts_with_the_token(self):
        a = function(self.js, 'trackerAct')
        self.assertIn("'/api/tracker/' + act", a)
        self.assertIn("await ask('POST', '/api/tracker/' + act, t, body)", a)
        self.assertIn('forgetToken()', a)
        self.assertIn('await ask(method, path, t', function(self.js, 'ghAsk'))

    def test_connect_with_github_and_nothing_of_later_kinds_but_a_line(self):
        r = function(self.js, 'renderTrackers')
        self.assertIn('Connect with GitHub', r)
        self.assertIn('GITHUB_MARK', r)
        self.assertIn('more later', r)
        self.assertNotIn('Connect with GitLab', self.js)
        self.assertNotIn('Connect with Jira', self.js)
        p = function(self.js, 'connectPanel')
        for text in ('s.code', 's.url', 'data-connect-copy', 'data-connect-cancel', 'data-repo-pick', 'data-connect-add'):
            self.assertIn(text, p)

    def test_githubs_mark_unmodified_in_white_on_the_dark_page(self):
        m = const(self.js, 'GITHUB_MARK')
        self.assertIn('viewBox="0 0 24 24"', m)
        self.assertIn('fill="#ffffff"', m)
        self.assertIn('M10.226 17.284c-2.965-.36-5.054-2.493-5.054-5.256', m)   # primer/octicons' mark-github-24
        self.assertNotIn('transform', m)

    def test_a_jobs_row_and_its_pane_name_its_tracker(self):
        self.assertIn('issueRef(', const(self.js, 'name'))
        self.assertIn('refOfUrl(', function(self.js, 'renderDetail'))
        self.assertIn('refOfUrl(', function(self.js, 'waitsRows'))

    def test_the_stylesheet_has_the_classes(self):
        self.assertIn('font-mono', function(self.js, 'connectPanel'))
        self.assertIn('tracking-[0.3em]', function(self.js, 'connectPanel'))
        self.assertIn('tracking-\\[0\\.3em\\]', self.css)


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([function(js, 'issueRef'), function(js, 'refOfUrl'), function(js, 'accountOf'),
                             function(js, 'connectText'), function(js, 'builtInAfter'), function(js, 'addBody')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_a_jobs_issue_in_its_tracker(self):
        for j, want in (({'label': 'issue-12', 'tracker': 'fa1k3n/watchbill'}, 'fa1k3n/watchbill#12'),
                        ({'label': 'bosun-7/suite', 'tracker': 'fa1k3n/bosun'}, 'fa1k3n/bosun#7'),
                        ({'label': 'plan-3', 'tracker': 'fa1k3n/watchbill'}, 'fa1k3n/watchbill#3'),
                        ({'label': 'look-727', 'tracker': None}, ''), ({'label': 'home'}, '')):
            self.assertEqual(self.run_js(f'issueRef({json.dumps(j)})'), want, j)

    def test_the_link_text_of_an_issue(self):
        self.assertEqual(self.run_js('refOfUrl("https://github.com/fa1k3n/bosun/issues/12", "#12")'), 'fa1k3n/bosun#12')
        self.assertEqual(self.run_js('refOfUrl("https://github.com/fa1k3n/bosun/pull/3", "PR #3")'), 'PR #3')
        self.assertEqual(self.run_js('refOfUrl(null, "#12")'), '#12')

    GH = {'accounts': [{'login': 'owner', 'active': True, 'state': 'success', 'scopes': ['repo', 'gist']},
                       {'login': 'the-bot', 'active': False, 'state': 'success', 'scopes': ['repo']}], 'active': 'owner'}

    def test_the_account_of_a_tracker(self):
        self.assertEqual(self.run_js(f'accountOf({{account: "the-bot"}}, {json.dumps(self.GH)})'),
                         {'login': 'the-bot', 'connected': True, 'active': False, 'scopes': ['repo']})
        self.assertEqual(self.run_js(f'accountOf({{account: "gone"}}, {json.dumps(self.GH)})'),
                         {'login': 'gone', 'connected': False, 'active': False, 'scopes': []})
        self.assertEqual(self.run_js('accountOf({account: "owner"}, null)'),
                         {'login': 'owner', 'connected': None, 'active': False, 'scopes': []})

    def test_what_the_connect_panel_says(self):
        t = lambda s: self.run_js(f'connectText({json.dumps(s)})')
        self.assertEqual(t({'state': 'starting'})['text'], 'Starting gh…')
        w = t({'state': 'waiting', 'code': 'ABCD-1234', 'url': 'https://github.com/login/device'})
        self.assertEqual((w['busy'], w['code']), (True, True))
        d = t({'state': 'done', 'account': 'the-bot', 'active': 'owner'})
        self.assertEqual((d['busy'], d['done']), (False, True))
        self.assertIn('the-bot', d['text'])
        self.assertIn('owner', d['text'])
        f = t({'state': 'failed', 'error': 'gh ended with status 1'})
        self.assertEqual((f['busy'], f['tone']), (False, 'bad'))
        self.assertIn('gh ended with status 1', f['text'])
        self.assertEqual(t({'state': 'timed out', 'error': 'x'})['tone'], 'bad')
        self.assertEqual(t({'state': 'cancelled'})['busy'], False)

    def test_where_its_work_is_built_picked(self):
        self.assertEqual(self.run_js('builtInAfter(["a/b"], "c/d", true)'), ['a/b', 'c/d'])
        self.assertEqual(self.run_js('builtInAfter(["a/b", "c/d"], "a/b", false)'), ['c/d'])
        self.assertEqual(self.run_js('builtInAfter(["a/b"], "a/b", true)'), ['a/b'])

    def test_the_add_of_the_repositories_picked(self):
        self.assertEqual(self.run_js('addBody("the-bot", "a/b", [])'),
                         {'repo': 'a/b', 'set': {'builds_in': 'a/b', 'account': 'the-bot'}})
        self.assertEqual(self.run_js('addBody("the-bot", "a/b", ["c/d", "a/b"])'),
                         {'repo': 'a/b', 'set': {'builds_in': 'c/d,a/b', 'account': 'the-bot'}})


if __name__ == '__main__':
    unittest.main()
