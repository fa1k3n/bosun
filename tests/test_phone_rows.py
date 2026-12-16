"""On a phone (#111). In portrait a running row shows its progress bar ("of its median", with its ETA under it, for want of
room beside it) in place of the time, which is in the row's pane; a row with no median keeps its time there. A
session's builds are always folded on a phone: its row alone, with its count of builds, and a tap opens its pane,
which lists them. On a phone, a touch device whose short side is below 500 px, the left panel is behind the button in
landscape too, whatever the width. The script's pure parts run in node where it is installed, the rest read as text."""
import json
import re
import shutil
import subprocess
import time
import unittest

from test_motion import const, function, read
from test_phone import ESC, HISTORY, classes

NODE = shutil.which('node')
RUNNING = ['Kind', 'Activity', 'Needs', 'Time', 'Of its median', 'ETA', '']
OUTSIDE = ['Kind', 'Command', 'Needs', 'Time', 'Of its median', 'ETA', 'Memory', 'Terminal', 'State']


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([ESC, 'let skew = 0, detailKey = null;', const(js, 'now'), const(js, 'TD'), function(js, 'dur'), function(js, 'at'),
                             const(js, 'WIDE_ONLY'), function(js, 'narrowOf'), function(js, 'narrowCell'), function(js, 'tr'),
                             const(js, 'barStyle'), function(js, 'progress'), const(js, 'since'), function(js, 'barCell'),
                             const(js, 'CHEVRON'), const(js, 'ID'), const(js, 'name'), function(js, 'issueRef'), function(js, 'activity'),
                             function(js, 'foldRow')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    # ---- the bar in place of the time ----
    def test_a_phone_hides_the_time_and_shows_the_bar(self):
        self.assertEqual(self.run_js(f'narrowOf({json.dumps(RUNNING)})'), {'hide': [2, 3, 5], 'cut': 1, 'cap': -1})
        self.assertEqual(self.run_js(f'narrowOf({json.dumps(OUTSIDE)})'), {'hide': [2, 3, 5, 6, 7], 'cut': 1, 'cap': -1})
        # a table without a bar keeps its columns as #92 has them
        self.assertEqual(self.run_js(f'narrowOf({json.dumps(HISTORY)})'), {'hide': [2, 4, 6, 7], 'cut': 1, 'cap': 5})
        n = self.run_js(f'narrowOf({json.dumps(RUNNING)})')
        bar = self.run_js(f'narrowCell({json.dumps(n)}, 4)').split()
        self.assertFalse([c for c in bar if c.endswith('hidden')], bar)

    def test_the_bar_cell_holds_the_bar_and_on_a_phone_the_time_where_there_is_no_bar(self):
        t = int(time.time())
        with_bar = self.run_js(f'barCell({{ start: {t - 600}, median: 2400 }})')
        self.assertIn(f'data-bar="{t - 600}"', with_bar)
        self.assertNotIn('data-since', with_bar)
        # its ETA under it, on a phone; "over" past the median, in the bar's orange
        eta = re.findall(r'<span class="([^"]*)">([^<]*)</span>$', self.run_js(f'barCell({{ start: {t - 600}, median: 2400, eta: {t + 1800} }})'))
        self.assertEqual(len(eta), 1)
        self.assertIn('md:hidden', eta[0][0].split())
        self.assertEqual(eta[0][1], '~' + time.strftime('%H:%M', time.gmtime(t + 1800)))
        over = self.run_js(f'barCell({{ start: {t - 3000}, median: 2400, eta: {t - 600}, over: true }})')
        self.assertRegex(over, r'<span class="[^"]*md:hidden[^"]*text-orange-400">over</span>$')
        self.assertNotIn('md:hidden', with_bar)   # no ETA, nothing under the bar
        without = self.run_js(f'barCell({{ start: {t - 600} }})')
        self.assertNotIn('data-bar', without)
        self.assertRegex(without, r'<span class="md:hidden[^"]*"><span data-since="%d"' % (t - 600))

    def test_the_bar_is_shorter_on_a_phone(self):
        bar = self.run_js(f'progress({{ start: {int(time.time())}, median: 2400 }})')
        c = re.search(r'class="([^"]*)"', bar).group(1).split()
        self.assertIn('w-32', c)
        self.assertIn('max-md:w-16', c)

    # ---- a session's builds folded on a phone ----
    def test_the_builds_under_a_session_are_hidden_on_a_phone(self):
        n = self.run_js(f'narrowOf({json.dumps(RUNNING)})')
        kid = self.run_js(f"tr('builds/7', ['a', 'b'], 'sessions/49', {json.dumps(n)})")
        self.assertIn('phone:hidden', re.search(r'<tr [^>]*class="([^"]*)"', kid).group(1).split())
        top = self.run_js(f"tr('sessions/49', ['a', 'b'], null, {json.dumps(n)})")
        self.assertNotIn('phone:hidden', top)
        # in the session's pane its builds are listed, on a phone too
        self.assertNotIn('phone:hidden', self.run_js("tr('builds/7', ['a', 'b'], 'sessions/49')"))
        fold = self.run_js("foldRow({ key: 'fold/sessions/49', parent: 'sessions/49', n: 6, failed: 0, open: false }, 7)")
        self.assertIn('phone:hidden', re.search(r'<tr [^>]*class="([^"]*)"', fold).group(1).split())

    def test_the_session_row_keeps_its_count_and_loses_its_chevron_on_a_phone(self):
        x = {'j': {'queue': 'sessions', 'id': 49, 'label': 'issue-11'}, 'key': 'sessions/49', 'kids': 7, 'open': True}
        a = self.run_js(f'activity({json.dumps(x)})')
        self.assertIn('phone:hidden', classes(a, 'data-nest="sessions/49"'))
        # the label gives way to the count: the label cut with …, the count whole
        count = re.search(r'<span class="([^"]*)">· 7 builds</span>', a)
        self.assertIsNotNone(count, a)
        for k in ('whitespace-nowrap', 'max-md:shrink-0'):
            self.assertIn(k, count.group(1).split())
        self.assertRegex(a, r'<span class="max-md:min-w-0 max-md:truncate"><span class="text-slate-100">issue-11</span>')
        self.assertRegex(a, r'^<span class="max-md:flex max-md:items-center">')
        # a row with no builds keeps no room for a chevron on a phone
        lone = self.run_js("activity({ j: { queue: 'sessions', id: 50, label: 'issue-12' }, key: 'sessions/50', kids: 0 })")
        self.assertIn('phone:hidden', re.search(r'<span class="([^"]*inline-block w-4[^"]*)"', lone).group(1).split())
        forced = self.run_js(f'activity({json.dumps({**x, "forced": True})})')
        self.assertRegex(forced, r'<span title="Open: a build of it matches the filter" class="[^"]*phone:hidden')


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.html, cls.css = read('app.js'), read('index.html'), read('app.css')

    def test_the_rows_draw_the_bar_cell(self):
        self.assertIn('barCell(j), etaCell(j)', function(self.js, 'runningCells'))
        self.assertIn('barCell(o), etaCell(o)', function(self.js, 'outsideTable'))

    def test_the_panel_slides_over_on_a_phone_in_either_orientation(self):
        c = classes(self.html, 'id="charts"')
        for k in ('phone:fixed', 'phone:left-0', 'phone:z-40', 'phone:-translate-x-full', 'phone:data-open:translate-x-0',
                  'phone:invisible', 'phone:data-open:visible', 'phone:bg-slate-950'):
            self.assertIn(k, c, f'the charts have no {k}')
        self.assertFalse([k for k in c if k.startswith('max-md:')], c)
        self.assertIn('wide:hidden', classes(self.html, 'id="scrim"'))
        self.assertIn('matchMedia(PHONE)', const(self.js, 'narrow'))

    def test_the_header_of_a_phone_on_its_side_is_a_phones(self):
        # the host, the slots and the time of the last push are on the wide page; a phone has them in the panel
        for k in ('id="host"', 'id="slots"', 'id="updated"'):
            c = classes(self.html, k)
            self.assertIn('phone:hidden', c, k)
            self.assertNotIn('max-md:hidden', c, k)

    def test_the_compiled_stylesheet_has_the_classes(self):
        for k in (r'phone\\:hidden', r'phone\\:-translate-x-full', r'phone\\:data-open\\:translate-x-0', r'wide\\:hidden',
                  r'max-md\\:w-16',
                  # the phone's query, as the compiler writes it
                  re.escape('@media not all and (min-width:48rem),(pointer:coarse) and (not (min-height:500px)){')):
            self.assertTrue(re.search(k, self.css), f'app.css has no {k}')


if __name__ == '__main__':
    unittest.main()
