# ---- 지도 검사: 여유 거리, 선반 끝, 경로 도달성 ----
from __future__ import annotations

import math
from itertools import pairwise

from .geometry import EPS, point_rect_distance, segment_rect_distance, wall_gap
from .graph import shortest_path
from .model import NAV_GOAL, RETREAT, SHARED, WAIT, FleetMapError


# ---- 벽과 선반에서 떨어진 거리 검사 ----
def check_clearance(site, clearance: float) -> None:
    for node in site.nodes.values():
        gap = wall_gap(site.bounds(), node.x, node.y)
        if gap < clearance:
            raise FleetMapError(f"node {node.id} is {gap:.3f} m from a wall, needs {clearance}")
        for shelf in site.shelves:
            gap = point_rect_distance(shelf, node.x, node.y)
            if gap < clearance:
                raise FleetMapError(
                    f"node {node.id} is {gap:.3f} m from the shelf {shelf}, needs {clearance}")
    for edge in site.edges():
        if edge.mode == NAV_GOAL:
            continue
        for shelf in site.shelves:
            gap = min(segment_rect_distance(a, b, shelf) for a, b in pairwise(edge.points))
            if gap < clearance:
                raise FleetMapError(f"path {edge.path} from {edge.a} to {edge.b} passes "
                                    f"{gap:.3f} m from the shelf {shelf}, needs {clearance}")


# ---- 경로가 선반 끝을 도는지 판단 ----
def _rounds_the_end(a, b, shelf) -> bool:
    x0, y0, x1, y1 = shelf
    axis, low, high = _axis(shelf)
    middle = (y0 + y1) / 2 if axis == 0 else (x0 + x1) / 2
    da, db = a[1 - axis] - middle, b[1 - axis] - middle
    if (da > EPS and db > EPS) or (da < -EPS and db < -EPS):
        return False
    t = 0.0 if abs(da - db) <= EPS else da / (da - db)
    where = a[axis] + t * (b[axis] - a[axis])
    return where < low or where > high


def _axis(shelf):
    x0, y0, x1, y1 = shelf
    return (0, x0, x1) if x1 - x0 >= y1 - y0 else (1, y0, y1)


# ---- 모서리 호 점 계산 ----
def corner_arc(a, b, c, radius: float, count: int = 20, shares=(0.5, 0.5)) -> list:
    u = (b[0] - a[0], b[1] - a[1])
    v = (c[0] - b[0], c[1] - b[1])
    lu, lv = math.hypot(*u), math.hypot(*v)
    if radius <= 0.0 or lu <= EPS or lv <= EPS:
        return []
    u, v = (u[0] / lu, u[1] / lu), (v[0] / lv, v[1] / lv)
    turn = math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1])))
    if turn <= 1e-6 or math.pi - turn <= 1e-6:
        return []
    reach = min(radius * math.tan(turn / 2), lu * shares[0], lv * shares[1])
    r = reach / math.tan(turn / 2)
    side = 1.0 if u[0] * v[1] - u[1] * v[0] > 0 else -1.0
    start = (b[0] - u[0] * reach, b[1] - u[1] * reach)
    centre = (start[0] - side * u[1] * r, start[1] + side * u[0] * r)
    a0 = math.atan2(start[1] - centre[1], start[0] - centre[0])
    return [(centre[0] + r * math.cos(a0 + side * turn * k / count),
             centre[1] + r * math.sin(a0 + side * turn * k / count)) for k in range(1, count)]


def _corners(site):
    for edge in site.edges():
        if edge.mode == NAV_GOAL:
            continue
        points = edge.points
        for a, b, c in zip(points, points[1:], points[2:], strict=False):
            yield f"path {edge.path} from {edge.a} to {edge.b} at {b}", a, b, c
        for nxt in site.edges_from(edge.b):
            if nxt.mode == edge.mode and nxt.b != edge.a:
                yield (f"path {edge.path} from {edge.a} to {edge.b}, then {nxt.path} at {edge.b}",
                       points[-2], points[-1], nxt.points[1])


