# ---- 재고 마감: 시작 · 실사 열기 · 실사 저장 · 확정 · 취소 (7회차 C-13 C-1 ~ C-6, ROS 의존 없음) ----
# 잠금 순서: pg_advisory_xact_lock(7001)(트랜잭션 첫 문장) → stock_close → run_state FOR UPDATE.
# 네 전이는 7001 배타, 실사 저장은 7001 공유(전이와 줄 선다). 트리거는 7001 보유만 확인한다(C-4 ②).
# 마감 상태 검사는 잠금을 얻은 뒤 별도 SELECT로 읽는다(read committed).
# 요청 키는 전이마다 admin_action의 CLOSE_* 한 줄(마지막에 씀)에만, 실사 저장은 stock_count_history.request_id에 싣는다.
# 거절된 요청은 아무것도 쓰지 않으므로 같은 키로 다시 오면 처음부터 다시 검사한다. 취소 · 확정은 _finish를 함께 쓴다.
from collections.abc import Callable
from dataclasses import dataclass

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from service_bridge.core.blocking import blocking_trips, hard_blocking
from service_bridge.core.run_mode import read_run_mode, write_run_mode
from service_bridge.core.types import PlaceError

CLOSE_SETTLE_SEC = 10.0   # 실사 열기는 hold_acked_at + 10초 뒤부터 (fleet report_retry_max_s 10.0, F-49)
_LOCK_KEY = 7001
_INT_MAX = 2**31 - 1      # stock_count.counted_qty는 integer

# 실사 사유(C-11): MANUAL 마감은 TEST_RUN을 받지 않는다. OTHER는 메모 필수
COUNT_REASONS = ("COUNT_DIFF", "RECOGNITION_ERROR", "DAMAGE_FOUND", "LOST", "INPUT_ERROR", "OTHER")
# 확정을 막는 알림의 처리 사유(C-6). 알림 처리 자체로 재고를 빼지 않는다
RESOLUTIONS = ("COUNTED_ALREADY", "NO_STOCK_IMPACT")

# 확정을 막는 알림(C-5): 열린 NEGATIVE_STOCK · STOCK_SHIP_FAILED 전부, 열린 LATE_REPORT 중
# 반영하지 않은 출고 보고(late_reason NOT_ALLOWED · INVALID_REPORT, status SHIPPED · PARTIAL)이고 담은 수가 하나라도 > 0.
# detail은 reports._late가 쓴 ReportIn 모양(placed = {kind: 수}). 모양이 다르면 막지 않는 쪽으로 읽는다.
BLOCKING_ALERT_SQL = """SELECT a.alert_id, a.code, a.message FROM alert a
WHERE a.status = 'OPEN' AND (
  a.code IN ('NEGATIVE_STOCK', 'STOCK_SHIP_FAILED')
  OR (a.code = 'LATE_REPORT'
      AND a.detail->>'late_reason' IN ('NOT_ALLOWED', 'INVALID_REPORT')
      AND a.detail->>'status' IN ('SHIPPED', 'PARTIAL')
      AND EXISTS (
        SELECT 1 FROM jsonb_each(CASE WHEN jsonb_typeof(a.detail->'placed') = 'object'
                                      THEN a.detail->'placed' ELSE '{}'::jsonb END) v
        WHERE CASE WHEN jsonb_typeof(v.value) = 'number' THEN v.value::numeric > 0 ELSE false END)))
ORDER BY a.alert_id"""


@dataclass(frozen=True)
class CloseOk:
    close_id: int
    status: str            # IN_PROGRESS · CONFIRMED · CANCELLED
    run_mode: str          # 이 전이 뒤 run_state 값
    replayed: bool = False
    adjusted: tuple[dict, ...] = ()       # 확정만: [{product_id, change_qty}]
    recheck_short: tuple[str, ...] = ()   # 확정만: fn_recheck_rejects() 주문 번호


@dataclass(frozen=True)
class CountItem:
    """실사 저장 한 줄. 칸이 없음 · null · 값을 구분한다(명세 3.1 PUT .../counts)."""
    product_id: int
    counted_set: bool          # 요청에 counted_qty 칸이 있었는가. 없으면 저장된 수량 · 장부 시점 그대로
    counted_qty: int | None    # 칸이 있고 null이면 빈칸("아직 안 셈")으로 되돌림, 0은 센 값 0
    reason_set: bool           # reason · note 칸이 있었는가. 있으면 둘 다 이 값으로 씀, 없으면 그대로
    reason: str | None
    note: str | None


