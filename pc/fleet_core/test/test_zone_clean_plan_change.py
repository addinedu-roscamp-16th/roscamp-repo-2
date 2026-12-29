"""비키는 중에 운반 로봇의 보고 경로가 다른 통로로 바뀌는 만남(H4 켬, 2026-12-02 Gazebo 2 · 12판).

pode1의 Q2 다리는 남쪽 통로(S)와 가운데 통로(M) 두 길이 있다. 청소 로봇이 S에서 비키는 자리(진열대 틈 북쪽 입구)는
M의 띠 안이고, M에서 비키는 자리(틈 남쪽)는 S의 띠 안이다. 경로가 바뀌면 이미 보낸 비키기 다리를 다시 봐야 한다.
"""
from __future__ import annotations

from fleet_core.common.commands import CancelCmd
from fleet_core.traffic.zone.cleaning import YIELD, _path_gap
from test_zone_clean_plan import ORDER_ID, SEQ, _aisle_meeting, _reach, _robots
from test_zone_cleaning import CLEANER_NAME

PODE1_START = (0.416, 0.225)
SOUTH = [(0.40, 0.21), (0.55, 0.17), (1.55, 0.17), (1.66, 0.15)]
MIDDLE = [(0.40, 0.21), (0.60, 0.53), (0.72, 0.575), (1.60, 0.58), (1.645, 0.55), (1.66, 0.15)]
GAP_NORTH_Y = 0.40


def _meeting(cleaner_at, plan=None, **changed):
    w = _aisle_meeting(**changed)
    w.pos["pode1"], w.pos[CLEANER_NAME] = PODE1_START, cleaner_at
    w.report("pode1")
    w.report(CLEANER_NAME)
    if plan is not None:
        w.t.on_move_plan("pode1", ORDER_ID, SEQ, plan)
    return w


def _on_the_way_out(w):
    """청소 로봇이 pode1의 지금 띠에서 비키는 다리를 받아 가는 중이다(Gazebo의 첫 비키기: 붙어 서지 않고 틈 북쪽 입구로)."""
    t, job = w.t, w.job
    c, pode1 = _robots(w)
    leg = t._clean_yield_leg(c, pode1)
    assert leg is not None and not t._clean_take(c, leg)
    t._clean_send(c, job, leg)
    job.yield_for, job.yield_since, job.away_from = "pode1", w.now, "pode1"
    w.state[CLEANER_NAME] = "MOVING"
    w.out += t.take_output()
    return leg, job.goal_id


def _cancels(w, goal_id):
    return [o for o in w.out if isinstance(o, CancelCmd) and o.robot == CLEANER_NAME
            and o.goal_id == goal_id]


def _yield_ends_in(w, plan):
    """보낸 비키기 다리 가운데 끝 자리가 그 경로의 띠 안인 것."""
    reach = w.t._band_reach()
    return [(o.x, o.y) for o in w.moves() if o.target_id == "clean_yield"
            and _path_gap((o.x, o.y), plan) <= reach]


def test_a_yield_leg_whose_end_is_in_the_new_way_is_given_up():
    # 2 · 12판: S에서 비키러 틈 북쪽 입구로 가는 중에 pode1의 경로가 M으로 바뀐다. 그 입구는 M의 띠 안이다
    w = _meeting((1.30, 0.20), SOUTH)
    leg, goal_id = _on_the_way_out(w)
    end = leg.points[-1]
    assert end[1] > GAP_NORTH_Y and _path_gap(end, SOUTH) > _reach(w) - 1e-9
    assert _path_gap(end, MIDDLE) < w.t._band_reach()
    w.step()
    assert not _cancels(w, goal_id)  # 경로가 그대로면 끝까지 간다
    w.pos[CLEANER_NAME] = (1.16, 0.29)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, MIDDLE)
    w.step()
    assert _cancels(w, goal_id)
    # 지금 자리는 M의 띠 밖이다: 새 다리 없이 그 자리에 선다
    c, pode1 = _robots(w)
    assert w.t._clear_of(c, pode1) and w.job.goal_id is None
    for _ in range(20):
        w.step()
    assert not w.events("CLEAN_HOME")
    assert not _yield_ends_in(w, MIDDLE)[1:]  # 처음 보낸 다리 말고는 M의 띠 안으로 보내지 않는다


