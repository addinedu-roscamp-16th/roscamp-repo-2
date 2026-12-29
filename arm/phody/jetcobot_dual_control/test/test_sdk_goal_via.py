"""12-16 멈춤 줄이기 2단계 (S6): a 'via' endpoint goal passes through its middle points
(no settle) and settles only at the last one; a normal goal still rejects a bent path."""
import math
import threading
import time
from types import SimpleNamespace

import pytest
from builtin_interfaces.msg import Duration
from control_msgs.action import FollowJointTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint

import sdk_goal_bridge as b

NAMES = [f'{i}_Joint' for i in range(1, 7)]


class FakeMC:
    def __init__(self):
        self.actual, self.sent = (0.,)*6, []

    def send_angles(self, degrees, speed, _async=True):
        self.sent.append(tuple(degrees))
        self.actual = tuple(math.radians(d) for d in degrees)   # arrives at once


class Handle:
    is_cancel_requested = False
    is_active = True

    def __init__(self, request):
        self.request, self.done = request, None

    def publish_feedback(self, _):
        pass

    def succeed(self):
        self.done = 'ok'

    def abort(self):
        self.done = 'abort'

    def canceled(self):
        self.done = 'cancel'


def bridge():
    node = b.SDKGoalBridge.__new__(b.SDKGoalBridge)
    node.mc = FakeMC()
    node.max_move_deg, node.goal_tolerance_deg = 180.0, 5.0
    node.goal_tolerance, node.endpoint_settle_s = math.radians(5.0), 0.5
    node.arm_names, node.guard, node.busy = NAMES, threading.Lock(), True
    node.current = lambda: node.mc.actual
    node.motion_sample = lambda: (time.monotonic(), node.mc.actual)
    node.stop_arm = lambda: None
    from builtin_interfaces.msg import Time
    node.get_clock = lambda: SimpleNamespace(now=lambda: SimpleNamespace(to_msg=Time))
    logs = []
    node.get_logger = lambda: SimpleNamespace(info=logs.append, warning=logs.append,
                                              error=logs.append)
    return node, logs


def request(points_deg, frame=''):
    goal = FollowJointTrajectory.Goal()
    goal.trajectory.joint_names = NAMES
    goal.trajectory.header.frame_id = frame
    goal.trajectory.points = [JointTrajectoryPoint(
        positions=[math.radians(v) for v in q], time_from_start=Duration(sec=k))
        for k, q in enumerate(points_deg)]
    goal.trajectory.points[0].time_from_start = Duration(nanosec=1)
    return goal


BENT = [(0,)*6, (3, 0, 0, 0, 0, 0), (3, 3, 0, 0, 0, 0)]


def test_normal_goal_rejects_bent_path():
    node, _ = bridge()
    with pytest.raises(ValueError):
        b.SDKGoalBridge.validated(node, request(BENT))


def test_via_goal_passes_middle_point_then_settles_at_end(monkeypatch):
    monkeypatch.setattr(b.rclpy, 'ok', lambda: True)
    node, logs = bridge()
    handle = Handle(request(BENT, b.VIA_FRAME))
    result = node._execute_sdk_goal(handle, 30)
    assert handle.done == 'ok', result.error_string
    assert node.mc.sent == [(3.0, 0, 0, 0, 0, 0), (3.0, 3.0, 0, 0, 0, 0)]
    assert any('via point 1/1 passed' in str(line) for line in logs)
    assert 'reached' in result.error_string
