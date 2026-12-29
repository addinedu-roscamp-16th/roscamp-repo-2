"""모드 전환 리셋을 노드에 이은 것(C-01 ⑤ RQ-F7 · F-20). 그래프 없이 진짜 FleetManagerNode를 만든다.

시스템 모드가 바뀌면(첫 값은 아님) 배정을 mode_switch로 닫고, 보고 대기열(TRIP · ORDER)이 비었으면
recovery도 닫고 주문 코어를 리셋한 뒤 새 boot_id로 Hello를 한다. 새 epoch를 받으면 PR 3 복구 길로
열린 운반 건을 다시 받는다. 이번 전환의 central SYNCING → RUNNING → 주문판, 되살리기, 로봇 모드가
모두 맞으면 MODE_SWITCHED, 30초 안에 못 끝나면 MODE_SWITCH_INCOMPLETE.
"""
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from action_msgs.msg import GoalStatus  # noqa: E402
from fleet_core.common.commands import GATE_ESTOP, EventOut, ReportTripCmd  # noqa: E402
from fleet_core.manager import SWITCH_WAIT_REPORTS  # noqa: E402
from fleet_interfaces.msg import CentralState, OrderBoard, RobotState, SystemMode  # noqa: E402
from fleet_interfaces.srv import Hello, ListOpenTrips, ReportTrip  # noqa: E402
from fleet_manager.fleet_manager_node import (  # noqa: E402
    GATE_MODE_SWITCH,
    SWITCH_REPORT_GRACE_S,
    FleetManagerNode,
)
from fleet_manager.open_trips import Recovered  # noqa: E402
from fleet_manager.report_queue import EVENT, HELLO, TRIP, ReportQueue  # noqa: E402
from node_bench import DOCK, FILL, MOVE, Bench  # noqa: E402
from rclpy.qos import DurabilityPolicy  # noqa: E402
from test_report_flush import _ReportClient  # noqa: E402

ARMS = ("arm_left", "arm_right", "arm_ship")


@pytest.fixture
def node():
    rclpy.init(args=["--ros-args", "-p", "robots:=[pode1]"])
    fms = FleetManagerNode()
    fms._gate.discard("recovery")  # 켜질 때 복구는 test_node_recovery가 봄
    fms.core.set_dispatch_gate(fms._gate)
    fms._report_clients = {k: _ReportClient() for k in fms._report_clients}
    fms._list_client = _ReportClient()
    events = []
    real = fms._dispatch

    def dispatch(command, now):
        if isinstance(command, EventOut):
            events.append(command)
        real(command, now)
    fms._dispatch = dispatch
    try:
        yield fms, events
    finally:
        fms.destroy_node()
        rclpy.shutdown()


def spy(obj, name):
    """부른 인자를 모으고 진짜 함수도 부른다."""
    calls, real = [], getattr(obj, name)

    def call(*args):
        calls.append(args)
        return real(*args)
    setattr(obj, name, call)
    return calls


def set_mode(fms, mode):
    """시스템 모드를 받고 그 받은 편지함 묶음 뒤 틱의 전환 판정까지. 리셋은 묶음을 다 처리한 뒤
    _step_mode_switch가 한다(ES-09 P14: 같은 묶음의 EStop(true)를 먼저 반영)."""
    fms._on_system_mode(SystemMode(mode=mode))
    fms._step_mode_switch(time.monotonic())


def hello_and_epoch(fms, epoch):
    """_flush_reports로 나간 마지막 Hello에 epoch를 답하고 받은 편지함을 비운다."""
    fms._flush_reports(fms._now())
    fms._report_clients[HELLO].sent[-1].set_result(Hello.Response(accepted=True, epoch=epoch))
    fms._drain()


def finish_recovery(fms, epoch, trips=()):
    fms._finish_recovery(Recovered(frozenset(), tuple(trips)), epoch)


