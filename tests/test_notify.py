"""A notification to the owner's phone (#90): a row coming into Waits for you (#83) sends one, once, from the watcher's
pass. The rows are the page's own (server.for_you_now, the same as collect()'s). The text is the row's label and "waits
for you", never words of the decision; a tap opens the page. Off unless the server's address and the topic are set in
~/.config/bosun/notify.env. The topic is a secret: it is never in the log nor in what the watcher prints.
Once is remembered in the watcher's log. The sender is a stand-in, an HTTP server on 127.0.0.1; nothing real is asked."""
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from helpers import NO_PROC, NOW, WEB, eta, on_samples, server
from test_watch_report import FAKES, BOSUN

import notify

TOPIC = 'secret-topic-7f3a9c'
PAGE = 'http://buildhost.lan:8642/'


class Sender:
    """A stand-in for ntfy: it keeps each request, and answers with the status it is given."""

    def __init__(self, status=200):
        got = self.got = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get('Content-Length') or 0)
                got.append({'path': self.path, 'body': self.rfile.read(n).decode(), 'click': self.headers.get('Click')})
                self.send_response(status)
                self.end_headers()

            def log_message(self, *a):
                pass
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.srv.server_address[1]}'
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Settings(unittest.TestCase):
    def test_off_unless_the_server_and_the_topic_are_set(self):
        self.assertIsNone(notify.settings(''))
        self.assertIsNone(notify.settings('BOSUN_NOTIFY_SERVER=https://ntfy.sh\n'))
        self.assertIsNone(notify.settings(f'BOSUN_NOTIFY_TOPIC={TOPIC}\n'))
        self.assertIsNone(notify.settings(f'BOSUN_NOTIFY_SERVER=\nBOSUN_NOTIFY_TOPIC={TOPIC}\n'))

    def test_the_settings(self):
        self.assertEqual(notify.settings(f'# the phone\nBOSUN_NOTIFY_SERVER=https://ntfy.sh/\nBOSUN_NOTIFY_TOPIC="{TOPIC}"\n'
                                         f'BOSUN_NOTIFY_PAGE={PAGE}\n'),
                         {'server': 'https://ntfy.sh', 'topic': TOPIC, 'page': PAGE})
        self.assertEqual(notify.settings(f'BOSUN_NOTIFY_SERVER=https://ntfy.sh\nBOSUN_NOTIFY_TOPIC={TOPIC}\n')['page'], None)


class Once(unittest.TestCase):
    """A row is notified once: the log has "<label>: s<id> waits for you; notified the owner's phone" after it stopped."""

    def test_once_for_the_same_stop(self):
        row = {'label': 'issue-651', 'id': 70, 'stopped': NOW - 600}
        log = eta.parse_log('2026-12-09T09:55:00+00:00 issue-651: s70 waits for you; notified the owner\'s phone\n')
        self.assertTrue(notify.told(row, log))
        self.assertFalse(notify.told({**row, 'id': 71}, log))                 # a new stop is a new session
        self.assertFalse(notify.told({**row, 'label': 'issue-652'}, log))
        self.assertFalse(notify.told({**row, 'stopped': NOW}, log))           # the same id again, after the queue began anew
        self.assertFalse(notify.told(row, []))


class Rows(unittest.TestCase):
    def test_the_same_rows_as_the_page(self):
        back = on_samples()
        try:
            log = server.LOG.get
            extra = eta.parse_log('2026-12-08T20:30:00+00:00 issue-10: finished (PR #110 changes requested); '
                                  'closed its window\n')
            with mock.patch.object(server.LOG, 'get', lambda: sorted(log() + extra, key=lambda x: x['t'])), \
                    mock.patch('time.time', return_value=NOW):
                server._info_cache.clear()
                page = server.collect()['waits_for_you']
                rows = server.for_you_now()
        finally:
            back()
        self.assertEqual([w['label'] for w in page], ['issue-10'])
        self.assertEqual(rows, page)


