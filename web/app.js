// wbq web: the page. Plain JavaScript; the state comes from /events (Server-Sent Events) and the right pane
// from /api/job/<queue>/<id>. Nothing is fetched from anywhere but this server.
'use strict';

let state = null;      // the last state from the server
let skew = 0;          // the server's clock less this one, in seconds
let range = 24;        // hours shown by the load and memory charts
let ranged = null;     // the samples of a range other than 24 hours
let detailKey = null;  // "<queue>/<id>" of the job in the right pane
let resourceKey = null; // the name of the resource in the right pane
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
const ESTIMATE = 'An estimate: a transcript is matched to a job by its start, and a repeated usage line is counted once.';
const est = (n, more) => n == null ? '' : `<span title="${esc(ESTIMATE + (more ? ' ' + more : ''))}">≈${tok(n)}</span>`;

// ---- colours: data colours are set as attributes, so they hold in any stylesheet ----
const QUEUE = { builds: '#f59e0b', sessions: '#38bdf8', plans: '#a78bfa' };
const GROUP = { feature: '#38bdf8', enhancement: '#34d399', defect: '#fb7185', other: '#f59e0b', all: '#94a3b8' };
const MORE = ['#a78bfa', '#f472b6', '#a3e635', '#2dd4bf', '#e879f9'];
// A label's colour: its own where it has one, else one of MORE by its place among WBQ_SIZES.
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
  return `<svg viewBox="0 0 ${CW} ${h}" class="block w-full" preserveAspectRatio="none">${inner}</svg>`;
}
function lineChart({ xs, series, h = 64, ymax, ref }) {
  if (!xs.length) return frame(h, `<text x="4" y="${h / 2}" fill="#64748b" font-size="11">no samples yet</text>`);
  const x0 = xs[0], x1 = xs[xs.length - 1] || x0 + 1;
  const top = Math.max(ymax ?? 0, ref ?? 0, ...series.flatMap((s) => s.values.filter((v) => v != null))) || 1;
  const X = (x) => ((x - x0) / (x1 - x0 || 1)) * (CW - 2) + 1, Y = (y) => h - 2 - (y / top) * (h - 6);
  let out = '';
  if (ref != null) out += `<line x1="0" x2="${CW}" y1="${Y(ref)}" y2="${Y(ref)}" stroke="#475569" stroke-dasharray="3 3"/>`;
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
      out += `<rect x="${(i * bw + 1).toFixed(1)}" y="${y.toFixed(1)}" width="${Math.max(bw - 2, 1).toFixed(1)}" height="${bh.toFixed(1)}" fill="${s.colour}"><title>${esc(l)} ${esc(s.label)}: ${esc(titles ? titles(v) : v)}</title></rect>`;
    }
  });
  return frame(h, out);
}
function legend(items) {
  return `<div class="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-slate-400">${items.map(([c, l]) =>
    `<span class="inline-flex items-center gap-1"><span class="inline-block h-2 w-2 rounded-sm" style="background:${c}"></span>${esc(l)}</span>`).join('')}</div>`;
}
function card(title, value, body, big = false) {
  return `<div class="rounded-lg border border-slate-800 bg-slate-900 p-3 ${big ? 'ring-1 ring-sky-900' : ''}">
    <div class="flex items-baseline justify-between gap-2"><span class="text-xs uppercase tracking-wider text-slate-500">${esc(title)}</span>
    <span class="${big ? 'text-lg' : 'text-sm'} font-semibold text-slate-100 tabular-nums">${value}</span></div>
    <div class="mt-2">${body}</div></div>`;
}

