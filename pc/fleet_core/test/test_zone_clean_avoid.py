"""clean_avoid: 청소 줄 위 장애물을 비용 지도로 보고 닿기 전에 멈추고, 같은 줄 너머 빈자리로 돌아간다.

교통 층(ZoneTraffic)만 v7 지도로 세우고 보고 · 결과 · 비용 지도를 손으로 넣는다(test_zone_cleaning의 World).
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest

from fleet_core.common.commands import CancelCmd, EventOut
from fleet_core.common.params import DEFAULT_PARAMS, load_params
from fleet_core.traffic.zone.clean_avoid import LethalMap, unknown_lethal, walk
from fleet_core.traffic.zone.cleaning import BACK, LINE, LINES, YIELD, _path_gap
from test_zone_clean_plan import AISLE_PLAN, ORDER_ID, SEQ, _aisle_meeting, _robots
from test_zone_cleaning import CLEANER_NAME, World

RES = 0.025


def _world(**over):
    return World(params=replace(load_params(), clean_avoid=True, **over))


def _lmap(w, rects, at=None, walls=True):
    """rects: [(x0, y0, x1, y1)] 안에 중심이 든 칸을 치명 칸으로. walls면 바깥 벽 · 진열대도 찍는다."""
    plan = w.t._clean_plan
    x0, y0, x1, y1 = plan.grid.box
    ox, oy = x0 - 0.05, y0 - 0.05
    width, height = math.ceil((x1 - x0 + 0.1) / RES), math.ceil((y1 - y0 + 0.1) / RES)
    solid = list(rects) + (list(plan.solids) if walls else [])
    cells = set()
    for j in range(height):
        for i in range(width):
            cx, cy = ox + (i + 0.5) * RES, oy + (j + 0.5) * RES
            out = cx < x0 or cx > x1 or cy < y0 or cy > y1
            if (walls and out) or any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in solid):
                cells.add(j * width + i)
    return LethalMap(RES, ox, oy, width, height, frozenset(cells), w.now if at is None else at)


def _box(c, half=0.04):
    return (c[0] - half, c[1] - half, c[0] + half, c[1] + half)


def _feed(w, rects, **kw):
    w.t.on_costmap(CLEANER_NAME, _lmap(w, rects, **kw))


def _go_around(w, a, b, nav, c):
    """돌아가는 다리를 상자 옆으로 지나 복귀점에서 끝낸다."""
    span = math.dist(a, b)
    u = ((b[0] - a[0]) / span, (b[1] - a[1]) / span)
    for side in (0.20, 0.25):
        w.pos[CLEANER_NAME] = (c[0] - u[1] * side, c[1] + u[0] * side)
        w.step()
    w.pos[CLEANER_NAME] = (nav.x, nav.y)
    w.step()
    w.finish(nav.goal_id)


def _hand_over(w, cmd, at):
    """가던 goal을 끝내고 로봇을 at에 둔 채 다음 다리를 받는다."""
    w.pos[CLEANER_NAME] = (cmd.x, cmd.y)
    w.step()
    w.finish(cmd.goal_id)
    w.pos[CLEANER_NAME] = at
    w.step()


def _codes(w):
    return [o.code for o in w.out if isinstance(o, EventOut) and o.robot == CLEANER_NAME]


def test_lethal_map_runs_and_known_cells():
    lm = LethalMap.from_runs(0.1, 0.0, 0.0, 4, 3, [(0, 2), (9, 1)])
    assert lm.cells == frozenset({0, 1, 9})
    assert math.dist(lm.centre(9), (0.15, 0.25)) < 1e-9
    floor = lambda c: True  # noqa: E731
    assert unknown_lethal(lm, (0.05, 0.05), 0.1, floor) is not None
    # 바닥이 아닌 칸(지도에 있는 것)은 뺀다
    assert unknown_lethal(lm, (0.05, 0.05), 0.1, lambda c: c[0] > 1.0) is None
    # 다른 로봇 둘레는 뺀다
    assert unknown_lethal(lm, (0.05, 0.05), 0.1, floor, [((0.1, 0.1), 0.2)]) is None


def test_walk_samples_a_polyline_to_its_end():
    pts = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]
    got = walk(pts, 0.9, 1.2, 0.1)
    assert [round(s, 2) for s, _ in got] == [0.9, 1.0, 1.1, 1.2]
    assert math.dist(got[-1][1], (1.0, 0.2)) < 1e-9


def test_walls_and_shelves_alone_never_stop_a_line():
    w = _world()
    plan = w.t._clean_plan
    lm = _lmap(w, [])
    m = w.t._robots[CLEANER_NAME]
    for a, b in plan.lines:
        for _, q in walk([a, b], 0.0, math.dist(a, b), RES):
            assert w.t._avoid_lethal(m, lm, q, w.params.footprint_radius_m) is None


@pytest.mark.parametrize("dx, dy", [(0.05, 0.0), (-0.05, 0.0), (0.0, 0.05), (0.0, -0.05)])
def test_shelves_drawn_5_cm_off_by_the_robot_never_stop_a_line(dx, dy):
    # 실물 비용 지도의 진열대 끝은 위치 추정 · 라이다 오차로 지도보다 5 cm쯤 밖에도 찍혔다
    w = _world()
    plan, m = w.t._clean_plan, w.t._robots[CLEANER_NAME]
    lm = _lmap(w, [(x0 + dx, y0 + dy, x1 + dx, y1 + dy) for x0, y0, x1, y1 in plan.solids])
    for a, b in plan.lines:
        for _, q in walk([a, b], 0.0, math.dist(a, b), RES):
            assert w.t._avoid_lethal(m, lm, q, w.params.footprint_radius_m) is None


# 12-16 실물 fix1 줄 8: 닿기 1초 전 관제가 쥔 1 cm 비용 지도에서 물체 둘레 칸(첫 칸 번호, 칸 수).
# 가장 가까운 칸이 줄에서 1 cm 남짓 옆이라 청소 격자 빈칸 위에는 하나도 없었다
TOUCHED = [(13103, 1), (13330, 2), (13556, 3), (13784, 1), (13786, 1), (14011, 2), (14014, 1), (14236, 7), (14464, 6),
           (14691, 3), (14697, 1), (14919, 1), (14925, 1), (15153, 2), (15382, 1)]


def test_fix1_an_object_just_beside_the_line_stops_it_and_the_go_around_ends_clear_of_it():
    w = _world(clean_nav2_avoid=True)
    *_, line = w.to_line(8)
    # 줄 8의 (1.000, 0.5375)부터 닦는 조각을 그 앞에서 받는다
    w.job.segs.append(((1.0, 0.5375), (0.6625, 0.5375)))
    w.job.queue.insert(0, len(w.job.segs) - 1)
    _hand_over(w, line, (1.0245, 0.5239))
    assert w.moves("follow_path")[-1].goal_id == w.job.goal_id and "CLEAN_AVOID_STOP" not in _codes(w)
    lm = LethalMap.from_runs(0.009999999776482582, -0.15, -0.15, 228, 128, TOUCHED, w.now)  # 해상도는 받은 값 그대로
    w.t.on_costmap(CLEANER_NAME, lm)
    w.step()
    assert "CLEAN_AVOID_STOP" in _codes(w)
    assert any(isinstance(o, CancelCmd) and o.robot == CLEANER_NAME for o in w.out)
    nav = w.moves("nav_goal")[-1]
    assert nav.x < 0.80
    assert min(math.dist((nav.x, nav.y), lm.centre(i)) for i in lm.cells) > 0.115


def test_a_line_is_not_sent_towards_an_object_already_in_front_of_the_robot():
    # 물체 앞에 선 로봇에게 줄을 보내고 나서 멈추면 보낼 때마다 조금씩 다가가 닿는다
    w = _world(clean_nav2_avoid=True)
    *_, line = w.to_line(8)
    w.job.segs.append(((1.0, 0.5375), (0.6625, 0.5375)))
    w.job.queue.insert(0, len(w.job.segs) - 1)
    w.pos[CLEANER_NAME] = (line.x, line.y)
    w.step()
    w.finish(line.goal_id)
    w.pos[CLEANER_NAME] = (1.0, 0.5375)
    _feed(w, [_box((0.86, 0.5375))])
    n = len(w.out)
    w.step()
    sent = [o for o in w.out[n:] if getattr(o, "robot", "") == CLEANER_NAME and hasattr(o, "goal_id")]
    assert [o.mode for o in sent] == ["nav_goal"] and sent[0].x < 0.80
    assert "CLEAN_AVOID_STOP" in _codes(w) and w.job.leg.kind == "detour"


def test_a_robot_passing_by_does_not_hide_an_object_seen_before():
    w = World({"pode1": "P-3", CLEANER_NAME: "P-1"}, replace(load_params(), clean_avoid=True))
    k, a, b, _ = w.to_line()
    c, m = w.at(a, b, 0.50), w.t._robots[CLEANER_NAME]
    body = w.params.footprint_radius_m

    def seen():
        return w.t._avoid_lethal(m, w.t._avoid_maps[CLEANER_NAME], c, body) is not None

    def other(q):
        w.pos["pode1"] = q
        w.report("pode1")

    far, beside = (1.80, 0.882), (c[0], c[1] + 0.20)
    other(far)
    _feed(w, [_box(c)])
    assert seen()
    # 곁을 지나는 동안에도 앞서 본 물체는 남는다. 지도에서 사라지면 잊는다
    other(beside)
    _feed(w, [_box(c)])
    assert seen()
    # 실물 지도는 같은 물체의 칸이 한 칸쯤 옮겨 찍힌다. 그렇다고 지도마다 로봇 쪽으로 번지지는 않는다
    one, shifted = _box(c, 0.01), _box((c[0] + RES, c[1]), 0.01)
    other(far)
    _feed(w, [one])
    other(beside)
    for rect in (shifted, one, shifted):
        _feed(w, [rect])
        assert seen()
    for _ in range(5):
        _feed(w, [(c[0] - 0.04, c[1] - 0.01, c[0] + 0.04, c[1] + 0.20)])
    assert all(math.dist(q, c) <= 2 * RES for q in w.t._avoid_maps[CLEANER_NAME].objects if math.dist(q, c) < 0.3)
    _feed(w, [])
    assert not seen()
    # 로봇과 함께 처음 나타난 칸은 그 로봇의 몸으로 본다
    _feed(w, [_box(c)])
    assert not seen()


def test_a_box_ahead_stops_the_line_and_goes_around_to_the_first_free_spot():
    w = _world()
    k, a, b, line = w.to_line()
    c = w.at(a, b, 0.30)
    _feed(w, [_box(c)])
    w.step()
    assert any(isinstance(o, CancelCmd) and o.robot == CLEANER_NAME for o in w.out)
    assert "CLEAN_AVOID_STOP" in _codes(w) and "CLEAN_AVOID_AROUND" in _codes(w)
    nav = w.moves("nav_goal")[-1]
    s_back = math.dist(a, (nav.x, nav.y))
    # 상자 끝(0.34) + 몸 반지름 0.085 + 여유 0.03 너머의 첫 칸
    assert 0.34 + 0.115 - RES <= s_back <= 0.34 + 0.115 + 2 * RES
    d = w.job.detour
    assert d.avoid and d.line == k
    # 돌아간 뒤 같은 줄을 복귀점부터 잇고, 건너뛴 구간을 바퀴 끝 다시 시도로 남긴다
    _go_around(w, a, b, nav, c)
    assert "CLEAN_AVOID_GAP" in _codes(w)
    assert w.job.avoid_gaps and w.job.avoid_gaps[0][0] == k
    w.step()
    again = w.moves("follow_path")[-1]
    assert again.target_id == f"clean_line_{k}"
    assert math.dist(again.path[0][:2], (nav.x, nav.y)) < 0.05


def test_a_box_beyond_the_look_does_not_stop():
    w = _world()
    k, a, b, line = w.to_line()
    _feed(w, [_box(w.at(a, b, 0.60))])
    w.step()
    assert "CLEAN_AVOID_STOP" not in _codes(w)
    assert w.job.leg is not None and w.job.leg.line == k


def test_an_old_costmap_is_not_used():
    w = _world()
    k, a, b, line = w.to_line()
    _feed(w, [_box(w.at(a, b, 0.30))], at=w.now - w.params.clean_avoid_map_age_s - 0.5)
    w.step()
    assert "CLEAN_AVOID_STOP" not in _codes(w)


def test_off_by_default_even_with_a_costmap():
    w = World()
    assert not w.params.clean_avoid
    k, a, b, line = w.to_line()
    _feed(w, [_box(w.at(a, b, 0.30))])
    w.step()
    assert "CLEAN_AVOID_STOP" not in _codes(w)


def test_no_free_spot_skips_the_rest_and_goes_to_the_next_line():
    w = _world()
    k, a, b, line = w.to_line()
    span = math.dist(a, b)
    u = ((b[0] - a[0]) / span, (b[1] - a[1]) / span)
    # 0.26 m부터 줄 끝까지 막는 긴 물건(줄 축 둘레 0.04)
    lo, hi = w.at(a, b, 0.26), b
    rect = (min(lo[0], hi[0]) - 0.04, min(lo[1], hi[1]) - 0.04,
            max(lo[0], hi[0]) + 0.04 * abs(u[0]) + 0.04, max(lo[1], hi[1]) + 0.04)
    _feed(w, [rect])
    w.step()
    codes = _codes(w)
    assert "CLEAN_AVOID_STOP" in codes and "CLEAN_AVOID_GAP" in codes
    assert "CLEAN_AVOID_AROUND" not in codes
    gap = next(o for o in w.out if isinstance(o, EventOut) and o.code == "CLEAN_AVOID_GAP")
    assert "no free spot beyond" in gap.detail
    assert k not in w.job.queue and k not in w.job.waiting
    assert w.job.leg is None or w.job.leg.line != k
    _feed(w, [])  # 물건이 앞에 보이는 동안은 다음 줄로도 곧장 보내지 않는다
    w.step()
    nxt = w.moves("follow_path")[-1]
    assert nxt.target_id != f"clean_line_{k}"


def test_lap_end_retries_each_gap_once_then_gives_up_with_clean_skipped():
    w = _world()
    job = w.job
    k, a, b, line = w.to_line()
    c = w.at(a, b, 0.30)
    rect = _box(c)
    _feed(w, [rect])
    w.step()
    nav = w.moves("nav_goal")[-1]
    _feed(w, [rect])
    _go_around(w, a, b, nav, c)
    gaps = list(job.avoid_gaps)
    assert gaps
    # 나머지 줄을 다 끝낸 것으로 둔다
    job.queue, job.waiting = [], []
    w.t._cancel_goal(w.t._robots[CLEANER_NAME])
    job.goal_id, job.leg = None, None
    w.state[CLEANER_NAME] = "IDLE"
    _feed(w, [])  # 상자가 앞에 보이면 줄을 보내지 않는다: 안 보이는 때에 받는다
    w.step()
    assert _codes(w).count("CLEAN_AVOID_RETRY") == len(gaps)
    retry = w.moves("follow_path")[-1]
    idx = job.leg.line
    assert idx in job.avoid_retry and job.avoid_retry[idx][0] == k
    # 다시 시도 줄 앞에 아직 상자가 있으면 돌아가지 않고 CLEAN_SKIPPED
    p0 = job.avoid_retry[idx][1]
    w.pos[CLEANER_NAME] = p0
    w.state[CLEANER_NAME] = "MOVING"
    _feed(w, [rect])
    w.step()
    assert "CLEAN_SKIPPED" in _codes(w)
    assert _codes(w).count("CLEAN_AVOID_AROUND") == 1
    assert retry.target_id == f"clean_line_{idx}"
    # 다시 시도는 한 번뿐: 다음 바퀴 끝 판단에서 새 시도를 만들지 않는다
    assert job.avoid_retried and not job.avoid_gaps


def test_a_failed_go_around_leg_skips_the_rest_of_the_line():
    w = _world()
    k, a, b, line = w.to_line()
    _feed(w, [_box(w.at(a, b, 0.30))])
    w.step()
    nav = w.moves("nav_goal")[-1]
    w.finish(nav.goal_id, success=False, reason="ABORTED")
    codes = _codes(w)
    assert "CLEAN_DETOUR_FAILED" in codes and "CLEAN_AVOID_GAP" in codes
    assert "CLEAN_LINE_DEFERRED" not in codes
    assert k not in w.job.waiting and w.job.detour is None


def test_a_box_on_the_way_home_stops_and_hands_over_to_a_nav2_goal():
    w = _world()
    job = w.job
    w.to_line()
    w.t._cancel_goal(w.t._robots[CLEANER_NAME])
    job.goal_id, job.leg = None, None
    job.queue, job.waiting, job.stage = [], [], BACK
    w.step()
    back = w.moves("follow_path")[-1]
    assert job.leg is not None and job.leg.kind == BACK
    pts = list(job.leg.points)
    here = pts[0]
    w.pos[CLEANER_NAME] = here
    w.state[CLEANER_NAME] = "MOVING"
    q = walk(pts, 0.25, 0.25, RES)
    if not q:
        return  # 집 다리가 너무 짧으면 볼 것이 없다
    _feed(w, [_box(q[0][1])])
    w.step()
    assert "CLEAN_AVOID_STOP" in _codes(w)
    assert job.back_nav and job.leg is None
    assert back.target_id


def test_a_home_leg_refused_without_end_stays_back_and_warns_stuck():
    # 거절 사건(CLEAN_LEG_REFUSED)은 없다. 다리가 clean_stuck_s 넘게 안 나가면 피난이 아니어도
    # CLEAN_STUCK을 한 번 낸다(12-14 사용자 결정: 실물 3단계 집 다리 멈춤에 경고가 없었다)
    w = _world()
    job, m = w.job, w.t._robots[CLEANER_NAME]
    w.to_line()
    w.t._cancel_goal(m)
    job.goal_id, job.leg = None, None
    job.queue, job.waiting, job.stage = [], [], BACK
    w.state[CLEANER_NAME] = "IDLE"
    # 집 다리를 늘 거절하게 만든다
    w.t._clean_admit = lambda m_, leg, leaving="": (leg, "W is in WORK_DOCK, not a shared zone")
    for _ in range(round((w.params.clean_stuck_s + 1.0) / 0.1)):
        w.step()
    codes = _codes(w)
    assert codes.count("CLEAN_STUCK") == 1
    assert "CLEAN_LEG_REFUSED" not in codes
    assert job.stage == BACK and job.stage != LINES


def test_the_clean_view_has_no_avoid_field_when_the_switch_is_off():
    w = World(params=replace(load_params(), clean_avoid=False))
    assert "avoid_gaps" not in w.t.clean_view(CLEANER_NAME)
    w = _world()
    assert w.t.clean_view(CLEANER_NAME)["avoid_gaps"] == 0


# ---- Codex 검토(12-12 23:05) 뒤 더한 시험 ----
def _u(a, b):
    span = math.dist(a, b)
    return ((b[0] - a[0]) / span, (b[1] - a[1]) / span)


def test_stopped_before_reaching_the_line_still_looks_beyond_the_obstacle():
    # 줄 시작 앞(줄 밖)에서 멈췄어도 빈자리는 장애물 너머에서 찾는다(줄 시작이 비었다고 장애물 앞을 고르지 않는다)
    w = _world()
    # 줄 12(가운데 남쪽): 옆에 서도 돌아가는 띠가 금지 구역에 닿지 않는다
    k, a, b, line = w.to_line(12)
    u = _u(a, b)
    c = w.at(a, b, 0.29)
    lmap = _lmap(w, [_box(c)])
    # 줄 옆(도착 허용 반보다 0.03 m 더, 줄 밖이고 청소 격자 빈칸 쪽)에 선다
    plan = w.t._clean_plan
    off = w.params.arrival_tolerance_m / 2 + 0.03
    side = [(a[0] - u[1] * d, a[1] + u[0] * d) for d in (off, -off)]
    side = [q for q in side if (cell := plan.grid.cell(q)) is not None and plan.free[cell[1], cell[0]]]
    w.pos[CLEANER_NAME] = side[0]
    m = w.t._robots[CLEANER_NAME]
    m.x, m.y = w.pos[CLEANER_NAME]
    w.t._clean_cancel(m, w.job)
    w.job.leg = None
    w.t._avoid_after_stop(m, w.job, k, w.at(a, b, 0.25), "lethal ahead", lmap)
    w.out += w.t.take_output()
    nav = w.moves("nav_goal")[-1]
    assert math.dist(a, (nav.x, nav.y)) >= 0.33 + 0.115 - RES


def test_a_free_spot_must_lie_inside_the_costmap():
    w = _world()
    k, a, b, line = w.to_line()
    u = _u(a, b)
    c = w.at(a, b, 0.30)
    full = _lmap(w, [_box(c)])
    # 지도가 상자 너머 0.06 m까지만 덮는다: 그 밖은 비어 보여도 빈자리가 아니다
    lim = (c[0] + u[0] * 0.10, c[1] + u[1] * 0.10)
    x0, x1 = sorted((a[0] - u[0] * 0.05, lim[0]))
    i0 = max(0, math.floor((x0 - full.ox) / RES))
    i1 = min(full.width, math.ceil((x1 - full.ox) / RES))
    cells = frozenset((j * (i1 - i0) + (i - i0)) for i in range(i0, i1) for j in range(full.height)
                      if j * full.width + i in full.cells)
    part = LethalMap(RES, full.ox + i0 * RES, full.oy, i1 - i0, full.height, cells, w.now)
    m = w.t._robots[CLEANER_NAME]
    assert w.t._avoid_free(m, part, w.job.segs[k], 0.30) is None
    s_full = w.t._avoid_free(m, full, w.job.segs[k], 0.30)
    assert s_full is not None
    # 빈자리 중심은 지도 안이어도 몸 + 여유 원 일부가 지도 밖이면 고르지 않는다
    q = w.at(a, b, s_full)
    edge = q[0] + u[0] * 0.05
    x0, x1 = sorted((a[0] - u[0] * 0.05, edge))
    i0 = max(0, math.floor((x0 - full.ox) / RES))
    i1 = min(full.width, math.ceil((x1 - full.ox) / RES))
    cells = frozenset((j * (i1 - i0) + (i - i0)) for i in range(i0, i1) for j in range(full.height)
                      if j * full.width + i in full.cells)
    short = LethalMap(RES, full.ox + i0 * RES, full.oy, i1 - i0, full.height, cells, w.now)
    assert short.inside(q)
    assert w.t._avoid_free(m, short, w.job.segs[k], 0.30) != s_full


def _retry_ready(w):
    """상자를 돌아간 뒤 바퀴 끝 다시 시도 줄을 받은 상태까지."""
    job = w.job
    k, a, b, line = w.to_line()
    c = w.at(a, b, 0.30)
    rect = _box(c)
    _feed(w, [rect])
    w.step()
    nav = w.moves("nav_goal")[-1]
    _feed(w, [rect])
    _go_around(w, a, b, nav, c)
    job.queue, job.waiting = [], []
    w.t._cancel_goal(w.t._robots[CLEANER_NAME])
    job.goal_id, job.leg = None, None
    w.state[CLEANER_NAME] = "IDLE"
    _feed(w, [])  # 상자가 앞에 보이면 줄을 보내지 않는다: 안 보이는 때에 받는다
    w.step()
    return k, a, b, rect, job.leg.line


def test_clean_skipped_names_the_recorded_interval_even_after_some_progress():
    w = _world()
    k, a, b, rect, idx = _retry_ready(w)
    line, p0, p1 = w.job.avoid_retry[idx]
    u = _u(a, b)
    w.pos[CLEANER_NAME] = (p0[0] + u[0] * 0.05, p0[1] + u[1] * 0.05)
    w.state[CLEANER_NAME] = "MOVING"
    _feed(w, [rect])
    w.step()
    skipped = [o for o in w.out if isinstance(o, EventOut) and o.code == "CLEAN_SKIPPED"]
    assert len(skipped) == 1
    assert skipped[0].detail.startswith(f"line {line} ({p0[0]:.3f}, {p0[1]:.3f})-({p1[0]:.3f}, {p1[1]:.3f})")


def test_a_refused_retry_line_is_not_carried_to_the_next_lap():
    w = _world()
    k, a, b, rect, idx = _retry_ready(w)
    m = w.t._robots[CLEANER_NAME]
    for _ in range(w.params.clean_defer_limit + 1):
        w.t._clean_defer(m, w.job, idx, "Q1 is held by pode1")
    w.out += w.t.take_output()
    assert idx not in w.job.skipped
    assert _codes(w).count("CLEAN_SKIPPED") == 1


# ---- 12-13 14:30 사용자 결정: 돌아가는 다리(CLEAN_AVOID_AROUND)의 금지 구역 띠 검사만
# clean_avoid_detour_half_m으로 좁힐 수 있다. 띠 안 지점 쥐기, 다른 다리 띠, BLOCKED 우회는 그대로 ----
# 12-13 Gazebo 장면의 물체(ca_scenes.py): S1 줄 0 위 상자, S2 줄 6 위 카트
S1_BOX = (0.36, 0.24, 0.44, 0.32)
S2_CART = (1.353, 0.588, 1.473, 0.688)
CANDIDATE_HALVES = (0.185, 0.155, 0.135, 0.115)


def _gap_event(w):
    return next(o for o in w.out if isinstance(o, EventOut) and o.code == "CLEAN_AVOID_GAP")


def _stop_on(w, k, rect):
    """줄 k 시작에 서서 rect를 비용 지도로 받는다(멈추고 돌아가기를 판단한 상태)."""
    k_, a, b, line = w.to_line(k)
    assert k_ == k
    _feed(w, [rect])
    w.step()
    return a, b


def _spy_halves(w):
    """띠 검사(_strip_refusal)에 넘어간 반폭을 모은다."""
    seen, orig = [], w.t._strip_refusal

    def spy(strip, half):
        seen.append(half)
        return orig(strip, half)
    w.t._strip_refusal = spy
    return seen


def test_detour_half_is_off_by_default_in_both_profiles():
    for path in (DEFAULT_PARAMS, DEFAULT_PARAMS.with_name("fleet_params_real.yaml")):
        assert load_params(path).clean_avoid_detour_half_m == 0


def test_without_the_key_the_go_around_strip_uses_the_old_half_even_with_other_margins():
    # 0(기본)이면 다른 우회 띠와 같은 footprint_radius_m + clean_detour_margin_m / 2를 그때 값으로 쓴다
    for margin, want in ((0.20, 0.185), (0.30, 0.235)):
        w = _world(clean_detour_margin_m=margin)
        seen = _spy_halves(w)
        _stop_on(w, 6, S2_CART)
        assert seen and all(h == pytest.approx(want) for h in seen), (margin, seen)


def test_detour_half_must_be_a_finite_number_not_below_the_body_radius():
    p = load_params()
    replace(p, clean_avoid_detour_half_m=0.0)
    replace(p, clean_avoid_detour_half_m=p.footprint_radius_m)
    for bad in (p.footprint_radius_m - 0.001, -0.1, False, True, float("nan"), float("inf"), "0.115"):
        with pytest.raises(ValueError, match="clean_avoid_detour_half_m"):
            replace(p, clean_avoid_detour_half_m=bad)
    # 몸 반지름이 0.185보다 큰 설정도 키를 주지 않으면 불러진다
    replace(p, footprint_radius_m=0.20)


def test_s2_cart_go_around_is_refused_at_the_old_half_and_sent_when_narrowed():
    for half, sent in ((None, False), (0.135, False), (0.115, True)):
        w = _world() if half is None else _world(clean_avoid_detour_half_m=half)
        seen = _spy_halves(w)
        a, b = _stop_on(w, 6, S2_CART)
        assert math.dist(a, (1.1625, 0.6375)) < 1e-9 and math.dist(b, (1.6625, 0.6375)) < 1e-9
        assert seen == [pytest.approx(0.185 if half is None else half)]
        codes = _codes(w)
        assert "CLEAN_AVOID_STOP" in codes
        assert ("CLEAN_AVOID_AROUND" in codes) == sent, (half, codes)
        if sent:
            nav = w.moves("nav_goal")[-1]
            # 같은 줄 위, 카트 너머(몸 반지름 + 여유 밖) 복귀점
            assert abs(nav.y - a[1]) < 1e-6
            assert nav.x >= S2_CART[2] + w.params.footprint_radius_m
            assert w.job.detour is not None and w.job.detour.avoid and w.job.detour.line == 6
        else:
            assert "the detour strip touches the keepout" in _gap_event(w).detail


def test_s1_box_go_around_stays_refused_at_every_candidate_half():
    # 줄 0은 남쪽 주차 칸 사이 금지 구역에서 0.1125 m: 후보 네 값 모두 띠 검사가 거절한다
    for half in CANDIDATE_HALVES:
        w = _world(clean_avoid_detour_half_m=half)
        a, b = _stop_on(w, 0, S1_BOX)
        assert math.dist(a, (0.1375, 0.3125)) < 1e-9 and math.dist(b, (0.5875, 0.3125)) < 1e-9
        codes = _codes(w)
        around = [o.detail for o in w.out if isinstance(o, EventOut) and o.code == "CLEAN_AVOID_AROUND"]
        assert "CLEAN_AVOID_STOP" in codes and not any(d.startswith("line 0:") for d in around), (half, codes)
        assert "the detour strip touches the keepout (0.19, 0.0, 0.31, 0.2)" in _gap_event(w).detail


def test_narrowed_half_is_unused_while_clean_avoid_is_off():
    w = World(params=replace(load_params(), clean_avoid_detour_half_m=0.115))
    assert not w.params.clean_avoid
    _stop_on(w, 6, S2_CART)
    assert not any(c.startswith("CLEAN_AVOID") for c in _codes(w))


def test_narrowed_half_does_not_reach_the_blocked_detour():
    # BLOCKED 뒤 기존 우회(_clean_go_around)는 원래 반폭 0.185로 본다: 같은 줄 6 띠를 거절한다
    w = _world(clean_avoid_detour_half_m=0.115)
    k, a, b, line = w.to_line(6)
    m = w.t._robots[CLEANER_NAME]
    m.x, m.y = a
    w.t._clean_cancel(m, w.job)
    w.job.leg = None
    seen = _spy_halves(w)
    w.t._clean_go_around(m, w.job, k, 0.0, 0.443, None, "blocked")
    w.out += w.t.take_output()
    assert seen == [pytest.approx(0.185)]
    codes = _codes(w)
    assert "CLEAN_DETOUR" not in codes
    failed = next(o for o in w.out if isinstance(o, EventOut) and o.code == "CLEAN_DETOUR_FAILED")
    assert "the detour strip touches the keepout" in failed.detail


def test_narrowed_half_keeps_the_grip_rule():
    # 줄 7 시작(1.6625, 0.5375)은 WORK_DOCK 구역에서 0.1175 m: 0.115면 띠 검사는 지나지만,
    # 띠 0.185 m 안에 든 W_F(WORK_DOCK, 공용 아님)를 쥐어야 해서 쥐기 규칙이 그대로 거절한다
    for half, why in ((None, "the detour strip touches the keepout"),
                      (0.115, "W_F is in WORK_DOCK, not a shared zone")):
        w = _world() if half is None else _world(clean_avoid_detour_half_m=half)
        k, a, b, line = w.to_line(7)
        _feed(w, [_box(w.at(a, b, 0.30))])
        w.step()
        codes = _codes(w)
        assert "CLEAN_AVOID_STOP" in codes and "CLEAN_AVOID_AROUND" not in codes, (half, codes)
        assert why in _gap_event(w).detail, (half, _gap_event(w).detail)


def test_narrowed_half_leaves_line_leg_nodes_alone():
    # 줄 다리가 쥐는 지점(clean_reach_m 0.18)은 키와 관계없다. 줄 9의 GAP_S(0.144 m)처럼 0.115 ~ 0.18
    # 사이 지점이 있어서, 키가 이 규칙으로 새면 이 시험이 잡는다
    base, narrow = _world(), _world(clean_avoid_detour_half_m=0.115)
    site, band = base.t.site, []
    for k, (a, b) in enumerate(base.t._clean_plan.lines):
        nodes = base.t._leg(LINE, f"clean_line_{k}", [a, b], 0.0, k).nodes
        assert nodes == narrow.t._leg(LINE, f"clean_line_{k}", [a, b], 0.0, k).nodes
        band += [n for n in nodes if 0.115 < _path_gap(site.node_pose(n), [a, b]) <= 0.18]
    assert "GAP_S" in band


# ---- 비키기 다리: 고정 경로라 로봇 스스로는 물체를 보지 않는다 ----
BESIDE_THE_GAP = _box((1.06, 0.22), 0.02)  # 남쪽 틈을 나선 자리의 서쪽


def _yielding(box=None):
    """pode1이 가운데 통로로 오고 청소 로봇이 남쪽 틈으로 비키려는 장면(test_zone_clean_plan)."""
    w = _aisle_meeting(clean_avoid=True)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    if box:
        _feed(w, [box])
    return w


def _body_gap(w, pts, box):
    return min(math.hypot(max(box[0] - q[0], 0.0, q[0] - box[2]), max(box[1] - q[1], 0.0, q[1] - box[3]))
               for _, q in walk(pts, 0.0, 9.0, 0.01))


def test_a_yield_leg_goes_around_an_object_on_the_map():
    w = _yielding()
    free = w.t._clean_yield_leg(*_robots(w)).points
    box, reach = BESIDE_THE_GAP, w.params.footprint_radius_m
    assert _body_gap(w, free, box) < reach
    w = _yielding(box)
    leg = w.t._clean_yield_leg(*_robots(w))
    assert leg is not None and _body_gap(w, leg.points, box) > reach - RES / 2
    # 틈을 막은 물체면 닿는 길을 보내지 않는다
    w = _yielding(_box(free[-1], 0.02))
    assert w.t._clean_yield_leg(*_robots(w)) is None


def test_an_object_seen_on_the_way_stops_a_yield_leg_and_a_new_way_is_found():
    w = _yielding()
    w.step()
    first = w.moves()[-1]
    assert w.job.leg.kind == YIELD
    _feed(w, [BESIDE_THE_GAP])
    w.step()
    assert any(isinstance(o, CancelCmd) and o.goal_id == first.goal_id for o in w.out)
    assert any(o.detail.startswith("yield: lethal ahead") for o in w.out
               if isinstance(o, EventOut) and o.code == "CLEAN_AVOID_STOP")
    w.step()
    again = w.moves()[-1]
    assert again.goal_id != first.goal_id and w.job.leg.kind == YIELD
    assert _body_gap(w, w.job.leg.points, BESIDE_THE_GAP) > w.params.footprint_radius_m - RES / 2


def test_a_yield_leg_away_from_an_object_already_beside_the_robot_is_not_stopped():
    w = _yielding()
    w.step()
    first, here = w.moves()[-1], w.pos[CLEANER_NAME]
    u = [(b - a) / math.dist(here, (first.x, first.y)) for a, b in zip(here, (first.x, first.y), strict=True)]
    _feed(w, [_box((here[0] - u[0] * 0.08, here[1] - u[1] * 0.08), 0.02)])
    w.step()
    assert w.job.goal_id == first.goal_id and "CLEAN_AVOID_STOP" not in _codes(w)


def test_a_way_that_leaves_an_object_and_comes_back_to_it_counts_as_hit():
    w = _world()
    w.to_line(8)
    m, x, y = w.t._robots[CLEANER_NAME], 1.1625, 0.5375
    assert (m.x, m.y) == pytest.approx((x, y))
    lm = _lmap(w, [_box((x, y + 0.075), 0.01)], walls=False)
    assert lm.cells
    away = [(x, y), (x, y - 0.10)]
    assert w.t._avoid_ahead(m, lm, away, closer=True) is None
    assert w.t._avoid_ahead(m, lm, [*away, (x + 0.02, y - 0.005)], closer=True) is not None
