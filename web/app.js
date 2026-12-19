// bosun web: the page. Plain JavaScript; the state comes from /events (Server-Sent Events) and the right pane
// from /api/job/<queue>/<id>. Nothing is fetched from anywhere but this server.
'use strict';

let state = null;      // the last state from the server
let skew = 0;          // the server's clock less this one, in seconds
let range = 24;        // hours shown by the load and memory charts
let ranged = null;     // the samples of a range other than 24 hours
let detailKey = null;  // "<queue>/<id>" of the job in the right pane
let resourceKey = null; // the name of the resource in the right pane
let longKey = null;    // "<user>/<label>" of the long-running job in the right pane (#143)
let kpiKey = null;     // the bar of a chart of quality in the right pane: defects/<release>/<open|closed>, stops/<milestone>/<role>, pieces/<milestone>
let view = 'main';     // the page in the middle: main (the jobs), resources or settings

const $ = (id) => document.getElementById(id);
const now = () => Date.now() / 1000 + skew;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function dur(s) {
  if (s == null || isNaN(s)) return '';
  s = Math.max(0, Math.round(s));
  if (s < 60) return s + 's';
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}h${String(m).padStart(2, '0')}m` : `${m}m`;
}
function at(t) {
  if (!t) return '';
  const d = new Date(t * 1000), today = new Date(now() * 1000);
  const hm = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
  return d.toDateString() === today.toDateString() ? hm : d.toLocaleDateString([], { weekday: 'short' }) + ' ' + hm;
}
function tok(n) {
  if (n == null) return '';
  if (n >= 1e9) return (n / 1e9).toFixed(1) + 'G';
  if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
  if (n >= 1e3) return Math.round(n / 1e3) + 'k';
  return String(n);
}
// Token figures are estimates, and say so: "≈", and a tooltip with why.
const ESTIMATE = 'An estimate: a transcript is matched to a job by its folder and its start, and a repeated usage line is counted once.';
const est = (n, more) => n == null ? '' : `<span title="${esc(ESTIMATE + (more ? ' ' + more : ''))}">≈${tok(n)}</span>`;

// ---- motion (#56): short (150–300 ms), never in the way of a click, and none where the browser asks for less ----
// The page is drawn as text, as before, but a live update patches the page to that text (morph) rather than replace
// it: a row, a card or a slot's box is kept by its key (data-key, data-card, data-job, data-kpi) and an element by its
// place, so that what is new is inserted (and its CSS animation of entry plays once), what is gone removed, and what
// stays keeps its node, so its transitions run. Around a patch, flip() glides what moved from where it was, and fades
// out what left. A changed figure eases to its new value. input.css stops it all under prefers-reduced-motion, and
// every animation of the script asks moving() first.
const REDUCED = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : { matches: true };
const moving = () => !REDUCED.matches;
const MS = 250;
function anim(el, frames, ms = MS, easing = 'ease-out') {
  if (!moving() || !el.animate) return null;
  return el.animate(frames, { duration: ms, easing });
}
// A value's numbers, and the text around them. In an attribute only numbers with a point are taken (the charts write
// their coordinates so): a whole number there, as the flags of an arc, is part of the shape.
function parts(s, dotted) {
  const re = dotted ? /-?\d+\.\d+/g : /\d+(?:\.\d+)?/g, nums = [], strs = [];
  let last = 0, m;
  while ((m = re.exec(s))) { strs.push(s.slice(last, m.index)); nums.push(m[0]); last = m.index + m[0].length; }
  strs.push(s.slice(last));
  return { nums, strs };
}
function shapeOf(p) {
  return p.nums.length + ':' + p.strs.join('\u0000');
}
// A number written as another is: its decimals, and its leading zero (the minutes of 1h05m).
function fmt(v, like) {
  const s = v.toFixed((like.split('.')[1] || '').length);
  return /^0\d/.test(like) ? s.padStart(like.length, '0') : s;
}
// A value that changes eases to its new one where both have one shape; else it is set. ends: a node's or element's
// values on their way, by name ('' for a text node), with where they end.
const ends = new WeakMap();
const endOf = (o, name) => { const m = ends.get(o); return m && m.has(name) ? m.get(name).to : undefined; };
function ease(o, name, from, to, set, dotted) {
  let m = ends.get(o);
  if (!m) ends.set(o, (m = new Map()));
  const was = m.get(name);
  if (was) { cancelAnimationFrame(was.raf); m.delete(name); }
  const a = parts(from, dotted), b = parts(to, dotted);
  if (!moving() || from === to || shapeOf(a) !== shapeOf(b)) { set(to); return; }
  const t0 = performance.now(), job = { to, raf: 0 };
  m.set(name, job);
  const step = (t) => {
    const k = Math.min(1, (t - t0) / MS), e = 1 - (1 - k) ** 3;
    if (k >= 1) { m.delete(name); set(to); return; }
    set(b.strs.map((s, i) => s + (i < b.nums.length ? fmt(+a.nums[i] + (b.nums[i] - a.nums[i]) * e, b.nums[i]) : '')).join(''));
    job.raf = requestAnimationFrame(step);
  };
  job.raf = requestAnimationFrame(step);
}
// The text of an element that holds only text, eased.
function setText(el, s) {
  const n = el.firstChild;
  if (!n || n.nodeType !== 3 || n.nextSibling) { el.textContent = s; return; }
  if ((endOf(n, '') ?? n.nodeValue) !== s) ease(n, '', n.nodeValue, s, (v) => { n.nodeValue = v; }, false);
}
// Patch el's children to the HTML given.
const keyOf = (n) => n.nodeType !== 1 ? null
  : n.getAttribute('data-key') ?? n.getAttribute('data-card') ?? n.getAttribute('data-job') ?? n.getAttribute('data-kpi');
const alike = (a, b) => a.nodeType === b.nodeType && (a.nodeType !== 1 || a.tagName === b.tagName) && keyOf(a) === keyOf(b);
const SVG_EASED = new Set(['d', 'x', 'y', 'width', 'height', 'y1', 'y2']);
let moved = [];   // the nodes a patch moved: a node put back in the page plays its CSS animations of entry again
function morph(el, html) {
  const t = document.createElement('template');
  t.innerHTML = html;
  moved = [];
  morphKids(el, t.content);
  for (const n of moved) n.getAnimations({ subtree: true }).forEach((a) => { if (a instanceof CSSAnimation) a.finish(); });
}
function morphKids(old, nu) {
  const keyed = new Map();
  for (const c of old.childNodes) { const k = keyOf(c); if (k != null) keyed.set(k, c); }
  let cur = old.firstChild;
  for (const n of [...nu.childNodes]) {
    const k = keyOf(n);
    let match = null;
    if (k != null) { match = keyed.get(k) || null; if (match && !alike(match, n)) match = null; if (match) keyed.delete(k); }
    else { let c = cur; while (c && keyOf(c) != null) c = c.nextSibling; if (c && alike(c, n)) match = c; }
    if (!match) { old.insertBefore(n, cur); continue; }
    if (match === cur) cur = cur.nextSibling; else { old.insertBefore(match, cur); if (match.nodeType === 1) moved.push(match); }
    morphNode(match, n);
  }
  while (cur) { const next = cur.nextSibling; old.removeChild(cur); cur = next; }
}
function morphNode(a, b) {
  // an element drawn by code of its own (a job's log, #59) is left to it, while it shows the same thing
  if (a.nodeType === 1 && a.hasAttribute('data-own') && a.getAttribute('data-own') === b.getAttribute('data-own')) return;
  if (a.nodeType !== 1) {
    if ((endOf(a, '') ?? a.nodeValue) === b.nodeValue) return;
    if (a.nodeType === 3 && a.parentElement && a.parentElement.closest('.tabular-nums')) ease(a, '', a.nodeValue, b.nodeValue, (v) => { a.nodeValue = v; }, false);
    else a.nodeValue = b.nodeValue;
    return;
  }
  for (const n of a.getAttributeNames()) if (!b.hasAttribute(n)) a.removeAttribute(n);
  for (const n of b.getAttributeNames()) {
    const v = b.getAttribute(n), was = a.getAttribute(n);
    if ((endOf(a, n) ?? was) === v) continue;
    if (was != null && a instanceof SVGElement && SVG_EASED.has(n)) ease(a, n, was, v, (x) => a.setAttribute(n, x), true);
    else a.setAttribute(n, v);
  }
  morphKids(a, b);
}
// Run change(), and glide each element of root with one of attrs from where it was to where it is; one gone fades out
// where it was. Only what was in sight is moved.
function flip(root, attrs, change) {
  if (!moving()) { change(); return; }
  const sel = attrs.map((a) => `[${a}]`).join(','), key = (e) => attrs.map((a) => e.getAttribute(a)).join('|');
  const before = new Map(), vh = window.innerHeight;
  for (const e of root.querySelectorAll(sel)) {
    const r = e.getBoundingClientRect();
    if (r.height && r.bottom > 0 && r.top < vh) before.set(key(e), { r, e, cells: e.tagName === 'TR' ? [...e.cells].map((c) => c.getBoundingClientRect().width) : null });
  }
  change();
  const after = new Set();
  for (const e of root.querySelectorAll(sel)) {
    const k = key(e), b = before.get(k);
    after.add(k);
    if (!b) continue;
    const r = e.getBoundingClientRect(), dx = b.r.left - r.left, dy = b.r.top - r.top;
    if (!r.height) continue;
    if (b.e !== e) e.getAnimations().forEach((x) => x.cancel());   // come from another group: it glides, it does not fade in
    if (Math.abs(dx) >= 1 || Math.abs(dy) >= 1) anim(e, [{ transform: `translate(${dx}px,${dy}px)` }, { transform: 'none' }]);
  }
  for (const [k, b] of before) if (!after.has(k) && !b.e.isConnected) ghost(b);
}
// A copy of what left, where it was, fading; a click goes through it.
function ghost({ r, e, cells }) {
  let g = e;
  if (cells) {   // a row needs a table, and its cells their widths
    [...e.cells].forEach((c, i) => { c.style.width = cells[i] + 'px'; });
    g = document.createElement('table');
    g.style.cssText = `width:${r.width}px;border-collapse:collapse;table-layout:fixed`;
    g.createTBody().append(e);
  }
  const w = document.createElement('div');
  w.style.cssText = `position:fixed;left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px;pointer-events:none;z-index:40;overflow:hidden`;
  w.append(g);
  document.body.append(w);
  const a = anim(w, [{ opacity: 1 }, { opacity: 0 }], 200, 'ease-in');
  if (a) a.onfinish = () => w.remove(); else w.remove();
}

// ---- colours: data colours are set as attributes, so they hold in any stylesheet ----
const QUEUE = { builds: '#f59e0b', sessions: '#38bdf8', plans: '#a78bfa' };
const GROUP = { feature: '#38bdf8', enhancement: '#34d399', defect: '#fb7185', other: '#f59e0b', all: '#94a3b8' };
const MORE = ['#a78bfa', '#f472b6', '#a3e635', '#2dd4bf', '#e879f9'];
// A label's colour: its own where it has one, else one of MORE by its place among BOSUN_SIZES.
const groupColour = (g, i) => GROUP[g] || MORE[i % MORE.length];
function modelColour(m) {
  if (/opus/.test(m)) return '#a78bfa';
  if (/sonnet/.test(m)) return '#38bdf8';
  if (/haiku/.test(m)) return '#34d399';
  return '#f59e0b';
}

// ---- resource icons: simple original glyphs, each in its own colour, with its name (and model) as a tooltip ----
const ICONS = {
  claude: ['Claude (a hosted model)', '<path d="M8 1.5C8.6 5.6 10.4 7.4 14.5 8 10.4 8.6 8.6 10.4 8 14.5 7.4 10.4 5.6 8.6 1.5 8 5.6 7.4 7.4 5.6 8 1.5z" fill="currentColor"/>'],
  ollama: ['Ollama (a model on this machine)', '<rect x="2.5" y="3" width="11" height="7.5" rx="1" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M6 13h4M8 10.5V13" stroke="currentColor" stroke-width="1.4"/><circle cx="8" cy="6.75" r="1.4" fill="currentColor"/>'],
  container: ['a container', '<path d="M8 2l5.5 3v6L8 14l-5.5-3V5z M2.5 5L8 8l5.5-3 M8 8v6" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/>'],
  gpu: ['a GPU', '<rect x="1.5" y="4" width="13" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.3"/><circle cx="10" cy="8" r="2.2" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M4 7h2M4 9h2" stroke="currentColor" stroke-width="1.3"/>'],
  hil: ['a HIL rig', '<rect x="4" y="4" width="8" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M6 1.5v2.5M10 1.5v2.5M6 12v2.5M10 12v2.5M1.5 6h2.5M1.5 10h2.5M12 6h2.5M12 10h2.5" stroke="currentColor" stroke-width="1.3"/>'],
};
const ICON_COLOUR = { claude: '#e8825f', ollama: '#e2e8f0', container: '#f59e0b', gpu: '#a3e635', hil: '#f472b6' };
function icon(name, more) {
  const [title, body] = ICONS[name] || [name, '<circle cx="8" cy="8" r="3" fill="currentColor"/>'];
  return `<svg viewBox="0 0 16 16" class="inline-block h-4 w-4 shrink-0" style="color:${ICON_COLOUR[name] || '#94a3b8'}" role="img"><title>${esc(title + (more ? ': ' + more : ''))}</title>${body}</svg>`;
}
// A job's icons: what it needs, the model (Claude or Ollama) and its runner named in the tooltip where they are known.
function icons(j) {
  const model = [(j.models || []).join(', '), j.runner ? `runner ${j.runner}` : ''].filter(Boolean).join('; ');
  return `<span class="inline-flex items-center gap-1 align-middle">${(j.icons || []).map((n) =>
    icon(n, n === 'claude' || n === 'ollama' ? model : '')).join('')}</span>`;
}

// ---- charts, drawn as SVG ----
const CW = 288;
function frame(h, inner) {
  return `<svg viewBox="0 0 ${CW} ${h}" class="chart-in block w-full" preserveAspectRatio="none">${inner}</svg>`;
}
function lineChart({ xs, series, h = 64, ymax, ref }) {
  if (!xs.length) return frame(h, `<text x="4" y="${h / 2}" fill="#64748b" font-size="11">no samples yet</text>`);
  const x0 = xs[0], x1 = xs[xs.length - 1] || x0 + 1;
  const top = Math.max(ymax ?? 0, ref ?? 0, ...series.flatMap((s) => s.values.filter((v) => v != null))) || 1;
  const X = (x) => ((x - x0) / (x1 - x0 || 1)) * (CW - 2) + 1, Y = (y) => h - 2 - (y / top) * (h - 6);
  let out = '';
  if (ref != null) out += `<line x1="0" x2="${CW}" y1="${Y(ref).toFixed(1)}" y2="${Y(ref).toFixed(1)}" stroke="#475569" stroke-dasharray="3 3"/>`;
  for (const s of series) {   // a series is filled below its line, or thin: a fine line behind the others
    let d = '', pen = false;
    s.values.forEach((v, i) => { if (v == null) { pen = false; return; } d += `${pen ? 'L' : 'M'}${X(xs[i]).toFixed(1)},${Y(v).toFixed(1)}`; pen = true; });
    if (s.fill && d) out += `<path d="${d}L${X(xs[xs.length - 1]).toFixed(1)},${h}L${X(xs[0]).toFixed(1)},${h}Z" fill="${s.colour}" fill-opacity="0.15"/>`;
    out += `<path d="${d}" fill="none" stroke="${s.colour}" stroke-width="${s.thin ? 0.75 : 1.5}"${s.thin ? ' stroke-opacity="0.7"' : ''} vector-effect="non-scaling-stroke"/>`;
  }
  return frame(h, out);
}
function barChart({ labels, stacks, h = 56, titles }) {
  const n = labels.length;
  if (!n) return frame(h, '');
  const tot = labels.map((_, i) => stacks.reduce((a, s) => a + (s.values[i] || 0), 0));
  const top = Math.max(...tot) || 1, bw = CW / n;
  let out = '';
  labels.forEach((l, i) => {
    let y = h;
    for (const s of stacks) {
      const v = s.values[i] || 0;
      if (!v) continue;
      const bh = (v / top) * (h - 4);
      y -= bh;
      out += `<rect data-key="${esc(l + '/' + s.label)}" x="${(i * bw + 1).toFixed(1)}" y="${y.toFixed(1)}" width="${Math.max(bw - 2, 1).toFixed(1)}" height="${bh.toFixed(1)}" fill="${s.colour}"><title>${esc(l)} ${esc(s.label)}: ${esc(titles ? titles(v) : v)}</title></rect>`;
    }
  });
  return frame(h, out);
}
function legend(items) {
  return `<div class="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-slate-400">${items.map(([c, l]) =>
    `<span class="inline-flex items-center gap-1"><span class="inline-block h-2 w-2 rounded-sm" style="background:${c}"></span>${esc(l)}</span>`).join('')}</div>`;
}
// ---- the left column's cards, arranged by the person (#56): hidden, shown, and in an order of their own, kept in
// this browser. CARDS is the default order; a card the browser's layout does not name (a new one) comes after the card
// before it by default.
const CARDS = [['resources', 'Resources'], ['tokens', 'Tokens a day'], ['merged', 'Merged a day'], ['lengths', 'Median length per label'],
  ['time', 'Session time by label'], ['waits', 'Waiting for a person'], ['defects', 'Defects by release found in'], ['stops', 'Stops for a person']];
const DEFAULT_ORDER = CARDS.map((c) => c[0]);
const CARD_KEY = 'bosun-web.cards';
const cardTitle = (id) => (CARDS.find((c) => c[0] === id) || [id, id])[1];
// The layout from what was kept: every card once, in its order, and the ones hidden.
function layoutOf(v) {
  const known = new Set(DEFAULT_ORDER), kept = v && typeof v === 'object' ? v : {};
  const order = (Array.isArray(kept.order) ? kept.order : []).filter((id, i, a) => known.has(id) && a.indexOf(id) === i);
  DEFAULT_ORDER.forEach((id, i) => {
    if (order.includes(id)) return;
    const prev = DEFAULT_ORDER.slice(0, i).reverse().find((p) => order.includes(p));
    order.splice(prev ? order.indexOf(prev) + 1 : 0, 0, id);
  });
  return { order, hidden: new Set((Array.isArray(kept.hidden) ? kept.hidden : []).filter((id) => known.has(id))) };
}
// The order with id put before another card, or last.
function placeBefore(order, id, before) {
  if (id === before) return order.slice();
  const out = order.filter((x) => x !== id), i = before == null ? -1 : out.indexOf(before);
  out.splice(i < 0 ? out.length : i, 0, id);
  return out;
}
let layout = layoutOf((() => { try { return JSON.parse(localStorage.getItem(CARD_KEY)); } catch (e) { return null; } })());
function setLayout(next) {
  layout = next;
  try { localStorage.setItem(CARD_KEY, JSON.stringify({ order: layout.order, hidden: [...layout.hidden] })); } catch (e) { /* kept for this page only */ }
  renderCardMenu();
  if (state) renderCharts();
}
// The menu at the top of the column: every card, in the column's order, with a check to show it; and Reset.
function renderCardMenu() {
  $('cards-list').innerHTML = layout.order.map((id) => `<label class="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 hover:bg-slate-800">
    <input type="checkbox" data-card-show="${id}" ${layout.hidden.has(id) ? '' : 'checked'} class="accent-sky-500">${esc(cardTitle(id))}</label>`).join('') +
    `<div class="mt-1 flex items-center justify-between gap-2 border-t border-slate-800 px-1.5 pt-1.5"><span class="text-[11px] text-slate-500">drag a card by its handle, or Alt+↑ Alt+↓</span>
    <button type="button" id="cards-reset" title="Every card shown, in the default order" class="rounded px-1.5 py-0.5 text-sky-400 hover:bg-slate-800">Reset</button></div>`;
}
const GRIP = '<svg viewBox="0 0 16 16" class="h-3.5 w-3.5" aria-hidden="true" fill="currentColor"><circle cx="6" cy="4" r="1.2"/><circle cx="10" cy="4" r="1.2"/><circle cx="6" cy="8" r="1.2"/><circle cx="10" cy="8" r="1.2"/><circle cx="6" cy="12" r="1.2"/><circle cx="10" cy="12" r="1.2"/></svg>';
// A card's handle: dragged, it moves the card; focused, Alt+↑ and Alt+↓ move it.
function handle(id) {
  return `<button type="button" data-card-handle="${id}" title="Drag to move the card; or Alt+↑, Alt+↓" aria-label="Move the card ${esc(cardTitle(id))}: drag it, or Alt+Up and Alt+Down"
    class="-ml-1 mr-1 shrink-0 cursor-grab touch-none rounded p-0.5 text-slate-600 hover:bg-slate-800 hover:text-slate-300 focus:outline-none focus-visible:text-slate-300 focus-visible:ring-1 focus-visible:ring-sky-500 active:cursor-grabbing">${GRIP}</button>`;
}
const cardAttrs = (id) => `data-card="${id}" class="card-in rounded-lg border border-slate-800 bg-slate-900 p-3"`;
const shownIds = () => [...$('cards').querySelectorAll(':scope > [data-card]')].map((e) => e.dataset.card);
function moveCard(id, before) {
  if (!layout.order.includes(id)) return;
  setLayout({ order: placeBefore(layout.order, id, before), hidden: layout.hidden });
}

// ---- the drag of a card (#56) or of a waiting job in Queued (#72) ----
// The item lifts and follows the pointer; the item itself stays in the list as the gap where it would land, a faint
// outline of it (.drag-gap), and the others slide aside (flip) as the gap moves; on the drop the lifted copy settles
// into the gap. Alt+↑ and Alt+↓ on a focused grip glide it one place. Under reduced motion the gap and the outline show,
// with no sliding. While a list is dragged, the live updates leave it as it is (held), and patch it after the drop.
// A job is moved by the server (bosun move); until the queue shows the order the drop made, the page holds that order.
let drag = null;      // the drag: list ('cards' or 'rows'), queue, el (the gap), lift, where it began, the order then
let press = null;     // a press on a grip, a drag once the pointer has moved
let pending = null;   // the order of a queue a drop made, held until the queue shows it: { queue, order, until }
const held = (list) => !!drag && drag.list === list;
// Where a drop lands: the index, among the others, of the first whose middle is below the pointer.
function landing(mids, y) {
  let i = 0;
  while (i < mids.length && mids[i] < y) i++;
  return i;
}
// The move of id when it lands at index at among the others of order: before the next of them, or after the last;
// null where it was.
function dropOf(order, id, at) {
  const i = order.indexOf(id), others = order.filter((x) => x !== id);
  if (i < 0 || at === i || !others.length) return null;
  return at < others.length ? { where: 'before', other: others[at] } : { where: 'after', other: others[others.length - 1] };
}
// The move of Alt+↑ (up) or Alt+↓: one place, before the one above or after the one below; null at an end.
function stepOf(order, id, up) {
  const i = order.indexOf(id), j = i + (up ? -1 : 1);
  if (i < 0 || j < 0 || j >= order.length) return null;
  return { where: up ? 'before' : 'after', other: order[j] };
}
// The keys of a list, with those that order names put in its order in the places they hold; the others stay.
function heldOrder(keys, order) {
  const want = order.filter((k) => keys.includes(k)), mine = new Set(want);
  let n = 0;
  return keys.map((k) => mine.has(k) ? want[n++] : k);
}
// The order after a move.
function afterMove(order, id, mv) {
  const out = order.filter((x) => x !== id);
  out.splice(out.indexOf(mv.other) + (mv.where === 'after' ? 1 : 0), 0, id);
  return out;
}
// The items a drag moves among, in the page's order: the cards shown, or the waiting jobs with a grip of one queue.
function dragItems(list, queue) {
  if (list === 'cards') return [...$('cards').querySelectorAll(':scope > [data-card]')];
  return [...$('queued').querySelectorAll('tr[data-job]')].filter((r) => r.dataset.job.startsWith(queue + '/') && r.querySelector('[data-row-grip]'));
}
const itemId = (e) => e.dataset.card ?? e.dataset.job;
const boxOf = (d) => d.list === 'cards' ? $('cards') : d.el.closest('table');
// The top of an element where the layout has it, not where an animation shows it: offsetTop leaves transforms out.
function layoutTop(e, box) {
  return box.getBoundingClientRect().top + e.offsetTop - (e.offsetParent === box ? 0 : box.offsetTop);
}
// The lifted copy: fixed where the item is, raised (input.css, .drag-up), taking no click.
function liftOf(el, r) {
  const c = el.cloneNode(true);
  for (const a of ['data-card', 'data-job', 'data-key']) c.removeAttribute(a);
  let inner = c;
  if (el.tagName === 'TR') {   // a row needs a table, and its cells their widths
    [...c.cells].forEach((td, i) => { td.style.width = el.cells[i].getBoundingClientRect().width + 'px'; });
    inner = document.createElement('table');
    inner.style.cssText = `width:${r.width}px;border-collapse:collapse;table-layout:fixed`;
    inner.createTBody().append(c);
  }
  const w = document.createElement('div'), skin = document.createElement('div');
  w.style.cssText = `position:fixed;left:${r.left}px;top:${r.top}px;width:${r.width}px;pointer-events:none;z-index:50`;
  skin.className = `drag-lift${el.tagName === 'TR' ? ' drag-row' : ''}`;
  skin.append(inner);
  w.append(skin);
  document.body.append(w);
  c.getAnimations({ subtree: true }).forEach((a) => a.finish());   // no entry plays again
  skin.getBoundingClientRect();
  skin.classList.add('drag-up');
  return w;
}
function startDrag(p) {
  const g = p.g, list = g.dataset.cardHandle ? 'cards' : 'rows';
  const el = g.closest(list === 'cards' ? '[data-card]' : 'tr[data-job]');
  if (!el) return;
  const queue = list === 'rows' ? el.dataset.job.split('/')[0] : null;
  el.getAnimations().forEach((a) => a.finish());
  const r = el.getBoundingClientRect();
  drag = { list, queue, el, pointer: p.id, y0: p.y, y: p.y, top0: r.top, lift: liftOf(el, r), start: dragItems(list, queue).map(itemId) };
  el.classList.add('drag-gap');
  drag.raf = requestAnimationFrame(scrollStep);
}
// The copy follows the pointer, and the gap moves to where a drop would land; the others slide aside.
function follow(y) {
  const d = drag;
  d.y = y;
  d.lift.style.transform = `translate(0px,${y - d.y0}px)`;
  const items = dragItems(d.list, d.queue), others = items.filter((x) => x !== d.el), box = boxOf(d);
  const at = landing(others.map((o) => layoutTop(o, box) + o.offsetHeight / 2), y);
  if (at === items.indexOf(d.el)) return;
  placeGap(d, at < others.length ? others[at] : others[others.length - 1].nextSibling);
}
function placeGap(d, ref) {
  flip(d.list === 'cards' ? $('cards') : d.el.parentNode, [d.list === 'cards' ? 'data-card' : 'data-job'], () => d.el.parentNode.insertBefore(d.el, ref));
}
// Near the top or the bottom of its column, the list scrolls under the pointer.
function scrollStep() {
  const d = drag;
  if (!d || d.settling) return;
  const s = d.list === 'cards' ? $('charts') : $('main'), r = s.getBoundingClientRect(), edge = 40;
  const v = d.y < r.top + edge ? -(r.top + edge - d.y) / 3 : d.y > r.bottom - edge ? (d.y - r.bottom + edge) / 3 : 0;
  if (v) { const was = s.scrollTop; s.scrollTop += v; if (s.scrollTop !== was) follow(d.y); }
  d.raf = requestAnimationFrame(scrollStep);
}
// The drop (or, cancelled, the way back): the copy settles into the gap, and then the move is made.
function endDrag(drop) {
  const d = drag, id = itemId(d.el);
  d.settling = true;
  cancelAnimationFrame(d.raf);
  if (!drop) {   // back where it began
    const i = d.start.indexOf(id), items = dragItems(d.list, d.queue), find = (k) => items.find((x) => itemId(x) === k);
    const next = find(d.start[i + 1]), prev = find(d.start[i - 1]);
    if (next || prev) placeGap(d, next || prev.nextSibling);
  }
  const mv = drop ? dropOf(d.start, id, dragItems(d.list, d.queue).indexOf(d.el)) : null;
  const order = dragItems(d.list, d.queue).map(itemId);
  const dy = layoutTop(d.el, boxOf(d)) - d.top0;
  d.lift.firstChild.classList.remove('drag-up');
  const a = anim(d.lift, [{ transform: d.lift.style.transform }, { transform: `translate(0px,${dy}px)` }], 200);
  const done = () => {
    d.lift.remove();
    d.el.classList.remove('drag-gap');
    drag = null;
    if (d.list === 'cards') {
      if (mv) moveCard(id, mv.where === 'before' ? mv.other : (shownIds()[shownIds().indexOf(mv.other) + 1] ?? null));
      else if (state) renderCharts();
    } else if (mv) rowMove(id, mv, order);
    else if (state) renderTables();
  };
  if (a) a.onfinish = done; else done();
}
document.addEventListener('pointerdown', (e) => {
  const g = e.button === 0 && e.target.closest && e.target.closest('[data-card-handle],[data-row-grip]');
  if (!g || drag) return;
  e.preventDefault();   // no text is selected; the grip takes the focus, for the keys
  g.focus({ preventScroll: true });
  press = { g, id: e.pointerId, x: e.clientX, y: e.clientY };
  g.setPointerCapture(e.pointerId);
});
document.addEventListener('pointermove', (e) => {
  if (!press || e.pointerId !== press.id) return;
  if (!drag && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 4) startDrag(press);
  if (drag && !drag.settling) follow(e.clientY);
});
document.addEventListener('pointerup', (e) => {
  if (!press || e.pointerId !== press.id) return;
  press = null;
  if (drag && !drag.settling) endDrag(true);
});
document.addEventListener('pointercancel', (e) => {
  if (!press || e.pointerId !== press.id) return;
  press = null;
  if (drag && !drag.settling) endDrag(false);
});
document.addEventListener('keydown', (e) => {
  const g = e.target.closest && e.target.closest('[data-card-handle],[data-row-grip]');
  if (!g || !e.altKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
  e.preventDefault();
  if (drag) return;
  const up = e.key === 'ArrowUp';
  if (g.dataset.cardHandle) {
    const id = g.dataset.cardHandle, vis = shownIds(), mv = stepOf(vis, id, up);
    if (!mv) return;
    moveCard(id, up ? mv.other : (vis[vis.indexOf(mv.other) + 1] ?? null));
  } else {
    const key = g.dataset.rowGrip, order = dragItems('rows', key.split('/')[0]).map(itemId), mv = stepOf(order, key, up);
    if (!mv) return;
    rowMove(key, mv, afterMove(order, key, mv));
  }
  const back = document.querySelector(g.dataset.cardHandle ? `[data-card-handle="${g.dataset.cardHandle}"]` : `[data-row-grip="${g.dataset.rowGrip}"]`);
  if (back) back.focus();   // a node moved in the page loses the focus
});
document.addEventListener('change', (e) => {
  const c = e.target.closest('[data-card-show]');
  if (!c) return;
  const hidden = new Set(layout.hidden);
  if (c.checked) hidden.delete(c.dataset.cardShow); else hidden.add(c.dataset.cardShow);
  setLayout({ order: layout.order, hidden });
});

// A card of the left column: its handle and title, its figure, its body. id names it in the layout (CARDS).
function card(id, value, body) {
  return `<div ${cardAttrs(id)}>
    <div class="flex items-center justify-between gap-2"><span class="flex min-w-0 items-center">${handle(id)}<span class="text-xs uppercase tracking-wider text-slate-500">${esc(cardTitle(id))}</span></span>
    <span class="shrink-0 whitespace-nowrap text-sm font-semibold text-slate-100 tabular-nums">${value}</span></div>
    <div class="mt-2">${body}</div></div>`;
}

function renderCharts() {
  // The load and the memory over time are on the resource page (#49); here, the resources as they are now.
  const c = state.charts, cards = {};
  cards.resources = resourcesCard();

  const t = c.tokens, models = Object.keys(t.models);
  const today = t.days.length ? models.reduce((a, m) => a + t.models[m][t.days.length - 1], 0) : 0;
  cards.tokens = card('tokens', t.ready ? est(today) + ' <span class="text-xs font-normal text-slate-500">today</span>' : 'reading…',
    barChart({ labels: t.days, stacks: models.map((m) => ({ label: m, values: t.models[m], colour: modelColour(m) })), titles: (v) => '≈' + tok(v) }) +
    legend(models.map((m) => [modelColour(m), m])) +
    `<div class="mt-1 text-[11px] text-slate-500">input, cache writes and output; cache reads apart (${est(t.cache_read.at(-1) || 0)} today)</div>`);

  const mg = c.merged;
  cards.merged = card('merged', `${mg.counts.at(-1)} <span class="text-xs font-normal text-slate-500">today</span>`,
    barChart({ labels: mg.days, stacks: [{ label: 'merged', values: mg.counts, colour: '#34d399' }] }));

  const ln = c.lengths || [], counted = ln.filter((x) => x.count);
  cards.lengths = card('lengths', counted.length ? `${counted.reduce((a, x) => a + x.count, 0)} <span class="text-xs font-normal text-slate-500">sessions</span>` : '–',
    spreadChart(ln) +
    `<div class="mt-1 text-[11px] text-slate-500">each label's median (the tick) and the middle half of its sessions (the line), of 5 minutes or more, from the watcher's log</div>`);

  const all = ln.reduce((a, x) => a + x.total, 0);
  cards.time = card('time', all ? `${(all / 3600).toFixed(1)} <span class="text-xs font-normal text-slate-500">hours</span>` : '–',
    `<div class="flex items-center gap-3">${pie(ln.map((x, i) => ({ value: x.total, colour: groupColour(x.label, i), title: `${x.label}: ${pct(x.total, all)}, ${(x.total / 3600).toFixed(1)}h` })))}
      <div class="space-y-0.5 text-[11px]">${ln.map((x, i) => `<div class="flex items-center gap-1.5"><span class="inline-block h-2 w-2 rounded-sm" style="background:${groupColour(x.label, i)}"></span><span class="text-slate-400">${esc(x.label)}</span><span class="tabular-nums text-slate-300">${all ? pct(x.total, all) : ''}</span><span class="tabular-nums text-slate-500">${x.total ? (x.total / 3600).toFixed(1) + 'h' : ''}</span></div>`).join('')}</div></div>` +
    `<div class="mt-1 text-[11px] text-slate-500">each label's share of all session time</div>`);

  const wt = c.waits, open = wt.open.map((w) => `#${w.issue} ${dur(now() - w.from)}`).join(', ');
  cards.waits = card('waits', wt.open.length ? `${wt.open.length} <span class="text-xs font-normal text-slate-500">waiting</span>` : '0',
    barChart({ labels: wt.days, stacks: [{ label: 'hours waited', values: wt.hours, colour: '#f59e0b' }], titles: (v) => v.toFixed(1) + 'h' }) +
    `<div class="mt-1 text-[11px] text-slate-500">${open ? 'now: ' + esc(open) : 'hours a day from "waits for the owner" to the next start'}</div>`);

  cards.defects = defectsCard(c.quality);
  cards.stops = stopsCard(c.quality);
  $('charts-host').textContent = state.host;
  const shown = layout.order.filter((id) => !layout.hidden.has(id) && cards[id]);
  if (held('cards')) return;   // a card is dragged: the column is patched after the drop
  flip($('cards'), ['data-card', 'data-job'], () => {
    morph($('cards'), shown.map((id) => cards[id]).join('') ||
      '<p data-key="none" class="anim-in px-1 text-[11px] text-slate-500">Every card is hidden: the menu above shows them again.</p>');
    tick();
  });
}

