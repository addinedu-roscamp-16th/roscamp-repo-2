"""그래프 없이 진짜 FleetManagerNode를 한 틱씩 돌리는 시험대 (비상정지 노드 시험, ES-09 Task 7).

액션 클라이언트를 가짜로 바꿔 보낸 goal을 모두 적고(`Bench.sent`), 시키면 곧바로 수락 · 성공시킨다.
로봇 · 팔 상태, 주문판, EStop은 실제 콜백처럼 받은 편지함에 넣고 `tick()`이 노드 틱을 한 번 돈다.
보고(Hello · ReportTrip · ReportOrder · ReportEvent)와 목록 요청은 `auto_reports`면 틱마다 받아들인다.
"""
from __future__ import annotations

from types import SimpleNamespace

from action_msgs.msg import GoalStatus
from conftest import send_estop
from fleet_core.common.commands import EventOut, ReportOrderCmd
from fleet_interfaces.action import Dock, FillBasket, MoveTo, Retreat, SwapBasket
from fleet_interfaces.msg import (
    ArmState,
    CentralState,
    OpenTrip,
    Order,
    OrderBoard,
    OrderItem,
    RobotState,
    SystemMode,
)
from fleet_interfaces.srv import (
    Hello,
    ListOpenTrips,
    ReportCommand,
    ReportEvent,
    ReportOrder,
    ReportTrip,
)
from fleet_manager.report_queue import COMMAND, EVENT, HELLO, ORDER, TRIP
from rclpy.task import Future
from test_report_flush import _ReportClient

ARMS = ("arm_left", "arm_right", "arm_ship")
MOVE, DOCK, RETREAT, FILL, SWAP = "move", "dock", "retreat", "fill", "swap"
ROBOT_GOALS = (MOVE, DOCK, RETREAT)
_ANSWER = {
    TRIP: lambda: ReportTrip.Response(accepted=True, result="APPLIED"),
    ORDER: lambda: ReportOrder.Response(accepted=True),
    COMMAND: lambda: ReportCommand.Response(accepted=True),
    EVENT: lambda: ReportEvent.Response(accepted=True),
}


def items(counts):
    return [OrderItem(kind=k, count=c) for k, c in counts.items()]


class Sent:
    """보낸 goal 하나: 수락 future(response) · 결과 future(result) · 취소 요청 수. 자기가 goal handle이다."""

    def __init__(self, kind, robot, goal):
        self.kind, self.robot, self.goal = kind, robot, goal
        self.response, self.result = Future(), Future()
        self.accepted = True
        self.cancels = 0
        self.ended = False

    def get_result_async(self):
        return self.result

    def cancel_goal_async(self):
        self.cancels += 1
        return Future()


class FakeAction:
    def __init__(self, bench, kind, robot):
        self._bench, self.kind, self.robot = bench, kind, robot

    def server_is_ready(self):
        return True

    def send_goal_async(self, goal, feedback_callback=None):
        sent = Sent(self.kind, self.robot, goal)
        self._bench.sent.append(sent)
        return sent.response


