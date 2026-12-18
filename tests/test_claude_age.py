"""Claude's use, and how old it is (#188): `claude-limits.json` is written only by a status line, and a figure of days
ago was shown as now. The page says its age beside it, and past an hour shows it grey with the time it is from; where no
status line has written it for a day, the watcher says once what to set, and the page's Claude warns. At a fixed now;
the script's pure parts run in node, as test_motion.py runs them."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from helpers import NOW, WEB, on_samples, server
from test_bosun import Base
from test_motion import const, function, read
import resources as res

NODE = shutil.which('node')
HOUR, DAY = 3600, 86400
LINE = '"statusLine": {"type": "command", "command": "bosun statusline"}'


def kept(t):
    return {'t': t, 'five_hour': {'used_percentage': 35, 'resets_at': NOW + 1200},
            'seven_day': {'used_percentage': 17, 'resets_at': NOW + 360000}}


class Age(unittest.TestCase):
    def test_within_the_hour_a_figure_is_of_now(self):
        w = res.limits(kept(NOW - HOUR), NOW)
        self.assertEqual((w['five_hour']['stale'], w['seven_day']['stale']), (False, False))

    def test_past_the_hour_it_is_stale(self):
        w = res.limits(kept(NOW - 4 * DAY), NOW)
        self.assertEqual((w['seven_day']['used'], w['seven_day']['as_of'], w['seven_day']['stale']), (17, NOW - 4 * DAY, True))
        self.assertTrue(res.limits(kept(NOW - HOUR - 1), NOW)['five_hour']['stale'])


class Unwritten(unittest.TestCase):
    """What the watcher says, and the page warns, where no status line has written Claude's use for a day."""

    def test_written_within_the_day_says_nothing(self):
        self.assertIsNone(res.unwritten(kept(NOW - DAY), NOW))
        self.assertIsNone(res.unwritten(kept(NOW - 600), NOW, NOW - 9 * DAY))

    def test_a_figure_older_than_a_day_says_the_line_to_set_and_since_when(self):
        t = NOW - 4 * DAY
        why = res.unwritten(kept(t), NOW)
        self.assertIn(LINE, why)
        self.assertIn('Claude Code settings', why)
        self.assertIn(time.strftime('%Y-%m-%d %H:%M', time.localtime(t)), why)
        # the same while nothing is written: the watcher says it once
        self.assertEqual(res.unwritten(kept(t), NOW + HOUR), why)

    def test_with_none_at_all_the_day_counts_from_when_none_was_first_found(self):
        self.assertIsNone(res.unwritten(None, NOW))                 # not known since when: nothing yet
        self.assertIsNone(res.unwritten(None, NOW, NOW - DAY))
        why = res.unwritten(None, NOW, NOW - DAY - 1)
        self.assertIn(LINE, why)
        self.assertEqual(res.unwritten({'junk': 1}, NOW, NOW - DAY - 1), why)   # a file of no use is as none

    def test_the_line_is_the_one_bosun_statusline_is_put_in_with(self):
        with open(os.path.join(WEB, '..', 'README.md'), encoding='utf-8') as f:
            self.assertIn(LINE, f.read())

    def test_the_page_warns_on_claude(self):
        c = res.parse('')
        w = res.warn_claude({'five_hour': {'used': 35}, 'seven_day': {'used': 17}, 'unwritten': 'Claude: set it'}, c)
        self.assertEqual(w, {'level': 'warn', 'text': 'Claude: set it'})
        w = res.warn_claude({'five_hour': {'used': 35}, 'seven_day': {'used': 90}, 'unwritten': 'Claude: set it'}, c)
        self.assertEqual(w['level'], 'warn')
        self.assertIn('Claude: set it', w['text'].split('\n'))

    def test_a_stale_window_does_not_warn_as_now(self):
        # review of #188, f1: a figure of days ago is of then; its per cent says nothing of now
        c = res.parse('')
        w = lambda used, stale: {'used': used, 'as_of': NOW - 4 * DAY, 'stale': stale}
        self.assertIsNone(res.warn_claude({'five_hour': w(35, True), 'seven_day': w(90, True)}, c))
        self.assertIsNone(res.warn_claude({'five_hour': w(100, True), 'seven_day': w(100, True)}, c))
        self.assertEqual(res.warn_claude({'five_hour': w(35, True), 'seven_day': w(100, True), 'unwritten': 'Claude: set it'}, c),
                         {'level': 'warn', 'text': 'Claude: set it'})
        self.assertEqual(res.warn_claude({'five_hour': w(35, False), 'seven_day': w(100, False)}, c)['level'], 'over')

    def test_a_file_is_written_where_it_has_its_time_and_a_window(self):
        # review of #188, f3: the watcher asks this, as unwritten() does
        self.assertEqual(res.written_at(kept(NOW - 600)), NOW - 600)
        for junk in (None, {}, {'junk': 1}, {'t': 'x', 'five_hour': {}}, {'t': NOW}, [1], 'x'):
            self.assertIsNone(res.written_at(junk), junk)

    def test_run_as_a_program(self):
        d = self.enterContext(tempfile.TemporaryDirectory())
        p = os.path.join(d, 'claude-limits.json')
        run = lambda *a: subprocess.run(['python3', os.path.join(WEB, 'resources.py'), 'unwritten', p, *map(str, a)],
                                        capture_output=True, text=True)
        r = run(NOW, NOW - 2 * DAY)
        self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, res.unwritten(None, NOW, NOW - 2 * DAY), ''))
        self.assertEqual(run(NOW, '').stdout, '')
        with open(p, 'w') as f:
            json.dump(kept(NOW - 2 * DAY), f)
        self.assertEqual(run(NOW, '').stdout.strip(), res.unwritten(kept(NOW - 2 * DAY), NOW))
        self.assertEqual(run(NOW - DAY, '').stdout, '')


