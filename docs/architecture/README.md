# Bosun's architecture

Bosun's architecture in C4, written in [LikeC4](https://likec4.dev) (#140, line 1 of #139). It is drawn from the code on
`main` at 9e912bf, and brought to #143: Bosun never starts a model itself, the First Mate leaves it, and a person's
long-running jobs come in; and to #158: the notifications go by Web Push to each browser, in place of ntfy; and to #168:
an owner by Cloudflare Access, and pairing a device; and to #169: others ask Bosun for a notification. Where
the code and an issue's words differ, the code says what is, and the difference is marked.
Every later issue of #137 and #139 names the elements it changes.

The model stands alone. It does not import fa1k3n/watchbill's model, so `wb` is a system of its own here. Joining
Watchbill's whole model, as its `docs/architecture/REPOS` joins the extension and the adapters, is a later step.

| File | What it holds |
|---|---|
| `specification.c4` | The kinds of element and the tags |
| `landscape.c4` | The people and the systems around Bosun |
| `bosun.c4` | Bosun's containers, the server's components, and how they meet the systems |
| `records.c4` | Every record: where it is, how it is kept, who writes and reads it |
| `interfaces.c4` | The page's API route by route, the command's words, and what Bosun asks of the systems around it |
| `views.c4` | The views below |

Each difference of today's `main` from what it should be carries the tag `#difference` and a sentence under
`difference` in its metadata. The view `differences` shows them all.

## How to render it

As fa1k3n/watchbill's checks do, with LikeC4 1.61.1, from a folder outside the repository:

```
npx --yes likec4@1.61.1 build --no-app-config --output <folder> docs/architecture
npx --yes likec4@1.61.1 export json --skip-layout -o <folder>/model.json docs/architecture
```

Neither may print `ERROR` or `Invalid`. Graphviz is not needed: LikeC4 lays the views out with its own WebAssembly.
`npx likec4@1.61.1 start docs/architecture` opens the views in a browser.

## The landscape

The view `index`.

