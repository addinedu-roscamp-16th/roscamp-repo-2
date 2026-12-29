"""fleet 재시작 복구(C-01 RQ-F1 · F-1 · F-11 · F-18)를 실제 그래프로 본다.

켜질 때 배정을 "mode" · "recovery"로 닫고, Hello로 epoch를 받은 뒤 주문판이 오면 list_open_trips를 부른다.
목록을 받으면 recover_trips · 바구니 확인 대기 표시를 넣은 뒤에야 "recovery"를 지운다.
그래프에 참여하므로 로봇 네트워크와 분리된 도메인에서만 돈다.
"""
import os
import threading
import time
from functools import partial

import pytest
import yaml

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from fleet_core.common.commands import OpenTripIn  # noqa: E402
from fleet_core.common.contract import to_ros_qos  # noqa: E402
from fleet_core.common.params import DEFAULT_PARAMS, REPORT_REPLY_LIMIT_S  # noqa: E402
from fleet_interfaces.action import Dock, MoveTo  # noqa: E402
from fleet_interfaces.msg import (  # noqa: E402
    FleetEvent,
    OpenTrip,
    Order,
    OrderBoard,
    OrderItem,
    RobotState,
    RobotStatusArray,
    SystemMode,
)
from fleet_interfaces.srv import Hello, ListOpenTrips, Reinstate, ReportTrip, SetMode  # noqa: E402
from fleet_manager.fleet_manager_node import FleetManagerNode  # noqa: E402
from fleet_manager.open_trips import ListCaller  # noqa: E402
from rclpy.action import ActionServer  # noqa: E402
from rclpy.callback_groups import ReentrantCallbackGroup  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.node import Node  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("ROS_DOMAIN_ID", "") in ("", "6")
    or os.environ.get("ROS_AUTOMATIC_DISCOVERY_RANGE") != "LOCALHOST",
    reason="set ROS_DOMAIN_ID (not 6) and ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST first")

ROBOTS = ("pode1", "pode2")
HOME = {"pode1": "P-1", "pode2": "P-2"}  # 기본은 각자 대기 자리에 있다
EPOCH = 1
LATE_S = 4.0  # 답 없음으로 칠 요청은 이만큼 뒤에야 답한다(한도 3 s를 넘김)


def items(counts):
    return [OrderItem(kind=k, count=c) for k, c in counts.items()]


def trip(trip_id, status="RECEIVED", robot=""):
    return OpenTrip(trip_id=trip_id, order_id=trip_id, status=status, robot_id=robot,
                    items=items({"A": 1}))


class Bridge(Node):
    """브리지 자리: Hello(epoch 1) · ReportTrip · list_open_trips, /system/mode TEST, 주문판 발행."""

    def __init__(self, contract):
        super().__init__("recovery_bridge")
        group = ReentrantCallbackGroup()
        name = contract.name
        self.trips = []
        self.delay_s = 0.0
        self.reject_n = 0  # 처음 이만큼은 DB_ERROR로 거절
        self.no_reply_n = 0  # 처음 이만큼은 LATE_S 뒤에야 답(그 사이 노드는 답 없음으로 침)
        self.wrong_epoch = False  # 늘 INVALID_REQUEST (다른 fleet가 Hello를 한 경우)
        self.hello_refused = False  # Hello를 늘 거절(epoch를 주지 않음)
        self.hellos = []
        self.list_asked = []  # (받은 시각, epoch)
        self.events = []
        self.robots = []
        self.create_service(Hello, name("hello"), self._on_hello, callback_group=group)
        self.create_service(ReportTrip, name("report_trip"), self._on_trip, callback_group=group)
        self.create_service(ListOpenTrips, name("list_open_trips"), self._on_list,
                            callback_group=group)
        self._board = self.create_publisher(
            OrderBoard, name("order_board"), to_ros_qos(contract.qos("order_board")))
        self._mode = self.create_publisher(
            SystemMode, name("system_mode"), to_ros_qos(contract.qos("system_mode")))
        self.create_subscription(
            FleetEvent, name("events"), self.events.append, to_ros_qos(contract.qos("events")))
        self.create_subscription(
            RobotStatusArray, name("robots"), self.robots.append,
            to_ros_qos(contract.qos("robots")))

    def send_mode(self, mode):
        self._mode.publish(SystemMode(mode=mode))

    def board(self, order_ids, run_mode="RUN"):
        orders = [Order(order_id=o, items=items({"A": 1})) for o in order_ids]
        self._board.publish(OrderBoard(run_mode=run_mode, orders=orders))

    def _on_hello(self, _request, response):
        self.hellos.append(time.monotonic())
        if self.hello_refused:
            response.accepted, response.reason = False, "DB_ERROR"
        else:
            response.accepted, response.epoch = True, EPOCH
        return response

    @staticmethod
    def _on_trip(_request, response):
        response.accepted, response.result = True, "APPLIED"
        return response

    def _on_list(self, request, response):
        n = len(self.list_asked)
        self.list_asked.append((time.monotonic(), request.epoch))
        time.sleep(LATE_S if n < self.no_reply_n else self.delay_s)
        if self.wrong_epoch or request.epoch != EPOCH:
            response.accepted, response.reason = False, "INVALID_REQUEST"
        elif n < self.reject_n:
            response.accepted, response.reason = False, "DB_ERROR"
        else:
            response.accepted, response.trips = True, list(self.trips)
        return response


