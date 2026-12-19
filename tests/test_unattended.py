"""Queued rounds of wb that run unattended, and end by themselves (#181). Where the setting BOSUN_UNATTENDED_CHECKOUT
names a checkout of its own for unattended rounds, whose git config holds the host's key with the role unattended
(watchbill.signingkey), bosun runs a round there as wb start <role> <plan> --unattended, after a git fetch there of the
branches and of refs/watchbill/* from origin and from the person's checkout (BOSUN_CHECKOUT), and with no environment
of git (wb strips every GIT_* variable before the git calls that decide trust: the owner's finding on #185): bosun
plan's planner, on this machine, and bosun role's coder, reviewer or fixer, in the sessions queue. Without it, bosun plan
is as before, and bosun role is refused: wb start without a terminal is refused (#65). A round wb refuses, or whose
fetch fails, ends its job with its status, and the first line wb said (else the last line said) is its outcome, in the
watcher's log and on the page's History; it is never queued again.
Queued has stand-ins of task-spooler, wb and gh, as test_plan.py; Rounds runs against a real task-spooler and a real
tmux, each the test's own, as test_planner_round_ends.py, with a stand-in of wb that says what it was asked, where, with
which environment of git and which refs it found, and real git repositories in the unattended checkout. Nothing real is
asked."""
import os
import shutil
import subprocess
import time
import unittest

from helpers import WEB, server
import test_plan
import test_planner_round_ends
import test_session_window
from test_backends_bosun import BOSUN, Base

UCO = '/home/someone/Documents/github/watchbill-unattended'
KEY = '/home/someone/.ssh/wb-unattended.pub'   # the setting of before the owner's finding: it is no setting now
REAL_GIT = shutil.which('git')


def would_plan(checkout, plan='person-wait', n=796, where=None):
    """What bosun plan -n says of an unattended round: in the unattended checkout, after its fetch."""
    return (f'would: queue in plans: window plan-{n}, wb start planner {plan} --unattended, '
            f'{"on " + where + " " if where else ""}in {UCO}, after git fetch from origin and {checkout}\n')


