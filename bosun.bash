# bash completion for bosun (the queues of the build server)
# shellcheck disable=SC2207 # completion words never hold spaces
_bosun_windows() { tmux list-windows -t watchbill -F '#{window_name}' 2>/dev/null; }
# Only a line that starts with a job's id and its state is a job: a command of several lines spans several.
_bosun_list() { TS_SOCKET=/var/tmp/bosun/$1.sock tsp -l 2>/dev/null |
  awk 'NR > 1 && $1 ~ /^[0-9]+$/ && $2 ~ /^(queued|running|finished|skipped|allocating)$/'; }
# The label is the [...] that opens the command column, right after the times column (a finished job has three fields
# before it, a running or queued one one); a command may hold [ ... ] of its own.
_bosun_label() { awk '{ n = $2 == "finished" ? 5 : 3; for (i = 0; i < n; i++) sub(/^[ \t]*[^ \t]+/, ""); sub(/^[ \t]*/, "")
  if (substr($0, 1, 1) == "[" && (k = index($0, "]")) > 0) print substr($0, 2, k - 2) }'; }
_bosun_jobs() {
  _bosun_list builds | awk '$2 != "finished" { print "b" $1 }'
  _bosun_list sessions | awk '$2 != "finished" { print "s" $1 }'
  _bosun_list plans | awk '$2 != "finished" { print "p" $1 }'
}
# What bosun stop takes: a planner job only while it is queued (#174).
_bosun_stoppable() { _bosun_jobs | grep -v '^p'; _bosun_list plans | awk '$2 == "queued" { print "p" $1 }'; }
_bosun_waiting() { for s in builds sessions plans; do _bosun_list "$s" | awk '$2 == "queued"' | _bosun_label; done; }
_bosun_labels() {
  for s in builds sessions plans; do
    _bosun_list "$s" | _bosun_label
  done
}
# The long-running jobs that run now (#143), as bosun stop takes them: l:<user>:<label>, from their units.
_bosun_long() { systemctl --user list-units --plain --no-legend 'bosun-long-*.service' 2>/dev/null |
  awk '{ u = $1; sub(/^bosun-long-/, "", u); sub(/\.service$/, "", u); print "l:" u }'; }
_bosun_trackers() { sed -n 's/^\([a-z0-9-]*\)\.[a-z_]*=.*/\1/p' "${BOSUN_CONFIG:-$HOME/.config/bosun}/trackers" 2>/dev/null | awk '!s[$0]++'; }
_bosun_backends() { sed -n 's/^\([a-z0-9-]*\)\.[a-z_]*=.*/\1/p' "${BOSUN_CONFIG:-$HOME/.config/bosun}/backends" 2>/dev/null | sort -u; }
_bosun() {
  local cur=${COMP_WORDS[COMP_CWORD]} first=${COMP_WORDS[1]:-}
  local filters="builds sessions plans running queued done -v -f"
  if [ "$COMP_CWORD" -eq 1 ]; then
    COMPREPLY=($(compgen -W "show out stop attach clear move enqueue plan role watch web statusline build --version buildwait session run queue backend tracker help $filters" -- "$cur")); return
  fi
  case $first in
    move) if [ "$COMP_CWORD" -eq 3 ]; then COMPREPLY=($(compgen -W "before after" -- "$cur"))
          else COMPREPLY=($(compgen -W "$(_bosun_waiting)" -- "$cur")); fi ;;
    attach) COMPREPLY=($(compgen -W "-r $(_bosun_windows)" -- "$cur")) ;;
    out) COMPREPLY=($(compgen -W "-f $(_bosun_jobs)" -- "$cur")) ;;
    stop) [ "$COMP_CWORD" -eq 2 ] && COMPREPLY=($(compgen -W "$(_bosun_stoppable) $(_bosun_long)" -- "$cur")) ;;
    session|run) case ${COMP_WORDS[COMP_CWORD-1]} in
           --on) COMPREPLY=($(compgen -W "$(_bosun_backends)" -- "$cur")) ;;
           --needs|--label) ;;
           *) local i; for ((i = 2; i < COMP_CWORD; i++)); do [ "${COMP_WORDS[i]}" = -- ] && { COMPREPLY=($(compgen -c -- "$cur")); return; }; done
              if [ "$first" = run ]; then COMPREPLY=($(compgen -W "--on --needs --detach --label --pin --restart --" -- "$cur"))
              else COMPREPLY=($(compgen -W "--on --needs --" -- "$cur")); fi ;;
         esac ;;
    queue) COMPREPLY=($(compgen -W "--mine --format json" -- "$cur")) ;;
    role) [ "$COMP_CWORD" -eq 2 ] && COMPREPLY=($(compgen -W "-n coder reviewer fixer" -- "$cur"))
          [ "$COMP_CWORD" -eq 3 ] && [ "${COMP_WORDS[2]}" = -n ] && COMPREPLY=($(compgen -W "coder reviewer fixer" -- "$cur")) ;;
    build|buildwait) case ${COMP_WORDS[COMP_CWORD-1]} in
               --on) COMPREPLY=($(compgen -W "$(_bosun_backends)" -- "$cur")) ;;
               --needs) ;;
               *) [ "$COMP_CWORD" -eq 2 ] && COMPREPLY=($(compgen -W "--on --needs" -- "$cur")) ;;
             esac ;;
    backend) if [ "$COMP_CWORD" -eq 2 ]; then COMPREPLY=($(compgen -W "add set drain check remove" -- "$cur"))
             elif [ "$COMP_CWORD" -eq 3 ] && [ "${COMP_WORDS[2]}" != add ]; then COMPREPLY=($(compgen -W "$(_bosun_backends)" -- "$cur"))
             elif [ "$COMP_CWORD" -ge 4 ] && [ "${COMP_WORDS[2]}" = set ]; then
               COMPREPLY=($(compgen -W "sessions= builds= build_memory_gb= available=always available=reachable has= checkouts= host= drain=0 drain=1" -- "$cur")); compopt -o nospace 2>/dev/null
             fi ;;
    tracker) if [ "$COMP_CWORD" -eq 2 ]; then COMPREPLY=($(compgen -W "add set remove" -- "$cur"))
             elif [ "$COMP_CWORD" -eq 3 ] && [ "${COMP_WORDS[2]}" != add ]; then COMPREPLY=($(compgen -W "$(_bosun_trackers)" -- "$cur"))
             elif [ "$COMP_CWORD" -ge 4 ] && [ "${COMP_WORDS[2]}" = set ]; then
               COMPREPLY=($(compgen -W "kind=github tracker= builds_in= bot= issues=on issues=off reviews=on reviews=off brief= needs= label= command=" -- "$cur")); compopt -o nospace 2>/dev/null
             fi ;;
    enqueue|watch|plan) [ "$COMP_CWORD" -eq 2 ] && COMPREPLY=($(compgen -W "-n" -- "$cur")) ;;
    clear|help|web|statusline) ;;
    *) COMPREPLY=($(compgen -W "$filters $(_bosun_labels)" -- "$cur")) ;;
  esac
}
complete -F _bosun bosun
