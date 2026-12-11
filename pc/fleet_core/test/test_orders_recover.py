"""되살리기(on_recover, F-1 판정) · 리셋 · 되살린 보류 조회 · 바구니 확인 (C-01 ②, 설계 4-1 · 5-2 2 · 3 · 6번)."""
from fleet_core.common.commands import (
    PARTIAL,
    TRIP_ASSIGNED,
    ArmFillCmd,
    BasketChecked,
    DispatchCmd,
    EventOut,
    OpenTripIn,
    OrderRecord,
    RecoverTrips,
    ReportOrderCmd,
    ReportTripCmd,
    ResetOrders,
)
from fleet_core.orders.orchestrator import _LastFinal
from test_orders_fill_ship import make

A2 = OrderRecord("T-1", {"A": 2})
B1 = OrderRecord("T-2", {"B": 1})
C1 = OrderRecord("T-3", {"C": 1})


def trip(trip_id, status, reason="", robot="", items=None, placed=None, missing=None):
    return OpenTripIn(trip_id, status, reason, robot, dict(items or {"A": 2}),
                      dict(placed or {}), dict(missing or {}))


def goals(out):
    return [c.goal_id for c in out if isinstance(c, DispatchCmd)]


def revived_hold(placed=None):
    o = make()
    o.on_order_board("RUN", [A2])
    o.on_recover(frozenset({"T-1"}),
                 (trip("T-1", "HELD", "FLEET_RESTART", "r1", placed=placed),))
    o.take_output()
    return o


def test_the_recovery_inputs_have_fixed_shapes():
    t = trip("T-1", "HELD", "ARM_FAULT", "r1", placed={"A": 1}, missing={"A": 1})
    assert (t.trip_id, t.status, t.reason, t.robot_id, t.items, t.placed, t.missing) == (
        "T-1", "HELD", "ARM_FAULT", "r1", {"A": 2}, {"A": 1}, {"A": 1})
    r = RecoverTrips(frozenset({"T-1"}), (t,))
    assert (r.board_ids, r.trips) == (frozenset({"T-1"}), (t,))
    assert ResetOrders() == ResetOrders()
    b = BasketChecked("r1", "NONE")
    assert (b.robot, b.basket) == ("r1", "NONE")


def test_f1_listed_board_only_and_new_after_the_judge():
    o = make()
    o.on_dispatch_gate(frozenset({"recovery"}))
    o.on_order_board("RUN", [A2, B1])                                 # T-1, T-2
    o.on_recover(frozenset({"T-1", "T-2"}), (trip("T-1", "RECEIVED"),))
    o.on_order_board("RUN", [A2, B1, C1])                             # T-3: 판정 뒤 새 주문
    o.on_dispatch_gate(frozenset())
    assert [x.order_id for x in o._waiting_orders()] == ["T-1", "T-3"]  # T-2는 _final
    assert "T-2" in o._final


def test_an_id_not_on_the_judging_board_is_left_alone():
    o = make()
    o.on_order_board("RUN", [A2])
    o.on_recover(frozenset({"T-1"}), ())
    assert o._final == {"T-1"}
    o.on_order_board("RUN", [A2, B1])
    assert [x.order_id for x in o._waiting_orders()] == ["T-2"]


def test_held_trips_come_back_as_revived_detached_holds_not_bound():
    o = make()
    o.on_order_board("RUN", [A2])
    o.on_recover(frozenset({"T-1"}),
                 (trip("T-1", "HELD", "FLEET_RESTART", "r1", placed={"A": 1}),))
    h = o._detached["T-1"]
    assert (h.robot, h.reason, h.items, h.placed, h.missing, h.pending) == (
        "r1", "FLEET_RESTART", {"A": 2}, {"A": 1}, {}, "")
    assert "T-1" in o._revived and "T-1" not in o._holds
    assert o.order_of("r1") == ""
    assert o.has_revived_hold("r1") and not o.has_revived_hold("r2")
    assert o._waiting_orders() == []


def test_a_removal_hold_is_not_a_revived_hold():
    o = make()
    o.on_order_board("RUN", [A2])
    o._detached["T-1"] = revived_hold()._detached["T-1"]   # 같은 꼴, 되살린 표시만 없음
    assert not o.has_revived_hold("r1")


