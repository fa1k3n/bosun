#!/usr/bin/env python3
"""Connect with GitHub (#132): the page's Add of a tracker. Bosun runs gh, and gh keeps the token in its own store on
this machine, as `gh auth login` always has; Bosun never holds, shows or logs a token. Python's standard library only.

- The device flow, as `gh auth login --web` does it: gh is started in the background, with no browser to open and no
  terminal, and of what it prints only the one-time code and the link (https://github.com/login/device) are taken; the
  rest is read and dropped. The person signs in there, as the account the tracker is for, and approves. gh's device
  code lasts 15 minutes: past that, or on Cancel, gh is ended. One flow at a time.
- gh's active account does not change: the live sessions use it. It is read before the flow, and where the login made
  another active, gh is switched back to it.
- The accounts gh holds for github.com, with their scopes, from `gh auth status --json hosts` (never --show-token).
- The repositories an account sees: `gh api user/repos`, with the account's token read by `gh auth token` into a
  child shell's GH_TOKEN, which only gh sees.
- Disconnect: `gh auth logout --user <account>`. If it was the active account and others remain, gh makes another
  active; the page says which.

Every call of gh goes through run(), which refuses a call that would print a token.
"""
import json
import os
import re
import signal
import subprocess
import threading
import time

HOST = 'github.com'
DEVICE_URL = 'https://github.com/login/device'
DEVICE_TIMEOUT = 15 * 60   # gh's device code lasts 15 minutes
CODE_RE = re.compile(r'one-time code: ([A-Z0-9]{4}-[A-Z0-9]{4})\b')
ACCOUNT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9-]{0,38}$')
REPO_RE = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
SCOPE_RE = re.compile(r'^[a-z0-9:_-]+$')
ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')
# The repositories an account sees: its token lives only in this child shell, read by gh and given to gh.
REPOS_SH = ('GH_TOKEN=$(gh auth token --hostname github.com --user "$1") '
            'exec gh api --paginate "user/repos?per_page=100" --jq ".[].full_name"')
# What gh is given: no token of the server's own environment (gh would use it in place of its store), no colour, no
# prompt, and a browser that does nothing, so that nothing opens on the server.
DROP = ('GH_TOKEN', 'GITHUB_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITHUB_ENTERPRISE_TOKEN')
QUIET = {'NO_COLOR': '1', 'GH_NO_UPDATE_NOTIFIER': '1', 'GH_PROMPT_DISABLED': '1', 'GH_BROWSER': 'true',
         'BROWSER': 'true'}


def run(argv, background=False, timeout=30):
    """The one place gh is run: gh's words, or the child shell of REPOS_SH. A CompletedProcess (its output as text), or
    with background the Popen, its own process group, its output (both streams) to read. A call that would print a
    token is refused (ValueError) before anything runs."""
    argv = list(argv)
    if argv[:1] == ['sh']:
        if argv[:3] != ['sh', '-c', REPOS_SH] or len(argv) != 5 or argv[3] != 'sh' or not ACCOUNT_RE.match(argv[4]):
            raise ValueError('only the shell of the repositories is run')
    elif argv[:1] != ['gh']:
        raise ValueError('only gh is run')
    elif argv[1:3] == ['auth', 'token'] or any(a == '-t' or a.startswith('--show-token') for a in argv):
        raise ValueError('a token is never printed')
    env = {k: v for k, v in os.environ.items() if k not in DROP}
    env.update(QUIET)
    if background:
        return subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                text=True, errors='replace', start_new_session=True)
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', env=env,
                          timeout=timeout)


def scopes_of(v):
    """A token's scopes as gh gives them ("gist, read:org, repo", or quoted): a list of words."""
    if isinstance(v, list):
        words = v
    else:
        words = str(v or '').split(',')
    out = [str(w).strip().strip('\'"').strip() for w in words]
    return [w for w in out if SCOPE_RE.match(w)]


def accounts():
    """The accounts gh holds for github.com: ([{login, active, state, scopes}], None), or (None, why)."""
    try:
        p = run(['gh', 'auth', 'status', '--hostname', HOST, '--json', 'hosts'])
    except (OSError, subprocess.TimeoutExpired):
        return None, 'gh did not answer'
    try:
        d = json.loads(p.stdout or '{}')
        entries = (d.get('hosts') or {}).get(HOST) or []
    except (ValueError, AttributeError):
        return None, 'gh gave no list of accounts'
    out = []
    for e in entries if isinstance(entries, list) else []:
        login = e.get('login') if isinstance(e, dict) else None
        if not isinstance(login, str) or not ACCOUNT_RE.match(login):
            continue
        state = e.get('state') if e.get('state') in ('success', 'error', 'timeout') else 'error'
        out.append({'login': login, 'active': e.get('active') is True, 'state': state, 'scopes': scopes_of(e.get('scopes'))})
    return out, None


def active_of(accs):
    return next((a['login'] for a in accs or [] if a['active']), None)


def git_protocol():
    """The host's git protocol as gh has it, which the login keeps (ssh or https; https where none is set)."""
    try:
        p = run(['gh', 'config', 'get', 'git_protocol', '--host', HOST])
        v = (p.stdout or '').strip()
    except (OSError, subprocess.TimeoutExpired):
        v = ''
    return v if v in ('ssh', 'https') else 'https'


