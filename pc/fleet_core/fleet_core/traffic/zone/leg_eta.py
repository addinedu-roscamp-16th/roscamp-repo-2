# ---- 경로로 재는 남은 거리(leg_left)와 경로 ETA(eta_from_plan) 믹스인 ----
from __future__ import annotations

import math
from itertools import pairwise

from fleet_core.fleet_map import NAV_GOAL
from fleet_core.fleet_map.geometry import point_segment_distance

from .robots import ORDER, LegLeft
from .routes import PASS, STOP, _nearest, _pieces, eta_speed, nav_end_s, nav_stretch, travel_s
from .stand_wait import wait_s


class LegEta:
    def _plan_on_leg(self, m):
        """_nav_plan과 같은 검사로 고른 경로(끝 edge 번호, 로봇이 있는 구간 번호, 경로 전체).

        clean_band_from_plan과 상관없다. 검사를 바꾸면 order_answers.py의 _nav_plan도 같이 바꾼다.
        """
        p, plan, route, mo, goal = self.params, m.plan, m.route, m.move_order, m.goal
        if (plan is None or route is None or mo is None
                or goal is None or goal.mode != ORDER or self._mode(m) != NAV_GOAL):
            return None
        cut = next((c for c in mo.cuts[:mo.given] if c[1] <= route.done < c[2]), None)
        if cut is None or (plan.order_id, plan.seq) != (mo.id, cut[0]):
            return None
        if self._clock() - plan.at > p.clean_plan_max_age_s:
            return None
        pts, here = plan.points, (m.x, m.y)
        if math.dist(pts[-1], route.edges[cut[2] - 1].points[-1]) > p.clean_plan_off_m:
            return None
        i = min(range(len(pts) - 1),
                key=lambda j: point_segment_distance(here, pts[j], pts[j + 1]))
        if point_segment_distance(here, pts[i], pts[i + 1]) > p.clean_plan_off_m:
            return None
        return cut[2], i, pts

    def _plan_left_m(self, m):
        """(끝 edge 번호, 보고 경로를 따라 로봇 자리부터 조각 끝까지 남은 길이). 없으면 None."""
        plan = self._plan_on_leg(m)
        if plan is None:
            return None
        end, i, pts = plan
        way = [(m.x, m.y), *pts[i + 1:]]
        return end, sum(math.dist(a, b) for a, b in pairwise(way))

    # ---- ETA: 켜면 nav_goal 첫 조각의 남은 거리를 보고받은 경로 길이로 잰다 ----
    # 끄면 _left_s 그대로다. 끊김 때 base 끝 시간(order_answers.py _hold_base)은 늘 _left_s를 쓴다.
    # eta_expected_wait를 켜면 조각 중간에 선 동안 예상 기다림을 더한다(stand_wait.py)
    def _eta_left_s(self, m, route, end: int, ending: str = PASS) -> float:
        p, eta = self.params, self._drive_left_s(m, route, end, ending)
        if not p.eta_expected_wait or route is not m.route:
            return eta
        return eta + wait_s(m.stand, m, self._clock(), p.person_wait_s, p.blocked_mark_s)

    def _drive_left_s(self, m, route, end: int, ending: str = PASS) -> float:
        base = self._left_s(m, route, end, ending)
        if not self.params.eta_from_plan or route is not m.route:
            return base
        found = self._plan_left_m(m)
        if found is None:
            return base
        p, edges, done = self.params, route.edges, route.done
        chain_end, path_m = found
        chain = done + nav_stretch(edges[done:end]) if end > done else done
        # 보고 경로가 덮는 조각이 nav_goal 사슬과 꼭 맞을 때만 바꾼다(아니면 지금 ETA)
        if chain != chain_end:
            return base
        end_turn = 0.0
        if ending == STOP and chain < end:
            ending = PASS
            if edges[end - 1].mode == NAV_GOAL:
                end_turn = nav_end_s(p, self.site, edges, end, m.x, m.y, m.yaw, STOP)
        adjust = nav_end_s(p, self.site, edges, chain, m.x, m.y, m.yaw, ending)
        nav = path_m / eta_speed(p, NAV_GOAL)
        return max(0.0, nav + adjust) + travel_s(p, edges[chain:end]) + end_turn

    # ---- 기록용: 운반 로봇마다 지금 조각의 남은 거리(결정에 쓰지 않는다) ----
    def leg_left(self) -> tuple:
        legs = (self._leg_left(m) for name, m in self._robots.items()
                if name not in self._cleaners)
        return tuple(leg for leg in legs if leg is not None)

    def _leg_left(self, m):
        p, route, mo, goal = self.params, m.route, m.move_order, m.goal
        if (route is None or mo is None or goal is None or goal.mode != ORDER
                or route.done >= len(route.edges)):
            return None
        cut = next((c for c in mo.cuts[:mo.given] if c[1] <= route.done < c[2]), None)
        if cut is None:
            return None
        edges, here = route.edges[route.done:cut[2]], (m.x, m.y)
        mode = edges[0].mode
        if mode == NAV_GOAL:
            # 지금 ETA(left_s)처럼 가장 가까운 끝점 직선부터
            k, _ = _nearest([(e.points[0], e.points[-1]) for e in edges], m.x, m.y)
        else:
            # route.done은 조각이 끝나야 넘어가므로 조각의 모든 edge 꺾은선에 투영한다
            owner = [j for j, e in enumerate(edges) for _ in _pieces(e)]
            index, s = _nearest([pc for e in edges for pc in _pieces(e)], m.x, m.y)
            k = owner[index]
        straight = (math.dist(here, edges[k].points[-1])
                    + sum(math.dist(e.points[0], e.points[-1]) for e in edges[k + 1:]))
        if mode != NAV_GOAL:
            path, source = max(0.0, sum(e.length for e in edges) - s), "edge"
        else:
            found = self._plan_left_m(m)
            path, source = (None, "line") if found is None else (found[1], "path")
        used, speed = straight if path is None else path, eta_speed(p, mode)
        eta = used / speed
        # 끝 보정: 로봇이 조각을 끝냈다고 알리는 순간까지. nav_goal만 본다. 다음 조각을 이미
        # 보냈으면(goal.edges가 넘어섬) 끝 nav_pass_m 앞에서 넘어가고(-), 아니면 서서 돈다(+).
        # goal.edges는 갱신을 보낼 때 늘어나므로 로봇이 받기 전 · 거절할 때도 넘어감으로 본다
        # (기록용 값의 한계)
        end_s = 0.0
        if mode == NAV_GOAL:
            ending = PASS if cut[2] < goal.edges else STOP
            end_s = nav_end_s(p, self.site, route.edges, cut[2], m.x, m.y, m.yaw, ending)
        pass_m = -end_s * speed if end_s < 0.0 else 0.0
        return LegLeft(m.name, mo.id, cut[0], mode, straight, path, source, used,
                       straight / speed, eta, end_s, max(0.0, used - pass_m),
                       max(0.0, eta + end_s))
