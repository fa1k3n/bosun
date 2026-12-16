"""More of each job in the Activity tables when there is room (#159): the columns of each table in the order they drop as
it narrows, by its own width, the sparkline first and a phone's layout (#92, #111) last, as it was; and what the new
ones hold: a running job's model, tokens and load, a waiting job's place in its queue, why a finished job failed. The
script's pure parts run in node where it is installed, the rest is read as text (CI has no browser)."""
import html
import json
import re
import shutil
import subprocess
import time
import unittest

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
                                    'tokensCell', 'LOAD_SPAN', 'coresText', 'QUEUE', 'RES_COLOUR', 'resColour')] +
            [function(js, n) for n in ('dur', 'at', 'tok', 'narrowOf', 'narrowCell', 'stepsOf', 'tr', 'whyFailed', 'whyCell', 'modelCell',
                                       'memText', 'sparkline', 'heldOrder', 'placesOf')])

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

    def test_queued_drops_its_place_last(self):
        self.assertEqual(self.dropped('queued')[0], ['Needs'])
        self.assertEqual(self.dropped('queued')[-1][0], 'Place')

    def test_history_drops_why_it_failed_last(self):
        self.assertEqual(self.dropped('history'), [['Needs'], ['Pull request'], ['Tokens'], ['Length'], ['Why']])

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

    # ---- Place ----
    def test_the_place_of_a_job_is_its_own_queues(self):
        q = [{'queue': 'sessions', 'id': 9}, {'queue': 'sessions', 'id': 4}, {'queue': 'builds', 'id': 7}, {'queue': 'sessions', 'id': 5}]
        # the queue's own order, as a move left it, not the ids'
        self.assertEqual(self.run_js(f'placesOf({json.dumps(q)}, null)'), {'sessions/9': 1, 'sessions/4': 2, 'sessions/5': 3, 'builds/7': 1})
        drop = {'queue': 'sessions', 'order': ['sessions/5', 'sessions/9', 'sessions/4']}
        self.assertEqual(self.run_js(f'placesOf({json.dumps(q)}, {json.dumps(drop)})'),
                         {'sessions/5': 1, 'sessions/9': 2, 'sessions/4': 3, 'builds/7': 1})
        self.assertEqual(self.run_js('placesOf([], null)'), {})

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

    def test_two_thin_lines_in_the_pages_colours(self):
        t = time.time()
        s = self.spark([[t - 300, None, 2 ** 30], [t - 150, 0.0, 2 ** 30], [t, 4.0, 2 ** 31]])
        lines = dict(re.findall(r'<polyline points="([^"]*)"[^>]*stroke="([^"]*)"', s))
        by = {c: [tuple(map(float, p.split(','))) for p in pts.split()] for pts, c in lines.items()}
        cpu, mem = by['#38bdf8'], by['#34d399']
        self.assertEqual([x for x, _ in mem], [0, 48, 96])   # five minutes across, the newest at the right
        self.assertEqual(cpu, [(48, 19), (96, 1)])           # none where the first sample has none; up is more
        self.assertGreater(mem[0][1], mem[2][1])
        tip = html.unescape(re.search(r'title="([^"]*)"', s).group(1))
        self.assertEqual(tip, 'Now: CPU 4.0 cores (blue), memory 2.0 GiB (green)\nAt most in these 5m: 4.0 cores, 2.0 GiB')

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


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read('app.js')

    @unittest.skipUnless(NODE, 'node is not installed')
    def test_each_row_has_a_cell_for_each_column(self):
        # whatever state a row of a group is in (a build under its session has its own); Queued's Stop is added to its row
        stubs = ''.join(f'const {n} = () => "{n}";\n' for n in (
            'kindTag', 'activity', 'icons', 'onBackend', 'esc', 'dur', 'at', 'since', 'barCell', 'etaCell', 'outcomePill', 'pill', 'prLink',
            'rowGrip', 'modelCell', 'tokensCell', 'loadCell', 'whyCell'))
        fs = ('runningCells', 'queuedCells', 'historyCells')
        calls = ', '.join(f"['running', 'queued', 'history'].map((where) => {f}({{ where, j: {{ queue: 'builds', id: 7 }} }}))" for f in fs)
        out = subprocess.run([NODE, '-e', 'const state = null;' + stubs + '\n'.join(function(self.js, f) for f in fs) +
                              f'\nprocess.stdout.write(JSON.stringify([{calls}]));'], capture_output=True, text=True, check=True)
        running, queued, history = json.loads(out.stdout)
        h = heads(self.js)
        self.assertEqual([[len(c) for c in g] for g in (running, queued, history)],
                         [[len(h['running'])] * 3, [len(h['queued']) - 1] * 3, [len(h['history'])] * 3])
        for cells, head, where in ((running[0], h['running'], {'Model': 'modelCell', 'Tokens': 'tokensCell', 'Load': 'loadCell', 'ETA': 'etaCell'}),
                                   (history[2], h['history'], {'Outcome': 'outcomePill', 'Why': 'whyCell', 'Tokens': 'tokensCell', 'Pull request': 'prLink'})):
            for col, cell in where.items():
                self.assertEqual(cells[head.index(col)], cell, col)
        self.assertNotIn('loadCell', running[1] + running[2])   # what does not run has no load
        self.assertIn('foldRow(x, rh.length)', function(self.js, 'drawTables'))

    def test_the_load_is_patched_apart_from_the_rows(self):
        self.assertRegex(function(self.js, 'connect'), r"es\.addEventListener\('load', \(ev\) => \{ loads = JSON\.parse\(ev\.data\); drawLoads\(\); \}\);")
        self.assertIn('morph(', function(self.js, 'drawLoads'))
        self.assertIn('loadCell(', function(self.js, 'runningCells'))

    def test_the_places_are_of_the_whole_queue_whatever_the_filter_shows(self):
        self.assertIn('placesOf(s.queued, pending)', function(self.js, 'drawTables'))

    def test_every_table_of_the_activity_is_measured(self):
        for f in ('drawTables', 'outsideTable', 'longTable'):
            self.assertIn('columnsOf(', function(self.js, f))
        self.assertIn("n ? '@container ' : ''", function(self.js, 'table'))


if __name__ == '__main__':
    unittest.main()