// ---- the spread of the lengths (#109): for each label a thin line from the 25th to the 75th percentile of its
// sessions' lengths and a tick at the median, on one time axis for all labels; the median and the number of sessions
// as text on the right. The ETA takes the same lengths, so the line shows how far an ETA can be trusted. ----
// The axis: from 0 to the first mark at or past the longest, the marks hours apart (1, 2, 3, 4, 6, 12 or 24, the
// fewest that keep them to six or fewer); quarters or halves of an hour where the longest is an hour or less.
function axisOf(longest) {
  const steps = longest > 3600 ? [3600, 7200, 10800, 14400, 21600, 43200, 86400] : [900, 1800, 3600];
  const step = steps.find((st) => Math.ceil(longest / st) <= 6) ?? 86400;
  const n = longest > 0 ? Math.ceil(longest / step) : 1, s = longest > 0 ? step : 3600;
  return { end: n * s, marks: Array.from({ length: n + 1 }, (_, i) => i * s) };
}
// A mark of the axis: 0, 15m, 1h, 1h30m, 2h.
function markText(s) {
  if (!s) return '0';
  return s % 3600 ? dur(s) : `${s / 3600}h`;
}
function spreadChart(ln) {
  const counted = ln.filter((x) => x.count), ax = axisOf(Math.max(0, ...counted.map((x) => Math.max(x.p75 ?? 0, x.median ?? 0))));
  const at_ = (v) => (v / ax.end * 100).toFixed(1);
  const grid = ax.marks.map((m) => `<span class="absolute inset-y-0 w-px bg-slate-800" style="left:${at_(m)}%"></span>`).join('');
  const rows = ln.map((x, i) => {
    const colour = groupColour(x.label, i), n = `${x.count} session${x.count === 1 ? '' : 's'}`;
    const tip = x.count ? `${x.label}: median ${dur(x.median)} of ${n}; half of them between ${dur(x.p25)} and ${dur(x.p75)}${x.count < 3 ? '; the forecast takes the median of all under 3' : ''}` : `${x.label}: no session yet`;
    const marks = x.count ? `<span data-spread="${esc(x.label)}" style="left:${at_(x.p25)}%;width:${(Math.max(0, x.p75 - x.p25) / ax.end * 100).toFixed(1)}%;background:${colour}" class="absolute top-1/2 h-0.5 -translate-y-1/2 rounded-full"></span>` +
      `<span data-median="${esc(x.label)}" style="left:${at_(x.median)}%;background:${colour}" class="absolute inset-y-0 w-0.5 -translate-x-1/2 rounded-sm"></span>` : '';
    return `<div class="flex items-center gap-2 text-[11px]" title="${esc(tip)}">
      <span class="w-20 shrink-0 truncate text-slate-400">${esc(x.label)}</span>
      <span class="chart-in relative h-3 min-w-0 flex-1">${grid}${marks}</span>
      <span class="w-16 shrink-0 text-right tabular-nums text-slate-300">${x.count ? esc(dur(x.median)) + ' <span class="text-slate-500">· ' + x.count + '</span>' : '<span class="text-slate-600">none</span>'}</span></div>`;
  }).join('');
  const axis = `<div class="flex gap-2 text-[10px] text-slate-500"><span class="w-20 shrink-0"></span><span class="relative h-3 min-w-0 flex-1">${
    ax.marks.map((m, i) => `<span data-mark="${m}" style="left:${at_(m)}%" class="absolute tabular-nums ${i === 0 ? '' : i === ax.marks.length - 1 ? '-translate-x-full' : '-translate-x-1/2'}">${markText(m)}</span>`).join('')
  }</span><span class="w-16 shrink-0"></span></div>`;
  return `<div class="space-y-1">${rows}${axis}</div>`;
}

// ---- the charts of quality (#45): each bar opens its issues in the right pane ----
const KPI_COLOUR = { open: '#fb7185', closed: '#64748b', planner: '#a78bfa', tester: '#38bdf8', coder: '#34d399',
  reviewer: '#f59e0b', fixer: '#f472b6', session: '#94a3b8' };
const TYPES = ['feature', 'enhancement', 'defect'];
const day = (t) => t ? new Date(t * 1000).toLocaleDateString([], { day: 'numeric', month: 'short' }) : '';
const days = (s) => s == null ? '–' : s >= 86400 ? (s / 86400).toFixed(1) + 'd' : dur(s);
// Vertical bars, a column a label, its stacks from the bottom up, its total on top; key(i, stack) names a bar's list.
function vbars(labels, stacks, key, h = 72) {
  const tot = labels.map((_, i) => stacks.reduce((a, s) => a + (s.values[i] || 0), 0)), top = Math.max(1, ...tot);
  return `<div class="flex items-end gap-1" style="height:${h + 14}px">${labels.map((l, i) => `<div class="flex min-w-0 flex-1 flex-col-reverse">${
    stacks.map((s) => s.values[i] ? `<button type="button" data-kpi="${esc(key(i, s))}" class="grow-y block w-full cursor-pointer hover:opacity-80" style="height:${(s.values[i] / top * h).toFixed(1)}px;background:${s.colour}" title="${esc(l)}, ${esc(s.label)}: ${s.values[i]}"></button>` : '').join('')}
    <span class="text-center text-[10px] tabular-nums text-slate-400">${tot[i] || ''}</span></div>`).join('')}</div>
    <div class="mt-0.5 flex gap-1">${labels.map((l) => `<span class="min-w-0 flex-1 truncate text-center text-[10px] text-slate-500" title="${esc(l)}">${esc(l)}</span>`).join('')}</div>`;
}
function defectsCard(q) {
  const d = q && q.defects;
  if (!d) return '';
  const sum = (xs) => xs.reduce((a, b) => a + b, 0), n = sum(d.open) + sum(d.closed);
  const body = d.releases.length
    ? vbars(d.releases, [{ label: 'closed', values: d.closed, colour: KPI_COLOUR.closed }, { label: 'open', values: d.open, colour: KPI_COLOUR.open }],
      (i, s) => `defects/${d.releases[i]}/${s.label}`) + legend([[KPI_COLOUR.closed, 'closed'], [KPI_COLOUR.open, 'open']])
    : '<p class="text-[11px] text-slate-500">No "Found in" read yet: the watcher reads the project every 15 minutes (gh needs the read:project scope).</p>';
  return card('defects', n ? `${n} <span class="text-xs font-normal text-slate-500">defects</span>` : '–', body +
    `<div class="mt-1 text-[11px] text-slate-500">the project's "Found in" of each defect${d.without ? `; ${d.without} without it` : ''}${d.asked ? `; read ${esc(at(d.asked))}` : ''}</div>`);
}
function stopsCard(q) {
  const s = q && q.stops;
  if (!s) return '';
  const k = s.kpis, r = q.reach, TD2 = 'whitespace-nowrap py-0.5 pl-1 text-right tabular-nums text-slate-200';
  // a cell's figure, with what it counts in its tooltip
  const fig = (v, of) => `<span title="${esc(of)}">${v}</span>`;
  const row = (name, tip, good, cells) => `<tr title="${esc(tip)}"><td class="whitespace-nowrap py-0.5 text-slate-400">${esc(name)} <span class="text-slate-600">${good}</span></td>${cells.map((c) => `<td class="${TD2}">${c}</td>`).join('')}</tr>`;
  const table_ = k.length ? `<table class="w-full border-collapse text-[11px]"><thead><tr><th></th>${k.map((x) => `<th class="text-right font-normal text-slate-500">${esc(x.milestone)}</th>`).join('')}</tr></thead><tbody>${
    row('Asked before', 'Questions asked by the planner before the build began, as a share of all questions; a session\'s "waits for the owner" counts as one asked during the build. Good: up.', '↑',
      k.map((x) => x.questions ? fig(`${Math.round(x.share * 100)} %`, `${x.before} of ${x.questions} questions`) : '–')) +
    row('Stops a piece', 'Stops for a person during the build, per piece built. Good: down.', '↓', k.map((x) => x.per_piece == null ? '–' : x.per_piece.toFixed(1))) +
    row('Stopped', 'The time a piece stood stopped during the build: the median of the pieces that stopped (a stop still open counts to now). Good: down.', '↓',
      k.map((x) => x.stopped == null ? '–' : fig(days(x.stopped), `${x.stopped_pieces} pieces stopped${x.open ? `, ${x.open} still open` : ''}`) +
        (x.open ? '<span class="text-amber-400">*</span>' : ''))) +
    row('Lead', 'First start to merge, the median by label. Good: down.', '↓', k.map(() => '')) +
    TYPES.map((t) => row('\u2003' + t, `First start to merge, the median of the ${t} pieces. Good: down.`, '',
      k.map((x) => x.lead[t].count ? fig(days(x.lead[t].median), `${x.lead[t].count} ${t} pieces merged`) : '–'))).join('') +
    row('Pieces', 'The pieces built in the milestone: started, or stopped during the build. A click lists them.', '',
      k.map((x) => x.pieces ? `<button type="button" data-kpi="pieces/${esc(x.milestone)}" class="cursor-pointer text-sky-400 hover:underline">${x.pieces}</button>` : '0'))
  }</tbody></table>` : '<p class="text-[11px] text-slate-500">No piece of a milestone from 0.13.0 on seen yet.</p>';
  const bars = s.roles.length ? '<div class="mt-2 text-[11px] text-slate-500">stops by role</div>' +
    vbars(s.milestones, s.roles.map((ro) => ({ label: ro, values: s.by_role[ro], colour: KPI_COLOUR[ro] })), (i, st) => `stops/${s.milestones[i]}/${st.label}`, 56) +
    legend(s.roles.map((ro) => [KPI_COLOUR[ro], ro])) : '';
  const all = k.reduce((a, x) => a + x.stops, 0);
  return card('stops', `${all} <span class="text-xs font-normal text-slate-500">during the build</span>`, table_ + bars +
    `<div class="mt-1 text-[11px] text-slate-500">from ${esc(day(r.log) || 'now')} in the watcher's log (starts, waits); the comments of ${esc(r.comments_from)} on${
      r.comments ? ` (from ${esc(day(r.comments))})` : ''}; the plans' records${r.plans ? ` from ${esc(day(r.plans))}` : ''}. A start before those is not seen.</div>`);
}
function renderKpiPane() {
  const q = state && state.charts.quality, ns = (q && q.lists[kpiKey]) || [];
  const [kind, a, b] = kpiKey.split('/');
  const title = kind === 'defects' ? `Defects found in ${a}, ${b}` : kind === 'stops' ? `Stops by the ${b}, ${a}` : `Pieces of ${a}`;
  morph($('pane'), closeBar(`<span class="text-base font-semibold text-slate-100">${esc(title)}</span> <span class="text-slate-500">${ns.length}</span>`) +
    (ns.length ? `<ul class="space-y-1">${ns.map((n) => `<li class="flex gap-2"><a href="https://github.com/${esc(state.repo)}/issues/${n}" target="_blank" rel="noopener" class="w-14 shrink-0 text-sky-400 hover:underline">#${n}</a><span class="min-w-0 break-words text-slate-200">${esc(q.titles[n] || '')}</span></li>`).join('')}</ul>`
      : '<p class="text-slate-500">No issue.</p>'));
}
// ---- resources ----
const res = (name) => (state.resources || []).find((r) => r.name === name);
const RES_COLOUR = { memory: '#34d399', cores: '#38bdf8', claude: '#e8825f', ...QUEUE, gpu: '#a3e635', hil: '#f472b6', ollama: '#e2e8f0' };
const resColour = (n) => RES_COLOUR[n] || '#94a3b8';
const resOpen = (n) => `resource/${n}` === paneKey();
// A resource's one line: what is held of it against its capacity.
function resLine(r) {
  if (r.kind === 'host') return `${fmtNum(r.declared)}/${fmtNum(r.capacity)} ${r.unit}` + (r.use != null ? ` <span class="text-slate-500">· ${r.name === 'cores' ? 'load ' + r.use.toFixed(2) : fmtNum(r.use) + ' used'}</span>` : '');   // load: the 5-minute average
  if (r.kind === 'claude') return claudeLine(r, now());
  // a build outside the queue is in the count (#153); a session outside is said beside it
  if (r.name === 'builds') return `${r.holders.length + (r.outside || []).length}/${r.capacity ?? '?'}`;
  return `${r.holders.length}/${r.capacity ?? '?'}` + (r.outside && r.outside.length ? ` <span class="text-slate-500">+${r.outside.length} outside</span>` : '');
}
const unitOf = (r, n) => r.unit === 'cores' && n === 1 ? 'core' : r.unit;
const fmtNum = (v) => v == null ? '?' : Number.isInteger(v) ? String(v) : v.toFixed(1);
const pctOf = (w) => w && w.used != null ? `${Math.round(w.used)}%` : w && w.reset ? 'reset' : '–';
// How long ago, in words (#188): "just now", "12 minutes ago", "3 hours ago", "4 days ago".
function ago(s) {
  if (s == null || isNaN(s)) return '';
  const n = (v, u) => `${v} ${u}${v === 1 ? '' : 's'} ago`;
  return s < 60 ? 'just now' : s < 3600 ? n(Math.floor(s / 60), 'minute') : s < 86400 ? n(Math.floor(s / 3600), 'hour') : n(Math.floor(s / 86400), 'day');
}
// Claude's use is of when a status line wrote it (#188): its age is said beside it, and past an hour (stale) the time
// it is from too, the figure grey, never shown as now. The budget's figures are of now, and have none.
const asOf = (x, t) => x && x.as_of ? (x.stale ? `as of ${at(x.as_of)}, ${ago(t - x.as_of)}` : `as of ${ago(t - x.as_of)}`) : '';
function claudeLine(r, t) {
  const line = ['five_hour', 'seven_day'].map((w) => `${w === 'five_hour' ? '5h' : '7d'} ${pctOf(r[w])}`).join(' · ');
  const x = ['five_hour', 'seven_day'].map((w) => r[w]).find((v) => v && v.as_of);
  if (!x) return line;
  return x.stale ? `<span class="text-slate-500">${line} · ${esc(asOf(x, t))}</span>` : `${line} <span class="text-slate-500">· ${esc(asOf(x, t))}</span>`;
}
const STATUS_LINE = '"statusLine": {"type": "command", "command": "bosun statusline"}';
function claudeTitle(r) {
  const src = r.source === 'plan' ? "the plan's own usage, as Claude Code's status line gives it" : 'tokens against the budget of the settings';
  return ['five_hour', 'seven_day'].map((w) => { const x = r[w] || {};
    return `${w === 'five_hour' ? '5 hours' : '7 days'}: ${pctOf(x)}${x.resets_at ? ', resets ' + at(x.resets_at) : ''}${x.as_of ? ' (' + asOf(x, now()) + ')' : ''}`; }).join('\n') + '\nFrom ' + src + '.';
}
// The resources of the left column: one line each, and for each queue a box per slot; a click opens the resource.
// A resource over its threshold: a "!" in a yellow badge, red at or past 100 %, its tooltip what is over and by how
// much. A warning only shows; it starts and stops nothing.
function badge(w, small) {
  if (!w) return '';
  const red = w.level === 'over';
  const html = `<span data-key="warning" title="${esc(w.text)}" aria-label="${esc(w.text)}" role="img" class="warn-pulse ml-1.5 inline-flex h-4 w-4 shrink-0 cursor-help items-center justify-center rounded-full align-middle text-[10px] font-bold leading-none ${red ? 'bg-red-500 text-white' : 'bg-yellow-400 text-slate-950'}">!</span>`;
  // small: beside a resource's line of 11 px (#102), 12 px across and its sign scaled with it, the room #80 gave kept
  return small ? html.replace('h-4 w-4', 'h-3 w-3').replace('text-[10px]', 'text-[7.5px]') : html;
}
// The resources of the left column: memory, cores and Claude a line each, then each queue's slots as boxes in two
// columns; a click opens the resource, or the job of a box.
function resourcesCard() {
  // with more than one backend (#126) the sessions and builds keep their line, and their boxes are each backend's, under
  const many = backendRows(state.backends), per = (r) => many && (r.name === 'sessions' || r.name === 'builds');
  const list = state.resources || [], last = many ? list.reduce((a, r, i) => r.kind === 'slots' && per(r) ? i : a, -1) : -1;
  const rows = list.map((r, i) => {
    const head = `<div data-resource="${esc(r.name)}" title="${esc(r.kind === 'claude' ? claudeTitle(r) : r.title)}" class="flex cursor-pointer items-baseline justify-between gap-2 rounded px-1 text-[11px] hover:bg-slate-800${resOpen(r.name) ? ' bg-slate-800 ring-1 ring-slate-600' : ''}">
      <span class="text-slate-400"><span style="color:${resColour(r.name)}">●</span> ${esc(r.kind === 'slots' ? r.name : r.title)}${badge(r.warning, true)}</span><span class="tabular-nums text-slate-300">${resLine(r)}</span></div>`;
    if (r.kind === 'slots' && per(r)) return head + (i === last ? state.backends.map(backendPanel).join('') : '');
    return r.kind === 'slots' ? `<div>${head}<div class="mt-0.5 grid grid-cols-2 gap-1.5">${slotBoxes(r)}</div></div>` : head;
  });
  return `<div ${cardAttrs('resources')}>
    <div class="flex items-center">${handle('resources')}<a href="#resources" title="The resource page" class="text-xs uppercase tracking-wider text-slate-500 hover:text-slate-300 hover:underline">Resources</a></div>
    <div class="mt-2 space-y-1.5">${rows.join('')}</div></div>`;
}
// A queue's slots, one box per slot (tsp -S), two to a row: a running job holds one, with its icons, id and label, and the box fills
// from the left as the job goes on, against its median; past its median it is full and orange. An empty box is free.
// r.jobs: the jobs that hold its slots, where they are not all the queue's running jobs (a backend's, #126).
function slotBoxes(r) {
  const q = r.name, jobs = r.jobs || state.running.filter((j) => j.queue === q), outs = r.outside || [];
  const n = jobs.length + (outs.length ? freeSlots(r.capacity, r.room, jobs.length) : Math.max(0, (r.capacity ?? 0) - jobs.length));
  const boxes = Array.from({ length: n }, (_, i) => {
    const j = jobs[i];
    if (!j) return `<div class="anim-in flex h-9 min-w-0 items-center justify-center rounded border border-dashed border-slate-700 text-[11px] text-slate-600">free</div>`;
    // a planner round in a backend's session slot (#147) keeps its own letter and colour
    const q = QUEUE[j.queue] ? j.queue : r.name;
    const key = `${j.queue}/${j.id}`, text = `${ID[q]}${j.id} ${j.label}`, b = j.box || {};
    const [f, over] = b.median ? fillOf(j.start, b.median, now()) : [b.fill, b.over];
    return `<div data-job="${esc(key)}" data-box="${j.start ?? ''}" data-median="${b.median ?? ''}" data-colour="${QUEUE[q]}" data-text="${esc(text)}" title="${esc(text)}" class="anim-in relative flex h-9 min-w-0 cursor-pointer items-center gap-1.5 overflow-hidden hover:brightness-125 rounded border px-2 text-xs text-slate-100${key === detailKey ? ' ring-1 ring-slate-300' : ''}" style="border-color:${QUEUE[q]};background:${QUEUE[q]}${f == null ? '26' : '14'}"><span data-fill class="slot-fill pointer-events-none absolute inset-y-0 left-0" style="${boxFill(QUEUE[q], f, over)}"></span><span class="relative inline-flex">${icons(j)}</span><span class="relative min-w-0 truncate" style="text-shadow:0 0 3px #020617,0 0 1px #020617">${esc(text)}</span></div>`;
  });
  return boxes.concat(outs.map(outsideBox)).join('') || '<span class="col-span-2 text-[11px] text-slate-600">no slot</span>';
}
// ---- the sessions running on the host outside the queues (#66): shown and counted, never stopped from here ----
const OUTSIDE = '#94a3b8';
// The free boxes of a queue beside what runs outside it: its slots (tsp -S), but no more than the room beside that (for
// the sessions what the fit rule leaves, resources.py's fits; for the builds the slots less the heavy builds outside,
// #153), less the queue's running jobs.
function freeSlots(capacity, room, running) {
  const cap = room == null ? (capacity ?? 0) : Math.min(capacity ?? 0, room);
  return Math.max(0, cap - running);
}
function memText(b) {
  if (b == null) return '';
  return b >= 2 ** 30 / 10 ? (b / 2 ** 30).toFixed(1) + ' GiB' : Math.round(b / 2 ** 20) + ' MiB';
}
// A session outside: running, or suspended, with since when where the server saw it stop. o: of the list the boxes have
// (its state), or its row in Running (#179, suspended).
function outsideState(o) {
  if (o.state !== 'suspended' && !o.suspended) return 'running';
  return o.suspended_since ? `suspended since ${at(o.suspended_since)}` : 'suspended';
}
function outsideTitle(o) {
  return `${o.label || o.cmd}, outside the queue: ${outsideState(o)}` + (o.rss != null ? `, ${memText(o.rss)}` : '') +
    (o.terminal ? `, in ${o.terminal}` : '') + '. Not Bosun\'s to stop.';
}
// A box of a session outside, or of a heavy build outside (#153): taken, dashed, its command; a suspended one dimmed.
function outsideBox(o) {
  const session = (state.outside || []).find((x) => x.pid === o.id), full = session || { ...o, cmd: o.label };
  return `<div data-key="outside/${o.id}"${session ? ` data-job="outside/${o.id}@${session.start}"` : ''} title="${esc(outsideTitle(full))}" class="anim-in flex h-9 min-w-0 items-center gap-1.5 overflow-hidden rounded border border-dashed px-2 text-xs text-slate-300${o.state === 'suspended' ? ' opacity-60' : ''}" style="border-color:${OUTSIDE};background:${OUTSIDE}1a"><span class="inline-flex">${icons(o)}</span><span class="min-w-0 truncate">outside${o.state === 'suspended' ? ', suspended' : ''} · ${esc(o.label)}</span></div>`;
}
// A session outside the queues is a row of Running (#179), in a session's cells: runningCells. Its last cell has no Stop,
// as it is not Bosun's to stop (#66), but says "outside"; a suspended one says so, with since when, and its warnings
// are beside it.
function outsideMark(j) {
  return (j.suspended ? pill(outsideState(j), 'bg-amber-950 text-amber-300') + ' ' : '') +
    `<span title="Started outside the queues: not Bosun's to stop" class="rounded px-1.5 py-0.5 text-[11px] bg-slate-800 text-slate-400">outside</span>` +
    (j.warnings && j.warnings.length ? badge({ level: 'warn', text: j.warnings.join('\n') }) : '');
}
// The fill of a box: the queue's colour, strong (about 56 %), up to how far the job is, over the box's own faint (8 %),
// so that it is seen at a glance how far the job is; orange and full when over. The text has a shadow to read over
// both. The fill is an element of its own, so that its width moves smoothly (#56). Gives its style.
function boxFill(colour, f, over) {
  if (f == null) return 'width:0%';
  return over ? 'width:100%;background-color:#f97316a6' : `width:${(Math.min(1, f) * 100).toFixed(1)}%;background-color:${colour}8f`;
}
// As resources.py's fill: the time run against the median, at most 1, and past it over.
function fillOf(start, median, t) {
  if (!start || !median) return [null, false];
  const f = Math.max(0, (t - start) / median);
  return f > 1 ? [1, true] : [f, false];
}
const pct = (v, all) => all ? Math.round((v / all) * 100) + '%' : '';
// A pie of the values, from the top, clockwise; a value that is all of it is a full disc.
function pie(slices, r = 40) {
  const all = slices.reduce((a, s) => a + s.value, 0), c = r + 1;
  let out = '', a0 = -Math.PI / 2;
  if (!all) out = `<circle cx="${c}" cy="${c}" r="${r}" fill="none" stroke="#334155" stroke-dasharray="3 3"/>`;
  for (const s of slices) {
    if (!s.value) continue;
    const f = s.value / all, title = `<title>${esc(s.title)}</title>`;
    if (f > 0.9999) { out += `<circle cx="${c}" cy="${c}" r="${r}" fill="${s.colour}">${title}</circle>`; continue; }
    const a1 = a0 + f * 2 * Math.PI, P = (a) => `${(c + r * Math.cos(a)).toFixed(2)},${(c + r * Math.sin(a)).toFixed(2)}`;
    out += `<path d="M${c},${c}L${P(a0)}A${r},${r} 0 ${f > 0.5 ? 1 : 0} 1 ${P(a1)}Z" fill="${s.colour}" stroke="#0f172a" stroke-width="1">${title}</path>`;
    a0 = a1;
  }
  return `<svg viewBox="0 0 ${2 * c} ${2 * c}" class="pie-in h-24 w-24 shrink-0">${out}</svg>`;
}

// ---- tables ----
const TH = 'px-2 py-1.5 text-left text-[11px] font-semibold uppercase tracking-wider text-slate-500';
const TD = 'px-2 py-1.5 align-middle';
// A table; n (columnsOf) says the columns it does without as it narrows, for the groups of the page.
function table(head, rows, empty, n) {
  if (!rows.length) return `<div class="rounded-lg border border-slate-800 px-3 py-2 text-slate-500">${esc(empty)}</div>`;
  return `<div class="${n ? '@container ' : ''}overflow-hidden rounded-lg border border-slate-800"><table class="w-full border-collapse">
    <thead class="bg-slate-900"><tr>${head.map((h, i) => `<th class="${TH}${h === 'Kind' ? ' w-20 max-md:w-0 tight:w-0' : ''}${n && n.hide.includes(i) ? ' hidden md:table-cell' : ''}${dropAt(n, i)}">${esc(h)}</th>`).join('')}</tr></thead>
    <tbody class="divide-y divide-slate-800">${rows.join('')}</tbody></table></div>`;
}
// On a phone (#92), below Tailwind's md, the groups show the columns that matter, a row is 44 px high, and the
// activity (or the command) is cut with an ellipsis, so that nothing scrolls sideways. A table with a bar (#111) shows
// the bar in place of the time, with its ETA under it (barCell): no column of its own, for want of room.
// They are in the order they drop as a table narrows (#159), the first first, and a phone is the last step of it: see
// stepsOf.
const WIDE_ONLY = new Set(['Load', 'Model', 'Needs', 'Pull request', 'Terminal', 'Memory', 'Tokens', 'Length', 'ETA', 'Why', 'Of its median']);
function narrowOf(head) {
  const bar = head.includes('Of its median');
  return { hide: head.flatMap((h, i) => (WIDE_ONLY.has(h) && !(bar && h === 'Of its median')) || (bar && h === 'Time') ? [i] : []),
    cut: ['Command', 'Activity'].map((h) => head.indexOf(h)).find((i) => i >= 0) ?? -1, cap: head.indexOf('Outcome') };
}
function narrowCell(n, i) {
  if (!n) return '';
  if (n.hide.includes(i)) return ' hidden md:table-cell' + (n.drop ? dropAt(n, i) : '');
  if (i === n.cut) return ' max-md:w-full max-md:max-w-0 max-md:truncate max-md:py-0' + (n.drop ? ' tight:w-full tight:max-w-0 tight:truncate' : '');
  return (i === n.cap ? ' max-md:max-w-24 max-md:truncate max-md:py-0' : ' max-md:whitespace-nowrap max-md:py-0') +
    (n.drop ? (i === n.cap ? ' tight:max-w-24 tight:truncate' : ' tight:whitespace-nowrap') : '');
}
// Columns by priority (#159). A column shows where its table is as wide as the columns that outlast it and itself need
// (REM, in rem, about what each holds), so the table's own width decides, whatever is open beside it: a container query
// of the table's frame. The least of the steps is tight (input.css, 40rem), the phone's layout on a wide page: the bar
// in place of the time and the ETA, and the activity cut. Gives each column that drops its width: { column: rem }.
const REM = { Activity: 14, Command: 14, 'Long-running': 12, 'Of its median': 9, Outcome: 10, Load: 8, ETA: 8, Why: 7, Terminal: 7, Model: 6, Waits: 6, Needs: 4, Time: 4, CPU: 4 };
const TIGHT = 40;
function stepsOf(head) {
  const bar = head.includes('Of its median'), goes = [...WIDE_ONLY].filter((h) => head.includes(h) && !(bar && h === 'Of its median'));
  if (bar) goes.push('Time');
  const rem = (h) => REM[h] ?? 5, out = {};
  let w = head.filter((h) => !goes.includes(h)).reduce((a, h) => a + rem(h), 0);
  for (const h of goes.reverse()) {
    w += rem(h);
    out[head.indexOf(h)] = bar && (h === 'Time' || h === 'ETA') ? TIGHT : Math.max(TIGHT, Math.ceil(w / 4) * 4);
  }
  return out;
}
const columnsOf = (head) => ({ ...narrowOf(head), drop: stepsOf(head) });
// The classes of the steps, each whole, as Tailwind reads them from here.
const DROP = { 40: 'tight:hidden', 44: '@max-[44rem]:hidden', 48: '@max-[48rem]:hidden', 52: '@max-[52rem]:hidden', 56: '@max-[56rem]:hidden',
  60: '@max-[60rem]:hidden', 64: '@max-[64rem]:hidden', 68: '@max-[68rem]:hidden', 72: '@max-[72rem]:hidden', 76: '@max-[76rem]:hidden', 80: '@max-[80rem]:hidden' };
const dropAt = (n, i) => n && n.drop && n.drop[i] ? ' ' + DROP[n.drop[i]] : '';
function tr(key, cells, sub, n) {
  const sel = key === detailKey ? ' bg-slate-800' : sub ? ' bg-slate-900/50' : '';
  return `<tr data-job="${esc(key)}"${sub ? ` data-parent="${esc(sub)}"` : ''} class="anim-in cursor-pointer hover:bg-slate-800/60${sel}${n ? ' max-md:h-11' : ''}${n && sub ? ' phone:hidden' : ''}">${cells.map((c, i) => `<td class="${TD}${narrowCell(n, i)}">${c}</td>`).join('')}</tr>`;
}
const ID = { builds: 'b', sessions: 's', plans: 'p', outside: 'pid ', long: 'l:' };
// A job's id as a row says it: a session outside the queues (#179) by its pid, as its id is its run, <pid>@<start>.
const idOf = (j) => j.queue === 'outside' && j.pid != null ? `pid ${j.pid}` : `${ID[j.queue] || ''}${j.id}`;
// A job's name and id, and the issue it is of in its own tracker (#132), as fa1k3n/bosun#12: the page says where each
// job came from.
const name = (j) => `<span class="text-slate-100">${esc(j.label)}</span> <span class="text-xs text-slate-500">${esc(idOf(j))}</span>${issueRef(j) ? ` <span class="whitespace-nowrap text-[11px] text-slate-500">${esc(issueRef(j))}</span>` : ''}`;
// The issue a job is of, owner/name#n: its tracker (the server's, from its label) and the number of its label,
// <label>-<n> or a build of it; '' where it is of none.
function issueRef(j) {
  const m = /^[a-z0-9][a-z0-9-]*?-(\d+)(?:\/|$)/.exec((j && j.label) || '');
  return j && j.tracker && m ? `${j.tracker}#${m[1]}` : '';
}
// The text of a link to an issue: owner/name#n where it is an issue's on GitHub, else the text it had.
function refOfUrl(url, text) {
  const m = /^https:\/\/github\.com\/([^/]+\/[^/]+)\/issues\/(\d+)$/.exec(url || '');
  return m ? `${m[1]}#${m[2]}` : text;
}
const pill = (text, cls) => `<span class="rounded px-1.5 py-0.5 text-[11px] ${cls}">${esc(text)}</span>`;
// A build's end (#78): its exit status as plain grey text, never red or green, nor "failed" or "done"; red only for a
// fault of the machine (server.py's fault), in its words: "killed (OOM)", "stopped", "timed out", "could not run".
function buildEnd(j) {
  if (j.fault) return pill(j.fault, 'bg-rose-950 text-rose-300');
  return j.exit != null ? `<span class="text-[11px] text-slate-400">exit ${esc(j.exit)}</span>` : '';
}
function outcomePill(j) {
  if (j.queue === 'builds') return buildEnd(j);
  const o = j.outcome || (j.exit === '0' ? 'done' : j.exit != null ? `failed(${j.exit})` : '');
  const bad = (j.exit && j.exit !== '0') || (j.exit == null && o === 'killed (OOM)');   // the log tells it once the exit is gone (#155)
  // a session ended on a report that waits for the owner (#76): marked, with the report's first lines on hover; one
  // whose label names no issue says "left after 7 days" once it has left Waits for you on that (#99), in slate
  const m = j.waits_aged ? ['left after 7 days', 'bg-slate-800 text-slate-400'] : ['waits for you', 'bg-amber-950 text-amber-300'], w = j.waits != null ? ` <span class="rounded px-1.5 py-0.5 text-[11px] cursor-help ${m[1]}" title="${esc(j.waits)}">${esc(m[0])}</span>` : '';
  return (o ? pill(o, bad ? 'bg-rose-950 text-rose-300' : 'bg-slate-800 text-slate-300') : '') + w +
    (j.window_open ? ' ' + pill('ended, window left open', 'bg-slate-800 text-slate-400') : '');   // a planner round's, its job ended with it (#173)
}
// Why a job failed (#159), short, beside its outcome: the fault of the machine that ended a build (#78), else the exit of
// a session or planner round, else, where its exit is gone with its queue's entry, that it was killed for memory (#155);
// the whole on hover. Empty for a job that did not fail: a build whose command exited by itself is one (#78), and so is
// a session that waits for the owner.
function whyFailed(j) {
  let n = j.exit == null ? null : Number(j.exit);
  if (n < -1) n += 256;   // task-spooler 1.0.3 gives an exit over 127 as a byte with a sign: 137 as -119
  const sig = n > 128 && n <= 192 ? n - 128 : null;
  if (j.fault) return [j.fault, `${j.fault}${j.exit != null && !j.fault.includes('exit') ? `, exit ${j.exit}` : ''}`];
  if (j.queue === 'builds' || !j.failed) return null;
  if (n != null && n !== 0) {
    const what = n === -1 ? 'it could not run, or a signal ended it' : sig ? `killed by signal ${sig}` : '';
    return [`exit ${n}`, [`exit ${n}`, what, j.outcome].filter(Boolean).join('; ')];
  }
  return j.exit == null && j.outcome === 'killed (OOM)' ? [j.outcome, `${j.outcome}: the machine's memory, or the cap of its window, ran out`] : null;
}
function whyCell(j) {
  const w = whyFailed(j);
  return w ? `<span title="${esc(w[1])}" class="block max-w-40 truncate text-xs text-rose-300">${esc(w[0])}</span>` : '';
}
// A job's models, by their family's name (opus, sonnet), the one that took the most tokens first; whole on hover.
const modelName = (m) => (/claude-(?:\d[\d-]*-)?([a-z]+)/.exec(m) || [m, m])[1];
function modelCell(j) {
  const ms = j.models || [];
  return ms.length ? `<span title="${esc(ms.join(', '))}" class="block max-w-32 truncate text-xs">${esc([...new Set(ms.map(modelName))].join(', '))}</span>` : '';
}
const tokensCell = (j) => j.tokens != null ? `<span class="tabular-nums">${est(j.tokens, `Cache reads ≈${tok(j.cache_read)}.`)}</span>` : '';
// ---- the load of a running job (#159): its CPU and memory over its whole run (#162), live, as two thin lines ----
// The server samples it every few seconds (load.py) and sends it as an event of its own, { job: [[when, cores, bytes]] }: a
// point's figures are those of the time since the point before, so a line goes in steps; [when, null, null] is a gap, the
// time from then to the next point not known, where the line breaks; and one that comes first is when Bosun started, after
// the job did. The run is drawn across the whole cell, to now where the last sample is old.
// The lines are in the colours the page gives cores and memory, from 0, each to its own scale: CPU to its highest, one
// core at least, so that a quiet job reads as quiet; memory to somewhat over its highest. The cell is patched as the
// samples come, apart from the rows.
// A job's pane draws the same samples larger, with scales. Of a job that ended the server keeps the line for good (#166),
// and the page asks for it, once (askLoads); until it has it, it draws the last it had of the job, of LOADS_GONE jobs at
// most, until Bosun restarts, which the id of the stream tells.
let loads = {}, loadsOf = null;   // the samples, and the Bosun they are of
const goneLoads = new Map();
const LOADS_GONE = 50;
function newLoads(next, bosun) {
  if (bosun !== loadsOf) {   // a new Bosun may know of what the one before did not
    goneLoads.clear(); askedLoads.clear();
    for (const [k, ps] of keptLoads) if (!ps) keptLoads.delete(k);
  } else for (const k of Object.keys(loads)) if (!next[k]) { goneLoads.delete(k); goneLoads.set(k, loads[k]); }
  for (const k of [...goneLoads.keys()].slice(0, Math.max(0, goneLoads.size - LOADS_GONE))) goneLoads.delete(k);
  loads = next; loadsOf = bosun;
}
// The lines the server keeps of jobs that ended, by runKey: the points, or null where it keeps nothing of one. One that
// is not here is asked for, LOADS_ASK a time; one the server has no word of yet (the job is not known there to have
// ended) is asked for again as the next samples and states come, three times, and then each half minute.
const keptLoads = new Map();
// Those asked for: runKey -> { n: how many times, t: when last }.
const askedLoads = new Map();
const LOADS_ASK = 100;
const LOADS_KEPT = 1000;
let loadsOpen = true;   // whether the server's database answers
// A run of a job: its id is used again, so its start too.
const runKey = (j) => (j.start ? (j.queue === 'outside' ? `outside/${j.pid}@${j.start}` : `${j.queue}/${j.id}@${j.start}`) : null);
// The job its samples are sent by: a session outside the queues (#179) by its pid alone, whose id is its run.
const loadKey = (j) => j.queue === 'outside' ? `outside/${j.pid}` : `${j.queue}/${j.id}`;
function missingLoads(rows, t) {
  const out = [];
  for (const j of rows) {
    const k = runKey(j), a = askedLoads.get(k) || { n: 0, t: 0 };
    if (!k || keptLoads.has(k) || out.length >= LOADS_ASK || (a.n >= 3 && t - a.t <= 30)) continue;
    askedLoads.set(k, { n: a.n + 1, t });
    out.push(k);
  }
  return out;
}
// The server's answer: whether it had a line, or that there is none, of any.
function takeLoads(a) {
  loadsOpen = a.open;
  for (const [k, ps] of Object.entries(a.jobs)) { keptLoads.set(k, ps); askedLoads.delete(k); }
  for (const m of [keptLoads, askedLoads]) for (const k of [...m.keys()].slice(0, Math.max(0, m.size - LOADS_KEPT))) m.delete(k);
  return Object.keys(a.jobs).length > 0;
}
let askingLoads = false;
async function askLoads() {
  if (askingLoads || !state) return;
  const keys = missingLoads([...(lastDetail && lastDetail.state === 'finished' ? [lastDetail] : []), ...state.history], now());
  if (!keys.length) return;
  let more = false;
  askingLoads = true;
  try {
    const r = await fetch('/api/loads?jobs=' + keys.join(','));
    if (r.ok) more = takeLoads(await r.json());
  } catch (e) { /* asked again with the next samples */ }
  askingLoads = false;
  if (more) { renderTables(); drawLoads(); }   // and these ask for the rest
}
// The samples of a job: those of its own run, not of another that had its id before or after.
function loadsFor(d) {
  const k = loadKey(d), first = (ps) => (ps.find((p) => p[2] != null) || ps[0])[0];
  return keptLoads.get(runKey(d)) ||
    [loads[k], goneLoads.get(k)].find((ps) => ps && ps.length && ps[ps.length - 1][0] >= (d.start || 0) && (!d.end || first(ps) <= d.end));
}
const coresText = (v) => `${v < 10 ? v.toFixed(1) : Math.round(v)} core${v.toFixed(1) === '1.0' ? '' : 's'}`;
// A length of time in words: "40 seconds", "52 minutes", "3 hours 5 minutes".
function spanText(s) {
  const n = (v, unit) => `${v} ${unit}${v === 1 ? '' : 's'}`, m = Math.floor(Math.round(s) / 60);
  if (m < 2) return n(Math.round(s), 'second');
  return m < 120 ? n(m, 'minute') : n(Math.floor(m / 60), 'hour') + (m % 60 ? ' ' + n(m % 60, 'minute') : '');
}
// What the row and the pane say of a job's samples: the time they are of, the scales' tops and the values in words, now
// and the highest: of the memory the highest sample, of the CPU the highest point, which is a mean over its time, and is
// said as one. Of a job that ended (d) its last, "at its end" only where it is from there. null where there
// are fewer than two.
function loadOf(points, d) {
  const real = (points || []).filter((p) => p[2] != null);
  if (real.length < 2) return null;
  const from = points[0][0], last = real[real.length - 1], high = Math.max(...real.map((p) => p[2]));
  const top = points.reduce((a, p, i) => p[1] != null && (!a || p[1] > a.cores) ? { cores: p[1], secs: p[0] - (points[i - 1] || p)[0] } : a, null);
  const end = d ? d.end : now(), late = end != null && end - last[0] > 45;   // its machine did not answer, or the page was away
  return { points, from, to: late ? end : last[0], old: late && !d, cores: Math.max(1, top ? top.cores : 0), bytes: high * 1.25 || 1, words: [
    `${late || end == null ? 'At ' + at(last[0]) : d ? 'At its end' : 'Now'}: CPU ${last[1] == null ? 'not known' : coresText(last[1])} (blue), memory ${memText(last[2])} (green)`,
    `At most in these ${spanText(last[0] - from)}${points[0][2] == null ? `, from ${at(from)}, when Bosun started` : ''}: memory ${memText(high)}${top ? `, CPU ${coresText(top.cores)} as a mean over ${spanText(top.secs)}` : ''}`] };
}
// The two lines of what loadOf gives, W by H, from a time to its end: in steps, broken at each gap; a sample alone
// between two gaps is a dot.
function loadLines(l, W, H, from) {
  const x = (t) => (W * (t - from) / (l.to - from || 1)).toFixed(1), runs = [[]];
  for (const p of l.points) if (p[2] == null) runs.push([]); else runs[runs.length - 1].push(p);
  const line = (i, top, c) => runs.map((ps) => {
    const y = (p) => (H - 1 - (H - 2) * p[i] / top).toFixed(1);
    const xy = ps.flatMap((p, n) => p[i] == null ? [] : [`${x((ps[n - 1] || p)[0])},${y(p)}`, `${x(p[0])},${y(p)}`]).filter((v, n, all) => v !== all[n - 1]);
    const pen = `fill="none" stroke="${c}" stroke-width="1.2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"`;
    return !xy.length ? '' : xy.length === 1 ? `<path d="M${xy[0]}h0" ${pen}/>` : `<polyline points="${xy.join(' ')}" ${pen}/>`;
  }).join('');
  return line(2, l.bytes, resColour('memory')) + line(1, l.cores, resColour('cores'));
}
function sparkline(points, d) {
  const l = loadOf(points, d);
  if (!l) return '';
  const tip = esc(l.words.join('\n'));
  return `<span title="${tip}" class="block${l.old ? ' opacity-40' : ''}"><svg viewBox="0 0 96 20" class="block h-5 w-24" role="img" aria-label="${tip}">${loadLines(l, 96, 20, l.from)}</svg></span>`;
}
const NOT_KEPT = 'Its load is not kept: it ended before Bosun kept the load of its jobs, or no sample of its processes was taken.';
// The load in a job's pane: the row's lines at the pane's width, the cores' scale at the left and the memory's at the
// right, and under it the time, from the job's start, and the values in words.
function loadPane(d) {
  const ended = !['running', 'stalled'].includes(d.state);
  if (ended && d.state !== 'finished') return '';
  const ps = loadsFor(d), l = loadOf(ps, ended ? d : null), note = (t) => h3('Load') + `<p class="text-slate-500">${t}</p>`;
  if (!l) {
    return note(!ended ? 'No load yet: it takes two samples of its processes.' : ps ? 'No load: it ended before a second sample of its processes.'
      : keptLoads.has(runKey(d)) || !runKey(d) ? NOT_KEPT : loadsOpen ? 'Its load is not here yet.' : "Its load cannot be read: Bosun's database does not answer. Bosun's log says why.");
  }
  const from = Math.min(d.start || l.from, l.from), H = 96;
  const scale = (top, text, name, side) => `<div class="flex flex-col justify-between whitespace-nowrap text-[11px] leading-none ${side}" style="color:${resColour(name)}"><span>${text(top)}</span><span>${text(top / 2)}</span><span>0</span></div>`;
  const rules = [1, H / 2, H - 1].map((y) => `<line x1="0" x2="${CW}" y1="${y}" y2="${y}" stroke="#1e293b" vector-effect="non-scaling-stroke"/>`).join('');
  return h3('Load') + `<div class="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-2 gap-y-1">${scale(l.cores, (v) => v === l.cores ? coresText(v) : v.toFixed(1), 'cores', 'text-right')}
    <div class="min-w-0${l.old ? ' opacity-40' : ''}">${frame(H, rules + loadLines(l, CW, H, from))}</div>${scale(l.bytes, memText, 'memory', '')}
    <span></span><div class="flex justify-between text-[11px] text-slate-500"><span>${at(from)}</span><span>${at(l.to)}</span></div></div>
    ${l.words.map((w) => `<p class="text-xs text-slate-400">${esc(w)}</p>`).join('')}`;
}
// A row's load: live of a job that runs; of one that ended its whole line, as it was at its end.
const loadCell = (j, ended) => ended ? `<span class="block w-24">${sparkline(loadsFor(j), j) || (keptLoads.has(runKey(j)) && !loadsFor(j) ? `<span title="${NOT_KEPT}" class="text-xs text-slate-500">–</span>` : '')}</span>`
  : `<span data-load="${esc(loadKey(j))}" class="block w-24">${sparkline(loads[loadKey(j)])}</span>`;
