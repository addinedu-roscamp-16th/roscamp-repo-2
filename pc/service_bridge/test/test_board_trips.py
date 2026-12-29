"""끝나지 않은 운반 건 목록 core 시험 (시험 DB, 설계 6.3)."""
import logging
import threading
import time

import psycopg
import pytest
from psycopg import errors
from conftest import _dsn
from test_reports import D

from service_bridge.core import board_trips
from service_bridge.core.board_trips import BoardTripsOut, list_board_trips, list_open_trips
from service_bridge.core.db import make_pool
from service_bridge.core.dispatch import record_ack
from service_bridge.core.hello import apply_hello
from service_bridge.core.types import HelloIn, HelloOut
from service_bridge.tools.trips import insert_trip


def _deadline():
    return time.monotonic() + 2.5


def _trip(conn, seeded, items, *, dispatch=True):
    """운반 건 하나 + (기본) trip_dispatch 줄. 줄이 없으면 접수 API 밖에서 넣은 건."""
    _, trip_id = insert_trip(conn, seeded["account_id"], items)
    if dispatch:
        conn.execute("INSERT INTO trip_dispatch (trip_id) VALUES (%s)", (trip_id,))
    return trip_id


def test_lists_open_and_unacked_trips_in_created_order(pool, conn, seeded):
    a = _trip(conn, seeded, {"mentos": 2, "choco_bar": 1})
    b = _trip(conn, seeded, {"mygummy": 1})
    record_ack(conn, a, True, "")                      # a: 넘김, b: 아직 안 넘김
    created = dict(conn.execute("SELECT trip_id, created_at FROM trip").fetchall())

    out = list_board_trips(pool, _deadline())

    assert out.accepted is True and out.reason == ""
    assert [t.trip_id for t in out.trips] == [a, b]
    first = out.trips[0]
    assert first.items == {"mentos": 2, "choco_bar": 1}
    assert (first.trip_index, first.trip_count) == (1, 1)
    assert first.submitted_at == created[a]
    assert first.status == "RECEIVED" and first.robot_id == ""
    assert first.placed == {} and first.missing == {}
    assert (first.report_epoch, first.report_n) == (0, 0)
    assert out.trips[1].submitted_at == created[b]


@pytest.mark.parametrize("status", ["SHIPPED", "PARTIAL", "CANCELLED"])
def test_final_trips_are_left_out(pool, conn, seeded, status):
    t = _trip(conn, seeded, {"mentos": 1})
    conn.execute("UPDATE trip SET status = %s WHERE trip_id = %s", (status, t))
    assert list_board_trips(pool, _deadline()).trips == []


def test_rejected_trip_is_left_out_but_accepted_stays(pool, conn, seeded):
    bad = _trip(conn, seeded, {"mentos": 1})
    ok = _trip(conn, seeded, {"mygummy": 1})
    record_ack(conn, bad, False, "INVALID_REQUEST")
    record_ack(conn, ok, True, "")
    assert [t.trip_id for t in list_board_trips(pool, _deadline()).trips] == [ok]


def test_held_trip_is_listed_with_status_held(pool, conn, seeded):
    t = _trip(conn, seeded, {"mentos": 1})
    order_id = conn.execute("SELECT order_id FROM trip WHERE trip_id = %s", (t,)).fetchone()[0]
    conn.execute("UPDATE trip SET status = 'HELD', robot_id = 'pode1', "
                 "report_epoch = 2, report_n = 5 WHERE trip_id = %s", (t,))
    conn.execute(
        "UPDATE trip_item SET qty_placed = 1 WHERE trip_id = %s", (t,))
    conn.execute(
        "INSERT INTO status_history (order_id, trip_id, from_status, to_status, reason, actor) "
        "VALUES (%s, %s, 'RECEIVED', 'HELD', 'FLEET_RESTART', 'SYSTEM')", (order_id, t))
    got = list_board_trips(pool, _deadline()).trips
    assert len(got) == 1
    assert got[0].status == "HELD" and got[0].reason == "FLEET_RESTART"
    assert got[0].robot_id == "pode1"
    assert got[0].placed == {"mentos": 1} and got[0].missing == {}
    assert (got[0].report_epoch, got[0].report_n) == (2, 5)


