"""Settings → Notifications on the page (#158): the button that turns this browser's notifications on and off, and in
words why it cannot where it cannot. CI has no browser: the script is read as text, and its parts run in node with
stand-ins of the browser. iOS asks for the permission only in the tap itself, so nothing is awaited before it."""
import json
import re
import shutil
import subprocess
import unittest

from test_motion import read

NODE = shutil.which('node')


def function(js, name):
    """A top-level function of the script, async or not."""
    m = re.search(r'^(?:async )?function %s\(.*?^\}' % re.escape(name), js, re.S | re.M)
    if m is None:
        raise AssertionError(f'app.js has no function {name}')
    return m.group(0)


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.css = read('app.js'), read('app.css')

    def test_settings_has_a_section_of_notifications(self):
        s = function(self.js, 'renderSettings')
        self.assertIn('data-section="notifications"', s)
        self.assertIn('href="#settings/notifications"', s)
        self.assertIn('renderPush(', s)
        self.assertIn("'notifications'", function(self.js, 'fromHash'))

    def test_the_button_is_there(self):
        r = function(self.js, 'renderPush')
        for text in ('Turn on notifications', 'Turn off', 'data-push-on', 'data-push-off', 'morph(', 'id="token"'):
            self.assertIn(text, r)

    def test_the_page_opens_what_the_worker_says_and_heals_a_lost_file_at_its_load(self):
        self.assertRegex(self.js, r"navigator\.serviceWorker\.addEventListener\('message'")
        self.assertRegex(self.js, r'(?m)^healed = healPush\(\);.*\nfromHash\(\);$')   # the section, where it is opened, waits for it

    def test_the_stylesheet_has_the_classes(self):
        css = self.css.replace('\\', '')
        for name in ('renderPush', 'renderSettings'):
            for group in re.findall(r'class="([^"$]*)"', function(self.js, name)):
                for c in group.split():
                    self.assertIn('.' + c, css, c)


# The browser the functions run in: what is asked of it is kept in `did`, in its order.
BROWSER = r'''
const did = [];
const store = {}, PUSH_KEY = 'bosun-web.push';
let healed = Promise.resolve(), pushTap = 0;
let pushState = null, pushNote = '', pushGen = 0, kept = 'tok', typed = null, inBrowser = null;
const b64 = (s) => Uint8Array.from(Buffer.from(s, 'base64url')).buffer;
const KEY = Buffer.from(Array.from({ length: 65 }, (_, i) => i ? i : 4)).toString('base64url');
const sub = (key = KEY, endpoint = 'https://web.push.example/x') => ({ endpoint, options: { applicationServerKey: b64(key) },
  unsubscribe: async () => { did.push('unsubscribe'); inBrowser = null; return true; } });
const reg = { pushManager: { getSubscription: async () => inBrowser,
  subscribe: async (o) => { did.push(['subscribe', o.userVisibleOnly, Buffer.from(o.applicationServerKey).toString('base64url') === KEY]); inBrowser = sub(); return inBrowser; } } };
const env = { permission: 'default', grant: 'granted', api: { key: KEY, writable: true }, save: [200, { ok: true }] };
const navigator = { userAgent: 'X11; Linux', serviceWorker: { register: async (u) => { did.push('register ' + u); return reg; }, ready: Promise.resolve(reg),
  getRegistration: async () => reg } };
let Notification = { get permission() { return env.permission; }, requestPermission: () => { did.push('ask'); env.permission = env.grant; return Promise.resolve(env.grant); } };
const window = { isSecureContext: true, PushManager: {}, Notification, matchMedia: () => ({ matches: false }) };
const TOKEN_KEY = 'bosun-web.token';
const localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { if (k === TOKEN_KEY) kept = v; else store[k] = v; },
  removeItem: (k) => { if (k === TOKEN_KEY) kept = ''; else delete store[k]; } };
const storedToken = () => kept;
const forgetToken = () => { kept = ''; loadPush(); };   // it draws the section anew, which loads it again
const $ = (id) => id === 'token' && typed !== null ? { value: typed } : null;
const renderPush = () => {};
const JSON_TYPE = { get: () => 'application/json' };
let fetch = async (url, init) => {
  if (url === '/api/push') { if (env.api === null) throw new TypeError('down'); return { ok: true, status: 200, headers: JSON_TYPE, json: async () => env.api }; }
  did.push(['post', url, init.headers.Authorization, JSON.parse(init.body)]);
  if (env.save === null) throw new TypeError('down');
  return { ok: env.save[0] === 200, status: env.save[0], headers: JSON_TYPE, json: async () => env.save[1] };
};
let owner = false, known = Promise.resolve();
const trusted = () => owner || !!storedToken();
const keepToken = (t) => { if (t) kept = t; };
const loginOver = () => {};
const settle = async () => { for (let i = 0; i < 50; i++) await null; };
'''
PARTS = ['pushHere', 'pushStatus', 'pushView', 'keyBytes', 'sameKey', 'loginPage', 'ask', 'savePush', 'loadPush', 'subscribePush', 'healPush', 'turnOnPush', 'finishPush', 'turnOffPush',
         'paneOfWorker']