| Element | What it is |
|---|---|
| IT | Runs and administers Bosun for an organisation: its resources, the pool of long-running jobs, backends and trackers. Today the owner, alone. |
| A team's person | Follows their own jobs, runs their own long-running jobs, and is reached when away. Today the owner, who is IT too. |
| Bosun | Where and when jobs run, the services the work comes from and goes to, a pool for each person's long-running jobs, and a view of each person's jobs. It never starts a model itself. |
| wb | The rules of the work, on the build server and on each backend. Bosun runs it as a process. |
| GitHub: the forge and the tracker | Issues, pull requests, reviews, the project of defects. The only tracker and forge today, reached through `gh`. |
| The browsers' push services | Apple's, Mozilla's or Google's: each carries a push to a browser that turned notifications on, on a phone or a desk. A push has no word in it. |
| Cloudflare Access | Optional: the login in front of the page where it is reached through a Cloudflare Tunnel. It signs who each request is from, and Bosun checks that by the team's public keys (#168). |
| Backends over ssh | Machines that run sessions and builds. Nothing of Bosun is installed on them. |
| Model runners | Claude Code, and the runners of the organisation's file. wb starts them for its roles. Bosun never starts one itself: a session runs the command a person or their tracker gives, which may start one. |
| tmux | The tmux session `watchbill`, here and on each backend: a window for each session and planner round. |
| systemd, the user manager | The watcher's timer, the server's service, a build's memory cap in a scope, and each long-running job as a transient user service. |
| The host | The build server's `/proc`, `/proc/vmstat`, rpm database and `/etc/os-release`. |
| task-spooler | One machine's queue of commands. Bosun runs three servers of it as its queues. |
| gh | The GitHub CLI, logged in as the owner and as the bot. Every call to the forge goes through it. |
| The First Mate | A tool of its own (fa1k3n/first-mate) that acts for one person while they are away. It left Bosun (#143). It may run as one of that person's long-running jobs, as any command does; it knows nothing of Bosun's inside, and Bosun nothing of what it does. |

## The containers

The view `containers`. Everything runs on the build server as one Unix user, but the page, which runs in a person's
browser. Every container is marked `#difference`: each has at least one thing to change, said below.

| Element | What it does | Technology |
|---|---|---|
| The command | `bosun`: every word of a person or a script, and the four jobs the queues run, which place a job on a backend and open its window. A session runs the command it is given; `bosun run --detach` starts a person's long-running job. | POSIX shell (`#!/bin/sh`), 1,244 lines; bash completion |
| The queues | builds, sessions (a person's command in a window, and `bosun run`) and plans, each run in order on its slots. A long-running job goes through none of them. | task-spooler: three servers on sockets in `/var/tmp/bosun` |
| The watcher | One pass every 2 minutes: backends and slots, each tracker that has a command, finished and stalled sessions, questions, charts, notifications. | `bosun watch` (the same shell file) with Python modules; a systemd user timer |
| The server | `bosun web`: the page, its API, the state as Server-Sent Events, the samples, and an act run as `bosun` or `gh`. | Python 3, the standard library's `http.server`; the user service `bosun-web` |
| The page | The dashboard: Activity, a person's long-running jobs under Running, a pinned job in the header, the charts, a job's pane, Resources, Settings, Trackers, Backends, Notifications; and its service worker (`sw.js`), which shows a notification with the page closed too. | Plain JavaScript, HTML, Tailwind CSS compiled once and committed |
| The installer | `install.sh`: puts Bosun in the user's home and moves an install of Bosun's old name. | POSIX shell |

The server's modules, in `web/`, keep the rules. The server imports them; the command and the watcher run them as
programs. The view `serverComponents` shows them.

| Element | Files | Its words as a program |
|---|---|---|
| HTTP handler and routes | `web/server.py` | |
| The state and its stream | `web/server.py` | |
| The acts | `web/server.py` | |
| Samples | `web/server.py` | |
| Token estimates | `web/server.py` | |
| Reads of wb's files | `web/server.py`, `web/kpi.py` | |
| ETA | `web/eta.py` | facts on standard input |
| Resources (the pool of long-running jobs among them) | `web/resources.py` | slots, room, get, check, statusline, written, unwritten |
| Backends | `web/backends.py` | list, add, set, drain, check, remove, slots, pass, place, where, known, home, can, needs |
| Runs | `web/runs.py` | status, mine, record, get |
| Sessions outside the queues | `web/outside.py` | list, pass |
| Charts of quality | `web/kpi.py` | fetch |
| Waits for the owner | `web/waits.py` | head, fetch |
| Question dialog | `web/question.py` | line |
| Build log | `web/buildlog.py` | |
| Notification | `web/notify.py` | pass |
| Web Push | `web/push.py` | |
| Who a request is from (Cloudflare Access, pairing) | `web/access.py` | |
| Long-running jobs | `web/longjobs.py` | check, record, state, list, mine |
| Load of the running jobs | `web/load.py` | |
| The database of the load | `web/store.py` | |
| Trackers | `web/trackers.py` | list, add, set, remove, watch, why, find, job, main, migrate |
| Connect with GitHub | `web/github.py` | |

`waits.py fetch` and `notify.py pass`, which the watcher runs, import the whole of `server.py` to work out the rows of
Waits for you.

**The load of the running jobs** (#159). Every 5 seconds here, and every 10 on a backend with a running job, one script of
sh reads the process table, over one ssh there, and `load.py` works out each job's CPU and memory from its own processes.
The whole run of each running job (#162), in at most 100 points, older ones joined, is in the server's memory, and written
beside it to the database (#166, `store.py`), from which a restart goes on. The points go to the page as an event of their own, apart from the state, and the page draws both the line in the
job's row and the larger one in its pane from them. Of a job that ended the database keeps the line for good, and the page asks for it once (`GET /api/loads`).

**A person's long-running jobs** (#143). `bosun run --detach --label <label> [--pin] -- <command…>` starts one with
`systemd-run --user --collect --unit=bosun-long-<user>:<label>`, `MemoryMax` the pool's cap and no swap, its output
appended to its log. It goes through no queue and takes no slot. The pool is IT's, in the resources settings:
`long_per_person`, `long_total`, `long_memory_gb`. Long-running jobs (`longjobs.py`) checks the pool, writes the
records, and reads what runs now from `/proc` by each process's cgroup. `bosun stop l:[<user>:]<label>` stops the unit;
the records stay. The state the page reads has `long` and `long_pool`.

**Sessions and trackers** (#143). `bosun session <name> -- <command…>` runs the person's command in the window, here or
on a backend. A tracker's `command` is the line of sh its sessions run (`{brief}`, `{n}`, `{repo}`); there is no
default, and a tracker without one queues nothing. Bosun writes no settings of Claude's and starts no model.

## The records

The view `records`. Once: written once and never changed. Appended: lines added. Changed: changed or replaced in
place. A secret is marked so.

| Element | Where | Kept | Written by | Read by |
|---|---|---|---|---|
| The queue of jobs | the memory of each task-spooler server, `/var/tmp/bosun/{builds,sessions,plans}.sock` | changed | the queues, at the command's and the watcher's word | the command, the watcher, the server, the completion |
| task-spooler's output files | `/var/tmp/bosun/ts-out.*` | appended | the queues | the server, `bosun out` |
| Build logs | `/var/tmp/bosun/logs/b<id>.log` | appended; removed with the job | the command (`run-build`, `stop`) | the server, `bosun out` |
| The watcher's log | `/var/tmp/bosun/watch/watch.log` | appended | the watcher, the command, the server (a notice) | the server, the ETA, the notification, the command |
| The issues' list | `/var/tmp/bosun/watch/issues` | changed each pass | the watcher | the command (ETA), the server |
| The pull requests list | `/var/tmp/bosun/watch/prs.tsv` | changed each pass | the watcher | the watcher, the server |
| The pull requests the reports name | `/var/tmp/bosun/watch/report-prs.tsv` | changed | Waits for the owner (`waits.py fetch`) | the server |
| The figures of the charts | `/var/tmp/bosun/watch/kpi/*.json` | changed | Charts of quality (`kpi.py fetch`) | the server |
| The watcher's marks | `/var/tmp/bosun/watch/`: `assigned-`, `blocked-`, `started-`, `told-`, `uplift-`, `.hash`, `.stalled`, `.question`, `.unwanted`, `.planned`, `since`, `cleaned` | some once, some changed or removed | the watcher | the watcher, the server, the command |
| Backend checks | `/var/tmp/bosun/backends/<name>/check-<epoch>.json` | once | Backends | Backends, the server |
| Placements | `/var/tmp/bosun/backends/placed/<s\|b><id>.<epoch>` | once | Backends | Backends, the server |
| Run records | `/var/tmp/bosun/run/<key>.json`, `.granted`, `.done` | once | Runs, the command | Runs, `bosun stop`, the server |
| Long-running jobs' records | `/var/tmp/bosun/long/<ns>-start-<pid>.json`, `-pin-`, `-unpin-` | once | Long-running jobs, run by the command (`run --detach`) and the server (Pin, Unpin) | Long-running jobs, the command, the server |
| Long-running jobs' output | `/var/tmp/bosun/logs/bosun-long-<user>:<label>.log` | appended | systemd, as the job runs | a person; the page names its path |
| Claude's usage | `/var/tmp/bosun/claude-limits.json` | changed | `bosun statusline` | the server; Resources, run by the watcher, for its age (#188) |
| The database of the load | `~/.local/state/bosun/bosun.db` (SQLite, with its `-wal`, `-shm` and `.lock`) | a job's line once, as it ends; samples appended, thinned after 30 days (a job's) and 7 (the host's) | the server, alone | the server |
| Samples of the host, before #166 | `/var/tmp/bosun/web/samples.jsonl` | left as it was | no one | the server, once into each new database, and at a start where the database gives no samples |
| The resources settings | `~/.config/bosun/resources` | changed | the Settings page, IT by hand | Resources |
| The backends file | `~/.config/bosun/backends` | changed | `bosun backend`, the page | Backends, the completion |
| The trackers file | `~/.config/bosun/trackers`; briefs in `~/.config/bosun/briefs/<name>.md` | changed | Trackers (`bosun tracker`, the page), the installer once | Trackers, the command, the watcher, the server |
| web.env (secret) | `~/.config/bosun/web.env` | by hand | IT | systemd, Resources (the token, the team and the owners, at each act) |
| push-key.pem (secret) | `~/.config/bosun/push-key.pem` | once | Web Push, where it is first asked for | Web Push: the server (its public half), the watcher's pass |
| push-subscriptions.json (secret) | `~/.config/bosun/push-subscriptions.json` | changed | Web Push: the server adds a browser; the watcher's pass removes one that is gone, and keeps which rows each is still owed and when each was first sent | Web Push: each pass, and the server for the service worker |
| The brief of a queued issue | `~/.config/bosun/enqueue.md` | changed by an install | the installer | `bosun enqueue` |
| Session briefs | `/var/tmp/wb-<n>-brief.md`, `/var/tmp/<label>-<n>-brief.md`; copied to a backend | changed | the command (`bosun enqueue`) | the sessions, as `{brief}` in their tracker's command |
| Session reports | `/var/tmp/wb-<n>-report.md`, `/var/tmp/<label>-report.md`, here or on the backend | changed | the sessions | the watcher, the server |
| The browser's storage (secret) | `localStorage`: `bosun-web.token`, `.cards`, `.nested`, `.panel`, `.groups`, `.notices`, `.notice-kinds`, `.push` | changed | the page | the page |
| The installed files | `~/.local/bin/bosun`, `~/.local/share/bosun/web/`, the completion, `~/.config/systemd/user/bosun-*` | changed by each install | the installer | systemd, the shell |
| Claude Code's transcripts | `~/.claude/projects/*/` | not Bosun's | the model runners | Token estimates: four fields of each line |
| wb's organisation file | `/etc/watchbill/organisation.yml` | not Bosun's | wb's administrator | Reads of wb's files |
| wb's records in the checkout | `refs/watchbill/plans/*` | not Bosun's; the plans' refs fetched in | wb; the watcher fetches | the watcher, the server |
| gh's store (secret) | gh's own configuration and keyring | not Bosun's | gh | gh |

What holds now is worked out from these each time: the page keeps nothing on the server but its samples of the host and of the jobs' load. But many
records are changed in place, and the queue itself is the memory of a server (see the differences).

## The interfaces

The view `interfaces`.

### The page's API

Every route of `do_GET` and `do_POST` in `web/server.py`, each an element of "The page's API". A read is open to whoever reaches the port. An act needs
`Authorization: Bearer <BOSUN_WEB_TOKEN>`, compared in constant time; with no token set, an act is refused (403) and
the page shows no button for it. An owner by Cloudflare Access (#168) needs no token: their request carries a JWT that
Access signed, and counts for an act only with `X-Bosun-Page: 1` and, where it has an `Origin`, the page's own. `allowed()`
of `web/server.py` is the one place that decides. Every answer forbids a frame (`X-Frame-Options: DENY`,
`frame-ancestors 'none'`), as a page framed by another site would itself send what its person is led to click. No route checks a session or a role. The role below is the one
#137 line 4 gives it.

| Element | Role | What it does | Guard today | Role by #137 |
|---|---|---|---|---|
| `GET the page files` | read | `/`, `/index.html`, `/app.css`, `/app.js`, `/qr.js`, `/sw.js`, the two icons, the manifest | none | team |
| `GET /events` | read | The whole state as Server-Sent Events, pushed on each change; and the event `load`, the running jobs' CPU and memory over their whole run (#162). The stream's `id` is when this Bosun started, so that a page knows a restart | none | team |
| `GET /api/state` | read | The same state once; the page does not call it | none | team |
| `GET /api/samples` | read | The host's samples, `?hours=` up to 7 days | none | team |
| `GET /api/loads` | read | The load lines of jobs that ended, `?jobs=<queue>/<id>@<start>,…`, at most 300 (#166) | none | team |
| `GET /api/job/<queue>/<id>` | read | A job's detail: issue, pull request, builds, the watcher's lines, tokens, outcome, report head | none | team |
| `GET /api/log/<queue>/<id>` | read | A build's log, failure first, or a window's last lines | none | team |
| `GET /api/log/<queue>/<id>/events` | read | The same as it grows | none | team |
| `GET /api/log/<queue>/<id>/raw` | read | A build's whole log, as a download | none | team |
| `GET /api/settings` | read | The settings, the pool among them, what fits, whether whoever asks could act | none | team |
| `GET /api/who` | read | `{owner, token}`: whether the request is of an owner by Access, and whether a token is set; no email (#168) | none | team |
| `POST /api/pair/new` | act | Makes a code that gives another device the token: 5 minutes, one use, in memory alone (#168) | the token alone | IT |
| `POST /api/pair` | act | Gives the token for a good code, `{code}`, and ends it; 410 for any other | the code | whoever has the link |
| `POST /api/settings` | act | Changes `~/.config/bosun/resources` | the token, or an owner by Access | IT |
| `POST /api/stop/<queue>/<id>` | act | Runs `bosun stop` | the token, or an owner by Access | IT |
| `POST /api/move/<queue>/<id>/<before\|after>/<id>` | act | Runs `bosun move` | the token, or an owner by Access | IT |
| `POST /api/backend/<add\|set\|drain\|check\|remove>` | act | Runs `bosun backend` | the token, or an owner by Access | IT |
| `POST /api/stop/long/<user>/<label>` | act | Runs `bosun stop l:<user>:<label>` | the token, or an owner by Access | the person, IT |
| `POST /api/long/pin` | act | Writes a pin record of a long-running job, `{user, label}` | the token, or an owner by Access | the person |
| `POST /api/long/unpin` | act | Writes an unpin record | the token, or an owner by Access | the person |
| `GET /api/push` | read | The public key a browser subscribes with, or why there is none | none | team |
| `GET /api/push/waiting` | read | What the service worker shows on a push: the rows of Waits for you, each with when it was first sent, and the notices held, `{rows, notices}` | none | team |
| `POST /api/push/subscribe` | act | Keeps a browser's address at its push service, `{endpoint}` | the token, or an owner by Access | the person |
| `POST /api/notify` | act | Pushes a notice, `{title, message, url}`, to each browser subscribed, once; its words are in memory alone, the last 50 for a day at most (#169) | the token, or an owner by Access | the person |
| `GET /api/trackers` | read | The trackers, each with its command and brief, and what is left out | none | team |
| `GET /api/tracker/brief` | read | A tracker's brief, `?name=` | none | team |
| `POST /api/tracker/<add\|set\|remove>` | act | Runs `bosun tracker` | the token, or an owner by Access | IT |
| `POST /api/tracker/brief` | act | Writes a tracker's brief, the one before kept | the token, or an owner by Access | IT |
| `GET /api/github/accounts` | read | The accounts gh holds, their scopes; never a token | none | IT |
| `GET\|POST /api/github/connect`, `POST /api/github/<cancel\|repos\|disconnect>` | act | Connect with GitHub: gh's device flow, an account's repositories, a logout | the token, or an owner by Access | IT |

### The command's words

Every branch of the last `case` of `bosun` (the element "The command's words"). Exit 0 done, 1 refused, 2 used
wrongly. The command acts as whoever runs it; no word checks a role.

| Word | What it does |
|---|---|
| `show` (and no word, `-v`, `-f`, a queue, a state, a word) | What runs and waits, one line a job, with the ETA; sessions outside the queues; windows |
| `out [-f]` | A build's log, or a window's last lines |
| `attach [-r]` | Into a session's window, here or over ssh |
| `stop` | Stops a build or a session, or with `l:[<user>:]<label>` a long-running job; a planner job only while it is queued |
| `clear` | Forgets the finished jobs of the three queues |
| `move` | A waiting job to the front, or before or after another |
| `build`, `buildwait` | Queues a heavy build, with `--on` and `--needs`; `buildwait` waits for it |
| `session` | Queues a session: a window that runs the command given after `--` |
| `run` | Runs a command in this terminal once a session slot is its; with `--detach`, starts a long-running job outside the slots |
| `queue --mine [--format json]` | The caller's own run jobs, with their place, and their long-running jobs; JSON format 1 (`long` a field added) |
| `backend [add\|set\|drain\|check\|remove]` | The backends, through `backends.py` |
| `tracker [add\|set\|remove]` | The trackers, through `trackers.py`; `set <name> command=…` gives a tracker its command |
| `enqueue [-n]` | A session for an issue, from its tracker's brief, running its tracker's command; refused where the tracker has none; assigns the bot and comments `[enqueued]` |
| `plan [-n]` | A planner round of wb for an issue: `wb start planner` in a window, on the plan that holds it; where none does, `wb plan -b <plan> --from github <n>` first |
| `watch [-n]` | One pass of the watcher |
| `web` | The server, in the foreground |
| `statusline` | Claude Code's status line command: keeps the plan's usage |
| `version`, `--version` | The revision installed |
| `help`, `-h`, `--help` | The words |
| `run-build`, `run-session`, `run-plan`, `run-hold` | The jobs the queues run; no person types them |

That is 24 words: 20 for a person and 4 for the queues. The completion, `bosun.bash`, does not offer `version`.

### What Bosun reads of wb

The rule is the extension's: wb's JSON forms only (the element "wb's JSON forms"). Calling a command of wb, and
reading its exit status, is meeting wb as a process. Each read beyond is a difference.

| Where | What | Kind |
|---|---|---|
| The watcher | `wb status <plan> --format json`, `.questions`, after a planner round | a JSON form |
| The command, `bosun plan` | `wb plan -b <plan> --from github <n>`, types `wb start planner <plan>` | a process |
| Backends, a check | the exit status of `wb check` in the backend's checkout | a process |
| The command, `bosun plan` | `wb plan list`, its text, and what it says on standard error it could not read: the JSON form leaves out a plan that is done | **difference** |
| The command, `bosun plan` | `wb plan show <plan>`, its text: the issue each job is from, which the JSON form does not say; and its words where there is no such plan | **difference** |
| The watcher | the subjects `[end]` and `[stamp]` on `refs/watchbill/plans/<plan>`; fetches `refs/watchbill/plans/*` into the checkout | **difference** |
| Charts of quality, Reads of wb's files | the subjects `[stamp]`, `[end]`, `[questions]`, `[answers]`, `[needs_person]` of every plan's ref | **difference** |
| Reads of wb's files | `/etc/watchbill/organisation.yml`, with a reader of its own | **difference** |
| Backends, a check | `wb --version`, its first line of text | **difference** |
| Reads of wb's files | `rpm -q watchbill`: the package, not wb | a package |
| Sessions outside the queues | the command line of a `wb start` in `/proc` | the process table |

### The forge, tmux, task-spooler, systemd, the push services and Claude Code

- **The forge** ("What Bosun asks of the forge"): through `gh`, as the owner; a comment of the bot through `gh` with
  `GH_TOKEN` of the bot. It reads issues, pull requests, events, dependencies, reviews, comments, a search, and the
  project of defects; Connect with GitHub lists an account's repositories. It writes the bot's comments `[enqueued]`, `[started]`, `[dequeued]` and `[planned]`, assigns
  and unassigns the bot, and clears a review requested from the bot.
- **tmux** ("What Bosun asks of tmux"): `new-window`, `send-keys`, `capture-pane`, `list-windows`, `list-panes`,
  `display-message`, `kill-window`, `attach`, and `has-session` and `new-session`, here and on a backend. It types into a
  window: a session's command, `wb start planner`, Escape and `/exit`, a note to a draft's session.
- **task-spooler** ("What Bosun asks of task-spooler"): `-L -l -i -p -S -r -k -U -w -o -C`, each listing read whole
  within 10 seconds. The server asks only `-l -i -p -S`.
- **systemd**: `systemd-run --user --scope` for a build's cap; `systemd-run --user --collect --unit` for a
  long-running job, and `systemctl --user stop` to stop it.
- **The push services** ("The push"): a signed POST with no payload to each browser subscribed, for each row,
  asked again on later passes until it is taken; and one for each notice others ask for (#169), not asked again. The browser's service worker then asks the page what waits, and shows it.
- **Claude Code** ("Claude Code's status line"): `bosun statusline` keeps `rate_limits` alone, where a person puts it
  in their own settings; Bosun writes none, and where none has written it for a day says the line to set (#188). Token estimates read four fields of each transcript line.
- **A session's report** ("A session's report and marks"): how the watcher knows a session is finished, and that it
  waits for the owner.

## The trust boundaries

The view `trust` groups the elements by where they run and who reaches them.

| Element | Boundary |
|---|---|
| A person's browser, wherever the port reaches | The page and the browser's storage. `127.0.0.1` by default, reached through a forwarded port; the LAN where `BOSUN_WEB_BIND` is set. |
| The build server, as one Unix user | Every container but the page, gh and its store, tmux, systemd, wb. A session's command and a long-running job (the First Mate, say) run as this user too, with all its credentials. |
| In /var/tmp, which every local user reaches | Briefs, reports, the watcher's log, build logs, long-running jobs' records and output. Made with the default umask: other local users may read them, and a report written there ends a session. |
| Backends, over ssh | Reached with `BatchMode`: never a password. Each keeps its own credentials, set up by the owner. Bosun copies briefs there, never a secret. |
| Services on the internet | GitHub, the browsers' push services, Cloudflare Access, and the model services the sessions reach. |

**Who may do what.** Today there is one shared token, and no person is known but an owner by Cloudflare Access, where it is set up (#168).

| Who | Today | By #137 lines 4 and 7 |
|---|---|---|
| Whoever reaches the page's port | Reads everything: issue titles, report heads, a window's lines, build logs, token figures | No one without a login |
| Whoever holds the token | Every act of the page; the log says "the page at <address>" | IT: settings, the pool, backends, trackers, stop, hold, drain, requeue; a person: their own long-running jobs |
| An owner logged in through Cloudflare Access | Every act of the page but pairing a device, from the page itself | As their role |
| A Unix user on the build server | Every word of `bosun`; the log says "by the owner" | `bosun` acts as that user; an IT word without the role is refused |
| A team's person | As above, the same as IT | Every view, and their own jobs |

**Where each secret lives.**

| Secret | Lives in | Goes to | Never goes to |
|---|---|---|---|
| `BOSUN_WEB_TOKEN` | `web.env`; the server's environment (systemd); the browser's `localStorage` | the `Authorization` header of each act, in plain HTTP; a device that opens a pairing link, once | the log, the state, the page's HTML, the forge |
| A pairing code | the server's memory, as a hash, 5 minutes at most; the QR code on the page | the device that opens the link, in its fragment; the body of `POST /api/pair` | the log, an address a browser sends, the state, a file |
| The key of the pushes | `push-key.pem` | nowhere: its public half goes to each browser and push service | the log, the command's output, the page |
| Each browser's address at its push service | `push-subscriptions.json`; the browser | its push service, as the address of each POST | the log, the command's output, an answer of the server |
| The forge's tokens, the owner's and the bot's | gh's store | GitHub; the bot's, into `GH_TOKEN` of one `gh` process | a file of Bosun, the log, a backend |
| ssh keys | the user's ssh | the backends | anywhere else: Bosun never reads them |
| Claude's login | Claude Code's own store on each machine | the model service | Bosun reads none of it |

**What crosses the network.**

| From | To | What | How |
|---|---|---|---|
| A browser | The server | The whole state, logs and windows; the token on each act | HTTP, in the clear beyond the host |
| The build server | GitHub | Reads; the bot's comments, which name the build server's short host name | HTTPS, through gh |
| The build server | Each browser's push service | That something happened, and when, for that browser; Bosun's public key and the project's address. No label, no word | HTTPS, signed |
| The server | Cloudflare | A request for the team's public keys, once an hour while they serve; before that where a JWT names a key (`kid`) not among them, its signature not yet checked, every 30 seconds at most, as after a fetch that failed | HTTPS |
| The server | A browser's service worker, on a push | The rows of Waits for you: labels, and a decision or a question in one line; the notices held: a title, a message and an address | as the page itself: over HTTPS, through whatever proxy or tunnel stands before it, which can read it where it ends the HTTPS |
| The build server | A backend | Briefs, commands, a window's lines, a report's first 5 lines, a check; its processes' CPU time, memory, names and scopes, every 10 seconds while a job runs there | ssh |
| The build server | The checkout's origin | A fetch of `refs/watchbill/plans/*` | git |
| A session | Its model service | Whatever its command sends | the command a person or their tracker gives; Bosun does not confine it |
| A developer | npm | Tailwind's compiler, for `web/build-css.sh` | npx |

## The differences from what it should be

Each is tagged `#difference` on its element or relationship, with its reason in the metadata.

1. **One shared token, no login, no roles.** The acts, HTTP handler and routes, the page. Every act is "the page at
   <address>", and every command's act "by the owner". Mended by #137 lines 4 and 5, and #139 line 2.
2. **Plain HTTP on `http.server`, every read open.** The server, HTTP handler and routes. Python's documents say
   `http.server` is not for production. Beyond the host, the token crosses in the clear, and a window's lines, logs
   and report heads are read by whoever reaches the port. Mended by #137 line 6 and #139 line 2.
3. **The token kept in the browser.** The browser's storage, the page. Mended by the sessions of a login, #137 lines 4
   and 5.
4. **The command knows no role.** The command acts as whoever runs it, and logs "by the owner". Mended by #137 line 7.
5. **A core in shell.** The command and the watcher are one shell file that calls eleven Python modules;
   `waits.py` and `notify.py` import the whole server. Mended by #139 line 3.
6. **task-spooler, worked around.** The queues, the queue of jobs. A placeholder holds a slot for `bosun run`; a job
   finds its id by its pid; labels are read from text; a reader that stops freezes a queue (2026-12-08); ids start
   again after a restart; a job that waits for a backend holds a slot. Mended by #139 line 4.
7. **Records changed in place, a queue in memory.** The queue of jobs and the records tagged `#changed`. wb's rule is
   that no state is kept, only records written once; Bosun keeps its checks, placements and runs that way, and the
   rest not. For the owner with #139 line 4.
8. **Hard-wired accounts and paths.** The command, the watcher, Trackers: `fa1k3n/watchbill` and `fa1k3n-bot` as the
   tracker of no file (`BOSUN_REPO`, `BOSUN_BOT`), project 4, `~/Documents/github/watchbill`, the tmux session
   `watchbill`, `<checkouts>/watchbill` on a backend. Mended by #137 line 8.
9. **Our own process in the product.** The brief of a queued issue (`enqueue.md`: our accounts, the build server's
   images, a whole review outside wb), the watcher's reading of approvals, Request changes and `[session] waits for the
   owner`. Mended by #137 line 9; #65 retires the brief when watchbill's #649 to #651 land, and all three are closed.
10. **Reads of wb beyond its JSON forms.** The command, the watcher, Reads of wb's files, Backends: see the table
    above. Each is mended by an issue that asks wb for a JSON form, or drops the read.
11. **Stopgaps of #65.** Token estimates (Claude Code's transcripts), a planner round's rounds (`plan_rounds`). They go
    when wb records what a session used (watchbill#459) and the extension shows it.
12. **A question sent in its words: mended** by #158, in place of #93. The notification's words went to the ntfy server;
    a push now carries none, and the browser fetches them from the page. They are open to whoever reads the page's
    traffic, as the page is (2), a tunnel that ends the HTTPS among them.
13. **Reports and briefs in /var/tmp.** Session reports. Another local user may read them, or write a report that
    ends a session. The long-running jobs' records and output are under `/var/tmp/bosun` too. No issue line mends it yet: for the owner, with #137 lines 4 to 7.
14. **The build server's name in public comments.** The command and the watcher post `[enqueued]`, `[started]` and
    `[dequeued]` with `hostname -s` on the issue. For the owner, as #137 line 1 audits what is published.
15. **Installed in a home, not an RPM.** The installer, the installed files. Mended by #137 lines 10 and 11.
16. **A page with a build from npm.** The page: its CSS is compiled by Tailwind fetched from npm, and `app.js` is one
    file of 2,930 lines building HTML with `innerHTML`. Mended by #139 line 7.

Not in the model, but on the same lines: CI runs on Fedora alone, not on EL9's Python 3.9 (#139 line 6); the README is
one file of 886 lines (#139 line 5).

## The decisions

Three decisions, each for the owner, each decided before the issue that builds it. None is taken here. The packages
named were checked on 2026-12-13 in Fedora, and in CentOS Stream 9 and EPEL 9 for Enterprise Linux 9.

**2026-12-13, for the owner: the server (#139 line 2). Not taken.**

- **Keep `http.server`, and add login, sessions, CSRF, origin checks and TLS in Bosun's own code.** Nothing new to
  package. It costs security code of our own, against Python's advice, and a PAM login needs a library or a helper
  the standard library has not.
- **A framework the distribution packages: aiohttp, or Flask.** aiohttp (Fedora; EPEL 9, 3.9.5) serves streams and a
  Unix socket by itself. Flask (Fedora; EPEL 9, 2.0.3) needs gunicorn (EPEL 9) to serve, and threads for the streams.
  It costs a rewrite of `server.py`'s 2,564 lines; the login and roles are still Bosun's to write, and any add-on
  for sessions must be packaged too.
- **Cockpit in front.** Bosun becomes a Cockpit page. Cockpit (EL9 BaseOS, Fedora) logs a person in with the host's
  accounts (PAM), serves HTTPS and keeps the session. The page reaches the server through `cockpit.http` on a Unix
  socket, the bridge running as the person; the server knows the person by the socket's peer credentials, and their
  role by the Unix groups `bosun-admin` and `bosun` (#137 line 5). It costs the page's calls (fetch, EventSource)
  moved onto `cockpit.js`, an account on the host for every person, and a trial first: a stream through
  `cockpit.http`, and the peer credentials.
- **A reverse proxy (httpd or nginx) that does TLS and the login.** The server trusts a header with the person's
  name, so it must be reached only by the proxy. It costs two pieces to set up, and the login is the proxy module's.
- **Recommended: Cockpit in front, the server on a Unix socket that knows each person by the kernel.** It meets #137
  lines 4 to 7 with what EL9 ships, and nothing new keeps passwords. The shared token goes.

Changes: the server, HTTP handler and routes, the acts, the page, the page's API, web.env, the browser's storage.

**2026-12-13, for the owner: the language of the core (#139 line 3). Not taken.**

- **Keep shell for the command and the watcher.** Nothing to rewrite. It costs rules in two languages, a Python call
  for each rule the shell needs, quoting over ssh by hand, and tests that stand in for every tool.
- **Python, beside the server.** The command and the watcher become Python, one model of jobs, backends and records,
  tested once; bash stays for the completion. The standard library, and packages of the distribution where needed,
  as wb's rule for crates. It must hold to Python 3.9, EL9's `python3` (3.9.25 in CentOS Stream 9), with CI on EL9
  too. It costs a rewrite of 1,244 lines with the same words and exit statuses; the tests that run `bosun` as a
  process hold the words through it.
- **Rust, as wb.** One language with wb. It costs a rewrite of everything, about 7,800 lines: the command, the server and
  its modules; and a web framework crate packaged by the distribution.
- **Recommended: Python, held to 3.9.** It is the language of most of Bosun already.

Changes: the command, the watcher, every component of the server that the command runs.

**2026-12-13, for the owner: task-spooler, or Bosun's own scheduler (#139 line 4). Not taken.**

- **Keep task-spooler** (Fedora 1.0.3; EPEL 9 1.0.2). Nothing to write. It costs the work-arounds of difference 6,
  a queue that lives in a server's memory, and a queue of one machine under a scheduler of several.
- **Bosun's own scheduler.** The queue becomes records written once (queued, placed, started, ended, stopped, moved,
  held); what waits and what runs is worked out from them, as wb works out what holds. Each job runs as a systemd user
  unit (`systemd-run --user --unit`, which Bosun already uses for a build's cap), here or over ssh on a backend; the
  slots come from the resources and the backends, as now. It costs writing and testing the order, the slots, a move,
  a hold, a stop and a restart of the host, and moving the jobs that run across the change.
- **A batch system** (Slurm or the like). Weighed and set aside: too much to run for one host and a few backends. Its
  packages were not checked.
- **Recommended: Bosun's own scheduler, in the core's language, after line 3.** Backends, holds, requeue and a
  person's view are Bosun's already; task-spooler adds only the work-arounds.

Changes: the queues, the queue of jobs, task-spooler, the command's four job words, Placements, Run records.

## Which elements each later issue changes

| Issue line | Elements |
|---|---|
| #137 line 4, 5 | The acts, HTTP handler and routes, the page, web.env, the browser's storage |
| #137 line 6 | The server, HTTP handler and routes |
| #137 line 7 | The command |
| #137 line 8 | The command, the watcher |
| #137 line 9 | The brief of a queued issue, the watcher |
| #137 lines 10, 11 | The installer, the installed files |
| #139 line 2 | The server, the page, the page's API |
| #139 line 3 | The command, the watcher, the server's components |
| #139 line 4 | The queues, the queue of jobs, task-spooler, Placements, Run records |
| #139 line 7 | The page |
| #65 | Token estimates, Reads of wb's files, the brief of a queued issue |