function drawLoads() {
  document.querySelectorAll('[data-load]').forEach((e) => morph(e, sparkline(loads[e.dataset.load])));
  const p = document.querySelector('[data-load-pane]');
  if (p && lastDetail && p.dataset.loadPane === loadKey(lastDetail)) morph(p, loadPane(lastDetail));
  askLoads();
}
const prLink = (pr) => pr ? `<a href="${esc(pr.url)}" target="_blank" rel="noopener" class="text-sky-400 hover:underline">#${pr.number}</a> <span class="text-[11px] text-slate-500">${esc(pr.state.toLowerCase())}</span>` : '';

const barStyle = (f) => `width:${Math.min(100, Math.max(0, f) * 100).toFixed(1)}%;background-color:${f > 1 ? '#f97316' : '#38bdf8'}`;
// A running job's ETA: when it ends at its median, or that it is past it.
function etaCell(j) {
  return j.eta ? (j.over ? '<span class="text-orange-400">over its median</span>' : '~' + at(j.eta)) : '';
}
function progress(j) {
  if (!j.median) return '';
  const f = (now() - j.start) / j.median;
  return `<div class="h-1.5 w-32 max-md:w-16 tight:w-16 overflow-hidden rounded bg-slate-800"><div data-bar="${j.start}" data-median="${j.median}" class="bar-fill h-full rounded" style="${barStyle(f)}"></div></div>`;
}
// The cell of the bar (#111): on a phone, and in a table as narrow (#159), it stands in place of the time, with the ETA under it ("over" past the
// median); a row with no median shows its time there.
function barCell(j) {
  const bar = progress(j);
  if (!bar) return `<span class="md:hidden tight:inline">${since(j.start)}</span>`;
  return bar + (j.eta ? `<span class="block text-[11px] leading-4 tabular-nums tight:block md:hidden${j.over ? ' text-orange-400' : ' text-slate-400'}">${j.over ? 'over' : '~' + at(j.eta)}</span>` : '');
}
const KIND = { sessions: 'session', plans: 'plan', builds: 'build', held: 'session', outside: 'outside' };
// A job's kind, as the filter has it: a session outside the queues (#179) is a plan or a session, as it runs.
const kindOf = (j) => j.queue === 'outside' ? j.kind || 'session' : KIND[j.queue];
// The tag of a row's kind, in its queue's colour; a session outside the queues (j, #179) has its own kind with the tag
// outside beside it: no queue holds it.
function kindTag(q, j) {
  if (j && j.outside) return `<span class="whitespace-nowrap">${kindTag(j.kind === 'plan' ? 'plans' : 'sessions')} ${kindTag('outside')}</span>`;
  const c = q === 'outside' ? OUTSIDE : QUEUE[q === 'held' ? 'sessions' : q];
  return `<span class="rounded border px-1.5 py-0.5 text-[11px]" style="border-color:${c};color:${c}">${KIND[q]}</span>`;
}
// ---- a session's builds under it: the server nests them (server.py's nest), the page folds them ----
// A session or planner round is a row, and the builds it started are indented rows under it, in its group whatever
// their own state; a chevron on its row folds them. A running one's are open, a finished one's folded, until the
// chevron is clicked: that choice is kept in this browser, per run.
const NEST_KEY = 'bosun-web.nested';
const nestChoice = (() => { try { const v = JSON.parse(localStorage.getItem(NEST_KEY)); return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; } catch (e) { return {}; } })();
function toggleNest(k, open) {
  nestChoice[k] = !open;
  const live = new Set(['running', 'queued', 'history'].flatMap((g) => (state.nest[g] || []).filter((e) => e.builds.length).map((e) => e.key)));
  for (const x of Object.keys(nestChoice)) if (!live.has(x)) delete nestChoice[x];   // runs no longer on the page
  try { localStorage.setItem(NEST_KEY, JSON.stringify(nestChoice)); } catch (e) { /* kept for this page only */ }
  renderTables();
}
// Every row of the page by its key, with the group it came in: a nested build keeps the cells of its own state.
function rowsByKey(s) {
  const m = new Map();
  for (const [where, rows] of [['running', s.running], ['queued', s.queued], ['history', s.history]]) {
    for (const j of rows) m.set(`${j.queue}/${j.id}`, { j, where });
  }
  return m;
}
// The rows of a group to show, under the filter: as server.py's shown, the Kind filter picks the rows of the group
// (sessions, planner rounds, lone builds), and a session's builds come with it whatever their kind (#69). Of those, a
// row shows where it matches the words, outcome and time, and a session also where one of its builds does, above the
// builds that match. Such a session is open, whatever its fold, so that the build that matched is seen. Gives the
// rows, how many match, and how many there are; and in runs the same of what runs alone (a session, planner round or
// build whose state is running or stalled), which the heading of Running counts, not the finished builds folded under
// a session (#109).
function arrange(group, byKey) {
  const out = [], runs = { hits: 0, all: 0 }, runsOf = (xs) => xs.filter((x) => x.where === 'running').length;
  let hits = 0, all = 0;
  for (const e of (state.nest || {})[group] || []) {
    const top = byKey.get(e.key);
    if (!top) continue;
    const keep = (x) => matches(x.j, group === 'history');
    const kids = e.builds.map((k) => byKey.get(k)).filter(Boolean);
    all += 1 + kids.length;
    runs.all += runsOf([top, ...kids]);
    if (!picks(top.j)) continue;
    const ks = kids.filter(keep), self = keep(top);
    hits += (self ? 1 : 0) + ks.length;
    runs.hits += runsOf(self ? [top, ...ks] : ks);
    if (!self && !ks.length) continue;
    const forced = !self, open = forced || (e.key in nestChoice ? nestChoice[e.key] : e.open);
    out.push({ ...top, key: e.key, kids: kids.length, open, forced });
    if (!open) continue;
    // under a running session, its earlier builds fold into one line (#59); not while a word, outcome or time picks rows
    const live = group === 'running' && top.where === 'running' && top.j.queue !== 'builds' && !narrowing();
    for (const c of live ? foldEarlier(ks, earlierOpen.has(e.key)) : ks) {
      out.push(c.fold ? { ...c, key: `fold/${e.key}`, parent: e.key } : { ...c, key: `${c.j.queue}/${c.j.id}`, parent: e.key });
    }
  }
  return { rows: out, hits, all, runs };
}
// A session's many short builds read as something restarting (#59's last comment). Under a running session, its
// finished builds but the newest fold into one line, "6 earlier builds, all ok" or "6 earlier builds, 2 failed", below
// the builds that run or wait (or, where none does, the newest finished one); a click on the line unfolds them. A failed
// build, one a fault of the machine ended (#78), stays in sight, folded or not. Fewer than two earlier builds are not folded. kids are newest first, each with where, its own group (history: finished).
function failedOf(j) { return !!j.failed; }
function foldEarlier(kids, unfolded) {
  const done = kids.filter((c) => c.where === 'history'), head = kids.filter((c) => c.where !== 'history');
  if (!head.length && done.length) head.push(done.shift());
  if (done.length < 2) return kids;
  const failed = done.filter((c) => failedOf(c.j));
  return [...head, { fold: true, n: done.length, failed: failed.length, open: unfolded }, ...(unfolded ? done : failed)];
}
const earlierOpen = new Set();   // the running sessions whose earlier builds are unfolded, on this page
function foldRow(x, cols) {
  const text = `${x.n} earlier builds, ${x.failed ? x.failed + ' failed' : 'all ok'}`;
  const chev = `<span class="turn inline-flex" style="transform:rotate(${x.open ? 0 : -90}deg)">${CHEVRON}</span>`;
  return `<tr data-key="${esc(x.key)}" class="bg-slate-900/50 max-md:h-11 phone:hidden"><td class="${TD} max-md:py-0"></td><td class="${TD} max-md:py-0" colspan="${cols - 1}"><span class="pl-5 text-slate-600" aria-hidden="true">└ </span>` +
    `<button type="button" data-earlier="${esc(x.parent)}" aria-expanded="${x.open}" title="${x.open ? 'Fold' : 'Show'} the ${x.n} earlier builds" class="inline-flex items-center gap-1 rounded px-1 text-xs text-slate-400 hover:bg-slate-700 hover:text-slate-200 max-md:min-h-11">${chev}${esc(text)}</button></td></tr>`;
}
const CHEVRON = '<svg viewBox="0 0 16 16" class="h-3 w-3 transition-transform" aria-hidden="true"><path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>';
// The activity's cell: a session's chevron and how many builds it has, a build indented under its session.
function activity(x) {
  const j = x.j;
  if (x.parent) return `<span class="pl-5 text-slate-600" aria-hidden="true">└ </span>${name(j)}`;
  if (!x.kids) return `<span class="inline-block w-4 phone:hidden"></span>${name(j)}`;
  const n = `${x.kids} build${x.kids === 1 ? '' : 's'}`;
  const chev = `<span class="turn inline-flex" style="transform:rotate(${x.open ? 0 : -90}deg)">${CHEVRON}</span>`;
  const btn = x.forced
    ? `<span title="Open: a build of it matches the filter" class="mr-1 inline-flex align-middle text-slate-600 phone:hidden">${chev}</span>`
    : `<button type="button" data-nest="${esc(x.key)}" data-open="${x.open}" aria-expanded="${x.open}" title="${x.open ? 'Fold' : 'Show'} its ${n}" class="mr-1 inline-flex align-middle rounded text-slate-500 hover:bg-slate-700 hover:text-slate-200 max-md:min-h-11 max-md:min-w-7 max-md:items-center max-md:justify-center phone:hidden">${chev}</button>`;
  // on a phone (#111) its builds are folded and its chevron gone: the label gives way to the count of builds
  return `<span class="max-md:flex max-md:items-center">${btn}<span class="max-md:min-w-0 max-md:truncate">${name(j)}</span> <span class="whitespace-nowrap text-[11px] text-slate-500 max-md:ml-1 max-md:shrink-0">· ${n}</span></span>`;
}
const since = (t) => `<span data-since="${t}" class="tabular-nums"></span>`;
// The cells of a row in each group. A build under a session is in its session's group, and may be in another state
// than the group's: it says its own (a finished build in Running, a running one in History).
function runningCells(x) {
  const j = x.j, on = onBackend(j, state && state.backends);   // a job on a backend over ssh names it (#126)
  const head = [kindTag(j.queue, j), activity(x) + (on ? ` <span title="It runs on the backend ${esc(on)}" class="ml-1 whitespace-nowrap rounded border border-slate-700 px-1 text-[10px] text-slate-400">on ${esc(on)}</span>` : '') + doingNote(j.doing), icons(j), modelCell(j)];
  if (x.where === 'history') return head.concat([`<span class="tabular-nums">${dur(j.run ?? (j.end - j.start))}</span>`, '', j.end ? 'ended ' + at(j.end) : '', tokensCell(j), loadCell(j, true), outcomePill(j)]);
  if (x.where === 'queued') return head.concat([`waited ${since(j.enqueued)}`, '', '', '', '', pill('queued', 'bg-slate-800 text-slate-400')]);
  return head.concat([since(j.start), barCell(j), etaCell(j), tokensCell(j), loadCell(j),
    (j.queue === 'outside' ? outsideMark(j) : j.question ? pill('waits for you', 'bg-amber-950 text-amber-300') : j.idle ? pill('idle', 'bg-orange-950 text-orange-300') : j.state === 'stalled' ? pill('stalled', 'bg-orange-950 text-orange-300') : (j.window === false ? pill('no window', 'bg-slate-800 text-slate-400') : ''))]);
}
// What a running session or planner round does, in a few words, and for how long, from the server's look at its process
// tree (#153); nothing where it cannot be told. In a row a line of its own in the Activity cell, beginning where the name
// does (past the chevron's room, which a phone has not): it asks its column for no width, and is cut with … at the
// cell's, whole on hover. In the session's pane (whole) all of it. Orange only while it waits.
function doingNote(d, whole) {
  if (!d) return '';
  const cls = (whole ? 'block' : 'block w-0 min-w-full truncate pl-4 phone:pl-0') + (d.text.startsWith('waiting') ? ' text-orange-300' : ' text-slate-400');
  return `<span class="${cls} text-xs"${whole ? '' : ` title="${esc(d.text)}, ${dur(now() - d.since)}"`}>${esc(d.text)}, <span data-since="${d.since}" class="tabular-nums"></span></span>`;
}
function queuedCells(x) {
  const j = x.j, head = [`<span class="inline-flex items-center whitespace-nowrap">${rowGrip(x)}${kindTag(j.queue, j)}</span>`, activity(x), icons(j)];
  if (x.where === 'running') return head.concat([`running ${since(j.start)}`, '']);
  if (x.where === 'history') return head.concat([outcomePill(j), '']);
  return head.concat([`waited ${since(j.enqueued)}`, j.eta ? `~${at(j.eta_start)} → ~${at(j.eta)}` : '']);
}
function historyCells(x) {
  const j = x.j, head = [kindTag(j.queue, j), activity(x), icons(j)];
  if (x.where === 'running') return head.concat(['', since(j.start), pill('running', 'bg-sky-950 text-sky-300'), '', '', loadCell(j), '']);
  if (x.where === 'queued') return head.concat(['', '', pill('queued', 'bg-slate-800 text-slate-400'), '', '', '', '']);
  return head.concat([at(j.end), `<span class="tabular-nums">${dur(j.run ?? (j.end - j.start))}</span>`, outcomePill(j), whyCell(j), tokensCell(j), loadCell(j, true), prLink(j.pr)]);
}
// ---- Waits for you (#83): every finished session that stopped for the owner, until its piece moves on (server.py's
// for_you works it out each time). A row: the session, its decision in one line, a link to the comment or the pull
// request, and since when; a click on it opens the session in the pane, as its row in History does. ----
const WHY = { report: 'its report', 'changes requested': 'a review requests changes', comment: 'its last [session] comment',
  question: 'a question in its window (#124)', idle: 'its window, where no round runs (#173)' };
function waitsRows(list) {
  // on a phone (#92) a row is 44 px high, its decision is cut with an ellipsis, and when it stopped is for the wide page
  const narrow = [' max-md:whitespace-nowrap max-md:py-0', ' max-md:w-full max-md:max-w-0 max-md:truncate max-md:py-0',
    ' max-md:whitespace-nowrap max-md:py-0', ' hidden md:table-cell'];
  return list.map((w) => `<tr data-key="waits/${esc(w.queue)}/${w.id}" data-open-job="${esc(w.queue)}/${w.id}" class="anim-in cursor-pointer hover:bg-slate-800/60 max-md:h-11">` +
    [name(w), `<span class="text-slate-200" title="${esc('From ' + (WHY[w.why] || w.why))}">${esc(w.text)}</span>`,
      w.url ? `<a href="${esc(w.url)}" target="_blank" rel="noopener" class="text-sky-400 hover:underline">${esc(refOfUrl(w.url, w.link))}</a>` : '',
      `<span class="whitespace-nowrap">${esc(at(w.stopped))} · <span data-since="${w.stopped}" class="tabular-nums"></span></span>`]
      .map((c, i) => `<td class="px-2 py-1.5 align-middle${narrow[i]}">${c}</td>`).join('') + '</tr>').join('');
}
// The group's count, in the amber of the "waits for you" mark (#76); nothing at 0.
function waitsCount(n) {
  return n ? `<span class="rounded bg-amber-950 px-1.5 py-0.5 text-[11px] font-semibold text-amber-300">${n}</span>` : '';
}
// The browser tab's title begins with the count while it is more than 0: "(2) Bosun".
function tabTitle(n) {
  return n ? `(${n}) Bosun` : 'Bosun';
}
function drawWaits(list) {
  $('waits-group').hidden = !list.length;
  morph($('waits'), list.length ? `<div class="overflow-hidden rounded-lg border border-amber-900/60"><table class="w-full border-collapse">
    <thead class="bg-slate-900"><tr>${['Activity', 'Waits for you', 'Link', 'Stopped'].map((h, i) => `<th class="${TH}${i === 3 ? ' hidden md:table-cell' : ''}">${esc(h)}</th>`).join('')}</tr></thead>
    <tbody class="divide-y divide-slate-800">${waitsRows(list)}</tbody></table></div>` : '');
  morph($('count-waits'), waitsCount(list.length));
  document.title = tabTitle(list.length);
}
function renderTables() {
  flip($('view-main'), ['data-job'], () => { drawTables(); tick(); });
}
function drawTables() {
  const s = state, byKey = rowsByKey(s);
  drawWaits(s.waits_for_you || []);
  const run = arrange('running', byKey), rh = ['Kind', 'Activity', 'Needs', 'Model', 'Time', 'Of its median', 'ETA', 'Tokens', 'Load', ''], rn = columnsOf(rh);
  morph($('running'), table(rh,
    run.rows.map((x) => x.fold ? foldRow(x, rh.length) : tr(x.key, withStop(runningCells(x), x), x.parent, rn)), empty('Nothing runs.', run.all), rn) +
    longTable(s.long || []));
  renderPins();

  const que = arrange('queued', byKey), hel = s.held.filter((j) => shows({ ...j, queue: 'held' }));
  const qh = ['Kind', 'Activity', 'Needs', 'Waits', 'ETA', ''], qn = columnsOf(qh);
  const h = hel.map((j) => tr(`held/${j.issue}`, [
    kindTag('held'), `<span class="inline-block w-4"></span><span class="text-slate-100">${esc(j.label)}</span>`, icons({ icons: ['claude'] }),
    pill('held', 'bg-slate-800 text-slate-400') + ' after ' + j.blockers.map((b) => '#' + b).join(', '), j.start ? `~${at(j.start)} → ~${at(j.end)}` : ''], null, qn));
  if (!held('rows')) {   // a job is dragged: Queued is patched after the drop
    morph($('queued'), table(qh, pendingRows(que.rows).map((x) => tr(x.key, queuedCells(x).concat(rowStop(stopButton(x.key, x.j.queue, x.where))), x.parent, qn)).concat(h),
      empty('Nothing waits.', que.all + s.held.length), qn));
  }

  const his = arrange('history', byKey), hh = ['Kind', 'Activity', 'Needs', 'Ended', 'Length', 'Outcome', 'Why', 'Tokens', 'Load', 'Pull request'], hn = columnsOf(hh);
  morph($('history-rows'), table(hh,
    his.rows.map((x) => tr(x.key, historyCells(x), x.parent, hn)), empty('Nothing finished.', his.all), hn));
  $('history-note').textContent = historyNote(s.history_from);

  for (const [id, n, of] of [['running', run.runs.hits, run.runs.all], ['queued', que.hits + hel.length, que.all + s.held.length],
    ['history', his.hits, his.all]]) {
    setText($('count-' + id), n === of ? (n ? `(${n})` : '') : `(${n} of ${of})`);
  }
  // a group that holds a match of a word, an outcome or a time is shown open while the filter is set (#105)
  groupMatch = narrowing() ? { running: run.hits > 0, queued: que.hits + hel.length > 0, history: his.hits > 0 } : {};
  showFolds();
  // the slots in use: each queue's; with more than one backend (#126), the sessions and builds over all of them
  const hs = headerSlots(s);
  morph($('slots'), (hs.backends ? `<span data-key="backends">${hs.backends} backends</span>` : '') + hs.rows.map((r) => `<span data-key="slots-${r.queue}"><span style="color:${QUEUE[r.queue]}">●</span> ${r.queue} <span class="tabular-nums">${r.used}/${r.total ?? '?'}</span>${r.outside ? ` <span title="Sessions running on the host outside the queues" class="text-slate-500">+${r.outside} outside</span>` : ''}</span>`).join(''));
  $('host').textContent = `${s.host} · ${s.repo}`;
  const bt = bootText(s.boot);
  setText($('boot'), bt.text);
  if ($('boot').title !== bt.title) $('boot').title = bt.title;
  askLoads();
}
// Since when the host is up, and how many jobs came back after its boot, their names in its title (#151).
function bootText(b) {
  if (!b || !b.since) return { text: '', title: '' };
  const back = b.back || [];
  return { text: `up since ${at(b.since)}` + (back.length ? ` · ${back.length} came back` : ''),
    title: back.length ? `Came back after the boot: ${back.join(', ')}` : '' };
}
// The rows of Queued in the order a drop made, until the queue shows it (or 30 seconds have passed).
function pendingRows(rows) {
  if (!pending) return rows;
  const keys = rows.map((x) => x.key), now_ = keys.filter((k) => pending.order.includes(k));
  if (now() > pending.until || now_.join() === pending.order.filter((k) => keys.includes(k)).join()) { pending = null; return rows; }
  const by = new Map(rows.map((x) => [x.key, x]));
  return heldOrder(keys, pending.order).map((k) => by.get(k));
}

// ---- moving a waiting job (#72): only where the server has a token set; the server runs bosun move ----
// A grip on each waiting job of Queued that is not under a session; the drag or the keys (above) move it among the
// waiting jobs of its queue. A build that waits for room (waiting, #153) has none: task-spooler has started it, so it is
// in no order any more. A row without a grip keeps its place for one, so that the kinds line up. The drag is for
// the wide page: on a phone (#92) a waiting job is moved from its pane (paneMoves).
function rowGrip(x) {
  if (!(state && state.stop) || x.where !== 'queued') return '';
  if (x.parent || x.kids || !x.j.label || x.j.waiting) return '<span class="-ml-1 mr-1 hidden md:inline-block w-4.5 align-middle"></span>';
  return `<button type="button" data-row-grip="${esc(x.key)}" title="Drag to move it in its queue; or Alt+↑, Alt+↓" aria-label="Move ${esc(x.j.label)} in its queue: drag it, or Alt+Up and Alt+Down"
    class="-ml-1 mr-1 hidden md:inline-flex shrink-0 cursor-grab touch-none rounded p-0.5 align-middle text-slate-600 hover:bg-slate-700 hover:text-slate-300 focus:outline-none focus-visible:text-slate-300 focus-visible:ring-1 focus-visible:ring-sky-500 active:cursor-grabbing">${GRIP}</button>`;
}
// A move of a job: its queue shows the new order at once, and the server is asked; a refusal puts the order back.
function rowMove(key, mv, order) {
  pending = { queue: key.split('/')[0], order, until: now() + 30 };
  if (state) renderTables();
  if (trusted()) sendMove(key, mv, storedToken()); else askMove(key, mv);
}
async function sendMove(key, mv, t) {
  const r = await ask('POST', '/api/move/' + key + '/' + mv.where + '/' + mv.other.split('/')[1], t);
  if (r.ok) { keepToken(t); return; }
  if (r.status === 401) forgetToken();
  moveFailed('Not moved: ' + r.error);
}
let noteTimer = 0;
function moveFailed(text) {
  pending = null;
  if (state) renderTables();
  const n = $('move-note');
  n.textContent = text;
  n.hidden = false;
  clearTimeout(noteTimer);
  noteTimer = setTimeout(() => { n.hidden = true; }, 10000);
}
// No token kept in this browser: it is asked once, as Stop asks it.
let asking = null;   // the move waiting for the token
function askMove(key, mv) {
  asking = { key, mv };
  const row = state && rowsByKey(state).get(key), what = row ? `${ID[row.j.queue]}${row.j.id} ${row.j.label}` : key;
  const dlg = $('stop-dialog');
  dlg.innerHTML = `<h2 class="text-base font-semibold text-slate-100">Move ${esc(what)}?</h2>
    <p class="mt-2 text-slate-300">Moving a job needs the token; it is asked once, and kept in this browser.</p>
    <label class="mt-3 flex items-center gap-3"><span class="text-slate-400">Token</span><input id="move-token" type="password" autocomplete="off" placeholder="BOSUN_WEB_TOKEN of web.env" class="w-56 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none"></label>
    <div class="mt-3 flex justify-end gap-2"><button type="button" id="move-cancel" class="rounded px-3 py-1 text-slate-300 hover:bg-slate-800">Cancel</button><button type="button" id="move-go" class="rounded bg-sky-700 px-3 py-1 text-slate-100 hover:bg-sky-600">Move it</button></div>`;
  dlg.showModal();
}
$('stop-dialog').addEventListener('close', () => { if (asking) { asking = null; pending = null; if (state) renderTables(); } });
function answerMove(go) {
  const a = asking, t = $('move-token') ? $('move-token').value.trim() : '';
  if (go && !t) return;
  asking = null;
  $('stop-dialog').close();
  if (go) sendMove(a.key, a.mv, t);
  else { pending = null; if (state) renderTables(); }
}
const empty = (none, total) => total && filtering() ? 'Nothing matches the filter.' : none;
// The last cell of a row, with its Stop where it has one. On a phone (#92) the Stop is in the job's pane.
const rowStop = (b) => b && `<span class="contents max-md:hidden">${b}</span>`;
function withStop(cells, x) {
  const b = rowStop(stopButton(x.key, x.j.queue, x.where));
  return b ? cells.slice(0, -1).concat(`<span class="flex items-center justify-end gap-2">${cells[cells.length - 1]}${b}</span>`) : cells;
}

// ---- stopping a build or a session (#62): only where the server has a token set; the server runs bosun stop ----
// A planner job has one only while it is queued (#174): a running round is stopped through wb stop (fa1k3n/watchbill#534).
// A confirm dialog says what is lost; the token is asked there once, as the settings ask it, and kept in this browser.
function stopButton(key, queue, where) {
  const from = { builds: ['running', 'queued'], sessions: ['running', 'queued'], plans: ['queued'] }[queue] || [];
  if (!(state && state.stop) || !from.includes(where)) return '';
  return `<button type="button" data-stop="${esc(key)}" data-where="${where}" title="Stop it" class="rounded border border-rose-900 px-1.5 text-[11px] leading-5 text-rose-300 hover:bg-rose-950 max-md:min-h-11 max-md:px-3">Stop</button>`;
}
function stopText(j, where) {
  const what = `${ID[j.queue]}${j.id} ${j.label}`;
  if (where === 'queued') {
    const n = j.queue === 'sessions' && /^issue-\d+$/.test(j.label) ? j.label.slice(6) : null;
    return `${what} is taken out of the queue.` + (n ? ` The bot is unassigned from #${n}, so the watcher does not queue it again, and says so on the issue.` : '');
  }
  const ran = j.start ? ` has run ${dur(now() - j.start)}` : ' is running';
  if (j.queue === 'long') return `${j.label} · ${j.user}${ran}; its unit is stopped (systemctl --user stop), and what it has not saved is lost. Its record stays, and it shows as not running.`;
  if (j.queue === 'builds') return `${what}${ran}; it stops at once, and what it has not finished is lost. Its log is kept.`;
  // a job of bosun run (#128) runs in its caller's terminal: its command is sent SIGTERM there
  if (j.caller) return `${what}${ran} in ${j.caller.user}'s terminal; its command is sent SIGTERM, and what it has not committed is lost.`;
  return `${what}${ran}; what it has not committed is lost. /exit is sent to its window, and it is stopped hard if it has not ended within a minute.`;
}
let stopping = null;   // the job of the open dialog: key, job, where, and the answer once there is one
function openStop(key, where) {
  const row = state && rowsByKey(state).get(key), lj = state && longOf(key);
  const j = lj ? { ...lj, queue: 'long', id: `${lj.user}:${lj.label}` }
    : row ? row.j : lastDetail && `${lastDetail.queue}/${lastDetail.id}` === key ? lastDetail : null;
  if (!j) return;
  stopping = { key, j, where, note: '', done: false, busy: false };
  renderStop();
  $('stop-dialog').showModal();
}
function renderStop() {
  const s = stopping, dlg = $('stop-dialog');
  if (!s) return;
  const token = trusted() || s.done ? '' : `<label class="mt-3 flex items-center gap-3"><span class="text-slate-400">Token</span><input id="stop-token" type="password" autocomplete="off" placeholder="BOSUN_WEB_TOKEN of web.env" class="w-56 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none"></label>`;
  const what = s.j.queue === 'long' ? `${s.j.label} · ${s.j.user}` : `${ID[s.j.queue] + s.j.id} ${s.j.label}`;
  dlg.innerHTML = `<h2 class="text-base font-semibold text-slate-100">Stop ${esc(what)}?</h2>
    <p class="mt-2 text-slate-300">${esc(stopText(s.j, s.where))}</p>${token}
    <p id="stop-note" class="mt-3 min-h-[1rem] text-[11px] ${s.done ? 'text-slate-300' : 'text-rose-300'}">${esc(s.note)}</p>
    <div class="mt-3 flex justify-end gap-2">${s.done
    ? '<button type="button" id="stop-cancel" class="rounded px-3 py-1 text-slate-300 hover:bg-slate-800">Close</button>'
    : `<button type="button" id="stop-cancel" class="rounded px-3 py-1 text-slate-300 hover:bg-slate-800">Cancel</button><button type="button" id="stop-go" ${s.busy ? 'disabled' : ''} class="rounded bg-rose-700 px-3 py-1 text-slate-100 hover:bg-rose-600 disabled:opacity-60">${s.busy ? 'Stopping…' : 'Stop it'}</button>`}</div>`;
}
async function doStop() {
  const s = stopping;
  const t = $('stop-token') ? $('stop-token').value.trim() : storedToken();
  if (!t && !owner) { s.note = 'The token is needed to stop a job.'; renderStop(); return; }
  s.busy = true; s.note = ''; renderStop();
  const r = await ask('POST', '/api/stop/' + s.key, t);
  if (r.ok) {
    keepToken(t);
    s.done = true; s.note = r.a.message || 'Stopped.';
  } else {
    if (r.status === 401) forgetToken();
    s.note = 'Not stopped: ' + r.error;
  }
  s.busy = false;
  if (stopping === s) renderStop();
}
function closeStop() { stopping = null; if ($('stop-dialog').open) $('stop-dialog').close(); }
// What the history holds, and how far back it goes.
function historyNote(f) {
  if (!f) return '';
  const day = (t) => t ? new Date(t * 1000).toLocaleDateString([], { day: 'numeric', month: 'short' }) : null;
  const since = Object.entries({ sessions: 'sessions', plans: 'planner rounds', builds: 'builds' })
    .map(([q, w]) => day(f.oldest[q]) ? `${w} since ${day(f.oldest[q])}` : `no ${w}`).join(', ');
  return `The newest ${f.keep} finished jobs of each queue, as task-spooler keeps them (BOSUN_KEEP): ${since}. ` +
    (f.log_since ? `Older sessions from the watcher's log, which begins ${day(f.log_since)}; it does not log planner rounds or builds. ` : '') +
    `At most ${f.rows} rows.`;
}

