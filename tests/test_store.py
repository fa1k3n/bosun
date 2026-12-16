"""The load of every job kept in an SQLite database (#166): its schema, the samples and the lines written and read back, a
restart with a job running and with one ended meanwhile, an id used again, the thinning, samples.jsonl read in once, a
database that is lost, corrupt, locked or cannot be written, and what the page is given of a job that ended. Every file is
in a folder of the tests' own."""
import contextlib
import http.client
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from helpers import NO_PROC, NOW, STATE, WEB, on_samples, server

import load
import store
from test_load import HZ, PAGE, buckets, gaps

DAY = 86400
JOB, START = 'builds/7', NOW - 60
RUN = (START, 'issue-11/suite')


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path, self.jsonl = os.path.join(self.dir, 'state', 'bosun.db'), os.path.join(self.dir, 'samples.jsonl')
        self.said, self.clock = [], NOW   # the database's clock is the test's: what is thinned goes by it
        p = mock.patch.object(store, 'time', mock.Mock(wraps=time, time=lambda: self.clock))
        p.start()
        self.addCleanup(p.stop)

    def store(self, **kw):
        """A Bosun's database, open."""
        s = store.Store(self.path, **{'jsonl': self.jsonl, 'say': self.said.append, **kw})
        self.addCleanup(s.close)
        s.open()
        return s

    def sql(self, q, *a):
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            return db.execute(q, a).fetchall()


class Bosun:
    """The load of one Bosun with its database: its jobs run as the test says, sampled on a clock of the test's."""

    def __init__(self, kept, began=NOW - 5000, over=lambda job: True):
        self.store = kept
        self.loads = load.Loads(read=lambda host, text: None, say=lambda s: None, store=kept, over=over)
        self.loads.began = began
        self.loads.adopt(kept.unfinished())

    def sample(self, t, cpu, pages=10, run=RUN, job=JOB):
        """A sample at t, when the job has used cpu seconds."""
        w = {job: {'host': None, 'run': run, 'start': run[0], 'pid': 10}}
        self.loads.keep(w, t)
        with mock.patch('time.time', return_value=t):
            self.loads.add({'hz': HZ, 'page': PAGE, 'up': t - NOW + 5000, 'scopes': {}, 'panes': {}, 'env': {}, 'procs': {
                10: {'name': 'x', 'ppid': 1, 'own': round(cpu * HZ), 'kids': 0, 'start': 1000, 'pages': pages}}}, w, t)

    def run(self, frm, to, cores=1.0, **kw):
        for t in range(frm, to, 5):
            self.sample(t, cores * (t - NOW + 100), **kw)

    def save(self):
        self.loads.save()
        return self.store.flush()

    def series(self, job=JOB):
        return self.loads.series().get(job)


