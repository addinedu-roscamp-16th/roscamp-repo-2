"""브리지 노드: mode 매개변수, 서버 한 바퀴, DB 준비 전에는 서버 없음 (설계 6.1)."""
import threading
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from builtin_interfaces.msg import Time  # noqa: E402
from fleet_core.common.contract import to_ros_qos  # noqa: E402
from fleet_interfaces.msg import EStop, SystemMode  # noqa: E402
from fleet_interfaces.srv import (  # noqa: E402
    Hello,
    ListOpenTrips,
    ReportCommand,
    ReportEvent,
    ReportTrip,
)
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.parameter import Parameter  # noqa: E402
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy  # noqa: E402
from service_bridge.core.db import DbBundle, DbHolder, make_pool  # noqa: E402
from service_bridge.core.estop import EStopState  # noqa: E402
from service_bridge.ros.bridge_node import BridgeNode  # noqa: E402
from service_bridge.tools.common import load_default_contract  # noqa: E402
from service_bridge.tools.trips import insert_trip  # noqa: E402

DOMAIN = 58


def _mode(value):
    return [Parameter("mode", value=value)]


@pytest.fixture
def ros():
    rclpy.init(domain_id=DOMAIN)
    try:
        yield
    finally:
        rclpy.shutdown()


@pytest.fixture
def spin(ros):
    """노드들을 MultiThreadedExecutor로 뒤에서 돌린다."""
    ex = MultiThreadedExecutor(num_threads=4)
    nodes = []

    def add(*ns):
        for n in ns:
            nodes.append(n)
            ex.add_node(n)

    thread = threading.Thread(target=ex.spin, daemon=True)
    thread.start()
    try:
        yield add
    finally:
        ex.shutdown(timeout_sec=2.0)
        thread.join(timeout=3)
        for n in nodes:
            n.destroy_node()


def _call(client, request):
    assert client.wait_for_service(timeout_sec=10)
    future = client.call_async(request)
    deadline = time.monotonic() + 5
    while not future.done() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert future.done()
    return future.result()


@pytest.mark.parametrize("overrides", [[], _mode("test")])
def test_mode_must_be_given_and_valid(ros, pool, overrides):
    with pytest.raises(ValueError):
        BridgeNode(pool, parameter_overrides=overrides)


def test_report_trip_round_trip(spin, pool, conn, seeded):
    _, trip = insert_trip(conn, seeded["account_id"], {"mentos": 1})
    bridge = BridgeNode(pool, parameter_overrides=_mode("TEST"))
    peer = rclpy.create_node("bridge_test_peer")
    spin(bridge, peer)
    hello = peer.create_client(Hello, "/bridge/hello")
    report = peer.create_client(ReportTrip, "/bridge/report_trip")

    res = _call(hello, Hello.Request(node="fleet", boot_id="b1"))
    assert (res.accepted, res.epoch) == (True, 1)

    req = ReportTrip.Request(trip_id=trip, report_epoch=1, report_n=1, status="ASSIGNED",
                             robot_id="pode1")
    res = _call(report, req)
    assert (res.accepted, res.result) == (True, "APPLIED")
    res = _call(report, req)
    assert (res.accepted, res.result) == (True, "DUPLICATE")


def test_report_command_round_trip(spin, pool, conn, seeded):
    """/bridge/report_command가 열려 있고 응답 전에 final_result가 커밋된다 (IR-12)."""
    conn.execute(
        "INSERT INTO admin_action (account_id, action, robot_id, request_id, result) "
        "VALUES (%s, 'LOCK_RELEASE', 'pode1', 'R-1', 'SENT')", (seeded["account_id"],))
    bridge = BridgeNode(pool, parameter_overrides=_mode("TEST"))
    peer = rclpy.create_node("bridge_test_peer")
    spin(bridge, peer)
    client = peer.create_client(ReportCommand, "/bridge/report_command")

    res = _call(client, ReportCommand.Request(
        request_id="R-1", command="set_lock", target="pode1", result="ACCEPTED"))
    assert res.accepted is True
    assert conn.execute("select final_result from admin_action where request_id='R-1'"
                        ).fetchone()[0] == "ACCEPTED"


def test_report_event_round_trip(spin, pool, conn, seeded):
    """/bridge/report_event가 열려 있고 응답 전에 알림 줄이 커밋된다 (IR-12, C-09a)."""
    bridge = BridgeNode(pool, parameter_overrides=_mode("TEST"))
    peer = rclpy.create_node("bridge_test_peer")
    spin(bridge, peer)
    client = peer.create_client(ReportEvent, "/bridge/report_event")

    req = ReportEvent.Request(event_id="E-1", level="ERROR", source="pode1", code="SWAP_FAILED",
                              robot_id="pode1", detail="arm_ship: GRIPPER")
    assert _call(client, req).accepted is True
    assert _call(client, req).accepted is True  # 다시 보내도 알림은 하나
    assert conn.execute("select count(*) from alert where event_id='E-1'").fetchone()[0] == 1


