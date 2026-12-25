"""clean_avoid의 빈틈 메우기 네 스위치(12-17): 진열대 가까운 물체, 가장자리 다리, 로봇 곁 경계, 비키기 다리의 검사 자리 사이."""
from __future__ import annotations

import math
from dataclasses import replace

import pytest

from fleet_core.common.commands import CancelCmd
from fleet_core.common.params import CLEAN_AVOID_MORE, load_params
from fleet_core.traffic.zone.clean_avoid import STEADY_MAPS, LethalMap, walk
from fleet_core.traffic.zone.cleaning import EDGE, EDGE_BACK
from test_zone_clean_avoid import _codes
from test_zone_clean_edge import _drive, _mid_edge, _on_the_edge, _retreats, _walk
from test_zone_cleaning import CLEANER_NAME, World

RES = 0.01  # 실물 비용 지도 해상도


def _world(starts=None, **over):
    return World(starts, params=replace(load_params(), clean_avoid=True, **over))


def _lmap(w, rects, at=None):
    """rects 안에 중심이 든 칸만 치명 칸인 1 cm 지도."""
    x0, y0, x1, y1 = w.t._clean_plan.grid.box
    width, height = round((x1 - x0 + 0.3) / RES), round((y1 - y0 + 0.3) / RES)
    cells = set()
    for r in rects:
        for j in range(height):
            for i in range(width):
                c = (x0 - 0.15 + (i + 0.5) * RES, y0 - 0.15 + (j + 0.5) * RES)
                if r[0] <= c[0] <= r[2] and r[1] <= c[1] <= r[3]:
                    cells.add(j * width + i)
    return LethalMap(RES, x0 - 0.15, y0 - 0.15, width, height, frozenset(cells), w.now if at is None else at)


def _feed(w, rects, times=1):
    for _ in range(times):
        w.t.on_costmap(CLEANER_NAME, _lmap(w, rects))


def test_the_four_switches_are_off_by_default_and_need_clean_avoid():
    assert len(CLEAN_AVOID_MORE) == 4
    for name in CLEAN_AVOID_MORE:
        assert getattr(load_params(), name) is False
        with pytest.raises(ValueError, match=f"{name} needs clean_avoid"):
            replace(load_params(), clean_avoid=False, **{name: True})


# ---- 1. 진열대 가까운 물체 ----
def _beside_the_shelf(stick_out, **over):
    """줄 6 첫머리에 선 세계와, 진열대 남쪽 면에서 stick_out만큼 튀어나온 폭 4 cm 물체."""
    w = _world(**over)
    _, a, b, line = w.to_line(6)
    shelf = w.t._clean_plan.solids[0]
    x = a[0] + 0.12
    assert shelf[0] < x < shelf[2] and shelf[1] > a[1]
    return w, line, (x - 0.02, shelf[1] - stick_out, x + 0.02, shelf[1])


def test_an_object_sticking_5_cm_out_of_the_shelf_stops_the_line_once_seen_in_five_maps():
    w, line, box = _beside_the_shelf(0.05, clean_avoid_near_shelf=True)
    _feed(w, [box], STEADY_MAPS - 1)
    w.step()
    assert w.job.goal_id == line.goal_id
    _feed(w, [box])
    w.step()
    assert "CLEAN_AVOID_STOP" in _codes(w)
    assert any(isinstance(o, CancelCmd) and o.goal_id == line.goal_id for o in w.out)


def test_without_the_switch_that_object_is_not_counted():
    w, line, box = _beside_the_shelf(0.05)
    _feed(w, [box], 20)
    w.step()
    assert w.job.goal_id == line.goal_id and "CLEAN_AVOID_STOP" not in _codes(w)


def test_a_cell_that_comes_and_goes_near_the_shelf_is_not_an_object():
    w, line, box = _beside_the_shelf(0.05, clean_avoid_near_shelf=True)
    for _ in range(4):
        _feed(w, [box], STEADY_MAPS - 1)
        _feed(w, [])
    w.step()
    assert w.job.goal_id == line.goal_id


