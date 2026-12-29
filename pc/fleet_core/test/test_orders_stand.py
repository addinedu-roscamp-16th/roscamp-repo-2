"""주문 코어의 RL 처리(RL 계획 2 Task 3): 보내기 · 보고 · 버튼 · 비상정지.

RL 상품(`stand_kinds`) 건은 Pode에 묶지 않고 `step_stand`가 출고 팔의 StandBox(`StandCmd`)로 보낸다.
보고의 robot은 늘 `"arm_ship"`이다([접수됨으로 되돌림]의 RECEIVED만 기존대로 `""`).
"""
import dataclasses

from fleet_core.common.commands import (
    CANCELED,
    HELD,
    HOLD_ARM_FAULT,
    HOLD_ESTOP,
    OPERATOR_ABORT,
    SHIPPED,
    TRIP_FILLING,
    TRIP_FILLING_PAUSE,
    TRIP_RECEIVED,
    DispatchCmd,
    EventOut,
    OpenTripIn,
    OrderRecord,
    ReportOrderCmd,
    ReportTripCmd,
    StandCancelCmd,
    StandCmd,
)
from fleet_core.common.params import load_params
from fleet_core.orders.orchestrator import OrderOrchestrator
from stations import STATIONS

RL_ARM = "arm_ship"
RL1 = OrderRecord("T-5", {"box_blue": 1})
RL2 = OrderRecord("T-6", {"box_blue": 1})
T1 = OrderRecord("T-1", {"A": 1})


def make(enabled=True, robots=("r1", "r2")):
    """(코어, 시계). 시계 now[0]을 바꾸면 코어의 시각이 바뀐다."""
    now = [0.0]
    params = dataclasses.replace(load_params(), stand_enabled=enabled)
    return OrderOrchestrator(STATIONS, params, list(robots), lambda: now[0]), now


def ready(orders=(RL1,), enabled=True):
    """주문판 · 세우기 노드 준비 · 바구니 준비까지 마친 코어. 출력은 비운 채."""
    o, now = make(enabled)
    o.on_order_board("RUN", list(orders))
    o.on_stand_ready(True)
    assert o.on_rl_basket_ready() == (True, "", "")
    o.take_output()
    return o, now


def stands(out):
    return [c for c in out if isinstance(c, StandCmd)]


def sent(o, now):
    """step_stand 한 번의 StandCmd 하나를 돌려준다."""
    o.step_stand(now[0])
    out = stands(o.take_output())
    assert len(out) == 1, out
    return out[0]


def reports(out):
    return [c for c in out if isinstance(c, (ReportOrderCmd, ReportTripCmd))]


def test_rl_trip_sent_when_ready():
    o, now = ready([RL1, T1])
    assert o.take_output() == []
    o.step_stand(now[0])
    out = o.take_output()
    assert stands(out) == [StandCmd("T-5", 1, "box_blue")]
    # 일반 건은 지금처럼 작업대 호출로 배차
    o2, _ = make()
    o2.on_order_board("RUN", [RL1, T1])
    assert o2.take_output() == [DispatchCmd(1, "WORK")]


def test_filling_reported_before_send():
    o, now = ready()
    o.step_stand(now[0])
    out = o.take_output()
    assert out == [ReportTripCmd("T-5", RL_ARM, TRIP_FILLING, {}, {}),
                   StandCmd("T-5", 1, "box_blue")]


def test_disabled_leaves_received():
    o, now = ready(enabled=False)
    o.step_stand(now[0])
    assert o.take_output() == []


def test_feedback_reports_nothing():
    o, now = ready()
    cmd = sent(o, now)
    o.on_stand_feedback(cmd.trip_id, cmd.attempt, "PICK")
    o.on_stand_feedback(cmd.trip_id, cmd.attempt, "STAND")
    assert o.take_output() == []


