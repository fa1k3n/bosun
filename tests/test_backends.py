"""Backends (#126): the machines Bosun sends sessions and builds to. The file's reading, a backend with no file, the
state each takes from its latest check, the slots the queues are set to, and where a job is placed. Hand-written
samples, at a fixed now; the check's answer is a text given, nothing is reached."""
import os
import shutil
import tempfile
import unittest

from helpers import NOW
import backends as bk
import resources as res

GIB = 2 ** 30
FILE = '''# the backends
nuc.host=local
nuc.sessions=2
nuc.builds=2
laptop.host=me@laptop
laptop.sessions=1
laptop.has=gpu-free,quiet
bad name.host=x
laptop.colour=blue
'''
ONLINE = {'t': NOW - 60, 'reachable': True, 'wb': 'wb 0.14.0', 'matches': True, 'os': 'fedora 45',
          'found': ['podman', 'claude'], 'load': 0.5, 'cores': 4}
ASLEEP = {'t': NOW - 60, 'reachable': False}
DIFFERS = {**ONLINE, 'wb': 'wb 0.13.0', 'matches': False}
CHECK_OUT = 'checked=1\nwb=wb 0.14.0 (abc1234)\nwb_check=0\nos=fedora 45\nfound= podman claude\nload=0.52\ncores=8\n'


def resolved(text, fit=None):
    return bk.resolve(bk.parse(text), res.parse(''), fit or {'sessions': 2, 'builds': 1})


