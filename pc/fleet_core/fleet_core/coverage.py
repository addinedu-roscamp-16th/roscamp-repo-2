# ---- 청소 로봇 커버리지 경로: 청소 격자, boustrophedon 줄, A* 이동, 둥근 경로 검사 ----
from __future__ import annotations

import argparse
import heapq
import math
import time
import weakref
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import numpy as np
import yaml

from .fleet_map import load_fleet_map
from .fleet_map.fleet_map import DATA, TURN_RADIUS_M

# ---- 기본 파라미터 ----
GRID_M = 0.025
ROBOT_RADIUS_M = 0.083
MARGIN_M = 0.01  # 다른 구역과 keepout_extra 경계에서 두는 여유
SOLID_MARGIN_M = 0.03  # 벽과 진열대에서 두는 여유
WAY_SLACK_M = 0.02  # 이동 구간이 막힌 것 옆을 지나칠 때 더 두는 여유
NARROW_COST = 3.0  # 그 여유가 없는 칸으로 들어가는 걸음의 비용 배수
MIN_LINE_M = 0.20  # 이보다 짧은 줄은 긋지 않는다
MAX_LINE_M = 0.60  # 이보다 긴 줄은 같은 방향으로 이어지는 구간으로 나눈다
LINE_SPACING_M = 0.10
CLEAN_WIDTH_M = 0.112
SPEED_MPS = 0.12
REGION_M = 0.60  # 지도에 clean_regions가 없으면 줄 방향으로 이 폭 이하의 영역으로 나눈다
ARC_STEP_M = 0.01
HOME = "P-1"
FLOOR_ZONE = "HALL"
_SAME_M = 1e-6
_EPS = 1e-9
# ---- 가장자리 한 바퀴(계획 6-1) ----
# Nav2 local costmap 발자국(pode_nav_config nav2_params.yaml, base_footprint 틀)
FOOTPRINT = ((0.040, 0.021), (0.036, 0.031), (0.029, 0.056), (-0.029, 0.056), (-0.049, 0.049),
             (-0.071, 0.042), (-0.076, 0.037), (-0.076, -0.037), (-0.071, -0.042),
             (-0.049, -0.049), (-0.029, -0.056), (0.029, -0.056), (0.036, -0.031),
             (0.040, -0.021))
EDGE_GAP_M = 0.03  # 몸 옆과 벽 사이 목표 틈 g(FollowWall target_gap)
EDGE_CORRECTION_M = 0.02  # 쓸어 볼 때 양옆으로 넓히는 폭(FollowWall max_correction)
EDGE_MAX_M = 0.60  # 벽 한 면을 이 길이 이하의 goal로 나눈다
EDGE_DIP_M = 0.08  # 재연결 점에서 가장자리 선까지 비스듬히 드나드는 길이(줄 방향, 약 33도)
MIN_EDGE_M = 0.20  # 이보다 짧은 가장자리 다리는 만들지 않는다
EDGE_JOIN_M = 0.06  # 재연결 점(청소 격자 빈칸)은 가장자리 선 점에서 이 안
EDGE_END_NEAR_M = 0.25  # 벽-벽 모서리에서 이 안에 끝나는 다리만 끝점을 안쪽으로 옮긴다(edge_end_in_m)
SWEEP_STEP_M = 0.005  # 다각형 쓸기 간격

Point = tuple[float, float]
Cell = tuple[int, int]  # (i, j) = (x 칸, y 칸)


@dataclass(frozen=True)
class Params:
    grid_m: float = GRID_M
    robot_radius_m: float = ROBOT_RADIUS_M
    margin_m: float = MARGIN_M
    solid_margin_m: float = SOLID_MARGIN_M
    way_slack_m: float = WAY_SLACK_M
    min_line_m: float = MIN_LINE_M
    max_line_m: float = MAX_LINE_M
    line_spacing_m: float = LINE_SPACING_M
    clean_width_m: float = CLEAN_WIDTH_M
    turn_radius_m: float = TURN_RADIUS_M
    speed_mps: float = SPEED_MPS
    region_width_m: float = REGION_M
    edge_gap_m: float = EDGE_GAP_M
    edge_correction_m: float = EDGE_CORRECTION_M
    edge_shelves: bool = False  # 진열대 둘레도 따라간다(운반 통로를 더 막아 기본 끔)
    edge_max_m: float = EDGE_MAX_M
    edge_dip_m: float = EDGE_DIP_M
    min_edge_m: float = MIN_EDGE_M
    # 0보다 크면 가장자리 다리의 벽-벽 안쪽 모서리 점을 이 반지름 원호로 보낸다(gap4 계획 8.2).
    # 0이면 꺾인 점
    edge_corner_radius_m: float = 0.0
    # 0보다 크면 벽-벽 모서리 바로 뒤에서 끝나는 다리의 끝점을 벽에서 이만큼 더 안쪽 빈칸으로 옮긴다.
    # 0이면 그대로
    edge_end_in_m: float = 0.0

    def __post_init__(self):
        if self.line_spacing_m < self.grid_m:
            raise ValueError(f"line spacing {self.line_spacing_m} m is below the grid {self.grid_m} m")


# ---- 모서리 둥글게 바꾸기: pode_fsm geometry.rounded와 같은 계산 ----
def _dedup(points: Sequence[Point]) -> list[Point]:
    out: list[Point] = []
    for p in points:
        p = (float(p[0]), float(p[1]))
        if not out or math.dist(out[-1], p) > _SAME_M:
            out.append(p)
    return out


def _corner_arc(a: Point, b: Point, c: Point, room_in: float, room_out: float,
                radius: float, step: float) -> list[Point]:
    h1 = math.atan2(b[1] - a[1], b[0] - a[0])
    h2 = math.atan2(c[1] - b[1], c[0] - b[0])
    turn = math.remainder(h2 - h1, math.tau)
    if abs(turn) < 1e-3 or abs(turn) > math.pi - 1e-3:
        return [b]
    half = math.tan(abs(turn) / 2.0)
    cut = min(radius * half, room_in, room_out)
    r = cut / half
    start = (b[0] - cut * math.cos(h1), b[1] - cut * math.sin(h1))
    side = 1.0 if turn > 0 else -1.0
    centre = (start[0] - side * r * math.sin(h1), start[1] + side * r * math.cos(h1))
    a0 = math.atan2(start[1] - centre[1], start[0] - centre[0])
    n = max(2, math.ceil(r * abs(turn) / step))
    return [(centre[0] + r * math.cos(a0 + turn * i / n),
             centre[1] + r * math.sin(a0 + turn * i / n)) for i in range(n + 1)]


def rounded(points: Sequence[Point], radius: float, step: float = ARC_STEP_M) -> list[Point]:
    pts = _dedup(points)
    if len(pts) < 3:
        return pts
    last = len(pts) - 2
    lengths = [math.dist(p, q) for p, q in pairwise(pts)]
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        room_in = lengths[i - 1] if i - 1 == 0 else lengths[i - 1] / 2.0
        room_out = lengths[i] if i == last else lengths[i] / 2.0
        arc = [pts[i]]
        if radius > 0.0:
            arc = _corner_arc(pts[i - 1], pts[i], pts[i + 1], room_in, room_out, radius, step)
        out.extend(arc)
    out.append(pts[-1])
    return _dedup(out)


def path_length(points: Sequence[Point]) -> float:
    return sum(math.dist(p, q) for p, q in pairwise(points))


