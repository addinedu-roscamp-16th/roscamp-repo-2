"""운영 모드(IR-73)를 실제 그래프로 본다: 모드를 받기 전에는 부르지 않고, 받으면 Pode의 set_mode를 부르며,
거절하는 Pode는 코어에 배정 제외로 알린다. 그래프에 참여하므로 로봇 네트워크와 분리된 도메인에서만 돈다."""
import os
import threading
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from conftest import estop_clear  # noqa: E402
from fleet_core.common.commands import CancelCmd, FillCmd, SwapCmd  # noqa: E402
from fleet_core.common.contract import to_ros_qos  # noqa: E402
from fleet_interfaces.msg import RobotState, SystemMode  # noqa: E402
from fleet_interfaces.srv import SetMode  # noqa: E402
from fleet_manager.fleet_manager_node import FleetManagerNode  # noqa: E402
from rclpy.callback_groups import ReentrantCallbackGroup  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.node import Node  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("ROS_DOMAIN_ID", "") in ("", "6")
    or os.environ.get("ROS_AUTOMATIC_DISCOVERY_RANGE") != "LOCALHOST",
    reason="set ROS_DOMAIN_ID (not 6) and ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST first")


class Pode(Node):
    """상태를 내고 set_mode를 받는 Pode 하나. 받아들이면 그 모드를 상태에 싣는다."""

    def __init__(self, contract, accept):
        super().__init__("mode_pode")
        group = ReentrantCallbackGroup()
        self.mode, self.asked, self.accept = "UNKNOWN", [], accept
        self._state = self.create_publisher(
            RobotState, contract.name("robot_state", pode="pode1"),
            to_ros_qos(contract.qos("robot_state")))
        self._system = self.create_publisher(
            SystemMode, contract.name("system_mode"), to_ros_qos(contract.qos("system_mode")))
        self.create_timer(0.1, self._publish, callback_group=group)
        self.create_service(SetMode, contract.name("robot_set_mode", robot="pode1"),
                            self._on_set_mode, callback_group=group)

    def _publish(self):
        self._state.publish(RobotState(robot_id="pode1", state="IDLE", mode=self.mode,
                                       boot_id="b1"))

    def _on_set_mode(self, request, response):
        self.asked.append(request.mode)
        if self.accept:
            self.mode = request.mode
        response.accepted, response.request_id = self.accept, request.request_id
        response.reason = "" if self.accept else "MODE_MISMATCH"
        return response

    def send_system_mode(self, mode):
        self._system.publish(SystemMode(mode=mode))


def run(accept):
    rclpy.init(args=["--ros-args", "-p", "robots:=[pode1]", "-p", "tick_hz:=50.0"])
    fms = FleetManagerNode()
    fms._gate.discard("recovery")  # 복구는 test_node_recovery가 봄
    fms.core.set_dispatch_gate(fms._gate)
    blocks = []
    real = fms.core.set_mode_blocked

    def spy(robot, blocked, detail=""):
        blocks.append((robot, blocked))
        real(robot, blocked, detail)

    fms.core.set_mode_blocked = spy
    pode = Pode(fms.contract, accept)
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(fms)
    executor.add_node(pode)
    thread = threading.Thread(target=executor.spin, daemon=True)
    thread.start()

    def stop():
        executor.shutdown()
        thread.join(timeout=5)
        pode.destroy_node()
        fms.destroy_node()
        rclpy.shutdown()

    return pode, blocks, stop


def wait_for(predicate, timeout_s):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_nothing_is_asked_before_the_system_mode_comes():
    pode, blocks, stop = run(accept=True)
    try:
        time.sleep(3.0)
        assert pode.asked == [] and blocks == []
    finally:
        stop()


def test_a_pode_that_takes_the_mode_stays_in_service():
    pode, blocks, stop = run(accept=True)
    try:
        pode.send_system_mode("TEST")
        assert wait_for(lambda: pode.asked == ["TEST"], 10.0), pode.asked
        time.sleep(5.0)
        assert pode.asked == ["TEST"] and blocks == []
    finally:
        stop()


def test_a_pode_that_refuses_the_mode_is_taken_off_new_trips():
    pode, blocks, stop = run(accept=False)
    try:
        pode.send_system_mode("TEST")
        assert wait_for(lambda: blocks == [("pode1", True)], 15.0), (pode.asked, blocks)
        assert len(pode.asked) >= 2
    finally:
        stop()


# ---- 담기 목표: 작업대 팔이 시스템 모드를 보고하기 전에는 보내지 않는다 (IR-72, PI-20) ----
FILL = FillCmd(goal_id=7, robot="pode1", station_id="WORK", order_id="O-1", items={"choco_bar": 1})


