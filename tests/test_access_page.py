"""The page where its person is known (#168): an owner logged in through Cloudflare Access is asked for no token; a login
that has run out is said, and the token asked; and a device is paired by a link whose code never stays in the address.
CI has no browser: the script is read as text, and its parts run in node with stand-ins of the browser."""
import json
import re
import shutil
import subprocess
import unittest

from test_motion import const, read
from test_push_page import function

NODE = shutil.which('node')
LINK = 'A1b2C3d4E5f6G7h8I9j0K_'


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.css, cls.html = read('app.js'), read('app.css'), read('index.html')

    def test_no_place_sends_a_token_by_itself(self):
        self.assertEqual(self.js.count("Authorization"), 1)
        self.assertIn('Authorization', function(self.js, 'ask'))
        for f in ('sendMove', 'doStop', 'saveSettings', 'backendAct', 'trackerAct', 'ghAsk', 'saveBrief', 'savePush', 'longAct'):
            self.assertIn('await ask(', function(self.js, f), f)

    def test_no_place_asks_for_the_token_of_an_owner(self):
        # each field for the token is drawn only where the page is not trusted already
        fields = re.findall(r'id="(?:[a-z]+-)?token" type="password"', self.js)
        self.assertEqual(len(fields), 7)
        for f in ('rowMove', 'renderStop', 'renderBackends', 'renderTrackers', 'renderPush', 'renderLongPane', 'healPush', 'loadPush'):
            self.assertIn('trusted()', function(self.js, f), f)
        for f in ('doStop', 'saveSettings', 'backendAct', 'trackerAct', 'ghAsk', 'startConnect', 'saveBrief', 'turnOnPush', 'longAct'):
            self.assertRegex(function(self.js, f), r'!owner\b', f)

    def test_the_page_asks_who_it_is_at_its_load_and_when_the_stream_is_back(self):
        self.assertRegex(self.js, r'(?m)^known = loadWho\(\);')
        self.assertIn('loadWho()', function(self.js, 'connect'))
        self.assertIn('await known', function(self.js, 'healPush'))

    def test_the_code_leaves_the_address_before_anything_else(self):
        start = self.js.rindex('\nreadFilter();')
        self.assertIn('\ntakePairing();', self.js[start - 160:start])
        h = function(self.js, 'fromHash')
        self.assertLess(h.index('takePairing()'), h.index('location.hash'))

    def test_settings_offers_to_pair_a_device(self):
        self.assertIn('Pair a device', function(self.js, 'tokenRow'))
        self.assertIn('data-pair', function(self.js, 'tokenRow'))
        self.assertIn('tokenRow(', function(self.js, 'renderSettings'))
        self.assertIn('id="pair-dialog"', self.html)
        self.assertLess(self.html.index('/qr.js'), self.html.index('/app.js'))

    def test_the_stylesheet_has_the_classes(self):
        css = self.css.replace('\\', '')
        for name in ('tokenRow', 'renderPair'):
            for group in re.findall(r'class="([^"$]*)"', function(self.js, name)):
                for c in group.split():
                    self.assertIn('.' + c, css, c)


BROWSER = r'''
const did = [], store = {}, els = {}, toasts = [];
let answers = [];   // what the server answers, one after another
const localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; }, removeItem: (k) => { delete store[k]; } };
const location = { origin: 'https://bosun.example.com', hostname: 'bosun.example.com', pathname: '/', search: '?q=x', hash: '' };
const history = { replaceState: (a, b, u) => { did.push(['address', u]); location.hash = u.includes('#') ? u.slice(u.indexOf('#')) : ''; } };
const page = (status, body, type = 'application/json', more = {}) => ({ ok: status >= 200 && status < 300, status, type: 'basic', redirected: false,
  headers: { get: (k) => k.toLowerCase() === 'content-type' ? type : null }, json: async () => { if (typeof body === 'string') throw new SyntaxError('not JSON'); return body; }, ...more });
const login = () => ({ ...page(0, '', null), type: 'opaqueredirect' });
const fetch = async (url, init = {}) => { did.push([init.method || 'GET', url, init.headers || {}, init.redirect, init.body]); const a = answers.shift(); if (!a) throw new TypeError('down'); return a; };
const el = (id) => els[id] ||= { id, innerHTML: '', open: false, textContent: '', showModal() { this.open = true; }, close() { this.open = false; } };
const $ = (id) => id === 'token' ? null : el(id);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const morph = (e, h) => { e.innerHTML = h; };
const showToast = (t) => toasts.push(t);
const renderSettings = () => {}, renderLongPane = () => {}, renderTables = () => {}, renderStop = () => {}, renderBackends = () => {}, renderTrackers = () => {}, renderPush = () => {};
let state = null, longKey = null, clock = 0;
const setInterval = () => 1, clearInterval = () => {};
const pairNow = () => clock;
const settle = async () => { for (let i = 0; i < 60; i++) await null; };
'''
PARTS = ('forgetToken', 'keepToken', 'loginPage', 'loginOver', 'ask', 'loadWho', 'pairCodeOf', 'pairForOf', 'pairedPush', 'takePairing', 'usePairing',
         'farHost', 'openPair', 'pairQr', 'renderPair', 'closePair', 'tokenRow')


