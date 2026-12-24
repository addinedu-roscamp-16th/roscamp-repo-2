"""마감 시작 · 취소와 작업 모드 복원 (7회차 C-13 C-1a · C-1c)."""
import threading
import time
import uuid
from functools import partial

import pytest
import service_bridge.core.close as close_mod
import service_bridge.core.run_mode as run_mode_mod
from psycopg.types.json import Jsonb
from service_bridge.core.close import (
    CloseOk,
    CountItem,
    CountsOk,
    close_blockers,
    count_view,
    open_counting,
    record_acks,
    save_counts,
    start_close,
)
from service_bridge.core.estop import EStopView, record_estop
from service_bridge.core.reports import apply_report
from service_bridge.core.run_mode import read_run_mode
from service_bridge.core.types import PlaceError, ReportOut
from service_bridge.tools.trips import insert_trip
from test_reports import D, E, rep_for, trip_of

set_run_mode = partial(run_mode_mod.set_run_mode, estop=lambda: False)   # 정지가 없는 상태에서
confirm_close = partial(close_mod.confirm_close, estop=lambda: False)
cancel_close = partial(close_mod.cancel_close, estop=lambda: False)


@pytest.fixture
def admin(seeded):
    return seeded["accounts"]["admin"]


def _key() -> str:
    return str(uuid.uuid4())


def _actions(conn):
    return conn.execute("SELECT action_id, action, request_id, payload FROM admin_action "
                        "ORDER BY action_id").fetchall()


def _set_mode(conn, mode):
    conn.execute("UPDATE run_state SET run_mode = %s", (mode,))


def test_start_pauses_and_records(conn, admin):
    key = _key()
    out = start_close(conn, admin, key, switching=False)
    assert isinstance(out, CloseOk) and (out.status, out.run_mode, out.replayed) == (
        "IN_PROGRESS", "PAUSE", False)
    assert read_run_mode(conn) == "PAUSE"
    assert conn.execute("SELECT status, started_by, close_kind FROM stock_close").fetchall() == [
        ("IN_PROGRESS", admin, "MANUAL")]
    rows = _actions(conn)
    assert [r[1] for r in rows] == ["SERVICE_PAUSE", "CLOSE_START"]
    assert rows[0][2] is None and rows[0][3] == {"from": "RUN", "to": "PAUSE", "via": "close"}
    assert rows[1][2] == key and rows[1][3] == {"run_mode_before": "RUN"}
    assert conn.execute("SELECT close_id, result FROM admin_action ORDER BY action_id").fetchall() == [
        (out.close_id, "LOCAL"), (out.close_id, "LOCAL")]


def test_start_from_paused_writes_one_row(conn, admin):
    _set_mode(conn, "PAUSE")
    out = start_close(conn, admin, _key(), switching=False)
    assert isinstance(out, CloseOk)
    rows = _actions(conn)
    assert [r[1] for r in rows] == ["CLOSE_START"]
    assert rows[0][3] == {"run_mode_before": "PAUSE"}


def test_start_while_open_is_409_closing(conn, admin):
    assert isinstance(start_close(conn, admin, _key(), switching=False), CloseOk)
    n = len(_actions(conn))
    out = start_close(conn, admin, _key(), switching=False)
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "CLOSING")
    assert len(_actions(conn)) == n
    assert conn.execute("SELECT count(*) FROM stock_close").fetchone()[0] == 1


def test_start_while_switching_is_close_blocked(conn, admin):
    out = start_close(conn, admin, _key(), switching=True)
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "CLOSE_BLOCKED")
    assert out.detail["reasons"] == [{"code": "MODE_SWITCHING"}]
    assert _actions(conn) == []
    assert read_run_mode(conn) == "RUN"
    assert conn.execute("SELECT count(*) FROM stock_close").fetchone()[0] == 0


def test_start_close_reads_switching_after_lock(conn, admin):
    # 전환 여부는 7001을 쥔 뒤에 읽는다(설계 3-3 (나), codex 3): 함수를 넘기면 잠금 뒤에 부른다
    seen = []

    def switching():
        seen.append(conn.execute(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = 0 "
            "AND objid = 7001 AND granted AND pid = pg_backend_pid()").fetchone()[0])
        return True
    out = start_close(conn, admin, _key(), switching=switching)
    assert seen == [1]
    assert isinstance(out, PlaceError) and out.detail["reasons"] == [{"code": "MODE_SWITCHING"}]
    assert conn.execute("SELECT count(*) FROM stock_close").fetchone()[0] == 0
    assert isinstance(start_close(conn, admin, _key(), switching=lambda: False), CloseOk)


def test_start_replay_same_key(conn, admin):
    key = _key()
    first = start_close(conn, admin, key, switching=False)
    n = len(_actions(conn))
    again = start_close(conn, admin, key, switching=False)
    assert again == CloseOk(first.close_id, "IN_PROGRESS", "PAUSE", replayed=True)
    assert len(_actions(conn)) == n
    # 다른 행동의 키로 시작하면 충돌
    cancel_key = _key()
    assert isinstance(cancel_close(conn, first.close_id, admin, cancel_key, None), CloseOk)
    clash = start_close(conn, admin, cancel_key, switching=False)
    assert isinstance(clash, PlaceError) and clash.code == "IDEMPOTENCY_CONFLICT"


def test_cancel_restores_run(conn, admin):
    started = start_close(conn, admin, _key(), switching=False)
    key = _key()
    out = cancel_close(conn, started.close_id, admin, key, "그만")
    assert out == CloseOk(started.close_id, "CANCELLED", "RUN")
    assert read_run_mode(conn) == "RUN"
    rows = _actions(conn)
    assert [r[1] for r in rows] == ["SERVICE_PAUSE", "CLOSE_START", "SERVICE_RESUME", "CLOSE_CANCEL"]
    assert rows[2][0] < rows[3][0]
    assert rows[3][2] == key
    assert rows[3][3] == {"run_mode_before": "RUN", "run_mode_after": "RUN"}
    assert conn.execute("SELECT status, finished_by, finished_at IS NOT NULL, release_acked_at, note "
                        "FROM stock_close").fetchone() == ("CANCELLED", admin, True, None, "그만")
    # 같은 키 다시: 처음 답
    again = cancel_close(conn, started.close_id, admin, key, "그만")
    assert again == CloseOk(started.close_id, "CANCELLED", "RUN", replayed=True)
    assert len(_actions(conn)) == 4


