"""bosun and the trackers (#132): the watcher queues from each tracker in ~/.config/bosun/trackers, with its own brief,
bot, label, needs and command (the command its sessions run, #143: Bosun supplies none, and a tracker without one queues
nothing); bosun enqueue takes <n>, <name>#<n> or <owner/name>#<n>; bosun session refuses a name that is
queued or running, so an issue never has two sessions (#798 was queued twice on 2026-12-13); bosun stop and the
watcher's comments go to the issue's own tracker; bosun tracker lists, adds, sets and removes them. task-spooler,
tmux and gh are stand-ins: tsp keeps its queue in a file of the test's own, gh answers from files and writes what it was
asked; nothing real is asked."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from helpers import NO_PROC, REPO, WEB

BOSUN = os.path.join(REPO, 'bosun')
HEAD = 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]\n'
FAKES = {
    # tsp: -l lists $BOSUN_ROOT/tsp/<queue>-l.txt; -L <label> <command> appends a queued job to it and says its id; -r fails where $BOSUN_ROOT/tsp-r-fails is there
    'tsp': '''#!/bin/sh
q=$(basename "$TS_SOCKET" .sock); s=$BOSUN_ROOT/tsp; mkdir -p "$s"
case $1 in
  -l) cat "$s/$q-l.txt" 2>/dev/null || printf '%s\\n' 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]' ;;
  -i) cat "$s/$q-i-$2.txt" 2>/dev/null ;;
  -S) [ $# = 1 ] && echo 2 ;;
  -L) echo "tsp $q $*" >> "$BOSUN_ROOT/acts"
      { printf '%s' "$q"; for a in "$@"; do printf '\037%s' "$a"; done; echo; } >> "$BOSUN_ROOT/queued-words"
      [ -f "$s/$q-l.txt" ] || printf '%s\\n' 'ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]' > "$s/$q-l.txt"
      id=$(($(cat "$s/next" 2>/dev/null || echo 0) + 1)); echo "$id" > "$s/next"
      l=$2; shift 2
      printf '%s   queued     (file)                                       [%s]%s\\n' "$id" "$l" "$*" >> "$s/$q-l.txt"
      echo "$id" ;;
  -r) echo "tsp $q $*" >> "$BOSUN_ROOT/acts"; [ ! -e "$BOSUN_ROOT/tsp-r-fails" ] ;;
  *) echo "tsp $q $*" >> "$BOSUN_ROOT/acts" ;;
esac
''',
    'tmux': '#!/bin/sh\necho "tmux $*" >> "$BOSUN_ROOT/acts"\n'
            'case $1 in capture-pane) echo "a window" ;; list-windows) cat "$BOSUN_ROOT/windows" 2>/dev/null ;; esac\n',
    'hostname': '#!/bin/sh\necho buildhost\n',
    'git': '#!/bin/sh\nexit 1\n',
    # gh: the issues assigned to a bot in a repository from gh/assigned-<owner>_<name>, the reviews requested from
    # gh/reviews-<owner>_<name>, an issue's state from gh/state-<owner>_<name>-<n> (else open and the bot's)
    'gh': '''#!/bin/sh
echo "gh $*" >> "$BOSUN_ROOT/gh-asked"
d=$BOSUN_ROOT/gh; r=""; prev=""
for a; do [ "$prev" = -R ] && r=$a; prev=$a; done
f=$(printf '%s' "$r" | tr / _)
case "$1 $2" in
  "auth token") echo "token-of-$4" ;;
  "issue list") case "$*" in *--assignee*) cat "$d/assigned-$f" 2>/dev/null ;; esac ;;
  "issue view") case "$*" in *state,assignees*) cat "$d/state-$f-$3" 2>/dev/null || echo "OPEN the-bot" ;;
                  *) echo the-bot ;; esac ;;
  "pr list") case "$*" in *review-requested*) cat "$d/reviews-$f" 2>/dev/null ;;
                *isDraft*) cat "$d/conflicting-$f" 2>/dev/null ;; esac ;;
  "api repos/"*"/events"*) echo 2026-12-13T10:00:00Z ;;
esac
exit 0
''',
}
INFO = 'Command: <the command>\nSlots required: 1\nEnqueue time: Wed Dec  9 08:50:00 2026\n' \
       'Start time: Wed Dec  9 09:00:00 2026\nTime running: 3600.250000s\n'
TRACKERS = ('watchbill.tracker=example/watchbill\nwatchbill.label=issue\nwatchbill.brief=enqueue.md\n'
            'watchbill.command=agent-w {brief} {n}\n'
            'bosun.tracker=example/bosun\nbosun.command=agent-b {brief}\n'
            'watchbill-vscode.tracker=example/watchbill-vscode\nwatchbill-vscode.needs=podman\n'
            'watchbill-vscode.command=agent-v {brief} {repo}\n')


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.bin = os.path.join(cls.dir, 'bin')
        os.makedirs(cls.bin)
        for name, text in FAKES.items():
            with open(os.path.join(cls.bin, name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(cls.bin, name), 0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def setUp(self):
        self.root = tempfile.mkdtemp(dir=self.dir)
        self.config = os.path.join(self.root, 'config')
        self.reports = os.path.join(self.root, 'reports')
        for d in (self.config, self.reports, os.path.join(self.root, 'watch'), os.path.join(self.root, 'gh')):
            os.makedirs(d)
        # the watcher has run before: it lists no merged piece's leftovers on this pass
        self.write(os.path.join(self.root, 'watch', 'since'), '2026-12-09T08:00:00+00:00\n')
        self.env = {'PATH': self.bin + ':' + os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': self.root, 'TZ': 'UTC',
                    'LC_ALL': 'C', 'BOSUN_WEB_DIR': WEB, 'BOSUN_BOT': 'the-bot', 'BOSUN_CONFIG': self.config,
                    'BOSUN_ROOT': self.root, 'BOSUN_REPORTS': self.reports, 'BOSUN_PROC': NO_PROC,
                    'BOSUN_CHECKOUT': os.path.join(self.root, 'no-checkout')}
        self.write(os.path.join(self.config, 'trackers'), TRACKERS)
        self.write(os.path.join(self.config, 'enqueue.md'), 'Run issue {n} of {repo}.\n')
        self.write(os.path.join(self.config, 'briefs', 'bosun.md'), 'Bosun: take #{n} of {repo}.\n')
        self.write(os.path.join(self.config, 'briefs', 'watchbill-vscode.md'), 'The extension: #{n} of {repo}.\n')

    @staticmethod
    def write(p, text):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w') as f:
            f.write(text)

    def read(self, *p):
        with open(os.path.join(*p)) as f:
            return f.read()

    def bosun(self, *args, env=None):
        return subprocess.run([BOSUN, *args], env={**self.env, **(env or {})}, capture_output=True, text=True,
                              timeout=60)

    def assigned(self, repo, *ns):
        self.write(os.path.join(self.root, 'gh', 'assigned-' + repo.replace('/', '_')), ''.join(f'{n}\n' for n in ns))

    def lines(self, name):
        try:
            return self.read(self.root, name).splitlines()
        except OSError:
            return []

    def queued(self):
        """The sessions queued, as tsp -L was asked: label, then the command's words, each word as it was given (#145 f4)."""
        return [a.split('\x1f')[2:] for a in self.lines('queued-words') if a.startswith('sessions\x1f-L\x1f')]

    def asked(self, word):
        return [a for a in self.lines('gh-asked') if word in a]

    def logged(self):
        return [ln.split(' ', 1)[1] for ln in self.lines('watch/watch.log') if re.match(r'^\d{4}-\d\d-\d\dT', ln)]

    def running(self, *labels):
        """Sessions s60, s61, ... running with these labels."""
        lines = [HEAD.rstrip('\n')]
        for i, label in enumerate(labels):
            lines.append(f'{60 + i}   running    /var/tmp/bosun/ts-out.A{i}                         '
                         f'[{label}]/home/user/.local/bin/bosun run-session {label} /var/tmp/{label}-brief.md')
            self.write(os.path.join(self.root, 'tsp', f'sessions-i-{60 + i}.txt'), INFO)
        self.write(os.path.join(self.root, 'tsp', 'sessions-l.txt'), '\n'.join(lines) + '\n')


