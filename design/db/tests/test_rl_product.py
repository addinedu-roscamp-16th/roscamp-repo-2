"""RL 상품 구분(product.handling)과 RL 운반 건 뷰 (주문 DB v1.5)."""
from pathlib import Path

import psycopg
import pytest
from helpers import make_account, make_order, make_product, set_trip_status


def _rl(conn):
    return conn.execute("select product_id from product where kind = 'box_blue'").fetchone()[0]


def _held(conn):
    return {r[0] for r in conn.execute("select trip_id from v_rl_trip_held")}


def _wait(conn):
    return {r[0]: r[2] for r in conn.execute("select order_id, account_id, general_placed from v_order_rl_wait")}


def _split_order(conn):
    """일반 -1, RL -2 두 건짜리 주문."""
    acc = make_account(conn)
    cider = make_product(conn, "cider", 5)
    order_id, (g, r) = make_order(conn, acc, [{cider: 1}, {_rl(conn): 1}])
    return order_id, g, r


def test_handling_default_and_check(conn):
    pid = make_product(conn, "cider")
    assert conn.execute("select handling from product where product_id = %s", (pid,)).fetchone()[0] == "PICK"
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("insert into product (kind, name, handling) values ('x', 'x', 'X')")
    assert conn.execute(
        "select handling, stock_qty, name from product where kind = 'box_blue'").fetchone() == ("STAND_LOAD", 0, "고래밥")


RENAME_SQL = Path(__file__).resolve().parents[1] / "migrate" / "2026-12-25-rl-product-name.sql"


def test_rename_migration(conn):
    """옛 DB('파란 상자')는 '고래밥'으로, 두 번 돌려도 같고, 사람이 고친 이름은 그대로 (사용자 12-25)."""
    sql = RENAME_SQL.read_text(encoding="utf-8")
    name = lambda: conn.execute("select name from product where kind = 'box_blue'").fetchone()[0]  # noqa: E731
    conn.execute("update product set name = '파란 상자' where kind = 'box_blue'")
    conn.execute(sql)
    assert name() == "고래밥"
    conn.execute(sql)
    assert name() == "고래밥"
    conn.execute("update product set name = '고래밥 (큰 상자)' where kind = 'box_blue'")
    conn.execute(sql)
    assert name() == "고래밥 (큰 상자)"

def test_rl_trip_view(conn):
    _order, g, r = _split_order(conn)
    assert {x[0] for x in conn.execute("select trip_id from v_rl_trip")} == {r}


def test_rl_trip_held(conn):
    _order, g, r = _split_order(conn)
    set_trip_status(conn, g, "TRANSPORTING")
    assert _held(conn) == {r}
    for done in ("SHIPPED", "PARTIAL", "CANCELLED"):
        set_trip_status(conn, g, done)
        assert _held(conn) == set(), done


def test_rl_only_order_never_held(conn):
    acc = make_account(conn)
    make_order(conn, acc, [{_rl(conn): 1}])
    assert _held(conn) == set()


def test_order_rl_wait(conn):
    order_id, g, r = _split_order(conn)
    acc = conn.execute("select account_id from orders where order_id = %s", (order_id,)).fetchone()[0]
    conn.execute("update orders set status = 'ASSIGNED' where order_id = %s", (order_id,))
    set_trip_status(conn, g, "TRANSPORTING")
    assert _wait(conn) == {}
    set_trip_status(conn, g, "SHIPPED", placed={x: 1 for (x,) in conn.execute(
        "select product_id from trip_item where trip_id = %s", (g,)).fetchall()})
    row = conn.execute("select order_id, account_id, general_placed from v_order_rl_wait").fetchall()
    assert row == [(order_id, acc, True)]
    # 일반 전량 취소(placed 0)면 general_placed 거짓
    set_trip_status(conn, g, "CANCELLED")
    conn.execute("update trip_item set qty_placed = 0 where trip_id = %s", (g,))
    assert conn.execute("select general_placed from v_order_rl_wait").fetchall() == [(False,)]
    # RL 끝나면 없음
    set_trip_status(conn, r, "SHIPPED")
    assert _wait(conn) == {}
    # 주문 접수됨이면 없음
    set_trip_status(conn, r, "RECEIVED")
    conn.execute("update orders set status = 'RECEIVED' where order_id = %s", (order_id,))
    assert _wait(conn) == {}