def test_cancel_keeps_counts_and_stock(conn, admin, seeded):
    started = start_close(conn, admin, _key(), switching=False)
    pid = next(iter(seeded["products"].values()))
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(7001)")
        conn.execute("UPDATE stock_close SET hold_acked_at = now() - interval '1 minute', "
                     "counting_started_at = now() WHERE close_id = %s", (started.close_id,))
        conn.execute("INSERT INTO stock_count (close_id, product_id, counted_qty, reason, account_id, "
                     "updated_at) VALUES (%s, %s, 3, 'COUNT_DIFF', %s, now())",
                     (started.close_id, pid, admin))
    snap = (conn.execute("SELECT product_id, counted_qty, book_qty, reason FROM stock_count").fetchall(),
            conn.execute("SELECT count(*) FROM stock_count_history").fetchone()[0],
            conn.execute("SELECT product_id, stock_qty FROM product ORDER BY 1").fetchall())
    assert snap[0]
    out = cancel_close(conn, started.close_id, admin, _key(), None)
    assert isinstance(out, CloseOk)
    assert (conn.execute("SELECT product_id, counted_qty, book_qty, reason FROM stock_count").fetchall(),
            conn.execute("SELECT count(*) FROM stock_count_history").fetchone()[0],
            conn.execute("SELECT product_id, stock_qty FROM product ORDER BY 1").fetchall()) == snap
    assert conn.execute("SELECT count(*) FROM stock_ledger WHERE entry_type = 'CLOSE_ADJUST'"
                        ).fetchone()[0] == 0


def test_cancel_from_paused_acks_release_now(conn, admin):
    _set_mode(conn, "PAUSE")
    started = start_close(conn, admin, _key(), switching=False)
    out = cancel_close(conn, started.close_id, admin, _key(), None)
    assert out == CloseOk(started.close_id, "CANCELLED", "PAUSE")
    assert read_run_mode(conn) == "PAUSE"
    assert conn.execute("SELECT release_acked_at IS NOT NULL FROM stock_close").fetchone()[0]
    rows = _actions(conn)
    assert [r[1] for r in rows] == ["CLOSE_START", "CLOSE_CANCEL"]
    assert rows[1][3] == {"run_mode_before": "PAUSE", "run_mode_after": "PAUSE"}


def test_cancel_unknown_and_finished_and_ops_resume(conn, admin):
    out = cancel_close(conn, 999, admin, _key(), None)
    assert isinstance(out, PlaceError) and (out.status, out.code) == (404, "UNKNOWN_CLOSE")
    started = start_close(conn, admin, _key(), switching=False)
    assert isinstance(cancel_close(conn, started.close_id, admin, _key(), None), CloseOk)
    n = len(_actions(conn))
    out = cancel_close(conn, started.close_id, admin, _key(), None)
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "CLOSE_STATE")
    assert out.detail == {"phase": "CANCELLED", "close_kind": "MANUAL"}
    assert len(_actions(conn)) == n


@pytest.mark.parametrize("acked,counting,phase", [
    (False, False, "WAIT_HOLD"), (True, False, "WAITING"), (True, True, "COUNTING")])
def test_cancel_non_manual_is_close_state(conn, admin, acked, counting, phase):
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(7001)")
        ops = conn.execute("INSERT INTO stock_close (close_kind, started_by) VALUES ('OPS_RESUME', NULL) "
                           "RETURNING close_id").fetchone()[0]
        if acked:
            conn.execute("UPDATE stock_close SET hold_acked_at = now() WHERE close_id = %s", (ops,))
        if counting:
            conn.execute("UPDATE stock_close SET counting_started_at = now() WHERE close_id = %s", (ops,))
    out = cancel_close(conn, ops, admin, _key(), None)
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "CLOSE_STATE")
    assert out.detail == {"phase": phase, "close_kind": "OPS_RESUME"}
    assert _actions(conn) == []
    assert conn.execute("SELECT status FROM stock_close").fetchone()[0] == "IN_PROGRESS"
    assert read_run_mode(conn) == "RUN"


def _wait_lock_waiters(conn, n, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = conn.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                           "AND wait_event_type = 'Lock'").fetchone()[0]
        if got >= n:
            return
        time.sleep(0.02)
    raise AssertionError("잠금 대기가 생기지 않음")


def _run(fn, out):
    def go():
        try:
            out.append(fn())
        except Exception as e:  # noqa: BLE001  스레드 예외는 본 스레드에서 확인
            out.append(e)
    t = threading.Thread(target=go)
    t.start()
    return t


def test_run_mode_api_vs_start_race(conn, conn_factory, admin):
    # 순서 1: API가 run_state 잠금을 쥔 채 PAUSE로 바꾸고 커밋 → 시작은 그 값을 before로 읽는다
    holder, starter = conn_factory(), conn_factory()
    out: list = []
    with holder.transaction():
        holder.execute("SELECT run_mode FROM run_state WHERE id = 1 FOR UPDATE")
        t = _run(lambda: start_close(starter, admin, _key(), switching=False), out)
        _wait_lock_waiters(conn, 1)
        holder.execute("UPDATE run_state SET run_mode = 'PAUSE'")
    t.join(10)
    assert not t.is_alive() and isinstance(out[0], CloseOk)
    rows = _actions(conn)
    assert [r[1] for r in rows] == ["CLOSE_START"] and rows[0][3] == {"run_mode_before": "PAUSE"}
    assert isinstance(cancel_close(conn, out[0].close_id, admin, _key(), None), CloseOk)

    # 순서 2: 마감 시작이 먼저 run_state 잠금을 기다리고, API는 그 뒤에 줄 선다 → API가 409 CLOSING
    out2: list = []
    out3: list = []
    with holder.transaction():
        holder.execute("SELECT run_mode FROM run_state WHERE id = 1 FOR UPDATE")
        t1 = _run(lambda: start_close(starter, admin, _key(), switching=False), out2)
        _wait_lock_waiters(conn, 1)
        api = conn_factory()
        t2 = _run(lambda: set_run_mode(api, "RUN", admin, _key()), out3)
        _wait_lock_waiters(conn, 2)
    t1.join(10)
    t2.join(10)
    assert not t1.is_alive() and not t2.is_alive()
    assert isinstance(out2[0], CloseOk) and out2[0].run_mode == "PAUSE"
    assert isinstance(out3[0], PlaceError) and (out3[0].status, out3[0].code) == (409, "CLOSING")
    assert read_run_mode(conn) == "PAUSE"


# ==== 실사 열기 · 실사 저장 · 확정 (C-1b · C-4 · C-5 · C-6 · C-3) ====

_ABSENT = object()


