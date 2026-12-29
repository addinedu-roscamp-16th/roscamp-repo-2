"""시작 자리 감시 로그: 같은 노드에서 warn과 info를 번갈아 내도 노드가 죽지 않는다(G11 Gazebo).

rclpy 로거는 호출 자리마다 처음 쓴 심각도를 기억해, 같은 자리에서 다른 심각도로 부르면 ValueError를 낸다.
"""
import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from pode_fsm.loc_trust import Log  # noqa: E402
from pode_fsm.node import emit_logs  # noqa: E402
from rclpy.node import Node  # noqa: E402


@pytest.mark.parametrize("first,second", [("warn", "info"), ("info", "warn")])
def test_emit_logs_mixed_levels_do_not_raise(rclpy_session, first, second):
    node = Node(f"emit_logs_{first}_{second}")
    try:
        logger = node.get_logger()
        emit_logs(logger, [Log(first, "start pose suspect"), Log(first, "start pose recovered")])
        emit_logs(logger, [Log(second, "start pose trusted")])
        emit_logs(logger, [Log(first, "again"), Log(second, "and again")])
    finally:
        node.destroy_node()
