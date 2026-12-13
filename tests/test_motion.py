"""The page's motion and the left column's cards (#56). CI has no browser: what the stylesheets and the script say is
read as text, and the script's pure parts (the cards' layout, the shape of a value that eases) run in node where it is
installed (Fedora's nodejs)."""
import json
import os
import re
import shutil
import subprocess
import unittest

from helpers import WEB


def read(name):
    with open(os.path.join(WEB, name), encoding='utf-8') as f:
        return f.read()


def function(js, name):
    """A top-level function of the script, from its line to the closing brace at the start of a line."""
    m = re.search(r'^function %s\(.*?^\}' % re.escape(name), js, re.S | re.M)
    if m is None:
        raise AssertionError(f'app.js has no function {name}')
    return m.group(0)


def const(js, name):
    m = re.search(r'^const %s = .*?;$' % re.escape(name), js, re.S | re.M)
    if m is None:
        raise AssertionError(f'app.js has no const {name}')
    return m.group(0)


DEFAULT = ['resources', 'tokens', 'merged', 'lengths', 'time', 'waits', 'defects', 'stops']


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.input, cls.css = read('app.js'), read('input.css'), read('app.css')

    def test_no_motion_where_the_browser_asks_for_reduced_motion(self):
        m = re.search(r'@media \(prefers-reduced-motion: reduce\) \{(.*?)\n\}', self.input, re.S)
        self.assertIsNotNone(m, 'input.css has no rule for reduced motion')
        self.assertIn('animation: none !important', m.group(1))
        self.assertIn('transition: none !important', m.group(1))
        # and the compiled stylesheet, which the page loads, has it
        self.assertRegex(self.css, r'@media \(prefers-reduced-motion:\s*reduce\)\{[^}]*animation:none!important')

    def test_every_animation_of_the_script_asks_first(self):
        # one place starts an animation of the script, and one eases a value; both ask moving() first
        self.assertEqual(self.js.count('.animate('), 1)
        self.assertIn('moving()', function(self.js, 'anim'))
        self.assertEqual(self.js.count('requestAnimationFrame(step)'), 2)
        self.assertIn('moving()', function(self.js, 'ease'))
        self.assertTrue("matchMedia('(prefers-reduced-motion: reduce)')" in self.js)

    def test_live_updates_patch_the_page_rather_than_replace_it(self):
        for f in ('drawTables', 'renderCharts', 'renderResources', 'renderDetail', 'renderResourcePane', 'renderKpiPane'):
            body = function(self.js, f)
            self.assertNotIn('.innerHTML =', body, f)
            self.assertIn('morph(', body, f)
        self.assertIn('flip(', function(self.js, 'renderTables'))
        self.assertIn('flip(', function(self.js, 'renderCharts'))

    def test_the_layout_is_kept_in_the_browser(self):
        for text in ("const CARD_KEY = 'bosun-web.cards';", 'localStorage.setItem(CARD_KEY', 'localStorage.getItem(CARD_KEY)'):
            self.assertTrue(text in self.js, f'app.js has no {text}')

    def test_the_default_order_is_every_card_of_the_column(self):
        ids = re.findall(r"\['([a-z]+)', '[^']+'\]", const(self.js, 'CARDS'))
        self.assertEqual(ids, DEFAULT)
        charts = function(self.js, 'renderCharts')
        for i in DEFAULT[1:6]:
            self.assertIn(f"card('{i}'", charts)
        self.assertIn("cardAttrs('resources')", function(self.js, 'resourcesCard'))
        self.assertIn("card('defects'", function(self.js, 'defectsCard'))
        self.assertIn("card('stops'", function(self.js, 'stopsCard'))

    def test_a_card_is_moved_by_its_handle_with_the_mouse_or_the_keys(self):
        # the drag follows the pointer (#72): pointer events, no native drag and drop and its blue line
        h = function(self.js, 'handle')
        self.assertNotIn('draggable', h)
        self.assertIn('data-card-handle', h)
        self.assertIn('touch-none', h)
        for text in ("'pointerdown'", "'pointermove'", "'pointerup'", 'e.altKey', "'ArrowUp'", "'ArrowDown'"):
            self.assertTrue(text in self.js, f'app.js has no {text}')
        self.assertNotIn("'dragstart'", self.js)
        self.assertNotIn('card-drop', read('index.html'))

    def test_the_dragged_item_is_held_semi_transparent(self):
        # #74: as SortableJS and the browser's own drag, the lifted copy is held at 80 % opacity
        m = re.search(r'\.drag-up\s*\{([^}]*)\}', self.input)
        self.assertIsNotNone(m, 'input.css has no .drag-up')
        self.assertIn('opacity: 0.8', m.group(1))
        self.assertIn('.drag-up', self.css)

    def test_the_warning_mark_has_room_round_its_sign(self):
        # the warning mark beside a queue's name is 16 px across, 6 px from the word
        b = function(self.js, 'badge')
        for c in ('h-4', 'w-4', 'ml-1.5', 'text-[10px]'):
            self.assertIn(c, b.split('class="', 1)[1].split('"', 1)[0].split(), f'the mark has no {c}')

    def test_the_menu_lists_every_card_with_a_check_and_reset(self):
        html = read('index.html')
        self.assertIn('id="cards-menu"', html)
        self.assertIn('id="cards"', html)
        menu = function(self.js, 'renderCardMenu')
        self.assertIn('type="checkbox"', menu)
        self.assertIn('data-card-show', menu)
        self.assertIn('Reset', menu)


NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    """The pure functions of the script, run in node."""
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([const(js, 'CARDS'), const(js, 'DEFAULT_ORDER'), function(js, 'layoutOf'),
                             function(js, 'placeBefore'), function(js, 'parts'), function(js, 'shapeOf'), function(js, 'fmt')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_the_default_layout(self):
        for kept in ('null', '"junk"', '{}', '{"order": 3, "hidden": "x"}'):
            self.assertEqual(self.run_js(f'(l => [l.order, [...l.hidden]])(layoutOf({kept}))'), [DEFAULT, []], kept)

    def test_a_kept_layout_keeps_its_order_and_drops_what_is_unknown(self):
        got = self.run_js('(l => [l.order, [...l.hidden]])(layoutOf({order: ["stops", "gone", "tokens", "stops"], '
                          'hidden: ["merged", "gone"]}))')
        # the kept cards first in their order; a card it did not name comes after the one before it by default
        self.assertEqual(got, [['resources', 'stops', 'tokens', 'merged', 'lengths', 'time', 'waits', 'defects'], ['merged']])

    def test_place_a_card_before_another_or_last(self):
        self.assertEqual(self.run_js('placeBefore(["a", "b", "c", "d"], "d", "b")'), ['a', 'd', 'b', 'c'])
        self.assertEqual(self.run_js('placeBefore(["a", "b", "c", "d"], "a", null)'), ['b', 'c', 'd', 'a'])
        self.assertEqual(self.run_js('placeBefore(["a", "b", "c"], "b", "b")'), ['a', 'b', 'c'])

    def test_two_values_of_one_shape_ease(self):
        self.assertTrue(self.run_js('shapeOf(parts("5h 35% · 7d 12%")) === shapeOf(parts("5h 40% · 7d 13%"))'))
        self.assertFalse(self.run_js('shapeOf(parts("≈1.4M")) === shapeOf(parts("≈980k"))'))
        # in an attribute only numbers with a point ease: an arc's flags are part of the shape
        self.assertEqual(self.run_js('parts("M41,41L41.00,1.00A40,40 0 0 1 81.00,41.00Z", true).nums'),
                         ['41.00', '1.00', '81.00', '41.00'])
        self.assertFalse(self.run_js('shapeOf(parts("A40,40 0 0 1 1.5,2.5", true)) === shapeOf(parts("A40,40 0 1 1 1.5,2.5", true))'))
        self.assertEqual(self.run_js('[fmt(6.4, "07"), fmt(1.26, "1.5"), fmt(12.6, "35")]'), ['06', '1.3', '13'])


if __name__ == '__main__':
    unittest.main()
