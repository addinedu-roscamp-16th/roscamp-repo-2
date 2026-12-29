"""고객 말 · 스냅샷 · 사건 나누기 시험."""
import datetime
import json

from service_bridge.core.customer import RL_WAIT_TEXT, STATUS_TEXT, status_text
from service_bridge.core.estop import UNKNOWN
from service_bridge.core.events import Outgoing, envelope, read_event, route
from service_bridge.core.intake import place_order
from service_bridge.core.run_mode import RunModeView
from service_bridge.core.snapshot import admin_snapshot, customer_snapshot, stock
from service_bridge.core.types import OrderLine, OrderRequest, PlaceOk
from service_bridge.tools.seed import KINDS

NINE = ["RECEIVED", "ASSIGNED", "FILLING", "FILLING_PAUSE", "TRANSPORTING",
        "SHIPPED", "PARTIAL", "HELD", "CANCELLED"]


def _place(conn, seeded, account, key, kind_qty=(("mentos", 1),)):
    items = tuple(OrderLine(seeded["products"][k], q) for k, q in kind_qty)
    res = place_order(conn, OrderRequest(seeded["accounts"][account], items), key)
    assert isinstance(res, PlaceOk)
    return res


# ---- 고객 말 ----
def test_status_text_covers_all_nine():
    assert set(STATUS_TEXT) == set(NINE)
    assert status_text("FILLING_PAUSE") == "준비 중"
    assert status_text("SHIPPED") == "출고 완료"


def test_status_text_rl_wait():
    assert RL_WAIT_TEXT == "RL 상품 준비 중"
    assert status_text("ASSIGNED", rl_wait=True) == RL_WAIT_TEXT
    assert status_text("ASSIGNED") == "준비 중"


def test_route_trip_terminal_rl_wait():
    d = {"trip_id": "O-1-1", "order_id": "O-1", "status": "SHIPPED"}
    out = route("trip_changed", 2, d, "T", rl_wait=(7, True))
    assert out == [
        Outgoing("admin", None, envelope("trip_changed", d, "T", 2)),
        Outgoing("customer", 7, envelope("order_changed", {
            "order_id": "O-1", "status_text": RL_WAIT_TEXT, "rl_pickup": "WITH_GENERAL"}, "T", 2))]
    assert route("trip_changed", 2, d, "T") == [
        Outgoing("admin", None, envelope("trip_changed", d, "T", 2))]


# ---- 나누기 ----
def test_route_order_changed():
    out = route("order_changed", 7, {"order_id": "O-1", "status": "FILLING", "account_id": 3}, "T")
    assert out == [
        Outgoing("admin", None, {"type": "order_changed", "seq": 7, "ts": "T",
                                 "data": {"order_id": "O-1", "status": "FILLING"}}),
        Outgoing("customer", 3, {"type": "order_changed", "seq": 7, "ts": "T",
                                 "data": {"order_id": "O-1", "status_text": "준비 중"}})]
    assert "account_id" not in str(out[0].message) + str(out[1].message)


def test_route_trip_changed_admin_only():
    d = {"trip_id": "T-1", "order_id": "O-1", "status": "RECEIVED", "robot_id": None, "items": []}
    assert route("trip_changed", 2, d, "T") == [
        Outgoing("admin", None, {"type": "trip_changed", "seq": 2, "ts": "T", "data": d})]


def test_route_alert_dropped():
    # 옛 사건 이름 alert는 더는 만들지 않는다. 알려 주지 않는 사건은 빈 목록
    assert route("alert", 1, {"id": "5", "status": "OPEN"}, "T") == []


def test_route_alert_events_admin_only():
    raised = {"alert_id": 5, "level": "WARN", "code": "X", "message": "m", "order_id": None, "trip_id": None,
              "robot_id": None, "product_id": None, "detail": None, "created_at": "2026-12-03T00:00:00+00:00"}
    assert route("alert_raised", 4, raised, "T") == [
        Outgoing("admin", None, {"type": "alert_raised", "seq": 4, "ts": "T", "data": raised})]
    resolved = {"alert_id": 5, "code": "X", "resolved_at": "2026-12-03T00:01:00+00:00"}
    assert route("alert_resolved", 5, resolved, "T") == [
        Outgoing("admin", None, {"type": "alert_resolved", "seq": 5, "ts": "T", "data": resolved})]


