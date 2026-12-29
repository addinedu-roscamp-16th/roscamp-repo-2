# ---- WS 첫 메시지(snapshot) 내용 만들기 (설계 7.2 · 7.3, ROS 의존 없음) ----
import psycopg

from service_bridge.core.customer import RlWait, rl_pickup, status_text
from service_bridge.core.estop import UNKNOWN, EStopView
from service_bridge.core.run_mode import RunModeView
from service_bridge.core.stock import available

# 끝난 주문 상태. 이 상태 주문은 finished_at이 24시간 안일 때만 넣는다
TERMINAL = ("SHIPPED", "PARTIAL", "CANCELLED")
# ---- 보여 줄 주문 조건 (DB now() 기준) ----
_VISIBLE = ("(o.status <> ALL(%(term)s) "
            "OR o.finished_at >= now() - interval '24 hours')")

# ---- trip_changed 사건 data와 같은 모양: DB 함수 하나를 트리거와 함께 씀 (design/db/order_db_extra.sql trip_event_data) ----
TRIP_JSON_SQL = "trip_event_data(t.trip_id)"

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
    """{"items": [{product_id, kind, name, stock_qty, available_qty, handling}]} (N-05). 스냅샷 · WS stock이 같이 쓴다.

    stock_qty는 DB 재고, available_qty는 끝나지 않은 운반 건이 잡은 수를 뺀 가용(C-03 설계 4-3).
    화면 표시용이라 상품 줄을 잠그지 않는다.
    """
    rows = conn.execute(
        "SELECT product_id, kind, name, stock_qty, handling FROM product ORDER BY product_id").fetchall()
    avail = available(conn)
    return {"items": [{"product_id": p, "kind": k, "name": n, "stock_qty": q,
                       "available_qty": avail.get(p, q), "handling": hd} for p, k, n, q, hd in rows]}


def limits(conn: psycopg.Connection) -> dict:
    """화면이 쓰는 운영 설정 (N-08). 값은 app_setting이 원본."""
    value, = conn.execute(
        "SELECT value FROM app_setting WHERE key = 'max_order_items'").fetchone()
    return {"max_order_items": value}


def _orders(conn: psycopg.Connection, where: str, params: dict) -> list[tuple]:
    """(order_id, status, created_at ISO 글, items, rl_wait) 줄. created_at은 WS JSON에 그대로 싣게 글로 바꾼다.

    rl_wait: RL 상품 준비 중이면 (account_id, 일반 출고 있음), 아니면 None (v_order_rl_wait)."""
    rows = conn.execute(
        f"SELECT o.order_id, o.status, o.created_at, {_ITEMS_SQL}, w.order_id, w.account_id, "
        f"w.general_placed FROM orders o LEFT JOIN v_order_rl_wait w ON w.order_id = o.order_id "
        f"WHERE {where} ORDER BY o.created_at, o.order_id", params).fetchall()
    out: list[tuple] = []
    for oid, st, created, items, wid, wacc, wplaced in rows:
        rl: RlWait | None = (wacc, wplaced) if wid is not None else None
        out.append((oid, st, created.isoformat(), items, rl))
    return out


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
    orders = []
    for oid, st, created, items, rl in rows:
        o = {"order_id": oid, "status_text": status_text(st, rl is not None),
             "created_at": created, "items": items}
        if rl is not None:
            o["rl_pickup"] = rl_pickup(rl)
        orders.append(o)
    return {
        "orders": orders,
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
def work_state(mode: str, central: str, run_mode: RunModeView, close: dict | None = None,
               switch: dict | None = None, estop: EStopView = UNKNOWN) -> dict:
    """run_mode: 브리지가 DB에서 읽은 값과 central 반영 여부 (로드맵 #9).
    close: 가장 최근 마감(close_view.read_close_view), 없으면 None (7회차 C-13).
    switch: 진행 중인 운영 모드 전환(ModeSwitcher.view), 없으면 None (7회차 C-15, 명세 3.1).
    estop: 마지막으로 받은 비상정지 값(모르면 UNKNOWN, 7회차 ES-04)."""
    return {"system_mode": mode, "central": central,
            "run_mode": run_mode.run_mode, "run_mode_applied": run_mode.applied, "close": close,
            "switch": switch, "estop": estop.body()}


def admin_snapshot(conn: psycopg.Connection, mode: str, robots: list[dict], central: str,
                   run_mode: RunModeView, close: dict | None = None,
                   close_counts: list[dict] | None = None, switch: dict | None = None,
                   estop: EStopView = UNKNOWN, estop_url: str = "") -> dict:
    """central: 브리지가 본 central 상태 CONNECTING · SYNCING · RUNNING · LOST (재시작 설계 6.4).

    close · close_counts: 마감 단계와 진행 중 마감의 실사 저장 상태(close_view). 웹은 같은 연결로
    DB에서 읽어 넘긴다(재접속 · 브리지 재시작 뒤 복원, 7회차 C-13).
    switch: 운영 모드 전환 상태(메모리, 7회차 C-15). 브리지가 다시 켜지면 없음(P4)."""
    params = {"term": list(TERMINAL)}
    orders = _orders(conn, _VISIBLE, params)
    trips = conn.execute(
        f"SELECT {TRIP_JSON_SQL} FROM trip t JOIN orders o ON o.order_id = t.order_id "
        f"WHERE {_VISIBLE} ORDER BY o.created_at, o.order_id, t.seq", params).fetchall()
    return {
        "orders": [{"order_id": oid, "status": st, "created_at": created, "items": items}
                   for oid, st, created, items, _rl in orders],
        "trips": [r[0] for r in trips],
        "robots": robots,
        "work_state": work_state(mode, central, run_mode, close, switch, estop),
        "stock": stock(conn),
        "alerts": alerts(conn),
        "close_counts": close_counts or [],
        "estop_url": estop_url,
    }