def test_not_started_resends_same_trip():
    o, now = ready([RL2, RL1])
    o.on_order_board("RUN", [RL1, RL2])
    o.take_output()
    cmd = sent(o, now)
    assert cmd == StandCmd("T-5", 1, "box_blue")
    o.on_stand_result("T-5", 1, False, "NOT_READY", "PLATE", False)
    assert o.take_output() == []
    o.step_stand(now[0])  # 재시도 대기 시작
    assert o.take_output() == []
    # 다른 RL 건이 앞에 있어도 같은 건
    o.on_order_board("RUN", [RL2, RL1])
    o.take_output()
    now[0] = 2.0
    o.step_stand(now[0])
    out = o.take_output()
    assert out == [ReportTripCmd("T-5", RL_ARM, TRIP_FILLING, {}, {}),
                   StandCmd("T-5", 2, "box_blue")]


def test_shipped_report_and_final():
    o, now = ready([RL1, RL2])
    sent(o, now)
    o.on_stand_result("T-5", 1, True, "", "", False)
    assert o.take_output() == [ReportOrderCmd("T-5", RL_ARM, SHIPPED, {"box_blue": 1}, {}, "")]
    assert "T-5" in o._final and o.shipped == 1
    o.step_stand(now[0])
    assert o.take_output() == []  # 바구니 준비 전
    o.on_rl_basket_ready()
    assert sent(o, now) == StandCmd("T-6", 2, "box_blue")


def test_shipped_outside_home_alerts_arm_error():
    o, now = ready()
    sent(o, now)
    o.on_stand_result("T-5", 1, True, "", "", True)
    assert o.take_output() == [
        ReportOrderCmd("T-5", RL_ARM, SHIPPED, {"box_blue": 1}, {}, ""),
        EventOut("ERROR", "ARM_ERROR", "stand box ended outside HOME", RL_ARM, "T-5")]


def events(out):
    return [c for c in out if isinstance(c, EventOut)]


ARM_ERR = EventOut("ERROR", "ARM_ERROR", "stand box ended outside HOME", RL_ARM, "T-5")


def test_not_started_outside_home_alerts_arm_error():
    o, now = ready()
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "LOCK_RELEASED", "PLATE", True)
    out = o.take_output()
    assert events(out) == [ARM_ERR] and reports(out) == []
    now[0] = 10.0
    o.step_stand(now[0])
    now[0] += o.params.arm_retry_wait_s + 1.0     # 첫 step_stand는 다시 보내기 대기 시각만 찍으므로 대기 뒤 한 번 더
    o.step_stand(now[0])
    assert stands(o.take_output()) == []          # 막힘: [RL 바구니 준비] 전까지 다시 보내지 않음


def test_abort_outside_home_alerts_arm_error():
    o, now = ready()
    sent(o, now)
    assert o.on_trip_command("abort_trip", "T-5", {})[0]
    o.take_output()
    o.on_stand_result("T-5", 1, False, "CANCELED", "GRIPPER", True)
    out = o.take_output()
    assert [(c.status, c.end_reason) for c in reports(out)] == [(CANCELED, OPERATOR_ABORT)]
    assert events(out) == [ARM_ERR]


def test_arm_fault_hold_outside_home_adds_no_arm_error():
    o, now = ready()
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "ARM_FAULT", "GRIPPER", True)    # HELD(ARM_FAULT) → FILL_FAILED만
    assert [e.code for e in events(o.take_output())] == ["FILL_FAILED"]


def test_pause_outside_home_alerts_arm_error():
    o, now = ready()
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "PICK_FAILED", "PLATE", True)    # PAUSE: FILL_PAUSED는 관리자 알림이 아님
    assert [e.code for e in events(o.take_output())] == ["FILL_PAUSED", "ARM_ERROR"]


def test_estop_cancel_outside_home_alerts_arm_error():
    o, now = ready()
    sent(o, now)
    o.on_estop()
    assert o.take_output() == [StandCancelCmd("T-5", 1)]
    o.on_stand_result("T-5", 1, False, "CANCELED", "GRIPPER", True)
    out = o.take_output()
    assert [(c.status, c.hold_reason) for c in reports(out)] == [(HELD, HOLD_ESTOP)]
    assert events(out) == [ARM_ERR]


