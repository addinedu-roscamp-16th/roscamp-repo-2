"""Task 6: 상태 변경 NOTIFY · ws_event · 운영 설정 처음 값 (설계 문서 5절 "화면 전달", 4.13)."""
import json
from pathlib import Path

import pytest

from helpers import make_account, make_order, make_product, set_trip_status, start_close


def _listen(conn_factory):
    lc = conn_factory()
    lc.execute("listen ifp_events")
    return lc


def _drain(lc):
    return [json.loads(n.payload) for n in lc.notifies(timeout=0.5, stop_after=50)]


def _no_seq(msgs):
    return [{k: v for k, v in m.items() if k != "seq"} for m in msgs]


def test_trip_status_change_notifies(conn, conn_factory):
    acc = make_account(conn)
    pid = make_product(conn, "cider")
    _, (tid,) = make_order(conn, acc, [{pid: 1}])
    lc = _listen(conn_factory)
    with conn.transaction():  # autocommit 연결이라 한 트랜잭션으로 묶어야 커밋 때 마지막 수량이 실린다
        set_trip_status(conn, tid, "FILLING", placed={pid: 1})
    got = _drain(lc)
    assert _no_seq(got) == [{"t": "trip_changed", "id": tid, "status": "FILLING"}]
    typ, data = conn.execute("select type, data from ws_event where seq = %s", (got[0]["seq"],)).fetchone()
    assert typ == "trip_changed" and data["items"] == [
        {"product_id": pid, "qty_ordered": 1, "qty_placed": 1, "qty_missing": 0}]
    assert (data["trip_id"], data["order_id"], data["status"], data["robot_id"]) == (tid, tid.rsplit("-", 1)[0], "FILLING", None)


def test_order_insert_notifies(conn, conn_factory):
    acc = make_account(conn)
    pid = make_product(conn, "cider")
    lc = _listen(conn_factory)
    order_id, (tid,) = make_order(conn, acc, [{pid: 1}])
    got = _no_seq(_drain(lc))
    assert {"t": "order_changed", "id": order_id, "status": "RECEIVED"} in got
    assert {"t": "trip_changed", "id": tid, "status": "RECEIVED"} in got


def test_no_notify_when_status_unchanged(conn, conn_factory):
    acc = make_account(conn)
    pid = make_product(conn, "cider")
    order_id, (tid,) = make_order(conn, acc, [{pid: 1}])
    lc = _listen(conn_factory)
    conn.execute("update trip set first_assigned_at = now() where trip_id = %s", (tid,))  # 로봇 · 보고 번호는 사건 대상(C-03)
    conn.execute("update orders set finished_at = null where order_id = %s", (order_id,))
    assert _drain(lc) == []


ALERT_KEYS = {"alert_id", "level", "code", "message", "order_id", "trip_id", "robot_id", "product_id",
              "detail", "created_at"}


def test_alert_insert_is_alert_raised(conn, conn_factory):
    pid = make_product(conn, "cider")
    _, (tid,) = make_order(conn, make_account(conn), [{pid: 1}])
    lc = _listen(conn_factory)
    aid = conn.execute(
        "insert into alert (level, code, source, message, trip_id, detail) "
        "values ('WARN', 'X', 'web', 'm', %s, '{\"k\": 1}') returning alert_id", (tid,)).fetchone()[0]
    got = _drain(lc)
    assert _no_seq(got) == [{"t": "alert_raised", "id": str(aid)}]
    typ, data = conn.execute("select type, data from ws_event where seq = %s", (got[0]["seq"],)).fetchone()
    assert typ == "alert_raised" and set(data) == ALERT_KEYS
    assert data["alert_id"] == aid and isinstance(data["alert_id"], int)
    assert (data["level"], data["code"], data["message"], data["trip_id"]) == ("WARN", "X", "m", tid)
    assert data["detail"] == {"k": 1} and data["created_at"] and data["robot_id"] is None


