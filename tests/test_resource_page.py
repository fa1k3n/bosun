"""What the page is sent of the resources, on the samples at a fixed now, and the settings' change with its token."""
import json
import os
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
        self.assertEqual(c['five_hour'], {'used': 35, 'resets_at': NOW + 1200, 'as_of': NOW - 600, 'reset': False})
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
        self.env('WBQ_WEB_TOKEN=s3cret\n')
        self.assertTrue(server.settings()['writable'])
        for auth in (None, 'Bearer s3cre', 's3cret', 'Bearer s3cret2'):
            self.assertEqual(server.change_settings(auth, '{"builds_slots": 2}')[0], 401, auth)
        self.assertFalse(os.path.exists(self.files[0]))

    def test_the_token_writes_the_resources_file(self):
        self.env('WBQ_WEB_TOKEN=s3cret\n')
        code, got = server.change_settings('Bearer s3cret', json.dumps({'builds_slots': 2, 'builds_memory_gb': '5'}))
        self.assertEqual((code, got['values']['builds_slots'], got['values']['builds_memory_gb']), (200, 2, 5))
        with open(self.files[0]) as f:
            self.assertIn('builds_slots=2\n', f.read())
        self.assertEqual(sorted(os.listdir(CONFIG)), ['resources', 'web.env'])

    def test_a_bad_value_is_refused(self):
        self.env('WBQ_WEB_TOKEN=s3cret\n')
        self.assertEqual(server.change_settings('Bearer s3cret', '{"builds_memory_gb": "lots"}'),
                         (400, {'error': 'builds_memory_gb: a whole number'}))
        self.assertEqual(server.change_settings('Bearer s3cret', '[1]')[0], 400)
        self.assertFalse(os.path.exists(self.files[0]))


if __name__ == '__main__':
    unittest.main()
