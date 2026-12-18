"""What Bosun runs comes back after a boot (#151): task-spooler's queues are in memory, so each session and planner round
is recorded when it is queued, as a record written once under $BOSUN_ROOT/boot, and the watcher's first pass after a boot
queues again every one that was queued or running and has no report and no end, once each, saying `requeued after boot`
and commenting [requeued] where it commented [enqueued]. A review request is taken off its pull request only once its
session has started. A long-running job marked --restart is started again after a boot, under the pool's limits, with
its pin; one not marked stays stopped. bosun and the page say since when the host is up, and which jobs came back.
A boot is told by the boot's id (/proc/sys/kernel/random/boot_id, else btime of /proc/stat), from a folder of the tests'
own (BOSUN_PROC). task-spooler, tmux, gh and systemd-run are stand-ins; nothing real is queued, started or asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from helpers import NOW, WEB, on_samples, server
import boot
import longjobs
from test_long import Base as LongBase, table
from test_motion import function, read
from test_trackers_bosun import BOSUN, HEAD, INFO, Base as TrackerBase

NODE = shutil.which('node')
A, B = 'aaaaaaaa-0000-4000-8000-000000000001', 'bbbbbbbb-0000-4000-8000-000000000002'
BTIME_A, BTIME_B = 1796700000, 1796800000


def boot_proc(d, boot_id, btime):
    """Make the folder d a /proc of a boot: its stat's btime, and its boot's id where one is given."""
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, 'stat'), 'w') as f:
        f.write('cpu  1 2 3 4\nbtime %d\nprocesses 9\n' % btime)
    p = os.path.join(d, 'sys', 'kernel', 'random')
    if boot_id is None:
        shutil.rmtree(os.path.join(d, 'sys'), ignore_errors=True)
        return d
    os.makedirs(p, exist_ok=True)
    with open(os.path.join(p, 'boot_id'), 'w') as f:
        f.write(boot_id + '\n')
    return d


class Module(unittest.TestCase):
    """The rules, in web/boot.py: the boot's id, the records, what a boot lost, and what came back."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='bosun-boot-')
        self.proc = boot_proc(os.path.join(self.root, 'proc'), A, BTIME_A)

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_a_boot_is_its_id_else_its_btime_and_the_host_is_up_since_btime(self):
        self.assertEqual(boot.boot_id(self.proc), A)
        self.assertEqual(boot.since(self.proc), BTIME_A)
        boot_proc(self.proc, None, BTIME_B)
        self.assertEqual(boot.boot_id(self.proc), f'btime-{BTIME_B}')
        self.assertEqual(boot.since(self.proc), BTIME_B)
        self.assertIsNone(boot.since(os.path.join(self.root, 'nothing')))

    def test_a_record_is_written_once(self):
        p = boot.record(self.root, 'queued', ns=5, queue='sessions', id=1, label='issue-12', boot=A, at=1)
        with self.assertRaises(FileExistsError):
            boot.record(self.root, 'queued', ns=5, queue='sessions', id=1, label='issue-12', boot=A, at=1)
        self.assertEqual(os.path.dirname(p), os.path.join(self.root, 'boot'))
        with open(p) as f:
            self.assertEqual(json.load(f)['label'], 'issue-12')

    def test_what_a_boot_lost_is_each_job_of_another_boot_with_no_end_oldest_first(self):
        q = lambda ns, i, label, b: boot.record(self.root, 'queued', ns=ns, queue='sessions', id=i, label=label,   # noqa: E731
                                                boot=b, at=ns, command=['x'])
        q(3, 2, 'issue-13', A)
        q(1, 1, 'issue-12', A)
        q(2, 3, 'issue-14', A)
        boot.record(self.root, 'end', ns=4, queue='sessions', id=3, boot=A, why='left the queue')
        q(5, 1, 'issue-15', B)   # of this boot: not lost
        self.assertEqual([r['label'] for r in boot.lost(boot.records(self.root), B)], ['issue-12', 'issue-13'])
        boot.record(self.root, 'end', ns=6, queue='sessions', id=1, boot=A, why='requeued')
        self.assertEqual([r['label'] for r in boot.lost(boot.records(self.root), B)], ['issue-13'])

    def test_settle_ends_the_jobs_of_this_boot_that_left_the_queue_before_it_was_read(self):
        for ns, i, label in ((1, 1, 'issue-12'), (2, 2, 'issue-13'), (3, 3, 'issue-14'), (9, 4, 'issue-15')):
            boot.record(self.root, 'queued', ns=ns, queue='sessions', id=i, label=label, boot=A, at=ns)
        # s2 is still queued; s3's id is another job's now (a queue started anew); s4 was queued after the listing
        boot.settle(self.root, 'sessions', {(2, 'issue-13'), (3, 'other')}, 5, A)
        ends = {r['id']: r['why'] for r in boot.records(self.root) if r['kind'] == 'end'}
        self.assertEqual(sorted(ends), [1, 3])
        boot.settle(self.root, 'sessions', {(2, 'issue-13'), (3, 'other')}, 5, A)   # once
        self.assertEqual(len([r for r in boot.records(self.root) if r['kind'] == 'end']), 2)

    def test_a_job_queued_again_is_ended_and_came_back_after_this_boot(self):
        p = boot.record(self.root, 'queued', ns=1, queue='sessions', id=7, label='issue-12', boot=A, at=1)
        boot.ended(self.root, boot.load(p), 'requeued', again=3, now=B)
        recs = boot.records(self.root)
        self.assertEqual(boot.lost(recs, B), [])
        self.assertEqual(boot.came_back(recs, B), ['issue-12 as s3'])
        self.assertEqual(boot.came_back(recs, 'another'), [])
        boot.record(self.root, 'back', queue='long', label='mate', user='alice', boot=B)
        self.assertEqual(boot.came_back(boot.records(self.root), B), ['issue-12 as s3', 'mate · alice'])

    def test_its_state_for_the_page(self):
        p = boot.record(self.root, 'queued', ns=1, queue='plans', id=2, label='plan-20', boot='old', at=1, plan='20-x')
        boot.ended(self.root, boot.load(p), 'requeued', again=1, now=A)
        self.assertEqual(boot.state(self.root, self.proc), {'since': BTIME_A, 'back': ['plan-20 as p1']})