def node_with_spied_sends():
    rclpy.init(args=["--ros-args", "-p", "robots:=[pode1]"])
    fms = FleetManagerNode()
    fms._gate.discard("recovery")  # 복구는 test_node_recovery가 봄
    fms.core.set_dispatch_gate(fms._gate)
    estop_clear(fms)  # 비상정지 값을 받기 전에는 담기 · 교환 goal도 막힌다(ES-09)
    sent, results, given_up = [], [], set()
    fms._send = lambda client, goal, key, *args, **kwargs: sent.append(key)
    fms.core.arm.holds = lambda goal_id: goal_id not in given_up
    fms.core.on_fill_result = (
        lambda goal_id, success, placed, missing, reason="", **kwargs:
        results.append((goal_id, success, reason)))

    def stop():
        fms.destroy_node()
        rclpy.shutdown()

    return fms, sent, results, given_up, stop


def arms_report(fms, left, right):
    now = time.monotonic()
    fms._mode_sync.on_state("arm_left", left, "b-left", now)
    fms._mode_sync.on_state("arm_right", right, "b-right", now)


def test_a_fill_waits_until_both_arms_report_the_system_mode():
    fms, sent, _, _, stop = node_with_spied_sends()
    try:
        fms._mode_sync.on_system_mode("TEST")
        arms_report(fms, "TEST", "UNKNOWN")
        fms._dispatch(FILL, time.monotonic())
        fms._release_arm_goals()
        assert sent == []
        arms_report(fms, "TEST", "TEST")
        fms._release_arm_goals()
        fms._release_arm_goals()
        assert sent == [("workcell", 7)]
    finally:
        stop()


def test_a_fill_waits_while_the_system_mode_is_unknown():
    """RQ-F2: 모드를 받기 전에는 팔이 맞았는지 알 수 없으므로 담기도 보류한다."""
    fms, sent, _, _, stop = node_with_spied_sends()
    try:
        arms_report(fms, "UNKNOWN", "UNKNOWN")
        fms._dispatch(FILL, time.monotonic())
        fms._release_arm_goals()
        assert sent == []
        fms._mode_sync.on_system_mode("UNKNOWN")
        fms._release_arm_goals()
        assert sent == [("workcell", 7)]
    finally:
        stop()


# ---- 교환 목표도 출고 팔이 시스템 모드를 보고하기 전에는 보내지 않는다 (RQ-F2) ----
SWAP = SwapCmd(arm="arm_ship", goal_id=9, robot="pode1", station_id="OUTBOUND", order_id="O-1",
               take_full=True, put_empty=True)


def test_a_swap_waits_until_the_outbound_arm_reports_the_system_mode():
    fms, sent, _, _, stop = node_with_spied_sends()
    try:
        fms._mode_sync.on_system_mode("TEST")
        fms._mode_sync.on_state("arm_ship", "UNKNOWN", "b-ship", time.monotonic())
        fms._dispatch(SWAP, time.monotonic())
        fms._release_arm_goals()
        assert sent == []
        fms._mode_sync.on_state("arm_ship", "TEST", "b-ship", time.monotonic())
        fms._release_arm_goals()
        assert sent == [("arm_ship", 9)] and fms._held_arm_goals == []
    finally:
        stop()


def test_the_core_hears_when_an_arm_goal_is_held_and_when_it_goes():
    """들고 있는 동안 코어가 시간 초과를 세지 않게 알린다 (RQ-F2, Codex 검토)."""
    fms, sent, _, _, stop = node_with_spied_sends()
    held = []
    fms.core.on_arm_goal_held = lambda goal_id, on: held.append((goal_id, on))
    try:
        fms._mode_sync.on_system_mode("TEST")
        fms._dispatch(SWAP, time.monotonic())
        fms._release_arm_goals()
        assert held == [(9, True)] and sent == []
        fms._mode_sync.on_state("arm_ship", "TEST", "b-ship", time.monotonic())
        fms._release_arm_goals()
        assert held == [(9, True), (9, False)] and sent == [("arm_ship", 9)]
    finally:
        stop()


def test_a_held_swap_that_is_canceled_ends_as_canceled_and_is_never_sent():
    fms, sent, _, _, stop = node_with_spied_sends()
    swaps = []
    fms.core.on_swap_result = lambda goal_id, *rest: swaps.append((goal_id, *rest))
    try:
        fms._mode_sync.on_system_mode("TEST")
        fms._dispatch(SWAP, time.monotonic())
        fms._dispatch(CancelCmd("arm_ship", 9), time.monotonic())
        fms._mode_sync.on_state("arm_ship", "TEST", "b-ship", time.monotonic())
        fms._release_arm_goals()
        assert sent == [] and swaps == [(9, False, False, False, "CANCELED")]
    finally:
        stop()


