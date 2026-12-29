"""다른 기능이 부르는 ETA 창구 eta_to_point: 로봇이 지금 길로 어느 점에 처음 닿을 때까지의 시간."""
from __future__ import annotations

from dataclasses import replace

import pytest
from fleet_core.common.params import load_params
from fleet_core.fleet_map import FOLLOW_PATH, NAV_GOAL, Edge
from fleet_core.traffic.zone import routes
from fleet_core.traffic.zone.robots import ORDER, Goal, MoveOrder, MovePlan
from fleet_core.traffic.zone.routes import ARRIVE, Route
from zone_harness import Harness


def scene(mode, *lines, **changed):
    """pode1이 한 조각(seq 1)에 든 edge들을 달린다."""
    params = replace(load_params(), nav_eta_speed_ratio=1.0, nav_pass_m=0.0, nav_turn_rps=0.0, **changed)
    w = Harness(layout="v7", starts={"pode1": "P-2", "pode2": "P-1"}, params=params)
    w.report()
    t, m = w.traffic, w.traffic._robots["pode1"]
    edges = [Edge("", f"X{i}", mode, "", tuple(line), ("HALL",),
                  sum(routes.math.dist(a, b) for a, b in zip(line, line[1:])))
             for i, line in enumerate(lines)]
    n = len(edges)
    m.route = Route(edges[-1].b, edges, granted=n, sent=n)
    m.move_order = MoveOrder("pode1-1", [(1, 0, n)], given=1)
    m.goal = Goal("move", 1, n, edges[-1].b, ORDER)
    return w, t, m, routes.eta_speed(params, mode)


def drive(w, *points):
    """보고로 위치를 알린다(길을 따라 지나온 거리를 관제가 기억한다)."""
    for x, y in points:
        w.now = round(w.now + 0.1, 6)
        w.inputs.on_robot_state("pode1", x, y, 0.0, "MOVING")


STRAIGHT = ((0.0, 0.62), (1.0, 0.62)), ((1.0, 0.62), (2.0, 0.62))


def test_the_eta_is_to_the_first_entry_into_the_radius():
    w, t, m, speed = scene(FOLLOW_PATH, *STRAIGHT)
    m.x, m.y = 0.2, 0.62
    assert t.eta_to_point("pode1", 0.8, 0.62, 0.1) == pytest.approx(0.5 / speed)
    assert t.eta_to_point("pode1", 0.8, 0.70, 0.1) == pytest.approx(0.54 / speed)
    assert t.eta_to_point("pode1", 0.25, 0.62, 0.1) == 0.0


def test_points_on_a_later_edge_of_the_same_piece_are_timed_from_the_robot():
    w, t, m, speed = scene(FOLLOW_PATH, *STRAIGHT)
    m.x, m.y = 1.5, 0.62
    assert m.route.done == 0
    assert t.eta_to_point("pode1", 1.2, 0.62, 0.1) is None
    assert t.eta_to_point("pode1", 1.8, 0.62, 0.1) == pytest.approx(0.2 / speed)


def test_no_eta_off_the_route_without_a_route_or_for_an_unknown_robot():
    w, t, m, speed = scene(FOLLOW_PATH, *STRAIGHT)
    m.x, m.y = 0.2, 0.62
    assert t.eta_to_point("pode1", 1.0, 0.1, 0.1) is None
    assert t.eta_to_point("pode2", 1.0, 0.62, 0.1) is None
    assert t.eta_to_point("nobody", 1.0, 0.62) is None
    m.route.stale = True
    assert t.eta_to_point("pode1", 0.8, 0.62, 0.1) is None


# ---- 12-06 결함 1: 자기와 엇갈리는 조각에서 이미 지난 점 ----
CROSS = (((0.5, 0.6), (1.5, 0.6), (1.5, 0.1), (1.0, 0.1), (1.0, 0.9)),)


