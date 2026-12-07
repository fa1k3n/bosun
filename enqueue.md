You run fa1k3n/watchbill issue #{n} as one piece, on this server, for the owner. You coordinate the piece; none of your own commits go on the issue's branch.

**Read first:** `CLAUDE.md`; `docs/working.md`, all of it; `docs/map.md`; `gh issue view {n} -R fa1k3n/watchbill --comments`. A later `[session]` comment or the owner's decision in a comment overrides the body.

**Find where it stands** before anything else, and say so in one line in the window:
- an open pull request for it: `gh pr list -R fa1k3n/watchbill --search "{n} in:body" --state open`, with its comments (`[review]`, `[answer]`, `[blocked]`);
- its branch at `origin` (`issue-{n}-…`), and what its commits hold;
- its rows: `git grep -n "Issue: #{n}" origin/main -- requirements/`; where it has none, take the next free numbers in the area after the ranges in the milestone's description, and write them into its line "Joined after the fitting out".
Then go on from there. If the piece waits for something only the owner can give (a decision the issue leaves to the owner, an issue it is blocked by that is still open), write one comment on the issue whose first line starts `[session] waits for the owner:` and says what, and stop.

**Work in a clone of your own:** `git clone https://github.com/fa1k3n/watchbill /var/tmp/wb-{n}` (with `-b <branch>` where the branch exists). Never work in the checkout this session starts in. A new branch is `issue-{n}-<words>`, from the current `origin/main`.

**The phases left**, each a fresh subagent (Agent tool, model opus), briefed from "The builder's brief" / "The reviewer's brief" with the files and functions to start from:
1. The tests, red, in one commit.
2. The code. A draft PR whose body starts `Closes #{n}.` and ends with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`. CI must be green.
3. The review: one `[review]` comment.
4. The answer: one `[answer]` comment.
5. The second look.
**The machine (the NUC):**
- **Heavy builds go through the build queue:** `wbq buildwait <label> sh -c '<command>'`. At most two run at once.
- **Caps:** `systemd-run --user --scope -p MemoryMax=4G -p MemorySwapMax=0`, `-j 4`. Containers use `--memory=4g --memory-swap=4g --network=none`.
- **Images:** `localhost/wb34-el9` and `localhost/wb34-fedora` have Rust and the crates. They need the setup CI does (see `.github/workflows/ci.yml`): `/etc/watchbill/organisation.yml` from `tests/machine/organisation.yml`, git's user name, email and safe directory. Run each full suite from a copy of the branch inside the container.
- **Formatting:** there is no rustfmt on the host. Before every push: `podman run --rm --network=none -v <clone>:/w:z -w /w localhost/wb-fmt rustfmt --edition 2021 <changed .rs files>`, then check the whole with `podman run --rm --network=none -v <clone>:/src:ro,z localhost/wb-fmt sh -c 'cp -r /src /w && cd /w && cargo fmt --check'`. CI's lint fails on any difference.
- **Rust:** if `cargo` finds no toolchain, use `PATH=/usr/bin:/bin RUSTC=/usr/bin/rustc`.
- **Output:** build output and TMPDIR go under `/var/tmp/wb-{n}-*`. Logs go to files; read back summaries.
- **Never** `pkill -f`. Never stop what you did not start. Never work in the checkout this session starts in.
- **Subagents:** model opus, never fable. One at a time.
- **Comment files:** each comment is posted from a file whose name holds the issue's number and the phase, and after posting you check that exactly one such comment landed.

**Then, if nothing blocks after the second look:**
- the branch holds the latest `main` (merge `origin/main` in; the full suites again at that head, both containers, one after the other);
- `gh pr view <n> --json mergeable` says MERGEABLE (wait out UNKNOWN);
- every check is green (any red check means not ready: keep it a draft and say what it waits for);
- `gh pr ready <n> && GH_TOKEN=$(gh auth token --user fa1k3n-bot) gh pr review <n> -R fa1k3n/watchbill --approve --body-file /var/tmp/wb-{n}-ready.md`. The text's first line is `[ready] PR #<pr> (#{n}) holds at <sha>.`, then what was run, and what is left. No separate comment.

Where the second look still finds something that blocks: the PR stays a draft, one `[blocked]` comment, and you stop.

Never merge. When done, write a short report to `/var/tmp/wb-{n}-report.md`. `wbq watch` closes the window within a few minutes, once the last step is on GitHub or the report is written.