class Watcher(Base):
    def test_an_issue_of_each_tracker_assigned_to_the_bot_is_queued_with_its_own_brief(self):
        self.assigned('example/bosun', 12)
        self.assigned('example/watchbill-vscode', 3)
        self.assigned('example/watchbill', 5)
        r = self.bosun('watch')
        self.assertEqual(r.returncode, 0, r.stderr)
        b, v, w = (os.path.join(self.reports, f) for f in ('bosun-12-brief.md', 'watchbill-vscode-3-brief.md',
                                                            'wb-5-brief.md'))
        self.assertEqual(sorted(self.queued()), sorted([
            ['issue-5', BOSUN, 'run-session', 'issue-5', '--', 'sh', '-c', f'agent-w {w} 5'],
            ['bosun-12', BOSUN, 'run-session', 'bosun-12', '--', 'sh', '-c', f'agent-b {b}'],
            ['watchbill-vscode-3', BOSUN, 'run-session', '--needs', 'podman', 'watchbill-vscode-3', '--', 'sh', '-c',
             f'agent-v {v} example/watchbill-vscode']]))
        self.assertEqual(self.read(b), 'Bosun: take #12 of example/bosun.\n')
        self.assertEqual(self.read(v), 'The extension: #3 of example/watchbill-vscode.\n')
        self.assertEqual(self.read(w), 'Run issue 5 of example/watchbill.\n')
        log = self.logged()
        for line in ('example/bosun#12: assigned to the-bot; queued bosun-12',
                     'example/watchbill-vscode#3: assigned to the-bot; queued watchbill-vscode-3',
                     'example/watchbill#5: assigned to the-bot; queued issue-5'):
            self.assertIn(line, log)
        # [enqueued] said on each issue, in its own repository, as the bot
        said = self.asked('issue comment')
        self.assertIn('gh issue comment 12 -R example/bosun --body [enqueued] bosun-12 is queued on buildhost as '
                      'session s' + str(next(i for i, q in enumerate(self.queued(), 1) if q[0] == 'bosun-12')) +
                      '. Where it stands in the queue: `bosun bosun-12`.', said)
        self.assertTrue(any(a.startswith('gh issue comment 3 -R example/watchbill-vscode') for a in said), said)

    def test_a_second_pass_queues_nothing_again(self):
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.bosun('watch')
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12'])

    def test_a_tracker_with_issues_off_is_not_read_for_them(self):
        with open(os.path.join(self.config, 'trackers'), 'a') as f:
            f.write('bosun.issues=off\nbosun.reviews=off\n')
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.asked('-R example/bosun'), [])

    def test_a_tracker_whose_brief_is_missing_is_not_queued_from_and_said_once(self):
        os.remove(os.path.join(self.config, 'briefs', 'bosun.md'))
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.bosun('watch')
        p = os.path.join(self.config, 'briefs', 'bosun.md')
        self.assertEqual(self.queued(), [])
        self.assertEqual([x for x in self.logged() if 'brief' in x],
                         [f'tracker bosun: its brief {p} is not there; nothing is queued from example/bosun'])

    def test_a_tracker_with_no_command_is_not_queued_from_and_said_once(self):
        self.write(os.path.join(self.config, 'trackers'), TRACKERS.replace('bosun.command=agent-b {brief}\n', ''))
        self.assigned('example/bosun', 12)
        self.write(os.path.join(self.root, 'gh', 'reviews-example_bosun'), '41 issue-13-some-words\n')
        self.bosun('watch')
        self.bosun('watch')
        self.assertEqual(self.queued(), [])
        self.assertEqual([x for x in self.logged() if 'command' in x],
                         ['tracker bosun: it has no command; nothing is queued from example/bosun '
                          '(bosun tracker set bosun command=...)'])

    def test_a_tracker_whose_brief_is_missing_still_tells_its_running_session_of_its_draft(self):
        self.bosun('enqueue', 'bosun#12')
        os.remove(os.path.join(self.config, 'briefs', 'bosun.md'))
        self.running('bosun-12')
        self.write(os.path.join(self.root, 'windows'), 'bosun-12\n')
        self.write(os.path.join(self.root, 'gh', 'conflicting-example_bosun'), f'41 issue-12-x {"a" * 40} true\n'
                                                                               f'42 issue-13-y {"b" * 40} false\n')
        self.bosun('watch')
        self.assertIn('example/bosun PR #41: no longer merges with main; told bosun-12', self.logged())
        self.assertFalse([x for x in self.logged() if 'PR #42' in x])
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12'])

    def test_a_tracker_left_out_of_the_file_is_said_once(self):
        with open(os.path.join(self.config, 'trackers'), 'a') as f:
            f.write('bosun.issues=maybe\n')
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.bosun('watch')
        self.assertEqual(self.queued(), [])
        self.assertEqual([x for x in self.logged() if 'left out' in x],
                         ['tracker bosun is left out: line 10: issues: on or off, not maybe'])   # the commands' 3 lines

    def test_a_review_requested_from_the_bot_queues_the_trackers_session(self):
        self.write(os.path.join(self.root, 'gh', 'reviews-example_bosun'), '41 issue-12-some-words\n')
        self.bosun('watch')
        self.assertEqual([q[0] for q in self.queued()], ['bosun-12'])
        self.assertIn('example/bosun PR #41: review requested from the-bot; queued bosun-12', self.logged())
        # the request is taken off once its session has started, not when it is queued (#151; test_boot.py)
        self.assertNotIn('gh api -X DELETE repos/example/bosun/pulls/41/requested_reviewers -f reviewers[]=the-bot',
                         self.lines('gh-asked'))
        self.running('bosun-12')
        self.bosun('watch')
        self.assertIn('gh api -X DELETE repos/example/bosun/pulls/41/requested_reviewers -f reviewers[]=the-bot',
                      self.lines('gh-asked'))

    def test_the_reviews_of_each_repository_its_work_is_built_in_are_read(self):
        with open(os.path.join(self.config, 'trackers'), 'a') as f:
            f.write('watchbill-vscode.builds_in=example/watchbill-vscode,example/vsc-lib\nwatchbill-vscode.bot=vsc-bot\n')
        self.write(os.path.join(self.root, 'gh', 'reviews-example_vsc-lib'), '7 issue-3-x\n')
        self.bosun('watch')
        self.assertEqual([q[0] for q in self.queued()], ['watchbill-vscode-3'])
        self.assertTrue(self.asked('pr list -R example/vsc-lib --search review-requested:vsc-bot is:open'))

    def test_a_queued_session_of_a_closed_issue_leaves_the_queue_with_a_word_on_its_own_tracker(self):
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.write(os.path.join(self.root, 'gh', 'state-example_bosun-12'), 'CLOSED the-bot\n')
        self.assigned('example/bosun')
        self.bosun('watch')
        self.assertIn('tsp sessions -r 1', self.lines('acts'))
        self.assertIn('bosun-12: taken out of the queue (s1): example/bosun#12 is closed', self.logged())
        self.assertIn('gh issue comment 12 -R example/bosun --body [dequeued] bosun-12 was taken out of the queue on '
                      'buildhost, session s1: example/bosun#12 is closed.', self.lines('gh-asked'))

    def test_a_session_a_person_named_by_hand_is_never_taken_out_nor_commented_on(self):
        # bosun-89 is a name a person chose; bosun#89 is not assigned to the bot and is closed
        self.bosun('session', 'bosun-89', '--', 'echo', 'hi')
        self.write(os.path.join(self.root, 'gh', 'state-example_bosun-89'), 'CLOSED\n')
        self.bosun('watch')
        self.assertNotIn('tsp sessions -r 1', self.lines('acts'))
        self.assertEqual(self.asked('-R example/bosun --body'), [])

    def test_a_running_session_of_a_tracker_says_started_on_its_own_issue(self):
        self.assigned('example/bosun', 12)
        self.bosun('watch')
        self.running('bosun-12')
        self.bosun('watch')
        self.assertIn('bosun-12: started as s60; said [started] on example/bosun#12', self.logged())
        self.assertTrue([a for a in self.asked('issue comment 12 -R example/bosun --body [started] bosun-12 has a slot')])