// ---- the filter: kind, text, and for the history outcome and time; kept in the page's address ----
const filter = { kinds: new Set(), q: '', outcome: '', when: '' };
const WHEN = { '': 'all', today: 'today', '7d': '7 days' }, OUTCOME = { '': 'any', done: 'done', failed: 'failed' };
function filtering() { return filter.kinds.size || narrowing(); }
// The filters that pick rows within a session, its builds among them; the Kind filter picks only the groups' rows.
function narrowing() { return filter.q || filter.outcome || filter.when; }
function readFilter() {
  const p = new URLSearchParams(location.search);
  filter.kinds = new Set((p.get('kind') || '').split(',').filter((k) => ['session', 'plan', 'build'].includes(k)));
  filter.q = p.get('q') || '';
  filter.outcome = OUTCOME[p.get('outcome')] && p.get('outcome') ? p.get('outcome') : '';
  filter.when = WHEN[p.get('when')] && p.get('when') ? p.get('when') : '';
}
function writeFilter() {
  const p = new URLSearchParams();
  if (filter.kinds.size) p.set('kind', [...filter.kinds].join(','));
  if (filter.q) p.set('q', filter.q);
  if (filter.outcome) p.set('outcome', filter.outcome);
  if (filter.when) p.set('when', filter.when);
  const qs = p.toString();
  history.replaceState(null, '', location.pathname + (qs ? '?' + qs : '') + location.hash);
}
function shows(j, finished) { return picks(j) && matches(j, finished); }
function picks(j) { return !filter.kinds.size || filter.kinds.has(kindOf(j)); }
// Every word of the text is found in the row: its label, issue (#n), id, command, the issue's labels or the outcome.
function matches(j, finished) {
  if (filter.q) {
    const hay = [j.label, j.issue ? '#' + j.issue : '', idOf(j), j.cmd, ...(j.labels || []), j.outcome, j.fault, kindOf(j), j.outside ? 'outside' : '', j.terminal, j.waits != null ? (j.waits_aged ? 'left after 7 days' : 'waits for you') : '']
      .join(' ').toLowerCase();
    if (!filter.q.toLowerCase().split(/\s+/).filter(Boolean).every((w) => hay.includes(w))) return false;
  }
  if (finished) {
    if (filter.outcome && (filter.outcome === 'failed') !== !!j.failed) return false;
    if (filter.when === 'today' && !(j.end >= new Date(now() * 1000).setHours(0, 0, 0, 0) / 1000)) return false;
    if (filter.when === '7d' && !(j.end >= now() - 7 * 86400)) return false;
  }
  return true;
}
function chip(attr, value, label, on) {
  return `<button type="button" ${attr}="${esc(value)}" aria-pressed="${on}" class="rounded px-2 py-0.5 max-md:min-h-11 max-md:whitespace-nowrap ${on ? 'bg-slate-700 text-slate-100' : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'}">${esc(label)}</button>`;
}
function renderFilter() {
  const group = (title, inner) => `<span class="flex items-center gap-1 max-md:flex-wrap"><span class="mr-1 text-slate-500">${title}</span>${inner}</span>`;
  $('filter').innerHTML =
    group('Kind', ['session', 'plan', 'build'].map((k) => chip('data-kind', k, k, filter.kinds.has(k))).join('')) +
    `<input id="filter-q" type="search" value="${esc(filter.q)}" placeholder="issue, label or a word of the command" aria-label="Text" class="w-64 max-md:min-h-11 max-md:w-full rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none">` +
    group('History', Object.entries(OUTCOME).map(([v, l]) => chip('data-outcome', v, l, filter.outcome === v)).join('') +
      '<span class="mx-1 text-slate-700">|</span>' + Object.entries(WHEN).map(([v, l]) => chip('data-when', v, l, filter.when === v)).join('')) +
    `<button type="button" id="filter-clear" ${filtering() ? '' : 'hidden'} class="ml-auto text-slate-500 hover:text-slate-300 max-md:min-h-11">clear</button>`;
}
function setFilter(change, typed) {
  change();
  writeFilter();
  if (typed) $('filter-clear').hidden = !filtering();   // the text box is left as it is, under the cursor
  else renderFilter();
  if (state) renderTables();
}
document.addEventListener('input', (e) => { if (e.target.id === 'filter-q') setFilter(() => { filter.q = e.target.value.trim(); }, true); });

// The times and bars move every second between pushes.
function tick() {
  const t = now();
  document.querySelectorAll('[data-since]').forEach((e) => { const s = +e.dataset.since; e.textContent = s ? dur(t - s) : ''; });
  document.querySelectorAll('[data-bar]').forEach((e) => {
    const f = (t - e.dataset.bar) / e.dataset.median;
    e.style.cssText = barStyle(f);
    e.title = `${Math.round(f * 100)}% of its median, ${dur(+e.dataset.median)}`;
  });
  document.querySelectorAll('[data-box]').forEach((e) => {
    const s = +e.dataset.box, m = +e.dataset.median, [f, over] = fillOf(s, m, t);
    if (f == null) return;
    const fill = e.querySelector('[data-fill]');
    if (fill) fill.style.cssText = boxFill(e.dataset.colour, f, over);
    e.title = `${e.dataset.text}\n${over ? 'past its median of ' + dur(m) : Math.round(f * 100) + '% of its median of ' + dur(m)}` +
      `\nETA ~${at(s + m)}${over ? ' (passed)' : ''}`;
  });
}
setInterval(tick, 1000);

// ---- a resource: its capacity, what holds it, what waits, its use over time; in the pane and on the resource page ----
const rangeButtons = () => [[1, '1h'], [24, '24h'], [168, '7d']].map(([h, l]) =>
  `<button data-range="${h}" class="rounded px-1.5 py-0.5 text-[11px] ${h === range ? 'bg-slate-700 text-slate-100' : 'text-slate-500 hover:text-slate-300'}">${l}</button>`).join('');
// The use of a resource over the range, from the samples (the peak of each step).
function useChart(r) {
  const sm = (range === 24 ? state.charts.samples : ranged) || state.charts.samples, pts = sm.points, xs = pts.map((p) => p.t);
  const c = resColour(r.name);
  let series, ymax, ref, keys, under = '';
  const gb = (v) => v != null ? v / 2 ** 30 : null;
  // Memory: used and available against the total; under it, the pages swapped in a second, against the warning's
  // threshold. A sample of before pswpin was kept has no rate: the line starts at the second sample that has it.
  if (r.name === 'memory') { series = [{ values: pts.map((p) => gb(p.mem_used)), colour: c, fill: true }, { values: pts.map((p) => gb(p.mem_available)), colour: '#c4b5fd' }]; ymax = r.capacity; ref = r.capacity; keys = [[c, 'used, GiB (peak)'], ['#c4b5fd', 'available, GiB (lowest)'], ['#475569', 'total']];
    const rate = pts.map((p) => p.swapin ?? null);
    under = '<div class="mt-2"></div>' + (rate.some((v) => v != null) ? lineChart({ xs, h: 32, ref: r.warn_swapin_per_s, series: [{ values: rate, colour: '#fb7185', fill: true }] })
      : frame(32, '<text x="4" y="20" fill="#64748b" font-size="11">no swap-in rate yet: it starts with the second sample that keeps it</text>')) +
      legend([['#fb7185', 'pages swapped in a second (peak)'], ['#475569', `warning, over ${r.warn_swapin_per_s ?? '?'} for two samples`]]); }
  else if (r.name === 'cores') { series = [{ values: pts.map((p) => p.load5), colour: c, fill: true }, { values: pts.map((p) => p.load1), colour: '#94a3b8', thin: true }]; ref = r.capacity; keys = [[c, 'load, 5-minute average (peak)'], ['#94a3b8', 'load, 1 minute (thin)'], ['#475569', 'cores']]; }
  else if (r.kind === 'claude') { series = [{ values: pts.map((p) => p.claude5 ?? null), colour: c, fill: true }, { values: pts.map((p) => p.claude7 ?? null), colour: '#a78bfa' }]; ymax = 100; keys = [[c, '5 hours, %'], ['#a78bfa', '7 days, %']]; }
  else if (r.kind === 'slots') { series = [{ values: pts.map((p) => (p.slots || {})[r.name] ?? null), colour: c, fill: true }]; ref = r.capacity; keys = [[c, 'slots in use (peak)'], ['#475569', 'slots']]; }
  else { series = [{ values: pts.map((p) => (p.uses || {})[r.name] ?? null), colour: c, fill: true }]; ymax = 1; keys = [[c, 'jobs holding it (peak)']]; }
  return lineChart({ xs, h: 64, ymax, ref, series }) + legend(keys) + under;
}
// Claude's facts on its resource's pane: each window, grey with its time where it is stale (#188), and where it is from;
// with the budget, the line to set to have the plan's own.
function claudeFacts(r, t) {
  const w = (k, l) => { const x = r[k] || {};
    return [l, `${x.stale ? `<span class="text-slate-500">${pctOf(x)}</span>` : pctOf(x)}${x.resets_at ? ` <span class="text-slate-500">resets ${esc(at(x.resets_at))}</span>` : ''}${x.as_of ? ` <span class="text-slate-500">${esc(asOf(x, t))}</span>` : ''}`]; };
  return [w('five_hour', '5 hours'), w('seven_day', '7 days'),
    ['From', r.source === 'plan' ? "the plan's own usage, as Claude Code's status line gives it (<code class=\"text-xs\">bosun statusline</code>)"
      : `tokens against the budget of the settings (${r.budget_5h ? '5h ' + tok(r.budget_5h) : 'no 5h budget'}, ${r.budget_7d ? '7d ' + tok(r.budget_7d) : 'no 7d budget'}): no session has given the plan's usage yet. To have it, put <code class="text-xs">${esc(STATUS_LINE)}</code> in your Claude Code settings`]];
}
const holderRow = (h, extra) => h.queue === 'outside'
  ? `<tr data-key="${esc(h.key)}" title="${esc(outsideTitle(h))}" class="anim-in">${[kindTag('outside'), name(h), icons(h), extra ?? ''].map((c) => `<td class="${TD}">${c}</td>`).join('')}</tr>`
  : tr(h.key, [kindTag(h.queue), name(h), icons(h), extra ?? '']);
