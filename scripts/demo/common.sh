# Shared settings for the demo scripts. Source it; don't run it.
# Override any of these in the environment.
: "${LLM_MEMORY_BUNDLE:=$HOME/llm_memory_bundle}"
: "${GZ_WORLD:=warehouse_aisles}"
: "${ROBOT_NAME:=turtlebot3_waffle}"   # nav2_bringup's tb3_simulation_launch.py default
: "${AGENT_NS:=/llm_memory_agent}"
# Pallet position: middle of aisle A (see gen_warehouse.py, PALLET).
: "${PALLET_X:=-1.35}"
: "${PALLET_Y:=1.0}"
# Where the robot starts every take: `receiving` in config/warehouse_gz.yaml.
: "${START_X:=-1.35}"
: "${START_Y:=-6.3}"
: "${START_YAW:=1.5708}"

DEMO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$DEMO_DIR/../.." && pwd)"

pallet_sdf() {
  local installed
  installed="$(ros2 pkg prefix llm_memory_agent 2>/dev/null)/share/llm_memory_agent/worlds/pallet.sdf"
  if [[ -f "$installed" ]]; then echo "$installed"; else echo "$REPO_DIR/llm_memory_agent/worlds/pallet.sdf"; fi
}

gz_call() {  # gz_call <service suffix> <reqtype> <request>
  gz service -s "/world/$GZ_WORLD/$1" --reqtype "$2" --reptype gz.msgs.Boolean \
    --timeout 3000 --req "$3"
}

yaw_quat() {  # yaw_quat <yaw> -> "z w"
  python3 -c "import math,sys; y=float(sys.argv[1]); print(f'{math.sin(y/2):.4f} {math.cos(y/2):.4f}')" "$1"
}
