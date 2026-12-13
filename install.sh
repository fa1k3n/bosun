#!/bin/sh
# Install wbq for this user: the command, its completion, the brief, the watcher's timer and the dashboard.
# The timer and the dashboard's service are installed but not started; start them with:
#   systemctl --user enable --now wbq-watch.timer wbq-web.service
# A dashboard that runs is restarted, so it serves what was just installed.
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
for f in server.py eta.py resources.py kpi.py buildlog.py outside.py notify.py waits.py question.py delegate.py backends.py index.html app.js app.css icon-180.png icon-512.png manifest.webmanifest; do install -D -m 0644 "web/$f" "$HOME/.local/share/wbq/web/$f"; done
install -D -m 0644 wbq-web.service "$HOME/.config/systemd/user/wbq-web.service"
systemctl --user daemon-reload
if systemctl --user -q is-active wbq-web.service; then
  systemctl --user restart wbq-web.service && echo "restarted wbq-web"
fi
echo "installed wbq $v; try: wbq watch -n"
