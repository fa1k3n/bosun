"""POST /api/notify (#169): whoever has the page's token, or an owner logged in, asks Bosun for a notification: a title, a
message of one line, and the address a tap opens. Each browser subscribed is sent a push with no payload, and its service
worker fetches the words from GET /api/push/waiting. The words are in memory alone, and never in the log. Asked over HTTP
of the real Handler; the push service is a stand-in on 127.0.0.1, the config folder and the watcher's log the tests' own."""
import contextlib
import hashlib
import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
from unittest import mock

from helpers import NOW, eta, server
from pushstub import SECRET, subscribe
from test_access import Base, jwt, rsa
from test_push import Http, push
import notify
import test_sw

TOKEN = 's3cret'
NOTICE = {'title': 'Pull request 12 is ready', 'message': 'feed: two things are left for you', 'url': 'https://forge.example/x/pull/12'}
ROW = {'queue': 'sessions', 'id': 48, 'label': 'issue-10', 'why': 'report', 'text': 'x', 'stopped': NOW}


def own_log(test):
    """The watcher's log of this test alone, its path. Every test that has a notice taken needs it: the server writes there."""
    t = tempfile.TemporaryDirectory()
    test.addCleanup(t.cleanup)
    p = mock.patch.object(server, 'W', t.name)
    p.start()
    test.addCleanup(p.stop)
    return os.path.join(t.name, 'watch.log')


class Notify(Http):
    def setUp(self):
        super().setUp()
        self.write('web.env', f'BOSUN_WEB_TOKEN={TOKEN}\n')
        self.log, self.now = own_log(self), NOW
        if hasattr(push, 'Notices'):   # red before #169's code: the answer says it
            self.patch(server, 'NOTICES', push.Notices(clock=lambda: self.now))
        self.rows = lambda: []
        self.patch(server, 'for_you_now', lambda: self.rows())

    def patch(self, *a):
        p = mock.patch.object(*a)
        p.start()
        self.addCleanup(p.stop)

    def notify(self, body=None, token=TOKEN, **more):
        """(status, answer) of a notice; body: what is sent in place of the good one, more: what differs in it."""
        data = body if isinstance(body, bytes) else json.dumps({**NOTICE, **more} if body is None else body).encode()
        code, _, out = self.ask('/api/notify', data, token)
        try:
            return code, json.loads(out)
        except ValueError:
            return code, out

    def waiting(self):
        return json.loads(self.ask('/api/push/waiting')[2])

    def notices(self):
        return self.waiting().get('notices')

    def phone(self, *a, names=('phone',), **kw):
        s = self.service(*a, **kw)
        subscribe(self.dir, *(s.endpoint(n) for n in names))
        return s

    def logged(self):
        try:
            with open(self.log, encoding='utf-8') as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []


