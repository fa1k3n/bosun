"""A session on a backend over ssh, on the page (#126): its pane is read there, over ssh, and kept a few seconds as the
page asks again; an unreachable backend gives no pane, not an error; its question's line and its pane's terminal line
reach it there (ssh -t <host> tmux attach -t watchbill:<label>); its row does not say "no window", which is this
machine's tmux. ssh is a stand-in that writes what it was asked to a file: no host is reached."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from helpers import CONFIG, NOW, on_samples, sample, server

FILE = 'nuc.host=local\nnuc.sessions=2\nnuc.builds=1\nlaptop.host=me@laptop\n'
# the stand-in: what it was asked, a line; the pane of $BOSUN_TEST_PANE, or no answer (exit 255) where there is none
SSH = '#!/bin/sh\necho "$*" >> "$BOSUN_TEST_ASKED"\n[ -f "$BOSUN_TEST_PANE" ] || exit 255\ncat "$BOSUN_TEST_PANE"\n'


class Remote(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.bin = os.path.join(cls.dir, 'bin')
        os.makedirs(cls.bin)
        with open(os.path.join(cls.bin, 'ssh'), 'w') as f:
            f.write(SSH)
        os.chmod(os.path.join(cls.bin, 'ssh'), 0o755)
        cls.root = os.path.join(cls.dir, 'root')
        os.makedirs(os.path.join(cls.root, 'backends', 'placed'))
        with open(os.path.join(cls.root, 'backends', 'placed', f's49.{NOW - 3600}'), 'w') as f:
            f.write('laptop\n')   # issue-11 runs on the laptop; issue-12 here

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.asked = os.path.join(self.dir, 'asked')
        self.pane = os.path.join(self.dir, 'pane')
        for p in (self.asked, self.pane):
            if os.path.exists(p):
                os.remove(p)
        e = mock.patch.dict(os.environ, {'BOSUN_TEST_ASKED': self.asked, 'BOSUN_TEST_PANE': self.pane,
                                         'PATH': self.bin + os.pathsep + os.environ['PATH']})
        e.start()
        self.addCleanup(e.stop)
        p = os.path.join(CONFIG, 'backends')
        with open(p, 'w') as f:
            f.write(FILE)
        self.addCleanup(os.remove, p)
        back = on_samples()
        self.addCleanup(back)
        server.BACKENDS_ROOT = self.root
        server._remote_panes.clear()
        self.addCleanup(server._remote_panes.clear)

    def show(self, text):
        with open(self.pane, 'w') as f:
            f.write(text)

    def asked_(self):
        try:
            with open(self.asked) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def test_its_pane_is_read_over_ssh(self):
        self.show('one\ntwo\n')
        self.assertEqual(server.capture_on('me@laptop', 'issue-11'), ['one', 'two', ''])
        self.assertEqual(self.asked_(), ['-o BatchMode=yes -o ConnectTimeout=5 me@laptop tmux capture-pane -p -e -t '
                                         "'watchbill:issue-11'"])

    def test_it_is_kept_a_few_seconds(self):
        self.show('one\n')
        with mock.patch('time.time', return_value=NOW):
            server.capture_on('me@laptop', 'issue-11')
            self.show('two\n')
            self.assertEqual(server.capture_on('me@laptop', 'issue-11'), ['one', ''])
        with mock.patch('time.time', return_value=NOW + server.REMOTE_PANE_KEEP + 1):
            self.assertEqual(server.capture_on('me@laptop', 'issue-11'), ['two', ''])
        self.assertEqual(len(self.asked_()), 2)

    def test_an_unreachable_backend_gives_no_pane(self):
        self.assertIsNone(server.capture_on('me@laptop', 'issue-11'))

    def test_the_backend_a_job_runs_on_over_ssh(self):
        self.assertEqual(server.remote_of('sessions', 49), ('laptop', 'me@laptop'))
        self.assertIsNone(server.remote_of('sessions', 50))   # here
        self.assertIsNone(server.remote_of('plans', 3))

    def test_its_log_is_its_pane_there(self):
        self.show('working\n\nstill working\n')
        d = server.job_log('sessions', 49)
        self.assertEqual((d['source'], d['lines']), ('window', ['working', 'still working']))
        self.assertTrue(self.asked_()[0].endswith("'watchbill:issue-11'"))

    def test_its_question_is_answered_there(self):
        self.show(sample('panes', 'question.txt'))
        d = server.job_log('sessions', 49)
        self.assertEqual(d['question']['attach'], 'ssh -t me@laptop tmux attach -t watchbill:issue-11')

    def test_unreachable_its_log_is_empty_not_an_error(self):
        d = server.job_log('sessions', 49)
        self.assertEqual((d['source'], d['lines']), (None, []))

    def test_a_session_here_is_read_here(self):
        with mock.patch.object(server, 'capture', lambda label: ['here']):
            d = server.job_log('sessions', 50)
        self.assertEqual(d['lines'], ['here'])
        self.assertEqual(self.asked_(), [])

    def test_its_pane_names_the_backend_and_the_terminal_line(self):
        self.show('working\n')
        d = server.detail('sessions', 49)
        self.assertEqual((d['backend'], d['attach'], d['window_open']),
                         ('laptop', 'ssh -t me@laptop tmux attach -t watchbill:issue-11', True))
        here = server.detail('sessions', 50)
        self.assertNotIn('attach', here)

    def test_its_row_does_not_say_no_window(self):
        with mock.patch('time.time', return_value=NOW):
            s = server.collect()
        run = {r['label']: r for r in s['running']}
        self.assertEqual((run['issue-11']['backend'], run['issue-11']['window']), ('laptop', None))
        self.assertEqual(run['issue-12']['window'], False)   # here, and no window in this machine's tmux
        self.assertEqual(self.asked_(), [])   # the state asks nothing over ssh


if __name__ == '__main__':
    unittest.main()
