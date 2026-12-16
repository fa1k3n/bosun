"""bosun plan (#144): the plan that holds an issue is found from what wb says (wb plan list, wb plan show), never
from its refs; an issue in no plan is taken in by wb plan -b <plan> --from github <n>; a plan given, by its name or
a prefix of its hash, takes nothing in. wb, gh and task-spooler are stand-ins; wb's write what they were asked to a file."""
import os
import subprocess
import unittest

from helpers import REPO
from test_backends_bosun import Base

WAIT = '90cc52365c04f7770f958b1517e28ff2aa333770'
VIEW = '0666b5b672579910cbc5282b4ea4e5cb50a062de'
NAMELESS = '1234567890abcdef1234567890abcdef12345678'
WB = '''#!/bin/sh
echo "wb $*" >> "$BOSUN_ROOT/wb-asked"
cd "$BOSUN_CHECKOUT" || exit 1
case "$1 $2" in
  "plan list") cat list-err >&2 2>/dev/null; cat list 2>/dev/null; exit "$(cat list-exit 2>/dev/null || echo 0)" ;;
  "plan show") [ ! -e "refused-$3" ] || { cat "refused-$3" >&2; exit 1; }
    for f in "show-$3" "show-$3"*; do
      if [ -e "$f" ] && { [ "$f" = "show-$3" ] || [ ${#3} -ge 7 ]; }; then cat "$f"; exit 0; fi
    done
    echo "wb plan show: limit: there is no plan $3. wb plan list lists the plans. Nothing written." >&2; exit 1 ;;
  "plan -b") exit "$(cat plan-exit 2>/dev/null || echo 0)" ;;
  "status --format") echo '{"format":1,"kind":"repository"}' ;;   # every plan done: wb status lists none of them
  *) echo "wb: '$1' is not a command" >&2; exit 2 ;;
esac
'''
GH = '#!/bin/sh\ncase "$1 $2" in "issue view") echo "The plan is of a Quick brown fox, jumping" ;; *) exit 1 ;; esac\n'


