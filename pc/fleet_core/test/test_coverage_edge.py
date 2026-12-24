"""가장자리 한 바퀴(계획 6-1): 벽을 따라 몸 옆이 벽에서 edge_gap_m 떨어진 선, 다각형 쓸기 검사, 재연결 점."""
import hashlib
import json
import math
from dataclasses import asdict, replace
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import yaml
from fleet_core import coverage as cov
from fleet_core.coverage import CleanGrid, Params, coverage, edge_clear, make_plan, rounded
from fleet_core.fleet_map import load_fleet_map

REPO = Path(__file__).resolve().parents[3]
NAV2 = REPO / "pode" / "pode_nav_config" / "params" / "nav2_params.yaml"
LAYOUTS = ("v7", "d2")


@pytest.fixture(scope="module", params=LAYOUTS)
def layout_plan(request):
    return request.param, make_plan(load_fleet_map(request.param))


def _offset(params: Params) -> float:
    return cov.body_half_width() + params.edge_gap_m


def _wall(box, p) -> float:
    return min(p[0] - box[0], box[2] - p[0], p[1] - box[1], box[3] - p[1])


# ---- 발자국은 Nav2 local costmap의 다각형과 같다 ----
def test_footprint_matches_the_local_costmap():
    data = yaml.safe_load(NAV2.read_text(encoding="utf-8"))
    text = data["local_costmap"]["local_costmap"]["ros__parameters"]["footprint"]
    assert [tuple(p) for p in yaml.safe_load(text)] == list(cov.FOOTPRINT)
    assert cov.body_half_width() == pytest.approx(0.056)


# ---- 가장자리 다리가 있고 모두 다각형 쓸기 검사를 통과한다 ----
def test_edge_legs_exist_and_pass_the_sweep(layout_plan):
    _, plan = layout_plan
    assert plan.edges
    for pts in plan.edges:
        assert edge_clear(plan.grid, pts, plan.params), pts
    assert cov.rounded_problems(plan) == []


# ---- 다리 양 끝은 원 검사를 통과하는 청소 격자 빈칸(제자리 회전과 재연결 자리) ----
def test_edge_legs_start_and_end_on_free_cells(layout_plan):
    _, plan = layout_plan
    free = cov.reached(plan.grid.free, plan.grid.cell(plan.start))
    for pts in plan.edges:
        for end in (pts[0], pts[-1]):
            i, j = plan.grid.cell(end)
            assert free[j, i] and cov.path_clear(plan.grid, [end]), end


# ---- 가장 벽에 붙는 곳은 몸 옆이 벽에서 목표 틈만큼(중심 0.056 + g) ----
def test_edge_runs_at_the_target_gap(layout_plan):
    _, plan = layout_plan
    want = _offset(plan.params)
    near = min(_wall(plan.grid.box, p) for pts in plan.edges for p in pts)
    assert near == pytest.approx(want, abs=1e-6)
    # 곧은 부분은 벽과 나란하다: 목표 거리에 놓인 점이 다리마다 둘 이상
    for pts in plan.edges:
        on = [p for p in pts if abs(_wall(plan.grid.box, p) - want) <= 1e-6]
        assert len(on) >= 2, pts


# ---- 지도에만 있는 경계(다른 구역, keepout_extra)와 진열대는 지금 여유를 지킨다 ----
def test_edge_keeps_the_old_margin_from_zones_and_shelves(layout_plan):
    _, plan = layout_plan
    for pts in plan.edges:
        for a, b in pairwise(rounded(pts, plan.params.turn_radius_m)):
            for rect, need in plan.grid.blocked:
                assert cov._segment_rect(a, b, rect) >= need - 1e-9, (rect, a, b)


# ---- 다리 길이: 벽을 따라 가는 부분은 edge_max_m 남짓 이하, min_edge_m 이상 ----
def test_edge_legs_are_cut_into_short_goals(layout_plan):
    _, plan = layout_plan
    p = plan.params
    for pts in plan.edges:
        span = cov.path_length(pts[1:-1])
        assert span >= p.min_edge_m - 2 * p.edge_dip_m - 1e-6
        # 모서리를 끼면 양쪽 벽 몫이 하나씩 들어간다
        assert span <= 2 * p.edge_max_m + 1e-6


