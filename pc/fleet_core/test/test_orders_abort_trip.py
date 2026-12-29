"""주문 코어 on_trip_command("abort_trip"): 개발자 강제 종료 (C-04 설계 4-1, U-02).

0개면 취소, 1개 이상이면 일부 출고. 끝 사유는 둘 다 OPERATOR_ABORT(설계 2장 "가").
앱이 보낸 OPERATOR_ABORT 결과(담는 중) 경로는 test_orders_fill_ship.py의
test_an_operator_abort_with_nothing_placed_cancels_with_the_reason 등이 그대로 지킨다.
"""
import pytest

from fleet_core.common.commands import (
    ArmDropCmd,
    ArmFault,
    ArmFillProgress,
    ArmFillResult,
    ArmResetCmd,
    ArmStationBlocked,
    ArmSwapCmd,
    ArmSwapResult,
    OrderRecord,
    ReleaseCmd,
    ReportOrderCmd,
)
from test_orders_fill_ship import at_outbound, filling, make


def test_abort_trip_on_an_arm_fault_hold_with_nothing_placed_cancels():
    o = filling()
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("abort_trip", "T-1", {}) == (True, "", "")
    assert o.take_output() == [
        ArmResetCmd("r1"),
        ReportOrderCmd("T-1", "r1", "CANCELED", {}, {"A": 1},
                       "nothing could be placed, missing {'A': 1}",
                       end_reason="OPERATOR_ABORT"),
        ReleaseCmd("r1")]
    assert "T-1" in o._final and o.parked_orders() == []
    assert o.order_of("r1") == "" and "T-1" not in o._holds


def test_abort_trip_with_something_placed_ends_partial_operator_abort():
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("abort_trip", "T-1", {}) == (True, "", "")
    goal = o._robots["r1"].outbound_goal
    o.take_output()
    o.on_dispatch_result(goal, True, "r1")
    o.step("r1")
    o.take_output()
    o.on_arm_report(ArmSwapResult("r1", True, True))
    assert ReportOrderCmd("T-1", "r1", "PARTIAL", {"A": 1}, {"A": 1}, "",
                          end_reason="OPERATOR_ABORT") in o.take_output()


def test_abort_trip_while_filling_with_the_arm_unknown_cancels_when_nothing_placed():
    o = filling()
    o.on_arm_report(ArmStationBlocked("WORK", "arm_left state unknown"))
    o.take_output()
    bound_no = o._robots["r1"].bound
    assert o.on_trip_command("abort_trip", "T-1", {}) == (True, "", "")
    assert o.take_output() == [
        ArmDropCmd("r1", order_id="T-1", bound=bound_no),
        ArmResetCmd("r1"),
        ReportOrderCmd("T-1", "r1", "CANCELED", {}, {"A": 1},
                       "nothing could be placed, missing {'A': 1}",
                       end_reason="OPERATOR_ABORT"),
        ReleaseCmd("r1")]
    assert o.parked_orders() == []


def test_abort_trip_on_a_swap_hold_ends_partial_operator_abort():
    o, _ = at_outbound()
    o.step("r1")
    o.take_output()
    o.on_arm_report(ArmFault("r1", "swap", "arm_ship", "boom"))
    o.take_output()
    assert o.on_trip_command("abort_trip", "T-1", {}) == (True, "", "")
    assert o.take_output() == [ArmResetCmd("r1")]
    o.step("r1")
    assert o.take_output() == [ArmSwapCmd("r1", "OUTBOUND", "T-1", True, True)]
    o.on_arm_report(ArmSwapResult("r1", True, True))
    assert ReportOrderCmd("T-1", "r1", "PARTIAL", {"A": 1}, {}, "",
                          end_reason="OPERATOR_ABORT") in o.take_output()


def parked():
    """force_partial 0개로 재배정 대기에 보낸 코어. 주문판에는 T-1이 그대로 남아 있다."""
    o = filling()
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.on_trip_command("force_partial", "T-1", {})
    o.take_output()
    assert o.parked_orders() == ["T-1"]
    return o


def test_abort_trip_on_a_parked_order_cancels_without_robot_commands():
    o = parked()
    assert o.on_trip_command("abort_trip", "T-1", {}) == (True, "", "")
    assert o.take_output() == [
        ReportOrderCmd("T-1", "", "CANCELED", {}, {"A": 1},
                       "nothing could be placed, missing {'A': 1}",
                       end_reason="OPERATOR_ABORT")]
    assert o.parked_orders() == [] and "T-1" in o._final


def test_second_abort_trip_on_a_parked_order_is_refused():
    o = parked()
    o.on_trip_command("abort_trip", "T-1", {})
    o.take_output()
    # central이 주문판에서 빼기 전(주문판에 T-1이 남은 채)에 두 번째가 온다.
    ok, code, _ = o.on_trip_command("abort_trip", "T-1", {})
    assert (ok, code) == (False, "ORDER_STATE")
    assert o.take_output() == []


def refusal_setup(setup):
    """force_partial 거절 시험과 같은 세 경우의 코어."""
    if setup == "unknown":
        return make(), "T-9"
    if setup == "waiting":
        o = make()
        o.on_order_board("RUN", [OrderRecord("T-1", {"A": 1})])
        o.take_output()
        return o, "T-1"
    o = filling(OrderRecord("T-1", {"A": 1}))
    o.on_arm_report(ArmFillResult("r1", True, {"A": 1}))
    o.step("r1")
    o.take_output()
    return o, "T-1"


@pytest.mark.parametrize("setup", ["unknown", "waiting", "transporting"])
def test_abort_trip_refuses_like_force_partial(setup):
    o, trip = refusal_setup(setup)
    want = o.on_trip_command("force_partial", trip, {})[:2]
    assert want[0] is False
    o, trip = refusal_setup(setup)
    assert o.on_trip_command("abort_trip", trip, {})[:2] == want
    assert o.take_output() == []


def test_late_fill_fault_after_abort_trip_keeps_the_abort():
    # abort_trip 뒤 같은 로봇의 늦은 FILL ArmFault가 OPERATOR_ABORT를 되돌리면 안 된다 (C-04 최종 검토 F3).
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("abort_trip", "T-1", {}) == (True, "", "")
    goal = o._robots["r1"].outbound_goal
    o.take_output()
    b = o._robots["r1"].order
    assert b.aborted
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "late"))
    assert b.aborted
    assert b.missing == {"A": 1}
    o.take_output()
    o.on_dispatch_result(goal, True, "r1")
    o.step("r1")
    o.take_output()
    o.on_arm_report(ArmSwapResult("r1", True, True))
    assert ReportOrderCmd("T-1", "r1", "PARTIAL", {"A": 1}, {"A": 1}, "",
                          end_reason="OPERATOR_ABORT") in o.take_output()
