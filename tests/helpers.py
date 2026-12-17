"""What the tests share: the samples, a fixed "now", and the dashboard's module read with its inputs on the samples.
Every time is UTC, so that the times printed are the same on any machine."""
import os
import sys
import tempfile
import time

os.environ['TZ'] = 'UTC'
time.tzset()

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(REPO, 'web')
SAMPLES = os.path.join(REPO, 'tests', 'samples')
NOW = 1796810400   # Wed 9 Dec 2026 10:00:00 UTC
sys.path.insert(0, WEB)
# The settings of the resources are read from a folder of the tests' own, empty until a test writes one.
CONFIG = tempfile.mkdtemp(prefix='bosun-test-config-')
os.environ['BOSUN_CONFIG'] = CONFIG
os.environ.pop('BOSUN_WEB_TOKEN', None)
# The process table is a folder of the tests' own, empty but for its btime: no session runs outside the queues, whatever
# runs on the machine the tests run on. A test of the sessions outside builds a tree of its own (test_outside.py).
NO_PROC = tempfile.mkdtemp(prefix='bosun-test-proc-')
with open(os.path.join(NO_PROC, 'stat'), 'w') as _f:
    _f.write('btime 1796700000\n')
os.environ['BOSUN_PROC'] = NO_PROC
# Neither the bosun installed nor rpm is asked which version they hold (#122): a test of the versions sets stand-ins.
os.environ['BOSUN_BIN'] = os.path.join(NO_PROC, 'no-bosun')
os.environ['BOSUN_RPM'] = os.path.join(NO_PROC, 'no-rpm')
os.environ['BOSUN_RPMDB'] = NO_PROC
# The database of the load (#166) is in a folder of the tests' own, for this process and each it starts: never the
# person's, ~/.local/state/bosun/bosun.db, which the server of the machine writes.
STATE = tempfile.mkdtemp(prefix='bosun-test-state-')
os.environ['BOSUN_DB'] = os.path.join(STATE, 'bosun.db')

import eta  # noqa: E402
import server  # noqa: E402


def sample(*path):
    with open(os.path.join(SAMPLES, *path), encoding='utf-8') as f:
        return f.read()


def fake_tsp(queue, *args):
    """task-spooler as the samples have it: -l, -i <id> and -S of each queue."""
    if args == ('-l',):
        return sample('tsp', f'{queue}-l.txt')
    if args[0] == '-i':
        try:
            return sample('tsp', f'{queue}-i-{args[1]}.txt')
        except OSError:
            return ''
    if args == ('-S',):
        return sample('tsp', f'{queue}-S.txt')
    if args[0] == '-p':   # a running job's pid: the samples' jobs run as no process of the table
        return '999999\n'
    raise AssertionError(f'tsp asked {args}: the dashboard asks only -l, -i, -p and -S')


def fake_git(*args):
    if args[0] == 'rev-parse':
        return '5555555555555555555555555555555555555555\n'
    if args[0] == 'log':
        return sample('plan-log.txt')
    return ''


class Stub:
    def series(self, hours):
        return {'hours': hours, 'step': 30, 'points': [], 'last': None}


def on_samples():
    """Point the dashboard at the samples. Returns a function that puts it back."""
    saved = {k: getattr(server, k) for k in ('W', 'LOG', 'ISSUES', 'PRS', 'REPORT_PRS', 'ORG', 'TOKENS', 'SAMPLES', 'tsp', 'git',
                                             'windows', 'host', 'LIMITS', 'KPI_ISSUES', 'KPI_FOUND', 'KPI_COMMENTS',
                                             'PROC', 'tmux_panes', 'OUTSIDE', 'BACKENDS_ROOT')}
    w = os.path.join(SAMPLES, 'watch')
    server.W = w
    server.LOG = server.Reread(w + '/watch.log', eta.parse_log)
    server.ISSUES = server.Reread(w + '/issues', eta.parse_issues)
    server.PRS = server.Reread(w + '/prs.tsv', server.parse_prs)
    server.REPORT_PRS = server.Reread(w + '/report-prs.tsv', server.wait_rule.parse)   # none in the samples
    server.KPI_ISSUES = server.Reread(w + '/kpi/issues.json', server.json_or([]))   # none in the samples
    server.KPI_FOUND = server.Reread(w + '/kpi/found-in.json', server.json_or({}))
    server.KPI_COMMENTS = server.Reread(w + '/kpi/comments.json', server.json_or({}))
    server.ORG = os.path.join(SAMPLES, 'organisation.yml')
    server.ORG_CACHE.update(sig='read again')
    server.TOKENS = server.Tokens(os.path.join(SAMPLES, 'transcripts'))
    server.TOKENS.scan()
    server.SAMPLES = Stub()
    server.tsp = fake_tsp
    server.git = fake_git
    server.windows = lambda: {'issue-11'}
    server.host = lambda: (31 * 2 ** 30, 8)   # the build server's 31 GiB and 8 cores
    server.LIMITS = os.path.join(SAMPLES, 'claude-limits.json')
    server.PROC = NO_PROC
    server.tmux_panes = lambda: ''
    server.OUTSIDE = server.outside.Tracker()
    server.BACKENDS_ROOT = NO_PROC   # no check and no placement recorded: a test of the backends (#126) sets its own
    server._info_cache.clear()
    server._slots.update(t=0)
    server._plan_cache.clear()
    server._plans.update(t=0, refs={})

    def back():
        for k, v in saved.items():
            setattr(server, k, v)
        server._info_cache.clear()
        server._slots.update(t=0)
        server._plan_cache.clear()
        server._plans.update(t=0, refs={})
        server.ORG_CACHE.update(sig='read again')
    return back
