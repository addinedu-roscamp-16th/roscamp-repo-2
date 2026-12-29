"""수동 출고 완료(C-05) 주문 코어 시험: on_manual_ship과 끝 보고 승인 on_report_applied."""
import pytest
from fleet_core.common.commands import (
    SHIPPED,
    SWAP,
    ArmFault,
    ArmSwapResult,
    DispatchCmd,
    EventOut,
    ManualShipReleaseCmd,
    OrderRecord,
    ReportOrderCmd,
    RobotFaultCmd,
)
from fleet_core.common.params import load_params
from fleet_core.orders.orchestrator import EMPTY, FILLING, FULL, NONE, SWAPPING, OrderOrchestrator
from stations import STATIONS

T1 = OrderRecord("T-1", {"A": 1})


def make(robots=("r1", "r2")):
    return OrderOrchestrator(STATIONS, load_params(), list(robots), lambda: 0.0)


def at_outbound(o, robot="r1", stage=SWAPPING, held="", missing=None):
    """T-1을 묶고 다 담은 뒤 출고 쪽에 있는 로봇."""
    o.on_order_board("RUN", [T1]); o.take_output()
    o.on_dispatch_result(1, True, robot); o.take_output()
    rec = o._robots[robot]
    rec.order.placed = {"A": 1}; rec.order.missing = dict(missing or {})
    rec.basket, rec.stage, rec.held = FULL, stage, held
    return rec


def test_a_pode_at_the_swap_ships_and_waits_for_approval():
    o = make(); rec = at_outbound(o); rec.outbound_goal = 7
    assert o.on_manual_ship("r1") == (True, "", "T-1 SHIPPED")
    assert rec.outbound_goal == 7   # 출고 호출 기록은 승인 때 지운다(설계 4-3)
    out = o.take_output()
    [r] = [c for c in out if isinstance(c, ReportOrderCmd)]
    assert (r.order_id, r.status, r.detail) == ("T-1", SHIPPED, "manual_ship")
    assert not [c for c in out if isinstance(c, ManualShipReleaseCmd)]


def test_an_arm_fault_hold_is_shipped_and_its_hold_cleared():
    o = make(); at_outbound(o, held="ARM_FAULT")
    assert o.on_manual_ship("r1")[0]
    assert o._robots["r1"].held == "" and "T-1" not in o._holds


def test_a_short_order_ships_partial():
    o = make(); at_outbound(o, missing={"A": 1})
    assert o.on_manual_ship("r1") == (True, "", "T-1 PARTIAL")


def test_a_pode_waiting_for_the_outbound_call_is_taken():
    o = make(); rec = at_outbound(o, stage=""); rec.outbound_goal = 7
    assert o.on_manual_ship("r1")[0]


def test_a_filling_pode_is_order_state():
    o = make(); rec = at_outbound(o, stage=FILLING); rec.basket = EMPTY
    assert o.on_manual_ship("r1")[:2] == (False, "ORDER_STATE")
    assert o.take_output() == []


def test_a_second_manual_ship_while_pending_is_not_ready():
    o = make(); at_outbound(o); o.on_manual_ship("r1"); o.take_output()
    assert o.on_manual_ship("r1") == (False, "NOT_READY", "manual ship pending")


def test_no_swap_is_asked_while_pending():
    o = make(); at_outbound(o); o.on_manual_ship("r1"); o.take_output()
    for _ in range(3):
        o.step("r1")
    assert o.take_output() == []


def test_approval_frees_the_pode_once():
    o = make(); at_outbound(o); o.on_manual_ship("r1"); o.take_output()
    o.on_report_applied("T-1", "APPLIED")
    out = o.take_output()
    assert ManualShipReleaseCmd("r1", "T-1", SHIPPED) in out
    assert o.robot_view("r1")["basket"] == EMPTY and o.robot_view("r1")["stage"] == ""


@pytest.mark.parametrize("result", ["DUPLICATE", "LATE_REPORT", ""])
def test_any_accepted_answer_frees(result):
    o = make(); at_outbound(o); o.on_manual_ship("r1"); o.take_output()
    o.on_report_applied("T-1", result)
    assert ManualShipReleaseCmd("r1", "T-1", SHIPPED) in o.take_output()


def test_a_second_approval_for_the_same_order_does_nothing():
    o = make(); at_outbound(o); o.on_manual_ship("r1"); o.take_output()
    o.on_report_applied("T-1", "APPLIED"); o.take_output()
    o.on_report_applied("T-1", "DUPLICATE")
    assert not [c for c in o.take_output() if isinstance(c, ManualShipReleaseCmd)]


def test_approval_of_another_order_frees_nothing():
    o = make(); at_outbound(o); o.on_manual_ship("r1"); o.take_output()
    o.on_report_applied("T-9", "APPLIED")
    assert o.take_output() == [] and o.on_manual_ship("r1")[1] == "NOT_READY"


def test_approval_clears_outbound_call_and_retry_records():
    o = make(); rec = at_outbound(o, stage=""); rec.outbound_goal = 7
    o.on_manual_ship("r1"); o.take_output()
    o.on_dispatch_result(7, False, "r1", "TIMEOUT")      # 대기 중 호출 실패
    o.on_report_applied("T-1", "APPLIED"); o.take_output()
    assert (rec.outbound_goal, rec.dispatch_failures, rec.dispatch_retry_at) == (None, 0, None)
    o.step("r1")
    assert not [c for c in o.take_output() if isinstance(c, (DispatchCmd, RobotFaultCmd))]


