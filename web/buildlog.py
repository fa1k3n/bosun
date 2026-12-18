"""A build's log, as the dashboard shows it (#59): where it may be read from, what failed (first), and its sections.

A build's log is /var/tmp/bosun/logs/b<id>.log, which `bosun run-build` writes as the build runs, and puts into Bosun's
database as it ends (#187: the server reads it there, store.Kept.build); where there is neither (a build queued before
bosun kept logs), task-spooler's output file of the job, in bosun's folder. No other file is read: a path is resolved, links
and all, and must be a file of that folder. Python's standard library only.
"""
import os
import re

COPIED = 'bosun: the output the command wrote to '   # the line bosun run-build writes before a file it copies in
TAIL = 40          # the lines shown as the failure where nothing else is known of it

ANSI_RE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]')
RUNNING_RE = re.compile(r'^\s+(?:Running|Doc-tests) (?:(unittests) )?(\S+)')
PANIC_HEAD_RE = re.compile(r'^---- (.+?) stdout ----$')
RESULT_FAILED_RE = re.compile(r'^test result: FAILED\.')
RUSTC_ERROR_RE = re.compile(r'^error(\[E\d{4}\])?: ')
TARGETS_RE = re.compile(r'^error: (\d+ targets? failed):$')
ROBOT_FAIL_RE = re.compile(r'^(.*?)\s*\|\s*FAIL\s*\|\s*$')
ROBOT_COUNT_RE = re.compile(r'^\d+ tests?, \d+ passed, \d+ failed')
RULE_RE = re.compile(r'^(?:-{20,}|={20,})$')


def plain(line):
    """A line as the terminal leaves it: no escape sequences, and only what follows its last carriage return."""
    line = ANSI_RE.sub('', line).rstrip('\r')
    return line.rsplit('\r', 1)[-1]


def kind(lines):
    for ln in lines:
        if RUNNING_RE.match(ln) or ln.lstrip().startswith(('Compiling ', 'Finished `')) or RUSTC_ERROR_RE.match(ln) \
                or ln.startswith('test result: '):
            return 'cargo'
        if ROBOT_COUNT_RE.match(ln) or ROBOT_FAIL_RE.match(ln):
            return 'robot'
    return 'other'


def _block(title, start, end):
    return {'title': title, 'start': start, 'end': end}


def _trim(lines, start, end):
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def cargo_failure(lines):
    out, target, i, n = [], None, 0, len(lines)
    while i < n:
        ln = lines[i]
        m = RUNNING_RE.match(ln)
        if m:
            target = ' '.join(x for x in m.groups() if x)
        m = PANIC_HEAD_RE.match(ln)
        if m:   # a failing test: its output to the next test's or to the list of failures
            j = i + 1
            while j < n and not PANIC_HEAD_RE.match(lines[j]) and lines[j] != 'failures:':
                j += 1
            out.append(_block(m.group(1), i, _trim(lines, i, j)))
            i = j
            continue
        if RESULT_FAILED_RE.match(ln):
            out.append(_block(target or 'test result', i, i + 1))
        elif TARGETS_RE.match(ln):
            j = i + 1
            while j < n and lines[j].startswith((' ', '\t')) and lines[j].strip():
                j += 1
            out.append(_block(TARGETS_RE.match(ln).group(1), i, j))
            i = j
            continue
        elif ln.startswith('error: could not compile'):   # with the line before and after, where they say something
            s = i - 1 if i and lines[i - 1].strip() and not RUSTC_ERROR_RE.match(lines[i - 1]) else i
            e = i + 2 if i + 1 < n and lines[i + 1].startswith('warning: build failed') else i + 1
            out.append(_block('could not compile', s, e))
        elif RUSTC_ERROR_RE.match(ln) and not ln.startswith('error: test failed'):
            j = i + 1   # rustc's message: its lines to the blank line that ends it
            while j < n and lines[j].strip():
                j += 1
            out.append(_block(ln, i, j))
            i = j
            continue
        i += 1
    return out


def robot_failure(lines):
    out, n, suites = [], len(lines), []
    for i, ln in enumerate(lines):
        m = ROBOT_FAIL_RE.match(ln)
        if not m:
            continue
        if i + 1 < n and ROBOT_COUNT_RE.match(lines[i + 1]):
            suites.append(_block(m.group(1), i, i + 2))   # a suite: only the last, the whole run's, is shown
            continue
        j = i + 1
        while j < n and not RULE_RE.match(lines[j]):
            j += 1
        out.append(_block(m.group(1), i, _trim(lines, i, j)))
    return out + suites[-1:]


def analyse(raw, failed):
    """What the page shows of a log: its kind, the failure (blocks of lines, start and end as indexes, the end not
    included) and the sections (cargo: one a target, else one; a file bosun copied in begins its own)."""
    lines = [plain(x) for x in raw]
    k = kind(lines)
    fail = cargo_failure(lines) if k == 'cargo' else robot_failure(lines) if k == 'robot' else []
    if failed and not fail and lines:
        fail = [_block(f'The last {TAIL} lines', max(0, len(lines) - TAIL), len(lines))]
    if not failed and k == 'other':
        fail = []
    heads = []
    for i, ln in enumerate(lines):
        if ln.startswith(COPIED):
            heads.append((i, ln[len(COPIED):].rstrip(':')))
            continue
        m = RUNNING_RE.match(ln) if k == 'cargo' else None
        if m:
            heads.append((i, ' '.join(x for x in m.groups() if x)))
    if not heads or heads[0][0] > 0:   # what comes before: cargo's build, unless a copied file comes first
        first = 'Build' if k == 'cargo' and not (heads and lines[heads[0][0]].startswith(COPIED)) else 'Output'
        heads.insert(0, (0, first))
    secs = []
    for x, (s, title) in enumerate(heads):
        e = heads[x + 1][0] if x + 1 < len(heads) else len(lines)
        if e <= s and secs:
            continue
        bad = any(s <= b['start'] < e for b in fail if not b['title'].startswith('The last '))
        secs.append({'title': title, 'start': s, 'end': e, 'failed': bad, 'open': bad})
    if secs and not any(x['open'] for x in secs):
        secs[-1]['open'] = True
    return {'kind': k, 'failure': fail, 'sections': secs}


# ---- where a log may be read from ----

def _inside(path, folder):
    try:
        real, base = os.path.realpath(path), os.path.realpath(folder)
    except (TypeError, ValueError, OSError):
        return None
    if os.path.dirname(real) != base or not os.path.isfile(real):
        return None
    return real


def log_file(logs, ident):
    """The build's own log, b<id>.log of the logs folder, resolved; None where there is none, or it leads elsewhere."""
    if not re.fullmatch(r'\d{1,9}', str(ident)):
        return None
    return _inside(os.path.join(logs, f'b{int(ident)}.log'), logs)


def output_file(root, path):
    """task-spooler's output file of a job, as tsp -l names it: ts-out.* in bosun's folder, resolved; else None."""
    if not isinstance(path, str) or not os.path.isabs(path) or not os.path.basename(path).startswith('ts-out.'):
        return None
    real = _inside(path, root)
    return real if real and os.path.basename(real).startswith('ts-out.') else None