def test_a_parked_trip_comes_back_parked():
    o = make()
    o.on_order_board("RUN", [A2])
    o.on_recover(frozenset({"T-1"}), (trip("T-1", "FILLING_PAUSE", "ARM_FAULT", placed={"A": 1}),))
    assert "T-1" in o.parked_orders() and "T-1" in o._revived
    b = o._parked["T-1"]
    assert (b.order_id, b.items, b.placed, b.missing) == ("T-1", {"A": 2}, {"A": 1}, {})
    assert o._waiting_orders() == []
    o.take_output()
    assert o.on_trip_command("resume_fill", "T-1", {}) == (True, "", "")
    assert "T-1" not in o._parked and "T-1" not in o._revived


def test_cancelling_a_revived_parked_trip_forgets_it():
    o = make()
    o.on_order_board("RUN", [A2])
    o.on_recover(frozenset({"T-1"}), (trip("T-1", "FILLING_PAUSE"),))
    assert o.on_trip_command("abort_trip", "T-1", {}) == (True, "", "")
    assert "T-1" not in o._parked and "T-1" not in o._revived and "T-1" in o._final


def test_a_received_trip_carries_its_missing_to_the_next_assignment():
    # [보충 불가] 반영 직후 재시작
    o = make()
    o.on_order_board("RUN", [A2])
    o.on_recover(frozenset({"T-1"}), (trip("T-1", "RECEIVED", missing={"A": 1}),))
    assert o._carry_missing == {"T-1": {"A": 1}}
    g = goals(o.take_output())
    assert g
    o.on_dispatch_result(g[0], True, "r1")
    assert ReportTripCmd("T-1", "r1", TRIP_ASSIGNED, {}, {"A": 1}) in o.take_output()
    o.step("r1")
    assert ArmFillCmd("r1", "WORK", "T-1", {"A": 1}) in o.take_output()


def test_a_received_trip_without_missing_leaves_nothing():
    o = make()
    o.on_order_board("RUN", [A2])
    o.on_recover(frozenset({"T-1"}), (trip("T-1", "RECEIVED"),))
    assert o._carry_missing == {} and not o._detached and not o._parked and not o._final
    assert [x.order_id for x in o._waiting_orders()] == ["T-1"]


def test_other_statuses_are_skipped_with_a_warning():
    o = make()
    o.on_order_board("RUN", [A2])
    o.take_output()
    o.on_recover(frozenset({"T-1"}), (trip("T-1", "FILLING", robot="r1"),
                                      trip("T-2", "FILLING_PAUSE", robot="r2")))
    out = o.take_output()
    assert EventOut("WARN", "INPUT_REJECTED",
                    "recover: T-1 FILLING skipped, the bridge should have changed it", "r1",
                    "T-1") in out
    assert EventOut("WARN", "INPUT_REJECTED",
                    "recover: T-2 FILLING_PAUSE skipped, the bridge should have changed it",
                    "r2", "T-2") in out
    assert not o._detached and not o._parked and not o._revived and not o._carry_missing
    assert not o._final


def test_a_revived_hold_survives_a_board_without_it_and_is_not_bound_again():
    o = make()
    o.on_dispatch_gate(frozenset({"recovery"}))
    o.on_order_board("RUN", [A2])
    o.on_recover(frozenset({"T-1"}), (trip("T-1", "HELD", "ARM_FAULT", "r1", placed={"A": 1}),))
    o.on_dispatch_gate(frozenset())
    h = o._detached["T-1"]
    o.on_order_board("RUN", [])
    assert o._detached["T-1"] is h and o.has_revived_hold("r1")
    o.on_order_board("RUN", [A2])
    assert not goals(o.take_output())
    assert o._detached["T-1"] is h and o._waiting_orders() == []


def test_a_revived_parked_trip_survives_a_board_without_it():
    o = make()
    o.on_order_board("RUN", [A2])
    o.on_recover(frozenset({"T-1"}), (trip("T-1", "FILLING_PAUSE"),))
    o.on_order_board("RUN", [])
    o.on_order_board("RUN", [A2])
    assert "T-1" in o.parked_orders() and o._waiting_orders() == []


