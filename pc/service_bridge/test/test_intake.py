"""주문 접수 core 시험: 나누기 · 본문 검사 (DB 없음) + place_order (시험 DB)."""
import threading
from concurrent.futures import ThreadPoolExecutor
import time

import psycopg
import pytest
from psycopg.errors import LockNotAvailable

from service_bridge.core.intake import check_shape, place_order, split_trips
from service_bridge.core.types import (
    OrderLine, OrderRequest, PlaceError, PlaceOk, TripPlan)


def _req(seeded, kind_qty, account="tester"):
    items = tuple(OrderLine(seeded["products"][k], q) for k, q in kind_qty)
    return OrderRequest(seeded["accounts"][account], items)


# ---- 나누기 · 본문 검사 ----
def test_split_in_request_order():
    plans = split_trips([OrderLine(1, 3), OrderLine(2, 3)], 4)
    assert plans == [TripPlan(1, (OrderLine(1, 3), OrderLine(2, 1))),
                     TripPlan(2, (OrderLine(2, 2),))]


def test_split_single_line_over_capacity():
    assert [p.items for p in split_trips([OrderLine(1, 7)], 4)] == [
        (OrderLine(1, 4),), (OrderLine(1, 3),)]


@pytest.mark.parametrize("total,count", [(1, 1), (4, 1), (5, 2), (8, 2), (9, 3)])
def test_split_boundaries(total, count):
    plans = split_trips([OrderLine(1, total)], 4)
    assert len(plans) == count
    assert sum(l.qty for p in plans for l in p.items) == total
    assert [p.seq for p in plans] == list(range(1, count + 1))


@pytest.mark.parametrize("items", [
    (), (OrderLine(1, 0),), (OrderLine(1, -2),), (OrderLine(1, 1), OrderLine(1, 2))])
def test_check_shape_rejects(items):
    err = check_shape(OrderRequest(1, items))
    assert (err.status, err.code) == (400, "BAD_REQUEST")


def test_check_shape_accepts():
    assert check_shape(OrderRequest(1, (OrderLine(1, 1), OrderLine(2, 1)))) is None


# ---- 접수 ----
def _count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_place_order_writes_everything(conn, seeded):
    req = _req(seeded, [("mentos", 3), ("choco_bar", 3)])
    res = place_order(conn, req, "key-1")
    assert isinstance(res, PlaceOk) and not res.replayed
    oid = res.order_id
    assert res.trip_ids == (f"{oid}-1", f"{oid}-2")
    row = conn.execute("SELECT idem_key, account_id, status FROM orders").fetchall()
    assert row == [("key-1", seeded["account_id"], "RECEIVED")]
    assert _count(conn, "order_item") == 2
    assert conn.execute("SELECT trip_id, seq, status FROM trip ORDER BY seq").fetchall() == [
        (f"{oid}-1", 1, "RECEIVED"), (f"{oid}-2", 2, "RECEIVED")]
    assert conn.execute("SELECT trip_id, product_id, qty_ordered FROM trip_item "
                        "ORDER BY trip_id, product_id").fetchall() == [
        (f"{oid}-1", seeded["products"]["mentos"], 3), (f"{oid}-1", seeded["products"]["choco_bar"], 1),
        (f"{oid}-2", seeded["products"]["choco_bar"], 2)]
    assert conn.execute("SELECT trip_id, attempts, central_acked_at FROM trip_dispatch "
                        "ORDER BY trip_id").fetchall() == [
        (f"{oid}-1", 0, None), (f"{oid}-2", 0, None)]
    hist = conn.execute("SELECT trip_id, from_status, to_status, actor FROM status_history "
                        "ORDER BY history_id").fetchall()
    assert sorted(hist, key=lambda r: str(r[0])) == sorted(
        [(f"{oid}-1", None, "RECEIVED", "USER"), (f"{oid}-2", None, "RECEIVED", "USER"),
         (None, None, "RECEIVED", "USER")], key=lambda r: str(r[0]))
    events = conn.execute("SELECT type, data FROM ws_event ORDER BY seq").fetchall()
    kinds = [t for t, _ in events]
    assert kinds.count("order_changed") == 1 and kinds.count("trip_changed") == 2
    for t, data in events:
        if t == "trip_changed":
            assert data["items"]
        if t == "order_changed":
            assert data["order_id"] == oid and data["account_id"] == seeded["account_id"]