class Taken(Notify):
    def test_a_notice_is_pushed_to_every_subscription_with_no_payload(self):
        s = self.phone(names=('phone', 'desk', 'tablet'))
        before = self.read('push-subscriptions.json')
        self.assertEqual(self.notify(), (200, {'browsers': 3, 'took': 3, 'failed': 0, 'gone': 0, 'why': []}))
        self.assertEqual(sorted((g['path'], g['body']) for g in s.got), [(f'/{SECRET}/{n}', b'') for n in ('desk', 'phone', 'tablet')])
        for g in s.got:
            self.assertNotIn('forge.example', json.dumps(g['headers']))
        self.assertEqual(self.read('push-subscriptions.json'), before)   # the watcher's record has no word of it

    def test_its_words_are_there_for_the_worker_as_the_push_comes(self):
        there = []
        self.phone(seen=lambda path: there.append(self.notices()))
        self.assertEqual(self.notify(title='  Käytävä 🚢 ')[0], 200)
        self.assertEqual(len(there), 1)
        n, = there[0]
        self.assertEqual({k: n[k] for k in ('title', 'message', 'url', 'sent')}, {**NOTICE, 'title': 'Käytävä 🚢', 'sent': NOW})
        self.assertEqual(self.notices(), there[0])

    def test_it_names_the_browsers_sent_it_and_not_one_that_missed_it(self):
        s = self.phone(names=('phone', 'ill', 'old'), paths={f'/{SECRET}/ill': 500, f'/{SECRET}/old': 410})
        self.assertEqual(self.notify()[0], 200)
        n, = self.notices()
        self.assertEqual(n.get('to'), [hashlib.sha256(f"{n['id']}\n{s.endpoint('phone')}".encode()).hexdigest()])
        self.assertNotIn(SECRET, json.dumps(self.waiting()))

    def test_each_has_an_id_of_its_own_unlike_a_rows_and_unlike_one_before_a_restart(self):
        self.phone()
        self.rows = lambda: [ROW]
        self.notify()
        self.notify()
        ids = [n['id'] for n in self.notices() or []]
        self.assertEqual(len(set(ids)), 2)
        self.patch(server, 'NOTICES', push.Notices(clock=lambda: self.now))   # a server started again
        self.notify()
        ids += [n['id'] for n in self.notices()]
        self.assertEqual(len(set(ids)), 3)
        for i in ids:
            self.assertNotRegex(i, r'^(sessions|builds|plans)/')
        self.assertEqual([r['id'] for r in self.waiting()['rows']], [f'sessions/48/{NOW}'])

    def test_one_slow_browser_holds_neither_the_others_nor_the_answer(self):
        s = self.phone(names=('hung', 'phone'), hang={f'/{SECRET}/hung': 0})
        self.patch(push, 'TIMEOUT', 0.5)
        t = time.monotonic()
        code, d = self.notify()
        self.assertLess(time.monotonic() - t, 3)
        self.assertEqual((code, d), (200, {'browsers': 2, 'took': 1, 'failed': 1, 'gone': 0, 'why': [push.UNREACHED]}))
        self.assertEqual(len(s.got), 2)

    def test_the_answer_comes_in_the_time_of_a_step_whatever_a_browser_does(self):
        self.phone(names=('slow', 'phone'))
        go = threading.Event()
        self.addCleanup(go.set)
        self.patch(push, 'STEP', 0.5)
        self.patch(push, 'send', lambda key, e: go.wait(20) and None if 'slow' in e else None)
        t = time.monotonic()
        code, d = self.notify()
        self.assertLess(time.monotonic() - t, 5)
        self.assertEqual(code, 200)
        self.assertEqual((d['took'], d['failed']), (1, 1))

    def test_one_that_is_gone_is_removed(self):
        for status in (404, 410):
            with self.subTest(status=status):
                s = self.phone(names=('old', 'phone'), paths={f'/{SECRET}/old': status})
                self.assertEqual(self.notify(), (200, {'browsers': 2, 'took': 1, 'failed': 0, 'gone': 1, 'why': []}))
                self.assertEqual(push.endpoints(), [s.endpoint('phone')])

    def test_one_that_fails_is_said_with_no_address_and_not_asked_again(self):
        s = self.phone(names=('ill', 'phone'), paths={f'/{SECRET}/ill': 500})
        code, d = self.notify()
        self.assertEqual((code, d), (200, {'browsers': 2, 'took': 1, 'failed': 1, 'gone': 0, 'why': ['HTTP 500']}))
        self.assertEqual(push.owe([], set()), ({}, set()))   # nothing of it is owed at the watcher's next pass
        self.assertEqual(len(s.got), 2)


