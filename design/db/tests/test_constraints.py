"""Task 2: CHECK · 부분 UNIQUE · 생성 칼럼 · updated_at (설계 문서 4절)."""
from pathlib import Path

import psycopg
import pytest
from psycopg import errors
from psycopg.types.json import Jsonb

from helpers import ledger, lock_7001, make_account, make_order, make_product

BAD = (errors.CheckViolation, errors.NotNullViolation)


def _base(conn):
    """여러 시험이 쓰는 행: 계정 · 상품 · 주문 · 운반 건 · 마감."""
    acc = make_account(conn)
    pid = make_product(conn, "cider")
    order_id, (trip_id,) = make_order(conn, acc, [{pid: 2}])
    return acc, pid, order_id, trip_id


ROW_SQL = {
    "account": ("insert into account (login_id, password_hash, role) values ('z', 'x', %(v)s)", "role"),
    "orders": ("insert into orders (order_id, account_id, status) values ('O-z', %(acc)s, %(v)s)", "status"),
    "trip": ("insert into trip (trip_id, order_id, seq, status) values ('T-z', %(order)s, 9, %(v)s)", "status"),
    "status_history.reason": (
        "insert into status_history (order_id, to_status, reason, actor) values (%(order)s, 'HELD', %(v)s, 'SYSTEM')",
        None),
    "status_history.actor": (
        "insert into status_history (order_id, to_status, actor) values (%(order)s, 'HELD', %(v)s)", None),
    "alert.level": ("insert into alert (level, code, source, message) values (%(v)s, 'X', 'web', 'm')", None),
    "alert.status": (
        "insert into alert (level, code, source, message, status) values ('INFO', 'X', 'web', 'm', %(v)s)", None),
    "admin_action.action": (
        "insert into admin_action (account_id, action, result) values (%(acc)s, %(v)s, 'LOCAL')", None),
    "admin_action.result": (
        "insert into admin_action (account_id, action, result) values (%(acc)s, 'ESTOP', %(v)s)", None),
    "admin_action.final_result": (
        "insert into admin_action (account_id, action, result, final_result) "
        "values (%(acc)s, 'LOCK_RELEASE', 'ACCEPTED', %(v)s)", None),
    "stock_close.close_kind": (
        "insert into stock_close (started_by, close_kind) values (%(acc)s, %(v)s)", None),
    "stock_count.reason": (
        "insert into stock_count (product_id, account_id, counted_qty, book_qty, reason) "
        "values (%(pid)s, %(acc)s, 1, 2, %(v)s)", None),
    "app_setting.key": ("insert into app_setting (key, value) values (%(v)s, 3) "
                        "on conflict (key) do update set value = excluded.value", None),
}

GOOD = {
    "account": "DEV", "orders": "FILLING_PAUSE", "trip": "HELD", "status_history.reason": "RETURNED_TO_SHELF",
    "status_history.actor": "ADMIN", "alert.level": "WARN", "alert.status": "RESOLVED",
    "admin_action.action": "CHARGE_END", "admin_action.result": "REJECTED",
    "admin_action.final_result": "UNCONFIRMED",
    "stock_close.close_kind": "TEST_ENTRY", "stock_count.reason": "LOST", "app_setting.key": "max_order_items",
}
UNKNOWN = {
    "account": "ROOT", "orders": "REJECTED", "trip": "DONE", "status_history.reason": "OTHER",
    "status_history.actor": "ROBOT", "alert.level": "FATAL", "alert.status": "ACK",
    "admin_action.action": "DELETE_ALL", "admin_action.result": "OK",
    "admin_action.final_result": "ROBOT_TIMEOUT",
    "stock_close.close_kind": "AUTO", "stock_count.reason": "MISC", "app_setting.key": "max_baskets",
}


@pytest.mark.parametrize("name", sorted(ROW_SQL))
def test_value_lists_reject_unknown(conn, name):
    acc, pid, order_id, _ = _base(conn)
    sql = ROW_SQL[name][0]
    with pytest.raises(errors.CheckViolation):
        with conn.transaction():
            lock_7001(conn)                                  # 마감 시작은 7001 배타를 쥐고 와야 하므로 CHECK만 본다
            conn.execute(sql, {"v": UNKNOWN[name], "acc": acc, "order": order_id, "pid": pid})


@pytest.mark.parametrize("name", sorted(ROW_SQL))
def test_value_lists_accept_known(conn, name):
    acc, pid, order_id, _ = _base(conn)
    with conn.transaction():
        lock_7001(conn)
        conn.execute(ROW_SQL[name][0], {"v": GOOD[name], "acc": acc, "order": order_id, "pid": pid})


