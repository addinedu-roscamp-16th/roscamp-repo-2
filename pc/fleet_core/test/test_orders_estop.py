"""비상정지 주문 코어 (ES-04 · ES-09, TT-120 계획 v0.4 Task 2).

전역 막음(`on_estop_block`), 정지에 걸린 운반 건의 `HELD(ESTOP)` 한 번(`on_estop` · `_judge_estop`),
정지에 걸린 로봇의 팔 답(`_estop_report`), 늦은 결과(P11 · P13), 정지 중 관리자 조작.
"""
import pytest
from core_helpers import codes
from fleet_core.common.commands import (
    CANCELED,
    FORCE_NOT_HELD,
    FORCE_UNKNOWN_ORDER,
    FORCED_PARTIAL,
    GATE_ESTOP,
    HELD,
    PARTIAL,
    REJECT_ORDER_STATE,
    SHIPPED,
    TRIP_FILLING_PAUSE,
    TRIP_RECEIVED,
    ArmDropCmd,
    ArmFailedCmd,
    ArmFault,
    ArmFillCmd,
    ArmFillPaused,
    ArmFillPlaced,
    ArmFillProgress,
    ArmFillResult,
    ArmLate,
    ArmLost,
    ArmResetCmd,
    ArmStationBlocked,
    ArmSwapCmd,
    ArmSwapResult,
    CancelDispatchCmd,
    DispatchCmd,
    ManualShipReleaseCmd,
    OrderRecord,
    ReleaseCmd,
    ReportOrderCmd,
    ReportTripCmd,
)
from test_orders_detached import removed_hold
from test_orders_fill_ship import T1, at_outbound, bound, filling, make
from test_orders_force_ship_removed import fault_while_filling

A2 = OrderRecord("T-1", {"A": 2})
AB = OrderRecord("T-1", {"A": 2, "B": 1})


def holds(out, reason="ESTOP"):
    return [c for c in out if isinstance(c, ReportOrderCmd) and c.status == HELD
            and c.hold_reason == reason]


def finals(out):
    return [c for c in out if isinstance(c, ReportOrderCmd)
            and c.status in (SHIPPED, PARTIAL, CANCELED)]


def reports(out):
    return [c for c in out if isinstance(c, (ReportOrderCmd, ReportTripCmd))]


def of(out, *kinds):
    return [c for c in out if isinstance(c, kinds)]


def asking_swap():
    """출고대에 닿아 교환을 물은 코어(asked swap)."""
    o, _ = at_outbound()
    o.step("r1")
    assert o.take_output() == [ArmSwapCmd("r1", "OUTBOUND", "T-1", True, True)]
    assert o._robots["r1"].asked == "swap"
    return o


# ---- on_estop: 진행 중 운반 건을 떨어진 HELD(ESTOP) 보류로 한 번 ----
def test_on_estop_holds_transit_once():
    o = bound(make(), A2)
    o.step("r1")
    o.on_arm_report(ArmFillResult("r1", True, {"A": 2}))
    o.step("r1")  # 남은 것이 없어 출고 호출
    o.take_output()
    rec = o._robots["r1"]
    assert rec.asked == "" and rec.outbound_goal is not None and rec.basket == "FULL"
    o.on_estop()
    out = o.take_output()
    assert holds(out) == [ReportOrderCmd("T-1", "r1", HELD, {"A": 2}, {}, "estop", "ESTOP")]
    assert rec.order is None and rec.basket == "NONE" and rec.outbound_goal is None
    assert rec.stage == "" and rec.estop_caught
    assert o._detached["T-1"].reason == "ESTOP"
    o.on_estop()
    assert reports(o.take_output()) == []


def test_on_estop_holds_bound_nothing_placed():
    o = bound(make(), A2)
    rec = o._robots["r1"]
    assert rec.stage == "FILLING" and rec.asked == ""
    o.on_estop()
    out = o.take_output()
    assert holds(out) == [ReportOrderCmd("T-1", "r1", HELD, {}, {"A": 2}, "estop", "ESTOP")]
    assert "ORDER_REQUEUED" not in codes(out)
    assert not [c for c in out if isinstance(c, ReportTripCmd) and c.status == TRIP_RECEIVED]
    assert "T-1" not in [w.order_id for w in o._waiting_orders()]


