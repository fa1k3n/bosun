"""The resources: the settings file's reading and writing, the slots that fit the host, the settings' token, Claude's
usage from the status line, and how full a job's box is. Hand-written samples, at a fixed now."""
import json
import os
import tempfile
import unittest

from helpers import NOW
import resources as res

GIB = 2 ** 30
# What Claude Code 2.1.340 gives a status line command, cut down to the keys it had: rate_limits is the plan's own usage.
STATUS = {
    'session_id': 'a1b2c3d4-0000-4000-8000-00000000000a', 'transcript_path': '/home/user/.claude/projects/x/a.jsonl',
    'cwd': '/home/user', 'model': {'id': 'claude-opus-5-5', 'display_name': 'Opus'}, 'version': '2.1.340',
    'cost': {'total_cost_usd': 1.5}, 'workspace': {'current_dir': '/home/user'},
    'rate_limits': {'five_hour': {'used_percentage': 35, 'resets_at': NOW + 1200},
                    'seven_day': {'used_percentage': 46, 'resets_at': NOW + 360000}},
}


class Settings(unittest.TestCase):
    def test_the_defaults_when_the_file_is_missing(self):
        c = res.parse('')
        self.assertEqual((c['builds_memory_gb'], c['builds_cores'], c['sessions_memory_gb'], c['sessions_cores']),
                         (6, 4, 2, 1))
        self.assertEqual((c['plans_memory_gb'], c['plans_cores'], c['reserve_memory_gb'], c['reserve_cores']),
                         (2, 1, 4, 1))
        self.assertEqual((c['builds_slots'], c['claude_budget_5h'], c['claude_budget_7d']), (None, None, None))

    def test_a_file_overrides_and_bad_lines_are_left_out(self):
        c = res.parse('# a comment\nbuilds_memory_gb = 8\nsessions_slots=3\nbuilds_cores=lots\nnothing=1\n'
                      'plans_slots=\nclaude_budget_5h=2000000\n=4\nreserve_cores=-1\n')
        self.assertEqual((c['builds_memory_gb'], c['sessions_slots'], c['claude_budget_5h']), (8, 3, 2000000))
        self.assertEqual((c['builds_cores'], c['plans_slots'], c['reserve_cores']), (4, None, 1))
        self.assertNotIn('nothing', c)

    def test_written_and_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'bosun', 'resources')
            c = res.parse('')
            c.update(builds_memory_gb=5, sessions_slots=3)
            res.write(path, c)
            with open(path) as f:
                text = f.read()
            self.assertEqual(res.parse(text), c)
            self.assertIn('builds_memory_gb=5\n', text)
            self.assertIn('builds_slots=\n', text)
            self.assertEqual(os.listdir(os.path.dirname(path)), ['resources'])   # nothing else is left there

    def test_a_change_is_checked(self):
        c = res.parse('')
        new, err = res.change(c, {'builds_memory_gb': '7', 'sessions_slots': '', 'claude_budget_7d': 9000000})
        self.assertEqual(err, None)
        self.assertEqual((new['builds_memory_gb'], new['sessions_slots'], new['claude_budget_7d']), (7, None, 9000000))
        for bad in ({'builds_memory_gb': '0'}, {'builds_cores': 'x'}, {'unknown': 1}, {'sessions_slots': '-1'},
                    {'builds_memory_gb': ''}, {'plans_slots': 99}):
            self.assertIsNotNone(res.change(c, bad)[1], bad)


class Slots(unittest.TestCase):
    def test_what_fits_the_build_server(self):
        # 31 GiB and 8 cores, 4 GiB and a core kept back: one of each, then a session; a second build needs 4 cores more
        self.assertEqual(res.fits(res.parse(''), 31 * GIB, 8), {'builds': 1, 'sessions': 2, 'plans': 1})

    def test_memory_can_be_the_limit(self):
        c = res.parse('builds_cores=1\nreserve_cores=0\nreserve_memory_gb=2\n')
        # 16 - 2 = 14 GiB: b6 s2 p2 = 10, then b would be 16, s 12, p 14
        self.assertEqual(res.fits(c, 16 * GIB, 64), {'builds': 1, 'sessions': 2, 'plans': 2})

    def test_more_room_more_slots(self):
        self.assertEqual(res.fits(res.parse(''), 64 * GIB, 32), {'builds': 5, 'sessions': 6, 'plans': 5})

    def test_a_queue_always_keeps_one(self):
        self.assertEqual(res.fits(res.parse(''), 4 * GIB, 2), {'builds': 1, 'sessions': 1, 'plans': 1})

    def test_a_slot_count_set_by_hand_holds(self):
        c = res.parse('builds_slots=2\n')
        # two builds take 12 GiB and 8 cores, more than the 7 cores: the rest still get one each
        self.assertEqual(res.fits(c, 31 * GIB, 8), {'builds': 2, 'sessions': 1, 'plans': 1})
        c = res.parse('sessions_slots=1\nplans_slots=1\n')
        self.assertEqual(res.fits(c, 31 * GIB, 8), {'builds': 1, 'sessions': 1, 'plans': 1})
        self.assertEqual(res.fits(c, 64 * GIB, 32), {'builds': 7, 'sessions': 1, 'plans': 1})


