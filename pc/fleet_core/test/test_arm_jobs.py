"""ArmJobs 단독, 주문이 ArmJobs를 부르는 것, 둘을 이은 것: 나눠도 옛 순서를 지킨다."""
import pytest
from core_helpers import cmds, codes
from fleet_core.arm.jobs import ArmJobs
from fleet_core.common.commands import (
    FILL,
    SWAP,
    ArmDeclined,
    ArmDropCmd,
    ArmFailedCmd,
    ArmFault,
    ArmFillCmd,
    ArmFillPaused,
    ArmFillResult,
    ArmLate,
    ArmLost,
    ArmResetCmd,
    ArmStopCmd,
    ArmSwapCmd,
    ArmSwapResult,
    CancelCmd,
    EventOut,
    FillCmd,
    OrderRecord,
    SwapCmd,
)
from fleet_core.common.params import load_params
from orders_and_arm import OrdersAndArm
from stations import STATIONS

O1 = OrderRecord("O-001", {"A": 1, "C": 1})
ASK_FILL = ArmFillCmd("r1", "WORK", "O-001", {"A": 1, "C": 1})
ASK_SWAP = ArmSwapCmd("r1", "OUTBOUND", "O-001", take_full=True, put_empty=True)


def arm(params=None):
    now = [0.0]
    jobs = ArmJobs(STATIONS, params or load_params(), ["r1", "r2"], lambda: now[0])
    return jobs, now


def started(ask=ASK_FILL):
    jobs, now = arm()
    jobs.on_command(ask)
    return jobs, now, jobs.take_output()[0]


def test_a_fill_asked_for_goes_out_as_one_goal_to_the_station_server():
    jobs, _, goal = started()
    assert goal == FillCmd(1, "r1", "WORK", "O-001", {"A": 1, "C": 1})
    assert jobs.sent_at("r1") == 0.0 and jobs.sent_at("r2") is None


def test_a_swap_asked_for_names_the_server_of_its_station():
    _, _, goal = started(ASK_SWAP)
    assert goal == SwapCmd("arm_ship", 1, "r1", "OUTBOUND", "O-001", True, True)


def test_a_result_goes_to_the_orders_and_frees_the_robot():
    jobs, _, goal = started()
    jobs.on_fill_result(goal.goal_id, True, {"A": 1}, {"C": 1})
    assert jobs.take_output() == [ArmFillResult("r1", True, {"A": 1}, missing={"C": 1},
                                                placed_confirmed={"A": 1})]
    assert jobs.sent_at("r1") is None
    jobs, _, goal = started(ASK_SWAP)
    jobs.on_swap_result(goal.goal_id, False, True, False, "GRIPPER")
    assert jobs.take_output() == [ArmSwapResult("r1", True, False, "GRIPPER")], "the orders judge it"


def test_a_failed_attempt_is_counted_only_when_the_orders_say_so():
    jobs, _, goal = started()
    jobs.on_fill_result(goal.goal_id, False, {}, {}, "NOT_READY")
    jobs.take_output()
    assert jobs.attempts("r1") == 0
    jobs.on_command(ArmFailedCmd("r1"))
    out = jobs.take_output()
    assert codes(out) == ["FILL_RETRY"] and jobs.attempts("r1") == 1
    jobs.on_command(ArmResetCmd("r1"))
    assert jobs.attempts("r1") == 0


def test_no_new_goal_goes_out_during_the_wait_after_a_failure():
    jobs, now, goal = started()
    jobs.on_fill_result(goal.goal_id, False, {}, {}, "NOT_READY")
    jobs.on_command(ArmFailedCmd("r1"))
    jobs.take_output()
    jobs.on_command(ASK_FILL)
    assert jobs.take_output() == [ArmDeclined("r1")]
    now[0] += jobs.params.arm_retry_wait_s
    jobs.on_command(ASK_FILL)
    assert cmds(jobs.take_output(), "FillCmd")[0].goal_id == goal.goal_id + 1