class NobodyNotified(Notify):
    """The answer is no success where no browser took the push, so that a script knows it; and no notice is kept, which would
    be shown in place of what a later push is for."""

    def nobody(self, code, words):
        got, d = self.notify()
        self.assertEqual(got, code, d)
        self.assertIn(words, d['error'])
        self.assertNotIn(SECRET, json.dumps(d))
        self.assertEqual(self.notices(), [])
        return d

    def test_no_browser_subscribed(self):
        self.nobody(409, 'no browser')

    def test_the_only_one_gone(self):
        self.phone(410)
        self.assertEqual(self.nobody(409, 'no browser')['gone'], 1)
        self.assertEqual(push.endpoints(), [])

    def test_all_failed(self):
        self.phone(500)
        self.assertEqual(self.nobody(503, 'HTTP 500')['failed'], 1)

    def test_no_python3_cryptography(self):
        s = self.phone()
        self.patch(push, 'crypto', mock.Mock(side_effect=push.Trouble(push.NO_PACKAGE)))
        self.nobody(500, push.NO_PACKAGE)
        self.assertEqual(s.got, [])

    def test_a_file_that_cannot_be_read(self):
        self.write('push-subscriptions.json', '{broken')
        self.nobody(500, 'push-subscriptions.json')
        self.assertEqual(self.read('push-subscriptions.json'), '{broken')
        s = self.phone()
        self.write('push-key.pem', 'not a key')
        self.nobody(500, 'push-key.pem')
        self.assertEqual(s.got, [])


class Refused(Notify):
    def nothing_came(self, s):
        self.assertEqual((s.got, self.notices(), self.logged()), ([], [], []))

    def test_without_the_token(self):
        s = self.phone()
        for token in (None, 'wrong'):
            self.assertEqual(self.notify(token=token), (401, {'error': 'the token is not right'}))
        self.write('web.env', '')
        code, d = self.notify()
        self.assertEqual(code, 403)
        self.assertIn('BOSUN_WEB_TOKEN', d['error'])
        self.nothing_came(s)

    def test_who_asks_is_looked_at_before_what(self):
        self.assertEqual(self.notify(b'{', token='wrong')[0], 401)

    def test_what_is_no_notice(self):
        s = self.phone()
        for name, body in {'not JSON': b'{', 'nothing': b'', 'a list': b'[]', 'null': b'null', 'nested': b'[' * 4000,
                           'nested inside': b'{"title": ' + b'[' * 4000, 'not UTF-8': b'{"title": "\xff\xfe"}'}.items():
            with self.subTest(name):
                code, d = self.notify(body)
                self.assertEqual((code, list(d)), (400, ['error']))
        self.assertEqual(self.notify(b' ' * 4097)[0], 413)
        self.nothing_came(s)

    def test_words_that_are_not_one_line(self):
        s = self.phone()
        for k, most in (('title', 120), ('message', 500)):
            for bad in (None, 5, [], '', '  ', 'a\nb', 'a\rb', 'a\x00b', 'a\x1b[31mb', 'a\x85b', 'a\u2028b', '\ud800', 'x' * (most + 1)):
                with self.subTest(key=k, bad=bad):
                    code, d = self.notify(**{k: bad})
                    self.assertEqual(code, 400, d)
                    self.assertIn(k, d['error'])
            self.assertEqual(self.notify({x: v for x, v in NOTICE.items() if x != k})[0], 400)
        self.nothing_came(s)
        self.assertEqual(self.notify(title='x' * 120, message='y' * 500)[0], 200)

    def test_an_address_that_is_none(self):
        s = self.phone()
        for bad in (None, 5, '', 'forge.example/x', '/x', '//forge.example/x', 'http://forge.example/x', 'javascript:alert(1)',
                    'data:text/html,x', 'JavaScript://forge.example/%0aalert(1)', 'blob:https://forge.example/x', 'https://', 'https:///x',
                    'https:forge.example', 'https://me@forge.example/', 'https://me:pw@forge.example/', 'https://forge.example\\@other.example/',
                    'https://forge.example:port/', 'https://forge.example/a b', ' https://forge.example/', 'https://forge.example/\n',
                    'https://forge.example/é', 'https://[forge.example/', 'https://forge.example/' + 'x' * 2048):
            with self.subTest(bad=bad):
                code, d = self.notify(url=bad)
                self.assertEqual(code, 400, d)
                self.assertIn('url', d['error'])
                self.assertNotIn('forge', d['error'])
        self.assertEqual(self.notify({k: v for k, v in NOTICE.items() if k != 'url'})[0], 400)
        self.nothing_came(s)

    def test_a_host_no_browser_takes(self):
        self.phone()
        for host in ('256.1.1.1', '1.2.3', 'forge.1', 'forge.0x1', 'a%zz', 'a%41', 'a|b', 'a<b', 'a^b', 'a..b', '[::1%25a]', '[v1.a]', '[::g]', 'xn--a',
                     'xn--zzzz.example', 'xn--abc-', 'forge.example:99999', '.'):
            with self.subTest(host=host):
                self.assertEqual(self.notify(url=f'https://{host}/x')[0], 400)
        self.assertEqual(self.notify(url='HTTPS://Forge.Example/x')[0], 200)


