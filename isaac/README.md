# Isaac Sim

Runs the same agent and memory against Isaac Sim's warehouse with Nova Carter, using
NVIDIA's ROS 2 navigation sample. Only the robot config changes:
[`llm_memory_agent/config/warehouse_isaac.yaml`](../llm_memory_agent/config/warehouse_isaac.yaml).

Its poses are **placeholders**: measure them first (below).

## Setup (Windows Isaac Sim + WSL2 ROS 2 Jazzy)

1. Isaac Sim 5.x on Windows with the ROS 2 bridge extension enabled.
2. In WSL2 (Ubuntu 24.04, ROS 2 Jazzy): build NVIDIA's
   [IsaacSim-ros_workspaces](https://github.com/isaac-sim/IsaacSim-ros_workspaces)
   (`jazzy_ws`, for `carter_navigation`) and this repo.
3. DDS between them: `networkingMode=mirrored` in `%UserProfile%\.wslconfig`, the same
   `ROS_DOMAIN_ID` and FastDDS on both sides, and inbound UDP 7400-7700 allowed in the
   Windows firewall. Check: `ros2 topic list` in WSL shows `/clock`, `/scan`, `/tf`.

## Run

1. Isaac Sim: Robotics Examples > ROS2 > Navigation > Carter Navigation; press Play.
2. WSL: `ros2 launch carter_navigation carter_navigation.launch.py`
3. Measure the poses once: in RViz, use Publish Point on each location and both aisle
   circles (`ros2 topic echo /clicked_point`), and write them into
   `warehouse_isaac.yaml`. Rebuild (`colcon build`) or pass the source path.
4. Place the pallet: open `place_pallet.py` in Isaac's Script Editor, set `PALLET_XY`
   to the middle of aisle A, run. Run again to remove it.
5. Agent (WSL):
   ```bash
   ros2 launch llm_memory_agent agent_sim.launch.py start_sim:=False \
     robot_config:=$(ros2 pkg prefix llm_memory_agent)/share/llm_memory_agent/config/warehouse_isaac.yaml
   scripts/demo/cmd.sh "Take this to dock 3."
   ```
6. Between sessions: stop the agent, stop and replay the Isaac scene (robot back at the
   start; set the AMCL pose in RViz if needed), start the agent again. Use
   `LLM_MEMORY_BUNDLE` / `bundle_root:=` to keep Isaac memories separate from Gazebo's.

Check that `/clock` is published (the launch sets `use_sim_time`) and that
`/amcl_pose` exists (`pose_topic` in the config).