def test_the_first_plan_of_a_leg_also_gives_up_a_yield_leg_into_it():
    # 4 · 8 · 10판: 비키기는 경로를 받기 전(곧은 띠)에 정해졌고, 첫 경로가 M이다
    w = _meeting((1.30, 0.20))
    leg, goal_id = _on_the_way_out(w)
    assert _path_gap(leg.points[-1], MIDDLE) < w.t._band_reach()
    w.step()
    assert not _cancels(w, goal_id)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, MIDDLE)
    w.step()
    assert _cancels(w, goal_id) and not w.events("CLEAN_HOME")


def test_a_yield_leg_whose_end_stays_out_of_the_new_way_goes_on():
    w = _meeting((1.30, 0.20), SOUTH)
    leg, goal_id = _on_the_way_out(w)
    # 같은 통로 안에서 조금 달라진 경로: 끝 자리는 여전히 띠 밖이다
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, [(0.40, 0.21), (0.55, 0.19), (1.55, 0.19), (1.66, 0.15)])
    for _ in range(5):
        w.step()
    assert not _cancels(w, goal_id) and w.job.goal_id == goal_id and w.job.leg.kind == YIELD


def test_without_the_real_path_a_yield_leg_is_not_looked_at_again():
    # H4 끔: 동작이 바뀌지 않는다(보고받은 경로를 쓰지 않으니 띠도 그대로다)
    w = _meeting((1.30, 0.20), from_plan=False)
    leg, goal_id = _on_the_way_out(w)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, MIDDLE)
    for _ in range(5):
        w.step()
    assert not _cancels(w, goal_id) and w.job.goal_id == goal_id


def _stands_in_the_middle_way(**changed):
    """틈 북쪽 입구에 선 청소 로봇이 M으로 오는 pode1에게 비키라는 다리를 받는다(12판 +4.7 s)."""
    w = _meeting((1.137, 0.463), MIDDLE, **changed)
    w.step()
    assert w.events("CLEAN_YIELD") and w.job.leg.kind == YIELD
    move = w.moves()[-1]
    return w, move


def _met_again_on_the_south_way(**changed):
    w, move = _stands_in_the_middle_way(**changed)
    first = (move.x, move.y)
    assert _path_gap(first, MIDDLE) > _reach(w) - 1e-9 and _path_gap(first, SOUTH) < w.t._band_reach()
    # 비킨 자리에 닿았을 때는 처음 만난 지 clean_yield_wait_s가 지났고, 그 사이 pode1의 경로가 S로 바뀌었다
    w.now += w.params.clean_yield_wait_s
    w.pos[CLEANER_NAME] = first
    w.state[CLEANER_NAME] = "IDLE"
    w.finish(move.goal_id)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, SOUTH)
    w.step()
    return w, move


def test_meeting_again_on_a_changed_way_yields_again_instead_of_going_home():
    w, move = _met_again_on_the_south_way()
    assert not w.events("CLEAN_HOME") and not w.job.homing
    again = w.moves()[-1]
    # 좁은 통로라 지금 규칙대로 한쪽 면에 붙어 선다(붙어 서기도 비키기다)
    assert again.goal_id != move.goal_id and w.job.leg.kind == YIELD
    assert "way changed" in w.events("CLEAN_YIELD")[-1].detail
    # 시계를 새로 쟀다: 곧바로 집으로 가지 않는다
    assert w.job.yield_since == w.now


def test_the_new_yield_point_is_out_of_the_changed_way():
    # 붙어 서기를 끄면 새 띠 바깥의 비킬 점으로 간다
    w, move = _met_again_on_the_south_way(clean_tuck_rows=0)
    assert not w.events("CLEAN_HOME")
    again = w.moves()[-1]
    assert again.goal_id != move.goal_id and again.target_id == "clean_yield"
    assert _path_gap((again.x, again.y), SOUTH) > _reach(w) - 1e-9


