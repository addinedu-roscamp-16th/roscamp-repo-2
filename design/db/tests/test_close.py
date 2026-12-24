"""Task 5: 마감 실사 · 확정 검사 · 대기 주문 재확인 (설계 문서 5절 "마감")."""
import datetime as dt
from pathlib import Path

import psycopg
import pytest

from helpers import (cancel_close, confirm_close, ledger, lock_7001, make_account, make_order, make_product, open_counting,
                     set_trip_status, start_close)
from test_constraints import _base, check_no_account_rows


def raises_msg(msg):
    return pytest.raises(psycopg.Error, match=msg)


@pytest.fixture
def acc(conn):
    return make_account(conn)


def _count(conn, close_id, pid, acc, counted, book=None, reason=None):
    conn.execute(
        "insert into stock_count (close_id, product_id, account_id, counted_qty, book_qty, reason) "
        "values (%s, %s, %s, %s, %s, %s)", (close_id, pid, acc, counted, book, reason))


def _confirm(conn, close_id, acc):
    # 처음 설정 값 상품 box_blue(재고 0)도 실사 대상이다. 이 시험들이 보려는 것이 아니라 차이 없이 세어 둔다
    conn.execute(
        "insert into stock_count (close_id, product_id, counted_qty, book_qty, account_id) "
        "select %s, product_id, stock_qty, stock_qty, %s from product p where kind = 'box_blue' "
        "and not exists (select 1 from stock_count c where c.close_id = %s and c.product_id = p.product_id)",
        (close_id, acc, close_id))
    with conn.transaction():
        lock_7001(conn)
        conn.execute("update stock_close set status = 'CONFIRMED', finished_at = now(), finished_by = %s "
                     "where close_id = %s", (acc, close_id))


def _open_counting_sql(conn, close_id):
    with conn.transaction():
        lock_7001(conn)
        conn.execute("update stock_close set counting_started_at = now() where close_id = %s", (close_id,))


def test_insert_only_in_progress(conn, acc):
    with raises_msg("진행 중으로만 시작"):
        conn.execute("insert into stock_close (started_by, status, finished_at) values (%s, 'CONFIRMED', now())", (acc,))


def test_counting_needs_hold_ack(conn, acc):
    cid = start_close(conn, acc)
    with raises_msg("배정 보류 반영 전"):
        _open_counting_sql(conn, cid)


def test_counting_needs_no_in_flight(conn, acc):
    pid = make_product(conn, "cider", 5)
    _, (tid,) = make_order(conn, acc, [{pid: 1}])
    set_trip_status(conn, tid, "FILLING")
    cid = start_close(conn, acc)
    conn.execute("update stock_close set hold_acked_at = now() where close_id = %s", (cid,))
    with raises_msg("진행 중 운반 건이 남음"):
        _open_counting_sql(conn, cid)


def test_split_order_receive_does_not_block_counting(conn, acc):
    # 시작된 나뉜 주문의 남은 RECEIVED는 정지 중 묶이지 않으므로 실사를 막지 않는다 (C-15)
    pid = make_product(conn, "cider", 9)
    _, (t1, _t2) = make_order(conn, acc, [{pid: 4}, {pid: 1}])
    set_trip_status(conn, t1, "SHIPPED")
    cid = start_close(conn, acc)
    conn.execute("update stock_close set hold_acked_at = now() where close_id = %s", (cid,))
    _open_counting_sql(conn, cid)
    assert conn.execute("select counting_started_at is not null from stock_close where close_id = %s",
                        (cid,)).fetchone()[0]


def test_count_rows_only_after_counting_opens(conn, acc):
    pid = make_product(conn, "cider", 5)
    cid = start_close(conn, acc)
    with raises_msg("실사를 열지 않은 마감"):
        _count(conn, cid, pid, acc, 5)


