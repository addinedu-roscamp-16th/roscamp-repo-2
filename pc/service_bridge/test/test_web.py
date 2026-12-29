"""웹: 주문 접수 API · 스냅샷 · WS · LISTEN 시험 (설계 5 · 7)."""
import asyncio
import json
import logging
import re
import threading
import time
import uuid
import warnings

import anyio
import psycopg
import psycopg_pool
import pytest

# ---- starlette TestClient가 httpx를 쓸 때 내는 사용 중단 경고는 시험 출력에서 뺀다 ----
warnings.filterwarnings("ignore", message=".*httpx.*starlette.testclient.*")

from fastapi.testclient import TestClient  # noqa: E402

from conftest import revived_hold  # noqa: E402
from service_bridge.core.db import DbBundle, DbHolder  # noqa: E402
from service_bridge.core.estop import EStopState, EStopView  # noqa: E402
from service_bridge.core.events import Outgoing  # noqa: E402
from service_bridge.core.reports import apply_report  # noqa: E402
from service_bridge.core.types import ReportIn  # noqa: E402
from service_bridge.core.run_mode import RunModeView  # noqa: E402
from service_bridge.core.snapshot import SERVICE_PAUSED_NOTICE, customer_notice  # noqa: E402
from service_bridge.tools.seed import seed  # noqa: E402
from service_bridge.web.app import create_app  # noqa: E402
from service_bridge.web.hub import Hub  # noqa: E402

WAIT = 3.0  # 메시지 하나를 기다리는 최대 시간(초)


class Wake:
    """wake_dispatch 가짜: 부른 횟수를 센다."""

    def __init__(self):
        self.count = 0

    def __call__(self):
        self.count += 1


ESTOP_OFF = EStopView(False, "ADMIN", (1, 0))
ESTOP_OFF_BODY = {"active": False, "source": "ADMIN", "stamp": {"sec": 1, "nanosec": 0}}


def _make_client(pool, mode, with_run=True, holder=None, estop=None):
    """holder가 없으면 pool 하나를 그 모드로 쥔 쥐개(브리지 풀 · 웹 풀 같음).
    estop이 없으면 정지 없음(해제 값)을 넣은 칸(기존 시험이 그대로 통과). 값 모름은 EStopState()를 넘긴다."""
    if estop is None:
        estop = EStopState()
        estop.put(ESTOP_OFF)
    wake = Wake()
    wake_cmd = Wake()
    wake_run = Wake()
    if holder is None:
        holder = DbHolder.fixed(pool, pool, pool.conninfo, mode=mode)
    app = create_app(holder, wake, wake_commands=wake_cmd, wake_run_mode=wake_run,
                     estop=estop, estop_url="http://localhost:8100/estop")
    # 시험 틀은 RUN (브리지가 DB에서 RUN을 읽고 central이 받은 것으로 둔다, 설계 G5)
    if with_run:
        app.state.run_mode.put(RunModeView("RUN", True))
    with TestClient(app) as c:
        c.holder = holder
        c.wake = wake
        c.wake_cmd = wake_cmd
        c.wake_run = wake_run
        c.estop = estop
        _wait_listener(app)
        yield c


