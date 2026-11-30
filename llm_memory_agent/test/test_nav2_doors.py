"""Door-aware routing and blocked-door detection for the Nav2 adapter. Only the
pure-Python half (robot/nav2_routing.py) is tested here, so no ROS is needed."""
from pathlib import Path

import pytest

from llm_memory_agent.robot.nav2_routing import (
    BlockageMonitor,
    Nav2RobotConfig,
    RoutePlanner,
    blocked_message,
)

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"


@pytest.fixture
def cfg():
    return Nav2RobotConfig.from_yaml(CONFIG_DIR / "warehouse_gz.yaml")


@pytest.fixture
def planner(cfg):
    return RoutePlanner(cfg)


RECEIVING = (-1.35, -6.3)


@pytest.mark.parametrize("name", sorted(p.name for p in CONFIG_DIR.glob("*.yaml")))
def test_shipped_configs_load(name):
    cfg = Nav2RobotConfig.from_yaml(CONFIG_DIR / name)
    RoutePlanner(cfg)  # the graph builds
    assert cfg.locations


def test_config_rejects_bad_doors_and_connections(cfg):
    base = {"environment_resource": "map://t",
            "locations": {"a": {"x": 0, "y": 0}, "b": {"x": 1, "y": 0}}}
    with pytest.raises(ValueError, match="unknown location"):
        Nav2RobotConfig.from_dict({**base, "connections": [["a", "c"]]})
    with pytest.raises(ValueError, match="aren't on any connection"):
        Nav2RobotConfig.from_dict({**base, "connections": [["a", "b"]],
                                   "doors": {"d": {"x": 0, "y": 0}}})
    assert cfg.door_names == {"aisle_a", "aisle_b"}
    assert cfg.detour_factor == 1.6 and cfg.doors["aisle_a"].radius == 4.2


def test_route_takes_the_direct_aisle_then_avoids_it(planner):
    route = planner.plan(RECEIVING, "dock_3", [], set())
    assert route.nodes == ["receiving", "aisle_a_s", "aisle_a_n", "dock_3"]
    assert route.waypoints == ["aisle_a_s", "aisle_a_n", "dock_3"]  # start node dropped

    route = planner.plan(RECEIVING, "dock_3", [], {"aisle_a"})
    assert route.nodes == ["receiving", "aisle_b_s", "aisle_b_n", "dock_3"]

    assert "No route" in planner.plan(RECEIVING, "dock_3", [], {"aisle_a", "aisle_b"})


def test_route_with_via_and_forced_start(planner):
    route = planner.plan(RECEIVING, "dock_3", ["charging"], set())
    assert route.nodes[:2] == ["receiving", "charging"] and route.nodes[-1] == "dock_3"
    # Stuck past the middle of aisle A (nearest node is the north end): start from the
    # near side and keep it as the first waypoint, so the robot backs out first.
    in_aisle = (-1.35, 1.5)
    assert planner.nearest(in_aisle) == "aisle_a_n"
    route = planner.plan(in_aisle, "dock_3", [], {"aisle_a"}, start="aisle_a_s")
    assert route.waypoints == ["aisle_a_s", "aisle_b_s", "aisle_b_n", "dock_3"]
    # Already there.
    assert planner.plan(RECEIVING, "receiving", [], set()).waypoints == ["receiving"]
    assert "No pose estimate" in planner.plan(None, "dock_3", [], set())


def test_current_edge_and_remaining_length(planner):
    route = planner.plan(RECEIVING, "dock_3", [], set())
    assert planner.current_edge(route, 3) == ("receiving", "aisle_a_s")
    assert planner.current_edge(route, 2) == ("aisle_a_s", "aisle_a_n")
    assert planner.current_edge(route, 1) == ("aisle_a_n", "dock_3")
    # From the middle of aisle A heading north: 4.7 to aisle_a_n, then 1.6 to dock_3.
    assert planner.remaining_length((-1.35, 0.0), route, 2) == pytest.approx(6.3)


def _feed(monitor, samples):
    for i, s in enumerate(samples):
        hit = monitor.update(*s)
        if hit:
            return i, hit
    return None, None


def test_detour_inside_the_aisle_flags_it_after_confirmation(cfg, planner):
    route = planner.plan(RECEIVING, "dock_3", [], set())
    monitor = BlockageMonitor(planner, route)
    xy = (-1.35, -2.0)  # inside aisle A, pallet ahead
    expected = planner.remaining_length(xy, route, 2)  # 8.3 m
    # Clear aisle: distance_remaining tracks the graph; no blockage.
    assert _feed(monitor, [(xy, expected + 0.3, 0, 2)] * 20) == (None, None)
    # One glitchy spike, then normal again: still nothing.
    assert _feed(monitor, [(xy, 40.0, 0, 2), (xy, expected, 0, 2)] * 10) == (None, None)
    # Pallet seen: Nav2 replans a ~22 m detour round through aisle B.
    i, hit = _feed(monitor, [(xy, 22.0, 0, 2)] * 10)
    assert i == cfg.detour_confirm_samples - 1
    assert hit.door == "aisle_a" and hit.edge == ("aisle_a_s", "aisle_a_n")
    msg = blocked_message(hit.door, hit.edge, None, hit.reason)
    assert "door 'aisle_a'" in msg and "closed" in msg and "unnamed spot" in msg


def test_detour_is_not_blamed_on_a_door_off_route_or_outside_its_checkpoint(planner):
    route = planner.plan(RECEIVING, "dock_3", [], set())
    monitor = BlockageMonitor(planner, route)
    # Still on the open-floor edge receiving -> aisle_a_s: no door to blame.
    assert _feed(monitor, [(RECEIVING, 50.0, 0, 3)] * 10) == (None, None)
    # On the aisle_a edge but not yet inside the aisle's checkpoint.
    assert _feed(monitor, [((-1.35, -4.6), 50.0, 0, 2)] * 10) == (None, None)
    # distance_remaining of 0 means "no plan yet", not "blocked".
    assert _feed(monitor, [((-1.35, -2.0), 0.0, 0, 2)] * 10) == (None, None)


def test_recoveries_and_abort_near_door(planner):
    route = planner.plan(RECEIVING, "dock_3", [], {"aisle_a"})  # via aisle B
    monitor = BlockageMonitor(planner, route)
    _, hit = _feed(monitor, [((1.35, 0.5), 9.0, 2, 2)])
    assert hit.door == "aisle_b" and "recoveries" in hit.reason

    monitor = BlockageMonitor(planner, route)
    assert monitor.on_abort(RECEIVING, 3) is None  # aborted before reaching any door
    monitor.update((1.35, -1.0), 9.0, 0, 2)        # was in aisle B...
    hit = monitor.on_abort((1.35, -4.5), 2)         # ...then backed out of its circle
    assert hit.door == "aisle_b" and "aborted" in hit.reason


def test_single_pose_goal_uses_one_remaining_pose(planner):
    # Already at aisle_a_s: a NavigateToPose goal to aisle_a_n (no poses_remaining).
    route = planner.plan((-1.35, -4.7), "aisle_a_n", [], set())
    assert route.waypoints == ["aisle_a_n"]
    monitor = BlockageMonitor(planner, route)
    _, hit = _feed(monitor, [((-1.35, -2.0), 25.0, 0, None)] * 10)
    assert hit.door == "aisle_a"
