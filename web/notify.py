#!/usr/bin/env python3
"""A notification to the owner's phone when a session comes to wait for the owner (#90).

The watcher runs `notify.py pass` (or `notify.py pass -n`) at the end of its own pass. A row coming into Waits for you
(#83), the same rows the page shows (server.for_you_now), sends one push to each browser that has turned notifications
on (#158; push.py): the page on a phone's home screen, Firefox or Chrome on a desk. The push has no word in it. The
page's service worker then fetches what waits from the page (server.push_waiting) and shows the row: its label, or
"Question: <label>" for a session at a question in its window (#124), and its one line; a tap opens its pane. Each row
is notified once: the watcher's log has the line "<label>: s<id> waits for you; notified the owner's phone", written
after the row stopped, and the next pass reads it. A later, new stop of the same label is a new session, so a new row.

Each browser gets the push, whatever becomes of another's. One that took it is enough for the line, which then says
how many others failed and why, as "(1 of 2 failed: HTTP 500)"; they are not asked again for that row. Where none took
it and one failed, that is said once in the log and tried again on the next pass; it never stops the watcher's pass. A
subscription its push service says is gone is removed; where all are gone, nothing was sent, and nothing is said. Off
where no browser is subscribed. No endpoint is ever printed: each line this prints is a line for the watcher's log.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import push  # noqa: E402  the browsers subscribed, and the push to each
import server  # noqa: E402  the rows of Waits for you, as the page has them

SENT = "waits for you; notified the owner's phone"
FAILED = 'waits for you; the notification failed'
SAID_RE = re.compile(r'^(\S+): s(\d+) (' + re.escape(SENT) + '|' + re.escape(FAILED) + ')')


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


def run(dry):
    to, trouble = [], None
    try:
        to = push.endpoints()
    except push.Trouble as e:   # a broken file: said of each row that waits, once, as a send that fails
        trouble = str(e)
    if not to and not trouble:
        return 0
    log = server.LOG.get()
    for row in server.for_you_now():
        if told(row, log):
            continue
        name = f"{row['label']}: s{row['id']}"
        taken, failed, why = 0, 0, trouble
        if dry:
            taken = 0 if trouble else 1
        elif not trouble:
            try:
                taken, failed, why = push.to_all(to)
            except push.Trouble as e:   # no key, or no python3-cryptography to sign with
                why = str(e)
        if taken:
            print(f'{name} {SENT}' + (f' ({failed} of {taken + failed} failed: {why})' if failed else ''))
        elif why and not said(row, log, FAILED):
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
