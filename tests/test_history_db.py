"""Bosun's history is in its database alone (#187): a move to another host is the database file and the settings folder.
The build logs, the watcher's records and its log, and the push subscriptions are kept in bosun.db; what was in files
before is read in once, said once, and the files go, as samples.jsonl does once it is read in. A finished build's log is
read from the database (bosun out, the page); the watcher with a fresh BOSUN_ROOT does not queue again an issue the
database says it queued; a push reaches the browsers the database holds; History is the same on a fresh BOSUN_ROOT with
the database alone; and where the database cannot be read or written, the watcher queues nothing and says so. Every
file is in a folder of the tests' own, and every program it asks a stand-in."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import helpers
from helpers import NO_PROC, NOW, WEB, on_samples, server
from pushstub import PushService, subscribe
import test_trackers_bosun as tb
import test_bosun as tbo
from test_watch_report import FAKES as WATCH_FAKES

import store

HISTORY = os.path.join(WEB, 'history.py')
ASSIGNED_AT = '2026-12-13T10:00:00Z'   # when the stand-in gh says an issue was assigned to the bot


def history(*args, env):
    return subprocess.run([sys.executable, HISTORY, *args], env=env, capture_output=True, text=True, timeout=60)


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w') as f:
        f.write(text)


def rows(db, q, *a):
    con = sqlite3.connect(db)
    try:
        return con.execute(q, a).fetchall()
    finally:
        con.close()


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root, self.config = os.path.join(self.dir, 'root'), os.path.join(self.dir, 'config')
        self.db = os.path.join(self.dir, 'state', 'bosun.db')
        os.makedirs(os.path.join(self.root, 'watch'))
        os.makedirs(self.config)
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith('BOSUN_')}, 'BOSUN_ROOT': self.root,
                    'BOSUN_CONFIG': self.config, 'BOSUN_DB': self.db, 'BOSUN_PROC': NO_PROC, 'HOME': self.dir}

    def history(self, *args, env=None):
        return history(*args, env={**self.env, **(env or {})})


class ReadIn(Folder):
    """What there is in files is read into the database once, said once, and the files go."""

    def setUp(self):
        super().setUp()
        w = os.path.join(self.root, 'watch')
        self.log = ('2026-12-09T08:00:00+00:00 issue-5: started as s70; said [started] on #5\n'
                    '2026-12-09T09:00:00+00:00 issue-5: finished (report); closed its window\n')
        for name, text in (('assigned-5', ASSIGNED_AT + '\n'), ('blocked-7', '#3, #4\n'),
                           ('bosun-assigned-12', ASSIGNED_AT + '\n'), ('bosun-12.enqueued', ''),
                           ('told-41-abc1234', ''), ('uplift-42-def5678', ''), ('watch.log', self.log),
                           ('since', '2026-12-09T08:00:00+00:00\n'), ('issues', '5 OPEN true feature\n')):
            write(os.path.join(w, name), text)
        logs = os.path.join(self.root, 'logs')
        write(os.path.join(logs, 'b6.log'), 'compiling\nerror: it failed\n')   # a build that ended
        write(os.path.join(logs, 'b7.log'), 'running still\n')                 # one that runs: its mark is beside it
        write(os.path.join(logs, '.b7.start'), '')
        self.endpoint = 'https://web.push.example/a-secret/phone'
        subscribe(self.config, self.endpoint)
        write(os.path.join(self.config, 'push-key.pem'), 'the key\n')

    def test_read_in_once_said_once_and_the_files_go(self):
        r = self.history('get', 'assigned-5')
        self.assertEqual((r.returncode, r.stdout), (0, ASSIGNED_AT + '\n'), r.stderr)
        self.assertIn('read in', r.stderr)
        self.assertIn(self.db, r.stderr)
        self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
        # the files read in are gone; a running build's log, the settings and what is no record stay
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, 'watch'))), ['issues', 'since'])
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, 'logs'))), ['.b7.start', 'b7.log'])
        self.assertEqual(sorted(os.listdir(self.config)), ['push-key.pem'])
        # said once
        r = self.history('get', 'blocked-7')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '#3, #4\n', ''))

    def test_each_kind_is_there_after(self):
        self.assertEqual(self.history('lines').stdout, self.log)
        self.assertEqual(self.history('items', 'blocked-').stdout, 'blocked-7\t#3, #4\n')
        for key in ('bosun-assigned-12', 'bosun-12.enqueued', 'told-41-abc1234', 'uplift-42-def5678'):
            self.assertEqual(self.history('has', key).returncode, 0, key)
        self.assertEqual(self.history('has', 'assigned-6').returncode, 1)
        r = self.history('build-out', '6')
        self.assertEqual((r.returncode, r.stdout), (0, 'compiling\nerror: it failed\n'))
        self.assertEqual(self.history('build-out', '7').returncode, 1)   # still running: not read in
        out = subprocess.run([sys.executable, '-c', 'import push; print(push.endpoints())'], capture_output=True, text=True,
                             env={**self.env, 'PYTHONPATH': WEB}, timeout=60)
        self.assertEqual(out.stdout, f'{[self.endpoint]}\n', out.stderr)

    def test_not_read_in_twice(self):
        self.history('ok')
        write(os.path.join(self.root, 'watch', 'watch.log'), '2026-12-10T08:00:00+00:00 issue-9: written later\n')
        write(os.path.join(self.root, 'watch', 'assigned-9'), ASSIGNED_AT + '\n')
        self.assertEqual(self.history('lines').stdout, self.log)
        self.assertEqual(self.history('has', 'assigned-9').returncode, 1)
        self.assertTrue(os.path.exists(os.path.join(self.root, 'watch', 'watch.log')))

    def test_the_server_reads_in_as_it_starts(self):
        s = store.Store(self.db, root=self.root, config=self.config, say=(said := []).append)
        self.addCleanup(s.close)
        self.assertTrue(s.open())
        self.assertEqual(len([x for x in said if 'read in' in x]), 1, said)
        self.assertEqual(rows(self.db, "SELECT value FROM records WHERE key = 'assigned-5'"), [(ASSIGNED_AT,)])
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, 'watch'))), ['issues', 'since'])
        self.assertEqual(self.history('lines').stdout, self.log)


class Upgrade(Folder):
    """A database of #166 (schema 1) is taken on, by the server or by bosun, whichever opens it first."""

    def old(self):
        os.makedirs(os.path.dirname(self.db))
        con = sqlite3.connect(self.db)
        for q in store.SCHEMA[:4]:
            con.execute(q)
        con.execute("INSERT INTO host VALUES (?, ?, 0)", (NOW, json.dumps({'t': NOW})))
        con.execute('PRAGMA user_version = 1')
        con.commit()
        con.close()

    def test_by_bosun(self):
        self.old()
        self.assertEqual(self.history('set', 'assigned-5', ASSIGNED_AT).returncode, 0)
        self.assertEqual(rows(self.db, 'PRAGMA user_version'), [(store.VERSION,)])
        s = store.Store(self.db, say=lambda x: None)
        self.addCleanup(s.close)
        self.assertTrue(s.open())
        self.assertEqual(s.hosts(0), [{'t': NOW}])

    def test_by_the_server(self):
        self.old()
        s = store.Store(self.db, say=lambda x: None)
        self.assertTrue(s.open())
        s.close()
        self.assertEqual(rows(self.db, 'PRAGMA user_version'), [(store.VERSION,)])
        self.assertEqual(self.history('get', 'assigned-5').returncode, 1)


