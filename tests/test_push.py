"""Web Push (#158): the notifications go to the page itself, added to the phone's home screen, in place of ntfy. The
VAPID key is made once and kept in the config folder, beside the subscriptions; a push is a POST with no payload, signed
(ES256), to each subscription's push service, which learns only that something happened; a subscription that the service
says is gone is removed. The page subscribes with the token, and the service worker asks what waits, the same rows as
the page's. The push service is a stand-in on 127.0.0.1, the config folder the tests' own; nothing real is asked."""
import base64
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from helpers import NOW, WEB, on_samples, server
import store
from pushstub import SECRET, PushService, no_cryptography

try:
    import push
except ImportError:   # red before #158's code is there
    push = None

ENDPOINT = f'https://web.push.example/{SECRET}/phone'


def unb64(s):
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


SUBSCRIPTIONS = 'push-subscriptions.json'


class Folder(unittest.TestCase):
    """A config folder of the test's own, and a database (#187), which holds the subscriptions: SUBSCRIPTIONS is read and
    written there, as the record push.py keeps."""

    def setUp(self):
        self.assertIsNotNone(push, 'web/push.py is not there')
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = os.path.join(t.name, 'bosun')   # not there yet, as where bosun was never set
        self.db = os.path.join(t.name, 'state', 'bosun.db')
        p = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.dir, 'BOSUN_DB': self.db})
        p.start()
        self.addCleanup(p.stop)

    def path(self, name):
        return self.db if name == SUBSCRIPTIONS else os.path.join(self.dir, name)

    def write(self, name, text):
        if name == SUBSCRIPTIONS:
            with store.Kept(self.db, config=self.dir) as k:
                k.set(store.SUBSCRIPTIONS, text)
            return
        os.makedirs(self.dir, exist_ok=True)
        with open(self.path(name), 'w') as f:
            f.write(text)

    def read(self, name):
        if name == SUBSCRIPTIONS:
            with store.Kept(self.db, config=self.dir) as k:
                return k.get(store.SUBSCRIPTIONS)
        with open(self.path(name)) as f:
            return f.read()

    def mode(self, name):
        return stat.S_IMODE(os.stat(self.path(name)).st_mode)

    def subscribe(self, *endpoints):
        """These browsers subscribed, as pushstub.subscribe has them, in the database."""
        self.write(SUBSCRIPTIONS, json.dumps({'subscriptions': [{'endpoint': e, 'added': 1796810400} for e in endpoints]}))

    def service(self, *a, **kw):
        s = PushService(*a, **kw)
        self.addCleanup(s.close)
        return s


class Subscriptions(Folder):
    def test_none_where_there_is_no_file(self):
        self.assertEqual(push.endpoints(), [])

    def test_kept_and_read_back_for_this_user_alone(self):
        push.add(ENDPOINT, now=NOW)
        self.assertEqual(push.endpoints(), [ENDPOINT])
        self.assertEqual(self.mode('push-subscriptions.json'), 0o600)
        # only what is needed is kept
        self.assertEqual(json.loads(self.read('push-subscriptions.json')),
                         {'subscriptions': [{'endpoint': ENDPOINT, 'added': NOW}]})

    def test_read_back_by_another_process(self):
        push.add(ENDPOINT)
        out = subprocess.run([sys.executable, '-c', 'import push; print(push.endpoints())'], capture_output=True,
                             text=True, env={**os.environ, 'PYTHONPATH': WEB}, check=True).stdout
        self.assertEqual(out, f'{[ENDPOINT]}\n')

    def test_the_same_one_twice_is_kept_once(self):
        push.add(ENDPOINT, now=NOW)
        push.add(ENDPOINT + '2', now=NOW)
        push.add(ENDPOINT, now=NOW + 60)
        self.assertEqual(push.endpoints(), [ENDPOINT, ENDPOINT + '2'])

    def test_one_is_removed_and_the_others_stay(self):
        push.add(ENDPOINT)
        push.add(ENDPOINT + '2')
        push.remove(ENDPOINT)
        push.remove(ENDPOINT + 'never')
        self.assertEqual(push.endpoints(), [ENDPOINT + '2'])
        self.assertEqual(self.mode('push-subscriptions.json'), 0o600)

    def test_many_added_at_once_are_all_kept(self):
        ts = [threading.Thread(target=push.add, args=(f'{ENDPOINT}{i}',)) for i in range(20)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(push.endpoints()), sorted(f'{ENDPOINT}{i}' for i in range(20)))

    def test_what_is_no_address_of_a_push_service_is_refused(self):
        for bad in (None, 5, {}, '', 'web.push.example/x', 'http://web.push.example/x', 'ftp://web.push.example/x',
                    'https:///x', 'https://', 'https://me:pw@web.push.example/x', 'https://me@web.push.example/x',
                    'https://web.push.example:port/x', 'https://web.push.example/a b', 'https://web.push.example/a\nb',
                    'https://web.push.example/' + 'x' * 2048):
            with self.subTest(bad=bad):
                with self.assertRaises(push.Trouble) as e:
                    push.add(bad)
                self.assertNotIn('push.example', str(e.exception))
        self.assertEqual(push.endpoints(), [])

    def test_the_longest_address_allowed(self):
        e = 'https://web.push.example/'
        push.add(e + 'x' * (2048 - len(e)))
        self.assertEqual(len(push.endpoints()), 1)

    def test_a_broken_file_is_said_and_never_replaced(self):
        for text in ('{"subscriptions": [', '[]', '{}', '{"subscriptions": [5]}', '{"subscriptions": [{"added": 1}]}', ''):
            with self.subTest(text=text):
                self.write('push-subscriptions.json', text)
                for act in (push.endpoints, lambda: push.add(ENDPOINT), lambda: push.remove(ENDPOINT)):
                    with self.assertRaisesRegex(push.Trouble, 'the push subscriptions'):
                        act()
                self.assertEqual(self.read('push-subscriptions.json'), text)


