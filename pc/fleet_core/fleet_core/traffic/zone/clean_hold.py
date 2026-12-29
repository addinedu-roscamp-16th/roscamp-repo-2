# ---- 줄을 막은 지점이 늦게 풀릴 때(clean_hold_eta) 믹스인: 서서 기다리지 않고 닦을 수 있는 곳을 닦는다 ----
from __future__ import annotations

from fleet_core.fleet_map import NAV_GOAL
from fleet_core.traffic.mission import AT_STATION, DOCKING

from .routes import eta_speed


class CleanHold:
    """지점이 풀릴 때까지의 예상 시간은 운반 로봇의 속도가 아니라 청소 로봇이 다음에 할 일을 고르는 데만 쓴다."""

    def _hold_left_s(self, node: str, now: float) -> float | None:
        """남이 쥔 지점이 풀릴 때까지의 예상 시간(s). 모르면 None."""
        h = self._robots.get(self.grants.node_holder(node))
        if h is None or not h.available:
            return None
        p = self.params
        if h.phase in (DOCKING, AT_STATION) and h.dest in self.site.stations:
            use = self._dock_uses.get(self.site.stations[h.dest].dock)
            if use is None or use.holder != h.name:
                return None
            return max(0.0, use.mean_s(p.dock_wait_estimate_s) - (now - use.since))
        route = h.route
        if route is None or route.stale or h.goal is None or route.goal == node or self._held_up(h):
            return None
        gap, pose = p.node_clear_m, self.site.node_pose(node)
        eta = self.eta_to_point(h.name, *pose, gap)
        if eta is None:
            return None
        # 놓는 거리 안에 드는 때부터 벗어날 때까지. 이미 안이면 길게 잡힌다
        return eta + 2 * gap / eta_speed(p, NAV_GOAL)

    def _clean_hold_long(self, m, leg, why: str, now: float) -> bool:
        """줄이 남이 쥔 지점에 막혔고 그 가운데 늦게(또는 언제인지 모르게) 풀릴 것이 있다."""
        if not self.params.clean_hold_eta or leg is None or " is held by " not in why:
            return False
        left = [self._hold_left_s(n, now) for n in leg.nodes
                if self._held_against(m, n, leg.points, "")]
        return any(s is None or s > self.params.clean_hold_eta_s for s in left)

    def _clean_hold_trim(self, m, job, k: int, why: str) -> bool:
        """줄 k에서 남이 쥔 지점과 쥔 로봇에 걸리는 부분만 빈틈으로 남긴다(clean_trim_parked와 같은 방식, 한 바퀴에 줄마다 한 번)."""
        return k not in job.trimmed and self._trim_line(
            m, job, k, self._hold_away(), why, lambda leg: bool(self._clean_conflict(m, leg)))

    def _hold_away(self) -> list:
        """운반 로봇이 쥔 지점과 그 로봇의 자리에서 띄울 (점, 거리)."""
        if not self.params.clean_hold_eta:
            return []
        holders = {self.grants.node_holder(n) for n in self.site.nodes} - set(self._cleaners) - {""}
        return [q for name in sorted(holders) for q in self._avoid_parked(self._robots[name])]
