"""resume_fill([담기 재개] · [보충 불가]) 시험(C-03 설계 4-1).

재배정 대기와 Pode 작업대 대기(asked paused)가 받는다. 뺀 수는 다시 묶어도 이어진다."""
import json

from fleet_core.common.commands import (
    ArmFault,
    ArmFillCmd,
    ArmFillPaused,
    ArmFillPlaced,
    ArmFillResult,
    ArmResetCmd,
    ArmSwapCmd,
    DispatchCmd,
    EventOut,
    OrderRecord,
    ReleaseCmd,
    ReportOrderCmd,
    ReportTripCmd,
)
from test_orders_fill_ship import bound, filling, make

AB = OrderRecord("T-1", {"A": 2, "B": 1})
WAIT_MSG = "팔 재시작 뒤 [복구]를 먼저 누르세요"


def parked(order=AB):
    """ArmFault 뒤 force_partial 0개로 재배정 대기에 보낸 코어. 주문판에는 T-1이 남아 있다."""
    o = filling(order)
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.on_trip_command("force_partial", "T-1", {})
    o.take_output()
    assert o.parked_orders() == ["T-1"]
    return o


def rebind(o, order=AB, robot="r1"):
    """풀린 주문을 주문판에 다시 올려 robot에 묶는다. (묶을 때 출력, 첫 step 출력)을 돌려준다."""
    o.on_order_board("RUN", [order])
    o.take_output()
    # 방금 낸 열린 호출의 번호는 코어가 다음에 쓸 번호 바로 앞이다
    o.on_dispatch_result(o._next_call - 1, True, robot)
    bind_out = o.take_output()
    o.step(robot)
    return bind_out, o.take_output()


def paused(order, placed=None, reason="PICK_FAILED"):
    """담기가 실패 결과 + 일시 중지로 끝나 Pode 작업대 대기(asked paused)가 된 코어."""
    o = filling(order)
    o.on_arm_report(ArmFillResult("r1", False, dict(placed or {}), reason))
    o.on_arm_report(ArmFillPaused("r1", "workcell", reason, "d"))
    o.take_output()
    assert o._robots["r1"].asked == "paused"
    return o


def test_resume_parked_reports_received_and_rebinds_full():
    o = parked()
    assert o.on_trip_command("resume_fill", "T-1", {}) == (True, "", "")
    assert o.take_output() == [ReportTripCmd("T-1", "", "RECEIVED", {}, {})]
    assert o.parked_orders() == []
    bind_out, step_out = rebind(o)
    assert ReportTripCmd("T-1", "r1", "ASSIGNED", {}, {}) in bind_out
    assert step_out == [ReportTripCmd("T-1", "r1", "FILLING", {}, {}),
                        ArmFillCmd("r1", "WORK", "T-1", {"A": 2, "B": 1})]


def test_mark_missing_on_parked_rebinds_with_less():
    o = parked()
    assert o.on_trip_command("resume_fill", "T-1", {"A": 1}) == (True, "", "")
    assert o.take_output() == [ReportTripCmd("T-1", "", "RECEIVED", {}, {"A": 1})]
    bind_out, step_out = rebind(o)
    assert ReportTripCmd("T-1", "r1", "ASSIGNED", {}, {"A": 1}) in bind_out
    assert ArmFillCmd("r1", "WORK", "T-1", {"A": 1, "B": 1}) in step_out
    o.on_arm_report(ArmFillResult("r1", True, {"A": 1, "B": 1}))
    o.step("r1")
    # 줄인 수만 담으면 다 담은 것이라 출고로 간다. 운반 건 보고가 뺀 수를 싣는다(끝 보고는 PARTIAL)
    assert ReportTripCmd("T-1", "r1", "TRANSPORTING", {"A": 1, "B": 1}, {"A": 1}) in o.take_output()


def test_mark_missing_everything_on_parked_cancels_without_robot_commands():
    o = parked()
    assert o.on_trip_command("resume_fill", "T-1", {"A": 2, "B": 1}) == (True, "", "")
    # _cancel_parked와 같은 꼴(end_reason 없음: report_queue가 NOTHING_TO_FILL로 채운다)
    assert o.take_output() == [ReportOrderCmd(
        "T-1", "", "CANCELED", {}, {"A": 2, "B": 1},
        "nothing could be placed, missing {'A': 2, 'B': 1}")]
    assert "T-1" in o._final and o.parked_orders() == []
    assert o._carry_missing == {}