class SamplesJsonl(Folder):
    def test_removed_once_read_in(self):
        jsonl = os.path.join(self.dir, 'samples.jsonl')
        write(jsonl, json.dumps({'t': NOW, 'cores': 1}) + '\n')
        s = store.Store(self.db, jsonl, say=lambda x: None)
        s.open()
        self.assertEqual(s.hosts(0), [{'t': NOW, 'cores': 1}])
        s.close()
        self.assertFalse(os.path.exists(jsonl))

    def test_removed_where_it_was_read_in_before(self):
        jsonl = os.path.join(self.dir, 'samples.jsonl')
        s = store.Store(self.db, jsonl, say=lambda x: None)
        s.open()
        s.close()
        write(jsonl, json.dumps({'t': NOW}) + '\n')   # left by a Bosun that did not remove it
        s = store.Store(self.db, jsonl, say=lambda x: None)
        s.open()
        s.close()
        self.assertFalse(os.path.exists(jsonl))


class BuildLog(tbo.Base):
    """A finished build's log is in the database: bosun out reads it there, and no file of it is left."""

    def test_a_finished_builds_log_goes_into_the_database(self):
        r = subprocess.run(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-build "$@"', tbo.BOSUN,
                            'sh', '-c', 'for i in $(seq 1 40); do echo "line $i"; done; exit 3'],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 3, r.stderr)
        logs = os.path.join(self.env['BOSUN_ROOT'], 'logs')
        self.assertNotIn('b7.log', os.listdir(logs))
        self.assertEqual(self.bosun('out', 'b7'), [f'line {i}' for i in range(11, 41)])

    def test_out_reads_a_log_held_only_in_the_database(self):
        r = history('build-in', '12', 'issue-9/check', str(NOW - 60), '-', env=self.env,)
        self.assertNotEqual(r.returncode, 0)   # no file: nothing read in
        f = os.path.join(self.dir, 'b12.log')
        write(f, ''.join(f'line {i}\n' for i in range(1, 6)))
        r = history('build-in', '12', 'issue-9/check', str(NOW - 60), f, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(f))
        self.assertEqual(self.bosun('out', 'b12'), [f'line {i}' for i in range(1, 6)])