@dataclass(frozen=True)
class CountsOk:
    items: tuple[dict, ...]    # [{product_id, counted: bool, counted_qty: int | None, has_diff: bool, reason, note}] 저장한 상품만(블라인드: 장부 값 없음)
    replayed: bool = False


class _KeyRace(Exception):
    """다른 접수가 같은 키를 먼저 커밋했다 (admin_action_request_id_key 충돌)."""


def start_close(conn: psycopg.Connection, account_id: int, key: str, *,
                switching: bool | Callable[[], bool]) -> CloseOk | PlaceError:
    """마감을 시작한다: 작업 모드를 PAUSE로 걸고 시작 전 값을 CLOSE_START payload에 남긴다.

    트랜잭션은 여기서 연다. 잠금 대기 초과 예외는 그대로 올린다(웹이 503 BUSY로 바꿈).
    switching은 모드 전환이 진행 중인가. 함수를 넘기면 7001을 쥔 뒤에 부른다(7회차 C-15 설계 3-3 (나):
    전환 시작과 마감 시작이 같은 잠금 뒤에 서로를 읽음). 값은 옛 호출용으로 그대로 쓴다.
    """
    return _transition(conn, lambda: _start(conn, account_id, key, switching), "CLOSE_START",
                       account_id, key, None)


def cancel_close(conn: psycopg.Connection, close_id: int, account_id: int, key: str,
                 note: str | None, *, estop: Callable[[], bool | None] = lambda: None
                 ) -> CloseOk | PlaceError:
    """진행 중인 마감을 취소하고 작업 모드를 되돌린다(시작 전 값, 정지 중 · 모름이면 PAUSE). 실사 · 재고는 건드리지 않는다.

    estop: 비상정지 값(True 정지 · False 아님 · None 모름). 기본은 "모름"(안전한 쪽).
    """
    return _transition(conn, lambda: _cancel(conn, close_id, account_id, key, note, estop),
                       "CLOSE_CANCEL", account_id, key, close_id)


def _transition(conn: psycopg.Connection, run, action: str, account_id: int, key: str,
                close_id: int | None) -> CloseOk | PlaceError:
    try:
        with conn.transaction():
            return run()
    except _KeyRace:
        # 같은 키가 동시에 들어옴: 먼저 커밋된 쪽을 새 트랜잭션에서 읽어 처음 답을 낸다
        with conn.transaction():
            found = replay_or_conflict(conn, action, account_id, key, close_id)
        return found if found is not None else PlaceError(
            409, "IDEMPOTENCY_CONFLICT", "같은 키로 다른 본문이 왔음")


def _lock_7001(conn: psycopg.Connection) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))   # 트랜잭션 첫 문장


def _start(conn: psycopg.Connection, account_id: int, key: str,
           switching: bool | Callable[[], bool]) -> CloseOk | PlaceError:
    _lock_7001(conn)
    found = replay_or_conflict(conn, "CLOSE_START", account_id, key, None)
    if found is not None:
        return found     # 같은 키 다시 보냄은 다른 검사보다 먼저: 처음 답을 그대로 낸다
    if switching() if callable(switching) else switching:   # 7001을 쥔 뒤에 읽음
        return PlaceError(409, "CLOSE_BLOCKED", "모드 전환 중에는 마감을 시작할 수 없음",
                          {"reasons": [{"code": "MODE_SWITCHING"}]})
    if conn.execute("SELECT 1 FROM stock_close WHERE status = 'IN_PROGRESS'").fetchone():
        return PlaceError(409, "CLOSING", "이미 진행 중인 마감이 있음")
    # run_state 잠금은 stock_close 검사 뒤: 작업 모드 API(run_state → stock_close 검사)와 어긋나도
    # 먼저 커밋된 값을 읽고(read committed FOR UPDATE), 그 API는 마감을 보고 409 CLOSING이 된다
    before = conn.execute("SELECT run_mode FROM run_state WHERE id = 1 FOR UPDATE").fetchone()[0]
    close_id = conn.execute(
        "INSERT INTO stock_close (started_by) VALUES (%s) RETURNING close_id",
        (account_id,)).fetchone()[0]
    write_run_mode(conn, "PAUSE", account_id, "close", close_id)
    _write_action(conn, "CLOSE_START", account_id, key, close_id, {"run_mode_before": before})
    return CloseOk(close_id, "IN_PROGRESS", "PAUSE")