class Watcher(TrackerBase):
    """The watcher after a reboot, on the trackers' stand-ins: a queue the test keeps in a file, emptied by the boot."""

    def setUp(self):
        super().setUp()
        self.proc = boot_proc(os.path.join(self.root, 'proc'), A, BTIME_A)
        self.env['BOSUN_PROC'] = self.proc

    def reboot(self):
        """The host boots: the queues are empty and number their jobs from 1 again; tmux has no window."""
        boot_proc(self.proc, B, BTIME_B)
        for f in ('sessions-l.txt', 'plans-l.txt', 'next'):
            p = os.path.join(self.root, 'tsp', f)
            if os.path.exists(p):
                os.remove(p)

    def start(self, i):
        """Session s<i> of the stand-in queue starts."""
        p = os.path.join(self.root, 'tsp', 'sessions-l.txt')
        lines = self.read(p).splitlines()
        lines = [re.sub(r'^(\d+)   queued     ', r'\1   running    ', ln) if ln.startswith(f'{i}   ') else ln
                 for ln in lines]
        self.write(p, '\n'.join(lines) + '\n')
        self.write(os.path.join(self.root, 'tsp', f'sessions-i-{i}.txt'), INFO)

    def comments(self, word):
        return [a for a in self.asked('issue comment') if f'--body {word}' in a]

    def test_a_session_queued_and_one_running_with_no_report_are_queued_again_after_a_reboot_once_each(self):
        self.assigned('example/bosun', 12, 13)
        self.assertEqual(self.bosun('watch').returncode, 0)
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12', 'bosun-13'])
        self.start(1)                       # bosun-12 runs, bosun-13 waits
        self.bosun('watch')
        self.reboot()
        r = self.bosun('watch')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12', 'bosun-13', 'bosun-12', 'bosun-13'])
        # queued again with the words they were queued with
        self.assertEqual(self.queued()[2], self.queued()[0])
        log = self.logged()
        self.assertIn('bosun-12: requeued after boot as s1 (was s1)', log)
        self.assertIn('bosun-13: requeued after boot as s2 (was s2)', log)
        self.assertEqual(len(self.comments('[enqueued]')), 2)   # not said again
        self.assertEqual([a.split(' --body ')[1] for a in self.comments('[requeued]')], [
            '[requeued] bosun-12 is queued again on buildhost as session s1, after a boot. Where it stands in the queue: '
            '`bosun bosun-12`.',
            '[requeued] bosun-13 is queued again on buildhost as session s2, after a boot. Where it stands in the queue: '
            '`bosun bosun-13`.'])
        self.bosun('watch')
        self.bosun('watch')
        self.assertEqual(len(self.queued()), 4)   # once each
        self.assertEqual(len([x for x in self.logged() if 'requeued after boot' in x]), 2)
        self.assertEqual(len(self.comments('[requeued]')), 2)

    def test_a_session_with_its_report_one_stopped_and_one_that_left_the_queue_are_not_queued_again(self):
        self.assigned('example/bosun', 12, 13, 14)
        self.bosun('watch')
        self.start(1)
        self.write(os.path.join(self.reports, 'bosun-12-report.md'), 'done\n')   # bosun-12 wrote its report
        self.assertEqual(self.bosun('stop', 's2').returncode, 0)                 # bosun-13 stopped by the owner
        p = os.path.join(self.root, 'tsp', 'sessions-l.txt')                     # bosun-14 left the queue
        self.write(p, ''.join(ln + '\n' for ln in self.read(p).splitlines() if not ln.startswith('3   ')))
        self.bosun('watch')
        self.reboot()
        self.bosun('watch')
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12', 'bosun-13', 'bosun-14'])
        self.assertEqual([x for x in self.logged() if 'requeued' in x], [])
        self.assertEqual(self.comments('[requeued]'), [])

    def test_a_planner_round_queued_or_running_is_queued_again(self):
        boot.record(self.root, 'queued', queue='plans', id=4, label='plan-20', boot=A, at=1, plan='20-some-words')
        self.write(os.path.join(self.root, 'tsp', 'plans-l.txt'), HEAD + '4   queued     (file)                         '
                   f'              [plan-20]{BOSUN} run-plan plan-20 20-some-words\n')
        self.bosun('watch')
        self.reboot()
        self.bosun('watch')
        words = [a.split('\x1f') for a in self.lines('queued-words') if a.startswith('plans\x1f-L\x1f')]
        self.assertEqual(words, [['plans', '-L', 'plan-20', BOSUN, 'run-plan', 'plan-20', '20-some-words']])
        self.assertIn('plan-20: requeued after boot as p1 (was p4)', self.logged())

    def test_a_dry_pass_says_it_and_queues_nothing(self):
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.reboot()
        r = self.bosun('watch', '-n')
        self.assertIn('would: bosun-12: requeued after boot (was s1)', r.stdout)
        self.assertEqual(len(self.queued()), 1)
        self.bosun('watch')
        self.assertEqual(len(self.queued()), 2)

    def test_the_marks_of_the_last_boot_do_not_hold_back_started(self):
        # a queue started anew gives its ids again: s1 after the boot is not the s1 that said [started] before it
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.start(1)
        self.bosun('watch')
        self.reboot()
        self.bosun('watch')
        self.start(1)
        self.bosun('watch')
        self.assertEqual(len(self.comments('[started]')), 2)

    def finish(self, i):
        """Session s<i> of the stand-in queue has finished, before any pass saw it run."""
        p = os.path.join(self.root, 'tsp', 'sessions-l.txt')
        lines = [re.sub(r'^(\d+)   (queued|running)    ? *\(file\) +', r'\1   finished   (file)  0  1.00/0.00/0.00  ', ln)
                 if ln.startswith(f'{i}   ') else ln for ln in self.read(p).splitlines()]
        self.write(p, '\n'.join(lines) + '\n')

    def test_a_review_whose_session_finished_between_two_passes_is_not_queued_again(self):
        # one that fails at once (no window) or is quick is never seen running: its request is taken off all the same
        self.write(os.path.join(self.root, 'gh', 'reviews-example_bosun'), '41 issue-12-some-words\n')
        off = 'gh api -X DELETE repos/example/bosun/pulls/41/requested_reviewers -f reviewers[]=the-bot'
        # as GitHub: a request taken off is no longer listed
        gh = os.path.join(self.root, 'bin', 'gh')
        self.write(gh, '#!/bin/sh\ncase "$*" in "api -X DELETE "*) : > "$BOSUN_ROOT/gh/reviews-example_bosun" ;; esac\n'
                       f'exec {os.path.join(self.bin, "gh")} "$@"\n')
        os.chmod(gh, 0o755)
        self.env['PATH'] = os.path.dirname(gh) + ':' + self.env['PATH']
        self.bosun('watch')
        self.finish(1)
        self.bosun('watch')
        self.assertEqual(self.lines('gh-asked').count(off), 1)
        self.assertIn('bosun-12: finished; took the review request of example/bosun PR #41 off the-bot', self.logged())
        self.bosun('watch')
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12'])
        self.assertEqual(self.lines('gh-asked').count(off), 1)

    def test_a_finished_session_of_the_same_name_does_not_take_off_the_request_of_one_queued(self):
        self.write(os.path.join(self.root, 'gh', 'reviews-example_bosun'), '41 issue-12-some-words\n')
        self.bosun('watch')
        self.finish(1)
        self.bosun('session', 'bosun-12', '--', 'echo', 'again')    # a new one of that name waits
        self.write(os.path.join(self.root, 'watch', 'bosun-12.review'), 'example/bosun 41\n')
        self.bosun('watch')
        self.assertNotIn('gh api -X DELETE repos/example/bosun/pulls/41/requested_reviewers -f reviewers[]=the-bot',
                         self.lines('gh-asked'))

    def test_a_review_request_is_taken_off_only_once_its_session_has_started(self):
        self.write(os.path.join(self.root, 'gh', 'reviews-example_bosun'), '41 issue-12-some-words\n')
        off = 'gh api -X DELETE repos/example/bosun/pulls/41/requested_reviewers -f reviewers[]=the-bot'
        self.bosun('watch')
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12'])
        self.assertNotIn(off, self.lines('gh-asked'))
        self.bosun('watch')
        self.assertNotIn(off, self.lines('gh-asked'))
        self.start(1)
        self.bosun('watch')
        self.assertEqual(self.lines('gh-asked').count(off), 1)
        self.assertIn('bosun-12: started; took the review request of example/bosun PR #41 off the-bot', self.logged())
        self.bosun('watch')
        self.assertEqual(self.lines('gh-asked').count(off), 1)

    def test_a_review_request_whose_session_was_lost_to_a_reboot_is_picked_up_on_the_first_pass_after_it(self):
        self.write(os.path.join(self.root, 'gh', 'reviews-example_bosun'), '41 issue-12-some-words\n')
        self.bosun('watch')
        self.reboot()
        self.bosun('watch')
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12', 'bosun-12'])
        self.assertNotIn('gh api -X DELETE repos/example/bosun/pulls/41/requested_reviewers -f reviewers[]=the-bot',
                         self.lines('gh-asked'))

    def test_a_review_request_is_picked_up_after_a_reboot_with_no_record_of_its_session(self):
        # as for a session queued before there were records: the request it left is read again
        self.write(os.path.join(self.root, 'gh', 'reviews-example_bosun'), '41 issue-12-some-words\n')
        self.bosun('watch')
        shutil.rmtree(os.path.join(self.root, 'boot'))
        self.reboot()
        self.bosun('watch')
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12', 'bosun-12'])
        self.assertEqual(self.logged().count('example/bosun PR #41: review requested from the-bot; queued bosun-12'), 2)

    def test_stop_of_a_queued_review_takes_its_request_off_so_it_is_not_queued_again(self):
        self.write(os.path.join(self.root, 'gh', 'reviews-example_bosun'), '41 issue-12-some-words\n')
        self.bosun('watch')
        self.assertEqual(self.bosun('stop', 's1').returncode, 0)
        self.assertIn('gh api -X DELETE repos/example/bosun/pulls/41/requested_reviewers -f reviewers[]=the-bot',
                      self.lines('gh-asked'))


