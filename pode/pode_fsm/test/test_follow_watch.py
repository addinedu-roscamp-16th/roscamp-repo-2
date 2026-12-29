"""FollowPath 명령 유실(H1 · H2) 감지와 (가) 다시 보내기. ROS 없이 시각을 초로 준다."""
from pode_fsm.core import NAV_ABORTED, CancelNav, Finish, SendPath
from pode_fsm.follow_watch import H1, FollowWatch, lost_detail, lost_log
from pode_fsm.params import FsmParams
from test_core import P3, P4, kinds, move, no_obstacle, ready
from test_order import S1, S2
from test_order import ready as order_ready
from test_order import order


def _sends(cmds):
    return [c for c in cmds if isinstance(c, SendPath)]


# ---- 감지 문구는 관제가 그대로 읽는다 ----
def test_the_log_and_detail_texts_are_fixed():
    assert lost_log("H2", 7) == "FOLLOW_LOST_H2 seq=7"
    assert lost_log("H1", 3) == "FOLLOW_LOST_H1 seq=3"
    assert lost_detail("H2", 7) == "NAV_CMD_LOST H2 seq=7"
    assert lost_detail("H1", 3) == "NAV_CMD_LOST H1 seq=3"


def test_the_defaults_detect_but_do_not_resend():
    p = FsmParams()
    assert (p.follow_lost_detect_s, p.follow_watch_s, p.follow_resend_max) == (1.0, 0.0, 2)


# ---- H2: 수락 뒤 피드백도 결과도 없음 ----
def test_an_accepted_goal_without_feedback_or_result_is_h2_once_after_the_limit():
    w = FollowWatch(1.0)
    w.sent(1)
    w.accepted(1, 10.0)
    assert w.due(10.9) == ([], [])
    assert w.due(11.0) == ([1], [])
    assert w.due(12.0) == ([], [])


def test_feedback_in_time_is_not_h2():
    w = FollowWatch(1.0)
    w.sent(1)
    w.accepted(1, 10.0)
    w.feedback(1)
    assert w.due(20.0) == ([], [])


def test_feedback_before_the_accept_answer_is_not_h2():
    w = FollowWatch(1.0)
    w.sent(1)
    w.feedback(1)
    w.accepted(1, 10.0)
    assert w.due(20.0) == ([], [])


def test_a_result_in_time_is_not_h2():
    w = FollowWatch(1.0)
    w.sent(1)
    w.accepted(1, 10.0)
    assert w.result(1, "aborted", 10.5) == ""
    assert w.due(20.0) == ([], [])


def test_detection_off_reports_nothing():
    w = FollowWatch(0.0)
    w.sent(1)
    w.accepted(1, 10.0)
    assert w.due(20.0) == ([], [])
    w.canceled(21.0, [1])
    w.sent(2)
    w.accepted(2, 21.01)
    assert w.result(2, "aborted", 21.1) == ""


def test_the_watch_reports_a_stale_goal_once_at_its_own_limit():
    w = FollowWatch(1.0, watch_s=1.5)
    w.sent(1)
    w.accepted(1, 10.0)
    assert w.due(11.0) == ([1], [])
    assert w.due(11.5) == ([], [1])
    assert w.due(13.0) == ([], [])


def test_a_goal_the_robot_cancelled_is_not_h2_when_its_result_comes_late():
    w = FollowWatch(1.0, watch_s=1.0)
    w.sent(1)
    w.accepted(1, 10.0)
    w.canceled(10.2, [1])
    assert w.due(12.0) == ([], [])
    assert w.result(1, "canceled", 12.5) == ""


def test_a_pending_goal_cancelled_before_its_accept_is_not_h2():
    w = FollowWatch(1.0)
    w.sent(1)
    w.canceled(10.0, [1])
    w.accepted(1, 10.1)
    assert w.due(12.0) == ([], [])


# ---- 상태가 쌓이지 않음: 끝난 seq, 보내지 않은 seq의 알림은 버린다 ----
def test_late_feedback_or_accept_after_the_result_leaves_no_state():
    w = FollowWatch(1.0)
    w.sent(1)
    w.feedback(1)
    w.result(1, "succeeded", 10.0)
    w.feedback(1)
    w.accepted(1, 10.1)
    assert w.open_count() == 0
    assert w.due(20.0) == ([], [])


def test_unknown_seqs_are_ignored():
    w = FollowWatch(1.0)
    w.accepted(9, 10.0)
    w.feedback(9)
    assert w.result(9, "aborted", 10.1) == ""
    assert w.open_count() == 0


# ---- H1: 취소 뒤 0.5 s 안에 다음 goal이 피드백 없이 ABORTED ----
def test_the_next_goal_aborted_without_feedback_soon_after_a_cancel_is_h1():
    w = FollowWatch(1.0)
    w.sent(1)
    w.canceled(10.0, [1])
    w.sent(2)
    w.accepted(2, 10.02)
    assert w.result(1, "canceled", 10.05) == ""
    assert w.result(2, "aborted", 10.1) == H1