class Page(unittest.TestCase):
    """The page on a fresh BOSUN_ROOT, with the database alone: the same History, and a build's log opens."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(on_samples())
        server._info_cache.clear()

    def host(self, db, tsp):
        """The page's server on this database, with these queues."""
        s = store.Store(db, say=lambda x: None)
        self.addCleanup(s.close)
        self.assertTrue(s.open())
        kept = store.Kept(db)
        self.addCleanup(kept.close)
        for k, v in (('STORE', s), ('KEPT', kept), ('LOG', server.KeptLog()), ('tsp', tsp)):
            p = mock.patch.object(server, k, v)
            p.start()
            self.addCleanup(p.stop)
        server._info_cache.clear()
        return s

    def shown(self):
        with mock.patch('time.time', return_value=NOW):
            h = server.collect()['history']
        return [(d['queue'], d['id'], d['label'], d.get('start'), d.get('end'), d.get('exit'), d.get('outcome'))
                for d in h]

    def test_the_same_history_and_a_builds_log_on_a_fresh_root(self):
        a = os.path.join(self.dir, 'a', 'bosun.db')
        kept = store.Kept(a)
        self.addCleanup(kept.close)
        for line in helpers.sample('watch', 'watch.log').splitlines():
            kept.append(line)
        kept.put_build(6, NOW - 7200, 'issue-9/check', NOW - 7140, b'error: it failed\nthe end\n')
        s = self.host(a, helpers.fake_tsp)
        before = self.shown()
        self.assertTrue(any(q == 'builds' and i == 6 for q, i, *_ in before), before)
        server.record_finished()   # as the server's pass does
        self.assertTrue(s.flush())
        s.close()
        server.KEPT.close()   # the server stopped, as for a move: what its -wal held is in the file
        kept.close()
        b = os.path.join(self.dir, 'b', 'bosun.db')
        os.makedirs(os.path.dirname(b))
        shutil.copy(a, b)
        self.host(b, lambda queue, *args: None)   # a fresh BOSUN_ROOT: no queue there yet
        self.assertEqual(self.shown(), before)
        got = server.job_log('builds', 6)
        self.assertIsNotNone(got)
        self.assertEqual(got['lines'], ['error: it failed', 'the end'])
        self.assertEqual(server.log_raw('builds', 6), b'error: it failed\nthe end\n')
        self.assertEqual(server.detail('builds', 6)['label'], 'issue-9/check')