# ---- 청소 격자: HALL만 바닥, 막힌 것은 (반지름 + 여유)만큼 키움. 벽과 진열대는 여유가 더 크다 ----
def _rect_distance(rect, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    dx = np.maximum(np.maximum(rect[0] - xs, 0.0), xs - rect[2])
    dy = np.maximum(np.maximum(rect[1] - ys, 0.0), ys - rect[3])
    return np.hypot(dx, dy)


def _inside(rect, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    return ((rect[0] - _EPS <= xs) & (xs <= rect[2] + _EPS)
            & (rect[1] - _EPS <= ys) & (ys <= rect[3] + _EPS))


class CleanGrid:
    def __init__(self, site, params: Params):
        self.res = params.grid_m
        self.reach = params.robot_radius_m + params.margin_m
        self.solid_reach = params.robot_radius_m + params.solid_margin_m
        x0, y0, x1, y1 = site.bounds()
        self.x0, self.y0 = x0, y0
        self.box = (x0, y0, x1, y1)
        self.w = math.ceil((x1 - x0) / self.res - _EPS)
        self.h = math.ceil((y1 - y0) / self.res - _EPS)
        self.xs = x0 + (np.arange(self.w) + 0.5) * self.res
        self.ys = y0 + (np.arange(self.h) + 0.5) * self.res
        xs, ys = np.meshgrid(self.xs, self.ys)
        # 바닥: HALL 사각형의 합
        hall = np.zeros_like(xs, dtype=bool)
        for rect in site.zones[FLOOR_ZONE].rects:
            hall |= _inside(rect, xs, ys)
        shelves = list(dict.fromkeys((*site.shelves, *site.sim_shelves)))
        soft = [rect for zone in sorted(site.zones.values(), key=lambda z: z.id)
                if zone.id != FLOOR_ZONE for rect in zone.rects]
        soft += list(site.keepout_extra)
        # (사각형, 떨어질 거리): 다른 구역과 keepout_extra는 reach, 진열대는 solid_reach
        self.blocked = (*((rect, self.reach) for rect in soft),
                        *((rect, self.solid_reach) for rect in shelves))
        self.hall_rects = tuple(site.zones[FLOOR_ZONE].rects)
        # 키운 격자: 벽과 진열대에서 solid_reach, 다른 구역과 keepout_extra에서 reach 이상
        wall = np.minimum(np.minimum(xs - x0, x1 - xs), np.minimum(ys - y0, y1 - ys))
        free = hall & (wall >= self.solid_reach - _EPS)
        for rect, need in self.blocked:
            free &= _rect_distance(rect, xs, ys) >= need - _EPS
        self.free = free
        # 넓은 칸: 막힌 것에서 way_slack만큼 더 떨어진 빈칸. 이동 구간은 이 칸을 먼저 쓴다
        self.way_slack = params.way_slack_m
        wide = free.copy()
        for rect, need in self.blocked:
            wide &= _rect_distance(rect, xs, ys) >= need + self.way_slack - _EPS
        self.wide = wide
        # 키우기 전 바닥: HALL 안이고 진열대 밖
        floor = hall & (wall > 0.0)
        for rect in shelves:
            floor &= ~_inside(rect, xs, ys)
        self.floor = floor

    # ---- 칸과 좌표 변환 ----
    def centre(self, cell: Cell) -> Point:
        return (float(self.xs[cell[0]]), float(self.ys[cell[1]]))

    def cell(self, p: Point) -> Cell | None:
        i = math.floor((p[0] - self.x0) / self.res)
        j = math.floor((p[1] - self.y0) / self.res)
        if 0 <= i < self.w and 0 <= j < self.h:
            return (i, j)
        return None

    def nearest_free(self, p: Point) -> Cell:
        js, iz = np.nonzero(self.free)
        gaps = np.hypot(self.xs[iz] - p[0], self.ys[js] - p[1])
        k = int(np.argmin(gaps))
        return (int(iz[k]), int(js[k]))


# ---- 정확한 거리 검사: 경로 선분과 벽·막힌 사각형 사이 최소 거리 ----
def _point_rect(p: Point, rect) -> float:
    return math.hypot(max(rect[0] - p[0], 0.0, p[0] - rect[2]),
                      max(rect[1] - p[1], 0.0, p[1] - rect[3]))


def _point_segment(p: Point, a: Point, b: Point) -> float:
    ux, uy = b[0] - a[0], b[1] - a[1]
    span = ux * ux + uy * uy
    t = 0.0 if span <= _EPS else min(1.0, max(0.0, ((p[0] - a[0]) * ux + (p[1] - a[1]) * uy) / span))
    return math.hypot(p[0] - a[0] - t * ux, p[1] - a[1] - t * uy)


def _clip(a: Point, b: Point, rect) -> tuple[float, float] | None:
    """선분 a→b가 사각형 안에 드는 t 구간. 안 들면 None."""
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] - rect[0]), (dx, rect[2] - a[0]),
                 (-dy, a[1] - rect[1]), (dy, rect[3] - a[1])):
        if abs(p) <= _EPS:
            if q < -_EPS:
                return None
            continue
        t = q / p
        if p < 0.0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return None
    return t0, t1


def _segment_hits_rect(a: Point, b: Point, rect) -> bool:
    return _clip(a, b, rect) is not None


def _segment_rect(a: Point, b: Point, rect) -> float:
    # 겹치지 않으면 최소 거리는 선분 끝점과 사각형, 또는 사각형 꼭짓점과 선분 사이에 있다
    if _segment_hits_rect(a, b, rect):
        return 0.0
    corners = ((rect[0], rect[1]), (rect[2], rect[1]), (rect[0], rect[3]), (rect[2], rect[3]))
    return min(_point_rect(a, rect), _point_rect(b, rect),
               *(_point_segment(c, a, b) for c in corners))


def _wall(box, p: Point) -> float:
    return min(p[0] - box[0], box[2] - p[0], p[1] - box[1], box[3] - p[1])


def _far(a: Point, b: Point, rect, reach: float) -> bool:
    """선분 a-b를 감싼 상자가 rect에서 reach보다 _SAME_M 넘게 떨어져 있는가.
    참이면 선분과 rect 사이 거리(_segment_rect)도 reach보다 크다. _SAME_M은 부동소수 오차(1e-15 m 안팎)를 덮는 여유."""
    gap = reach + _SAME_M
    return (rect[0] - max(a[0], b[0]) > gap or min(a[0], b[0]) - rect[2] > gap
            or rect[1] - max(a[1], b[1]) > gap or min(a[1], b[1]) - rect[3] > gap)


def segment_slack(grid: CleanGrid, a: Point, b: Point) -> float:
    """선분이 떨어질 거리보다 더 떨어진 만큼. 음수면 너무 가깝다."""
    # 벽 거리는 선분 위에서 끝점이 가장 작다
    return min(_wall(grid.box, a) - grid.solid_reach, _wall(grid.box, b) - grid.solid_reach,
               *(_segment_rect(a, b, rect) - need for rect, need in grid.blocked))


def _segment_clear(grid: CleanGrid, a: Point, b: Point) -> bool:
    """segment_slack(grid, a, b) >= -_EPS와 같은 답을 더 빨리 낸다: 처음 걸리는 것에서 멈추고,
    상자가 멀리 떨어진 사각형은 거리를 셈하지 않는다(_far면 그 사각형의 여유는 0보다 크다)."""
    reach = grid.solid_reach
    if _wall(grid.box, a) - reach < -_EPS or _wall(grid.box, b) - reach < -_EPS:
        return False
    return all(_far(a, b, rect, need) or _segment_rect(a, b, rect) - need >= -_EPS
               for rect, need in grid.blocked)