def test_same_key_same_body_replays(conn, seeded):
    first = place_order(conn, _req(seeded, [("mentos", 3), ("choco_bar", 3)]), "k")
    second = place_order(conn, _req(seeded, [("choco_bar", 3), ("mentos", 3)]), "k")  # 순서가 달라도 같음
    assert second.replayed is True
    assert (second.order_id, second.trip_ids) == (first.order_id, first.trip_ids)
    assert (_count(conn, "orders"), _count(conn, "trip"), _count(conn, "status_history")) == (1, 2, 3)


def test_same_key_other_body_conflicts(conn, seeded):
    place_order(conn, _req(seeded, [("mentos", 2)]), "k")
    for other in (_req(seeded, [("mentos", 3)]), _req(seeded, [("mentos", 2)], "tester2")):
        res = place_order(conn, other, "k")
        assert isinstance(res, PlaceError) and (res.status, res.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert _count(conn, "orders") == 1


def _threads(n, fn):
    out, errs = [None] * n, []

    def run(i):
        try:
            out[i] = fn(i)
        except Exception as e:  # noqa: BLE001 - 시험이 모아서 확인
            errs.append(e)
    ts = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert not errs, errs
    return out


def test_same_key_concurrent(pool, conn, seeded):
    req = _req(seeded, [("mentos", 5)])

    def go(_):
        with pool.connection() as c:
            return place_order(c, req, "same")
    res = _threads(2, go)
    assert all(isinstance(r, PlaceOk) for r in res)
    assert res[0].order_id == res[1].order_id
    assert sorted(r.replayed for r in res) == [False, True]
    assert _count(conn, "orders") == 1 and _count(conn, "trip") == 2


def test_same_key_race_replays_committed(pool, seeded, test_db):
    # 옆 연결이 7002를 쥔 채 키 'same' 주문을 써 둔다(커밋 전). place_order는 재생 확인(아직 안 보임)을
    # 지나 7002에서 막히고, 옆 연결이 커밋하면 orders 삽입이 idem_key 충돌 -> _KeyRace -> 재생 답
    from conftest import _dsn
    req = _req(seeded, [("mentos", 2)])
    pid = seeded["products"]["mentos"]
    side = psycopg.connect(_dsn(test_db), autocommit=False)
    try:
        side.execute("SELECT pg_advisory_xact_lock(7002)")
        oid = side.execute("SELECT 'O-' || to_char(current_date, 'YYYYMMDD') || '-0001'").fetchone()[0]
        side.execute("INSERT INTO orders (order_id, account_id, status, idem_key) "
                     "VALUES (%s, %s, 'RECEIVED', 'same')", (oid, req.account_id))
        side.execute("INSERT INTO order_item (order_id, product_id, qty_ordered) VALUES (%s, %s, 2)",
                     (oid, pid))
        side.execute("INSERT INTO trip (trip_id, order_id, seq, status) VALUES (%s, %s, 1, 'RECEIVED')",
                     (f"{oid}-1", oid))
        out = []

        def go():
            with pool.connection() as c:
                out.append(place_order(c, req, "same"))
        t = threading.Thread(target=go)
        t.start()
        time.sleep(0.3)  # lock_timeout(0.5초) 안에 커밋
        assert t.is_alive()  # 7002에서 기다리는 중
        side.commit()
        t.join(5)
    finally:
        side.close()
    assert len(out) == 1
    res = out[0]
    assert isinstance(res, PlaceOk) and res.replayed is True
    assert (res.order_id, res.trip_ids) == (oid, (f"{oid}-1",))


def test_out_of_stock_rejects_and_counts_low_stock(conn, seeded):
    pid = seeded["products"]["mentos"]
    # 재고를 5로 줄인다(원장 반출 15). 6개는 max_order_items(8) 안이라 재고 검사까지 간다
    conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                 "VALUES (%s, 'OUTBOUND', -15, 'DAMAGED')", (pid,))
    req = OrderRequest(seeded["account_id"], (OrderLine(pid, 6),))
    res = place_order(conn, req, "k1")
    assert (res.status, res.code) == (422, "OUT_OF_STOCK")
    assert res.detail == {"items": [{"product_id": pid, "qty": 6, "stock_qty": 5}]}
    assert _count(conn, "orders") == 0
    place_order(conn, req, "k2")
    rows = conn.execute("SELECT alert_id, status, detail FROM alert WHERE code = 'LOW_STOCK' "
                        "AND product_id = %s", (pid,)).fetchall()
    assert len(rows) == 1 and rows[0][1] == "OPEN"
    assert rows[0][2]["reject_count"] == 2 and rows[0][2]["last_rejected_at"]