class Key(Folder):
    def test_made_once_for_this_user_alone(self):
        k = push.public_key()
        text = self.read('push-key.pem')
        self.assertIn('BEGIN PRIVATE KEY', text)   # PEM, PKCS8
        self.assertEqual(self.mode('push-key.pem'), 0o600)
        self.assertEqual(push.public_key(), k)
        self.assertEqual(self.read('push-key.pem'), text)
        raw = unb64(k)
        self.assertEqual((len(raw), raw[0]), (65, 4))   # a point of P-256, uncompressed, as a browser asks
        self.assertNotIn('=', k)

    def test_two_that_make_it_at_once_end_with_one(self):
        go = os.path.join(os.path.dirname(self.dir), 'go')
        code = ('import os, sys, time, push\nprint("ready", flush=True)\n'
                'while not os.path.exists(sys.argv[1]): time.sleep(0.001)\nprint(push.public_key())')
        ps = [subprocess.Popen([sys.executable, '-c', code, go], stdout=subprocess.PIPE, text=True,
                               env={**os.environ, 'PYTHONPATH': WEB}) for _ in range(6)]
        for p in ps:
            self.assertEqual(p.stdout.readline(), 'ready\n')
        open(go, 'w').close()
        keys = {p.communicate(timeout=60)[0].strip() for p in ps}
        self.assertEqual(keys, {push.public_key()})
        self.assertEqual([x for x in os.listdir(self.dir) if 'key' in x], ['push-key.pem'])   # nothing left beside it

    def test_a_broken_key_is_said_and_never_replaced(self):
        for text in ('', 'not a key', '-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n'):
            with self.subTest(text=text):
                self.write('push-key.pem', text)
                with self.assertRaisesRegex(push.Trouble, 'push-key.pem'):
                    push.public_key()
                self.assertEqual(self.read('push-key.pem'), text)

    def test_a_key_of_another_curve_is_refused(self):
        from cryptography.hazmat.primitives import serialization as ser
        from cryptography.hazmat.primitives.asymmetric import ec
        self.write('push-key.pem', ec.generate_private_key(ec.SECP384R1()).private_bytes(
            ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()).decode())
        with self.assertRaisesRegex(push.Trouble, 'push-key.pem'):
            push.public_key()


