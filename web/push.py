#!/usr/bin/env python3
"""Web Push (#158): the notifications of the page itself, added to a phone's home screen or open in a browser.

A browser that subscribes gives the address of its own push service, its endpoint (Apple's, Google's, Mozilla's), and
the server keeps it. A push is a POST to the endpoint with no payload: the service learns only that something happened,
and when; the page's service worker (sw.js) then fetches the words from the page itself. The POST is signed (VAPID, RFC
8292): a JWT of ES256, made with a key of Bosun's own, which the browser was given when it subscribed.

Kept for this user alone (0600):
  push-key.pem             in ~/.config/bosun (BOSUN_CONFIG for the folder), a setting and a secret: the private key
                           (P-256, PEM), made once, where it is first asked for. A new one ends every subscription, so a
                           file that cannot be read is said, and never replaced
  the subscriptions        in Bosun's database (#187, store.py), its record push-subscriptions: "subscriptions": the
                           endpoints, each with when it was added and the rows of Waits for you it is still owed ("owes");
                           "rows": of each row sent, when it first was and whether a browser has taken it. Nothing is kept
                           of a row that has left. The page's server adds a browser, the watcher's pass removes one its
                           push service says is gone (404 or 410). Each change is one transaction of the database, never
                           held while a push is sent. A record that cannot be read is said, and never replaced. The
                           push-subscriptions.json of the settings folder, where they were before, is read in once and goes
An endpoint is a secret of sorts: it is never printed, logged or put in an error's words.

A notice (#169) is what another asks the page to push: a title, a message and an address. Notices holds the last of them, in
the server's memory alone, for the service worker to fetch; tell() sends their pushes. Neither has a word in the files above,
which are of the rows of Waits for you.

Python's standard library, and python3-cryptography (Fedora's own package) for the key and the signature alone. It is
imported only where one is needed: without it the server and the watcher run as before, and say that it is missing.
"""
import base64
import contextlib
import hashlib
import http.client
import ipaddress
import json
import os
import queue
import re
import secrets
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resources as res  # noqa: E402  the settings' folder, ~/.config/bosun
import store  # noqa: E402  the database the subscriptions are kept in (#187)

KEY = 'push-key.pem'
SUBSCRIPTIONS = 'the push subscriptions'   # in an error's words
NO_PACKAGE = 'python3-cryptography is not installed'
SUBJECT = 'https://github.com/fa1k3n/bosun'   # whom a push service may turn to: the project, never a person
EXPIRES = 12 * 3600   # seconds a signature holds; a service refuses one of more than 24 hours
TTL = 86400           # seconds a service keeps a push for a phone that is off
TIMEOUT = 10          # seconds a send may take
STEP = 30             # seconds the sends of one pass may take in all; none is begun in the last TIMEOUT of them
ENDPOINT_MAX = 2048   # characters
NOTICES_MOST = 50     # notices held
NOTICE_AGE = 86400    # seconds one is held: as long as a service keeps its push
TITLE_MAX = 120       # characters
MESSAGE_MAX = 500
GONE = 'gone'         # what send() says of a subscription that is no more
UNREACHED = 'it could not be reached'
LATE = 'the pass had no time left for it'
NO_ANSWER = 'it did not answer in time'


class Trouble(Exception):
    """Why something cannot be done, in words that may be shown and logged: no address is in them."""


def path(name):
    return os.path.join(res.config_dir(), name)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


# ---- the key ----

