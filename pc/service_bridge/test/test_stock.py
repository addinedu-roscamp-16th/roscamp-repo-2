"""출고 재고 빼기 ship_stock (로드맵 #6, 설계 6.1 ~ 6.3) 시험: 실제 PostgreSQL 시험 DB."""
import logging
import threading
import time

import psycopg
import pytest
from service_bridge.core import stock as stock_mod
from service_bridge.core.intake import place_order
from service_bridge.core.reports import apply_report
from service_bridge.core.types import (
    InboundRequest,
    OrderLine,
    OrderRequest,
    OutboundOk,
    OutboundRequest,
    PlaceError,
    PlaceOk,
    ReportOut,
)
from test_reports import D, E, count, rep_for, trip_of

APPLIED = ReportOut(True, "APPLIED")


@pytest.fixture(autouse=True)
def session(conn):
    """보고는 지금 세대와 같은 번호만 반영하므로 보고 시험 기본 번호(E=7)로 세션 줄을 둔다 (C-01)."""
    conn.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', %s, 'b-test')",
                 (E,))


# ---- 시험 틀 ----
def ship(pool, trip, status, placed, missing=None):
    """ASSIGNED → FILLING → TRANSPORTING → status 보고 넷. 마지막 보고의 응답을 돌려준다."""
    rep = rep_for(trip)
    for n, st in enumerate(("ASSIGNED", "FILLING", "TRANSPORTING"), 1):
        assert apply_report(pool, rep(n, st, placed=placed if st == "TRANSPORTING" else {}),
                            D()) == APPLIED
    return apply_report(pool, rep(4, status, placed=placed, missing=missing or {}), D())


def lower_stock(conn, pid, to):
    """원장 반출(OTHER)로 재고를 to까지 낮춘다 (seeded 재고 20)."""
    conn.execute(
        "insert into stock_ledger (product_id, entry_type, change_qty, reason, note) "
        "values (%s, 'OUTBOUND', %s, 'OTHER', '시험')", (pid, to - 20))


def stock(conn, pid) -> int:
    return conn.execute("select stock_qty from product where product_id = %s", (pid,)).fetchone()[0]


def ship_rows(conn, trip):
    """(product_id, change_qty, qty_after, note), product_id 순서."""
    return conn.execute(
        "select product_id, change_qty, qty_after, note from stock_ledger "
        "where entry_type = 'SHIP' and trip_id = %s order by product_id", (trip,)).fetchall()


def trip_status(conn, trip) -> str:
    return conn.execute("select status from trip where trip_id = %s", (trip,)).fetchone()[0]


def patch_insert(monkeypatch, plan):
    """ship_stock의 원장 넣기를 가로챈다. plan은 {몇 번째 부름: 동작}, 부른 change_qty 목록을 돌려준다.

    "short": 다른 출고가 재고를 먼저 가져간 것처럼 진짜 ck_product_stock_qty 위반을 낸다.
    "zero": 0개를 넣어 재고 부족이 아닌 진짜 위반(ck_stock_ledger_change_qty)을 낸다.
    시간 맞추기 없이 부족 경로의 갈래를 고른다.
    """
    real = stock_mod._insert_ship
    calls = []

    def fake(conn, trip_id, product_id, change_qty, note=None):
        calls.append(change_qty)
        how = plan.get(len(calls))
        qty = {"short": -10**6, "zero": 0}.get(how, change_qty)
        real(conn, trip_id, product_id, qty, note)

    monkeypatch.setattr(stock_mod, "_insert_ship", fake)
    return calls


def alerts(conn, code):
    return conn.execute(
        "select event_id, level, source, order_id, trip_id, product_id, detail from alert "
        "where code = %s order by alert_id", (code,)).fetchall()


# ---- 출고 · 일부 출고 ----
def test_shipped_writes_one_ship_row_per_placed_product(pool, conn, seeded):
    p = seeded["products"]
    t = trip_of(seeded, conn, {"mentos": 2, "mygummy": 1})
    assert ship(pool, t, "SHIPPED", {"mentos": 2, "mygummy": 1}) == APPLIED
    assert ship_rows(conn, t) == sorted([(p["mentos"], -2, 18, None), (p["mygummy"], -1, 19, None)])
    assert (stock(conn, p["mentos"]), stock(conn, p["mygummy"])) == (18, 19)


def test_partial_deducts_only_what_was_placed(pool, conn, seeded):
    p = seeded["products"]
    t = trip_of(seeded, conn, {"mentos": 2})
    assert ship(pool, t, "PARTIAL", {"mentos": 1}, {"mentos": 1}) == APPLIED
    assert ship_rows(conn, t) == [(p["mentos"], -1, 19, None)]
    assert stock(conn, p["mentos"]) == 19


def test_product_with_zero_placed_gets_no_row(pool, conn, seeded):
    p = seeded["products"]
    t = trip_of(seeded, conn, {"mentos": 1, "mygummy": 1})
    assert ship(pool, t, "PARTIAL", {"mentos": 1}, {"mygummy": 1}) == APPLIED
    assert ship_rows(conn, t) == [(p["mentos"], -1, 19, None)]
    assert stock(conn, p["mygummy"]) == 20


def test_cancelled_and_held_write_no_ship_rows(pool, conn, seeded):
    p = seeded["products"]
    t1 = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t1)
    assert apply_report(pool, rep(1, "FILLING"), D()) == APPLIED
    assert apply_report(pool, rep(2, "CANCELLED", reason="OPERATOR_ABORT"), D()) == APPLIED
    t2 = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t2)
    assert apply_report(pool, rep(1, "FILLING", placed={"mentos": 1}), D()) == APPLIED
    assert apply_report(pool, rep(2, "HELD", placed={"mentos": 1}), D()) == APPLIED
    assert count(conn, "stock_ledger where entry_type = 'SHIP'") == 0
    assert stock(conn, p["mentos"]) == 20


def test_resent_final_report_does_not_ship_twice(pool, conn, seeded):
    p = seeded["products"]
    t = trip_of(seeded, conn, {"mentos": 2})
    assert ship(pool, t, "SHIPPED", {"mentos": 2}) == APPLIED
    rep = rep_for(t)
    assert apply_report(pool, rep(4, "SHIPPED", placed={"mentos": 2}), D()) == \
        ReportOut(True, "DUPLICATE")
    assert apply_report(pool, rep(5, "SHIPPED", placed={"mentos": 2}), D()) == APPLIED
    assert ship_rows(conn, t) == [(p["mentos"], -2, 18, None)]
    assert stock(conn, p["mentos"]) == 18


