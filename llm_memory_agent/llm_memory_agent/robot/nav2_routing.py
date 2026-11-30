"""Pure-Python half of the Nav2 adapter: config, door-aware routing and blocked-door
detection. Kept free of ROS imports so it runs (and is tested) without a ROS install;
robot/nav2.py wires it to the Nav2 action clients.

Doors (or aisles, gates, ...) are tags on graph edges, as in the built-in simulator:
`connections: [[a, b, door], ...]`. Nav2 plans on a metric map and knows nothing about
them, so the adapter:

1. Routes on the topological graph itself, skipping doors the agent asked to avoid
   plus doors found blocked earlier this session, and sends the route's nodes to Nav2
   as `NavigateThroughPoses` waypoints. That forces Nav2 down the chosen aisle.
2. Watches Nav2's feedback to notice a blocked door. An obstacle that isn't on the
   static map (a pallet left in an aisle) only appears in the costmap once the robot's
   LiDAR sees it, usually from inside the aisle. Nav2 then replans, and because the
   remaining waypoint is on the far side of the obstacle the new plan is a long
   detour. That jump in `distance_remaining`, relative to what's left on the graph,
   is the signal. Repeated recoveries or an abort near the door count too.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..world import World


@dataclass
class NamedPose:
    name: str
    x: float
    y: float
    yaw: float = 0.0
    description: str = ""


@dataclass
class DoorCheckpoint:
    """A circle around a door/aisle. Blockage is only attributed to a door while the
    robot is inside its circle, so a detour planned for some other reason elsewhere
    on the route isn't blamed on the door."""
    name: str
    x: float
    y: float
    radius: float

    def contains(self, xy: tuple[float, float]) -> bool:
        return math.dist((self.x, self.y), xy) <= self.radius


@dataclass
class Nav2RobotConfig:
    environment_resource: str
    locations: dict[str, NamedPose]
    objects: dict[str, tuple[float, float]] = field(default_factory=dict)
    connections: list[list[str]] = field(default_factory=list)
    doors: dict[str, DoorCheckpoint] = field(default_factory=dict)
    frame_id: str = "map"
    navigate_action: str = "navigate_to_pose"
    through_action: str = "navigate_through_poses"
    pose_topic: str = "amcl_pose"
    arrival_tolerance: float = 0.6
    perception_radius: float = 1.2
    nav_timeout_s: float = 180.0
    server_timeout_s: float = 30.0
    # Blocked-door detection (see BlockageMonitor).
    detour_factor: float = 1.6
    detour_slack_m: float = 1.0
    detour_confirm_samples: int = 5
    max_recoveries: int = 2

    @classmethod
    def from_dict(cls, d: dict) -> "Nav2RobotConfig":
        locations = {n: NamedPose(n, float(v["x"]), float(v["y"]), float(v.get("yaw", 0.0)),
                                  v.get("description", ""))
                     for n, v in d["locations"].items()}
        objects = {n: (float(v["x"]), float(v["y"])) for n, v in (d.get("objects") or {}).items()}
        doors = {n: DoorCheckpoint(n, float(v["x"]), float(v["y"]), float(v.get("radius", 1.5)))
                 for n, v in (d.get("doors") or {}).items()}
        known = set(cls.__dataclass_fields__) - {"locations", "objects", "doors"}
        rest = {k: v for k, v in d.items() if k in known}
        cfg = cls(locations=locations, objects=objects, doors=doors, **rest)
        cfg.validate()
        return cfg

    @classmethod
    def from_yaml(cls, path: str | Path) -> "Nav2RobotConfig":
        return cls.from_dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")))

    def validate(self) -> None:
        for c in self.connections:
            if len(c) not in (2, 3):
                raise ValueError(f"connection {c!r} must be [a, b] or [a, b, door]")
            for end in c[:2]:
                if end not in self.locations:
                    raise ValueError(f"connection references unknown location {end!r}")
        edge_doors = {c[2] for c in self.connections if len(c) == 3}
        unknown = set(self.doors) - edge_doors
        if unknown:
            raise ValueError(f"doors {sorted(unknown)} aren't on any connection")

    @property
    def door_names(self) -> set[str]:
        return {c[2] for c in self.connections if len(c) == 3}

    def graph(self) -> World:
        """The connections as a World, to reuse its Dijkstra and door lookup."""
        return World.from_dict({
            "name": "nav2",
            "resource": self.environment_resource,
            "start": next(iter(self.locations)),
            "locations": {n: {"x": p.x, "y": p.y} for n, p in self.locations.items()},
            "connections": self.connections,
        })


@dataclass
class Route:
    nodes: list[str]      # graph nodes from the start node to the goal
    waypoints: list[str]  # nodes sent to Nav2, in order (the start node is usually dropped)

    def edges(self) -> list[tuple[str, str]]:
        return list(zip(self.nodes, self.nodes[1:]))


