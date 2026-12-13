"""Agent delegation's check every n minutes (#115): the interval is a setting, delegate_every_min (2 to 30, 4 by
default), kept with the other settings in the resources file, which the watcher reads at each pass; `bosun delegate start
--every <minutes>` sets it for that start. A check is due one interval after the last; the page is given the interval
in effect, and "late" (amber) is two intervals since the last check. The Settings page has the field, and its help
says how many calls one check asks of GitHub. tmux and gh are stand-ins (test_delegate_bosun.py's); nothing real is asked."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import NOW
from test_motion import const, function, read
import test_delegate_bosun as base

import delegate  # noqa: E402  (helpers puts web/ on the path)
import resources  # noqa: E402
import server  # noqa: E402

NODE = shutil.which('node')
SINCE = NOW - 3600


def conf(n):
    return resources.parse(f'delegate_every_min={n}\n')


class Setting(unittest.TestCase):
    def test_check_every_is_4_minutes_by_default(self):
        self.assertEqual(resources.read(os.path.join(tempfile.mkdtemp(), 'none'))['delegate_every_min'], 4)
        self.assertEqual(conf(2)['delegate_every_min'], 2)

    def test_from_2_to_30_minutes_and_a_value_outside_is_refused_with_the_range_named(self):
        for ok in ('2', '30'):
            self.assertEqual(resources.value('delegate_every_min', ok), int(ok))
        for bad in ('0', '1', '31', '45'):
            with self.assertRaises(ValueError) as e:
                resources.value('delegate_every_min', bad)
            self.assertEqual(str(e.exception), f'delegate_every_min: {bad} is out of range (2 to 30 minutes)')
        _, err = resources.change(resources.read(), {'delegate_every_min': '45'})
        self.assertEqual(err, 'delegate_every_min: 45 is out of range (2 to 30 minutes)')
        _, err = resources.change(resources.read(), {'delegate_every_min': ''})
        self.assertEqual(err, 'delegate_every_min needs a value')
        _, err = resources.change(resources.read(), {'delegate_every_min': 'x'})
        self.assertEqual(err, 'delegate_every_min: a whole number')
        self.assertEqual(conf(45)['delegate_every_min'], 4)   # a bad value in the file: the default

    def test_the_settings_give_the_count_of_repositories_for_the_help(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, 'trackers'), 'w') as f:   # the Mate's repositories are the trackers' (#132)
            f.write('b.tracker=a/b\nd.tracker=c/d\n')
        with mock.patch.dict(os.environ, {'BOSUN_CONFIG': d}):
            self.assertEqual(server.settings()['delegate_repos'], 2)
        shutil.rmtree(d)
        self.assertIn('delegate_every_min', server.settings()['keys'])


class Interval(unittest.TestCase):
    def on(self, **more):
        return {'on': True, 'since': SINCE, 'issues': [], 'last_check': None, **more}

    def test_a_setting_of_2_makes_a_check_due_every_2_minutes(self):
        st = self.on()
        self.assertTrue(delegate.due(st, NOW, conf(2)))   # never checked
        st['last_check'] = NOW - 60
        self.assertFalse(delegate.due(st, NOW, conf(2)))
        st['last_check'] = NOW - 120
        self.assertTrue(delegate.due(st, NOW, conf(2)))
        st['last_check'] = NOW - 200   # within the 4 minutes of the default
        self.assertFalse(delegate.due(st, NOW, conf(4)))
        self.assertFalse(delegate.due({**st, 'on': False}, NOW, conf(2)))

    def test_every_of_the_start_holds_over_the_setting(self):
        st = self.on(every=2, last_check=NOW - 120)
        self.assertTrue(delegate.due(st, NOW, conf(10)))
        self.assertEqual(delegate.every(st, conf(10)), (2, 'start'))
        self.assertEqual(delegate.every(self.on(), conf(10)), (10, 'setting'))

    def test_the_setting_is_read_from_the_file_at_each_pass(self):
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {'BOSUN_CONFIG': d}):
            st = self.on(last_check=NOW - 120)
            self.assertFalse(delegate.due(st, NOW))
            with open(os.path.join(d, 'resources'), 'w') as f:
                f.write('delegate_every_min=2\n')
            self.assertTrue(delegate.due(st, NOW))
        shutil.rmtree(d)

    def test_start_keeps_every_where_it_is_given(self):
        st, err = delegate.start({}, [757], SINCE, every=2)
        self.assertIsNone(err)
        self.assertEqual(st['every'], 2)
        st, _ = delegate.start({}, [757], SINCE)
        self.assertNotIn('every', st)

    def test_the_page_is_given_the_interval_in_effect_and_where_it_came_from(self):
        p = delegate.page(self.on(), True, conf(2))
        self.assertEqual((p['period'], p['every'], p['every_from']), (120, 2, 'setting'))
        p = delegate.page(self.on(every=3), True, conf(2))
        self.assertEqual((p['period'], p['every'], p['every_from']), (180, 3, 'start'))
        p = delegate.page({}, False, conf(5))
        self.assertEqual((p['period'], p['every'], p['every_from']), (300, 5, 'setting'))

    def test_bosun_delegate_says_the_interval(self):
        self.assertIn('checks every 2 minutes (the setting)', delegate.show({}, NOW, False, conf(2)))
        self.assertIn('checks every 4 minutes (the setting)', delegate.show(self.on(), NOW, True, conf(4)))
        self.assertIn('checks every 3 minutes (set at the start)', delegate.show(self.on(every=3), NOW, True, conf(4)))


class Command(unittest.TestCase):
    """bosun delegate start --every, through the stand-ins of test_delegate_bosun.py."""
    setUpClass = base.Delegate.__dict__['setUpClass']
    tearDownClass = base.Delegate.__dict__['tearDownClass']
    setUp = base.Delegate.setUp
    bosun, acts, state, prs = base.Delegate.bosun, base.Delegate.acts, base.Delegate.state, base.Delegate.prs

    def setting(self, n):
        p = os.path.join(self.env['BOSUN_CONFIG'], 'resources')
        with open(p, 'w') as f:
            f.write(f'delegate_every_min={n}\n')
        self.addCleanup(os.remove, p)

    def asked(self):
        try:
            with open(os.path.join(self.root, 'gh-asked')) as f:
                return 'statusCheckRollup' in f.read()
        except OSError:
            return False

    def last_check(self, ago):
        st = self.state()
        st['last_check'] = int(__import__('time').time()) - ago
        with open(os.path.join(self.root, 'delegate.json'), 'w') as f:
            json.dump(st, f)
        try:
            os.remove(os.path.join(self.root, 'gh-asked'))
        except OSError:
            pass

    def test_start_every_keeps_it_for_that_start(self):
        r = self.bosun('delegate', 'start', '--every', '2', '757')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()['every'], 2)
        self.assertEqual(self.state()['issues'], [757])
        self.assertIn('checks every 2 minutes (set at the start)', self.bosun('delegate').stdout)

    def test_start_every_outside_the_range_or_not_a_number_is_refused(self):
        for bad in ('45', '0', '1', 'x', ''):
            r = self.bosun('delegate', 'start', '--every', bad, '757')
            self.assertEqual(r.returncode, 2, bad)
            self.assertIn('2 to 30', r.stderr, bad)
            self.assertFalse(os.path.exists(os.path.join(self.root, 'delegate.json')))
            self.assertEqual(self.acts(), [])
        self.assertEqual(self.bosun('delegate', 'start', '--every').returncode, 2)

    def test_a_setting_of_2_makes_the_watcher_check_every_2_minutes(self):
        self.setting(2)
        self.bosun('delegate', 'start', '757')
        self.assertIn('checks every 2 minutes (the setting)', self.bosun('delegate').stdout)
        self.last_check(60)
        self.bosun('watch')
        self.assertFalse(self.asked())
        self.last_check(120)
        self.bosun('watch')
        self.assertTrue(self.asked())

    def test_without_the_setting_the_watcher_checks_every_4_minutes(self):
        self.bosun('delegate', 'start', '757')
        self.last_check(120)
        self.bosun('watch')
        self.assertFalse(self.asked())
        self.last_check(240)
        self.bosun('watch')
        self.assertTrue(self.asked())


@unittest.skipUnless(NODE, 'node is not installed')
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join(['const esc = (s) => String(s ?? "");', function(js, 'dur'), function(js, 'delegateMark'),
                             function(js, 'everyText'), function(js, 'everyNote'), const(js, 'SETTING_GROUPS'), const(js, 'WARN_LABEL'),
                             const(js, 'SETTING_LABEL')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_late_is_two_intervals_since_the_last_check(self):
        d = {'on': True, 'window': True, 'period': 120, 'every': 2, 'since': NOW - 3600}
        self.assertEqual(self.run_js(f'delegateMark({json.dumps({**d, "last_check": NOW - 180})}, {NOW}).state'), 'on')
        self.assertEqual(self.run_js(f'delegateMark({json.dumps({**d, "last_check": NOW - 241})}, {NOW}).state'), 'late')

    def test_the_settings_page_has_check_every_under_agent_delegation(self):
        groups = self.run_js('SETTING_GROUPS.map(([t, n, k]) => [t, k])')
        self.assertIn(['Agent delegation', ['delegate_every_min']], groups)
        self.assertEqual(self.run_js("SETTING_LABEL('delegate_every_min')"), 'Check every (minutes)')

    def test_its_help_says_how_many_calls_a_check_makes(self):
        note = lambda d: self.run_js(f"(() => {{ const n = SETTING_GROUPS.find((g) => g[0] === 'Agent delegation')[1]; "
                                     f"return typeof n === 'function' ? n({json.dumps(d)}) : n; }})()")
        text = note({'delegate_repos': 3})
        for what in ('2 calls a repository (6 for the 3)', '1 for each issue awaited', '1 search',
                     '1 for each item the bot commented on', '5,000 an hour', 'every 2 minutes'):
            self.assertIn(what, text)
        self.assertIn('(4 for the 2)', note({'delegate_repos': 2}))
        self.assertIn('(6 for the 3)', note({}))

    def test_the_pane_says_every(self):
        self.assertEqual(self.run_js("everyText({every: 4, every_from: 'setting'})"), '4 minutes')
        self.assertEqual(self.run_js("everyText({every: 1, every_from: 'setting'})"), '1 minute')
        self.assertEqual(self.run_js("everyText({every: 2, every_from: 'start'})"), '2 minutes, set at the start')
        self.assertIn("['Every', ", function(read('app.js'), 'renderDelegatePane'))


if __name__ == '__main__':
    unittest.main()
