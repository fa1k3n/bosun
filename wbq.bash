# bash completion for wbq (the queues of the build server)
# shellcheck disable=SC2207 # completion words never hold spaces
_wbq_windows() { tmux list-windows -t watchbill -F '#{window_name}' 2>/dev/null; }
_wbq_jobs() {
  TS_SOCKET=/var/tmp/wbq/builds.sock tsp -l 2>/dev/null | awk 'NR > 1 && $2 != "finished" { print "b" $1 }'
  TS_SOCKET=/var/tmp/wbq/sessions.sock tsp -l 2>/dev/null | awk 'NR > 1 && $2 != "finished" { print "s" $1 }'
}
_wbq_labels() {
  for s in builds sessions; do
    TS_SOCKET=/var/tmp/wbq/$s.sock tsp -l 2>/dev/null | sed -n '2,$s/.*\[\([^]]*\)\].*/\1/p'
  done
}
_wbq() {
  local cur=${COMP_WORDS[COMP_CWORD]} first=${COMP_WORDS[1]:-}
  local filters="builds sessions running queued done -v -f"
  if [ "$COMP_CWORD" -eq 1 ]; then
    COMPREPLY=($(compgen -W "show out attach clear enqueue watch build buildwait session help $filters" -- "$cur")); return
  fi
  case $first in
    attach) COMPREPLY=($(compgen -W "-r $(_wbq_windows)" -- "$cur")) ;;
    out) COMPREPLY=($(compgen -W "-f $(_wbq_jobs)" -- "$cur")) ;;
    session) [ "$COMP_CWORD" -eq 3 ] && COMPREPLY=($(compgen -f -- "$cur")) ;;
    enqueue|watch) COMPREPLY=($(compgen -W "-n" -- "$cur")) ;;
    build|buildwait|clear|help) ;;
    *) COMPREPLY=($(compgen -W "$filters $(_wbq_labels)" -- "$cur")) ;;
  esac
}
complete -F _wbq wbq
