# ---- 청소 줄 위 장애물 피하기(clean_avoid): 청소 로봇 Nav2 전역 비용 지도의 치명 칸으로 본다 ----
# 장애물의 크기 · 종류는 미리 정하지 않는다. 비용 지도에 치명 칸으로 찍힌 곳만 막힌 곳으로 본다.
# 지도에 있는 것(진열대 · 벽 · 금지 구역)에서 clean_avoid_known_m 안의 치명 칸만 이미 아는 것이라 뺀다.
# 그 안이라도 청소 격자 빈칸 위의 칸은 센다.
# clean_avoid_near_shelf: 그 안의 칸도 지도와 라이다가 어긋나는 크기(scan_off) 밖에 잇달아 찍히면 센다.
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from functools import partial

from fleet_core.fleet_map.geometry import point_segment_distance

from .clean_remember import CleanRemember

OBJECT_SHIFT_M = 0.025  # 같은 물체의 칸이 비용 지도마다 이만큼까지 옮겨 찍혀도 남은 것으로 본다
# clean_avoid_near_shelf: 실물 되짚기에서 진열대 · 벽이 어긋나 찍힌 칸은 대개 한두 장이고 물체는 이어 찍혔다
STEADY_MAPS = 5  # 이만큼 잇달아 찍힌 칸만 센다(비용 지도는 약 1초에 한 장)
SWEEP_SLACK_M = 0.002  # clean_avoid_sweep: 격자 길의 칸 사이 선분이 칸 중심보다 물체에 이만큼 더 다가갈 수 있다
NAV2_ROUNDS = 3  # clean_nav2_avoid: 한 줄에서 Nav2 goal 다리를 이만큼 끝내고도 또 막히면 남은 부분을 건너뛴다


# ---- 치명 칸만 담은 비용 지도: 칸 번호 j * width + i ----
@dataclass(frozen=True)
class LethalMap:
    res: float
    ox: float
    oy: float
    width: int
    height: int
    cells: frozenset
    at: float = 0.0
    objects: frozenset = frozenset()  # 물체로 보는 칸 중심: 다른 로봇이 곁에 와도 로봇으로 보지 않는다
    anchors: frozenset = frozenset()  # 다른 로봇 곁이 아닐 때 물체로 본 칸 중심(로봇이 곁에 있는 동안 이어 쥔다)
    # clean_avoid_near_shelf: 진열대 · 벽 가까운 칸 중심 -> 잇달아 찍힌 장 수
    ages: dict = field(default_factory=dict, compare=False)

    @classmethod
    def from_runs(cls, res, ox, oy, width, height, runs, at: float = 0.0) -> LethalMap:
        """runs: [(첫 칸 번호, 칸 수), ...]. 줄 단위로 이어진 칸을 짧게 넘기려고 쓴다."""
        cells = set()
        for start, count in runs:
            cells.update(range(int(start), int(start) + int(count)))
        return cls(float(res), float(ox), float(oy), int(width), int(height), frozenset(cells),
                   at)

    def centre(self, index: int) -> tuple:
        j, i = divmod(index, self.width)
        return (self.ox + (i + 0.5) * self.res, self.oy + (j + 0.5) * self.res)

    def inside(self, p) -> bool:
        return (self.ox <= p[0] < self.ox + self.width * self.res
                and self.oy <= p[1] < self.oy + self.height * self.res)

    def near(self, p, reach: float) -> list:
        """p에서 칸 중심까지 reach + 칸 반 안인 치명 칸 중심들."""
        res = self.res
        span = int(math.ceil(reach / res)) + 1
        ci, cj = math.floor((p[0] - self.ox) / res), math.floor((p[1] - self.oy) / res)
        out = []
        for j in range(max(0, cj - span), min(self.height, cj + span + 1)):
            for i in range(max(0, ci - span), min(self.width, ci + span + 1)):
                index = j * self.width + i
                if index in self.cells:
                    c = self.centre(index)
                    if math.dist(c, p) <= reach + res / 2:
                        out.append(c)
        return out


# ---- 지도에 없는 치명 칸 ----
def unknown_lethal(lmap: LethalMap, p, reach: float, floor, skip=()) -> tuple | None:
    """p에서 reach 안의 치명 칸 가운데 floor(칸 중심)가 참인 것 하나(가장 가까운 것). skip: (점, 거리)는 뺀다(물체로 본 칸은 빼지 않는다)."""
    best = None
    for c in lmap.near(p, reach):
        if not floor(c):
            continue
        if c not in lmap.objects and any(math.dist(c, q) <= r for q, r in skip):
            continue
        d = math.dist(c, p)
        if best is None or d < best[0]:
            best = (d, c)
    return best[1] if best else None


# ---- 꺾은선을 따라 걷기: (지나온 거리, 점) ----
def walk(pts, start: float, end: float, step: float):
    """꺾은선 pts에서 길이 start부터 end까지 step 간격의 점들(끝점 포함)."""
    seg_from, out = 0.0, []
    s = start
    for a, b in zip(pts, pts[1:], strict=False):
        span = math.dist(a, b)
        while span > 1e-9 and s <= min(seg_from + span, end) + 1e-9:
            t = (s - seg_from) / span
            out.append((s, (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)))
            s += step
        seg_from += span
        if s > end + 1e-9:
            break
    return out