function renderCharts() {
  // The load and the memory over time are on the resource page (#49); here, the resources as they are now.
  const c = state.charts;
  let html = `<div class="text-xs font-semibold text-slate-400">${esc(state.host)}</div>`;
  html += resourcesCard();

  const t = c.tokens, models = Object.keys(t.models);
  const today = t.days.length ? models.reduce((a, m) => a + t.models[m][t.days.length - 1], 0) : 0;
  html += card('Tokens a day', t.ready ? est(today) + ' <span class="text-xs font-normal text-slate-500">today</span>' : 'reading…',
    barChart({ labels: t.days, stacks: models.map((m) => ({ label: m, values: t.models[m], colour: modelColour(m) })), titles: (v) => '≈' + tok(v) }) +
    legend(models.map((m) => [modelColour(m), m])) +
    `<div class="mt-1 text-[11px] text-slate-500">input, cache writes and output; cache reads apart (${est(t.cache_read.at(-1) || 0)} today)</div>`);

  const mg = c.merged;
  html += card('Merged a day', `${mg.counts.at(-1)} <span class="text-xs font-normal text-slate-500">today</span>`,
    barChart({ labels: mg.days, stacks: [{ label: 'merged', values: mg.counts, colour: '#34d399' }] }));

  const ln = c.lengths || [], counted = ln.filter((x) => x.count);
  const topMed = Math.max(1, ...counted.map((x) => x.median));
  html += card('Median length per label', counted.length ? `${counted.reduce((a, x) => a + x.count, 0)} <span class="text-xs font-normal text-slate-500">sessions</span>` : '–',
    `<div class="space-y-1">${ln.map((x, i) => `<div class="flex items-center gap-2 text-[11px]" title="${esc(x.label)}: median ${esc(dur(x.median) || 'none')} of ${x.count} session${x.count === 1 ? '' : 's'}${x.count && x.count < 3 ? '; the forecast takes the median of all under 3' : ''}">
      <span class="w-20 shrink-0 truncate text-slate-400">${esc(x.label)}</span>
      <span class="h-3 min-w-0 flex-1 rounded-sm bg-slate-800"><span class="block h-full rounded-sm" style="width:${x.count ? Math.max(2, (x.median / topMed) * 100).toFixed(1) : 0}%;background:${groupColour(x.label, i)}"></span></span>
      <span class="w-20 shrink-0 text-right tabular-nums text-slate-300">${x.count ? esc(dur(x.median)) + ' <span class="text-slate-500">· ' + x.count + '</span>' : '<span class="text-slate-600">none</span>'}</span></div>`).join('')}</div>` +
    `<div class="mt-1 text-[11px] text-slate-500">the median and the number of sessions of each label (5 minutes or more), from the watcher's log</div>`);

  const all = ln.reduce((a, x) => a + x.total, 0);
  html += card('Session time by label', all ? `${(all / 3600).toFixed(1)} <span class="text-xs font-normal text-slate-500">hours</span>` : '–',
    `<div class="flex items-center gap-3">${pie(ln.map((x, i) => ({ value: x.total, colour: groupColour(x.label, i), title: `${x.label}: ${pct(x.total, all)}, ${(x.total / 3600).toFixed(1)}h` })))}
      <div class="space-y-0.5 text-[11px]">${ln.map((x, i) => `<div class="flex items-center gap-1.5"><span class="inline-block h-2 w-2 rounded-sm" style="background:${groupColour(x.label, i)}"></span><span class="text-slate-400">${esc(x.label)}</span><span class="tabular-nums text-slate-300">${all ? pct(x.total, all) : ''}</span><span class="tabular-nums text-slate-500">${x.total ? (x.total / 3600).toFixed(1) + 'h' : ''}</span></div>`).join('')}</div></div>` +
    `<div class="mt-1 text-[11px] text-slate-500">each label's share of all session time</div>`);

  const wt = c.waits, open = wt.open.map((w) => `#${w.issue} ${dur(now() - w.from)}`).join(', ');
  html += card('Waiting for a person', wt.open.length ? `${wt.open.length} <span class="text-xs font-normal text-slate-500">waiting</span>` : '0',
    barChart({ labels: wt.days, stacks: [{ label: 'hours waited', values: wt.hours, colour: '#f59e0b' }], titles: (v) => v.toFixed(1) + 'h' }) +
    `<div class="mt-1 text-[11px] text-slate-500">${open ? 'now: ' + esc(open) : 'hours a day from "waits for the owner" to the next start'}</div>`);

  html += defectsCard(c.quality) + stopsCard(c.quality);
  $('charts').innerHTML = html;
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
    stacks.map((s) => s.values[i] ? `<button type="button" data-kpi="${esc(key(i, s))}" class="block w-full cursor-pointer hover:opacity-80" style="height:${(s.values[i] / top * h).toFixed(1)}px;background:${s.colour}" title="${esc(l)}, ${esc(s.label)}: ${s.values[i]}"></button>` : '').join('')}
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
  return card('Defects by release found in', n ? `${n} <span class="text-xs font-normal text-slate-500">defects</span>` : '–', body +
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
  return card('Stops for a person', `${all} <span class="text-xs font-normal text-slate-500">during the build</span>`, table_ + bars +
    `<div class="mt-1 text-[11px] text-slate-500">from ${esc(day(r.log) || 'now')} in the watcher's log (starts, waits); the comments of ${esc(r.comments_from)} on${
      r.comments ? ` (from ${esc(day(r.comments))})` : ''}; the plans' records${r.plans ? ` from ${esc(day(r.plans))}` : ''}. A start before those is not seen.</div>`);
}
function renderKpiPane() {
  const q = state && state.charts.quality, ns = (q && q.lists[kpiKey]) || [];
  const [kind, a, b] = kpiKey.split('/');
  const title = kind === 'defects' ? `Defects found in ${a}, ${b}` : kind === 'stops' ? `Stops by the ${b}, ${a}` : `Pieces of ${a}`;
  $('pane').innerHTML = closeBar(`<span class="text-base font-semibold text-slate-100">${esc(title)}</span> <span class="text-slate-500">${ns.length}</span>`) +
    (ns.length ? `<ul class="space-y-1">${ns.map((n) => `<li class="flex gap-2"><a href="https://github.com/${esc(state.repo)}/issues/${n}" target="_blank" rel="noopener" class="w-14 shrink-0 text-sky-400 hover:underline">#${n}</a><span class="min-w-0 break-words text-slate-200">${esc(q.titles[n] || '')}</span></li>`).join('')}</ul>`
      : '<p class="text-slate-500">No issue.</p>');
}
// ---- resources ----
const res = (name) => (state.resources || []).find((r) => r.name === name);
const RES_COLOUR = { memory: '#34d399', cores: '#38bdf8', claude: '#e8825f', ...QUEUE, gpu: '#a3e635', hil: '#f472b6', ollama: '#e2e8f0' };
const resColour = (n) => RES_COLOUR[n] || '#94a3b8';
const resOpen = (n) => `resource/${n}` === paneKey();
// A resource's one line: what is held of it against its capacity.
function resLine(r) {
  if (r.kind === 'host') return `${fmtNum(r.declared)}/${fmtNum(r.capacity)} ${r.unit}` + (r.use != null ? ` <span class="text-slate-500">· ${r.name === 'cores' ? 'load ' + r.use.toFixed(2) : fmtNum(r.use) + ' used'}</span>` : '');   // load: the 5-minute average
  if (r.kind === 'claude') return ['five_hour', 'seven_day'].map((w) => `${w === 'five_hour' ? '5h' : '7d'} ${pctOf(r[w])}`).join(' · ');
  return `${r.holders.length}/${r.capacity ?? '?'}`;
}
const unitOf = (r, n) => r.unit === 'cores' && n === 1 ? 'core' : r.unit;
const fmtNum = (v) => v == null ? '?' : Number.isInteger(v) ? String(v) : v.toFixed(1);
const pctOf = (w) => w && w.used != null ? `${Math.round(w.used)}%` : w && w.reset ? 'reset' : '–';
function claudeTitle(r) {
  const src = r.source === 'plan' ? "the plan's own usage, as Claude Code's status line gives it" : 'tokens against the budget of the settings';
  return ['five_hour', 'seven_day'].map((w) => { const x = r[w] || {};
    return `${w === 'five_hour' ? '5 hours' : '7 days'}: ${pctOf(x)}${x.resets_at ? ', resets ' + at(x.resets_at) : ''}${x.as_of ? ' (as of ' + at(x.as_of) + ')' : ''}`; }).join('\n') + '\nFrom ' + src + '.';
}
// The resources of the left column: one line each, and for each queue a box per slot; a click opens the resource.
// A resource over its threshold: a "!" in a yellow badge, red at or past 100 %, its tooltip what is over and by how
// much. A warning only shows; it starts and stops nothing.
function badge(w) {
  if (!w) return '';
  const red = w.level === 'over';
  return `<span title="${esc(w.text)}" aria-label="${esc(w.text)}" role="img" class="ml-1 inline-flex h-3.5 w-3.5 shrink-0 cursor-help items-center justify-center rounded-full align-middle text-[10px] font-bold leading-none ${red ? 'bg-red-500 text-white' : 'bg-yellow-400 text-slate-950'}">!</span>`;
}
// The resources of the left column: memory, cores and Claude a line each, then each queue's slots as boxes in two
// columns; a click opens the resource, or the job of a box.
function resourcesCard() {
  const rows = (state.resources || []).map((r) => {
    const head = `<div data-resource="${esc(r.name)}" title="${esc(r.kind === 'claude' ? claudeTitle(r) : r.title)}" class="flex cursor-pointer items-baseline justify-between gap-2 rounded px-1 text-[11px] hover:bg-slate-800${resOpen(r.name) ? ' bg-slate-800 ring-1 ring-slate-600' : ''}">
      <span class="text-slate-400"><span style="color:${resColour(r.name)}">●</span> ${esc(r.kind === 'slots' ? r.name : r.title)}${badge(r.warning)}</span><span class="tabular-nums text-slate-300">${resLine(r)}</span></div>`;
    return r.kind === 'slots' ? `<div>${head}<div class="mt-0.5 grid grid-cols-2 gap-1.5">${slotBoxes(r)}</div></div>` : head;
  });
  return `<div class="rounded-lg border border-slate-800 bg-slate-900 p-3">
    <a href="#resources" title="The resource page" class="text-xs uppercase tracking-wider text-slate-500 hover:text-slate-300 hover:underline">Resources</a>
    <div class="mt-2 space-y-1.5">${rows.join('')}</div></div>`;
}
// A queue's slots, one box per slot (tsp -S), two to a row: a running job holds one, with its icons, id and label, and the box fills
// from the left as the job goes on, against its median; past its median it is full and orange. An empty box is free.
function slotBoxes(r) {
  const q = r.name, jobs = state.running.filter((j) => j.queue === q), n = Math.max(r.capacity ?? 0, jobs.length);
  const boxes = Array.from({ length: n }, (_, i) => {
    const j = jobs[i];
    if (!j) return `<div class="flex h-9 min-w-0 items-center justify-center rounded border border-dashed border-slate-700 text-[11px] text-slate-600">free</div>`;
    const key = `${j.queue}/${j.id}`, text = `${ID[q]}${j.id} ${j.label}`, b = j.box || {};
    return `<div data-job="${esc(key)}" data-box="${j.start ?? ''}" data-median="${b.median ?? ''}" data-colour="${QUEUE[q]}" data-text="${esc(text)}" title="${esc(text)}" class="flex h-9 min-w-0 cursor-pointer items-center gap-1.5 hover:brightness-125 rounded border px-2 text-xs text-slate-100${key === detailKey ? ' ring-1 ring-slate-300' : ''}" style="border-color:${QUEUE[q]};background:${boxFill(QUEUE[q], b.fill, b.over)}">${icons(j)}<span class="min-w-0 truncate" style="text-shadow:0 0 3px #020617,0 0 1px #020617">${esc(text)}</span></div>`;
  });
  return boxes.join('') || '<span class="col-span-2 text-[11px] text-slate-600">no slot</span>';
}
// The fill of a box: the queue's colour, strong (about 56 %), up to how far the job is, and faint (8 %) after, so that
// it is seen at a glance how far the job is; orange when over. The text has a shadow to read over both.
function boxFill(colour, f, over) {
  if (f == null) return colour + '26';
  const p = (Math.min(1, f) * 100).toFixed(1);
  return over ? '#f97316a6' : `linear-gradient(to right, ${colour}8f ${p}%, ${colour}14 ${p}%)`;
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
  return `<svg viewBox="0 0 ${2 * c} ${2 * c}" class="h-24 w-24 shrink-0">${out}</svg>`;
}

