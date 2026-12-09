<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/wbq-dark.svg">
  <img src="docs/wbq-light.svg" alt="" width="64" height="64">
</picture>

# wbq

The queues of a build server where agent sessions build a repository: three queues of
[task-spooler](https://viric.name/soft/ts/), and a watcher of GitHub.

- **builds** (2 slots): the heavy builds, cargo, containers, packaging.
- **sessions** (2 slots): Claude sessions, each in a window of the tmux session `watchbill`.
- **plans** (1 slot): planner rounds of `wb` (`wb start planner`), each in a window `plan-<issue>`, so a
  planner never takes a slot from a piece being built.

**One host. wbq is a bridge until `wb` starts the roles; it never places work or holds a rule.**

It is a tool for building Watchbill, kept apart from it. `wb` never needs it, and it holds no rule of
Watchbill's process: the briefs say how a piece is run, and in time `wb start` decides what may start.

## Use

```
wbq                        what runs and waits, one line a job; wbq help for the rest
wbq -f                     the same, kept up to date
wbq enqueue 681            a session that takes issue 681 from where it stands to ready
wbq attach issue-681       go into its window (Ctrl-b d to leave)
wbq out -f b12             follow a build's output
wbq watch -n               what the watcher would do now
wbq move issue-415         a waiting job to the front (or: before issue-520, after issue-520)
wbq plan -n 712            what wbq plan 712 would do: the job, the plan, the planner round
wbq plan 712               queue a planner round for issue 712 (window plan-712)
```

`wbq plan <issue> [<plan>]` works in the checkout (`WBQ_CHECKOUT`). Where the issue has no job, it runs
`wb add --from github <issue>`; where the job is in no plan, `wb plan <job> -b <plan>`. The plan's name is by default
`<issue>-<words>`, the first three words of over 3 letters of the issue's title; a name that starts with `issue-` is
refused, as the branch would read `issue-issue-…`. It then queues `wb start planner <plan>` in `plans`, and refuses
an issue that has a planner queued or running already. It never accepts a plan: `wb accept` is the owner's.

The ETA of a session is a forecast, and changes nothing. A piece takes the median length of past sessions of its label (`WBQ_SIZES`, by default `feature enhancement defect`, else `other`), from the watcher's log; a label with under 3 sessions takes the median of all of them. A blocked piece follows its blockers, on a line `held`. The labels are those the watcher last read, so `wbq` asks no network. Builds and planner rounds have no ETA. The time a person takes to answer or merge is not in it; `wbq -v` gives the medians.

## The watcher

`wbq watch`, run by `wbq-watch.timer` every 2 minutes, reads GitHub and the queue:

- **An issue assigned to the bot** (`WBQ_BOT`, fa1k3n-bot) is queued with `wbq enqueue <n>`, once for each
  assignment; the assignment stays. An issue blocked by an open issue waits, and is queued when the blocker closes.
- **A review requested from the bot** on an open pull request whose branch is
  `issue-<n>-…` queues `wbq enqueue <n>`, once, and clears the request.
- **A ready pull request that no longer merges with `main`** (GitHub says `CONFLICTING`) queues
  `wbq enqueue <n>` for its issue, once for each head, so the session brings `main` in and has the merge looked at.
  A draft is left to the session working on it.
- **A finished session** has its window closed, which frees its slot. Finished means its last step is on
  GitHub after it started: the bot's approval at the pull request's head, its review that requests changes, a comment on
  the issue starting `[session] waits for the owner`, the pull request merged or closed; or its report
  `/var/tmp/wb-<n>-report.md` written.
- **A queued issue that is closed, or no longer assigned to the bot,** leaves the queue before it starts, and
  the bot comments `[dequeued]` with why. A running one is left running, with one line in the log: unassign the
  bot before you take an issue over by hand.
- **A planner round that has ended**, its `[end]` on the plan's ref (`refs/watchbill/plans/<plan>`, fetched from
  origin) after the round began, has its window closed, and the bot comments once on the issue
  `[planned] <plan> round <n>: <k> questions open`, or `ready to accept (wb accept <plan>)`, or, for a round that did
  not complete, `ended <how> (wb status <plan>)`.
- **A stuck session**, its window unchanged for `WBQ_STALL` minutes (30), shows as `stalled`. It is never stopped.
- **A merged piece** (merged after the watcher first ran) has its leftovers under `/var/tmp` listed once in
  the log, for a person to remove: `wb-<n>`, `wb-<n>-…`, `wb-<n><letter>`, `wb-<n><letter>-…`. A checkout
  with work on no remote is listed as kept. wbq deletes nothing.

On the issue, the bot says where the piece is: **`[enqueued]`** when it is queued (with the host and the session's id;
its place in the queue is `wbq`'s to show, as it changes), and **`[started]`** when it has a slot (with `wbq attach issue-<n>` to watch it).
`wbq enqueue <n>` by hand assigns the bot and says `[enqueued]` too, so every issue in the queue carries the bot.

Each act is a line in `/var/tmp/wbq/watch/watch.log`.

## Install

Needs `tsp` (task-spooler), `tmux`, `gh` logged in as the owner and as the bot, `claude`, `jq`, and `wb` for `wbq plan`.

```
./install.sh
wbq watch -n
systemctl --user enable --now wbq-watch.timer
loginctl enable-linger "$USER"     # so the timer runs with no one logged in
```
