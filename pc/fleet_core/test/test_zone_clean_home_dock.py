"""청소 로봇 집 칸 마커 도킹(clean_home_dock): 집 앞 자리(E-1)에서 마커를 보고 선 뒤 Dock P-1을 부른다.

스위치를 끄면(기본) 예전처럼 E-1 → P-1 후진 다리(RETREAT)로 들어간다.
도킹이 두 번 실패하면 그 바퀴는 후진 다리로 들어간다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest
from fleet_core.common.commands import CancelCmd, DockCmd, RetreatCmd
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.controller import ZoneTraffic
from test_zone_cleaning import CLEANER_NAME, World


class HomeDockWorld(World):
    def __init__(self, home_dock=True, dock_front=True):
        super().__init__()
        self.params = replace(load_params(), dock_front=dock_front, clean_home_dock=home_dock)
        self.t = ZoneTraffic(self.site, self.params, list(self.starts), lambda: self.now,
                             cleaners=(CLEANER_NAME,))

    def docks(self):
        return [o for o in self.out if isinstance(o, DockCmd) and o.robot == CLEANER_NAME]

    def retreats(self):
        return [o for o in self.out if isinstance(o, RetreatCmd) and o.robot == CLEANER_NAME]

    def dock_result(self, goal_id, success=True):
        self.t.on_dock_result(CLEANER_NAME, goal_id, success, 0.1, 0.2, 0.3)
        self.out += self.t.take_output()


def to_back(w):
    """줄 하나를 끝내고 남은 줄 없이 집으로 가는 BACK 다리를 받는다."""
    k, a, b, line = w.to_line()
    w.job.queue, w.job.waiting = [], []
    w.job.edge_lap = w.job.lap  # 가장자리는 이미 돌았다
    w.job.back_nav = False
    w.pos[CLEANER_NAME] = b
    w.finish(line.goal_id)
    w.step()
    assert w.job.leg.kind == "back"
    return w.moves()[-1]


def to_bay(w):
    back = to_back(w)
    w.pos[CLEANER_NAME] = (back.x, back.y)
    w.finish(back.goal_id)
    w.step()
    assert w.job.leg.kind == "bay_in"
    return back


def test_the_switch_is_off_by_default():
    assert load_params().clean_home_dock is False


def test_the_back_leg_ends_at_e1_facing_the_parking_marker():
    w = HomeDockWorld()
    back = to_back(w)
    assert back.target_id == "E-1"
    assert math.degrees(back.yaw) == pytest.approx(math.degrees(w.site.fronts["P-1"].yaw))
    assert math.degrees(back.yaw) == pytest.approx(-90.0), "주차 마커는 남쪽 벽"


def test_without_the_switch_the_back_leg_keeps_the_e1_heading():
    w = HomeDockWorld(home_dock=False)
    back = to_back(w)
    assert math.degrees(back.yaw) == pytest.approx(math.degrees(w.site.nodes["E-1"].yaw))


def test_the_bay_leg_calls_dock_p1_instead_of_backing_in():
    w = HomeDockWorld()
    to_bay(w)
    assert [d.dock_id for d in w.docks()] == ["P-1"]
    assert w.retreats() == []
    assert w.job.goal_id == w.docks()[-1].goal_id
    assert w.events("CLEAN_SENT")[-1].detail.startswith("bay_in")


@pytest.mark.parametrize("home_dock, dock_front", [(False, True), (True, False)])
def test_switch_off_or_no_dock_front_backs_in_as_before(home_dock, dock_front):
    w = HomeDockWorld(home_dock=home_dock, dock_front=dock_front)
    to_bay(w)
    assert w.docks() == []
    assert len(w.retreats()) == 1


def test_a_dock_at_p1_ends_the_lap_at_home():
    w = HomeDockWorld()
    to_bay(w)
    dock = w.docks()[-1]
    w.pos[CLEANER_NAME] = w.site.node_pose("P-1")
    w.dock_result(dock.goal_id)
    w.step()
    assert w.events("CLEAN_LAP_DONE"), "P-1에 들어오면 바퀴를 끝낸다"


def test_a_failed_dock_goes_back_to_e1_and_docks_again_then_backs_in():
    w = HomeDockWorld()
    to_bay(w)
    for tries in (1, 2):
        dock = w.docks()[-1]
        w.dock_result(dock.goal_id, success=False)
        assert len(w.events("CLEAN_HOME_DOCK_FAILED")) == tries
        assert w.job.stage == "back", "앞 자리로 다시 가서 마커를 본다"
        w.now += w.params.clean_retry_s
        w.step()
        back = w.moves()[-1]
        assert back.target_id == "E-1"
        w.pos[CLEANER_NAME] = (back.x, back.y)
        w.finish(back.goal_id)
        w.step()
        if tries == 1:
            assert math.degrees(back.yaw) == pytest.approx(-90.0)
            assert len(w.docks()) == 2, "한 번 실패하면 Dock을 한 번 더 부른다"
    # 두 번 실패하면 이 바퀴는 후진 다리로 들어간다
    assert len(w.docks()) == 2
    assert len(w.retreats()) == 1
    assert w.events("CLEAN_HOME_DOCK_FALLBACK")


def test_a_dock_that_ends_in_another_bay_counts_as_a_failure():
    w = HomeDockWorld()
    to_bay(w)
    dock = w.docks()[-1]
    w.pos[CLEANER_NAME] = w.site.node_pose("P-2")  # 다른 칸 마커로 들어갔다
    w.dock_result(dock.goal_id)
    for _ in range(int(w.params.arrival_settle_s / 0.1) + 5):
        w.step()
    assert not w.events("CLEAN_LAP_DONE")
    assert w.events("CLEAN_HOME_DOCK_FAILED")
    assert w.job.stage == "back"


def test_a_lap_that_docked_home_resets_the_failure_count():
    w = HomeDockWorld()
    to_bay(w)
    w.dock_result(w.docks()[-1].goal_id, success=False)
    assert w.job.home_dock_fails == 1
    w.now += w.params.clean_retry_s
    w.step()
    back = w.moves()[-1]
    w.pos[CLEANER_NAME] = (back.x, back.y)
    w.finish(back.goal_id)
    w.step()
    w.pos[CLEANER_NAME] = w.site.node_pose("P-1")
    w.dock_result(w.docks()[-1].goal_id)
    w.step()
    assert w.events("CLEAN_LAP_DONE")
    assert w.job.home_dock_fails == 0


def test_a_dock_success_while_still_at_the_front_is_not_an_arrival():
    """E-1 ~ P-1(0.137 m)이 운반 도착 허용(0.15 m)보다 짧다: 앞 자리에 선 채의 성공은 도착이 아니다."""
    w = HomeDockWorld()
    to_bay(w)
    assert math.dist(w.site.node_pose("E-1"), w.site.node_pose("P-1")) < w.params.arrival_tolerance_m
    w.dock_result(w.docks()[-1].goal_id)
    for _ in range(int(w.params.arrival_settle_s / 0.1) + 5):
        w.step()
    assert not w.events("CLEAN_LAP_DONE")
    assert w.events("CLEAN_HOME_DOCK_FAILED")


def test_a_slow_cleaner_dock_waits_the_dock_stall_time_not_the_move_stall_time():
    """찾기 · 180° 돌기처럼 자리가 그대로인 단계도 도킹이다: 운반 도킹과 같은 dock_stall_s를 쓴다."""
    w = HomeDockWorld()
    to_bay(w)
    dock = w.docks()[-1]
    for _ in range(int((w.params.stall_s + 3) / 0.1)):
        w.step()
    assert not w.events("GOAL_STALLED")
    assert w.job.goal_id == dock.goal_id


def test_a_cleaner_dock_with_no_movement_past_the_dock_stall_time_is_stalled():
    w = HomeDockWorld()
    to_bay(w)
    for _ in range(int((w.params.dock_stall_s + 3) / 0.1)):
        w.step()
    assert w.events("GOAL_STALLED")


def test_a_rejected_home_dock_counts_as_a_dock_failure():
    w = HomeDockWorld()
    to_bay(w)
    w.t.on_goal_rejected(CLEANER_NAME, w.docks()[-1].goal_id)
    w.out += w.t.take_output()
    assert w.events("CLEAN_HOME_DOCK_FAILED")
    assert w.job.stage == "back"


def test_a_lost_home_dock_is_cancelled_before_going_back():
    """결과를 잃은 도킹은 도킹 노드에서 아직 돌 수 있다: 거두고 나서 앞 자리로 돌아간다."""
    w = HomeDockWorld()
    to_bay(w)
    dock = w.docks()[-1]
    w.t.on_goal_lost(CLEANER_NAME, dock.goal_id)
    w.out += w.t.take_output()
    cancels = [o for o in w.out if isinstance(o, CancelCmd) and o.robot == CLEANER_NAME]
    assert [c.goal_id for c in cancels] == [dock.goal_id]
    assert w.events("CLEAN_HOME_DOCK_FAILED")
    assert w.job.stage == "back"


def test_route_legs_marks_the_turn_only_when_the_goal_is_sent(monkeypatch):
    """경로 다리: 입구 둘레에서 마커 쪽을 보지 않은 채 바로 서기 goal을 쥐지 못하면(기다림) 표시를 남기지 않아,
    다음 단계에서 Dock으로 건너뛰지 않고 다시 바로 서기를 시도한다(Codex 12-14)."""
    w = HomeDockWorld()
    w.params = replace(w.params, clean_route_legs=True)
    w.t = ZoneTraffic(w.site, w.params, list(w.starts), lambda: w.now, cleaners=(CLEANER_NAME,))
    w.step()
    m, job = w.t._robots[CLEANER_NAME], w.job
    front = w.site.fronts[w.t._clean_plan.home]
    x, y = w.site.node_pose(front.node)
    m.x, m.y, m.yaw = x + 0.08, y, front.yaw + math.pi  # 둘레 안이지만 5 cm 밖, 반대쪽을 봄
    monkeypatch.setattr(type(w.t), "_take", lambda self, m, route: ("WAIT", route.goal))
    monkeypatch.setattr(type(w.t), "_note_wait", lambda self, m, want: None)
    assert w.t._clean_route(m, job) is False
    assert job.home_turned is False


def _turning():
    """경로 다리: 집으로 오다(BACK) 입구 둘레(5 cm 밖)에서 마커 반대쪽을 보고 선 청소 로봇."""
    w = HomeDockWorld()
    w.params = replace(w.params, clean_route_legs=True)
    w.t = ZoneTraffic(w.site, w.params, list(w.starts), lambda: w.now, cleaners=(CLEANER_NAME,))
    w.step()
    m, job = w.t._robots[CLEANER_NAME], w.job
    front = w.site.fronts[w.t._clean_plan.home]
    x, y = w.site.node_pose(front.node)
    m.x, m.y, m.yaw = x + 0.08, y, front.yaw + math.pi
    job.stage = "back"
    return w, m, job


def _turn_result(w, m, success):
    goal = m.goal.id
    w.t.on_move_result(CLEANER_NAME, goal, success, "" if success else "NAV_ABORTED")
    w.out += w.t.take_output()
    if m.goal is not None and m.goal.id == goal:
        w.t._clear_goal(m)  # 운반 쪽 재시도 대신 다음 단계를 바로 본다


def test_route_legs_turns_again_when_the_turn_goal_fails():
    """바로 서기 goal이 실패하면 바로 섰다고 보지 않는다: 다음 단계에서 Dock 대신 다시 바로 선다(Codex 12-15).
    P-1 · P-2 · P-3 마커가 모두 ID 2라 틀어진 채 Dock을 부르면 옆 칸 마커를 볼 수 있다."""
    w, m, job = _turning()
    assert w.t._clean_route(m, job) is True
    _turn_result(w, m, False)
    assert job.home_turned is False
    assert w.t._clean_route(m, job) is True  # 다시 바로 서기 goal
    assert not w.docks()


def test_route_legs_docks_after_a_turn_goal_that_succeeded():
    """바로 서기 goal이 성공하면(여전히 조금 틀어져도) 한 번만 보내고 Dock으로 넘어간다."""
    w, m, job = _turning()
    assert w.t._clean_route(m, job) is True
    _turn_result(w, m, True)
    assert job.home_turned is True
    assert w.t._home_turn(m, job) is False
    # 다음 단계는 집 칸 들어가기: 입구 다리를 마치고, 다음 tick에 Dock을 부른다
    assert w.t._clean_route(m, job) is False
    assert job.stage == "bay_in"
    w.out += w.t.tick()
    assert w.docks()


def test_route_legs_ignores_a_late_result_of_a_withdrawn_turn_goal():
    """비키기 등으로 거둔 바로 서기 goal의 늦은 성공 결과는 바로 섰다고 보지 않는다(Codex 12-15)."""
    w, m, job = _turning()
    assert w.t._clean_route(m, job) is True
    old = m.goal.id
    w.t._clear_goal(m)  # 다른 goal로 바뀌거나 거둬졌다
    w.t.on_move_result(CLEANER_NAME, old, True, "")
    w.out += w.t.take_output()
    assert job.home_turned is False and job.home_turn_goal is None
    assert w.t._home_turn(m, job) is True  # 다시 바로 서야 한다


def test_route_legs_counts_two_failed_turns_as_a_home_dock_failure():
    """바로 서기가 두 번 다 실패하면 틀어진 채 Dock을 부르지 않고 집 칸 도킹 실패로 센다."""
    w, m, job = _turning()
    for _ in range(2):
        assert w.t._clean_route(m, job) is True
        _turn_result(w, m, False)
    assert w.t._clean_route(m, job) is False
    w.out += w.t.take_output()
    assert w.events("CLEAN_HOME_DOCK_FAILED") and not w.docks()
    assert job.home_dock_fails == 1