# ---- 선반 끝과 모서리 근접 경고 ----
def shelf_end_warnings(site, clear: float, turn_radius: float = 0.0) -> list[str]:
    out = []
    for edge in site.edges():
        if edge.mode == NAV_GOAL:
            continue
        for shelf in site.shelves:
            gaps = [segment_rect_distance(a, b, shelf) for a, b in pairwise(edge.points)
                    if _rounds_the_end(a, b, shelf)]
            if gaps and min(gaps) < clear - EPS:
                out.append(f"path {edge.path} from {edge.a} to {edge.b} passes {min(gaps):.3f} m "
                           f"from the end of the shelf {shelf}, wants {clear}")
    for name, a, b, c in _corners(site):
        arc = [p for shares in ((0.5, 0.5), (1.0, 0.5), (0.5, 1.0), (1.0, 1.0))
               for p in corner_arc(a, b, c, turn_radius, shares=shares)]
        for shelf in site.shelves:
            axis, low, high = _axis(shelf)
            gaps = [point_rect_distance(shelf, *p) for p in arc
                    if p[axis] < low - EPS or p[axis] > high + EPS]
            if gaps and min(gaps) < clear - EPS:
                out.append(f"the corner of {name} passes {min(gaps):.3f} m from the end of the "
                           f"shelf {shelf}, wants {clear}")
    return out


# ---- 물러나기 경로 끝 경고 ----
def retreat_end_warnings(site) -> list[str]:
    out = []
    for edge in site.edges():
        if edge.mode != RETREAT:
            continue
        end = site.nodes[edge.b]
        onward = any(nxt.mode == RETREAT and nxt.path == edge.path
                     for nxt in site.edges_from(end.id))
        if not onward and site.zones[end.zone].kind != SHARED:
            out.append(f"path {edge.path} ends at {end.id} inside {end.zone}: the robot would "
                       "turn in place in a narrow strip")
    return out


# ---- 길 가운데 선이 몸 반경 안으로 지나는데 구역 목록에 없는 구역 경고(동작은 바꾸지 않음) ----
def zone_side_warnings(site, radius: float) -> list[str]:
    out = []
    for edge in site.edges():
        for name, zone in site.zones.items():
            if name in edge.zones:
                continue
            gap = min(segment_rect_distance(a, b, rect)
                      for a, b in pairwise(edge.points) for rect in zone.rects)
            if gap < radius - EPS:
                out.append(f"path {edge.path} from {edge.a} to {edge.b} passes {gap:.3f} m from "
                           f"{name}, inside the body radius {radius}, but does not list it")
    return out


# ---- 도크와 주차 노드 사이, 도크끼리 길이 있는지 검사 ----
def check_reach(site) -> None:
    docks = sorted(site.docks)
    pairs = [(spot, dock) for spot in site.parking for dock in docks]
    pairs += [(dock, spot) for dock in docks for spot in site.parking]
    pairs += [(a, b) for a in docks for b in docks if a != b]
    # 도크 앞 자리(S7-2): 주차 자리에서 스테이션 앞 자리로 가고, 만든 앞 자리에서는 빠져나간다
    fronts = getattr(site, "fronts", {})
    pairs += [(spot, fronts[dock].node) for spot in site.parking for dock in docks
              if dock in fronts]
    pairs += [(f.node, spot) for f in fronts.values() if f.made for spot in site.parking]
    for start, goal in pairs:
        if start != goal and shortest_path(site, start, goal) is None:
            raise FleetMapError(f"there is no way from {start} to {goal}")


# ---- 한 줄 구역 안의 대기 자리 검사: 스테이션 대기 자리이고 그 도크로만 이어진다 ----
def check_lane_waits(site) -> None:
    for node in site.nodes.values():
        if node.kind != WAIT or site.zones[node.zone].kind == SHARED:
            continue
        docks = sorted({s.dock for s in site.stations.values() if node.id in s.queue})
        if not docks:
            raise FleetMapError(f"node {node.id} (wait) must stand in a shared zone, not "
                                f"{node.zone}, unless it is a station queue spot")
        fronts = getattr(site, "fronts", {})
        ways = set(docks) | {fronts[dock].node for dock in docks if dock in fronts}
        onward = sorted({edge.b for edge in site.edges_from(node.id)})
        # 도크로 곧장 가는 이음은 꼭 있고, 그 밖에는 그 도크의 앞 자리로만 간다
        if not set(docks) <= set(onward) or not set(onward) <= ways:
            raise FleetMapError(f"queue spot {node.id} waits in {node.zone}, so it must lead "
                                f"only to its dock {docks}, not {onward}")