def everyone_reports(fms, mode, now):
    """Pode와 팔이 모두 켜져 그 모드를 보고한다(offline 없음)."""
    for robot in ("pode1",) + ARMS:
        fms._mode_sync.on_state(robot, mode, f"b-{robot}", now)


def rest_spot(fms):
    """대기 · 충전 자리 하나의 좌표."""
    name = sorted(fms.site.parking)[0]
    return fms.site.nodes[name].x, fms.site.nodes[name].y


def test_the_first_mode_is_not_a_switch(node):
    fms, events = node
    set_mode(fms, "TEST")
    assert GATE_MODE_SWITCH not in fms.core.dispatch_gate and not fms._switch.active


def test_the_same_or_an_empty_mode_starts_no_switch(node):
    fms, events = node
    set_mode(fms, "TEST")
    boot = fms._fleet_boot_id
    for mode in ("TEST", ""):
        set_mode(fms, mode)
    assert fms._fleet_boot_id == boot and not fms._switch.active


def test_a_new_mode_closes_dispatch_resets_orders_and_hellos_with_a_new_boot_id(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    set_mode(fms, "TEST")
    old = fms._fleet_boot_id
    set_mode(fms, "NORMAL")
    assert {"mode", "mode_switch", "recovery"} <= fms.core.dispatch_gate
    assert resets == [()] and fms._fleet_boot_id != old
    fms._flush_reports(fms._now())
    assert fms._report_clients[HELLO].requests[-1].boot_id == fms._fleet_boot_id


def test_reports_left_in_the_queue_stop_the_switch(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    set_mode(fms, "TEST")
    fms._reports.add(ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}))
    old = fms._fleet_boot_id
    set_mode(fms, "NORMAL")
    assert [(e.code, e.detail) for e in events] == [("MODE_SWITCH_INCOMPLETE", "report queue not empty")]
    assert resets == [] and fms._fleet_boot_id == old
    assert "mode_switch" in fms.core.dispatch_gate and "recovery" not in fms.core.dispatch_gate
    fms._step_mode_switch(time.monotonic() + 60.0)               # 아직 남음: 그대로
    assert len(events) == 1 and resets == [] and "mode_switch" in fms.core.dispatch_gate


def _fresh_reports(fms, left):
    """코어에 같은 묶음에서 막 생긴(아직 tick()이 내보내지 않은) 주문 보고만 남은 것처럼 한다."""
    real = fms.core.switch_waits
    fms.core.switch_waits = lambda: SWITCH_WAIT_REPORTS if left[0] else real()


def test_fresh_reports_of_the_batch_do_not_warn_the_switch(node):
    """TT-120 검토 4-3(c): 정지가 없어도 같은 묶음의 보고가 한 틱 남으면 경고가 나가던 것. 곧 나갈 보고라
    짧게(SWITCH_REPORT_GRACE_S) 기다리는 동안은 경고하지 않고, 다 나가면 리셋을 잇는다."""
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    set_mode(fms, "TEST")
    left = [1]
    _fresh_reports(fms, left)
    set_mode(fms, "NORMAL")
    assert resets == [] and not [e for e in events if e.code == "MODE_SWITCH_INCOMPLETE"]
    left[0] = 0
    fms._step_mode_switch(time.monotonic())
    assert resets == [()] and not [e for e in events if e.code == "MODE_SWITCH_INCOMPLETE"]


