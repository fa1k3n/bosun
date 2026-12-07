#!/bin/sh
# Install wbq for this user: the command, its completion, the brief and the watcher's timer.
# The timer is installed but not started; start it with: systemctl --user enable --now wbq-watch.timer
set -eu
cd "$(dirname "$0")"
v=$(git describe --tags --always --dirty 2>/dev/null || echo unknown)
install -D -m 0755 wbq "$HOME/.local/bin/wbq"
sed -i "s/^VERSION=dev /VERSION=$v /" "$HOME/.local/bin/wbq"
install -D -m 0644 wbq.bash "$HOME/.local/share/bash-completion/completions/wbq"
[ -e "$HOME/.config/wbq/enqueue.md" ] && ! cmp -s enqueue.md "$HOME/.config/wbq/enqueue.md" &&
  cp "$HOME/.config/wbq/enqueue.md" "$HOME/.config/wbq/enqueue.md.$(date +%Y%m%d%H%M%S)"
install -D -m 0644 enqueue.md "$HOME/.config/wbq/enqueue.md"
install -D -m 0644 wbq-watch.service "$HOME/.config/systemd/user/wbq-watch.service"
install -D -m 0644 wbq-watch.timer "$HOME/.config/systemd/user/wbq-watch.timer"
systemctl --user daemon-reload
echo "installed wbq $v; try: wbq watch -n"
