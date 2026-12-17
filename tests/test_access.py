"""Who may act on the page without typing the token (#168): a person logged in through Cloudflare Access, whose JWT
(Cf-Access-Jwt-Assertion) is signed by the team's key, for this application, in its time, and of one of
BOSUN_WEB_OWNERS. Cloudflare adds the JWT to every request of the person's browser, also one another site caused, so it
counts only beside the header the page sends, from the page's own origin. Asked over HTTP of the real Handler, with keys
made here and the team's certificates from a stand-in; nothing reaches Cloudflare."""
import base64
import contextlib
import hashlib
import hmac
import http.client
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from helpers import WEB, on_samples, server

try:
    import access
except ImportError:   # red before #168: each test says so
    access = None
try:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
except ImportError:
    rsa = None

TEAM, AUD, OWNER = 'example', 'a1b2c3d4' * 8, 'owner@example.com'
ISS = f'https://{TEAM}.cloudflareaccess.com'
PAGE = {'X-Bosun-Page': '1'}
KEYS = {}


def key(name='team'):
    if name not in KEYS:
        KEYS[name] = rsa.generate_private_key(public_exponent=65537, key_size=1024 if name == 'short' else 2048)
    return KEYS[name]


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def certs(**keys):
    """The team's certificates, as Cloudflare gives them: {kid: key}."""
    out = []
    for kid, k in keys.items():
        n = k.public_key().public_numbers()
        out.append({'kid': kid, 'kty': 'RSA', 'alg': 'RS256', 'use': 'sig', 'e': b64(n.e.to_bytes(3, 'big')),
                    'n': b64(n.n.to_bytes(n.n.bit_length() // 8, 'big'))})
    return json.dumps({'keys': out, 'public_certs': []}).encode()


def jwt(by='team', head=None, drop=(), **claims):
    now = int(time.time())
    c = {'aud': [AUD], 'email': OWNER, 'exp': now + 3600, 'iat': now - 10, 'nbf': now - 10, 'iss': ISS, 'type': 'app', **claims}
    h = {'alg': 'RS256', 'kid': 'k1', 'typ': 'JWT', **(head or {})}
    body = b64(json.dumps(h).encode()) + '.' + b64(json.dumps({k: v for k, v in c.items() if k not in drop}).encode())
    return body + '.' + b64(key(by).sign(body.encode(), padding.PKCS1v15(), hashes.SHA256()))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.Server(('127.0.0.1', 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.assertIsNotNone(access, 'web/access.py is not there')
        self.conf = tempfile.mkdtemp(prefix='bosun-test-access-')   # a folder of its own: a look at Notifications makes a key there
        self.addCleanup(shutil.rmtree, self.conf)
        c = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.conf})
        c.start()
        self.addCleanup(c.stop)
        self.env()
        self.fetched = []
        self.answer = certs(k1=key()) if rsa else b'{}'

        def fetch(team):
            self.fetched.append(team)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        p = mock.patch.multiple(access, fetch=fetch, KEYS=access.Keys(), PAIRS=access.Pairs())
        p.start()
        self.addCleanup(p.stop)
        self.err = io.StringIO()
        e = contextlib.redirect_stderr(self.err)
        e.__enter__()
        self.addCleanup(e.__exit__, None, None, None)

    def env(self, token='sekret', team=TEAM, aud=AUD, owners=OWNER, more=''):
        with open(os.path.join(self.conf, 'web.env'), 'w') as h:
            for k, v in (('BOSUN_WEB_TOKEN', token), ('BOSUN_ACCESS_TEAM', team), ('BOSUN_ACCESS_AUD', aud), ('BOSUN_WEB_OWNERS', owners)):
                if v is not None:
                    h.write(f'{k}={v}\n')
            h.write(more)

    def ask(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        try:
            c.request(method, path, body=body if body is not None else (b'' if method == 'POST' else None), headers=headers or {})
            r = c.getresponse()
            data = r.read()
        finally:
            c.close()
        try:
            return r.status, json.loads(data)
        except ValueError:
            return r.status, data

    def act(self, token=None, **headers):
        """What an act answers to: 404 (no such action) where the request is let in, 401 or 403 where not."""
        h = {k.replace('_', '-'): v for k, v in headers.items()}
        if token is not None:
            h['Cf-Access-Jwt-Assertion'] = token
        return self.ask('POST', '/api/backend/nope', {**PAGE, **h}, b'{}')[0]


@unittest.skipUnless(rsa, 'python3-cryptography is not installed')
class Jwt(Base):
    def test_an_owner_by_access_is_let_in(self):
        self.assertEqual(self.act(jwt()), 404)
        self.assertEqual(self.act(jwt(aud=AUD)), 404)   # a string as well as a list
        self.assertEqual(self.act(jwt(aud=['other', AUD])), 404)
        self.assertEqual(self.act(jwt(email='Owner@Example.COM')), 404)

    def test_without_a_jwt_or_a_token_it_is_refused_as_before(self):
        self.assertEqual(self.ask('POST', '/api/backend/nope', PAGE, b'{}'), (401, {'error': 'the token is not right'}))

    def test_another_audience_issuer_key_or_person_is_refused(self):
        for name, t in {'audience': jwt(aud=['0' * 64]), 'no audience': jwt(drop=['aud']), 'audience inside': jwt(aud=AUD + '0'),
                        'audience, a number': jwt(aud=[1]), 'audience, a map': jwt(aud={AUD: 1}),
                        'key': jwt(by='other'), 'issuer': jwt(iss='https://other.cloudflareaccess.com'), 'no issuer': jwt(drop=['iss']),
                        'person': jwt(email='guest@example.com'), 'no person': jwt(drop=['email']), 'empty': jwt(email=''),
                        'a list': jwt(email=[OWNER])}.items():
            with self.subTest(name):
                self.assertEqual(self.act(t), 401)

    def test_out_of_time_is_refused(self):
        now = int(time.time())
        for name, t in {'expired': jwt(exp=now - 3600), 'no exp': jwt(drop=['exp']), 'exp, a string': jwt(exp=str(now + 3600)),
                        'exp, true': jwt(exp=True), 'exp, NaN': jwt(exp=float('nan')), 'exp, infinite': jwt(exp=float('inf')),
                        'not yet': jwt(nbf=now + 3600), 'nbf, a string': jwt(nbf='x'), 'made later': jwt(iat=now + 3600)}.items():
            with self.subTest(name):
                self.assertEqual(self.act(t), 401)
        self.assertEqual(self.act(jwt(nbf=now + 5, iat=now + 5)), 404)   # two clocks a little apart
        self.assertEqual(self.act(jwt(drop=['nbf', 'iat'])), 404)

    def test_the_algorithm_is_rs256_and_no_other(self):
        good = jwt()
        head, body, sig = good.split('.')
        pub = json.loads(certs(k1=key()))['keys'][0]['n'].encode()

        def with_head(h):
            return b64(json.dumps(h).encode()) + '.' + body
        hs = with_head({'alg': 'HS256', 'kid': 'k1'})
        self.assertEqual(self.act(with_head({'alg': 'none', 'kid': 'k1'}) + '.'), 401)
        self.assertEqual(self.act(hs + '.' + b64(hmac.new(pub, hs.encode(), hashlib.sha256).digest())), 401)
        for h in ({'alg': 'none'}, {'alg': 'RS512'}, {'alg': 'rs256'}, {'alg': ['RS256']}, {'crit': ['x']}):
            self.assertEqual(self.act(jwt(head=h)), 401, h)

    def test_a_jwt_broken_in_any_way_is_refused_and_nothing_fails(self):
        head, body, sig = jwt().split('.')
        for t in ('x', '..', f'{head}.{body}', f'{head}.{body}.', f'{head}.{body}.{sig}.x', f'{head}.{body}.{sig[:-8]}AAAAAAAA',
                  f'{head}.{b64(b"[]")}.{sig}', f'{b64(b"[]")}.{body}.{sig}', f'{head}.{b64(b"[" * 9000)}.{sig}', f'{head}.{body}=.{sig}',
                  f'{head}.{body}.{sig} ' + 'x', jwt(x='y' * 30000), jwt(head={'kid': None}), jwt(head={'kid': 'other'})):
            self.assertEqual(self.act(t), 401, t[:60])

    def test_the_header_of_the_email_alone_is_refused(self):
        for h in ('Cf-Access-Authenticated-User-Email', 'CF-Connecting-IP', 'X-Forwarded-Email'):
            self.assertEqual(self.ask('POST', '/api/backend/nope', {**PAGE, h: OWNER}, b'{}')[0], 401)
        self.assertEqual(self.ask('POST', '/api/backend/nope', {**PAGE, 'Cf-Access-Authenticated-User-Email': OWNER,
                                                                'Cf-Access-Jwt-Assertion': jwt(email='guest@example.com')}, b'{}')[0], 401)
        self.assertEqual(self.ask('POST', '/api/backend/nope', {**PAGE, 'Cookie': 'CF_Authorization=' + jwt()}, b'{}')[0], 401)

    def test_each_of_the_three_settings_is_needed(self):
        for gone in ('team', 'aud', 'owners'):
            for v in (None, '', '""'):
                self.env(**{gone: v})
                self.assertEqual(self.act(jwt()), 401, (gone, v))
        self.assertEqual(self.fetched, [])   # and then nobody is asked for a key

    def test_the_settings_are_read_afresh_and_as_the_token_is(self):
        self.env(owners='guest@example.com')
        self.assertEqual(self.act(jwt()), 401)
        for owners in (f'"guest@example.com, {OWNER.upper()}"', f"'guest@example.com {OWNER}'", f'x@example.com,{OWNER}'):
            self.env(owners=owners)
            self.assertEqual(self.act(jwt()), 404, owners)
        for team in (f'{TEAM}.cloudflareaccess.com', f'"{TEAM.upper()}"'):
            self.env(team=team)
            self.assertEqual(self.act(jwt()), 404, team)

    def test_a_setting_taken_out_of_the_file_ends_it_whatever_the_servers_environment_has(self):
        # systemd gave the service web.env as it was at its start: an owner removed since must not live on there
        with mock.patch.dict(os.environ, {'BOSUN_ACCESS_TEAM': TEAM, 'BOSUN_ACCESS_AUD': AUD, 'BOSUN_WEB_OWNERS': OWNER}):
            self.env(owners=None)
            self.assertEqual(self.act(jwt()), 401)
            os.remove(os.path.join(self.conf, 'web.env'))
            self.assertEqual(self.act(jwt()), 404)   # with no file, the environment

    def test_the_team_is_a_plain_name(self):
        for team in ('evil.example', 'a.b.cloudflareaccess.com', 'evil.example/x', 'x@evil.example', 'a b', '-a', 'example.com#',
                     'example.cloudflareaccess.com.evil.example', 'https://example.cloudflareaccess.com', '..', 'ex%61mple'):
            self.env(team=team)
            self.assertEqual(self.act(jwt()), 401, team)
        self.assertEqual(self.fetched, [])

    def test_neither_the_jwt_nor_the_email_is_logged(self):
        t = jwt(by='other')
        self.act(t), self.act(jwt()), self.act(jwt(email='guest@example.com'))
        self.answer = OSError(f'{t} {OWNER}')
        access.KEYS = access.Keys()
        self.act(t)
        out = self.err.getvalue()
        for secret in (t, t.split('.')[2], OWNER, 'guest@example.com', AUD):
            self.assertNotIn(secret, out)
        self.assertNotIn('Traceback', out)


@unittest.skipUnless(rsa, 'python3-cryptography is not installed')
class Csrf(Base):
    """A request another site causes carries the JWT too: Cloudflare adds it to all that has the browser's cookie."""

    def send(self, **h):
        return self.ask('POST', '/api/backend/nope', {'Cf-Access-Jwt-Assertion': jwt(), **{k.replace('_', '-'): v for k, v in h.items()}}, b'{}')[0]

    def test_a_jwt_without_the_pages_header_is_refused(self):
        self.assertEqual(self.send(), 401)
        self.assertEqual(self.send(Content_Type='text/plain', Origin='https://evil.example'), 401)
        self.assertEqual(self.send(X_Bosun_Page=''), 401)
        self.assertEqual(self.send(X_Bosun_Page='1'), 404)

    def test_the_origin_where_given_is_the_pages_own(self):
        host = 'bosun.example.com'
        for origin, code in ((f'https://{host}', 404), (f'https://{host.upper()}', 404), ('https://evil.example', 401), ('null', 401), ('', 401),
                             (f'https://{host}.evil.example', 401), (f'https://{host}:444', 401), ('https://evil.example/' + host, 401)):
            self.assertEqual(self.send(X_Bosun_Page='1', Host=host, Origin=origin), code, origin)

    def test_a_preflight_is_not_answered(self):
        for path in ('/api/backend/nope', '/api/stop/builds/7', '/api/pair/new'):
            c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
            c.request('OPTIONS', path, headers={'Origin': 'https://evil.example', 'Access-Control-Request-Method': 'POST',
                                                'Access-Control-Request-Headers': 'x-bosun-page'})
            r = c.getresponse()
            r.read()
            c.close()
            self.assertGreaterEqual(r.status, 400)
            self.assertIsNone(r.getheader('Access-Control-Allow-Origin'))
            self.assertIsNone(r.getheader('Access-Control-Allow-Headers'))

    def test_a_right_token_needs_neither(self):
        for h in ({}, {'Origin': 'https://evil.example'}, {'Cf-Access-Jwt-Assertion': 'x'}):
            self.assertEqual(self.ask('POST', '/api/backend/nope', {'Authorization': 'Bearer sekret', **h}, b'{}')[0], 404, h)

    def test_a_wrong_token_beside_an_owners_jwt_is_let_in(self):
        self.assertEqual(self.act(jwt(), Authorization='Bearer old'), 404)
        self.assertEqual(self.act(jwt(email='guest@example.com'), Authorization='Bearer old'), 401)


@unittest.skipUnless(rsa, 'python3-cryptography is not installed')
class Certs(Base):
    """The team's public keys: fetched from the team's address alone, kept a while, and asked for seldom."""

    def setUp(self):
        super().setUp()
        self.t = 1000.0
        p = mock.patch.object(access, 'clock', lambda: self.t)
        p.start()
        self.addCleanup(p.stop)

    def test_they_are_kept_a_while_and_fetched_again(self):
        for _ in range(3):
            self.assertEqual(self.act(jwt()), 404)
        self.assertEqual(self.fetched, [TEAM])
        self.t += access.KEEP + 1
        self.assertEqual(self.act(jwt()), 404)
        self.assertEqual(self.fetched, [TEAM, TEAM])

    def test_a_key_not_known_asks_again_but_not_each_time(self):
        self.assertEqual(self.act(jwt()), 404)
        self.answer = certs(k2=key('next'))
        for _ in range(5):
            self.assertEqual(self.act(jwt(by='next', head={'kid': 'k2'})), 401)   # just asked
        self.assertEqual(len(self.fetched), 1)
        self.t += access.RETRY + 1
        self.assertEqual(self.act(jwt(by='next', head={'kid': 'k2'})), 404)   # the team turned its key
        for _ in range(5):
            self.assertEqual(self.act(jwt(head={'kid': 'made-up'})), 401)
        self.assertEqual(len(self.fetched), 2)

    def test_a_jwt_not_for_this_page_asks_for_no_key(self):
        for t in ('x.y.z', jwt(aud='other'), jwt(iss='https://evil.example'), jwt(email='guest@example.com'), jwt(head={'alg': 'none'})):
            self.assertEqual(self.act(t), 401)
        self.assertEqual(self.fetched, [])

    def test_where_the_fetch_fails_the_keys_held_count_until_they_are_old(self):
        self.assertEqual(self.act(jwt()), 404)
        self.answer = OSError('down')
        self.t += access.KEEP + 1
        self.assertEqual(self.act(jwt()), 404)
        self.assertEqual(self.act(jwt()), 404)
        self.assertEqual(len(self.fetched), 2)   # the failure is not asked over and over
        self.t += access.MOST
        self.assertEqual(self.act(jwt()), 401)
        self.assertEqual(self.ask('POST', '/api/backend/nope', {'Authorization': 'Bearer sekret'}, b'{}')[0], 404)

    def test_where_it_never_came_the_token_is_asked(self):
        for a in (OSError('down'), b'', b'<html>', b'[]', b'{"keys": 1}', b'{"keys": [1, {"kid": "k1", "kty": "RSA"}]}', b'[' * 60000):
            self.answer = a
            access.KEYS = access.Keys()
            self.assertEqual(self.act(jwt()), 401, a)
        self.assertNotIn('Traceback', self.err.getvalue())

    def test_a_key_that_is_not_for_rs256_is_not_taken(self):
        ks = json.loads(certs(k1=key()))
        for change in ({'kty': 'oct', 'k': 'x'}, {'alg': 'HS256'}, {'use': 'enc'}, {'n': 'AQAB'}, {'e': 'AQ'}):
            self.answer = json.dumps({'keys': [{**ks['keys'][0], **change}]}).encode()
            access.KEYS = access.Keys()
            self.assertEqual(self.act(jwt()), 401, change)

    def test_a_key_too_short_to_trust_is_not_taken(self):
        self.answer = certs(k1=key('short'))
        self.assertEqual(self.act(jwt(by='short')), 401)

    def test_many_at_once_fetch_once(self):
        real, gate = access.fetch, threading.Event()

        def slow(team):
            gate.wait(5)
            return real(team)
        got = []
        with mock.patch.object(access, 'fetch', slow):
            ts = [threading.Thread(target=lambda: got.append(self.act(jwt()))) for _ in range(8)]
            for t in ts:
                t.start()
            time.sleep(0.3)
            gate.set()
            for t in ts:
                t.join(20)
        self.assertEqual((got, self.fetched), ([404] * 8, [TEAM]))

    def test_another_team_is_asked_for_its_own_keys(self):
        self.assertEqual(self.act(jwt()), 404)
        self.env(team='other')
        self.answer = certs(k1=key('other'))
        self.assertEqual(self.act(jwt(iss='https://other.cloudflareaccess.com')), 401)   # signed by the first team's key
        self.assertEqual(self.act(jwt(by='other', iss='https://other.cloudflareaccess.com')), 404)
        self.assertEqual(self.fetched, [TEAM, 'other'])


class Fetch(unittest.TestCase):
    """The fetch itself, against a server of the test's own."""

    @classmethod
    def setUpClass(cls):
        cls.asked = asked = []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                asked.append(self.path)
                if self.path == '/moved':
                    self.send_response(302)
                    self.send_header('Location', '/certs')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                if self.path == '/slow':
                    time.sleep(3)
                data = b'x' * 10 ** 6 if self.path == '/big' else b'{"keys": []}'
                self.send_response(500 if self.path == '/broken' else 200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                with contextlib.suppress(OSError):
                    self.wfile.write(data)
        cls.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.assertIsNotNone(access, 'web/access.py is not there')

    def fetch(self, path):
        self.asked.clear()
        with mock.patch.object(access, 'certs_url', lambda team: f'http://127.0.0.1:{self.srv.server_address[1]}{path}'), \
                mock.patch.object(access, 'TIMEOUT', 0.5):
            return access.fetch(TEAM)

    def test_the_address_is_the_teams_own(self):
        self.assertEqual(access.certs_url('example'), 'https://example.cloudflareaccess.com/cdn-cgi/access/certs')

    def test_it_reads_the_answer_and_follows_no_redirect_nor_waits_nor_takes_too_much(self):
        self.assertEqual(self.fetch('/certs'), b'{"keys": []}')
        for path in ('/moved', '/slow', '/big', '/broken'):
            with self.assertRaises((OSError, ValueError), msg=path):
                self.fetch(path)
            self.assertEqual(self.asked, [path])


BOSUN = '#!/bin/sh\necho "$* | $BOSUN_STOP_FROM" >> "$BOSUN_TEST_ASKED"\necho "stopped $2"\n'
# each act of the page, with a body that is refused once the request is let in; and what it then answers
ACTS = (('POST', '/api/settings', b'[1]', 400), ('POST', '/api/stop/builds/7', b'', 200), ('POST', '/api/stop/long/alice/mate', b'', 200),
        ('POST', '/api/move/sessions/51/before/51', b'', 409), ('POST', '/api/backend/nope', b'{}', 404), ('POST', '/api/long/pin', b'[]', 400),
        ('POST', '/api/long/unpin', b'[]', 400), ('POST', '/api/tracker/nope', b'{}', 404), ('POST', '/api/tracker/brief', b'[]', 400),
        ('POST', '/api/github/repos', b'[]', 400), ('GET', '/api/github/connect', None, 200), ('POST', '/api/push/subscribe', b'{}', 400))


class Acts(Base):
    """Every act asks the one question, and the page is told what its person may do."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        bosun = os.path.join(self.dir, 'bosun')
        with open(bosun, 'w') as f:
            f.write(BOSUN)
        os.chmod(bosun, 0o755)
        self.asked = os.path.join(self.dir, 'asked')
        for p in (mock.patch.object(server, 'BOSUN', bosun), mock.patch.dict(os.environ, {'BOSUN_TEST_ASKED': self.asked})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(on_samples())

    def me(self, **claims):
        return {**PAGE, 'Cf-Access-Jwt-Assertion': jwt(**claims)}

    def test_each_act_is_refused_without_either(self):
        for method, path, body, _ in ACTS:
            for h in ({}, PAGE, {'Authorization': 'Bearer x'}, {'Authorization': 'sekret'}, {**PAGE, 'Cf-Access-Authenticated-User-Email': OWNER}):
                self.assertEqual(self.ask(method, path, h, body), (401, {'error': 'the token is not right'}), (path, h))
        self.assertFalse(os.path.exists(self.asked))

    def test_each_act_takes_the_token_as_before(self):
        for method, path, body, code in ACTS:
            self.assertEqual(self.ask(method, path, {'Authorization': 'Bearer sekret'}, body)[0], code, path)

    @unittest.skipUnless(rsa, 'python3-cryptography is not installed')
    def test_each_act_takes_an_owner_by_access(self):
        for method, path, body, code in ACTS:
            self.assertEqual(self.ask(method, path, self.me(), body)[0], code, path)
            self.assertEqual(self.ask(method, path, self.me(email='guest@example.com'), body)[0], 401, path)
        with open(self.asked) as f:
            self.assertEqual(f.read().splitlines(), ['stop b7 | the page at 127.0.0.1', 'stop l:alice:mate | the page at 127.0.0.1'])

    @unittest.skipUnless(rsa, 'python3-cryptography is not installed')
    def test_with_no_token_set_an_owner_can_act_and_no_one_else(self):
        self.env(token=None)
        for method, path, body, code in ACTS:
            self.assertEqual(self.ask(method, path, self.me(), body)[0], code, path)
            for h in (PAGE, {'Authorization': 'Bearer '}, self.me(email='guest@example.com')):
                got, a = self.ask(method, path, h, body)
                self.assertEqual(got, 403, path)
                self.assertIn('no BOSUN_WEB_TOKEN in ~/.config/bosun/web.env', a['error'])

    @unittest.skipUnless(rsa, 'python3-cryptography is not installed')
    def test_what_the_page_is_told_is_of_the_person_who_asks(self):
        s = {'stop': False, 'x': 1}
        with mock.patch.object(server.HUB, 'get', lambda: (s, 1)):
            for token, who, can in ((None, {}, False), (None, self.me(), True), (None, self.me(email='guest@example.com'), False), ('sekret', {}, True)):
                self.env(token=token)
                s['stop'] = token is not None
                for path in ('/api/settings', '/api/trackers', '/api/push'):
                    self.assertIs(self.ask('GET', path, who)[1]['writable'], can, (path, token))
                self.assertIs(self.ask('GET', '/api/state', who)[1]['stop'], can)
                self.assertIs(self.stream(who)['stop'], can)
            self.assertEqual(s, {'stop': True, 'x': 1})   # the state all share is not changed

    def stream(self, headers):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        try:
            c.request('GET', '/events', headers=headers)
            r = c.getresponse()
            event = None
            while True:
                line = r.readline().decode().strip()
                if line.startswith('event:'):
                    event = line
                elif line.startswith('data:') and event is None:
                    return json.loads(line[5:])
                elif not line:
                    event = None
        finally:
            c.close()

    @unittest.skipUnless(rsa, 'python3-cryptography is not installed')
    def test_the_page_learns_whether_its_person_is_an_owner(self):
        self.assertEqual(self.ask('GET', '/api/who', self.me()), (200, {'owner': True, 'token': True}))
        self.assertEqual(self.ask('GET', '/api/who', self.me(email='guest@example.com')), (200, {'owner': False, 'token': True}))
        self.env(token=None)
        self.assertEqual(self.ask('GET', '/api/who', self.me()), (200, {'owner': True, 'token': False}))
        self.assertEqual(self.ask('GET', '/api/who', {'Cf-Access-Authenticated-User-Email': OWNER}), (200, {'owner': False, 'token': False}))

    def test_one_place_compares_the_token(self):
        with open(os.path.join(WEB, 'server.py'), encoding='utf-8') as f:
            self.assertEqual(f.read().count('token_ok('), 1)

    def test_without_cryptography_the_token_is_asked_and_bosun_says_what_is_missing(self):
        gone = {m: None for m in list(sys.modules) if m.split('.')[0] == 'cryptography'} | {'cryptography': None}
        t = jwt() if rsa else 'e30.e30.AA'
        with mock.patch.dict(sys.modules, gone):
            self.assertEqual(self.act(t), 401)
            self.assertEqual(self.act(t), 401)
            self.assertEqual(self.ask('POST', '/api/backend/nope', {'Authorization': 'Bearer sekret'}, b'{}')[0], 404)
            self.assertEqual(self.ask('GET', '/api/who', {'Cf-Access-Jwt-Assertion': t}), (200, {'owner': False, 'token': True}))
        if rsa:
            self.assertEqual(self.err.getvalue().count('python3-cryptography is not installed'), 1)


if __name__ == '__main__':
    unittest.main()
