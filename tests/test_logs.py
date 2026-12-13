"""A build's log (#59): what is read of it (the failure first, the sections), where it may be read from (the logs folder
and the job's output file of task-spooler, nothing else), what the page is sent of it, and a session's window."""
import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest

from helpers import SAMPLES, server

import buildlog


def lines_of(name):
    with open(os.path.join(SAMPLES, 'logs', name), encoding='utf-8') as f:
        return f.read().splitlines()


def text(lines, b):
    return '\n'.join(lines[b['start']:b['end']])


class Cargo(unittest.TestCase):
    def test_a_failed_test_run_gives_each_panic_and_each_targets_summary(self):
        ls = lines_of('cargo-test-failed.log')
        a = buildlog.analyse(ls, failed=True)
        self.assertEqual(a['kind'], 'cargo')
        self.assertEqual([b['title'] for b in a['failure']],
                         ['test_WB_BUILD_217_an_end_is_one_word', 'tests/log.rs', 'test_WB_BUILD_218_a_session_ends_with_0',
                          'test_WB_REVERT_16_the_end_names_no_branch', 'tests/view.rs', '2 targets failed'])
        first = text(ls, a['failure'][0])
        self.assertTrue(first.startswith('---- test_WB_BUILD_217_an_end_is_one_word stdout ----'))
        self.assertIn('panicked at tests/log.rs:1062:9:', first)
        self.assertIn(' right: "completed"', first)
        self.assertNotIn('failures:', first)
        self.assertEqual(text(ls, a['failure'][1]),
                         'test result: FAILED. 1 passed; 1 failed; 0 ignored; 0 measured; 33 filtered out; finished in 0.49s')
        self.assertTrue(text(ls, a['failure'][3]).endswith('and its end is not recorded'))
        self.assertEqual(text(ls, a['failure'][5]).splitlines(), ['error: 2 targets failed:', '    `--test log`',
                                                                  '    `--test view`'])

    def test_a_failed_compile_gives_each_error_with_its_lines_and_could_not_compile(self):
        ls = lines_of('cargo-compile-failed.log')
        a = buildlog.analyse(ls, failed=True)
        self.assertEqual(a['kind'], 'cargo')
        self.assertEqual([b['title'] for b in a['failure']],
                         ['error[E0609]: no field `tests_in_source` on type `watchbill::issue::Issue`',
                          'error[E0425]: cannot find function `reviewer_or_fixer` in this scope', 'could not compile'])
        e = text(ls, a['failure'][0]).splitlines()
        self.assertEqual((e[1], e[-1]), ('   --> tests/issue.rs:866:25',
                                         '    = note: available fields are: `issue`, `from`, `requirements`, '
                                         '`interface`, `changes` ... and 4 others'))
        self.assertEqual(text(ls, a['failure'][2]).splitlines(), [
            'For more information about an error, try `rustc --explain E0609`.',
            'error: could not compile `watchbill` (test "issue") due to 2 previous errors',
            'warning: build failed, waiting for other jobs to finish...'])
        self.assertNotIn('unused variable', ''.join(text(ls, b) for b in a['failure']))

    def test_the_sections_are_the_targets_open_where_one_failed(self):
        ls = lines_of('cargo-test-failed.log')
        s = buildlog.analyse(ls, failed=True)['sections']
        self.assertEqual([(x['title'], x['failed'], x['open']) for x in s],
                         [('Build', False, False), ('unittests src/lib.rs', False, False), ('tests/log.rs', True, True),
                          ('tests/view.rs', True, True)])
        self.assertEqual((s[0]['start'], s[1]['start'], s[-1]['end']), (0, 2, len(ls)))
        self.assertTrue(all(a['end'] == b['start'] for a, b in zip(s, s[1:])))
        # a compile that failed fails its build section
        c = buildlog.analyse(lines_of('cargo-compile-failed.log'), failed=True)['sections']
        self.assertEqual([(x['title'], x['failed'], x['open']) for x in c], [('Build', True, True)])

    def test_a_run_that_passes_opens_its_last_section_and_shows_no_failure(self):
        ls = lines_of('cargo-test-failed.log')[:11]
        a = buildlog.analyse(ls, failed=False)
        self.assertEqual(a['failure'], [])
        self.assertEqual([(x['title'], x['open']) for x in a['sections']], [('Build', False), ('unittests src/lib.rs', True)])


class Robot(unittest.TestCase):
    def test_the_failed_tests_and_their_messages_and_the_summary(self):
        ls = lines_of('robot-failed.log')
        a = buildlog.analyse(ls, failed=True)
        self.assertEqual(a['kind'], 'robot')
        self.assertEqual([b['title'] for b in a['failure']],
                         ['A runner that uses a resource the organisation does not name is re...',
                          'Every line of wb log as JSON carries format 1', 'Stories'])
        self.assertEqual(text(ls, a['failure'][0]).splitlines()[1:],
                         ["'limit:' is not in the refusal's own line, after `wb start planner:`: \"wb start planner: round 1\"",
                          'stderr: wb start planner: limit: the resource `rig-a` is not named'])
        self.assertEqual(text(ls, a['failure'][2]).splitlines()[1], '4 tests, 1 passed, 2 failed, 1 skipped')
        self.assertNotIn('SKIP', ''.join(text(ls, b) for b in a['failure']))
        self.assertEqual([(x['title'], x['open']) for x in a['sections']], [('Output', True)])