def test_a_cancel_that_reached_no_goal_is_not_an_h1_reference():
    w = FollowWatch(1.0)
    w.canceled(10.0, [])
    w.sent(2)
    w.accepted(2, 10.02)
    assert w.result(2, "aborted", 10.1) == ""


def test_an_abort_after_feedback_is_not_h1():
    w = FollowWatch(1.0)
    w.sent(1)
    w.canceled(10.0, [1])
    w.sent(2)
    w.accepted(2, 10.02)
    w.feedback(2)
    assert w.result(2, "aborted", 10.1) == ""


def test_an_abort_later_than_the_window_is_not_h1():
    w = FollowWatch(1.0)
    w.sent(1)
    w.canceled(10.0, [1])
    w.sent(2)
    assert w.result(2, "aborted", 10.6) == ""


def test_only_the_first_goal_after_the_cancel_counts_for_h1():
    w = FollowWatch(1.0)
    w.sent(1)
    w.canceled(10.0, [1])
    w.sent(2)
    w.sent(3)
    assert w.result(3, "aborted", 10.1) == ""


def test_a_lost_result_or_other_outcome_is_not_h1():
    w = FollowWatch(1.0)
    w.sent(1)
    w.canceled(10.0, [1])
    w.sent(2)
    assert w.result(2, "aborted", 10.1, lost=True) == ""
    w.canceled(11.0, [2])
    w.sent(3)
    assert w.result(3, "canceled", 11.1) == ""


def test_an_abort_without_a_cancel_before_it_is_not_h1():
    w = FollowWatch(1.0)
    w.sent(1)
    assert w.result(1, "aborted", 0.1) == ""


# ---- (가) FSM: 같은 남은 경로를 취소 없이 새 seq로 ----
def test_the_watch_off_leaves_a_stale_goal_alone():
    fsm = ready()
    first = _sends(move(fsm, "g1", 0.0))[0]
    assert fsm.follow_stale(first.seq, 1.0, (*P3, 1.57), no_obstacle) == []


def test_a_stale_goal_is_resent_without_a_cancel():
    fsm = ready(follow_watch_s=1.0)
    first = _sends(move(fsm, "g1", 0.0))[0]
    cmds = fsm.follow_stale(first.seq, 1.0, (*P3, 1.57), no_obstacle)
    assert kinds(cmds) == ["SendPath"]
    again = cmds[0]
    assert again.seq == first.seq + 1
    assert again.poses[-1] == first.poses[-1]
    assert not [c for c in cmds if isinstance(c, CancelNav)]


def test_only_the_current_seq_is_resent():
    fsm = ready(follow_watch_s=1.0)
    first = _sends(move(fsm, "g1", 0.0))[0]
    fsm.follow_stale(first.seq, 1.0, (*P3, 1.57), no_obstacle)
    assert fsm.follow_stale(first.seq, 2.0, (*P3, 1.57), no_obstacle) == []


def test_a_late_result_of_the_old_seq_is_ignored_after_a_resend():
    fsm = ready(follow_watch_s=1.0)
    first = _sends(move(fsm, "g1", 0.0))[0]
    fsm.follow_stale(first.seq, 1.0, (*P3, 1.57), no_obstacle)
    assert fsm.nav_result(first.seq, "aborted", 1.2, (*P3, 1.57), no_obstacle) == []
    assert fsm.has_goal()


def test_a_rejected_resend_keeps_the_old_seq_busy_until_its_own_result():
    fsm = ready(follow_watch_s=1.0)
    first = _sends(move(fsm, "g1", 0.0))[0]
    again = _sends(fsm.follow_stale(first.seq, 1.0, (*P3, 1.57), no_obstacle))[0]
    fsm.nav_result(again.seq, "rejected", 1.1, (*P3, 1.57), no_obstacle)
    assert fsm._nav_busy(100.0), "the old goal may still drive"
    fsm.nav_result(first.seq, "aborted", 100.5, (*P3, 1.57), no_obstacle)
    assert not fsm._nav_busy(100.6)


def test_resends_stop_at_the_cap_and_the_goal_fails_like_an_aborted_follow_path():
    fsm = ready(follow_watch_s=1.0, follow_resend_max=2, recovery_attempts=0)
    seq = _sends(move(fsm, "g1", 0.0))[0].seq
    for t in (1.0, 2.0):
        cmds = fsm.follow_stale(seq, t, (*P3, 1.57), no_obstacle)
        assert kinds(cmds) == ["SendPath"]
        seq = cmds[0].seq
    cmds = fsm.follow_stale(seq, 3.0, (*P3, 1.57), no_obstacle)
    assert [c for c in cmds if isinstance(c, Finish)] == [Finish("g1", False, NAV_ABORTED)]
    assert "CancelNav" in kinds(cmds)
    assert not fsm.has_goal()


