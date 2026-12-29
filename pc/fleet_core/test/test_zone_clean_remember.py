"""clean_avoid_remember: 바퀴 끝에 다시 보낸 구간이 물체에 또 막히면 기억하고, 다음 바퀴부터 줄에서 잘라 낸다.

장면은 test_zone_clean_avoid의 것: 가장 긴 줄(줄 k) 시작에서 0.30 m 앞의 상자. 로봇 자리는 시험이 정한다.
"""
from __future__ import annotations

import math
import random
from dataclasses import replace

import pytest

from fleet_core.common.params import load_params
from fleet_core.fleet_map.geometry import point_segment_distance
from fleet_core.traffic.zone.clean_avoid import LethalMap
from fleet_core.traffic.zone.clean_remember import Kept, _line_box
from fleet_core.traffic.zone.cleaning import DETOUR, LINE, LINES, Detour, Leg
from test_zone_clean_avoid import _box, _feed, _retry_ready
from test_zone_cleaning import CLEANER_NAME, World

CODE = "CLEAN_AVOID_REMEMBER"


def _world(on=True, starts=None, **over):
    return World(starts, params=replace(load_params(), clean_avoid=True, clean_avoid_remember=on, **over))


def _reach(w):
    return w.params.footprint_radius_m + w.params.clean_avoid_margin_m


def _details(w, code=CODE):
    return [e.detail for e in w.events(code)]


def _blocked_again(w):
    """다시 시도 줄의 시작에 섰는데 상자가 그대로 있다."""
    k, a, b, rect, idx = _retry_ready(w)
    assert not w.job.avoid_kept and not _details(w)  # 처음 건너뛸 때는 기억하지 않는다
    w.pos[CLEANER_NAME] = w.job.avoid_retry[idx][1]
    w.state[CLEANER_NAME] = "MOVING"
    _feed(w, [rect])
    w.step()
    assert w.events("CLEAN_SKIPPED")
    return k, a, b, rect


def _idle(w):
    """가던 goal을 거두고 줄 단계에서 아무것도 안 하는 상태로 둔다."""
    w.t._cancel_goal(w.t._robots[CLEANER_NAME])
    w.job.goal_id = w.job.leg = w.job.detour = None
    w.state[CLEANER_NAME] = "IDLE"


def _next_lap(w, rects, *lines):
    """다음 바퀴를 시작하고 lines만 남긴다. 로봇은 첫 줄 시작에 선다."""
    _idle(w)
    m, job = w.t._robots[CLEANER_NAME], w.job
    w.t._clean_carry_lap(m, job, w.now)
    job.stage, job.queue = LINES, list(lines)
    w.pos[CLEANER_NAME] = w.t._clean_plan.lines[lines[0]][0]
    w.out += w.t.take_output()
    n = len(w.out)
    if rects is not None:
        _feed(w, rects)
    w.step()
    return w.out[n:]


def _codes(out):
    return [o.code for o in out if hasattr(o, "code")]


# ---- 스위치 ----
def test_off_by_default_and_needs_clean_avoid():
    assert load_params().clean_avoid_remember is False
    with pytest.raises(ValueError, match="clean_avoid"):
        replace(load_params(), clean_avoid=False, clean_avoid_remember=True)