# ---- 재고가 모자랄 때 (E10, 0까지만 빼기) ----
def test_short_stock_ships_down_to_zero_and_alerts(pool, conn, seeded):
    p = seeded["products"]
    lower_stock(conn, p["mentos"], 1)
    t = trip_of(seeded, conn, {"mentos": 2, "mygummy": 1})
    order_id = conn.execute("select order_id from trip where trip_id = %s", (t,)).fetchone()[0]
    assert ship(pool, t, "SHIPPED", {"mentos": 2, "mygummy": 1}) == APPLIED
    assert trip_status(conn, t) == "SHIPPED"
    assert ship_rows(conn, t) == sorted([(p["mentos"], -1, 0, "모자람 1"),
                                         (p["mygummy"], -1, 19, None)])
    assert stock(conn, p["mentos"]) == 0
    rows = alerts(conn, "NEGATIVE_STOCK")
    assert len(rows) == 1
    event_id, level, source, oid, tid, pid, detail = rows[0]
    assert (event_id, level, source, oid, tid, pid) == \
        (f"NEG:{t}:{p['mentos']}", "ERROR", "order_service", order_id, t, p["mentos"])
    assert detail == {"placed": 2, "deducted": 1, "short": 1, "stock_before": 1,
                      "status": "SHIPPED", "epoch": 7, "n": 4}


def test_ship_with_zero_stock_writes_no_row_but_alerts(pool, conn, seeded):
    p = seeded["products"]
    lower_stock(conn, p["mentos"], 0)
    t = trip_of(seeded, conn, {"mentos": 1})
    assert ship(pool, t, "SHIPPED", {"mentos": 1}) == APPLIED
    assert trip_status(conn, t) == "SHIPPED"
    assert ship_rows(conn, t) == []
    rows = alerts(conn, "NEGATIVE_STOCK")
    assert len(rows) == 1
    assert rows[0][6] == {"placed": 1, "deducted": 0, "short": 1, "stock_before": 0,
                          "status": "SHIPPED", "epoch": 7, "n": 4}


def test_negative_stock_alert_once_on_resend(pool, conn, seeded):
    p = seeded["products"]
    lower_stock(conn, p["mentos"], 1)
    t = trip_of(seeded, conn, {"mentos": 2})
    assert ship(pool, t, "SHIPPED", {"mentos": 2}) == APPLIED
    rep = rep_for(t)
    assert apply_report(pool, rep(5, "SHIPPED", placed={"mentos": 2}), D()) == APPLIED
    assert len(alerts(conn, "NEGATIVE_STOCK")) == 1
    assert ship_rows(conn, t) == [(p["mentos"], -1, 0, "모자람 1")]


def test_existing_ship_row_is_skipped(pool, conn, seeded):
    p = seeded["products"]
    t = trip_of(seeded, conn, {"mentos": 2, "mygummy": 1})
    conn.execute("insert into stock_ledger (product_id, entry_type, change_qty, trip_id) "
                 "values (%s, 'SHIP', -2, %s)", (p["mentos"], t))
    assert ship(pool, t, "SHIPPED", {"mentos": 2, "mygummy": 1}) == APPLIED
    assert trip_status(conn, t) == "SHIPPED"
    assert ship_rows(conn, t) == sorted([(p["mentos"], -2, 18, None),
                                         (p["mygummy"], -1, 19, None)])
    assert stock(conn, p["mentos"]) == 18


# ---- 그 밖의 무결성 오류 · 잠금 ----
def test_other_integrity_error_alerts_and_keeps_the_status(pool, conn, seeded, caplog, log_of):
    # 트리거 정책의 RAISE ... USING ERRCODE='check_violation'(제약 이름 없음)을 흉내 낸다.
    # 이름이 'tg_aa'라 원장 트리거(tg_stock_ledger_apply)보다 먼저 돈다
    p = seeded["products"]
    conn.execute(
        "create function fn_test_block_ship() returns trigger language plpgsql as $$ begin "
        f"if new.entry_type = 'SHIP' and new.product_id = {p['mentos']} then "
        "raise exception '시험 정책' using errcode = 'check_violation'; end if; "
        "return new; end $$")
    conn.execute("create trigger tg_aa_test_block before insert on stock_ledger "
                  "for each row execute function fn_test_block_ship()")
    t = trip_of(seeded, conn, {"mentos": 2, "mygummy": 1})
    with log_of("service_bridge.core.stock", logging.ERROR):
        assert ship(pool, t, "SHIPPED", {"mentos": 2, "mygummy": 1}) == APPLIED
    errs = [r.getMessage() for r in caplog.records
            if r.name == "service_bridge.core.stock" and r.levelno == logging.ERROR]
    assert len(errs) == 1
    assert errs[0].startswith(
        f"출고 재고 빼기 실패: {t} 상품 {p['mentos']} 담은 수 2, 23514 (None): 시험 정책")
    assert trip_status(conn, t) == "SHIPPED"
    assert ship_rows(conn, t) == [(p["mygummy"], -1, 19, None)]
    assert stock(conn, p["mentos"]) == 20
    rows = alerts(conn, "STOCK_SHIP_FAILED")
    assert len(rows) == 1
    event_id, level, _, _, tid, pid, detail = rows[0]
    assert (event_id, level, tid, pid) == (f"SHIPFAIL:{t}:{p['mentos']}", "ERROR", t, p["mentos"])
    assert detail == {"placed": 2, "sqlstate": "23514", "constraint": None,
                      "status": "SHIPPED", "epoch": 7, "n": 4}
    assert alerts(conn, "NEGATIVE_STOCK") == []


def test_locked_product_row_gives_db_error_then_applies(pool, conn, seeded):
    p = seeded["products"]
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    for n, st in enumerate(("ASSIGNED", "FILLING", "TRANSPORTING"), 1):
        assert apply_report(pool, rep(n, st, placed={"mentos": 1}), D()) == APPLIED
    with psycopg.connect(pool.conninfo) as holder:  # autocommit 아님: 트랜잭션 안에서 잡음
        holder.execute("select 1 from product where product_id = %s for update", (p["mentos"],))
        start = time.monotonic()
        assert apply_report(pool, rep(4, "SHIPPED", placed={"mentos": 1}), D()) == \
            ReportOut(False, reason="DB_ERROR")
        elapsed = time.monotonic() - start
        assert 0.9 <= elapsed < 2.5  # lock_timeout 0.5초 두 번: 한 번 다시 시도했음
        holder.rollback()
    assert trip_status(conn, t) == "TRANSPORTING"
    assert apply_report(pool, rep(4, "SHIPPED", placed={"mentos": 1}), D()) == APPLIED
    assert ship_rows(conn, t) == [(p["mentos"], -1, 19, None)]


def test_two_trips_ship_the_last_unit_at_once(pool, conn, seeded):
    p = seeded["products"]
    lower_stock(conn, p["mentos"], 1)
    trips = [trip_of(seeded, conn, {"mentos": 1}) for _ in range(2)]
    for t in trips:
        rep = rep_for(t)
        for n, st in enumerate(("ASSIGNED", "FILLING", "TRANSPORTING"), 1):
            assert apply_report(pool, rep(n, st, placed={"mentos": 1}), D()) == APPLIED
    barrier = threading.Barrier(2, timeout=5)
    results = {}

    def go(t):
        barrier.wait()
        results[t] = apply_report(pool, rep_for(t)(4, "SHIPPED", placed={"mentos": 1}), D())

    threads = [threading.Thread(target=go, args=(t,)) for t in trips]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=10)
    assert results == {t: APPLIED for t in trips}
    assert [trip_status(conn, t) for t in trips] == ["SHIPPED", "SHIPPED"]
    assert count(conn, "stock_ledger where entry_type = 'SHIP'") == 1
    assert conn.execute("select change_qty, qty_after from stock_ledger "
                        "where entry_type = 'SHIP'").fetchone() == (-1, 0)
    assert stock(conn, p["mentos"]) == 0
    rows = alerts(conn, "NEGATIVE_STOCK")
    assert len(rows) == 1
    assert rows[0][6]["deducted"] == 0 and rows[0][6]["short"] == 1