def test_fresh_reports_still_left_after_the_grace_warn_once(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    set_mode(fms, "TEST")
    _fresh_reports(fms, [1])
    set_mode(fms, "NORMAL")
    assert not events
    fms._step_mode_switch(time.monotonic() + SWITCH_REPORT_GRACE_S + 1.0)
    fms._step_mode_switch(time.monotonic() + SWITCH_REPORT_GRACE_S + 2.0)
    assert [(e.code, e.detail) for e in events] == [("MODE_SWITCH_INCOMPLETE", "report queue not empty")]
    assert resets == []


def test_a_stopped_switch_goes_on_when_the_queue_empties(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    set_mode(fms, "TEST")
    t = time.monotonic()
    fms._mode_sync.on_state("pode1", "TEST", "b1", t)
    fms._sync_modes(t)
    hello_and_epoch(fms, epoch=1)                 # 첫 Hello 답(epoch 1)
    fms._reports.add(ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}))
    fms._flush_reports(fms._now())
    trip = fms._report_clients[TRIP].sent[-1]
    set_mode(fms, "NORMAL")
    assert [e.code for e in events] == ["MODE_SWITCH_INCOMPLETE"] and resets == []
    trip.set_result(ReportTrip.Response(accepted=True, result="APPLIED"))
    fms._drain()                                  # 보고 답 → 대기열 빔
    old = fms._fleet_boot_id
    t = time.monotonic()
    fms._step_mode_switch(t)
    assert resets == [()] and fms._fleet_boot_id != old
    assert {"mode_switch", "recovery"} <= fms.core.dispatch_gate
    fms._step_mode_switch(t + 0.1)
    assert resets == [()]                         # 한 번만
    hello_and_epoch(fms, epoch=2)                 # 새 boot_id Hello → epoch 2 → PR 3이 목록 부르기 시작
    assert fms._open_trips.waiting(t + 0.2) != ""
    fms._switch.on_central_state("SYNCING", t + 0.3)
    fms._switch.on_central_state("RUNNING", t + 0.4)
    fms._switch.on_board(t + 0.5)
    finish_recovery(fms, epoch=2, trips=())
    everyone_reports(fms, "NORMAL", t + 0.6)
    fms._sync_modes(t + 0.6)
    fms._step_mode_switch(t + 0.7)
    fms._step_mode_switch(t + 0.8)
    assert [(e.code, e.detail) for e in events][1:] == [
        ("MODE_SWITCHED", "mode=NORMAL epoch=2 open_trips=0 offline=")]


def test_a_new_mode_while_stopped_wins(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    set_mode(fms, "TEST")
    fms._reports.add(ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}))
    set_mode(fms, "NORMAL")           # 멈춤
    fms._reports = ReportQueue(fms._fleet_boot_id, 1.0, 10.0, 3.0, 4)   # 대기열이 빈 것과 같게
    set_mode(fms, "TEST")             # 새 전환이 바로 리셋
    assert resets == [()] and fms._switch.mode == "TEST"
    fms._step_mode_switch(time.monotonic())
    assert resets == [()]                                    # 앞 전환을 다시 이어 하지 않음


def test_a_queued_event_alone_does_not_stop_the_switch(node):
    fms, events = node
    resets = spy(fms.core, "reset_orders")
    set_mode(fms, "TEST")
    fms._dispatch(EventOut("WARN", "SOMETHING", "x", "pode1"), fms._now())  # C-09a가 EVENT 칸에 넣음
    events.clear()
    set_mode(fms, "NORMAL")
    assert resets == [()] and events == []


def test_a_late_hello_answer_from_before_the_switch_starts_nothing(node):
    fms, events = node
    set_mode(fms, "TEST")
    fms._flush_reports(fms._now())
    old_hello = fms._report_clients[HELLO].sent[-1]
    set_mode(fms, "NORMAL")
    assert old_hello in fms._report_clients[HELLO].removed
    old_hello.set_result(Hello.Response(accepted=True, epoch=1))
    fms._drain()
    assert fms._reports.epoch is None
    fms._on_order_board(OrderBoard(run_mode="RUN"))
    fms._step_recovery(time.monotonic())
    assert fms._list_client.requests == []      # 목록 요청이 나가지 않음
    assert fms._open_trips.waiting(time.monotonic()) == ""


def test_the_node_listens_to_the_latched_central_state():
    rclpy.init(args=["--ros-args", "-p", "robots:=[pode1]"])
    try:
        fms = FleetManagerNode()
        subs = {sub.topic_name: sub for sub in fms.subscriptions}
        assert "/central/state" in subs
        assert subs["/central/state"].qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL
        fms.destroy_node()
    finally:
        rclpy.shutdown()


