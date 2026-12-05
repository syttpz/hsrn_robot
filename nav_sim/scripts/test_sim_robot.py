"""Tests for the fake depth camera in sim_robot.py (cast_rays).

Run: python3 -m pytest nav_sim/scripts/test_sim_robot.py
Works without ROS installed: the ROS imports are stubbed when missing.
"""

import importlib.util
import math
import os
import sys
import types

import numpy as np
import pytest


def _stub_ros_if_missing():
    if importlib.util.find_spec('rclpy') is not None:
        return
    for name in ['rclpy', 'rclpy.node', 'rclpy.qos', 'geometry_msgs', 'geometry_msgs.msg',
                 'nav_msgs', 'nav_msgs.msg', 'tf2_ros']:
        sys.modules[name] = types.ModuleType(name)
    sys.modules['rclpy.node'].Node = object
    sys.modules['rclpy.qos'].DurabilityPolicy = sys.modules['rclpy.qos'].QoSProfile = object
    sys.modules['geometry_msgs.msg'].TransformStamped = object
    sys.modules['geometry_msgs.msg'].Twist = object
    sys.modules['nav_msgs.msg'].OccupancyGrid = sys.modules['nav_msgs.msg'].Odometry = object
    sys.modules['tf2_ros'].TransformBroadcaster = object


_stub_ros_if_missing()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_robot  # noqa: E402

RES = 0.05
ORIGIN = (0.0, 0.0)
SIZE = 200  # 10 m x 10 m, larger than the camera range in every direction
ROBOT = (5.0, 5.0, 0.0)  # centre, facing +x


def cell_centres(rows, cols):
    return (np.asarray(cols) + 0.5) * RES, (np.asarray(rows) + 0.5) * RES


def open_grid():
    return np.zeros((SIZE, SIZE), dtype=bool)


def test_open_floor_sees_a_cone_up_to_range_and_hits_nothing():
    free, hits = sim_robot.cast_rays(open_grid(), ORIGIN, RES, ROBOT)

    xs, ys = cell_centres(*free)
    dist = np.hypot(xs - ROBOT[0], ys - ROBOT[1])
    bearing = np.degrees(np.arctan2(ys - ROBOT[1], xs - ROBOT[0]))
    assert len(free[0]) > 0
    assert dist.max() <= sim_robot.RANGE_M + RES
    near_robot = dist < 2 * RES  # the robot's own cell has no meaningful bearing
    assert np.all(np.abs(bearing[~near_robot]) <= sim_robot.FOV_DEG / 2 + 2)
    assert len(hits[0]) == 0


def test_nothing_behind_the_robot_is_seen():
    free, _ = sim_robot.cast_rays(open_grid(), ORIGIN, RES, ROBOT)
    xs, _ = cell_centres(*free)
    assert xs.min() >= ROBOT[0] - RES


def test_wall_is_hit_and_hides_what_is_behind_it():
    blocks = open_grid()
    wall_col = int(6.0 / RES)  # 1 m ahead of the robot
    blocks[:, wall_col] = True

    free, hits = sim_robot.cast_rays(blocks, ORIGIN, RES, ROBOT)

    assert not np.any(free[1] >= wall_col)
    assert len(hits[0]) > 0
    assert np.all(hits[1] == wall_col)


def test_revealed_cells_match_the_truth():
    rng = np.random.default_rng(0)
    blocks = rng.random((SIZE, SIZE)) < 0.02
    blocks[95:106, 95:106] = False  # keep the robot's surroundings clear

    free, hits = sim_robot.cast_rays(blocks, ORIGIN, RES, ROBOT)

    assert not blocks[free].any()
    assert blocks[hits].all()


@pytest.mark.parametrize('yaw', [math.pi / 2, math.pi, -math.pi / 2])
def test_view_turns_with_the_robot(yaw):
    free, _ = sim_robot.cast_rays(open_grid(), ORIGIN, RES, (ROBOT[0], ROBOT[1], yaw))
    xs, ys = cell_centres(*free)
    far = np.hypot(xs - ROBOT[0], ys - ROBOT[1]) > 1.0
    mean_dir = math.atan2((ys[far] - ROBOT[1]).mean(), (xs[far] - ROBOT[0]).mean())
    assert abs(math.remainder(mean_dir - yaw, 2 * math.pi)) < math.radians(5)


def test_rays_leaving_the_grid_do_not_mark_a_hit():
    robot_near_edge = (SIZE * RES - 1.0, 5.0, 0.0)  # 1 m from the +x edge, facing it
    free, hits = sim_robot.cast_rays(open_grid(), ORIGIN, RES, robot_near_edge)
    assert len(hits[0]) == 0
    assert free[1].max() == SIZE - 1