def test_still_in_the_same_way_after_the_wait_goes_home_as_before():
    # 경로가 그대로인데 띠에서 못 나왔으면(비키는 goal이 실패해 여전히 같은 띠 안) 지금처럼 집으로 간다
    w, move = _stands_in_the_middle_way()
    w.now += w.params.clean_yield_wait_s - 1.5
    w.state[CLEANER_NAME] = "IDLE"
    w.finish(move.goal_id, success=False, reason="ABORTED")
    for _ in range(round((w.params.move_retry_wait_s + 0.5) / 0.1)):
        w.step()
    home = w.events("CLEAN_HOME")
    assert home and "still meets it" in home[0].detail and w.job.homing


def test_without_the_real_path_meeting_again_after_the_wait_goes_home_as_before():
    w = _meeting((1.137, 0.463), from_plan=False)
    w.pos["pode1"] = (0.60, 0.53)
    w.pos[CLEANER_NAME] = (1.30, 0.20)
    w.step()
    assert w.events("CLEAN_YIELD")
    job = w.job
    assert job.yield_since is not None
    if job.goal_id is not None:
        w.finish(job.goal_id, success=False, reason="ABORTED")
    w.now += w.params.clean_yield_wait_s
    w.state[CLEANER_NAME] = "IDLE"
    w.step()
    assert w.events("CLEAN_HOME") and w.job.homing


def test_giving_up_inside_the_new_way_sends_a_new_yield_leg_at_once():
    # 거둔 자리가 새 띠 안이면 같은 tick에 새 띠 밖으로 다시 비킨다
    w = _meeting((1.30, 0.20), SOUTH, clean_tuck_rows=0)
    leg, goal_id = _on_the_way_out(w)
    w.pos[CLEANER_NAME] = (1.137, 0.42)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, MIDDLE)
    c, pode1 = _robots(w)
    w.step()
    assert not w.t._clear_of(c, pode1)
    assert _cancels(w, goal_id) and not w.events("CLEAN_HOME")
    again = w.moves()[-1]
    assert again.goal_id != goal_id and w.job.goal_id == again.goal_id
    assert _path_gap(w.job.leg.points[-1], MIDDLE) > _reach(w) - 1e-9


def test_a_yield_leg_on_the_way_home_is_given_up_too():
    from fleet_core.traffic.zone.cleaning import BACK
    w = _meeting((1.30, 0.20), SOUTH)
    t, job = w.t, w.job
    c, pode1 = _robots(w)
    job.homing, job.stage = True, BACK
    assert t._clean_yield_home_now(c, job, pode1, "waits on pode1's way to W")
    w.out += t.take_output()
    goal_id, end = job.goal_id, job.leg.points[-1]
    assert _path_gap(end, MIDDLE) < t._band_reach()
    w.state[CLEANER_NAME] = "MOVING"
    w.step()
    assert not _cancels(w, goal_id)
    w.pos[CLEANER_NAME] = (1.16, 0.29)
    t.on_move_plan("pode1", ORDER_ID, SEQ, MIDDLE)
    w.step()
    assert _cancels(w, goal_id) and job.homing


def test_tucked_in_the_changed_way_the_clock_starts_again_only_once():
    w, move = _met_again_on_the_south_way()
    t, job = w.t, w.job
    tuck = w.moves()[-1]
    assert tuck.target_id == "clean_tuck"
    w.pos[CLEANER_NAME] = (tuck.x, tuck.y)
    w.finish(tuck.goal_id)
    w.step()
    c, pode1 = _robots(w)
    assert t._tucked(c, job) and not w.events("CLEAN_HOME")
    # 마지막으로 정한 띠가 M이었던 것처럼: 붙어 선 자리는 M의 띠 밖이고 지금 띠(S) 안이다
    job.yield_way = ("pode1", tuple(MIDDLE))
    w.now = job.yield_since + w.params.clean_tuck_wait_s
    w.step()
    assert not w.events("CLEAN_HOME") and job.yield_since == w.now
    # 그 뒤로 같은 띠에서 다시 clean_tuck_wait_s를 기다리면 집으로 간다
    w.now += w.params.clean_tuck_wait_s
    w.step()
    home = w.events("CLEAN_HOME")
    assert home and "still meets it" in home[0].detail
