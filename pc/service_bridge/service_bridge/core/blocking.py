# ---- 남은 운반 건과 막힌 이유 (6회차 C-15, 마감 설계 9-1, ROS 의존 없음) ----
# 모드 전환의 "진행 주문 n건 대기"와 마감의 기다리는 중 · 409 CLOSE_BLOCKED IN_FLIGHT{trip_ids}(G-9)가
# 같이 쓰는 계산이다. 목록은 DB 뷰 v_close_blocking(ASSIGNED · FILLING · FILLING_PAUSE · TRANSPORTING · HELD)
# 하나에서 읽는다. 시작된 나뉜 주문의 남은 접수 건은 정지 중 묶이지 않으므로 넣지 않는다(C-2 (가)).
from dataclasses import dataclass

import psycopg


@dataclass(frozen=True)
class BlockingTrip:
    trip_id: str
    order_id: str
    status: str               # ASSIGNED · FILLING · FILLING_PAUSE · TRANSPORTING · HELD
    robot_id: str | None      # 맡은 Pode. 재배정 대기면 None
    # HELD · FILLING_PAUSE일 때 마지막 이력 사유(화면 hold_reason · pause_reason과 같은 식).
    # 그 밖의 상태이거나 사유가 없으면 None
    reason: str | None
    reassign_wait: bool       # 재배정 대기 = 로봇 없는 FILLING_PAUSE


# 사유 식은 DB 함수 trip_event_data(order_db_extra.sql)의 hold_reason · pause_reason과 같다.
# trip을 다시 JOIN하는 까닭: 정렬에 쓰는 created_at을 뷰에 넣으면 v_in_flight와 칼럼이 달라지기 때문(칼럼을 같게 둠)
_SQL = """SELECT b.trip_id, b.order_id, b.status, b.robot_id,
  CASE WHEN b.status IN ('HELD', 'FILLING_PAUSE') THEN
    (SELECT h.reason FROM status_history h WHERE h.trip_id = b.trip_id
     ORDER BY h.history_id DESC LIMIT 1) END,
  EXISTS (SELECT 1 FROM v_reassign_wait w WHERE w.trip_id = b.trip_id)
FROM v_close_blocking b JOIN trip t ON t.trip_id = b.trip_id
ORDER BY t.created_at, b.trip_id"""


def blocking_trips(conn: psycopg.Connection) -> list[BlockingTrip]:
    """마감 · 모드 전환을 막는 운반 건을 접수 순서(created_at, trip_id)로 돌려준다. 트랜잭션은 부르는 쪽 몫.

    재배정 대기는 빼지 않고 reassign_wait로 가려 준다. 마감 · 모드 전환은 hard_blocking으로 이것을 뺀다.
    """
    rows = conn.execute(_SQL).fetchall()
    return [BlockingTrip(tid, oid, st, robot, reason, wait)
            for tid, oid, st, robot, reason, wait in rows]


def hard_blocking(trips: list[BlockingTrip]) -> list[BlockingTrip]:
    """마감 · 모드 전환이 함께 기다리는 건: 재배정 대기를 뺀 나머지. 재배정 대기는 둘 다 막지 않는다(7회차 설계 8장 ③)."""
    return [b for b in trips if not b.reassign_wait]
