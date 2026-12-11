# pkg-journal bash usage hook (zero-fork, writes to XDG_RUNTIME_DIR spool)
__pkg_journal_last_hist=""
__pkg_journal_hook() {
  local entry num cmd spool
  entry=$(builtin history 1 2>/dev/null) || return 0
  [[ -z $entry ]] && return 0
  entry="${entry#"${entry%%[![:space:]]*}"}"
  num="${entry%%[[:space:]]*}"
  [[ $num == "$__pkg_journal_last_hist" ]] && return 0
  __pkg_journal_last_hist="$num"
  cmd="${entry#"$num"}"
  cmd="${cmd#"${cmd%%[![:space:]]*}"}"
  [[ -z $cmd ]] && return 0
  spool="${XDG_RUNTIME_DIR:-/tmp}/pkg-journal.spool"
  printf '%s\t%s\n' "${EPOCHSECONDS:-$(date +%s)}" "$cmd" >> "$spool" 2>/dev/null || true
}
if [[ ";${PROMPT_COMMAND:-};" != *";__pkg_journal_hook;"* ]]; then
  if declare -p PROMPT_COMMAND 2>/dev/null | grep -q 'declare -a'; then
    PROMPT_COMMAND+=(__pkg_journal_hook)
  else
    PROMPT_COMMAND="__pkg_journal_hook${PROMPT_COMMAND:+;$PROMPT_COMMAND}"
  fi
fi
