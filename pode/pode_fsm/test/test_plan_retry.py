"""길 만들기 실패 재시도(plan_fail_retry, ROS 없음): 물러나기, 기다리기, 포기, 끔."""
import pytest
from pode_fsm.backup import BackUp
from pode_fsm.core import (
    BLOCKED,
    MOVING,
    NAV_ABORTED,
    RECOVERING,
    Finish,
    FsmParams,
    LimitSpeed,
    PodeFsm,
)
from pode_fsm.nav_goal import MODE_NAV_GOAL, CancelNavGoal, SendNavGoal
from pode_fsm.plan_retry import BACK_UP, GIVE_UP, WAIT, OwnCell, PlanRetry, PlanStatus

HERE = (1.745, 0.394, -0.19)
TARGET = (1.66, 0.15, 0.0)
STILL = (0.0, 0.0)


# ---- 순수 규칙 ----
def test_next_backs_up_once_then_waits_three_times_then_gives_up():
    t = PlanRetry()
    assert [t.next(True) for _ in range(6)] == [BACK_UP, WAIT, WAIT, WAIT, GIVE_UP, GIVE_UP]


def test_next_backs_up_when_the_cell_becomes_blocked_after_a_wait():
    t = PlanRetry()
    assert [t.next(False), t.next(True), t.next(True)] == [WAIT, BACK_UP, WAIT]


def test_one_failure_or_a_path_in_between_does_not_trigger():
    t = PlanRetry()
    assert not t.failed(HERE)
    t.ok()
    assert not t.failed(HERE)
    assert t.failed(HERE)


def test_the_count_survives_a_path_but_not_a_real_move():
    t = PlanRetry()
    t.failed(HERE)
    t.next(False)
    t.ok()
    t.moved((HERE[0] + 0.29, HERE[1]))
    assert t.waits == 1
    t.moved((HERE[0] + 0.31, HERE[1]))
    assert t.waits == 0 and t.origin is None


def test_plan_status_reports_each_finished_goal_once_in_order():
    s = PlanStatus()
    assert s.read([("a", 1, 4), ("b", 2, 2)]) == [True]
    assert s.read([("a", 1, 4), ("b", 2, 6)]) == [False]
    assert s.read([("a", 1, 4), ("b", 2, 6)]) == []
    assert s.read([("d", 4, 4), ("c", 3, 6), ("e", 5, 5)]) == [False, True]


def test_own_cell_remembers_through_a_cleared_map():
    c = OwnCell(99)
    assert not c.blocked(0.0, HERE)
    c.see(1.0, HERE, 99)
    c.see(2.0, HERE, 0)
    c.see(2.5, HERE, None)
    assert c.blocked(3.4, HERE) and not c.blocked(3.6, HERE)
    assert not c.blocked(3.4, (HERE[0] + 0.05, HERE[1])) and not c.blocked(3.4, None)


# ---- 상태 기계 ----
class Rig:
    def __init__(self, **params):
        self.fsm = PodeFsm(FsmParams(**params), robot_id="pode3")
        self.t, self.pose, self.cmds = 0.0, HERE, []
        self.fsm.tick(0.0, HERE, STILL, lambda _p: False)

    def goal(self, name="g1"):
        self.add(self.fsm.move(name, self.t, "Q2", TARGET, [], self.pose, mode=MODE_NAV_GOAL))
        return self

    def add(self, cmds):
        """Nav2처럼 취소에는 canceled로 답한다."""
        self.cmds += [(round(self.t, 2), c) for c in cmds if not isinstance(c, LimitSpeed)]
        for c in cmds:
            if isinstance(c, CancelNavGoal):
                for seq in list(self.fsm._goals._live):
                    self.add(self.fsm.nav_goal_result(seq, "canceled", self.t, self.pose))

    def run(self, seconds):
        for _ in range(round(seconds / 0.1)):
            self.t += 0.1
            self.fsm.heartbeat(self.t)
            self.add(self.fsm.tick(self.t, self.pose, STILL, lambda _p: False))
        return self

    def plan(self, ok=False, own=False, times=2):
        for _ in range(times):
            self.add(self.fsm.plan_result(ok, self.t, self.pose, own))
        return self

    def take(self):
        out, self.cmds = self.cmds, []
        return out

    def names(self):
        return [type(c).__name__ for _, c in self.take()]