def test_on_estop_paused_fill_drops_and_holds():
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "PICK_FAILED"))
    o.on_arm_report(ArmFillPaused("r1", "workcell", "PICK_FAILED", "pick failed"))
    o.take_output()
    rec = o._robots["r1"]
    assert rec.asked == "paused"
    o.on_estop()
    out = o.take_output()
    assert of(out, ArmDropCmd) == [ArmDropCmd("r1", True, "T-1", rec.bound)]
    assert holds(out) == [ReportOrderCmd("T-1", "r1", HELD, {"A": 1}, {"A": 1}, "estop", "ESTOP")]
    assert rec.asked == ""


def test_on_estop_converts_arm_fault_hold():
    o = fault_while_filling(progress={"A": 1})
    rec = o._robots["r1"]
    assert rec.asked == "" and o._holds["T-1"] == ("r1", "ARM_FAULT")
    o.on_estop()
    out = o.take_output()
    assert holds(out) == [ReportOrderCmd("T-1", "r1", HELD, {"A": 1}, {"A": 1}, "estop", "ESTOP")]
    assert holds(out, "ARM_FAULT") == []
    assert "T-1" not in o._holds and rec.held == ""


def test_on_estop_waits_for_fill_answer():
    o = bound(make(), AB)
    o.step("r1")
    assert of(o.take_output(), ArmFillCmd)
    rec = o._robots["r1"]
    assert rec.asked == "fill"
    o.on_estop()
    assert o.take_output() == []
    assert o.order_of("r1") == "T-1"  # 팔 답을 기다림
    o.on_arm_report(ArmFillResult("r1", False, {"A": 2}, "ESTOP", uncertain={"B": 1}))
    out = o.take_output()
    assert holds(out) == [ReportOrderCmd("T-1", "r1", HELD, {"A": 2}, {"B": 1}, "estop", "ESTOP")]
    assert not of(out, ArmFailedCmd, ArmFillCmd)
    assert o._detached["T-1"].uncertain == {"B": 1}


def test_on_estop_waits_for_swap_answer():
    o = asking_swap()
    o.on_estop()
    assert o.take_output() == []
    o.on_arm_report(ArmSwapResult("r1", True, False, reason="ESTOP"))
    out = o.take_output()
    assert len(holds(out)) == 1 and finals(out) == []
    # 팔 작업 층은 교환 ESTOP 뒤에도 r.last를 남겨 두므로 ArmFailedCmd를 내면 재시도가 된다(Task 1)
    assert not of(out, ArmFailedCmd, ArmResetCmd, ReleaseCmd)
    assert o._robots["r1"].basket == "NONE"


def test_estop_fill_placed_while_waiting_drops_and_holds():
    o = filling(A2)
    o.on_estop()
    o.on_arm_report(ArmFillPlaced("r1", {"A": 1}))
    out = o.take_output()
    rec = o._robots["r1"]
    assert of(out, ArmDropCmd) == [ArmDropCmd("r1", True, "T-1", rec.bound)]
    assert holds(out) == [ReportOrderCmd("T-1", "r1", HELD, {"A": 1}, {"A": 1}, "estop", "ESTOP")]
    assert rec.asked == ""


def test_estop_result_before_estop_signal():
    o = filling(A2)
    assert o._robots["r1"].asked == "fill"
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "ESTOP"))
    out = o.take_output()
    assert holds(out, "ARM_FAULT") == [] and "T-1" not in o._holds
    assert not of(out, ArmFailedCmd)
    assert len(holds(out)) == 1 and o._robots["r1"].estop_caught
    o.on_estop()
    assert reports(o.take_output()) == []
    # 교환도 같다
    o = asking_swap()
    o.on_arm_report(ArmSwapResult("r1", True, False, reason="ESTOP"))
    out = o.take_output()
    assert finals(out) == [] and len(holds(out)) == 1
    assert not of(out, ArmFailedCmd, ArmResetCmd, ReleaseCmd)
    o.on_estop()
    assert reports(o.take_output()) == []