def test_central_state_messages_reach_the_switch(node):
    fms, events = node
    set_mode(fms, "TEST")
    set_mode(fms, "NORMAL")
    for state in ("SYNCING", "RUNNING"):
        fms._on_central_state(CentralState(state=state))
    fms._on_order_board(OrderBoard(run_mode="RUN"))
    assert fms._switch.central_ready()


def test_switched_after_recovery_with_this_switchs_central(node):
    fms, events = node
    set_mode(fms, "TEST")
    t = time.monotonic()
    fms._mode_sync.on_state("pode1", "TEST", "b1", t)
    fms._sync_modes(t)
    set_mode(fms, "NORMAL")
    t = time.monotonic()
    fms._switch.on_central_state("SYNCING", t + 0.1)
    fms._switch.on_central_state("RUNNING", t + 0.2)
    fms._switch.on_board(t + 0.3)
    assert fms._switch.board_usable()
    finish_recovery(fms, epoch=2, trips=())
    everyone_reports(fms, "NORMAL", t + 0.4)
    fms._sync_modes(t + 0.4)
    fms._step_mode_switch(t + 0.5)
    assert "mode_switch" not in fms.core.dispatch_gate
    fms._step_mode_switch(t + 0.6)
    assert [(e.code, e.detail) for e in events] == [
        ("MODE_SWITCHED", "mode=NORMAL epoch=2 open_trips=0 offline=")]
    # MODE_SWITCHED는 INFO지만 ReportEvent 대기열에도 들어간다: 브리지 C-15가 전환 끝을 판정하는 근거
    # (/central/events는 기록용이라 그 판정에 쓰지 않음, 사용자 결정 2026-12-11). 새 Hello 답 뒤에 나간다
    hello_and_epoch(fms, 2)
    fms._flush_reports(fms._now())
    sent = [r for r in fms._report_clients[EVENT].requests if r.code == "MODE_SWITCHED"]
    assert [(r.level, r.source, r.detail) for r in sent] == [
        ("INFO", "fleet_manager", "mode=NORMAL epoch=2 open_trips=0 offline=")]


def test_no_central_for_thirty_seconds_keeps_dispatch_closed(node):
    fms, events = node
    set_mode(fms, "TEST")
    set_mode(fms, "NORMAL")
    t = time.monotonic()
    fms._step_mode_switch(t + 30.5)
    [ev] = events
    assert ev.code == "MODE_SWITCH_INCOMPLETE" and "central" in ev.detail.split("missing=")[1].split(",")
    assert {"mode_switch", "recovery"} <= fms.core.dispatch_gate


def test_two_switches_in_a_row_each_get_a_new_epoch(node):
    fms, events = node
    set_mode(fms, "TEST")
    boots = [fms._fleet_boot_id]
    fms._flush_reports(fms._now())
    set_mode(fms, "NORMAL")
    boots.append(fms._fleet_boot_id)
    fms._flush_reports(fms._now())
    set_mode(fms, "TEST")
    boots.append(fms._fleet_boot_id)
    fms._flush_reports(fms._now())
    hellos = fms._report_clients[HELLO]
    assert len(set(boots)) == 3
    assert [r.boot_id for r in hellos.requests] == boots
    assert hellos.sent[0] in hellos.removed and hellos.sent[1] in hellos.removed
    hellos.sent[-1].set_result(Hello.Response(accepted=True, epoch=3))
    fms._drain()
    assert fms._reports.epoch == 3
    t = time.monotonic()
    fms._switch.on_central_state("SYNCING", t + 0.1)
    fms._switch.on_central_state("RUNNING", t + 0.2)
    fms._on_order_board(OrderBoard(run_mode="RUN"))
    fms._step_recovery(time.monotonic())
    [ask] = fms._list_client.requests
    assert ask.epoch == 3
    fms._list_client.sent[-1].set_result(ListOpenTrips.Response(accepted=True))
    fms._drain()
    everyone_reports(fms, "TEST", time.monotonic())
    fms._first_pose["pode1"] = rest_spot(fms)
    fms._step_recovery(time.monotonic())
    fms._sync_modes(time.monotonic())
    fms._step_mode_switch(time.monotonic())
    fms._step_mode_switch(time.monotonic())
    assert [(e.code, e.detail) for e in events] == [
        ("MODE_SWITCHED", "mode=TEST epoch=3 open_trips=0 offline=")]


