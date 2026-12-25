"""관리 명령 보내기 노드 (설계 4.2 ②~⑦, 4.3): 같은 request_id · 2초 · 5번 · 창 · 재시작 때 이어 보내기."""
import threading
import time
import uuid

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from fleet_interfaces.srv import ConfirmClear, EStopRelease, ForceInput, Reinstate, RobotCommand, TripCommand  # noqa: E402
from rclpy.callback_groups import ReentrantCallbackGroup  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.parameter import Parameter  # noqa: E402
from service_bridge.core import intake  # noqa: E402
from service_bridge.core.admin_commands import (AdminCommandIn, place_command,  # noqa: E402
                                                read_command)
from service_bridge.core.commands import apply_command  # noqa: E402
from service_bridge.core.estop import EStopState, EStopView  # noqa: E402
from service_bridge.core.types import CommandIn, OrderLine, OrderRequest  # noqa: E402
from service_bridge.ros import command_sender  # noqa: E402
from service_bridge.ros.bridge_node import BridgeNode  # noqa: E402
from conftest import comm_lines  # noqa: E402

DOMAIN = 57


@pytest.fixture
def ros():
    rclpy.init(domain_id=DOMAIN)
    try:
        yield
    finally:
        rclpy.shutdown()


@pytest.fixture
def spin(ros):
    ex = MultiThreadedExecutor(num_threads=8)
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


class FakeFleet:
    """가짜 fleet: /fleet/force_partial · /fleet/resume_fill · /fleet/force_ship · /fleet/requeue_trip(TripCommand)
    · /fleet/fault_resolved · /fleet/rl_basket_ready · /fleet/charge_end(RobotCommand) · /fleet/reinstate(Reinstate)
    · /fleet/force_input(ForceInput) 서버.

    answer: 받은 순번(0부터) -> (accepted, reason, detail). serve=False면 서버 없음.
    received: (서비스 짧은 이름, request_id, 대상). requests: 받은 요청 그대로(받은 순)."""

    def __init__(self, answer=lambda i, req: (True, "", ""), delay=0.0, serve=True):
        self.node = rclpy.create_node(f"fake_fleet_{uuid.uuid4().hex[:8]}")
        self.received = []
        self.requests = []
        self._answer = answer
        self._delay = delay
        self._lock = threading.Lock()
        if serve:
            group = ReentrantCallbackGroup()
            self.node.create_service(TripCommand, "/fleet/force_partial",
                                     lambda q, r: self._on("force_partial", q.request_id,
                                                           q.trip_id, q, r),
                                     callback_group=group)
            self.node.create_service(TripCommand, "/fleet/resume_fill",
                                     lambda q, r: self._on("resume_fill", q.request_id,
                                                           q.trip_id, q, r),
                                     callback_group=group)
            for name in ("force_ship", "requeue_trip"):
                self.node.create_service(TripCommand, f"/fleet/{name}",
                                         lambda q, r, n=name: self._on(n, q.request_id,
                                                                       q.trip_id, q, r),
                                         callback_group=group)
            self.node.create_service(Reinstate, "/fleet/reinstate",
                                     lambda q, r: self._on("reinstate", q.request_id,
                                                           q.robot_id, q, r),
                                     callback_group=group)
            self.node.create_service(ConfirmClear, "/fleet/confirm_clear",
                                     lambda q, r: self._on("confirm_clear", q.request_id,
                                                           q.robot_id, q, r),
                                     callback_group=group)
            self.node.create_service(RobotCommand, "/fleet/fault_resolved",
                                     lambda q, r: self._on("fault_resolved", q.request_id,
                                                           q.robot_id, q, r),
                                     callback_group=group)
            # [RL 바구니 준비](RL 계획 2): 대상은 arm_ship
            self.node.create_service(RobotCommand, "/fleet/rl_basket_ready",
                                     lambda q, r: self._on("rl_basket_ready", q.request_id,
                                                           q.robot_id, q, r),
                                     callback_group=group)
            # [복구](TT-124 설계 5-6 K-2): 작업대 팔
            self.node.create_service(RobotCommand, "/fleet/resume_arm",
                                     lambda q, r: self._on("resume_arm", q.request_id,
                                                           q.robot_id, q, r),
                                     callback_group=group)
            # 시험 명령(TM-13): 강제 입력 · 충전 끝내기
            self.node.create_service(ForceInput, "/fleet/force_input",
                                     lambda q, r: self._on("force_input", q.request_id,
                                                           q.robot_id, q, r),
                                     callback_group=group)
            # 비상정지 해제(ES-04): 실제 서버는 estop 노드(/safety/release)
            self.node.create_service(EStopRelease, "/safety/release",
                                     lambda q, r: self._on("estop_release", q.request_id,
                                                           (q.stamp.sec, q.stamp.nanosec), q, r),
                                     callback_group=group)
            self.node.create_service(RobotCommand, "/fleet/charge_end",
                                     lambda q, r: self._on("charge_end", q.request_id,
                                                           q.robot_id, q, r),
                                     callback_group=group)

    def _on(self, name, request_id, target, req, res):
        with self._lock:
            i = len(self.received)
            self.received.append((name, request_id, target))
            self.requests.append(req)
        time.sleep(self._delay(i) if callable(self._delay) else self._delay)
        res.accepted, res.reason, res.detail = self._answer(i, req)
        res.request_id = request_id
        return res


