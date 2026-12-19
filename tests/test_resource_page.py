"""What the page is sent of the resources, on the samples at a fixed now, and the settings' change with its token."""
import json
import os
import re
import unittest
from unittest import mock

from helpers import CONFIG, NOW, on_samples, server


class Resources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        back = on_samples()
        try:
            with mock.patch('time.time', return_value=NOW):
                cls.s = server.collect()
        finally:
            back()
        cls.r = {r['name']: r for r in cls.s['resources']}

    def test_every_resource(self):
        self.assertEqual([r['name'] for r in self.s['resources']],
                         ['memory', 'cores', 'claude', 'builds', 'sessions', 'plans', 'gpu', 'ollama'])

    def test_the_host_is_held_by_the_needs_declared(self):
        m, c = self.r['memory'], self.r['cores']
        # two sessions (2 GiB each), a planner round (2) and a build (6), and 4 kept back
        self.assertEqual((m['capacity'], m['reserve'], m['declared']), (31.0, 4, 16))
        self.assertEqual([(h['key'], h['need']) for h in m['holders']],
                         [('sessions/49', 2), ('sessions/50', 2), ('plans/3', 2), ('builds/7', 6)])
        self.assertEqual([h['key'] for h in m['waiters']], ['sessions/51'])
        self.assertEqual((c['capacity'], c['declared']), (8, 1 + 1 + 1 + 1 + 4))

    def test_the_slots_and_what_fits(self):
        b = self.r['builds']
        self.assertEqual((b['capacity'], b['fits'], b['by_hand']), (2, 1, False))
        self.assertEqual([h['key'] for h in self.r['sessions']['holders']], ['sessions/49', 'sessions/50'])
        self.assertEqual([h['key'] for h in self.r['sessions']['waiters']], ['sessions/51'])

    def test_claude_from_the_plans_own_usage(self):
        c = self.r['claude']
        self.assertEqual(c['source'], 'plan')
        self.assertEqual(c['five_hour'], {'used': 35, 'resets_at': NOW + 1200, 'as_of': NOW - 600, 'reset': False,
                                             'stale': False})
        self.assertEqual([h['key'] for h in c['holders']], ['sessions/49', 'sessions/50'])
        self.assertEqual(c['tokens_5h'], {'claude-opus-5-5': 12 + 1200 + 150, 'claude-haiku-4-5': 7 + 70 + 70,
                                          'claude-sonnet-4-5': 10})

    def test_a_use_named_by_a_runner(self):
        # the planner round runs on the local runner: Ollama and its GPU
        for n in ('gpu', 'ollama'):
            self.assertEqual((self.r[n]['capacity'], [h['key'] for h in self.r[n]['holders']]), (1, ['plans/3']))

    def test_each_running_box_fills(self):
        box = {(j['queue'], j['id']): j.get('box') for j in self.s['running']}
        # s49 has run an hour of its 1h30m median
        self.assertEqual(box[('sessions', 49)], {'fill': 0.65, 'over': False, 'median': 5400, 'eta': NOW + 1800})
        self.assertEqual(box[('sessions', 50)]['over'], True)
        self.assertEqual(box[('builds', 7)]['fill'], None)   # no suite has ended well: no median
        self.assertEqual(box[('plans', 3)]['fill'], None)    # no planner round has ended: no median

    def test_the_median_of_a_build_is_of_its_kind(self):
        b = lambda i, label, exit_, run: {'queue': 'builds', 'id': i, 'state': 'finished', 'label': label,
                                          'exit': exit_, 'run': run}
        kinds, rounds = server.job_medians({'builds': [
            b(1, 'issue-1/issue-1-el9', '0', 600), b(2, 'issue-2/issue-2-el9', '0', 900), b(3, 'issue-3/issue-3-el9', '0', 800),
            b(4, 'issue-4/issue-4-el9', '101', 30), b(5, 'tidy', '0', 5)], 'plans': [
            {'queue': 'plans', 'id': 1, 'state': 'finished', 'label': 'plan-1', 'run': 1200}]})
        self.assertEqual(kinds, {'issue-#-el#': 800, 'tidy': 5})
        self.assertEqual(rounds, 1200)
        self.assertEqual(server.kind_of('issue-655/issue-655-el9'), 'issue-#-el#')

    def test_the_median_line_chart_is_gone(self):
        self.assertNotIn('medians', self.s['charts'])


