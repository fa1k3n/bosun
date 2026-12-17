"""The transcripts of a session of any repository (#170): found in the folder of the path it was started in, which its
command says, else in every folder of ~/.claude/projects, and each counted for its own session and not for another."""
import json
import os
import re
import shutil
import tempfile
import time
import unittest
from unittest import mock

import helpers
from helpers import server

CHECKOUT = '/home/user/Documents/github/watchbill'
MATE = '/home/user/Documents/github/first-mate'
CLONE = '/var/tmp/170-bosun'
START = int(time.time()) - 3600


def stamp(t):
    return time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(t))


def name(path):
    return re.sub(r'[^A-Za-z0-9]', '-', path)


def session_cmd(label, line):
    return f'/home/user/.local/bin/bosun run-session {label} -- {line}'


def job(ident, label, cmd, start=START, queue='sessions', state='finished'):
    return {'queue': queue, 'id': ident, 'label': label, 'state': state, 'cmd': cmd, 'start': start, 'end': start + 600,
            'exit': '0', 'run': 600, 'enqueued': start, 'exit_status': None}


class Anywhere(unittest.TestCase):
    def setUp(self):
        self.projects = tempfile.mkdtemp(prefix='bosun-test-projects-')
        self.addCleanup(shutil.rmtree, self.projects)
        for p in (mock.patch.object(server, 'CHECKOUT', CHECKOUT), mock.patch.dict(os.environ, {'HOME': '/home/user'})):
            p.start()
            self.addCleanup(p.stop)

    def write(self, path, sid, at, output, sub=False):
        """A transcript of a session started in path, its first line at the time given."""
        d = os.path.join(self.projects, name(path))
        if sub:
            d = os.path.join(d, sid, 'subagents')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, ('agent-a1' if sub else sid) + '.jsonl'), 'w') as f:
            f.write(json.dumps({'timestamp': stamp(at), 'sessionId': sid, 'message': {
                'model': 'claude-opus-5-5', 'usage': {'input_tokens': 0, 'cache_creation_input_tokens': 0,
                                                      'cache_read_input_tokens': 0, 'output_tokens': output}}}) + '\n')

    def tokens(self):
        t = server.Tokens(self.projects, every=True)
        t.scan()
        return t

    def matched(self, sessions=(), plans=(), logged=(), remote=()):
        with mock.patch.object(server, 'elsewhere', lambda: set(remote)):
            return server.transcripts_of(sessions, plans, logged, self.tokens().summary()[1])