def _lower(conn, pid, to):
    """원장 반출로 재고를 to까지 낮춘다 (seeded 재고 20)."""
    conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                 "VALUES (%s, 'OUTBOUND', %s, 'DAMAGED')", (pid, to - 20))


def test_out_of_stock_uses_available(conn, seeded):
    # 재고 10, 끝나지 않은 운반 건이 8개를 잡음 → 가용 2. 3개는 거절(본문에 가용 2), 2개는 통과
    pid = seeded["products"]["mentos"]
    _lower(conn, pid, 10)
    assert isinstance(place_order(conn, _req(seeded, [("mentos", 4)]), "a"), PlaceOk)
    assert isinstance(place_order(conn, _req(seeded, [("mentos", 4)]), "b"), PlaceOk)
    res = place_order(conn, _req(seeded, [("mentos", 3)]), "c")
    assert (res.status, res.code) == (422, "OUT_OF_STOCK")
    assert res.detail == {"items": [{"product_id": pid, "qty": 3, "stock_qty": 2}]}
    assert _count(conn, "orders") == 2 and _count(conn, "trip") == 2
    assert isinstance(place_order(conn, _req(seeded, [("mentos", 2)]), "d"), PlaceOk)


def test_out_of_stock_lists_only_short_products(conn, seeded):
    # 두 상품 중 모자란 것만 거절 본문에 (요청 품목 순서)
    p = seeded["products"]
    _lower(conn, p["choco_bar"], 1)
    res = place_order(conn, _req(seeded, [("mentos", 2), ("choco_bar", 2)]), "k")
    assert (res.status, res.code) == (422, "OUT_OF_STOCK")
    assert res.detail == {"items": [{"product_id": p["choco_bar"], "qty": 2, "stock_qty": 1}]}


def test_concurrent_orders_do_not_oversell(seeded, test_db):
    # 가용 3에 2개 주문 둘: A가 커밋하기 전에 B가 시작해도 하나만 통과한다(R2).
    # B는 A가 커밋할 때까지 기다리고, 그 뒤 A의 운반 건까지 세어 거절한다.
    # 지금은 7002(주문 번호, 커밋까지 쥠)가 접수를 이미 한 줄로 세우므로 B는 7002에서 기다리고,
    # 이 시험은 상품별 자문 잠금(7003, product_id)이 있든 없든 통과한다. 그 잠금이 실제로 막는 것은
    # 접수 대 반출(PR ②)이다
    from conftest import _dsn
    pid = seeded["products"]["mentos"]
    a = psycopg.connect(_dsn(test_db), autocommit=True)
    b = psycopg.connect(_dsn(test_db), autocommit=True)
    try:
        _lower(a, pid, 3)
        # 시험이 멈추지 않게 B의 잠금 대기에 한도를 둔다
        b.execute("SET lock_timeout = '5s'")
        out = []
        with a.transaction():  # place_order의 트랜잭션이 SAVEPOINT가 되어 바깥이 커밋 전으로 남음
            assert isinstance(place_order(a, _req(seeded, [("mentos", 2)]), "A"), PlaceOk)
            t = threading.Thread(target=lambda: out.append(
                place_order(b, _req(seeded, [("mentos", 2)]), "B")))
            t.start()
            time.sleep(0.5)
            assert t.is_alive()  # A의 잠금에서 기다리는 중
        t.join(10)
        assert not t.is_alive()
    finally:
        a.close()
        b.close()
    assert len(out) == 1
    res = out[0]
    assert (res.status, res.code) == (422, "OUT_OF_STOCK")
    assert res.detail == {"items": [{"product_id": pid, "qty": 2, "stock_qty": 1}]}


def test_over_max_items(conn, seeded):
    res = place_order(conn, _req(seeded, [("mentos", 5), ("choco_bar", 4)]), "k")
    assert (res.status, res.code) == (422, "OVER_MAX_ITEMS")
    assert _count(conn, "orders") == 0 and _count(conn, "alert") == 0


def test_unknown_product(conn, seeded):
    res = place_order(conn, OrderRequest(seeded["account_id"], (OrderLine(99999, 1),)), "k")
    assert (res.status, res.code) == (422, "UNKNOWN_PRODUCT")
    assert _count(conn, "orders") == 0


