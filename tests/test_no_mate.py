"""The First Mate leaves Bosun (#143): no delegate.py, no `bosun delegate`, no pane, robot, autonomy or "Check every" on
the page, no /api/delegate/*, no `[bosun]` lines; a claude in the window delegate, or with BOSUN_SESSION=delegate, is a
claude outside the queues as any other; a trackers file that still has mate= loads, the key ignored. And Bosun never
starts a model: no line of its code starts claude. The process table, tmux and task-spooler are stand-ins."""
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

from helpers import NOW, REPO, WEB, on_samples, server
import outside
import resources as res
import trackers
from test_outside import BTIME, fake_proc

T = NOW - 3600
CODE = ['bosun', 'bosun.bash', 'install.sh'] + [os.path.join('web', f) for f in sorted(os.listdir(WEB))
                                                 if f.endswith(('.py', '.js', '.html'))]


def text(p):
    with open(os.path.join(REPO, p), encoding='utf-8') as f:
        return f.read()


def tsp(queue, *args):
    if args == ('-l',):
        return 'ID   State\n'
    raise AssertionError(f'tsp asked {args}')


class Gone(unittest.TestCase):
    def test_delegate_py_is_gone_and_install_copies_and_checks_nothing_of_it(self):
        self.assertFalse(os.path.exists(os.path.join(WEB, 'delegate.py')))
        i = text('install.sh')
        self.assertNotIn('delegate.py', i)
        self.assertNotIn('delegate.json', i)

    def test_question_py_stays(self):
        self.assertTrue(os.path.exists(os.path.join(WEB, 'question.py')))
        self.assertIn('question.py', text('install.sh'))

    def test_no_word_of_bosun_or_its_completion_is_delegate(self):
        for p in ('bosun', 'bosun.bash'):
            self.assertNotIn('delegate', text(p).lower(), p)
        self.assertNotIn('[bosun]', text('bosun'))

    def test_the_settings_have_no_check_every(self):
        self.assertNotIn('delegate_every_min', res.KEYS)
        self.assertNotIn('delegate_every_min', text('web/resources.py'))
        s = server.settings()
        self.assertNotIn('delegate_repos', s)
        self.assertNotIn('autonomy', s)

    def test_the_page_has_no_robot_pane_autonomy_or_check_every(self):
        html, js = text('web/index.html'), text('web/app.js')
        self.assertNotIn('id="delegate"', html)
        for word in ('delegate', 'Agent delegation', 'autonomy', 'First Mate', 'Mate:'):
            self.assertNotIn(word, js, word)
        self.assertIn('id="bell"', html)   # the header keeps its bell

    def test_the_state_has_no_delegate(self):
        back = on_samples()
        try:
            with mock.patch('time.time', return_value=NOW):
                s = server.collect()
        finally:
            back()
        self.assertNotIn('delegate', s)
        self.assertFalse(hasattr(server, 'delegate_action'))


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_api_delegate_is_not_found(self):
        for act in ('start', 'stop', 'check', 'autonomy'):
            req = urllib.request.Request(f'http://127.0.0.1:{self.srv.server_address[1]}/api/delegate/{act}',
                                         method='POST', data=b'{}', headers={'Authorization': 'Bearer x'})
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(req, timeout=20)
            e.exception.close()
            self.assertEqual(e.exception.code, 404, act)


class Outside(unittest.TestCase):
    """A claude in the window delegate, or with BOSUN_SESSION=delegate, is outside the queues as any claude is."""
    @classmethod
    def setUpClass(cls):
        cls.proc = fake_proc([
            (1, 0, ['systemd'], 'S', BTIME, 1, None, 0),
            (10, 1, ['tmux', 'new-session', '-d', '-s', 'watchbill'], 'S', BTIME, 8, None, 0),
            (11, 10, ['-bash'], 'S', T - 600, 4, 5, 0),
            (12, 11, ['claude', '--model', 'opus'], 'S', T - 500, 800, 5, 60),
            (50, 1, ['claude', '--model', 'opus'], 'S', T, 800, None, 9)])
        with open(os.path.join(cls.proc, '50', 'environ'), 'wb') as f:
            f.write(b'HOME=/home/user\0BOSUN_SESSION=delegate\0')
        cls.found = [e['pid'] for e in outside.scan(cls.proc, tsp=tsp, panes=lambda: 'watchbill:delegate /dev/pts/5\n')]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.proc)

    def test_a_claude_in_the_window_delegate_or_with_its_environment_is_outside(self):
        self.assertEqual(sorted(self.found), [12, 50])

    def test_outside_py_has_no_mark_of_the_mate(self):
        o = text('web/outside.py')
        for word in ('MATE', 'mate', 'delegate'):
            self.assertNotIn(word, o, word)


class Trackers(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        e = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.dir, 'BOSUN_BOT': 'the-bot'})
        e.start()
        self.addCleanup(e.stop)
        self.addCleanup(shutil.rmtree, self.dir)

    def test_a_file_that_still_has_mate_loads_and_the_key_is_ignored(self):
        with open(os.path.join(self.dir, 'trackers'), 'w') as f:
            f.write('bosun.tracker=example/bosun\nbosun.mate=on\nvsc.tracker=example/vsc\nvsc.mate=off\n')
        ts, problems = trackers.read()
        self.assertEqual(([t['name'] for t in ts], problems), (['bosun', 'vsc'], []))
        self.assertNotIn('mate', ts[0])

    def test_mate_is_no_key_to_set(self):
        self.assertNotIn('mate', trackers.KEYS)
        self.assertIsNotNone(trackers.refusal('mate', 'on'))
        self.assertFalse(hasattr(trackers, 'mate'))


class NoModel(unittest.TestCase):
    def test_no_line_of_bosuns_code_starts_claude(self):
        starts = re.compile(r"claude --model|claude -p\b|claude --settings|\[['\"]claude['\"],|send-keys[^\n]*claude")
        for p in CODE:
            for i, line in enumerate(text(p).splitlines(), 1):
                self.assertIsNone(starts.search(line), f'{p}:{i}: {line}')

    def test_bosun_writes_no_claude_settings(self):
        self.assertNotIn('claude-settings.json', text('bosun'))


if __name__ == '__main__':
    unittest.main()
