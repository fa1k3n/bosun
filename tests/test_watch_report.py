"""The watcher ends a session on its report, whatever its label (#76): /var/tmp/<label>-report.md, or for issue-<n>
/var/tmp/wb-<n>-report.md, written after the session began. A report whose first lines say it waits for the owner is
said so in the log, and the page shows its job as waiting for you. task-spooler, tmux and gh are stand-ins that write
what they were asked to a file; the reports are in a folder of the test's own (BOSUN_REPORTS); nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

from helpers import NO_PROC, REPO, WEB, on_samples, server

BOSUN = os.path.join(REPO, 'bosun')
START = int(datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc).timestamp())   # the sessions' start, as tsp -i says it
FAKES = {
    'tsp': '''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock); s=$BOSUN_TEST_TSP
case $1 in
  -l) cat "$s/$q-l.txt" 2>/dev/null || echo 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]' ;;
  -i) cat "$s/$q-i-$2.txt" 2>/dev/null ;;
  -S) [ $# = 1 ] && echo 2 ;;
  -k|-r) echo "tsp $q $*" >> "$BOSUN_ROOT/acts" ;;
  *) ;;
esac
''',
    'tmux': '''#!/bin/sh
echo "tmux $*" >> "$BOSUN_ROOT/acts"
case $1 in capture-pane) echo "a window" ;; esac
''',
    'hostname': '#!/bin/sh\necho buildhost\n',
    'gh': '#!/bin/sh\ncase "$1 $2" in "auth token") echo bot-token ;; esac\nexit 0\n',
    'git': '#!/bin/sh\nexit 1\n',
}
INFO = 'Command: <the command>\nSlots required: 1\nEnqueue time: Wed Dec  9 08:50:00 2026\n' \
       'Start time: Wed Dec  9 09:00:00 2026\nTime running: 3600.250000s\n'


class Watch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        bin_ = os.path.join(cls.dir, 'bin')
        os.makedirs(bin_)
        for name, text in FAKES.items():
            with open(os.path.join(bin_, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(bin_, name), 0o755)
        os.makedirs(os.path.join(cls.dir, 'config'))
        cls.env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': cls.dir, 'TZ': 'UTC',
                   'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_REPO': 'example/repo', 'BOSUN_BOT': 'the-bot',
                   'BOSUN_CONFIG': os.path.join(cls.dir, 'config'), 'BOSUN_PROC': NO_PROC,
                   'BOSUN_CHECKOUT': os.path.join(cls.dir, 'no-checkout')}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.root = tempfile.mkdtemp(dir=self.dir)
        for d in ('tsp', 'reports', 'watch'):
            os.makedirs(os.path.join(self.root, d))
        # the watcher has run before: it lists no merged piece's leftovers on this pass
        with open(os.path.join(self.root, 'watch', 'since'), 'w') as f:
            f.write('2026-12-09T08:00:00+00:00\n')

    def sessions(self, *labels):
        """Running sessions s60, s61, ... with these labels, begun at START."""
        lines = ['ID   State      Output               E-Level  Times(r/u/s)   Command [run=%d/2]' % len(labels)]
        for i, label in enumerate(labels):
            lines.append(f'{60 + i}   running    /var/tmp/bosun/ts-out.A{i}                         '
                         f'[{label}]/home/user/.local/bin/bosun run-session {label} /var/tmp/{label}-brief.md')
            with open(os.path.join(self.root, 'tsp', f'sessions-i-{60 + i}.txt'), 'w') as f:
                f.write(INFO)
        with open(os.path.join(self.root, 'tsp', 'sessions-l.txt'), 'w') as f:
            f.write('\n'.join(lines) + '\n')

    def report(self, name, when, text='# The report\n\nDone.\n'):
        p = os.path.join(self.root, 'reports', name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w') as f:
            f.write(text)
        os.utime(p, (when, when))

    def watch(self):
        r = subprocess.run([BOSUN, 'watch'], env={**self.env, 'BOSUN_ROOT': self.root, 'BOSUN_REPORTS':
                           os.path.join(self.root, 'reports'), 'BOSUN_TEST_TSP': os.path.join(self.root, 'tsp')},
                           capture_output=True, text=True, timeout=60)
        return r

    def acts(self):
        try:
            with open(os.path.join(self.root, 'acts')) as f:
                return [a for a in f.read().splitlines() if a.startswith('tmux kill-window')]
        except OSError:
            return []

    def logged(self):
        try:
            with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
                return [ln.split(' ', 1)[1] for ln in f.read().splitlines() if re.match(r'^\d{4}-\d\d-\d\dT', ln)]
        except OSError:
            return []

    def test_a_session_of_any_label_is_ended_on_its_report(self):
        self.sessions('vsc-93')
        self.report('vsc-93-report.md', START + 600)
        self.watch()
        self.assertEqual(self.acts(), ['tmux kill-window -t watchbill:vsc-93'])
        self.assertIn('vsc-93: finished (report); closed its window', self.logged())

    def test_a_report_from_before_the_session_began_is_ignored(self):
        self.sessions('vsc-93')
        self.report('vsc-93-report.md', START - 600)   # an earlier run's
        self.watch()
        self.assertEqual(self.acts(), [])
        self.assertFalse([x for x in self.logged() if 'finished' in x])

    def test_a_report_that_waits_for_the_owner_says_so(self):
        self.sessions('vsc-83')
        self.report('vsc-83-report.md', START + 600, '# vsc-83\n\n**Waits for the owner**: which colour?\n')
        self.watch()
        self.assertEqual(self.acts(), ['tmux kill-window -t watchbill:vsc-83'])
        self.assertIn('vsc-83: finished (report): waits for the owner; closed its window', self.logged())

    def test_waits_for_the_owner_is_read_in_the_first_lines_only(self):
        self.sessions('vsc-83')
        self.report('vsc-83-report.md', START + 600, 'a\nb\nc\nd\ne\nf\nIt waits for the owner.\n')
        self.watch()
        self.assertIn('vsc-83: finished (report); closed its window', self.logged())

    def test_a_report_that_says_nothing_waits_does_not_wait(self):
        # bosun-89's third line (#99)
        self.sessions('bosun-89')
        self.report('bosun-89-report.md', START + 600, '# bosun-89\n\nDone; nothing waits for the owner.\n')
        self.watch()
        self.assertEqual(self.acts(), ['tmux kill-window -t watchbill:bosun-89'])
        self.assertIn('bosun-89: finished (report); closed its window', self.logged())

    def test_a_line_that_begins_with_waits_for_the_owner_waits(self):
        for i, text in enumerate(('waits for the owner: A or B?\n', '# Waits for the owner\n',
                                  'x\n**waits for the owner**: merge #701 first?\n')):
            label = f'vsc-{i}'
            self.sessions(label)
            self.report(f'{label}-report.md', START + 600, text)
            self.watch()
            self.assertIn(f'{label}: finished (report): waits for the owner; closed its window', self.logged(), text)

    def watch_with(self, gh, extra=None):
        bin_ = os.path.join(self.root, 'bin')
        os.makedirs(bin_, exist_ok=True)
        with open(os.path.join(bin_, 'gh'), 'w') as f:
            f.write(gh)
        os.chmod(os.path.join(bin_, 'gh'), 0o755)
        env = {**self.env, 'PATH': bin_ + ':' + self.env['PATH'], 'BOSUN_ROOT': self.root,
               'BOSUN_REPORTS': os.path.join(self.root, 'reports'), 'BOSUN_TEST_TSP': os.path.join(self.root, 'tsp')}
        return subprocess.run([BOSUN, 'watch', *(extra or [])], env=env, capture_output=True, text=True, timeout=60)

    def test_the_pass_keeps_the_state_of_the_pull_request_a_waiting_report_names(self):
        # bosun-89 ended two hours ago, its report waits and names its pull request; the stand-in gh says it is merged
        end = int(time.time()) - 2 * 3600
        fmt = lambda t: time.strftime('%a %b %d %H:%M:%S %Y', time.gmtime(t))
        with open(os.path.join(self.root, 'tsp', 'sessions-l.txt'), 'w') as f:
            f.write('ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]\n'
                    '70   finished   /var/tmp/bosun/ts-out.ZZ 0        600.00/0.10/0.20 '
                    '[bosun-89]/home/user/.local/bin/bosun run-session bosun-89 x.md\n')
        with open(os.path.join(self.root, 'tsp', 'sessions-i-70.txt'), 'w') as f:
            f.write(f'Command: x\nSlots required: 1\nEnqueue time: {fmt(end - 700)}\nStart time: {fmt(end - 600)}\n'
                    f'End time: {fmt(end)}\nTime run: 600.000000s\n')
        open(os.path.join(self.root, 'sessions.sock'), 'w').close()   # the page asks a queue whose socket is there
        with open(os.path.join(self.root, 'watch', 'watch.log'), 'w') as f:
            f.write(time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(end + 30)) +
                    ' bosun-89: finished (report): waits for the owner; closed its window\n')
        self.report('bosun-89-report.md', end, '# bosun-89\n\nWaits for the owner: merge it?\n\n'
                                               'https://github.com/fa1k3n/bosun/pull/96\n')
        gh = ('#!/bin/sh\ncase "$1 $2" in\n  "pr view") echo "gh $*" >> "$BOSUN_ROOT/acts"\n'
              '    echo \'{"state":"MERGED","mergedAt":"2026-12-10T10:00:00Z","closedAt":"2026-12-10T10:00:00Z"}\' ;;\n'
              'esac\nexit 0\n')
        kept = os.path.join(self.root, 'watch', 'report-prs.tsv')
        r = self.watch_with(gh, ['-n'])
        self.assertFalse(os.path.exists(kept), r.stderr)
        self.assertIn('fa1k3n/bosun#96 MERGED', r.stdout, r.stderr)
        self.watch_with(gh)
        with open(kept) as f:
            self.assertEqual(f.read(), 'fa1k3n/bosun\t96\tMERGED\t2026-12-10T10:00:00Z\t2026-12-10T10:00:00Z\n')
        with open(os.path.join(self.root, 'acts')) as f:
            self.assertIn('gh pr view 96 -R fa1k3n/bosun --json state,mergedAt,closedAt', f.read())

    def test_a_label_that_is_not_a_plain_name_is_never_read_nor_ended(self):
        self.sessions('../reports/x', '.hidden')
        self.report('x-report.md', START + 600)
        self.report('.hidden-report.md', START + 600)
        self.watch()
        self.assertEqual(self.acts(), [])
        self.assertFalse([x for x in self.logged() if 'finished' in x])
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, 'reports'))), ['.hidden-report.md', 'x-report.md'])

    def test_a_session_with_a_label_that_is_not_a_plain_name_is_refused(self):
        for bad in ('a/b', '.x', '', 'a b', 'issue-1;x'):
            r = subprocess.run([BOSUN, 'session', bad, '/var/tmp/brief.md'],
                               env={**self.env, 'BOSUN_ROOT': self.root, 'BOSUN_TEST_TSP': os.path.join(self.root, 'tsp')},
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 2, bad)
            self.assertIn('[A-Za-z0-9._-]', r.stderr)

    def test_an_issue_session_is_ended_on_its_wb_report_as_before(self):
        self.sessions('issue-722', 'issue-381')
        self.report('wb-722-report.md', START + 600)
        self.report('issue-381-report.md', START + 600)   # issue-<n> reads wb-<n>-report.md alone
        self.watch()
        self.assertEqual(self.acts(), ['tmux kill-window -t watchbill:issue-722'])
        self.assertIn('issue-722: finished (report); closed its window', self.logged())
        self.assertFalse([x for x in self.logged() if x.startswith('issue-381: finished')])

    def test_an_issue_session_whose_report_waits_for_the_owner(self):
        self.sessions('issue-722')
        self.report('wb-722-report.md', START + 600, 'Waits for the owner: issue 722, A or B?\n')
        self.watch()
        self.assertIn('issue-722: finished (report): waits for the owner; closed its window', self.logged())


class Page(unittest.TestCase):
    """The page: a session ended on a report that waits for the owner shows in History as waiting for you, with the
    report's first lines; its detail shows its report, whatever its label."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        with open(os.path.join(cls.dir, 'vsc-93-report.md'), 'w') as f:
            f.write('# vsc-93\n\nWaits for the owner: which colour?\nline 4\nline 5\nline 6 is not shown\n')
        with open(os.path.join(cls.dir, 'wb-6-report.md'), 'w') as f:
            f.write('# 6\nDone.\n')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def test_report_paths(self):
        with mock.patch.object(server, 'REPORTS', '/r'):
            self.assertEqual(server.report_path('issue-7'), '/r/wb-7-report.md')
            self.assertEqual(server.report_path('vsc-93'), '/r/vsc-93-report.md')
            for bad in ('../x', 'a/b', '.x', '', 'issue-1/x', 'home'):
                self.assertIsNone(server.report_path(bad), bad)

    def test_a_job_that_waits_for_the_owner_shows_in_history(self):
        back = on_samples()
        try:
            tsp, log = server.tsp, server.LOG.get

            def fake(queue, *args):
                if queue == 'sessions' and args == ('-l',):
                    return tsp(queue, *args) + ('70   finished   /var/tmp/bosun/ts-out.ZZ 0        600.00/0.10/0.20 '
                                                '[vsc-93]/home/user/.local/bin/bosun run-session vsc-93 x.md\n')
                if queue == 'sessions' and args == ('-i', '70'):
                    return ('Command: x\nSlots required: 1\nEnqueue time: Wed Dec  9 09:00:00 2026\n'
                            'Start time: Wed Dec  9 09:05:00 2026\nEnd time: Wed Dec  9 09:15:00 2026\n'
                            'Time run: 600.000000s\n')
                return tsp(queue, *args)
            extra = server.eta.parse_log('2026-12-09T09:15:30+00:00 vsc-93: finished (report): waits for the owner; '
                                         'closed its window\n')
            with mock.patch.object(server, 'REPORTS', self.dir), mock.patch.object(server, 'tsp', fake), \
                    mock.patch.object(server.LOG, 'get', lambda: log() + extra), \
                    mock.patch('time.time', return_value=1796810400):
                server._info_cache.clear()
                s = server.collect()
                d = server.detail('sessions', 70)
        finally:
            back()
        rows = {(r['queue'], r['id']): r for r in s['history']}
        v = rows[('sessions', 70)]
        self.assertEqual(v['outcome'], 'report')
        self.assertEqual(v['waits'], '# vsc-93\n\nWaits for the owner: which colour?\nline 4\nline 5\n')
        self.assertNotIn('waits', rows[('sessions', 47)])   # ended on its approval
        self.assertEqual(d['report']['path'], os.path.join(self.dir, 'vsc-93-report.md'))
        self.assertIn('line 6 is not shown', d['report']['head'])   # the pane shows more of it
        self.assertEqual(d['waits'], v['waits'])


NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class Pill(unittest.TestCase):
    """The History row's outcome: a job that waits for the owner has the mark "waits for you", the report's first lines
    on hover."""

    def run_js(self, expr):
        with open(os.path.join(WEB, 'app.js'), encoding='utf-8') as f:
            js = f.read()
        lib = '\n'.join(re.search(p, js, re.S | re.M).group(0) for p in
                        (r'^const esc = .*?;$', r'^const pill = .*?;$', r'^function outcomePill\(.*?^\}'))
        out = subprocess.run([NODE, '-e', lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_waits_for_you_with_the_reports_first_lines_on_hover(self):
        got = self.run_js('outcomePill({outcome: "report", exit: "0", waits: "# vsc-93\\nWaits for the owner: <a> & \\"b\\"\\n"})')
        self.assertIn('>report<', got)
        self.assertIn('>waits for you<', got)
        self.assertIn('title="# vsc-93\nWaits for the owner: &lt;a&gt; &amp; &quot;b&quot;\n"', got)

    def test_no_mark_without_it(self):
        self.assertNotIn('waits for you', self.run_js('outcomePill({outcome: "report", exit: "0"})'))


if __name__ == '__main__':
    unittest.main()
