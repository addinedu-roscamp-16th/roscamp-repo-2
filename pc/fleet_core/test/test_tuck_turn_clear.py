"""붙어 선 청소 로봇이 떠나며 제자리로 돌 때 몸이 통로 양쪽 면에 닿지 않는가.

팀 dev H4 2판: 붙어 섰다가 떠나며 돌 때 FOOTPRINT 뒤 모서리(회전 중심에서 0.0845 m)가 남쪽 진열대 면에
최대 2.0 mm 겹쳤다. 붙어 서는 틈 clean_tuck_clear_m 0.03이면 계획 자리에서도 여유가 1.5 mm뿐이다.

기하: 계획이 쓰는 site 기하. 지도 bounds와 shelves · sim_shelves를 합친 사각형(cleaning.CleanPlan.solids와
같다). 첫 시험은 tuck.plan이 보는 통로 양쪽 면(tuck.faces, AISLE_LOOK_M)만, 둘째 시험은 진열대 끝과 통로 끝 벽
(통로 방향의 면)까지 모든 벽 · 사각형을 본다.
지도는 청소 계획(CleanPlan)이 서고 붙어 설 자리가 나는 v7과 d2_shelf다. d2는 붙어 설 자리가 없고,
c · d는 HALL 구역이 없어 청소 계획이 서지 않는다.
"""
import math

import pytest
from fleet_core import tuck
from fleet_core.common.params import DEFAULT_PARAMS, load_params
from fleet_core.coverage import FOOTPRINT, Params
from fleet_core.fleet_map import load_fleet_map

LAYOUTS = ("v7", "d2_shelf")
RADIUS = Params().robot_radius_m  # cleaning.py가 tuck.plan에 넘기는 plan.params.robot_radius_m
PARAMS = {"sim": DEFAULT_PARAMS, "real": DEFAULT_PARAMS.with_name("fleet_params_real.yaml")}
TURN_CLEAR_M = 0.02  # 돌 때 몸과 면 사이에 남길 여유
HERE_STEP_M = 0.05  # 붙기 시작하는 자리를 이 간격으로 바닥 전체에서 고른다


def _geometry(layout):
    site = load_fleet_map(layout)
    return tuple(dict.fromkeys(tuple(r) for r in (*site.shelves, *site.sim_shelves))), site.bounds()


def _tucks(solids, box, p):
    """바닥 전체 자리 · 두 통로 방향 · 두 몸 방향에서 tuck.plan이 내는 (시작 자리, 통로 방향, 계획)."""
    for i in range(round(box[2] / HERE_STEP_M) + 1):
        for j in range(round(box[3] / HERE_STEP_M) + 1):
            here = (i * HERE_STEP_M, j * HERE_STEP_M)
            for axis, yaws in ((0, (0.0, math.pi)), (1, (math.pi / 2, -math.pi / 2))):
                for yaw in yaws:
                    t = tuck.plan(solids, box, here, yaw, axis, clear=p.clean_tuck_clear_m,
                                  radius=RADIUS, rows=p.clean_tuck_rows)
                    if t is not None:
                        yield here, axis, t


def _turn_margin(spot, faces, axis) -> float:
    """spot에서 0 ~ 359도(1도 간격)로 돌 때 FOOTPRINT 꼭짓점과 통로 양쪽 면 사이 가장 작은 거리."""
    lo, hi = faces
    worst = math.inf
    for deg in range(360):
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        for x, y in FOOTPRINT:
            across = spot[1] + s * x + c * y if axis == 0 else spot[0] + c * x - s * y
            worst = min(worst, across - lo, hi - across)
    return worst


@pytest.mark.parametrize("which", PARAMS)
@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_tucked_cleaner_turns_in_place_clear_of_both_aisle_faces(layout, which):
    p = load_params(PARAMS[which])
    solids, box = _geometry(layout)
    found = list(_tucks(solids, box, p))
    assert found
    worst = min((_turn_margin(t.spot, tuck.faces(solids, box, here, axis, tuck.AISLE_LOOK_M), axis),
                 t.spot) for here, axis, t in found)
    assert worst[0] >= TURN_CLEAR_M - 1e-9, worst



def _inside(q, poly) -> bool:
    """q가 다각형 poly 안에 있는가(반직선 교차 수)."""
    hit = False
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1], strict=True):
        if (ay > q[1]) != (by > q[1]) and q[0] < ax + (q[1] - ay) * (bx - ax) / (by - ay):
            hit = not hit
    return hit