# ---- Ruling M1: 이번 전환의 central 동기화 뒤 주문판만 목록 부르기에 묶는다 ----
def test_a_board_before_this_switchs_central_is_not_used_for_the_list(node):
    fms, events = node
    set_mode(fms, "TEST")
    set_mode(fms, "NORMAL")
    hello_and_epoch(fms, epoch=2)
    t = time.monotonic()
    fms._on_order_board(OrderBoard(run_mode="RUN"))          # central이 이번 전환 동기화를 하기 전
    assert fms._open_trips.waiting(t) == "board"
    fms._step_recovery(t)
    assert fms._list_client.requests == []
    fms._switch.on_central_state("SYNCING", t + 0.1)
    fms._switch.on_central_state("RUNNING", t + 0.2)
    fms._on_order_board(OrderBoard(run_mode="RUN"))
    assert fms._open_trips.waiting(t + 0.3) == "list"
    fms._step_recovery(time.monotonic())
    assert [r.epoch for r in fms._list_client.requests] == [2]


def test_a_refused_board_is_not_this_switchs_board(node):
    fms, events = node
    set_mode(fms, "TEST")
    set_mode(fms, "NORMAL")
    t = time.monotonic()
    fms._switch.on_central_state("SYNCING", t)
    fms._switch.on_central_state("RUNNING", t + 0.1)
    fms._on_order_board(OrderBoard(run_mode="NOPE"))         # 주문 코어가 버린 주문판
    assert not fms._switch.central_ready()


# ---- Ruling M2: 전환 뒤 첫 위치 기다림은 리셋한 때부터 센다 ----
def test_after_a_switch_a_new_pose_within_the_wait_gets_no_basket_check(node):
    fms, events = node
    checks = spy(fms.core, "set_basket_check")
    fms._started_at = time.monotonic() - 100.0   # 오래 돌던 fleet: 켜진 때부터 세면 기다림이 이미 지남
    fms._pose_wait_from = fms._started_at
    away = "W"  # 대기 자리에서 분명히 먼 작업대 (칸 입구 E-n은 판정 경계라 피함)
    fms._first_pose["pode1"] = (fms.site.nodes[away].x, fms.site.nodes[away].y)  # 전환 전 위치
    set_mode(fms, "TEST")
    set_mode(fms, "NORMAL")
    assert fms._first_pose == {}
    hello_and_epoch(fms, epoch=2)
    t = time.monotonic()
    fms._switch.on_central_state("SYNCING", t)
    fms._switch.on_central_state("RUNNING", t)
    fms._on_order_board(OrderBoard(run_mode="RUN"))
    fms._step_recovery(time.monotonic())
    fms._list_client.sent[-1].set_result(ListOpenTrips.Response(accepted=True))
    fms._drain()                                   # 목록은 왔지만 새 첫 위치가 아직 없음: 기다림
    assert "recovery" in fms.core.dispatch_gate and checks == []
    x, y = rest_spot(fms)
    state = RobotState(robot_id="pode1", state=RobotState.STATE_IDLE, mode="NORMAL")
    state.pose.x, state.pose.y = x, y
    fms._on_robot_state("pode1", state)            # 리셋 뒤 startup_wait_s 안에 대기 자리에서 첫 위치
    fms._step_recovery(time.monotonic())
    assert "recovery" not in fms.core.dispatch_gate
    assert checks == []


