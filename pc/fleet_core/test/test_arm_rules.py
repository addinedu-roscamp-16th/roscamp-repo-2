"""팔 관제 합의 (2026-11-27) 중 팔 작업 층(ArmJobs) 몫: 작업대 막힘, 쥔 채 락 해제, 상태 끊김,
팔 재시작과 [복구], 담기 진행. 주문 쪽이 받는 보고까지만 본다."""
import pytest
from core_helpers import cmds, codes
from fleet_core.arm.jobs import ArmJobs
from fleet_core.common.commands import (
    RESUME_REFILL,
    RESUME_SET_PAUSE_OFF,
    FILL,
    ArmDeclined,
    ArmDropCmd,
    ArmFailedCmd,
    ArmFillCmd,
    ArmFillPlaced,
    ArmFillProgress,
    ArmFillResumed,
    ArmLate,
    ArmLost,
    ArmStationBlocked,
    CancelCmd,
)
from fleet_core.common.params import load_params
from stations import STATIONS

ASK = ArmFillCmd("r1", "WORK", "O-004", {"A": 2, "B": 2})


def arm():
    now = [0.0]
    jobs = ArmJobs(STATIONS, load_params(), ["r1", "r2"], lambda: now[0])
    for a in ("arm_left", "arm_right"):
        jobs.on_arm_state(a, "IDLE", "", False, "b1", True)
    jobs.take_output()
    return jobs, now


def filling():
    jobs, now = arm()
    jobs.on_command(ASK)
    goal = cmds(jobs.take_output(), "FillCmd")[0]
    return jobs, now, goal


def faults(out):
    return cmds(out, "ArmFault")


def blocks(out):
    return [(b.station_id, bool(b.reason)) for b in out if isinstance(b, ArmStationBlocked)]


# ---- ④ 한 팔이라도 ERROR면 그 작업대에 새 목표를 보내지 않음 ----
def test_an_arm_in_error_blocks_its_workcell_until_it_leaves_error():
    jobs, _ = arm()
    jobs.on_arm_state("arm_right", "ERROR", "X", False, "b1", True)
    assert blocks(jobs.take_output()) == [("WORK", True)]
    jobs.on_command(ASK)
    assert jobs.take_output() == [ArmDeclined("r1")]
    jobs.on_arm_state("arm_right", "IDLE", "", False, "b1", True)
    assert blocks(jobs.take_output()) == [("WORK", False)]
    jobs.on_command(ASK)
    assert cmds(jobs.take_output(), "FillCmd")


#   담기 없는 작업대의 팔이 PAUSED면 새 담기를 받지 못한다(2026-11-30 시험 B-01)
def test_a_paused_arm_with_no_fill_blocks_its_workcell_until_it_leaves_paused():
    jobs, _ = arm()
    jobs.on_arm_state("arm_right", "PAUSED", "", False, "b1", True)
    assert blocks(jobs.take_output()) == [("WORK", True)]
    jobs.on_command(ASK)
    assert jobs.take_output() == [ArmDeclined("r1")]
    jobs.on_arm_state("arm_right", "IDLE", "", False, "b1", True)
    assert blocks(jobs.take_output()) == [("WORK", False)]
    jobs.on_command(ASK)
    assert cmds(jobs.take_output(), "FillCmd")


#   개발자 강제 종료 뒤 팔이 PAUSED로 남으면 작업대는 막힌 채로 둔다 (D-07, B-01)
def test_an_operator_abort_leaving_its_arm_paused_keeps_the_workcell_blocked():
    jobs, _, goal = filling()
    jobs.on_arm_state("arm_left", "PAUSED", "", False, "b1", True)
    jobs.take_output()
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {}, "OPERATOR_ABORT")
    out = jobs.take_output()
    assert blocks(out) == [("WORK", True)] and not faults(out)
    jobs.on_command(ASK)
    assert jobs.take_output() == [ArmDeclined("r1")]


# ---- D-14 ③ · ④ 시스템 모드와 다른 모드를 보고한 팔은 그 작업대를 막음 ----
def mode_events(out):
    return [(e.level, e.code, e.robot) for e in out if type(e).__name__ == "EventOut"
            and e.code.startswith("ROBOT_MODE_")]


