"""The tokens of a session from its transcripts, and the matching of a transcript to a job."""
import json
import os
import tempfile
import unittest

from helpers import NOW, SAMPLES, sample, server

A = 'a1b2c3d4-0000-4000-8000-00000000000a'
B = 'a1b2c3d4-0000-4000-8000-00000000000b'
C = 'a1b2c3d4-0000-4000-8000-00000000000c'
OPUS, HAIKU, SONNET = 'claude-opus-5-5', 'claude-haiku-4-5', 'claude-sonnet-4-5'


def scanned():
    t = server.Tokens(os.path.join(SAMPLES, 'transcripts'))
    t.scan()
    return t


class Tokens(unittest.TestCase):
    def test_the_tokens_of_a_session(self):
        _, sessions = scanned().summary()
        # opus: two messages, the streamed one counted once, the synthetic one and the line still being written not at all
        self.assertEqual(sessions[A]['models'][OPUS], [12, 1200, 11000, 150])
        # a subagent's tokens are its session's
        self.assertEqual(sessions[A]['models'][HAIKU], [4, 40, 400, 40])
        self.assertEqual(set(sessions[A]['models']), {OPUS, HAIKU})
        self.assertEqual(sessions[A]['first'], NOW - 3600 + 20)   # the session's own first line, not its subagent's
        self.assertEqual(sessions[B]['models'], {SONNET: [5, 0, 0, 5]})
        self.assertEqual(sessions[C]['models'], {HAIKU: [3, 30, 300, 30]})

    def test_the_tokens_of_a_day(self):
        days, _ = scanned().summary()
        self.assertEqual(days, {'2026-12-09': {OPUS: [12, 1200, 11000, 150], HAIKU: [7, 70, 700, 70],
                                               SONNET: [5, 0, 0, 5]}})
        self.assertEqual(server.billed(days['2026-12-09'][OPUS]), 12 + 1200 + 150)

    def test_a_repeated_usage_is_counted_once(self):
        line = sample('transcripts', C + '.jsonl').splitlines()[1]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, C + '.jsonl')
            with open(path, 'w') as f:
                f.write(line + '\n' + line + '\n')
            t = server.Tokens(d)
            t.scan()
            self.assertEqual(t.summary()[1][C]['models'], {HAIKU: [3, 30, 300, 30]})
            with open(path, 'a') as f:   # a later read takes only what was added
                f.write(line.replace('"output_tokens": 30', '"output_tokens": 31') + '\n')
            t.scan()
            self.assertEqual(t.summary()[1][C]['models'], {HAIKU: [6, 60, 600, 61]})

    def test_only_the_four_fields_are_kept(self):
        for name in (A + '.jsonl', B + '.jsonl'):
            for raw in sample('transcripts', name).splitlines():
                x = server.take_fields(raw)
                self.assertEqual(set(x), {'timestamp', 'sessionId', 'model', 'usage'})
                self.assertTrue(x['usage'] is None or (isinstance(x['usage'], tuple) and len(x['usage']) == 4))
        t = scanned()
        kept = repr(t.files) + repr(t.summary()) + json.dumps(t.summary())
        for word in ('SECRET', '/home/user', 'thinking_tokens', 'server_tool_use', 'msg_1', 'req_1', 'assistant'):
            self.assertNotIn(word, kept)


class Matching(unittest.TestCase):
    def setUp(self):
        self.sessions = scanned().summary()[1]

    def test_a_transcript_is_the_job_that_started_just_before_it(self):
        got = server.match_sessions([(('sessions', 49), NOW - 3600), (('sessions', 47), NOW - 7200),
                                     (('sessions', 50), NOW - 10800)], self.sessions)
        # A began 20 s after s49 and B 100 s after: the nearest to 15 s is taken, and B is no one's
        self.assertEqual(got, {('sessions', 49): A, ('sessions', 47): C})

    def test_a_transcript_is_one_jobs_at_most(self):
        got = server.match_sessions([(('sessions', 1), NOW - 3600 + 5), (('sessions', 2), NOW - 3600)], self.sessions)
        self.assertEqual(got, {('sessions', 2): A, ('sessions', 1): B})   # in the order they started (#170)

    def test_none_beyond_two_minutes(self):
        self.assertEqual(server.match_sessions([(('sessions', 1), NOW - 3600 - 121 + 20)],
                                               {A: self.sessions[A]}), {})
        self.assertEqual(server.match_sessions([(('sessions', 1), None)], self.sessions), {})


if __name__ == '__main__':
    unittest.main()
