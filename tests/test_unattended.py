"""Queued rounds of wb that run unattended with the host's own key, and end by themselves (#181). Where the setting
BOSUN_UNATTENDED_KEY is set, bosun runs a round as wb start <role> <plan> --unattended, with git's config for that command
alone saying the key (GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=watchbill.signingkey GIT_CONFIG_VALUE_0=<key>): bosun plan's
planner, and bosun role's coder, reviewer or fixer, in the sessions queue. Without it, bosun plan is as before, and
bosun role is refused: wb start without a terminal is refused (#65). A round wb refuses ends its job with wb's status,
and the first line wb said is its outcome, in the watcher's log and on the page's History; it is never queued again.
Queued has stand-ins of task-spooler, wb and gh, as test_plan.py; Rounds runs against a real task-spooler and a real
tmux, each the test's own, as test_planner_round_ends.py, with a stand-in of wb that says what it was asked and with
which config of git. Nothing real is asked."""
import os
import time
import unittest

from helpers import server
import test_plan
import test_session_window
from test_backends_bosun import Base

KEY = '/home/someone/.ssh/wb-unattended.pub'
GIT_CONFIG = ['env', 'GIT_CONFIG_COUNT=1', 'GIT_CONFIG_KEY_0=watchbill.signingkey', f'GIT_CONFIG_VALUE_0={KEY}']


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

    def run_(self, *args, key=KEY):
        env = {'BOSUN_UNATTENDED_KEY': key} if key else {}
        if not key:
            self.env.pop('BOSUN_UNATTENDED_KEY', None)
        r = self.bosun(*args, env=env)
        return r.returncode, r.stdout, r.stderr

    def queued(self):
        return self.read('queued').splitlines()

    # ---- bosun plan ----

    def test_with_the_key_the_planner_is_said_unattended(self):
        self.assertEqual(self.run_('plan', '-n', '796'),
                         (0, f'would: queue in plans: window plan-796, wb start planner person-wait --unattended, with '
                             f'the key {KEY}, in {self.checkout}\n', ''))

    def test_without_it_the_planner_is_as_before(self):
        self.assertEqual(self.run_('plan', '-n', '796', key=None),
                         (0, f'would: queue in plans: window plan-796, wb start planner person-wait, in {self.checkout}\n',
                          ''))

    def test_with_the_key_the_round_is_queued_with_it(self):
        rc, out, err = self.run_('plan', '796')
        self.assertEqual((rc, err), (0, ''))
        self.assertEqual(self.queued()[-4:], ['run-plan', 'plan-796', 'person-wait', KEY])
        self.assertIn('queued in plans as p9: window plan-796, wb start planner person-wait --unattended', out)

    def test_without_it_the_round_is_queued_as_before(self):
        self.assertEqual(self.run_('plan', '796', key=None)[0], 0)
        self.assertEqual(self.queued()[-3:], ['run-plan', 'plan-796', 'person-wait'])
        self.assertNotIn(KEY, self.queued())

    # ---- bosun role ----

    def test_a_coder_round_is_said_unattended(self):
        self.assertEqual(self.run_('role', '-n', 'coder', '796'),
                         (0, f'would: queue in sessions: window coder-796 on buildhost, wb start coder person-wait '
                             f'--unattended, with the key {KEY}, in {self.checkout}\n', ''))

    def test_a_coder_round_is_queued_in_the_sessions_queue_on_this_machine(self):
        rc, out, err = self.run_('role', 'coder', '796')
        self.assertEqual((rc, err), (0, ''))
        q = self.queued()
        self.assertEqual(q[1:6], ['run-session', '--on', 'buildhost', 'coder-796', '--'])
        self.assertEqual(q[6], 'exec')   # its window ends with the round, and the job with it
        self.assertEqual(q[-9:], GIT_CONFIG + ['wb', 'start', 'coder', 'person-wait', '--unattended'])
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

    def refused(self, rc, says, *args, key=KEY):
        got, out, err = self.run_(*args, key=key)
        self.assertEqual((got, out), (rc, ''), err)
        self.assertIn(says, err)
        self.assertEqual((self.queued(), self.taken_in()), ([], []))

    def test_the_tester_is_a_persons_gate(self):
        self.refused(1, '#758', 'role', 'tester', '796')

    def test_without_the_key_a_role_is_refused(self):
        self.refused(1, 'BOSUN_UNATTENDED_KEY', 'role', 'coder', '796', key=None)
        self.refused(1, '#65', 'role', 'coder', '796', key=None)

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


