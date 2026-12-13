"""The left panel can be hidden on a wide screen too (#110), as VS Code hides its side bar: the button at the left of the
header, shown at every width, hides and shows it, and so does Ctrl+B (⌘B on a Mac) unless the focus is in a text
field; the choice is kept in the browser. The button's sign is a panel's, drawn by the page itself: a rectangle with
its left column filled while the panel is shown, outlined while it is hidden. On a phone (#92, #111) the same button
slides the panel over the page. The script's pure parts run in node where it is installed, the rest read as text."""
import json
import re
import shutil
import subprocess
import unittest

from test_motion import const, function, read
from test_phone import classes

NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([function(js, 'panelShown'), function(js, 'panelKeyed'), function(js, 'panelTitle'),
                             function(js, 'panelSign')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_the_panel_is_shown_until_it_is_chosen_hidden(self):
        self.assertTrue(self.run_js('panelShown(null)'))
        self.assertFalse(self.run_js("panelShown('hidden')"))
        self.assertTrue(self.run_js("panelShown('shown')"))
        self.assertTrue(self.run_js("panelShown('anything else')"))

    def test_ctrl_b_or_cmd_b_on_a_mac_toggles_it(self):
        k = lambda **e: self.run_js(f'panelKeyed({json.dumps(e)})')
        self.assertTrue(k(key='b', ctrl=True))
        self.assertTrue(k(key='B', ctrl=True))   # caps lock
        self.assertTrue(k(key='b', meta=True, mac=True))
        self.assertFalse(k(key='b', ctrl=True, mac=True))   # on a Mac, ⌘B
        self.assertFalse(k(key='b', meta=True))
        self.assertFalse(k(key='b'))
        self.assertFalse(k(key='c', ctrl=True))
        self.assertFalse(k(key='b', ctrl=True, shift=True))
        self.assertFalse(k(key='b', ctrl=True, alt=True))

    def test_not_while_a_text_field_has_the_focus(self):
        self.assertFalse(self.run_js("panelKeyed({ key: 'b', ctrl: true, typing: true })"))
        self.assertFalse(self.run_js("panelKeyed({ key: 'b', meta: true, mac: true, typing: true })"))

    def test_the_tooltip_names_the_key(self):
        self.assertEqual(self.run_js('panelTitle(true, false)'), 'Hide the panel (Ctrl+B)')
        self.assertEqual(self.run_js('panelTitle(false, false)'), 'Show the panel (Ctrl+B)')
        self.assertEqual(self.run_js('panelTitle(true, true)'), 'Hide the panel (⌘B)')
        self.assertEqual(self.run_js('panelTitle(false, true)'), 'Show the panel (⌘B)')

    def test_the_sign_is_a_panel_its_left_column_filled_while_shown(self):
        on, off = self.run_js('[panelSign(true), panelSign(false)]')
        for svg in (on, off):
            self.assertTrue(svg.startswith('<svg'), svg)
            self.assertIn('aria-hidden="true"', svg)
            self.assertIn('<rect', svg)   # the frame
            self.assertNotIn('M4 7h16', svg)   # not the three lines of a menu
        self.assertIn('data-sign="shown"', on)
        self.assertIn('data-sign="hidden"', off)
        fill = lambda svg: re.findall(r'<rect[^>]*fill="currentColor"', svg)
        self.assertEqual(len(fill(on)), 1)   # the left column, filled
        self.assertEqual(fill(off), [])      # outlined: the frame and its line alone


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.html, cls.css, cls.input = read('app.js'), read('index.html'), read('app.css'), read('input.css')

    def test_the_button_is_shown_at_every_width_with_the_panels_sign(self):
        header = self.html.split('<header', 1)[1].split('</header>', 1)[0]
        self.assertLess(header.index('id="menu"'), header.index('Bosun</span>'))
        c = classes(header, 'id="menu"')
        self.assertNotIn('md:hidden', c)
        self.assertFalse([k for k in c if k.endswith(':hidden')], c)
        button = re.search(r'<button[^>]*id="menu".*?</button>', header, re.S).group(0)
        # as a phone first has it (#92); the script draws it as the panel is once it runs (signPanel)
        self.assertIn('data-sign="hidden"', button)
        self.assertNotIn('M4 7h16', button)   # no ☰
        self.assertRegex(button, r'title="Show the panel \(Ctrl\+B\)"')
        self.assertRegex(button, r'aria-label="Show the panel"')

    def test_on_a_wide_screen_the_choice_hides_the_panel_and_the_activity_takes_the_width(self):
        self.assertIn('wide:data-gone:hidden', classes(self.html, 'id="charts"'))
        self.assertIn('flex-1', classes(self.html, 'id="main"'))
        self.assertTrue(re.search(r'wide\\:data-gone\\:hidden', self.css), 'app.css has no wide:data-gone:hidden')

    def test_wide_and_phone_are_each_others_opposite(self):
        # phone: narrower than md, or a touch device whose short side is below 500 px (#111); wide: the rest
        self.assertIn('@custom-variant phone', self.input)
        self.assertIn('@custom-variant wide', self.input)
        self.assertIn("const PHONE = '(width < 48rem), (pointer: coarse) and (height < 500px)'", self.js)
        phone = re.search(r'@custom-variant phone \{\s*@media ([^{]*)\{', self.input).group(1).strip()
        self.assertEqual(phone, '(width < 48rem), (pointer: coarse) and (height < 500px)')
        wide = re.search(r'@custom-variant wide \{\s*@media ([^{]*)\{', self.input).group(1).strip()
        self.assertEqual(wide, '(width >= 48rem) and (pointer: fine), (width >= 48rem) and (pointer: none), '
                               '(width >= 48rem) and (height >= 500px)')

    def test_the_choice_is_kept_in_the_browser(self):
        self.assertIn("const PANEL_KEY = 'bosun-web.panel'", self.js)
        f = function(self.js, 'setPanel')
        self.assertIn("localStorage.setItem(PANEL_KEY", f)
        self.assertIn("toggleAttribute('data-gone'", f)
        self.assertIn('localStorage.getItem(PANEL_KEY)', self.js)

    def test_the_button_and_the_key_do_the_same(self):
        t = function(self.js, 'togglePanel')
        self.assertIn('narrow()', t)
        self.assertIn("setCharts(chartsAfter(chartsOpen, 'menu'))", t)
        self.assertIn('setPanel(!panelOn)', t)
        self.assertIn("if (e.target.closest('#menu')) { togglePanel(); return; }", self.js)
        m = re.search(r"document\.addEventListener\('keydown', \(e\) => \{\n  if \(!panelKeyed\((.*?)\)\) return;\n(.*?)\n\}\);",
                      self.js, re.S)
        self.assertIsNotNone(m, 'app.js has no handler of Ctrl+B')
        self.assertIn('typing(e.target)', m.group(1))
        self.assertIn('e.preventDefault()', m.group(2))
        self.assertIn('togglePanel()', m.group(2))

    def test_a_text_field_is_an_input_a_text_area_a_select_or_editable(self):
        f = const(self.js, 'typing')
        for k in ('input', 'textarea', 'select', 'isContentEditable'):
            self.assertIn(k, f)

    def test_the_sign_and_the_tooltip_follow_what_is_shown(self):
        s = function(self.js, 'signPanel')
        for k in ('panelSign(', 'panelTitle(', "'aria-expanded'", "'aria-label'", 'narrow() ? chartsOpen : panelOn'):
            self.assertIn(k, s)
        self.assertIn('signPanel()', function(self.js, 'setCharts'))
        self.assertIn('signPanel()', function(self.js, 'setPanel'))


if __name__ == '__main__':
    unittest.main()