class RoutePlanner:
    def __init__(self, cfg: Nav2RobotConfig):
        self.cfg = cfg
        self.graph = cfg.graph()

    def nearest(self, xy: tuple[float, float]) -> str:
        return min(self.cfg.locations.values(), key=lambda p: math.dist((p.x, p.y), xy)).name

    def plan(self, xy: tuple[float, float] | None, target: str, via: list[str],
             excluded: set[str], *, start: str | None = None) -> Route | str:
        """Route from the robot's position through `via` to `target`, never crossing
        an excluded door. Returns a Route, or an error message.

        `start` forces the start node, and keeps it as the first waypoint so the robot
        actually drives there first (used to back out of an aisle found blocked: the
        nearest node may be the far end, on the wrong side of the obstacle)."""
        if start is None and xy is None:
            return "No pose estimate yet, so the route can't be planned. Is localization running?"
        first = start or self.nearest(xy)
        nodes = [first]
        for goal in [*via, target]:
            leg = self.graph.shortest_path(nodes[-1], goal, excluded_doors=excluded)
            if leg is None:
                return (f"No route from {nodes[-1]} to {goal} avoiding doors "
                        f"{sorted(excluded) or '[]'}.")
            nodes += leg[1:]
        waypoints = nodes if start else nodes[1:]
        if not waypoints:  # already at the target
            waypoints = [target]
        return Route(nodes, waypoints)

    def door_between(self, a: str, b: str) -> str | None:
        return self.graph.door_between(a, b)

    def remaining_length(self, xy: tuple[float, float], route: Route, poses_remaining: int) -> float:
        """Graph length still to drive: straight to the next waypoint, then along the
        route. This is what Nav2's distance_remaining should roughly match when the
        way is clear."""
        rest = route.waypoints[-poses_remaining:]
        loc = self.cfg.locations
        total = math.dist(xy, (loc[rest[0]].x, loc[rest[0]].y))
        for a, b in zip(rest, rest[1:]):
            total += self.graph.distance(a, b)
        return total

    def current_edge(self, route: Route, poses_remaining: int) -> tuple[str, str] | None:
        """The graph edge being driven: from the last waypoint reached (or the start
        node) to the next one."""
        idx = len(route.waypoints) - poses_remaining  # index of the next waypoint
        if idx < 0 or idx >= len(route.waypoints):
            return None
        # waypoints is nodes, or nodes without its first element.
        k = idx + len(route.nodes) - len(route.waypoints)
        return (route.nodes[k - 1], route.nodes[k]) if k > 0 else None


@dataclass
class Blockage:
    door: str
    edge: tuple[str, str]
    reason: str


class BlockageMonitor:
    """Fed Nav2 feedback samples during one goal; says when a door on the route looks
    blocked. Rules, all requiring the robot to be on an edge tagged with that door
    (and inside the door's checkpoint, if one is configured):

    - detour: distance_remaining > detour_factor x remaining graph length +
      detour_slack_m, for detour_confirm_samples consecutive samples (one sample can
      be a planner glitch);
    - recoveries: number_of_recoveries >= max_recoveries;
    - abort: the goal aborted (see `on_abort`).
    """

    def __init__(self, planner: RoutePlanner, route: Route):
        self.planner = planner
        self.route = route
        self.cfg = planner.cfg
        self._streak = 0
        self.last_door: tuple[str, tuple[str, str]] | None = None  # last door edge we were on

    def _door_here(self, xy, poses_remaining) -> tuple[str, tuple[str, str]] | None:
        edge = self.planner.current_edge(self.route, poses_remaining)
        if edge is None:
            return None
        door = self.planner.door_between(*edge)
        if not door:
            return None
        cp = self.cfg.doors.get(door)
        if cp is not None and not cp.contains(xy):
            return None
        return door, edge

    def update(self, xy: tuple[float, float], distance_remaining: float,
               recoveries: int, poses_remaining: int | None = None) -> Blockage | None:
        if poses_remaining is None or poses_remaining <= 0:  # NavigateToPose: one pose
            poses_remaining = 1
        poses_remaining = min(poses_remaining, len(self.route.waypoints))
        here = self._door_here(xy, poses_remaining)
        if here is None:
            self._streak = 0
            return None
        self.last_door = here
        door, edge = here
        if recoveries >= self.cfg.max_recoveries:
            return Blockage(door, edge, f"{recoveries} recoveries")
        expected = self.planner.remaining_length(xy, self.route, poses_remaining)
        # distance_remaining is 0 before the first plan exists; ignore that.
        limit = self.cfg.detour_factor * expected + self.cfg.detour_slack_m
        if distance_remaining > 0 and distance_remaining > limit:
            self._streak += 1
            if self._streak >= self.cfg.detour_confirm_samples:
                return Blockage(door, edge,
                                f"replanned a {distance_remaining:.1f} m detour where "
                                f"{expected:.1f} m remained")
        else:
            self._streak = 0
        return None

    def on_abort(self, xy: tuple[float, float] | None,
                 poses_remaining: int | None) -> Blockage | None:
        """Nav2 gave up. Blame a door if we were on (or last on) a door edge."""
        here = None
        if xy is not None:
            here = self._door_here(xy, max(1, min(poses_remaining or 1, len(self.route.waypoints))))
        here = here or self.last_door
        if here is None:
            return None
        return Blockage(here[0], here[1], "Nav2 aborted the goal")


def blocked_message(door: str, edge: tuple[str, str], here: str | None, reason: str) -> str:
    """Same wording as SimRobot, so memory and the agent see the same kind of event."""
    return (f"Navigation aborted: door {door!r} between {edge[0]} and {edge[1]} is closed "
            f"(path blocked: {reason}). Robot stopped at {here or 'an unnamed spot'}.")