class Page(unittest.TestCase):
    """What the page is sent of Claude, on the samples' claude-limits.json (written at NOW - 600)."""

    def use(self, now):
        back = on_samples()
        try:
            with mock.patch('time.time', return_value=now):
                return server.claude_use(server.res.read(), now)
        finally:
            back()

    def test_fresh(self):
        c = self.use(NOW)
        self.assertEqual((c['source'], c['seven_day']['stale'], c.get('unwritten')), ('plan', False, None))

    def test_two_days_old(self):
        c = self.use(NOW + 2 * DAY)
        self.assertEqual((c['source'], c['seven_day']['used'], c['seven_day']['stale']), ('plan', 46, True))
        self.assertIn(LINE, c['unwritten'])


class Sample(unittest.TestCase):
    """Review of #188, f2: the sampler takes its figure from the last state, which is built only while the page is
    open; it judges the age itself, against its own now."""

    def test_a_figure_read_within_the_hour_is_sampled(self):
        r = {'name': 'claude', 'five_hour': {'used': 35, 'as_of': NOW - 600, 'stale': False},
             'seven_day': {'used': 17, 'as_of': NOW - 600, 'stale': False}}
        self.assertEqual(server.claude_sample(r, NOW), {'claude5': 35, 'claude7': 17})

    def test_a_figure_gone_stale_since_the_state_was_built_is_not(self):
        r = {'name': 'claude', 'five_hour': {'used': 35, 'as_of': NOW - 600, 'stale': False},
             'seven_day': {'used': 17, 'as_of': NOW - 600, 'stale': False}}
        self.assertEqual(server.claude_sample(r, NOW + 2 * HOUR), {})

    def test_the_budgets_figures_are_of_now(self):
        r = {'name': 'claude', 'five_hour': {'used': 12}, 'seven_day': {'used': None}}
        self.assertEqual(server.claude_sample(r, NOW), {'claude5': 12})


