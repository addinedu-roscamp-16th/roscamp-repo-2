# ---- 청소 로봇 앞 띠 나눠 쓰기(clean_share): 넓은 곳 판정과 앞 띠 기하 ----
"""넓은 곳에서는 청소 로봇이 줄 위 바로 앞 띠만 쥐고, 운반 로봇은 그 옆으로 지나간다.

넓은 곳 판정은 지도 기하로만 한다: 다리의 모든 점에서 그 구간에 수직으로 양쪽 빈 거리(벽, 진열대,
keepout, 공유가 아닌 구역 사각형까지)를 재고, 넓은 쪽 빈 거리 + 띠 반폭이 clean_share_width_m 이상이어야
한다(앞 띠와 운반 로봇 한 대가 한쪽에 나란히 든다). 장애물(로봇, 카트)은 넣지 않는다.
설계 메모는 docs/clean_share_design_2026-12-13.md.
"""
from __future__ import annotations

import math
from itertools import pairwise

from fleet_core.fleet_map import FORK, SHARED
from fleet_core.fleet_map.geometry import point_segment_distance

SAMPLE_M = 0.02  # 다리 위 폭을 재는 간격(사각형 모서리를 내린 자리도 함께 잰다)
FAR_M = 10.0  # 아무것도 안 맞을 때의 거리(경기장보다 길게)
LOOK_S = 0.5  # 운반 로봇 자리를 이만큼 앞으로 내다본다(위치 보고 0.2 s · 취소 전달 지연 여유)
STEP_AHEAD_M = 0.6  # 한 번에 앞으로 옮길 수 있는 진행 자리 거리(되돌아가는 다리의 겹친 구간으로 건너뛰지 않게)


def solid_rects(site) -> tuple:
    """폭을 줄이는 사각형: 진열대(실물 · 시뮬), keepout, 공유가 아닌 구역(도크 · 급행)."""
    rects = [*site.shelves, *getattr(site, "sim_shelves", ()), *getattr(site, "keepout_extra", ())]
    for spec in site.zones.values():
        if spec.kind != SHARED:
            rects += list(spec.rects)
    return tuple(dict.fromkeys(tuple(float(v) for v in r) for r in rects))


def _ray(p, d, rects, bounds) -> float:
    """p에서 방향 d(단위 벡터)로 가다 처음 닿는 벽 또는 사각형까지 거리. 사각형 안에서 시작하면 0."""
    x0, y0, x1, y1 = bounds
    best = FAR_M
    for axis, lo, hi in ((0, x0, x1), (1, y0, y1)):
        if abs(d[axis]) > 1e-12:
            wall = hi if d[axis] > 0 else lo
            t = (wall - p[axis]) / d[axis]
            if t >= 0:
                best = min(best, t)
    for rx0, ry0, rx1, ry1 in rects:
        t_in, t_out = 0.0, FAR_M
        hit = True
        for axis, lo, hi in ((0, rx0, rx1), (1, ry0, ry1)):
            if abs(d[axis]) <= 1e-12:
                if not lo <= p[axis] <= hi:
                    hit = False
                    break
                continue
            a, b = (lo - p[axis]) / d[axis], (hi - p[axis]) / d[axis]
            if a > b:
                a, b = b, a
            t_in, t_out = max(t_in, a), min(t_out, b)
            if t_in > t_out:
                hit = False
                break
        if hit:
            best = min(best, t_in)
    return max(best, 0.0)


