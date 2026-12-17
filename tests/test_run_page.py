"""A job of bosun run (#128) on the page and before the watcher: a session row with its user, and no window. It runs in
its caller's terminal, so neither the page nor the watcher attaches to it, reads its pane, finds it stalled, reads a
report of it or closes a window of it. On the samples, with a running and a queued run job added to the sessions
queue; the watcher's task-spooler, tmux and gh are stand-ins that write what they were asked to a file."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import NO_PROC, NOW, REPO, SAMPLES, WEB, fake_tsp, on_samples, sample, server

RUNNING = ('52   running    /var/tmp/bosun/ts-out.EEEEEE                         [run:alice:ring-clear]'
           '/home/user/.local/bin/bosun run-hold --on nuc --pid 4242 --key 1796806800-4242')
QUEUED = ('53   queued     (file)                                       [run:bob:sleep]'
          '/home/user/.local/bin/bosun run-hold --on nuc --pid 4343 --key 1796806900-4343')
INFO_52 = ('Command: <the command>\nSlots required: 1\nEnqueue time: Wed Dec  9 09:30:00 2026\n'
           'Start time: Wed Dec  9 09:40:00 2026\nTime running: 1200.250000s\n')


def with_runs(queue, *args):
    if queue == 'sessions' and args == ('-l',):
        return sample('tsp', 'sessions-l.txt').rstrip('\n') + '\n' + RUNNING + '\n' + QUEUED + '\n'
    if queue == 'sessions' and args == ('-i', '52'):
        return INFO_52
    return fake_tsp(queue, *args)


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.root, 'run'))
        with open(os.path.join(cls.root, 'run', '1796806800-4242.json'), 'w') as f:
            json.dump({'id': 52, 'user': 'alice', 'pid': 4242, 'pgid': 4242, 'label': 'ring-clear', 'backend': 'nuc',
                       'cwd': '/home/alice/watchbill', 'command': ['wb', 'start', 'coder', 'ring-clear'],
                       'queued': NOW - 1800}, f)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root)

    def setUp(self):
        self.back = on_samples()
        server.tsp = with_runs
        self.saved_root = server.ROOT
        server.ROOT = self.root
        server.capture = server.capture_on = server.doing_now = self.no_window

    def tearDown(self):
        server.ROOT = self.saved_root
        self.back()
        for k in ('capture', 'capture_on', 'doing_now'):
            setattr(server, k, getattr(type(self), 'orig_' + k))

    def no_window(self, *a):
        raise AssertionError('a run job has no window to read')

    def test_a_running_run_is_a_session_row_with_its_user(self):
        server.doing_now = lambda jobs, now: ({}, [])   # the sessions' windows are asked; the run's is never looked for
        with mock.patch('time.time', return_value=NOW):
            s = server.collect()
        r = next(x for x in s['running'] if x['queue'] == 'sessions' and x['id'] == 52)
        self.assertEqual(r['label'], 'ring-clear · alice')
        self.assertEqual(r['caller'], {'user': 'alice', 'name': 'ring-clear'})
        self.assertIsNone(r['window'])
        self.assertEqual(r['state'], 'running')
        self.assertEqual(r['cmd'], 'wb start coder ring-clear')
        q = next(x for x in s['queued'] if x['queue'] == 'sessions' and x['id'] == 53)
        self.assertEqual((q['label'], q['caller']), ('sleep · bob', {'user': 'bob', 'name': 'sleep'}))
        self.assertFalse([w for w in s['waits_for_you'] if w['id'] in (52, 53)])

    def test_its_detail_and_its_log_ask_no_window_and_no_report(self):
        with mock.patch('time.time', return_value=NOW):
            d = server.detail('sessions', 52)
            lg = server.job_log('sessions', 52)
        self.assertEqual((d['label'], d['caller'], d['window'], d.get('window_open'), d.get('attach'), d['report']),
                         ('ring-clear · alice', {'user': 'alice', 'name': 'ring-clear'}, None, None, None, None))
        self.assertEqual(d['cmd'], 'wb start coder ring-clear')
        self.assertEqual((lg['source'], lg['lines']), (None, []))


Page.orig_capture, Page.orig_capture_on, Page.orig_doing_now = server.capture, server.capture_on, server.doing_now


WATCH_TSP = '''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock)
case $1 in
  -l) if [ "$q" = sessions ]; then cat "$BOSUN_ROOT/sessions-l.txt"
      else echo 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]'; fi ;;
  -i) [ "$q $2" = "sessions 52" ] && cat "$BOSUN_ROOT/sessions-i-52.txt" ;;
  -S) [ $# = 1 ] && echo 2 ;;
  *) echo "tsp $q $*" >> "$BOSUN_ROOT/acts" ;;
esac
'''


class Watcher(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        b = os.path.join(self.dir, 'bin')
        os.makedirs(b)
        fakes = {'tsp': WATCH_TSP, 'tmux': '#!/bin/sh\necho "tmux $*" >> "$BOSUN_ROOT/acts"\necho "a window"\n',
                 'gh': '#!/bin/sh\nexit 0\n', 'hostname': '#!/bin/sh\necho nuc\n', 'git': '#!/bin/sh\nexit 1\n'}
        for name, text in fakes.items():
            with open(os.path.join(b, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(b, name), 0o755)
        self.root = os.path.join(self.dir, 'root')
        shutil.copytree(os.path.join(SAMPLES, 'watch'), os.path.join(self.root, 'watch'))
        with open(os.path.join(self.root, 'watch', 'since'), 'w') as f:
            f.write('2026-12-09T08:00:00+00:00\n')
        with open(os.path.join(self.root, 'sessions-l.txt'), 'w') as f:
            f.write('ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/2]\n' + RUNNING + '\n')
        with open(os.path.join(self.root, 'sessions-i-52.txt'), 'w') as f:
            f.write(INFO_52)
        # a report under the run's name, and a stall's hash an hour old: neither is read for a run
        os.makedirs(os.path.join(self.root, 'r'))
        with open(os.path.join(self.root, 'r', 'ring-clear-report.md'), 'w') as f:
            f.write('# Report\n')
        self.config = os.path.join(self.root, 'config')
        os.makedirs(self.config)
        self.env = {'PATH': b + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': self.root, 'TZ': 'UTC',
                    'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_REPO': 'example/repo', 'BOSUN_BOT': 'the-bot',
                    'BOSUN_CONFIG': self.config, 'BOSUN_ROOT': self.root, 'BOSUN_PROC': NO_PROC,
                    'BOSUN_CHECKOUT': os.path.join(self.root, 'checkout'), 'BOSUN_REPORTS': os.path.join(self.root, 'r'),
                    'BOSUN_STALL': '0'}

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_the_watcher_leaves_a_run_alone(self):
        for _ in range(2):   # the second pass would find a stall
            r = subprocess.run([os.path.join(REPO, 'bosun'), 'watch'], env=self.env, capture_output=True, text=True,
                               timeout=60)
        try:
            with open(os.path.join(self.root, 'acts')) as f:
                acts = f.read().splitlines()
        except OSError:
            acts = []
        self.assertFalse([a for a in acts if 'run:' in a or 'ring-clear' in a], acts)
        self.assertFalse([f for f in os.listdir(os.path.join(self.root, 'watch')) if 'run:' in f or 'ring-clear' in f])
        with open(os.path.join(self.root, 'watch', 'watch.log')) as f:
            self.assertNotIn('ring-clear', f.read(), r.stderr)


if __name__ == '__main__':
    unittest.main()