class Long(LongBase):
    """Long-running jobs after a boot (#145): one marked --restart runs again; one not marked does not."""

    def setUp(self):
        super().setUp()
        self.boot(A, BTIME_A)

    def boot(self, boot_id, btime):
        boot_proc(self.proc, boot_id, btime)

    def reboot(self):
        self.boot(B, int(time.time()) + 5)   # after the jobs' starts
        try:
            os.remove(os.path.join(self.root, 'systemd-run.args'))
        except OSError:
            pass

    def watch(self, *args):
        # gh is a stand-in that fails, so the pass ends early, at the pull requests: after what a boot brings back
        r = self.bosun('watch', *args)
        self.assertNotIn('Traceback', r.stderr)
        return r

    def logged(self):
        with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
            return [ln.split(' ', 1)[1] for ln in f.read().splitlines() if re.match(r'^\d{4}-\d\d-\d\dT', ln)]

    def test_restart_is_a_record_of_its_own_and_goes_with_detach_only(self):
        r = self.bosun('run', '--detach', '--restart', '--label', 'mate', '--', 'mate', 'watch')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(', restarts after a boot', r.stdout)
        self.assertEqual([x['kind'] for x in longjobs.records(self.root)], ['start', 'restart'])
        [j] = self.jobs()
        self.assertTrue(j['restart'])
        self.assertRegex(self.bosun().stdout, r'\n  mate · alice +not running .* restart\n')
        r = self.bosun('run', '--restart', '--', 'x')
        self.assertEqual(r.returncode, 2)
        self.assertIn('--restart goes with --detach', r.stderr)

    def test_a_job_marked_restart_runs_again_after_a_reboot_with_its_pin_and_one_not_marked_does_not(self):
        self.bosun('run', '--detach', '--restart', '--pin', '--label', 'mate', '--', 'mate', 'watch', '--every', '5')
        with open(os.path.join(self.config, 'resources'), 'w') as f:
            f.write('long_per_person=2\n')
        self.bosun('run', '--detach', '--label', 'feed', '--', 'feed')
        self.watch()
        self.reboot()
        self.watch()
        a = self.started()
        self.assertIsNotNone(a, 'mate was not started again')
        self.assertIn('--unit=bosun-long-alice:mate', a)
        self.assertEqual(a[a.index('--'):], ['--', 'mate', 'watch', '--every', '5'])
        self.assertIn(f'--working-directory={self.cwd}', a)
        js = {j['label']: j for j in self.jobs()}
        self.assertTrue(js['mate']['pinned'])
        self.assertTrue(js['mate']['restart'])
        self.assertGreater(js['mate']['start'], 0)
        log = self.logged()
        self.assertIn('l:alice:mate: started again after the boot', log)
        self.assertIn('l:alice:feed: not running after the boot, and not marked --restart; it stays stopped', log)
        # once: the next pass starts nothing
        os.remove(os.path.join(self.root, 'systemd-run.args'))
        self.watch()
        self.assertIsNone(self.started())
        self.assertIn('mate · alice', self.bosun().stdout.split('came back after the boot: ')[1])

    def test_a_restart_is_under_the_pools_limits(self):
        self.bosun('run', '--detach', '--restart', '--label', 'mate', '--', 'mate')
        self.watch()
        self.reboot()
        with open(os.path.join(self.config, 'resources'), 'w') as f:
            f.write('long_per_person=0\n')
        self.watch()
        self.assertIsNone(self.started())
        self.assertTrue([x for x in self.logged() if x.startswith('l:alice:mate: not started again after the boot: ')
                         and 'long_per_person' in x], self.logged())

    def test_a_job_stopped_by_its_owner_is_not_started_again(self):
        self.bosun('run', '--detach', '--restart', '--label', 'mate', '--', 'mate')
        self.running([('bosun-long-alice:mate', 10, 100, 1)])
        self.boot(A, BTIME_A)
        self.assertEqual(self.bosun('stop', 'l:mate').returncode, 0)
        self.running([])
        self.boot(A, BTIME_A)
        self.watch()
        self.reboot()
        self.watch()
        self.assertIsNone(self.started())

    def test_another_persons_job_is_left_to_them(self):
        self.bosun('run', '--detach', '--restart', '--label', 'feed', '--', 'feed', env={'BOSUN_USER': 'bob'})
        self.watch()
        self.reboot()
        self.watch()
        self.assertIsNone(self.started())
        self.assertIn('l:bob:feed: marked --restart, but the watcher runs as alice; it stays stopped', self.logged())

    def test_no_boot_since_the_last_pass_starts_nothing(self):
        self.bosun('run', '--detach', '--restart', '--label', 'mate', '--', 'mate')
        os.remove(os.path.join(self.root, 'systemd-run.args'))
        self.watch()
        self.watch()
        self.assertIsNone(self.started())


