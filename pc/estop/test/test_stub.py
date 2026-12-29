"""estop_stub 시험 (ROS). 도메인 6이거나 LOCALHOST 제한이 없으면 건너뛴다."""
import os

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from estop.estop_stub import EStopStub  # noqa: E402
from rclpy.parameter import Parameter  # noqa: E402
from ros_helpers import collect_for, latch_one, latch_one_from, spin_for, spin_until  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("ROS_DOMAIN_ID", "") in ("", "6")
    or os.environ.get("ROS_AUTOMATIC_DISCOVERY_RANGE") != "LOCALHOST",
    reason="set ROS_DOMAIN_ID (not 6) and ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST first")


@pytest.fixture(autouse=True)
def ros_context():
    if not rclpy.ok():
        rclpy.init()
    yield
    rclpy.try_shutdown()


@pytest.fixture
def make_stub():
    stubs = []

    def make(wait_s):
        stub = EStopStub(parameter_overrides=[Parameter("discover_wait_s", value=wait_s)])
        stubs.append(stub)
        return stub

    yield make
    for stub in stubs:
        stub.destroy_node()


def test_stub_publishes_inactive_once_latched(make_stub):
    stub = make_stub(0.3)
    spin_until(stub, lambda: stub.done)
    got = latch_one_from(stub)                                  # 늦게 붙은 LATCHED 구독자
    assert (got.active, got.source) == (False, "ADMIN")
    assert got.stamp.sec > 0
    assert not stub.refused
    infos = stub.get_publishers_info_by_topic("/safety/estop")
    assert [i.node_name for i in infos] == ["estop_stub"]


def test_stub_refuses_when_estop_node_publishes(ros_node, make_stub):
    real = ros_node()                                          # 실제 estop 노드(BOOT 정지)가 먼저 떠 있음
    stub = make_stub(1.0)
    spin_until(stub, lambda: stub.done, others=[real])
    assert stub.refused
    spin_for(1.0, [stub, real])                                # 거절 뒤에도 잠시 더 돌려 늦은 발행을 잡음
    infos = real.get_publishers_info_by_topic("/safety/estop")
    assert [i.node_name for i in infos] == ["estop"]           # 발행자는 실제 노드 하나뿐(대역은 발행기를 만들지 않음)
    assert latch_one(real).active is True                      # 진짜 정지가 덮이지 않음
    seen = collect_for(real, 1.0)                              # 새로 붙은 LATCHED 구독자가 받는 전부
    assert all(m.active for m in seen)                         # false가 한 건도 없음


def test_stub_refuses_when_only_release_service_is_visible(make_stub):
    from fleet_interfaces.srv import EStopRelease
    from rclpy.node import Node
    bare = Node("fake_estop_service_only")                     # 발행자 없이 해제 서비스만
    bare.create_service(EStopRelease, "/safety/release", lambda req, res: res)
    try:
        stub = make_stub(1.0)
        spin_until(stub, lambda: stub.done, others=[bare])
        assert stub.refused
        spin_for(0.5, [stub, bare])
        assert stub.get_publishers_info_by_topic("/safety/estop") == []
    finally:
        bare.destroy_node()


def test_stub_withdraws_when_real_node_appears_later(ros_node, make_stub):
    stub = make_stub(0.3)
    spin_until(stub, lambda: stub.done)
    assert not stub.refused                                    # 먼저 떠서 active=false를 냈음
    real = ros_node()                                          # 그 뒤에 진짜 노드가 뜸
    spin_until(stub, lambda: stub.refused, others=[real])      # 1초 감시가 알아채고 물러남
    spin_for(0.5, [stub, real])
    infos = real.get_publishers_info_by_topic("/safety/estop")
    assert [i.node_name for i in infos] == ["estop"]
    assert latch_one(real).active is True