class Settings(unittest.TestCase):
    def setUp(self):
        self.files = [os.path.join(CONFIG, f) for f in ('resources', 'web.env')]
        self.tearDown()

    def tearDown(self):
        for f in self.files:
            if os.path.exists(f):
                os.remove(f)

    def env(self, text):
        with open(self.files[1], 'w') as f:
            f.write(text)

    def test_without_a_token_they_are_read_only(self):
        self.assertFalse(server.settings()['writable'])
        code, _ = server.change_settings('Bearer ', json.dumps({'builds_slots': 2}))
        self.assertEqual(code, 403)
        self.assertFalse(os.path.exists(self.files[0]))

    def test_a_wrong_token_changes_nothing(self):
        self.env('BOSUN_WEB_TOKEN=s3cret\n')
        self.assertTrue(server.settings()['writable'])
        for auth in (None, 'Bearer s3cre', 's3cret', 'Bearer s3cret2'):
            self.assertEqual(server.change_settings(auth, '{"builds_slots": 2}')[0], 401, auth)
        self.assertFalse(os.path.exists(self.files[0]))

    def test_the_token_writes_the_resources_file(self):
        self.env('BOSUN_WEB_TOKEN=s3cret\n')
        code, got = server.change_settings('Bearer s3cret', json.dumps({'builds_slots': 2, 'builds_memory_gb': '5'}))
        self.assertEqual((code, got['values']['builds_slots'], got['values']['builds_memory_gb']), (200, 2, 5))
        with open(self.files[0]) as f:
            self.assertIn('builds_slots=2\n', f.read())
        self.assertEqual(sorted(os.listdir(CONFIG)), ['resources', 'web.env'])

    def test_a_bad_value_is_refused(self):
        self.env('BOSUN_WEB_TOKEN=s3cret\n')
        self.assertEqual(server.change_settings('Bearer s3cret', '{"builds_memory_gb": "lots"}'),
                         (400, {'error': 'builds_memory_gb: a whole number'}))
        self.assertEqual(server.change_settings('Bearer s3cret', '[1]')[0], 400)
        self.assertFalse(os.path.exists(self.files[0]))


class Last:
    """The samples with a last sample of a loaded host: load5 over 90 % of its 8 cores, 2 GiB of 31 GiB available
    (6.5 %), 2 GiB in swap; pages swapped in at 200 a second over the last two samples, the one before an old sample."""
    LAST = {'t': NOW - 10, 'load1': 3.0, 'load5': 7.6, 'mem_used': 29 * 2 ** 30, 'mem_total': 31 * 2 ** 30,
            'mem_available': 2 * 2 ** 30, 'swap_used': 2 * 2 ** 30, 'swap_total': 8 * 2 ** 30,
            'pswpin': 20000, 'pswpout': 9000}
    RECENT = [{'t': NOW - 100, 'mem_used': 29 * 2 ** 30}, {'t': NOW - 70, 'pswpin': 8000}, {'t': NOW - 40, 'pswpin': 14000},
              LAST]

    def series(self, hours):
        return {'hours': hours, 'step': 30, 'points': [self.LAST], 'last': self.LAST, 'recent': self.RECENT}


class Quiet(Last):
    """The build server as it is: 27 GiB of 31 GiB available, 2 GiB idle in zram, nothing swapped in."""
    LAST = {**Last.LAST, 'load5': 1.0, 'mem_used': 4 * 2 ** 30, 'mem_available': 27 * 2 ** 30, 'pswpin': 8000}
    RECENT = [{'t': NOW - 70, 'pswpin': 8000}, {'t': NOW - 40, 'pswpin': 8000}, LAST]