@pytest.fixture
def fleet_session(conn):
    """보고 시험과 같은 세대 번호(E)로 세션 줄을 둔다. 출고 보고를 쓰는 시험만 쓴다."""
    conn.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', %s, 'b-test')", (E,))


def _ci(pid, qty=_ABSENT, reason=_ABSENT, note=None) -> CountItem:
    """칸이 없으면 _ABSENT. reason 칸이 있으면 note도 그 값으로 쓴다."""
    return CountItem(pid, qty is not _ABSENT, None if qty is _ABSENT else qty,
                     reason is not _ABSENT, None if reason is _ABSENT else reason, note)


def _ack(conn, close_id, ago_s):
    conn.execute("UPDATE stock_close SET hold_acked_at = now() - make_interval(secs => %s) "
                 "WHERE close_id = %s", (ago_s, close_id))


def _counting(conn, admin) -> int:
    """마감을 시작하고 보류 반영 11초 전으로 두고 실사를 연다. close_id."""
    started = start_close(conn, admin, _key(), switching=False)
    _ack(conn, started.close_id, 11)
    out = open_counting(conn, started.close_id, admin, _key())
    assert isinstance(out, CloseOk), out
    return started.close_id


def _stock(conn, pid) -> int:
    return conn.execute("SELECT stock_qty FROM product WHERE product_id = %s", (pid,)).fetchone()[0]


def _count_row(conn, close_id, pid):
    return conn.execute("SELECT counted_qty, book_qty, reason, note FROM stock_count "
                        "WHERE close_id = %s AND product_id = %s", (close_id, pid)).fetchone()


def _history_n(conn) -> int:
    return conn.execute("SELECT count(*) FROM stock_count_history").fetchone()[0]


def _ledger_n(conn, entry_type="CLOSE_ADJUST") -> int:
    return conn.execute("SELECT count(*) FROM stock_ledger WHERE entry_type = %s",
                        (entry_type,)).fetchone()[0]


def _save_all(conn, admin, close_id, seeded, **over):
    """모든 상품을 지금 재고 그대로 센 것으로 저장한다. over = {kind: (qty, reason[, note])}."""
    items = []
    for kind, pid in seeded["products"].items():
        if kind in over:
            qty, reason, *note = over[kind]
            items.append(_ci(pid, qty, reason, note[0] if note else None))
        else:
            items.append(_ci(pid, _stock(conn, pid)))
    out = save_counts(conn, close_id, admin, _key(), items)
    assert isinstance(out, CountsOk), out
    return out


def _ship(pool, conn, seeded, kind, qty=1):
    """접수됨 운반 건 하나를 만들고 출고 보고(합쳐진 보고) 한 번으로 재고를 뺀다. trip_id."""
    trip = trip_of(seeded, conn, {kind: qty})
    assert apply_report(pool, rep_for(trip)(1, "SHIPPED", placed={kind: qty}), D()) == ReportOut(
        True, "APPLIED")
    return trip


def _alert(conn, code, detail=None) -> int:
    return conn.execute("INSERT INTO alert (level, code, source, message, detail) "
                        "VALUES ('WARN', %s, 'bridge', %s, %s) RETURNING alert_id",
                        (code, f"시험 {code}", Jsonb(detail) if detail is not None else None)
                        ).fetchone()[0]


def _late_detail(late_reason, status, placed):
    return {"trip_id": "T", "epoch": E, "n": 9, "status": status, "reason": "", "robot_id": "pode1",
            "placed": placed, "missing": {}, "stamp": "", "late_reason": late_reason}


def _reasons(out) -> dict:
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "CLOSE_BLOCKED"), out
    return {r["code"]: r for r in out.detail["reasons"]}


# ---- 실사 열기 ----
def test_counting_blocked_reasons(conn, admin, seeded):
    started = start_close(conn, admin, _key(), switching=False)
    cid = started.close_id
    n = len(_actions(conn))
    # 보류 반영 전
    assert _reasons(open_counting(conn, cid, admin, _key())) == {"HOLD_NOT_ACKED": {"code": "HOLD_NOT_ACKED"}}
    # 반영 3초 뒤: 10초까지 남은 시간(올림)
    _ack(conn, cid, 3)
    got = _reasons(open_counting(conn, cid, admin, _key()))
    assert list(got) == ["HOLD_SETTLING"] and got["HOLD_SETTLING"]["wait_s"] in (7, 8)
    # now_sec를 주면 그 시각으로 경과를 잰다: 반영 4.5초 뒤 → 6
    acked = conn.execute("SELECT extract(epoch FROM hold_acked_at)::float8 FROM stock_close").fetchone()[0]
    got = _reasons(open_counting(conn, cid, admin, _key(), now_sec=acked + 4.5))
    assert got == {"HOLD_SETTLING": {"code": "HOLD_SETTLING", "wait_s": 6}}
    # 반영 11초 뒤지만 배정된 운반 건 하나
    _ack(conn, cid, 11)
    trip = trip_of(seeded, conn, {"mentos": 1})
    conn.execute("UPDATE trip SET status = 'ASSIGNED', robot_id = 'pode1' WHERE trip_id = %s", (trip,))
    got = _reasons(open_counting(conn, cid, admin, _key()))
    assert got == {"IN_FLIGHT": {"code": "IN_FLIGHT", "trip_ids": [trip]}}
    with conn.transaction():
        assert close_blockers(conn, cid, "counting") == [{"code": "IN_FLIGHT", "trip_ids": [trip]}]
    # 거절은 아무것도 쓰지 않는다
    assert len(_actions(conn)) == n
    assert conn.execute("SELECT counting_started_at FROM stock_close").fetchone()[0] is None


def test_counting_opens_after_settle(conn, admin):
    started = start_close(conn, admin, _key(), switching=False)
    _ack(conn, started.close_id, 11)
    key = _key()
    out = open_counting(conn, started.close_id, admin, key)
    assert out == CloseOk(started.close_id, "IN_PROGRESS", "PAUSE")
    assert conn.execute("SELECT counting_started_at IS NOT NULL FROM stock_close").fetchone()[0]
    rows = _actions(conn)
    assert rows[-1][1:3] == ("CLOSE_COUNTING", key)
    assert conn.execute("SELECT close_id, account_id FROM admin_action WHERE request_id = %s",
                        (key,)).fetchone() == (started.close_id, admin)
    # 같은 키 다시: 처음 답, 줄은 그대로
    again = open_counting(conn, started.close_id, admin, key)
    assert again == CloseOk(started.close_id, "IN_PROGRESS", "PAUSE", replayed=True)
    assert len(_actions(conn)) == len(rows)
    # 새 키로 다시 열기: 이미 실사 중
    out = open_counting(conn, started.close_id, admin, _key())
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "CLOSE_STATE")
    assert out.detail == {"phase": "COUNTING", "close_kind": "MANUAL"}