def test_past_the_retry_limit_the_arm_is_reported_faulty_not_the_robot():
    jobs, now, goal = started(ASK_SWAP)
    for _ in range(jobs.params.move_retry_limit):
        jobs.on_swap_result(goal.goal_id, False, False, False, "GRIPPER")
        jobs.on_command(ArmFailedCmd("r1"))
        now[0] += jobs.params.arm_retry_wait_s
        jobs.on_command(ASK_SWAP)
        goal = cmds(jobs.take_output(), "SwapCmd")[0]
    jobs.on_swap_result(goal.goal_id, False, False, False, "GRIPPER")
    jobs.on_command(ArmFailedCmd("r1"))
    out = jobs.take_output()
    assert [type(c) for c in out] == [ArmSwapResult, ArmFault, EventOut]
    assert out[1] == ArmFault("r1", SWAP, "arm_ship", "arm_ship: GRIPPER")
    assert codes(out) == ["SWAP_FAILED"] and out[2].detail == "arm_ship: GRIPPER"
    assert out[2].trip_id == "O-001"  # C-09a: 알림을 운반 건과 잇는다


def test_a_goal_stopped_by_the_run_mode_is_no_failed_attempt():
    jobs, _, goal = started()
    jobs.on_run_mode("STOP")
    assert jobs.take_output() == [CancelCmd("workcell", goal.goal_id)]
    jobs.on_run_mode("STOP")
    assert not jobs.take_output(), "canceled once"
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {}, "CANCELED")
    jobs.on_command(ArmFailedCmd("r1"))
    assert jobs.take_output() == [ArmFillResult("r1", False, {"A": 1}, "CANCELED",
                                                placed_confirmed={"A": 1})]
    assert jobs.attempts("r1") == 0


# ---- IR-62: 시간 초과는 실패가 아니라 결과 모름. robot_timeout_settle_s 안에 한 번만 확정 ----

def timed_out(ask=ASK_FILL):
    jobs, now, goal = started(ask)
    # swap은 팔마다 제한(swap_timeout_by_arm, 기본 arm_ship 120 s)이 있으면 그것
    limit = (jobs.params.fill_timeout_s if ask is ASK_FILL
             else jobs.params.swap_timeout_by_arm.get("arm_ship", jobs.params.swap_timeout_s))
    now[0] = limit + 0.5  # 이진수로 딱 떨어지는 시각
    jobs.check_timeouts(now[0])
    return jobs, now, goal, jobs.take_output()


def test_a_goal_past_its_time_is_unknown_and_canceled_but_keeps_its_robot():
    jobs, now, goal, out = timed_out()
    assert out[0] == CancelCmd("workcell", goal.goal_id)
    assert codes(out) == ["ROBOT_TIMEOUT"] and cmds(out, "EventOut")[0].level == "WARN"
    assert not [o for o in out if isinstance(o, (ArmLost, ArmFault))], "not a fault yet"
    assert jobs.sent_at("r1") == 0.0, "the job and its robot stay taken"
    now[0] += jobs.params.robot_timeout_settle_s - 0.2
    jobs.check_timeouts(now[0])
    assert jobs.take_output() == [], "waits the settle time, not arm_cancel_wait_s"
    jobs.on_command(ArmFillCmd("r1", "WORK", "O-001", {"A": 1}))
    assert jobs.take_output() == [ArmDeclined("r1")], "no second goal while it is unknown"


@pytest.mark.parametrize(("success", "reason"), [(True, ""), (False, "CANCELED")])
def test_a_result_inside_the_settle_time_settles_it_once(success, reason):
    jobs, now, goal, _ = timed_out()
    now[0] += jobs.params.robot_timeout_settle_s - 1.0
    jobs.on_fill_result(goal.goal_id, success, {"A": 1}, {}, reason)
    out = jobs.take_output()
    assert out[0] == ArmFillResult("r1", success, {"A": 1}, reason, placed_confirmed={"A": 1})
    # 시간 초과 뒤 실패는 결과 모름이라 보류로 이어진다 (팔 관제 합의 ①)
    assert [type(o) for o in out[1:]] == ([] if success else [ArmFault, EventOut])
    now[0] += 2.0
    jobs.check_timeouts(now[0])
    assert jobs.take_output() == [], "settled once: no loss after it"
    jobs.on_fill_result(goal.goal_id, success, {"A": 1}, {}, reason)
    assert jobs.take_output() == [ArmLate(goal.goal_id, FILL, placed={"A": 1})]


def test_a_canceled_answer_to_a_timeout_is_held_without_a_retry():
    jobs, _, goal, _ = timed_out()
    jobs.on_fill_result(goal.goal_id, False, {}, {}, "CANCELED")
    out = jobs.take_output()
    assert cmds(out, "ArmFault") == [ArmFault("r1", FILL, "workcell",
                                              "workcell: result unknown after the timeout")]
    assert codes(out) == ["FILL_FAILED"]
    assert cmds(out, "EventOut")[0].trip_id == "O-001"  # C-09a
    jobs.on_command(ArmFailedCmd("r1"))
    assert jobs.take_output() == [] and jobs.attempts("r1") == 0


