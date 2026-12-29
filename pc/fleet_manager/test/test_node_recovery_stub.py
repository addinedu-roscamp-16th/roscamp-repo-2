"""fleet 재시작 복구를 진짜 브리지 대역(board_trips_stub)과 함께 본다(C-01 설계 7장 PR 3).

같은 프로세스에 BoardTripsStub · FleetManagerNode · 작은 Pode 발행기를 띄운다.
대역의 옵션(open_trips · list_delay · list_reject · list_no_reply · list_wrong_epoch)이
fleet의 복구 흐름과 맞물리는지 본다. 그래프에 참여하므로 로봇 네트워크와 분리된 도메인에서만 돈다.
"""
import json
import os
import threading
import time
from functools import partial

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from fleet_core.common.contract import to_ros_qos  # noqa: E402
from fleet_interfaces.action import Dock, MoveTo  # noqa: E402
from fleet_interfaces.msg import (  # noqa: E402
    Order,
    OrderBoard,
    OrderItem,
    RobotState,
    RobotStatusArray,
)
from fleet_interfaces.srv import SetMode  # noqa: E402
from fleet_manager.fleet_manager_node import FleetManagerNode  # noqa: E402
from rclpy.action import ActionServer  # noqa: E402
from rclpy.callback_groups import ReentrantCallbackGroup  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.node import Node  # noqa: E402
from service_bridge.tools.board_trips_stub import BoardTripsStub, load_trips  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("ROS_DOMAIN_ID", "") in ("", "6")
    or os.environ.get("ROS_AUTOMATIC_DISCOVERY_RANGE") != "LOCALHOST",
    reason="set ROS_DOMAIN_ID (not 6) and ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST first")

ROBOTS = ("pode1",)
HOME = {"pode1": "P-1"}


class Pode(Node):
    """Pode 하나(P-1, IDLE, 모드 TEST): 위치 · state를 내고 set_mode를 받아 그 모드를 싣는다."""

    def __init__(self, contract, pose):
        super().__init__("stub_recovery_pode")
        group = ReentrantCallbackGroup()
        name = contract.name
        self.pose = pose
        self.mode = "TEST"
        self._pub = self.create_publisher(RobotState, name("robot_state", pode="pode1"),
                                          to_ros_qos(contract.qos("robot_state")))
        self.create_service(SetMode, name("robot_set_mode", robot="pode1"), self._on_set_mode,
                            callback_group=group)
        self._servers = [
            ActionServer(self, MoveTo, name("move_to", pode="pode1"), self._on_move,
                         callback_group=group),
            ActionServer(self, Dock, name("dock", pode="pode1"), self._on_dock,
                         callback_group=group),
        ]
        self.create_timer(0.05, self._publish, callback_group=group)

    def _publish(self):
        msg = RobotState(robot_id="pode1", state=RobotState.STATE_IDLE, mode=self.mode,
                         boot_id="b-pode1")
        msg.pose.x, msg.pose.y = self.pose
        self._pub.publish(msg)

    def _on_set_mode(self, request, response):
        self.mode = request.mode
        response.accepted, response.request_id = True, request.request_id
        return response

    def _on_move(self, handle):
        self.pose = (handle.request.target_pose.x, handle.request.target_pose.y)
        handle.succeed()
        return MoveTo.Result(success=True)

    @staticmethod
    def _on_dock(handle):
        handle.succeed()
        return Dock.Result(success=True)


class Watcher(Node):
    """주문판을 내고(central 자리) /fleet/robots를 모은다."""

    def __init__(self, contract):
        super().__init__("stub_recovery_watcher")
        self.robots = []
        self._board = self.create_publisher(
            OrderBoard, contract.name("order_board"), to_ros_qos(contract.qos("order_board")))
        self.create_subscription(RobotStatusArray, contract.name("robots"), self.robots.append,
                                 to_ros_qos(contract.qos("robots")))

    def board(self, order_ids):
        orders = [Order(order_id=o, items=[OrderItem(kind="A", count=1)]) for o in order_ids]
        self._board.publish(OrderBoard(run_mode="RUN", orders=orders))


def _keep(logged, level, text, *_args, **_kwargs):
    logged.append((level, text))


