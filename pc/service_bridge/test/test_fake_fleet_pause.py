"""가짜 fleet 정지(PAUSE) 처리 (6회차 C-15, 마감 설계 8장 · 9-1).

정지 중에는 새 운반 건을 묶지 않고, 이미 묶은 건은 끝까지 보고한다(진짜 fleet orchestrator의
service_paused와 같은 뜻, 명세 5장 서비스 정지).
"""
import threading
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from fleet_core.common.contract import to_ros_qos  # noqa: E402
from fleet_interfaces.msg import Order, OrderBoard, OrderItem  # noqa: E402
from fleet_interfaces.srv import Hello, ReportOrder, ReportTrip  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.parameter import Parameter  # noqa: E402
from service_bridge.tools.common import load_default_contract  # noqa: E402
from service_bridge.tools.fake_fleet import FakeFleetNode, TripInbox  # noqa: E402

DOMAIN = 72


# ---- TripInbox: ROS 없이 ----
def _orders(*ids):
    return [(i, {"mentos": 1}) for i in ids]


def test_inbox_gives_trips_in_order_while_run():
    box = TripInbox()
    box.on_board("RUN", _orders("T-1", "T-2"))
    assert box.take(0) == ("T-1", {"mentos": 1})
    assert box.take(0) == ("T-2", {"mentos": 1})
    assert box.take(0) is None


def test_inbox_gives_nothing_before_any_board():
    assert TripInbox().take(0) is None


def test_inbox_holds_new_trips_while_pause_and_gives_them_after_run():
    box = TripInbox()
    box.on_board("PAUSE", _orders("T-1"))
    assert box.take(0) is None
    assert box.paused
    box.on_board("RUN", _orders("T-1"))
    assert not box.paused
    assert box.take(0) == ("T-1", {"mentos": 1})


def test_inbox_treats_unknown_mode_as_pause():
    # central은 STOP · 빈 값을 거절하지만(명세 3.2), 가짜 fleet은 RUN일 때만 묶는다
    box = TripInbox()
    box.on_board("STOP", _orders("T-1"))
    assert box.take(0) is None


def test_inbox_drops_trips_that_left_the_board_while_waiting():
    # 정지 중 취소되어 주문판에서 빠진 건은 다시 RUN이 되어도 묶지 않고, 버린 것을 알린다
    dropped = []
    box = TripInbox(on_drop=dropped.append)
    box.on_board("PAUSE", _orders("T-1", "T-2"))
    box.on_board("RUN", _orders("T-2"))
    assert box.take(0) == ("T-2", {"mentos": 1})
    assert box.take(0) is None
    assert dropped == ["T-1"]


def test_inbox_take_wakes_up_when_run_arrives():
    box = TripInbox()
    box.on_board("PAUSE", _orders("T-1"))
    threading.Timer(0.1, box.on_board, ("RUN", _orders("T-1"))).start()
    assert box.take(2.0) == ("T-1", {"mentos": 1})


def test_inbox_same_trip_is_given_once():
    box = TripInbox()
    box.on_board("RUN", _orders("T-1"))
    box.on_board("RUN", _orders("T-1"))
    assert box.take(0) == ("T-1", {"mentos": 1})
    assert box.take(0) is None


# ---- 노드: 정지 주문판이 와도 묶은 건은 끝까지, 새 건은 RUN이 올 때까지 ----
def _board(mode, *ids):
    return OrderBoard(run_mode=mode, orders=[
        Order(order_id=i, items=[OrderItem(kind="mentos", count=1)]) for i in ids])


def test_node_finishes_bound_trip_and_waits_for_run_to_bind_new_one():
    rclpy.init(domain_id=DOMAIN)
    ex = MultiThreadedExecutor(num_threads=4)
    nodes = []
    thread = None
    reports: list[tuple[str, str]] = []
    try:
        contract = load_default_contract()
        peer = rclpy.create_node("fake_fleet_pause_peer")
        nodes.append(peer)

        def hello(req, resp):
            resp.accepted, resp.epoch = True, 1
            return resp

        def report_trip(req, resp):
            reports.append((req.trip_id, req.status))
            resp.accepted, resp.result = True, "APPLIED"
            return resp

        def report_order(req, resp):
            resp.accepted = True
            return resp

        peer.create_service(Hello, contract.name("hello"), hello)
        peer.create_service(ReportTrip, contract.name("report_trip"), report_trip)
        peer.create_service(ReportOrder, contract.name("report_order"), report_order)
        pub = peer.create_publisher(OrderBoard, contract.name("order_board"),
                                    to_ros_qos(contract.qos("order_board")))
        fleet = FakeFleetNode(parameter_overrides=[Parameter("step_s", value=0.3)])
        nodes.append(fleet)
        for n in nodes:
            ex.add_node(n)
        thread = threading.Thread(target=ex.spin, daemon=True)
        thread.start()

        def publish_until(msg, cond, sec):
            deadline = time.monotonic() + sec
            while not cond() and time.monotonic() < deadline:
                pub.publish(msg)
                time.sleep(0.05)
            return cond()

        # RUN에서 T-1을 묶는다
        assert publish_until(_board("RUN", "T-1"), lambda: ("T-1", "ASSIGNED") in reports, 10), reports
        # 정지: 아직 끝나지 않은 T-1은 정지 뒤에도 끝까지, 새로 올라온 T-2는 묶지 않는다
        # 가짜 fleet이 정지를 받아 든 순간에 T-1은 아직 끝나지 않았어야 "정지 뒤에 끝냄"을 보인다
        assert publish_until(_board("PAUSE", "T-1", "T-2"), lambda: fleet._inbox.paused, 2)
        assert ("T-1", "SHIPPED") not in reports, reports
        assert publish_until(_board("PAUSE", "T-1", "T-2"),
                             lambda: ("T-1", "SHIPPED") in reports, 10), reports
        publish_until(_board("PAUSE", "T-2"), lambda: False, 1.0)
        assert [r for r in reports if r[0] == "T-2"] == []
        # 다시 RUN: T-2를 묶는다
        assert publish_until(_board("RUN", "T-2"), lambda: ("T-2", "ASSIGNED") in reports, 10), reports
    finally:
        ex.shutdown(timeout_sec=2.0)
        if thread is not None:
            thread.join(timeout=3)
        for n in nodes:
            n.destroy_node()
        rclpy.try_shutdown()