def test_late_normal_swap_after_release_does_not_ship():
    o = asking_swap()
    o.on_order_board("RUN", [T1])
    o.take_output()
    o.on_estop()
    o.on_estop_block(False)
    o.on_order_board("PAUSE", [T1])
    o.on_order_board("RUN", [T1])
    out = o.take_output()
    o.on_arm_report(ArmSwapResult("r1", True, True))  # 사유 없는 보통 결과
    out += o.take_output()
    assert finals(out) == [] and len(holds(out)) == 1
    assert not of(out, ArmResetCmd, ReleaseCmd, ArmFailedCmd)
    assert o._robots["r1"].basket == "NONE"


def test_arm_lost_after_release_is_estop_not_arm_fault():
    o = filling(A2)
    assert o._robots["r1"].asked == "fill"
    o.on_estop()
    o.on_estop_block(False)
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "never reported"))
    out = o.take_output()
    assert len(holds(out)) == 1 and holds(out, "ARM_FAULT") == []
    assert o._robots["r1"].held == "" and "T-1" not in o._holds


# ---- 잃은 결과는 기다리지 않고, 늦은 결과는 수량만 (결정 2, P2 · P11 · P13) ----
@pytest.mark.parametrize("late, want", [({"A": 1}, 1), ({"A": 2}, 2)])
def test_on_estop_arm_result_lost(late, want):
    o = filling(A2)
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.take_output()
    assert o._robots["r1"].asked == "fill"
    o.on_estop()
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "never reported"))
    out = o.take_output()
    assert holds(out) == [ReportOrderCmd("T-1", "r1", HELD, {"A": 1}, {"A": 1}, "estop", "ESTOP")]
    assert not of(out, ArmFillCmd, ArmSwapCmd, DispatchCmd) and finals(out) == []
    o.on_arm_report(ArmLate(9, "fill", placed=late))
    out = o.take_output()
    assert [c.placed["A"] for c in holds(out)] == [want]
    assert holds(out)[0].detail == "estop late arm result"
    assert codes(out) == ["ARM_LATE_RESULT"] and finals(out) == []
    assert not of(out, DispatchCmd, ReleaseCmd)
    assert o._detached["T-1"].placed == {"A": want}


def test_late_swap_of_an_estop_hold_does_not_ship():
    o = asking_swap()
    o.on_estop()
    o.on_arm_report(ArmLost("r1", 9, "arm", "swap"))
    o.on_arm_report(ArmFault("r1", "swap", "arm", "never reported"))
    assert len(holds(o.take_output())) == 1
    o.on_arm_report(ArmLate(9, "swap", took_full=True, put_empty_done=True))
    out = o.take_output()
    assert codes(out) == ["ARM_LATE_RESULT"] and reports(out) == []
    assert not of(out, ArmResetCmd, ReleaseCmd, DispatchCmd)
    assert o._robots["r1"].basket == "NONE" and "T-1" in o._detached


def test_late_fill_while_a_button_report_waits_is_not_reported_again():
    o = filling(A2)
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_estop()
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "never reported"))
    assert o.on_force_ship("T-1") == (True, "")
    o.take_output()
    assert o._detached["T-1"].pending == PARTIAL
    o.on_arm_report(ArmLate(9, "fill", placed={"A": 2}))
    out = o.take_output()
    assert reports(out) == [] and codes(out) == ["ARM_LATE_RESULT"]


# ---- P13: 격리 길(C-02)도 늦은 담기 결과가 옮긴 진행 수를 대체 ----
@pytest.mark.parametrize("late, want", [({"A": 1}, 1), ({"A": 3}, 3)])
def test_isolated_late_fill_replaces_moved_progress(late, want):
    o = filling(OrderRecord("T-1", {"A": 3}))
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "never reported"))
    o.take_output()
    assert o.order_of("r1") == "T-1"  # 늦은 결과를 기다림
    o.on_arm_report(ArmLate(9, "fill", placed=late))
    out = o.take_output()
    assert [c.placed for c in holds(out, "ROBOT_FAULT")] == [{"A": want}]
    assert o._detached["T-1"].placed == {"A": want}