def test_old_maps_do_not_add_up():
    w, line, box = _beside_the_shelf(0.05, clean_avoid_near_shelf=True)
    for k in range(STEADY_MAPS):
        at = w.now - (STEADY_MAPS - 1 - k) * (w.params.clean_avoid_map_age_s + 0.5)
        w.t.on_costmap(CLEANER_NAME, _lmap(w, [box], at))
    w.step()
    assert w.job.goal_id == line.goal_id


def test_shelves_and_walls_drawn_off_by_the_measured_size_never_count():
    # 실물 되짚기에서 잰 어긋남만큼 모든 쪽으로 밖에 이어 찍힌 지도
    w = _world(clean_avoid_near_shelf=True)
    plan, m = w.t._clean_plan, w.t._robots[CLEANER_NAME]
    x0, y0, x1, y1 = plan.grid.box
    rects = [(a - 0.05, b - 0.04, c + 0.04, d + 0.04) for a, b, c, d in plan.solids]
    rects += [(x0, y0, x0 + 0.04, y1), (x1 - 0.04, y0, x1, y1), (x0, y0, x1, y0 + 0.04), (x0, y1 - 0.04, x1, y1)]
    _feed(w, rects, 2 * STEADY_MAPS)
    lm = w.t._avoid_maps[CLEANER_NAME]
    for a, b in plan.lines:
        for _, q in walk([a, b], 0.0, math.dist(a, b), RES):
            assert w.t._avoid_lethal(m, lm, q, w.params.footprint_radius_m) is None


def test_a_robot_standing_by_the_shelf_does_not_age_into_an_object():
    w = _world({"pode1": "P-3", CLEANER_NAME: "P-1"}, clean_avoid_near_shelf=True)
    *_, a, _, _ = w.to_line(6)
    shelf, x = w.t._clean_plan.solids[0], 1.30
    box = (x - 0.02, shelf[1] - 0.06, x + 0.02, shelf[1])
    w.pos["pode1"] = (x, shelf[1] - 0.10)
    w.report("pode1")
    _feed(w, [box], 20)
    w.pos["pode1"] = (0.40, 0.40)
    w.report("pode1")
    _feed(w, [box])
    assert not w.t._avoid_maps[CLEANER_NAME].objects


# ---- 2. 가장자리 다리 ----
def _edge_world(**over):
    return _world(clean_edge_every=1, **over)


def _object_before(w, pts):
    """_mid_edge에서 다리 앞쪽 12 cm 자리의 물체."""
    here = w.pos[CLEANER_NAME]
    d = math.dist(here, pts[2])
    q = tuple(here[i] + (pts[2][i] - here[i]) * 0.12 / d for i in (0, 1))
    return (q[0] - 0.03, q[1] - 0.03, q[0] + 0.03, q[1] + 0.03)


def test_an_object_on_the_edge_leg_stops_it_backs_off_and_is_tried_once_more():
    w = _edge_world(clean_avoid_edge=True)
    job, cmd, pts = _on_the_edge(w)
    box = _object_before(w, pts)
    _feed(w, [box])
    w.step()
    assert any(isinstance(o, CancelCmd) and o.goal_id == cmd.goal_id for o in w.out)
    assert [e.detail.split(":")[0] for e in w.events("CLEAN_AVOID_STOP")] == ["edge 0"]
    assert job.edge_waiting == [0] and not job.edge_skipped
    w.state[CLEANER_NAME] = "IDLE"
    _feed(w, [box])
    w.step()
    back = _retreats(w)
    assert back and job.leg.kind == EDGE_BACK
    w.pos[CLEANER_NAME] = pts[0]
    w.report()
    w.t.on_move_result(CLEANER_NAME, back[-1].goal_id, True, "")
    w.out += w.t.take_output()
    # 나머지 다리를 끝낸 뒤 다리 0을 한 번 더 간다. 또 막히면 이 바퀴에서는 넘긴다
    for _ in range(3):
        w.step()
        _drive(w, w.moves()[-1])
    job.retry_at = 0.0
    _feed(w, [])
    w.step()
    again = w.moves()[-1]
    assert job.leg.kind == EDGE and job.leg.line == 0
    _walk(w, again.path, _mid_edge(pts))
    _feed(w, [box])
    w.step()
    assert job.edge_skipped == [0] and not job.edge_waiting and not job.edge_queue