def crypto():
    """What of python3-cryptography is used here: (hashes, serialization, ec, decode_dss_signature)."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    except ImportError:
        raise Trouble(NO_PACKAGE) from None
    return hashes, serialization, ec, decode_dss_signature


def make_key():
    """A new key in its place, unless one is there: written whole beside it and linked to its name, which one alone of
    two that make it at once can do. The other then reads that one."""
    _, ser, ec, _ = crypto()
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
    tmp = None
    try:
        os.makedirs(res.config_dir(), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=KEY + '.', dir=res.config_dir())   # 0600
        with os.fdopen(fd, 'wb') as f:
            f.write(pem)
            f.flush()
            os.fsync(f.fileno())
        with contextlib.suppress(FileExistsError):
            os.link(tmp, path(KEY))
    except OSError:
        raise Trouble(f'{KEY} cannot be written') from None
    finally:
        if tmp:
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def private_key():
    """The key, made where there is none."""
    _, ser, ec, _ = crypto()
    if not os.path.lexists(path(KEY)):
        make_key()
    try:
        with open(path(KEY), 'rb') as f:
            key = ser.load_pem_private_key(f.read(), password=None)
    except Exception:   # noqa: BLE001  the package raises errors of many kinds for a broken key
        raise Trouble(f'{KEY} cannot be read') from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise Trouble(f'{KEY} is not a key of P-256')
    return key


def public_of(key):
    """The public key as a browser and a push service ask it: the point, uncompressed, in base64url."""
    _, ser, _, _ = crypto()
    return b64(key.public_key().public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint))


def public_key():
    return public_of(private_key())


# ---- the subscriptions ----

def kept():
    """The database, as BOSUN_DB names it now; push-subscriptions.json of the settings folder is read into it once."""
    return store.Kept(config=res.config_dir())


def parse(text):
    """The record, {'subscriptions': [{endpoint, added, owes}], 'rows': {id: {sent, taken}}}; empty where there is none."""
    if text is None:
        return {'subscriptions': [], 'rows': {}}
    try:
        d = json.loads(text)
        subs, rows = d['subscriptions'], d.get('rows', {})
        if not (isinstance(subs, list) and isinstance(rows, dict) and all(isinstance(r, dict) for r in rows.values()) and
                all(isinstance(x['endpoint'], str) and isinstance(x.get('owes', []), list) and
                    all(isinstance(i, str) for i in x.get('owes', [])) for x in subs)):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Trouble(f'{SUBSCRIPTIONS} cannot be read') from None
    return {'subscriptions': subs, 'rows': rows}


def dump(d):
    out = {'subscriptions': [{k: v for k, v in x.items() if k != 'owes' or v} for x in d['subscriptions']]}
    if d['rows']:
        out['rows'] = d['rows']
    return json.dumps(out, separators=(',', ':'))


def read():
    try:
        with kept() as k:
            return parse(k.get(store.SUBSCRIPTIONS))
    except store.Unavailable:
        raise Trouble(f'{SUBSCRIPTIONS} cannot be read: the database does not answer') from None


@contextlib.contextmanager
def changed():
    """The record as it is now, to be changed: written in the same transaction it was read in, so that no other's change
    is lost."""
    with kept() as k:
        try:
            k.run(lambda db: db.execute('BEGIN IMMEDIATE'))
            row = k.run(lambda db: db.execute('SELECT value FROM records WHERE key = ?', (store.SUBSCRIPTIONS,)).fetchone())
        except store.Unavailable:
            raise Trouble(f'{SUBSCRIPTIONS} cannot be written: the database does not answer') from None
        try:
            d = parse(row[0] if row else None)
            was = dump(d)
            yield d
            if dump(d) != was:
                k.run(lambda db: db.execute('INSERT OR REPLACE INTO records VALUES (?, ?)', (store.SUBSCRIPTIONS, dump(d))))
            k.run(lambda db: db.execute('COMMIT'))
        except store.Unavailable:
            raise Trouble(f'{SUBSCRIPTIONS} cannot be written: the database does not answer') from None
        # anything else raised: closing the connection undoes the transaction


def endpoints():
    return [x['endpoint'] for x in read()['subscriptions']]


def is_https(address):
    """Whether this is an https address of a host, with no user in it, of plain characters."""
    try:
        u = urlsplit(address)
        u.port   # raises where it is no number
        return bool(u.scheme == 'https' and u.hostname and '@' not in u.netloc and re.fullmatch(r'[!-~]+', address))
    except ValueError:
        return False


def refusal(endpoint):
    """Why this is no endpoint to keep, or None."""
    if not isinstance(endpoint, str) or not endpoint:
        return 'an endpoint is needed'
    if len(endpoint) > ENDPOINT_MAX:
        return f'the endpoint is longer than {ENDPOINT_MAX} characters'
    return None if is_https(endpoint) else "the endpoint is not a push service's https address"


def add(endpoint, now=None):
    """Keep a subscription, once."""
    why = refusal(endpoint)
    if why:
        raise Trouble(why)
    with changed() as d:
        if all(x['endpoint'] != endpoint for x in d['subscriptions']):
            d['subscriptions'].append({'endpoint': endpoint, 'added': int(time.time() if now is None else now)})


def remove(endpoint):
    with changed() as d:
        d['subscriptions'] = [x for x in d['subscriptions'] if x['endpoint'] != endpoint]


# ---- what each browser is owed ----

def owe(ids, told):
    """At a pass, with the rows that wait now (ids) and those of them the watcher's log says were notified (told):
    (what each browser is owed, {endpoint: [id]}, and the rows that a browser has taken, by the file's own record).
    A row neither told nor taken is owed to every browser, one subscribed since too. Any other is owed only where it was
    before: a new browser is not sent what others have had, and where the record is lost, the log still holds."""
    with changed() as d:
        d['rows'] = {i: r for i, r in d['rows'].items() if i in ids}
        taken = {i for i, r in d['rows'].items() if r.get('taken')}
        for x in d['subscriptions']:
            x['owes'] = [i for i in ids if i in x.get('owes', []) or (i not in told and i not in taken)]
        return {x['endpoint']: list(x['owes']) for x in d['subscriptions'] if x['owes']}, taken


def sending(i):
    """This row is about to be sent: when it first was is kept, before the push, so that the browser the push wakes
    finds it."""
    with changed() as d:
        d['rows'].setdefault(i, {}).setdefault('sent', round(time.time(), 3))


def took(endpoint, i):
    """This browser took the push of this row: it is owed it no more."""
    with changed() as d:
        d['rows'].setdefault(i, {})['taken'] = True
        for x in d['subscriptions']:
            if x['endpoint'] == endpoint:
                x['owes'] = [o for o in x.get('owes', []) if o != i]


def sent():
    """When each row that waits was first sent, {id: epoch}."""
    return {i: r['sent'] for i, r in read()['rows'].items() if isinstance(r.get('sent'), (int, float))}


# ---- the send ----

def origin(endpoint):
    """The endpoint's origin, as a browser writes it: no port where it is the scheme's own."""
    u = urlsplit(endpoint)
    host = f'[{u.hostname}]' if ':' in u.hostname else u.hostname
    own = {'https': 443, 'http': 80}.get(u.scheme)
    return f'{u.scheme}://{host}' + (f':{u.port}' if u.port and u.port != own else '')


def authorization(key, endpoint, now=None):
    """The Authorization header of a push to this endpoint: the signed JWT, and the public key it is held against."""
    hashes, _, ec, decode = crypto()
    claims = {'aud': origin(endpoint), 'exp': int(time.time() if now is None else now) + EXPIRES, 'sub': SUBJECT}
    said = '.'.join(b64(json.dumps(x, separators=(',', ':')).encode()) for x in ({'typ': 'JWT', 'alg': 'ES256'}, claims))
    r, s = decode(key.sign(said.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={said}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={public_of(key)}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A push service does not redirect: where one answers so, it is an answer like another that is no success."""

    def redirect_request(self, *a):
        return None


def send(key, endpoint):
    """One push with no payload: None where the service took it, GONE where the subscription is no more (404, 410), else
    why not, in words with no address in them."""
    try:
        req = urllib.request.Request(endpoint, method='POST', headers={
            'Authorization': authorization(key, endpoint), 'TTL': str(TTL), 'Urgency': 'high'})
        with urllib.request.build_opener(NoRedirect).open(req, timeout=TIMEOUT):
            return None
    except urllib.error.HTTPError as e:
        e.close()
        return GONE if e.code in (404, 410) else f'HTTP {e.code}'
    except (OSError, ValueError, http.client.HTTPException):
        return UNREACHED


def ask(key, endpoint, ids, end, out):
    """The pushes of one browser, one after another: each (id, what send() said) is put in out. One that
    cannot be reached, or refuses, is not asked again in this pass, nor is any once there is no time for it: what is left
    stays owed."""
    why = None
    for i in ids:
        if not why and time.monotonic() > end - TIMEOUT:
            why = LATE
        said = why
        if not why:
            try:
                sending(i)
            except Trouble as t:   # nothing is sent that could not be remembered: it would be sent again on each pass
                said = why = str(t)
        if not why:
            said = send(key, endpoint)
            try:
                if said is None:
                    took(endpoint, i)   # at once: a pass ended midway does not send it again
                elif said == GONE:
                    remove(endpoint)
                    out.put((None, GONE))
            except Trouble as t:
                print(f'push.py: {t}', file=sys.stderr)
        why = said   # a service that refused once (429 for one) is not pressed with the rows left
        out.put((i, said))


def deliver(owed):
    """The pushes owed ({endpoint: [id]}), the browsers side by side, so that one that does not answer keeps no other
    waiting. It yields (id, what send() said) as each is answered, and (None, GONE) for each browser removed. All of it
    takes STEP seconds at most (30): what is not answered by then is said LATE, and stays owed."""
    if not owed:
        return
    key, out, end = private_key(), queue.SimpleQueue(), time.monotonic() + STEP
    for e, ids in owed.items():
        threading.Thread(target=ask, args=(key, e, ids, end, out), daemon=True).start()
    left = [i for ids in owed.values() for i in ids]
    while left:
        try:
            i, said = out.get(timeout=max(0, end - time.monotonic()))
        except queue.Empty:
            break
        if i is not None:
            left.remove(i)
        yield i, said
    for i in left:
        yield i, LATE


# ---- the notices others ask for (#169) ----

def line_refusal(name, v, most):
    """Why this is not the one line a notice's title or message is, or None."""
    if not isinstance(v, str) or not v.strip():
        return f'a {name} is needed'
    if len(v) > most:
        return f'the {name} is longer than {most} characters'
    if any(unicodedata.category(c) in ('Cc', 'Cs', 'Zl', 'Zp') for c in v):   # controls, half a character, breaks of a line
        return f'the {name} is not one line of plain text'
    return None


def host_ok(netloc):
    """Whether a browser takes this host, by the rules of its URL: a name, an IPv4 address in its four parts, or an IPv6 one in
    brackets. It is stricter than they are, but for a malformed xn-- name now and then, whose whole rules are not in
    Python's library: a tap on an address that a browser refuses opens Bosun's page."""
    m = re.fullmatch(r'(?:\[([0-9A-Fa-f:.]+)\]|([\w.-]+))(?::\d*)?', netloc, re.ASCII)
    if not m:
        return False
    try:
        if m.group(1):
            return bool(ipaddress.IPv6Address(m.group(1)))
        labels = m.group(2).lower().removesuffix('.').split('.')
        if re.fullmatch(r'\d+|0x[0-9a-f]*', labels[-1]):   # a browser reads a host that ends in a number as an address
            return bool(ipaddress.IPv4Address(m.group(2)))
        for x in labels:
            if x.startswith('xn--'):
                name = x[4:].encode().decode('punycode')
                if name.isascii() or not name.isprintable():
                    return False
        return all(labels)
    except ValueError:
        return False


def notice_refusal(d):
    """Why this is no notice, or None. Its address is one a tap opens, so https alone: never javascript: or data:; and one that
    the worker opens too (addressOf in sw.js). A browser reads a backslash as a slash where urlsplit does not, so one with it
    is refused."""
    why = line_refusal('title', d.get('title'), TITLE_MAX) or line_refusal('message', d.get('message'), MESSAGE_MAX)
    if why:
        return why
    url = d.get('url')
    if not isinstance(url, str) or not url:
        return 'a url is needed, the address a tap opens'
    if len(url) > ENDPOINT_MAX:
        return f'the url is longer than {ENDPOINT_MAX} characters'
    return None if is_https(url) and '\\' not in url and host_ok(urlsplit(url).netloc) else 'the url is not an https address'


def mark(i, endpoint):
    """What says in a notice that this browser was sent it: a hash of the notice's id and the browser's address, so that the
    browser alone, which knows its address, finds itself, and nobody can tell from two notices that they went to the same one."""
    return hashlib.sha256(f'{i}\n{endpoint}'.encode()).hexdigest()


class Notices:
    """The notices held: the last NOTICES_MOST, none older than NOTICE_AGE. In memory alone, so a restart forgets them, and a
    push still on its way then shows the plain notification."""

    def __init__(self, clock=time.time):
        self.lock, self.clock, self.kept = threading.Lock(), clock, []

    def add(self, title, message, url, to):
        """Hold a notice, from before its pushes are sent: the browser one wakes asks for it at once. Its id is random, as a
        device remembers those it showed across a restart of the server; no row's id begins as it does. It names the browsers
        it is sent to: to another, it is never what a push was for, and shown it would take the place of what was (a row that
        the watcher asks again for)."""
        i = 'notice/' + secrets.token_urlsafe(12)
        n = {'id': i, 'to': [mark(i, e) for e in to], 'title': title.strip(), 'message': message.strip(), 'url': url,
             'sent': round(self.clock(), 3)}
        with self.lock:
            self.kept = [*self.kept, n][-NOTICES_MOST:]
        return i

    def missed(self, i, endpoint):
        """This browser's push service did not take the push of this notice."""
        with self.lock:
            self.kept = [{**n, 'to': [m for m in n['to'] if m != mark(i, endpoint)]} if n['id'] == i else n for n in self.kept]

    def drop(self, i):
        with self.lock:
            self.kept = [n for n in self.kept if n['id'] != i]

    def held(self):
        """The newest first."""
        with self.lock:
            since = self.clock() - NOTICE_AGE
            self.kept = [n for n in self.kept if n['sent'] >= since]
            return [dict(n) for n in reversed(self.kept)]


def tell(key, to, missed):
    """One push to each of these endpoints, side by side: what send() said of each, in no order. One that is gone is removed.
    It takes STEP seconds at most: one not answered by then is said NO_ANSWER. None is sent again: missed is
    called with each that did not take it, as that is known."""
    out, end = queue.SimpleQueue(), time.monotonic() + STEP

    def one(endpoint):
        said = send(key, endpoint)
        if said is not None:
            missed(endpoint)
        try:
            if said == GONE:
                remove(endpoint)
        except Trouble as t:
            print(f'push.py: {t}', file=sys.stderr)
        out.put(said)
    for e in to:
        threading.Thread(target=one, args=(e,), daemon=True).start()
    said = []
    while len(said) < len(to):
        try:
            said.append(out.get(timeout=max(0, end - time.monotonic())))
        except queue.Empty:
            break
    return said + [NO_ANSWER] * (len(to) - len(said))