class Pode(Node):
    """운반 Pode 둘: 위치 · state를 내고 set_mode를 받아 그 모드를 싣는다. 이동 · 도킹은 곧바로 끝낸다."""

    def __init__(self, contract, poses, states):
        super().__init__("recovery_pode")
        group = ReentrantCallbackGroup()
        name = contract.name
        self.pose = dict(poses)
        self.state = {r: states.get(r, RobotState.STATE_IDLE) for r in ROBOTS}
        self.unlocated = {(r, RobotState.STATE_ESTOP) for r in ROBOTS}
        self.mode = {r: "UNKNOWN" for r in ROBOTS}
        self.silent = set()  # 이 로봇들은 상태를 내지 않는다(첫 위치가 늦는 Pode)
        self._pubs = {r: self.create_publisher(RobotState, name("robot_state", pode=r),
                                               to_ros_qos(contract.qos("robot_state")))
                      for r in ROBOTS}
        self._servers = []
        for r in ROBOTS:
            self.create_service(SetMode, name("robot_set_mode", robot=r),
                                partial(self._on_set_mode, r), callback_group=group)
            self._servers += [
                ActionServer(self, MoveTo, name("move_to", pode=r), partial(self._on_move, r),
                             callback_group=group),
                ActionServer(self, Dock, name("dock", pode=r), self._on_dock,
                             callback_group=group),
            ]
        self.create_timer(0.05, self._publish, callback_group=group)

    def _publish(self):
        for r in ROBOTS:
            if r in self.silent:
                continue
            msg = RobotState(robot_id=r, state=self.state[r], mode=self.mode[r], boot_id=f"b-{r}")
            if (r, self.state[r]) in self.unlocated:  # 정지 중 위치를 못 믿음: 자세를 비우고 detail로 알린다
                msg.detail = RobotState.STATE_LOCALIZING
                self._pubs[r].publish(msg)
                continue
            msg.pose.x, msg.pose.y = self.pose[r]
            self._pubs[r].publish(msg)

    def _on_set_mode(self, robot, request, response):
        self.mode[robot] = request.mode
        response.accepted, response.request_id = True, request.request_id
        return response

    def _on_move(self, robot, handle):
        self.pose[robot] = (handle.request.target_pose.x, handle.request.target_pose.y)
        handle.succeed()
        return MoveTo.Result(success=True)

    @staticmethod
    def _on_dock(handle):
        handle.succeed()
        return Dock.Result(success=True)


def _spy(calls, real, *args):
    calls.append(args)
    return real(*args)


def _keep(logged, level, text, *_args, **_kwargs):
    # 진짜 로거로 넘기지 않는다(rclpy는 한 줄에서 등급이 바뀌면 거절함)
    logged.append((level, text))