class Kept(Notify):
    def test_the_last_50_the_newest_first(self):
        self.phone()
        for i in range(53):
            self.now = NOW + i
            self.assertEqual(self.notify(title=f'n{i}')[0], 200)
        self.assertEqual([n['title'] for n in self.notices()], [f'n{i}' for i in range(52, 2, -1)])

    def test_none_older_than_a_day(self):
        self.phone()
        self.notify(title='old')
        self.now += 3600
        self.notify(title='new')
        self.now = NOW + 86400
        self.assertEqual([n['title'] for n in self.notices() or []], ['new', 'old'])
        self.now += 1
        self.assertEqual([n['title'] for n in self.notices()], ['new'])   # with nothing else sent since
        self.now += 3600
        self.assertEqual(self.notices(), [])

    def test_the_rows_failing_or_slow_lose_no_notice(self):
        self.phone()
        self.assertEqual(self.notify()[0], 200)

        def broken():
            raise OSError('no queue')
        go = threading.Event()
        self.addCleanup(go.set)
        self.patch(server, 'ROWS_WAIT', 0.3)
        for rows in (broken, lambda: go.wait(20) and []):
            self.rows = rows
            with contextlib.redirect_stderr(io.StringIO()):
                d = self.waiting()
            self.assertEqual((d['rows'], [n['title'] for n in d['notices']]), ([], [NOTICE['title']]))

    def test_the_rows_stay_as_they_were_beside_them(self):
        self.phone()
        self.rows = lambda: [ROW]
        self.assertEqual(self.notify()[0], 200)
        d = self.waiting()
        self.assertEqual(d['rows'], [{'key': 'sessions/48', 'id': f'sessions/48/{NOW}', 'title': 'issue-10', 'text': 'x', 'sent': None}])
        self.assertEqual(len(d['notices']), 1)


class Said(Notify):
    """One line of the watcher's log for each notice taken, with none of its words."""

    def line(self):
        lines = self.logged()
        self.assertEqual(len(lines), 1, lines)
        when, _, text = lines[0].partition(' ')
        self.assertRegex(when, r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$')   # as date -Is writes it
        self.assertAlmostEqual(eta.iso_epoch(when), time.time(), delta=60)
        for word in (*NOTICE.values(), 'forge.example', TOKEN, SECRET, '127.0.0.1:'):
            self.assertNotIn(word, lines[0])
        return text

    def test_who_asked_and_to_how_many_it_went(self):
        self.phone(names=('phone', 'desk'))
        self.notify()
        self.assertEqual(self.line(), 'a notice by the token, from 127.0.0.1, went to 2 of 2 browsers')

    def test_those_that_failed_and_are_gone(self):
        self.phone(names=('phone', 'ill', 'old'), paths={f'/{SECRET}/ill': 500, f'/{SECRET}/old': 410})
        self.notify()
        self.assertEqual(self.line(), 'a notice by the token, from 127.0.0.1, went to 1 of 3 browsers (1 failed, HTTP 500; 1 gone, removed)')

    def test_one_that_went_to_nobody(self):
        self.notify()
        self.assertEqual(self.line(), 'a notice by the token, from 127.0.0.1, went to 0 of 0 browsers')

    def test_one_that_could_not_be_sent(self):
        self.phone()
        self.write('push-key.pem', 'not a key')
        self.notify()
        self.assertEqual(self.line(), 'a notice by the token, from 127.0.0.1, went to no browser (push-key.pem cannot be read)')

    def test_no_reader_of_the_log_takes_it_for_a_jobs(self):
        self.phone()
        self.assertTrue(hasattr(server, 'push_notice'), 'the server takes no notice')
        for addr in ('127.0.0.1', '::1', 'fd00::a:1'):   # an IPv6 address has colons, after which a job's line has its text
            server.push_notice({'Authorization': f'Bearer {TOKEN}'}, json.dumps({**NOTICE, 'title': 'issue-10: finished (report)'}).encode(), addr)
        log = eta.parse_log('\n'.join(self.logged()))
        self.assertEqual(len(log), 3)
        for x in log:
            self.assertIsNone(server.PLAIN_LABEL.match(x['name']))
            self.assertIsNone(re.match(r'\S+: ', x['text']))
            self.assertNotIn('issue-10', x['text'])
        self.assertEqual((server.logged_sessions(log), eta.history(log)), ([], []))

    def test_a_log_that_cannot_be_written_stops_no_notice(self):
        self.phone()
        with mock.patch.object(server, 'W', os.path.join(self.dir, 'no', 'such')), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.notify()[0], 200)
        self.assertIn('could not be logged', err.getvalue())
        self.assertNotIn(NOTICE['title'], err.getvalue())