def test_a_passed_point_has_no_eta_when_the_path_crosses_itself():
    w, t, m, speed = scene(FOLLOW_PATH, *CROSS)
    drive(w, *((0.5 + 0.05 * i, 0.6) for i in range(21)), *((1.5, 0.6 - 0.05 * i) for i in range(11)),
          *((1.5 - 0.05 * i, 0.1) for i in range(11)), *((1.0, 0.1 + 0.05 * i) for i in range(11)))
    assert (m.x, m.y) == pytest.approx((1.0, 0.6))  # 엇갈리는 점에 두 번째로 왔다
    assert t.eta_to_point("pode1", 1.3, 0.6, 0.1) is None
    assert t.eta_to_point("pode1", 1.0, 0.85, 0.1) == pytest.approx(0.15 / speed)


def test_the_first_pass_of_a_crossing_still_sees_the_points_ahead():
    w, t, m, speed = scene(FOLLOW_PATH, *CROSS)
    drive(w, *((0.5 + 0.05 * i, 0.6) for i in range(11)))
    assert t.eta_to_point("pode1", 1.3, 0.6, 0.1) == pytest.approx(0.2 / speed)


# ---- 12-06 결함 2: 보고 경로를 쓸 때 조각 안 edge 경계에서 ETA가 튐 ----
DETOUR = ((0.2, 0.62), (1.0, 0.62), (1.1, 0.62), (1.1, 0.20), (1.6, 0.20), (1.6, 0.62))


def test_the_eta_does_not_jump_at_an_edge_border_inside_a_piece_with_a_reported_path():
    w, t, m, speed = scene(NAV_GOAL, ((0.2, 0.62), (1.0, 0.62)), ((1.0, 0.62), (1.6, 0.62)),
                           eta_from_plan=True)
    m.plan = MovePlan("pode1-1", 1, DETOUR, 0.0)
    ask = []
    for x in (0.95, 0.99, 1.01, 1.05):
        drive(w, (x, 0.62))
        m.plan.at = w.now
        ask.append(t.eta_to_point("pode1", 1.5, 0.62, 0.1))
    # 4 cm · 2 cm · 4 cm 간 만큼만 준다(돌아가는 길 0.84 m는 경계를 넘어도 남는다)
    assert [a - b for a, b in zip(ask, ask[1:])] == pytest.approx([d / speed for d in (0.04, 0.02, 0.04)])
    assert ask[-1] > (0.35 + 0.8) / speed


def test_beyond_the_piece_the_eta_is_the_fleet_eta():
    w, t, m, speed = scene(NAV_GOAL, ((0.2, 0.62), (1.0, 0.62)), ((1.0, 0.62), (1.6, 0.62)))
    m.route.edges.append(Edge("X1", "X2", FOLLOW_PATH, "", ((1.6, 0.62), (1.6, 0.12)), ("HALL",), 0.5))
    drive(w, (0.3, 0.62))
    assert t.eta_to_point("pode1", 1.6, 0.32, 0.1) == pytest.approx(
        t._eta_left_s(m, m.route, 2, ARRIVE) + 0.2 / w.params.follow_speed_mps)


def test_asking_does_not_change_the_run():
    def both():
        w = Harness(layout="v7", starts={"pode1": "P-2", "pode2": "P-3"})
        w.report()
        w.call("WORK", "pode1")
        w.call("WORK", "pode2")
        return w
    plain, asked = both(), both()
    plain.run(30.0)
    for _ in range(300):
        asked.step()
        for name in ("pode1", "pode2"):
            asked.traffic.eta_to_point(name, *asked.site.node_pose("Q2"), 0.1)
    assert [(e.robot, e.code, e.detail) for e in asked.events] == [
        (e.robot, e.code, e.detail) for e in plain.events]


def test_a_detour_after_the_point_does_not_add_to_its_eta():
    w, t, m, speed = scene(NAV_GOAL, ((0.2, 0.62), (1.0, 0.62)), ((1.0, 0.62), (1.6, 0.62)),
                           eta_from_plan=True)
    m.plan = MovePlan("pode1-1", 1, ((0.2, 0.62), (1.2, 0.62), (1.2, 0.20), (1.6, 0.20), (1.6, 0.62)), 0.0)
    drive(w, (0.3, 0.62))
    assert t.eta_to_point("pode1", 0.9, 0.62, 0.1) == pytest.approx(0.5 / speed)
