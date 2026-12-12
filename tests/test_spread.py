"""The panel "Median length per label" shows the spread on a time axis (#109, its third point): for each label a thin line
from the 25th to the 75th percentile of its sessions' lengths, a tick at the median, on one axis shared by all labels
with its marks (0, 1h, 2h, …); the median and the number of sessions stay as text on the right. The server sends p25
and p75 beside the median; the script's drawing runs in node where it is installed."""
import json
import re
import shutil
import subprocess
import unittest
from unittest import mock

from helpers import NOW, eta, on_samples, server
from test_motion import function, read

NODE = shutil.which('node')
ESC = ("const esc = (s) => String(s ?? '').replace(/[&<>\"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "
       "'\"': '&quot;', \"'\": '&#39;' }[c]));")


class Quantile(unittest.TestCase):
    def test_the_quartiles_between_the_lengths(self):
        self.assertEqual(eta.quantile([3600, 5400, 7200], 0.25), 4500)
        self.assertEqual(eta.quantile([7200, 3600, 5400], 0.75), 6300)
        self.assertEqual(eta.quantile([1800, 2400], 0.25), 1950)
        self.assertEqual(eta.quantile([1800, 2400], 0.75), 2250)
        self.assertEqual(eta.quantile([600], 0.25), 600)
        self.assertIsNone(eta.quantile([], 0.75))

    def test_the_median_is_the_quantile_of_a_half(self):
        for xs in ([1, 2, 3], [1800, 2400], [5, 1, 9, 7]):
            self.assertEqual(eta.quantile(xs, 0.5), eta.median(xs), xs)


class Sent(unittest.TestCase):
    def test_each_label_has_its_quartiles(self):
        back = on_samples()
        try:
            with mock.patch('time.time', return_value=NOW):
                s = server.collect()
        finally:
            back()
        self.assertEqual([(x['label'], x['p25'], x['median'], x['p75']) for x in s['charts']['lengths']],
                         [('feature', 4500, 5400, 6300), ('enhancement', None, None, None), ('defect', 1950, 2100, 2250),
                          ('other', None, None, None)])


@unittest.skipUnless(NODE, 'node is not installed')
class Drawn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.js = js
        cls.lib = '\n'.join([ESC, function(js, 'dur'), 'const GROUP = { feature: "#38bdf8" }, MORE = ["#a78bfa"];',
                             'const groupColour = (g, i) => GROUP[g] || MORE[i % MORE.length];',
                             function(js, 'axisOf'), function(js, 'markText'), function(js, 'spreadChart')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_the_axis_ends_on_a_mark_past_the_longest(self):
        self.assertEqual(self.run_js('axisOf(5000)'), {'end': 7200, 'marks': [0, 3600, 7200]})
        self.assertEqual(self.run_js('axisOf(7200)'), {'end': 7200, 'marks': [0, 3600, 7200]})
        # more than six hours: a mark every two
        self.assertEqual(self.run_js('axisOf(30000)'), {'end': 36000, 'marks': [0, 7200, 14400, 21600, 28800, 36000]})
        # under an hour: quarters
        self.assertEqual(self.run_js('axisOf(1200)'), {'end': 1800, 'marks': [0, 900, 1800]})
        # nothing yet: one hour
        self.assertEqual(self.run_js('axisOf(0)'), {'end': 3600, 'marks': [0, 3600]})

    def test_the_marks_read_as_hours(self):
        self.assertEqual(self.run_js('[0, 900, 3600, 5400, 7200].map(markText)'), ['0', '15m', '1h', '1h30m', '2h'])

    def test_each_label_draws_its_middle_half_and_its_median_on_the_shared_axis(self):
        ln = [{'label': 'feature', 'median': 5400, 'p25': 4500, 'p75': 6300, 'count': 3},
              {'label': 'enhancement', 'median': None, 'p25': None, 'p75': None, 'count': 0},
              {'label': 'defect', 'median': 2100, 'p25': 1950, 'p75': 2250, 'count': 2}]
        html = self.run_js(f'spreadChart({json.dumps(ln)})')
        # one axis for all: up to 2h, the longest p75 being 1h45m
        marks = re.findall(r'data-mark="(\d+)" style="left:([\d.]+)%[^"]*"[^>]*>([^<]*)<', html)
        self.assertEqual(marks, [('0', '0.0', '0'), ('3600', '50.0', '1h'), ('7200', '100.0', '2h')])
        spread = dict(re.findall(r'data-spread="(\w+)" style="left:([\d.]+%;width:[\d.]+%)', html))
        self.assertEqual(spread, {'feature': '62.5%;width:25.0%', 'defect': '27.1%;width:4.2%'})
        ticks = dict(re.findall(r'data-median="(\w+)" style="left:([\d.]+)%', html))
        self.assertEqual(ticks, {'feature': '75.0', 'defect': '29.2'})
        # the median and the number of sessions stay as text on the right; a label with none says so
        self.assertRegex(html, r'1h30m <span[^>]*>· 3</span>')
        self.assertRegex(html, r'35m <span[^>]*>· 2</span>')
        self.assertIn('none', html.split('enhancement', 2)[-1])
        # the tooltip says where the middle half lies
        self.assertIn('half of them between 1h15m and 1h45m', html)

    def test_no_label_counted_draws_an_empty_axis(self):
        html = self.run_js("spreadChart([{label: 'feature', median: null, p25: null, p75: null, count: 0}])")
        self.assertNotIn('data-spread', html)
        self.assertEqual(re.findall(r'data-mark="(\d+)"', html), ['0', '3600'])

    def test_the_card_draws_the_spread(self):
        self.assertIn('spreadChart(', function(self.js, 'renderCharts'))


if __name__ == '__main__':
    unittest.main()
