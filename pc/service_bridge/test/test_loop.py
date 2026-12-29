"""한 바퀴: 브리지 + central + 가짜 fleet + submit_trip을 한 시험 도메인에서.

설계 9, 완료 기준 2 · 3.
"""
import threading
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")
pytest.importorskip("central")

from central.central_node import CentralNode  # noqa: E402
from fleet_core.common.contract import to_ros_qos  # noqa: E402
from fleet_interfaces.msg import CentralState, OrderBoard  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.parameter import Parameter  # noqa: E402
from service_bridge.ros.bridge_node import BridgeNode  # noqa: E402
from service_bridge.tools.common import load_default_contract  # noqa: E402
from service_bridge.tools.fake_fleet import FakeFleetNode  # noqa: E402
from service_bridge.tools.submit_trip import submit  # noqa: E402
from service_bridge.tools.trips import insert_trip  # noqa: E402
from test_reports import count, trip_state  # noqa: E402

DOMAIN = 59


def test_full_loop(pool, conn, seeded):
    rclpy.init(domain_id=DOMAIN)
    ex = MultiThreadedExecutor(num_threads=4)
    nodes = []
    thread = None
    try:
        nodes.append(BridgeNode(pool, parameter_overrides=[Parameter("mode", value="TEST")]))
        nodes.append(CentralNode())
        fleet = FakeFleetNode(parameter_overrides=[
            Parameter("step_s", value=0.2), Parameter("duplicate_every_report", value=True)])
        nodes.append(fleet)
        peer = rclpy.create_node("loop_test_peer")
        nodes.append(peer)
        boards = []
        contract = load_default_contract()
        peer.create_subscription(OrderBoard, contract.name("order_board"), boards.append, 10)
        states = []
        peer.create_subscription(CentralState, contract.name("central_state"),
                                 lambda m: states.append(m.state),
                                 to_ros_qos(contract.qos("central_state")))
        for n in nodes:
            ex.add_node(n)
        thread = threading.Thread(target=ex.spin, daemon=True)
        thread.start()

        # central은 RUNNING 전에는 SubmitTrip에 NOT_READY로 답한다 (central 재시작 설계 6.1)
        deadline = time.monotonic() + 10
        while not (states and states[-1] == "RUNNING") and time.monotonic() < deadline:
            time.sleep(0.05)
        assert states and states[-1] == "RUNNING", states

        order_id, trip_id = insert_trip(conn, seeded["account_id"], {"mentos": 1, "mygummy": 1})
        accepted, reason = submit(peer, contract, order_id, trip_id, {"mentos": 1, "mygummy": 1})
        assert (accepted, reason) == (True, "")

        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if trip_state(conn, trip_id)[0] == "SHIPPED" and fleet.order_reports == 1 \
                    and boards and not boards[-1].orders:
                break
            time.sleep(0.1)
        assert trip_state(conn, trip_id)[:3] == ("SHIPPED", 1, 4)
        assert count(conn, "status_history where trip_id=%s", trip_id) == 5
        assert boards[-1].orders == []
        assert fleet.duplicates == 4
        assert fleet.order_reports == 1
    finally:
        ex.shutdown(timeout_sec=2.0)
        if thread is not None:
            thread.join(timeout=3)
        for n in nodes:
            n.destroy_node()
        rclpy.try_shutdown()


