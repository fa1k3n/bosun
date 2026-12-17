#!/usr/bin/env python3
"""Who a request of the page is from, where no token is typed (#168): a person logged in through Cloudflare Access, and a
device paired on the home network. Which acts ask is the server's (server.py, allowed()).

**Cloudflare Access.** Each request through the tunnel carries Cf-Access-Jwt-Assertion, a JWT that Access signs (RS256).
It counts where its signature is of one of the team's public keys, it is for this application, in its time, and its email
is one of the owners'. Three settings of ~/.config/bosun/web.env, read each time; with any of them not set, no JWT counts:
  BOSUN_ACCESS_TEAM   the team: example, or example.cloudflareaccess.com
  BOSUN_ACCESS_AUD    the application's audience (AUD) tag
  BOSUN_WEB_OWNERS    the owners' emails, between commas or spaces
One of them not well formed, or only some of them set, is said in the journal, by its name and never its value.
Only the signature counts: Cf-Access-Authenticated-User-Email, which anyone on the home network can send, is never read.
The keys are asked of the team's own address alone, never of one the JWT names, and kept an hour; where they cannot be had
the ones held serve for a day at most, and then the token is asked. Neither a JWT nor an email is ever printed.

Cloudflare adds the JWT to every request that carries the browser's cookie, so also to one that another site's page
caused. It counts for an act only beside the header X-Bosun-Page, which the page sends and another site's cannot (the
browser asks first, by a preflight the server never grants), and where the request's Origin, if it has one, is the
page's own (own_page()). That says which page sent it, not who made it: shown in a frame of another site, unseen, the page
itself would send what its person is led to click. So every answer of the server forbids a frame (Handler.end_headers).

**Pairing.** A browser that has the token asks for a code; the browser that opens its link gives the code back and is given
the token: once, and within 5 minutes. The codes are in memory alone, each as its hash, and a restart ends them.

Python's standard library, and python3-cryptography for the signature alone, imported where one is checked: without it the
token is asked, and that is said once.
"""
import base64
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resources as res  # noqa: E402  web.env, read as the token is

JWT_HEADER = 'Cf-Access-Jwt-Assertion'
PAGE_HEADER = 'X-Bosun-Page'   # app.js sends it with each act
DOMAIN = '.cloudflareaccess.com'
NO_PACKAGE = 'python3-cryptography is not installed'
JWT_MAX = 16 * 1024   # characters
CERTS_MAX = 256 * 1024   # bytes of the team's certificates
TIMEOUT = 5      # seconds the team's address may take
LEEWAY = 60      # seconds two clocks may differ
KEEP = 3600      # seconds the keys serve without being asked for again
MOST = 86400     # seconds they serve at most, where they cannot be had again
RETRY = 30       # seconds between two asks, whatever came of the first
PAIR_SECONDS = 300
PAIR_MOST = 4    # codes alive at once; one more ends the oldest
PAIR_BYTES = 16  # 128 bits


def clock():
    """Seconds that only go forward, those the machine slept among them: no change of its time makes a code live on."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


# ---- the settings ----

NAMES = ('BOSUN_ACCESS_TEAM', 'BOSUN_ACCESS_AUD', 'BOSUN_WEB_OWNERS')
_trouble = {'lock': threading.Lock(), 'said': ''}


def settings():
    """(team, audience, owners) where all three are set as they should be, else None. Each must be well formed whole: an
    owner read out of a remark behind the owners would be let in."""
    given = res.web_env(*NAMES)
    team = (given[0] or '').strip().lower().removesuffix(DOMAIN)
    aud = (given[1] or '').strip()
    owners = [o.casefold() for o in re.split(r'[,\s]+', given[2] or '') if o]
    good = (re.fullmatch(r'[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?', team), re.fullmatch(r'[A-Za-z0-9_-]+', aud),
            owners and all(re.fullmatch(r'[^@"\'#<>]+@[^@"\'#<>]+', o) for o in owners))
    say_trouble([f'{n} is ' + ('not well formed' if v else 'not set') for n, v, ok in zip(NAMES, given, good) if not ok] if any(given) else [])
    return (team, aud, frozenset(owners)) if all(good) else None


def say_trouble(what):
    """One line in the journal as the settings come to be wrong, or wrong in another way; none for each request."""
    text = '; '.join(what)
    with _trouble['lock']:
        new, _trouble['said'] = text != _trouble['said'], text
    if text and new:
        print(f'bosun web: web.env: {text}: no login of Cloudflare Access counts, and the token is asked', file=sys.stderr)


# ---- the team's keys ----

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The keys are the team's address's own: a redirect is an answer like another that is no success."""

    def redirect_request(self, *a):
        return None


