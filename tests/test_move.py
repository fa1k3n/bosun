"""bosun move and the page's drag of a waiting job (#72): the command reorders a queue and logs each move; the server's
move runs it, only with the token, only for a waiting job before or after another waiting job of its own queue; the
page's pure order logic (where a drop lands, before or after which job) runs in node. task-spooler and bosun are
stand-ins; nothing real is asked."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from helpers import CONFIG, REPO, WEB, server

BOSUN = os.path.join(REPO, 'bosun')
HEAD = 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/1]\n'


def listing(*jobs):
    """tsp -l of the jobs given as (id, state, label)."""
    out = HEAD
    for i, state, label in jobs:
        out += (f'{i:<4} {state:<10} /var/tmp/bosun/ts-out.X{i}                         [{label}]/bin/true\n' if state == 'running'
                else f'{i:<4} {state:<10} (file)                                       [{label}]/bin/true\n')
    return out


# A task-spooler that keeps each queue's listing in a file of the test's root and swaps two jobs on -U a-b.
FAKE_TSP = r'''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock); f=$BOSUN_ROOT/$q-l.txt
case $1 in
  -l) if [ -f "$f" ]; then cat "$f"; else printf 'ID   State      Output\n'; fi ;;
  -S) ;;
  -U) a=${2%-*}; b=${2#*-}; echo "tsp $q -U $2" >> "$BOSUN_ROOT/acts"
      awk -v a="$a" -v b="$b" '{ l[NR] = $0 } $1 == a { i = NR } $1 == b { j = NR }
        END { if (i && j) { t = l[i]; l[i] = l[j]; l[j] = t } for (n = 1; n <= NR; n++) print l[n] }' "$f" > "$f.new" &&
      mv "$f.new" "$f" ;;
  *) echo "the stand-in tsp is not asked $*" >&2; exit 1 ;;
esac
'''


class MoveCommand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        bin_ = os.path.join(cls.dir, 'bin')
        os.makedirs(bin_)
        with open(os.path.join(bin_, 'tsp'), 'w') as f:
            f.write(FAKE_TSP)
        os.chmod(os.path.join(bin_, 'tsp'), 0o755)
        cls.env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': cls.dir, 'TZ': 'UTC',
                   'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_CONFIG': os.path.join(cls.dir, 'config')}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.root = tempfile.mkdtemp(dir=self.dir)
        os.makedirs(os.path.join(self.root, 'watch'))
        with open(os.path.join(self.root, 'sessions-l.txt'), 'w') as f:
            f.write(listing((49, 'running', 'issue-11'), (51, 'queued', 'issue-13'), (52, 'queued', 'issue-14'),
                            (53, 'queued', 'issue-15'), (54, 'queued', 'issue-16')))
        with open(os.path.join(self.root, 'builds-l.txt'), 'w') as f:
            f.write(listing((8, 'queued', 'tidy')))

    def move(self, *args, **env):
        return subprocess.run([BOSUN, 'move', *args], env={**self.env, 'BOSUN_ROOT': self.root, **env}, capture_output=True,
                              text=True, timeout=60)

    def order(self):
        with open(os.path.join(self.root, 'sessions-l.txt')) as f:
            return [re.search(r'\[(.*?)\]', ln).group(1) for ln in f.read().splitlines()[1:] if ' queued ' in ln]

    def logged(self):
        try:
            with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
                lines = f.read().splitlines()
        except OSError:
            return []
        for ln in lines:
            self.assertRegex(ln, r'^\d{4}-\d\d-\d\dT\S+ ')
        return [ln.split(' ', 1)[1] for ln in lines]

    def test_before_another_from_the_page_is_logged_with_its_address(self):
        r = self.move('issue-16', 'before', 'issue-14', BOSUN_MOVE_FROM='the page at 10.0.0.5')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.order(), ['issue-13', 'issue-16', 'issue-14', 'issue-15'])
        self.assertEqual(self.logged(), ['issue-16: s54 moved before issue-14 s52 in sessions, by the owner, from the page at 10.0.0.5'])

    def test_after_another_from_the_command_line(self):
        r = self.move('issue-13', 'after', 'issue-15')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.order(), ['issue-14', 'issue-15', 'issue-13', 'issue-16'])
        self.assertEqual(self.logged(), ['issue-13: s51 moved after issue-15 s53 in sessions, by the owner, from the command line'])

    def test_to_the_front(self):
        r = self.move('issue-15')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.order(), ['issue-15', 'issue-13', 'issue-14', 'issue-16'])
        self.assertEqual(self.logged(), ['issue-15: s53 moved to the front of sessions, by the owner, from the command line'])

    def test_where_it_is_already_nothing_moves_and_nothing_is_logged(self):
        r = self.move('issue-14', 'after', 'issue-13')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.order(), ['issue-13', 'issue-14', 'issue-15', 'issue-16'])
        self.assertEqual(self.logged(), [])

    def test_a_running_job_or_one_of_another_queue_is_refused(self):
        self.assertEqual(self.move('issue-11', 'before', 'issue-13').returncode, 1)
        self.assertEqual(self.move('issue-13', 'before', 'issue-11').returncode, 1)
        self.assertEqual(self.move('tidy', 'before', 'issue-13').returncode, 1)
        self.assertEqual(self.order(), ['issue-13', 'issue-14', 'issue-15', 'issue-16'])
        self.assertEqual(self.logged(), [])


# A bosun that says what it was asked, and from where.
STAND_IN = '''#!/bin/sh
echo "$* | $BOSUN_MOVE_FROM" >> "$BOSUN_TEST_ASKED"
[ "$2" = issue-99 ] && { echo "bosun move: no waiting job issue-99" >&2; exit 1; }
exit 0
'''
QUEUES = {
    'sessions': listing((49, 'running', 'issue-11'), (51, 'queued', 'issue-13'), (52, 'queued', 'issue-14'),
                        (53, 'queued', 'issue-15'), (55, 'queued', ''), (56, 'queued', 'twice'), (57, 'queued', 'twice')),
    'builds': listing((7, 'running', 'issue-11/suite'), (8, 'queued', 'tidy'), (9, 'queued', 'issue-14')),
    'plans': listing((3, 'running', 'plan-20'), (4, 'queued', 'plan-21'), (5, 'queued', 'plan-22')),
}


def fake_tsp(queue, *args):
    if args == ('-l',):
        return QUEUES[queue]
    raise AssertionError(f'tsp asked {args}: a move asks only -l')


class MoveOverHttp(unittest.TestCase):
    """The page's drop runs bosun move, only with the token, as Stop and the settings: a Bearer header, compared in
    constant time; and only for a waiting job before or after another waiting job of its own queue."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.asked = os.path.join(cls.dir, 'asked')
        cls.bosun = os.path.join(cls.dir, 'bosun')
        with open(cls.bosun, 'w') as f:
            f.write(STAND_IN)
        os.chmod(cls.bosun, 0o755)
        cls.srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.dir)

    def setUp(self):
        p = mock.patch.multiple(server, BOSUN=self.bosun, tsp=fake_tsp)
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {'BOSUN_TEST_ASKED': self.asked})
        e.start()
        self.addCleanup(e.stop)
        if os.path.exists(self.asked):
            os.remove(self.asked)

    def token(self, t):
        f = os.path.join(CONFIG, 'web.env')
        with open(f, 'w') as h:
            h.write(f'BOSUN_WEB_TOKEN={t}\n')
        self.addCleanup(os.remove, f)

    def post(self, path, auth=None):
        req = urllib.request.Request(f'http://127.0.0.1:{self.srv.server_address[1]}{path}', data=b'', method='POST',
                                     headers={'Authorization': auth} if auth else {})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                body = e.read()
                return e.code, json.loads(body) if body.startswith(b'{') else body.decode()

    def asked_(self):
        try:
            with open(self.asked) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def test_without_a_token_set_nothing_is_moved(self):
        code, a = self.post('/api/move/sessions/53/before/51', 'Bearer anything')
        self.assertEqual(code, 403)
        self.assertIn('BOSUN_WEB_TOKEN', a['error'])
        self.assertEqual(self.asked_(), [])

    def test_the_token_is_required(self):
        self.token('sekret')
        for auth in (None, 'Bearer wrong', 'sekret', 'Bearer sekret2'):
            self.assertEqual(self.post('/api/move/sessions/53/before/51', auth)[0], 401, auth)
        self.assertEqual(self.asked_(), [])

    def test_with_the_token_it_runs_bosun_move_by_name_saying_from_where(self):
        self.token('sekret')
        self.assertEqual(self.post('/api/move/sessions/53/before/51', 'Bearer sekret'),
                         (200, {'message': 'issue-15 moved before issue-13'}))
        self.assertEqual(self.post('/api/move/plans/4/after/5', 'Bearer sekret'),
                         (200, {'message': 'plan-21 moved after plan-22'}))
        self.assertEqual(self.asked_(), ['move issue-15 before issue-13 | the page at 127.0.0.1',
                                         'move plan-21 after plan-22 | the page at 127.0.0.1'])

    def test_only_a_waiting_job_among_the_waiting_jobs_of_its_queue(self):
        self.token('sekret')
        for path in ('/api/move/sessions/49/before/51',   # running
                     '/api/move/sessions/51/after/49',    # before or after a running one
                     '/api/move/builds/9/before/51',      # 51 is not in builds
                     '/api/move/sessions/51/before/9',    # nor 9 in sessions
                     '/api/move/sessions/51/before/51',   # itself
                     '/api/move/sessions/60/before/51',   # none
                     '/api/move/sessions/55/before/51',   # no name to move it by
                     '/api/move/sessions/56/before/51',   # its name is not one job's
                     '/api/move/sessions/51/before/57'):
            code, a = self.post(path, 'Bearer sekret')
            self.assertEqual(code, 409, path)
            self.assertTrue(a['error'], path)
        self.assertEqual(self.asked_(), [])

    def test_a_name_waiting_in_two_queues_is_refused(self):
        self.token('sekret')
        code, a = self.post('/api/move/sessions/51/after/52', 'Bearer sekret')   # issue-14 waits in builds too
        self.assertEqual(code, 409)
        self.assertIn('issue-14', a['error'])
        self.assertEqual(self.asked_(), [])

    def test_a_refusal_of_bosun_move_is_passed_on(self):
        self.token('sekret')
        with mock.patch.dict(QUEUES, sessions=QUEUES['sessions'].replace('[issue-14]', '[issue-99]')):
            code, a = self.post('/api/move/sessions/52/before/51', 'Bearer sekret')
        self.assertEqual(code, 409)
        self.assertIn('no waiting job issue-99', a['error'])

    def test_a_wrong_place_is_not_found(self):
        self.token('sekret')
        for path in ('/api/move/sessions/51/under/52', '/api/move/outside/1/before/2', '/api/move/sessions/51'):
            self.assertEqual(self.post(path, 'Bearer sekret')[0], 404, path)
        self.assertEqual(self.asked_(), [])


