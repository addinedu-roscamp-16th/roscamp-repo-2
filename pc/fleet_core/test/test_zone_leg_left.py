"""운반 로봇의 지금 조각 남은 거리 기록(leg_left). 결정에는 쓰지 않는다.

nav_goal 조각은 로봇이 보고한 Nav2 경로를, follow_path 조각은 edge 꺾은선을 따라 잰다.
쓸 경로가 없거나 오래됐으면 지금처럼 끝점을 잇는 직선으로 잰다.
"""
from __future__ import annotations

import math

import pytest
from fleet_core.fleet_map import FOLLOW_PATH, NAV_GOAL
from fleet_core.traffic.zone.routes import along, eta_speed, left_s
from test_zone_cleaning import CLEANER_NAME
from test_zone_clean_plan import AISLE_PLAN, ORDER_ID, PODE1_AT, SEQ, _aisle_meeting


def _length(points) -> float:
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def _leg(w, name="pode1"):
    found = [leg for leg in w.t.leg_left() if leg.robot == name]
    assert len(found) <= 1
    return found[0] if found else None


@pytest.mark.parametrize("flag", [False, True])
def test_a_usable_reported_path_gives_the_path_distance_whatever_the_band_flag(flag):
    w = _aisle_meeting(from_plan=flag)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    leg = _leg(w)
    m = w.t._robots["pode1"]
    assert (leg.order_id, leg.seq, leg.mode, leg.source) == (ORDER_ID, SEQ, NAV_GOAL, "path")
    assert leg.path_m == pytest.approx(_length([PODE1_AT, *AISLE_PLAN[1:]]))
    # 직선은 지금 ETA(left_s)가 쓰는 거리와 같다
    edges = m.route.edges[0:2]
    assert leg.straight_m == pytest.approx(left_s(w.params, edges, *PODE1_AT)
                                           * eta_speed(w.params, NAV_GOAL))
    assert leg.left_m == leg.path_m
    assert leg.straight_s == pytest.approx(leg.straight_m / eta_speed(w.params, NAV_GOAL))
    assert leg.eta_s == pytest.approx(leg.path_m / eta_speed(w.params, NAV_GOAL))


def test_the_band_flag_off_still_hides_the_plan_from_the_cleaner():
    w = _aisle_meeting(from_plan=False)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    m = w.t._robots["pode1"]
    assert _leg(w).source == "path"
    assert w.t._nav_plan(m) is None and w.t._nav_way(m) is None


def test_without_a_reported_path_the_straight_line_is_used():
    w = _aisle_meeting()
    leg = _leg(w)
    assert leg.source == "line" and leg.path_m is None
    assert leg.left_m == leg.straight_m and leg.eta_s == leg.straight_s


@pytest.mark.parametrize("spoil", ["stale", "other_seq", "other_order", "far_end", "off_path"])
def test_an_unusable_path_falls_back_to_the_straight_line(spoil):
    w = _aisle_meeting()
    plan, seq, order = list(AISLE_PLAN), SEQ, ORDER_ID
    if spoil == "other_seq":
        seq = SEQ + 1
    elif spoil == "other_order":
        order = "pode1-901"
    elif spoil == "far_end":
        plan[-1] = (1.66, 0.40)
    elif spoil == "off_path":
        plan = [(x, y + 0.3) for x, y in plan[:-1]] + [plan[-1]]
    w.t.on_move_plan("pode1", order, seq, plan)
    if spoil == "stale":
        w.now += w.params.clean_plan_max_age_s + 0.1
    leg = _leg(w)
    assert leg.source == "line" and leg.path_m is None


def test_a_follow_path_leg_is_measured_along_the_edge_polyline():
    w = _aisle_meeting()
    m = w.t._robots["pode1"]
    edge = m.route.edges[2]
    assert edge.mode == FOLLOW_PATH and len(edge.points) > 2
    here = edge.points[4]
    m.route.done, m.move_order.done_seq, m.route.granted = 2, SEQ, 3
    m.move_order.given = 2
    m.x, m.y = here
    leg = _leg(w)
    assert (leg.seq, leg.mode, leg.source) == (SEQ + 1, FOLLOW_PATH, "edge")
    assert leg.path_m == pytest.approx(edge.length - along(edge, *here))
    assert leg.path_m == pytest.approx(_length(edge.points[4:]))
    assert leg.straight_m == pytest.approx(math.dist(here, edge.points[-1]))
    assert leg.path_m > leg.straight_m
    assert leg.left_m == leg.path_m
    assert leg.eta_s == pytest.approx(leg.path_m / eta_speed(w.params, FOLLOW_PATH))


def test_a_follow_path_leg_of_two_edges_is_measured_from_the_edge_the_robot_is_on():
    # route.done은 조각이 끝나야 넘어가므로 둘째 edge 위에 있어도 첫 edge 번호다
    w = _aisle_meeting()
    m = w.t._robots["pode1"]
    first, second = m.route.edges[2], m.route.edges[3]
    assert first.mode == second.mode == FOLLOW_PATH
    m.move_order.cuts = [(SEQ, 0, 2), (SEQ + 1, 2, 4)]
    m.route.done, m.move_order.done_seq, m.route.granted, m.move_order.given = 2, SEQ, 4, 2
    here = second.points[2]
    m.x, m.y = here
    leg = _leg(w)
    assert (leg.seq, leg.source) == (SEQ + 1, "edge")
    assert leg.path_m == pytest.approx(_length(second.points[2:]))
    assert leg.straight_m == pytest.approx(math.dist(here, second.points[-1]))


def test_robots_without_a_running_order_leg_and_cleaners_are_not_listed():
    w = _aisle_meeting()
    assert _leg(w, CLEANER_NAME) is None
    w.t._robots["pode1"].goal = None
    assert w.t.leg_left() == ()


def test_reading_changes_nothing_the_fleet_decides_with():
    w = _aisle_meeting(from_plan=True)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    m = w.t._robots["pode1"]
    before = (w.t._left_s(m, m.route, 2), w.t._nav_way(m), repr(m))
    w.t.leg_left()
    assert (w.t._left_s(m, m.route, 2), w.t._nav_way(m), repr(m)) == before