# ---- 커버율: 가장자리를 더하면 HALL 바닥 기준이 오른다 ----
def test_edge_raises_hall_floor_coverage(layout_plan):
    layout, plan = layout_plan
    lanes, _ = coverage(plan)
    with_edge = cov.edge_coverage(plan)
    assert with_edge > lanes + (0.03 if layout == "v7" else 0.02)


# ---- 가장자리 파라미터는 줄과 줄 사이 이동을 바꾸지 않는다 ----
def test_edge_params_leave_the_lanes_alone():
    site = load_fleet_map("v7")
    plain = make_plan(site)
    other = make_plan(site, Params(edge_gap_m=0.04, edge_shelves=True, edge_max_m=0.4))
    assert plain.lines == other.lines and plain.transits == other.transits
    assert plain.edges != other.edges


# ---- 진열대 가장자리는 기본 끔. 켜면 진열대를 따라가는 다리가 더해진다 ----
def test_shelf_edges_are_off_by_default_and_add_legs_when_on():
    site = load_fleet_map("v7")
    plain = make_plan(site)
    shelves = make_plan(site, Params(edge_shelves=True))
    assert not Params().edge_shelves
    assert len(shelves.edges) > len(plain.edges)
    want = _offset(shelves.params)
    near = min(cov._point_rect(p, rect) for pts in shelves.edges for p in pts
               for rect in site.shelves)
    assert near == pytest.approx(want, abs=1e-6)
    for pts in shelves.edges:
        assert edge_clear(shelves.grid, pts, shelves.params, site.shelves), pts


# ---- 다각형 쓸기: 벽 가까이 곧게 가는 선 ----
def _box_site():
    zones = {"HALL": SimpleNamespace(id="HALL", rects=((0.0, 0.0, 2.0, 1.0),))}
    return SimpleNamespace(bounds=lambda: (0.0, 0.0, 2.0, 1.0), zones=zones, shelves=(),
                           sim_shelves=(), keepout_extra=())


@pytest.mark.parametrize(("gap", "correction", "ok"), [
    (0.086, 0.02, True),    # 몸 옆 0.056 + 보정 0.02 < 0.086
    (0.075, 0.02, False),   # 보정만큼 넓힌 옆이 벽을 넘는다
    (0.086, 0.04, False),   # 보정 상한이 크면 같은 선도 안 된다
    (0.060, 0.0, True),     # 보정 없이 몸 옆만이면 6 cm도 된다
])
def test_sweep_widens_the_body_by_the_correction(gap, correction, ok):
    grid = CleanGrid(_box_site(), Params())
    params = Params(edge_correction_m=correction)
    assert edge_clear(grid, [(0.5, gap), (1.5, gap)], params) is ok


def test_sweep_sees_the_rear_corner_on_a_turn():
    """벽 쪽으로 꺾는 선: 뒤 모서리(0.0845 m)가 벽에 닿는 자세를 본다."""
    grid = CleanGrid(_box_site(), Params())
    params = Params(edge_correction_m=0.0)
    assert edge_clear(grid, [(0.5, 0.2), (1.0, 0.2)], params)
    # 벽에서 0.07 m 선 위에서 곧장 벽으로 꺾으면 앞이 벽을 넘는다
    assert not edge_clear(grid, [(0.5, 0.07), (1.0, 0.07), (1.0, 0.0)], params)


# ---- 수치 기록: 새 기본값을 바꾸면 이 표도 본다 ----
def test_default_values():
    p = Params()
    assert (p.edge_gap_m, p.edge_correction_m, p.edge_shelves, p.edge_max_m, p.edge_dip_m,
            p.min_edge_m) == (0.03, 0.02, False, 0.60, 0.08, 0.20)
    assert replace(p, edge_gap_m=0.04).edge_gap_m == 0.04
    assert math.isclose(_offset(p), 0.086)


# ---- 저장된 좌표(0.1 mm)로도 가장자리 검사 통과 ----
def test_saved_edges_pass_the_sweep(layout_plan):
    layout, plan = layout_plan
    data = yaml.safe_load(cov.data_path(layout).read_text(encoding="utf-8"))
    assert len(data["edges"]) == len(plan.edges) and not data["edge_dropped"]
    for edge in data["edges"]:
        assert edge_clear(plan.grid, [tuple(p) for p in edge["points"]], plan.params)
    assert len(data["edge_transits"]) == len(plan.edges) + 1


