"""The groups of the activity are folded by default, Running open; a heading folds or unfolds its group, and the
choice is kept in the browser, per group (#105). The script's pure parts run in node where it is installed, the rest
read as text, as tests/test_motion.py does."""
import json
import re
import shutil
import subprocess
import unittest

from test_motion import function, read

NODE = shutil.which('node')
GROUPS = ['waits', 'running', 'queued', 'history']


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([function(js, 'foldChoices'), function(js, 'groupShut'), function(js, 'chooseFold')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def shut(self, choices, matched=None):
        matched = matched or {}
        return self.run_js(f'Object.fromEntries({json.dumps(GROUPS)}.map((g) => [g, groupShut(g, {json.dumps(choices)}, '
                           f'!!{json.dumps(matched)}[g])]))')

    def test_a_fresh_page_shows_running_open_and_the_others_folded(self):
        choices = self.run_js('foldChoices(null, null)')
        self.assertEqual(choices, {})
        self.assertEqual(self.shut(choices), {'waits': True, 'running': False, 'queued': True, 'history': True})

    def test_a_click_is_kept_per_group_and_a_reload_reads_it_back(self):
        # a click on History unfolds it, a click on Running folds it; what is kept is read back as the same choices
        kept = self.run_js("JSON.stringify(chooseFold(chooseFold({}, 'history', false), 'running', true))")
        choices = self.run_js(f'foldChoices({json.dumps(kept)}, null)')
        self.assertEqual(self.shut(choices), {'waits': True, 'running': True, 'queued': True, 'history': False})
        # a second click puts it back
        self.assertEqual(self.run_js(f"chooseFold({json.dumps(choices)}, 'history', true)")['history'], True)

    def test_a_group_never_chosen_takes_its_default(self):
        self.assertEqual(self.shut({'queued': False}), {'waits': True, 'running': False, 'queued': False, 'history': True})

    def test_a_group_that_holds_a_match_of_the_filter_is_open(self):
        self.assertEqual(self.shut({'running': True}, {'running': True, 'history': True}),
                         {'waits': True, 'running': False, 'queued': True, 'history': False})

    def test_the_list_kept_before_is_read_as_groups_chosen_shut(self):
        # before #105 the page kept the groups shut by a click, open being the default
        choices = self.run_js('foldChoices(null, \'["running", "history"]\')')
        self.assertEqual(choices, {'running': True, 'history': True})
        self.assertEqual(self.shut(choices), {'waits': True, 'running': True, 'queued': True, 'history': True})
        # the new form, once written, is what counts
        self.assertEqual(self.run_js('foldChoices(\'{"history": false}\', \'["running"]\')'), {'history': False})

    def test_what_is_kept_but_not_a_choice_is_ignored(self):
        for kept in ('"not json', '[1, 2]', '{"running": "yes", "queued": false}', 'null', '7'):
            with self.subTest(kept=kept):
                got = self.run_js(f'foldChoices({json.dumps(kept)}, null)')
                self.assertEqual(got, {'queued': False} if 'queued' in kept else {})


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.html = read('app.js'), read('index.html')

    def test_each_heading_is_a_button_for_its_group(self):
        # a button: a click, Enter or Space folds it, on the phone as on the wide page
        for g in GROUPS:
            self.assertRegex(self.html, r'<button type="button" data-fold="%s" aria-controls="%s"' % (g, g))

    def test_the_choice_is_kept_in_the_browser_under_its_own_key(self):
        self.assertIn("const FOLD_KEY = 'bosun-web.groups'", self.js)
        f = function(self.js, 'fold')
        self.assertIn('chooseFold(', f)
        self.assertIn('localStorage.setItem(FOLD_KEY', f)

    def test_the_page_draws_each_group_from_groupShut_and_says_whether_it_is_open(self):
        s = function(self.js, 'showFolds')
        self.assertIn('groupShut(', s)
        self.assertIn("'aria-expanded'", s)

    def test_the_groups_are_drawn_again_with_the_filter(self):
        d = function(self.js, 'drawTables')
        self.assertIn('narrowing()', d)
        self.assertIn('showFolds(', d)


if __name__ == '__main__':
    unittest.main()
