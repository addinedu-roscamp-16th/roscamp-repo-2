"""drive_selector 사람 정지 문: 참이면 0, 오래되면 무시."""
import time

import pytest
import rclpy
from geometry_msgs.msg import Twist

from pode_avoidance.drive_selector import DriveSelector


@pytest.fixture
def node():
    rclpy.init()
    n = DriveSelector()
    n.source = 'NAV'
    yield n
    n.destroy_node()
    rclpy.shutdown()


def _out(n):
    sent = []
    n.pub.publish = sent.append
    go = Twist()
    go.linear.x = 0.1
    n.last['NAV'] = (go, time.monotonic())
    n._tick()
    return sent[-1].linear.x


def test_fresh_true_stops_any_source(node):
    node.person = (True, time.monotonic())
    assert _out(node) == 0.0
    assert node.person_state == 'STOP'


def test_fresh_false_drives(node):
    node.person = (False, time.monotonic())
    assert _out(node) == 0.1


def test_stale_true_is_ignored(node):
    node.person = (True, time.monotonic() - 1.0)
    assert _out(node) == 0.1
    assert node.person_state == 'STALE'


def test_never_received_drives(node):
    assert _out(node) == 0.1
    assert node.person_state == 'NONE'
