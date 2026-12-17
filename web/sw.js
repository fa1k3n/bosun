// The page's service worker (#158): the notifications of Bosun added to a phone's home screen, or open in a browser.
// A push has no word in it: it says only that something waits. What waits is fetched here, from the page itself, and
// shown: the row's label and its one line, and a tap opens its pane; or a notice that another asked Bosun to push (#169), its
// title and its message, and a tap opens its address. Whatever fails, a push shows exactly one
// notification, the plain one where nothing better is known: iOS takes the permission from a web app whose push shows
// none. It serves nothing from a cache: the page is always the server's own.
// It does not listen to pushsubscriptionchange: the server keeps a new subscription only from the page: with the token,
// which a worker cannot read, or of an owner logged in (#168). The page makes a lost one again when it is next loaded (healPush in app.js).
const WAITING = '/api/push/waiting';
const ASK_MS = 8000;     // the longest the page may take to answer; a browser soon ends a worker that shows nothing
const CACHE_MS = 2000;   // the longest the memory of what was shown may take, and this browser's own address
const SHOWN = '/push-shown';   // where that memory is, in the cache: the ids of the rows and notices shown on this device
const SHOWN_MAX = 100;
const ADDRESS_MAX = 2048;
const PLAIN = ['Bosun', { body: 'something waits for you', tag: 'bosun', renotify: true, icon: '/icon-180.png', data: { open: null } }];

// What p gives, or an error once ms are over.
function within(ms, p) {
  let timer;
  return Promise.race([p, new Promise((_, no) => { timer = setTimeout(() => no(new Error('too late')), ms); })])
    .finally(() => clearTimeout(timer));
}
// The address of a notice, https alone and with no user in it, as the server takes it; null for anything else.
function addressOf(s) {
  if (typeof s !== 'string' || s.length > ADDRESS_MAX || !/^https:\/\/[!-~]+$/i.test(s) || s.includes('\\')) return null;
  try { const u = new URL(s); return u.protocol === 'https:' && !u.username && !u.password ? s : null; } catch (e) { return null; }
}
// Whether this browser was sent a notice, which names those that were by a hash (push.mark). One sent to others alone is
// never what a push here was for, and would take the place of what was. Where it cannot be known, it may be shown.
async function sentHere(x, endpoint) {
  if (!endpoint || !Array.isArray(x.to)) return true;
  try {
    const h = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(x.id + '\n' + endpoint));
    return x.to.includes(Array.from(new Uint8Array(h), (b) => b.toString(16).padStart(2, '0')).join(''));
  } catch (e) { return true; }
}
async function ownEndpoint() {
  try { return (await within(CACHE_MS, self.registration.pushManager.getSubscription())).endpoint; } catch (e) { return null; }
}
// What may be shown: the notices held and the rows that wait, each list the newest first; none where the page does not answer, or where a login in front of it does.
async function waiting() {
  const stop = new AbortController(), own = ownEndpoint();   // beside the fetch: its time is not added to the page's
  try {
    return await within(ASK_MS, (async () => {
      const r = await fetch(WAITING, { credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal: stop.signal });
      const d = r.ok ? await r.json() : null;
      const list = (l) => Array.isArray(l) ? l.filter((x) => x && typeof x.id === 'string' && typeof x.title === 'string') : [];
      if (!d) return [];
      const notices = list(d.notices), endpoint = await own;
      const here = await Promise.all(notices.map((x) => sentHere(x, endpoint)));
      return [...notices.filter((x, i) => here[i]).map((x) => ({ id: x.id, title: x.title, text: x.message, sent: x.sent, data: { open: null, url: addressOf(x.url) } })),
        ...list(d.rows).map((x) => ({ id: x.id, title: x.title, text: x.text, sent: x.sent, data: { open: paneOf('job/' + x.key) } }))];
    })());
  } catch (e) { stop.abort(); return []; }
}
async function shownBefore() {
  try {
    const ids = await within(CACHE_MS, (async () => { const r = await (await caches.open('bosun-push')).match(SHOWN); return r ? r.json() : []; })());
    return Array.isArray(ids) ? ids : [];
  } catch (e) { return []; }
}
async function keepShown(ids) {
  try {
    await within(CACHE_MS, (async () => (await caches.open('bosun-push')).put(SHOWN, new Response(JSON.stringify(ids.slice(-SHOWN_MAX)))))());
  } catch (e) { /* the row may be shown once more */ }
}
// The pane a row or a message names, "job/sessions/<id>"; null for anything else, so that a tap never leaves the page.
const paneOf = (s) => typeof s === 'string' && /^job\/sessions\/\d+$/.test(s) ? s : null;
// Of the rows and notices not yet shown on this device, the one the push was for: the one sent last, else the newest.
const sentAt = (x) => typeof x.sent === 'number' ? x.sent : 0;
const pick = (rows, before) => rows.filter((x) => !before.includes(x.id)).sort((a, b) => sentAt(b) - sentAt(a))[0];
// One push: its row or notice, else the plain notification.
async function show(rows) {
  const before = rows.length ? await shownBefore() : [];
  const row = pick(rows, before);
  if (row) {
    try {
      await self.registration.showNotification(row.title, { body: String(row.text || 'waits for you'), tag: row.id, renotify: true,
        icon: '/icon-180.png', data: row.data });
      await keepShown([...before, row.id]);
      return;
    } catch (e) { /* the plain one, then */ }
  }
  await self.registration.showNotification(...PLAIN);
}
// Pushes that come together each ask the page at once, and are shown one after another, so that each shows its own row.
let last = Promise.resolve();
self.addEventListener('push', (e) => {
  const rows = waiting();
  const mine = last.then(async () => show(await rows));
  last = mine.catch(() => {});
  e.waitUntil(mine);
});
// A tap on a notice opens its address, in a window of its own also where the page is open, which could not show it. On any
// other: the page where it is open is brought forward and told which pane; else it is opened on it.
self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const data = e.notification.data || {}, open = paneOf(data.open), address = addressOf(data.url);
  e.waitUntil((async () => {
    if (address) return void await self.clients.openWindow(address);
    for (const w of await self.clients.matchAll({ type: 'window', includeUncontrolled: true })) {
      try {
        await w.focus();
        if (open) w.postMessage({ open });
        return;
      } catch (err) { /* another window, or a new one */ }
    }
    await self.clients.openWindow(open ? '/#' + open : '/');
  })());
});
// A new worker takes over from the old at once: an install of Bosun needs no page closed first.
self.addEventListener('install', (e) => e.waitUntil(self.skipWaiting()));
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