@unittest.skipUnless(test_sw.NODE, 'node is not installed')
class EndToEnd(Notify):
    """The watcher's pass, the server and the worker of each browser together: each push is shown as what it was for."""

    def setUp(self):
        super().setUp()
        self.patch(server, 'NOTICES', push.Notices())   # by the clock the watcher's pass has
        self.patch(server, 'LOG', server.Reread(self.log, eta.parse_log))
        self.stopped, self.got = int(time.time()) - 60, []
        self.s = self.phone(names=('phone', 'desk'), seen=self.pushed)
        self.store = {}

    def row(self, i, label):
        return {**ROW, 'id': i, 'label': label, 'stopped': self.stopped}

    def pushed(self, path):
        """A push has come to a browser's service: where it takes it, what the page then has for the worker is kept."""
        if path not in self.s.paths:
            self.got.append((path, self.ask('/api/push/waiting')[2].decode()))

    def out(self, name):
        self.s.paths[f'/{SECRET}/{name}'] = 503

    def back(self, name):
        del self.s.paths[f'/{SECRET}/{name}']

    def watch(self):
        """A pass of the watcher, its lines in the log."""
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            notify.run(False)
        with open(self.log, 'a', encoding='utf-8') as f:
            for ln in said.getvalue().splitlines():
                f.write(f'{time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 1))} {ln}\n')

    def shows(self, name):
        """What this browser's worker shows for the pushes its service took since it was last asked, one title each."""
        path = f'/{SECRET}/{name}'
        took = [json.loads(body) for p, body in self.got if p == path]
        self.got = [x for x in self.got if x[0] != path]
        shown, self.store[name] = test_sw.Worker().run_js(
            'const store = new Map(%s), took = %s, w = world({ store, endpoint: %s, fetch: async () => new Response(JSON.stringify(took.shift())) });'
            'for (let n = took.length; n > 0; n--) await w.fire("push"); return [w.shown.map((x) => x.title), [...store]];'
            % (json.dumps(self.store.get(name, [])), json.dumps(took), json.dumps(self.s.endpoint(name))))
        return shown

    def test_a_notice_one_browser_missed_takes_the_place_of_no_row_there(self):
        self.rows = lambda: [self.row(48, 'issue-10')]
        self.out('phone')
        self.watch()
        self.assertEqual((self.shows('desk'), self.shows('phone')), (['issue-10'], []))
        self.assertEqual(self.notify()[0], 200)
        self.assertEqual((self.shows('desk'), self.shows('phone')), ([NOTICE['title']], []))
        self.back('phone')
        self.watch()
        self.assertEqual((self.shows('desk'), self.shows('phone')), ([], ['issue-10']))
        self.watch()
        self.assertEqual(self.got, [])   # nothing is owed
        self.assertEqual(self.notify(title='the next')[0], 200)
        self.assertEqual((self.shows('desk'), self.shows('phone')), (['the next'], ['the next']))

    def test_several_rows_and_notices_with_one_browser_out(self):
        self.rows = lambda: [self.row(48, 'issue-10')]
        self.out('phone')
        self.watch()
        self.notify(title='missed')
        self.rows = lambda: [self.row(49, 'issue-11'), self.row(48, 'issue-10')]
        self.watch()
        self.assertEqual(self.shows('desk'), ['issue-10', 'missed', 'issue-11'])
        self.assertEqual(self.shows('phone'), [])
        self.back('phone')
        self.notify(title='taken')
        self.watch()
        self.assertEqual(self.shows('phone'), ['taken', 'issue-11', 'issue-10'])
        self.assertEqual(self.shows('desk'), ['taken'])

    def test_every_row_comes_to_the_browser_that_was_out(self):
        self.rows = lambda: [self.row(49, 'issue-11'), self.row(48, 'issue-10')]
        self.out('phone')
        self.watch()
        self.notify()
        self.back('phone')
        self.watch()
        self.assertEqual(sorted(self.shows('phone')), ['issue-10', 'issue-11'])

    def test_a_browser_turned_on_after_a_notice_never_shows_it(self):
        self.assertEqual(self.notify()[0], 200)
        push.add('https://web.push.example/new')
        said = json.dumps(self.waiting())   # its push is of a row that has left
        got = test_sw.Worker().run_js('const w = world({ endpoint: "https://web.push.example/new", fetch: async () => new Response(%s) });'
                                      'await w.fire("push"); return w.shown.map((x) => x.title);' % json.dumps(said))
        self.assertEqual(got, ['Bosun'])

    def test_each_address_the_server_takes_the_worker_opens(self):
        good = []
        for url in ('HTTPS://forge.example/x', 'https://FORGE.example', 'https://forge.example:8443/a?b=c#d', 'https://forge.example.:443/', 'https://a_b.example/',
                    'https://-a.example/', 'https://192.168.1.4/', 'https://[fd00::1]:8443/', 'https://[::ffff:1.2.3.4]/', 'https://xn--bcher-kva.example/',
                    'https://xn--fa-hia.de/', 'https://xn--ls8h.la/', 'https://localhost/%zz?x=|'):
            self.assertIsNone(push.notice_refusal({**NOTICE, 'url': url}), url)
            good.append(url)
        more = [f'https://{h}/' for h in ('256.1.1.1', 'a%zz', 'a|b', 'a.1', 'a.0x', 'a.0xg', '0x7f.1', '01.2.3.4', '1.2.3.4.', 'a,b', 'xn--a', 'xn--abc-', '[::1%25a]', '[::1]x')]
        good += [u for u in more if push.notice_refusal({**NOTICE, 'url': u}) is None]
        opened = test_sw.Worker().run_js('const w = world({}); for (const url of %s) await w.click({ open: null, url }); return w.opened;' % json.dumps(good))
        self.assertEqual(opened, good)


@unittest.skipUnless(rsa, 'python3-cryptography is not installed')
class ByAnOwner(Base):
    """An owner logged in through Cloudflare Access (#168) needs no token, from the page itself, as for the other acts."""

    def test_an_owner_is_let_in_and_the_log_says_so_without_the_email(self):
        log = own_log(self)
        body, login = json.dumps(NOTICE).encode(), {'Cf-Access-Jwt-Assertion': jwt()}
        self.assertEqual(self.ask('POST', '/api/notify', {'X-Bosun-Page': '1', **login}, body)[0], 409)   # let in: none is subscribed
        with open(log, encoding='utf-8') as f:
            said = f.read()
        self.assertRegex(said, r"^\S+ a notice by an owner's login, from 127\.0\.0\.1, went to 0 of 0 browsers\n$")
        self.assertNotIn('owner@', said)
        self.assertEqual(self.ask('POST', '/api/notify', login, body)[0], 401)   # another site's page, in the owner's browser
        self.assertEqual(self.ask('POST', '/api/notify', {'X-Bosun-Page': '1', 'Cf-Access-Jwt-Assertion': jwt(email='guest@example.com')}, body)[0], 401)


if __name__ == '__main__':
    unittest.main()