class Token(unittest.TestCase):
    def test_the_token_of_web_env(self):
        self.assertEqual(res.read_token('BOSUN_WEB_BIND=0.0.0.0\n# BOSUN_WEB_TOKEN=old\nBOSUN_WEB_TOKEN="s3cret"\n'), 's3cret')
        self.assertEqual(res.read_token("BOSUN_WEB_TOKEN='a b'\n"), 'a b')
        self.assertEqual(res.read_token('BOSUN_WEB_BIND=0.0.0.0\n'), None)
        self.assertEqual(res.read_token('BOSUN_WEB_TOKEN=\n'), None)

    def test_only_the_same_token_passes(self):
        self.assertTrue(res.token_ok('s3cret', 's3cret'))
        for given in ('s3cre', 's3cret ', '', None, 'S3CRET'):
            self.assertFalse(res.token_ok(given, 's3cret'), given)
        # without a token set, nothing passes: the settings are read-only
        for expected in (None, ''):
            self.assertFalse(res.token_ok('', expected))
            self.assertFalse(res.token_ok('anything', expected))


class Claude(unittest.TestCase):
    def test_only_the_plans_usage_is_taken_from_the_status_line(self):
        got = res.from_status(json.dumps(STATUS), NOW)
        self.assertEqual(got, {'t': NOW, 'five_hour': {'used_percentage': 35, 'resets_at': NOW + 1200},
                               'seven_day': {'used_percentage': 46, 'resets_at': NOW + 360000}})
        self.assertNotIn('a1b2c3d4', json.dumps(got))

    def test_a_status_line_without_it(self):
        self.assertIsNone(res.from_status(json.dumps({**STATUS, 'rate_limits': None}), NOW))
        self.assertIsNone(res.from_status('{"cwd": "/"}', NOW))
        self.assertIsNone(res.from_status('not json', NOW))
        half = res.from_status(json.dumps({'rate_limits': {'five_hour': {'used_percentage': 12.5, 'resets_at': 5}}}), NOW)
        self.assertEqual(half, {'t': NOW, 'five_hour': {'used_percentage': 12.5, 'resets_at': 5}})

    def test_the_line_it_prints(self):
        self.assertEqual(res.status_line(res.from_status(json.dumps(STATUS), NOW)), 'Claude 5h 35% · 7d 46%')
        self.assertEqual(res.status_line(None), '')

    def test_the_windows_as_the_page_shows_them(self):
        kept = res.from_status(json.dumps(STATUS), NOW - 600)
        w = res.limits(kept, NOW)
        self.assertEqual(w['five_hour'], {'used': 35, 'resets_at': NOW + 1200, 'as_of': NOW - 600, 'reset': False, 'stale': False})
        # once a window has reset, what was used before is no longer known
        w = res.limits(kept, NOW + 1300)
        self.assertEqual(w['five_hour'], {'used': None, 'resets_at': NOW + 1200, 'as_of': NOW - 600, 'reset': True, 'stale': False})
        self.assertEqual(w['seven_day']['used'], 46)
        self.assertIsNone(res.limits(None, NOW))

    def test_the_budget_is_the_fallback(self):
        self.assertEqual(res.budget_share(500, 2000), 25.0)
        self.assertIsNone(res.budget_share(500, None))