# ---- 부족 경로의 갈래 (원장 넣기를 가로채 시간 맞추기 없이) ----
def test_second_short_violation_gives_db_error_and_keeps_nothing(pool, conn, seeded, monkeypatch):
    # 다시 읽고 넣을 때마다 다른 출고가 먼저 가져감 → 일시적 충돌로 보고 DB_ERROR, 다 되돌림
    p = seeded["products"]
    lower_stock(conn, p["mentos"], 1)
    t = trip_of(seeded, conn, {"mentos": 2})
    calls = patch_insert(monkeypatch, {2: "short", 3: "short"})
    assert ship(pool, t, "SHIPPED", {"mentos": 2}) == ReportOut(False, reason="DB_ERROR")
    assert calls == [-2, -1, -1]
    assert trip_status(conn, t) == "TRANSPORTING"
    assert ship_rows(conn, t) == []
    assert stock(conn, p["mentos"]) == 1
    assert count(conn, "alert") == 0


def test_reread_without_shortage_deducts_exactly_placed(pool, conn, seeded, monkeypatch):
    # 첫 넣기는 모자랐지만 다시 읽으니 재고가 충분(그사이 입고) → 담은 수만, note · 알림 없음
    p = seeded["products"]
    t = trip_of(seeded, conn, {"mentos": 2})
    calls = patch_insert(monkeypatch, {1: "short"})
    assert ship(pool, t, "SHIPPED", {"mentos": 2}) == APPLIED
    assert calls == [-2, -2]
    assert ship_rows(conn, t) == [(p["mentos"], -2, 18, None)]
    assert stock(conn, p["mentos"]) == 18
    assert count(conn, "alert") == 0


def test_other_integrity_error_on_the_retry_alerts_and_keeps_the_status(pool, conn, seeded,
                                                                         monkeypatch):
    # 부족으로 다시 넣다가 재고 부족이 아닌 무결성 오류 → STOCK_SHIP_FAILED, 다음 상품 · 상태는 저장
    p = seeded["products"]
    lower_stock(conn, p["mentos"], 1)
    t = trip_of(seeded, conn, {"mentos": 2, "mygummy": 1})
    calls = patch_insert(monkeypatch, {2: "zero"})
    assert ship(pool, t, "SHIPPED", {"mentos": 2, "mygummy": 1}) == APPLIED
    assert calls == [-2, -1, -1]
    assert trip_status(conn, t) == "SHIPPED"
    assert ship_rows(conn, t) == [(p["mygummy"], -1, 19, None)]
    assert stock(conn, p["mentos"]) == 1
    rows = alerts(conn, "STOCK_SHIP_FAILED")
    assert len(rows) == 1
    assert rows[0][6] == {"placed": 2, "sqlstate": "23514",
                          "constraint": "ck_stock_ledger_change_qty",
                          "status": "SHIPPED", "epoch": 7, "n": 4}
    assert alerts(conn, "NEGATIVE_STOCK") == []


def test_ship_is_allowed_during_a_close(pool, conn, seeded):
    p = seeded["products"]
    t = trip_of(seeded, conn, {"mentos": 2})
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(7001)")     # 마감 시작은 7001 배타를 먼저 잡는다 (C-13)
        conn.execute("insert into stock_close (started_by, close_kind) values (%s, 'MANUAL')",
                     (seeded["account_id"],))
    assert ship(pool, t, "SHIPPED", {"mentos": 2}) == APPLIED
    assert ship_rows(conn, t) == [(p["mentos"], -2, 18, None)]
    assert stock(conn, p["mentos"]) == 18


# ---- 가용 재고 available (C-03 설계 4-3, R2) ----
def set_trip(conn, trip, status, missing=None):
    """시험 틀: 운반 건 상태와 상품별 qty_missing을 DB에 바로 쓴다(전이 규칙을 거치지 않음)."""
    conn.execute("update trip set status = %s where trip_id = %s", (status, trip))
    for pid, q in (missing or {}).items():
        conn.execute("update trip_item set qty_missing = %s where trip_id = %s and product_id = %s",
                     (q, trip, pid))


def test_available_subtracts_unfinished_trips(conn, seeded):
    # 재고 10, 끝나지 않은 운반 건 8개(재배정 대기 4 중 못 담음 2, 보류 4) → 잡힌 6, 가용 4
    p = seeded["products"]
    lower_stock(conn, p["mentos"], 10)
    paused = trip_of(seeded, conn, {"mentos": 4})
    set_trip(conn, paused, "FILLING_PAUSE", {p["mentos"]: 2})
    set_trip(conn, trip_of(seeded, conn, {"mentos": 4}), "HELD")
    # 끝난 건(출고 · 일부 출고 · 취소)은 세지 않는다
    set_trip(conn, trip_of(seeded, conn, {"mentos": 3}), "CANCELLED")
    set_trip(conn, trip_of(seeded, conn, {"mentos": 2}), "SHIPPED")
    set_trip(conn, trip_of(seeded, conn, {"mentos": 1}), "PARTIAL")
    assert stock_mod.available(conn, [p["mentos"]]) == {p["mentos"]: 4}
    # 상품을 고르지 않으면 모든 상품. 운반 건이 없는 상품은 재고 그대로
    every = stock_mod.available(conn)
    assert set(every) == set(p.values())
    assert every[p["mentos"]] == 4 and every[p["mygummy"]] == 20


def test_available_counts_each_unfinished_status(conn, seeded):
    p = seeded["products"]
    for status in ("RECEIVED", "ASSIGNED", "FILLING", "FILLING_PAUSE", "TRANSPORTING", "HELD"):
        set_trip(conn, trip_of(seeded, conn, {"mygummy": 1}), status)
    assert stock_mod.available(conn, [p["mygummy"]]) == {p["mygummy"]: 14}