def test_isolated_late_fill_smaller_than_progress_follows_the_result():
    # 진행 수를 결과를 잃을 때 옮긴 경우(격리 전 ArmFault): 결과 0이면 0
    o = filling(A2)
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "never reported"))
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.take_output()
    assert o._robots["r1"].order.placed == {"A": 1}
    o.on_arm_report(ArmLate(9, "fill", placed={"A": 0}))
    out = o.take_output()
    assert [c.placed for c in holds(out, "ROBOT_FAULT")] == [{"A": 0}]
    # 진행 수를 아직 옮기지 않은 경우(격리 뒤 잃음): 결과 0이면 담은 것이 없어 되돌림
    o = filling(A2)
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "never reported"))
    o.take_output()
    o.on_arm_report(ArmLate(9, "fill", placed={"A": 0}))
    out = o.take_output()
    assert holds(out, "ROBOT_FAULT") == [] and "ORDER_REQUEUED" in codes(out)


def test_isolated_late_fill_two_items_and_uncertain():
    o = filling(OrderRecord("T-1", {"A": 1, "B": 3}))  # 바구니 용량 4
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.on_arm_report(ArmFillProgress("r1", {"A": 1, "B": 2}))
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "never reported"))
    o.take_output()
    o.on_arm_report(ArmLate(9, "fill", placed={"A": 1, "B": 3}, uncertain={"A": 1}))
    out = o.take_output()
    assert [c.placed for c in holds(out, "ROBOT_FAULT")] == [{"A": 1, "B": 3}]
    assert o._detached["T-1"].uncertain == {"A": 1}


# ---- 건드리지 않는 것 (설계 5-1 4번) ----
def test_on_estop_leaves_isolated_parked_received_manual():
    # 격리 Pode: 격리 판단 그대로
    o = filling(A2)
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.take_output()
    o.on_estop()
    assert reports(o.take_output()) == [] and not o._robots["r1"].estop_caught
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "PICK_FAILED"))
    out = o.take_output()
    assert len(holds(out, "ROBOT_FAULT")) == 1 and holds(out) == []
    # 재배정 대기
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {}, "RECOGNITION_ERROR"))
    o.on_arm_report(ArmFillPaused("r1", "workcell", "RECOGNITION_ERROR", "short"))
    o.take_output()
    assert "T-1" in o._parked
    o.on_estop()
    assert reports(o.take_output()) == [] and "T-1" in o._parked
    assert not o._robots["r1"].estop_caught and o._robots["r1"].basket == "EMPTY"
    # 접수됨
    o = make()
    o.on_order_board("RUN", [T1])
    o.take_output()
    o.on_estop()
    assert reports(o.take_output()) == []
    assert [w.order_id for w in o._waiting_orders()] == ["T-1"]
    # 수동 출고 대기
    o, _ = at_outbound()
    assert o.on_manual_ship("r1")[0]
    o.take_output()
    o.on_estop()
    assert reports(o.take_output()) == [] and not o._robots["r1"].estop_caught
    assert "r1" in o._manual


def test_isolated_swap_result_with_estop_reason_does_not_ship():
    # 격리된 Pode의 교환 결과가 사유 ESTOP이면 took_full이어도 자동 출고하지 않는다 (최종 리뷰 2 M-1)
    o, _ = at_outbound()
    o.step("r1")
    o.take_output()
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.take_output()
    o.on_arm_report(ArmSwapResult("r1", True, False, "ESTOP"))
    out = o.take_output()
    assert [(c.status, c.hold_reason) for c in reports(out)] == [(HELD, "ROBOT_FAULT")]  # 출고 아님


