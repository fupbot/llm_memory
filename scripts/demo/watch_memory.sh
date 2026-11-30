#!/usr/bin/env bash
# Live view of the memory bundle for the video: newest files first, and the newest
# one printed in full. Ctrl+C to stop.
#   watch_memory.sh [interval_seconds]
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
interval="${1:-1}"

if command -v bat >/dev/null; then show=(bat --style=plain --color=always --language=markdown)
elif command -v batcat >/dev/null; then show=(batcat --style=plain --color=always --language=markdown)
else show=(cat); fi

render() {
  echo "Memory bundle: $LLM_MEMORY_BUNDLE"
  if [[ ! -d "$LLM_MEMORY_BUNDLE" ]]; then echo "(empty)"; return; fi
  local files
  files="$(find "$LLM_MEMORY_BUNDLE" -name '*.md' -printf '%T@ %TT %P\n' 2>/dev/null | sort -rn)"
  echo "$(echo "$files" | grep -c . ) files"
  echo "$files" | head -8 | cut -d' ' -f2- | cut -c1-8,20-
  local newest
  newest="$(echo "$files" | head -1 | cut -d' ' -f3-)"
  [[ -n "$newest" ]] || return
  echo
  echo "── $newest ──"
  "${show[@]}" "$LLM_MEMORY_BUNDLE/$newest"
}

tput civis 2>/dev/null; trap 'tput cnorm 2>/dev/null; exit' INT TERM
while true; do
  frame="$(render 2>&1)"
  tput clear 2>/dev/null || clear
  printf '%s\n' "$frame"
  sleep "$interval"
done
