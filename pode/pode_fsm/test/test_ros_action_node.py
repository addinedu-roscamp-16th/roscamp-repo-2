"""Nav2 액션 클라이언트(follow_path, backup, navigate_to_pose)를 보조 노드가 갖는다.

주행 중 FollowPath 피드백(20 Hz)이 실체가 많은 주 실행기를 깨우지 않게 하려는 것이다.
결과·취소 콜백은 보조 노드 스레드에서 돌고, 주 노드의 잠금을 잡고 FSM에 알린다."""
import threading
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")

from conftest import CONTRACT, wait_until  # noqa: E402
from fleet_interfaces.action import MoveTo  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from nav2_msgs.action import FollowPath  # noqa: E402
from probe import lane_goal  # noqa: E402
from rclpy.action import ActionServer, CancelResponse, GoalResponse  # noqa: E402
from rclpy.callback_groups import ReentrantCallbackGroup  # noqa: E402
from rclpy.node import Node  # noqa: E402
from test_ros_fsm import start  # noqa: E402

SLOW = "slow_follow_path"


class SlowFollow(Node):
    """수락을 늦추거나 바로 실패하는 follow_path 서버."""

    def __init__(self, accept_after_s=0.0, abort=False):
        super().__init__("slow_follow")
        self.accept_after_s, self.abort = accept_after_s, abort
        self.goals, self.cancels = [], []
        self._server = ActionServer(
            self, FollowPath, SLOW, execute_callback=self._execute,
            goal_callback=self._on_goal, cancel_callback=self._on_cancel,
            callback_group=ReentrantCallbackGroup())

    def _on_goal(self, _goal):
        time.sleep(self.accept_after_s)
        self.goals.append(time.monotonic())
        return GoalResponse.ACCEPT

    def _on_cancel(self, _handle):
        self.cancels.append(time.monotonic())
        return CancelResponse.ACCEPT

    def _execute(self, handle):
        if self.abort:
            handle.abort()
            return FollowPath.Result(error_code=FollowPath.Result.NO_VALID_CONTROL,
                                     error_msg="fake failure")
        end = time.monotonic() + 10.0
        while time.monotonic() < end and not handle.is_cancel_requested:
            time.sleep(0.01)
        if handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.abort()
        return FollowPath.Result()

    def destroy_node(self):
        self._server.destroy()
        return super().destroy_node()


def _spy(fsm, name):
    """FSM 메서드를 부른 인자와 스레드 이름을 남긴다."""
    seen = []
    orig = getattr(fsm._fsm, name)

    def wrapped(*args, **kwargs):
        seen.append((args, threading.current_thread().name))
        return orig(*args, **kwargs)
    setattr(fsm._fsm, name, wrapped)
    return seen


def _action_names(node):
    from rclpy.action import ActionClient
    return {w._action_name for w in node.waitables if isinstance(w, ActionClient)}


def test_the_nav2_action_clients_live_on_a_helper_node_not_the_main_node(harness):
    _, probe = start(harness)
    fsm = harness.nodes[1]
    assert _action_names(fsm) == set()
    assert _action_names(fsm._actions.node) == {"/follow_path", "/backup", "/navigate_to_pose"}
    assert fsm._actions.node.get_name() == "pode_fsm_actions"
    # 그래도 경로 주행은 그대로 끝난다
    res = probe.result(probe.send(lane_goal(["P-3", "P-4"])))
    assert res.result.success is True


def test_the_action_names_follow_the_namespace_and_remaps(rclpy_session):
    # 실물 launch처럼 이름공간을 주고, 액션 이름을 다시 이으면 보조 노드도 그 이름을 쓴다
    from pode_fsm.node import PodeFsmNode
    from rclpy.parameter import Parameter
    node = PodeFsmNode(namespace="pode9", cli_args=[
        "--ros-args", "-r", "/tf:=tf", "-r", "/tf_static:=tf_static",
        "-r", "follow_path:=controller/follow_path"],
        parameter_overrides=[Parameter("contract_file", value=str(CONTRACT))])
    try:
        assert node._actions.node.get_namespace() == "/pode9"
        assert _action_names(node._actions.node) == {
            "/pode9/controller/follow_path", "/pode9/backup", "/pode9/navigate_to_pose"}
    finally:
        node.stop()
        node.destroy_node()


