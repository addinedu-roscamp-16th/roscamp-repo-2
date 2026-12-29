# ---- 재고 원장 읽기 (AW-07 5-1, ROS 의존 없음) ----
import psycopg

LEDGER_LIMIT_DEFAULT = 50
LEDGER_LIMIT_MAX = 200
BIGINT_MAX = 9223372036854775807

# 마감 · 즉시 조정 줄의 사유 · 메모는 실사 줄(stock_count)에 있다. 잠금 없음(읽기만)
_LEDGER_SQL = """SELECT l.ledger_id, l.created_at, l.entry_type, l.change_qty, l.qty_after,
  CASE WHEN l.entry_type IN ('CLOSE_ADJUST', 'SPOT_ADJUST') THEN c.reason ELSE l.reason END,
  CASE WHEN l.entry_type IN ('CLOSE_ADJUST', 'SPOT_ADJUST') THEN c.note ELSE l.note END,
  COALESCE(a.name, a.login_id), l.trip_id, c.close_id
FROM stock_ledger l
LEFT JOIN stock_count c ON c.count_id = l.count_id
LEFT JOIN account a ON a.account_id = l.account_id
WHERE l.product_id = %(pid)s AND (%(before)s::bigint IS NULL OR l.ledger_id < %(before)s)
ORDER BY l.ledger_id DESC LIMIT %(n)s"""

_KEYS = ("ledger_id", "created_at", "entry_type", "change_qty", "qty_after", "reason", "note",
         "actor", "trip_id", "close_id")


def read_ledger(conn: psycopg.Connection, product_id: int, before: int | None,
                limit: int) -> dict | None:
    """상품 하나의 원장을 최신부터 limit줄. 상품이 없으면 None.

    before = 이 ledger_id보다 작은 줄만(없거나 BIGINT 위면 첫 쪽). next_before = 더 있을 때 마지막 줄 번호.
    """
    if conn.execute("SELECT 1 FROM product WHERE product_id = %s", (product_id,)).fetchone() is None:
        return None
    if before is not None and before > BIGINT_MAX:
        before = None
    rows = conn.execute(_LEDGER_SQL, {"pid": product_id, "before": before, "n": limit + 1}).fetchall()
    more = len(rows) > limit
    items = []
    for row in rows[:limit]:
        item = dict(zip(_KEYS, row, strict=True))
        item["created_at"] = item["created_at"].isoformat()
        items.append(item)
    return {"product_id": product_id, "items": items,
            "next_before": items[-1]["ledger_id"] if more else None}
