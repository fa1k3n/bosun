"""The page's service worker (#158), web/sw.js, run in node with stand-ins of what a browser gives it: the push and the
tap, the caches, the fetch, the registration and the open windows. Whatever happens, a push shows exactly one
notification: iOS takes the permission from a web app whose push shows none."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import WEB

NODE = shutil.which('node')

# A browser with sw.js in it. o: what each stand-in does. Its clock runs 100 times as fast, so that a wait of 8 seconds
# is 80 ms here; the stand-in fetch keeps how it was asked.
WORLD = r'''
const fs = require('fs'), vm = require('vm');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function world(o = {}) {
  const w = { shown: [], asked: [], opened: [], posted: [], focused: 0, skipped: 0, claimed: 0, handlers: {}, store: o.store || new Map() };
  const broken = () => { throw new Error('broken'); };
  const cache = { match: async (k) => { if (o.cacheRead === 'broken') broken(); if (o.cacheRead === 'hangs') await new Promise(() => {}); const t = w.store.get(String(k)); return t === undefined ? undefined : new Response(t); },
    put: async (k, r) => { if (o.cacheWrite === 'broken') broken(); w.store.set(String(k), await r.text()); } };
  const self = {
    addEventListener: (k, f) => { w.handlers[k] = f; },
    skipWaiting: async () => { w.skipped++; },
    location: { origin: 'https://bosun.example' },
    registration: { pushManager: { getSubscription: async () => { if (o.subscription === 'broken') broken(); if (o.subscription === 'hangs') await new Promise(() => {}); return o.endpoint ? { endpoint: o.endpoint } : null; } },
      showNotification: async (title, opts) => { if (o.show) o.show(title, opts); w.shown.push({ title, body: opts.body, tag: opts.tag, data: opts.data }); } },
    clients: { claim: async () => { w.claimed++; },
      matchAll: async (q) => { w.matched = q; return (o.windows || []).map((x) => ({ focus: async () => { if (x === 'stuck') broken(); w.focused++; }, postMessage: (m) => w.posted.push(m) })); },
      openWindow: async (u) => { w.opened.push(u); } } };
  const context = { self, console, URL, crypto, TextEncoder, Response, AbortController, Promise, JSON,
    caches: { open: async () => { if (o.caches === 'broken') broken(); return cache; } },
    setTimeout: (f, ms) => setTimeout(f, ms / 100), clearTimeout,
    fetch: (url, init) => { w.asked.push({ url: String(url), ...init, signal: !!(init && init.signal) }); return o.fetch(init || {}); } };
  vm.runInNewContext(fs.readFileSync(process.env.SW, 'utf8'), context, { filename: 'sw.js' });
  w.fire = (name, more = {}) => {   // an event: its waitUntil must be asked at once, before the handler returns
    const waits = [];
    let open = true;
    w.handlers[name]({ ...more, waitUntil: (p) => { if (!open) throw new Error('waitUntil too late'); waits.push(p); } });
    open = false;
    w.waits = waits.length;
    return Promise.all(waits);
  };
  w.click = (data) => { w.closed = 0; return w.fire('notificationclick', { notification: { data, close: () => { w.closed++; } } }); };
  return w;
}
const says = (rows) => async () => new Response(JSON.stringify({ rows }));
const A = { key: 'sessions/60', id: 'sessions/60/1000', title: 'Question: issue-790', text: 'This or that?' };
const B = { key: 'sessions/48', id: 'sessions/48/900', title: 'issue-10', text: 'PR #110 changes requested' };
// a notice asked of POST /api/notify (#169), beside the rows
const N = { id: 'notice/abc', title: 'Pull request 12 is ready', message: 'two things are left', url: 'https://forge.example/x/pull/12', sent: 150 };
const both = (rows, notices) => async () => new Response(JSON.stringify({ rows, notices }));
'''
PLAIN = {'title': 'Bosun', 'body': 'something waits for you', 'tag': 'bosun'}


@unittest.skipUnless(NODE, 'node is not installed')
class Worker(unittest.TestCase):
    def run_js(self, body):
        """What an async function of this body returns."""
        self.assertTrue(os.path.exists(os.path.join(WEB, 'sw.js')), 'web/sw.js is not there')
        with tempfile.NamedTemporaryFile('w', suffix='.js', encoding='utf-8') as f:
            f.write(WORLD + '(async () => {' + body +
                    '})().then((v) => { process.stdout.write(JSON.stringify(v)); process.exit(0); },'
                    ' (e) => { console.error(e); process.exit(1); });')
            f.flush()
            r = subprocess.run([NODE, f.name], capture_output=True, text=True, timeout=60,
                               env={**os.environ, 'SW': os.path.join(WEB, 'sw.js')})
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def shown(self, options, pushes=1):
        """The notifications that these pushes, one after another, show in a browser with these stand-ins."""
        return self.run_js(f'const w = world({options}); for (let i = 0; i < {pushes}; i++) await w.fire("push");'
                           'return w.shown;')

    def plain(self, got):
        self.assertEqual([{k: n.get(k) for k in PLAIN} for n in got], [PLAIN])

    def test_a_push_shows_the_row_with_its_label_and_its_line(self):
        got = self.run_js('const w = world({ fetch: says([A, B]) }); await w.fire("push"); return [w.shown, w.asked, w.waits];')
        self.assertEqual(got[0], [{'title': 'Question: issue-790', 'body': 'This or that?', 'tag': 'sessions/60/1000',
                                   'data': {'open': 'job/sessions/60'}}])
        self.assertEqual(len(got[1]), 1)
        self.assertEqual({k: got[1][0].get(k) for k in ('url', 'credentials', 'cache', 'redirect', 'signal')},
                         {'url': '/api/push/waiting', 'credentials': 'same-origin', 'cache': 'no-store',
                          'redirect': 'error', 'signal': True})
        self.assertEqual(got[2], 1)

    def test_a_row_shown_before_is_not_shown_again(self):
        got = self.shown('{ fetch: says([A, B]) }', pushes=3)
        self.assertEqual([n['title'] for n in got], ['Question: issue-790', 'issue-10', 'Bosun'])

    def test_what_was_shown_is_kept_when_the_worker_is_started_again(self):
        got = self.run_js('const store = new Map(), one = world({ fetch: says([A, B]), store }); await one.fire("push");'
                          'const two = world({ fetch: says([A, B]), store }); await two.fire("push"); return two.shown;')
        self.assertEqual([n['title'] for n in got], ['issue-10'])

    def test_the_row_sent_last_is_shown_before_one_that_stopped_later(self):
        # B waited before this browser was turned on, and never showed here; the push is for A, which stopped earlier
        rows = '[{ ...B, sent: 100 }, { ...A, sent: 200 }, { ...B, id: "n1", title: "never" }]'
        got = self.shown(f'{{ fetch: says({rows}) }}', pushes=4)
        self.assertEqual([n['title'] for n in got], ['Question: issue-790', 'issue-10', 'never', 'Bosun'])

    def test_rows_with_no_time_of_sending_keep_their_order(self):
        rows = '[{ ...A, sent: null }, { ...B, sent: "x" }]'
        got = self.shown(f'{{ fetch: says({rows}) }}', pushes=2)
        self.assertEqual([n['title'] for n in got], ['Question: issue-790', 'issue-10'])

    def test_two_pushes_together_show_two_rows(self):
        got = self.run_js('const w = world({ fetch: async () => { await sleep(5); return says([A, B])(); } });'
                          'await Promise.all([w.fire("push"), w.fire("push")]); return w.shown;')
        self.assertEqual([n['title'] for n in got], ['Question: issue-790', 'issue-10'])

    def test_many_pushes_with_no_answer_do_not_wait_for_each_other(self):
        # the waits run beside each other: a browser ends a worker that shows nothing for long
        got = self.run_js('const w = world({ fetch: () => new Promise(() => {}) }), t = Date.now();'
                          'await Promise.all([1, 2, 3, 4, 5, 6].map(() => w.fire("push"))); return [w.shown.length, Date.now() - t];')
        self.assertEqual(got[0], 6)
        self.assertLess(got[1], 250)   # of 80 ms each here

    def test_the_shown_ones_kept_are_bounded(self):
        got = self.run_js('''const store = new Map(); let n = 0;
            const w = world({ store, fetch: async () => says([{ ...A, id: 'sessions/60/' + (++n) }])() });
            for (let i = 0; i < 130; i++) await w.fire("push");
            return [w.shown.length, [...store.values()].map((t) => JSON.parse(t))];''')
        self.assertEqual(got[0], 130)
        self.assertEqual(len(got[1]), 1)
        self.assertEqual((len(got[1][0]), got[1][0][-1]), (100, 'sessions/60/130'))

    def test_whatever_the_page_answers_there_is_one_notification(self):
        for name, fetch in (
                ('the server is down, or a login redirects', 'async () => { throw new TypeError("Failed to fetch"); }'),
                ('it throws at once', '() => { throw new Error("no"); }'),
                ('an error', 'async () => new Response("no", { status: 502 })'),
                ('a login page', 'async () => new Response("<html>log in</html>")'),
                ('JSON of another shape', 'async () => new Response("[1]")'),
                ('null', 'async () => new Response("null")'),
                ('rows that are none', 'async () => new Response(JSON.stringify({ rows: [null, 5, {}] }))'),
                ('nothing waits any more', 'says([])'),
                ('no answer, aborted', '({ signal }) => new Promise((y, n) => signal.addEventListener("abort", () => n(new Error("aborted"))))'),
                ('no answer, and no abort heard', '() => new Promise(() => {})'),
                ('a body that never ends', 'async () => ({ ok: true, json: () => new Promise(() => {}) })')):
            with self.subTest(name):
                self.plain(self.shown(f'{{ fetch: {fetch} }}'))

    def test_the_caches_broken_the_row_is_shown_all_the_same(self):
        for o in ('caches: "broken"', 'cacheRead: "broken"', 'cacheRead: "hangs"', 'cacheWrite: "broken"',
                  'store: new Map([["/push-shown", "not json"]])'):
            with self.subTest(o):
                got = self.shown(f'{{ fetch: says([A]), {o} }}')
                self.assertEqual([n['title'] for n in got], ['Question: issue-790'])

    def test_a_row_the_browser_will_not_show_gives_the_plain_one(self):
        self.plain(self.shown('{ fetch: says([A]), show: (t) => { if (t !== "Bosun") throw new TypeError("no"); } }'))

    def test_a_row_with_another_key_opens_no_pane(self):
        for key in ('builds/../x', '//evil.example', 'https://evil.example', 5):
            got = self.shown('{ fetch: says([{ ...A, key: %s }]) }' % json.dumps(key))
            self.assertEqual((got[0]['title'], got[0].get('data')), ('Question: issue-790', {'open': None}))

    # ---- the tap ----
    def test_a_tap_opens_the_rows_pane(self):
        got = self.run_js('const w = world({}); await w.click({ open: "job/sessions/60" }); return [w.opened, w.closed, w.posted, w.waits];')
        self.assertEqual(got, [['/#job/sessions/60'], 1, [], 1])

    def test_a_tap_on_the_plain_one_opens_the_page(self):
        for data in ('{ open: null }', 'undefined', '{ open: "//evil.example" }', '{ open: "job/sessions/60/../x" }'):
            self.assertEqual(self.run_js(f'const w = world({{}}); await w.click({data}); return w.opened;'), ['/'], data)

    def test_a_window_already_open_is_focused_and_told(self):
        got = self.run_js('const w = world({ windows: [1] }); await w.click({ open: "job/sessions/60" });'
                          'return [w.focused, w.posted, w.opened, w.matched];')
        self.assertEqual(got, [1, [{'open': 'job/sessions/60'}], [], {'type': 'window', 'includeUncontrolled': True}])

    def test_a_tap_on_the_plain_one_brings_an_open_page_forward(self):
        got = self.run_js('const w = world({ windows: [1] }); await w.click({ open: null }); return [w.focused, w.posted, w.opened];')
        self.assertEqual(got, [1, [], []])

    def test_a_window_that_cannot_be_focused_gives_a_new_one(self):
        got = self.run_js('const w = world({ windows: ["stuck"] }); await w.click({ open: "job/sessions/60" }); return w.opened;')
        self.assertEqual(got, ['/#job/sessions/60'])

    # ---- a notice (#169) ----
    def test_a_notice_shows_its_title_and_its_message(self):
        self.assertEqual(self.shown('{ fetch: both([], [N]) }'), [
            {'title': 'Pull request 12 is ready', 'body': 'two things are left', 'tag': 'notice/abc',
             'data': {'open': None, 'url': 'https://forge.example/x/pull/12'}}])

    def test_of_rows_and_notices_the_one_sent_last_is_shown_and_each_once(self):
        got = self.shown('{ fetch: both([{ ...A, sent: 100 }, { ...B, sent: 200 }], [{ ...N, id: "notice/2", title: "second", sent: 300 }, N]) }', pushes=5)
        self.assertEqual([n['title'] for n in got], ['second', 'issue-10', 'Pull request 12 is ready', 'Question: issue-790', 'Bosun'])

    def test_a_notice_that_is_gone_gives_the_plain_one(self):
        got = self.run_js('let held = [N]; const w = world({ fetch: async () => both([], held)() }); await w.fire("push"); held = [];'
                          'await w.fire("push"); return w.shown;')
        self.assertEqual(got[0]['title'], 'Pull request 12 is ready')
        self.plain(got[1:])

    def test_what_is_wrong_in_one_list_hides_nothing_of_the_other(self):
        for d in ('{ notices: [N] }', '{ rows: null, notices: [N] }', '{ rows: [null, 5], notices: [null, 5, {}, { ...N, id: 5 }, { ...N, title: null }, N] }'):
            got = self.shown(f'{{ fetch: async () => new Response(JSON.stringify({d})) }}', pushes=2)
            self.assertEqual([n['title'] for n in got], ['Pull request 12 is ready', 'Bosun'], d)

    def test_a_notice_the_browser_will_not_show_gives_the_plain_one(self):
        got = self.run_js('const tried = [], w = world({ fetch: both([], [N]), show: (t) => { tried.push(t); if (t !== "Bosun") throw new TypeError("no"); } });'
                          'await w.fire("push"); return [tried, w.shown];')
        self.assertEqual(got[0], ['Pull request 12 is ready', 'Bosun'])
        self.plain(got[1])

    def test_a_notice_this_browser_was_not_sent_is_not_shown(self):
        # each notice names the browsers that were sent it, by a hash of its id and their address that is of no use elsewhere
        e = 'https://web.push.example/phone'
        mine, other = (hashlib.sha256(f'notice/abc\n{x}'.encode()).hexdigest() for x in (e, e + '2'))
        for to, o, want in ([other], '', 'Bosun'), ([], '', 'Bosun'), ([other, mine], '', 'Pull request 12 is ready'), (
                # where it cannot be known, a notice is not lost
                [other], ', endpoint: null', 'Pull request 12 is ready'), ([other], ', subscription: "broken"', 'Pull request 12 is ready'), (
                [other], ', subscription: "hangs"', 'Pull request 12 is ready'), (5, '', 'Pull request 12 is ready'):
            with self.subTest(to=to, o=o):
                got = self.shown(f'{{ endpoint: {json.dumps(e)}, fetch: both([], [{{ ...N, to: {json.dumps(to)} }}]){o} }}')
                self.assertEqual([n['title'] for n in got], [want])

    def test_an_address_with_its_scheme_in_capitals_is_opened(self):
        got = self.run_js('const w = world({ fetch: both([], [{ ...N, url: "HTTPS://forge.example/x" }]) }); await w.fire("push");'
                          'await w.click(w.shown[0].data); return w.opened;')
        self.assertEqual(got, ['HTTPS://forge.example/x'])

    def test_a_tap_on_a_notice_opens_its_address_with_a_window_open_or_not(self):
        for windows in ('[]', '[1]'):   # a window of Bosun brought forward would not show the address
            got = self.run_js(f'const w = world({{ fetch: both([], [N]), windows: {windows} }}); await w.fire("push"); await w.click(w.shown[0].data);'
                              'return [w.opened, w.focused, w.posted, w.closed, w.waits];')
            self.assertEqual(got, [['https://forge.example/x/pull/12'], 0, [], 1, 1])

    def test_an_address_that_is_not_https_is_never_opened(self):
        for bad in ('javascript:alert(1)', 'data:text/html,x', 'http://forge.example/', '//forge.example/', 'JavaScript://forge.example/%0aalert(1)',
                    'https://me:pw@forge.example/', 'https://forge.example\\@other.example/', ' https://forge.example/', 'https://forge.example/a b',
                    'java\nscript:alert(1)', 'https:forge.example', 'https://', 'https://forge.example/' + 'x' * 2048, '', None, 5, ['https://forge.example/']):
            with self.subTest(bad=bad):
                got = self.run_js('const bad = %s, w = world({ fetch: both([], [{ ...N, url: bad }]) }); await w.fire("push");'
                                  'await w.click(w.shown[0].data); await w.click({ open: null, url: bad }); return [w.shown[0], w.opened];' % json.dumps(bad))
                self.assertEqual((got[0]['title'], got[0]['data']), ('Pull request 12 is ready', {'open': None, 'url': None}))
                self.assertEqual(got[1], ['/', '/'])

    # ---- its life ----
    def test_a_new_worker_takes_over_at_once_and_the_page_is_never_served_from_a_cache(self):
        got = self.run_js('const w = world({}); await w.fire("install"); await w.fire("activate");'
                          'return [w.skipped, w.claimed, Object.keys(w.handlers).sort()];')
        self.assertEqual(got, [1, 1, ['activate', 'install', 'notificationclick', 'push']])


if __name__ == '__main__':
    unittest.main()
