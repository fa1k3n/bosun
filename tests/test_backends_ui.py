"""The backends on the page (#126): Settings → Backends, a card per backend and the chosen one's settings; the header's
count of slots over all backends; the left panel's slots of each backend; a session on a backend over ssh, named in its
row, with its terminal line in its pane. CI has no browser: the script is read as text, and its pure parts run in node,
as test_motion.py runs them."""
import json
import shutil
import subprocess
import unittest

from test_motion import const, function, read

NODE = shutil.which('node')


def backend(name, local=False, state='online', s=(0, 1), b=(0, 0), check=None, **more):
    return {'name': name, 'host': None if local else f'me@{name}', 'reached_by': 'this machine' if local else f'me@{name}',
            'local': local, 'available': 'always' if local else 'reachable', 'drain': state == 'drained',
            'sessions': {'used': s[0], 'slots': s[1]}, 'builds': {'used': b[0], 'slots': b[1]}, 'build_memory_gb': 6,
            'has': {'found': [], 'added': []}, 'checkouts': None, 'checkout': '/x/watchbill', 'check': check,
            'state': state, 'jobs': [], **more}


ONLINE = {'t': 100, 'reachable': True, 'wb': 'wb 0.14.0 (10b1871)', 'matches': True, 'os': 'fedora 45', 'load': 3.1, 'cores': 8}
ASLEEP = {'t': 200, 'reachable': False, 'wb': None, 'matches': False, 'os': None, 'load': None, 'cores': None}


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # an async function is read as one: its text is what is asked here
        cls.js, cls.html, cls.css = read('app.js').replace('async function ', 'function '), read('index.html'), read('app.css')

    def test_settings_has_a_list_of_sections_with_backends(self):
        s = function(self.js, 'renderSettings')
        self.assertIn('data-section="backends"', s)
        self.assertIn('data-section="general"', s)
        self.assertIn('renderBackends(', s)

    def test_the_backends_are_patched_live(self):
        r = function(self.js, 'renderBackends')
        self.assertIn('morph(', r)
        self.assertNotIn('.innerHTML =', r)
        self.assertIn('renderBackends()', function(self.js, 'connect'))

    def test_a_card_says_its_state_its_wb_its_slots_and_what_it_has(self):
        c = function(self.js, 'backendCard')
        for text in ('Bosun runs here', 'backendState(', 'slotsOf(', 'builds off', 'GiB each', 'has.found', 'has.added',
                     'data-backend='):
            self.assertIn(text, c)

    def test_the_settings_of_the_chosen_one(self):
        f = function(self.js, 'backendSettings')
        for text in ('Reached by', 'Runs', 'Session slots', 'Build slots', 'type="range"', 'Available', 'Always',
                     'When reachable', 'Has', '+ add', 'Checkouts', 'wbLine(', 'Check now', 'Undrain', 'Drain', 'Remove',
                     'lets what runs finish and sends no new job here'):
            self.assertIn(text, f)
        self.assertNotIn('On demand', f)   # AWS's, a later piece
        self.assertIn('+ Add a backend', function(self.js, 'renderBackends'))

    def test_each_change_posts_with_the_token(self):
        a = function(self.js, 'backendAct')
        self.assertIn("'/api/backend/' + act", a)
        self.assertIn("await ask('POST', '/api/backend/' + act, t, body)", a)
        self.assertIn('forgetToken()', a)   # a token refused is forgotten, as the settings do

    def test_remove_asks_first(self):
        f = function(self.js, 'backendSettings')
        self.assertIn('data-backend-remove-go', f)
        self.assertIn('removing', f)

    def test_the_header_counts_over_the_backends(self):
        self.assertIn('headerSlots(s)', function(self.js, 'drawTables'))

    def test_the_left_panel_shows_each_backends_slots(self):
        self.assertIn('backendRows(', function(self.js, 'resourcesCard'))

    def test_a_remote_session_names_its_backend_and_its_terminal_line(self):
        self.assertIn('onBackend(', function(self.js, 'runningCells'))
        d = function(self.js, 'renderDetail')
        self.assertIn('d.attach', d)
        self.assertIn('d.backend', d)

    def test_the_phone_stacks_the_cards_over_the_settings(self):
        r = function(self.js, 'renderBackends')
        self.assertIn('max-md:grid-cols-1', r)
        self.assertIn('max-md\\:grid-cols-1', self.css)   # and the compiled stylesheet has it

    def test_the_stylesheet_has_the_classes(self):
        self.assertIn('accent-sky-500', function(self.js, 'backendSettings'))
        self.assertIn('accent-sky-500', self.css)


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([const(js, 'QUEUE'), function(js, 'headerSlots'), function(js, 'backendState'),
                             function(js, 'wbLine'), function(js, 'hasAfter'), function(js, 'onBackend'),
                             function(js, 'slotsOf'), function(js, 'backendRows')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    SLOTS = {'builds': {'used': 1, 'total': 2}, 'sessions': {'used': 2, 'total': 2, 'outside': 1},
             'plans': {'used': 0, 'total': 1}}

    def head(self, bs):
        return self.run_js(f'headerSlots({json.dumps({"slots": self.SLOTS, "backends": bs})})')

    def test_one_backend_the_header_is_as_before(self):
        for bs in ([], [backend('nuc', True, s=(2, 2), b=(1, 2))]):
            self.assertEqual(self.head(bs), {'backends': 0, 'rows': [
                {'queue': 'builds', 'used': 1, 'total': 2, 'outside': 0},
                {'queue': 'sessions', 'used': 2, 'total': 2, 'outside': 1},
                {'queue': 'plans', 'used': 0, 'total': 1, 'outside': 0}]})

    def test_more_the_header_counts_over_them(self):
        bs = [backend('nuc', True, s=(1, 2), b=(1, 2)), backend('laptop', s=(1, 1)), backend('spare', s=(0, 4), b=(0, 4))]
        self.assertEqual(self.head(bs), {'backends': 3, 'rows': [
            {'queue': 'sessions', 'used': 2, 'total': 7, 'outside': 1},
            {'queue': 'builds', 'used': 1, 'total': 6, 'outside': 0},
            {'queue': 'plans', 'used': 0, 'total': 1, 'outside': 0}]})

    def state(self, b):
        return self.run_js(f'backendState({json.dumps(b)}, (t) => "at " + t)')

    def test_the_state_of_a_card(self):
        self.assertEqual(self.state(backend('nuc', True, check=ONLINE)),
                         {'text': 'online · load 3.1 / 8', 'tone': 'online', 'ghost': False})
        self.assertEqual(self.state(backend('laptop', state='asleep', check=ASLEEP)),
                         {'text': 'asleep · checked at 200', 'tone': 'asleep', 'ghost': True})
        self.assertEqual(self.state(backend('laptop', state='drained', check=ONLINE)),
                         {'text': 'drained', 'tone': 'drained', 'ghost': False})
        self.assertEqual(self.state(backend('laptop', state='wb differs', check={**ONLINE, 'matches': False})),
                         {'text': 'wb differs', 'tone': 'wb differs', 'ghost': False})
        self.assertEqual(self.state(backend('laptop', state='unchecked')),
                         {'text': 'unchecked', 'tone': 'unchecked', 'ghost': False})

    def test_the_wb_line(self):
        self.assertEqual(self.run_js(f'wbLine({json.dumps(backend("nuc", True, check=ONLINE))})'),
                         {'version': '0.14.0 (10b1871)', 'text': 'matches the pin ✓', 'ok': True})
        self.assertEqual(self.run_js(f'wbLine({json.dumps(backend("l", check={**ONLINE, "matches": False}))})'),
                         {'version': '0.14.0 (10b1871)', 'text': 'differs from the pin', 'ok': False})
        self.assertEqual(self.run_js(f'wbLine({json.dumps(backend("l", check=ASLEEP))})'),
                         {'version': '', 'text': 'not reached at its last check', 'ok': False})
        self.assertEqual(self.run_js(f'wbLine({json.dumps(backend("l"))})'),
                         {'version': '', 'text': 'not checked yet', 'ok': False})

    def test_the_owners_words_added_and_removed(self):
        self.assertEqual(self.run_js('hasAfter(["quiet"], " gpu ", null)'), 'quiet,gpu')
        self.assertEqual(self.run_js('hasAfter(["quiet", "gpu"], "quiet", null)'), 'quiet,gpu')
        self.assertEqual(self.run_js('hasAfter(["quiet", "gpu"], null, "quiet")'), 'gpu')
        self.assertEqual(self.run_js('hasAfter(["quiet"], null, "quiet")'), '')

    def test_a_row_names_a_backend_over_ssh(self):
        bs = json.dumps([backend('nuc', True), backend('laptop')])
        self.assertEqual(self.run_js(f'onBackend({{backend: "laptop"}}, {bs})'), 'laptop')
        self.assertEqual(self.run_js(f'onBackend({{backend: "nuc"}}, {bs})'), '')
        self.assertEqual(self.run_js(f'onBackend({{}}, {bs})'), '')
        self.assertEqual(self.run_js('onBackend({backend: "laptop"}, undefined)'), '')

    def test_the_slots_of_a_backend(self):
        run = [{'queue': 'sessions', 'id': 49, 'backend': 'laptop'}, {'queue': 'sessions', 'id': 50, 'backend': 'nuc'},
               {'queue': 'builds', 'id': 7, 'backend': 'nuc'}]
        nuc = backend('nuc', True, s=(1, 2), b=(1, 1))
        self.assertEqual(self.run_js(f'slotsOf({json.dumps(nuc)}, "sessions", {json.dumps(run)}).map((j) => j && j.id)'),
                         [50, None])
        self.assertEqual(self.run_js(f'slotsOf({json.dumps(nuc)}, "builds", {json.dumps(run)}).map((j) => j && j.id)'), [7])
        # a job over its slots (its slots set lower while it runs) still has its box
        lap = backend('laptop', s=(1, 0))
        self.assertEqual(self.run_js(f'slotsOf({json.dumps(lap)}, "sessions", {json.dumps(run)}).map((j) => j && j.id)'), [49])

    def test_the_left_panel_has_a_row_per_backend_only_where_there_are_more(self):
        self.assertEqual(self.run_js(f'backendRows({json.dumps([backend("nuc", True)])})'), False)
        self.assertEqual(self.run_js('backendRows(undefined)'), False)
        self.assertEqual(self.run_js(f'backendRows({json.dumps([backend("nuc", True), backend("laptop")])})'), True)


if __name__ == '__main__':
    unittest.main()