def certs_url(team):
    return f'https://{team}{DOMAIN}/cdn-cgi/access/certs'


def fetch(team):
    """The team's certificates, as its address gives them; OSError or ValueError where it does not."""
    req = urllib.request.Request(certs_url(team), headers={'User-Agent': 'bosun', 'Accept': 'application/json'})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=TIMEOUT) as r:
            data = r.read(CERTS_MAX + 1)
    except urllib.error.HTTPError as e:
        e.close()
        raise OSError(f'HTTP {e.code}') from None
    except http.client.HTTPException as e:
        raise OSError(type(e).__name__) from None
    if len(data) > CERTS_MAX:
        raise ValueError('too long')
    return data


def unb64(s):
    """base64url with no padding, and nothing else."""
    if not re.fullmatch(r'[A-Za-z0-9_-]*', s):
        raise ValueError('not base64url')
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def read_keys(data):
    """{kid: public key} of the RSA keys of a team's certificates, those for RS256 alone."""
    from cryptography.hazmat.primitives.asymmetric import rsa
    d = json.loads(data)
    out = {}
    for k in d.get('keys') or [] if isinstance(d, dict) and isinstance(d.get('keys'), list) else []:
        if not isinstance(k, dict) or not all(isinstance(k.get(f), str) for f in ('kid', 'n', 'e')):
            continue
        if k.get('kty') != 'RSA' or k.get('alg', 'RS256') != 'RS256' or k.get('use', 'sig') != 'sig':
            continue
        try:
            n, e = int.from_bytes(unb64(k['n']), 'big'), int.from_bytes(unb64(k['e']), 'big')
            if 2048 <= n.bit_length() <= 8192 and 3 <= e < 2 ** 32:
                out[k['kid']] = rsa.RSAPublicNumbers(e, n).public_key()
        except ValueError:
            continue
    if not out:
        raise ValueError('no key')
    return out


class Keys:
    """A team's keys, kept. One thread asks for them at a time, and the others wait for what it gets."""

    def __init__(self):
        self.lock, self.asking = threading.Lock(), threading.Lock()
        self.team, self.keys, self.got, self.asked = None, {}, None, None

    def held(self, team, kid):
        """(the key or None, whether the keys are new enough not to be asked for again)."""
        with self.lock:
            age = clock() - self.got if self.team == team and self.got is not None else None
            if age is None or age >= MOST:
                return None, False
            return self.keys.get(kid), age < KEEP

    def get(self, team, kid):
        key, new = self.held(team, kid)
        if key and new:
            return key
        with self.asking:
            with self.lock:   # where another has asked meanwhile, none is due, and what it got is taken
                if self.team != team:
                    self.team, self.keys, self.got, self.asked = team, {}, None, None
                due = self.asked is None or clock() - self.asked >= RETRY
                if due:
                    self.asked = clock()
            if due:
                try:
                    keys = read_keys(fetch(team))
                    with self.lock:
                        self.keys, self.got = keys, clock()
                except (OSError, ValueError, RecursionError) as e:   # its words are left out: they may hold what came
                    print(f'bosun web: the keys of Cloudflare Access could not be read: {type(e).__name__}', file=sys.stderr)
            return self.held(team, kid)[0]