class Queued(Base):
    """What bosun plan and bosun role queue, and what they refuse."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, text in (('wb', test_plan.WB), ('gh', test_plan.GH)):
            with open(os.path.join(cls.bin, name), 'w') as f:
                f.write(text)

    plans = test_plan.Plan.plans
    say = test_plan.Plan.say
    read = test_plan.Plan.read
    taken_in = test_plan.Plan.taken_in

    def setUp(self):
        super().setUp()
        self.plans((test_plan.WAIT, 'person-wait', [796, 799]), (test_plan.VIEW, '827-view-builds', [827]))

    def run_(self, *args, uco=UCO, env=None):
        env = dict(env or {})
        if uco is not None:
            env['BOSUN_UNATTENDED_CHECKOUT'] = uco
        else:
            self.env.pop('BOSUN_UNATTENDED_CHECKOUT', None)
        r = self.bosun(*args, env=env)
        return r.returncode, r.stdout, r.stderr

    def queued(self):
        return self.read('queued').splitlines()

    # ---- bosun plan ----

    def test_with_the_setting_the_planner_is_said_unattended_in_its_checkout(self):
        self.assertEqual(self.run_('plan', '-n', '796'), (0, would_plan(self.checkout), ''))

    def test_without_it_the_planner_is_as_before(self):
        self.assertEqual(self.run_('plan', '-n', '796', uco=None),
                         (0, f'would: queue in plans: window plan-796, wb start planner person-wait, in {self.checkout}\n',
                          ''))

    def test_the_key_of_before_and_gits_environment_are_no_setting(self):
        # the key by git's environment cannot work (wb strips GIT_*): BOSUN_UNATTENDED_KEY is read nowhere
        self.write(os.path.join(self.config, 'bosun.env'), f'BOSUN_UNATTENDED_KEY={KEY}\n')
        out = self.run_('plan', '-n', '796', uco=None, env={'BOSUN_UNATTENDED_KEY': KEY})
        self.assertEqual(out, (0, f'would: queue in plans: window plan-796, wb start planner person-wait, in '
                                  f'{self.checkout}\n', ''))
        self.refused(1, 'BOSUN_UNATTENDED_CHECKOUT', 'role', 'coder', '796', uco=None)

    def test_with_the_setting_the_round_is_queued_and_its_plan_stays_its_last_word(self):
        rc, out, err = self.run_('plan', '796')
        self.assertEqual((rc, err), (0, ''))
        # the job's words are a person's round's: the setting is read when the round runs, in the environment of who
        # queued it (task-spooler runs a job in its client's), and the plan is the last word, where the page (plan_of)
        # and the watcher (rounds_running) read it
        self.assertEqual(self.queued()[-3:], ['run-plan', 'plan-796', 'person-wait'])
        self.assertNotIn(UCO, self.queued())
        self.assertEqual(server.plan_of({'queue': 'plans', 'cmd': ' '.join(self.queued())}), 'person-wait')
        self.assertIn('queued in plans as p9: window plan-796, wb start planner person-wait --unattended', out)

    def test_the_setting_is_read_from_bosuns_settings_file_too(self):
        self.write(os.path.join(self.config, 'bosun.env'), f'# the host\'s\nBOSUN_UNATTENDED_CHECKOUT="{UCO}"\n')
        self.assertEqual(self.run_('plan', '-n', '796', uco=None), (0, would_plan(self.checkout), ''))
        rc, out, _ = self.run_('role', '-n', 'coder', '796', uco=None)
        self.assertEqual(rc, 0)
        self.assertIn(f'wb start coder person-wait --unattended, in {UCO}', out)

    def test_trailing_spaces_a_carriage_return_and_a_comment_are_not_the_setting(self):
        for text in (f'BOSUN_UNATTENDED_CHECKOUT={UCO}  \r\n', f'BOSUN_UNATTENDED_CHECKOUT={UCO} # the host\'s\n',
                     f'BOSUN_UNATTENDED_CHECKOUT="{UCO}"  \r\n'):
            self.write(os.path.join(self.config, 'bosun.env'), text)
            self.assertEqual(self.run_('plan', '-n', '796', uco=None)[1], would_plan(self.checkout), repr(text))

    def test_set_empty_in_the_environment_it_turns_the_file_off(self):
        self.write(os.path.join(self.config, 'bosun.env'), f'BOSUN_UNATTENDED_CHECKOUT={UCO}\n')
        self.assertEqual(self.run_('plan', '-n', '796', uco='')[1],
                         f'would: queue in plans: window plan-796, wb start planner person-wait, in {self.checkout}\n')
        self.refused(1, 'BOSUN_UNATTENDED_CHECKOUT', 'role', 'coder', '796', uco='')

    def test_a_checkout_under_home_is_read_with_home(self):
        self.write(os.path.join(self.config, 'bosun.env'), 'BOSUN_UNATTENDED_CHECKOUT=~/wb-unattended\n')
        self.assertIn(f'in {self.root}/wb-unattended, after', self.run_('plan', '-n', '796', uco=None)[1])

    def test_without_it_the_round_is_queued_as_before(self):
        self.assertEqual(self.run_('plan', '796', uco=None)[0], 0)
        self.assertEqual(self.queued()[-3:], ['run-plan', 'plan-796', 'person-wait'])


    # ---- on this machine (#147 places a planner round on a backend) ----

    def backends_laptop_first(self):
        self.backends(f'laptop.host=me@laptop\nlaptop.sessions=1\nlaptop.checkouts=/srv\nbuildhost.host=local\n'
                      f'buildhost.sessions=9\n')
        self.host('me@laptop')
        self.checked('laptop')
        self.checked('buildhost')

    def test_with_the_setting_the_planner_runs_on_this_machine_whose_checkout_it_is(self):
        self.maxDiff = None
        self.backends_laptop_first()
        # a person's round goes to the first with a free session slot, the laptop
        self.assertEqual(self.run_('plan', '-n', '796', uco=None)[1],
                         'would: queue in plans: window plan-796, wb start planner person-wait, on laptop in '
                         '/srv/watchbill\n')
        self.assertEqual(self.run_('plan', '-n', '796'), (0, would_plan(self.checkout, where='buildhost'), ''))
        self.assertEqual(self.run_('plan', '-n', '--on', 'buildhost', '796'),
                         (0, would_plan(self.checkout, where='buildhost'), ''))

    def test_with_the_setting_a_planner_pinned_elsewhere_is_refused(self):
        self.backends_laptop_first()
        self.refused(2, 'BOSUN_UNATTENDED_CHECKOUT', 'plan', '--on', 'laptop', '796')
        self.assertEqual(self.run_('plan', '-n', '--on', 'laptop', '796', uco=None)[0], 0)

    # ---- bosun role ----

    def test_a_coder_round_is_said_unattended(self):
        self.assertEqual(self.run_('role', '-n', 'coder', '796'),
                         (0, f'would: queue in sessions: window coder-796 on buildhost, wb start coder person-wait '
                             f'--unattended, in {UCO}, after git fetch from origin and {self.checkout}\n', ''))

    def test_a_coder_round_is_queued_in_the_sessions_queue_on_this_machine(self):
        rc, out, err = self.run_('role', 'coder', '796')
        self.assertEqual((rc, err), (0, ''))
        q = self.queued()
        self.assertEqual(q[1:6], ['run-session', '--on', 'buildhost', 'coder-796', '--'])
        self.assertEqual(q[6], 'exec')   # its window ends with the round, and the job with it
        # the round is bosun's own: the fetch in the unattended checkout, then wb start there; no environment of git
        self.assertEqual(q[-3:], ['run-unattended', 'coder', 'person-wait'])
        self.assertFalse([w for w in q if 'GIT_' in w], q)
        self.assertIn('queued in sessions as s9: window coder-796, wb start coder person-wait --unattended', out)
        self.assertEqual(self.taken_in(), [])

    def test_the_reviewer_and_the_fixer_are_offered(self):
        for role in ('reviewer', 'fixer'):
            rc, out, _ = self.run_('role', '-n', role, '799')
            self.assertEqual(rc, 0)
            self.assertIn(f'window {role}-799 on buildhost, wb start {role} person-wait --unattended', out)

    def test_a_plan_given_is_the_one_started(self):
        rc, out, _ = self.run_('role', '-n', 'fixer', '796', '827-view-builds')
        self.assertEqual(rc, 0)
        self.assertIn('wb start fixer 827-view-builds --unattended', out)

    def refused(self, rc, says, *args, uco=UCO):
        got, out, err = self.run_(*args, uco=uco)
        self.assertEqual((got, out), (rc, ''), err)
        self.assertIn(says, err)
        self.assertEqual((self.queued(), self.taken_in()), ([], []))

    def test_the_tester_is_a_persons_gate(self):
        self.refused(1, '#758', 'role', 'tester', '796')

    def test_without_the_setting_a_role_is_refused(self):
        self.refused(1, 'BOSUN_UNATTENDED_CHECKOUT', 'role', 'coder', '796', uco=None)
        self.refused(1, '#65', 'role', 'coder', '796', uco=None)

    def test_the_planner_and_other_words_are_no_role_of_it(self):
        self.refused(2, 'bosun plan', 'role', 'planner', '796')
        self.refused(2, 'bosun role', 'role', 'captain', '796')
        self.refused(2, 'bosun role', 'role', 'coder', 'x796')
        self.refused(2, 'bosun role', 'role', 'coder')

    def test_an_issue_in_no_plan_is_not_taken_in(self):
        self.refused(1, 'bosun plan 811', 'role', 'coder', '811')

    def test_an_issue_two_plans_hold_asks_for_the_plan(self):
        self.plans((test_plan.WAIT, 'person-wait', [796]), (test_plan.VIEW, '796-again', [796]))
        self.refused(1, '796-again', 'role', 'coder', '796')

    def test_a_plan_given_that_wb_does_not_show_is_refused(self):
        self.refused(1, 'there is no plan nope', 'role', 'coder', '796', 'nope')


# wb as the round's: the plans, two that hold github 20 and 21; a start says what it was asked, where, with which
# environment of git and which refs and branches it found there, then runs until the file round-ends holds its status,
# and says on standard error what the file round-says holds.
WB = '''#!/bin/sh
case "$1 $2" in
  "plan list") printf '20-some-plan\\n21-other-plan\\n'; exit 0 ;;
  "plan show") printf 'plan abc\\njob 1: %040d  from github %s  kept  level public\\n\\n' 0 "${3%%-*}"; exit 0 ;;
esac
env | grep '^GIT_' | sort > "$BOSUN_ROOT/git-env"
pwd > "$BOSUN_ROOT/wb-cwd"
git for-each-ref --format='%(refname) %(objectname)' > "$BOSUN_ROOT/wb-refs" 2>/dev/null
echo "a line of the runner's, as it starts" >&2
echo "wb $*" > "$BOSUN_ROOT/wb-ran"
until [ -s "$BOSUN_ROOT/round-ends" ]; do sleep 0.1; done
[ ! -e "$BOSUN_ROOT/round-says" ] || cat "$BOSUN_ROOT/round-says" >&2
exit "$(cat "$BOSUN_ROOT/round-ends")"
'''
# git: the real one in the unattended checkout ($BOSUN_ROOT/unattended); elsewhere the watcher's stand-in, as in
# test_planner_round_ends.py
GIT = '''#!/bin/sh
d=$PWD; [ "$1" = -C ] && d=$2
case $d in "$BOSUN_ROOT/unattended"|"$BOSUN_ROOT/unattended/"*) exec ''' + str(REAL_GIT) + ''' "$@" ;; esac
''' + test_planner_round_ends.GIT.split('\n', 1)[1]
REFUSAL = 'wb start {}: limit: 20-some-plan waits for you: q1 asks to change the plan\'s file.\nand a second line\n'


def git(*args, cwd=None):
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': cwd or '/', 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_AUTHOR_NAME': 'A Person', 'GIT_AUTHOR_EMAIL': 'a@example.org', 'GIT_COMMITTER_NAME': 'A Person',
           'GIT_COMMITTER_EMAIL': 'a@example.org'}
    r = subprocess.run([REAL_GIT, *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout.strip()


@unittest.skipUnless(test_session_window.TMUX and REAL_GIT, 'tmux or git is not installed')
class Rounds(test_planner_round_ends.Watched, test_session_window.Real):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        test_planner_round_ends.stand_in(cls, wb=WB, git=GIT, gh=test_planner_round_ends.GH)

    def setUp(self):
        super().setUp()
        self.repos()
        self.env['BOSUN_UNATTENDED_CHECKOUT'] = self.uco
        self.boot('a')

    def repos(self):
        '''origin, the person's checkout (BOSUN_CHECKOUT) and the unattended checkout, real repositories: origin has
        main and the plan 21-other-plan; the person's checkout alone has the plan 20-some-plan and its branch, never
        pushed.'''
        self.origin = os.path.join(self.root, 'origin.git')
        self.uco = os.path.join(self.root, 'unattended')
        git('init', '-q', '--bare', '-b', 'main', self.origin)
        seed = os.path.join(self.root, 'seed')
        git('init', '-q', '-b', 'main', seed)
        git('commit', '-q', '--allow-empty', '-m', 'first', cwd=seed)
        git('update-ref', 'refs/watchbill/plans/21-other-plan', 'HEAD', cwd=seed)
        git('push', '-q', self.origin, 'main', 'refs/watchbill/plans/21-other-plan', cwd=seed)
        shutil.rmtree(self.checkout)
        git('clone', '-q', self.origin, self.checkout)
        git('fetch', '-q', 'origin', 'refs/watchbill/*:refs/watchbill/*', cwd=self.checkout)
        git('checkout', '-q', '-b', 'issue-20-some-plan', cwd=self.checkout)
        git('commit', '-q', '--allow-empty', '-m', 'the base, never pushed', cwd=self.checkout)
        git('update-ref', 'refs/watchbill/plans/20-some-plan', 'HEAD', cwd=self.checkout)
        self.only_here = git('rev-parse', 'HEAD', cwd=self.checkout)
        git('clone', '-q', self.origin, self.uco)
        # wb init and wb upgrade give a checkout this fetch line (f10)
        git('config', '--add', 'remote.origin.fetch', '+refs/watchbill/plans/*:refs/watchbill/plans/*', cwd=self.uco)
        git('config', 'watchbill.signingkey', KEY, cwd=self.uco)   # the checkout's own git config holds the key
        git('config', 'user.name', 'The Host', cwd=self.uco)
        git('config', 'user.email', 'host@example.org', cwd=self.uco)

    def boot(self, which):
        '''The host's boot, by its id, in a process table of the test's own.'''
        self.put('proc/stat', 'btime 1796700000\n')
        self.put('proc/sys/kernel/random/boot_id', f'boot-{which}\n')
        self.env['BOSUN_PROC'] = os.path.join(self.root, 'proc')

    def queue(self, *words, letter):
        r = self.bosun(*words)
        self.assertEqual(r.returncode, 0, r.stderr)
        line = [x for x in r.stdout.splitlines() if x.startswith('queued in ')]
        self.assertEqual(len(line), 1, r.stdout)
        return int(line[0].split(f' as {letter}', 1)[1].split(':', 1)[0])

    def in_the_unattended_checkout(self):
        '''wb ran in the unattended checkout, with no environment of git, and found there what only the person's
        checkout held, and what origin holds.'''
        self.assertEqual(self.read('wb-cwd'), self.uco + '\n')
        self.assertEqual(self.read('git-env'), '')
        refs = dict(x.split(' ', 1) for x in self.read('wb-refs').splitlines())
        self.assertEqual(refs.get('refs/watchbill/plans/20-some-plan'), self.only_here, refs)
        self.assertEqual(refs.get('refs/heads/issue-20-some-plan'), self.only_here, refs)
        self.assertIn('refs/watchbill/plans/21-other-plan', refs)
        self.assertFalse(os.path.exists(os.path.join(self.root, '.gitconfig')))   # nothing written to git's config

    def test_an_unattended_planner_ends_by_itself_and_the_next_plan_starts(self):
        first = self.queue('plan', '20', letter='p')
        self.assertEqual(self.ran('wb-ran', first, 'plans'), 'wb start planner 20-some-plan --unattended\n')
        self.in_the_unattended_checkout()
        second = self.queue('plan', '21', letter='p')
        self.assertEqual(self.listing('plans')[second][0], 'queued')
        os.unlink(os.path.join(self.root, 'wb-ran'))
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(first, 'plans'), '0')
        self.until(lambda: self.read('wb-ran') == 'wb start planner 21-other-plan --unattended\n')

    def test_without_the_setting_the_planner_is_as_before(self):
        del self.env['BOSUN_UNATTENDED_CHECKOUT']
        job = self.queue('plan', '20', letter='p')
        self.assertEqual(self.ran('wb-ran', job, 'plans'), 'wb start planner 20-some-plan\n')
        self.assertEqual(self.read('wb-cwd'), self.checkout + '\n')
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(job, 'plans'), '0')

    def test_a_branch_of_the_unattended_checkout_ahead_or_checked_out_is_left_as_it_is(self):
        # origin's main moves on; the checkout's main is checked out there: it is not moved under its files
        seed = os.path.join(self.root, 'seed')
        git('commit', '-q', '--allow-empty', '-m', 'second', cwd=seed)
        git('push', '-q', self.origin, 'main', cwd=seed)
        before = git('rev-parse', 'main', cwd=self.uco)
        # a plan's ref there that is not the person's (a round of before, there): kept
        git('commit', '-q', '--allow-empty', '-m', 'a round of before', cwd=self.uco)
        ahead = git('rev-parse', 'HEAD', cwd=self.uco)
        git('update-ref', 'refs/watchbill/plans/20-some-plan', ahead, cwd=self.uco)
        git('reset', '-q', '--hard', before, cwd=self.uco)
        job = self.queue('plan', '20', letter='p')
        self.ran('wb-ran', job, 'plans')
        refs = dict(x.split(' ', 1) for x in self.read('wb-refs').splitlines())
        self.assertEqual(refs['refs/heads/main'], before)
        self.assertEqual(refs['refs/watchbill/plans/20-some-plan'], ahead)
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(job, 'plans'), '0')

    def refs_wb_found(self):
        return dict(x.split(' ', 1) for x in self.read('wb-refs').splitlines())

    def test_f13_a_ref_behind_there_is_moved_on_and_one_ahead_stays_with_wbs_fetch_line(self):
        seed = os.path.join(self.root, 'seed')
        first = git('rev-parse', 'HEAD', cwd=seed)
        # the unattended checkout holds the plan 21 and a branch "old" at first; origin moves both on
        git('fetch', '-q', 'origin', 'refs/watchbill/*:refs/watchbill/*', cwd=self.uco)
        git('branch', 'old', first, cwd=self.uco)
        git('commit', '-q', '--allow-empty', '-m', 'second', cwd=seed)
        second = git('rev-parse', 'HEAD', cwd=seed)
        git('push', '-q', self.origin, 'HEAD:refs/heads/old', 'HEAD:refs/watchbill/plans/21-other-plan', cwd=seed)
        # a plan's ref there truly ahead of origin's: a descendant, as a round's stamp that origin refused
        git('update-ref', 'refs/watchbill/plans/22-ahead', first, cwd=seed)
        git('push', '-q', self.origin, 'refs/watchbill/plans/22-ahead', cwd=seed)
        git('fetch', '-q', 'origin', 'refs/watchbill/plans/22-ahead:refs/watchbill/plans/22-ahead', cwd=self.uco)
        git('checkout', '-q', '--detach', first, cwd=self.uco)
        git('commit', '-q', '--allow-empty', '-m', 'a stamp origin refused', cwd=self.uco)
        ahead = git('rev-parse', 'HEAD', cwd=self.uco)
        git('update-ref', 'refs/watchbill/plans/22-ahead', ahead, cwd=self.uco)
        git('checkout', '-q', 'main', cwd=self.uco)
        job = self.queue('plan', '20', letter='p')
        self.ran('wb-ran', job, 'plans')
        refs = self.refs_wb_found()
        self.assertEqual(refs['refs/heads/old'], second)
        self.assertEqual(refs['refs/watchbill/plans/21-other-plan'], second)
        self.assertEqual(refs['refs/watchbill/plans/22-ahead'], ahead)
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(job, 'plans'), '0')

    def test_f11_two_rounds_started_together_both_fetch_and_run(self):
        seed = os.path.join(self.root, 'seed')
        names = [f'b{i}' for i in range(40)]
        git('push', '-q', self.origin, *[f'HEAD:refs/heads/{b}' for b in names], cwd=seed)
        git('fetch', '-q', 'origin', cwd=self.uco)   # the checkout has them all, then origin moves them all on
        git('commit', '-q', '--allow-empty', '-m', 'second', cwd=seed)
        git('push', '-q', '-f', self.origin, *[f'HEAD:refs/heads/{b}' for b in names], cwd=seed)
        self.put('round-ends', '0\n')   # the stand-in wb ends at once
        ps = [subprocess.Popen([BOSUN, 'run-unattended', role, '20-some-plan'], env=self.env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
              for role in ('coder', 'reviewer', 'fixer')]
        for p in ps:
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, err)
            self.assertNotIn('failed', err)

    def test_f12_the_queuers_setting_decides_its_round_not_the_queues(self):
        # the plans queue's server runs without the setting, as one the watcher started; the queuer has it: task-spooler
        # runs a job in the environment of the client that queued it, not in its server's
        self.start_plans_without_the_setting()
        job = self.queue('plan', '20', letter='p')
        self.assertEqual(self.ran('wb-ran', job, 'plans'), 'wb start planner 20-some-plan --unattended\n')
        self.assertEqual(self.read('wb-cwd'), self.uco + '\n')

    def test_f12_set_empty_by_the_queuer_its_round_is_a_persons(self):
        self.write('config/bosun.env', f'BOSUN_UNATTENDED_CHECKOUT={self.uco}\n')
        self.start_plans_without_the_setting()
        self.env['BOSUN_UNATTENDED_CHECKOUT'] = ''
        r = self.bosun('plan', '-n', '20')
        self.assertNotIn('--unattended', r.stdout)
        job = self.queue('plan', '20', letter='p')
        self.assertEqual(self.ran('wb-ran', job, 'plans'), 'wb start planner 20-some-plan\n')
        self.assertEqual(self.read('wb-cwd'), self.checkout + '\n')

    def start_plans_without_the_setting(self):
        env = {k: v for k, v in self.env.items() if k != 'BOSUN_UNATTENDED_CHECKOUT'}
        r = subprocess.run(['tsp', '-S', '1'], env={**env, 'TS_SOCKET': os.path.join(self.root, 'plans.sock'),
                                                    'TMPDIR': self.root}, capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_fetch_that_fails_is_the_jobs_outcome_and_wb_is_not_run(self):
        shutil.rmtree(self.origin)
        job = self.queue('plan', '20', letter='p')
        self.assertNotEqual(self.exit_of(job, 'plans'), '0')
        self.assertFalse(self.has('wb-ran'))
        self.until(lambda: 'wb ended' in self.read('watch/watch.log'))
        [line] = [x for x in self.read('watch/watch.log').splitlines() if 'wb ended' in x]
        self.assertIn(f' plan-20: p{job} wb ended with ', line)
        self.assertIn('git fetch from origin', line)
        self.until(lambda: 'plan-20' not in self.windows())
        self.booted()
        time.sleep(1)
        self.assertEqual(list(self.listing('plans')), [job])   # never queued again

    def test_with_the_setting_the_planner_runs_here_not_on_the_backend_first_in_the_file(self):
        self.laptop()
        self.write('config/backends', f'laptop.host=me@laptop\nlaptop.sessions=2\nlaptop.checkouts={self.root}/srv\n'
                                      f'nuc.host=local\nnuc.sessions=2\n')
        t = int(time.time())
        self.put(f'backends/nuc/check-{t}.json', '{"t": %d, "reachable": true, "wb": "wb 0.14.0", "matches": true, '
                                                   '"os": "fedora 45", "found": [], "load": 0.2, "cores": 4}' % t)
        job = self.queue('plan', '20', letter='p')
        self.assertEqual(self.ran('wb-ran', job, 'plans'), 'wb start planner 20-some-plan --unattended\n')
        self.assertIn('plan-20', self.windows())
        self.assertNotIn('plan-20', self.windows(where='laptop'))
        self.in_the_unattended_checkout()
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(job, 'plans'), '0')

    def booted(self):
        '''The watcher's pass in this boot, then its first pass after a boot: a job it would queue again is queued.'''
        self.watch()
        self.boot('b')
        self.watch()
        self.assertIn('host: booted', self.read('watch/watch.log'))

    def test_a_planner_wb_refuses_has_its_first_line_as_the_outcome(self):
        job = self.queue('plan', '20', letter='p')
        self.ran('wb-ran', job, 'plans')
        self.put('round-says', REFUSAL.format('planner'))
        self.put('round-ends', '1\n')
        self.assertEqual(self.exit_of(job, 'plans'), '1')
        self.until(lambda: 'wb ended' in self.read('watch/watch.log'))
        [line] = [x for x in self.read('watch/watch.log').splitlines() if 'wb ended' in x]
        self.assertTrue(line.endswith(f' plan-20: p{job} wb ended with 1: '
                                      f'{REFUSAL.format("planner").splitlines()[0]}'), line)
        # its window is closed with it: nobody is to read it, and the next round of the issue is not held by it
        self.until(lambda: 'plan-20' not in self.windows())
        self.assertEqual(self.bosun('plan', '-n', '20').returncode, 0)
        self.booted()
        time.sleep(1)
        self.assertEqual(list(self.listing('plans')), [job])   # never queued again, after a boot neither

    def test_what_wb_says_shows_in_the_window_as_the_round_runs(self):
        job = self.queue('plan', '20', letter='p')
        self.ran('wb-ran', job, 'plans')
        self.until(lambda: "a line of the runner's" in self.tmux('capture-pane', '-p', '-t', '=watchbill:=plan-20').stdout)
        self.assertEqual(self.listing('plans')[job][0], 'running')

    def test_the_setting_of_bosuns_file_runs_a_round_unattended(self):
        del self.env['BOSUN_UNATTENDED_CHECKOUT']
        self.write('config/bosun.env', f'BOSUN_UNATTENDED_CHECKOUT={self.uco}\n')
        job = self.queue('plan', '20', letter='p')
        self.assertEqual(self.ran('wb-ran', job, 'plans'), 'wb start planner 20-some-plan --unattended\n')
        self.in_the_unattended_checkout()

    def test_a_planner_round_queued_again_after_a_boot_stays_unattended(self):
        # the watcher's environment has no setting: it is Bosun's file
        del self.env['BOSUN_UNATTENDED_CHECKOUT']
        self.write('config/bosun.env', f'BOSUN_UNATTENDED_CHECKOUT={self.uco}\n')
        self.watch()   # this boot's first pass
        r = subprocess.run(['python3', os.path.join(WEB, 'boot.py'), 'record', 'plans', '41', 'plan-20', '20-some-plan'],
                           env=self.env, capture_output=True, text=True)   # a round queued in that boot, then lost
        self.assertEqual(r.returncode, 0, r.stderr)
        self.boot('b')
        self.watch()
        self.assertIn('plan-20: requeued after boot', self.read('watch/watch.log'))
        [job] = list(self.listing('plans'))
        self.assertEqual(self.ran('wb-ran', job, 'plans'), 'wb start planner 20-some-plan --unattended\n')
        self.assertEqual(self.read('wb-cwd'), self.uco + '\n')

    def test_the_watcher_closes_an_unattended_rounds_window_after_its_end_and_says_planned(self):
        job = self.queue('plan', '20', letter='p')
        self.ran('wb-ran', job, 'plans')
        self.put('ref', test_planner_round_ends.end(time.time() + 1))
        time.sleep(1.5)
        self.assertEqual(self.listing('plans')[job][0], 'running')
        self.watch()   # while its job runs: the round is found by its plan, the job's last word
        self.assertNotIn('plan-20', self.windows())
        self.assertEqual(len(self.said()), 1, self.said())
        self.assertIn('--body [planned] 20-some-plan round 3: ended cancelled', self.said()[0])

    def test_a_coder_round_runs_unattended_and_its_job_ends_with_it(self):
        job = self.queue('role', 'coder', '20', letter='s')
        self.assertEqual(self.ran('wb-ran', job), 'wb start coder 20-some-plan --unattended\n')
        self.in_the_unattended_checkout()
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(job), '0')
        self.assertNotIn('coder-20', self.windows())

    def test_a_coder_round_wb_refuses_has_its_first_line_as_the_outcome(self):
        job = self.queue('role', 'coder', '20', letter='s')
        self.ran('wb-ran', job)
        self.put('round-says', REFUSAL.format('coder'))
        self.put('round-ends', '1\n')
        self.assertEqual(self.exit_of(job), '1')
        self.until(lambda: 'wb ended' in self.read('watch/watch.log'))
        [line] = [x for x in self.read('watch/watch.log').splitlines() if 'wb ended' in x]
        self.assertTrue(line.endswith(f' coder-20: s{job} wb ended with 1: '
                                      f'{REFUSAL.format("coder").splitlines()[0]}'), line)
        self.booted()
        time.sleep(1)
        self.assertEqual(list(self.listing()), [job])   # never queued again, after a boot neither

    def test_a_coder_round_whose_fetch_fails_has_it_as_its_outcome(self):
        shutil.rmtree(self.origin)
        job = self.queue('role', 'coder', '20', letter='s')
        self.assertNotEqual(self.exit_of(job), '0')
        self.assertFalse(self.has('wb-ran'))
        self.until(lambda: 'wb ended' in self.read('watch/watch.log'))
        self.assertIn('git fetch from origin', self.read('watch/watch.log'))


class Alone(unittest.TestCase):
    """The line of an unattended round (ALONE of bosun): the round ends when wb ends, not when whatever holds its standard
    error closes it; what wb said shows as it comes, all of it however slow the showing is, and is kept."""

    def run_line(self, *words, path=None):
        import re
        import tempfile
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'bosun')) as f:
            src = f.read()
        line = re.search(r"^ALONE='(.*)'$", src, re.M).group(1)
        d = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ['rm', '-rf', d])
        env = dict(os.environ)
        if path:
            env['PATH'] = path + ':' + env['PATH']
        t = time.time()
        r = subprocess.run(['sh', '-c', line, os.path.join(d, 'st')] + list(words), capture_output=True, text=True,
                           timeout=30, env=env)
        took = time.time() - t
        with open(os.path.join(d, 'st')) as f:
            status = f.read()
        err = ''
        if os.path.exists(os.path.join(d, 'st.err')):
            with open(os.path.join(d, 'st.err')) as f:
                err = f.read()
        self.left = sorted(os.listdir(d))
        return r, took, status, err

    def test_the_status_and_what_wb_said_are_kept_and_shown(self):
        r, _, status, err = self.run_line('sh', '-c', 'echo refused >&2; exit 3')
        self.assertEqual((status, err), ('3\n', 'refused\n'))
        self.assertEqual(r.stderr, 'refused\n')
        self.assertEqual(self.left, ['st', 'st.err'])   # nothing else of the line's is left

    def test_what_wb_said_is_all_shown_however_slow_the_showing_is(self):
        # a slow machine: what shows the file is slow to start (the race behind CI's failure on 9db5b82)
        import tempfile
        slow = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ['rm', '-rf', slow])
        for name in ('tail', 'cat'):
            real = shutil.which(name)
            with open(os.path.join(slow, name), 'w') as f:
                f.write(f'#!/bin/sh\nsleep 1\nexec {real} "$@"\n')
            os.chmod(os.path.join(slow, name), 0o755)
        r, _, status, err = self.run_line('sh', '-c', 'echo refused >&2; echo and why >&2; exit 3', path=slow)
        self.assertEqual((status, err), ('3\n', 'refused\nand why\n'))
        self.assertEqual(r.stderr, 'refused\nand why\n')

    def test_a_process_left_holding_standard_error_does_not_hold_the_round(self):
        r, took, status, err = self.run_line('sh', '-c', 'sleep 6 >/dev/null & echo refused >&2; exit 3')
        self.assertEqual((status, err), ('3\n', 'refused\n'))
        self.assertLess(took, 4)


class Outcome(unittest.TestCase):
    """The page's History: what wb said first, where it refused a round, is the job's outcome."""

    def log(self, text, t=200):
        return [{'t': t, 'name': text.split(':', 1)[0], 'text': text}]

    def test_a_planner_round_wb_refused(self):
        job = {'queue': 'plans', 'id': 3, 'label': 'plan-20', 'start': 100}
        said = 'wb start planner: limit: 20-some-plan waits for you: q1'
        self.assertEqual(server.outcome(job, self.log(f'plan-20: p3 wb ended with 1: {said}')), said)

    def test_a_coder_round_wb_refused(self):
        job = {'queue': 'sessions', 'id': 5, 'label': 'coder-20', 'start': 100}
        said = 'wb start coder: limit: 20-some-plan waits for you: q1'
        self.assertEqual(server.outcome(job, self.log(f'coder-20: s5 wb ended with 1: {said}')), said)

    def test_another_jobs_of_the_label_is_not_its_outcome(self):
        job = {'queue': 'sessions', 'id': 5, 'label': 'coder-20', 'start': 100}
        self.assertIsNone(server.outcome(job, self.log('coder-20: s4 wb ended with 1: wb start coder: limit: x')))
        self.assertIsNone(server.outcome(job, self.log('coder-20: s5 wb ended with 1: wb start coder: x', t=50)))


del Base   # its tests, where it has any, run in its own module


if __name__ == '__main__':
    unittest.main()