def test_confirm_requires_all_products_counted(conn, acc):
    p1 = make_product(conn, "cider", 5)
    p2 = make_product(conn, "cola", 3)
    cid = start_close(conn, acc)
    open_counting(conn, cid)
    _count(conn, cid, p1, acc, 5, 5)
    _count(conn, cid, p2, acc, None, 3)
    with raises_msg("실사하지 않은 상품이 있음"):
        _confirm(conn, cid, acc)


def test_confirm_requires_row_for_new_product(conn, acc):
    p1 = make_product(conn, "cider", 5)
    cid = start_close(conn, acc)
    make_product(conn, "cola")
    open_counting(conn, cid)
    _count(conn, cid, p1, acc, 5, 5)
    with raises_msg("실사하지 않은 상품이 있음"):
        _confirm(conn, cid, acc)


def test_confirm_requires_reason_for_diff(conn, acc):
    p1 = make_product(conn, "cider", 10)
    cid = start_close(conn, acc)
    open_counting(conn, cid)
    _count(conn, cid, p1, acc, 9, 10)
    with raises_msg("사유 없는 차이가 있음"):
        _confirm(conn, cid, acc)


def test_confirm_flow_adjusts_stock(conn, acc):
    p1 = make_product(conn, "cider", 10)
    cid = start_close(conn, acc)
    open_counting(conn, cid)
    _count(conn, cid, p1, acc, 9, 10, "COUNT_DIFF")
    count_id = conn.execute("select count_id from stock_count where close_id = %s", (cid,)).fetchone()[0]
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(7001)")
        ledger(conn, p1, "CLOSE_ADJUST", -1, count_id=count_id)
        _confirm(conn, cid, acc)
    assert conn.execute("select stock_qty from product where kind = 'cider'").fetchone()[0] == 9


def test_test_run_reason_only_for_ops_resume(conn, acc):
    p1 = make_product(conn, "cider", 10)
    cid = start_close(conn, acc)
    open_counting(conn, cid)
    with raises_msg("시험 영향은 운영 재개 마감에서만"):
        _count(conn, cid, p1, acc, 9, 10, "TEST_RUN")
    cancel_close(conn, cid)
    ops = start_close(conn, acc, "OPS_RESUME")
    open_counting(conn, ops)
    _count(conn, ops, p1, acc, 9, 10, "TEST_RUN")


def _rejects(conn):
    return [r[0] for r in conn.execute("select order_id from fn_recheck_rejects()")]


def _t(minutes):
    return dt.datetime(2026, 11, 19, 9, 0, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minutes)


def test_recheck_cumulative_skip(conn, acc):
    cider = make_product(conn, "cider", 5)
    make_order(conn, acc, [{cider: 3}], order_id="A", created_at=_t(1))
    make_order(conn, acc, [{cider: 4}], order_id="B", created_at=_t(2))
    make_order(conn, acc, [{cider: 2}], order_id="C", created_at=_t(3))
    assert _rejects(conn) == ["B"]


def test_recheck_whole_order_rejected(conn, acc):
    cider = make_product(conn, "cider", 5)
    cola = make_product(conn, "cola", 1)
    make_order(conn, acc, [{cider: 2, cola: 2}], order_id="A", created_at=_t(1))
    make_order(conn, acc, [{cider: 3}], order_id="B", created_at=_t(2))
    assert _rejects(conn) == ["A"]


def test_recheck_ignores_started_orders(conn, acc):
    cider = make_product(conn, "cider", 1)
    _, (t1, _t2) = make_order(conn, acc, [{cider: 4}, {cider: 1}], order_id="S", created_at=_t(1))
    set_trip_status(conn, t1, "SHIPPED")
    assert _rejects(conn) == []


# --- 최종 검토 I-1 · I-2 · I-3 ---

def _counting_close(conn, acc):
    cid = start_close(conn, acc)
    open_counting(conn, cid)
    return cid


def test_confirm_rejects_unapplied_diff(conn, acc):
    p1 = make_product(conn, "cider", 10)
    cid = _counting_close(conn, acc)
    _count(conn, cid, p1, acc, 7, 10, "LOST")
    with raises_msg("재고가 실사 수량과 맞지 않음"):
        _confirm(conn, cid, acc)