class Signature(Folder):
    def signed(self, endpoint, now=NOW):
        """The header's two parts, the signature checked against the public key it names: (the JWT's head, its claims)."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        h = push.authorization(push.private_key(), endpoint, now)
        self.assertRegex(h, r'^vapid t=[\w-]+\.[\w-]+\.[\w-]+, k=[\w-]+$')
        t, k = h[len('vapid t='):].split(', k=')
        self.assertEqual(k, push.public_key())
        head, claims, sig = t.split('.')
        raw = unb64(sig)
        self.assertEqual(len(raw), 64)   # r and s, not DER
        pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(k))
        der = encode_dss_signature(int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big'))
        pub.verify(der, f'{head}.{claims}'.encode(), ec.ECDSA(hashes.SHA256()))   # raises where it is not right
        return json.loads(unb64(head)), json.loads(unb64(claims))

    def test_the_signature_holds_against_its_public_key(self):
        for _ in range(8):   # an r or s that begins with a zero byte too, now and then
            head, claims = self.signed(ENDPOINT)
            self.assertEqual(head, {'typ': 'JWT', 'alg': 'ES256'})
            self.assertEqual(claims, {'aud': 'https://web.push.example', 'exp': NOW + 12 * 3600,
                                      'sub': 'https://github.com/fa1k3n/bosun'})

    def test_the_audience_is_the_origin_alone(self):
        for e, aud in (('https://Web.Push.Example/a/b?c=d', 'https://web.push.example'),
                       ('https://web.push.example:443/a', 'https://web.push.example'),
                       ('https://web.push.example:8443/a', 'https://web.push.example:8443')):
            self.assertEqual(self.signed(e)[1]['aud'], aud)


class Send(Folder):
    def test_a_push_has_no_payload_and_the_headers_a_service_asks(self):
        s = self.service()
        self.assertIsNone(push.send(push.private_key(), s.endpoint()))
        self.assertEqual([(g['path'], g['body']) for g in s.got], [(f'/{SECRET}/phone', b'')])
        h = {k.lower(): v for k, v in s.got[0]['headers'].items()}
        self.assertEqual((h['content-length'], h['ttl'], h['urgency']), ('0', '86400', 'high'))
        self.assertTrue(h['authorization'].startswith('vapid t='))
        for k in ('content-type', 'content-encoding', 'title', 'click'):
            self.assertNotIn(k, h)
        claims = json.loads(unb64(h['authorization'].split('.')[1]))
        self.assertEqual(claims['aud'], s.url)
        self.assertTrue(time.time() < claims['exp'] <= time.time() + 86400)

    def test_404_and_410_are_gone_and_another_refusal_is_not(self):
        key = push.private_key()
        for status, want in ((201, None), (200, None), (404, push.GONE), (410, push.GONE), (500, 'HTTP 500'),
                             (403, 'HTTP 403'), (429, 'HTTP 429')):
            with self.subTest(status=status):
                self.assertEqual(push.send(key, self.service(status).endpoint()), want)

    def test_a_redirect_is_not_followed(self):
        s = self.service(302, headers={'Location': '/elsewhere'})
        self.assertEqual(push.send(push.private_key(), s.endpoint()), 'HTTP 302')
        self.assertEqual(len(s.got), 1)

    def test_one_that_is_not_there_says_so_without_its_address(self):
        s = PushService()
        e = s.endpoint()
        s.close()
        self.assertEqual(push.send(push.private_key(), e), 'it could not be reached')


class Owed(Folder):
    """What each browser still lacks, kept beside its address: a row not yet notified is owed to every browser, until that
    browser takes it, is gone, or the row leaves."""

    def setUp(self):
        super().setUp()
        os.makedirs(self.dir)

    def file(self):
        return json.loads(self.read('push-subscriptions.json'))

    def deliver(self, owed):
        return sorted(push.deliver(owed), key=str)

    def test_a_row_is_owed_to_each_and_no_more_by_the_one_that_took_it(self):
        push.add('https://a.example/1')
        push.add('https://b.example/2')
        owed, taken = push.owe(['r1'], set())
        self.assertEqual((owed, taken), ({'https://a.example/1': ['r1'], 'https://b.example/2': ['r1']}, set()))
        push.took('https://a.example/1', 'r1')
        self.assertEqual(push.owe(['r1'], set()), ({'https://b.example/2': ['r1']}, {'r1'}))
        self.assertEqual(push.owe(['r1'], {'r1'})[0], {'https://b.example/2': ['r1']})   # told in the log: owed still

    def test_a_new_browser_is_owed_what_none_has_taken_and_nothing_told_before(self):
        push.add('https://a.example/1')
        push.owe(['told', 'taken', 'waits'], {'told'})
        push.took('https://a.example/1', 'taken')
        push.add('https://b.example/2')
        owed, _ = push.owe(['told', 'taken', 'waits'], {'told'})
        self.assertEqual(owed, {'https://a.example/1': ['waits'], 'https://b.example/2': ['waits']})

    def test_nothing_is_kept_of_a_row_that_left(self):
        push.add(ENDPOINT, now=NOW)
        push.owe(['r1', 'r2'], set())
        push.sending('r1')
        self.assertEqual(push.owe(['r2'], set())[0], {ENDPOINT: ['r2']})
        self.assertNotIn('r1', self.read('push-subscriptions.json'))
        push.owe([], set())
        self.assertEqual(self.file(), {'subscriptions': [{'endpoint': ENDPOINT, 'added': NOW}]})

    def test_a_push_taken_is_recorded_as_it_is_taken(self):
        s = self.service(paths={f'/{SECRET}/ill': 500})
        self.subscribe(s.endpoint('ill'), s.endpoint('phone'))
        owed, _ = push.owe(['r1'], set())
        for _, said in push.deliver(owed):
            if said is None:
                self.assertEqual(push.owe(['r1'], set()), ({s.endpoint('ill'): ['r1']}, {'r1'}))
        self.assertEqual(push.owe(['r1'], set())[0], {s.endpoint('ill'): ['r1']})

    def test_one_gone_is_removed_and_said_once(self):
        s = self.service(410)
        self.subscribe(s.endpoint())
        got = self.deliver(push.owe(['r1', 'r2'], set())[0])
        self.assertEqual(got, sorted([(None, push.GONE), ('r1', push.GONE), ('r2', push.GONE)], key=str))
        self.assertEqual(len(s.got), 1)
        self.assertEqual(push.endpoints(), [])

    def test_when_a_row_was_first_sent_is_there_before_its_push(self):
        seen = []
        s = self.service(seen=lambda p: seen.append(push.sent()))
        self.subscribe(s.endpoint())
        self.assertEqual(push.sent(), {})
        self.deliver(push.owe(['r1', 'r2'], set())[0])
        self.assertEqual([sorted(x) for x in seen], [['r1'], ['r1', 'r2']])
        self.assertLessEqual(seen[1]['r1'], seen[1]['r2'])
        first = push.sent()
        push.sending('r1')   # to another browser, or again: the first time stays
        self.assertEqual(push.sent(), first)

    def test_the_page_changes_the_file_while_a_push_is_on_its_way(self):
        new, old = 'https://new.example/1', 'https://old.example/1'

        def page(path):   # it would wait for ever, were the file locked during a send
            push.add(new)
            push.remove(old)
        s = self.service(seen=page)
        self.subscribe(old, s.endpoint())
        self.deliver({s.endpoint(): ['r1']})
        self.assertEqual(push.endpoints(), [s.endpoint(), new])

    def test_one_that_cannot_be_reached_is_asked_once_and_keeps_no_other_waiting(self):
        s = self.service(hang={f'/{SECRET}/hung': 0})
        self.subscribe(s.endpoint('hung'), s.endpoint('phone'))
        rows = ['r1', 'r2', 'r3', 'r4']
        with mock.patch.object(push, 'TIMEOUT', 1):
            t = time.monotonic()
            first, took = None, []
            for i, said in push.deliver(push.owe(rows, set())[0]):
                if said is None:
                    took.append(i)
                    first = time.monotonic() - t
            self.assertLess(first, 0.9)   # the last it took, before the other's time was out
            self.assertLess(time.monotonic() - t, 2)
        self.assertEqual(took, rows)
        self.assertEqual(sum(1 for g in s.got if g['path'].endswith('/hung')), 1)
        self.assertEqual(push.owe(rows, set())[0], {s.endpoint('hung'): rows})

    def test_one_that_refuses_is_asked_once_a_pass_and_its_rows_stay_owed(self):
        for status in (429, 403, 500):
            with self.subTest(status=status):
                s = self.service(status)
                self.subscribe(s.endpoint())
                owed, _ = push.owe(['a', 'b', 'c'], set())
                said = list(push.deliver(owed))
                self.assertEqual(len(s.got), 1)
                self.assertEqual(sorted(said), [(i, f'HTTP {status}') for i in 'abc'])
                self.assertEqual(push.owe(['a', 'b', 'c'], set())[0], {s.endpoint(): ['a', 'b', 'c']})

    def test_a_push_that_could_not_be_remembered_is_not_sent(self):
        s = self.service()
        self.subscribe(s.endpoint())
        with mock.patch.object(push, 'sending', side_effect=push.Trouble('no room')):
            self.assertEqual(self.deliver({s.endpoint(): ['r1', 'r2']}), [('r1', 'no room'), ('r2', 'no room')])
        self.assertEqual(s.got, [])

    def test_the_whole_step_has_a_bound(self):
        s = self.service(delay=0.2)
        self.subscribe(s.endpoint())
        rows = [f'r{i}' for i in range(30)]
        with mock.patch.object(push, 'TIMEOUT', 0.5), mock.patch.object(push, 'STEP', 1.2):
            t = time.monotonic()
            got = dict(push.deliver(push.owe(rows, set())[0]))
            self.assertLess(time.monotonic() - t, 1.6)
        self.assertEqual(sorted(got), sorted(rows))   # each is answered for
        left = [i for i, said in got.items() if said is not None]
        self.assertTrue(0 < len(left) < 30)
        self.assertEqual(push.owe(rows, set())[0], {s.endpoint(): [r for r in rows if r in left]})

    def test_a_record_of_another_shape_is_said_and_left(self):
        for more in ({'rows': []}, {'rows': {'r1': 5}}, {'subscriptions': [{'endpoint': ENDPOINT, 'owes': 5}]},
                     {'subscriptions': [{'endpoint': ENDPOINT, 'owes': [5]}]}):
            text = json.dumps({'subscriptions': [], **more})
            self.write('push-subscriptions.json', text)
            with self.assertRaisesRegex(push.Trouble, 'the push subscriptions'):
                push.owe(['r1'], set())
            self.assertEqual(self.read('push-subscriptions.json'), text)


class NoCryptography(Folder):
    """Where python3-cryptography is not installed, the server and the watcher run as before, and say it is missing."""

    def run_py(self, code):
        none = no_cryptography(os.path.dirname(self.dir))
        return subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                              env={**os.environ, 'PYTHONPATH': f'{none}:{WEB}'})

    def test_the_server_starts_and_says_it(self):
        r = self.run_py('import json, server, notify; print(json.dumps(server.push_page()))')
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        self.assertEqual(json.loads(r.stdout), {'key': None, 'writable': False,
                                                'error': 'python3-cryptography is not installed'})

    def test_a_subscription_is_kept_without_it(self):
        r = self.run_py(f'import push; push.add({ENDPOINT!r}); print(len(push.endpoints()))')
        self.assertEqual((r.returncode, r.stdout), (0, '1\n'), r.stderr)


class Http(Folder):
    """The server on 127.0.0.1, its config folder the test's own."""

    @classmethod
    def setUpClass(cls):
        cls.srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def ask(self, path, body=None, token=None):
        """(status, the headers, the body) of a GET, or of a POST where there is a body."""
        req = urllib.request.Request(f'http://127.0.0.1:{self.srv.server_address[1]}{path}', data=body,
                                     method='GET' if body is None else 'POST')
        if token:
            req.add_header('Authorization', 'Bearer ' + token)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def post(self, body, token=None):
        code, _, out = self.ask('/api/push/subscribe', json.dumps(body).encode(), token)
        return code, json.loads(out)