def _raw_ledger(conn, **cols):
    """트리거 없이도 CHECK만 보게 qty_after를 직접 채움 (Task 4 뒤에는 트리거가 덮어씀)."""
    cols.setdefault("qty_after", 0)
    names = ", ".join(cols)
    marks = ", ".join(["%s"] * len(cols))
    conn.execute(f"insert into stock_ledger ({names}) values ({marks})", list(cols.values()))


def test_ledger_inbound_needs_plus_and_inbound_reason(conn):
    _, pid, _, _ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="INBOUND", change_qty=-1, reason="REGULAR")
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="INBOUND", change_qty=1, reason="DAMAGED")


def test_ledger_outbound_needs_minus(conn):
    _, pid, _, _ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="OUTBOUND", change_qty=1, reason="DAMAGED")
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="OUTBOUND", change_qty=-1, reason="ADDITIONAL")


def test_ledger_reason_only_for_in_out(conn):
    _, pid, _, trip_id = _base(conn)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="SHIP", change_qty=-1, trip_id=trip_id, reason="OTHER", note="n")


def test_ledger_ship_needs_trip(conn):
    _, pid, _, trip_id = _base(conn)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="SHIP", change_qty=-1)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="INBOUND", change_qty=1, reason="REGULAR", trip_id=trip_id)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="SHIP", change_qty=1, trip_id=trip_id)


# E9: 같은 (운반 건, 상품)에 SHIP 줄은 하나. 다른 상품 · 다른 운반 건은 따로 센다
def test_second_ship_row_for_the_same_trip_and_product_is_refused(conn):
    acc = make_account(conn)
    p1 = make_product(conn, "cider", qty=10)
    p2 = make_product(conn, "cola", qty=10)
    _, (t1, t2) = make_order(conn, acc, [{p1: 1, p2: 1}, {p1: 1}])
    ledger(conn, p1, "SHIP", -1, trip_id=t1)
    ledger(conn, p2, "SHIP", -1, trip_id=t1)  # 다른 상품은 됨
    ledger(conn, p1, "SHIP", -1, trip_id=t2)  # 다른 운반 건은 됨
    with pytest.raises(errors.UniqueViolation):
        ledger(conn, p1, "SHIP", -1, trip_id=t1)


def test_ledger_adjust_needs_count(conn):
    _, pid, _, _ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="SPOT_ADJUST", change_qty=-1)


def test_ledger_input_error_needs_corrects(conn):
    _, pid, _, _ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="OUTBOUND", change_qty=-1, reason="INPUT_ERROR")
    _raw_ledger(conn, product_id=pid, entry_type="INBOUND", change_qty=5, reason="REGULAR")
    first = conn.execute("select min(ledger_id) from stock_ledger").fetchone()[0]
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="OUTBOUND", change_qty=-1, reason="DAMAGED",
                    corrects_ledger_id=first)


def test_ledger_other_needs_note(conn):
    _, pid, _, _ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="INBOUND", change_qty=1, reason="OTHER")


def test_ledger_change_qty_nonzero(conn):
    _, pid, _, _ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        _raw_ledger(conn, product_id=pid, entry_type="SPOT_ADJUST", change_qty=0, count_id=None)


def test_trip_item_placed_plus_missing_le_ordered(conn):
    acc, pid, _, _ = _base(conn)
    _, (tid,) = make_order(conn, acc, [{pid: 4}])
    with pytest.raises(errors.CheckViolation):
        conn.execute("update trip_item set qty_placed = 3, qty_missing = 2 where trip_id = %s", (tid,))
    conn.execute("update trip_item set qty_placed = 3, qty_missing = 1 where trip_id = %s", (tid,))


def test_stock_close_finished_iff_not_in_progress(conn):
    acc, *_ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        conn.execute("insert into stock_close (started_by, finished_at) values (%s, now())", (acc,))


def test_ops_resume_has_no_starter_and_cannot_cancel(conn):
    acc, *_ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        with conn.transaction():
            lock_7001(conn)
            conn.execute("insert into stock_close (started_by, close_kind) values (%s, 'OPS_RESUME')", (acc,))
    with pytest.raises(errors.CheckViolation):
        with conn.transaction():
            lock_7001(conn)
            conn.execute("insert into stock_close (started_by, close_kind) values (null, 'MANUAL')")
    with conn.transaction():
        lock_7001(conn)
        cid = conn.execute("insert into stock_close (close_kind) values ('OPS_RESUME') returning close_id").fetchone()[0]
    with pytest.raises(errors.CheckViolation):
        with conn.transaction():
            lock_7001(conn)
            conn.execute("update stock_close set status = 'CANCELLED', finished_at = now() where close_id = %s", (cid,))


