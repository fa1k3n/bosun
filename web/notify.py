#!/usr/bin/env python3
"""A notification to the owner's phone when a session comes to wait for the owner (#90).

The watcher runs `notify.py pass` (or `notify.py pass -n`) at the end of its own pass. A row coming into Waits for you
(#83), the same rows the page shows (server.for_you_now), sends one push to each browser that has turned notifications
on (#158; push.py): the page on a phone's home screen, Firefox or Chrome on a desk. The push has no word in it. The
page's service worker then fetches what waits from the page (server.push_waiting) and shows the row: its label, or
"Question: <label>" for a session at a question in its window (#124), and its one line; a tap opens its pane. Each row
is notified once: the watcher's log has the line "<label>: s<id> waits for you; notified the owner's phone" (p<id> for a planner round that is idle, #173), written
after the row stopped, and the next pass reads it. A later, new stop of the same label is a new session, so a new row.

Each browser gets each row (push.py keeps what each is still owed): one that failed is asked again on every pass until
it takes the push, is gone, or the row leaves; one that took it is not asked again. The line is written once, at the
first browser that took it, and says how many others had failed by then and why, as "(1 of 2 failed: HTTP 500)". Where
none took it and one failed, that is said once. A row already told in the log is not owed to a browser subscribed later.
The browsers are sent to side by side, and one that cannot be reached, or refuses, is asked once a pass; all the sends of a pass take
30 seconds at most (push.STEP), and never stop the watcher's pass. A subscription its push service says is gone is
removed, and the log says "a browser's subscription is gone; removed". Off where no browser is subscribed. No endpoint
is ever printed: each line this prints is a line for the watcher's log, and is printed as it comes, so that a pass
ended midway has said what it did.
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
GONE = "a browser's subscription is gone; removed"   # no name before a colon: no reader of the log takes it for a job's
SAID_RE = re.compile(r'^(\S+): ([sp]\d+) (' + re.escape(SENT) + '|' + re.escape(FAILED) + ')')


def job_of(row):
    """A row's job as bosun names it: s<id>, or p<id> for a planner round (#173)."""
    return f"{server.ID_OF[row.get('queue', 'sessions')]}{row['id']}"


def said(row, log, what=SENT):
    """True where the log says this of the row's session after it stopped."""
    t = row.get('stopped') or 0
    for ln in log:
        m = SAID_RE.match(ln['text'])
        if m and ln['t'] >= t and m.group(1) == row['label'] and m.group(2) == job_of(row) and \
                m.group(3) == what:
            return True
    return False


def told(row, log):
    return said(row, log, SENT)


def say(line):
    print(line, flush=True)


def run(dry):
    trouble = None
    try:
        kept = push.read()
        if not kept['subscriptions'] and not kept['rows']:
            return 0
    except push.Trouble as e:   # a broken file: said of each row that waits, once, as a send that fails
        trouble = str(e)
    log = server.LOG.get()
    rows = {server.stop_id(w): w for w in server.for_you_now()}
    names = {i: f"{w['label']}: {job_of(w)}" for i, w in rows.items()}
    done = {i for i, w in rows.items() if told(w, log)}
    if dry:
        for i in rows:
            if i not in done and (trouble or kept['subscriptions']):
                say(f'{names[i]} {FAILED} ({trouble})' if trouble else f'{names[i]} {SENT}')
        return 0

    def failed(i, why):
        if i not in done and not said(rows[i], log, FAILED):
            say(f'{names[i]} {FAILED} ({why})')
    owed = {}
    if not trouble:
        try:
            owed, taken = push.owe(list(rows), done)
            for i in rows:
                if i in taken and i not in done:   # sent by a pass that ended before it could say so
                    say(f'{names[i]} {SENT}')
                    done.add(i)
        except push.Trouble as e:
            trouble = str(e)
    asked = [i for ids in owed.values() for i in ids]
    left, took, fails = {i: asked.count(i) for i in asked}, {i: 0 for i in asked}, {i: [] for i in asked}
    try:
        for i, what in push.deliver(owed):
            if i is None:
                say(GONE)
                continue
            left[i] -= 1
            if what is None:
                took[i] += 1
            elif what != push.GONE:
                fails[i].append(what)
            if left[i]:
                continue
            n = len(fails[i])
            if not took[i]:
                if n:
                    failed(i, fails[i][0])
            elif i not in done:
                say(f'{names[i]} {SENT}' + (f' ({n} of {took[i] + n} failed: {fails[i][0]})' if n else ''))
    except push.Trouble as e:   # no key, or no python3-cryptography to sign with
        trouble = str(e)
    if trouble:
        for i in rows:
            failed(i, trouble)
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
