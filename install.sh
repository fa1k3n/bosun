#!/bin/sh
# Install bosun for this user: the command, its completion, the brief, the watcher's timer and the dashboard.
# The timer and the dashboard's service are installed but not started; start them with:
#   systemctl --user enable --now bosun-watch.timer bosun-web.service
# A dashboard that runs is restarted, so it serves what was just installed.
#
# The command was called wbq before (#128). An install of wbq is moved once: its config (~/.config/wbq, its WBQ_ names
# made BOSUN_), its state (/var/tmp/wbq: the queues' sockets, the watcher's files, the logs), its units (stopped and
# removed, and the bosun ones enabled or started where the old ones were) and its command, completion and page
# (removed). While a job runs or waits in an old queue, or the First Mate is on, nothing is changed: their commands and
# files are under the old names. The new root is BOSUN_ROOT, as bosun's; the old, BOSUN_OLD_ROOT (/var/tmp/wbq), for the tests.
set -eu
cd "$(dirname "$0")"
v=$(git describe --tags --always --dirty 2>/dev/null || echo unknown)
NEW_ROOT=${BOSUN_ROOT:-/var/tmp/bosun}; OLD_ROOT=${BOSUN_OLD_ROOT:-/var/tmp/wbq}
OLD_CONFIG=$HOME/.config/wbq; NEW_CONFIG=$HOME/.config/bosun
UNITS=$HOME/.config/systemd/user

# ---- the move of wbq, once ----
if [ -d "$OLD_ROOT" ] && [ ! -e "$NEW_ROOT" ]; then
  # Only a socket that is there is asked: tsp starts a server where there is none.
  busy=""
  for qn in builds sessions plans; do
    sock=$OLD_ROOT/$qn.sock
    [ -S "$sock" ] || continue
    l=$(TS_SOCKET=$sock timeout 10 tsp -l) || {
      echo "install.sh: the old queue $sock did not answer within 10 seconds; nothing was changed" >&2; exit 1; }
    n=$(printf '%s\n' "$l" | awk 'NR > 1 && $1 ~ /^[0-9]+$/ && $2 ~ /^(queued|running|allocating)$/' | wc -l)
    [ "$n" -eq 0 ] || busy="$busy $qn ($n)"
  done
  if [ -n "$busy" ]; then
    echo "install.sh: jobs run or wait in the old queues of wbq:$busy; nothing was changed." >&2
    echo "install.sh: run it again when those queues are empty (wbq shows them)." >&2
    exit 1
  fi
  if [ -f "$OLD_ROOT/delegate.json" ] && grep -q '"on": *true' "$OLD_ROOT/delegate.json"; then
    echo "install.sh: the First Mate is on (wbq delegate); nothing was changed." >&2
    echo "install.sh: run it again after wbq delegate stop." >&2
    exit 1
  fi
fi

# The old units: stopped and disabled before the state moves, so that no pass of the watcher runs while it does.
replace=""
for u in wbq-watch.timer wbq-web.service wbq-watch.service; do
  [ -e "$UNITS/$u" ] || continue
  en=0; act=0
  if systemctl --user -q is-enabled "$u"; then en=1; fi
  if systemctl --user -q is-active "$u"; then act=1; fi
  if [ "$act" = 1 ]; then systemctl --user stop "$u"; fi
  if [ "$en" = 1 ]; then systemctl --user disable "$u"; fi
  rm -f "$UNITS/$u"
  if [ "$en" = 1 ] || [ "$act" = 1 ]; then replace="$replace $u:$en:$act"; else echo "removed $u"; fi
done