def test_confirm_rejects_stock_changed_after_count(conn, acc):
    p1 = make_product(conn, "cider", 10)
    _, (tid,) = make_order(conn, acc, [{p1: 2}])
    cid = _counting_close(conn, acc)
    _count(conn, cid, p1, acc, 9, 10, "LOST")
    ledger(conn, p1, "SHIP", -2, trip_id=tid)            # 늦게 온 출고 보고
    count_id = conn.execute("select count_id from stock_count where close_id = %s", (cid,)).fetchone()[0]
    with raises_msg("재고가 실사 수량과 맞지 않음"):
        with conn.transaction():
            conn.execute("select pg_advisory_xact_lock(7001)")
            ledger(conn, p1, "CLOSE_ADJUST", -1, count_id=count_id)
            _confirm(conn, cid, acc)


def test_close_adjust_requires_exclusive_lock(conn, acc):
    p1 = make_product(conn, "cider", 10)
    cid = _counting_close(conn, acc)
    _count(conn, cid, p1, acc, 9, 10, "LOST")
    count_id = conn.execute("select count_id from stock_count where close_id = %s", (cid,)).fetchone()[0]
    with raises_msg("마감 확정은 배타 잠금을 먼저 잡아야 함"):
        ledger(conn, p1, "CLOSE_ADJUST", -1, count_id=count_id)


def test_confirm_txn_blocks_concurrent_ship(conn, conn_factory, acc):
    p1 = make_product(conn, "cider", 10)
    _, (tid,) = make_order(conn, acc, [{p1: 2}])
    a = conn_factory(autocommit=False)
    b = conn_factory(autocommit=False)
    a.execute("select pg_advisory_xact_lock(7001)")       # 확정 트랜잭션 시작
    b.execute("set lock_timeout = '500ms'")
    with pytest.raises(psycopg.errors.LockNotAvailable):
        ledger(b, p1, "SHIP", -2, trip_id=tid)
    b.rollback()
    a.rollback()


def test_finished_close_frozen(conn, acc):
    other = make_account(conn)
    make_product(conn, "cider", 5)
    cid = start_close(conn, acc)
    confirm_close(conn, cid, acc)
    with raises_msg("끝난 마감은 바꿀 수 없음"):
        conn.execute("update stock_close set finished_by = %s, finished_at = now() where close_id = %s", (other, cid))
    with raises_msg("끝난 마감은 바꿀 수 없음"):
        conn.execute("update stock_close set status = 'IN_PROGRESS', finished_at = null where close_id = %s", (cid,))
    conn.execute("update stock_close set release_acked_at = now() where close_id = %s", (cid,))


def test_cancelled_close_cannot_be_confirmed(conn, acc):
    make_product(conn, "cider", 5)
    cid = _counting_close(conn, acc)
    conn.execute("insert into stock_count (close_id, product_id, account_id, counted_qty, book_qty) "
                 "select %s, product_id, %s, stock_qty, stock_qty from product", (cid, acc))
    cancel_close(conn, cid)
    with raises_msg("끝난 마감은 바꿀 수 없음"):
        _confirm(conn, cid, acc)


# --- 7회차 C-13: 잠금 확인 · 재배정 대기 · book_qty 찍기 · 이력 표 ---

def test_transitions_require_lock_7001(conn, acc):
    make_product(conn, "cider", 5)
    with raises_msg("배타 잠금"):                                   # 시작
        conn.execute("insert into stock_close (started_by) values (%s)", (acc,))
    cid = start_close(conn, acc)
    conn.execute("update stock_close set hold_acked_at = now() where close_id = %s", (cid,))
    with raises_msg("배타 잠금"):                                   # 실사 열기
        conn.execute("update stock_close set counting_started_at = now() where close_id = %s", (cid,))
    _open_counting_sql(conn, cid)
    conn.execute("insert into stock_count (close_id, product_id, account_id, counted_qty) "
                 "select %s, product_id, %s, stock_qty from product", (cid, acc))
    with raises_msg("배타 잠금"):                                   # 확정
        conn.execute("update stock_close set status = 'CONFIRMED', finished_at = now(), finished_by = %s "
                     "where close_id = %s", (acc, cid))
    with raises_msg("배타 잠금"):                                   # 취소
        conn.execute("update stock_close set status = 'CANCELLED', finished_at = now() where close_id = %s", (cid,))
    with conn.transaction():                                        # 잠금을 잡으면 통과
        lock_7001(conn)
        conn.execute("update stock_close set status = 'CANCELLED', finished_at = now() where close_id = %s", (cid,))