def test_a_held_fill_that_is_canceled_ends_as_canceled_and_is_never_sent():
    fms, sent, results, _, stop = node_with_spied_sends()
    try:
        fms._mode_sync.on_system_mode("TEST")
        arms_report(fms, "UNKNOWN", "UNKNOWN")
        fms._dispatch(FILL, time.monotonic())
        fms._dispatch(CancelCmd("workcell", 7), time.monotonic())
        arms_report(fms, "TEST", "TEST")
        fms._release_arm_goals()
        assert sent == [] and results == [(7, False, "CANCELED")]
    finally:
        stop()


def test_a_held_fill_the_core_gave_up_on_is_dropped_and_never_sent():
    fms, sent, results, given_up, stop = node_with_spied_sends()
    try:
        fms._mode_sync.on_system_mode("TEST")
        arms_report(fms, "UNKNOWN", "UNKNOWN")
        fms._dispatch(FILL, time.monotonic())
        given_up.add(7)  # 팔 ERROR로 코어가 작업을 포기함 (취소 명령 없음)
        arms_report(fms, "TEST", "TEST")
        fms._release_arm_goals()
        assert sent == [] and results == [] and fms._held_arm_goals == []
    finally:
        stop()


# ---- D-14 ③: 모드가 다른 팔은 코어의 작업대 막기로, Pode 배정 제외로는 넘기지 않는다 ----
def test_an_arm_in_another_mode_reaches_the_core_as_a_workcell_block_and_clears_when_it_matches():
    from fleet_manager.mode_sync import NO_SERVER_S, RETRY_S

    fms, _, _, _, stop = node_with_spied_sends()
    arm_blocks, pode_blocks = [], []
    fms.core.set_arm_mode_blocked = lambda arm, blocked, detail="": arm_blocks.append((arm, blocked))
    fms.core.set_mode_blocked = lambda robot, blocked, detail="": pode_blocks.append((robot, blocked))
    try:
        fms._mode_sync.on_system_mode("TEST")
        t = time.monotonic()
        end = t + NO_SERVER_S + RETRY_S + 0.4  # 시험 그래프에는 팔 set_mode 서버가 없다
        while t < end:
            fms._mode_sync.on_state("arm_left", "UNKNOWN", "b-left", t)
            fms._sync_modes(t)
            t += 0.2
        assert arm_blocks == [("arm_left", True)] and pode_blocks == []
        fms._mode_sync.on_state("arm_left", "TEST", "b-left", t)
        fms._sync_modes(t)
        assert arm_blocks == [("arm_left", True), ("arm_left", False)] and pode_blocks == []
    finally:
        stop()


# ---- RQ-F2: 모드를 받기 전에는 배정을 닫고 5 s마다 MODE_WAIT, 로봇 모드가 맞을 때까지 Pode 목표 보류 ----
def test_dispatch_is_closed_until_the_system_mode_comes_and_pode_waits_follow_their_mode():
    fms, _, _, _, stop = node_with_spied_sends()
    logged, waits = [], []
    real_wait = fms.core.set_mode_wait
    fms.core.set_mode_wait = lambda robot, waiting: (waits.append((robot, waiting)),
                                                     real_wait(robot, waiting))
    fms.get_logger().info = lambda text, *a, **k: logged.append(text)
    try:
        assert fms.core.dispatch_gate == frozenset({"mode"})
        assert fms.core.traffic._robots["pode1"].mode_wait is True
        t = 1000.0  # 0.5초 간격이 정확히 떨어지는 값
        for step in range(21):  # 10초 동안 0.5초마다
            fms._sync_modes(t + 0.5 * step)
        assert sum(text.startswith("MODE_WAIT") for text in logged) == 3
        fms._on_system_mode(SystemMode(mode="TEST"))
        fms._sync_modes(t + 10.5)
        assert fms.core.dispatch_gate == frozenset({"mode"}), "pode1 has not matched the mode yet"
        assert fms.core.traffic._robots["pode1"].mode_wait is True, "pode1 still reports no mode"
        fms._mode_sync.on_state("pode1", "TEST", "b1", t + 11.0)
        fms._sync_modes(t + 11.0)
        assert fms.core.traffic._robots["pode1"].mode_wait is False
        assert fms.core.dispatch_gate == frozenset(), "every Pode matched: dispatch opens"
        assert fms.core.traffic._dispatch_open is True
        assert any("dispatch opens (every Pode reports it)" in text for text in logged)
        assert waits == [("pode1", False)], "only the change goes to the core"
        logged.clear()
        fms._sync_modes(t + 40.0)
        assert not any(text.startswith("MODE_WAIT") for text in logged)
    finally:
        stop()