if [ -d "$OLD_CONFIG" ]; then
  if [ -e "$NEW_CONFIG" ]; then
    echo "left $OLD_CONFIG as it is: $NEW_CONFIG is there already"
  else
    mv "$OLD_CONFIG" "$NEW_CONFIG"
    for f in "$NEW_CONFIG"/*; do
      if [ -f "$f" ] && grep -q 'WBQ_' "$f"; then sed -i 's/WBQ_/BOSUN_/g' "$f"; fi
    done
    echo "moved $OLD_CONFIG to $NEW_CONFIG"
  fi
fi
if [ -d "$OLD_ROOT" ]; then
  if [ -e "$NEW_ROOT" ]; then
    echo "left $OLD_ROOT as it is: $NEW_ROOT is there already"
  else
    mv "$OLD_ROOT" "$NEW_ROOT"
    echo "moved $OLD_ROOT to $NEW_ROOT"
  fi
fi
for f in "$HOME/.local/bin/wbq" "$HOME/.local/share/bash-completion/completions/wbq" "$HOME/.local/share/wbq"; do
  if [ -e "$f" ]; then rm -rf "$f"; echo "removed $f"; fi
done

# ---- the install ----
install -D -m 0755 bosun "$HOME/.local/bin/bosun"
sed -i "s/^VERSION=dev /VERSION=$v /" "$HOME/.local/bin/bosun"
install -D -m 0644 bosun.bash "$HOME/.local/share/bash-completion/completions/bosun"
[ -e "$NEW_CONFIG/enqueue.md" ] && ! cmp -s enqueue.md "$NEW_CONFIG/enqueue.md" &&
  cp "$NEW_CONFIG/enqueue.md" "$NEW_CONFIG/enqueue.md.$(date +%Y%m%d%H%M%S)"
install -D -m 0644 enqueue.md "$NEW_CONFIG/enqueue.md"

# ---- the trackers (#132), once ----
# Before trackers, the watcher's repository was BOSUN_REPO and the First Mate's were BOSUN_DELEGATE_REPOS, set in an env
# file of the config folder or not at all. Where there is no file of trackers, their values (else their defaults) become
# one: a tracker for BOSUN_REPO, labelled issue, that queues as before, and one for each other repository of the First
# Mate's, which it watches and which queues nothing until the owner turns it on (bosun tracker set). The two lines then
# leave the env files, each file kept first as it was in a dated copy.
SETTING='^[[:space:]]*(export[[:space:]]+)?BOSUN_(REPO|DELEGATE_REPOS)='
setting_of() { # $1 the name, $2 an env file: its last value there, without quotes
  sed -n "s/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}$1=//p" "$2" | tail -n 1 |
    sed "s/^[\"']//; s/[\"'][[:space:]]*\$//"
}
if [ ! -e "$NEW_CONFIG/trackers" ]; then
  repo=""; repos=""
  for f in "$NEW_CONFIG"/*.env; do
    [ -f "$f" ] || continue
    v=$(setting_of BOSUN_REPO "$f"); [ -z "$v" ] || repo=$v
    v=$(setting_of BOSUN_DELEGATE_REPOS "$f"); [ -z "$v" ] || repos=$v
  done
  BOSUN_CONFIG=$NEW_CONFIG python3 web/trackers.py migrate "${repo:-fa1k3n/watchbill}" \
    "${repos:-fa1k3n/watchbill fa1k3n/bosun fa1k3n/watchbill-vscode}"
  stamp=$(date +%Y%m%d%H%M%S)
  for f in "$NEW_CONFIG"/*.env; do
    if [ ! -f "$f" ] || ! grep -Eq "$SETTING" "$f"; then continue; fi
    cp -p "$f" "$f.$stamp"
    sed -i -E "/$SETTING/d" "$f"
    echo "moved BOSUN_REPO and BOSUN_DELEGATE_REPOS out of $f (kept as it was in $f.$stamp)"
  done
fi
install -D -m 0644 bosun-watch.service "$UNITS/bosun-watch.service"
install -D -m 0644 bosun-watch.timer "$UNITS/bosun-watch.timer"
for f in server.py eta.py resources.py kpi.py buildlog.py outside.py notify.py waits.py question.py delegate.py backends.py runs.py trackers.py github.py index.html app.js app.css icon-180.png icon-512.png manifest.webmanifest; do install -D -m 0644 "web/$f" "$HOME/.local/share/bosun/web/$f"; done
install -D -m 0644 bosun-web.service "$UNITS/bosun-web.service"
systemctl --user daemon-reload
if systemctl --user -q is-active bosun-web.service; then
  systemctl --user restart bosun-web.service && echo "restarted bosun-web"
fi
# The bosun units in place of the old ones that were enabled or running.
for r in $replace; do
  u=${r%%:*}; r=${r#*:}; en=${r%%:*}; act=${r#*:}; nu=bosun-${u#wbq-}; did=""
  if [ "$en" = 1 ]; then systemctl --user enable "$nu"; did="enabled"; fi
  if [ "$act" = 1 ]; then systemctl --user start "$nu"; did="${did:+$did, }started"; fi
  echo "replaced $u by $nu ($did)"
done
echo "installed bosun $v; try: bosun watch -n"