class Other(unittest.TestCase):
    def test_otherwise_the_last_40_lines(self):
        ls = lines_of('other-failed.log')
        a = buildlog.analyse(ls, failed=True)
        self.assertEqual(a['kind'], 'other')
        self.assertEqual([(b['title'], b['start'], b['end']) for b in a['failure']], [('The last 40 lines', 21, 61)])
        self.assertEqual(buildlog.analyse(ls, failed=False)['failure'], [])
        self.assertEqual(buildlog.analyse([], failed=True)['failure'], [])

    def test_a_file_the_command_wrote_is_a_section_of_its_own(self):
        ls = ['first', buildlog.COPIED + '/var/tmp/wb-11-test.txt:'] + lines_of('cargo-test-failed.log')
        s = buildlog.analyse(ls, failed=True)['sections']
        self.assertEqual([x['title'] for x in s], ['Output', '/var/tmp/wb-11-test.txt', 'unittests src/lib.rs',
                                                   'tests/log.rs', 'tests/view.rs'])

    def test_colours_and_carriage_returns_are_left_out_of_what_is_read(self):
        self.assertEqual(buildlog.plain('\x1b[1m\x1b[31merror\x1b[0m: x\x1b[K'), 'error: x')
        self.assertEqual(buildlog.plain('Building [=>  ] 1/9\rBuilding [===] 9/9'), 'Building [===] 9/9')
        self.assertEqual(buildlog.plain('\x1b]0;title\x07done\r'), 'done')
        ls = [buildlog.plain(x) for x in lines_of('ansi.log')]
        self.assertEqual(ls[1], 'error: could not compile `watchbill` <here> & "there"')
        self.assertEqual(buildlog.analyse(lines_of('ansi.log'), failed=True)['kind'], 'cargo')


class Paths(unittest.TestCase):
    """Only a build's own log in the logs folder, or its output file of task-spooler in bosun's folder, is read."""
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.logs = os.path.join(self.root, 'logs')
        os.makedirs(self.logs)
        self.outside = tempfile.mkdtemp()
        with open(os.path.join(self.outside, 'secret'), 'w') as f:
            f.write('not yours\n')

    def tearDown(self):
        shutil.rmtree(self.root)
        shutil.rmtree(self.outside)

    def write(self, path, body='x\n'):
        with open(path, 'w') as f:
            f.write(body)
        return path

    def test_a_builds_own_log(self):
        p = self.write(os.path.join(self.logs, 'b7.log'))
        self.assertEqual(buildlog.log_file(self.logs, 7), os.path.realpath(p))
        self.assertIsNone(buildlog.log_file(self.logs, 8))

    def test_a_log_that_leads_outside_the_folder_is_refused(self):
        os.symlink(os.path.join(self.outside, 'secret'), os.path.join(self.logs, 'b7.log'))
        self.assertIsNone(buildlog.log_file(self.logs, 7))
        os.mkdir(os.path.join(self.logs, 'b8.log'))   # not a file
        self.assertIsNone(buildlog.log_file(self.logs, 8))
        for bad in ('7/../../x', '-1', '1e3', 'b7'):
            self.assertIsNone(buildlog.log_file(self.logs, bad), bad)

    def test_an_output_file_of_task_spooler_in_bosuns_folder_only(self):
        good = self.write(os.path.join(self.root, 'ts-out.AbC123'))
        self.assertEqual(buildlog.output_file(self.root, good), os.path.realpath(good))
        self.write(os.path.join(self.root, 'claude-limits.json'))
        os.symlink(os.path.join(self.outside, 'secret'), os.path.join(self.root, 'ts-out.link'))
        for bad in (os.path.join(self.outside, 'secret'), '/etc/passwd', os.path.join(self.root, 'claude-limits.json'),
                    os.path.join(self.root, 'ts-out.link'), os.path.join(self.root, '..', 'ts-out.x'),
                    os.path.join(self.logs, '..', '..', os.path.basename(self.outside), 'secret'), '', None,
                    'ts-out.AbC123', os.path.join(self.root, 'ts-out.none')):
            self.assertIsNone(buildlog.output_file(self.root, bad), bad)


