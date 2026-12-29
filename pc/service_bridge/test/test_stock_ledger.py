"""재고 원장 읽기 read_ledger (AW-07 5-1) 시험: 실제 PostgreSQL 시험 DB."""
import pytest
from service_bridge.core.close import confirm_close
from service_bridge.core.stock_ledger import BIGINT_MAX, read_ledger
from test_close import _counting, _key, _save_all
from test_reports import E, trip_of
from test_stock import APPLIED, lower_stock, ship

ITEM_KEYS = {"ledger_id", "created_at", "entry_type", "change_qty", "qty_after", "reason",
             "note", "actor", "trip_id", "close_id"}


@pytest.fixture(autouse=True)
def session(conn):
    """출고 시험용: 보고는 지금 세대와 같은 번호만 반영한다."""
    conn.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', %s, 'b-test')",
                 (E,))


def _inbound(conn, pid, account_id=None, n=1):
    for _ in range(n):
        conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason, "
                     "account_id) VALUES (%s, 'INBOUND', 1, 'REGULAR', %s)", (pid, account_id))


def test_unknown_product_is_none(conn, seeded):
    assert read_ledger(conn, 99999, None, 50) is None


def test_no_rows_is_empty(conn, seeded):
    pid = conn.execute("INSERT INTO product (kind, name, updated_at) "
                       "VALUES ('empty_x', '빈 상품', now()) RETURNING product_id").fetchone()[0]
    assert read_ledger(conn, pid, None, 50) == {"product_id": pid, "items": [], "next_before": None}


def test_newest_first_and_paging(conn, seeded):
    pid = seeded["products"]["mentos"]
    _inbound(conn, pid, seeded["accounts"]["admin"], 4)
    first = read_ledger(conn, pid, None, 2)
    ids = [i["ledger_id"] for i in first["items"]]
    assert len(ids) == 2 and ids == sorted(ids, reverse=True)
    assert set(first["items"][0]) == ITEM_KEYS
    assert isinstance(first["items"][0]["created_at"], str)
    assert first["next_before"] == ids[-1]
    second = read_ledger(conn, pid, first["next_before"], 2)
    assert len(second["items"]) == 2 and second["next_before"] == second["items"][-1]["ledger_id"]
    assert second["items"][0]["ledger_id"] < ids[-1]
    last = read_ledger(conn, pid, second["next_before"], 2)
    assert len(last["items"]) == 1 and last["next_before"] is None
    smallest = last["items"][0]["ledger_id"]
    assert read_ledger(conn, pid, smallest, 2)["items"] == []
    assert read_ledger(conn, pid, smallest, 2)["next_before"] is None
    assert read_ledger(conn, pid, BIGINT_MAX + 1, 2) == first


def test_close_adjust_takes_reason_note_close_from_count(conn, seeded):
    admin = seeded["accounts"]["admin"]
    pid = seeded["products"]["mentos"]
    close_id = _counting(conn, admin)
    _save_all(conn, admin, close_id, seeded, mentos=(18, "OTHER", "상자 아래"))
    confirm_close(conn, close_id, admin, _key(), {})
    row = read_ledger(conn, pid, None, 50)["items"][0]
    assert row["entry_type"] == "CLOSE_ADJUST"
    assert (row["reason"], row["note"], row["close_id"], row["change_qty"]) == \
        ("OTHER", "상자 아래", close_id, -2)
    assert row["actor"] == "admin"


def test_ship_row_has_trip_and_no_actor(pool, conn, seeded):
    pid = seeded["products"]["mentos"]
    lower_stock(conn, pid, 1)
    t = trip_of(seeded, conn, {"mentos": 2})
    assert ship(pool, t, "SHIPPED", {"mentos": 2}) == APPLIED
    row = read_ledger(conn, pid, None, 50)["items"][0]
    assert row["entry_type"] == "SHIP"
    assert (row["trip_id"], row["actor"], row["reason"], row["note"], row["change_qty"]) == \
        (t, None, None, "모자람 1", -1)


def test_actor_is_name_or_login(conn, seeded):
    pid = seeded["products"]["mentos"]
    admin = seeded["accounts"]["admin"]
    conn.execute("UPDATE account SET name = '김관리' WHERE account_id = %s", (admin,))
    _inbound(conn, pid, admin)
    assert read_ledger(conn, pid, None, 1)["items"][0]["actor"] == "김관리"
    conn.execute("UPDATE account SET name = NULL WHERE account_id = %s", (admin,))
    assert read_ledger(conn, pid, None, 1)["items"][0]["actor"] == "admin"  # login_id