class First(Folder):
    def test_the_schema_is_made_on_the_first_start_for_its_user_alone(self):
        s = self.store()
        self.assertIsNotNone(s.db)
        self.assertEqual({n for n, in self.sql("SELECT name FROM sqlite_master WHERE type = 'table'")}, {'meta', 'jobs', 'samples', 'host'})
        self.assertEqual(self.sql('PRAGMA journal_mode'), [('wal',)])
        self.assertEqual([os.stat(p).st_mode & 0o777 for p in (os.path.dirname(self.path), self.path)], [0o700, 0o600])
        self.assertEqual(len(self.said), 1)
        self.assertIn(self.path, self.said[0])

    def test_a_second_start_finds_it_and_says_nothing(self):
        self.store().close()
        self.said.clear()
        self.assertIsNotNone(self.store().db)
        self.assertEqual(self.said, [])

    def test_the_path_is_the_persons_state_but_for_a_trial(self):
        home = os.path.join(self.dir, 'home')

        def path(**env):
            e = {k: v for k, v in os.environ.items() if k not in ('BOSUN_DB', 'BOSUN_ROOT', 'BOSUN_WEB_STATE')}
            return subprocess.run([sys.executable, '-c', 'import server; print(server.DB)'], cwd=WEB, env={**e, 'HOME': home, **env},
                                  capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(path(), home + '/.local/state/bosun/bosun.db')
        self.assertEqual(path(BOSUN_ROOT='/r'), '/r/web/bosun.db')
        self.assertEqual(path(BOSUN_WEB_STATE='/s'), '/s/bosun.db')
        self.assertEqual(path(BOSUN_ROOT='/r', BOSUN_DB='~/x.db'), home + '/x.db')
        self.assertFalse(os.path.exists(home))   # reading the module opens nothing: the watcher imports it too

    def test_no_test_has_the_persons(self):
        self.assertTrue(server.DB.startswith(STATE), server.DB)

    def test_a_setting_that_is_no_number_of_days_is_the_default(self):
        for v, want in (('', 30), ('x', 30), ('0', 30), ('-3', 30), ('nan', 30), ('inf', 30), ('14', 14), ('0.5', 0.5)):
            with mock.patch.dict(os.environ, {'BOSUN_LOAD_DAYS': v}):
                self.assertEqual(store.days('BOSUN_LOAD_DAYS', 30), want, v)


class Kept(Folder):
    def test_samples_are_written_and_read_back(self):
        b = Bosun(self.store())
        b.sample(NOW, 100)
        b.sample(NOW + 5, 107.5, pages=20)
        self.assertEqual(self.sql('SELECT * FROM samples'), [])   # in batches, not one by one
        self.assertTrue(b.save())
        self.assertEqual(self.sql('SELECT jobs.job, start, label, t, cores, mem FROM samples JOIN jobs ON jobs.id = samples.job ORDER BY t'),
                         [(JOB, START, RUN[1], NOW, None, 10 * PAGE), (JOB, START, RUN[1], NOW + 5, 1.5, 20 * PAGE)])
        b.save()
        self.assertEqual(self.sql('SELECT count(*) FROM samples'), [(2,)])

    def test_a_finished_jobs_line_is_the_rows_and_written_once(self):
        b = Bosun(self.store())
        b.run(NOW, NOW + 3600, cores=2.0)
        line = b.series()
        b.loads.keep({}, NOW + 3600)
        self.assertEqual([json.loads(r[3]) for r in b.store.runs(JOB)[0]], [line])   # at once, before it is written
        b.save()
        rows = self.sql('SELECT start, label, ended, line FROM jobs')
        self.assertEqual([(r[:3], json.loads(r[3])) for r in rows], [((START, RUN[1], NOW + 3595), line)])
        self.assertLessEqual(len(line), load.MOST + 1)   # each point, and where the first begins
        b.store.close()
        for _ in range(2):   # and no later start of Bosun writes it again
            c = Bosun(self.store())
            c.loads.keep({}, NOW + 7200)
            c.save()
            self.assertEqual(c.loads.series(), {})
            self.assertEqual(self.sql('SELECT start, label, ended, line FROM jobs'), rows)
            c.store.close()

    def test_a_job_whose_processes_were_never_seen_keeps_nothing(self):
        b = Bosun(self.store())
        w = {JOB: {'host': None, 'run': RUN, 'start': START, 'pid': 99}}
        b.loads.add({'hz': HZ, 'page': PAGE, 'up': 1, 'scopes': {}, 'panes': {}, 'env': {}, 'procs': {}}, w, NOW)
        b.loads.keep({}, NOW + 5)
        b.save()
        self.assertEqual(self.sql('SELECT * FROM jobs'), [])


class Restart(Folder):
    def test_a_running_jobs_line_is_what_it_would_have_been(self):
        whole, b = Bosun(self.store()), None
        whole.run(NOW, NOW + 2 * 3600)
        whole.store.close()
        os.remove(self.path)
        for part in range(4):   # the same job, with Bosun started again three times and no time between
            b = Bosun(self.store(), began=NOW + part * 1800 if part else NOW - 5000)
            b.loads.jobs.get(JOB, {}).update(last={'up': part * 1800 - 5 + 5000, 'procs': {10: {
                'name': 'x', 'ppid': 1, 'own': (part * 1800 - 5 + 100) * HZ, 'kids': 0, 'start': 1000, 'pages': 10}}})
            b.run(NOW + part * 1800, NOW + (part + 1) * 1800)
            b.save()
            b.store.close()
        self.assertEqual(b.series(), whole.series())

    def test_the_only_gap_is_the_downtime(self):
        a = Bosun(self.store(), began=NOW - 5000)
        a.run(NOW, NOW + 3600)
        a.save()
        before = a.series()
        a.store.close()
        b = Bosun(self.store(), began=NOW + 3700)
        self.assertEqual(b.series(), before)   # at once, before a sample
        b.run(NOW + 3700, NOW + 7200)
        s = b.series()
        self.assertEqual(gaps(s), [NOW + 3595])   # none at its start: it is known from then on, and not "when Bosun started"
        i = s.index([NOW + 3595, None, None])
        self.assertEqual(s[i + 1][:2], [NOW + 3700, None])
        self.assertEqual(s[0][0], NOW)
        self.assertLessEqual(len(b.loads.jobs[JOB]['points']), load.MOST)
        self.assertTrue(all(0.9 < x[2] < 1.1 for x in buckets(s) if x[2] is not None))

    def test_one_begun_before_the_first_bosun_says_still_when_that_began(self):
        run = (NOW - 900, 'x')
        a = Bosun(self.store(), began=NOW)
        a.run(NOW + 5, NOW + 20, run=run)
        a.save()
        a.store.close()
        b = Bosun(self.store(), began=NOW + 100)
        b.run(NOW + 105, NOW + 120, run=run)
        self.assertEqual(gaps(b.series()), [NOW, NOW + 15])

    def test_one_that_ended_meanwhile_gets_its_line_at_the_next_start(self):
        a = Bosun(self.store())
        a.run(NOW, NOW + 1800)
        a.save()
        line = a.series()
        a.store.close()
        b = Bosun(self.store(), began=NOW + 4000)
        b.loads.keep({}, NOW + 4000)
        b.save()
        self.assertEqual([json.loads(x) for x, in self.sql('SELECT line FROM jobs')], [line])

    def test_an_id_used_again_is_another_job(self):
        again = (NOW + 5000, RUN[1])   # the same label too: task-spooler's ids begin again after a reboot
        a = Bosun(self.store())
        a.run(NOW, NOW + 100)
        a.save()
        old = a.series()
        a.store.close()
        b = Bosun(self.store(), began=NOW + 5000)
        b.run(NOW + 5000, NOW + 5100, run=again)
        self.assertEqual((b.series()[0][0], gaps(b.series())), (NOW + 5000, []))
        new = b.series()
        b.loads.keep({}, NOW + 5100)
        b.save()
        self.assertEqual([(s, json.loads(x)) for s, x in self.sql('SELECT start, line FROM jobs ORDER BY start')], [(START, old), (again[0], new)])

    # ---- a queue that does not answer, or answers with nothing ----
    def test_a_job_missing_from_a_queue_that_does_not_say_it_ended_goes_on(self):
        b = Bosun(self.store(), over=lambda job: False)
        b.run(NOW, NOW + 100)
        b.loads.keep({}, NOW + 100)   # an empty list
        b.save()
        self.assertEqual(self.sql('SELECT line FROM jobs'), [(None,)])
        b.run(NOW + 105, NOW + 200)
        self.assertEqual((b.series()[0][0], gaps(b.series())), (NOW, []))
        b.loads.keep({}, NOW + 200)
        b.loads.keep({}, NOW + 200 + load.GONE)   # for long: it is taken to have ended
        self.assertIsNone(b.series())

    def test_one_taken_to_have_ended_that_runs_goes_on_with_its_line(self):
        for flushed in (False, True):
            run = (START + flushed, 'x')
            b = Bosun(self.store())
            b.run(NOW, NOW + 100, run=run)
            b.loads.keep({}, NOW + 100)
            if flushed:
                b.save()
            b.run(NOW + 200, NOW + 300, run=run)
            self.assertEqual((b.series()[0][0], gaps(b.series())), (NOW, [NOW + 95]))
            b.save()
            self.assertEqual(self.sql('SELECT line FROM jobs WHERE start = ?', run[0]), [(None,)])
            line = b.series()
            b.loads.keep({}, NOW + 300)
            b.save()
            self.assertEqual(json.loads(self.sql('SELECT line FROM jobs WHERE start = ?', run[0])[0][0]), line)
            b.store.close()

    def test_a_late_answer_of_a_backend_brings_no_ended_job_back(self):
        b = Bosun(self.store())
        b.run(NOW, NOW + 100)
        w = {JOB: {'host': 'me@laptop', 'run': RUN, 'start': START, 'pid': 10}}
        b.loads.keep({}, NOW + 100)
        b.loads.add({'hz': HZ, 'page': PAGE, 'up': 6000, 'scopes': {}, 'panes': {}, 'env': {}, 'procs': {
            10: {'name': 'x', 'ppid': 1, 'own': 1, 'kids': 0, 'start': 1000, 'pages': 10}}}, w, NOW + 101)
        self.assertIsNone(b.series())


class Thinned(Folder):
    def test_a_jobs_samples_go_after_30_days_and_its_line_stays(self):
        b = Bosun(self.store())
        b.run(NOW, NOW + 100)
        line = b.series()
        b.loads.keep({}, NOW + 100)
        b.sample(NOW + 20 * DAY, 1, job='builds/8', run=(NOW + 20 * DAY, 'y'))
        b.save()
        b.store.thin(NOW + 29 * DAY)
        self.assertEqual(self.sql('SELECT count(*) FROM samples'), [(21,)])
        b.store.thin(NOW + 31 * DAY)
        self.assertEqual(self.sql('SELECT t FROM samples'), [(NOW + 20 * DAY,)])
        self.assertEqual([json.loads(r[3]) for r in b.store.runs(JOB)[0]], [line])

    def test_a_job_that_runs_for_longer_keeps_its_whole_line(self):
        b = Bosun(self.store())
        b.run(NOW, NOW + 100)
        b.sample(NOW + 40 * DAY, 1)
        b.save()
        b.store.thin(NOW + 40 * DAY)
        self.assertEqual(self.sql('SELECT count(*) FROM samples'), [(1,)])
        before = b.series()
        b.store.close()
        self.assertEqual(Bosun(self.store()).series(), before)

    def test_the_hosts_samples_are_one_an_hour_after_7_days_with_the_highest_of_each(self):
        s = self.store()
        hour = NOW // 3600 * 3600
        for i in range(120):
            s.host({'t': hour + 30 * i, 'load1': 9.5 if i == 3 else 1.0, 'mem_used': 5, 'mem_available': 1 if i == 4 else 8, 'mem_total': 10,
                    'pswpin': i, 'slots': {'builds': 2 if i == 5 else 0}})
        s.host({'t': hour + 3600, 'load1': 2.0})
        s.flush()
        s.thin(hour + 7 * DAY + 1800)
        self.assertEqual(len(s.hosts(0)), 121)   # the hour is not over yet
        for _ in range(2):
            s.thin(hour + 7 * DAY + 3600)
            self.assertEqual(s.hosts(0), [{'t': hour + 3570, 'load1': 9.5, 'mem_used': 5, 'mem_available': 1, 'mem_total': 10, 'pswpin': 119,
                                           'slots': {'builds': 2}}, {'t': hour + 3600, 'load1': 2.0}])

    def test_the_settings_say_how_long(self):
        s = self.store(load_days=2, host_days=1)
        s.job(JOB, RUN, None, [[NOW, NOW, 0, 0, 1, False]], [(NOW, None, 1)])
        for i in range(10):
            s.host({'t': NOW + 30 * i})
        s.flush()
        s.thin(NOW + 2 * DAY + 10)
        self.assertEqual((self.sql('SELECT count(*) FROM samples'), self.sql('SELECT count(*) FROM host')), ([(0,)], [(1,)]))

    def test_it_is_done_by_itself(self):
        b = Bosun(self.store())
        b.run(NOW, NOW + 100)
        b.save()
        self.clock = NOW + 31 * DAY
        b.sample(self.clock, 1)
        b.save()
        self.assertEqual(self.sql('SELECT t FROM samples'), [(self.clock,)])


class Jsonl(Folder):
    def write(self, *rows):
        with open(self.jsonl, 'w') as f:
            f.write(''.join((json.dumps(r) if isinstance(r, dict) else r) + '\n' for r in rows))
        with open(self.jsonl, 'rb') as f:
            return f.read()

    def test_it_is_read_in_once_and_left(self):
        rows = [{'t': NOW - 60 + 30 * i, 'load1': i / 2, 'slots': {'builds': i}} for i in range(3)]
        was = self.write(rows[0], 'no json', '[1]', {'t': 'x'}, {'load1': 1}, rows[1], rows[1], rows[2])
        s = self.store()
        self.assertEqual(s.hosts(0), rows)
        s.close()
        self.write(*rows, {'t': NOW + 600})   # a later line is not read: it is the database's from now on
        s = self.store()
        self.assertEqual(s.hosts(0), rows)
        self.assertEqual(self.write(rows[0], 'no json', '[1]', {'t': 'x'}, {'load1': 1}, rows[1], rows[1], rows[2]), was)

    def test_it_is_neither_changed_nor_removed(self):
        was, m = self.write({'t': NOW}), os.stat(self.jsonl).st_mtime_ns
        s = self.store()
        s.host({'t': NOW + 30})
        s.flush()
        with open(self.jsonl, 'rb') as f:
            self.assertEqual(f.read(), was)
        self.assertEqual(os.stat(self.jsonl).st_mtime_ns, m)

    def test_a_crash_half_way_neither_loses_nor_doubles(self):
        rows = [{'t': NOW + i} for i in range(50)]
        self.write(*rows)
        real, n = store.sample_of, []

        def crash(line):
            n.append(line)
            if len(n) == 30:
                raise KeyboardInterrupt
            return real(line)
        with mock.patch.object(store, 'sample_of', crash):
            self.assertRaises(KeyboardInterrupt, self.store)
        self.assertEqual(self.store().hosts(0), rows)


class Bad(Folder):
    """A file that is lost, corrupt, locked or cannot be written."""

    def aside(self):
        return sorted(n for n in os.listdir(os.path.dirname(self.path)) if '.corrupt-' in n)

    def filled(self, n=400):
        b = Bosun(self.store())
        b.run(NOW, NOW + 5 * n)
        b.save()
        return b

    def test_one_that_is_no_database_is_moved_aside_with_a_line_in_the_log(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'w') as f:
            f.write('no database at all ' * 500)
        s = self.store()
        self.assertIsNotNone(s.db)
        self.assertEqual(self.sql('SELECT count(*) FROM jobs'), [(0,)])
        moved, = self.aside()
        with open(os.path.join(os.path.dirname(self.path), moved)) as f:
            self.assertTrue(f.read().startswith('no database at all'))
        lines = [x for x in self.said if moved in x]
        self.assertEqual(len(lines), 1, self.said)
        self.assertEqual(len(self.said), 1, self.said)

    def test_one_corrupt_inside_is_found_at_the_start_and_its_wal_goes_with_it(self):
        self.filled().store.close()
        with open(self.path, 'r+b') as f:
            size = f.seek(0, 2)
            f.seek(4096)
            f.write(b'\xff' * (size - 4096))
        for x in ('-wal', '-shm'):
            with open(self.path + x, 'wb') as f:
                f.write(b'stale')
        self.said.clear()
        s = self.store()
        self.assertEqual((s.unfinished(), len(self.said)), ([], 1))
        moved = self.aside()
        self.assertTrue(any(n.endswith('-wal') for n in moved) and any(not n.endswith(('-wal', '-shm')) for n in moved), moved)
        s.job(JOB, RUN, None, [[NOW, NOW, 0, 0, 1, False]], [])
        self.assertTrue(s.flush())

    def test_one_corrupt_later_is_replaced_and_what_is_in_memory_goes_on(self):
        b = self.filled()
        b.store.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        with open(self.path, 'r+b') as f:
            size = f.seek(0, 2)
            f.seek(0)
            f.write(b'\xff' * size)
        b.store.db.execute('PRAGMA shrink_memory')
        self.said.clear()
        b.run(NOW + 2000, NOW + 2100)
        with self.server(b):
            server.store_pass()
            server.store_pass()
        self.assertEqual(len([n for n in self.aside() if not n.endswith(('-wal', '-shm'))]), 1, self.said)
        self.assertEqual(len(self.said), 1, self.said)
        b.store.close()
        self.assertEqual(Bosun(self.store()).series(), b.series())   # the whole line of what runs is in the new one

    def test_one_removed_while_bosun_runs_is_begun_anew(self):
        b = self.filled()
        for x in ('', '-wal', '-shm'):
            with contextlib.suppress(OSError):
                os.remove(self.path + x)
        self.said.clear()
        b.run(NOW + 2000, NOW + 2100)
        with self.server(b):
            server.store_pass()
        self.assertTrue(self.said)
        b.store.close()
        self.assertEqual(Bosun(self.store()).series(), b.series())

    @contextlib.contextmanager
    def server(self, b):
        with mock.patch.object(server, 'STORE', b.store), mock.patch.object(server, 'LOADS', b.loads), \
                mock.patch.object(server, 'SAMPLES', server.Samples(b.store)):
            yield

    def test_a_locked_one_is_said_once_and_written_when_it_is_free(self):
        b = self.filled(10)
        self.said.clear()
        b.store.db.execute('PRAGMA busy_timeout = 20')
        other = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE')
        for i in range(3):
            b.run(NOW + 50 + 50 * i, NOW + 100 + 50 * i)
            self.assertFalse(b.save())
        self.assertEqual((len(self.said), self.aside()), (1, []), self.said)
        other.execute('ROLLBACK')
        self.assertTrue(b.save())
        self.assertEqual(self.sql('SELECT count(*) FROM samples'), [(40,)])   # nothing lost

    def test_a_full_disk_is_no_corruption(self):
        b = self.filled(10)
        self.said.clear()
        pages, = b.store.db.execute('PRAGMA page_count').fetchone()
        b.store.db.execute(f'PRAGMA max_page_count = {pages}')   # SQLite then says SQLITE_FULL, as of a full disk
        b.run(NOW + 50, NOW + 5000)
        self.assertFalse(b.save())
        self.assertFalse(b.save())
        self.assertEqual((len(self.said), self.aside()), (1, []), self.said)
        self.assertIn('full', self.said[0])
        self.assertEqual(b.series()[-1][0], NOW + 4995)   # sampling goes on
        b.store.db.execute('PRAGMA max_page_count = 100000')
        self.assertTrue(b.save())
        self.assertEqual(self.sql('SELECT count(*) FROM samples'), [(1000,)])

    @unittest.skipIf(os.geteuid() == 0, 'root writes everywhere')
    def test_a_folder_that_cannot_be_written(self):
        os.chmod(self.dir, 0o500)
        self.addCleanup(os.chmod, self.dir, 0o700)
        b = Bosun(self.store())
        b.run(NOW, NOW + 100)
        self.assertFalse(b.save())
        b.store.open()
        self.assertEqual((b.store.db, len(self.said)), (None, 1), self.said)
        self.assertEqual(b.series()[-1][0], NOW + 95)
        os.chmod(self.dir, 0o700)
        self.assertTrue(b.store.open())
        self.assertTrue(b.save())
        self.assertEqual(self.sql('SELECT count(*) FROM samples'), [(20,)])

    def test_what_waits_for_a_database_that_is_away_is_bounded(self):
        with mock.patch.object(store, 'WAITING', 50):
            s = store.Store('/dev/null/no/bosun.db', say=self.said.append)
            for i in range(200):
                s.host({'t': i})
                s.job(f'builds/{i}', RUN, None, [], [(i, None, 1)], [], i)
                s.flush()
            self.assertLessEqual(max(len(s.jobs), len(s.samples), len(s.host_rows)), 51)

    def test_a_second_bosun_on_the_same_file_does_not_write_it(self):
        a = self.filled(10)
        self.said.clear()
        b = Bosun(self.store())
        b.run(NOW, NOW + 5000)
        self.assertFalse(b.save())
        self.assertIsNone(b.store.db)
        self.assertEqual(len(self.said), 1, self.said)
        self.assertIn('another Bosun', self.said[0])
        self.assertEqual(self.sql('SELECT count(*) FROM samples'), [(10,)])
        a.store.close()
        self.assertTrue(b.store.open())   # and takes it over once the first has gone

    def test_one_of_a_later_bosun_is_left_alone(self):
        self.store().close()
        self.sql('PRAGMA user_version = 99')
        self.said.clear()
        self.assertIsNone(self.store().db)
        self.assertEqual((self.aside(), len(self.said)), ([], 1))

    def test_a_database_that_opens_late_gives_the_part_before(self):
        a = Bosun(self.store())
        a.run(NOW, NOW + 100)
        a.save()
        kept = a.store.unfinished()
        b = load.Loads(say=lambda s: None)
        b.add({'hz': HZ, 'page': PAGE, 'up': 1, 'scopes': {}, 'panes': {}, 'env': {}, 'procs': {
            10: {'name': 'x', 'ppid': 1, 'own': 1, 'kids': 0, 'start': 1000, 'pages': 10}}}, {JOB: {'host': None, 'run': RUN, 'start': START, 'pid': 10}}, NOW + 200)
        b.adopt(kept)
        s = b.series()[JOB]
        self.assertEqual((s[0][0], gaps(s), s[-1][0]), (NOW, [NOW + 95], NOW + 200))
        b.adopt(kept)
        self.assertEqual(b.series()[JOB], s)   # and once


class Host(Folder):
    """The host's samples: the resource page's ranges, from the database."""

    def test_they_are_read_back_after_a_restart_and_no_file_is_written(self):
        with mock.patch.object(server, 'STATE_DIR', self.dir):
            a = server.Samples(self.store())
            a.take({'builds': 1}, {'claude5': 7})
            a.store.flush()
            a.store.close()
            b = server.Samples(self.store())
        self.assertEqual(list(b.data), list(a.data))
        self.assertEqual(b.series(24)['last'], a.series(24)['last'])
        self.assertEqual(b.series(24)['last']['claude5'], 7)
        self.assertFalse(os.path.exists(self.jsonl))

    def test_the_file_is_read_where_there_is_no_database(self):
        with open(self.jsonl, 'w') as f:
            f.write(json.dumps({'t': int(time.time()), 'load1': 3.0}) + '\n')
        s = server.Samples(store.Store('/dev/null/no/bosun.db', jsonl=self.jsonl, say=self.said.append))
        self.assertEqual(s.series(24)['last']['load1'], 3.0)


class Page(Folder):
    """What the page is given of a job that ended: GET /api/loads."""

    def setUp(self):
        super().setUp()
        self.addCleanup(on_samples())
        self.kept = self.store()
        self.loads = load.Loads(say=lambda s: None, store=self.kept)
        for name, v in (('STORE', self.kept), ('LOADS', self.loads)):
            p = mock.patch.object(server, name, v)
            p.start()
            self.addCleanup(p.stop)
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port = srv.server_address[1]

    def get(self, *jobs):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        self.addCleanup(c.close)
        c.request('GET', '/api/loads?jobs=' + ','.join(jobs))
        r = c.getresponse()
        return r.status, json.loads(r.read())

    LINE = [[1.5, None, 4096], [6.5, 1.0, 4096]]

    def ended(self, job, start, label, end, line=LINE):
        self.kept.job(job, (start, label), None, [], [], line, end)
        self.kept.flush()

    def test_an_ended_job_of_history_after_a_restart(self):
        row = next(r for r in server.collect()['history'] if (r['queue'], r['id']) == ('builds', 6))
        self.ended('builds/6', row['start'], 'issue-9/check', row['end'])
        k = f"builds/6@{row['start']}"
        self.assertEqual(self.get(k), (200, {'jobs': {k: self.LINE}, 'open': True}))
        self.assertNotIn(json.dumps(self.LINE)[1:-1], json.dumps(server.collect()))   # the state does not carry it

    def test_one_whose_id_another_had_is_its_own(self):
        self.ended('builds/6', 1000, 'a', 1100)
        self.ended('builds/6', 5000, 'a', 5100, [[5001, None, 1], [5006, 2.0, 1]])
        got = self.get('builds/6@1000.0', 'builds/6@5000', 'builds/6@3000')[1]['jobs']
        self.assertEqual([got[k] and got[k][0][0] for k in ('builds/6@1000.0', 'builds/6@5000', 'builds/6@3000')], [1.5, 5001, None])

    def test_one_the_queue_keeps_no_longer_is_found_by_the_logs_times(self):
        # issue-2 ran as s2: the log says it was started when it was queued, some seconds before or after it began
        row = next(r for r in server.collect()['history'] if (r['queue'], r['id'], r.get('source')) == ('sessions', 2, 'log'))
        for off in (-3, 40):
            self.ended('sessions/2', row['start'] + off, 'issue-2', row['end'] - 1)
            k = f"sessions/2@{row['start']}"
            self.assertEqual(self.get(k)[1]['jobs'], {k: self.LINE}, off)
            self.kept.db.execute('DELETE FROM jobs')
        self.ended('sessions/2', row['start'] - 90000, 'issue-2', row['start'] - 80000)   # an earlier run of its id
        self.ended('sessions/2', row['start'] + 1, 'issue-77', row['end'])
        self.assertEqual(self.get(k)[1]['jobs'], {k: None})

    def test_one_not_known_to_have_ended_yet_is_left_out(self):
        self.kept.job('builds/8', (1000, 'a'), None, [[1, 1, 0, 0, 1, False]], [])
        self.kept.flush()
        self.loads.add({'hz': HZ, 'page': PAGE, 'up': 1, 'scopes': {}, 'panes': {}, 'env': {}, 'procs': {
            10: {'name': 'x', 'ppid': 1, 'own': 1, 'kids': 0, 'start': 1000, 'pages': 10}}}, {'builds/9': {'host': None, 'run': (2000, 'b'), 'start': 2000, 'pid': 10}}, NOW)
        self.assertEqual(self.get('builds/8@1000', 'builds/9@2000', 'builds/10@3000')[1]['jobs'], {'builds/10@3000': None})

    def test_with_no_database_it_says_so_and_calls_nothing_lost(self):
        self.kept.close()
        self.assertEqual(self.get('builds/6@1000'), (200, {'jobs': {}, 'open': False}))
        with mock.patch.object(server, 'STORE', None):
            self.assertEqual(self.get('builds/6@1000'), (200, {'jobs': {}, 'open': False}))

    def test_one_that_could_not_be_read_this_time_is_not_called_lost(self):
        self.ended('builds/6', 1000, 'a', 1100)
        self.kept.db.execute('ALTER TABLE jobs RENAME TO away')
        self.assertEqual(self.get('builds/6@1000')[1]['jobs'], {})
        self.kept.db.execute('ALTER TABLE away RENAME TO jobs')
        self.assertEqual(self.get('builds/6@1000')[1]['jobs'], {'builds/6@1000': self.LINE})

    def test_what_is_no_job_is_not_answered(self):
        self.assertEqual(self.get('x', 'held/1@2', 'builds/1@nan', "builds/1'@3", '')[1]['jobs'], {})
        self.assertLessEqual(len(self.get(*(f'builds/{i}@1' for i in range(2000)))[1]['jobs']), 300)


class Queue(unittest.TestCase):
    """What the queues say of a job's end."""

    def setUp(self):
        self.addCleanup(on_samples())

    def test_a_job_the_queue_lists_and_does_not_run_has_ended(self):
        server.load_wants()
        self.assertTrue(server.load_over('builds/6'))
        self.assertTrue(server.load_over('sessions/51'))    # its id waits: it is another job's now
        self.assertFalse(server.load_over('builds/99'))     # not listed: nothing says it ended

    def test_a_start_the_queue_did_not_give_is_asked_again(self):
        tsp, lost = server.tsp, [True]
        with mock.patch.object(server, 'tsp', lambda q, *a: None if a[0] == '-i' and lost[0] else tsp(q, *a)):
            self.assertIsNone(server.load_wants())   # nothing is known of it: no job is taken for another
            lost[0] = False
            self.assertTrue(server.load_wants()['builds/7']['start'])

    def test_a_start_that_cannot_be_read_leaves_a_known_job_its_own(self):
        tsp = server.tsp
        known = server.load_wants()['builds/7']
        loads = load.Loads()
        loads.adopt([('builds/7', known['run'], None, [[1, 1, 0, 0, 1, False]])])
        server._info_cache.clear()
        with mock.patch.object(server, 'LOADS', loads), mock.patch.object(server, 'tsp', lambda q, *a: '' if a[0] == '-i' else tsp(q, *a)):
            self.assertEqual(server.load_wants()['builds/7']['run'], known['run'])


TSP = '''#!/usr/bin/env python3
import os, sys
d = os.environ['BOSUN_TEST_TSP']
q = os.path.basename(os.environ['TS_SOCKET'])[:-5]
name = {'-l': q + '-l', '-i': q + '-i-' + sys.argv[-1], '-p': q + '-p'}.get(sys.argv[1])
try:
    print(open(os.path.join(d, name)).read(), end='')
except (OSError, TypeError):
    print('1')
'''


@unittest.skipUnless(os.path.exists('/proc/self/stat'), 'no /proc')
class Whole(Folder):
    """The server itself, started twice, with a stand-in of task-spooler and a process of the test's own as the build."""

    def test_a_restart_of_the_server(self):
        root, tsp = os.path.join(self.dir, 'root'), os.path.join(self.dir, 'tsp')
        for d in (root, tsp, os.path.join(self.dir, 'bin')):
            os.makedirs(d)
        with open(os.path.join(self.dir, 'bin', 'tsp'), 'w') as f:
            f.write(TSP)
        os.chmod(f.name, 0o755)
        open(os.path.join(root, 'builds.sock'), 'w').close()
        job = subprocess.Popen(['sleep', '120'])
        self.addCleanup(job.wait)
        self.addCleanup(job.kill)
        began = int(time.time())

        def queue(state):
            end = f'End time: {time.ctime()}\n' if state == 'finished' else ''
            files = {'builds-l': 'ID   State      Output\n' + ('3    running    /x/ts-out.A      [a/b]sleep 120\n' if state == 'running' else
                                                                 '3    finished   /x/ts-out.A 0        9.00/0.00/0.00 [a/b]sleep 120\n'),
                     'builds-i-3': f'Command: sleep\nEnqueue time: {time.ctime(began)}\nStart time: {time.ctime(began)}\n{end}', 'builds-p': f'{job.pid}\n'}
            for n, text in files.items():
                with open(os.path.join(tsp, n + '.new'), 'w') as f:
                    f.write(text)
                os.replace(f.name, os.path.join(tsp, n))
        env = {**{k: v for k, v in os.environ.items() if not k.startswith('BOSUN_')}, 'BOSUN_CONFIG': root, 'PATH': os.path.join(self.dir, 'bin') + os.pathsep + os.environ['PATH'],
               'BOSUN_ROOT': root, 'BOSUN_TEST_TSP': tsp, 'BOSUN_PROC': '/proc', 'HOME': os.path.join(self.dir, 'home'), 'BOSUN_CHECKOUT': NO_PROC}
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        env['BOSUN_WEB_PORT'] = str(port)
        self.path = os.path.join(root, 'web', 'bosun.db')

        def start():
            p = subprocess.Popen([sys.executable, os.path.join(WEB, 'server.py')], env=env, stderr=subprocess.DEVNULL)
            self.addCleanup(p.wait)
            self.addCleanup(p.kill)
            return p

        def stop(p):
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(20), 0)

        def ask():
            try:
                c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                c.request('GET', f'/api/loads?jobs=builds/3@{began}')
                return json.loads(c.getresponse().read())['jobs']
            except OSError:
                return {}
            finally:
                c.close()
        queue('running')
        p = start()
        time.sleep(7)
        self.assertEqual(ask(), {})   # it runs
        stop(p)   # what was not written yet is written as it ends
        n, = self.sql('SELECT count(*) FROM samples')[0]
        self.assertGreaterEqual(n, 1)
        queue('finished')
        p = start()
        end = time.monotonic() + 20
        while not ask() and time.monotonic() < end:
            time.sleep(0.2)
        line = ask()[f'builds/3@{began}']
        self.assertEqual(len([x for x in line if x[2] is not None]), n)
        stop(p)
        self.assertEqual([json.loads(x) for x, in self.sql('SELECT line FROM jobs')], [line])
        self.assertFalse(os.path.exists(env['HOME']))


if __name__ == '__main__':
    unittest.main()