class Fill(unittest.TestCase):
    def test_a_box_fills_with_its_job(self):
        self.assertEqual(res.fill(NOW - 1800, 3600, NOW), (0.5, False))
        self.assertEqual(res.fill(NOW, 3600, NOW), (0.0, False))
        self.assertEqual(res.fill(NOW - 3600, 3600, NOW), (1.0, False))

    def test_past_its_median_it_is_full_and_over(self):
        self.assertEqual(res.fill(NOW - 5400, 3600, NOW), (1.0, True))

    def test_no_median_no_fill(self):
        self.assertEqual(res.fill(NOW - 60, None, NOW), (None, False))
        self.assertEqual(res.fill(None, 3600, NOW), (None, False))
        self.assertEqual(res.fill(NOW + 60, 3600, NOW), (0.0, False))   # a clock a little ahead


class Warnings(unittest.TestCase):
    """A resource over its threshold: yellow ("warn"), red ("over") at or past 100 %, else none. Defaults."""
    C = res.parse('')

    def test_the_defaults(self):
        c = self.C
        self.assertEqual((c['warn_load_pct'], c['warn_available_pct'], c['warn_swapin_per_s'], c['warn_claude_pct'],
                          c['warn_wait_min']), (90, 15, 100, 80, 30))
        self.assertNotIn('warn_memory_pct', c)
        self.assertNotIn('warn_swap_gb', c)

    def test_cores_by_the_5_minute_load(self):
        self.assertIsNone(res.warn_cores(7.2, 8, self.C))          # 90 %: not over
        w = res.warn_cores(7.6, 8, self.C)                         # 95 %
        self.assertEqual(w['level'], 'warn')
        self.assertIn('95 %', w['text'])
        self.assertIn('90 %', w['text'])
        self.assertEqual(res.warn_cores(8.8, 8, self.C)['level'], 'over')   # 110 %
        self.assertIsNone(res.warn_cores(None, 8, self.C))

    def test_memory_available(self):
        self.assertIsNone(res.warn_memory(27 * GIB, 31 * GIB, [], self.C))                # 87 %: the build server
        self.assertIsNone(res.warn_memory(5 * GIB, 32 * GIB, [], self.C))                 # 15.6 %: not under
        w = res.warn_memory(4 * GIB, 32 * GIB, [], self.C)                                # 12.5 %
        self.assertEqual(w['level'], 'warn')
        self.assertIn('4.0 GiB', w['text'])
        self.assertIn('15 %', w['text'])
        self.assertEqual(res.warn_memory(GIB, 32 * GIB, [], self.C)['level'], 'over')     # 3 %: red under 5 %
        self.assertEqual(res.warn_memory(0, 32 * GIB, [], self.C)['level'], 'over')
        self.assertIsNone(res.warn_memory(None, 32 * GIB, [], self.C))

    def test_swap_in_use_is_no_warning(self):
        # 2 GiB of idle pages in zram, nothing swapped back in: no warning, whatever the amount in swap.
        self.assertIsNone(res.warn_memory(27 * GIB, 31 * GIB, [0.0, 0.0], self.C))

    def test_the_swap_in_rate_from_two_samples(self):
        a = {'t': NOW - 30, 'pswpin': 1000, 'pswpout': 50}
        b = {'t': NOW, 'pswpin': 7000, 'pswpout': 50}
        self.assertEqual(res.swapin_rate(a, b), 200.0)                       # 6000 pages in 30 s
        self.assertIsNone(res.swapin_rate({'t': NOW - 30}, b))                # an old sample: no pswpin
        self.assertIsNone(res.swapin_rate(b, b))                              # no time between them
        self.assertIsNone(res.swapin_rate({'t': NOW - 30, 'pswpin': 9000}, b))   # the counter went back: a reboot
        self.assertEqual(res.swapin_rates([{'t': NOW - 90}, {'t': NOW - 60, 'pswpin': 0}, {'t': NOW - 30, 'pswpin': 300},
                                           {'t': NOW, 'pswpin': 300}]), [None, 10.0, 0.0])

    def test_one_spike_does_not_warn(self):
        self.assertIsNone(res.warn_memory(27 * GIB, 31 * GIB, [0.0, 5000.0], self.C))
        self.assertIsNone(res.warn_memory(27 * GIB, 31 * GIB, [5000.0, 0.0], self.C))
        self.assertIsNone(res.warn_memory(27 * GIB, 31 * GIB, [5000.0], self.C))       # one rate only
        self.assertIsNone(res.warn_memory(27 * GIB, 31 * GIB, [None, 5000.0], self.C))  # the first after old samples
        self.assertIsNone(res.warn_memory(27 * GIB, 31 * GIB, [100.0, 100.0], self.C))  # at the threshold: not over

    def test_a_sustained_swap_in_rate_warns(self):
        w = res.warn_memory(27 * GIB, 31 * GIB, [0.0, 150.0, 400.0], self.C)
        self.assertEqual(w['level'], 'warn')
        self.assertIn('swapped in', w['text'])
        self.assertIn('400 pages a second', w['text'])
        both = res.warn_memory(GIB, 31 * GIB, [150.0, 400.0], self.C)
        self.assertEqual(both['level'], 'over')
        self.assertIn('swapped in', both['text'])
        self.assertIn('available', both['text'])

    def test_claude_either_window(self):
        u = lambda a, b: {'five_hour': {'used': a}, 'seven_day': {'used': b}}
        self.assertIsNone(res.warn_claude(u(80, 46), self.C))
        w = res.warn_claude(u(35, 84), self.C)
        self.assertEqual(w['level'], 'warn')
        self.assertIn('7 days', w['text'])
        self.assertEqual(res.warn_claude(u(100, 46), self.C)['level'], 'over')   # the limit reached
        self.assertIsNone(res.warn_claude(u(None, None), self.C))
        self.assertIsNone(res.warn_claude({'five_hour': None, 'seven_day': None}, self.C))

    def test_a_job_waiting_for_a_slot(self):
        j = lambda i, mins: {'queue': 'sessions', 'id': i, 'label': f'issue-{i}', 'enqueued': NOW - mins * 60}
        self.assertIsNone(res.warn_queue([j(1, 30), j(2, 5)], self.C, NOW))       # 30 minutes: not over
        w = res.warn_queue([j(1, 31), j(2, 45), {'queue': 'sessions', 'id': 3, 'label': 'issue-3', 'enqueued': None}], self.C, NOW)
        self.assertEqual(w['level'], 'warn')
        self.assertIn('issue-2', w['text'])
        self.assertIn('45m', w['text'])
        self.assertIsNone(res.warn_queue([{'queue': 'builds', 'id': 4, 'label': 'x', 'enqueued': None}], self.C, NOW))

    def test_thresholds_of_the_settings(self):
        c = res.parse('warn_load_pct=50\nwarn_available_pct=90\nwarn_swapin_per_s=0\nwarn_claude_pct=30\nwarn_wait_min=1\n')
        self.assertEqual(res.warn_cores(4.4, 8, c)['level'], 'warn')
        self.assertEqual(res.warn_memory(27 * GIB, 31 * GIB, [], c)['level'], 'warn')      # 87 % under 90 %
        self.assertEqual(res.warn_memory(27 * GIB, 31 * GIB, [1.0, 1.0], res.parse('warn_swapin_per_s=0\n'))['level'],
                         'warn')   # any swap-in at 0
        self.assertEqual(res.warn_claude({'five_hour': {'used': 35}}, c)['level'], 'warn')
        self.assertEqual(res.warn_queue([{'queue': 'plans', 'id': 1, 'label': 'plan-1', 'enqueued': NOW - 120}], c,
                                        NOW)['level'], 'warn')

    def test_thresholds_written_and_checked(self):
        c, err = res.change(self.C, {'warn_load_pct': '120', 'warn_swapin_per_s': '0', 'warn_wait_min': 5})
        self.assertIsNone(err)
        self.assertEqual((c['warn_load_pct'], c['warn_swapin_per_s'], c['warn_wait_min']), (120, 0, 5))
        for bad in ({'warn_load_pct': '0'}, {'warn_available_pct': ''}, {'warn_available_pct': '101'},
                    {'warn_swapin_per_s': '-1'}, {'warn_wait_min': 'x'}, {'warn_swap_gb': '1'}, {'warn_memory_pct': 85}):
            self.assertIsNotNone(res.change(self.C, bad)[1], bad)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'resources')
            res.write(p, c)
            with open(p) as f:
                text = f.read()
            self.assertIn('warn_load_pct=120\n', text)
            self.assertEqual(res.read(p), c)
            self.assertNotIn('warn_swap_gb', text)
            self.assertNotIn('warn_memory_pct', text)

    def test_the_old_keys_are_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'resources')
            with open(p, 'w') as f:
                f.write('warn_memory_pct=10\nwarn_swap_gb=0\nwarn_load_pct=70\n')
            c = res.read(p)
        self.assertEqual(c, {**self.C, 'warn_load_pct': 70})
        self.assertIsNone(res.warn_memory(27 * GIB, 31 * GIB, [0.0, 0.0], c))


if __name__ == '__main__':
    unittest.main()