def test_alert_resolved_only_when_status_becomes_resolved(conn, conn_factory):
    aid = conn.execute("insert into alert (level, code, source, message) values ('WARN', 'X', 'web', 'm') "
                       "returning alert_id").fetchone()[0]
    lc = _listen(conn_factory)
    conn.execute("update alert set detail = '{\"a\": 2}' where alert_id = %s", (aid,))
    assert _drain(lc) == []
    conn.execute("update alert set status = 'RESOLVED', resolved_at = now() where alert_id = %s", (aid,))
    got = _drain(lc)
    assert _no_seq(got) == [{"t": "alert_resolved", "id": str(aid)}]
    typ, data = conn.execute("select type, data from ws_event where seq = %s", (got[0]["seq"],)).fetchone()
    assert typ == "alert_resolved" and set(data) == {"alert_id", "code", "resolved_at"}
    assert (data["alert_id"], data["code"]) == (aid, "X") and data["resolved_at"] is not None


def test_close_notifies_without_seq(conn, conn_factory):
    acc = make_account(conn)
    lc = _listen(conn_factory)
    cid = start_close(conn, acc)
    got = _drain(lc)
    assert got == [{"t": "stock_close", "id": str(cid), "status": "IN_PROGRESS"}]
    assert conn.execute("select count(*) from ws_event where type = 'stock_close'").fetchone()[0] == 0


def test_trip_changed_carries_hold_reason_only_while_held(conn):
    acc = make_account(conn)
    pid = make_product(conn, "cider")
    order_id, (tid,) = make_order(conn, acc, [{pid: 1}])

    def last():
        return conn.execute("select data from ws_event where type = 'trip_changed' and data ->> 'trip_id' = %s "
                            "order by seq desc limit 1", (tid,)).fetchone()[0]

    assert last()["hold_reason"] is None  # RECEIVED로 만든 처음 사건
    with conn.transaction():
        conn.execute("update trip set status = 'HELD' where trip_id = %s", (tid,))
        conn.execute("insert into status_history (order_id, trip_id, from_status, to_status, reason, actor) "
                     "values (%s, %s, 'RECEIVED', 'HELD', 'ARM_FAULT', 'SYSTEM')", (order_id, tid))
    assert last()["hold_reason"] == "ARM_FAULT" and last()["status"] == "HELD"
    with conn.transaction():
        conn.execute("update trip set status = 'ASSIGNED' where trip_id = %s", (tid,))
        conn.execute("insert into status_history (order_id, trip_id, from_status, to_status, actor) "
                     "values (%s, %s, 'HELD', 'ASSIGNED', 'SYSTEM')", (order_id, tid))
    assert last()["hold_reason"] is None and last()["status"] == "ASSIGNED"


def _paused_trip(conn, robot="r1"):
    acc = make_account(conn)
    pid = make_product(conn, "cider")
    order_id, (tid,) = make_order(conn, acc, [{pid: 1}])
    conn.execute("update trip set status = 'FILLING_PAUSE', robot_id = %s, report_epoch = 1, report_n = 1 "
                 "where trip_id = %s", (robot, tid))
    return order_id, tid


def _trip_events(conn, tid):
    return conn.execute("select count(*) from ws_event where type = 'trip_changed' and data ->> 'trip_id' = %s",
                        (tid,)).fetchone()[0]


def test_trip_robot_only_change_notifies(conn):
    _, tid = _paused_trip(conn)
    before = _trip_events(conn, tid)
    conn.execute("update trip set robot_id = NULL where trip_id = %s", (tid,))
    assert _trip_events(conn, tid) == before + 1


def test_trip_report_number_only_change_notifies(conn):
    _, tid = _paused_trip(conn)
    before = _trip_events(conn, tid)
    conn.execute("update trip set report_n = 2 where trip_id = %s", (tid,))
    assert _trip_events(conn, tid) == before + 1


def test_trip_unrelated_update_does_not_notify(conn):
    _, tid = _paused_trip(conn)
    before = _trip_events(conn, tid)
    conn.execute("update trip set first_assigned_at = now() where trip_id = %s", (tid,))
    assert _trip_events(conn, tid) == before