def _until(cond, sec):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def _read_ok(bridge):
    sender = bridge._command_sender
    return sender is not None and sender._read_ok


def _bridge(pool, **kw):
    return BridgeNode(pool, parameter_overrides=[Parameter("mode", value="TEST")], **kw)


def _trip(conn, seeded, robot="pode2"):
    ok = intake.place_order(
        conn, OrderRequest(seeded["account_id"], (OrderLine(seeded["products"]["mentos"], 1),)),
        str(uuid.uuid4()))
    conn.execute("UPDATE trip SET status='HELD', robot_id=%s WHERE trip_id=%s",
                 (robot, ok.trip_ids[0]))
    return ok.trip_ids[0]


def _place(conn, seeded, command="force_partial", target=None, mark_missing=None, basket="",
           force=None, zone_ids=None):
    key = str(uuid.uuid4())
    if target is None:
        target = _trip(conn, seeded)
    v = place_command(conn, AdminCommandIn(command, key, seeded["accounts"]["admin"], target,
                                           mark_missing=mark_missing or {}, basket=basket,
                                           force=force, zone_ids=zone_ids))
    assert not hasattr(v, "code"), v
    return key, target


def _state(conn, key):
    return conn.execute(
        "select result, final_result, result_detail from admin_action where request_id = %s",
        (key,)).fetchone()


def _final(conn, key):
    return conn.execute("select final_result from admin_action where request_id = %s",
                        (key,)).fetchone()[0]


def _alerts(conn):
    return conn.execute(
        "select count(*) from alert where code = 'COMMAND_UNCONFIRMED'").fetchone()[0]


def test_accepted_reply_is_recorded(spin, pool, conn, seeded, comm_dir):
    key, trip = _place(conn, seeded)
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[:2] == ("ACCEPTED", None), 8)
    assert fleet.received == [("force_partial", key, trip)]
    bridge.destroy_node()
    lines = [x for x in comm_lines(comm_dir) if x["ref"] == key]
    assert len(lines) == 1
    assert (lines[0]["result"], lines[0]["target"], lines[0]["attempt"]) == ("OK", "", 1)  # 주문 대상 명령은 target을 비움


def test_resume_fill_carries_mark_missing(spin, pool, conn, seeded):
    """[보충 불가]: 접수한 mark_missing(kind → 수)을 TripCommand.mark_missing에 실어 보낸다 (C-03 설계 4-3)."""
    key, trip = _place(conn, seeded, command="resume_fill", mark_missing={"mentos": 2})
    plain, _ = _place(conn, seeded, command="resume_fill", target=trip)
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: len(fleet.requests) == 2, 8)
    got = {q.request_id: (q.trip_id, [(i.kind, i.count) for i in q.mark_missing])
           for q in fleet.requests}
    assert got == {key: (trip, [("mentos", 2)]), plain: (trip, [])}
    assert _until(lambda: _state(conn, key)[0] == "ACCEPTED", 5)

def test_robot_target_command_logs_target(spin, pool, conn, seeded, comm_dir):
    key, _ = _place(conn, seeded, command="fault_resolved", target="arm_left")
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[:2] == ("ACCEPTED", None), 8)
    bridge.destroy_node()
    lines = [x for x in comm_lines(comm_dir) if x["ref"] == key]
    assert [(x["result"], x["target"]) for x in lines] == [("OK", "arm_left")]