def test_lock_products_takes_per_product_advisory_locks(conn, seeded, test_db):
    # 상품마다 (7003, product_id) 트랜잭션 advisory 잠금: 쥔 동안 다른 연결은 같은 상품을 못 잡고,
    # 다른 상품 · 한 키 7003은 잡는다. 트랜잭션이 끝나면 풀린다 (2026-12-09 사용자 결정)
    from conftest import _dsn
    p = seeded["products"]
    other = psycopg.connect(_dsn(test_db), autocommit=True)

    def try_lock(*key):
        return other.execute(
            f"SELECT pg_try_advisory_xact_lock({', '.join(['%s'] * len(key))})", key).fetchone()[0]
    try:
        with conn.transaction():
            # 순서 · 겹침이 섞여 들어와도 된다
            stock_mod.lock_products(conn, [p["mygummy"], p["mentos"], p["mygummy"]])
            held = conn.execute(
                "SELECT classid, objid, objsubid FROM pg_locks WHERE locktype = 'advisory' "
                "AND pid = pg_backend_pid() ORDER BY objid").fetchall()
            assert held == sorted([(7003, p["mentos"], 2), (7003, p["mygummy"], 2)],
                                  key=lambda r: r[1])
            assert try_lock(7003, p["mentos"]) is False
            assert try_lock(7003, p["mygummy"]) is False
            assert try_lock(7003, p["choco_bar"]) is True
            assert try_lock(7003) is True  # 한 키 공간(7001 · 7002와 같은 곳)과 겹치지 않음
        assert try_lock(7003, p["mentos"]) is True
    finally:
        other.close()


# ---- 재고 반출 outbound (C-03 설계 4-3, PR ②) ----

KEY = "6f1c3a52-6c55-4d5e-9b2f-1a2b3c4d5e6f"


def out_req(seeded, kind="mentos", qty=2, reason="LOST", note="찾지 못함", trip_id=None,
            account="admin", corrects_ledger_id=None):
    return OutboundRequest(seeded["accounts"][account], seeded["products"][kind], qty, reason,
                           note, trip_id, corrects_ledger_id)


def ledger_rows(conn):
    """반출 줄 (product_id, change_qty, qty_after, reason, account_id, note, request_id)."""
    return conn.execute(
        "select product_id, change_qty, qty_after, reason, account_id, note, request_id "
        "from stock_ledger where request_id is not null order by ledger_id").fetchall()


def test_outbound_writes_one_ledger_row(conn, seeded):
    # 재고 20, 끝나지 않은 운반 건 2 → 가용 18. 3개 반출 → 재고 17, 가용 15
    p = seeded["products"]
    trip_of(seeded, conn, {"mentos": 2})
    req = out_req(seeded, qty=3, note="바닥에 없음", trip_id="T-1027-1")
    res = stock_mod.outbound(conn, req, KEY)
    assert isinstance(res, OutboundOk) and res.replayed is False
    assert (res.stock_qty, res.available_qty) == (17, 15)
    assert ledger_rows(conn) == [(p["mentos"], -3, 17, "LOST", seeded["accounts"]["admin"],
                                  "T-1027-1 보충 불가: 바닥에 없음", KEY)]
    row = conn.execute("select ledger_id, entry_type, trip_id from stock_ledger "
                       "where request_id = %s", (KEY,)).fetchone()
    assert row == (res.ledger_id, "OUTBOUND", None)
    assert stock(conn, p["mentos"]) == 17


def test_outbound_note_without_trip(conn, seeded):
    res = stock_mod.outbound(conn, out_req(seeded, reason="DAMAGED", note="  "), KEY)
    assert isinstance(res, OutboundOk)
    assert ledger_rows(conn)[0][3:6] == ("DAMAGED", seeded["accounts"]["admin"], None)
    res = stock_mod.outbound(conn, out_req(seeded, kind="mygummy", reason="EXPIRED", note=None,
                                           trip_id="T-1-1"), "k2")
    assert isinstance(res, OutboundOk)
    assert ledger_rows(conn)[1][5] == "T-1-1 보충 불가"


def test_outbound_same_key_same_body_replays(conn, seeded):
    req = out_req(seeded, trip_id="T-9-1")
    first = stock_mod.outbound(conn, req, KEY)
    again = stock_mod.outbound(conn, req, KEY)
    assert isinstance(again, OutboundOk) and again.replayed is True
    assert (again.ledger_id, again.stock_qty, again.available_qty) == (
        first.ledger_id, first.stock_qty, first.available_qty)
    assert len(ledger_rows(conn)) == 1
    assert stock(conn, seeded["products"]["mentos"]) == 18


