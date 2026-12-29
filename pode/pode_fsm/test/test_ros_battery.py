"""배터리 토픽을 받으면 RobotState.battery가 모름(-1)에서 퍼센트로 바뀌는지 본다.

핑키 프로(pinky_bringup battery_publisher)는 /<ns>/battery/percent를 std_msgs/Float32로 낸다.
sensor_msgs/BatteryState(percentage 0~1)도 그대로 받는다."""
import math

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")

from conftest import wait_until  # noqa: E402
from test_ros_fsm import start  # noqa: E402

TOPIC = "/pode1/battery/percent"


def _publisher(harness, kind, topic=TOPIC):
    from rclpy.node import Node
    from rclpy.qos import QoSProfile
    peer = harness.add(Node("battery_peer"))
    return peer.create_publisher(kind, topic, QoSProfile(depth=10))


def _battery(probe):
    s = probe.last_state()
    return None if s is None else s.battery


def _push_until(pub, make, probe, want):
    def tick():
        pub.publish(make())
        return _battery(probe) == pytest.approx(want)
    return wait_until(tick, 5.0, step=0.1)


def test_a_float32_percent_topic_turns_unknown_into_a_percent(harness):
    from std_msgs.msg import Float32
    _, probe = start(harness, battery_topic=TOPIC, battery_type="Float32")
    assert _battery(probe) == -1.0
    pub = _publisher(harness, Float32)
    assert _push_until(pub, lambda: Float32(data=73.5), probe, 73.5)


def test_a_float32_nan_keeps_the_last_value(harness):
    from std_msgs.msg import Float32
    _, probe = start(harness, battery_topic=TOPIC, battery_type="Float32")
    pub = _publisher(harness, Float32)
    assert _push_until(pub, lambda: Float32(data=40.0), probe, 40.0)
    for _ in range(5):
        pub.publish(Float32(data=math.nan))
    assert not wait_until(lambda: _battery(probe) != 40.0, 1.0)


def test_a_battery_state_topic_is_still_read_as_a_fraction(harness):
    from sensor_msgs.msg import BatteryState
    _, probe = start(harness, battery_topic="/pode1/battery")
    assert _battery(probe) == -1.0
    pub = _publisher(harness, BatteryState, "/pode1/battery")
    assert _push_until(pub, lambda: BatteryState(percentage=0.42), probe, 42.0)
