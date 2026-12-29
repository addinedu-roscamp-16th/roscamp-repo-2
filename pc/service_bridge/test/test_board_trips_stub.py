"""board_trips_stub: DB 없는 브리지 대역. DB 틀(pool · conn · seeded)을 쓰지 않는다."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from fleet_interfaces.srv import Hello, ListOpenTrips, ReportCommand, ReportEvent, ReportTrip  # noqa: E402
from rclpy.executors import SingleThreadedExecutor  # noqa: E402

DOMAIN = 93


def call(node, srv_type, name, req, timeout=5.0):
    cli = node.create_client(srv_type, name)
    assert cli.wait_for_service(timeout_sec=timeout)
    fut = cli.call_async(req)
    rclpy.spin_until_future_complete(node, fut, timeout_sec=timeout)
    assert fut.done()
    return fut.result()


@pytest.fixture
def stub_env(tmp_path):
    """같은 프로세스에 대역 노드 + 클라이언트 노드. make(trips_file=None)로 대역을 띄운다.
    trips_file이 없으면 --trips를 주지 않은 것과 같다(None)."""
    from service_bridge.tools.board_trips_stub import BoardTripsStub, load_trips
    rclpy.init(domain_id=DOMAIN)
    made = []

    def make(trips_file=None, **kw):
        trips = load_trips(trips_file) if trips_file else None
        stub = BoardTripsStub(trips, **kw)
        client = rclpy.create_node("stub_test_client")
        ex = SingleThreadedExecutor()
        ex.add_node(stub)
        t = threading.Thread(target=ex.spin, daemon=True)
        t.start()
        made.append((ex, t, stub, client))
        return client

    try:
        yield make
    finally:
        for ex, t, stub, client in made:
            ex.shutdown(timeout_sec=2.0)
            t.join(timeout=3)
            stub.destroy_node()
            client.destroy_node()
        rclpy.shutdown()


def hello(client, boot):
    r = call(client, Hello, "/bridge/hello", Hello.Request(node="fleet", boot_id=boot))
    return r.accepted, r.epoch


def test_hello_same_boot_same_epoch_new_boot_next_epoch(stub_env):
    c = stub_env()
    assert hello(c, "b1") == (True, 1)
    assert hello(c, "b1") == (True, 1)
    assert hello(c, "b2") == (True, 2)


def test_report_trip_is_always_applied(stub_env):
    c = stub_env()
    for trip_id, status in (("T-1", "FILLING"), ("zzz", "SHIPPED"), ("", "HELD")):
        r = call(c, ReportTrip, "/bridge/report_trip",
                 ReportTrip.Request(trip_id=trip_id, report_epoch=1, report_n=1, status=status))
        assert (r.accepted, r.result) == (True, "APPLIED")


def test_report_command_is_accepted(stub_env):
    c = stub_env()
    r = call(c, ReportCommand, "/bridge/report_command",
             ReportCommand.Request(request_id="r1", command="set_lock", target="pode1",
                                   result="ACCEPTED"))
    assert r.accepted is True


def test_report_event_is_accepted(stub_env):
    """대역도 사건을 받아 준다. 없으면 fleet 대기열에 쌓이기만 한다 (C-09a)."""
    c = stub_env()
    r = call(c, ReportEvent, "/bridge/report_event",
             ReportEvent.Request(event_id="e1", level="ERROR", source="fleet",
                                 code="SWAP_FAILED", robot_id="arm_ship"))
    assert r.accepted is True


def test_list_board_trips_still_answers(stub_env, tmp_path):
    f = tmp_path / "trips.json"
    f.write_text(json.dumps([
        {"trip_id": "T-1", "items": {"mentos": 1}, "submitted_at": "2026-11-28T09:00:00+00:00"},
        {"trip_id": "T-2", "items": {"mygummy": 2}, "status": "ASSIGNED",
         "submitted_at": "2026-11-28T09:01:00+00:00"}]))
    c = stub_env(str(f))
    r = call(c, ListOpenTrips, "/bridge/list_board_trips", ListOpenTrips.Request())
    assert r.accepted and [t.trip_id for t in r.trips] == ["T-1", "T-2"]
    assert r.trips[1].status == "ASSIGNED" and r.trips[1].items[0].count == 2


def test_list_board_trips_empty_without_file(stub_env):
    c = stub_env()
    r = call(c, ListOpenTrips, "/bridge/list_board_trips", ListOpenTrips.Request())
    assert r.accepted and list(r.trips) == []


def test_stub_logs_that_it_is_a_stand_in():
    # 설치된 옛 사본이 아니라 이 작업 트리의 대역을 띄운다
    pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, ROS_DOMAIN_ID="94", PYTHONUNBUFFERED="1",
               PYTHONPATH=os.pathsep.join(filter(None, [pkg_root, os.environ.get("PYTHONPATH")])))
    p = subprocess.Popen([sys.executable, "-m", "service_bridge.tools.board_trips_stub"],
                         env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        out = ""
        timer = threading.Timer(4.0, p.terminate)
        timer.start()
        for line in p.stdout:
            out += line
            if "브리지 대역(DB 없음)" in line:
                break
        timer.cancel()
    finally:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
    assert "브리지 대역(DB 없음)" in out
    assert "list_open_trips: 주문판 따라 함" in out   # 파일이 없으면 주문판을 따라 함


def test_stub_does_not_import_psycopg():
    r = subprocess.run(
        [sys.executable, "-c",
         "import sys; import service_bridge.tools.board_trips_stub; "
         "assert 'psycopg' not in sys.modules"],
        timeout=30)
    assert r.returncode == 0


def test_rejection_note_warns_on_transitions_the_real_bridge_rejects():
    from service_bridge.tools.board_trips_stub import rejection_note
    assert rejection_note("TRANSPORTING", "CANCELLED", "", "", "T-1").startswith(
        "진짜 브리지는 거절: TRANSPORTING→CANCELLED")
    assert rejection_note("HELD", "RECEIVED", "", "", "T-1") == ""
    assert rejection_note("RECEIVED", "RECEIVED", "", "", "T-1") == ""


def test_rejection_note_checks_reason_and_robot_for_held():
    from service_bridge.tools.board_trips_stub import rejection_note
    # HELD → CANCELLED는 개발자 강제 종료(OPERATOR_ABORT)만 (U-02)
    note = rejection_note("HELD", "CANCELLED", "", "", "T-1")
    assert "진짜 브리지는 거절" in note and "사유=''" in note
    assert rejection_note("HELD", "CANCELLED", "OPERATOR_ABORT", "", "T-1") == ""
    # HELD → FILLING_PAUSE는 로봇을 비운 재배정 대기만 (U-03)
    assert rejection_note("HELD", "FILLING_PAUSE", "ARM_FAULT", "pode1", "T-1") != ""
    assert rejection_note("HELD", "FILLING_PAUSE", "ARM_FAULT", "", "T-1") == ""


def test_stub_logs_rejected_transition_but_still_answers_applied(stub_env):
    c = stub_env()
    for status in ("ASSIGNED", "HELD"):
        req = ReportTrip.Request(trip_id="T-9", status=status)
        r = call(c, ReportTrip, "/bridge/report_trip", req)
        assert r.accepted and r.result == "APPLIED"
    req = ReportTrip.Request(trip_id="T-9", status="CANCELLED")
    r = call(c, ReportTrip, "/bridge/report_trip", req)
    assert r.accepted and r.result == "APPLIED"


# ---- 작업 모드(SetRunMode): 새 central boot_id마다 한 번 ----
def _run_mode_env(run_mode=None, replies=None):
    """대역 + 가짜 SetRunMode 서버 · CentralState 발행 노드. (stub, peer, requests, publish) 반환."""
    from fleet_core.common.contract import to_ros_qos
    from fleet_interfaces.msg import CentralState
    from fleet_interfaces.srv import SetRunMode
    from service_bridge.tools.board_trips_stub import BoardTripsStub
    from service_bridge.tools.common import load_default_contract

    contract = load_default_contract()
    stub = BoardTripsStub([], **({"run_mode": run_mode} if run_mode else {}))
    peer = rclpy.create_node("run_mode_peer")
    requests = []
    answers = list(replies or [])

    def on_set(request, response):
        requests.append(request.mode)
        response.accepted = answers.pop(0) if answers else True
        response.reason = "" if response.accepted else "INVALID_REQUEST"
        return response

    peer.create_service(SetRunMode, contract.name("set_run_mode"), on_set)
    pub = peer.create_publisher(CentralState, contract.name("central_state"),
                                to_ros_qos(contract.qos("central_state")))
    ex = SingleThreadedExecutor()
    ex.add_node(stub)
    ex.add_node(peer)

    def publish(boot_id, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            pub.publish(CentralState(boot_id=boot_id, state="SYNCING"))
            ex.spin_once(timeout_sec=0.2)

    return stub, peer, ex, requests, publish


@pytest.fixture
def run_mode_env():
    rclpy.init(domain_id=DOMAIN)
    made = []

    def make(**kw):
        env = _run_mode_env(**kw)
        made.append(env)
        return env

    try:
        yield make
    finally:
        for stub, peer, ex, *_ in made:
            ex.shutdown(timeout_sec=2.0)
            stub.destroy_node()
            peer.destroy_node()
        rclpy.shutdown()


def test_stub_sends_run_mode_once_per_new_boot_id(run_mode_env):
    stub, peer, ex, requests, publish = run_mode_env()
    publish("b1", 5.0)
    assert requests == ["RUN"]
    publish("b1", 2.0)
    assert requests == ["RUN"]
    publish("b2", 3.0)
    assert requests == ["RUN", "RUN"]


def test_stub_run_mode_pause_option(run_mode_env):
    stub, peer, ex, requests, publish = run_mode_env(run_mode="PAUSE")
    publish("b1", 3.0)
    assert requests == ["PAUSE"]


def test_stub_retries_after_rejection(run_mode_env):
    stub, peer, ex, requests, publish = run_mode_env(replies=[False, True])
    publish("b1", 4.0)
    assert requests == ["RUN", "RUN"]
    publish("b1", 2.0)
    assert requests == ["RUN", "RUN"]


def _latched_mode(client, timeout=5.0):
    """contract system_mode QoS로 늦게 구독해 받은 /system/mode 메시지."""
    from fleet_core.common.contract import to_ros_qos
    from fleet_interfaces.msg import SystemMode
    from service_bridge.tools.common import load_default_contract
    contract = load_default_contract()
    got = []
    client.create_subscription(SystemMode, contract.name("system_mode"), got.append,
                               to_ros_qos(contract.qos("system_mode")))
    end = time.monotonic() + timeout
    while not got and time.monotonic() < end:
        rclpy.spin_once(client, timeout_sec=0.1)
    assert got, "/system/mode를 받지 못함"
    return got[0]


def test_stub_publishes_given_mode(stub_env):
    c = stub_env(mode="NORMAL")
    assert _latched_mode(c).mode == "NORMAL"


def test_stub_default_mode_is_test(stub_env):
    c = stub_env()
    assert _latched_mode(c).mode == "TEST"


@pytest.mark.parametrize("bad", ["STOP", "test"])
def test_stub_cli_rejects_unknown_mode(bad):
    from service_bridge.tools.board_trips_stub import main
    with pytest.raises(SystemExit) as e:
        main(["x", "--mode", bad])
    assert e.value.code == 2


def test_stub_cli_rejects_stop():
    # choices가 넓어져 STOP이 통과하는 일을 막는 시험 (STOP을 보내는 길은 만들지 않는다)
    from service_bridge.tools.board_trips_stub import main
    with pytest.raises(SystemExit) as e:
        main(["board_trips_stub", "--run-mode", "STOP"])
    assert e.value.code == 2


def test_stub_with_real_central_runs_with_run_board():
    pytest.importorskip("central")
    from central.central_node import CentralNode
    from rclpy.executors import MultiThreadedExecutor
    from service_bridge.tools.board_trips_stub import BoardTripsStub

    rclpy.init(domain_id=DOMAIN)
    ex = MultiThreadedExecutor(num_threads=4)
    node = CentralNode()
    stub = BoardTripsStub([])
    try:
        ex.add_node(node)
        ex.add_node(stub)
        end = time.monotonic() + 10.0
        while time.monotonic() < end and node._life.state != "RUNNING":
            ex.spin_once(timeout_sec=0.1)
        assert node._life.state == "RUNNING"
        assert node._run_mode == "RUN"
    finally:
        ex.shutdown(timeout_sec=2.0)
        stub.destroy_node()
        node.destroy_node()
        rclpy.shutdown()


def test_stub_resends_after_no_reply():
    """첫 요청에 답이 없으면(central이 받고 죽음) 5 s 뒤 다시 보낸다."""
    from fleet_core.common.contract import to_ros_qos
    from fleet_interfaces.msg import CentralState
    from fleet_interfaces.srv import SetRunMode
    from rclpy.callback_groups import ReentrantCallbackGroup
    from rclpy.executors import MultiThreadedExecutor
    from service_bridge.tools.board_trips_stub import BoardTripsStub
    from service_bridge.tools.common import load_default_contract

    rclpy.init(domain_id=DOMAIN)
    contract = load_default_contract()
    stub = BoardTripsStub([])
    peer = rclpy.create_node("no_reply_peer")
    requests = []

    def on_set(request, response):
        requests.append(request.mode)
        if len(requests) == 1:
            time.sleep(8.0)   # 첫 요청은 늦게 답한다(그 사이 stub은 버림)
        response.accepted = True
        return response

    peer.create_service(SetRunMode, contract.name("set_run_mode"), on_set,
                        callback_group=ReentrantCallbackGroup())
    pub = peer.create_publisher(CentralState, contract.name("central_state"),
                                to_ros_qos(contract.qos("central_state")))
    peer_ex = MultiThreadedExecutor(num_threads=3)
    peer_ex.add_node(peer)
    stub_ex = SingleThreadedExecutor()
    stub_ex.add_node(stub)
    t = threading.Thread(target=peer_ex.spin, daemon=True)
    t.start()
    try:
        end = time.monotonic() + 12.0
        while time.monotonic() < end and len(requests) < 2:
            pub.publish(CentralState(boot_id="b1", state="SYNCING"))
            stub_ex.spin_once(timeout_sec=0.2)
        assert requests == ["RUN", "RUN"]
    finally:
        peer_ex.shutdown(timeout_sec=10)
        t.join(timeout=12)
        stub_ex.shutdown(timeout_sec=2.0)
        stub.destroy_node()
        peer.destroy_node()
        rclpy.shutdown()


# ---- fleet 재시작 복구용 /bridge/list_open_trips (C-01) ----
def _trip_file(path, trip_id):
    path.write_text(json.dumps([
        {"trip_id": trip_id, "items": {"mentos": 1}, "submitted_at": "2026-11-28T09:00:00+00:00"}]))
    return str(path)


def _list_open(client, epoch, timeout=5.0):
    return call(client, ListOpenTrips, "/bridge/list_open_trips",
                ListOpenTrips.Request(epoch=epoch), timeout=timeout)


def test_open_trips_with_current_epoch(stub_env, tmp_path):
    from service_bridge.tools.board_trips_stub import load_trips
    trips_f = _trip_file(tmp_path / "t.json", "T-1")
    open_f = _trip_file(tmp_path / "o.json", "T-9")
    c = stub_env(trips_f, open_trips=load_trips(open_f))
    assert hello(c, "b1") == (True, 1)
    r = _list_open(c, 1)
    assert r.accepted and [t.trip_id for t in r.trips] == ["T-9"]
    r = call(c, ListOpenTrips, "/bridge/list_board_trips", ListOpenTrips.Request())
    assert [t.trip_id for t in r.trips] == ["T-1"]


def test_open_trips_default_to_board_trips(stub_env, tmp_path):
    c = stub_env(_trip_file(tmp_path / "t.json", "T-1"))
    assert hello(c, "b1") == (True, 1)
    r = _list_open(c, 1)
    assert r.accepted and [t.trip_id for t in r.trips] == ["T-1"]


@pytest.mark.parametrize("epoch", [0, 2])
def test_open_trips_reject_other_epoch(stub_env, tmp_path, epoch):
    c = stub_env(_trip_file(tmp_path / "t.json", "T-1"))
    assert hello(c, "b1") == (True, 1)
    r = _list_open(c, epoch)
    assert (r.accepted, r.reason, list(r.trips)) == (False, "INVALID_REQUEST", [])


def test_open_trips_wrong_epoch_option(stub_env, tmp_path):
    c = stub_env(_trip_file(tmp_path / "t.json", "T-1"), list_wrong_epoch=True)
    assert hello(c, "b1") == (True, 1)
    r = _list_open(c, 1)
    assert (r.accepted, r.reason, list(r.trips)) == (False, "INVALID_REQUEST", [])


def test_open_trips_reject_n_times(stub_env):
    c = stub_env(open_trips=[], list_reject=2)
    assert hello(c, "b1") == (True, 1)
    for _ in range(2):
        r = _list_open(c, 1)
        assert (r.accepted, r.reason) == (False, "DB_ERROR")
    assert _list_open(c, 1).accepted is True


def test_open_trips_delay(stub_env):
    c = stub_env(open_trips=[], list_delay=1.0)
    assert hello(c, "b1") == (True, 1)
    t0 = time.monotonic()
    r = _list_open(c, 1)
    assert r.accepted and time.monotonic() - t0 >= 0.9


def test_no_reply_list_does_not_block_other_servers(stub_env):
    c = stub_env(list_no_reply=True)
    cli = c.create_client(ListOpenTrips, "/bridge/list_open_trips")
    assert cli.wait_for_service(timeout_sec=5.0)
    assert hello(c, "b1") == (True, 1)
    fut = cli.call_async(ListOpenTrips.Request(epoch=1))
    rclpy.spin_until_future_complete(c, fut, timeout_sec=1.5)
    assert not fut.done()    # 답이 오지 않는다
    assert hello(c, "b1") == (True, 1)   # 그동안 다른 서버는 바로 답한다
    r = call(c, ReportTrip, "/bridge/report_trip",
             ReportTrip.Request(trip_id="T-1", report_epoch=1, report_n=1, status="FILLING"),
             timeout=2.0)
    assert (r.accepted, r.result) == (True, "APPLIED")
    cli.remove_pending_request(fut)


def test_stub_cli_list_options():
    from service_bridge.tools.board_trips_stub import build_parser
    o = build_parser().parse_args(
        ["--open-trips", "f.json", "--list-delay", "1.5", "--list-reject", "2",
         "--list-no-reply", "--list-wrong-epoch"])
    assert (o.open_trips, o.list_delay, o.list_reject, o.list_no_reply, o.list_wrong_epoch) == (
        "f.json", 1.5, 2, True, True)
    d = build_parser().parse_args([])
    assert (d.open_trips, d.list_delay, d.list_reject, d.list_no_reply, d.list_wrong_epoch) == (
        None, 0.0, 0, False, False)


@pytest.mark.parametrize("epoch", [0, 1])
def test_open_trips_rejected_before_hello(stub_env, tmp_path, epoch):
    # 세션이 없으면(Hello 전) 요청 번호와 상관없이 거절 (진짜 브리지와 같음)
    c = stub_env(_trip_file(tmp_path / "t.json", "T-1"))
    r = _list_open(c, epoch)
    assert (r.accepted, r.reason, list(r.trips)) == (False, "INVALID_REQUEST", [])


# ---- 목록 파일 칸 넓힘 · 파일 없을 때 주문판 따라 하기 (C-01 PR 3) ----
def test_load_trips_reads_robot_reason_placed_missing(tmp_path):
    from service_bridge.tools.board_trips_stub import load_trips
    f = tmp_path / "h.json"
    f.write_text(json.dumps([
        {"trip_id": "T-1", "items": {"A": 2}, "status": "HELD", "reason": "FLEET_RESTART",
         "robot_id": "pode1", "placed": {"A": 1}, "submitted_at": "2026-11-28T09:00:00+00:00"}]))
    (t,) = load_trips(str(f))
    assert (t.status, t.reason, t.robot_id) == ("HELD", "FLEET_RESTART", "pode1")
    assert [(i.kind, i.count) for i in t.placed] == [("A", 1)]
    assert list(t.missing) == []
    # 칸이 없는 지금 파일은 그대로 읽힌다
    g = tmp_path / "g.json"
    _trip_file(g, "T-2")
    (u,) = load_trips(str(g))
    assert (u.reason, u.robot_id, list(u.placed), list(u.missing)) == ("", "", [], [])


def _publish_board(client, order_ids):
    from fleet_core.common.contract import to_ros_qos
    from fleet_interfaces.msg import Order, OrderBoard, OrderItem
    from service_bridge.tools.common import load_default_contract
    contract = load_default_contract()
    pub = client.create_publisher(OrderBoard, contract.name("order_board"),
                                  to_ros_qos(contract.qos("order_board")))
    orders = [Order(order_id=o, items=[OrderItem(kind="A", count=1)]) for o in order_ids]
    pub.publish(OrderBoard(run_mode="RUN", orders=orders))
    return pub


def _open_ids(client, epoch):
    r = _list_open(client, epoch)
    assert r.accepted
    return [(t.trip_id, t.status, {i.kind: i.count for i in t.items}) for t in r.trips]


def _wait_open(client, epoch, want, timeout=5.0):
    # 대역이 주문판을 받기 전에는 DB_ERROR로 거절하므로 받아들일 때까지 다시 묻는다
    end = time.monotonic() + timeout
    got = None
    while time.monotonic() < end:
        r = _list_open(client, epoch)
        got = ([(t.trip_id, t.status, {i.kind: i.count for i in t.items}) for t in r.trips]
               if r.accepted else (r.accepted, r.reason))
        if got == want:
            return got
        time.sleep(0.1)
    return got


def test_open_list_mirrors_the_board_without_files(stub_env):
    c = stub_env()
    assert hello(c, "b1") == (True, 1)
    # 주문판을 아직 못 봄: 빈 목록이 아니라 DB_ERROR(fleet이 다시 묻는다, Ruling F13)
    r = _list_open(c, 1)
    assert (r.accepted, r.reason, list(r.trips)) == (False, "DB_ERROR", [])
    pub = _publish_board(c, ["O-1"])
    assert _wait_open(c, 1, [("O-1", "RECEIVED", {"A": 1})]) == [("O-1", "RECEIVED", {"A": 1})]
    # central용 목록은 그대로 빈 목록
    r = call(c, ListOpenTrips, "/bridge/list_board_trips", ListOpenTrips.Request())
    assert list(r.trips) == []
    del pub


def test_open_list_uses_the_file_when_given(stub_env, tmp_path):
    from service_bridge.tools.board_trips_stub import load_trips
    c = stub_env(open_trips=load_trips(_trip_file(tmp_path / "o.json", "T-9")))
    assert hello(c, "b1") == (True, 1)
    pub = _publish_board(c, ["O-1"])
    time.sleep(1.0)
    assert [t[0] for t in _open_ids(c, 1)] == ["T-9"]
    del pub


def test_open_list_uses_trips_file_not_the_board(stub_env, tmp_path):
    c = stub_env(_trip_file(tmp_path / "t.json", "T-1"))
    assert hello(c, "b1") == (True, 1)
    pub = _publish_board(c, ["O-1"])
    time.sleep(1.0)
    assert [t[0] for t in _open_ids(c, 1)] == ["T-1"]
    del pub


def test_an_empty_trips_file_is_not_mirrored(stub_env, tmp_path):
    """--trips를 줬으면 빈 파일이어도 주문판을 따라 하지 않는다(따라 하기는 파일을 안 줬을 때만)."""
    f = tmp_path / "empty.json"
    f.write_text("[]")
    c = stub_env(str(f))
    assert hello(c, "b1") == (True, 1)
    pub = _publish_board(c, ["O-1"])
    time.sleep(1.0)
    assert _open_ids(c, 1) == []
    del pub


# ---- 모드 전환 리셋 시험용: --no-mode · --switch-mode · 가짜 /central/state (C-01 ⑤) ----
@pytest.mark.parametrize("text,want", [("NORMAL:40", ("NORMAL", 40.0)), ("TEST:0.5", ("TEST", 0.5))])
def test_parse_switch(text, want):
    from service_bridge.tools.board_trips_stub import parse_switch
    assert parse_switch(text) == want


@pytest.mark.parametrize("bad", ["NORMAL", "STOP:3", "TEST:-1", "TEST:x"])
def test_stub_cli_rejects_bad_switch(bad):
    from service_bridge.tools.board_trips_stub import main
    with pytest.raises(SystemExit) as e:
        main(["x", "--switch-mode", bad])
    assert e.value.code == 2


def test_central_plan_syncs_at_start_and_at_each_switch():
    from service_bridge.tools.board_trips_stub import central_plan
    assert central_plan([10.0], 0.0, 1.0, False) == [
        (0.0, "SYNCING"), (1.0, "RUNNING"), (10.0, "SYNCING"), (11.0, "RUNNING")]
    assert central_plan([10.0], 3.0, 1.0, False)[2:] == [(7.0, "SYNCING"), (8.0, "RUNNING")]
    assert central_plan([10.0], 0.0, 1.0, True)[2:] == [(10.0, "SYNCING")]


def test_stub_cli_mode_and_central_options():
    from service_bridge.tools.board_trips_stub import build_parser
    o = build_parser().parse_args(["--no-mode", "--switch-mode", "NORMAL:5", "--switch-mode", "TEST:9",
                                   "--fake-central-state", "--central-lead", "3",
                                   "--central-sync", "2", "--central-stuck"])
    assert (o.no_mode, o.switch_mode, o.fake_central_state, o.central_lead, o.central_sync,
            o.central_stuck) == (True, [("NORMAL", 5.0), ("TEST", 9.0)], True, 3.0, 2.0, True)
    d = build_parser().parse_args([])
    assert (d.no_mode, d.switch_mode, d.fake_central_state) == (False, None, False)


def _central_states(client, seconds):
    """central_state QoS로 구독해 seconds 동안 받은 state 값(받은 차례대로)."""
    from fleet_core.common.contract import to_ros_qos
    from fleet_interfaces.msg import CentralState
    from service_bridge.tools.common import load_default_contract
    contract = load_default_contract()
    got = []
    client.create_subscription(CentralState, contract.name("central_state"),
                               lambda m: got.append(m.state),
                               to_ros_qos(contract.qos("central_state")))
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        rclpy.spin_once(client, timeout_sec=0.1)
    return got


def test_no_mode_publishes_nothing(stub_env):
    c = stub_env(publish_mode=False)
    with pytest.raises(AssertionError):
        _latched_mode(c, timeout=1.5)


def test_switch_mode_publishes_the_new_mode_later(stub_env):
    c = stub_env(switches=[("NORMAL", 1.0)])
    assert _latched_mode(c).mode == "TEST"
    time.sleep(1.5)
    assert _latched_mode(c).mode == "NORMAL"        # 늦게 붙은 구독도 마지막 값(LATCHED)


def test_fake_central_state_goes_syncing_then_running(stub_env):
    c = stub_env(fake_central=True, central_sync=0.5)
    states = _central_states(c, 2.0)
    assert states[0] == "SYNCING" and "RUNNING" in states


def test_the_stub_does_not_answer_its_own_fake_central_state(stub_env):
    c = stub_env(fake_central=True, central_sync=0.5)
    from fleet_interfaces.srv import SetRunMode
    from service_bridge.tools.common import load_default_contract
    asked = []
    srv = c.create_service(SetRunMode, load_default_contract().name("set_run_mode"),
                           lambda req, res: (asked.append(req.mode), setattr(res, "accepted", True), res)[2])
    _central_states(c, 2.0)
    assert asked == []
    del srv
