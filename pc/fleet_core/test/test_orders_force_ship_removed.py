"""주문 코어 강제 출고(팔 고장 보류)와 로봇 치움 (pseudocode.md 5장, 설계 v2.4)."""
from fleet_core.common.commands import (
    HELD,
    PARTIAL,
    TRIP_RECEIVED,
    TRIP_TRANSPORTING,
    ArmDropCmd,
    ArmFault,
    ArmFillResult,
    ArmResetCmd,
    ArmSwapCmd,
    DispatchCmd,
    EventOut,
    OrderRecord,
    ReportOrderCmd,
    ReportTripCmd,
)
from test_orders_fill_ship import at_outbound, filling, make

A2 = OrderRecord("T-1", {"A": 2})


def fault_while_filling(order=A2, progress=None):
    """담는 중(asked fill)에 ArmFault가 나 팔 고장 보류가 된 코어."""
    o = filling(order)
    if progress:
        from fleet_core.common.commands import ArmFillProgress
        o.on_arm_report(ArmFillProgress("r1", progress))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    return o


def test_force_ship_on_an_arm_fault_hold_while_filling_ships_what_was_placed():
    """담은 것이 있는 팔 고장 보류를 강제 출고하면 출고로 가고 PARTIAL로 끝나는지 지킨다."""
    o = fault_while_filling(progress={"A": 1})
    assert o.on_force_ship("T-1") == (True, "")
    out = o.take_output()
    assert out[0] == ArmResetCmd("r1")
    assert any(isinstance(c, DispatchCmd) and c.robot_id == "r1" for c in out)
    assert ReportTripCmd("T-1", "r1", TRIP_TRANSPORTING, {"A": 1}, {"A": 1}, "") in out
    assert o._holds == {} and o._robots["r1"].held == ""
    # 출고대에 닿아 교환이 끝나면 PARTIAL
    goal = [c for c in out if isinstance(c, DispatchCmd)][0].goal_id
    o.on_dispatch_result(goal, True, "r1")
    o.take_output()
    o.step("r1")
    o.take_output()
    from fleet_core.common.commands import ArmSwapResult
    o.on_arm_report(ArmSwapResult("r1", True, True))
    assert ReportOrderCmd("T-1", "r1", PARTIAL, {"A": 1}, {"A": 1}, "") in o.take_output()


def test_force_ship_with_nothing_placed_is_refused():
    """담은 것이 없는 담는 중 보류는 거절하고 보류 · 로봇 연결을 그대로 두는지 지킨다(C-04 P1-3:
    관리자 0개는 바구니 · 쥔 상품 확인 창이 있는 force_partial로 모음)."""
    o = fault_while_filling()
    assert o.on_force_ship("T-1") == (False, "ORDER_STATE")
    assert o.take_output() == []
    assert "T-1" in o._holds and o._robots["r1"].held == "ARM_FAULT"
    assert o.order_of("r1") == "T-1"


def test_force_ship_on_a_swap_hold_resets_the_arm_and_swaps_again():
    """교환 중 팔 고장 보류를 강제 출고하면 팔을 초기화하고 다음 step에서 교환을 다시 묻는지."""
    o, _ = at_outbound()
    o.step("r1")
    o.take_output()
    o.on_arm_report(ArmFault("r1", "swap", "arm_ship", "boom"))
    o.take_output()
    assert o.on_force_ship("T-1") == (True, "")
    assert o.take_output() == [ArmResetCmd("r1")]
    o.step("r1")
    assert o.take_output() == [ArmSwapCmd("r1", "OUTBOUND", "T-1", True, True)]


def test_force_ship_takes_a_robot_fault_hold_from_removal():
    """치움으로 생긴 ROBOT_FAULT 보류도 받아 끝 보고만 내는지 지킨다(설계 5-2 9번)."""
    o = fault_while_filling(progress={"A": 1})
    o.on_robot_removed("r1")
    o.take_output()
    assert o.on_force_ship("T-1") == (True, "")
    assert o.take_output() == [ReportOrderCmd("T-1", "r1", PARTIAL, {"A": 1}, {"A": 1}, "force_ship")]


