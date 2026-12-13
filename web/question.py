#!/usr/bin/env python3
"""A session's window that shows Claude Code's question dialog (#124): the session waits for the owner, not stalled.

The dialog is found in what tmux capture-pane gives of the window, read from its foot up:
- its foot, "enter to select · esc to cancel" (case ignored, with anything between, as Claude Code's longer
  "Enter to select · Tab/Arrow keys to navigate · Esc to cancel"), is one of the window's last 3 lines with words, so
  the same words quoted higher up (a session that read this issue) are no dialog;
- above the foot, the cursor ❯ stands on a numbered option ("❯ 1. ...");
- the question is the paragraph above option 1, its wrapped lines joined into one line; the dialog's top is the rule
  (a line of ─) above it, over the tabs of its questions, where there is one.
The watcher (bosun watch, `question.py line`) and the page (server.py) read it here alone. Python's standard library only.
"""
import re
import sys

ANSI_RE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')
FOOT = re.compile(r'enter to select\b.*\besc to cancel', re.I)
CURSOR = re.compile(r'^\s*❯\s*\d+\.\s')
FIRST = re.compile(r'^\s*(?:❯\s*)?1\.\s')
RULE = re.compile(r'^\s*[─━]{8,}\s*$')
TABS = re.compile(r'[☐☒✔✓]|^\s*←')
FOOT_WITHIN = 3   # the foot is one of the window's last lines with words
REACH = 80        # the lines above the foot the dialog is looked for in
ONE_LINE = 200    # the most characters of the question said


def plain(line):
    return ANSI_RE.sub('', line or '').replace('\r', '').rstrip()


def find(lines):
    """The dialog in a window's lines: {text, top, foot}, its question in one line and the indices of its first and
    last lines; None where the window shows none."""
    p = [plain(x) for x in lines or []]
    words = [i for i, x in enumerate(p) if x.strip()]
    foot = next((i for i in reversed(words[-FOOT_WITHIN:]) if FOOT.search(p[i])), None)
    if foot is None:
        return None
    low = max(0, foot - REACH)
    cursor = next((i for i in range(foot - 1, low - 1, -1) if CURSOR.match(p[i])), None)
    if cursor is None:
        return None
    first = next((i for i in range(cursor, low - 1, -1) if FIRST.match(p[i])), cursor)
    i = first - 1
    while i >= low and not p[i].strip():
        i -= 1
    end = i
    while i >= low and p[i].strip() and not RULE.match(p[i]) and not TABS.search(p[i]):
        i -= 1
    text = ' '.join(x.strip() for x in p[i + 1:end + 1])
    top = i + 1
    for k in range(i, max(low, i - 3) - 1, -1):   # the rule over its tabs, a line or two above the question
        if RULE.match(p[k]):
            top = k
            break
    return {'text': re.sub(r'\s+', ' ', text)[:ONE_LINE], 'top': top, 'foot': foot}


def main(argv):
    if argv == ['line']:   # a window on standard input: its question in one line, 0; 1 where it shows none
        q = find(sys.stdin.read().split('\n'))
        if q is None:
            return 1
        print(q['text'] or 'a question')
        return 0
    print('usage: question.py line < window', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