class Shown(TrackerBase):
    """bosun says since when the host is up, and which jobs came back after its boot."""

    def setUp(self):
        super().setUp()
        self.proc = boot_proc(os.path.join(self.root, 'proc'), A, BTIME_A)
        self.env['BOSUN_PROC'] = self.proc

    def test_bosun_says_since_when_the_host_is_up_and_what_came_back(self):
        r = self.bosun()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('\nhost up since 2026-12-08 03:20\n', r.stdout)
        p = boot.record(self.root, 'queued', queue='sessions', id=7, label='bosun-12', boot='old', at=1)
        boot.ended(self.root, boot.load(p), 'requeued', again=1, now=A)
        self.assertIn('\nhost up since 2026-12-08 03:20; came back after the boot: bosun-12 as s1\n', self.bosun().stdout)
        # not with a filter
        self.assertNotIn('host up since', self.bosun('sessions').stdout)


class Page(unittest.TestCase):
    def setUp(self):
        self.back = on_samples()
        self.root = tempfile.mkdtemp(prefix='bosun-boot-page-')
        self.proc = table([])
        boot_proc(self.proc, A, BTIME_A)
        saved = (server.ROOT, server.PROC)
        server.ROOT, server.PROC = self.root, self.proc

        def back():
            server.ROOT, server.PROC = saved
            self.back()
            shutil.rmtree(self.root)
            shutil.rmtree(self.proc)
        self.addCleanup(back)

    def test_the_state_says_since_when_the_host_is_up_what_came_back_and_which_long_jobs_restart(self):
        p = boot.record(self.root, 'queued', queue='sessions', id=7, label='issue-12', boot='old', at=1)
        boot.ended(self.root, boot.load(p), 'requeued', again=2, now=A)
        longjobs.record(self.root, 'start', 'alice', 'mate', ns=1, command=['mate'], cwd='/', backend='nuc', start=1)
        longjobs.record(self.root, 'restart', 'alice', 'mate', ns=2, path='/usr/bin')
        with mock.patch('time.time', return_value=NOW):
            s = server.collect()
        self.assertEqual(s['boot'], {'since': BTIME_A, 'back': ['issue-12 as s2']})
        self.assertTrue(s['long'][0]['restart'])

    def test_the_header_shows_it(self):
        js = read('app.js')
        self.assertIn("$('boot')", js)
        with open(os.path.join(WEB, 'index.html')) as f:
            self.assertIn('id="boot"', f.read())

    @unittest.skipUnless(NODE, 'node is not installed')
    def test_the_words_of_the_header(self):
        js = read('app.js')
        lib = '\n'.join(["const esc = (s) => String(s ?? '');", 'const now = () => 1000;', function(js, 'at'),
                         function(js, 'bootText')])

        def run(expr):
            out = subprocess.run([NODE, '-e', lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                                 capture_output=True, text=True, check=True)
            return json.loads(out.stdout)
        t = run('bootText({since: 1000, back: []})')
        self.assertTrue(t['text'].startswith('up since '), t)
        self.assertEqual(t['title'], '')
        t = run("bootText({since: 1000, back: ['issue-12 as s2', 'mate · alice']})")
        self.assertTrue(t['text'].endswith(' · 2 came back'), t)
        self.assertEqual(t['title'], 'Came back after the boot: issue-12 as s2, mate · alice')
        self.assertEqual(run('bootText(null)'), {'text': '', 'title': ''})


if __name__ == '__main__':
    unittest.main()
