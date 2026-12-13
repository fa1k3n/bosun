#!/usr/bin/env python3
"""A notification to the owner's phone when a session comes to wait for the owner (#90).

The watcher runs `notify.py pass` (or `notify.py pass -n`) at the end of its own pass. A row coming into Waits for you
(#83), the same rows the page shows (server.for_you_now), sends one notification, through an ntfy server: a POST to
<server>/<topic> with the text "<label> waits for you", and the page's address as its Click, so that a tap opens it.
No words of the decision or the report are sent. A row of a session at a question in its window (#124) is sent
as the title "Question: <label>" and the question in one line, and a tap opens its pane (the page's address with
#job/sessions/<id>). Each row is notified once: the watcher's log has the line
"<label>: s<id> waits for you; notified the owner's phone", written after the row stopped, and the next pass reads it.
A later, new stop of the same label is a new session, so a new row. A send that fails is said once in the log and is
tried again on the next pass; it never stops the watcher's pass.

The settings are in ~/.config/bosun/notify.env (BOSUN_CONFIG for the folder), KEY=value lines, read on each pass:
BOSUN_NOTIFY_SERVER (the ntfy server's address, e.g. https://ntfy.sh), BOSUN_NOTIFY_TOPIC (a secret: whoever knows it
reads the notifications) and BOSUN_NOTIFY_PAGE (the page's address on the phone, optional). Off unless the server and
the topic are set. The topic is never printed: each line this prints is a line for the watcher's log.
Python's standard library only.
"""
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resources as res  # noqa: E402  the settings' folder, ~/.config/bosun
import server  # noqa: E402  the rows of Waits for you, as the page has them

KEYS = {'BOSUN_NOTIFY_SERVER': 'server', 'BOSUN_NOTIFY_TOPIC': 'topic', 'BOSUN_NOTIFY_PAGE': 'page'}
TIMEOUT = 10   # seconds a send may take
SENT = "waits for you; notified the owner's phone"
FAILED = 'waits for you; the notification failed'
SAID_RE = re.compile(r'^(\S+): s(\d+) (' + re.escape(SENT) + '|' + re.escape(FAILED) + ')')


def settings(text):
    """The settings of notify.env's text, or None where the server or the topic is not set (off)."""
    s = {}
    for line in text.splitlines():
        k, sep, v = line.strip().partition('=')
        if sep and k in KEYS:
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'':
                v = v[1:-1]
            s[KEYS[k]] = v or None
    if not s.get('server') or not s.get('topic'):
        return None
    return {'server': s['server'].rstrip('/'), 'topic': s['topic'], 'page': s.get('page')}


def read():
    try:
        with open(os.path.join(res.config_dir(), 'notify.env'), encoding='utf-8') as f:
            return settings(f.read())
    except OSError:
        return None


def said(row, log, what=SENT):
    """True where the log says this of the row's session after it stopped."""
    t = row.get('stopped') or 0
    for ln in log:
        m = SAID_RE.match(ln['text'])
        if m and ln['t'] >= t and m.group(1) == row['label'] and int(m.group(2)) == row['id'] and \
                m.group(3) == what:
            return True
    return False


def told(row, log):
    return said(row, log, SENT)


def pane_link(page, row):
    """The page's link to a row's pane: its address with #job/<queue>/<id>."""
    return f"{page.split('#', 1)[0]}#job/{row['queue']}/{row['id']}"


def send(conf, text, title=None, click=None):
    """POST the text to the topic, with its title where given, and a tap opening click, else the page; None where it
    was taken, else why not, in words with no address in them."""
    req = urllib.request.Request(f"{conf['server']}/{urllib.parse.quote(conf['topic'], safe='')}",
                                 data=text.encode(), method='POST')
    if title:
        req.add_header('Title', title)
    if click or conf.get('page'):
        req.add_header('Click', click or conf['page'])
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            r.read()
        return None
    except urllib.error.HTTPError as e:
        return f'HTTP {e.code}'
    except (urllib.error.URLError, OSError, ValueError):
        return 'it could not be reached'


def run(dry):
    conf = read()
    if not conf:
        return 0
    log = server.LOG.get()
    for row in server.for_you_now():
        if told(row, log):
            continue
        name = f"{row['label']}: s{row['id']}"
        if dry:
            print(f'{name} {SENT}')
            continue
        if row.get('why') == 'question':   # a question in its window (#124): the question itself, a tap opens its pane
            why = send(conf, row['text'], title=f"Question: {row['label']}",
                       click=pane_link(conf['page'], row) if conf.get('page') else None)
        else:
            why = send(conf, f"{row['label']} waits for you")
        if why is None:
            print(f'{name} {SENT}')
        elif not said(row, log, FAILED):
            print(f'{name} {FAILED} ({why})')
    return 0


def main(argv):
    if argv in (['pass'], ['pass', '-n']):
        try:
            return run(argv[1:] == ['-n'])
        except Exception as e:   # noqa: BLE001  a fault here never stops the watcher's pass
            print(f'notify.py: {type(e).__name__}', file=sys.stderr)
            return 1
    print('notify.py pass [-n]', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