def repos(account):
    """The repositories an account sees, owner/name, sorted: (list, None), or (None, why)."""
    if not isinstance(account, str) or not ACCOUNT_RE.match(account):
        return None, 'an account, of letters, digits and dashes'
    try:
        p = run(['sh', '-c', REPOS_SH, 'sh', account], timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None, f'gh did not list the repositories of {account} in time'
    if p.returncode != 0:
        return None, f'gh could not list the repositories of {account} (is it connected?)'
    names = {x.strip() for x in (p.stdout or '').splitlines() if REPO_RE.match(x.strip())}
    return sorted(names, key=str.lower), None


def logout(account):
    """Disconnect an account: (the accounts after, None), or (None, why)."""
    if not isinstance(account, str) or not ACCOUNT_RE.match(account):
        return None, 'an account, of letters, digits and dashes'
    try:
        p = run(['gh', 'auth', 'logout', '--hostname', HOST, '--user', account])
    except (OSError, subprocess.TimeoutExpired):
        return None, 'gh did not answer'
    if p.returncode != 0:
        return None, f'gh could not log {account} out (is it connected?)'
    return accounts()


class Flow:
    """The device flow, one at a time. Its state: idle, starting, waiting (the code shown), finishing, then done,
    failed, timed out or cancelled. Only the code, the link, the account and a short reason are kept."""
    BUSY = ('starting', 'waiting', 'finishing')

    def __init__(self):
        self.lock = threading.Lock()
        self.st = {'state': 'idle'}
        self.p = None
        self.ended_by = None

    def status(self):
        with self.lock:
            return dict(self.st)

    def _set(self, **kw):
        with self.lock:
            self.st = kw

    def start(self):
        """Start it: (True, None), or (False, why)."""
        with self.lock:
            if self.st['state'] in self.BUSY:
                return False, 'a Connect with GitHub is under way: cancel it first'
            self.st = {'state': 'starting', 'started': time.time()}
            self.ended_by = None
        accs, why = accounts()
        if accs is None:
            self._set(state='failed', error=f'{why}: nothing was started')
            return False, why
        before = active_of(accs)
        argv = ['gh', 'auth', 'login', '--hostname', HOST, '--git-protocol', git_protocol(), '--web', '--skip-ssh-key']
        try:
            p = run(argv, background=True)
        except OSError as e:
            self._set(state='failed', error=f'gh could not run: {e.strerror or e}')
            return False, 'gh could not run'
        with self.lock:
            self.p = p
            if self.ended_by:   # cancelled while it started
                self._kill()
        try:
            p.stdin.write('\n')   # gh's "Press Enter", where it asks
            p.stdin.close()
        except OSError:
            pass
        started = self.status().get('started') or time.time()
        threading.Thread(target=self._read, args=(p, started), daemon=True).start()
        threading.Thread(target=self._wait, args=(p, before, started), daemon=True).start()
        return True, None

    def _read(self, p, started):
        """gh's output: the code is taken, every other line dropped."""
        with p.stdout:
            for line in p.stdout:
                m = CODE_RE.search(ANSI_RE.sub('', line))
                if m:
                    with self.lock:
                        if self.st['state'] == 'starting':
                            self.st = {'state': 'waiting', 'code': m.group(1), 'url': DEVICE_URL, 'started': started,
                                       'expires': started + DEVICE_TIMEOUT}

    def _kill(self):
        try:
            os.killpg(self.p.pid, signal.SIGTERM)
        except (OSError, AttributeError):
            pass

    def _wait(self, p, before, started):
        try:
            rc = p.wait(timeout=DEVICE_TIMEOUT)
        except subprocess.TimeoutExpired:
            with self.lock:
                self.ended_by = self.ended_by or 'timeout'
                self._kill()
            rc = p.wait()
        with self.lock:
            by, had_code = self.ended_by, self.st.get('code') is not None
            if self.st['state'] in self.BUSY:
                self.st = {'state': 'finishing', 'started': started}
        if by == 'cancel':
            return self._set(state='cancelled', started=started)
        if by == 'timeout':
            return self._set(state='timed out', started=started,
                             error='the one-time code lasts 15 minutes, and it was not approved in time')
        if rc != 0:
            return self._set(state='failed', started=started,
                             error=f'gh ended with status {rc}: ' + ('the sign-in was not completed' if had_code
                                                                      else 'it gave no one-time code'))
        self._finish(before, started)

    def _finish(self, before, started):
        """After a login: the account it connected, and the one before made active again."""
        accs, why = accounts()
        account = active_of(accs) if accs else None
        if account is None:
            return self._set(state='failed', started=started, error=f'the account connected could not be read ({why})')
        active, note = account, None
        if before and before != account:
            try:
                p = run(['gh', 'auth', 'switch', '--hostname', HOST, '--user', before])
                ok = p.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
            after, _ = accounts()
            active = active_of(after) or active
            if not ok or active != before:
                note = f'gh could not make {before} active again: {active} is active now'
        out = {'state': 'done', 'started': started, 'account': account, 'active': active}
        if note:
            out['error'] = note
        self._set(**out)

    def cancel(self):
        """End the flow under way, if one is."""
        with self.lock:
            if self.st['state'] not in self.BUSY:
                return False
            self.ended_by = 'cancel'
            if self.p is not None and self.p.poll() is None:
                self._kill()
            return True