class Warnings(unittest.TestCase):
    def tearDown(self):
        p = os.path.join(CONFIG, 'resources')
        if os.path.exists(p):
            os.remove(p)

    def collect(self, config=None, samples=Last):
        if config:
            with open(os.path.join(CONFIG, 'resources'), 'w') as f:
                f.write(config)
        back = on_samples()
        try:
            server.SAMPLES = samples()
            with mock.patch('time.time', return_value=NOW):
                s = server.collect()
        finally:
            back()
        return {r['name']: r.get('warning') for r in s['resources']}

    def test_each_resource_under_over_and_past_100(self):
        w = self.collect()
        self.assertEqual(w['cores']['level'], 'warn')     # 95 % of the cores, by the 5-minute load
        self.assertEqual(w['memory']['level'], 'warn')    # 6.5 % available, and 200 pages a second swapped in
        self.assertIn('available', w['memory']['text'])
        self.assertIn('swapped in', w['memory']['text'])
        self.assertIsNone(w['claude'])                    # 35 % and 46 %
        self.assertIsNone(w['sessions'])                  # s51 has waited 30 minutes: not over
        self.assertIsNone(w['builds'])
        w = self.collect('warn_claude_pct=40\nwarn_wait_min=20\nwarn_load_pct=99\nwarn_available_pct=5\n'
                         'warn_swapin_per_s=250\nwarn_memory_pct=95\nwarn_swap_gb=0\n')
        self.assertEqual(w['claude']['level'], 'warn')
        self.assertIn('7 days', w['claude']['text'])
        self.assertEqual(w['sessions']['level'], 'warn')
        self.assertIn('issue-13', w['sessions']['text'])
        self.assertIsNone(w['cores'])
        self.assertIsNone(w['memory'])

    def test_the_build_server_as_it_is_has_no_memory_warning(self):
        self.assertIsNone(self.collect(samples=Quiet)['memory'])
        w = self.collect('warn_available_pct=90\n', samples=Quiet)['memory']    # 87 % available, under 90 %
        self.assertEqual(w['level'], 'warn')

    def test_the_memory_resource_has_available_and_the_swap_in_rate(self):
        back = on_samples()
        try:
            server.SAMPLES = Last()
            with mock.patch('time.time', return_value=NOW):
                m = {x['name']: x for x in server.collect()['resources']}['memory']
        finally:
            back()
        self.assertEqual((m['use'], m['available'], m['swapin'], m['warn_swapin_per_s']), (29.0, 2.0, 200.0, 100))

    def test_the_load_of_the_resource_is_the_5_minute_average(self):
        back = on_samples()
        try:
            server.SAMPLES = Last()
            with mock.patch('time.time', return_value=NOW):
                r = {x['name']: x for x in server.collect()['resources']}
        finally:
            back()
        self.assertEqual(r['cores']['use'], 7.6)


class Series(unittest.TestCase):
    """The samples over a range: available, the lowest of a step; the swap-in rate, the highest; none before the
    samples kept pswpin (an old file), so the chart's line starts where the rate does."""
    def series(self, rows):
        s = object.__new__(server.Samples)
        s.data, s.lock = list(rows), server.threading.Lock()
        with mock.patch('time.time', return_value=NOW):
            return s.series(1)

    def test_old_samples_have_no_rate_and_available_from_used(self):
        T, G = 31 * 2 ** 30, 2 ** 30
        rows = [{'t': NOW - 150, 'mem_used': 4 * G, 'mem_total': T},                       # old: no pswpin
                {'t': NOW - 120, 'mem_used': 4 * G, 'mem_total': T},
                {'t': NOW - 90, 'mem_used': 5 * G, 'mem_total': T, 'mem_available': 26 * G, 'pswpin': 100, 'pswpout': 0},
                {'t': NOW - 60, 'mem_used': 5 * G, 'mem_total': T, 'mem_available': 26 * G, 'pswpin': 400, 'pswpout': 0},
                {'t': NOW - 30, 'mem_used': 5 * G, 'mem_total': T, 'mem_available': 26 * G, 'pswpin': 400, 'pswpout': 0}]
        sm = self.series(rows)
        pts = sm['points']
        self.assertEqual([p.get('swapin') for p in pts], [None, None, None, 10.0, 0.0])
        self.assertEqual([p['mem_available'] for p in pts], [27 * G, 27 * G, 26 * G, 26 * G, 26 * G])
        self.assertEqual(sm['recent'], rows[-3:])