def test_counting_state_errors(conn, admin):
    out = open_counting(conn, 999, admin, _key())
    assert isinstance(out, PlaceError) and (out.status, out.code) == (404, "UNKNOWN_CLOSE")
    started = start_close(conn, admin, _key(), switching=False)
    assert isinstance(cancel_close(conn, started.close_id, admin, _key(), None), CloseOk)
    out = open_counting(conn, started.close_id, admin, _key())
    assert isinstance(out, PlaceError) and out.code == "CLOSE_STATE"
    assert out.detail == {"phase": "CANCELLED", "close_kind": "MANUAL"}
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(7001)")
        ops = conn.execute("INSERT INTO stock_close (close_kind, started_by, hold_acked_at) "
                           "VALUES ('OPS_RESUME', NULL, now() - interval '1 minute') "
                           "RETURNING close_id").fetchone()[0]
    out = open_counting(conn, ops, admin, _key())
    assert isinstance(out, PlaceError) and out.code == "CLOSE_STATE"
    assert out.detail == {"phase": "WAITING", "close_kind": "OPS_RESUME"}


def test_counting_ignores_reassign_wait(conn, admin, seeded):
    started = start_close(conn, admin, _key(), switching=False)
    _ack(conn, started.close_id, 11)
    trip = trip_of(seeded, conn, {"mentos": 1})
    conn.execute("UPDATE trip SET status = 'FILLING_PAUSE', robot_id = NULL WHERE trip_id = %s", (trip,))
    assert isinstance(open_counting(conn, started.close_id, admin, _key()), CloseOk)


# ---- 실사 저장 ----
def test_count_view_carries_counted_qty():
    keys = {"product_id", "counted", "counted_qty", "has_diff", "reason", "note"}
    blank = count_view(3, None, None, None, None)
    assert blank["counted_qty"] is None and blank["counted"] is False
    zero = count_view(3, 0, None, None, -2)
    assert zero["counted_qty"] == 0 and zero["counted"] is True and zero["has_diff"] is True
    assert set(blank) == keys and set(zero) == keys   # book_qty · diff_qty는 싣지 않는다


def test_counts_blank_zero_absent(conn, pool, admin, seeded, fleet_session):
    cid = _counting(conn, admin)
    mentos, choco = seeded["products"]["mentos"], seeded["products"]["choco_bar"]
    out = save_counts(conn, cid, admin, _key(), [_ci(mentos, 5, "LOST"), _ci(choco, 0)])
    assert out == CountsOk((
        {"product_id": mentos, "counted": True, "counted_qty": 5, "has_diff": True, "reason": "LOST",
         "note": None},
        {"product_id": choco, "counted": True, "counted_qty": 0, "has_diff": True, "reason": None, "note": None}))
    assert _count_row(conn, cid, mentos) == (5, 20, "LOST", None)
    assert _count_row(conn, cid, choco) == (0, 20, None, None)   # 0은 센 값
    _ship(pool, conn, seeded, "mentos")                          # 장부 20 → 19
    # 수량 칸 없음 + 사유만: 수량 · 장부 시점 그대로
    out = save_counts(conn, cid, admin, _key(), [_ci(mentos, reason="OTHER", note="떨어뜨림")])
    assert out.items == ({"product_id": mentos, "counted": True, "counted_qty": 5, "has_diff": True,
                          "reason": "OTHER", "note": "떨어뜨림"},)
    assert _count_row(conn, cid, mentos) == (5, 20, "OTHER", "떨어뜨림")
    # 사유 칸 없음 + 수량 null: 아직 안 셈으로 되돌림, 사유는 그대로
    out = save_counts(conn, cid, admin, _key(), [_ci(mentos, None)])
    assert out.items == ({"product_id": mentos, "counted": False, "counted_qty": None,
                          "has_diff": False, "reason": "OTHER", "note": "떨어뜨림"},)
    assert _count_row(conn, cid, mentos)[0] is None
    # 저장마다 상품마다 이력 한 줄
    assert conn.execute("SELECT product_id, counted_qty, book_qty, reason FROM stock_count_history "
                        "ORDER BY history_id").fetchall() == [
        (mentos, 5, 20, "LOST"), (choco, 0, 20, None), (mentos, 5, 20, "OTHER"), (mentos, None, 19, "OTHER")]
    assert _actions(conn)[-1][1] == "CLOSE_COUNTING"   # 실사 저장은 admin_action 줄이 없다


def test_counts_replay_no_restamp(conn, pool, admin, seeded, fleet_session):
    cid = _counting(conn, admin)
    mentos, choco = seeded["products"]["mentos"], seeded["products"]["choco_bar"]
    key = _key()
    first = save_counts(conn, cid, admin, key, [_ci(mentos, 18, "LOST"), _ci(choco, 20)])
    n = _history_n(conn)
    _ship(pool, conn, seeded, "mentos")
    again = save_counts(conn, cid, admin, key, [_ci(choco, 20), _ci(mentos, 18, "LOST")])
    assert again == CountsOk(first.items, replayed=True)
    assert _history_n(conn) == n
    assert _count_row(conn, cid, mentos) == (18, 20, "LOST", None)   # 다시 찍지 않음
    # 같은 키 · 다른 상품 집합 · 다른 마감은 충돌
    clash = save_counts(conn, cid, admin, key, [_ci(mentos, 18, "LOST")])
    assert isinstance(clash, PlaceError) and (clash.status, clash.code) == (409, "IDEMPOTENCY_CONFLICT")
    clash = save_counts(conn, cid + 1, admin, key, [_ci(choco, 20), _ci(mentos, 18, "LOST")])
    assert isinstance(clash, PlaceError) and clash.code == "IDEMPOTENCY_CONFLICT"
    assert _history_n(conn) == n