@pytest.fixture
def graph(request, tmp_path):
    # indirect param {"at": {로봇: (노드, dx, dy)}, "states": {로봇: state},
    #                 "silent": {상태를 내지 않을 로봇}, "params": {파라미터: 값}, "hello_refused": bool}
    opts = getattr(request, "param", {})
    args = ["--ros-args", "-p", f"robots:=[{', '.join(ROBOTS)}]", "-p", "tick_hz:=50.0"]
    if opts.get("params"):
        data = yaml.safe_load(DEFAULT_PARAMS.read_text(encoding="utf-8"))
        path = tmp_path / "params.yaml"
        path.write_text(yaml.safe_dump({**data, **opts["params"]}), encoding="utf-8")
        args += ["-p", f"params_file:={path}"]
    rclpy.init(args=args)
    fms = FleetManagerNode()
    gate_at_start = fms.core.dispatch_gate
    params = fms.core.params
    # 재시도 간격을 시험에서 셀 수 있게 배수를 1.0으로 고정한다
    fms._open_trips = ListCaller(params.report_retry_s, params.report_retry_max_s,
                                 REPORT_REPLY_LIMIT_S, rand=lambda: 0.5)
    recovered, checks, logged = [], [], []
    fms.core.recover_trips = partial(_spy, recovered, fms.core.recover_trips)
    fms.core.set_basket_check = partial(_spy, checks, fms.core.set_basket_check)
    logger = fms.get_logger()
    for level in ("info", "warning", "error"):
        setattr(logger, level, partial(_keep, logged, level))
    poses = {}
    for robot in ROBOTS:
        node, dx, dy = opts.get("at", {}).get(robot, (HOME[robot], 0.0, 0.0))
        x, y = fms.site.node_pose(node)
        poses[robot] = (x + dx, y + dy)
    bridge = Bridge(fms.contract)
    bridge.hello_refused = opts.get("hello_refused", False)
    pode = Pode(fms.contract, poses, opts.get("states", {}))
    pode.silent = set(opts.get("silent", ()))
    executors = [MultiThreadedExecutor(num_threads=4), MultiThreadedExecutor(num_threads=8)]
    executors[0].add_node(fms)
    executors[1].add_node(bridge)
    executors[1].add_node(pode)
    threads = [threading.Thread(target=e.spin, daemon=True) for e in executors]
    for thread in threads:
        thread.start()
    bridge.send_mode("TEST")
    world = type("World", (), {})()
    world.fms, world.bridge, world.pode, world.site = fms, bridge, pode, fms.site
    world.gate_at_start, world.recovered, world.checks, world.logged = (
        gate_at_start, recovered, checks, logged)
    yield world
    for executor, thread in zip(executors, threads, strict=True):
        executor.shutdown()
        thread.join(timeout=5)
    pode.destroy_node()
    bridge.destroy_node()
    fms.destroy_node()
    rclpy.shutdown()


def wait_for(predicate, timeout_s=20.0):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def recovering(world):
    return "recovery" in world.fms.core.dispatch_gate


def texts(world, level):
    return [text for lv, text in world.logged if lv == level]


def blocked(world):
    """/central/events로 나온 RECOVERY_BLOCKED (등급, detail)."""
    return [(e.level, e.detail) for e in world.bridge.events if e.code == "RECOVERY_BLOCKED"]


def gaps(times):
    return [b - a for a, b in zip(times, times[1:], strict=False)]


def placed_all(world):
    """두 Pode의 첫 위치를 받을 때까지 기다린다(확인 대기 판정이 첫 위치에 기대므로)."""
    assert wait_for(lambda: set(ROBOTS) <= world.fms._first_pose.keys(), 10.0), (
        world.fms._first_pose)


# ---- 켜질 때 닫기와 목록 흐름 ----
def test_dispatch_starts_closed_by_mode_and_recovery(graph):
    assert graph.gate_at_start >= {"mode", "recovery"}


def test_the_list_is_asked_after_hello_and_a_board_then_dispatch_opens(graph):
    graph.bridge.trips = [trip("O-1")]
    placed_all(graph)
    graph.bridge.board(["O-1"])
    assert wait_for(lambda: graph.fms.core.dispatch_gate == frozenset()), (
        graph.fms.core.dispatch_gate, graph.bridge.list_asked)
    assert graph.bridge.hellos and graph.bridge.list_asked[0][0] >= graph.bridge.hellos[0]
    assert graph.bridge.list_asked[0][1] == EPOCH
    assert graph.recovered == [(frozenset({"O-1"}),
                                (OpenTripIn("O-1", "RECEIVED", "", "", {"A": 1}, {}, {}),))]
    assert any(t.startswith("recovered epoch 1: 1 open trips, basket check []")
               for t in texts(graph, "info")), graph.logged