def test_trip_changed_carries_pause_reason_only_while_paused(conn):
    acc = make_account(conn)
    pid = make_product(conn, "cider")
    order_id, (tid,) = make_order(conn, acc, [{pid: 1}])

    def last():
        return conn.execute("select data from ws_event where type = 'trip_changed' and data ->> 'trip_id' = %s "
                            "order by seq desc limit 1", (tid,)).fetchone()[0]

    assert last()["pause_reason"] is None
    with conn.transaction():
        conn.execute("update trip set status = 'FILLING_PAUSE' where trip_id = %s", (tid,))
        conn.execute("insert into status_history (order_id, trip_id, from_status, to_status, reason, actor) "
                     "values (%s, %s, 'FILLING', 'FILLING_PAUSE', 'OUT_OF_STOCK', 'SYSTEM')", (order_id, tid))
    assert last()["pause_reason"] == "OUT_OF_STOCK" and last()["status"] == "FILLING_PAUSE"
    assert last()["hold_reason"] is None
    with conn.transaction():
        conn.execute("update trip set status = 'FILLING' where trip_id = %s", (tid,))
        conn.execute("insert into status_history (order_id, trip_id, from_status, to_status, actor) "
                     "values (%s, %s, 'FILLING_PAUSE', 'FILLING', 'SYSTEM')", (order_id, tid))
    assert last()["pause_reason"] is None and last()["status"] == "FILLING"


def test_insert_in_one_tx_carries_items(conn_factory):
    # 한 트랜잭션: orders -> trip(RECEIVED) -> trip_item 순서. 커밋 때 돌므로 items가 채워진다.
    c = conn_factory(autocommit=False)
    acc = make_account(c)
    pid = make_product(c, "cider")
    c.commit()
    lc = _listen(conn_factory)
    order_id, (tid,) = make_order(c, acc, [{pid: 2}])
    c.commit()
    got = _drain(lc)
    assert [m["t"] for m in got].count("trip_changed") == 1
    rows = dict(c.execute("select type, data from ws_event").fetchall())
    assert rows["trip_changed"]["items"] == [{"product_id": pid, "qty_ordered": 2, "qty_placed": 0, "qty_missing": 0}]
    assert rows["order_changed"] == {"order_id": order_id, "status": "RECEIVED", "account_id": acc}


def test_rollback_writes_no_event(conn_factory):
    c = conn_factory(autocommit=False)
    acc = make_account(c)
    pid = make_product(c, "cider")
    c.commit()
    before = c.execute("select count(*) from ws_event").fetchone()[0]
    lc = _listen(conn_factory)
    make_order(c, acc, [{pid: 1}])
    c.rollback()
    assert _drain(lc) == []
    assert c.execute("select count(*) from ws_event").fetchone()[0] == before


def test_ws_event_seq_increases_and_web_insert_notifies(conn, conn_factory):
    lc = _listen(conn_factory)
    s1 = conn.execute("insert into ws_event (type, data) values ('command_result', '{\"request_id\": \"r1\"}') "
                      "returning seq").fetchone()[0]
    s2 = conn.execute("insert into ws_event (type, data) values ('command_result', '{}') returning seq").fetchone()[0]
    assert s2 > s1
    assert _drain(lc) == [{"seq": s1, "t": "command_result"}, {"seq": s2, "t": "command_result"}]


def test_ws_event_rolled_back_with_change(conn_factory):
    c = conn_factory(autocommit=False)
    acc = make_account(c)
    pid = make_product(c, "cider")
    c.commit()
    lc = _listen(conn_factory)
    make_order(c, acc, [{pid: 1}])
    c.rollback()
    assert _drain(lc) == []
    assert c.execute("select count(*) from ws_event").fetchone()[0] == 0


def test_initial_settings(conn):
    rows = dict(conn.execute("select key, value from app_setting").fetchall())
    assert rows == {"basket_capacity": 4, "max_order_items": 8}