def test_trip_without_dispatch_row_is_left_out(pool, conn, seeded):
    _trip(conn, seeded, {"mentos": 1}, dispatch=False)
    assert list_board_trips(pool, _deadline()).trips == []


def test_db_error_gives_not_accepted(test_db):
    from conftest import _dsn
    p = make_pool(_dsn(test_db))
    p.close()
    out = list_board_trips(p, _deadline())
    assert out.accepted is False and out.reason == "DB_ERROR" and out.trips == []


# ---- fleet용 목록: 세대 번호 확인 (C-01) ----
def test_open_trips_match_board_trips_when_epoch_matches(pool, conn, seeded):
    assert apply_hello(pool, HelloIn("fleet", "b1"), D()) == HelloOut(True, 1)
    a = _trip(conn, seeded, {"mentos": 2})
    _trip(conn, seeded, {"mygummy": 1})
    record_ack(conn, a, True, "")

    out = list_open_trips(pool, 1, D())

    assert out.accepted is True and out.reason == ""
    assert len(out.trips) == 2
    assert out.trips == list_board_trips(pool, _deadline()).trips


@pytest.mark.parametrize("asked", [0, 2])
def test_open_trips_reject_other_epoch(pool, conn, seeded, log_of, asked):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    _trip(conn, seeded, {"mentos": 1})
    with log_of("service_bridge.core.board_trips", logging.WARNING) as caplog:
        out = list_open_trips(pool, asked, D())
    assert out == BoardTripsOut(False, [], "INVALID_REQUEST")
    lines = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(lines) == 1 and str(asked) in lines[0] and "1" in lines[0]


def test_open_trips_reject_without_session(pool, conn, seeded, log_of):
    _trip(conn, seeded, {"mentos": 1})
    with log_of("service_bridge.core.board_trips", logging.WARNING) as caplog:
        out = list_open_trips(pool, 1, D())
    assert out == BoardTripsOut(False, [], "INVALID_REQUEST")
    lines = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(lines) == 1 and "없음" in lines[0]


def test_hello_waits_for_list_that_holds_the_session(pool, conn, seeded, test_db, monkeypatch):
    """목록이 세션 줄을 FOR SHARE로 잡고 있는 동안 Hello는 기다린다."""
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    _trip(conn, seeded, {"mentos": 1})
    real = board_trips._read
    entered, release = threading.Event(), threading.Event()

    def slow(c):
        entered.set()
        assert release.wait(10)
        return real(c)

    monkeypatch.setattr(board_trips, "_read", slow)
    result = {}
    t_list = threading.Thread(
        target=lambda: result.update(list=list_open_trips(pool, 1, time.monotonic() + 20)))
    t_list.start()
    assert entered.wait(5)
    t_hello = threading.Thread(
        target=lambda: result.update(hello=apply_hello(pool, HelloIn("fleet", "b2"),
                                                       time.monotonic() + 20)))
    t_hello.start()
    t_hello.join(0.5)
    assert t_hello.is_alive()          # 목록이 줄을 잡고 있어 Hello가 기다림
    release.set()
    t_list.join(10)
    t_hello.join(10)
    assert result["list"].accepted is True and len(result["list"].trips) == 1
    assert result["hello"] == HelloOut(True, 2)