def test_no_list_request_before_a_board(graph):
    assert wait_for(lambda: graph.bridge.hellos)
    time.sleep(3.0)
    assert graph.bridge.list_asked == []
    assert recovering(graph)
    assert ("RECOVERY_WAIT board: dispatch closed until the open trips are back (RQ-F1)"
            in texts(graph, "info")), graph.logged


def test_retries_follow_one_two_four_seconds_after_db_errors(graph):
    graph.bridge.reject_n = 3
    graph.bridge.board(["O-1"])
    graph.bridge.trips = [trip("O-1")]
    assert wait_for(lambda: not recovering(graph), 30.0), graph.bridge.list_asked
    asked = [at for at, _ in graph.bridge.list_asked]
    assert len(asked) == 4
    for gap, want in zip(gaps(asked), (1.0, 2.0, 4.0), strict=True):
        assert abs(gap - want) <= 0.2 * want + 0.15, gaps(asked)
    assert sum("refused DB_ERROR, will ask again" in t for t in texts(graph, "info")) == 3
    assert len(graph.recovered) == 1


def test_no_reply_is_retried_and_its_late_answer_is_dropped(graph):
    graph.bridge.no_reply_n = 1
    graph.bridge.trips = [trip("O-1")]
    graph.bridge.board(["O-1"])
    assert wait_for(lambda: not recovering(graph), 30.0), graph.bridge.list_asked
    asked = [at for at, _ in graph.bridge.list_asked]
    assert len(asked) == 2
    # 3 s 한도를 넘겨 버리고, 첫 간격 1 s 뒤 다시 보낸다. 위 한계에는 느린 CI 몫 0.6 s를 더한다
    assert REPORT_REPLY_LIMIT_S + 0.8 <= gaps(asked)[0] <= REPORT_REPLY_LIMIT_S + 1.2 + 0.6
    assert any("list_open_trips epoch=1 got no reply in 3 s, will ask again" == t
               for t in texts(graph, "info")), graph.logged
    time.sleep(LATE_S - 1.0)  # 첫 요청의 늦은 답이 올 때를 넘긴다
    assert len(graph.recovered) == 1


def test_invalid_request_logs_an_error_and_keeps_asking_without_a_new_hello(graph):
    graph.bridge.wrong_epoch = True
    graph.bridge.board(["O-1"])
    assert wait_for(lambda: len(graph.bridge.list_asked) >= 2, 15.0), graph.bridge.list_asked
    errors = texts(graph, "error")
    assert any(t.startswith("list_open_trips epoch=1 refused INVALID_REQUEST: another fleet "
                            "may have said Hello") for t in errors), graph.logged
    assert len(graph.bridge.hellos) == 1
    assert recovering(graph)
    assert graph.recovered == []
    # 다시 부를 때마다의 로그는 사건으로 내지 않고, 막혔다는 알림 RECOVERY_BLOCKED(ERROR)만 한 번 낸다
    assert wait_for(lambda: blocked(graph), 5.0), graph.bridge.events
    assert wait_for(lambda: len(graph.bridge.list_asked) >= 3, 15.0), graph.bridge.list_asked
    time.sleep(0.3)  # 세 번째 거절 뒤의 사건이 토픽으로 닿을 틈
    assert blocked(graph) == [("ERROR", "cause=invalid_request epoch=1")]
    assert not [e for e in graph.bridge.events
                if "list_open_trips" in e.detail or "INVALID_REQUEST" in e.detail]


def test_an_empty_list_opens_dispatch(graph):
    placed_all(graph)
    graph.bridge.board([])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert graph.recovered == [(frozenset(), ())]
    assert graph.checks == []


def test_recovery_input_goes_in_once(graph):
    graph.bridge.reject_n = 2
    graph.bridge.trips = [trip("O-1")]
    graph.bridge.board(["O-1"])
    assert wait_for(lambda: not recovering(graph), 30.0), graph.bridge.list_asked
    graph.bridge.board(["O-1", "O-2"])  # 끝난 뒤 온 주문판은 목록을 다시 부르지 않는다
    time.sleep(2.0)
    assert len(graph.recovered) == 1
    assert len(graph.bridge.list_asked) == 3
    assert not [e for e in graph.bridge.events if "RECOVERY_WAIT" in e.detail]
    # DB_ERROR로 다시 부른 것은 스스로 풀리는 기다림이라 막힘 알림을 내지 않는다
    assert blocked(graph) == []