@unittest.skipUnless(NODE, 'node is not installed')
class Run(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.missing = [p for p in PARTS if not re.search(r'^(?:async )?function %s\(' % p, js, re.M)]
        if not cls.missing:
            lets = re.search(r'^// #168: what the page knows.*?^// ----', js, re.S | re.M).group(0)
            cls.lib = BROWSER + read('qr.js') + '\n' + const(js, 'TOKEN_KEY') + '\n' + const(js, 'storedToken') + '\n' + lets + '\n' + \
                '\n'.join(function(js, p) for p in PARTS)

    def run_js(self, body):
        self.assertEqual(self.missing, [], 'app.js has not these functions')
        r = subprocess.run([NODE, '-e', self.lib + '\n(async () => {' + body +
                            '})().then((v) => process.stdout.write(JSON.stringify(v)), (e) => { console.error(e); process.exit(1); });'],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    # ---- one request ----
    def test_a_change_carries_the_pages_header_and_the_token_where_there_is_one(self):
        got = self.run_js('answers = [page(200, { message: "ok" }), page(200, {})]; const a = await ask("POST", "/api/x", "tok", { a: 1 });'
                          'await ask("POST", "/api/y", ""); return [a, did];')
        self.assertEqual((got[0]['ok'], got[0]['a']), (True, {'message': 'ok'}))
        self.assertEqual(got[1][0], ['POST', '/api/x', {'X-Bosun-Page': '1', 'Content-Type': 'application/json', 'Authorization': 'Bearer tok'},
                                     'manual', '{"a":1}'])
        self.assertEqual(got[1][1][2], {'X-Bosun-Page': '1'})   # no empty token is sent

    def test_a_refusal_and_a_server_that_is_down_say_so(self):
        got = self.run_js('answers = [page(409, { error: "no" })]; const a = await ask("POST", "/x", "t"); return [a.ok, a.status, a.error, (await ask("POST", "/x", "t")).error];')
        self.assertEqual(got, [False, 409, 'no', 'the server did not answer'])

    def test_a_login_that_has_run_out_is_said_and_the_token_asked_again(self):
        # Cloudflare answers in Bosun's place: a redirect to its login, or the login's page
        for answer in ('login()', 'page(200, "<html>", "text/html; charset=utf-8")', 'page(403, "<html>", "text/html")'):
            got = self.run_js(f'owner = true; answers = [{answer}, {answer}]; const a = await ask("POST", "/x", ""); await ask("POST", "/x", "");'
                              'return [a.ok, a.error, owner, trusted(), toasts.map((t) => [t.reload, t.text])];')
            self.assertEqual((got[0], got[2], got[3]), (False, False, False), answer)
            self.assertIn('login has run out', got[1])
            self.assertEqual(len(got[4]), 1)   # said once
            self.assertTrue(got[4][0][0])      # and a click on it loads the page anew, which leads to the login

    def test_a_tunnel_that_is_down_is_not_a_login(self):
        got = self.run_js('owner = true; answers = [page(502, "<html>", "text/html")]; const a = await ask("POST", "/x", ""); return [a.error, owner, toasts.length];')
        self.assertEqual(got, ['the server did not answer', True, 0])

    def test_an_owner_no_longer_taken_is_asked_for_the_token(self):
        got = self.run_js('owner = true; answers = [page(401, { error: "the token is not right" })]; const a = await ask("POST", "/x", ""); return [a.status, a.error, owner];')
        self.assertEqual((got[0], got[2]), (401, False))
        self.assertIn('login', got[1])   # no token was typed: its not being right would say nothing
        got = self.run_js('owner = true; answers = [page(401, { error: "the token is not right" })]; return [(await ask("POST", "/x", "old")).error, owner];')
        self.assertEqual(got, ['the token is not right', False])

    def test_no_empty_token_is_kept(self):
        self.assertEqual(self.run_js('keepToken(""); const a = { ...store }; keepToken("t"); return [a, store];'), [{}, {'bosun-web.token': 't'}])

    # ---- who it is ----
    def test_the_page_learns_whether_its_person_is_an_owner(self):
        for answer, owner in (('page(200, { owner: true, token: true })', True), ('page(200, { owner: false, token: true })', False),
                              ('page(404, "not found", "text/plain")', False), ('login()', False), ('null', False), ('page(200, { owner: "yes" })', False)):
            got = self.run_js(f'answers = [{answer}]; await loadWho(); return [owner, trusted(), did[0].slice(0, 2), did[0][3]];')
            self.assertEqual(got, [owner, owner, ['GET', '/api/who'], 'manual'], answer)

    def test_a_tunnel_down_for_a_moment_leaves_an_owner_one(self):
        self.assertEqual(self.run_js('owner = true; answers = [page(502, "<html>", "text/html"), null]; await loadWho(); const a = owner; await loadWho(); return [a, owner, toasts.length];'),
                         [True, True, 0])

    def test_settings_says_why_no_token_is_asked(self):
        got = self.run_js('const a = tokenRow(false); owner = true; const b = tokenRow(false); store["bosun-web.token"] = "t"; const c = tokenRow(false); owner = false; return [a, b, c, tokenRow(false), tokenRow(true)];')
        self.assertIn('id="token"', got[0])
        self.assertNotIn('Pair a device', got[0])
        self.assertIn('logged in', got[1])
        self.assertNotIn('<input', got[1])
        self.assertNotIn('Pair a device', got[1])   # a code is made only with the token, which this browser has not
        for row in got[2:4]:
            self.assertIn('Pair a device', row)
            self.assertIn('token-forget', row)
            self.assertNotIn('<input', row)
        self.assertIn('no <code class="text-xs">BOSUN_WEB_TOKEN</code>', got[4])

    # ---- a device opens the link ----
    def test_the_code_is_read_from_the_fragment_alone(self):
        got = self.run_js(f'return ["", "#settings", "#job/builds/7", "#pair={LINK}", "#pair=", "#pair=a b", "#pair=<x>", "#settings;pair={LINK}", "#pairs"].map(pairCodeOf);')
        self.assertEqual(got, [None, None, None, LINK, '', '', '', None, None])

    def test_opening_it_takes_the_code_out_of_the_address_and_keeps_the_token(self):
        got = self.run_js(f'location.hash = "#pair={LINK}"; answers = [page(200, {{ token: "sekret" }})]; const t = takePairing(); const first = did[0], hash = location.hash;'
                          'await settle(); return [t, first, hash, did.length, did[1], store, els["pair-dialog"].innerHTML, els["pair-dialog"].open];')
        self.assertEqual(got[:4], [True, ['address', '/?q=x'], '', 2])   # at once, before the server is asked
        self.assertEqual(got[4][:2] + got[4][4:], ['POST', '/api/pair', json.dumps({'code': LINK}, separators=(',', ':'))])
        self.assertNotIn('Authorization', got[4][2])
        self.assertEqual(got[5], {'bosun-web.token': 'sekret'})
        self.assertIn('This device is paired', got[6])
        self.assertTrue(got[7])
        for secret in (LINK, 'sekret'):
            self.assertNotIn(secret, got[6])

    def test_why_it_is_not_paired(self):
        for answer, words in (('page(410, { error: "the code is used, or out of time" })', 'used, or out of time'), ('login()', 'login has run out'),
                              ('null', 'did not answer'), ('page(200, {})', 'not paired')):
            got = self.run_js(f'location.hash = "#pair={LINK}"; answers = [{answer}]; store["bosun-web.token"] = "mine"; takePairing(); await settle();'
                              'return [store, els["pair-dialog"].innerHTML, location.hash];')
            self.assertEqual(got[0], {'bosun-web.token': 'mine'})   # what was kept stays
            self.assertIn(words, got[1])
            self.assertIn('not paired', got[1])
            self.assertEqual(got[2], '')

    def test_a_link_cut_short_is_said_without_asking_and_another_hash_is_left(self):
        got = self.run_js('location.hash = "#pair="; const a = takePairing(); await settle(); const h = els["pair-dialog"].innerHTML; location.hash = "#settings"; return [a, did.length, h, takePairing(), location.hash];')
        self.assertEqual((got[0], got[1], got[3], got[4]), (True, 1, False, '#settings'))
        self.assertIn('not paired', got[2])

    def test_a_browser_that_keeps_nothing_is_not_said_to_be_paired(self):
        got = self.run_js(f'localStorage.setItem = () => {{ throw new Error("full"); }}; location.hash = "#pair={LINK}"; answers = [page(200, {{ token: "sekret" }})]; takePairing(); await settle(); return els["pair-dialog"].innerHTML;')
        self.assertIn('not paired', got)

    # ---- the device that has the token ----
    def test_pair_a_device_shows_the_qr_code_the_link_and_the_time_left(self):
        got = self.run_js(f'store["bosun-web.token"] = "tok"; answers = [page(200, {{ code: "{LINK}", seconds: 300 }})]; await openPair(); const a = els["pair-dialog"].innerHTML;'
                          f'const svg = qrSvg(qrMatrix("https://bosun.example.com/#pair={LINK}")); clock = 61000; renderPair(); const b = els["pair-dialog"].innerHTML;'
                          'clock = 300000; renderPair(); return [did[0], a.includes(svg), a, b, els["pair-dialog"].innerHTML];')
        self.assertEqual(got[0][:2], ['POST', '/api/pair/new'])
        self.assertEqual(got[0][2]['Authorization'], 'Bearer tok')
        self.assertTrue(got[1])
        self.assertIn(f'https://bosun.example.com/#pair={LINK}', got[2])
        self.assertIn('5:00', got[2])
        self.assertIn('3:59', got[3])
        self.assertNotIn(LINK, got[4])   # out of time: neither the code nor the link is left
        self.assertNotIn('<svg', got[4])
        self.assertIn('out of time', got[4])

    def test_a_dialog_shut_forgets_the_code(self):
        got = self.run_js(f'store["bosun-web.token"] = "tok"; answers = [page(200, {{ code: "{LINK}", seconds: 300 }}), page(200, {{ code: "{LINK}", seconds: 300 }})];'
                          'await openPair(); closePair(); const a = els["pair-dialog"].innerHTML; const p = openPair(); closePair(); await p; renderPair(); return [a, els["pair-dialog"].innerHTML];')
        self.assertNotIn(LINK, got[0] + got[1])   # nor does an answer that comes after

    def test_on_a_forwarded_port_no_code_is_made(self):
        hosts = ['localhost', '127.0.0.1', '127.1.2.3', '[::1]', 'x.localhost', '0.0.0.0', 'LOCALHOST']
        self.assertEqual(self.run_js(f'return {json.dumps(hosts)}.concat(["bosun.example.com", "192.0.2.10", "nuc.local", "nuc", "localhost.example.com"]).map(farHost);'),
                         [False] * 7 + [True] * 5)
        got = self.run_js('store["bosun-web.token"] = "tok"; location.hostname = "localhost"; location.origin = "http://localhost:8642"; await openPair(); return [did, els["pair-dialog"].innerHTML];')
        self.assertEqual(got[0], [])
        self.assertIn('http://localhost:8642', got[1])
        self.assertIn('another device cannot', got[1])
        self.assertNotIn('<svg', got[1])

    def test_a_token_no_longer_right_is_forgotten_and_an_owner_stays_one(self):
        got = self.run_js('owner = true; store["bosun-web.token"] = "old"; answers = [page(401, { error: "the token is not right" })]; await openPair(); return [store, owner, els["pair-dialog"].innerHTML];')
        self.assertEqual(got[:2], [{}, True])
        self.assertIn('the token is not right', got[2])


if __name__ == '__main__':
    unittest.main()