def test_envelope_omits_seq_when_none():
    assert envelope("snapshot", {"a": 1}, "T") == {"type": "snapshot", "ts": "T", "data": {"a": 1}}
    assert envelope("x", {}, "T", 0)["seq"] == 0


def test_read_event(conn, seeded):
    res = _place(conn, seeded, "tester", "k1")
    seq, = conn.execute("SELECT max(seq) FROM ws_event WHERE type='order_changed'").fetchone()
    t, data = read_event(conn, seq)
    assert t == "order_changed" and data["order_id"] == res.order_id
    assert data["account_id"] == seeded["accounts"]["tester"]
    assert read_event(conn, seq + 1000) is None


# ---- 스냅샷 ----
def test_stock_sorted(conn, seeded):
    s = stock(conn)
    assert [i["product_id"] for i in s["items"]] == sorted(seeded["products"].values())
    # 기존 상품 다섯 개는 20, RL 상품 box_blue는 입고하지 않아 0
    assert {i["kind"]: i["stock_qty"] for i in s["items"]} == {**{k: 20 for k in KINDS}, "box_blue": 0}
    # N-05: 상품 코드 · 이름을 같이 싣는다
    names = dict(conn.execute("SELECT product_id, name FROM product").fetchall())
    for i in s["items"]:
        assert set(i) == {"product_id", "kind", "name", "stock_qty", "available_qty", "handling"}
        assert seeded["products"][i["kind"]] == i["product_id"]
        assert i["name"] == names[i["product_id"]]


def test_snapshots_share_stock_shape(conn, seeded):
    """고객 · 관리자 스냅샷과 WS stock이 같은 모양 (N-05)."""
    acc = seeded["accounts"]["tester"]
    assert customer_snapshot(conn, acc, "NORMAL", "RUN")["stock"] == stock(conn)
    snap = admin_snapshot(conn, "NORMAL", [], "RUNNING", RunModeView("RUN", True))
    assert snap["stock"] == stock(conn)


def test_stock_available_qty(conn, seeded):
    """품목마다 가용(available_qty)을 더 싣는다. stock_qty는 DB 재고 그대로 (C-03 설계 4-3)."""
    _place(conn, seeded, "tester", "k1", (("mentos", 3),))
    acc = seeded["accounts"]["tester"]
    for s in (stock(conn), customer_snapshot(conn, acc, "NORMAL", "RUN")["stock"],
              admin_snapshot(conn, "NORMAL", [], "RUNNING", RunModeView("RUN", True))["stock"]):
        got = {i["kind"]: (i["stock_qty"], i["available_qty"]) for i in s["items"]}
        assert got["mentos"] == (20, 17)
        assert got["mygummy"] == (20, 20)


def test_customer_snapshot_only_own_orders(conn, seeded):
    mine = _place(conn, seeded, "tester", "k1")
    _place(conn, seeded, "tester2", "k2")
    snap = customer_snapshot(conn, seeded["accounts"]["tester"], "NORMAL", "RUN")
    assert [(o["order_id"], o["status_text"]) for o in snap["orders"]] == [(mine.order_id, "접수됨")]
    assert snap["notice"] is None
    assert "items" in snap["stock"]
    t = customer_snapshot(conn, seeded["accounts"]["tester"], "TEST", "RUN")
    assert t["notice"] == {"kind": "MAINTENANCE", "message": "점검 중"}


def test_customer_snapshot_order_items(conn, seeded):
    """주문 줄에 품목 · 접수 시각, 스냅샷에 최대 수량 (N-06 · N-08)."""
    p = seeded["products"]
    res = _place(conn, seeded, "tester", "k1", (("choco_bar", 2), ("mentos", 3)))
    snap = customer_snapshot(conn, seeded["accounts"]["tester"], "NORMAL", "RUN")
    o, = snap["orders"]
    assert set(o) == {"order_id", "status_text", "created_at", "items"}
    assert o["order_id"] == res.order_id
    assert o["items"] == sorted([{"product_id": p["mentos"], "qty": 3}, {"product_id": p["choco_bar"], "qty": 2}],
                                key=lambda i: i["product_id"])
    created, = conn.execute("SELECT created_at FROM orders WHERE order_id=%s",
                            (res.order_id,)).fetchone()
    assert datetime.datetime.fromisoformat(o["created_at"]) == created
    assert snap["limits"] == {"max_order_items": 8}
    conn.execute("UPDATE app_setting SET value = 6 WHERE key = 'max_order_items'")
    assert customer_snapshot(conn, seeded["accounts"]["tester"], "NORMAL", "RUN")["limits"] == {
        "max_order_items": 6}


