"""central 노드: 주문판 발행자 · 서비스가 contract대로 열리고 접수 · 보고가 주문판에 반영된다."""
from __future__ import annotations

import os
import threading
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

os.environ.setdefault("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")

from central.central_node import CentralNode  # noqa: E402
from conftest import comm_lines  # noqa: E402
from builtin_interfaces.msg import Time  # noqa: E402
from fleet_interfaces.msg import CentralState, OpenTrip, OrderBoard, OrderItem, SystemMode  # noqa: E402
from fleet_interfaces.srv import ListOpenTrips, ReportOrder, SetRunMode, SubmitTrip  # noqa: E402
from rclpy.executors import SingleThreadedExecutor  # noqa: E402
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy  # noqa: E402

LATCHED = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                     reliability=ReliabilityPolicy.RELIABLE)


# ---- 시험용 가짜 브리지: board_trips_stub과 같은 방식(목록 서비스 + /system/mode LATCHED 한 번) ----
def make_stub(trips=(), name="central_test_stub", run_mode: str | None = "RUN"):
    """trips: (trip_id, {kind: count}, submitted_at.sec, status).

    run_mode가 있으면 0.2초마다 SetRunMode를 accepted=True를 받을 때까지 부른다(진짜 브리지 흉내).
    None이면 모드를 보내지 않는다. 목록 콜백 횟수는 stub.list_calls."""
    stub = rclpy.create_node(name)
    stub.create_publisher(SystemMode, "/system/mode", LATCHED).publish(
        SystemMode(mode=SystemMode.MODE_TEST))

    stub.list_calls = 0

    def on_list(request, response):
        stub.list_calls += 1
        response.accepted = True
        response.trips = [
            OpenTrip(trip_id=tid, status=status, submitted_at=Time(sec=sec),
                     items=[OrderItem(kind=k, count=c) for k, c in items.items()])
            for tid, items, sec, status in trips]
        return response

    stub.create_service(ListOpenTrips, "/bridge/list_board_trips", on_list)
    if run_mode is not None:
        client = stub.create_client(SetRunMode, "/central/set_run_mode")
        state = {"future": None, "done": False}

        def push_mode():
            if state["done"] or not client.service_is_ready():
                return
            future = state["future"]
            if future is not None and not future.done():
                return
            if future is not None:
                try:
                    if future.result().accepted:
                        state["done"] = True
                        return
                except Exception:  # 정리 중 예외는 거절로 보고 다시 부른다
                    pass
            state["future"] = client.call_async(SetRunMode.Request(mode=run_mode))

        stub.create_timer(0.2, push_mode)
    return stub


def wait_running(ex, node, timeout=8.0):
    """목록 서버로 central을 RUNNING까지 올린다(기존 시험이 접수 · 보고를 하려면 필요)."""
    deadline = time.monotonic() + timeout
    while node._life.state != "RUNNING" and time.monotonic() < deadline:
        ex.spin_once(timeout_sec=0.1)
    assert node._life.state == "RUNNING"


def start_running(trips=(), peer_name="central_test_peer"):
    """central + 가짜 브리지 + 시험 상대를 한 실행기에 올려 RUNNING으로 만든다."""
    node = CentralNode()
    stub = make_stub(trips)
    peer = rclpy.create_node(peer_name)
    ex = SingleThreadedExecutor()
    for n in (node, stub, peer):
        ex.add_node(n)
    wait_running(ex, node)
    return node, stub, peer, ex


def test_the_node_opens_latched_board_and_both_services():
    rclpy.init(domain_id=57)
    try:
        node = CentralNode()
        pubs = {p.topic_name: p for p in node.publishers}
        assert pubs["/central/orders"].qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL
        services = {name for name, _ in node.get_service_names_and_types()}
        assert {"/central/submit_trip", "/central/report_order", "/central/set_run_mode"} <= services
        node.destroy_node()
    finally:
        rclpy.shutdown()


def _call(ex, client, request):
    future = client.call_async(request)
    deadline = time.monotonic() + 5
    while not future.done() and time.monotonic() < deadline:
        ex.spin_once(timeout_sec=0.1)
    assert future.done()
    return future.result()