def test_abort_rejected_during_timeout_cancel():
    o, now = ready()
    sent(o, now)
    now[0] = o.params.stand_timeout_s
    o.step_stand(now[0])
    assert o.take_output() == [StandCancelCmd("T-5", 1)]
    assert o.on_trip_command("abort_trip", "T-5", {}) == (
        False, "ORDER_STATE", "T-5: timed out, waiting for the arm answer")
    o.on_stand_result("T-5", 1, False, "CANCELED", "PLATE", False)
    assert [(c.status, c.hold_reason) for c in reports(o.take_output())] == [(HELD, HOLD_ARM_FAULT)]


def pause(o, now):
    sent(o, now)
    o.on_stand_feedback("T-5", 1, "PICK")
    o.on_stand_result("T-5", 1, False, "PICK_FAILED", "PLATE", True)
    return o.take_output()


def test_pause_then_resume_fill():
    o, now = ready([RL1, RL2])
    assert pause(o, now) == [
        ReportTripCmd("T-5", RL_ARM, TRIP_FILLING_PAUSE, {}, {}, "PICK_FAILED"),
        EventOut("WARN", "FILL_PAUSED", "PICK_FAILED phase=PICK box_at=PLATE", RL_ARM, "T-5"),
        ARM_ERR]
    assert o._stand.blocked
    o.step_stand(now[0])
    assert o.take_output() == []
    o.on_order_board("RUN", [RL2, RL1])
    o.take_output()
    assert o.on_trip_command("resume_fill", "T-5", {}) == (True, "", "")
    assert not o._stand.blocked
    assert sent(o, now) == StandCmd("T-5", 2, "box_blue")


def test_pause_then_mark_missing_cancels():
    o, now = ready([RL1, RL2])
    pause(o, now)
    assert o.on_trip_command("resume_fill", "T-5", {"box_blue": 2})[:2] == (False, "INVALID_REQUEST")
    assert o.on_trip_command("resume_fill", "T-5", {"box_blue": 1}) == (True, "", "")
    assert o.take_output() == [ReportOrderCmd(
        "T-5", RL_ARM, CANCELED, {}, {"box_blue": 1},
        "nothing could be placed, missing {'box_blue': 1}")]
    assert not o._stand.blocked and "T-5" in o._final
    assert sent(o, now) == StandCmd("T-6", 2, "box_blue")


def test_open_rl_trip_blocks_next():
    o, now = ready([RL1, RL2])
    pause(o, now)
    o._stand.clear_block()
    o.on_rl_basket_ready()
    o.step_stand(now[0])
    assert o.take_output() == []
    # 첫 건이 HELD여도 같다
    o, now = ready([RL1, RL2])
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "STAND_FAILED", "GRIPPER", False)
    assert [c.status for c in reports(o.take_output())] == [HELD]
    o.on_rl_basket_ready()
    o.step_stand(now[0])
    assert o.take_output() == []


def test_hold_goes_detached_and_requeue():
    o, now = ready([RL1])
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "STAND_FAILED", "GRIPPER", False)
    detail = "STAND_FAILED phase= box_at=GRIPPER"
    assert o.take_output() == [
        ReportOrderCmd("T-5", RL_ARM, HELD, {}, {"box_blue": 1}, detail, HOLD_ARM_FAULT),
        EventOut("ERROR", "FILL_FAILED", detail, RL_ARM, "T-5")]
    assert o._detached["T-5"].robot == RL_ARM
    assert o.on_trip_command("requeue_trip", "T-5", {}) == (True, "", "")
    assert o.take_output() == [ReportTripCmd("T-5", "", TRIP_RECEIVED, {}, {})]
    o.on_report_applied("T-5", "APPLIED")
    o.take_output()
    assert "T-5" not in o._detached
    assert sent(o, now) == StandCmd("T-5", 2, "box_blue")