def test_an_edge_leg_is_not_sent_towards_an_object_in_front():
    w = _edge_world(clean_avoid_edge=True)
    job, cmd, pts = _on_the_edge(w)
    w.t._clean_cancel(w.t._robots[CLEANER_NAME], job)
    leg = job.leg
    _feed(w, [_object_before(w, pts)])
    m = w.t._robots[CLEANER_NAME]
    assert w.t._avoid_before_line(m, job, leg)
    w.out += w.t.take_output()
    assert "not sent from" in w.events("CLEAN_AVOID_STOP")[-1].detail
    assert job.edge_waiting == [0]


def test_without_the_switch_the_edge_leg_drives_on():
    w = _edge_world()
    job, cmd, pts = _on_the_edge(w)
    _feed(w, [_object_before(w, pts)])
    w.step()
    assert job.goal_id == cmd.goal_id and job.leg.kind == EDGE


# ---- 3. 다른 로봇 곁(30 cm)의 경계를 넘어 옮겨 찍힌 물체 칸 ----
@pytest.mark.parametrize("hold", [True, False])
def test_a_cell_shifted_across_the_border_of_a_passing_robot(hold):
    w = _world({"pode1": "P-3", CLEANER_NAME: "P-1"}, clean_avoid_hold=hold)
    _, a, b, _ = w.to_line()
    c, m = w.at(a, b, 0.50), w.t._robots[CLEANER_NAME]
    near = w.params.near_m
    # 칸 중심이 경계 바로 밖이 되게 로봇을 세운다
    outside = (c[0] - 0.005, c[1] - 0.005, c[0] + 0.005, c[1] + 0.005)
    lm = _lmap(w, [outside])
    q = lm.centre(next(iter(lm.cells)))
    w.pos["pode1"] = (q[0], q[1] + near + 0.004)
    w.report("pode1")
    _feed(w, [outside])
    body = w.params.footprint_radius_m
    assert w.t._avoid_lethal(m, w.t._avoid_maps[CLEANER_NAME], c, body) is not None
    inside = (outside[0], outside[1] + RES, outside[2], outside[3] + RES)
    for rect in (inside, inside, outside, inside):
        _feed(w, [rect])
        seen = w.t._avoid_lethal(m, w.t._avoid_maps[CLEANER_NAME], c, body) is not None
        assert seen is (hold or rect is outside)
    _feed(w, [])
    assert w.t._avoid_lethal(m, w.t._avoid_maps[CLEANER_NAME], c, body) is None


# ---- 4. 비키기 다리: 검사 자리(2.5 cm 간격) 사이에서 스치는 칸 ----
@pytest.mark.parametrize("sweep", [True, False])
def test_a_cell_grazed_between_two_samples_of_a_yield_way(sweep):
    w = _world(clean_avoid_sweep=sweep)
    w.to_line(8)
    m = w.t._robots[CLEANER_NAME]
    step, reach = w.t._clean_plan.grid.res, w.params.footprint_radius_m + RES / 2
    lm = _lmap(w, [(m.x - 0.11, m.y + 0.07, m.x - 0.10, m.y + 0.08)])
    c = lm.centre(next(iter(lm.cells)))
    # 두 검사 자리의 한가운데 옆에서, 길과의 거리는 몸 안이고 자리마다의 거리는 몸 밖이 되게 길을 놓는다
    shift = c[0] - (m.x - 4.5 * step)
    side = c[1] - reach + 0.0004
    way = [(m.x + shift, side), (m.x + shift - 0.30, side)]
    m.x, m.y = way[0]
    assert all(math.dist(c, q) > reach for _, q in walk(way, 0.0, 0.30, step))
    hit = w.t._avoid_ahead(m, lm, way, closer=True)
    assert (hit == c) if sweep else (hit is None)
    # 줄 다리 검사(closer 아님)는 그대로다
    assert w.t._avoid_ahead(m, lm, way) is None


