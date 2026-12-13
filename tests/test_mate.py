"""The agent of Agent delegation is the Mate (#116): the symbol's tooltip and aria-label, the pane's line under its title
and `bosun delegate` say Mate; "Agent delegation" stays the feature's name. app.js's functions run in node, with the few
things of the page they touch as stand-ins."""
import json
import shutil
import subprocess
import unittest

from helpers import NOW
from test_motion import const, function, read

import delegate  # noqa: E402  (helpers puts web/ on the path)

NODE = shutil.which('node')


class Show(unittest.TestCase):
    def test_bosun_delegate_begins_mate_on_or_mate_off(self):
        self.assertEqual(delegate.show({}, NOW, False).splitlines()[0], 'Mate: off')
        st = {'on': True, 'since': NOW - 3600, 'issues': [], 'last_check': NOW - 120}
        self.assertRegex(delegate.show(st, NOW, True).splitlines()[0], r'^Mate: on since \d{4}-\d\d-\d\d \d\d:\d\d, checked 2m ago$')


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
                             function(js, 'renderDelegate'), function(js, 'renderDelegatePane')]
                            + ([function(js, 'everyText')] if 'function everyText(' in js else []))

    def run_js(self, code):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify((() => {{ {code} }})()));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def on(self, **more):
        return {'on': True, 'window': True, 'period': 240, 'every': 4, 'every_from': 'setting', 'since': NOW - 3600,
                'last_check': NOW - 120, 'result': 'no change', 'issues': [], 'questions': [], 'sent': [], **more}

    def mark(self, d):
        return self.run_js(f'return delegateMark({json.dumps(d)}, {NOW});')

    def tooltip(self, d):
        return self.run_js(f'state = {{ delegate: {json.dumps(d)} }}; renderDelegate(); return [el.title, el.attrs["aria-label"]];')

    def test_the_four_words_of_the_symbol(self):
        q = [{'where': 'watchbill#771', 'url': 'u'}]
        self.assertEqual(self.mark(self.on(questions=q)),
                         {'label': 'Mate: on · checked 2m ago · 1 question open', 'state': 'on', 'count': 1})
        self.assertEqual(self.mark({'on': False, 'window': False, 'period': 240}),
                         {'label': 'Mate: off', 'state': 'off', 'count': 0})
        self.assertEqual(self.mark(self.on(last_check=NOW - 481)), {'label': 'Mate: a check is late', 'state': 'late', 'count': 0})
        self.assertEqual(self.mark(self.on(window=False)), {'label': 'Mate: its window is gone', 'state': 'gone', 'count': 0})
        m = self.mark(self.on(last_check=NOW - 481, questions=q))
        self.assertEqual((m['label'], m['count']), ('Mate: a check is late · 1 question open', 1))
        self.assertEqual(self.mark(self.on(last_check=None, since=NOW - 100))['label'], 'Mate: on · not checked yet')

    def test_the_tooltip_and_the_aria_label_are_those_words(self):
        q = [{'where': 'watchbill#771', 'url': 'u'}]
        for d, words in ((self.on(questions=q), 'Mate: on · checked 2m ago · 1 question open'),
                         ({'on': False, 'window': False, 'period': 240}, 'Mate: off'),
                         (self.on(last_check=NOW - 481), 'Mate: a check is late'),
                         (self.on(window=False), 'Mate: its window is gone')):
            self.assertEqual(self.tooltip(d), [words, words])

    def test_the_symbol_says_mate_off_before_the_page_has_its_state(self):
        html = read('index.html')
        import re
        button = re.search(r'<button[^>]*id="delegate"[^>]*>', html).group(0)
        self.assertIn('aria-label="Mate: off"', button)
        self.assertIn('title="Mate: off"', button)

    def test_the_pane_is_agent_delegation_and_says_what_the_mate_does(self):
        html = self.run_js(f'state = {{ delegate: {json.dumps(self.on())}, stop: false }}; renderDelegatePane(); return html;')
        self.assertIn('Agent delegation</span>', html)
        self.assertIn('The Mate acts for you within your limits while you are away.', html)
        self.assertIn('on · checked 2m ago', html)
        self.assertNotIn('Mate: on', html)   # the title says whose state it is
        off = self.run_js("state = { delegate: { on: false, window: false, period: 240 }, stop: false }; renderDelegatePane(); return html;")
        self.assertIn('The Mate acts for you within your limits while you are away.', off)


if __name__ == '__main__':
    unittest.main()
