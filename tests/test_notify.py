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
import time
import unittest
from unittest import mock

import helpers
from helpers import NO_PROC, NOW, WEB, eta, on_samples, server
import store
from pushstub import SECRET, PushService, no_cryptography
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


class LogLine(unittest.TestCase):
    """The line of a subscription that is gone names no job: the log's other readers find nothing in it."""

    def test_no_reader_of_the_log_takes_it_for_a_job(self):
        line = eta.parse_log(f'2026-12-09T09:00:00+00:00 {notify.GONE}\n')
        self.assertEqual([x['name'] for x in line], [''])
        self.addCleanup(on_samples())
        log = server.LOG.get()
        more = sorted(log + line, key=lambda x: x['t'])
        for read in (eta.history, server.logged_sessions, server.waits):
            self.assertEqual(read(more), read(log), read)
        out = []
        for x in (log, more):
            with mock.patch.object(server.LOG, 'get', lambda: x), mock.patch('time.time', return_value=NOW):
                server._info_cache.clear()
                out.append((server.collect(), server.detail('sessions', 48), server.for_you_now()))
        self.assertEqual(json.dumps(out[0], default=str), json.dumps(out[1], default=str))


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
        helpers.add_log(helpers.db_of(self.root), text)   # the watcher's log is in the database (#187)

    def report(self, text):
        with open(os.path.join(self.root, 'reports', 'wb-651-report.md'), 'w') as f:
            f.write(text)

    def kept(self):
        """The database, which holds the subscriptions (#187)."""
        return store.Kept(helpers.db_of(self.root), config=os.path.join(self.root, 'config'))

    def put(self, record):
        with self.kept() as k:
            k.set(store.SUBSCRIPTIONS, record if isinstance(record, str) else json.dumps(record))

    def on(self, *endpoints):
        """These browsers subscribed, and nothing else kept of them, as pushstub.subscribe has them."""
        self.put({'subscriptions': [{'endpoint': e, 'added': 1796810400} for e in endpoints or [self.sender.endpoint()]]})

    def endpoints(self):
        return [x['endpoint'] for x in self.record()['subscriptions']]

    def watch(self, *args, **env):
        r = subprocess.run([BOSUN, 'watch', *args], env={
            **self.env, 'BOSUN_ROOT': self.root, 'BOSUN_REPORTS': os.path.join(self.root, 'reports'),
            'BOSUN_CONFIG': os.path.join(self.root, 'config'), 'BOSUN_TEST_TSP': os.path.join(self.root, 'tsp'), **env},
            capture_output=True, text=True, timeout=60)
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        self.assertNotIn('127.0.0.1', r.stdout + r.stderr)
        return r

    def logged(self):
        text = '\n'.join(helpers.kept_log(helpers.db_of(self.root)))
        self.assertNotIn(SECRET, text)
        self.assertNotIn('127.0.0.1', text)
        return [ln.split(' ', 1)[1] for ln in text.splitlines() if re.match(r'^\d{4}-\d\d-\d\dT', ln)]

    def asked(self):
        """The browsers asked since it was last called, sorted: they are sent to side by side."""
        got, self.seen = self.sender.got[getattr(self, 'seen', 0):], len(self.sender.got)
        return sorted(g['path'].split('/')[-1] for g in got)

    def record(self):
        with self.kept() as k:
            return json.loads(k.get(store.SUBSCRIPTIONS))

    def second(self):
        """Another session that waits for the owner, issue-652 as s71, stopped later than issue-651."""
        self.log('2026-12-09T08:00:00+00:00 issue-652: started as s71; said [started] on #652\n'
                 '2026-12-09T09:30:00+00:00 issue-652: finished (report): waits for the owner; closed its window\n')
        with open(os.path.join(self.root, 'reports', 'wb-652-report.md'), 'w') as f:
            f.write('# 652\n\nWaits for the owner: now or later?\n')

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
        self.assertEqual(self.asked(), ['desk', 'phone'])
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
        self.put({'subscriptions': []})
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

    SENT = "issue-651: s70 waits for you; notified the owner's phone"

    def test_one_that_failed_is_asked_again_until_it_takes_it_and_the_row_is_said_once(self):
        self.sender.paths[f'/{SECRET}/ill'] = 500
        self.on(self.sender.endpoint('ill'), self.sender.endpoint('phone'))
        for want in (['ill', 'phone'], ['ill'], ['ill']):   # the one that took it is not asked again
            self.watch()
            self.assertEqual(self.asked(), want)
        self.sender.paths.clear()
        self.watch()
        self.assertEqual(self.asked(), ['ill'])
        self.watch()
        self.assertEqual(self.asked(), [])
        self.assertEqual(self.waits(), [self.SENT + ' (1 of 2 failed: HTTP 500)'])

    def test_one_gone_and_one_failing_do_not_keep_the_others_from_theirs(self):
        self.sender.paths.update({f'/{SECRET}/old': 410, f'/{SECRET}/ill': 500})
        self.on(*(self.sender.endpoint(x) for x in ('old', 'ill', 'phone', 'desk')))
        self.watch()
        self.assertEqual(self.asked(), ['desk', 'ill', 'old', 'phone'])
        self.assertEqual(self.waits(), [self.SENT + ' (1 of 3 failed: HTTP 500)'])
        self.assertEqual(len(self.endpoints()), 3)
        self.watch()
        self.assertEqual(self.asked(), ['ill'])

    def test_a_browser_subscribed_after_the_row_was_told_is_not_sent_it(self):
        self.on()
        self.watch()
        self.asked()
        kept = self.record()
        kept['subscriptions'].append({'endpoint': self.sender.endpoint('new'), 'added': 1})
        self.put(kept)
        self.watch()
        self.assertEqual(self.asked(), [])

    def test_a_lost_record_sends_nothing_told_in_the_log_again(self):
        self.on()
        self.watch()
        self.on(self.sender.endpoint('phone'), self.sender.endpoint('desk'))   # the file anew, with no record of the row
        self.asked()
        self.watch()
        self.assertEqual(self.asked(), [])

    def test_nothing_is_kept_of_a_row_that_has_left(self):
        self.sender.status = 500
        self.on()
        self.watch()
        self.assertIn('sessions/70/', json.dumps(self.record()))
        self.log('2026-12-09T10:00:00+00:00 issue-651: started as s71; said [started] on #651\n')
        self.watch()
        self.assertNotIn('sessions/70/', json.dumps(self.record()))
        self.assertEqual(len(self.sender.got), 1)

    def test_a_pass_ended_midway_sends_no_browser_the_same_row_twice(self):
        # desk answers the first row and hangs at the second; the pass is ended there, as at a reboot
        self.second()
        self.sender.hang[f'/{SECRET}/desk'] = 1
        self.on(self.sender.endpoint('desk'), self.sender.endpoint('phone'))
        env = {**self.env, 'BOSUN_ROOT': self.root, 'BOSUN_REPORTS': os.path.join(self.root, 'reports'),
               'BOSUN_CONFIG': os.path.join(self.root, 'config'), 'BOSUN_TEST_TSP': os.path.join(self.root, 'tsp')}
        p = subprocess.Popen(['python3', os.path.join(WEB, 'notify.py'), 'pass'], env=env, stdout=subprocess.PIPE, text=True)
        try:
            first = p.stdout.readline()   # it comes as soon as the row is sent, not at the end of the pass
            self.assertIsNone(p.poll())
            self.assertEqual(first, "issue-652: s71 waits for you; notified the owner's phone\n")
            for _ in range(200):
                owes = {s['endpoint'].split('/')[-1]: s.get('owes', []) for s in self.record()['subscriptions']}
                if not owes['phone']:
                    break
                time.sleep(0.02)
        finally:
            p.kill()
            p.communicate()
        self.assertEqual(self.asked(), ['desk', 'desk', 'phone', 'phone'])
        self.sender.hang.clear()
        self.watch()   # neither line reached the log: both are written now, and the one row owed is sent to its browser
        self.assertEqual(self.asked(), ['desk'])
        self.assertEqual(sorted(self.waits()), [self.SENT, "issue-652: s71 waits for you; notified the owner's phone"])
        self.watch()
        self.assertEqual(self.asked(), [])
        self.assertEqual(len(self.waits()), 2)

    def test_a_subscription_that_is_gone_is_said_without_its_address(self):
        self.sender.paths[f'/{SECRET}/old'] = 410
        self.second()
        self.on(self.sender.endpoint('old'), self.sender.endpoint('phone'))
        self.watch()
        self.assertEqual([x for x in self.logged() if 'gone' in x], ["a browser's subscription is gone; removed"])
        self.assertEqual(self.asked(), ['old', 'phone', 'phone'])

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
        with self.kept() as k:
            k.delete(store.SUBSCRIPTIONS)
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

    def test_a_broken_record_of_subscriptions_is_said_once_and_left(self):
        self.put('{broken')
        self.watch()
        self.watch()
        self.assertEqual(self.waits(), ['issue-651: s70 waits for you; the notification failed '
                                        '(the push subscriptions cannot be read)'])
        with self.kept() as k:
            self.assertEqual(k.get(store.SUBSCRIPTIONS), '{broken')


if __name__ == '__main__':
    unittest.main()
