"""The settings in sections by what they are about (#189): General keeps what is of the whole Bosun, each backend's
card its own slots, what it keeps back and its warnings, and Models Claude's budget and its warning; every field is a
slider or a switch, as the Backends section's. Notifications shows a QR code of a pairing link that opens the page
paired and offers to turn notifications on; on an iPhone, the page says that the last tap is in the app on the Home
Screen. CI has no browser: the script is read as text, and its pure parts run in node, as test_access_page.py runs them."""
import json
import re
import shutil
import subprocess
import unittest

from test_access_page import BROWSER, LINK
from test_motion import const, function, read

NODE = shutil.which('node')
NEEDS = ['builds_memory_gb', 'builds_cores', 'sessions_memory_gb', 'sessions_cores', 'plans_memory_gb', 'plans_cores']
LONG = ['long_per_person', 'long_total', 'long_memory_gb']
OF_A_MACHINE = ['reserve_memory_gb', 'reserve_cores', 'builds_slots', 'sessions_slots', 'plans_slots', 'warn_load_pct',
                'warn_available_pct', 'warn_swapin_per_s']
OF_THE_MODELS = ['claude_budget_5h', 'claude_budget_7d', 'warn_claude_pct']


def section(js, name):
    """The part of renderSettings that draws one section."""
    s = function(js, 'renderSettings')
    m = re.search(r"settingsSection === '%s'\) \{(.*?)\}" % name, s)
    if m is None:
        raise AssertionError(f'renderSettings draws no section {name}')
    return m.group(1)


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.css = read('app.js').replace('async function ', 'function '), read('app.css')

    def test_a_section_of_the_models(self):
        s = function(self.js, 'renderSettings')
        self.assertIn('data-section="models"', s)
        self.assertIn('href="#settings/models"', s)
        self.assertLess(s.index('data-section="backends"'), s.index('data-section="models"'))
        self.assertIn("'models'", function(self.js, 'fromHash'))

    def test_no_box_to_type_a_number_in_is_left(self):
        self.assertNotIn('inputmode="numeric"', self.js)
        self.assertNotIn('settings-save', self.js)   # each change is saved as it is made, as the backends'
        f = function(self.js, 'settingField')
        for text in ('type="range"', 'data-setting-num=', 'data-setting-on=', 'settingRange('):
            self.assertIn(text, f)

    def test_the_backends_settings_have_its_slots_what_it_keeps_back_and_its_warnings(self):
        f = function(self.js, 'backendSettings')
        for text in ('Plan slots', 'data-backend-fit=', 'What fits', 'Kept back', 'Warnings', 'data-backend-num=',
                     "'reserve_memory_gb'", "'reserve_cores'", "'warn_load_pct'", "'warn_available_pct'",
                     "'warn_swapin_per_s'", 'settingRange('):
            self.assertIn(text, f)

    def test_a_change_of_a_machines_own_runs_bosun_backend(self):
        self.assertRegex(self.js, r'data-backend-fit[\s\S]{0,400}setBackend\(')
        self.assertRegex(self.js, r'data-backend-num[\s\S]{0,400}setBackend\(')

    def test_the_kinds_of_notices_are_with_the_notifications(self):
        self.assertIn('noticeSettings(', section(self.js, 'notifications'))
        self.assertIn('notify-pair', section(self.js, 'notifications'))
        self.assertIn('loadNotifyPair(', section(self.js, 'notifications'))

    def test_the_stylesheet_has_the_classes(self):
        css = self.css.replace('\\', '')
        for name in ('settingField', 'renderSettings', 'backendSettings', 'renderNotifyPair', 'renderPair'):
            for group in re.findall(r'class="([^"$]*)"', function(self.js, name)):
                for c in group.split():
                    self.assertIn('.' + c, css, f'{name}: {c}')


SETTINGS = r'''
let settingsData = null, view = 'settings', pushAt = { here: true, secure: true, phone: false, standalone: false, touch: false };
const pushHere = () => pushAt;
const tok = (n) => n >= 1e6 ? (n / 1e6) + 'M' : String(n);
let notifyPair = null, notifyTimer = 0, notifyGen = 0;
'''
PARTS = ('forgetToken', 'keepToken', 'loginPage', 'loginOver', 'ask', 'pairCodeOf', 'pairForOf', 'pairedPush',
         'takePairing', 'usePairing', 'farHost', 'pairQr', 'renderPair', 'closePair', 'settingRange', 'switchHtml', 'settingField',
         'loadNotifyPair', 'renderNotifyPair', 'pastePair')