class Page(unittest.TestCase):
    """The page's code: the load chart left the main page for the resource page, drawn from load5."""
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(os.path.dirname(server.__file__), 'app.js'), encoding='utf-8') as f:
            cls.js = f.read()

    def chart_of(self, name):
        m = re.search(r"r\.name === '%s'\) \{(.*?)\}\s*\n\s*else" % name, self.js, re.S)
        self.assertIsNotNone(m, name)
        return m.group(1)

    def test_the_main_page_has_no_load_or_memory_chart(self):
        charts = re.search(r'function renderCharts\(\) \{(.*?)\n\}', self.js, re.S).group(1)
        self.assertNotIn("card('Load'", charts)
        self.assertNotIn("card('Memory'", charts)
        self.assertNotIn('load1', charts)
        self.assertIn('resourcesCard()', charts)

    def test_the_cores_chart_is_the_5_minute_load_and_the_1_minute_thin(self):
        c = self.chart_of('cores')
        first = re.search(r'series = \[\{(.*?)\}', c, re.S).group(1)
        self.assertIn('p.load5', first)
        self.assertIn('fill: true', first)
        self.assertRegex(c, r'p\.load1\)[^}]*thin: true')

    def test_the_memory_chart_is_used_and_available_and_the_swap_in_rate_under_it(self):
        c = self.chart_of('memory')
        self.assertIn('p.mem_used', c)
        self.assertIn('p.mem_available', c)
        self.assertNotIn('p.swap_used', c)
        self.assertIn('ymax = r.capacity', c)
        self.assertIn('p.swapin', c)

    def test_the_settings_page_has_the_new_warnings_not_the_old(self):
        # the warnings of a machine are its backend's (#189)
        groups = re.search(r'function backendSettings\(b\) \{(.*?)\n\}', self.js, re.S).group(1)
        self.assertIn("'warn_available_pct'", groups)
        self.assertIn("'warn_swapin_per_s'", groups)
        self.assertNotIn('warn_swap_gb', self.js)
        self.assertNotIn('warn_memory_pct', self.js)

    def test_the_slots_are_boxes_in_two_columns_and_the_badge_is_on_the_queues_line(self):
        card = re.search(r'function resourcesCard\(\) \{(.*?)\n\}', self.js, re.S).group(1)
        self.assertIn('grid grid-cols-2 gap-1.5', card)
        self.assertIn('badge(r.warning, true)', card)   # the small mark, as every line of the card (#102)
        boxes = re.search(r'function slotBoxes\(r\) \{(.*?)\n\}', self.js, re.S).group(1)
        self.assertNotIn('badge', boxes)
        self.assertNotIn('flex-1', boxes)

    def test_a_box_fills_strong_against_faint(self):
        # the fill is an element of its own over the box's faint background, so that its width moves smoothly (#56)
        fill = re.search(r'function boxFill\(colour, f, over\) \{(.*?)\n\}', self.js, re.S).group(1)
        boxes = re.search(r'function slotBoxes\(r\) \{(.*?)\n\}', self.js, re.S).group(1)
        strong = re.search(r'background-color:\$\{colour\}([0-9a-f]{2})', fill).group(1)
        faint = re.search(r"background:\$\{QUEUE\[q\]\}\$\{f == null \? '[0-9a-f]{2}' : '([0-9a-f]{2})'\}", boxes).group(1)
        self.assertGreaterEqual(int(strong, 16) / 255, 0.55)   # the part done, about 56 %
        self.assertLessEqual(int(faint, 16) / 255, 0.1)        # the rest, about 8 %
        self.assertIn('#f97316', fill)                          # orange past its median


if __name__ == '__main__':
    unittest.main()
