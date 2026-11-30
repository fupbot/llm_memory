#!/usr/bin/env bash
# Send the agent a natural-language command and print its response when it's done.
#   cmd.sh "Take this to dock 3."
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[[ $# -ge 1 ]] || { echo "usage: $0 \"<command>\"" >&2; exit 2; }

out="$(mktemp)"
trap 'rm -f "$out"' EXIT
# Listen first, so a fast response isn't missed.
ros2 topic echo --once --field data "$AGENT_NS/response" std_msgs/msg/String >"$out" &
listener=$!
sleep 1
msg="$(python3 -c 'import json,sys; print(json.dumps({"data": sys.argv[1]}))' "$*")"
ros2 topic pub --once -w 1 "$AGENT_NS/command" std_msgs/msg/String "$msg" >/dev/null
echo ">> $*"
echo "   (waiting for the agent...)"
wait "$listener"
grep -v '^---$' "$out" | python3 -c '
import json, sys
raw = sys.stdin.read().strip()
try:
    print(json.dumps(json.loads(raw), indent=2))
except ValueError:
    print(raw)'