def test_force_ship_takes_an_arm_fault_hold_with_only_uncertain():
    """담은 것 0이어도 uncertain이 있으면 담은 수로 세어 받는다(설계 5-1, force_partial과 같은 셈)."""
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", False, {}, "PICK_FAILED", uncertain={"A": 1}))
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_force_ship("T-1") == (True, "")
    out = o.take_output()
    assert out[0] == ArmResetCmd("r1")
    assert ReportTripCmd("T-1", "r1", TRIP_TRANSPORTING, {}, {"A": 2}) in out


def test_force_ship_refuses_a_robot_that_is_not_held():
    """held가 아닌 로봇의 주문(담는 중)은 NOT_HELD로 거절하고 아무것도 내지 않는지 지킨다."""
    o = filling(A2)
    o._holds["T-1"] = ("r1", "ARM_FAULT")  # 보류 목록에는 있으나 로봇이 held가 아닌 어긋난 상태
    assert o.on_force_ship("T-1") == (False, "ORDER_STATE")
    assert o.take_output() == []


def test_second_force_ship_is_refused():
    """같은 강제 출고가 두 번 오면 두 번째는 거절하고 출력이 없는지 지킨다."""
    o = fault_while_filling(progress={"A": 1})
    assert o.on_force_ship("T-1") == (True, "")
    o.take_output()
    assert o.on_force_ship("T-1") == (False, "ORDER_STATE")
    assert o.take_output() == []


def test_force_ship_unknown_order():
    """주문판에도 로봇에도 없는 주문은 NOT_FOUND인지 지킨다."""
    o = make()
    assert o.on_force_ship("X-9") == (False, "NOT_FOUND")


def test_force_ship_order_only_on_the_board_is_order_state():
    """주문판에만 있는 주문은 ORDER_STATE인지 지킨다."""
    o = make()
    o.on_order_board("RUN", [A2])
    o.take_output()
    assert o.on_force_ship("T-1") == (False, "ORDER_STATE")


def test_removed_robot_with_placed_items_reports_robot_fault_hold():
    """담는 중 치우면 팔 작업을 버리고 담은 것으로 HELD(ROBOT_FAULT)를 보고하는지 지킨다."""
    o = filling(A2)
    from fleet_core.common.commands import ArmFillProgress
    o.on_arm_report(ArmFillProgress("r1", {"A": 1}))
    o.take_output()
    bound_no = o._robots["r1"].bound
    o.on_robot_removed("r1")
    out = o.take_output()
    assert out[0] == ArmDropCmd("r1", False, "T-1", bound_no)
    assert ReportOrderCmd("T-1", "r1", HELD, {"A": 1}, {"A": 1}, "robot cleared",
                          "ROBOT_FAULT") in out
    assert o.order_of("r1") == ""
    assert o._robots["r1"].asked == "" and o._robots["r1"].stage == ""
    # 다시 배정되지 않는다: 주문판을 다시 받아도 열린 호출이 없다
    o.on_order_board("RUN", [A2])
    assert not [c for c in o.take_output() if isinstance(c, DispatchCmd)]


def test_removed_robot_with_nothing_placed_requeues_the_order():
    """담은 것이 없으면 ORDER_REQUEUED를 내고 주문이 대기로 돌아가 새 WORK 호출이 열리는지."""
    o = filling(A2)
    o.on_robot_removed("r1")
    out = o.take_output()
    assert any(isinstance(c, EventOut) and c.code == "ORDER_REQUEUED" and c.level == "INFO"
               for c in out)
    assert ReportTripCmd("T-1", "", TRIP_RECEIVED, {}, {}) in out
    assert any(isinstance(c, DispatchCmd) and c.robot_id == "" for c in out)
    assert o.order_of("r1") == ""