# ---- 바구니 확인 대기 (F-18) ----
@pytest.mark.parametrize("graph", [{"at": {"pode2": ("P-2", 0.0, 0.3)}}], indirect=True)
def test_basket_check_goes_on_the_held_pode_and_podes_off_their_spot(graph):
    graph.bridge.trips = [trip("T-9", status="HELD", robot="pode1")]
    placed_all(graph)
    graph.bridge.board(["T-9"])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert graph.checks == [("pode1", True), ("pode2", True)]

    def marked():
        rows = graph.bridge.robots[-1].robots if graph.bridge.robots else []
        reasons = {r.robot_id: r.fault_reason for r in rows}
        return reasons.get("pode1") == reasons.get("pode2") == "BASKET_CHECK"
    assert wait_for(marked, 5.0), [(r.robot_id, r.fault, r.fault_reason)
                                   for r in graph.bridge.robots[-1].robots]
    assert any(t.startswith("recovered epoch 1: 1 open trips, basket check ['pode1', 'pode2']")
               for t in texts(graph, "info")), graph.logged


@pytest.mark.parametrize("graph", [{"states": {"pode2": RobotState.STATE_LOCALIZING},
                                    "params": {"startup_wait_s": 3.0}}], indirect=True)
def test_a_pode_that_never_left_localizing_waits_for_a_basket_check(graph):
    graph.bridge.board([])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert graph.checks == [("pode2", True)]
    assert "pode2" not in graph.fms._first_pose


@pytest.mark.parametrize("graph", [{"at": {"pode2": ("P-2", 0.0, 0.3)},
                                    "states": {"pode2": RobotState.STATE_LOCALIZING}}],
                         indirect=True)
def test_a_pode_on_its_spot_after_localizing_is_free(graph):
    time.sleep(1.0)  # 엉뚱한 자리에서 LOCALIZING을 여러 번 낸다
    assert "pode2" not in graph.fms._first_pose
    graph.pode.pose["pode2"] = graph.site.node_pose("P-2")
    graph.pode.state["pode2"] = RobotState.STATE_IDLE
    assert wait_for(lambda: "pode2" in graph.fms._first_pose, 5.0)
    graph.bridge.board([])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert graph.checks == []
    assert graph.fms._first_pose["pode2"] == pytest.approx(graph.site.node_pose("P-2"))


@pytest.mark.parametrize("graph", [{"states": {"pode2": RobotState.STATE_ESTOP}}], indirect=True)
def test_an_unlocated_stopped_pode_gives_no_first_pose(graph):
    assert wait_for(lambda: "pode2" in graph.fms._pode_states, 5.0)
    time.sleep(0.5)
    assert "pode2" not in graph.fms._first_pose
    graph.pode.unlocated.clear()  # 정지한 채 대기 자리로 위치를 찾음
    assert wait_for(lambda: "pode2" in graph.fms._first_pose, 5.0)
    graph.bridge.board([])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert graph.checks == []


# ---- F-18 보완 (Codex 교차 확인): 첫 위치를 지키는지 · 빈 목록 · ROS [다시 투입] ----
def status_of(world, robot):
    rows = world.bridge.robots[-1].robots if world.bridge.robots else []
    return next(((r.fault, r.fault_reason) for r in rows if r.robot_id == robot), None)


def test_the_first_pose_is_kept_when_the_pode_moves_off_before_the_list(graph):
    placed_all(graph)  # pode2의 첫 위치는 대기 자리 P-2
    w = graph.site.node_pose("W")
    graph.pode.pose["pode2"] = w  # 목록이 오기 전에 작업대로 옮겨짐
    # 노드가 W 보고를 실제로 받은 뒤에 목록을 준다(그래야 마지막 위치로 덮는 잘못을 잡는다)
    assert wait_for(lambda: graph.fms._pode_states["pode2"].pose.x == pytest.approx(w[0]), 5.0)
    graph.bridge.board([])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert graph.checks == []  # 마지막 위치(W)가 아니라 첫 위치(P-2)로 판정한다
    assert graph.fms._first_pose["pode2"] == pytest.approx(graph.site.node_pose("P-2"))