def test_counts_reject_test_run_and_other_without_note(conn, admin, seeded):
    cid = _counting(conn, admin)
    mentos, choco = seeded["products"]["mentos"], seeded["products"]["choco_bar"]
    bad = [
        [_ci(mentos, 3, "TEST_RUN")],
        [_ci(mentos, 3, "OTHER")],
        [_ci(mentos, 3, "OTHER", "  ")],
        [_ci(mentos, 3, "SOMETHING")],
        [_ci(mentos, -1)],
        [_ci(mentos, True)],
        [_ci(mentos, 3), _ci(mentos, 4)],
        [],
    ]
    for items in bad:
        out = save_counts(conn, cid, admin, _key(), items)
        assert isinstance(out, PlaceError) and (out.status, out.code) == (400, "BAD_REQUEST"), items
    out = save_counts(conn, cid, admin, _key(), [_ci(choco, 1), _ci(99999, 1)])
    assert isinstance(out, PlaceError) and (out.status, out.code) == (422, "UNKNOWN_PRODUCT")
    assert conn.execute("SELECT count(*) FROM stock_count").fetchone()[0] == 0
    assert _history_n(conn) == 0


def test_counts_need_open_counting(conn, admin, seeded):
    mentos = seeded["products"]["mentos"]
    out = save_counts(conn, 999, admin, _key(), [_ci(mentos, 1)])
    assert isinstance(out, PlaceError) and (out.status, out.code) == (404, "UNKNOWN_CLOSE")
    started = start_close(conn, admin, _key(), switching=False)
    out = save_counts(conn, started.close_id, admin, _key(), [_ci(mentos, 1)])
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "CLOSE_STATE")
    assert out.detail == {"phase": "WAIT_HOLD", "close_kind": "MANUAL"}


# ---- 확정 ----
def test_confirm_blocked_reasons(conn, pool, admin, seeded, fleet_session):
    cid = _counting(conn, admin)
    p = seeded["products"]
    # NOT_COUNTED: 하나는 줄 없음, 하나는 빈칸
    # box_blue(RL 상품)는 재고 0이라 장부 수량(0)대로 센다
    items = [_ci(pid, 0 if kind == "box_blue" else 20) for kind, pid in p.items() if kind not in ("mentos", "choco_bar")]
    save_counts(conn, cid, admin, _key(), items + [_ci(p["choco_bar"], None)])
    got = _reasons(confirm_close(conn, cid, admin, _key(), {}))
    assert got == {"NOT_COUNTED": {"code": "NOT_COUNTED", "product_ids": sorted([p["mentos"], p["choco_bar"]])}}
    # NO_REASON: 차이에 사유 없음
    save_counts(conn, cid, admin, _key(), [_ci(p["mentos"], 18), _ci(p["choco_bar"], 20)])
    got = _reasons(confirm_close(conn, cid, admin, _key(), {}))
    assert got == {"NO_REASON": {"code": "NO_REASON", "product_ids": [p["mentos"]]}}
    # STOCK_MOVED: 저장 뒤 출고
    save_counts(conn, cid, admin, _key(), [_ci(p["mentos"], reason="LOST")])
    _ship(pool, conn, seeded, "mygummy")
    got = _reasons(confirm_close(conn, cid, admin, _key(), {}))
    assert got == {"STOCK_MOVED": {"code": "STOCK_MOVED", "product_ids": [p["mygummy"]]}}
    # OPEN_ALERTS: 열린 NEGATIVE_STOCK
    save_counts(conn, cid, admin, _key(), [_ci(p["mygummy"], 19)])
    aid = _alert(conn, "NEGATIVE_STOCK")
    got = _reasons(confirm_close(conn, cid, admin, _key(), {}))
    assert got == {"OPEN_ALERTS": {"code": "OPEN_ALERTS", "alerts": [
        {"alert_id": aid, "code": "NEGATIVE_STOCK", "message": "시험 NEGATIVE_STOCK"}]}}
    # IN_FLIGHT도 확정을 막는다
    trip = trip_of(seeded, conn, {"mentos": 1})
    conn.execute("UPDATE trip SET status = 'HELD', robot_id = 'pode1' WHERE trip_id = %s", (trip,))
    got = _reasons(confirm_close(conn, cid, admin, _key(), {aid: "COUNTED_ALREADY"}))
    assert got == {"IN_FLIGHT": {"code": "IN_FLIGHT", "trip_ids": [trip]}}
    # 막힌 확정은 아무것도 쓰지 않는다
    assert _ledger_n(conn) == 0
    assert conn.execute("SELECT status FROM alert WHERE alert_id = %s", (aid,)).fetchone()[0] == "OPEN"
    assert conn.execute("SELECT status FROM stock_close").fetchone()[0] == "IN_PROGRESS"
    assert "ALERT_RESOLVE" not in [r[1] for r in _actions(conn)]


def test_confirm_state_errors(conn, admin, seeded):
    out = confirm_close(conn, 999, admin, _key(), {})
    assert isinstance(out, PlaceError) and (out.status, out.code) == (404, "UNKNOWN_CLOSE")
    started = start_close(conn, admin, _key(), switching=False)
    _ack(conn, started.close_id, 11)
    out = confirm_close(conn, started.close_id, admin, _key(), {})
    assert isinstance(out, PlaceError) and out.code == "CLOSE_STATE"
    assert out.detail == {"phase": "WAITING", "close_kind": "MANUAL"}


def test_late_ship_before_confirm_then_recount(conn, pool, admin, seeded, fleet_session):
    cid = _counting(conn, admin)
    mentos = seeded["products"]["mentos"]
    _save_all(conn, admin, cid, seeded, mentos=(18, "LOST"))     # 장부 20, 센 수 18
    _ship(pool, conn, seeded, "mentos")                           # 늦은 출고: 재고 19
    got = _reasons(confirm_close(conn, cid, admin, _key(), {}))
    assert got == {"STOCK_MOVED": {"code": "STOCK_MOVED", "product_ids": [mentos]}}
    # 그 상품만 다시 센다: 출고로 하나 빠져 17
    save_counts(conn, cid, admin, _key(), [_ci(mentos, 17)])
    assert _count_row(conn, cid, mentos) == (17, 19, "LOST", None)
    out = confirm_close(conn, cid, admin, _key(), {})
    assert isinstance(out, CloseOk) and out.status == "CONFIRMED"
    assert out.adjusted == ({"product_id": mentos, "change_qty": -2},)
    assert conn.execute("SELECT product_id, change_qty, qty_after FROM stock_ledger "
                        "WHERE entry_type = 'CLOSE_ADJUST'").fetchall() == [(mentos, -2, 17)]
    assert _stock(conn, mentos) == 17


