"""Gazebo + Nav2 TurtleBot3 simulation plus the llm_memory_agent node.

    ros2 launch llm_memory_agent agent_sim.launch.py            # warehouse, headless Gazebo
    ros2 launch llm_memory_agent agent_sim.launch.py headless:=False
    ros2 launch llm_memory_agent agent_sim.launch.py world:=sandbox   # Nav2's TB3 sandbox
    ros2 launch llm_memory_agent agent_sim.launch.py start_sim:=False \\
        robot_config:=/path/to/warehouse_isaac.yaml                   # sim already up (Isaac)

For the demo, run the simulation and the agent in separate shells, so the agent can
be restarted (a new session, memory only from the bundle) without restarting Gazebo:

    ros2 launch llm_memory_agent agent_sim.launch.py start_agent:=False headless:=False
    ros2 launch llm_memory_agent agent_sim.launch.py start_sim:=False

    ros2 launch llm_memory_agent agent_sim.launch.py provider:=ollama model:=qwen3:8b

world:=warehouse (default) is the two-aisle warehouse in worlds/ (Gazebo Harmonic, so
Jazzy or newer); world:=sandbox is nav2_bringup's own TurtleBot3 world (any distro).
Each world comes with its map, spawn pose and robot_config; world:=<path to .sdf or
.sdf.xacro> with map:=<path to map yaml> uses your own (set robot_config:= too).
After Nav2 starts, AMCL is given the spawn pose as its initial pose.

provider:=anthropic (default) needs ANTHROPIC_API_KEY in the environment;
provider:=openai needs OPENAI_API_KEY; provider:=ollama needs a running Ollama
(base_url:=..., else OLLAMA_HOST, else localhost:11434). Empty model:= uses the
provider's default.
"""
import math
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    ExecuteProcess,
    IncludeLaunchDescription,
    OpaqueFunction,
    TimerAction,
)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

PKG = "llm_memory_agent"

# Spawn pose (x, y, yaw) of each built-in world; it also seeds AMCL.
WORLDS = {
    "warehouse": {"world": ("worlds", "warehouse_aisles.sdf.xacro"),
                  "map": ("maps", "warehouse_aisles.yaml"),
                  "config": "warehouse_gz.yaml", "pose": (-1.35, -6.3, math.pi / 2)},
    "sandbox": {"world": None, "map": None,  # nav2_bringup's defaults
                "config": "tb3_sandbox.yaml", "pose": (-2.0, -0.5, 0.0)},
}


def _initial_pose_cmd(x: float, y: float, yaw: float) -> list[str]:
    cov = [0.0] * 36
    cov[0] = cov[7] = 0.25
    cov[35] = 0.07
    msg = ("{header: {frame_id: map}, pose: {pose: {position: {x: %.3f, y: %.3f}, "
           "orientation: {z: %.4f, w: %.4f}}, covariance: %s}}"
           % (x, y, math.sin(yaw / 2), math.cos(yaw / 2), cov))
    # -w 1: wait for AMCL to subscribe. Sent 3 times in case AMCL drops the first
    # while it's still waiting for the map.
    return ["ros2", "topic", "pub", "-w", "1", "--times", "3", "-r", "0.5",
            "/initialpose", "geometry_msgs/msg/PoseWithCovarianceStamped", msg]


def _setup(context):
    lc = lambda n: LaunchConfiguration(n).perform(context)  # noqa: E731
    share = get_package_share_directory(PKG)
    world_arg = lc("world")
    preset = WORLDS.get(world_arg)
    if preset is None and not os.path.exists(world_arg):
        raise RuntimeError(f"world:={world_arg!r} is neither {list(WORLDS)} nor a file")
    if world_arg == "warehouse" and os.environ.get("ROS_DISTRO") == "humble":
        raise RuntimeError("world:=warehouse needs Gazebo Harmonic (Jazzy or newer). "
                           "On Humble use world:=sandbox.")

    robot_config = lc("robot_config") or os.path.join(
        share, "config", (preset or WORLDS["warehouse"])["config"])
    x, y, yaw = (preset or {}).get("pose", (0.0, 0.0, 0.0))
    if lc("x_pose"):
        x, y, yaw = float(lc("x_pose")), float(lc("y_pose") or 0), float(lc("yaw") or 0)

    actions = []
    if lc("start_sim").lower() == "true":
        sim_args = {"headless": lc("headless"),
                    "x_pose": str(x), "y_pose": str(y), "yaw": str(yaw)}
        if preset is None:
            sim_args["world"] = world_arg
        elif preset["world"]:
            sim_args["world"] = os.path.join(share, *preset["world"])
        map_path = lc("map") or (os.path.join(share, *preset["map"]) if preset and preset["map"] else "")
        if map_path:
            sim_args["map"] = map_path
        actions.append(IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(
                get_package_share_directory("nav2_bringup"), "launch", "tb3_simulation_launch.py")),
            launch_arguments=sim_args.items(),
        ))
        actions.append(TimerAction(period=float(lc("initial_pose_delay")), actions=[
            ExecuteProcess(cmd=_initial_pose_cmd(x, y, yaw), output="log")]))

    if lc("start_agent").lower() != "true":
        return actions
    actions.append(Node(
        package=PKG,
        executable="agent_node",
        name="llm_memory_agent",
        output="screen",
        parameters=[{
            "use_sim_time": True,
            "robot_config": robot_config,
            "bundle_root": lc("bundle_root"),
            "memory_enabled": lc("memory_enabled").lower() == "true",
            "provider": lc("provider"),
            "model": lc("model"),
            "base_url": lc("base_url"),
            "effort": lc("effort"),
        }],
    ))
    return actions


def generate_launch_description():
    args = [
        DeclareLaunchArgument("start_sim", default_value="True"),
        DeclareLaunchArgument("start_agent", default_value="True"),
        DeclareLaunchArgument("headless", default_value="True"),
        DeclareLaunchArgument("world", default_value="warehouse",
                              description="warehouse | sandbox | path to an .sdf(.xacro)"),
        DeclareLaunchArgument("map", default_value="",
                              description="Nav2 map yaml; empty = the world's own"),
        DeclareLaunchArgument("x_pose", default_value="",
                              description="Spawn/initial pose; empty = the world's own"),
        DeclareLaunchArgument("y_pose", default_value=""),
        DeclareLaunchArgument("yaw", default_value=""),
        DeclareLaunchArgument("initial_pose_delay", default_value="10.0",
                              description="Seconds before sending AMCL the initial pose"),
        DeclareLaunchArgument("robot_config", default_value="",
                              description="Named-locations YAML; empty = the world's own"),
        DeclareLaunchArgument("bundle_root", default_value="~/llm_memory_bundle"),
        DeclareLaunchArgument("memory_enabled", default_value="True"),
        DeclareLaunchArgument("provider", default_value="anthropic"),
        DeclareLaunchArgument("model", default_value=""),
        DeclareLaunchArgument("base_url", default_value=""),
        DeclareLaunchArgument("effort", default_value="medium"),
    ]
    return LaunchDescription([*args, OpaqueFunction(function=_setup)])
