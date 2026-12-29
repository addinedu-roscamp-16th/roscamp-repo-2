# ---- 시작 보고, 통신 끊김, 운영자 치우기 믹스인 ----
from __future__ import annotations

from fleet_core.common.commands import DispatchResult
from fleet_core.common.validate import checked, clear_problem, text
from fleet_core.traffic.mission import (
    COMM_LOST,
    LOCALIZING,
    ON_A_GOAL,
    OUT_OF_SERVICE,
    RECOVERING,
)

from .robots import Report, Robot


# ---- 보고하지 않는 로봇과 통신 끊김 감지 ----
class Health:
    def _check_startup(self, now: float) -> bool:
        if self._started is None:
            self._started = now
        missing = [m.name for m in self._robots.values()
                   if not m.placed and m.health.fault != OUT_OF_SERVICE
                   and m.name not in self._joining]
        if (missing and not self._startup_warned
                and now - self._started > self.params.startup_wait_s):
            self._startup_warned = True
            self._event("WARN", "ROBOT_NOT_REPORTING", f"no usable report from {missing}")
        return not missing

    def _check_comm(self, now: float) -> None:
        for m in self._robots.values():
            if (m.placed and not m.health.fault and m.health.comm != COMM_LOST
                    and now - m.report.last_seen > self.params.comm_timeout_s):
                m.health.comm = COMM_LOST
                m.called = False
                self._stop_wanting(m)
                self._event("WARN", "COMM_LOST", f"no state for {now - m.report.last_seen:.1f} s, "
                            f"keeps {list(self.grants.held_by(m.name))}"
                            f"{self._hold_base(m, now)}", m.name)

    # ---- 통신 복구 뒤 위치 확인과 route 재개 ----
    def _begin_recovery(self, m) -> None:
        m.health.comm = RECOVERING
        m.health.recover_at = self._clock() + self.params.recover_check_s
        if m.goal:
            self._cancel_goal(m)
        self._event("INFO", "COMM_RESTORED", "checks where it stands", m.name)

    def _finish_recoveries(self, now: float) -> None:
        fresh = self.params.recover_check_s / 2
        for m in self._robots.values():
            if (m.health.comm == RECOVERING and now >= m.health.recover_at
                    and m.report.robot_state != LOCALIZING
                    and now - m.report.last_seen <= fresh):
                self._resume(m)

    def _resume(self, m) -> None:
        m.health.comm = ""
        self._resume_route(m)

    # ---- 서 있는 동안 지나간 칸을 위치로 다시 맞추고 남은 길을 다시 보내게 한다(통신 복구 · 비상정지 풂) ----
    def _resume_route(self, m) -> None:
        self._reset_stall(m)
        route = m.route
        if route is None:
            return
        tolerance = self.params.arrival_tolerance_m
        for index in range(route.granted - 1, route.done - 1, -1):
            if self._edge_reached(m, route.edges[index], tolerance):
                route.done, m.node = index + 1, route.edges[index].b
                break
        route.sent = route.done

    # ---- confirm_clear 입력 검사와 거부 판단 ----
    def confirm_clear(self, robot, zone_ids, note="") -> list[str] | None:
        note = text(note)
        problem = checked(clear_problem, robot, zone_ids, self._robots,
                          lambda zone: zone in self.site.zones)
        self.clear_moving = False
        if problem:
            self.clear_reason = problem
            name = text(robot) if isinstance(robot, str) else ""
            self._event("WARN", "INPUT_REJECTED", f"confirm_clear refused: {problem}: {note}",
                        name if name in self._robots else "")
            return None
        held = self.grants.held_by(robot)
        m = self._robots[robot]
        left = m.base_until - self._clock()
        self.clear_moving = left > 0
        if left > 0:
            refusal = f"it may still be driving to the end of its base for {left:.0f} s"
        else:
            refusal = (f"no zones listed while it holds {list(held)}"
                       if held and not zone_ids else "")
        self.clear_reason = refusal
        if refusal:
            self._event("WARN", "CLEAR_REFUSED", f"{refusal}: {note}", robot)
            return None
        # ---- 구역 놓고 OUT_OF_SERVICE로 만들기 ----
        released = [zone for zone in zone_ids if self.grants.release_zone(robot, zone)]
        for node in self.grants.nodes_of(robot):
            self.grants.release_node(robot, node)
        self._stop_wanting(m)
        if m.goal:
            self._cancel_goal(m)
        m.route = None
        m.estop_stopped = False  # 길을 버렸으니 풂 뒤 이어 갈 것도 없다 (ES-09)
        m.clear_n.clear()
        m.health.fault, m.health.fault_reason, m.health.comm = OUT_OF_SERVICE, note, ""
        m.called = m.hold = False
        m.avoid.retreat_to = ""
        self._event("INFO", "ZONES_CLEARED", f"released {released}: {note}", robot)
        still = self.grants.held_by(robot)
        if still:
            self._event("WARN", "ZONES_STILL_HELD", f"{list(still)} stay locked", robot)
        if m.dispatch:
            self._out.append(DispatchResult(m.dispatch.goal_id, False, robot, "ROBOT_REMOVED"))
            m.dispatch = None
        return released

    # ---- 치운 로봇 다시 투입 ----
    def reinstate_refusal(self, robot) -> str:
        m = self._robots.get(robot)
        if m is None:
            return f"no such robot {robot}"
        if m.health.fault != OUT_OF_SERVICE:
            return f"{robot} is {m.state}, not {OUT_OF_SERVICE}"
        held = self.grants.held_by(robot)
        if held:
            return f"{robot} still holds {list(held)}, confirm_clear them first"
        return ""

    def basket_check_refusal(self, robot) -> str:
        """바구니 확인 대기 길로 다시 투입할 수 없는 까닭. 풀 수 있으면 빈 글.
        움직이는 중이라 거절했는지는 basket_check_moving에 둔다(clear_moving과 같은 꼴)."""
        self.basket_check_moving = False
        m = self._robots.get(robot)
        if m is None or not m.basket_check:
            return f"{robot} is not waiting for a basket check"
        fault = m.health.fault
        if fault:
            return f"{robot} is {fault}, clear it first"
        if m.health.comm:  # 통신이 끊겼거나 막 돌아와 위치를 확인하는 중: 멈춰 있는지 알 수 없다
            return f"{robot} is {m.health.comm}, wait until it reports again"
        if not m.placed:  # 보고가 없거나 LOCALIZING뿐: 어디 있는지 모른다 (Ruling F10)
            return f"{robot} is not on the map yet, wait until it reports"
        # fleet이 준 goal이 있거나, 없어도 Pode가 주행 중이라 보고하면 움직이는 중이다
        if m.goal is not None or m.report.robot_state in ON_A_GOAL:
            self.basket_check_moving = True
            return f"{robot} is moving"
        return ""

    def reinstate(self, robot) -> bool:
        if self.reinstate_refusal(robot):
            return False
        old = self._robots[robot]
        heard = old.report
        self._robots[robot] = Robot(robot, x=old.x, y=old.y, yaw=old.yaw,
                                    report=Report(heard.robot_state, heard.battery, heard.charge,
                                                  heard.last_seen))
        self._join_role(self._robots[robot])
        self._wants.pop(robot, None)
        self._joining.add(robot)
        return True
