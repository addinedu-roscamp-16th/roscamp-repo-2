"""격리 `on_robot_isolated`와 격리 로봇의 늦은 결과 (C-02, 설계 5-2 7 · 8 · 9번, pseudocode.md 5장)."""
from fleet_core.common.commands import (
    HELD,
    SHIPPED,
    TRIP_RECEIVED,
    ArmDropCmd,
    ArmFailedCmd,
    ArmFault,
    ArmFillResult,
    ArmLate,
    ArmLost,
    ArmResetCmd,
    ArmStopCmd,
    ArmSwapCmd,
    ArmSwapResult,
    DispatchCmd,
    EventOut,
    OrderRecord,
    ReleaseCmd,
    ReportOrderCmd,
    ReportTripCmd,
)
from core_helpers import codes
from test_orders_detached import removed_hold
from test_orders_fill_ship import T1, at_outbound, bound, filling, make
from test_orders_force_ship_removed import fault_while_filling

A2 = OrderRecord("T-1", {"A": 2})


def reports(out):
    return [c for c in out if isinstance(c, (ReportOrderCmd, ReportTripCmd))]


def test_isolation_with_items_placed_holds_robot_fault_and_takes_force_ship():
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "PICK_FAILED"))
    o.take_output()
    o.on_robot_isolated("r1", "NAV_ABORTED")
    out = o.take_output()
    assert ReportOrderCmd("T-1", "r1", HELD, {"A": 1}, {"A": 1}, "robot isolated: NAV_ABORTED",
                          "ROBOT_FAULT") in out
    assert o.robot_view("r1")["basket"] == "NONE" and o.order_of("r1") == ""
    assert "T-1" in o._detached and o._detached["T-1"].reason == "ROBOT_FAULT"
    assert o.on_force_ship("T-1") == (True, "")  # 보고만(떨어진 보류의 버튼)
    out = o.take_output()
    assert [type(c) for c in out] == [ReportOrderCmd]


def test_isolation_with_nothing_placed_requeues():
    o = bound(make(), A2)  # 첫 step 전: asked 없음
    o.on_robot_isolated("r1", "NAV_ABORTED")
    out = o.take_output()
    assert EventOut("INFO", "ORDER_REQUEUED", "T-1: r1 was isolated (NAV_ABORTED)", "r1", "T-1") in out
    assert ReportTripCmd("T-1", "", TRIP_RECEIVED, {}, {}) in out
    assert any(isinstance(c, DispatchCmd) and c.robot_id == "" for c in out)  # 새 WORK 호출
    assert o.order_of("r1") == "" and "T-1" not in o._detached
    assert [w.order_id for w in o._waiting_orders()] == ["T-1"]


def test_isolation_of_an_arm_fault_hold_only_changes_the_reason():
    o = fault_while_filling()  # 담은 것 0, ARM_FAULT
    o.on_robot_isolated("r1", "NAV_ABORTED")
    out = o.take_output()
    assert [c.hold_reason for c in out if isinstance(c, ReportOrderCmd)] == ["ROBOT_FAULT"]
    assert "ORDER_REQUEUED" not in codes(out)
    assert "T-1" in o._detached and "T-1" not in o._holds
    assert o._robots["r1"].held == ""


def test_isolation_waits_for_the_fill_result_and_holds_when_only_uncertain():
    o = filling(A2)
    o.on_robot_isolated("r1", "NAV_ABORTED")
    assert o.take_output() == [] and o.order_of("r1") == "T-1"  # 결과를 기다림
    o.on_arm_report(ArmFillResult("r1", False, {}, "PICK_FAILED", uncertain={"A": 1}))
    out = o.take_output()
    assert any(isinstance(c, ReportOrderCmd) and c.hold_reason == "ROBOT_FAULT" for c in out)
    assert not any(isinstance(c, ArmFailedCmd) for c in out)
    assert "ORDER_REQUEUED" not in codes(out) and o._detached["T-1"].uncertain == {"A": 1}


def test_isolation_while_paused_drops_the_arm_job_and_judges_at_once():
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "PICK_FAILED"))
    o._robots["r1"].asked = "paused"
    o.take_output()
    o.on_robot_isolated("r1", "NAV_ABORTED")
    out = o.take_output()
    assert out[0] == ArmDropCmd("r1", True, "T-1", o._robots["r1"].bound)
    assert any(isinstance(c, ReportOrderCmd) and c.hold_reason == "ROBOT_FAULT" for c in out)