@unittest.skipUnless(NODE, 'node is not installed')
class Run(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.missing = [p for p in PARTS if not re.search(r'^(?:async )?function %s\(' % p, js, re.M)]
        cls.lib = BROWSER + '\n'.join(function(js, p) for p in PARTS if p not in cls.missing)

    def run_js(self, body):
        self.assertEqual(self.missing, [], 'app.js has not these functions')
        r = subprocess.run([NODE, '-e', self.lib + '\n(async () => {' + body +
                            '})().then((v) => process.stdout.write(JSON.stringify(v)), (e) => { console.error(e); process.exit(1); });'],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def status(self, **p):
        """What the section says and offers, where all is well but for p."""
        p = {'here': True, 'secure': True, 'phone': False, 'standalone': False, 'permission': 'default', 'loaded': True,
             'key': True, 'writable': True, 'error': None, 'subscribed': False, 'saved': None, 'trouble': None, **p}
        return self.run_js(f'return pushStatus({json.dumps(p)});')

    # ---- what it says ----
    def test_it_offers_to_turn_them_on(self):
        s = self.status()
        self.assertEqual((s['on'], s['off']), (True, False))
        self.assertRegex(s['text'], r'(?i)off')

    def test_on_in_this_browser(self):
        s = self.status(permission='granted', subscribed=True, saved=True)
        self.assertEqual((s['on'], s['off']), (False, True))
        self.assertIn('On in this browser', s['text'])

    def test_not_said_on_where_the_server_does_not_hold_it(self):
        s = self.status(permission='granted', subscribed=True, saved=False)
        self.assertEqual((s['on'], s['off']), (True, True))
        self.assertNotIn('On in this browser', s['text'])

    def test_where_it_cannot_it_says_why_and_offers_nothing(self):
        for p, words in (
                ({'here': False, 'phone': True}, ('home screen', 'HTTPS')),
                ({'here': False, 'secure': False}, ('HTTPS', 'https address')),
                ({'here': False}, ('This browser', 'private window')),
                ({'permission': 'denied'}, ("phone's settings",)),
                ({'loaded': False}, ('Loading',)),
                ({'error': 'python3-cryptography is not installed', 'key': False}, ('python3-cryptography is not installed',)),
                ({'writable': False}, ('BOSUN_WEB_TOKEN', 'web.env')),
                ({'trouble': 'The server did not answer.', 'key': False}, ('The server did not answer.',))):
            with self.subTest(p):
                s = self.status(**p)
                self.assertEqual((s['on'], s['off']), (False, False))
                for w in words:
                    self.assertIn(w, s['text'])

    def test_plain_http_is_said_first_whatever_the_browser(self):
        # the page opened on the network by its plain address: no service worker there, on a desk or a phone
        desk = self.status(here=False, secure=False)
        self.assertEqual(self.status(here=False, secure=False, phone=True), desk)
        self.assertEqual(self.status(here=True, secure=False), desk)
        self.assertNotIn('home screen', desk['text'])

    def test_the_three_reasons_are_three_texts_and_none_is_empty(self):
        texts = {self.status(here=False, **p)['text'] for p in ({'secure': False}, {'phone': True}, {})}
        self.assertEqual(len(texts), 3)
        self.assertNotIn('', texts)

    def test_a_desktop_browser_is_offered_the_button_as_the_phone_is(self):
        for ua in ('Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0',
                   'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36',
                   'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)'):
            got = self.run_js(f'navigator.userAgent = {json.dumps(ua)}; await loadPush(); const ok = pushStatus(pushView());'
                              'window.isSecureContext = false; delete navigator.serviceWorker; return [ok, pushStatus(pushView())];')
            self.assertEqual((got[0]['on'], got[0]['text']), (True, 'Off in this browser.'), ua)
            self.assertIs(got[1]['on'], False)
            self.assertIn('HTTPS', got[1]['text'])

    def test_what_is_refused_is_allowed_again_in_the_browser_or_the_phone(self):
        text = self.status(permission='denied')['text']
        self.assertIn("this browser's settings", text)
        self.assertIn("phone's settings", text)

    def test_what_this_browser_has(self):
        here = self.run_js('const a = pushHere(); delete window.PushManager; const b = pushHere();'
                           'navigator.userAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)"; const c = pushHere(); return [a, b, c];')
        self.assertEqual([(x['here'], x['phone']) for x in here], [(True, False), (False, False), (False, True)])

    # ---- the tap ----
    def test_the_permission_is_asked_in_the_tap_itself_before_anything_is_awaited(self):
        got = self.run_js('await loadPush(); did.length = 0; turnOnPush(); const at = [...did]; await settle(); return [at, did, pushView().saved];')
        self.assertEqual(got[0], ['ask'])
        self.assertEqual(got[1], ['ask', ['subscribe', True, True],
                                  ['post', '/api/push/subscribe', 'Bearer tok', {'endpoint': 'https://web.push.example/x'}]])
        self.assertIs(got[2], True)

    def test_the_worker_and_the_key_are_ready_before_the_tap(self):
        got = self.run_js('await loadPush(); return [did, pushStatus(pushView())];')
        self.assertEqual(got[0], ['register /sw.js'])
        self.assertTrue(got[1]['on'])
        got = self.run_js('turnOnPush(); const a = [...did], n = pushNote; await settle(); return [a.includes("ask"), n];')
        self.assertIs(got[0], False)
        self.assertIn('not ready', got[1])

    def test_without_the_token_nothing_is_asked(self):
        got = self.run_js('await loadPush(); did.length = 0; kept = ""; turnOnPush(); await settle(); return [did, pushNote];')
        self.assertEqual(got[0], [])
        self.assertIn('token', got[1])

    def test_the_token_typed_is_kept_once_it_was_right(self):
        got = self.run_js('kept = ""; typed = " new "; await loadPush(); turnOnPush(); await settle(); return [kept, did.at(-1)[2]];')
        self.assertEqual(got, ['new', 'Bearer new'])
        got = self.run_js('kept = ""; typed = "bad"; env.save = [401, { error: "the token is not right" }]; await loadPush(); turnOnPush();'
                          'await settle(); return [kept, pushNote, pushView().saved];')
        self.assertEqual((got[0], got[2]), ('', False))
        self.assertIn('the token is not right', got[1])
        # one kept from before that is no longer right is asked again, and what the tap said stays
        got = self.run_js('env.save = [401, { error: "the token is not right" }]; await loadPush(); kept = "old"; turnOnPush();'
                          'await settle(); return [kept, pushNote];')
        self.assertEqual(got, ['', 'Not turned on: the token is not right.'])

    def test_a_refused_permission_subscribes_nothing(self):
        got = self.run_js('await loadPush(); did.length = 0; env.grant = "denied"; turnOnPush(); await settle(); return [did, pushStatus(pushView())];')
        self.assertEqual(got[0], ['ask'])
        self.assertIn("phone's settings", got[1]['text'])

    def test_where_the_server_does_not_keep_it_it_is_not_said_on(self):
        for save, why in (('null', 'did not answer'), ('[500, { error: "push-subscriptions.json cannot be read" }]', 'push-subscriptions.json')):
            got = self.run_js(f'env.save = {save}; await loadPush(); turnOnPush(); await settle(); return [pushStatus(pushView()).text, pushNote];')
            self.assertNotIn('On in this browser', got[0])
            self.assertIn(why, got[1])

    def test_a_subscription_with_another_key_is_ended_first(self):
        got = self.run_js('inBrowser = sub("BBBB"); await loadPush(); const was = pushView().subscribed; did.length = 0; turnOnPush(); await settle(); return [was, did];')
        self.assertIs(got[0], False)
        self.assertEqual(got[1][:3], ['ask', 'unsubscribe', ['subscribe', True, True]])

    def test_turn_off_ends_the_subscription_in_this_browser(self):
        got = self.run_js('inBrowser = sub(); env.permission = "granted"; await loadPush(); did.length = 0; await turnOffPush(); return [did, pushStatus(pushView())];')
        self.assertEqual(got[0], ['unsubscribe'])   # the push service then says it is gone, and the watcher removes it
        self.assertEqual((got[1]['on'], got[1]['off']), (True, False))

    def test_a_slow_load_does_not_undo_a_tap(self):
        got = self.run_js('await loadPush(); const slow = loadPush(); turnOnPush(); await settle(); await slow; await settle(); return pushView().saved;')
        self.assertIs(got, True)

    def test_a_load_during_the_tap_drops_neither_its_result_nor_its_note(self):
        # the section is left and opened again while the browser asks; the load ends before the answer, or after it
        for late in ('', 'const was = env.api; let go; const api = new Promise((r) => { go = r; }); const f0 = fetch;'
                         'fetch = async (u, i) => { if (u === "/api/push") { await api; } return f0(u, i); };'):
            for grant, saved, words in (('denied', None, 'the permission was not given'), ('granted', True, '')):
                got = self.run_js(f'await loadPush(); let answer; Notification.requestPermission = () => new Promise((r) => {{ answer = r; }});'
                                  f'turnOnPush(); {late} const load = loadPush(); await settle(); const mid = pushNote;'
                                  f'env.permission = "{grant}"; answer("{grant}"); await settle();'
                                  + ('go(); ' if late else '') + 'await load; await settle(); return [mid, pushNote, pushView().saved];')
                self.assertEqual(got[0], 'Turning on…')
                self.assertEqual(got[2], saved)
                self.assertIn(words, got[1])
                self.assertNotIn('Turning on', got[1])

    # ---- the page's load ----
    def test_a_lost_subscription_is_made_again_where_the_owner_turned_it_on(self):
        post = ['post', '/api/push/subscribe', 'Bearer tok', {'endpoint': 'https://web.push.example/x'}]
        on = 'await loadPush(); turnOnPush(); await settle(); did.length = 0; '
        self.assertEqual(self.run_js(on + 'inBrowser = null; await healPush(); return did;'), [['subscribe', True, True], post])
        self.assertEqual(self.run_js(on + 'inBrowser = sub("BBBB"); await healPush(); return did;'),
                         ['unsubscribe', ['subscribe', True, True], post])
        for lost in ('env.permission = "default";', 'kept = "";', 'env.api = null;', 'env.api = { key: null, error: "x" };'):
            self.assertEqual(self.run_js(on + f'inBrowser = null; {lost} await healPush(); return did;'), [], lost)

    def test_an_owner_by_access_needs_no_token(self):
        # #168: known by the login in front of the page, for the tap, for what the load mends and for the section
        post = ['post', '/api/push/subscribe', None, {'endpoint': 'https://web.push.example/x'}]
        got = self.run_js('kept = ""; owner = true; await loadPush(); did.length = 0; turnOnPush(); await settle(); const a = [...did], s = pushView().saved;'
                          'did.length = 0; inBrowser = null; await healPush(); return [a, s, did, kept];')
        self.assertEqual(got, [['ask', ['subscribe', True, True], post], True, [['subscribe', True, True], post], ''])
        # the load waits until the page knows who it is
        got = self.run_js('kept = ""; env.permission = "granted"; inBrowser = sub(); known = settle().then(() => { owner = true; }); await healPush(); return did;')
        self.assertEqual(got, [post])

    def test_turn_off_keeps_it_off(self):
        got = self.run_js('await loadPush(); turnOnPush(); await settle(); await turnOffPush(); did.length = 0; await healPush();'
                          'return [did, pushStatus(pushView()).text, inBrowser];')
        self.assertEqual(got, [[], 'Off in this browser.', None])

    def test_turn_off_is_remembered_before_the_browser_is_asked(self):
        # the page may be closed before the browser answers; where it refuses, they are still on
        for answer, after in (('true', None), ('Promise.reject(new Error("no"))', '1')):
            got = self.run_js('await loadPush(); turnOnPush(); await settle(); const at = () => localStorage.getItem(PUSH_KEY);'
                              f'const was = at(); let mid; pushState.sub.unsubscribe = async () => {{ mid = at(); return {answer}; }};'
                              'await turnOffPush(); return [was, mid, at()];')
            self.assertEqual(got, ['1', None, after])

    def test_one_never_turned_on_here_is_not_made(self):
        self.assertEqual(self.run_js('env.permission = "granted"; await healPush(); return did;'), [])

    def test_the_section_waits_for_what_the_load_mends(self):
        got = self.run_js('await loadPush(); turnOnPush(); await settle(); inBrowser = null; healed = healPush(); await loadPush();'
                          'return pushStatus(pushView()).text;')
        self.assertIn('On in this browser', got)

    def test_a_subscription_of_this_key_is_given_to_the_server_again(self):
        got = self.run_js('inBrowser = sub(); env.permission = "granted"; await healPush(); return did;')
        self.assertEqual(got, [['post', '/api/push/subscribe', 'Bearer tok', {'endpoint': 'https://web.push.example/x'}]])

    def test_and_nothing_is_sent_where_there_is_none_or_no_token(self):
        for set_ in ('', 'inBrowser = sub("BBBB");', 'inBrowser = sub(); kept = "";', 'inBrowser = sub(); env.api = null;',
                     'inBrowser = sub(); env.api = { key: null, error: "x" };', 'delete window.PushManager;'):
            self.assertEqual(self.run_js(f'env.permission = "granted"; {set_} await healPush(); return did;'), [], set_)

    # ---- the worker's word ----
    def test_a_message_of_the_worker_opens_a_sessions_pane_alone(self):
        got = self.run_js('return [{ open: "job/sessions/60" }, { open: "settings" }, { open: "job/sessions/60;x" }, null, {}, "x"].map(paneOfWorker);')
        self.assertEqual(got, ['job/sessions/60', None, None, None, None, None])


if __name__ == '__main__':
    unittest.main()