class OneSessionAnIssue(Base):
    def test_798_queued_by_hand_then_assigned_is_not_queued_again(self):
        r = self.bosun('session', 'issue-798', '--', 'my-agent', os.path.join(self.reports, 'mine.md'))
        self.assertEqual((r.returncode, r.stdout), (0, '1\n'), r.stderr)
        self.assigned('example/watchbill', 798)
        self.bosun('watch')
        self.assertEqual([q[0] for q in self.queued()], ['issue-798'])

    def test_798_assigned_and_queued_then_by_hand_is_refused_naming_the_job(self):
        self.assigned('example/watchbill', 798)
        self.bosun('watch')
        r = self.bosun('session', 'issue-798', '--', 'my-agent', os.path.join(self.reports, 'mine.md'))
        self.assertEqual((r.returncode, r.stderr), (1, 'bosun session: issue-798 is already queued as s1\n'))
        self.assertEqual([q[0] for q in self.queued()], ['issue-798'])

    def test_a_session_running_is_refused_too(self):
        self.running('bosun-12')
        r = self.bosun('session', 'bosun-12', '--', 'echo', 'hi')
        self.assertEqual((r.returncode, r.stderr), (1, 'bosun session: bosun-12 is already running as s60\n'))

    def test_enqueue_of_a_session_queued_is_refused(self):
        self.bosun('session', 'bosun-12', '--', 'echo', 'hi')
        r = self.bosun('enqueue', 'bosun#12')
        self.assertEqual((r.returncode, r.stderr), (1, 'bosun enqueue: bosun-12 is already queued as s1\n'))