function resourceBody(r) {
  let facts;
  if (r.kind === 'host') {
    facts = [['Capacity', `${fmtNum(r.capacity)} ${unitOf(r, r.capacity)}`], ['Kept back', `${fmtNum(r.reserve)} ${unitOf(r, r.reserve)}, for the host itself`],
      ['Declared', `${fmtNum(r.declared)} ${unitOf(r, r.declared)}: the reserve and the needs of the jobs that run`],
      ['Now', r.use != null ? (r.name === 'cores' ? `load ${r.use.toFixed(2)}, the 5-minute average`
        : `${fmtNum(r.use)} GiB used, ${fmtNum(r.available)} GiB available` + (r.swapin != null ? `; ${fmtNum(r.swapin)} pages swapped in a second` : '')) : '']];
  } else if (r.kind === 'claude') {
    const toks = (t) => Object.entries(t || {}).sort((a, b) => b[1] - a[1]).map(([m, n]) => `<span style="color:${modelColour(m)}">●</span> ${esc(m)} ${est(n)}`).join('<br>') || 'none';
    facts = [...claudeFacts(r, now()), ['Tokens, 5 hours', toks(r.tokens_5h)], ['Tokens, 7 days', toks(r.tokens_7d)]];
  } else if (r.kind === 'slots') {
    facts = [['Slots', `${r.capacity ?? '?'} <span class="text-slate-500">${r.by_hand ? 'set by hand' : 'what fits'}${r.fits != null && r.fits !== r.capacity ? `; ${r.fits} on the watcher's next pass` : ''}</span>`],
      ['A job needs', `${r.need.memory_gb} GiB, ${r.need.cores} core${r.need.cores === 1 ? '' : 's'}`]];
    facts.push(...slotsOutsideFacts(r, state.resources || []));
  } else facts = [['Capacity', '1 job at a time']];
  if (r.warning) facts.unshift(['Warning', `${badge(r.warning)} <span class="whitespace-pre-line ${r.warning.level === 'over' ? 'text-red-300' : 'text-yellow-200'}">${esc(r.warning.text)}</span>`]);
  const needCol = (h) => (h.need != null ? `<span class="whitespace-nowrap tabular-nums text-slate-400">${h.need} ${unitOf(r, h.need)}</span>` : '') +
    (r.name === 'memory' && h.rss != null ? ` <span class="whitespace-nowrap tabular-nums text-slate-500">· ${memText(h.rss)} in use</span>` : '');
  return dl(facts) +
    h3(`Held by (${r.holders.length})`) + table(['Kind', 'Activity', 'Needs', ''], r.holders.map((h) => holderRow(h, needCol(h))), 'Nothing holds it.') +
    (r.outside && r.outside.length ? h3(`Outside the queue (${r.outside.length})`) + table(['Kind', 'Activity', 'Needs', ''], r.outside.map((h) => holderRow(h, needCol(h))), '') : '') +
    h3(`Waiting (${r.waiters.length})`) + table(['Kind', 'Activity', 'Needs', ''], r.waiters.map((h) => holderRow(h, needCol(h))), 'Nothing waits for it.') +
    `<div class="mb-1.5 mt-5 flex items-center justify-between"><span class="text-xs font-semibold uppercase tracking-wider text-slate-500">Use over time</span><span class="flex gap-1">${rangeButtons()}</span></div>` + useChart(r);
}
// A slots box's facts of what runs outside its queue: a heavy build outside is the builds box's; the sessions outside, their
// count and the room beside them, the sessions box's; and the builds and plans boxes say what the sessions outside hold
// when they use a counted core, as it is taken from the host before their slots are fitted too.
function slotsOutsideFacts(r, rs) {
  const facts = [], outs = (r.outside || []).length;
  if (outs && r.name === 'builds') facts.push(['Outside the queue', `${outs} heavy build${outs === 1 ? '' : 's'} run${outs === 1 ? 's' : ''} on the host that the builds queue did not start; each takes a slot, and a build of the queue waits for room beside ${outs === 1 ? 'it' : 'them'}.`]);
  if (outs && r.name === 'sessions') facts.push(['Outside the queue', `${outs} session${outs === 1 ? '' : 's'} run on the host that no queue started; each is shown in a slot, and holds what it uses, its memory and, but a suspended one, the cores it uses now, taken from the host before the slots are fitted: ${esc(outsideHolds(rs))}. ${r.room != null ? `Room beside them: ${r.room} slot${r.room === 1 ? '' : 's'}.` : ''}`]);
  // the cores the sessions outside use are taken from the host before the builds' and plans' slots are fitted too
  else if (r.name !== 'sessions' && outsideCores(rs)) facts.push(['Sessions outside', `${esc(outsideHolds(rs))}, taken from the host before the slots are fitted: they may leave this queue fewer slots (bosun says which).`]);
  return facts;
}
// The cores the sessions outside hold as the fit counts them: each one's whole cores, half up, added.
function outsideCores(rs) {
  return ((rs.find((r) => r.name === 'cores') || {}).holders || []).filter((h) => h.queue === 'outside' && h.need != null)
    .reduce((a, h) => a + Math.round(h.need), 0);
}
// What the sessions outside hold, from the needs of their rows in the memory and cores resources: the cores as the fit
// counts them, the memory as they use it.
function outsideHolds(rs) {
  const mem = ((rs.find((r) => r.name === 'memory') || {}).holders || []).filter((h) => h.queue === 'outside' && h.need != null);
  const n = mem.length, k = outsideCores(rs);
  const m = mem.reduce((a, h) => a + h.need, 0);
  return `${n} session${n === 1 ? '' : 's'} outside the queues hold${n === 1 ? 's' : ''} ${k} core${k === 1 ? '' : 's'} and ${m.toFixed(1)} GiB`;
}
function renderResourcePane() {
  const r = state && res(resourceKey);
  if (!state) return;
  if (!r) { morph($('pane'), closeBar('') + '<p class="text-slate-500">No such resource.</p>'); return; }
  morph($('pane'), closeBar(`<span class="text-base font-semibold text-slate-100"><span style="color:${resColour(r.name)}">●</span> ${esc(r.title)}${badge(r.warning)}</span> <span class="tabular-nums text-slate-300">${resLine(r)}</span>`) + resourceBody(r));
  tick();
}
// The resource page: every resource, each a card; its title opens it in the pane.
function renderResources() {
  if (view !== 'resources' || !state) return;
  morph($('view-resources'), `<div class="mb-3 flex items-baseline justify-between"><h2 class="text-xs font-semibold uppercase tracking-wider text-slate-500">Resources</h2>
    <a href="#settings" data-view="settings" class="text-xs text-sky-400 hover:underline">Settings</a></div>
    ${longOutside()}
    <div class="grid grid-cols-1 gap-3 xl:grid-cols-2">${(state.resources || []).map((r) => `<div class="rounded-lg border border-slate-800 bg-slate-900 p-3">
      <div data-resource="${esc(r.name)}" class="mb-2 flex cursor-pointer items-baseline justify-between gap-2 hover:brightness-125"><span class="text-sm font-semibold text-slate-100"><span style="color:${resColour(r.name)}">●</span> ${esc(r.title)}${badge(r.warning)}</span><span class="text-xs tabular-nums text-slate-300">${resLine(r)}</span></div>
      ${resourceBody(r)}</div>`).join('')}</div>`);
  tick();
}

// ---- the settings: shown to all; changed only with the token, asked once and kept in this browser ----
const TOKEN_KEY = 'bosun-web.token';
let settingsData = null, settingsNote = '';
let settingsSection = 'general';   // the section of Settings shown: general, backends (#126), models (#189), trackers (#132) or notifications (#158)
const storedToken = () => { try { return localStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; } };
function forgetToken() {
  try { localStorage.removeItem(TOKEN_KEY); } catch (e) { /* nothing kept */ }
  renderSettings();
}
// A token that was taken is kept; an owner's change is sent with none.
function keepToken(t) {
  if (t) try { localStorage.setItem(TOKEN_KEY, t); } catch (e) { /* asked again next time */ }
}
// #168: what the page knows of who is at it. An owner logged in through Cloudflare Access, in front of the page, is asked
// for no token: each request carries their login, which the server checks.
let owner = false, loginGone = false;
let known = Promise.resolve();   // the first answer to that
const trusted = () => owner || !!storedToken();
const LOGIN_OVER = 'your login has run out: load the page again to log in';
let pairing = null;   // the open dialog of pairing: {title, text} said, or {link, until} of a code; null where it is shut
let pairTimer = 0, pairGen = 0;   // pairGen: the last dialog opened or shut; an answer to one before it is dropped
// ----
// Whether an answer is of the login in front of the page, and not of Bosun, which answers no call with a redirect or a page.
function loginPage(r) {
  return r.type === 'opaqueredirect' || (r.status < 500 && /^text\/html/.test(r.headers.get('Content-Type') || ''));
}
function loginOver() {
  owner = false;
  if (!loginGone) showToast({ kind: 'update', text: 'Your login has run out: load the page again', tone: 'amber', reload: true });
  loginGone = true;
}
// One request that acts: { ok, status, a (the answer), error (why not, in words) }. The header says that it is this page's
// own, which another site's page cannot: the login counts only beside it. The token goes with it where there is one.
async function ask(method, path, t, body) {
  const headers = { 'X-Bosun-Page': '1' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (t) headers.Authorization = 'Bearer ' + t;
  const no = (status, error, a = {}) => ({ ok: false, status, a, error });
  try {
    const r = await fetch(path, { method, headers, redirect: 'manual', body: body === undefined ? undefined : JSON.stringify(body) });
    if (loginPage(r)) { loginOver(); return no(0, LOGIN_OVER); }
    const a = await r.json();
    if (r.ok) return { ok: true, status: r.status, a, error: '' };
    const was = owner;
    if ([401, 403].includes(r.status) && path !== '/api/pair/new') owner = false;   // a code is made with the token alone
    return no(r.status, r.status === 401 && was && !t ? 'your login is not taken as an owner\'s now: give the token, or load the page again' : a.error || String(r.status), a);
  } catch (e) { return no(0, 'the server did not answer'); }
}
// Whether the person at the page is an owner: asked at its load, and when the stream is back after it was away.
async function loadWho() {
  const was = owner;
  try {
    const r = await fetch('/api/who', { headers: { 'X-Bosun-Page': '1' }, cache: 'no-store', redirect: 'manual' });
    if (loginPage(r)) loginOver();
    else if (r.status < 500) owner = r.ok && (await r.json()).owner === true;
  } catch (e) { /* as it was: the next answer says */ }
  if (owner === was) return;
  renderSettings();
  if (longKey && state) renderLongPane();
}
// What Settings says of the token: why none can be given, that none is asked, that one is kept here, or the field for it.
function tokenRow(ro) {
  if (ro) return '<p class="rounded border border-slate-800 bg-slate-900 px-3 py-2 text-slate-400">Read-only: there is no <code class="text-xs">BOSUN_WEB_TOKEN</code> in <code class="text-xs">~/.config/bosun/web.env</code>. Set one there to change the settings from this page.</p>';
  const login = owner ? '<p class="text-[11px] text-slate-500">You are logged in as an owner (Cloudflare Access): no token is asked.</p>' : '';
  if (storedToken()) {
    return login + `<div class="flex flex-wrap items-center gap-3"><span class="text-[11px] text-slate-500">The token is kept in this browser. <button type="button" id="token-forget" class="text-sky-400 hover:underline">Forget it</button></span>
      <button type="button" data-pair title="Give another device this token, by a QR code" class="rounded border border-slate-700 px-3 py-1 text-slate-200 hover:bg-slate-800 phone:min-h-11">Pair a device</button></div>`;
  }
  return login || `<label class="flex items-center gap-3"><span class="text-slate-400">Token</span><input id="token" type="password" autocomplete="off" placeholder="BOSUN_WEB_TOKEN of web.env" class="w-64 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none"><span class="text-[11px] text-slate-500">asked once, kept in this browser</span></label>`;
}

// ---- pairing a device (#168): a browser with the token shows a QR code of a link, good for 5 minutes and one use; the
// browser that opens it is given the token, as if it had been typed there. The code is in the link's fragment, which no
// browser sends: so it is in no request's address, no proxy's log and no Referer; and it leaves the address at once. ----
const pairNow = () => Date.now();
// The code of a link's fragment: null where it is no pairing link, "" where the code is not whole. A link of Settings →
// Notifications (#189) has "&notifications" after its code.
function pairCodeOf(hash) {
  if (!hash.startsWith('#pair=')) return null;
  const [code, to] = hash.slice(6).split(/&(.*)/s);
  return /^[A-Za-z0-9_-]{16,128}$/.test(code) && (to === undefined || to === 'notifications') ? code : '';
}
// Where a pairing link leads, after the device is paired: "notifications" for the link of that section, else "".
function pairForOf(hash) {
  return pairCodeOf(hash) && /&notifications$/.test(hash) ? 'notifications' : '';
}
// What a device paired by the link of Settings → Notifications is told, and whether it is offered to turn them on: an
// iPhone's Safari gives a page no push, only the app on the Home Screen does, so there the last tap is in the app.
function pairedPush(h) {
  const has = 'This browser has the token now. ';
  if (h.phone && !h.standalone) return { push: false, text: has + 'On an iPhone or iPad, push comes only to the app on the Home Screen, which keeps its own storage, apart from Safari\'s. Under Settings → Notifications this page shows a pairing code for the app: copy it, choose Share, then Add to Home Screen, open Bosun from there, paste the code, and tap Turn on notifications (iOS 16.4 or later).' };
  if (!h.secure) return { push: false, text: has + 'Notifications need the page over HTTPS: open it at its https address, and turn them on there.' };
  if (!h.here) return { push: false, text: has + 'This browser, or its private window, gives a page no push notifications: open the page in a window that is not private, or in another browser.' };
  return { push: true, text: has + 'Tap Turn on notifications, and allow them where the browser asks.' };
}
// Where the page was opened by a pairing link: the code leaves the address and the history before all else.
function takePairing() {
  const code = pairCodeOf(location.hash);
  if (code === null) return false;
  const to = pairForOf(location.hash);   // the section it leads to stays in the address, and is opened
  history.replaceState(null, '', location.pathname + location.search + (to ? '#settings/' + to : ''));
  usePairing(code, to);
  return true;
}
async function usePairing(code, to) {
  const gen = ++pairGen;
  const say = (title, text, more = {}) => { if (gen === pairGen) { pairing = { title, text, ...more }; renderPair(); } };
  if (!code) { say('This device is not paired', 'The link is not whole. Make a new one on the device that has the token, and scan it again.'); return; }
  say('Pairing this device…', '');
  const x = await ask('POST', '/api/pair', '', { code });
  const token = x.ok && typeof x.a.token === 'string' ? x.a.token : '';
  if (token) keepToken(token);
  if (token && storedToken() === token && to === 'notifications') {
    const n = pairedPush(pushHere());
    say('This device is paired', n.text, { push: n.push });
    renderSettings();
  } else if (token && storedToken() === token) {
    say('This device is paired', 'This browser has the token now, and is not asked for it again. An app on an iPhone\'s home screen keeps its own: pair it apart, or type the token there.');
    renderSettings();
    if (longKey && state) renderLongPane();
  } else if (x.status === 410) say('This device is not paired', 'The code is used, or out of time: one is good for 5 minutes, and once. Make a new one on the device that has the token.');
  else say('This device is not paired', token ? 'This browser keeps nothing for this page, as a private window may not.' : `It did not work: ${x.error || 'the server gave no token'}.`);
}
// Whether another device can reach the page at this host: not where it is open on a forwarded port.
function farHost(host) {
  const h = host.toLowerCase();
  return !(h === 'localhost' || h.endsWith('.localhost') || h === '[::1]' || h === '0.0.0.0' || /^127\.\d+\.\d+\.\d+$/.test(h));
}
async function openPair() {
  const gen = ++pairGen;
  if (!farHost(location.hostname)) {
    pairing = { title: 'Pair a device', text: `This page is open at ${location.origin}, a forwarded port of this machine: another device cannot open that address. Open the page at the server's own address on the network, and pair from there.` };
    renderPair();
    return;
  }
  pairing = { title: 'Pair a device', text: 'Making a code…' };
  renderPair();
  const x = await ask('POST', '/api/pair/new', storedToken());
  if (x.status === 401) forgetToken();
  if (gen !== pairGen) return;
  pairing = x.ok ? { link: `${location.origin}/#pair=${x.a.code}`, until: pairNow() + x.a.seconds * 1000 }
    : { title: 'Pair a device', text: `No code was made: ${x.error}.` };
  renderPair();
}
// A pairing link's QR code, the time it is good for, and the link as text.
function pairQr(link, left) {
  const m = qrMatrix(link), time = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
  return `${m ? `<div data-key="qr" class="mt-3 flex justify-center">${qrSvg(m)}</div>` : ''}
      <p data-key="left" class="mt-2 text-center text-slate-400">Good for <span class="tabular-nums text-slate-200">${time}</span></p>
      <p data-key="link" class="mt-3 text-[11px] text-slate-500">Or open this link there: <code class="select-all break-all text-slate-300">${esc(link)}</code></p>`;
}
function renderPair() {
  const p = pairing, dlg = $('pair-dialog');
  clearInterval(pairTimer);
  if (!p) return;
  const left = p.link ? Math.ceil((p.until - pairNow()) / 1000) : 0;
  if (p.link && left <= 0) { delete p.link; p.title = 'Pair a device'; p.text = 'The code is out of time.'; p.again = true; }
  const push = p.push ? '<button type="button" data-push-on data-pair-close class="rounded bg-sky-700 px-3 py-1 text-slate-100 hover:bg-sky-600 phone:min-h-11">Turn on notifications</button>' : '';
  const buttons = `<div class="mt-3 flex justify-end gap-2">${p.again ? '<button type="button" data-pair class="rounded bg-sky-700 px-3 py-1 text-slate-100 hover:bg-sky-600">Make a new one</button>' : ''}${push}<button type="button" data-pair-close class="rounded px-3 py-1 text-slate-300 hover:bg-slate-800">Close</button></div>`;
  if (p.link) {
    morph(dlg, `<h2 data-key="title" class="text-base font-semibold text-slate-100">Pair a device</h2>
      <p data-key="how" class="mt-2 text-slate-300">Scan this with the other device's camera, on the same network. It works once, and gives that browser the token: whoever opens it can do all that this page can.</p>
      ${pairQr(p.link, left)}${buttons}`);
    pairTimer = setInterval(renderPair, 1000);
  } else {
    morph(dlg, `<h2 data-key="title" class="text-base font-semibold text-slate-100">${esc(p.title)}</h2><p data-key="text" class="mt-2 text-slate-300">${esc(p.text)}</p>${buttons}`);
  }
  if (!dlg.open) dlg.showModal();
}
function closePair() {
  pairGen++;
  pairing = null;
  clearInterval(pairTimer);
  const dlg = $('pair-dialog');
  dlg.innerHTML = '';
  if (dlg.open) dlg.close();
}
// Settings → Notifications (#189) shows a QR code of a pairing link that opens the page there, paired and offering to turn
// the notifications on. It is made as the section is opened, with the token this browser keeps; not on a phone or a
// tablet (an iPhone's, or any whose pointer is a finger alone), which is the device that scans it. One left out of time is
// made again with a tap. On an iPhone push comes only to the app on the Home Screen, whose storage is apart from Safari's:
// so Safari, paired, shows a one-use code to copy (made as the link's, good 5 minutes and once), and the app, with no
// token, offers to paste it; then Turn on notifications is the last tap. The code is never in an address, and is sent only
// in the body of POST /api/pair, as the link's is.
let notifyPair = null, notifyTimer = 0, notifyGen = 0;   // the section's: {link, until}, {code, until}, {paste, error} or {text, again}
async function loadNotifyPair() {
  const gen = ++notifyGen, h = pushHere();
  clearInterval(notifyTimer);
  const say = (text, again = false) => { notifyPair = { text, again }; renderNotifyPair(); };
  const iphone = h.phone && !h.standalone;   // Safari on an iPhone or iPad: a code for its app
  if (!iphone && (h.phone || h.touch)) { notifyPair = h.standalone && !trusted() ? { paste: true } : null; renderNotifyPair(); return; }
  if (iphone && !storedToken()) { notifyPair = null; renderNotifyPair(); return; }
  if (!storedToken()) { say('The QR code is made with the token this browser keeps: give it under General, then open this section again.'); return; }
  if (!iphone && !farHost(location.hostname)) { say(`This page is open at ${location.origin}, a forwarded port of this machine: another device cannot open that address. Open the page at the server's own address on the network for its QR code.`); return; }
  say('Making a code…');
  const x = await ask('POST', '/api/pair/new', storedToken());
  if (gen !== notifyGen) return;
  if (x.status === 401) forgetToken();
  if (gen !== notifyGen) return;
  if (!x.ok) { say(`No code was made: ${x.error}.`, true); return; }
  const until = pairNow() + x.a.seconds * 1000;
  notifyPair = iphone ? { code: x.a.code, until } : { link: `${location.origin}/#pair=${x.a.code}&notifications`, until };
  renderNotifyPair();
}
function renderNotifyPair() {
  const el = $('notify-pair'), p = notifyPair;
  clearInterval(notifyTimer);
  if (!el) { notifyPair = null; return; }   // the section was left: a new code when it is opened again
  if (!p) { el.innerHTML = ''; return; }
  const timed = p.link || p.code, left = timed ? Math.ceil((p.until - pairNow()) / 1000) : 0;
  if (timed && left <= 0) { notifyPair = { text: 'The code is out of time.', again: true }; renderNotifyPair(); return; }
  const time = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
  const again = p.again ? '<button type="button" data-notify-pair class="mt-3 rounded border border-slate-700 px-3 py-1 text-slate-200 hover:bg-slate-800 phone:min-h-11">Make a new one</button>' : '';
  const box = (title, body) => `<div class="rounded-lg border border-slate-800 bg-slate-900 p-3"><h2 class="text-xs font-semibold uppercase tracking-wider text-slate-500">${title}</h2>${body}</div>`;
  if (p.paste) {
    el.innerHTML = box('Pair this app', `<p class="mt-1 text-[11px] text-slate-500">This app on the Home Screen keeps its own storage, apart from Safari's. Copy the pairing code Safari shows under Settings → Notifications, and paste it here.</p>
      <label class="mt-3 flex flex-wrap items-center gap-2"><span class="text-slate-300">Paste the pairing code</span><input id="pair-code" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="the code from Safari" class="w-64 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none"></label>
      <button type="button" data-pair-paste class="mt-3 rounded bg-sky-700 px-3 py-1 text-slate-100 hover:bg-sky-600 phone:min-h-11">Pair this app</button>${p.error ? `<p class="mt-2 text-[11px] text-rose-300">${esc(p.error)}</p>` : ''}`);
    return;
  }
  if (p.code) {
    el.innerHTML = box('For the app on the Home Screen', `<p class="mt-1 text-[11px] text-slate-500">On an iPhone or iPad push comes only to the app on the Home Screen, which keeps its own storage. Copy this code, choose Share, then Add to Home Screen, open Bosun from there, paste the code in Settings → Notifications, and tap Turn on notifications. It works once.</p>
      <div class="mt-3 flex flex-wrap items-center gap-3"><code class="select-all break-all rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-slate-100">${esc(p.code)}</code><button type="button" data-pair-copy class="rounded border border-slate-700 px-3 py-1 text-slate-200 hover:bg-slate-800 phone:min-h-11">Copy</button></div>
      <p class="mt-2 text-slate-400">Good for <span class="tabular-nums text-slate-200">${time}</span></p>`);
  } else {
    el.innerHTML = box('On a phone', `<p class="mt-1 text-[11px] text-slate-500">Scan this with the phone's camera, on the same network: it opens this page there, paired, with Turn on notifications. It works once, and gives that browser the token. On an iPhone push comes only to the app on the Home Screen: Safari, paired, shows a code to paste in the app, and the last tap is there.</p>`
      + (p.link ? pairQr(p.link, left) : `<p class="mt-2 text-slate-300">${esc(p.text)}</p>${again}`));
  }
  if (timed) notifyTimer = setInterval(renderNotifyPair, 1000);
}
// The app on an iPhone's Home Screen pairs itself with the code Safari showed: the token, as a pairing link gives it.
async function pastePair() {
  const f = $('pair-code'), code = pairCodeOf('#pair=' + (f ? String(f.value || '').trim() : ''));
  const again = (error) => { notifyPair = { paste: true, error }; renderNotifyPair(); };
  if (!code) { again('The code is not whole: copy it again in Safari, under Settings → Notifications.'); return; }
  const x = await ask('POST', '/api/pair', '', { code });
  const token = x.ok && typeof x.a.token === 'string' ? x.a.token : '';
  if (token) keepToken(token);
  if (token && storedToken() === token) {
    notifyPair = { text: 'This app is paired: tap Turn on notifications.' };
    renderNotifyPair();
    renderSettings();
    return;
  }
  again(x.status === 410 ? 'The code is used, or out of time: make a new one in Safari, under Settings → Notifications.'
    : token ? 'This app keeps nothing for this page.' : `It did not work: ${x.error || 'the server gave no token'}.`);
}
document.addEventListener('click', (e) => {
  if (e.target.closest('[data-notify-pair]')) loadNotifyPair();
  else if (e.target.closest('[data-pair-paste]')) pastePair();
  else if (e.target.closest('[data-pair-copy]') && notifyPair && notifyPair.code && navigator.clipboard) {
    const b = e.target.closest('[data-pair-copy]');
    navigator.clipboard.writeText(notifyPair.code).then(() => { b.textContent = 'Copied'; }, () => { b.textContent = 'Select it and copy'; });
  }
});
$('pair-dialog').addEventListener('close', () => { if (pairing) closePair(); });   // Escape too
document.addEventListener('click', (e) => {
  if (e.target.closest('[data-pair-close]')) closePair();
  else if (e.target.closest('[data-pair]')) openPair();
});

// ---- the settings as they are, and their change ----
async function loadSettings() {
  try { settingsData = await (await fetch('/api/settings')).json(); } catch (e) { settingsData = null; settingsNote = 'The settings could not be read.'; }
  renderSettings();
}
// General keeps what is of the whole Bosun (#189); each machine's slots, what it keeps back and its warnings are its
// backend's, under Backends; Claude's budget and its warning are under Models.
const SETTING_GROUPS = [
  ['What a job needs', 'The memory and cores each kind of job declares, on whichever machine it runs. A build\'s memory is also its cap. A session\'s and a planner round\'s cores may be a fraction (0.25 a step): they wait on the model, and their builds run in the builds queue.',
    ['builds_memory_gb', 'builds_cores', 'sessions_memory_gb', 'sessions_cores', 'plans_memory_gb', 'plans_cores']],
  ['Long-running jobs', 'A person\'s jobs that run until stopped, outside the slots (bosun run --detach): how many may run at once, each person and in all (0: none), and the memory cap of each, with no swap.',
    ['long_per_person', 'long_total', 'long_memory_gb']],
  ['Warnings', 'A queue gets a yellow "!" when a job has waited longer than this for a slot. A warning only shows; it starts and stops nothing.',
    ['warn_wait_min']],
];
const MODEL_GROUPS = [
  ['Claude\'s budget', 'Tokens a window, used only while no session has given the plan\'s own usage (bosun statusline); off, none.', ['claude_budget_5h', 'claude_budget_7d']],
  ['Warnings', 'Claude gets a yellow "!" over this share of the 5 hours or the 7 days, red at the limit. A warning only shows; it starts and stops nothing.', ['warn_claude_pct']],
];
const WARN_LABEL = { warn_load_pct: 'the 5-minute load, % of the cores', warn_available_pct: 'memory available under, % (red under 5)',
  warn_swapin_per_s: 'pages swapped in a second, two samples running',
  warn_claude_pct: 'Claude, 5 hours or 7 days, %', warn_wait_min: 'a job waiting for a slot (minutes)',
  long_per_person: 'running at once, each person', long_total: 'running at once, in all', long_memory_gb: 'memory cap of each (GiB)' };
const SETTING_LABEL = (k) => WARN_LABEL[k] || k.replace(/_gb$/, ' (GiB)').replace(/_5h$/, ', 5 hours').replace(/_7d$/, ', 7 days').replace(/_/g, ' ');
// The sliders' ranges (#189), [least, top, step]: a top is widened to a value set over it. Memory and cores go up to the
// host's (64 GiB and 16 cores where they are not known); a count of slots, as the backends' sliders.
const RANGE = { warn_load_pct: [1, 200, 1], warn_available_pct: [1, 100, 1], warn_swapin_per_s: [0, 1000, 10], warn_claude_pct: [1, 100, 1], warn_wait_min: [1, 240, 1], long_per_person: [0, 8, 1], long_total: [0, 16, 1], claude_budget_5h: [1e6, 1e8, 1e6], claude_budget_7d: [1e7, 1e9, 1e7] };
// The cores of a session or a planner round may be a fraction (#150): a quarter of a core a step, from a quarter; a
// smaller one set in the file widens the bottom. Every other setting is whole.
function settingRange(k, v, host) {
  const h = host || {}, least = k.startsWith('reserve_') ? 0 : 1;
  const r = RANGE[k] || (/_memory_gb$/.test(k) ? [least, Math.max(1, Math.floor(h.memory_gb || 64)), 1]
    : ['sessions_cores', 'plans_cores'].includes(k) ? [0.25, Math.max(1, h.cores || 16), 0.25]
    : /_cores$/.test(k) ? [least, Math.max(1, h.cores || 16), 1] : [0, 8, 1]);
  return { min: v != null && v > 0 ? Math.min(r[0], v) : r[0], max: Math.max(r[1], v ?? r[0]), step: r[2] };
}
// A switch, as the Backends section's: attrs names what it changes.
function switchHtml(attrs, on, ro, label) {
  return `<label class="inline-flex cursor-pointer items-center gap-2"><input type="checkbox" ${attrs} ${on ? 'checked' : ''} ${ro ? 'disabled' : ''} class="peer sr-only"><span class="relative h-5 w-9 shrink-0 rounded-full bg-slate-700 transition-colors peer-checked:bg-sky-500 peer-disabled:opacity-60 after:absolute after:top-0.5 after:left-0.5 after:h-4 after:w-4 after:rounded-full after:bg-white after:transition-transform peer-checked:after:translate-x-4"></span>${label ? `<span class="text-[11px] text-slate-300">${label}</span>` : ''}</label>`;
}
// A setting of General or Models (#189): a slider with its count, as the Backends section's; Claude's budget, which may
// be none, has a switch beside it.
function settingField(k, ro) {
  const d = settingsData, v = d.values[k], may = k.startsWith('claude_budget_'), on = v != null;
  const r = settingRange(k, v, d.host), off = ro || (may && !on), shown = v ?? d.defaults[k] ?? r.min;
  const count = may && !on ? 'none' : may ? tok(shown) : String(shown);
  return `<div class="flex items-center justify-between gap-3 py-1.5 max-md:flex-col max-md:items-start max-md:gap-1"><span class="text-slate-400">${esc(SETTING_LABEL(k))}</span>
    <span class="flex items-center gap-3">${may ? switchHtml(`data-setting-on="${k}" aria-label="A budget, ${esc(SETTING_LABEL(k))}"`, on, ro, '') : ''}<input type="range" min="${r.min}" max="${r.max}" step="${r.step}" value="${shown}" data-setting-num="${k}" aria-label="${esc(SETTING_LABEL(k))}" ${off ? 'disabled' : ''} class="w-48 accent-sky-500 max-md:w-40 ${off ? 'opacity-60' : ''}"><span data-setting-count class="w-12 text-right font-semibold tabular-nums text-slate-100">${esc(count)}</span></span></div>`;
}
function renderSettings() {
  if (view !== 'settings') return;
  // its sections in a list on the left, as the mock-up of the backends (#126); on a phone, a row over the section
  const item = (on) => `block rounded px-3 py-1.5 max-md:py-2 ${on ? 'bg-slate-800 text-slate-100' : 'text-slate-400 hover:bg-slate-900 hover:text-slate-200'}`;
  const nav = `<nav aria-label="Sections of the settings" class="w-44 shrink-0 flex-wrap space-y-0.5 max-md:flex max-md:w-auto max-md:gap-1 max-md:space-y-0">
    <a href="#settings" data-section="general" class="${item(settingsSection === 'general')}">General</a><a href="#settings/backends" data-section="backends" class="${item(settingsSection === 'backends')}">Backends</a><a href="#settings/models" data-section="models" class="${item(settingsSection === 'models')}">Models</a><a href="#settings/trackers" data-section="trackers" class="${item(settingsSection === 'trackers')}">Trackers</a><a href="#settings/notifications" data-section="notifications" class="${item(settingsSection === 'notifications')}">Notifications</a></nav>`;
  const page = (body) => { $('view-settings').innerHTML = `<div class="flex gap-6 max-md:flex-col max-md:gap-3">${nav}<div class="min-w-0 flex-1">${body}</div></div>`; };
  if (settingsSection === 'backends') { page('<div id="settings-backends"></div>'); renderBackends(); return; }
  if (settingsSection === 'trackers') { page('<div id="settings-trackers"></div>'); renderTrackers(); loadTrackers(); return; }
  if (settingsSection === 'notifications') { page('<div class="mb-4 max-w-2xl">' + noticeSettings(noticeKinds) + '</div><div id="settings-notifications"></div><div id="notify-pair" class="mt-4 max-w-2xl"></div>'); renderPush(); loadPush(); if (notifyPair) renderNotifyPair(); else loadNotifyPair(); return; }
  const models = settingsSection === 'models', d = settingsData;
  const version = models ? '' : `<div class="max-w-2xl rounded-lg border border-slate-800 bg-slate-900 p-3"><div class="text-xs uppercase tracking-wider text-slate-500">Version</div>
    <div id="settings-about" class="mt-1 text-slate-400">${aboutHtml(state && state.about)}</div></div>`;
  if (!d) { page(`<p class="mb-4 text-slate-500">${esc(settingsNote || 'Loading…')}</p>` + version); return; }
  const ro = !d.writable;
  const group = ([title, note, keys]) => `<div class="rounded-lg border border-slate-800 bg-slate-900 p-3"><div class="text-xs uppercase tracking-wider text-slate-500">${esc(title)}</div>
      <div class="mb-1 text-[11px] text-slate-500">${esc(note)}</div>${keys.map((k) => settingField(k, ro)).join('')}</div>`;
  page(`<div class="max-w-2xl space-y-4">
    <div class="flex items-baseline justify-between"><h2 class="text-xs font-semibold uppercase tracking-wider text-slate-500">${models ? 'Models' : 'General'}</h2>
      <a href="#resources" data-view="resources" class="text-xs text-sky-400 hover:underline">Resources</a></div>
    <p class="text-[11px] text-slate-500">In <code>${esc(d.path)}</code>. ${models ? 'Claude\'s usage is the plan\'s own where a session gives it through bosun statusline; else its tokens are counted against this budget.' : 'What is of the whole Bosun. Each machine\'s slots, what it keeps back and its warnings are its own, under <a href="#settings/backends" data-section="backends" class="text-sky-400 hover:underline">Backends</a>; Claude\'s budget is under Models.'} Each change is saved as it is made.</p>
    ${(models ? MODEL_GROUPS : SETTING_GROUPS).map(group).join('')}
    ${tokenRow(ro)}
    <p id="settings-note" class="text-[11px] text-slate-400">${esc(settingsNote)}</p>${version}</div>`);
}
// A change of a setting, saved as it is made, with the token, as the backends' are.
async function saveSettings(body) {
  const t = $('token') ? $('token').value.trim() : storedToken();
  if (!t && !owner) { settingsNote = 'The token is needed to change the settings.'; renderSettings(); return; }
  const r = await ask('POST', '/api/settings', t, body);
  if (r.ok) {
    keepToken(t);
    settingsData = r.a; settingsNote = 'Saved.';
  } else {
    if (r.status === 401) forgetToken();
    settingsNote = 'Not saved: ' + r.error;
  }
  renderSettings();
}
document.addEventListener('input', (e) => {
  const s = e.target.closest && e.target.closest('[data-setting-num]');
  if (!s) return;
  const c = s.parentElement.querySelector('[data-setting-count]');
  if (c) c.textContent = s.dataset.settingNum.startsWith('claude_budget_') ? tok(+s.value) : s.value;
});
document.addEventListener('change', (e) => {
  const el = e.target;
  if (el.matches && el.matches('[data-setting-num]')) saveSettings({ [el.dataset.settingNum]: +el.value });
  else if (el.matches && el.matches('[data-setting-on]')) {
    const k = el.dataset.settingOn, s = document.querySelector(`[data-setting-num="${k}"]`);
    saveSettings({ [k]: el.checked ? +(s ? s.value : settingRange(k, null).min) : '' });
  }
});

// ---- the backends (#126): Settings → Backends, a card per backend and the chosen one's settings. Each change runs
// `bosun backend …` on the server with the token (POST /api/backend/<act>), as the settings do; the page shows its result
// on its next update, as the state has it. ----
// The header's count of slots: with one backend, each queue's as before; with more, the sessions and builds of all of
// them summed, and the plans queue's, which stays on this machine.
function headerSlots(s) {
  const bs = s.backends || [], sl = s.slots || {};
  const row = (q, used, total) => ({ queue: q, used, total, outside: (sl[q] && sl[q].outside) || 0 });
  const of = (q) => sl[q] || {};
  if (bs.length <= 1) return { backends: 0, rows: Object.keys(QUEUE).map((q) => row(q, of(q).used, of(q).total)) };
  const sum = (q, k) => bs.reduce((a, b) => a + b[q][k], 0);
  return { backends: bs.length, rows: [row('sessions', sum('sessions', 'used'), sum('sessions', 'slots')),
    row('builds', sum('builds', 'used'), sum('builds', 'slots')), row('plans', of('plans').used, of('plans').total)] };
}
// A backend's state on its card: online with its load, asleep with the time of its check (ghosted), drained, wb
// differs or unchecked. clock gives a time as the page shows it.
function backendState(b, clock) {
  const c = b.check || {};
  const text = b.state === 'online' ? 'online' + (c.load != null && c.cores ? ` · load ${c.load} / ${c.cores}` : '')
    : b.state === 'asleep' ? 'asleep' + (c.t ? ' · checked ' + clock(c.t) : '') : b.state;
  return { text, tone: b.state, ghost: b.state === 'asleep' };
}
const BACKEND_TONE = { online: '#34d399', asleep: '#64748b', drained: '#f59e0b', 'wb differs': '#fb7185', unchecked: '#94a3b8' };
// Its wb, as its latest check found it, and whether it matches the pin of the repository (wb check there).
function wbLine(b) {
  const c = b.check;
  if (!c) return { version: '', text: 'not checked yet', ok: false };
  if (!c.reachable) return { version: '', text: 'not reached at its last check', ok: false };
  const version = String(c.wb || '').replace(/^wb\s+/, '');
  return c.matches ? { version, text: 'matches the pin ✓', ok: true } : { version, text: 'differs from the pin', ok: false };
}
// The owner's words of Has, with one added or one removed, as the file keeps them: between commas.
function hasAfter(added, add, remove) {
  const w = (add || '').trim(), out = added.filter((x) => x !== remove);
  if (w && !out.includes(w)) out.push(w);
  return out.join(',');
}
// The backend a running job's row names: one over ssh; a job here names none.
function onBackend(j, bs) {
  const b = (bs || []).find((x) => x.name === j.backend);
  return b && !b.local ? b.name : '';
}
// A backend's slots of a kind, its running jobs first, then the heavy builds outside the queue (#153), then null for each
// free one; a job over its slots (they were set lower while it ran) keeps its box.
// A planner round placed on a backend holds one of its session slots (#147): it is in the backend's jobs; one of before
// is in none.
function slotsOf(b, kind, running) {
  const round = (j) => kind === 'sessions' && j.queue === 'plans' && (b.jobs || []).some((x) => x.queue === 'plans' && x.id === j.id);
  const jobs = (running || []).filter((j) => (j.queue === kind && j.backend === b.name) || round(j)).concat(b[kind].outside || []);
  return Array.from({ length: Math.max(b[kind].slots, jobs.length) }, (_, i) => jobs[i] || null);
}
// The left panel shows each backend's slots where there is more than one; with one, the queues' as before.
function backendRows(bs) {
  return (bs || []).length > 1;
}
// A backend's row of the left panel: its name and state, and its sessions' and builds' boxes.
function backendPanel(b) {
  const st = backendState(b, at), kinds = ['sessions', 'builds'].filter((k) => b[k].slots > 0 || b[k].used > 0);
  const boxes = kinds.map((k) => { const outs = b[k].outside || [];
    return slotBoxes({ name: k, capacity: b[k].slots, jobs: slotsOf(b, k, state.running).filter((j) => j && (j.queue === k || (k === 'sessions' && j.queue === 'plans'))), outside: outs, room: Math.max(0, b[k].slots - outs.length) }); }).join('');
  return `<div data-key="backend-${esc(b.name)}"${st.ghost ? ' class="opacity-50"' : ''}>
    <div title="${esc(b.name + ': ' + st.text)}" class="flex items-baseline justify-between gap-2 px-1 text-[11px]"><a href="#settings/backends" data-backend-open="${esc(b.name)}" class="text-slate-400 hover:text-slate-200 hover:underline"><span style="color:${BACKEND_TONE[st.tone] || '#94a3b8'}">●</span> ${esc(b.name)}</a><span class="tabular-nums text-slate-300">${kinds.map((k) => `${k} ${b[k].used}/${b[k].slots}`).join(' · ') || 'runs nothing'}</span></div>
    <div class="mt-0.5 grid grid-cols-2 gap-1.5">${boxes || '<span class="col-span-2 text-[11px] text-slate-600">no slot</span>'}</div></div>`;
}
const BACKEND_MAX = 8;   // the sliders' top, or the slots set where they are more (bosun backend allows 16)
let backendSel = null;   // the backend whose settings show; the first where none is chosen
let backendNote = '', removing = null, adding = false, addingWord = false, sliding = false, backendGen = 0;
const reachEdit = {};    // a backend whose Reached by was turned to SSH, before its host is given
const wordChip = (w, more = '') => `<span class="rounded border border-slate-700 px-1.5 py-0.5 text-[11px] text-slate-300">${esc(w)}${more}</span>`;
// The long-running jobs that run on a backend, outside its slots (#143).
const longOn = (b) => ((state && state.long) || []).filter((j) => j.running && j.backend === b.name);
function backendCard(b, chosen) {
  const st = backendState(b, at), wb = wbLine(b);
  const boxes = (k) => `<div class="mt-1 flex gap-1">${slotsOf(b, k, state.running).map((j) =>
    `<span title="${esc(!j ? 'free' : j.queue === k ? `${ID[k]}${j.id} ${j.label}` : `outside · ${j.label}`)}" class="inline-block h-1.5 w-4 rounded-sm" style="background:${!j ? '#334155' : j.queue === k ? QUEUE[k] : OUTSIDE}"></span>`).join('')}</div>`;
  const tag = (t, cls) => `<span class="rounded-full border px-2 py-px text-[10px] ${cls}">${t}</span>`;
  return `<div role="button" tabindex="0" data-backend="${esc(b.name)}" data-key="backend-${esc(b.name)}" aria-pressed="${chosen}" class="cursor-pointer rounded-lg border bg-slate-900 p-3 ${chosen ? 'border-sky-400 ring-1 ring-sky-400' : 'border-slate-800 hover:border-slate-600'}${st.ghost ? ' opacity-50' : ''}">
    <div class="flex flex-wrap items-center justify-between gap-2"><span class="flex items-center gap-2"><span class="font-semibold text-slate-100">${esc(b.name)}</span>${b.local ? tag('Bosun runs here', 'border-sky-700 text-sky-300') : ''}${b.available === 'reachable' ? tag('when reachable', 'border-slate-700 text-slate-400') : ''}</span>
      <span class="text-[11px]" style="color:${BACKEND_TONE[st.tone] || '#94a3b8'}">● ${esc(st.text)}${badge(b.warning, true)}</span></div>
    <div class="mt-1 truncate font-mono text-[11px] text-slate-500">${esc(b.reached_by)}${wb.version ? ' · wb ' + esc(wb.version) : ''}</div>
    <div class="mt-2 flex gap-6 text-[11px] text-slate-400"><div>sessions <span class="font-semibold text-slate-100">${b.sessions.used}/${b.sessions.slots}</span>${boxes('sessions')}</div>
      <div>${b.builds.slots ? `builds <span class="font-semibold text-slate-100">${b.builds.used}/${b.builds.slots}</span> · ${b.build_memory_gb} GiB each${boxes('builds')}` : '<span>builds off</span>'}</div></div>
    ${b.has.found.length + b.has.added.length ? `<div class="mt-2 flex flex-wrap gap-1">${b.has.found.concat(b.has.added).map((w) => wordChip(w)).join('')}</div>` : ''}
    ${longOn(b).length ? `<div class="mt-2 text-[11px] text-slate-400">outside the slots: ${longOn(b).map((j) => `<span class="text-slate-200">${esc(j.label)} · ${esc(j.user)}</span> ${memText(j.rss)}`).join(', ')}</div>` : ''}</div>`;
}
// The chosen backend's settings, a row each, as the mock-up of 2026-12-13; read-only where no token is set.
function backendSettings(b) {
  const ro = state && state.stop ? '' : 'disabled', g = backendGen, n = esc(b.name);
  const row = (key, label, control) => `<div data-key="row-${key}" class="flex items-center gap-4 border-b border-slate-800 py-2.5 max-md:flex-col max-md:items-start max-md:gap-1.5"><span class="w-36 shrink-0 text-slate-400">${label}</span><div class="min-w-0 flex-1">${control}</div></div>`;
  const field = 'rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none disabled:opacity-60';
  const toggle = (k, label) => { const on = b[k].slots > 0; return `<label data-key="runs-${k}-${on}-${g}" class="mr-5 inline-flex cursor-pointer items-center gap-2"><input type="checkbox" data-backend-runs="${k}" ${on ? 'checked' : ''} ${ro} class="peer sr-only"><span class="relative h-5 w-9 rounded-full bg-slate-700 transition-colors peer-checked:bg-sky-500 peer-disabled:opacity-60 after:absolute after:top-0.5 after:left-0.5 after:h-4 after:w-4 after:rounded-full after:bg-white after:transition-transform peer-checked:after:translate-x-4"></span><span class="text-slate-200">${label}</span></label>`; };
  // this machine's slots may be what fits (#189): a switch beside the slider, which then shows the count that fits
  const fits = (k) => b.local && (b.what_fits || []).includes(k);
  const slider = (k, more) => { const v = (k === 'plans' ? b.plans : b[k]).slots, f = fits(k);
    return `<div data-key="slots-${k}-${v}-${f}-${g}" class="flex flex-wrap items-center gap-3"><input type="range" min="0" max="${Math.max(BACKEND_MAX, v)}" step="1" value="${v}" data-backend-slots="${k}" aria-label="${{ sessions: 'Session', builds: 'Build', plans: 'Plan' }[k]} slots" ${f ? 'disabled' : ro} class="w-56 accent-sky-500 disabled:opacity-60 max-md:w-40"><span data-slots-count class="w-5 font-semibold tabular-nums text-slate-100">${v}</span>${b.local ? switchHtml(`data-backend-fit="${k}" aria-label="What fits, ${k}"`, f, !!ro, 'What fits') : ''}<span class="text-[11px] text-slate-500">${more}</span></div>`; };
  // a number of its own (#189): what it keeps back, a warning's threshold
  const host = b.local ? { memory_gb: ((state.resources || []).find((r) => r.name === 'memory') || {}).capacity, cores: state.cpus } : { memory_gb: null, cores: b.check && b.check.cores };
  const own = { reserve_memory_gb: b.reserve.memory_gb, reserve_cores: b.reserve.cores, warn_load_pct: b.warn.load_pct, warn_available_pct: b.warn.available_pct, warn_swapin_per_s: b.warn.swapin_per_s };
  const num = (k, label, unit) => { const v = own[k], r = settingRange(k, v, host);
    return `<div data-key="num-${k}-${v}-${g}" class="flex flex-wrap items-center gap-3 py-0.5"><span class="w-44 shrink-0 text-[11px] text-slate-400">${label}</span><input type="range" min="${r.min}" max="${r.max}" step="${r.step}" value="${v}" data-backend-num="${k}" aria-label="${label}" ${ro} class="w-48 accent-sky-500 disabled:opacity-60 max-md:w-40"><span data-slots-count class="w-10 font-semibold tabular-nums text-slate-100">${v}</span><span class="text-[11px] text-slate-500">${unit}</span></div>`; };
  const ssh = !b.local || reachEdit[b.name];
  const radio = (v, label) => `<label class="mr-5 inline-flex cursor-pointer items-center gap-2"><input type="radio" name="available-${n}" value="${v}" data-backend-available ${b.available === v ? 'checked' : ''} ${ro} class="accent-sky-500"><span class="text-slate-200">${label}</span></label>`;
  const wb = wbLine(b);
  const act = (a, label, cls = 'border-slate-700 text-slate-200 hover:bg-slate-800') => `<button type="button" data-backend-act="${a}" ${ro} class="rounded border px-3 py-1.5 ${cls} disabled:opacity-60">${label}</button>`;
  const buttons = removing === b.name
    ? `<span class="text-slate-300">Remove ${n}? Its sessions and builds are sent elsewhere; it is refused while a job runs there.</span>
      <button type="button" data-backend-remove-go ${ro} class="rounded border border-rose-700 px-3 py-1.5 text-rose-300 hover:bg-rose-950">Remove</button>
      <button type="button" data-backend-remove-no class="rounded border border-slate-700 px-3 py-1.5 text-slate-200 hover:bg-slate-800">Keep it</button>`
    : act('check', 'Check now') + (b.drain ? act('undrain', 'Undrain') : act('drain', 'Drain')) + act('remove', 'Remove', 'border-rose-800 text-rose-300 hover:bg-rose-950');
  return `<h2 data-key="chosen-${n}" class="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-500">${n}</h2>
    ${row('name', 'Name', `<input value="${n}" readonly aria-label="Name" title="A backend is not renamed: remove it and add it again" class="w-64 ${field} text-slate-400">`)}
    ${row('reach', 'Reached by', `<div data-key="reach-${esc(b.host || 'local')}-${ssh}-${g}" class="flex flex-wrap items-center gap-2"><select data-backend-reach ${ro} class="${field}"><option value="local"${ssh ? '' : ' selected'}>this machine</option><option value="ssh"${ssh ? ' selected' : ''}>SSH to a host</option></select>${ssh ? `<input data-backend-host value="${esc(b.host || '')}" placeholder="user@host" autocomplete="off" ${ro} class="w-56 font-mono ${field}">` : ''}</div>
      <p class="mt-1 text-[11px] text-slate-500">This machine, where Bosun runs, or a host Bosun reaches over SSH (user@host), with a key and no password.</p>`)}
    ${row('runs', 'Runs', toggle('sessions', 'Sessions') + toggle('builds', 'Builds'))}
    ${row('sessions', 'Session slots', slider('sessions', `of up to ${Math.max(BACKEND_MAX, b.sessions.slots)}`))}
    ${row('builds', 'Build slots', slider('builds', `memory ${b.build_memory_gb} GiB each`))}
    ${b.local && b.plans ? row('plans', 'Plan slots', slider('plans', 'the plans queue is this machine\'s') + '<p class="mt-1 text-[11px] text-slate-500">What fits: a slot more to each queue in turn while every slot\'s need fits in this machine less what it keeps back.</p>') : ''}
    ${row('reserve', 'Kept back', num('reserve_memory_gb', 'memory', 'GiB') + num('reserve_cores', 'cores', 'cores') + `<p class="mt-1 text-[11px] text-slate-500">${b.local ? 'What this machine keeps for itself, taken from it before the slots are fitted.' : 'What it keeps for itself. Bosun fits the slots of this machine alone: over SSH they are set by hand.'}</p>`)}
    ${row('warnings', 'Warnings', num('warn_load_pct', 'the 5-minute load', '% of the cores') + num('warn_available_pct', 'memory available under', '% (red under 5)') + num('warn_swapin_per_s', 'pages swapped in over', 'a second, two samples') + `<p class="mt-1 text-[11px] text-slate-500">${b.local ? 'A yellow "!" on the resources over its threshold; it only shows.' : 'Its load is read at each check, every 10 minutes, and warns on its card; its memory is not read over SSH yet.'}${b.warning ? ' ' + esc(b.warning.text) : ''}</p>`)}
    ${row('available', 'Available', `<div data-key="available-${b.available}-${g}">${radio('always', 'Always')}${radio('reachable', 'When reachable')}</div>
      <p class="mt-1 text-[11px] text-slate-500">When reachable: asleep or away, it is skipped with no error.</p>`)}
    ${row('has', 'Has', `<div class="flex flex-wrap items-center gap-1">${b.has.found.map((w) => wordChip(w)).join('')}${b.has.added.map((w) => wordChip(w, ro ? '' : ` <button type="button" data-backend-has-remove="${esc(w)}" aria-label="Remove ${esc(w)}" title="Remove ${esc(w)}" class="ml-0.5 text-slate-500 hover:text-rose-300">×</button>`)).join('')}${ro ? ''
      : addingWord ? `<input id="backend-has-word" data-backend-has-word placeholder="a word" autocomplete="off" class="w-32 text-[11px] ${field}">` : '<button type="button" data-backend-has-add class="rounded border border-dashed border-slate-700 px-1.5 py-0.5 text-[11px] text-slate-500 hover:text-slate-300">+ add</button>'}</div>
      <p class="mt-1 text-[11px] text-slate-500">What a job may need. Found by Bosun's check of the backend; you may add your own words.</p>`)}
    ${row('checkouts', 'Checkouts', `<input data-backend-checkouts value="${esc(b.checkouts || '')}" placeholder="${esc(b.local ? 'BOSUN_CHECKOUT: ' + b.checkout : '/var/tmp')}" autocomplete="off" ${ro} class="w-64 font-mono ${field}">
      <p class="mt-1 text-[11px] text-slate-500">Its checkout of the repository is <code>${esc(b.checkout)}</code>.</p>`)}
    ${row('wb', 'wb', `<span class="font-mono text-slate-200">${esc(wb.version)}</span>${wb.version ? ' · ' : ''}<span class="${wb.ok ? 'text-emerald-400' : 'text-rose-300'}">${esc(wb.text)}</span>`)}
    <div data-key="buttons-${removing === b.name}" class="mt-4 flex flex-wrap items-center gap-2">${buttons}</div>
    <p data-key="drain-note" class="mt-4 rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-[11px] text-slate-400"><b class="text-slate-200">Drain</b> lets what runs finish and sends no new job here. The queue never moves a running session; a job pinned to a backend waits for it.</p>`;
}
function renderBackends() {
  const el = $('settings-backends');
  if (!el || !state || sliding) return;   // a slider held: patched when it is let go
  const bs = state.backends || [], sel = bs.find((b) => b.name === backendSel) || bs[0];
  const field = 'rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none';
  const here = (bs.find((b) => b.local) || {}).name;
  const token = !state.stop ? `<p data-key="read-only" class="mb-3 rounded border border-slate-800 bg-slate-900 px-3 py-2 text-[11px] text-slate-400">Read-only: there is no <code>BOSUN_WEB_TOKEN</code> in <code>~/.config/bosun/web.env</code>. Set one there to change the backends from this page.</p>`
    : trusted() ? '' : `<label data-key="token" class="mb-3 flex flex-wrap items-center gap-3"><span class="text-slate-400">Token</span><input id="token" type="password" autocomplete="off" placeholder="BOSUN_WEB_TOKEN of web.env" class="w-64 ${field}"><span class="text-[11px] text-slate-500">asked once, kept in this browser</span></label>`;
  const add = !state.stop ? '' : adding
    ? `<div data-key="adding" class="space-y-2 rounded-lg border border-dashed border-slate-700 p-3"><div class="flex flex-wrap gap-2"><input id="backend-add-name" placeholder="name, as laptop" autocomplete="off" class="w-36 ${field}"><input id="backend-add-host" placeholder="user@host" autocomplete="off" class="w-48 font-mono ${field}"></div>
      <div class="flex gap-2"><button type="button" data-backend-add-go class="rounded bg-sky-700 px-3 py-1 text-slate-100 hover:bg-sky-600">Add</button><button type="button" data-backend-add-no class="rounded border border-slate-700 px-3 py-1 text-slate-200 hover:bg-slate-800">Cancel</button></div>
      <p class="text-[11px] text-slate-500">It starts with 1 session slot and no builds, available when reachable, and is checked at once.</p></div>`
    : '<button type="button" data-key="add" data-backend-add class="w-full rounded-lg border border-dashed border-slate-700 py-2.5 text-slate-400 hover:border-slate-500 hover:text-slate-200">+ Add a backend</button>';
  morph(el, `<div data-key="backends-grid" class="grid grid-cols-[minmax(0,28rem)_minmax(0,1fr)] gap-6 max-md:grid-cols-1">
    <section data-key="cards" class="space-y-3 md:border-r md:border-slate-800 md:pr-6">
      <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-500">Backends</h2>
      <p class="text-[11px] text-slate-400">Where sessions and builds run. Bosun runs on ${here ? `<b class="text-slate-200">${esc(here)}</b>` : 'this machine'} and reaches the others by SSH. A job goes to the first backend with a free slot of its kind that has what it needs.</p>
      ${bs.map((b) => backendCard(b, b === sel)).join('')}${add}</section>
    <section data-key="chosen">${token}${sel ? backendSettings(sel) : ''}
      <p id="backend-note" data-key="note" class="mt-3 text-[11px] text-slate-300">${esc(backendNote)}</p></section></div>`);
}
// Run bosun backend <act> on the server with the token; done() where it was done. A refusal is said under the settings,
// and the controls go back to what the state holds.
async function backendAct(act, body, done) {
  const t = $('token') ? $('token').value.trim() : storedToken();
  if (!t && !owner) { backendNote = 'The token is needed to change the backends.'; backendGen++; renderBackends(); return; }
  backendNote = act === 'check' ? `Checking ${body.name}…` : 'Saving…';
  renderBackends();
  const r = await ask('POST', '/api/backend/' + act, t, body);
  if (r.ok) {
    keepToken(t);
    backendNote = r.a.message || 'Done.';
    if (done) done();
  } else {
    backendNote = 'Not done: ' + r.error;
    backendGen++;
    if (r.status === 401) forgetToken();
  }
  renderBackends();
}
const chosenBackend = () => { const bs = (state && state.backends) || []; return bs.find((b) => b.name === backendSel) || bs[0]; };
const setBackend = (b, set) => backendAct('set', { name: b.name, set });
document.addEventListener('click', (e) => {
  const open = e.target.closest('[data-backend-open]');
  if (open) { backendSel = open.dataset.backendOpen; removing = null; return; }   // its link goes on to Settings → Backends
  if (!e.target.closest('#settings-backends')) return;
  const b = chosenBackend();
  const card = e.target.closest('[data-backend]');
  if (card) { backendSel = card.dataset.backend; removing = null; addingWord = false; backendNote = ''; renderBackends(); return; }
  if (e.target.closest('[data-backend-add]')) { adding = true; renderBackends(); if ($('backend-add-name')) $('backend-add-name').focus(); return; }
  if (e.target.closest('[data-backend-add-no]')) { adding = false; renderBackends(); return; }
  if (e.target.closest('[data-backend-add-go]')) {
    const name = $('backend-add-name').value.trim(), host = $('backend-add-host').value.trim();
    backendAct('add', { name, host }, () => { adding = false; backendSel = name; });
    return;
  }
  if (!b) return;
  const a = e.target.closest('[data-backend-act]');
  if (a) {
    const w = a.dataset.backendAct;
    if (w === 'remove') { removing = b.name; renderBackends(); }
    else if (w === 'undrain') setBackend(b, { drain: 0 });
    else backendAct(w, { name: b.name });
    return;
  }
  if (e.target.closest('[data-backend-remove-no]')) { removing = null; renderBackends(); return; }
  if (e.target.closest('[data-backend-remove-go]')) { removing = null; backendAct('remove', { name: b.name }, () => { backendSel = null; }); return; }
  if (e.target.closest('[data-backend-has-add]')) { addingWord = true; renderBackends(); if ($('backend-has-word')) $('backend-has-word').focus(); return; }
  const rm = e.target.closest('[data-backend-has-remove]');
  if (rm) setBackend(b, { has: hasAfter(b.has.added, null, rm.dataset.backendHasRemove) });
});
document.addEventListener('keydown', (e) => {
  const card = (e.key === 'Enter' || e.key === ' ') && e.target.closest && e.target.closest('#settings-backends [data-backend]');
  if (card) { e.preventDefault(); card.click(); }
});
document.addEventListener('input', (e) => {
  const s = e.target.closest && e.target.closest('[data-backend-slots],[data-backend-num]');
  if (s) { const c = s.parentElement.querySelector('[data-slots-count]'); if (c) c.textContent = s.value; }
});
document.addEventListener('pointerdown', (e) => { if (e.target.closest && e.target.closest('[data-backend-slots],[data-backend-num]')) sliding = true; });
window.addEventListener('pointerup', () => { if (sliding) { sliding = false; renderBackends(); } });
document.addEventListener('change', (e) => {
  const el = e.target;
  if (!el.closest || !el.closest('#settings-backends')) return;
  const b = chosenBackend();
  if (!b) return;
  if (el.matches('[data-backend-runs]')) setBackend(b, { [el.dataset.backendRuns]: el.checked ? 1 : 0 });
  else if (el.matches('[data-backend-slots]')) { sliding = false; setBackend(b, { [el.dataset.backendSlots]: +el.value }); }
  else if (el.matches('[data-backend-fit]')) { const k = el.dataset.backendFit; setBackend(b, { [k]: el.checked ? '' : (k === 'plans' ? b.plans : b[k]).slots }); }
  else if (el.matches('[data-backend-num]')) { sliding = false; setBackend(b, { [el.dataset.backendNum]: +el.value }); }
  else if (el.matches('[data-backend-available]')) setBackend(b, { available: el.value });
  else if (el.matches('[data-backend-reach]')) {
    if (el.value === 'local') { delete reachEdit[b.name]; setBackend(b, { host: 'local' }); }
    else { reachEdit[b.name] = true; renderBackends(); }
  } else if (el.matches('[data-backend-host]')) { if (el.value.trim()) setBackend(b, { host: el.value.trim() }); }
  else if (el.matches('[data-backend-checkouts]')) { if (el.value.trim()) setBackend(b, { checkouts: el.value.trim() }); }
  else if (el.matches('[data-backend-has-word]')) {
    addingWord = false;
    if (el.value.trim()) setBackend(b, { has: hasAfter(b.has.added, el.value, null) }); else renderBackends();
  }
});

// ---- the trackers (#132): Settings → Trackers, a card per tracker and the chosen one's settings, as Backends. Each
// change runs `bosun tracker …` on the server with the token (POST /api/tracker/<act>); its brief is read and saved
// there (/api/tracker/brief). Connect with GitHub is the Add: gh's device flow on the server (web/github.py), the code
// and its link shown here, then the repositories the account sees, to pick the tracker's and where its work is built.
// Bosun runs gh, and gh keeps the token in its own store: the page never sees one. ----
// GitHub's mark (primer/octicons' mark-github-24), unmodified, in its white form: the page has one theme, dark.
const GITHUB_MARK = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="16" height="16" class="h-4 w-4 shrink-0" aria-hidden="true"><path fill="#ffffff" d="M10.226 17.284c-2.965-.36-5.054-2.493-5.054-5.256 0-1.123.404-2.336 1.078-3.144-.292-.741-.247-2.314.09-2.965.898-.112 2.111.36 2.83 1.01.853-.269 1.752-.404 2.853-.404 1.1 0 1.999.135 2.807.382.696-.629 1.932-1.1 2.83-.988.315.606.36 2.179.067 2.942.72.854 1.101 2 1.101 3.167 0 2.763-2.089 4.852-5.098 5.234.763.494 1.28 1.572 1.28 2.807v2.336c0 .674.561 1.056 1.235.786 4.066-1.55 7.255-5.615 7.255-10.646C23.5 6.188 18.334 1 11.978 1 5.62 1 .5 6.188.5 12.545c0 4.986 3.167 9.12 7.435 10.669.606.225 1.19-.18 1.19-.786V20.63a2.9 2.9 0 0 1-1.078.224c-1.483 0-2.359-.808-2.987-2.313-.247-.607-.517-.966-1.034-1.033-.27-.023-.359-.135-.359-.27 0-.27.45-.471.898-.471.652 0 1.213.404 1.797 1.235.45.651.921.943 1.483.943.561 0 .92-.202 1.437-.719.382-.381.674-.718.944-.943"/></svg>';
let trackersData = null, trackersNote = '', trackerSel = null, trackerRemoving = null, trackerGen = 0;
let ghData = null;         // the accounts gh holds, their scopes and the active one (/api/github/accounts)
let briefOf = null, briefDraft = null, briefNote = '', briefGen = 0;   // the chosen tracker's brief, and its text as edited
let connecting = null;     // Connect with GitHub: { s (the flow's status), for (a tracker, or null for a new one), repos, tracker, builtIn, filter, name, note }
let connectTimer = 0, disconnecting = null;
// The account of a tracker, as gh holds it: connected (null where gh's accounts are not known), gh's active one, its
// scopes.
function accountOf(t, gh) {
  const a = gh && (gh.accounts || []).find((x) => x.login === t.account);
  return { login: t.account, connected: gh ? !!a : null, active: !!(a && a.active), scopes: a ? a.scopes : [] };
}
// What the panel of Connect with GitHub says of the flow's status: its words, whether gh still runs, whether the
// code shows, whether it is done, and its tone.
function connectText(s) {
  const st = (s && s.state) || 'idle';
  const out = (text, more) => ({ text, busy: false, code: false, done: false, tone: '', ...more });
  if (st === 'starting') return out('Starting gh…', { busy: true });
  if (st === 'waiting') return out('Open the link, sign in, enter the code and approve.', { busy: true, code: true });
  if (st === 'finishing') return out('Approved: reading the account…', { busy: true });
  if (st === 'done') return out(`Connected ${s.account}. gh's active account, which the live sessions use, is ${s.active || 'none'}.` + (s.error ? ' ' + s.error + '.' : ''), { done: true, tone: s.error ? 'bad' : 'good' });
  if (st === 'failed' || st === 'timed out') return out(`Not connected: ${s.error || st}.`, { tone: 'bad' });
  if (st === 'cancelled') return out('Cancelled: gh was ended.');
  return out('');
}
// The repositories its work is built in, one picked or unpicked.
function builtInAfter(list, repo, on) {
  if (!on) return list.filter((r) => r !== repo);
  return list.includes(repo) ? list.slice() : list.concat([repo]);
}
// The add of a tracker from the repositories picked: where its work is built (the tracker's own where none is
// picked), and the account connected.
function addBody(account, tracker, builtIn) {
  return { repo: tracker, set: { builds_in: (builtIn.length ? builtIn : [tracker]).join(','), account } };
}
async function loadTrackers() {
  try {
    const [t, g] = await Promise.all([fetch('/api/trackers').then((r) => r.json()), fetch('/api/github/accounts').then((r) => r.json())]);
    trackersData = t; ghData = g;
  } catch (e) { trackersNote = 'The trackers could not be read.'; }
  renderTrackers();
  const sel = chosenTracker();
  if (sel && (!briefOf || briefOf.name !== sel.name)) loadBrief(sel.name);
}
async function loadBrief(name) {
  try { const r = await fetch('/api/tracker/brief?name=' + encodeURIComponent(name)); briefOf = r.ok ? await r.json() : null; } catch (e) { briefOf = null; }
  briefGen++;
  renderTrackers();
}
const chosenTracker = () => { const ts = (trackersData && trackersData.trackers) || []; return ts.find((t) => t.name === trackerSel) || ts[0]; };
const trackerToken = () => ($('token') ? $('token').value.trim() : storedToken());
// A switch of the chosen tracker's settings, as Backends' toggles.
function trackerToggle(t, k, label, ro) {
  return `<label data-key="t-${k}-${t[k]}-${trackerGen}" class="mr-5 inline-flex cursor-pointer items-center gap-2"><input type="checkbox" data-tracker-set="${k}" ${t[k] ? 'checked' : ''} ${ro} class="peer sr-only"><span class="relative h-5 w-9 rounded-full bg-slate-700 transition-colors peer-checked:bg-sky-500 peer-disabled:opacity-60 after:absolute after:top-0.5 after:left-0.5 after:h-4 after:w-4 after:rounded-full after:bg-white after:transition-transform peer-checked:after:translate-x-4"></span><span class="text-slate-200">${label}</span></label>`;
}
function trackerCard(t, chosen) {
  const a = accountOf(t, ghData);
  const acc = a.connected === false ? `<span class="text-rose-300">${esc(a.login)} · not connected</span>`
    : `<span class="text-slate-300">${esc(a.login)}</span>${a.connected ? ' <span class="text-emerald-400">connected</span>' : ''}`;
  const queues = ['issues', 'reviews'].filter((k) => t[k]).join(' and ') || 'nothing';
  return `<div role="button" tabindex="0" data-tracker="${esc(t.name)}" data-key="tracker-${esc(t.name)}" aria-pressed="${chosen}" class="cursor-pointer rounded-lg border bg-slate-900 p-3 ${chosen ? 'border-sky-400 ring-1 ring-sky-400' : 'border-slate-800 hover:border-slate-600'}">
    <div class="flex flex-wrap items-center justify-between gap-2"><span class="font-semibold text-slate-100">${esc(t.name)}</span><span class="flex items-center gap-1.5 text-[11px] text-slate-300">${GITHUB_MARK}GitHub</span></div>
    <div class="mt-1 truncate font-mono text-[11px] text-slate-400">${esc(t.tracker)}${t.builds_in.join(',') !== t.tracker ? ' → ' + esc(t.builds_in.join(', ')) : ''}</div>
    <div class="mt-1 text-[11px] text-slate-500">${acc} · queues ${queues}${t.command ? '' : ' · <span class="text-rose-300">no command: nothing is queued</span>'}</div></div>`;
}
// The chosen tracker's settings, a row each, a key of web/trackers.py each; read-only where no token is set.
function trackerSettings(t) {
  const ro = trackersData.writable ? '' : 'disabled', g = trackerGen, n = esc(t.name);
  const row = (key, label, control) => `<div data-key="trow-${key}" class="flex items-center gap-4 border-b border-slate-800 py-2.5 max-md:flex-col max-md:items-start max-md:gap-1.5"><span class="w-36 shrink-0 text-slate-400">${label}</span><div class="min-w-0 flex-1">${control}</div></div>`;
  const field = 'rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none disabled:opacity-60';
  const text = (k, v, ph, w = 'w-64') => `<input data-tracker-set="${k}" data-key="t-${k}-${esc(v)}-${g}" value="${esc(v)}" placeholder="${esc(ph)}" autocomplete="off" ${ro} class="${w} font-mono ${field}">`;
  const a = accountOf(t, ghData);
  const act = (attr, label, cls = 'border-slate-700 text-slate-200 hover:bg-slate-800') => `<button type="button" ${attr} ${ro} class="rounded border px-3 py-1.5 ${cls} disabled:opacity-60">${label}</button>`;
  const account = disconnecting === a.login
    ? `<span class="text-slate-300">Disconnect ${esc(a.login)}? gh forgets its token on this machine. The tracker stays, not connected${a.active ? `; ${esc(a.login)} is gh's active account, and gh makes another active where one remains` : ''}.</span>
      <span class="mt-1 flex gap-2">${act('data-gh-disconnect-go', 'Disconnect', 'border-rose-700 text-rose-300 hover:bg-rose-950')}${act('data-gh-disconnect-no', 'Keep it')}</span>`
    : `<span class="font-mono text-slate-200">${esc(a.login)}</span> ${a.connected ? `<span class="text-emerald-400">connected</span>${a.active ? ' · gh\'s active account' : ''}
      <span class="block text-[11px] text-slate-500">scopes: ${esc(a.scopes.join(', ') || 'none')}</span>` : a.connected === false ? '<span class="text-rose-300">not connected</span>' : ''}
      <span class="mt-1 flex flex-wrap gap-2">${a.connected ? act(`data-gh-disconnect="${esc(a.login)}"`, 'Disconnect') : ''}${a.connected === false && !connecting ? act(`data-connect-for="${n}"`, `${GITHUB_MARK}<span class="ml-1.5">Connect with GitHub</span>`, 'inline-flex items-center border-slate-600 bg-slate-950 text-slate-100 hover:bg-slate-800') : ''}</span>`;
  const active = ghData ? `<p class="mt-1 text-[11px] text-slate-500">gh's active account, which the live sessions use: <b class="text-slate-300">${esc(ghData.active || 'none')}</b>.</p>` : '';
  const buttons = trackerRemoving === t.name
    ? `<span class="text-slate-300">Remove ${n}? Nothing is queued from it after; it is refused while a session of it is queued or running. Its brief stays.</span>
      ${act('data-tracker-remove-go', 'Remove', 'border-rose-700 text-rose-300 hover:bg-rose-950')}${act('data-tracker-remove-no', 'Keep it')}`
    : act('data-tracker-remove', 'Remove', 'border-rose-800 text-rose-300 hover:bg-rose-950');
  return `<h2 data-key="tchosen-${n}" class="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-500">${n}</h2>
    ${row('name', 'Name', `<input value="${n}" readonly aria-label="Name" title="A tracker is not renamed: remove it and add it again" class="w-64 ${field} text-slate-400">`)}
    ${row('kind', 'Kind', `<span class="inline-flex items-center gap-1.5 text-slate-200">${GITHUB_MARK}GitHub</span> <span class="font-mono text-slate-300">${esc(t.tracker)}</span>`)}
    ${row('queues', 'Queues', trackerToggle(t, 'issues', `Issues assigned to ${esc(t.bot)}`, ro) + trackerToggle(t, 'reviews', `Reviews requested from ${esc(t.bot)}`, ro))}
    ${row('bot', 'Bot', text('bot', t.bot, 'the bot\'s account', 'w-48') + '<p class="mt-1 text-[11px] text-slate-500">The account issues are assigned to and reviews requested from.</p>')}
    ${row('account', 'Account', `<div data-key="account-${esc(a.login)}-${a.connected}-${disconnecting === a.login}">${account}</div>${active}`)}
    ${row('builds_in', 'Built in', text('builds_in', t.builds_in.join(','), 'owner/name,…') + '<p class="mt-1 text-[11px] text-slate-500">The repositories its work is built in, between commas.</p>')}
    ${row('needs', 'Needs', text('needs', t.needs, 'podman,…', 'w-48') + '<p class="mt-1 text-[11px] text-slate-500">Where its sessions may run: words of the backends\' Has.</p>')}
    ${row('label', 'Label', text('label', t.label, t.name, 'w-48') + `<p class="mt-1 text-[11px] text-slate-500">Its sessions are ${esc(t.label)}-&lt;n&gt;.</p>`)}
    ${row('command', 'Command', text('command', t.command, 'your-agent {brief}', 'w-full') + `<p class="mt-1 text-[11px] text-slate-500">The command its sessions run, a line of sh: <code>{brief}</code> is the path of the brief written for the issue, <code>{n}</code> its number, <code>{repo}</code> ${esc(t.tracker)}. Bosun gives none${t.command ? '' : ': until one is set, nothing is queued from this tracker'}.</p>`)}
    <div data-key="tbuttons-${trackerRemoving === t.name}" class="mt-4 flex flex-wrap items-center gap-2">${buttons}</div>`;
}
// The chosen tracker's brief, in an editor: the text a queued issue's session gets.
function briefEditor(t) {
  const b = briefOf && briefOf.name === t.name ? briefOf : null, n = esc(t.name);
  const head = '<h3 class="mb-1 mt-6 text-xs font-semibold uppercase tracking-wider text-slate-500">Brief</h3>';
  if (!b) return `<div data-key="brief-wait-${n}">${head}<p class="text-[11px] text-slate-500">Reading its brief…</p></div>`;
  if (!b.here) return `<div data-key="brief-far-${n}">${head}<p class="text-[11px] text-slate-400">Its brief, <code>${esc(b.path)}</code>, is not in the config folder: it is changed there, not here.</p></div>`;
  const ro = trackersData.writable ? '' : 'readonly';
  const v = briefDraft && briefDraft.name === t.name ? briefDraft.text : b.text;
  return `<div data-key="brief-${n}">${head}
    <p class="mb-2 text-[11px] text-slate-500">The text a queued issue's session gets: <code>{n}</code> is the issue's number and <code>{repo}</code> the tracker's repository, ${esc(t.tracker)}. In <code>${esc(b.path)}</code>${b.there ? '' : ': not there yet, and nothing is queued from this tracker until it is. Saving creates it'}.</p>
    <textarea data-brief data-key="brief-text-${n}-${briefGen}" rows="12" spellcheck="false" aria-label="The brief of ${n}" ${ro} class="w-full rounded border border-slate-700 bg-slate-950 p-2 font-mono text-xs text-slate-200 focus:border-slate-500 focus:outline-none">${esc(v)}</textarea>
    <div class="mt-2 flex flex-wrap items-center gap-3">${ro ? '' : '<button type="button" data-brief-save class="rounded bg-sky-700 px-3 py-1 text-slate-100 hover:bg-sky-600">Save the brief</button>'}<span class="text-[11px] text-slate-400">${esc(briefNote)}</span></div>
    <p class="mt-1 text-[11px] text-slate-500">The text before is kept beside it, dated.</p></div>`;
}
// Connect with GitHub: the code and its link while gh waits; then the repositories the account sees, to pick.
function connectPanel(c) {
  const s = c.s, x = connectText(s), field = 'rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none';
  const tone = x.tone === 'bad' ? 'text-rose-300' : x.tone === 'good' ? 'text-emerald-300' : 'text-slate-300';
  const who = c.for ? (chosenTracker() || {}).account : (trackersData && trackersData.bot) || 'the bot';
  let body = `<p class="${tone}">${esc(x.text)}</p>`;
  if (x.code) {
    body += `<div class="mt-2 flex flex-wrap items-center gap-3"><code class="select-all font-mono text-2xl tracking-[0.3em] text-slate-100">${esc(s.code)}</code><button type="button" data-connect-copy class="rounded border border-slate-700 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-800">Copy</button></div>
      <p class="mt-2"><a href="${esc(s.url)}" target="_blank" rel="noopener" class="text-sky-400 hover:underline">${esc(s.url)}</a></p>
      <p class="mt-2 text-[11px] text-slate-400">Sign in there as <b class="text-slate-200">${esc(who)}</b> (or the account the tracker is for), enter the code and approve. The code lasts 15 minutes. gh's active account stays as it is.</p>`;
  }
  if (x.done && !c.for) {
    if (!c.repos) body += `<p class="mt-2 text-[11px] text-slate-500">${esc(c.note || 'Reading the repositories it sees…')}</p>`;
    else {
      const q = (c.filter || '').toLowerCase(), shown = c.repos.filter((r) => r.toLowerCase().includes(q));
      body += `<p class="mt-3 text-[11px] text-slate-400">The repositories ${esc(s.account)} sees: pick the tracker (where issues are read) and where its work is built (the tracker's own where none is picked).</p>
        <input data-repo-filter value="${esc(c.filter || '')}" placeholder="filter" autocomplete="off" class="mt-2 w-56 ${field}">
        <div data-key="repos-${esc(s.account)}" class="mt-2 max-h-64 overflow-y-auto rounded border border-slate-800">${shown.map((r) => `<div data-key="repo-${esc(r)}" class="flex items-center gap-3 border-b border-slate-800 px-2 py-1 last:border-b-0">
          <label class="inline-flex items-center gap-1.5"><input type="radio" name="connect-tracker" data-repo-pick="${esc(r)}" ${c.tracker === r ? 'checked' : ''} class="accent-sky-500"><span class="text-[11px] text-slate-500">tracker</span></label>
          <label class="inline-flex items-center gap-1.5"><input type="checkbox" data-repo-built="${esc(r)}" ${c.builtIn.includes(r) ? 'checked' : ''} class="accent-sky-500"><span class="text-[11px] text-slate-500">built in</span></label>
          <span class="min-w-0 truncate font-mono text-slate-200">${esc(r)}</span></div>`).join('') || '<p class="px-2 py-1 text-[11px] text-slate-500">None.</p>'}</div>
        <div class="mt-2 flex flex-wrap items-center gap-2"><input data-connect-name value="${esc(c.name || '')}" placeholder="name (the repository's)" autocomplete="off" class="w-48 ${field}">
          <button type="button" data-connect-add ${c.tracker ? '' : 'disabled'} class="rounded bg-sky-700 px-3 py-1 text-slate-100 hover:bg-sky-600 disabled:opacity-50">Add the tracker</button></div>`;
    }
  }
  if (c.note && (c.repos || c.for)) body += `<p class="mt-2 text-[11px] text-slate-300">${esc(c.note)}</p>`;
  const end = x.busy ? '<button type="button" data-connect-cancel class="rounded border border-slate-700 px-3 py-1 text-slate-200 hover:bg-slate-800">Cancel</button>'
    : '<button type="button" data-connect-close class="rounded border border-slate-700 px-3 py-1 text-slate-200 hover:bg-slate-800">Close</button>';
  return `<div data-key="connecting" class="space-y-1 rounded-lg border border-slate-700 bg-slate-900 p-3">
    <div class="flex items-center gap-2 font-semibold text-slate-100">${GITHUB_MARK}Connect with GitHub${c.for ? ` <span class="font-normal text-slate-400">for ${esc(c.for)}</span>` : ''}</div>${body}<div class="mt-2">${end}</div></div>`;
}
function renderTrackers() {
  const el = $('settings-trackers');
  if (!el) return;
  const d = trackersData;
  if (!d) { morph(el, `<p data-key="loading" class="text-slate-500">${esc(trackersNote || 'Loading…')}</p>`); return; }
  const ts = d.trackers || [], sel = chosenTracker();
  const field = 'rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none';
  const token = !d.writable ? `<p data-key="read-only" class="mb-3 rounded border border-slate-800 bg-slate-900 px-3 py-2 text-[11px] text-slate-400">Read-only: there is no <code>BOSUN_WEB_TOKEN</code> in <code>~/.config/bosun/web.env</code>. Set one there to change the trackers from this page.</p>`
    : trusted() ? '' : `<label data-key="token" class="mb-3 flex flex-wrap items-center gap-3"><span class="text-slate-400">Token</span><input id="token" type="password" autocomplete="off" placeholder="BOSUN_WEB_TOKEN of web.env" class="w-64 ${field}"><span class="text-[11px] text-slate-500">asked once, kept in this browser</span></label>`;
  const add = !d.writable ? '' : connecting && !connecting.for ? connectPanel(connecting)
    : `<button type="button" data-key="connect" data-connect ${connecting ? 'disabled' : ''} class="flex w-full items-center justify-center gap-2 rounded-lg border border-slate-600 bg-slate-950 py-2.5 font-semibold text-slate-100 hover:border-slate-400 disabled:opacity-50">${GITHUB_MARK}Connect with GitHub</button>`;
  const left = (d.left_out || []).length ? `<div data-key="left-out" class="rounded-lg border border-amber-900/60 p-3 text-[11px] text-amber-300"><div class="mb-1 font-semibold">Left out of ${esc(d.path)}</div>${d.left_out.map((x) => `<div>${esc(x)}</div>`).join('')}</div>` : '';
  morph(el, `<div data-key="trackers-grid" class="grid grid-cols-[minmax(0,28rem)_minmax(0,1fr)] gap-6 max-md:grid-cols-1">
    <section data-key="cards" class="space-y-3 md:border-r md:border-slate-800 md:pr-6">
      <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-500">Trackers</h2>
      <p class="text-[11px] text-slate-400">Where work is queued from: an issue assigned to the bot, a review requested from it. Its work is built in one repository or more. In <code>${esc(d.path)}</code>.</p>
      ${ts.map((t) => trackerCard(t, t === sel)).join('') || '<p data-key="none" class="text-[11px] text-slate-500">No tracker: nothing is queued.</p>'}${left}${add}
      <p data-key="later" class="text-[11px] text-slate-600">GitLab, Jira: more later.</p></section>
    <section data-key="chosen">${token}${connecting && connecting.for ? connectPanel(connecting) : ''}${sel ? trackerSettings(sel) + briefEditor(sel) : ''}
      <p id="tracker-note" data-key="note" class="mt-3 text-[11px] text-slate-300">${esc(trackersNote)}</p></section></div>`);
}
// Run bosun tracker <act> on the server with the token; done() where it was done. A refusal is said under the
// settings, and the controls go back to what the file holds.
async function trackerAct(act, body, done) {
  const t = trackerToken();
  if (!t && !owner) { trackersNote = 'The token is needed to change the trackers.'; trackerGen++; renderTrackers(); return; }
  trackersNote = 'Saving…';
  renderTrackers();
  const r = await ask('POST', '/api/tracker/' + act, t, body);
  if (r.ok) {
    keepToken(t);
    trackersNote = r.a.message || 'Done.';
    if (done) done();
  } else {
    trackersNote = 'Not done: ' + r.error;
    if (r.status === 401) forgetToken();
  }
  trackerGen++;
  await loadTrackers();
}
// A call of Connect with GitHub's, with the token: { ok, status, a }, a.error why not; null where there is no token.
async function ghAsk(method, path, body) {
  const t = trackerToken();
  if (!t && !owner) { trackersNote = 'The token is needed to connect.'; renderTrackers(); return null; }
  const r = await ask(method, path, t, method === 'POST' ? body || {} : undefined);
  if (r.ok) keepToken(t);
  if (r.status === 401) forgetToken();
  return r.ok ? r : { ...r, a: { ...r.a, error: r.error } };
}
async function startConnect(forName) {
  if (!trackerToken() && !owner) { trackersNote = 'The token is needed to connect.'; renderTrackers(); return; }
  connecting = { s: { state: 'starting' }, for: forName || null, repos: null, tracker: '', builtIn: [], filter: '', name: '', note: '' };
  trackersNote = '';
  renderTrackers();
  const x = await ghAsk('POST', '/api/github/connect', {});
  connecting.s = x && x.ok ? x.a : { state: 'failed', error: (x && x.a.error) || 'the server did not answer' };
  renderTrackers();
  pollConnect();
}
function pollConnect() {
  clearTimeout(connectTimer);
  if (!connecting) return;
  if (!connectText(connecting.s).busy) { afterConnect(); return; }
  connectTimer = setTimeout(async () => {
    if (!connecting) return;
    const x = await ghAsk('GET', '/api/github/connect');
    if (x && x.ok && connecting) connecting.s = x.a;
    renderTrackers();
    pollConnect();
  }, 2000);
}
async function afterConnect() {
  const c = connecting;
  if (!c || c.s.state !== 'done') return;
  try { ghData = await (await fetch('/api/github/accounts')).json(); } catch (e) { /* as it was */ }
  if (c.for) {
    const t = ((trackersData && trackersData.trackers) || []).find((x) => x.name === c.for);
    if (t && t.account !== c.s.account) await trackerAct('set', { name: c.for, set: { account: c.s.account } });
    c.note = `${c.for}'s account is ${c.s.account}.`;
    renderTrackers();
    return;
  }
  const x = await ghAsk('POST', '/api/github/repos', { account: c.s.account });
  if (x && x.ok) c.repos = x.a.repos; else c.note = 'The repositories could not be read: ' + ((x && x.a.error) || 'the server did not answer');
  renderTrackers();
}
document.addEventListener('click', async (e) => {
  if (!e.target.closest('#settings-trackers')) return;
  const card = e.target.closest('[data-tracker]');
  if (card) { trackerSel = card.dataset.tracker; trackerRemoving = null; disconnecting = null; trackersNote = ''; briefNote = ''; briefDraft = null; renderTrackers(); loadBrief(trackerSel); return; }
  if (e.target.closest('[data-connect]')) { startConnect(null); return; }
  const cf = e.target.closest('[data-connect-for]');
  if (cf) { startConnect(cf.dataset.connectFor); return; }
  if (e.target.closest('[data-connect-cancel]')) { await ghAsk('POST', '/api/github/cancel', {}); return; }
  if (e.target.closest('[data-connect-close]')) { connecting = null; clearTimeout(connectTimer); renderTrackers(); return; }
  if (e.target.closest('[data-connect-copy]') && connecting && connecting.s.code) {
    try { await navigator.clipboard.writeText(connecting.s.code); } catch (err) { /* the code is selectable */ }
    return;
  }
  if (e.target.closest('[data-connect-add]') && connecting && connecting.tracker) {
    const c = connecting, body = addBody(c.s.account, c.tracker, c.builtIn);
    if (c.name) body.name = c.name;
    trackerAct('add', body, () => { trackerSel = c.name || c.tracker.split('/')[1].toLowerCase().replace(/[^a-z0-9-]/g, '-'); briefOf = null; connecting = null; });
    return;
  }
  const t = chosenTracker();
  if (!t) return;
  if (e.target.closest('[data-tracker-remove]')) { trackerRemoving = t.name; renderTrackers(); return; }
  if (e.target.closest('[data-tracker-remove-no]')) { trackerRemoving = null; renderTrackers(); return; }
  if (e.target.closest('[data-tracker-remove-go]')) { trackerRemoving = null; trackerAct('remove', { name: t.name }, () => { trackerSel = null; briefOf = null; }); return; }
  const dc = e.target.closest('[data-gh-disconnect]');
  if (dc) { disconnecting = dc.dataset.ghDisconnect; renderTrackers(); return; }
  if (e.target.closest('[data-gh-disconnect-no]')) { disconnecting = null; renderTrackers(); return; }
  if (e.target.closest('[data-gh-disconnect-go]')) {
    const login = disconnecting;
    disconnecting = null;
    trackersNote = `Disconnecting ${login}…`;
    renderTrackers();
    const x = await ghAsk('POST', '/api/github/disconnect', { account: login });
    if (x && x.ok) { ghData = { accounts: x.a.accounts, active: x.a.active }; trackersNote = `${login} is disconnected. gh's active account is ${x.a.active || 'none'}.`; }
    else trackersNote = 'Not disconnected: ' + ((x && x.a.error) || 'the server did not answer');
    renderTrackers();
    return;
  }
  if (e.target.closest('[data-brief-save]')) saveBrief(t);
});
async function saveBrief(t) {
  const el = document.querySelector('#settings-trackers [data-brief]'), tok = trackerToken();
  if (!el) return;
  if (!tok && !owner) { briefNote = 'The token is needed to save the brief.'; renderTrackers(); return; }
  briefNote = 'Saving…';
  renderTrackers();
  const r = await ask('POST', '/api/tracker/brief', tok, { name: t.name, text: el.value });
  if (r.ok) {
    keepToken(tok);
    briefNote = r.a.message || 'Saved.';
    briefDraft = null;
    await loadBrief(t.name);
    loadTrackers();
    return;
  }
  briefNote = 'Not saved: ' + r.error;
  if (r.status === 401) forgetToken();
  renderTrackers();
}
document.addEventListener('keydown', (e) => {
  const card = (e.key === 'Enter' || e.key === ' ') && e.target.closest && e.target.closest('#settings-trackers [data-tracker]');
  if (card) { e.preventDefault(); card.click(); }
});
document.addEventListener('input', (e) => {
  const el = e.target;
  if (!el.closest || !el.closest('#settings-trackers')) return;
  if (el.matches('[data-brief]')) { const t = chosenTracker(); if (t) briefDraft = { name: t.name, text: el.value }; }
  else if (el.matches('[data-repo-filter]') && connecting) { connecting.filter = el.value; renderTrackers(); }
  else if (el.matches('[data-connect-name]') && connecting) connecting.name = el.value.trim();
});
document.addEventListener('change', (e) => {
  const el = e.target;
  if (!el.closest || !el.closest('#settings-trackers')) return;
  if (el.matches('[data-repo-pick]') && connecting) {
    connecting.tracker = el.dataset.repoPick;
    if (!connecting.builtIn.length) connecting.builtIn = [connecting.tracker];
    renderTrackers();
    return;
  }
  if (el.matches('[data-repo-built]') && connecting) { connecting.builtIn = builtInAfter(connecting.builtIn, el.dataset.repoBuilt, el.checked); renderTrackers(); return; }
  const t = chosenTracker();
  if (!t || !el.matches('[data-tracker-set]')) return;
  const k = el.dataset.trackerSet, v = el.type === 'checkbox' ? (el.checked ? 'on' : 'off') : el.value.trim();
  if (v === '' && k !== 'needs') { trackerGen++; renderTrackers(); return; }
  trackerAct('set', { name: t.name, set: { [k]: v } });
});

// ---- the right pane ----
function dl(rows) {
  return `<dl class="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1">${rows.filter((r) => r[1] !== '' && r[1] != null).map(([k, v]) =>
    `<dt class="text-slate-500">${esc(k)}</dt><dd class="min-w-0 break-words text-slate-200">${v}</dd>`).join('')}</dl>`;
}
const h3 = (t) => `<h3 class="mb-1.5 mt-5 text-xs font-semibold uppercase tracking-wider text-slate-500">${esc(t)}</h3>`;
let lastDetail = null;   // the job in the pane, for its Stop
function renderDetail(d) {
  lastDetail = d && !d.error ? d : null;
  if (!d || d.error) { morph($('pane'), closeBar('') + `<p class="text-slate-500">This job is no longer in its queue.</p>`); syncLog(null); return; }
  const stop = stopButton(`${d.queue}/${d.id}`, d.queue, d.state === 'queued' ? 'queued' : ['running', 'stalled'].includes(d.state) ? 'running' : '');
  let html = closeBar(`${icons(d)} <span class="text-base font-semibold text-slate-100">${esc(d.label)}</span> <span class="text-slate-500">${esc(d.queue)} ${d.queue === 'held' ? '' : esc(idOf(d))}</span>${stop ? ' <span class="ml-2 inline-block align-middle">' + stop + '</span>' : ''}`);
  const len = d.end && d.start ? d.end - d.start : d.start ? now() - d.start : null;
  if (d.state === 'queued' && state && state.stop) html += paneMoves(`${d.queue}/${d.id}`, dragItems('rows', d.queue).map(itemId));
  html += dl([
    ['State', esc(d.outside && d.state !== 'finished' ? outsideState(d) : d.state) +
      (d.outside ? ' <span class="text-xs text-slate-500">(started outside the queues: not Bosun\'s to stop)</span>' : '') + (d.source === 'log' ? ' <span class="text-xs text-slate-500">(from the watcher\'s log: the queue no longer keeps this job)</span>' : '')],
    ['Doing', doingNote(d.doing, true)],
    ['Issue', d.issue_url ? `<a href="${esc(d.issue_url)}" target="_blank" rel="noopener" class="text-sky-400 hover:underline">${esc(refOfUrl(d.issue_url, '#' + d.issue))}</a>` : ''],
    ['Pull request', d.pr ? `${prLink(d.pr)} <span class="text-xs text-slate-500">${esc(d.pr.branch)}</span>` : ''],
    ['Session', d.session ? `<a href="#job/${esc(d.session.key)}" class="text-sky-400 hover:underline">${esc(d.session.label)}</a> <span class="text-xs text-slate-500">${esc((ID[d.session.key.split('/')[0]] || '') + d.session.key.split('/')[1])}</span>` : ''],
    ['Window', d.window ? `<code class="text-xs">${esc(d.window)}</code>${d.backend ? ` on ${esc(d.backend)}` : ''} ${d.window_open ? pill('open', 'bg-emerald-950 text-emerald-300') : pill('closed', 'bg-slate-800 text-slate-400')}` : ''],
    ['Terminal', d.attach ? `<code class="select-all break-all text-xs">${esc(d.attach)}</code>`   // on a backend over ssh (#126)
      : d.terminal ? esc(d.terminal) : ''],   // a session outside the queues' (#179): its tmux session:window, an ssh terminal, …
    ['Pid', d.outside ? String(d.pid) : ''], ['Folder', d.folder ? `<code class="break-all text-xs">${esc(d.folder)}</code>` : ''],
    ['Memory', d.outside && d.rss != null ? memText(d.rss) : ''],
    ['Blocked by', d.blockers ? d.blockers.map((b) => '#' + b).join(', ') : ''],
    ['Queued', at(d.enqueued)], ['Started', at(d.start)], ['Ended', at(d.end)],
    ['Length', len != null ? dur(len) : ''],
    ['Outcome', (d.queue === 'builds' ? buildEnd(d) : d.outcome ? esc(d.outcome) : d.exit != null ? (d.exit === '0' ? 'done' : `failed (${esc(d.exit)})`) : '') +
      (d.waits != null ? ' ' + (d.waits_aged ? pill('left after 7 days', 'bg-slate-800 text-slate-400') : pill('waits for you', 'bg-amber-950 text-amber-300')) : '') +
      (d.queue === 'plans' && d.state === 'finished' && d.window_open ? ' ' + pill('ended, window left open', 'bg-slate-800 text-slate-400') : '')],
    ['Plan', d.plan ? `<code class="text-xs">${esc(d.plan)}</code>` : ''],
    ['Command', d.cmd ? `<code class="break-all text-xs text-slate-400">${esc(d.cmd)}</code>` : ''],
  ]);
  html += `<div data-key="load-${esc(d.queue)}/${esc(d.id)}" data-load-pane="${esc(loadKey(d))}">${loadPane(d)}</div>`;   // each sample patches it (drawLoads)
  // its log (a build's) or its window's last lines (a session's, a planner round's), drawn by the log's own code
  if (d.queue !== 'held' && d.queue !== 'outside') html += `<div data-key="log-${esc(d.queue)}/${d.id}" data-own="log-${esc(d.queue)}/${d.id}"></div>`;
  if (d.tokens) {
    const rows = Object.entries(d.tokens).map(([m, v]) => `<tr><td class="${TD}"><span style="color:${modelColour(m)}">●</span> ${esc(m)}</td>${
      ['input', 'cache_write', 'cache_read', 'output'].map((k) => `<td class="${TD} text-right tabular-nums">${est(v[k])}</td>`).join('')}</tr>`);
    html += h3('Tokens by model') + table(['Model', 'Input', 'Cache write', 'Cache read', 'Output'], rows, '');
  } else if (d.queue === 'sessions' || d.queue === 'plans' || d.outside) {
    html += h3('Tokens by model') + '<p class="text-slate-500">No transcript in its folder started within 2 minutes of this job.</p>';
  }
  if (d.builds) {
    html += h3('Builds') + table(['Build', 'State', 'Time', 'Exit'], d.builds.map((b) => tr(`builds/${b.id}`, [
      `${icon('container')} <span class="text-slate-100">${esc(b.label)}</span> <span class="text-xs text-slate-500">b${b.id}</span>`, esc(b.state),
      b.state === 'running' ? `<span data-since="${b.start}"></span>` : dur(b.run), buildEnd(b)])), 'No build of this session in the queue.');
  }
  if (d.rounds && d.rounds.length) {
    html += h3('Rounds of the plan') + `<ul class="space-y-0.5">${d.rounds.map((r) => `<li class="flex gap-2"><span class="w-20 shrink-0 text-slate-500 tabular-nums">${at(r.t)}</span><span>${
      r.kind === 'stamp' ? `${esc(r.role)} round ${r.round} <span class="text-slate-500">${esc(r.runner || '')} ${esc(r.model || '')} ${esc(r.effort || '')}</span>`
        : r.kind === 'end' ? `<span class="text-slate-400">end: ${esc(r.how || '?')}</span>` : `<span class="text-slate-400">[${esc(r.kind)}]</span>`}</span></li>`).join('')}</ul>`;
  }
  if (d.timeline) {
    html += h3("The watcher's log") + (d.timeline.length ? `<ul class="space-y-0.5">${d.timeline.map((l) =>
      `<li class="flex gap-2"><span class="w-20 shrink-0 text-slate-500 tabular-nums">${at(l.t)}</span><span class="min-w-0 break-words">${esc(l.text)}</span></li>`).join('')}</ul>` : '<p class="text-slate-500">Nothing yet.</p>') +
      (d.leftovers ? `<p class="mt-1 text-xs text-slate-500">and ${d.leftovers} leftovers listed after the merge</p>` : '');
  }
  if (d.report) {
    html += h3('Report') + `<div class="mb-1 text-xs text-slate-500">${esc(d.report.path)}, written ${at(d.report.mtime)}</div>
      <pre class="max-h-96 overflow-auto whitespace-pre-wrap rounded border border-slate-800 bg-slate-950 p-2 text-xs text-slate-300">${esc(d.report.head)}</pre>`;
  }
  morph($('pane'), html);
  syncLog(d);
  tick();
  askLoads();
}
// The pane's bar: its title and its close. It stays at the top while the pane scrolls (#94), with a thin line under
// it once scrolled (the pane's data-scrolled). On a phone (#92), where the pane is full screen, it holds a back
// button before the title in place of the ×. Its padding, line and margin keep the 12 px under the title of before.
function closeBar(title) {
  return `<div class="sticky top-0 z-10 -mx-4 mb-[3px] flex items-start justify-between gap-2 border-b border-transparent bg-slate-900 px-4 pt-4 pb-2 group-data-scrolled/pane:border-slate-800 max-md:items-center max-md:pt-[calc(0.25rem+env(safe-area-inset-top))] max-md:pb-1">
    <button type="button" data-close="back" aria-label="Back to the list" title="Back to the list" class="-ml-2 flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded text-slate-400 hover:bg-slate-800 hover:text-slate-200 md:hidden"><svg viewBox="0 0 16 16" class="h-5 w-5" aria-hidden="true"><path d="M10 3L5 8l5 5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
    <div class="min-w-0 flex-1">${title}</div>
    <button type="button" data-close="cross" title="Close" class="hidden rounded px-2 text-lg leading-none text-slate-500 hover:bg-slate-800 hover:text-slate-200 md:block">×</button></div>`;
}
// A waiting job's move, in its pane, on a phone (#92): one place up or down among the waiting jobs of its queue that
// have a grip on the wide page (order, as dragItems gives them); none for another job.
function paneMoves(key, order) {
  const i = order.indexOf(key);
  if (i < 0) return '';
  const b = (dir, label, off) => `<button type="button" data-pane-move="${dir}"${off ? ' disabled' : ''} class="min-h-11 rounded border border-slate-700 px-3 text-xs text-slate-300 hover:bg-slate-800 disabled:opacity-40">${label}</button>`;
  return `<div class="mb-3 flex gap-2 md:hidden">${b('up', 'Move up', i === 0)}${b('down', 'Move down', i === order.length - 1)}</div>`;
}

// ---- a job's log in the pane (#59): a build's, as a CI job's; a session's window ----
// The pane is patched on each push (morph); the log's own element (data-own) is left to the code below, which draws it
// once and then adds what the server's stream of the log sends. Colours are the terminal's 16, 256 and RGB, as spans.
const ANSI = ['#475569', '#f87171', '#4ade80', '#facc15', '#60a5fa', '#e879f9', '#22d3ee', '#e2e8f0', '#94a3b8', '#fca5a5', '#86efac', '#fde047', '#93c5fd', '#f0abfc', '#67e8f9', '#f8fafc'];
function colour256(n) {
  if (!Number.isInteger(n) || n < 0 || n > 255) return null;
  if (n < 16) return ANSI[n];
  const hex = (v) => v.toString(16).padStart(2, '0');
  if (n >= 232) { const v = hex(8 + 10 * (n - 232)); return '#' + v + v + v; }
  const lv = [0, 95, 135, 175, 215, 255], k = n - 16;
  return '#' + hex(lv[Math.floor(k / 36)]) + hex(lv[Math.floor(k / 6) % 6]) + hex(lv[k % 6]);
}
// A Select Graphic Rendition's codes, on the style st.
function sgr(st, codes) {
  for (let i = 0; i < codes.length; i++) {
    const c = codes[i];
    if (c === 0) { st.fg = st.bg = null; st.bold = st.dim = st.italic = st.under = false; }
    else if (c === 1) st.bold = true;
    else if (c === 2) st.dim = true;
    else if (c === 3) st.italic = true;
    else if (c === 4) st.under = true;
    else if (c === 22) st.bold = st.dim = false;
    else if (c === 23) st.italic = false;
    else if (c === 24) st.under = false;
    else if (c >= 30 && c <= 37) st.fg = ANSI[c - 30];
    else if (c >= 90 && c <= 97) st.fg = ANSI[c - 82];
    else if (c >= 40 && c <= 47) st.bg = ANSI[c - 40];
    else if (c >= 100 && c <= 107) st.bg = ANSI[c - 92];
    else if (c === 39) st.fg = null;
    else if (c === 49) st.bg = null;
    else if (c === 38 || c === 48) {
      let v = null;
      if (codes[i + 1] === 5) { v = colour256(codes[i + 2]); i += 2; }
      else if (codes[i + 1] === 2) {
        const rgb = codes.slice(i + 2, i + 5);
        if (rgb.length === 3 && rgb.every((x) => Number.isInteger(x) && x >= 0 && x <= 255)) v = `rgb(${rgb.join(',')})`;
        i += 4;
      }
      if (c === 38) st.fg = v; else st.bg = v;
    }
  }
}
function styleOf(st) {
  return [st.fg && 'color:' + st.fg, st.bg && 'background:' + st.bg, st.bold && 'font-weight:700', st.dim && 'opacity:.7',
    st.italic && 'font-style:italic', st.under && 'text-decoration:underline'].filter(Boolean).join(';');
}
// A line of a log as HTML: its text escaped, its colours as spans; other sequences left out, and of a line redrawn with
// carriage returns, what the terminal shows last.
function ansiHtml(s) {
  s = String(s ?? '').replace(/\r+$/, '');
  s = s.slice(s.lastIndexOf('\r') + 1);
  const re = /\x1b\[([0-?]*)[ -\/]*([@-~])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]/g, st = {};
  let out = '', last = 0, m;
  const put = (t) => { if (!t) return; const y = styleOf(st); out += y ? `<span style="${y}">${esc(t)}</span>` : esc(t); };
  while ((m = re.exec(s))) {
    put(s.slice(last, m.index));
    last = re.lastIndex;
    if (m[2] === 'm') sgr(st, m[1].split(';').map((x) => (x === '' ? 0 : Number(x))));
  }
  put(s.slice(last));
  return out;
}
function plainOf(s) {
  s = String(s ?? '').replace(/\r+$/, '');
  return s.slice(s.lastIndexOf('\r') + 1).replace(/\x1b\[[0-?]*[ -\/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]/g, '');
}

let logView = null;   // the log in the pane: { key, el, d (as /api/log gives it, all lines), es, query, hits, hit, line }
const LINE_RE = /;L(\d+)$/;
function lineHtml(n, text, hit) {
  return `<div id="log-L${n}" data-line="${n}" class="flex${hit ? ' bg-amber-500/20' : ''}"><a href="#" data-line-link="${n}" class="w-12 shrink-0 select-none pr-3 text-right text-slate-600 hover:text-slate-300">${n}</a><span class="min-w-0 flex-1 whitespace-pre-wrap break-all">${ansiHtml(text) || ' '}</span></div>`;
}
const logText = (d, i) => d.lines[i - d.first];
function hitsOf(d, q) {
  if (!q) return [];
  const want = q.toLowerCase(), out = [];
  d.lines.forEach((l, i) => { if (plainOf(l).toLowerCase().includes(want)) out.push(d.first + i); });
  return out;
}
// The whole of it, drawn into its own element: the failure first, then the log in sections that fold, with a search and
// the raw log. A session's window is its last lines; at a question (#124), the dialog as the window shows it, and the
// command that reaches the window over ssh to answer it.
function drawLog() {
  const v = logView, d = v.d, el = v.el;
  if (!el) return;
  const body = el.querySelector('[data-log-body]'), follow = !body || atEndOf(body), top = body ? body.scrollTop : 0;
  if (d.queue !== 'builds') {
    el.innerHTML = (d.question ? h3('Its question') + `<p class="mb-1.5 text-slate-300">It waits for you. Answer it in its window: <code class="select-all break-all text-xs text-slate-200">${esc(d.question.attach)}</code></p>` : h3('Its window')) + (d.source === 'window'
      ? `<div data-log-body class="max-h-96 overflow-auto rounded border border-slate-800 bg-slate-950 p-2 font-mono text-xs leading-5 text-slate-300">${d.lines.map((l) => `<div class="whitespace-pre-wrap break-all">${ansiHtml(l) || ' '}</div>`).join('')}</div>`
      : '<p class="text-slate-500">Its window is closed.</p>');
    const b = el.querySelector('[data-log-body]');
    if (b) b.scrollTop = b.scrollHeight;
    return;
  }
  const hit = new Set(v.hits), shown = (i) => i >= d.first && i < d.first + d.lines.length;
  let html = '';
  if (d.failure.length) {
    html += h3('Failure') + d.failure.map((b) => {
      const rows = [];
      for (let i = Math.max(b.start, d.first); i < b.end && shown(i); i++) rows.push(`<div class="flex"><a href="#" data-goto="${i + 1}" class="w-12 shrink-0 select-none pr-3 text-right text-slate-600 hover:text-slate-300">${i + 1}</a><span class="min-w-0 flex-1 whitespace-pre-wrap break-all">${ansiHtml(logText(d, i)) || ' '}</span></div>`);
      return `<div class="mb-2 rounded border border-red-900/60 bg-red-950/30"><div class="break-all border-b border-red-900/60 px-2 py-1 text-xs font-semibold text-red-300">${esc(b.title)}</div><div class="max-h-96 overflow-auto p-2 font-mono text-xs leading-5 text-slate-300">${rows.join('')}</div></div>`;
    }).join('');
  }
  const total = d.first + d.lines.length;
  html += `<div class="mb-1.5 mt-5 flex items-center gap-2"><h3 class="text-xs font-semibold uppercase tracking-wider text-slate-500">Log</h3>
    <span class="text-xs text-slate-500">${total} lines${d.first ? `, the first ${d.first} only in the raw log` : ''}${d.state === 'running' ? ' · following' : ''}</span>
    <input data-log-search type="search" placeholder="Search the log" value="${esc(v.query)}" class="ml-auto w-40 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-xs text-slate-200">
    <span data-log-count class="w-14 text-xs tabular-nums text-slate-500">${v.query ? (v.hits.length ? `${v.hit + 1} of ${v.hits.length}` : 'none') : ''}</span>
    ${d.source ? `<a href="/api/log/${esc(v.key)}/raw" download class="text-xs text-sky-400 hover:underline">Raw</a>` : ''}</div>`;
  if (!d.source) {
    html += `<p class="text-slate-500">${d.state === 'queued' ? 'It has not started.' : 'No log is kept of this build: it ran before bosun kept logs, or its output went to a file of its own, which the page does not read.'}</p>`;
  } else {
    html += `<div data-log-body class="max-h-[70vh] overflow-auto rounded border border-slate-800 bg-slate-950 py-1 font-mono text-xs leading-5 text-slate-300">${d.sections.map((s, x) => {
      const from = Math.max(s.start, d.first), rows = [];
      for (let i = from; i < s.end && shown(i); i++) rows.push(lineHtml(i + 1, logText(d, i), hit.has(i)));
      const open = v.open.has(x) ? v.open.get(x) : s.open;
      return `<details data-sec="${x}"${open ? ' open' : ''}><summary class="cursor-pointer px-2 py-0.5 font-sans text-slate-400 hover:bg-slate-800 ${s.failed ? 'text-red-300' : ''}">${s.failed ? '✕ ' : ''}${esc(s.title)} <span class="text-slate-600">${s.start + 1}–${s.end}</span></summary><div data-sec-lines>${rows.join('')}</div></details>`;
    }).join('')}</div>`;
  }
  el.innerHTML = html;
  const nb = el.querySelector('[data-log-body]');
  if (nb) {
    nb.scrollTop = follow && d.state === 'running' ? nb.scrollHeight : top;
    nb.addEventListener('toggle', (e) => { const s = e.target.closest('[data-sec]'); if (s) v.open.set(+s.dataset.sec, s.open); }, true);
  }
  if (v.line) goToLine(v.line, false);
}
// Scrolled to its end: a log that grows follows only then, so a person who scrolled up stays where they are.
function atEndOf(el) {
  return el.scrollTop + el.clientHeight >= el.scrollHeight - 8;
}
function goToLine(n, mark = true) {
  const v = logView;
  if (!v || !v.el) return;
  const row = v.el.querySelector(`#log-L${n}`);
  if (!row) return;
  const det = row.closest('details');
  if (det && !det.open) det.open = true;
  v.el.querySelectorAll('[data-line].ring-1').forEach((r) => r.classList.remove('ring-1', 'ring-sky-500', 'bg-sky-500/20'));
  row.classList.add('ring-1', 'ring-sky-500', 'bg-sky-500/20');
  const body = v.el.querySelector('[data-log-body]');
  if (body) {
    body.scrollTop += row.getBoundingClientRect().top - body.getBoundingClientRect().top - body.clientHeight / 2;
    body.scrollIntoView({ block: 'nearest' });
  }
  if (mark) {
    v.line = n;
    history.replaceState(null, '', location.pathname + location.search + location.hash.replace(LINE_RE, '') + ';L' + n);
  }
}
function searchLog(q, step) {
  const v = logView;
  if (!v) return;
  if (q !== v.query) { v.query = q; v.hits = hitsOf(v.d, q); v.hit = 0; }
  else if (step && v.hits.length) v.hit = (v.hit + step + v.hits.length) % v.hits.length;
  v.el.querySelectorAll('[data-line].bg-amber-500\\/20').forEach((r) => r.classList.remove('bg-amber-500/20'));
  for (const i of v.hits) { const r = v.el.querySelector(`#log-L${i + 1}`); if (r) r.classList.add('bg-amber-500/20'); }
  const c = v.el.querySelector('[data-log-count]');
  if (c) c.textContent = q ? (v.hits.length ? `${v.hit + 1} of ${v.hits.length}` : 'none') : '';
  if (v.hits.length) goToLine(v.hits[v.hit] + 1, false);
}
// A running job's log follows over its own stream: the new lines of a build are added to its last section, and the
// log is drawn again where its sections, its failure or its state changed; a session's window is drawn again.
function followLog() {
  const v = logView;
  if (!v || v.es || !['running', 'queued'].includes(v.d.state)) return;
  const es = new EventSource('/api/log/' + v.key + '/events?from=' + (v.d.first + v.d.lines.length));
  v.es = es;
  es.addEventListener('end', () => { es.close(); if (logView === v) v.es = null; });
  es.onmessage = (ev) => {
    if (logView !== v) { es.close(); return; }
    const n = JSON.parse(ev.data), d = v.d;
    if (n.queue !== 'builds') { v.d = n; drawLog(); return; }
    if (n.first !== d.first + d.lines.length) { es.close(); v.es = null; loadLog(); return; }
    const again = n.state !== d.state || n.sections.length !== d.sections.length || n.failure.length !== d.failure.length;
    const body = v.el && v.el.querySelector('[data-log-body]'), atEnd = body && atEndOf(body);
    const at = d.first + d.lines.length;
    d.lines.push(...n.lines);
    Object.assign(d, { state: n.state, exit: n.exit, source: n.source, kind: n.kind, sections: n.sections, failure: n.failure });
    if (v.query) v.hits = hitsOf(d, v.query);
    if (again || !body) { drawLog(); return; }
    const last = body.querySelector('details:last-of-type [data-sec-lines]');
    if (last) last.insertAdjacentHTML('beforeend', n.lines.map((l, i) => lineHtml(at + i + 1, l, v.query && plainOf(l).toLowerCase().includes(v.query.toLowerCase()))).join(''));
    if (atEnd) body.scrollTop = body.scrollHeight;
  };
}
function stopLog() {
  if (logView && logView.es) logView.es.close();
  logView = null;
}
async function loadLog() {
  const v = logView;
  try {
    const r = await fetch('/api/log/' + v.key);
    if (!r.ok || logView !== v) return;
    v.d = await r.json();
    if (v.query) v.hits = hitsOf(v.d, v.query);
    drawLog();
    followLog();
  } catch (e) { /* the next push tries again */ }
}
// After each patch of the pane: the log of the job shown, loaded once, drawn again only where its element is new.
function syncLog(d) {
  const el = d && !d.error && d.queue !== 'held' ? $('pane').querySelector(`[data-own="log-${d.queue}/${d.id}"]`) : null;
  const key = el ? `${d.queue}/${d.id}` : null;
  if (!key) { stopLog(); return; }
  if (!logView || logView.key !== key) {
    stopLog();
    const m = location.hash.match(LINE_RE);
    logView = { key, el, d: null, es: null, query: '', hits: [], hit: 0, open: new Map(), line: m ? +m[1] : null };
    loadLog();
    return;
  }
  if (logView.el !== el) { logView.el = el; if (logView.d) drawLog(); }
  const m = location.hash.match(LINE_RE);   // a link to a line, opened on the page already
  if (m && +m[1] !== logView.line && logView.d) { logView.line = +m[1]; goToLine(logView.line, false); }
  if (logView.d && !logView.es && ['running', 'queued'].includes(d.state) && !['running', 'queued'].includes(logView.d.state)) loadLog();
  else if (logView.d && !logView.es && ['running', 'queued'].includes(logView.d.state)) followLog();
}
document.addEventListener('input', (e) => { if (e.target.matches('[data-log-search]')) searchLog(e.target.value, 0); });
document.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && e.target.matches('[data-log-search]')) { e.preventDefault(); searchLog(e.target.value, e.shiftKey ? -1 : 1); }
});
document.addEventListener('click', (e) => {
  const l = e.target.closest('[data-line-link]'), g = e.target.closest('[data-goto]');
  if (l || g) { e.preventDefault(); e.stopPropagation(); goToLine(+(l || g).dataset[l ? 'lineLink' : 'goto']); }
}, true);