def test_list_board_trips_server_answers_after_db(spin, pool, conn, seeded):
    """DB가 붙은 뒤 /bridge/list_board_trips가 끝나지 않은 건을 접수 순서로 돌려준다 (설계 6.3)."""
    ids = []
    for kind in ("mentos", "mygummy"):
        _, trip = insert_trip(conn, seeded["account_id"], {kind: 1})
        conn.execute("INSERT INTO trip_dispatch (trip_id) VALUES (%s)", (trip,))
        ids.append(trip)
    bridge = BridgeNode(pool, parameter_overrides=_mode("TEST"))
    peer = rclpy.create_node("bridge_test_peer")
    spin(bridge, peer)
    client = peer.create_client(ListOpenTrips, "/bridge/list_board_trips")

    res = _call(client, ListOpenTrips.Request(epoch=0))
    assert res.accepted is True
    assert [t.trip_id for t in res.trips] == ids
    assert [(i.kind, i.count) for i in res.trips[0].items] == [("mentos", 1)]
    assert res.trips[0].status == "RECEIVED"


def test_list_open_trips_server_answers_after_db(spin, pool, conn, seeded):
    """/bridge/list_open_trips는 Hello로 받은 세대 번호로 부르면 목록을, 다른 번호면 INVALID_REQUEST를 준다 (C-01)."""
    ids = []
    for kind in ("mentos", "mygummy"):
        _, trip = insert_trip(conn, seeded["account_id"], {kind: 1})
        conn.execute("INSERT INTO trip_dispatch (trip_id) VALUES (%s)", (trip,))
        ids.append(trip)
    bridge = BridgeNode(pool, parameter_overrides=_mode("TEST"))
    peer = rclpy.create_node("bridge_test_peer")
    spin(bridge, peer)
    hello = _call(peer.create_client(Hello, "/bridge/hello"),
                  Hello.Request(node="fleet", boot_id="b1"))
    assert hello.accepted is True
    client = peer.create_client(ListOpenTrips, "/bridge/list_open_trips")

    res = _call(client, ListOpenTrips.Request(epoch=hello.epoch))
    assert res.accepted is True
    assert [t.trip_id for t in res.trips] == ids

    res = _call(client, ListOpenTrips.Request(epoch=hello.epoch + 1))
    assert res.accepted is False and res.reason == "INVALID_REQUEST"
    assert list(res.trips) == []


def test_no_servers_until_db_ready(spin):
    dead = make_pool("postgresql://postgres:x@127.0.0.1:1/none", open=False)
    dead.open(wait=False)
    try:
        bridge = BridgeNode(dead, parameter_overrides=_mode("TEST"))
        spin(bridge)
        time.sleep(0.5)  # 발행 뒤에 붙는 구독자 (LATCHED라 받아야 함)
        peer = rclpy.create_node("bridge_test_late")
        modes = []
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
        peer.create_subscription(SystemMode, "/system/mode", modes.append, qos)
        spin(peer)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            time.sleep(0.05)
        assert [m.mode for m in modes] == ["TEST"]
        services = {name for name, _ in peer.get_service_names_and_types()}
        assert "/bridge/report_trip" not in services
        assert "/bridge/report_command" not in services
        assert "/bridge/report_event" not in services
        assert "/bridge/hello" not in services
    finally:
        dead.close(timeout=1.0)


# ---- /system/mode 다시 내기 (TM-04, 설계 3-2) ----
def test_publish_mode_sends_current_mode(spin, pool, pool2):
    db = DbHolder.fixed(pool, pool, pool.conninfo)
    bridge = BridgeNode(db, parameter_overrides=_mode("NORMAL"))
    peer = rclpy.create_node("bridge_test_mode_peer")
    modes = []
    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                     durability=DurabilityPolicy.TRANSIENT_LOCAL)
    peer.create_subscription(SystemMode, "/system/mode", lambda m: modes.append(m.mode), qos)
    spin(bridge, peer)
    deadline = time.monotonic() + 5
    while modes != ["NORMAL"] and time.monotonic() < deadline:
        time.sleep(0.02)
    assert modes == ["NORMAL"] and bridge.mode == "NORMAL"
    db.swap("TEST", DbBundle(pool2.conninfo, pool2, pool2))
    assert bridge.mode == "TEST"
    bridge.publish_mode()
    bridge.publish_mode()  # 같은 값이어도 낸다(P3)
    deadline = time.monotonic() + 5
    while len(modes) < 3 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert modes == ["NORMAL", "TEST", "TEST"]


def test_bridge_node_takes_holder_and_starts_it(ros, test_db, test_db2):
    from conftest import _dsn
    db = DbHolder({"NORMAL": _dsn(test_db), "TEST": _dsn(test_db2)})
    bridge = BridgeNode(db, parameter_overrides=_mode("TEST"))
    try:
        assert (db.current().gen, db.current().mode, db.current().bundle.dsn) == (
            1, "TEST", _dsn(test_db2))
        assert bridge.mode == "TEST"
    finally:
        bridge.destroy_node()
        db.current().bundle.close()