def test_admin_snapshot_shape(conn, seeded):
    a = _place(conn, seeded, "tester", "k1", (("mentos", 3), ("choco_bar", 3)))
    _place(conn, seeded, "tester2", "k2")
    robots = [{"robot_id": "pode1"}]
    snap = admin_snapshot(conn, "NORMAL", robots, "SYNCING", RunModeView("RUN", True))
    assert set(snap) == {"orders", "trips", "robots", "work_state", "stock", "alerts", "close_counts",
                       "estop_url"}
    assert snap["close_counts"] == []   # 진행 중 마감이 없으면 빈 목록 (7회차 C-13)
    assert [o["status"] for o in snap["orders"]] == ["RECEIVED", "RECEIVED"]
    # N-06: 관리자 주문 줄에도 품목 · 접수 시각
    first = snap["orders"][0]
    assert set(first) == {"order_id", "status", "created_at", "items"}
    assert first["order_id"] == a.order_id
    assert sorted((i["product_id"], i["qty"]) for i in first["items"]) == sorted(
        [(seeded["products"]["mentos"], 3), (seeded["products"]["choco_bar"], 3)])
    assert snap["orders"][0]["created_at"] <= snap["orders"][1]["created_at"]
    assert snap["robots"] == robots
    assert snap["work_state"] == {
        "system_mode": "NORMAL", "central": "SYNCING", "run_mode": "RUN", "run_mode_applied": True,
        "close": None, "switch": None,
        "estop": UNKNOWN.body()}
    assert snap["estop_url"] == ""
    assert len(snap["trips"]) == 3
    assert all(t["items"] for t in snap["trips"])
    # 사건 data와 같은 모양
    for t in snap["trips"]:
        _, ev = conn.execute(
            "SELECT type, data FROM ws_event WHERE type='trip_changed' AND data->>'trip_id'=%s "
            "ORDER BY seq DESC LIMIT 1", (t["trip_id"],)).fetchone()
        assert ev == t
    assert {t["order_id"] for t in snap["trips"]} >= {a.order_id}


def test_snapshot_excludes_old_finished(conn, seeded):
    old = _place(conn, seeded, "tester", "k1")
    recent = _place(conn, seeded, "tester", "k2")
    for oid, hours in ((old.order_id, 25), (recent.order_id, 1)):
        conn.execute("UPDATE orders SET status='SHIPPED', "
                     "finished_at = now() - make_interval(hours => %s) WHERE order_id=%s",
                     (hours, oid))
    ids = lambda s: [o["order_id"] for o in s["orders"]]  # noqa: E731
    acc = seeded["accounts"]["tester"]
    view = RunModeView("RUN", True)
    assert ids(customer_snapshot(conn, acc, "NORMAL", "RUN")) == [recent.order_id]
    assert ids(admin_snapshot(conn, "NORMAL", [], "RUNNING", view)) == [recent.order_id]
    trips = admin_snapshot(conn, "NORMAL", [], "RUNNING", view)["trips"]
    assert all(t["order_id"] != old.order_id for t in trips)


def test_route_command_result_admin_only():
    """관리 명령 결과 사건은 관리자 화면에만 가고 고객에게는 새지 않는다."""
    d = {"request_id": "R-1", "command": "LOCK_RELEASE", "target": "pode1",
         "result": "ACCEPTED", "reason": "", "detail": ""}
    assert route("command_result", 3, d, "T") == [
        Outgoing("admin", None, {"type": "command_result", "seq": 3, "ts": "T", "data": d})]


def _alert(conn, code, **cols):
    keys = ["level", "code", "source", "message", *cols]
    vals = ["WARN", code, "web", f"m-{code}", *cols.values()]
    return conn.execute(
        f"INSERT INTO alert ({', '.join(keys)}) VALUES ({', '.join(['%s'] * len(vals))}) RETURNING alert_id",
        vals).fetchone()[0]