def sides(p, a, b, rects, bounds) -> tuple:
    """구간 a→b에 수직인 두 방향으로 p에서 잰 빈 거리(왼쪽, 오른쪽)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length <= 1e-9:
        return FAR_M, FAR_M
    nx, ny = -dy / length, dx / length
    return _ray(p, (nx, ny), rects, bounds), _ray(p, (-nx, -ny), rects, bounds)


def _samples(a, b, rects, step: float) -> list:
    """구간 위 잴 자리(0 ~ 1): step 간격과, 사각형 모서리를 구간 방향으로 내린 자리(그 앞뒤 조금)."""
    length = math.dist(a, b)
    n = max(1, math.ceil(length / step))
    ts = {i / n for i in range(n + 1)}
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    eps = 1e-6 / length
    for x0, y0, x1, y1 in rects:
        for cx, cy in ((x0, y0), (x0, y1), (x1, y0), (x1, y1)):
            t = ((cx - a[0]) * ux + (cy - a[1]) * uy) / length
            for u in (t - eps, t, t + eps):
                if 0.0 <= u <= 1.0:
                    ts.add(u)
    return sorted(ts)


def roomiest_side(points, rects, bounds, step: float = SAMPLE_M) -> float:
    """꺾은선 위 잴 자리마다 넓은 쪽 빈 거리를 재어 그 가운데 가장 작은 값."""
    best = FAR_M
    for a, b in pairwise(points):
        if math.dist(a, b) <= 1e-9:
            continue
        for t in _samples(a, b, rects, step):
            p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            best = min(best, max(sides(p, a, b, rects, bounds)))
    return best


def is_wide(points, rects, bounds, params) -> bool:
    """넓은 곳: 모든 잴 자리에서 넓은 쪽 빈 거리 + 띠 반폭 >= clean_share_width_m."""
    room = roomiest_side(points, rects, bounds)
    return room + params.clean_share_band_m / 2 >= params.clean_share_width_m


def cut(points, length: float) -> list:
    """꺾은선을 첫 점부터 length만큼만 자른 것. 점이 하나면 그대로."""
    pts = [tuple(points[0])] if points else []
    left = length
    for a, b in pairwise(points):
        span = math.dist(a, b)
        if span <= 1e-12:
            continue
        if span >= left:
            t = left / span
            pts.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            return pts
        pts.append(tuple(b))
        left -= span
    return pts


def gap_to(p, pts) -> float:
    """점에서 꺾은선(점 하나도 된다)까지 거리."""
    if len(pts) == 1:
        return math.dist(p, pts[0])
    return min(point_segment_distance(p, a, b) for a, b in pairwise(pts))


def _seg_gap(a, b, c, d) -> float:
    return min(point_segment_distance(a, c, d), point_segment_distance(b, c, d),
               point_segment_distance(c, a, b), point_segment_distance(d, a, b))


def _cross(a, b, c, d) -> bool:
    def side(p, q, r) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return (side(a, b, c) * side(a, b, d) < 0) and (side(c, d, a) * side(c, d, b) < 0)


def ways_gap(pts, band) -> float:
    """두 꺾은선(점 하나도 된다) 사이 가장 가까운 거리. 가로지르면 0."""
    if len(pts) < 2 or len(band) < 2:
        one, other = (pts, band) if len(pts) < 2 else (band, pts)
        return gap_to(one[0], other)
    best = FAR_M
    for a, b in pairwise(pts):
        for c, d in pairwise(band):
            if _cross(a, b, c, d):
                return 0.0
            best = min(best, _seg_gap(a, b, c, d))
    return best


def reach(params) -> float:
    """다른 로봇 중심이 앞 띠 중심선에서 이 안이면 그 몸이 띠에 든다(띠 반폭 + 몸 반 대각선)."""
    return params.clean_share_band_m / 2 + params.footprint_radius_m


# ---- 관제 믹스인: 넓은 곳 줄의 앞 띠, 앞 띠 지점 쥐기, 운반 로봇 길에서 막힌 곳 ----
class CleanShare:
    def _share_wide(self, points) -> bool:
        """다리 꺾은선의 모든 점에서 빈 폭이 clean_share_width_m 이상인가(다리마다 한 번 재고 기억한다)."""
        memo = self.__dict__.setdefault("_share_memo", {})
        key = tuple(points)
        if key not in memo:
            if len(memo) > 512:
                memo.clear()
            site = self.site
            memo[key] = is_wide(key, solid_rects(site), site.bounds(), self.params)
        return memo[key]

    def _share_leg(self, leg) -> bool:
        """clean_share가 켜졌고 넓은 곳만 지나는 줄 다리."""
        from .cleaning import LINE
        return (self.params.clean_share and leg is not None and leg.kind == LINE
                and len(leg.points) >= 2 and self._share_wide(leg.points))

    def _share_ahead(self, leg):
        """보낼 넓은 곳 줄 다리의 앞 띠 중심선(다리 첫 점부터 clean_share_ahead_m). 아니면 None."""
        if not self._share_leg(leg):
            return None
        return cut(leg.points, self.params.clean_share_ahead_m)

    def _share_band(self, m, job):
        """달리는 청소 로봇의 앞 띠 중심선(지금 자리부터 남은 줄을 따라 clean_share_ahead_m). 아니면 None."""
        if job.goal_id is None or not self._share_leg(job.leg):
            return None
        return cut(self._share_rest(m, job.leg.points), self.params.clean_share_ahead_m)

    def _share_rest(self, m, pts) -> list:
        """다리에서 아직 가지 않은 꺾은선(지금 자리부터). 진행 자리(다리 길이 s)를 기억해 앞으로만 옮긴다:
        되돌아가는 다리(겹친 구간)에서 가까운 구간만 고르면 지나온 쪽으로 띠가 그려지기 때문이다.
        뒤로는 물리지 않는다(위치가 조금 뒤로 보고되면 띠가 지금 자리에서 진행 자리로 이어질 뿐이다)."""
        memo = self.__dict__.setdefault("_share_s", {})
        key = tuple(pts)
        last = memo.get(m.name)
        s_prev = last[1] if last is not None and last[0] == key else 0.0
        here = (m.x, m.y)
        lo, hi = s_prev, s_prev + STEP_AHEAD_M
        best = None  # (거리, s, 구간 번호, 점)
        walked = 0.0
        for i, (a, b) in enumerate(pairwise(pts)):
            span = math.dist(a, b)
            if span > 1e-12:
                t_lo, t_hi = max(0.0, (lo - walked) / span), min(1.0, (hi - walked) / span)
                if t_lo <= t_hi:
                    t = ((here[0] - a[0]) * (b[0] - a[0]) + (here[1] - a[1]) * (b[1] - a[1])) / span ** 2
                    t = min(max(t, t_lo), t_hi)
                    q = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                    d = math.dist(here, q)
                    if best is None or d < best[0] - 1e-9:
                        best = (d, walked + span * t, i, q)
            walked += span
        if best is None:
            return [here, *pts[1:]] if len(pts) >= 2 else [here]
        _, s, i, q = best
        memo[m.name] = (key, max(s, s_prev))
        return [here, q, *pts[i + 1:]] if math.dist(here, q) > 1e-9 else [here, *pts[i + 1:]]

    def _share_route_meets(self, other, ahead) -> bool:
        """다른 로봇이 받은 구간(꺾는 점까지 모두, 첫 구간은 지금 자리부터)이 앞 띠에 닿는가."""
        from .cleaning import _ahead
        route = other.route
        if route is None or route.granted <= route.done:
            return False
        way = _ahead((other.x, other.y), list(route.edges[route.done:route.granted]), FAR_M)
        return len(way) >= 2 and ways_gap(way, ahead) <= reach(self.params)

    def _share_in_band(self, spot, before, dt, ahead) -> bool:
        """다른 로봇의 지금 자리, 또는 지난 자리에서 잰 속도로 LOOK_S 뒤의 자리가 앞 띠에 드는가."""
        r = reach(self.params)
        if gap_to(spot, ahead) <= r:
            return True
        if before is None or dt is None or dt <= 1e-6:
            return False
        k = LOOK_S / dt
        ahead_spot = (spot[0] + (spot[0] - before[0]) * k, spot[1] + (spot[1] - before[1]) * k)
        return ways_gap([spot, ahead_spot], ahead) <= r

    def _share_nodes(self, pts, leg=None) -> tuple:
        """앞 띠에서 clean_reach_m 안의 지도 지점(만든 도크 앞 자리는 뺀다, 다리 만들기와 같은 고르기).
        leg를 주면 그 다리가 쥐던 갈림길(kind fork)도 넣는다: 갈림길은 넓은 줄에서도 지금처럼 보낼 때 쥐고,
        몸이 둘레에 들었다 나오면 놓는다(_clean_release, 꺼짐과 같다)."""
        from .cleaning import private_nodes
        made = getattr(self.site, "front_only", frozenset())
        r, listed = self.params.clean_reach_m, leg.nodes if leg is not None else ()
        forks = {n for n in listed if self.site.nodes[n].kind == FORK}
        # 쥘 수 없는 지점(W · O 등)은 다리가 이미 가진 것만 둔다: 멀어지는 다리에서 뺀 것(clean_private_leave)을 도로 넣지 않는다
        out = {*made, *private_nodes(self.site)} - set(listed)
        return tuple(name for name in self.site.nodes
                     if name in forks
                     or (name not in out and gap_to(self.site.node_pose(name), pts) <= r))

    def _share_extend(self, m, job, ahead) -> dict:
        """앞 띠가 새로 닿은 빈 지점을 쥔다. 남이 쥔 지점은 {쥔 로봇: 지점}으로 돌려준다(그 앞에서 선다).
        이미 몸 둘레에 든 지점은 든 것으로 적어 몸이 벗어나면 놓이게 한다(_clean_release)."""
        grants, held = self.grants, {}
        free = []
        for node in self._share_nodes(ahead):
            holder = grants.node_holder(node)
            if holder == m.name:
                continue
            if holder:
                if not self._left_behind(node):
                    held.setdefault(holder, node)
            else:
                free.append(node)
        if free and grants.force(m.name, [], free):
            r = self.params.clean_reach_m
            job.entered.update(n for n in free if self._gap(m, n) <= r)
        return held

    def _share_bands(self) -> list:
        """지금 달리는 넓은 곳 줄의 앞 띠들: [(청소 로봇 이름, 띠 중심선)]."""
        out = []
        for name, job in self._cleaners.items():
            c = self._robots.get(name)
            if c is None:
                continue
            band = self._share_band(c, job)
            if band is not None:
                out.append((name, band))
        return out

    def _share_blocks(self, m, edges) -> tuple:
        """운반 로봇 m이 지금 자리에서 이 edge들을 따라 가면 지나는 앞 띠의 청소 로봇 이름들."""
        if not self.params.clean_share or m.name in self._cleaners or not edges:
            return ()
        way = [(m.x, m.y)]
        for edge in edges:
            for p in edge.points:
                if math.dist(way[-1], p) > 1e-9:
                    way.append(tuple(p))
        r = reach(self.params)
        return tuple(name for name, band in self._share_bands() if ways_gap(way, band) <= r)

    def _share_cost(self, m):
        """운반 로봇 길 값에 더할 함수: 지금 앞 띠를 지나는 edge는 다 찬 공유 구역처럼 기다림을 더한다."""
        if not self.params.clean_share or m.name in self._cleaners:
            return None
        bands = [band for _, band in self._share_bands()]
        if not bands:
            return None
        r = reach(self.params)

        def extra(edge, wait_s: float) -> float:
            pts = [tuple(p) for p in edge.points]
            return wait_s if any(ways_gap(pts, band) <= r for band in bands) else 0.0
        return extra
