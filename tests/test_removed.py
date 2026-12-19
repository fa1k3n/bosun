"""A session the watcher takes out of the queue shows in History as removed, with the reason (#91). The watcher logs
one line of a fixed form once the session has left the queue: "<label>: taken out of the queue (s<id>): <reason>", for
an issue no longer assigned to its tracker's bot and for an issue closed; bosun stop of a queued session logs
"<label>: s<id> stopped by the owner, from ...: taken out of the queue". The page shows each such session in History,
from the watcher's log alone, as the other outcomes are (#78): nothing is kept. A blocked issue is not queued, but it is
not removed either: it waits, held, and is queued once its blockers close. task-spooler, tmux and gh are stand-ins;
nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import unittest
from unittest import mock

from helpers import NOW, WEB, eta, on_samples, server
from test_trackers_bosun import Base

T = '2026-12-09T09:50:00+00:00'
AT = eta.iso_epoch(T)
UNASSIGNED = f'{T} issue-539: taken out of the queue (s83): fa1k3n-bot is no longer assigned to example/repo#539\n'
CLOSED = f'{T} issue-540: taken out of the queue (s84): example/repo#540 is closed\n'
STOPPED = f'{T} issue-541: s85 stopped by the owner, from the page at 10.0.0.5: taken out of the queue\n'
STOPPED_V6 = f'{T} bosun-542: s86 stopped by the owner, from the command line (ssh from fe80::1): taken out of the queue\n'
# what is not a session taken out of the queue: one left running, a blocked issue that waits, a running session stopped
NOT_REMOVED = (f'{T} issue-543: fa1k3n-bot is no longer assigned to example/repo#543, but it is running (s87); left running\n'
               f'{T} example/repo#544: assigned to fa1k3n-bot, blocked by #1, #2; waits\n'
               f'{T} issue-545: s88 stopped by the owner, from the page at 10.0.0.5: /exit sent to its window\n'
               f'{T} plan-21: p4 stopped by the owner, from the command line: taken out of the queue\n')
# s51 issue-13 is queued in the samples: a line of a removal that did not happen (a watcher before #91 logged first)
STILL_QUEUED = f'{T} issue-13: taken out of the queue (s51): example/repo#13 is closed\n'
# a removal line, then the same session started and finished (#91 review, f1)
STARTED_AFTER = ('2026-12-09T09:50:00+00:00 issue-600: taken out of the queue (s95): example/repo#600 is closed\n'
                 '2026-12-09T09:50:01+00:00 issue-600: started as s95; said [started] on #600\n'
                 '2026-12-09T10:20:00+00:00 issue-600: finished; closed its window\n')
# task-spooler numbers jobs from 0 again after a boot: an older session of another label started as s95, and a later
# one, after the boot, was taken out of the queue as s95 (#91 second review, f4)
REUSED = ('2026-12-01T09:00:00+00:00 issue-500: started as s95; said [started] on #500\n'
          '2026-12-01T10:00:00+00:00 issue-500: finished; closed its window\n'
          '2026-12-02T08:00:00+00:00 host: booted; up since 2026-12-02T07:59:00+00:00\n'
          '2026-12-09T09:50:00+00:00 issue-600: taken out of the queue (s95): example/repo#600 is closed\n')
# the same label and id start again, but only after a boot: the removal stands
STARTED_AFTER_BOOT = ('2026-12-09T09:50:00+00:00 issue-600: taken out of the queue (s95): example/repo#600 is closed\n'
                      '2026-12-10T08:00:00+00:00 host: booted; up since 2026-12-10T07:59:00+00:00\n'
                      '2026-12-10T09:00:00+00:00 issue-600: started as s95; said [started] on #600\n')
REASONS = {83: 'removed: fa1k3n-bot is no longer assigned to example/repo#539',
           84: 'removed: example/repo#540 is closed',
           85: 'removed: stopped by the owner, from the page at 10.0.0.5',
           86: 'removed: stopped by the owner, from the command line (ssh from fe80::1)'}


class Watcher(Base):
    """The line the watcher logs, one for each session it takes out of the queue, and only once it is out."""

    def take_out(self, state):
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.write(os.path.join(self.root, 'gh', 'state-example_bosun-12'), state)
        self.assigned('example/bosun')
        self.bosun('watch')

    def test_an_issue_no_longer_assigned_to_the_bot(self):
        self.take_out('OPEN someone\n')
        self.assertIn('tsp sessions -r 1', self.lines('acts'))
        self.assertEqual([x for x in self.logged() if 'taken out' in x],
                         ['bosun-12: taken out of the queue (s1): the-bot is no longer assigned to example/bosun#12'])

    def test_an_issue_closed(self):
        self.take_out('CLOSED the-bot\n')
        self.assertEqual([x for x in self.logged() if 'taken out' in x],
                         ['bosun-12: taken out of the queue (s1): example/bosun#12 is closed'])

    def test_a_session_that_could_not_be_taken_out_is_not_said_to_be_nor_commented_on(self):
        self.write(os.path.join(self.root, 'tsp-r-fails'), '')
        self.take_out('CLOSED the-bot\n')
        self.assertIn('tsp sessions -r 1', self.lines('acts'))
        self.assertEqual([x for x in self.logged() if 'taken out' in x], [])
        self.assertEqual(self.asked('[dequeued]'), [])

    def test_a_dry_pass_says_what_it_would_do_and_does_nothing(self):
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.write(os.path.join(self.root, 'gh', 'state-example_bosun-12'), 'CLOSED the-bot\n')
        self.assigned('example/bosun')
        r = self.bosun('watch', '-n')
        self.assertIn('would: bosun-12: taken out of the queue (s1): example/bosun#12 is closed', r.stdout)
        self.assertNotIn('tsp sessions -r 1', self.lines('acts'))

    def test_a_blocked_issue_is_not_queued_and_waits(self):
        self.assigned('example/bosun', 12)
        gh = os.path.join(self.root, 'bin-blocked')
        os.makedirs(gh)
        with open(os.path.join(gh, 'gh'), 'w') as f:
            f.write('#!/bin/sh\ncase "$*" in *dependencies/blocked_by*) echo "#7"; exit 0 ;; esac\n'
                    f'exec {os.path.join(self.bin, "gh")} "$@"\n')
        os.chmod(os.path.join(gh, 'gh'), 0o755)
        self.bosun('watch', env={'PATH': gh + ':' + self.env['PATH']})
        self.assertEqual(self.queued(), [])
        self.assertIn('example/bosun#12: assigned to the-bot, blocked by #7; waits', self.logged())


class Page(unittest.TestCase):
    """History, from the watcher's log: each session taken out of the queue, with its reason."""

    @classmethod
    def setUpClass(cls):
        back = on_samples()
        try:
            log = server.LOG.get
            extra = eta.parse_log(UNASSIGNED + CLOSED + STOPPED + STOPPED_V6 + NOT_REMOVED + STILL_QUEUED +
                                  # a later session of issue-539 ended waiting for the owner: not the removed one's
                                  '2026-12-09T09:55:00+00:00 issue-539: started as s90; said [started] on #539\n'
                                  '2026-12-09T09:58:00+00:00 issue-539: finished (#539 waits for the owner); '
                                  'closed its window\n')
            with mock.patch.object(server.LOG, 'get', lambda: log() + extra), mock.patch('time.time', return_value=NOW):
                server._info_cache.clear()
                cls.s = server.collect()
                cls.d = {i: server.detail('sessions', i) for i in (83, 85, 87)}
                cls.for_you = server.for_you_now()
        finally:
            back()
        cls.rows = {(r['queue'], r['id']): r for r in cls.s['history']}

    def test_each_reason_is_a_row_removed_with_its_reason(self):
        got = {i: self.rows[('sessions', i)]['outcome'] for i in REASONS if ('sessions', i) in self.rows}
        self.assertEqual(got, REASONS)

    def test_the_row_is_the_sessions_of_its_issue_from_the_log(self):
        r = self.rows[('sessions', 83)]
        self.assertEqual((r['label'], r['issue'], r['end'], r['start'], r['source'], r['failed'], r['state']),
                         ('issue-539', 539, AT, None, 'log', False, 'removed'))

    def test_what_was_not_taken_out_of_the_queue_is_no_removed_row(self):
        removed = sorted(r['id'] for r in self.s['history'] if (r.get('outcome') or '').startswith('removed'))
        self.assertEqual(removed, sorted(REASONS))
        self.assertNotIn(('sessions', 87), self.rows)
        self.assertNotIn(('sessions', 88), self.rows)
        self.assertEqual(self.d[87], None)

    def test_a_removal_of_a_session_still_in_the_queue_did_not_happen(self):
        self.assertIn(51, [q['id'] for q in self.s['queued'] if q['queue'] == 'sessions'])
        self.assertNotIn(('sessions', 51), self.rows)

    def test_a_session_logged_twice_is_one_row(self):
        with mock.patch.object(server.LOG, 'get', lambda: eta.parse_log(CLOSED + CLOSED)):
            self.assertEqual([x['id'] for x in server.removed_sessions(server.LOG.get())], [84])

    def test_a_removal_logged_before_a_session_that_then_started_is_no_removal(self):
        # a watcher before #91 logged before tsp -r, which fails where the job has just started: the session ran, and
        # once the queue no longer keeps it (past BOSUN_KEEP) it is one row, finished, never also removed
        log = eta.parse_log(STARTED_AFTER)
        back = on_samples()
        try:
            with mock.patch.object(server.LOG, 'get', lambda: log), mock.patch('time.time', return_value=NOW):
                server._info_cache.clear()
                rows = [r for r in server.collect()['history'] if (r['queue'], r['id']) == ('sessions', 95)]
                started = server.detail('sessions', 95)
            with mock.patch.object(server.LOG, 'get', lambda: log[:2]), mock.patch('time.time', return_value=NOW):
                unfinished = server.detail('sessions', 95)   # it started, and the log has not seen it end
        finally:
            back()
        self.assertEqual([(r['outcome'], r.get('state')) for r in rows], [(None, None)])
        self.assertEqual(server.removed_only([], log), [])
        self.assertEqual((started['state'], started['outcome']), ('finished', None))
        self.assertIsNone(unfinished)   # the log says it started: it was not taken out

    def test_a_start_of_another_label_with_the_same_id_before_a_boot_hides_no_removal(self):
        log = eta.parse_log(REUSED)
        self.assertEqual([(x['label'], x['id'], x['why'])
                          for x in server.removed_only([], log)],
                         [('issue-600', 95, 'removed: example/repo#600 is closed')])
        back = on_samples()
        try:
            with mock.patch.object(server.LOG, 'get', lambda: log), mock.patch('time.time', return_value=NOW):
                server._info_cache.clear()
                rows = [r for r in server.collect()['history'] if (r['queue'], r['id']) == ('sessions', 95)]
        finally:
            back()
        self.assertIn(('issue-600', 'removed', 'removed: example/repo#600 is closed'),
                      [(r['label'], r.get('state'), r['outcome']) for r in rows])

    def test_a_start_of_the_same_label_and_id_after_a_boot_hides_no_removal(self):
        self.assertEqual([(x['label'], x['id']) for x in server.removed_only([], eta.parse_log(STARTED_AFTER_BOOT))],
                         [('issue-600', 95)])

    def test_a_start_of_another_label_after_the_removal_hides_no_removal(self):
        log = eta.parse_log(STARTED_AFTER.replace('issue-600: started', 'issue-601: started'))
        self.assertEqual([(x['label'], x['id']) for x in server.removed_only([], log)], [('issue-600', 95)])

    def test_a_removed_session_never_waits_for_you(self):
        self.assertIsNone(self.rows[('sessions', 83)].get('waits'))
        self.assertNotIn(83, [w['id'] for w in self.s['waits_for_you']])
        self.assertNotIn(83, [w['id'] for w in self.for_you])

    def test_its_pane_says_removed_with_the_reason(self):
        d = self.d[83]
        self.assertEqual((d['label'], d['state'], d['outcome'], d['start'], d['end'], d.get('waits'), d['window']),
                         ('issue-539', 'removed', REASONS[83], None, AT, None, None))
        self.assertEqual(self.d[85]['outcome'], REASONS[85])


NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class PageJs(unittest.TestCase):
    """The row: its reason in its outcome, no length (it never ran), and a notice that says removed."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(WEB, 'app.js'), encoding='utf-8') as f:
            js = f.read()
        cls.lib = '\n'.join(re.search(p, js, re.S | re.M).group(0) for p in
                            (r'^const esc = .*?;$', r'^const pill = .*?;$', r'^function dur\(.*?^\}',
                             r'^function buildEnd\(.*?^\}', r'^function outcomePill\(.*?^\}', r'^function lengthOf\(.*?^\}',
                             r'^function endingOf\(.*?^\}'))

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    ROW = {'queue': 'sessions', 'id': 83, 'label': 'issue-539', 'state': 'removed', 'start': None, 'end': AT,
           'run': None, 'exit': None, 'outcome': REASONS[83], 'failed': False, 'source': 'log'}

    def test_its_outcome_says_removed_with_the_reason(self):
        got = self.run_js(f'outcomePill({json.dumps(self.ROW)})')
        self.assertIn(f'>{REASONS[83]}<', got)
        self.assertNotIn('rose', got)

    def test_it_has_no_length(self):
        self.assertEqual(self.run_js(f'dur(lengthOf({json.dumps(self.ROW)}))'), '')
        self.assertEqual(self.run_js('dur(lengthOf({start: 100, end: 400, run: null}))'), '5m')
        self.assertEqual(self.run_js('dur(lengthOf({start: 100, end: 400, run: 90}))'), '1m')

    def test_its_notice_says_removed(self):
        self.assertEqual(self.run_js(f'endingOf({json.dumps(self.ROW)})'),
                         {'kind': 'done', 'tone': 'amber', 'verb': 'removed', 'word': 'removed'})
        stopped = {**self.ROW, 'outcome': REASONS[85]}
        self.assertEqual(self.run_js(f'endingOf({json.dumps(stopped)})')['verb'], 'removed')


if __name__ == '__main__':
    unittest.main()