def test_list_waits_for_uncommitted_hello_then_rejects_old_epoch(pool, conn, seeded, test_db,
                                                                 monkeypatch):
    """Hello가 세션 줄을 바꾸고 커밋하기 전에 온 목록은 기다렸다가 40001을 받고, 다시 시도해 거절된다.

    잠금 대기에 들어간 것을 보고 바로 커밋해 lock_timeout(500ms)보다 먼저 풀어 주므로 55P03 경로가 아니다.
    첫 시도가 SerializationFailure였음도 단언한다.
    """
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    _trip(conn, seeded, {"mentos": 1})
    seen = []
    real_guarded = board_trips.run_tx_guarded

    def spy(p, fn, deadline, on_error):
        def wrapped(c):
            try:
                return fn(c)
            except Exception as e:
                seen.append(type(e))
                raise
        return real_guarded(p, wrapped, deadline, on_error)

    monkeypatch.setattr(board_trips, "run_tx_guarded", spy)
    result = {}
    with psycopg.connect(_dsn(test_db)) as other:
        other.execute("SELECT epoch FROM bridge_session WHERE node = 'fleet' FOR UPDATE")
        other.execute("UPDATE bridge_session SET epoch = 2 WHERE node = 'fleet'")
        t = threading.Thread(
            target=lambda: result.update(out=list_open_trips(pool, 1, time.monotonic() + 20)))
        t.start()
        stop = time.monotonic() + 5
        while time.monotonic() < stop:   # 목록 연결이 줄 잠금을 기다리는 것을 확인
            if conn.execute("SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                            "AND query LIKE '%FOR SHARE%'").fetchone():
                break
            time.sleep(0.01)
        else:
            pytest.fail("목록이 잠금 대기에 들어가지 않음")
        assert t.is_alive()
        other.commit()       # lock_timeout 500ms 안에 풀어 준다
    t.join(10)
    assert not t.is_alive()
    assert seen == [errors.SerializationFailure]   # 55P03이 아니라 40001 경로
    assert result["out"] == BoardTripsOut(False, [], "INVALID_REQUEST")   # DB_ERROR가 아님


# ---- RL 운반 건: 같은 주문 일반 운반 건이 끝나기 전에는 central 복원 목록에서 뺌 ----
def _rl_order(conn, seeded):
    from service_bridge.core.intake import place_order
    from service_bridge.core.types import OrderLine, OrderRequest
    pid = seeded["products"]["box_blue"]
    conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) "
                 "VALUES (%s, 'INBOUND', 1, 'REGULAR')", (pid,))
    items = (OrderLine(seeded["products"]["mentos"], 1), OrderLine(pid, 1))
    res = place_order(conn, OrderRequest(seeded["accounts"]["tester"], items), "rl-bt")
    assert not hasattr(res, "code"), res
    return res                                            # -1 일반, -2 RL


def test_board_trips_hides_held_rl(pool, conn, seeded):
    assert apply_hello(pool, HelloIn("fleet", "b1"), D()) == HelloOut(True, 1)
    res = _rl_order(conn, seeded)
    general, rl = res.trip_ids
    conn.execute("UPDATE trip SET status = 'TRANSPORTING' WHERE trip_id = %s", (general,))
    conn.execute("UPDATE orders SET status = 'TRANSPORTING' WHERE order_id = %s", (res.order_id,))
    assert [t.trip_id for t in list_board_trips(pool, _deadline()).trips] == [general]
    # 주행 관제 복구 목록은 그대로(목록에 없으면 끝난 건이라는 판단을 바꾸지 않음)
    assert [t.trip_id for t in list_open_trips(pool, 1, D()).trips] == [general, rl]


def test_board_trips_shows_rl_after_general_done(pool, conn, seeded):
    res = _rl_order(conn, seeded)
    general, rl = res.trip_ids
    conn.execute("UPDATE trip SET status = 'SHIPPED' WHERE trip_id = %s", (general,))
    conn.execute("UPDATE orders SET status = 'ASSIGNED' WHERE order_id = %s", (res.order_id,))
    assert [t.trip_id for t in list_board_trips(pool, _deadline()).trips] == [rl]
