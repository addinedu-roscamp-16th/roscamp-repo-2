# ---- WS 첫 메시지(snapshot) 내용 만들기 (설계 7.2 · 7.3, ROS 의존 없음) ----
import psycopg

from service_bridge.core.customer import status_text
from service_bridge.core.run_mode import RunModeView

# 끝난 주문 상태. 이 상태 주문은 finished_at이 24시간 안일 때만 넣는다
TERMINAL = ("SHIPPED", "PARTIAL", "CANCELLED")
# ---- 보여 줄 주문 조건 (DB now() 기준) ----
_VISIBLE = ("(o.status <> ALL(%(term)s) "
            "OR o.finished_at >= now() - interval '24 hours')")

# ---- trip_changed 사건 data와 같은 모양 (design/db/order_db_extra.sql fn_notify_change와 같은 식) ----
TRIP_JSON_SQL = """jsonb_build_object('trip_id', t.trip_id, 'order_id', t.order_id,
  'status', t.status, 'robot_id', t.robot_id,
  'items', COALESCE((SELECT jsonb_agg(jsonb_build_object(
      'product_id', ti.product_id, 'qty_ordered', ti.qty_ordered,
      'qty_placed', ti.qty_placed, 'qty_missing', ti.qty_missing) ORDER BY ti.product_id)
    FROM trip_item ti WHERE ti.trip_id = t.trip_id), '[]'::jsonb),
  'hold_reason', CASE WHEN t.status = 'HELD' THEN
    (SELECT h.reason FROM status_history h WHERE h.trip_id = t.trip_id ORDER BY h.history_id DESC LIMIT 1) END)"""

# ---- alert_raised 사건 data와 같은 모양 (fn_notify_change의 alert 가지와 같은 식, 시각 글 모양을 맞춤) ----
ALERT_JSON_SQL = """jsonb_build_object('alert_id', a.alert_id, 'level', a.level, 'code', a.code,
  'message', a.message, 'order_id', a.order_id, 'trip_id', a.trip_id, 'robot_id', a.robot_id,
  'product_id', a.product_id, 'detail', a.detail, 'created_at', a.created_at)"""
# 관리자 스냅샷에 싣는 열린 알림 수 한도 (최근 순)
ALERT_LIMIT = 100


# ---- 주문 품목 [{product_id, qty}] (order_item의 주문 수량, 상품 번호 순, N-06) ----
_ITEMS_SQL = """COALESCE((SELECT jsonb_agg(jsonb_build_object(
      'product_id', oi.product_id, 'qty', oi.qty_ordered) ORDER BY oi.product_id)
    FROM order_item oi WHERE oi.order_id = o.order_id), '[]'::jsonb)"""


def stock(conn: psycopg.Connection) -> dict:
    """{"items": [{product_id, kind, name, stock_qty}]} (N-05). 스냅샷 · WS stock이 같이 쓴다."""
    rows = conn.execute(
        "SELECT product_id, kind, name, stock_qty FROM product ORDER BY product_id").fetchall()
    return {"items": [{"product_id": p, "kind": k, "name": n, "stock_qty": q}
                      for p, k, n, q in rows]}


def limits(conn: psycopg.Connection) -> dict:
    """화면이 쓰는 운영 설정 (N-08). 값은 app_setting이 원본."""
    value, = conn.execute(
        "SELECT value FROM app_setting WHERE key = 'max_order_items'").fetchone()
    return {"max_order_items": value}


def _orders(conn: psycopg.Connection, where: str, params: dict) -> list[tuple]:
    """(order_id, status, created_at ISO 글, items) 줄. created_at은 WS JSON에 그대로 싣게 글로 바꾼다."""
    rows = conn.execute(
        f"SELECT o.order_id, o.status, o.created_at, {_ITEMS_SQL} FROM orders o "
        f"WHERE {where} ORDER BY o.created_at, o.order_id", params).fetchall()
    return [(oid, st, created.isoformat(), items) for oid, st, created, items in rows]


# ---- 고객 위쪽 안내 (시험 모드가 먼저, 정지 중이면 운영 준비 안내) ----
MAINTENANCE_NOTICE = {"kind": "MAINTENANCE", "message": "점검 중"}
SERVICE_PAUSED_NOTICE = {"kind": "SERVICE_PAUSED", "message": "운영 준비 중입니다."}


def customer_notice(mode: str, run_mode: str) -> dict | None:
    """mode: NORMAL · TEST, run_mode: RUN · PAUSE. 안내가 없으면 None."""
    if mode == "TEST":
        return dict(MAINTENANCE_NOTICE)
    if run_mode != "RUN":
        return dict(SERVICE_PAUSED_NOTICE)
    return None


def customer_snapshot(conn: psycopg.Connection, account_id: int, mode: str,
                      run_mode: str) -> dict:
    rows = _orders(conn, f"o.account_id = %(a)s AND {_VISIBLE}",
                   {"a": account_id, "term": list(TERMINAL)})
    return {
        "orders": [{"order_id": oid, "status_text": status_text(st), "created_at": created,
                    "items": items} for oid, st, created, items in rows],
        "stock": stock(conn),
        "limits": limits(conn),
        "notice": customer_notice(mode, run_mode),
    }


def alerts(conn: psycopg.Connection) -> list[dict]:
    """열린 알림, 최근 것부터 ALERT_LIMIT개. 모양은 alert_raised 사건 data와 같다 (설계 4.10)."""
    rows = conn.execute(
        f"SELECT {ALERT_JSON_SQL} FROM alert a WHERE a.status = 'OPEN' "
        f"ORDER BY a.created_at DESC, a.alert_id DESC LIMIT %s", (ALERT_LIMIT,)).fetchall()
    return [r[0] for r in rows]


# ---- 관리자 작업 상태: 스냅샷 안과 WS work_state가 같은 모양 ----
def work_state(mode: str, central: str, run_mode: RunModeView) -> dict:
    """run_mode: 브리지가 DB에서 읽은 값과 central 반영 여부 (로드맵 #9)."""
    return {"system_mode": mode, "central": central,
            "run_mode": run_mode.run_mode, "run_mode_applied": run_mode.applied}


def admin_snapshot(conn: psycopg.Connection, mode: str, robots: list[dict], central: str,
                   run_mode: RunModeView) -> dict:
    """central: 브리지가 본 central 상태 CONNECTING · SYNCING · RUNNING · LOST (재시작 설계 6.4)."""
    params = {"term": list(TERMINAL)}
    orders = _orders(conn, _VISIBLE, params)
    trips = conn.execute(
        f"SELECT {TRIP_JSON_SQL} FROM trip t JOIN orders o ON o.order_id = t.order_id "
        f"WHERE {_VISIBLE} ORDER BY o.created_at, o.order_id, t.seq", params).fetchall()
    return {
        "orders": [{"order_id": oid, "status": st, "created_at": created, "items": items}
                   for oid, st, created, items in orders],
        "trips": [r[0] for r in trips],
        "robots": robots,
        "work_state": work_state(mode, central, run_mode),
        "stock": stock(conn),
        "alerts": alerts(conn),
    }
