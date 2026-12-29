"""주문 코어 on_trip_command("force_partial") (설계 4.7, D-05f-1 · 2 · 5, Q7 · Q9)."""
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
    DispatchCmd,
    EventOut,
    OrderRecord,
    ReleaseCmd,
    ReportOrderCmd,
    ReportTripCmd,
)
from test_orders_fill_ship import at_outbound, filling, make


def test_force_partial_on_an_arm_fault_hold_ships_as_forced_partial():
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    goal = o._robots["r1"].outbound_goal
    assert o.take_output() == [ArmResetCmd("r1"), DispatchCmd(goal, "OUTBOUND", "r1"),
                               ReportTripCmd("T-1", "r1", "TRANSPORTING", {"A": 1}, {"A": 1})]
    assert "T-1" not in o._holds and o._robots["r1"].held == ""
    o.on_dispatch_result(goal, True, "r1")
    o.step("r1")
    o.take_output()
    o.on_arm_report(ArmSwapResult("r1", True, True))
    assert ReportOrderCmd("T-1", "r1", "PARTIAL", {"A": 1}, {"A": 1}, "",
                          end_reason="FORCED_PARTIAL") in o.take_output()


def test_force_partial_with_everything_placed_is_still_partial():
    o = filling(OrderRecord("T-1", {"A": 1}))
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    goal = o._robots["r1"].outbound_goal
    o.take_output()
    o.on_dispatch_result(goal, True, "r1")
    o.step("r1")
    o.take_output()
    o.on_arm_report(ArmSwapResult("r1", True, True))
    assert ReportOrderCmd("T-1", "r1", "PARTIAL", {"A": 1}, {}, "",
                          end_reason="FORCED_PARTIAL") in o.take_output()


def park_by_force_partial():
    """팔 장애 보류 0개를 force_partial로 재배정 대기에 보내고 출력을 비운 코어(시험 도움 함수)."""
    o = filling()
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    o.take_output()
    return o


def test_force_partial_on_a_hold_with_nothing_placed_parks_the_order():
    # H-6(2026-12-07): 관리자 0개는 취소하지 않는다. Pode만 풀고 주문은 로봇 없는 담기 일시
    # 중지(재배정 대기)로 둔다. 끝 보고(ReportOrderCmd)는 내지 않는다.
    o = filling()
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    assert o.take_output() == [
        ArmResetCmd("r1"),
        ReportTripCmd("T-1", "", "FILLING_PAUSE", {}, {}, "ARM_FAULT"),
        ReleaseCmd("r1")]
    assert o.order_of("r1") == "" and "T-1" not in o._holds and "T-1" not in o._final
    assert o.parked_orders() == ["T-1"]
    assert o._robots["r1"].held == "" and o._robots["r1"].stage == ""


def test_parked_order_is_not_bound_again_while_still_on_the_board():
    # 12-04 R-2: 재배정 대기 주문은 central 주문판에 그대로 남는다(끝 보고가 없으므로). 풀려난
    # Pode에도 다른 Pode에도 다시 묶이지 않아야 한다.
    o = park_by_force_partial()
    o.on_order_board("RUN", [OrderRecord("T-1", {"A": 1})])
    o.step("r1")
    o.step("r2")
    assert o._open_calls == []
    # 재배정 대기 전에 열려 있던 호출에 Pode가 늦게 닿은 경우도 묶지 않고 놓아 준다.
    o._open_calls.append(99)
    o.on_dispatch_result(99, True, "r1")
    out = o.take_output()
    assert not any(isinstance(c, DispatchCmd) for c in out)
    assert not any(isinstance(c, ReportTripCmd) and c.status == "ASSIGNED" for c in out)
    assert not any(isinstance(c, EventOut) and c.code == "ORDER_BOUND" for c in out)
    assert o.order_of("r1") == "" and o.order_of("r2") == ""


def test_force_partial_on_a_parked_order_is_refused():
    o = park_by_force_partial()
    ok, code, _ = o.on_trip_command("force_partial", "T-1", {})
    assert (ok, code) == (False, "ORDER_STATE")
    assert o.take_output() == [] and o.parked_orders() == ["T-1"]


def test_parked_order_is_dropped_when_it_leaves_the_board():
    o = park_by_force_partial()
    o.on_order_board("RUN", [])
    assert o.parked_orders() == []