# ---- 본 칸 모으기: 줄 둘레 상자 밖 칸을 건너뛰어도 모든 칸을 셈할 때와 같은 칸을 모은다 ----
def test_the_seen_cells_match_checking_every_lethal_cell():
    w = _world()
    t, plan = w.t, w.t._clean_plan
    m, job = t._robots[CLEANER_NAME], w.job
    x0, y0, x1, y1 = plan.grid.box
    res = 0.015
    width, height = int((x1 - x0) / res) + 2, int((y1 - y0) / res) + 2
    lmap = LethalMap(res, x0 - 0.013, y0 - 0.007, width, height, frozenset(range(width * height)))
    reach = _reach(w) + res
    robots = t._avoid_robots(m)
    tried = 0
    for k, (a, b) in enumerate(plan.lines):
        seg = (a, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
        if t._kept_place(seg) is None or t._kept_place(seg)[0] != k:
            continue
        job.avoid_seen.clear()
        t._seen_note(m, job, seg, lmap)
        want = {(c, res / 2) for c in map(lmap.centre, lmap.cells)
                if point_segment_distance(c, a, b) <= reach and t._avoid_new(lmap, c)
                and (c in lmap.objects or not any(math.dist(c, q) <= r for q, r in robots))}
        assert want and job.avoid_seen[k] == want, k
        tried += 1
    assert tried >= len(plan.lines) // 2


def test_the_line_box_holds_every_cell_the_distance_check_would_keep():
    """좌표가 커도(소거 오차로 거리가 작게 셈해져도) 거리 검사가 받을 칸은 상자 안에 있다."""
    cases = [((-1e16, 0.0), (0.0, 0.0), (0.5, 0.0), 0.2),
             ((1.0, 0.0), (0.9999, 0.0), (10000000000000002.0, 0.0), 1e16),
             ((1.0, 0.0), (1.0, 0.0), (10000000000000002.0, 0.0), 1e16)]
    rng = random.Random(3)
    for scale in (1.0, 1e3, 1e8, 1e12, 1e16):
        for _ in range(300):
            a = (rng.uniform(-scale, scale), rng.uniform(-scale, scale))
            b = (a[0] + rng.uniform(-scale, scale), a[1] + rng.uniform(-scale, scale))
            t = rng.random()
            c = (a[0] + t * (b[0] - a[0]) + rng.uniform(-0.5, 0.5), a[1] + t * (b[1] - a[1]) + rng.uniform(-0.5, 0.5))
            cases.append((a, b, c, rng.uniform(0.0, 0.5)))
            far = rng.uniform(0.0, scale)  # reach도 크게: 그 거리만큼 떨어진 칸
            cases.append((a, b, (b[0] + far, b[1]), far))
    for a, b, c, reach in cases:
        x0, y0, x1, y1 = _line_box((a, b), reach)
        if point_segment_distance(c, a, b) <= reach:
            assert x0 <= c[0] <= x1 and y0 <= c[1] <= y1, (a, b, c, reach)


# ---- 기억하는 때 ----
def test_a_retried_part_blocked_by_the_object_again_is_remembered():
    w = _world()
    k, a, b, _ = _blocked_again(w)
    (kept,) = w.job.avoid_kept[k]
    assert kept.s0 < 0.30 < kept.s1 and kept.hits
    (note,) = _details(w)
    assert note.startswith(f"line {k} (") and "remembers it" in note


def test_off_remembers_nothing():
    w = _world(on=False)
    _blocked_again(w)
    assert not w.job.avoid_kept and not _details(w)


def test_a_retried_part_that_gets_cleaned_is_not_remembered():
    w = _world()
    *_, idx = _retry_ready(w)
    line = w.moves("follow_path")[-1]
    w.pos[CLEANER_NAME] = (line.x, line.y)
    _feed(w, [])  # 상자를 치웠다
    w.step()
    w.finish(line.goal_id)
    assert idx in w.job.done and not w.events("CLEAN_SKIPPED")
    assert not w.job.avoid_kept and not _details(w)


def test_a_retried_part_given_up_for_a_transport_is_not_remembered():
    w = _world()
    *_, idx = _retry_ready(w)
    m = w.t._robots[CLEANER_NAME]
    for _ in range(w.params.clean_defer_limit + 1):
        w.t._clean_defer(m, w.job, idx, "Q1 is held by pode1")
    w.out += w.t.take_output()
    assert w.events("CLEAN_SKIPPED") and not w.job.avoid_kept


def test_lethal_cells_around_another_robot_are_not_remembered():
    w = _world(starts={CLEANER_NAME: "P-1", "pode1": "P-3"})
    k, a, b, rect, idx = _retry_ready(w)
    w.pos["pode1"] = w.at(a, b, 0.30)  # 상자 자리의 칸은 이제 그 로봇의 몸이다
    w.report("pode1")
    w.pos[CLEANER_NAME] = w.job.avoid_retry[idx][1]
    _feed(w, [rect])
    w.step()
    assert not w.job.avoid_kept


def _retry_leg_fails(w, k, seg, obstacle=None):
    """줄 k의 seg를 다시 보내러 가는 다리가 실패했다. 로봇은 출발점에 서 있다."""
    m, job = w.t._robots[CLEANER_NAME], w.job
    _idle(w)
    idx = len(job.segs)
    job.segs.append(seg)
    job.avoid_retry[idx] = (k, *seg)
    w.pos[CLEANER_NAME] = w.t._clean_plan.start
    w.report(obstacle=obstacle)
    job.detour = Detour(idx, seg[0], seg[0], 0.0, 0.0, avoid=True, hit=(0.0, 0.0))
    assert w.t._avoid_failed(m, job, Leg(DETOUR, "x", tuple(seg), (), None, idx), "NAV_ABORTED")
    w.out += w.t.take_output()


def test_a_failed_go_around_remembers_only_where_the_object_is():
    # 길을 무엇이 닫았는지 모르면(주차한 운반 로봇일 수 있다) 물체가 걸린 부분만 기억한다
    w = _world(clean_nav2_avoid=True)
    k, a, b, _ = w.to_line()
    _feed(w, [_box(w.at(a, b, 0.30))])
    _retry_leg_fails(w, k, (w.at(a, b, 0.05), b))
    (kept,) = w.job.avoid_kept[k]
    assert 0.10 < kept.s0 < 0.26 and 0.34 < kept.s1 < 0.50


def test_a_failed_go_around_to_a_part_without_the_object_is_not_remembered():
    w = _world(clean_nav2_avoid=True)
    k, a, b, _ = w.to_line()
    _feed(w, [_box(w.at(a, b, 0.10))])
    _retry_leg_fails(w, k, (w.at(a, b, 0.40), b))
    assert w.events("CLEAN_SKIPPED") and not w.job.avoid_kept


def test_a_go_around_stopped_beside_a_seen_object_does_not_remember_a_part_without_it():
    # 눈앞의 물체만으로는 길이 있고 주차한 운반 로봇이 함께 닫았을 수 있다
    w = _world(clean_nav2_avoid=True)
    k, a, b, _ = w.to_line()
    c = w.at(a, b, 0.10)
    _feed(w, [_box(c)])
    _retry_leg_fails(w, k, (w.at(a, b, 0.40), b), obstacle=(*c, "unknown"))
    assert w.events("CLEAN_SKIPPED") and not w.job.avoid_kept


def test_the_remembered_ends_are_clear_of_the_object():
    w = _world()
    k, a, b, rect = _blocked_again(w)
    m, (kept,) = w.t._robots[CLEANER_NAME], w.job.avoid_kept[k]
    reach = w.params.footprint_radius_m + w.params.clean_avoid_margin_m
    for s in (kept.s0, kept.s1):
        assert w.t._avoid_lethal(m, w.t._avoid_map(m), w.at(a, b, s), reach) is None


# ---- 자르기 ----
def _split(w, k, kept, seg=None):
    w.job.avoid_kept = {k: [Kept(*g, ((0.0, 0.0),)) for g in kept]}
    _feed(w, [], walls=False)  # 빈 비용 지도: 구간 끝을 더 물리지 않는다
    return w.t._kept_split(w.t._robots[CLEANER_NAME], w.job, seg or w.t._clean_plan.lines[k])


def test_a_line_is_split_around_the_remembered_parts():
    w = _world()
    k = max(range(14), key=lambda i: math.dist(*w.t._clean_plan.lines[i]))
    a, b = w.t._clean_plan.lines[k]
    span = math.dist(a, b)

    def lengths(parts):
        return [pytest.approx((math.dist(a, p), math.dist(a, q))) for p, q in parts]

    assert _split(w, k, []) == ([(a, b)], [])
    parts, gone = _split(w, k, [(0.2, 0.3)])
    assert [(0.0, 0.2), (0.3, span)] == lengths(parts) and [(0.2, 0.3)] == lengths(gone)
    assert [(0.0, 0.1), (0.2, 0.3), (0.4, span)] == lengths(_split(w, k, [(0.1, 0.2), (0.3, 0.4)])[0])
    assert [(0.3, span)] == lengths(_split(w, k, [(0.0, 0.3)])[0])
    assert [(0.0, 0.3)] == lengths(_split(w, k, [(0.3, span)])[0])
    assert _split(w, k, [(0.0, span)])[0] == []
    part = (w.at(a, b, 0.25), b)  # 줄의 일부(지난 바퀴의 빈틈 등)도 같은 줄로 본다
    assert [(0.3, span)] == lengths(_split(w, k, [(0.2, 0.3)], part)[0])
    other = w.t._clean_plan.lines[k - 1]
    assert _split(w, k, [(0.0, span)], other) == ([other], [])


# ---- 다음 바퀴 ----
def test_the_next_lap_stops_short_of_the_part_and_goes_on_beyond_it():
    w = _world()
    k, a, b, rect = _blocked_again(w)
    (kept,) = w.job.avoid_kept[k]
    out = _next_lap(w, [rect], k)
    first = w.moves("follow_path")[-1]
    assert w.job.leg.kind == LINE and math.dist(a, (first.x, first.y)) == pytest.approx(kept.s0)
    assert any("skips the remembered part in lap 2" in d for d in _details(w)) and "CLEAN_AVOID_STOP" not in _codes(out)
    # 앞부분을 다 닦을 때까지 멈추지 않는다
    n = len(w.out)
    for s in (kept.s0 / 2, kept.s0):
        w.pos[CLEANER_NAME] = w.at(a, b, s)
        _feed(w, [rect])
        w.step()
    w.finish(first.goal_id)
    _feed(w, [rect])
    w.step()
    # 구간 끝까지는 지금 우회(Nav2 goal 하나)로 간다
    nav = w.moves("nav_goal")[-1]
    assert w.job.leg.kind == DETOUR and math.dist(a, (nav.x, nav.y)) == pytest.approx(kept.s1, abs=0.03)
    w.pos[CLEANER_NAME] = (nav.x, nav.y)
    _feed(w, [rect])
    w.step()
    w.finish(nav.goal_id)
    _feed(w, [rect])
    w.step()
    rest = w.moves("follow_path")[-1]
    assert w.job.leg.kind == LINE and (rest.x, rest.y) == pytest.approx(b)
    w.pos[CLEANER_NAME] = b
    _feed(w, [rect])
    w.step()
    w.finish(rest.goal_id)
    w.step()
    assert not {"CLEAN_AVOID_STOP", "CLEAN_AVOID_RETRY", "CLEAN_AVOID_GAP"} & set(_codes(w.out[n:]))


def test_the_part_is_crossed_by_a_goal_even_without_a_costmap():
    w = _world(clean_nav2_avoid=True)
    k, a, b, _ = w.to_line()
    kept = Kept(0.2, 0.40, (w.at(a, b, 0.30),))
    w.job.avoid_kept = {k: [kept]}
    w.now += w.params.clean_avoid_map_age_s + 1.0  # 비용 지도가 낡았다
    _next_lap(w, None, k)
    first = w.moves("follow_path")[-1]
    w.pos[CLEANER_NAME] = (first.x, first.y)
    w.step()
    w.finish(first.goal_id)
    w.step()
    nav = w.moves("nav_goal")[-1]
    # 지도가 없으면 구간 끝에서 몸 반지름 + 여유만큼 더 물러난다
    assert math.dist(a, (first.x, first.y)) == pytest.approx(kept.s0 - _reach(w), abs=1e-6)
    assert w.job.leg.kind == DETOUR and math.dist(a, (nav.x, nav.y)) == pytest.approx(kept.s1 + _reach(w))


def test_a_line_wholly_inside_is_left_out():
    w = _world()
    k, a, b, rect = _blocked_again(w)
    w.job.avoid_kept = {k: [Kept(0.0, math.dist(a, b), (w.at(a, b, 0.30),))]}
    other = next(i for i in range(14) if i != k)
    _next_lap(w, [], k, other)
    assert w.job.leg.line == other and k not in w.job.queue


def test_a_refused_strip_gives_the_rest_up_without_going_to_the_object():
    w = _world()
    k, a, b, rect = _blocked_again(w)
    w.t._strip_refusal = lambda strip, half: "the detour strip touches the keepout"
    _next_lap(w, [rect], k)
    first = w.moves("follow_path")[-1]
    w.pos[CLEANER_NAME] = (first.x, first.y)
    w.step()
    n = len(w.out)
    w.finish(first.goal_id)
    _feed(w, [rect])
    w.step()
    codes = _codes(w.out[n:])
    assert "CLEAN_AVOID_STOP" not in codes and codes.count("CLEAN_AVOID_GAP") == 1


def test_a_skipped_rest_comes_back_as_its_own_line():
    w = _world()
    k, *_, rect = _blocked_again(w)
    _next_lap(w, [rect], k)
    (rest,) = w.job.queue
    assert rest >= 14 and w.t._avoid_line_no(w.job, rest) == k
    _idle(w)
    w.job.skipped, w.job.gaps = [rest], []
    w.t._clean_carry_lap(w.t._robots[CLEANER_NAME], w.job, w.now)
    assert len(w.job.segs) == 14 and w.job.queue[0] == k


def test_a_skipped_rest_of_a_gap_line_keeps_its_own_interval():
    # 지난 바퀴에서 넘어온 빈틈 줄은 계획 줄과 달리 다시 만들 수 없다: 포기한 뒷부분 그대로 넘긴다
    w = _world()
    k = max(range(14), key=lambda i: math.dist(*w.t._clean_plan.lines[i]))
    a, b = w.t._clean_plan.lines[k]
    m, job = w.t._robots[CLEANER_NAME], w.job
    job.segs = [*w.t._clean_plan.lines, (a, b)]
    job.queue, job.waiting = [14], []
    job.avoid_kept, job.avoid_cut_due = {k: [Kept(0.2, 0.3, (w.at(a, b, 0.25),))]}, True
    w.t._avoid_cut(m, job)
    front, rest = job.queue
    back = job.segs[rest]
    job.done, job.skipped, job.gaps = [front], [rest], []
    w.t._clean_carry_lap(m, job, w.now)
    assert job.segs[14:] == [back]


# ---- 잘린 줄의 끝 · 시작은 물체에서 몸 반지름 + 여유 밖이다 ----
# 12-16 실물 na6 줄 8: 관제가 받은 비용 지도에서 물체 둘레 칸만 뽑은 것(첫 칸 번호, 칸 수).
# SEEN 1바퀴째 멈춘 때, EAST 다시 시도가 막힌 때(동쪽 면만), LATER 2바퀴째 goal을 보낸 때(바닥 칸에는 동쪽 면만)
SEEN = [(13554, 1), (13557, 1), (13561, 1), (13782, 1), (13784, 1), (13788, 1), (14010, 1), (14012, 1), (14014, 1),
        (14016, 2), (14238, 1), (14240, 1), (14242, 1), (14244, 1), (14466, 1), (14468, 1), (14470, 1), (14472, 1),
        (14694, 1), (14696, 2), (14699, 2), (14921, 2), (14924, 1), (14926, 3), (15150, 1), (15152, 1), (15154, 3),
        (15377, 1), (15380, 1), (15382, 3), (15605, 1), (15608, 1), (15610, 3), (15838, 2), (16066, 1)]
EAST = [(14016, 2), (14244, 2), (14472, 2), (14700, 1), (14928, 1), (15156, 1), (15384, 1), (15612, 1), (15840, 1),
        (16069, 1)]
LATER = [(13783, 3), (13787, 4), (14011, 3), (14015, 3), (14238, 4), (14243, 3), (14466, 4), (14471, 3), (14696, 2),
         (14699, 3), (14927, 3), (15156, 2), (15384, 2), (15612, 1), (15840, 1), (16068, 1)]


def _real(runs, at=0.0):
    return LethalMap.from_runs(0.01, -0.15, -0.15, 228, 128, runs, at)


def _clear(w, q, cells):
    return min(math.dist(q, c) for c in cells) > _reach(w)


def _cells(*maps):
    return [lm.centre(i) for lm in maps for i in lm.cells]


def test_na6_line_8_goes_on_clear_of_the_face_seen_only_in_the_first_lap():
    w = _world(clean_nav2_avoid=True)
    w.to_line(8)
    m, job = w.t._robots[CLEANER_NAME], w.job
    w.t.on_costmap(CLEANER_NAME, _real(SEEN, w.now))
    w.step()
    nav = w.moves("nav_goal")[-1]
    assert nav.x == pytest.approx(0.735, abs=0.01)  # 1바퀴 돌아가기가 고른 자리
    # 바퀴 끝 다시 시도: 물체 동쪽에서 막혔고 지도에는 동쪽 면만 있다
    _idle(w)
    idx, gap = len(job.segs), ((1.025, 0.5375), (0.80, 0.5375))
    job.segs.append(gap)
    job.avoid_retry[idx] = (8, *gap)
    w.pos[CLEANER_NAME] = (1.0641, 0.5479)
    w.report()
    w.t.on_costmap(CLEANER_NAME, _real(EAST, w.now))
    w.t._avoid_give_up(m, job, idx, "lethal ahead", (0.945, 0.555))
    assert job.avoid_kept[8]
    w.t.on_costmap(CLEANER_NAME, _real(LATER, w.now))
    _next_lap(w, None, 8)
    first = w.moves("follow_path")[-1]
    w.pos[CLEANER_NAME] = (first.x, first.y)
    w.t.on_costmap(CLEANER_NAME, _real(LATER, w.now))
    w.step()
    w.finish(first.goal_id)
    w.t.on_costmap(CLEANER_NAME, _real(LATER, w.now))
    w.step()
    nav = w.moves("nav_goal")[-1]
    assert w.job.leg.kind == DETOUR
    cells = _cells(_real(SEEN), _real(EAST), _real(LATER))
    assert _clear(w, (first.x, first.y), cells) and _clear(w, (nav.x, nav.y), cells)
    assert 0.6625 < nav.x < 0.80 < 1.0 < first.x


def test_na6_section_ends_are_clear_of_an_object_on_the_current_map():
    w = _world()
    a, b = w.t._clean_plan.lines[8]
    w.job.avoid_kept = {8: [Kept(a[0] - 1.08, a[0] - 0.80, ((0.89, 0.58),))]}
    box = _box((0.89, 0.58))
    _feed(w, [box])
    (front, rest), (gone,) = w.t._kept_split(w.t._robots[CLEANER_NAME], w.job, (a, b))
    lm = w.t._avoid_maps[CLEANER_NAME]
    cells = [c for c in _cells(lm) if box[0] <= c[0] <= box[2] and box[1] <= c[1] <= box[3]]
    assert _clear(w, front[1], cells) and _clear(w, rest[0], cells) and rest[0][0] < 0.78
    assert gone == (front[1], rest[0])


def test_the_goal_steps_back_when_the_costmap_went_stale_after_the_cut():
    w = _world(clean_nav2_avoid=True)
    k, a, b, _ = w.to_line()
    kept = Kept(0.2, 0.40, (w.at(a, b, 0.30),))
    w.job.avoid_kept = {k: [kept]}
    _next_lap(w, [], k)
    first = w.moves("follow_path")[-1]
    assert math.dist(a, (first.x, first.y)) == pytest.approx(kept.s0, abs=0.026)
    w.now += w.params.clean_avoid_map_age_s + 1.0
    w.pos[CLEANER_NAME] = (first.x, first.y)
    w.step()
    w.finish(first.goal_id)
    w.step()
    nav = w.moves("nav_goal")[-1]
    assert math.dist(a, (nav.x, nav.y)) == pytest.approx(kept.s1 + _reach(w))


def test_the_goal_without_a_costmap_is_clear_of_the_cells_seen_before():
    w = _world(clean_nav2_avoid=True)
    k, a, b, _ = w.to_line()
    kept = Kept(0.1, 0.25, (w.at(a, b, 0.18),))
    w.job.avoid_kept = {k: [kept]}
    _next_lap(w, [], k)
    first = w.moves("follow_path")[-1]
    seen = w.at(a, b, kept.s1 + _reach(w) + 0.02)  # 줄을 자른 뒤 본 칸
    w.job.avoid_seen = {k: {(seen, 0.005)}}
    w.now += w.params.clean_avoid_map_age_s + 1.0
    w.pos[CLEANER_NAME] = (first.x, first.y)
    w.step()
    w.finish(first.goal_id)
    w.step()
    nav = w.moves("nav_goal")[-1]
    assert math.dist((nav.x, nav.y), seen) > _reach(w)
    assert math.dist(a, (nav.x, nav.y)) > math.dist(a, seen)


@pytest.mark.parametrize("s0, s1", [(0.01, 0.40), (0.40, None)])
def test_a_section_blocked_up_to_the_end_of_the_line_leaves_no_piece_there(s0, s1):
    w = _world()
    k, a, b, _ = w.to_line()
    span = math.dist(a, b)
    s1 = s1 or span - 0.01
    w.job.avoid_kept = {k: [Kept(s0, s1, (w.at(a, b, 0.2),))]}
    _feed(w, [_box(a), _box(b)], walls=False)
    parts, _ = w.t._kept_split(w.t._robots[CLEANER_NAME], w.job, (a, b))
    assert len(parts) == 1 and (parts[0][0] != a if s0 < 0.1 else parts[0][1] != b)


def test_a_transport_beside_the_section_does_not_widen_the_cut():
    w = _world(starts={CLEANER_NAME: "P-1", "pode1": "P-3"})
    k, a, b, _ = w.to_line()
    w.job.avoid_kept = {k: [Kept(0.2, 0.30, (w.at(a, b, 0.25),))]}
    w.pos["pode1"] = w.at(a, b, 0.38)
    w.report("pode1")
    _feed(w, [_box(w.at(a, b, 0.38))], walls=False)
    parts, _ = w.t._kept_split(w.t._robots[CLEANER_NAME], w.job, (a, b))
    assert math.dist(a, parts[1][0]) == pytest.approx(0.30)


def test_no_clear_spot_beyond_the_section_leaves_the_rest_without_a_goal():
    w = _world(clean_nav2_avoid=True)
    k, a, b, _ = w.to_line()
    span = math.dist(a, b)
    w.job.avoid_kept = {k: [Kept(0.2, 0.40, (w.at(a, b, 0.30),))]}
    _next_lap(w, [], k)
    first = w.moves("follow_path")[-1]
    w.pos[CLEANER_NAME] = (first.x, first.y)
    walls = [_box(w.at(a, b, s / 100)) for s in range(45, int(span * 100) + 8, 4)]
    _feed(w, walls)
    w.step()
    n = len(w.out)
    w.finish(first.goal_id)
    _feed(w, walls)
    w.step()
    out = w.out[n:]
    assert "CLEAN_AVOID_GAP" in _codes(out) and any("no free spot beyond" in d for d in _details(w, "CLEAN_AVOID_GAP"))
    assert not [o for o in out if getattr(o, "target_id", "").startswith("clean_detour")]


# ---- 잊기 ----
def test_a_reinstated_cleaner_forgets():
    w = _world()
    k, *_ = _blocked_again(w)
    assert w.job.avoid_kept
    assert w.t.confirm_clear(CLEANER_NAME, list(w.t.grants.held_by(CLEANER_NAME)), "시험") is not None
    assert w.t.reinstate(CLEANER_NAME), w.t.reinstate_refusal(CLEANER_NAME)
    assert not w.job.avoid_kept