class Watch(unittest.TestCase):
    """The watcher's pass sends, with task-spooler, tmux and gh as stand-ins and a sender on 127.0.0.1."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        bin_ = os.path.join(cls.dir, 'bin')
        os.makedirs(bin_)
        for name, text in FAKES.items():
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
        for d in ('tsp', 'reports', 'watch', 'config'):
            os.makedirs(os.path.join(self.root, d))
        with open(os.path.join(self.root, 'watch', 'since'), 'w') as f:
            f.write('2026-12-09T08:00:00+00:00\n')
        # issue-651 ran as s70 and stopped on a report that waits for the owner; the queue keeps it no longer
        self.log('2026-12-09T08:00:00+00:00 issue-651: started as s70; said [started] on #651\n'
                 '2026-12-09T09:00:00+00:00 issue-651: finished (report): waits for the owner; closed its window\n')
        self.report('# 651\n\nWaits for the owner: the first reading or the second?\n')
        self.sender = Sender()

    def tearDown(self):
        self.sender.close()

    def log(self, text):
        with open(os.path.join(self.root, 'watch', 'watch.log'), 'a') as f:
            f.write(text)

    def report(self, text):
        with open(os.path.join(self.root, 'reports', 'wb-651-report.md'), 'w') as f:
            f.write(text)

    def set(self, text):
        with open(os.path.join(self.root, 'config', 'notify.env'), 'w') as f:
            f.write(text)

    def on(self, server_url=None):
        self.set(f'BOSUN_NOTIFY_SERVER={server_url or self.sender.url}\nBOSUN_NOTIFY_TOPIC={TOPIC}\nBOSUN_NOTIFY_PAGE={PAGE}\n')

    def watch(self, *args):
        r = subprocess.run([BOSUN, 'watch', *args], env={
            **self.env, 'BOSUN_ROOT': self.root, 'BOSUN_REPORTS': os.path.join(self.root, 'reports'),
            'BOSUN_CONFIG': os.path.join(self.root, 'config'), 'BOSUN_TEST_TSP': os.path.join(self.root, 'tsp')},
            capture_output=True, text=True, timeout=60)
        self.assertNotIn(TOPIC, r.stdout + r.stderr)
        return r

    def logged(self):
        with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
            text = f.read()
        self.assertNotIn(TOPIC, text)
        return [ln.split(' ', 1)[1] for ln in text.splitlines() if re.match(r'^\d{4}-\d\d-\d\dT', ln)]

    def test_a_row_coming_in_sends_one_notification(self):
        self.on()
        self.watch()
        self.assertEqual(self.sender.got, [{'path': f'/{TOPIC}', 'body': 'issue-651 waits for you', 'click': PAGE}])
        self.assertIn("issue-651: s70 waits for you; notified the owner's phone", self.logged())

    def test_never_again_for_the_same_stop(self):
        self.on()
        self.watch()
        self.watch()
        self.assertEqual(len(self.sender.got), 1)
        self.assertEqual(len([x for x in self.logged() if 'notified' in x]), 1)

    def test_a_new_stop_of_the_same_label_notifies_again(self):
        self.on()
        self.watch()
        self.log('2026-12-09T10:00:00+00:00 issue-651: started as s71; said [started] on #651\n'
                 '2026-12-09T11:00:00+00:00 issue-651: finished (report): waits for the owner; closed its window\n')
        self.watch()
        self.assertEqual([g['body'] for g in self.sender.got], ['issue-651 waits for you'] * 2)
        self.assertIn("issue-651: s71 waits for you; notified the owner's phone", self.logged())

    def test_off_unless_set(self):
        self.watch()
        self.set('BOSUN_NOTIFY_SERVER=\n')
        self.watch()
        self.assertEqual(self.sender.got, [])
        self.assertFalse([x for x in self.logged() if 'waits for you' in x])

    def test_without_the_page_no_click(self):
        self.set(f'BOSUN_NOTIFY_SERVER={self.sender.url}\nBOSUN_NOTIFY_TOPIC={TOPIC}\n')
        self.watch()
        self.assertEqual(self.sender.got, [{'path': f'/{TOPIC}', 'body': 'issue-651 waits for you', 'click': None}])

    def test_a_dry_pass_sends_nothing(self):
        self.on()
        r = self.watch('-n')
        self.assertEqual(self.sender.got, [])
        self.assertIn("would: issue-651: s70 waits for you; notified the owner's phone", r.stdout)
        self.assertFalse([x for x in self.logged() if 'waits for you' in x])

    def test_a_send_that_fails_is_logged_once_and_tried_again(self):
        self.sender.close()
        self.sender = Sender(status=500)
        self.on()
        r1 = self.watch()
        r2 = self.watch()
        self.assertEqual(len(self.sender.got), 2)   # tried again on the next pass
        self.assertEqual([x for x in self.logged() if 'waits for you' in x],
                         ['issue-651: s70 waits for you; the notification failed (HTTP 500)'])
        ok = Sender()
        try:
            self.on(ok.url)
            self.watch()
            self.assertEqual(len(ok.got), 1)
        finally:
            ok.close()
        self.assertIn("issue-651: s70 waits for you; notified the owner's phone", self.logged())
        self.assertEqual(r1.returncode, r2.returncode)

    def test_a_sender_that_is_not_there_does_not_break_the_pass(self):
        s = socket_free()
        self.on(f'http://127.0.0.1:{s}')
        base = self.watch()
        self.assertEqual([x for x in self.logged() if 'waits for you' in x],
                         ['issue-651: s70 waits for you; the notification failed (it could not be reached)'])
        # the pass went on to its end: the leftovers' step, after it, ran (it reads since; nothing to list)
        os.remove(os.path.join(self.root, 'config', 'notify.env'))
        self.assertEqual(self.watch().returncode, base.returncode)


def socket_free():
    import socket
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


if __name__ == '__main__':
    unittest.main()