def _cancel(conn: psycopg.Connection, close_id: int, account_id: int, key: str,
            note: str | None, estop: Callable[[], bool | None]) -> CloseOk | PlaceError:
    _lock_7001(conn)
    found = replay_or_conflict(conn, "CLOSE_CANCEL", account_id, key, close_id)
    if found is not None:
        return found
    row = conn.execute("SELECT status, close_kind, hold_acked_at, counting_started_at "
                       "FROM stock_close WHERE close_id = %s FOR UPDATE", (close_id,)).fetchone()
    if row is None:
        return PlaceError(404, "UNKNOWN_CLOSE", "없는 마감 번호")
    status, kind, hold_acked_at, counting_started_at = row
    if status != "IN_PROGRESS":
        return PlaceError(409, "CLOSE_STATE", "이미 끝난 마감", {"phase": status, "close_kind": kind})
    if kind != "MANUAL":   # 마감 API는 MANUAL만 다룬다(TEST_ENTRY · OPS_RESUME은 C-13b)
        return PlaceError(409, "CLOSE_STATE", "이 마감은 여기서 취소할 수 없음",
                          {"phase": close_phase(status, hold_acked_at, counting_started_at),
                           "close_kind": kind})
    return _finish(conn, close_id, account_id, key, "CANCELLED", note, estop)


def close_phase(status: str, hold_acked_at, counting_started_at) -> str:
    """마감 단계 다섯 값: WAIT_HOLD · WAITING · COUNTING(진행 중), CONFIRMED · CANCELLED(끝남)."""
    if status != "IN_PROGRESS":
        return status
    if hold_acked_at is None:
        return "WAIT_HOLD"
    return "COUNTING" if counting_started_at is not None else "WAITING"


def _finish(conn: psycopg.Connection, close_id: int, account_id: int, key: str, status: str,
            note: str | None, estop: Callable[[], bool | None],
            extra_payload: dict | None = None) -> CloseOk | PlaceError:
    """취소 · 확정의 공통 꼬리.

    전제: 7001 배타를 쥐고, stock_close 행을 FOR UPDATE로 먼저 잡은 트랜잭션 안(잠금 순서 7001 → stock_close → run_state).

    작업 모드를 시작 전 값으로 되돌리고(SERVICE_RESUME 줄이 먼저 생김) stock_close를 한 번에 갱신한 뒤
    admin_action CLOSE_CONFIRM | CLOSE_CANCEL을 마지막에 쓴다(Task 7의 줄 번호 비교가 이 순서에 기댄다).
    payload run_mode_before = CLOSE_START의 run_mode_before(마감 시작 전 모드), run_mode_after = 끝낸 뒤 run_state 값.
    되돌릴 값: 시작 전 값. 단 비상정지 값이 정지 중 · 모름이거나(run_state 잠금 뒤에 먼저 읽음),
    마감 시작 뒤에 ESTOP · ESTOP_RELEASE 줄이 있으면 PAUSE(부록 A 3).
    """
    conn.execute("SELECT 1 FROM run_state WHERE id = 1 FOR UPDATE")
    start = conn.execute(
        "SELECT action_id, payload->>'run_mode_before' FROM admin_action "
        "WHERE close_id = %s AND action = 'CLOSE_START'", (close_id,)).fetchone()
    if start is None or not start[1]:   # MANUAL 마감은 늘 시작 줄이 있다(API로는 닿지 않음)
        raise RuntimeError(f"CLOSE_START 줄이 없는 마감: {close_id}")
    start_id, before = start
    stopped = estop()   # run_state 잠금 뒤에 읽음(정지 기록도 같은 잠금 아래 쓰임)
    moved = conn.execute("SELECT 1 FROM admin_action WHERE action IN ('ESTOP', 'ESTOP_RELEASE') "
                         "AND action_id > %s LIMIT 1", (start_id,)).fetchone()
    restore = "PAUSE" if stopped is not False or moved else before
    write_run_mode(conn, restore, account_id, "close", close_id)
    conn.execute(
        "UPDATE stock_close SET status = %s, finished_at = now(), finished_by = %s, note = %s, "
        "release_acked_at = CASE WHEN %s = 'PAUSE' THEN now() ELSE release_acked_at END "
        "WHERE close_id = %s", (status, account_id, note, restore, close_id))
    action = "CLOSE_CONFIRM" if status == "CONFIRMED" else "CLOSE_CANCEL"
    payload = {"run_mode_before": before, "run_mode_after": restore, **(extra_payload or {})}
    _write_action(conn, action, account_id, key, close_id, payload)
    return CloseOk(close_id, status, restore,
                   adjusted=tuple((extra_payload or {}).get("adjusted", ())),
                   recheck_short=tuple((extra_payload or {}).get("recheck_short", ())))


