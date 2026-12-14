"""A person's long-running jobs on the page (#143, points 2 and 3): in the state, under the person's jobs and in IT's
machines view; their processes are theirs, not "outside the queues"; the page's Stop, Pin and Unpin, with the token; and
a pinned job in the header, green while it runs and grey when not. On the samples, with records and a process table of
the tests' own; bosun is a stand-in that writes what it was asked to a file. CI has no browser: the script is read as
text, and its pure parts run in node, as test_motion.py runs them."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from helpers import CONFIG, NOW, WEB, on_samples, server
import longjobs
import outside
from test_long import SLICE, T, table
from test_motion import const, function, read
from test_outside import fake_proc

NODE = shutil.which('node')
STAND_IN = '#!/bin/sh\necho "$* | ${BOSUN_STOP_FROM:-}" >> "$BOSUN_TEST_ASKED"\necho "stopped $2"\n'


class State(unittest.TestCase):
    def setUp(self):
        self.back = on_samples()
        self.root = tempfile.mkdtemp(prefix='bosun-long-')
        self.proc = table([('bosun-long-alice:mate', 10, 300, 40)])
        saved = (server.ROOT, server.PROC)
        server.ROOT, server.PROC = self.root, self.proc

        def back():
            server.ROOT, server.PROC = saved
            self.back()
            shutil.rmtree(self.root)
            shutil.rmtree(self.proc)
        self.addCleanup(back)
        longjobs.record(self.root, 'start', 'alice', 'mate', ns=1, command=['mate', 'watch'], cwd='/home/alice',
                        backend='nuc', start=T)
        longjobs.record(self.root, 'pin', 'alice', 'mate', ns=2)
        longjobs.record(self.root, 'start', 'bob', 'feed', ns=3, command=['feed', '--x y'], cwd='/home/bob',
                        backend='nuc', start=T + 60)

    def collect(self):
        with mock.patch('time.time', return_value=NOW):
            return server.collect()

    def test_each_is_in_the_state_with_what_the_page_shows(self):
        s = self.collect()
        a, b = s['long']
        self.assertEqual({k: a[k] for k in ('user', 'label', 'cmd', 'start', 'backend', 'unit', 'running', 'rss', 'cpu',
                                             'pinned')},
                         {'user': 'alice', 'label': 'mate', 'cmd': 'mate watch', 'start': T, 'backend': 'nuc',
                          'unit': 'bosun-long-alice:mate', 'running': True, 'rss': 300 * 2 ** 20, 'cpu': 40.0,
                          'pinned': True})
        self.assertEqual((b['user'], b['label'], b['cmd'], b['running'], b['pinned'], b['rss']),
                         ('bob', 'feed', "feed '--x y'", False, False, None))
        self.assertEqual(s['long_pool'], {'per_person': 1, 'total': 4, 'memory_gb': 2})

    def test_the_machines_view_has_what_runs_on_this_host_outside_the_slots(self):
        [here] = [b for b in self.collect()['backends'] if b['local']]
        # Its newest start on this host, whatever its name (a CI container's is not nuc): newest start wins.
        longjobs.record(self.root, 'start', 'alice', 'mate', ns=4, command=['mate', 'watch'], cwd='/home/alice',
                        backend=here['name'], start=T)
        s = self.collect()
        self.assertEqual([(j['label'], j['rss']) for j in s['long'] if j['running'] and j['backend'] == here['name']],
                         [('mate', 300 * 2 ** 20)])

    def test_its_processes_are_not_outside_the_queues(self):
        d = fake_proc([(1, 0, ['/usr/lib/systemd/systemd'], 'S', NOW - 86400, 10, None, 1),
                       (20, 1, ['claude', '--model', 'x'], 'S', T, 300, None, 3),
                       (21, 1, ['claude', '--model', 'y'], 'S', T, 300, None, 3)])
        self.addCleanup(shutil.rmtree, d)
        for pid, cg in ((1, '0::/init.scope'), (20, SLICE + 'bosun-long-alice:mate.service'),
                        (21, SLICE + 'vte-spawn-3.scope')):
            with open(os.path.join(d, str(pid), 'cgroup'), 'w') as f:
                f.write(cg + '\n')
        found = outside.scan(d, tsp=lambda *a: None, panes=lambda: '')
        self.assertEqual([e['pid'] for e in found], [21])


class Actions(unittest.TestCase):
    """The page's Stop of a long-running job runs bosun stop l:<user>:<label>; Pin and Unpin write their record. Each needs
    the token, as the other Stops do."""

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
        self.root = tempfile.mkdtemp(prefix='bosun-long-')
        self.addCleanup(shutil.rmtree, self.root)
        p = mock.patch.multiple(server, BOSUN=self.bosun, STOP_ANSWER=5, ROOT=self.root)
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {'BOSUN_TEST_ASKED': self.asked})
        e.start()
        self.addCleanup(e.stop)
        if os.path.exists(self.asked):
            os.remove(self.asked)
        longjobs.record(self.root, 'start', 'alice', 'mate', command=['m'], cwd='/', backend='nuc', start=T)

    def token(self, t):
        f = os.path.join(CONFIG, 'web.env')
        with open(f, 'w') as h:
            h.write(f'BOSUN_WEB_TOKEN={t}\n')
        self.addCleanup(os.remove, f)

    def post(self, path, auth=None, body=b''):
        req = urllib.request.Request(f'http://127.0.0.1:{self.srv.server_address[1]}{path}', data=body, method='POST',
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

    def pinned(self):
        return longjobs.jobs(longjobs.records(self.root), {})[0]['pinned']

    def test_without_a_token_nothing_is_done(self):
        self.assertEqual(self.post('/api/stop/long/alice/mate', 'Bearer x')[0], 403)
        self.assertEqual(self.post('/api/long/pin', 'Bearer x', b'{"user": "alice", "label": "mate"}')[0], 403)
        self.assertEqual(self.asked_(), [])
        self.assertFalse(self.pinned())

    def test_the_token_is_required(self):
        self.token('sekret')
        for auth in (None, 'Bearer wrong'):
            self.assertEqual(self.post('/api/stop/long/alice/mate', auth)[0], 401)
            self.assertEqual(self.post('/api/long/pin', auth, b'{"user": "alice", "label": "mate"}')[0], 401)
        self.assertEqual(self.asked_(), [])
        self.assertFalse(self.pinned())

    def test_stop_runs_bosun_stop_of_the_persons_job(self):
        self.token('sekret')
        self.assertEqual(self.post('/api/stop/long/alice/mate', 'Bearer sekret'), (200, {'message': 'stopped l:alice:mate'}))
        self.assertEqual(self.asked_(), ['stop l:alice:mate | the page at 127.0.0.1'])
        self.assertEqual(self.post('/api/stop/long/alice/.x', 'Bearer sekret')[0], 404)

    def test_pin_and_unpin_write_their_record_newest_wins(self):
        self.token('sekret')
        code, a = self.post('/api/long/pin', 'Bearer sekret', b'{"user": "alice", "label": "mate"}')
        self.assertEqual((code, a), (200, {'message': 'pinned mate · alice'}))
        self.assertTrue(self.pinned())
        self.assertEqual(self.post('/api/long/unpin', 'Bearer sekret', b'{"user": "alice", "label": "mate"}'),
                         (200, {'message': 'unpinned mate · alice'}))
        self.assertFalse(self.pinned())
        self.assertEqual(sorted(r['kind'] for r in longjobs.records(self.root)), ['pin', 'start', 'unpin'])

    def test_a_user_with_a_dot_is_stopped_and_pinned_and_a_label_with_one_is_refused(self):
        # A person's name may have a dot; a label may not (#145 f8).
        self.token('sekret')
        longjobs.record(self.root, 'start', 'john.doe', 'feed', command=['f'], cwd='/', backend='nuc', start=T)
        self.assertEqual(self.post('/api/stop/long/john.doe/feed', 'Bearer sekret'),
                         (200, {'message': 'stopped l:john.doe:feed'}))
        self.assertEqual(self.post('/api/long/pin', 'Bearer sekret', b'{"user": "john.doe", "label": "feed"}'),
                         (200, {'message': 'pinned feed · john.doe'}))
        self.assertEqual(self.post('/api/stop/long/john.doe/a.b', 'Bearer sekret')[0], 404)
        self.assertEqual(self.post('/api/stop/long/.x/feed', 'Bearer sekret')[0], 404)
        self.assertEqual(self.post('/api/long/pin', 'Bearer sekret', b'{"user": "john.doe", "label": "a.b"}')[0], 400)
        self.assertEqual(self.asked_(), ['stop l:john.doe:feed | the page at 127.0.0.1'])

    def test_an_unknown_job_or_a_bad_body_is_refused(self):
        self.token('sekret')
        self.assertEqual(self.post('/api/long/pin', 'Bearer sekret', b'{"user": "bob", "label": "mate"}')[0], 404)
        for body in (b'not json', b'{"user": "alice"}', b'{"user": "alice", "label": ".x"}', b'[]'):
            self.assertEqual(self.post('/api/long/pin', 'Bearer sekret', body)[0], 400, body)
        self.assertEqual(self.post('/api/long/other', 'Bearer sekret', b'{"user": "alice", "label": "mate"}')[0], 404)
        self.assertEqual(len(longjobs.records(self.root)), 1)


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.html = read('app.js'), read('index.html')

    def test_the_header_has_a_place_for_the_pinned_jobs_where_the_robot_was(self):
        head = re.search(r'<header.*?</header>', self.html, re.S).group(0)
        self.assertIn('id="pins"', head)
        self.assertLess(head.index('id="pins"'), head.index('id="bell"'))
        self.assertNotIn('delegate', head)

    def test_the_settings_of_the_pool_are_with_the_others(self):
        self.assertIn("['long_per_person', 'long_total', 'long_memory_gb']", self.js)

    def test_no_special_case_for_any_one_tool(self):
        for word in ('mate', 'Mate', 'delegate', 'robot'):
            self.assertNotRegex(function(self.js, 'pinMarks') + function(self.js, 'pinIcon'), word)


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([function(js, 'dur'), function(js, 'memText'), "const esc = (s) => String(s ?? '');",
                             'const now = () => 1000;', function(js, 'pinMarks'), function(js, 'pinIcon'),
                             function(js, 'longOfPane'), function(js, 'longList'), function(js, 'cpuText')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    LONG = [{'user': 'bob', 'label': 'feed', 'running': False, 'pinned': True, 'start': 400},
            {'user': 'alice', 'label': 'watch', 'running': True, 'pinned': True, 'start': 400},
            {'user': 'alice', 'label': 'other', 'running': True, 'pinned': False, 'start': 400}]

    def test_a_pinned_job_is_a_mark_green_while_it_runs_grey_when_not(self):
        marks = self.run_js(f'pinMarks({json.dumps(self.LONG)})')
        self.assertEqual([(m['key'], m['running'], m['title']) for m in marks], [
            ('long/alice/watch', True, 'watch: running'), ('long/bob/feed', False, 'feed: not running')])
        on, off = self.run_js('[pinIcon(true), pinIcon(false)]')
        self.assertIn('#34d399', on)
        self.assertIn('#64748b', off)
        self.assertNotIn('#64748b', on)

    def test_its_pane_is_named_by_the_user_and_the_label(self):
        self.assertEqual(self.run_js('longOfPane("long/alice/watch")'), {'user': 'alice', 'label': 'watch'})
        for bad in ('long/alice', 'job/sessions/3', 'long/alice/.x', 'long/a/b/c'):
            self.assertIsNone(self.run_js(f'longOfPane({json.dumps(bad)})'), bad)

    def test_each_persons_jobs_together(self):
        self.assertEqual([(j['user'], j['label']) for j in self.run_js(f'longList({json.dumps(self.LONG)})')],
                         [('alice', 'other'), ('alice', 'watch'), ('bob', 'feed')])

    def test_cpu_time(self):
        self.assertEqual(self.run_js('[cpuText(null), cpuText(4.2), cpuText(125), cpuText(7300)]'), ['', '4s', '2m', '2h01m'])


if __name__ == '__main__':
    unittest.main()