def test_an_arm_in_another_mode_blocks_its_workcell_until_it_matches():
    jobs, _ = arm()
    jobs.on_arm_mode_blocked("arm_right", True, "reports UNKNOWN, system RUN")
    out = jobs.take_output()
    assert blocks(out) == [("WORK", True)]
    assert [b.reason for b in out if isinstance(b, ArmStationBlocked)] == ["arm_right MODE_MISMATCH"]
    assert mode_events(out) == [("WARN", "ROBOT_MODE_MISMATCH", "arm_right")]
    jobs.on_command(ASK)
    assert jobs.take_output() == [ArmDeclined("r1")]
    jobs.on_arm_mode_blocked("arm_right", False)
    out = jobs.take_output()
    assert blocks(out) == [("WORK", False)]
    assert mode_events(out) == [("INFO", "ROBOT_MODE_MATCHED", "arm_right")]
    jobs.on_command(ASK)
    assert cmds(jobs.take_output(), "FillCmd")


def test_the_mode_mismatch_event_keeps_the_pode_wording():
    jobs, _ = arm()
    jobs.on_arm_mode_blocked("arm_left", True, "reports UNKNOWN, system RUN")
    [event] = [e for e in jobs.take_output() if type(e).__name__ == "EventOut"]
    assert event.detail == "reports UNKNOWN, system RUN; no new trips until it matches"


def test_a_mode_block_repeated_or_for_an_unknown_arm_says_nothing():
    jobs, _ = arm()
    jobs.on_arm_mode_blocked("arm_left", False)
    jobs.on_arm_mode_blocked("arm_ship_x", True, "x")
    assert jobs.take_output() == []
    jobs.on_arm_mode_blocked("arm_left", True, "x")
    jobs.take_output()
    jobs.on_arm_mode_blocked("arm_left", True, "x")
    assert jobs.take_output() == []


def test_a_mode_block_during_a_fill_blocks_new_goals_but_leaves_the_fill_running():
    jobs, _, goal = filling()
    jobs.on_arm_mode_blocked("arm_left", True, "reports UNKNOWN, system RUN")
    out = jobs.take_output()
    assert blocks(out) == [("WORK", True)]
    assert not faults(out) and not cmds(out, "ArmLost") and not cmds(out, "CancelCmd")
    jobs.on_fill_result(goal.goal_id, True, {"A": 2, "B": 2}, {})
    assert cmds(jobs.take_output(), "ArmFillResult")


def test_a_workcell_stays_blocked_while_any_reason_is_left():
    jobs, _ = arm()
    jobs.on_arm_mode_blocked("arm_left", True, "x")
    jobs.on_arm_state("arm_right", "ERROR", "X", False, "b1", True)
    jobs.take_output()
    jobs.on_arm_mode_blocked("arm_left", False)
    out = jobs.take_output()
    assert [b.reason for b in out if isinstance(b, ArmStationBlocked)] == ["arm_right ERROR"]


def test_a_pause_during_a_fill_does_not_block_the_workcell():
    jobs, _, _ = filling()
    jobs.on_arm_state("arm_left", "PAUSED", "", False, "b1", True)
    assert blocks(jobs.take_output()) == []


def test_a_fill_ending_while_its_arm_is_paused_blocks_the_workcell_until_it_leaves_paused():
    jobs, _, goal = filling()
    jobs.on_arm_state("arm_left", "PAUSED", "", False, "b1", True)
    jobs.take_output()
    jobs.on_fill_result(goal.goal_id, True, {"A": 2, "B": 2}, {})
    assert blocks(jobs.take_output()) == [("WORK", True)]
    jobs.on_command(ArmFillCmd("r2", "WORK", "O-005", {"A": 1}))
    assert jobs.take_output() == [ArmDeclined("r2")]
    jobs.on_arm_state("arm_left", "IDLE", "", False, "b1", True)
    assert blocks(jobs.take_output()) == [("WORK", False)]


def test_an_arm_error_during_a_fill_gives_it_up_as_an_arm_fault():
    jobs, _, _ = filling()
    jobs.on_arm_state("arm_left", "ERROR", "X", False, "b1", True)
    out = jobs.take_output()
    assert [f.robot for f in faults(out)] == ["r1"] and "ARM_ERROR" in codes(out)