def test_confirm_late_report_rule(conn, pool, admin, seeded, fleet_session):
    # 실제 보고로 만든 LATE_REPORT 둘: NOT_ALLOWED(출고 뒤 담은 수가 바뀐 출고 보고) · STALE_EPOCH
    trip = trip_of(seeded, conn, {"mentos": 2})
    rep = rep_for(trip)
    assert apply_report(pool, rep(1, "SHIPPED", placed={"mentos": 1}, missing={"mentos": 1}), D()).result == "APPLIED"
    assert apply_report(pool, rep(2, "SHIPPED", placed={"mentos": 2}), D()) == ReportOut(
        True, "LATE_REPORT", "NOT_ALLOWED")
    assert apply_report(pool, rep(3, "SHIPPED", epoch=E + 5, placed={"mentos": 2}), D()) == ReportOut(
        True, "LATE_REPORT", "STALE_EPOCH")
    blocking, stale = [r[0] for r in conn.execute(
        "SELECT alert_id FROM alert WHERE code = 'LATE_REPORT' ORDER BY alert_id").fetchall()]
    # 꾸민 줄: 담은 수 모두 0(막지 않음), INVALID_REPORT + PARTIAL + 담은 수 > 0(막음)
    zero = _alert(conn, "LATE_REPORT", _late_detail("NOT_ALLOWED", "SHIPPED", {"mentos": 0}))
    invalid = _alert(conn, "LATE_REPORT", _late_detail("INVALID_REPORT", "PARTIAL", {"mentos": 0, "mygummy": 3}))
    received = _alert(conn, "LATE_REPORT", _late_detail("NOT_ALLOWED", "RECEIVED", {"mentos": 1}))
    _alert(conn, "LATE_REPORT", _late_detail("INVALID_REPORT", "SHIPPED", {"mentos": "x"}))  # 모양이 달라도 오류 없이 막지 않음
    _alert(conn, "LATE_REPORT", _late_detail("INVALID_REPORT", "SHIPPED", [1]))
    cid = _counting(conn, admin)
    _save_all(conn, admin, cid, seeded)
    got = _reasons(confirm_close(conn, cid, admin, _key(), {}))
    assert [a["alert_id"] for a in got["OPEN_ALERTS"]["alerts"]] == [blocking, invalid]
    with conn.transaction():
        assert close_blockers(conn, cid, "confirm", {blocking: "NO_STOCK_IMPACT"}) == [
            {"code": "OPEN_ALERTS", "alerts": [
                {"alert_id": invalid, "code": "LATE_REPORT",
                 "message": "시험 LATE_REPORT"}]}]
    # 막지 않는 알림에 처리 사유를 주면 400
    for aid in (stale, zero, received):
        out = confirm_close(conn, cid, admin, _key(), {blocking: "NO_STOCK_IMPACT", invalid: "NO_STOCK_IMPACT",
                                                        aid: "NO_STOCK_IMPACT"})
        assert isinstance(out, PlaceError) and (out.status, out.code) == (400, "BAD_REQUEST")
    out = confirm_close(conn, cid, admin, _key(), {blocking: "NO_STOCK_IMPACT", invalid: "COUNTED_ALREADY"})
    assert isinstance(out, CloseOk) and out.status == "CONFIRMED"
    assert dict(conn.execute("SELECT alert_id, status FROM alert WHERE code = 'LATE_REPORT' "
                             "AND alert_id <= %s", (received,)).fetchall()) == {
        blocking: "RESOLVED", invalid: "RESOLVED", stale: "OPEN", zero: "OPEN", received: "OPEN"}


def test_confirm_with_resolutions(conn, admin, seeded):
    p = seeded["products"]
    short_order, _ = insert_trip(conn, seeded["account_id"], {"mentos": 3})
    ok_order, _ = insert_trip(conn, seeded["account_id"], {"choco_ball": 1})
    cid = _counting(conn, admin)
    _save_all(conn, admin, cid, seeded, mentos=(2, "LOST"), choco_bar=(21, "OTHER", "상자 밑"))
    neg = _alert(conn, "NEGATIVE_STOCK")
    fail = _alert(conn, "STOCK_SHIP_FAILED")
    bad = confirm_close(conn, cid, admin, _key(), {neg: "COUNTED_ALREADY", fail: "FIXED"})
    assert isinstance(bad, PlaceError) and (bad.status, bad.code) == (400, "BAD_REQUEST")
    key = _key()
    out = confirm_close(conn, cid, admin, key, {neg: "COUNTED_ALREADY", fail: "NO_STOCK_IMPACT"})
    adjusted = tuple(sorted([{"product_id": p["mentos"], "change_qty": -18},
                             {"product_id": p["choco_bar"], "change_qty": 1}], key=lambda d: d["product_id"]))
    assert out == CloseOk(cid, "CONFIRMED", "RUN", adjusted=adjusted, recheck_short=(short_order,))
    # 알림 해결 + ALERT_RESOLVE 줄
    assert conn.execute("SELECT alert_id, status, resolved_by, resolved_at IS NOT NULL FROM alert "
                        "ORDER BY alert_id").fetchall() == [(neg, "RESOLVED", admin, True),
                                                            (fail, "RESOLVED", admin, True)]
    assert conn.execute("SELECT alert_id, close_id, request_id, payload FROM admin_action "
                        "WHERE action = 'ALERT_RESOLVE' ORDER BY action_id").fetchall() == [
        (neg, cid, None, {"resolution": "COUNTED_ALREADY"}), (fail, cid, None, {"resolution": "NO_STOCK_IMPACT"})]
    # 차이 행만 CLOSE_ADJUST, count_id 연결, 재고 = 센 수
    assert conn.execute("SELECT l.product_id, l.change_qty, l.account_id, c.close_id FROM stock_ledger l "
                        "JOIN stock_count c USING (count_id) WHERE l.entry_type = 'CLOSE_ADJUST' "
                        "ORDER BY l.product_id").fetchall() == [
        (d["product_id"], d["change_qty"], admin, cid) for d in adjusted]
    assert _stock(conn, p["mentos"]) == 2 and _stock(conn, p["choco_bar"]) == 21
    # 대기 주문은 읽기만: 상태 그대로
    assert conn.execute("SELECT order_id, status FROM orders ORDER BY order_id").fetchall() == [
        (short_order, "RECEIVED"), (ok_order, "RECEIVED")]
    # 작업 모드 복원, 줄 순서: ALERT_RESOLVE … SERVICE_RESUME → CLOSE_CONFIRM(마지막)
    assert read_run_mode(conn) == "RUN"
    rows = _actions(conn)
    assert [r[1] for r in rows][-4:] == ["ALERT_RESOLVE", "ALERT_RESOLVE", "SERVICE_RESUME", "CLOSE_CONFIRM"]
    assert rows[-1][2] == key
    assert rows[-1][3] == {"run_mode_before": "RUN", "run_mode_after": "RUN",
                           "adjusted": list(adjusted), "recheck_short": [short_order]}
    assert conn.execute("SELECT status, finished_by FROM stock_close").fetchone() == ("CONFIRMED", admin)


