"""The page on a phone (#92): below Tailwind's md (768 px) one column, the charts behind a menu button that slides them
in from the left, the pane full screen with a way back, nothing scrolling sideways. And the pane's bar of title and
close, which stays in sight as the pane scrolls (#94). The script's pure parts run in node where it is installed, the
rest read as text, as tests/test_motion.py does (CI has no browser)."""
import json
import re
import shutil
import subprocess
import unittest

from test_motion import const, function, read

NODE = shutil.which('node')
ESC = ("const esc = (s) => String(s ?? '').replace(/[&<>\"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "
       "'\"': '&quot;', \"'\": '&#39;' }[c]));")
HISTORY = ['Kind', 'Activity', 'Needs', 'Ended', 'Length', 'Outcome', 'Tokens', 'Pull request']


def classes(html, attr):
    """The classes of the element of html that has attr."""
    m = re.search(r'<[a-z]+\b[^>]*\s%s(?=[\s>/])[^>]*>' % re.escape(attr), html)
    if m is None:
        raise AssertionError(f'no element with {attr}')
    c = re.search(r'\bclass="([^"]*)"', m.group(0))
    return c.group(1).split() if c else []


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([ESC, 'let detailKey = null;', const(js, 'TD'), const(js, 'WIDE_ONLY'), function(js, 'narrowOf'), function(js, 'narrowCell'),
                             function(js, 'chartsAfter'), function(js, 'escapeCloses'), function(js, 'closeBar'),
                             function(js, 'tr'), function(js, 'paneMoves')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    # ---- the menu button and the slide-over (#92) ----
    def test_the_menu_button_opens_the_charts_and_again_shuts_them(self):
        self.assertTrue(self.run_js("chartsAfter(false, 'menu')"))
        self.assertFalse(self.run_js("chartsAfter(true, 'menu')"))

    def test_a_tap_outside_escape_or_an_open_pane_shuts_the_charts(self):
        for act in ('outside', 'escape', 'pane'):
            self.assertFalse(self.run_js(f"chartsAfter(true, '{act}')"), act)
            self.assertFalse(self.run_js(f"chartsAfter(false, '{act}')"), act)

    def test_escape_shuts_the_topmost_first(self):
        e = lambda **s: self.run_js(f'escapeCloses({json.dumps(s)})')
        self.assertIsNone(e())
        self.assertEqual(e(pane=True), 'pane')
        self.assertEqual(e(charts=True, pane=True), 'charts')
        self.assertEqual(e(menu=True, charts=True, pane=True), 'menu')
        self.assertEqual(e(dialog=True, menu=True, pane=True), 'dialog')
        self.assertEqual(e(drag=True, dialog=True, pane=True), 'drag')

    def test_escape_in_a_text_box_does_not_shut_the_pane(self):
        self.assertIsNone(self.run_js("escapeCloses({ pane: true, typing: true })"))
        self.assertEqual(self.run_js("escapeCloses({ charts: true, typing: true })"), 'charts')

    # ---- on a phone, a waiting job is moved from its pane ----
    def test_the_pane_moves_a_waiting_job_up_or_down_on_a_phone(self):
        m = self.run_js("paneMoves('sessions/2', ['sessions/1', 'sessions/2'])")
        self.assertIn('md:hidden', m.split('>', 1)[0])
        up, down = classes(m, 'data-pane-move="up"'), classes(m, 'data-pane-move="down"')
        self.assertIn('min-h-11', up)
        self.assertIn('min-h-11', down)
        off = lambda html, d: re.search(r'data-pane-move="%s"[^>]*\sdisabled[\s>]' % d, html) is not None
        self.assertFalse(off(m, 'up'))
        self.assertTrue(off(m, 'down'))   # the last can go no lower
        self.assertTrue(off(self.run_js("paneMoves('sessions/1', ['sessions/1', 'sessions/2'])"), 'up'))
        # a job with no grip on the wide page (running, under a session, nameless) has none in the pane
        self.assertEqual(self.run_js("paneMoves('sessions/3', ['sessions/1', 'sessions/2'])"), '')

    # ---- the pane's bar (#94) and its back (#92) ----
    def test_the_bar_is_sticky_with_the_panes_background_and_a_line_once_scrolled(self):
        bar = self.run_js("closeBar('<b>T</b>')")
        self.assertIn('<b>T</b>', bar)
        top = bar.split('>', 1)[0]
        c = re.search(r'class="([^"]*)"', top).group(1).split()
        for k in ('sticky', 'top-0', 'z-10', 'bg-slate-900', 'border-b', 'border-transparent',
                  'group-data-scrolled/pane:border-slate-800'):
            self.assertIn(k, c, f'the bar has no {k}')

    def test_the_bar_holds_a_back_button_on_a_phone_and_the_cross_on_a_wide_page(self):
        bar = self.run_js("closeBar('T')")
        back, cross = classes(bar, 'data-close="back"'), classes(bar, 'data-close="cross"')
        self.assertIn('md:hidden', back)
        self.assertIn('min-h-11', back)   # 44 px, for a finger
        self.assertIn('hidden', cross)
        self.assertTrue(any(c.startswith('md:') and c != 'md:hidden' for c in cross), cross)
        self.assertRegex(bar, r'data-close="back"[^>]*aria-label="Back to the list"')
        self.assertIn('×', bar.split('data-close="cross"', 1)[1])
        # the back stands before the title, the cross after it
        self.assertLess(bar.index('data-close="back"'), bar.index('T</div>'))
        self.assertGreater(bar.index('data-close="cross"'), bar.index('T</div>'))

    # ---- nothing scrolls sideways: the columns a phone does without ----
    def test_a_phone_shows_the_columns_that_matter(self):
        # the activity is cut with an ellipsis, and a long outcome ("PR #109 approved at 9a8b7c6") too
        self.assertEqual(self.run_js(f'narrowOf({json.dumps(HISTORY)})'), {'hide': [2, 4, 6, 7], 'cut': 1, 'cap': 5})
        # a running row shows its bar in place of its time (#111)
        self.assertEqual(self.run_js("narrowOf(['Kind', 'Activity', 'Needs', 'Time', 'Of its median', 'ETA', ''])"),
                         {'hide': [2, 3, 5], 'cut': 1, 'cap': -1})
        # the sessions outside the queues cut their command
        self.assertEqual(self.run_js("narrowOf(['Kind', 'Command', 'Needs', 'Time', 'Memory', 'Terminal', 'State'])"),
                         {'hide': [2, 4, 5], 'cut': 1, 'cap': -1})

    def test_a_row_hides_those_cells_on_a_phone_and_cuts_its_activity(self):
        row = self.run_js("tr('builds/1', ['a', 'b', 'c', 'd'], null, { hide: [2], cut: 1 })")
        cells = re.findall(r'<td class="([^"]*)">', row)
        self.assertEqual(len(cells), 4)
        self.assertIn('hidden', cells[2].split())
        self.assertIn('md:table-cell', cells[2].split())
        for i in (0, 1, 3):
            self.assertNotIn('hidden', cells[i].split(), i)
        self.assertIn('max-md:truncate', cells[1].split())
        self.assertIn('max-md:h-11', re.search(r'<tr [^>]*class="([^"]*)"', row).group(1).split())   # 44 px
        # a row of a table of the pane, or of the resource page, is as it was
        plain = self.run_js("tr('builds/1', ['a', 'b'])")
        self.assertNotIn('max-md:', plain)
        self.assertNotIn('hidden', plain)


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.html, cls.css = read('app.js'), read('index.html'), read('app.css')

    def test_the_menu_button_is_at_the_left_of_the_header(self):
        # shown at every width since #110 (tests/test_panel.py)
        header = self.html.split('<header', 1)[1].split('</header>', 1)[0]
        self.assertLess(header.index('id="menu"'), header.index('Bosun</span>'))
        c = classes(header, 'id="menu"')
        for k in ('h-11', 'w-11'):
            self.assertIn(k, c)
        self.assertRegex(header, r'id="menu"[^>]*aria-controls="charts"')
        self.assertRegex(header, r'id="menu"[^>]*aria-expanded="false"')

    def test_the_charts_slide_over_from_the_left_on_a_phone_and_stay_on_a_wide_page(self):
        c = classes(self.html, 'id="charts"')
        # the wide page's classes are as they were; a phone's are all under phone, max-md or a phone on its side (#111)
        for k in ('w-80', 'shrink-0', 'overflow-y-auto', 'border-r', 'p-3', 'phone:fixed', 'phone:left-0', 'phone:z-40',
                  'phone:-translate-x-full', 'phone:data-open:translate-x-0', 'phone:invisible', 'phone:data-open:visible'):
            self.assertIn(k, c, f'the charts have no {k}')
        s = classes(self.html, 'id="scrim"')
        self.assertIn('wide:hidden', s)
        self.assertIn('fixed', s)
        self.assertRegex(self.html, r'id="scrim"[^>]*hidden')

    def test_the_pane_is_full_screen_on_a_phone_and_beside_the_list_on_a_wide_page(self):
        c = classes(self.html, 'id="pane"')
        for k in ('max-md:fixed', 'max-md:inset-0', 'max-md:z-40', 'md:w-[36rem]', 'md:max-w-[50%]', 'overscroll-contain',
                  'group/pane', 'px-4', 'pb-4'):
            self.assertIn(k, c, f'the pane has no {k}')
        self.assertNotIn('p-4', c)   # the bar sits flush at the top (#94)

    def test_the_compiled_stylesheet_has_the_classes(self):
        for k in (r'\.sticky\{position:sticky', r'phone\\:-translate-x-full\{', r'phone\\:data-open\\:translate-x-0',
                  r'max-md\\:fixed', r'group-data-scrolled\\/pane\\:border-slate-800',
                  r'max-md\\:truncate', r'md\\:table-cell'):
            self.assertTrue(re.search(k, self.css), f'app.css has no {k}')

    def test_the_script_wires_the_button_the_slide_over_and_escape(self):
        sc = function(self.js, 'setCharts')
        for k in ("'data-open'", "$('scrim').hidden", 'signPanel()'):
            self.assertIn(k, sc)
        self.assertIn("'aria-expanded'", function(self.js, 'signPanel'))   # the button says what it shows (#110)
        self.assertIn("'#menu'", self.js)
        self.assertIn("'#scrim'", self.js)
        self.assertIn("setCharts(chartsAfter(chartsOpen, 'pane'))", function(self.js, 'fromHash'))
        self.assertIn("e.target.closest('[data-close]')", self.js)
        m = re.search(r"document\.addEventListener\('keydown', \(e\) => \{\n  if \(e\.key !== 'Escape'\) return;\n(.*?)\n\}\);",
                      self.js, re.S)
        self.assertIsNotNone(m, 'app.js has no handler of Escape')
        self.assertIn('escapeCloses(', m.group(1))
        self.assertIn('closePane()', m.group(1))

    def test_the_bar_draws_its_line_once_the_pane_is_scrolled(self):
        self.assertRegex(self.js, r"\$\('pane'\)\.addEventListener\('scroll'")
        self.assertIn('dataset.scrolled', self.js)

    def test_on_a_phone_a_rows_stop_and_move_are_in_its_pane(self):
        d = function(self.js, 'renderDetail')
        self.assertIn('stopButton(', d)
        self.assertIn('paneMoves(', d)
        self.assertIn("e.target.closest('[data-pane-move]')", self.js)
        self.assertIn('max-md:hidden', const(self.js, 'rowStop'))
        self.assertIn('rowStop(', function(self.js, 'withStop'))
        self.assertIn('rowStop(', function(self.js, 'drawTables'))

    def test_a_waiting_job_is_dragged_on_a_wide_page_only(self):
        g = function(self.js, 'rowGrip')
        self.assertEqual(g.count('hidden md:inline'), 2)   # the grip, and the place kept for one


if __name__ == '__main__':
    unittest.main()
