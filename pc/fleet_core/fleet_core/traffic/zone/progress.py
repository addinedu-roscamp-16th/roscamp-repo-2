# ---- 로봇 상태 보고 처리와 구역 놓기 믹스인 ----
from __future__ import annotations

import math

from fleet_core.fleet_map import NAV_GOAL, RETREAT
from fleet_core.traffic.mission import (
    AT_STATION,
    COMM_LOST,
    DOCK,
    ERROR,
    LOCALIZING,
    NOT_PLACEABLE,
    OUT_OF_SERVICE,
    PARKED,
    ROBOT_ERROR,
    ROBOT_ESTOP,
    SELF_RECOVERING,
)

from .routes import passed
from .stand_wait import StandClock, leg_key

# ---- 노드 키 접두사와 구역 놓는 거리 ----
NODE_KEY = "node:"

# ---- start_settle_s: 보고 간격이 이보다 길면 끊긴 것(보통 0.2 s), 이만큼 기다려도 이어지지 않으면 알리고 보낸다 ----
START_GAP_S = 0.5
START_SETTLE_MAX_S = 30.0


def release_gap(p) -> float:
    return p.zone_clear_m or p.footprint_radius_m + p.release_margin_m


# ---- 상태 보고 받아 배치, 복구, 추적으로 나누기 ----
class Progress:
    # ---- 관제를 켠 뒤 자세 보고가 start_settle_s 동안 끊기지 않은 로봇부터 새 goal을 받는다 ----
    # 켜는 순간에는 PC 프로그램이 한꺼번에 붙어 로봇의 자세가 1 s 넘게 끊기곤 했다(12-23 실물 3 · 4단계)
    def _watch_start(self, m, state: str, now: float) -> None:
        settle, start = self.params.start_settle_s, m.start
        if settle <= 0.0 or start.done:
            return
        if start.since is None:
            start.since = start.steady_from = now
            start.waits = True
            self._event("INFO", "START_SETTLE", f"no goal until its poses come for {settle:g} s without a break",
                        m.name)
        elif state == LOCALIZING or now - m.report.last_seen > START_GAP_S:
            start.steady_from = now
        steady = now - start.steady_from >= settle
        if steady or now - start.since >= START_SETTLE_MAX_S:
            start.waits, start.done = False, True
            if not steady:
                self._event("WARN", "START_NOT_STEADY", f"its poses still break after {START_SETTLE_MAX_S:g} s, "
                            "goes on", m.name)

    def on_robot_state(self, robot, x, y, yaw, state, battery=0.0, obstacle=None,
                       local_yield="", detail="") -> None:
        m = self._robots.get(robot)
        if m is None:
            return
        now = self._clock()
        self._watch_start(m, state, now)
        m.report.last_seen = now
        m.report.robot_state = state
        m.report.obstacle = obstacle
        m.report.local_yield = local_yield if state == SELF_RECOVERING else ""
        self._note_battery(m, battery)
        if state == LOCALIZING:
            if m.result_lost_at is not None:
                self._past_unknown(m, now)  # 좌표를 믿지 않는 보고라도 기한은 본다
            self._note_localizing(m, now)
            m.health.pose_at = None
            m.clear_n.clear()
            return
        self._localized(m)
        if m.health.comm == COMM_LOST:
            m.health.pose_at = None
        self._pose_watch.watch(m, x, y, yaw, now)
        m.x, m.y, m.yaw = x, y, yaw
        if m.stand is None:
            m.stand = StandClock()
        m.stand.see(leg_key(m), x, y, yaw, now)
        m.heard_since_success = True
        lost = m.result_lost_at is not None and not self._past_unknown(m, now)  # 좌표 반영 뒤 기한을 본다
        if lost and m.health.comm != COMM_LOST:
            self._settle_lost(m, now, state)  # 들은 그 순간 정한다. 통신이 끊겼던 로봇은 복구가 끝낸다
        if m.health.fault == OUT_OF_SERVICE:
            return
        self._fail_on_error(m, state, detail)
        if not m.placed:
            self._place(m)
            self._fail_on_error(m, state, detail)  # 이 보고로 올랐으면 바로 본다
        elif m.health.comm == COMM_LOST:
            self._begin_recovery(m)
        elif state == ROBOT_ESTOP:
            # 비상정지로 선 로봇: 위치만 받는다. 서 있는 것이 확실하므로 base 끝까지 갈 시간도 지운다 (ES-09, Q3)
            m.base_until = 0.0
        elif not m.health.fault and not m.health.comm and robot in self._cleaners:
            self._clean_report(m, now)
        elif not m.health.fault and not m.health.comm:
            self._track(m)
            self._note_along(m)
            if m.result_lost_at is None:  # 결과 모름이면 구역을 쥐고 막힘 처리도 하지 않는다
                self._release_behind(m)
            self._watch_outside(m)
            if m.result_lost_at is None:
                self._watch_blocked(m, now)
        elif m.health.fault == ERROR and not m.health.comm and m.goal is None:
            self._return_unreached(m)

    # ---- 지도에 오른 로봇이 ERROR를 처음 보고하면 격리한다. 격리 뒤의 ERROR 보고는 다시 세지 않는다 (RQ-F3) ----
    def _fail_on_error(self, m, state: str, detail: str) -> None:
        if state == ERROR and m.placed and not m.health.fault:
            self._fail(m, ROBOT_ERROR, detail)

    # ---- 지나간 edge만큼 route 진행 ----
    def _track(self, m) -> None:
        route, goal = m.route, m.goal
        if route is None or goal is None or goal.kind == DOCK:
            return
        while route.done < goal.edges - 1:
            edge = route.edges[route.done]
            if edge.mode == NAV_GOAL or not passed(edge, m.x, m.y):
                break
            # 물러나기는 노드 좌표로 잴 거리 안이면 끝냈다는 답을 기다린다
            if edge.mode == RETREAT and self._gap(m, edge.b) <= self.params.release_margin_m:
                break
            m.node = edge.b
            route.done += 1

    # ---- 아직 필요한 구역과 노드 계산 ----
    def _still_needed(self, m) -> tuple[set, set]:
        route = m.route
        zones, nodes = set(), set()
        if m.docking_to:  # 앞 자리에서 도킹하는 동안 도크 노드와 구역 (S7-2)
            nodes.add(m.docking_to)
            zone = self.site.nodes[m.docking_to].zone
            if zone is not None:
                zones.add(zone)
        if route is None:
            return zones, nodes
        edges = route.edges[route.done:route.granted]
        if edges:
            crossed = edges[0].zones
            here = self.site.zone_at(m.x, m.y)
            if edges[0].mode != NAV_GOAL and here in crossed:
                crossed = crossed[crossed.index(here):]
            zones.update(crossed)
            for edge in edges[1:]:
                zones.update(edge.zones)
            nodes.update(edge.b for edge in edges)
        return zones, nodes

    # ---- 지나온 구역과 노드 놓기 ----
    def _release_behind(self, m, keep_route: bool = True) -> list[str]:
        p, site, grants = self.params, self.site, self.grants
        if not self._may_release(m):
            return []
        zones, nodes = self._still_needed(m) if keep_route else (set(), set())
        released = self._release_zones(m, zones)
        parked = m.phase == PARKED and m.node in site.parking and self._on_node(m)
        for node in grants.nodes_of(m.name):
            clear = node not in nodes and ((parked and node != m.node and self._in_bay(m, node))
                                           or self._gap(m, node) >= p.node_clear_m)
            if self._counted(m, NODE_KEY + node, clear):
                grants.release_node(m.name, node)
        return released

    # 자리 잡는 중이거나 쥔 구역 안팎이 애매하면 세지 않는다
    def _may_release(self, m) -> bool:
        p, site = self.params, self.site
        if (self._clock() < m.settle_until
                or all(site.distance_to_zone(m.x, m.y, zone) > p.outside_zone_m
                       for zone in self.grants.held_by(m.name))):
            m.clear_n.clear()
            return False
        return True

    # 필요한 구역(zones) 말고 놓는 거리 밖 구역을 연속 확인 뒤 놓는다
    def _release_zones(self, m, zones) -> list[str]:
        p, site, grants = self.params, self.site, self.grants
        held = grants.held_by(m.name)
        if m.phase == AT_STATION and m.node in site.nodes and not p.zone_clear_m:
            (x, y), gap = site.node_pose(m.node), p.footprint_radius_m + m.dock_error_m
        elif (m.node in site.nodes and not p.zone_clear_m and not self._leaving(m)
              and self._gap(m, m.node) <= p.release_margin_m):
            (x, y), gap = site.node_pose(m.node), release_gap(p)
        else:
            (x, y), gap = (m.x, m.y), release_gap(p)
        released = []
        for zone in held:
            clear = zone not in zones and site.distance_to_zone(x, y, zone) >= gap - 1e-9
            if self._counted(m, zone, clear) and grants.release_zone(m.name, zone):
                released.append(zone)
        return released

    # 허락받은 다음 edge가 남았으면 노드를 떠나는 중으로 본다(애매하면 보고 위치로 잰다)
    @staticmethod
    def _leaving(m) -> bool:
        route = m.route
        return route is not None and route.done < route.granted

    def _in_bay(self, m, node: str) -> bool:
        apart = math.dist(self.site.node_pose(m.node), self.site.node_pose(node))
        return 2 * self._gap(m, m.node) < apart

    # ---- 고장 로봇이 닿지 않은 구역 돌려주기와 연속 확인 횟수 세기 ----
    def _return_unreached(self, m) -> None:
        moved = m.health.fault_xy is None or math.dist(m.health.fault_xy, (m.x, m.y)) > (
            self.params.arrival_tolerance_m)
        if m.report.robot_state in NOT_PLACEABLE or moved or m.health.pose_doubt:
            m.clear_n.clear()
            return
        released = self._release_behind(m, keep_route=False)
        if released:
            m.route = None
            self._event("INFO", "ZONES_RETURNED", f"gives back {released} it did not reach, "
                        f"keeps {list(self.grants.held_by(m.name))}", m.name)

    def _counted(self, m, key: str, clear: bool) -> bool:
        if not clear:
            m.clear_n.pop(key, None)
            return False
        m.clear_n[key] = m.clear_n.get(key, 0) + 1
        if m.clear_n[key] < self.params.release_confirm_samples:
            return False
        del m.clear_n[key]
        return True

    # ---- [충전 끝내기](시험): 배터리가 오르지 않아도 다시 일을 받는다 ----
    def end_charge(self, robot) -> bool:
        m = self._robots.get(robot)
        if m is None or not m.report.charge:
            return False
        m.report.charge = False
        self._event("INFO", "ROBOT_CHARGED", f"{m.report.battery:.0f}%, ended by charge_end", m.name)
        return True

    # ---- 배터리 부족과 충전 완료 기록 ----
    def _note_battery(self, m, battery) -> None:
        m.report.battery = battery
        p = self.params
        if p.battery_low_pct <= 0 or battery <= 0:
            return
        if not m.report.charge and battery <= p.battery_low_pct:
            m.report.charge = True
            self._event("WARN", "ROBOT_BATTERY_LOW", f"{battery:.0f}%, takes no new call",
                        m.name)
        elif m.report.charge and battery >= p.battery_charged_pct:
            m.report.charge = False
            self._event("INFO", "ROBOT_CHARGED", f"{battery:.0f}%", m.name)
