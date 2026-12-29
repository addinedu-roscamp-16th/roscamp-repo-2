"""apply_report (F-09, 설계 6.4) 시험: 실제 PostgreSQL 시험 DB."""
import logging
import time

import psycopg
import pytest
from service_bridge.core.db import make_pool
from service_bridge.core.reports import apply_report
from service_bridge.core.types import ReportIn, ReportOut
from service_bridge.tools.trips import insert_trip

E = 7


def D() -> float:
    return time.monotonic() + 2.5


@pytest.fixture(autouse=True)
def session(conn):
    """보고는 지금 세대(bridge_session)와 같은 번호만 반영하므로 시험마다 세션 줄을 E로 둔다 (C-01)."""
    conn.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', %s, 'b-test')", (E,))


def _set_epoch(conn, epoch):
    conn.execute("UPDATE bridge_session SET epoch = %s WHERE node = 'fleet'", (epoch,))


def trip_of(seeded, conn, items):
    return insert_trip(conn, seeded["account_id"], items)[1]


def rep_for(trip):
    def rep(n, status, **kw):
        base = dict(trip_id=trip, epoch=E, n=n, status=status, reason="", robot_id="pode1",
                    placed={}, missing={})
        base.update(kw)
        return ReportIn(**base)
    return rep


def count(conn, frag, *args) -> int:
    return conn.execute(f"select count(*) from {frag}", args).fetchone()[0]


def order_status(conn, trip) -> str:
    return conn.execute(
        "select o.status from orders o join trip t using (order_id) where t.trip_id = %s", (trip,)
    ).fetchone()[0]


def trip_state(conn, trip):
    return conn.execute(
        "select status, report_epoch, report_n, updated_at from trip where trip_id = %s", (trip,)
    ).fetchone()


def test_normal_flow_applies_four_reports(pool, conn, seeded):  # 완료 기준 2
    t = trip_of(seeded, conn, {"mentos": 1, "mygummy": 1})
    rep = rep_for(t)
    for n, st in enumerate(["ASSIGNED", "FILLING", "TRANSPORTING", "SHIPPED"], 1):
        placed = {"mentos": 1, "mygummy": 1} if st in ("TRANSPORTING", "SHIPPED") else {}
        assert apply_report(pool, rep(n, st, placed=placed), D()) == ReportOut(True, "APPLIED")
    row = conn.execute(
        "select status, report_epoch, report_n, finished_at is not null, "
        "placed_at is not null, first_assigned_at is not null from trip "
        "where trip_id=%s", (t,)).fetchone()
    assert row == ("SHIPPED", 7, 4, True, True, True)
    assert count(conn, "status_history where trip_id=%s", t) == 5  # 접수 1 + 보고 4
    assert order_status(conn, t) == "SHIPPED"
    assert count(conn, "ws_event") > 0


def test_same_report_twice_is_duplicate_and_changes_nothing(pool, conn, seeded):  # 완료 기준 3
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    assert apply_report(pool, rep(1, "ASSIGNED"), D()) == ReportOut(True, "APPLIED")
    before = trip_state(conn, t)
    hist = count(conn, "status_history")
    assert apply_report(pool, rep(1, "ASSIGNED"), D()) == ReportOut(True, "DUPLICATE")
    assert trip_state(conn, t) == before
    assert count(conn, "status_history") == hist


