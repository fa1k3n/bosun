"""A session waiting at a question in its window (#124). Claude Code's question dialog (a question, numbered options with
a ❯ cursor, and the foot "enter to select · esc to cancel"), read with tmux capture-pane, is not stalled: the session
waits for the owner. It stands in Waits for you within one pass of the watcher, with its question, and sends one push
(as #90): the title "Question: <label>", the question in one line, the page's link to its pane. Its pane shows the
dialog as the window shows it, and how to answer it over ssh. When the dialog is gone, it leaves. A window unchanged
with no question in it is still marked stalled. task-spooler, tmux, gh and ntfy are stand-ins; nothing real is asked."""
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from helpers import NO_PROC, NOW, SAMPLES, WEB, on_samples, sample, server
from test_motion import read
from test_watch_report import FAKES, INFO, BOSUN

try:
    import question
except ImportError:   # red before #124's code is there
    question = None

QUESTION = 'Should the change to the JSON form wait for the next format, or go in now as a field added?'
TOPIC = 'secret-topic-124'
PAGE = 'http://buildhost.lan:8642/'


def pane(name):
    return sample('panes', name).split('\n')


class Find(unittest.TestCase):
    """The rule: the foot among the window's last 3 lines that have words, a ❯ on a numbered option above it, and the
    question the paragraph above option 1, its wrapped lines joined into one."""

    def test_the_dialog_and_its_question(self):
        lines = pane('question.txt')
        q = question.find(lines)
        self.assertEqual(q['text'], QUESTION)
        self.assertTrue(lines[q['top']].startswith('────'))           # the dialog's rule, above its tabs
        self.assertEqual(lines[q['foot']], 'enter to select · esc to cancel')
        self.assertIn('❯ 1. Wait for the next format', lines[q['top']:q['foot'] + 1])

    def test_claude_codes_longer_foot_counts_too(self):
        lines = [x.replace('enter to select · esc to cancel',
                           'Enter to select · Tab/Arrow keys to navigate · Esc to cancel') for x in pane('question.txt')]
        self.assertEqual(question.find(lines)['text'], QUESTION)

    def test_colours_are_left_out(self):
        lines = ['\x1b[1m' + x + '\x1b[0m' if x else x for x in pane('question.txt')]
        self.assertEqual(question.find(lines)['text'], QUESTION)

    def test_a_window_with_no_dialog_has_no_question(self):
        self.assertIsNone(question.find(pane('stalled.txt')))
        self.assertIsNone(question.find([]))

    def test_the_foot_quoted_higher_up_is_no_question(self):
        # the session read this very issue: its words are in the window, but not at its foot
        self.assertIsNone(question.find(pane('quoted.txt')))

    def test_a_foot_with_no_cursor_on_an_option_is_no_question(self):
        lines = [x.replace('❯', ' ') for x in pane('question.txt')]
        self.assertIsNone(question.find(lines))

    def test_the_command_line_says_the_question(self):
        r = subprocess.run(['python3', os.path.join(WEB, 'question.py'), 'line'], input=sample('panes', 'question.txt'),
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, QUESTION + '\n'))
        r = subprocess.run(['python3', os.path.join(WEB, 'question.py'), 'line'], input=sample('panes', 'stalled.txt'),
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (1, ''))


class Sender:
    """A stand-in for ntfy, which keeps each request with its title."""

    def __init__(self):
        got = self.got = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get('Content-Length') or 0)
                got.append({'body': self.rfile.read(n).decode(), 'title': self.headers.get('Title'),
                            'click': self.headers.get('Click')})
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.srv.server_address[1]}'
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


# tmux as a stand-in: capture-pane prints the test's pane of that window, if any
TMUX = '''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
case $1 in capture-pane) for a; do t=$a; done; cat "$BOSUN_ROOT/panes/${t#watchbill:}" 2>/dev/null ;; esac
'''