def test_only_one_open_close(conn):
    acc, *_ = _base(conn)
    with conn.transaction():
        lock_7001(conn)
        conn.execute("insert into stock_close (started_by) values (%s)", (acc,))
    with pytest.raises(errors.UniqueViolation):
        with conn.transaction():
            lock_7001(conn)
            conn.execute("insert into stock_close (started_by) values (%s)", (acc,))


def test_one_open_low_stock_alert_per_product(conn):
    _, pid, _, _ = _base(conn)
    sql = "insert into alert (level, code, source, message, product_id) values ('WARN', %s, 'web', 'm', %s) returning alert_id"
    aid = conn.execute(sql, ("LOW_STOCK", pid)).fetchone()[0]
    with pytest.raises(errors.UniqueViolation):
        conn.execute(sql, ("LOW_STOCK", pid))
    conn.execute(sql, ("OUT_OF_STOCK", pid))
    conn.execute(sql, ("OUT_OF_STOCK", pid))
    conn.execute("update alert set status = 'RESOLVED', resolved_at = now() where alert_id = %s", (aid,))
    conn.execute(sql, ("LOW_STOCK", pid))


def test_diff_qty_generated(conn):
    acc, pid, _, _ = _base(conn)
    diff = conn.execute(
        "insert into stock_count (product_id, account_id, counted_qty, book_qty, in_transit_qty) "
        "values (%s, %s, 7, 10, 2) returning diff_qty", (pid, acc)).fetchone()[0]
    assert diff == -1


def test_counted_qty_nullable_while_counting(conn):
    acc, pid, _, _ = _base(conn)
    conn.execute("insert into stock_count (product_id, account_id) values (%s, %s)", (pid, acc))


def test_app_setting_value_positive(conn):
    with pytest.raises(errors.CheckViolation):
        conn.execute("insert into app_setting (key, value) values ('basket_capacity', 0)")


def test_run_state_starts_paused(conn):
    """처음 줄은 PAUSE, updated_by는 NULL (D-11a)."""
    assert conn.execute("select id, run_mode, updated_by from run_state").fetchall() == [(1, "PAUSE", None)]


def test_run_state_rejects_stop(conn):
    with pytest.raises(errors.CheckViolation):
        conn.execute("update run_state set run_mode = 'STOP'")


def test_run_state_has_one_row(conn):
    with pytest.raises(errors.CheckViolation):
        conn.execute("insert into run_state (id, run_mode) values (2, 'RUN')")
    with pytest.raises(errors.UniqueViolation):
        conn.execute("insert into run_state (id, run_mode) values (1, 'RUN')")


def test_run_state_updated_at_moves(conn):
    before = conn.execute("select updated_at from run_state").fetchone()[0]
    conn.execute("select pg_sleep(0.01)")
    conn.execute("update run_state set run_mode = 'RUN'")
    after = conn.execute("select updated_at from run_state").fetchone()[0]
    assert after > before


@pytest.mark.parametrize("sql", [
    "update product set low_stock_threshold = -1",
    "update trip_item set qty_ordered = 0",
    "update trip set seq = 0",
    "update order_item set qty_ordered = 0",
    "update trip_item set qty_placed = -1",
    "insert into stock_count (product_id, account_id, counted_qty) values (%(pid)s, %(acc)s, -1)",
    "insert into stock_count (product_id, account_id, book_qty) values (%(pid)s, %(acc)s, -1)",
    "insert into stock_count (product_id, account_id, in_transit_qty) values (%(pid)s, %(acc)s, -1)",
])
def test_nonnegative_columns(conn, sql):
    acc, pid, _, _ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        conn.execute(sql, {"pid": pid, "acc": acc})


def test_stock_qty_and_qty_after_nonnegative(conn):
    _, pid, _, _ = _base(conn)
    names = {r[0] for r in conn.execute(
        "select conname from pg_constraint where conname in ('ck_product_stock_qty', 'ck_stock_ledger_qty_after')")}
    assert names == {"ck_product_stock_qty", "ck_stock_ledger_qty_after"}


