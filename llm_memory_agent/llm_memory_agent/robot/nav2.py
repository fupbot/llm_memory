"""Nav2Robot: RobotInterface over ROS 2 Nav2, for Gazebo, Isaac Sim or real hardware.

- navigate_to -> a route on the config's topological graph (`connections`), skipping
  doors in `avoid_doors` and doors found blocked this session, sent to Nav2 as
  `NavigateThroughPoses` waypoints (`NavigateToPose` for a single pose). A feedback
  monitor notices a blocked door (a long replanned detour, repeated recoveries, or an
  abort while driving through it), cancels the goal and reports `blocked_door`, like
  SimRobot. Routing and detection live in nav2_routing.py (no ROS imports, tested
  without ROS).
- state -> latest pose from the localization topic (/amcl_pose by default). The
  "location" is the nearest named location within `arrival_tolerance`.
- look -> SIMULATED perception: objects listed in the config with map positions are
  "seen" when within `perception_radius`. It stands in for an object detector, so
  the agent and memory pipeline can run end to end in a simulator. Replace it with a
  real detector topic for hardware.

Threading: blocking calls wait on futures with threading.Event, so the node must be
spun by an executor on another thread (see agent_node.py, which uses a
MultiThreadedExecutor). Calling these methods from inside a callback of a
single-threaded executor would deadlock.
"""
from __future__ import annotations

import math
import threading
import time

from action_msgs.msg import GoalStatus
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped
from nav2_msgs.action import NavigateThroughPoses, NavigateToPose
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile

from .base import NavResult, Observation, RobotInterface, RobotState
from .nav2_routing import (  # noqa: F401  (NamedPose, Nav2RobotConfig re-exported)
    Blockage,
    BlockageMonitor,
    DoorCheckpoint,
    NamedPose,
    Nav2RobotConfig,
    Route,
    RoutePlanner,
    blocked_message,
)


def _pose(frame: str, p: NamedPose, stamp) -> PoseStamped:
    msg = PoseStamped()
    msg.header.frame_id = frame
    msg.header.stamp = stamp
    msg.pose.position.x, msg.pose.position.y = p.x, p.y
    msg.pose.orientation.z = math.sin(p.yaw / 2.0)
    msg.pose.orientation.w = math.cos(p.yaw / 2.0)
    return msg


def _wait(future, timeout: float):
    done = threading.Event()
    future.add_done_callback(lambda _: done.set())
    if not done.wait(timeout):
        raise TimeoutError
    return future.result()