class Served(unittest.TestCase):
    """What the server gives of a build's log and of a session's window, and that it serves nothing else."""
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.saved = {k: getattr(server, k) for k in ('ROOT', 'LOGS', 'tsp', 'capture')}
        server.ROOT, server.LOGS = self.root, os.path.join(self.root, 'logs')
        os.makedirs(server.LOGS)
        self.secret = os.path.join(tempfile.mkdtemp(), 'secret')
        with open(self.secret, 'w') as f:
            f.write('not yours\n')
        out = os.path.join(self.root, 'ts-out.FFFFFF')
        shutil.copy(os.path.join(SAMPLES, 'logs', 'robot-failed.log'), out)
        listing = ('ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/2]\n'
                   f'7    running    {self.root}/ts-out.EEEEEE                         [issue-11/suite]'
                   '/home/user/.local/bin/bosun run-build sh -c cargo test\n'
                   f'6    finished   {out} 1        95.50/120.00/30.00 [issue-9/check]sh -c make check\n'
                   f'5    finished   {self.secret} 1        1.00/1.00/1.00 [tidy]sh -c cat /etc/passwd > /var/tmp/x.txt\n'
                   '4    queued     (file)                                         [later]sh -c true\n')
        sessions = ('ID   State      Output               E-Level  Times(r/u/s)   Command [run=1/2]\n'
                    f'49   running    {self.root}/ts-out.SSSSSS                         [issue-11]'
                    '/home/user/.local/bin/bosun run-session issue-11 /var/tmp/wb-11-brief.md\n')

        def fake_tsp(queue, *args):
            if args == ('-l',):
                return {'builds': listing, 'sessions': sessions}.get(queue, listing.splitlines()[0] + '\n')
            if args[0] == '-i':
                return 'Start time: Wed Dec  9 09:45:00 2026\n'
            raise AssertionError(f'tsp asked {args}')
        server.tsp = fake_tsp
        server.capture = lambda label: ['\x1b[32m> working\x1b[0m', '', 'line 2'] if label == 'issue-11' else None
        shutil.copy(os.path.join(SAMPLES, 'logs', 'cargo-test-failed.log'), os.path.join(server.LOGS, 'b7.log'))
        server._info_cache.clear()

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(server, k, v)
        server._info_cache.clear()
        shutil.rmtree(self.root)
        shutil.rmtree(os.path.dirname(self.secret))

    def test_the_command_is_shown_without_the_wrapper(self):
        jobs = server.tsp_jobs('builds')
        self.assertEqual(jobs[0]['cmd'], 'sh -c cargo test')
        self.assertEqual(jobs[0]['out'], f'{self.root}/ts-out.EEEEEE')
        self.assertNotIn('out', jobs[3])

    def test_a_builds_own_log_first(self):
        d = server.job_log('builds', 7)
        self.assertEqual((d['source'], d['kind'], d['state'], d['first']), ('log', 'cargo', 'running', 0))
        self.assertEqual(d['lines'], lines_of('cargo-test-failed.log'))
        self.assertEqual([s['title'] for s in d['sections']][-1], 'tests/view.rs')
        self.assertEqual(len(d['failure']), 6)   # a running build shows what failed so far

    def test_else_its_output_file_of_task_spooler(self):
        d = server.job_log('builds', 6)
        self.assertEqual((d['source'], d['kind'], d['exit']), ('output', 'robot', '1'))
        self.assertEqual(d['failure'][0]['title'], 'A runner that uses a resource the organisation does not name is re...')

    def test_never_a_file_elsewhere(self):
        d = server.job_log('builds', 5)
        self.assertEqual((d['source'], d['lines']), (None, []))
        self.assertIsNone(server.log_raw('builds', 5))
        self.assertIsNone(server.job_log('builds', 3))   # no such job
        self.assertEqual(server.job_log('builds', 4)['lines'], [])   # queued: nothing yet

    def test_from_a_line_on_and_only_whole_lines_while_it_runs(self):
        with open(os.path.join(server.LOGS, 'b7.log'), 'a') as f:
            f.write('half a li')
        d = server.job_log('builds', 7, start=60)
        self.assertEqual((d['first'], d['lines'][0], d['lines'][-1]), (60, lines_of('cargo-test-failed.log')[60],
                                                                       '    `--test view`'))
        self.assertEqual(d['total'], len(lines_of('cargo-test-failed.log')))

    def test_the_raw_log(self):
        with open(os.path.join(SAMPLES, 'logs', 'cargo-test-failed.log'), 'rb') as f:
            self.assertEqual(server.log_raw('builds', 7), f.read())

    def test_a_sessions_window(self):
        d = server.job_log('sessions', 49)
        self.assertEqual((d['source'], d['lines']), ('window', ['\x1b[32m> working\x1b[0m', 'line 2']))

    def test_over_http(self):
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def get(path):
                c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=10)
                c.request('GET', path)
                r = c.getresponse()
                return r.status, r.getheader('Content-Type'), r.getheader('Content-Disposition'), r.read()
            st, ct, _, body = get('/api/log/builds/7')
            self.assertEqual((st, json.loads(body)['source']), (200, 'log'))
            st, ct, cd, body = get('/api/log/builds/7/raw')
            self.assertEqual((st, ct, cd), (200, 'text/plain; charset=utf-8', 'attachment; filename="b7.log"'))
            for bad in ('/api/log/builds/5/raw', '/api/log/builds/3', '/api/log/builds/..%2f..%2fetc%2fpasswd',
                        '/api/log/builds/7/../../../etc/passwd', '/api/log/elsewhere/7'):
                self.assertEqual(get(bad)[0], 404, bad)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == '__main__':
    unittest.main()