def read(name):
    with open(os.path.join(WEB, name), encoding='utf-8') as f:
        return f.read()


def function(js, name):
    m = re.search(r'^(?:async )?function %s\(.*?^\}' % re.escape(name), js, re.S | re.M)
    if m is None:
        raise AssertionError(f'app.js has no function {name}')
    return m.group(0)


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read('app.js')

    def test_a_build_that_waits_for_room_is_not_moved(self):
        # task-spooler has started it, so it is in no order any more: a place for a grip, as a build under a session has
        self.assertIn('x.j.waiting', function(self.js, 'rowGrip'))

    def test_a_waiting_row_has_a_grip_only_where_the_server_has_a_token(self):
        g = function(self.js, 'rowGrip')
        self.assertIn('data-row-grip', g)
        self.assertIn('state.stop', g)
        self.assertIn("x.where !== 'queued'", g)
        self.assertIn('rowGrip(x)', function(self.js, 'queuedCells'))
        self.assertNotIn('rowGrip', function(self.js, 'runningCells'))
        self.assertNotIn('rowGrip', function(self.js, 'historyCells'))

    def test_a_drop_posts_the_move_with_the_token(self):
        s = function(self.js, 'sendMove')
        self.assertIn("'/api/move/'", s)
        self.assertIn("await ask('POST', ", s)   # which sends the token as the Bearer (#168, test_access_page.py)

    def test_the_drag_follows_the_pointer_and_the_keys(self):
        for text in ("'pointerdown'", "'pointermove'", "'pointerup'", "'pointercancel'", 'e.altKey', "'ArrowUp'", "'ArrowDown'"):
            self.assertTrue(text in self.js, f'app.js has no {text}')

    def test_live_updates_hold_the_list_being_dragged(self):
        self.assertIn("held('rows')", function(self.js, 'drawTables'))
        self.assertIn("held('cards')", function(self.js, 'renderCharts'))


NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    """Where a drop lands, and which move it makes, run in node."""
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join(function(js, f) for f in ('landing', 'dropOf', 'stepOf', 'heldOrder'))

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_a_drop_lands_before_the_first_whose_middle_is_below_the_pointer(self):
        self.assertEqual(self.run_js('[landing([10, 30, 50], 5), landing([10, 30, 50], 29), landing([10, 30, 50], 31), '
                                     'landing([10, 30, 50], 99), landing([], 3)]'), [0, 1, 2, 3, 0])

    def test_where_it_lands_is_before_the_next_or_after_the_last(self):
        o = '["a", "b", "c", "d"]'
        self.assertEqual(self.run_js(f'dropOf({o}, "d", 1)'), {'where': 'before', 'other': 'b'})
        self.assertEqual(self.run_js(f'dropOf({o}, "a", 3)'), {'where': 'after', 'other': 'd'})
        self.assertEqual(self.run_js(f'dropOf({o}, "a", 2)'), {'where': 'before', 'other': 'd'})
        # where it was, no move
        self.assertIsNone(self.run_js(f'dropOf({o}, "b", 1)'))
        self.assertIsNone(self.run_js(f'dropOf({o}, "d", 3)'))
        self.assertIsNone(self.run_js(f'dropOf({o}, "x", 0)'))

    def test_a_key_moves_one_place(self):
        o = '["a", "b", "c"]'
        self.assertEqual(self.run_js(f'stepOf({o}, "b", true)'), {'where': 'before', 'other': 'a'})
        self.assertEqual(self.run_js(f'stepOf({o}, "b", false)'), {'where': 'after', 'other': 'c'})
        self.assertIsNone(self.run_js(f'stepOf({o}, "a", true)'))
        self.assertIsNone(self.run_js(f'stepOf({o}, "c", false)'))

    def test_the_order_held_after_a_drop(self):
        # the jobs of the queue moved take their new order in the places they had; the others stay where they are
        self.assertEqual(self.run_js('heldOrder(["s/1", "s/2", "s/3", "p/4"], ["s/3", "s/1", "s/2"])'),
                         ['s/3', 's/1', 's/2', 'p/4'])
        self.assertEqual(self.run_js('heldOrder(["s/1", "p/4", "s/2"], ["s/2", "s/9", "s/1"])'), ['s/2', 'p/4', 's/1'])


if __name__ == '__main__':
    unittest.main()