def test_admin_snapshot_alerts_open_recent_first(conn, seeded):
    a1, a2, a3 = (_alert(conn, c) for c in ("A", "B", "C"))
    conn.execute("UPDATE alert SET status='RESOLVED', resolved_at=now() WHERE alert_id=%s", (a2,))
    snap = admin_snapshot(conn, "NORMAL", [], "RUNNING", RunModeView("RUN", True))
    assert [a["alert_id"] for a in snap["alerts"]] == [a3, a1]
    for a in snap["alerts"]:  # 사건 data와 같은 모양
        _, ev = conn.execute("SELECT type, data FROM ws_event WHERE type='alert_raised' "
                             "AND (data->>'alert_id')::bigint=%s", (a["alert_id"],)).fetchone()
        assert ev == a


def test_admin_snapshot_alerts_limited(conn, seeded):
    from service_bridge.core.snapshot import ALERT_LIMIT
    ids = [_alert(conn, "N") for _ in range(ALERT_LIMIT + 2)]
    snap = admin_snapshot(conn, "NORMAL", [], "RUNNING", RunModeView("RUN", True))
    assert [a["alert_id"] for a in snap["alerts"]] == ids[::-1][:ALERT_LIMIT]


def test_admin_snapshot_trip_hold_reason(conn, seeded):
    res = _place(conn, seeded, "tester", "k1")
    tid = res.trip_ids[0]
    with conn.transaction():
        conn.execute("UPDATE trip SET status='HELD' WHERE trip_id=%s", (tid,))
        conn.execute("INSERT INTO status_history (order_id, trip_id, from_status, to_status, reason, actor) "
                     "VALUES (%s, %s, 'RECEIVED', 'HELD', 'FLEET_RESTART', 'SYSTEM')", (res.order_id, tid))
    snap = admin_snapshot(conn, "NORMAL", [], "RUNNING", RunModeView("RUN", True))
    trip, = [t for t in snap["trips"] if t["trip_id"] == tid]
    _, ev = conn.execute("SELECT type, data FROM ws_event WHERE type='trip_changed' AND data->>'trip_id'=%s "
                         "ORDER BY seq DESC LIMIT 1", (tid,)).fetchone()
    assert trip["hold_reason"] == "FLEET_RESTART" == ev["hold_reason"]
    assert trip == ev


def test_admin_snapshot_trip_pause_reason(conn, seeded):
    res = _place(conn, seeded, "tester", "k1")
    tid = res.trip_ids[0]
    with conn.transaction():
        conn.execute("UPDATE trip SET status='FILLING_PAUSE' WHERE trip_id=%s", (tid,))
        conn.execute("INSERT INTO status_history (order_id, trip_id, from_status, to_status, reason, actor) "
                     "VALUES (%s, %s, 'FILLING', 'FILLING_PAUSE', 'OUT_OF_STOCK', 'SYSTEM')",
                     (res.order_id, tid))
    snap = admin_snapshot(conn, "NORMAL", [], "RUNNING", RunModeView("RUN", True))
    trip, = [t for t in snap["trips"] if t["trip_id"] == tid]
    _, ev = conn.execute("SELECT type, data FROM ws_event WHERE type='trip_changed' AND data->>'trip_id'=%s "
                         "ORDER BY seq DESC LIMIT 1", (tid,)).fetchone()
    assert trip["pause_reason"] == "OUT_OF_STOCK" == ev["pause_reason"]
    assert trip["hold_reason"] is None
    assert trip == ev


def test_admin_snapshot_trip_held_from_and_revived(conn, seeded):
    res = _place(conn, seeded, "tester", "k1")
    tid = res.trip_ids[0]
    # fleet Hello로 epoch 1, 건은 TRANSPORTING (1,2) -> HELD (1,3) + 이력 (TRANSPORTING -> HELD)
    conn.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', 1, 'b1')")
    conn.execute("UPDATE trip SET status='TRANSPORTING', report_epoch=1, report_n=2 WHERE trip_id=%s", (tid,))
    with conn.transaction():
        conn.execute("UPDATE trip SET status='HELD', report_epoch=1, report_n=3 WHERE trip_id=%s", (tid,))
        conn.execute("INSERT INTO status_history (order_id, trip_id, from_status, to_status, reason, actor) "
                     "VALUES (%s, %s, 'TRANSPORTING', 'HELD', 'ROBOT_FAULT', 'SYSTEM')", (res.order_id, tid))
    snap = admin_snapshot(conn, "NORMAL", [], "RUNNING", RunModeView("RUN", True))
    trip, = [t for t in snap["trips"] if t["trip_id"] == tid]
    assert trip["held_from"] == "TRANSPORTING" and trip["revived"] is False
    # 두 번째 Hello(다른 boot_id)로 epoch 2: 같은 건이 revived
    conn.execute("UPDATE bridge_session SET epoch=2, boot_id='b2' WHERE node='fleet'")
    snap = admin_snapshot(conn, "NORMAL", [], "RUNNING", RunModeView("RUN", True))
    trip, = [t for t in snap["trips"] if t["trip_id"] == tid]
    assert trip["held_from"] == "TRANSPORTING" and trip["revived"] is True