def _switch_until_the_list(fms):
    """TEST → NORMAL 전환, 새 epoch 2, 이번 전환의 central 순환과 주문판, 빈 목록 답까지."""
    set_mode(fms, "TEST")
    set_mode(fms, "NORMAL")
    hello_and_epoch(fms, epoch=2)
    t = time.monotonic()
    fms._switch.on_central_state("SYNCING", t)
    fms._switch.on_central_state("RUNNING", t)
    fms._on_order_board(OrderBoard(run_mode="RUN"))
    fms._step_recovery(time.monotonic())
    fms._list_client.sent[-1].set_result(ListOpenTrips.Response(accepted=True))
    fms._drain()


# ---- F-18 보완 (Codex 교차 확인): 전환 뒤에도 같은 판정으로 확인 대기를 건다 ----
def test_after_a_switch_a_moving_pode_off_its_spot_gets_the_basket_check(node):
    # 전환 때 움직이던 Pode도 대기 자리 밖이면 확인 대기 (설계 5-5 5번, 12-11 사용자가 유지로 정함)
    fms, events = node
    checks = spy(fms.core, "set_basket_check")
    fms._first_pose["pode1"] = rest_spot(fms)  # 전환 전 첫 위치는 대기 자리: 리셋이 버려야 한다
    _switch_until_the_list(fms)
    assert "recovery" in fms.core.dispatch_gate and checks == []  # 새 첫 위치를 기다림
    w = fms.site.nodes["W"]  # 대기 자리에서 분명히 먼 작업대 (칸 입구 E-n은 판정 경계라 피함)
    state = RobotState(robot_id="pode1", state=RobotState.STATE_MOVING, mode="NORMAL")
    state.pose.x, state.pose.y = w.x, w.y
    fms._on_robot_state("pode1", state)  # 리셋 뒤 첫 위치: 대기 자리 밖에서 주행 중
    fms._step_recovery(time.monotonic())
    assert "recovery" not in fms.core.dispatch_gate
    assert checks == [("pode1", True)]
    assert fms.core.traffic.robot_view("pode1")["basket_check"] is True


def test_after_a_switch_a_pode_without_a_new_pose_gets_the_basket_check_after_the_wait(node):
    fms, events = node
    checks = spy(fms.core, "set_basket_check")
    # 전환 전 첫 위치는 대기 자리. 리셋 뒤 새 위치가 없으면 이 옛 위치로 판정하지 않고 확인 대기를 건다
    fms._first_pose["pode1"] = rest_spot(fms)
    _switch_until_the_list(fms)
    assert "recovery" in fms.core.dispatch_gate and checks == []  # 리셋 뒤 새 첫 위치를 기다림
    fms._pose_wait_from = time.monotonic() - fms.core.params.startup_wait_s - 0.1  # 기다림이 지남
    fms._step_recovery(time.monotonic())
    assert "recovery" not in fms.core.dispatch_gate
    assert checks == [("pode1", True)]


def test_a_switch_clears_recovery_left_from_before(node):
    fms, events = node
    fms._recovery_found = (Recovered(frozenset(), ()), 1)
    fms._recovery_rejected = True
    fms._recovery_wait_logged_at, fms._recovery_wait_kind = 1.0, "rejected"
    set_mode(fms, "TEST")
    set_mode(fms, "NORMAL")
    assert fms._recovery_found is None and fms._recovery_rejected is False
    assert fms._recovery_wait_logged_at is None and fms._recovery_wait_kind == ""


def test_a_blocked_recovery_is_told_once_per_switch(node):
    """주문 코어가 목록을 거절하면 RECOVERY_BLOCKED(ERROR)를 복구 한 번에 한 번. 모드 전환 리셋은 새 복구라 다시 낸다."""
    fms, events = node
    fms.core.recover_trips = lambda *_args: False
    set_mode(fms, "TEST")
    finish_recovery(fms, epoch=1)
    finish_recovery(fms, epoch=1)  # 같은 복구에서 또 막혀도 알림은 하나
    set_mode(fms, "NORMAL")
    finish_recovery(fms, epoch=2)
    blocked = [(e.level, e.detail) for e in events if e.code == "RECOVERY_BLOCKED"]
    assert blocked == [("ERROR", "cause=rejected epoch=1 open_trips=0"),
                       ("ERROR", "cause=rejected epoch=2 open_trips=0")]
    assert "recovery" in fms.core.dispatch_gate