def test_confirm_replay_same_answer(conn, admin, seeded):
    short_order, _ = insert_trip(conn, seeded["account_id"], {"mentos": 3})
    cid = _counting(conn, admin)
    _save_all(conn, admin, cid, seeded, mentos=(1, "LOST"))
    key = _key()
    first = confirm_close(conn, cid, admin, key, {})
    assert isinstance(first, CloseOk) and first.recheck_short == (short_order,)
    n_ledger, n_actions = _ledger_n(conn), len(_actions(conn))
    again = confirm_close(conn, cid, admin, key, {})
    assert again == CloseOk(cid, "CONFIRMED", "RUN", replayed=True, adjusted=first.adjusted,
                            recheck_short=first.recheck_short)
    assert (_ledger_n(conn), len(_actions(conn))) == (n_ledger, n_actions)
    # 새 키로 다시 확정: 끝난 마감
    out = confirm_close(conn, cid, admin, _key(), {})
    assert isinstance(out, PlaceError) and out.code == "CLOSE_STATE"
    assert out.detail == {"phase": "CONFIRMED", "close_kind": "MANUAL"}


def test_rejected_confirm_same_key_rechecks(conn, admin, seeded):
    cid = _counting(conn, admin)
    mentos = seeded["products"]["mentos"]
    key = _key()
    out = confirm_close(conn, cid, admin, key, {})
    assert _reasons(out)["NOT_COUNTED"]["product_ids"] == sorted(seeded["products"].values())
    _save_all(conn, admin, cid, seeded, mentos=(19, "DAMAGE_FOUND"))
    out = confirm_close(conn, cid, admin, key, {})
    assert isinstance(out, CloseOk) and not out.replayed
    assert out.adjusted == ({"product_id": mentos, "change_qty": -1},)


def test_ship_during_confirm_retries_after(conn, conn_factory, pool, admin, seeded, fleet_session):
    cid = _counting(conn, admin)
    _save_all(conn, admin, cid, seeded)
    mentos = seeded["products"]["mentos"]
    trip = trip_of(seeded, conn, {"mentos": 1})
    rep = rep_for(trip)(1, "SHIPPED", placed={"mentos": 1})
    confirmer = conn_factory()
    with confirmer.transaction():
        out = confirm_close(confirmer, cid, admin, _key(), {})
        assert isinstance(out, CloseOk) and out.status == "CONFIRMED"
        # 확정 트랜잭션이 7001 배타를 쥔 동안: 출고 보고는 잠금 대기 초과(두 번) → DB 오류
        late = apply_report(pool, rep, D())
        assert late == ReportOut(False, reason="DB_ERROR")
    assert _stock(conn, mentos) == 20
    # 확정 커밋 뒤 같은 번호로 다시 오면 반영, 재고는 한 번만 뺀다
    assert apply_report(pool, rep, D()) == ReportOut(True, "APPLIED")
    assert apply_report(pool, rep, D()) == ReportOut(True, "DUPLICATE")
    assert _stock(conn, mentos) == 19
    assert _ledger_n(conn, "SHIP") == 1
    assert conn.execute("SELECT status FROM stock_close").fetchone()[0] == "CONFIRMED"


def test_confirm_fits_timeouts(conn, admin, seeded):
    # 상품 20개(시험 상품 5 + RL 상품 box_blue 1 + 14) · 차이 10개 · 알림 3개 → statement_timeout 1.5초 안 (C-7, IR-50)
    with conn.transaction():
        for i in range(14):
            pid = conn.execute("INSERT INTO product (kind, name) VALUES (%s, %s) RETURNING product_id",
                               (f"extra_{i}", f"시험 상품 {i}")).fetchone()[0]
            conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                         "VALUES (%s, 'INBOUND', 20, 'REGULAR')", (pid,))
        for _ in range(5):
            insert_trip(conn, seeded["account_id"], {"mentos": 2, "mygummy": 1})
    # box_blue(재고 0)는 차이 없는 쪽(뒤)에 두고, 모든 상품은 장부 수량(book_qty)을 읽어 센다
    rows = conn.execute("SELECT product_id, stock_qty FROM product ORDER BY (kind = 'box_blue'), product_id").fetchall()
    pids = [r[0] for r in rows]
    books = dict(rows)
    assert len(pids) == 20
    cid = _counting(conn, admin)
    items = [_ci(pid, books[pid] - (i % 3) - 1 if i < 10 else books[pid], "COUNT_DIFF" if i < 10 else _ABSENT)
             for i, pid in enumerate(pids)]
    assert isinstance(save_counts(conn, cid, admin, _key(), items), CountsOk)
    alerts = {_alert(conn, "NEGATIVE_STOCK"): "COUNTED_ALREADY", _alert(conn, "STOCK_SHIP_FAILED"): "NO_STOCK_IMPACT",
              _alert(conn, "LATE_REPORT", _late_detail("NOT_ALLOWED", "SHIPPED", {"mentos": 1})): "NO_STOCK_IMPACT"}
    # 브리지 연결과 같은 한도(core/db.py SESSION_OPTIONS)
    conn.execute("SET statement_timeout = 1500")
    conn.execute("SET lock_timeout = 500")
    t0 = time.monotonic()
    out = confirm_close(conn, cid, admin, _key(), alerts)
    took = time.monotonic() - t0
    assert isinstance(out, CloseOk) and len(out.adjusted) == 10
    assert took < 1.5, took


# ---- 정지 · 재개 반영 기록 (C-1b · C-1c) ----
def _acks(conn, close_id):
    return conn.execute("SELECT hold_acked_at, release_acked_at FROM stock_close "
                        "WHERE close_id = %s", (close_id,)).fetchone()


def test_record_acks_hold_once(conn, admin):
    started = start_close(conn, admin, _key(), switching=False)
    record_acks(conn, pause_applied=True, run_applied=False)
    first = _acks(conn, started.close_id)[0]
    assert first is not None
    record_acks(conn, pause_applied=True, run_applied=False)
    assert _acks(conn, started.close_id)[0] == first


def test_hold_ack_when_started_paused(conn, admin):
    _set_mode(conn, "PAUSE")
    started = start_close(conn, admin, _key(), switching=False)
    assert _acks(conn, started.close_id) == (None, None)
    record_acks(conn, pause_applied=True, run_applied=False)
    assert _acks(conn, started.close_id)[0] is not None


