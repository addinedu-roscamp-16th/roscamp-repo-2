# ---- 다른 기능이 부르는 ETA 창구(eta_to_point) 믹스인 ----
from __future__ import annotations

import math
from itertools import pairwise

from fleet_core.fleet_map import NAV_GOAL

from .routes import ARRIVE, _pieces, eta_speed, travel_s

# 길과의 거리가 이 안에서 비슷한 자리가 여럿이면 지나온 거리에 가장 가까운 자리를 고른다
SAME_GAP_M = 0.02


def project(pieces, x: float, y: float, near: float) -> float:
    """점 (x, y)를 꺾은선에 투영한 자리(꺾은선을 따라 잰 거리). 비슷하게 가까우면 near 쪽."""
    spots, walked = [], 0.0
    for (ax, ay), (bx, by) in pieces:
        span = math.dist((ax, ay), (bx, by))
        u = min(max(((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / (span * span), 0.0), 1.0)
        spots.append((math.hypot(x - ax - u * (bx - ax), y - ay - u * (by - ay)), walked + u * span))
        walked += span
    best = min(gap for gap, _ in spots)
    return min((s for gap, s in spots if gap <= best + SAME_GAP_M), key=lambda s: abs(s - near))


def entry(pieces, x: float, y: float, reach_m: float, start: float):
    """꺾은선을 start(m)부터 따라가며 점 (x, y)의 reach_m 안에 처음 드는 거리(m). 안 들면 None."""
    walked = 0.0
    for (ax, ay), (bx, by) in pieces:
        span = math.dist((ax, ay), (bx, by))
        lo = max(0.0, (start - walked) / span)
        if lo < 1.0:
            # |a + u (b - a) - p|^2 = reach^2 의 두 근 사이가 반지름 안이다
            dx, dy, fx, fy = bx - ax, by - ay, ax - x, ay - y
            half, rest = (fx * dx + fy * dy) / span ** 2, (fx * fx + fy * fy - reach_m ** 2) / span ** 2
            if half * half >= rest:
                root = math.sqrt(half * half - rest)
                if root - half >= lo and -half - root <= 1.0:
                    return walked + max(-half - root, lo) * span
        walked += span
    return None


class EtaQuery:
    # ---- 길을 따라 지나온 거리 기억: 조각이 자기와 엇갈려도 몇 번째로 지나는지 안다 ----
    def _note_along(self, m) -> None:
        on = self._on_leg(m)
        m.along = None if on is None else (on[0], on[3])

    def _on_leg(self, m):
        """(기억 열쇠, 로봇이 있는 edge 번호, 그 edge 안 거리, route 시작부터 거리, 지금 조각의 끝 edge 번호)."""
        route, mo, goal = m.route, m.move_order, m.goal
        if route is None or route.done >= len(route.edges):
            return None
        done, end = route.done, route.done + 1
        cut = None if mo is None else next(
            (c for c in mo.cuts[:mo.given] if c[1] <= done < c[2]), None)
        if cut is not None:
            end = cut[2]
        elif goal is not None and goal.edges > done:
            end = goal.edges
        end = min(end, len(route.edges))
        sizes = [sum(math.dist(a, b) for a, b in _pieces(e)) for e in route.edges[:end]]
        pieces = [piece for e in route.edges[done:end] for piece in _pieces(e)]
        if not pieces:
            return None
        key, first = mo.id if mo is not None else goal and goal.id, sum(sizes[:done])
        near = m.along[1] if m.along is not None and m.along[0] == key else first
        s = project(pieces, m.x, m.y, near - first)
        k, here = done, s
        while k < end - 1 and here >= sizes[k] - 1e-9:
            here -= sizes[k]
            k += 1
        return key, k, max(here, 0.0), first + s, end

    # ---- ETA: 로봇이 지금 route로 점 (x, y)의 reach_m 안에 처음 들 때까지 ----
    def eta_to_point(self, robot: str, x: float, y: float, reach_m: float = 0.1) -> float | None:
        """달리는 시간(s). 이미 안이면 0. 구역 · 노드 · 도크를 기다리는 시간은 넣지 않는다.

        route가 없거나 낡았거나 쓸 수 없는 로봇, 남은 길이 반지름에 들지 않으면 None. 읽기만 한다.
        지금 조각 안의 점은 eta_from_plan이면 보고 경로를 따라 잰다.
        """
        m = self._robots.get(robot)
        if m is None or not m.available or m.route is None or m.route.stale:
            return None
        if math.dist((m.x, m.y), (x, y)) <= reach_m:
            return 0.0
        on = self._on_leg(m)
        if on is None:
            return None
        _, k, here, _, end = on
        p, edges = self.params, m.route.edges
        for i in range(k, len(edges)):
            pieces = _pieces(edges[i])
            at = entry(pieces, x, y, reach_m, here if i == k else 0.0) if pieces else None
            if at is None:
                continue
            speed = eta_speed(p, edges[i].mode)
            plan = self._plan_left_m(m) if p.eta_from_plan else None
            if i < end and plan is not None and plan[0] == end:
                # 보고 경로가 반지름에 들면 거기까지, 아니면 남은 길이에서 그 점 뒤의 길이를 뺀다
                _, j, pts = self._plan_on_leg(m)
                way = [(m.x, m.y), *pts[j + 1:]]
                near = entry([(a, b) for a, b in pairwise(way) if math.dist(a, b) > 0.0],
                             x, y, reach_m, 0.0)
                if near is not None:
                    return near / eta_speed(p, NAV_GOAL)
                after = edges[i].length - at + sum(e.length for e in edges[i + 1:end])
                return max(0.0, plan[1] - after) / eta_speed(p, NAV_GOAL)
            if i == k:
                return (at - here) / speed
            if i >= end and (plan is not None or k == m.route.done):
                return self._eta_left_s(m, m.route, i, ARRIVE) + at / speed
            return ((edges[k].length - here) / eta_speed(p, edges[k].mode)
                    + travel_s(p, edges[k + 1:i]) + at / speed)
        return None