# ---- 비상정지 중 모드 전환 (ES-09 R2-04 · R2-10 · Critical 2, node_bench로 진짜 노드를 돌림) ----
@pytest.fixture
def bench():
    rclpy.init(args=["--ros-args", "-p", "robots:=[pode1]", "-p", "use_order_model:=false"])
    fms = FleetManagerNode()
    try:
        yield Bench(fms, ("pode1",))
    finally:
        fms.destroy_node()
        rclpy.shutdown()


def _carrying(bench, kind=DOCK):
    """O-001을 담고 출고대로 가는 중. kind=DOCK: 출고 Dock goal을 로봇이 받아들임(결과 전),
    kind=FILL: 담기 goal이 팔 답을 기다림. 그 goal을 돌려준다."""
    if kind == DOCK:
        bench.hold_if = lambda sent: sent.kind == DOCK and sent.goal.dock_id == "OUTBOUND"
    else:
        bench.hold_if = lambda sent: sent.kind == FILL
    bench.start()
    bench.post_estop(False, 1)
    bench.post_board("RUN", {"O-001": {"A": 1}})
    bench.until(lambda: bench.keep)
    [goal] = bench.keep
    bench.accept(goal)
    bench.tick()
    assert bench.goals(MOVE) and bench.goals(DOCK)
    return goal


def _switch_to(bench, mode):
    bench.mode = mode
    bench.post_mode(mode)


def _central_and_board(bench, run_mode="RUN"):
    bench.post_central("SYNCING", "RUNNING")
    bench.tick()
    bench.post_board(run_mode)
    bench.tick()


def _switched(bench):
    return [e for e in bench.events if e.code == "MODE_SWITCHED"]


def test_switch_completes_during_estop(bench):
    fms = bench.fms
    _carrying(bench)
    _switch_to(bench, "NORMAL")
    bench.tick()
    bench.post_estop(True, 2)
    bench.tick(2)
    mark = len(bench.sent)
    bench.list_trips = []
    _central_and_board(bench)
    bench.until(lambda: _switched(bench))
    assert fms._estop.value is True                    # 해제 전에 끝남
    assert GATE_ESTOP in fms.core.dispatch_gate and fms.core.dispatch_gate == {GATE_ESTOP}
    bench.tick(10)
    assert bench.goals(since=mark) == []


def test_switch_waits_for_other_gates_during_estop(bench):
    fms = bench.fms
    _carrying(bench)
    _switch_to(bench, "NORMAL")
    bench.post_estop(True, 2)
    bench.auto_list = False                            # 열린 운반 건 목록 답이 없음: recovery가 남음
    bench.tick(3)
    _central_and_board(bench)
    bench.tick(20)
    assert "recovery" in fms.core.dispatch_gate and _switched(bench) == []
    bench.list_trips, bench.auto_list = [], True       # 되살리기가 들어가면 그때 끝남
    bench.until(lambda: _switched(bench))
    assert fms.core.dispatch_gate == {GATE_ESTOP}


