#!/usr/bin/env python3
"""Web Push (#158): the notifications of the page itself, added to a phone's home screen or open in a browser.

A browser that subscribes gives the address of its own push service, its endpoint (Apple's, Google's, Mozilla's), and
the server keeps it. A push is a POST to the endpoint with no payload: the service learns only that something happened,
and when; the page's service worker (sw.js) then fetches the words from the page itself. The POST is signed (VAPID, RFC
8292): a JWT of ES256, made with a key of Bosun's own, which the browser was given when it subscribed.

Kept in ~/.config/bosun (BOSUN_CONFIG for the folder), each for this user alone (0600):
  push-key.pem             the private key (P-256, PEM), made once, where it is first asked for. A new one ends every
                           subscription, so a file that cannot be read is said, and never replaced
  push-subscriptions.json  the endpoints, each with when it was added; the page's server adds one, the watcher's pass
                           removes one its push service says is gone (404 or 410). push-subscriptions.lock keeps the two
                           apart. A file that cannot be read is said, and never replaced
An endpoint is a secret of sorts: it is never printed, logged or put in an error's words.

Python's standard library, and python3-cryptography (Fedora's own package) for the key and the signature alone. It is
imported only where one is needed: without it the server and the watcher run as before, and say that it is missing.
"""
import base64
import contextlib
import fcntl
import http.client
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resources as res  # noqa: E402  the settings' folder, ~/.config/bosun

KEY = 'push-key.pem'
SUBSCRIPTIONS = 'push-subscriptions.json'
LOCK = 'push-subscriptions.lock'
NO_PACKAGE = 'python3-cryptography is not installed'
SUBJECT = 'https://github.com/fa1k3n/bosun'   # whom a push service may turn to: the project, never a person
EXPIRES = 12 * 3600   # seconds a signature holds; a service refuses one of more than 24 hours
TTL = 86400           # seconds a service keeps a push for a phone that is off
TIMEOUT = 10          # seconds a send may take
ENDPOINT_MAX = 2048   # characters
GONE = 'gone'         # what send() says of a subscription that is no more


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

@contextlib.contextmanager
def locked():
    """One at a time changes the subscriptions, of the server's threads and the watcher."""
    try:
        os.makedirs(res.config_dir(), exist_ok=True)
        fd = os.open(path(LOCK), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    except OSError:
        raise Trouble(f'{LOCK} cannot be written') from None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def read():
    """The file's rows, [{endpoint, added}]; none where there is no file."""
    try:
        with open(path(SUBSCRIPTIONS), encoding='utf-8') as f:
            rows = json.load(f)['subscriptions']
        if not isinstance(rows, list) or not all(isinstance(r['endpoint'], str) for r in rows):
            raise ValueError
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError):
        raise Trouble(f'{SUBSCRIPTIONS} cannot be read') from None
    return rows


def write(rows):
    """The rows into the file, whole: written beside it and moved over it, so a reader never sees half."""
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=SUBSCRIPTIONS + '.', dir=res.config_dir())   # 0600
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump({'subscriptions': rows}, f, indent=1)
            f.write('\n')
        os.replace(tmp, path(SUBSCRIPTIONS))
    except OSError:
        if tmp:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
        raise Trouble(f'{SUBSCRIPTIONS} cannot be written') from None


def endpoints():
    return [r['endpoint'] for r in read()]


def refusal(endpoint):
    """Why this is no endpoint to keep, or None: an https address of a host, with no user in it, of plain characters."""
    if not isinstance(endpoint, str) or not endpoint:
        return 'an endpoint is needed'
    if len(endpoint) > ENDPOINT_MAX:
        return f'the endpoint is longer than {ENDPOINT_MAX} characters'
    try:
        u = urlsplit(endpoint)
        u.port   # raises where it is no number
        good = u.scheme == 'https' and u.hostname and '@' not in u.netloc and re.fullmatch(r'[!-~]+', endpoint)
    except ValueError:
        good = False
    return None if good else "the endpoint is not a push service's https address"


def add(endpoint, now=None):
    """Keep a subscription, once."""
    why = refusal(endpoint)
    if why:
        raise Trouble(why)
    with locked():
        rows = read()
        if all(r['endpoint'] != endpoint for r in rows):
            write(rows + [{'endpoint': endpoint, 'added': int(time.time() if now is None else now)}])


def remove(endpoint):
    with locked():
        rows = read()
        left = [r for r in rows if r['endpoint'] != endpoint]
        if len(left) != len(rows):
            write(left)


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
        return 'it could not be reached'


def to_all(to):
    """One push to each of these endpoints, whatever becomes of another: (how many were taken, how many failed, why the
    first of those did or None). One that is gone is neither: it is removed from the file, and from this list, so that
    the pass asks it no more."""
    key, taken, failed, why = private_key(), 0, 0, None
    for e in list(to):
        said = send(key, e)
        if said is None:
            taken += 1
        elif said == GONE:
            to.remove(e)
            try:
                remove(e)
            except Trouble as t:   # still in the file: asked again, and removed, on a later pass
                print(f'push.py: {t}', file=sys.stderr)
        else:
            failed += 1
            why = why or said
    return taken, failed, why
