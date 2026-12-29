# ---- 합류 감속(merge_slowdown) 믹스인: 대기 지점 바로 앞에서만 줄여, 곧 빌 도크 앞에 서지 않고 들어간다 ----
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from fleet_core.common.commands import PaceCmd
from fleet_core.fleet_map import DOCK, DOCK_IN, NAV_GOAL
from fleet_core.fleet_map.geometry import point_segment_distance
from fleet_core.traffic.mission import AT_STATION, DOCKING, TO_OUTBOUND, TO_WORK

from .robots import ORDER
from .routes import ARRIVE, eta_speed, stretch_end

USES_KEPT = 3  # 도크 점유 시간은 마지막 이만큼의 평균으로 본다(잰 적이 없으면 dock_wait_estimate_s)
PACE_PERIOD_S = 1.0  # 속도를 이보다 자주 바꿔 보내지 않는다(풀 때는 바로)
PACE_STEP_MPS = 0.01  # 이보다 덜 바뀐 속도는 보내지 않는다


@dataclass
class DockUse:
    """한 도크의 점유: 도킹을 시작한 로봇과 시각, 지난 점유 시간(도킹 시작부터 구역을 놓을 때까지)."""
    holder: str = ""
    since: float = 0.0
    past: deque = field(default_factory=lambda: deque(maxlen=USES_KEPT))

    def mean_s(self, first: float) -> float:
        return sum(self.past) / len(self.past) if self.past else first


class MergePace:
    """허락은 구역 잠금이 그대로 정한다. 여기서는 허락을 기다릴 로봇의 속도 상한만 낸다(PaceCmd, 0이면 풀기)."""

    def _merge_pace(self, now: float) -> None:
        for m in self._robots.values():
            if m.name not in self._cleaners:
                self._send_pace(m, self._merge_speed(m, now), now)

    def _watch_dock_uses(self, now: float) -> None:
        for station in self.site.stations.values():
            self._watch_dock_use(station, now)

    def _watch_dock_use(self, station, now: float) -> None:
        use = self._dock_uses.setdefault(station.dock, DockUse())
        holders = self.grants.holders(self.site.nodes[station.dock].zone)
        if use.holder and use.holder not in holders:
            use.past.append(now - use.since)
            use.holder = ""
        for name in holders:
            m = self._robots[name]
            if not use.holder and m.dest == station.id and m.phase in (DOCKING, AT_STATION):
                use.holder, use.since = name, now

    def _dock_free_in(self, m, station, now: float):
        """도크 구역이 빌 때까지 남은 시간(s). 쥔 로봇이 하나가 아니거나 내 앞 차례가 또 있으면 None."""
        holders = [h for h in self.grants.holders(self.site.nodes[station.dock].zone) if h != m.name]
        use = self._dock_uses[station.dock]
        mean = use.mean_s(self.params.dock_wait_estimate_s)
        if len(holders) != 1:
            return None
        h = self._robots[holders[0]]
        if not h.available or any(o is not h for o in self._ahead(m, station.id)):
            return None
        if use.holder == h.name:
            return max(0.0, mean - (now - use.since))
        route = h.route
        if route is None or route.stale or route.goal != station.dock or self._held_up(h):
            return None
        end = len(route.edges) - (route.edges[-1].mode == DOCK_IN)
        return self._eta_left_s(h, route, end, ARRIVE) + mean

    def _merge_speed(self, m, now: float) -> float:
        """m의 속도 상한(m/s). 줄이지 않으면 0.

        대기 지점까지 merge_zone_m 안이고, 청소 줄과 겹치지 않고, 늦추면 서지 않고 들어갈 수 있을 때만 낸다."""
        route, mo, p = m.route, m.move_order, self.params
        if (not self.running or not m.available or route is None or route.stale or mo is None
                or mo.waiting or mo.broken or m.goal is None or m.goal.mode != ORDER
                or m.phase not in (TO_WORK, TO_OUTBOUND)):
            return 0.0
        station = self.site.stations[m.dest]
        if route.goal != station.dock:
            return 0.0
        # 대기 지점: 도크가 든 마지막 구간의 시작
        gate, end = route.done, stretch_end(self.site, route.edges, route.done)
        while end < len(route.edges):
            gate, end = end, stretch_end(self.site, route.edges, end)
        if route.granted > gate or gate <= route.done:
            return 0.0
        # 도크를 비워 주는 중이거나 쥔 지점을 남이 기다리면 늦추지 않는다
        held = set(self.grants.nodes_of(m.name))
        if (any(self.site.zones[z].kind == DOCK for z in self.grants.held_by(m.name))
                or any(held & set(want.nodes) for name, want in self._wants.items() if name != m.name)):
            return 0.0
        free = self._dock_free_in(m, station, now)
        left = self._eta_left_s(m, route, gate, ARRIVE)
        speed = eta_speed(p, NAV_GOAL)
        if free is None or free <= left or left * speed > p.merge_zone_m or self._on_clean_line(m):
            return 0.0
        slow = speed * left / free
        return slow if slow >= p.merge_min_speed_mps else 0.0

    def _on_clean_line(self, m) -> bool:
        """m이 선 자리가 청소 줄을 막는다(청소 로봇이 없으면 False)."""
        plan = self._clean_plan
        return plan is not None and any(
            point_segment_distance((m.x, m.y), a, b) <= self.params.clean_conflict_reach_m
            for a, b in plan.lines)

    def _send_pace(self, m, speed: float, now: float) -> None:
        key = m.move_order.id if m.move_order is not None else None
        last, at = (m.pace[1], m.pace[2]) if m.pace is not None and m.pace[0] == key else (0.0, 0.0)
        if speed == last or (speed and last and (now - at < PACE_PERIOD_S
                                                 or abs(speed - last) < PACE_STEP_MPS)):
            return
        m.pace = (key, speed, now)
        if key is None or m.goal is None:
            return  # 주문이 끝나면 로봇 쪽 상한도 끝난다
        self._out.append(PaceCmd(m.name, m.goal.id, speed))
        if speed and not last:
            self._event("INFO", "MERGE_SLOWDOWN",
                        f"slows to {speed:.3f} m/s to reach {m.dest} when its dock is free", m.name)