def test_isolation_during_a_swap_stops_the_arm_and_waits_for_the_answer():
    o, _ = at_outbound()
    o.step("r1")
    assert o.take_output() == [ArmSwapCmd("r1", "OUTBOUND", "T-1", True, True)]
    o.on_robot_isolated("r1", "NAV_ABORTED")
    assert o.take_output() == [ArmStopCmd("r1")]
    o.on_arm_report(ArmSwapResult("r1", True, False))
    out = o.take_output()
    assert [c.status for c in out if isinstance(c, ReportOrderCmd)] == [SHIPPED]
    assert not any(isinstance(c, (ReleaseCmd, ArmResetCmd, ArmFailedCmd)) for c in out)
    assert o.robot_view("r1")["basket"] == "NONE" and o.robot_view("r1")["stage"] == ""


def test_a_lost_fill_is_waited_for_then_its_late_result_is_counted():
    o = filling(A2)
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    o.on_robot_isolated("r1", "NAV_ABORTED")
    assert o.take_output() == [] and o.order_of("r1") == "T-1"  # 늦은 결과를 기다림
    o.on_arm_report(ArmLate(9, "fill", placed={"A": 1}))
    out = o.take_output()
    assert "ARM_LATE_RESULT" in codes(out)
    # C-09a: 운반 건을 아는 사건은 trip_id를 채운다
    assert [e.trip_id for e in out if isinstance(e, EventOut) and e.code == "ARM_LATE_RESULT"] == ["T-1"]
    assert ReportOrderCmd("T-1", "r1", HELD, {"A": 1}, {"A": 1}, "robot isolated: NAV_ABORTED",
                          "ROBOT_FAULT") in out
    assert o._lost == {}


def test_a_late_result_for_a_robot_that_is_not_isolated_is_still_ignored():
    o = filling(A2)
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    o.on_arm_report(ArmLate(9, "fill", placed={"A": 1}))
    assert o.take_output() == []
    assert o._robots["r1"].order.placed == {} and o._lost == {}


def test_a_cleared_arm_lost_is_not_waited_for():
    o = filling(A2)
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill", cleared=True))
    assert o._lost == {}


def test_removal_forgets_the_lost_jobs_of_the_robot():
    o = filling(A2)
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_robot_removed("r1")
    assert o._lost == {} and o._robots["r1"].isolated == ""


def test_reset_forgets_the_lost_jobs():
    o = filling(A2)
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_reset()
    assert o._lost == {}


def test_removal_then_isolation_does_not_handle_the_order_twice():
    o = removed_hold(placed={"A": 1})
    o.on_robot_isolated("r1", "NAV_ABORTED")
    assert reports(o.take_output()) == []


def test_isolation_then_removal_does_not_handle_the_order_twice():
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "PICK_FAILED"))
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.take_output()
    o.on_robot_removed("r1")
    out = o.take_output()
    assert reports(out) == [] and "ORDER_REQUEUED" not in codes(out)
    assert "T-1" in o._detached


def test_isolation_does_not_report_again_for_a_pending_detached_hold():
    o = removed_hold(placed={"A": 1})
    assert o.on_force_ship("T-1") == (True, "")
    o.take_output()
    o.on_robot_isolated("r1", "NAV_ABORTED")
    assert reports(o.take_output()) == []
    # 같은 id가 Pode 기록에 남아 있어도(되살림과 겹친 경우) 보고를 다시 내지 않는다
    o2 = filling(A2)
    o2._robots["r1"].order.placed = {"A": 1}
    o2._robots["r1"].asked = ""
    from fleet_core.orders.recovery import _DetachedHold
    o2._detached["T-1"] = _DetachedHold("r1", "ROBOT_FAULT", {"A": 2}, {"A": 1}, {},
                                        pending=SHIPPED)
    o2.on_robot_isolated("r1", "NAV_ABORTED")
    out = o2.take_output()
    assert reports(out) == [] and "ORDER_REQUEUED" not in codes(out)
    assert o2._detached["T-1"].pending == SHIPPED and o2.order_of("r1") == ""


def test_an_isolated_robot_is_not_bound_and_does_not_fetch_a_basket():
    o = make()
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o._robots["r1"].basket = "NONE"
    o.step("r1")
    assert o.take_output() == []
    o._robots["r1"].basket = "EMPTY"
    o.on_order_board("RUN", [T1])
    goal = [c for c in o.take_output() if isinstance(c, DispatchCmd)][0].goal_id
    o.on_dispatch_result(goal, True, "r1")
    out = o.take_output()
    assert o.order_of("r1") == ""
    assert any(isinstance(c, DispatchCmd) and c.robot_id == "" for c in out)  # 호출을 다시 엶


# ---- 격리 판단을 기다리는 동안 관리자 버튼 거절 (C-02 fix R4 · R4b) ----
def isolated_waiting_on_a_lost_fill():
    """ArmLost + ArmFault(ARM_FAULT 보류) 뒤 격리: 늦은 결과를 기다리며 주문이 Pode에 묶여 있다."""
    o = filling(A2)
    o.on_arm_report(ArmLost("r1", 9, "workcell", "fill"))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.take_output()
    assert o.order_of("r1") == "T-1" and o._robots["r1"].held == "ARM_FAULT"
    return o


