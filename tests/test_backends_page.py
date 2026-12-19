"""Backends on the page (#126): the state's list of backends, each with its slots in use, what it has, its latest check
and the jobs placed there; each running job's backend; and the page's changes of them, which run bosun backend with the
token. On the samples, at a fixed now; bosun is a stand-in that writes what it was asked to a file."""
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from helpers import CONFIG, NOW, on_samples, server

FILE = 'nuc.host=local\nnuc.sessions=2\nnuc.builds=1\nlaptop.host=me@laptop\nlaptop.has=quiet\n'
CHECK = {'t': NOW - 60, 'reachable': True, 'wb': 'wb 0.14.0', 'matches': True, 'os': 'fedora 45',
         'found': ['podman', 'claude'], 'load': 0.2, 'cores': 4}


class State(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.root, 'backends', 'laptop'))
        os.makedirs(os.path.join(cls.root, 'backends', 'placed'))
        with open(os.path.join(cls.root, 'backends', 'laptop', f'check-{NOW - 60}.json'), 'w') as f:
            json.dump(CHECK, f)
        with open(os.path.join(cls.root, 'backends', 'placed', f's49.{NOW - 3600}'), 'w') as f:
            f.write('laptop\n')
        p = os.path.join(CONFIG, 'backends')
        with open(p, 'w') as f:
            f.write(FILE)
        back = on_samples()
        try:
            server.BACKENDS_ROOT = cls.root
            with mock.patch('time.time', return_value=NOW):
                cls.s = server.collect()
        finally:
            back()
            os.remove(p)
        cls.by = {b['name']: b for b in cls.s['backends']}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root)

    def test_in_the_files_order(self):
        self.assertEqual([b['name'] for b in self.s['backends']], ['nuc', 'laptop'])

    def test_a_backend_over_ssh(self):
        self.assertEqual(self.by['laptop'], {
            'name': 'laptop', 'host': 'me@laptop', 'reached_by': 'me@laptop', 'local': False, 'available': 'reachable',
            'drain': False, 'sessions': {'slots': 1, 'used': 1}, 'builds': {'slots': 0, 'used': 0},
            'build_memory_gb': 6, 'has': {'found': ['fedora 45', 'podman', 'claude'], 'added': ['quiet']},
            'checkouts': '/var/tmp', 'checkout': '/var/tmp/watchbill',
            'check': {'t': NOW - 60, 'reachable': True, 'wb': 'wb 0.14.0', 'matches': True, 'os': 'fedora 45',
                      'load': 0.2, 'cores': 4},
            'state': 'online', 'jobs': [{'queue': 'sessions', 'id': 49, 'label': 'issue-11'}],
            # its own, set for it (#189): no plans (the queue is this machine's), what it keeps back, its warnings
            'plans': None, 'what_fits': [], 'reserve': {'memory_gb': 4, 'cores': 1},
            'warn': {'load_pct': 90, 'available_pct': 15, 'swapin_per_s': 100}, 'warning': None})

    def test_this_machine(self):
        nuc = self.by['nuc']
        self.assertEqual((nuc['local'], nuc['host'], nuc['reached_by'], nuc['available'], nuc['state'], nuc['check']),
                         (True, None, 'this machine', 'always', 'unchecked', None))
        self.assertEqual((nuc['sessions'], nuc['builds']), ({'slots': 2, 'used': 1}, {'slots': 1, 'used': 1}))
        self.assertEqual(nuc['jobs'], [{'queue': 'sessions', 'id': 50, 'label': 'issue-12'},
                                       {'queue': 'builds', 'id': 7, 'label': 'issue-11/suite'}])

    def test_each_running_job_says_its_backend(self):
        by = {(r['queue'], r['id']): r.get('backend') for r in self.s['running']}
        self.assertEqual((by[('sessions', 49)], by[('sessions', 50)], by[('builds', 7)], by[('plans', 3)]),
                         ('laptop', 'nuc', 'nuc', 'nuc'))

    def test_with_no_file_one_backend_named_by_this_host(self):
        back = on_samples()
        try:
            server.BACKENDS_ROOT = self.root
            with mock.patch('time.time', return_value=NOW):
                s = server.collect()
        finally:
            back()
        b, = s['backends']
        self.assertEqual((b['name'], b['local'], b['available']), (server.ssh_host(), True, 'always'))
        self.assertEqual(sorted((j['queue'], j['id']) for j in b['jobs']), [('builds', 7), ('sessions', 49), ('sessions', 50)])