def on(**params):
    return Rig(plan_fail_retry=True, **params)


@pytest.mark.parametrize("local_yield", [True, False])
def test_off_by_default_plan_failures_change_nothing(local_yield):
    quiet = Rig(local_yield=local_yield).goal()
    told = Rig(local_yield=local_yield).goal()
    for _ in range(15):
        told.plan(own=True)
        assert told.run(1.0).fsm.state() == quiet.run(1.0).fsm.state()
    assert told.take() == quiet.take()


@pytest.mark.parametrize("local_yield", [True, False])
def test_a_blocked_own_cell_backs_up_a_tenth_and_sends_the_goal_again(local_yield):
    rig = on(local_yield=local_yield).goal()
    rig.take()
    rig.plan(own=True)
    assert rig.names() == ["CancelNavGoal"] and rig.fsm.state() == RECOVERING
    rig.run(0.2)
    [(_, back)] = rig.take()
    assert isinstance(back, BackUp) and back.distance_m == pytest.approx(0.10)
    rig.run(1.0)
    rig.add(rig.fsm.backup_result(back.seq, "succeeded", rig.t, rig.pose))
    assert rig.names() == ["SendNavGoal"] and rig.fsm.state() == RECOVERING
    rig.plan(ok=True, times=1)
    assert rig.fsm.state() == MOVING


def backing():
    rig = on().goal().plan(own=True).run(0.2)
    return rig, [c for _, c in rig.take() if isinstance(c, BackUp)][0]


def refuse(rig, back, code=714):
    rig.add(rig.fsm.backup_result(back.seq, "aborted", rig.t, rig.pose, code))
    return [c for _, c in rig.take()]


def test_a_backup_with_no_room_is_asked_shorter_then_goes_on_with_the_waits():
    rig, back = backing()
    asked = [back.distance_m]
    while isinstance(back, BackUp):
        [back] = refuse(rig, back)
        if isinstance(back, BackUp):
            assert rig.fsm.state() == RECOVERING
            asked.append(back.distance_m)
    assert asked == pytest.approx([0.10, 0.08, 0.06, 0.04])
    assert type(back).__name__ == "SendNavGoal"
    rig.plan(own=True)
    assert rig.names() == ["CancelNavGoal"]
    assert "BackUp" not in rig.run(3.2).names()


def test_a_backup_that_stopped_on_the_way_is_enough():
    rig, back = backing()
    rig.pose = (HERE[0] - 0.05, HERE[1], HERE[2])
    assert [type(c).__name__ for c in refuse(rig, back)] == ["SendNavGoal"]


@pytest.mark.parametrize("code", [0, 106, 711])
def test_a_backup_that_failed_for_another_reason_is_not_asked_shorter(code):
    rig, back = backing()
    assert [type(c).__name__ for c in refuse(rig, back, code)] == ["SendNavGoal"]


def test_a_backup_without_an_answer_is_cancelled_and_the_goal_sent_again():
    rig = on().goal().plan(own=True).run(0.2)
    rig.take()
    assert rig.run(7.2).names() == ["CancelBackUp", "SendNavGoal"]


def test_a_blocked_aisle_waits_three_seconds_and_sends_the_goal_again():
    rig = on().goal()
    rig.take()
    rig.plan()
    assert rig.names() == ["CancelNavGoal"] and rig.fsm.state() == RECOVERING
    assert rig.run(2.8).names() == []
    assert rig.run(0.4).names() == ["SendNavGoal"]


def give_up(rig):
    for _ in range(3):
        rig.plan().run(3.1)
    return rig.plan()


def test_after_three_waits_the_robot_shows_blocked_and_keeps_the_goal():
    rig = give_up(on().goal())
    kinds = rig.names()
    assert kinds.count("SendNavGoal") == 4 and kinds.count("CancelNavGoal") == 3
    assert rig.fsm.state() == BLOCKED and rig.fsm.has_goal()
    # 포기한 goal은 더 건드리지 않는다
    assert rig.plan().run(5.0).plan().names() == []
    assert rig.fsm.state() == BLOCKED