ROBOT_CMDS = (DispatchCmd, ArmResetCmd, ReleaseCmd, ArmDropCmd)


def test_trip_commands_are_refused_while_an_isolated_robot_waits_for_a_lost_result():
    for command in ("force_partial", "abort_trip"):
        o = isolated_waiting_on_a_lost_fill()
        ok, code, _why = o.on_trip_command(command, "T-1", {})
        assert (ok, code) == (False, "ORDER_STATE")
        assert o.take_output() == []
        assert o.order_of("r1") == "T-1" and "T-1" in o._holds


def test_trip_commands_are_refused_while_an_isolated_robot_waits_for_a_fill_of_unknown_state():
    from fleet_core.common.commands import ArmStationBlocked
    for command in ("force_partial", "abort_trip"):
        o = filling(A2)
        o.on_arm_report(ArmStationBlocked(o._work, "workcell state unknown"))
        o.on_robot_isolated("r1", "NAV_ABORTED")
        o.take_output()
        ok, code, _why = o.on_trip_command(command, "T-1", {})
        assert (ok, code) == (False, "ORDER_STATE")
        out = o.take_output()
        assert not any(isinstance(c, ROBOT_CMDS) for c in out) and out == []
        assert o._robots["r1"].asked == "fill"


def test_force_ship_is_refused_while_an_isolated_robot_waits_for_a_lost_result():
    o = isolated_waiting_on_a_lost_fill()
    o._robots["r1"].order.placed = {"A": 1}  # 담은 것이 있어도
    assert o.on_force_ship("T-1") == (False, "ORDER_STATE")
    assert o.take_output() == [] and "T-1" in o._holds


def test_manual_ship_is_refused_for_an_isolated_robot_waiting_for_a_swap():
    o, _ = at_outbound()
    o.step("r1")
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.take_output()
    rec = o._robots["r1"]
    assert (rec.basket, rec.stage, rec.asked) == ("FULL", "SWAPPING", "swap")
    ok, code, _text = o.on_manual_ship("r1")
    assert (ok, code) == (False, "ORDER_STATE")
    assert o.take_output() == [] and rec.asked == "swap" and "r1" not in o._manual


# ---- 격리 중 팔 재시작(ArmFillPlaced)도 담은 수로 받고 판단한다 (최종 리뷰 I1) ----
def test_an_arm_restart_while_isolated_counts_the_placed_items_and_holds():
    from fleet_core.common.commands import ArmFillPlaced, ArmFillProgress, ArmFillResumed
    o = filling(A2)
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.take_output()
    bound_no = o._robots["r1"].bound
    o.on_arm_report(ArmFillPlaced("r1", {"A": 1}))
    out = o.take_output()
    # ArmJobs의 [복구] 대기(resume_wait)를 버린다
    assert ArmDropCmd("r1", True, "T-1", bound_no) in out
    assert ReportOrderCmd("T-1", "r1", HELD, {"A": 1}, {"A": 1}, "robot isolated: NAV_ABORTED",
                          "ROBOT_FAULT") in out
    o.on_arm_report(ArmFillResumed("r1"))
    assert reports(o.take_output()) == []
    assert o.order_of("r1") == "" and o._detached["T-1"].placed == {"A": 1}
    assert o._robots["r1"].asked == ""


def test_an_arm_restart_holding_an_item_while_isolated_holds_even_with_nothing_placed():
    from fleet_core.common.commands import ArmFillPlaced
    o = filling(A2)
    o.on_robot_isolated("r1", "NAV_ABORTED")
    o.take_output()
    o.on_arm_report(ArmFillPlaced("r1", {}, held=True))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "restarted holding an item"))
    out = o.take_output()
    assert [c.hold_reason for c in out if isinstance(c, ReportOrderCmd)] == ["ROBOT_FAULT"]
    assert "ORDER_REQUEUED" not in codes(out) and "T-1" in o._detached
    assert o.order_of("r1") == ""


# ---- 주문이 묶인 채 격리된 Pode 조회 (최종 리뷰 I2, Ruling R5) ----
def test_bound_order_while_isolated_names_the_order_only_while_it_waits():
    o = filling(A2)
    assert o.bound_order_while_isolated("r1") == ""  # 격리 전
    o.on_robot_isolated("r1", "NAV_ABORTED")
    assert o.bound_order_while_isolated("r1") == "T-1"  # 담기 결과를 기다림
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, "PICK_FAILED"))
    assert o.bound_order_while_isolated("r1") == ""  # 판단이 떨어진 보류로 옮김
    assert o.bound_order_while_isolated("nobody") == ""
    o2 = isolated_waiting_on_a_lost_fill()
    assert o2.bound_order_while_isolated("r1") == "T-1"
    o2.on_robot_removed("r1")
    assert o2.bound_order_while_isolated("r1") == ""