# wb as the round's: the plans, two that hold github 20 and 21; a start says what it was asked and with which config of
# git, then runs until the file round-ends holds its status, and says on standard error what the file round-says holds.
WB = '''#!/bin/sh
case "$1 $2" in
  "plan list") printf '20-some-plan\\n21-other-plan\\n'; exit 0 ;;
  "plan show") printf 'plan abc\\njob 1: %040d  from github %s  kept  level public\\n\\n' 0 "${3%%-*}"; exit 0 ;;
esac
env | grep '^GIT_CONFIG' | sort > "$BOSUN_ROOT/git-config.part"; mv "$BOSUN_ROOT/git-config.part" "$BOSUN_ROOT/git-config"
echo "wb $*" > "$BOSUN_ROOT/wb-ran"
until [ -s "$BOSUN_ROOT/round-ends" ]; do sleep 0.1; done
[ ! -e "$BOSUN_ROOT/round-says" ] || cat "$BOSUN_ROOT/round-says" >&2
exit "$(cat "$BOSUN_ROOT/round-ends")"
'''
REFUSAL = 'wb start {}: limit: 20-some-plan waits for you: q1 asks to change the plan\'s file.\nand a second line\n'


@unittest.skipUnless(test_session_window.TMUX, 'tmux is not installed')
class Rounds(test_session_window.Real):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        p = os.path.join(cls.bin, 'wb')
        with open(p, 'w') as f:
            f.write(WB)
        os.chmod(p, 0o755)

    def setUp(self):
        super().setUp()
        self.env['BOSUN_UNATTENDED_KEY'] = KEY

    def put(self, name, text):
        with open(os.path.join(self.root, name), 'w') as f:
            f.write(text)

    def read(self, name):
        try:
            with open(os.path.join(self.root, name)) as f:
                return f.read()
        except OSError:
            return ''

    def queue(self, *words, letter):
        r = self.bosun(*words)
        self.assertEqual(r.returncode, 0, r.stderr)
        line = [x for x in r.stdout.splitlines() if x.startswith('queued in ')]
        self.assertEqual(len(line), 1, r.stdout)
        return int(line[0].split(f' as {letter}', 1)[1].split(':', 1)[0])

    def git_config(self):
        return self.read('git-config').splitlines()

    def test_an_unattended_planner_ends_by_itself_and_the_next_plan_starts(self):
        first = self.queue('plan', '20', letter='p')
        self.assertEqual(self.ran('wb-ran', first, 'plans'), 'wb start planner 20-some-plan --unattended\n')
        self.assertEqual(self.git_config(), [x for x in GIT_CONFIG[1:]])
        self.assertFalse(os.path.exists(os.path.join(self.root, '.gitconfig')))   # nothing written to git's config
        second = self.queue('plan', '21', letter='p')
        self.assertEqual(self.listing('plans')[second][0], 'queued')
        os.unlink(os.path.join(self.root, 'wb-ran'))
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(first, 'plans'), '0')
        self.until(lambda: self.read('wb-ran') == 'wb start planner 21-other-plan --unattended\n')

    def test_without_the_key_the_planner_is_as_before(self):
        del self.env['BOSUN_UNATTENDED_KEY']
        job = self.queue('plan', '20', letter='p')
        self.assertEqual(self.ran('wb-ran', job, 'plans'), 'wb start planner 20-some-plan\n')
        self.assertEqual(self.git_config(), [])
        self.put('round-ends', '0\n')
        self.assertEqual(self.exit_of(job, 'plans'), '0')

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
        time.sleep(1)
        self.assertEqual(list(self.listing('plans')), [job])   # never queued again

    def test_a_coder_round_runs_unattended_and_its_job_ends_with_it(self):
        job = self.queue('role', 'coder', '20', letter='s')
        self.assertEqual(self.ran('wb-ran', job), 'wb start coder 20-some-plan --unattended\n')
        self.assertEqual(self.git_config(), [x for x in GIT_CONFIG[1:]])
        self.assertFalse(os.path.exists(os.path.join(self.root, '.gitconfig')))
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
        time.sleep(1)
        self.assertEqual(list(self.listing()), [job])   # never queued again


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
