# ---- 홀에서는 미리 서지 않기(clean_no_prewait) 믹스인: 청소 줄을 운반 로봇의 예약 · 앞길 때문에 미리 막지 않는다 ----
from __future__ import annotations

import math
from itertools import pairwise

from fleet_core.fleet_map import FOLLOW_PATH, NAV_GOAL, RETREAT, WAIT
from fleet_core.fleet_map.geometry import point_segment_distance
from fleet_core.traffic.mission import BLOCKED, ON_A_GOAL, SELF_RECOVERING

from .clean_share import LOOK_S, cut, gap_to, ways_gap
from .routes import eta_speed, stretch_end


class CleanPrewait:
    """켜면 청소 줄(돌아가기 포함)에서 남이 쥔 지점 · 앞길 띠 · base 가까움을 보지 않는다.

    남기는 것: 운반 로봇이 설 자리(대기 지점, 도크 앞 자리)는 그 로봇이 오는 동안 비워 두고, 가까이 선 로봇과
    0.30 m 안 다가옴(clean_yield_near_m), 구역 잠금은 그대로 본다. 줄이 아닌 다리는 바꾸지 않는다.
    운반 로봇이 정해진 길로 곧 지날 구간과 겹치는 줄도 바꾸지 않는다: 그 길에서는 충돌 검사가 꺼져 있어 피하거나 서지 않는다.
    쥔 로봇이 이미 지나 뒤에 둔 지점은 어느 다리에서도 예약으로 보지 않고(_left_behind), 남이 예약한 지점 둘레에는
    근접 비키기로 서지 않는다(_leave_reserved).
    """

    # ---- 쥔 로봇이 이미 지나 뒤에 둔 지점 ----
    def _left_behind(self, node: str) -> bool:
        """남이 쥔 지점인데 그 운반 로봇이 이미 지나 뒤에 두었는가. Nav2 goal 하나로 여러 지점을 지나면 goal이 끝날
        때까지 쥐고 있다. 놓는 거리(node_clear_m) 밖이고 남은 길과 보고 경로가 그 지점 둘레(clean_reach_m)에 다시
        들지 않을 때만이다. Nav2로 가는데 보고 경로가 없으면 실제로 지났는지 알 수 없어 아니다. 막혔거나 스스로
        비키는 중, 후진하는 중이면 되돌아올 수 있어 아니다."""
        h, p = self._robots.get(self.grants.node_holder(node)), self.params
        if (not p.clean_no_prewait or h is None or h.name in self._cleaners or not h.available or h.goal is None
                or h.route is None or h.route.stale or h.avoid.retreat_to or self._mode(h) == RETREAT
                or h.report.robot_state in (BLOCKED, SELF_RECOVERING) or self._gap(h, node) < p.node_clear_m):
            return False
        on = self._on_leg(h)
        if on is None:
            return False
        edges, k, pose = h.route.edges, on[1], self.site.node_pose(node)
        if node != edges[k].a and all(node not in (e.a, e.b) for e in edges[h.route.done:k]):
            return False
        plan = self._plan_on_leg(h)
        if plan is None and self._mode(h) == NAV_GOAL:
            return False
        if plan is not None and gap_to(pose, [(h.x, h.y), *plan[2][plan[1] + 1:]]) <= p.clean_reach_m:
            return False
        return self.eta_to_point(h.name, *pose, p.clean_reach_m) is None

    # ---- 근접 비키기로 설 자리: 남이 예약한 지점 둘레면 벗어난 뒤 선다 ----
    def _slip(self) -> float:
        """멈추라고 한 뒤에도 보고 · 취소가 늦은 만큼 더 가는 거리(m)."""
        return LOOK_S * eta_speed(self.params, FOLLOW_PATH)

    def _reserved_at(self, m, pts) -> bool:
        """pts가 남이 예약한 지점의 release_margin_m(지점에 서 있다고 보는 거리) 안에 드는가."""
        return any(self.grants.node_holder(n) not in ("", m.name)
                   and gap_to(self.site.node_pose(n), pts) <= self.params.release_margin_m for n in self.site.nodes)

    def _leave_reserved(self, m, job, other, why: str) -> bool:
        """다가오는 운반 로봇 때문에 줄을 멈추려는데 설 자리가 남이 예약한 지점 둘레면, 멈추지 않고 줄을 따라 더 간다.
        더 가는 길이 그 로봇의 길에서 만남 거리 밖이고 다른 로봇의 자리 · 가까운 로봇의 길과 겹치지 않을 때만이다.
        아니면 False(바로 선다). 우회 다리는 목적지만 Nav2에 보내 남은 길을 모르므로 바로 선다."""
        from .cleaning import LINE
        p = self.params
        if (not p.clean_no_prewait or job.goal_id is None or job.leg is None or job.leg.kind != LINE
                or not (" closes in " in why or why.endswith(" is in its band ahead"))):
            return False
        rest, slip = self._clean_rest(m, job), self._slip()
        if not self._reserved_at(m, cut(rest, slip)):
            return False
        step, length = self._clean_plan.grid.res, sum(math.dist(a, b) for a, b in pairwise(rest))
        for n in range(1, math.ceil(length / step) + 1):
            gone = min(n * step, length)
            way = cut(rest, gone + slip)
            # 설 자리는 gone과 gone + slip 사이다
            if not self._reserved_at(m, self._tail(way, gone)):
                break
        else:
            return False
        for o in self._robots.values():
            if o is m or not o.placed:
                continue
            gap, spot = gap_to((o.x, o.y), way), [(o.x, o.y)]
            band = (self._clean_band(o, full=True) if o is other or gap <= p.clean_yield_near_m else None) or spot
            if ways_gap(way, band) <= (self._band_reach() if o is other else p.clean_conflict_reach_m):
                return False
        return True

    @staticmethod
    def _tail(pts, skip: float) -> list:
        """꺾은선에서 앞 skip(m)을 뺀 나머지."""
        for i, (a, b) in enumerate(pairwise(pts)):
            span = math.dist(a, b)
            if skip < span:
                t = skip / span
                return [(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), *pts[i + 1:]]
            skip -= span
        return [pts[-1]]

    def _no_prewait(self, leg) -> bool:
        from .cleaning import DETOUR, LINE
        return (self.params.clean_no_prewait and leg is not None and leg.kind in (LINE, DETOUR)
                and not self._on_fixed_way(leg.points))

    def _no_prewait_here(self, m, job) -> bool:
        """서 있는 청소 로봇이 곧 다음 줄을 보낼 차례인가. 줄 앞에서 기다리는 중이면 전처럼 앞길을 본다."""
        from .cleaning import LINES
        return (self.params.clean_no_prewait and job.stage == LINES and job.wait_line is None
                and bool(job.queue) and not self._on_fixed_way([(m.x, m.y)]))

    def _on_fixed_way(self, pts) -> bool:
        """운반 로봇이 쥔 길과 다음에 받을 길 가운데 정해진 길(Nav2가 아닌 구간)과 겹치는가."""
        from .cleaning import _segments_gap
        pairs = list(pairwise(pts)) or [(pts[0], pts[0])]
        reach = self.params.clean_conflict_reach_m
        ways = [o.route.edges[o.route.done:stretch_end(self.site, o.route.edges, o.route.granted)]
                for o in self._robots.values() if o.name not in self._cleaners and o.route is not None]
        # 첫 길을 고르는 중이라 route가 없는 로봇은 막혀서 기다리는 구간으로 본다
        ways += [want.fixed for want in self._wants.values()]
        return any(_segments_gap(a, b, c, d) <= reach
                   for way in ways for e in way if e.mode != NAV_GOAL
                   for a, b in pairwise(e.points) for c, d in pairs)

    def _prewait_blocks(self, m, edges) -> tuple:
        """운반 로봇 m이 받으려는 정해진 길의 끝 지점 둘레에 그 지점을 쥐지 않은 청소 로봇이 있으면 그 이름들.
        청소 로봇이 쥐지 않고 지나는 동안 지점이 풀려도, 쥐고 있을 때처럼 벗어날 때까지 그 길을 주지 않는다."""
        if not self.params.clean_no_prewait or m.name in self._cleaners:
            return ()
        ends = {n for e in edges if e.mode != NAV_GOAL for n in (e.a, e.b) if n in self.site.nodes}
        out = []
        for name, job in self._cleaners.items():
            c = self._robots[name]
            if not c.placed:
                continue
            rest, reach = [(c.x, c.y)], self.params.clean_reach_m
            if job.goal_id is not None:
                rest = self._clean_rest(c, job)
            elif c.report.robot_state in ON_A_GOAL:
                reach += self._slip()  # 거둔 goal의 멈춤을 아직 알리지 않았다
            pairs = list(pairwise(rest)) or [(rest[0], rest[0])]
            if any(self.grants.node_holder(n) != name and min(
                    point_segment_distance(self.site.node_pose(n), a, b) for a, b in pairs) <= reach
                   for n in ends):
                out.append(name)
        if out:
            self.grants.note_waiting(m.name, tuple(dict.fromkeys(e.b for e in edges)))
        return tuple(out)

    def _will_stand(self, node: str, robot: str) -> bool:
        """그 로봇이 설 자리인가: 대기 지점, 도크 앞 자리(주차 칸 앞은 그 칸으로 갈 때만)."""
        if self.site.nodes[node].kind == WAIT:
            return True
        m = self._robots.get(robot)
        goal = m.route.goal if m is not None and m.route is not None else ""
        return any(f.node == node and (f.made or dock == goal) for dock, f in self._fronts().items())

    def _fronts(self) -> dict:
        return getattr(self.site, "fronts", {})

    def _front_held(self, m, leg) -> str:
        """다리가 지나는 도크 앞 자리(지도에 만들어 넣은 것이라 다리의 지점에는 없다)를 남이 쥐었거나 기다리면 그 까닭."""
        pts = leg.points
        for node in [f.node for f in self._fronts().values() if f.made]:
            pose = self.site.node_pose(node)
            if len(pts) < 2 or min(point_segment_distance(pose, a, b) for a, b in pairwise(pts)) > self.params.clean_reach_m:
                continue
            holder = self.grants.node_holder(node)
            if holder not in ("", m.name) and not self._left_behind(node):
                return f"{node} is held by {holder}"
            for o in self._robots.values():
                if o.name not in self._cleaners and node in self._wanted(o):
                    return f"{o.name} waits for {node}"
        return ""

    def _prewait_nodes(self, m, leg) -> tuple:
        """줄이 쥘 지점: 남이 쥐었거나 기다리는 지점은 쥐지 않고 지난다."""
        wanted = {n for o in self._robots.values() if o is not m and o.name not in self._cleaners
                  for n in self._wanted(o)}
        held = self.grants.node_holder
        return tuple(n for n in leg.nodes if held(n) == m.name or (held(n) == "" and n not in wanted))