def test_unknown_account(conn, seeded):
    res = place_order(conn, OrderRequest(99999, (OrderLine(seeded["products"]["mentos"], 1),)), "k")
    assert (res.status, res.code) == (404, "UNKNOWN_ACCOUNT")
    assert _count(conn, "orders") == 0


def test_waits_for_close_lock(pool, conn, seeded, test_db):
    from conftest import _dsn
    holder = psycopg.connect(_dsn(test_db), autocommit=False)
    try:
        holder.execute("SELECT pg_advisory_xact_lock(7001)")
        started = time.monotonic()
        with pool.connection() as c, pytest.raises(LockNotAvailable):
            place_order(c, _req(seeded, [("mentos", 1)]), "k")
        assert 0.4 < time.monotonic() - started < 1.5
    finally:
        holder.rollback()
        holder.close()
    assert _count(conn, "orders") == 0


def test_order_ids_unique_under_concurrency(pool, conn, seeded):
    # 풀 연결이 4개라 동시에 겹치는 접수는 최대 4개. 열 건을 네 스레드로 밀어 넣는다
    def go(i):
        with pool.connection() as c:
            return place_order(c, _req(seeded, [("mentos", 1)]), f"key-{i}")
    with ThreadPoolExecutor(max_workers=4) as ex:
        res = list(ex.map(go, range(10)))
    assert all(isinstance(r, PlaceOk) for r in res)
    assert len({r.order_id for r in res}) == 10
    assert _count(conn, "orders") == 10


# ---- 시험 주문 접두 (7회차 C-15 TM-07, 설계 3-5) ----
def test_test_orders_use_t_prefix_and_never_collide(conn, seeded):
    # 복제한 시험 DB에는 운영 주문 O-오늘-0001이 이미 있다. 새 시험 주문은 T로 따로 센다
    today = conn.execute("SELECT to_char(current_date, 'YYYYMMDD')").fetchone()[0]
    first = place_order(conn, _req(seeded, [("mentos", 1)]), "key-o1")
    assert first.order_id == f"O-{today}-0001"
    t1 = place_order(conn, _req(seeded, [("mentos", 1)]), "key-t1", prefix="T")
    assert (t1.order_id, t1.trip_ids) == (f"T-{today}-0001", (f"T-{today}-0001-1",))
    t2 = place_order(conn, _req(seeded, [("mentos", 1)]), "key-t2", prefix="T")
    assert t2.order_id == f"T-{today}-0002"
    nxt = place_order(conn, _req(seeded, [("mentos", 1)]), "key-o2")
    assert nxt.order_id == f"O-{today}-0002"


# ---- RL 상품: 1개씩 일반 운반 건 뒤에 ----
def test_split_rl_after_general():
    plans = split_trips([OrderLine(9, 3), OrderLine(1, 2)], 4, frozenset({9}))
    assert [(p.seq, p.items) for p in plans] == [
        (1, (OrderLine(1, 2),)), (2, (OrderLine(9, 1),)),
        (3, (OrderLine(9, 1),)), (4, (OrderLine(9, 1),))]


def test_split_rl_only():
    assert [p.items for p in split_trips([OrderLine(9, 2)], 4, frozenset({9}))] == [
        (OrderLine(9, 1),), (OrderLine(9, 1),)]


def _stock_box_blue(conn, seeded, qty):
    pid = seeded["products"]["box_blue"]
    conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                 "VALUES (%s, 'INBOUND', %s, 'REGULAR')", (pid, qty))
    return pid


def test_place_rl_order_makes_trips(conn, seeded):
    pid = _stock_box_blue(conn, seeded, 3)
    res = place_order(conn, _req(seeded, [("mentos", 2), ("box_blue", 3)]), "rl-1")
    assert isinstance(res, PlaceOk)
    oid = res.order_id
    assert res.trip_ids == tuple(f"{oid}-{n}" for n in (1, 2, 3, 4))
    assert conn.execute("SELECT trip_id, product_id, qty_ordered FROM trip_item "
                        "ORDER BY trip_id").fetchall() == [
        (f"{oid}-1", seeded["products"]["mentos"], 2),
        (f"{oid}-2", pid, 1), (f"{oid}-3", pid, 1), (f"{oid}-4", pid, 1)]


def test_place_mixed_rl_over_max_items_still_rejected(conn, seeded):
    _stock_box_blue(conn, seeded, 3)
    res = place_order(conn, _req(seeded, [("mentos", 6), ("box_blue", 3)]), "rl-2")
    assert (res.status, res.code) == (422, "OVER_MAX_ITEMS")
    assert _count(conn, "orders") == 0