# ---- 벽-벽 안쪽 모서리 원호(gap4 계획 8.2) ----
# 기본 0은 지금 경로 그대로, 0.12면 v7 2번 다리 모서리만 원호
V7_CORNER = (1.884, 0.096)  # 목표 4 cm 가장자리 선이 남쪽 벽에서 동쪽 벽으로 꺾는 점
# 12-10 판(목표 4 cm, 모서리 꺾인 점)이 보낸 2번 다리(mm로 반올림)
V7_GAP4_LEG2 = [(1.488, 0.138), (1.555, 0.096), (1.884, 0.096), (1.884, 0.22), (1.863, 0.288)]


@pytest.fixture(scope="module")
def v7_gap4():
    site = load_fleet_map("v7")
    return site, make_plan(site, Params(edge_gap_m=0.04))


def _mm(pts):
    return [(round(x, 3), round(y, 3)) for x, y in pts]


def test_corner_radius_is_off_by_default_and_keeps_todays_legs(v7_gap4):
    site, plan = v7_gap4
    assert Params().edge_corner_radius_m == 0.0
    assert _mm(plan.edges[2]) == V7_GAP4_LEG2
    zero = make_plan(site, Params(edge_gap_m=0.04, edge_corner_radius_m=0.0))
    assert zero.edges == plan.edges and zero.edge_transits == plan.edge_transits
    assert zero.lines == plan.lines and zero.transits == plan.transits


# ---- 원호를 끈 기본 계획은 원호를 넣기 전(a3b81e005) 계획과 정확히 같다 ----
# 기준 파일은 a3b81e005 트리의 make_plan(load_fleet_map(layout))을 아래 _plan_json으로 적은 것.
# 경로 좌표, 계획 파라미터(새 키 edge_corner_radius_m · edge_end_in_m만 뺌), 격자(배열은 sha256), 칸 나눔까지 담는다
# 팀 dev 동기화 뒤 v7 P-1은 마커 값 (0.12, 0.103)이라 v7 home만 그 값으로 고쳤다(release/demo-1214b). 나머지는 a3b81e005 그대로다
BEFORE_ARC = Path(__file__).resolve().parent / "data" / "coverage_plan_before_corner_arc.json"


def _plain(v):
    """json에 그대로 쓸 값. numpy 배열은 모양 · 형 · sha256으로 줄인다."""
    if isinstance(v, np.ndarray):
        return {"shape": list(v.shape), "dtype": str(v.dtype),
                "sha256": hashlib.sha256(np.ascontiguousarray(v).tobytes()).hexdigest()}
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, (np.integer, int)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return float(v)
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if v is None or isinstance(v, str):
        return v
    return repr(v)


def _plan_json(plan):
    params = {k: v for k, v in asdict(plan.params).items() if k not in ("edge_corner_radius_m", "edge_end_in_m")}
    out = {"home": plan.home, "start": plan.start, "lines": plan.lines, "transits": plan.transits,
           "edges": plan.edges, "edge_transits": plan.edge_transits, "edge_dropped": plan.edge_dropped,
           "params": params, "grid": dict(sorted(vars(plan.grid).items())), "cells": plan.cells,
           "home_moved": plan.home_moved, "unreachable_cells": plan.unreachable_cells}
    return json.loads(json.dumps(_plain(out)))


@pytest.mark.parametrize("layout", LAYOUTS)
def test_default_plan_is_the_plan_from_before_the_corner_arc(layout):
    want = json.loads(BEFORE_ARC.read_text(encoding="utf-8"))[layout]
    site = load_fleet_map(layout)
    assert _plan_json(make_plan(site)) == want
    assert _plan_json(make_plan(site, Params(edge_corner_radius_m=0.0))) == want
    # 기준 파일이 원호를 가려낸다: 켜면 달라진다
    assert _plan_json(make_plan(site, Params(edge_corner_radius_m=0.12)))["edges"] != want["edges"]


V7_CORNER_3CM = (1.894, 0.086)  # 배포 틈 3 cm(coverage_v7 edge_gap_m)의 가장자리 선이 꺾는 점


@pytest.mark.parametrize("gap, corner, want_near",
                         [(0.04, V7_CORNER, 0.096), (0.03, V7_CORNER_3CM, 0.086)])