def test_late_arm_reports_for_a_pending_pode_change_nothing():
    o = make(); at_outbound(o); o.on_manual_ship("r1"); o.take_output()
    o.on_arm_report(ArmFault("r1", SWAP, "arm_ship", "GRIP"))   # (robot, kind, server, reason)
    o.on_arm_report(ArmSwapResult("r1", True, True))            # (robot, took_full, put_empty_done)
    rec = o._robots["r1"]
    assert (rec.held, rec.asked) == ("", "") and o.take_output() == []


def test_put_empty_with_the_answer_pending_waits_for_that_answer():
    o = make(); rec = at_outbound(o)
    o.on_arm_report(ArmSwapResult("r1", True, False))   # 찬 바구니 뺌, 빈 바구니 못 놓음
    o.take_output()
    assert o.on_manual_ship("r1") == (True, "", "T-1 SHIPPED pending")
    assert not [c for c in o.take_output() if isinstance(c, (ReportOrderCmd, ManualShipReleaseCmd))]
    o.on_report_applied("T-1", "APPLIED")
    assert ManualShipReleaseCmd("r1", "T-1", SHIPPED) in o.take_output()


def test_put_empty_after_the_answer_frees_at_once():
    o = make(); at_outbound(o)
    o.on_arm_report(ArmSwapResult("r1", True, False)); o.take_output()
    o.on_report_applied("T-1", "APPLIED"); o.take_output()
    assert o.on_manual_ship("r1") == (True, "", "no order")
    assert ManualShipReleaseCmd("r1", "", "") in o.take_output()


def test_clearing_a_pending_pode_forgets_it():
    o = make(); at_outbound(o); o.on_manual_ship("r1"); o.take_output()
    o.on_robot_removed("r1"); o.take_output()
    o.on_report_applied("T-1", "APPLIED")
    assert not [c for c in o.take_output() if isinstance(c, ManualShipReleaseCmd)]


def test_an_unknown_robot_is_order_state():
    o = make()
    assert o.on_manual_ship("r9") == (False, "ORDER_STATE", "r9 is not a transport robot")


def test_no_order_and_no_final_report_is_freed_at_once():
    o = make()
    assert o.on_manual_ship("r1") == (True, "", "no order")
    assert o.take_output() == [ManualShipReleaseCmd("r1", "", "")]


def test_a_pending_pode_without_an_order_is_never_bound():
    o = make(); at_outbound(o)
    o.on_arm_report(ArmSwapResult("r1", True, False)); o.take_output()
    assert o.on_manual_ship("r1") == (True, "", "T-1 SHIPPED pending")
    o.on_order_board("RUN", [T1, OrderRecord("T-2", {"A": 1})]); o.take_output()
    o.on_dispatch_result(2, True, "r1")
    assert o._robots["r1"].order is None


def _calling_outbound_without_order():
    """바구니 없이(NONE) 빈 바구니를 받으러 출고 호출을 낸 r1. (오케스트레이터, 시계, 레코드, 호출 번호)."""
    now = [0.0]
    o = OrderOrchestrator(STATIONS, load_params(), ["r1", "r2"], lambda: now[0])
    o.on_order_board("RUN", []); o.take_output()
    rec = o._robots["r1"]; rec.basket = NONE
    o.step("r1")
    goal = [c for c in o.take_output() if isinstance(c, DispatchCmd)][0].goal_id
    assert rec.outbound_goal == goal
    return o, now, rec, goal


def test_no_order_release_clears_outbound_call_and_retry_records():
    o, _, rec, _ = _calling_outbound_without_order()
    rec.dispatch_failures, rec.dispatch_reason = 1, "TIMEOUT"     # 앞서 한 번 실패한 호출
    assert o.on_manual_ship("r1") == (True, "", "no order")
    assert o.take_output() == [ManualShipReleaseCmd("r1", "", "")]
    assert (rec.outbound_goal, rec.dispatch_failures, rec.dispatch_retry_at, rec.dispatch_reason) \
        == (None, 0, None, "")


def test_no_order_release_then_canceled_call_brings_no_retry():
    """O_Q에서 출고 도크를 기다리던 건 없는 Pode를 풀면 풀기가 거둔 호출의 CANCELED는 실패로 세지 않는다."""
    o, now, rec, goal = _calling_outbound_without_order()
    assert o.on_manual_ship("r1") == (True, "", "no order"); o.take_output()
    o.on_dispatch_result(goal, False, "r1", "CANCELED")   # end_manual_hold가 출고 호출을 거둠
    out = o.take_output()
    for _ in range(40):
        now[0] += 0.1
        o.step("r1")
        out += o.take_output()
    assert not [c for c in out if isinstance(c, (DispatchCmd, RobotFaultCmd))]
    assert "DISPATCH_RETRY" not in [c.code for c in out if isinstance(c, EventOut)]
    assert (rec.outbound_goal, rec.dispatch_failures) == (None, 0)
