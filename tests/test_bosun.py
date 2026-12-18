"""bosun itself, the shell, on the samples: its reading of tsp -l and tsp -i, its filters, and the ETA column it asks of
eta.py, at a fixed now. task-spooler, tmux and date are stand-ins that read the samples; nothing real is asked."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import helpers
from helpers import NO_PROC, NOW, REPO, SAMPLES, WEB

FAKES = {
    'tsp': '''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock); s=$BOSUN_TEST_SAMPLES/tsp
case $1 in
  -l) [ -n "${BOSUN_TEST_TSP_DOWN:-}" ] && exit 1; cat "$s/$q-l.txt" ;;
  -i) cat "$s/$q-i-$2.txt" 2>/dev/null ;;
  -S) [ $# = 1 ] && cat "$s/$q-S.txt" ;;
  -L) shift 2; printf '%s\n' "$@" > "$BOSUN_ROOT/queued"; echo 9 ;;
  -p) if [ -n "${BOSUN_TEST_PIDS:-}" ]; then sed -n "s/^$q $2 //p" "$BOSUN_TEST_PIDS"
      else [ "$2" = 7 ] && echo "${BOSUN_TEST_PID:-0}" || echo 1; fi ;;
  -w|-C) ;;
  *) echo "the stand-in tsp is not asked $*" >&2; exit 1 ;;
esac
''',
    'date': '''#!/bin/sh
[ "$*" = +%s ] && { echo "$BOSUN_TEST_NOW"; exit 0; }
exec /usr/bin/date "$@"
''',
    'tmux': '#!/bin/sh\n[ "$1" = list-panes ] && [ -n "${BOSUN_TEST_PANES:-}" ] && exec cat "$BOSUN_TEST_PANES"\nexit 1\n',
    'gh': '#!/bin/sh\nexit 1\n',
    'systemd-run': '#!/bin/sh\nexit "${BOSUN_TEST_NO_SCOPE:-0}"\n',
}

BOSUN = os.path.join(REPO, 'bosun')
HEAD = 'QUEUE    ID   STATE      LABEL                    TIME    ETA'
S49 = 'sessions 49   running    issue-11                 1h00m   ~10:30'
S50 = 'sessions 50   running    issue-12                 3h00m   over its median'
S51 = 'sessions 51   queued     issue-13                         ~10:00 → ~11:00'
H14 = 'held          waits      issue-14                         after #13 ~11:00 → ~12:00'
H15 = 'held          waits      issue-15                         after #99'
S48 = 'sessions 48   failed(1)  issue-10                 0h30m   '
S47 = 'sessions 47   done       issue-9                  0h04m   '
B7 = 'builds   7    running    issue-11/suite           0h15m   '
B6 = 'builds   6    exit 2     issue-9/check            0h01m   '
P3 = 'plans    3    running    plan-20                  0h39m   '


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        bin_ = os.path.join(cls.dir, 'bin')
        os.makedirs(bin_)
        for name, text in FAKES.items():
            with open(os.path.join(bin_, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(bin_, name), 0o755)
        shutil.copytree(os.path.join(SAMPLES, 'watch'), os.path.join(cls.dir, 'root', 'watch'))
        cls.env = {'PATH': bin_ + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': cls.dir, 'TZ': 'UTC',
                   'LC_ALL': 'C', 'BOSUN_ROOT': os.path.join(cls.dir, 'root'), 'BOSUN_WEB_DIR': WEB,
                   'BOSUN_TEST_SAMPLES': SAMPLES, 'BOSUN_TEST_NOW': str(NOW), 'BOSUN_CONFIG': os.path.join(cls.dir, 'config'),
                   'BOSUN_PROC': NO_PROC}
        os.makedirs(os.path.join(cls.dir, 'config'))
        helpers.opened(cls.env)   # the samples' records and log read into its database (#187), which says so once

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def bosun(self, *args, env=None):
        r = subprocess.run([os.path.join(REPO, 'bosun'), *args], env={**self.env, **(env or {})}, capture_output=True,
                           text=True, timeout=60)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        return [line.rstrip() for line in r.stdout.splitlines()]



class Bosun(Base):
    def test_sessions(self):
        self.assertEqual(self.bosun('sessions'), [HEAD, S49, S50, S51, H14, H15, '', 'windows:'])

    def test_verbose_gives_the_commands_and_the_medians(self):
        self.assertEqual(self.bosun('-v', 'sessions', 'running'), [
            HEAD, S49, '         /home/user/.local/bin/bosun run-session issue-11 /var/tmp/wb-11-brief.md',
            S50, '         /home/user/.local/bin/bosun run-session issue-12 /var/tmp/wb-12-brief.md', '',
            'medians: feature 1h30m (3), defect 1h00m (2), all 1h00m (5 sessions)',
            'The ETA leaves out the time a person takes to answer or merge.'])

    def test_the_sizes_are_bosuns(self):
        self.assertEqual(self.bosun('-v', 'sessions', 'running', env={'BOSUN_SIZES': 'defect feature'}), [
            HEAD, S49[:57] + ' over its median',
            '         /home/user/.local/bin/bosun run-session issue-11 /var/tmp/wb-11-brief.md',
            S50, '         /home/user/.local/bin/bosun run-session issue-12 /var/tmp/wb-12-brief.md', '',
            'medians: defect 0h40m (3), feature 1h00m (2), all 1h00m (5 sessions)',
            'The ETA leaves out the time a person takes to answer or merge.'])

    def test_every_queue(self):
        self.assertEqual(self.bosun(), [HEAD, B7.rstrip(), S49, S50, S51, P3.rstrip(), H14, H15, '',
                                         'host up since 2026-12-08 03:20', '', 'windows:'])   # #151

    def test_filters(self):
        self.assertEqual(self.bosun('done'), [HEAD, B6.rstrip(), 'builds   5    exit 0     tidy                     0h00m',
                                            S48.rstrip(), S47.rstrip()])
        self.assertEqual(self.bosun('queued'), [HEAD, S51, H14, H15])
        self.assertEqual(self.bosun('issue-11'), [HEAD, B7.rstrip(), S49])
        self.assertEqual(self.bosun('builds', 'running'), [HEAD, B7.rstrip()])



class Resources(Base):
    """A build's cap, the slots the watcher sets, and the status line that keeps Claude's usage."""

    def run_bosun(self, *args, env=None, stdin=None):
        return subprocess.run([os.path.join(REPO, 'bosun'), *args], env={**self.env, **(env or {})}, capture_output=True,
                              text=True, timeout=60, input=stdin)

    def settings(self, text):
        with open(os.path.join(self.env['BOSUN_CONFIG'], 'resources'), 'w') as f:
            f.write(text)

    def queued(self, *command, env=None):
        r = self.run_bosun('build', 'suite', *command, env=env)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '9\n', ''))
        with open(os.path.join(self.env['BOSUN_ROOT'], 'queued')) as f:
            return f.read().splitlines()

    def test_a_build_is_capped_at_its_need(self):
        self.settings('builds_memory_gb=5\n')
        self.assertEqual(self.queued('sh', '-c', 'make check'),
                         [BOSUN, 'run-build', 'systemd-run', '--user', '--scope', '-q', '-p', 'MemoryMax=5G', '-p', 'MemorySwapMax=0', '--',
                          'sh', '-c', 'make check'])

    def test_a_build_with_a_cap_of_its_own_is_not_wrapped_twice(self):
        self.settings('')
        own = 'cd /x && systemd-run --user --scope -p MemoryMax=4G -p MemorySwapMax=0 cargo test'
        self.assertEqual(self.queued('sh', '-c', own), [BOSUN, 'run-build', 'sh', '-c', own])
        self.assertEqual(self.queued('podman', 'run', '--memory=2g', 'img'),
                         [BOSUN, 'run-build', 'podman', 'run', '--memory=2g', 'img'])

    def test_without_user_systemd_a_build_runs_as_it_is(self):
        self.assertEqual(self.queued('make', env={'BOSUN_TEST_NO_SCOPE': '1'}), [BOSUN, 'run-build', 'make'])

    def test_the_watcher_sets_the_slots(self):
        self.settings('builds_slots=3\nsessions_slots=2\nplans_slots=1\n')
        r = self.run_bosun('watch', '-n')
        self.assertEqual(r.stdout.splitlines(), ['would: builds: 3 slots (were 2)'])

    def watch_files(self):
        w = os.path.join(self.env['BOSUN_ROOT'], 'watch')
        out = {}
        for d, _, fs in os.walk(w):
            for f in fs:
                p = os.path.join(d, f)
                with open(p, 'rb') as h:
                    out[os.path.relpath(p, w)] = (h.read(), os.stat(p).st_mtime_ns)
        return out

    def test_a_dry_watch_writes_nothing_in_the_watchers_folder(self):
        gh = os.path.join(self.dir, 'gh-answers')
        os.makedirs(gh, exist_ok=True)
        with open(os.path.join(gh, 'gh'), 'w') as f:
            f.write('#!/bin/sh\ncase "$1 $2" in "pr list") printf \'99\\tissue-99-new\\tabc\\tOPEN\\t\\t\\n\' ;; esac\nexit 0\n')
        os.chmod(os.path.join(gh, 'gh'), 0o755)
        before = self.watch_files()
        self.run_bosun('watch', '-n', env={'PATH': gh + ':' + self.env['PATH']})
        self.assertEqual(self.watch_files(), before)

    def test_a_failed_read_of_the_pull_requests_keeps_the_last_list(self):
        root = os.path.join(self.dir, 'root-failed-read')   # a copy: a real pass writes its log
        shutil.copytree(self.env['BOSUN_ROOT'], root)
        self.addCleanup(shutil.rmtree, root)
        p = os.path.join(root, 'watch', 'prs.tsv')
        with open(p) as f:
            before = f.read()
        self.assertNotEqual(before, '')
        self.run_bosun('watch', env={'BOSUN_ROOT': root})   # the stand-in gh fails every call
        with open(p) as f:
            self.assertEqual(f.read(), before)

    def test_the_status_line_keeps_the_plans_usage(self):
        line = json.dumps({'session_id': 'a1b2', 'cwd': '/home/user', 'transcript_path': '/home/user/t.jsonl',
                           'rate_limits': {'five_hour': {'used_percentage': 35, 'resets_at': NOW + 1200},
                                           'seven_day': {'used_percentage': 46, 'resets_at': NOW + 360000}}})
        r = self.run_bosun('statusline', stdin=line)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'Claude 5h 35% · 7d 46%\n', ''))
        with open(os.path.join(self.env['BOSUN_ROOT'], 'claude-limits.json')) as f:
            kept = json.load(f)
        self.assertEqual(sorted(kept), ['five_hour', 'seven_day', 't'])
        self.assertEqual(kept['five_hour'], {'used_percentage': 35, 'resets_at': NOW + 1200})


class Logs(Base):
    """Every build keeps its own log (#59): its output as it runs, and a file its command wrote, copied at its end; the
    log goes when task-spooler forgets the job."""

    def logs(self):
        return os.path.join(self.env['BOSUN_ROOT'], 'logs')

    def run_build(self, command, env=None):
        # the job as task-spooler runs it: build 7 of the stand-in, whose pid is the job's
        return subprocess.run(['sh', '-c', 'BOSUN_TEST_PID=$$; export BOSUN_TEST_PID; exec "$0" run-build "$@"', BOSUN, *command],
                              env={**self.env, **(env or {})}, capture_output=True, text=True, timeout=60)

    def read(self, name):
        """The log of a build that ended, in the database (#187)."""
        return helpers.build_log(helpers.db_of(self.env['BOSUN_ROOT']), int(name[1:-4]))

    def test_a_build_keeps_its_output_in_its_own_log_and_ends_as_its_command(self):
        r = self.run_build(['sh', '-c', 'echo out; echo err >&2; exit 3'])
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, 'out\nerr\n', ''))
        self.assertEqual(self.read('b7.log'), 'out\nerr\n')
        self.assertEqual(sorted(os.listdir(self.logs())), [])   # nothing is left: the log is in the database (#187)

    def test_its_processes_have_its_name_in_their_environment(self):
        # so that the page finds those of a container, which podman starts beside the command (#159, load.py)
        r = self.run_build(['sh', '-c', 'echo "$BOSUN_JOB"'], env={'BOSUN_JOB': 's12'})   # queued from a bosun run
        self.assertEqual(r.stdout, 'b7\n')

    def test_a_file_its_command_wrote_is_copied_into_the_log_at_its_end(self):
        f = os.path.join(self.dir, 'wb-11-test.txt')
        r = self.run_build(['sh', '-c', f'echo before; echo inside > {f} 2>&1'])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.read('b7.log'), f'before\nbosun: the output the command wrote to {f}:\ninside\n')
        # a file the command did not write this time is not copied
        r = self.run_build(['sh', '-c', f'true || echo x > {f}; echo again'])
        self.assertEqual(self.read('b7.log'), 'again\n')

    def test_out_reads_the_builds_own_log(self):
        helpers.opened(self.env)   # a file of a build, as one that runs has it
        os.makedirs(self.logs(), exist_ok=True)
        with open(os.path.join(self.logs(), 'b6.log'), 'w') as f:
            f.write(''.join(f'line {i}\n' for i in range(1, 41)))
        self.assertEqual(self.bosun('out', 'b6'), [f'line {i}' for i in range(11, 41)])

    def test_buildwait_says_where_the_log_is(self):
        r = subprocess.run([BOSUN, 'buildwait', 'suite', 'true'], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', 'bosun: build b9; its log: bosun out b9\n'))

    def test_the_log_goes_with_its_job(self):
        helpers.opened(self.env)   # what was in files before #187 is read in already: these are left over since
        os.makedirs(self.logs(), exist_ok=True)
        for n in ('b5.log', 'b6.log', 'b7.log', 'b99.log', 'notes.txt'):
            open(os.path.join(self.logs(), n), 'w').close()
        # a queue that does not answer removes nothing
        subprocess.run([BOSUN, 'watch'], env={**self.env, 'BOSUN_TEST_TSP_DOWN': '1'}, capture_output=True, timeout=60)
        self.assertIn('b99.log', os.listdir(self.logs()))
        subprocess.run([BOSUN, 'watch'], env=self.env, capture_output=True, timeout=60)
        self.assertEqual(sorted(os.listdir(self.logs())), ['b5.log', 'b6.log', 'b7.log', 'notes.txt'])


if __name__ == '__main__':
    unittest.main()
