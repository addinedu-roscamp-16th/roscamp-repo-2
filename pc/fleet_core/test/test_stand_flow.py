"""RL 세우기 흐름(StandFlow, RL 계획 2): 시작 조건 · 결과 대응 · 시간 한도. 시각은 숫자로 넣는다."""
from dataclasses import replace

import pytest
from fleet_core.common.commands import StandCancelCmd, StandCmd
from fleet_core.common.params import load_params
from fleet_core.orders.stand import StandFlow, StandOutcome, judge_stand

KIND = "box_blue"


def _params(**over):
    return replace(load_params(), stand_enabled=True, **over)


def _flow(**over):
    flow = StandFlow(_params(**over))
    flow.set_ready(True)
    flow.basket_ready()
    return flow


def _fail(flow, cmd, reason, box_at="PLATE", home_pending=False):
    return flow.on_result(cmd.trip_id, cmd.attempt, False, reason, box_at, home_pending)


def _ok(flow, cmd, home_pending=False):
    return flow.on_result(cmd.trip_id, cmd.attempt, True, "", "BASKET", home_pending)


# ---- judge_stand 대응표: 위에서 먼저 맞는 줄 ----
@pytest.mark.parametrize(
    ("success", "reason", "box_at", "cancel_why", "timed_out", "kind", "trip_reason"), [
        (True, "", "BASKET", "ESTOP", True, "SHIPPED", ""),
        (False, "CANCELED", "GRIPPER", "ESTOP", False, "HOLD", "ESTOP"),
        (False, "CANCELED", "PLATE", "ABORT", False, "ABORTED", ""),
        (False, "CANCELED", "PLATE", "", True, "HOLD", "ARM_FAULT"),
        (False, "NOT_READY", "PLATE", "", False, "NOT_STARTED", ""),
        (False, "REJECTED", "PLATE", "", False, "NOT_STARTED", ""),
        (False, "MODE_MISMATCH", "PLATE", "", False, "NOT_STARTED", ""),
        (False, "LOCK_RELEASED", "PLATE", "", False, "NOT_STARTED", ""),
        (False, "PICK_FAILED", "GRIPPER", "", False, "HOLD", "ARM_FAULT"),
        (False, "RECOGNITION_ERROR", "PLATE", "", False, "PAUSE", "RECOGNITION_ERROR"),
        (False, "STAND_FAILED", "PLATE", "", False, "PAUSE", "PICK_FAILED"),
        (False, "PICK_FAILED", "UNKNOWN", "", False, "PAUSE", "PICK_FAILED"),
        (False, "ARM_FAULT", "PLATE", "", False, "HOLD", "ARM_FAULT"),
        (False, "UNKNOWN_TARGET", "PLATE", "", False, "HOLD", "ARM_FAULT"),
        (False, "LOAD_MISS", "BASKET", "", False, "HOLD", "ARM_FAULT"),
        (False, "LOCK_RELEASED", "UNKNOWN", "", False, "HOLD", "ARM_FAULT"),
        (False, "CANCELED", "PLATE", "", False, "HOLD", "ARM_FAULT"),
    ])
def test_judge_table(success, reason, box_at, cancel_why, timed_out, kind, trip_reason):
    got = judge_stand(success, reason, box_at, cancel_why, timed_out, "PICKING")
    detail = "" if kind in ("SHIPPED", "NOT_STARTED") else f"{reason} phase=PICKING box_at={box_at}"
    assert got == (kind, trip_reason, detail)


@pytest.mark.parametrize(("box_at", "home_pending"), [
    ("UNKNOWN", True), ("UNKNOWN", False), ("PLATE", True), ("GRIPPER", False), ("", False)])
def test_not_ready_after_moving_holds(box_at, home_pending):
    # 노드가 시작 자세로 움직인 뒤 온도 검사로 NOT_READY를 내면 box_at UNKNOWN · home_pending true(PR #106)
    got = judge_stand(False, "NOT_READY", box_at, "", False, "DETECTING", home_pending)
    assert got == ("HOLD", "ARM_FAULT", f"NOT_READY phase=DETECTING box_at={box_at}")


def test_not_ready_before_moving_is_sent_again():
    assert judge_stand(False, "NOT_READY", "PLATE", "", False, "", False) == ("NOT_STARTED", "", "")


def test_not_ready_after_moving_through_the_flow_holds_and_blocks():
    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    out = _fail(flow, cmd, "NOT_READY", box_at="UNKNOWN", home_pending=True)
    assert (out.kind, out.reason) == ("HOLD", "ARM_FAULT")
    assert flow.retry_trip == "" and flow.blocked


