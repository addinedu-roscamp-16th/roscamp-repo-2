"""가짜 브리지가 브리지처럼 /system/mode를 한 번 낸다.

관제는 모드를 받기 전 배정을 닫는다(RQ-F2).
"""
import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

import rclpy.node  # noqa: E402
from conftest import CONTRACT, wait_until  # noqa: E402
from fleet_core.common.contract import load_contract, to_ros_qos  # noqa: E402
from fleet_interfaces.msg import SystemMode  # noqa: E402

C = load_contract(CONTRACT)


def modes_seen(harness, name, **params):
    from fake_robots.fake_bridge_node import FakeBridgeNode
    harness.add(FakeBridgeNode(parameter_overrides=harness.params(**params)))
    # 대역이 먼저 냈어도 LATCHED라 늦게 붙은 쪽도 받는다
    probe = harness.add(rclpy.node.Node(name))
    seen = []
    probe.create_subscription(SystemMode, C.name("system_mode"), seen.append,
                              to_ros_qos(C.qos("system_mode")))
    return seen


def test_the_fake_bridge_sends_the_test_mode_once_latched(harness):
    seen = modes_seen(harness, "mode_probe_default")
    assert wait_until(lambda: seen, 5.0)
    assert [m.mode for m in seen] == ["TEST"]


def test_the_fake_bridge_can_send_normal_or_nothing(harness):
    normal = modes_seen(harness, "mode_probe_normal", system_mode="NORMAL")
    assert wait_until(lambda: normal, 5.0) and normal[-1].mode == "NORMAL"


def test_an_empty_mode_sends_nothing_and_a_wrong_one_is_refused(harness):
    from fake_robots.fake_bridge_node import check_mode
    with pytest.raises(ValueError):
        check_mode("FAST")
    seen = modes_seen(harness, "mode_probe_empty", system_mode="")
    assert not wait_until(lambda: seen, 1.0)