class Bench:
    def __init__(self, fms, robots):
        self.fms, self.robots = fms, tuple(robots)
        self.sent: list[Sent] = []
        self.auto = {MOVE, DOCK, RETREAT, FILL, SWAP}  # 곧바로 수락 · 성공시키는 goal 종류
        self.keep: list[Sent] = []  # 취소돼도 끝내지 않는 goal (팔 답을 시험이 정할 때)
        self.hold_if = None  # 보낸 goal을 받아 True면 keep에 넣는다(답은 시험이 정함)
        self.quiet: set[str] = set()  # 상태를 보내지 않는 로봇
        self.auto_reports = True
        self.auto_list = True
        self.epoch = 0
        self.boots: list[str] = []
        self.list_trips = None  # 목록 요청 답(OpenTrip 목록). None이면 진짜 브리지처럼 마지막 판의 주문 = 열린 건
        self.board_orders = []
        self.mode = "TEST"
        self.arm_mode = None  # None이면 mode와 같음. ""이면 팔이 모드를 보고하지 않음(담기 · 교환 보류)
        self.estop = None  # 로봇이 아는 값: True면 STATE_ESTOP으로 보고
        self.pose = {r: (*fms.site.node_pose(f"P-{i + 1}"), 0.0) for i, r in enumerate(self.robots)}
        self.reports: list[ReportOrderCmd] = []
        self.events: list[EventOut] = []
        for robot in self.robots:
            fms._move[robot] = FakeAction(self, MOVE, robot)
            fms._dock[robot] = FakeAction(self, DOCK, robot)
            fms._retreat[robot] = FakeAction(self, RETREAT, robot)
        for station in fms._fill:
            fms._fill[station] = FakeAction(self, FILL, fms.site.stations[station].server)
        for station in fms._swap:
            fms._swap[station] = FakeAction(self, SWAP, fms.site.stations[station].server)
        fms._report_clients = {k: _ReportClient() for k in fms._report_clients}
        fms._list_client = _ReportClient()
        fms._silent_until = 0.0
        real = fms._dispatch

        def dispatch(command, now):
            if isinstance(command, ReportOrderCmd):
                self.reports.append(command)
            elif isinstance(command, EventOut):
                self.events.append(command)
            real(command, now)
        fms._dispatch = dispatch

    # ---- 입력: 받은 편지함에 넣기 ----
    def post_states(self, samples=None):
        """로봇마다 지금 자리를 release_confirm_samples번, 팔마다 상태를 한 번 넣는다."""
        fms = self.fms
        n = samples or fms.core.params.release_confirm_samples
        for robot in self.robots:
            if robot in self.quiet:
                continue
            state = RobotState.STATE_ESTOP if self.estop else RobotState.STATE_IDLE
            msg = RobotState(robot_id=robot, state=state, mode=self.mode, boot_id=f"b-{robot}")
            msg.pose.x, msg.pose.y, msg.pose.theta = self.pose[robot]
            for _ in range(n):
                fms._post(fms._on_robot_state, robot, msg)
        for arm in ARMS:
            fms._post_arm_state(arm, ArmState(arm_id=arm, state="IDLE", lock=True,
                                              boot_id=f"b-{arm}",
                                              mode=self.mode if self.arm_mode is None
                                              else self.arm_mode))

    def post_board(self, run_mode, orders=None):
        orders = [Order(order_id=oid, items=items(c)) for oid, c in (orders or {}).items()]
        self.board_orders = orders
        self.fms._post(self.fms._on_order_board, OrderBoard(run_mode=run_mode, orders=orders))

    def post_estop(self, active, sec):
        self.estop = active
        send_estop(self.fms, active, sec, drain=False)

    def post_mode(self, mode):
        self.fms._post(self.fms._on_system_mode, SystemMode(mode=mode))

    def post_central(self, *states):
        for state in states:
            self.fms._post(self.fms._on_central_state, CentralState(state=state))

    # ---- 돌리기 ----
    def tick(self, n=1, states=True):
        for _ in range(n):
            if states:
                self.post_states()
            self.fms._on_tick()
            self.serve()
            if self.auto_reports:
                self.answer_reports()

    def until(self, predicate, limit=300, states=True):
        for _ in range(limit):
            if predicate():
                return
            self.tick(states=states)
        raise AssertionError(f"not reached: {[self.fms.core.robot_view(r) for r in self.robots]}")

    def start(self, mode="TEST"):
        """첫 시스템 모드를 받고 로봇이 지도에 올라 배정이 열릴 때까지(recovery는 연 채로 시작)."""
        self.mode = mode
        self.fms._gate.discard("recovery")  # 켜질 때 복구는 test_node_recovery가 봄
        self.fms.core.set_dispatch_gate(self.fms._gate)
        self.post_mode(mode)
        self.until(lambda: all(self.fms.core.traffic.robot_view(r)["on_map"] for r in self.robots)
                   and "mode" not in self.fms.core.dispatch_gate)

    # ---- 가짜 서버 ----
    def serve(self):
        """auto 종류의 새 goal을 수락 · 성공시킨다. 취소된 goal은 취소로 끝낸다(로봇이 서서 답함)."""
        for sent in self.sent:
            if sent.ended or any(sent is k for k in self.keep):
                continue
            if self.hold_if is not None and self.hold_if(sent):
                self.keep.append(sent)
                continue
            if sent.cancels:
                self.end(sent, ok=False, status=GoalStatus.STATUS_CANCELED)
            elif sent.kind in self.auto:
                self.end(sent)

    def accept(self, sent):
        if not sent.response.done():
            sent.response.set_result(sent)

    def end(self, sent, ok=True, status=GoalStatus.STATUS_SUCCEEDED, **fields):
        """그 goal을 수락하고(아직이면) 결과를 낸다. 성공한 이동은 자리를 옮기고 상태를 먼저 넣는다."""
        sent.ended = True
        goal, site = sent.goal, self.fms.site
        if sent.kind == MOVE:
            if ok:
                self.move(sent.robot, (goal.target_pose.x, goal.target_pose.y,
                                       goal.target_pose.theta))
            result = MoveTo.Result(success=ok, reason="" if ok else "ESTOP")
        elif sent.kind == RETREAT:
            if ok and goal.path:
                end = goal.path[-1].position
                self.move(sent.robot, (end.x, end.y, self.pose[sent.robot][2]))
            result = Retreat.Result(success=ok, reason="" if ok else "ESTOP")
        elif sent.kind == DOCK:
            node = (site.stations[goal.dock_id].dock if goal.dock_id in site.stations
                    else goal.dock_id)
            if ok and node in getattr(site, "fronts", {}):
                self.move(sent.robot, (*site.node_pose(node), site.nodes[node].yaw or 0.0))
            result = Dock.Result(success=ok)
        elif sent.kind == FILL:
            wanted = {i.kind: i.count for i in goal.items}
            placed = fields.pop("placed", wanted if ok else {})
            result = FillBasket.Result(success=ok, placed=items(placed),
                                       reason=fields.pop("reason", "" if ok else "ESTOP"))
        else:
            took = fields.pop("took_full", goal.take_full if ok else False)
            result = SwapBasket.Result(success=ok, took_full=took, put_empty_done=ok,
                                       reason=fields.pop("reason", "" if ok else "ESTOP"))
        self.accept(sent)
        sent.result.set_result(SimpleNamespace(status=status, result=result))

    def move(self, robot, pose):
        self.pose[robot] = tuple(pose)
        self.post_states()

    def answer_reports(self):
        fms = self.fms
        for kind, client in fms._report_clients.items():
            for future, request in zip(client.sent, client.requests, strict=True):
                if future.done() or future in client.removed:
                    continue
                if kind == HELLO:
                    if request.boot_id not in self.boots:
                        self.boots.append(request.boot_id)
                    self.epoch = len(self.boots)
                    future.set_result(Hello.Response(accepted=True, epoch=self.epoch))
                else:
                    future.set_result(_ANSWER[kind]())
        if not self.auto_list:
            return
        client = fms._list_client
        trips = self.list_trips
        if trips is None:
            trips = [OpenTrip(trip_id=o.order_id, order_id=o.order_id, status="RECEIVED",
                              items=list(o.items)) for o in self.board_orders]
        for future, request in zip(client.sent, client.requests, strict=True):
            if not future.done() and future not in client.removed:
                future.set_result(ListOpenTrips.Response(
                    accepted=request.epoch == self.epoch, trips=list(trips)))

    # ---- 읽기 ----
    def goals(self, kinds=None, robot=None, since=0):
        kinds = (kinds,) if isinstance(kinds, str) else kinds
        return [s for s in self.sent[since:] if (kinds is None or s.kind in kinds)
                and (robot is None or s.robot == robot)]

    def held(self, reason="ESTOP"):
        return [r for r in self.reports if r.status == "HELD" and r.hold_reason == reason]
