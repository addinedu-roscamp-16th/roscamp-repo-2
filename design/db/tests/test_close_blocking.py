"""v_close_blocking: 마감 · 모드 전환을 막는 운반 건 (마감 설계 C-2 (가) · 9-1, C-15)."""
from pathlib import Path

from helpers import make_account, make_order, make_product, set_trip_status


def _blocking(conn):
    return {r[0] for r in conn.execute("select trip_id from v_close_blocking")}


def _setup(conn):
    acc = make_account(conn)
    pid = make_product(conn, "cider")
    return acc, pid


def test_started_statuses_block(conn):
    acc, pid = _setup(conn)
    want = set()
    for status in ["RECEIVED", "ASSIGNED", "FILLING", "FILLING_PAUSE", "TRANSPORTING", "HELD"]:
        _, (tid,) = make_order(conn, acc, [{pid: 1}])
        set_trip_status(conn, tid, status)
        if status != "RECEIVED":
            want.add(tid)
    assert _blocking(conn) == want


def test_finished_do_not_block(conn):
    acc, pid = _setup(conn)
    for status in ["SHIPPED", "PARTIAL", "CANCELLED"]:
        _, (tid,) = make_order(conn, acc, [{pid: 1}])
        set_trip_status(conn, tid, status)
    assert _blocking(conn) == set()


def test_remaining_trip_of_started_split_order_does_not_block(conn):
    # v_in_flight와 다른 곳: 시작된 나뉜 주문의 남은 접수 건은 정지 중 묶이지 않으므로 막지 않는다
    acc, pid = _setup(conn)
    _, (t1, t2) = make_order(conn, acc, [{pid: 4}, {pid: 1}])
    set_trip_status(conn, t1, "SHIPPED")
    assert _blocking(conn) == set()
    assert {r[0] for r in conn.execute("select trip_id from v_in_flight")} == {t2}


def test_reassign_wait_blocks_with_empty_robot(conn):
    # 재배정 대기(로봇 없는 FILLING_PAUSE)도 뷰에는 남긴다. 빼는 것은 부르는 쪽이 정한다(U-12)
    acc, pid = _setup(conn)
    _, (tid,) = make_order(conn, acc, [{pid: 1}])
    set_trip_status(conn, tid, "FILLING_PAUSE")
    assert conn.execute("select trip_id, status, robot_id from v_close_blocking").fetchall() == [
        (tid, "FILLING_PAUSE", None)]


def test_columns_match_v_in_flight(conn):
    cols = "select column_name from information_schema.columns where table_name = %s order by ordinal_position"
    assert [r[0] for r in conn.execute(cols, ("v_close_blocking",))] == \
        [r[0] for r in conn.execute(cols, ("v_in_flight",))]


def test_v_reassign_wait_rule(conn):
    # 재배정 대기 = 로봇 없는 FILLING_PAUSE + 담은 수 0. 다른 세 줄은 뷰에 나오지 않는다
    acc, pid = _setup(conn)
    rows = {}
    for name, status, robot, placed in [("with_robot", "FILLING_PAUSE", True, 0), ("empty_zero", "FILLING_PAUSE", False, 0),
                                        ("empty_one", "FILLING_PAUSE", False, 1), ("other", "FILLING", False, 0)]:
        _, (tid,) = make_order(conn, acc, [{pid: 2}])
        set_trip_status(conn, tid, status, placed={pid: placed} if placed else None)
        if robot:
            conn.execute("update trip set robot_id = 'Pode-1' where trip_id = %s", (tid,))
        rows[name] = tid
    assert {r[0] for r in conn.execute("select trip_id from v_reassign_wait")} == {rows["empty_zero"]}


# 이미 있는 DB에 뷰를 더하는 마이그레이션 (C-15). 뷰가 없던 DB에서 만들고, 두 번 돌려도 된다
MIGRATE = Path(__file__).resolve().parents[1] / "migrate" / "2026-12-10-c15-close-blocking.sql"


def test_migration_creates_view_and_can_run_twice(conn):
    acc, pid = _setup(conn)
    _, (tid,) = make_order(conn, acc, [{pid: 1}])
    set_trip_status(conn, tid, "HELD")
    conn.execute("drop view v_close_blocking")
    conn.execute(MIGRATE.read_text(encoding="utf-8"))
    conn.execute(MIGRATE.read_text(encoding="utf-8"))
    assert _blocking(conn) == {tid}