# ---- 전역 막음 · 배정 닫힘 (Important 6) ----
def test_estop_gate_withdraws_calls_and_arrival_does_not_bind():
    o = make()
    o.on_order_board("RUN", [T1])
    assert o.take_output() == [DispatchCmd(1, "WORK")]
    o.on_estop_block(True)
    o.on_dispatch_gate(frozenset({GATE_ESTOP}))
    assert o.take_output() == [CancelDispatchCmd(1)]
    o.on_dispatch_result(1, True, "r1")
    out = o.take_output()
    assert out == [ReleaseCmd("r1")]
    assert "ORDER_BOUND" not in codes(out) and o.order_of("r1") == ""
    for _ in range(3):
        o.step("r1")
        o.step("r2")
    assert not of(o.take_output(), DispatchCmd)
    o.on_dispatch_gate(frozenset())
    o.on_estop_block(False)
    out = o.take_output()
    assert out == [DispatchCmd(2, "WORK")]
    o.on_dispatch_result(2, True, "r1")
    out = o.take_output()
    assert "ORDER_BOUND" in codes(out) and o.order_of("r1") == "T-1"


def test_estop_block_step_sends_nothing():
    # 묶인 주문(첫 담기 전)
    o = bound(make(), A2)
    o.on_estop_block(True)
    o.step("r1")
    assert o.take_output() == [] and o.order_of("r1") == "T-1"
    o.on_estop_block(False)
    o.step("r1")
    assert of(o.take_output(), ArmFillCmd)
    # 출고대에 닿아 교환 전
    o, _ = at_outbound()
    o.on_estop_block(True)
    o.step("r1")
    assert o.take_output() == []
    o.on_estop_block(False)
    o.step("r1")
    assert of(o.take_output(), ArmSwapCmd)
    # 빈 바구니 받기
    o = make()
    o._robots["r1"].basket = "NONE"
    o.on_estop_block(True)
    o.step("r1")
    assert o.take_output() == []
    o.on_estop_block(False)
    o.step("r1")
    assert [c.station_id for c in of(o.take_output(), DispatchCmd)] == ["OUTBOUND"]


# ---- 정지 중 관리자 조작 (Important 3) ----
def test_trip_commands_refused_while_estop_waits_for_arm():
    o = filling(A2)
    o.on_arm_report(ArmStationBlocked(o._work, "workcell state unknown"))
    o.take_output()
    assert o._robots["r1"].asked == "fill"
    o.on_estop()
    o.take_output()
    for command in ("force_partial", "abort_trip"):
        ok, code, why = o.on_trip_command(command, "T-1", {})
        assert (ok, code) == (False, REJECT_ORDER_STATE)
        assert why == "T-1: r1 emergency stop, waiting for the arm answer"
        out = o.take_output()
        assert out == []
        assert o._robots["r1"].asked == "fill" and o.order_of("r1") == "T-1"
    assert o.on_force_ship("T-1") == (False, FORCE_NOT_HELD)
    assert o.take_output() == []
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "ESTOP"))
    assert len(holds(o.take_output())) == 1
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    out = o.take_output()
    assert [(c.status, c.end_reason) for c in out] == [(PARTIAL, FORCED_PARTIAL)]


def test_trip_command_refusal_sends_no_filling_pause():
    o = filling(A2)
    o.on_estop()
    assert o.on_trip_command("force_partial", "T-1", {})[:2] == (False, "ORDER_STATE")
    out = o.take_output()
    assert not [c for c in out if isinstance(c, ReportTripCmd) and c.status == TRIP_FILLING_PAUSE]
    assert "T-1" not in o._parked


