# ---- fleet 시작 Hello: epoch 발급과 재시작 처리 (F-06 · F-14 ①, 한 트랜잭션, ROS 의존 없음) ----
# 재시작 처리: 배정됨(ASSIGNED)은 접수됨으로 되돌리고, 로봇 없는 일시 중지(재배정 대기)는 그대로 두며,
# 나머지 진행 중 건은 보류(HELD)한다. 이미 보류였던 옛 세대 건은 화면에 trip_changed로 알린다(revived 바뀜).
import logging

import psycopg
from psycopg_pool import ConnectionPool

from service_bridge.core.order_sync import recompute_order_summary
from service_bridge.core.retry import run_tx_guarded
from service_bridge.core.transitions import ACTIVE
from service_bridge.core.types import HelloIn, HelloOut

log = logging.getLogger(__name__)

NODE = "fleet"  # 이번 단계에서 Hello를 받는 유일한 node 값


# ---- 서버 콜백이 부르는 입구 ----
def apply_hello(pool: ConnectionPool, hello: HelloIn, deadline: float) -> HelloOut:
    """Hello를 반영하고 커밋한 뒤 응답 값을 돌려준다. DB 오류는 accepted=false, DB_ERROR."""
    if hello.node != NODE:
        return HelloOut(False, reason="UNKNOWN_NODE")
    if not hello.boot_id:
        return HelloOut(False, reason="INVALID_REQUEST")

    def on_error(e: Exception) -> HelloOut:
        log.error("Hello 반영 실패 (DB 오류): %s %s: %s", hello.node, hello.boot_id, e)
        return HelloOut(False, reason="DB_ERROR")

    kind: list[str] = []  # _apply가 채운다: 처음 · 새 시작 · 다시 보냄

    out = run_tx_guarded(pool, lambda conn: _apply(conn, hello, kind), deadline, on_error)
    # 커밋된 뒤에만 한 줄 남긴다 (R-10: 브리지 로그에서 fleet 연결이 보이게)
    if out.accepted and kind:
        log.info("Hello 받음: %s boot_id=%s -> %s, epoch %d", hello.node, hello.boot_id,
                 kind[-1], out.epoch)
    return out


# ---- epoch 정하기 ----
def _apply(conn: psycopg.Connection, hello: HelloIn, kind: list[str]) -> HelloOut:
    # 세션 줄을 가장 먼저 잠가 Hello끼리 줄을 세운다.
    # 줄이 없으면 epoch 1로 만들고, 동시에 만든 쪽이 있으면 그 줄을 잠근다
    row = _lock_session(conn, hello.node)
    if row is None:
        inserted = conn.execute(
            "INSERT INTO bridge_session (node, epoch, boot_id) VALUES (%s, 1, %s) "
            "ON CONFLICT (node) DO NOTHING RETURNING epoch", (hello.node, hello.boot_id)
        ).fetchone()
        if inserted is not None:
            _hold_active(conn, inserted[0])
            kind.append("첫 세션")
            return HelloOut(True, inserted[0])
        row = _lock_session(conn, hello.node)
    epoch, boot_id = row

    # 같은 boot_id: 응답을 못 받아 다시 보낸 Hello(재연결). epoch를 올리면 그 뒤 보고가
    # 옛 epoch로 버려지므로 그대로 돌려준다 (F-06, TODO(Q-09))
    if boot_id == hello.boot_id:
        kind.append("같은 boot_id 다시 보냄")
        return HelloOut(True, epoch)

    # 다른 boot_id: fleet이 새로 켜짐. 새 epoch
    new_epoch = epoch + 1
    conn.execute(
        "UPDATE bridge_session SET epoch = %s, boot_id = %s, hello_at = now() WHERE node = %s",
        (new_epoch, hello.boot_id, hello.node))
    # 죽은 fleet이 몰던 진행 중 건 처리 (F-06 · F-14 ①)
    _hold_active(conn, new_epoch)
    kind.append(f"새 세션 (이전 boot_id={boot_id}, epoch {epoch})")
    return HelloOut(True, new_epoch)


# ---- 잠금 ----
def _lock_session(conn: psycopg.Connection, node: str) -> tuple[int, str] | None:
    return conn.execute(
        "SELECT epoch, boot_id FROM bridge_session WHERE node = %s FOR UPDATE", (node,)
    ).fetchone()


def _lock_orders(conn: psycopg.Connection, order_ids: list[str]) -> dict[str, str]:
    # order_id 순으로 잠가 다른 트랜잭션과 순서를 맞춘다. 잠근 주문 -> 그때 상태
    return dict(conn.execute(
        "SELECT order_id, status FROM orders WHERE order_id = ANY(%s) ORDER BY order_id "
        "FOR UPDATE", (order_ids,)).fetchall())


# ---- 재시작 처리 (상태별) ----
# 재배정 대기: 로봇 없는 일시 중지. fleet이 새로 켜져도 주인이 없으니 건드리지 않는다
_PARKED = "(status = 'FILLING_PAUSE' AND robot_id IS NULL)"