class Watcher(Base):
    """bosun watch says it once in its log, till it changes."""

    def root(self, limits=None, name=''):
        root = os.path.join(self.dir, f'root-{self._testMethodName}{name}')
        shutil.copytree(self.env['BOSUN_ROOT'], root)
        self.addCleanup(shutil.rmtree, root)
        if limits is not None:
            with open(os.path.join(root, 'claude-limits.json'), 'w') as f:
                json.dump(limits, f)
        return root

    def said(self, root, now=NOW):
        subprocess.run([os.path.join(WEB, '..', 'bosun'), 'watch'], env={**self.env, 'BOSUN_ROOT': root,
                       'BOSUN_TEST_NOW': str(now)}, capture_output=True, text=True, timeout=60)
        with open(os.path.join(root, 'watch', 'watch.log')) as f:
            return [line for line in f.read().splitlines() if 'statusLine' in line]

    def test_a_figure_days_old_is_said_once(self):
        root = self.root(kept(NOW - 4 * DAY))
        got = self.said(root)
        self.assertEqual(len(got), 1)
        self.assertIn(LINE, got[0])
        self.assertEqual(len(self.said(root)), 1)   # a second pass does not say it again

    def test_a_fresh_figure_says_nothing(self):
        self.assertEqual(self.said(self.root(kept(NOW - 600))), [])

    def test_with_none_it_is_said_a_day_after_the_first_pass_found_none(self):
        root = self.root()
        self.assertEqual(self.said(root), [])
        self.assertEqual(self.said(root, NOW + DAY), [])
        got = self.said(root, NOW + DAY + 60)
        self.assertEqual(len(got), 1)
        self.assertIn(LINE, got[0])
        self.assertEqual(len(self.said(root, NOW + 2 * DAY)), 1)

    def test_a_file_of_no_use_is_as_none(self):
        # review of #188, f3: {} or junk is no figure; the day counts from the pass that found it
        for i, junk in enumerate(({}, 'not json')):
            root = self.root(name=str(i))
            with open(os.path.join(root, 'claude-limits.json'), 'w') as f:
                f.write(junk if isinstance(junk, str) else json.dumps(junk))
            self.assertEqual(self.said(root), [])
            got = self.said(root, NOW + DAY + 60)
            self.assertEqual(len(got), 1, junk)
            self.assertIn(LINE, got[0])

    def test_a_dry_pass_says_what_it_would(self):
        root = self.root(kept(NOW - 4 * DAY))
        r = subprocess.run([os.path.join(WEB, '..', 'bosun'), 'watch', '-n'], env={**self.env, 'BOSUN_ROOT': root},
                           capture_output=True, text=True, timeout=60)
        self.assertEqual([x for x in r.stdout.splitlines() if 'statusLine' in x][0][:len('would: Claude')], 'would: Claude')
        self.assertFalse(os.path.exists(os.path.join(root, 'watch', 'claude-why')))