# ---- 운반 건 자료 함수 trip_event_data의 held_from · revived (C-01 ④) ----
def _held_trip(conn):
    acc = make_account(conn)
    pid = make_product(conn, "cider")
    order_id, (tid,) = make_order(conn, acc, [{pid: 1}])

    def last():
        return conn.execute("select data from ws_event where type = 'trip_changed' and data ->> 'trip_id' = %s "
                            "order by seq desc limit 1", (tid,)).fetchone()[0]

    return order_id, tid, last


def _history(conn, order_id, tid, frm, to, reason=None):
    conn.execute("insert into status_history (order_id, trip_id, from_status, to_status, reason, actor) "
                 "values (%s, %s, %s, %s, %s, 'SYSTEM')", (order_id, tid, frm, to, reason))


def test_trip_changed_held_from_skips_reason_only_rows(conn):
    order_id, tid, last = _held_trip(conn)
    with conn.transaction():
        conn.execute("update trip set status = 'HELD', report_epoch = 1, report_n = 3 where trip_id = %s", (tid,))
        _history(conn, order_id, tid, "FILLING", "HELD", "ARM_FAULT")
    assert last()["held_from"] == "FILLING" and last()["hold_reason"] == "ARM_FAULT"
    # 보류 중 사유만 바뀜 (HELD -> HELD 이력, 번호 갱신): held_from은 보류에 들어가기 전 상태 그대로
    with conn.transaction():
        conn.execute("update trip set report_n = 4 where trip_id = %s", (tid,))
        _history(conn, order_id, tid, "HELD", "HELD", "ROBOT_FAULT")
    assert last()["held_from"] == "FILLING" and last()["hold_reason"] == "ROBOT_FAULT"


def test_trip_changed_held_from_is_null_without_history_or_when_not_held(conn):
    order_id, tid, last = _held_trip(conn)
    conn.execute("update trip set status = 'HELD' where trip_id = %s", (tid,))
    assert last()["status"] == "HELD" and last()["held_from"] is None
    with conn.transaction():
        conn.execute("update trip set status = 'ASSIGNED' where trip_id = %s", (tid,))
        _history(conn, order_id, tid, "HELD", "ASSIGNED")
    assert last()["status"] == "ASSIGNED" and last()["held_from"] is None


@pytest.mark.parametrize("status, epoch, n, revived", [
    ("HELD", 1, 5, True), ("HELD", 2, 0, True), ("HELD", 2, 1, False),
    ("HELD", None, None, False), ("FILLING", 1, 5, False)])
def test_trip_changed_revived_follows_report_numbers(conn, status, epoch, n, revived):
    _, tid, last = _held_trip(conn)
    conn.execute("insert into bridge_session (node, epoch, boot_id) values ('fleet', 2, 'b')")
    conn.execute("update trip set status = %s, report_epoch = %s, report_n = %s where trip_id = %s",
                 (status, epoch, n, tid))
    assert last()["revived"] is revived


def test_trip_changed_revived_is_false_without_session(conn):
    _, tid, last = _held_trip(conn)
    conn.execute("update trip set status = 'HELD', report_epoch = 1, report_n = 0 where trip_id = %s", (tid,))
    assert last()["revived"] is False


# 이미 있는 DB에 함수를 바꿔 넣는 마이그레이션 (C-01 ④). 함수가 이미 있는 새 DB에 다시 실행해도 된다
MIGRATE_HOLD_VIEW = Path(__file__).resolve().parents[1] / "migrate" / "2026-12-10-c01-trip-hold-view.sql"


def test_trip_hold_view_migration_applies_on_current_schema(conn):
    order_id, tid, last = _held_trip(conn)
    conn.execute(MIGRATE_HOLD_VIEW.read_text(encoding="utf-8"))
    conn.execute(MIGRATE_HOLD_VIEW.read_text(encoding="utf-8"))
    with conn.transaction():
        conn.execute("update trip set status = 'HELD' where trip_id = %s", (tid,))
        _history(conn, order_id, tid, "RECEIVED", "HELD", "ARM_FAULT")
    ev = last()
    assert ev["held_from"] == "RECEIVED" and ev["revived"] is False