let detailBusy = false;
async function loadDetail() {
  if (!detailKey || detailBusy) return;
  detailBusy = true;
  try {
    const r = await fetch('/api/job/' + detailKey);
    renderDetail(await r.json());
  } catch (e) { /* the next push tries again */ }
  detailBusy = false;
}
// ---- the page on a phone (#92): below Tailwind's md, the charts are behind the menu button of the header, and
// slide over the page from the left; a tap outside, the button again, Escape or a pane that opens shuts them. The
// pane opens over the page, full screen, and the list under it keeps its place. A phone on its side (#111), a touch
// device whose short side is below 500 px, has its charts behind the button too, whatever its width. ----
let chartsOpen = false;
const PHONE = '(width < 48rem), (pointer: coarse) and (height < 500px)';   // input.css's phone variant
const narrow = () => !!(window.matchMedia && window.matchMedia(PHONE).matches);
function chartsAfter(open, act) {
  if (act === 'menu') return !open;
  if (['outside', 'escape', 'pane'].includes(act)) return false;
  return open;
}
function setCharts(open) {
  chartsOpen = open;
  $('charts').toggleAttribute('data-open', open);
  $('scrim').hidden = !open;
  signPanel();
}
// ---- the left panel hidden by choice on a wide screen (#110), as VS Code's side bar: the header's button or Ctrl+B
// (⌘B on a Mac) hides it and the activity takes the width, and again shows it; not while a text field has the focus.
// The choice is kept in this browser. On a phone the same button and key slide the panel over the page. ----
const PANEL_KEY = 'bosun-web.panel';
const MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
function panelShown(kept) {
  return kept !== 'hidden';
}
// Whether a key toggles the panel: k as { key, ctrl, meta, alt, shift, mac, typing }.
function panelKeyed(k) {
  return String(k.key || '').toLowerCase() === 'b' && (k.mac ? !!k.meta && !k.ctrl : !!k.ctrl && !k.meta) && !k.alt && !k.shift && !k.typing;
}
function panelTitle(shown, mac) {
  return `${shown ? 'Hide' : 'Show'} the panel (${mac ? '⌘B' : 'Ctrl+B'})`;
}
// The button's sign, the page's own (no font of icons): a panel, its left column filled while it is shown, outlined
// while it is hidden, as codicons' layout-sidebar-left and layout-sidebar-left-off.
function panelSign(shown) {
  return `<svg data-sign="${shown ? 'shown' : 'hidden'}" viewBox="0 0 16 16" class="h-5 w-5" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.2"><rect x="1.6" y="2.6" width="12.8" height="10.8" rx="1.6"/>${
    shown ? '<rect x="2.2" y="3.2" width="3.8" height="9.6" rx="0.6" fill="currentColor" stroke="none"/>' : ''}<path d="M6 2.6v10.8"/></svg>`;
}
const typing = (el) => !!(el && ((el.closest && el.closest('input, textarea, select')) || el.isContentEditable));
let panelOn = panelShown((() => { try { return localStorage.getItem(PANEL_KEY); } catch (e) { return null; } })());
// The button says what the panel is: on a phone whether it is slid in, on a wide screen the choice.
function signPanel() {
  const b = $('menu'), shown = narrow() ? chartsOpen : panelOn;
  if (b.dataset.shown !== String(shown)) { b.innerHTML = panelSign(shown); b.dataset.shown = String(shown); }
  b.setAttribute('aria-expanded', String(shown));
  b.setAttribute('aria-label', `${shown ? 'Hide' : 'Show'} the panel`);
  b.title = panelTitle(shown, MAC);
}
function setPanel(shown) {
  panelOn = shown;
  $('charts').toggleAttribute('data-gone', !shown);
  try { localStorage.setItem(PANEL_KEY, shown ? 'shown' : 'hidden'); } catch (e) { /* kept for this page only */ }
  signPanel();
}
function togglePanel() {
  if (narrow()) setCharts(chartsAfter(chartsOpen, 'menu'));
  else setPanel(!panelOn);
}
$('charts').toggleAttribute('data-gone', !panelOn);
signPanel();
if (window.matchMedia) window.matchMedia(PHONE).addEventListener('change', signPanel);
document.addEventListener('keydown', (e) => {
  if (!panelKeyed({ key: e.key, ctrl: e.ctrlKey, meta: e.metaKey, alt: e.altKey, shift: e.shiftKey, mac: MAC, typing: typing(e.target) })) return;
  e.preventDefault();
  togglePanel();
});
// The bar's line, once the pane is scrolled (#94). The pane's own attribute: a patch of the pane keeps it.
$('pane').addEventListener('scroll', () => {
  const p = $('pane');
  if (p.scrollTop > 0) p.dataset.scrolled = ''; else delete p.dataset.scrolled;
}, { passive: true });
// The pane slides in and out; it takes no click while it goes.
let paneOut = null;
function showPane(open) {
  const p = $('pane'), was = !p.hidden && !paneOut;
  if (paneOut) { paneOut.cancel(); paneOut = null; p.style.pointerEvents = ''; }
  if (open === was) { p.hidden = !open; return; }
  if (open) { p.hidden = false; anim(p, [{ transform: 'translateX(2rem)', opacity: 0 }, { transform: 'none', opacity: 1 }], 220); return; }
  const a = anim(p, [{ transform: 'none', opacity: 1 }, { transform: 'translateX(2rem)', opacity: 0 }], 180, 'ease-in');
  if (!a) { p.hidden = true; return; }
  p.style.pointerEvents = 'none';
  paneOut = a;
  a.onfinish = () => { p.hidden = true; p.style.pointerEvents = ''; paneOut = null; };
}
// The address's hash: the page in the middle and the pane, as "#<view>;<pane>": #resources, #settings (#settings/backends),
// #job/<queue>/<id>, #resource/<name>, or both, as #resources;resource/memory.
const VIEWS = ['resources', 'settings'];
const paneKey = () => detailKey ? 'job/' + detailKey : resourceKey ? 'resource/' + resourceKey : kpiKey ? 'kpi/' + kpiKey : longKey ? 'long/' + longKey : null;
function setHash(v, pane) {
  const h = [VIEWS.includes(v) ? v + (v === 'settings' && settingsSection !== 'general' ? '/' + settingsSection : '') : '', pane || ''].filter(Boolean).join(';');
  history.replaceState(null, '', location.pathname + location.search + (h ? '#' + h : ''));
  fromHash();
}
const openPane = (pane) => setHash(view, pane);
const closePane = () => setHash(view, null);
function fromHash() {
  takePairing();   // a pairing link opened on the page already (#168)
  const parts = location.hash.replace(/^#/, '').split(';');
  const was = view, wasSection = settingsSection, [v0, sub] = parts[0].split('/');
  view = VIEWS.includes(v0) ? v0 : 'main';
  settingsSection = view === 'settings' && ['backends', 'models', 'trackers', 'notifications'].includes(sub) ? sub : 'general';   // #settings/backends (#126), #settings/models (#189), #settings/trackers (#132), #settings/notifications (#158)
  const pane = parts.find((p) => /^(job|resource|kpi|long)\//.test(p)) || '';
  const m = pane.match(/^job\/((?:builds|sessions|plans|held)\/\d+|outside\/\d+@\d+)$/), r = pane.match(/^resource\/([a-z0-9_-]+)$/);
  detailKey = m ? m[1] : null;
  resourceKey = r ? r[1] : null;
  const kk = pane.match(/^kpi\/((?:defects|stops)\/[^/]+\/[a-z]+|pieces\/[^/]+)$/);
  kpiKey = kk ? kk[1] : null;
  const lk = longOfPane(pane);
  longKey = lk ? `${lk.user}/${lk.label}` : null;
  showPane(!!(detailKey || resourceKey || kpiKey || longKey));
  if (paneKey()) setCharts(chartsAfter(chartsOpen, 'pane'));   // on a phone the pane opens over the page, the charts shut
  for (const v of ['main', ...VIEWS]) $('view-' + v).hidden = v !== view;
  document.querySelectorAll('[data-view]').forEach((a) => a.classList.toggle('text-slate-100', a.dataset.view === view));
  if (state) { renderTables(); renderCharts(); renderResources(); }
  if (view === 'settings' && (was !== 'settings' || !settingsData)) loadSettings();
  else if (view === 'settings' && settingsSection !== wasSection) renderSettings();
  if (!detailKey) stopLog();
  if (detailKey) { if (!logView || logView.key !== detailKey) $('pane').innerHTML = closeBar('') + '<p class="text-slate-500">Loading…</p>'; loadDetail(); }
  else if (resourceKey) renderResourcePane();
  else if (kpiKey) { if (state) renderKpiPane(); else $('pane').innerHTML = closeBar('') + '<p class="text-slate-500">Loading…</p>'; }
  else if (longKey) { if (state) renderLongPane(); else $('pane').innerHTML = closeBar('') + '<p class="text-slate-500">Loading…</p>'; }
}
window.addEventListener('hashchange', fromHash);
document.addEventListener('click', (e) => {
  if (!e.target.closest('#cards-menu')) $('cards-menu').open = false;
  if (bellOpen && !e.target.closest('#bell-list, #bell')) setBell(false);
  if (e.target.closest('#menu')) { togglePanel(); return; }
  if (chartsOpen && !e.target.closest('#charts')) {   // a tap outside the charts shuts them; a tap on the dim page does no more
    setCharts(chartsAfter(chartsOpen, 'outside'));
    if (e.target.closest('#scrim')) return;
  }
  if (e.target.closest('#cards-reset')) { setLayout(layoutOf(null)); return; }
  const sb = e.target.closest('[data-stop]');
  if (sb) { openStop(sb.dataset.stop, sb.dataset.where); return; }
  if (e.target.closest('#stop-go')) { doStop(); return; }
  if (e.target.closest('#stop-cancel')) { closeStop(); return; }
  if (e.target.closest('#move-go')) { answerMove(true); return; }
  if (e.target.closest('#move-cancel')) { answerMove(false); return; }
  if (e.target.closest('#stop-dialog')) return;
  if (e.target.closest('#bell')) { setBell(!bellOpen); return; }
  const no = e.target.closest('[data-notice-open]');
  if (no) { setBell(false); if (no.dataset.noticeOpen) openPane('job/' + no.dataset.noticeOpen); return; }
  if (e.target.closest('[data-row-grip],[data-card-handle]')) return;   // a grip moves; it opens nothing
  const lp = e.target.closest('[data-long-pin]');
  if (lp) { longAct(lp.dataset.longKey, lp.dataset.longPin); return; }
  const lr = e.target.closest('[data-long]');   // a long-running job's row, or its mark in the header: its pane
  if (lr) { if (lr.dataset.long === longKey) closePane(); else openPane('long/' + lr.dataset.long); return; }
  const eb = e.target.closest('[data-earlier]');
  if (eb) { const k = eb.dataset.earlier; if (earlierOpen.has(k)) earlierOpen.delete(k); else earlierOpen.add(k); renderTables(); return; }
  const v = e.target.closest('[data-view]');
  if (v) { e.preventDefault(); setHash(v.dataset.view, paneKey()); return; }
  if (e.target.closest('#token-forget')) { forgetToken(); return; }
  if (e.target.closest('a')) return;
  if (e.target.closest('[data-close]')) { closePane(); return; }
  const pm = e.target.closest('[data-pane-move]');
  if (pm && detailKey) {
    const order = dragItems('rows', detailKey.split('/')[0]).map(itemId), mv = stepOf(order, detailKey, pm.dataset.paneMove === 'up');
    if (mv) rowMove(detailKey, mv, afterMove(order, detailKey, mv));
    return;
  }
  const rs = e.target.closest('[data-resource]');
  if (rs) { if (resOpen(rs.dataset.resource)) closePane(); else openPane('resource/' + rs.dataset.resource); return; }
  const k = e.target.closest('[data-kind]');
  if (k) { setFilter(() => { const v = k.dataset.kind; if (filter.kinds.has(v)) filter.kinds.delete(v); else filter.kinds.add(v); }); return; }
  const o = e.target.closest('[data-outcome]');
  if (o) { setFilter(() => { filter.outcome = o.dataset.outcome; }); return; }
  const w = e.target.closest('[data-when]');
  if (w) { setFilter(() => { filter.when = w.dataset.when; }); return; }
  if (e.target.closest('#filter-clear')) { setFilter(() => { filter.kinds.clear(); filter.q = ''; filter.outcome = ''; filter.when = ''; }); return; }
  const b = e.target.closest('[data-range]');
  if (b) { range = +b.dataset.range; loadRange(); return; }
  const nb = e.target.closest('[data-nest]');
  if (nb) { toggleNest(nb.dataset.nest, nb.dataset.open === 'true'); return; }
  const f = e.target.closest('[data-fold]');
  if (f) { fold(f.dataset.fold); return; }
  const kb = e.target.closest('[data-kpi]');
  if (kb) { if (kb.dataset.kpi === kpiKey) closePane(); else openPane('kpi/' + kb.dataset.kpi); return; }
  const wr = e.target.closest('[data-open-job]');   // a row of Waits for you opens its session, as its History row
  if (wr) { if (wr.dataset.openJob === detailKey) closePane(); else openPane('job/' + wr.dataset.openJob); return; }
  const row = e.target.closest('[data-job]');
  if (row) {   // a click on the open row (or box) shuts the pane
    if (row.dataset.job === detailKey) closePane();
    else openPane('job/' + row.dataset.job);
  }
});

// ---- the groups fold open and shut from their headings (#105); each one's choice is kept in this browser ----
// By default every group is folded but Running: its heading alone, with its count and chevron. A click on a heading (or
// Enter or Space: it is a button) folds or unfolds its group, and that group's choice is kept; a group never chosen
// takes its default. While a word, an outcome or a time picks rows, a group that holds a match is open whatever its
// choice, as a session is whose build matches (#59).
const FOLD_KEY = 'bosun-web.groups', OLD_FOLD_KEY = 'bosun-web.folded';
// The choices kept, { group: true (shut) or false (open) }. Before #105 the page kept a list of the groups a click had
// shut, open being the default: those are read as choices to shut, and the others take the new default.
function foldChoices(kept, old) {
  let v = null;
  try { v = JSON.parse(kept); } catch (e) { v = null; }
  if (v && typeof v === 'object' && !Array.isArray(v)) return Object.fromEntries(Object.entries(v).filter(([, x]) => typeof x === 'boolean'));
  try { v = JSON.parse(old); } catch (e) { v = null; }
  if (Array.isArray(v)) return Object.fromEntries(v.filter((g) => typeof g === 'string').map((g) => [g, true]));
  return {};
}
// Whether a group is shut: open while it holds a match of the filter, else its choice, else its default.
function groupShut(id, choices, matched) {
  if (matched) return false;
  return Object.prototype.hasOwnProperty.call(choices, id) ? choices[id] : id !== 'running';
}
// The choices once a group is chosen shut or open.
function chooseFold(choices, id, shut) {
  return { ...choices, [id]: shut };
}
let foldChoice = (() => { try { return foldChoices(localStorage.getItem(FOLD_KEY), localStorage.getItem(OLD_FOLD_KEY)); } catch (e) { return {}; } })();
let groupMatch = {};   // the groups that hold a match while a word, an outcome or a time picks rows; drawTables sets it
function fold(id) {
  if (groupMatch[id]) return;   // open while it holds a match of the filter
  foldChoice = chooseFold(foldChoice, id, !groupShut(id, foldChoice, false));
  try { localStorage.setItem(FOLD_KEY, JSON.stringify(foldChoice)); localStorage.removeItem(OLD_FOLD_KEY); } catch (e) { /* kept for this page only */ }
  showFolds(id);
}
// A group folds and unfolds with its height; its chevron turns (a CSS transition).
// A group is touched only where what it shows changes, so that a push does not cut a fold that is moving.
function showFolds(changed) {
  document.querySelectorAll('[data-fold]').forEach((h) => {
    const id = h.dataset.fold, forced = !!groupMatch[id], shut = groupShut(id, foldChoice, forced), el = $(id);
    if (h.dataset.shut !== String(shut)) {
      if (id === changed) slide(el, !shut); else { el.getAnimations().forEach((a) => a.cancel()); el.style.overflow = el.style.pointerEvents = ''; el.hidden = shut; }
      h.dataset.shut = String(shut);
    }
    h.setAttribute('aria-expanded', String(!shut));
    h.setAttribute('aria-disabled', String(forced));
    h.title = forced ? 'Open: it holds a match of the filter' : shut ? 'Show the group' : 'Fold the group';
    h.querySelector('.chevron').style.transform = shut ? 'rotate(-90deg)' : '';
  });
}
function slide(el, open) {
  el.getAnimations().forEach((a) => a.cancel());
  el.style.overflow = 'hidden';
  if (open) el.hidden = false;
  const h = el.scrollHeight, a = anim(el, open ? [{ height: '0px', opacity: 0 }, { height: h + 'px', opacity: 1 }] : [{ height: h + 'px', opacity: 1 }, { height: '0px', opacity: 0 }], open ? MS : 200);
  if (!a) { el.hidden = !open; el.style.overflow = ''; return; }
  el.style.pointerEvents = open ? '' : 'none';
  a.onfinish = () => { el.style.overflow = ''; el.style.pointerEvents = ''; if (!open) el.hidden = true; };
}
showFolds();
// What Escape shuts: the topmost of what is open, one at a time; the pane not while a text box is typed in.
function escapeCloses(s) {
  if (s.drag) return 'drag';
  if (s.dialog) return 'dialog';
  if (s.menu) return 'menu';
  if (s.bell) return 'bell';
  if (s.charts) return 'charts';
  if (s.pane && !s.typing) return 'pane';
  return null;
}
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  const shut = escapeCloses({ drag: !!drag && !drag.settling, dialog: $('stop-dialog').open, menu: $('cards-menu').open,
    charts: chartsOpen && narrow(), pane: !!paneKey(), typing: !!e.target.closest('input'), bell: bellOpen });
  if (shut === 'drag') { press = null; endDrag(false); }   // the drag is cancelled: it goes back
  else if (shut === 'dialog') stopping = null;   // the dialog closes itself
  else if (shut === 'menu') $('cards-menu').open = false;
  else if (shut === 'bell') setBell(false);
  else if (shut === 'charts') setCharts(chartsAfter(chartsOpen, 'escape'));
  else if (shut === 'pane') closePane();
});