class Served(Http):
    def test_the_service_worker_is_served_from_the_root(self):
        code, h, body = self.ask('/sw.js')
        self.assertEqual((code, h['Content-Type'].split(';')[0], h['Cache-Control']), (200, 'text/javascript', 'no-store'))
        with open(os.path.join(WEB, 'sw.js'), 'rb') as f:
            self.assertEqual(body, f.read())

    def test_the_key_and_whether_the_token_is_set(self):
        code, _, body = self.ask('/api/push')
        self.assertEqual((code, json.loads(body)), (200, {'key': push.public_key(), 'writable': False}))
        self.write('web.env', 'BOSUN_WEB_TOKEN=s3cret\n')
        self.assertTrue(json.loads(self.ask('/api/push')[2])['writable'])

    def test_a_broken_key_is_said(self):
        self.write('push-key.pem', 'not a key')
        d = json.loads(self.ask('/api/push')[2])
        self.assertIsNone(d['key'])
        self.assertIn('push-key.pem', d['error'])

    def test_to_subscribe_needs_the_token(self):
        self.assertEqual(self.post({'endpoint': ENDPOINT}, 's3cret')[0], 403)   # none set on the server
        self.write('web.env', 'BOSUN_WEB_TOKEN=s3cret\n')
        self.assertEqual(self.post({'endpoint': ENDPOINT})[0], 401)
        self.assertEqual(self.post({'endpoint': ENDPOINT}, 'wrong')[0], 401)
        self.assertEqual(push.endpoints(), [])
        code, d = self.post({'endpoint': ENDPOINT, 'keys': {'auth': 'not needed'}}, 's3cret')
        self.assertEqual((code, d), (200, {'ok': True}))
        self.assertEqual(push.endpoints(), [ENDPOINT])
        self.assertNotIn('not needed', self.read('push-subscriptions.json'))

    def test_what_cannot_be_kept_is_refused(self):
        self.write('web.env', 'BOSUN_WEB_TOKEN=s3cret\n')
        for body in (b'{', b'[]', b'{}', b'{"endpoint": "http://web.push.example/x"}'):
            self.assertEqual(self.ask('/api/push/subscribe', body, 's3cret')[0], 400, body)
        self.assertEqual(self.ask('/api/push/subscribe', b' ' * 4097, 's3cret')[0], 413)
        self.assertEqual(push.endpoints(), [])
        self.write('push-subscriptions.json', 'broken')
        code, d = self.post({'endpoint': ENDPOINT}, 's3cret')
        self.assertEqual(code, 500)
        self.assertIn('the push subscriptions', d['error'])
        self.assertNotIn(SECRET, d['error'])