def test_remove_during_estop_wait_holds_estop():
    o = filling(A2)
    rec = o._robots["r1"]
    bound_no = rec.bound
    assert rec.asked == "fill"
    o.on_estop()
    o.take_output()
    o.on_robot_removed("r1")
    out = o.take_output()
    assert of(out, ArmDropCmd) == [ArmDropCmd("r1", False, "T-1", bound_no)]
    assert holds(out) == [ReportOrderCmd("T-1", "r1", HELD, {}, {"A": 2}, "estop", "ESTOP")]
    assert holds(out, "ROBOT_FAULT") == [] and "ORDER_REQUEUED" not in codes(out)
    assert not [c for c in out if isinstance(c, ReportTripCmd) and c.status == TRIP_RECEIVED]
    assert not rec.estop_caught
    o.on_arm_report(ArmFillResult("r1", True, {"A": 2}))
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "ESTOP"))
    assert reports(o.take_output()) == [] and not rec.estop_caught
    # 순서 바꿈: 팔 답 먼저
    o = filling(A2)
    o.on_estop()
    o.on_arm_report(ArmFillResult("r1", False, {}, "ESTOP"))
    assert len(holds(o.take_output())) == 1
    o.on_robot_removed("r1")
    assert reports(o.take_output()) == []
    assert o._detached["T-1"].reason == "ESTOP" and not o._robots["r1"].estop_caught


def test_manual_ship_refused_for_estop_robot():
    why = "r1: emergency stop hold, clear it with the hold buttons and reinstate"
    # 판단 전(교환 답을 기다림)
    o = asking_swap()
    o.on_estop()
    o.take_output()
    assert o.on_manual_ship("r1") == (False, "ORDER_STATE", why)
    assert o.take_output() == [] and "r1" not in o._manual
    assert o._robots["r1"].basket == "FULL" and o._robots["r1"].asked == "swap"
    # 판단 뒤
    o.on_arm_report(ArmSwapResult("r1", True, False, reason="ESTOP"))
    o.take_output()
    assert o.on_manual_ship("r1") == (False, "ORDER_STATE", why)
    out = o.take_output()
    assert not of(out, ManualShipReleaseCmd) and out == []
    assert o._robots["r1"].basket == "NONE" and "r1" not in o._manual
    # 정지에 걸리지 않은 쉬던 Pode는 지금 결과 그대로(대조)
    assert not o._robots["r2"].estop_caught
    assert o.on_manual_ship("r2") == (True, "", "no order")
    assert o.take_output() == [ManualShipReleaseCmd("r2", "", "")]


# ---- 리뷰 Minor 1 · 2 ----
def test_result_before_estop_signal_does_not_fetch_a_basket():
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "ESTOP"))
    assert len(holds(o.take_output())) == 1
    rec = o._robots["r1"]
    assert rec.basket == "NONE" and rec.estop_caught and not o._estop_block
    o.step("r1")  # 정지 신호(on_estop) 전의 틈
    assert not of(o.take_output(), DispatchCmd)
    assert rec.estop_caught and rec.outbound_goal is None
    # 정지 신호 뒤 실제로 풀면 판단이 끝난 Pode는 빈 바구니를 받으러 간다(설계 한계 6)
    o.on_estop()
    o.on_estop_block(False)
    o.step("r1")
    assert [c.station_id for c in of(o.take_output(), DispatchCmd)] == ["OUTBOUND"]
    assert not rec.estop_caught


def test_release_lets_a_judged_pode_fetch_an_empty_basket():
    o, _ = at_outbound()  # 교환을 묻기 전: 정지가 바로 판단함
    o.on_estop()
    o.take_output()
    rec = o._robots["r1"]
    assert rec.estop_caught and rec.basket == "NONE" and o.order_of("r1") == ""
    o.on_estop_block(True)  # 값 모름 · 해제 뒤 PAUSE도 막음
    o.step("r1")
    assert o.take_output() == [] and rec.estop_caught
    o.on_estop_block(False)
    assert not rec.estop_caught
    o.step("r1")
    assert [c.station_id for c in of(o.take_output(), DispatchCmd)] == ["OUTBOUND"]


def test_release_keeps_estop_caught_while_waiting_for_the_arm():
    for o in (filling(A2), asking_swap()):
        o.on_estop()
        o.on_estop_block(False)
        assert o._robots["r1"].estop_caught and o._robots["r1"].asked in ("fill", "swap")


