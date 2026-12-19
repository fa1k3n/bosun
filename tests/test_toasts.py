"""The page's notices (#112): a job added, failed or done while the page is open gives a short notice in its corner that
closes by itself, and the bell in the header lists the last 20. The page works them out from two states of the stream
one after the other; nothing is kept on the server. CI has no browser: the page's text is read, and the script's pure
parts run in node where it is installed."""
import json
import os
import re
import shutil
import subprocess
import unittest

from helpers import WEB
from test_motion import const, function


def read(name):
    with open(os.path.join(WEB, name), encoding='utf-8') as f:
        return f.read()


NODE = shutil.which('node')
PURE = ['noticeName', 'endingOf', 'noticesOf', 'summaryOf', 'groupNotices', 'awaySummary', 'noticeKindsOf',
        'pickNotices', 'bellOf', 'bellAfter', 'unseenOf', 'toastMs', 'noticeSettings', 'notify']


def job(queue, id_, label, **kw):
    return {'queue': queue, 'id': id_, 'label': label, **kw}


def state(now, running=(), queued=(), history=()):
    return {'now': now, 'running': list(running), 'queued': list(queued), 'history': list(history)}


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    """The pure functions of the script, run in node."""
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        consts = ['NOTICE_KINDS', 'BELL_MAX', 'TOAST_MAX', 'QUEUE_PLURAL', 'VERB_PLURAL', 'KIND_WORD']
        # toastable is looked for with care, so that a script without it fails its own tests and no other
        has = ['toastable'] if 'function toastable(' in js else []
        cls.lib = '\n'.join([const(js, c) for c in ['esc'] + consts] + [function(js, f) for f in PURE + has])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def notices(self, prev, nxt):
        return self.run_js(f'noticesOf({json.dumps(prev)}, {json.dumps(nxt)})')

    # ---- what changed between two states ----
    def test_a_job_queued_a_build_failed_and_a_session_done_each_give_one_notice(self):
        prev = state(1000, running=[job('sessions', 49, 'issue-758', start=900), job('builds', 116, 'issue-757/757-el9', start=950)])
        nxt = state(1005, queued=[job('sessions', 51, 'issue-771', enqueued=1003)],
                    history=[job('sessions', 49, 'issue-758', start=900, end=1004, exit='0', failed=False),
                             job('builds', 116, 'issue-757/757-el9', start=950, end=1004, exit='101', fault=None)])
        got = self.notices(prev, nxt)
        self.assertEqual([(n['kind'], n['text'], n['tone'], n['key']) for n in got], [
            ('added', 'issue-771 queued', 'neutral', 'sessions/51'),
            ('done', 'issue-758 done', 'neutral', 'sessions/49'),
            ('failed', 'b116 issue-757/757-el9 failed (exit 101)', 'red', 'builds/116')])
        self.assertTrue(all(n['t'] == 1005 for n in got))
        # each one a toast of its own: three are not grouped
        self.assertEqual(len(self.run_js(f'groupNotices(noticesOf({json.dumps(prev)}, {json.dumps(nxt)}))')), 3)

    def test_a_session_outside_the_queues_gives_none(self):
        # a claude or an Ollama runner run by hand, or a wb start from VS Code (#179): no queue started them, and their
        # rows come and go with no notice; an Ollama runner comes at each load of a model
        outs = [job('outside', '401@900', 'ollama runner --model m', pid=401, start=900, outside=True, kind='session'),
                job('outside', '500@950', 'claude --model x', pid=500, start=950, outside=True, kind='session')]
        ended = job('outside', '700@100', '821-x · planner', pid=700, start=100, end=1004, outcome='ended', outside=True, kind='plan')
        self.assertEqual(self.notices(state(1000), state(1005, running=outs)), [])
        self.assertEqual(self.notices(state(1005, running=outs), state(1010, history=[ended])), [])
        self.assertEqual(self.notices(state(1005, running=[{**ended, 'end': None}]), state(1010, history=[ended])), [])

    def test_the_first_load_gives_none(self):
        nxt = state(1005, queued=[job('sessions', 51, 'issue-771')])
        self.assertEqual(self.notices(None, nxt), [])

    def test_nothing_changed_gives_none(self):
        s = state(1000, running=[job('sessions', 49, 'issue-758', start=900)], queued=[job('builds', 3, 'x/y')],
                  history=[job('sessions', 40, 'issue-1', end=500, exit='0')])
        self.assertEqual(self.notices(s, {**s, 'now': 1005}), [])

    def test_a_job_that_starts_from_the_queue_is_no_new_notice(self):
        prev = state(1000, queued=[job('sessions', 51, 'issue-771')])
        nxt = state(1005, running=[job('sessions', 51, 'issue-771', start=1004)])
        self.assertEqual(self.notices(prev, nxt), [])

    def test_a_job_that_starts_at_once_is_added_as_started(self):
        nxt = state(1005, running=[job('builds', 7, 'issue-11/suite', start=1004)])
        got = self.notices(state(1000), nxt)
        self.assertEqual([(n['kind'], n['text']) for n in got], [('added', 'b7 issue-11/suite started')])

    def test_a_job_queued_and_ended_between_two_states_is_added_and_ended(self):
        nxt = state(1005, history=[job('builds', 8, 'issue-11/fmt', start=1001, end=1003, exit='0')])
        got = self.notices(state(1000), nxt)
        self.assertEqual([(n['kind'], n['text']) for n in got], [('added', 'b8 issue-11/fmt queued'), ('done', 'b8 issue-11/fmt done')])

    def test_an_old_row_that_comes_into_history_is_not_new(self):
        # History is cut to its newest rows: one that slides in from under the cut ended long ago
        nxt = state(1005, history=[job('sessions', 3, 'issue-3', start=100, end=200, exit='0')])
        self.assertEqual(self.notices(state(1000), nxt), [])

    def test_how_a_job_ended(self):
        def ended(j):
            prev = state(1000, running=[{**j, 'end': None}])
            return [(n['kind'], n['text'], n['tone']) for n in self.notices(prev, state(1005, history=[j]))]
        self.assertEqual(ended(job('builds', 5, 'issue-1/suite', exit='0', fault=None)), [('done', 'b5 issue-1/suite done', 'neutral')])
        self.assertEqual(ended(job('builds', 5, 'issue-1/suite', exit='137', fault='killed (OOM)')),
                         [('failed', 'b5 issue-1/suite failed (killed (OOM))', 'red')])
        self.assertEqual(ended(job('builds', 5, 'issue-1/suite', exit='143', fault='stopped')),
                         [('done', 'b5 issue-1/suite stopped', 'amber')])
        self.assertEqual(ended(job('sessions', 48, 'issue-12', exit='1', outcome=None)), [('failed', 'issue-12 failed (exit 1)', 'red')])
        self.assertEqual(ended(job('sessions', 48, 'issue-12', exit='0', outcome='#12 waits for the owner')),
                         [('done', 'issue-12 waits for you', 'red')])
        self.assertEqual(ended(job('sessions', 48, 'issue-12', exit='0', waits='Decide: A or B')),
                         [('done', 'issue-12 waits for you', 'red')])
        self.assertEqual(ended(job('sessions', 48, 'issue-12', exit='143', outcome='stopped by the owner')),
                         [('done', 'issue-12 stopped', 'amber')])
        self.assertEqual(ended(job('plans', 3, 'plan-20', exit='0', outcome='round 2 green')), [('done', 'plan-20 done', 'neutral')])

    # ---- at most three at once ----
    def test_more_than_three_in_one_moment_are_one_per_kind(self):
        prev = state(1000, running=[job('builds', i, f'issue-1/b{i}', start=990) for i in range(1, 5)])
        nxt = state(1005, history=[job('builds', i, f'issue-1/b{i}', end=1004, exit='0') for i in range(1, 5)])
        got = self.run_js(f'groupNotices(noticesOf({json.dumps(prev)}, {json.dumps(nxt)}))')
        self.assertEqual([(n['text'], n['tone'], len(n['items'])) for n in got], [('4 builds done', 'neutral', 4)])

    def test_a_kind_alone_stays_whole_beside_a_summary(self):
        prev = state(1000, running=[job('builds', i, f'issue-1/b{i}', start=990) for i in range(1, 5)])
        nxt = state(1005, queued=[job('sessions', 9, 'issue-9')],
                    history=[job('builds', i, f'issue-1/b{i}', end=1004, exit='0' if i != 2 else '2') for i in range(1, 5)])
        got = self.run_js(f'groupNotices(noticesOf({json.dumps(prev)}, {json.dumps(nxt)}))')
        self.assertEqual([(n['text'], n['tone']) for n in got],
                         [('issue-9 queued', 'neutral'), ('3 builds done', 'neutral'), ('b2 issue-1/b2 failed (exit 2)', 'red')])

    def test_more_than_three_kinds_are_one_summary(self):
        ns = [{'kind': k, 'queue': q, 'verb': v, 'tone': t, 'text': 'x', 't': 5, 'key': f'{q}/{i}'}
              for i, (k, q, v, t) in enumerate([('added', 'sessions', 'queued', 'neutral'), ('added', 'builds', 'queued', 'neutral'),
                                                 ('failed', 'builds', 'failed', 'red'), ('done', 'plans', 'done', 'neutral'),
                                                 ('done', 'sessions', 'done', 'neutral')])]
        got = self.run_js(f'groupNotices({json.dumps(ns)})')
        self.assertEqual([(n['text'], n['tone'], len(n['items'])) for n in got], [('5 jobs: 2 queued, 1 failed, 2 done', 'red', 5)])
        self.assertEqual(self.run_js(f'groupNotices({json.dumps(ns[:3])}).length'), 3)

    def test_a_reconnect_gives_one_summary(self):
        ns = [{'kind': 'done', 'queue': 'sessions', 'verb': 'done', 'tone': 'neutral', 'text': 'issue-1 done', 't': 5, 'key': 'sessions/1'},
              {'kind': 'failed', 'queue': 'builds', 'verb': 'failed', 'tone': 'red', 'text': 'b2 x failed (exit 1)', 't': 5, 'key': 'builds/2'}]
        got = self.run_js(f'awaySummary({json.dumps(ns)})')
        self.assertEqual((got['text'], got['tone'], got['kind'], len(got['items'])), ('While away: 1 failed, 1 done', 'red', 'failed', 2))
        self.assertIsNone(self.run_js('awaySummary([])'))
        one = self.run_js(f'awaySummary({json.dumps(ns[:1])})')
        self.assertEqual(one['text'], 'While away: issue-1 done')

    # ---- which notices give a toast (#155): a build only where a fault of the machine ended it ----
    def told(self, *states, lost=False):
        """The stream's states one after another through notify: the toasts shown, and the bell."""
        return self.run_js('''(() => {
          const shown = [], S = %s;
          Object.assign(globalThis, { noticeKinds: noticeKindsOf(null), bell: [], away: false, BELL_KEY: 'k',
            localStorage: { setItem() {} }, renderBell() {}, showToast(n) { shown.push([n.text, n.tone]); } });
          for (let i = 1; i < S.length; i++) { away = %s; notify(S[i - 1], S[i]); }
          return { shown, bell };
        })()''' % (json.dumps(states), json.dumps(lost)))

    def runs(self, lost=False):
        red = job('builds', 1, 'issue-781/781-tests', start=1001, end=1004, exit='101', fault=None)
        green = job('builds', 2, 'issue-781/781-suite', start=1006, end=1009, exit='0', fault=None)
        return self.told(state(1000), state(1002, running=[{**red, 'end': None}]), state(1005, history=[red]),
                         state(1007, history=[red], running=[{**green, 'end': None}]), state(1010, history=[green, red]),
                         lost=lost)

    def test_a_red_test_run_and_then_a_green_one_give_no_toast_and_are_in_the_bell(self):
        for lost in (False, True):   # nor a summary of what came while away
            got = self.runs(lost)
            self.assertEqual(got['shown'], [], lost)
            self.assertEqual([(n['text'], n['tone']) for n in got['bell']], [
                ('b2 issue-781/781-suite done', 'neutral'), ('b2 issue-781/781-suite started', 'neutral'),
                ('b1 issue-781/781-tests failed (exit 101)', 'red'), ('b1 issue-781/781-tests started', 'neutral')])
            self.assertEqual(set(got['bell'][0]), {'t', 'text', 'tone', 'kind', 'key'})   # only what it shows

    def test_a_build_gives_a_toast_where_a_fault_of_the_machine_ended_it(self):
        def ended(**kw):
            j = job('builds', 5, 'issue-1/suite', start=900, end=1004, **kw)
            return self.told(state(1000, running=[{**j, 'end': None}]), state(1005, history=[j]))['shown']
        for f, e in (('killed (OOM)', '137'), ('timed out', '124'), ('could not run', '-1'), ('killed by signal 9', '-1'),
                     ('ended abnormally (exit 255)', '255')):   # 255: also ssh's, where it loses a backend
            self.assertEqual(ended(exit=e, fault=f), [[f'b5 issue-1/suite failed ({f})', 'red']])
        self.assertEqual(ended(exit='143', fault='stopped'), [])   # the owner did it

    def test_a_session_killed_by_the_out_of_memory_killer_gives_a_red_toast(self):
        j = job('sessions', 48, 'issue-12', start=900, end=1004, exit='137', outcome='killed (OOM)')
        got = self.told(state(1000, running=[{**j, 'end': None}]), state(1005, history=[j]))
        self.assertEqual(got['shown'], [['issue-12 failed (killed (OOM))', 'red']])
        # the queue has dropped its job between two states: the log tells no exit, but how it ended
        got = self.told(state(1000, running=[{**j, 'end': None}]), state(1005, history=[{**j, 'exit': None}]))
        self.assertEqual(got['shown'], [['issue-12 failed (killed (OOM))', 'red']])
        # one that ended well, given the words of a later session of its label
        got = self.told(state(1000, running=[{**j, 'end': None}]), state(1005, history=[{**j, 'exit': '0'}]))
        self.assertEqual(got['shown'], [['issue-12 done', 'neutral']])

    def test_a_session_or_a_round_gives_its_toasts_as_before(self):
        s, p = job('sessions', 48, 'issue-12'), job('plans', 3, 'plan-20')
        got = self.told(state(1000), state(1005, queued=[s, p]),
                        state(1010, history=[{**s, 'end': 1009, 'exit': '0', 'waits': 'A or B'}, {**p, 'end': 1009, 'exit': '1'}]))
        self.assertEqual(got['shown'], [['issue-12 queued', 'neutral'], ['plan-20 queued', 'neutral'],
                                        ['issue-12 waits for you', 'red'], ['plan-20 failed (exit 1)', 'red']])

    def test_a_builds_exit_is_not_counted_in_a_summary(self):
        red = [job('builds', i, f'issue-1/b{i}', start=900, end=1004, exit='1', fault=None) for i in range(1, 5)]
        done = job('sessions', 9, 'issue-9', start=900, end=1004, exit='0')
        prev = state(1000, running=[{**j, 'end': None} for j in [*red, done]])
        nxt = state(1005, history=[*red, done])
        self.assertEqual(self.told(prev, nxt)['shown'], [['issue-9 done', 'neutral']])
        got = self.told(prev, nxt, lost=True)
        self.assertEqual(got['shown'], [['While away: issue-9 done', 'neutral']])
        self.assertEqual(len(got['bell']), 5)

    # ---- how long a toast stays ----
    def test_a_failure_stays_ten_seconds_the_rest_five(self):
        self.assertEqual(self.run_js('toastMs({ kind: "done" })'), 5000)
        self.assertEqual(self.run_js('toastMs({ kind: "added" })'), 5000)
        self.assertEqual(self.run_js('toastMs({ kind: "failed" })'), 10000)
        self.assertEqual(self.run_js('toastMs({ kind: "mixed", items: [{ kind: "done" }, { kind: "failed" }] })'), 10000)

    # ---- which kinds give a notice: the setting, kept in the browser ----
    def test_every_kind_is_on_by_default(self):
        for kept in ('null', '"junk"', '"[1]"', '"{\\"added\\": \\"no\\"}"'):
            self.assertEqual(self.run_js(f'noticeKindsOf({kept})'), {'added': True, 'failed': True, 'done': True}, kept)
        self.assertEqual(self.run_js('noticeKindsOf(JSON.stringify({ added: false, done: true }))'),
                         {'added': False, 'failed': True, 'done': True})

    def test_a_kind_turned_off_gives_no_notice(self):
        ns = [{'kind': 'added'}, {'kind': 'failed'}, {'kind': 'done'}]
        self.assertEqual(self.run_js(f'pickNotices({json.dumps(ns)}, {{ added: false, failed: true, done: true }})'),
                         [{'kind': 'failed'}, {'kind': 'done'}])

    def test_the_setting_has_a_check_for_each_kind(self):
        html = self.run_js('noticeSettings({ added: true, failed: false, done: true })')
        boxes = re.findall(r'<input[^>]*data-notice-kind="(\w+)"[^>]*>', html)
        self.assertEqual(boxes, ['added', 'failed', 'done'])
        self.assertIn('a build gives one in the corner only where a fault of the machine ended it', html)   # #155
        for k, on in (('added', True), ('failed', False), ('done', True)):
            tag = re.search(r'<input[^>]*data-notice-kind="%s"[^>]*>' % k, html).group(0)
            self.assertIn('type="checkbox"', tag)
            self.assertEqual(' checked' in tag, on, k)

    # ---- the bell: the last 20, newest first, kept in the browser ----
    def test_the_bell_keeps_the_last_twenty_newest_first(self):
        old = [{'t': i, 'text': f'old {i}', 'tone': 'neutral', 'kind': 'done', 'key': f'sessions/{i}'} for i in range(19, 0, -1)]
        new = [{'t': 30, 'text': 'a', 'tone': 'neutral', 'kind': 'added', 'key': 'sessions/30', 'queue': 'sessions', 'verb': 'queued'},
               {'t': 30, 'text': 'b', 'tone': 'red', 'kind': 'failed', 'key': 'builds/31', 'queue': 'builds', 'verb': 'failed'}]
        got = self.run_js(f'bellAfter({json.dumps(old)}, {json.dumps(new)})')
        self.assertEqual(len(got), 20)
        self.assertEqual([g['text'] for g in got[:3]], ['b', 'a', 'old 19'])
        self.assertEqual(got[0], {'t': 30, 'text': 'b', 'tone': 'red', 'kind': 'failed', 'key': 'builds/31'})   # only what it shows

    def test_the_bell_reads_what_was_kept_with_care(self):
        for kept in ('null', '"junk"', '"{}"', '"[1, null, {}]"'):
            self.assertEqual(self.run_js(f'bellOf({kept})'), [], kept)
        good = {'t': 3, 'text': 'issue-1 done', 'tone': 'neutral', 'kind': 'done', 'key': 'sessions/1'}
        self.assertEqual(self.run_js(f'bellOf({json.dumps(json.dumps([good, {"t": "x"}]))})'), [good])

    def test_the_bell_counts_what_came_since_it_was_last_opened(self):
        b = [{'t': 30}, {'t': 20}, {'t': 10}]
        self.assertEqual(self.run_js(f'unseenOf({json.dumps(b)}, 15)'), 2)
        self.assertEqual(self.run_js(f'unseenOf({json.dumps(b)}, 0)'), 3)
        self.assertEqual(self.run_js(f'unseenOf({json.dumps(b)}, 30)'), 0)