def test_smaller_number_is_duplicate(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    assert apply_report(pool, rep(3, "ASSIGNED"), D()) == ReportOut(True, "APPLIED")
    before = trip_state(conn, t)
    assert apply_report(pool, rep(2, "FILLING"), D()) == ReportOut(True, "DUPLICATE")
    assert trip_state(conn, t) == before


def test_terminal_then_other_status_is_late_report_once(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    assert apply_report(pool, rep(4, "SHIPPED", placed={"mentos": 1}), D()) == ReportOut(True, "APPLIED")
    before = trip_state(conn, t)
    late = ReportOut(True, "LATE_REPORT", "NOT_ALLOWED")
    assert apply_report(pool, rep(5, "FILLING"), D()) == late
    assert apply_report(pool, rep(5, "FILLING"), D()) == late
    assert trip_state(conn, t) == before
    rows = conn.execute(
        "select code, level, source, event_id, trip_id from alert").fetchall()
    assert rows == [("LATE_REPORT", "WARN", "fleet", f"LATE:{t}:7:5", t)]


def test_unknown_trip_is_late_report_not_found(pool, conn, seeded):
    rep = rep_for("O-NONE-1")
    assert apply_report(pool, rep(1, "ASSIGNED"), D()) == \
        ReportOut(True, "LATE_REPORT", "NOT_FOUND")
    row = conn.execute(
        "select trip_id, order_id, detail->>'trip_id', event_id from alert").fetchone()
    assert row == (None, None, "O-NONE-1", "LATE:O-NONE-1:7:1")


@pytest.mark.parametrize("kw", [dict(placed={"mentos": 2}), dict(placed={"Z": 1}),
                                dict(missing={"mentos": -1}), dict(n=2**31)])
def test_invalid_values_are_late_report(kw, pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    before = trip_state(conn, t)
    args = {"n": 1, "status": "FILLING", **kw}
    assert apply_report(pool, rep(**args), D()) == \
        ReportOut(True, "LATE_REPORT", "INVALID_REPORT")
    assert trip_state(conn, t) == before
    assert count(conn, "alert where code = 'LATE_REPORT'") == 1


def test_unknown_reason_applies_and_keeps_value(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    assert apply_report(pool, rep(1, "FILLING", reason="DISTANCE_STOP"), D()) == \
        ReportOut(True, "APPLIED")
    row = conn.execute(
        "select reason, detail->>'reported_reason' from status_history "
        "where trip_id = %s and to_status = 'FILLING'", (t,)).fetchone()
    assert row == (None, "DISTANCE_STOP")


def test_operator_abort_is_kept_as_the_history_reason(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    assert apply_report(pool, rep(1, "FILLING"), D()) == ReportOut(True, "APPLIED")
    assert apply_report(pool, rep(2, "CANCELLED", reason="OPERATOR_ABORT"), D()) == \
        ReportOut(True, "APPLIED")
    row = conn.execute(
        "select reason, detail is null from status_history "
        "where trip_id = %s and to_status = 'CANCELLED'", (t,)).fetchone()
    assert row == ("OPERATOR_ABORT", True)


def test_held_trip_cancelled_by_operator_abort_is_applied(pool, conn, seeded):
    """개발자 강제 종료(`abort_trip`)의 보류 · 0개 → 취소(U-02). 알림 없이 반영."""
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    assert apply_report(pool, rep(1, "FILLING"), D()) == ReportOut(True, "APPLIED")
    assert apply_report(pool, rep(2, "HELD", reason="ARM_FAULT"), D()) == \
        ReportOut(True, "APPLIED")
    assert apply_report(pool, rep(3, "CANCELLED", reason="OPERATOR_ABORT"), D()) == \
        ReportOut(True, "APPLIED")
    assert trip_state(conn, t)[:3] == ("CANCELLED", E, 3)
    assert order_status(conn, t) == "CANCELLED"
    assert count(conn, "alert where code = 'LATE_REPORT'") == 0


def _held(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    apply_report(pool, rep(2, "HELD", reason="ARM_FAULT"), D())
    return t, rep


def _robot(conn, t):
    return conn.execute("select status, robot_id from trip where trip_id=%s", (t,)).fetchone()


def test_held_to_filling_pause_without_robot_clears_the_robot(pool, conn, seeded):
    t, rep = _held(pool, conn, seeded)
    assert apply_report(pool, rep(3, "FILLING_PAUSE", reason="ARM_FAULT", robot_id=""), D()) == \
        ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("FILLING_PAUSE", None)


def test_held_to_filling_pause_with_a_robot_is_late_report(pool, conn, seeded):
    t, rep = _held(pool, conn, seeded)
    assert apply_report(pool, rep(3, "FILLING_PAUSE", reason="ARM_FAULT", robot_id="pode1"), D()) == \
        ReportOut(True, "LATE_REPORT", "NOT_ALLOWED")
    assert _robot(conn, t)[0] == "HELD"


def test_held_to_cancelled_without_operator_abort_is_late_report_with_alert(pool, conn, seeded):
    t, rep = _held(pool, conn, seeded)
    assert apply_report(pool, rep(3, "CANCELLED", reason="NOTHING_TO_FILL"), D()) == \
        ReportOut(True, "LATE_REPORT", "NOT_ALLOWED")
    assert _robot(conn, t)[0] == "HELD"
    assert count(conn, "alert where code = 'LATE_REPORT'") == 1


def test_filling_to_filling_pause_without_robot_clears_the_robot(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    assert apply_report(pool, rep(2, "FILLING_PAUSE", reason="ARM_FAULT", robot_id=""), D()) == \
        ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("FILLING_PAUSE", None)


def test_same_filling_pause_without_robot_clears_the_robot_without_history(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    apply_report(pool, rep(2, "FILLING_PAUSE", reason="RECOGNITION_ERROR"), D())
    before = count(conn, "status_history where trip_id = %s", t)
    assert apply_report(pool, rep(3, "FILLING_PAUSE", reason="RECOGNITION_ERROR", robot_id=""),
                        D()) == ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("FILLING_PAUSE", None)
    assert count(conn, "status_history where trip_id = %s", t) == before


def test_same_status_other_than_filling_pause_keeps_the_robot(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    assert apply_report(pool, rep(2, "FILLING", robot_id=""), D()) == ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("FILLING", "pode1")


def test_fleet_restart_hold_then_operator_abort_cancel_is_applied(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    apply_report(pool, rep(2, "HELD", reason="FLEET_RESTART"), D())
    assert apply_report(pool, rep(3, "CANCELLED", reason="OPERATOR_ABORT"), D()) == \
        ReportOut(True, "APPLIED")


@pytest.mark.parametrize("placed,missing", [({"mentos": 1}, {"mentos": 1}), ({"mentos": 2}, {})])
def test_operator_abort_partial_is_applied_with_the_history_reason(pool, conn, seeded, placed, missing):
    """PARTIAL(담은 것이 있는 강제 종료, 다 담았어도 PARTIAL)이 반영되고 이유가 이력에 남는지 지킨다."""
    t = trip_of(seeded, conn, {"mentos": 2})
    rep = rep_for(t)
    assert apply_report(pool, rep(1, "FILLING"), D()) == ReportOut(True, "APPLIED")
    assert apply_report(pool, rep(2, "PARTIAL", reason="OPERATOR_ABORT", placed=placed,
                                  missing=missing), D()) == ReportOut(True, "APPLIED")
    row = conn.execute(
        "select reason from status_history where trip_id = %s and to_status = 'PARTIAL'",
        (t,)).fetchone()
    assert row == ("OPERATOR_ABORT",)


def test_db_down_gives_db_error():
    p = make_pool("postgresql://postgres:x@localhost:55999/none", open=True)
    try:
        start = time.monotonic()
        rep = ReportIn("O-X-1", E, 1, "ASSIGNED", "", "pode1", {}, {})
        assert apply_report(p, rep, D()) == ReportOut(False, reason="DB_ERROR")
        assert time.monotonic() - start < 2.5
    finally:
        p.close()


def test_exclusive_7001_gives_db_error_within_deadline(pool, conn, seeded):  # Review Focus 2
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    with psycopg.connect(pool.conninfo) as holder:  # autocommit 아님: 트랜잭션 안에서 잡음
        holder.execute("select pg_advisory_xact_lock(7001)")
        start = time.monotonic()
        assert apply_report(pool, rep(1, "ASSIGNED"), D()) == ReportOut(False, reason="DB_ERROR")
        elapsed = time.monotonic() - start
        assert 0.9 <= elapsed < 2.5  # 한 번 다시 시도했음
        holder.rollback()
    assert apply_report(pool, rep(1, "ASSIGNED"), D()) == ReportOut(True, "APPLIED")


def test_report_quantities_are_cumulative_absent_kind_is_zero(pool, conn, seeded):  # IR-23
    t = trip_of(seeded, conn, {"mentos": 1, "mygummy": 1})
    rep = rep_for(t)
    assert apply_report(pool, rep(3, "TRANSPORTING", placed={"mentos": 1, "mygummy": 1}), D()) == \
        ReportOut(True, "APPLIED")
    assert apply_report(pool, rep(4, "SHIPPED", placed={"mentos": 1}, missing={"mygummy": 1}), D()) == \
        ReportOut(True, "APPLIED")
    rows = conn.execute(
        "select p.kind, ti.qty_placed, ti.qty_missing from trip_item ti "
        "join product p using (product_id) where ti.trip_id = %s order by p.kind", (t,)).fetchall()
    assert rows == [("mentos", 1, 0), ("mygummy", 0, 1)]


def test_late_report_detail_has_stamp(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    stamp = "2025-11-24T16:00:00+00:00"
    assert apply_report(pool, rep(1, "CANCELLED"), D()).result == "APPLIED"
    assert apply_report(pool, rep(2, "FILLING", stamp=stamp), D()).reason == "NOT_ALLOWED"
    detail = conn.execute(
        "select detail from alert where code = 'LATE_REPORT' and trip_id = %s", (t,)).fetchone()[0]
    assert detail["stamp"] == stamp


def test_shipped_same_status_with_other_placed_is_late_report(pool, conn, seeded):
    # 끝난 건의 같은 상태 보고가 담은 수를 바꾸면 반영하지 않고 늦은 보고 (재고 장부와 어긋남 방지)
    t = trip_of(seeded, conn, {"mentos": 2})
    rep = rep_for(t)
    assert apply_report(pool, rep(4, "SHIPPED", placed={"mentos": 2}), D()) == \
        ReportOut(True, "APPLIED")
    before = trip_state(conn, t)
    assert apply_report(pool, rep(5, "SHIPPED", placed={"mentos": 1}), D()) == \
        ReportOut(True, "LATE_REPORT", "NOT_ALLOWED")
    assert trip_state(conn, t) == before
    assert conn.execute(
        "select ti.qty_placed from trip_item ti join product p using (product_id) "
        "where ti.trip_id=%s and p.kind='mentos'", (t,)).fetchone()[0] == 2
    rows = conn.execute(
        "select code, detail->>'late_reason' from alert where trip_id=%s", (t,)).fetchall()
    assert rows == [("LATE_REPORT", "NOT_ALLOWED")]


def test_shipped_same_status_with_same_placed_is_applied(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 2})
    rep = rep_for(t)
    assert apply_report(pool, rep(4, "SHIPPED", placed={"mentos": 2}), D()) == \
        ReportOut(True, "APPLIED")
    assert apply_report(pool, rep(5, "SHIPPED", placed={"mentos": 2}), D()) == \
        ReportOut(True, "APPLIED")
    assert trip_state(conn, t)[1:3] == (7, 5)


def test_cancelled_same_status_with_other_missing_is_applied(pool, conn, seeded):
    # 취소는 웹이 먼저 쓴 뒤 관제가 같은 CANCELLED를 보낼 수 있어 수량을 고치고 ACK
    t = trip_of(seeded, conn, {"mentos": 2})
    rep = rep_for(t)
    assert apply_report(pool, rep(1, "CANCELLED", missing={"mentos": 1}), D()) == \
        ReportOut(True, "APPLIED")
    assert apply_report(pool, rep(2, "CANCELLED", missing={"mentos": 2}), D()) == \
        ReportOut(True, "APPLIED")
    assert count(conn, "alert") == 0


# ---- C-03: 같은 상태 보고에 다른 로봇이 실려 오면 DB 로봇을 고침 (사용자 결정 2026-12-09) ----
def test_same_assigned_with_other_robot_updates_the_robot_without_history(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "ASSIGNED", robot_id="r1"), D())
    before = count(conn, "status_history where trip_id = %s", t)
    assert apply_report(pool, rep(2, "ASSIGNED", robot_id="r2"), D()) == ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("ASSIGNED", "r2")
    assert count(conn, "status_history where trip_id = %s", t) == before


def test_same_filling_pause_waiting_then_robot_sets_the_robot(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    apply_report(pool, rep(2, "FILLING_PAUSE", reason="PICK_FAILED", robot_id=""), D())
    assert _robot(conn, t) == ("FILLING_PAUSE", None)
    assert apply_report(pool, rep(3, "FILLING_PAUSE", reason="PICK_FAILED", robot_id="r2"), D()) == \
        ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("FILLING_PAUSE", "r2")


def test_same_status_other_reason_and_robot_writes_history_with_the_new_robot(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    apply_report(pool, rep(2, "FILLING_PAUSE", reason="PICK_FAILED", robot_id=""), D())
    apply_report(pool, rep(3, "FILLING_PAUSE", reason="RECOGNITION_ERROR", robot_id="r2"), D())
    assert _robot(conn, t) == ("FILLING_PAUSE", "r2")
    assert conn.execute("select robot_id from status_history where trip_id=%s order by history_id desc limit 1",
                        (t,)).fetchone()[0] == "r2"


def test_same_terminal_status_with_other_robot_keeps_the_robot(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    apply_report(pool, rep(2, "SHIPPED", placed={"mentos": 1}), D())
    assert apply_report(pool, rep(3, "SHIPPED", robot_id="r2", placed={"mentos": 1}), D()) == \
        ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("SHIPPED", "pode1")


# ---- C-03: 재배정 대기에서 합쳐진 보고 · 같은 상태 사유 (R1 · R5) ----
def _waiting(pool, conn, seeded, missing=None):
    """재배정 대기(FILLING_PAUSE, 로봇 비움) 운반 건."""
    t = trip_of(seeded, conn, {"mentos": 2})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    apply_report(pool, rep(2, "FILLING_PAUSE", reason="PICK_FAILED", robot_id="",
                           missing=missing or {}), D())
    return t, rep


def test_reassign_wait_then_assigned_report_sets_robot_and_missing(pool, conn, seeded):
    t, rep = _waiting(pool, conn, seeded)
    assert _robot(conn, t) == ("FILLING_PAUSE", None)
    assert apply_report(pool, rep(3, "ASSIGNED", robot_id="r2", missing={"mentos": 1}), D()) == \
        ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("ASSIGNED", "r2")
    assert conn.execute("select qty_missing from trip_item where trip_id=%s", (t,)).fetchone()[0] == 1


def test_reassign_wait_then_filling_report_is_applied(pool, conn, seeded):
    t, rep = _waiting(pool, conn, seeded)
    assert apply_report(pool, rep(3, "FILLING", robot_id="r2"), D()) == ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("FILLING", "r2")


def test_paused_with_robot_then_assigned_is_late_report(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    apply_report(pool, rep(2, "FILLING_PAUSE", reason="ARM_FAULT"), D())
    assert apply_report(pool, rep(3, "ASSIGNED", robot_id="r2"), D()) == \
        ReportOut(True, "LATE_REPORT", "NOT_ALLOWED")
    assert _robot(conn, t) == ("FILLING_PAUSE", "pode1")


def _reasons(conn, t):
    return conn.execute(
        "select from_status, to_status, reason from status_history where trip_id=%s "
        "order by history_id", (t,)).fetchall()


def test_same_filling_pause_other_reason_writes_one_history_row(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING"), D())
    apply_report(pool, rep(2, "FILLING_PAUSE", reason="PICK_FAILED"), D())
    before = count(conn, "status_history where trip_id = %s", t)
    assert apply_report(pool, rep(3, "FILLING_PAUSE", reason="RECOGNITION_ERROR"), D()) == \
        ReportOut(True, "APPLIED")
    assert count(conn, "status_history where trip_id = %s", t) == before + 1
    assert _reasons(conn, t)[-1] == ("FILLING_PAUSE", "FILLING_PAUSE", "RECOGNITION_ERROR")
    # 같은 사유로 다시 보내면 이력은 늘지 않는다
    apply_report(pool, rep(4, "FILLING_PAUSE", reason="RECOGNITION_ERROR"), D())
    assert count(conn, "status_history where trip_id = %s", t) == before + 1


def test_received_report_keeps_missing(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 2})
    rep = rep_for(t)
    assert apply_report(pool, rep(1, "RECEIVED", robot_id="", missing={"mentos": 1}), D()) == \
        ReportOut(True, "APPLIED")
    assert conn.execute("select qty_missing from trip_item where trip_id=%s", (t,)).fetchone()[0] == 1


def test_same_held_other_reason_writes_one_history_row(pool, conn, seeded):
    t, rep = _held(pool, conn, seeded)  # HELD, 사유 ARM_FAULT
    before = count(conn, "status_history where trip_id = %s", t)
    apply_report(pool, rep(3, "HELD", reason="ROBOT_FAULT"), D())
    assert count(conn, "status_history where trip_id = %s", t) == before + 1
    assert _reasons(conn, t)[-1] == ("HELD", "HELD", "ROBOT_FAULT")
    apply_report(pool, rep(4, "HELD", reason="ROBOT_FAULT"), D())  # 같은 사유
    apply_report(pool, rep(5, "HELD", reason=""), D())             # 사유 없음
    assert count(conn, "status_history where trip_id = %s", t) == before + 1


def test_same_held_other_reason_sends_trip_changed_with_the_new_reason(pool, conn, seeded):
    """L-08: 보류 중 사유만 바뀌어도 화면이 새 사유를 받는다."""
    t, rep = _held(pool, conn, seeded)                            # HELD, ARM_FAULT
    before = conn.execute("select coalesce(max(seq), 0) from ws_event").fetchone()[0]
    apply_report(pool, rep(3, "HELD", reason="ROBOT_FAULT"), D())
    rows = conn.execute("select data from ws_event where type='trip_changed' and seq > %s "
                        "and data->>'trip_id' = %s order by seq", (before, t)).fetchall()
    assert [r[0]["hold_reason"] for r in rows][-1:] == ["ROBOT_FAULT"]
    assert rows[-1][0]["status"] == "HELD"


def test_invalid_reports_1207_sequence_open_two_alerts(pool, conn, seeded):
    """12-07 R-29 재현: 주문 {mentos 2, choco_bar 1}에 mentos 3을 담았다는 보고가 (6)에 TRANSPORTING,
    (7)에 PARTIAL로 연달아 온다. 둘 다 INVALID_REPORT로 버려지고 알림은 번호별로 두 건(event_id가 다름),
    운반 건 상태 · 번호는 (5)에서 그대로다."""
    t = trip_of(seeded, conn, {"mentos": 2, "choco_bar": 1})
    rep = rep_for(t)
    for n, st in enumerate(["ASSIGNED", "FILLING"], 1):
        assert apply_report(pool, rep(n, st), D()) == ReportOut(True, "APPLIED")
    before = trip_state(conn, t)
    late = ReportOut(True, "LATE_REPORT", "INVALID_REPORT")
    assert apply_report(pool, rep(6, "TRANSPORTING", placed={"mentos": 3}), D()) == late
    assert apply_report(pool, rep(7, "PARTIAL", placed={"mentos": 3}, missing={"choco_bar": 1}),
                        D()) == late
    assert trip_state(conn, t) == before
    rows = conn.execute("select level, code, event_id from alert where trip_id = %s "
                        "order by event_id", (t,)).fetchall()
    assert rows == [("WARN", "LATE_REPORT", f"LATE:{t}:{E}:6"),
                    ("WARN", "LATE_REPORT", f"LATE:{t}:{E}:7")]


# ---- 늦은 보고 WARN은 알림이 커밋된 뒤에만 (C-08 Codex 검토) ----
def _late_warns(caplog, t):
    return [r.getMessage() for r in caplog.records
            if r.name == "service_bridge.core.reports" and r.levelno == logging.WARNING
            and r.getMessage().startswith("늦은 보고") and t in r.getMessage()]


def test_late_report_warn_once_after_commit_with_event_id(pool, conn, seeded, log_of):
    t = trip_of(seeded, conn, {"mentos": 1})
    with log_of("service_bridge.core.reports", logging.WARNING) as caplog:
        assert apply_report(pool, rep_for(t)(1, "FILLING", placed={"mentos": 5}), D()) == \
            ReportOut(True, "LATE_REPORT", "INVALID_REPORT")
    warns = _late_warns(caplog, t)
    assert len(warns) == 1
    assert "INVALID_REPORT" in warns[0] and f"event_id=LATE:{t}:{E}:1" in warns[0]
    assert conn.execute("select count(*) from alert where event_id = %s",
                        (f"LATE:{t}:{E}:1",)).fetchone()[0] == 1


def test_late_report_warn_absent_when_alert_insert_fails(pool, conn, seeded, log_of):
    # alert INSERT가 트리거로 실패하면 WARN은 없고, ERROR "보고 반영 실패"가 같은 번호로 하나
    conn.execute(
        "create function fn_test_block_alert() returns trigger language plpgsql as $$ begin "
        "raise exception '시험 알림 실패' using errcode = 'check_violation'; end $$")
    conn.execute("create trigger tg_test_block_alert before insert on alert "
                 "for each row execute function fn_test_block_alert()")
    t = trip_of(seeded, conn, {"mentos": 1})
    with log_of("service_bridge.core.reports", logging.WARNING) as caplog:
        assert apply_report(pool, rep_for(t)(1, "FILLING", placed={"mentos": 5}), D()) == \
            ReportOut(False, reason="DB_ERROR")
    assert _late_warns(caplog, t) == []
    errs = [r.getMessage() for r in caplog.records
            if r.name == "service_bridge.core.reports" and r.levelno == logging.ERROR
            and r.getMessage().startswith("보고 반영 실패")]
    assert len(errs) == 1 and f"{t} ({E}, 1)" in errs[0]


# ---- 세대 막기 (C-01) ----
@pytest.mark.parametrize("epoch", [1, 3])  # 세션 epoch는 2
def test_other_epoch_report_changes_nothing(pool, conn, seeded, epoch):
    _set_epoch(conn, 2)
    t = trip_of(seeded, conn, {"mentos": 1})
    before = (trip_state(conn, t), count(conn, "status_history"))
    assert apply_report(pool, rep_for(t)(1, "ASSIGNED", epoch=epoch), D()) == \
        ReportOut(True, "LATE_REPORT", "STALE_EPOCH")
    assert (trip_state(conn, t), count(conn, "status_history")) == before
    assert conn.execute(
        "select count(*), min(code), min(event_id), min(trip_id), min(detail->>'late_reason') "
        "from alert where code = 'LATE_REPORT'").fetchone() == (
        1, "LATE_REPORT", f"LATE:{t}:{epoch}:1", t, "STALE_EPOCH")


def test_report_without_session_is_stale(pool, conn, seeded):
    conn.execute("DELETE FROM bridge_session")
    t = trip_of(seeded, conn, {"mentos": 1})
    assert apply_report(pool, rep_for(t)(1, "ASSIGNED", epoch=1), D()) == \
        ReportOut(True, "LATE_REPORT", "STALE_EPOCH")
    assert trip_state(conn, t)[:3] == ("RECEIVED", None, None)


def test_unknown_trip_with_stale_epoch_is_stale_not_not_found(pool, conn, seeded):
    _set_epoch(conn, 2)
    assert apply_report(pool, rep_for("T-NOPE")(1, "ASSIGNED", epoch=1), D()) == \
        ReportOut(True, "LATE_REPORT", "STALE_EPOCH")
    assert conn.execute("select trip_id, detail->>'late_reason' from alert "
                        "where code = 'LATE_REPORT'").fetchall() == [(None, "STALE_EPOCH")]


def test_parked_pause_ignores_bigger_old_epoch_number(pool, conn, seeded):
    _set_epoch(conn, 2)
    t = trip_of(seeded, conn, {"mentos": 1})
    conn.execute("UPDATE trip SET status = 'FILLING_PAUSE', robot_id = NULL, report_epoch = 1, "
                 "report_n = 5 WHERE trip_id = %s", (t,))
    before = trip_state(conn, t)
    assert apply_report(pool, rep_for(t)(9, "TRANSPORTING", epoch=1), D()) == \
        ReportOut(True, "LATE_REPORT", "STALE_EPOCH")
    assert trip_state(conn, t) == before


def test_current_epoch_rules_unchanged(pool, conn, seeded):
    _set_epoch(conn, 2)
    t = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(t)
    assert apply_report(pool, rep(1, "ASSIGNED", epoch=2), D()) == ReportOut(True, "APPLIED")
    assert apply_report(pool, rep(1, "ASSIGNED", epoch=2), D()) == ReportOut(True, "DUPLICATE")
    assert apply_report(pool, rep(2, "FILLING", epoch=2, placed={"mentos": 5}), D()) == \
        ReportOut(True, "LATE_REPORT", "INVALID_REPORT")


# ---- 세대 막기 뒤에도 필요한 (epoch, n) 사전식 비교 (SB-01) ----
def test_old_epoch_big_n_stored_then_current_epoch_small_n_applies(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    conn.execute("UPDATE trip SET report_epoch = %s, report_n = 9 WHERE trip_id = %s", (E - 1, t))
    rep = rep_for(t)
    assert apply_report(pool, rep(1, "ASSIGNED"), D()) == ReportOut(True, "APPLIED")
    assert trip_state(conn, t)[:3] == ("ASSIGNED", E, 1)
    assert apply_report(pool, rep(1, "ASSIGNED"), D()) == ReportOut(True, "DUPLICATE")


def test_parked_pause_reassigned_in_new_epoch_applies(pool, conn, seeded):
    _set_epoch(conn, 2)
    t = trip_of(seeded, conn, {"mentos": 1})
    conn.execute("UPDATE trip SET status = 'FILLING_PAUSE', robot_id = NULL, report_epoch = 1, "
                 "report_n = 5 WHERE trip_id = %s", (t,))
    assert apply_report(pool, rep_for(t)(1, "ASSIGNED", epoch=2, robot_id="pode2"), D()) == \
        ReportOut(True, "APPLIED")
    assert trip_state(conn, t)[:3] == ("ASSIGNED", 2, 1)


def _estop_held(pool, conn, seeded, placed):
    t = trip_of(seeded, conn, {"mentos": 2})
    rep = rep_for(t)
    apply_report(pool, rep(1, "FILLING", placed=placed), D())
    assert apply_report(pool, rep(2, "HELD", reason="ESTOP", placed=placed), D()) == ReportOut(True, "APPLIED")
    # 모르는 사유는 APPLIED로 받고 이력 reason만 NULL이 되므로, 이력 표의 사유까지 본다
    assert _reasons(conn, t)[-1][2] == "ESTOP"
    return t, rep


def test_held_estop_report_is_applied_with_history_reason(pool, conn, seeded):
    t, _ = _estop_held(pool, conn, seeded, {})
    assert _reasons(conn, t)[-1] == ("FILLING", "HELD", "ESTOP")
    data = conn.execute("select trip_event_data(%s)", (t,)).fetchone()[0]
    assert (data["hold_reason"], data["held_from"]) == ("ESTOP", "FILLING")


def test_estop_hold_cleanup_reports(pool, conn, seeded):
    mentos = seeded["products"]["mentos"]

    def stock():
        return conn.execute("select stock_qty from product where product_id=%s", (mentos,)).fetchone()[0]

    # [접수됨으로 되돌림]: 담은 수 0 -> RECEIVED, 로봇 비움, 재고 그대로
    t, rep = _estop_held(pool, conn, seeded, {})
    before = stock()
    assert apply_report(pool, rep(3, "RECEIVED", robot_id=""), D()) == ReportOut(True, "APPLIED")
    assert _robot(conn, t) == ("RECEIVED", None) and stock() == before
    # [강제 출고 처리]: 담은 수 1 -> PARTIAL(남은 1, 사유 빈 글), 재고 차감 한 번. 같은 보고를 다시 받아도 그대로
    t2, rep2 = _estop_held(pool, conn, seeded, {"mentos": 1})
    before = stock()
    ship = dict(placed={"mentos": 1}, missing={"mentos": 1})
    assert apply_report(pool, rep2(3, "PARTIAL", **ship), D()) == ReportOut(True, "APPLIED")
    assert apply_report(pool, rep2(4, "PARTIAL", **ship), D()) == ReportOut(True, "APPLIED")
    assert stock() == before - 1


def test_estop_hold_kept_on_late_report(pool, conn, seeded):
    t, rep = _estop_held(pool, conn, seeded, {})
    assert apply_report(pool, rep(3, "FILLING_PAUSE", reason="ESTOP", robot_id="pode1"), D()) == \
        ReportOut(True, "LATE_REPORT", "NOT_ALLOWED")
    data = conn.execute("select trip_event_data(%s)", (t,)).fetchone()[0]
    assert (data["status"], data["hold_reason"]) == ("HELD", "ESTOP")
    assert count(conn, "alert where code = 'LATE_REPORT'") == 1
