"""The First Mate's autonomy (#120): what the Mate may do without asking is one level, watch, recommend (the default) or
act, each with its explanation, and at every level the same line of what it never does. It is kept in delegate.json as
`autonomy`; a start keeps it, `bosun delegate start --autonomy <level>` and `bosun delegate autonomy <level>` set it, each
change a line of the watcher's log and, while it is on, a line typed into the window. `bosun delegate` says it on a line
of its own; the Settings page has a dropdown under Agent delegation, saved at once; the pane shows it as a label. The
interval's range is now 2 to 30 minutes. tmux and gh are stand-ins (test_delegate_bosun.py's); nothing real is asked."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import CONFIG, NOW
from test_motion import const, function, read
import test_delegate_bosun as base

import delegate  # noqa: E402  (helpers puts web/ on the path)
import resources  # noqa: E402
import server  # noqa: E402

NODE = shutil.which('node')
SINCE = NOW - 3600
WATCH = ('Reports and asks; decides nothing. Every change and every question goes to the owner as a [decide] comment '
         'with its push.')
RECOMMEND = ('Takes the recommended option where it follows from something written, and writes it on the issue; has '
             'conflicting pull requests rebased; sends red checks back to their sessions; files deferred points and new '
             'defects; queues a defect that blocks the running milestone; builds the RPMs once the awaited issues are '
             'merged.')
ACT = 'All of Recommend, and takes up open issues of the next milestone that have no open question.'
NEVER = ('At every level, never: merging, signing, accepting a plan, deleting, changing a JSON format, installing.')


class Levels(unittest.TestCase):
    def test_three_levels_each_explained_and_the_line_of_what_it_never_does(self):
        a = delegate.autonomy_of({})
        self.assertEqual([(x['level'], x['label'], x['text']) for x in a['levels']],
                         [('watch', 'Watch', WATCH), ('recommend', 'Recommend', RECOMMEND), ('act', 'Act', ACT)])
        self.assertEqual(a['never'], NEVER)
        self.assertEqual(a['level'], 'recommend')

    def test_absent_or_unreadable_it_is_recommend(self):
        for st in ({}, {'autonomy': 'everything'}, {'autonomy': 3}, {'autonomy': None}, {'on': True}):
            self.assertEqual(delegate.level(st), 'recommend', st)
        self.assertEqual(delegate.level({'autonomy': 'act'}), 'act')

    def test_a_set_changes_it_and_a_set_to_the_level_in_effect_changes_nothing(self):
        st, changed = delegate.set_level({'on': False}, 'watch')
        self.assertEqual((st['autonomy'], changed), ('watch', True))
        st2, changed = delegate.set_level(st, 'watch')
        self.assertEqual((st2, changed), (st, False))
        _, changed = delegate.set_level({}, 'recommend')   # the default is in effect already
        self.assertFalse(changed)
        with self.assertRaises(ValueError) as e:
            delegate.set_level({}, 'all')
        self.assertEqual(str(e.exception), 'autonomy: all is not a level (watch, recommend or act)')

    def test_a_start_and_a_stop_keep_the_level_and_a_start_may_set_it(self):
        st, err = delegate.start({'on': False, 'autonomy': 'watch'}, [757], SINCE)
        self.assertIsNone(err)
        self.assertEqual(st['autonomy'], 'watch')
        self.assertEqual(delegate.stop(st, NOW)['autonomy'], 'watch')
        st, err = delegate.start({'autonomy': 'watch'}, [757], SINCE, autonomy='act')
        self.assertEqual(st['autonomy'], 'act')
        st, err = delegate.start({}, [757], SINCE, autonomy='all')
        self.assertIsNone(st)
        self.assertEqual(err, 'autonomy: all is not a level (watch, recommend or act)')

    def test_the_page_is_given_the_level_and_the_texts_on_and_off(self):
        on = {'on': True, 'since': SINCE, 'issues': [], 'last_check': None, 'autonomy': 'act'}
        self.assertEqual(delegate.page(on, True)['autonomy']['level'], 'act')
        self.assertEqual(delegate.page({}, False)['autonomy'], delegate.autonomy_of({}))
        self.assertEqual(delegate.page({'autonomy': 'watch'}, False)['autonomy']['level'], 'watch')

    def test_bosun_delegate_says_the_level_on_a_line_that_starts_autonomy(self):
        lines = delegate.show({}, NOW, False).splitlines()
        self.assertTrue(any(ln.startswith('autonomy: recommend ') for ln in lines), lines)
        on = {'on': True, 'since': SINCE, 'issues': [], 'last_check': NOW - 120, 'autonomy': 'watch'}
        lines = delegate.show(on, NOW, True).splitlines()
        self.assertEqual(sum(1 for ln in lines if ln.startswith('autonomy: ')), 1)
        self.assertTrue(any(ln.startswith('autonomy: watch (') for ln in lines), lines)


class Range(unittest.TestCase):
    def test_the_interval_is_2_to_30_minutes(self):
        self.assertEqual(resources.value('delegate_every_min', '2'), 2)
        with self.assertRaises(ValueError) as e:
            resources.value('delegate_every_min', '1')
        self.assertEqual(str(e.exception), 'delegate_every_min: 1 is out of range (2 to 30 minutes)')
        self.assertEqual(resources.parse('delegate_every_min=1\n')['delegate_every_min'], 4)

    def test_no_text_says_1_to_30_or_a_check_at_each_pass(self):
        for name in ('bosun', 'README.md', 'web/app.js', 'web/delegate.py', 'web/resources.py'):
            with open(os.path.join(base.REPO, name), encoding='utf-8') as f:
                text = f.read()
            self.assertNotIn('1 to 30', text, name)
            self.assertNotIn('check at each pass', text, name)


class Command(unittest.TestCase):
    """bosun delegate start --autonomy and bosun delegate autonomy, through the stand-ins of test_delegate_bosun.py."""
    setUpClass = base.Delegate.__dict__['setUpClass']
    tearDownClass = base.Delegate.__dict__['tearDownClass']
    setUp = base.Delegate.setUp
    bosun, acts, typed, state, logged = (base.Delegate.bosun, base.Delegate.acts, base.Delegate.typed, base.Delegate.state,
                                       base.Delegate.logged)

    def test_start_autonomy_sets_it_with_every_in_either_order(self):
        r = self.bosun('delegate', 'start', '--autonomy', 'watch', '--every', '3', '757')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.state()['autonomy'], self.state()['every'], self.state()['issues']), ('watch', 3, [757]))
        self.assertIn('delegate: autonomy watch, by the owner, from the command line', self.logged())
        self.bosun('delegate', 'stop')
        r = self.bosun('delegate', 'start', '--every', '5', '--autonomy', 'act', '757', '758')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.state()['autonomy'], self.state()['every'], self.state()['issues']), ('act', 5, [757, 758]))
        self.assertTrue(any(ln.startswith('autonomy: act (') for ln in self.bosun('delegate').stdout.splitlines()))

    def test_start_with_a_word_that_is_not_a_level_is_refused_with_the_levels_named(self):
        for bad in ('all', '', 'Watch'):
            r = self.bosun('delegate', 'start', '--autonomy', bad, '757')
            self.assertEqual(r.returncode, 2, bad)
            self.assertIn('watch, recommend or act', r.stderr, bad)
            self.assertFalse(os.path.exists(os.path.join(self.root, 'delegate.json')))
            self.assertEqual(self.acts(), [])
        self.assertEqual(self.bosun('delegate', 'start', '--autonomy').returncode, 2)

    def test_start_every_1_is_refused_with_the_range_named(self):
        r = self.bosun('delegate', 'start', '--every', '1', '757')
        self.assertEqual(r.returncode, 2)
        self.assertIn('2 to 30', r.stderr)
        self.assertEqual(self.acts(), [])

    def test_a_start_and_a_stop_keep_the_level_set_before(self):
        r = self.bosun('delegate', 'autonomy', 'act')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.bosun('delegate', 'start', '757')
        self.assertEqual(self.state()['autonomy'], 'act')
        self.bosun('delegate', 'stop')
        self.assertEqual(self.state()['autonomy'], 'act')

    def test_autonomy_while_off_is_kept_and_logged_and_nothing_is_typed(self):
        r = self.bosun('delegate', 'autonomy', 'watch')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()['autonomy'], 'watch')
        self.assertFalse(self.state().get('on'))
        self.assertIn('delegate: autonomy watch, by the owner, from the command line', self.logged())
        self.assertEqual(self.typed(), [])
        self.assertTrue(any(ln.startswith('autonomy: watch (') for ln in self.bosun('delegate').stdout.splitlines()))

    def test_autonomy_while_on_is_typed_into_the_window(self):
        self.bosun('delegate', 'start', '757')
        start = len(self.typed())
        r = self.bosun('delegate', 'autonomy', 'act')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.typed()[start:], ['tmux send-keys -t watchbill:delegate -l [bosun] autonomy: act',
                                                'tmux send-keys -t watchbill:delegate Enter'])
        self.assertIn('delegate: autonomy act, by the owner, from the command line', self.logged())
        self.assertIn('delegate: sent [bosun] autonomy: act', self.logged())

    def test_autonomy_while_on_with_no_window_is_kept_and_not_typed(self):
        self.bosun('delegate', 'start', '757')
        open(os.path.join(self.root, 'windows'), 'w').close()
        start = len(self.typed())
        self.assertEqual(self.bosun('delegate', 'autonomy', 'watch').returncode, 0)
        self.assertEqual(self.state()['autonomy'], 'watch')
        self.assertEqual(self.typed()[start:], [])

    def test_a_set_to_the_level_in_effect_changes_nothing_and_sends_nothing(self):
        self.bosun('delegate', 'start', '757')
        start, logged = len(self.typed()), len(self.logged())
        r = self.bosun('delegate', 'autonomy', 'recommend')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.typed()[start:], [])
        self.assertEqual(self.logged()[logged:], [])
        self.assertNotIn('autonomy', self.state())

    def test_a_word_that_is_not_a_level_is_refused(self):
        for args in (('autonomy', 'all'), ('autonomy',), ('autonomy', 'act', 'watch')):
            r = self.bosun('delegate', *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn('watch, recommend or act', r.stderr, args)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'delegate.json')))

    def test_the_page_says_who_made_the_change(self):
        r = subprocess.run([base.BOSUN, 'delegate', 'autonomy', 'act'], capture_output=True, text=True, timeout=60,
                           env={**self.env, 'BOSUN_ROOT': self.root, 'BOSUN_REPORTS': self.reports,
                                'BOSUN_DELEGATE_FROM': 'the page at 10.0.0.2'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('delegate: autonomy act, by the owner, from the page at 10.0.0.2', self.logged())


class Server(unittest.TestCase):
    """The page's dropdown runs the fixed `bosun delegate autonomy <level>` with the token; the level is one of three."""
    def setUp(self):
        with open(os.path.join(CONFIG, 'web.env'), 'w') as f:
            f.write('BOSUN_WEB_TOKEN=secret\n')

    def tearDown(self):
        try:
            os.remove(os.path.join(CONFIG, 'web.env'))
        except OSError:
            pass

    def run_(self, body, auth='Bearer secret'):
        p = mock.MagicMock()
        p.communicate.return_value = ('', None)
        p.returncode = 0
        with mock.patch.object(server.subprocess, 'Popen', return_value=p) as popen, \
                mock.patch.object(server, 'DELEGATE', os.path.join(tempfile.mkdtemp(), 'none.json')):
            code, obj = server.delegate_action(auth, 'autonomy', body, '10.0.0.2')
        return code, obj, popen

    def test_the_dropdown_runs_bosun_delegate_autonomy_with_the_level(self):
        for lv in ('watch', 'recommend', 'act'):
            code, obj, popen = self.run_(json.dumps({'level': lv}).encode())
            self.assertEqual(code, 200, obj)
            self.assertEqual(popen.call_args[0][0], [server.BOSUN, 'delegate', 'autonomy', lv])
            self.assertIn('autonomy', obj)   # the level in effect, for the page

    def test_a_level_it_does_not_know_is_refused_and_nothing_runs(self):
        for body in (b'{"level": "all"}', b'{"level": "--help"}', b'{"level": 1}', b'not json', b'{}'):
            code, obj, popen = self.run_(body)
            self.assertEqual(code, 400, body)
            popen.assert_not_called()

    def test_without_the_token_nothing_runs(self):
        code, _, popen = self.run_(b'{"level": "act"}', auth='Bearer wrong')
        self.assertEqual(code, 401)
        popen.assert_not_called()
        os.remove(os.path.join(CONFIG, 'web.env'))
        code, _, popen = self.run_(b'{"level": "act"}')
        self.assertEqual(code, 403)
        popen.assert_not_called()

    def test_its_address_is_a_post_of_the_server(self):
        self.assertIn("r'/api/delegate/(start|stop|check|autonomy)'", read('server.py'))

    def test_the_settings_carry_the_level_and_its_texts(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, 'delegate.json'), 'w') as f:
            json.dump({'autonomy': 'watch'}, f)
        with mock.patch.object(server, 'DELEGATE', os.path.join(d, 'delegate.json')):
            a = server.settings()['autonomy']
        self.assertEqual(a['level'], 'watch')
        self.assertEqual(a['never'], NEVER)
        shutil.rmtree(d)