def test_rejected_reply_writes_final(spin, pool, conn, seeded):
    key, _ = _place(conn, seeded)
    fleet = FakeFleet(answer=lambda i, req: (False, "NOT_IMPLEMENTED", "주문 쪽 미구현"))
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _final(conn, key) == "REJECTED", 8)
    assert _state(conn, key)[2] == "NOT_IMPLEMENTED"
    assert conn.execute("select count(*) from ws_event where type = 'command_result'"
                        ).fetchone()[0] == 1
    time.sleep(1.2)  # 더 보내지 않는지 짧게 확인 (재시도 간격 약 1 s)
    assert len(fleet.received) == 1


def test_wake_sends_without_waiting_timer(spin, pool, conn, seeded, monkeypatch):
    monkeypatch.setattr(command_sender, "TICK_SEC", 30.0)  # 타이머가 대신 보낼 수 없게 한다
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: fleet.node.count_clients("/fleet/force_partial") == 1, 5)
    time.sleep(1.2)  # 1 s 타이머가 한 번 지나가게
    key, trip = _place(conn, seeded)
    bridge.wake_commands()
    # 타이머는 30 s라 깨움이 없으면 보내지 못한다. 보냈다면 깨움 덕이다
    t0 = time.monotonic()
    assert _until(lambda: fleet.received == [("force_partial", key, trip)], 5)
    assert time.monotonic() - t0 < 3.0


def test_silent_fleet_gets_five_tries_then_unconfirmed(spin, pool, conn, seeded, comm_dir):
    key, trip = _place(conn, seeded)
    fleet = FakeFleet(delay=3.0)
    bridge = _bridge(pool)  # 기본 창 15 s: IR-40의 5번이 이 안에 들어야 한다
    spin(fleet.node, bridge)
    assert _until(lambda: _final(conn, key) == "UNCONFIRMED", 25)
    assert fleet.received == [("force_partial", key, trip)] * 5
    assert _alerts(conn) == 1
    time.sleep(1.5)
    assert len(fleet.received) == 5
    bridge.destroy_node()
    lines = [x for x in comm_lines(comm_dir) if x["ref"] == key and x["result"] == "TIMEOUT"]
    assert sorted(x["attempt"] for x in lines) == [1, 2, 3, 4, 5]


def test_no_service_is_not_counted_then_rejected(spin, pool, conn, seeded):
    fleet = FakeFleet(serve=False)
    bridge = _bridge(pool, command_window_s=2.0)
    spin(fleet.node, bridge)
    assert _until(lambda: _read_ok(bridge), 8)  # 첫 읽기가 끝난 뒤
    key, _ = _place(conn, seeded)
    bridge.wake_commands()
    assert _until(lambda: _final(conn, key) == "REJECTED", 8)
    assert conn.execute("select data->>'detail' from ws_event where type = 'command_result'"
                        ).fetchone()[0] == "fleet 서비스 없음, 보내지 않음"
    assert _alerts(conn) == 0


def test_inherited_row_without_service_is_unconfirmed_not_rejected(spin, pool, conn, seeded):
    key, _ = _place(conn, seeded)
    fleet = FakeFleet(serve=False)
    bridge = _bridge(pool, command_window_s=2.0)
    spin(fleet.node, bridge)
    assert _until(lambda: _final(conn, key) == "UNCONFIRMED", 8)
    assert _alerts(conn) == 1
    why = conn.execute("select detail->>'why' from alert where code = 'COMMAND_UNCONFIRMED'"
                       ).fetchone()[0]
    assert why == "브리지 재시작"


def test_restart_sweeps_old_rows_and_continues_fresh_ones(spin, pool, conn, seeded):
    a, _ = _place(conn, seeded)
    conn.execute("update admin_action set created_at = now() - interval '20 seconds' "
                 "where request_id = %s", (a,))
    b, trip_b = _place(conn, seeded)
    fleet = FakeFleet()
    spin(fleet.node)
    bridge = _bridge(pool)
    spin(bridge)
    assert _until(lambda: _final(conn, a) == "UNCONFIRMED" and _state(conn, b)[0] == "ACCEPTED", 8)
    assert _alerts(conn) == 1
    assert conn.execute("select detail->>'why' from alert where code = 'COMMAND_UNCONFIRMED'"
                        ).fetchone()[0] == "브리지 재시작"
    assert [r[1] for r in fleet.received] == [b]