def _wait_listener(app, old_pid=None):
    """LISTEN 연결이 붙을 때까지(다시 붙는 경우는 pid가 바뀔 때까지) 기다린다."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        pid = app.state.listener_pid
        if pid is not None and pid != old_pid:
            return pid
        time.sleep(0.02)
    raise AssertionError("LISTEN 연결이 붙지 않음")


@pytest.fixture
def client(pool):
    yield from _make_client(pool, "NORMAL")


@pytest.fixture
def client_test_mode(pool):
    yield from _make_client(pool, "TEST")


@pytest.fixture
def client2(pool, pool2):
    """두 DB 쥐개(첫 DB pool = NORMAL로 시작, 둘째 DB pool2 = TEST)를 쥔 클라이언트 (TM-04).
    c.holder로 바꾸고, c.bundle2가 둘째 묶음이다."""
    holder = DbHolder.fixed(pool, pool, pool.conninfo, mode="NORMAL",
                            dsns={"NORMAL": pool.conninfo, "TEST": pool2.conninfo})
    for c in _make_client(pool, "NORMAL", holder=holder):
        c.bundle2 = DbBundle(pool2.conninfo, pool2, pool2)
        yield c


@pytest.fixture
def seeded2(conn2, seeded):
    """둘째 DB에도 같은 seed. 같은 틀에서 복사했으므로 번호가 첫 DB와 같다."""
    out = seed(conn2)
    assert out == seeded
    return out


@pytest.fixture
def client_no_run(pool):
    """브리지가 작업 모드를 아직 못 읽은 앱 (상자는 처음 값 PAUSE)."""
    yield from _make_client(pool, "NORMAL", with_run=False)


# ---- WS 받기 (시간 한도 있음) ----
async def _recv(rx, timeout):
    with anyio.fail_after(timeout):
        return await rx.receive()


def recv_raw(ws, timeout=WAIT):
    return ws.portal.call(_recv, ws._send_rx, timeout)


def recv(ws, timeout=WAIT):
    msg = recv_raw(ws, timeout)
    assert msg["type"] == "websocket.send", msg
    return json.loads(msg["text"])


def recv_until(ws, type_, timeout=WAIT):
    """type_ 메시지가 올 때까지 받는다. 그 사이 받은 다른 메시지는 버린다."""
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise AssertionError(f"{type_} 메시지가 오지 않음")
        m = recv(ws, left)
        if m["type"] == type_:
            return m


def drain(ws, window):
    """window초 동안 오는 메시지를 모두 받는다."""
    got = []
    deadline = time.monotonic() + window
    while (left := deadline - time.monotonic()) > 0:
        try:
            got.append(recv(ws, left))
        except TimeoutError:
            break
    return got


def _body(seeded, account="tester", items=(("mentos", 1),)):
    return {"account_id": seeded["accounts"][account],
            "items": [{"product_id": seeded["products"][k], "qty": q} for k, q in items]}


def _post(client, body, key=None):
    return client.post("/api/orders", json=body,
                       headers={"Idempotency-Key": key or str(uuid.uuid4())})


# ---- POST /api/orders ----
def test_post_order_202(client, seeded):
    r = _post(client, _body(seeded, items=(("mentos", 3), ("choco_bar", 3))))
    assert r.status_code == 202
    body = r.json()
    assert body["status"] == "RECEIVED"
    assert body["order_id"].startswith("O-")
    assert body["trip_ids"] == [f"{body['order_id']}-1", f"{body['order_id']}-2"]
    assert client.wake.count == 1


def test_post_order_replay_same_answer(client, seeded):
    key = str(uuid.uuid4())
    first = _post(client, _body(seeded), key)
    again = _post(client, _body(seeded), key)
    assert again.status_code == 202
    assert again.json() == first.json()
    assert client.wake.count == 1  # 다시 온 요청은 아무것도 쓰지 않으므로 깨우지 않음


def test_post_order_needs_key(client, seeded):
    r = client.post("/api/orders", json=_body(seeded))
    assert r.status_code == 400
    assert r.json()["code"] == "BAD_REQUEST"
    assert client.wake.count == 0


def test_post_order_bad_shape(client, seeded):
    for body in ({"account_id": 1}, {"account_id": "x", "items": []},
                 _body(seeded, items=(("mentos", 0),)), _body(seeded, items=())):
        r = _post(client, body)
        assert r.status_code == 400, body
        assert set(r.json()) == {"code", "message", "detail"}
        assert r.json()["code"] == "BAD_REQUEST"


def test_post_order_maps_errors(client, conn, seeded):
    key = str(uuid.uuid4())
    assert _post(client, _body(seeded), key).status_code == 202
    r = _post(client, _body(seeded, items=(("choco_bar", 1),)), key)
    assert (r.status_code, r.json()["code"]) == (409, "IDEMPOTENCY_CONFLICT")

    r = _post(client, {"account_id": 999999, "items": [{"product_id": 1, "qty": 1}]})
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_ACCOUNT")

    r = _post(client, {"account_id": seeded["accounts"]["tester"],
                       "items": [{"product_id": 999999, "qty": 1}]})
    assert (r.status_code, r.json()["code"]) == (422, "UNKNOWN_PRODUCT")

    r = _post(client, _body(seeded, items=(("mentos", 5), ("choco_bar", 4))))
    assert (r.status_code, r.json()["code"]) == (422, "OVER_MAX_ITEMS")

    conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                 "VALUES (%s, 'OUTBOUND', -16, 'DAMAGED')", (seeded["products"]["mygummy"],))
    r = _post(client, _body(seeded, items=(("mygummy", 5),)))
    assert (r.status_code, r.json()["code"]) == (422, "OUT_OF_STOCK")
    assert r.json()["detail"]["items"][0]["stock_qty"] == 4
    assert client.wake.count == 1


def test_test_mode_rejects(client_test_mode, seeded):
    r = _post(client_test_mode, _body(seeded))
    assert r.status_code == 503
    assert r.json()["code"] == "MAINTENANCE"
    assert client_test_mode.wake.count == 0


def test_busy_is_503(client, conn, seeded):
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(7001)")
        r = _post(client, _body(seeded))
    assert r.status_code == 503
    assert r.json()["code"] == "BUSY"
    assert r.headers["Retry-After"] == "1"
    assert client.wake.count == 0


# ---- GET /api/snapshot ----
def test_snapshot_rest(client, seeded):
    oid = _post(client, _body(seeded)).json()["order_id"]
    r = client.get("/api/snapshot", params={"view": "customer",
                                            "account_id": seeded["accounts"]["tester"]})
    assert r.status_code == 200
    o, = r.json()["orders"]
    assert (o["order_id"], o["status_text"]) == (oid, "접수됨")
    assert o["items"] and o["created_at"]
    assert r.json()["limits"] == {"max_order_items": 8}
    assert r.json()["notice"] is None
    r = client.get("/api/snapshot", params={"view": "admin"})
    assert r.status_code == 200
    # 브리지가 /central/state를 아직 못 받음 = LOST (central 재시작 설계 6.4)
    assert r.json()["work_state"] == {"system_mode": "NORMAL", "central": "LOST",
                                      "run_mode": "RUN", "run_mode_applied": True, "close": None,
                                      "switch": None, "estop": ESTOP_OFF_BODY}
    assert [o["order_id"] for o in r.json()["orders"]] == [oid]


def test_admin_snapshot_role(client, conn, seeded):
    # 관리자 스냅샷의 역할 읽기(7회차 C-15 3-4): 계정이 있으면 role, 없으면 role None, 모르는 번호 404
    dev = _dev(conn)
    for account, role in ((seeded["accounts"]["admin"], "ADMIN"), (dev, "DEV"),
                          (seeded["accounts"]["tester"], "USER")):
        r = client.get("/api/snapshot", params={"view": "admin", "account_id": account})
        assert r.status_code == 200 and r.json()["role"] == role
        assert r.json()["work_state"]["system_mode"] == "NORMAL"
    r = client.get("/api/snapshot", params={"view": "admin", "account_id": 999999})
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_ACCOUNT")
    r = client.get("/api/snapshot", params={"view": "admin"})
    assert r.status_code == 200 and r.json()["role"] is None


def test_snapshot_rest_unknown_account(client, seeded):
    r = client.get("/api/snapshot", params={"view": "customer", "account_id": 999999})
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_ACCOUNT")
    r = client.get("/api/snapshot", params={"view": "customer"})
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_ACCOUNT")
    r = client.get("/api/snapshot", params={"view": "nope"})
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")


# ---- WS ----
def test_ws_first_message_is_snapshot(client, seeded):
    with client.websocket_connect("/ws/admin") as ws:
        m = recv(ws)
        assert m["type"] == "snapshot" and "seq" not in m and m["ts"]
        assert set(m["data"]) == {"orders", "trips", "robots", "work_state", "stock", "alerts",
                                  "close_counts", "estop_url"}
    acc = seeded["accounts"]["tester"]
    with client.websocket_connect(f"/ws/customer?account_id={acc}") as ws:
        m = recv(ws)
        assert m["type"] == "snapshot"
        assert set(m["data"]) == {"orders", "stock", "limits", "notice"}
        assert drain(ws, 0.2) == []  # NORMAL이면 customer_notice 없음


def test_ws_customer_unknown_account_closed(client, seeded):
    with client.websocket_connect("/ws/customer?account_id=999999") as ws:
        msg = recv_raw(ws)
        assert msg["type"] == "websocket.close" and msg["code"] == 4404


def test_customer_sees_only_own_orders(client, seeded):
    a1, a2 = seeded["accounts"]["tester"], seeded["accounts"]["tester2"]
    with client.websocket_connect(f"/ws/customer?account_id={a1}") as w1, \
            client.websocket_connect(f"/ws/customer?account_id={a2}") as w2:
        recv(w1), recv(w2)
        oid = _post(client, _body(seeded, "tester")).json()["order_id"]
        m = recv_until(w1, "order_changed")
        assert m["data"] == {"order_id": oid, "status_text": "접수됨"}
        assert isinstance(m["seq"], int)
        others = drain(w2, 0.5)
        assert [x["type"] for x in others] == ["stock"]


def test_admin_gets_trip_changed(client, seeded):
    with client.websocket_connect("/ws/admin") as ws:
        recv(ws)
        oid = _post(client, _body(seeded)).json()["order_id"]
        got = {m["type"]: m for m in drain(ws, 0.7)}
        trip = got["trip_changed"]["data"]
        assert (trip["trip_id"], trip["order_id"], trip["status"]) == (f"{oid}-1", oid, "RECEIVED")
        assert trip["items"] == [{"product_id": seeded["products"]["mentos"], "qty_ordered": 1,
                                  "qty_placed": 0, "qty_missing": 0}]
        assert got["order_changed"]["data"] == {"order_id": oid, "status": "RECEIVED"}
        assert got["order_changed"]["seq"] < got["trip_changed"]["seq"]


def test_customer_test_mode_notice(client_test_mode, seeded):
    acc = seeded["accounts"]["tester"]
    with client_test_mode.websocket_connect(f"/ws/customer?account_id={acc}") as ws:
        assert recv(ws)["type"] == "snapshot"
        m = recv(ws)
        assert m["type"] == "customer_notice"
        assert m["data"] == {"kind": "MAINTENANCE", "message": "점검 중"}
    with client_test_mode.websocket_connect("/ws/admin") as ws:
        m = recv(ws)
        assert m["data"]["work_state"] == {"system_mode": "TEST", "central": "LOST",
                                           "run_mode": "RUN", "run_mode_applied": True, "close": None,
                                           "switch": None, "estop": ESTOP_OFF_BODY}
        # 관리자에게는 customer_notice 없음 (첫 마감 읽기가 끝나며 work_state가 한 번 더 올 수 있음, R-02)
        assert [m["type"] for m in drain(ws, 0.2) if m["type"] != "work_state"] == []


def test_stock_sent_after_order(client, conn, seeded):
    acc = seeded["accounts"]["tester2"]
    with client.websocket_connect("/ws/admin") as wa, \
            client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wa), recv(wc)
        # 접수는 재고를 줄이지 않으므로, 보낸 값이 지금 DB 값인지 보려고 재고를 먼저 바꿔 둔다
        conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                     "VALUES (%s, 'OUTBOUND', -2, 'DAMAGED')", (seeded["products"]["mentos"],))
        _post(client, _body(seeded, items=(("mentos", 2),)))
        for ws in (wa, wc):
            m = recv_until(ws, "stock")
            assert "seq" not in m
            a = [i for i in m["data"]["items"] if i["product_id"] == seeded["products"]["mentos"]]
            # N-05: WS stock도 스냅샷과 같은 모양 {product_id, kind, name, stock_qty, available_qty}
            assert [(i["product_id"], i["kind"], i["stock_qty"], i["available_qty"]) for i in a] == [
                (seeded["products"]["mentos"], "mentos", 18, 16)]
            assert set(a[0]) == {"product_id", "kind", "name", "stock_qty", "available_qty", "handling"}


def test_stock_sent_after_trip_changed(client, conn, seeded):
    # 운반 건이 끝 상태가 되면(여기서는 취소) 가용이 돌아오므로 stock을 다시 보낸다 (C-03 설계 4-3)
    pid = seeded["products"]["mentos"]
    acc = seeded["accounts"]["tester2"]
    oid = _post(client, _body(seeded, items=(("mentos", 2),))).json()["order_id"]
    with client.websocket_connect("/ws/admin") as wa, \
            client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wa), recv(wc)
        drain(wa, 0.3), drain(wc, 0.3)  # 접수 뒤 늦게 온 것은 버린다
        conn.execute("UPDATE trip SET status = 'CANCELLED' WHERE order_id = %s", (oid,))
        for ws in (wa, wc):
            m = recv_until(ws, "stock")
            a = [i for i in m["data"]["items"] if i["product_id"] == pid]
            assert [(i["stock_qty"], i["available_qty"]) for i in a] == [(20, 20)]


def test_stock_resend_coalesced_and_skipped_when_same(client, conn, seeded):
    # 가용이 그대로인 운반 건 사건(로봇만 바뀜)은 stock을 다시 보내지 않는다.
    # 접수 하나는 stock 한 번(접수 뒤 보내기와 trip_changed 사건이 한 번으로 묶임)
    acc = seeded["accounts"]["tester2"]
    with client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wc)
        oid = _post(client, _body(seeded, items=(("mentos", 2),))).json()["order_id"]
        assert [m["type"] for m in drain(wc, 0.7)] == ["stock"]
        conn.execute("UPDATE trip SET robot_id = 'pode1' WHERE order_id = %s", (oid,))
        assert drain(wc, 0.7) == []


def test_admin_snapshot_carries_yaw_and_null(client, seeded):
    client.app.state.robots.put([{"robot_id": "pode1", "kind": "POD", "fsm_state": "IDLE", "fault": "NONE",
                                  "battery": None, "x": 0.12, "y": 0.103, "yaw": 1.57, "trip_id": ""}])
    with client.websocket_connect("/ws/admin") as wa:
        first = recv(wa)
    assert first["type"] == "snapshot"
    r = client.get("/api/snapshot?view=admin")
    assert r.status_code == 200
    for row in (first["data"]["robots"][0], r.json()["robots"][0]):   # WS · REST 둘 다
        assert row["yaw"] == 1.57 and row["battery"] is None


def test_robots_throttled(client, seeded):
    box = client.app.state.robots
    acc = seeded["accounts"]["tester"]
    with client.websocket_connect("/ws/admin") as wa, \
            client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wa), recv(wc)

        # ---- ROS 실행기 스레드처럼 다른 스레드에서 넣는다 ----
        def put_many():
            for i in range(20):
                box.put([{"robot_id": "R1", "fsm_state": "IDLE", "fault": "", "battery": 90.0,
                          "x": float(i), "y": 0.0, "trip_id": ""}])
                time.sleep(0.004)

        t = threading.Thread(target=put_many)
        t.start()
        t.join(timeout=2)
        got = [m for m in drain(wa, 0.7) if m["type"] == "robots"]
        assert 1 <= len(got) <= 2
        assert got[-1]["data"]["robots"][0]["x"] == 19.0
        assert box.latest()[0]["x"] == 19.0
        assert drain(wa, 0.3) == []  # 값이 안 바뀌면 다시 안 보냄
        assert drain(wc, 0.1) == []  # 고객은 robots를 받지 않음
    # 관리자 스냅샷에 마지막 값
    with client.websocket_connect("/ws/admin") as wa:
        assert recv(wa)["data"]["robots"][0]["x"] == 19.0


def test_central_change_sends_work_state(client, seeded):
    box = client.app.state.central
    acc = seeded["accounts"]["tester"]
    with client.websocket_connect("/ws/admin") as wa, \
            client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wa), recv(wc)
        # ROS 실행기 스레드처럼 다른 스레드에서 넣는다
        t = threading.Thread(target=box.put, args=("SYNCING",))
        t.start()
        t.join(timeout=2)
        m = recv_until(wa, "work_state")
        assert "seq" not in m
        assert m["data"] == {"system_mode": "NORMAL", "central": "SYNCING",
                             "run_mode": "RUN", "run_mode_applied": True, "close": None,
                             "switch": None, "estop": ESTOP_OFF_BODY}
        assert drain(wa, 0.4) == []  # 값이 안 바뀌면 다시 안 보냄
        assert drain(wc, 0.1) == []  # 고객 화면에는 central을 보이지 않음
    with client.websocket_connect("/ws/admin") as wa:
        assert recv(wa)["data"]["work_state"]["central"] == "SYNCING"


def test_listener_reconnect_resends_snapshot(client, conn, seeded):
    app = client.app
    acc = seeded["accounts"]["tester"]
    with client.websocket_connect("/ws/admin") as wa, \
            client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wa), recv(wc)
        old = app.state.listener_pid
        conn.execute("SELECT pg_terminate_backend(%s)", (old,))
        assert recv_until(wa, "snapshot", timeout=5)["data"]["work_state"]
        assert set(recv_until(wc, "snapshot", timeout=5)["data"]) == {
            "orders", "stock", "limits", "notice"}
        _wait_listener(app, old)
        # 다시 붙은 LISTEN으로 사건이 계속 온다
        _post(client, _body(seeded))
        assert recv_until(wa, "order_changed")["data"]["status"] == "RECEIVED"


def test_bad_event_does_not_stop_delivery(client, conn, seeded):
    with client.websocket_connect("/ws/admin") as wa:
        recv(wa)
        # data에 order_id가 없는 order_changed(route에서 KeyError) · 없는 seq 알림
        conn.execute("INSERT INTO ws_event (type, data) VALUES ('order_changed', '{}')")
        conn.execute("SELECT pg_notify('ifp_events', '{\"seq\": 99999999}')")
        conn.execute("SELECT pg_notify('ifp_events', 'not json')")
        oid = _post(client, _body(seeded)).json()["order_id"]
        assert recv_until(wa, "order_changed")["data"]["order_id"] == oid


def test_dead_client_does_not_block_others(client, seeded):
    with client.websocket_connect("/ws/admin") as alive:
        recv(alive)
        with client.websocket_connect("/ws/admin") as dead:
            recv(dead)
        oid = _post(client, _body(seeded)).json()["order_id"]
        assert recv_until(alive, "order_changed")["data"]["order_id"] == oid


# ---- Hub 단위: 느린 연결 ----
class FakeWS:
    def __init__(self, slow=False):
        self.slow = slow
        self.sent = []
        self.closed_with = None
        self._gone = asyncio.Event()

    async def send_json(self, msg):
        if self.slow:
            await asyncio.Event().wait()  # 영영 못 보냄
        self.sent.append(msg)

    async def receive(self):
        await self._gone.wait()
        return {"type": "websocket.disconnect", "code": 1000}

    async def close(self, code=1000):
        self.closed_with = code
        self._gone.set()


def test_slow_client_closed():
    async def main():
        async def nothing(_client):
            return []

        hub = Hub(nothing)
        slow_ws, fast_ws = FakeWS(slow=True), FakeWS()
        slow = hub.register(slow_ws, "admin", None)
        fast = hub.register(fast_ws, "admin", None)
        tasks = [asyncio.create_task(hub.serve(c, [])) for c in (slow, fast)]
        for i in range(150):
            await hub.deliver([Outgoing("admin", None, {"type": "x", "n": i})])
            await asyncio.sleep(0)
        await asyncio.wait_for(tasks[0], 2)
        assert slow_ws.closed_with == 1013
        assert slow not in hub.clients and fast in hub.clients
        await asyncio.sleep(0.05)
        assert [m["n"] for m in fast_ws.sent] == list(range(150))
        assert fast_ws.closed_with is None
        await fast_ws.close()
        await asyncio.wait_for(tasks[1], 2)
        assert hub.clients == set()

    asyncio.run(main())


# ---- 일시 DB 오류 (설계 7.2) ----
def test_event_read_db_error_resends_snapshot(client, seeded, monkeypatch):
    from psycopg_pool import PoolTimeout

    from service_bridge.web import app as app_mod
    real = app_mod.read_event
    failed = []

    def flaky(conn, seq):
        if not failed:
            failed.append(seq)
            raise PoolTimeout("풀 대기 초과 흉내")
        return real(conn, seq)
    monkeypatch.setattr(app_mod, "read_event", flaky)
    acc = seeded["accounts"]["tester"]
    with client.websocket_connect("/ws/admin") as wa, \
            client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wa), recv(wc)
        oid = _post(client, _body(seeded)).json()["order_id"]
        # 첫 사건(order_changed)은 읽기 실패 -> 모든 연결에 스냅샷을 다시 보내 맞춘다
        snap = recv_until(wa, "snapshot")["data"]
        assert [o["order_id"] for o in snap["orders"]] == [oid]
        assert [o["order_id"] for o in recv_until(wc, "snapshot")["data"]["orders"]] == [oid]
    assert failed


@pytest.mark.parametrize("make", [
    lambda: psycopg_pool.PoolTimeout("풀 대기 초과"),
    lambda: psycopg_pool.TooManyRequests("기다리는 요청이 너무 많음"),
    lambda: psycopg.errors.QueryCanceled("statement_timeout"),
])
def test_db_busy_is_503(client, seeded, monkeypatch, make):
    from service_bridge.web import app as app_mod

    def busy(*_a, **_k):
        raise make()
    monkeypatch.setattr(app_mod, "place_order", busy)
    r = _post(client, _body(seeded))
    assert r.status_code == 503
    assert r.json()["code"] == "BUSY"
    assert r.headers["Retry-After"] == "1"
    assert client.wake.count == 0


# ---- POST · GET /api/admin/commands (설계 4.1) ----
def _held(client, conn, seeded):
    """주문을 접수하고 그 운반 건을 HELD로 만들어 trip_id를 돌려준다."""
    trip = _post(client, _body(seeded)).json()["trip_ids"][0]
    conn.execute("UPDATE trip SET status='HELD', robot_id='pode2' WHERE trip_id=%s", (trip,))
    return trip


def _cmd(client, seeded, command="force_partial", key=None, **body):
    payload = {"account_id": seeded["accounts"]["admin"], **body}
    return client.post(f"/api/admin/commands/{command}", json=payload,
                       headers={"Idempotency-Key": key or str(uuid.uuid4())})


def _admin_actions(conn):
    return conn.execute("SELECT count(*) FROM admin_action").fetchone()[0]


def test_admin_command_202(client, conn, seeded):
    trip = _held(client, conn, seeded)
    key = str(uuid.uuid4())
    r = _cmd(client, seeded, key=key, trip_id=trip)
    assert r.status_code == 202
    assert r.json() == {"request_id": key, "command": "force_partial", "target": trip,
                        "result": "SENT", "reason": "", "final_result": None}
    assert client.wake_cmd.count == 1
    assert client.wake.count == 1  # 주문 접수 때의 한 번 그대로


def test_admin_command_order_state_is_409(client, conn, seeded):
    trip = _held(client, conn, seeded)
    revived_hold(conn, trip, "TRANSPORTING", 2)
    r = _cmd(client, seeded, trip_id=trip)  # force_partial
    assert r.status_code == 409
    assert r.json()["code"] == "ORDER_STATE"
    assert r.json()["detail"] == {"allowed": ["force_ship"]}
    assert client.wake_cmd.count == 0
    assert _admin_actions(conn) == 0


def test_admin_command_replay_same_answer_wakes_once(client, conn, seeded):
    trip = _held(client, conn, seeded)
    key = str(uuid.uuid4())
    first = _cmd(client, seeded, key=key, trip_id=trip)
    again = _cmd(client, seeded, key=key, trip_id=trip)
    assert again.status_code == 202
    assert again.json() == first.json()
    assert client.wake_cmd.count == 1
    assert _admin_actions(conn) == 1


def test_admin_manual_ship_replay_same_answer_wakes_once(client, conn, seeded):
    key = str(uuid.uuid4())
    first = _cmd(client, seeded, command="manual_ship", key=key, robot_id="pode2")
    again = _cmd(client, seeded, command="manual_ship", key=key, robot_id="pode2")
    assert first.status_code == again.status_code == 202
    assert again.json() == first.json()
    assert first.json()["target"] == "pode2"
    assert client.wake_cmd.count == 1
    assert _admin_actions(conn) == 1


def test_admin_rl_basket_ready_202(client, conn, seeded):
    r = _cmd(client, seeded, command="rl_basket_ready", robot_id="arm_ship")
    assert r.status_code == 202
    assert (r.json()["command"], r.json()["target"]) == ("rl_basket_ready", "arm_ship")
    assert client.wake_cmd.count == 1
    assert _admin_actions(conn) == 1


@pytest.mark.parametrize("case, status, code", [
    ("no_key", 400, "BAD_REQUEST"), ("not_uuid", 400, "BAD_REQUEST"),
    ("no_trip_id", 400, "BAD_REQUEST"), ("extra_field", 400, "BAD_REQUEST"),
    ("unknown_command", 404, "UNKNOWN_COMMAND"),
    ("unknown_account", 404, "UNKNOWN_ACCOUNT"), ("user_account", 403, "NOT_ADMIN"),
    ("unknown_trip", 404, "UNKNOWN_TRIP"), ("pode_for_fault_resolved", 404, "UNKNOWN_ROBOT"),
    ("pode_for_rl_basket_ready", 404, "UNKNOWN_ROBOT"),
    ("same_key_other_trip", 409, "IDEMPOTENCY_CONFLICT"),
])
def test_admin_command_errors(client, conn, seeded, case, status, code):
    trip = _held(client, conn, seeded)
    admin = seeded["accounts"]["admin"]
    command, key, body = "force_partial", str(uuid.uuid4()), {"account_id": admin,
                                                              "trip_id": trip}
    headers = {"Idempotency-Key": key}
    if case == "no_key":
        headers = {}
    elif case == "not_uuid":
        headers = {"Idempotency-Key": "abc"}
    elif case == "no_trip_id":
        body = {"account_id": admin}
    elif case == "extra_field":
        body["bogus"] = 1
    elif case == "unknown_command":
        command = "resume_held"   # 열지 않은 명령(resume_arm은 12-25 [복구]로 엶)
    elif case == "unknown_account":
        body["account_id"] = 999999
    elif case == "user_account":
        body["account_id"] = seeded["accounts"]["tester"]
    elif case == "unknown_trip":
        body["trip_id"] = "T-nope"
    elif case == "pode_for_fault_resolved":
        command, body = "fault_resolved", {"account_id": admin, "robot_id": "pode2"}
    elif case == "pode_for_rl_basket_ready":
        command, body = "rl_basket_ready", {"account_id": admin, "robot_id": "pode2"}
    elif case == "same_key_other_trip":
        assert _cmd(client, seeded, key=key, trip_id=trip).status_code == 202
        client.wake_cmd.count = 0
        before = _admin_actions(conn)
        body["trip_id"] = _post(client, _body(seeded)).json()["trip_ids"][0]
        r = client.post(f"/api/admin/commands/{command}", json=body, headers=headers)
        assert (r.status_code, r.json()["code"]) == (status, code)
        assert _admin_actions(conn) == before
        assert client.wake_cmd.count == 0
        return
    before = _admin_actions(conn)
    r = client.post(f"/api/admin/commands/{command}", json=body, headers=headers)
    assert (r.status_code, r.json()["code"]) == (status, code)
    assert _admin_actions(conn) == before
    assert client.wake_cmd.count == 0


def test_reinstate_without_basket_is_400(client, conn, seeded):
    r = _cmd(client, seeded, command="reinstate", robot_id="pode2")
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    assert _admin_actions(conn) == 0
    assert client.wake_cmd.count == 0


def test_basket_on_other_command_is_400(client, conn, seeded):
    r = _cmd(client, seeded, command="manual_ship", robot_id="pode2", basket="EMPTY")
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    assert _admin_actions(conn) == 0
    assert client.wake_cmd.count == 0


def _assert_rejected(client, conn, r):
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    assert _admin_actions(conn) == 0
    assert client.wake_cmd.count == 0


def test_confirm_clear_without_zone_ids_is_400(client, conn, seeded):
    _assert_rejected(client, conn, _cmd(client, seeded, command="confirm_clear", robot_id="pode2"))


def test_confirm_clear_nine_zones_is_400(client, conn, seeded):
    zones = [f"Z{i}" for i in range(1, 10)]
    _assert_rejected(client, conn, _cmd(client, seeded, command="confirm_clear", robot_id="pode2",
                                        zone_ids=zones))


def test_confirm_clear_eight_zones_is_202(client, conn, seeded):
    zones = [f"Z{i}" for i in range(1, 9)]
    r = _cmd(client, seeded, command="confirm_clear", robot_id="pode2", zone_ids=zones)
    assert r.status_code == 202
    assert _admin_actions(conn) == 1


def test_confirm_clear_empty_zone_list_is_202(client, conn, seeded):
    r = _cmd(client, seeded, command="confirm_clear", robot_id="pode2", zone_ids=[])
    assert r.status_code == 202
    assert _admin_actions(conn) == 1


def test_confirm_clear_lowercase_zone_is_400(client, conn, seeded):
    _assert_rejected(client, conn, _cmd(client, seeded, command="confirm_clear", robot_id="pode2",
                                        zone_ids=["hall"]))


def test_zone_ids_on_other_command_is_400(client, conn, seeded):
    _assert_rejected(client, conn, _cmd(client, seeded, command="reinstate", robot_id="pode2",
                                        basket="EMPTY", zone_ids=["HALL"]))


def test_admin_command_confirm_clear_202(client, conn, seeded):
    r = _cmd(client, seeded, command="confirm_clear", robot_id="pode2",
             zone_ids=["HALL", "WORK_DOCK"])
    assert r.status_code == 202
    assert r.json()["result"] == "SENT" and r.json()["command"] == "confirm_clear"
    assert _admin_actions(conn) == 1
    assert client.wake_cmd.count == 1


def test_confirm_clear_screen_body_is_202(client, conn, seeded):
    # 관리자 화면이 [운행 복귀 확인]에서 보내는 본문 그대로
    r = _cmd(client, seeded, command="confirm_clear", robot_id="pode1", zone_ids=["HALL"], via="button")
    assert r.status_code == 202
    assert r.json()["result"] == "SENT" and r.json()["command"] == "confirm_clear"


def test_confirm_clear_boolean_confirm_is_400(client, conn, seeded):
    # confirm 칸은 dict만 받음 — 불리언을 실으면 거절 (화면은 이 칸을 보내지 않음)
    _assert_rejected(client, conn, _cmd(client, seeded, command="confirm_clear", robot_id="pode1",
                                        zone_ids=["HALL"], via="button", confirm=True))


def test_admin_command_reinstate_202(client, conn, seeded):
    key = str(uuid.uuid4())
    r = _cmd(client, seeded, command="reinstate", key=key, robot_id="pode2", basket="NONE")
    assert r.status_code == 202
    assert r.json()["result"] == "SENT" and r.json()["command"] == "reinstate"
    assert client.wake_cmd.count == 1


def test_admin_command_in_test_mode_is_accepted(client_test_mode, conn, seeded):
    # 접수 API는 시험 모드에서 막히므로 운반 건이 필요 없는 로봇 명령으로 본다 (D-05e)
    r = _cmd(client_test_mode, seeded, command="fault_resolved", robot_id="arm_left")
    assert r.status_code == 202
    assert client_test_mode.wake_cmd.count == 1


def test_admin_command_busy_is_503(client, conn, seeded, monkeypatch):
    from service_bridge.web import app as app_mod
    trip = _held(client, conn, seeded)

    def busy(*_a, **_k):
        raise psycopg.errors.LockNotAvailable("lock")
    monkeypatch.setattr(app_mod, "place_command", busy)
    r = _cmd(client, seeded, trip_id=trip)
    assert r.status_code == 503
    assert r.json()["code"] == "BUSY"
    assert r.headers["Retry-After"] == "1"
    assert client.wake_cmd.count == 0


def test_get_admin_command(client, conn, seeded):
    trip = _held(client, conn, seeded)
    key = str(uuid.uuid4())
    posted = _cmd(client, seeded, key=key, trip_id=trip).json()
    r = client.get(f"/api/admin/commands/{key}")
    assert r.status_code == 200
    assert "detail" not in posted
    assert r.json() == {**posted, "trip_status": "HELD", "detail": ""}
    r = client.get(f"/api/admin/commands/{uuid.uuid4()}")
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_REQUEST")


def _action_row(conn, key):
    return conn.execute("SELECT action, payload FROM admin_action WHERE request_id = %s",
                        (key,)).fetchone()


def test_resume_fill_without_mark_missing_is_resume_fill(client, conn, seeded):
    trip = _held(client, conn, seeded)
    k1, k2 = str(uuid.uuid4()), str(uuid.uuid4())
    assert _cmd(client, seeded, "resume_fill", k1, trip_id=trip).status_code == 202
    assert _cmd(client, seeded, "resume_fill", k2, trip_id=trip, mark_missing=[]).status_code == 202
    assert _action_row(conn, k1)[0] == "RESUME_FILL"
    assert _action_row(conn, k2)[0] == "RESUME_FILL"
    assert client.wake_cmd.count == 2


def test_resume_fill_mark_missing_is_mark_missing(client, conn, seeded):
    trip = _held(client, conn, seeded)
    key = str(uuid.uuid4())
    pid = seeded["products"]["mentos"]
    r = _cmd(client, seeded, "resume_fill", key, trip_id=trip,
             mark_missing=[{"product_id": pid, "qty": 1}])
    assert r.status_code == 202 and r.json()["command"] == "resume_fill"
    action, payload = _action_row(conn, key)
    assert action == "MARK_MISSING" and payload["mark_missing"] == {"mentos": 1}
    # 같은 키 같은 본문은 다시 답, 다른 mark_missing은 409
    assert _cmd(client, seeded, "resume_fill", key, trip_id=trip,
                mark_missing=[{"product_id": pid, "qty": 1}]).status_code == 202
    r = _cmd(client, seeded, "resume_fill", key, trip_id=trip,
             mark_missing=[{"product_id": pid, "qty": 2}])
    assert (r.status_code, r.json()["code"]) == (409, "IDEMPOTENCY_CONFLICT")


def test_mark_missing_errors(client, conn, seeded):
    trip = _held(client, conn, seeded)
    pid = seeded["products"]["mentos"]
    before = _admin_actions(conn)
    r = _cmd(client, seeded, "force_partial", trip_id=trip,
             mark_missing=[{"product_id": pid, "qty": 1}])
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    r = _cmd(client, seeded, "resume_fill", trip_id=trip,
             mark_missing=[{"product_id": 999999, "qty": 1}])
    assert (r.status_code, r.json()["code"]) == (422, "UNKNOWN_PRODUCT")
    r = _cmd(client, seeded, "resume_fill", trip_id=trip,
             mark_missing=[{"product_id": pid, "qty": 0}])
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    assert _admin_actions(conn) == before and client.wake_cmd.count == 0



def test_mark_missing_qty_over_int32_is_400(client, conn, seeded):
    """TripCommand.mark_missing[].count는 int32: 넘는 수는 접수 전에 400 (DB에 남기지 않음)."""
    trip = _held(client, conn, seeded)
    pid = seeded["products"]["mentos"]
    before = _admin_actions(conn)
    r = _cmd(client, seeded, "resume_fill", trip_id=trip,
             mark_missing=[{"product_id": pid, "qty": 2**31}])
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    # 줄마다는 상한 안이어도 같은 상품을 더한 수가 넘으면 400
    r = _cmd(client, seeded, "resume_fill", trip_id=trip,
             mark_missing=[{"product_id": pid, "qty": 2**31 - 1}, {"product_id": pid, "qty": 1}])
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    assert _admin_actions(conn) == before and client.wake_cmd.count == 0

# ---- POST /api/admin/run_mode (로드맵 #9) ----
def _run(client, seeded, mode="PAUSE", key=None, account="admin", raw=None):
    body = raw if raw is not None else {"account_id": seeded["accounts"][account], "mode": mode}
    headers = {} if key == "" else {"Idempotency-Key": key or str(uuid.uuid4())}
    return client.post("/api/admin/run_mode", json=body, headers=headers)


def test_run_mode_needs_admin(client, seeded):
    r = _run(client, seeded, account="tester")
    assert (r.status_code, r.json()["code"]) == (403, "NOT_ADMIN")
    r = _run(client, seeded, raw={"account_id": 999999, "mode": "PAUSE"})
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_ACCOUNT")
    assert client.wake_run.count == 0


@pytest.mark.parametrize("mode,key", [("STOP", None), ("pause", None), ("", None),
                                      ("PAUSE", ""), ("PAUSE", "abc")])
def test_run_mode_rejects_stop_and_bad_key(client, seeded, mode, key):
    r = _run(client, seeded, mode=mode, key=key)
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    assert client.wake_run.count == 0


def test_run_mode_accepted_and_replayed(client, conn, seeded):
    key = str(uuid.uuid4())
    r = _run(client, seeded, key=key)
    assert r.status_code == 202
    assert r.json() == {"run_mode": "PAUSE", "changed": True, "applied": False}
    assert client.wake_run.count == 1
    r2 = _run(client, seeded, key=key)
    assert (r2.status_code, r2.json()) == (202, r.json())
    assert client.wake_run.count == 1
    assert conn.execute("SELECT run_mode FROM run_state WHERE id = 1").fetchone()[0] == "PAUSE"


def test_run_mode_same_value_reports_applied(client, seeded):
    # 상자는 RUN · 반영됨. DB 처음 값은 seed RUN
    r = _run(client, seeded, mode="RUN")
    assert r.status_code == 202
    assert r.json() == {"run_mode": "RUN", "changed": False, "applied": True}


def test_run_mode_conflict(client, seeded):
    key = str(uuid.uuid4())
    assert _run(client, seeded, mode="PAUSE", key=key).status_code == 202
    r = _run(client, seeded, mode="RUN", key=key)
    assert (r.status_code, r.json()["code"]) == (409, "IDEMPOTENCY_CONFLICT")


def test_run_mode_busy(client, seeded, monkeypatch):
    from service_bridge.web import app as app_mod

    def busy(*_a, **_k):
        raise psycopg.errors.LockNotAvailable("lock")
    monkeypatch.setattr(app_mod, "set_run_mode", busy)
    r = _run(client, seeded)
    assert (r.status_code, r.json()["code"]) == (503, "BUSY")
    assert r.headers["Retry-After"] == "1"
    assert client.wake_run.count == 0


def test_run_mode_in_test_mode_is_accepted(client_test_mode, seeded):
    assert _run(client_test_mode, seeded).status_code == 202
    assert client_test_mode.wake_run.count == 1


# ---- 정지 중 주문 거절 · 고객 안내 ----
def test_order_paused_is_503(client, seeded):
    client.app.state.run_mode.put(RunModeView("PAUSE", True))
    r = _post(client, _body(seeded))
    assert r.status_code == 503
    assert r.json()["code"] == "SERVICE_PAUSED"
    assert r.json()["message"] == "운영 준비 중입니다."
    client.app.state.run_mode.put(RunModeView("RUN", True))
    assert _post(client, _body(seeded)).status_code == 202


def test_order_test_mode_and_paused_is_maintenance(client_test_mode, seeded):
    client_test_mode.app.state.run_mode.put(RunModeView("PAUSE", True))
    r = _post(client_test_mode, _body(seeded))
    assert (r.status_code, r.json()["code"]) == (503, "MAINTENANCE")


def test_order_replay_after_pause_returns_first_answer(client, seeded):
    key = str(uuid.uuid4())
    first = _post(client, _body(seeded), key)
    assert first.status_code == 202
    client.app.state.run_mode.put(RunModeView("PAUSE", True))
    again = _post(client, _body(seeded), key)
    assert (again.status_code, again.json()) == (202, first.json())
    # 같은 키 다른 본문은 처음 답(409)
    other = _post(client, _body(seeded, items=(("mentos", 2),)), key)
    assert (other.status_code, other.json()["code"]) == (409, "IDEMPOTENCY_CONFLICT")
    new = _post(client, _body(seeded))
    assert (new.status_code, new.json()["code"]) == (503, "SERVICE_PAUSED")


def test_order_before_bridge_reads_is_paused(client_no_run, seeded):
    r = _post(client_no_run, _body(seeded))
    assert (r.status_code, r.json()["code"]) == (503, "SERVICE_PAUSED")


def test_customer_notice_table(conn, seeded):
    assert customer_notice("NORMAL", "RUN") is None
    assert customer_notice("NORMAL", "PAUSE") == SERVICE_PAUSED_NOTICE
    assert SERVICE_PAUSED_NOTICE == {"kind": "SERVICE_PAUSED", "message": "운영 준비 중입니다."}
    for run in ("RUN", "PAUSE"):
        assert customer_notice("TEST", run) == {"kind": "MAINTENANCE", "message": "점검 중"}
    from service_bridge.core.snapshot import customer_snapshot
    acc = seeded["accounts"]["tester"]
    assert customer_snapshot(conn, acc, "NORMAL", "PAUSE")["notice"] == SERVICE_PAUSED_NOTICE
    assert customer_snapshot(conn, acc, "NORMAL", "RUN")["notice"] is None
    assert customer_snapshot(conn, acc, "TEST", "PAUSE")["notice"]["kind"] == "MAINTENANCE"


def test_customer_ws_notice_on_pause_and_clear_on_run(client, seeded):
    box = client.app.state.run_mode
    acc = seeded["accounts"]["tester"]
    with client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        assert recv(wc)["type"] == "snapshot"
        box.put(RunModeView("PAUSE", False))
        m = recv_until(wc, "customer_notice")
        assert m["data"] == SERVICE_PAUSED_NOTICE
        box.put(RunModeView("RUN", False))
        m = recv_until(wc, "customer_notice")
        assert m["data"] == {"kind": "", "message": ""}
        box.put(RunModeView("RUN", True))  # 반영 여부만 바뀜
        assert [m for m in drain(wc, 0.5) if m["type"] == "customer_notice"] == []


def test_run_mode_change_in_test_mode_keeps_maintenance(client_test_mode, seeded):
    box = client_test_mode.app.state.run_mode
    acc = seeded["accounts"]["tester"]
    with client_test_mode.websocket_connect(f"/ws/customer?account_id={acc}") as wc, \
            client_test_mode.websocket_connect("/ws/admin") as wa:
        assert recv(wc)["type"] == "snapshot"
        assert recv(wc)["type"] == "customer_notice"  # 점검 중
        recv(wa)
        # 두 값이 티커(0.2초)에 각각 보이도록 관리자 work_state로 보낸 것을 확인하며 나눠 넣는다
        box.put(RunModeView("PAUSE", True))
        assert recv_until(wa, "work_state")["data"]["run_mode"] == "PAUSE"
        box.put(RunModeView("RUN", True))
        assert recv_until(wa, "work_state")["data"]["run_mode"] == "RUN"
        assert [m for m in drain(wc, 1.0) if m["type"] == "customer_notice"] == []


def test_admin_work_state_has_run_mode(client, seeded):
    r = client.get("/api/snapshot", params={"view": "admin"})
    assert r.json()["work_state"] == {"system_mode": "NORMAL", "central": "LOST",
                                      "run_mode": "RUN", "run_mode_applied": True, "close": None,
                                      "switch": None, "estop": ESTOP_OFF_BODY}
    with client.websocket_connect("/ws/admin") as wa:
        recv(wa)
        client.app.state.run_mode.put(RunModeView("PAUSE", False))
        m = recv_until(wa, "work_state")
        assert m["data"]["run_mode"] == "PAUSE"
        assert m["data"]["run_mode_applied"] is False


# ---- 화면 파일 (N-07) ----
def test_static_screens_served(client, seeded):
    r = client.get("/customer/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    r = client.get("/admin/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert client.get("/common/live.js").status_code == 200
    # / 는 고객 화면으로 넘기는 index.html
    r = client.get("/")
    assert r.status_code == 200 and 'location.replace("customer/"' in r.text
    # 끝 / 없이 오면 폴더로 넘긴다
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code in (301, 307) and r.headers["location"].endswith("/admin/")
    assert client.get("/nope.html").status_code == 404


def test_static_mount_does_not_shadow_api(client, seeded):
    """마운트가 API 경로를 가로채지 않는다: 없는 API는 정적 404가 아니라 API 답."""
    r = client.get("/api/snapshot", params={"view": "nope"})
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    r = _post(client, _body(seeded))
    assert r.status_code == 202


# ---- 알림 사건 · 보류 사유 (설계 4.10) ----
def test_admin_gets_alert_events_customer_does_not(client, conn, seeded):
    acc = seeded["accounts"]["tester"]
    with client.websocket_connect("/ws/admin") as wa, \
            client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wa), recv(wc)
        oid = _post(client, _body(seeded)).json()["order_id"]
        trip = f"{oid}-1"
        recv_until(wc, "order_changed")
        aid = conn.execute("INSERT INTO alert (level, code, source, message, trip_id) "
                           "VALUES ('WARN', 'X', 'web', 'm', %s) RETURNING alert_id", (trip,)).fetchone()[0]
        raised = recv_until(wa, "alert_raised")
        assert raised["data"]["code"] == "X" and raised["data"]["alert_id"] == aid
        conn.execute("UPDATE alert SET status='RESOLVED', resolved_at=now() WHERE alert_id=%s", (aid,))
        assert recv_until(wa, "alert_resolved")["data"]["alert_id"] == aid
        with conn.transaction():
            conn.execute("UPDATE trip SET status='HELD' WHERE trip_id=%s", (trip,))
            conn.execute("INSERT INTO status_history (order_id, trip_id, to_status, reason, actor) "
                         "VALUES (%s, %s, 'HELD', 'ARM_FAULT', 'SYSTEM')", (oid, trip))
        held = recv_until(wa, "trip_changed")
        while held["data"]["status"] != "HELD":
            held = recv_until(wa, "trip_changed")
        assert held["data"]["hold_reason"] == "ARM_FAULT"
        got = drain(wc, 0.7)
        assert not {"alert_raised", "alert_resolved", "trip_changed"} & {m["type"] for m in got}
        for m in got:
            if m["type"] == "order_changed":
                assert set(m["data"]) == {"order_id", "status_text"}
        assert "hold_reason" not in json.dumps(got)


def test_unconfirmed_command_alert_reaches_admin_ws(client, conn, seeded):
    from service_bridge.core.admin_commands import DETAIL_NO_ANSWER, record_unconfirmed
    trip = _held(client, conn, seeded)
    key = str(uuid.uuid4())
    assert _cmd(client, seeded, key=key, trip_id=trip).status_code == 202
    with client.websocket_connect("/ws/admin") as wa:
        recv(wa)
        assert record_unconfirmed(conn, key, DETAIL_NO_ANSWER) is True
        got = {m["type"]: m for m in drain(wa, 0.7)}
        assert got["command_result"]["data"]["result"] == "UNCONFIRMED"
        assert got["alert_raised"]["data"]["code"] == "COMMAND_UNCONFIRMED"


# ---- POST /api/admin/stock/outbound · GET /api/admin/stock/available (C-03 설계 4-3, PR ②) ----
def _out_body(seeded, kind="mentos", qty=2, reason="LOST", account="admin", **extra):
    return {"account_id": seeded["accounts"][account], "product_id": seeded["products"][kind],
            "qty": qty, "reason": reason, "note": "찾지 못함", **extra}


def _outbound(client, body, key=None, headers=None):
    return client.post("/api/admin/stock/outbound", json=body,
                       headers={"Idempotency-Key": key or str(uuid.uuid4())}
                       if headers is None else headers)


def _out_rows(conn):
    return conn.execute(
        "SELECT product_id, change_qty, reason, account_id, note FROM stock_ledger "
        "WHERE request_id IS NOT NULL ORDER BY ledger_id").fetchall()


def test_outbound_200_and_stock_sent(client, conn, seeded):
    pid = seeded["products"]["mentos"]
    _post(client, _body(seeded, items=(("mentos", 2),)))  # 가용 18
    acc = seeded["accounts"]["tester2"]
    with client.websocket_connect("/ws/admin") as wa, \
            client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wa), recv(wc)
        drain(wa, 0.3), drain(wc, 0.3)  # 접수 뒤 늦게 온 것은 버린다
        r = _outbound(client, _out_body(seeded, qty=3, trip_id="T-1027-1"))
        assert r.status_code == 200
        body = r.json()
        assert set(body) == {"ledger_id", "stock_qty", "available_qty"}
        assert (body["stock_qty"], body["available_qty"]) == (17, 15)
        for ws in (wa, wc):
            m = recv_until(ws, "stock")
            a = [i for i in m["data"]["items"] if i["product_id"] == pid]
            assert [(i["stock_qty"], i["available_qty"]) for i in a] == [(17, 15)]
    assert _out_rows(conn) == [(pid, -3, "LOST", seeded["accounts"]["admin"],
                                "T-1027-1 보충 불가: 찾지 못함")]


def test_outbound_replay_same_answer(client, conn, seeded):
    key = str(uuid.uuid4())
    body = _out_body(seeded)
    r1 = _outbound(client, body, key)
    r2 = _outbound(client, body, key)
    assert (r1.status_code, r2.status_code) == (200, 200)
    assert r1.json() == r2.json()
    assert len(_out_rows(conn)) == 1
    r3 = _outbound(client, {**body, "qty": 1}, key)
    assert (r3.status_code, r3.json()["code"]) == (409, "IDEMPOTENCY_CONFLICT")
    assert len(_out_rows(conn)) == 1


@pytest.mark.parametrize("case, status, code", [
    ("no_key", 400, "BAD_REQUEST"), ("not_uuid", 400, "BAD_REQUEST"),
    ("input_error", 400, "BAD_REQUEST"), ("unknown_reason", 400, "BAD_REQUEST"),
    ("zero_qty", 400, "BAD_REQUEST"), ("other_without_note", 400, "BAD_REQUEST"),
    ("extra_field", 400, "BAD_REQUEST"), ("string_qty", 400, "BAD_REQUEST"),
    ("unknown_account", 404, "UNKNOWN_ACCOUNT"), ("user_account", 403, "NOT_ADMIN"),
    ("unknown_product", 422, "UNKNOWN_PRODUCT"), ("over_available", 422, "OVER_AVAILABLE"),
    ("closing", 409, "CLOSING"),
])
def test_outbound_errors(client, conn, seeded, case, status, code):
    body, headers = _out_body(seeded), None
    if case == "no_key":
        headers = {}
    elif case == "not_uuid":
        headers = {"Idempotency-Key": "abc"}
    elif case == "input_error":
        body["reason"] = "INPUT_ERROR"
    elif case == "unknown_reason":
        body["reason"] = "STOLEN"
    elif case == "zero_qty":
        body["qty"] = 0
    elif case == "other_without_note":
        body.update(reason="OTHER", note=None)
    elif case == "extra_field":
        body["bogus"] = 1
    elif case == "string_qty":
        body["qty"] = "2"
    elif case == "unknown_account":
        body["account_id"] = 999999
    elif case == "user_account":
        body["account_id"] = seeded["accounts"]["tester"]
    elif case == "unknown_product":
        body["product_id"] = 99999
    elif case == "over_available":
        body["qty"] = 21
    elif case == "closing":
        with conn.transaction():
            conn.execute("select pg_advisory_xact_lock(7001)")     # 마감 시작은 7001 배타를 먼저 잡는다 (C-13)
            conn.execute("INSERT INTO stock_close (started_by, close_kind) VALUES (%s, 'MANUAL')",
                         (seeded["accounts"]["admin"],))
    r = _outbound(client, body, headers=headers)
    assert (r.status_code, r.json()["code"]) == (status, code)
    if case == "over_available":
        assert r.json()["detail"]["available_qty"] == 20
    assert _out_rows(conn) == []


def test_outbound_busy_is_503(client, seeded, monkeypatch):
    from service_bridge.web import app as app_mod

    def busy(*_a, **_k):
        raise psycopg.errors.LockNotAvailable("lock")
    monkeypatch.setattr(app_mod, "outbound", busy)
    r = _outbound(client, _out_body(seeded))
    assert r.status_code == 503
    assert r.json()["code"] == "BUSY"
    assert r.headers["Retry-After"] == "1"


def test_get_available(client, seeded):
    pid = seeded["products"]["mentos"]
    _post(client, _body(seeded, items=(("mentos", 2),)))
    r = client.get(f"/api/admin/stock/available?product_id={pid}")
    assert r.status_code == 200
    assert r.json() == {"product_id": pid, "stock_qty": 20, "available_qty": 18}
    r = client.get("/api/admin/stock/available?product_id=99999")
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_PRODUCT")
    r = client.get("/api/admin/stock/available")
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")


# ---- POST /api/admin/stock/inbound · GET .../inbound/correctable (TT-126, 명세 3.1) ----
def _in_body(seeded, kind="mentos", qty=5, reason="REGULAR", account="admin", **extra):
    return {"account_id": seeded["accounts"][account], "product_id": seeded["products"][kind],
            "qty": qty, "reason": reason, "note": None, **extra}


def _inbound(client, body, key=None, headers=None):
    return client.post("/api/admin/stock/inbound", json=body,
                       headers={"Idempotency-Key": key or str(uuid.uuid4())}
                       if headers is None else headers)


def _correctable(client, seeded, kind="mentos", account="admin", **params):
    q = {"account_id": seeded["accounts"][account], "product_id": seeded["products"][kind]}
    q.update(params)
    return client.get("/api/admin/stock/inbound/correctable", params=q)


def test_inbound_200_and_stock_sent(client, conn, seeded):
    pid = seeded["products"]["mentos"]
    acc = seeded["accounts"]["tester2"]
    with client.websocket_connect("/ws/admin") as wa, \
            client.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        recv(wa), recv(wc)
        r = _inbound(client, _in_body(seeded))
        assert r.status_code == 200
        body = r.json()
        assert set(body) == {"ledger_id", "stock_qty", "available_qty"}
        assert (body["stock_qty"], body["available_qty"]) == (25, 25)
        for ws in (wa, wc):
            m = recv_until(ws, "stock")
            a = [i for i in m["data"]["items"] if i["product_id"] == pid]
            assert [(i["stock_qty"], i["available_qty"]) for i in a] == [(25, 25)]
    assert _out_rows(conn) == [(pid, 5, "REGULAR", seeded["accounts"]["admin"], None)]


def test_inbound_replay_sends_no_stock(client, conn, seeded):
    key = str(uuid.uuid4())
    body = _in_body(seeded)
    with client.websocket_connect("/ws/admin") as wa:
        recv(wa)
        r1 = _inbound(client, body, key)
        recv_until(wa, "stock")
        drain(wa, 0.3)
        r2 = _inbound(client, body, key)
        assert not [m for m in drain(wa, 0.5) if m["type"] == "stock"]
    assert (r1.status_code, r2.status_code) == (200, 200)
    assert r1.json()["ledger_id"] == r2.json()["ledger_id"]
    r3 = _inbound(client, {**body, "qty": 1}, key)
    assert (r3.status_code, r3.json()["code"]) == (409, "IDEMPOTENCY_CONFLICT")
    assert len(_out_rows(conn)) == 1


@pytest.mark.parametrize("headers", [{}, {"Idempotency-Key": "abc"}])
def test_inbound_bad_key_400(client, conn, seeded, headers):
    r = _inbound(client, _in_body(seeded), headers=headers)
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    assert _out_rows(conn) == []


@pytest.mark.parametrize("extra", [{"bogus": 1}, {"trip_id": "T-1027-1"}, {"qty": "5"},
                                   {"qty": 0}, {"reason": "INPUT_ERROR"}])
def test_inbound_extra_field_400(client, conn, seeded, extra):
    r = _inbound(client, {**_in_body(seeded), **extra})
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")
    assert _out_rows(conn) == []


@pytest.mark.parametrize("account, status, code", [
    ("tester", 403, "NOT_ADMIN"), (None, 404, "UNKNOWN_ACCOUNT")])
def test_inbound_wrong_role_rejected(client, conn, seeded, account, status, code):
    body = _in_body(seeded)
    body["account_id"] = seeded["accounts"][account] if account else 999999
    r = _inbound(client, body)
    assert (r.status_code, r.json()["code"]) == (status, code)
    assert _out_rows(conn) == []


def test_inbound_closing_409(client, conn, seeded):
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(7001)")
        conn.execute("INSERT INTO stock_close (started_by, close_kind) VALUES (%s, 'MANUAL')",
                     (seeded["accounts"]["admin"],))
    r = _inbound(client, _in_body(seeded))
    assert (r.status_code, r.json()["code"]) == (409, "CLOSING")
    assert _out_rows(conn) == []


def test_inbound_busy_503(client, seeded, monkeypatch):
    from service_bridge.web import app as app_mod

    def busy(*_a, **_k):
        raise psycopg.errors.LockNotAvailable("lock")
    monkeypatch.setattr(app_mod, "inbound", busy)
    r = _inbound(client, _in_body(seeded))
    assert (r.status_code, r.json()["code"]) == (503, "BUSY")
    assert r.headers["Retry-After"] == "1"


def test_correctable_lists_items(client, seeded):
    pid = seeded["products"]["mentos"]
    lid = _inbound(client, _in_body(seeded, note=" 1차 ")).json()["ledger_id"]
    r = _correctable(client, seeded)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"product_id", "items"} and body["product_id"] == pid
    first = body["items"][0]
    assert set(first) == {"ledger_id", "created_at", "change_qty", "reason", "note"}
    assert (first["ledger_id"], first["change_qty"], first["reason"], first["note"]) == (
        lid, 5, "REGULAR", "1차")
    assert isinstance(first["created_at"], str)


def test_correctable_unknown_product_404(client, seeded):
    r = _correctable(client, seeded, product_id=99999)
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_PRODUCT")


def test_correctable_errors(client, seeded):
    r = _correctable(client, seeded, account="tester")
    assert (r.status_code, r.json()["code"]) == (403, "NOT_ADMIN")
    r = _correctable(client, seeded, account_id=999999)
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_ACCOUNT")
    r = client.get("/api/admin/stock/inbound/correctable",
                   params={"product_id": seeded["products"]["mentos"]})
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")


def test_correctable_busy_503(client, seeded, monkeypatch):
    from service_bridge.web import app as app_mod

    def busy(*_a, **_k):
        raise psycopg.errors.LockNotAvailable("lock")
    monkeypatch.setattr(app_mod, "correctable_inbound", busy)
    r = _correctable(client, seeded)
    assert (r.status_code, r.json()["code"]) == (503, "BUSY")
    assert r.headers["Retry-After"] == "1"


def test_outbound_input_error_via_web(client, seeded):
    assert _inbound(client, _in_body(seeded)).status_code == 200
    lid = _correctable(client, seeded).json()["items"][0]["ledger_id"]
    body = _out_body(seeded, qty=5, reason="INPUT_ERROR", corrects_ledger_id=lid)
    r = _outbound(client, body)
    assert r.status_code == 200
    assert (r.json()["stock_qty"], r.json()["available_qty"]) == (20, 20)
    assert lid not in [i["ledger_id"] for i in _correctable(client, seeded).json()["items"]]
    r = _outbound(client, body)
    assert (r.status_code, r.json()["code"]) == (409, "NOT_CORRECTABLE")


# ---- GET /api/admin/stock/ledger (재고 이력, AW-07 5-1, 명세 3.1) ----
def _ledger(client, seeded, kind="mentos", account="admin", **params):
    q = {"account_id": seeded["accounts"][account], "product_id": seeded["products"][kind]}
    q.update(params)
    return client.get("/api/admin/stock/ledger", params=q)


def test_get_stock_ledger(client, conn, seeded):
    pid = seeded["products"]["mentos"]
    assert _outbound(client, _out_body(seeded, qty=3)).status_code == 200
    r = _ledger(client, seeded)
    assert r.status_code == 200
    body = r.json()
    assert body["product_id"] == pid and body["next_before"] is None
    first = body["items"][0]
    assert first["entry_type"] == "OUTBOUND"
    name = conn.execute("SELECT COALESCE(name, login_id) FROM account WHERE account_id = %s",
                        (seeded["accounts"]["admin"],)).fetchone()[0]
    assert first["actor"] == name
    # 기록 없는 상품
    other = conn.execute("INSERT INTO product (kind, name) VALUES ('ledger_none', '원장없는 상품') "
                         "RETURNING product_id").fetchone()[0]
    r = client.get("/api/admin/stock/ledger", params={
        "account_id": seeded["accounts"]["admin"], "product_id": other})
    assert r.status_code == 200
    assert r.json() == {"product_id": other, "items": [], "next_before": None}


def test_get_stock_ledger_bad_request(client, seeded):
    admin = seeded["accounts"]["admin"]
    pid = seeded["products"]["mentos"]
    for params in ({"product_id": pid}, {"account_id": admin},
                   {"account_id": admin, "product_id": "abc"},
                   {"account_id": admin, "product_id": pid, "limit": 0},
                   {"account_id": admin, "product_id": pid, "limit": 201},
                   {"account_id": admin, "product_id": pid, "before": 0}):
        r = client.get("/api/admin/stock/ledger", params=params)
        assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST"), params
    r = _ledger(client, seeded, limit=200)
    assert r.status_code == 200


def test_get_stock_ledger_errors(client, seeded):
    pid = seeded["products"]["mentos"]
    r = client.get("/api/admin/stock/ledger", params={"account_id": 99999, "product_id": pid})
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_ACCOUNT")
    r = _ledger(client, seeded, account="tester")
    assert (r.status_code, r.json()["code"]) == (403, "NOT_ADMIN")
    r = client.get("/api/admin/stock/ledger", params={
        "account_id": seeded["accounts"]["admin"], "product_id": 99999})
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_PRODUCT")


def test_get_stock_ledger_busy_is_503(client, seeded, monkeypatch):
    from psycopg_pool import PoolTimeout
    from service_bridge.web import app as app_mod

    def busy(*_a, **_k):
        raise PoolTimeout("풀 대기 초과 흉내")
    monkeypatch.setattr(app_mod, "read_ledger", busy)
    r = _ledger(client, seeded)
    assert r.status_code == 503
    assert r.json()["code"] == "BUSY"
    assert r.headers["Retry-After"] == "1"


def test_get_stock_ledger_reads_test_db_in_test_mode(client2, seeded, seeded2, conn, conn2):
    pid = seeded["products"]["mentos"]
    for c, memo in ((conn, "운영 줄"), (conn2, "시험 줄")):
        c.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason, note) "
                  "VALUES (%s, 'INBOUND', 1, 'REGULAR', %s)", (pid, memo))
    r = _ledger(client2, seeded)
    notes = [i["note"] for i in r.json()["items"]]
    assert "운영 줄" in notes and "시험 줄" not in notes
    client2.holder.swap("TEST", client2.bundle2)
    r = _ledger(client2, seeded)
    notes = [i["note"] for i in r.json()["items"]]
    assert "시험 줄" in notes and "운영 줄" not in notes


# ---- 재고 마감 API · work_state.close · 스냅샷 복원 (7회차 C-13, 명세 3.1) ----
_CLOSE_PATHS = (("post", ""), ("post", "/1/counting"), ("put", "/1/counts"),
                ("post", "/1/confirm"), ("post", "/1/cancel"))


def _close(client, seeded, path="", method="post", key=None, account="admin", body=None, **extra):
    """마감 API 하나를 부른다. key=""면 키 헤더를 빼고, body를 주면 그대로 보낸다."""
    if body is None:
        body = {"account_id": seeded["accounts"][account], **extra}
        if path.endswith("/counts") and "items" not in extra:
            body["items"] = [{"product_id": seeded["products"]["mentos"], "counted_qty": 1}]
    headers = {} if key == "" else {"Idempotency-Key": key or str(uuid.uuid4())}
    return client.request(method.upper(), f"/api/admin/close{path}", json=body, headers=headers)


def _close_rows(conn) -> int:
    return conn.execute("SELECT count(*) FROM stock_close").fetchone()[0]


def _ack_ago(conn, close_id, ago_s):
    """central이 정지를 반영한 것으로 적고(record_acks), 그 시각을 ago_s초 전으로 고친다."""
    from service_bridge.core.close import record_acks
    record_acks(conn, pause_applied=True, run_applied=False)
    conn.execute("UPDATE stock_close SET hold_acked_at = now() - make_interval(secs => %s) "
                 "WHERE close_id = %s", (ago_s, close_id))


def _close_state(ws, pred, timeout=WAIT):
    """work_state.close가 pred를 채울 때까지 받는다. 그때의 close."""
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise AssertionError("기다리는 work_state.close가 오지 않음")
        m = recv(ws, left)
        if m["type"] == "work_state" and pred(m["data"]["close"]):
            return m["data"]["close"]


def _phase(phase):
    return lambda c: c is not None and c["phase"] == phase


def _counting_close(client, conn, seeded) -> int:
    """API로 마감을 시작하고 정지 반영 11초 전으로 두고 실사를 연다. close_id."""
    r = _close(client, seeded)
    assert r.status_code == 202, r.json()
    cid = r.json()["close_id"]
    _ack_ago(conn, cid, 11)
    r = _close(client, seeded, f"/{cid}/counting")
    assert r.status_code == 202, r.json()
    return cid


def test_close_api_auth_and_key(client, conn, seeded):
    for method, path in _CLOSE_PATHS:
        r = _close(client, seeded, path, method, account="tester")
        assert (r.status_code, r.json()["code"]) == (403, "NOT_ADMIN"), path
        for key in ("", "abc"):
            r = _close(client, seeded, path, method, key=key)
            assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST"), (path, key)
        r = _close(client, seeded, path, method, body={"account_id": 999999, "items": [
            {"product_id": 1, "counted_qty": 1}]} if path.endswith("/counts") else {"account_id": 999999})
        assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_ACCOUNT"), path
        # 모르는 칸은 거절
        r = _close(client, seeded, path, method, bogus=1)
        assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST"), path
    assert _close_rows(conn) == 0
    assert client.wake_run.count == 0


def test_close_counts_body_rules(client, conn, seeded):
    cid = _counting_close(client, conn, seeded)
    pid = seeded["products"]["mentos"]
    bad_items = (
        [],                                                     # 빈 목록
        [{"product_id": [pid], "counted_qty": 1}],              # 상품 번호가 목록
        [{"product_id": str(pid), "counted_qty": 1}],           # 상품 번호가 글
        [{"product_id": pid, "counted_qty": 1.5}],              # 수량이 정수가 아님
        [{"product_id": pid, "counted_qty": True}],             # 수량이 참거짓
        [{"product_id": pid, "counted_qty": -1}],               # 음수
        [{"product_id": pid}],                                  # 바꿀 칸이 하나도 없음
        [{"product_id": pid, "counted_qty": 1, "bogus": 1}],    # 모르는 칸
        [{"product_id": pid, "reason": "TEST_RUN"}],            # MANUAL에서 받지 않는 사유
        [{"product_id": pid, "reason": "OTHER"}],               # OTHER는 메모 필수
    )
    for items in bad_items:
        r = _close(client, seeded, f"/{cid}/counts", "put", items=items)
        assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST"), items
    assert conn.execute("SELECT count(*) FROM stock_count_history").fetchone()[0] == 0
    # 칸 없음 · null · 0을 구분한다: 메모만 주면 저장된 수량을 그대로 둔다
    r = _close(client, seeded, f"/{cid}/counts", "put", items=[{"product_id": pid, "counted_qty": 0}])
    assert r.status_code == 202
    assert r.json()["items"] == [{"product_id": pid, "counted": True, "counted_qty": 0, "has_diff": True,
                                  "reason": None, "note": None}]
    r = _close(client, seeded, f"/{cid}/counts", "put",
               items=[{"product_id": pid, "reason": "OTHER", "note": "상자 아래"}])
    assert r.json()["items"][0]["counted"] is True and r.json()["items"][0]["reason"] == "OTHER"
    r = _close(client, seeded, f"/{cid}/counts", "put", items=[{"product_id": pid, "counted_qty": None}])
    assert r.json()["items"][0]["counted"] is False


def test_close_counts_reason_note_pair_null(client, conn, seeded):
    """사유 · 메모는 한 쌍: null을 보내면 둘 다 지워지고, 칸이 없으면 그대로(C-8)."""
    cid = _counting_close(client, conn, seeded)
    pid = seeded["products"]["mentos"]
    r = _close(client, seeded, f"/{cid}/counts", "put",
               items=[{"product_id": pid, "counted_qty": 0, "reason": "LOST", "note": "상자 아래"}])
    assert r.status_code == 202
    r = _close(client, seeded, f"/{cid}/counts", "put", items=[{"product_id": pid, "counted_qty": 0}])
    assert (r.json()["items"][0]["reason"], r.json()["items"][0]["note"]) == ("LOST", "상자 아래")
    r = _close(client, seeded, f"/{cid}/counts", "put",
               items=[{"product_id": pid, "reason": None, "note": "메모만"}])
    assert r.status_code == 202
    assert (r.json()["items"][0]["reason"], r.json()["items"][0]["note"]) == (None, "메모만")
    r = _close(client, seeded, f"/{cid}/counts", "put", items=[{"product_id": pid, "reason": None, "note": None}])
    assert (r.json()["items"][0]["reason"], r.json()["items"][0]["note"]) == (None, None)


def test_close_confirm_body_rules(client, conn, seeded):
    cid = _counting_close(client, conn, seeded)
    aid = conn.execute("INSERT INTO alert (level, code, source, message) "
                       "VALUES ('WARN', 'NEGATIVE_STOCK', 'bridge', '시험') RETURNING alert_id").fetchone()[0]
    for alerts in ([{"alert_id": aid}], [{"alert_id": str(aid), "resolution": "NO_STOCK_IMPACT"}],
                   [{"alert_id": aid, "resolution": "NO_STOCK_IMPACT"}] * 2,   # 같은 알림 두 번
                   [{"alert_id": aid, "resolution": "OTHER"}]):
        r = _close(client, seeded, f"/{cid}/confirm", alerts=alerts)
        assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST"), alerts


def test_close_api_test_mode_409(client_test_mode, conn, seeded):
    for method, path in _CLOSE_PATHS:
        r = _close(client_test_mode, seeded, path, method)
        assert (r.status_code, r.json()["code"]) == (409, "TEST_MODE"), path
        # 시험 모드 거절이 먼저: 키가 없어도 TEST_MODE
        r = _close(client_test_mode, seeded, path, method, key="")
        assert (r.status_code, r.json()["code"]) == (409, "TEST_MODE"), path
    assert _close_rows(conn) == 0
    assert client_test_mode.wake_run.count == 0


def test_close_api_busy_is_503(client, seeded, monkeypatch):
    from service_bridge.web import app as app_mod

    def busy(*_a, **_k):
        raise psycopg.errors.LockNotAvailable("lock")
    monkeypatch.setattr(app_mod, "start_close", busy)
    r = _close(client, seeded)
    assert (r.status_code, r.json()["code"]) == (503, "BUSY")
    assert r.headers["Retry-After"] == "1"
    assert client.wake_run.count == 0


def test_close_start_replay_and_closing(client, conn, seeded):
    key = str(uuid.uuid4())
    r = _close(client, seeded, key=key)
    assert r.status_code == 202
    assert r.json() == {"close_id": r.json()["close_id"], "status": "IN_PROGRESS", "run_mode": "PAUSE"}
    again = _close(client, seeded, key=key)
    assert (again.status_code, again.json()) == (202, r.json())
    assert client.wake_run.count == 1   # 다시 온 요청은 깨우지 않음
    r = _close(client, seeded)
    assert (r.status_code, r.json()["code"]) == (409, "CLOSING")
    r = _close(client, seeded, "/999999/cancel")
    assert (r.status_code, r.json()["code"]) == (404, "UNKNOWN_CLOSE")


def test_run_mode_409_closing_during_close(client, conn, seeded):
    assert _close(client, seeded).status_code == 202
    for mode in ("RUN", "PAUSE"):
        r = _run(client, seeded, mode=mode)
        assert (r.status_code, r.json()["code"]) == (409, "CLOSING"), mode
    assert conn.execute("SELECT run_mode FROM run_state WHERE id = 1").fetchone()[0] == "PAUSE"


def test_order_503_service_paused_during_close(client, conn, seeded):
    # C-1e: 마감 시작이 작업 모드를 PAUSE로 걸고 브리지를 깨운다 → 브리지가 읽은 PAUSE로 새 주문 거절
    assert _close(client, seeded).status_code == 202
    assert client.wake_run.count == 1
    assert conn.execute("SELECT run_mode FROM run_state WHERE id = 1").fetchone()[0] == "PAUSE"
    client.app.state.run_mode.put(RunModeView("PAUSE", True))   # 브리지가 DB에서 읽은 값
    r = _post(client, _body(seeded))
    assert (r.status_code, r.json()["code"]) == (503, "SERVICE_PAUSED")


def test_close_full_flow(client, conn, seeded):
    products = seeded["products"]
    with client.websocket_connect("/ws/admin") as wa:
        assert recv(wa)["data"]["work_state"]["close"] is None
        r = _close(client, seeded)
        assert r.status_code == 202
        cid = r.json()["close_id"]
        c = _close_state(wa, _phase("WAIT_HOLD"))
        assert c["close_id"] == cid and c["started_at"] and c["hold_acked_at"] is None
        assert (c["in_flight"], c["blockers"]) == ([], ["HOLD_NOT_ACKED"])

        _ack_ago(conn, cid, 11)
        c = _close_state(wa, _phase("WAITING"))
        assert c["hold_acked_at"] and (c["in_flight"], c["blockers"]) == ([], [])

        r = _close(client, seeded, f"/{cid}/counting")
        assert r.json() == {"close_id": cid, "status": "IN_PROGRESS", "run_mode": "PAUSE"}
        c = _close_state(wa, _phase("COUNTING"))
        assert c["counting_started_at"] and c["blockers"] == ["NOT_COUNTED"]

        # 장부 수량(book_qty)대로 센다: RL 상품 box_blue는 재고 0
        books = dict(conn.execute("SELECT product_id, stock_qty FROM product").fetchall())
        items = [{"product_id": pid, "counted_qty": books[pid]} for kind, pid in products.items()
                 if kind != "mentos"]
        items.append({"product_id": products["mentos"], "counted_qty": 18, "reason": "LOST"})
        r = _close(client, seeded, f"/{cid}/counts", "put", items=items)
        assert r.status_code == 202
        got = {i["product_id"]: i for i in r.json()["items"]}
        assert got[products["mentos"]] == {"product_id": products["mentos"], "counted": True,
                                           "counted_qty": 18, "has_diff": True, "reason": "LOST",
                                           "note": None}
        assert got[products["choco_bar"]]["has_diff"] is False
        # 저장이 막는 까닭을 풀었다: 다시 읽은 막는 목록이 빈다
        _close_state(wa, lambda c: c is not None and c["phase"] == "COUNTING" and c["blockers"] == [])

        r = _close(client, seeded, f"/{cid}/confirm", alerts=[])
        assert r.status_code == 202
        assert r.json() == {"close_id": cid, "status": "CONFIRMED", "run_mode": "RUN",
                            "adjusted": [{"product_id": products["mentos"], "change_qty": -2}],
                            "recheck_short": []}
        assert client.wake_run.count == 2   # 시작 · 확정
        m = recv_until(wa, "stock")
        assert {i["product_id"]: i["stock_qty"] for i in m["data"]["items"]}[products["mentos"]] == 18
        c = _close_state(wa, _phase("CONFIRMED"))
        assert c["finished_at"] and (c["in_flight"], c["blockers"]) == ([], [])
    # 끝난 마감은 다음 마감 전까지 그대로 보이고, 저장 상태는 진행 중 마감만
    snap = client.get("/api/snapshot", params={"view": "admin"}).json()
    assert snap["work_state"]["close"]["phase"] == "CONFIRMED"
    assert snap["close_counts"] == []


def test_counts_reply_replay_and_snapshot_share_counted_qty(client, conn, seeded):
    keys = {"product_id", "counted", "counted_qty", "has_diff", "reason", "note"}
    p = seeded["products"]
    pids = [p["mentos"], p["choco_bar"], p["choco_ball"]]
    cid = _counting_close(client, conn, seeded)
    items = [{"product_id": pids[0], "counted_qty": None},
             {"product_id": pids[1], "counted_qty": 0},
             {"product_id": pids[2], "counted_qty": 7}]
    key = str(uuid.uuid4())
    r = _close(client, seeded, f"/{cid}/counts", "put", key=key, items=items)
    assert r.status_code == 202
    got = r.json()["items"]
    assert [i["counted_qty"] for i in got] == [None, 0, 7]
    r2 = _close(client, seeded, f"/{cid}/counts", "put", key=key, items=items)
    assert r2.status_code == 202 and r2.json()["items"] == got
    snap = client.get("/api/snapshot", params={"view": "admin"}).json()["close_counts"]
    by_pid = {i["product_id"]: i for i in snap}
    assert [by_pid[x]["counted_qty"] for x in pids] == [None, 0, 7]
    for row in got + r2.json()["items"] + snap:
        assert set(row) == keys


def test_close_cancel_restores_and_wakes(client, conn, seeded):
    r = _close(client, seeded)
    cid = r.json()["close_id"]
    r = _close(client, seeded, f"/{cid}/cancel", note="다시 하기")
    assert r.status_code == 202
    assert r.json() == {"close_id": cid, "status": "CANCELLED", "run_mode": "RUN"}
    assert client.wake_run.count == 2
    r = _close(client, seeded, f"/{cid}/cancel")
    assert (r.status_code, r.json()["code"]) == (409, "CLOSE_STATE")


def test_close_blocked_detail_matches_view(client, conn, seeded):
    from service_bridge.tools.trips import insert_trip
    acc = seeded["account_id"]
    with client.websocket_connect("/ws/admin") as wa:
        recv(wa)
        cid = _close(client, seeded).json()["close_id"]
        _ack_ago(conn, cid, 11)
        _close_state(wa, _phase("WAITING"))
        trip = insert_trip(conn, acc, {"mentos": 1})[1]
        conn.execute("UPDATE trip SET status = 'ASSIGNED', robot_id = 'pode1' WHERE trip_id = %s",
                     (trip,))
        # 재배정 대기(로봇 없는 FILLING_PAUSE, 담은 수 0)는 막지 않는다
        wait = insert_trip(conn, acc, {"choco_bar": 1})[1]
        conn.execute("UPDATE trip SET status = 'FILLING_PAUSE', robot_id = NULL WHERE trip_id = %s",
                     (wait,))
        r = _close(client, seeded, f"/{cid}/counting")
        assert (r.status_code, r.json()["code"]) == (409, "CLOSE_BLOCKED")
        reasons = {x["code"]: x for x in r.json()["detail"]["reasons"]}
        assert reasons["IN_FLIGHT"]["trip_ids"] == [trip]
        # 같은 계산: WS work_state.close · 스냅샷이 같은 운반 건을 보인다 (사례 5)
        c = _close_state(wa, lambda c: c is not None and c["in_flight"] == [trip])
        assert c["blockers"] == ["IN_FLIGHT"]
        snap = client.get("/api/snapshot", params={"view": "admin"}).json()
        assert snap["work_state"]["close"]["in_flight"] == reasons["IN_FLIGHT"]["trip_ids"]
        # 마지막 운반 건이 끝나면(trip_changed) 막는 목록이 빈다 (사례 8)
        conn.execute("UPDATE trip SET status = 'CANCELLED', robot_id = NULL WHERE trip_id = %s",
                     (trip,))
        c = _close_state(wa, lambda c: c is not None and c["in_flight"] == [])
        assert c["blockers"] == []


def test_snapshot_restores_close(client, conn, pool, seeded):
    # Review Focus 5: 브리지 재시작 · 재접속 뒤 마감 단계와 실사 저장 상태를 DB에서 되살린다
    products = seeded["products"]
    cid = _counting_close(client, conn, seeded)
    items = [{"product_id": products["mentos"], "counted_qty": 0},
             {"product_id": products["choco_bar"], "counted_qty": 17, "reason": "DAMAGE_FOUND",
              "note": "찌그러짐"}]
    assert _close(client, seeded, f"/{cid}/counts", "put", items=items).status_code == 202
    before = client.get("/api/snapshot", params={"view": "admin"}).json()
    assert before["work_state"]["close"]["phase"] == "COUNTING"
    assert before["close_counts"] == [
        {"product_id": products["mentos"], "counted": True, "counted_qty": 0, "has_diff": True,
         "reason": None, "note": None},
        {"product_id": products["choco_bar"], "counted": True, "counted_qty": 17, "has_diff": True,
         "reason": "DAMAGE_FOUND", "note": "찌그러짐"}]
    # 새로 켠 앱(브리지 재시작): 메모리 상자는 비었어도 스냅샷은 DB에서 같은 값
    fresh = _make_client(pool, "NORMAL")
    c2 = next(fresh)
    try:
        after = c2.get("/api/snapshot", params={"view": "admin"}).json()
        assert after["work_state"]["close"] == before["work_state"]["close"]
        assert after["close_counts"] == before["close_counts"]
        with c2.websocket_connect("/ws/admin") as wa:
            first = recv(wa)["data"]
            assert first["work_state"]["close"] == before["work_state"]["close"]
            assert first["close_counts"] == before["close_counts"]
        # 켜질 때 상자도 DB에서 채운다(다음 work_state가 null로 되돌리지 않게)
        deadline = time.monotonic() + WAIT
        while c2.app.state.close.latest() != before["work_state"]["close"]:
            assert time.monotonic() < deadline, c2.app.state.close.latest()
            time.sleep(0.05)
    finally:
        fresh.close()


def test_stock_close_notify_pushes_work_state(client, conn, seeded):
    # API를 거치지 않은 마감 변경도 stock_close 알림(순번 없음)으로 work_state를 다시 보낸다
    from service_bridge.core.close import start_close
    admin = seeded["accounts"]["admin"]
    with client.websocket_connect("/ws/admin") as wa:
        recv(wa)
        cid = start_close(conn, admin, str(uuid.uuid4()), switching=False).close_id
        c = _close_state(wa, _phase("WAIT_HOLD"))
        assert c["close_id"] == cid
        _ack_ago(conn, cid, 11)
        _close_state(wa, _phase("WAITING"))


def test_close_ticker_rechecks_settling(client, conn, seeded):
    # 정지 반영 10초가 지나는 것은 DB 사건이 없다: 1초 주기가 WAIT_HOLD · WAITING일 때 다시 읽는다
    with client.websocket_connect("/ws/admin") as wa:
        recv(wa)
        cid = _close(client, seeded).json()["close_id"]
        _ack_ago(conn, cid, 8.5)
        c = _close_state(wa, _phase("WAITING"))
        assert c["blockers"] == ["HOLD_SETTLING"]
        c = _close_state(wa, lambda c: c is not None and c["blockers"] == [], timeout=5)
        assert c["phase"] == "WAITING"


def test_work_state_omits_close_before_first_read(pool, seeded):
    # R-02: 첫 DB 읽기 전의 "아직 모름"은 close:null(마감 한 번도 없음)로 나가면 안 된다 - 칸을 뺀다
    from service_bridge.web import app as web_app
    gen = _make_client(pool, "NORMAL")
    c = next(gen)
    try:
        box = c.app.state.close
        assert "close" in c.get("/api/snapshot", params={"view": "admin"}).json()["work_state"]
        with c.websocket_connect("/ws/admin") as wa:
            recv(wa)
            deadline = time.monotonic() + WAIT   # 켜질 때의 첫 읽기가 끝나기를 기다린 뒤
            while box.latest() is web_app._UNKNOWN:
                assert time.monotonic() < deadline
                time.sleep(0.05)
            # 첫 읽기 전 상태로 되돌리고 central 변화로 work_state를 밀어 낸다
            box.put(web_app._UNKNOWN)
            c.app.state.central.put("RUNNING")
            m = recv_until(wa, "work_state")
            assert "close" not in m["data"]
            # 읽은 뒤에는 칸이 있다(마감이 한 번도 없으면 null)
            box.put(None)
            m = recv_until(wa, "work_state")
            assert m["data"]["close"] is None
    finally:
        gen.close()


# ---- TM-04 웹: 모드는 쥐개에서, 요청 하나는 한 묶음, 리스너 슬롯 · 화면 다시 연결 ----
def recv_close(ws, timeout=WAIT):
    """닫힘이 올 때까지 받는다(그 사이 메시지는 버림). 닫힘 코드를 돌려준다."""
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise AssertionError("닫힘이 오지 않음")
        msg = recv_raw(ws, left)
        if msg["type"] == "websocket.close":
            return msg["code"]


def _switch_to_test(client):
    """④의 웹 몫을 시험 스레드(= 다른 스레드)에서: 옛 리스너 멈춤 → 묶음 바꿈 → 새 리스너 → 화면 끊기."""
    port = client.app.state.web_switch
    port.stop_listener()
    client.holder.swap("TEST", client.bundle2)
    port.start_listener(client.bundle2.dsn)
    port.reset_screens()


def _orders_count(c) -> int:
    return c.execute("SELECT count(*) FROM orders").fetchone()[0]


def test_mode_follows_holder(client2, seeded, seeded2):
    acc = seeded["accounts"]["tester"]
    with client2.websocket_connect("/ws/admin") as wa, \
            client2.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        assert recv(wa)["data"]["work_state"]["system_mode"] == "NORMAL"
        recv(wc)
        client2.holder.swap("TEST", client2.bundle2)
        # 같은 앱이 묶음을 바꾼 뒤의 요청은 TEST: 고객 주문은 점검 중
        r = _post(client2, _body(seeded))
        assert r.status_code == 503 and r.json()["code"] == "MAINTENANCE"
        assert client2.wake.count == 0
        # 열린 화면: 관리자 work_state.system_mode TEST, 고객 customer_notice MAINTENANCE
        assert recv_until(wa, "work_state")["data"]["system_mode"] == "TEST"
        assert recv_until(wc, "customer_notice")["data"] == {"kind": "MAINTENANCE",
                                                            "message": "점검 중"}
    # 새로 붙는 화면 · REST 스냅샷도 TEST
    with client2.websocket_connect("/ws/admin") as wa:
        assert recv(wa)["data"]["work_state"]["system_mode"] == "TEST"
    snap = client2.get("/api/snapshot", params={"view": "customer", "account_id": acc}).json()
    assert snap["notice"]["kind"] == "MAINTENANCE"


def test_request_pinned_across_swap(client2, seeded, seeded2, conn, conn2, monkeypatch):
    # Review Focus 1: 계정 확인 도중 묶음이 바뀌어도 그 요청은 처음 읽은 DB에서 끝까지 (P7)
    from service_bridge.web import app as web_app
    real = web_app.account_exists
    swapped = []

    def swap_inside(c, account_id):
        ok = real(c, account_id)
        if not swapped:
            client2.holder.swap("TEST", client2.bundle2)
            swapped.append(True)
        return ok

    monkeypatch.setattr(web_app, "account_exists", swap_inside)
    r = _post(client2, _body(seeded))
    assert swapped and r.status_code == 202, r.json()
    assert _orders_count(conn) == 1
    assert _orders_count(conn2) == 0
    # 바꾼 뒤 새 요청은 TEST
    assert _post(client2, _body(seeded)).json()["code"] == "MAINTENANCE"


def _listen_pids(c) -> set[int]:
    return {r[0] for r in c.execute(
        "SELECT pid FROM pg_stat_activity WHERE datname = current_database() "
        "AND query LIKE 'LISTEN%%'").fetchall()}


def test_listener_moves_and_screens_reconnect(client2, seeded, seeded2, conn, conn2):
    app = client2.app
    mentos = seeded["products"]["mentos"]
    # 둘째 DB만 재고가 다르다: 다시 붙은 첫 스냅샷이 어느 DB 것인지 가른다
    conn2.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                  "VALUES (%s, 'INBOUND', 5, 'REGULAR')", (mentos,))
    old = app.state.listener_pid
    assert old in _listen_pids(conn)
    with client2.websocket_connect("/ws/admin") as wa:
        recv(wa)
        _switch_to_test(client2)
        new = _wait_listener(app, old)
        assert recv_close(wa) == 1001        # 열린 관리자 화면을 끊음
    # 새 리스너는 둘째 DB에, 옛 리스너는 첫 DB에서 사라짐
    assert new in _listen_pids(conn2)
    deadline = time.monotonic() + WAIT
    while old in _listen_pids(conn):
        assert time.monotonic() < deadline, "옛 LISTEN 연결이 남음"
        time.sleep(0.05)
    with client2.websocket_connect("/ws/admin") as wa:
        first = recv(wa)["data"]
        assert first["work_state"]["system_mode"] == "TEST"
        qty = {i["product_id"]: i["stock_qty"] for i in first["stock"]["items"]}
        assert qty[mentos] == 25
        # 새 리스너로 둘째 DB 알림이 온다(stock_close 알림 → 마감 상태 다시 읽기 → work_state)
        from service_bridge.core.close import start_close
        cid = start_close(conn2, seeded["accounts"]["admin"], str(uuid.uuid4()),
                          switching=False).close_id
        m = recv_until(wa, "work_state", timeout=5)
        while m["data"].get("close") is None or m["data"]["close"]["close_id"] != cid:
            m = recv_until(wa, "work_state", timeout=5)


def test_customer_unknown_in_new_db_gets_4404(client2, seeded, seeded2, conn):
    # 복제 뒤 첫 DB에만 생긴 고객: 전환 뒤 다시 붙으면 모르는 계정(4404)
    only_normal = conn.execute(
        "INSERT INTO account (login_id, password_hash, role, name) "
        "VALUES ('only_normal', 'x', 'USER', 'only_normal') RETURNING account_id").fetchone()[0]
    path = f"/ws/customer?account_id={only_normal}"
    with client2.websocket_connect(path) as wc:
        assert recv(wc)["type"] == "snapshot"
        _switch_to_test(client2)
        assert recv_close(wc) == 1001
    with client2.websocket_connect(path) as wc:
        assert recv_close(wc) == 4404


def test_customer_first_snapshot_uses_checked_bundle(client2, seeded, seeded2, monkeypatch):
    # Task 4 검토 W1: 계정 확인과 첫 스냅샷이 같은 묶음 값 하나를 쓴다(확인 뒤 묶음이 바뀌어도 첫 스냅샷은 그 DB)
    from service_bridge.web import app as web_app
    real = web_app.account_exists
    swapped = []

    def swap_after_check(c, account_id):
        ok = real(c, account_id)
        if not swapped:
            client2.holder.swap("TEST", client2.bundle2)
            swapped.append(True)
        return ok

    monkeypatch.setattr(web_app, "account_exists", swap_after_check)
    acc = seeded["accounts"]["tester"]
    with client2.websocket_connect(f"/ws/customer?account_id={acc}") as wc:
        first = recv(wc)
        assert swapped and first["type"] == "snapshot"
        assert first["data"]["notice"] is None      # 확인한 NORMAL 묶음(RUN)의 첫 스냅샷


def test_start_listener_refused_while_shutting_down(pool, seeded):
    # Task 4 검토 W2: 끝내는 중(lifespan finally)에 늦게 도는 새 리스너 켜기는 거절한다
    import concurrent.futures

    from service_bridge.web import app as web_app
    from service_bridge.web.listener import ListenerSlot
    starts: list[str] = []
    late: dict = {}

    class Slot(ListenerSlot):
        def start(self, dsn):
            starts.append(dsn)
            super().start(dsn)

        async def stop(self, timeout=2.0):
            coro = late.pop("coro", None)
            if coro is not None:   # 끝내는 중: 그 전에 넘겨진 켜기가 이제야 돈다
                try:
                    await coro
                except RuntimeError as e:
                    late["error"] = e
            await super().stop(timeout)

    real_slot = web_app.ListenerSlot
    web_app.ListenerSlot = Slot
    try:
        gen = _make_client(pool, "NORMAL")
        c = next(gen)
    finally:
        web_app.ListenerSlot = real_slot
    port = c.app.state.web_switch
    port.stop_listener()   # 전환처럼 옛 리스너를 먼저 멈춤
    # 이벤트 루프에 넘겼지만 아직 돌지 않은 켜기를 흉내: 코루틴을 붙잡아 둔다
    real = asyncio.run_coroutine_threadsafe

    def hold(coro, _loop):
        late["coro"] = coro
        f = concurrent.futures.Future()
        f.set_result(None)
        return f
    asyncio.run_coroutine_threadsafe = hold
    try:
        port.start_listener(pool.conninfo)
    finally:
        asyncio.run_coroutine_threadsafe = real
    with pytest.raises(StopIteration):
        next(gen)          # TestClient 끝 → lifespan finally
    assert isinstance(late.get("error"), RuntimeError)
    assert starts == [pool.conninfo]   # 켤 때 한 번뿐


# ---- POST /api/admin/system_mode · .../cancel (7회차 C-15 TM-01 · TM-05, 명세 3.1) ----
UNREACHABLE = "postgresql://postgres:x@127.0.0.1:1/none"


def _dev(conn) -> int:
    """DEV 계정 하나(seed에는 없음). 같은 순서로 넣으면 두 DB에서 번호가 같다."""
    return conn.execute(
        "INSERT INTO account (login_id, password_hash, role, name) "
        "VALUES ('dev', 'x', 'DEV', 'dev') RETURNING account_id").fetchone()[0]


def _sysmode(client, account_id, mode="TEST", key=None, raw=None):
    body = raw if raw is not None else {"account_id": account_id, "mode": mode}
    headers = {} if key == "" else {"Idempotency-Key": key or str(uuid.uuid4())}
    return client.post("/api/admin/system_mode", json=body, headers=headers)


def _sw_cancel(client, account_id, key=None, raw=None):
    body = raw if raw is not None else {"account_id": account_id}
    headers = {} if key == "" else {"Idempotency-Key": key or str(uuid.uuid4())}
    return client.post("/api/admin/system_mode/cancel", json=body, headers=headers)


def _code(r):
    return r.status_code, r.json()["code"]


def _run_state(c) -> str:
    return c.execute("SELECT run_mode FROM run_state WHERE id = 1").fetchone()[0]


WAITING_VIEW = {"phase": "WAITING", "from": "NORMAL", "to": "TEST", "blocking": [],
                "paused_applied": False, "cancellable": True, "missing": []}


def test_system_mode_responses(client2, conn, seeded):
    sw = client2.app.state.switcher
    dev, admin, user = _dev(conn), seeded["accounts"]["admin"], seeded["accounts"]["tester"]
    # 400: 키 없음 · UUID 아님 · 모드 · 본문 모양
    for r in (_sysmode(client2, dev, key=""), _sysmode(client2, dev, key="abc"),
              _sysmode(client2, dev, mode="test"), _sysmode(client2, dev, mode="STOP"),
              _sysmode(client2, dev, raw={"account_id": dev}),
              _sysmode(client2, dev, raw={"account_id": dev, "mode": "TEST", "x": 1})):
        assert _code(r) == (400, "BAD_REQUEST")
    assert _code(_sysmode(client2, 999999)) == (404, "UNKNOWN_ACCOUNT")
    assert _code(_sysmode(client2, user)) == (403, "NOT_ADMIN")
    assert _code(_sysmode(client2, user, mode="NORMAL")) == (403, "NOT_ADMIN")
    # 같은 모드는 NOT_DEV보다 먼저 202 changed false(Ruling F11)
    r = _sysmode(client2, admin, mode="NORMAL")
    assert (r.status_code, r.json()) == (202, {"system_mode": "NORMAL", "switching": None,
                                                "changed": False})
    assert _code(_sysmode(client2, admin, mode="TEST")) == (403, "NOT_DEV")
    assert sw.current() is None and _run_state(conn) == "RUN"
    # DEV가 시험 모드로: 202 changed true, 출발 DB 정지, ②에서 기다림
    key = str(uuid.uuid4())
    r = _sysmode(client2, dev, key=key)
    assert (r.status_code, r.json()) == (202, {"system_mode": "NORMAL", "switching": WAITING_VIEW,
                                                "changed": True})
    assert _run_state(conn) == "PAUSE" and sw.current().phase == "WAITING"
    # 같은 키는 처음 답
    again = _sysmode(client2, dev, key=key)
    assert (again.status_code, again.json()) == (202, r.json())
    # 전환 중: 새 요청은 어느 방향이든 409 MODE_SWITCHING, 같은 키 · 다른 본문은 충돌
    assert _code(_sysmode(client2, dev)) == (409, "MODE_SWITCHING")
    assert _code(_sysmode(client2, admin, mode="NORMAL")) == (409, "MODE_SWITCHING")
    assert _code(_sysmode(client2, dev, mode="NORMAL", key=key)) == (409, "IDEMPOTENCY_CONFLICT")
    assert sw.current().request_id == key
    # 취소 뒤 취소된 전환의 키로 다시 오면 충돌(Task 5 검토 S1)
    assert _sw_cancel(client2, admin).status_code == 202
    assert _code(_sysmode(client2, dev, key=key)) == (409, "IDEMPOTENCY_CONFLICT")
    # 마감 중이면 409 CLOSING
    close = client2.post("/api/admin/close", json={"account_id": admin},
                         headers={"Idempotency-Key": str(uuid.uuid4())})
    assert close.status_code == 202, close.json()
    assert _code(_sysmode(client2, dev)) == (409, "CLOSING")
    assert sw.current() is None


def test_system_mode_same_mode_before_not_dev_in_test_mode(client2, conn, seeded, seeded2):
    # 시험 모드에서 ADMIN이 TEST를 보내면 403 NOT_DEV가 아니라 202 changed false(Ruling F11, 검사 순서)
    client2.holder.swap("TEST", client2.bundle2)
    r = _sysmode(client2, seeded["accounts"]["admin"], mode="TEST")
    assert (r.status_code, r.json()) == (202, {"system_mode": "TEST", "switching": None,
                                                "changed": False})
    assert client2.app.state.switcher.current() is None


@pytest.mark.parametrize("which,reason", [("none", "NO_TEST_DB"), ("unreachable", "TEST_DB_UNREACHABLE"),
                                          ("same", "SAME_DB")])
def test_system_mode_unavailable(pool, conn, seeded, which, reason):
    dsns = {"none": {"NORMAL": pool.conninfo},
            "unreachable": {"NORMAL": pool.conninfo, "TEST": UNREACHABLE},
            "same": {"NORMAL": pool.conninfo, "TEST": pool.conninfo}}[which]
    holder = DbHolder.fixed(pool, pool, pool.conninfo, mode="NORMAL", dsns=dsns)
    dev = _dev(conn)
    for c in _make_client(pool, "NORMAL", holder=holder):
        r = _sysmode(c, dev)
        assert _code(r) == (409, "SWITCH_UNAVAILABLE") and r.json()["detail"] == {"reason": reason}
        assert c.app.state.switcher.current() is None and _run_state(conn) == "RUN"


def test_system_mode_busy_503(client2, conn, conn_factory, seeded):
    dev = _dev(conn)
    other = conn_factory()
    with other.transaction():
        other.execute("SELECT pg_advisory_xact_lock(7001)")   # 마감 잠금을 다른 연결이 쥠
        r = _sysmode(client2, dev)
        assert _code(r) == (503, "BUSY") and r.headers["Retry-After"] == "1"
    assert client2.app.state.switcher.current() is None and _run_state(conn) == "RUN"


def test_cancel_responses(client2, conn, seeded):
    sw = client2.app.state.switcher
    dev, admin, user = _dev(conn), seeded["accounts"]["admin"], seeded["accounts"]["tester"]
    for r in (_sw_cancel(client2, admin, key=""), _sw_cancel(client2, admin, key="abc"),
              _sw_cancel(client2, admin, raw={"account_id": admin, "x": 1})):
        assert _code(r) == (400, "BAD_REQUEST")
    assert _code(_sw_cancel(client2, 999999)) == (404, "UNKNOWN_ACCOUNT")
    assert _code(_sw_cancel(client2, user)) == (403, "NOT_ADMIN")
    assert _code(_sw_cancel(client2, admin)) == (409, "NOT_SWITCHING")
    key = str(uuid.uuid4())
    assert _sysmode(client2, dev, key=key).status_code == 202
    assert _code(_sw_cancel(client2, admin, key=key)) == (409, "IDEMPOTENCY_CONFLICT")
    # ②에서 취소: ADMIN도 받음. 출발 모드 그대로, 작업 모드는 정지 그대로
    ck = str(uuid.uuid4())
    r = _sw_cancel(client2, admin, key=ck)
    assert (r.status_code, r.json()) == (202, {"system_mode": "NORMAL", "switching": None,
                                                "canceled": True})
    assert sw.current() is None and _run_state(conn) == "PAUSE"
    again = _sw_cancel(client2, admin, key=ck)
    assert (again.status_code, again.json()) == (202, r.json())
    assert _code(_sw_cancel(client2, dev, key=ck)) == (409, "IDEMPOTENCY_CONFLICT")
    # ② 밖(넘어간 뒤)은 409 NOT_CANCELLABLE
    assert _sysmode(client2, dev).status_code == 202
    sw._ports.pause_applied = lambda: True
    sw._do_switch = lambda: None          # ④는 이 시험 밖(test_mode_switch)
    sw.step()
    assert sw.current().phase == "SWITCHING"
    assert _code(_sw_cancel(client2, admin)) == (409, "NOT_CANCELLABLE")


def test_run_mode_during_switch(client2, conn, seeded):
    dev = _dev(conn)
    assert _sysmode(client2, dev).status_code == 202
    assert _code(_run(client2, seeded, mode="RUN")) == (409, "MODE_SWITCHING")
    r = _run(client2, seeded, mode="PAUSE")
    assert r.status_code == 202 and r.json()["changed"] is False
    assert _sw_cancel(client2, dev).status_code == 202
    r = _run(client2, seeded, mode="RUN")
    assert (r.status_code, r.json()["changed"]) == (202, True)


def test_close_during_switch_and_in_test_mode(client2, conn, seeded, seeded2):
    dev, admin = _dev(conn), seeded["accounts"]["admin"]

    def close():
        return client2.post("/api/admin/close", json={"account_id": admin},
                            headers={"Idempotency-Key": str(uuid.uuid4())})
    assert _sysmode(client2, dev).status_code == 202
    r = close()
    assert _code(r) == (409, "CLOSE_BLOCKED")
    assert r.json()["detail"] == {"reasons": [{"code": "MODE_SWITCHING"}]}
    assert _sw_cancel(client2, admin).status_code == 202
    # 시험 모드에서 정상으로 가는 중: 시험 모드 거절이 먼저
    client2.holder.swap("TEST", client2.bundle2)
    assert _sysmode(client2, admin, mode="NORMAL").status_code == 202
    assert client2.app.state.switcher.current().from_mode == "TEST"
    assert _code(close()) == (409, "TEST_MODE")


def test_work_state_switch_in_snapshot_and_ticker(client2, conn, seeded):
    dev = _dev(conn)
    with client2.websocket_connect("/ws/admin") as wa:
        assert recv(wa)["data"]["work_state"]["switch"] is None
        assert _sysmode(client2, dev).status_code == 202
        # 전환 상태가 바뀌면(전환기 version) work_state를 다시 보낸다
        m = recv_until(wa, "work_state")
        while m["data"].get("switch") is None:
            m = recv_until(wa, "work_state")
        assert m["data"]["switch"] == WAITING_VIEW
        # 새로 붙는 화면 · REST 스냅샷도 전환 상태를 싣는다
        with client2.websocket_connect("/ws/admin") as wb:
            assert recv(wb)["data"]["work_state"]["switch"] == WAITING_VIEW
        rest = client2.get("/api/snapshot", params={"view": "admin"}).json()
        assert rest["work_state"]["switch"] == WAITING_VIEW
        # 취소 뒤 switch null
        assert _sw_cancel(client2, dev).status_code == 202
        m = recv_until(wa, "work_state")
        while m["data"]["switch"] is not None:
            m = recv_until(wa, "work_state")


# ---- 시험 API: 강제 입력 · 충전 끝내기 (7회차 C-15 TM-13, 명세 3.1) ----
FORCE = {"robot_id": "pode1", "kind": "STATE", "key": "ERROR", "value": "시험 사유"}
TEST_ACTIONS = "('FORCE_CONDITION', 'FORCE_STATE', 'FORCE_CLEAR', 'CHARGE_END')"


def _test_api(c, path, account_id, idem=None, raw=None, **body):
    """idem: Idempotency-Key(""이면 보내지 않음). 본문 칸 key와 이름이 겹치지 않게 따로 둠."""
    payload = raw if raw is not None else {"account_id": account_id, **body}
    headers = {} if idem == "" else {"Idempotency-Key": idem or str(uuid.uuid4())}
    return c.post(f"/api/admin/test/{path}", json=payload, headers=headers)


def _test_rows(c) -> list[str]:
    return [r[0] for r in c.execute(
        f"SELECT action FROM admin_action WHERE action IN {TEST_ACTIONS} ORDER BY action_id")]


def test_test_api_gates(client, client_test_mode, client2, conn, conn2, seeded, seeded2):
    dev, admin, user = _dev(conn), seeded["accounts"]["admin"], seeded["accounts"]["tester"]
    # 정상 모드: 시험 API가 없는 것과 같음. 키 · 본문 · 계정보다 먼저 404 UNKNOWN_COMMAND
    for path, command, body in (("force", "force_input", FORCE),
                                ("charge_end", "charge_end", {"robot_id": "pode1"})):
        for r in (_test_api(client, path, dev, **body),
                  _test_api(client, path, dev, idem="", raw={"x": 1})):
            assert _code(r) == (404, "UNKNOWN_COMMAND")
            assert r.json()["detail"] == {"command": command}
    c = client_test_mode
    # 400: 키 없음 · UUID 아님 · 칸 빠짐 · 모르는 칸 · 글이 아닌 값
    for r in (_test_api(c, "force", dev, idem="", **FORCE),
              _test_api(c, "force", dev, idem="abc", **FORCE),
              _test_api(c, "force", dev, raw={"account_id": dev, "robot_id": "pode1"}),
              _test_api(c, "force", dev, **FORCE, x=1),
              _test_api(c, "force", dev, **{**FORCE, "value": 3}),
              _test_api(c, "charge_end", dev, idem="", robot_id="pode1"),
              _test_api(c, "charge_end", dev, robot_id="pode1", kind="STATE")):
        assert _code(r) == (400, "BAD_REQUEST")
    assert _code(_test_api(c, "force", 999999, **FORCE)) == (404, "UNKNOWN_ACCOUNT")
    assert _code(_test_api(c, "force", user, **FORCE)) == (403, "NOT_ADMIN")
    assert _code(_test_api(c, "force", admin, **FORCE)) == (403, "NOT_DEV")
    assert _code(_test_api(c, "charge_end", admin, robot_id="pode1")) == (403, "NOT_DEV")
    # 표 밖은 400 {robot_id, kind, key}, 로봇 이름이 아니면 404
    r = _test_api(c, "force", dev, robot_id="pode1", kind="CONDITION", key="nav_fail", value="0")
    assert _code(r) == (400, "BAD_REQUEST")
    assert r.json()["detail"] == {"robot_id": "pode1", "kind": "CONDITION", "key": "nav_fail"}
    assert _code(_test_api(c, "force", dev, robot_id="arm_ship", kind="STATE", key="ERROR")) == \
        (400, "BAD_REQUEST")
    assert _code(_test_api(c, "force", dev, robot_id="pode9", kind="CLEAR")) == (404, "UNKNOWN_ROBOT")
    assert _code(_test_api(c, "charge_end", dev, robot_id="arm_ship")) == (404, "UNKNOWN_ROBOT")
    assert _test_rows(conn) == [] and c.wake_cmd.count == 0
    # 202: 관리 명령과 같은 모양. 새 줄만 깨움, 같은 키 · 같은 본문은 처음 답, 다른 값은 409
    key = str(uuid.uuid4())
    r = _test_api(c, "force", dev, idem=key, **FORCE)
    assert (r.status_code, r.json()) == (202, {"request_id": key, "command": "force_input",
                                                "target": "pode1", "result": "SENT", "reason": "",
                                                "final_result": None})
    assert c.wake_cmd.count == 1
    again = _test_api(c, "force", dev, idem=key, **FORCE)
    assert (again.status_code, again.json()) == (202, r.json()) and c.wake_cmd.count == 1
    assert _code(_test_api(c, "force", dev, idem=key, **{**FORCE, "value": "다른 사유"})) == \
        (409, "IDEMPOTENCY_CONFLICT")
    # CLEAR는 key · value를 비워 보냄(칸 생략 = 빈 값)
    assert _test_api(c, "force", dev, robot_id="pode1", kind="CLEAR").status_code == 202
    ck = str(uuid.uuid4())
    r = _test_api(c, "charge_end", dev, idem=ck, robot_id="pode2")
    assert (r.status_code, r.json()["command"], r.json()["target"]) == (202, "charge_end", "pode2")
    got = c.get(f"/api/admin/commands/{ck}").json()
    assert (got["command"], got["target"], got["trip_status"]) == ("charge_end", "pode2", None)
    assert _test_rows(conn) == ["FORCE_STATE", "FORCE_CLEAR", "CHARGE_END"]
    assert c.wake_cmd.count == 3
    # 전환 중(시험 → 정상): 409 MODE_SWITCHING, 아무것도 쓰지 않음
    assert _dev(conn2) == dev
    client2.holder.swap("TEST", client2.bundle2)
    assert _sysmode(client2, admin, mode="NORMAL").status_code == 202
    assert _code(_test_api(client2, "force", dev, **FORCE)) == (409, "MODE_SWITCHING")
    assert _code(_test_api(client2, "charge_end", dev, robot_id="pode1")) == (409, "MODE_SWITCHING")
    assert _test_rows(conn2) == [] and client2.wake_cmd.count == 0


def test_general_command_path_refuses_test_names(client_test_mode, conn, seeded):
    dev = _dev(conn)
    for command in ("force_input", "charge_end"):
        r = client_test_mode.post(f"/api/admin/commands/{command}",
                                  json={"account_id": dev, "robot_id": "pode1"},
                                  headers={"Idempotency-Key": str(uuid.uuid4())})
        assert _code(r) == (404, "UNKNOWN_COMMAND")
        assert r.json()["detail"] == {"command": command}
    assert _test_rows(conn) == [] and client_test_mode.wake_cmd.count == 0


def test_test_api_replay_is_answered_during_switch(client2, conn, conn2, seeded, seeded2):
    """같은 키 다시 보냄은 전환 중 409 MODE_SWITCHING보다 먼저 처음 답(IR-50)."""
    dev, admin = _dev(conn), seeded["accounts"]["admin"]
    assert _dev(conn2) == dev
    client2.holder.swap("TEST", client2.bundle2)
    key, ck = str(uuid.uuid4()), str(uuid.uuid4())
    first = _test_api(client2, "force", dev, idem=key, **FORCE)
    charge = _test_api(client2, "charge_end", dev, idem=ck, robot_id="pode2")
    assert (first.status_code, charge.status_code) == (202, 202)
    assert client2.wake_cmd.count == 2
    assert _sysmode(client2, admin, mode="NORMAL").status_code == 202
    assert client2.app.state.switcher.is_switching()
    again = _test_api(client2, "force", dev, idem=key, **FORCE)
    assert (again.status_code, again.json()) == (202, first.json())
    again = _test_api(client2, "charge_end", dev, idem=ck, robot_id="pode2")
    assert (again.status_code, again.json()) == (202, charge.json())
    assert _code(_test_api(client2, "force", dev, idem=key, **{**FORCE, "value": "다른 사유"})) == \
        (409, "IDEMPOTENCY_CONFLICT")
    assert _code(_test_api(client2, "force", dev, **FORCE)) == (409, "MODE_SWITCHING")
    assert _test_rows(conn2) == ["FORCE_STATE", "CHARGE_END"] and client2.wake_cmd.count == 2


# ---- 비상정지 (7회차 ES-04, 웹 층) ----
def test_run_mode_run_rejected_while_estop(client, seeded):
    client.estop.put(EStopView(True, "ADMIN", (10, 0)))
    r = _run(client, seeded, mode="RUN")
    assert r.status_code == 409 and r.json()["code"] == "ESTOP" and r.json()["detail"] == {"estop": "ACTIVE"}


def test_run_mode_run_rejected_while_unknown(pool, seeded):
    for c in _make_client(pool, "NORMAL", estop=EStopState()):   # 값 모름
        r = _run(c, seeded, mode="RUN")
        assert (r.status_code, r.json()["detail"]) == (409, {"estop": "UNKNOWN"})


def test_estop_release_command(client, conn, seeded):
    client.estop.put(EStopView(True, "ADMIN", (11, 5)))
    r = _cmd(client, seeded, "estop_release")
    assert r.status_code == 202 and r.json()["target"] == "" and client.wake_cmd.count == 1
    g = client.get(f"/api/admin/commands/{r.json()['request_id']}")
    assert g.status_code == 200 and g.json()["target"] == "" and g.json()["trip_status"] is None
    client.estop.put(EStopView(False, "ADMIN", (12, 0)))
    r2 = _cmd(client, seeded, "estop_release")
    assert (r2.status_code, r2.json()["code"]) == (409, "NOT_ESTOP")


@pytest.mark.parametrize("extra", [{"robot_id": "pode1"}, {"trip_id": None}, {"via": "button"},
                                   {"confirm": {}}])
def test_estop_release_takes_account_only(client, seeded, extra):
    client.estop.put(EStopView(True, "ADMIN", (14, 0)))
    r = _cmd(client, seeded, "estop_release", **extra)
    assert (r.status_code, r.json()["code"]) == (400, "BAD_REQUEST")


def test_snapshot_has_estop_url_and_state(client, seeded):
    d = client.get("/api/snapshot", params={"view": "admin"}).json()
    assert d["estop_url"] == "http://localhost:8100/estop"
    assert d["work_state"]["estop"] == ESTOP_OFF_BODY


def test_estop_change_sends_work_state(client, seeded):
    with client.websocket_connect("/ws/admin") as wa:
        recv(wa)
        t = threading.Thread(target=client.estop.put, args=(EStopView(True, "TABLET", (13, 0)),))
        t.start()
        t.join(2)
        m = recv_until(wa, "work_state")
        assert m["data"]["estop"] == {"active": True, "source": "TABLET",
                                      "stamp": {"sec": 13, "nanosec": 0}}


@pytest.mark.parametrize("active,want", [(False, "RUN"), (True, "PAUSE")])
def test_close_cancel_run_mode_follows_estop(client, seeded, active, want):
    # estop.get(EStopView)가 아니라 estop.active를 넘겼는지: 정지 없음이면 시작 전 값(RUN)으로 돌아간다
    cid = _close(client, seeded).json()["close_id"]
    client.estop.put(EStopView(active, "ADMIN", (20, 0)))
    r = _close(client, seeded, f"/{cid}/cancel")
    assert r.status_code == 202 and r.json()["run_mode"] == want


@pytest.mark.parametrize("active,want", [(False, "RUN"), (True, "PAUSE")])
def test_close_confirm_run_mode_follows_estop(client, conn, seeded, active, want):
    cid = _counting_close(client, conn, seeded)
    books = dict(conn.execute("SELECT product_id, stock_qty FROM product").fetchall())
    items = [{"product_id": pid, "counted_qty": books[pid]} for pid in seeded["products"].values()]
    r = _close(client, seeded, f"/{cid}/counts", "put", items=items)
    assert r.status_code == 202, r.json()
    client.estop.put(EStopView(active, "ADMIN", (21, 0)))
    r = _close(client, seeded, f"/{cid}/confirm", alerts=[])
    assert r.status_code == 202, r.json()
    assert r.json()["run_mode"] == want


# ---- 요청 줄 (C-3) ----
def _http_lines(cap):
    return [r.getMessage() for r in cap.records if r.name == "service_bridge.http"]


def test_request_line_for_get(client, seeded, log_of):
    with log_of("service_bridge.http", logging.INFO) as cap:
        r = client.get("/api/snapshot", params={"view": "customer",
                                                "account_id": seeded["accounts"]["tester"]})
    assert r.status_code == 200
    line, = _http_lines(cap)
    assert line.startswith("GET /api/snapshot 200 ")
    assert re.search(r"\d+\.\dms", line) and "key=" not in line


def test_request_line_for_post_has_uuid_key(client, conn, seeded, log_of):
    trip = _held(client, conn, seeded)
    k = str(uuid.uuid4())
    with log_of("service_bridge.http", logging.INFO) as cap:
        r = _cmd(client, seeded, key=k, trip_id=trip)
    assert r.status_code == 202
    line, = _http_lines(cap)
    assert "POST /api/admin/commands/force_partial 202 " in line
    assert line.endswith(f" key={k}")


def test_request_line_non_uuid_key_is_dash(client, conn, seeded, log_of):
    trip = _held(client, conn, seeded)
    with log_of("service_bridge.http", logging.INFO) as cap:
        r = _cmd(client, seeded, key="abc", trip_id=trip)
    assert r.status_code == 400
    line, = _http_lines(cap)
    assert " 400 " in line and line.endswith(" key=-")


def test_request_line_on_unhandled_error_is_500(client, monkeypatch, log_of):
    import service_bridge.web.app

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(service_bridge.web.app, "read_command", boom)
    with log_of("service_bridge.http", logging.INFO) as cap:
        r = TestClient(client.app, raise_server_exceptions=False).get(
            f"/api/admin/commands/{uuid.uuid4()}")
    assert r.status_code == 500
    line, = _http_lines(cap)
    assert "GET /api/admin/commands/" in line and " 500 " in line


# ---- RL 상품 준비 중: 마지막 일반 운반 건이 출고돼도 주문 상태 코드는 그대로라 사건이 안 나온다 ----
def test_ws_rl_wait_on_last_general_ship(client, pool, conn, seeded):
    p = seeded["products"]
    conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                 "VALUES (%s, 'INBOUND', 2, 'REGULAR')", (p["box_blue"],))
    conn.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', 7, 'b-test')")
    acc = seeded["accounts"]["tester"]
    body = _body(seeded, items=(("mentos", 1), ("box_blue", 1)))
    oid = _post(client, body).json()["order_id"]
    general = f"{oid}-1"

    def report(n, status, **kw):
        out = apply_report(pool, ReportIn(trip_id=general, epoch=7, n=n, status=status, reason="",
                                          robot_id="pode1", placed=kw.get("placed", {}), missing={}),
                           time.monotonic() + 5)
        assert out.accepted

    for n, st in ((1, "ASSIGNED"), (2, "FILLING")):
        report(n, st)
    report(3, "TRANSPORTING", placed={"mentos": 1})
    with client.websocket_connect(f"/ws/customer?account_id={acc}") as ws:
        recv(ws)
        drain(ws, 0.5)
        report(4, "SHIPPED", placed={"mentos": 1})
        got = [m for m in drain(ws, 1.0) if m["type"] == "order_changed"]
        assert [(m["data"]["order_id"], m["data"]["status_text"], m["data"]["rl_pickup"])
                for m in got] == [(oid, "RL 상품 준비 중", "WITH_GENERAL")]
    with client.websocket_connect(f"/ws/customer?account_id={acc}") as ws:
        o, = recv(ws)["data"]["orders"]
        assert (o["status_text"], o["rl_pickup"]) == ("RL 상품 준비 중", "WITH_GENERAL")