class Plan(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, text in (('wb', WB), ('gh', GH)):
            with open(os.path.join(cls.bin, name), 'w') as f:
                f.write(text)

    def setUp(self):
        super().setUp()
        self.plans((WAIT, 'person-wait', [796, 799]), (VIEW, '827-view-builds', [827]))

    def plans(self, *plans):
        for number, name, issues in plans:
            # as wb 0.14.1 prints it: the jobs, the file's state, a blank line, then the plan's file
            show = f'plan {number[:12]}\n' + ''.join(
                f'job {k}: {i:040x}  from github {i}  kept  level public  by A Person <a@example.org>  2026-12-14T05:34:35Z\n'
                for k, i in enumerate(issues, 1)) + (
                "state: accepted\n\nrequirements:\n  - text: 'x'\n"
                f'job 1: {555:040x}  from github 555  kept  level public\n')
            for word in (number, name):
                if word:
                    self.write(os.path.join(self.checkout, 'show-' + word), show)
        # the word that names each plan alone: its name, else 12 digits of its hash
        self.say('list', ''.join((name or number[:12]) + '\n' for number, name, _ in plans))

    def say(self, name, text):
        self.write(os.path.join(self.checkout, name), text)

    def plan(self, *args):
        r = subprocess.run([os.path.join(REPO, 'bosun'), 'plan', *args], env=self.env, capture_output=True, text=True,
                           timeout=60)
        return r.returncode, r.stdout, r.stderr

    def read(self, name):
        try:
            with open(os.path.join(self.root, name)) as f:
                return f.read()
        except OSError:
            return ''

    def would(self, n, p):
        return f'would: queue in plans: window plan-{n}, wb start planner {p}, in {self.checkout}\n'

    def taken_in(self):
        return [x for x in self.read('wb-asked').splitlines() if x.startswith(('wb plan -b', 'wb add'))]

    def test_a_plan_given_by_a_prefix_of_its_hash_is_started_and_nothing_more(self):
        self.assertEqual(self.plan('-n', '796', '90cc523'), (0, self.would(796, '90cc523'), ''))

    def test_a_plan_given_by_its_name_is_started_and_nothing_more(self):
        self.assertEqual(self.plan('-n', '796', 'person-wait'), (0, self.would(796, 'person-wait'), ''))

    def test_the_plan_that_holds_the_issue_is_found(self):
        self.assertEqual(self.plan('-n', '799'), (0, self.would(799, 'person-wait'), ''))

    def test_a_plan_with_no_name_is_found_by_its_hash(self):
        self.plans((NAMELESS, None, [31]))
        self.assertEqual(self.plan('-n', '31'), (0, self.would(31, NAMELESS[:12]), ''))

    def test_an_issue_in_no_plan_is_taken_in_by_wb_plan(self):
        name = '811-plan-quick-brown'
        self.assertEqual(self.plan('-n', '811'),
                         (0, f'would: wb plan -b {name} --from github 811\n' + self.would(811, name), ''))
        self.assertEqual(self.taken_in(), [])

    def test_a_number_that_begins_another_is_not_that_issue(self):
        self.assertIn('would: wb plan -b 79-plan-quick-brown --from github 79\n', self.plan('-n', '79')[1])

    def test_a_line_of_the_plans_file_is_no_job(self):
        self.assertIn('would: wb plan -b 555-plan-quick-brown --from github 555\n', self.plan('-n', '555')[1])

    def test_run_it_takes_the_issue_in_once_and_queues_the_round(self):
        rc, out, err = self.plan('811')
        self.assertEqual((rc, err), (0, ''))
        self.assertEqual(self.taken_in(), ['wb plan -b 811-plan-quick-brown --from github 811'])
        self.assertEqual(self.read('queued').splitlines()[-3:], ['run-plan', 'plan-811', '811-plan-quick-brown'])
        self.assertIn('queued in plans as p9: window plan-811, wb start planner 811-plan-quick-brown', out)

    def test_run_on_a_plan_that_holds_it_takes_nothing_in(self):
        self.assertEqual(self.plan('796')[0], 0)
        self.assertEqual(self.taken_in(), [])
        self.assertEqual(self.read('queued').splitlines()[-3:], ['run-plan', 'plan-796', 'person-wait'])

    def test_an_intake_wb_refuses_queues_nothing(self):
        self.write(os.path.join(self.checkout, 'plan-exit'), '1\n')
        self.assertEqual(self.plan('811')[0], 1)
        self.assertEqual(self.taken_in(), ['wb plan -b 811-plan-quick-brown --from github 811'])
        self.assertEqual(self.read('queued'), '')

    def test_a_new_plan_for_an_issue_another_plan_holds_is_refused(self):
        rc, out, err = self.plan('796', '796-again')
        self.assertEqual((rc, out), (1, ''))
        self.assertIn('person-wait', err)
        self.assertEqual((self.taken_in(), self.read('queued')), ([], ''))

    def test_an_issue_two_plans_hold_asks_for_the_plan(self):
        self.plans((WAIT, 'person-wait', [796]), (VIEW, '796-again', [796]))
        rc, out, err = self.plan('-n', '796')
        self.assertEqual((rc, out), (1, ''))
        self.assertIn('person-wait', err)
        self.assertIn('796-again', err)

    def test_a_hash_that_is_no_plan_is_refused(self):
        rc, out, err = self.plan('-n', '811', '90cc524')
        self.assertEqual((rc, out), (1, ''))
        self.assertIn('90cc524', err)

    def refused(self, says, *args):
        rc, out, err = self.plan(*args)
        self.assertEqual((rc, out), (1, ''))
        self.assertIn(says, err)
        self.assertEqual((self.taken_in(), self.read('queued')), ([], ''))

    def test_where_wb_does_not_say_its_plans_nothing_is_taken_in(self):
        self.say('list', '')
        self.say('list-exit', '1\n')
        self.refused('wb plan list', '811')

    def test_a_ref_wb_passes_over_is_not_taken_as_no_plan(self):
        self.say('list-err', 'wb plan list: passed over, as not plans: refs/watchbill/plans/811-old.\n')
        self.refused('refs/watchbill/plans/811-old', '811')
        self.assertIn('wb plan -b 811-plan-quick-brown --from github 811', self.plan('811')[2])   # the way on

    def test_a_ref_wb_passes_over_does_not_stop_a_plan_that_is_found(self):
        self.say('list-err', 'wb plan list: passed over, as not plans: refs/watchbill/plans/811-old.\n')
        rc, out, _ = self.plan('-n', '796')
        self.assertEqual((rc, out), (0, self.would(796, 'person-wait')))

    def test_a_plan_wb_does_not_show_is_not_taken_as_one_without_the_issue(self):
        self.say('refused-827-view-builds', 'wb plan show: limit: not read.\n')
        self.refused('827-view-builds', '811')

    def test_a_word_that_names_two_plans_is_refused_in_wbs_words(self):
        self.say('refused-5-a', 'wb plan show: limit: 5-a names 2 plans: 90cc52365c04, 0666b5b67257.\n')
        self.refused('5-a names 2 plans', '5', '5-a')

    def test_a_plan_given_that_does_not_hold_the_issue_is_started_and_that_is_said(self):
        rc, out, err = self.plan('-n', '811', '90cc523')
        self.assertEqual((rc, out), (0, self.would(811, '90cc523')))
        self.assertIn('90cc523 does not hold github 811', err)

    def test_no_line_of_bosun_reads_the_old_records(self):
        with open(os.path.join(REPO, 'bosun')) as f:
            lines = f.read().splitlines()
        old = ('job.yml', 'plan.yml', 'refs/watchbill/jobs', 'wb add')
        self.assertEqual([x for x in lines if any(o in x for o in old)], [])


del Base   # its tests, where it has any, run in its own module


if __name__ == '__main__':
    unittest.main()
