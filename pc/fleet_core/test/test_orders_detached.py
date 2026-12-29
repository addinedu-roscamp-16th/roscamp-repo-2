"""로봇에서 떨어진 보류 기록(_detached)과 uncertain 세기 (C-01 ② · C-02, 설계 5-1 · 5-2 7 · 9번)."""
from fleet_core.common.commands import (
    CANCELED,
    FORCED_PARTIAL,
    HELD,
    PARTIAL,
    SHIPPED,
    TRIP_RECEIVED,
    TRIP_FILLING_PAUSE,
    TRIP_TRANSPORTING,
    ArmFault,
    ArmFillPaused,
    ArmFillProgress,
    ArmFillResult,
    ArmResetCmd,
    DispatchCmd,
    OrderRecord,
    ReportOrderCmd,
    ReportTripCmd,
)
from fleet_core.orders.recovery import _count, _DetachedHold
from core_helpers import codes
from test_orders_fill_ship import filling, make

A2 = OrderRecord("T-1", {"A": 2})


def test_count_adds_every_value_of_every_dict():
    assert _count({"A": 1}, {}, {"A": 2, "B": 3}) == 6
    assert _count({}) == 0


def test_a_removed_robot_leaves_a_detached_hold_with_counts():
    o = filling(OrderRecord("T-1", {"A": 2, "B": 1}))
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.take_output()
    o.on_robot_removed("r1")
    h = o._detached["T-1"]
    assert isinstance(h, _DetachedHold)
    assert (h.robot, h.reason, h.items, h.placed, h.missing) == (
        "r1", "ROBOT_FAULT", {"A": 2, "B": 1}, {"A": 1}, {})
    assert h.uncertain == {} and h.pending == ""
    assert "T-1" not in o._holds and "T-1" not in [x.order_id for x in o._waiting_orders()]


def test_nothing_placed_but_uncertain_is_a_hold_on_removal():
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {}, "PICK_FAILED", uncertain={"A": 1}))
    o.take_output()
    o.on_robot_removed("r1")
    out = o.take_output()
    assert ReportOrderCmd("T-1", "r1", HELD, {}, {"A": 2}, "robot cleared", "ROBOT_FAULT") in out
    assert "ORDER_REQUEUED" not in codes(out) and o._detached["T-1"].uncertain == {"A": 1}


def test_uncertain_adds_up_per_item_over_results():
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {}, "PICK_FAILED", uncertain={"A": 1}))
    o.step("r1")  # 다시 묻는다
    o.on_arm_report(ArmFillResult("r1", False, {}, "PICK_FAILED", uncertain={"A": 1}))
    assert o._robots["r1"].order.uncertain == {"A": 2}


def test_force_partial_with_only_uncertain_ships_instead_of_parking():
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {}, "PICK_FAILED", uncertain={"A": 1}))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    out = o.take_output()
    assert out[0] == ArmResetCmd("r1")
    assert ReportTripCmd("T-1", "r1", TRIP_TRANSPORTING, {}, {"A": 2}) in out
    assert not any(isinstance(c, ReportOrderCmd) and c.status == CANCELED for c in out)
    assert "T-1" not in o._parked


def test_recognition_pause_with_uncertain_is_not_parked():
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {}, "RECOGNITION_ERROR", uncertain={"A": 1}))
    o.on_arm_report(ArmFillPaused("r1", "workcell", "RECOGNITION_ERROR", "d"))
    out = o.take_output()
    assert ReportTripCmd("T-1", "r1", TRIP_FILLING_PAUSE, {}, {}, "RECOGNITION_ERROR") in out
    assert "T-1" not in o._parked and o._robots["r1"].asked == "paused"


def test_a_detached_hold_off_the_board_is_forgotten():
    o = filling(A2)
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.on_robot_removed("r1")
    o.take_output()
    assert "T-1" in o._detached
    o.on_order_board("RUN", [A2])
    assert "T-1" in o._detached  # 주문판에 남아 있으면 그대로
    o.on_order_board("RUN", [])
    assert "T-1" not in o._detached


# ---- 떨어진 보류의 버튼 (설계 5-1 표 · 풀리는 때, 5-2 4 · 6 · 9번) ----
def removed_hold(placed=None, uncertain=None, order=A2):
    """담는 중 치움으로 만든 떨어진 보류(ROBOT_FAULT). 출력은 비운다."""
    o = filling(order)
    b = o._robots["r1"].order
    b.placed = dict({"A": 1} if placed is None else placed)
    b.uncertain = dict(uncertain or {})
    o.on_robot_removed("r1")
    o.take_output()
    return o


def dispatches(out):
    return [c for c in out if isinstance(c, DispatchCmd)]


def test_force_ship_on_a_removed_robot_hold_reports_the_end_only():
    o = removed_hold(placed={"A": 1})
    assert o.on_force_ship("T-1") == (True, "")
    assert o.take_output() == [ReportOrderCmd("T-1", "r1", PARTIAL, {"A": 1}, {"A": 1}, "force_ship")]
    assert "T-1" in o._detached and "T-1" not in o._final  # 답 전에는 그대로
    o.on_report_applied("T-1", "LATE_REPORT")  # 되살린 것 아님: 어느 답이든 풂
    assert "T-1" not in o._detached and "T-1" in o._final and o.shipped == 1


