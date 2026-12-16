"""A notification to the owner's phone (#90): a row coming into Waits for you (#83) sends one, once, from the watcher's
pass. The rows are the page's own (server.for_you_now, the same as collect()'s). It is a push with no payload to each
browser subscribed on the page (#158), which fetches the row's words itself; off where none is subscribed. An endpoint is
a secret of sorts: it is never in the log nor in what the watcher prints. Once is remembered in the watcher's log. The
push service is a stand-in, an HTTP server on 127.0.0.1; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import NO_PROC, NOW, WEB, eta, on_samples, server
from pushstub import SECRET, PushService, no_cryptography, subscribe
from test_watch_report import FAKES, BOSUN

import notify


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

    def test_once_where_some_browsers_failed_too(self):
        row = {'label': 'issue-651', 'id': 70, 'stopped': NOW - 600}
        log = eta.parse_log("2026-12-09T09:55:00+00:00 issue-651: s70 waits for you; notified the owner's phone "
                            '(1 of 2 failed: HTTP 500)\n')
        self.assertTrue(notify.told(row, log))
        self.assertFalse(notify.said(row, log, notify.FAILED))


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


class Ntfy(unittest.TestCase):
    """ntfy left Bosun (#158): its settings do nothing, and none of its code is there."""

    def test_no_setting_of_ntfy_is_read(self):
        for name in ('settings', 'read', 'KEYS', 'send', 'pane_link'):
            self.assertFalse(hasattr(notify, name), name)
        for name in ('notify.py', 'push.py', 'server.py', 'app.js', 'sw.js'):
            with open(os.path.join(WEB, name), encoding='utf-8') as f:
                self.assertNotRegex(f.read(), r'(?i)ntfy\.sh|BOSUN_NOTIFY|notify\.env', name)


class Watch(unittest.TestCase):
    """The watcher's pass sends, with task-spooler, tmux and gh as stand-ins and a push service on 127.0.0.1."""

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
        self.sender = self.service()

    def service(self, *a, **kw):
        s = PushService(*a, **kw)
        self.addCleanup(s.close)
        return s

    def log(self, text):
        with open(os.path.join(self.root, 'watch', 'watch.log'), 'a') as f:
            f.write(text)

    def report(self, text):
        with open(os.path.join(self.root, 'reports', 'wb-651-report.md'), 'w') as f:
            f.write(text)

    def on(self, *endpoints):
        subscribe(os.path.join(self.root, 'config'), *(endpoints or [self.sender.endpoint()]))

    def endpoints(self):
        with open(os.path.join(self.root, 'config', 'push-subscriptions.json')) as f:
            return [x['endpoint'] for x in json.load(f)['subscriptions']]

    def watch(self, *args, **env):
        r = subprocess.run([BOSUN, 'watch', *args], env={
            **self.env, 'BOSUN_ROOT': self.root, 'BOSUN_REPORTS': os.path.join(self.root, 'reports'),
            'BOSUN_CONFIG': os.path.join(self.root, 'config'), 'BOSUN_TEST_TSP': os.path.join(self.root, 'tsp'), **env},
            capture_output=True, text=True, timeout=60)
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        self.assertNotIn('127.0.0.1', r.stdout + r.stderr)
        return r

    def logged(self):
        with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
            text = f.read()
        self.assertNotIn(SECRET, text)
        self.assertNotIn('127.0.0.1', text)
        return [ln.split(' ', 1)[1] for ln in text.splitlines() if re.match(r'^\d{4}-\d\d-\d\dT', ln)]

    def waits(self):
        return [x for x in self.logged() if 'waits for you' in x]

    def test_a_row_coming_in_sends_one_push_with_no_word_of_it(self):
        self.on()
        self.watch()
        self.assertEqual([(g['path'], g['body']) for g in self.sender.got], [(f'/{SECRET}/phone', b'')])
        self.assertNotIn('651', json.dumps(self.sender.got[0]['headers']))
        self.assertIn("issue-651: s70 waits for you; notified the owner's phone", self.logged())

    def test_each_browser_subscribed_gets_one_and_the_row_is_said_once(self):
        self.on(self.sender.endpoint('phone'), self.sender.endpoint('desk'))
        self.watch()
        self.assertEqual([g['path'] for g in self.sender.got], [f'/{SECRET}/phone', f'/{SECRET}/desk'])
        self.assertEqual(self.waits(), ["issue-651: s70 waits for you; notified the owner's phone"])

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
        self.assertEqual(len(self.sender.got), 2)
        self.assertIn("issue-651: s71 waits for you; notified the owner's phone", self.logged())

    def test_off_where_no_browser_is_subscribed(self):
        self.watch()
        subscribe(os.path.join(self.root, 'config'))
        self.watch()
        with open(os.path.join(self.root, 'config', 'notify.env'), 'w') as f:   # an old install's ntfy: nothing reads it
            f.write(f'BOSUN_NOTIFY_SERVER={self.sender.url}\nBOSUN_NOTIFY_TOPIC=old\n')
        self.watch()
        self.assertEqual(self.sender.got, [])
        self.assertEqual(self.waits(), [])

    def test_a_dry_pass_sends_and_writes_nothing(self):
        self.on()
        r = self.watch('-n')
        self.assertEqual(self.sender.got, [])
        self.assertIn("would: issue-651: s70 waits for you; notified the owner's phone", r.stdout)
        self.assertEqual(self.waits(), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, 'config', 'push-key.pem')))

    def test_a_send_that_fails_is_logged_once_and_tried_again(self):
        self.sender.status = 500
        self.on()
        r1 = self.watch()
        r2 = self.watch()
        self.assertEqual(len(self.sender.got), 2)   # tried again on the next pass
        self.assertEqual(self.waits(), ['issue-651: s70 waits for you; the notification failed (HTTP 500)'])
        self.sender.status = 201
        self.watch()
        self.assertEqual(len(self.sender.got), 3)
        self.assertIn("issue-651: s70 waits for you; notified the owner's phone", self.logged())
        self.assertEqual(r1.returncode, r2.returncode)

    def test_one_that_takes_it_is_enough(self):
        self.sender.paths[f'/{SECRET}/ill'] = 500
        self.on(self.sender.endpoint('ill'), self.sender.endpoint('phone'))
        self.watch()
        self.watch()   # the row is notified: the one that failed is not asked again for it
        self.assertEqual(self.waits(), ["issue-651: s70 waits for you; notified the owner's phone (1 of 2 failed: HTTP 500)"])
        self.assertEqual([g['path'] for g in self.sender.got], [f'/{SECRET}/ill', f'/{SECRET}/phone'])
        self.assertEqual(len(self.endpoints()), 2)

    def test_one_gone_and_one_failing_do_not_keep_the_others_from_theirs(self):
        self.sender.paths.update({f'/{SECRET}/old': 410, f'/{SECRET}/ill': 500})
        self.on(*(self.sender.endpoint(x) for x in ('old', 'ill', 'phone', 'desk')))
        self.watch()
        self.assertEqual([g['path'].split('/')[-1] for g in self.sender.got], ['old', 'ill', 'phone', 'desk'])
        self.assertEqual(self.waits(), ["issue-651: s70 waits for you; notified the owner's phone (1 of 3 failed: HTTP 500)"])
        self.assertEqual(len(self.endpoints()), 3)

    def test_one_that_is_gone_is_removed_and_nothing_is_said_sent(self):
        for status in (404, 410):
            with self.subTest(status=status):
                self.sender.status = status
                self.on()
                self.watch()
                self.assertEqual(self.endpoints(), [])
                self.assertEqual(self.waits(), [])
        self.assertEqual(len(self.sender.got), 2)
        self.sender.status = 201   # subscribed again: the row still waits, and is sent
        self.on()
        self.watch()
        self.assertEqual(self.waits(), ["issue-651: s70 waits for you; notified the owner's phone"])

    def test_a_push_service_that_is_not_there_does_not_break_the_pass(self):
        gone = PushService()
        self.on(gone.endpoint())
        gone.close()
        base = self.watch()
        self.assertEqual(self.waits(), ['issue-651: s70 waits for you; the notification failed (it could not be reached)'])
        # the pass went on to its end: the leftovers' step, after it, ran (it reads since; nothing to list)
        os.remove(os.path.join(self.root, 'config', 'push-subscriptions.json'))
        self.assertEqual(self.watch().returncode, base.returncode)

    def test_without_python3_cryptography_it_is_said_once(self):
        self.on()
        env = {'PYTHONPATH': no_cryptography(os.path.join(self.root, 'none'))}
        base = self.watch(**env)
        self.watch(**env)
        self.assertEqual(self.sender.got, [])
        self.assertEqual(self.waits(), ['issue-651: s70 waits for you; the notification failed '
                                        '(python3-cryptography is not installed)'])
        self.assertEqual(self.watch().returncode, base.returncode)   # installed: sent on the next pass
        self.assertEqual(len(self.sender.got), 1)

    def test_a_broken_file_of_subscriptions_is_said_once_and_left(self):
        p = os.path.join(self.root, 'config', 'push-subscriptions.json')
        with open(p, 'w') as f:
            f.write('{broken')
        self.watch()
        self.watch()
        self.assertEqual(self.waits(), ['issue-651: s70 waits for you; the notification failed '
                                        '(push-subscriptions.json cannot be read)'])
        with open(p) as f:
            self.assertEqual(f.read(), '{broken')


if __name__ == '__main__':
    unittest.main()
