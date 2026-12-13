"""A report that waits for the owner, and a row with no issue (#99). A report waits only where one of its first 5 lines
begins with "waits for the owner" (after the marks of Markdown): "nothing waits for the owner" does not. The watcher
and the page read it from one pattern, web/waits.py's. A row whose label names no issue (bosun-89, vsc-101) leaves
Waits for you when the pull request its report names is merged or closed, as the watcher's pass keeps it in
report-prs.tsv, and after 7 days in any case, which History says as "left after 7 days". The page asks no network.
Stand-ins only; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from helpers import NOW, WEB, eta, on_samples, server

import waits

H = 3600
DAY = 86400
BOSUN_96 = 'https://github.com/fa1k3n/bosun/pull/96'
# bosun-89's report as it was: its third line says nothing waits, and it names its pull request
BOSUN_89 = f'# bosun-89\n\nDone; nothing waits for the owner.\n\nPR: {BOSUN_96}\n'


def row(label, ident=70, start=NOW - 4 * H, end=NOW - 3 * H, outcome='report', waits_='waits for the owner: A or B?'):
    return {'queue': 'sessions', 'id': ident, 'label': label, 'issue': server.issue_of(label), 'start': start,
            'end': end, 'outcome': outcome, 'waits': waits_}


def for_you(done, prs_of_reports=None, now=NOW, prs=None):
    prs_of_reports, prs = prs_of_reports or {}, prs or {}
    return server.for_you(done, [], {}, {}, lambda n: prs.get(n), pr_of_report=lambda label: prs_of_reports.get(label),
                          now=now)


class Pattern(unittest.TestCase):
    def test_a_line_that_says_nothing_waits_does_not_wait(self):
        for head in (BOSUN_89, 'Done; nothing waits for the owner.\n', 'It does not wait for the owner.\n',
                     'PR #727 is ready and waits for the owner\n', 'Issue 722 waits for the owner.\n'):
            self.assertFalse(waits.waits(head), head)

    def test_a_line_that_begins_with_it_waits(self):
        for head in ('waits for the owner: which colour?\n', '# vsc-93\n\nWaits for the owner: which colour?\n',
                     '# Waits for the owner\n', '**waits for the owner**: merge #701 first?\n',
                     '> _Waits for the owner_: A or B\n', '`waits for the owner`\n', '  ## **WAITS FOR THE OWNER**\n'):
            self.assertTrue(waits.waits(head), head)

    def test_only_the_first_five_lines(self):
        self.assertTrue(waits.waits('a\nb\nc\nd\nwaits for the owner: x\n'))
        self.assertFalse(waits.waits('a\nb\nc\nd\ne\nwaits for the owner: x\n'))

    def test_the_decision_is_the_line_that_begins_with_it(self):
        self.assertEqual(server.decision('# 727\nPR #727 waits for the owner? no.\n**Waits for the owner**: A or B?\n'),
                         'Waits for the owner: A or B?')
        self.assertEqual(server.decision('# Done\nnothing waits for the owner\n'), 'Done')   # none does: the first line

    def test_the_watcher_asks_the_same_pattern(self):
        def head(text):
            return subprocess.run(['python3', os.path.join(WEB, 'waits.py'), 'head'], input=text, text=True,
                                  capture_output=True, timeout=30).returncode
        self.assertEqual(head('# x\n**Waits for the owner**: A?\n'), 0)
        self.assertEqual(head(BOSUN_89), 1)


class ThePullRequestOfAReport(unittest.TestCase):
    def test_a_link(self):
        self.assertEqual(waits.report_pr(BOSUN_89, 'fa1k3n/watchbill'), ('fa1k3n/bosun', 96))
        # the first link, before any other form
        self.assertEqual(waits.report_pr('PR #5, see https://github.com/a/b/pull/7 and c/d#8', 'x/y'), ('a/b', 7))

    def test_a_repository_and_a_number(self):
        self.assertEqual(waits.report_pr('Merged as fa1k3n/watchbill-vscode#101; PR #5', 'x/y'),
                         ('fa1k3n/watchbill-vscode', 101))

    def test_pr_and_a_number_in_the_watchers_repository(self):
        self.assertEqual(waits.report_pr('Done; PR #727 is ready.', 'fa1k3n/watchbill'), ('fa1k3n/watchbill', 727))

    def test_none(self):
        self.assertIsNone(waits.report_pr('Done. Issue #12, https://github.com/a/b/issues/5#issuecomment-1', 'x/y'))


class WaysOut(unittest.TestCase):
    def test_its_pull_request_merged_or_closed(self):
        done = [row('bosun-89')]
        for state in ('MERGED', 'CLOSED'):
            self.assertEqual(for_you(done, {'bosun-89': {'repo': 'fa1k3n/bosun', 'number': 96, 'state': state}}), [],
                             state)

    def test_it_stays_while_its_pull_request_is_open_or_not_known(self):
        done = [row('bosun-89')]
        self.assertEqual(len(for_you(done, {'bosun-89': {'repo': 'fa1k3n/bosun', 'number': 96, 'state': 'OPEN'}})), 1)
        self.assertEqual(len(for_you(done)), 1)

    def test_after_7_days(self):
        done = [row('bosun-89', end=NOW - 7 * DAY + H)]
        self.assertEqual(len(for_you(done)), 1)
        self.assertEqual(for_you(done, now=NOW + H), [])

    def test_a_row_with_an_issue_keeps_its_rules(self):
        # no 7 days, and the report's pull request is not its issue's
        done = [row('issue-40', end=NOW - 30 * DAY)]
        self.assertEqual(len(for_you(done, {'issue-40': {'repo': 'a/b', 'number': 9, 'state': 'MERGED'}})), 1)


def finished_line(label, ident, start, end):
    t = time.strftime
    return (f'{ident}   finished   /var/tmp/bosun/ts-out.ZZ 0        600.00/0.10/0.20 '
            f'[{label}]/home/user/.local/bin/bosun run-session {label} x.md\n',
            f'Command: x\nSlots required: 1\nEnqueue time: {t("%a %b %d %H:%M:%S %Y", time.localtime(start - 60))}\n'
            f'Start time: {t("%a %b %d %H:%M:%S %Y", time.localtime(start))}\n'
            f'End time: {t("%a %b %d %H:%M:%S %Y", time.localtime(end))}\nTime run: 600.000000s\n')



class Page(unittest.TestCase):
    """collect() and detail(): the page reads the report's pull request from report-prs.tsv, and says "left after 7
    days" in History."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def report(self, label, text):
        with open(os.path.join(self.dir, f'{label}-report.md'), 'w') as f:
            f.write(text)

    def collect(self, label, now, prs_tsv='', log_says_waits=True):
        start, end = NOW - 4 * H, NOW - 3 * H
        line, info = finished_line(label, 70, start, end)
        with open(os.path.join(self.dir, 'report-prs.tsv'), 'w') as f:
            f.write(prs_tsv)
        back = on_samples()
        try:
            tsp, log = server.tsp, server.LOG.get

            def fake(queue, *args):
                if queue == 'sessions' and args == ('-l',):
                    return tsp(queue, *args) + line
                if queue == 'sessions' and args == ('-i', '70'):
                    return info
                return tsp(queue, *args)
            said = ': waits for the owner' if log_says_waits else ''
            extra = eta.parse_log(f'{time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(end + 30))} {label}: '
                                  f'finished (report){said}; closed its window\n')
            with mock.patch.object(server, 'REPORTS', self.dir), mock.patch.object(server, 'tsp', fake), \
                    mock.patch.object(server.LOG, 'get', lambda: log() + extra), \
                    mock.patch.object(server, 'REPORT_PRS', server.Reread(os.path.join(self.dir, 'report-prs.tsv'),
                                                                          waits.parse)), \
                    mock.patch('time.time', return_value=now):
                server._info_cache.clear()
                s = server.collect()
                d = server.detail('sessions', 70)
        finally:
            back()
        h = {(r['queue'], r['id']): r for r in s['history']}[('sessions', 70)]
        return [w['label'] for w in s['waits_for_you']], h, d

    def test_a_report_the_old_watcher_misread_is_not_in(self):
        # the watcher before #99 logged bosun-89 as waiting; its report says nothing waits
        self.report('bosun-89', BOSUN_89)
        got, h, d = self.collect('bosun-89', NOW)
        self.assertNotIn('bosun-89', got)
        self.assertNotIn('waits', h)
        self.assertNotIn('waits', d)

    def test_bosun_89_leaves_once_its_pull_request_is_merged(self):
        self.report('bosun-89', f'# bosun-89\n\nWaits for the owner: merge it?\n\n{BOSUN_96}\n')
        got, h, _ = self.collect('bosun-89', NOW, 'fa1k3n/bosun\t96\tOPEN\t\t\n')
        self.assertIn('bosun-89', got)
        got, h, _ = self.collect('bosun-89', NOW, 'fa1k3n/bosun\t96\tMERGED\t2026-12-09T09:00:00Z\t'
                                                  '2026-12-09T09:00:00Z\n')
        self.assertNotIn('bosun-89', got)
        self.assertIsNotNone(h.get('waits'))   # History keeps its mark
        self.assertNotIn('waits_aged', h)

    def test_left_after_7_days_in_history(self):
        self.report('vsc-101', '# vsc-101\nwaits for the owner: A or B?\n')
        got, h, d = self.collect('vsc-101', NOW)
        self.assertIn('vsc-101', got)
        self.assertNotIn('waits_aged', h)
        got, h, d = self.collect('vsc-101', NOW + 8 * DAY)
        self.assertNotIn('vsc-101', got)
        self.assertTrue(h.get('waits_aged'))
        self.assertTrue(d.get('waits_aged'))