class Enqueue(Base):
    def test_an_issue_by_number_by_name_or_by_repository(self):
        for word, label in (('5', 'issue-5'), ('bosun#12', 'bosun-12'), ('example/watchbill-vscode#3', 'watchbill-vscode-3')):
            r = self.bosun('enqueue', word)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.queued()[-1][0], label)

    def test_enqueue_n_shows_the_trackers_brief(self):
        r = self.bosun('enqueue', '-n', 'bosun#12')
        self.assertEqual((r.returncode, r.stdout), (0, 'Bosun: take #12 of example/bosun.\n'))
        self.assertEqual(self.queued(), [])

    def test_the_session_runs_the_trackers_command_with_the_brief_written_for_the_issue(self):
        r = self.bosun('enqueue', 'bosun#12')
        self.assertEqual(r.returncode, 0, r.stderr)
        b = os.path.join(self.reports, 'bosun-12-brief.md')
        self.assertEqual(self.queued(), [['bosun-12', BOSUN, 'run-session', 'bosun-12', '--', 'sh', '-c', f'agent-b {b}']])
        self.assertEqual(self.read(b), 'Bosun: take #12 of example/bosun.\n')

    def test_a_tracker_with_no_command_is_refused_naming_the_setting(self):
        self.write(os.path.join(self.config, 'trackers'), TRACKERS.replace('bosun.command=agent-b {brief}\n', ''))
        r = self.bosun('enqueue', 'bosun#12')
        self.assertEqual((r.returncode, r.stderr),
                         (1, 'bosun enqueue: tracker bosun has no command; set one with '
                             'bosun tracker set bosun command=...\n'))
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.asked('issue edit'), [])

    def test_an_issue_of_no_tracker_is_refused(self):
        r = self.bosun('enqueue', 'nobody#1')
        self.assertEqual((r.returncode, r.stderr), (2, 'bosun enqueue: no tracker nobody (bosun tracker lists them)\n'))
        r = self.bosun('enqueue', 'x')
        self.assertEqual(r.returncode, 2)

    def test_the_bot_assigned_is_the_trackers(self):
        with open(os.path.join(self.config, 'trackers'), 'a') as f:
            f.write('bosun.bot=bosun-bot\n')
        self.bosun('enqueue', 'bosun#12')
        self.assertIn('gh issue edit 12 -R example/bosun --add-assignee bosun-bot', self.lines('gh-asked'))
        self.assertIn('gh auth token --user bosun-bot', self.lines('gh-asked'))