def test_fault_resolved_goes_to_its_own_service(spin, pool, conn, seeded):
    key, _ = _place(conn, seeded, "fault_resolved", "arm_left")
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[0] == "ACCEPTED", 8)
    assert fleet.received == [("fault_resolved", key, "arm_left")]


def test_rl_basket_ready_goes_to_its_own_service(spin, pool, conn, seeded):
    key, _ = _place(conn, seeded, "rl_basket_ready", "arm_ship")
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[0] == "ACCEPTED", 8)
    assert fleet.received == [("rl_basket_ready", key, "arm_ship")]


def test_resume_arm_goes_to_its_own_service(spin, pool, conn, seeded):
    # 접수 조건(담기가 [복구]를 기다림)을 채운 뒤 넣음: 담는 중 운반 건 + 그 담기 시작 뒤에 열린 기다림 알림
    trip = _trip(conn, seeded)
    conn.execute("UPDATE trip SET status='FILLING', robot_id='pode3' WHERE trip_id=%s", (trip,))
    conn.execute("INSERT INTO alert (level, code, event_id, source, robot_id, message) "
                 "VALUES ('WARN', 'ARM_RESTARTED', 'E-R', 'fleet', 'arm_left', 'm')")
    key, _ = _place(conn, seeded, "resume_arm", "arm_left")
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[0] == "ACCEPTED", 8)
    assert fleet.received == [("resume_arm", key, "arm_left")]


def test_reinstate_carries_the_basket(spin, pool, conn, seeded):
    key, _ = _place(conn, seeded, "reinstate", "pode1", basket="EMPTY")
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[0] == "ACCEPTED", 8)
    assert fleet.received[0][0] == "reinstate"
    assert fleet.requests[0].basket == "EMPTY"
    assert fleet.requests[0].robot_id == "pode1"


def test_confirm_clear_carries_the_zones(spin, pool, conn, seeded):
    key, _ = _place(conn, seeded, "confirm_clear", "pode2", zone_ids=("HALL",))
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[0] == "ACCEPTED", 8)
    assert fleet.received[0][0] == "confirm_clear"
    assert list(fleet.requests[0].zone_ids) == ["HALL"]
    assert fleet.requests[0].robot_id == "pode2"


def test_force_input_sent_with_same_values(spin, pool, conn, seeded):
    """시험 강제 입력(TM-13): 접수 값 → admin_action → 보내기 항목 → ForceInput 요청이 같은 값,
    ReportCommand 뒤 GET(read_command)이 그 결과. 충전 끝내기는 RobotCommand로 /fleet/charge_end."""
    force = {"kind": "STATE", "key": "ERROR", "value": "시험 사유"}
    key, _ = _place(conn, seeded, "force_input", "pode2", force=force)
    charge, _ = _place(conn, seeded, "charge_end", "pode3")
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[0] == "ACCEPTED"
                  and _state(conn, charge)[0] == "ACCEPTED", 8)
    assert sorted(fleet.received) == sorted([("force_input", key, "pode2"),
                                             ("charge_end", charge, "pode3")])
    req = next(q for q in fleet.requests if q.request_id == key)
    assert isinstance(req, ForceInput.Request)
    assert {"kind": req.kind, "key": req.key, "value": req.value} == force
    out = apply_command(pool, CommandIn(key, "force_input", "pode2", "REJECTED", "ROBOT_REJECTED",
                                        "NOT_TEST_MODE"), time.monotonic() + 2.5)
    assert out.accepted
    got = read_command(conn, key)
    assert (got.command, got.target, got.result, got.final_result, got.reason) == \
        ("force_input", "pode2", "ACCEPTED", "REJECTED", "ROBOT_REJECTED")


def test_requeue_trip_goes_to_its_own_service(spin, pool, conn, seeded):
    key, trip = _place(conn, seeded, "requeue_trip")
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[0] == "ACCEPTED", 8)
    assert fleet.received[0][0] == "requeue_trip"


