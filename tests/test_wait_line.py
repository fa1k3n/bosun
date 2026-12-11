"""A running row's wait is one line cut with … at the row's width, whole on hover and in the session's pane, and the
warning mark beside a resource's line is in proportion to it (#102). The script's pure parts run in node where it is
installed; the rest is read as text, as tests/test_motion.py does."""
import json
import re
import shutil
import subprocess
import unittest

from test_motion import const, function, read

NODE = shutil.which('node')
LONG = 'until gh pr checks 753 --watch --interval 30 && gh pr view 753 --json reviews,statusCheckRollup; do sleep 15; done'
LONG_HTML = LONG.replace('&', '&amp;')


def classes(html):
    """The classes of the first element of a piece of HTML."""
    return re.search(r'class="([^"]*)"', html).group(1).split()


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([const(js, 'esc'), function(js, 'waitNote'), function(js, 'withWait'), function(js, 'badge')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_WAIT_the_rows_line_is_cut_at_the_rows_width_and_whole_on_hover(self):
        html = self.run_js(f'waitNote({{cmd: {json.dumps(LONG)}, since: 1}})')
        c = classes(html)
        # a block of its own that asks its cell for a fixed width, not its length, and fills the width the row gives it
        for k in ('block', 'w-48', 'max-md:w-28', 'min-w-full', 'truncate'):
            self.assertIn(k, c)
        self.assertNotIn('max-w-2xl', c)
        self.assertIn(f'title="{LONG_HTML}"', html)

    def test_WAIT_the_panes_line_is_whole(self):
        html = self.run_js(f'waitNote({{cmd: {json.dumps(LONG)}, since: 1}}, true)')
        c = classes(html)
        for k in ('truncate', 'w-48', 'max-w-2xl', 'whitespace-nowrap'):
            self.assertNotIn(k, c)
        self.assertIn('break-words', c)
        self.assertIn(f'on {LONG_HTML}', html)
        self.assertEqual(self.run_js('[waitNote(null, true), waitNote(undefined)]'), ['', ''])

    def test_WAIT_the_line_goes_under_the_last_cell_after_its_stop(self):
        got = self.run_js('withWait(["a", "<span class=\\"flex\\">p<button>Stop</button></span>"], {cmd: "x", since: 1})')
        self.assertEqual(got[0], 'a')
        self.assertTrue(got[1].startswith('<span class="flex">p<button>Stop</button></span><span'), got[1])
        self.assertIn('on x', got[1])
        self.assertEqual(self.run_js('withWait(["a", "b"], undefined)'), ['a', 'b'])

    def test_MARK_beside_a_resources_line_is_smaller_with_its_sign_scaled(self):
        small = classes(self.run_js('badge({level: "warn", text: "w"}, true)'))
        for k in ('h-3', 'w-3', 'text-[7.5px]', 'ml-1.5'):
            self.assertIn(k, small)
        for k in ('h-4', 'w-4', 'text-[10px]'):
            self.assertNotIn(k, small)
        # the queues' heading keeps #80's mark
        big = classes(self.run_js('badge({level: "over", text: "w"})'))
        for k in ('h-4', 'w-4', 'text-[10px]', 'ml-1.5'):
            self.assertIn(k, big)


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.css = read('app.js'), read('app.css')

    def test_WAIT_a_running_row_carries_its_wait_below_its_state_and_stop(self):
        self.assertNotIn('waitNote', function(self.js, 'runningCells'))
        self.assertIn('withWait(withStop(runningCells(x), x), x.j.wait)', function(self.js, 'drawTables'))

    def test_WAIT_the_pane_says_it_whole_under_its_state(self):
        d = function(self.js, 'renderDetail')
        rows = re.findall(r"\['([A-Z][a-z ]+)',", d)
        self.assertEqual(rows[rows.index('State') + 1], 'Waits on')
        self.assertIn("['Waits on', waitNote(d.wait, true)]", d)

    def test_MARK_every_line_of_the_card_takes_the_small_mark(self):
        # the check at 1280 and 390 px showed the queues' 16 px mark out of step under the 12 px ones of cores and
        # Claude, so the queues' heading takes the small mark too, as #102 says; the resource's pane and page keep #80's
        card = function(self.js, 'resourcesCard')
        self.assertIn('badge(r.warning, true)', card)
        self.assertNotRegex(card, r'badge\(r\.warning\)')

    def test_MARK_and_WAIT_the_stylesheet_has_the_new_classes(self):
        for sel in (r'\.h-3\{', r'\.w-3\{', r'\.text-\\\[7\\\.5px\\\]\{', r'\.w-48\{', r'\.max-md\\:w-28\{', r'\.min-w-full\{', r'\.break-words\{'):
            self.assertRegex(self.css, sel)


if __name__ == '__main__':
    unittest.main()
