# ---- 도크 출구 계획 실패 믹스인(dock_exit_replan, 12-13) ----
# 도크 노드 위에 선 로봇이 그 도크를 떠나는 계획기 다리(Nav2 goal)에서 막히면, 계획기가 도크 둘레 keepout 사이에서
# 길을 못 짠 것으로 본다(12-12 Gazebo W 출구 갇힘). 그 로봇에게만 그 다리를 닫고, 둘레 이음은 막힘 표시하지 않으며,
# 물러나지 않고(이미 도크 노드 위다) CheckClear 없이 다른 길(v7: 고정 길 W -> W_X)을 고른다.
# 닫은 다리는 로봇이 도크 노드를 떠나거나 blocked_retry_max_s가 지나면 다시 연다
from __future__ import annotations

from fleet_core.fleet_map import AT_DOCK, NAV_GOAL
from fleet_core.traffic.mission import BLOCKED


class DockExit:
    # ---- 켜져 있고, 지금 BLOCKED이며, 도크 노드 위에서 그 도크를 떠나는 지도의 계획기 다리이고, 도크에 다른 출구가
    # 있으면 그 다리. 오래 이어진 자가 복구와 나눈 goal의 첫 조각(지도에 없는 이음)은 지금처럼 막힘 표시 ----
    def _dock_exit(self, m):
        route = m.route
        if (not self.params.dock_exit_replan or m.report.robot_state != BLOCKED
                or route is None or route.done >= len(route.edges)):
            return None
        edge, site = route.edges[route.done], self.site
        if (edge.mode != NAV_GOAL or not edge.a or edge.a not in site.nodes
                or site.nodes[edge.a].kind != AT_DOCK or site.edge(edge.a, edge.b) is not edge
                or m.node != edge.a or not self._on_node(m)):
            return None
        # 다른 출구가 없으면 닫을 수 없다(갈 길이 없어진다): 지금처럼 막힘 표시
        if not any(other.a == edge.a and other.b != edge.b for other in site.edges()):
            return None
        return edge

    # ---- 그 로봇에게 그 다리만 닫고 다른 길로 ----
    def _dock_exit_failed(self, m, edge, now: float, point) -> None:
        limit = self.params.blocked_retry_max_s
        m.avoid.exit_shut = ((edge.a, edge.b), now + limit)
        seen = f", sees something at ({point[0]:.2f}, {point[1]:.2f})" if point is not None else ""
        self._event("WARN", "DOCK_EXIT_PLAN_FAIL",
                    f"{edge.a}->{edge.b} shut for it until it leaves {edge.a} or {limit:.0f} s pass, "
                    f"at ({m.x:.2f}, {m.y:.2f}){seen}; no marks, no backing out", m.name)
        self._cancel_goal(m)
        self._event("INFO", "REROUTE", f"another way to {m.route.goal}", m.name)
        self._drop_route(m)

    # ---- 도크 노드를 떠났거나 기한이 지나면 다시 연다 ----
    def _dock_exit_watch(self, m, now: float) -> None:
        shut = m.avoid.exit_shut
        if shut is None:
            return
        (dock, out), until = shut
        if now < until and m.node == dock and self._on_node(m):
            return
        m.avoid.exit_shut = None
        why = (f"after {self.params.blocked_retry_max_s:.0f} s" if now >= until else f"left {dock}")
        self._event("INFO", "DOCK_EXIT_REOPENED", f"{dock}->{out} {why}", m.name)

    # ---- 길 값에서 닫은 다리 ----
    @staticmethod
    def _shut_exit(m, now: float):
        shut = m.avoid.exit_shut
        return shut[0] if shut is not None and now < shut[1] else None