def _on_hall(grid: CleanGrid, a: Point, b: Point) -> bool:
    # HALL 사각형마다 선분이 드는 구간을 모아 [0, 1]을 빈틈없이 덮는지 본다
    spans = sorted(span for rect in grid.hall_rects
                   if (span := _clip(a, b, (rect[0] - _EPS, rect[1] - _EPS,
                                            rect[2] + _EPS, rect[3] + _EPS))) is not None)
    reach = 0.0
    for t0, t1 in spans:
        if t0 > reach + _EPS:
            return False
        reach = max(reach, t1)
    return reach >= 1.0 - _EPS


def path_clear(grid: CleanGrid, points: Sequence[Point]) -> bool:
    """경로의 모든 점이 HALL 안이고 막힌 것과 벽에서 떨어질 거리 이상."""
    pts = _dedup(points)
    if len(pts) == 1:
        pts = [pts[0], pts[0]]
    return all(_segment_clear(grid, a, b) and _on_hall(grid, a, b)
               for a, b in pairwise(pts))


def _passes_wide(grid: CleanGrid, a: Point, b: Point) -> bool:
    """선분이 막힌 것 옆을 지나칠 때(두 끝점보다 가까워질 때)는 way_slack만큼 더 떨어져 있는가."""
    for rect, need in grid.blocked:
        if _far(a, b, rect, need + grid.way_slack):
            continue  # 거리가 need + way_slack보다 커서 아래 조건이 참일 수 없다
        near = _segment_rect(a, b, rect)
        if near < min(need + grid.way_slack, _point_rect(a, rect), _point_rect(b, rect)) - _SAME_M:
            return False
    return True


# ---- 격자 탐색: 8방향, 모서리 자르기 없음 ----
_STEPS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


def _neighbours(free: np.ndarray, cell: Cell):
    h, w = free.shape
    i, j = cell
    for di, dj in _STEPS:
        ni, nj = i + di, j + dj
        if not (0 <= ni < w and 0 <= nj < h) or not free[nj, ni]:
            continue
        if di and dj and not (free[j, ni] and free[nj, i]):
            continue
        yield (ni, nj), math.sqrt(2.0) if di and dj else 1.0


def distances(free: np.ndarray, start: Cell) -> np.ndarray:
    """start에서 모든 칸까지 격자 거리(칸 단위). 닿지 않으면 inf."""
    dist = np.full(free.shape, math.inf)
    dist[start[1], start[0]] = 0.0
    queue = [(0.0, start)]
    while queue:
        d, cell = heapq.heappop(queue)
        if d > dist[cell[1], cell[0]]:
            continue
        for nxt, cost in _neighbours(free, cell):
            nd = d + cost
            if nd < dist[nxt[1], nxt[0]] - _EPS:
                dist[nxt[1], nxt[0]] = nd
                heapq.heappush(queue, (nd, nxt))
    return dist


def astar(free: np.ndarray, start: Cell, goal: Cell, wide: np.ndarray | None = None) -> list[Cell]:
    """wide를 주면 넓지 않은 칸으로 들어가는 걸음이 NARROW_COST배 비싸다(그 칸뿐이면 그래도 간다)."""
    def guess(c: Cell) -> float:
        dx, dy = abs(c[0] - goal[0]), abs(c[1] - goal[1])
        return max(dx, dy) + (math.sqrt(2.0) - 1.0) * min(dx, dy)

    best = {start: 0.0}
    parent: dict[Cell, Cell] = {}
    queue = [(guess(start), 0.0, start)]
    while queue:
        _, g, cell = heapq.heappop(queue)
        if cell == goal:
            path = [cell]
            while path[-1] in parent:
                path.append(parent[path[-1]])
            return path[::-1]
        if g > best[cell]:
            continue
        for nxt, cost in _neighbours(free, cell):
            if wide is not None and not wide[nxt[1], nxt[0]]:
                cost *= NARROW_COST
            ng = g + cost
            if ng < best.get(nxt, math.inf) - _EPS:
                best[nxt] = ng
                parent[nxt] = cell
                heapq.heappush(queue, (ng + guess(nxt), ng, nxt))
    raise ValueError(f"no path on the clean grid from {start} to {goal}")


# ---- 이동 구간: A* 칸 경로를 보이는 점끼리 이은 꺾은선(둥글게 바꿔도 빈칸) ----
# away: (점, 거리) 목록. 경로가 그 점들에서 그 거리 넘게 떨어진다
def _straight(pts: list[Point]) -> list[Point]:
    """같은 방향으로 한 직선 위에 놓인 가운데 점을 뺀다."""
    out = [pts[0]]
    for p, q in pairwise(pts[1:]):
        a = out[-1]
        ux, uy, vx, vy = p[0] - a[0], p[1] - a[1], q[0] - p[0], q[1] - p[1]
        if abs(ux * vy - uy * vx) > _EPS or ux * vx + uy * vy <= 0.0:
            out.append(p)
    if len(pts) > 1:
        out.append(pts[-1])
    return out


def _shorten(grid: CleanGrid, pts: list[Point], radius: float, away=(), until: float = math.inf,
             clock=time.perf_counter) -> list[Point]:
    """보이는 점끼리 이어 곧게 다듬는다. 못 다듬거나 clock()이 until을 넘기면 pts 그대로."""
    def clear(points) -> bool:
        return path_clear(grid, points) and all(
            _point_segment(q, a, b) > gap for q, gap in away for a, b in pairwise(points))

    out, i = [pts[0]], 0
    while i < len(pts) - 1:
        if until < math.inf and clock() > until:
            return pts
        j = i + 1
        for k in range(len(pts) - 1, i + 1, -1):
            if until < math.inf and clock() > until:
                return pts
            if (clear([pts[i], pts[k]]) and _passes_wide(grid, pts[i], pts[k])
                    and clear(rounded([*out, pts[k]], radius))):
                j = k
                break
        out.append(pts[j])
        i = j
    out = _straight(out)
    if clear(rounded(out, radius)):
        return out
    return pts


def transit(grid: CleanGrid, free: np.ndarray, a: Point, b: Point, radius: float,
            away=(), straighten: bool = True, kept: np.ndarray | None = None) -> list[Point]:
    """straighten=False면 A* 칸 중심을 이은 길 그대로(다듬지 않음).
    kept: _keep_away(grid, free, away)를 미리 셈한 마스크. 주면 다시 셈하지 않는다."""
    wide = grid.wide
    if kept is not None:
        free = kept
    elif away:
        free = _keep_away(grid, free, away)
    cells = astar(free, grid.cell(a), grid.cell(b), wide)
    pts = _dedup([a, *(grid.centre(c) for c in cells[1:-1]), b])
    return _shorten(grid, pts, radius, away) if straighten else pts


def _outside(grid: CleanGrid, free: np.ndarray, centre: Point, radius: float) -> np.ndarray:
    return _keep_away(grid, free, [(centre, radius)])


# CleanGrid마다 칸 중심 좌표 격자(읽기 전용). 길 찾기마다 meshgrid를 새로 만들지 않고 이것을 쓴다.
# grid 속성에 두지 않는다: vars(grid)를 담는 계획 기록(시험 기준 파일)이 바뀌지 않게
_MESHES: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _mesh(grid: CleanGrid) -> tuple[np.ndarray, np.ndarray]:
    mesh = _MESHES.get(grid)
    if mesh is None:
        xs, ys = np.meshgrid(grid.xs, grid.ys)
        xs.flags.writeable = ys.flags.writeable = False
        mesh = _MESHES[grid] = (xs, ys)
    return mesh


