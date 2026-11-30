#!/usr/bin/env bash
# Get the Gazebo demo ready for a take:
#   - delete the memory bundle and its vector index (unless --keep-memory),
#   - put the pallet in aisle A (or take it away with --no-pallet),
#   - teleport the robot to `receiving` and give AMCL that pose.
#
#   reset.sh                  # before Session 1: empty memory, pallet in aisle A
#   reset.sh --keep-memory    # before Session 2: memory kept, robot back at receiving
#   reset.sh --keep-memory --no-pallet   # staleness take: aisle A is clear again
#
# Stop the agent node first (Ctrl+C in its shell) and start it again afterwards: it
# caches the index and its session state in memory.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

keep_memory=false
pallet=add
for arg in "$@"; do
  case "$arg" in
    --keep-memory) keep_memory=true ;;
    --no-pallet) pallet=remove ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "unknown option $arg" >&2; exit 2 ;;
  esac
done

if pgrep -f "llm_memory_agent/agent_node" >/dev/null; then
  echo "warning: the agent node is running; restart it after this reset." >&2
fi

if ! $keep_memory; then
  echo "Deleting $LLM_MEMORY_BUNDLE and ${LLM_MEMORY_BUNDLE}.index"
  rm -rf -- "$LLM_MEMORY_BUNDLE" "${LLM_MEMORY_BUNDLE}.index"
fi

# Stop any goal still running, so Nav2 doesn't drive off after the teleport.
# An empty CancelGoal request (zero goal id and stamp) cancels every goal.
for action in navigate_to_pose navigate_through_poses; do
  timeout 5 ros2 service call "/$action/_action/cancel_goal" action_msgs/srv/CancelGoal "{}" \
    >/dev/null 2>&1 || true
done

"$DEMO_DIR/pallet.sh" "$pallet" || echo "warning: pallet $pallet failed" >&2

read -r qz qw < <(yaw_quat "$START_YAW")
gz_call set_pose gz.msgs.Pose \
  "name: \"$ROBOT_NAME\" position: {x: $START_X y: $START_Y z: 0.01} orientation: {z: $qz w: $qw}" \
  >/dev/null
sleep 1
ros2 topic pub --once -w 1 /initialpose geometry_msgs/msg/PoseWithCovarianceStamped \
  "{header: {frame_id: map}, pose: {pose: {position: {x: $START_X, y: $START_Y}, orientation: {z: $qz, w: $qw}}, covariance: [0.1,0,0,0,0,0, 0,0.1,0,0,0,0, 0,0,0,0,0,0, 0,0,0,0,0,0, 0,0,0,0,0,0, 0,0,0,0,0,0.05]}}" \
  >/dev/null
echo "Robot at receiving ($START_X, $START_Y). Memory: $($keep_memory && echo kept || echo wiped). Pallet: $pallet."
