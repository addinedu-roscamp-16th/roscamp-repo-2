"""2026-11-30 lane path goals: a stored one-arm path moves as one straight endpoint."""
import math

import pytest
from control_msgs.action import FollowJointTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint

from jetcobot_dual_control.execution_gate import ExecutionGate

LEFT = [f'left_{i}_Joint' for i in range(1, 7)]
BOTH = LEFT + [f'right_{i}_Joint' for i in range(1, 7)]


class Probe:
    _is_lane_path = ExecutionGate._is_lane_path
    _arm_goal_target = ExecutionGate._arm_goal_target
    _goal_side = staticmethod(ExecutionGate._goal_side)

    def __init__(self, lane_path_goals=True):
        self.lane_path_goals = lane_path_goals

    def get_logger(self):
        return self

    def info(self, message):
        pass


def goal(names, rows):
    request = FollowJointTrajectory.Goal()
    request.trajectory.joint_names = names
    for i, row in enumerate(rows):
        point = JointTrajectoryPoint(positions=list(row))
        point.time_from_start.sec = i * 10
        request.trajectory.points.append(point)
    return request


def deg(*values):
    return [math.radians(v) for v in values]


def test_lane_path_only_with_parameter_one_arm_and_points():
    rows = [deg(0, 0, 0, 0, 0, 0)] * 3
    assert Probe()._is_lane_path(goal(LEFT, rows))
    assert not Probe()._is_lane_path(goal(LEFT, rows[:1]))
    assert not Probe()._is_lane_path(goal(BOTH, [r + r for r in rows]))
    assert not Probe(lane_path_goals=False)._is_lane_path(goal(LEFT, rows))


def test_stored_path_moves_to_its_end_holding_the_other_arm():
    measured = tuple(deg(0, 0, 0, 0, 0, 0) + deg(5, 5, 5, 5, 5, 5))
    rows = [deg(0, 0, 0, 0, 0, 0), deg(10, 20, 0, 0, 0, 0), deg(20, 0, 0, 0, 0, 0)]
    target = Probe()._arm_goal_target(goal(LEFT, rows).trajectory, measured, 'left')
    assert target == tuple(deg(20, 0, 0, 0, 0, 0) + deg(5, 5, 5, 5, 5, 5))


def test_single_point_goal_unchanged_and_off_parameter_rejects_paths():
    measured = tuple(deg(0, 0, 0, 0, 0, 0) * 2)
    one = goal(LEFT, [deg(3, 0, 0, 0, 0, 0)]).trajectory
    assert Probe()._arm_goal_target(one, measured, 'left')[0] == pytest.approx(math.radians(3))
    many = goal(LEFT, [deg(0, 0, 0, 0, 0, 0), deg(3, 0, 0, 0, 0, 0)]).trajectory
    with pytest.raises(ValueError):
        Probe(lane_path_goals=False)._arm_goal_target(many, measured, 'left')


def test_stored_path_start_must_match_measured():
    measured = tuple(deg(0, 0, 0, 0, 0, 0) * 2)
    rows = [deg(10, 0, 0, 0, 0, 0), deg(20, 0, 0, 0, 0, 0)]
    with pytest.raises(ValueError):
        Probe()._arm_goal_target(goal(LEFT, rows).trajectory, measured, 'left')
