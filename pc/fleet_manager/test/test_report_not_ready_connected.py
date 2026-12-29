"""연결 시험(스펙 4.3): central이 RUNNING 전에 NOT_READY로 답한 끝 상태 보고를
대기열이 다시 보내, RUNNING 뒤에 주문판에서 빠진다.

진짜 CentralNode와 진짜 ReportOrder 클라이언트를 쓰고, 보내는 순서와 시각은 ReportQueue가 정한다.
"""
import os
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")
pytest.importorskip("central")

from builtin_interfaces.msg import Time  # noqa: E402
from central.central_node import CentralNode  # noqa: E402
from fleet_core.common.commands import ReportOrderCmd  # noqa: E402
from fleet_interfaces.msg import OpenTrip, OrderItem, SystemMode  # noqa: E402
from fleet_interfaces.srv import ListOpenTrips, ReportOrder, SetRunMode  # noqa: E402
from fleet_manager import adapters  # noqa: E402
from fleet_manager.report_queue import HELLO, ORDER, TRIP, ReportQueue  # noqa: E402
from rclpy.executors import SingleThreadedExecutor  # noqa: E402
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("ROS_DOMAIN_ID", "") in ("", "6")
    or os.environ.get("ROS_AUTOMATIC_DISCOVERY_RANGE") != "LOCALHOST",
    reason="set ROS_DOMAIN_ID (not 6) and ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST first")

@pytest.fixture(autouse=True)
def _comm_log_tmp_dir(tmp_path, monkeypatch):
    # 진짜 CentralNode가 통신 로그를 실제 ~/iponic_logs/comm에 쓰지 않게 한다
    import fleet_core.common.comm_log as comm_log
    monkeypatch.setattr(comm_log, "DEFAULT_DIR", str(tmp_path / "comm"))


LATCHED = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                     reliability=ReliabilityPolicy.RELIABLE)


def _spin_until(ex, condition, timeout=8.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        ex.spin_once(timeout_sec=0.05)
    return condition()


def _call(ex, client, request):
    future = client.call_async(request)
    assert _spin_until(ex, future.done, 5.0)
    return future.result()


def test_a_report_answered_not_ready_is_sent_again_and_leaves_the_board_after_running():
    rclpy.init(domain_id=62)
    try:
        central = CentralNode()                    # 목록 서버가 없어 RUNNING이 아님
        peer = rclpy.create_node("not_ready_peer")
        ex = SingleThreadedExecutor()
        ex.add_node(central)
        ex.add_node(peer)
        client = peer.create_client(ReportOrder, "/central/report_order")
        assert client.wait_for_service(timeout_sec=5)
        assert central._life.state != "RUNNING"

        queue = ReportQueue("boot-1", 1.0, 10.0, 3.0, 4, rand=lambda: 0.5)
        ready = {HELLO: True, TRIP: True, ORDER: True}
        now = 0.0
        [hello] = queue.due(now, ready)
        queue.answer(hello.key, now, True, epoch=7)
        queue.add(ReportOrderCmd("t1", "pode1", "SHIPPED", {"A": 1}, {}, ""))
        [trip] = queue.due(now, ready)
        assert trip.kind == TRIP
        queue.answer(trip.key, now, True)          # 브리지가 받음 -> 이제 central로

        [send] = queue.due(now, ready)
        assert send.kind == ORDER
        first = adapters.report_answer(_call(ex, client, adapters.report_request(send.payload)))
        assert first == (False, "NOT_READY")
        assert queue.answer(send.key, now, first[0], reason=first[1]) is None  # 거절 사건 없음
        assert queue.due(now + 0.5, ready) == [], "wait for the retry interval"

        # 브리지의 목록 서버가 올라와 central이 RUNNING이 된다(주문판에 t1이 오른 상태)
        stub = rclpy.create_node("not_ready_stub")
        stub.create_publisher(SystemMode, "/system/mode", LATCHED).publish(
            SystemMode(mode=SystemMode.MODE_TEST))

        def on_list(request, response):
            response.accepted = True
            response.trips = [OpenTrip(trip_id="t1", status="RECEIVED", submitted_at=Time(sec=5),
                                       items=[OrderItem(kind="A", count=1)])]
            return response

        stub.create_service(ListOpenTrips, "/bridge/list_board_trips", on_list)
        ex.add_node(stub)
        # 목록과 작업 모드를 둘 다 받아야 RUNNING: 진짜 브리지처럼 RUN을 보낸다
        mode_client = stub.create_client(SetRunMode, "/central/set_run_mode")
        assert mode_client.wait_for_service(timeout_sec=5)
        assert _call(ex, mode_client, SetRunMode.Request(mode="RUN")).accepted is True
        assert _spin_until(ex, lambda: central._life.state == "RUNNING")
        assert [e.trip_id for e in central._board.entries()] == ["t1"]

        now += 1.3                                  # 첫 간격 1초(±20%) 뒤
        [again] = queue.due(now, ready)
        assert again.kind == ORDER and again.payload.order_id == "t1"
        second = adapters.report_answer(_call(ex, client, adapters.report_request(again.payload)))
        assert second == (True, "")
        assert queue.answer(again.key, now, True) is None
        assert _spin_until(ex, lambda: central._board.entries() == [])
        assert queue.due(now + 30.0, ready) == [], "nothing left to send"
        for n in (central, peer, stub):
            n.destroy_node()
    finally:
        rclpy.shutdown()