@pytest.mark.parametrize("sweep", [True, False])
def test_a_cell_outside_the_bend_of_a_yield_way_between_two_samples(sweep):
    w = _world(clean_avoid_sweep=sweep)
    w.to_line(8)
    m = w.t._robots[CLEANER_NAME]
    step, reach = w.t._clean_plan.grid.res, w.params.footprint_radius_m + RES / 2
    lm = _lmap(w, [(m.x - 0.005, m.y + 0.095, m.x + 0.005, m.y + 0.105)])
    c = lm.centre(next(iter(lm.cells)))
    # 칸에서 가장 가까운 곳이 꺾이는 점이고, 검사 자리는 그 앞뒤로 반 칸씩 떨어진다
    bend = (c[0], c[1] - reach + 0.0004)
    k = 4.5 * step / math.sqrt(2)
    way = [(bend[0] - k, bend[1] - k), bend, (bend[0] + k, bend[1] - k)]
    m.x, m.y = way[0]
    assert all(math.dist(c, q) > reach for _, q in walk(way, 0.0, 9.0 * step, step))
    hit = w.t._avoid_ahead(m, lm, way, closer=True)
    assert (hit == c) if sweep else (hit is None)


# ---- 1 + 3을 함께: 진열대 가까운 물체의 칸이 로봇 곁에서 옮겨 찍힘 ----
def test_an_object_by_the_shelf_shifted_beside_a_passing_robot_is_kept():
    w = _world({"pode1": "P-3", CLEANER_NAME: "P-1"}, clean_avoid_near_shelf=True, clean_avoid_hold=True)
    _, a, _, _ = w.to_line(6)
    m, shelf = w.t._robots[CLEANER_NAME], w.t._clean_plan.solids[0]
    x, y = a[0] + 0.12, shelf[1] - 0.06
    box = (x - 0.005, y - 0.005, x + 0.005, y + 0.005)
    _feed(w, [box], STEADY_MAPS)
    w.pos["pode1"] = (x, shelf[1] + 0.12)
    w.report("pode1")
    body = w.params.footprint_radius_m
    for dx in (0.0, RES, 0.0, -RES):
        # 진열대 자신이 어긋나 찍힌 칸이 곁에 함께 있어도 물체로 번지지 않는다
        offset = (x - 0.03, shelf[1] - 0.035, x + 0.03, shelf[1])
        _feed(w, [(box[0] + dx, box[1], box[2] + dx, box[3]), offset])
        lm = w.t._avoid_maps[CLEANER_NAME]
        hit = w.t._avoid_lethal(m, lm, (x, a[1]), body)
        assert hit is not None and hit[1] < shelf[1] - 0.04
        assert not any(w.t._avoid_new(lm, c) for c in map(lm.centre, lm.cells) if c[1] > shelf[1] - 0.04)


# ---- 3: 지도가 끊긴 사이에 온 로봇의 몸을 물체로 이어 쥐지 않는다 ----
def test_hold_does_not_bridge_a_gap_in_the_maps():
    w = _world({"pode1": "P-3", CLEANER_NAME: "P-1"}, clean_avoid_hold=True)
    _, a, b, _ = w.to_line()
    c, m = w.at(a, b, 0.50), w.t._robots[CLEANER_NAME]
    box = (c[0] - 0.005, c[1] - 0.005, c[0] + 0.005, c[1] + 0.005)
    _feed(w, [box])
    w.now += w.params.clean_avoid_map_age_s + 1.0
    outside = next(iter(w.t._avoid_maps[CLEANER_NAME].anchors))
    w.pos["pode1"] = (outside[0], outside[1] + w.params.near_m + 0.004)
    w.report("pode1")
    _feed(w, [(box[0], box[1] + RES, box[2], box[3] + RES)])
    assert w.t._avoid_lethal(m, w.t._avoid_maps[CLEANER_NAME], c, w.params.footprint_radius_m) is None