def test_customer_snapshot_has_no_alerts_or_hold_reason(conn, seeded):
    res = _place(conn, seeded, "tester", "k1")
    _alert(conn, "A")
    with conn.transaction():
        conn.execute("UPDATE trip SET status='HELD' WHERE trip_id=%s", (res.trip_ids[0],))
        conn.execute("INSERT INTO status_history (order_id, trip_id, to_status, reason, actor) "
                     "VALUES (%s, %s, 'HELD', 'ARM_FAULT', 'SYSTEM')", (res.order_id, res.trip_ids[0]))
    snap = customer_snapshot(conn, seeded["accounts"]["tester"], "NORMAL", "RUN")
    assert set(snap) == {"orders", "stock", "limits", "notice"}
    assert "hold_reason" not in json.dumps(snap)


# ---- RL 상품 준비 중 (일반 운반 건이 끝나고 RL 운반 건만 남음) ----
def _stock_box_blue(conn, seeded, qty):
    conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                 "VALUES (%s, 'INBOUND', %s, 'REGULAR')", (seeded["products"]["box_blue"], qty))


def test_snapshot_rl_wait(conn, seeded):
    _stock_box_blue(conn, seeded, 2)
    res = _place(conn, seeded, "tester", "rl1", (("mentos", 1), ("box_blue", 1)))
    g = res.trip_ids[0]
    conn.execute("UPDATE trip SET status = 'SHIPPED' WHERE trip_id = %s", (g,))
    conn.execute("UPDATE trip_item SET qty_placed = 1 WHERE trip_id = %s", (g,))
    conn.execute("UPDATE orders SET status = 'ASSIGNED' WHERE order_id = %s", (res.order_id,))
    snap = customer_snapshot(conn, seeded["accounts"]["tester"], "NORMAL", "RUN")
    o, = snap["orders"]
    assert (o["status_text"], o["rl_pickup"]) == (RL_WAIT_TEXT, "WITH_GENERAL")
    adm = admin_snapshot(conn, "NORMAL", [], "RUNNING", RunModeView("RUN", True))
    assert set(adm["orders"][0]) == {"order_id", "status", "created_at", "items"}


def test_stock_has_handling(conn, seeded):
    got = {i["kind"]: i["handling"] for i in stock(conn)["items"]}
    assert got == {**{k: "PICK" for k in KINDS}, "box_blue": "STAND_LOAD"}


def test_snapshot_rl_only_after_general_cancelled(conn, seeded):
    """일반 운반 건이 하나도 안 놓이고 취소되면 RL만 남은 주문: 받는 곳은 RL 적재대뿐 (RL_ONLY)."""
    _stock_box_blue(conn, seeded, 2)
    res = _place(conn, seeded, "tester", "rl3", (("mentos", 1), ("box_blue", 1)))
    conn.execute("UPDATE trip SET status = 'CANCELLED' WHERE trip_id = %s", (res.trip_ids[0],))
    conn.execute("UPDATE orders SET status = 'ASSIGNED' WHERE order_id = %s", (res.order_id,))
    o, = customer_snapshot(conn, seeded["accounts"]["tester"], "NORMAL", "RUN")["orders"]
    assert (o["status_text"], o["rl_pickup"]) == (RL_WAIT_TEXT, "RL_ONLY")


def test_rl_only_received_is_plain(conn, seeded):
    _stock_box_blue(conn, seeded, 2)
    _place(conn, seeded, "tester", "rl2", (("box_blue", 1),))
    o, = customer_snapshot(conn, seeded["accounts"]["tester"], "NORMAL", "RUN")["orders"]
    assert o["status_text"] == "접수됨"
    assert "rl_pickup" not in o