# ---- ⑤ 쥔 채 락 해제: 목표는 이어 가고, 끝날 때 보류 ----
def test_a_holding_lock_release_keeps_the_goal_and_holds_it_when_it_ends():
    jobs, _, goal = filling()
    jobs.on_arm_state("arm_left", "PICKING", "", True, "b1", True)
    jobs.on_arm_state("arm_left", "PAUSED", "LOCK_RELEASED", True, "b1", False)
    out = jobs.take_output()
    assert not cmds(out, "CancelCmd") and not faults(out)
    assert "ARM_LOCK_RELEASED" in codes(out)
    jobs.on_fill_result(goal.goal_id, True, {"A": 2, "B": 2}, {})
    out = jobs.take_output()
    assert cmds(out, "ArmFillResult")[0].held
    assert [f.robot for f in faults(out)] == ["r1"]


def test_an_operator_abort_after_a_holding_lock_release_passes_the_result_without_a_fault():
    """강제 종료는 쥔 채 락 해제보다 먼저 본다(쥔 것은 못 담음, D-05a): 보류하지 않는다."""
    jobs, _, goal = filling()
    jobs.on_arm_state("arm_left", "PICKING", "", True, "b1", True)
    jobs.on_arm_state("arm_left", "PAUSED", "LOCK_RELEASED", True, "b1", False)
    jobs.take_output()
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {}, "OPERATOR_ABORT")
    out = jobs.take_output()
    [result] = cmds(out, "ArmFillResult")
    assert result.held and result.reason == "OPERATOR_ABORT"
    assert not faults(out) and not cmds(out, "ArmFillPaused") and codes(out) == ["FILL_ABORTED"]
    jobs.on_command(ArmFailedCmd("r1"))
    assert jobs.take_output() == [] and jobs.attempts("r1") == 0


def test_an_operator_abort_after_the_timeout_is_held_even_after_a_holding_lock_release():
    jobs, now, goal = filling()
    jobs.on_arm_state("arm_left", "PICKING", "", True, "b1", True)
    jobs.on_arm_state("arm_left", "PAUSED", "LOCK_RELEASED", True, "b1", False)
    jobs.on_arm_state("arm_left", "PICKING", "", True, "b1", True)
    jobs.take_output()
    now[0] = jobs.params.fill_timeout_s + 0.5
    jobs.check_timeouts(now[0])
    assert "ROBOT_TIMEOUT" in codes(jobs.take_output())
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {}, "OPERATOR_ABORT")
    out = jobs.take_output()
    assert [f.robot for f in faults(out)] == ["r1"] and "FILL_ABORTED" not in codes(out)


def test_a_lock_release_seen_after_the_gripper_opened_counts_within_the_same_goal():
    jobs, _, goal = filling()
    jobs.on_arm_state("arm_left", "PICKING", "", True, "b1", True)
    jobs.on_arm_state("arm_left", "PAUSED", "LOCK_RELEASED", False, "b1", False)
    jobs.take_output()
    jobs.on_fill_result(goal.goal_id, True, {"A": 2, "B": 2}, {})
    assert faults(jobs.take_output())


def test_holding_seen_before_the_goal_does_not_count():
    jobs, _ = arm()
    jobs.on_arm_state("arm_left", "PLACING", "", True, "b1", True)
    jobs.on_command(ASK)
    goal = cmds(jobs.take_output(), "FillCmd")[0]
    jobs.on_arm_state("arm_left", "PAUSED", "LOCK_RELEASED", False, "b1", False)
    jobs.on_fill_result(goal.goal_id, True, {"A": 2, "B": 2}, {})
    assert not faults(jobs.take_output())


def test_a_lock_release_on_an_empty_arm_changes_nothing():
    jobs, _, goal = filling()
    jobs.on_arm_state("arm_left", "PAUSED", "LOCK_RELEASED", False, "b1", False)
    jobs.on_fill_result(goal.goal_id, True, {"A": 2, "B": 2}, {})
    assert not faults(jobs.take_output())


# ---- ⑥ 상태가 끊기면 상태 모름: 배차를 막되 담기는 보류하지 않음 ----
def test_a_lost_arm_state_blocks_the_workcell_without_holding_the_fill():
    jobs, _, _ = filling()
    jobs.on_arm_state_lost("arm_left")
    out = jobs.take_output()
    assert blocks(out) == [("WORK", True)] and not faults(out)
    assert "ARM_STATE_LOST" in codes(out)
    jobs.on_arm_state("arm_left", "PICKING", "", False, "b1", True)
    out = jobs.take_output()
    assert blocks(out) == [("WORK", False)] and "ARM_STATE_BACK" in codes(out)