class Found(Anywhere):
    def test_in_another_projects_folder_and_in_a_clone_under_var_tmp(self):
        # three sessions at the same second: only the folder tells them apart
        self.write(CHECKOUT, 'wb', START + 15, 1)
        self.write(MATE, 'mate', START + 16, 10)
        self.write(CLONE, 'clone', START + 17, 100)
        got = self.matched([
            job(1, 'bosun-170', session_cmd('bosun-170', f'sh -c cd {CLONE} && claude "Read it."')),
            job(2, 'fm-3', session_cmd('fm-3', 'sh -c cd ~/Documents/github/first-mate && claude "Read it."')),
            job(3, 'issue-9', session_cmd('issue-9', 'sh -c cd ~/Documents/github/watchbill && claude "Read it."'))])
        self.assertEqual(got, {('sessions', 1): 'clone', ('sessions', 2): 'mate', ('sessions', 3): 'wb'})

    def test_a_session_whose_folder_is_known_takes_no_other_folders(self):
        self.write(MATE, 'mate', START + 15, 10)
        self.assertEqual(self.matched([job(1, 'issue-9', session_cmd(
            'issue-9', 'sh -c cd ~/Documents/github/watchbill && claude'))]), {})

    def test_where_the_folder_is_not_known_every_folder_is_looked_in(self):
        self.write(CLONE, 'clone', START + 20, 100)
        self.write(MATE, 'old', START - 7200, 10)
        for cmd in ('', session_cmd('x', './start.sh'), session_cmd('x', 'sh -c cd "$WHERE" && claude'),
                    session_cmd('x', f'sh -c cd {MATE} && make && cd {CLONE} && claude')):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.matched([job(1, 'x', cmd)]), {('sessions', 1): 'clone'})

    def test_a_session_with_a_known_folder_is_served_before_one_without(self):
        self.write(MATE, 'mate', START + 60, 10)
        got = self.matched([job(1, 'fm-3', session_cmd('fm-3', f'sh -c cd {MATE} && claude'))],
                           logged=[job(2, 'old', '', start=START + 45)])
        self.assertEqual(got, {('sessions', 1): 'mate'})

    def test_two_started_together_in_one_folder_are_told_apart_by_their_order(self):
        # as fm-8 and bosun-153 on 2026-12-17: 9 s apart, each transcript some 2 s after its job
        self.write(MATE, 'first', START + 2, 10)
        self.write(MATE, 'second', START + 11, 100)
        cmd = f'sh -c cd {MATE} && claude'
        got = self.matched([job(2, 'fm-8', session_cmd('fm-8', cmd), start=START + 9),
                            job(1, 'bosun-153', session_cmd('bosun-153', cmd))])
        self.assertEqual(got, {('sessions', 1): 'first', ('sessions', 2): 'second'})

    def test_one_known_from_the_log_alone_is_not_put_in_order(self):
        # the log's start is that of the watcher's pass, up to minutes after the job's own: it says no order
        self.write(MATE, 'old', START + 2, 10)
        self.write(MATE, 'queue', START + 32, 100)
        got = self.matched([job(2, 'fm-8', session_cmd('fm-8', f'sh -c cd {MATE} && claude'), start=START + 30)],
                           logged=[job(1, 'fm-3', '', start=START + 90)])
        self.assertEqual(got, {('sessions', 1): 'old', ('sessions', 2): 'queue'})

    def test_two_known_from_the_log_alone_are_put_in_order(self):
        # as issue-650 and issue-725: the same passes of the watcher saw both, so their order is theirs
        self.write(CHECKOUT, 'first', START - 57, 10)
        self.write(CHECKOUT, 'second', START - 56, 100)
        got = self.matched(logged=[job(1, 'issue-650', ''), job(2, 'issue-725', '', start=START + 1)])
        self.assertEqual(got, {('sessions', 1): 'first', ('sessions', 2): 'second'})

    def test_one_that_is_sure_of_its_folder_is_served_before_one_presumed_there(self):
        self.write(CHECKOUT, 'wb', START + 14, 1)
        got = self.matched([job(1, 'x', session_cmd('x', './start.sh'), start=START + 12),
                            job(2, 'issue-9', session_cmd('issue-9', f'sh -c cd {CHECKOUT} && claude'))])
        self.assertEqual(got, {('sessions', 2): 'wb'})

    def test_one_that_is_sure_of_its_folder_is_not_put_in_order_with_one_presumed_there(self):
        self.write(CHECKOUT, 'wb', START + 7, 1)
        self.write(CHECKOUT, 'owner', START + 40, 10)
        got = self.matched([job(1, 'x', session_cmd('x', './start.sh')),
                            job(2, 'issue-9', session_cmd('issue-9', f'sh -c cd {CHECKOUT} && claude'), start=START + 5)])
        self.assertEqual(got[('sessions', 2)], 'wb')

    def test_a_transcript_that_began_before_the_job_is_not_its_own(self):
        self.write(MATE, 'owner', START - 100, 10)
        self.assertEqual(self.matched([job(1, 'fm-3', session_cmd('fm-3', f'sh -c cd {MATE} && claude'))]), {})
        self.assertEqual(self.matched(logged=[job(1, 'fm-3', '')]), {('sessions', 1): 'owner'})   # the log's start is late

    def test_a_command_that_goes_on_to_another_folder_is_not_sure_of_the_first(self):
        for rest in ('{ cd /b; claude; }', 'if true; then cd /b; fi; claude', 'pushd /b && claude', 'env -C /b claude',
                     'env --chdir=/b claude', 'claude --worktree x', 'claude -w x', 'cd; claude', 'env FOO=1 -C /b claude'):
            with self.subTest(rest=rest):
                self.assertEqual(server.started_in(job(1, 'x', session_cmd('x', f'sh -c cd /a && {rest}'))), (None, False))
        self.assertEqual(server.started_in(job(1, 'x', session_cmd('x', 'sh -c cd /a && git fetch; claude "Read /cd it."'))),
                         ('/a', True))

    def test_the_sessions_placed_on_a_backend_over_ssh(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(d + '/backends/placed')
            for f, where in (('s1.100', 'here'), ('s2.100', 'laptop'), ('s3.100', 'removed'), ('b4.100', 'laptop'),
                             ('s5.100', 'me')):
                with open(f'{d}/backends/placed/{f}', 'w') as h:
                    h.write(where + '\n')
            file = [('here', {'host': 'local'}), ('laptop', {'host': 'user@laptop'})]
            with mock.patch.object(server, 'BACKENDS_ROOT', d), mock.patch.object(server.backends, 'this_host', lambda: 'me'), \
                    mock.patch.object(server.backends, 'load', lambda: (file, True)):
                self.assertEqual(server.elsewhere(), {('sessions', 2), ('sessions', 3)})

    def test_a_command_with_no_cd_has_the_checkouts_first(self):
        self.write(CHECKOUT, 'wb', START + 60, 1)
        self.write(MATE, 'mate', START + 15, 10)
        self.assertEqual(self.matched([job(1, 'x', session_cmd('x', 'claude "Read it."'))]), {('sessions', 1): 'wb'})

    def test_a_planners_round_is_of_the_checkout(self):
        self.write(MATE, 'mate', START + 15, 10)
        j = job(1, 'plan-8', '/home/user/.local/bin/bosun run-plan plan-8 8-words', queue='plans')
        self.assertEqual(self.matched(plans=[j]), {})
        self.write(CHECKOUT, 'wb', START + 60, 1)
        self.assertEqual(self.matched(plans=[j]), {('plans', 1): 'wb'})

    def test_a_session_on_a_backend_over_ssh_has_no_transcript_here(self):
        self.write(MATE, 'mate', START + 15, 10)
        j = job(1, 'fm-3', session_cmd('fm-3', f'sh -c cd {MATE} && claude'))
        self.assertEqual(self.matched([j], remote=[('sessions', 1)]), {})

    def test_the_path_is_the_one_the_links_lead_to(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            os.mkdir(d + '/real.repo')
            os.symlink(d + '/real.repo', d + '/link')
            self.write(d + '/real.repo', 'real', START + 15, 10)
            self.assertEqual(self.matched([job(1, 'x', session_cmd('x', f'sh -c cd {d}/link && claude'))]),
                             {('sessions', 1): 'real'})


class Counted(Anywhere):
    def test_the_days_count_every_folder_and_a_subagent_its_session(self):
        now = time.time()
        self.write(CHECKOUT, 'wb', now - 60, 1)
        self.write(MATE, 'mate', now - 60, 10)
        self.write(MATE, 'mate', now - 60, 1000, sub=True)
        self.write(CLONE, 'clone', now - 60, 100)
        t = self.tokens()
        days, sessions = t.summary()
        self.assertEqual(sum(v['claude-opus-5-5'][3] for v in days.values()), 1111)
        self.assertEqual(t.window(now, 5 * 3600), {'claude-opus-5-5': 1111})
        self.assertEqual(sessions['mate']['models'], {'claude-opus-5-5': [0, 0, 0, 1010]})

    def test_one_folder_alone_where_it_is_given(self):
        """BOSUN_TRANSCRIPTS is one folder of transcripts; its name says no path, so any session may be of it."""
        self.write(MATE, 'mate', START + 15, 10)
        self.write(CLONE, 'clone', START + 15, 100)
        t = server.Tokens(os.path.join(self.projects, name(MATE)))
        t.scan()
        sessions = t.summary()[1]
        self.assertEqual(set(sessions), {'mate'})
        with mock.patch.object(server, 'elsewhere', set):
            self.assertEqual(server.transcripts_of([job(1, 'x', session_cmd('x', f'sh -c cd {CLONE} && claude'))], [], [],
                                                   sessions), {('sessions', 1): 'mate'})


class Page(Anywhere):
    """The row and the pane of a session show the same tokens: its own."""
    def test_the_row_and_the_pane(self):
        self.addCleanup(helpers.on_samples())
        self.write(MATE, 'mate', START + 40, 10)
        self.write(CLONE, 'clone', START + 15, 100)
        server.TOKENS = self.tokens()
        line = '{}    finished   /var/tmp/bosun/ts-out.A{} 0        600.00/0.10/0.20 [{}]{}'
        out = '\n'.join(['ID   State      Output               E-Level  Times(r/u/s)   Command [run=0/2]',
                         line.format(1, 1, 'fm-3', session_cmd('fm-3', 'sh -c cd ~/Documents/github/first-mate && claude')),
                         line.format(2, 2, 'bosun-170', session_cmd('bosun-170', f'sh -c cd {CLONE} && claude')),
                         line.format(3, 3, 'other', session_cmd('other', './start.sh'))]) + '\n'
        at = time.strftime('%a %b %e %H:%M:%S %Y', time.localtime(START))
        end = time.strftime('%a %b %e %H:%M:%S %Y', time.localtime(START + 600))
        info = f'Command: x\nSlots required: 1\nEnqueue time: {at}\nStart time: {at}\nEnd time: {end}\nTime run: 600.0s\n'

        def tsp(q, *a):
            if q != 'sessions':
                return out.splitlines()[0] + '\n' if a[0] == '-l' else None
            return {'-l': out, '-i': info}.get(a[0], '2\n')
        server.tsp = tsp
        rows = {r['label']: r.get('tokens') for r in server.collect()['history'] if r['queue'] == 'sessions'}
        self.assertEqual((rows['fm-3'], rows['bosun-170'], rows['other']), (10, 100, None))
        pane = {i: sum(v['output'] for v in server.detail('sessions', i).get('tokens', {}).values()) for i in (1, 2, 3)}
        self.assertEqual(pane, {1: 10, 2: 100, 3: 0})


if __name__ == '__main__':
    unittest.main()