def _keep_away(grid: CleanGrid, free: np.ndarray, away) -> np.ndarray:
    """free에서 away의 (점, 거리)마다 그 점에서 그 거리 안인 칸을 뺀 새 마스크.
    점마다 둘레 상자(거리 + 칸 하나) 안의 칸만 셈한다. 상자 밖 칸은 한 축 거리만으로도 그 거리보다 멀어
    격자 전체를 셈해도 남는다."""
    out = free.copy()
    xs, ys = _mesh(grid)
    x0, y0, res = grid.x0, grid.y0, grid.res
    for q, gap in away:
        reach = gap + res
        # 칸 중심이 q에서 reach 안인 칸을 모두 담고 양쪽으로 한 칸 더 넓은 범위(넓으면 셈만 조금 늘고 답은 같다)
        i0 = max(0, math.floor((q[0] - reach - x0) / res) - 1)
        i1 = min(grid.w, math.floor((q[0] + reach - x0) / res) + 2)
        j0 = max(0, math.floor((q[1] - reach - y0) / res) - 1)
        j1 = min(grid.h, math.floor((q[1] + reach - y0) / res) + 2)
        if i0 < i1 and j0 < j1:
            box = (slice(j0, j1), slice(i0, i1))
            out[box] &= np.hypot(xs[box] - q[0], ys[box] - q[1]) > gap
    return out


def _nearest(grid: CleanGrid, mask: np.ndarray, p: Point) -> Cell:
    js, iz = np.nonzero(mask)
    k = int(np.argmin(np.hypot(grid.xs[iz] - p[0], grid.ys[js] - p[1])))
    return (int(iz[k]), int(js[k]))


def reached(free: np.ndarray, cell: Cell) -> np.ndarray:
    """cell에서 빈칸만 밟아 닿는 칸."""
    return np.isfinite(distances(free, cell))


def pocket(grid: CleanGrid, free: np.ndarray, start: Point, centre: Point,
           radius: float) -> np.ndarray:
    """centre에서 radius 안을 지나지 않고는 start에 닿지 못하는 빈칸. start가 그 안이면 없다.
    둘레에 걸친 칸은 중심이 안쪽일 수 있어, start 쪽은 둘레 밖 빈칸 가운데 가장 가까운 칸에서 센다.
    둘레를 지나도 start에 닿지 못하는 빈칸은 넣지 않는다."""
    left = _outside(grid, free, centre, radius)
    if math.dist(start, centre) <= radius or not left.any():
        return np.zeros_like(free)
    left &= reached(free, _nearest(grid, free, start))
    if not left.any():
        return np.zeros_like(free)
    return left & ~_reached_outside(grid, left, _nearest(grid, left, start), centre, radius)


def _reached_outside(grid: CleanGrid, left: np.ndarray, cell: Cell, centre: Point,
                     radius: float) -> np.ndarray:
    """둘레 밖 빈칸만 밟아 닿는 칸. 모서리를 끼는 대각선 걸음은 그 선분이 막힌 것에서 떨어지고
    가운데 점이 둘레 밖이면 간다(진열대 모서리와 둘레 사이 좁은 출구)."""
    seen = np.zeros_like(left)
    seen[cell[1], cell[0]] = True
    queue = [cell]
    h, w = left.shape
    while queue:
        i, j = queue.pop()
        for di, dj in _STEPS:
            ni, nj = i + di, j + dj
            if not (0 <= ni < w and 0 <= nj < h) or not left[nj, ni] or seen[nj, ni]:
                continue
            if di and dj and not (left[j, ni] and left[nj, i]):
                a, b = grid.centre((i, j)), grid.centre((ni, nj))
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                if math.dist(mid, centre) <= radius or not path_clear(grid, [a, b]):
                    continue
            seen[nj, ni] = True
            queue.append((ni, nj))
    return seen


def in_pocket(grid: CleanGrid, free: np.ndarray, shut: np.ndarray, centre: Point, radius: float,
              p: Point) -> bool:
    """p가 막다른 쪽인가: 둘레 밖 빈칸 가운데 p에 가장 가까운 칸으로 본다."""
    if not shut.any():
        return False
    i, j = _nearest(grid, _outside(grid, free, centre, radius), p)
    return bool(shut[j, i])


def _runs(row: np.ndarray) -> list[tuple[int, int]]:
    runs, start = [], None
    for i, ok in enumerate(row):
        if ok and start is None:
            start = i
        elif not ok and start is not None:
            runs.append((start, i - 1))
            start = None
    if start is not None:
        runs.append((start, len(row) - 1))
    return runs


def decompose(free: np.ndarray, jump: int | None = None) -> list[list[tuple[int, int, int]]]:
    """셀 목록. 셀은 (j, i0, i1) 칸 구간을 j 순서로 담는다.

    jump: 아래 줄과 하나씩 이어져도 구간 끝이 이만큼 넘게(칸) 바뀌면 새 셀로 나눈다.
    """
    cells: list[list[tuple[int, int, int]]] = []
    prev: list[tuple[int, int]] = []
    owner: dict[tuple[int, int], int] = {}
    for j in range(free.shape[0]):
        runs = _runs(free[j])
        mine: dict[tuple[int, int], int] = {}

        def touching(r, others):
            return [o for o in others if r[0] <= o[1] and o[0] <= r[1]]

        for run in runs:
            below = touching(run, prev)
            same = len(below) == 1 and len(touching(below[0], runs)) == 1
            if same and jump is not None:
                # 폭이 갑자기 바뀌면 고르게 고른 줄이 넓은 칸을 못 덮는다
                same = max(abs(run[0] - below[0][0]), abs(run[1] - below[0][1])) <= jump
            if same:
                index = owner[below[0]]
            else:
                index = len(cells)
                cells.append([])
            cells[index].append((j, *run))
            mine[run] = index
        prev, owner = runs, mine
    return cells