class Nav2Robot(RobotInterface):
    def __init__(self, node: Node, config: Nav2RobotConfig):
        self.node = node
        self.cfg = config
        self.planner = RoutePlanner(config)
        self._nav = ActionClient(node, NavigateToPose, config.navigate_action)
        self._through = ActionClient(node, NavigateThroughPoses, config.through_action)
        self._xy: tuple[float, float] | None = None
        self._last_xy: tuple[float, float] | None = None
        self._odometer = 0.0
        self.session_blocked_doors: set[str] = set()
        # (door, near-side node) of the last blockage, while the robot may still be
        # inside that aisle: the next route starts by backing out to the near side.
        self._stuck: tuple[str, str] | None = None
        qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)  # amcl latches
        node.create_subscription(PoseWithCovarianceStamped, config.pose_topic, self._on_pose, qos)

    @property
    def environment_resource(self) -> str:
        return self.cfg.environment_resource

    def reset_session(self) -> None:
        self.session_blocked_doors.clear()
        self._stuck = None

    def _on_pose(self, msg: PoseWithCovarianceStamped) -> None:
        xy = (msg.pose.pose.position.x, msg.pose.pose.position.y)
        if self._last_xy is not None:
            self._odometer += math.dist(xy, self._last_xy)
        self._last_xy = self._xy = xy

    def _nearest_location(self) -> str | None:
        if self._xy is None:
            return None
        best = min(self.cfg.locations.values(), key=lambda p: math.dist((p.x, p.y), self._xy))
        return best.name if math.dist((best.x, best.y), self._xy) <= self.cfg.arrival_tolerance else None

    def state(self) -> RobotState:
        x, y = self._xy or (math.nan, math.nan)
        return RobotState(self._nearest_location(), round(x, 2), round(y, 2), round(self._odometer, 2))

    def describe_map(self) -> str:
        lines = ["Locations (map frame, meters):"]
        for p in self.cfg.locations.values():
            lines.append(f"- {p.name} ({p.x:+.2f}, {p.y:+.2f}): {p.description}")
        if self.cfg.connections:
            lines.append("Connections (a <-> b [door]):")
            lines += [f"- {c[0]} <-> {c[1]}" + (f" [door: {c[2]}]" if len(c) > 2 else " [open passage]")
                      for c in self.cfg.connections]
        return "\n".join(lines)

    def look(self) -> Observation:
        here = self._nearest_location()
        if self._xy is None:
            return Observation(None, [], "No pose estimate yet.")
        seen = sorted(n for n, xy in self.cfg.objects.items()
                      if math.dist(xy, self._xy) <= self.cfg.perception_radius)
        desc = self.cfg.locations[here].description if here else "Between named locations."
        return Observation(here, seen, desc)

    # -- navigation ---------------------------------------------------------------

    def _start_node(self) -> str | None:
        """Force the route to start at the near side of a door found blocked, while
        the robot is still around it (it may be past the middle of the aisle, where
        the nearest node is the far end, behind the obstacle)."""
        if self._stuck is None or self._xy is None:
            return None
        door, near = self._stuck
        cp = self.cfg.doors.get(door)
        if cp is None:  # no checkpoint to tell where we are: back out once
            self._stuck = None
            return near
        if cp.contains(self._xy):
            return near
        self._stuck = None
        return None

    def _goal_poses(self, waypoints: list[str], stamp) -> list[PoseStamped]:
        """Each intermediate waypoint faces the next one, so the robot doesn't turn
        on the spot at each; the final pose keeps its configured yaw."""
        loc = self.cfg.locations
        poses = []
        for i, name in enumerate(waypoints):
            p = loc[name]
            if i + 1 < len(waypoints):
                q = loc[waypoints[i + 1]]
                p = NamedPose(p.name, p.x, p.y, math.atan2(q.y - p.y, q.x - p.x))
            poses.append(_pose(self.cfg.frame_id, p, stamp))
        return poses

    def navigate_to(self, location, *, via=None, avoid_doors=None) -> NavResult:
        names = [*(via or []), location]
        unknown = [n for n in names if n not in self.cfg.locations]
        if unknown:
            return NavResult(False, self._nearest_location(),
                             f"Unknown location(s) {unknown}. Known: {', '.join(self.cfg.locations)}.")
        avoid = set(avoid_doors or [])
        unknown_doors = avoid - self.cfg.door_names
        if unknown_doors:
            return NavResult(False, self._nearest_location(),
                             f"Unknown door(s) {sorted(unknown_doors)}. "
                             f"Known: {', '.join(sorted(self.cfg.door_names)) or 'none'}.")
        excluded = avoid | self.session_blocked_doors
        route = self.planner.plan(self._xy, location, list(via or []), excluded,
                                  start=self._start_node())
        if isinstance(route, str):
            here = self._nearest_location()
            return NavResult(False, here, f"{route} Robot stayed at {here or 'an unnamed spot'}.")
        self.node.get_logger().info(
            f"Route to {location} (excluding doors {sorted(excluded) or '[]'}): "
            f"{' -> '.join(route.nodes)}")
        return self._drive(route, location)

    def _drive(self, route: Route, location: str) -> NavResult:
        start_odo = self._odometer
        travelled = lambda: round(self._odometer - start_odo, 2)  # noqa: E731
        poses = self._goal_poses(route.waypoints, self.node.get_clock().now().to_msg())
        through = len(poses) > 1
        client = self._through if through else self._nav
        goal = NavigateThroughPoses.Goal() if through else NavigateToPose.Goal()
        if through:
            goal.poses = poses
        else:
            goal.pose = poses[0]

        monitor = BlockageMonitor(self.planner, route)
        wake = threading.Event()
        lock = threading.Lock()
        found: list[Blockage] = []
        last = {"xy": self._xy, "poses_remaining": len(route.waypoints)}

        def on_feedback(msg) -> None:
            fb = msg.feedback
            pos = fb.current_pose.pose.position
            xy = (pos.x, pos.y)
            remaining = getattr(fb, "number_of_poses_remaining", None)
            with lock:
                last["xy"] = xy
                if remaining:
                    last["poses_remaining"] = remaining
                if found:
                    return
                hit = monitor.update(xy, fb.distance_remaining, fb.number_of_recoveries, remaining)
                if hit:
                    found.append(hit)
                    wake.set()

        if not client.wait_for_server(timeout_sec=self.cfg.server_timeout_s):
            return NavResult(False, self._nearest_location(),
                             "Nav2 action server not available. Is Nav2 running?")
        try:
            handle = _wait(client.send_goal_async(goal, feedback_callback=on_feedback),
                           self.cfg.server_timeout_s)
        except TimeoutError:
            return NavResult(False, self._nearest_location(), "Nav2 didn't answer the goal request.")
        if not handle.accepted:
            return NavResult(False, self._nearest_location(), "Nav2 rejected the goal.")

        result_future = handle.get_result_async()
        result_future.add_done_callback(lambda _: wake.set())
        deadline = time.monotonic() + self.cfg.nav_timeout_s
        while not result_future.done() and not found:
            if not wake.wait(max(0.0, deadline - time.monotonic())):
                break
            wake.clear()

        if found or not result_future.done():  # blocked, or timed out: stop the robot
            try:
                _wait(handle.cancel_goal_async(), 10.0)
                _wait(result_future, 10.0)
            except TimeoutError:
                self.node.get_logger().warn("Nav2 didn't confirm the cancel in time.")

        here = self._nearest_location()
        if found:
            return self._blocked(found[0], here, route, travelled())
        if not result_future.done():
            return NavResult(False, here,
                             f"Navigation timed out after {self.cfg.nav_timeout_s:.0f}s. "
                             f"Robot is at {here or 'an unnamed spot'}.", [], travelled())

        wrapped = result_future.result()
        if wrapped.status == GoalStatus.STATUS_SUCCEEDED:
            self._stuck = None
            return NavResult(True, here or location, f"Arrived at {location}.",
                             route.waypoints, travelled())
        if wrapped.status == GoalStatus.STATUS_ABORTED:
            with lock:
                hit = monitor.on_abort(last["xy"], last["poses_remaining"])
            if hit:
                return self._blocked(hit, here, route, travelled())
        # error_code/error_msg exist on Jazzy+ results; Humble's result is empty.
        code = getattr(wrapped.result, "error_code", None)
        detail = getattr(wrapped.result, "error_msg", "") or ""
        status = {GoalStatus.STATUS_ABORTED: "aborted", GoalStatus.STATUS_CANCELED: "canceled"}.get(
            wrapped.status, f"status {wrapped.status}")
        msg = f"Navigation {status}" + (f" (error {code}: {detail})" if code else "")
        msg += f". Robot is at {here or 'an unnamed spot'}."
        return NavResult(False, here, msg, [], travelled())

    def _blocked(self, hit: Blockage, here: str | None, route: Route, distance: float) -> NavResult:
        self.session_blocked_doors.add(hit.door)
        self._stuck = (hit.door, hit.edge[0])
        self.node.get_logger().warn(f"Door {hit.door} looks blocked: {hit.reason}.")
        # Path: the waypoints passed before the blocked edge.
        passed = route.nodes[1:route.nodes.index(hit.edge[1])] if hit.edge[1] in route.nodes else []
        return NavResult(False, here, blocked_message(hit.door, hit.edge, here, hit.reason),
                         passed, distance, blocked_door=hit.door)
