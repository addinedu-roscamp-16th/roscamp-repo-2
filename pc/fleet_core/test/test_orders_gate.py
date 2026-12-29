"""배정 열림 입력(on_dispatch_gate)과 복구 중 버튼 거절 (C-01 ②, 설계 4-1 · 4-2)."""
import pytest
from fleet_core.common.commands import (
    GATE_MODE,
    GATE_MODE_SWITCH,
    GATE_RECOVERY,
    CancelDispatchCmd,
    DispatchCmd,
    DispatchGate,
    OrderRecord,
    ReleaseCmd,
    ReportTripCmd,
)
from test_orders_fill_ship import T1, T2, bound, make
from test_orders_force_ship_removed import fault_while_filling

RECOVERING = "recovering after a fleet restart"


def test_the_gate_names_and_input_are_fixed():
    assert (GATE_MODE, GATE_RECOVERY, GATE_MODE_SWITCH) == ("mode", "recovery", "mode_switch")
    assert DispatchGate(frozenset({"mode"})).reasons == frozenset({"mode"})


def test_a_closed_gate_opens_no_work_call_and_opening_opens_them_once():
    o = make()
    o.on_dispatch_gate(frozenset({"recovery"}))
    o.on_order_board("RUN", [T1, T2])
    assert not [c for c in o.take_output() if isinstance(c, DispatchCmd)]
    o.on_dispatch_gate(frozenset())
    assert [c.station_id for c in o.take_output() if isinstance(c, DispatchCmd)] == ["WORK", "WORK"]
    o.on_dispatch_gate(frozenset())  # 같은 값: 더 내지 않음
    assert o.take_output() == []


def test_closing_the_gate_withdraws_open_calls():
    o = make()
    o.on_order_board("RUN", [T1])
    o.take_output()
    o.on_dispatch_gate(frozenset({"mode"}))
    assert o.take_output() == [CancelDispatchCmd(1)]


def test_a_robot_reaching_work_while_the_gate_is_closed_is_released_not_bound():
    o = make()
    o.on_order_board("RUN", [T1])
    o.take_output()
    o.on_dispatch_gate(frozenset({"mode"}))
    o.take_output()
    o.on_dispatch_result(1, True, "r1")
    out = o.take_output()
    assert ReleaseCmd("r1") in out
    assert not [c for c in out if isinstance(c, ReportTripCmd)]
    assert not any(getattr(c, "code", "") == "ORDER_BOUND" for c in out)
    assert o.order_of("r1") == ""


@pytest.mark.parametrize("reason", ["recovery", "mode_switch"])
def test_buttons_are_not_ready_while_recovering(reason):
    o = fault_while_filling(progress={"A": 1})
    o.on_dispatch_gate(frozenset({reason}))
    o.take_output()
    assert o.on_force_ship("T-1") == (False, "NOT_READY")
    assert o.on_force_ship("NOPE") == (False, "NOT_READY")
    assert o.on_trip_command("force_partial", "T-1", {})[:2] == (False, "NOT_READY")
    assert o.on_trip_command("force_partial", "T-1", {})[2] == RECOVERING
    assert o.on_manual_ship("r1")[:2] == (False, "NOT_READY")
    assert o.on_manual_ship("r1")[2] == RECOVERING
    assert o.take_output() == [] and "T-1" in o._holds


def test_the_mode_gate_alone_does_not_refuse_buttons():
    o = fault_while_filling(progress={"A": 1})
    o.on_dispatch_gate(frozenset({"mode"}))
    assert o.on_force_ship("T-1") == (True, "")


def test_opening_the_gate_lets_buttons_through_again():
    o = fault_while_filling(progress={"A": 1})
    o.on_dispatch_gate(frozenset({"recovery"}))
    assert o.on_force_ship("T-1") == (False, "NOT_READY")
    o.on_dispatch_gate(frozenset())
    assert o.on_force_ship("T-1") == (True, "")