def record_acks(conn: psycopg.Connection, *, pause_applied: bool, run_applied: bool) -> None:
    """central이 정지 · 재개를 반영한 시각을 마감에 적는다(1초 ticker가 부름, 7001 잠금 대상 아님).

    정지: 진행 중 마감의 hold_acked_at이 비었고 DB 작업 모드가 PAUSE일 때만, 한 번.
    재개: 가장 최근에 끝난 마감의 release_acked_at이 비었고 DB 작업 모드가 RUN이며, 그 마감의
    CLOSE_CONFIRM · CLOSE_CANCEL 줄보다 뒤에 SERVICE_PAUSE · SERVICE_RESUME 줄이 없을 때만.
    (끝낸 뒤 관리자가 모드를 바꿨다면 지금의 RUN 반영은 마감 복원 때문이 아니므로 적지 않는다.)
    """
    with conn.transaction():
        if pause_applied:
            conn.execute(
                "UPDATE stock_close SET hold_acked_at = now() "
                "WHERE status = 'IN_PROGRESS' AND hold_acked_at IS NULL "
                "AND (SELECT run_mode FROM run_state WHERE id = 1) = 'PAUSE'")
        if run_applied:
            conn.execute(
                "UPDATE stock_close c SET release_acked_at = now() "
                "WHERE c.close_id = (SELECT close_id FROM stock_close WHERE status <> 'IN_PROGRESS' "
                "                    ORDER BY finished_at DESC, close_id DESC LIMIT 1) "
                "AND c.release_acked_at IS NULL "
                "AND (SELECT run_mode FROM run_state WHERE id = 1) = 'RUN' "
                "AND NOT EXISTS (SELECT 1 FROM admin_action m "
                "  WHERE m.action IN ('SERVICE_PAUSE', 'SERVICE_RESUME') AND m.action_id > ("
                "    SELECT max(f.action_id) FROM admin_action f WHERE f.close_id = c.close_id "
                "    AND f.action IN ('CLOSE_CONFIRM', 'CLOSE_CANCEL')))")


def _write_action(conn: psycopg.Connection, action: str, account_id: int, key: str,
                  close_id: int, payload: dict) -> None:
    try:
        with conn.transaction():  # SAVEPOINT: 충돌해도 바깥 트랜잭션은 산다
            conn.execute(
                "INSERT INTO admin_action (account_id, action, close_id, request_id, result, payload) "
                "VALUES (%s, %s, %s, %s, 'LOCAL', %s)",
                (account_id, action, close_id, key, Jsonb(payload)))
    except UniqueViolation as e:
        if e.diag.constraint_name == "admin_action_request_id_key":
            raise _KeyRace() from e
        raise


def replay_or_conflict(conn: psycopg.Connection, action: str, account_id: int, key: str,
                       close_id: int | None) -> CloseOk | PlaceError | None:
    """같은 키가 이미 있으면 처음 답(replayed=True) 또는 409 IDEMPOTENCY_CONFLICT. 없으면 None."""
    row = conn.execute("SELECT action, account_id, close_id, payload FROM admin_action "
                       "WHERE request_id = %s", (key,)).fetchone()
    if row is None:
        return None
    found_action, found_account, found_close, payload = row
    if (found_action != action or found_account != account_id
            or (close_id is not None and found_close != close_id)):
        return PlaceError(409, "IDEMPOTENCY_CONFLICT", "같은 키로 다른 본문이 왔음")
    if action in ("CLOSE_START", "CLOSE_COUNTING"):
        return CloseOk(found_close, "IN_PROGRESS", (payload or {}).get("run_mode", "PAUSE"),
                       replayed=True)
    status = "CONFIRMED" if action == "CLOSE_CONFIRM" else "CANCELLED"
    return CloseOk(found_close, status, payload["run_mode_after"], replayed=True,
                   adjusted=tuple(payload.get("adjusted", ())),
                   recheck_short=tuple(payload.get("recheck_short", ())))