def test_submit_sums_same_kind_and_report_removes():
    rclpy.init(domain_id=57)
    try:
        node = CentralNode()
        stub = make_stub()
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        for n in (node, stub, peer):
            ex.add_node(n)
        wait_running(ex, node)
        boards = []
        peer.create_subscription(OrderBoard, "/central/orders", boards.append, 10)
        submit = peer.create_client(SubmitTrip, "/central/submit_trip")
        report = peer.create_client(ReportOrder, "/central/report_order")
        assert submit.wait_for_service(timeout_sec=5)
        request = SubmitTrip.Request(trip_id="t1", order_id="o1", trip_index=0, trip_count=1)
        request.items = [OrderItem(kind="A", count=1), OrderItem(kind="A", count=2)]
        request.submitted_at.sec = 77
        assert _call(ex, submit, request).accepted is True
        last = boards[-1]
        assert [o.order_id for o in last.orders] == ["t1"]
        assert [(i.kind, i.count) for i in last.orders[0].items] == [("A", 3)]
        assert last.orders[0].created_at.sec == 77
        done = ReportOrder.Request(order_id="t1", status=ReportOrder.Request.STATUS_SHIPPED)
        answer = _call(ex, report, done)
        assert (answer.accepted, answer.reason) == (True, "")
        deadline = time.monotonic() + 3
        while boards[-1].orders and time.monotonic() < deadline:
            ex.spin_once(timeout_sec=0.1)
        assert boards[-1].orders == []
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


def test_report_with_non_final_status_is_rejected_and_warned():
    rclpy.init(domain_id=57)
    try:
        node = CentralNode()
        warns = []

        class _Log:
            def warn(self, msg):
                warns.append(msg)

            def info(self, msg):
                pass

        node.get_logger = lambda: _Log()
        stub = make_stub()
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        for n in (node, stub, peer):
            ex.add_node(n)
        wait_running(ex, node)
        report = peer.create_client(ReportOrder, "/central/report_order")
        assert report.wait_for_service(timeout_sec=5)
        bad = ReportOrder.Request(order_id="t9", status="CANCELLED")  # 철자 오류(CANCELED가 맞음)
        answer = _call(ex, report, bad)
        assert (answer.accepted, answer.reason) == (False, "ORDER_STATE")
        assert len(warns) == 1
        assert "t9" in warns[0] and "CANCELLED" in warns[0] and "CANCELED" in warns[0]
        assert not any("모르는 order_id" in w for w in warns)
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


def test_held_report_is_accepted_kept_on_board_and_logged():
    rclpy.init(domain_id=57)
    try:
        node = CentralNode()
        infos, warns = [], []

        class _Log:
            def warn(self, msg):
                warns.append(msg)

            def info(self, msg):
                infos.append(msg)

        node.get_logger = lambda: _Log()
        stub = make_stub()
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        for n in (node, stub, peer):
            ex.add_node(n)
        wait_running(ex, node)
        boards = []
        peer.create_subscription(OrderBoard, "/central/orders", boards.append, 10)
        submit = peer.create_client(SubmitTrip, "/central/submit_trip")
        report = peer.create_client(ReportOrder, "/central/report_order")
        assert submit.wait_for_service(timeout_sec=5)
        request = SubmitTrip.Request(trip_id="t1", order_id="o1", trip_index=0, trip_count=1)
        request.items = [OrderItem(kind="A", count=1)]
        assert _call(ex, submit, request).accepted is True
        held = ReportOrder.Request(
            order_id="t1", status=ReportOrder.Request.STATUS_HELD,
            hold_reason=ReportOrder.Request.HOLD_ROBOT_FAULT)
        assert _call(ex, report, held).accepted is True
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            ex.spin_once(timeout_sec=0.1)
        assert [o.order_id for o in boards[-1].orders] == ["t1"]
        assert any("관리자 조치 대기" in m and "t1" in m and "ROBOT_FAULT" in m for m in infos)
        assert warns == []
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