class Requeue(tb.Base):
    """The watcher on a fresh BOSUN_ROOT does not queue an issue the database says it queued on the other host."""

    def test_not_queued_again_on_a_fresh_root_with_the_database(self):
        db = os.path.join(self.dir, f'moved-{id(self)}', 'bosun.db')
        env = {'BOSUN_DB': db}
        self.assigned('example/watchbill', 5)
        self.assigned('example/bosun', 12)
        r = self.bosun('watch', env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(q[0] for q in self.queued()), ['bosun-12', 'issue-5'])
        self.assertEqual([f for f in os.listdir(os.path.join(self.root, 'watch')) if 'assigned' in f or 'enqueued' in f], [])
        # another host: a fresh root, the same database and settings
        old = self.root
        self.root = tempfile.mkdtemp(dir=self.dir)
        for d in ('watch', 'gh', 'reports'):
            os.makedirs(os.path.join(self.root, d))
        shutil.copy(os.path.join(old, 'watch', 'since'), os.path.join(self.root, 'watch', 'since'))
        self.assigned('example/watchbill', 5)
        self.assigned('example/bosun', 12)
        r = self.bosun('watch', env={**env, 'BOSUN_ROOT': self.root, 'BOSUN_REPORTS': os.path.join(self.root, 'reports')})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.queued(), [])

    def test_a_record_held_only_in_the_database(self):
        db = os.path.join(self.root, 'elsewhere', 'bosun.db')
        r = history('set', 'assigned-5', ASSIGNED_AT, env={**self.env, 'BOSUN_DB': db})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assigned('example/watchbill', 5)
        self.bosun('watch', env={'BOSUN_DB': db})
        self.assertEqual(self.queued(), [])


class Unavailable(tb.Base):
    """Where the database cannot be read or written, the watcher queues nothing, and says so; the file is left as it is."""

    def test_a_database_that_cannot_be_read(self):
        db = os.path.join(self.root, 'state', 'bosun.db')
        write(db, 'this is no database, and it is not to be moved aside by the watcher\n' * 100)
        with open(db, 'rb') as f:
            was = f.read()
        self.assigned('example/watchbill', 5)
        r = self.bosun('watch', env={'BOSUN_DB': db})
        self.assertEqual(self.queued(), [])
        self.assertIn(db, r.stderr)
        self.assertIn('not queued', r.stderr)
        with open(db, 'rb') as f:
            self.assertEqual(f.read(), was)
        self.assertEqual(sorted(os.listdir(os.path.dirname(db))), ['bosun.db'])
        r = history('get', 'assigned-5', env={**self.env, 'BOSUN_DB': db})
        self.assertEqual(r.returncode, 2)
        self.assertIn(db, r.stderr)

    @unittest.skipIf(os.geteuid() == 0, 'root writes a file that is read-only')
    def test_a_database_that_cannot_be_written(self):
        db = os.path.join(self.root, 'state', 'bosun.db')
        self.assertEqual(history('ok', env={**self.env, 'BOSUN_DB': db}).returncode, 0)
        os.chmod(db, 0o444)
        self.addCleanup(os.chmod, db, 0o644)
        self.assigned('example/watchbill', 5)
        r = self.bosun('watch', env={'BOSUN_DB': db})
        self.assertEqual(self.queued(), [])   # it could not be kept that it was queued: it is not
        self.assertIn('not queued', r.stderr)