def test_dispatch_opens_two_seconds_after_the_mode_when_a_pode_never_matches_it():
    """RQ-F2 (가): 먼저 맞춘 로봇이 첫 건을 다 가져가지 않게 모두 맞출 때까지 닫되, 모드를 받고 2초가 지나면 연다."""
    from fleet_manager.fleet_manager_node import MODE_SETTLE_S
    fms, _, _, _, stop = node_with_spied_sends()
    logged = []
    fms.get_logger().info = lambda text, *a, **k: logged.append(text)
    try:
        assert MODE_SETTLE_S == 2.0
        fms._on_system_mode(SystemMode(mode="TEST"))
        t = time.monotonic()
        fms._mode_sync.on_state("pode1", "UNKNOWN", "b1", t + 1.0)
        fms._sync_modes(t + 1.5)
        assert fms.core.dispatch_gate == frozenset({"mode"})
        fms._mode_sync.on_state("pode1", "UNKNOWN", "b1", t + 1.9)
        fms._sync_modes(t + 1.95)
        assert fms.core.dispatch_gate == frozenset({"mode"})
        fms._sync_modes(t + 2.0)
        assert fms.core.dispatch_gate == frozenset()
        assert fms.core.traffic._robots["pode1"].mode_wait is True, "pode1 itself still waits"
        assert any("not every Pode reports it after 2 s" in text for text in logged)
    finally:
        stop()


def test_the_two_seconds_count_from_when_the_mode_came_even_if_the_first_check_is_late():
    fms, _, _, _, stop = node_with_spied_sends()
    try:
        fms._on_system_mode(SystemMode(mode="TEST"))
        fms._sync_modes(time.monotonic() + 2.1)  # 모드를 받은 뒤 첫 확인이 2초 넘게 늦었다
        assert fms.core.dispatch_gate == frozenset()
    finally:
        stop()


def test_a_new_system_mode_closes_dispatch_again_until_every_pode_reports_it():
    """모드가 바뀌어도 먼저 맞춘 로봇이 새 건을 다 가져가지 않게 다시 닫고, 그때부터 2초를 다시 센다."""
    fms, _, _, _, stop = node_with_spied_sends()
    try:
        fms._on_system_mode(SystemMode(mode="TEST"))
        t = time.monotonic()
        fms._mode_sync.on_state("pode1", "TEST", "b1", t)
        fms._sync_modes(t)
        assert fms.core.dispatch_gate == frozenset()
        fms._on_system_mode(SystemMode(mode="NORMAL"))
        t2 = time.monotonic()
        assert "mode" in fms.core.dispatch_gate, "the new mode closes dispatch"
        # 모드 전환 리셋도 닫는다(C-01 ⑤). 그 열림은 test_mode_switch_node가 봄
        assert "mode_switch" in fms.core.dispatch_gate
        fms._mode_sync.on_state("pode1", "TEST", "b1", t2 + 0.5)
        fms._sync_modes(t2 + 0.5)
        assert "mode" in fms.core.dispatch_gate, "pode1 still reports the old mode"
        fms._mode_sync.on_state("pode1", "NORMAL", "b1", t2 + 1.0)
        fms._sync_modes(t2 + 1.0)
        assert "mode" not in fms.core.dispatch_gate
        assert "mode_switch" in fms.core.dispatch_gate
    finally:
        stop()


def test_a_mode_change_while_waiting_restarts_the_two_seconds():
    fms, _, _, _, stop = node_with_spied_sends()
    try:
        fms._on_system_mode(SystemMode(mode="TEST"))
        t = time.monotonic()
        fms._sync_modes(t + 1.5)
        fms._on_system_mode(SystemMode(mode="NORMAL"))
        t2 = time.monotonic()
        fms._sync_modes(t2 + 1.5)
        assert "mode" in fms.core.dispatch_gate, "only 1.5 s since the new mode"
        fms._sync_modes(t2 + 2.0)
        assert "mode" not in fms.core.dispatch_gate
        assert "mode_switch" in fms.core.dispatch_gate  # 모드 전환 리셋은 따로 연다(C-01 ⑤)
    finally:
        stop()