def _seg_gap(q, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(q[0] - a[0] - t * dx, q[1] - a[1] - t * dy)


def _meet(a, b, c, d) -> bool:
    """선분 ab와 cd가 만나는가: 두 선분 사이 거리가 0인가(끝점이 닿는 것 포함)."""
    def cross(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    if cross(c, d, a) * cross(c, d, b) < 0 and cross(a, b, c) * cross(a, b, d) < 0:
        return True
    return min(_seg_gap(a, c, d), _seg_gap(b, c, d), _seg_gap(c, a, b), _seg_gap(d, a, b)) <= 1e-12


def _rect_gap(poly, rect) -> float:
    """다각형과 축 나란한 사각형 사이 거리. 겹치면 0."""
    x0, y0, x1, y1 = rect
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    sides = list(zip(corners, corners[1:] + corners[:1], strict=True))
    if (any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in poly) or any(_inside(c, poly) for c in corners)
            or any(_meet(a, b, c, d) for a, b in zip(poly, poly[1:] + poly[:1], strict=True) for c, d in sides)):
        return 0.0
    near = min(math.hypot(max(x0 - x, 0.0, x - x1), max(y0 - y, 0.0, y - y1)) for x, y in poly)
    edges = zip(poly, poly[1:] + poly[:1], strict=True)
    return min(near, min(_seg_gap(c, a, b) for a, b in edges for c in corners))


def _turn_margin_all(spot, solids, box) -> float:
    """spot에서 0 ~ 359도(1도 간격)로 돌 때 FOOTPRINT와 바깥 벽(box 네 변) · 모든 사각형 사이 가장 작은 거리.
    벽은 넘으면 음수, 사각형은 겹치면 0."""
    worst = math.inf
    for deg in range(360):
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        poly = [(spot[0] + c * x - s * y, spot[1] + s * x + c * y) for x, y in FOOTPRINT]
        worst = min(worst, *(min(x - box[0], box[2] - x, y - box[1], box[3] - y) for x, y in poly),
                    *(_rect_gap(poly, rect) for rect in solids))
    return worst


@pytest.mark.parametrize("which", PARAMS)
@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_tucked_cleaner_turns_in_place_clear_of_every_wall_and_shelf_end(layout, which):
    """통로 끝 벽 · 진열대 끝(통로 방향의 면)까지: 설 자리가 통로 끝에 가까우면 돌 때 그 벽에 닿는다."""
    p = load_params(PARAMS[which])
    solids, box = _geometry(layout)
    spots = {t.spot for _, _, t in _tucks(solids, box, p)}
    assert spots
    worst = min((_turn_margin_all(spot, solids, box), spot) for spot in spots)
    assert worst[0] >= TURN_CLEAR_M - 1e-9, worst


def test_no_tuck_where_the_turn_would_meet_the_end_wall_of_the_south_aisle():
    """v7 남쪽 통로 동쪽 끝: 붙어 설 줄에서 동쪽으로 가면 설 자리 x가 1.895, 동쪽 벽(1.98)까지 돌 때 0.5 mm뿐이다.
    그 자리는 버리고, 벽에서 먼 자리는 그대로 붙는다."""
    p = load_params()
    solids, box = _geometry("v7")
    line = 0.364 - p.clean_tuck_clear_m - tuck.BODY_HALF_M
    kw = {"clear": p.clean_tuck_clear_m, "radius": RADIUS, "rows": p.clean_tuck_rows}
    assert tuck.plan(solids, box, (1.845, line), 0.0, 0, **kw) is None
    t = tuck.plan(solids, box, (1.70, line), 0.0, 0, **kw)
    assert t is not None and t.spot == pytest.approx((1.75, line))
    assert _turn_margin_all(t.spot, solids, box) >= TURN_CLEAR_M

def test_the_south_aisle_still_has_a_tuck_with_the_set_gap():
    """남쪽 통로(H4 2판 자리): 틈을 넓혀도 옆에 지날 칸이 clean_tuck_rows 이상 남아 붙어 선다."""
    p = load_params()
    solids, box = _geometry("v7")
    t = tuck.plan(solids, box, (1.30, 0.2375), 0.0, 0, clear=p.clean_tuck_clear_m, radius=RADIUS,
                  rows=p.clean_tuck_rows)
    assert t is not None and t.rows >= p.clean_tuck_rows


def test_the_sim_and_real_params_tuck_with_the_same_gap():
    sim, real = (load_params(path) for path in PARAMS.values())
    assert sim.clean_tuck_clear_m == real.clean_tuck_clear_m