def test_updated_at_moves_on_update(conn):
    _, _, order_id, _ = _base(conn)
    before = conn.execute("select updated_at from orders where order_id = %s", (order_id,)).fetchone()[0]
    conn.execute("select pg_sleep(0.01)")
    conn.execute("update orders set status = 'ASSIGNED' where order_id = %s", (order_id,))
    after = conn.execute("select updated_at from orders where order_id = %s", (order_id,)).fetchone()[0]
    assert after > before


# 사유 코드는 contract 이름 (통신 규칙 #37): 옛 이름은 거절, 새 이름은 받음
@pytest.mark.parametrize("reason", ["RECOGNITION_ERROR", "ROBOT_FAULT", "ARM_FAULT", "FLEET_RESTART", "NOTHING_TO_FILL", "OPERATOR_ABORT"])
def test_history_reason_contract_names(conn, reason):
    _, _, order_id, _ = _base(conn)
    conn.execute("insert into status_history (order_id, to_status, reason, actor) values (%s, 'HELD', %s, 'SYSTEM')",
                 (order_id, reason))


@pytest.mark.parametrize("reason", ["VISION_MISS", "PODE_FAULT", "PHODY_FAULT"])
def test_history_reason_old_names_rejected(conn, reason):
    _, _, order_id, _ = _base(conn)
    with pytest.raises(errors.CheckViolation):
        conn.execute("insert into status_history (order_id, to_status, reason, actor) values (%s, 'HELD', %s, 'SYSTEM')",
                     (order_id, reason))


def test_count_reason_recognition_error(conn):
    acc, pid, _, _ = _base(conn)
    conn.execute("insert into stock_count (product_id, account_id, counted_qty, book_qty, reason) "
                 "values (%s, %s, 1, 2, 'RECOGNITION_ERROR')", (pid, acc))
    with pytest.raises(errors.CheckViolation):
        conn.execute("insert into stock_count (product_id, account_id, counted_qty, book_qty, reason) "
                     "values (%s, %s, 1, 2, 'VISION_MISS')", (pid, acc))


def test_trip_report_no_filled_together(conn):
    _, _, _, trip_id = _base(conn)
    with pytest.raises(errors.CheckViolation):
        conn.execute("update trip set report_epoch = 1 where trip_id = %s", (trip_id,))
    conn.execute("update trip set report_epoch = 1, report_n = 7 where trip_id = %s", (trip_id,))


def test_bridge_session_epoch_positive(conn):
    with pytest.raises(errors.CheckViolation):
        conn.execute("insert into bridge_session (node, epoch, boot_id) values ('fleet', 0, 'b')")
    conn.execute("insert into bridge_session (node, epoch, boot_id) values ('fleet', 1, 'b')")


# 같은 번호는 한 줄만 (통신 규칙 #37): 주문 Idempotency-Key, 알림 event_id, 관리 명령 request_id
def test_idempotency_keys_unique(conn):
    acc, _, order_id, _ = _base(conn)
    conn.execute("update orders set idem_key = 'k1' where order_id = %s", (order_id,))
    with pytest.raises(errors.UniqueViolation):
        conn.execute("insert into orders (order_id, account_id, status, idem_key) values ('O-z', %s, 'RECEIVED', 'k1')",
                     (acc,))
    conn.execute("insert into alert (level, code, source, message, event_id) values ('WARN', 'X', 'fleet', 'm', 'e1')")
    with pytest.raises(errors.UniqueViolation):
        conn.execute("insert into alert (level, code, source, message, event_id) values ('WARN', 'X', 'fleet', 'm', 'e1')")
    conn.execute("insert into admin_action (account_id, action, result, request_id) values (%s, 'LOCK_RELEASE', 'SENT', 'r1')",
                 (acc,))
    with pytest.raises(errors.UniqueViolation):
        conn.execute("insert into admin_action (account_id, action, result, request_id) "
                     "values (%s, 'LOCK_RELEASE', 'SENT', 'r1')", (acc,))


# 이미 있는 DB의 admin_action CHECK에 ABORT_TRIP을 더하는 마이그레이션 (C-04, U-02). 줄은 그대로 남아야 한다
MIGRATE = Path(__file__).resolve().parents[1] / "migrate" / "2026-12-08-admin-action-abort-trip.sql"
OLD_ACTIONS = ("'RESUME_FILL', 'MARK_MISSING', 'FORCE_SHIP', 'FORCE_PARTIAL', 'RETURN_TO_SHELF', "
               "'CONFIRM_CLEAR', 'REINSTATE', 'FAULT_RESOLVED', 'RESUME_ARM', 'ARM_RECOVER', 'LOCK_RELEASE', "
               "'LOCK_ENGAGE', 'SERVICE_PAUSE', 'SERVICE_RESUME', 'ESTOP', 'ESTOP_RELEASE', 'SETTING_CHANGE', "
               "'CLOSE_START', 'CLOSE_CONFIRM', 'CLOSE_CANCEL', 'MOCK_SCENARIO', 'MOCK_ORDER', 'FORCE_CONDITION', "
               "'FORCE_STATE', 'FORCE_CLEAR', 'CHARGE_END'")