def test_ack_only_updates_need_no_lock(conn, acc):
    cid = start_close(conn, acc)
    conn.execute("update stock_close set hold_acked_at = now() where close_id = %s", (cid,))
    confirm_close(conn, cid, acc)
    conn.execute("update stock_close set release_acked_at = now() where close_id = %s", (cid,))


def _reassign_wait_trip(conn, acc, placed):
    pid = make_product(conn, "cider", 5)
    _, (tid,) = make_order(conn, acc, [{pid: 2}])
    set_trip_status(conn, tid, "FILLING_PAUSE", placed={pid: placed})
    return pid, tid


def test_reassign_wait_zero_placed_does_not_block(conn, acc):
    _reassign_wait_trip(conn, acc, 0)
    cid = start_close(conn, acc)
    conn.execute("update stock_close set hold_acked_at = now() where close_id = %s", (cid,))
    _open_counting_sql(conn, cid)
    conn.execute("insert into stock_count (close_id, product_id, account_id, counted_qty) "
                 "select %s, product_id, %s, stock_qty from product", (cid, acc))
    _confirm(conn, cid, acc)


def test_reassign_wait_with_placed_blocks(conn, acc):
    _reassign_wait_trip(conn, acc, 1)
    cid = start_close(conn, acc)
    conn.execute("update stock_close set hold_acked_at = now() where close_id = %s", (cid,))
    with raises_msg("진행 중 운반 건이 남음"):
        _open_counting_sql(conn, cid)


def test_book_qty_stamped_on_save_ignoring_app_value(conn, acc):
    p1 = make_product(conn, "cider", 7)
    cid = _counting_close(conn, acc)
    conn.execute("insert into stock_count (close_id, product_id, account_id, counted_qty, book_qty, in_transit_qty) "
                 "values (%s, %s, %s, 7, 999, 5)", (cid, p1, acc))
    assert conn.execute("select book_qty, in_transit_qty, diff_qty from stock_count where close_id = %s",
                        (cid,)).fetchone() == (7, 0, 0)


def test_book_qty_restamped_on_same_count(conn, acc):
    p1 = make_product(conn, "cider", 7)
    cid = _counting_close(conn, acc)
    _count(conn, cid, p1, acc, 7)
    _bump_stock(conn, p1, -2)                                       # 그 사이 재고가 바뀜 (늦은 출고)
    conn.execute("update stock_count set counted_qty = 7 where close_id = %s and product_id = %s", (cid, p1))
    assert conn.execute("select book_qty from stock_count where close_id = %s", (cid,)).fetchone()[0] == 5


def test_book_qty_kept_on_reason_only_update(conn, acc):
    p1 = make_product(conn, "cider", 7)
    cid = _counting_close(conn, acc)
    _count(conn, cid, p1, acc, 6, None, "LOST")
    _bump_stock(conn, p1, -2)
    conn.execute("update stock_count set reason = 'COUNT_DIFF', book_qty = 999 where close_id = %s", (cid,))
    assert conn.execute("select book_qty, reason from stock_count where close_id = %s",
                        (cid,)).fetchone() == (7, "COUNT_DIFF")


def _bump_stock(conn, pid, delta):
    _, (tid,) = make_order(conn, make_account(conn), [{pid: abs(delta)}])
    ledger(conn, pid, "SHIP", delta, trip_id=tid)