def test_report_command_first_stops_resending(spin, pool, conn, seeded):
    key, trip = _place(conn, seeded)
    fleet = FakeFleet(delay=3.0)
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: len(fleet.received) == 1, 8)
    out = apply_command(pool, CommandIn(key, "force_partial", trip, "ACCEPTED", "", ""),
                        time.monotonic() + 2.5)
    assert out.accepted
    time.sleep(3.5)  # 재시도 간격이 두 번 지날 만큼
    assert len(fleet.received) == 1
    assert _final(conn, key) == "ACCEPTED"


def test_reply_is_kept_when_recording_fails_once(spin, pool, conn, seeded, monkeypatch):
    """응답을 DB에 못 쓰면 버리지 않고 다음 확인에서 다시 쓴다(거짓 결과 모름으로 덮지 않음)."""
    real = command_sender.record_reply
    calls = []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("pool timeout")
        return real(*a, **kw)

    monkeypatch.setattr(command_sender, "record_reply", flaky)
    key, trip = _place(conn, seeded)
    fleet = FakeFleet()
    bridge = _bridge(pool)
    spin(fleet.node, bridge)
    assert _until(lambda: _state(conn, key)[:2] == ("ACCEPTED", None), 10)
    assert len(calls) >= 2
    assert fleet.received == [("force_partial", key, trip)]  # 다시 보내지 않고 쥔 응답을 썼다
    assert _alerts(conn) == 0


def test_row_capped_by_in_flight_is_not_labelled_no_service(spin, pool, conn, seeded):
    fleet = FakeFleet(delay=8.0)
    bridge = _bridge(pool, command_window_s=1.5)
    spin(fleet.node, bridge)
    assert _until(lambda: _read_ok(bridge), 8)
    keys = [_place(conn, seeded)[0] for _ in range(command_sender.MAX_IN_FLIGHT + 1)]
    bridge.wake_commands()
    assert _until(lambda: _final(conn, keys[-1]) == "REJECTED", 10)
    detail = conn.execute("select data->>'detail' from ws_event where type = 'command_result' "
                          "and data->>'request_id' = %s", (keys[-1],)).fetchone()[0]
    assert detail == "기다리는 명령이 많아 창 안에 보내지 못함"
    assert len(fleet.received) == command_sender.MAX_IN_FLIGHT


# ---- DB 쥐개: 줄을 읽은 DB에 답 쓰기 (TM-04, 설계 3-2 P7) ----
def test_row_records_reply_in_db_it_was_read_from(spin, pool, pool2, conn, conn2, seeded):
    from service_bridge.core.db import DbBundle, DbHolder
    key, trip = _place(conn, seeded)
    fleet = FakeFleet(delay=1.0)
    db = DbHolder.fixed(pool, pool, pool.conninfo)
    bridge = BridgeNode(db, parameter_overrides=[Parameter("mode", value="NORMAL")])
    spin(fleet.node, bridge)
    assert _until(lambda: fleet.received == [("force_partial", key, trip)], 8)
    db.swap("TEST", DbBundle(pool2.conninfo, pool2, pool2))  # 답은 1초 뒤
    assert _until(lambda: _state(conn, key)[:2] == ("ACCEPTED", None), 5)
    assert conn2.execute("select count(*) from admin_action").fetchone()[0] == 0
    time.sleep(1.2)
    assert fleet.received == [("force_partial", key, trip)]


def test_unwritten_reply_of_old_bundle_kept_after_swap(spin, pool, pool2, conn, conn2, seeded,
                                                        monkeypatch):
    """전환(swap) 뒤 새 DB 목록에 없는 옛 묶음 줄이라도, 받았지만 아직 못 쓴 답은 지우지 않고
    옛 묶음에 쓸 때까지 쥔다(Task 3 검토 M1)."""
    from service_bridge.core.db import DbBundle, DbHolder
    real = command_sender.record_reply
    calls = []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("pool timeout")
        return real(*a, **kw)

    monkeypatch.setattr(command_sender, "record_reply", flaky)
    key, trip = _place(conn, seeded)
    fleet = FakeFleet(delay=1.0)
    db = DbHolder.fixed(pool, pool, pool.conninfo)
    bridge = BridgeNode(db, parameter_overrides=[Parameter("mode", value="NORMAL")])
    spin(fleet.node, bridge)
    assert _until(lambda: fleet.received == [("force_partial", key, trip)], 8)
    db.swap("TEST", DbBundle(pool2.conninfo, pool2, pool2))  # 답은 1초 뒤, 첫 쓰기는 실패
    assert _until(lambda: _state(conn, key)[:2] == ("ACCEPTED", None), 6)
    assert len(calls) >= 2
    assert conn2.execute("select count(*) from admin_action").fetchone()[0] == 0
    assert fleet.received == [("force_partial", key, trip)]