@pytest.mark.parametrize("graph", [{"at": {"pode2": ("P-2", 0.0, 0.3)}}], indirect=True)
def test_an_empty_list_still_checks_a_pode_off_its_spot(graph):
    placed_all(graph)
    graph.bridge.board([])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert graph.recovered == [(frozenset(), ())]
    assert graph.checks == [("pode2", True)]


# 노드가 판정에 쓰는 허용 거리(arrival_tolerance_m 0.15 m)를 본다. 두 자리 모두 가장 가까운 노드는 P-2
@pytest.mark.parametrize("graph, checked", [
    ({"at": {"pode2": ("P-2", 0.10, 0.0)}}, []),                   # 0.10 m: 안 (허용 거리를 너무 작게 쓰면 실패)
    ({"at": {"pode2": ("P-2", 0.0, -0.20)}}, [("pode2", True)]),   # 0.20 m: 밖 (너무 크게 쓰면 실패)
], indirect=["graph"])
def test_the_node_judges_the_rest_spot_with_the_arrival_tolerance(graph, checked):
    placed_all(graph)
    graph.bridge.board([])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert graph.checks == checked


@pytest.mark.parametrize("graph", [{"at": {"pode2": ("E-2", 0.0, 0.0)}}], indirect=True)
def test_reinstate_service_frees_a_basket_check_pode(graph):
    placed_all(graph)
    graph.bridge.board([])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert graph.checks == [("pode2", True)]  # 칸 입구 E-2는 대기 자리 밖
    assert wait_for(lambda: status_of(graph, "pode2") == ("NONE", "BASKET_CHECK"), 5.0), (
        status_of(graph, "pode2"))
    client = graph.bridge.create_client(Reinstate, graph.fms.contract.name("reinstate"))
    assert client.wait_for_service(timeout_sec=5.0)

    def reinstate(request_id):
        future = client.call_async(Reinstate.Request(
            robot_id="pode2", basket=Reinstate.Request.BASKET_EMPTY, note="checked",
            request_id=request_id))
        assert wait_for(future.done, 5.0)
        return future.result()
    reply = reinstate("R-1")
    assert (reply.accepted, reply.reason, reply.request_id) == (True, "", "R-1"), reply
    assert graph.fms.core.traffic.robot_view("pode2")["basket_check"] is False
    assert wait_for(lambda: status_of(graph, "pode2") == ("NONE", ""), 5.0), (
        status_of(graph, "pode2"))
    again = reinstate("R-2")  # 이미 풀린 Pode: 확인 대기 길 · 격리 길 어느 쪽도 아니라 거절
    assert (again.accepted, again.reason) == (False, "NOT_READY"), again


# ---- Hello 답 전 대기 로그 (Ruling F9) ----
@pytest.mark.parametrize("graph", [{"hello_refused": True}], indirect=True)
def test_the_hello_wait_is_logged_until_the_first_epoch(graph):
    graph.bridge.board(["O-1"])
    assert wait_for(lambda: graph.bridge.hellos, 10.0)
    line = "RECOVERY_WAIT hello: no bridge epoch yet, dispatch closed until the open trips are back (RQ-F1)"
    assert wait_for(lambda: line in texts(graph, "info"), 5.0), graph.logged
    assert graph.bridge.list_asked == [] and recovering(graph)
    assert not [e for e in graph.bridge.events if "RECOVERY_WAIT" in e.detail]


# ---- 되살리기 입력이 거절되면 닫아 둔다 (Ruling F11) ----
def test_refused_open_trips_keep_dispatch_closed_with_an_error_log(graph):
    graph.bridge.trips = [trip("O-1"), trip("O-1")]  # 같은 건 두 번: 주문 코어가 거절한다
    placed_all(graph)
    graph.bridge.board(["O-1"])
    assert wait_for(lambda: graph.recovered, 10.0), graph.bridge.list_asked
    line = ("RECOVERY_WAIT rejected: open trips were refused, dispatch stays closed; "
            "check the order data and restart fleet (RQ-F1)")
    # 바로 한 번, 그 뒤 5초마다
    assert wait_for(lambda: texts(graph, "error").count(line) >= 2, 8.0), graph.logged
    assert recovering(graph)
    assert graph.checks == []
    assert len(graph.recovered) == 1 and len(graph.bridge.list_asked) == 1  # 다시 부르지 않는다
    assert not [e for e in graph.bridge.events if "RECOVERY_WAIT" in e.detail]
    # 5초마다의 ERROR 로그와 달리 관리자 알림 RECOVERY_BLOCKED는 한 번만
    assert blocked(graph) == [("ERROR", "cause=rejected epoch=1 open_trips=2")]