def test_held_report_for_a_finished_trip_warns_as_already_finished():
    rclpy.init(domain_id=58)
    try:
        node = CentralNode()
        warns = []

        class _Log:
            def warn(self, msg):
                warns.append(msg)

            def info(self, msg):
                pass

        node.get_logger = lambda: _Log()
        stub = make_stub()
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        for n in (node, stub, peer):
            ex.add_node(n)
        wait_running(ex, node)
        submit = peer.create_client(SubmitTrip, "/central/submit_trip")
        report = peer.create_client(ReportOrder, "/central/report_order")
        assert submit.wait_for_service(timeout_sec=5)
        request = SubmitTrip.Request(trip_id="t1", order_id="o1", trip_index=0, trip_count=1)
        request.items = [OrderItem(kind="A", count=1)]
        assert _call(ex, submit, request).accepted is True
        done = ReportOrder.Request(order_id="t1", status=ReportOrder.Request.STATUS_SHIPPED)
        assert _call(ex, report, done).accepted is True
        held = ReportOrder.Request(
            order_id="t1", status=ReportOrder.Request.STATUS_HELD,
            hold_reason=ReportOrder.Request.HOLD_ROBOT_FAULT)
        assert _call(ex, report, held).accepted is True
        assert len(warns) == 1 and "이미 끝난 건" in warns[0] and "t1" in warns[0]
        assert "모르는 order_id" not in warns[0]
        unknown = ReportOrder.Request(
            order_id="zz", status=ReportOrder.Request.STATUS_HELD,
            hold_reason=ReportOrder.Request.HOLD_ROBOT_FAULT)
        _call(ex, report, unknown)
        assert "모르는 order_id" in warns[-1]
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


