"""Settings → Trackers (#132) on the server: the trackers and what is left out of their file (GET /api/trackers); their
changes, which run bosun tracker with the token, checked here first (POST /api/tracker/<add|set|remove>); a tracker's
brief, read and written (/api/tracker/brief), only inside the config folder, with a dated copy of the text before; the
account connected for a tracker (its key account). bosun is a stand-in that writes what it was asked to a file."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from helpers import WEB

import server  # noqa: E402
import trackers  # noqa: E402

FILE = ('watchbill.tracker=example/watchbill\nwatchbill.label=issue\nwatchbill.brief=enqueue.md\n'
        'bosun.tracker=example/bosun\nbosun.account=owner\n'
        'far.tracker=example/far\nfar.brief=/etc/far.md\n'
        'bad.tracker=example/bad\nbad.issues=maybe\n')
STAND_IN = ('#!/bin/sh\necho "$*" >> "$BOSUN_TEST_ASKED"\n'
            '[ "$3" = nowhere ] && { echo "bosun tracker: no tracker nowhere" >&2; exit 2; }\necho "did $2 $3"\n')


class Config(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='bosun-trackers-page-')
        e = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.dir, 'BOSUN_BOT': 'the-bot'})
        e.start()
        self.addCleanup(e.stop)
        self.addCleanup(shutil.rmtree, self.dir)
        with open(os.path.join(self.dir, 'trackers'), 'w') as f:
            f.write(FILE)


class Account(Config):
    def test_the_account_is_the_bot_where_none_is_set(self):
        by = {t['name']: t for t in trackers.read()[0]}
        self.assertEqual((by['bosun']['account'], by['watchbill']['account']), ('owner', 'the-bot'))

    def test_an_account_is_letters_digits_and_dashes(self):
        self.assertIsNone(trackers.refusal('account', 'fa1k3n-bot'))
        self.assertIsNotNone(trackers.refusal('account', 'a b'))

    def test_bosun_tracker_set_account(self):
        r = subprocess.run([sys.executable, os.path.join(WEB, 'trackers.py'), 'set', 'watchbill', 'account=fa1k3n'],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual({t['name']: t for t in trackers.read()[0]}['watchbill']['account'], 'fa1k3n')


class Server(Config):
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
        self.asked = os.path.join(self.dir, 'asked')
        bosun = os.path.join(self.dir, 'bosun')
        with open(bosun, 'w') as f:
            f.write(STAND_IN)
        os.chmod(bosun, 0o755)
        p = mock.patch.multiple(server, BOSUN=bosun, STOP_ANSWER=5)
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {'BOSUN_TEST_ASKED': self.asked})
        e.start()
        self.addCleanup(e.stop)

    def token(self, t='sekret'):
        with open(os.path.join(self.dir, 'web.env'), 'w') as h:
            h.write(f'BOSUN_WEB_TOKEN={t}\n')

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

    def asked_(self):
        try:
            with open(self.asked) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def brief(self, name):
        return os.path.join(self.dir, name)


class List(Server):
    def test_the_trackers_and_what_is_left_out(self):
        code, d = self.ask('GET', '/api/trackers', auth=None)
        self.assertEqual(code, 200)
        self.assertEqual([t['name'] for t in d['trackers']], ['watchbill', 'bosun', 'far'])
        self.assertEqual(d['left_out'], ['tracker bad is left out: line 9: issues: on or off, not maybe'])
        self.assertEqual((d['path'], d['writable']), (os.path.join(self.dir, 'trackers'), False))
        w = d['trackers'][0]
        self.assertEqual((w['tracker'], w['label'], w['account'], w['builds_in'], w['issues']),
                         ('example/watchbill', 'issue', 'the-bot', ['example/watchbill'], True))
        self.assertEqual((w['brief'], w['brief_there'], w['brief_here']), (self.brief('enqueue.md'), False, True))
        self.assertFalse(d['trackers'][2]['brief_here'])   # /etc/far.md: not in the config folder
        self.token()
        self.assertTrue(self.ask('GET', '/api/trackers', auth=None)[1]['writable'])


class Change(Server):
    def test_the_token_is_needed(self):
        self.assertEqual(self.ask('POST', '/api/tracker/remove', {'name': 'bosun'})[0], 403)
        self.token()
        self.assertEqual(self.ask('POST', '/api/tracker/remove', {'name': 'bosun'}, 'Bearer wrong')[0], 401)
        self.assertEqual(self.asked_(), [])

    def test_each_word_runs_bosun_tracker(self):
        self.token()
        self.assertEqual(self.ask('POST', '/api/tracker/set', {'name': 'bosun', 'set': {'issues': 'off', 'needs': 'podman'}}),
                         (200, {'message': 'did set bosun'}))
        self.assertEqual(self.ask('POST', '/api/tracker/remove', {'name': 'bosun'}), (200, {'message': 'did remove bosun'}))
        self.assertEqual(self.ask('POST', '/api/tracker/set', {'name': 'bosun', 'set': {'command': 'my-agent --brief {brief}'}}),
                         (200, {'message': 'did set bosun'}))
        self.assertEqual(self.asked_(), ['tracker set bosun issues=off needs=podman', 'tracker remove bosun',
                                         'tracker set bosun command=my-agent --brief {brief}'])

    def test_add_from_the_repositories_picked_sets_where_it_is_built_and_its_account(self):
        self.token()
        code, a = self.ask('POST', '/api/tracker/add', {'repo': 'example/vsc', 'set': {'builds_in': 'example/vsc,example/x',
                                                                                         'account': 'the-bot'}})
        self.assertEqual(code, 200, a)
        self.assertEqual(self.asked_(), ['tracker add example/vsc',
                                         'tracker set vsc builds_in=example/vsc,example/x account=the-bot'])
        self.ask('POST', '/api/tracker/add', {'repo': 'example/Other.Repo', 'name': 'other'})
        self.assertEqual(self.asked_()[2:], ['tracker add example/Other.Repo other'])

    def test_anything_else_is_refused_before_bosun_runs(self):
        self.token()
        self.assertEqual(self.ask('POST', '/api/tracker/list', {'name': 'bosun'})[0], 404)
        for body in ({'name': 'Bo sun'}, {}, ['bosun'], {'name': 'bosun', 'set': {'issues': 'maybe'}},
                     {'name': 'bosun', 'set': {'needs': 'a\nb'}}, {'name': 'bosun', 'set': {}},
                     {'name': 'bosun', 'set': {'brief': '/etc/passwd'}}, {'name': 'bosun', 'set': {'tracker': 'a/b'}},
                     {'name': 'bosun', 'set': {'colour': 'red'}}, {'name': 'bosun', 'set': {'mate': 'on'}},
                     {'name': 'bosun', 'set': {'command': 'a\nb'}}, {'name': 'bosun', 'set': {'command': ''}}):
            self.assertEqual(self.ask('POST', '/api/tracker/set', body)[0], 400, body)
        for body in ({'repo': 'nope'}, {'repo': 'a/b', 'name': 'B'}, {'repo': 'a/b', 'set': {'label': 'x y'}}):
            self.assertEqual(self.ask('POST', '/api/tracker/add', body)[0], 400, body)
        self.assertEqual(self.asked_(), [])
        self.assertEqual(self.ask('POST', '/api/tracker/remove', {'name': 'nowhere'}),
                         (400, {'error': 'bosun tracker: no tracker nowhere'}))


class Brief(Server):
    def test_a_brief_not_there_yet_is_shown_empty(self):
        self.assertEqual(self.ask('GET', '/api/tracker/brief?name=bosun', auth=None),
                         (200, {'name': 'bosun', 'path': self.brief('briefs/bosun.md'), 'there': False, 'here': True,
                                'text': ''}))

    def test_it_is_read(self):
        with open(self.brief('enqueue.md'), 'w') as f:
            f.write('Take #{n} of {repo}.\n')
        self.assertEqual(self.ask('GET', '/api/tracker/brief?name=watchbill', auth=None)[1]['text'], 'Take #{n} of {repo}.\n')

    def test_saving_creates_it_with_the_token(self):
        body = {'name': 'bosun', 'text': 'Take #{n}.\n'}
        self.assertEqual(self.ask('POST', '/api/tracker/brief', body)[0], 403)
        self.token()
        self.assertEqual(self.ask('POST', '/api/tracker/brief', body, 'Bearer wrong')[0], 401)
        code, a = self.ask('POST', '/api/tracker/brief', body)
        self.assertEqual(code, 200, a)
        with open(self.brief('briefs/bosun.md')) as f:
            self.assertEqual(f.read(), 'Take #{n}.\n')
        self.assertEqual(os.listdir(self.brief('briefs')), ['bosun.md'])   # nothing before it: no copy, no temp file

    def test_saving_keeps_a_dated_copy_of_the_text_before(self):
        self.token()
        with open(self.brief('enqueue.md'), 'w') as f:
            f.write('old\n')
        self.assertEqual(self.ask('POST', '/api/tracker/brief', {'name': 'watchbill', 'text': 'new\n'})[0], 200)
        self.assertEqual(self.ask('POST', '/api/tracker/brief', {'name': 'watchbill', 'text': 'newer\n'})[0], 200)
        copies = sorted(f for f in os.listdir(self.dir) if f.startswith('enqueue.md.'))
        self.assertEqual(len(copies), 2, copies)
        for c in copies:
            self.assertRegex(c, r'^enqueue\.md\.\d{14}(-\d+)?$')
        texts = []
        for c in copies:
            with open(os.path.join(self.dir, c)) as f:
                texts.append(f.read())
        self.assertEqual(sorted(texts), ['new\n', 'old\n'])
        with open(self.brief('enqueue.md')) as f:
            self.assertEqual(f.read(), 'newer\n')

    def test_the_same_text_writes_nothing(self):
        self.token()
        with open(self.brief('enqueue.md'), 'w') as f:
            f.write('same\n')
        self.assertEqual(self.ask('POST', '/api/tracker/brief', {'name': 'watchbill', 'text': 'same\n'})[0], 200)
        self.assertEqual([f for f in os.listdir(self.dir) if f.startswith('enqueue.md')], ['enqueue.md'])

    def test_only_inside_the_config_folder(self):
        self.token()
        self.assertEqual(self.ask('GET', '/api/tracker/brief?name=far', auth=None),
                         (200, {'name': 'far', 'path': '/etc/far.md', 'there': None, 'here': False, 'text': None}))
        self.assertEqual(self.ask('POST', '/api/tracker/brief', {'name': 'far', 'text': 'x'})[0], 400)
        # a link in the config folder that leads out of it is refused too
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside)
        os.symlink(outside, self.brief('briefs'))
        self.assertEqual(self.ask('POST', '/api/tracker/brief', {'name': 'bosun', 'text': 'x'})[0], 400)
        self.assertEqual(self.ask('GET', '/api/tracker/brief?name=bosun', auth=None)[1]['here'], False)
        self.assertEqual(os.listdir(outside), [])

    def test_anything_else_is_refused(self):
        self.token()
        for body in ({'name': 'nowhere', 'text': 'x'}, {'name': 'bosun'}, {'name': 'bosun', 'text': 3}, ['bosun'],
                     {'name': 'bad', 'text': 'x'}):
            self.assertIn(self.ask('POST', '/api/tracker/brief', body)[0], (400, 404), body)
        self.assertEqual(self.ask('GET', '/api/tracker/brief?name=nowhere', auth=None)[0], 404)
        self.assertFalse(os.path.exists(self.brief('briefs')))


class JobOfATracker(unittest.TestCase):
    """The page links a job to its own tracker (#132); kept from test_trackers_mate.py when the First Mate left (#143)."""
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, 'trackers'), 'w') as f:
            f.write('watchbill.tracker=example/watchbill\nwatchbill.label=issue\nbosun.tracker=example/bosun\n')
        self.env = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.dir})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir)

    def test_a_job_of_a_tracker_carries_its_tracker_and_its_issues_link(self):
        for label, want in (('issue-5', ('example/watchbill', 'https://github.com/example/watchbill/issues/5')),
                            ('plan-5', ('example/watchbill', 'https://github.com/example/watchbill/issues/5')),
                            ('issue-5/suite', ('example/watchbill', 'https://github.com/example/watchbill/issues/5')),
                            ('bosun-12', ('example/bosun', 'https://github.com/example/bosun/issues/12')),
                            ('bosun-12/suite', ('example/bosun', 'https://github.com/example/bosun/issues/12')),
                            ('look-727', (None, None))):
            self.assertEqual(server.tracker_of(label), want, label)


if __name__ == '__main__':
    unittest.main()