// ---- tables ----
const TH = 'px-2 py-1.5 text-left text-[11px] font-semibold uppercase tracking-wider text-slate-500';
const TD = 'px-2 py-1.5 align-middle';
function table(head, rows, empty) {
  if (!rows.length) return `<div class="rounded-lg border border-slate-800 px-3 py-2 text-slate-500">${esc(empty)}</div>`;
  return `<div class="overflow-hidden rounded-lg border border-slate-800"><table class="w-full border-collapse">
    <thead class="bg-slate-900"><tr>${head.map((h) => `<th class="${TH}">${esc(h)}</th>`).join('')}</tr></thead>
    <tbody class="divide-y divide-slate-800">${rows.join('')}</tbody></table></div>`;
}
function tr(key, cells, sub) {
  const sel = key === detailKey ? ' bg-slate-800' : sub ? ' bg-slate-900/50' : '';
  return `<tr data-job="${esc(key)}"${sub ? ` data-parent="${esc(sub)}"` : ''} class="cursor-pointer hover:bg-slate-800/60${sel}">${cells.map((c) => `<td class="${TD}">${c}</td>`).join('')}</tr>`;
}
const ID = { builds: 'b', sessions: 's', plans: 'p' };
const name = (j) => `<span class="text-slate-100">${esc(j.label)}</span> <span class="text-xs text-slate-500">${ID[j.queue] || ''}${j.id}</span>`;
const pill = (text, cls) => `<span class="rounded px-1.5 py-0.5 text-[11px] ${cls}">${esc(text)}</span>`;
function outcomePill(j) {
  const o = j.outcome || (j.exit === '0' ? 'done' : j.exit != null ? `failed(${j.exit})` : '');
  const bad = j.exit && j.exit !== '0';
  return o ? pill(o, bad ? 'bg-rose-950 text-rose-300' : 'bg-slate-800 text-slate-300') : '';
}
const prLink = (pr) => pr ? `<a href="${esc(pr.url)}" target="_blank" rel="noopener" class="text-sky-400 hover:underline">#${pr.number}</a> <span class="text-[11px] text-slate-500">${esc(pr.state.toLowerCase())}</span>` : '';