# ---- 단계 ----
def _spin(ex, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        ex.spin_once(timeout_sec=0.1)


def test_no_board_before_running_and_state_every_second():
    rclpy.init(domain_id=59)
    try:
        node = CentralNode()
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        ex.add_node(node)
        ex.add_node(peer)
        boards, states = [], []
        peer.create_subscription(OrderBoard, "/central/orders", boards.append, LATCHED)
        peer.create_subscription(CentralState, "/central/state", states.append, LATCHED)
        _spin(ex, 3.2)
        assert boards == []
        assert len(states) >= 2 and {s.state for s in states} == {"CONNECTING"}
        assert len(states[0].boot_id) == 32 and int(states[0].boot_id, 16) >= 0
        assert len({s.boot_id for s in states}) == 1
        node.destroy_node()
        peer.destroy_node()
    finally:
        rclpy.shutdown()


def test_submit_before_running_is_not_ready():
    rclpy.init(domain_id=60)
    try:
        node = CentralNode()
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        ex.add_node(node)
        ex.add_node(peer)
        submit = peer.create_client(SubmitTrip, "/central/submit_trip")
        report = peer.create_client(ReportOrder, "/central/report_order")
        assert submit.wait_for_service(timeout_sec=5)
        request = SubmitTrip.Request(trip_id="t1", order_id="o1", trip_index=0, trip_count=1)
        request.items = [OrderItem(kind="A", count=1)]
        answer = _call(ex, submit, request)
        assert (answer.accepted, answer.reason) == (False, "NOT_READY")
        done = ReportOrder.Request(order_id="t1", status=ReportOrder.Request.STATUS_SHIPPED)
        answer = _call(ex, report, done)
        assert (answer.accepted, answer.reason) == (False, "NOT_READY")
        assert node._board.entries() == []
        node.destroy_node()
        peer.destroy_node()
    finally:
        rclpy.shutdown()


def test_runs_after_list_and_publishes_listed_board(comm_dir):
    rclpy.init(domain_id=61)
    try:
        node = CentralNode()
        stub = make_stub([("t2", {"A": 1, "B": 2}, 20, "RECEIVED"), ("t1", {"C": 3}, 10, "HELD")])
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        for n in (node, stub, peer):
            ex.add_node(n)
        boards, states = [], []
        peer.create_subscription(OrderBoard, "/central/orders", boards.append, LATCHED)
        peer.create_subscription(CentralState, "/central/state", states.append, LATCHED)
        wait_running(ex, node)
        _spin(ex, 1.5)
        assert states[-1].state == "RUNNING"
        assert [s.state for s in states][0] in ("CONNECTING", "SYNCING")
        assert [o.order_id for o in boards[0].orders] == ["t2", "t1"]
        assert [(i.kind, i.count) for i in boards[0].orders[0].items] == [("A", 1), ("B", 2)]
        assert boards[0].orders[0].created_at.sec == 20
        assert node._board.held() == {"t1"}
        # 목록에 있던 건을 브리지가 다시 보내면 새로 넣지 않고 접수로 답한다
        submit = peer.create_client(SubmitTrip, "/central/submit_trip")
        assert submit.wait_for_service(timeout_sec=5)
        request = SubmitTrip.Request(trip_id="t1", order_id="o1", trip_index=0, trip_count=1)
        request.items = [OrderItem(kind="C", count=3)]
        assert _call(ex, submit, request).accepted is True
        assert [e.trip_id for e in node._board.entries()] == ["t2", "t1"]
        for n in (node, stub, peer):
            n.destroy_node()
        lines = [l for l in comm_lines(comm_dir) if l["name"] == "list_board_trips"
                 and l["result"] == "OK"]
        assert len(lines) == 1
        assert lines[0]["limit_ms"] == 3000
        assert lines[0]["boot_id"] == node._life.boot_id
    finally:
        rclpy.shutdown()


def test_list_timeout_is_logged(comm_dir):
    """답하지 않는 ListOpenTrips 서버: 3초 넘으면 TIMEOUT 줄이 남는다."""
    rclpy.init(domain_id=67)
    release = threading.Event()
    silent = None
    silent_ex = None
    thread = None
    try:
        node = CentralNode()
        silent = rclpy.create_node("central_test_silent")
        silent.create_publisher(SystemMode, "/system/mode", LATCHED).publish(
            SystemMode(mode=SystemMode.MODE_TEST))

        def never_answers(request, response):
            release.wait(timeout=8)  # 시험이 끝나면 풀어 준다
            return response

        silent.create_service(ListOpenTrips, "/bridge/list_board_trips", never_answers)
        silent_ex = SingleThreadedExecutor()  # 막힌 콜백이 central 실행기를 붙잡지 않게 따로 돌린다
        silent_ex.add_node(silent)
        thread = threading.Thread(target=silent_ex.spin, daemon=True)
        thread.start()
        ex = SingleThreadedExecutor()
        ex.add_node(node)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            ex.spin_once(timeout_sec=0.1)
            if any(l["result"] == "TIMEOUT" for l in comm_lines(comm_dir)):
                break
        node.destroy_node()
        lines = [l for l in comm_lines(comm_dir) if l["name"] == "list_board_trips"]
        timeouts = [l for l in lines if l["result"] == "TIMEOUT"]
        assert len(timeouts) >= 1
        assert timeouts[0]["limit_ms"] == 3000
    finally:
        release.set()
        if silent_ex is not None:
            silent_ex.shutdown()
        if thread is not None:
            thread.join(timeout=3)
        if silent is not None:
            silent.destroy_node()
        rclpy.shutdown()


# ---- 작업 모드 (로드맵 #9) ----
def test_starts_paused():
    rclpy.init(domain_id=63)
    try:
        node = CentralNode()
        assert node._run_mode == "PAUSE"
        node.destroy_node()
    finally:
        rclpy.shutdown()


class _Log:
    def __init__(self):
        self.infos, self.warns = [], []

    def info(self, msg):
        self.infos.append(msg)

    def warn(self, msg):
        self.warns.append(msg)


def test_board_carries_run_mode_and_changes_at_once():
    rclpy.init(domain_id=63)
    try:
        node, stub, peer, ex = start_running()
        boards = []
        peer.create_subscription(OrderBoard, "/central/orders", boards.append, LATCHED)
        client = peer.create_client(SetRunMode, "/central/set_run_mode")
        assert client.wait_for_service(timeout_sec=5)
        deadline = time.monotonic() + 5
        while not boards and time.monotonic() < deadline:
            ex.spin_once(timeout_sec=0.1)
        assert boards, "주문판을 5초 안에 못 받음"
        assert boards[-1].run_mode == "RUN"
        # 1초 주기 발행 직후에 부른다: 다음 주기 전에 PAUSE 판이 오면 바로 발행한 것
        seen = len(boards)
        deadline = time.monotonic() + 3
        while len(boards) == seen and time.monotonic() < deadline:
            ex.spin_once(timeout_sec=0.02)
        assert len(boards) > seen, "주기 발행을 못 봄"
        start = time.monotonic()
        answer = _call(ex, client, SetRunMode.Request(mode="PAUSE"))
        assert (answer.accepted, answer.reason) == (True, "")
        while boards[-1].run_mode != "PAUSE" and time.monotonic() - start < 0.5:
            ex.spin_once(timeout_sec=0.01)
        assert boards[-1].run_mode == "PAUSE"
        assert time.monotonic() - start < 0.4, "1초 주기보다 먼저 와야 함"
        assert _call(ex, client, SetRunMode.Request(mode="PAUSE")).accepted is True
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


def test_invalid_modes_are_rejected_and_kept():
    rclpy.init(domain_id=63)
    try:
        node, stub, peer, ex = start_running()
        log = _Log()
        node.get_logger = lambda: log
        client = peer.create_client(SetRunMode, "/central/set_run_mode")
        assert client.wait_for_service(timeout_sec=5)
        for bad in ("STOP", "", "run", "HALT"):
            answer = _call(ex, client, SetRunMode.Request(mode=bad))
            assert (answer.accepted, answer.reason) == (False, "INVALID_REQUEST")
            assert node._run_mode == "RUN"
        assert len(log.warns) == 4
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


def test_set_run_mode_is_answered_before_running():
    rclpy.init(domain_id=64)
    try:
        node = CentralNode()
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        ex.add_node(node)
        ex.add_node(peer)
        client = peer.create_client(SetRunMode, "/central/set_run_mode")
        assert client.wait_for_service(timeout_sec=5)
        answer = _call(ex, client, SetRunMode.Request(mode="RUN"))
        assert answer.accepted is True
        assert node._run_mode == "RUN"
        assert node._life.state == "CONNECTING"
        node.destroy_node()
        peer.destroy_node()
    finally:
        rclpy.shutdown()


def test_list_only_stays_syncing_until_run_mode():
    rclpy.init(domain_id=65)
    try:
        node = CentralNode()
        log = _Log()
        node.get_logger = lambda: log
        stub = make_stub([("t1", {"A": 1}, 10, "RECEIVED")], run_mode=None)
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        for n in (node, stub, peer):
            ex.add_node(n)
        boards = []
        peer.create_subscription(OrderBoard, "/central/orders", boards.append, LATCHED)
        _spin(ex, 3.0)
        assert node._life.state == "SYNCING"
        assert boards == []
        assert any("작업 모드 기다리는 중" in m for m in log.infos)
        assert stub.list_calls == 1
        client = peer.create_client(SetRunMode, "/central/set_run_mode")
        assert client.wait_for_service(timeout_sec=5)
        assert _call(ex, client, SetRunMode.Request(mode="RUN")).accepted is True
        _spin(ex, 1.5)
        assert node._life.state == "RUNNING"
        assert boards and {b.run_mode for b in boards} == {"RUN"}
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


def test_mode_before_list_logs_running():
    """작업 모드가 목록보다 먼저 와도 RUNNING이 될 때 로그를 남긴다 (S1 ~ S6 확인에서 찾음)."""
    rclpy.init(domain_id=66)
    try:
        node = CentralNode()
        log = _Log()
        node.get_logger = lambda: log
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        ex.add_node(node)
        ex.add_node(peer)
        client = peer.create_client(SetRunMode, "/central/set_run_mode")
        assert client.wait_for_service(timeout_sec=5)
        assert _call(ex, client, SetRunMode.Request(mode="RUN")).accepted is True
        assert node._life.state == "CONNECTING"
        stub = make_stub([("t1", {"A": 1}, 10, "RECEIVED")], run_mode=None)
        ex.add_node(stub)
        wait_running(ex, node)
        assert any("목록과 작업 모드 확인: RUNNING 주문판 1건" in m for m in log.infos)
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


# ---- 운영 모드가 바뀌면 SYNCING으로 다시 들어감 (TM-02) ----
def _publish_mode(peer, mode):
    pub = peer.create_publisher(SystemMode, "/system/mode", LATCHED)
    pub.publish(SystemMode(mode=mode))
    return pub


def test_mode_change_resyncs_with_delayed_list():
    rclpy.init(domain_id=68)
    try:
        node, stub, peer, ex = start_running([("t1", {"A": 1}, 10, "RECEIVED")])
        states = []
        boards = []
        peer.create_subscription(CentralState, "/central/state", states.append, LATCHED)
        peer.create_subscription(OrderBoard, "/central/orders", boards.append, LATCHED)
        _spin(ex, 0.5)
        boot_id = node._life.boot_id
        calls = stub.list_calls
        states.clear()
        pub = _publish_mode(peer, SystemMode.MODE_NORMAL)
        _spin(ex, 1.2)
        assert stub.list_calls == calls  # 1.5초 미룸
        assert len([s for s in states if s.state == "SYNCING"]) >= 2
        wait_running(ex, node)
        assert stub.list_calls == calls + 1
        assert node._life.boot_id == boot_id
        assert {s.boot_id for s in states} == {boot_id}
        _spin(ex, 0.5)
        assert boards and boards[-1].run_mode == "RUN"
        del pub
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


def test_same_or_first_mode_does_nothing():
    rclpy.init(domain_id=69)
    try:
        node, stub, peer, ex = start_running()
        calls = stub.list_calls
        pub = _publish_mode(peer, SystemMode.MODE_TEST)  # stub이 이미 낸 값과 같음
        _spin(ex, 2.5)
        assert node._life.state == "RUNNING"
        assert stub.list_calls == calls
        del pub
        for n in (node, stub, peer):
            n.destroy_node()
    finally:
        rclpy.shutdown()


def test_late_list_answer_after_resync_is_dropped():
    rclpy.init(domain_id=70)
    release = threading.Event()
    silent_ex = thread = None
    try:
        node = CentralNode()
        silent = rclpy.create_node("central_test_silent")
        silent.create_publisher(SystemMode, "/system/mode", LATCHED).publish(
            SystemMode(mode=SystemMode.MODE_TEST))
        seen = {"calls": 0}

        def slow(request, response):
            seen["calls"] += 1
            if seen["calls"] == 1:
                release.wait(timeout=8)  # 첫 요청의 답만 늦춘다
            response.accepted = True
            return response

        silent.create_service(ListOpenTrips, "/bridge/list_board_trips", slow)
        silent_ex = SingleThreadedExecutor()
        silent_ex.add_node(silent)
        thread = threading.Thread(target=silent_ex.spin, daemon=True)
        thread.start()
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        ex.add_node(node)
        ex.add_node(peer)
        deadline = time.monotonic() + 5
        while node._pending is None and time.monotonic() < deadline:
            ex.spin_once(timeout_sec=0.1)
        assert node._pending is not None and node._life.state == "SYNCING"
        client = peer.create_client(SetRunMode, "/central/set_run_mode")
        assert client.wait_for_service(timeout_sec=5)
        assert _call(ex, client, SetRunMode.Request(mode="RUN")).accepted is True
        pub = _publish_mode(peer, SystemMode.MODE_NORMAL)
        _spin(ex, 0.3)
        assert node._pending is None  # 걸린 요청을 버림
        release.set()  # 늦은 답이 이제 도착한다
        _spin(ex, 0.8)
        assert seen["calls"] == 1  # 1.5초 안에는 새 요청이 없다
        assert node._life.state == "SYNCING"
        wait_running(ex, node)
        assert seen["calls"] == 2  # 새 요청이 나가 RUNNING
        del pub
        node.destroy_node()
        peer.destroy_node()
        silent.destroy_node()
    finally:
        release.set()
        if silent_ex is not None:
            silent_ex.shutdown()
        if thread is not None:
            thread.join(timeout=3)
        rclpy.shutdown()


def test_mode_change_while_connecting_does_not_resync():
    rclpy.init(domain_id=71)
    try:
        node = CentralNode()
        peer = rclpy.create_node("central_test_peer")
        ex = SingleThreadedExecutor()
        ex.add_node(node)
        ex.add_node(peer)
        pub = _publish_mode(peer, SystemMode.MODE_TEST)
        _spin(ex, 0.5)
        pub2 = _publish_mode(peer, SystemMode.MODE_NORMAL)
        _spin(ex, 1.0)
        assert node._life.state == "CONNECTING"
        del pub, pub2
        node.destroy_node()
        peer.destroy_node()
    finally:
        rclpy.shutdown()
