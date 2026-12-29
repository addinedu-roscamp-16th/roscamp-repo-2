"""남은 운반 건 · 막힌 이유 blocking_trips (6회차 C-15, 마감 설계 9-1) 시험: 실제 PostgreSQL 시험 DB."""
import pytest
from service_bridge.core.blocking import BlockingTrip, blocking_trips, hard_blocking
from service_bridge.core.reports import apply_report
from service_bridge.tools.trips import insert_trip
from test_reports import D, E, rep_for, trip_of



@pytest.fixture(autouse=True)
def session(conn):
    """보고는 지금 세대와 같은 번호만 반영하므로 보고 시험 기본 번호(E=7)로 세션 줄을 둔다 (C-01)."""
    conn.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', %s, 'b-test')",
                 (E,))


def _order_of(conn, trip):
    return conn.execute("select order_id from trip where trip_id = %s", (trip,)).fetchone()[0]


def _to(pool, trip, *steps):
    """steps: (status, kw) 차례로 보고한다. 번호는 1부터."""
    rep = rep_for(trip)
    for n, (status, kw) in enumerate(steps, 1):
        apply_report(pool, rep(n, status, **kw), D())


def test_empty_when_nothing_started(pool, conn, seeded):
    trip_of(seeded, conn, {"mentos": 1})
    assert blocking_trips(conn) == []


def test_progressing_trips_have_no_reason(pool, conn, seeded):
    a = trip_of(seeded, conn, {"mentos": 1})
    f = trip_of(seeded, conn, {"mentos": 1})
    t = trip_of(seeded, conn, {"mentos": 1})
    _to(pool, a, ("ASSIGNED", {}))
    _to(pool, f, ("ASSIGNED", {}), ("FILLING", {}))
    _to(pool, t, ("ASSIGNED", {}), ("FILLING", {}), ("TRANSPORTING", {"placed": {"mentos": 1}}))
    assert blocking_trips(conn) == [
        BlockingTrip(a, _order_of(conn, a), "ASSIGNED", "pode1", None, False),
        BlockingTrip(f, _order_of(conn, f), "FILLING", "pode1", None, False),
        BlockingTrip(t, _order_of(conn, t), "TRANSPORTING", "pode1", None, False),
    ]


def test_held_carries_its_reason(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    _to(pool, t, ("FILLING", {}), ("HELD", {"reason": "ARM_FAULT"}))
    assert blocking_trips(conn) == [BlockingTrip(t, _order_of(conn, t), "HELD", "pode1", "ARM_FAULT", False)]


def test_filling_pause_with_robot_is_not_reassign_wait(pool, conn, seeded):
    t = trip_of(seeded, conn, {"mentos": 1})
    _to(pool, t, ("FILLING", {}), ("FILLING_PAUSE", {"reason": "OUT_OF_STOCK"}))
    assert blocking_trips(conn) == [
        BlockingTrip(t, _order_of(conn, t), "FILLING_PAUSE", "pode1", "OUT_OF_STOCK", False)]


def test_filling_pause_without_robot_is_reassign_wait(pool, conn, seeded):
    # 재배정 대기는 빼지 않고 표시만 한다: 모드 전환은 빼고(U-12), 마감은 아직 정하지 않음(9-1)
    t = trip_of(seeded, conn, {"mentos": 1})
    _to(pool, t, ("FILLING", {}), ("HELD", {"reason": "ARM_FAULT"}),
        ("FILLING_PAUSE", {"reason": "ARM_FAULT", "robot_id": ""}))
    assert blocking_trips(conn) == [
        BlockingTrip(t, _order_of(conn, t), "FILLING_PAUSE", None, "ARM_FAULT", True)]


def test_reassign_wait_needs_zero_placed(pool, conn, seeded):
    # 로봇 없는 FILLING_PAUSE라도 담은 수가 있으면 재배정 대기가 아니다(뷰 v_reassign_wait의 수량 조건)
    t = trip_of(seeded, conn, {"mentos": 1})
    _to(pool, t, ("FILLING", {}), ("HELD", {"reason": "ARM_FAULT"}),
        ("FILLING_PAUSE", {"reason": "ARM_FAULT", "robot_id": ""}))
    conn.execute("update trip_item set qty_placed = 1 where trip_id = %s", (t,))
    assert blocking_trips(conn) == [
        BlockingTrip(t, _order_of(conn, t), "FILLING_PAUSE", None, "ARM_FAULT", False)]


def test_hard_blocking_drops_reassign_wait(pool, conn, seeded):
    a = trip_of(seeded, conn, {"mentos": 1})
    w = trip_of(seeded, conn, {"mentos": 1})
    _to(pool, a, ("ASSIGNED", {}))
    _to(pool, w, ("FILLING", {}), ("HELD", {"reason": "ARM_FAULT"}),
        ("FILLING_PAUSE", {"reason": "ARM_FAULT", "robot_id": ""}))
    trips = blocking_trips(conn)
    assert [b.trip_id for b in trips] == [a, w]
    assert [b.trip_id for b in hard_blocking(trips)] == [a]


def test_finished_trips_are_not_listed(pool, conn, seeded):
    s = trip_of(seeded, conn, {"mentos": 1})
    c = trip_of(seeded, conn, {"mentos": 1})
    _to(pool, s, ("ASSIGNED", {}), ("FILLING", {}), ("SHIPPED", {"placed": {"mentos": 1}}))
    _to(pool, c, ("CANCELLED", {"reason": "USER_CANCEL"}))
    assert blocking_trips(conn) == []


def test_remaining_received_trip_of_started_split_order_is_not_listed(pool, conn, seeded):
    # v_in_flight는 이 건을 세지만, 정지 중에는 묶이지 않으므로 기다림을 막지 않는다(G-2)
    order_id, t1 = insert_trip(conn, seeded["account_id"], {"mentos": 1})
    t2 = f"{order_id}-2"
    conn.execute("insert into trip (trip_id, order_id, seq, status) values (%s, %s, 2, 'RECEIVED')",
                 (t2, order_id))
    _to(pool, t1, ("ASSIGNED", {}))
    assert [b.trip_id for b in blocking_trips(conn)] == [t1]
    assert {r[0] for r in conn.execute("select trip_id from v_in_flight")} == {t1, t2}