class File(unittest.TestCase):
    def test_the_order_of_the_file_and_its_keys(self):
        bs = resolved(FILE)
        self.assertEqual([b['name'] for b in bs], ['nuc', 'laptop'])
        nuc, laptop = bs
        self.assertEqual((nuc['local'], nuc['host'], nuc['sessions'], nuc['builds'], nuc['available']),
                         (True, None, 2, 2, 'always'))
        self.assertEqual((laptop['local'], laptop['host'], laptop['sessions'], laptop['builds'], laptop['available'],
                          laptop['checkouts'], laptop['has'], laptop['drain']),
                         (False, 'me@laptop', 1, 0, 'reachable', '/var/tmp', ['gpu-free', 'quiet'], False))
        self.assertEqual(laptop['build_memory_gb'], 6)   # a build's need, from the resources, where it is not set

    def test_the_local_backends_slots_are_what_fits_where_not_set(self):
        nuc, = resolved('nuc.host=local\n', {'sessions': 3, 'builds': 1})
        self.assertEqual((nuc['sessions'], nuc['builds']), (3, 1))

    def test_with_no_file_one_backend_this_machine(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        entries, there = bk.load(os.path.join(d, 'backends'), this='buildhost')
        self.assertFalse(there)
        b, = bk.resolve(entries, res.parse(''), {'sessions': 2, 'builds': 1})
        self.assertEqual((b['name'], b['local'], b['available'], b['sessions'], b['builds']),
                         ('buildhost', True, 'always', 2, 1))

    def test_a_value_is_checked(self):
        for key, good, bad in (('sessions', '3', 'x'), ('builds', '0', '-1'), ('build_memory_gb', '7', '0'),
                               ('available', 'always', 'sometimes'), ('has', 'podman,fedora 45', 'a;b'),
                               ('checkouts', '/var/tmp', 'var/tmp'), ('host', 'me@laptop', 'me@lap top'),
                               ('drain', '1', 'yes')):
            self.assertIsNone(bk.refusal(key, good), key)
            self.assertIsNotNone(bk.refusal(key, bad), key)
        self.assertIsNotNone(bk.refusal('colour', 'blue'))

    def test_written_and_read_back_in_its_order(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        p = os.path.join(d, 'backends')
        entries = bk.parse(FILE)
        bk.write(p, entries)
        with open(p) as f:
            self.assertEqual(bk.parse(f.read()), entries)
        self.assertEqual(os.listdir(d), ['backends'])


class State(unittest.TestCase):
    def setUp(self):
        self.nuc, self.laptop = resolved(FILE)

    def test_the_words(self):
        self.assertEqual(bk.state(self.laptop, None), 'unchecked')
        self.assertEqual(bk.state(self.laptop, ONLINE), 'online')
        self.assertEqual(bk.state(self.laptop, ASLEEP), 'asleep')
        self.assertEqual(bk.state(self.laptop, DIFFERS), 'wb differs')
        self.assertEqual(bk.state({**self.laptop, 'drain': True}, ONLINE), 'drained')

    def test_who_may_take_work(self):
        self.assertTrue(bk.ready(self.laptop, ONLINE))
        for rec in (None, ASLEEP, DIFFERS):
            self.assertFalse(bk.ready(self.laptop, rec))
        self.assertFalse(bk.ready({**self.laptop, 'drain': True}, ONLINE))
        # this machine takes work before its first check, as it did before backends
        self.assertTrue(bk.ready(self.nuc, None))
        self.assertFalse(bk.ready(self.nuc, DIFFERS))

    def test_has_is_what_the_check_found_and_the_owners_words(self):
        self.assertEqual(bk.has(self.laptop, ONLINE), ['fedora 45', 'podman', 'claude', 'gpu-free', 'quiet'])
        self.assertEqual(bk.has(self.laptop, None), ['gpu-free', 'quiet'])


class Check(unittest.TestCase):
    def test_an_answer_is_a_record(self):
        self.assertEqual(bk.parse_check(CHECK_OUT, 0, NOW), {
            't': NOW, 'reachable': True, 'wb': 'wb 0.14.0 (abc1234)', 'matches': True, 'os': 'fedora 45',
            'found': ['podman', 'claude'], 'load': 0.52, 'cores': 8})

    def test_a_wb_that_differs_or_no_checkout(self):
        self.assertFalse(bk.parse_check(CHECK_OUT.replace('wb_check=0', 'wb_check=1'), 0, NOW)['matches'])
        self.assertFalse(bk.parse_check(CHECK_OUT.replace('wb_check=0', 'wb_check=no-checkout'), 0, NOW)['matches'])

    def test_no_answer_is_not_reachable(self):
        self.assertEqual(bk.parse_check('', 255, NOW), {'t': NOW, 'reachable': False})
        self.assertFalse(bk.parse_check('garbage', 0, NOW)['reachable'])

    def test_a_record_is_written_once_and_the_newest_holds(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        bk.keep(d, 'laptop', {**ASLEEP, 't': NOW - 700})
        bk.keep(d, 'laptop', ONLINE)
        self.assertEqual(bk.latest(d, 'laptop'), ONLINE)
        self.assertEqual(sorted(os.listdir(os.path.join(d, 'backends', 'laptop'))),
                         [f'check-{NOW - 700}.json', f'check-{NOW - 60}.json'])
        # a second record of the same second changes nothing
        bk.keep(d, 'laptop', {**ASLEEP, 't': NOW - 60})
        self.assertEqual(bk.latest(d, 'laptop'), ONLINE)
        self.assertIsNone(bk.latest(d, 'nuc'))

    def test_a_check_is_due_after_ten_minutes(self):
        self.assertTrue(bk.due(None, NOW))
        self.assertFalse(bk.due({'t': NOW - 599}, NOW))
        self.assertTrue(bk.due({'t': NOW - 600}, NOW))


class Slots(unittest.TestCase):
    def test_the_sum_over_the_backends_that_may_take_work(self):
        bs = resolved(FILE + 'laptop.builds=1\n')
        self.assertEqual(bk.sums(bs, {'laptop': ONLINE}), {'sessions': 3, 'builds': 3})
        self.assertEqual(bk.sums(bs, {'laptop': ASLEEP}), {'sessions': 2, 'builds': 2})
        self.assertEqual(bk.sums(bs, {'laptop': DIFFERS, 'nuc': DIFFERS}), {'sessions': 1, 'builds': 1})   # one kept


class Place(unittest.TestCase):
    def setUp(self):
        self.bs = resolved(FILE)
        self.recs = {'laptop': ONLINE}

    def choose(self, kind='s', me='s52', on=None, needs=(), placed=None, running=(), recs=None):
        b, why = bk.choose(kind, me, on, list(needs), self.bs, self.recs if recs is None else recs, placed or {},
                           list(running))
        return (b['name'] if b else None), why

    def test_the_first_with_a_free_slot(self):
        self.assertEqual(self.choose(running=['s52']), ('nuc', None))
        # the NUC's two sessions are full: one placed there, one from before backends, placed nowhere
        self.assertEqual(self.choose(placed={'s49': 'nuc'}, running=['s49', 's50', 's52']), ('laptop', None))

    def test_asleep_is_skipped(self):
        name, why = self.choose(placed={'s49': 'nuc'}, running=['s49', 's50', 's52'], recs={'laptop': ASLEEP})
        self.assertIsNone(name)
        self.assertIn('no backend has a free session slot', why)

    def test_drained_or_wb_differs_takes_none(self):
        self.bs[1]['drain'] = True
        self.assertEqual(self.choose(placed={'s49': 'nuc'}, running=['s49', 's50'])[0], None)
        self.bs[1]['drain'] = False
        self.assertEqual(self.choose(placed={'s49': 'nuc'}, running=['s49', 's50'], recs={'laptop': DIFFERS})[0], None)

    def test_what_it_needs(self):
        self.assertEqual(self.choose(needs=['quiet']), ('laptop', None))
        self.assertEqual(self.choose(needs=['podman', 'gpu-free']), ('laptop', None))
        name, why = self.choose(needs=['ollama'])
        self.assertIsNone(name)
        self.assertIn('ollama', why)

    def test_pinned(self):
        self.assertEqual(self.choose(on='laptop'), ('laptop', None))
        name, why = self.choose(on='laptop', recs={'laptop': ASLEEP})
        self.assertEqual((name, why), (None, 'laptop is asleep'))
        name, why = self.choose(on='laptop', placed={'s49': 'laptop'}, running=['s49'])
        self.assertEqual((name, why), (None, 'laptop is full: 1 of 1 session slots in use'))

    def test_a_kind_it_does_not_run(self):
        self.assertEqual(self.choose(kind='b', me='b8', on='laptop'), (None, 'laptop runs no builds'))
        self.assertEqual(self.choose(kind='b', me='b8', placed={'b7': 'nuc'}, running=['b7']), ('nuc', None))

    def test_a_placement_is_a_record_written_once(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        bk.record_place(d, 's52', 'laptop', NOW - 10)
        bk.record_place(d, 's52', 'nuc', NOW)   # the id again, later: a new job of a queue started anew
        self.assertEqual(bk.placed(d), {'s52': 'nuc'})
        self.assertEqual(len(os.listdir(os.path.join(d, 'backends', 'placed'))), 2)


if __name__ == '__main__':
    unittest.main()