@pytest.fixture
def graph(request, tmp_path):
    # indirect param: BoardTripsStub 생성자 옵션 {"open_trips": [...] 또는 파일 항목 목록, ...}
    opts = dict(getattr(request, "param", {}))
    raw = opts.pop("open_trips", None)
    open_trips = None
    if raw is not None:
        f = tmp_path / "open.json"
        f.write_text(json.dumps(raw))
        open_trips = load_trips(str(f))
    rclpy.init(args=["--ros-args", "-p", f"robots:=[{', '.join(ROBOTS)}]",
                     "-p", "tick_hz:=50.0"])
    fms = FleetManagerNode()
    logged = []
    logger = fms.get_logger()
    for level in ("info", "warning", "error"):
        setattr(logger, level, partial(_keep, logged, level))
    stub = BoardTripsStub(None, open_trips=open_trips, **opts)  # --trips 없음
    watcher = Watcher(fms.contract)
    pode = Pode(fms.contract, fms.site.node_pose(HOME["pode1"]))
    executors = [MultiThreadedExecutor(num_threads=4), MultiThreadedExecutor(num_threads=8)]
    executors[0].add_node(fms)
    for node in (stub, watcher, pode):
        executors[1].add_node(node)
    threads = [threading.Thread(target=e.spin, daemon=True) for e in executors]
    for thread in threads:
        thread.start()
    world = type("World", (), {})()
    world.fms, world.stub, world.watcher, world.logged = fms, stub, watcher, logged
    yield world
    for executor, thread in zip(executors, threads, strict=True):
        executor.shutdown()
        thread.join(timeout=5)
    pode.destroy_node()
    watcher.destroy_node()
    stub.destroy_node()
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


def _held(trip_id="T-9", robot="pode1"):
    return {"trip_id": trip_id, "items": {"A": 2}, "status": "HELD", "reason": "FLEET_RESTART",
            "robot_id": robot, "placed": {"A": 1}, "submitted_at": "2026-11-28T09:00:00+00:00"}


@pytest.mark.parametrize("graph", [{"open_trips": [_held()]}], indirect=True)
def test_stub_open_trips_held_pode_waits_for_basket_check(graph):
    graph.watcher.board(["T-9"])
    assert wait_for(lambda: not recovering(graph)), (graph.fms.core.dispatch_gate, graph.logged)

    def marked():
        rows = graph.watcher.robots[-1].robots if graph.watcher.robots else []
        return {r.robot_id: r.fault_reason for r in rows}.get("pode1") == "BASKET_CHECK"
    assert wait_for(marked, 5.0), [(r.robot_id, r.fault_reason)
                                   for r in graph.watcher.robots[-1].robots]


@pytest.mark.parametrize("graph", [{"open_trips": [], "list_delay": 1.0, "list_reject": 2}],
                         indirect=True)
def test_stub_list_delay_and_reject_are_retried(graph):
    graph.watcher.board([])
    assert wait_for(lambda: not recovering(graph), 40.0), (graph.stub.open_asked, graph.logged)
    assert graph.stub.open_asked == 3
    assert sum("refused DB_ERROR, will ask again" in t for t in texts(graph, "info")) == 2


@pytest.mark.parametrize("graph", [{"open_trips": [], "list_no_reply": True}], indirect=True)
def test_stub_list_no_reply_keeps_dispatch_closed(graph):
    graph.watcher.board([])
    # Hello가 늦게 끝나므로 고정 시간 대신 "답 없음" 줄이 둘 쌓일 때까지(한도 3 s + 간격 1 s) 기다린다
    assert wait_for(lambda: sum("got no reply" in t for t in texts(graph, "info")) >= 2, 20.0), (
        graph.logged)
    assert recovering(graph)


@pytest.mark.parametrize("graph", [{"open_trips": [], "list_wrong_epoch": True}], indirect=True)
def test_stub_wrong_epoch_logs_error_and_keeps_closed(graph):
    graph.watcher.board([])
    assert wait_for(lambda: any("INVALID_REQUEST" in t for t in texts(graph, "error")), 15.0), (
        graph.logged)
    assert recovering(graph)


@pytest.mark.parametrize("graph", [{"open_trips": []}], indirect=True)
def test_stub_empty_open_list_opens(graph):
    graph.watcher.board([])
    assert wait_for(lambda: not recovering(graph)), graph.logged


def test_stub_without_files_mirrors_the_board_and_opens(graph):
    graph.watcher.board(["O-1"])
    assert wait_for(lambda: not recovering(graph)), graph.logged
    assert any("1 open trips" in t for t in texts(graph, "info")), graph.logged