def test_a_refused_board_is_not_used_to_judge_the_list(graph):
    assert wait_for(lambda: graph.bridge.hellos, 10.0)
    graph.bridge.board(["O-1", "O-1"])  # 같은 주문 두 번: 주문 코어가 주문을 거절한다
    graph.bridge.board(["O-1"], run_mode="NOPE")  # 모르는 run_mode: 주문판째 버린다
    time.sleep(2.0)
    assert graph.bridge.list_asked == [] and recovering(graph)
    graph.bridge.trips = [trip("O-2")]
    graph.bridge.board(["O-2"])
    assert wait_for(lambda: not recovering(graph)), graph.bridge.list_asked
    assert [ids for ids, _ in graph.recovered] == [frozenset({"O-2"})]


# ---- 첫 위치가 늦는 Pode (Ruling F12) ----
@pytest.mark.parametrize("graph", [{"silent": {"pode2"}, "params": {"startup_wait_s": 8.0}}],
                         indirect=True)
def test_a_late_first_pose_is_waited_for_before_the_basket_check(graph):
    graph.bridge.board([])
    line = ("RECOVERY_WAIT pose: waiting for first pose of ['pode2'], "
            "dispatch closed until the open trips are back (RQ-F1)")
    assert wait_for(lambda: line in texts(graph, "info"), 10.0), graph.logged
    assert recovering(graph) and graph.recovered == []  # 받은 목록을 들고 기다린다
    graph.pode.silent.discard("pode2")  # 대기 자리 P-2에서 첫 보고
    assert wait_for(lambda: not recovering(graph), 5.0), graph.logged
    assert time.monotonic() - graph.fms._started_at < 8.0
    assert graph.recovered == [(frozenset(), ())]
    assert graph.checks == []


@pytest.mark.parametrize("graph", [{"silent": {"pode2"}, "params": {"startup_wait_s": 3.0}}],
                         indirect=True)
def test_a_pode_that_never_reports_gets_the_basket_check_after_the_wait(graph):
    graph.bridge.board([])
    assert wait_for(lambda: not recovering(graph), 10.0), graph.logged
    assert time.monotonic() - graph.fms._started_at >= 3.0
    assert graph.checks == [("pode2", True)]


# ---- 로봇에서 떨어진 보류는 조용히 건너뛴다 (최종 검토 Minor 4) ----
def test_a_held_trip_off_any_robot_is_skipped_quietly(graph):
    graph.bridge.trips = [trip("T-8", status="HELD"), trip("T-7", status="HELD", robot="pode9")]
    placed_all(graph)
    graph.bridge.board(["T-8", "T-7"])
    assert wait_for(lambda: not recovering(graph)), graph.logged
    assert graph.checks == []
    warned = [t for t in texts(graph, "warning") if "not a transport Pode" in t]
    assert len(warned) == 1 and "T-7" in warned[0], warned


# ---- 진짜 rclpy 로거: 한 호출 자리에서 등급이 바뀌면 rclpy가 ValueError를 던진다 (재검토) ----
def test_the_wait_log_goes_from_info_to_error_on_the_real_logger():
    rclpy.init(args=["--ros-args", "-p", f"robots:=[{', '.join(ROBOTS)}]"])
    try:
        fms = FleetManagerNode()
        try:
            now = time.monotonic()
            fms._step_recovery(now)  # 아직 Hello 답이 없음: RECOVERY_WAIT hello (INFO)
            assert fms._recovery_wait_kind == "hello"
            fms._recovery_rejected = True  # 되살리기가 거절된 뒤: RECOVERY_WAIT rejected (ERROR)
            fms._step_recovery(now + 0.1)
            assert fms._recovery_wait_kind == "rejected"
        finally:
            fms.destroy_node()
    finally:
        rclpy.shutdown()