def test_force_partial_while_filling_with_the_arm_unknown_ships_what_progress_said():
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_arm_report(ArmStationBlocked("WORK", "arm_left state unknown"))
    o.take_output()
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    goal = o._robots["r1"].outbound_goal
    assert o.take_output() == [ArmDropCmd("r1", order_id="T-1", bound=1), ArmResetCmd("r1"),
                               DispatchCmd(goal, "OUTBOUND", "r1"),
                               ReportTripCmd("T-1", "r1", "TRANSPORTING", {"A": 1}, {"A": 1})]
    o.on_arm_report(ArmFillResult("r1", True, {"A": 2}))
    assert o.take_output() == [] and o._robots["r1"].order.placed == {"A": 1}


def test_force_partial_while_filling_with_the_arm_unknown_and_nothing_placed_parks_the_order():
    o = filling()
    o.on_arm_report(ArmStationBlocked("WORK", "arm_left state unknown"))
    o.take_output()
    bound_no = o._robots["r1"].bound
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    out = o.take_output()
    assert out == [ArmDropCmd("r1", order_id="T-1", bound=bound_no), ArmResetCmd("r1"),
                   ReportTripCmd("T-1", "", "FILLING_PAUSE", {}, {}, "ARM_FAULT"),
                   ReleaseCmd("r1")]
    assert o.parked_orders() == ["T-1"] and o.order_of("r1") == ""


@pytest.mark.parametrize("block", ["", "arm_left ERROR"])
def test_force_partial_while_filling_with_the_arm_seen_is_refused(block):
    o = filling()
    if block:
        o.on_arm_report(ArmStationBlocked("WORK", block))
    o.take_output()
    ok, code, _ = o.on_trip_command("force_partial", "T-1", {})
    assert (ok, code) == (False, "ORDER_STATE")
    assert o.take_output() == []


def test_force_partial_on_a_transporting_order_is_refused():
    o = filling(OrderRecord("T-1", {"A": 1}))
    o.on_arm_report(ArmFillResult("r1", True, {"A": 1}))
    o.step("r1")
    o.take_output()
    assert o._robots["r1"].basket == "FULL"
    ok, code, _ = o.on_trip_command("force_partial", "T-1", {})
    assert (ok, code) == (False, "ORDER_STATE")
    assert o.take_output() == []


def test_force_partial_on_unknown_or_waiting_orders():
    o = make()
    assert o.on_trip_command("force_partial", "T-9", {})[:2] == (False, "NOT_FOUND")
    o.on_order_board("RUN", [OrderRecord("T-1", {"A": 1})])
    o.take_output()
    assert o.on_trip_command("force_partial", "T-1", {})[:2] == (False, "ORDER_STATE")


def test_a_second_force_partial_after_the_first_is_refused():
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    assert o.on_trip_command("force_partial", "T-1", {})[0] is True
    o.take_output()
    ok, code, _ = o.on_trip_command("force_partial", "T-1", {})
    assert (ok, code) == (False, "ORDER_STATE")
    assert o.take_output() == []


def test_other_trip_commands_are_not_implemented():
    assert make().on_trip_command("return_to_shelf", "T-1", {"A": 1}) == (
        False, "NOT_IMPLEMENTED", "주문 쪽 미구현")


def test_force_partial_on_a_swap_hold_resets_the_arm_and_swaps_again():
    o, _ = at_outbound()
    o.step("r1")
    o.take_output()
    o.on_arm_report(ArmFault("r1", "swap", "arm_ship", "boom"))
    o.take_output()
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    assert o.take_output() == [ArmResetCmd("r1")]
    assert "T-1" not in o._holds and o._robots["r1"].held == ""
    o.step("r1")
    assert o.take_output() == [ArmSwapCmd("r1", "OUTBOUND", "T-1", True, True)]
    o.on_arm_report(ArmSwapResult("r1", True, True))
    assert ReportOrderCmd("T-1", "r1", "PARTIAL", {"A": 1}, {}, "",
                          end_reason="FORCED_PARTIAL") in o.take_output()


def test_force_partial_on_a_hold_in_another_stage_is_refused():
    o = filling()
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    o._robots["r1"].stage = "OUTBOUND"
    assert o.on_trip_command("force_partial", "T-1", {})[:2] == (False, "ORDER_STATE")
    assert o.take_output() == []
