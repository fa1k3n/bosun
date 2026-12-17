"""The QR code of a pairing link (#168), web/qr.js: byte mode, level M, versions 1 to 10. It is held against the codes
another program made of the same texts, and read back by a reader of the test's own, which takes nothing from the
encoder: it checks the patterns, the format and version bits, takes off the mask, reads the codewords, checks the
Reed-Solomon syndromes of each block and reads the text."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET

from helpers import WEB

NODE = shutil.which('node')
TEXT = 'https://bosun.example.com/#pair=' + 'Zk3_x-' * 40
# version: (the length of TEXT that just fits or nearly, the SHA-256 of its modules, row by row as 0 and 1, as libqrencode
# 4.1.1 made them at level M (QRcode_encodeString8bit, the mask its own choice))
KNOWN = {
    1: (14, '95a693842d9810b74adc3e0082642abb92f162912c6eb870b3a8d6a99889ebc2'),
    2: (26, '1c0f93c668b09cf6032eb9667b6a2d69e630293dc453882beca9f85b0058bb3f'),
    3: (42, 'da909743e0966557668dc255fa87778905e3f6bd8e3271a11516f7bb1f8f13c7'),
    4: (62, '0ad249fd6309815c396664408fd8b0b105e7cfc89fcf7e836dec1c00d1474e66'),
    5: (84, '5fab34936d0629968e62905729566cc692584e8bd06e30128cae7862b8277b0f'),
    6: (106, '41babb5dcad528e3a1ffab0f62644dfda7298b6e7d85a43ed9ced567c7c06c50'),
    7: (122, 'e4ea8051573d189d2ac1fc891cc2ee6473b132b59d9b211618ff87cb9fcfdf6e'),
    8: (152, '519be681a570bb6dc80c844bf9d5534a2307a43fc3ca3add59f3cc2335fbb24a'),
    9: (180, '559532b46aae1c5402fd892e006fb0ba5df6bfcc7bd35b1e784443be938e461f'),
    10: (213, 'e390ac0504fdc35ddffabe99ed1b379d52622207931c9af672982068731e1b71'),
}
# of ISO/IEC 18004: the 15 format bits of level M by mask, the 18 version bits, the centres of the alignment patterns
FORMAT = ('101010000010010', '101000100100101', '101111001111100', '101101101001011',
          '100010111111001', '100000011001110', '100111110010111', '100101010100000')
VERSION = {7: '000111110010010100', 8: '001000010110111100', 9: '001001101010011001', 10: '001010010011010011'}
ALIGN = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34), 7: (6, 22, 38), 8: (6, 24, 42), 9: (6, 26, 46), 10: (6, 28, 50)}
# level M: the check codewords of a block, and the data codewords of each block
BLOCKS = {1: (10, [16]), 2: (16, [28]), 3: (26, [44]), 4: (18, [32] * 2), 5: (24, [43] * 2), 6: (16, [27] * 4), 7: (18, [31] * 4),
          8: (22, [38] * 2 + [39] * 2), 9: (22, [36] * 3 + [37] * 2), 10: (26, [43] * 4 + [44])}
MASKS = (lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3,
         lambda r, c: (r // 2 + c // 3) % 2, lambda r, c: (r * c) % 2 + (r * c) % 3,
         lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2, lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2)


def gmul(a, b):
    """The product in GF(256) with 0x11d, by long multiplication."""
    p = 0
    while b:
        p ^= a if b & 1 else 0
        a = a << 1 ^ (0x11d if a & 0x80 else 0)
        b >>= 1
    return p


def read(m):
    """The text of a code, its version and its mask; AssertionError where anything of it is not as it should be."""
    size = len(m)
    version = (size - 17) // 4
    assert all(len(r) == size for r in m) and size == 17 + 4 * version and 1 <= version <= 10, size
    fixed = [[False] * size for _ in m]

    def block(r, c, rows):
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                if 0 <= r + i < size and 0 <= c + j < size:
                    assert m[r + i][c + j] == int(v), f'a pattern at {r + i},{c + j}'
                    fixed[r + i][c + j] = True
    finder = ['000000000', '011111110', '010000010', '010111010', '010111010', '010111010', '010000010', '011111110', '000000000']
    for r, c in ((-1, -1), (-1, size - 8), (size - 8, -1)):
        block(r, c, finder)
    for r in ALIGN[version]:
        for c in ALIGN[version]:
            if (r, c) not in ((6, 6), (6, size - 7), (size - 7, 6)):
                block(r - 2, c - 2, ['11111', '10001', '10101', '10001', '11111'])
    for i in range(8, size - 8):
        block(6, i, [str((i + 1) % 2)])
        block(i, 6, [str((i + 1) % 2)])
    block(size - 8, 8, ['1'])
    # the format bits, twice, the most significant first
    one = [(8, c) for c in (0, 1, 2, 3, 4, 5, 7, 8)] + [(r, 8) for r in (7, 5, 4, 3, 2, 1, 0)]
    two = [(size - 1 - i, 8) for i in range(7)] + [(8, size - 8 + i) for i in range(8)]
    got = [''.join(str(m[r][c]) for r, c in places) for places in (one, two)]
    assert got[0] == got[1] and got[0] in FORMAT, f'format {got}'
    for r, c in one + two:
        fixed[r][c] = True
    mask = FORMAT.index(got[0])
    if version >= 7:
        places = [(i // 3, size - 11 + i % 3) for i in range(17, -1, -1)]
        for p in (places, [(c, r) for r, c in places]):
            assert ''.join(str(m[r][c]) for r, c in p) == VERSION[version], 'version bits'
            for r, c in p:
                fixed[r][c] = True
    bits, up, right = [], True, size - 1
    while right > 0:
        right -= right == 6
        for r in (range(size - 1, -1, -1) if up else range(size)):
            bits += [m[r][c] ^ (MASKS[mask](r, c) == 0) for c in (right, right - 1) if not fixed[r][c]]
        up, right = not up, right - 2
    words = [int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits) // 8 * 8, 8)]
    ec, sizes = BLOCKS[version]
    assert len(words) == sum(sizes) + ec * len(sizes), 'codewords'
    assert not any(bits[len(words) * 8:]), 'remainder bits'
    blocks, at = [[] for _ in sizes], iter(words)
    for i in range(max(sizes)):
        for b, n in zip(blocks, sizes):
            if i < n:
                b.append(next(at))
    for _ in range(ec):
        for b in blocks:
            b.append(next(at))
    for b in blocks:
        root = 1
        for _ in range(ec):
            s = 0
            for w in b:
                s = gmul(s, root) ^ w
            assert s == 0, 'a syndrome is not zero'
            root = gmul(root, 2)
    data = ''.join(f'{w:08b}' for b, n in zip(blocks, sizes) for w in b[:n])
    head = 4 + (16 if version >= 10 else 8)
    assert data[:4] == '0100', 'byte mode'
    end = head + 8 * int(data[4:head], 2)
    text = bytes(int(data[i:i + 8], 2) for i in range(head, end, 8)).decode()
    rest = data[end:]
    assert set(rest[:4]) <= {'0'}, 'the terminator'
    rest = rest[4:]
    pad = len(rest) % 8
    assert '1' not in rest[:pad]
    assert [int(rest[i:i + 8], 2) for i in range(pad, len(rest), 8)] == [(236, 17)[k % 2] for k in range(len(rest) // 8)], 'the padding'
    return text, version, mask


def penalty(m):
    size, p = len(m), 0
    for lines in (m, list(zip(*m))):
        for line in lines:
            s = ''.join(map(str, line))
            p += sum(len(x.group()) - 2 for x in re.finditer('0{5,}|1{5,}', s))
            p += 40 * sum(s.startswith(w, i) for i in range(size) for w in ('10111010000', '00001011101'))
    p += 3 * sum(m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1] for r in range(size - 1) for c in range(size - 1))
    dark = 100 * sum(map(sum, m)) / size ** 2
    return p + 10 * int(abs(dark - 50) // 5)


@unittest.skipUnless(NODE, 'node is not installed')
class Qr(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            with open(os.path.join(WEB, 'qr.js'), encoding='utf-8') as f:
                cls.js = f.read()
        except OSError:
            cls.js = None

    def run_js(self, body):
        self.assertIsNotNone(self.js, 'web/qr.js is not there')
        r = subprocess.run([NODE, '-e', f'{self.js}\nprocess.stdout.write(JSON.stringify((() => {{{body}}})()));'],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_check_codewords_of_a_known_example(self):
        # HELLO WORLD at 1-M, the example of the guides to the standard
        self.assertEqual(self.run_js('return Array.from(qrCheck([32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17], 10));'),
                         [196, 35, 39, 119, 235, 215, 231, 226, 93, 23])

    def test_each_version_is_module_for_module_what_another_program_makes(self):
        for v, (n, digest) in KNOWN.items():
            ms = self.run_js(f'return [0, 1, 2, 3, 4, 5, 6, 7].map((k) => qrMatrix({json.dumps(TEXT[:n])}, k));')
            got = [hashlib.sha256(''.join(str(b) for r in m for b in r).encode()).hexdigest() for m in ms]
            self.assertIn(digest, got, f'version {v}')

    def test_every_version_and_mask_is_read_back(self):
        for v, (n, _) in KNOWN.items():
            for k, m in enumerate(self.run_js(f'return [0, 1, 2, 3, 4, 5, 6, 7].map((k) => qrMatrix({json.dumps(TEXT[:n])}, k));')):
                with self.subTest(version=v, mask=k):
                    self.assertEqual(read(m), (TEXT[:n], v, k))

    def test_every_length_a_link_may_have(self):
        for n, m in enumerate(self.run_js(f'const t = {json.dumps(TEXT)}; return Array.from({{ length: 213 }}, (_, i) => qrMatrix(t.slice(0, i + 1)));'), 1):
            text, version, _ = read(m)
            self.assertEqual(text, TEXT[:n])
            self.assertTrue(version == 1 or n > sum(BLOCKS[version - 1][1]) - 2, n)   # no larger than it must be

    def test_the_mask_is_the_one_of_the_least_penalty(self):
        for n in (14, 62, 122, 213):
            ms = self.run_js(f'const t = {json.dumps(TEXT[:n])}; return [0, 1, 2, 3, 4, 5, 6, 7].map((k) => qrMatrix(t, k)).concat([qrMatrix(t)]);')
            ps = [penalty(m) for m in ms]
            self.assertEqual(ps[8], min(ps[:8]))

    def test_what_is_too_long_gives_none_and_utf8_is_read(self):
        self.assertIsNone(self.run_js('return qrMatrix("x".repeat(214));'))
        self.assertEqual(read(self.run_js('return qrMatrix("båt");'))[0], 'båt')

    def test_the_drawing_is_dark_on_white_with_four_modules_around(self):
        m, svg = self.run_js(f'const m = qrMatrix({json.dumps(TEXT[:62])}); return [m, qrSvg(m)];')
        root, ns = ET.fromstring(svg), '{http://www.w3.org/2000/svg}'
        size = len(m) + 8
        self.assertEqual(root.get('viewBox'), f'0 0 {size} {size}')
        self.assertEqual(root.get('shape-rendering'), 'crispEdges')
        ground, path = list(root)
        self.assertEqual((ground.tag, ground.get('width'), ground.get('height'), ground.get('fill')), (ns + 'rect', str(size), str(size), '#fff'))
        self.assertEqual(path.get('fill'), '#000')
        self.assertNotIn('currentColor', svg)
        drawn = [[0] * size for _ in range(size)]
        d = path.get('d')
        self.assertRegex(d, r'^(M\d+ \d+h\d+v1h-\d+z)+$')
        for x, y, w, back in re.findall(r'M(\d+) (\d+)h(\d+)v1h-(\d+)z', d):
            self.assertEqual(w, back)
            for i in range(int(w)):
                drawn[int(y)][int(x) + i] = 1
        self.assertEqual([r[4:-4] for r in drawn[4:-4]], m)
        self.assertEqual(sum(map(sum, drawn)), sum(map(sum, m)))   # nothing in the quiet zone


if __name__ == '__main__':
    unittest.main()