# ---- 모드 전환: fleet MODE_SWITCHED를 전환기에 알림, 절차 타이머 (7회차 C-15 TM-03) ----
class _FakeSwitcher:
    def __init__(self):
        self.seen = []
        self.steps = 0

    def on_mode_switched(self, mode, epoch):
        self.seen.append((mode, epoch))

    def step(self):
        self.steps += 1


def test_report_event_mode_switched_reaches_switcher(spin, pool, conn, seeded):
    bridge = BridgeNode(pool, parameter_overrides=_mode("NORMAL"))
    sw = _FakeSwitcher()
    bridge.attach_switcher(sw)
    peer = rclpy.create_node("bridge_test_peer")
    spin(bridge, peer)
    client = peer.create_client(ReportEvent, "/bridge/report_event")
    req = ReportEvent.Request(event_id="E-MS", level="INFO", source="fleet", code="MODE_SWITCHED",
                              robot_id="", detail="mode=TEST epoch=5 open_trips=0 offline=")
    assert _call(client, req).accepted is True
    assert sw.seen == [("TEST", 5)]
    # 다른 사건은 전환기에 가지 않음
    other = ReportEvent.Request(event_id="E-2", level="ERROR", source="pode1", code="SWAP_FAILED",
                                robot_id="pode1", detail="arm_ship: GRIPPER")
    assert _call(client, other).accepted is True
    assert sw.seen == [("TEST", 5)]
    # 절차 타이머(1초)가 step을 부름
    deadline = time.monotonic() + 5
    while sw.steps < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert sw.steps >= 2
    # central을 못 받았으니 정지 반영도, 다시 맞춤도 아님
    assert bridge.pause_applied() is False
    bridge.arm_central(time.monotonic())
    assert bridge.central_resynced() is False


def test_build_wires_switcher_ports(ros, pool):
    from service_bridge.core.mode_switch import ModeSwitcher
    from service_bridge.main import build
    node, app = build(DbHolder.fixed(pool, pool, pool.conninfo), parameter_overrides=_mode("NORMAL"))
    try:
        sw = app.state.switcher
        assert isinstance(sw, ModeSwitcher)
        assert app.state.estop is node.estop_state
        p = sw._ports
        assert p.pause_applied == node.pause_applied and p.wake_run_mode == node.wake_run_mode
        assert p.publish_mode == node.publish_mode and p.arm_central == node.arm_central
        assert p.central_resynced == node.central_resynced
        assert p.forget_backoff == node.forget_backoff
        ws = app.state.web_switch
        assert (p.stop_listener, p.start_listener, p.reset_screens) == (
            ws.stop_listener, ws.start_listener, ws.reset_screens)
        assert node._switcher is sw
    finally:
        node.destroy_node()


def _wait(cond, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not cond():
        time.sleep(0.05)
    return cond()


def test_estop_topic_reaches_state_and_wakes(spin, pool, conn, seeded):
    """/safety/estop 값이 메모리에 들어가고, 정지면 깨워서 1초를 기다리지 않고 DB에 기록한다."""
    st = EStopState()
    bridge = BridgeNode(pool, estop_state=st, parameter_overrides=_mode("TEST"))
    wakes = []
    real_wake = bridge.wake_run_mode
    bridge.wake_run_mode = lambda: (wakes.append(1), real_wake())
    contract = load_default_contract()
    peer = rclpy.create_node("bridge_test_estop_peer")
    spin(bridge, peer)
    pub = peer.create_publisher(EStop, contract.name("estop"), to_ros_qos(contract.qos("estop")))
    pub.publish(EStop(active=True, source="ADMIN", stamp=Time(sec=500, nanosec=0)))
    assert _wait(lambda: st.active() is True)
    assert st.get().stamp == (500, 0) and st.get().source == "ADMIN"
    assert _wait(lambda: wakes)                         # 정지는 DB 기록을 깨움
    assert _wait(lambda: conn.execute(
        "select count(*) from admin_action where action='ESTOP'").fetchone()[0] == 1)
    n = len(wakes)
    pub.publish(EStop(active=False, source="ADMIN", stamp=Time(sec=501, nanosec=0)))
    assert _wait(lambda: st.active() is False)
    time.sleep(0.5)                                     # 깨우기가 뒤늦게 늘지 않는지 더 돌려 봄
    assert len(wakes) == n                              # 해제는 깨우지 않음


def test_estop_url_parameter(ros, pool):
    nodes = []
    try:
        b = BridgeNode(pool, parameter_overrides=[*_mode("TEST"), Parameter("estop_url", value="http://h:8100/estop")])
        nodes.append(b)
        assert b.estop_url == "http://h:8100/estop"
        b2 = BridgeNode(pool, parameter_overrides=_mode("TEST"))
        nodes.append(b2)
        assert b2.estop_url == ""
    finally:
        for n in nodes:
            n.destroy_node()