# ---- 실사 열기 (C-1b) ----
def open_counting(conn: psycopg.Connection, close_id: int, account_id: int, key: str, *,
                  now_sec: float | None = None) -> CloseOk | PlaceError:
    """실사를 연다: 정지 반영 + 10초(CLOSE_SETTLE_SEC) 경과 + 막는 운반 건 0일 때만.

    now_sec(유닉스 초)를 주면 경과 계산의 지금 시각으로 쓴다. 없으면 DB now().
    """
    return _transition(conn, lambda: _open_counting(conn, close_id, account_id, key, now_sec),
                       "CLOSE_COUNTING", account_id, key, close_id)


def _open_counting(conn: psycopg.Connection, close_id: int, account_id: int, key: str,
                   now_sec: float | None) -> CloseOk | PlaceError:
    _lock_7001(conn)
    found = replay_or_conflict(conn, "CLOSE_COUNTING", account_id, key, close_id)
    if found is not None:
        return found
    if (err := _phase_error(_lock_close(conn, close_id), counting=False)) is not None:
        return err
    if reasons := close_blockers(conn, close_id, "counting", now_sec=now_sec):
        return _blocked(reasons)
    conn.execute("UPDATE stock_close SET counting_started_at = now() WHERE close_id = %s", (close_id,))
    mode = read_run_mode(conn)
    _write_action(conn, "CLOSE_COUNTING", account_id, key, close_id, {"run_mode": mode})
    return CloseOk(close_id, "IN_PROGRESS", mode)


# ---- 막힌 까닭 ----
def close_blockers(conn: psycopg.Connection, close_id: int, step: str,
                   resolutions: dict[int, str] | None = None, *,
                   now_sec: float | None = None) -> list[dict]:
    """409 CLOSE_BLOCKED의 detail.reasons. 비면 막힌 것이 없다. 트랜잭션 · 잠금은 부르는 쪽 몫.

    step "counting": HOLD_NOT_ACKED · HOLD_SETTLING{wait_s} · IN_FLIGHT{trip_ids}.
    step "confirm": IN_FLIGHT · NOT_COUNTED · NO_REASON · STOCK_MOVED{product_ids} · OPEN_ALERTS{alerts}
    (OPEN_ALERTS는 resolutions에 처리 사유가 없는 알림만).
    """
    reasons: list[dict] = []
    if step == "counting":
        row = conn.execute(
            "SELECT hold_acked_at IS NULL, ceil(%s::float8 - extract(epoch FROM "
            "coalesce(to_timestamp(%s::float8), now()) - hold_acked_at)::float8)::int "
            "FROM stock_close WHERE close_id = %s", (CLOSE_SETTLE_SEC, now_sec, close_id)).fetchone()
        if row is not None and row[0]:
            reasons.append({"code": "HOLD_NOT_ACKED"})
        elif row is not None and row[1] > 0:
            reasons.append({"code": "HOLD_SETTLING", "wait_s": row[1]})
    if trips := [b.trip_id for b in hard_blocking(blocking_trips(conn))]:
        reasons.append({"code": "IN_FLIGHT", "trip_ids": trips})
    if step != "confirm":
        return reasons
    checks = (
        ("NOT_COUNTED", "SELECT p.product_id FROM product p LEFT JOIN stock_count c "
                        "ON c.close_id = %s AND c.product_id = p.product_id "
                        "WHERE c.counted_qty IS NULL ORDER BY 1"),
        ("NO_REASON", "SELECT product_id FROM stock_count WHERE close_id = %s "
                      "AND diff_qty <> 0 AND reason IS NULL ORDER BY 1"),
        # 조정 전에 본다: 저장 뒤 재고가 움직였으면 장부 시점이 낡았다(C-4 ①). 빈칸은 NOT_COUNTED가 맡는다
        ("STOCK_MOVED", "SELECT c.product_id FROM stock_count c JOIN product p USING (product_id) "
                        "WHERE c.close_id = %s AND c.counted_qty IS NOT NULL "
                        "AND p.stock_qty <> c.book_qty ORDER BY 1"),
    )
    for code, sql in checks:
        if ids := [r[0] for r in conn.execute(sql, (close_id,)).fetchall()]:
            reasons.append({"code": code, "product_ids": ids})
    if alerts := [a for a in _blocking_alerts(conn) if a["alert_id"] not in (resolutions or {})]:
        reasons.append({"code": "OPEN_ALERTS", "alerts": alerts})
    return reasons