def _hold_active(conn: psycopg.Connection, epoch: int) -> None:
    """재시작 처리: 진행 중(ACTIVE) 운반 건을 상태별로 바꾸고 번호는 모두 (epoch, 0).

    - ASSIGNED: RECEIVED로 되돌리고 robot_id를 비운다 (이력 사유 FLEET_RESTART, actor SYSTEM).
    - 로봇 없는 FILLING_PAUSE(재배정 대기): 잠그지도 바꾸지도 않는다.
    - 나머지(FILLING · 로봇 있는 FILLING_PAUSE · TRANSPORTING): HELD.
    죽은 fleet의 옛 epoch 보고는 reports.py의 세대 막기(STALE_EPOCH)가 먼저 막는다.
    번호를 (새 epoch, 0)으로 두면 새 fleet의 첫 보고 (새 epoch, 1)부터 반영된다.
    잠금은 bridge_session → 주문(order_id 순) → trip(trip_id 순). 원장에 쓰지 않아 7001은 없다.
    """
    # 주문을 잠그는 사이 다른 트랜잭션이 새로 ACTIVE로 만든 건이 있을 수 있다.
    # 그 건의 주문 잠금을 빠뜨리지 않으려고, 새 주문이 안 나올 때까지 후보를 다시 읽는다.
    # 잠근 주문의 건은 남이 못 바꾸므로(보고도 orders를 먼저 잠금) 그 뒤 대상은 늘지 않는다
    active = sorted(ACTIVE)
    orders: dict[str, str] = {}  # 잠근 주문 -> 잠글 때의 상태
    while True:
        new_ids = [oid for (oid,) in conn.execute(
            f"SELECT DISTINCT order_id FROM trip WHERE status = ANY(%s) AND NOT {_PARKED} "
            "ORDER BY order_id", (active,)).fetchall() if oid not in orders]
        if not new_ids:
            break
        orders.update(_lock_orders(conn, new_ids))
    # 잠근 주문 안의 대상 건만 trip_id 순으로 잠근다
    trips = conn.execute(
        f"SELECT trip_id, order_id, status, robot_id FROM trip "
        f"WHERE status = ANY(%s) AND NOT {_PARKED} AND order_id = ANY(%s) "
        "ORDER BY trip_id FOR UPDATE", (active, list(orders))).fetchall()
    held = reverted = 0
    for trip_id, order_id, status, robot_id in trips:
        if status == "ASSIGNED":
            to_status = "RECEIVED"
            conn.execute(
                "UPDATE trip SET status = 'RECEIVED', robot_id = NULL, report_epoch = %s, "
                "report_n = 0 WHERE trip_id = %s", (epoch, trip_id))
            reverted += 1
        else:
            to_status = "HELD"
            conn.execute(
                "UPDATE trip SET status = 'HELD', report_epoch = %s, report_n = 0 "
                "WHERE trip_id = %s", (epoch, trip_id))
            held += 1
        conn.execute(
            "INSERT INTO status_history (order_id, trip_id, from_status, to_status, reason, "
            "robot_id, actor) VALUES (%s, %s, %s, %s, 'FLEET_RESTART', %s, 'SYSTEM')",
            (order_id, trip_id, status, to_status, robot_id))
    # 주문 요약은 주문의 모든 건(재배정 대기 포함)을 보고 다시 계산한다
    for order_id, order_cur in orders.items():
        recompute_order_summary(conn, order_id, order_cur)
    _announce_old_holds(conn, epoch)
    # 재배정 대기 수는 로그용이라 잠그지 않고 센다
    parked = conn.execute(
        "SELECT count(*) FROM trip WHERE status = 'FILLING_PAUSE' AND robot_id IS NULL"
    ).fetchone()[0]
    if held:
        log.warning("fleet 재시작: 진행 중 운반 건 %d개를 보류 (epoch %d)", held, epoch)
    if reverted:
        log.warning("fleet 재시작: 배정됨 운반 건 %d개를 접수됨으로 되돌림 (epoch %d)",
                    reverted, epoch)
    if parked:
        log.warning("fleet 재시작: 재배정 대기 운반 건 (전체) %d개는 그대로 (epoch %d)", parked, epoch)


def _announce_old_holds(conn: psycopg.Connection, epoch: int) -> None:
    """옛 세대(report_epoch < epoch) 보류 건마다 trip_changed 사건을 하나 남긴다 (C-01 ④).

    까닭: 이미 보류였던 건은 이 Hello가 줄을 바꾸지 않아 trip 트리거가 돌지 않는데,
    사건 data의 revived는 세대가 오르며 바뀐다. 열린 관리자 화면이 새 버튼을 알도록 직접 남긴다.
    이 Hello가 방금 보류한 건은 번호가 (epoch, 0)이라 여기서 빠지고 트리거가 사건을 낸다.
    보고는 세션 줄 공유 잠금으로 이 트랜잭션이 끝나길 기다리므로 그 사이 건이 바뀌지 않는다(① 세대 막기).
    """
    conn.execute(
        "INSERT INTO ws_event (type, data) SELECT 'trip_changed', trip_event_data(trip_id) "
        "FROM trip WHERE status = 'HELD' AND report_epoch < %s ORDER BY trip_id", (epoch,))
