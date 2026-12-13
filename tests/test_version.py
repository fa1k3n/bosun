"""The page shows which Bosun runs, and the wb it watches (#122): Bosun's version, as install.sh writes it into the bosun
installed (`bosun --version`), linked to its commit on GitHub, at the foot of the left panel and on the Settings page;
beside it the watchbill package installed (`rpm -q watchbill`). The server reads its own version once, at its start (an
install restarts it), and the wb installed again only when the rpm database has changed. A page open across an install
sees the server report another version, and says once that it should be reloaded. Stand-ins for bosun and rpm; CI has no
browser: the script's pure parts run in node where it is installed, the rest read as text."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import NOW, on_samples, server
from test_motion import const, function, read

NODE = shutil.which('node')
BOSUN = 'https://github.com/fa1k3n/bosun/commit/'


def script(d, name, body):
    p = os.path.join(d, name)
    with open(p, 'w') as f:
        f.write('#!/bin/sh\n' + body)
    os.chmod(p, 0o755)
    return p


class Version(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='bosun-test-version-')
        self.addCleanup(shutil.rmtree, self.d)
        self.calls = os.path.join(self.d, 'calls')
        self.db = os.path.join(self.d, 'rpmdb')
        os.mkdir(self.db)
        with open(os.path.join(self.db, 'rpmdb.sqlite'), 'w') as f:
            f.write('')
        for k, v in (('RPMDB', self.db), ('_bosun', {}), ('_wb', {})):
            p = mock.patch.object(server, k, v)
            p.start()
            self.addCleanup(p.stop)

    def bosun(self, out):
        return script(self.d, 'bosun', f'echo "$*" >> "{self.calls}"\necho "{out}"\n')

    def rpm(self, body):
        return script(self.d, 'rpm', f'echo "$*" >> "{self.calls}"\n{body}')

    def count(self):
        try:
            with open(self.calls) as f:
                return len(f.read().splitlines())
        except OSError:
            return 0

    def about(self, bosun=None, rpm=None):
        with mock.patch.object(server, 'BOSUN', bosun or os.path.join(self.d, 'no-bosun')), \
                mock.patch.object(server, 'RPM', rpm or os.path.join(self.d, 'no-rpm')):
            return server.about()

    # ---- Bosun's own ----
    def test_the_version_is_bosuns_as_install_writes_it_linked_to_its_commit(self):
        a = self.about(bosun=self.bosun('bosun v0.1.0-90-g34955e1'))
        self.assertEqual((a['bosun'], a['bosun_url']), ('v0.1.0-90-g34955e1', BOSUN + '34955e1'))
        with open(self.calls) as f:
            self.assertEqual(f.read(), '--version\n')

    def test_a_build_with_changes_links_the_commit_it_was_built_from(self):
        self.assertEqual(server.commit_url('v0.1.0-90-g34955e1-dirty'), BOSUN + '34955e1')
        self.assertEqual(server.commit_url('34955e1'), BOSUN + '34955e1')   # git describe --always, with no tag
        self.assertEqual(server.commit_url('34955e1-dirty'), BOSUN + '34955e1')

    def test_dev_unknown_and_a_tag_alone_have_no_link(self):
        for v in ('dev', 'unknown', 'v0.1.0', '', None):
            self.assertIsNone(server.commit_url(v), v)

    def test_no_bosun_or_an_answer_not_its_own_is_unknown(self):
        self.assertEqual(self.about()['bosun'], 'unknown')
        server._bosun.clear()
        self.assertEqual(self.about(bosun=self.bosun('something else'))['bosun'], 'unknown')
        server._bosun.clear()
        self.assertIsNone(self.about(bosun=self.bosun('bosun dev'))['bosun_url'])

    def test_it_is_read_once_at_the_start_an_install_restarts_the_server(self):
        w = self.bosun('bosun v0.1.0-90-g34955e1')
        for _ in range(3):
            self.about(bosun=w)
        self.assertEqual(self.count(), 1)

    # ---- the wb installed ----
    def test_wb_is_the_watchbill_package_installed(self):
        a = self.about(rpm=self.rpm('echo 0.14.0-0.1.20261212git24d56c1.fc45\n'))
        self.assertEqual((a['wb'], a['wb_note']), ('0.14.0-0.1.20261212git24d56c1', None), 'without the dist tag')
        with open(self.calls) as f:
            self.assertEqual(f.read(), "-q --qf %{VERSION}-%{RELEASE} watchbill\n")

    def test_wb_not_installed_is_said_plainly(self):
        a = self.about(rpm=self.rpm('echo "package watchbill is not installed"\nexit 1\n'))
        self.assertEqual((a['wb'], a['wb_note']), (None, 'not installed'))

    def test_no_rpm_is_said_plainly(self):
        a = self.about()
        self.assertEqual((a['wb'], a['wb_note']), (None, 'unknown: there is no rpm here'))

    def test_wb_is_read_again_only_when_the_rpm_database_changes(self):
        r = self.rpm('echo 0.14.0-1\n')
        for _ in range(3):
            self.about(rpm=r)
        self.assertEqual(self.count(), 1)
        os.utime(os.path.join(self.db, 'rpmdb.sqlite'), (NOW, NOW))   # dnf installed a package
        r = self.rpm('echo 0.15.0-1\n')
        self.assertEqual(self.about(rpm=r)['wb'], '0.15.0-1')
        self.about(rpm=r)
        self.assertEqual(self.count(), 2)

    def test_the_stream_carries_both(self):
        back = on_samples()
        try:
            with mock.patch('time.time', return_value=NOW), \
                    mock.patch.object(server, 'BOSUN', self.bosun('bosun v0.1.0-90-g34955e1')), \
                    mock.patch.object(server, 'RPM', self.rpm('echo 0.14.0-1\n')):
                s = server.collect()
        finally:
            back()
        self.assertEqual(s['about'], {'bosun': 'v0.1.0-90-g34955e1', 'bosun_url': BOSUN + '34955e1',
                                      'wb': '0.14.0-1', 'wb_note': None})


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([const(js, 'esc')] + [function(js, f) for f in ('aboutHtml', 'updateOf', 'toastMs')])

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def html(self, a):
        return self.run_js(f'aboutHtml({json.dumps(a)})')

    def test_both_versions_bosuns_a_link_to_its_commit(self):
        h = self.html({'bosun': 'v0.1.0-90-g34955e1', 'bosun_url': BOSUN + '34955e1',
                       'wb': '0.14.0-0.1.20261212git24d56c1.fc45', 'wb_note': None})
        self.assertRegex(h, r'<a href="' + re.escape(BOSUN) + r'34955e1" target="_blank" rel="noopener"[^>]*>'
                            r'v0\.1\.0-90-g34955e1</a>')
        self.assertIn('Bosun', h)
        self.assertIn('wb 0.14.0-0.1.20261212git24d56c1.fc45', h)

    def test_no_link_where_there_is_no_commit(self):
        h = self.html({'bosun': 'dev', 'bosun_url': None, 'wb': '0.14.0-1', 'wb_note': None})
        self.assertNotIn('<a', h)
        self.assertIn('dev', h)

    def test_wb_missing_is_said_plainly(self):
        self.assertIn('wb not installed', self.html({'bosun': 'dev', 'bosun_url': None, 'wb': None, 'wb_note': 'not installed'}))
        self.assertIn('wb unknown: there is no rpm here',
                      self.html({'bosun': 'dev', 'bosun_url': None, 'wb': None, 'wb_note': 'unknown: there is no rpm here'}))

    def test_nothing_before_the_first_state(self):
        self.assertEqual(self.html(None), '')

    def test_a_page_open_across_an_install_is_told_once(self):
        seq = self.run_js('''(() => {
          const st = (v) => ({ about: { bosun: v } });
          let seen = {}; const out = [];
          for (const s of [st('v1'), st('v1'), {}, st('v2'), st('v2'), st('v3')]) { seen = updateOf(seen, s); out.push(seen.toast); }
          return [out, seen.loaded];
        })()''')
        self.assertEqual(seq, [[False, False, False, True, False, False], 'v1'])

    def test_the_toast_to_reload_stays_until_it_is_closed(self):
        self.assertEqual(self.run_js("toastMs({ kind: 'update', reload: true })"), 0)
        self.assertEqual(self.run_js("toastMs({ kind: 'done' })"), 5000)


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js, cls.html = read('app.js'), read('index.html')

    def test_the_foot_of_the_left_panel_holds_it(self):
        aside = re.search(r'<aside id="charts".*?</aside>', self.html, re.S).group(0)
        self.assertRegex(aside, r'(?s)id="cards".*id="about"', 'the versions stand under the cards')

    def test_the_settings_page_shows_it(self):
        self.assertIn('aboutHtml(', function(self.js, 'renderSettings'))

    def test_the_stream_asks_to_reload_with_a_toast(self):
        c = function(self.js, 'connect')
        self.assertIn('updateOf(', c)
        self.assertIn("'Bosun was updated: reload'", self.js)
        self.assertIn('location.reload()', function(self.js, 'showToast'))


if __name__ == '__main__':
    unittest.main()