def test_a_path_after_giving_up_lets_the_robot_drive_on():
    rig = give_up(on().goal())
    rig.plan(ok=True, times=1)
    rig.pose = (HERE[0] - 0.2, HERE[1], HERE[2])
    assert rig.run(0.2).fsm.state() == MOVING


def test_after_giving_up_the_next_goal_in_the_same_place_is_left_to_nav2():
    rig = give_up(on().goal())
    rig.goal("g2")
    rig.take()
    assert rig.plan(times=5).run(5.0).plan(times=5).names() == []
    assert rig.run(5.5).fsm.state() == BLOCKED
    rig.add(rig.fsm.nav_goal_result(rig.fsm._goals._seq, "aborted", rig.t, rig.pose))
    ends = [c for _, c in rig.take() if isinstance(c, Finish)]
    assert ends == [Finish("g2", False, NAV_ABORTED)]


def test_the_same_goal_blocked_again_further_on_is_retried():
    rig = give_up(on().goal())
    rig.plan(ok=True, times=1)
    rig.pose = (HERE[0] - 0.5, HERE[1], HERE[2])
    rig.run(0.2).take()
    assert rig.plan(own=True).names() == ["CancelNavGoal"] and rig.fsm.state() == RECOVERING


def test_one_failure_of_the_old_goal_is_not_added_to_the_new_one():
    rig = on().goal().plan(times=1).goal("g2")
    rig.take()
    assert rig.plan(times=1).names() == []
    assert rig.plan(times=1).names() == ["CancelNavGoal"]


@pytest.mark.parametrize("at_target, ends", [(True, 1), (False, 0)])
def test_an_arrival_that_crosses_the_cancel_still_counts(at_target, ends):
    rig = on().goal()
    rig.pose = TARGET if at_target else HERE
    rig.take()
    cmds = [c for _ in range(2) for c in rig.fsm.plan_result(False, rig.t, rig.pose, False)]
    assert [type(c) for c in cmds] == [CancelNavGoal]
    rig.add(rig.fsm.nav_goal_result(rig.fsm._goals._seq, "succeeded", rig.t, rig.pose))
    done = [c for _, c in rig.take() if isinstance(c, Finish) and c.success]
    assert len(done) == ends and (rig.fsm.state() == RECOVERING) == (not ends)


def test_the_count_goes_on_when_the_fleet_changes_the_goal():
    rig = on().goal().plan().run(3.1).plan().run(1.0).goal("g2").plan().run(3.1)
    rig.take()
    rig.plan()
    assert rig.fsm.state() == BLOCKED and rig.names() == []


def test_moving_away_starts_a_new_count():
    rig = give_up(on().goal())
    rig.plan(ok=True, times=1)
    rig.pose = (HERE[0] - 0.4, HERE[1], HERE[2])
    rig.run(0.2).goal("g2")
    rig.take()
    assert rig.plan().names() == ["CancelNavGoal"] and rig.fsm.state() == RECOVERING


def test_a_new_goal_or_lost_heartbeat_stops_the_backup():
    rig = on().goal().plan(own=True).run(0.2)
    rig.take()
    rig.goal("g2")
    assert "CancelBackUp" in rig.names()
    rig = on().goal().plan(own=True).run(0.2)
    rig.take()
    rig.add(rig.fsm.tick(rig.t + 2.0, rig.pose, STILL, lambda _p: False))
    assert rig.names() == ["Finish", "CancelBackUp"]


def test_results_that_arrive_while_waiting_are_not_counted():
    rig = on().goal().plan().run(1.0).plan(times=5).run(2.1)
    rig.take()
    assert rig.plan(times=1).names() == []


def test_without_planner_answers_the_usual_blocked_watch_takes_over():
    rig = on().goal().plan().run(3.1)
    assert rig.fsm.state() == RECOVERING
    assert rig.run(10.2).fsm.state() == BLOCKED
    sends = [c for _, c in rig.take() if isinstance(c, SendNavGoal)]
    assert len(sends) == 2