class Locked(tb.Base):
    """Another program holds the database's lock past the wait: the watcher queues nothing, and says so."""

    def test_a_database_locked(self):
        db = os.path.join(self.root, 'state', 'bosun.db')
        self.assertEqual(history('ok', env={**self.env, 'BOSUN_DB': db}).returncode, 0)
        other = sqlite3.connect(db, isolation_level=None)
        self.addCleanup(other.close)
        other.execute('BEGIN EXCLUSIVE')
        self.assigned('example/watchbill', 5)
        r = self.bosun('watch', env={'BOSUN_DB': db, 'BOSUN_DB_WAIT': '0.2'})
        self.assertEqual(self.queued(), [])
        self.assertIn('not queued', r.stderr)
        self.assertIn('locked', r.stderr)
        other.execute('ROLLBACK')
        self.bosun('watch', env={'BOSUN_DB': db})   # free again: it is queued, once
        self.assertEqual([q[0] for q in self.queued()], ['issue-5'])


class Push(unittest.TestCase):
    """A push reaches the browsers subscribed on the other host: their subscriptions are in the database."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        bin_ = os.path.join(self.dir, 'bin')
        os.makedirs(bin_)
        for name, text in WATCH_FAKES.items():
            write(os.path.join(bin_, name), text)
            os.chmod(os.path.join(bin_, name), 0o755)
        self.env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': self.dir, 'TZ': 'UTC',
                    'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_REPO': 'example/repo', 'BOSUN_BOT': 'the-bot',
                    'BOSUN_PROC': NO_PROC, 'BOSUN_CHECKOUT': os.path.join(self.dir, 'no-checkout'),
                    'BOSUN_DB': os.path.join(self.dir, 'a', 'bosun.db')}
        self.sender = PushService()
        self.addCleanup(self.sender.close)

    def root(self, name):
        r = os.path.join(self.dir, name)
        for d in ('tsp', 'reports', 'watch', 'config'):
            os.makedirs(os.path.join(r, d), exist_ok=True)
        write(os.path.join(r, 'watch', 'since'), '2026-12-09T08:00:00+00:00\n')
        return r

    def watch(self, root, db):
        return subprocess.run([tbo.BOSUN, 'watch'], env={
            **self.env, 'BOSUN_ROOT': root, 'BOSUN_REPORTS': os.path.join(root, 'reports'), 'BOSUN_DB': db,
            'BOSUN_CONFIG': os.path.join(root, 'config'), 'BOSUN_TEST_TSP': os.path.join(root, 'tsp')},
            capture_output=True, text=True, timeout=60)

    def test_a_push_reaches_the_browsers_subscribed_on_the_other_host(self):
        a, db = self.root('a'), os.path.join(self.dir, 'a', 'bosun.db')
        subscribe(os.path.join(a, 'config'), self.sender.endpoint())
        self.watch(a, db)   # nothing waits yet: no push; the subscription is read in
        self.assertEqual(self.sender.got, [])
        self.assertNotIn('push-subscriptions.json', os.listdir(os.path.join(a, 'config')))
        b, moved = self.root('b'), os.path.join(self.dir, 'b', 'state', 'bosun.db')
        os.makedirs(os.path.dirname(moved))
        shutil.copy(db, moved)
        shutil.rmtree(os.path.join(b, 'config'))
        shutil.copytree(os.path.join(a, 'config'), os.path.join(b, 'config'))
        with store.Kept(moved) as kept:
            kept.append('2026-12-09T08:00:00+00:00 issue-651: started as s70; said [started] on #651')
            kept.append('2026-12-09T09:00:00+00:00 issue-651: finished (report): waits for the owner; closed its window')
        write(os.path.join(b, 'reports', 'wb-651-report.md'), '# 651\n\nWaits for the owner: the first or the second?\n')
        r = self.watch(b, moved)
        self.assertEqual(r.returncode, 0, r.stderr)
        deadline = time.time() + 10
        while not self.sender.got and time.time() < deadline:
            time.sleep(0.1)
        self.assertEqual(len(self.sender.got), 1, r.stderr)
        self.assertIn("issue-651: s70 waits for you; notified the owner's phone", helpers.logged(moved))


if __name__ == '__main__':
    unittest.main()