@pytest.mark.parametrize("took_full", [True, False])
def test_an_unasked_estop_swap_result_does_nothing(took_full):
    o, _ = at_outbound()  # 교환을 아직 묻지 않음(asked "")
    rec = o._robots["r1"]
    assert rec.asked == "" and rec.basket == "FULL"
    o.on_arm_report(ArmSwapResult("r1", took_full, False, reason="ESTOP"))
    out = o.take_output()
    assert finals(out) == [] and not of(out, ArmFailedCmd, ReleaseCmd, ArmResetCmd)
    assert rec.basket == "FULL" and not rec.estop_caught and o.order_of("r1") == "T-1"


# ---- ESTOP 보류의 규칙: 확정 수만 세고 되살린 보류처럼 둔다 (R2-09, Task 3) ----
def estop_hold(placed=None, uncertain=None, order=A2):
    """담기 답이 ESTOP으로 와 판단이 끝난 떨어진 ESTOP 보류. 출력은 비운다."""
    o = filling(order)
    o.on_estop()
    o.on_arm_report(ArmFillResult("r1", False, dict(placed or {}), "ESTOP",
                                  uncertain=dict(uncertain or {})))
    o.take_output()
    assert o._detached["T-1"].reason == "ESTOP" and o.order_of("r1") == ""
    return o


def only_reports(out):
    """버튼은 보고만 낸다: 로봇 · 팔 명령이 없다."""
    return all(isinstance(c, (ReportOrderCmd, ReportTripCmd)) for c in out)


def test_estop_hold_counts_confirmed_placed_only():
    o = estop_hold(placed={"A": 0}, uncertain={"A": 1})
    h = o._detached["T-1"]
    assert (h.placed, h.uncertain) == ({"A": 0}, {"A": 1})
    assert o.on_trip_command("force_partial", "T-1", {})[:2] == (False, REJECT_ORDER_STATE)
    assert o.on_force_ship("T-1") == (False, REJECT_ORDER_STATE)
    assert o.take_output() == []
    assert o.on_trip_command("requeue_trip", "T-1", {}) == (True, "", "")
    out = o.take_output()
    assert out == [ReportTripCmd("T-1", "", TRIP_RECEIVED, {}, {})]
    # 같은 꼴의 ROBOT_FAULT 보류는 지금처럼 uncertain까지 센다(대조)
    o = removed_hold(placed={"A": 0}, uncertain={"A": 1})
    assert o._detached["T-1"].reason == "ROBOT_FAULT"
    assert o.on_trip_command("requeue_trip", "T-1", {})[:2] == (False, REJECT_ORDER_STATE)
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    assert [c.status for c in finals(o.take_output())] == [PARTIAL]


@pytest.mark.parametrize("placed, status", [({"A": 2}, SHIPPED), ({"A": 1}, PARTIAL)])
def test_estop_hold_buttons_force_ship_with_placed(placed, status):
    # (가) 담은 수 1 이상 → force_ship 받음
    o = estop_hold(placed=placed)
    assert o.on_force_ship("T-1") == (True, "")
    out = o.take_output()
    rest = {"A": 2 - placed["A"]} if placed["A"] < 2 else {}
    assert out == [ReportOrderCmd("T-1", "r1", status, placed, rest, "force_ship")]
    assert only_reports(out)


