// The QR code of a pairing link (#168), written here so that the page needs no package: ISO/IEC 18004, byte mode, level M
// (15 % of it may be lost), versions 1 to 10, so a text of at most 213 bytes. qrMatrix gives the modules, qrSvg the
// drawing. tests/test_qr.py holds it against another program's codes and reads each one back.
// Of each version, the check codewords of a block, and the data codewords of each block.
const QR_BLOCKS = [null, [10, [16]], [16, [28]], [26, [44]], [18, [32, 32]], [24, [43, 43]], [16, [27, 27, 27, 27]], [18, [31, 31, 31, 31]],
  [22, [38, 38, 39, 39]], [22, [36, 36, 36, 37, 37]], [26, [43, 43, 43, 43, 44]]];
const QR_MASKS = [(r, c) => (r + c) % 2, (r) => r % 2, (r, c) => c % 3, (r, c) => (r + c) % 3, (r, c) => ((r >> 1) + Math.floor(c / 3)) % 2,
  (r, c) => (r * c) % 2 + (r * c) % 3, (r, c) => ((r * c) % 2 + (r * c) % 3) % 2, (r, c) => ((r + c) % 2 + (r * c) % 3) % 2];
// GF(256) with 0x11d: the powers of 2 (twice round, so that a sum of two logarithms needs no modulo), and the logarithms.
const QR_EXP = [], QR_LOG = [];
for (let i = 0, x = 1; i < 510; i++) { QR_EXP[i] = x; if (i < 255) QR_LOG[x] = i; x <<= 1; if (x > 255) x ^= 0x11d; }
const qrMul = (a, b) => a && b ? QR_EXP[QR_LOG[a] + QR_LOG[b]] : 0;