# ---- 셀마다 줄 고르기: 줄 간격 이하로 고르게. 짧은 줄은 빼고 긴 줄은 이어지는 구간으로 나눈다 ----
def cell_lines(cell: list[tuple[int, int, int]], params: Params) -> list[tuple[int, int, int]]:
    step = max(1, math.floor(params.line_spacing_m / params.grid_m + _EPS))
    j0, j1 = cell[0][0], cell[-1][0]
    span = j1 - j0
    count = math.ceil(span / step) if span else 0
    picks = sorted({j0 + math.floor(k * span / count + 0.5) for k in range(count + 1)}
                   if count else {j0})
    rows = {j: (i0, i1) for j, i0, i1 in cell}
    least = max(1, math.ceil(params.min_line_m / params.grid_m - _EPS))
    most = math.floor(params.max_line_m / params.grid_m + _EPS) if params.max_line_m > 0 else 0
    out = []
    for j in picks:
        i0, i1 = rows[j]
        if i1 - i0 < least:
            continue
        # 조각이 가장 짧은 줄보다 짧아지면 덜 나눈다
        count = max(1, min(math.ceil((i1 - i0) / most), (i1 - i0) // least)) if most else 1
        cuts = [i0 + math.floor(k * (i1 - i0) / count + 0.5) for k in range(count + 1)]
        out += [(j, a, b) for a, b in pairwise(cuts)]
    return out


# ---- 영역: 지도 clean_regions 사각형마다 빈칸 마스크. 없으면 줄 방향(x)으로 자른 띠(서쪽부터) ----
def regions(grid: CleanGrid, free: np.ndarray, params: Params, rects=()) -> list[np.ndarray]:
    if rects:
        xs, ys = np.meshgrid(grid.xs, grid.ys)
        left, out = free.copy(), []
        for rect in rects:
            out.append(left & _inside(rect, xs, ys))
            left = left & ~out[-1]
        # 어느 사각형에도 들지 않은 빈칸은 마지막 영역
        return [mask for mask in (*out, left) if mask.any()]
    cols = np.nonzero(free.any(axis=0))[0]
    if params.region_width_m <= 0 or not len(cols):
        return [free]
    i0, i1 = int(cols[0]), int(cols[-1]) + 1
    # 줄은 칸 중심을 잇는다: 영역 칸 수 - 1 칸이 region_width_m 이하
    most = math.floor(params.region_width_m / params.grid_m + _EPS) + 1
    count = max(1, math.ceil((i1 - i0) / most))
    cuts = [i0 + math.floor(k * (i1 - i0) / count + 0.5) for k in range(count + 1)]
    out = []
    for a, b in pairwise(cuts):
        mask = np.zeros_like(free)
        mask[:, a:b] = free[:, a:b]
        out.append(mask)
    return out


# ---- 다른 줄이 이미 덮는 빈칸만 덮는 줄은 짧은 것부터 뺀다 ----
def needed_lines(grid: CleanGrid, free: np.ndarray, params: Params, todo: list) -> list:
    picked = {(index, k): line for index, (_, _, picks) in enumerate(todo)
              for k, line in enumerate(picks)}
    masks = {}
    for key, (j, i0, i1) in picked.items():
        ends = [grid.centre((i0, j)), grid.centre((i1, j))]
        masks[key] = covered_by(grid, params, [ends]) & free
    times = np.zeros(free.shape, dtype=int)
    for mask in masks.values():
        times += mask
    drop = set()
    for key in sorted(picked, key=lambda key: (picked[key][2] - picked[key][1], *key)):
        if not (masks[key] & (times == 1)).any():
            times -= masks[key]
            drop.add(key)
    out = []
    for index, (region, raw, picks) in enumerate(todo):
        keep = [line for k, line in enumerate(picks) if (index, k) not in drop]
        if keep:
            out.append((region, raw, keep))
    return out


# ---- 가장자리 검사: 벽(과 따라가는 진열대)은 넓힌 다각형을 쓸어 보고, 나머지는 원 검사 ----
def body_half_width() -> float:
    return max(abs(y) for _, y in FOOTPRINT)


def _widened(correction: float) -> list[Point]:
    return [(x, y + math.copysign(correction, y)) for x, y in FOOTPRINT]


def _poses_along(pts: Sequence[Point], step: float):
    for a, b in pairwise(pts):
        span = math.dist(a, b)
        yaw = math.atan2(b[1] - a[1], b[0] - a[0])
        n = max(1, math.ceil(span / step))
        for i in range(n + 1):
            t = i / n
            yield a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), yaw


def _in_convex(p: Point, poly: Sequence[Point]) -> bool:
    signs = {math.copysign(1.0, (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]))
             for a, b in zip(poly, [*poly[1:], poly[0]], strict=True)}
    return len(signs) == 1


def _poly_hits_rect(poly: Sequence[Point], rect) -> bool:
    if any(_segment_hits_rect(a, b, rect) for a, b in zip(poly, [*poly[1:], poly[0]], strict=True)):
        return True
    return _in_convex((rect[0], rect[1]), poly)


def edge_clear(grid: CleanGrid, points: Sequence[Point], params: Params, followed=()) -> bool:
    """둥글게 바꾼 경로가 HALL 안이고, 벽과 followed 진열대에는 양옆으로 edge_correction_m 넓힌
    발자국이 닿지 않고, 그 밖의 막힌 것에서는 원 검사 거리 이상 떨어지는가."""
    pts = rounded(_dedup(points), params.turn_radius_m)
    if len(pts) == 1:
        pts = [pts[0], pts[0]]
    followed = tuple(tuple(r) for r in followed)
    circles = [(rect, need) for rect, need in grid.blocked if tuple(rect) not in followed]
    for a, b in pairwise(pts):
        if not _on_hall(grid, a, b):
            return False
        if any(_segment_rect(a, b, rect) < need - _EPS for rect, need in circles):
            return False
    poly = _widened(params.edge_correction_m)
    for x, y, yaw in _poses_along(pts, SWEEP_STEP_M):
        c, s = math.cos(yaw), math.sin(yaw)
        body = [(x + c * px - s * py, y + s * px + c * py) for px, py in poly]
        if min(_wall(grid.box, q) for q in body) < -_EPS:
            return False
        if any(_poly_hits_rect(body, rect) for rect in followed):
            return False
    return True


# ---- 가장자리 선: 벽(과 진열대) 면에서 몸 반폭 + g 떨어진 선 위 쓸 수 있는 구간 ----
def _edge_point_ok(grid: CleanGrid, p: Point, offset: float, followed, circles) -> bool:
    if not any(_inside(rect, p[0], p[1]) for rect in grid.hall_rects):
        return False
    if _wall(grid.box, p) < offset - _EPS:
        return False
    if any(_point_rect(p, rect) < offset - _EPS for rect in followed):
        return False
    return all(_point_rect(p, rect) >= need - _EPS for rect, need in circles)


def _edge_runs(grid: CleanGrid, a: Point, b: Point, ok) -> list[tuple[Point, Point]]:
    """선분 a→b 위에서 ok인 이어진 구간들(끝은 이분법으로 다듬는다)."""
    span = math.dist(a, b)
    n = max(1, math.ceil(span / SWEEP_STEP_M))

    def at(t):
        return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))

    def edge(lo, hi):
        # lo는 ok, hi는 아님(또는 반대): 경계를 좁힌다
        good = ok(at(lo))
        for _ in range(40):
            mid = (lo + hi) / 2
            if ok(at(mid)) == good:
                lo = mid
            else:
                hi = mid
        return lo

    flags = [ok(at(i / n)) for i in range(n + 1)]
    runs, start = [], None
    for i, flag in enumerate(flags):
        if flag and start is None:
            start = 0.0 if i == 0 else edge(i / n, (i - 1) / n)
        if not flag and start is not None:
            runs.append((start, edge((i - 1) / n, i / n)))
            start = None
    if start is not None:
        runs.append((start, 1.0))
    return [(at(t0), at(t1)) for t0, t1 in runs if (t1 - t0) * span > _SAME_M]


def _chains(runs: list[tuple[Point, Point]], join: float = 1e-3) -> list[list[Point]]:
    """끝이 맞닿은 구간(안쪽 모서리)을 이어 꺾은선으로."""
    left = [tuple(r) for r in runs]
    chains = []
    while left:
        chain = list(left.pop(0))
        grown = True
        while grown:
            grown = False
            for k, (p, q) in enumerate(left):
                if math.dist(chain[-1], p) <= join:
                    chain.append(q)
                elif math.dist(chain[-1], q) <= join:
                    chain.append(p)
                elif math.dist(chain[0], q) <= join:
                    chain.insert(0, p)
                elif math.dist(chain[0], p) <= join:
                    chain.insert(0, q)
                else:
                    continue
                left.pop(k)
                grown = True
                break
        chains.append(chain)
    return chains