async function loadRange() {
  if (range !== 24) {
    try { ranged = await (await fetch('/api/samples?hours=' + range)).json(); } catch (e) { ranged = null; }
  }
  if (state) { renderCharts(); renderResources(); if (resourceKey) renderResourcePane(); }
}

// ---- notices (#112): a job added, failed or done while the page is open gives a short notice in the page's corner
// that closes by itself; the bell in the header lists the last 20. Worked out in the page from one state of the stream
// and the next; nothing is kept on the server, and the browser's own notifications, which come with the
// page closed too, are the service worker's (#90, #158). A build's exit is
// its result: it is in the bell, and a build gives a toast only where a fault of the machine ended it (#155). ----
const NOTICE_KINDS = ['added', 'failed', 'done'];
const BELL_MAX = 20;
const TOAST_MAX = 3;
const QUEUE_PLURAL = { builds: 'builds', sessions: 'sessions', plans: 'planner rounds' };
const VERB_PLURAL = { 'waits for you': 'wait for you' };
const KIND_WORD = { added: 'queued', failed: 'failed', done: 'done' };
const BELL_KEY = 'bosun-web.notices';
const NOTICE_KINDS_KEY = 'bosun-web.notice-kinds';
// A job as a notice names it: a build by its id and label (b116 issue-757/757-el9), a session or planner round by its label.
function noticeName(j) {
  return j.queue === 'builds' ? `b${j.id} ${j.label}` : j.label;
}
// How a finished job ended: its kind (failed or done), its colour (#108: red stops work until someone acts, amber does
// not, neutral the rest), and its word. A build fails on a fault of the machine or an exit other than 0; a session or
// planner round on an exit other than 0, in its outcome's words where it was killed. One that waits for the owner is done, in red, as Waits for you; one the owner
// stopped is done, in amber.
function endingOf(j) {
  const exit = j.exit != null && j.exit !== '0' ? j.exit : null, killed = /^killed/.test(j.outcome || '');
  if (j.queue === 'builds') {
    if (j.fault === 'stopped') return { kind: 'done', tone: 'amber', verb: 'stopped', word: 'stopped' };
    if (j.fault) return { kind: 'failed', tone: 'red', verb: 'failed', word: `failed (${j.fault})` };
    if (exit) return { kind: 'failed', tone: 'red', verb: 'failed', word: `failed (exit ${exit})` };
    return { kind: 'done', tone: 'neutral', verb: 'done', word: 'done' };
  }
  if (/stopped by the owner/.test(j.outcome || '')) return { kind: 'done', tone: 'amber', verb: 'stopped', word: 'stopped' };
  if (exit || (j.exit == null && killed)) return { kind: 'failed', tone: 'red', verb: 'failed', word: `failed (${killed ? j.outcome : 'exit ' + exit})` };
  if (j.waits != null || /waits for the owner/.test(j.outcome || '')) return { kind: 'done', tone: 'red', verb: 'waits for you', word: 'waits for you' };
  return { kind: 'done', tone: 'neutral', verb: 'done', word: 'done' };
}
// What changed from one state to the next, as notices: a job new to the page is added (queued, or started where it
// ran at once); a job new to History has ended. None on the first state. A row that comes into History from under its
// cut ended long ago, and is not new: a job not seen before is new there only where it ended since the last state.
function noticesOf(prev, next) {
  if (!prev || !next) return [];
  const key = (j) => `${j.queue}/${j.id}`, was = new Map(), out = [];
  for (const g of ['running', 'queued', 'history']) for (const j of prev[g] || []) was.set(key(j), g);
  const note = (j, kind, tone, verb, word) => ({ kind, tone, verb, queue: j.queue, key: key(j), text: `${noticeName(j)} ${word}`, t: next.now,
    fault: j.queue === 'builds' && kind === 'failed' ? j.fault || null : null });
  for (const g of ['queued', 'running', 'history']) {
    for (const j of next[g] || []) {
      if (j.queue === 'outside') continue;   // no queue started it, and its row comes and goes with no notice (#179)
      const before = was.get(key(j));
      if (g !== 'history') {
        if (before === undefined) out.push(note(j, 'added', 'neutral', 'queued', g === 'running' ? 'started' : 'queued'));
        continue;
      }
      if (before === 'history') continue;
      if (before === undefined) {
        if (!(j.end != null && prev.now != null && j.end >= prev.now - 60)) continue;
        out.push(note(j, 'added', 'neutral', 'queued', 'queued'));
      }
      const e = endingOf(j);
      out.push(note(j, e.kind, e.tone, e.verb, e.word));
    }
  }
  return out;
}
// Whether a notice gives a toast (#155): a session's and a planner round's does; a build's only where a fault of the
// machine ended it (killed, out of memory, timed out, could not run, or ended abnormally: exit 128, or 193 and above, as
// ssh's 255 where it loses a backend), not where it was stopped, nor for any other exit, which is its session's to read.
// The bell has them all.
function toastable(n) {
  return n.queue !== 'builds' || !!n.fault;
}
// Many notices as one: "4 builds done" where they are of one queue and word, else "6 jobs: 2 queued, 1 failed, 3
// done". Its colour is the worst of them; it keeps them, for the bell and its time.
function summaryOf(items, counts) {
  const tone = items.some((n) => n.tone === 'red') ? 'red' : items.some((n) => n.tone === 'amber') ? 'amber' : 'neutral';
  const kinds = NOTICE_KINDS.filter((k) => items.some((n) => n.kind === k));
  const one = items.every((n) => n.queue === items[0].queue && n.verb === items[0].verb);
  const tally = kinds.map((k) => `${items.filter((n) => n.kind === k).length} ${KIND_WORD[k]}`).join(', ');
  const text = counts ? tally : one ? `${items.length} ${QUEUE_PLURAL[items[0].queue] || 'jobs'} ${VERB_PLURAL[items[0].verb] || items[0].verb}`
    : `${items.length} jobs: ${tally}`;
  return { kind: kinds.length === 1 ? kinds[0] : kinds.includes('failed') ? 'failed' : 'mixed', tone, text, items, t: items[0].t, key: null };
}
// At most three at once: more in one moment become one per queue and word, and where that is still more than three,
// one for them all.
function groupNotices(list, max = TOAST_MAX) {
  if (list.length <= max) return list;
  const by = new Map();
  for (const n of list) { const k = `${n.queue}/${n.verb}`; if (!by.has(k)) by.set(k, []); by.get(k).push(n); }
  const out = [...by.values()].map((g) => g.length === 1 ? g[0] : summaryOf(g));
  return out.length > max ? [summaryOf(list)] : out;
}
// What came while the stream was away, as one notice: "While away: 1 failed, 3 done"; none where nothing came.
function awaySummary(list) {
  if (!list.length) return null;
  const s = summaryOf(list, true);
  return { ...s, text: 'While away: ' + (list.length === 1 ? list[0].text : s.text) };
}
// Which kinds give a notice, as the browser keeps them: each on unless it is kept off.
function noticeKindsOf(kept) {
  let v = null;
  try { v = JSON.parse(kept); } catch (e) { v = null; }
  const ok = v && typeof v === 'object' && !Array.isArray(v);
  return Object.fromEntries(NOTICE_KINDS.map((k) => [k, !(ok && v[k] === false)]));
}
function pickNotices(list, kinds) {
  return list.filter((n) => kinds[n.kind] !== false);
}
// The bell's list as the browser keeps it, newest first; what is not a notice is dropped.
function bellOf(kept) {
  let v = null;
  try { v = JSON.parse(kept); } catch (e) { v = null; }
  return Array.isArray(v) ? v.filter((n) => n && typeof n === 'object' && typeof n.t === 'number' && typeof n.text === 'string').slice(0, BELL_MAX) : [];
}
// The bell's list once new notices came: each of them on its own, newest first, the last 20.
function bellAfter(old, list) {
  const fresh = list.slice().reverse().map((n) => ({ t: n.t, text: n.text, tone: n.tone, kind: n.kind, key: n.key }));
  return fresh.concat(old).slice(0, BELL_MAX);
}
// How many came since the bell was last opened.
function unseenOf(bell, seen) {
  return bell.filter((n) => n.t > seen).length;
}
// A toast stays 5 seconds, a failure (or a summary that holds one) 10.
// A toast to reload stays until it is closed or clicked (#122).
function toastMs(n) {
  if (n.reload) return 0;
  return n.kind === 'failed' || (n.items || []).some((x) => x.kind === 'failed') ? 10000 : 5000;
}
// The Settings page's choice of kinds, kept in this browser.
function noticeSettings(kinds) {
  const label = { added: 'A job added (queued or started)', failed: 'A job failed', done: 'A job done' };
  return `<div class="rounded-lg border border-slate-800 bg-slate-900 p-3"><div class="text-xs uppercase tracking-wider text-slate-500">Notices</div>
    <div class="mb-1 text-[11px] text-slate-500">Which changes give a notice while this page is open: in its corner, and in the bell, which lists the last ${BELL_MAX}. A build's are in the bell; a build gives one in the corner only where a fault of the machine ended it. Kept in this browser.</div>
    ${NOTICE_KINDS.map((k) => `<label class="flex min-h-8 items-center gap-2 py-1 phone:min-h-11"><input type="checkbox" data-notice-kind="${k}"${kinds[k] ? ' checked' : ''} class="h-4 w-4 accent-sky-600"><span class="text-slate-400">${esc(label[k])}</span></label>`).join('')}</div>`;
}
const TOAST_TONE = { red: 'border-rose-800 bg-rose-950 text-rose-100', amber: 'border-amber-800 bg-amber-950 text-amber-100',
  neutral: 'border-slate-700 bg-slate-900 text-slate-200' };