def test_no_result_in_the_settle_time_settles_it_as_lost_and_a_fault():
    jobs, now, goal, _ = timed_out(ASK_SWAP)
    now[0] += jobs.params.robot_timeout_settle_s
    jobs.check_timeouts(now[0])
    out = jobs.take_output()
    assert out[0] == ArmLost("r1", goal.goal_id, "arm_ship", SWAP)
    assert out[1] == ArmFault("r1", SWAP, "arm_ship",
                              f"arm_ship goal {goal.goal_id} never reported")
    assert codes(out) == ["ARM_NO_RESULT"] and cmds(out, "EventOut")[0].level == "ERROR"
    assert jobs.sent_at("r1") is None
    jobs.on_swap_result(goal.goal_id, True, True, True)
    assert jobs.take_output() == [ArmLate(goal.goal_id, SWAP, took_full=True,
                                          put_empty_done=True)]


def test_a_result_after_the_settle_time_comes_too_late_even_before_the_timeout_check():
    jobs, now, goal, _ = timed_out()
    now[0] += jobs.params.robot_timeout_settle_s + 0.5
    jobs.on_fill_result(goal.goal_id, True, {"A": 1}, {})
    out = jobs.take_output()
    assert out[0] == ArmLost("r1", goal.goal_id, "workcell", FILL)
    assert codes(out) == ["ARM_NO_RESULT"]
    assert out[-1] == ArmLate(goal.goal_id, FILL, placed={"A": 1})
    assert not [o for o in out if isinstance(o, ArmFillResult)]


def test_a_stop_cancel_without_a_timeout_still_gives_up_after_the_cancel_wait():
    jobs, now, goal = started()
    jobs.on_command(ArmStopCmd("r1"))
    assert jobs.take_output() == [CancelCmd("workcell", goal.goal_id)]
    now[0] += jobs.params.arm_cancel_wait_s
    jobs.check_timeouts(now[0])
    out = jobs.take_output()
    assert out[0] == ArmLost("r1", goal.goal_id, "workcell", FILL)
    assert codes(out) == ["ARM_NO_RESULT"]


def test_a_dropped_job_is_canceled_and_its_server_gets_time_to_stop():
    jobs, now, goal = started()
    jobs.on_command(ArmDropCmd("r1", True, "O-001", 4))
    assert jobs.take_output() == [
        CancelCmd("workcell", goal.goal_id),
        ArmLost("r1", goal.goal_id, "workcell", FILL, cleared=True, isolated=True,
                order_id="O-001", bound=4)]
    jobs.on_command(ArmFillCmd("r2", "WORK", "O-002", {"B": 1}))
    assert jobs.take_output() == [ArmDeclined("r2")], "the server is still stopping"
    now[0] += jobs.params.arm_cancel_wait_s
    jobs.on_command(ArmFillCmd("r2", "WORK", "O-002", {"B": 1}))
    assert cmds(jobs.take_output(), "FillCmd")


def test_a_stop_from_the_orders_cancels_the_running_goal_once():
    jobs, _, goal = started(ASK_SWAP)
    jobs.on_command(ArmStopCmd("r1"))
    jobs.on_command(ArmStopCmd("r1"))
    assert jobs.take_output() == [CancelCmd("arm_ship", goal.goal_id)]
    jobs.on_command(ArmStopCmd("r2"))
    assert not jobs.take_output(), "nothing runs for r2"


def test_a_result_nobody_waits_for_is_passed_on_as_late():
    jobs, _ = arm()
    jobs.on_swap_result(7, True, True, False)
    assert jobs.take_output() == [ArmLate(7, SWAP, took_full=True, put_empty_done=False)]


def test_the_arm_ignores_a_robot_it_does_not_know():
    jobs, _ = arm()
    for command in (ArmFillCmd("ghost", "WORK", "O-001", {"A": 1}), ArmStopCmd("ghost"),
                    ArmDropCmd("ghost"), ArmFailedCmd("ghost"), ArmResetCmd("ghost")):
        jobs.on_command(command)
    assert jobs.take_output() == [] and jobs.attempts("ghost") == 0


