"""estop 노드 시험 (ROS). 도메인 6이거나 LOCALHOST 제한이 없으면 건너뛴다."""
import os

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from builtin_interfaces.msg import Time  # noqa: E402
from estop.state import EStopValue, StateFile  # noqa: E402
from rclpy.qos import DurabilityPolicy, ReliabilityPolicy  # noqa: E402
from ros_helpers import call_release, latch_one, post, stamp_ns  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("ROS_DOMAIN_ID", "") in ("", "6")
    or os.environ.get("ROS_AUTOMATIC_DISCOVERY_RANGE") != "LOCALHOST",
    reason="set ROS_DOMAIN_ID (not 6) and ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST first")


def test_node_publishes_boot_stop_latched_to_late_subscriber(ros_node):
    node = ros_node()
    got = latch_one(node)
    assert (got.active, got.source) == (True, "BOOT")
    assert got.stamp.sec > 0


def test_node_republishes_saved_value_with_same_stamp(ros_node, tmp_path):
    StateFile(tmp_path / "s.json").save(EStopValue(False, "ADMIN", 1_700_000_000_000_000_123))
    got = latch_one(ros_node(state_file=tmp_path / "s.json"))
    assert (got.active, got.source) == (False, "ADMIN")
    assert (got.stamp.sec, got.stamp.nanosec) == (1_700_000_000, 123)


def test_node_starts_boot_when_saved_time_is_out_of_ros_range(ros_node, tmp_path):
    (tmp_path / "s.json").write_text(
        '{"version": 1, "active": false, "source": "ADMIN", "stamp_ns": 99999999999999999999}')
    got = latch_one(ros_node(state_file=tmp_path / "s.json"))
    assert (got.active, got.source) == (True, "BOOT")


def test_release_service_binds_stamp(ros_node):
    node = ros_node()
    boot = latch_one(node)
    bad = call_release(node, "q1", Time(sec=boot.stamp.sec, nanosec=boot.stamp.nanosec + 1))
    assert (bad.accepted, bad.reason, bad.request_id) == (False, "INVALID_REQUEST", "q1")
    ok = call_release(node, "q2", boot.stamp)
    assert (ok.accepted, ok.reason, ok.request_id) == (True, "", "q2")
    after = latch_one(node)
    assert after.active is False
    assert stamp_ns(after.stamp) > stamp_ns(boot.stamp)
    assert call_release(node, "q2", boot.stamp) == ok


@pytest.mark.parametrize("sec,nanosec", [(1, 10**9), (1, 4_000_000_000), (-1, 0), (2**31 - 1, 10**9)])
def test_release_service_rejects_non_canonical_time(ros_node, sec, nanosec):
    node = ros_node()
    boot = latch_one(node)
    reply = call_release(node, "q", Time(sec=sec, nanosec=nanosec))
    assert (reply.accepted, reply.reason, reply.detail) == (False, "INVALID_REQUEST", "invalid stamp")
    assert latch_one(node).active is True
    assert stamp_ns(latch_one(node).stamp) == stamp_ns(boot.stamp)


def test_http_stop_publishes_latched_stop(ros_node):
    node = ros_node()
    boot = latch_one(node)
    call_release(node, "q", boot.stamp)
    r, _ = post(node.http_port, "/estop", '{"source": "ADMIN"}')
    got = latch_one(node)
    assert r.status == 200
    assert (got.active, got.source) == (True, "ADMIN")
    assert stamp_ns(got.stamp) > stamp_ns(boot.stamp)


def test_node_opens_only_the_contract_names(ros_node):
    node = ros_node()
    topics = dict(node.get_topic_names_and_types())
    services = dict(node.get_service_names_and_types())
    assert "/safety/estop" in topics
    assert "/safety/release" in services
    assert "/safety/set_lock" not in services


def test_exactly_one_publisher_on_estop_topic(ros_node):
    node = ros_node()
    infos = node.get_publishers_info_by_topic("/safety/estop")
    assert [i.node_name for i in infos] == ["estop"]
    assert infos[0].topic_type == "fleet_interfaces/msg/EStop"
    qos = infos[0].qos_profile
    assert qos.durability == DurabilityPolicy.TRANSIENT_LOCAL
    assert qos.reliability == ReliabilityPolicy.RELIABLE
    # 발견 정보에는 depth가 없다(0으로 옴). depth는 노드 자신의 발행기에서 본다
    own = [p for p in node.publishers if p.topic_name == "/safety/estop"][0]
    assert own.qos_profile.depth == 1


def test_port_conflict_fails_node_without_publishing(ros_node):
    import socket
    import time

    from ament_index_python.packages import get_package_share_directory
    from fleet_core.common.contract import load_contract, to_ros_qos
    from fleet_interfaces.msg import EStop
    from rclpy.node import Node

    contract = load_contract(get_package_share_directory("fleet_interfaces") + "/contract.yaml")
    probe = Node("estop_port_probe")
    got = []
    probe.create_subscription(
        EStop, contract.name("estop"), got.append, to_ros_qos(contract.qos("estop")))
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    try:
        with pytest.raises(OSError):
            ros_node(http_port=taken.getsockname()[1])
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            rclpy.spin_once(probe, timeout_sec=0.05)
    finally:
        taken.close()
        probe.destroy_node()
    assert got == []        # 포트를 못 잡은 노드는 /safety/estop에 아무것도 내지 않는다