def test_rl_hold_kept_until_applied():
    o, now = ready([RL1, RL2])
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "STAND_FAILED", "GRIPPER", False)
    o.take_output()
    assert o.on_trip_command("requeue_trip", "T-5", {})[0]
    o.take_output()
    o.on_report_applied("T-5", "LATE_REPORT")
    assert "T-5" in o._detached
    o.on_rl_basket_ready()
    o.step_stand(now[0])
    assert o.take_output() == []
    o.on_order_board("RUN", [])
    assert "T-5" in o._detached
    assert o.on_trip_command("requeue_trip", "T-5", {}) == (True, "", "")


def test_no_result_alert_is_fill_failed():
    o, now = ready()
    sent(o, now)
    now[0] = o.params.stand_timeout_s
    o.step_stand(now[0])
    assert o.take_output() == [StandCancelCmd("T-5", 1)]
    now[0] += o.params.robot_timeout_settle_s
    o.step_stand(now[0])
    out = o.take_output()
    detail = "no result phase= box_at="
    assert out == [ReportOrderCmd("T-5", RL_ARM, HELD, {}, {"box_blue": 1}, detail, HOLD_ARM_FAULT),
                   EventOut("ERROR", "FILL_FAILED", detail, RL_ARM, "T-5")]
    assert "ARM_NO_RESULT" not in [getattr(c, "code", "") for c in out]


def test_abort_running_and_paused():
    o, now = ready()
    sent(o, now)
    assert o.on_trip_command("abort_trip", "T-5", {}) == (True, "", "")
    assert o.take_output() == [StandCancelCmd("T-5", 1)]
    o.on_stand_result("T-5", 1, False, "CANCELED", "PLATE", False)
    assert o.take_output() == [ReportOrderCmd(
        "T-5", RL_ARM, CANCELED, {}, {"box_blue": 1}, "CANCELED phase= box_at=PLATE",
        end_reason=OPERATOR_ABORT)]
    assert "T-5" in o._final
    # 멈춘 건
    o, now = ready()
    pause(o, now)
    assert o.on_trip_command("abort_trip", "T-5", {}) == (True, "", "")
    assert [(c.status, c.end_reason) for c in reports(o.take_output())] == [(CANCELED, OPERATOR_ABORT)]
    assert not o._stand.blocked and "T-5" in o._final
    # 다시 보내기를 기다리는 건
    o, now = ready()
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "NOT_READY", "PLATE", False)
    assert o.on_trip_command("abort_trip", "T-5", {}) == (True, "", "")
    assert [(c.status, c.end_reason) for c in reports(o.take_output())] == [(CANCELED, OPERATOR_ABORT)]
    assert o._stand.retry_trip == ""


def test_abort_rejected_during_estop_cancel():
    o, now = ready()
    sent(o, now)
    o.on_estop()
    assert o.take_output() == [StandCancelCmd("T-5", 1)]
    assert o.on_trip_command("abort_trip", "T-5", {}) == (
        False, "ORDER_STATE", "T-5: emergency stop, waiting for the arm answer")
    o.on_stand_result("T-5", 1, False, "CANCELED", "PLATE", False)
    assert [(c.status, c.hold_reason) for c in reports(o.take_output())] == [(HELD, HOLD_ESTOP)]
    # abort 뒤 비상정지
    o, now = ready()
    sent(o, now)
    assert o.on_trip_command("abort_trip", "T-5", {})[0]
    o.on_estop()
    assert o.take_output() == [StandCancelCmd("T-5", 1)]
    o.on_stand_result("T-5", 1, False, "CANCELED", "PLATE", False)
    assert [(c.status, c.hold_reason) for c in reports(o.take_output())] == [(HELD, HOLD_ESTOP)]