def test_the_cap_is_per_goal():
    fsm = ready(follow_watch_s=1.0, follow_resend_max=1)
    seq = _sends(move(fsm, "g1", 0.0))[0].seq
    fsm.follow_stale(seq, 1.0, (*P3, 1.57), no_obstacle)
    seq = _sends(move(fsm, "g2", 1.5, path=(P3, P4), target=P4))[0].seq
    assert kinds(fsm.follow_stale(seq, 2.5, (*P3, 1.57), no_obstacle)) == ["SendPath"]


def test_an_order_run_is_resent_and_keeps_its_order():
    fsm = order_ready(follow_watch_s=1.0)
    first = _sends(order(fsm, "o1", 0.0, [S1, S2]))[0]
    cmds = fsm.follow_stale(first.seq, 1.0, (0.3, 0.3, 0.0), no_obstacle)
    assert kinds(cmds) == ["SendPath"]
    assert fsm.is_running("o1")


def test_an_order_run_that_runs_out_of_resends_ends_the_order():
    fsm = order_ready(follow_watch_s=1.0, follow_resend_max=0, recovery_attempts=0,
                      local_yield=False)
    first = _sends(order(fsm, "o1", 0.0, [S1, S2]))[0]
    cmds = fsm.follow_stale(first.seq, 1.0, (0.3, 0.3, 0.0), no_obstacle)
    assert [(c.goal_id, c.success, c.reason) for c in cmds if isinstance(c, Finish)] == [
        ("o1", False, NAV_ABORTED)]


# ---- (가) 지나온 길 물러나기(Retreat 경로)도 같은 상한으로 다시 보낸다 ----
AT_P4 = (*P4, 1.57)
BACK = [P4, P3]


def _retreat(fsm, t=1.0):
    return _sends(fsm.retreat("r1", t, 0.4, 0.05, path=BACK, pose=AT_P4))[0]


def test_a_stale_retreat_path_is_left_alone_with_the_watch_off():
    fsm = ready(pose=AT_P4)
    first = _retreat(fsm)
    assert fsm.follow_stale(first.seq, 2.0, AT_P4, no_obstacle) == []


def test_a_stale_retreat_path_is_resent_backwards_without_a_cancel():
    fsm = ready(pose=AT_P4, follow_watch_s=1.0)
    first = _retreat(fsm)
    cmds = fsm.follow_stale(first.seq, 2.0, AT_P4, no_obstacle)
    (again,) = _sends(cmds)
    assert again.seq == first.seq + 1 and again.reverse
    assert again.poses[-1] == first.poses[-1]
    assert "CancelNav" not in kinds(cmds) and fsm.has_goal()
    assert fsm.nav_result(first.seq, "aborted", 2.1, AT_P4, no_obstacle) == []


def test_a_retreat_path_that_runs_out_of_resends_fails_like_a_lost_follow_path():
    fsm = ready(pose=AT_P4, follow_watch_s=1.0, follow_resend_max=1)
    seq = _retreat(fsm).seq
    seq = _sends(fsm.follow_stale(seq, 2.0, AT_P4, no_obstacle))[0].seq
    twin = ready(pose=AT_P4)
    twin_seq = _retreat(twin).seq
    cmds = fsm.follow_stale(seq, 3.0, AT_P4, no_obstacle)
    want = twin.nav_lost(twin_seq, 3.0, AT_P4, no_obstacle)
    assert [(c.goal_id, c.success, c.reason) for c in cmds if isinstance(c, Finish)] == [
        (c.goal_id, c.success, c.reason) for c in want if isinstance(c, Finish)]
    assert not fsm.has_goal()


def test_a_resent_retreat_path_keeps_its_first_time_limit():
    """다시 보내도 물러나기 시간 한도는 처음 그대로다(늘리지 않는다)."""
    fsm = ready(pose=AT_P4, follow_watch_s=1.0)
    _retreat(fsm)
    g = fsm._active
    since, allowance = g.since, g.allowance_s
    assert _sends(fsm.follow_stale(g.seq, 2.0, AT_P4, no_obstacle))
    assert (g.since, g.allowance_s) == (since, allowance)


def test_a_retreat_past_its_time_limit_is_not_resent():
    fsm = ready(pose=AT_P4, follow_watch_s=1.0)
    _retreat(fsm)
    g = fsm._active
    assert fsm.follow_stale(g.seq, g.since + g.allowance_s, AT_P4, no_obstacle) == []
    assert g.resends == 0


def test_a_backup_retreat_is_not_watched():
    fsm = ready(follow_watch_s=1.0)
    fsm.retreat("r1", 1.0, 0.3, 0.1)
    assert fsm.follow_stale(fsm._active.seq, 2.0, (*P3, 1.57), no_obstacle) == []