let noticeKinds = noticeKindsOf((() => { try { return localStorage.getItem(NOTICE_KINDS_KEY); } catch (e) { return null; } })());
let bell = bellOf((() => { try { return localStorage.getItem(BELL_KEY); } catch (e) { return null; } })());
let bellSeen = (() => { try { return +localStorage.getItem(BELL_KEY + '.seen') || 0; } catch (e) { return 0; } })();
let bellOpen = false;
let away = false;   // the stream was lost: what came meanwhile is one notice
function setNoticeKind(k, on) {
  noticeKinds = { ...noticeKinds, [k]: on };
  try { localStorage.setItem(NOTICE_KINDS_KEY, JSON.stringify(noticeKinds)); } catch (e) { /* kept for this page only */ }
}
// A toast: its words (a click opens its row's pane, or the bell for many), its ×, and its timer, which stops while the
// pointer is over it. Three at most on the page: a fourth takes the place of the oldest.
function showToast(n) {
  const box = $('toasts'), el = document.createElement('div');
  el.className = `anim-in pointer-events-auto flex items-center gap-2 rounded-lg border px-3 py-2 text-xs shadow-lg shadow-black/40 ${TOAST_TONE[n.tone] || TOAST_TONE.neutral}`;
  el.setAttribute('role', n.tone === 'red' ? 'alert' : 'status');
  el.innerHTML = `<button type="button" data-toast-open class="min-w-0 flex-1 break-words py-0.5 text-left hover:underline">${esc(n.text)}</button>` +
    '<button type="button" data-toast-close aria-label="Close" title="Close" class="-my-1 -mr-1.5 flex h-7 w-7 shrink-0 items-center justify-center rounded opacity-70 hover:bg-black/30 hover:opacity-100 phone:h-11 phone:w-11">×</button>';
  let left = toastMs(n), from = Date.now(), timer = 0;
  const close = () => { clearTimeout(timer); el.remove(); };
  const run = () => { from = Date.now(); if (left) timer = setTimeout(close, left); };
  el.addEventListener('pointerenter', () => { clearTimeout(timer); if (left) left = Math.max(1000, left - (Date.now() - from)); });
  el.addEventListener('pointerleave', run);
  el.querySelector('[data-toast-close]').addEventListener('click', (e) => { e.stopPropagation(); close(); });
  el.querySelector('[data-toast-open]').addEventListener('click', (e) => {
    e.stopPropagation(); close();
    if (n.reload) location.reload(); else if (n.key) openPane('job/' + n.key); else setBell(true);
  });
  box.append(el);
  while (box.children.length > TOAST_MAX) box.firstElementChild.remove();
  run();
}
// The bell: its badge counts what came since it was last opened; its list, newest first, opens each row's pane.
function renderBell() {
  const b = $('bell'), n = unseenOf(bell, bellSeen);
  const badge = n > 0 ? `<span data-badge class="absolute top-[5px] left-[23px] h-3.5 min-w-3.5 rounded-full bg-slate-500 px-[3px] text-center text-[9px] font-semibold leading-3.5 text-white">${n > 9 ? '9+' : n}</span>` : '';
  morph(b, BELL_SIGN + badge);
  const label = n ? `Notices: ${n} new` : 'Notices';
  if (b.title !== label) { b.title = label; b.setAttribute('aria-label', label); }
  b.setAttribute('aria-expanded', String(bellOpen));
  const list = $('bell-list');
  list.hidden = !bellOpen;
  if (!bellOpen) return;
  const dot = { red: 'bg-rose-500', amber: 'bg-amber-400', neutral: 'bg-slate-500' };
  morph(list, `<div class="mb-1 flex items-baseline justify-between px-1"><span class="text-xs font-semibold uppercase tracking-wider text-slate-500">Notices</span><span class="text-[11px] text-slate-500">the last ${BELL_MAX}, kept in this browser</span></div>` +
    (bell.length ? `<ul class="max-h-[60vh] overflow-y-auto">${bell.map((x) => `<li><button type="button" data-notice-open="${esc(x.key || '')}" class="flex w-full items-baseline gap-2 rounded px-1 py-1 text-left hover:bg-slate-800 phone:min-h-11 phone:items-center"><span class="inline-block h-2 w-2 shrink-0 rounded-full ${dot[x.tone] || dot.neutral}" aria-hidden="true"></span><span class="min-w-0 flex-1 break-words ${x.tone === 'red' ? 'text-rose-200' : x.tone === 'amber' ? 'text-amber-200' : 'text-slate-200'}">${esc(x.text)}</span><span class="shrink-0 tabular-nums text-[11px] text-slate-500">${esc(at(x.t))}</span></button></li>`).join('')}</ul>`
      : '<p class="px-1 py-2 text-slate-500">None yet. A job queued, failed or done while the page is open is listed here.</p>'));
}
const BELL_SIGN = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M4 11.5V7.2a4 4 0 0 1 8 0v4.3l1.2 1.3H2.8z"/><path d="M6.6 14.2a1.5 1.5 0 0 0 2.8 0" stroke-linecap="round"/></svg>';
function setBell(open) {
  bellOpen = open;
  if (open && bell.length) {
    bellSeen = bell[0].t;
    try { localStorage.setItem(BELL_KEY + '.seen', String(bellSeen)); } catch (e) { /* kept for this page only */ }
  }
  renderBell();
}
// One state of the stream after another: the changes the kinds chosen give, all to the bell, and as toasts those
// that give one; after the stream was away, one toast for all of these that came meanwhile.
function notify(prev, next) {
  const list = pickNotices(noticesOf(prev, next), noticeKinds);
  const back = away;
  away = false;
  if (!list.length) return;
  bell = bellAfter(bell, list);
  try { localStorage.setItem(BELL_KEY, JSON.stringify(bell)); } catch (e) { /* kept for this page only */ }
  renderBell();
  const shown = list.filter(toastable);
  if (!shown.length) return;
  for (const n of back ? [awaySummary(shown)] : groupNotices(shown)) showToast(n);
}
document.addEventListener('change', (e) => {
  const k = e.target.closest('[data-notice-kind]');
  if (k) setNoticeKind(k.dataset.noticeKind, k.checked);
});
renderBell();

// ---- the notifications of this browser (#158): Settings → Notifications turns them on and off. The page added to a
// phone's home screen, or a browser on a desk, is subscribed, each by itself, at its own push service, and the server
// keeps the address; the watcher's push then wakes the service worker (sw.js), with the page closed too. iOS asks for the
// permission only in the tap itself, so the worker and the key are ready before it, and nothing is awaited before. ----
let pushState = null;   // what the section knows: {key, writable, error, trouble, reg, sub, saved}; null until it is loaded
let pushNote = '', pushTap = 0;   // pushTap: the last tap on a button, whose result is the one that counts
let pushGen = 0;   // the last load or end of a tap: what a load found before it is dropped. A load never drops a tap's
const PUSH_KEY = 'bosun-web.push';   // kept while notifications are turned on here: one lost is then made again
let healed = Promise.resolve();   // the page's own mending at its load, which the section waits for
// What this browser has of it.
function pushHere() {
  const ua = navigator.userAgent || '';
  return { here: 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window, secure: !!window.isSecureContext,
    phone: /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1),   // an iPad says it is a Mac
    standalone: window.matchMedia('(display-mode: standalone)').matches,
    touch: window.matchMedia('(pointer: coarse) and (hover: none)').matches };   // a phone or a tablet, Android's too
}
function pushView() {
  const h = pushHere(), p = pushState;
  return { ...h, permission: h.here ? Notification.permission : null, loaded: !!p, key: !!(p && p.key), writable: !!(p && p.writable),
    error: (p && p.error) || null, trouble: (p && p.trouble) || null, subscribed: !!(p && p.sub), saved: p && p.sub ? !!p.saved : null };
}
// What the section says, and which of its buttons it has.
function pushStatus(p) {
  const no = (text) => ({ text, on: false, off: false });
  if (!p.secure) return no('Not here: this page is open over plain HTTP, and a browser gives notifications only to a page over HTTPS. Open it at its https address and turn them on there.');
  if (!p.here && p.phone && !p.standalone) return no('On an iPhone or iPad, the notifications are those of the app on the home screen: with this page open at its HTTPS address, choose Share, then Add to Home Screen, open it from there, and turn them on in it (iOS 16.4 or later).');
  if (!p.here) return no('This browser, or its private window, gives a page no push notifications. Open this page in a window that is not private, or in another browser.');
  if (p.permission === 'denied') return no('Notifications are refused for this page. Allow them in this browser\'s settings for the site, or in the phone\'s settings (on an iPhone: Settings, Notifications, Bosun), then open this section again.');
  if (!p.loaded) return no('Loading…');
  if (p.trouble) return { ...no(p.trouble), off: p.subscribed };
  if (p.error) return { ...no('The server cannot send notifications: ' + p.error + '.'), off: p.subscribed };
  if (p.subscribed && p.saved) return { text: 'On in this browser. Each row that comes into Waits for you gives one notification, with the page closed too.', on: false, off: true };
  if (!p.writable) return { ...no('Read-only: there is no BOSUN_WEB_TOKEN in ~/.config/bosun/web.env on the server. Set one there to turn notifications on from this page.'), off: p.subscribed };
  if (p.subscribed) return { text: 'This browser is subscribed, but the server has not said that it keeps the subscription: turn them on again.', on: true, off: true };
  return { text: 'Off in this browser.', on: true, off: false };
}
function keyBytes(key) {
  return Uint8Array.from(atob(key.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
}
// Whether a subscription was made with this key of the server's: with another, no push of ours would be taken.
function sameKey(sub, key) {
  const a = sub.options && sub.options.applicationServerKey;
  if (!a) return false;
  const x = new Uint8Array(a), y = keyBytes(key);
  return x.length === y.length && x.every((v, i) => v === y[i]);
}
// Give the server a subscription's address: null where it keeps it, else why not.
async function savePush(sub, token) {
  const r = await ask('POST', '/api/push/subscribe', token, { endpoint: sub.endpoint });
  if (r.status === 401) { try { localStorage.removeItem(TOKEN_KEY); } catch (e) { /* nothing kept */ } }   // asked again; what the tap said stays
  return r.ok ? null : r.error;
}
// All that the tap needs, made ready while the section is shown.
async function loadPush() {
  if (!pushHere().here) { renderPush(); return; }
  const gen = ++pushGen, p = {};
  await healed;
  try { Object.assign(p, await (await fetch('/api/push')).json()); } catch (e) { p.trouble = 'The server did not answer. Open this section again.'; }
  if (p.key) {
    try {
      await navigator.serviceWorker.register('/sw.js');
      p.reg = await navigator.serviceWorker.ready;
      const sub = await p.reg.pushManager.getSubscription();
      if (sub && sameKey(sub, p.key)) {
        p.sub = sub;
        if (p.writable && trusted()) p.saved = await savePush(sub, storedToken()) === null;
      }
    } catch (e) { p.trouble = 'This browser could not start the page\'s service worker, which shows the notifications. Open this section again.'; }
  }
  if (gen !== pushGen) return;
  pushState = p;
  renderPush();
}
async function subscribePush(reg, key) {
  return reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) });
}
// At the page's load, quietly: the server is given this browser's subscription again, so that a lost file heals; and
// where they were turned on here and the subscription is gone, or is of another key, a new one is made. Turn off ends that.
async function healPush() {
  try {
    if (!pushHere().here || Notification.permission !== 'granted') return;
    await known;
    if (!trusted()) return;
    const on = localStorage.getItem(PUSH_KEY) !== null;
    let reg = await navigator.serviceWorker.getRegistration('/');
    let sub = reg ? await reg.pushManager.getSubscription() : null;
    if (!sub && !on) return;
    const d = await (await fetch('/api/push')).json();
    if (!d.key) return;
    if (sub && !sameKey(sub, d.key)) { if (!on) return; await sub.unsubscribe(); sub = null; }
    if (!sub) {
      if (!reg) { await navigator.serviceWorker.register('/sw.js'); reg = await navigator.serviceWorker.ready; }
      sub = await subscribePush(reg, d.key);
    }
    if (await savePush(sub, storedToken()) === null) localStorage.setItem(PUSH_KEY, '1');
  } catch (e) { /* the section says what is wrong, where it is opened */ }
}
// The tap on Turn on. It asks for the permission at once: after an await, iOS no longer takes it as the tap's.
function turnOnPush() {
  const t = $('token') ? $('token').value.trim() : storedToken(), p = pushState;
  if (!t && !owner) { pushNote = 'The token is needed to turn notifications on.'; renderPush(); return; }
  if (!p || !p.key || !p.reg) { pushNote = 'This page is not ready yet: try again in a moment.'; renderPush(); loadPush(); return; }
  finishPush(Notification.requestPermission(), p, t);
}
async function finishPush(asked, was, token) {
  const tap = ++pushTap, p = { ...was };
  pushGen++;
  pushNote = 'Turning on…';
  renderPush();
  let note = '';
  try {
    if (await asked !== 'granted') note = 'Not turned on: the permission was not given.';
    else {
      const old = await p.reg.pushManager.getSubscription();
      if (old && !sameKey(old, p.key)) await old.unsubscribe();
      p.sub = await subscribePush(p.reg, p.key);
      const why = await savePush(p.sub, token);
      p.saved = why === null;
      if (p.saved) { keepToken(token); try { localStorage.setItem(PUSH_KEY, '1'); } catch (e) { /* not made again by itself */ } }
      else note = `Not turned on: ${why}.`;
    }
  } catch (e) { note = 'Not turned on: the browser could not subscribe at its push service.'; }
  if (tap !== pushTap) return;   // tapped again meanwhile
  pushGen++;
  pushState = p; pushNote = note;
  renderPush();
}
// Turn off: in this browser alone. Its push service then says the address is gone, and the watcher removes it.
async function turnOffPush() {
  const p = pushState;
  if (!p || !p.sub) return;
  pushTap++;
  let was = null;   // the mark goes first: were the page closed before the browser answers, its next load would turn them on again
  try { was = localStorage.getItem(PUSH_KEY); localStorage.removeItem(PUSH_KEY); } catch (e) { /* nothing kept */ }
  try {
    await p.sub.unsubscribe();
    pushState = { ...p, sub: null, saved: null }; pushNote = '';
  } catch (e) {
    pushNote = 'Not turned off: the browser refused. Try again.';
    try { if (was !== null) localStorage.setItem(PUSH_KEY, was); } catch (err) { /* nothing kept */ }
  }
  pushGen++;
  renderPush();
}
function renderPush() {
  const el = $('settings-notifications');
  if (!el) return;
  const v = pushView(), s = pushStatus(v);
  const field = 'rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none';
  const token = s.on && !trusted() ? `<label data-key="token" class="mt-3 flex flex-wrap items-center gap-3"><span class="text-slate-400">Token</span><input id="token" type="password" autocomplete="off" placeholder="BOSUN_WEB_TOKEN of web.env" class="w-64 ${field}"><span class="text-[11px] text-slate-500">asked once, kept in this browser</span></label>` : '';
  morph(el, `<div data-key="push" class="max-w-2xl rounded-lg border border-slate-800 bg-slate-900 p-3">
    <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-500">Notifications</h2>
    <p class="mt-1 text-[11px] text-slate-500">A row that comes into Waits for you gives a notification with its label and its one line, and a click on it opens the row. Each browser is turned on by itself, on a desk or a phone, and each gets every notification. The words are fetched from this page: the browser's push service is told only that something happened.</p>
    <p data-key="status" class="mt-3 text-slate-300">${esc(s.text)}</p>${token}
    <div data-key="buttons" class="mt-3 flex flex-wrap items-center gap-2">${s.on ? '<button type="button" data-key="on" data-push-on class="rounded bg-sky-700 px-3 py-1 text-slate-100 hover:bg-sky-600 phone:min-h-11">Turn on notifications</button>' : ''}${s.off ? '<button type="button" data-key="off" data-push-off class="rounded border border-slate-700 px-3 py-1 text-slate-200 hover:bg-slate-800 phone:min-h-11">Turn off</button>' : ''}</div>
    <p data-key="note" class="mt-3 text-[11px] text-slate-300">${esc(pushNote)}</p></div>`);
}
document.addEventListener('click', (e) => {
  if (e.target.closest('[data-push-on]')) turnOnPush();
  else if (e.target.closest('[data-push-off]')) turnOffPush();
});
// The pane a word of the service worker names, after a tap on a notification with the page open; null for anything else.
function paneOfWorker(d) {
  return d && typeof d.open === 'string' && /^job\/sessions\/\d+$/.test(d.open) ? d.open : null;
}
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', (e) => { const pane = paneOfWorker(e.data); if (pane) openPane(pane); });
}

// ---- which Bosun runs, and the wb it watches (#122): at the foot of the left panel and on the Settings page. Bosun's
// version links to its commit on GitHub where it names one. An install restarts the server, which then reports its new
// version: a page open from before, whose scripts are the old ones, says once that it should be reloaded. ----
function aboutHtml(a) {
  if (!a) return '';
  const v = a.bosun_url ? `<a href="${esc(a.bosun_url)}" target="_blank" rel="noopener" title="Its commit on GitHub" class="text-sky-400 hover:underline">${esc(a.bosun)}</a>` : esc(a.bosun);
  return `<span>Bosun ${v}</span> · <span title="The watchbill package installed on the server (rpm -q watchbill)">wb ${esc(a.wb || a.wb_note || 'unknown')}</span>`;
}
// The version the page was loaded with, whether it was told of another, and whether this state tells it now.
function updateOf(seen, next) {
  const v = next && next.about && next.about.bosun;
  if (!v) return { ...seen, toast: false };
  if (seen.loaded == null) return { loaded: v, told: false, toast: false };
  const toast = !seen.told && v !== seen.loaded;
  return { loaded: seen.loaded, told: seen.told || toast, toast };
}
let update = {};
function renderAbout() {
  const h = aboutHtml(state && state.about);
  for (const el of [$('about'), $('settings-about')]) if (el && el.innerHTML !== h) el.innerHTML = h;
}

// ---- a person's long-running jobs (#143): outside the slots, under the person's jobs, in IT's machines view, and a
// pinned one in the header, green while it runs and grey when not. Any job may be pinned: no tool is a case of its own.
// Stop runs bosun stop l:<user>:<label> on the server, Pin and Unpin write their record; each with the token. ----
// Each person's together, by the person and then the label.
function longList(list) {
  return (list || []).slice().sort((a, b) => a.user < b.user ? -1 : a.user > b.user ? 1 : a.label < b.label ? -1 : a.label > b.label ? 1 : 0);
}
function cpuText(s) {
  return s == null ? '' : dur(s);
}
// The pane of a long-running job, long/<user>/<label>: its user and label; null for another.
function longOfPane(p) {
  const m = /^long\/([A-Za-z0-9_-][A-Za-z0-9._-]*)\/([A-Za-z0-9_-][A-Za-z0-9._-]*)$/.exec(p || '');
  return m ? { user: m[1], label: m[2] } : null;
}
const longOf = (key) => { const o = longOfPane(key); return o && (state.long || []).find((j) => j.user === o.user && j.label === o.label); };
// The pinned jobs, as the header shows them: a mark each, its title the label and the state.
function pinMarks(list) {
  return longList(list).filter((j) => j.pinned).map((j) => ({ key: `long/${j.user}/${j.label}`, user: j.user, label: j.label,
    running: !!j.running, title: `${j.label}: ${j.running ? 'running' : 'not running'}` }));
}
// A pinned job's mark, 16 px: a terminal with its prompt, green while it runs, grey and faint when not.
function pinIcon(running) {
  const c = running ? '#34d399' : '#64748b';
  return `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" style="color:${c}${running ? '' : ';opacity:0.6'}" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">` +
    '<rect x="1.8" y="2.6" width="12.4" height="10.8" rx="2"/><path d="M4.8 6.4l2 1.6-2 1.6M8.6 10h2.6"/></svg>';
}
function renderPins() {
  const el = $('pins');
  if (!el || !state) return;
  morph(el, pinMarks(state.long).map((m) => `<button type="button" data-long="${esc(m.key.slice(5))}" data-key="${esc(m.key)}" aria-controls="pane" aria-label="${esc(m.title)}" title="${esc(m.title)}" class="relative flex h-11 w-11 shrink-0 items-center justify-center rounded hover:bg-slate-800">${pinIcon(m.running)}</button>`).join(''));
}
const LONG = '#34d399';
const longState = (j) => j.running ? pill('running', 'bg-slate-800 text-slate-300') : pill('not running', 'bg-slate-800 text-slate-400');
// Its Pin or Unpin, and its Stop while it runs: only where the server has a token set.
function longButtons(j) {
  if (!(state && state.stop)) return '';
  const key = `long/${j.user}/${j.label}`;
  return `<span class="flex items-center justify-end gap-2"><button type="button" data-long-pin="${j.pinned ? 'unpin' : 'pin'}" data-long-key="${esc(key)}" title="${j.pinned ? 'Take it out of the header' : 'Show it in the header'}" class="rounded border border-slate-700 px-1.5 text-[11px] leading-5 text-slate-300 hover:bg-slate-800 max-md:min-h-11 max-md:px-3">${j.pinned ? 'Unpin' : 'Pin'}</button>` +
    (j.running ? `<button type="button" data-stop="${esc(key)}" data-where="running" title="Stop it" class="rounded border border-rose-900 px-1.5 text-[11px] leading-5 text-rose-300 hover:bg-rose-950 max-md:min-h-11 max-md:px-3">Stop</button>` : '') + '</span>';
}
// Under Running: each person's long-running jobs, the label, since when, the backend, memory and CPU used, running or not.
function longTable(list) {
  const head = ['Kind', 'Long-running', 'Since', 'Backend', 'Memory', 'CPU', 'State', ''], n = columnsOf(head);
  const words = filter.q ? filter.q.toLowerCase().split(/\s+/).filter(Boolean) : [];
  const rows = longList(list).filter((j) => words.every((w) => `${j.label} ${j.user} ${j.cmd} long`.toLowerCase().includes(w)))
    .map((j) => { const key = `${j.user}/${j.label}`;
      return `<tr data-long="${esc(key)}" data-key="long/${esc(key)}" class="anim-in cursor-pointer hover:bg-slate-800/60${key === longKey ? ' bg-slate-800' : ''} max-md:h-11">${[
        `<span class="rounded border px-1.5 py-0.5 text-[11px]" style="border-color:${LONG};color:${LONG}">long</span>`,
        `<span class="text-slate-100">${esc(j.label)}</span> <span class="text-xs text-slate-500">${esc(j.user)}</span>${j.pinned ? ' <span class="text-[11px] text-slate-500">pinned</span>' : ''}`,
        `<span title="since ${esc(at(j.start))}">${esc(at(j.start))}</span>`, esc(j.backend || ''),
        `<span class="tabular-nums">${memText(j.rss)}</span>`, `<span class="tabular-nums">${cpuText(j.cpu)}</span>`,
        longState(j), longButtons(j)].map((c, i) => `<td class="${TD}${narrowCell(n, i)}">${c}</td>`).join('')}</tr>`; });
  if (!rows.length) return '';
  return h3(`Long-running (${rows.length})`) + table(head, rows, '', n);
}
// The resources page, IT's view of this host: what runs on it outside the slots, with its memory, and the pool.
function longOutside() {
  const run = longList(state.long).filter((j) => j.running), p = state.long_pool || {};
  const pool = `The pool: ${p.per_person ?? '?'} a person, ${p.total ?? '?'} in all, ${p.memory_gb ?? '?'} GiB each (Settings).`;
  const rows = run.map((j) => `<tr data-long="${esc(j.user + '/' + j.label)}" class="anim-in cursor-pointer hover:bg-slate-800/60">${[
    `<span class="text-slate-100">${esc(j.label)}</span> <span class="text-xs text-slate-500">${esc(j.user)}</span>`, esc(j.backend || ''),
    `<span class="tabular-nums">${memText(j.rss)}</span>`, `<span class="tabular-nums">${cpuText(j.cpu)}</span>`].map((c) => `<td class="${TD}">${c}</td>`).join('')}</tr>`);
  return `<div class="mb-3 rounded-lg border border-slate-800 bg-slate-900 p-3"><div class="text-sm font-semibold text-slate-100">Outside the slots</div>
    <p class="mb-2 text-[11px] text-slate-500">Long-running jobs of people, on this host: they take no slot of a queue. ${esc(pool)}</p>
    ${table(['Long-running', 'Backend', 'Memory', 'CPU'], rows, 'None runs.')}</div>`;
}
let longNote = '', longBusy = false;
function renderLongPane() {
  if (!state) return;
  const j = longOf('long/' + longKey);
  if (!j) { morph($('pane'), closeBar('') + '<p class="text-slate-500">No such long-running job.</p>'); return; }
  const rows = [['Person', esc(j.user)], ['State', longState(j)], ['Since', esc(at(j.start))], ['Backend', esc(j.backend || '')],
    ['Memory', j.running ? `${memText(j.rss)} <span class="text-slate-500">of ${esc((state.long_pool || {}).memory_gb ?? '?')} GiB</span>` : ''],
    ['CPU', cpuText(j.cpu)], ['Command', `<code class="text-xs">${esc(j.cmd)}</code>`], ['Folder', `<code class="text-xs">${esc(j.cwd || '')}</code>`],
    ['Unit', `<code class="text-xs">${esc(j.unit)}</code>`], ['Output', `<code class="text-xs">${esc(j.log || '')}</code>`],
    ['Header', j.pinned ? 'pinned' : 'not pinned'], ['After a boot', j.restart ? 'started again (--restart)' : 'stays stopped']];
  const token = state.stop && !trusted() ? `<label class="mt-3 flex items-center gap-3"><span class="text-slate-400">Token</span><input id="long-token" type="password" autocomplete="off" placeholder="BOSUN_WEB_TOKEN of web.env" class="w-56 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none"></label>` : '';
  const can = state.stop ? `<div class="mt-5 flex flex-wrap items-center gap-2">${longButtons(j)}</div>${token}`
    : `<p class="mt-5 text-[11px] text-slate-500">Stop, Pin and Unpin need a <code class="text-xs">BOSUN_WEB_TOKEN</code> in <code class="text-xs">~/.config/bosun/web.env</code>; from the command line: <code class="text-xs">bosun stop l:${esc(j.user)}:${esc(j.label)}</code>.</p>`;
  morph($('pane'), closeBar(`<span class="text-base font-semibold text-slate-100">${esc(j.label)}</span> <span class="text-slate-400">long-running · ${esc(j.user)}</span>`) +
    dl(rows) + can + `<p class="mt-3 min-h-[1rem] text-[11px] text-slate-300">${esc(longNote)}</p>`);
}
async function longAct(key, act) {
  const o = longOfPane(key), t = $('long-token') ? $('long-token').value.trim() : storedToken();
  if (!o) return;
  if (!t && !owner) { longNote = 'The token is needed.'; if (longKey) renderLongPane(); else openPane(key); return; }
  if (longBusy) return;
  longBusy = true; longNote = '';
  const r = await ask('POST', '/api/long/' + act, t, o);
  if (r.ok) {
    keepToken(t);
    longNote = r.a.message || 'Done.';
    const j = longOf(key);
    if (j) j.pinned = act === 'pin';   // the next state says the same
  } else {
    if (r.status === 401) forgetToken();
    longNote = 'Not done: ' + r.error;
  }
  longBusy = false;
  if (state) renderTables();
  if (longKey) renderLongPane();
}

// ---- live: the stream reconnects by itself, and is opened again if it closes ----
function connect() {
  const es = new EventSource('/events');
  const dot = $('dot');
  es.onopen = () => { if (away) loadWho(); dot.style.background = '#34d399'; dot.title = 'live'; };
  es.addEventListener('load', (ev) => { newLoads(JSON.parse(ev.data), ev.lastEventId); drawLoads(); });
  es.onmessage = (ev) => {
    const next = JSON.parse(ev.data);
    notify(state, next);
    update = updateOf(update, next);
    if (update.toast) showToast({ kind: 'update', text: 'Bosun was updated: reload', tone: 'amber', reload: true });
    state = next;
    renderAbout();
    skew = state.now - Date.now() / 1000;
    $('updated').textContent = 'updated ' + new Date().toLocaleTimeString([], { hour12: false });
    renderTables();
    if (range !== 24) loadRange(); else { renderCharts(); renderResources(); }
    if (view === 'settings') renderBackends();
    if (detailKey) loadDetail();
    else if (resourceKey) renderResourcePane();
    else if (kpiKey) renderKpiPane();
    else if (longKey) renderLongPane();
  };
  es.onerror = () => {
    away = true;
    dot.style.background = '#f97316'; dot.title = 'reconnecting';
    if (es.readyState === EventSource.CLOSED) { if (!loginGone) loadWho(); es.close(); setTimeout(connect, 3000); }
  };
}
takePairing();   // first of all: its code leaves the address
known = loadWho();   // before healPush, which waits for it
readFilter();
renderFilter();
renderCardMenu();
healed = healPush();   // before fromHash, which may open the section
fromHash();
connect();