def _blocking_alerts(conn: psycopg.Connection) -> list[dict]:
    return [{"alert_id": aid, "code": code, "message": msg}
            for aid, code, msg in conn.execute(BLOCKING_ALERT_SQL).fetchall()]


def _blocked(reasons: list[dict]) -> PlaceError:
    return PlaceError(409, "CLOSE_BLOCKED", "마감 조건을 채우지 못함", {"reasons": reasons})


def _lock_close(conn: psycopg.Connection, close_id: int):
    """stock_close 행을 FOR UPDATE로 잡고, 별도 SELECT로 상태를 읽는다. 없으면 None."""
    if conn.execute("SELECT 1 FROM stock_close WHERE close_id = %s FOR UPDATE",
                    (close_id,)).fetchone() is None:
        return None
    return _read_close(conn, close_id)


def _read_close(conn: psycopg.Connection, close_id: int):
    return conn.execute("SELECT status, close_kind, hold_acked_at, counting_started_at "
                        "FROM stock_close WHERE close_id = %s", (close_id,)).fetchone()


def _phase_error(row, *, counting: bool) -> PlaceError | None:
    """없는 마감 404, 끝났거나 MANUAL이 아니거나 단계가 맞지 않으면 409 CLOSE_STATE.

    counting=True면 실사 중(COUNTING)이어야, False면 실사를 열기 전(WAIT_HOLD · WAITING)이어야 한다.
    """
    if row is None:
        return PlaceError(404, "UNKNOWN_CLOSE", "없는 마감 번호")
    status, kind, hold_acked_at, counting_started_at = row
    phase = close_phase(status, hold_acked_at, counting_started_at)
    if status != "IN_PROGRESS" or kind != "MANUAL" or (phase == "COUNTING") != counting:
        return PlaceError(409, "CLOSE_STATE", "마감 단계가 맞지 않음",
                          {"phase": phase, "close_kind": kind})
    return None


# ---- 실사 저장 (C-4 ①) ----
_HISTORY_KEY = "stock_count_history_request_id_product_id_idx"


def _upsert_sql(counted_set: bool, reason_set: bool) -> str:
    # 장부 수량은 트리거(tg_stock_count_stamp)가 INSERT와 UPDATE OF counted_qty에서 찍는다.
    # 그래서 수량 칸이 있을 때만 counted_qty를 SET에 넣는다(칸이 없으면 장부 시점 유지)
    sets = ["account_id = EXCLUDED.account_id"]
    if counted_set:
        sets.append("counted_qty = EXCLUDED.counted_qty")
    if reason_set:
        sets += ["reason = EXCLUDED.reason", "note = EXCLUDED.note"]
    return ("INSERT INTO stock_count (close_id, product_id, counted_qty, reason, note, account_id) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (close_id, product_id) DO UPDATE SET "
            + ", ".join(sets) + " RETURNING count_id, counted_qty, book_qty, reason, note, diff_qty")


_UPSERT = {(c, r): _upsert_sql(c, r) for c in (False, True) for r in (False, True)}


def save_counts(conn: psycopg.Connection, close_id: int, account_id: int, key: str,
                items: list[CountItem]) -> CountsOk | PlaceError:
    """실사를 저장한다(상품마다 UPSERT + 이력 한 줄). 7001 공유 잠금 안. 트랜잭션은 여기서 연다."""
    if (err := _check_items(items)) is not None:
        return err
    try:
        with conn.transaction():
            return _save(conn, close_id, account_id, key, items)
    except _KeyRace:
        # 같은 키가 동시에 들어옴: 먼저 커밋된 쪽을 새 트랜잭션에서 읽어 처음 답을 낸다
        with conn.transaction():
            found = _replay_counts(conn, close_id, account_id, key, items)
        return found if found is not None else PlaceError(
            409, "IDEMPOTENCY_CONFLICT", "같은 키로 다른 본문이 왔음")