def test_resume_on_a_paused_robot_resets_the_arm_and_asks_again():
    o = paused(OrderRecord("T-1", {"A": 2}))
    assert o.on_trip_command("resume_fill", "T-1", {}) == (True, "", "")
    assert o.take_output() == [ArmResetCmd("r1"), ReportTripCmd("T-1", "r1", "FILLING", {}, {})]
    assert o._robots["r1"].asked == ""
    o.step("r1")
    assert o.take_output() == [ArmFillCmd("r1", "WORK", "T-1", {"A": 2})]


def test_mark_missing_on_a_paused_robot_with_something_left_asks_for_the_rest():
    o = paused(OrderRecord("T-1", {"A": 2, "B": 1}), {"A": 1})
    assert o.on_trip_command("resume_fill", "T-1", {"B": 1}) == (True, "", "")
    assert o.take_output() == [ArmResetCmd("r1"),
                               ReportTripCmd("T-1", "r1", "FILLING", {"A": 1}, {"B": 1})]
    o.step("r1")
    assert o.take_output() == [ArmFillCmd("r1", "WORK", "T-1", {"A": 1})]


def test_mark_missing_on_a_paused_robot_with_nothing_left_ships_partial():
    o = paused(OrderRecord("T-1", {"A": 1, "B": 1}), {"A": 1})
    assert o.on_trip_command("resume_fill", "T-1", {"B": 1}) == (True, "", "")
    out = o.take_output()
    assert out[0] == ArmResetCmd("r1")
    assert isinstance(out[1], DispatchCmd) and out[1].robot_id == "r1"
    assert out[2] == ReportTripCmd("T-1", "r1", "TRANSPORTING", {"A": 1}, {"B": 1})
    assert o._robots["r1"].basket == "FULL"


def test_mark_missing_on_a_paused_robot_with_nothing_placed_cancels():
    o = paused(OrderRecord("T-1", {"A": 1, "B": 1}))
    assert o.on_trip_command("resume_fill", "T-1", {"A": 1, "B": 1}) == (True, "", "")
    assert o.take_output() == [
        ArmResetCmd("r1"),
        ReportOrderCmd("T-1", "r1", "CANCELED", {}, {"A": 1, "B": 1},
                       "nothing could be placed, missing {'A': 1, 'B': 1}"),
        ReleaseCmd("r1")]
    assert "T-1" in o._final


def test_resume_while_waiting_for_arm_recover_is_rejected():
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillResult("r1", False, {}, "PICK_FAILED"))
    o.on_arm_report(ArmFillPaused("r1", "workcell", "PICK_FAILED", "d"))
    o.on_arm_report(ArmFillPlaced("r1", {"A": 1}))
    o.take_output()
    assert o._robots["r1"].asked == "resume_wait"
    expect = (False, "ORDER_STATE", WAIT_MSG)
    assert o.on_trip_command("resume_fill", "T-1", {}) == expect
    assert o.on_trip_command("resume_fill", "T-1", {"A": 1}) == expect
    assert o.take_output() == []


def test_mark_missing_beyond_the_remaining_is_invalid():
    for bad in ({"A": 3}, {"Z": 1}, {"A": 0}, {"A": -1}):
        o = parked()
        ok, code, _ = o.on_trip_command("resume_fill", "T-1", bad)
        assert (ok, code) == (False, "INVALID_REQUEST"), bad
        # 거절은 상태를 바꾸지 않는다
        assert o.parked_orders() == ["T-1"] and o.take_output() == []
        assert o._carry_missing == {}


def test_invalid_mark_on_a_paused_robot_changes_nothing():
    o = paused(OrderRecord("T-1", {"A": 2}), {"A": 1})
    ok, code, _ = o.on_trip_command("resume_fill", "T-1", {"A": 2})  # 남은 1
    assert (ok, code) == (False, "INVALID_REQUEST")
    assert o._robots["r1"].asked == "paused" and o._robots["r1"].order.missing == {}
    assert o.take_output() == []


def test_second_mark_missing_beyond_the_remaining_is_invalid():
    o = paused(OrderRecord("T-1", {"A": 3}))
    assert o.on_trip_command("resume_fill", "T-1", {"A": 1}) == (True, "", "")
    o.take_output()
    o.step("r1")
    o.on_arm_report(ArmFillResult("r1", False, {}, "PICK_FAILED"))
    o.on_arm_report(ArmFillPaused("r1", "workcell", "PICK_FAILED", "d"))
    o.take_output()
    ok, code, _ = o.on_trip_command("resume_fill", "T-1", {"A": 3})  # 남은 2
    assert (ok, code) == (False, "INVALID_REQUEST")
    assert o.on_trip_command("resume_fill", "T-1", {"A": 2})[0] is True