# ---- ⑪ 재시작([초기화])과 [복구] ----
def restarted(holding=False):
    jobs, now, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 2)
    if holding:
        jobs.on_arm_state("arm_left", "PICKING", "", True, "b1", True)
    jobs.take_output()
    jobs.on_arm_state("arm_left", "IDLE", "", False, "b2", True)
    return jobs, now, goal, jobs.take_output()


def test_a_restart_counts_the_last_feedback_and_waits_for_resume():
    _, _, _, out = restarted()
    assert ArmFillPlaced("r1", {"A": 2}) in out
    assert not faults(out) and "ARM_RESTARTED" in codes(out)


def test_resume_after_a_restart_asks_for_the_rest():
    jobs, _, _, _ = restarted()
    assert jobs.on_resume_arm("arm_right") == (RESUME_REFILL, "")
    assert ArmFillResumed("r1") in jobs.take_output()
    jobs.on_command(ArmFillCmd("r1", "WORK", "O-004", {"B": 2}))
    assert cmds(jobs.take_output(), "FillCmd")[0].items == {"B": 2}


def test_resume_after_a_restart_into_paused_lifts_the_pause_in_one_go():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 2)
    jobs.take_output()
    jobs.on_arm_state("arm_left", "PAUSED", "", False, "b2", True)
    assert blocks(jobs.take_output()) == [("WORK", True)]
    assert jobs.on_resume_arm("arm_left") == (RESUME_SET_PAUSE_OFF, "")
    assert ArmFillResumed("r1") in jobs.take_output()
    jobs.on_arm_state("arm_left", "IDLE", "", False, "b2", True)
    assert blocks(jobs.take_output()) == [("WORK", False)]
    jobs.on_command(ArmFillCmd("r1", "WORK", "O-004", {"B": 2}))
    assert cmds(jobs.take_output(), "FillCmd")[0].items == {"B": 2}


def test_resume_after_a_restart_does_not_count_a_lost_paused_arm():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 2)
    jobs.take_output()
    jobs.on_arm_state("arm_left", "PAUSED", "", False, "b2", True)
    jobs.on_arm_state_lost("arm_left")
    jobs.take_output()
    assert jobs.on_resume_arm("arm_left") == (RESUME_REFILL, "")
    assert ArmFillResumed("r1") in jobs.take_output()


def test_no_new_goal_goes_out_before_resume():
    jobs, _, _, _ = restarted()
    jobs.on_command(ArmFillCmd("r1", "WORK", "O-004", {"B": 2}))
    assert jobs.take_output() == [ArmDeclined("r1")]


def test_a_late_result_of_the_dropped_goal_is_ignored():
    jobs, _, goal, _ = restarted()
    jobs.on_fill_result(goal.goal_id, True, {"A": 2, "B": 2}, {})
    out = jobs.take_output()
    assert not cmds(out, "ArmFillResult") and not cmds(out, "ArmLate")
    assert "ARM_LATE_RESULT" in codes(out)


def test_a_restart_while_holding_holds_without_resume():
    jobs, _, _, out = restarted(holding=True)
    placed = [p for p in out if isinstance(p, ArmFillPlaced)]
    assert placed == [ArmFillPlaced("r1", {"A": 2}, held=True)]
    assert [f.robot for f in faults(out)] == ["r1"]
    assert jobs.on_resume_arm("arm_left") == ("", "ORDER_STATE")


def test_a_restart_counts_the_last_kinds():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 1, {"B": 1})
    jobs.take_output()
    jobs.on_arm_state("arm_left", "IDLE", "", False, "b2", True)
    assert ArmFillPlaced("r1", {"B": 1}) in jobs.take_output()


def test_resume_on_a_live_goal_unpauses_both_arms():
    jobs, _, _ = filling()
    assert jobs.on_resume_arm("arm_left") == (RESUME_SET_PAUSE_OFF, "")


def test_resume_refusals():
    jobs, _ = arm()
    assert jobs.on_resume_arm("arm_nowhere") == ("", "NOT_FOUND")
    assert jobs.on_resume_arm("arm_left") == ("", "ORDER_STATE")