def test_history_request_product_unique(conn, acc):
    p1 = make_product(conn, "cider", 7)
    cid = _counting_close(conn, acc)
    _count(conn, cid, p1, acc, 7)
    count_id = conn.execute("select count_id from stock_count where close_id = %s", (cid,)).fetchone()[0]
    sql = ("insert into stock_count_history (count_id, close_id, product_id, counted_qty, book_qty, account_id, "
           "request_id) values (%s, %s, %s, 7, 7, %s, 'req-1')")
    conn.execute(sql, (count_id, cid, p1, acc))
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(sql, (count_id, cid, p1, acc))


def test_admin_action_new_values(conn, acc):
    for action in ("CLOSE_COUNTING", "ALERT_RESOLVE"):
        conn.execute("insert into admin_action (account_id, action, result) values (%s, %s, 'LOCAL')", (acc, action))


C13_MIGRATE = Path(__file__).resolve().parents[1] / "migrate" / "2026-12-16-c13-close.sql"


def test_c13_migration_applies_twice_on_current_schema(conn):
    sql = C13_MIGRATE.read_text(encoding="utf-8")
    conn.execute(sql)
    conn.execute(sql)
    assert conn.execute("select count(*) from run_state").fetchone()[0] == 1


ES04_MIGRATE = Path(__file__).resolve().parents[1] / "migrate" / "2026-12-16-es04-estop.sql"


def test_es04_migration_applies_twice_on_old_schema(conn, acc):
    # 옛 꼴로 되돌림: ESTOP 없는 사유 CHECK, account_id NOT NULL, 새 CHECK 없음
    conn.execute("alter table admin_action drop constraint if exists ck_admin_action_account")
    conn.execute("alter table admin_action alter column account_id set not null")
    conn.execute("alter table status_history drop constraint ck_status_history_reason, add constraint "
                 "ck_status_history_reason check (reason in ('OUT_OF_STOCK','PICK_FAILED','RECOGNITION_ERROR',"
                 "'ROBOT_FAULT','ARM_FAULT','FLEET_RESTART','USER_CANCEL','NOTHING_TO_FILL','STOCK_RECHECK',"
                 "'FORCED_SHIP','FORCED_PARTIAL','REASSIGN','RETURNED_TO_SHELF','OPERATOR_ABORT'))")
    sql = ES04_MIGRATE.read_text(encoding="utf-8")
    conn.execute(sql)
    conn.execute(sql)
    # 이력 사유 ESTOP이 실제로 들어감
    _, _, order_id, _ = _base(conn)
    conn.execute("insert into status_history (order_id, to_status, reason, actor) "
                 "values (%s, 'HELD', 'ESTOP', 'SYSTEM')", (order_id,))
    # 새 DB와 같은 허용 · 거절
    check_no_account_rows(conn)
    for action in ("CLOSE_COUNTING", "ALERT_RESOLVE", "ESTOP_RELEASE"):   # c13 CHECK 값 유지
        conn.execute("insert into admin_action (account_id, action, result) values (%s, %s, 'LOCAL')", (acc, action))
    assert conn.execute("select is_nullable from information_schema.columns where table_name='admin_action' "
                        "and column_name='account_id'").fetchone()[0] == "YES"


def test_recheck_sees_rl_waiting_order(conn, acc):
    """일반 출고 뒤 RL 운반 건만 접수됨인 주문도 재확인에 든다(7회차 RL 흐름)."""
    cider = make_product(conn, "cider", 5)
    rl = conn.execute("select product_id from product where kind = 'box_blue'").fetchone()[0]
    ledger(conn, rl, "INBOUND", 1, "REGULAR")
    _, (g, _r) = make_order(conn, acc, [{cider: 1}, {rl: 1}], order_id="R", created_at=_t(1))
    set_trip_status(conn, g, "SHIPPED")
    assert _rejects(conn) == []
    ledger(conn, rl, "OUTBOUND", -1, "LOST")
    assert _rejects(conn) == ["R"]