def test_judge_no_result():
    kind, reason, detail = judge_stand(False, "NO_RESULT", "", "", False, "LOADING")
    assert (kind, reason) == ("HOLD", "ARM_FAULT")
    assert detail.startswith("no result")


def test_not_ready_after_detecting_feedback_is_not_started():
    # 실물 노드는 DETECTING 뒤에도 HOME · 온도 검사로 NOT_READY를 낸다(#103). 시작 여부는 결과 코드로만
    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    flow.on_feedback(cmd.trip_id, cmd.attempt, "DETECTING")
    out = _fail(flow, cmd, "NOT_READY")
    assert out == StandOutcome("t1", "NOT_STARTED")


def test_start_conditions():
    flow = StandFlow(load_params())  # 기본은 설정 꺼짐
    flow.set_ready(True)
    flow.basket_ready()
    assert flow.can_start(True, 0.0) is False

    flow = _flow()
    assert flow.can_start(True, 0.0) is True
    assert flow.can_start(False, 0.0) is False  # 운영 조건(run_ok)

    flow.set_ready(False)
    assert flow.can_start(True, 0.0) is False
    flow.set_ready(True)

    flow = StandFlow(_params())
    flow.set_ready(True)
    assert flow.can_start(True, 0.0) is False  # 바구니 없음

    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    assert isinstance(cmd, StandCmd) and cmd == StandCmd("t1", 1, KIND)
    assert flow.can_start(True, 1.0) is False  # job 있음

    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    _fail(flow, cmd, "STAND_FAILED", home_pending=True)
    assert flow.blocked is True
    assert flow.can_start(True, 100.0) is False  # 막힘


def test_one_box_per_basket():
    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    out = _ok(flow, cmd)
    assert out == StandOutcome("t1", "SHIPPED")
    assert flow.basket is False
    assert flow.can_start(True, 1.0) is False
    flow.basket_ready()
    assert flow.can_start(True, 1.0) is True


def test_home_pending_blocks_until_button():
    flow = _flow()
    out = _ok(flow, flow.start("t1", KIND, 0.0), home_pending=True)
    assert out.kind == "SHIPPED" and out.arm_error is True
    assert flow.blocked is True
    flow.basket_ready()
    assert flow.blocked is False

    flow = _flow()
    _ok(flow, flow.start("t1", KIND, 0.0), home_pending=True)
    flow.clear_block()
    assert flow.blocked is False

    for reason, box_at in (("STAND_FAILED", "PLATE"), ("PICK_FAILED", "PLATE"),
                           ("LOAD_MISS", "BASKET"), ("ARM_FAULT", "GRIPPER")):
        flow = _flow()
        out = _fail(flow, flow.start("t1", KIND, 0.0), reason, box_at, home_pending=True)
        assert flow.blocked is True, reason
        # PAUSE는 FILL_FAILED가 없어 ARM_ERROR가 필요하고, HOLD(ARM_FAULT)는 FILL_FAILED로 알림
        assert out.arm_error is (out.kind == "PAUSE"), reason


def test_attempt_and_stale_result():
    flow = _flow()
    first = flow.start("t1", KIND, 0.0)
    _fail(flow, first, "NOT_READY")
    second = flow.start("t2", KIND, 10.0)
    assert second.attempt == 2
    assert flow.on_result("t1", 1, True, "", "BASKET", False) is None
    assert flow.job.trip_id == "t2" and flow.job.attempt == 2
    flow.on_feedback("t1", 1, "LOADING")  # 다른 번호는 무시
    flow.reset()
    flow.set_ready(True)
    flow.basket_ready()
    assert flow.start("t3", KIND, 20.0).attempt == 3


def test_not_ready_does_not_cancel():
    flow = _flow()
    flow.start("t1", KIND, 0.0)
    flow.set_ready(False)
    assert flow.check(10.0) == []
    assert flow.job is not None and flow.job.cancel_why == ""


def test_not_started_retry_wait_and_limit():
    p = _params()
    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    assert _fail(flow, cmd, "NOT_READY").kind == "NOT_STARTED"
    assert flow.retry_trip == "t1"
    t = 1.0
    assert flow.can_start(True, t) is False
    assert flow.can_start(True, t + p.arm_retry_wait_s - 0.1) is False
    assert flow.can_start(True, t + p.arm_retry_wait_s) is True

    # 같은 건에 NOT_READY가 move_retry_limit번을 넘게 이어지면 보류
    flow = _flow()
    outs = []
    for n in range(p.move_retry_limit + 1):
        cmd = flow.start("t1", KIND, float(n * 10))
        outs.append(_fail(flow, cmd, "NOT_READY"))
    assert all(o.kind == "NOT_STARTED" for o in outs[:-1])
    assert outs[-1] == StandOutcome("t1", "HOLD", "ARM_FAULT",
                                    f"not ready {p.move_retry_limit + 1} times")
    assert flow.retry_trip == ""

    # MODE_MISMATCH(작업판) · REJECTED는 수에 들지 않음
    flow = _flow()
    for n in range(p.move_retry_limit + 3):
        cmd = flow.start("t1", KIND, float(n * 10))
        reason = "REJECTED" if n % 2 else "MODE_MISMATCH"
        assert _fail(flow, cmd, reason).kind == "NOT_STARTED"


