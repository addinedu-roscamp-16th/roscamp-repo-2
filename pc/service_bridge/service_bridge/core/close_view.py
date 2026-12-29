# ---- 재고 마감 화면용 읽기: work_state.close · 관리자 스냅샷 close_counts (7회차 C-13, 명세 3.1, ROS 의존 없음) ----
# 둘 다 DB에서 읽는다. 브리지가 다시 켜지거나 화면이 다시 붙어도 메모리 값 없이 같은 상태가 나온다.
# 화면 표시용이라 잠그지 않는다(마감 전이는 7001을 잡고, 여기 읽기는 커밋된 값만 본다).
import psycopg

from service_bridge.core.close import close_blockers, close_phase, count_view

_IN_PROGRESS = "IN_PROGRESS"


def _iso(t) -> str | None:
    return t.isoformat() if t is not None else None


def read_close_view(conn: psycopg.Connection) -> dict | None:
    """가장 최근 마감 한 줄의 work_state.close. 마감이 한 번도 없으면 None.

    끝난 마감(CONFIRMED · CANCELLED)은 다음 마감이 시작되기 전까지 그대로 보인다.
    in_flight: 막는 운반 건 번호(재배정 대기 제외, blocking.hard_blocking). 끝난 마감이면 [].
    blockers: CLOSE_BLOCKED 까닭 코드만. 실사 전(WAIT_HOLD · WAITING)은 실사 열기 검사,
    실사 중(COUNTING)은 확정 검사(알림 처리 사유는 아직 없는 것으로 봄). 끝난 마감이면 [].
    """
    row = conn.execute(
        "SELECT close_id, status, started_at, hold_acked_at, counting_started_at, finished_at "
        "FROM stock_close ORDER BY close_id DESC LIMIT 1").fetchone()
    if row is None:
        return None
    close_id, status, started_at, hold_acked_at, counting_started_at, finished_at = row
    phase = close_phase(status, hold_acked_at, counting_started_at)
    in_flight: list[str] = []
    blockers: list[str] = []
    if status == _IN_PROGRESS:
        reasons = close_blockers(conn, close_id, "confirm" if phase == "COUNTING" else "counting")
        blockers = [r["code"] for r in reasons]
        # IN_FLIGHT의 trip_ids는 close_blockers가 hard_blocking(blocking_trips(conn))로 낸 것:
        # 409 CLOSE_BLOCKED와 같은 계산 한 번에서 꺼내 화면 · API가 어긋나지 않게 한다(사례 5)
        in_flight = next((r["trip_ids"] for r in reasons if r["code"] == "IN_FLIGHT"), [])
    return {"close_id": close_id, "phase": phase, "started_at": _iso(started_at),
            "hold_acked_at": _iso(hold_acked_at),
            "counting_started_at": _iso(counting_started_at), "finished_at": _iso(finished_at),
            "in_flight": in_flight, "blockers": blockers}


def close_counts(conn: psycopg.Connection) -> list[dict]:
    """진행 중 마감의 저장된 실사 상태 [{product_id, counted, counted_qty, has_diff, reason, note}] (상품 번호 순).

    PUT .../counts 답의 items와 같은 줄 모양(close.count_view). 진행 중 마감이 없으면 []."""
    rows = conn.execute(
        "SELECT c.product_id, c.counted_qty, c.reason, c.note, c.diff_qty FROM stock_count c "
        "JOIN stock_close s ON s.close_id = c.close_id WHERE s.status = %s "
        "ORDER BY c.product_id", (_IN_PROGRESS,)).fetchall()
    return [count_view(*r) for r in rows]