class Waiting(Http):
    """GET /api/push/waiting: what the service worker shows, worked out at the request."""

    def test_the_rows_are_the_pages_own(self):
        back = on_samples()
        self.addCleanup(back)
        rows = [{'queue': 'sessions', 'id': 60, 'label': 'issue-790', 'why': 'question', 'text': 'This or that?',
                 'stopped': NOW, 'url': None, 'link': None, 'issue': 790},
                {'queue': 'sessions', 'id': 48, 'label': 'issue-10', 'why': 'changes requested',
                 'text': 'PR #110 changes requested', 'stopped': NOW - 60, 'url': None, 'link': None, 'issue': 10}]
        self.write('push-subscriptions.json', json.dumps(
            {'subscriptions': [], 'rows': {f'sessions/48/{NOW - 60}': {'sent': 1234.5}}}))
        with mock.patch.object(server, 'for_you_now', lambda: rows):
            code, _, body = self.ask('/api/push/waiting')
        self.assertEqual((code, json.loads(body)), (200, {'rows': [
            {'key': 'sessions/60', 'id': f'sessions/60/{NOW}', 'title': 'Question: issue-790', 'text': 'This or that?',
             'sent': None},
            {'key': 'sessions/48', 'id': f'sessions/48/{NOW - 60}', 'title': 'issue-10',
             'text': 'PR #110 changes requested', 'sent': 1234.5}], 'notices': []}))

    def test_worked_out_at_the_request_and_not_from_the_pages_last_state(self):
        back = on_samples()
        self.addCleanup(back)
        log, extra = server.LOG.get, server.eta.parse_log(
            '2026-12-08T20:30:00+00:00 issue-10: finished (PR #110 changes requested); closed its window\n')
        with mock.patch.object(server.HUB, 'state', {'waits_for_you': []}), \
                mock.patch.object(server.LOG, 'get', lambda: sorted(log() + extra, key=lambda x: x['t'])):
            rows = json.loads(self.ask('/api/push/waiting')[2])['rows']
            page = server.collect()['waits_for_you']
        self.assertEqual([r['key'] for r in rows], [f"{w['queue']}/{w['id']}" for w in page])
        self.assertEqual([r['title'] for r in rows], ['issue-10'])
        self.assertEqual([r['text'] for r in rows], [w['text'] for w in page])

    def test_a_broken_file_of_subscriptions_keeps_no_row_from_the_worker(self):
        self.addCleanup(on_samples())
        self.write('push-subscriptions.json', '{broken')
        row = {'queue': 'sessions', 'id': 48, 'label': 'issue-10', 'why': 'report', 'text': 'x', 'stopped': NOW}
        with mock.patch.object(server, 'for_you_now', lambda: [row]):
            rows = json.loads(self.ask('/api/push/waiting')[2])['rows']
        self.assertEqual([(r['title'], r['sent']) for r in rows], [('issue-10', None)])


if __name__ == '__main__':
    unittest.main()
