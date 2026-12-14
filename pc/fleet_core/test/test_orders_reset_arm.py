"""모드 전환 리셋(on_reset)이 팔 작업 쪽 상태도 버리는지 (C-01 ⑤, 설계 5-2 3번, 최종 리뷰 I1).

리셋 뒤 같은 Pode가 새 모드의 주문을 받아 담기를 다시 물을 수 있어야 한다: 팔 고장 보류 · 담는 중 ·
일시 중지가 ArmJobs에 남으면 새 담기가 ArmDeclined로 끝없이 되풀이되거나 영영 묻지 않는다.
교환 중(asked swap)은 결과가 올 때까지 둔다.
"""
from core_helpers import cmds
from fleet_core.common.commands import ArmDropCmd, ArmResetCmd, OrderRecord
from fleet_core.common.params import load_params
from fleet_core.orders.orchestrator import ASK_PAUSED, ASK_SWAP
from orders_and_arm import OrdersAndArm
from stations import STATIONS

OLD = OrderRecord("O-001", {"A": 1, "C": 1})
NEW = OrderRecord("N-001", {"A": 1})


def filling():
    """r1이 OLD를 담는 중(FillCmd가 나간 뒤)인 코어 · 시계 · 그 담기 목표."""
    now = [0.0]
    core = OrdersAndArm(STATIONS, load_params(), ["r1", "r2"], lambda: now[0])
    core.on_order_board("RUN", [OLD])
    core.on_dispatch_result(core._open_calls[0], True, "r1")
    core.step("r1")
    [fill] = cmds(core.take_output(), "FillCmd")
    return core, now, fill


def rebind_and_step(core):
    """새 모드의 주문판으로 r1에 NEW를 묶고 두 번 step한 출력의 FillCmd."""
    core.on_order_board("RUN", [NEW])
    core.take_output()
    core.on_dispatch_result(core._open_calls[0], True, "r1")
    core.take_output()
    core.step("r1")
    core.step("r1")
    return cmds(core.take_output(), "FillCmd")


def test_a_held_robot_asks_the_new_fill_after_the_reset():
    core, now, fill = filling()
    core.on_fill_result(fill.goal_id, False, {}, {"A": 1, "C": 1}, "GRIP_FAILED")
    core.take_output()
    assert core.orders._robots["r1"].held and core.arm._robots["r1"].blocked
    core.on_reset()
    assert core.arm._robots["r1"].blocked == "" and core.arm.attempts("r1") == 0
    [again] = rebind_and_step(core)
    assert (again.order_id, again.items) == ("N-001", {"A": 1})


def test_a_running_fill_is_canceled_by_the_reset():
    core, now, fill = filling()
    core.on_reset()
    out = core.take_output()
    assert [(c.goal_id) for c in cmds(out, "CancelCmd")] == [fill.goal_id]
    assert core.arm._robots["r1"].job is None
    now[0] += load_params().arm_cancel_wait_s + 1  # 취소한 목표의 작업대 기다림을 넘김
    [again] = rebind_and_step(core)
    assert again.order_id == "N-001"


def test_the_late_result_of_a_canceled_fill_changes_nothing():
    core, now, fill = filling()
    core.on_reset()
    core.take_output()
    core.on_fill_result(fill.goal_id, True, {"A": 1, "C": 1}, {})
    core.take_output()
    [again] = rebind_and_step(core)
    assert again.items == {"A": 1}
    assert core.orders._robots["r1"].order.placed == {}


def test_a_late_pause_result_after_the_reset_does_not_leave_the_robot_paused():
    core, now, fill = filling()
    core.on_reset()
    core.take_output()
    core.on_fill_result(fill.goal_id, False, {}, {"A": 1, "C": 1}, "RECOGNITION_ERROR")
    core.take_output()
    assert core.orders._robots["r1"].asked != ASK_PAUSED
    [again] = rebind_and_step(core)
    assert again.order_id == "N-001"


def test_a_paused_robot_asks_the_new_fill_after_the_reset():
    core, now, fill = filling()
    core.on_fill_result(fill.goal_id, False, {"A": 1}, {"C": 1}, "PICK_FAILED")
    core.take_output()
    assert core.orders._robots["r1"].asked == ASK_PAUSED
    core.on_reset()
    [again] = rebind_and_step(core)
    assert again.order_id == "N-001"


def test_the_reset_drops_and_resets_only_robots_with_arm_work():
    core, now, fill = filling()
    core.orders.on_reset()
    out = core.orders.take_output()
    bound = core.orders._robots["r1"].bound
    assert [c for c in out if isinstance(c, (ArmDropCmd, ArmResetCmd))] == [
        ArmDropCmd("r1", False, "O-001", bound), ArmResetCmd("r1")]


def swapping():
    core = OrdersAndArm(STATIONS, load_params(), ["r1", "r2"], lambda: 0.0)
    core.on_order_board("RUN", [NEW])
    core.on_dispatch_result(core._open_calls[0], True, "r1")
    core.step("r1")
    [fill] = cmds(core.take_output(), "FillCmd")
    core.on_fill_result(fill.goal_id, True, {"A": 1}, {})
    core.step("r1")
    [goal] = cmds(core.take_output(), "DispatchCmd")
    core.on_dispatch_result(goal.goal_id, True, "r1")
    core.step("r1")
    [swap] = cmds(core.take_output(), "SwapCmd")
    return core, swap


def test_a_swap_in_progress_keeps_waiting_for_its_result():
    core, swap = swapping()
    core.on_reset()
    out = core.take_output()
    assert not cmds(out, "CancelCmd")
    assert core.orders._robots["r1"].asked == ASK_SWAP
    core.step("r1")
    assert not cmds(core.take_output(), "SwapCmd")
    assert core.orders._robots["r1"].asked == ASK_SWAP
    core.on_swap_result(swap.goal_id, True, True, True)
    out = core.take_output()
    assert cmds(out, "ReleaseCmd") and core.orders._robots["r1"].asked == ""