class Watch(unittest.TestCase):
    """The watcher's pass, with a session issue-790 running as s60."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        bin_ = os.path.join(cls.dir, 'bin')
        os.makedirs(bin_)
        for name, text in {**FAKES, 'tmux': TMUX}.items():
            with open(os.path.join(bin_, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(bin_, name), 0o755)
        cls.env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': cls.dir, 'TZ': 'UTC',
                   'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_REPO': 'example/repo', 'BOSUN_BOT': 'the-bot',
                   'BOSUN_PROC': NO_PROC, 'BOSUN_CHECKOUT': os.path.join(cls.dir, 'no-checkout')}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.root = tempfile.mkdtemp(dir=self.dir)
        for d in ('tsp', 'reports', 'watch', 'config', 'panes'):
            os.makedirs(os.path.join(self.root, d))
        with open(os.path.join(self.root, 'watch', 'since'), 'w') as f:
            f.write('2026-12-09T08:00:00+00:00\n')
        with open(os.path.join(self.root, 'tsp', 'sessions-l.txt'), 'w') as f:
            f.write('ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/2]\n'
                    '60   running    /var/tmp/bosun/ts-out.A0                         '
                    '[issue-790]/home/user/.local/bin/bosun run-session issue-790 /var/tmp/wb-790-brief.md\n')
        with open(os.path.join(self.root, 'tsp', 'sessions-i-60.txt'), 'w') as f:
            f.write(INFO)
        open(os.path.join(self.root, 'sessions.sock'), 'w').close()   # the page's reader asks a queue that is there
        self.sender = Sender()
        with open(os.path.join(self.root, 'config', 'notify.env'), 'w') as f:
            f.write(f'BOSUN_NOTIFY_SERVER={self.sender.url}\nBOSUN_NOTIFY_TOPIC={TOPIC}\nBOSUN_NOTIFY_PAGE={PAGE}\n')

    def tearDown(self):
        self.sender.close()

    def show(self, name):
        """The window of issue-790 shows this sample."""
        shutil.copy(os.path.join(SAMPLES, 'panes', name), os.path.join(self.root, 'panes', 'issue-790'))

    def watch(self, *args):
        return subprocess.run([BOSUN, 'watch', *args], env={
            **self.env, 'BOSUN_ROOT': self.root, 'BOSUN_REPORTS': os.path.join(self.root, 'reports'),
            'BOSUN_CONFIG': os.path.join(self.root, 'config'), 'BOSUN_TEST_TSP': os.path.join(self.root, 'tsp')},
            capture_output=True, text=True, timeout=60)

    def logged(self):
        try:
            with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
                return [ln.split(' ', 1)[1] for ln in f.read().splitlines() if re.match(r'^\d{4}-\d\d-\d\dT', ln)]
        except OSError:
            return []

    def path(self, ext):
        return os.path.join(self.root, 'watch', f'issue-790-s60.{ext}')

    def age(self, ext, minutes):
        t = time.time() - minutes * 60
        os.utime(self.path(ext), (t, t))

    def test_a_question_waits_for_you_and_sends_one_push_within_one_pass(self):
        self.show('question.txt')
        self.watch()
        self.assertEqual(self.sender.got, [{'body': QUESTION, 'title': 'Question: issue-790',
                                            'click': PAGE + '#job/sessions/60'}])
        self.assertIn(f'issue-790: s60 asks the owner: {QUESTION}', self.logged())
        self.assertIn("issue-790: s60 waits for you; notified the owner's phone", self.logged())

    def test_the_next_pass_sends_no_second_push(self):
        self.show('question.txt')
        self.watch()
        self.watch()
        self.assertEqual(len(self.sender.got), 1)
        self.assertEqual(len([x for x in self.logged() if 'asks the owner' in x]), 1)

    def test_a_question_is_never_marked_stalled(self):
        self.show('question.txt')
        self.watch()
        self.age('hash', 60)
        self.watch()
        self.assertFalse(os.path.exists(self.path('stalled')))
        self.assertFalse([x for x in self.logged() if 'stalled' in x])

    def test_a_window_unchanged_with_no_question_is_still_marked_stalled(self):
        self.show('stalled.txt')
        self.watch()
        self.age('hash', 60)
        self.watch()
        self.assertTrue(os.path.exists(self.path('stalled')))
        self.assertIn('issue-790: stalled, its window unchanged for 30 minutes; left running', self.logged())
        self.assertFalse(os.path.exists(self.path('question')))
        self.assertEqual(self.sender.got, [])

    def test_the_words_of_the_foot_quoted_in_the_window_are_no_question(self):
        self.show('quoted.txt')
        self.watch()
        self.assertFalse(os.path.exists(self.path('question')))
        self.assertEqual(self.sender.got, [])

    def test_a_stalled_window_that_comes_to_a_question_is_no_longer_stalled(self):
        self.show('stalled.txt')
        self.watch()
        self.age('hash', 60)
        self.watch()
        self.show('question.txt')
        self.watch()
        self.assertFalse(os.path.exists(self.path('stalled')))
        self.assertEqual(len(self.sender.got), 1)

    def test_an_answered_question_leaves(self):
        self.show('question.txt')
        self.watch()
        self.assertTrue(os.path.exists(self.path('question')))
        self.show('stalled.txt')
        self.watch()
        self.assertFalse(os.path.exists(self.path('question')))
        self.assertIn('issue-790: s60 has had its question answered', self.logged())
        self.assertEqual(len(self.sender.got), 1)

    def test_a_dry_pass_writes_nothing(self):
        self.show('question.txt')
        r = self.watch('-n')
        self.assertIn(f'would: issue-790: s60 asks the owner: {QUESTION}', r.stdout)
        self.assertFalse(os.path.exists(self.path('question')))
        self.assertEqual(self.sender.got, [])


class Page(unittest.TestCase):
    """What the server sends the page: the row of Waits for you, the running row, and the pane."""

    def setUp(self):
        self.back = on_samples()
        self.w = tempfile.mkdtemp()
        shutil.rmtree(self.w)
        shutil.copytree(server.W, self.w)
        server.W = self.w

    def tearDown(self):
        self.back()
        shutil.rmtree(self.w)

    def ask(self, label='issue-12', ident=50, text=QUESTION, when=NOW - 300):
        p = os.path.join(self.w, f'{label}-s{ident}.question')
        with open(p, 'w') as f:
            f.write(text + '\n')
        os.utime(p, (when + 0.5, when + 0.5))

    def collect(self):
        with mock.patch('time.time', return_value=NOW):
            return server.collect()

    def test_a_question_stands_in_waits_for_you(self):
        self.ask()
        rows = [w for w in self.collect()['waits_for_you'] if w['why'] == 'question']
        self.assertEqual(rows, [{'queue': 'sessions', 'id': 50, 'label': 'issue-12', 'issue': 12, 'why': 'question',
                                 'text': QUESTION, 'url': 'https://github.com/fa1k3n/watchbill/issues/12',
                                 'link': '#12', 'stopped': NOW - 300}])

    def test_the_running_row_says_it_asks(self):
        self.ask()
        run = {r['label']: r for r in self.collect()['running']}
        self.assertEqual(run['issue-12']['question'], QUESTION)
        self.assertNotIn('question', run['issue-11'])

    def test_no_question_no_row(self):
        self.assertFalse([w for w in self.collect()['waits_for_you'] if w['why'] == 'question'])

    def test_a_finished_session_with_a_question_left_behind_has_no_row(self):
        self.ask(label='issue-10', ident=48)
        self.assertFalse([w for w in self.collect()['waits_for_you'] if w['why'] == 'question'])

    def test_its_pane_shows_the_dialog_and_how_to_answer_it(self):
        lines = pane('question.txt')
        with mock.patch.object(server, 'capture', lambda label: lines), \
                mock.patch.object(server, 'ssh_host', lambda: 'nuc'):
            d = server.job_log('sessions', 50)
        q = question.find(lines)
        self.assertEqual(d['question'], {'text': QUESTION, 'attach': 'ssh -t nuc tmux attach -t watchbill:issue-12'})
        self.assertEqual(d['lines'], lines[q['top']:q['foot'] + 1])   # as the window shows it, its blank lines too
        self.assertEqual(d['source'], 'window')

    def test_a_pane_with_no_question_is_its_last_lines(self):
        lines = pane('stalled.txt')
        with mock.patch.object(server, 'capture', lambda label: lines):
            d = server.job_log('sessions', 50)
        self.assertNotIn('question', d)
        self.assertEqual(d['lines'], [x for x in lines if x.strip()])

    def test_the_host_is_the_pages_own(self):
        self.assertEqual(server.ssh_host(), os.uname().nodename.split('.')[0])


class Script(unittest.TestCase):
    """What the script does with them, read as text."""

    @classmethod
    def setUpClass(cls):
        cls.js = read('app.js')

    def test_the_row_says_where_it_waits_from(self):
        self.assertRegex(self.js, r"const WHY = \{[^}]*question: ")

    def test_the_pane_shows_the_question_and_the_command_to_answer_it(self):
        from test_motion import function
        draw = function(self.js, 'drawLog')
        self.assertIn('d.question', draw)
        self.assertIn('d.question.attach', draw)

    def test_a_running_row_that_asks_is_marked(self):
        from test_motion import function
        self.assertIn('j.question', function(self.js, 'runningCells'))


if __name__ == '__main__':
    unittest.main()