KEYS = Keys()


# ---- the JWT ----

def number(v):
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    except OverflowError:   # an integer that no float can hold
        return False


def signed_by_team(jwt, conf, now):
    """The email of a JWT that Access signed for this application, in its time; None for any other. What can be refused
    without a key is, first: then a JWT not meant for this page never has the keys asked for."""
    team, aud, _ = conf
    parts = jwt.split('.') if len(jwt) <= JWT_MAX else ()
    if len(parts) != 3:
        return None
    try:
        head, claims, sig = json.loads(unb64(parts[0])), json.loads(unb64(parts[1])), unb64(parts[2])
    except (ValueError, RecursionError):
        return None
    if not isinstance(head, dict) or not isinstance(claims, dict):
        return None
    kid = head.get('kid')
    if head.get('alg') != 'RS256' or 'crit' in head or not isinstance(kid, str):   # the algorithm is ours to say, not the JWT's
        return None
    auds = claims.get('aud')
    if aud not in ([auds] if isinstance(auds, str) else auds if isinstance(auds, list) else []):
        return None
    if claims.get('iss') != f'https://{team}{DOMAIN}':
        return None
    if not number(claims.get('exp')) or not now < claims['exp'] + LEEWAY:
        return None
    if any(k in claims and not (number(claims[k]) and claims[k] <= now + LEEWAY) for k in ('nbf', 'iat')):
        return None
    if not isinstance(claims.get('email'), str) or claims['email'].strip().casefold() not in conf[2]:
        return None
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        key = KEYS.get(team, kid)
    except ImportError:
        say_missing()
        return None
    if key is None:
        return None
    try:
        key.verify(sig, f'{parts[0]}.{parts[1]}'.encode(), padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        return None
    return claims['email'].strip().casefold()


_said = set()


def say_missing():
    if NO_PACKAGE not in _said:
        _said.add(NO_PACKAGE)
        print(f'bosun web: {NO_PACKAGE}: no login of Cloudflare Access can be checked, and the token is asked', file=sys.stderr)


def is_owner(headers):
    """Whether a request is of an owner, logged in through Cloudflare Access. Enough for what is only read; an act needs
    own_page() too."""
    given = headers.get_all(JWT_HEADER) or []
    conf = settings() if len(given) == 1 else None
    return bool(conf) and signed_by_team(given[0].strip(), conf, time.time()) in conf[2]


def own_page(headers):
    """Whether a request is shown to come from this page, and not from another site in the same browser."""
    if headers.get(PAGE_HEADER) != '1':
        return False
    for origin in headers.get_all('Origin') or []:
        try:
            host = urlsplit(origin).netloc
        except ValueError:
            return False
        if not host or host.lower() != (headers.get('Host') or '').strip().lower():
            return False
    return True


# ---- pairing a device ----

class Pairs:
    """The codes alive: the hash of each, until when it is good, and the hash of the token it was made with, so that a
    token changed since is not given to a device paired with the one before."""

    def __init__(self):
        self.lock, self.codes = threading.Lock(), {}

    @staticmethod
    def hash(s):
        return hashlib.sha256(s.encode('utf-8', 'surrogatepass')).digest()

    def new(self, token):
        code = secrets.token_urlsafe(PAIR_BYTES)
        with self.lock:
            now = clock()
            self.codes = {h: v for h, v in self.codes.items() if now < v[0]}
            while len(self.codes) >= PAIR_MOST:
                del self.codes[next(iter(self.codes))]
            self.codes[self.hash(code)] = (now + PAIR_SECONDS, self.hash(token))
        return code

    def use(self, code, token):
        """Whether the code is good, which ends it: of any number that give it at once, one is told so."""
        with self.lock:
            until, made_with = self.codes.pop(self.hash(code), (0, None))
            return clock() < until and made_with == self.hash(token)


PAIRS = Pairs()