def test_migration_adds_abort_trip_and_keeps_rows(conn):
    acc = make_account(conn)
    insert = "insert into admin_action (account_id, action, result) values (%s, %s, 'LOCAL')"
    conn.execute("alter table admin_action drop constraint ck_admin_action_action, "
                 f"add constraint ck_admin_action_action check (action in ({OLD_ACTIONS}))")
    conn.execute(insert, (acc, "FORCE_PARTIAL"))
    with pytest.raises(errors.CheckViolation):
        conn.execute(insert, (acc, "ABORT_TRIP"))
    conn.execute(MIGRATE.read_text(encoding="utf-8"))
    assert conn.execute("select count(*) from admin_action where action = 'FORCE_PARTIAL'").fetchone()[0] == 1
    conn.execute(insert, (acc, "ABORT_TRIP"))
    with pytest.raises(errors.CheckViolation):
        conn.execute(insert, (acc, "DELETE_ALL"))


# 이미 있는 DB의 admin_action CHECK에 MANUAL_SHIP을 더하는 마이그레이션 (C-05). 줄은 그대로 남아야 한다
MIGRATE_MANUAL_SHIP = (Path(__file__).resolve().parents[1] / "migrate"
                       / "2026-12-10-admin-action-manual-ship.sql")


def test_migration_adds_manual_ship_and_keeps_rows(conn):
    acc = make_account(conn)
    insert = "insert into admin_action (account_id, action, result) values (%s, %s, 'LOCAL')"
    old = OLD_ACTIONS.replace("'FORCE_PARTIAL',", "'FORCE_PARTIAL', 'ABORT_TRIP',")
    conn.execute("alter table admin_action drop constraint ck_admin_action_action, "
                 f"add constraint ck_admin_action_action check (action in ({old}))")
    conn.execute(insert, (acc, "FORCE_PARTIAL"))
    with pytest.raises(errors.CheckViolation):
        conn.execute(insert, (acc, "MANUAL_SHIP"))
    conn.execute(MIGRATE_MANUAL_SHIP.read_text(encoding="utf-8"))
    assert conn.execute("select count(*) from admin_action where action = 'FORCE_PARTIAL'").fetchone()[0] == 1
    conn.execute(insert, (acc, "MANUAL_SHIP"))
    with pytest.raises(errors.CheckViolation):
        conn.execute(insert, (acc, "DELETE_ALL"))


# 이미 있는 DB의 admin_action CHECK에 REQUEUE_TRIP을 더하는 마이그레이션 (C-01 ④). 줄은 그대로 남아야 한다
MIGRATE_REQUEUE_TRIP = (Path(__file__).resolve().parents[1] / "migrate"
                        / "2026-12-10-admin-action-requeue-trip.sql")


def test_migration_adds_requeue_trip_and_keeps_rows(conn):
    acc = make_account(conn)
    insert = "insert into admin_action (account_id, action, result) values (%s, %s, 'LOCAL')"
    old = OLD_ACTIONS.replace("'FORCE_PARTIAL',", "'FORCE_PARTIAL', 'ABORT_TRIP', 'MANUAL_SHIP',")
    conn.execute("alter table admin_action drop constraint ck_admin_action_action, "
                 f"add constraint ck_admin_action_action check (action in ({old}))")
    conn.execute(insert, (acc, "MANUAL_SHIP"))
    with pytest.raises(errors.CheckViolation):
        conn.execute(insert, (acc, "REQUEUE_TRIP"))
    conn.execute(MIGRATE_REQUEUE_TRIP.read_text(encoding="utf-8"))
    assert conn.execute("select count(*) from admin_action where action = 'MANUAL_SHIP'").fetchone()[0] == 1
    conn.execute(insert, (acc, "REQUEUE_TRIP"))
    with pytest.raises(errors.CheckViolation):
        conn.execute(insert, (acc, "DELETE_ALL"))