class Fetch(unittest.TestCase):
    """The watcher's pass keeps the state of the pull requests the waiting reports name, in report-prs.tsv; the page
    reads it."""

    def setUp(self):
        self.w = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.w)
        self.asked = []

    def gh(self, *args):
        self.asked.append(args)
        n = int(args[2])
        state = {96: 'MERGED', 97: 'OPEN', 98: 'CLOSED'}[n]
        return json.dumps({'state': state, 'mergedAt': '2026-12-10T10:00:00Z' if state == 'MERGED' else None,
                           'closedAt': None if state == 'OPEN' else '2026-12-10T10:00:00Z'})

    def kept(self):
        with open(os.path.join(self.w, 'report-prs.tsv')) as f:
            return waits.parse(f.read())

    def test_written_and_read(self):
        waits.fetch(self.w, [('fa1k3n/bosun', 96), ('fa1k3n/bosun', 97)], gh=self.gh)
        self.assertEqual([a[:4] for a in self.asked], [('pr', 'view', '96', '-R'), ('pr', 'view', '97', '-R')])
        k = self.kept()
        self.assertEqual(k[('fa1k3n/bosun', 96)]['state'], 'MERGED')
        self.assertEqual(k[('fa1k3n/bosun', 96)]['merged'], eta.iso_epoch('2026-12-10T10:00:00Z'))
        self.assertEqual(k[('fa1k3n/bosun', 97)]['state'], 'OPEN')
        self.assertEqual(os.listdir(self.w), ['report-prs.tsv'])   # no temporary file left
        # a merged one is not asked again, and is kept; an open one is asked again
        self.asked.clear()
        waits.fetch(self.w, [('fa1k3n/bosun', 97), ('fa1k3n/bosun', 98)], gh=self.gh)
        self.assertEqual([a[2] for a in self.asked], ['97', '98'])
        self.assertEqual({k: v['state'] for k, v in self.kept().items()},
                         {('fa1k3n/bosun', 96): 'MERGED', ('fa1k3n/bosun', 97): 'OPEN', ('fa1k3n/bosun', 98): 'CLOSED'})
        self.asked.clear()
        waits.fetch(self.w, [('fa1k3n/bosun', 96)], gh=self.gh)
        self.assertEqual(self.asked, [])

    def test_a_dry_pass_writes_nothing(self):
        said = waits.fetch(self.w, [('fa1k3n/bosun', 96)], dry=True, gh=self.gh)
        self.assertEqual(os.listdir(self.w), [])
        self.assertEqual(said, ['fa1k3n/bosun#96 MERGED'])

    def test_a_failed_call_keeps_the_last(self):
        waits.fetch(self.w, [('fa1k3n/bosun', 97)], gh=self.gh)

        def fails(*args):
            raise RuntimeError('gh pr: no network')
        with mock.patch('sys.stderr'):
            waits.fetch(self.w, [('fa1k3n/bosun', 97)], gh=fails)
        self.assertEqual(self.kept()[('fa1k3n/bosun', 97)]['state'], 'OPEN')


NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class Pill(unittest.TestCase):
    def run_js(self, expr):
        with open(os.path.join(WEB, 'app.js'), encoding='utf-8') as f:
            js = f.read()
        lib = '\n'.join(re.search(p, js, re.S | re.M).group(0) for p in
                        (r'^const esc = .*?;$', r'^const pill = .*?;$', r'^function outcomePill\(.*?^\}'))
        out = subprocess.run([NODE, '-e', lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_left_after_7_days(self):
        got = self.run_js('outcomePill({outcome: "report", exit: "0", waits: "waits for the owner", waits_aged: true})')
        self.assertIn('>left after 7 days<', got)
        self.assertNotIn('waits for you', got)
        self.assertIn('>waits for you<', self.run_js('outcomePill({outcome: "report", exit: "0", waits: "w"})'))


if __name__ == '__main__':
    unittest.main()
