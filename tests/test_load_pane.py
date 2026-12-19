"""The load in a job's pane (#162): the row's line, larger, with its scales and the time, from the samples the row has; and
of a job that ended, in History and in its pane, the line the server keeps (#166), asked for once. CI has no browser: the script's pure parts run in node where it is installed, the rest is read as text."""
import html
import json
import re
import shutil
import subprocess
import time
import unittest

from test_load import hour
from test_motion import const, function, read
from test_phone import ESC

NODE = shutil.which('node')
GIB = 2 ** 30
NOT_KEPT = 'Its load is not kept'


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join(
            [ESC, 'let skew = 0, loads = {}, loadsOf = null, loadsOpen = true;'] +
            [const(js, n) for n in ('now', 'CW', 'coresText', 'QUEUE', 'RES_COLOUR', 'resColour', 'h3', 'goneLoads', 'LOADS_GONE',
                                        'keptLoads', 'askedLoads', 'LOADS_ASK', 'LOADS_KEPT', 'runKey', 'loadKey', 'NOT_KEPT', 'loadCell')] +
            [function(js, n) for n in ('at', 'frame', 'memText', 'spanText', 'loadOf', 'loadLines', 'sparkline', 'newLoads', 'loadsFor', 'loadPane',
                                        'missingLoads', 'takeLoads')])

    def setUp(self):
        self.t = time.time()
        self.points = [[self.t - 600, None, GIB], [self.t - 300, 2.0, GIB], [self.t, 0.5, 2 * GIB]]

    def run_js(self, *steps):
        """What the last of the steps gives, after the others."""
        out = subprocess.run([NODE, '-e', self.lib + ';\n' + ';\n'.join(steps[:-1]) + f';\nprocess.stdout.write(JSON.stringify({steps[-1]}) ?? "null");'],
                             capture_output=True, text=True, check=True, env={'TZ': 'UTC'})
        return json.loads(out.stdout)

    def job(self, state='running', start=600, **kw):
        return json.dumps({'queue': 'builds', 'id': 7, 'state': state, 'start': int(self.t - start), **kw})

    def send(self, loads, bosun='1'):
        return f'newLoads({json.dumps(loads)}, "{bosun}")'

    @staticmethod
    def lines(s):
        return [(c, [tuple(map(float, p.split(','))) for p in pts.split()]) for pts, c in re.findall(r'<polyline points="([^"]*)"[^>]*stroke="([^"]*)"', s)]

    @staticmethod
    def text(s):
        return html.unescape(re.sub(r'(?:\s*<[^>]*>\s*)+', '|', s))

    def test_a_running_jobs_load_is_drawn_from_the_rows_samples(self):
        pts = hour()
        d = self.t - pts[-1][0]
        pts = [[p[0] + d, *p[1:]] for p in pts]
        row, pane = self.run_js(self.send({'builds/7': pts}), f'[sparkline(loads["builds/7"]), loadPane({self.job(start=3600)})]')
        a, b = self.lines(row), self.lines(pane)
        self.assertEqual([c for c, _ in a], [c for c, _ in b])
        self.assertEqual(len(a), 2)
        size = [tuple(map(float, re.search(r'viewBox="0 0 (\S+) (\S+)"', s).groups())) for s in (row, pane)]
        self.assertGreater(size[1][1], 3 * size[0][1])   # a height to read it by
        for (_, p), (_, q) in zip(a, b):
            share = [[(x / w, (h - 1 - y) / (h - 2)) for x, y in ps] for ps, (w, h) in zip((p, q), size)]
            for (x, y) in share[1]:   # each corner of the pane's line is one of the row's, but where that rounds two into one
                self.assertTrue(any(abs(x - u) < 0.005 and abs(y - v) < 0.01 for u, v in share[0]), (x, y))

    def test_it_moves_as_the_rows_line_does(self):
        more = self.points + [[self.t + 5, 3.0, GIB]]
        a, b = self.run_js(self.send({'builds/7': self.points}), f'const a = loadPane({self.job()})', self.send({'builds/7': more}), f'[a, loadPane({self.job()})]')
        self.assertIn('CPU 0.5 cores', a)
        self.assertIn('CPU 3.0 cores', b)

    def test_its_scales_at_the_side_and_the_time_along_the_bottom(self):
        s = self.text(self.run_js(self.send({'builds/7': self.points}), f'loadPane({self.job()})'))
        self.assertRegex(s, r'\|2\.0 cores\|1\.0\|0\|')          # the CPU's, to its highest
        self.assertRegex(s, r'\|2\.5 GiB\|1\.3 GiB\|0\|')       # the memory's, to somewhat over its highest
        hm = [time.strftime('%H:%M', time.gmtime(self.t - x)) for x in (600, 0)]
        self.assertRegex(s, r'\|(\w+ )?%s\|%s\|' % tuple(hm))

    def test_a_small_jobs_memory_is_in_mib(self):
        s = self.text(self.run_js(self.send({'builds/7': [[p[0], p[1], 2 ** 25] for p in self.points]}), f'loadPane({self.job()})'))
        self.assertRegex(s, r'\|40 MiB\|20 MiB\|0\|')

    def test_its_values_in_words_as_the_rows_hover(self):
        row, pane = self.run_js(self.send({'builds/7': self.points}), f'[sparkline(loads["builds/7"]), loadPane({self.job()})]')
        for line in html.unescape(re.search(r'title="([^"]*)"', row).group(1)).split('\n'):
            self.assertIn(line, self.text(pane))
        self.assertIn('At most in these 10 minutes: memory 2.0 GiB, CPU 2.0 cores as a mean over 5 minutes', self.text(pane))

    def test_the_time_before_bosun_started_is_left_blank_and_said(self):
        pts = [[self.t - 600, None, None]] + self.points
        s = self.run_js(self.send({'builds/7': pts}), f'loadPane({self.job(start=1200)})')
        self.assertEqual([round(p[0][0]) for _, p in self.lines(s)], [144, 144])   # half of 288: the job ran as long before
        self.assertIn('when Bosun started', self.text(s))

    def test_with_no_samples_it_says_so(self):
        for pts in ({}, {'builds/7': self.points[:1]}):
            s = self.run_js(self.send(pts), f'loadPane({self.job()})')
            self.assertNotIn('<svg', s)
            self.assertIn('No load', self.text(s))

    def test_a_job_that_has_not_started_has_none(self):
        for state in ('queued', 'held'):
            self.assertEqual(self.run_js(f'loadPane({self.job(state=state, start=0)})'), '')

    # ---- a job that ended ----
    def test_a_finished_job_keeps_the_last_line_it_had(self):
        s = self.run_js(self.send({'builds/7': self.points}), self.send({}), f'loadPane({self.job(state="finished", end=self.t)})')
        self.assertEqual(len(self.lines(s)), 2)
        self.assertNotIn('Now:', self.text(s))
        self.assertIn('At its end: CPU 0.5 cores', self.text(s))

    def test_and_does_not_fade_as_time_goes(self):
        pts = [[p[0] - 9000, *p[1:]] for p in self.points]
        s = self.run_js(self.send({'builds/7': pts}), self.send({}), f'loadPane({self.job(state="finished", start=9600, end=self.t - 9000)})')
        self.assertNotIn('opacity-40', s)
        self.assertEqual({p[-1][0] for _, p in self.lines(s)}, {288})

    def test_a_last_sample_from_long_before_the_end_is_not_said_to_be_the_end(self):
        pts = [[p[0] - 10800, *p[1:]] for p in self.points]   # the page was away, or the backend silent, for the last three hours
        hm = time.strftime('%H:%M', time.gmtime(self.t - 10800))
        s, unknown = (self.run_js(self.send({'builds/7': pts}), self.send({}), f'loadPane({self.job(state="finished", start=11400, **end)})')
                      for end in ({'end': self.t}, {}))
        for x in (s, unknown):
            self.assertNotIn('At its end', self.text(x))
            self.assertRegex(self.text(x), r'\|At (\w+ )?%s: CPU 0\.5 cores' % hm)
        for _, p in self.lines(s):   # and the time after it, to the end, is blank
            self.assertAlmostEqual(p[-1][0], 288 * 600 / 11400, delta=0.5)

    # ---- the line the server keeps of it (#166) ----
    def kept(self, points, start=600, of='builds/7', **more):
        """The server's answer of the job's line; None where it keeps nothing of it."""
        return f'takeLoads({json.dumps({"jobs": {f"{of}@{int(self.t - start)}": points}, "open": True, **more})})'

    def test_after_a_restart_of_bosun_its_line_is_the_servers(self):
        done = self.job(state='finished', end=self.t)
        s, row = self.run_js(self.send({'builds/7': self.points}), self.send({}, '2'), self.kept(self.points), f'[loadPane({done}), loadCell({done}, true)]')
        self.assertEqual((len(self.lines(s)), len(self.lines(row))), (2, 2))
        self.assertRegex(self.text(s), r'\|2\.0 cores\|1\.0\|0\|')
        for x in (s, html.unescape(row)):
            self.assertIn('At its end: CPU 0.5 cores', x)
            self.assertNotIn('Now', x)
            self.assertNotIn('opacity-40', x)

    def test_a_row_of_long_ago_does_not_fade_nor_say_now(self):
        pts = [[p[0] - 9000, *p[1:]] for p in self.points]
        d = {'queue': 'builds', 'id': 7, 'start': int(self.t - 9600), 'end': self.t - 9000}
        s = self.run_js(self.kept(pts, start=9600), f'loadCell({json.dumps(d)}, true)')
        self.assertIn('At its end', s)
        self.assertNotIn('opacity-40', s)

    def test_one_with_nothing_kept_says_so(self):
        done = self.job(state='finished', end=self.t)
        s, row = self.run_js(self.kept(None), f'[loadPane({done}), loadCell({done}, true)]')
        for x in (s, row):
            self.assertNotIn('<svg', x)
            self.assertIn(NOT_KEPT, html.unescape(x))

    def test_one_not_answered_yet_is_not_said_to_be_lost(self):
        s, row = self.run_js(f'[loadPane({self.job(state="finished", end=self.t)}), loadCell({self.job(state="finished", end=self.t)}, true)]')
        for x in (s, row):
            self.assertNotIn(NOT_KEPT, x)
            self.assertNotIn('<svg', x)

    def test_a_database_that_does_not_answer_is_said(self):
        s = self.run_js('takeLoads({"jobs": {}, "open": false})', f'loadPane({self.job(state="finished", end=self.t)})')
        self.assertIn('database', self.text(s))

    def test_one_of_a_single_sample_has_no_line(self):
        s = self.run_js(self.kept(self.points[:1]), f'loadPane({self.job(state="finished", end=self.t)})')
        self.assertIn('second sample', self.text(s))

    def test_a_row_that_runs_is_live_whatever_is_kept(self):
        s = self.run_js(self.send({'builds/7': self.points}), f'loadCell({self.job()}, false)')
        self.assertIn('data-load="builds/7"', s)
        self.assertIn('Now:', s)

    def test_the_page_asks_for_each_ended_job_once(self):
        rows = [{'queue': 'builds', 'id': i, 'start': 1000 + i, 'end': 2000} for i in range(250)] + [{'queue': 'builds', 'id': 999, 'start': None}]
        n, first, then, left = self.run_js(
            f'const rows = {json.dumps(rows)}, a = missingLoads(rows, 1)',
            'takeLoads({ open: true, jobs: Object.fromEntries(a.map((k) => [k, null])) })',
            'const b = missingLoads(rows, 1); takeLoads({ open: true, jobs: Object.fromEntries(b.map((k) => [k, [[1, null, 1]]])) })',
            'const c = missingLoads(rows, 1); takeLoads({ open: true, jobs: Object.fromEntries(c.map((k) => [k, null])) })',
            '[[a.length, b.length, c.length], a[0], a.filter((k) => b.includes(k)), missingLoads(rows, 1)]')
        self.assertEqual((n, first, then, left), ([100, 100, 50], 'builds/0@1000', [], []))

    def test_one_not_ready_is_asked_again_and_not_at_every_sample(self):
        row = json.dumps([{'queue': 'builds', 'id': 7, 'start': 1000, 'end': 2000}])
        got = self.run_js(f'const rows = {row}', '[0, 5, 10, 15, 20, 45, 50, 80].map((t) => missingLoads(rows, t).length)')
        self.assertEqual(got, [1, 1, 1, 0, 0, 1, 0, 1])

    def test_what_is_kept_of_the_servers_lines_is_bounded(self):
        many = {f'builds/{i}@1': None for i in range(1500)}
        self.assertLessEqual(self.run_js(f'takeLoads({json.dumps({"jobs": many, "open": True})})', 'keptLoads.size'), 1000)

    def test_a_restart_asks_again_for_what_was_not_kept(self):
        row = json.dumps([{'queue': 'builds', 'id': 7, 'start': int(self.t - 600), 'end': self.t}])
        self.assertEqual(self.run_js(self.send({}), self.kept(None), self.send({}, '2'), f'missingLoads({row}, 1).length'), 1)

    def test_a_stream_that_was_lost_and_is_back_keeps_it(self):
        s = self.run_js(self.send({'builds/7': self.points}), self.send({}), self.send({}), f'loadPane({self.job(state="finished", end=self.t)})')
        self.assertIn('<svg', s)

    def test_an_id_used_again_never_shows_another_jobs_line(self):
        for start, end in ((-60, self.t + 90), (9000, self.t - 8000)):   # the line is of the run before it, or of the one after
            s = self.run_js(self.send({'builds/7': self.points}), self.send({}), self.kept(None, start=start),
                            f'loadPane({self.job(state="finished", start=start, end=end)})')
            self.assertNotIn('<svg', s)
            self.assertIn(NOT_KEPT, self.text(s))

    def test_what_is_kept_is_bounded(self):
        many = {f'builds/{i}': self.points for i in range(300)}
        self.assertLessEqual(self.run_js(self.send(many), self.send({}), 'goneLoads.size'), 50)


class Text(unittest.TestCase):
    @unittest.skipUnless(NODE, 'node is not installed')
    def test_the_whole_script_is_one_a_browser_takes(self):
        # the tests above run parts of it: a name given twice stops the page, and none of them
        out = subprocess.run([NODE, '--check', '-'], input=read('app.js'), capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_the_pane_has_it_and_each_sample_patches_it(self):
        js = read('app.js')
        self.assertIn('loadPane(d)', function(js, 'renderDetail'))
        self.assertIn('data-load-pane', function(js, 'renderDetail'))
        draw = function(js, 'drawLoads')
        self.assertIn('[data-load-pane]', draw)
        self.assertIn('morph(', draw)
        self.assertNotIn('innerHTML', draw)

    def test_the_servers_lines_are_asked_for_as_the_rows_the_pane_and_the_samples_come(self):
        js = read('app.js')
        for f in ('drawTables', 'renderDetail', 'drawLoads'):
            self.assertIn('askLoads()', function(js, f), f)
        self.assertIn("fetch('/api/loads?jobs='", js)


if __name__ == '__main__':
    unittest.main()
