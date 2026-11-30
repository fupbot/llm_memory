# "Blocked aisle learned" demo

A warehouse robot finds aisle A blocked by a pallet, writes that to memory, and in
the next session (a new agent process) plans around it from the start.

| script | what it does |
|---|---|
| `reset.sh` | before a take: wipe memory (unless `--keep-memory`), place the pallet (or `--no-pallet`), teleport the robot to `receiving` and re-seed AMCL |
| `pallet.sh add\|remove` | put the pallet in aisle A, or take it away |
| `cmd.sh "<text>"` | send the agent a command and print its JSON response |
| `watch_memory.sh` | live view of the bundle: newest files, the newest one in full |
| `gen_warehouse.py` | regenerate the world, pallet and map from one layout (only after editing it) |

All of them read `common.sh`; override its variables (`LLM_MEMORY_BUNDLE`,
`PALLET_X`, ...) in the environment.

## Gazebo (ROS 2 Jazzy)

```bash
colcon build && source install/setup.bash
# shell 1: Gazebo + Nav2 + RViz, left running for every take
ros2 launch llm_memory_agent agent_sim.launch.py start_agent:=False headless:=False
# shell 2: the memory pane
scripts/demo/watch_memory.sh
```

Session 1 (empty memory, pallet in aisle A):

```bash
scripts/demo/reset.sh
ros2 launch llm_memory_agent agent_sim.launch.py start_sim:=False   # shell 3: the agent
scripts/demo/cmd.sh "Take this to dock 3."                          # shell 4
```

Expected: route `receiving -> aisle_a_s -> aisle_a_n -> dock_3`; the robot sees the
pallet inside aisle A, Nav2 replans a detour, the agent logs `Door aisle_a looks
blocked`, gets `blocked_door`, retries via aisle B and reaches dock 3. A
`Navigation blocked at aisle_a` failure note appears in the memory pane.

Session 2 (new process, memory kept):

```bash
# Ctrl+C the agent in shell 3, then:
scripts/demo/reset.sh --keep-memory
ros2 launch llm_memory_agent agent_sim.launch.py start_sim:=False
scripts/demo/cmd.sh "Take this to dock 3."
```

Expected: `memories_injected` in the response includes the aisle A failure, the
agent calls `navigate_to(dock_3, avoid_doors=[aisle_a])` and the route goes straight
down aisle B. Shorter distance and time than session 1.

Optional staleness take: `reset.sh --keep-memory --no-pallet`, same command; the
agent still avoids aisle A (its memory is old), which you can point out.

## Isaac Sim

See [../../isaac/README.md](../../isaac/README.md). The flow is the same, with the
pallet toggled by `isaac/place_pallet.py` and the robot reset by restarting the
scene; only `robot_config:=.../warehouse_isaac.yaml` changes on the agent side.

## Tuning blockage detection

If the blockage isn't detected (Nav2 squeezes past, or detours without the agent
noticing) or is reported when the aisle is clear, adjust in the robot config:
`detour_factor` / `detour_slack_m` (how much longer than the graph route a replan
must be), `detour_confirm_samples` (feedback messages in a row), `max_recoveries`,
and each door's checkpoint `radius`. The agent's log line `Door ... looks blocked:
<reason>` says which rule fired.