def test_record_acks_not_when_run(conn, admin):
    started = start_close(conn, admin, _key(), switching=False)
    _set_mode(conn, "RUN")
    record_acks(conn, pause_applied=True, run_applied=False)
    assert _acks(conn, started.close_id) == (None, None)
    record_acks(conn, pause_applied=False, run_applied=False)
    assert _acks(conn, started.close_id) == (None, None)


def test_release_ack_after_restore(conn, admin):
    started = start_close(conn, admin, _key(), switching=False)
    cancel_close(conn, started.close_id, admin, _key(), None)
    assert _acks(conn, started.close_id)[1] is None
    record_acks(conn, pause_applied=False, run_applied=False)
    assert _acks(conn, started.close_id)[1] is None
    record_acks(conn, pause_applied=False, run_applied=True)
    first = _acks(conn, started.close_id)[1]
    assert first is not None
    record_acks(conn, pause_applied=False, run_applied=True)
    assert _acks(conn, started.close_id)[1] == first


def test_release_ack_skips_after_manual_mode_change(conn, admin, seeded):
    started = start_close(conn, admin, _key(), switching=False)
    cancel_close(conn, started.close_id, admin, _key(), None)
    set_run_mode(conn, "PAUSE", admin, _key())
    set_run_mode(conn, "RUN", admin, _key())
    record_acks(conn, pause_applied=False, run_applied=True)
    assert _acks(conn, started.close_id)[1] is None


# ---- 마감 종료의 작업 모드 판정(부록 A 3): 정지 중 · 값 모름 · 마감 중 정지 기록이면 PAUSE ----
def _ready(conn, admin, seeded) -> int:
    cid = _counting(conn, admin)
    _save_all(conn, admin, cid, seeded)
    return cid


def _finish(conn, cid, admin, how, estop):
    if how == "confirm":
        return close_mod.confirm_close(conn, cid, admin, _key(), {}, estop=estop)
    return close_mod.cancel_close(conn, cid, admin, _key(), None, estop=estop)


def _end(conn, cid, how):
    action = "CLOSE_CONFIRM" if how == "confirm" else "CLOSE_CANCEL"
    p = conn.execute("select payload from admin_action where close_id=%s and action=%s",
                     (cid, action)).fetchone()[0]
    acked = conn.execute("select release_acked_at is not null from stock_close where close_id=%s",
                         (cid,)).fetchone()[0]
    return (p["run_mode_before"], p["run_mode_after"]), acked


def _estop_row(conn, sec):
    record_estop(conn, EStopView(True, "ADMIN", (sec, 0)))


def _release_row(conn, admin, sec):
    conn.execute("insert into admin_action (account_id, action, request_id, result, payload) values "
                 "(%s, 'ESTOP_RELEASE', %s, 'SENT', %s)", (admin, _key(), Jsonb({"stamp": {"sec": sec, "nanosec": 0}})))


@pytest.mark.parametrize("how", ["confirm", "cancel"])
@pytest.mark.parametrize("value", [True, None])
def test_close_finish_pause_by_value(conn, admin, seeded, how, value):
    cid = _ready(conn, admin, seeded)
    out = _finish(conn, cid, admin, how, lambda: value)
    assert out.run_mode == "PAUSE" and read_run_mode(conn) == "PAUSE"
    assert _end(conn, cid, how) == (("RUN", "PAUSE"), True)


@pytest.mark.parametrize("how", ["confirm", "cancel"])
@pytest.mark.parametrize("case, want", [("before", "RUN"), ("estop_after", "PAUSE"), ("release_after", "PAUSE")])
def test_close_finish_by_rows(conn, admin, seeded, how, case, want):
    if case == "before":                                   # 시작 전 기록은 세지 않음
        _estop_row(conn, 900)
        _release_row(conn, admin, 900)
        _set_mode(conn, "RUN")
    cid = _ready(conn, admin, seeded)
    if case == "estop_after":
        _estop_row(conn, 901)                              # ESTOP 줄만
    if case == "release_after":
        _release_row(conn, admin, 902)                     # ESTOP_RELEASE 줄만
    out = _finish(conn, cid, admin, how, lambda: False)
    assert out.run_mode == want and read_run_mode(conn) == want
    assert _end(conn, cid, how) == (("RUN", want), want == "PAUSE")


@pytest.mark.parametrize("how", ["row", "value"])
def test_finish_reads_estop_after_lock(conn, conn_factory, admin, seeded, how):
    cid = _ready(conn, admin, seeded)
    holder, closer = conn_factory(), conn_factory()
    flag, out = [False], []
    with holder.transaction():
        holder.execute("SELECT 1 FROM run_state WHERE id = 1 FOR UPDATE")
        t = _run(lambda: close_mod.cancel_close(closer, cid, admin, _key(), None, estop=lambda: flag[0]), out)
        _wait_lock_waiters(conn, 1)                        # 종료가 run_state를 기다림
        if how == "row":
            _estop_row(holder, 903)                        # 기다리는 동안 정지 기록이 커밋됨
        else:
            flag[0] = True                                 # 기다리는 동안 메모리 값이 정지로
    t.join(10)
    assert not t.is_alive() and out[0].run_mode == "PAUSE"


@pytest.mark.parametrize("first", ["finish", "estop"])
def test_finish_and_estop_record_race(conn, conn_factory, admin, seeded, first):
    cid = _ready(conn, admin, seeded)
    holder, closer, rec = conn_factory(), conn_factory(), conn_factory()
    out_f, out_e = [], []
    view = EStopView(True, "TABLET", (904, 0))
    jobs = {"finish": lambda: _run(lambda: close_mod.cancel_close(closer, cid, admin, _key(), None,
                                                                 estop=lambda: False), out_f),
            "estop": lambda: _run(lambda: record_estop(rec, view), out_e)}
    second = "estop" if first == "finish" else "finish"
    with holder.transaction():
        holder.execute("SELECT 1 FROM run_state WHERE id = 1 FOR UPDATE")
        t1 = jobs[first]()
        _wait_lock_waiters(conn, 1)
        t2 = jobs[second]()
        _wait_lock_waiters(conn, 2)
    t1.join(10)
    t2.join(10)
    assert not t1.is_alive() and not t2.is_alive()         # 교착 없음
    assert read_run_mode(conn) == "PAUSE"                  # 어느 쪽이 먼저든 끝 값은 PAUSE
    want = "RUN" if first == "finish" else "PAUSE"         # 종료가 먼저면 RUN을 쓰고, 정지 기록이 곧 PAUSE로
    assert out_f[0].run_mode == want and _end(conn, cid, "cancel") == (("RUN", want), want == "PAUSE")
