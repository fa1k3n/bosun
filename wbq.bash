# bash completion for wbq (the queues of the build server)
# shellcheck disable=SC2207 # completion words never hold spaces
_wbq_windows() { tmux list-windows -t watchbill -F '#{window_name}' 2>/dev/null; }
# Only a line that starts with a job's id and its state is a job: a command of several lines spans several.
_wbq_list() { TS_SOCKET=/var/tmp/wbq/$1.sock tsp -l 2>/dev/null |
  awk 'NR > 1 && $1 ~ /^[0-9]+$/ && $2 ~ /^(queued|running|finished|skipped|allocating)$/'; }
# The label is the [...] that opens the command column, right after the times column (a finished job has three fields
# before it, a running or queued one one); a command may hold [ ... ] of its own.
_wbq_label() { awk '{ n = $2 == "finished" ? 5 : 3; for (i = 0; i < n; i++) sub(/^[ \t]*[^ \t]+/, ""); sub(/^[ \t]*/, "")
  if (substr($0, 1, 1) == "[" && (k = index($0, "]")) > 0) print substr($0, 2, k - 2) }'; }
_wbq_jobs() {
  _wbq_list builds | awk '$2 != "finished" { print "b" $1 }'
  _wbq_list sessions | awk '$2 != "finished" { print "s" $1 }'
  _wbq_list plans | awk '$2 != "finished" { print "p" $1 }'
}
_wbq_waiting() { for s in builds sessions plans; do _wbq_list "$s" | awk '$2 == "queued"' | _wbq_label; done; }
_wbq_labels() {
  for s in builds sessions plans; do
    _wbq_list "$s" | _wbq_label
  done
}
_wbq() {
  local cur=${COMP_WORDS[COMP_CWORD]} first=${COMP_WORDS[1]:-}
  local filters="builds sessions plans running queued done -v -f"
  if [ "$COMP_CWORD" -eq 1 ]; then
    COMPREPLY=($(compgen -W "show out stop attach clear move enqueue plan delegate watch web statusline build --version buildwait session help $filters" -- "$cur")); return
  fi
  case $first in
    move) if [ "$COMP_CWORD" -eq 3 ]; then COMPREPLY=($(compgen -W "before after" -- "$cur"))
          else COMPREPLY=($(compgen -W "$(_wbq_waiting)" -- "$cur")); fi ;;
    attach) COMPREPLY=($(compgen -W "-r $(_wbq_windows)" -- "$cur")) ;;
    out) COMPREPLY=($(compgen -W "-f $(_wbq_jobs)" -- "$cur")) ;;
    stop) [ "$COMP_CWORD" -eq 2 ] && COMPREPLY=($(compgen -W "$(_wbq_jobs | grep -v '^p')" -- "$cur")) ;;
    delegate) [ "$COMP_CWORD" -eq 2 ] && COMPREPLY=($(compgen -W "start stop check" -- "$cur")) ;;
    session) [ "$COMP_CWORD" -eq 3 ] && COMPREPLY=($(compgen -f -- "$cur")) ;;
    enqueue|watch|plan) [ "$COMP_CWORD" -eq 2 ] && COMPREPLY=($(compgen -W "-n" -- "$cur")) ;;
    build|buildwait|clear|help|web|statusline) ;;
    *) COMPREPLY=($(compgen -W "$filters $(_wbq_labels)" -- "$cur")) ;;
  esac
}
complete -F _wbq wbq
