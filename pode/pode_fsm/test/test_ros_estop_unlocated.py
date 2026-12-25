"""정지 중 위치를 믿지 못하면(TF는 신선해도) 자세를 비우고 detail에 LOCALIZING을 적는다. 마지막 자세 보내기를 켜도 같다."""
import pytest

pytest.importorskip("rclpy")
from conftest import CONTRACT, wait_until  # noqa: E402
from fake_nav import FakeNav  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from probe import Probe  # noqa: E402
from test_ros_estop import Side  # noqa: E402


@pytest.mark.parametrize("hold", [False, True])
def test_unlocated_estop_sends_no_pose(harness, hold):
    from pode_fsm.node import PodeFsmNode
    side = harness.add(Side())
    side.say(True)
    harness.add(FakeNav(active=False))
    fsm = harness.add(PodeFsmNode(parameter_overrides=harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), heartbeat_timeout_s=0.0,
        local_yield=False, estop_required=True, hold_last_pose=hold)))
    probe = harness.add(Probe())
    assert wait_until(lambda: fsm._pose() is not None and len(probe.states) > 5, 10.0)
    n = len(probe.states)
    assert wait_until(lambda: len(probe.states) > n + 3, 5.0)
    s = probe.last_state()
    assert (s.state, s.detail) == (RobotState.STATE_ESTOP, RobotState.STATE_LOCALIZING)
    assert (s.pose.x, s.pose.y, s.pose.theta) == (0.0, 0.0, 0.0)