#   담기 없는 작업대의 PAUSED 팔도 [복구]로 두 팔에 set_pause(false)를 보낸다 (B-01 1-3 ①)
def test_resume_on_a_paused_arm_with_no_fill_unpauses_both_arms():
    jobs, _ = arm()
    jobs.on_arm_state("arm_right", "PAUSED", "", False, "b1", True)
    jobs.take_output()
    assert jobs.on_resume_arm("arm_left") == (RESUME_SET_PAUSE_OFF, "")
    assert codes(jobs.take_output()) == ["ARM_RESUMED"]
    jobs.on_arm_state("arm_right", "IDLE", "", False, "b1", True)
    assert blocks(jobs.take_output()) == [("WORK", False)]


def test_resume_on_an_arm_whose_state_was_lost_while_paused_is_refused():
    jobs, _ = arm()
    jobs.on_arm_state("arm_right", "PAUSED", "", False, "b1", True)
    jobs.on_arm_state_lost("arm_right")
    jobs.take_output()
    assert jobs.on_resume_arm("arm_left") == ("", "ORDER_STATE")


def test_resume_on_a_paused_swap_arm_is_still_refused():
    jobs, _ = arm()
    jobs.on_arm_state("arm_ship", "PAUSED", "", False, "b1", True)
    jobs.take_output()
    assert jobs.on_resume_arm("arm_ship") == ("", "ORDER_STATE")


# ---- ⑫ 담기 진행: 담은 수는 마지막 feedback ----
def test_feedback_reports_the_placed_items_in_goal_order_and_the_last_count_wins():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 3)
    assert jobs.take_output() == [ArmFillProgress("r1", {"A": 2, "B": 1})]
    jobs.on_fill_feedback(goal.goal_id, "arm_right", "RETURNING", 2)
    assert jobs.take_output() == [ArmFillProgress("r1", {"A": 2})]
    assert jobs.arm_task("arm_right") == ("RETURNING", "O-004")
    jobs.on_fill_feedback(goal.goal_id + 9, "arm_left", "PLACING", 4)
    assert not jobs.take_output()


def test_feedback_with_kinds_reports_them_as_is():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 1, {"B": 1})
    assert jobs.take_output() == [ArmFillProgress("r1", {"B": 1})]
    jobs.on_fill_feedback(goal.goal_id, "arm_right", "PLACING", 2, {"A": 1, "B": 1})
    assert jobs.take_output() == [ArmFillProgress("r1", {"A": 1, "B": 1})]


def test_same_kinds_with_a_new_phase_report_nothing():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 1, {"B": 1})
    jobs.take_output()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "RETURNING", 1, {"B": 1})
    assert jobs.take_output() == []


#   종류별 값이 비면 goal items 순서대로 채우고 목표마다 한 번 경고 (K-F3)
def test_kinds_missing_falls_back_to_goal_order_once():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 3, {})
    out = jobs.take_output()
    assert ArmFillProgress("r1", {"A": 2, "B": 1}) in out
    assert codes(out).count("FILL_PLACED_KINDS_MISSING") == 1
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 4, {})
    assert "FILL_PLACED_KINDS_MISSING" not in codes(jobs.take_output())


#   목표에 없는 종류 · 요청 수 초과는 목표로 자르고 경고 (사용자 결정 D1, 2026-12-04)
def test_kinds_outside_the_goal_are_clipped_with_a_warning():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 4, {"A": 3, "Z": 1})
    out = jobs.take_output()
    assert ArmFillProgress("r1", {"A": 2}) in out
    assert "FILL_PLACED_ADJUSTED" in codes(out)


def test_a_total_that_disagrees_with_the_kinds_warns_once_per_goal():
    jobs, _, goal = filling()
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 2, {"A": 1})
    out = jobs.take_output()
    assert ArmFillProgress("r1", {"A": 1}) in out
    assert codes(out).count("FILL_PLACED_ADJUSTED") == 1
    jobs.on_fill_feedback(goal.goal_id, "arm_left", "PLACING", 3, {"A": 1, "B": 0})
    assert "FILL_PLACED_ADJUSTED" not in codes(jobs.take_output())


