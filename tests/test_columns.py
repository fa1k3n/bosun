"""More of each job in the Activity tables when there is room (#159): the columns of each table in the order they drop as
it narrows, by its own width, the sparkline first and a phone's layout (#92, #111) last, as it was; and what the new
ones hold: a running job's model, tokens and load, why a finished job failed. The
script's pure parts run in node where it is installed, the rest is read as text (CI has no browser)."""
import html
import json
import re
import shutil
import subprocess
import time
import unittest

from test_load import hour
from test_motion import const, function, read
from test_phone import ESC

NODE = shutil.which('node')


def heads(js):
    """The columns of each table of the Activity page, as the script has them."""
    draw = function(js, 'drawTables')
    out = {n: json.loads(re.search(r'\b%s = (\[.*?\])' % v, draw).group(1).replace("'", '"'))
           for n, v in (('running', 'rh'), ('queued', 'qh'), ('history', 'hh'))}
    for n, f in (('outside', 'outsideTable'), ('long', 'longTable')):
        out[n] = json.loads(re.search(r'const head = (\[.*?\])', function(js, f)).group(1).replace("'", '"'))
    return out


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = js = read('app.js')
        cls.heads = heads(js)
        cls.lib = '\n'.join(
            [ESC, 'let skew = 0, detailKey = null;'] +
            [const(js, n) for n in ('now', 'TD', 'WIDE_ONLY', 'REM', 'TIGHT', 'columnsOf', 'DROP', 'dropAt', 'ESTIMATE', 'est', 'modelName',
                                    'tokensCell', 'coresText', 'QUEUE', 'RES_COLOUR', 'resColour')] +
            [function(js, n) for n in ('dur', 'at', 'tok', 'narrowOf', 'narrowCell', 'stepsOf', 'tr', 'whyFailed', 'whyCell', 'modelCell',
                                       'memText', 'spanText', 'loadOf', 'loadLines', 'sparkline')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}) ?? "null");'],
                             capture_output=True, text=True, check=True, env={'TZ': 'UTC'})
        return json.loads(out.stdout)

    # ---- the columns, by the table's width ----
    def steps(self, table):
        head = self.heads[table]
        return {head[int(i)]: w for i, w in self.run_js(f'stepsOf({json.dumps(head)})').items()}

    def shown(self, table, rem):
        s = self.steps(table)
        return [h for h in self.heads[table] if h not in s or rem >= s[h]]

    def dropped(self, table):
        """The sets of columns that go, one step after another, as the table narrows."""
        s = self.steps(table)
        return [[h for h in self.heads[table] if s.get(h) == w] for w in sorted(set(s.values()), reverse=True)]

    def test_running_drops_the_sparkline_first_and_the_phones_bar_takes_over_last(self):
        self.assertEqual(self.dropped('running'), [['Load'], ['Model'], ['Needs'], ['Tokens'], ['Time', 'ETA']])

    def test_queued_has_no_place_as_its_order_says_it(self):
        self.assertEqual(self.heads['queued'], ['Kind', 'Activity', 'Needs', 'Waits', 'ETA', ''])
        self.assertEqual([h for step in self.dropped('queued') for h in step], ['Needs', 'ETA'])
        self.assertEqual(self.shown('queued', 48), self.heads['queued'])   # its room goes to the others

    def test_history_drops_why_it_failed_last(self):
        self.assertEqual(self.dropped('history'), [['Load'], ['Needs'], ['Pull request'], ['Tokens'], ['Length'], ['Why']])

    def test_the_order_is_one_for_every_table(self):
        order = self.run_js('[...WIDE_ONLY]') + ['Time']
        for t in self.heads:
            went = [h for step in self.dropped(t) for h in sorted(step, key=order.index)]
            self.assertEqual(went, sorted(went, key=order.index), t)

    def test_wide_enough_every_column_shows(self):
        for t, head in self.heads.items():
            self.assertEqual(self.shown(t, 80), head, t)   # 1280 px: a window of 1600 with the left panel open has 1248
        self.assertEqual(self.shown('running', 78), self.heads['running'])

    def test_a_wider_table_never_shows_less(self):
        for t in self.heads:
            was = set()
            for rem in range(20, 90):
                now = set(self.shown(t, rem))
                self.assertLessEqual(was, now, (t, rem))
                was = now

    def test_the_least_step_is_the_phones_columns(self):
        for t, head in self.heads.items():
            hide = self.run_js(f'narrowOf({json.dumps(head)}).hide')
            self.assertEqual(self.shown(t, 30), [h for i, h in enumerate(head) if i not in hide], t)

    def test_each_step_is_a_container_query_of_the_stylesheet(self):
        css = read('app.css')
        drop = self.run_js('DROP')
        for t in self.heads:
            for h, w in self.steps(t).items():
                name = re.escape(drop[str(w)].replace('@', r'\@').replace('[', r'\[').replace(']', r'\]').replace(':', r'\:'))
                self.assertRegex(css, r'@container not \(min-width:%drem\)\{(?:\.[^{}]*\{[^{}]*\})*\.%s\{display:none' % (w, name), (t, h))
        self.assertIn(r'.\@container{container-type:inline-size', css)
        # they come after the rule that shows the column on a wide page, and so win over it
        self.assertLess(css.index(r'.md\:table-cell{'), css.index('@container not (min-width:80rem)'))
        self.assertLess(css.index(r'.md\:hidden{'), css.index(r'.tight\:block{'))

    # ---- the phone, as it was ----
    def test_a_phone_shows_the_columns_it_did(self):
        phone = {'running': ['Kind', 'Activity', 'Of its median', ''], 'queued': ['Kind', 'Activity', 'Waits', ''],
                 'history': ['Kind', 'Activity', 'Ended', 'Outcome'], 'outside': ['Kind', 'Command', 'Of its median', 'State'],
                 'long': ['Kind', 'Long-running', 'Since', 'Backend', 'CPU', 'State', '']}
        for t, head in self.heads.items():
            hide = self.run_js(f'narrowOf({json.dumps(head)}).hide')
            self.assertEqual([h for i, h in enumerate(head) if i not in hide], phone[t], t)

    def test_a_phones_cells_have_the_classes_they_had(self):
        # but for those of a narrow table, which say the same on a phone
        mine = lambda c: not c.startswith(('tight:', '@max-'))   # noqa: E731
        for t, head in self.heads.items():
            cells = self.run_js(f'{json.dumps(head)}.map((h, i) => narrowCell(columnsOf({json.dumps(head)}), i))')
            n = self.run_js(f'narrowOf({json.dumps(head)})')
            for i, c in enumerate(cells):
                want = ('hidden md:table-cell' if i in n['hide'] else
                        'max-md:w-full max-md:max-w-0 max-md:truncate max-md:py-0' if i == n['cut'] else
                        'max-md:max-w-24 max-md:truncate max-md:py-0' if i == n['cap'] else 'max-md:whitespace-nowrap max-md:py-0')
                self.assertEqual(list(filter(mine, c.split())), want.split(), (t, head[i]))
                for k in filter(lambda c: c.startswith('tight:') and c != 'tight:hidden', c.split()):
                    self.assertIn(k.replace('tight:', 'max-md:'), c.split(), (t, head[i]))

    # ---- Why ----
    def why(self, **j):
        return self.run_js(f'whyFailed({json.dumps(j)})')

    def test_a_build_failed_by_its_fault(self):
        self.assertEqual(self.why(queue='builds', failed=True, fault='killed (OOM)', exit='137'), ['killed (OOM)', 'killed (OOM), exit 137'])
        self.assertEqual(self.why(queue='builds', failed=True, fault='ended abnormally (exit 255)', exit='255')[1], 'ended abnormally (exit 255)')

    def test_a_session_failed_by_its_exit(self):
        self.assertEqual(self.why(queue='sessions', failed=True, exit='1'), ['exit 1', 'exit 1'])
        self.assertEqual(self.why(queue='plans', failed=True, exit='137', outcome='killed (OOM)'),
                         ['exit 137', 'exit 137; killed by signal 9; killed (OOM)'])
        # task-spooler 1.0.3 gives 137 as -119
        self.assertEqual(self.why(queue='sessions', failed=True, exit='-119')[1], 'exit 137; killed by signal 9')
        self.assertEqual(self.why(queue='sessions', failed=True, exit='-1')[0], 'exit -1')
        # past the queue's keep its exit is gone, and the log alone says it
        self.assertEqual(self.why(queue='sessions', failed=True, exit=None, outcome='killed (OOM)')[0], 'killed (OOM)')

    def test_what_did_not_fail_says_nothing(self):
        for j in ({'queue': 'sessions', 'exit': '0', 'failed': False, 'outcome': 'PR #1 approved'},
                  {'queue': 'builds', 'exit': '0', 'failed': False, 'fault': None},
                  {'queue': 'builds', 'exit': '101', 'failed': False, 'fault': None},   # its tests, not the machine (#78)
                  {'queue': 'sessions', 'exit': '0', 'failed': True, 'waits': 'waits for the owner: x'},
                  {'queue': 'sessions', 'exit': None, 'failed': False, 'outcome': 'report'}):
            self.assertIsNone(self.why(**j), j)
            self.assertEqual(self.run_js(f'whyCell({json.dumps(j)})'), '')

    def test_its_text_is_escaped(self):
        c = self.run_js("whyCell({ queue: 'builds', failed: true, fault: '<b>\"x\"' })")
        self.assertNotIn('<b>', c)
        self.assertIn('title="&lt;b&gt;&quot;x&quot;"', c)

    # ---- Tokens and Model ----
    def test_the_tokens_with_the_cache_reads_in_the_hover(self):
        c = self.run_js('tokensCell({ tokens: 12345, cache_read: 2000000 })')
        self.assertIn('≈12k', c)
        self.assertIn('Cache reads ≈2.0M.', c)
        self.assertEqual(self.run_js('tokensCell({})'), '')

    def test_the_model_by_its_familys_name(self):
        c = self.run_js("modelCell({ models: ['claude-opus-5-5', 'claude-3-5-haiku-20241022', 'claude-opus-4-1'] })")
        self.assertRegex(c, r'>opus, haiku</span>$')
        self.assertIn('title="claude-opus-5-5, claude-3-5-haiku-20241022, claude-opus-4-1"', c)
        self.assertRegex(self.run_js("modelCell({ models: ['qwen3:30b'] })"), '>qwen3:30b<')
        self.assertNotIn('<i>', self.run_js("modelCell({ models: ['<i>'] })"))
        self.assertEqual([self.run_js(f'modelCell({j})') for j in ('{}', '{ models: [] }')], ['', ''])

    # ---- the sparkline ----
    def spark(self, points):
        return self.run_js(f'sparkline({json.dumps(points)})')

    def test_none_or_one_sample_is_an_empty_cell(self):
        self.assertEqual([self.run_js('sparkline(undefined)'), self.spark([]), self.spark([[time.time(), None, 5]])], ['', '', ''])

    def lines(self, s):
        """The points of each line of a sparkline: {'cpu': [[(x, y), …], …], 'mem': …}, and its dots."""
        name = {'#38bdf8': 'cpu', '#34d399': 'mem'}
        out = {'cpu': [], 'mem': [], 'dots': []}
        for pts, c in re.findall(r'<polyline points="([^"]*)"[^>]*stroke="([^"]*)"', s):
            out[name[c]].append([tuple(map(float, p.split(','))) for p in pts.split()])
        out['dots'] = [(name[c], float(x)) for x, c in re.findall(r'<path d="M([^,"]*),[^"]*h0"[^>]*stroke="([^"]*)"[^>]*stroke-linecap="round"', s)]
        return out

    def tip(self, s):
        return html.unescape(re.search(r'title="([^"]*)"', s).group(1))

    def test_two_thin_lines_in_the_pages_colours(self):
        t = time.time()
        s = self.spark([[t - 300, None, 2 ** 30], [t - 150, 0.0, 2 ** 30], [t, 4.0, 2 ** 31]])
        ln = self.lines(s)
        (cpu,), (mem,) = ln['cpu'], ln['mem']
        # a point's value is that of the time since the one before: a step, not a slope; up is more
        self.assertEqual(cpu, [(0, 19), (48, 19), (48, 1), (96, 1)])
        self.assertEqual([x for x, _ in mem], [0, 48, 48, 96])
        self.assertGreater(mem[0][1], mem[-1][1])
        self.assertEqual(self.tip(s), 'Now: CPU 4.0 cores (blue), memory 2.0 GiB (green)\nAt most in these 5 minutes: memory 2.0 GiB, CPU 4.0 cores as a mean over 2 minutes')

    def test_the_line_spans_the_run_however_long_or_short(self):
        t = time.time()
        for span, said in ((20, '20 seconds'), (90, '90 seconds'), (52 * 60, '52 minutes'), (75 * 60, '75 minutes'), (2 * 3600, '2 hours'),
                           (3 * 3600 + 60, '3 hours 1 minute'), (50 * 3600 + 600, '50 hours 10 minutes')):
            s = self.spark([[t - span, None, 5], [t - span / 2, 1, 5], [t, 1, 5]])
            for k in ('cpu', 'mem'):
                xs = [x for x, _ in self.lines(s)[k][0]]
                self.assertEqual((xs[0], xs[-1]), (0, 96), (span, k))
            self.assertIn(f'At most in these {said}: memory ', self.tip(s))

    def test_an_hour_with_a_build_ten_minutes_in_shows_it_at_the_left(self):
        points = hour()
        d = time.time() - points[-1][0]
        s = self.spark([[p[0] + d, *p[1:]] for p in points])
        (cpu,), (mem,) = self.lines(s)['cpu'], self.lines(s)['mem']
        self.assertEqual((cpu[0][0], cpu[-1][0], mem[0][0], mem[-1][0]), (0, 96, 0, 96))
        high = [x for x, y in cpu if y < 10]
        self.assertTrue(high and 11 < min(high) < 17 and 23 < max(high) < 30, cpu)   # 16 to 24 of 96
        self.assertGreater(min(y for x, y in cpu if x > 30), 18)
        self.assertIn('At most in these 60 minutes: ', self.tip(s))
        self.assertRegex(self.tip(s), r'memory 2\.0 GiB, CPU 4\.0 cores as a mean over \d+ (seconds|minutes)$')   # of its bucket, not of a sample

    def test_a_gap_breaks_the_line_and_is_in_no_figure(self):
        t = time.time()
        s = self.spark([[t - 100, None, 2 ** 30], [t - 75, 1, 2 ** 30], [t - 75, None, None], [t - 25, None, 2 ** 30], [t, 2, 2 ** 30]])
        ln = self.lines(s)
        for k in ('cpu', 'mem'):
            self.assertEqual([(p[0][0], p[-1][0]) for p in ln[k]], [(0, 24), (72, 96)], k)
        self.assertNotIn('NaN', s)
        self.assertIn('At most in these 100 seconds: memory 1.0 GiB, CPU 2.0 cores as a mean over 25 seconds', self.tip(s))

    def test_one_sample_between_two_gaps_is_a_dot(self):
        t = time.time()
        s = self.spark([[t - 100, None, 5], [t - 100, None, None], [t - 50, None, 5], [t - 50, None, None], [t - 25, None, 5], [t, 1, 5]])
        self.assertEqual(self.lines(s)['dots'], [('mem', 0), ('mem', 48)])
        self.assertEqual(len(self.lines(s)['mem']), 1)

    def test_a_job_begun_before_bosun_says_from_when_it_is_known(self):
        t = time.time()
        pts = [[t - 600, None, None], [t - 600, None, 2 ** 30], [t, 1, 2 ** 30]]
        hm = time.strftime('%H:%M', time.gmtime(t - 600))
        self.assertRegex(self.tip(self.spark(pts)), r'\nAt most in these 10 minutes, from (\w+ )?%s, when Bosun started: memory 1\.0 GiB, CPU 1\.0 core as a mean over 10 minutes$' % hm)
        self.assertNotIn('Bosun', self.tip(self.spark(pts[1:])))
        self.assertEqual(self.spark(pts[:2]), '')   # one sample still

    def test_a_quiet_job_reads_as_quiet(self):
        t = time.time()
        s = self.spark([[t - 5 * i, 0.01, 2 ** 20] for i in (2, 1, 0)])
        ys = [float(p.split(',')[1]) for p in re.search(r'points="([^"]*)"[^>]*stroke="#38bdf8"', s).group(1).split()]
        self.assertGreater(min(ys), 18)

    def test_an_old_sample_is_not_said_to_be_now(self):
        t = time.time()
        s = self.spark([[t - 100, 1, 2 ** 30], [t - 90, 1, 2 ** 30]])
        self.assertIn('opacity-40', s)
        self.assertIn('title="At ', s)
        (cpu,) = self.lines(s)['cpu']
        self.assertAlmostEqual(cpu[-1][0], 9.6, delta=0.5)   # the time since is not known, and shows as that


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read('app.js')

    @unittest.skipUnless(NODE, 'node is not installed')
    def test_each_row_has_a_cell_for_each_column(self):
        # whatever state a row of a group is in (a build under its session has its own); Queued's Stop is added to its row
        stubs = ''.join(f'const {n} = () => "{n}";\n' for n in (
            'kindTag', 'activity', 'icons', 'onBackend', 'esc', 'dur', 'at', 'since', 'barCell', 'etaCell', 'outcomePill', 'pill', 'prLink',
            'rowGrip', 'modelCell', 'tokensCell', 'loadCell', 'whyCell', 'doingNote', 'lengthOf'))
        fs = ('runningCells', 'queuedCells', 'historyCells')
        calls = ', '.join(f"['running', 'queued', 'history'].map((where) => {f}({{ where, j: {{ queue: 'builds', id: 7 }} }}))" for f in fs)
        out = subprocess.run([NODE, '-e', 'const state = null;' + stubs + '\n'.join(function(self.js, f) for f in fs) +
                              f'\nprocess.stdout.write(JSON.stringify([{calls}]));'], capture_output=True, text=True, check=True)
        running, queued, history = json.loads(out.stdout)
        h = heads(self.js)
        self.assertEqual([[len(c) for c in g] for g in (running, queued, history)],
                         [[len(h['running'])] * 3, [len(h['queued']) - 1] * 3, [len(h['history'])] * 3])
        for cells, head, where in ((running[0], h['running'], {'Model': 'modelCell', 'Tokens': 'tokensCell', 'Load': 'loadCell', 'ETA': 'etaCell'}),
                                   (history[2], h['history'], {'Outcome': 'outcomePill', 'Why': 'whyCell', 'Tokens': 'tokensCell', 'Load': 'loadCell', 'Pull request': 'prLink'}),
                                   (running[2], h['running'], {'Load': 'loadCell'}), (history[0], h['history'], {'Load': 'loadCell'})):
            for col, cell in where.items():
                self.assertEqual(cells[head.index(col)], cell, col)
        self.assertNotIn('loadCell', running[1] + history[1])   # what has not started has no load
        self.assertIn('foldRow(x, rh.length)', function(self.js, 'drawTables'))

    def test_the_load_is_patched_apart_from_the_rows(self):
        self.assertRegex(function(self.js, 'connect'), r"es\.addEventListener\('load', \(ev\) => \{ newLoads\(JSON\.parse\(ev\.data\), ev\.lastEventId\); drawLoads\(\); \}\);")
        self.assertIn('morph(', function(self.js, 'drawLoads'))
        self.assertIn('loadCell(', function(self.js, 'runningCells'))

    def test_every_table_of_the_activity_is_measured(self):
        for f in ('drawTables', 'outsideTable', 'longTable'):
            self.assertIn('columnsOf(', function(self.js, f))
        self.assertIn("n ? '@container ' : ''", function(self.js, 'table'))


if __name__ == '__main__':
    unittest.main()