def _check_items(items: list[CountItem]) -> PlaceError | None:
    def bad(msg: str) -> PlaceError:
        return PlaceError(400, "BAD_REQUEST", msg)

    if not items:
        return bad("저장할 상품이 없음")
    if len({it.product_id for it in items}) != len(items):
        return bad("같은 상품이 두 번 있음")
    for it in items:
        if not _is_int(it.product_id):
            return bad("상품 번호 모양이 맞지 않음")
        if it.counted_set and it.counted_qty is not None and not (
                _is_int(it.counted_qty) and 0 <= it.counted_qty <= _INT_MAX):
            return bad("수량 모양이 맞지 않음")
        if not it.reason_set:
            continue
        if it.reason is not None and it.reason not in COUNT_REASONS:
            return bad("사유가 목록 밖임")
        if it.note is not None and not isinstance(it.note, str):
            return bad("메모 모양이 맞지 않음")
        if it.reason == "OTHER" and not (it.note or "").strip():
            return bad("사유 OTHER는 메모가 필요함")
    return None


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)   # bool은 int의 하위형


def _save(conn: psycopg.Connection, close_id: int, account_id: int, key: str,
          items: list[CountItem]) -> CountsOk | PlaceError:
    conn.execute("SELECT pg_advisory_xact_lock_shared(%s)", (_LOCK_KEY,))   # 트랜잭션 첫 문장
    found = _replay_counts(conn, close_id, account_id, key, items)
    if found is not None:
        return found     # 같은 키 다시 보냄: 장부 시점 · 이력을 다시 쓰지 않는다
    if (err := _phase_error(_read_close(conn, close_id), counting=True)) is not None:
        return err
    pids = sorted(it.product_id for it in items)
    known = {r[0] for r in conn.execute("SELECT product_id FROM product WHERE product_id = ANY(%s)",
                                        (pids,)).fetchall()}
    if unknown := [p for p in pids if p not in known]:
        return PlaceError(422, "UNKNOWN_PRODUCT", "모르는 상품", {"product_ids": unknown})
    out = []
    for it in sorted(items, key=lambda i: i.product_id):   # 상품 순서로 잠가 교착을 피한다
        count_id, counted, book, reason, note, diff = conn.execute(
            _UPSERT[(it.counted_set, it.reason_set)],
            (close_id, it.product_id, it.counted_qty if it.counted_set else None,
             it.reason if it.reason_set else None, it.note if it.reason_set else None,
             account_id)).fetchone()
        try:
            conn.execute(
                "INSERT INTO stock_count_history (count_id, close_id, product_id, counted_qty, book_qty, "
                "reason, note, account_id, request_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (count_id, close_id, it.product_id, counted, book, reason, note, account_id, key))
        except UniqueViolation as e:
            if e.diag.constraint_name == _HISTORY_KEY:
                raise _KeyRace() from e
            raise
        out.append(count_view(it.product_id, counted, reason, note, diff))
    return CountsOk(tuple(out))


def count_view(pid: int, counted: int | None, reason: str | None, note: str | None,
               diff: int | None) -> dict:
    """실사 저장 한 줄의 화면 모양. PUT .../counts 답과 관리자 스냅샷 close_counts가 함께 쓴다.

    블라인드: 장부 수량 · 차이 값은 싣지 않는다. 센 수량은 관리자가 넣은 값이라 싣는다."""
    return {"product_id": pid, "counted": counted is not None, "counted_qty": counted,
            "has_diff": bool(diff), "reason": reason, "note": note}


def _replay_counts(conn: psycopg.Connection, close_id: int, account_id: int, key: str,
                   items: list[CountItem]) -> CountsOk | PlaceError | None:
    """키가 이력에 있으면 같은 마감 · 계정 · 상품 집합일 때 지금 값(replayed=True), 아니면 409. 없으면 None."""
    rows = conn.execute("SELECT close_id, account_id, product_id FROM stock_count_history "
                        "WHERE request_id = %s", (key,)).fetchall()
    if not rows:
        return None
    pids = sorted(it.product_id for it in items)
    if ({(c, a) for c, a, _ in rows} != {(close_id, account_id)}
            or sorted(p for _, _, p in rows) != pids):
        return PlaceError(409, "IDEMPOTENCY_CONFLICT", "같은 키로 다른 본문이 왔음")
    now = conn.execute("SELECT product_id, counted_qty, reason, note, diff_qty FROM stock_count "
                       "WHERE close_id = %s AND product_id = ANY(%s) ORDER BY product_id",
                       (close_id, pids)).fetchall()
    return CountsOk(tuple(count_view(*r) for r in now), replayed=True)


# ---- 확정 (C-3 · C-5 · C-6) ----
def confirm_close(conn: psycopg.Connection, close_id: int, account_id: int, key: str,
                  resolutions: dict[int, str], *, estop: Callable[[], bool | None] = lambda: None
                  ) -> CloseOk | PlaceError:
    """마감을 확정한다: 알림 처리 → 차이 조정(CLOSE_ADJUST) → 대기 주문 재확인(읽기만) → 작업 모드 복원.
    estop은 cancel_close와 같다(정지 중 · 모름이면 PAUSE로 복원).

    resolutions = {alert_id: COUNTED_ALREADY | NO_STOCK_IMPACT}. 한 트랜잭션이라 실패하면 모두 되돌린다.
    """
    return _transition(conn, lambda: _confirm(conn, close_id, account_id, key, resolutions, estop),
                       "CLOSE_CONFIRM", account_id, key, close_id)


def _confirm(conn: psycopg.Connection, close_id: int, account_id: int, key: str,
             resolutions: dict[int, str], estop: Callable[[], bool | None]) -> CloseOk | PlaceError:
    _lock_7001(conn)
    found = replay_or_conflict(conn, "CLOSE_CONFIRM", account_id, key, close_id)
    if found is not None:
        return found
    if (err := _phase_error(_lock_close(conn, close_id), counting=True)) is not None:
        return err
    targets = {a["alert_id"] for a in _blocking_alerts(conn)}
    if bad := sorted(aid for aid, why in resolutions.items()
                     if aid not in targets or why not in RESOLUTIONS):
        return PlaceError(400, "BAD_REQUEST", "막는 알림이 아니거나 처리 사유가 목록 밖임",
                          {"alert_ids": bad})
    if reasons := close_blockers(conn, close_id, "confirm", resolutions):
        return _blocked(reasons)
    for aid in sorted(resolutions):
        conn.execute("UPDATE alert SET status = 'RESOLVED', resolved_at = now(), resolved_by = %s "
                     "WHERE alert_id = %s", (account_id, aid))
        conn.execute("INSERT INTO admin_action (account_id, action, alert_id, close_id, result, payload) "
                     "VALUES (%s, 'ALERT_RESOLVE', %s, %s, 'LOCAL', %s)",
                     (account_id, aid, close_id, Jsonb({"resolution": resolutions[aid]})))
    adjusted = []
    for count_id, pid, diff in conn.execute(
            "SELECT count_id, product_id, diff_qty FROM stock_count "
            "WHERE close_id = %s AND diff_qty <> 0 ORDER BY product_id", (close_id,)).fetchall():
        conn.execute("INSERT INTO stock_ledger (product_id, entry_type, change_qty, count_id, account_id) "
                     "VALUES (%s, 'CLOSE_ADJUST', %s, %s, %s)", (pid, diff, count_id, account_id))
        adjusted.append({"product_id": pid, "change_qty": diff})
    # 조정 뒤 재고로 시작하지 않은 주문을 다시 본다. 읽기만(거절하지 않음, 주문 상태 그대로)
    short = [r[0] for r in conn.execute("SELECT order_id FROM fn_recheck_rejects()").fetchall()]
    # stock_close CONFIRMED 갱신(트리거 최종 검사: 재고 = 센 수)은 _finish 안의 한 UPDATE
    return _finish(conn, close_id, account_id, key, "CONFIRMED", None, estop,
                   {"adjusted": adjusted, "recheck_short": short})