def edge_lines(grid: CleanGrid, params: Params, shelves=()) -> list[list[Point]]:
    """벽 둘레(와 진열대 둘레) 가장자리 선 꺾은선들."""
    offset = body_half_width() + params.edge_gap_m
    followed = tuple(tuple(r) for r in shelves) if params.edge_shelves else ()
    circles = [(rect, need) for rect, need in grid.blocked if tuple(rect) not in followed]

    def ok(p):
        return _edge_point_ok(grid, p, offset, followed, circles)

    x0, y0, x1, y1 = grid.box
    sides = [((x0, y0 + offset), (x1, y0 + offset)), ((x1 - offset, y0), (x1 - offset, y1)),
             ((x1, y1 - offset), (x0, y1 - offset)), ((x0 + offset, y1), (x0 + offset, y0))]
    runs = [run for a, b in sides for run in _edge_runs(grid, a, b, ok)]
    chains = _chains(runs)
    for r0, s0, r1, s1 in followed:
        for a, b in (((r0, s0 - offset), (r1, s0 - offset)),
                     ((r1 + offset, s0), (r1 + offset, s1)),
                     ((r1, s1 + offset), (r0, s1 + offset)),
                     ((r0 - offset, s1), (r0 - offset, s0))):
            chains += [list(run) for run in _edge_runs(grid, a, b, ok)]
    return chains


def wall_corner_arcs(pts: Sequence[Point], box, offset: float, radius: float,
                     step: float = ARC_STEP_M) -> list[Point]:
    """두 바깥 벽의 가장자리 선이 만나는 안쪽 모서리 점(양 끝 점 빼고)만
    반지름 radius 원호 점들로 바꾼다. 양옆 선분이 허락하는 만큼만 쓴다
    (이웃도 모서리면 그 선분의 절반). radius 0이면 그대로."""
    pts = list(pts)
    if radius <= 0.0 or len(pts) < 3:
        return pts
    x0, y0, x1, y1 = box

    def corner(p: Point) -> bool:
        return (min(abs(p[0] - (x0 + offset)), abs(p[0] - (x1 - offset))) <= _SAME_M
                and min(abs(p[1] - (y0 + offset)), abs(p[1] - (y1 - offset))) <= _SAME_M)

    marks = [0 < i < len(pts) - 1 and corner(p) for i, p in enumerate(pts)]
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        if not marks[i]:
            out.append(pts[i])
            continue
        room_in = math.dist(pts[i - 1], pts[i]) / (2.0 if marks[i - 1] else 1.0)
        room_out = math.dist(pts[i], pts[i + 1]) / (2.0 if marks[i + 1] else 1.0)
        out.extend(_corner_arc(pts[i - 1], pts[i], pts[i + 1], room_in, room_out, radius, step))
    out.append(pts[-1])
    return _dedup(out)


# ---- 가장자리 다리: 재연결 점(빈칸) → 비스듬히 선으로 → 선을 따라 → 비스듬히 다음 재연결 점 ----
def _cumulative(chain: list[Point]) -> list[float]:
    out = [0.0]
    for p, q in pairwise(chain):
        out.append(out[-1] + math.dist(p, q))
    return out


def _point_at(chain: list[Point], cum: list[float], s: float) -> Point:
    s = min(max(s, 0.0), cum[-1])
    for (p, q), c0, c1 in zip(pairwise(chain), cum, cum[1:], strict=False):
        if s <= c1 + _EPS:
            t = 0.0 if c1 - c0 <= _EPS else (s - c0) / (c1 - c0)
            return (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]))
    return chain[-1]


def _joins(grid: CleanGrid, free: np.ndarray, chain, cum, step: float) -> dict[float, Point]:
    """가장자리 선 위 위치마다 EDGE_JOIN_M 안의 가장 가까운 빈칸 중심."""
    js, iz = np.nonzero(free)
    xs, ys = grid.xs[iz], grid.ys[js]
    out = {}
    n = max(1, math.floor(cum[-1] / step + _EPS))
    for k in range(n + 1):
        s = min(k * step, cum[-1])
        p = _point_at(chain, cum, s)
        gaps = np.hypot(xs - p[0], ys - p[1])
        best = int(np.argmin(gaps))
        if gaps[best] <= EDGE_JOIN_M + _EPS:
            out[s] = (float(xs[best]), float(ys[best]))
    return out


def _splits(cum: list[float], lo: float, hi: float, params: Params) -> list[float]:
    """꺾은선의 곧은 부분마다 edge_max_m 이하로 고르게 나눈 위치(lo~hi 안)."""
    out = [lo]
    for c0, c1 in pairwise(cum):
        a, b = max(c0, lo), min(c1, hi)
        if b - a <= _EPS or params.edge_max_m <= 0:
            continue
        count = math.ceil((b - a) / params.edge_max_m - _EPS)
        out += [a + (b - a) * k / count for k in range(1, count)]
    out.append(hi)
    return sorted(set(out))


def edge_legs(grid: CleanGrid, free: np.ndarray, params: Params, shelves=()) -> tuple[list, list]:
    """(검사를 통과한 다리 [(점들, 거꾸로도 되는가)], 버린 것 [까닭])."""
    followed = tuple(tuple(r) for r in shelves) if params.edge_shelves else ()
    legs, dropped = [], []
    step = grid.res / 2
    for chain in edge_lines(grid, params, shelves):
        cum = _cumulative(chain)
        joins = _joins(grid, free, chain, cum, step)
        if not joins:
            dropped.append(f"no free cell near the edge {chain[0]}-{chain[-1]}")
            continue
        spots = sorted(joins)
        cuts = [min(spots, key=lambda s, c=c: abs(s - c))
                for c in _splits(cum, spots[0], spots[-1], params)]
        cuts = sorted(set(cuts))
        # 짧은 조각이 생기는 자름 자리는 빼서 이웃과 합친다
        kept = [cuts[0]]
        for c in cuts[1:-1]:
            if c - kept[-1] >= params.min_edge_m and cuts[-1] - c >= params.min_edge_m:
                kept.append(c)
        kept.append(cuts[-1])
        for a, b in pairwise(kept):
            if b - a < max(params.min_edge_m, 2 * params.edge_dip_m) - _EPS:
                dropped.append(f"edge piece {a:.3f}-{b:.3f} m is too short")
                continue
            inner = [p for p, c in zip(chain, cum, strict=True)
                     if a + params.edge_dip_m < c < b - params.edge_dip_m]
            pts = _dedup([joins[a], _point_at(chain, cum, a + params.edge_dip_m), *inner,
                          _point_at(chain, cum, b - params.edge_dip_m), joins[b]])
            pts = wall_corner_arcs(pts, grid.box, body_half_width() + params.edge_gap_m,
                                   params.edge_corner_radius_m)
            if not edge_clear(grid, pts, params, followed):
                dropped.append(f"edge leg {pts[0]}-{pts[-1]} fails the sweep")
                continue
            legs.append((pts, edge_clear(grid, pts[::-1], params, followed)))
    return legs, dropped


