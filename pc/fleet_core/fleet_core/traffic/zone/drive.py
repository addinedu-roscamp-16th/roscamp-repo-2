# ---- 로봇 단계 진행과 이동, 도킹 명령 믹스인 ----
from __future__ import annotations

import math

from fleet_core.common.commands import DockCmd
from fleet_core.fleet_map import DOCK_IN, NAV_GOAL, RETREAT
from fleet_core.traffic.mission import (
    DOCK,
    DOCKING,
    MOVE,
    PARKED,
    TO_OUTBOUND,
    TO_PARK,
    TO_WORK,
)

from .goals import FRONT_FACING_RAD
from .robots import ORDER, Goal
from .routes import move_command, next_edge, retreat_command, segment_end


# ---- 단계가 바뀌는 동안 step 반복과 단계별 처리 ----
class Drive:
    def step(self, robot) -> None:
        m = self._robots.get(robot)
        if m is None or not m.available:
            return
        if self._localizing(m):
            self._wait_localizing(m)
            return
        if self._held(m) and m.goal is None:
            return  # 모드가 맞을 때까지(비상정지 막음 · 정지 뒤 확인 대기도) 새 goal을 내지 않는다. 보내지 않았으니 멈춤 감시도 재시도도 없다 (RQ-F2)
        if robot in self._cleaners:
            self._clean_step(m)
            return
        for _ in range(4):
            before = (m.phase, m.dest)
            self._step_phase(m)
            if (m.phase, m.dest) == before:
                break

    def _step_phase(self, m) -> None:
        now = self._clock()
        if m.goal is not None:
            if m.result_lost_at is not None:
                return  # 결과 모름: 새 goal도 order 갱신도 보내지 않는다(IR-62)
            if self._leave_standby(m):
                return
            if m.goal.mode == ORDER:
                self._extend_order(m)
            return
        if now < m.retry_at or now < m.avoid.yield_until:
            return
        if m.phase in (TO_WORK, TO_OUTBOUND, TO_PARK):
            self._drive(m)
        elif m.phase == DOCKING:
            if m.watch.redock.key and self._reapproach(m):
                return
            self._send_dock(m, m.dest)

    def _send_dock(self, m, dock_id: str) -> None:
        goal_id = self._next_goal_id()
        self._set_goal(m, Goal(DOCK, goal_id))
        self._out.append(DockCmd(m.name, goal_id, dock_id))

    # ---- 도크 앞 자리에 섰다: 마커 쪽으로 돈 채 Dock을 부른다 (S7-2) ----
    def _dock_from_front(self, m) -> None:
        route = m.route
        dock = route.edges[route.sent].b
        off = abs(math.remainder(m.yaw - self.site.fronts[dock].yaw, math.tau)) > FRONT_FACING_RAD
        if off and not m.heard_since_success:
            return  # 선 뒤 보고를 한 번 더 듣고 정한다(회전 전 방향일 수 있다)
        self._drop_route(m)
        if not self._on_node(m):
            return  # 앞 자리에 서지 못했다: 다음 차례에 다시 짠다
        if off:
            m.attempts = m.front_misses  # 회전이 '도착한 셈'으로 끝나 지워진 시도 수를 잇는다
            self._goal_failed(m, "NOT_FACING_MARKER")  # 다음 차례에 선 자리에서 다시 돈다
            m.front_misses = m.attempts if m.attempts <= self.params.move_retry_limit else 0
            return
        m.front_misses = 0
        self._stop_wanting(m)
        m.docking_to = dock
        self._event("INFO", "DOCK_FRONT", f"faces the marker at {m.node}, docks into {dock}",
                    m.name)
        if dock in self.site.parking:
            # 주차, 또는 스테이션이 빌 때까지 기다리러 칸에 들어간다(standby). 마커 도킹 (S7-4)
            self._send_dock(m, self.site.dock_ids[dock])
        else:
            self._arrive(m)

    # ---- route 따라 주행하고 새 route로 바꾸기 ----
    def _drive(self, m) -> None:
        route = m.route
        if route is not None:
            if self._leave_standby(m):
                return
            if route.stale and not route.finished and self._switch(m):
                return
            if route.sent < route.granted:
                self._send(m)
                return
            if not route.finished and self._take(m, route) is None:
                self._send(m)
                return
            self._drop_route(m)
        if self._at_purpose(m):
            self._arrive(m)
            return
        route = self._choose(m)
        if route is not None:
            m.route = route
            self._send(m)

    def _switch(self, m) -> bool:
        fresh = self._choose(m)
        if fresh is None:
            self._stop_wanting(m)
            return False
        m.route = fresh
        self._send(m)
        return True

    # ---- 주차하러 가다가 대기 자리가 비면 그리로 돌리기 ----
    def _leave_standby(self, m) -> bool:
        route, goal = m.route, m.goal
        if (self._held(m) or route is None or not route.standby or route.finished
                or m.phase not in (TO_WORK, TO_OUTBOUND)):
            return False
        mo = m.move_order
        if goal is not None and mo is not None and mo.before is not None:
            return False
        after = self._held_end(m) if self.params.use_order_model else 0
        if goal is not None and not after and not (goal.kind == MOVE
                                                   and self._mode(m) == NAV_GOAL):
            return False
        waited = self.grants.waiting().get(m.name)
        fresh, _ = self._grab(m, self._station_spots(m), after)
        if fresh is None:
            self.grants.note_waiting(m.name, waited)
            return False
        self._event("INFO", "STANDBY_LEFT", f"{fresh.goal} is free, drops the way to {route.goal}",
                    m.name)
        if after:
            self._turn_order(m, fresh)
            return True
        if goal is not None:
            self._cancel_goal(m)
        m.route = fresh
        self._send(m)
        return True

    # ---- 목적지 도착 판정과 다음 단계 ----
    def _at_purpose(self, m) -> bool:
        if not self._on_node(m) or m.avoid.retreat_to:
            return False
        if m.phase == TO_PARK:
            return m.node in self.site.parking
        return m.node == self.site.stations[m.dest].dock

    def _arrive(self, m) -> None:
        self._stop_wanting(m)
        if m.phase == TO_PARK:
            m.phase = PARKED
        elif m.phase == TO_OUTBOUND or m.dispatch or self._open_calls:
            m.phase = DOCKING
        else:
            self._head_for(m, TO_PARK, None)

    # ---- 다음 구간을 이동 또는 물러나기 명령으로 보내기 ----
    def _send(self, m) -> None:
        if m.route.edges[m.route.sent].mode == DOCK_IN:
            self._dock_from_front(m)
            return
        m.docking_to = ""  # 앞 자리를 떠난다
        if m.route.edges[m.route.sent].b != m.node:
            m.front_misses = 0  # 다른 자리로 간다(선 자리 회전만 이어 센다)
        if self.params.use_order_model:
            self._send_order(m)
            return
        route = m.route
        start = route.sent
        end = segment_end(self.site, route.edges, start, route.granted)
        edges = route.edges[start:end]
        goal_id = self._next_goal_id()
        mode, target = edges[0].mode, edges[-1].b
        if mode == RETREAT:
            self._out.append(retreat_command(self.params, m.name, goal_id, edges, m.x, m.y))
            self._event("INFO", "RETREAT_START", f"backs to {target}", m.name)
        else:
            after = next_edge(self.site, route, end)
            self._out.append(move_command(self.site, m.name, goal_id, edges, m.x, m.y, after,
                                          self._goal_priority(m)))
            code = "NAV_GOAL_SENT" if mode == NAV_GOAL else "FOLLOW_SENT"
            self._event("INFO", code, f"to {target}", m.name)
        self._set_goal(m, Goal(RETREAT if mode == RETREAT else MOVE, goal_id, end, target, mode))
        route.sent = end
