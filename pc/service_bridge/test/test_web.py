"""웹: 주문 접수 API · 스냅샷 · WS · LISTEN 시험 (설계 5 · 7)."""
import asyncio
import json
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
from service_bridge.core.events import Outgoing  # noqa: E402
from service_bridge.core.run_mode import RunModeView  # noqa: E402
from service_bridge.core.snapshot import SERVICE_PAUSED_NOTICE, customer_notice  # noqa: E402
from service_bridge.web.app import create_app  # noqa: E402
from service_bridge.web.hub import Hub  # noqa: E402

WAIT = 3.0  # 메시지 하나를 기다리는 최대 시간(초)


class Wake:
    """wake_dispatch 가짜: 부른 횟수를 센다."""

    def __init__(self):
        self.count = 0

    def __call__(self):
        self.count += 1


def _make_client(pool, mode, with_run=True):
    wake = Wake()
    wake_cmd = Wake()
    wake_run = Wake()
    app = create_app(pool, pool.conninfo, mode, wake, wake_commands=wake_cmd,
                     wake_run_mode=wake_run)
    # 시험 틀은 RUN (브리지가 DB에서 RUN을 읽고 central이 받은 것으로 둔다, 설계 G5)
    if with_run:
        app.state.run_mode.put(RunModeView("RUN", True))
    with TestClient(app) as c:
        c.wake = wake
        c.wake_cmd = wake_cmd
        c.wake_run = wake_run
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
                                      "run_mode": "RUN", "run_mode_applied": True}
    assert [o["order_id"] for o in r.json()["orders"]] == [oid]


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
        assert set(m["data"]) == {"orders", "trips", "robots", "work_state", "stock", "alerts"}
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
                                           "run_mode": "RUN", "run_mode_applied": True}
        assert drain(ws, 0.2) == []  # 관리자에게는 customer_notice 없음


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
            assert set(a[0]) == {"product_id", "kind", "name", "stock_qty", "available_qty"}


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
                             "run_mode": "RUN", "run_mode_applied": True}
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


@pytest.mark.parametrize("case, status, code", [
    ("no_key", 400, "BAD_REQUEST"), ("not_uuid", 400, "BAD_REQUEST"),
    ("no_trip_id", 400, "BAD_REQUEST"), ("extra_field", 400, "BAD_REQUEST"),
    ("unknown_command", 404, "UNKNOWN_COMMAND"),
    ("unknown_account", 404, "UNKNOWN_ACCOUNT"), ("user_account", 403, "NOT_ADMIN"),
    ("unknown_trip", 404, "UNKNOWN_TRIP"), ("pode_for_fault_resolved", 404, "UNKNOWN_ROBOT"),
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
        command = "resume_arm"
    elif case == "unknown_account":
        body["account_id"] = 999999
    elif case == "user_account":
        body["account_id"] = seeded["accounts"]["tester"]
    elif case == "unknown_trip":
        body["trip_id"] = "T-nope"
    elif case == "pode_for_fault_resolved":
        command, body = "fault_resolved", {"account_id": admin, "robot_id": "pode2"}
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
    assert r.json() == {**posted, "trip_status": "HELD"}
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
                                      "run_mode": "RUN", "run_mode_applied": True}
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