# 이미 있는 DB의 admin_action CHECK에 RL_BASKET_READY를 더하는 마이그레이션 (RL 계획 2, 주문 DB v1.6).
# 옛 CHECK = c13 목록(2026-12-16-c13-close.sql). 줄은 그대로 남고, 두 번 돌려도 오류가 없어야 한다
MIGRATE_RL_BASKET_READY = (Path(__file__).resolve().parents[1] / "migrate"
                           / "2026-12-23-admin-action-rl-basket-ready.sql")
C13_ACTIONS = OLD_ACTIONS.replace(
    "'FORCE_PARTIAL',", "'FORCE_PARTIAL', 'ABORT_TRIP', 'REQUEUE_TRIP', 'MANUAL_SHIP',").replace(
    "'CLOSE_START',", "'CLOSE_START', 'CLOSE_COUNTING', 'ALERT_RESOLVE',")


def test_migration_adds_rl_basket_ready_and_keeps_rows(conn):
    acc = make_account(conn)
    insert = "insert into admin_action (account_id, action, result) values (%s, %s, 'LOCAL')"
    conn.execute("alter table admin_action drop constraint ck_admin_action_action, "
                 f"add constraint ck_admin_action_action check (action in ({C13_ACTIONS}))")
    conn.execute(insert, (acc, "MANUAL_SHIP"))
    conn.execute(insert, (acc, "ALERT_RESOLVE"))
    with pytest.raises(errors.CheckViolation):
        conn.execute(insert, (acc, "RL_BASKET_READY"))
    conn.execute(MIGRATE_RL_BASKET_READY.read_text(encoding="utf-8"))
    conn.execute(MIGRATE_RL_BASKET_READY.read_text(encoding="utf-8"))   # 두 번 돌려도 된다
    assert conn.execute("select count(*) from admin_action where action in ('MANUAL_SHIP', 'ALERT_RESOLVE')"
                        ).fetchone()[0] == 2
    conn.execute(insert, (acc, "RL_BASKET_READY"))
    with pytest.raises(errors.CheckViolation):
        conn.execute(insert, (acc, "DELETE_ALL"))


def test_new_db_accepts_rl_basket_ready(conn):
    acc = make_account(conn)
    conn.execute("insert into admin_action (account_id, action, result) values (%s, 'RL_BASKET_READY', 'LOCAL')",
                 (acc,))


# 계정 없는 비상정지 기록 줄 (7회차 ES-04 D-02, ck_admin_action_account). 새 DB 시험과 es04 마이그레이션 시험이 같이 쓴다
NO_ACCOUNT_ALLOWED = [
    ("ESTOP", None, "LOCAL", {"source": "ADMIN", "stamp": {"sec": 1, "nanosec": 2}}),
    ("SERVICE_PAUSE", None, "LOCAL", {"from": "RUN", "to": "PAUSE", "via": "estop"}),
]
NO_ACCOUNT_REJECTED = [
    ("ESTOP", None, "LOCAL", {"source": "ADMIN"}),                       # stamp 없음
    ("ESTOP", "k-1", "LOCAL", {"stamp": {"sec": 1, "nanosec": 0}}),       # request_id 있음
    ("ESTOP", None, "SENT", {"stamp": {"sec": 1, "nanosec": 0}}),         # LOCAL 아님
    ("SERVICE_PAUSE", None, "LOCAL", {"from": "RUN", "to": "PAUSE"}),     # via 없음 (NULL -> IS TRUE로 거절)
    ("SERVICE_PAUSE", None, "LOCAL", {"via": "close"}),                  # 다른 via
    ("SERVICE_RESUME", None, "LOCAL", {"via": "estop"}),                 # 다른 action
    ("ESTOP_RELEASE", None, "LOCAL", {"stamp": {"sec": 1, "nanosec": 0}}),
]
_NO_ACCOUNT = "insert into admin_action (account_id, action, request_id, result, payload) values (NULL, %s, %s, %s, %s)"


def check_no_account_rows(conn):
    for row in NO_ACCOUNT_ALLOWED:
        conn.execute(_NO_ACCOUNT, (*row[:3], Jsonb(row[3])))
    for row in NO_ACCOUNT_REJECTED:
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(_NO_ACCOUNT, (*row[:3], Jsonb(row[3])))


def test_history_reason_estop(conn):
    _, _, order_id, _ = _base(conn)
    conn.execute("insert into status_history (order_id, to_status, reason, actor) "
                 "values (%s, 'HELD', 'ESTOP', 'SYSTEM')", (order_id,))


def test_admin_action_without_account(conn):
    check_no_account_rows(conn)
