"""clean_nav2_avoid: 돌아가는 다리를 금지 구역 띠로 거절하지 않고, 줄 시작까지 가는 길이 물체를 지나면 Nav2 goal로 간다.

장면은 12-14 8단계 실물 판: 북쪽 진열대 바로 아래 (1.10, 0.605) 물체. 로봇은 움직이지 않고 자리를 시험이 정한다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest

from fleet_core.common.commands import EventOut
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.clean_avoid import NAV2_ROUNDS
from fleet_core.traffic.zone.cleaning import DETOUR, LINE, _path_gap
from test_zone_clean_avoid import _box, _codes, _feed
from test_zone_cleaning import CLEANER_NAME, World

SHELF_BOX = _box((1.10, 0.605))
LINE_5, LINE_6 = 5, 6  # (0.663, 0.638)-(1.163, 0.638), (1.163, 0.638)-(1.663, 0.638)


def _world(on=True, starts=None, **over):
    return World(starts, params=replace(load_params(), clean_avoid=True, clean_nav2_avoid=on, **over))


def _stop_on_line_5(w):
    k, a, b, _ = w.to_line(LINE_5)
    w.job.queue = [LINE_6, 7, 8]
    w.pos[CLEANER_NAME] = w.at(a, b, 0.24)
    _feed(w, [SHELF_BOX])
    w.step()
    assert "CLEAN_AVOID_STOP" in _codes(w)
    return k, a, b


def _details(w, code):
    return [o.detail for o in w.out if isinstance(o, EventOut) and o.code == code]


# ---- 스위치 ----
def test_off_by_default_and_needs_clean_avoid():
    assert load_params().clean_nav2_avoid is False
    with pytest.raises(ValueError, match="clean_avoid"):
        replace(load_params(), clean_avoid=False, clean_nav2_avoid=True)


# ---- 1. 줄 위 물체: 금지 구역 옆이어도 너머 빈 점까지 Nav2 goal ----
def test_the_go_around_beside_a_shelf_is_refused_when_off_and_sent_when_on():
    off, on = _world(on=False), _world()
    for w in (off, on):
        k, a, b, _ = w.to_line(LINE_6)
        w.pos[CLEANER_NAME] = w.at(a, b, 0.05)
        _feed(w, [_box((1.40, 0.605))])
        w.step()
        assert "CLEAN_AVOID_STOP" in _codes(w)
    assert any("touches the keepout" in d for d in _details(off, "CLEAN_AVOID_GAP"))
    assert not off.moves("nav_goal")
    nav, d = on.moves("nav_goal")[-1], on.job.detour
    assert nav.target_id == f"clean_detour_{LINE_6}" and nav.x > 1.44 and not nav.path
    assert d.line == LINE_6 and d.s_back > d.s0


# ---- 2. 줄 사이 이동 ----
def test_off_does_not_send_the_next_line_through_the_object_either():
    w = _world(on=False)
    _stop_on_line_5(w)
    assert not w.moves("nav_goal")
    assert not any(q.target_id == f"clean_line_{LINE_6}" for q in w.moves("follow_path"))


def test_on_goes_to_the_next_line_by_a_nav2_goal():
    w = _world()
    _stop_on_line_5(w)
    # 줄 5는 물체 바로 뒤에서 끝나 빈 점이 없다: 건너뛰고, 물체 너머에서 시작하는 줄 6으로 Nav2 goal을 보낸다
    assert any("no free spot beyond" in d for d in _details(w, "CLEAN_AVOID_GAP"))
    nav = w.moves("nav_goal")[-1]
    assert nav.target_id == f"clean_detour_{LINE_6}" and not nav.path
    assert w.job.leg.kind == DETOUR and w.job.detour.line == LINE_6


def _at_line_6_start(w):
    _stop_on_line_5(w)
    nav = w.moves("nav_goal")[-1]
    w.pos[CLEANER_NAME] = (nav.x, nav.y)
    _feed(w, [SHELF_BOX])
    w.step()
    w.finish(nav.goal_id)
    _feed(w, [SHELF_BOX])
    w.step()
    return nav


def test_the_line_goes_on_by_follow_path_after_the_nav2_goal():
    w = _world()
    nav = _at_line_6_start(w)
    again = w.moves("follow_path")[-1]
    assert again.target_id == f"clean_line_{LINE_6}" and w.job.leg.kind == LINE
    assert math.dist(again.path[0][:2], (nav.x, nav.y)) < 0.05


def test_a_transit_clear_of_the_object_stays_a_line_leg():
    w = _world()
    k, a, b, _ = w.to_line(LINE_5)
    w.pos[CLEANER_NAME] = w.at(a, b, 0.0)
    _feed(w, [_box((1.60, 0.20))])
    w.step()
    assert not w.moves("nav_goal") and w.job.leg.kind == LINE


def test_a_failed_nav2_goal_skips_only_that_line():
    w = _world()
    _stop_on_line_5(w)
    nav = w.moves("nav_goal")[-1]
    _feed(w, [SHELF_BOX])
    w.finish(nav.goal_id, success=False, reason="NAV_ABORTED")
    assert LINE_6 not in w.job.queue and w.job.detour is None
    assert any(g[0] == LINE_6 for g in w.job.avoid_gaps)
    assert w.job.queue


def test_a_failed_nav2_goal_of_a_retry_line_ends_with_clean_skipped():
    w = _world()
    _stop_on_line_5(w)
    job = w.job
    w.t._cancel_goal(w.t._robots[CLEANER_NAME])
    job.goal_id = job.leg = job.detour = None
    job.queue, job.waiting = [], []
    job.avoid_gaps = [(LINE_6, *w.t._clean_plan.lines[LINE_6])]
    w.state[CLEANER_NAME] = "IDLE"
    _feed(w, [SHELF_BOX])
    w.step()
    nav = w.moves("nav_goal")[-1]
    assert job.leg.kind == DETOUR and job.leg.line in job.avoid_retry
    w.finish(nav.goal_id, success=False, reason="NAV_ABORTED")
    assert any(d.startswith(f"line {LINE_6} ") for d in _details(w, "CLEAN_SKIPPED"))
    assert not job.avoid_gaps


def test_the_rounds_on_one_line_are_bounded():
    w = _world()
    k, a, b, _ = w.to_line(8)
    w.job.avoid_rounds[8] = NAV2_ROUNDS
    w.pos[CLEANER_NAME] = w.at(a, b, 0.05)
    _feed(w, [_box((0.90, 0.60))])
    w.step()
    assert any("blocked again" in d for d in _details(w, "CLEAN_AVOID_GAP"))
    assert w.job.leg is None or w.job.leg.line != 8


# ---- 겹침 검사는 그대로 ----
def test_a_node_held_by_a_transport_still_refuses_the_nav2_goal():
    w = _world(starts={CLEANER_NAME: "P-1", "pode1": "P-3"})
    k, a, b, _ = w.to_line(LINE_5)
    w.pos[CLEANER_NAME] = w.at(a, b, 0.24)
    grants = w.t.grants
    grants.release_node(CLEANER_NAME, "M_E")
    assert grants.take("pode1", [], ["M_E"])
    _feed(w, [SHELF_BOX])
    w.step()
    # 줄 6의 시작 쪽 길은 M_E에 닿지 않지만, 줄 7(M_E 옆에서 시작)은 기다린다
    w.job.queue = [7]
    w.t._cancel_goal(w.t._robots[CLEANER_NAME])
    w.job.goal_id = w.job.leg = w.job.detour = None
    n = len(w.moves())
    _feed(w, [SHELF_BOX])
    w.step()
    assert len(w.moves()) == n
    assert any("M_E is held by pode1" in d for d in _details(w, "CLEAN_LINE_WAIT"))


def test_the_nav2_goal_holds_the_nodes_on_the_way_around():
    w = _world()
    _stop_on_line_5(w)
    leg = w.job.leg
    held = {n for n in w.site.nodes if w.t.grants.node_holder(n) == CLEANER_NAME}
    assert set(leg.nodes) <= held
    assert leg.points[-1] == pytest.approx((w.moves("nav_goal")[-1].x, w.moves("nav_goal")[-1].y))


# ---- Codex 검토(12-16)로 찾은 결함 ----
def _retry_with_a_blocked_start(w):
    """바퀴 끝 다시 시도 줄: 시작이 물체에 막혀 그 너머로 Nav2 goal을 보낸 상태."""
    _stop_on_line_5(w)
    job = w.job
    w.t._cancel_goal(w.t._robots[CLEANER_NAME])
    job.goal_id = job.leg = job.detour = None
    job.queue, job.waiting = [], []
    job.avoid_gaps = [(LINE_6, *w.t._clean_plan.lines[LINE_6])]
    w.state[CLEANER_NAME] = "IDLE"
    _feed(w, [SHELF_BOX])
    w.step()
    assert job.detour is not None and job.detour.s_back > 0.0
    return w.moves("nav_goal")[-1]


def test_the_part_skipped_on_a_retry_line_is_reported_as_skipped():
    w = _world()
    nav = _retry_with_a_blocked_start(w)
    for spot in ((1.00, 0.46), (1.14, 0.40), (1.28, 0.49), (nav.x, nav.y)):  # 물체 아래로 돌아간다
        w.pos[CLEANER_NAME] = spot
        _feed(w, [SHELF_BOX])
        w.step()
    w.finish(nav.goal_id)
    assert any(d.startswith(f"line {LINE_6} ") for d in _details(w, "CLEAN_SKIPPED"))
    assert not w.job.avoid_gaps


def test_the_transit_waits_when_the_line_itself_is_held():
    w = _world(starts={CLEANER_NAME: "P-1", "pode1": "P-3"})
    k, a, b, _ = w.to_line(LINE_5)
    w.job.queue = [LINE_6]
    w.pos[CLEANER_NAME] = w.at(a, b, 0.24)
    w.t.grants.release_node(CLEANER_NAME, "M_E")
    assert w.t.grants.take("pode1", [], ["M_E"])  # 줄 6의 동쪽 끝
    _feed(w, [SHELF_BOX])
    w.step()
    assert not w.moves("nav_goal")
    assert any("M_E is held by pode1" in d for d in _details(w, "CLEAN_LINE_WAIT"))


def test_the_transit_holds_the_nodes_of_the_line_too():
    w = _world()
    _stop_on_line_5(w)
    assert w.job.leg.kind == DETOUR and w.t.grants.node_holder("M_E") == CLEANER_NAME


# ---- 돌아가는 길은 주차한 운반 로봇을 장애물로 본다 ----
def _beside_p3(here):
    """pode1이 P-3에 주차하고, 물체가 (0.90, 0.20)에 있고, 청소 로봇이 here에 선 장면."""
    w = _world(starts={CLEANER_NAME: "P-1", "pode1": "P-3"})
    w.step()
    m, other = w.t._robots[CLEANER_NAME], w.t._robots["pode1"]
    m.x, m.y = here
    _feed(w, [_box((0.90, 0.20))])
    return w, m, other, w.t._avoid_maps[CLEANER_NAME]


def test_idle_parked_is_parked_on_its_spot_without_work():
    w, m, other, _ = _beside_p3((0.838, 0.138))
    assert w.t._idle_parked(other) and not w.t._idle_parked(m)
    for name, value in (("called", True), ("dispatch", object()), ("goal", object()), ("route", object())):
        old = getattr(other, name)
        setattr(other, name, value)
        assert not w.t._idle_parked(other), name
        setattr(other, name, old)
    other.x += 0.5  # 주차 칸 위가 아니다
    assert not w.t._idle_parked(other)


def test_the_way_keeps_the_conflict_distance_from_a_parked_robot_only():
    w, m, other, lmap = _beside_p3((0.838, 0.138))
    to, reach = (0.138, 0.312), w.params.clean_conflict_reach_m
    assert _path_gap((other.x, other.y), w.t._avoid_way(m, lmap, to)) > reach
    other.called = True  # 곧 움직일 로봇은 전처럼 길에서 뺀다
    assert _path_gap((other.x, other.y), w.t._avoid_way(m, lmap, to)) <= reach


def test_without_a_way_around_the_parked_robot_the_old_way_is_kept():
    w, m, other, lmap = _beside_p3((1.288, 0.138))
    to = (0.688, 0.138)  # 줄 12의 서쪽 끝: 그 자리가 P-3에서 0.06 m다
    way = w.t._avoid_way(m, lmap, to)
    assert _path_gap((other.x, other.y), way) <= w.params.clean_conflict_reach_m
    other.called = True
    assert way == w.t._avoid_way(m, lmap, to)


def test_the_nodes_the_parked_robot_holds_are_kept_away_from_too():
    w, _, other, _ = _beside_p3((0.838, 0.138))
    assert w.t.grants.take("pode1", [], ["E-3"])
    away, p = dict(w.t._avoid_parked(other)), w.params
    assert away[(other.x, other.y)] > p.clean_conflict_reach_m
    assert away[w.site.node_pose("E-3")] > p.clean_reach_m