def test_removed_held_robot_clears_the_hold():
    """팔 고장 보류 로봇을 치우면 held가 풀리고 담은 것에 따라 두 경우로 갈리는지 지킨다."""
    o = fault_while_filling()
    o.on_robot_removed("r1")
    out = o.take_output()
    assert o._robots["r1"].held == ""
    assert any(isinstance(c, EventOut) and c.code == "ORDER_REQUEUED" for c in out)
    assert "T-1" not in o._holds
    o = fault_while_filling(progress={"A": 1})
    o.on_robot_removed("r1")
    out = o.take_output()
    assert o._robots["r1"].held == ""
    assert any(isinstance(c, ReportOrderCmd) and c.status == HELD
               and c.hold_reason == "ROBOT_FAULT" for c in out)
    h = o._detached["T-1"]
    assert (h.robot, h.reason, h.placed) == ("r1", "ROBOT_FAULT", {"A": 1})
    assert "T-1" not in o._holds


def test_removed_robot_late_fill_result_is_ignored():
    """치움 뒤 그 묶음의 늦은 담기 결과가 출력도 수량 변화도 내지 않는지 지킨다."""
    o = filling(A2)
    o.on_robot_removed("r1")
    calls = [c for c in o.take_output() if isinstance(c, DispatchCmd)]
    o.on_dispatch_result(calls[0].goal_id, True, "r2")  # 같은 주문이 다른 로봇에 다시 묶임
    o.take_output()
    assert o.order_of("r2") == "T-1"
    o.on_arm_report(ArmFillResult("r1", True, {"A": 2}, ""))
    assert o.take_output() == []
    assert o.robot_view("r2")["placed"] == {}


def test_late_outbound_dispatch_result_after_removal_is_ignored():
    """치움 뒤 늦게 온 출고 배차 결과가 출력을 내지 않는지 지킨다."""
    # TRANSPORTING 동안(도착 결과 전) 실제 출고 goal id를 잡는다.
    o = filling(A2)
    o.on_arm_report(ArmFillResult("r1", True, {"A": 2}, ""))
    o.take_output()
    o.step("r1")
    goal = o._robots["r1"].outbound_goal
    assert goal is not None
    o.on_robot_removed("r1")
    o.take_output()
    o.on_dispatch_result(goal, True, "r1")
    assert [c for c in o.take_output() if not isinstance(c, (DispatchCmd,))] == []


# ---- 다시 투입 (pseudocode 5장) ----
def test_reinstate_with_none_basket_fetches_empty_basket_and_is_not_bindable():
    """바구니 NONE으로 다시 넣으면 기록이 새로 만들어지고 ArmResetCmd(forget=True)가 나가며,
    빈 바구니를 받기 전에는 대기 주문에 묶이지 않고 첫 step이 OUTBOUND로 보내는지 지킨다."""
    o = make(("r1",))
    o.on_robot_removed("r1")
    o.take_output()
    o.on_robot_reinstated("r1", "NONE")
    assert o.take_output() == [ArmResetCmd("r1", forget=True)]
    assert o._robots["r1"].basket == "NONE"
    o.on_order_board("RUN", [A2])
    o.take_output()
    o.step("r1")
    out = o.take_output()
    disp = [c for c in out if isinstance(c, DispatchCmd)]
    assert len(disp) == 1 and disp[0].robot_id == "r1" and disp[0].station_id == "OUTBOUND"
    # 작업대 호출 결과가 와도 NONE 바구니라 묶이지 않는다.
    assert o.order_of("r1") == ""


def test_reinstate_with_empty_basket_is_bindable():
    """바구니 EMPTY로 다시 넣으면 대기 주문에 묶이는지 지킨다."""
    o = make(("r1",))
    o.on_order_board("RUN", [A2])
    call = [c for c in o.take_output() if isinstance(c, DispatchCmd)][0]
    o.on_robot_removed("r1")
    o.on_robot_reinstated("r1", "EMPTY")
    assert ArmResetCmd("r1", forget=True) in o.take_output()
    o.on_dispatch_result(call.goal_id, True, "r1")
    assert o.order_of("r1") == "T-1"
