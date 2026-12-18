"""The settings of one machine are its backend's (#189): its slots (builds, sessions, plans), what it keeps back (memory,
cores) and its warnings (the load, the memory available, the swapping) are set for each backend in the backends file.
This machine's fall back to the keys of the resources file that held them before, so that an install keeps working;
a change of one through bosun backend moves it there. The resources file keeps what is of the whole Bosun. Files of the
tests' own; nothing is reached."""
import contextlib
import io
import os
import sys
import shutil
import tempfile
import unittest
from unittest import mock

from helpers import NOW, server
import backends as bk
import resources as res

MACHINE = ('reserve_memory_gb', 'reserve_cores', 'warn_load_pct', 'warn_available_pct', 'warn_swapin_per_s')


class Config(unittest.TestCase):
    """A folder of settings of the test's own: the resources and backends files written in it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.root = os.path.join(self.dir, 'root')
        os.makedirs(self.root)
        p = mock.patch.dict(os.environ, {'BOSUN_CONFIG': self.dir, 'BOSUN_ROOT': self.root})
        p.start()
        self.addCleanup(p.stop)

    def write(self, name, text):
        with open(os.path.join(self.dir, name), 'w') as f:
            f.write(text)

    def lines(self, name):
        with open(os.path.join(self.dir, name)) as f:
            return [ln for ln in f.read().splitlines() if ln and not ln.startswith('#')]

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = bk.main(list(argv))
        return rc, out.getvalue(), err.getvalue()


class Keys(unittest.TestCase):
    def test_a_backend_takes_its_plans_what_it_keeps_back_and_its_warnings(self):
        for key, good, bad in (('plans', '2', '17'), ('reserve_memory_gb', '0', '-1'), ('reserve_cores', '2', 'x'),
                               ('warn_load_pct', '120', '0'), ('warn_available_pct', '100', '101'),
                               ('warn_swapin_per_s', '0', '-5')):
            self.assertIsNone(bk.refusal(key, good), key)
            self.assertIsNotNone(bk.refusal(key, bad), key)

    def test_an_empty_value_unsets_one_of_a_machine_and_nothing_else(self):
        for key in ('sessions', 'builds', 'plans') + MACHINE:
            self.assertIsNone(bk.set_refusal(key, ''), key)
        for key in ('host', 'available', 'checkouts', 'drain', 'build_memory_gb'):
            self.assertIsNotNone(bk.set_refusal(key, ''), key)
        self.assertIsNotNone(bk.set_refusal('reserve_cores', 'x'))

    def test_written_and_read_back(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        text = ('nuc.host=local\nnuc.plans=2\nnuc.reserve_memory_gb=8\nnuc.warn_load_pct=120\n'
                'laptop.host=me@laptop\nlaptop.reserve_cores=2\nlaptop.warn_available_pct=10\nlaptop.warn_swapin_per_s=50\n')
        p = os.path.join(d, 'backends')
        bk.write(p, bk.parse(text))
        with open(p) as f:
            self.assertEqual(bk.parse(f.read()), bk.parse(text))

    def test_each_backend_resolves_what_it_keeps_back_and_its_warnings(self):
        c = res.parse('reserve_memory_gb=6\nwarn_load_pct=70\n')
        nuc, laptop = bk.resolve(bk.parse('nuc.host=local\nlaptop.host=me@laptop\nlaptop.reserve_cores=2\n'), c,
                                 {'sessions': 2, 'builds': 1})
        # this machine's are those read for it (its backend's, else the resources' of before); another's, its own or
        # the defaults
        self.assertEqual({k: nuc[k] for k in MACHINE}, {'reserve_memory_gb': 6, 'reserve_cores': 1, 'warn_load_pct': 70,
                                                        'warn_available_pct': 15, 'warn_swapin_per_s': 100})
        self.assertEqual({k: laptop[k] for k in MACHINE}, {'reserve_memory_gb': 4, 'reserve_cores': 2, 'warn_load_pct': 90,
                                                           'warn_available_pct': 15, 'warn_swapin_per_s': 100})


class ThisMachine(Config):
    def test_its_own_are_its_backends_and_the_resources_of_before_where_it_has_none(self):
        self.write('resources', 'reserve_memory_gb=4\nwarn_load_pct=70\nplans_slots=2\nsessions_slots=3\nwarn_wait_min=45\n')
        self.write('backends', 'laptop.host=me@laptop\nlaptop.reserve_memory_gb=1\nlaptop.plans=4\n'
                               'nuc.host=local\nnuc.reserve_memory_gb=8\nnuc.plans=3\nnuc.warn_swapin_per_s=40\n'
                               'other.host=local\nother.reserve_cores=7\n')
        c = res.read()
        self.assertEqual((c['reserve_memory_gb'], c['plans_slots'], c['warn_swapin_per_s']), (8, 3, 40))   # nuc's
        self.assertEqual((c['warn_load_pct'], c['sessions_slots']), (70, 3))   # the resources' of before
        self.assertEqual(c['reserve_cores'], 1)   # the first backend that is this machine, not another, nor one over ssh
        self.assertEqual(c['warn_wait_min'], 45)   # of the whole Bosun, from the resources
        self.assertEqual(res.read_file()['reserve_memory_gb'], 4)   # the file itself is as it is

    def test_with_no_backends_file_the_resources_hold(self):
        self.write('resources', 'reserve_memory_gb=5\nbuilds_slots=2\n')
        c = res.read()
        self.assertEqual((c['reserve_memory_gb'], c['builds_slots'], c['reserve_cores']), (5, 2, 1))

    def test_its_slots_set_on_its_backend_are_set_by_hand_for_what_fits(self):
        self.write('backends', 'nuc.host=local\nnuc.sessions=1\nnuc.builds=0\n')
        c = res.read()
        self.assertEqual((c['sessions_slots'], c['builds_slots'], c['plans_slots']), (1, 0, None))
        n = res.fits(c, 31 * res.GIB, 8)
        self.assertEqual((n['sessions'], n['builds']), (1, 0))
        self.assertGreater(n['plans'], 1)   # the room the other two leave is the plans'


class Set(Config):
    def setUp(self):
        super().setUp()
        self.write('resources', 'builds_slots=1\nsessions_slots=2\nreserve_memory_gb=5\nwarn_load_pct=70\nlong_total=3\n')
        self.write('backends', 'nuc.host=local\nlaptop.host=me@laptop\n')

    def test_one_of_this_machine_is_moved_to_its_backend(self):
        rc, out, err = self.main('set', 'nuc', 'reserve_memory_gb=8', 'warn_load_pct=120')
        self.assertEqual((rc, err), (0, ''))
        self.assertEqual(out, f'set nuc reserve_memory_gb=8 warn_load_pct=120 in {self.dir}/backends\n')
        self.assertEqual(self.lines('backends'), ['nuc.host=local', 'nuc.reserve_memory_gb=8', 'nuc.warn_load_pct=120',
                                                  'laptop.host=me@laptop'])
        r = res.read_file()
        # the resources' of before are cleared, as they are now the backend's; the rest is as it was
        self.assertEqual((r['reserve_memory_gb'], r['warn_load_pct']), (4, 90))   # the defaults, the file's lines empty
        self.assertNotIn('reserve_memory_gb=5', self.lines('resources'))
        self.assertEqual((r['builds_slots'], r['sessions_slots'], r['long_total']), (1, 2, 3))
        self.assertEqual((res.read()['reserve_memory_gb'], res.read()['warn_load_pct']), (8, 120))

    def test_an_empty_value_is_what_fits_again(self):
        self.write('backends', 'nuc.host=local\nnuc.sessions=4\nlaptop.host=me@laptop\n')
        rc, out, _ = self.main('set', 'nuc', 'sessions=')
        self.assertEqual(rc, 0)
        self.assertEqual(out, f'set nuc sessions= (what fits) in {self.dir}/backends\n')
        self.assertEqual(self.lines('backends'), ['nuc.host=local', 'laptop.host=me@laptop'])
        self.assertIsNone(res.read()['sessions_slots'])   # neither the backend's nor the resources' of before
        self.assertEqual(res.read_file()['builds_slots'], 1)

    def test_one_over_ssh_keeps_its_own_and_the_resources_are_left(self):
        rc, _, _ = self.main('set', 'laptop', 'reserve_cores=2', 'warn_available_pct=10')
        self.assertEqual(rc, 0)
        self.assertIn('laptop.reserve_cores=2', self.lines('backends'))
        self.assertEqual(res.read_file()['reserve_memory_gb'], 5)

    def test_the_plans_queue_is_this_machines(self):
        rc, _, err = self.main('set', 'laptop', 'plans=1')
        self.assertEqual(rc, 2)
        self.assertIn("plans: the plans queue is this machine's", err)
        self.assertEqual(self.lines('backends'), ['nuc.host=local', 'laptop.host=me@laptop'])
        self.assertEqual(self.main('set', 'nuc', 'plans=2')[0], 0)
        self.assertEqual(res.read()['plans_slots'], 2)

    def test_values_out_of_range_are_refused(self):
        for kv in ('warn_load_pct=0', 'warn_available_pct=101', 'reserve_memory_gb=-1', 'plans=17', 'host='):
            self.assertEqual(self.main('set', 'nuc', kv)[0], 2, kv)
        self.assertEqual(self.lines('backends'), ['nuc.host=local', 'laptop.host=me@laptop'])


class Page(Config):
    CHECK = {'t': NOW - 60, 'reachable': True, 'wb': 'wb 0.14.0', 'matches': True, 'os': 'fedora 45', 'found': [],
             'load': 9.0, 'cores': 8}

    def test_each_backend_says_its_own(self):
        import json
        os.makedirs(os.path.join(self.root, 'backends', 'laptop'))
        with open(os.path.join(self.root, 'backends', 'laptop', f'check-{NOW - 60}.json'), 'w') as f:
            json.dump(self.CHECK, f)
        self.write('resources', 'sessions_slots=2\n')
        self.write('backends', 'nuc.host=local\nnuc.builds=1\nnuc.reserve_cores=2\n'
                               'laptop.host=me@laptop\nlaptop.warn_load_pct=80\nlaptop.reserve_memory_gb=3\n')
        c = res.read()
        running = [{'queue': 'plans', 'id': 3, 'label': 'plan-12'}]
        bs, _ = bk.page(running, c, {'sessions': 2, 'builds': 1, 'plans': 2}, self.root)
        nuc, laptop = bs
        self.assertEqual(nuc['plans'], {'slots': 2, 'used': 1})
        self.assertEqual(nuc['what_fits'], ['plans'])   # sessions by hand (the resources' of before), builds on its backend
        self.assertEqual((nuc['reserve'], nuc['warn']), ({'memory_gb': 4, 'cores': 2},
                                                         {'load_pct': 90, 'available_pct': 15, 'swapin_per_s': 100}))
        self.assertIsNone(nuc['warning'])   # not checked yet
        self.assertEqual((laptop['plans'], laptop['what_fits']), (None, []))
        self.assertEqual((laptop['reserve'], laptop['warn']), ({'memory_gb': 3, 'cores': 1},
                                                               {'load_pct': 80, 'available_pct': 15, 'swapin_per_s': 100}))
        # its load at its latest check, against its own threshold: 9 on 8 cores is past 100 %
        self.assertEqual(laptop['warning']['level'], 'over')
        self.assertIn('9.00', laptop['warning']['text'])


class Settings(Config):
    """The settings of the page (POST /api/settings) write the resources file alone, and never this machine's own as
    its backend has them."""

    def test_a_change_writes_only_the_resources_file(self):
        self.write('resources', 'reserve_memory_gb=4\n')
        self.write('backends', 'nuc.host=local\nnuc.reserve_memory_gb=8\n')
        self.write('web.env', 'BOSUN_WEB_TOKEN=sekret\n')
        code, a = server.change_settings('Bearer sekret', b'{"warn_wait_min": 45}')
        self.assertEqual(code, 200, a)
        self.assertIn('warn_wait_min=45', self.lines('resources'))
        self.assertIn('reserve_memory_gb=4', self.lines('resources'))
        self.assertEqual(self.lines('backends'), ['nuc.host=local', 'nuc.reserve_memory_gb=8'])
        self.assertEqual(a['values']['reserve_memory_gb'], 4)


class NoBackendsFile(Config):
    """An install with no backends file keeps this machine's own in the resources file: a change of one creates no
    backends file, which would turn on placement by backends (f2 of the review of #192)."""

    def setUp(self):
        super().setUp()
        self.write('resources', 'builds_slots=1\nsessions_slots=2\nreserve_memory_gb=5\nlong_total=3\n')
        p = mock.patch.object(bk, 'this_host', return_value='nuc')
        p.start()
        self.addCleanup(p.stop)

    def test_a_change_of_this_machines_own_goes_to_the_resources(self):
        rc, out, err = self.main('set', 'nuc', 'reserve_memory_gb=8', 'warn_load_pct=120', 'plans=2', 'sessions=')
        self.assertEqual((rc, err), (0, ''))
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'backends')))
        self.assertEqual(out, f'set nuc reserve_memory_gb=8 warn_load_pct=120 plans=2 sessions= (what fits) in {self.dir}/resources\n')
        r = res.read_file()
        self.assertEqual((r['reserve_memory_gb'], r['warn_load_pct'], r['plans_slots'], r['sessions_slots'], r['builds_slots'],
                          r['long_total']), (8, 120, 2, None, 1, 3))

    def test_a_key_of_the_backends_alone_writes_the_file_as_before(self):
        rc, _, _ = self.main('set', 'nuc', 'has=gpu')
        self.assertEqual(rc, 0)
        self.assertEqual(self.lines('backends'), ['nuc.host=local', 'nuc.has=gpu'])

    def test_a_bad_value_is_refused_and_nothing_written(self):
        self.assertEqual(self.main('set', 'nuc', 'warn_available_pct=101')[0], 2)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'backends')))
        self.assertEqual(res.read_file()['reserve_memory_gb'], 5)