function progress(j) {
  if (!j.median) return '';
  return `<div class="h-1.5 w-32 overflow-hidden rounded bg-slate-800"><div data-bar="${j.start}" data-median="${j.median}" class="h-full rounded"></div></div>`;
}
const KIND = { sessions: 'session', plans: 'plan', builds: 'build', held: 'session' };
const kindTag = (q) => `<span class="rounded border px-1.5 py-0.5 text-[11px]" style="border-color:${QUEUE[q === 'held' ? 'sessions' : q]};color:${QUEUE[q === 'held' ? 'sessions' : q]}">${KIND[q]}</span>`;
// ---- a session's builds under it: the server nests them (server.py's nest), the page folds them ----
// A session or planner round is a row, and the builds it started are indented rows under it, in its group whatever
// their own state; a chevron on its row folds them. A running one's are open, a finished one's folded, until the
// chevron is clicked: that choice is kept in this browser, per run.
const NEST_KEY = 'wbq-web.nested';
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
// The rows of a group to show, under the filter: as server.py's shown, a row shows where it matches, and a session
// also where one of its builds does, above the builds that match. Such a session is open, whatever its fold, so that
// the build that matched is seen. Gives the rows, how many match, and how many there are.
function arrange(group, byKey) {
  const out = [];
  let hits = 0, all = 0;
  for (const e of (state.nest || {})[group] || []) {
    const top = byKey.get(e.key);
    if (!top) continue;
    const keep = (x) => shows(x.j, group === 'history');
    const kids = e.builds.map((k) => byKey.get(k)).filter(Boolean), ks = kids.filter(keep), self = keep(top);
    all += 1 + kids.length;
    hits += (self ? 1 : 0) + ks.length;
    if (!self && !ks.length) continue;
    const forced = !self, open = forced || (e.key in nestChoice ? nestChoice[e.key] : e.open);
    out.push({ ...top, key: e.key, kids: kids.length, open, forced });
    if (open) for (const c of ks) out.push({ ...c, key: `${c.j.queue}/${c.j.id}`, parent: e.key });
  }
  return { rows: out, hits, all };
}
const CHEVRON = '<svg viewBox="0 0 16 16" class="h-3 w-3 transition-transform" aria-hidden="true"><path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>';
// The activity's cell: a session's chevron and how many builds it has, a build indented under its session.
function activity(x) {
  const j = x.j;
  if (x.parent) return `<span class="pl-5 text-slate-600" aria-hidden="true">└ </span>${name(j)}`;
  if (!x.kids) return `<span class="inline-block w-4"></span>${name(j)}`;
  const n = `${x.kids} build${x.kids === 1 ? '' : 's'}`;
  const chev = `<span class="inline-flex" style="${x.open ? '' : 'transform:rotate(-90deg)'}">${CHEVRON}</span>`;
  const btn = x.forced
    ? `<span title="Open: a build of it matches the filter" class="mr-1 inline-flex align-middle text-slate-600">${chev}</span>`
    : `<button type="button" data-nest="${esc(x.key)}" data-open="${x.open}" aria-expanded="${x.open}" title="${x.open ? 'Fold' : 'Show'} its ${n}" class="mr-1 inline-flex align-middle rounded text-slate-500 hover:bg-slate-700 hover:text-slate-200">${chev}</button>`;
  return `${btn}${name(j)} <span class="whitespace-nowrap text-[11px] text-slate-500">· ${n}</span>`;
}
const since = (t) => `<span data-since="${t}" class="tabular-nums"></span>`;
// The cells of a row in each group. A build under a session is in its session's group, and may be in another state
// than the group's: it says its own (a finished build in Running, a running one in History).
function runningCells(x) {
  const j = x.j, head = [kindTag(j.queue), activity(x), icons(j)];
  if (x.where === 'history') return head.concat([`<span class="tabular-nums">${dur(j.run ?? (j.end - j.start))}</span>`, '', j.end ? 'ended ' + at(j.end) : '', outcomePill(j)]);
  if (x.where === 'queued') return head.concat([`waited ${since(j.enqueued)}`, '', '', pill('queued', 'bg-slate-800 text-slate-400')]);
  return head.concat([since(j.start), progress(j),
    j.eta ? (j.over ? '<span class="text-orange-400">over its median</span>' : '~' + at(j.eta)) : '',
    j.state === 'stalled' ? pill('stalled', 'bg-orange-950 text-orange-300') : (j.window === false ? pill('no window', 'bg-slate-800 text-slate-400') : '')]);
}
function queuedCells(x) {
  const j = x.j, head = [kindTag(j.queue), activity(x), icons(j)];
  if (x.where === 'running') return head.concat([`running ${since(j.start)}`, '']);
  if (x.where === 'history') return head.concat([outcomePill(j), '']);
  return head.concat([`waited ${since(j.enqueued)}`, j.eta ? `~${at(j.eta_start)} → ~${at(j.eta)}` : '']);
}
function historyCells(x) {
  const j = x.j, head = [kindTag(j.queue), activity(x), icons(j)];
  if (x.where === 'running') return head.concat(['', since(j.start), pill('running', 'bg-sky-950 text-sky-300'), '', '']);
  if (x.where === 'queued') return head.concat(['', '', pill('queued', 'bg-slate-800 text-slate-400'), '', '']);
  return head.concat([at(j.end), `<span class="tabular-nums">${dur(j.run ?? (j.end - j.start))}</span>`, outcomePill(j),
    j.tokens != null ? `<span class="tabular-nums">${est(j.tokens, `Cache reads ≈${tok(j.cache_read)}.`)}</span>` : '', prLink(j.pr)]);
}
function renderTables() {
  const s = state, byKey = rowsByKey(s);
  const run = arrange('running', byKey);
  $('running').innerHTML = table(['Kind', 'Activity', 'Needs', 'Time', 'Of its median', 'ETA', ''],
    run.rows.map((x) => tr(x.key, runningCells(x), x.parent)), empty('Nothing runs.', run.all));

  const que = arrange('queued', byKey), hel = s.held.filter((j) => shows({ ...j, queue: 'held' }));
  const h = hel.map((j) => tr(`held/${j.issue}`, [
    kindTag('held'), `<span class="inline-block w-4"></span><span class="text-slate-100">${esc(j.label)}</span>`, icons({ icons: ['claude'] }),
    pill('held', 'bg-slate-800 text-slate-400') + ' after ' + j.blockers.map((b) => '#' + b).join(', '), j.start ? `~${at(j.start)} → ~${at(j.end)}` : '']));
  $('queued').innerHTML = table(['Kind', 'Activity', 'Needs', 'Waits', 'ETA'], que.rows.map((x) => tr(x.key, queuedCells(x), x.parent)).concat(h),
    empty('Nothing waits.', que.all + s.held.length));

  const his = arrange('history', byKey);
  $('history-rows').innerHTML = table(['Kind', 'Activity', 'Needs', 'Ended', 'Length', 'Outcome', 'Tokens', 'Pull request'],
    his.rows.map((x) => tr(x.key, historyCells(x), x.parent)), empty('Nothing finished.', his.all));
  $('history-note').textContent = historyNote(s.history_from);

  for (const [id, n, of] of [['running', run.hits, run.all], ['queued', que.hits + hel.length, que.all + s.held.length],
    ['history', his.hits, his.all]]) {
    $('count-' + id).textContent = n === of ? (n ? `(${n})` : '') : `(${n} of ${of})`;
  }
  const sl = s.slots;
  $('slots').innerHTML = Object.keys(QUEUE).map((k) => `<span><span style="color:${QUEUE[k]}">●</span> ${k} ${sl[k].used}/${sl[k].total ?? '?'}</span>`).join('');
  $('host').textContent = `${s.host} · ${s.repo}`;
  tick();
}
const empty = (none, total) => total && filtering() ? 'Nothing matches the filter.' : none;
// What the history holds, and how far back it goes.
function historyNote(f) {
  if (!f) return '';
  const day = (t) => t ? new Date(t * 1000).toLocaleDateString([], { day: 'numeric', month: 'short' }) : null;
  const since = Object.entries({ sessions: 'sessions', plans: 'planner rounds', builds: 'builds' })
    .map(([q, w]) => day(f.oldest[q]) ? `${w} since ${day(f.oldest[q])}` : `no ${w}`).join(', ');
  return `The newest ${f.keep} finished jobs of each queue, as task-spooler keeps them (WBQ_KEEP): ${since}. ` +
    (f.log_since ? `Older sessions from the watcher's log, which begins ${day(f.log_since)}; it does not log planner rounds or builds. ` : '') +
    `At most ${f.rows} rows.`;
}