class Text(unittest.TestCase):
    """What the page and its script say, read as text."""
    @classmethod
    def setUpClass(cls):
        cls.js, cls.html, cls.css = read('app.js'), read('index.html'), read('app.css')

    def test_the_bell_is_in_the_header(self):
        m = re.search(r'<span class="ml-auto[^"]*">(.*?)</span>\n</header>', self.html, re.S)
        self.assertIsNotNone(m)
        self.assertIn('id="bell"', m.group(1))
        tag = re.search(r'<button[^>]*id="bell"[^>]*>', self.html).group(0)
        for c in ('h-11', 'w-11'):
            self.assertIn(c, re.search(r'class="([^"]*)"', tag).group(1).split())
        self.assertIn('aria-label="Notices"', tag)
        self.assertIn('aria-controls="bell-list"', tag)
        self.assertIn('id="bell-list"', self.html)

    def test_the_toasts_sit_bottom_right_and_along_the_bottom_on_a_phone(self):
        tag = re.search(r'<div[^>]*id="toasts"[^>]*>', self.html).group(0)
        cls = re.search(r'class="([^"]*)"', tag).group(1).split()
        for c in ('fixed', 'right-4', 'bottom-4', 'phone:inset-x-2'):
            self.assertIn(c, cls)
        self.assertIn('aria-live="polite"', tag)
        self.assertIn('phone\\:inset-x-2', self.css)

    def test_kept_in_the_browser_and_not_the_systems_notifications(self):
        for text in ("const BELL_KEY = 'bosun-web.notices';", "const NOTICE_KINDS_KEY = 'bosun-web.notice-kinds';",
                     'localStorage.setItem(BELL_KEY', 'localStorage.getItem(BELL_KEY)',
                     'localStorage.setItem(NOTICE_KINDS_KEY', 'localStorage.getItem(NOTICE_KINDS_KEY)'):
            self.assertIn(text, self.js)
        # the notices' own part of the script: the browser's notifications are a part of their own since #158
        part = self.js[self.js.index('// ---- notices (#112)'):self.js.index('// ---- the notifications of this browser (#158)')]
        self.assertIn('function showToast(', part)
        self.assertNotIn('Notification', part)

    def test_a_toast_stops_its_timer_under_the_pointer_and_closes_on_its_cross(self):
        t = function(self.js, 'showToast')
        for text in ("'pointerenter'", "'pointerleave'", 'clearTimeout(', 'data-toast-close', 'data-toast-open', 'toastMs('):
            self.assertIn(text, t)
        self.assertIn('anim-in', t)   # its entry is the page's CSS animation, which reduced motion turns off

    def test_the_stream_tells_each_change_and_a_reconnect(self):
        c = function(self.js, 'connect')
        self.assertIn('notify(', c)
        self.assertRegex(c, r'onerror = \(\) => \{[^}]*away = true')
        n = function(self.js, 'notify')
        for text in ('noticesOf(', 'pickNotices(', 'awaySummary(', 'groupNotices(', 'bellAfter('):
            self.assertIn(text, n)

    def test_the_settings_page_has_the_kinds(self):
        self.assertIn('noticeSettings(', function(self.js, 'renderSettings'))


if __name__ == '__main__':
    unittest.main()