# ---- 담기 결과의 칸: 주문 층이 W-41(담기 실패), W-43(쥔 상품 보류)에 쓴다 ----


def test_a_fill_result_carries_reason_missing_confirmed_and_uncertain():
    jobs, _, goal = started()
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {"C": 1}, "ARM_FAULT", {"A": 1},
                        {"C": 1})
    assert jobs.take_output()[0] == ArmFillResult("r1", False, {"A": 1}, "ARM_FAULT",
                                                  {"C": 1}, {"A": 1}, {"C": 1})


def test_without_a_confirmed_count_the_placed_count_is_the_confirmed_one():
    jobs, _, goal = started()
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {}, "PICK_FAILED")
    result = jobs.take_output()[0]
    assert result.placed_confirmed == {"A": 1} and result.uncertain == {}
    assert result.reason == "PICK_FAILED" and result.missing == {}


def test_old_constructors_of_a_fill_result_keep_working():
    assert ArmFillResult("r1", True, {"A": 1}) == ArmFillResult(
        "r1", True, {"A": 1}, "", {}, {}, {})


# ---- 팔 상태 ERROR: 하던 작업은 한 번만 고장, 작업이 없으면 사건 하나 ----


def test_an_arm_error_during_its_job_faults_the_job_once_and_a_later_result_is_late():
    jobs, _, goal = started()
    jobs.on_arm_state("arm_left", "ERROR", "GRIPPER_JAM", True)
    out = jobs.take_output()
    assert out[0] == ArmLost("r1", goal.goal_id, "workcell", FILL)
    assert out[1] == ArmFault("r1", FILL, "workcell",
                              f"arm_left ERROR GRIPPER_JAM during workcell goal {goal.goal_id}")
    events = cmds(out, "EventOut")
    assert codes(out) == ["ARM_ERROR"] and events[0].level == "ERROR"
    assert events[0].robot == "arm_left" and "r1" in events[0].detail
    assert jobs.sent_at("r1") is None
    jobs.on_arm_state("arm_left", "ERROR", "GRIPPER_JAM", True)
    assert jobs.take_output() == [], "edge only"
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {}, "ARM_FAULT")
    assert jobs.take_output() == [ArmLate(goal.goal_id, FILL, placed={"A": 1})]


def test_an_arm_error_during_a_swap_faults_the_swap():
    jobs, _, goal = started(ASK_SWAP)
    jobs.on_arm_state("arm_ship", "ERROR", "", False)
    out = jobs.take_output()
    assert out[:2] == [ArmLost("r1", goal.goal_id, "arm_ship", SWAP),
                       ArmFault("r1", SWAP, "arm_ship",
                                f"arm_ship ERROR  during arm_ship goal {goal.goal_id}")]


def test_an_arm_error_with_no_job_is_one_event_on_each_edge_and_blocks_nothing():
    jobs, _ = arm()
    for _ in range(3):
        jobs.on_arm_state("arm_ship", "ERROR", "E_STOP", False)
    out = jobs.take_output()
    assert [type(o) for o in out] == [EventOut] and codes(out) == ["ARM_ERROR"]
    assert out[0].level == "ERROR" and out[0].robot == "arm_ship" and "E_STOP" in out[0].detail
    jobs.on_command(ASK_SWAP)
    assert cmds(jobs.take_output(), "SwapCmd"), "no blocking during an arm fault yet (Q-03)"
    jobs.on_arm_state("arm_ship", "IDLE", "", False)
    jobs.on_arm_state("arm_ship", "IDLE", "", False)
    assert jobs.take_output() == []
    jobs.on_arm_state("arm_ship", "ERROR", "E_STOP", False)
    assert codes(jobs.take_output()) == ["ARM_ERROR"]


def test_an_error_on_an_arm_of_another_station_leaves_the_job_alone():
    jobs, _, _ = started()
    jobs.on_arm_state("arm_ship", "ERROR", "", False)
    assert [type(o) for o in jobs.take_output()] == [EventOut]
    assert jobs.sent_at("r1") == 0.0


def test_an_arm_it_does_not_know_is_ignored():
    jobs, _, _ = started()
    jobs.on_arm_state("arm9", "ERROR", "", False)
    assert jobs.take_output() == [] and jobs.sent_at("r1") == 0.0


# ---- 주문 단독 ---------------------------------------------------------------------


# ---- 이은 것: 나오는 순서가 단일 orchestrator와 같다 ----------------