def test_no_result_holds():
    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    out = _fail(flow, cmd, "NO_RESULT", "")
    assert (out.kind, out.reason) == ("HOLD", "ARM_FAULT")
    assert out.detail.startswith("no result")
    assert flow.retry_trip == ""
    assert flow.job is None


def test_timeout_then_give_up():
    p = _params()
    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    assert flow.check(p.stand_timeout_s - 1.0) == []
    assert flow.check(p.stand_timeout_s) == [StandCancelCmd("t1", 1)]
    assert flow.check(p.stand_timeout_s + 1.0) == []  # 다시 내지 않음
    out = _fail(flow, cmd, "CANCELED")
    assert (out.kind, out.reason) == ("HOLD", "ARM_FAULT")

    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    flow.check(p.stand_timeout_s)
    assert _ok(flow, cmd).kind == "SHIPPED"  # 취소와 엇갈린 성공은 실린 것을 따름

    flow = _flow()
    flow.start("t1", KIND, 0.0)
    flow.check(p.stand_timeout_s)
    assert flow.check(p.stand_timeout_s + p.robot_timeout_settle_s - 0.1) == []
    outs = flow.check(p.stand_timeout_s + p.robot_timeout_settle_s)
    assert len(outs) == 1
    assert (outs[0].kind, outs[0].reason) == ("HOLD", "ARM_FAULT")
    assert outs[0].detail.startswith("no result")
    assert flow.job is None


def test_cancel_estop_and_abort():
    flow = _flow()
    assert flow.cancel("ESTOP") is None  # job 없음

    cmd = flow.start("t1", KIND, 0.0)
    assert flow.cancel("ESTOP") == StandCancelCmd("t1", 1)
    out = _fail(flow, cmd, "CANCELED", "GRIPPER")
    assert (out.kind, out.reason) == ("HOLD", "ESTOP")

    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    flow.cancel("ESTOP")
    assert _ok(flow, cmd).kind == "SHIPPED"

    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    flow.cancel("ABORT")
    out = _fail(flow, cmd, "CANCELED")
    assert (out.kind, out.reason) == ("ABORTED", "")


def test_estop_overrides_abort():
    flow = _flow()
    cmd = flow.start("t1", KIND, 0.0)
    assert flow.cancel("ABORT") == StandCancelCmd("t1", 1)
    assert flow.cancel("ESTOP") is None
    assert flow.job.cancel_why == "ESTOP"
    assert _fail(flow, cmd, "CANCELED").reason == "ESTOP"

    flow = _flow()
    flow.start("t1", KIND, 0.0)
    flow.cancel("ESTOP")
    assert flow.cancel("ABORT") is None
    assert flow.job.cancel_why == "ESTOP"


def test_cancel_give_up_waits():
    p = _params()
    for why, reason in (("ESTOP", "ESTOP"), ("ABORT", "ARM_FAULT")):
        flow = _flow()
        flow.start("t1", KIND, 0.0)
        flow.cancel(why)
        flow.check(1.0)  # 취소 시각은 다음 check에서 적힘
        assert flow.check(1.0 + p.arm_cancel_wait_s - 0.1) == []
        outs = flow.check(1.0 + p.arm_cancel_wait_s)
        assert len(outs) == 1, why
        assert (outs[0].kind, outs[0].reason) == ("HOLD", reason)
        assert outs[0].detail.startswith("no result")


def test_take_retry():
    flow = _flow()
    _fail(flow, flow.start("t1", KIND, 0.0), "NOT_READY")
    assert flow.take_retry() == "t1"
    assert flow.retry_trip == ""
    assert flow.take_retry() == ""


def test_give_up_keeps_trip_id():
    p = _params()
    flow = _flow()
    flow.start("t7", KIND, 0.0)
    flow.check(p.stand_timeout_s)
    outs = flow.check(p.stand_timeout_s + p.robot_timeout_settle_s)
    assert outs[0].trip_id == "t7"
