"""A running row says what its session does on a line under the session's name (#153), cut with … at its cell's width and
whole on hover and in the session's pane; and the warning mark beside a resource's line is in proportion to it (#102).
The script's pure parts run in node where it is installed; the rest is read as text, as tests/test_motion.py does."""
import json
import re
import shutil
import subprocess
import unittest

from test_motion import const, function, read

NODE = shutil.which('node')


def classes(html):
    """The classes of the first element of a piece of HTML."""
    return re.search(r'class="([^"]*)"', html).group(1).split()


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join(['const now = () => 1000;', const(js, 'esc'), function(js, 'dur'), function(js, 'doingNote'),
                             function(js, 'badge')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_the_rows_line_is_under_the_name_cut_at_the_cells_width_and_whole_on_hover(self):
        html = self.run_js('doingNote({text: "running tests", since: 700})')
        c = classes(html)
        # it asks its column for no width, and fills what the cell has; it begins where the name does: past the
        # chevron's room on the wide page, at the edge on a phone, which has none
        for k in ('block', 'w-0', 'min-w-full', 'truncate', 'pl-4', 'phone:pl-0'):
            self.assertIn(k, c)
        self.assertIn('title="running tests, 5m"', html)
        self.assertIn('>running tests, <span data-since="700"', html)

    def test_only_a_wait_is_orange(self):
        for text, orange in (('running tests', False), ('building', False), ('waiting', True), ('waiting for a build slot', True)):
            c = classes(self.run_js(f'doingNote({{text: "{text}", since: 1}})'))
            self.assertEqual('text-orange-300' in c, orange, text)
            self.assertEqual('text-slate-400' in c, not orange, text)

    def test_the_panes_line_is_whole(self):
        c = classes(self.run_js('doingNote({text: "waiting", since: 1}, true)'))
        for k in ('truncate', 'w-0', 'pl-4'):
            self.assertNotIn(k, c)

    def test_nothing_where_nothing_is_known(self):
        self.assertEqual(self.run_js('[doingNote(undefined), doingNote(null, true)]'), ['', ''])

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

    def test_it_is_in_the_activity_cell_and_no_longer_under_stop(self):
        self.assertRegex(function(self.js, 'runningCells'), r"const head = \[kindTag\(j\.queue, j\), activity\(x\).*doingNote\(j\.doing\), icons\(j\)")
        self.assertIn('tr(x.key, withStop(runningCells(x), x), x.parent, rn)', function(self.js, 'drawTables'))
        for gone in ('waitNote', 'withWait', '.wait)'):
            self.assertNotIn(gone, self.js)

    def test_the_pane_says_it_under_its_state(self):
        d = function(self.js, 'renderDetail')
        rows = re.findall(r"\['([A-Z][a-z ]+)',", d)
        self.assertEqual(rows[rows.index('State') + 1], 'Doing')
        self.assertIn("['Doing', doingNote(d.doing, true)]", d)

    def test_MARK_every_line_of_the_card_takes_the_small_mark(self):
        # the check at 1280 and 390 px showed the queues' 16 px mark out of step under the 12 px ones of cores and
        # Claude, so the queues' heading takes the small mark too, as #102 says; the resource's pane and page keep #80's
        card = function(self.js, 'resourcesCard')
        self.assertIn('badge(r.warning, true)', card)
        self.assertNotRegex(card, r'badge\(r\.warning\)')

    def test_MARK_and_the_line_the_stylesheet_has_the_new_classes(self):
        for sel in (r'\.h-3\{', r'\.w-3\{', r'\.text-\\\[7\\\.5px\\\]\{', r'\.w-0\{', r'\.min-w-full\{', r'\.pl-4\{', r'\.phone\\:pl-0\{'):
            self.assertRegex(self.css, sel)


if __name__ == '__main__':
    unittest.main()