def joined_swapping():
    now = [0.0]
    core = OrdersAndArm(STATIONS, load_params(), ["r1", "r2"], lambda: now[0])
    core.on_order_board("RUN", [O1])
    core.on_dispatch_result(core._open_calls[0], True, "r1")
    core.step("r1")
    fill = cmds(core.take_output(), "FillCmd")[0]
    core.on_fill_result(fill.goal_id, True, dict(fill.items), {})
    core.step("r1")
    goal = cmds(core.take_output(), "DispatchCmd")[-1]
    core.on_dispatch_result(goal.goal_id, True, "r1")
    core.step("r1")
    return core, now, cmds(core.take_output(), "SwapCmd")[0]


def test_a_swap_that_took_the_basket_and_failed_passes_the_take_on_before_the_retry_warning():
    jobs, _, swap = started(ASK_SWAP)
    jobs.on_swap_result(swap.goal_id, False, True, False, "GRIPPER")
    jobs.on_command(ArmFailedCmd("r1"))
    out = jobs.take_output()
    assert [type(c) for c in out] == [ArmSwapResult, EventOut] and codes(out) == ["SWAP_RETRY"]
    assert out[0] == ArmSwapResult("r1", True, False, "GRIPPER")


def test_removing_a_robot_cancels_its_goal_first():
    jobs, _, swap = started(ASK_SWAP)
    jobs.on_command(ArmDropCmd("r1", False, "O-001", 1))
    out = jobs.take_output()
    assert out[0] == CancelCmd("arm_ship", swap.goal_id)
    assert out[1] == ArmLost("r1", swap.goal_id, "arm_ship", SWAP, cleared=True, order_id="O-001",
                             bound=1)


def test_a_fill_given_up_on_an_arm_error_is_no_longer_held():
    jobs, _, goal = started()
    assert jobs.holds(goal.goal_id)
    jobs.on_arm_state("arm_left", "ERROR", "GRIPPER_JAM", False)
    assert not jobs.holds(goal.goal_id)


# ---- 담기 실패의 다음 처리 (팔 관제 합의 ①): 재시도는 NOT_READY만 ----

@pytest.mark.parametrize("reason", ["PICK_FAILED", "RECOGNITION_ERROR", "OUT_OF_STOCK"])
def test_a_failure_that_ends_with_a_result_pauses_the_fill_for_the_operator(reason):
    jobs, now, goal = started()
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {}, reason)
    out = jobs.take_output()
    assert [type(o) for o in out] == [ArmFillResult, ArmFillPaused, EventOut]
    assert out[1] == ArmFillPaused("r1", "workcell", reason, f"workcell: {reason}")
    assert codes(out) == ["FILL_PAUSED"] and out[2].level == "WARN"
    jobs.on_command(ArmFailedCmd("r1"))
    assert jobs.take_output() == [] and jobs.attempts("r1") == 0, "no retry count"
    now[0] += 3600.0
    jobs.on_command(ASK_FILL)
    assert jobs.take_output() == [ArmDeclined("r1")], "no new goal until the orders reset it"
    jobs.on_command(ArmResetCmd("r1"))
    jobs.on_command(ASK_FILL)
    assert cmds(jobs.take_output(), "FillCmd")


@pytest.mark.parametrize(("reason", "uncertain", "detail"), [
    ("ARM_FAULT", {}, "workcell: ARM_FAULT"),
    ("UNKNOWN_TARGET", {}, "workcell: UNKNOWN_TARGET"),
    ("PICK_FAILED", {"A": 1}, "workcell: PICK_FAILED, uncertain {'A': 1}"),
    ("", {}, "workcell: no reason"),
])
def test_a_fault_an_unknown_kind_or_an_item_in_the_gripper_holds_without_a_retry(
        reason, uncertain, detail):
    jobs, now, goal = started()
    jobs.on_fill_result(goal.goal_id, False, {}, {}, reason, None, uncertain)
    out = jobs.take_output()
    assert [type(o) for o in out] == [ArmFillResult, ArmFault, EventOut]
    assert out[1] == ArmFault("r1", FILL, "workcell", detail)
    assert codes(out) == ["FILL_FAILED"] and out[2].level == "ERROR"
    now[0] += 3600.0
    jobs.on_command(ASK_FILL)
    assert jobs.take_output() == [ArmDeclined("r1")], "never sent again by itself"


