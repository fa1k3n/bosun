"""The trackers (#132): where work is queued from, each with its kind, what is queued, its brief, its bot and the
repositories its work is built in. web/trackers.py is the one reader of their file, ~/.config/bosun/trackers (BOSUN_CONFIG
for the folder); bosun, the watcher and the page ask it. A tracker's command is what its sessions run (#143): Bosun
supplies none. These tests read and write a folder of their
own; nothing of the network is asked."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from helpers import WEB

import trackers  # noqa: E402

PROG = os.path.join(WEB, 'trackers.py')


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='bosun-trackers-')
        self.env = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.dir, 'BOSUN_BOT': 'the-bot'})
        self.env.start()
        os.environ.pop('BOSUN_REPO', None)

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir)

    def file(self, text):
        with open(os.path.join(self.dir, 'trackers'), 'w') as f:
            f.write(text)

    def text(self):
        with open(os.path.join(self.dir, 'trackers')) as f:
            return f.read()

    def run_(self, *args, env=None):
        return subprocess.run([sys.executable, PROG, *args], env={**os.environ, **(env or {})}, capture_output=True,
                              text=True, timeout=30)


class File(Base):
    def test_with_no_file_there_is_one_tracker_as_bosun_was(self):
        ts, problems = trackers.read()
        self.assertEqual(problems, [])
        self.assertEqual(len(ts), 1)
        t = ts[0]
        self.assertEqual((t['name'], t['kind'], t['tracker'], t['label'], t['bot']),
                         ('watchbill', 'github', 'fa1k3n/watchbill', 'issue', 'the-bot'))
        self.assertEqual(t['builds_in'], ['fa1k3n/watchbill'])
        self.assertEqual((t['issues'], t['reviews']), (True, True))
        self.assertEqual(t['brief'], os.path.join(self.dir, 'enqueue.md'))
        self.assertEqual(t['needs'], '')
        self.assertEqual(t['command'], '')   # no default: Bosun supplies no command

    def test_with_no_file_the_tracker_is_bosun_repo_where_it_is_set(self):
        with mock.patch.dict(os.environ, {'BOSUN_REPO': 'example/repo'}):
            self.assertEqual(trackers.read()[0][0]['tracker'], 'example/repo')

    def test_each_key_and_its_defaults(self):
        self.file('bosun.kind=github\nbosun.tracker=fa1k3n/bosun\n'
                  'vsc.tracker=fa1k3n/watchbill-vscode\nvsc.builds_in=fa1k3n/watchbill-vscode,fa1k3n/watchbill\n'
                  'vsc.bot=other-bot\nvsc.issues=off\nvsc.reviews=off\nvsc.brief=/srv/vsc.md\n'
                  'vsc.needs=podman,claude\nvsc.label=vsc\nvsc.command=my-agent --brief {brief} "#{n} of {repo}"\n')
        ts, problems = trackers.read()
        self.assertEqual(problems, [])
        b, v = ts
        self.assertEqual((b['name'], b['label'], b['bot'], b['builds_in'], b['brief']),
                         ('bosun', 'bosun', 'the-bot', ['fa1k3n/bosun'], os.path.join(self.dir, 'briefs', 'bosun.md')))
        self.assertEqual((b['issues'], b['reviews'], b['command']), (True, True, ''))
        self.assertEqual((v['bot'], v['builds_in'], v['brief'], v['needs'], v['label']),
                         ('other-bot', ['fa1k3n/watchbill-vscode', 'fa1k3n/watchbill'], '/srv/vsc.md', 'podman,claude',
                          'vsc'))
        self.assertEqual((v['issues'], v['reviews']), (False, False))
        self.assertEqual(v['command'], 'my-agent --brief {brief} "#{n} of {repo}"')

    def test_a_brief_not_from_the_root_is_in_the_config_folder(self):
        self.file('bosun.tracker=fa1k3n/bosun\nbosun.brief=briefs/b.md\n')
        self.assertEqual(trackers.read()[0][0]['brief'], os.path.join(self.dir, 'briefs', 'b.md'))

    def test_the_order_of_the_file_is_the_order_of_the_trackers(self):
        self.file('b.tracker=x/b\na.tracker=x/a\nb.issues=off\n')
        self.assertEqual([t['name'] for t in trackers.read()[0]], ['b', 'a'])

    def test_each_refusal_says_why(self):
        for key, value, why in (
                ('kind', 'jira', 'kind: github (others come later)'),
                ('tracker', 'nope', 'tracker: owner/name'),
                ('builds_in', 'a/b,c', 'builds_in: owner/name, between commas'),
                ('bot', 'a bot', 'bot: an account, of letters, digits and dashes'),
                ('issues', 'yes', 'issues: on or off'),
                ('reviews', '1', 'reviews: on or off'),
                ('mate', 'on', 'no key mate'),
                ('command', '', 'command: one line'),
                ('command', '-', 'command: one line'),
                ('command', 'a\tb', 'command: one line'),
                ('brief', '../x.md', 'brief: a file, from / or in the config folder, with no ..'),
                ('needs', 'a;b', 'needs: words of letters, digits, spaces, dots, dashes, between commas'),
                ('label', 'Issue', 'label: [a-z0-9-]+, starting with a letter or digit'),
                ('label', 'plan', 'label: plan is taken (plan, wb, home)'),
                ('colour', 'red', 'no key colour')):
            with self.subTest(key=key, value=value):
                self.assertTrue((trackers.refusal(key, value) or '').startswith(why), trackers.refusal(key, value))

    def test_a_tracker_with_a_bad_line_is_left_out_whole_and_said(self):
        # a bad line could be a switch turned off: the tracker is not watched at all, rather than with it on
        self.file('good.tracker=x/good\nbad.tracker=x/bad\nbad.issues=of\n')
        ts, problems = trackers.read()
        self.assertEqual([t['name'] for t in ts], ['good'])
        self.assertEqual(problems, ['tracker bad is left out: line 3: issues: on or off, not of'])

    def test_a_tracker_with_no_tracker_is_left_out(self):
        self.file('a.issues=off\n')
        ts, problems = trackers.read()
        self.assertEqual(ts, [])
        self.assertEqual(problems, ['tracker a is left out: it has no tracker=<owner/name>'])

    def test_a_label_or_a_tracker_twice_leaves_out_the_later(self):
        self.file('a.tracker=x/a\nb.tracker=x/b\nb.label=a\nc.tracker=x/a\n')
        ts, problems = trackers.read()
        self.assertEqual([t['name'] for t in ts], ['a'])
        self.assertEqual(problems, ['tracker b is left out: its label a is tracker a\'s',
                                    'tracker c is left out: github x/a is tracker a\'s'])

    def test_a_line_that_is_no_setting_is_said(self):
        self.file('# a comment\n\nnonsense\na.tracker=x/a\n')
        ts, problems = trackers.read()
        self.assertEqual([t['name'] for t in ts], ['a'])
        self.assertEqual(problems, ['line 3: not <name>.<key>=<value>'])


class Queries(Base):
    def setUp(self):
        super().setUp()
        self.file('watchbill.tracker=fa1k3n/watchbill\nwatchbill.label=issue\nwatchbill.brief=enqueue.md\n'
                  'bosun.tracker=fa1k3n/bosun\nbosun.needs=podman\n'
                  'vsc.tracker=fa1k3n/watchbill-vscode\nvsc.builds_in=fa1k3n/watchbill-vscode,fa1k3n/bosun\n'
                  'vsc.bot=vsc-bot\n'
                  'quiet.tracker=fa1k3n/quiet\n')
        self.ts = trackers.read()[0]

    def test_the_tracker_of_a_session(self):
        for name, want in (('issue-798', ('watchbill', 798)), ('bosun-12', ('bosun', 12)), ('vsc-3', ('vsc', 3))):
            t, n = trackers.of_session(self.ts, name)
            self.assertEqual((t['name'], n), want)
        for name in ('issue-x', 'plan-3', 'vsc', 'look-727', 'issue-12/suite', 'bosun-12a'):
            self.assertEqual(trackers.of_session(self.ts, name), (None, None), name)

    def test_an_issue_is_found_by_its_number_its_trackers_name_or_its_repository(self):
        for word, want in (('798', ('watchbill', 798)), ('bosun#12', ('bosun', 12)),
                           ('fa1k3n/watchbill-vscode#3', ('vsc', 3)), ('watchbill#5', ('watchbill', 5))):
            t, n = trackers.find(self.ts, word)
            self.assertEqual((t['name'], n), want, word)

    def test_an_issue_of_no_tracker_is_refused_with_why(self):
        for word, why in (('nobody#3', 'no tracker nobody (bosun tracker lists them)'),
                          ('x/y#3', 'no tracker of x/y (bosun tracker lists them)'),
                          ('bosun#x', 'an issue is <n>, <name>#<n> or <owner/name>#<n>'),
                          ('', 'an issue is <n>, <name>#<n> or <owner/name>#<n>')):
            self.assertEqual(trackers.find(self.ts, word), (None, why), word)

    def test_a_number_alone_needs_a_tracker_labelled_issue(self):
        self.file('bosun.tracker=fa1k3n/bosun\n')
        self.assertEqual(trackers.find(trackers.read()[0], '12'),
                         (None, 'no tracker is labelled issue; name one: <name>#12'))

    def test_the_main_tracker_is_the_one_labelled_issue(self):
        self.assertEqual(trackers.main_of(self.ts)['name'], 'watchbill')
        self.file('bosun.tracker=fa1k3n/bosun\n')
        self.assertIsNone(trackers.main_of(trackers.read()[0]))


class Program(Base):
    def test_watch_gives_the_watcher_a_line_a_tracker(self):
        self.file('watchbill.tracker=fa1k3n/watchbill\nwatchbill.label=issue\nwatchbill.brief=/b/enqueue.md\n'
                  'vsc.tracker=fa1k3n/watchbill-vscode\nvsc.builds_in=fa1k3n/watchbill-vscode,fa1k3n/bosun\n'
                  'vsc.reviews=off\nvsc.needs=podman,claude\nvsc.command=my-agent {brief}\n')
        r = self.run_('watch')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            '\t'.join(['watchbill', 'issue', 'github', 'fa1k3n/watchbill', 'the-bot', 'on', 'on', '/b/enqueue.md',
                       '-', '-', 'fa1k3n/watchbill']),
            '\t'.join(['vsc', 'vsc', 'github', 'fa1k3n/watchbill-vscode', 'the-bot', 'on', 'off',
                       os.path.join(self.dir, 'briefs', 'vsc.md'), 'my-agent {brief}', 'podman,claude',
                       'fa1k3n/watchbill-vscode fa1k3n/bosun'])])

    def test_why_says_what_is_left_out(self):
        self.file('a.tracker=x/a\na.kind=jira\n')
        r = self.run_('why')
        self.assertEqual(r.stdout, 'tracker a is left out: line 2: kind: github (others come later), not jira\n')

    def test_find_and_job_and_main_for_bosun(self):
        self.file('watchbill.tracker=fa1k3n/watchbill\nwatchbill.label=issue\nwatchbill.brief=/b/enqueue.md\n'
                  'bosun.tracker=fa1k3n/bosun\nbosun.command=my-agent --brief {brief}\n')
        r = self.run_('find', 'bosun#12')
        self.assertEqual(r.stdout, '\t'.join(['bosun', '12', 'fa1k3n/bosun', 'the-bot',
                                              os.path.join(self.dir, 'briefs', 'bosun.md'), '-', 'bosun',
                                              'my-agent --brief {brief}']) + '\n')
        r = self.run_('find', 'watchbill#1')   # no command: - in its place
        self.assertTrue(r.stdout.endswith('\twatchbill\t-\n'), r.stdout)
        r = self.run_('find', 'x#1')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (2, '', 'no tracker x (bosun tracker lists them)\n'))
        r = self.run_('job', 'issue-798')
        self.assertEqual(r.stdout, 'issue\t798\tfa1k3n/watchbill\tthe-bot\twatchbill\n')
        self.assertEqual(self.run_('job', 'look-727').returncode, 1)
        self.assertEqual(self.run_('main').stdout, 'fa1k3n/watchbill\tthe-bot\n')

    def test_list_says_each_tracker_on_a_line(self):
        self.file('watchbill.tracker=fa1k3n/watchbill\nwatchbill.label=issue\nwatchbill.brief=/b/enqueue.md\n'
                  'vsc.tracker=fa1k3n/watchbill-vscode\nvsc.issues=off\nvsc.reviews=off\nvsc.brief=/b/vsc.md\n'
                  'vsc.command=my-agent --brief {brief}\n')
        r = self.run_('list')
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[0].split(), ['NAME', 'KIND', 'TRACKER', 'BUILDS', 'IN', 'QUEUES', 'BRIEF', 'COMMAND'])
        self.assertEqual(lines[1].split(), ['watchbill', 'github', 'fa1k3n/watchbill', 'fa1k3n/watchbill',
                                            'issues,reviews', '/b/enqueue.md', '(none:', 'bosun', 'tracker', 'set',
                                            'watchbill', 'command=...)'])
        self.assertEqual(lines[2].split(), ['vsc', 'github', 'fa1k3n/watchbill-vscode', 'fa1k3n/watchbill-vscode',
                                            'nothing', '/b/vsc.md', 'my-agent', '--brief', '{brief}'])

    def test_add_writes_the_tracker_and_the_one_there_by_default(self):
        r = self.run_('add', 'fa1k3n/Watchbill-VSCode')
        self.assertEqual(r.returncode, 0, r.stderr)
        p = os.path.join(self.dir, 'trackers')
        self.assertEqual(r.stdout.splitlines()[0], f'added tracker watchbill-vscode (github fa1k3n/Watchbill-VSCode) to {p}')
        ts = trackers.read()[0]
        self.assertEqual([(t['name'], t['tracker'], t['label']) for t in ts],
                         [('watchbill', 'fa1k3n/watchbill', 'issue'),
                          ('watchbill-vscode', 'fa1k3n/Watchbill-VSCode', 'watchbill-vscode')])
        self.assertEqual(ts[0]['brief'], os.path.join(self.dir, 'enqueue.md'))   # the default kept as it was

    def test_add_with_a_name_and_its_brief_said_where_it_is_missing(self):
        r = self.run_('add', 'fa1k3n/bosun', 'b')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'its brief {self.dir}/briefs/b.md is not there: nothing is queued from it until it is',
                      r.stdout)

    def test_add_refuses_a_name_a_label_or_a_repository_there(self):
        self.file('watchbill.tracker=fa1k3n/watchbill\nwatchbill.label=issue\nbosun.tracker=fa1k3n/bosun\n'
                  'x.tracker=fa1k3n/x\nx.label=other\n')
        before = self.text()
        for args, code, why in ((('fa1k3n/bosun', 'b2'), 1, 'bosun tracker add: github fa1k3n/bosun is tracker bosun\'s'),
                                (('other/bosun',), 1, 'bosun tracker add: there is a tracker bosun already'),
                                (('other/other',), 1, 'bosun tracker add: the label other is tracker x\'s'),
                                (('nope',), 2, 'bosun tracker add: nope is not owner/name'),
                                (('a/b', 'Bad'), 2, 'bosun tracker add: a name is [a-z0-9-]+, not Bad'),
                                (('a/plan',), 2, 'bosun tracker add: label: plan is taken (plan, wb, home)')):
            with self.subTest(args=args):
                r = self.run_('add', *args)
                self.assertEqual((r.returncode, r.stderr.strip()), (code, why))
                self.assertEqual(self.text(), before)

    def test_set_changes_a_tracker_and_refuses_a_bad_value(self):
        self.file('bosun.tracker=fa1k3n/bosun\n')
        r = self.run_('set', 'bosun', 'issues=off', 'needs=podman', 'command=my-agent --brief {brief}')
        p = os.path.join(self.dir, 'trackers')
        self.assertEqual((r.returncode, r.stdout),
                         (0, f'set bosun issues=off needs=podman command=my-agent --brief {{brief}} in {p}\n'))
        t = trackers.read()[0][0]
        self.assertEqual((t['issues'], t['needs'], t['command']), (False, 'podman', 'my-agent --brief {brief}'))
        before = self.text()
        for args, code in ((('bosun', 'issues=maybe'), 2), (('bosun', 'colour=red'), 2), (('bosun', 'mate=on'), 2), (('nobody', 'issues=on'), 2),
                           (('bosun',), 2)):
            r = self.run_('set', *args)
            self.assertEqual(r.returncode, code, args)
            self.assertEqual(self.text(), before)

    def test_set_refuses_a_label_that_clashes(self):
        self.file('a.tracker=x/a\nb.tracker=x/b\n')
        r = self.run_('set', 'b', 'label=a')
        self.assertEqual((r.returncode, r.stderr), (1, 'bosun tracker set: the label a is tracker a\'s\n'))

    def test_remove_is_refused_while_a_session_of_the_tracker_is_queued_or_running(self):
        self.file('watchbill.tracker=fa1k3n/watchbill\nwatchbill.label=issue\nbosun.tracker=fa1k3n/bosun\n')
        r = self.run_('remove', 'bosun', env={'BOSUN_ACTIVE': 's47:issue-3 s48:bosun-12 s49:bosun-x'})
        self.assertEqual((r.returncode, r.stderr),
                         (1, 'bosun tracker remove: bosun has s48 bosun-12 queued or running; remove it when they have ended\n'))
        r = self.run_('remove', 'bosun', env={'BOSUN_ACTIVE': 's47:issue-3'})
        p = os.path.join(self.dir, 'trackers')
        self.assertEqual((r.returncode, r.stdout), (0, f'removed tracker bosun from {p}\n'))
        self.assertEqual([t['name'] for t in trackers.read()[0]], ['watchbill'])


class Migrate(Base):
    """BOSUN_DELEGATE_REPOS was the First Mate's, which left Bosun (#143): only BOSUN_REPO becomes a tracker."""
    def test_the_repository_becomes_the_tracker_labelled_issue_and_it_needs_a_command(self):
        r = self.run_('migrate', 'example/watchbill')
        self.assertEqual(r.returncode, 0, r.stderr)
        p = os.path.join(self.dir, 'trackers')
        self.assertEqual(r.stdout, f'wrote {p}: watchbill (queues issues and reviews once it has a command: '
                                   f'bosun tracker set watchbill command=...)\n')
        ts = trackers.read()[0]
        self.assertEqual([(t['name'], t['tracker'], t['label'], t['issues'], t['reviews'], t['command']) for t in ts],
                         [('watchbill', 'example/watchbill', 'issue', True, True, '')])
        self.assertEqual(ts[0]['brief'], os.path.join(self.dir, 'enqueue.md'))
        self.assertNotIn('mate', self.text())

    def test_a_file_there_is_left_as_it_is(self):
        self.file('a.tracker=x/a\n')
        r = self.run_('migrate', 'example/repo')
        self.assertEqual((r.returncode, r.stdout), (0, ''))
        self.assertEqual(self.text(), 'a.tracker=x/a\n')


if __name__ == '__main__':
    unittest.main()