def test_the_nav_active_service_follows_the_namespace_and_service_remaps_only(rclpy_session):
    # is_active는 서비스다: 이름공간과 서비스 remap은 따르고,
    # 토픽 전용 remap(rostopic://)은 따르지 않는다
    from pode_fsm.node import PodeFsmNode
    from rclpy.parameter import Parameter

    def made(*remaps):
        node = PodeFsmNode(namespace="pode9", cli_args=["--ros-args", *remaps],
                           parameter_overrides=[Parameter("contract_file", value=str(CONTRACT))])
        try:
            return node._active._client.service_name
        finally:
            node.stop()
            node.destroy_node()
    assert made() == "/pode9/lifecycle_manager_navigation/is_active"
    assert made("-r", "rostopic://lifecycle_manager_navigation/is_active:=wrong") == (
        "/pode9/lifecycle_manager_navigation/is_active")
    assert made("-r", "lifecycle_manager_navigation/is_active:=nav/is_active") == (
        "/pode9/nav/is_active")


def test_a_cancel_before_the_follow_path_is_accepted_cancels_it_once_accepted(harness):
    slow = harness.add(SlowFollow(accept_after_s=0.8))
    _, probe = start(harness, follow_path_action=SLOW)
    fsm = harness.nodes[2]
    seen = _spy(fsm, "nav_cancel_accepted")
    h = probe.send(lane_goal(["P-3", "P-4"]))
    time.sleep(0.2)
    assert slow.goals == [], "still waiting for the accept"
    h.cancel_goal_async()
    res = probe.result(h).result
    assert (res.success, res.reason) == (False, MoveTo.Result.REASON_CANCELED)
    assert wait_until(lambda: slow.cancels, 5.0), "the late accept was canceled"
    assert wait_until(lambda: seen, 5.0)
    assert seen[0][1] == "pode_fsm_actions (_spin)"
    assert wait_until(lambda: not fsm._follow._handles and not fsm._follow._pending, 5.0)
    assert wait_until(lambda: probe.last_state().state == RobotState.STATE_IDLE, 3.0)


def test_a_failed_follow_path_reaches_the_fsm_from_the_helper_thread(harness):
    slow = harness.add(SlowFollow(abort=True))
    _, probe = start(harness, follow_path_action=SLOW)
    fsm = harness.nodes[2]
    seen = _spy(fsm, "nav_result")
    probe.send(lane_goal(["P-3", "P-4"]))
    assert wait_until(lambda: any(a[1] == "aborted" for a, _ in seen), 5.0)
    first = next((a, t) for a, t in seen if a[1] == "aborted")
    assert first[1] == "pode_fsm_actions (_spin)"
    assert slow.goals


def test_a_running_follow_path_cancel_reaches_the_fsm_from_the_helper_thread(harness):
    slow = harness.add(SlowFollow())
    _, probe = start(harness, follow_path_action=SLOW)
    fsm = harness.nodes[2]
    seen = _spy(fsm, "nav_cancel_accepted")
    h = probe.send(lane_goal(["P-3", "P-4"]))
    assert wait_until(lambda: slow.goals and fsm._follow._handles, 5.0)
    h.cancel_goal_async()
    res = probe.result(h).result
    assert (res.success, res.reason) == (False, MoveTo.Result.REASON_CANCELED)
    assert wait_until(lambda: seen, 5.0)
    assert seen[0][1] == "pode_fsm_actions (_spin)"
    assert wait_until(lambda: slow.cancels, 3.0)


def test_a_failed_start_leaves_no_helper_thread_running(rclpy_session):
    from pode_fsm.node import PodeFsmNode
    from rclpy.parameter import Parameter

    def helpers():
        return [t for t in threading.enumerate() if t.name.startswith("pode_fsm_")]
    before = len(helpers())
    with pytest.raises(ZeroDivisionError):
        PodeFsmNode(parameter_overrides=[Parameter("contract_file", value=str(CONTRACT)),
                                         Parameter("control_rate_hz", value=0.0)])
    assert len(helpers()) == before