// ---- the filter: kind, text, and for the history outcome and time; kept in the page's address ----
const filter = { kinds: new Set(), q: '', outcome: '', when: '' };
const WHEN = { '': 'all', today: 'today', '7d': '7 days' }, OUTCOME = { '': 'any', done: 'done', failed: 'failed' };
function filtering() { return filter.kinds.size || filter.q || filter.outcome || filter.when; }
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
// Every word of the text is found in the row: its label, issue (#n), id, command, the issue's labels or the outcome.
function shows(j, finished) {
  if (filter.kinds.size && !filter.kinds.has(KIND[j.queue])) return false;
  if (filter.q) {
    const hay = [j.label, j.issue ? '#' + j.issue : '', (ID[j.queue] || '') + j.id, j.cmd, ...(j.labels || []), j.outcome, KIND[j.queue]]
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
  return `<button type="button" ${attr}="${esc(value)}" aria-pressed="${on}" class="rounded px-2 py-0.5 ${on ? 'bg-slate-700 text-slate-100' : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'}">${esc(label)}</button>`;
}
function renderFilter() {
  const group = (title, inner) => `<span class="flex items-center gap-1"><span class="mr-1 text-slate-500">${title}</span>${inner}</span>`;
  $('filter').innerHTML =
    group('Kind', ['session', 'plan', 'build'].map((k) => chip('data-kind', k, k, filter.kinds.has(k))).join('')) +
    `<input id="filter-q" type="search" value="${esc(filter.q)}" placeholder="issue, label or a word of the command" aria-label="Text" class="w-64 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none">` +
    group('History', Object.entries(OUTCOME).map(([v, l]) => chip('data-outcome', v, l, filter.outcome === v)).join('') +
      '<span class="mx-1 text-slate-700">|</span>' + Object.entries(WHEN).map(([v, l]) => chip('data-when', v, l, filter.when === v)).join('')) +
    `<button type="button" id="filter-clear" ${filtering() ? '' : 'hidden'} class="ml-auto text-slate-500 hover:text-slate-300">clear</button>`;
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
    e.style.width = Math.min(100, f * 100).toFixed(1) + '%';
    e.style.background = f > 1 ? '#f97316' : '#38bdf8';
    e.title = `${Math.round(f * 100)}% of its median, ${dur(+e.dataset.median)}`;
  });
  document.querySelectorAll('[data-box]').forEach((e) => {
    const s = +e.dataset.box, m = +e.dataset.median, [f, over] = fillOf(s, m, t);
    if (f == null) return;
    e.style.background = boxFill(e.dataset.colour, f, over);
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
const holderRow = (h, extra) => tr(h.key, [kindTag(h.queue), name(h), icons(h), extra ?? '']);
function resourceBody(r) {
  let facts;
  if (r.kind === 'host') {
    facts = [['Capacity', `${fmtNum(r.capacity)} ${unitOf(r, r.capacity)}`], ['Kept back', `${fmtNum(r.reserve)} ${unitOf(r, r.reserve)}, for the host itself`],
      ['Declared', `${fmtNum(r.declared)} ${unitOf(r, r.declared)}: the reserve and the needs of the jobs that run`],
      ['Now', r.use != null ? (r.name === 'cores' ? `load ${r.use.toFixed(2)}, the 5-minute average`
        : `${fmtNum(r.use)} GiB used, ${fmtNum(r.available)} GiB available` + (r.swapin != null ? `; ${fmtNum(r.swapin)} pages swapped in a second` : '')) : '']];
  } else if (r.kind === 'claude') {
    const w = (k, l) => { const x = r[k] || {};
      return [l, `${pctOf(x)}${x.resets_at ? ` <span class="text-slate-500">resets ${esc(at(x.resets_at))}</span>` : ''}${x.as_of ? ` <span class="text-slate-500">as of ${esc(at(x.as_of))}</span>` : ''}`]; };
    const toks = (t) => Object.entries(t || {}).sort((a, b) => b[1] - a[1]).map(([m, n]) => `<span style="color:${modelColour(m)}">●</span> ${esc(m)} ${est(n)}`).join('<br>') || 'none';
    facts = [w('five_hour', '5 hours'), w('seven_day', '7 days'),
      ['From', r.source === 'plan' ? "the plan's own usage, as Claude Code's status line gives it (<code class=\"text-xs\">wbq statusline</code>)"
        : `tokens against the budget of the settings (${r.budget_5h ? '5h ' + tok(r.budget_5h) : 'no 5h budget'}, ${r.budget_7d ? '7d ' + tok(r.budget_7d) : 'no 7d budget'}): no session has given the plan's usage yet`],
      ['Tokens, 5 hours', toks(r.tokens_5h)], ['Tokens, 7 days', toks(r.tokens_7d)]];
  } else if (r.kind === 'slots') {
    facts = [['Slots', `${r.capacity ?? '?'} <span class="text-slate-500">${r.by_hand ? 'set by hand' : 'what fits'}${r.fits != null && r.fits !== r.capacity ? `; ${r.fits} on the watcher's next pass` : ''}</span>`],
      ['A job needs', `${r.need.memory_gb} GiB, ${r.need.cores} core${r.need.cores === 1 ? '' : 's'}`]];
  } else facts = [['Capacity', '1 job at a time']];
  if (r.warning) facts.unshift(['Warning', `${badge(r.warning)} <span class="whitespace-pre-line ${r.warning.level === 'over' ? 'text-red-300' : 'text-yellow-200'}">${esc(r.warning.text)}</span>`]);
  const needCol = (h) => h.need != null ? `<span class="whitespace-nowrap tabular-nums text-slate-400">${h.need} ${unitOf(r, h.need)}</span>` : '';
  return dl(facts) +
    h3(`Held by (${r.holders.length})`) + table(['Kind', 'Activity', 'Needs', ''], r.holders.map((h) => holderRow(h, needCol(h))), 'Nothing holds it.') +
    h3(`Waiting (${r.waiters.length})`) + table(['Kind', 'Activity', 'Needs', ''], r.waiters.map((h) => holderRow(h, needCol(h))), 'Nothing waits for it.') +
    `<div class="mb-1.5 mt-5 flex items-center justify-between"><span class="text-xs font-semibold uppercase tracking-wider text-slate-500">Use over time</span><span class="flex gap-1">${rangeButtons()}</span></div>` + useChart(r);
}
function renderResourcePane() {
  const r = state && res(resourceKey);
  if (!state) return;
  if (!r) { $('pane').innerHTML = closeBar('') + '<p class="text-slate-500">No such resource.</p>'; return; }
  $('pane').innerHTML = closeBar(`<span class="text-base font-semibold text-slate-100"><span style="color:${resColour(r.name)}">●</span> ${esc(r.title)}${badge(r.warning)}</span> <span class="tabular-nums text-slate-300">${resLine(r)}</span>`) + resourceBody(r);
}
// The resource page: every resource, each a card; its title opens it in the pane.
function renderResources() {
  if (view !== 'resources' || !state) return;
  $('view-resources').innerHTML = `<div class="mb-3 flex items-baseline justify-between"><h2 class="text-xs font-semibold uppercase tracking-wider text-slate-500">Resources</h2>
    <a href="#settings" data-view="settings" class="text-xs text-sky-400 hover:underline">Settings</a></div>
    <div class="grid grid-cols-1 gap-3 xl:grid-cols-2">${(state.resources || []).map((r) => `<div class="rounded-lg border border-slate-800 bg-slate-900 p-3">
      <div data-resource="${esc(r.name)}" class="mb-2 flex cursor-pointer items-baseline justify-between gap-2 hover:brightness-125"><span class="text-sm font-semibold text-slate-100"><span style="color:${resColour(r.name)}">●</span> ${esc(r.title)}${badge(r.warning)}</span><span class="text-xs tabular-nums text-slate-300">${resLine(r)}</span></div>
      ${resourceBody(r)}</div>`).join('')}</div>`;
  tick();
}

// ---- the settings: shown to all; changed only with the token, asked once and kept in this browser ----
const TOKEN_KEY = 'wbq-web.token';
let settingsData = null, settingsNote = '';
const storedToken = () => { try { return localStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; } };
function forgetToken() { try { localStorage.removeItem(TOKEN_KEY); } catch (e) { /* nothing kept */ } renderSettings(); }
async function loadSettings() {
  try { settingsData = await (await fetch('/api/settings')).json(); } catch (e) { settingsData = null; settingsNote = 'The settings could not be read.'; }
  renderSettings();
}
const SETTING_GROUPS = [
  ['What a job needs', 'The memory and cores each kind of job declares. A build\'s memory is also its cap.',
    ['builds_memory_gb', 'builds_cores', 'sessions_memory_gb', 'sessions_cores', 'plans_memory_gb', 'plans_cores']],
  ['Kept back', 'What the host keeps for itself.', ['reserve_memory_gb', 'reserve_cores']],
  ['Slots', 'A count set by hand holds over what fits; empty, the slots are what fits.', ['builds_slots', 'sessions_slots', 'plans_slots']],
  ['Claude\'s budget', 'Tokens a window, used only while no session has given the plan\'s own usage; empty, none.', ['claude_budget_5h', 'claude_budget_7d']],
  ['Warnings', 'A resource over its threshold gets a yellow "!" (red past 100 %). A warning only shows; it starts and stops nothing.',
    ['warn_load_pct', 'warn_available_pct', 'warn_swapin_per_s', 'warn_claude_pct', 'warn_wait_min']],
];
const WARN_LABEL = { warn_load_pct: 'the 5-minute load, % of the cores', warn_available_pct: 'memory available under, % (red under 5)',
  warn_swapin_per_s: 'pages swapped in a second, two samples running',
  warn_claude_pct: 'Claude, 5 hours or 7 days, %', warn_wait_min: 'a job waiting for a slot (minutes)' };
const SETTING_LABEL = (k) => WARN_LABEL[k] || k.replace(/_gb$/, ' (GiB)').replace(/_5h$/, ', 5 hours').replace(/_7d$/, ', 7 days').replace(/_/g, ' ');
function renderSettings() {
  if (view !== 'settings') return;
  const d = settingsData;
  if (!d) { $('view-settings').innerHTML = `<p class="text-slate-500">${esc(settingsNote || 'Loading…')}</p>`; return; }
  const ro = !d.writable, dis = ro ? 'disabled' : '';
  const field = (k) => `<label class="flex items-center justify-between gap-3 py-1"><span class="text-slate-400">${esc(SETTING_LABEL(k))}</span>
    <span class="flex items-center gap-2">${k.endsWith('_slots') ? `<span class="text-[11px] text-slate-500">fits ${d.fits[k.replace('_slots', '')]}</span>` : ''}
    <input data-setting="${k}" value="${esc(d.values[k] ?? '')}" placeholder="${esc(d.defaults[k] ?? '')}" inputmode="numeric" ${dis}
      class="w-28 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-right tabular-nums text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none disabled:opacity-60"></span></label>`;
  const tokenRow = ro ? `<p class="rounded border border-slate-800 bg-slate-900 px-3 py-2 text-slate-400">Read-only: there is no <code class="text-xs">WBQ_WEB_TOKEN</code> in <code class="text-xs">~/.config/wbq/web.env</code>. Set one there to change the settings from this page.</p>`
    : storedToken() ? `<p class="text-[11px] text-slate-500">The token is kept in this browser. <button type="button" id="token-forget" class="text-sky-400 hover:underline">Forget it</button></p>`
      : `<label class="flex items-center gap-3"><span class="text-slate-400">Token</span><input id="token" type="password" autocomplete="off" placeholder="WBQ_WEB_TOKEN of web.env" class="w-64 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200 placeholder:text-slate-600 focus:border-slate-500 focus:outline-none"><span class="text-[11px] text-slate-500">asked once, kept in this browser</span></label>`;
  $('view-settings').innerHTML = `<div class="max-w-2xl space-y-4">
    <div class="flex items-baseline justify-between"><h2 class="text-xs font-semibold uppercase tracking-wider text-slate-500">Settings of the resources</h2>
      <a href="#resources" data-view="resources" class="text-xs text-sky-400 hover:underline">Resources</a></div>
    <p class="text-[11px] text-slate-500">In <code>${esc(d.path)}</code>. This host: ${fmtNum(d.host.memory_gb)} GiB, ${d.host.cores} cores. The watcher sets the slots with tsp -S on its next pass (every 2 minutes); a running job is never stopped.</p>
    ${SETTING_GROUPS.map(([title, note, keys]) => `<div class="rounded-lg border border-slate-800 bg-slate-900 p-3"><div class="text-xs uppercase tracking-wider text-slate-500">${esc(title)}</div>
      <div class="mb-1 text-[11px] text-slate-500">${esc(note)}</div>${keys.map(field).join('')}</div>`).join('')}
    ${tokenRow}
    ${ro ? '' : '<button type="button" id="settings-save" class="rounded bg-sky-700 px-3 py-1 text-slate-100 hover:bg-sky-600">Save</button>'}
    <p id="settings-note" class="text-[11px] text-slate-400">${esc(settingsNote)}</p></div>`;
}
async function saveSettings() {
  const t = $('token') ? $('token').value.trim() : storedToken();
  if (!t) { settingsNote = 'The token is needed to change the settings.'; renderSettings(); return; }
  const body = {};
  document.querySelectorAll('[data-setting]').forEach((e) => { body[e.dataset.setting] = e.value.trim(); });
  try {
    const r = await fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + t }, body: JSON.stringify(body) });
    const a = await r.json();
    if (r.ok) {
      try { localStorage.setItem(TOKEN_KEY, t); } catch (e) { /* asked again next time */ }
      settingsData = a; settingsNote = 'Saved. The watcher sets the slots on its next pass.';
    } else {
      if (r.status === 401) forgetToken();
      settingsNote = 'Not saved: ' + (a.error || r.status);
    }
  } catch (e) { settingsNote = 'Not saved: the server did not answer.'; }
  renderSettings();
}