def test_estop_cancels_and_holds():
    o, now = ready([RL1, RL2])
    sent(o, now)
    o.on_estop()
    assert o.take_output() == [StandCancelCmd("T-5", 1)]
    o.step_stand(now[0])
    o.on_stand_result("T-5", 1, False, "CANCELED", "PLATE", False)
    out = o.take_output()
    assert out == [ReportOrderCmd("T-5", RL_ARM, HELD, {}, {"box_blue": 1},
                                  "CANCELED phase= box_at=PLATE", HOLD_ESTOP)]
    o.on_rl_basket_ready()
    o.step_stand(now[0])
    assert o.take_output() == []


def test_estop_holds_retry_trip():
    o, now = ready([RL1, RL2])
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "NOT_READY", "PLATE", False)
    o.on_estop()
    assert o.take_output() == [ReportOrderCmd("T-5", RL_ARM, HELD, {}, {"box_blue": 1},
                                              "estop while waiting to resend", HOLD_ESTOP)]
    assert o._detached["T-5"].robot == RL_ARM
    o.on_estop_block(False)
    now[0] = 10.0
    o.step_stand(now[0])
    assert stands(o.take_output()) == []  # T-5는 보류, T-6은 S-7로 막힘
    # 멈춘 RL 건은 비상정지 뒤에도 FILLING_PAUSE 그대로
    o, now = ready()
    pause(o, now)
    o.on_estop()
    assert o.take_output() == []
    assert "T-5" in o._stand_paused and "T-5" not in o._detached


def test_estop_hold_not_basket_check():
    o, now = ready()
    sent(o, now)
    o.on_estop()
    o.on_stand_result("T-5", 1, False, "CANCELED", "PLATE", False)
    assert o._detached["T-5"].reason == HOLD_ESTOP
    assert RL_ARM not in o.estop_hold_robots()


def restart_hold():
    return OpenTripIn("T-5", HELD, "FLEET_RESTART", RL_ARM, {"box_blue": 1}, {}, {})


def test_restart_hold_requeue():
    o, now = make()
    o.on_order_board("RUN", [RL1])
    o.on_recover(frozenset({"T-5"}), (restart_hold(),))
    o.on_stand_ready(True)
    o.take_output()
    assert o._detached["T-5"].robot == RL_ARM
    assert o.on_trip_command("requeue_trip", "T-5", {}) == (True, "", "")
    assert o.take_output() == [ReportTripCmd("T-5", "", TRIP_RECEIVED, {}, {})]
    o.on_report_applied("T-5", "APPLIED")
    o.step_stand(now[0])
    assert stands(o.take_output()) == []  # 바구니 준비 전
    o.on_rl_basket_ready()
    assert sent(o, now).trip_id == "T-5"


def test_restart_after_send():
    o, now = ready([RL1, RL2])
    o.step_stand(now[0])
    assert reports(o.take_output()) == [ReportTripCmd("T-5", RL_ARM, TRIP_FILLING, {}, {})]
    # 관제가 다시 켜짐: 새 코어, 브리지 Hello가 FILLING을 HELD(FLEET_RESTART)로 바꿈
    o, now = make()
    o.on_order_board("RUN", [RL1, RL2])
    o.on_recover(frozenset({"T-5", "T-6"}), (
        restart_hold(), OpenTripIn("T-6", TRIP_RECEIVED, "", "", {"box_blue": 1}, {}, {})))
    o.on_stand_ready(True)
    o.take_output()
    o.step_stand(now[0])
    assert o.take_output() == []  # 바구니 모름
    assert not o._stand.basket


def test_recover_list_not_candidates():
    o, now = make()
    o.on_order_board("RUN", [T1])
    o.on_recover(frozenset({"T-1"}), (
        OpenTripIn("T-1", TRIP_RECEIVED, "", "", {"A": 1}, {}, {}),
        OpenTripIn("T-5", TRIP_RECEIVED, "", "", {"box_blue": 1}, {}, {})))
    o.on_stand_ready(True)
    o.on_rl_basket_ready()
    o.take_output()
    o.step_stand(now[0])
    assert stands(o.take_output()) == []
    o.on_order_board("RUN", [T1, RL1])
    o.take_output()
    assert sent(o, now).trip_id == "T-5"


