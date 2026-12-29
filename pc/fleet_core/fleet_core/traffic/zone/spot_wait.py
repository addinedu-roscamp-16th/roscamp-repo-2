# ---- 곧 비워질 대기 자리 기다리기(queue_spot_wait) 믹스인 ----
from __future__ import annotations

import math
from dataclasses import dataclass

from fleet_core.fleet_map import SHARED, shortest_path
from fleet_core.traffic.mission import BLOCKED, SELF_RECOVERING, TO_OUTBOUND, TO_WORK

from .routes import ARRIVE, speed

# 이보다 오래 안 본 기다림 기록은 끝난 것으로 본다(서서 기다리는 동안은 tick마다 본다)
SPOT_WAIT_GAP_S = 2.0


@dataclass
class SpotWait:
    spot: str
    node: str
    dest: str
    since: float
    seen: float
    ended: bool = False
    freed: bool = False  # 기다리던 자리가 비어서 끝났다: 선 자리에서 그 자리를 먼저 고른다


class SpotWaits:
    """줄 아닌 스테이션(출고)으로 가는 로봇이 노드에 서 있고,
    남이 쥔 것을 빼고 잰 가장 싼 대기 자리를 남이 지나가며 쥐었고,
    그 로봇이 그 자리에 곧(queue_spot_soon_s 안) 닿으면
    다른 자리 · 주차를 고르지 않고 선 자리에서 기다린다.
    비면 그 자리를 먼저 고른다. queue_spot_wait_max_s가 지나면 지금 규칙으로 돌아간다.
    기다림은 후보를 내지 않는 것뿐이고 쥔 것은 그대로다.

    교착: 기다리는 로봇은 대기 그래프(_wants)에 들지 않는다.
    그래서 주인이 나아가지 못하는 동안(구역 · 노드 · 차례 대기, base 끝 대기, BLOCKED · RECOVERING 보고)에는
    기다림을 시작하지도 잇지도 않는다(_held_up). 주인이 막힘 없이 달리는 동안만 기다리므로
    기다리는 로봇이 쥔 것을 주인이 기다리는 순환이 생기지 않는다.
    끝 사건(QUEUE_SPOT_WAIT_END)은 기다림마다 한 번 나온다.
    _spot_wait_watch가 후보 고르기 밖의 빠지는 길을 닫는다.
    """

    def _spot_wait(self, m, station) -> tuple[bool, str]:
        """(기다리나, 먼저 고를 대기 자리). 끄면 (False, "")."""
        p, now = self.params, self._clock()
        if (not p.queue_spot_wait or station.line or not self._on_node(m)
                or m.avoid.retreat_to):
            return False, ""
        sw = m.spot_wait
        if sw is not None and (now - sw.seen > SPOT_WAIT_GAP_S or sw.node != m.node):
            self._spot_wait_end(m, now, "left the wait")
            sw = m.spot_wait = None
        reserved = self._reserved(m)
        prices = {spot: self._free_price(m, spot) for spot in station.queue
                  if spot not in reserved}
        best = min(prices, key=lambda spot: (prices[spot], spot), default=None)
        if best is None or math.isinf(prices[best]):
            self._spot_wait_end(m, now, "no way to a waiting spot")
            return False, ""
        holder = self._robots.get(self.grants.node_holder(best))
        if holder is None or holder is m:
            self._spot_wait_end(m, now, f"{best} is free", freed=True)
            sw = m.spot_wait
            return False, best if sw is not None and sw.freed and sw.spot == best else ""
        soon = self._frees_in(holder, best)
        if sw is None:
            if soon is None or soon > p.queue_spot_soon_s:
                return False, ""
            sw = m.spot_wait = SpotWait(best, m.node, m.dest, now, now)
            self._event("INFO", "QUEUE_SPOT_WAIT", f"waits at {m.node} for {best}: {holder.name} "
                        f"passes it in {soon:.1f} s", m.name)
        if sw.ended:
            sw.seen = now
            return False, ""
        if sw.spot != best or soon is None:
            why = (f"{holder.name} cannot move on" if self._held_up(holder)
                   else f"{best} is not freed by a passing robot")
            self._spot_wait_end(m, now, why)
            return False, ""
        if now - sw.since >= p.queue_spot_wait_max_s:
            self._spot_wait_end(m, now, f"{best} is still held by {holder.name}")
            return False, ""
        sw.seen = now
        if m.watch.wait.since is None:
            m.watch.wait.since = now
        m.watch.wait.key = (best,)
        return True, ""

    def _free_price(self, m, spot: str) -> float:
        """남이 쥔 것을 빼고 잰 길 값(s): 비어 있으면 어느 자리가 가장 싼가."""
        p, now, barred = self.params, self._clock(), m.name in self._cleaners

        def cost(edge) -> float:
            if self._blocked.get((edge.a, edge.b), 0.0) > now:
                return math.inf
            if barred and any(self.site.zones[z].kind != SHARED for z in edge.zones):
                return math.inf
            return edge.price_m / speed(p, edge.mode)
        edges = shortest_path(self.site, m.node, spot, cost)
        return math.inf if not edges else sum(cost(edge) for edge in edges)

    def _spot_wait_end(self, m, now: float, why: str, freed: bool = False) -> None:
        sw = m.spot_wait
        if sw is not None:
            sw.seen = now
        if sw is not None and not sw.ended:
            sw.ended, sw.freed = True, freed
            if m.watch.wait.key == (sw.spot,):
                m.watch.wait.clear()
            self._event("INFO", "QUEUE_SPOT_WAIT_END", f"{why} after {now - sw.since:.1f} s",
                        m.name)

    def _spot_wait_watch(self, m) -> None:
        """후보 고르기 밖으로 빠지면(격리 · 끊김 · 목적지 바뀜 · 위치 잃음) 끝 사건을 낸다."""
        sw = m.spot_wait
        if sw is None or sw.ended:
            return
        now = self._clock()
        if not m.available:
            self._spot_wait_end(m, now, "robot is not available")
        elif m.phase not in (TO_WORK, TO_OUTBOUND) or m.dest != sw.dest:
            self._spot_wait_end(m, now, "destination changed")
        elif self._localizing(m):
            self._spot_wait_end(m, now, "robot is localizing")
        elif m.goal is not None or m.route is not None:
            self._spot_wait_end(m, now, "left with a route")
        elif not self._on_node(m) or m.node != sw.node:
            self._spot_wait_end(m, now, "left the wait")

    def _held_up(self, h) -> bool:
        """h가 나아가지 못한다(구역 · 노드 · 차례 대기, base 끝 대기, 막힘 · 스스로 비킴 보고).
        base 끝 대기는 갱신 수락을 기다리는 동안 이전 주문 쪽(mo.before의 끝 칸)도 본다."""
        mo = h.move_order
        return (h.name in self._wants or h.name in self.grants.waiting()
                or h.watch.wait.since is not None
                or h.report.robot_state in (BLOCKED, SELF_RECOVERING)
                or (mo is not None and (mo.waiting
                                        or (mo.before is not None and mo.before[2]))))

    def _frees_in(self, h, spot: str):
        """h가 쥔 대기 자리 spot을 지나가며 놓을 ETA(s). 설 것 같거나 기다리는 중이면 None."""
        route = h.route
        if (route is None or route.stale or route.goal == spot or not h.available
                or h.goal is None or self._held_up(h)):
            return None
        index = next((i for i, edge in enumerate(route.edges) if edge.b == spot), None)
        if index is None:
            return None
        if index < route.done:
            return 0.0  # 이미 지나갔고 놓기만 남았다
        return self._eta_left_s(h, route, index + 1, ARRIVE)