def test_a_late_report_keeps_a_revived_hold():
    o = revived_hold(placed={"A": 1})
    assert o.on_force_ship("T-1") == (True, "")
    o.on_report_applied("T-1", "LATE_REPORT")
    assert "T-1" in o._detached and "T-1" not in o._final and o.has_revived_hold("r1")
    assert o.on_force_ship("T-1") == (True, "")                      # 보류 유지: 다시 누를 수 있음
    o.on_report_applied("T-1", "DUPLICATE")
    assert "T-1" not in o._detached and not o.has_revived_hold("r1")


def test_recover_keeps_a_pending_detached_hold():
    # 버튼 보고의 답을 기다리는 보류에 목록이 다시 오면 덮어쓰지 않는다(답이 와야 풀림)
    o = revived_hold(placed={"A": 1})
    assert o.on_force_ship("T-1") == (True, "")
    out = o.take_output()
    assert ReportOrderCmd("T-1", "r1", PARTIAL, {"A": 1}, {"A": 1}, "force_ship") in out
    h = o._detached["T-1"]
    o.on_recover(frozenset({"T-1"}), (trip("T-1", "HELD", "ARM_FAULT", "r1", placed={"A": 2}),))
    out = o.take_output()
    assert o._detached["T-1"] is h and h.pending == PARTIAL and h.placed == {"A": 1}
    assert [e.code for e in out if isinstance(e, EventOut)] == ["INPUT_REJECTED"]
    assert [e.trip_id for e in out if isinstance(e, EventOut)] == ["T-1"]
    o.on_report_applied("T-1", "APPLIED")
    assert "T-1" not in o._detached and "T-1" in o._final


def test_reset_empties_everything_but_the_robots():
    T4, T5 = OrderRecord("T-4", {"A": 2}), OrderRecord("T-5", {"B": 1})
    o = make()
    o.on_order_board("RUN", [T5, A2, B1, C1, T4])
    o.on_recover(frozenset({"T-1", "T-2", "T-3", "T-4", "T-5"}),
                 (trip("T-1", "HELD", "FLEET_RESTART", "r2", placed={"A": 1}),
                  trip("T-2", "FILLING_PAUSE", items={"B": 1}),
                  trip("T-4", "RECEIVED", missing={"A": 1}),
                  trip("T-5", "RECEIVED", items={"B": 1})))
    assert o._final == {"T-3"} and o._carry_missing and o._parked and o._detached
    o.on_dispatch_result(goals(o.take_output())[0], True, "r1")      # r1에 T-5
    assert o.robot_view("r1")["stage"] == "FILLING" and o.order_of("r1") == "T-5"
    o._holds["T-9"] = ("r2", "ARM_FAULT")
    o._last_final["r2"] = _LastFinal("T-8", "SHIPPED")
    bound_before, basket_before = o._robots["r1"].bound, o._robots["r1"].basket
    o.on_reset()
    assert not (o._holds or o._detached or o._revived or o._parked or o._final
                or o._last_final or o._carry_missing)
    assert o.order_of("r1") == "" and o.robot_view("r1")["stage"] == ""
    rec = o._robots["r1"]
    assert (rec.bound, rec.basket, rec.held, rec.asked) == (bound_before, basket_before, "", "")
    assert not o.has_revived_hold("r2")


def test_reset_keeps_a_swapping_robot():
    o = make()
    o._robots["r1"].stage = "SWAPPING"
    o._robots["r1"].basket = "FULL"
    o._robots["r1"].outbound_goal = 7
    o.on_reset()
    rec = o._robots["r1"]
    assert (rec.stage, rec.basket, rec.outbound_goal) == ("SWAPPING", "FULL", 7)


def test_basket_checked_sets_the_basket():
    o = make()
    o.take_output()
    o.on_basket_checked("r1", "NONE")
    assert o.robot_view("r1")["basket"] == "NONE" and o.take_output() == []
    o.on_basket_checked("r9", "EMPTY")
    o.on_basket_checked("r1", "FULL")
    assert o.robot_view("r1")["basket"] == "NONE" and o.take_output() == []
    o.on_basket_checked("r1", "EMPTY")
    assert o.robot_view("r1")["basket"] == "EMPTY"