// ---- the right pane ----
function dl(rows) {
  return `<dl class="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1">${rows.filter((r) => r[1] !== '' && r[1] != null).map(([k, v]) =>
    `<dt class="text-slate-500">${esc(k)}</dt><dd class="min-w-0 break-words text-slate-200">${v}</dd>`).join('')}</dl>`;
}
const h3 = (t) => `<h3 class="mb-1.5 mt-5 text-xs font-semibold uppercase tracking-wider text-slate-500">${esc(t)}</h3>`;
function renderDetail(d) {
  if (!d || d.error) { $('pane').innerHTML = closeBar('') + `<p class="text-slate-500">This job is no longer in its queue.</p>`; return; }
  let html = closeBar(`${icons(d)} <span class="text-base font-semibold text-slate-100">${esc(d.label)}</span> <span class="text-slate-500">${esc(d.queue)} ${d.queue === 'held' ? '' : (ID[d.queue] || '') + d.id}</span>`);
  const len = d.end && d.start ? d.end - d.start : d.start ? now() - d.start : null;
  html += dl([
    ['State', esc(d.state) + (d.source === 'log' ? ' <span class="text-xs text-slate-500">(from the watcher\'s log: the queue no longer keeps this job)</span>' : '')],
    ['Issue', d.issue ? `<a href="${esc(d.issue_url)}" target="_blank" rel="noopener" class="text-sky-400 hover:underline">#${d.issue}</a>` : ''],
    ['Pull request', d.pr ? `${prLink(d.pr)} <span class="text-xs text-slate-500">${esc(d.pr.branch)}</span>` : ''],
    ['Window', d.window ? `<code class="text-xs">${esc(d.window)}</code> ${d.window_open ? pill('open', 'bg-emerald-950 text-emerald-300') : pill('closed', 'bg-slate-800 text-slate-400')}` : ''],
    ['Blocked by', d.blockers ? d.blockers.map((b) => '#' + b).join(', ') : ''],
    ['Queued', at(d.enqueued)], ['Started', at(d.start)], ['Ended', at(d.end)],
    ['Length', len != null ? dur(len) : ''],
    ['Outcome', d.outcome ? esc(d.outcome) : d.exit != null ? (d.exit === '0' ? 'done' : `failed (${esc(d.exit)})`) : ''],
    ['Plan', d.plan ? `<code class="text-xs">${esc(d.plan)}</code>` : ''],
    ['Command', d.cmd ? `<code class="break-all text-xs text-slate-400">${esc(d.cmd)}</code>` : ''],
  ]);
  if (d.tokens) {
    const rows = Object.entries(d.tokens).map(([m, v]) => `<tr><td class="${TD}"><span style="color:${modelColour(m)}">●</span> ${esc(m)}</td>${
      ['input', 'cache_write', 'cache_read', 'output'].map((k) => `<td class="${TD} text-right tabular-nums">${est(v[k])}</td>`).join('')}</tr>`);
    html += h3('Tokens by model') + table(['Model', 'Input', 'Cache write', 'Cache read', 'Output'], rows, '');
  } else if (d.queue === 'sessions' || d.queue === 'plans') {
    html += h3('Tokens by model') + '<p class="text-slate-500">No transcript started within 2 minutes of this job.</p>';
  }
  if (d.builds) {
    html += h3('Builds') + table(['Build', 'State', 'Time', 'Exit'], d.builds.map((b) => tr(`builds/${b.id}`, [
      `${icon('container')} <span class="text-slate-100">${esc(b.label)}</span> <span class="text-xs text-slate-500">b${b.id}</span>`, esc(b.state),
      b.state === 'running' ? `<span data-since="${b.start}"></span>` : dur(b.run), esc(b.exit ?? '')])), 'No build of this session in the queue.');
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
  $('pane').innerHTML = html;
  tick();
}
function closeBar(title) {
  return `<div class="mb-3 flex items-start justify-between gap-2"><div>${title}</div>
    <button id="close" title="Close" class="rounded px-2 text-lg leading-none text-slate-500 hover:bg-slate-800 hover:text-slate-200">×</button></div>`;
}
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
// The address's hash: the page in the middle and the pane, as "#<view>;<pane>": #resources, #settings,
// #job/<queue>/<id>, #resource/<name>, or both, as #resources;resource/memory.
const VIEWS = ['resources', 'settings'];
const paneKey = () => detailKey ? 'job/' + detailKey : resourceKey ? 'resource/' + resourceKey : kpiKey ? 'kpi/' + kpiKey : null;
function setHash(v, pane) {
  const h = [VIEWS.includes(v) ? v : '', pane || ''].filter(Boolean).join(';');
  history.replaceState(null, '', location.pathname + location.search + (h ? '#' + h : ''));
  fromHash();
}
const openPane = (pane) => setHash(view, pane);
const closePane = () => setHash(view, null);
function fromHash() {
  const parts = location.hash.replace(/^#/, '').split(';');
  const was = view;
  view = VIEWS.includes(parts[0]) ? parts[0] : 'main';
  const pane = parts.find((p) => /^(job|resource|kpi)\//.test(p)) || '';
  const m = pane.match(/^job\/((?:builds|sessions|plans|held)\/\d+)$/), r = pane.match(/^resource\/([a-z0-9_-]+)$/);
  detailKey = m ? m[1] : null;
  resourceKey = r ? r[1] : null;
  const kk = pane.match(/^kpi\/((?:defects|stops)\/[^/]+\/[a-z]+|pieces\/[^/]+)$/);
  kpiKey = kk ? kk[1] : null;
  $('pane').hidden = !detailKey && !resourceKey && !kpiKey;
  for (const v of ['main', ...VIEWS]) $('view-' + v).hidden = v !== view;
  document.querySelectorAll('[data-view]').forEach((a) => a.classList.toggle('text-slate-100', a.dataset.view === view));
  if (state) { renderTables(); renderCharts(); renderResources(); }
  if (view === 'settings' && (was !== 'settings' || !settingsData)) loadSettings();
  if (detailKey) { $('pane').innerHTML = closeBar('') + '<p class="text-slate-500">Loading…</p>'; loadDetail(); }
  else if (resourceKey) renderResourcePane();
  else if (kpiKey) { if (state) renderKpiPane(); else $('pane').innerHTML = closeBar('') + '<p class="text-slate-500">Loading…</p>'; }
}
window.addEventListener('hashchange', fromHash);
document.addEventListener('click', (e) => {
  const v = e.target.closest('[data-view]');
  if (v) { e.preventDefault(); setHash(v.dataset.view, paneKey()); return; }
  if (e.target.closest('#settings-save')) { e.preventDefault(); saveSettings(); return; }
  if (e.target.closest('#token-forget')) { forgetToken(); return; }
  if (e.target.closest('a')) return;
  if (e.target.closest('#close')) { closePane(); return; }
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
  if (f) { fold(f.dataset.fold, !folded.has(f.dataset.fold)); return; }
  const kb = e.target.closest('[data-kpi]');
  if (kb) { if (kb.dataset.kpi === kpiKey) closePane(); else openPane('kpi/' + kb.dataset.kpi); return; }
  const row = e.target.closest('[data-job]');
  if (row) {   // a click on the open row (or box) shuts the pane
    if (row.dataset.job === detailKey) closePane();
    else openPane('job/' + row.dataset.job);
  }
});

// ---- the groups fold open and shut from their headings; the choice is kept in this browser ----
const FOLD_KEY = 'wbq-web.folded';
const folded = new Set((() => { try { return JSON.parse(localStorage.getItem(FOLD_KEY)) || []; } catch (e) { return []; } })());
function fold(id, shut) {
  if (shut) folded.add(id); else folded.delete(id);
  try { localStorage.setItem(FOLD_KEY, JSON.stringify([...folded])); } catch (e) { /* kept for this page only */ }
  showFolds();
}
function showFolds() {
  document.querySelectorAll('[data-fold]').forEach((h) => {
    const shut = folded.has(h.dataset.fold);
    $(h.dataset.fold).hidden = shut;
    h.setAttribute('aria-expanded', String(!shut));
    h.querySelector('.chevron').style.transform = shut ? 'rotate(-90deg)' : '';
  });
}
showFolds();
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && paneKey() && !e.target.closest('input')) closePane(); });

async function loadRange() {
  if (range !== 24) {
    try { ranged = await (await fetch('/api/samples?hours=' + range)).json(); } catch (e) { ranged = null; }
  }
  if (state) { renderCharts(); renderResources(); if (resourceKey) renderResourcePane(); }
}

// ---- live: the stream reconnects by itself, and is opened again if it closes ----
function connect() {
  const es = new EventSource('/events');
  const dot = $('dot');
  es.onopen = () => { dot.style.background = '#34d399'; dot.title = 'live'; };
  es.onmessage = (ev) => {
    state = JSON.parse(ev.data);
    skew = state.now - Date.now() / 1000;
    $('updated').textContent = 'updated ' + new Date().toLocaleTimeString([], { hour12: false });
    renderTables();
    if (range !== 24) loadRange(); else { renderCharts(); renderResources(); }
    if (detailKey) loadDetail();
    else if (resourceKey) renderResourcePane();
    else if (kpiKey) renderKpiPane();
  };
  es.onerror = () => {
    dot.style.background = '#f97316'; dot.title = 'reconnecting';
    if (es.readyState === EventSource.CLOSED) { es.close(); setTimeout(connect, 3000); }
  };
}
readFilter();
renderFilter();
fromHash();
connect();