def test_estop_gate_survives_switch(bench):
    fms = bench.fms
    _carrying(bench)
    bench.post_estop(True, 2)
    bench.tick(2)
    mark = len(bench.sent)
    bench.post_estop(False, 3)
    for run_mode in ("RUN", "PAUSE"):                  # 출발 모드의 판: 첫 판(버림) · PAUSE
        bench.post_board(run_mode)
        bench.tick()
    boot = fms._fleet_boot_id
    _switch_to(bench, "NORMAL")
    bench.until(lambda: fms._fleet_boot_id != boot)    # 리셋: 출발 모드의 PAUSE는 잊음(R2-10)
    bench.list_trips = []
    _central_and_board(bench, "RUN")                   # 도착 모드의 RUN만: 막음 유지
    bench.until(lambda: _switched(bench))
    bench.post_board("RUN")
    bench.tick(3)
    assert GATE_ESTOP in fms.core.dispatch_gate and bench.goals(since=mark) == []
    for run_mode in ("PAUSE", "RUN"):                  # 도착 모드에서 PAUSE → RUN이면 풂
        bench.post_board(run_mode)
        bench.tick()
    assert GATE_ESTOP not in fms.core.dispatch_gate


@pytest.mark.parametrize("first", ["estop", "mode"])
def test_switch_reset_waits_for_estop_decision(bench, first):
    """담기 답을 기다리는 중 EStop(true)와 새 SystemMode가 한 묶음에 옴(순서 둘): 리셋은 정지 판단과
    출발 세대의 HELD(ESTOP) 보고가 끝난 뒤(P14)."""
    fms = bench.fms
    fill = _carrying(bench, FILL)
    resets = spy(fms.core, "reset_orders")
    old_epoch = bench.epoch
    bench.auto_reports = False
    bench.estop = True
    if first == "estop":
        bench.post_estop(True, 2)
        _switch_to(bench, "NORMAL")
    else:
        _switch_to(bench, "NORMAL")
        bench.post_estop(True, 2)
    bench.tick()
    assert resets == [] and bench.held() == []
    assert [e.detail for e in bench.events if e.code == "MODE_SWITCH_INCOMPLETE"] == [
        "report queue not empty"]
    bench.end(fill, ok=False, status=GoalStatus.STATUS_ABORTED, reason="ESTOP")
    bench.tick()
    assert resets == [] and [(h.order_id, h.hold_reason) for h in bench.held()] == [
        ("O-001", "ESTOP")]
    bench.tick()
    trips = fms._report_clients[TRIP].requests
    assert trips and trips[-1].status == "HELD" and trips[-1].report_epoch == old_epoch
    assert resets == []
    bench.auto_reports = True                          # 답 승인 → 리셋 · Hello
    bench.list_trips = []
    bench.until(lambda: resets)
    _central_and_board(bench)
    bench.until(lambda: _switched(bench))
    assert bench.epoch == old_epoch + 1
    assert GATE_ESTOP in fms.core.dispatch_gate
    # 리셋 뒤 새 세대에서 O-001을 다시 보고하지 않는다(대기 주문 · 재시작 보류로 되돌리지 않음). 보고는 출발
    # 세대의 FILLING · HELD(ESTOP)뿐이다(다시 보내기가 있어도 같은 값이라 집합으로 본다)
    trips = fms._report_clients[TRIP].requests
    assert {(t.trip_id, t.status, t.report_epoch) for t in trips} == {
        ("O-001", "FILLING", old_epoch), ("O-001", "HELD", old_epoch)}
    assert [(r.order_id, r.status, r.hold_reason) for r in bench.reports] == [
        ("O-001", "HELD", "ESTOP")]


def test_node_writes_comm_log_to_its_file(tmp_path):
    """진짜 노드가 통신 기록을 자기 파일(시험 임시 폴더)에 만들고, 닫으면 머리 줄이 남는다 (TT-103)."""
    import json

    from fleet_manager.report_queue import COMM_NAMES

    rclpy.init(args=["--ros-args", "-p", "robots:=[pode1]"])
    fms = FleetManagerNode()
    try:
        assert fms._comm.enabled and fms._comm.path.startswith(str(tmp_path))
        assert set(fms._report_clients) == set(COMM_NAMES)   # 이름표와 클라이언트가 같은 종류
        path, name = fms._comm.path, fms.get_name()
    finally:
        fms.destroy_node()
        rclpy.shutdown()
    with open(path) as f:
        header = json.loads(f.readline())
    assert header["kind"] == "header" and header["node"] == name