STAND_IN = '#!/bin/sh\necho "$*" >> "$BOSUN_TEST_ASKED"\n[ "$3" = nowhere ] && { echo "bosun backend: no backend nowhere" >&2; exit 2; }\necho "did $2 $3"\n'


class Change(unittest.TestCase):
    """POST /api/backend/<add|set|drain|check|remove> runs bosun backend, only with the token, as Stop does."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.asked = os.path.join(cls.dir, 'asked')
        cls.bosun = os.path.join(cls.dir, 'bosun')
        with open(cls.bosun, 'w') as f:
            f.write(STAND_IN)
        os.chmod(cls.bosun, 0o755)
        cls.srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.dir)

    def setUp(self):
        p = mock.patch.multiple(server, BOSUN=self.bosun, STOP_ANSWER=5)
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {'BOSUN_TEST_ASKED': self.asked})
        e.start()
        self.addCleanup(e.stop)
        if os.path.exists(self.asked):
            os.remove(self.asked)

    def token(self, t):
        f = os.path.join(CONFIG, 'web.env')
        with open(f, 'w') as h:
            h.write(f'BOSUN_WEB_TOKEN={t}\n')
        self.addCleanup(os.remove, f)

    def post(self, path, body, auth='Bearer sekret'):
        req = urllib.request.Request(f'http://127.0.0.1:{self.srv.server_address[1]}{path}',
                                     data=json.dumps(body).encode(), method='POST',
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

    def test_the_token_is_needed(self):
        self.assertEqual(self.post('/api/backend/drain', {'name': 'laptop'})[0], 403)
        self.token('sekret')
        self.assertEqual(self.post('/api/backend/drain', {'name': 'laptop'}, 'Bearer wrong')[0], 401)
        self.assertEqual(self.asked_(), [])

    def test_each_word_runs_bosun_backend(self):
        self.token('sekret')
        self.assertEqual(self.post('/api/backend/add', {'name': 'laptop', 'host': 'me@laptop'}),
                         (200, {'message': 'did add laptop'}))
        self.assertEqual(self.post('/api/backend/set', {'name': 'laptop', 'set': {'sessions': 2, 'has': 'quiet,gpu'}}),
                         (200, {'message': 'did set laptop'}))
        for w in ('drain', 'check', 'remove'):
            self.assertEqual(self.post(f'/api/backend/{w}', {'name': 'laptop'}), (200, {'message': f'did {w} laptop'}))
        self.assertEqual(self.asked_(), ['backend add laptop me@laptop', 'backend set laptop sessions=2 has=quiet,gpu',
                                         'backend drain laptop', 'backend check laptop', 'backend remove laptop'])

    def test_a_machines_own_and_what_fits_again(self):
        # #189: its plans, what it keeps back and its warnings; an empty slot count is what fits again
        self.token('sekret')
        body = {'name': 'nuc', 'set': {'sessions': '', 'plans': 2, 'reserve_memory_gb': 8, 'reserve_cores': 0,
                                       'warn_load_pct': 120, 'warn_available_pct': 10, 'warn_swapin_per_s': 50}}
        self.assertEqual(self.post('/api/backend/set', body), (200, {'message': 'did set nuc'}))
        self.assertEqual(self.asked_(), ['backend set nuc sessions= plans=2 reserve_memory_gb=8 reserve_cores=0 '
                                         'warn_load_pct=120 warn_available_pct=10 warn_swapin_per_s=50'])
        for bad in ({'host': ''}, {'warn_available_pct': 101}, {'reserve_cores': -1}):
            self.assertEqual(self.post('/api/backend/set', {'name': 'nuc', 'set': bad})[0], 400, bad)

    def test_anything_else_is_refused(self):
        self.token('sekret')
        self.assertEqual(self.post('/api/backend/list', {'name': 'laptop'})[0], 404)
        for body in ({'name': 'Lap top'}, {}, {'name': 'laptop', 'set': {'sessions': '1 x=2'}},
                     {'name': 'laptop', 'set': {'colour': 'blue'}}, ['laptop']):
            self.assertEqual(self.post('/api/backend/set', body)[0], 400, body)
        self.assertEqual(self.post('/api/backend/add', {'name': 'laptop'})[0], 400)
        self.assertEqual(self.asked_(), [])
        code, a = self.post('/api/backend/drain', {'name': 'nowhere'})
        self.assertEqual((code, a), (400, {'error': 'bosun backend: no backend nowhere'}))


if __name__ == '__main__':
    unittest.main()
