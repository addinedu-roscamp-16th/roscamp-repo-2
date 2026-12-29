"""청소 비키기 띠를 운반 로봇이 보고한 실제 Nav2 경로로 그리기(H4).

가운데 통로 만남(2026-12-02 Gazebo): pode1이 E-2 -> E-3 -> Q2 nav_goal 조각을 받고 실제로는 가운데 통로로 달린다.
관제의 띠는 지금 자리 -> E-3 -> Q2 곧은 선이라, 남쪽 진열대 틈 입구에 선 청소 로봇을 통로 안으로 보낸다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.cleaning import LINES, _path_gap
from fleet_core.traffic.zone.robots import ORDER, Dispatch, Goal, MoveOrder
from fleet_core.traffic.zone.routes import Route
from test_zone_cleaning import CLEANER_NAME, World

PODE1_AT = (0.958, 0.575)
CLEANER_AT = (1.134, 0.444)
# pode1이 실제로 따라가는 길: 가운데 통로를 동쪽으로, M_E 앞에서 남쪽으로 Q2
AISLE_PLAN = [(0.90, 0.578), (1.60, 0.58), (1.645, 0.55), (1.66, 0.15)]
ORDER_ID, SEQ = "pode1-900", 2


def _aisle_meeting(from_plan=True, **changed):
    params = replace(load_params(), clean_band_from_plan=from_plan, **changed)
    w = World({"pode1": "P-3", CLEANER_NAME: "P-1"}, params)
    t, job, site = w.t, w.job, w.site
    job.segs = list(t._clean_plan.lines)
    w.pos[CLEANER_NAME], w.pos["pode1"] = CLEANER_AT, PODE1_AT
    w.report("pode1")
    w.report(CLEANER_NAME)
    job.lap, job.stage, job.queue, job.waiting = 1, LINES, [3], []
    t._robots[CLEANER_NAME].phase = "CLEANING"
    m = t._robots["pode1"]
    m.route = Route("W", [site.edge("E-2", "E-3"), site.edge("E-3", "Q2"), site.edge("Q2", "Q1"),
                          site.edge("Q1", "W")], granted=2, sent=2)
    m.move_order = MoveOrder(ORDER_ID, [(SEQ, 0, 2), (SEQ + 1, 2, 3), (SEQ + 2, 3, 4)], given=1,
                             done_seq=SEQ - 1)
    m.goal = Goal("move", 900, 2, "Q2", ORDER)
    assert t.grants.force("pode1", [], ["Q2"])
    m.phase, m.dest = "TO_WORK", t._work
    m.dispatch = Dispatch(77, t._work)
    return w


def _robots(w):
    return w.t._robots[CLEANER_NAME], w.t._robots["pode1"]


def _reach(w) -> float:
    return w.t._band_reach() + w.params.clean_yield_margin_m


def test_without_the_real_path_the_cleaner_is_sent_into_the_aisle_ahead_of_the_transport():
    # 고치기 전 동작의 재현: 곧은 띠에서 벗어난 가장 가까운 자리가 pode1이 실제로 지나갈 통로 안이다
    w = _aisle_meeting()
    c, pode1 = _robots(w)
    leg = w.t._clean_yield_leg(c, pode1)
    assert leg is not None
    end = leg.points[-1]
    assert end[1] > 0.5 and end[0] > PODE1_AT[0]
    assert _path_gap(end, AISLE_PLAN) < w.params.footprint_radius_m


def test_with_the_real_path_the_yield_point_is_off_that_path():
    w = _aisle_meeting()
    c, pode1 = _robots(w)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    assert not w.t._clear_of(c, pode1)  # 틈 입구는 실제 경로에서 0.13 m: 여전히 비켜야 한다
    leg = w.t._clean_yield_leg(c, pode1)
    assert leg is not None
    end = leg.points[-1]
    assert _path_gap(end, AISLE_PLAN) > _reach(w) - 1e-9
    assert end[1] < CLEANER_AT[1]  # 통로 안이 아니라 틈 안쪽(남쪽)으로
    # 가는 길도 실제 경로를 가로지르지 않고 멀어지기만 한다
    assert min(_path_gap(q, AISLE_PLAN) for q in leg.points) >= _path_gap(CLEANER_AT, AISLE_PLAN) - 1e-6


@pytest.mark.parametrize("told", [False, True])
def test_the_yield_order_the_cleaner_gets_goes_into_the_aisle_only_without_the_real_path(told):
    # 띠만이 아니라 보내기 전 겹침 검사(base)도 같은 경로를 봐야 틈 안쪽으로 가는 다리가 나간다
    w = _aisle_meeting()
    if told:
        w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    w.step()
    yields = w.events("CLEAN_YIELD")
    assert yields and "pode1" in yields[0].detail
    move = w.moves()[-1]
    assert w.job.leg.kind == "yield" and move.path
    end = (move.x, move.y)
    if told:
        assert end[1] < CLEANER_AT[1] and _path_gap(end, AISLE_PLAN) > _reach(w) - 1e-9
    else:
        assert end[1] > 0.5 and _path_gap(end, AISLE_PLAN) < w.params.footprint_radius_m


def test_the_band_follows_the_plan_from_the_point_nearest_to_the_robot_then_the_later_legs():
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    site = w.site
    straight = t._clean_band(pode1, full=True)
    assert straight == [PODE1_AT, *(site.node_pose(n)[:2] for n in ("E-3", "Q2", "Q1", "W"))]
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    band = t._clean_band(pode1, full=True)
    # 지난 점 (0.90, 0.578)은 빼고 지금 자리에서 잇는다. Q2 뒤 다리는 지금처럼 끝점으로
    assert band[0] == PODE1_AT
    assert band[1:4] == [(1.60, 0.58), (1.645, 0.55), (1.66, 0.15)]
    assert band[4:] == [site.node_pose("Q1")[:2], site.node_pose("W")[:2]]
    assert site.node_pose("E-3")[:2] not in band
    # base만 보는 띠(full 아님)도 같은 경로를 쓴다
    assert t._clean_band(pode1) == band[:4]


def test_the_base_line_follows_the_plan_too():
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    assert t._base_line(pode1)[-1] == w.site.node_pose("Q2")[:2]
    assert w.site.node_pose("E-3")[:2] in t._base_line(pode1)
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    base = t._base_line(pode1)
    assert base[:2] == AISLE_PLAN[:2]  # base는 보고받은 경로 전체다(지난 부분도)
    assert w.site.node_pose("E-3")[:2] not in base
    # 통로를 따라 동쪽으로 가는 다리는 실제 경로 옆을 지난다, 남쪽 통로를 가는 다리는 아니다
    reach = w.params.clean_conflict_reach_m
    assert t._base_near(pode1, [(1.20, 0.50), (1.40, 0.50)], reach)
    assert not t._base_near(pode1, [(0.80, 0.20), (1.00, 0.20)], reach)


def test_the_base_ahead_mode_follows_the_plan_too():
    w = _aisle_meeting(clean_base_check="ahead")
    t, (c, pode1) = w.t, _robots(w)
    reach = w.params.clean_conflict_reach_m
    aisle, south = [(1.20, 0.50), (1.40, 0.50)], [(0.80, 0.20), (1.00, 0.20)]
    assert not t._base_near(pode1, aisle, reach) and t._base_near(pode1, south, reach)
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    assert t._base_near(pode1, aisle, reach) and not t._base_near(pode1, south, reach)
    # 앞 거리(clean_conflict_ahead_m 1.0 m)는 길을 따라 잰다: (1.66, 0.25)쯤에서 끝나고 Q2(1.66, 0.15)까지는 안 본다
    far = [(1.50, 0.02), (1.80, 0.02)]
    assert not t._base_near(pode1, far, reach)
    w.t.params = replace(w.params, clean_base_check="all")
    assert t._base_near(pode1, far, reach)


def test_repeated_points_in_a_plan_are_dropped_when_it_is_stored():
    w = _aisle_meeting(clean_base_check="ahead")
    t, (c, pode1) = w.t, _robots(w)
    doubled = [p for q in AISLE_PLAN for p in (q, q)]
    t.on_move_plan("pode1", ORDER_ID, SEQ, doubled)
    assert pode1.plan.points == tuple(AISLE_PLAN)
    reach = w.params.clean_conflict_reach_m
    assert t._base_near(pode1, [(1.20, 0.50), (1.40, 0.50)], reach)
    assert not t._base_near(pode1, [(0.80, 0.20), (1.00, 0.20)], reach)
    # 같은 점만 되풀이한 길은 길이 아니다: 두지도 지우지도 않는다
    t.on_move_plan("pode1", ORDER_ID, SEQ, [AISLE_PLAN[0]] * 3)
    assert pode1.plan.points == tuple(AISLE_PLAN)


def test_a_one_point_plan_stored_by_mistake_neither_sets_nor_clears():
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN[:1])
    assert pode1.plan is not None and pode1.plan.points == tuple(AISLE_PLAN)


def test_the_switch_off_keeps_the_straight_band():
    w = _aisle_meeting(from_plan=False)
    t, (c, pode1) = w.t, _robots(w)
    before = t._clean_band(pode1, full=True)
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    assert t._clean_band(pode1, full=True) == before
    assert t._clean_yield_leg(c, pode1).points[-1][1] > 0.5


@pytest.mark.parametrize("order_id, seq", [("pode1-899", SEQ), (ORDER_ID, SEQ - 1),
                                           (ORDER_ID, SEQ + 1)])
def test_a_plan_of_another_order_or_segment_is_not_used(order_id, seq):
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    straight = t._clean_band(pode1, full=True)
    t.on_move_plan("pode1", order_id, seq, AISLE_PLAN)
    assert t._clean_band(pode1, full=True) == straight


@pytest.mark.parametrize("order_id, seq", [("pode1-899", SEQ), ("pode2-900", SEQ), (ORDER_ID, SEQ - 1),
                                           (ORDER_ID, SEQ + 1), (ORDER_ID, SEQ + 9)])
def test_a_plan_of_another_order_or_segment_does_not_replace_the_current_one(order_id, seq):
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    kept = pode1.plan
    used = t._clean_band(pode1, full=True)
    t.on_move_plan("pode1", order_id, seq, AISLE_PLAN[:3] + [(1.70, 0.10)])
    assert pode1.plan is kept
    assert t._clean_band(pode1, full=True) == used


def test_a_plan_is_not_kept_while_the_robot_has_no_such_order():
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    pode1.move_order = None
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    assert pode1.plan is None
    pode1.move_order = MoveOrder(ORDER_ID, [(SEQ, 0, 2), (SEQ + 1, 2, 3)], given=1,
                                 done_seq=SEQ - 1)
    t.on_move_plan("pode1", ORDER_ID, SEQ + 1, AISLE_PLAN)  # 아직 보내지 않은 조각
    assert pode1.plan is None


def test_a_dropped_plan_is_logged_once_per_cause():
    w = _aisle_meeting()
    t = w.t
    for _ in range(5):
        t.on_move_plan("pode1", "pode1-899", SEQ, AISLE_PLAN)
    w.step()
    assert len(w.events("MOVE_PLAN_STALE")) == 1
    t.on_move_plan("pode1", ORDER_ID, SEQ - 1, AISLE_PLAN)
    t.on_move_plan("pode1", ORDER_ID, SEQ - 1, AISLE_PLAN)
    w.step()
    assert len(w.events("MOVE_PLAN_STALE")) == 2
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)  # 맞는 경로는 받고 로그가 없다
    w.step()
    assert len(w.events("MOVE_PLAN_STALE")) == 2


def test_a_dropped_plan_is_logged_once_even_when_causes_interleave():
    w = _aisle_meeting()
    t = w.t
    for order in ("pode1-899", "pode1-898", "pode1-899"):  # A, B, A
        t.on_move_plan("pode1", order, SEQ, AISLE_PLAN)
    w.step()
    assert len(w.events("MOVE_PLAN_STALE")) == 2
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)  # 맞는 경로 사이에 끼어도
    t.on_move_plan("pode1", "pode1-899", SEQ, AISLE_PLAN)
    w.step()
    assert len(w.events("MOVE_PLAN_STALE")) == 2


def test_an_old_plan_is_not_used():
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    straight = t._clean_band(pode1, full=True)
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    w.now += w.params.clean_plan_max_age_s - 0.1
    assert t._clean_band(pode1, full=True) != straight
    w.now += 0.2
    assert t._clean_band(pode1, full=True) == straight


def test_a_plan_the_robot_has_left_is_not_used():
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    straight = t._clean_band(pode1, full=True)
    off = w.params.clean_plan_off_m
    t.on_move_plan("pode1", ORDER_ID, SEQ, [(x, y + off + 0.01) for x, y in AISLE_PLAN[:2]]
                   + AISLE_PLAN[2:])
    assert t._clean_band(pode1, full=True) == straight
    t.on_move_plan("pode1", ORDER_ID, SEQ, [(x, y + off - 0.02) for x, y in AISLE_PLAN[:2]]
                   + AISLE_PLAN[2:])
    assert t._clean_band(pode1, full=True) != straight


def test_a_plan_that_does_not_end_at_the_leg_end_is_not_used():
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    straight = t._clean_band(pode1, full=True)
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN[:2])
    assert t._clean_band(pode1, full=True) == straight


def test_an_empty_plan_clears_the_one_of_that_segment_only():
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    straight = t._clean_band(pode1, full=True)
    t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    t.on_move_plan("pode1", ORDER_ID, SEQ - 1, [])  # 앞 조각이 끝났다는 늦은 보고
    assert t._clean_band(pode1, full=True) != straight
    t.on_move_plan("pode1", ORDER_ID, SEQ, [])
    assert pode1.plan is None
    assert t._clean_band(pode1, full=True) == straight


def test_a_follow_path_leg_does_not_use_a_plan():
    w = _aisle_meeting()
    t, (c, pode1) = w.t, _robots(w)
    site = w.site
    pode1.route = Route("W", [site.edge("Q2", "Q1"), site.edge("Q1", "W")], granted=2, sent=2)
    pode1.move_order = MoveOrder(ORDER_ID, [(SEQ, 0, 1), (SEQ + 1, 1, 2)], given=2,
                                 done_seq=SEQ - 1)
    w.pos["pode1"] = site.node_pose("Q2")[:2]
    w.report("pode1")
    straight = t._clean_band(pode1, full=True)
    t.on_move_plan("pode1", ORDER_ID, SEQ, [site.node_pose("Q2")[:2], (1.75, 0.40),
                                            site.node_pose("Q1")[:2]])
    assert t._clean_band(pode1, full=True) == straight


def test_an_unknown_robot_s_plan_is_dropped():
    w = _aisle_meeting()
    w.t.on_move_plan("pode9", ORDER_ID, SEQ, AISLE_PLAN)
    assert math.isfinite(w.now)


# ---- 관제 입구(FleetManager.on_move_plan): 기록하고, 검사하고, 교통 코어에 넘긴다 ----
def _manager():
    from fleet_core.fleet_map import load_fleet_map
    from fleet_core.manager import FleetManager
    lines = []
    core = FleetManager(load_fleet_map("v7"), load_params(), ["pode1"], lambda: 0.0)
    core.record_to(lines.append)
    core.traffic._robots["pode1"].move_order = MoveOrder(ORDER_ID, [(SEQ, 0, 2)], given=1)
    return core, lines


def test_the_manager_records_a_plan_and_hands_it_to_the_traffic_core():
    import json
    core, lines = _manager()
    core.on_move_plan("pode1", ORDER_ID, SEQ, [[0.9, 0.578], [1.6, 0.58]])
    entry = next(json.loads(line) for line in lines[1:] if '"in": "on_move_plan"' in line)
    assert entry["args"] == ["pode1", ORDER_ID, SEQ, [[0.9, 0.578], [1.6, 0.58]]]
    plan = core.traffic._robots["pode1"].plan
    assert (plan.order_id, plan.seq, plan.points) == (ORDER_ID, SEQ, ((0.9, 0.578), (1.6, 0.58)))
    # 기록을 다시 넣어도 같은 입구로 들어간다(tools/replay.py가 이름으로 부른다)
    again, _ = _manager()
    getattr(again, entry["in"])(*entry["args"])
    assert again.traffic._robots["pode1"].plan.points == plan.points


@pytest.mark.parametrize("order_id, seq, points", [
    (ORDER_ID, SEQ, [(0.9, 0.578), (math.nan, 0.58)]),
    (ORDER_ID, SEQ, [(0.9, 0.578), (50.0, 0.58)]),
    (ORDER_ID, SEQ, [(0.9, 0.578), (1.6,)]),
    (ORDER_ID, SEQ, [(0.9, 0.578)]),
    (ORDER_ID, SEQ, [(0.1 + 0.001 * k, 0.5) for k in range(201)]),
    (ORDER_ID, -1, AISLE_PLAN),
    (ORDER_ID, True, AISLE_PLAN),
    (7, SEQ, AISLE_PLAN),
    (ORDER_ID, SEQ, "plan"),
])
def test_the_manager_drops_a_bad_plan_and_says_so_once(order_id, seq, points):
    from fleet_core.common.commands import EventOut
    core, _ = _manager()
    out = []
    for _ in range(2):
        core.on_move_plan("pode1", order_id, seq, points)
        out += core.tick()
    assert core.traffic._robots["pode1"].plan is None
    rejected = [o for o in out if isinstance(o, EventOut) and o.code == "INPUT_REJECTED"]
    assert len(rejected) == 1 and "move plan dropped" in rejected[0].detail


def test_the_manager_refuses_a_plan_of_an_unknown_robot():
    core, _ = _manager()
    core.on_move_plan("pode9", ORDER_ID, SEQ, AISLE_PLAN)
    assert core.traffic._robots["pode1"].plan is None