def test_not_ready_is_the_one_failure_that_is_tried_again():
    jobs, now, goal = started()
    jobs.on_fill_result(goal.goal_id, False, {}, {}, "NOT_READY")
    out = jobs.take_output()
    assert out == [ArmFillResult("r1", False, {}, "NOT_READY")], "the orders count it"
    jobs.on_command(ArmFailedCmd("r1"))
    assert codes(jobs.take_output()) == ["FILL_RETRY"]
    now[0] += jobs.params.arm_retry_wait_s
    jobs.on_command(ASK_FILL)
    assert cmds(jobs.take_output(), "FillCmd")


# ---- 팔마다 다른 swap 제한 시간(swap_timeout_by_arm). 없으면 swap_timeout_s 하나가 모두에게 ----

def swap_times_out_at(params, at):
    jobs, now = arm(params)
    jobs.on_command(ASK_SWAP)
    jobs.take_output()
    now[0] = at
    jobs.check_timeouts(now[0])
    return codes(jobs.take_output())


def test_the_default_file_gives_the_ship_arm_120_s():
    # PR #95 실물 교환 실측 65 · 66 · 82 s: 기본 60 s면 정상 교환도 취소된다
    params = load_params()
    assert params.swap_timeout_by_arm == {"arm_ship": 120.0}
    assert swap_times_out_at(params, 119.5) == []
    assert swap_times_out_at(params, 120.5) == ["ROBOT_TIMEOUT"]


def test_a_swap_uses_the_global_limit_when_no_arm_override_is_set():
    from dataclasses import replace

    params = replace(load_params(), swap_timeout_by_arm={})
    assert swap_times_out_at(params, params.swap_timeout_s - 0.5) == []
    assert swap_times_out_at(params, params.swap_timeout_s + 0.5) == ["ROBOT_TIMEOUT"]


def test_a_swap_uses_the_override_of_its_arm_server_only():
    from dataclasses import replace
    params = replace(load_params(), swap_timeout_s=60.0, swap_timeout_by_arm={"arm_ship": 100.0})
    assert swap_times_out_at(params, 90.0) == []
    assert swap_times_out_at(params, 100.5) == ["ROBOT_TIMEOUT"]
    other = replace(params, swap_timeout_by_arm={"arm_other": 100.0})
    assert swap_times_out_at(other, 60.5) == ["ROBOT_TIMEOUT"], "another arm's override is ignored"


def test_a_fill_ignores_the_swap_override():
    from dataclasses import replace
    params = replace(load_params(), swap_timeout_by_arm={"workcell": 1.0})
    jobs, now = arm(params)
    jobs.on_command(ASK_FILL)
    jobs.take_output()
    now[0] = 5.0
    jobs.check_timeouts(now[0])
    assert jobs.take_output() == []


# ---- 개발자 강제 종료 OPERATOR_ABORT (D-05 · D-05a · D-07): 결과만 넘기고 고장 · 일시 중지 · 재시도 없음 ----
@pytest.mark.parametrize(("placed", "uncertain"), [
    ({"A": 1}, {}),        # 담은 것 1개 이상
    ({}, {}),              # 0개
    ({"A": 1}, {"C": 1}),  # 쥔 상품이 있어도 보류하지 않는다
])
def test_an_operator_abort_passes_the_result_without_a_fault_a_pause_or_a_retry(placed, uncertain):
    jobs, now, goal = started(ASK_FILL)
    jobs.on_fill_result(goal.goal_id, False, placed, {}, "OPERATOR_ABORT", placed, uncertain)
    out = jobs.take_output()
    assert cmds(out, "ArmFillResult") == [ArmFillResult(
        "r1", False, placed, "OPERATOR_ABORT", {}, placed, uncertain)]
    assert not cmds(out, "ArmFault") and not cmds(out, "ArmFillPaused")
    assert codes(out) == ["FILL_ABORTED"]
    jobs.on_command(ArmFailedCmd("r1"))
    assert jobs.take_output() == [] and jobs.attempts("r1") == 0
    now[0] += jobs.params.arm_retry_wait_s + 1.0
    jobs.check_timeouts(now[0])
    assert jobs.take_output() == []


def test_an_operator_abort_after_the_timeout_is_held_as_before():
    jobs, _, goal, _ = timed_out()
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {}, "OPERATOR_ABORT")
    out = jobs.take_output()
    assert cmds(out, "ArmFault") == [ArmFault(
        "r1", FILL, "workcell", "workcell: result unknown after the timeout")]
    assert codes(out) == ["FILL_FAILED"]
