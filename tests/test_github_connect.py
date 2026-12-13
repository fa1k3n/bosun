"""Connect with GitHub (#132): the device flow, as gh auth login --web does it, with gh's active account kept; the
accounts and their scopes; the repositories an account sees; Disconnect. Every call of gh goes through web/github.py's
run. gh is a stand-in here, first on PATH, that keeps its accounts in a file of the test's own and prints what the real
one would: nothing of a test reaches GitHub, and no real account is touched."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from helpers import CONFIG

import github  # noqa: E402
import server  # noqa: E402

# The stand-in: its state is $GH_STANDIN/state.json, and each call is a line of $GH_STANDIN/calls (its words, and
# whether GH_TOKEN, GH_BROWSER and BROWSER were set for it).
STAND_IN = r'''#!/usr/bin/env python3
import json, os, sys, time
d = os.environ['GH_STANDIN']
a = sys.argv[1:]
with open(os.path.join(d, 'calls'), 'a') as f:
    f.write(json.dumps({'argv': a, 'GH_TOKEN': os.environ.get('GH_TOKEN'), 'GH_BROWSER': os.environ.get('GH_BROWSER'),
                        'BROWSER': os.environ.get('BROWSER')}) + '\n')
p = os.path.join(d, 'state.json')
st = json.load(open(p))
def save():
    json.dump(st, open(p, 'w'))
def flag(name):
    return a[a.index(name) + 1] if name in a else None
if a[:2] == ['auth', 'status']:
    hosts = [{'state': 'success', 'active': x['login'] == st.get('active'), 'host': 'github.com', 'login': x['login'],
              'tokenSource': 'keyring', 'scopes': x['scopes'], 'gitProtocol': 'ssh'} for x in st['accounts']]
    print(json.dumps({'hosts': {'github.com': hosts} if hosts else {}}))
    sys.exit(0 if hosts else 1)
if a[:3] == ['config', 'get', 'git_protocol']:
    print(st.get('protocol', 'ssh'))
    sys.exit(0)
if a[:2] == ['auth', 'login']:
    lg = st['login']
    sys.stderr.write('! First copy your one-time code: ABCD-1234\n')
    sys.stderr.write('Open this URL to continue in your web browser: https://github.com/login/device\n')
    sys.stderr.write('a line of gh that is never shown: gho_SECRET_LOGIN\n')
    sys.stderr.flush()
    time.sleep(lg.get('wait', 0.2))
    if lg['mode'] == 'hang':
        time.sleep(60)
    if lg['mode'] == 'fail':
        sys.stderr.write('error: gho_SECRET_FAIL\n')
        sys.exit(1)
    st = json.load(open(p))
    if not any(x['login'] == lg['as'] for x in st['accounts']):
        st['accounts'].append({'login': lg['as'], 'scopes': 'gist, read:org, repo, workflow'})
    st['active'] = lg['as']
    save()
    sys.stderr.write('Logged in as ' + lg['as'] + '\n')
    sys.exit(0)
if a[:2] == ['auth', 'switch']:
    u = flag('--user')
    if not any(x['login'] == u for x in st['accounts']):
        sys.exit(1)
    st['active'] = u
    save()
    sys.exit(0)
if a[:2] == ['auth', 'logout']:
    u = flag('--user')
    st['accounts'] = [x for x in st['accounts'] if x['login'] != u]
    if st.get('active') == u:
        st['active'] = st['accounts'][0]['login'] if st['accounts'] else None
    save()
    sys.exit(0)
if a[:2] == ['auth', 'token']:
    print('gho_TOKEN_' + flag('--user'))
    sys.exit(0)
if a[:1] == ['api']:
    t = os.environ.get('GH_TOKEN', '')
    if not t.startswith('gho_TOKEN_'):
        sys.exit(4)
    for r in st['repos'].get(t[len('gho_TOKEN_'):], []):
        print(r)
    sys.exit(0)
sys.exit(2)
'''


class StandIn(unittest.TestCase):
    """A stand-in gh first on PATH, with the accounts given, and the token of the page set."""
    accounts = [{'login': 'owner', 'scopes': 'gist, read:org, repo'}]
    active = 'owner'

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='bosun-gh-')
        with open(os.path.join(self.dir, 'gh'), 'w') as f:
            f.write(STAND_IN)
        os.chmod(os.path.join(self.dir, 'gh'), 0o755)
        self.state({'accounts': [dict(x) for x in self.accounts], 'active': self.active,
                    'login': {'mode': 'ok', 'as': 'the-bot', 'wait': 0.2},
                    'repos': {'the-bot': ['example/bosun', 'example/watchbill', 'not a repo'], 'owner': ['owner/x']}})
        e = mock.patch.dict(os.environ, {'PATH': self.dir + os.pathsep + os.environ['PATH'], 'GH_STANDIN': self.dir,
                                         'GH_TOKEN': 'gho_FROM_THE_SERVERS_ENV'})
        e.start()
        self.addCleanup(e.stop)
        self.addCleanup(shutil.rmtree, self.dir)
        self.flow = github.Flow()
        self.addCleanup(self.flow.cancel)

    def state(self, st=None):
        p = os.path.join(self.dir, 'state.json')
        if st is not None:
            with open(p, 'w') as f:
                json.dump(st, f)
        with open(p) as f:
            return json.load(f)

    def login(self, **lg):
        st = self.state()
        st['login'].update(lg)
        self.state(st)

    def calls(self):
        try:
            with open(os.path.join(self.dir, 'calls')) as f:
                return [json.loads(x) for x in f]
        except OSError:
            return []

    def wait_for(self, states, flow=None, limit=10):
        flow = flow or self.flow
        end = time.time() + limit
        while time.time() < end:
            s = flow.status()
            if s['state'] in states:
                return s
            time.sleep(0.05)
        self.fail(f'the flow is {flow.status()}, not {states}')


class Accounts(StandIn):
    accounts = [{'login': 'owner', 'scopes': 'gist, read:org, repo'},
                {'login': 'the-bot', 'scopes': "'repo', 'workflow'"}]

    def test_the_accounts_their_scopes_and_the_active_one(self):
        got, err = github.accounts()
        self.assertIsNone(err)
        self.assertEqual(got, [{'login': 'owner', 'active': True, 'state': 'success', 'scopes': ['gist', 'read:org', 'repo']},
                               {'login': 'the-bot', 'active': False, 'state': 'success', 'scopes': ['repo', 'workflow']}])

    def test_with_none_logged_in_there_are_none(self):
        self.state({**self.state(), 'accounts': [], 'active': None})
        self.assertEqual(github.accounts(), ([], None))

    def test_gh_is_asked_without_the_token_of_the_servers_environment(self):
        github.accounts()
        c, = self.calls()
        self.assertEqual(c['argv'], ['auth', 'status', '--hostname', 'github.com', '--json', 'hosts'])
        self.assertIsNone(c['GH_TOKEN'])

    def test_the_repositories_an_account_sees_with_its_token_only_in_a_child_shell(self):
        self.assertEqual(github.repos('the-bot'), (['example/bosun', 'example/watchbill'], None))
        token_call, api_call = self.calls()
        self.assertEqual(token_call['argv'], ['auth', 'token', '--hostname', 'github.com', '--user', 'the-bot'])
        self.assertEqual(api_call['argv'], ['api', '--paginate', 'user/repos?per_page=100', '--jq', '.[].full_name'])
        self.assertEqual(api_call['GH_TOKEN'], 'gho_TOKEN_the-bot')   # set in the child shell alone

    def test_a_bad_account_is_refused_before_gh_runs(self):
        for a in ('', '-x', 'a b', 'a;b', '$(x)'):
            self.assertEqual(github.repos(a)[0], None, a)
        self.assertEqual(self.calls(), [])

    def test_disconnect_logs_the_account_out_and_says_which_is_active(self):
        got, err = github.logout('owner')
        self.assertIsNone(err)
        self.assertEqual([(a['login'], a['active']) for a in got], [('the-bot', True)])
        self.assertEqual(self.calls()[0]['argv'], ['auth', 'logout', '--hostname', 'github.com', '--user', 'owner'])


class Flow(StandIn):
    def test_the_code_and_the_link_and_nothing_else_of_gh(self):
        ok, why = self.flow.start()
        self.assertTrue(ok, why)
        s = self.wait_for(('waiting', 'done'))
        self.assertEqual((s['code'], s['url']), ('ABCD-1234', 'https://github.com/login/device'))
        s = self.wait_for(('done',))
        self.assertNotIn('gho_', json.dumps(s))
        self.assertEqual(s['account'], 'the-bot')

    def test_gh_is_started_as_the_web_flow_with_no_browser_and_the_hosts_protocol_kept(self):
        self.flow.start()
        self.wait_for(('done',))
        login = next(c for c in self.calls() if c['argv'][:2] == ['auth', 'login'])
        self.assertEqual(login['argv'], ['auth', 'login', '--hostname', 'github.com', '--git-protocol', 'ssh', '--web',
                                         '--skip-ssh-key'])
        self.assertEqual((login['GH_BROWSER'], login['BROWSER'], login['GH_TOKEN']), ('true', 'true', None))

    def test_the_active_account_is_switched_back(self):
        self.flow.start()
        s = self.wait_for(('done',))
        st = self.state()
        self.assertEqual(st['active'], 'owner')
        self.assertEqual([a['login'] for a in st['accounts']], ['owner', 'the-bot'])
        self.assertEqual((s['account'], s['active']), ('the-bot', 'owner'))
        self.assertIn(['auth', 'switch', '--hostname', 'github.com', '--user', 'owner'], [c['argv'] for c in self.calls()])

    def test_the_same_account_again_switches_nothing(self):
        self.login(**{'as': 'owner'})
        self.flow.start()
        s = self.wait_for(('done',))
        self.assertEqual((s['account'], s['active']), ('owner', 'owner'))
        self.assertNotIn('switch', [c['argv'][1] for c in self.calls()])

    def test_one_flow_at_a_time(self):
        self.login(mode='hang')
        self.assertTrue(self.flow.start()[0])
        self.wait_for(('waiting',))
        ok, why = self.flow.start()
        self.assertFalse(ok)
        self.assertIn('under way', why)

    def test_cancel_kills_it(self):
        self.login(mode='hang')
        self.flow.start()
        self.wait_for(('waiting',))
        self.flow.cancel()
        s = self.wait_for(('cancelled',))
        self.assertIsNone(s.get('code'))
        self.assertEqual(self.state()['active'], 'owner')

    def test_a_failure_says_a_short_reason_never_ghs_output(self):
        self.login(mode='fail')
        self.flow.start()
        s = self.wait_for(('failed',))
        self.assertEqual(s['error'], 'gh ended with status 1: the sign-in was not completed')
        self.assertNotIn('gho_', json.dumps(s))

    def test_it_times_out(self):
        self.login(mode='hang')
        with mock.patch.object(github, 'DEVICE_TIMEOUT', 1):
            self.flow.start()
            s = self.wait_for(('timed out',), limit=15)
        self.assertIn('15 minutes', s['error'])

    def test_no_call_shows_a_token(self):
        seen = []
        real = github.run

        def spy(argv, **kw):
            seen.append(list(argv))
            return real(argv, **kw)
        with mock.patch.object(github, 'run', spy):
            self.flow.start()
            self.wait_for(('done',))
            github.accounts()
            r = github.repos('the-bot')
            github.logout('the-bot')
        self.assertTrue(seen)
        for argv in seen:
            self.assertNotIn('--show-token', ' '.join(argv))
            self.assertNotIn('-t', argv)
            self.assertNotEqual(argv[:3], ['gh', 'auth', 'token'])   # its output is read only by a child shell
        self.assertNotIn('gho_', json.dumps(r))

    def test_run_refuses_a_call_that_would_show_a_token(self):
        for argv in (['gh', 'auth', 'status', '--show-token'], ['gh', 'auth', 'status', '-t'], ['gh', 'auth', 'token'],
                     ['sh', '-c', 'gh auth token'], ['curl', 'x']):
            with self.assertRaises(ValueError, msg=argv):
                github.run(argv)


class Page(StandIn):
    """The page's endpoints of Connect with GitHub, each changing one with the token."""

    @classmethod
    def setUpClass(cls):
        cls.srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        super().setUp()
        p = mock.patch.object(server, 'FLOW', self.flow)
        p.start()
        self.addCleanup(p.stop)
        server.ACCOUNTS.update(t=0)

    def token(self, t='sekret'):
        f = os.path.join(CONFIG, 'web.env')
        with open(f, 'w') as h:
            h.write(f'BOSUN_WEB_TOKEN={t}\n')
        self.addCleanup(os.remove, f)

    def ask(self, method, path, body=None, auth='Bearer sekret'):
        req = urllib.request.Request(f'http://127.0.0.1:{self.srv.server_address[1]}{path}', method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={'Authorization': auth} if auth else {})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_the_accounts_are_read_without_the_token(self):
        code, a = self.ask('GET', '/api/github/accounts', auth=None)
        self.assertEqual(code, 200)
        self.assertEqual(a['accounts'][0]['login'], 'owner')
        self.assertEqual(a['active'], 'owner')

    def test_each_change_needs_the_token(self):
        for method, path, body in (('POST', '/api/github/connect', {}), ('GET', '/api/github/connect', None),
                                   ('POST', '/api/github/cancel', {}), ('POST', '/api/github/repos', {'account': 'owner'}),
                                   ('POST', '/api/github/disconnect', {'account': 'owner'})):
            self.assertEqual(self.ask(method, path, body)[0], 403, path)
        self.token()
        self.assertEqual(self.ask('POST', '/api/github/connect', {}, 'Bearer wrong')[0], 401)
        self.assertEqual([c for c in self.calls() if c['argv'][:2] != ['auth', 'status']], [])

    def test_connect_then_its_status_then_the_repositories(self):
        self.token()
        code, s = self.ask('POST', '/api/github/connect', {})
        self.assertEqual(code, 202, s)
        end = time.time() + 10
        while s['state'] != 'done' and time.time() < end:
            time.sleep(0.1)
            s = self.ask('GET', '/api/github/connect')[1]
        self.assertEqual((s['state'], s['account'], s['active']), ('done', 'the-bot', 'owner'))
        self.assertEqual(self.ask('POST', '/api/github/repos', {'account': 'the-bot'}),
                         (200, {'account': 'the-bot', 'repos': ['example/bosun', 'example/watchbill']}))
        self.assertEqual(self.ask('POST', '/api/github/repos', {'account': 'a b'})[0], 400)

    def test_a_second_connect_is_refused(self):
        self.token()
        self.login(mode='hang')
        self.assertEqual(self.ask('POST', '/api/github/connect', {})[0], 202)
        self.wait_for(('waiting',))
        self.assertEqual(self.ask('POST', '/api/github/connect', {})[0], 409)
        self.assertEqual(self.ask('POST', '/api/github/cancel', {})[0], 200)
        self.wait_for(('cancelled',))

    def test_disconnect(self):
        self.token()
        code, a = self.ask('POST', '/api/github/disconnect', {'account': 'owner'})
        self.assertEqual(code, 200, a)
        self.assertEqual((a['accounts'], a['active']), ([], None))
        self.assertEqual(self.ask('POST', '/api/github/disconnect', {'account': '--all'})[0], 400)


if __name__ == '__main__':
    unittest.main()