def test_old_bundle_reply_written_through_switcher_drain(spin, pool2, conn, conn2, seeded, test_db,
                                                        monkeypatch):
    """M1을 전환기의 옛 묶음 닫기(_close_later) 길로: 바꾼 뒤 옛 묶음은 바로 닫히지 않아, 답을 기다리던 줄의
    답(첫 쓰기 실패 뒤 다시 씀 포함)이 출발 DB에 쓰이고, 그 뒤에야 옛 풀이 닫힌다(Task 6 검토 Important 1)."""
    from conftest import _dsn
    from service_bridge.core.db import DbBundle, DbHolder, make_pool
    from service_bridge.core.mode_switch import OLD_BUNDLE_DRAIN_SEC, ModeSwitcher, SwitchPorts
    real = command_sender.record_reply
    calls = []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("pool timeout")
        return real(*a, **kw)

    monkeypatch.setattr(command_sender, "record_reply", flaky)
    key, trip = _place(conn, seeded)
    fleet = FakeFleet(delay=1.0)
    dsn = _dsn(test_db)
    old_pool = make_pool(dsn)                # 닫혀도 되는 출발 풀(고정물 풀이 아님)
    db = DbHolder.fixed(old_pool, old_pool, dsn)
    bridge = BridgeNode(db, parameter_overrides=[Parameter("mode", value="NORMAL")])
    sw = ModeSwitcher(db, SwitchPorts())
    try:
        spin(fleet.node, bridge)
        assert _until(lambda: fleet.received == [("force_partial", key, trip)], 8)
        old = db.swap("TEST", DbBundle(pool2.conninfo, pool2, pool2))  # 답은 1초 뒤, 첫 쓰기는 실패
        sw._close_later(old)
        assert _until(lambda: _state(conn, key)[:2] == ("ACCEPTED", None), OLD_BUNDLE_DRAIN_SEC)
        assert len(calls) >= 2 and not old_pool.closed
        assert conn2.execute("select count(*) from admin_action").fetchone()[0] == 0
        assert _until(lambda: old_pool.closed, OLD_BUNDLE_DRAIN_SEC + 3)
        assert fleet.received == [("force_partial", key, trip)]
    finally:
        old_pool.close(1.0)


def _place_release(conn, seeded, view):
    key = str(uuid.uuid4())
    v = place_command(conn, AdminCommandIn("estop_release", key, seeded["accounts"]["admin"], ""),
                      estop=lambda: view)
    assert not hasattr(v, "code"), v
    return key


def test_release_resend_uses_stored_stamp(spin, pool, conn, seeded):
    st = EStopState()
    st.put(EStopView(True, "ADMIN", (700, 1)))
    key = _place_release(conn, seeded, st.get())
    st.put(EStopView(True, "ADMIN", (800, 2)))                    # 그사이 새 정지(메모리 값이 바뀜)
    fleet = FakeFleet(delay=lambda i: command_sender.REPLY_TIMEOUT_SEC + 1.0 if i == 0 else 0.0)  # 첫 요청만 늦게 답함
    bridge = _bridge(pool, estop_state=st)
    spin(fleet.node, bridge)
    assert _until(lambda: _final(conn, key) == "ACCEPTED", 10)
    assert len(fleet.received) >= 2
    assert {r[2] for r in fleet.received} == {(700, 1)} and {r[1] for r in fleet.received} == {key}


def test_release_unanswered_five_times_is_unconfirmed(spin, pool, conn, seeded):
    key = _place_release(conn, seeded, EStopView(True, "ADMIN", (710, 3)))
    fleet = FakeFleet(delay=3.0)                                  # 받지만 한도(2 s) 안에 답하지 않음
    bridge = _bridge(pool)                                        # 기본 창 15 s
    spin(fleet.node, bridge)
    assert _until(lambda: _final(conn, key) == "UNCONFIRMED", 25)
    assert fleet.received == [("estop_release", key, (710, 3))] * 5
    assert _alerts(conn) == 1
    time.sleep(1.5)
    assert len(fleet.received) == 5                               # 여섯 번째 보냄 없음