def _end_inside(grid: CleanGrid, free: np.ndarray, pts: list[Point], params: Params,
                followed) -> list[Point]:
    """벽-벽 모서리를 지나 곧 끝나는 다리면 끝점을 마지막 벽에서 edge_end_in_m 더 안쪽 빈칸으로 바꾼다.
    모서리를 나온 넘침을 안쪽으로 들어가며 받고, 벽에서 떨어진 자리에서 돌게 한다. 쓸기 검사를 못 지나면 그대로."""
    if params.edge_end_in_m <= 0.0 or len(pts) < 3:
        return pts
    offset = body_half_width() + params.edge_gap_m
    x0, y0, x1, y1 = grid.box
    leave, end = pts[-2], pts[-1]
    for axis, sides in ((0, (x0 + offset, x1 - offset)), (1, (y0 + offset, y1 - offset))):
        other = (y0 + offset, y1 - offset) if axis == 0 else (x0 + offset, x1 - offset)
        for side, inward in zip(sides, (1.0, -1.0), strict=True):
            if abs(leave[axis] - side) > _SAME_M:
                continue
            # 앞쪽에서 옆 벽의 선을 탔고, 그 모서리가 벽 선을 떠나는 점에서 가까운가
            if not any(abs(p[1 - axis] - line) <= _SAME_M and abs(leave[1 - axis] - line) <= EDGE_END_NEAR_M
                       for line in other for p in pts[1:-2]):
                continue
            want = list(end)
            want[axis] += inward * params.edge_end_in_m
            js, iz = np.nonzero(free)
            best = int(np.argmin(np.hypot(grid.xs[iz] - want[0], grid.ys[js] - want[1])))
            moved = [*pts[:-1], (float(grid.xs[iz[best]]), float(grid.ys[js[best]]))]
            if edge_clear(grid, moved, params, followed):
                return moved
    return pts


def _order_edges(grid: CleanGrid, free: np.ndarray, legs, here: Point,
                 params: Params, followed=()) -> tuple[list, list]:
    """here에서 시작해 가장 가까운 다리 끝부터(거꾸로도 되면 양 끝 중) 차례로. (다리, 이동 구간)."""
    radius = params.turn_radius_m
    left = list(range(len(legs)))
    edges, transits = [], []
    name = "lines"
    while left:
        dist = distances(free, grid.cell(here))
        best = None
        for k in left:
            pts, both = legs[k]
            for flip in ((False, True) if both else (False,)):
                start = pts[-1] if flip else pts[0]
                c = grid.cell(start)
                key = (round(float(dist[c[1], c[0]]), 6), k, flip)
                if best is None or key < best:
                    best = key
        _, k, flip = best
        left.remove(k)
        pts = legs[k][0][::-1] if flip else list(legs[k][0])
        pts = _end_inside(grid, free, pts, params, followed)
        transits.append((name, f"edge {len(edges)}", transit(grid, free, here, pts[0], radius)))
        edges.append(pts)
        here, name = pts[-1], f"edge {len(edges) - 1}"
    return edges, transits


# ---- 계획: 영역 순서, 줄 순서와 방향, 이동 구간, 집 자리 왕복 ----
@dataclass
class Plan:
    params: Params
    grid: CleanGrid
    home: Point
    start: Point
    home_moved: bool
    unreachable_cells: int
    cells: list[dict]
    lines: list[tuple[Point, Point, int]]
    transits: list[tuple[str, str, list[Point]]]
    # 가장자리 한 바퀴: 줄 다음에 차례로 도는 다리, 그 사이 이동(마지막은 집으로), 버린 것
    edges: list[list[Point]] = field(default_factory=list)
    edge_transits: list[tuple[str, str, list[Point]]] = field(default_factory=list)
    edge_dropped: list[str] = field(default_factory=list)

    def paths(self) -> list[list[Point]]:
        """로봇이 차례로 따라가는 경로(줄과 이동 구간)."""
        out = [self.transits[0][2]]
        for k, (a, b, _) in enumerate(self.lines):
            out.append([a, b])
            out.append(self.transits[k + 1][2])
        return out

    def edge_paths(self) -> list[list[Point]]:
        """가장자리 한 바퀴를 넣은 바퀴: 줄 뒤 집으로 가지 않고 가장자리 다리를 돈 뒤 집으로."""
        if not self.edges:
            return self.paths()
        out = self.paths()[:-1]
        for k, pts in enumerate(self.edges):
            out.append(self.edge_transits[k][2])
            out.append(pts)
        out.append(self.edge_transits[-1][2])
        return out


def make_plan(site, params: Params = Params()) -> Plan:
    grid = CleanGrid(site, params)
    home = site.node_pose(HOME)
    start_cell = grid.cell(home)
    moved = start_cell is None or not grid.free[start_cell[1], start_cell[0]]
    if moved:
        start_cell = grid.nearest_free(home)
    start = grid.centre(start_cell) if moved else home
    # 집 자리에서 닿는 빈칸만 쓴다
    free = reached(grid.free, start_cell)
    unreachable = int(grid.free.sum() - free.sum())
    todo = []
    jump = max(1, math.floor(params.line_spacing_m / params.grid_m + _EPS))
    rects = getattr(site, "clean_regions", ())
    for region, mask in enumerate(regions(grid, free, params, rects)):
        for raw in decompose(mask, jump):
            lines = cell_lines(raw, params)
            if lines:
                todo.append((region, raw, lines))
    todo = needed_lines(grid, free, params, todo)
    cells, lines, transits = [], [], []
    here, here_name = start, "home"
    radius = params.turn_radius_m
    left = [(index, line) for index, (_, _, picks) in enumerate(todo) for line in picks]
    numbers: dict[int, int] = {}
    region = None
    while left:
        dist = distances(free, grid.cell(here))
        # 지금 영역의 줄을 다 쓴 뒤에 번호가 가장 앞선 남은 영역으로 간다
        # 줄은 끝이 가장 가까운 것부터, 같으면 짧은 줄부터
        if not any(todo[index][0] == region for index, _ in left):
            region = min(todo[index][0] for index, _ in left)
        mine = [item for item in left if todo[item[0]][0] == region]
        best = None
        for item in mine:
            index, (j, i0, i1) = item
            for east in (True, False):
                key = (round(float(dist[j, i0 if east else i1]), 6), i1 - i0, index, j, not east)
                if best is None or key < best[0]:
                    best = (key, item, east)
        _, item, east = best
        left.remove(item)
        index, (j, i0, i1) = item
        region, raw, picks = todo[index]
        if index not in numbers:
            numbers[index] = len(cells)
            xs = [grid.xs[i] for _, a, b in raw for i in (a, b)]
            cells.append({"id": numbers[index], "region": region,
                          "box": [min(xs), grid.ys[raw[0][0]], max(xs), grid.ys[raw[-1][0]]],
                          "lines": len(picks)})
        a, b = grid.centre((i0, j)), grid.centre((i1, j))
        if not east:
            a, b = b, a
        name = f"line {len(lines)}"
        transits.append((here_name, name, transit(grid, free, here, a, radius)))
        lines.append((a, b, numbers[index]))
        here, here_name = b, name
    transits.append((here_name, "home", transit(grid, free, here, start, radius)))
    shelves = list(dict.fromkeys((*site.shelves, *site.sim_shelves)))
    legs, dropped = edge_legs(grid, free, params, shelves)
    edges, edge_moves = _order_edges(grid, free, legs, here, params,
                                     shelves if params.edge_shelves else ())
    if edges:
        edge_moves.append((f"edge {len(edges) - 1}", "home",
                           transit(grid, free, edges[-1][-1], start, radius)))
    return Plan(params, grid, home, start, moved, unreachable, cells, lines, transits, edges,
                edge_moves, dropped)


# ---- 둥글게 바꾼 경로 검사와 커버율 ----
def rounded_problems(plan: Plan) -> list[str]:
    """둥글게 바꾼 뒤 빈칸을 벗어나는 경로. 가장자리 다리는 다각형 쓸기 검사. 비면 통과."""
    bad = []
    for k, path in enumerate([*plan.paths(), *(pts for _, _, pts in plan.edge_transits)]):
        if not path_clear(plan.grid, rounded(path, plan.params.turn_radius_m)):
            bad.append(f"path {k} comes too close or leaves HALL after rounding: {path}")
    followed = plan_followed(plan)
    for k, path in enumerate(plan.edges):
        if not edge_clear(plan.grid, path, plan.params, followed):
            bad.append(f"edge {k} fails the footprint sweep: {path}")
    return bad