@unittest.skipUnless(NODE, 'node is not installed')
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        stand_ins = '''
let state = null, delegateNote = '', delegateBusy = false, html = '';
const el = { title: '', attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } };
const $ = () => el, morph = (e, h) => { html = h; }, tick = () => {}, storedToken = () => '';
const now = () => %d;''' % NOW
        cls.lib = '\n'.join([stand_ins, const(js, 'esc'), const(js, 'pill'), const(js, 'h3'), function(js, 'dur'),
                             function(js, 'at'), function(js, 'dl'), function(js, 'closeBar'), function(js, 'ghLink'),
                             function(js, 'delegateMark'), const(js, 'DELEGATE_COLOUR'), function(js, 'delegateIcon'),
                             function(js, 'everyText'), function(js, 'everyNote'), function(js, 'autonomyHelp'), function(js, 'autonomyHelpHtml'),
                             function(js, 'autonomyField'),
                             function(js, 'renderDelegatePane')])
        cls.autonomy = delegate.autonomy_of({})

    def run_js(self, code):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify((() => {{ {code} }})()));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_the_help_under_the_dropdown_is_the_levels_explanation_and_what_it_never_does(self):
        a = json.dumps(self.autonomy)
        for lv, text in (('watch', WATCH), ('recommend', RECOMMEND), ('act', ACT)):
            self.assertEqual(self.run_js(f'return autonomyHelp({a}, {json.dumps(lv)});'), [text, NEVER])

    def test_the_dropdown_has_the_three_levels_the_one_in_effect_chosen(self):
        a = json.dumps({**self.autonomy, 'level': 'watch'})
        h = self.run_js(f'return autonomyField({a}, false);')
        self.assertIn("First Mate&#39;s autonomy", h)
        self.assertIn('data-autonomy', h)
        for lv in ('watch', 'recommend', 'act'):
            self.assertIn(f'<option value="{lv}"', h)
        self.assertIn('<option value="watch" selected>', h)
        self.assertIn(WATCH, h)
        self.assertIn(NEVER, h)
        select = r'<select[^>]* disabled[ >]'
        self.assertNotRegex(h, select)
        self.assertRegex(self.run_js(f'return autonomyField({a}, true);'), select)   # read-only: no token configured

    def test_the_settings_page_puts_it_beside_check_every_and_saves_it_at_once(self):
        js = read('app.js')
        self.assertIn('autonomyField(', function(js, 'renderSettings'))
        js = js.replace('async function ', 'function ')
        self.assertIn("'/api/delegate/autonomy'", function(js, 'setAutonomy'))
        self.assertNotIn('data-autonomy', function(js, 'saveSettings'))   # not by the Save button

    def test_the_interval_help_says_2_to_30_minutes(self):
        note = self.run_js('return everyNote({delegate_repos: 3});')
        self.assertIn('2 to 30 minutes', note)

    def test_the_pane_shows_the_level_as_a_label_with_its_explanation_as_tooltip(self):
        on = {'on': True, 'window': True, 'period': 240, 'every': 4, 'every_from': 'setting', 'since': NOW - 3600,
              'last_check': NOW - 120, 'result': 'no change', 'issues': [], 'questions': [], 'sent': [],
              'autonomy': {**self.autonomy, 'level': 'act'}}
        for d in (on, {'on': False, 'window': False, 'period': 240, 'autonomy': {**self.autonomy, 'level': 'watch'}}):
            h = self.run_js(f'state = {{ delegate: {json.dumps(d)}, stop: false }}; renderDelegatePane(); return html;')
            lv = d['autonomy']['level']
            text = {'act': ACT, 'watch': WATCH}[lv]
            self.assertIn(f'data-autonomy-pill="{lv}"', h)
            self.assertIn(f'title="{text} {NEVER}"', h)
            self.assertIn(f'>autonomy: {lv}</span>', h)


if __name__ == '__main__':
    unittest.main()