CONSTS = ('TOKEN_KEY', 'storedToken', 'RANGE', 'WARN_LABEL', 'SETTING_LABEL', 'SETTING_GROUPS', 'MODEL_GROUPS')


@unittest.skipUnless(NODE, 'node is not installed')
class Run(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.missing = [p for p in PARTS if not re.search(r'^(?:async )?function %s\(' % p, js, re.M)]
        cls.missing += [c for c in CONSTS if not re.search(r'^const %s = ' % c, js, re.M)]
        if not cls.missing:
            lets = re.search(r'^// #168: what the page knows.*?^// ----', js, re.S | re.M).group(0)
            cls.lib = (BROWSER + SETTINGS + read('qr.js') + '\n' + '\n'.join(const(js, c) for c in CONSTS) + '\n' + lets
                       + '\n' + '\n'.join(re.search(r'^(?:async )?function %s\(.*?^\}' % p, js, re.S | re.M).group(0)
                                          for p in PARTS))

    def run_js(self, body):
        self.assertEqual(self.missing, [], 'app.js has not these')
        r = subprocess.run([NODE, '-e', self.lib + '\n(async () => {' + body +
                            '})().then((v) => process.stdout.write(JSON.stringify(v)), (e) => { console.error(e); process.exit(1); });'],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    # ---- the sections ----
    def test_general_keeps_what_is_of_the_whole_bosun_and_models_claude(self):
        got = self.run_js('return [SETTING_GROUPS.flatMap((g) => g[2]), MODEL_GROUPS.flatMap((g) => g[2])];')
        self.assertEqual(sorted(got[0]), sorted(NEEDS + LONG + ['warn_wait_min']))
        self.assertEqual(sorted(got[1]), sorted(OF_THE_MODELS))
        for k in OF_A_MACHINE:
            self.assertNotIn(k, got[0] + got[1])

    # ---- every field a slider or a switch ----
    def test_a_sliders_range_fits_the_host(self):
        host = '{ memory_gb: 31.2, cores: 8 }'
        got = self.run_js(f'const h = {host}; return [settingRange("reserve_memory_gb", 4, h), settingRange("builds_memory_gb", 6, h),'
                          f'settingRange("reserve_cores", 1, h), settingRange("builds_cores", 4, h), settingRange("warn_available_pct", 15, h),'
                          f'settingRange("warn_load_pct", 250, h), settingRange("long_memory_gb", 2, {{ memory_gb: null, cores: null }}),'
                          f'settingRange("claude_budget_5h", null, h), settingRange("warn_wait_min", 30, h), settingRange("long_total", 4, h)];')
        self.assertEqual(got, [{'min': 0, 'max': 31, 'step': 1}, {'min': 1, 'max': 31, 'step': 1},
                               {'min': 0, 'max': 8, 'step': 1}, {'min': 1, 'max': 8, 'step': 1},
                               {'min': 1, 'max': 100, 'step': 1},
                               {'min': 1, 'max': 250, 'step': 1},   # a value over the top widens it
                               {'min': 1, 'max': 64, 'step': 1},    # a host whose memory is not known
                               {'min': 1000000, 'max': 100000000, 'step': 1000000},
                               {'min': 1, 'max': 240, 'step': 1}, {'min': 0, 'max': 16, 'step': 1}])

    def test_a_number_is_a_slider_and_a_budget_has_a_switch(self):
        d = json.dumps({'values': {'warn_wait_min': 30, 'claude_budget_5h': None, 'claude_budget_7d': 50000000},
                        'defaults': {}, 'host': {'memory_gb': 31.2, 'cores': 8}})
        got = self.run_js(f'settingsData = {d}; return [settingField("warn_wait_min", false), settingField("claude_budget_5h", false),'
                          'settingField("claude_budget_7d", false), settingField("warn_wait_min", true)];')
        wait, none, some, ro = got
        for text in ('type="range"', 'min="1"', 'max="240"', 'value="30"', 'data-setting-num="warn_wait_min"'):
            self.assertIn(text, wait)
        self.assertNotIn('disabled', wait)
        self.assertIn('data-setting-on="claude_budget_5h"', none)
        self.assertNotRegex(none, r'data-setting-on="claude_budget_5h"[^>]*checked')
        self.assertRegex(some, r'data-setting-on="claude_budget_7d"[^>]*checked')
        self.assertIn('value="50000000"', some)
        self.assertIn('disabled', ro)

    # ---- the notifications, paired by a QR code ----
    def test_the_link_of_notifications_is_read_from_the_fragment(self):
        got = self.run_js(f'return ["#pair={LINK}", "#pair={LINK}&notifications", "#pair={LINK}&other", "#settings"].map((h) => [pairCodeOf(h), pairForOf(h)]);')
        self.assertEqual(got, [[LINK, ''], [LINK, 'notifications'], ['', ''], [None, '']])

    def test_the_section_shows_a_qr_code_of_a_pairing_link_to_the_notifications(self):
        got = self.run_js(f'store["bosun-web.token"] = "tok"; answers = [page(200, {{ code: "{LINK}", seconds: 300 }})]; await loadNotifyPair();'
                          f'const svg = qrSvg(qrMatrix("https://bosun.example.com/#pair={LINK}&notifications")); const a = els["notify-pair"].innerHTML;'
                          'clock = 300000; renderNotifyPair(); return [did[0], a.includes(svg), a, els["notify-pair"].innerHTML];')
        self.assertEqual(got[0][:2], ['POST', '/api/pair/new'])
        self.assertEqual(got[0][2]['Authorization'], 'Bearer tok')
        self.assertTrue(got[1])
        self.assertIn(f'https://bosun.example.com/#pair={LINK}&amp;notifications', got[2])
        self.assertIn('5:00', got[2])
        self.assertNotIn(LINK, got[3])   # out of time
        self.assertIn('out of time', got[3])
        self.assertIn('data-notify-pair', got[3])   # a new one is a tap away

    def test_no_code_without_the_token_nor_on_a_forwarded_port_nor_on_the_phone(self):
        got = self.run_js('await loadNotifyPair(); const a = [did.length, els["notify-pair"].innerHTML]; store["bosun-web.token"] = "tok";'
                          'location.hostname = "localhost"; location.origin = "http://localhost:8642"; await loadNotifyPair();'
                          'const b = [did.length, els["notify-pair"].innerHTML]; location.hostname = "bosun.example.com";'
                          'pushAt = { ...pushAt, phone: true, standalone: true }; await loadNotifyPair(); const c = [did.length, els["notify-pair"].innerHTML];'
                          'pushAt = { ...pushAt, phone: false, standalone: false, touch: true }; await loadNotifyPair();'
                          'return [a, b, c, [did.length, els["notify-pair"].innerHTML]];')
        self.assertEqual([g[0] for g in got], [0, 0, 0, 0])
        self.assertIn('token', got[0][1])
        self.assertIn('another device cannot', got[1][1])
        self.assertNotIn('<svg', got[2][1])   # the app on an iPhone's Home Screen, paired
        self.assertNotIn('<svg', got[3][1])   # an Android phone, or any with a touch screen alone (f3 of the review)

    # ---- an iPhone: Safari paired gives the app on the Home Screen a code to paste (f1 of the review) ----
    def test_safari_on_an_iphone_paired_shows_a_code_for_the_app(self):
        got = self.run_js(f'pushAt = {{ here: false, secure: true, phone: true, standalone: false, touch: true }}; store["bosun-web.token"] = "tok";'
                          f'answers = [page(200, {{ code: "{LINK}", seconds: 300 }})]; await loadNotifyPair(); const a = els["notify-pair"].innerHTML;'
                          'clock = 300000; renderNotifyPair(); return [did, a, els["notify-pair"].innerHTML];')
        self.assertEqual(len(got[0]), 1)
        self.assertEqual(got[0][0][:2], ['POST', '/api/pair/new'])
        self.assertEqual(got[0][0][2]['Authorization'], 'Bearer tok')
        self.assertIn(LINK, got[1])
        self.assertIn('data-pair-copy', got[1])
        self.assertIn('Home Screen', got[1])
        self.assertIn('5:00', got[1])
        self.assertNotIn('<svg', got[1])
        self.assertNotIn('#pair=', got[1])   # a code to paste, never a link
        self.assertNotIn(LINK, got[2])        # out of time
        self.assertIn('data-notify-pair', got[2])

    def test_the_app_without_the_token_offers_to_paste_the_code(self):
        got = self.run_js('pushAt = { here: true, secure: true, phone: true, standalone: true, touch: true }; await loadNotifyPair();'
                          'const a = els["notify-pair"].innerHTML; store["bosun-web.token"] = "tok"; await loadNotifyPair(); return [did.length, a, els["notify-pair"].innerHTML];')
        self.assertEqual(got[0], 0)
        self.assertIn('Paste the pairing code', got[1])
        self.assertIn('id="pair-code"', got[1])
        self.assertIn('data-pair-paste', got[1])
        self.assertNotIn('pair-code', got[2])   # paired already: nothing to paste

    def test_a_pasted_code_gives_the_app_the_token(self):
        got = self.run_js(f'pushAt = {{ here: true, secure: true, phone: true, standalone: true, touch: true }}; els["pair-code"] = {{ value: " {LINK} " }};'
                          'answers = [page(200, { token: "sekret" })]; await pastePair(); return [did, store, els["notify-pair"].innerHTML];')
        self.assertEqual(got[0][0][:2], ['POST', '/api/pair'])
        self.assertEqual(json.loads(got[0][0][4]), {'code': LINK})
        self.assertNotIn('Authorization', got[0][0][2])
        self.assertEqual(got[1], {'bosun-web.token': 'sekret'})
        self.assertIn('Turn on notifications', got[2])
        self.assertNotIn(LINK, got[2])

    def test_a_pasted_code_not_whole_or_used_is_said(self):
        got = self.run_js('els["pair-code"] = { value: "abc" }; await pastePair(); const a = [did.length, els["notify-pair"].innerHTML];'
                          f'els["pair-code"] = {{ value: "{LINK}" }}; answers = [page(410, {{ error: "the code is used, or out of time" }})]; await pastePair();'
                          'return [a, did.length, store, els["notify-pair"].innerHTML];')
        self.assertEqual(got[0][0], 0)
        self.assertIn('not whole', got[0][1])
        self.assertIn('Paste the pairing code', got[0][1])   # the field stays, to try again
        self.assertEqual((got[1], got[2]), (1, {}))
        self.assertIn('used, or out of time', got[3])

    def test_the_link_opens_the_notifications_paired_and_offers_to_turn_them_on(self):
        got = self.run_js(f'location.hash = "#pair={LINK}&notifications"; answers = [page(200, {{ token: "sekret" }})]; takePairing(); const first = did[0];'
                          'await settle(); return [first, location.hash, store, els["pair-dialog"].innerHTML];')
        self.assertEqual(got[0], ['address', '/?q=x#settings/notifications'])
        self.assertEqual(got[1], '#settings/notifications')
        self.assertEqual(got[2], {'bosun-web.token': 'sekret'})
        self.assertIn('This device is paired', got[3])
        self.assertIn('Turn on notifications', got[3])
        self.assertRegex(got[3], r'<button[^>]*data-push-on')
        self.assertNotIn(LINK, got[3])

    def test_on_an_iphone_the_last_tap_is_in_the_app_on_the_home_screen(self):
        got = self.run_js(f'pushAt = {{ here: false, secure: true, phone: true, standalone: false }}; location.hash = "#pair={LINK}&notifications";'
                          'answers = [page(200, { token: "sekret" })]; takePairing(); await settle(); return els["pair-dialog"].innerHTML;')
        self.assertIn('This device is paired', got)
        self.assertIn('Home Screen', got)
        self.assertNotIn('data-push-on', got)

    def test_what_is_said_after_pairing(self):
        got = self.run_js('return [pairedPush({ here: true, secure: true, phone: false, standalone: false }),'
                          'pairedPush({ here: true, secure: true, phone: true, standalone: true }),'
                          'pairedPush({ here: false, secure: true, phone: true, standalone: false }),'
                          'pairedPush({ here: true, secure: false, phone: false, standalone: false })];')
        self.assertEqual([g['push'] for g in got], [True, True, False, False])
        self.assertIn('Home Screen', got[2]['text'])
        self.assertIn('HTTPS', got[3]['text'])

    def test_a_plain_pairing_link_is_as_before(self):
        got = self.run_js(f'location.hash = "#pair={LINK}"; answers = [page(200, {{ token: "sekret" }})]; takePairing(); const first = did[0];'
                          'await settle(); return [first, els["pair-dialog"].innerHTML];')
        self.assertEqual(got[0], ['address', '/?q=x'])
        self.assertNotIn('data-push-on', got[1])


if __name__ == '__main__':
    unittest.main()