def test_force_ship_with_everything_placed_is_shipped():
    o = removed_hold(placed={"A": 2})
    assert o.on_force_ship("T-1") == (True, "")
    assert o.take_output() == [ReportOrderCmd("T-1", "r1", SHIPPED, {"A": 2}, {}, "force_ship")]
    o.on_report_applied("T-1", "APPLIED")
    assert "T-1" in o._final and o.shipped == 1


def test_force_ship_with_only_uncertain_reports_partial():
    o = removed_hold(placed={}, uncertain={"A": 1})
    assert o.on_force_ship("T-1") == (True, "")
    assert o.take_output() == [ReportOrderCmd("T-1", "r1", PARTIAL, {}, {"A": 2}, "force_ship")]


def test_force_partial_on_a_detached_hold_is_forced_partial():
    o = removed_hold(placed={"A": 2})
    assert o.on_trip_command("force_partial", "T-1", {}) == (True, "", "")
    assert o.take_output() == [ReportOrderCmd("T-1", "r1", PARTIAL, {"A": 2}, {}, "force_partial",
                                              end_reason=FORCED_PARTIAL)]
    assert o._detached["T-1"].pending == PARTIAL
    o.on_report_applied("T-1", "DUPLICATE")
    assert "T-1" not in o._detached and "T-1" in o._final and o.shipped == 1


def test_requeue_trip_on_a_detached_hold_with_items_is_order_state():
    o = removed_hold(placed={"A": 1})
    ok, code, _ = o.on_trip_command("requeue_trip", "T-1", {})
    assert (ok, code) == (False, "ORDER_STATE")
    assert o.take_output() == [] and o._detached["T-1"].pending == ""


def test_force_buttons_on_a_detached_hold_with_nothing_placed_are_order_state():
    o = make()
    o._detached["T-1"] = _DetachedHold("", "FLEET_RESTART", {"A": 2}, {}, {})
    assert o.on_force_ship("T-1") == (False, "ORDER_STATE")
    assert o.on_trip_command("force_partial", "T-1", {})[:2] == (False, "ORDER_STATE")
    assert o.take_output() == []


def test_requeue_trip_with_nothing_placed_reports_received_then_binds_again():
    o = make()
    o._detached["T-1"] = _DetachedHold("", "FLEET_RESTART", {"A": 2}, {}, {"A": 1})
    o.on_order_board("RUN", [A2])
    assert not dispatches(o.take_output())
    assert o.on_trip_command("requeue_trip", "T-1", {}) == (True, "", "")
    assert o.take_output() == [ReportTripCmd("T-1", "", TRIP_RECEIVED, {}, {"A": 1})]
    o.on_report_applied("T-1", "APPLIED")
    assert len(dispatches(o.take_output())) == 1 and o._carry_missing == {"T-1": {"A": 1}}
    assert "T-1" not in o._detached and "T-1" not in o._final


def test_a_revived_hold_stays_on_a_late_report_and_can_be_pressed_again():
    o = removed_hold(placed={"A": 1})
    o._revived.add("T-1")
    o.on_force_ship("T-1")
    o.take_output()
    o.on_report_applied("T-1", "LATE_REPORT")
    assert o._detached["T-1"].pending == "" and "T-1" not in o._final and o.shipped == 0
    assert o.on_force_ship("T-1") == (True, "")
    o.on_report_applied("T-1", "APPLIED")
    assert "T-1" not in o._detached and "T-1" not in o._revived and "T-1" in o._final


def test_a_second_button_before_the_answer_is_refused():
    o = removed_hold(placed={"A": 1})
    o.on_force_ship("T-1")
    o.take_output()
    assert o.on_force_ship("T-1") == (False, "ORDER_STATE")
    assert o.on_trip_command("force_partial", "T-1", {})[:2] == (False, "ORDER_STATE")
    assert o.take_output() == []


def test_an_answer_for_a_hold_without_a_button_changes_nothing():
    o = removed_hold(placed={"A": 1})
    o.on_report_applied("T-1", "APPLIED")
    assert "T-1" in o._detached and "T-1" not in o._final and o.take_output() == []


def test_requeue_trip_of_an_unknown_trip_is_not_found():
    o = make()
    assert o.on_trip_command("requeue_trip", "X-9", {})[:2] == (False, "NOT_FOUND")


def test_requeue_trip_of_a_robot_bound_hold_is_order_state():
    o = filling(A2)
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("requeue_trip", "T-1", {})[:2] == (False, "ORDER_STATE")
    assert o.take_output() == []


def test_requeue_trip_while_recovering_is_not_ready():
    o = make()
    o._detached["T-1"] = _DetachedHold("", "FLEET_RESTART", {"A": 2}, {}, {})
    o.on_dispatch_gate({"recovery"})
    assert o.on_trip_command("requeue_trip", "T-1", {})[:2] == (False, "NOT_READY")
    assert o.on_force_ship("T-1") == (False, "NOT_READY")


def test_requeue_of_a_stand_order_reports_received_and_dispatches_nothing():
    rl = OrderRecord("T-5", {"box_blue": 1})
    o = make()
    o._detached["T-5"] = _DetachedHold("", "FLEET_RESTART", {"box_blue": 1}, {}, {})
    o.on_order_board("RUN", [rl])
    assert not dispatches(o.take_output())
    assert o.on_trip_command("requeue_trip", "T-5", {}) == (True, "", "")
    assert o.take_output() == [ReportTripCmd("T-5", "", TRIP_RECEIVED, {}, {})]
    o.on_report_applied("T-5", "APPLIED")
    assert not dispatches(o.take_output())