// The n check codewords of a block: what is left of it over the product of (x - 2^i), i from 0 to n - 1.
function qrCheck(data, n) {
  let g = [1];
  for (let i = 0; i < n; i++) g = [...g, 0].map((v, j) => v ^ (j ? qrMul(g[j - 1], QR_EXP[i]) : 0));
  const rest = [...data, ...Array(n).fill(0)];
  for (let i = 0; i < data.length; i++) { const f = rest[i]; if (f) g.forEach((v, j) => { rest[i + j] ^= qrMul(v, f); }); }
  return rest.slice(data.length);
}
// The codewords in the order they are laid: the blocks' data in turn, then their checks in turn.
function qrWords(bytes, version) {
  const [ec, sizes] = QR_BLOCKS[version], room = sizes.reduce((a, b) => a + b, 0);
  const bits = [], put = (v, n) => { for (let i = n - 1; i >= 0; i--) bits.push(v >> i & 1); };
  put(4, 4);
  put(bytes.length, version > 9 ? 16 : 8);
  bytes.forEach((b) => put(b, 8));
  put(0, Math.min(4, room * 8 - bits.length));
  while (bits.length % 8) bits.push(0);
  const data = [];
  for (let i = 0; i < bits.length; i += 8) data.push(parseInt(bits.slice(i, i + 8).join(''), 2));
  for (let i = 0; data.length < room; i++) data.push(i % 2 ? 17 : 236);
  let at = 0;
  const blocks = sizes.map((n) => data.slice(at, at += n)), checks = blocks.map((b) => qrCheck(b, ec)), out = [];
  for (let i = 0; i < sizes[sizes.length - 1]; i++) for (const b of blocks) if (i < b.length) out.push(b[i]);
  for (let i = 0; i < ec; i++) for (const c of checks) out.push(c[i]);
  return out;
}
// v and the bits that guard it: what is left of it, moved up n bits, over the generator g, in GF(2).
function qrGuard(v, n, g) {
  let rest = v << n;
  const top = 31 - Math.clz32(g);
  while (rest && 31 - Math.clz32(rest) >= top) rest ^= g << (31 - Math.clz32(rest) - top);
  return v << n | rest;
}
// How hard a code is to read, by the standard's four rules: the mask with the least is taken.
function qrPenalty(m) {
  const n = m.length;
  let p = 0, dark = 0;
  for (const turned of [false, true]) {
    for (let i = 0; i < n; i++) {
      let line = '';
      for (let j = 0; j < n; j++) line += turned ? m[j][i] : m[i][j];
      for (const run of line.match(/0{5,}|1{5,}/g) || []) p += run.length - 2;
      for (let j = 0; j + 11 <= n; j++) { const w = line.slice(j, j + 11); if (w === '10111010000' || w === '00001011101') p += 40; }
    }
  }
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      dark += m[r][c];
      if (r && c && m[r][c] === m[r - 1][c] && m[r][c] === m[r][c - 1] && m[r][c] === m[r - 1][c - 1]) p += 3;
    }
  }
  return p + 10 * Math.floor(Math.abs(dark * 20 - n * n * 10) / (n * n));
}
// The code of a text: its rows of modules, 1 dark and 0 light; null where it is too long. mask is for the tests.
function qrMatrix(text, mask = null) {
  const bytes = Array.from(new TextEncoder().encode(text));
  const version = QR_BLOCKS.findIndex((b, v) => b && bytes.length + (v > 9 ? 3 : 2) <= b[1].reduce((x, y) => x + y, 0));
  if (version < 0) return null;
  const n = 17 + 4 * version, m = Array.from({ length: n }, () => Array(n).fill(0)), fixed = m.map((r) => r.slice());
  const set = (r, c, v) => { if (r >= 0 && c >= 0 && r < n && c < n) { m[r][c] = v ? 1 : 0; fixed[r][c] = 1; } };
  for (let i = 0; i < n; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }
  const square = (r, c, far, light) => { for (let y = -far; y <= far; y++) for (let x = -far; x <= far; x++) set(r + y, c + x, !light.includes(Math.max(Math.abs(y), Math.abs(x)))); };
  for (const [r, c] of [[3, 3], [3, n - 4], [n - 4, 3]]) square(r, c, 4, [2, 4]);
  const places = version === 1 ? [] : version < 7 ? [6, n - 7] : [6, (n - 1) / 2, n - 7];
  for (const r of places) for (const c of places) if (!(r === 6 && c === 6) && !(r === 6 && c === n - 7) && !(r === n - 7 && c === 6)) square(r, c, 2, [1]);
  const format = (k) => {   // level M is 00, then the mask; laid twice
    const f = qrGuard(k, 10, 0x537) ^ 0x5412, bit = (i) => f >> i & 1;
    for (let i = 0; i < 15; i++) {
      if (i < 8) { set(i < 6 ? i : i + 1, 8, bit(i)); set(8, n - 1 - i, bit(i)); }
      else { set(8, i === 8 ? 7 : 14 - i, bit(i)); set(n - 15 + i, 8, bit(i)); }
    }
    set(n - 8, 8, 1);
  };
  format(0);   // its place is taken before the data is laid
  if (version > 6) {
    const v = qrGuard(version, 12, 0x1f25);
    for (let i = 0; i < 18; i++) { const a = Math.floor(i / 3), b = n - 11 + i % 3; set(a, b, v >> i & 1); set(b, a, v >> i & 1); }
  }
  const words = qrWords(bytes, version);
  let at = 0, up = true;
  for (let right = n - 1; right > 0; right -= 2) {
    if (right === 6) right = 5;   // the column of the timing is stepped over
    for (let i = 0; i < n; i++) {
      const r = up ? n - 1 - i : i;
      for (const c of [right, right - 1]) if (!fixed[r][c]) { m[r][c] = at < words.length * 8 ? words[at >> 3] >> (7 - at % 8) & 1 : 0; at++; }
    }
    up = !up;
  }
  const masked = (k) => { format(k); return m.map((row, r) => row.map((v, c) => fixed[r][c] || QR_MASKS[k](r, c) ? v : v ^ 1)); };
  if (mask !== null) return masked(mask);
  let best = null, least = Infinity;
  for (let k = 0; k < 8; k++) { const x = masked(k), p = qrPenalty(x); if (p < least) { best = x; least = p; } }
  return best;
}
// The drawing, as SVG: dark on white whatever the page's theme, with the 4 light modules around that a reader needs.
function qrSvg(m) {
  const n = m.length + 8;
  let d = '';
  m.forEach((row, r) => {
    for (let c = 0; c < row.length; c++) {
      if (!row[c]) continue;
      const from = c;
      while (row[c + 1]) c++;
      const w = c - from + 1;
      d += `M${from + 4} ${r + 4}h${w}v1h-${w}z`;
    }
  });
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${n} ${n}" width="240" height="240" shape-rendering="crispEdges" role="img" aria-label="QR code of the pairing link"><rect width="${n}" height="${n}" fill="#fff"/><path fill="#000" d="${d}"/></svg>`;
}