def test_resume_rejects_filling_held_and_unknown():
    o = filling()
    assert o.on_trip_command("resume_fill", "T-1", {})[:2] == (False, "ORDER_STATE")
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.take_output()
    assert o.on_trip_command("resume_fill", "T-1", {})[:2] == (False, "ORDER_STATE")
    assert o.on_trip_command("resume_fill", "T-NOPE", {})[:2] == (False, "NOT_FOUND")
    o = parked()
    assert o.on_trip_command("resume_fill", "T-1", {})[0] is True
    # 대기에서 빠졌고 아직 안 묶인 주문판 주문: 두 번째는 ORDER_STATE
    assert o.on_trip_command("resume_fill", "T-1", {})[:2] == (False, "ORDER_STATE")


def test_resume_after_the_order_left_the_board_is_not_found():
    o = parked()
    o.on_order_board("RUN", [])
    assert o.on_trip_command("resume_fill", "T-1", {})[:2] == (False, "NOT_FOUND")
    o = parked()
    o.on_trip_command("resume_fill", "T-1", {"A": 1})
    assert o._carry_missing == {"T-1": {"A": 1}}
    o.on_order_board("RUN", [])
    assert o._carry_missing == {}


def test_rebound_robot_removed_before_first_fill_keeps_the_marked_missing():
    """R3: 다시 묶인 Pode를 첫 담기 전에 치워도 뺀 수가 이어진다."""
    o = parked()
    o.on_trip_command("resume_fill", "T-1", {"A": 1})
    rebind(o)
    o.take_output()
    o.on_robot_removed("r1")
    out = o.take_output()
    assert ReportTripCmd("T-1", "", "RECEIVED", {}, {"A": 1}) in out
    assert o._carry_missing == {"T-1": {"A": 1}}
    _, step_out = rebind(o, robot="r2")
    assert ArmFillCmd("r2", "WORK", "T-1", {"A": 1, "B": 1}) in step_out


def test_assigned_report_carries_the_marked_missing():
    o = parked()
    o.on_trip_command("resume_fill", "T-1", {"A": 1})
    bind_out, _ = rebind(o)
    assert ReportTripCmd("T-1", "r1", "ASSIGNED", {}, {"A": 1}) in bind_out


def test_parking_again_reports_and_keeps_the_confirmed_missing():
    """다시 묶인 주문이 또 재배정 대기로 가도 FILLING_PAUSE 보고와 다음 꺼내기가 뺀 수를 잃지 않는다."""
    o = parked()
    o.on_trip_command("resume_fill", "T-1", {"A": 1})
    rebind(o)
    o.on_arm_report(ArmFault("r1", "fill", "workcell", "boom"))
    o.on_trip_command("force_partial", "T-1", {})
    out = o.take_output()
    assert ReportTripCmd("T-1", "", "FILLING_PAUSE", {}, {"A": 1}, "ARM_FAULT") in out
    assert o.on_trip_command("resume_fill", "T-1", {"B": 1}) == (True, "", "")
    assert o.take_output() == [ReportTripCmd("T-1", "", "RECEIVED", {}, {"A": 1, "B": 1})]


def test_partial_ship_after_a_paused_mark_missing_goes_on_to_the_swap():
    """작업대 대기에서 [보충 불가]로 출고에 들어가도 asked가 풀려, 출고대에서 교환을 묻는지 지킨다."""
    o = paused(OrderRecord("T-1", {"A": 1, "B": 1}), {"A": 1})
    o.on_trip_command("resume_fill", "T-1", {"B": 1})
    assert o._robots["r1"].asked == ""
    o.on_dispatch_result(o._robots["r1"].outbound_goal, True, "r1")
    o.take_output()
    o.step("r1")
    assert any(isinstance(c, ArmSwapCmd) for c in o.take_output())


def test_canceled_after_a_paused_mark_missing_frees_the_robot_for_the_next_order():
    """작업대 대기에서 [보충 불가]로 취소돼 풀린 로봇이 다음 주문을 묶어 담기를 묻는지 지킨다."""
    nxt = OrderRecord("T-2", {"B": 1})
    o = paused(OrderRecord("T-1", {"A": 1}))
    o.on_trip_command("resume_fill", "T-1", {"A": 1})
    o.take_output()
    o.on_order_board("RUN", [nxt])
    o.take_output()
    o.on_dispatch_result(o._next_call - 1, True, "r1")
    o.take_output()
    o.step("r1")
    assert ArmFillCmd("r1", "WORK", "T-2", {"B": 1}) in o.take_output()