def project(pts, q) -> float:
    """q를 꺾은선 pts에 내린 가장 가까운 자리까지의 길이."""
    best, seg_from = None, 0.0
    for a, b in zip(pts, pts[1:], strict=False):
        dx, dy = b[0] - a[0], b[1] - a[1]
        span2 = dx * dx + dy * dy
        t = 0.0 if span2 <= 1e-12 else ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / span2
        t = min(max(t, 0.0), 1.0)
        foot = (a[0] + t * dx, a[1] + t * dy)
        d = math.dist(foot, q)
        if best is None or d < best[0] - 1e-9:
            best = (d, seg_from + t * math.sqrt(span2))
        seg_from += math.sqrt(span2)
    return best[1] if best else 0.0


def length(pts) -> float:
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:], strict=False))


# ---- 청소 실행부(Cleaning)에 섞는 믹스인: 멈춤, 너머 빈자리로 돌아가기, 건너뛴 구간, 바퀴 끝 다시 시도 ----
class CleanAvoid(CleanRemember):
    def on_costmap(self, robot, lmap: LethalMap) -> None:
        """청소 로봇의 전역 비용 지도(치명 칸만)를 받는다."""
        maps, m = self.__dict__.setdefault("_avoid_maps", {}), self._robots.get(robot)
        if self.params.clean_avoid and m is not None and robot in self._cleaners:
            if self.params.clean_avoid_near_shelf:
                lmap = self._avoid_ages(m, lmap, maps.get(robot))
            lmap = self._avoid_objects(m, lmap, maps.get(robot))
        maps[robot] = lmap

    def _avoid_cells(self, lmap: LethalMap) -> list:
        """lmap의 치명 칸마다 [칸 중심, _avoid_floor, 진열대 · 벽 가까이 셀 칸인가(처음 물을 때까지 None)].
        비용 지도는 약 1초에 한 장 오고 칸은 거의 그대로라, 칸 번호로 기억해 두고 처음 보는 칸만 셈한다.
        청소 계획과 설정은 실행 중에 바뀌지 않으니 한 번 셈한 값은 그대로 쓴다.
        지도 원점 · 칸 크기 · 폭이 바뀌면 칸 번호의 뜻이 달라지므로 기억을 비우고 새로 시작한다."""
        key = (lmap.res, lmap.ox, lmap.oy, lmap.width)
        memo = self.__dict__.get("_avoid_cell_memo")
        if memo is None or key not in memo:
            memo = self.__dict__["_avoid_cell_memo"] = {key: {}}
        known = memo[key]
        out = []
        for index in lmap.cells:
            got = known.get(index)
            if got is None:
                c = lmap.centre(index)
                got = known[index] = [c, self._avoid_floor(c), None]
            out.append(got)
        return out

    def _avoid_ages(self, m, lmap: LethalMap, before: LethalMap | None) -> LethalMap:
        """지도에 있는 것 가까이(clean_avoid_known_m 안)에서 어긋나는 크기보다 밖에 찍힌 칸이 몇 장째인지 센다.
        다른 로봇 곁의 칸은 그 로봇의 몸일 수 있어 수를 올리지 않는다."""
        fresh = before is not None and lmap.at - before.at <= self.params.clean_avoid_map_age_s
        old, robots, ages = before.ages if fresh else {}, self._avoid_robots(m), {}
        for got in self._avoid_cells(lmap):
            c = got[0]
            if got[2] is None:
                got[2] = (self._clean_plan.grid.cell(c) is not None and not got[1]
                          and self._clean_plan.beyond_scan(c))
            if got[2]:
                ages[c] = old.get(c, 0) + (not any(math.dist(c, q) <= r for q, r in robots))
        return replace(lmap, ages=ages)

    def _avoid_objects(self, m, lmap: LethalMap, before: LethalMap | None) -> LethalMap:
        """물체 칸을 표시한다: 다른 로봇 곁이 아닌 칸과, 앞 지도의 물체 칸 가운데 지금 로봇 곁이지만 아직 찍힌 것."""
        robots = self._avoid_robots(m)
        # 지도가 끊긴 사이에는 다른 로봇이 그 자리에 들어왔을 수 있다
        hold = (self.params.clean_avoid_hold and before is not None
                and lmap.at - before.at <= self.params.clean_avoid_map_age_s)

        def beside(c) -> bool:
            return any(math.dist(c, q) <= r for q, r in robots)
        ages, objects = lmap.ages, lmap.objects
        # _avoid_new(lmap, c)와 같다(바닥 판정만 칸 번호로 기억해 둔 값을 쓴다)
        found = {c for c, floor, _ in self._avoid_cells(lmap)
                 if (floor or c in ages and (ages[c] >= STEADY_MAPS or c in objects)) and not beside(c)}
        kept, again = set(), set()
        for c in before.anchors if robots and before is not None else ():
            if hold:
                # 곁의 경계 밖에서 안으로 옮겨 찍혀도 이어 쥔다
                now = [q for q in lmap.near(c, OBJECT_SHIFT_M) if beside(q)]
            else:
                now = lmap.near(c, OBJECT_SHIFT_M) if beside(c) else ()
            if now:
                # 처음 본 칸만 이어 쥔다: 옮겨 찍힌 칸까지 쥐면 지도마다 로봇 몸으로 번진다
                kept.add(c)
                again.update(now)
        return replace(lmap, objects=frozenset(found | again), anchors=frozenset(found | kept))

    def _avoid_map(self, m) -> LethalMap | None:
        if not self.params.clean_avoid or m.name not in self._cleaners:
            return None
        lmap = self.__dict__.get("_avoid_maps", {}).get(m.name)
        if lmap is None or self._clock() - lmap.at > self.params.clean_avoid_map_age_s:
            return None
        return lmap

    def _avoid_robots(self, m) -> list:
        """다른 로봇 둘레(near_m)의 칸은 뺀다: 로봇끼리는 교통 규칙(양보 · 비켜 서기)이 맡는다.
        앞서 물체로 본 칸(LethalMap.objects)은 빼지 않는다."""
        return [((o.x, o.y), self.params.near_m) for o in self._robots.values()
                if o is not m and o.placed]

    def _avoid_floor(self, c) -> bool:
        """치명 칸 c를 새 물체로 볼 것인가: 청소 격자 빈칸 위이거나 지도에 있는 것에서 떨어져 있다."""
        plan = self._clean_plan
        cell = plan.grid.cell(c)
        if cell is None:
            return False
        memo = self.__dict__.setdefault("_avoid_floor_memo", {})
        if c not in memo:
            memo[c] = bool(plan.free[cell[1], cell[0]]) or plan.known_gap(c) > self.params.clean_avoid_known_m
        return memo[c]

    def _avoid_new(self, lmap, c) -> bool:
        """_avoid_floor에 더해, 진열대 · 벽 가까이라도 잇달아 찍혔거나 앞 지도의 물체에서 이어진 칸
        (clean_avoid_near_shelf)을 새 물체로 본다."""
        return self._avoid_floor(c) or c in lmap.ages and (lmap.ages[c] >= STEADY_MAPS or c in lmap.objects)

    def _avoid_lethal(self, m, lmap, q, reach, robots=True):
        return unknown_lethal(lmap, q, reach, partial(self._avoid_new, lmap),
                              self._avoid_robots(m) if robots else ())

    def _avoid_ahead(self, m, lmap, pts, look: float = math.inf, closer: bool = False,
                     at=None) -> tuple | None:
        """꺾은선 pts를 로봇 자리(at이면 그 자리)부터 look만큼 걸으며 몸 자리에 처음 걸리는 새 물체 칸.
        closer: 걸을수록 가까워지는 칸만 본다(이미 곁에 선 물체에서 물러나는 길은 막지 않는다).
        clean_avoid_sweep이면 이때 자리 사이에 쓸린 몸도 본다."""
        sweep = closer and self.params.clean_avoid_sweep
        last = (m.x, m.y) if at is None else tuple(at)
        here = project(pts, last)
        end, res = min(here + look, length(pts)), self._clean_plan.grid.res
        # 칸 간격으로 떨어지지 않는 마지막 자리도 본다
        stops = [*walk(pts, here, end, res), *walk(pts, end, end, res)]
        if sweep:  # 꺾이는 점도 넣는다(자리 사이를 곧게 이으면 모서리를 안쪽으로 질러간다)
            bends = ((length(pts[:k + 1]), tuple(pts[k][:2])) for k in range(1, len(pts) - 1))
            stops = sorted([*stops, *(b for b in bends if here < b[0] < end)], key=lambda v: v[0])
        for _, q in stops:
            hit = unknown_lethal(lmap, q, self.params.footprint_radius_m, lambda c, q=q, last=last: (
                self._avoid_new(lmap, c) and (not closer or math.dist(c, q) < math.dist(c, last) - 1e-6)),
                self._avoid_robots(m)) or (sweep and self._avoid_swept(m, lmap, last, q)) or None
            if hit is not None:
                return hit
            last = q
        return None

    def _avoid_swept(self, m, lmap, a, b) -> tuple | None:
        """a에서 b까지 몸이 쓸고 지나는 자리에 걸리고 a에서보다 가까워지는 새 물체 칸."""
        reach = self.params.footprint_radius_m + lmap.res / 2

        def swept(c) -> bool:
            gap = point_segment_distance(c, a, b)
            return gap <= reach and gap < math.dist(c, a) - 1e-6 and self._avoid_new(lmap, c)
        return unknown_lethal(lmap, b, reach + math.dist(a, b), swept, self._avoid_robots(m))

    def _avoid_away(self, m, lmap) -> list:
        """비키는 길이 떨어져 지날 (칸, 거리). 이미 몸이 걸친 칸은 뺀다(넣으면 나갈 길이 없다)."""
        reach, robots = self.params.footprint_radius_m + lmap.res / 2, self._avoid_robots(m)
        gap = reach + (SWEEP_SLACK_M if self.params.clean_avoid_sweep else 0.0)
        return [(c, gap) for c, _, _ in self._avoid_cells(lmap)
                if math.dist(c, (m.x, m.y)) > reach and self._avoid_new(lmap, c)
                and (c in lmap.objects or not any(math.dist(c, q) <= r for q, r in robots))]

    def _avoid_point(self, seg, s) -> tuple:
        a, u, _ = self._axis(seg)
        return (a[0] + u[0] * s, a[1] + u[1] * s)

    # ---- 줄 · 집 · 비키기(clean_avoid_edge면 가장자리) 다리를 달리는 동안: 앞 몸 자리에 지도에 없는 치명 칸이 보이면 멈춘다 ----
    def _avoid_watch(self, m, job, now: float) -> bool:
        from .cleaning import BACK, EDGE, LINE, YIELD
        leg, kinds = job.leg, (LINE, BACK, YIELD, *((EDGE,) if self.params.clean_avoid_edge else ()))
        if (leg is None or job.goal_id is None or job.arrival_by is not None
                or leg.kind not in kinds):
            return False
        lmap = self._avoid_map(m)
        if lmap is None:
            return False
        p, pts = self.params, list(leg.points)
        if len(pts) < 2:
            return False
        hit = self._avoid_ahead(m, lmap, pts, p.clean_avoid_look_m, closer=leg.kind == YIELD)
        if hit is None:
            return False
        self._clean_cancel(m, job)
        job.leg = None
        where = f"lethal ahead at ({hit[0]:.3f}, {hit[1]:.3f}), stops at ({m.x:.3f}, {m.y:.3f})"
        if leg.kind == BACK:
            # 집 다리: 출발점까지 Nav2 goal로 돌아가는 지금 흐름(back_nav)으로 넘긴다
            job.back_nav = True
            m.retry_at = now + p.clean_retry_s
            self._event("INFO", "CLEAN_AVOID_STOP", f"back to {leg.target}: {where}, "
                        "goes on by a Nav2 goal", m.name)
            return True
        if leg.kind == YIELD:
            # 비키기 다리: 선 자리에서 만남을 다시 보고 물체를 피해 비킬 길을 새로 찾는다
            self._event("INFO", "CLEAN_AVOID_STOP", f"yield: {where}", m.name)
            return True
        if leg.kind == EDGE:
            # 가장자리 다리: 우회하지 않는다. 지나온 선으로 물러나고(_clean_edge_off) 한 번만 더 간다
            self._event("INFO", "CLEAN_AVOID_STOP", f"edge {leg.line}: {where}", m.name)
            self._edge_defer(m, job, leg.line, "lethal ahead", 1)
            return True
        self._event("INFO", "CLEAN_AVOID_STOP", f"line {self._avoid_line_no(job, leg.line)}: "
                    f"{where}", m.name)
        self._avoid_after_stop(m, job, leg.line, hit, "lethal ahead", lmap, hit)
        return True

    def _avoid_before_line(self, m, job, leg) -> bool:
        """줄(clean_avoid_edge면 가장자리도)을 보내기 전에 선 자리에서 앞을 본다. 물체가 있으면 보내지 않고 멈춘 때와
        같이 처리한다(보낸 뒤에 멈추면 물체 앞에서 같은 줄을 받을 때마다 조금씩 다가간다)."""
        from .cleaning import EDGE, LINE
        lmap, edge = self._avoid_map(m), leg.kind == EDGE and self.params.clean_avoid_edge
        if (leg.kind != LINE and not edge) or lmap is None or m.mode_wait:
            return False
        hit = self._avoid_ahead(m, lmap, list(leg.points), self.params.clean_avoid_look_m)
        if hit is None:
            return False
        self._clean_release(m, job, ended=True)
        what = f"edge {leg.line}" if edge else f"line {self._avoid_line_no(job, leg.line)}"
        self._event("INFO", "CLEAN_AVOID_STOP", f"{what}: lethal ahead at "
                    f"({hit[0]:.3f}, {hit[1]:.3f}), not sent from ({m.x:.3f}, {m.y:.3f})", m.name)
        if edge:
            self._edge_defer(m, job, leg.line, "lethal ahead", 1)
            return True
        self._avoid_after_stop(m, job, leg.line, hit, "lethal ahead", lmap, hit)
        return True

    # ---- 줄에서 BLOCKED로 섰을 때(비용 지도가 늦었을 때 등): 켬이고 지도가 있으면 같은 처리 ----
    def _avoid_blocked(self, m, job, k: int, why: str) -> bool:
        lmap = self._avoid_map(m)
        if lmap is None:
            return False
        a, u, span = self._axis(job.segs[k])
        s = min(max(self._along(a, u, (m.x, m.y)), 0.0), span)
        hit = None
        for _, q in walk([a, (a[0] + u[0] * span, a[1] + u[1] * span)], s,
                         min(s + self.params.clean_block_look_m, span), self._clean_plan.grid.res):
            hit = self._avoid_lethal(m, lmap, q, self.params.footprint_radius_m)
            if hit is not None:
                break
        cell = hit
        if hit is None:
            seen = m.report.obstacle
            hit = tuple(seen[:2]) if seen else self._avoid_point(job.segs[k],
                                                                 s + self.params.clean_block_look_m)
        self._avoid_after_stop(m, job, k, hit, why, lmap, cell)
        return True

    def _avoid_after_stop(self, m, job, k: int, hit, why: str, lmap, cell=None) -> None:
        """cell: 막은 것으로 본 치명 칸. 비용 지도에서 못 찾았으면 None."""
        p = self.params
        self._seen_note(m, job, job.segs[k], lmap)
        if k in job.avoid_retry:
            # 바퀴 끝 다시 시도에서 또 막히면 돌아가지 않고 그 구간을 포기한다
            self._avoid_give_up(m, job, k, why, cell)
            return
        a, u, span = self._axis(job.segs[k])
        here = self._along(a, u, (m.x, m.y))
        off = abs((m.x - a[0]) * u[1] - (m.y - a[1]) * u[0])
        on_line = off <= p.arrival_tolerance_m / 2 and here >= -p.arrival_tolerance_m / 2
        s0 = min(max(here, 0.0), span) if on_line else 0.0
        # 막힌 칸이 줄 몸 자리 안이면 그 칸이 줄에 내린 자리부터(줄에 닿기 전에 막혔어도) 빈자리를 찾는다.
        # 줄 밖 길(줄 시작까지 가는 길)에서만 막혔으면 줄 시작부터 찾는다.
        side = abs((hit[0] - a[0]) * u[1] - (hit[1] - a[1]) * u[0])
        on_body = side <= p.footprint_radius_m + self._clean_plan.grid.res
        s_from = max(min(self._along(a, u, hit), span), s0) if on_line or on_body else 0.0
        if p.clean_nav2_avoid and job.avoid_rounds.get(k, 0) >= NAV2_ROUNDS:
            self._avoid_gap(m, job, k, s0, span, f"blocked again after {NAV2_ROUNDS} Nav2 goals")
            self._avoid_drop(m, job, k, s0)
            return
        s_back = self._avoid_free(m, lmap, job.segs[k], s_from)
        why_not = "no free spot beyond" if s_back is None else self._rejoin_why(m, job, job.segs[k], s_back, lmap)[0]
        if why_not:
            self._avoid_gap(m, job, k, s0, span, why_not)
            self._avoid_drop(m, job, k, s0)
            return
        self._avoid_go(m, job, k, s0, s_back, hit, why, lmap)

    def _avoid_stands(self, lmap, q) -> bool:
        """q가 청소 격자 빈칸이고 비용 지도가 덮는 자리인가."""
        plan, reach = self._clean_plan, self.params.footprint_radius_m + self.params.clean_avoid_margin_m
        cell = plan.grid.cell(q)
        if cell is None or not plan.free[cell[1], cell[0]]:
            return False
        # 비용 지도가 덮지 않는 곳은 비었는지 모른다: 몸 + 여유 원이 통째로 지도 안이어야 한다
        return (lmap.inside((q[0] - reach, q[1] - reach))
                and lmap.inside((q[0] + reach, q[1] + reach)))

    def _avoid_free(self, m, lmap, seg, s_from: float, near=None):
        """줄 위 s_from부터 끝까지 칸 간격으로 걸으며 청소 격자 빈칸이고 몸 + 여유 안에 치명 칸이 없는 첫 자리.
        near(점): 지금 지도에는 없어도 피할 자리인가(앞서 본 물체 칸)."""
        p = self.params
        a, u, span = self._axis(seg)
        reach = p.footprint_radius_m + p.clean_avoid_margin_m
        for s, q in walk([a, (a[0] + u[0] * span, a[1] + u[1] * span)], s_from, span,
                         self._clean_plan.grid.res):
            if not self._avoid_stands(lmap, q) or (near is not None and near(q)):
                continue
            if self._avoid_lethal(m, lmap, q, reach, robots=False) is None:
                return s
        return None

    def _avoid_grip(self, leg, strip, half: float):
        """띠 안 지도 지점도 함께 쥔다: 다른 우회와 같은 반폭(쥐기 규칙 그대로)."""
        from .cleaning import _path_gap
        return replace(leg, nodes=tuple(dict.fromkeys(
            (*leg.nodes, *(name for name in self.site.nodes
                           if _path_gap(self.site.node_pose(name), strip) <= half)))))

    def _avoid_go(self, m, job, k: int, s0: float, s_back: float, hit, why: str, lmap) -> None:
        from .cleaning import DETOUR, Detour
        p = self.params
        seg = job.segs[k]
        a, u, _ = self._axis(seg)
        start, back = self._avoid_point(seg, s0), self._avoid_point(seg, s_back)
        nav2 = p.clean_nav2_avoid
        way = self._avoid_way(m, lmap, back) if nav2 else [(m.x, m.y), back]
        leg = self._leg(DETOUR, f"clean_detour_{k}", way, math.atan2(u[1], u[0]), k)
        half = p.footprint_radius_m + p.clean_detour_margin_m / 2
        strip = [(m.x, m.y), start, back]
        leg = self._avoid_grip(leg, strip, half)
        # 금지 구역 띠 검사만 이 다리 전용 반폭(0이면 위 half와 같다). clean_nav2_avoid면 Nav2 비용 지도에 맡긴다
        refusal = "" if nav2 else self._strip_refusal(strip, p.clean_avoid_detour_half_m or half)
        if not refusal:
            leg, refusal = self._clean_admit(m, leg)
        if refusal:
            self._avoid_gap(m, job, k, s0, self._axis(seg)[2], f"the go-around leg is refused: "
                            f"{refusal}")
            self._avoid_drop(m, job, k, s0)
            return
        job.detour = Detour(k, start, back, s0, s_back, 0, [(m.x, m.y)], avoid=True)
        self._event("INFO", "CLEAN_AVOID_AROUND", f"line {self._avoid_line_no(job, k)}: goes "
                    f"around to ({back[0]:.3f}, {back[1]:.3f}), skips ({start[0]:.3f}, "
                    f"{start[1]:.3f})-({back[0]:.3f}, {back[1]:.3f})", m.name)
        self._clean_send(m, job, leg)

    # ---- clean_nav2_avoid: 물체를 비켜 갈 것으로 보는 길, 줄 시작까지 Nav2 goal로 가기 ----
    def _avoid_way(self, m, lmap, to) -> list:
        """쥘 지점과 겹침 검사에 쓸 길. 로봇이 실제로 갈 길은 Nav2가 정한다. 못 찾으면 곧은 선."""
        here, body = (m.x, m.y), self.params.footprint_radius_m
        cells = [c for c, _, _ in self._avoid_cells(lmap) if self._avoid_new(lmap, c)] if lmap else []

        def way(skip, keep=()):
            away = [(c, body) for c in cells if c in lmap.objects or not any(math.dist(c, q) <= r for q, r in skip)]
            return self._clean_plan.around(here, to, [*away, *keep])

        robots = [o for o in self._robots.values() if o is not m and o.placed]
        parked = [o for o in robots if self._idle_parked(o)]
        if parked:
            # 주차한 로봇은 비키지 않는다: 그 로봇과 쥔 지점을 겹침 검사 거리 밖으로 피하고, 길이 없으면 전처럼 짠다
            found = way([((o.x, o.y), self.params.near_m) for o in robots if o not in parked],
                        [q for o in parked for q in self._avoid_parked(o)])
            if found:
                return found
        return way(self._avoid_robots(m)) or [here, to]

    def _avoid_parked(self, other) -> list:
        """주차한 로봇에서 띄울 (점, 거리): 몸 자리와 쥔 지점. 칸 사이 선분이 검사 거리에 걸리지 않게 칸 반만큼 더 띄운다."""
        p, half = self.params, self._clean_plan.grid.res / 2
        held = [n for n in self.site.nodes if self.grants.node_holder(n) == other.name and not self._left_behind(n)]
        return [((other.x, other.y), p.clean_conflict_reach_m + half),
                *((self.site.node_pose(n), p.clean_reach_m + half) for n in held)]

    def _avoid_transit(self, m, job, k: int, leg) -> tuple | None:
        """줄 k의 시작까지 가는 길이 물체를 지나면 (Nav2 goal 다리, 그 기록, 이어서 닦을 줄). 아니면 None(전처럼 줄 다리)."""
        from .cleaning import DETOUR, LINE, Detour
        p = self.params
        # known: 이 줄에서 기억한 구간을 막은 칸. 비용 지도에 지금 없어도 그 칸은 돌아간다
        nav2, known = p.clean_nav2_avoid, self._kept_hits(job, job.segs[k])
        if not (nav2 or known) or leg is None:
            return None
        look = nav2 and job.avoid_rounds.get(k, 0) < NAV2_ROUNDS
        lmap = self._avoid_map(m)
        if not known and (not look or lmap is None):
            return None
        seg = job.segs[k]
        pts, res, body = list(leg.points), self._clean_plan.grid.res, p.footprint_radius_m
        to_start = length(pts) - math.dist(*seg)
        if to_start < res:
            return None
        way = [q for _, q in walk(pts, 0.0, to_start, res)]
        cell = None
        if look and lmap is not None:
            cell = next((c for q in way if (c := self._avoid_lethal(m, lmap, q, body))), None)
        if cell is None:
            cell = next((c for c in known if any(math.dist(c, q) <= body + res / 2 for q in way)), None)
        if cell is None:
            return None
        a, u, span = self._axis(seg)
        if lmap is None:
            s_back, line = self._kept_back(job, seg), self._kept_place(seg)[0]
            while s_back <= span and self._seen_near(job, line, self._avoid_point(seg, s_back)):
                s_back += res
            s_back = s_back if s_back <= span else None
        else:
            line = self._kept_place(seg)[0] if known else None
            s_back = self._avoid_free(m, lmap, seg, 0.0, partial(self._seen_near, job, line) if known else None)
        if s_back is None:
            # 기억한 구간 너머에 설 자리가 없으면 goal을 보내지 않는다(_avoid_transit_refused가 남은 부분을 내려놓는다)
            return (leg, Detour(k, a, a, 0.0, None, avoid=True, hit=cell), leg) if known else None
        back = self._avoid_point(seg, s_back)
        around = self._leg(DETOUR, f"clean_detour_{k}",
                           self._avoid_way(m, lmap, back) if nav2 else [(m.x, m.y), back],
                           math.atan2(u[1], u[0]), k)
        if not nav2:
            around = self._avoid_grip(around, [(m.x, m.y), back], body + p.clean_detour_margin_m / 2)
        rest = self._leg(LINE, leg.target, [back, seg[1]], None, k)
        # 줄 다리처럼 이동과 줄의 지점을 함께 쥔다
        around = replace(around, nodes=tuple(dict.fromkeys((*around.nodes, *rest.nodes))))
        return around, Detour(k, a, back, 0.0, s_back, 0, [(m.x, m.y)], avoid=True, hit=cell), rest

    def _avoid_transit_refused(self, m, job, d) -> bool:
        """clean_nav2_avoid가 꺼져 있으면 기억한 구간을 건너는 다리도 지금 우회처럼 금지 구역 띠로 본다.
        기억한 구간 너머에 설 자리가 없을 때(s_back이 None)도 같다. 거절이면 그 줄을 내려놓고 True."""
        p = self.params
        if d.s_back is None:
            why = "no free spot beyond"
        elif (rejoin := self._rejoin_why(m, job, job.segs[d.line], d.s_back, self._avoid_map(m)))[0]:
            if d.line in job.avoid_retry:
                self._rejoin_skip(m, job, d.line, *rejoin)
                return True
            why = rejoin[0]
        elif p.clean_nav2_avoid:
            return False
        else:
            refusal = self._strip_refusal([(m.x, m.y), d.back], p.clean_avoid_detour_half_m
                                          or p.footprint_radius_m + p.clean_detour_margin_m / 2)
            if not refusal:
                return False
            why = f"the go-around leg is refused: {refusal}"
        if d.line in job.avoid_retry:
            # 설 자리를 주차한 운반 로봇이 막았을 수도 있다: 그때는 기억하지 않는다
            self._avoid_give_up(m, job, d.line, why, d.hit if d.s_back is not None else None)
            return True
        self._avoid_gap(m, job, d.line, 0.0, self._axis(job.segs[d.line])[2], why)
        self._avoid_drop(m, job, d.line, 0.0)
        return True

    def _avoid_transit_go(self, m, job, d) -> None:
        job.detour = d
        self._event("INFO", "CLEAN_AVOID_AROUND", f"line {self._avoid_line_no(job, d.line)}: "
                    f"something is on the way to its start, goes to ({d.back[0]:.3f}, "
                    f"{d.back[1]:.3f}) by a Nav2 goal", m.name)

    # ---- 돌아가는 다리가 실패하거나(결과 · BLOCKED) 거절되면 그 줄의 남은 부분을 건너뛴다 ----
    def _avoid_failed(self, m, job, leg, why: str) -> bool:
        from .cleaning import DETOUR, LINE
        d = job.detour
        if leg.kind == DETOUR and d is not None and d.avoid:
            job.detour = None
            self._event("WARN", "CLEAN_DETOUR_FAILED", f"line {self._avoid_line_no(job, d.line)}: "
                        f"{why}", m.name)
            if d.line in job.avoid_retry:
                seg = job.segs[d.line]
                self._avoid_give_up(m, job, d.line, why)
                self._kept_on(m, job, seg)
                return True
            span = self._axis(job.segs[d.line])[2]
            self._avoid_gap(m, job, d.line, d.s0, span, f"the go-around leg failed ({why})")
            self._avoid_drop(m, job, d.line, d.s0)
            return True
        if leg.kind == LINE and leg.line in job.avoid_retry:
            self._avoid_give_up(m, job, leg.line, why)
            return True
        return False

    def _avoid_drop(self, m, job, k: int, s0: float) -> None:
        """줄 k의 남은 부분을 내려놓는다. 이미 닦은 앞부분(시작~s0)은 끝낸 줄로 센다."""
        if k in job.queue:
            job.queue.remove(k)
        if k in job.waiting:
            job.waiting.remove(k)
        if s0 >= self._clean_plan.grid.res:
            a = job.segs[k][0]
            job.segs[k] = (a, self._avoid_point(job.segs[k], s0))
            job.done.append(k)

    def _avoid_gap(self, m, job, k: int, s0: float, s1: float, why: str) -> None:
        if s1 - s0 < self._clean_plan.grid.res:
            return
        seg = job.segs[k]
        self._avoid_note(m, job, k, self._avoid_point(seg, s0), self._avoid_point(seg, s1), why)

    def _avoid_note(self, m, job, k: int, p0, p1, why: str) -> None:
        line = self._avoid_line_no(job, k)
        if k in job.avoid_retry:
            # 다시 시도는 한 번뿐: 또 남은 구간은 건너뛴 것으로 알린다
            self._event("WARN", "CLEAN_SKIPPED", f"line {line} ({p0[0]:.3f}, {p0[1]:.3f})-"
                        f"({p1[0]:.3f}, {p1[1]:.3f}): {why}", m.name)
            return
        job.avoid_gaps.append((line, p0, p1))
        self._event("INFO", "CLEAN_AVOID_GAP", f"line {line} ({p0[0]:.3f}, {p0[1]:.3f})-"
                    f"({p1[0]:.3f}, {p1[1]:.3f}), {math.dist(p0, p1):.2f} m: {why}, retries at "
                    "the end of the lap", m.name)

    def _avoid_note_gaps(self, m, job, k: int, d) -> None:
        """돌아간 뒤: 건너뛴 구간 가운데 덜 닦인 곳을 바퀴 끝 다시 시도 구간으로 남긴다."""
        self._seen_note(m, job, job.segs[k], self._avoid_map(m))
        if d.s_back <= d.s0:
            return
        for p0, p1 in self._uncovered(job.segs[k], d):
            if math.dist(p0, p1) >= self._clean_plan.grid.res:
                self._avoid_note(m, job, k, p0, p1, "went around it")
                if k in job.avoid_retry:
                    self._avoid_keep(m, job, p0, p1, d.hit, "went around it again")

    def _avoid_give_up(self, m, job, k: int, why: str, cell=None) -> None:
        """cell: 다시 시도를 막은 치명 칸. 있으면 못 닦은 부분을 기억한다(clean_avoid_remember)."""
        line, p0, p1 = job.avoid_retry[k]
        a, u, span = self._axis(job.segs[k])
        here = self._along(a, u, (m.x, m.y))
        off = abs((m.x - a[0]) * u[1] - (m.y - a[1]) * u[0])
        on_line = (off <= self.params.arrival_tolerance_m / 2
                   and here >= -self.params.arrival_tolerance_m / 2)
        s = min(max(here, 0.0), span) if on_line else 0.0
        # 사건의 구간은 기록된 구간 그대로(GAP · RETRY와 짝을 맞춘다). 앞부분을 닦았으면 어디까지인지 덧붙인다.
        done = ""
        if s >= self._clean_plan.grid.res:
            q = self._avoid_point(job.segs[k], s)
            done = f", cleaned up to ({q[0]:.3f}, {q[1]:.3f})"
        self._event("WARN", "CLEAN_SKIPPED", f"line {line} ({p0[0]:.3f}, {p0[1]:.3f})-"
                    f"({p1[0]:.3f}, {p1[1]:.3f}): {why}{done}", m.name)
        self._avoid_keep(m, job, self._avoid_point(job.segs[k], s), job.segs[k][1], cell, why)
        self._avoid_drop(m, job, k, s)

    # ---- clean_rejoin_check: 우회 · 줄 시작까지 가기 · 다시 시도를 보내기 전에 복귀점 앞 줄을 본다(헛걸음 막기) ----
    def _rejoin_why(self, m, job, seg, s_back: float, lmap) -> tuple:
        """복귀점(seg 위 s_back)에서 이어 닦을 줄을 보내지 않을 (까닭, 막은 칸). 보내도 되면 ("", None).
        줄 앞 검사는 _avoid_before_line과 같다(앞 clean_avoid_look_m, 몸 자리). 지금 비용 지도에서 지워진 물체 칸도
        잡도록 앞서 본 물체 칸(avoid_seen)도 함께 본다. avoid_seen은 잊지 않으므로 치운 물체 자리도 다시 가지 않는다."""
        p = self.params
        if not p.clean_rejoin_check:
            return "", None
        back, end = self._avoid_point(seg, s_back), seg[1]
        left = math.dist(back, end)
        if left <= p.clean_rejoin_min_m:
            return (f"only {left:.3f} m of the line is left beyond ({back[0]:.3f}, {back[1]:.3f})"), None
        pts = [back, end]
        hit = self._avoid_ahead(m, lmap, pts, p.clean_avoid_look_m, at=back) if lmap is not None else None
        if hit is None:
            hit = self._rejoin_seen(job, pts)
        if hit is None:
            return "", None
        return (f"the line ahead of ({back[0]:.3f}, {back[1]:.3f}) is blocked at "
                f"({hit[0]:.3f}, {hit[1]:.3f})"), hit

    def _rejoin_seen(self, job, pts) -> tuple | None:
        """앞서 본 물체 칸 가운데 pts 시작부터 clean_avoid_look_m 안 몸 자리에 처음 걸리는 칸."""
        found = self._kept_place(pts)
        cells = job.avoid_seen.get(found[0], ()) if found else ()
        if not cells:
            return None
        res, body = self._clean_plan.grid.res, self.params.footprint_radius_m
        end = min(self.params.clean_avoid_look_m, length(pts))
        for _, q in [*walk(pts, 0.0, end, res), *walk(pts, end, end, res)]:
            near = [c for c, half in cells if math.dist(c, q) <= body + half]
            if near:
                return min(near, key=lambda c: math.dist(c, q))
        return None

    def _rejoin_retry(self, m, job, k: int) -> bool:
        """바퀴 끝 다시 시도 줄 k를 보내기 전에 그 시작에서 줄 앞을 본다. 보내지 않으면 건너뜀(CLEAN_SKIPPED)으로 적고
        내려놓은 뒤 True. 막은 칸이 있으면 도착해서 막혔을 때(_avoid_give_up)처럼 그 부분을 기억한다."""
        if not self.params.clean_rejoin_check or k not in job.avoid_retry:
            return False
        why, hit = self._rejoin_why(m, job, job.segs[k], 0.0, self._avoid_map(m))
        if not why:
            return False
        self._rejoin_skip(m, job, k, why, hit)
        return True

    def _rejoin_skip(self, m, job, k: int, why: str, hit) -> None:
        """보내지 않은 다시 시도 줄 k를 건너뜀으로 적는다. 받은 적 없는 줄이므로 로봇 자리와 상관없이 닦은 부분은 없다."""
        # 사건의 구간은 기록된 다시 시도 구간 그대로(_avoid_give_up과 같이 RETRY와 짝을 맞춘다)
        self._avoid_note(m, job, k, *job.avoid_retry[k][1:], why)
        self._avoid_keep(m, job, *job.segs[k], hit, why)
        self._avoid_drop(m, job, k, 0.0)

    def _avoid_line_no(self, job, k: int) -> int:
        """바퀴 끝 다시 시도 줄과 기억한 구간에서 잘린 뒷부분은 원래 줄 번호로 적는다."""
        return job.avoid_retry[k][0] if k in job.avoid_retry else job.avoid_piece.get(k, k)

    # ---- 바퀴 끝(줄과 가장자리를 다 쓴 뒤): 건너뛴 구간을 짧은 줄로 한 번씩 다시 보낸다 ----
    def _avoid_retry_start(self, m, job) -> bool:
        if (not self.params.clean_avoid or not job.avoid_gaps or job.avoid_retried
                or job.homing):
            return False
        job.avoid_retried = True
        gaps, job.avoid_gaps = job.avoid_gaps, []
        for line, p0, p1 in gaps:
            k = len(job.segs)
            job.segs.append((p0, p1))
            job.avoid_retry[k] = (line, p0, p1)
            job.queue.append(k)
            self._event("INFO", "CLEAN_AVOID_RETRY", f"line {line} ({p0[0]:.3f}, {p0[1]:.3f})-"
                        f"({p1[0]:.3f}, {p1[1]:.3f}): tries again at the end of the lap", m.name)
        return True

    def _avoid_retry_refused(self, m, job, k: int, why: str) -> bool:
        """다시 시도 줄이 미루기 상한을 넘겨 포기되면 CLEAN_SKIPPED로도 남긴다."""
        if k not in job.avoid_retry:
            return False
        line, p0, p1 = job.avoid_retry[k]
        # 다시 시도는 한 번뿐: 미루기 상한의 건너뜀 목록(다음 바퀴로 넘김)에 남기지 않는다
        if k in job.skipped:
            job.skipped.remove(k)
        self._event("WARN", "CLEAN_SKIPPED", f"line {line} ({p0[0]:.3f}, {p0[1]:.3f})-"
                    f"({p1[0]:.3f}, {p1[1]:.3f}): {why}", m.name)
        return True

    def _avoid_reset(self, job) -> None:
        job.avoid_gaps, job.avoid_retried, job.avoid_retry = [], False, {}
        job.avoid_rounds = {}
        job.avoid_piece, job.avoid_cut_due = {}, bool(job.avoid_kept)