def plan_followed(plan: Plan) -> tuple:
    """가장자리 다리가 다각형으로 보는 진열대(edge_shelves일 때만)."""
    if not plan.params.edge_shelves:
        return ()
    return tuple(rect for rect, need in plan.grid.blocked if need == plan.grid.solid_reach)


def covered(plan: Plan) -> np.ndarray:
    return covered_by(plan.grid, plan.params, plan.paths())


def covered_by(grid: CleanGrid, params: Params, paths) -> np.ndarray:
    """경로들을 둥글게 바꾼 뒤 청소 폭이 지나간 칸."""
    xs, ys = np.meshgrid(grid.xs, grid.ys)
    half = params.clean_width_m / 2.0
    hit = np.zeros(xs.shape, dtype=bool)
    for path in paths:
        pts = rounded(path, params.turn_radius_m)
        if len(pts) == 1:
            pts = [pts[0], pts[0]]
        for a, b in pairwise(pts):
            ux, uy = b[0] - a[0], b[1] - a[1]
            span = ux * ux + uy * uy
            t = np.zeros(xs.shape) if span <= _EPS else np.clip(
                ((xs - a[0]) * ux + (ys - a[1]) * uy) / span, 0.0, 1.0)
            hit |= np.hypot(xs - a[0] - t * ux, ys - a[1] - t * uy) <= half + _EPS
    return hit


def coverage(plan: Plan) -> tuple[float, float]:
    """(키우기 전 HALL 바닥 기준, 키운 격자 빈칸 기준) 커버율."""
    hit = covered(plan)
    grid = plan.grid
    return (float((hit & grid.floor).sum() / grid.floor.sum()),
            float((hit & grid.free).sum() / grid.free.sum()))


def edge_coverage(plan: Plan) -> float:
    """가장자리 한 바퀴를 넣은 바퀴의 HALL 바닥 기준 커버율."""
    hit = covered_by(plan.grid, plan.params, plan.edge_paths())
    return float((hit & plan.grid.floor).sum() / plan.grid.floor.sum())


# ---- 결과 파일 내용 ----
def _mm(v: float) -> float:
    return round(float(v), 3) + 0.0


def _xy(v: float) -> float:
    # 칸 중심이 0.5 mm 단위라 좌표는 0.1 mm로 저장한다
    return round(float(v), 4) + 0.0


def _pt(p: Point) -> list[float]:
    return [_xy(p[0]), _xy(p[1])]


def summary(plan: Plan) -> dict:
    radius = plan.params.turn_radius_m
    line_m = sum(math.dist(a, b) for a, b, _ in plan.lines)
    move_m = sum(path_length(rounded(pts, radius)) for _, _, pts in plan.transits)
    floor_ratio, free_ratio = coverage(plan)
    edge_m = sum(path_length(rounded(pts, radius)) for pts in plan.edges)
    edge_move_m = sum(path_length(rounded(pts, radius)) for _, _, pts in plan.edge_transits)
    home_m = path_length(rounded(plan.transits[-1][2], radius))
    edge_lap = line_m + move_m - home_m + edge_m + edge_move_m if plan.edges else line_m + move_m
    return {
        "regions": len({c["region"] for c in plan.cells}),
        "cells": len(plan.cells),
        "lines": len(plan.lines),
        "line_length_m": _mm(line_m),
        "transit_length_m": _mm(move_m),
        "lap_time_s": round((line_m + move_m) / plan.params.speed_mps, 1),
        "coverage_hall_floor": round(floor_ratio, 4),
        "coverage_clean_grid": round(free_ratio, 4),
        "unreachable_free_cells": plan.unreachable_cells,
        "edge_legs": len(plan.edges),
        "edge_length_m": _mm(edge_m),
        "edge_transit_length_m": _mm(edge_move_m),
        "lap_time_with_edge_s": round(edge_lap / plan.params.speed_mps, 1),
        "coverage_hall_floor_with_edge": round(edge_coverage(plan), 4),
    }


def to_data(plan: Plan, layout: str) -> dict:
    p = plan.params
    return {
        "layout": layout,
        "command": f"python3 -m fleet_core.coverage --layout {layout} --write",
        "params": {
            "grid_m": p.grid_m, "robot_radius_m": p.robot_radius_m, "margin_m": p.margin_m,
            "solid_margin_m": p.solid_margin_m, "min_line_m": p.min_line_m,
            "max_line_m": p.max_line_m,
            "line_spacing_m": p.line_spacing_m, "clean_width_m": p.clean_width_m,
            "turn_radius_m": p.turn_radius_m, "speed_mps": p.speed_mps,
            "region_width_m": p.region_width_m,
            "line_direction": "x",
            "edge_gap_m": p.edge_gap_m, "edge_correction_m": p.edge_correction_m,
            "edge_shelves": p.edge_shelves, "edge_max_m": p.edge_max_m,
            "edge_dip_m": p.edge_dip_m, "min_edge_m": p.min_edge_m,
        },
        "home": {"node": HOME, "pose": _pt(plan.home), "start": _pt(plan.start),
                 "moved_to_nearest_free": plan.home_moved},
        "summary": summary(plan),
        "cells": [{"id": c["id"], "region": c["region"], "box": [_xy(v) for v in c["box"]],
                   "lines": c["lines"]}
                  for c in plan.cells],
        "lines": [{"cell": cell, "start": _pt(a), "end": _pt(b)} for a, b, cell in plan.lines],
        "transits": [{"from": a, "to": b, "points": [_pt(q) for q in pts],
                      "length_m": _mm(path_length(pts))} for a, b, pts in plan.transits],
        "edges": [{"points": [_pt(q) for q in pts], "length_m": _mm(path_length(pts))}
                  for pts in plan.edges],
        "edge_transits": [{"from": a, "to": b, "points": [_pt(q) for q in pts],
                           "length_m": _mm(path_length(pts))}
                          for a, b, pts in plan.edge_transits],
        "edge_dropped": list(plan.edge_dropped),
    }


def to_yaml(plan: Plan, layout: str) -> str:
    head = (f"# 청소 로봇 커버리지 경로(배치 {layout}). 손으로 고치지 않는다.\n"
            f"# 다시 만들기: cd pc/fleet_core && python3 -m fleet_core.coverage "
            f"--layout {layout} --write\n")
    body = yaml.safe_dump(to_data(plan, layout), sort_keys=False, default_flow_style=None,
                          allow_unicode=True, width=100)
    return head + body


def data_path(layout: str) -> Path:
    return DATA / f"coverage_{layout}.yaml"


# ---- 명령줄: 요약 출력, --write면 data 파일 쓰기 ----
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Cleaner coverage path for a fleet map layout")
    parser.add_argument("--layout", default="v7")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--line-spacing", type=float, default=LINE_SPACING_M)
    args = parser.parse_args(argv)
    plan = make_plan(load_fleet_map(args.layout), Params(line_spacing_m=args.line_spacing))
    problems = rounded_problems(plan)
    print(yaml.safe_dump({"layout": args.layout, "home_moved": plan.home_moved,
                          **summary(plan)}, sort_keys=False), end="")
    for problem in problems:
        print(problem)
    if problems:
        return 1
    if args.write:
        data_path(args.layout).write_text(to_yaml(plan, args.layout), encoding="utf-8")
        print(f"wrote {data_path(args.layout)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
