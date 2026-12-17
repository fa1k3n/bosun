"""Pairing a device on the home network (#168): a browser that has the token asks for a code, and the browser that opens
its link is given the token, once and within 5 minutes. Over HTTP, of the real Handler; the clock is the test's."""
import json
import threading
import unittest
from unittest import mock

import test_access
from test_access import Base, access, server

BEARER = {'Authorization': 'Bearer sekret'}


class Pair(Base):
    def setUp(self):
        super().setUp()
        self.t = 5000.0
        p = mock.patch.object(access, 'clock', lambda: self.t)
        p.start()
        self.addCleanup(p.stop)

    def new(self, headers=BEARER):
        return self.ask('POST', '/api/pair/new', headers)

    def use(self, code):
        return self.ask('POST', '/api/pair', {'Content-Type': 'application/json'}, json.dumps({'code': code}).encode())

    def test_a_code_gives_the_token_once(self):
        status, a = self.new()
        self.assertEqual((status, a['seconds']), (200, 300))
        self.assertRegex(a['code'], r'^[A-Za-z0-9_-]{22,}$')   # 128 bits or more
        self.assertEqual(self.use(a['code']), (200, {'token': 'sekret'}))
        self.assertEqual(self.use(a['code'])[0], 410)
        self.assertNotEqual(self.new()[1]['code'], a['code'])

    def test_not_after_five_minutes(self):
        a, b = self.new()[1]['code'], self.new()[1]['code']
        self.t += 299
        self.assertEqual(self.use(a)[0], 200)
        self.t += 2
        self.assertEqual(self.use(b)[0], 410)

    def test_a_code_used_one_out_of_time_and_one_made_up_get_the_same_answer(self):
        used, late = self.new()[1]['code'], self.new()[1]['code']
        self.use(used)
        self.t += 301
        got = [self.use(c) for c in (used, late, 'A' * 22, '', 'é', 'x' * 500)]
        self.assertEqual([g[0] for g in got], [410] * 6)
        self.assertEqual(len({g[1]['error'] for g in got}), 1)

    def test_what_is_no_code_is_refused(self):
        for body in (b'', b'{', b'[]', b'{}', b'{"code": 1}', b'{"code": ["x"]}', b'{"code": null}'):
            self.assertEqual(self.ask('POST', '/api/pair', {}, body)[0], 400, body)
        self.assertEqual(self.ask('POST', '/api/pair', {}, b'x' * 5000)[0], 413)
        self.assertEqual(self.ask('GET', '/api/pair?code=x')[0], 404)
        self.assertEqual(self.ask('GET', '/api/pair/new', BEARER)[0], 404)

    def test_only_the_token_makes_one(self):
        for h in ({}, {'Authorization': 'Bearer x'}, {'Authorization': 'sekret'}):
            self.assertEqual(self.new(h), (401, {'error': 'the token is not right'}))
        self.env(token=None)
        self.assertEqual(self.new()[0], 403)   # no token set: nothing to pair

    @unittest.skipUnless(test_access.rsa, 'python3-cryptography is not installed')
    def test_not_a_jwt_alone(self):
        h = {**test_access.PAGE, 'Cf-Access-Jwt-Assertion': test_access.jwt()}
        self.assertEqual(self.ask('POST', '/api/backend/nope', h, b'{}')[0], 404)   # an owner
        self.assertEqual(self.new(h)[0], 401)

    def test_many_at_once_get_the_token_once(self):
        code, got, gate = self.new()[1]['code'], [], threading.Barrier(12)

        def one():
            gate.wait(10)
            got.append(self.use(code)[0])
        ts = [threading.Thread(target=one) for _ in range(12)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(20)
        self.assertEqual(sorted(got), [200] + [410] * 11)

    def test_a_code_used_while_another_is_made_is_not_alive_again(self):
        # new() takes the codes alive into a new table; one used meanwhile would come back with it, but for the lock
        pairs, entered, used = access.PAIRS, threading.Event(), threading.Event()
        code, got = pairs.new('sekret'), []

        class Slow(dict):
            def items(self):
                out = list(super().items())
                entered.set()
                used.wait(1)   # with the lock, use() waits for new(), and this runs out
                return out
        pairs.codes = Slow(pairs.codes)
        making = threading.Thread(target=pairs.new, args=('sekret',))
        making.start()
        self.assertTrue(entered.wait(10))
        got.append(pairs.use(code, 'sekret'))
        used.set()
        making.join(10)
        got.append(pairs.use(code, 'sekret'))
        self.assertEqual(got, [True, False])

    def test_few_are_alive_at_once_and_the_oldest_goes(self):
        codes = [self.new()[1]['code'] for _ in range(access.PAIR_MOST + 1)]
        self.assertLessEqual(access.PAIR_MOST, 8)
        self.assertEqual([self.use(c)[0] for c in codes], [410] + [200] * access.PAIR_MOST)

    def test_a_code_dies_with_the_token_it_was_made_with(self):
        code = self.new()[1]['code']
        self.env(token='changed')   # the owner turned it, to shut a device out
        self.assertEqual(self.use(code)[0], 410)

    def test_it_is_held_in_memory_as_a_hash_and_is_in_no_log_and_no_state(self):
        with mock.patch.object(server.Handler, 'log_message', server.BaseHTTPRequestHandler.log_message):
            code = self.new()[1]['code']   # what a server that logs its requests would write
            self.assertNotIn(code, repr(vars(access.PAIRS)))
            self.assertEqual(self.ask('GET', '/api/settings')[0], 200)
            settings = json.dumps(self.ask('GET', '/api/settings')[1])
            self.use(code), self.use(code), self.ask('POST', '/api/pair', {}, b'{"code": "' + code.encode())
        out = self.err.getvalue()
        self.assertIn('POST /api/pair ', out)
        for secret in (code, 'sekret'):
            self.assertNotIn(secret, out + settings)


if __name__ == '__main__':
    unittest.main()
