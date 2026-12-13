"""The parsers of what task-spooler and the watcher write, on kept samples."""
import unittest

from helpers import NOW, SAMPLES, eta, sample, server, on_samples


class TspList(unittest.TestCase):
    def test_jobs_of_each_state(self):
        jobs = server.parse_tsp_list(sample('tsp', 'sessions-l.txt'), 'sessions')
        self.assertEqual([(j['id'], j['state'], j['label']) for j in jobs],
                         [(49, 'running', 'issue-11'), (50, 'running', 'issue-12'), (51, 'queued', 'issue-13'),
                          (48, 'finished', 'issue-10'), (47, 'finished', 'issue-9')])
        self.assertEqual(jobs[0]['cmd'], '/home/user/.local/bin/bosun run-session issue-11 /var/tmp/wb-11-brief.md')
        self.assertNotIn('exit', jobs[0])
        self.assertEqual((jobs[3]['exit'], jobs[3]['run']), ('1', 1800))
        self.assertEqual((jobs[4]['exit'], jobs[4]['run']), ('0', 240))

    def test_a_command_of_several_lines_is_one_job(self):
        jobs = server.parse_tsp_list(sample('tsp', 'builds-l.txt'), 'builds')
        self.assertEqual([j['id'] for j in jobs], [7, 6, 5])
        self.assertEqual(jobs[1]['label'], 'issue-9/check')
        self.assertEqual((jobs[1]['exit'], jobs[1]['run']), ('2', 95))

    def test_the_header_is_not_a_job(self):
        self.assertEqual(server.parse_tsp_list(sample('tsp', 'plans-l.txt').splitlines()[0] + '\n', 'plans'), [])


class TspInfo(unittest.TestCase):
    def test_running(self):
        i = server.parse_tsp_info(sample('tsp', 'sessions-i-49.txt'))
        self.assertEqual(i['start'], NOW - 3600)
        self.assertEqual(i['enqueued'], NOW - 4200)
        self.assertIsNone(i['end'])

    def test_queued(self):
        i = server.parse_tsp_info(sample('tsp', 'sessions-i-51.txt'))
        self.assertEqual((i['enqueued'], i['start'], i['end']), (NOW - 1800, None, None))

    def test_finished(self):
        i = server.parse_tsp_info(sample('tsp', 'sessions-i-47.txt'))
        self.assertEqual((i['start'], i['end']), (NOW - 7200, NOW - 7200 + 240))
        self.assertEqual(i['exit_status'], 'died with exit code 0')


class WatcherFiles(unittest.TestCase):
    def test_log(self):
        log = eta.parse_log(sample('watch', 'watch.log') + 'not a line of the log\n')
        self.assertEqual(len(log), 21)
        self.assertEqual(log[1], {'t': NOW - 8 * 86400 - 7200, 'name': 'issue-1',
                                  'text': 'issue-1: started as s1; said [started] on #1'})
        self.assertEqual(log[0]['name'], '#1')

    def test_issues(self):
        issues = eta.parse_issues(sample('watch', 'issues'))
        self.assertEqual(issues['2'], {'state': 'CLOSED', 'bot': False, 'labels': ['feature', 'product']})
        self.assertEqual(issues['15'], {'state': 'OPEN', 'bot': True, 'labels': []})

    def test_prs(self):
        prs = server.parse_prs(sample('watch', 'prs.tsv'))
        self.assertEqual([p['number'] for p in prs], [112, 111, 109, 101])
        self.assertEqual((prs[0]['state'], prs[0]['merged']), ('OPEN', None))
        self.assertEqual(prs[2]['merged'], NOW - 1500)

    def test_blocked(self):
        back = on_samples()
        try:
            self.assertEqual(server.blocked(), {12: [11], 14: [13], 15: [99], 16: [13]})
        finally:
            back()

    def test_pr_of_takes_the_newest_of_the_issue(self):
        back = on_samples()
        try:
            self.assertEqual(server.pr_of(9)['number'], 109)
            self.assertIsNone(server.pr_of(1000))
        finally:
            back()


class Plans(unittest.TestCase):
    def test_a_plans_stamp_and_end(self):
        back = on_samples()
        try:
            rounds = server.plan_rounds('20-sample-plan')
            self.assertEqual([r['kind'] for r in rounds], ['answers', 'end', 'questions', 'stamp'])
            self.assertEqual(rounds[1]['how'], 'completed')
            self.assertEqual({k: rounds[3][k] for k in ('role', 'round', 'runner', 'model', 'effort')},
                             {'role': 'planner', 'round': 1, 'runner': 'local-gpu', 'model': 'sample-model',
                              'effort': 'high'})
            self.assertEqual(server.plan_rounds('not a plan; rm'), [])
        finally:
            back()

    def test_a_planner_round_takes_its_runner_from_the_stamp(self):
        back = on_samples()
        try:
            job = server.parse_tsp_list(sample('tsp', 'plans-l.txt'), 'plans')[0]
            self.assertEqual(server.plan_of(job), '20-sample-plan')
            self.assertEqual(server.resources(job), {'icons': ['ollama', 'gpu'], 'runner': 'local-gpu',
                                                     'models': ['sample-model']})
        finally:
            back()

    def test_organisation(self):
        server.ORG, saved = SAMPLES + '/organisation.yml', server.ORG
        try:
            runners, default = server.read_org()
        finally:
            server.ORG = saved
        self.assertEqual(default, 'hosted')
        self.assertEqual(runners['local-gpu'], {'local': True, 'uses': ['GPU'], 'model': 'sample-model'})
        self.assertEqual(runners['hosted'], {'local': False, 'uses': [], 'model': None})


if __name__ == '__main__':
    unittest.main()