def test_estop_hold_buttons():
    # (나) 담은 수 1 이상 → force_partial 받음(PARTIAL, FORCED_PARTIAL)
    o = estop_hold(placed={"A": 1})
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    out = o.take_output()
    assert out == [ReportOrderCmd("T-1", "r1", PARTIAL, {"A": 1}, {"A": 1}, "force_partial",
                                  end_reason=FORCED_PARTIAL)]
    # (바) 받은 뒤 답 전(pending)에 다른 버튼 → ORDER_STATE
    assert o._detached["T-1"].pending == PARTIAL
    assert o.on_force_ship("T-1") == (False, REJECT_ORDER_STATE)
    assert o.on_trip_command("requeue_trip", "T-1", {})[:2] == (False, REJECT_ORDER_STATE)
    assert o.on_trip_command("force_partial", "T-1", {})[:2] == (False, REJECT_ORDER_STATE)
    assert o.take_output() == []
    # (다) 0 → requeue_trip 받음(RECEIVED)
    o = estop_hold()
    assert o.on_trip_command("requeue_trip", "T-1", {}) == (True, "", "")
    out = o.take_output()
    assert out == [ReportTripCmd("T-1", "", TRIP_RECEIVED, {}, {})] and only_reports(out)
    # (라) 0 → force_ship ORDER_STATE(Q6: 담은 것이 없음)
    o = estop_hold()
    assert o.on_force_ship("T-1") == (False, REJECT_ORDER_STATE)
    assert o.on_trip_command("force_partial", "T-1", {})[:2] == (False, REJECT_ORDER_STATE)
    assert o.take_output() == []
    # (마) 1 이상 → requeue_trip ORDER_STATE
    o = estop_hold(placed={"A": 1})
    assert o.on_trip_command("requeue_trip", "T-1", {})[:2] == (False, REJECT_ORDER_STATE)
    assert o.take_output() == [] and o._detached["T-1"].pending == ""


def test_abort_trip_on_estop_hold():
    o = estop_hold(placed={"A": 1})
    h = o._detached["T-1"]
    # 주문판에 그 id가 있으면 NOT_HELD(떨어진 보류 길은 force_partial · requeue_trip만)
    assert o.on_trip_command("abort_trip", "T-1", {})[:2] == (False, FORCE_NOT_HELD)
    assert o._detached["T-1"] is h and o.take_output() == []
    # 주문판에서 빠졌으면 UNKNOWN_ORDER. 보류는 그대로 남는다
    o.on_order_board("RUN", [])
    o.take_output()
    assert o.on_trip_command("abort_trip", "T-1", {})[:2] == (False, FORCE_UNKNOWN_ORDER)
    assert o._detached["T-1"] is h and o.take_output() == []


def test_estop_hold_late_report_keeps_hold():
    o = estop_hold(placed={"A": 1})
    assert o.on_force_ship("T-1") == (True, "")
    o.take_output()
    o.on_report_applied("T-1", "LATE_REPORT")
    h = o._detached["T-1"]
    assert h.pending == "" and "T-1" not in o._final and o.shipped == 0
    assert o.has_revived_hold("r1")
    assert o.on_force_ship("T-1") == (True, "")  # 보류 유지: 다시 누를 수 있음
    o.on_report_applied("T-1", "APPLIED")
    assert "T-1" not in o._detached and "T-1" in o._final and o.shipped == 1
    assert not o.has_revived_hold("r1")
    # ROBOT_FAULT 보류는 지금처럼 어느 답이든 푼다(대조)
    o = removed_hold(placed={"A": 1})
    assert o.on_force_ship("T-1") == (True, "")
    o.on_report_applied("T-1", "LATE_REPORT")
    assert "T-1" not in o._detached and "T-1" in o._final


def test_estop_hold_survives_board_without_it():
    o = estop_hold(placed={"A": 1})
    h = o._detached["T-1"]
    o.on_order_board("RUN", [])
    assert o._detached["T-1"] is h and o.has_revived_hold("r1")
    o.on_order_board("RUN", [A2])  # 다시 들어와도 새 주문으로 묶이지 않는다
    assert o._detached["T-1"] is h and o._waiting_orders() == []


def test_has_revived_hold_covers_an_estop_hold_and_a_bound_caught_robot():
    # 판단 전(담기 답을 기다림): 주문이 아직 묶인 정지 Pode도 참
    o = filling(A2)
    o.on_estop()
    assert o._robots["r1"].asked == "fill" and o.order_of("r1") == "T-1"
    assert o.has_revived_hold("r1") and not o.has_revived_hold("r2")
    # 판단 뒤: ESTOP 보류의 원래 Pode
    o.on_arm_report(ArmFillResult("r1", False, {}, "ESTOP"))
    assert o.order_of("r1") == "" and o.has_revived_hold("r1")
    # 치움 보류(ROBOT_FAULT)는 아니다(대조)
    assert not removed_hold().has_revived_hold("r1")