def test_paused_db_gives_paused_board(pool, conn, seeded):
    """DB가 PAUSE면 central이 RUNNING이 돼도 주문판의 run_mode는 PAUSE."""
    conn.execute("update run_state set run_mode='PAUSE' where id = 1")
    rclpy.init(domain_id=DOMAIN)
    ex = MultiThreadedExecutor(num_threads=4)
    nodes = []
    thread = None
    try:
        nodes.append(BridgeNode(pool, parameter_overrides=[Parameter("mode", value="TEST")]))
        nodes.append(CentralNode())
        peer = rclpy.create_node("paused_test_peer")
        nodes.append(peer)
        boards, states = [], []
        contract = load_default_contract()
        peer.create_subscription(OrderBoard, contract.name("order_board"), boards.append, 10)
        peer.create_subscription(CentralState, contract.name("central_state"),
                                 lambda m: states.append(m.state),
                                 to_ros_qos(contract.qos("central_state")))
        for n in nodes:
            ex.add_node(n)
        thread = threading.Thread(target=ex.spin, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not (states and states[-1] == "RUNNING") and time.monotonic() < deadline:
            time.sleep(0.05)
        assert states and states[-1] == "RUNNING", states
        deadline = time.monotonic() + 3
        while not boards and time.monotonic() < deadline:
            time.sleep(0.05)
        assert boards and boards[-1].run_mode == "PAUSE"
    finally:
        ex.shutdown(timeout_sec=2.0)
        if thread is not None:
            thread.join(timeout=3)
        for n in nodes:
            n.destroy_node()
        rclpy.shutdown()


def test_fake_fleet_waits_while_paused_then_ships_after_run(pool, conn, seeded):
    """C-15: DB가 PAUSE면 가짜 fleet은 넘겨받은 운반 건을 묶지 않고, RUN으로 바꾸면 끝까지 보고한다."""
    conn.execute("update run_state set run_mode='PAUSE' where id = 1")
    rclpy.init(domain_id=DOMAIN)
    ex = MultiThreadedExecutor(num_threads=4)
    nodes = []
    thread = None
    try:
        nodes.append(BridgeNode(pool, parameter_overrides=[Parameter("mode", value="TEST")]))
        nodes.append(CentralNode())
        fleet = FakeFleetNode(parameter_overrides=[Parameter("step_s", value=0.2)])
        nodes.append(fleet)
        peer = rclpy.create_node("paused_fleet_test_peer")
        nodes.append(peer)
        boards, states = [], []
        contract = load_default_contract()
        peer.create_subscription(OrderBoard, contract.name("order_board"), boards.append, 10)
        peer.create_subscription(CentralState, contract.name("central_state"),
                                 lambda m: states.append(m.state),
                                 to_ros_qos(contract.qos("central_state")))
        for n in nodes:
            ex.add_node(n)
        thread = threading.Thread(target=ex.spin, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not (states and states[-1] == "RUNNING") and time.monotonic() < deadline:
            time.sleep(0.05)
        assert states and states[-1] == "RUNNING", states

        # 가짜 fleet이 Hello를 마쳐 묶을 수 있는 상태여야, 묶지 않은 까닭이 정지임을 보일 수 있다
        assert fleet.hello_done.wait(10), "가짜 fleet Hello가 끝나지 않음"

        order_id, trip_id = insert_trip(conn, seeded["account_id"], {"mentos": 1})
        assert submit(peer, contract, order_id, trip_id, {"mentos": 1}) == (True, "")
        # 정지 주문판에 올라와도 묶지 않는다
        deadline = time.monotonic() + 5
        while not (boards and boards[-1].run_mode == "PAUSE" and boards[-1].orders) \
                and time.monotonic() < deadline:
            time.sleep(0.05)
        assert boards, "주문판을 하나도 받지 못함"
        assert boards[-1].run_mode == "PAUSE" and [o.order_id for o in boards[-1].orders] == [trip_id]
        time.sleep(1.5)
        assert trip_state(conn, trip_id)[0] == "RECEIVED"

        conn.execute("update run_state set run_mode='RUN' where id = 1")
        deadline = time.monotonic() + 20
        while trip_state(conn, trip_id)[0] != "SHIPPED" and time.monotonic() < deadline:
            time.sleep(0.1)
        assert trip_state(conn, trip_id)[0] == "SHIPPED"
    finally:
        ex.shutdown(timeout_sec=2.0)
        if thread is not None:
            thread.join(timeout=3)
        for n in nodes:
            n.destroy_node()
        rclpy.try_shutdown()
