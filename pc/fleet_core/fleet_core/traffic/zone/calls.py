# ---- 운행 모드, 배차, 호출 처리 믹스인 ----
from __future__ import annotations

from fleet_core.common.commands import NO_ROBOT, RESULT_ESTOP, DispatchFeedback, DispatchResult
from fleet_core.fleet_map import FILL, NAV_GOAL, distance
from fleet_core.traffic.mission import (
    AT_STATION,
    DOCK,
    DOCKING,
    IDLE,
    MOVE,
    OUT_OF_SERVICE,
    PARKED,
    ROBOT_ESTOP,
    STOP,
    TO_OUTBOUND,
    TO_PARK,
    TO_WORK,
)
from fleet_core.traffic.selector import RobotInfo

from .robots import Dispatch


# ---- 운행 모드 바꾸기와 배차 받기 ----
class Calls:
    # ---- 운영 모드가 다른 로봇은 새 호출을 받지 않는다. 하던 일은 그대로 ----
    def set_mode_blocked(self, robot, blocked: bool) -> bool:
        m = self._robots.get(robot)
        if m is None or m.mode_blocked == blocked:
            return False
        m.mode_blocked = blocked
        return True

    # ---- 로봇 모드가 맞기 전에는 새 goal을 내지 않고 새 호출에서 뺀다. 하던 goal은 그대로 (RQ-F2) ----
    def set_mode_wait(self, robot, waiting: bool) -> bool:
        m = self._robots.get(robot)
        if m is None or m.mode_wait == waiting:
            return False
        m.mode_wait = waiting
        return True

    # ---- 수동 출고 승인을 기다리는 Pode는 출고 도크로 가지 않는다. mode_wait와 같은 보류 꼴 (C-05) ----
    def set_manual_hold(self, robot, held: bool) -> bool:
        m = self._robots.get(robot)
        if m is None or m.manual_hold == held:
            return False
        m.manual_hold = held
        return True

    def set_basket_check(self, robot, on: bool) -> None:
        """재시작 뒤 바구니 확인 대기 표시를 켜고 끈다. 새 호출만 받지 않고 길 · 목표 · 점유는 그대로다. 모르는 로봇은 무시한다."""
        m = self._robots.get(robot)
        if m is None:
            return
        m.basket_check = on
        if on or not m.estop_stopped:
            return
        # 비상정지 뒤 판단이 끝났다: 옛 목적지로 가지 않고 받은 길 끝 노드까지 간 뒤 대기 자리로 (ES-09, Critical 3).
        # 판단을 기다린 동안은 물러나기 기다림으로 세지 않았으므로 지금부터 다시 잰다 (재검토 I-1)
        self._resume_route(m)
        m.estop_stopped = False
        self._restart_avoid_waits(m, self._clock())
        if m.phase in (TO_WORK, TO_OUTBOUND, DOCKING):
            self._head_for(m, TO_PARK, None)

    def end_manual_hold(self, robot) -> None:
        """붙잡기를 끄고 출고 배차를 거둔다. 스테이션 붙잡기도 풀어 보통 흐름이 대기 자리로 보내게 한다."""
        m = self._robots.get(robot)
        if m is None:
            return
        m.manual_hold = False
        if m.dispatch:
            self.on_dispatch_cancel(m.dispatch.goal_id)
        m.hold = False

    # ---- 배정 닫기: 열린 호출에 응할 로봇을 고르지 않는다 (RQ-F2) ----
    def set_dispatch_open(self, open_: bool) -> bool:
        if self._dispatch_open == open_:
            return False
        self._dispatch_open = open_
        return True

    # ---- 비상정지 막음 (ES-09): 막음 동안 새 goal · 새 호출 0. stop이면 goal만 거두고 길 · 단계 · 점유는 둔다 ----
    def set_estop_hold(self, hold: bool, stop: bool = False) -> None:
        if hold:
            self._estop_hold = True
            if stop:
                self._estop_stop()
            return
        if not self._estop_hold:
            return
        self._estop_hold = False
        now = self._clock()
        for m in self._robots.values():
            # 물러나기 · 뒤 비기 기다림은 정지 동안 세지 않는다: 풂 때부터 다시 잰다 (최종 리뷰 F3)
            self._restart_avoid_waits(m, now)
            if not m.estop_stopped:
                continue
            self._resume_route(m)  # 서 있는 동안 지나간 칸을 위치로 다시 맞춘다(통신 끊김 복구와 같다)
            if not m.basket_check:
                m.estop_stopped = False  # 다음 step이 남은 길(DOCKING이면 Dock)을 다시 보낸다
            elif m.dispatch:
                # 바구니 확인 대기: 제자리에서 판단을 기다린다. 이름을 댄 호출은 여기서 끝낸다
                self._out.append(DispatchResult(m.dispatch.goal_id, False, m.name, RESULT_ESTOP))
                m.dispatch = None

    def _estop_stop(self) -> None:
        for m in self._robots.values():
            self._cancel_goal(m)  # 통신이 끊긴 로봇에도 낸다
            self._stop_wanting(m)
            if (m.name not in self._cleaners and not m.health.fault
                    and m.phase in (TO_WORK, TO_OUTBOUND, TO_PARK, DOCKING)):
                m.estop_stopped = True
        self._clean_on_stop()  # 청소 로봇은 모드 STOP과 같다

    # ---- 락이 풀린 로봇도 새 호출을 받지 않는다 (W-34) ----
    def set_lock_released(self, robot, released: bool) -> bool:
        m = self._robots.get(robot)
        if m is None or m.lock_released == released:
            return False
        m.lock_released = released
        return True

    def lock_released(self, robot) -> bool:
        m = self._robots.get(robot)
        return m is not None and m.lock_released

    def on_run_mode(self, run_mode) -> None:
        if run_mode == STOP and self._run_mode != STOP:
            for m in self._robots.values():
                if m.goal and not m.health.comm:
                    self._cancel_goal(m)
            # 청소 로봇은 거둔 줄의 도착 대기와 기록을 바로 지우고, RUN이면 진행점부터 잇는다
            self._clean_on_stop()
        if run_mode != self._run_mode:
            for m in self._robots.values():
                self._reset_stall(m)
        self._run_mode = run_mode
        self._run_mode_seen = True

    def on_work_seen(self, has_work) -> None:
        if has_work and not self._work_seen:
            self._work_seen, self._work_seen_at = True, self._clock()

    def on_dispatch(self, goal_id, station_id, robot_id="") -> None:
        if not robot_id:
            if station_id != self._work:
                raise ValueError(f"only the fill station takes open calls, not {station_id}")
            self._open_calls.append(goal_id)
            return
        m = self._robots.get(robot_id)
        if m is None:
            self._out.append(DispatchResult(goal_id, False, robot_id, "NO_SUCH_ROBOT"))
        elif self._estop_hold:
            self._out.append(DispatchResult(goal_id, False, robot_id, RESULT_ESTOP))
        elif robot_id in self._cleaners or not self.available(robot_id):
            self._out.append(DispatchResult(goal_id, False, robot_id, "NOT_AVAILABLE"))
        elif m.dispatch:
            self._out.append(DispatchResult(goal_id, False, robot_id, "BUSY"))
        else:
            m.dispatch = Dispatch(goal_id, station_id)
            if m.phase == AT_STATION and m.dest == station_id:
                self._finish_dispatch(m)
            else:
                m.hold = False
                self._head_for(m, self._leg_of(station_id), station_id)

    # ---- 배차 취소, 놓아 주기, 고장 알림 ----
    def on_dispatch_cancel(self, goal_id) -> None:
        if goal_id in self._open_calls:
            self._open_calls.remove(goal_id)
            return
        for m in self._robots.values():
            if m.dispatch and m.dispatch.goal_id == goal_id:
                m.dispatch = None
                self._out.append(DispatchResult(goal_id, False, m.name, "CANCELED"))
                if m.goal and m.goal.kind == DOCK:
                    self._cancel_goal(m)
                if m.available:
                    self._head_for(m, TO_PARK, None)
                return

    def on_release(self, robot) -> None:
        m = self._robots.get(robot)
        if m is not None:
            m.hold = False

    def on_robot_fault(self, robot, reason="") -> None:
        m = self._robots.get(robot)
        if m is not None:
            self._fail(m, reason)

    # ---- 열린 호출에 응할 로봇 고르기 ----
    def tick_pick(self, stopped: frozenset = frozenset()) -> None:
        if self._estop_hold:
            return  # 비상정지 막음: 호출 배정 · called · 다음 목적지를 그대로 둔다(goal 없는 로봇의 길을 버리지 않게)
        pool = [m for m in self._robots.values() if m.placed and m.health.fault != OUT_OF_SERVICE
                and m.name not in self._cleaners]
        self._warn_if_no_robot()
        chosen = self.selector.pick(len(self._open_calls),
                                    [self._robot_info(m, m.name in stopped) for m in pool])
        for m in pool:
            m.called = m.name in chosen
        for m in pool:
            # 배정이 닫힌 동안(재시작 · 모드 전환 복구 중)과 바구니 확인 대기 Pode는 다음 목적지로 돌리지 않고
            # 그 자리에 둔다. 작업대 · 출고대에 선 Pode가 팔 · 사람 곁을 떠나지 않게 (C-01 F-18 보완, 12-11)
            if m.available and self._dispatch_open and not m.basket_check:
                self._redirect(m)

    def _robot_info(self, m, stopped: bool) -> RobotInfo:
        node = m.route.goal if m.route is not None and m.phase == TO_PARK else m.node
        # 새 호출을 받을 수 있는 Pode. 붙잡기류 표시(hold · mode_blocked · _held · basket_check · lock_released)
        # 가운데 하나라도 있으면 뺀다. basket_check는 재시작 뒤 바구니 확인 전 (C-01 F-18). ESTOP 보고도 뺀다 (ES-09)
        eligible = (self.available(m.name) and not m.hold and not m.mode_blocked
                    and not self._held(m) and not m.basket_check
                    and m.report.robot_state != ROBOT_ESTOP
                    and self._dispatch_open and not m.lock_released
                    and m.dispatch is None and not stopped
                    and not self._localizing(m)
                    and (not m.report.charge or (m.called and self._committed(m))))
        return RobotInfo(m.name, node, m.called or self._committed(m), eligible)

    def _committed(self, m) -> bool:
        dock = self.site.stations[self._work].dock
        return m.phase == TO_WORK and self.site.nodes[dock].zone in self.grants.held_by(m.name)

    def _warn_if_no_robot(self) -> None:
        stalled = bool(self._open_calls) and not any(
            m.live for m in self._robots.values() if m.name not in self._cleaners)
        if stalled and not self._no_robot_warned:
            self._out.append(DispatchFeedback(self._open_calls[0], "", NO_ROBOT))
        self._no_robot_warned = stalled

    # ---- 로봇 단계에 따라 다음 목적지로 돌리기 ----
    def _redirect(self, m) -> None:
        if m.phase == AT_STATION:
            self._leave_station(m)
        elif m.phase in (PARKED, IDLE):
            if m.dispatch or (m.called and not m.report.charge) or m.phase == IDLE:
                self._next_work(m)
        elif m.phase not in (TO_WORK, TO_PARK) or m.dispatch or self._committed(m):
            return
        elif m.called and m.phase != TO_WORK:
            self._head_for(m, TO_WORK, self._work)
        elif not m.called and m.phase == TO_WORK:
            self._head_for(m, TO_PARK, None)

    def _leg_of(self, station_id: str) -> str:
        return TO_WORK if self.site.stations[station_id].action == FILL else TO_OUTBOUND

    # ---- 새 단계와 목적지로 바꾸고 route 정리 ----
    def _head_for(self, m, phase: str, station_id) -> None:
        if (m.phase, m.dest) == (phase, station_id):
            return
        m.phase, m.dest = phase, station_id
        m.asked_at = self._clock() if station_id else None
        m.asked_gap = self._metres_to_dock(m, station_id) if station_id else 0.0
        m.attempts = m.dock_tries = 0
        if m.goal is None or m.goal.kind != DOCK:
            m.docking_to = ""  # 도는 Dock이 있으면 결과까지 그 도크를 쥔다 (S7-2)
        m.watch.redock.clear()
        m.avoid.behind_since = None
        self._stop_wanting(m)
        goal = m.goal
        # goal이 없어도 길을 짤 수 없는 자리(급행 차선 한가운데 등)면 받은 길 끝 노드까지 간 뒤 새로 짠다 (ES-09)
        if goal is None and (m.route is None or self._plannable(m)):
            self._drop_route(m)
        elif goal is not None and goal.kind == MOVE and self._mode(m) == NAV_GOAL and m.result_lost_at is None:
            self._cancel_goal(m)
            self._drop_route(m)
        elif m.route is not None:
            del m.route.edges[m.route.granted:]
            m.route.stale = True

    def _metres_to_dock(self, m, station_id: str) -> float:
        return distance(self.site, m.node, self.site.stations[station_id].dock)

    # ---- 배차 완료 답하기와 스테이션 떠나기 ----
    def _finish_dispatch(self, m, error_x_cm=0.0, error_y_cm=0.0, error_yaw_deg=0.0) -> None:
        if m.dispatch:
            goal_id, m.dispatch = m.dispatch.goal_id, None
        elif m.dest == self._work and self._open_calls:
            goal_id = self._open_calls.pop(0)
        else:
            return
        m.hold = True
        self._out.append(DispatchResult(goal_id, True, m.name, "", error_x_cm, error_y_cm,
                                        error_yaw_deg))

    def _leave_station(self, m) -> None:
        if m.hold or m.manual_hold:
            return
        if m.called and m.dest == self._work and self._open_calls:
            self._finish_dispatch(m)
        else:
            self._next_work(m)

    def _next_work(self, m) -> None:
        if m.dispatch:
            self._head_for(m, self._leg_of(m.dispatch.station_id), m.dispatch.station_id)
        elif m.called:
            self._head_for(m, TO_WORK, self._work)
        elif m.node in self.site.parking and self._on_node(m):
            m.phase, m.dest = PARKED, None
        else:
            self._head_for(m, TO_PARK, None)