class Path(Config):
    def test_read_adds_its_folder_to_the_path_once(self):
        self.write('backends', 'nuc.host=local\nnuc.reserve_memory_gb=8\n')
        res.read()
        n = len(sys.path)
        for _ in range(5):
            res.read()
        self.assertEqual(len(sys.path), n)   # f4 of the review of #192: the server reads it for each state


class SettingsOfAMachine(Config):
    """POST /api/settings with a key of this machine's own (f5 of the review of #192): where its backend keeps it, it is
    refused, naming where it is set; with no backends file it is saved in the resources file, where it lives."""

    def setUp(self):
        super().setUp()
        self.write('resources', 'reserve_memory_gb=4\n')
        self.write('web.env', 'BOSUN_WEB_TOKEN=sekret\n')

    def test_refused_where_this_machine_has_a_backend(self):
        self.write('backends', 'nuc.host=local\nlaptop.host=me@laptop\n')
        for body in (b'{"reserve_memory_gb": 8}', b'{"sessions_slots": 2, "warn_wait_min": 45}', b'{"warn_swapin_per_s": 5}'):
            code, a = server.change_settings('Bearer sekret', body)
            self.assertEqual(code, 400, body)
            self.assertIn('/api/backend/set', a['error'])
            self.assertIn('nuc', a['error'])
        self.assertEqual(self.lines('resources'), ['reserve_memory_gb=4'])   # nothing written, the rest neither

    def test_saved_in_the_resources_with_no_backends_file(self):
        code, a = server.change_settings('Bearer sekret', b'{"reserve_memory_gb": 8}')
        self.assertEqual(code, 200, a)
        self.assertEqual(res.read()['reserve_memory_gb'], 8)

    def test_saved_where_no_backend_is_this_machine(self):
        self.write('backends', 'laptop.host=me@laptop\n')
        self.assertEqual(server.change_settings('Bearer sekret', b'{"reserve_cores": 2}')[0], 200)
        self.assertEqual(res.read()['reserve_cores'], 2)


if __name__ == '__main__':
    unittest.main()
