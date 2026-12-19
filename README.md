<img src="docs/bosun.svg" alt="" width="72" height="72">

# Bosun

What an IT organisation runs so its teams can work with AI agents, and what their people use to follow their jobs.
Bosun calls `wb` and holds no rule of its own about the work: who may
start what, and what passes, stays in `wb`; Bosun decides only when and where. Its command is `bosun`.

## Its purpose, beside wb, the extension and the First Mate

Each of the four has one purpose. An idea that fails the test of the tool it is meant for belongs to another of them, or to none. The owner decided these on 2026-12-13; only the owner changes them.

- **`wb` ([fa1k3n/watchbill](https://github.com/fa1k3n/watchbill)), for the team: the rules of the work, on this machine.**
  AI agents can work under a standard because roles, confidentiality and assessment are enforced by a program and recorded in git, in the repository on this machine.
  It enforces the team's revision and the organisation's policy (`/etc/watchbill/organisation.yml`).
  It reaches outside only to read a job in and to push its own records.
  It never schedules, queues or waits, never knows another machine, never notifies, never acts for a person, and infers no process.
  *Test: is it a rule of the work, a record of it, or what holds now, here?*
- **The extension ([fa1k3n/watchbill-vscode](https://github.com/fa1k3n/watchbill-vscode)), for the person at this machine: `wb` at their desk.**
  It shows what `wb` says holds and what waits for the person, and runs `wb` commands for them.
  It decides nothing, reads nothing of `wb` but its JSON forms, and knows nothing beyond this machine: a host's launcher it knows only through `wb`.
  *Test: does `wb` already say it here, and does the extension only show it or run `wb`?*
- **Bosun ([fa1k3n/bosun](https://github.com/fa1k3n/bosun)), run by the IT organisation and used by its teams' people.**
  It decides where and when jobs run on the organisation's machines (queues, slots, backends, resources, and a pool for each person's long-running jobs); connects the services the work comes from and goes to (trackers, the forge, notifications); and gives each person a view of their own jobs across every repository and machine (progress, place in the queue, what waits for them).
  It runs commands, and never starts a model itself: an agent runs only as `wb start` (whose runner the organisation's policy decides) or as a person's own command.
  It holds no rule of the work, and never decides what a person must: an acceptance, a signature, a merge.
  *Test: is it something the IT organisation provides, or a person's view of their own jobs in it, and does it leave every rule to `wb` and every model to `wb` or the person?*
- **The First Mate ([fa1k3n/first-mate](https://github.com/fa1k3n/first-mate)), for one person: their watch while they are away.**
  It watches the person's own pull requests, asks them by comment where a decision is theirs, and acts within the limits they set. It never merges, signs or accepts.
  On Bosun it is one of the person's long-running jobs, and Bosun knows nothing of what it does.
  *Test: does it act for one person, across their work, while they are away?*

`wb` never needs the extension, Bosun or the First Mate: every command works and says the same without them.

Its queues: three queues of
[task-spooler](https://viric.name/soft/ts/), and a watcher of GitHub.

- **builds**: the heavy builds, cargo, containers, packaging.
- **sessions**: a person's commands, each in a window of the tmux session `watchbill`.
- **plans**: planner rounds of `wb` (`wb start planner`), each in a window `plan-<issue>`, so a
  planner never takes a slot from a piece being built. The job ends with its round, with the exit status of `wb start
  planner`, and the next plan starts; its window may stay open (#173). Where the host has a checkout of unattended rounds
  (`BOSUN_UNATTENDED_CHECKOUT`, #181), the round runs unattended there, on this machine, and ends by itself.

**Bosun never starts a model itself** (#143). It runs commands: `wb start`, whose runner the organisation's policy
decides, builds, and a person's own commands. A session runs the command it was given; a tracker's sessions run the
tracker's command. No line of Bosun's code starts `claude` or another model.

Each queue's slots are what fits the host (see Resources below), or a count set by hand.

**One server, and backends.** Bosun runs on one host, and places sessions and builds on backends: this machine, or
machines it reaches over ssh (see Backends below). A planner round goes where a session goes (#147). Bosun is a bridge until `wb` starts
the roles; it decides only when and where a job runs, and holds no rule.

It is a tool for building Watchbill, kept apart from it. `wb` never needs it, and it holds no rule of
Watchbill's process: the briefs say how a piece is run, and in time `wb start` decides what may start.

Its architecture, in C4, with the decisions it asks of the owner, is in [docs/architecture/](docs/architecture/README.md).

## Use

```
bosun                        what runs and waits, one line a job; bosun help for the rest
bosun -f                     the same, kept up to date
bosun enqueue 681            a session that takes issue 681 from where it stands to ready
bosun enqueue bosun#12       the same for issue 12 of the tracker bosun (or fa1k3n/bosun#12): a session bosun-12
bosun tracker                the trackers: where work is queued from, what is queued, its brief and command (add, set, remove)
bosun attach issue-681       go into its window (Ctrl-b d to leave)
bosun out b12                the last lines of build 12's log
bosun out -f b12             follow a build's log
bosun watch -n               what the watcher would do now
bosun move issue-415         a waiting job to the front (or: before issue-520, after issue-520)
bosun stop s55               stop session 55 (b12 a build), running or queued
bosun plan -n 712            what bosun plan 712 would do: the issue taken into a plan, the planner round
bosun plan 712               queue a planner round for issue 712 (window plan-712); --on laptop pins it to a backend
bosun role coder 712         queue a coder round of issue 712's plan, unattended (window coder-712; also reviewer, fixer)
bosun backend                the backends: where each is reached, its state, its slots in use, what it has
bosun backend add laptop me@laptop   a backend over ssh, checked at once
bosun session x --on laptop -- my-agent /var/tmp/x-brief.md
                             a session whose window runs my-agent, pinned to a backend (--needs podman: one that has podman)
bosun run -- wb start coder ring-clear   run it in this terminal once a session slot is free
bosun queue --mine           your run jobs, with their place in the queue, and your long-running jobs (--format json for a script)
bosun run --detach --label feed -- my-watcher --every 5
                             a long-running job of yours, outside the slots, until stopped (--pin: in the page's header;
                             --restart: started again after a boot)
bosun stop l:feed            stop your long-running job feed (l:<user>:<label> another person's)
```

`bosun plan [--on <backend>] <issue> [<plan>]` works in the checkout (`BOSUN_CHECKOUT`). It finds the plan that holds the issue from
what `wb` says (`wb plan list` for the plans, `wb plan show` for the issues of each), and queues
`wb start planner <plan>` in `plans`. Where no plan holds the issue, it takes it in first, with
`wb plan -b <plan> --from github <issue>`. The new plan's name is by default `<issue>-<words>`, the first three words of
over 3 letters of the issue's title; a name that starts with `issue-` is refused, as the branch would read
`issue-issue-…`. Given a plan that is there, by its name or a prefix of its hash (7 digits or more), it starts the
planner on that plan and takes nothing in, and says so where that plan does not hold the issue. It refuses, and takes nothing in, where another plan than the new one named
holds the issue, where more than one does and none is named, and where `wb` could not read a plan. It refuses an issue that has a
planner queued or running already, or whose last round's window is still open (#173): close it, or wait for the watcher to. It never accepts a plan: `wb accept` is the owner's.
The round runs where a session would (#147): on the backend it is pinned to (`--on`; an unknown one is refused, exit 2),
else the first in the file's order with a free session slot that may take work, in that backend's checkout (see
Backends). `bosun plan -n` says where it would go now, `… on laptop in /var/tmp/watchbill`, or `…; it waits for a
backend: <why>`. The plans are read in this host's checkout, as before: `wb plan list`, `wb plan show` and `wb plan -b`
run here.

**Unattended rounds** (#181). The setting `BOSUN_UNATTENDED_CHECKOUT` names a checkout of this machine's own for
unattended rounds, e.g. `~/Documents/github/watchbill-unattended`, whose git config holds `watchbill.signingkey`, the
host's own key, one that `.watchbill/signers` holds with the role `unattended` alone (fa1k3n/watchbill#889), e.g.
`git -C ~/Documents/github/watchbill-unattended config watchbill.signingkey ~/.ssh/wb-unattended.pub`. A checkout of its
own, because `wb` takes the key from git's config and strips every `GIT_*` variable before the git calls that decide
trust, on purpose: no environment of git can say it, and the person's checkout keeps the person's key. It is one of
Bosun's settings, kept in `~/.config/bosun/bosun.env` (`BOSUN_CONFIG`), a line
`BOSUN_UNATTENDED_CHECKOUT=~/Documents/github/watchbill-unattended` (a leading `~/` is the home), which the command line,
the queues' jobs and the watcher all read; the environment's, where it has one, comes first (set empty, it turns the
setting off). A queued round reads it in the environment of the command that queued it, as task-spooler runs a job in
its client's: `BOSUN_UNATTENDED_CHECKOUT= bosun plan 712` queues a person's round though `bosun.env` has the setting,
and the watcher, whose unit has none, takes `bosun.env`'s. Where it is set, Bosun runs a round of `wb` in that checkout as `wb start <role> <plan> --unattended`, after
a `git fetch` there: the branches and `refs/watchbill/*` of origin, then of the person's checkout (`BOSUN_CHECKOUT`),
so that a plan taken in there, or a base only a branch there holds (one never pushed), is there too. Each is fetched into
a place of Bosun's own (`refs/bosun/origin/*`, `refs/bosun/checkout/*`), then made where the unattended checkout has it
not, or moved on where it is behind; one that is ahead or elsewhere there is left as it is, and so is a branch checked
out there. The fetch takes these refspecs alone (`--refmap=`), so the checkout's own fetch line of `wb`'s
(`+refs/watchbill/plans/*:refs/watchbill/plans/*`) moves no plan's ref back. One round fetches at a time in the
checkout (a lock in its git folder, `flock` where there is one, else a folder made by `mkdir`): rounds that start
together wait for each other's fetch, and do not fail on each other's locks of the same refs. `wb` decides what may start unattended, and its stamp says `started: unattended`; Bosun only passes
`--unattended`.

- `bosun plan` runs the planner so, on this machine, whose checkout it is: with a file of backends (#147), the round is
  pinned to this machine's backend, and `--on` another is refused. The round ends by itself, and the job with it, and
  the next plan starts. `-n` says `wb start planner <plan> --unattended, on <backend> in <checkout>, after git fetch from
  origin and <the person's checkout>`. The job's words are those of a person's round, the plan the last, and the
  setting is read as the round runs.
- `bosun role [-n] coder|reviewer|fixer <issue> [<plan>]` queues one round of the role in the sessions queue, pinned to
  this machine's backend (the checkout is this host's), in a window `<role>-<issue>`, on the plan that holds the issue
  as `bosun plan` finds it, or on the plan given; it takes nothing in (`bosun plan <issue>` does). Its window runs the
  round with `exec`, so the window and the job end with it, with its exit status. The tester is refused: it is a
  person's gate (#758), and `wb` refuses it unattended. Without the setting every role is refused, as `wb start` with
  no terminal is (#65): start it at a terminal, or through `bosun run`.
- What `wb`, its runner and the fetch say on standard error shows in the round's window as it comes, all of it, and is
  kept for the outcome; a process the round leaves behind does not hold its job.
- **A round that does not end well** (a refusal of `wb` at a gate, as an open question of the plan, or a fetch that
  failed, when `wb` is not run) ends its job with its exit status, and `wb`'s own first line (one that begins `wb `, as
  `wb start coder: limit: …`; else the last line said, as `bosun: git fetch from origin in <checkout> failed; wb start
  was not run`) is its outcome: a line of the watcher's log, `<name>: <p|s><id> wb ended with <status>: <line>`, which
  the page's History shows as the row's outcome. A planner's window is closed with it, so the issue's next round is not
  held by it. Bosun never queues it again, after a boot neither.

Without the setting, nothing changes: a round is a person's, in `BOSUN_CHECKOUT`. A planner round the watcher queues
again after a boot stays unattended, as the watcher reads the same settings file; so does a role's round, whose job runs
`bosun run-unattended`, which reads it as it runs.

**Every build keeps its own log** (#59). `bosun build` and `buildwait` queue the command under `bosun run-build`, which
keeps its output, standard output and error, in `/var/tmp/bosun/logs/b<id>.log` as it runs (and in task-spooler's output
file, as before). Where the command sends its output to a file of its own with `>`, that file is copied into the log
when the build ends, after a line `bosun: the output the command wrote to <file>:`, if the build wrote it. A log is kept
as long as task-spooler keeps the job (`BOSUN_KEEP`, or until `bosun clear`), and removed with it by the watcher; where a
queue does not answer, nothing is removed. `buildwait` says the build's id on standard error, and the brief asks
sessions not to redirect a build and to read its log with `bosun out b<id>`.

**Stopping a job** (#62). `bosun stop <b|s|p><id>` stops a build or a session, running or queued; the dashboard's Stop
button runs the same. A running build is stopped at once (`tsp -k`); its log is kept, and its last line says it was
stopped, by whom and when. A running session is ended cleanly: what it is doing is interrupted (Escape), `/exit` is sent
to its window, and the window is closed once its command has ended (`/exit` ends Claude Code), which ends the job; only where it has not ended
within a minute (`BOSUN_STOP_WAIT`, 60 seconds) is it stopped hard, `tsp -k` of its job and then its window killed. A
queued job is taken out of the queue (`tsp -r`); a queued issue's session is also unassigned from the bot, so that the
watcher does not queue it again, and the bot comments `[dequeued] … stopped by the owner` on the issue. A planner
job (`p<id>`) is taken out of the queue while it is queued (#174); a running round is refused: it is stopped through
`wb stop` (fa1k3n/watchbill#534), which records the round as cancelled and takes its work back; until then, end it by hand with `bosun attach plan-<n>`, then `/exit` (on a backend over ssh, `attach` reaches it there, #147). A
round whose job runs but still waits for a backend has no window yet, and a mark that says so (`<label>-p<id>.waiting`):
it is stopped (`tsp -k`), as nothing of it runs. Every stop is a line in the
watcher's log: the job, where it came from (the command line, or the page and its address), and the time.

**A command run through the queue** (#128). `bosun run [--on <backend>] [--needs <word>,…] -- <command…>` runs a
command in the caller's terminal, in the foreground, once a session slot is its, so that a person's `wb start` waits its
turn as the queue's sessions do (`wb` names the launcher in the organisation's file, fa1k3n/watchbill#794). It queues a job
in `sessions` labelled `run:<user>:<label>`, the label the command's last word (`ring-clear` for `wb start coder
ring-clear`), the user `id -un` (`BOSUN_USER` where it is set). While it waits it says one line on standard error, kept
up to date in place, `⏳ queued on nuc: 2nd in line, about 8 min`, and sets the terminal's title, `ring-clear · queued #2`
(on a terminal only; elsewhere a line each time the text changes, and no title). The place counts every user's jobs
waiting before it that can go to its backend: one pinned to the same backend, or a session pinned to none; the time is
the ETA of a queued session, and is left out where there is none. When the slot comes it says `▶ started on nuc` and runs
the command with `BOSUN_JOB=s<id>` in its environment, and exits as the command did. Not pinned, it runs on this
machine's backend, as the command is the caller's, in the caller's folder, on the caller's files; `--on` sends it to
another (an unknown one is refused, exit 2), where it runs as `ssh -t <host> 'cd <checkouts>/watchbill && BOSUN_JOB=s<id>
exec <command>'`; a backend that runs no sessions or lacks a word of `--needs` is refused, exit 1. Ctrl-c while it waits
(and SIGTERM, SIGHUP) takes it out of the queue, exit 130 (143, 129). The job in the queue is a placeholder, `bosun
run-hold`, which holds the slot: when its backend takes it, it writes `/var/tmp/bosun/run/<key>.granted`, and it ends
when the command has (the caller writes `<key>.done`, its exit status, which the job ends with) or when the caller's
process is gone, so a caller that died never holds a slot. The run's record, `<key>.json`, written once, holds its user,
the caller's pid and process group, its backend, folder and command. On the page it is a session row, `ring-clear ·
falken`, with its command; it has no window and no report, so neither the page nor the watcher reads, stalls or closes
one, and `bosun out` and `attach` refuse it. `bosun stop` of a running one sends SIGTERM to the caller's process group (its
pid where that group is the stopper's own); a waiting one is taken out of the queue. `bosun queue --mine [--format json]`
lists the caller's own run jobs, queued and running, each with its place (`#2`), its backend and the ETA; other users'
jobs count in the places and are not listed. Its JSON is one line, `{"format":1,"jobs":[{"id":12,"label":"ring-clear",
"queue":"sessions","state":"queued","place":2,"backend":"nuc","user":"falken","eta_min":8}],"long":[…]}`, the place and
the ETA `null` for a running one; it exits 0 with none. `long` holds the caller's long-running jobs (see Long-running
jobs below), each `{"label","user","state":"running"|"not running","since","backend","unit","pinned","rss","cpu"}`, the
memory and the CPU time `null` where it does not run. `web/runs.py` keeps the rules of the place and the record.

The ETA of a session is a forecast, and changes nothing. A piece takes the median length of past sessions of its label (`BOSUN_SIZES`, by default `feature enhancement defect`, else `other`), from the watcher's log; a label with under 3 sessions takes the median of all of them. A blocked piece follows its blockers, on a line `held`. The labels are those the watcher last read, so `bosun` asks no network. Builds and planner rounds have no ETA. An outside `wb start <role>` on the page takes the median of that role's earlier runs the watcher saw, and has none under 3 of them (#109; see Resources). The time a person takes to answer or merge is not in it; `bosun -v` gives the medians.
The rule is kept in one place, `web/eta.py`, which `bosun` runs and the dashboard imports.

## Long-running jobs

A long-running job is a person's command that runs until it is stopped (#143): a watcher of their own, a feed, an agent
of theirs such as the First Mate. Bosun knows nothing of what it does. It runs outside the work slots: it never goes
through a queue, and never takes a session or build slot.

`bosun run --detach --label <label> [--pin] [--restart] -- <command…>` starts one and returns at once, saying in one
line what it started. It is the caller's (`BOSUN_USER`, else `id -un`). The label is `[A-Za-z0-9_-]+`, with no dot, so that it never
ends in a unit's suffix such as `.service`. Two starts at once take turns: the pool's check, the start and its record
are one step, under a lock (`/var/tmp/bosun/long/lock`). It runs on this host, for now: `--on` and `--needs` are refused (exit 2). It runs as a transient systemd user service,
`bosun-long-<user>:<label>`, in the caller's folder, with the caller's `PATH`, under the pool's memory cap and no swap
(`MemoryMax`, `MemorySwapMax=0`). Its output, standard output and error, is appended to
`/var/tmp/bosun/logs/bosun-long-<user>:<label>.log`, beside the builds' logs.

**The pool** is IT's, in the resources settings (`~/.config/bosun/resources`) and the page's Settings, with the others:
`long_per_person`, how many each person may run at once (1); `long_total`, how many may run at once in all (4); and
`long_memory_gb`, the cap of each (2). 0 closes the pool. A start is refused (exit 1), saying which limit and what holds
it, where the person already runs that label, or runs as many as `long_per_person`, or as many as `long_total` run in all.

**Records, not state.** Each start is a record, written once in `/var/tmp/bosun/long/`: the user, the label, the command,
its folder, its start, the backend and the unit. A pin and an unpin are records of their own. What runs now is worked
out each time from the process table: a process whose cgroup is the job's unit is the job's, and its memory and CPU
time are the sum over them. The newest start is the job; a new start is not pinned until it is pinned again.

**Stop.** `bosun stop l:<label>` stops the caller's job, `bosun stop l:<user>:<label>` another person's
(`systemctl --user stop`, so the user's own systemd). The record stays: the job shows as not running. The stop is a
record of its own, so a boot does not start it again. Each stop is a line in the watcher's log.

**After a boot** (#151). A job started with `--restart` (a record of its own, with the `PATH` it was started with) is
started again by the watcher's first pass after a boot, where it was started before the boot, does not run, and was not
stopped with `bosun stop`: as `bosun run --detach --restart`, in its folder, with that `PATH`, so under the pool's
limits, and with `--pin` where it was pinned. The log says `l:<user>:<label>: started again after the boot`, or, where the
pool refuses it, `not started again after the boot:` and why; it is tried once. The watcher runs as one person: another
person's job marked `--restart` is left to them, and the log says so. A job not marked stays stopped, and the log says
`l:<user>:<label>: not running after the boot, and not marked --restart; it stays stopped`; it lists as not running.

**Pin.** Any long-running job may be pinned: `--pin` at its start, or the page's Pin, which writes a pin record; Unpin
writes an unpin record, and the newest wins. A pinned job is an icon in the page's header, green while it runs and grey
when not, its title the label and the state; a click opens its pane. No tool is a case of its own.

**Where it shows.** Plain `bosun` lists them under `long-running jobs:`, each person's together: running or not, since
when, the backend, and while it runs its memory and CPU time; `pinned` and `restart` where they are. `bosun queue --mine` lists the caller's own. On the page,
they are under Running, each with its label, person, since when, backend, memory, CPU, state, Stop and Pin or Unpin (with
the token), and its pane says whether it is started again after a boot; the Resources page lists what runs on this host outside the slots, with its memory, and so does this
machine's card in Settings → Backends, found by each job's `backend`. The state the page reads has `long`, each job's
fields (`restart` among them), `long_pool`, and `boot` (#151): `since`, when the host booted, and `back`, what came back
after it.
`POST /api/stop/long/<user>/<label>` runs `bosun stop l:<user>:<label>`, and `POST /api/long/pin` or `/api/long/unpin`,
with `{"user": …, "label": …}`, writes the record; each needs the token, as Stop does.

A process under a long-running job's unit is that job's: it is not a session outside the queues, and takes no slot.

## Resources

A resource is what a job needs that is limited: the host's memory and cores, Claude's usage, each queue's slots, and
Ollama, a GPU or a HIL rig where a runner's `uses:` names them (capacity 1). A person is not a resource.

**What a job needs** is declared in `~/.config/bosun/resources`, `key=value` lines, with defaults when the file or a key is
missing: a build 6 GiB and 4 cores (`builds_memory_gb`, `builds_cores`), a session 2 GiB and 1 core, a planner round 2 GiB
and 1 core (`sessions_…`, `plans_…`); the host keeps back 4 GiB and 1 core (`reserve_memory_gb`, `reserve_cores`).

**Of the whole Bosun, or of one machine** (#189). What a job needs, the pool of long-running jobs, the warning of a job
waiting for a slot and Claude's budget and warning are of the whole Bosun, and stay in this file. What a machine keeps
back, its slots and its warnings for the load, the memory available and the swapping are its own: they are set on its
backend (`<name>.reserve_memory_gb`, `.reserve_cores`, `.sessions`, `.builds`, `.plans`, `.warn_load_pct`,
`.warn_available_pct`, `.warn_swapin_per_s` in `~/.config/bosun/backends`, see Backends). This machine's, where its
backend has none, are the keys of this file that held them before (`reserve_…`, `<queue>_slots`, `warn_…`), so an
install of before works as it did, with no migration; `bosun backend set` of one on this machine moves it to its backend,
and clears that key here. With no backends file they stay here: `bosun backend set` of this machine's own writes them
here and makes no backends file, which would turn on the placement by backends (a key of the backends alone, as `has`,
still writes the file, as before). `POST /api/settings` of one of them is saved here where no backend in the file is this
machine, and refused (400, naming its backend and `POST /api/backend/set`) where one is, as it would not hold.
`web/resources.py` reads them so for all that fits the slots and warns.

**The slots** are what fits: each queue has one, then a slot more is given to each queue in turn (builds, sessions,
plans) while every slot's need still fits in the host less its reserve, in memory and in cores. A queue is never left
with none. `builds_slots`, `sessions_slots` or `plans_slots` sets a count by hand, which holds over what fits. The
watcher works them out on each pass and sets a changed count with `tsp -S`; a running job is never stopped. With the
defaults, the build server (31 GiB, 8 cores) has builds 1, sessions 2, plans 1: a second build would need 4 cores
more. `python3 web/resources.py slots` says what fits here.

**A build's cap.** `bosun build` runs a build under its declared memory, `systemd-run --user --scope -p MemoryMax=<n>G
-p MemorySwapMax=0`, so a build that needs more fails alone, not the host. A build whose command has a cap of its own
(`MemoryMax=` or a container's `--memory`) is not wrapped again, and where there is no user systemd it runs as it is.

**Claude.** Claude Code gives a status line command the plan's own usage: `rate_limits.five_hour` and
`rate_limits.seven_day`, each its `used_percentage` and `resets_at` (seen in Claude Code 2.1.340). `bosun statusline` is
such a command: it keeps only those fields, in `/var/tmp/bosun/claude-limits.json`, and prints them. A person puts it in
their own Claude Code settings, `"statusLine": {"type": "command", "command": "bosun statusline"}`; Bosun writes no
settings of Claude's. Until a session has, the dashboard counts the tokens of
the last 5 hours and 7 days from the transcripts against a budget (`claude_budget_5h`, `claude_budget_7d`), and says
the line to set.

The figure is of when a status line last wrote it, and only a session that shows a status line does (one run with
`claude -p` shows none), so the dashboard says its age beside it, "as of 12 minutes ago" (#188). Past an hour it is
grey, with the time it is from, "as of Sat 11:59, 4 days ago", never shown as now: its per cent does not warn, and the
chart of Claude's use takes no sample of it. Where no status line has written it for a day, `bosun watch` says so once
in its log, with the line to put in Claude Code's settings, and says it again only when that changes; with no file at
all, the day counts from the pass that first found none (a file that holds no time and no window is as none). Once a
kept figure is over a day old, Claude on the dashboard has a yellow "!" saying the same.

**Warnings.** A resource over its threshold is marked on the dashboard with a "!" in a yellow badge, red at or past
100 % (the load at or over the cores, memory under 5 % available, Claude's limit reached), with a tooltip saying what is
over and by how much. The thresholds are in the same file, with defaults: the cores when the 5-minute load is over 90 %
of them (`warn_load_pct`); memory when available (`MemAvailable`) is under 15 % of the total (`warn_available_pct`), or
when pages are swapped back in faster than 100 a second over each of the last two samples, so that one spike does not
warn (`warn_swapin_per_s`, from `pswpin` of `/proc/vmstat`). The amount of swap in use does not warn: on zram it holds
idle pages, harmless where they sit. `warn_memory_pct` and `warn_swap_gb`, of before, are ignored where a file still has
them; Claude when the 5-hour window or the week is over 80 % (`warn_claude_pct`), or when no status line has
written its use for a day (#188); a queue when a job has waited
longer than 30 minutes for a slot, from when it was queued (`warn_wait_min`). A warning only shows: it starts and stops nothing.

**Sessions outside the queues** (#66). A `wb start <role> <plan>` or a `claude` run by hand, or an Ollama runner, holds
memory, cores and Claude like a job of the queues, so Bosun finds them: in the process table, `/proc`, and nowhere else
(no record of `wb` is read; `web/outside.py`). A process is a queue's, and not outside, where it or a
parent of it is a running job of a queue (`tsp -p`), or where its terminal is a pane of a window Bosun made for a running
session or planner round (one left open after its round ended is no running one's, #173; a window here of the name of
one placed on a backend over ssh is not its, as its window is there, #147). Of a tree, only its top is a session: a `claude` under a `wb start` is that wb's, and its
memory counts in it. `bosun` lists them too, under "outside the queues".

**Each is a row of Running** (#179), among the queues' jobs and in the same columns, as a session's row: its kind, `plan`
for a `wb start planner`, `session` for another role, a `claude` or an Ollama runner, with a tag **outside** beside it, as
no queue holds it; its activity, the plan's name and the role (`821-status-says-what · planner`), else its command, and
`pid <pid>`; its model and tokens; its time, against its median, and its ETA (below); and its load line (#159, #162),
sampled from its pid as a build's is from task-spooler's. Its model and tokens are those of its transcript, matched as a
job's are (#170, Tokens below) in the folder its `claude` runs in alone, and from that claude's start (a `wb start` may
take minutes before it starts one): `outside.py` reads both in the process table (`/proc/<pid>/cwd` of the first `claude`
of its tree; before there is one, the `wb start`'s own folder and start; `outside.py` reads no transcript itself, the
server does). A run whose folder cannot be read has no tokens, rather than another session's. There is no Stop for it: it is not
Bosun's to stop, and the cell says **outside**, and **suspended** before it (state `T`, as after Ctrl-Z), with since
when where the dashboard saw it stop, and its warnings (below). A click opens its pane, as a session's: its state, its
command, its terminal (its tmux `session:window`, "an ssh terminal", or the terminal), its pid, its folder, its memory
(the resident memory of its tree), its load and its tokens by model. The filter takes it by its kind and by the word
`outside`. An outside `wb start` that ended goes into **History**, marked outside as in Running, with the same activity,
from the watcher's log of it (below): from its start to the watcher's pass that no longer saw it, so up to a pass late;
its exit is not known, and its outcome is "ended". Its tokens are those of the transcript in the folder and from the
start of its claude that the log kept; a run logged before the log kept them has none. Its load line is kept as a
session's is (#166). A run is its pid and its start: its row and its pane are `outside/<pid>@<start>`
(`/api/job/outside/<pid>@<start>`), so a pid used again is another row. Of the runs that ended, only those History can
still hold (the newest 300) are matched and sent. A row outside the queues gives no notice (Notices below): no queue
started it, and an Ollama runner comes and goes at each load of a model. A `claude` or an Ollama runner run by hand is
not logged, and leaves no entry. The resource boxes show each as taken ("outside"), and a click on one opens its pane.

A `claude` in a window named `delegate`, or with `BOSUN_SESSION=delegate`, is outside the queues as any other: the First
Mate left Bosun (#143), and Bosun no longer marks its session. A process under a person's long-running job's unit (its
cgroup, `/proc/<pid>/cgroup`) is that job's, and not outside the queues (see Long-running jobs).

An outside `wb start <role> …` has the bar "of its median" and an ETA, as a session has (#109), from the median length
of that role's earlier runs as Bosun has seen them. The watcher's pass logs a line when it first sees one, `outside: wb
start planner <plan> (pid <pid> from <start>): seen`, once it sees its `claude`, `…: its claude from <start> in
<folder>` (#179, for its tokens in History; a folder with a line break in its name is not logged, and that run has no tokens), and one when it no longer sees it, `…: ended; planner ran
<seconds>s`, the time from its first sight. The command is the `wb start` up to its plan, options before its role and
all, each word quoted as a shell would take it, so that a value of several words (`--needs_person 'a text'`) is one word
again when it is read for History's activity and the role of the `ended` line, as Running reads the process table; an
option longer than 40 characters, with its value, is cut with …, but never the role and plan, and a line break in a
word is logged as a space, so that no value makes a line of its own. A line logged before the words were quoted is read
at its spaces, as it was. A run under 5 minutes did no work and is left out of the median (History
has it). With fewer than three
runs of a role there is no bar and no ETA. Other outside commands (a `claude`, an Ollama runner) have none.

They are counted. Each session outside takes a slot of the sessions queue, shown taken ("outside") in the resource
boxes, and its need (`sessions_memory_gb`, `sessions_cores`) is taken from the host before the slots are fitted: a
suspended one holds its memory but not its cores. Where the queues' one slot each no longer fits beside them, the
sessions queue gives its slots up, down to none; a count set by hand gives up one for each running outside. As
task-spooler keeps one slot at least, a session of the queue that starts while there is no room waits before its window
opens, and says so once in the watcher's log (`resources.py room`). An Ollama runner is shown with its memory and takes
no slot: it is a model's server, not a session. The sessions queue warns of a session outside that has run longer than
the longest session or planner round of the queues' history, that has been suspended over 10 minutes, or that has added
no CPU time for an hour (the last two from what the dashboard has seen since it started).

**Heavy builds outside the queue** (#153). A heavy build that runs on this machine counts in "builds", whoever started
it: a session of the queue, a session outside, a long-running job, or a person in a terminal. It is found in the process
table too, by its program and its words, never by a shell's text: `cargo` where it compiles (test, build, check, clippy,
run, bench, doc, install, nextest and the like; not fmt or metadata), `rustc`, `podman`, `docker` or `buildah` that runs
or builds a container, `rpm.sh` and `rpmbuild`. Only the top of a tree counts: a `rustc` under a `cargo` is that
cargo's. So is one that an `sccache` server runs: a `rustc` given to `sccache` with no `cargo` is not counted. What runs
under a job of the builds queue is that job's, counted once. What runs inside a container, under its monitor or under a
container's daemon or runtime (`conmon`, `containerd`, `dockerd`, `buildkitd`, `runc`, `crun`), counts by the
container's client: so **a detached container is not counted**, as its client has ended, nor is what is started in one
that runs already (`podman exec`). Each takes a slot of this machine's builds: the header, the resources' builds line,
the backend's row and card and `bosun backend` count it in what is used (`builds 1/2`), and its box is dashed, "outside
· cargo test". It is shown by its program and subcommand alone, as the rest of a command may hold a secret. The queue's
slots (`tsp -S`) stay as they are; a build of the queue that finds them full with these waits (see Placement).

**A container counts for as long as its client runs**, whatever it does: a database or a server started with `podman
run` in the foreground, in a terminal, a session or a unit, holds a build slot until it ends. With one slot, or with as
many of them as there are slots, no build of the queue starts on this machine meanwhile, and a session that waits for a
build beside its own container waits without end. Start a service detached (`podman run -d`): it is then not counted.

## Backends

A backend is a machine that runs sessions and builds (#126): this machine, where Bosun runs, or `user@host` reached over
ssh, as the laptop over Meshnet. Each has its own slots for sessions and for builds, and its own cap for a build's
memory. A planner round is placed on them as a session is, and takes one of its backend's session slots while it runs
(#147); the plans queue itself, and its slots, are this machine's.

**The file** is `~/.config/bosun/backends` (beside `resources`), `key=value` lines keyed by the backend's name
(`[a-z0-9-]+`). The order of the file is the order a job is offered to them.

```
nuc.host=local             this machine (absent, the same)
nuc.sessions=2
nuc.builds=2
laptop.host=me@laptop      reached over ssh
laptop.sessions=1
laptop.builds=0            0: it runs no builds
laptop.build_memory_gb=6   a build's cap there (builds_memory_gb of the resources where not set)
laptop.available=reachable always: it should answer; reachable: asleep or away, it is skipped with no error
laptop.has=gpu-free        the owner's words, beside what its check finds
laptop.checkouts=/var/tmp  its checkout of the repository is <checkouts>/watchbill
laptop.drain=1             what runs there finishes; nothing new is sent
nuc.plans=1                this machine's planner rounds' slots: the plans queue is its (#189)
nuc.reserve_memory_gb=4    what it keeps back, memory and cores (reserve_cores)
nuc.warn_load_pct=90       its warnings: the load (% of its cores), warn_available_pct, warn_swapin_per_s
```

With no file there is one backend: this machine, named by its short host name, available always, its slots those of
Resources above. So an install with no backends works as before. This machine's slots, where the file sets them, hold
over what fits. `web/backends.py` is the one reader of the file; `bosun` asks it.

**The check.** `bosun backend check <name>`, and the watcher on each pass for a backend whose last check is over 10
minutes old, reaches the backend (here, or `ssh -o BatchMode=yes -o ConnectTimeout=5 <host>`) and finds in one call:
whether it answers, `wb --version`, whether `wb check` passes in its checkout (`<checkouts>/watchbill`, or
`BOSUN_CHECKOUT` here), its OS (`/etc/os-release`), which of `podman`, `claude` and `ollama` it has, its load and its
cores. Each check is a record, `/var/tmp/bosun/backends/<name>/check-<epoch>.json`, written once and never changed; the
newest is what holds. What a backend has is what its check found and the owner's words. Whether its `wb` matches the
pin of the repository is `wb check`'s rule: Bosun only reads its exit. Credentials stay on each backend, set up once by
the owner (Claude logged in, gh); Bosun copies no secret.

**Its state** is drained, where it is drained; else unchecked (no check yet), asleep (it did not answer), wb differs
(`wb check` failed there), or online.

**A backend takes a job** only where it runs that kind (its slots over 0), it is not drained, its latest check found it
and its `wb` matching the pin, and it has every word the job needs. This machine takes work before its first check, as
it did before backends. A backend available when reachable that does not answer is skipped with no error; one available
always that does not answer takes nothing either, and the watcher says so once in its log, as it says once that a
backend's `wb` differs.

**The queues' slots.** The watcher sets the slots of the sessions and builds queues (`tsp -S`) to the sum, over the
backends that may take work now, of their slots of that kind, one at least. A running job is never stopped.

**Placement.** `bosun session <label> [--on <backend>] [--needs <word>,…] -- <command…>`, and `bosun build` and `buildwait`
with the same two options before the label, keep them in the job's command, where `bosun -v` and the page read them back. An
unknown backend is refused at once, exit 2. `bosun enqueue` passes the tracker's needs. When task-spooler gives the job a slot,
`run-session` or `run-build` chooses its backend: the one it is pinned to, else the first in the file's order with a free
slot of its kind and every word needed; a slot in use is a running job placed there, or, for a job from before
backends, this machine's. A planner round's job, `run-plan`, chooses as a session's does, and its round takes a session
slot there (#147); a round from before, with no record, takes none. Where none can take it now (its backend full, drained or away), the job waits, says so once in
the watcher's log (`<label>: s<id> waits for a backend: <why>`), and looks again every 30 seconds. Its placement is a
record, `/var/tmp/bosun/backends/placed/<s|b|p><id>.<epoch>`, holding the backend's name, written once before it starts (a
queue started anew gives its ids again: the newest record of an id is its job's). With no file nothing is recorded,
and `--needs` asks nothing of the one backend. A running session is never moved.

A heavy build outside the queue (#153) takes a slot of this machine's here too: a build goes to this machine where its
running builds, those outside the queue and itself are no more than its slots, else to another backend or it waits as
above, and the log says why (`… build slots in use, 1 by a build outside the queue`). With no file a build is held only
while one runs outside the queue, and else starts at once. Of two builds that wait so, the one queued first goes first.
A build that waits for a backend has a mark, `/var/tmp/bosun/logs/.b<id>.waiting`, from the first refusal until it is
placed. task-spooler runs it, but it has not started: the page shows it under Queued (in `/api/state` with `waiting`), it
counts in no slot, and its session says `waiting for a build slot`. It is in no order any more, so it has no grip. The
mark goes as the build is placed or stopped, and one a killed build left goes with its job, or when its id is used again.
Where the process table cannot be read, none is counted and no build is held.

**A session on a backend over ssh** runs in a window of the tmux session `watchbill` there: the brief `bosun enqueue`
wrote for it, where there is one (`<reports>/<label>-brief.md`, `wb-<n>-brief.md` for `issue-<n>`), is copied to the
same path there (`ssh <host> 'cat > <path>'`; a brief is no secret), the window is opened over ssh as one is opened here
(the tmux session made where it is not, #152), in `<checkouts>/watchbill`, its command typed into its shell, and the job waits
until the window is gone, asking over ssh every 30 seconds. An ssh that fails while it waits is not the window gone: the
laptop may sleep; it is said once in the log, and the job goes on waiting. The watcher reads its report there, `stat` and the first lines
of `<reports>/<label>-report.md` over ssh, reads its pane there for a stall or a question, and closes its window there.
`bosun stop` sends `/exit` to it there; `bosun attach <label>` runs `ssh -t <host> tmux attach -t watchbill:<label>`; `bosun
out s<id>` reads its pane there.

**A planner round on a backend over ssh** (#147) runs as a session there: its window `plan-<n>` is opened over ssh in
`<checkouts>/watchbill`. `wb plan -b` pushes the plan's ref to `origin`, and `wb start` fetches nothing, so the plans'
refs are fetched there first, `git fetch origin 'refs/watchbill/plans/*:refs/watchbill/plans/*'`, with no force (a
fetch that fails is said in the log, and the round starts with what that checkout has). Then `wb start planner <plan>` is typed into it under the small `sh` that writes the round's exit
status (#173), to a file there, `<reports>/plan-<n>-p<id>.status`. The job asks over ssh every 30 seconds for that file
and for the window, and ends with the round, or with its window, the status read once more at its end; an ssh that fails
is not the round ended: it is said once in the log, and the job goes on waiting. Where the round cannot be typed into
its window there, the window is closed and the job fails, its line saying why (`failed: no window: …`). Its record, `<label>-p<id>.round`, holds after when it ended (`-` while it
runs) the backend's name and host; a record with no host, as one of before, is this machine's. By it the watcher closes
its window there after its `[end]`, and reads its idleness there (its panes, and `ps` of their terminals); `bosun out p<id>`,
`bosun attach plan-<n>` and the page reach its window there, running or left open; `bosun` says "ended, window left
open" from what tmux says there. A backend that does not answer has no window left open in that line; but `bosun plan`
refuses another round of the issue, as whether the last one's window is open there is not known, unless the watcher
closed it. Where the backend does not answer at the pass that finds the round's `[end]`, `[planned]` is said all the
same, the round is marked `<label>-p<id>.unclosed`, and each pass tries its window again until the backend answers,
`<label>: closed the window of p<id> on <backend>, which answers again`. A record whose backend has not answered is kept
a day after its round ended, then removed. Its load is read there, as a session's, and its transcript is not looked for
here. The `[planned]` comment and the plans' refs are as before, read here.

**A build on a backend over ssh** runs `ssh <host> 'cd <checkouts>/watchbill && systemd-run --user --scope -q
--unit=bosun-b<id> -p MemoryMax=<build_memory_gb>G -p MemorySwapMax=0 -- <command>'` (no cap where its command has one of
its own), its output kept in the build's log here, as a build's here is. `bosun stop` stops its scope there (`systemctl
--user stop bosun-b<id>.scope`), then its job here.

**The command line.** Every write says in one line what it wrote.

```
bosun backend                          one a line: name, reached by, state, sessions and builds in use/slots, has
bosun backend add <name> <user@host>   appended with sessions 1, builds 0, available reachable, checkouts /var/tmp,
                                       then checked; refused where the name is there (exit 1). The first write of the
                                       file puts this machine first, so it keeps its work
bosun backend set <name> key=value…    sessions, builds, plans (this machine's), build_memory_gb, available, has,
                                       checkouts, host, drain, reserve_memory_gb, reserve_cores, warn_load_pct,
                                       warn_available_pct, warn_swapin_per_s; an empty value of a slot count, what it
                                       keeps back or a warning unsets it (this machine's slots: what fits again); an
                                       unknown key, value or backend is refused (exit 2)
bosun backend drain <name>             drain=1; bosun backend set <name> drain=0 undoes it
bosun backend check <name>             check it now and say what holds; exit 1 where it is not online
bosun backend remove <name>            refused while a job runs there (exit 1)
```

**For the page.** The state the page reads (`/api/state`) has `backends`, a list in the file's order, each:

- `name`; `host` (`user@host`, or null here); `reached_by` (`this machine` or the host); `local`
- `available` (`always` or `reachable`); `drain` (true or false)
- `sessions` and `builds`, each `{slots, used}`: its slots (0 for none) and the running jobs placed there; this
  machine's builds used count the heavy builds outside the queue, which `outside` lists where there are any
- `build_memory_gb`; `checkouts` (null here, where it is not set); `checkout`, the checkout its check runs `wb check` in
- `has`: `{found, added}`, what the check found (the OS first) and the owner's words, apart
- `check`: its latest check, `{t, reachable, wb, matches, os, load, cores}`, or null before the first
- `state`: `online`, `asleep`, `drained`, `wb differs` or `unchecked`
- `jobs`: the running sessions and builds placed there, each `{queue, id, label}`
- its own (#189): `plans`, `{slots, used}` of the plans queue on this machine's (null on another); `what_fits`, which of
  this machine's `sessions`, `builds` and `plans` are what fits rather than set by hand (none on another); `reserve`,
  `{memory_gb, cores}`; `warn`, `{load_pct, available_pct, swapin_per_s}`; `warning`, its load at its latest check over
  its `load_pct` (`{level, text}`, as a resource's), or null

and each row of `running` has `backend`, the name of the backend it runs on (a planner round, the one it was placed on,
#147; one from before, this machine's). A round placed on a backend is in its `jobs`, with `queue` `plans`, and counts in
its `sessions` used.
`POST /api/backend/<add|set|drain|check|remove>`, with the token as Stop has it, runs `bosun backend` with a JSON body:
`{"name": …}`, with `"host": "user@host"` for add and `"set": {key: value, …}` for set (an empty value unsets one of
its slots, what it keeps back or a warning). Anything else is refused.

## Trackers

A tracker is where work is queued from (#132): an issue assigned to the bot, a review requested from it. Its work is
built in one repository or more. With GitHub the two coincide; a Jira or a GitLab board may feed several repositories,
as `wb`'s adapters read a tracker (`--from github 7`). GitHub is the only kind now; others come later.

**The file** is `~/.config/bosun/trackers` (beside `backends`), `key=value` lines keyed by the tracker's name
(`[a-z0-9-]+`), in the order they are read:

```
watchbill.kind=github                  the only kind now
watchbill.tracker=fa1k3n/watchbill     the repository whose issues are read
watchbill.label=issue                  its sessions are issue-<n> (the tracker's name where not set)
watchbill.brief=/home/me/.config/bosun/enqueue.md
                                       the brief written for a queued issue's session ({n} its number, {repo} its
                                       owner/name; <config>/briefs/<name>.md where not set; a file not from / is in the
                                       config folder)
watchbill.command=my-agent --brief {brief}
                                       the command its sessions run, a line of sh: {brief} the path of the brief written
                                       for the issue, {n} its number, {repo} its owner/name (no default)
bosun.tracker=fa1k3n/bosun
bosun.builds_in=fa1k3n/bosun           the repositories its work is built in, between commas (the tracker's own)
bosun.bot=fa1k3n-bot                   the account issues are assigned to and reviews requested from (BOSUN_BOT)
bosun.account=fa1k3n-bot               the GitHub account connected for it on the page (its bot where not set)
bosun.issues=on                        queue the issues assigned to the bot (on)
bosun.reviews=on                       queue the reviews requested from the bot on the pull requests of builds_in (on)
bosun.needs=podman                     where its sessions may run, words of the backends' has (#126)
```

A tracker's sessions are named `<label>-<n>`. The label `issue` keeps the rules `issue-<n>` had: its report is
`wb-<n>-report.md`, its branch `issue-<n>-…`, and its pull request finishes its session; another label's report is
`<label>-<n>-report.md`, and its session ends on its report. A label is a tracker's alone, and `plan`, `wb` and `home`
are taken. `bosun enqueue <n>` is the tracker labelled `issue`'s, so nothing typed before changes; the issues
`bosun`'s ETA reads, the pull requests the watcher keeps, and the issues of planner rounds are that tracker's too.

With no file there is one tracker, as Bosun was before: `watchbill`, its tracker `fa1k3n/watchbill`, labelled `issue`,
its brief `~/.config/bosun/enqueue.md`. `install.sh` writes the file once, from the settings Bosun had before (see
Install). The file is read strictly: a tracker with a line that is no known key or no good value is left out whole,
rather than watched with a switch it did not mean, and so is one with no tracker, or whose label or tracker is an
earlier one's; `bosun tracker` lists what is left out and why, and the watcher says it once in its log. A line `mate=`
of before, the First Mate's, is ignored and kept as it is (#143). `web/trackers.py` is the one reader of the file;
`bosun`, the watcher and the page ask it.

**The command** (#143). A tracker's sessions run its command, the person's or the team's: Bosun supplies none, and has no
default. `bosun enqueue` writes the tracker's brief for the issue, then queues `bosun session <label>-<n> -- sh -c
'<command>'`, with `{brief}` the path of that brief, `{n}` the issue's number and `{repo}` the tracker's `owner/name`.
A tracker with no command is refused by `bosun enqueue` (exit 1, saying `bosun tracker set <name> command=...`), and the
watcher queues nothing from it, saying so once in its log.

```
bosun tracker                          one a line: name, kind, tracker, builds in, what is queued, brief, command
bosun tracker add <owner/name> [<name>]
                                       a GitHub tracker, its name the repository's, lowercased; refused where the name,
                                       the label or the repository is another tracker's (exit 1). The first write of
                                       the file keeps the tracker there by default first. It says where its brief is to
                                       be written, and that it has no command: until both are there, nothing is queued
                                       from it
bosun tracker set <name> key=value…    kind, tracker, builds_in, bot, account, issues, reviews, brief, needs, label,
                                       command; an unknown key, value or tracker is refused (exit 2); a label is not
                                       changed while a session of it is queued or running (exit 1)
bosun tracker remove <name>            refused while a session of it is queued or running (exit 1)
```

**For the page.** Each job the state gives the page (`/api/state`: `running`, `queued`, `held` and `history`), and a
job's detail, has `tracker`, the `owner/name` of the tracker it is of (from its label: `issue-<n>`, `plan-<n>` and their
builds the tracker labelled `issue`'s), or null; a job's detail links its issue in its own tracker (`issue_url`), and
the state's `repo` is the tracker labelled `issue`'s.

**Settings → Trackers** (`#settings/trackers`), beside Backends and in the same form: a card for each tracker, in
the file's order, with its name, its kind (GitHub's mark), its repository and where its work is built, the account
connected for it (or "not connected"), what it queues, and "no command" where it has none; what is left out of the
file is listed under them, with why. A click on a card chooses it, and its settings show beside the cards: its kind and
repository (set with `bosun tracker set`), the issues and the reviews it queues as switches, its bot, its account with
its scopes (as `gh auth status` gives them) and Disconnect, the repositories its work is built in, its needs, its label
and its command, beside its brief; Remove is asked first. Each change runs `bosun tracker` on the server (`POST
/api/tracker/<add|set|remove>`, with the token), checked there first; the page sets only these keys, and never a
tracker's brief file or its repository. `GET /api/trackers` gives the trackers and what is left out.

**Its brief** shows under its settings, in an editor (`GET /api/tracker/brief?name=<name>`): `{n}` is the issue's
number and `{repo}` the tracker's repository. A brief not there yet shows so, with an empty editor, and saving creates
it. Saving needs the token (`POST /api/tracker/brief`). It writes only the file the tracker's `brief` names, and only
inside the config folder (a link that leads out of it is refused; a brief elsewhere is neither read nor written from the
page). The new text is written beside the file and moved over it, and the text before is kept beside it, dated
(`enqueue.md.20261213201500`), as `install.sh` keeps `enqueue.md`'s.

**Connect with GitHub** is the Add of a tracker, a button with GitHub's mark (later kinds, GitLab and Jira, are a line
"more later", with no button). It is GitHub's device flow, as `gh auth login --web` does it, so no callback is needed and
it works over Meshnet and from the phone. The server starts `gh auth login --hostname github.com --git-protocol <the
host's, as gh has it> --web --skip-ssh-key` in the background, with no browser to open (`GH_BROWSER` and `BROWSER` do
nothing) and no terminal, and takes only the one-time code and the link from what gh prints; the rest is dropped,
never logged or shown. The page shows the code (copy it) and the link, https://github.com/login/device: sign in there
as the bot's account (or the account the tracker is for), enter the code and approve. The page asks how it stands every
2 seconds until gh ends: done, failed (with a short reason) or timed out (the code lasts 15 minutes); Cancel ends gh.
One flow runs at a time; a second Connect is refused. `gh auth login` makes the new account gh's active one, which the
live sessions use: the server reads the active account before, and after a login switches back to it (`gh auth
switch`). Then the page lists the repositories the account sees, to pick the tracker's and those its work is built
in; Add the tracker runs `bosun tracker add <owner/name>` and sets its `builds_in` and its `account`. A tracker whose
account is not connected has its own Connect with GitHub, which sets its account. Disconnect, asked first, runs `gh
auth logout --hostname github.com --user <account>`; the tracker stays, not connected. Where that was gh's active
account and others remain, gh makes another active, and the page says which. Each of these needs the token
(`/api/github/connect`, `cancel`, `repos`, `disconnect`); the accounts and their scopes are read without it
(`/api/github/accounts`, kept a minute).

**What Bosun never does with a token.** The token stays in gh's own store on the server, where `gh auth login` writes
it. Bosun runs gh and never holds, shows, logs or sends a token: every call of gh goes through one function
(`web/github.py`'s `run`), which refuses `--show-token` and a bare `gh auth token`. The repositories an account sees
are listed by `sh -c 'GH_TOKEN=$(gh auth token --hostname github.com --user "$1") exec gh api --paginate
"user/repos?per_page=100" --jq ".[].full_name"'`, as the watcher's `bot()` does: the token lives only in that child
shell, and only the repositories' names come back. gh is given no token of the server's own environment.

**Where each job came from.** A job's row shows the issue it is of in its own tracker (`fa1k3n/bosun#12`, after its
name), on the phone too; its pane links it as `fa1k3n/bosun#12`, and so does its row of Waits for you.

**One session an issue.** `bosun session <name>` refuses a name that is queued or running, naming its job
(`bosun session: bosun-12 is already queued as s47`, exit 1), and the watcher never queues an issue whose session is
queued or running, by the watcher or by hand: on 2026-12-13, #798 was queued twice, by hand and by its assignment.

## The watcher

`bosun watch`, run by `bosun-watch.timer` every 2 minutes, reads GitHub and the queue. Of each tracker (see Trackers),
with its own bot, brief, command, label and needs; each line of the log about a job queued names its repository
(`fa1k3n/bosun#12: assigned to fa1k3n-bot; queued bosun-12`). A tracker whose brief is not there, or that has no
command, queues nothing, and the log says so once:

- **An issue assigned to the bot**, of a tracker with `issues=on`, is queued with `bosun enqueue <name>#<n>` as
  `<label>-<n>`, once for each assignment; the assignment stays. An issue blocked by an open issue waits, and is queued
  when the blocker closes.
- **A review requested from the bot**, of a tracker with `reviews=on`, on an open pull request of a repository its work
  is built in, whose branch is `issue-<n>-…`, queues `<label>-<n>`, once. The request is taken off only once that
  session has started (#151): `<label>-<n>: started; took the review request of <owner/name> PR #<pr> off <bot>`, tried
  again on each pass where it fails. So a session lost before its start, to a boot, leaves the request, and the next
  pass queues it again. A session that finished before a pass saw it run (it failed at once, or was quick) has its
  request taken off on the next pass (`… : finished; took the review request …`), where no session of its name waits or
  runs. `bosun stop` of the queued session, and the watcher taking it out of the queue, take the request off too, so
  that it is not queued again.
- **After a boot** (#151). task-spooler's queues are in memory, so a boot empties them. Each session and planner round
  is recorded when it is queued, a record written once in `/var/tmp/bosun/boot/` (its queue, id, label, the boot's id,
  when, and the words it was queued with), and its end when its queue no longer holds it, when it is stopped, or taken
  out of the queue. A boot is told by its id (`/proc/sys/kernel/random/boot_id`, else `btime` of `/proc/stat`), which the
  watcher keeps in `watch/boot`. A job queued in an earlier boot with no end was queued or running when the host went
  down: the watcher's first pass after the boot queues it again, once, oldest first, with the words it was queued with,
  before anything is queued from GitHub. The log says `<label>: requeued after boot as s<id> (was s<id>)`, and the
  tracker's bot comments `[requeued]` on the issue where it commented `[enqueued]`. A session whose report was written
  after it was queued is done, and is not queued again; nor is a planner round whose record says its round ended. A
  round queued again is placed anew, as any round: a backend it was pinned to with `--on` is not kept (#147). The
  first pass of a boot logs `host: booted; up since <time>`, forgets the `started-<id>` marks of the last boot (a queue
  started anew gives its ids again), and starts again the long-running jobs marked `--restart` (see Long-running jobs).
  A record ended over a week ago is removed. Plain `bosun` ends with `host up since <time>; came back after the boot:
  issue-12 as s1, mate · alice`, and the page's header says `up since <time> · 2 came back`, their names in its title.
- **A ready pull request that no longer merges with `main`** (GitHub says `CONFLICTING`), of a repository the work of a
  tracker with `issues=on` is built in, queues `<label>-<n>` for its issue, once for each head, so the session brings
  `main` in and has the merge looked at. A draft that no longer merges, whose `<label>-<n>` session is running, has one
  line typed into that session's window, once for each head, to merge `origin/main` in (never rebase), and the log says
  `<owner/name> PR #<pr>: no longer merges with main; told <label>-<n>`. A draft with no running session waits for its
  next one.
- **A finished session** has its window closed, which frees its slot. A session of any label is finished when its
  report is written after it started: `/var/tmp/<label>-report.md` (`vsc-93` writes `/var/tmp/vsc-93-report.md`), and
  for `issue-<n>` `/var/tmp/wb-<n>-report.md`. A report from before the session started is an earlier run's, and
  ignored. A report one of whose first 5 lines begins with `waits for the owner` (case ignored, after any marks of
  Markdown: `#`, `*`, `>`, `_`, backticks) is logged `<label>: finished (report): waits for the owner`, and the page
  marks the job "waits for you"; it is ended all the same. "Nothing waits for the owner" does not wait. The watcher and
  the page read it from one pattern, in `web/waits.py` (#99). An `issue-<n>` session is also
  finished when its last step is on GitHub after it started: the bot's approval at the pull request's head, its review
  that requests changes, a comment on the issue starting `[session] waits for the owner`, the pull request merged or
  closed. A session's label is a plain name, `[A-Za-z0-9._-]+` not starting with a dot: `bosun session` refuses another,
  and the watcher builds no path from one. Only the sessions queue's own windows are closed, never `home`.
- **A queued issue that is closed, or no longer assigned to the bot,** leaves the queue before it starts, and
  the bot comments `[dequeued]` with why. A running one is left running, with one line in the log: unassign the
  bot before you take an issue over by hand. For a tracker labelled other than `issue`, only a session the watcher saw
  assigned, or `bosun enqueue` queued, is looked at: a session a person named `bosun-89` by hand is never taken out.
- **A planner round that has ended**, its `[end]` on the plan's ref (`refs/watchbill/plans/<plan>`, fetched from
  origin) after the round began, has its window closed, and the bot comments once on the issue
  `[planned] <plan> round <n>: <k> questions open`, or `ready to accept (wb accept <plan>)`, or, for a round that did
  not complete, `ended <how> (wb status <plan>)`. The round's job has most often ended by then, and is found by the
  record it left, `<label>-p<id>.round` (when it began and ended, its window, its plan, and the backend over ssh it ran
  on, where it did, #147, whose window is closed there), for an hour after its end; the
  window is closed by its number, as a later round's has the same name. An `[end]` from after the plan's next round
  began is that round's. The log says what was done: whether the window was closed or was already, and `said [planned]` once the comment is
  made. One that fails is said once, and tried again on each pass for that hour.
- **A planner round's job ends with its round** (#173), not with its window: the round runs under a small `sh` in the
  window's shell, which writes its exit status to a file, also where the round was interrupted, and the job looks for it
  every 30 seconds and ends with it; on a backend over ssh, the file is there, and asked for over ssh (#147). So the queue goes on within a minute. Where the window is closed first, the job ends
  with that, as any session's. Until the window is closed, by the person or by the watcher after the round's `[end]`,
  the job's line says `ended, window left open` (`bosun done`), and so does its row in History. What is still run in that window,
  a `claude` say, is no job's any more: it is shown and counted outside the queues.
- **An idle planner round** (#173): a running job of the plans queue whose window shows no `wb start planner` and no
  `claude`, in the process table, for more than 10 minutes. The log says `<label>: p<id> is idle, …`, and it stands in
  Waits for you until a round is seen in its window again or its job ends; closing the window ends the job. It is never
  stopped. Where tmux does not answer, nothing is said. A round on a backend over ssh is read there, with `ps` of its
  window's terminals (#147); where ssh does not reach it, nothing is said.
- **A session's window** (#152) is opened in the tmux session `watchbill`. Where that is not there, as after a boot, or
  where no tmux server runs, the job makes it, with a window `home` in the checkout, here as on a backend; one that is
  there is left as it is. Where the window still cannot be opened, the job fails, and its line says why after its time
  (`failed: no window: <tmux's message>`; `bosun done`), and so does `bosun out s<id>`. A planner round's does the same.
- **A session killed for memory** (#155): where the kernel's out-of-memory killer takes a process in a session's window,
  systemd ends the whole window, as each has a scope of its own. The session's job reads that from the journal of its
  machine, logs `<label>: finished (killed (OOM)); its window is gone` and exits 137, so it shows as failed, also once
  the queue has dropped the job and only the log tells of it; its length is left out of the medians. A planner round's
  does the same. A backend that ssh does not reach is asked again every 30 seconds, for 10 minutes; where it still does
  not answer, the log says `<label>: how its window ended could not be read, <host> does not answer; its job ends as
  done`. There, where tmux makes no such scope, and where the journal holds nothing, the job exits 0, as at any other
  end.
- **A stuck session**, its window unchanged for `BOSUN_STALL` minutes (30), shows as `stalled`. It is never stopped.
- **A session at a question** (#124), its window showing Claude Code's question dialog, is not stalled: it waits for
  the owner. The pass reads each window once (`tmux capture-pane`), for its hash and for the dialog, which
  `web/question.py` finds: the foot `enter to select · esc to cancel` (case ignored, with anything between) among the
  window's last 3 lines with words, a `❯` on a numbered option above it, and the question the paragraph above option 1,
  its wrapped lines joined. The words quoted higher up in the window are no dialog. The log says
  `<label>: s<id> asks the owner: <the question>`, and the question is kept in `<label>-s<id>.question` until the
  dialog is gone (`<label>: s<id> has had its question answered`). It stands in Waits for you meanwhile.
- **A merged piece** (merged after the watcher first ran) has its leftovers under `/var/tmp` listed once in
  the log, for a person to remove: `wb-<n>`, `wb-<n>-…`, `wb-<n><letter>`, `wb-<n><letter>-…`. A checkout
  with work on no remote is listed as kept. Bosun deletes nothing.
- **The figures of the charts of quality** are kept in `/var/tmp/bosun/watch/kpi/` (`web/kpi.py fetch`): every issue's
  milestone and title; the defects of the project (`BOSUN_PROJECT`, 4, of the repository's owner) with their field
  "Found in", asked at most every 15 minutes, the last good copy kept where a call fails (gh needs the `read:project`
  scope); and of each issue of the milestones from 0.13.0 on, the times of its comments that start or stop a piece
  (`[session] waits for the owner`, the bot's `[started]`, the owner's own), read again only when the issue's
  `updatedAt` moves. Of a comment's text, only the first line of the issue's last `[session]` comment is kept, with its
  time and link, for Waits for you (#83); it is also read for an open issue outside those milestones that a session of
  the watcher's log ran. The plans' refs are fetched at the project's pace.

- **A row coming into Waits for you** (see the dashboard) sends one push to each browser that has turned notifications
  on (#158; see Notifications under The dashboard). Each row is notified once: the log says `<label>: s<id> waits for
  you; notified the owner's phone` (`p<id>` for a planner round; the words of before, whichever browser took it), and the next pass reads it. A later
  stop of the same label is a new session, so a new row, and notifies again; so does a new question in the same session
  (#124). The line is written once, at the first browser that takes the push, and says how many others had failed by
  then and why (`(1 of 2 failed: HTTP 500)`); those are asked again on every pass until they take it, are gone, or the
  row leaves Waits for you. Where none took it, that is logged once. A row told before a browser was turned on is not
  sent to it. The browsers are sent to side by side, one that cannot be reached, or refuses, is asked once a pass, and all the sends
  of a pass take 30 seconds at most; they never stop the pass. A subscription that its push service answers is gone (404
  or 410) is removed, and the log says `a browser's subscription is gone; removed`. It is off where no browser is
  subscribed.

On the issue, in its own tracker, its tracker's bot says where the piece is: **`[enqueued]`** when it is queued (with
the host and the session's id; its place in the queue is `bosun`'s to show, as it changes), and **`[started]`** when it
has a slot (with `bosun attach <label>-<n>` to watch it); **`[requeued]`** when a boot lost it and the watcher queued it
again. `bosun enqueue <n>` (or `<name>#<n>`, `<owner/name>#<n>`) by hand
assigns the bot and says `[enqueued]` too, so every issue in the queue carries the bot. `bosun stop` of a queued one
unassigns that bot and says `[dequeued]` there.

Each act is a line in `/var/tmp/bosun/watch/watch.log`.

## The dashboard

`bosun web` serves a live page of the build server on `http://127.0.0.1:8642/`; the service
`bosun-web.service` runs it. By default it listens on the host's own address only, so nothing is open on the network.
Open it through a forwarded port: VS Code's Remote SSH forwards it by itself (Ports view), or

```
ssh -L 8642:localhost:8642 nuc     # then open http://localhost:8642/
```

To reach it on the LAN instead, set the address it listens on in `~/.config/bosun/web.env`: `0.0.0.0` for every interface,
or the host's address on one network, which then wants a fixed address (a reservation in the router's DHCP).

```
echo BOSUN_WEB_BIND=192.0.2.10 > ~/.config/bosun/web.env     # the host's own address; BOSUN_WEB_PORT=8642 may go here too
systemctl --user restart bosun-web
```

Fedora Workstation's firewall zone lets in ports 1025 to 65535 from the LAN already. On a stricter zone, open the port:

```
sudo firewall-cmd --permanent --add-port=8642/tcp && sudo firewall-cmd --reload
```

There is no login: whoever the firewall lets in sees the issues' titles, the token figures and the heads of the reports.
The page changes no job but by its Stop and its drag of a waiting job. Its settings of the resources change `~/.config/bosun/resources` and nothing
else, and only with the token `BOSUN_WEB_TOKEN` of `~/.config/bosun/web.env` (asked once, kept in the browser, compared in
constant time); without a token set, the settings are shown and cannot be changed. A Stop needs the same token, and
without one set there is no Stop button; so does a move, and without one set no row has a grip; so does a change of the
backends, which are shown read-only without one. The page speaks plain HTTP: on the LAN, the token
crosses it in the clear. Two ways spare typing it: a login in front of the page that Bosun knows, and a QR code.

**An owner logged in through Cloudflare Access is asked for no token** (#168). Where the page is reached through a
Cloudflare Tunnel with Access in front of it, each request carries a JWT that Access signs (`Cf-Access-Jwt-Assertion`).
With these three in `~/.config/bosun/web.env`, read each time, so that nothing needs a restart, a person whose email is
among the owners may do all that the token lets one do, from the page:

```
# the team's name, or example.cloudflareaccess.com
BOSUN_ACCESS_TEAM=example
# the application's AUD tag
BOSUN_ACCESS_AUD=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
# the owners' emails, between commas or spaces
BOSUN_WEB_OWNERS="owner@example.com, second@example.com"
```

- **The team** is the name in the address of your Access login, `https://<team>.cloudflareaccess.com`.
- **The AUD tag** is in Cloudflare's dashboard: Zero Trust, Access controls, Applications, Edit on the application of this
  page, Additional settings, Application Audience (AUD) Tag.
- `sudo dnf install python3-cryptography`, which checks the signature; without it the token is asked, and the server's
  journal says so.

A remark goes on a line of its own: behind a value it would be part of the value.

With any of the three missing or not well formed, no JWT counts and the token is asked, as before, and the server's journal
names the one that is wrong (`journalctl --user -u bosun-web`); Settings says "You are logged in as an
owner" where it works. With them and no `BOSUN_WEB_TOKEN`, the owners alone can act. What is checked: the signature, by
the team's public keys (RS256 alone), the audience, the issuer, the times, and the email. The header
`Cf-Access-Authenticated-User-Email`, which anyone on the network could send, is never read. The keys are fetched from
the team's address alone and kept an hour, or asked for again before that, every 30 seconds at most, where a JWT names a
key that is not among them; where they cannot be had, those held serve for a day, and then the token is
asked. No JWT and no email is logged.

Cloudflare adds the JWT to every request of that browser, also to one that another site causes. So it counts for a change
only with the header `X-Bosun-Page: 1`, which the page sends and another site cannot, and from the page's own origin. Nor can
another site show Bosun in a frame, where a person could be led to click on it unseen: every answer forbids it
(`X-Frame-Options: DENY` and `frame-ancestors 'none'`). The tunnel must pass on the `Host` the browser asked for, as it
does unless `httpHostHeader` is set. A script sends
`Authorization: Bearer <the token>` as before, and needs neither. When the login runs out on a page left open, the page
says so; load it again to log in.

**Pair a device** (#168), on the home network, where no login stands in front. In a browser that has the token, Settings →
**Pair a device** shows a QR code, and its link as text. Opened on the phone, it gives that browser the token, as typing
it would, and the page says that the device is paired. The code is good for 5 minutes and one use; a new one is made each
time, a restart of the server ends them all, and so does a change of the token. The limits:

- The link is to the address the page is open at. On a forwarded port (`localhost`) no other device can open that, and
  the page says so: open it at the server's address on the network first.
- The code is after the `#` of the link, which a browser never sends, and the page takes it out of the address at once; it
  is in no log. But whoever opens the link first gets the token: show it to no one else.
- Over plain HTTP the code and the token cross the network in the clear, as a typed token does at each change.
- An app on an iPhone's home screen has a storage of its own, apart from Safari's. The camera opens the link in Safari, and
  pairs Safari, not the app: there the token is typed, or the page is reached through Access.
- Behind Access, a login on the way may lose the code; an owner needs none there.

On the left, small charts with their current values: the **resources** (memory and cores held by the needs the jobs
declare, and Claude's usage, a line each; then each queue's slots as boxes, two to a row: a running job holds one with
its icons, id and label, and its box fills from the left as it runs, against its median, full and orange past it, with
its ETA in the tooltip; a click opens it, a free slot is a dashed box; a resource over its threshold has its warning
badge on its line; a click on a resource opens it on the right, and again shuts it; the heading leads to the resource
page), tokens a day by model,
pull requests merged a day, the median length per label as its spread on one time axis with marks (0, 1h, 2h, …; one
line per label of `BOSUN_SIZES` and other: a thin line from the 25th to the 75th percentile of its sessions' lengths and a
tick at the median, the median and the number of sessions as text on the right; the ETA takes the same lengths, so the
line shows how far an ETA can be trusted, #109), the
session time by label as a pie (each label's share of all session time), and the time waiting for a person (from the
comment `[session] waits for the owner`, as the watcher logs it, to the next start of that issue). The charts of length
count the sessions of 5 minutes or more that the watcher's log saw start and finish.

Under them, two charts of quality (#45). **Defects by release found in**: a bar for each release, in version order, of
the issues labelled `defect` by the project's field "Found in", closed below and open above. **Stops for a person**:
per milestone from 0.13.0, a small table of four figures and the stops by role as bars. A stop is a piece waiting for
a person. A session's stop runs from its `[session] waits for the owner` (the comment, also written
`[session] **Waits for the owner`, or the watcher's line of it) to the owner's next comment on the issue or the next
start, whichever comes first. On a plan's ref, a stop runs from a `[questions]` or `[needs_person]` record to the next
`[answers]` or round. A stop that nothing ends before its piece's merge ends at the merge; one still open counts to
now. The role is the record's (`<plan>.tester`; none is the planner), or "session". The build of a plan begins at its
first round of a role other than the planner's, which comes after its acceptance.

- **Asked before**: the questions (each `q<n>` of a `[questions]`) asked before the build, of all; a session's wait
  counts as one asked during it.
- **Stops a piece**: the stops during the build, per piece built (started, or stopped during the build).
- **Stopped a piece**: the median time stopped during the build of the pieces that stopped, and how many did.
- **Lead**: the median from a piece's first start (the watcher's `started as`, the bot's `[started]`, or its plan's
  build) to its pull request's merge, by its label `feature`, `enhancement` or `defect`.

Each source reaches back only so far: the watcher's log to the day it began (on the build server, 7 December 2026), the
comments to 0.13.0, the plans' refs to their first record. The chart says from when, and a start before them is not
seen. A click on a bar, or on a count of pieces, lists its issues on the right, with their titles and links. The page
reads only what the watcher keeps and the plans' refs in the checkout (their subjects and the fields written in them),
so it asks no network.

In the middle, three groups by when, each holding every kind of activity (session, planner round, build), each row
tagged with its kind: **Running** (time against the median of its label, orange past it, the ETA, and the job's model,
tokens and load; the sessions outside the queues among them, tagged outside, #179), **Queued** (queued and held, in the order they start), and **History** (finished,
with why a failed job failed; a session ended on a report that waits for the owner is marked
**waits for you**, with the report's first lines on hover). The history holds the newest `BOSUN_KEEP` (50) finished jobs of each queue,
as task-spooler keeps them, and, for sessions older than those, what the watcher's log holds (it logs no planner round
and no build); the page says how far back each goes, and shows the newest 300. Every group is folded but Running by
default, its heading alone with its count (Running's counts what runs: sessions, planner rounds and builds whose state
is running, not the finished builds folded under a session, #109); a click on a heading (or Enter or Space on it) folds or unfolds it, and the
page keeps each group's choice in the browser, so a reload keeps it (#105). While a word, an outcome or a time picks
rows, a group that holds a match is shown open.

Above them, **Waits for you** (#83), shown only while it holds something: every finished session that stopped for the
owner, until its piece moves on. A session is in where a line of its report's first 5 begins with `waits for the owner` (#76, #99),
where it ended on a review that requests changes, or where its issue's last `[session]` comment, said after it began,
starts `[session] waits for the owner` (or the watcher's log says it ended on one). A running session is in, at once,
while its window shows a question (#124), with the question, from when the watcher saw it until the dialog is gone;
its row in Running says `waits for you`, and its pane shows the dialog as the window shows it and the command that
reaches the window to answer it, `ssh -t <host> tmux attach -t watchbill:<label>` (the host's short name, as the page
shows it). A running planner round is in while it is idle (#173, above), since when no round was seen in its window, with
the command that reaches it, `bosun attach plan-<n>`; its row in Running says `idle`, and its pane shows the window. A finished session leaves by itself where a newer
session of its label or issue started or waits in the queue (#85), its issue's pull request was merged after it began, or its issue was closed.
A session whose label names no issue (`bosun-89`, `vsc-101`) leaves where the pull request its report names is merged
or closed (its first link to a pull request, else its first `<owner>/<repo>#<n>`, else its first `PR #<n>` in
the repository of the tracker labelled `issue`), and 7 days after it ended in any case; History then marks it "left after 7 days" (#99). A label that
ends with a number its report names as `#<n>` (`look-727`, `fix2-727` and "decision asked on #727") leaves too where
that pull request of the tracker labelled `issue` was merged or closed after the session began, or that issue is closed, as the watcher's
`prs.tsv` and `issues` say (#109). The watcher's pass
asks GitHub the state of those pull requests, for those rows alone, and keeps it in `report-prs.tsv`. So
nothing is clicked away, and nothing is kept, as it is worked out each time from the watcher's log, the reports, and
what the watcher keeps of GitHub. Each row has the decision in one line (the report's line that begins with it, else its
first line; or the comment's first sentence), a link to the comment, or to the pull request where there is no comment
(else to the issue), and when it stopped; a click opens the session on the right. The heading's count is amber, and
the tab's title begins with it ("(2) Bosun"). The session keeps its row in History too. The last `[session]` comment
is read by the watcher with the other marks of the comments (`web/kpi.py`): of the issues of the charts' milestones,
and of any open issue a session of the log ran, read again only when the issue's `updatedAt` moves; so the page asks
no network. Each browser that has turned notifications on, the phone's app or one on a desk, gets one for each row that
comes in (see Notifications below).

Under its name, a running session (or planner round) says what it does, in a few words and for how long (#153): `running
tests, 5m`, `building`, `running a container`, `building a container` or `packaging` for a heavy build it runs itself;
`waiting for a build slot` or `waiting for its build` while it waits for a build it queued (`bosun buildwait`); `waiting
for checks` (`gh pr checks --watch`, `gh run watch`) or `waiting` (a `sleep`, or `tail --pid`) where it has waited
longer than 5 minutes and nothing else runs beside it. Such a wait is counted from its command's start only where the
command is one `until` or `while` loop, after any `cd`, that does nothing but sleep or watch checks between its tests;
else from the start of the `sleep` or the `gh` itself, so that a loop that works and sleeps a little is not said to
wait. A wait is orange; what runs is grey, and is said before a wait. It is worked out from the processes under its
window each time, and mostly nothing is said where it cannot be told. **What it cannot tell**: whether Claude waits for
a command or left it in the background. A `gh run watch`, a `sleep` or a `bosun buildwait` in the background is said as
a wait while the session goes on with edits or thinking, which start no process. The line is cut with … at the cell's
width, whole on hover; the session's pane says it under Doing.

The page shows no command. In `/api/state` and `/api/job` the line is `doing`, `{text, since}`; `wait`, `{cmd, since}`,
is there while a wait has held 5 minutes, and its `cmd` is the first 120 characters of the tool call's command as the
process table has it, where every user of the host can read it, with any secret written in it. A command that Claude
Code gives its shell in the environment instead (one that names `pgrep`) is read there to tell the wait, and is given to
no one: there is then `doing` and no `wait`.

A session (or a planner round) is a row, and the builds and test runs it started are indented rows under it, in its
group whatever their own state (a running session's finished build is under it in Running, and says it ended). A build
is a session's where its label begins with the session's label and a slash (`issue-655/issue-655-tB`, `plan-20/…`);
where that label ran more than once, it is the run whose start to end holds the build's start (a queued build's, the
time it was queued), else the newest run that began before it, as a build queued in a run may start after it ended. A
build of no session is a row of its own. A chevron on the session's row folds its builds: a running session's are open,
a finished one's folded (open while one of its builds still runs); a click keeps the choice in the browser, per run.
Under a running session, its finished builds but the newest fold into one line, "6 earlier builds, all ok" or "6 earlier
builds, 2 failed", below the build that runs or waits (or, where none does, the newest finished one), so that many short
builds do not read as something restarting; a click on the line unfolds them, and a failed build stays in sight folded
or not. Two or more earlier builds fold; while the filter picks rows, nothing folds.

**Columns by priority** (#159). Each group shows the columns its table has room for: the table's own width decides (a
container query), not the window's nor what is open beside it, so a wide screen with the left panel and a pane open and
a narrow window with neither both get what fits. As a table narrows its columns drop in one order, the same for every
table: Load, Model, Needs, Pull request, Terminal, Memory, Tokens, Length, ETA, Why. The last step, under 640 px,
is the phone's layout (#92, below): the bar in place of the time and the ETA, and a long label cut. What the rows hold
since then:

- **Model** and **Tokens** of a running job: its models by their family's name (opus, sonnet), the one that took the
  most tokens first, and the session's tokens so far, counted as in History, with the cache reads on hover.
- **Why** a finished job failed, short, the whole on hover: the fault of the machine that ended a build (#78, below),
  else the exit of a session or planner round. It is empty for a job that did not fail: a build whose command exited by
  itself did not, and its exit is under Outcome.
- **Load** of a running job: its CPU (blue) and memory (green) over its whole run (#162) as two thin lines across the cell,
  live, with the values now, the length of time shown and the highest in it (of the CPU, a mean over some
  seconds or minutes, which it names) on hover. Where a time is not known the line
  breaks; a job that began before Bosun did is shown from when Bosun started, which the hover says. CPU is in cores, its
  line against the highest, one core at least; the memory's is against somewhat over its own highest. A job with fewer
  than two samples, or whose processes are not found, has an empty cell. A finished job has its whole line too (#166), in
  History and under a running session, as it was at its end, from the database (below); one of which nothing is kept, as
  it ended before Bosun kept the load, has a dash, which says so on hover.

**The load of a job** (`web/load.py`, #159) is that of its own processes: what runs under its window's shell, under the
pid task-spooler gives for a build, under the caller of a `bosun run`, or under the pid of a session outside the queues (#179), with every process of a systemd scope it
entered on the way (a build's cap, a window's own scope), so that a container's processes count too. A container podman
started outside all of these is found by the name in the environment of its `conmon`: `BOSUN_JOB=b<id>`, which `bosun
run-build` gives a build's processes, `BOSUN_JOB=s<id>` of a `bosun run`, or `BOSUN_SESSION=<label>` of a session's
window. Each process is one job's alone: a build's container is not counted in the row of the session that queued it.
Any other process that left its job's tree and scope is not counted, but for a `bosun run` on a backend, whose processes
are all found by its name. Where a build has no scope of its own (it set its own `--memory`, or there is no user
systemd) and was queued from a session's window, what it leaves outside its tree is in the window's scope, and counts as
the session's; so does a container a build left running, once the build has ended. The server reads the process table every 5 seconds here, and every 10 on a backend with a
running job: one `ssh` (`BatchMode`, given up after 10 seconds) for all its jobs, whether or not a page is open. A
backend that does not answer is said once in the server's output and asked again each minute; its jobs' lines fade, and
stop where it last answered. A tmux that hangs is ended after 5 seconds, and costs the sessions' lines alone. Memory
is resident memory, summed, so what processes share counts more than once. A running job's line is in the server's memory,
at most 100 points however long it runs, and written beside it to the database, from which a restart goes on.
The last 5 minutes keep every sample; older ones are joined two by two into buckets as the room is needed, each a small
share of the run and the oldest the widest, with the CPU as the mean over the bucket's time, from the CPU time used, and
the memory as its highest. Where a machine did not answer or started again, a job's processes were not found, or more
than 45 seconds went between two samples, there is a gap. On a backend that comes and goes for hours, the gaps too short
to see in the line are joined across as the room is needed; one that shows goes, the shortest first, only where such gaps
and the last 5 minutes take more than the 100 points. The page gets the points as an event of their own on `/events`
(`load`), where a gap and the start of the line after it are entries too, at most 300 for a job; the state
(`/api/state`) does not hold them. The lines of finished jobs it asks for, each once, of
`/api/loads?jobs=<queue>/<id>@<start>,…`.

**The load is kept in a database** (`web/store.py`, #166): one SQLite file, `~/.local/state/bosun/bosun.db`, through
Python's own `sqlite3`. It is outside `/var/tmp`, so neither a reboot nor the cleaning of old files takes it. It holds each
job's samples (time, cores, memory), here and from a backend; each finished job's line, the points its row drew, written
as the job ends and kept for good; and the host's samples. The server is its one writer, a batch every 30 seconds and one
as it ends, so a crash costs half a minute at most. After a restart of Bosun a running job's line goes on from the
database, with a gap for the time Bosun was down alone, and a job that ended meanwhile gets its line from what was kept.
task-spooler's ids begin again after a reboot, so a job is known by its queue, id, start and label together. One that is
gone from its queue's list, with nothing that says it ended (the queue answered with an empty list), is kept a minute
more before it is taken to have ended.

How long, each in `~/.config/bosun/web.env`, read as the server starts; a value that is no number above 0 is the default:

| Setting | Default | What |
|---|---|---|
| `BOSUN_LOAD_DAYS` | 30 | days a job's samples are kept at full rate; its line stays for good |
| `BOSUN_HOST_DAYS` | 7 | days the host's samples are kept at full rate, as the resource page's longest range; then one an hour, with the highest of each figure in it (of the memory available, the lowest), for good |
| `BOSUN_DB` | `~/.local/state/bosun/bosun.db` | the file. A trial with a `BOSUN_ROOT` or `BOSUN_WEB_STATE` of its own has it there (`BOSUN_WEB_STATE`, else `$BOSUN_ROOT/web`), never the real one |

A database that cannot be opened or written (locked, the disk full, a folder that is read-only) never stops Bosun: the
server's output says it once, and the server goes on from memory and writes what waits when it can. A file that is corrupt,
at the start or later, is moved aside as `bosun.db.corrupt-<time>`, with its `-wal` and `-shm`, and a new one begun, with
one line in the output. A second server on the same file writes nothing there: `bosun.db.lock` is the first one's while it
runs. A row with a value that cannot be read is left out, with one line in the output, and costs itself alone. The host's
samples were in `/var/tmp/bosun/web/samples.jsonl` before. It is read in once into each new database, so again into one begun
after a corrupt or removed one, and it is read at a start where the database gives no samples. Nothing writes it any more.

**A build's exit status is shown plainly** (#78). A build's tests that fail are its session's: it runs them, reads them
and acts on them, and a session built tests first fails its builds on purpose. So a finished build shows its exit
status as grey text ("exit 0", "exit 101") in its row and its detail, never red or green, nor "failed" or "done". Red
is for a fault of the machine alone, in words: "stopped" (`bosun stop`, from the watcher's log), "killed (OOM)" (a kill,
signal 9, of a build with a cap of memory), "killed by signal N" (task-spooler's "killed by signal N", or an exit of 129
to 192, as `bosun run-build`'s shell gives for its command), "timed out" (124, `timeout`'s), "could not run"
(task-spooler's -1 with no signal, as for "Failed to find executable") and "ended abnormally (exit N)" (128, or 193 and
above: 255 is also what `ssh` gives where it loses a backend). "failed" in the History filter and the fold
line counts these faults and the sessions that did not end well or that wait for the owner; a session's outcome shows
as before. `bosun` lists a finished build the same way: `exit 101`, `stopped`, `signal 9`, `timed out`, `not run`. A
build's log is unchanged: its failure is still shown first.

**Stop** (#62). Where a token is set, each running or queued build and session has a Stop button, on its row and in
its pane; a planner job has one only while it is queued (#174). A dialog says what is
lost ("s55 issue-660 has run 40m; what it has not committed is lost") and asks the token once, as the settings do. The page runs `bosun stop` (see above), and the watcher's log has the
address it came from.

**Moving a waiting job** (#72). Where a token is set, each waiting job in Queued has a grip: drag it up or down among
the waiting jobs of its own queue, or focus the grip and press Alt+↑ or Alt+↓. A running job, a build under a session
and a job with no name (or a name another waiting job has: `bosun move` takes jobs by name) have none. The drop runs `bosun
move <name> before|after <name>`, with the token (asked once, as Stop asks it), and the watcher's log has a line for
each move: the job, where to, the address it came from and when. `bosun move` from the command line logs its moves too.
The page shows the new order at once and holds it until the queue shows it (at most 30 seconds); a refused move puts
the row back and says why above the group. The ETAs follow on the next push.

**The left column is the person's own** (#56). Each card has a handle on its heading: drag it to move the card, or
focus it and press Alt+↑ or Alt+↓. The menu "Cards" at the top of the column lists every card with a check to show or
hide it, and "Reset" shows them all in the default order. The order and what is hidden are kept in the browser
(`localStorage`, `bosun-web.cards`).

**Motion** (#56). A live update patches the page rather than drawing it anew, keeping each row, card and slot box by
its key, so the page can move: a row that comes, goes or changes group glides (FLIP); a slot box's fill moves smoothly,
and a box fades in; the right pane slides; a group and a session's builds fold with a short animation, the chevron
turning; a dragged card or job lifts and follows the pointer, a faint outline of it opens the gap where it would land,
the others slide aside, and it settles into the gap on the drop (Alt+↑ and Alt+↓ glide the same way; under reduced
motion the gap and the outline show, with no sliding); a figure that changes eases to its new value; a new warning badge pulses once; the charts draw in and ease
between updates. All of it takes 150–300 ms, takes no click, and none of it plays where the browser asks for reduced
motion (`prefers-reduced-motion`).

**The left panel** (#110). The button at the left of the header, a panel's sign (its left column filled while the
panel is shown, outlined while it is hidden), hides the left panel on a wide screen, and the activity takes the width;
again, it shows it. Ctrl+B (⌘B on a Mac) does the same, as in VS Code, unless the focus is in a text field. The choice
is kept in the browser (`localStorage`), so a reload keeps it.

**On a phone** (#92, #111). Below 768 px wide (Tailwind's `md`) the page is one column. The charts are behind the
panel's button at the left of the header: a tap slides them over the page from the left, and a tap outside, the button
again, Escape or a pane that opens shuts them. A phone on its side (a touch device whose short side is below 500 px,
whatever its width) has its charts behind the button too, and the header of a phone. The activity takes the whole
width, with the columns that matter; a long label or outcome is cut with an ellipsis, and nothing scrolls sideways. A
running row shows its bar "of its median", with its ETA under it, in place of its time, which is in its pane; a row with
no median keeps its time there. A session's builds are folded on a phone, its row alone with its count ("7 builds"); a
tap opens its pane, which lists them. A row's detail opens over the page, full screen, with a back button at its top;
closing it returns to the list where it was. Rows and buttons are at least 44 px high. A waiting job is dragged on the
wide page only: on a phone a row's Stop, and Move up and Move down for a waiting job, are in its pane. At 768 px and
over the page is as before, but for the panel's button, and each table shows the columns it has room for (#159).

**The pane's bar** (#94). The title and the close of the pane stay at its top while it scrolls, with a thin line under
them once scrolled; on a phone the bar holds the back button. Escape closes the pane (not while a text box is typed
in); where the charts are open on a phone, it shuts them first.

**Notices** (#112). With the page open, a job added (queued, or started at once), failed or done gives a short notice in
the corner (bottom right; along the bottom on a phone): `issue-771 queued`, `b116 issue-757/757-el9 failed (killed
(OOM))`, `issue-758 done`. A build's exit is its result, not a failure of Bosun (#155): a build gives a notice in the
corner only where a fault of the machine ended it (killed, out of memory, timed out, could not run, or ended abnormally,
as with `ssh`'s 255 where it loses a backend), and is else in the bell alone, queued, stopped, done or `failed (exit
101)`. A notice closes by itself after 5 seconds (a failure 10), or on its ×, and waits while the pointer is over it; a
click on its words opens the row's pane. A session outside the queues gives none, as it starts or ends (#179). Red is a failure (a build's fault of the machine, or in the bell its exit other
than 0, a session's or planner round's exit other than 0) and a session that ends waiting for you, amber a job the owner
stopped, neutral the rest; the words say the same. At most three show at once; more in one moment become one per queue
and outcome (`4 sessions done`). The first load gives none; after the stream was lost, what came meanwhile is one notice
(`While away: 2 queued, 1 done`). The page works them out from one push of the state and the next; nothing is kept on
the server. The bell in the header lists the last 20 of every job, newest first, with a count of those since it was last
opened; the Settings page chooses which kinds give a notice. Both are kept in the browser (`localStorage`,
`bosun-web.notices` and `bosun-web.notice-kinds`). They are not the browser's notifications, which come with the
page closed too (see Notifications below). On a phone the header shows the logo without the word Bosun, to make room for the bell.

**Which Bosun, and which wb** (#122). The foot of the left panel and the Settings page show Bosun's version, as
`install.sh` writes it into the bosun it installs (`bosun --version`, e.g. `v0.1.0-90-g34955e1`), linked to that commit on
GitHub (`dev`, `unknown` or a tag alone has no link), and beside it the `wb` installed on the server, `rpm -q watchbill`
(or "not installed", or "unknown" where there is no rpm). The server reads its own version once, at its start; an
install restarts it. It reads the wb installed at its start and again only when the rpm database has changed (a `dnf`
install), never on each push. A page open across an install sees the server report another version, and says once, in
a toast that stays until it is closed, "Bosun was updated: reload"; a click on it reloads the page.

**Notifications** (#158). A row that comes into Waits for you gives a notification with its label (`Question: <label>`
for a question in a window) and its one line, with the page closed too; a click on it opens the row. They come to a
desktop browser (Firefox, Chrome) and to the page on an iPhone's home screen (iOS 16.4 or later). Each browser is turned
on by itself, and each gets every one:

1. On the server, `sudo dnf install python3-cryptography`, which signs the pushes; Bosun runs without it, and the page
   then says that it is missing. Nothing needs a restart. `BOSUN_WEB_TOKEN` must be set in `~/.config/bosun/web.env`, or
   the owners of Cloudflare Access (above).
2. Open the page at an HTTPS address, as `https://bosun.example.com/`: a reverse proxy or a tunnel to `127.0.0.1:8642`,
   with a login of its own in front, as Bosun has none. Over plain HTTP, as on the server's address on the network, a
   browser has no service worker, and the section says so. (`http://localhost:8642/` through a forwarded port counts as
   secure to a browser on a desk.)
3. On an iPhone or iPad, choose Share, then Add to Home Screen, and open Bosun from there: only the app on the home
   screen may ask.
4. Settings → Notifications, the button **Turn on notifications**, and allow them where the browser asks. The token is
   asked for once, and not at all of an owner logged in through Cloudflare Access. Where a browser cannot, its private window for one, the section says why.

**A phone by a QR code** (#189). In a browser that keeps the token, not on a phone or a tablet (an iPhone's or iPad's, or
any whose pointer is a finger alone, Android's too), Settings → Notifications shows a QR
code of a pairing link (as Pair a device, #168: good for 5 minutes and once, a new one a tap away when it is out of
time; its limits are those of Pair a device above). The phone's camera opens the page at the same address, with
`&notifications` after the code: the page takes the code out of the address, keeps the token, opens Settings →
Notifications and says that the device is paired, with the button **Turn on notifications**, the last tap. Open the page
on the desk at its HTTPS address first, so that the link is one. On an iPhone or iPad Safari gives a page no push, and
the app on the Home Screen keeps its own storage, apart from Safari's. So Safari, paired, shows under Settings →
Notifications a pairing code for the app, made as the link's (good for 5 minutes and once, a new one a tap away), with
Copy. Then Share, Add to Home Screen, open Bosun from there: its Settings → Notifications, with no token, asks to
**Paste the pairing code**, which gives the app the token (`POST /api/pair`, the code in its body alone, never in an
address); and the last tap is **Turn on notifications**.

**Turn off** there ends it for that browser alone; the watcher's next push to it is answered as gone, and the server
forgets it. Clearing the site's data, or removing the app from the home screen, does the same.

Two files are kept in `~/.config/bosun`, each for its user alone (mode 0600): `push-key.pem`, the private key that
signs each push, made once, at the first look at the section; and `push-subscriptions.json`, the address each browser
was given by its own push service, when it was added, and which rows that wait now it has still to be sent (with when
each was first sent, by which the browser knows the row a push is for; nothing is kept of a row that has left). Both
survive a restart and an install. Keep them as `web.env`: the key and an address together can send that browser a
push. An address is never logged or printed. A file that cannot be read is said, and never replaced; to begin anew,
delete both and turn notifications on again in each browser. A browser that is subscribed gives its address again each
time its page is loaded, so a lost list of addresses heals. Where the subscription itself was lost (the browser or its
push service ended it), the page makes a new one when it is next loaded, as long as it was turned on there and not
turned off; until then that browser gets nothing.

What others see: the push has no text in it, only Bosun's signature and the address of its project, so the push service
(Apple's, Mozilla's or Google's) learns that something happened, when, and for which browser. The words are fetched by
the page's service worker (`web/sw.js`) from the page itself, `/api/push/waiting`, as the page fetches all else. So they
pass whatever the page passes: a proxy or tunnel that ends the HTTPS itself, as Cloudflare's does, can read them, as it
can read the whole page. Where that fetch fails (the login in front of the page has run out, the server is down), the
notification says "Bosun: something waits for you", and a click opens the page.

**Others can ask for a notification** (#169): a script, or another tool of yours, posts a title, a message and an address to
`POST /api/notify`, and Bosun pushes it to every browser that has turned notifications on. A tap opens the address, in a window of
its own also where the page is open. It needs the token, as every act (or an owner logged in through Cloudflare Access, from
the page itself). On the server, with the token read from its file, so that it stands neither in the shell's history nor in
the list of processes:

```
sed -n 's/^BOSUN_WEB_TOKEN=/Authorization: Bearer /p' ~/.config/bosun/web.env |
  curl -sS --fail-with-body -H @- http://127.0.0.1:8642/api/notify \
    -d '{"title": "The backup is done", "message": "12 GB in 4 minutes", "url": "https://backup.example.com/"}'
```

(A token in quotes there must lose them on the way. The words do stand in both; `-d @notice.json` reads them from a file.) The title is one line of at most 120
characters, the message one of at most 500, and the address is https, with no user in it, of a host that a browser takes, and of at most 2048 characters;
the whole body is at most 4096 bytes. All three are needed.

The answer is a success, 200, only where a browser's push service took the push, with how many did: `{"browsers": 3, "took": 2,
"failed": 1, "gone": 0, "why": ["HTTP 500"]}`. Where nobody was notified it is an error, and says why: 409 where no browser is
subscribed (or the last one is gone), 503 where each push failed, 500 where there is no key to sign with, no `python3-cryptography`, or
a file that cannot be read; 400 for what is no notice, 401 or 403 without the token. It comes within 30 seconds, most often
at once. A notice is sent once: unlike a row's, a push that failed is not asked again on later passes, so whoever asked may ask
again. A browser that did not get it, or was turned on later, never shows it in place of what a later push is for. Where a
push service took the push and its answer was late or lost, that browser counts as failed, and its push shows "Bosun:
something waits for you" without the words. A
subscription that is gone is removed, as by the watcher.

The words are held in the server's memory alone, the last 50 notices and none older than a day, for the service worker to
fetch from `/api/push/waiting`, beside the rows. A phone that gets the push after that, or after a restart of the server, shows
"Bosun: something waits for you". While they are held, whoever can read the page can read them, and so can whatever the page
passes, as above; the push service learns no more than of a row. Which browsers a notice was sent to stands beside its words as hashes, which tell nothing to who
does not know a browser's address. The watcher's log says of each notice who asked, when, and to how many
browsers it went, with none of its words: `a notice by the token, from 127.0.0.1, went to 2 of 3 browsers (1 failed, HTTP
500)`, or `by an owner's login`. Behind a tunnel or a proxy the address is its own, as with Stop.

Until #158 the notifications went through ntfy. Its settings, `~/.config/bosun/notify.env`, are no longer read, and the
file can be deleted.

**On the home screen** (#104). Added to an iPhone's home screen, the page shows Bosun's icon, `web/icon-180.png`
(`web/icon-512.png` for the manifest, `web/manifest.webmanifest`), and opens full screen, without Safari's bars, the
status bar over the header. The header, the charts and the pane keep clear of the notch and the home indicator. The
icons are drawn once from `docs/bosun.svg` on its own dark background, with no transparency (iOS would fill it with
black), and committed; nothing draws them at run time.
<!-- The icons were made with ImageMagick 7:
for s in 180 512; do magick -density 576 -background '#0f172a' docs/bosun.svg -resize ${s}x${s} -alpha remove -alpha off PNG24:web/icon-$s.png; done
-->

Above the groups, a filter: by kind, by text (every word must be found in the row: its label, `#<issue>`, its id, a
word of its command, its issue's labels or its outcome), and for the history by outcome (done, failed: a build ended by a fault of the machine, a session with a non-zero exit
or that waits for the owner; #78)
and time (today, 7 days, all). The filter applies to every row: a build that matches shows with its session above it,
open, even where the session does not match. It is kept in the page's address (`?kind=build&outcome=failed&q=659&when=7d`, beside
`#job/<queue>/<id>` of the open detail), so a filtered view can be bookmarked.

Every job shows what it needs as icons:
a session Claude, a build a container, a planner round its runner's model (Claude, or Ollama where the runner is
`local: true`), and a GPU or a HIL rig where the runner's `uses:` in `/etc/watchbill/organisation.yml` names one; the
tooltip names the model (from the job's tokens, else the plan's stamp, else the runner's planner).
A click on a row opens its detail on the right:
the issue and pull request, the window, its builds, the watcher's lines on it, its tokens by model, its outcome and the
head of its report; for a planner round, the rounds on the plan's ref. A running job's load (#162) is there too, from the
samples of its row's line and live as that is: CPU (its scale, in cores, at the left) and memory (at the right) from the
job's start to now, and under it, in words, the values now and the highest. A job that ended has it to its end, from the
database (#166), after any restart too, with the time of its last sample where that is from before the end; where nothing
of it is kept, the pane says so. The page updates in place as the server pushes a
new state (Server-Sent Events), within a few seconds of a change.

**A build's log, as a CI job's** (#59). A build's detail has its command, exit, times and the session it is of, then
its failure first: for `cargo test`, each failing test with its panic and assertion, each `error[E…]` and `could not
compile` with their lines, the `test result: FAILED` of each target and the targets that failed; for Robot Framework,
each failed test with its message, and the run's summary; for anything else that failed, its last 40 lines. Under it,
the whole log (the newest 20,000 lines; the raw log has them all), in sections that fold: for cargo one for the build
and one for each `Running …` target, open where one failed, else the last. Each line has its number, which links to it
(`#job/builds/<id>;L<n>`); a search marks the lines that hold the text (Enter for the next, Shift+Enter the one before);
"Raw" downloads the log. Colours (ANSI) show as colours; the text is escaped. A running build's log follows over a
stream of its own (`/api/log/builds/<id>/events`, a line a second at most), scrolling with it unless the person
scrolled up; the pane is patched, so the log is not drawn again from nothing. A session's or planner round's detail shows
its window's last 30 lines, as `bosun out s<id>`, kept up to date the same way while it runs. Of a planner round that
has ended with its window left open (#173), the lines are read once, as the pane is opened, and do not follow the window.

The page reads a build's log only from `/var/tmp/bosun/logs/b<id>.log`, else from task-spooler's output file of the job
(a `ts-out.*` of `/var/tmp/bosun`, as `tsp -l` names it); a path is resolved, links and all, and anything else is refused.
It never reads a file a command names: a build queued before logs were kept, whose command wrote its own file, shows no
log. Reading a log changes nothing. **Note:** the page is open to the LAN with no login (#30), so a build's log is
readable there.

**The resource page** (`#resources`) shows each resource with its capacity, what holds it now (a click opens the job),
what waits for it, its warning, and its use over time (1 hour, 24 hours, 7 days): for the cores the load, its 5-minute
average as the kernel gives it with the 1-minute as a thin line, against the cores; for memory, used and available
against the total, and under it the pages swapped in a second against the warning's threshold (a sample of before the
rate was kept has none: the line starts at the second sample that has it). **The settings** (`#settings`) are in
sections by what they are about (#189), each field a slider with its count or a switch, as Backends draws them, and
each change saved as it is made, with the token: **General** keeps what is of the whole Bosun, what each kind of job
needs, the pool of long-running jobs, the warning of a job waiting for a slot, and the version; **Models**
(`#settings/models`) Claude's budget for 5 hours and 7 days (a switch: off, no budget) and the warning of Claude's use;
each machine's slots, what it keeps back and its warnings are on its backend's card, under Backends. A session's median is its label's, as the ETA's; a
build's is that of the builds of its kind that ended well (its label's last part, numbers as `#`); a planner round's,
that of the rounds that ended. A box with no median does not fill.

**Backends** (#126). The settings have a list of sections on the left: General, Backends
(`#settings/backends`), Models, Trackers (`#settings/trackers`, see Trackers above) and Notifications; on a phone the list is a row above, and Backends puts its cards over the settings. Backends has
a card for each backend, in the file's order: its name, "Bosun runs here" on this machine's, "when reachable" where it
is available only then, how it is reached and its `wb`, its state with a dot (online with its load over its cores;
asleep with the time of its check, the card ghosted; drained; wb differs; unchecked), its sessions and builds in use
over their slots as small boxes (builds "off" where it runs none, with a build's memory where it runs them), and what it
has. A click on a card chooses it, outlined, and its settings show beside the cards: its name (a backend is not
renamed), reached by (this machine, or SSH to `user@host`), runs (a toggle for sessions and one for builds: off is 0
slots), its session slots and build slots as sliders with the count (on this machine's, its plan slots too, and beside
each a switch **What fits**: on, the slider shows the count that fits and is not set; off, the count is set by hand),
**Kept back** (its memory and cores, as sliders), **Warnings** (the 5-minute load as a share of its cores, the memory
available, the pages swapped in a second, as sliders; over SSH only its load is read, at each check, and it warns on its
card with the "!" of a resource), available (always, or when reachable), has (what
its check found, and the owner's words, with + add and a × on each), its checkouts' folder, and its `wb` against the pin.
Check now, Drain (Undrain where it is drained) and Remove (asked first; refused by `bosun` while a job runs there, and the
refusal is shown) are under them; "+ Add a backend" asks a name and `user@host`. Each change runs `bosun backend` on the
server (`POST /api/backend/<act>`, with the token, as the settings), and the page shows what holds on its next update.
With more than one backend, the header counts the slots over them all (`3 backends · sessions 2/5 · builds 1/3`, then
the plans queue's), and the left panel's resources give the sessions and builds their line each, then a row for each
backend with its name, its state's dot and its session and build boxes (a planner round placed there holds a session box,
in the plans' colour, `p<id>`, #147); a click on a backend's name opens its settings.
With one, the header and the panel are as before. A running job on a backend over SSH says so in its row (`on laptop`),
and its pane names the backend beside its window, with the line that reaches it from a terminal, `ssh -t <host> tmux
attach -t watchbill:<label>`. Its window's lines are read there (`ssh -o BatchMode=yes -o ConnectTimeout=5 <host> tmux
capture-pane …`) only while its pane is open, kept 10 seconds; a backend that does not answer gives no lines, and its
row no "no window". A question in it, as the watcher found it there, is answered with the same line.

It reads what `bosun` reads, and changes no job: task-spooler is asked only with `-l`, `-i`, `-p` and `-S`, and tmux only for
a window's lines (`capture-pane`, over ssh for a session on a backend over SSH) and its windows and panes. It reads the
process table here, and that of a backend with a running job over ssh (the load of a job, above). The ETA follows the
same rule, from `web/eta.py`; the resources', from `web/resources.py`. It writes its samples of load, memory, swap (with `pswpin` and `pswpout`), slots and
Claude's usage, every 30 seconds, and the load of the jobs, to its database (above), and the settings' file.

**Tokens.** The figures come from Claude Code's transcripts of every folder it was started in (`~/.claude/projects/*/`,
each session's subagents included; `BOSUN_TRANSCRIPTS` names one folder of transcripts to read instead). Of each line,
the dashboard reads only `timestamp`, `sessionId`, `message.model` and `message.usage` (input, cache writes, cache
reads, output). It never keeps, logs or serves the content of a message, a tool's input or output, or any other field. A
transcript is a job's when it began within 2 minutes after the job's start (of a session known from the watcher's log
alone, whose start there is late, 2 minutes before it too), in the folder the job works in: the one its command begins
by going to (`cd <folder> && …`, as a tracker's command does), the checkout for a planner round, and for a session
outside the queues the folder its `claude` runs in, from that claude's start, as the process table says them, and once it
ended as the watcher's log kept them (one whose folder is not known has none, #179). A command with no
`cd` has the checkout's transcripts first, then any other's; where the folder cannot be told (a `cd` to a variable, a
second `cd` or `pushd`, a session known from the log alone), every folder is looked in. Of two jobs started together in
one folder, the first has the transcript that began first. A session on a backend over SSH has its transcript there, so
it shows no tokens here. The charts count every transcript of this machine, a person's own sessions too. The tables and
the chart count input, cache writes and output; cache reads are shown apart, as they are many and cheap. The figures are
estimates, and the page marks them `≈`, with a tooltip: a transcript is matched to a job by its folder and its start,
and a message streamed over several lines repeats its usage, which is counted once.

The page is plain JavaScript and Tailwind's classes, compiled into the committed `web/app.css` by `web/build-css.sh`
(Tailwind's compiler from npm; run it after changing classes). The page loads nothing from the network.

## Install

Needs `tsp` (task-spooler), `tmux`, `gh` logged in as the owner and as the bot, `jq`, `wb` for `bosun plan`, and
`python3` for the ETA of `bosun` and for `bosun web`. Bosun starts no model: the commands its sessions run, and what
they need, are the person's or the team's.

```
./install.sh
bosun watch -n
systemctl --user enable --now bosun-watch.timer bosun-web.service
loginctl enable-linger "$USER"     # so the timer runs with no one logged in
```

The command had another name before (#128). `install.sh` moves an install under the old name once, saying each step in
a line: its config to `~/.config/bosun` (its settings renamed `BOSUN_…`), its state to `/var/tmp/bosun`, its timer and
service replaced by the bosun ones (enabled or started where the old ones were), and its command, completion and page
removed. While a job runs or waits in an old queue, it changes nothing and says to run it again later. A second run finds nothing old.

Before trackers (#132), the watcher's repository was the setting `BOSUN_REPO` and the First Mate's were
`BOSUN_DELEGATE_REPOS`. Where there is no `~/.config/bosun/trackers`, `install.sh` writes it once from `BOSUN_REPO`'s
value in the env files of `~/.config/bosun` (else `fa1k3n/watchbill`): a tracker labelled `issue`, its brief
`enqueue.md`, that queues as before once the owner gives it a command (`bosun tracker set <name> command=...`; Bosun
supplies none, #143). The First Mate left Bosun (#143), so `BOSUN_DELEGATE_REPOS` makes no tracker. The two lines then
leave the env files, each kept first as it was in a dated
copy, and it says in a line what it wrote. A second run changes nothing.

## Tests

```
python3 -m unittest discover -s tests
```

Python's own `unittest`, on samples kept in `tests/samples/`, written by hand in the shape of the real files with every
text made up: `tsp -l` and `tsp -i` of each state, the watcher's files, a plan's log, transcripts, and build logs in
the shapes of real ones (`tests/samples/logs/`: cargo's failed tests and failed compile, Robot Framework, colours). They test the parsers,
the tokens and the matching of a transcript to a job, the groups of the page, the ETA at a fixed time, and the resources
(the settings file, the slots that fit, the token, Claude's usage from a status line, a box's fill, the warnings), and the
charts of quality (`tests/samples/kpi/`: the defects by release, a stop's start and end, before and during the build,
the lead time, per milestone, the 15-minute cache of the project), who may act with no token typed (an owner's JWT, with keys
made in the test and a stand-in for the team's, and all that must refuse one; a pairing code; its QR code, held against
libqrencode's and read back by a reader of the tests' own), the notifications, and those others ask for (sent to a
stand-in push service on `127.0.0.1`, never the network; the signature checked against its public key, which needs
`python3-cryptography`), the sessions and heavy builds outside the queues and what a session does, and a session outside as a row of Running
with no Stop and its entry in History (on a process table of the tests' own, `BOSUN_PROC`; every other test is given an empty one, whatever runs on the machine), the load of a job (which processes are its, the CPU between two samples, the buckets its run is kept in and their gaps, a backend over a stand-in `ssh`), its database (`BOSUN_DB`, always in a folder of the tests' own: the lines and samples written and read back, a restart, an id used again, the thinning, a file that is lost, corrupt, locked or full), that no line of Bosun's code starts a model, the backends (the file, a check's record, the states, the slots' sum, where a job is placed, and a session, a build, a planner round (#147), a stop and an attach on a backend over a stand-in `ssh` that answers as a host awake or asleep, never a real host), and a build's log (what failed, its sections, the
paths it may be read from, what the server gives of it, over HTTP too); the page's pure functions (the cards' layout,
ANSI colours to escaped HTML, the notices from two states, their grouping and the bell's list, what Settings → Notifications says and does) and its
service worker, with stand-ins of a browser, run in node where it is installed; `bosun` itself
runs in them against stand-ins of `tsp`, `tmux`, `date`, `gh` and `systemd-run` that read the samples (`BOSUN_ROOT` points it at a copy of the
watcher's files). `install.sh` runs in them against a home and roots of their own and stand-ins of `systemctl` and
`tsp` that record what they are asked (`BOSUN_ROOT`, `BOSUN_OLD_ROOT`). The window of a session is opened in a real `tmux`
too (`tests/test_session_window.py`), whose server has its socket under the test's own folder, never the person's; so do the unattended rounds of `bosun plan` and `bosun role` (`tests/test_unattended.py`, #181), against a stand-in of `wb` that says what it was asked, where, with which environment of git and which refs it found, and real git repositories for origin, the person's checkout and the unattended checkout. A pull request runs them, and ShellCheck, on Fedora (`.github/workflows/checks.yml`).