def test_mode_switch_waits_and_reset():
    o, now = ready([RL1, RL2])
    sent(o, now)
    assert o.stand_busy()
    o.on_reset()
    o.take_output()
    assert not o.stand_busy() and o._stand.retry_trip == "" and not o._stand_paused
    o.on_stand_result("T-5", 1, True, "", "", False)  # 리셋 전 attempt의 늦은 결과
    assert o.take_output() == [] and "T-5" not in o._final
    # 멈춘 건 · 다시 보내기를 기다리는 건도 비움
    o, now = ready([RL1])
    pause(o, now)
    o.on_reset()
    assert not o._stand_paused
    o, now = ready([RL1])
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "NOT_READY", "PLATE", False)
    o.on_reset()
    assert o._stand.retry_trip == ""


def test_board_drop_keeps_paused_rl_trip():
    # 주문판이 한 번 비어 와도 멈춘 건은 남음: [담기 재개] 없이 다시 보내지 않고 S-7도 그대로
    o, now = ready([RL1, RL2])
    pause(o, now)
    o.on_order_board("RUN", [])
    o.on_order_board("RUN", [RL1, RL2])
    o.on_rl_basket_ready()
    o.take_output()
    o.step_stand(now[0])
    assert o.take_output() == []
    assert o.on_trip_command("resume_fill", "T-5", {}) == (True, "", "")
    assert sent(o, now) == StandCmd("T-5", 2, "box_blue")
    o.on_stand_result("T-5", 2, True, "", "BASKET", False)
    assert reports(o.take_output()) == [
        ReportOrderCmd("T-5", RL_ARM, SHIPPED, {"box_blue": 1}, {}, "")]


def test_board_drop_keeps_retry_trip():
    o, now = ready([RL1, RL2])
    sent(o, now)
    o.on_stand_result("T-5", 1, False, "NOT_READY", "PLATE", False)
    o.step_stand(now[0])  # 재시도 대기를 세기 시작
    now[0] += o.params.arm_retry_wait_s
    o.on_order_board("RUN", [])
    o.step_stand(now[0])
    assert o.take_output() == []
    # 기다리는 건이 빠진 주문판: 다른 RL 건을 대신 보내지 않음(S-7)
    o.on_order_board("RUN", [RL2])
    o.take_output()
    o.step_stand(now[0])
    assert o.take_output() == []
    o.on_order_board("RUN", [RL2, RL1])
    o.take_output()
    assert sent(o, now) == StandCmd("T-5", 2, "box_blue")


def test_abort_then_no_result_holds():
    # [강제 종료] 뒤 결과를 잃으면 상자가 바구니에 들었는지 모름: 취소가 아니라 보류
    o, now = ready([RL1, RL2])
    sent(o, now)
    assert o.on_trip_command("abort_trip", "T-5", {}) == (True, "", "")
    o.take_output()
    o.on_stand_result("T-5", 1, False, "NO_RESULT", "", False)
    detail = "no result phase= box_at="
    assert o.take_output() == [
        ReportOrderCmd("T-5", RL_ARM, HELD, {}, {"box_blue": 1}, detail, HOLD_ARM_FAULT),
        EventOut("ERROR", "FILL_FAILED", detail, RL_ARM, "T-5")]
    assert "T-5" not in o._final
    o.step_stand(now[0])
    assert o.take_output() == []  # S-7


def test_estop_then_no_result_holds_estop():
    o, now = ready()
    sent(o, now)
    o.on_estop()
    o.take_output()
    o.on_stand_result("T-5", 1, False, "NO_RESULT", "", False)
    assert [(c.status, c.hold_reason) for c in reports(o.take_output())] == [(HELD, HOLD_ESTOP)]