class Stop(Base):
    def test_a_queued_trackers_session_is_unassigned_and_dequeued_on_its_own_tracker(self):
        self.bosun('enqueue', 'bosun#12')
        r = self.bosun('stop', 's1')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('unassigned the-bot from example/bosun#12', r.stdout)
        asked = self.lines('gh-asked')
        self.assertIn('gh issue edit 12 -R example/bosun --remove-assignee the-bot', asked)
        self.assertTrue(any(a.startswith('gh issue comment 12 -R example/bosun --body [dequeued] bosun-12') for a in asked))


class Command(Base):
    def test_bosun_tracker_lists_adds_sets_and_removes(self):
        r = self.bosun('tracker')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([x.split()[0] for x in r.stdout.splitlines()], ['NAME', 'watchbill', 'bosun', 'watchbill-vscode'])
        self.assertIn('agent-b {brief}', r.stdout.splitlines()[2])   # its command
        r = self.bosun('tracker', 'add', 'example/other')
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.bosun('tracker', 'set', 'other', 'issues=off')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('other.issues=off', self.read(self.config, 'trackers'))
        r = self.bosun('tracker', 'remove', 'other')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('other.', self.read(self.config, 'trackers'))
        self.assertEqual(self.bosun('tracker', 'frobnicate').returncode, 2)

    def test_remove_is_refused_while_a_session_of_it_is_queued(self):
        self.bosun('enqueue', 'bosun#12')
        r = self.bosun('tracker', 'remove', 'bosun')
        self.assertEqual((r.returncode, r.stderr), (1, 'bosun tracker remove: bosun has s1 bosun-12 queued or running; '
                                                       'remove it when they have ended\n'))


if __name__ == '__main__':
    unittest.main()