# ---- PAUSED 동안 담기 시간 초과를 세지 않고, 벗어나면 남은 시간부터 ----
def paused_at_100_for_long():
    jobs, now, goal = filling()
    now[0] = 100.0
    jobs.on_arm_state("arm_left", "PAUSED", "LOCK_RELEASED", False, "b1", True)
    jobs.take_output()
    now[0] = 2000.0
    jobs.check_timeouts(now[0])
    return jobs, now, goal


def test_a_paused_fill_does_not_time_out():
    jobs, _, _ = paused_at_100_for_long()
    out = jobs.take_output()
    assert not cmds(out, "CancelCmd") and not faults(out)
    assert "ROBOT_TIMEOUT" not in codes(out)


def test_the_fill_timer_goes_on_from_the_rest_after_resume():
    jobs, now, goal = paused_at_100_for_long()
    jobs.take_output()
    assert jobs.on_resume_arm("arm_left") == (RESUME_SET_PAUSE_OFF, "")
    jobs.on_arm_state("arm_left", "PICKING", "", False, "b1", True)
    jobs.take_output()
    # 남은 1100 s
    now[0] = 3100.0
    jobs.check_timeouts(now[0])
    assert not cmds(jobs.take_output(), "CancelCmd")
    now[0] = 3101.0
    jobs.check_timeouts(now[0])
    out = jobs.take_output()
    assert cmds(out, "CancelCmd")[0].goal_id == goal.goal_id
    assert "ROBOT_TIMEOUT" in codes(out) and not faults(out)


# ---- 상태가 끊긴 팔의 담기를 강제 일부 출고로 버림 (D-05f-1 시험, 스프린트 5) ----
#   주문 쪽 force_partial이 ArmDropCmd를 내면 목표를 취소하고 버리며, 다시 연결된 뒤 그 목표의
#   늦은 결과는 ArmLate로만 넘긴다(취소 대기 arm_cancel_wait_s가 지난 뒤에도)
def dropped_while_lost():
    jobs, now, goal = filling()
    jobs.on_arm_state_lost("arm_left")
    jobs.take_output()
    jobs.on_command(ArmDropCmd("r1", False, "O-004", 1))
    return jobs, now, goal, jobs.take_output()


def test_a_drop_while_the_arm_state_is_lost_cancels_and_clears_the_goal():
    jobs, _, goal, out = dropped_while_lost()
    assert out == [CancelCmd("workcell", goal.goal_id),
                   ArmLost("r1", goal.goal_id, "workcell", FILL, cleared=True,
                           order_id="O-004", bound=1)]
    assert not jobs.holds(goal.goal_id)
    assert jobs._block_of(STATIONS["WORK"]) == "arm_left state unknown"


@pytest.mark.parametrize("boot", ["b1", "b2"])  # 같은 프로그램 · 재시작
@pytest.mark.parametrize("wait", [False, True])
def test_a_late_result_of_the_dropped_goal_after_the_arm_is_back_is_only_late(boot, wait):
    jobs, now, goal, _ = dropped_while_lost()
    if wait:
        now[0] += jobs.params.arm_cancel_wait_s + 1.0
        jobs.check_timeouts(now[0])
    jobs.on_arm_state("arm_left", "IDLE", "", False, boot, True)
    jobs.take_output()
    jobs.on_fill_result(goal.goal_id, True, {"A": 2, "B": 2}, {})
    out = jobs.take_output()
    assert cmds(out, "ArmLate") == [ArmLate(goal.goal_id, FILL, placed={"A": 2, "B": 2})]
    assert not cmds(out, "ArmFillResult") and not faults(out)


def test_a_late_result_of_the_dropped_goal_leaves_the_next_fill_alone():
    jobs, now, goal, _ = dropped_while_lost()
    now[0] += jobs.params.arm_cancel_wait_s + 1.0
    jobs.on_arm_state("arm_left", "IDLE", "", False, "b1", True)
    jobs.take_output()
    jobs.on_command(ArmFillCmd("r2", "WORK", "O-005", {"A": 1}))
    [nxt] = cmds(jobs.take_output(), "FillCmd")
    jobs.on_fill_result(goal.goal_id, True, {"A": 2, "B": 2}, {})
    out = jobs.take_output()
    assert cmds(out, "ArmLate") and not cmds(out, "ArmFillResult")
    assert jobs.holds(nxt.goal_id)
