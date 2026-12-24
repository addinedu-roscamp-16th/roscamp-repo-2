# ---- 코어 사이 명령과 보고를 전달하는 ManagerRoute ----
from __future__ import annotations

from fleet_core.common.commands import (
    ARM_COMMANDS,
    ARM_REPORTS,
    MANUAL_SHIP_DONE,
    STAND_COMMANDS,
    ArmResetCmd,
    CancelDispatchCmd,
    DispatchCmd,
    DispatchFeedback,
    DispatchResult,
    EventOut,
    ManualShipReleaseCmd,
    ReleaseCmd,
    RobotFaultCmd,
    RobotIsolated,
)


# ---- 로봇 한 대 진행과 코어 출력 모으기 ----
class ManagerRoute:
    def _step_robot(self, robot) -> None:
        self.orchestrator.step(robot)
        self._pump()
        self.traffic.step(robot)
        self._pump()
        self.orchestrator.step(robot)
        self._pump()

    def _pump(self) -> None:
        while True:
            items = (self.arm.take_output() + self.orchestrator.take_output()
                     + self.traffic.take_output())
            if not items:
                if self._manual_waiting:
                    self._release_manual_ready()
                return
            for item in items:
                self._route(item)

    # ---- 출력 항목을 알맞은 코어에 전달하거나 바깥 출력으로 내보내기 ----
    def _route(self, item) -> None:
        if isinstance(item, ARM_COMMANDS):
            self._note("inside", item)
            self.arm.on_command(item)
            for answer in self.arm.take_output():
                self._route(answer)
        elif isinstance(item, ARM_REPORTS):
            self._note("inside", item)
            self.orchestrator.on_arm_report(item)
            for answer in self.orchestrator.take_output():
                self._route(answer)
        elif isinstance(item, DispatchCmd):
            self._note("inside", item)
            self.traffic.on_dispatch(item.goal_id, item.station_id, item.robot_id)
        elif isinstance(item, CancelDispatchCmd):
            self._note("inside", item)
            self.traffic.on_dispatch_cancel(item.goal_id)
        elif isinstance(item, ReleaseCmd):
            self._note("inside", item)
            self.traffic.on_release(item.robot)
        elif isinstance(item, ManualShipReleaseCmd):
            self._note("inside", item)
            # 앞선 건의 늦은 명령은 버린다(받을 때 건이 없었으면 건을 보지 않음)
            order = self._manual_order.get(item.robot, "")
            stale = not order and item.order_id in self._manual_done.get(item.robot, ())
            if self.arm.in_manual_ship(item.robot) and order in ("", item.order_id) and not stale:
                self._manual_waiting[item.robot] = item
        elif isinstance(item, RobotFaultCmd):
            self._note("inside", item)
            self.traffic.on_robot_fault(item.robot, item.reason)
        elif isinstance(item, RobotIsolated):
            self._note("inside", item)
            if item.robot not in self.cleaners:
                self.orchestrator.on_robot_isolated(item.robot, item.reason)
        elif isinstance(item, DispatchFeedback):
            self._note("inside", item)
            self.orchestrator.on_dispatch_feedback(item.goal_id, item.robot_id, item.phase)
        elif isinstance(item, DispatchResult):
            self._note("inside", item)
            self.orchestrator.on_dispatch_result(item.goal_id, item.success, item.robot_id,
                                                 item.reason)
        elif isinstance(item, STAND_COMMANDS):
            # RL 세우기 명령은 노드가 출고 팔 StandBox로 보낸다(바깥 출력, RL 계획 2)
            self._out.append(item)
        else:
            self._out.append(item)

    # ---- 수동 출고 뒤 Pode 풀기 (RQ-F8): 그 Pode의 교환이 끝난 뒤 한 번 ----
    def _release_manual_ready(self) -> None:
        for robot, item in list(self._manual_waiting.items()):
            if not self.arm.in_manual_ship(robot):
                # 다시 투입(ArmResetCmd forget)으로 팔 쪽 수동 출고를 잊은 로봇. 격리는 이 갈래로 오지
                # 않는다: 붙잡기는 일부러 남겨 치움 · 다시 투입에서 풀고(manager), 팔 쪽 표시는 다시 투입에서
                # 지운다(12-10 정함)
                del self._manual_waiting[robot]
                self.traffic.set_manual_hold(robot, False)
                continue
            if self.arm.swap_running(robot):
                continue
            del self._manual_waiting[robot]
            self._manual_order.pop(robot, None)
            if item.order_id:
                self._manual_done.setdefault(robot, set()).add(item.order_id)
            self.arm.end_manual_ship(robot)
            self._route(ArmResetCmd(robot))
            self.traffic.end_manual_hold(robot)  # 붙잡기를 풀고 출고 호출을 거두어 대기 자리로
            result = " ".join(v for v in (item.order_id, item.result) if v)
            self._out.append(EventOut("INFO", MANUAL_SHIP_DONE, result or "no order", robot))