def test_corner_radius_rounds_only_the_wall_wall_corner_of_leg_2(gap, corner, want_near):
    site = load_fleet_map("v7")
    plan = make_plan(site, Params(edge_gap_m=gap))
    arc = make_plan(site, Params(edge_gap_m=gap, edge_corner_radius_m=0.12))
    assert any(math.dist(p, corner) < 1e-6 for p in plan.edges[2])
    assert len(arc.edges) == len(plan.edges) == 4 and not arc.edge_dropped
    # 다른 다리, 줄, 줄 사이 이동은 그대로
    for k in (0, 1, 3):
        assert arc.edges[k] == plan.edges[k]
    assert arc.lines == plan.lines and arc.transits == plan.transits
    leg = arc.edges[2]
    assert all(math.dist(p, corner) > 1e-3 for p in leg)
    # 재연결 점과 비스듬한 점은 그대로, 사이의 모서리 점만 원호 점들로
    assert leg[:2] == plan.edges[2][:2] and leg[-2:] == plan.edges[2][-2:]
    inner = leg[2:-2]
    centre = (corner[0] - 0.12, corner[1] + 0.12)
    assert len(inner) >= 10
    assert all(math.isclose(math.dist(p, centre), 0.12, abs_tol=1e-9) for p in inner)
    assert all(math.dist(p, q) <= cov.ARC_STEP_M + 1e-9 for p, q in pairwise(inner))
    # 원호는 두 가장자리 선에 접한다: 끝은 남쪽 선 위, 동쪽 선 위
    assert inner[0] == pytest.approx((corner[0] - 0.12, corner[1]), abs=1e-9)
    assert inner[-1] == pytest.approx((corner[0], corner[1] + 0.12), abs=1e-9)
    # 바깥 벽에 가장 가까운 점은 몸 중심 0.056 + 틈(헤드리스 0.096 · 0.086 m, ±1 mm)
    near = min(_wall(arc.grid.box, p) for pts in arc.edges for p in pts)
    assert near == pytest.approx(want_near, abs=1e-3)
    assert min(_wall(arc.grid.box, p) for p in leg) == pytest.approx(want_near, abs=1e-3)
    assert edge_clear(arc.grid, leg, arc.params) and cov.rounded_problems(arc) == []


def test_corner_arc_leaves_shelf_corners_alone():
    site = load_fleet_map("v7")
    plain = make_plan(site, Params(edge_gap_m=0.04, edge_shelves=True))
    arc = make_plan(site, Params(edge_gap_m=0.04, edge_shelves=True, edge_corner_radius_m=0.12))
    changed = [k for k, (p, q) in enumerate(zip(plain.edges, arc.edges, strict=True)) if p != q]
    assert len(arc.edges) == len(plain.edges)
    # 바뀐 다리는 모두 바깥 벽 두 면에 닿는 모서리 점을 가졌던 다리다
    offset = _offset(plain.params)
    x0, y0, x1, y1 = plain.grid.box

    def wall_corner(p):
        return (min(abs(p[0] - x0 - offset), abs(x1 - offset - p[0])) < 1e-6
                and min(abs(p[1] - y0 - offset), abs(y1 - offset - p[1])) < 1e-6)

    assert changed
    for k in changed:
        assert any(wall_corner(p) for p in plain.edges[k][1:-1])
    for k in set(range(len(plain.edges))) - set(changed):
        assert not any(wall_corner(p) for p in plain.edges[k][1:-1])


def test_wall_corner_arcs_use_only_the_room_the_segments_give():
    box, offset = (0.0, 0.0, 2.0, 1.0), 0.096
    corner = (2.0 - offset, offset)
    # 북쪽 선분이 0.05 m뿐이면 반지름도 0.05 m까지만
    pts = [(1.5, 0.2), (1.6, offset), corner, (corner[0], offset + 0.05), (1.8, 0.3)]
    out = cov.wall_corner_arcs(pts, box, offset, 0.12)
    assert out[:2] == pts[:2] and out[-2:] == pts[-2:]
    arc = out[2:-2]
    centre = (corner[0] - 0.05, offset + 0.05)
    assert all(math.isclose(math.dist(p, centre), 0.05, abs_tol=1e-9) for p in arc)
    # 한 벽에만 붙은 점(선 위의 꺾임 아닌 점)과 반지름 0은 그대로
    flat = [(1.0, 0.3), (1.2, offset), (1.5, offset), (1.6, 0.3)]
    assert cov.wall_corner_arcs(flat, box, offset, 0.12) == flat
    assert cov.wall_corner_arcs(pts, box, offset, 0.0) == pts