@unittest.skipUnless(NODE, 'node is not installed')
class Script(unittest.TestCase):
    """The page: the age beside Claude's use, and past an hour grey with the time it is from."""

    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join(['const skew = 0;', f'const now = () => {NOW};', const(js, 'esc'), function(js, 'at'),
                             function(js, 'ago'), const(js, 'asOf'), const(js, 'pctOf'), function(js, 'claudeLine')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True, env={**os.environ, 'TZ': 'UTC'})
        return json.loads(out.stdout)

    def test_ago_in_words(self):
        for s, said in ((20, 'just now'), (60, '1 minute ago'), (12 * 60, '12 minutes ago'), (HOUR, '1 hour ago'),
                        (5 * HOUR + 59 * 60, '5 hours ago'), (DAY, '1 day ago'), (4 * DAY + HOUR, '4 days ago')):
            self.assertEqual(self.run_js(f'ago({s})'), said, s)

    def r(self, age, stale):
        w = lambda used: {'used': used, 'resets_at': NOW + 1200, 'as_of': NOW - age, 'reset': False, 'stale': stale}
        return json.dumps({'kind': 'claude', 'source': 'plan', 'five_hour': w(35), 'seven_day': w(17)})

    def test_a_fresh_figure_has_its_age_beside_it(self):
        line = self.run_js(f'claudeLine({self.r(600, False)}, {NOW})')
        self.assertIn('5h 35% · 7d 17%', line)
        self.assertIn('as of 10 minutes ago', line)
        self.assertNotIn('5h 35% · 7d 17%', line.split('text-slate-500')[-1])   # the figure itself is not grey

    def test_a_figure_days_old_is_grey_with_its_time(self):
        line = self.run_js(f'claudeLine({self.r(4 * DAY, True)}, {NOW})')
        self.assertRegex(line, r'^<span class="text-slate-500"[^>]*>5h 35% · 7d 17%')
        self.assertIn('as of Sat 10:00, 4 days ago', line)

    def test_the_budgets_figures_are_of_now_and_have_no_age(self):
        r = json.dumps({'kind': 'claude', 'source': 'budget', 'five_hour': {'used': 12}, 'seven_day': {'used': 30}})
        self.assertEqual(self.run_js(f'claudeLine({r}, {NOW})'), '5h 12% · 7d 30%')

    def test_the_pane_and_the_tooltip_say_its_age_and_the_line_to_set(self):
        js = read('app.js')
        self.assertIn('asOf(x, now())', function(js, 'claudeTitle'))
        body = function(js, 'resourceBody')
        self.assertIn('asOf(x, now())', body)
        self.assertIn('bosun statusline', body)
        self.assertIn('claudeLine(r, now())', function(js, 'resLine'))


@unittest.skipUnless(NODE, 'node is not installed')
class Pane(unittest.TestCase):
    """Review of #188, f4: the resource pane's facts of Claude and its tooltip, run in node."""

    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join(['const skew = 0;', f'const now = () => {NOW};', const(js, 'esc'), function(js, 'at'),
                             function(js, 'tok'), function(js, 'ago'), const(js, 'asOf'), const(js, 'pctOf'),
                             const(js, 'STATUS_LINE'), function(js, 'claudeTitle'), function(js, 'claudeFacts')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True, env={**os.environ, 'TZ': 'UTC'})
        return json.loads(out.stdout)

    def r(self, age, stale):
        w = lambda used: {'used': used, 'resets_at': NOW + 360000, 'as_of': NOW - age, 'reset': False, 'stale': stale}
        return json.dumps({'kind': 'claude', 'source': 'plan', 'five_hour': w(35), 'seven_day': w(83)})

    def test_a_stale_per_cent_is_grey_with_its_time(self):
        facts = dict(self.run_js(f'claudeFacts({self.r(4 * DAY, True)}, {NOW})'))
        self.assertRegex(facts['7 days'], r'^<span class="text-slate-500">83%</span>')
        self.assertIn('as of Sat 10:00, 4 days ago', facts['7 days'])

    def test_a_fresh_per_cent_is_not_grey_and_has_its_age(self):
        facts = dict(self.run_js(f'claudeFacts({self.r(600, False)}, {NOW})'))
        self.assertTrue(facts['7 days'].startswith('83%'), facts['7 days'])
        self.assertIn('as of 10 minutes ago', facts['7 days'])

    def test_the_budget_names_the_setting_to_add(self):
        r = json.dumps({'kind': 'claude', 'source': 'budget', 'budget_5h': 1000000, 'budget_7d': None,
                        'five_hour': {'used': 12}, 'seven_day': {'used': None}})
        facts = dict(self.run_js(f'claudeFacts({r}, {NOW})'))
        self.assertIn('5h 1.0M', facts['From'])
        self.assertIn('&quot;statusLine&quot;: {&quot;type&quot;: &quot;command&quot;, &quot;command&quot;: &quot;bosun statusline&quot;}',
                      facts['From'])
        self.assertIn('Claude Code settings', facts['From'])

    def test_the_tooltip_says_the_age(self):
        self.assertIn('7 days: 83%, resets', self.run_js(f'claudeTitle({self.r(4 * DAY, True)})'))
        self.assertIn('(as of Sat 10:00, 4 days ago)', self.run_js(f'claudeTitle({self.r(4 * DAY, True)})'))
        self.assertIn('(as of 10 minutes ago)', self.run_js(f'claudeTitle({self.r(600, False)})'))
