"""The page on an iPhone's home screen (#104): an icon of its own, a PNG drawn from the favicon's SVG on an opaque
background, named by the page and by a web manifest; the page opens full screen and keeps clear of the notch. The
server serves the icons and the manifest with their types; nothing at run time draws them."""
import json
import os
import re
import struct
import threading
import unittest
import urllib.request

from helpers import WEB, server


def read(name):
    with open(os.path.join(WEB, name), encoding='utf-8') as f:
        return f.read()


def png_header(name):
    """(width, height, colour type) of a PNG, from its IHDR."""
    with open(os.path.join(WEB, name), 'rb') as f:
        data = f.read(33)
    assert data[:8] == b'\x89PNG\r\n\x1a\n', f'{name} is not a PNG'
    assert data[12:16] == b'IHDR'
    w, h, _depth, colour = struct.unpack('>IIBB', data[16:26])
    return w, h, colour


def classes(html, marker):
    tag = re.search(r'<[^>]*' + re.escape(marker.lstrip('<')) + r'[^>]*>', html).group(0)
    return re.search(r'class="([^"]*)"', tag).group(1).split()


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read('index.html')
        cls.head = cls.html.split('</head>', 1)[0]

    def test_the_page_names_the_icon_of_the_home_screen(self):
        self.assertIn('<link rel="apple-touch-icon" href="/icon-180.png">', self.head)

    def test_the_page_names_the_manifest_and_it_is_asked_with_the_pages_cookies(self):
        # without its crossorigin a manifest is fetched with no cookie, and a login in front of the page refuses it (#158)
        self.assertIn('<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">', self.head)

    def test_the_page_opens_full_screen_with_the_status_bar_over_it(self):
        self.assertIn('<meta name="apple-mobile-web-app-capable" content="yes">', self.head)
        self.assertIn('<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">', self.head)

    def test_the_page_covers_the_screen_and_keeps_clear_of_the_notch(self):
        vp = re.search(r'<meta name="viewport" content="([^"]*)">', self.head).group(1)
        self.assertIn('viewport-fit=cover', vp)
        # the header runs under the status bar: its top is the inset, its sides at least the inset
        h = classes(self.html, '<header class=')
        self.assertIn('pt-[env(safe-area-inset-top)]', h)
        self.assertTrue(any('safe-area-inset-left' in c for c in h))
        self.assertTrue(any('safe-area-inset-right' in c for c in h))
        # what is under the header starts below it, inset too
        self.assertTrue(any('safe-area-inset-top' in c for c in classes(self.html, 'id="charts"')))
        self.assertTrue(any('safe-area-inset-top' in c for c in classes(self.html, 'id="scrim"')))
        # the full-screen pane keeps its foot above the home indicator
        self.assertTrue(any('safe-area-inset-bottom' in c for c in classes(self.html, 'id="pane"')))

    def test_the_pane_bar_on_a_phone_sits_below_the_status_bar(self):
        js = read('app.js')
        bar = re.search(r'<div class="sticky top-0[^"]*"', js).group(0)
        self.assertIn('safe-area-inset-top', bar)

    def test_the_compiled_stylesheet_has_the_insets(self):
        css = read('app.css')
        for k in ('safe-area-inset-top', 'safe-area-inset-bottom', 'safe-area-inset-left', 'safe-area-inset-right'):
            self.assertIn(f'env({k})', css)


class Manifest(unittest.TestCase):
    def test_the_manifest_names_bosun_its_icons_and_opens_standalone(self):
        m = json.loads(read('manifest.webmanifest'))
        self.assertEqual(m['name'], 'Bosun')
        self.assertEqual(m['display'], 'standalone')
        self.assertEqual(m['start_url'], '/')
        self.assertEqual(m['background_color'], '#020617')   # the page's slate-950
        self.assertEqual(m['theme_color'], '#0f172a')        # the header's slate-900
        icons = {i['src']: i for i in m['icons']}
        self.assertEqual(icons['/icon-180.png']['sizes'], '180x180')
        self.assertEqual(icons['/icon-512.png']['sizes'], '512x512')
        for i in icons.values():
            self.assertEqual(i['type'], 'image/png')


class Icons(unittest.TestCase):
    def test_the_icons_are_their_size_and_opaque(self):
        for name, size in (('icon-180.png', 180), ('icon-512.png', 512)):
            w, h, colour = png_header(name)
            self.assertEqual((w, h), (size, size), name)
            self.assertIn(colour, (0, 2), f'{name} has an alpha channel or a palette')   # grey or RGB, no alpha


class Served(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def get(self, path):
        with urllib.request.urlopen(f'http://127.0.0.1:{self.srv.server_address[1]}{path}', timeout=20) as r:
            return r.status, r.headers['Content-Type'], r.read()

    def test_the_server_serves_the_icons_and_the_manifest_with_their_types(self):
        for path, ctype in (('/icon-180.png', 'image/png'), ('/icon-512.png', 'image/png'),
                            ('/manifest.webmanifest', 'application/manifest+json')):
            status, got, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(got.split(';')[0], ctype, path)
            with open(os.path.join(WEB, path.lstrip('/')), 'rb') as f:
                self.assertEqual(body, f.read(), path)


class Install(unittest.TestCase):
    def test_install_copies_the_icons_and_the_manifest(self):
        with open(os.path.join(os.path.dirname(WEB), 'install.sh'), encoding='utf-8') as f:
            line = next(x for x in f if 'web/$f' in x)
        for name in ('icon-180.png', 'icon-512.png', 'manifest.webmanifest'):
            self.assertIn(name, line)


if __name__ == '__main__':
    unittest.main()