def test_recognition_error_with_nothing_placed_parks_the_order():
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillResult("r1", False, {}, reason="RECOGNITION_ERROR", missing={"A": 1}))
    o.on_arm_report(ArmFillPaused("r1", "workcell", "RECOGNITION_ERROR", ""))
    out = o.take_output()
    assert ReportTripCmd("T-1", "", "FILLING_PAUSE", {}, {}, "RECOGNITION_ERROR") in out
    assert ArmResetCmd("r1") in out and ReleaseCmd("r1") in out
    assert o.parked_orders() == ["T-1"]
    assert o._robots["r1"].asked == ""


def test_recognition_error_after_something_placed_waits_at_the_station():
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, reason="RECOGNITION_ERROR", missing={"A": 1}))
    o.on_arm_report(ArmFillPaused("r1", "workcell", "RECOGNITION_ERROR", ""))
    out = o.take_output()
    assert ReportTripCmd("T-1", "r1", "FILLING_PAUSE", {"A": 1}, {}, "RECOGNITION_ERROR") in out
    assert not any(isinstance(c, ReleaseCmd) for c in out)
    assert o.parked_orders() == []
    assert o._robots["r1"].asked == "paused"


def test_pick_failed_with_nothing_placed_waits_at_the_station():
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillResult("r1", False, {}, reason="PICK_FAILED"))
    o.on_arm_report(ArmFillPaused("r1", "workcell", "PICK_FAILED", ""))
    out = o.take_output()
    assert not any(isinstance(c, ReleaseCmd) for c in out)
    assert o.parked_orders() == []
    assert o._robots["r1"].asked == "paused"


def short_event(order_id, need, short):
    # C-09a ④: detail은 브리지가 그대로 alert.detail(jsonb)에 넣는 JSON, trip_id는 운반 건(= order_id)
    detail = json.dumps({"order_id": order_id, "need": need, "short": short},
                        sort_keys=True, ensure_ascii=False)
    return EventOut("WARN", "RECOGNITION_SHORT", detail, "r1", trip_id=order_id)


def test_recognition_short_event_lists_need_and_short():
    for placed in ({}, {"A": 1}):
        o = filling(OrderRecord("T-1", {"A": 2}))
        o.on_arm_report(ArmFillResult("r1", False, dict(placed), reason="RECOGNITION_ERROR",
                                      missing={"A": 1}))
        assert short_event("T-1", {"A": 2}, {"A": 1}) in o.take_output()
    o = filling(OrderRecord("T-1", {"B": 1, "A": 2}))
    o.on_arm_report(ArmFillResult("r1", False, {}, reason="RECOGNITION_ERROR", missing={"B": 1, "A": 1}))
    assert short_event("T-1", {"A": 2, "B": 1}, {"A": 1, "B": 1}) in o.take_output()
    # 성공 결과 · 다른 사유에는 사건이 없다
    for res in (ArmFillResult("r1", True, {"A": 2}), ArmFillResult("r1", False, {}, reason="PICK_FAILED")):
        o = filling(OrderRecord("T-1", {"A": 2}))
        o.on_arm_report(res)
        assert not any(isinstance(c, EventOut) and c.code == "RECOGNITION_SHORT" for c in o.take_output())


def test_recognition_short_missing_is_not_confirmed_as_missing():
    o = filling(OrderRecord("T-1", {"A": 2}))
    o.on_arm_report(ArmFillResult("r1", False, {"A": 1}, reason="RECOGNITION_ERROR", missing={"A": 1}))
    assert o._robots["r1"].order.missing == {}


def test_repark_keeps_the_marked_missing():
    o = parked()
    o.on_trip_command("resume_fill", "T-1", {"B": 1})
    o.take_output()
    rebind(o)
    o.on_arm_report(ArmFillResult("r1", False, {}, reason="RECOGNITION_ERROR", missing={"A": 2}))
    o.on_arm_report(ArmFillPaused("r1", "workcell", "RECOGNITION_ERROR", ""))
    out = o.take_output()
    assert ReportTripCmd("T-1", "", "FILLING_PAUSE", {}, {"B": 1}, "RECOGNITION_ERROR") in out
    assert o.on_trip_command("resume_fill", "T-1", {}) == (True, "", "")
    assert o.take_output() == [ReportTripCmd("T-1", "", "RECEIVED", {}, {"B": 1})]