@pytest.mark.parametrize("change", [
    {"qty": 3}, {"reason": "DAMAGED"}, {"note": "다른 말"}, {"trip_id": "T-9-2"},
    {"kind": "mygummy"}, {"account": "tester"},
])
def test_outbound_same_key_other_body_is_409(conn, seeded, change):
    base = {"trip_id": "T-9-1"}
    assert isinstance(stock_mod.outbound(conn, out_req(seeded, **base), KEY), OutboundOk)
    res = stock_mod.outbound(conn, out_req(seeded, **{**base, **change}), KEY)
    assert (res.status, res.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert len(ledger_rows(conn)) == 1


def test_outbound_over_available_is_422(conn, seeded):
    # 재고 5, 끝나지 않은 운반 건 2 → 가용 3. 4개는 거절, 3개는 통과
    p = seeded["products"]
    lower_stock(conn, p["mentos"], 5)
    trip_of(seeded, conn, {"mentos": 2})
    res = stock_mod.outbound(conn, out_req(seeded, qty=4), KEY)
    assert (res.status, res.code) == (422, "OVER_AVAILABLE")
    assert res.detail == {"product_id": p["mentos"], "qty": 4, "available_qty": 3}
    assert ledger_rows(conn) == [] and stock(conn, p["mentos"]) == 5
    res = stock_mod.outbound(conn, out_req(seeded, qty=3), KEY)
    assert isinstance(res, OutboundOk) and (res.stock_qty, res.available_qty) == (2, 0)


def test_outbound_below_zero_is_stock_short(conn, seeded, monkeypatch):
    # 가용 ≤ 재고라 API로는 거의 닿지 않는다. 가용 계산을 가로채 원장 트리거의 진짜 위반을 낸다
    p = seeded["products"]
    monkeypatch.setattr(stock_mod, "available", lambda _c, ids: {i: 999 for i in ids})
    res = stock_mod.outbound(conn, out_req(seeded, qty=21), KEY)
    assert (res.status, res.code) == (422, "STOCK_SHORT")
    assert res.detail == {"product_id": p["mentos"], "qty": 21}
    assert ledger_rows(conn) == [] and stock(conn, p["mentos"]) == 20


def test_outbound_error_mapping():
    # 제약 이름 · 문구로 가린다: 재고 부족 둘 → STOCK_SHORT, 이름 없는 마감 문구 → CLOSING, 나머지 None
    class Diag:
        def __init__(self, name, primary):
            self.constraint_name = name
            self.message_primary = primary

    class Check(psycopg.errors.CheckViolation):
        def __init__(self, name, primary="x"):
            super().__init__(primary)
            self._fake = Diag(name, primary)

        @property
        def diag(self):
            return self._fake

    for name in ("ck_product_stock_qty", "ck_stock_ledger_qty_after"):
        assert stock_mod.outbound_error(Check(name), 1, 2) == \
            PlaceError(422, "STOCK_SHORT", "재고가 0 아래로 감", {"product_id": 1, "qty": 2})
    closing = stock_mod.outbound_error(Check(None, "마감 중에는 반출할 수 없음"), 1, 2)
    assert (closing.status, closing.code) == (409, "CLOSING")
    assert stock_mod.outbound_error(Check("ck_stock_ledger_outbound"), 1, 2) is None
    assert stock_mod.outbound_error(Check(None, "바로잡을 기록과 맞지 않음"), 1, 2) is None


def test_outbound_during_close_is_409(conn, seeded):
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(7001)")     # 마감 시작은 7001 배타를 먼저 잡는다 (C-13)
        conn.execute("insert into stock_close (started_by, close_kind) values (%s, 'MANUAL')",
                     (seeded["account_id"],))
    res = stock_mod.outbound(conn, out_req(seeded), KEY)
    assert (res.status, res.code) == (409, "CLOSING")
    assert ledger_rows(conn) == [] and stock(conn, seeded["products"]["mentos"]) == 20


@pytest.mark.parametrize("change", [
    {"reason": "INPUT_ERROR"}, {"reason": "REGULAR"}, {"reason": "lost"}, {"qty": 0},
    {"qty": -1}, {"reason": "OTHER", "note": None}, {"reason": "OTHER", "note": " "},
    {"reason": "OTHER", "note": None, "trip_id": "T-1-1"},
    {"reason": "LOST", "corrects_ledger_id": 1},
    {"reason": "INPUT_ERROR", "corrects_ledger_id": 1, "trip_id": "T-1-1"},
])
def test_outbound_bad_body_is_400(conn, seeded, change):
    req = out_req(seeded, **change)
    assert stock_mod.check_outbound(req).status == 400
    res = stock_mod.outbound(conn, req, KEY)
    assert (res.status, res.code) == (400, "BAD_REQUEST")
    assert ledger_rows(conn) == []


def test_outbound_other_with_note_is_ok(conn, seeded):
    res = stock_mod.outbound(conn, out_req(seeded, reason="OTHER", note="시험 반출"), KEY)
    assert isinstance(res, OutboundOk)


def test_outbound_unknown_product_is_422(conn, seeded):
    req = OutboundRequest(seeded["accounts"]["admin"], 99999, 1, "LOST", None, None)
    res = stock_mod.outbound(conn, req, KEY)
    assert (res.status, res.code) == (422, "UNKNOWN_PRODUCT")


def test_outbound_waits_for_close_lock(pool, seeded, test_db):
    # 마감 시작 · 확정(7001 배타)과 겹치면 lock_timeout으로 끝난다(웹이 503 BUSY로 바꿈)
    from conftest import _dsn
    holder = psycopg.connect(_dsn(test_db), autocommit=False)
    try:
        holder.execute("SELECT pg_advisory_xact_lock(7001)")
        with pool.connection() as c, pytest.raises(psycopg.errors.LockNotAvailable):
            stock_mod.outbound(c, out_req(seeded), KEY)
    finally:
        holder.rollback()
        holder.close()


def test_outbound_same_key_race_replays_committed(pool, seeded, test_db):
    # 옆 연결이 같은 상품 잠금(7003)을 쥔 채 같은 키 반출 줄을 써 둔다(커밋 전). outbound는 재생 확인
    # (아직 안 보임)을 지나 7003에서 막히고, 옆 연결이 커밋하면 request_id 충돌 → 재생 답
    from conftest import _dsn
    req = out_req(seeded)
    side = psycopg.connect(_dsn(test_db), autocommit=False)
    try:
        side.execute("SELECT pg_advisory_xact_lock(7003, %s)", (req.product_id,))
        lid = side.execute(
            "insert into stock_ledger (product_id, entry_type, change_qty, reason, account_id, "
            "note, request_id) values (%s, 'OUTBOUND', -2, 'LOST', %s, '찾지 못함', %s) "
            "returning ledger_id", (req.product_id, req.account_id, KEY)).fetchone()[0]
        out = []

        def go():
            with pool.connection() as c:
                out.append(stock_mod.outbound(c, req, KEY))
        t = threading.Thread(target=go)
        t.start()
        time.sleep(0.3)  # lock_timeout(0.5초) 안에 커밋
        assert t.is_alive()  # 7003에서 기다리는 중
        side.commit()
        t.join(5)
        assert not t.is_alive()
    finally:
        side.close()
    assert len(out) == 1
    res = out[0]
    assert isinstance(res, OutboundOk) and res.replayed is True
    assert (res.ledger_id, res.stock_qty, res.available_qty) == (lid, 18, 18)


def test_outbound_same_key_race_after_available_shrinks_replays(seeded, test_db):
    # 재고 5에 같은 키 · 같은 본문 반출 4개가 겹친다. 옆 연결이 7003을 쥔 채 줄을 써 둔다(커밋 전).
    # outbound는 첫 재생 확인(아직 안 보임)을 지나 7003에서 기다리고, 옆이 커밋한 뒤에는 가용이 1이라
    # 가용 검사가 먼저면 422로 거절된다. 잠금 뒤 다시 확인해 처음 결과를 돌려줘야 한다(두 번 빠지지 않게)
    from conftest import _dsn
    pid = seeded["products"]["mentos"]
    req = out_req(seeded, qty=4)
    side = psycopg.connect(_dsn(test_db), autocommit=False)
    me = psycopg.connect(_dsn(test_db), autocommit=True)
    try:
        lower_stock(me, pid, 5)
        # 시험이 흔들리지 않게 기다림 한도를 넉넉히 둔다(멈추지 않게 한도는 둔다)
        me.execute("SET lock_timeout = '10s'")
        side.execute("SELECT pg_advisory_xact_lock(7003, %s)", (pid,))
        lid = side.execute(
            "insert into stock_ledger (product_id, entry_type, change_qty, reason, account_id, "
            "note, request_id) values (%s, 'OUTBOUND', -4, 'LOST', %s, '찾지 못함', %s) "
            "returning ledger_id", (pid, req.account_id, KEY)).fetchone()[0]
        out = []
        t = threading.Thread(target=lambda: out.append(stock_mod.outbound(me, req, KEY)))
        t.start()
        time.sleep(1.0)
        assert t.is_alive()  # 7003에서 기다리는 중
        side.commit()
        t.join(15)
        assert not t.is_alive()
        assert len(out) == 1
        res = out[0]
        assert isinstance(res, OutboundOk) and res.replayed is True
        assert (res.ledger_id, res.stock_qty, res.available_qty) == (lid, 1, 1)
        assert stock(me, pid) == 1
        assert len(ledger_rows(me)) == 1
    finally:
        side.close()
        me.close()


def test_outbound_same_key_other_product_race_is_409(pool, seeded, test_db):
    # 다른 상품이라 7003에서는 겹치지 않는다. 같은 키 줄 넣기가 옆 연결 커밋을 기다렸다가 충돌 → 409
    from conftest import _dsn
    req = out_req(seeded)
    side = psycopg.connect(_dsn(test_db), autocommit=False)
    try:
        side.execute(
            "insert into stock_ledger (product_id, entry_type, change_qty, reason, account_id, "
            "note, request_id) values (%s, 'OUTBOUND', -2, 'LOST', %s, '찾지 못함', %s)",
            (seeded["products"]["mygummy"], req.account_id, KEY))
        out = []

        def go():
            with pool.connection() as c:
                out.append(stock_mod.outbound(c, req, KEY))
        t = threading.Thread(target=go)
        t.start()
        time.sleep(0.3)
        assert t.is_alive()  # request_id 줄 넣기가 옆 트랜잭션을 기다리는 중
        side.commit()
        t.join(5)
        assert not t.is_alive()
    finally:
        side.close()
    assert len(out) == 1
    assert (out[0].status, out[0].code) == (409, "IDEMPOTENCY_CONFLICT")
    with pool.connection() as c:
        assert stock(c, req.product_id) == 20


def _overlap(test_db, seeded, first, second):
    """가용 3(재고 5, 운반 건 2)에서 first를 연결 a로 커밋 전까지 쥐고, 그동안 second를 연결 b로 시작한다.

    b는 상품 잠금(7003)에서 기다렸다가 a가 커밋한 뒤 판단한다. 멈추지 않게 b의 잠금 대기에 한도를 둔다.
    (first 결과, second 결과, 끝난 뒤 재고)를 돌려준다.
    """
    from conftest import _dsn
    pid = seeded["products"]["mentos"]
    a = psycopg.connect(_dsn(test_db), autocommit=True)
    b = psycopg.connect(_dsn(test_db), autocommit=True)
    try:
        lower_stock(a, pid, 5)
        trip_of(seeded, a, {"mentos": 2})
        a.execute("SET lock_timeout = '5s'")
        b.execute("SET lock_timeout = '5s'")
        out = []
        with a.transaction():  # 안쪽 트랜잭션이 SAVEPOINT가 되어 바깥이 커밋 전으로 남음
            got = first(a)
            t = threading.Thread(target=lambda: out.append(second(b)))
            t.start()
            time.sleep(0.5)
            assert t.is_alive()  # a의 상품 잠금에서 기다리는 중
        t.join(10)
        assert not t.is_alive()
        assert len(out) == 1
        return got, out[0], stock(a, pid)
    finally:
        a.close()
        b.close()


def test_outbound_then_order_overlap_only_one_passes(seeded, test_db):
    order = OrderRequest(seeded["accounts"]["tester"],
                         (OrderLine(seeded["products"]["mentos"], 2),))
    got, res, left = _overlap(test_db, seeded,
                              lambda c: stock_mod.outbound(c, out_req(seeded, qty=2), KEY),
                              lambda c: place_order(c, order, "B"))
    assert isinstance(got, OutboundOk) and (got.stock_qty, got.available_qty) == (3, 1)
    assert (res.status, res.code) == (422, "OUT_OF_STOCK")
    assert res.detail["items"][0]["stock_qty"] == 1
    assert left == 3


def test_order_then_outbound_overlap_only_one_passes(seeded, test_db):
    order = OrderRequest(seeded["accounts"]["tester"],
                         (OrderLine(seeded["products"]["mentos"], 2),))
    got, res, left = _overlap(test_db, seeded,
                              lambda c: place_order(c, order, "A"),
                              lambda c: stock_mod.outbound(c, out_req(seeded, qty=2), KEY))
    assert isinstance(got, PlaceOk)
    assert (res.status, res.code) == (422, "OVER_AVAILABLE")
    assert res.detail["available_qty"] == 1
    assert left == 5


def test_read_available(conn, seeded):
    p = seeded["products"]
    trip_of(seeded, conn, {"mentos": 2})
    assert stock_mod.read_available(conn, p["mentos"]) == {
        "product_id": p["mentos"], "stock_qty": 20, "available_qty": 18}
    assert stock_mod.read_available(conn, 99999) is None


# ---- 재고 입고 inbound (TT-126) ----
def in_req(seeded, kind="mentos", qty=5, reason="REGULAR", note=None, account="admin"):
    return InboundRequest(seeded["accounts"][account], seeded["products"][kind], qty, reason, note)


def start_close(conn, seeded):
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(7001)")  # 마감 시작은 7001 배타를 먼저 잡는다 (C-13)
        conn.execute("insert into stock_close (started_by, close_kind) values (%s, 'MANUAL')",
                     (seeded["account_id"],))


@pytest.mark.parametrize("change", [
    {"qty": 0}, {"qty": -1}, {"reason": "LOST"}, {"reason": "INPUT_ERROR"},
    {"reason": "OTHER", "note": None}, {"reason": "OTHER", "note": " "},
])
def test_check_inbound_rejects(conn, seeded, change):
    req = in_req(seeded, **change)
    error = stock_mod.check_inbound(req)
    assert (error.status, error.code) == (400, "BAD_REQUEST")
    res = stock_mod.inbound(conn, req, KEY)
    assert (res.status, res.code) == (400, "BAD_REQUEST")
    assert ledger_rows(conn) == []


def test_check_inbound_accepts(seeded):
    assert stock_mod.check_inbound(in_req(seeded, qty=1)) is None
    assert stock_mod.check_inbound(in_req(seeded, reason="ADDITIONAL")) is None
    assert stock_mod.check_inbound(in_req(seeded, reason="OTHER", note="반품")) is None
    assert stock_mod.check_inbound(in_req(seeded, qty=2147483647)) is None


def test_inbound_qty_over_integer_is_400(conn, seeded):
    req = in_req(seeded, qty=2147483647 + 1)
    assert (stock_mod.check_inbound(req).status, stock_mod.check_inbound(req).code) == (
        400, "BAD_REQUEST")
    res = stock_mod.inbound(conn, req, KEY)
    assert (res.status, res.code) == (400, "BAD_REQUEST")
    assert ledger_rows(conn) == []


def test_inbound_stock_overflow_is_400(conn, seeded):
    # 수량은 integer 안이지만 재고 20을 더하면 넘침(원장 트리거의 product UPDATE)
    res = stock_mod.inbound(conn, in_req(seeded, qty=2147483640), KEY)
    assert (res.status, res.code) == (400, "BAD_REQUEST")
    assert ledger_rows(conn) == [] and stock(conn, seeded["products"]["mentos"]) == 20


def test_inbound_writes_one_ledger_row(conn, seeded):
    # 재고 20, 끝나지 않은 운반 건 2 → 가용 18. 5개 입고 → 재고 25, 가용 23
    p = seeded["products"]
    trip_of(seeded, conn, {"mentos": 2})
    res = stock_mod.inbound(conn, in_req(seeded, note="  "), KEY)
    assert isinstance(res, OutboundOk) and res.replayed is False
    assert (res.stock_qty, res.available_qty) == (25, 23)
    assert ledger_rows(conn) == [(p["mentos"], 5, 25, "REGULAR", seeded["accounts"]["admin"],
                                  None, KEY)]
    row = conn.execute("select ledger_id, entry_type, trip_id from stock_ledger "
                       "where request_id = %s", (KEY,)).fetchone()
    assert row == (res.ledger_id, "INBOUND", None)
    assert stock(conn, p["mentos"]) == 25


def test_inbound_strips_note(conn, seeded):
    res = stock_mod.inbound(conn, in_req(seeded, reason="OTHER", note="  반품 "), KEY)
    assert isinstance(res, OutboundOk)
    assert ledger_rows(conn)[0][5] == "반품"


def test_inbound_same_key_same_body_replays(conn, seeded):
    first = stock_mod.inbound(conn, in_req(seeded), KEY)
    again = stock_mod.inbound(conn, in_req(seeded), KEY)
    assert isinstance(again, OutboundOk) and again.replayed is True
    assert (again.ledger_id, again.stock_qty, again.available_qty) == (
        first.ledger_id, first.stock_qty, first.available_qty)
    assert len(ledger_rows(conn)) == 1
    assert stock(conn, seeded["products"]["mentos"]) == 25


@pytest.mark.parametrize("change", [
    {"qty": 6}, {"reason": "ADDITIONAL"}, {"note": "다른 말"}, {"kind": "mygummy"},
    {"account": "tester"},
])
def test_inbound_same_key_other_body_is_409(conn, seeded, change):
    assert isinstance(stock_mod.inbound(conn, in_req(seeded), KEY), OutboundOk)
    res = stock_mod.inbound(conn, in_req(seeded, **change), KEY)
    assert (res.status, res.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert len(ledger_rows(conn)) == 1


def test_inbound_key_of_outbound_is_409(conn, seeded):
    assert isinstance(stock_mod.outbound(conn, out_req(seeded), KEY), OutboundOk)
    res = stock_mod.inbound(conn, in_req(seeded), KEY)
    assert (res.status, res.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert len(ledger_rows(conn)) == 1


def test_inbound_during_close_is_409(conn, seeded):
    start_close(conn, seeded)
    res = stock_mod.inbound(conn, in_req(seeded), KEY)
    assert (res.status, res.code) == (409, "CLOSING")
    assert ledger_rows(conn) == [] and stock(conn, seeded["products"]["mentos"]) == 20


def test_inbound_replays_during_close(conn, seeded):
    # 이미 된 입고의 다시 보냄은 마감이 열려 있어도 처음 결과
    first = stock_mod.inbound(conn, in_req(seeded), KEY)
    start_close(conn, seeded)
    again = stock_mod.inbound(conn, in_req(seeded), KEY)
    assert isinstance(again, OutboundOk) and again.replayed is True
    assert again.ledger_id == first.ledger_id


def test_inbound_waits_for_close_start_then_409(pool, seeded, test_db):
    # 마감 시작이 7001 배타를 쥔 채 커밋 전이면 입고는 기다렸다가 CLOSING
    from conftest import _dsn
    side = psycopg.connect(_dsn(test_db), autocommit=False)
    try:
        side.execute("SELECT pg_advisory_xact_lock(7001)")
        side.execute("insert into stock_close (started_by, close_kind) values (%s, 'MANUAL')",
                     (seeded["account_id"],))
        out = []

        def go():
            with pool.connection() as c:
                out.append(stock_mod.inbound(c, in_req(seeded), KEY))
        t = threading.Thread(target=go)
        t.start()
        time.sleep(0.3)  # lock_timeout(0.5초) 안에 커밋
        assert t.is_alive()  # 7001에서 기다리는 중
        side.commit()
        t.join(5)
        assert not t.is_alive()
    finally:
        side.close()
    assert len(out) == 1
    assert (out[0].status, out[0].code) == (409, "CLOSING")
    with pool.connection() as c:
        assert ledger_rows(c) == []


def test_inbound_same_key_other_product_race_is_409(pool, seeded, test_db):
    # 다른 상품이라 7003에서는 겹치지 않는다. 같은 키 줄 넣기가 옆 연결 커밋을 기다렸다가 충돌 → 409
    from conftest import _dsn
    req = in_req(seeded)
    side = psycopg.connect(_dsn(test_db), autocommit=False)
    try:
        side.execute(
            "insert into stock_ledger (product_id, entry_type, change_qty, reason, account_id, "
            "request_id) values (%s, 'INBOUND', 5, 'REGULAR', %s, %s)",
            (seeded["products"]["mygummy"], req.account_id, KEY))
        out = []

        def go():
            with pool.connection() as c:
                out.append(stock_mod.inbound(c, req, KEY))
        t = threading.Thread(target=go)
        t.start()
        time.sleep(0.3)
        assert t.is_alive()
        side.commit()
        t.join(5)
        assert not t.is_alive()
    finally:
        side.close()
    assert len(out) == 1
    assert (out[0].status, out[0].code) == (409, "IDEMPOTENCY_CONFLICT")
    with pool.connection() as c:
        assert stock(c, req.product_id) == 20


def test_inbound_unknown_product_is_422(conn, seeded):
    req = InboundRequest(seeded["accounts"]["admin"], 99999, 1, "REGULAR")
    res = stock_mod.inbound(conn, req, KEY)
    assert (res.status, res.code) == (422, "UNKNOWN_PRODUCT")


# ---- 반출 "입력 오류": 잘못 넣은 입고 되돌리기 (TT-126) ----
KEY2 = "0b7e2d44-1111-4222-8333-944455556666"
KEY3 = "0b7e2d44-1111-4222-8333-944455557777"


def put_in(conn, seeded, qty=5, key=KEY, kind="mentos"):
    """바로잡을 입고 하나. ledger_id."""
    res = stock_mod.inbound(conn, in_req(seeded, kind=kind, qty=qty), key)
    assert isinstance(res, OutboundOk)
    return res.ledger_id


def fix_req(seeded, ledger_id, qty=5, kind="mentos"):
    return out_req(seeded, kind=kind, qty=qty, reason="INPUT_ERROR", note=None,
                   corrects_ledger_id=ledger_id)


def fix_rows(conn):
    return conn.execute(
        "select entry_type, reason, change_qty, corrects_ledger_id from stock_ledger "
        "where corrects_ledger_id is not null order by ledger_id").fetchall()


def created_at(conn, ledger_id):
    return conn.execute("select created_at from stock_ledger where ledger_id = %s",
                        (ledger_id,)).fetchone()[0]


def confirm_close(conn, seeded, finished_at=None):
    """모든 상품을 장부대로 세어 마감을 확정한다. finished_at이 None이면 지금."""
    admin = seeded["account_id"]
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(7001)")
        close_id = conn.execute(
            "insert into stock_close (started_by, close_kind) values (%s, 'MANUAL') "
            "returning close_id", (admin,)).fetchone()[0]
        conn.execute("update stock_close set hold_acked_at = now(), counting_started_at = now() "
                     "where close_id = %s", (close_id,))
        conn.execute(
            "insert into stock_count (close_id, product_id, counted_qty, book_qty, account_id, "
            "updated_at) select %s, product_id, stock_qty, stock_qty, %s, now() from product",
            (close_id, admin))
        conn.execute(
            "update stock_close set status = 'CONFIRMED', finished_by = %s, "
            "finished_at = coalesce(%s, clock_timestamp()) where close_id = %s",
            (admin, finished_at, close_id))


def test_input_error_corrects_inbound(conn, seeded):
    p = seeded["products"]
    lid = put_in(conn, seeded)
    res = stock_mod.outbound(conn, fix_req(seeded, lid), KEY2)
    assert isinstance(res, OutboundOk) and res.replayed is False
    assert (res.stock_qty, res.available_qty) == (20, 20)
    assert fix_rows(conn) == [("OUTBOUND", "INPUT_ERROR", -5, lid)]
    assert stock(conn, p["mentos"]) == 20


@pytest.mark.parametrize("case, why", [
    ("missing", "MISSING"), ("huge", "MISSING"), ("qty", "QTY_MISMATCH"),
    ("product", "OTHER_PRODUCT"), ("outbound", "NOT_INBOUND"), ("closed", "BEFORE_CLOSE"),
])
def test_input_error_refused(conn, seeded, case, why):
    lid = put_in(conn, seeded)
    req = fix_req(seeded, lid)
    if case == "missing":
        req = fix_req(seeded, lid + 1000)
    elif case == "huge":
        req = fix_req(seeded, 2**70)
    elif case == "qty":
        req = fix_req(seeded, lid, qty=4)
    elif case == "product":
        req = fix_req(seeded, lid, kind="mygummy")
    elif case == "outbound":
        out = stock_mod.outbound(conn, out_req(seeded, qty=5), KEY3)
        req = fix_req(seeded, out.ledger_id)
    else:
        confirm_close(conn, seeded)
    res = stock_mod.outbound(conn, req, KEY2)
    assert (res.status, res.code, res.detail["why"]) == (409, "NOT_CORRECTABLE", why)
    assert fix_rows(conn) == []


@pytest.mark.parametrize("qty", [5, 4, 999])
def test_input_error_during_close_is_closing(conn, seeded, qty):
    # 수량이 틀리거나 가용을 넘어도 마감 중이 먼저
    lid = put_in(conn, seeded)
    start_close(conn, seeded)
    res = stock_mod.outbound(conn, fix_req(seeded, lid, qty=qty), KEY2)
    assert (res.status, res.code) == (409, "CLOSING")
    assert fix_rows(conn) == []


def test_input_error_during_close_unknown_product_is_closing(conn, seeded):
    start_close(conn, seeded)
    req = OutboundRequest(seeded["accounts"]["admin"], 99999, 1, "INPUT_ERROR",
                          corrects_ledger_id=1)
    res = stock_mod.outbound(conn, req, KEY2)
    assert (res.status, res.code) == (409, "CLOSING")


def test_input_error_twice_other_key_is_409(conn, seeded):
    lid = put_in(conn, seeded)
    assert isinstance(stock_mod.outbound(conn, fix_req(seeded, lid), KEY2), OutboundOk)
    res = stock_mod.outbound(conn, fix_req(seeded, lid), KEY3)
    assert (res.status, res.code, res.detail["why"]) == (409, "NOT_CORRECTABLE",
                                                         "ALREADY_CORRECTED")
    assert len(fix_rows(conn)) == 1


def test_input_error_same_key_same_record_replays(conn, seeded):
    lid = put_in(conn, seeded)
    first = stock_mod.outbound(conn, fix_req(seeded, lid), KEY2)
    start_close(conn, seeded)  # 이미 된 정정의 다시 보냄은 마감 중이어도 처음 결과
    again = stock_mod.outbound(conn, fix_req(seeded, lid), KEY2)
    assert isinstance(again, OutboundOk) and again.replayed is True
    assert again.ledger_id == first.ledger_id
    assert len(fix_rows(conn)) == 1


def test_input_error_same_key_other_record_is_409(conn, seeded):
    lid = put_in(conn, seeded)
    other = put_in(conn, seeded, key=KEY3)
    assert isinstance(stock_mod.outbound(conn, fix_req(seeded, lid), KEY2), OutboundOk)
    res = stock_mod.outbound(conn, fix_req(seeded, other), KEY2)
    assert (res.status, res.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert len(fix_rows(conn)) == 1


def test_input_error_unique_race_is_not_correctable(conn, seeded, monkeypatch):
    # 앞 검사를 지난 두 번째 정정은 INSERT의 UNIQUE가 막는다
    lid = put_in(conn, seeded)
    assert isinstance(stock_mod.outbound(conn, fix_req(seeded, lid), KEY2), OutboundOk)
    monkeypatch.setattr(stock_mod, "_already_corrected", lambda _c, _i: False)
    res = stock_mod.outbound(conn, fix_req(seeded, lid), KEY3)
    assert (res.status, res.code, res.detail["why"]) == (409, "NOT_CORRECTABLE",
                                                         "ALREADY_CORRECTED")
    assert len(fix_rows(conn)) == 1
    assert stock(conn, seeded["products"]["mentos"]) == 20


def test_input_error_over_available_is_422(conn, seeded):
    lid = put_in(conn, seeded)
    lower_stock(conn, seeded["products"]["mentos"], -2)  # 재고 25에서 22를 빼 3
    res = stock_mod.outbound(conn, fix_req(seeded, lid), KEY2)
    assert (res.status, res.code) == (422, "OVER_AVAILABLE")
    assert res.detail["available_qty"] == 3
    assert fix_rows(conn) == []


# ---- 정정 고를 목록 correctable_inbound ----
def test_correctable_inbound(conn, seeded):
    pid = seeded["products"]["mentos"]
    # seed의 처음 재고도 INBOUND 한 줄
    first = conn.execute("select ledger_id from stock_ledger where product_id = %s",
                         (pid,)).fetchone()[0]
    before = put_in(conn, seeded, key="k-before")
    edge = put_in(conn, seeded, qty=2, key="k-edge")
    # 확정 마감이 없으면 모든 미정정 입고
    assert [r["ledger_id"] for r in stock_mod.correctable_inbound(conn, pid)] == [edge, before, first]
    # 마감 finished_at과 같은 시각의 입고는 들어간다
    confirm_close(conn, seeded, finished_at=created_at(conn, edge))
    fixed = put_in(conn, seeded, qty=3, key="k-fixed")
    assert isinstance(stock_mod.outbound(conn, fix_req(seeded, fixed, qty=3), KEY2), OutboundOk)
    last = put_in(conn, seeded, qty=4, key="k-last")
    assert isinstance(stock_mod.outbound(conn, out_req(seeded), KEY3), OutboundOk)
    put_in(conn, seeded, key="k-other", kind="mygummy")
    rows = stock_mod.correctable_inbound(conn, pid)
    assert [r["ledger_id"] for r in rows] == [last, edge]
    assert rows[0] == {"ledger_id": last, "created_at": created_at(conn, last).isoformat(),
                       "change_qty": 4, "reason": "REGULAR", "note": None}
    assert [r["ledger_id"] for r in stock_mod.correctable_inbound(conn, pid, limit=1)] == [last]


def test_correctable_inbound_default_limit_is_20(conn, seeded):
    ids = [put_in(conn, seeded, qty=1, key=f"k{i}") for i in range(21)]
    rows = stock_mod.correctable_inbound(conn, seeded["products"]["mentos"])
    assert [r["ledger_id"] for r in rows] == ids[:0:-1]
