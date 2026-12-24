# ---- 출고 · 일부 출고 때 재고 빼기 (로드맵 #6, OMS-06 · E9 · E10, ROS 의존 없음) ----
import logging
from collections.abc import Callable, Sequence

import psycopg
from psycopg import errors
from psycopg.types.json import Jsonb

from service_bridge.core.transitions import TERMINAL
from service_bridge.core.types import InboundRequest, OutboundOk, OutboundRequest, PlaceError

log = logging.getLogger(__name__)

# 재고 부족으로 보는 제약: 트리거의 product UPDATE(ck_product_stock_qty)와 예비로 원장 qty_after.
# 트리거 정책의 RAISE ... USING ERRCODE='check_violation'은 제약 이름이 없어 여기 들지 않는다
_SHORT_CONSTRAINTS = ("ck_product_stock_qty", "ck_stock_ledger_qty_after")
# 모자랄 때 지금 재고를 다시 읽고 넣어 보는 횟수. 그사이 다른 출고가 재고를 또 줄이면 다시 함
_SHORT_TRIES = 2


# ---- 가용 재고 (C-03 설계 4-3) ----
# 가용 = DB 재고 − 끝나지 않은 운반 건이 잡아 둔 수(주문 수 − [보충 불가]로 뺀 수).
# 끝나지 않은 = TERMINAL 밖(재배정 대기 · 보류 포함). 출고된 건은 이미 재고에서 빠져 세지 않는다
_AVAILABLE_SQL = """SELECT p.product_id, p.stock_qty - COALESCE((
    SELECT sum(ti.qty_ordered - ti.qty_missing) FROM trip_item ti JOIN trip t USING (trip_id)
    WHERE ti.product_id = p.product_id AND t.status <> ALL(%(term)s)), 0)
  FROM product p {where} ORDER BY p.product_id"""


# ---- 상품별 가용 잠금 (R2, 사용자 결정 2026-12-09) ----
# advisory 잠금 키의 첫 칸. (PRODUCT_LOCK, product_id) 두 키 꼴로 상품마다 하나
PRODUCT_LOCK = 7003


def lock_products(conn: psycopg.Connection, product_ids: Sequence[int]) -> None:
    """가용을 보고 판단하기 전에 상품마다 트랜잭션 advisory 잠금 (7003, product_id)를 잡는다.

    부르는 쪽 트랜잭션 안에서 부르고, 커밋 · 되돌림 때 함께 풀린다.

    - 왜 상품 줄 FOR UPDATE가 아닌가: G2 뒤 접수 · 관리자 계정을 포함해 어떤 서비스 계정에도 product
      수정 권한이 없다(Q25-4, 2026-12-01 결정, 권한 표. 재고는 원장 → DEFINER 트리거로만 바뀜). PostgreSQL에서
      줄 잠금 절(FOR UPDATE · NO KEY UPDATE · SHARE · KEY SHARE)은 모두 UPDATE 권한을 요구해,
      G2 뒤에는 42501로 접수가 깨진다. advisory 잠금은 표 권한이 필요 없다.
    - 키 공간: 두 정수 키 꼴 pg_advisory_xact_lock(7003, product_id)는 pg_locks에서
      (classid 7003, objid product_id, objsubid 2)로, 한 키 꼴 7001(마감) · 7002(주문 번호,
      objsubid 1)과 다른 공간이다. order_db_extra.sql의 마감 확정 검사(objsubid = 1인 7001)와도 겹치지 않는다.
    - 하는 일: 같은 상품의 접수와 반출(PR ②)을 상품마다 한 줄로 세워, 가용 확인과 예약 · 원장 기록이
      같은 잠금 아래 있게 한다(10장 R2). 다른 상품끼리는 서로 기다리지 않는다.
    - 잠금 순서: SB-05(7001 공유 → orders → trip → 원장 행)의 "원장 행" 단계 자리다. (보고 트랜잭션은
      그 앞에 bridge_session을 공유로 잡는다(C-01). 이 트랜잭션은 잡지 않는다.) 둘 이상의
      상품을 잡는 트랜잭션끼리 교착하지 않게 겹치는 번호를 빼고 product_id 오름차순으로 잡는다.
    - 출고(ship_stock)는 잡지 않는다: 출고는 stock_qty와 잡아 둔 수(끝나지 않은 운반 건)를 함께 줄여
      가용이 그대로라 판단에 끼지 않는다.
    - 접수끼리는 지금도 7002(주문 번호, 커밋까지 쥠)로 한 줄로 선다. 그래서 이 잠금이 실제로 막는 것은
      접수 대 반출이다. 7002를 없애도 접수끼리의 가용 판단은 이 잠금이 지킨다.
    """
    for pid in sorted(set(product_ids)):
        conn.execute("SELECT pg_advisory_xact_lock(%s, %s)", (PRODUCT_LOCK, pid))


def available(conn: psycopg.Connection,
              product_ids: Sequence[int] | None = None) -> dict[int, int]:
    """{product_id: 가용}. product_ids가 None이면 모든 상품, 모르는 번호는 빠진다.

    계산만 한다. 접수 · 반출처럼 가용으로 판단하는 쪽은 부르기 전에 lock_products로 잡는다
    (R2, 잠금 순서 SB-05).
    """
    params: dict = {"term": sorted(TERMINAL)}
    where = ""
    if product_ids is not None:
        where = "WHERE p.product_id = ANY(%(ids)s)"
        params["ids"] = list(product_ids)
    return {pid: int(q) for pid, q in
            conn.execute(_AVAILABLE_SQL.format(where=where), params).fetchall()}


def read_available(conn: psycopg.Connection, product_id: int) -> dict | None:
    """{product_id, stock_qty, available_qty} 하나. 모르는 상품이면 None.

    반출 창이 다시 읽을 때 쓴다(GET /api/admin/stock/available). 화면 표시용이라 잠그지 않는다.
    """
    row = conn.execute("SELECT stock_qty FROM product WHERE product_id = %s",
                       (product_id,)).fetchone()
    if row is None:
        return None
    return {"product_id": product_id, "stock_qty": row[0],
            "available_qty": available(conn, [product_id])[product_id]}


# ---- 재고 반출 (C-03 설계 4-3, PR ②) ----
# API가 받는 반출 사유. INPUT_ERROR는 입고 기록 정정만: 원래 기록(corrects_ledger_id)을 가리켜야 함
OUTBOUND_REASONS = ("LOST", "DAMAGED", "EXPIRED", "INPUT_ERROR", "OTHER")
# 원장 트리거의 마감 중 막기(RAISE ... check_violation, 제약 이름 없음)를 가리는 문구
_CLOSING_TEXT = "마감 중"
# stock_ledger.request_id · corrects_ledger_id UNIQUE의 제약 이름(PostgreSQL 기본 이름)
_REQUEST_ID_KEY = "stock_ledger_request_id_key"
_CORRECTS_KEY = "stock_ledger_corrects_ledger_id_key"
# integer 칸(change_qty · stock_qty)의 위 끝
_INT_MAX = 2147483647


class _Refuse(Exception):
    """반출 · 입고 트랜잭션을 되돌리고 거절 답을 돌려주기 위한 내부 신호."""

    def __init__(self, error: PlaceError):
        self.error = error


class _KeyRace(Exception):
    """다른 반출 · 입고가 같은 키를 먼저 커밋했다 (request_id UNIQUE 충돌)."""


def check_outbound(req: OutboundRequest) -> PlaceError | None:
    """본문 모양 검사(DB 없이). 사유가 목록 밖이거나 수가 1보다 작거나 OTHER에 메모가 없으면 400.

    INPUT_ERROR는 corrects_ledger_id가 있어야 하고 trip_id가 없어야 한다. 그 밖의 사유는 기록 번호가 없어야 한다.
    """
    if req.qty < 1:
        return PlaceError(400, "BAD_REQUEST", "수량은 1 이상이어야 함", {"qty": req.qty})
    if req.reason not in OUTBOUND_REASONS:
        return PlaceError(400, "BAD_REQUEST", "반출 사유가 목록 밖",
                          {"reason": req.reason, "allowed": list(OUTBOUND_REASONS)})
    if req.reason == "OTHER" and not (req.note or "").strip():
        return PlaceError(400, "BAD_REQUEST", "사유가 OTHER면 메모가 있어야 함")
    if (req.reason == "INPUT_ERROR") != (req.corrects_ledger_id is not None):
        return PlaceError(400, "BAD_REQUEST", "바로잡을 기록 번호는 사유가 INPUT_ERROR일 때만, 반드시")
    if req.reason == "INPUT_ERROR" and req.trip_id is not None:
        return PlaceError(400, "BAD_REQUEST", "INPUT_ERROR에는 운반 건 번호가 올 수 없음")
    return None


def ledger_note(req: OutboundRequest) -> str | None:
    """원장 note. trip_id 칸은 SHIP 전용(ck_stock_ledger_ship)이라 운반 건 번호는 메모 앞에 붙인다.

    예: "T-1027-1 보충 불가: 바닥에 없음". 빈 메모는 없음(None)으로 둔다.
    """
    note = (req.note or "").strip() or None
    if req.trip_id:
        return f"{req.trip_id} 보충 불가: {note}" if note else f"{req.trip_id} 보충 불가"
    return note


def outbound_error(e: psycopg.Error, product_id: int, qty: int) -> PlaceError | None:
    """원장 넣기 오류를 거절 답으로. 알아보지 못한 오류는 None(부르는 쪽이 그대로 올림).

    - 재고가 0 아래로 감(트리거의 product UPDATE ck_product_stock_qty 또는 원장 qty_after) → 422 STOCK_SHORT
    - 마감 중 막기(트리거 RAISE, 제약 이름 없음, 문구로 가림) → 409 CLOSING
    """
    if not isinstance(e, errors.CheckViolation):
        return None
    if _is_short(e):
        return PlaceError(422, "STOCK_SHORT", "재고가 0 아래로 감",
                          {"product_id": product_id, "qty": qty})
    if e.diag.constraint_name is None and _CLOSING_TEXT in (e.diag.message_primary or ""):
        return PlaceError(409, "CLOSING", "마감 중에는 반출할 수 없음")
    return None


def outbound(conn: psycopg.Connection, req: OutboundRequest,
             idem_key: str) -> OutboundOk | PlaceError:
    """재고 반출 하나(한 요청 = 한 상품). 트랜잭션은 여기서 연다.

    잠금 대기 초과(psycopg.errors.LockNotAvailable) 같은 일시적 오류는 그대로 올린다(웹이 503 BUSY로 바꿈).
    """
    error = check_outbound(req)
    if error:
        return error
    return _run_keyed(conn, req, idem_key, _outbound, _outbound_replay)


def _outbound(conn: psycopg.Connection, req: OutboundRequest, idem_key: str) -> OutboundOk:
    # 1. 마감 시작 · 확정(배타 잠금)과 겹치지 않게 공유 잠금 (잠금 순서 SB-05의 첫 단계)
    conn.execute("SELECT pg_advisory_xact_lock_shared(7001)")
    # 2. 같은 키가 이미 있으면 처음 결과 또는 409
    found = _replayed(_outbound_replay(conn, req, idem_key))
    if found is not None:
        return found
    if req.reason == "INPUT_ERROR":
        # 다른 검사보다 먼저: 트리거에만 맡기면 가용 · 대상 검사에 먼저 걸려 다른 거절이 나간다
        _refuse_if_closing(conn)
    _require_product(conn, req.product_id)
    # 3. 상품 잠금(7003, product_id) 뒤 가용: 같은 상품의 접수와 한 줄로 서서, 이 판단과 원장 기록 사이에
    # 다른 접수가 가용을 잡아 가지 못한다(R2). 상품 줄 FOR UPDATE를 쓰지 않는 까닭은 lock_products 설명
    lock_products(conn, [req.product_id])
    # 잠금을 기다리는 사이 같은 키 · 같은 상품 반출이 커밋됐을 수 있다(그 줄은 7003을 쥔 쪽만 씀). 가용은
    # 그만큼 줄어 있어 여기서 다시 보지 않으면 이미 된 반출에 OVER_AVAILABLE이 나가고, 새 키로 다시 넣으면
    # 두 번 빠진다. 잠금을 얻은 뒤에는 보이므로 한 번 더 확인한다(다른 상품의 같은 키는 INSERT 충돌로 409)
    found = _replayed(_outbound_replay(conn, req, idem_key))
    if found is not None:
        return found
    if req.reason == "INPUT_ERROR":
        _check_correctable(conn, req)
    avail = available(conn, [req.product_id])[req.product_id]
    # 4. 뺄 수 상한 = 가용. 재고는 출고 때만 빠지므로 진행 중인 건이 잡은 수는 남겨 둔다
    if req.qty > avail:
        raise _Refuse(PlaceError(422, "OVER_AVAILABLE", "가용 재고보다 많이 뺄 수 없음",
                                 {"product_id": req.product_id, "qty": req.qty,
                                  "available_qty": avail}))
    # 5. 원장 한 줄
    ledger_id, stock_qty = _insert_keyed(
        conn, req, "OUTBOUND", -req.qty, ledger_note(req), idem_key, req.corrects_ledger_id)
    # 상품 잠금을 쥔 채라 잡아 둔 수는 그대로: 가용은 뺀 만큼 준다
    return OutboundOk(ledger_id, stock_qty, avail - req.qty)


def _outbound_replay(conn: psycopg.Connection, req: OutboundRequest,
                     idem_key: str) -> OutboundOk | PlaceError | None:
    return _replay(conn, idem_key, req.product_id,
                   ["OUTBOUND", req.account_id, req.product_id, -req.qty, req.reason,
                    ledger_note(req), req.corrects_ledger_id])


# ---- 입력 오류: 잘못 넣은 입고 되돌리기 (TT-126) ----
# 정정할 수 있는 입고의 기준(원장 트리거와 같음): 마지막 확정 마감의 finished_at 이후, 확정 마감이 없으면 모두
_AFTER_CLOSE_SQL = """COALESCE(l.created_at >= (
    SELECT max(finished_at) FROM stock_close WHERE status = 'CONFIRMED'), true)"""


def correctable_inbound(conn: psycopg.Connection, product_id: int,
                        limit: int = 20) -> list[dict]:
    """그 상품에서 아직 정정할 수 있는 입고 기록, 최근 순. 화면 표시용이라 잠그지 않는다.

    장부 수(qty_after)는 담지 않는다(실사 중 수 가림).
    """
    rows = conn.execute(
        "SELECT l.ledger_id, l.created_at, l.change_qty, l.reason, l.note FROM stock_ledger l "
        "WHERE l.product_id = %s AND l.entry_type = 'INBOUND' "
        f"AND {_AFTER_CLOSE_SQL} "
        "AND NOT EXISTS (SELECT 1 FROM stock_ledger c WHERE c.corrects_ledger_id = l.ledger_id) "
        "ORDER BY l.ledger_id DESC LIMIT %s", (product_id, limit)).fetchall()
    return [{"ledger_id": lid, "created_at": at.isoformat(), "change_qty": qty,
             "reason": reason, "note": note} for lid, at, qty, reason, note in rows]


def _check_correctable(conn: psycopg.Connection, req: OutboundRequest) -> None:
    """가리킨 기록을 정정할 수 없으면 409 NOT_CORRECTABLE (detail.why).

    원래 기록은 잠그지 않고 읽는다(원장은 추가만). 동시에 들어온 두 정정은 INSERT의 UNIQUE가 막는다.
    """
    row = conn.execute(
        "SELECT l.entry_type, l.product_id, l.change_qty, "
        f"{_AFTER_CLOSE_SQL} FROM stock_ledger l WHERE l.ledger_id = %s",
        (req.corrects_ledger_id,)).fetchone()
    if row is None:
        raise _not_correctable("MISSING")
    entry_type, product_id, change_qty, after_close = row
    if entry_type != "INBOUND":
        raise _not_correctable("NOT_INBOUND")
    if product_id != req.product_id:
        raise _not_correctable("OTHER_PRODUCT")
    if change_qty != req.qty:
        raise _not_correctable("QTY_MISMATCH")
    if not after_close:
        raise _not_correctable("BEFORE_CLOSE")
    if _already_corrected(conn, req.corrects_ledger_id):
        raise _not_correctable("ALREADY_CORRECTED")


def _already_corrected(conn: psycopg.Connection, ledger_id: int) -> bool:
    return conn.execute("SELECT 1 FROM stock_ledger WHERE corrects_ledger_id = %s",
                        (ledger_id,)).fetchone() is not None


def _not_correctable(why: str) -> _Refuse:
    return _Refuse(PlaceError(409, "NOT_CORRECTABLE", "바로잡을 수 없는 기록", {"why": why}))


# ---- 재고 입고 (TT-126) ----
# API가 받는 입고 사유. 원장 CHECK(ck_stock_ledger_inbound)는 INPUT_ERROR도 받지만 그것은 반출을 바로잡는
# 것이라 이 API로는 받지 않는다
INBOUND_REASONS = ("REGULAR", "ADDITIONAL", "OTHER")


def check_inbound(req: InboundRequest) -> PlaceError | None:
    """본문 모양 검사(DB 없이). 사유가 목록 밖이거나 수가 1보다 작거나 OTHER에 메모가 없으면 400."""
    if req.qty < 1:
        return PlaceError(400, "BAD_REQUEST", "수량은 1 이상이어야 함", {"qty": req.qty})
    if req.qty > _INT_MAX:
        return PlaceError(400, "BAD_REQUEST", "수량이 너무 큼", {"qty": req.qty})
    if req.reason not in INBOUND_REASONS:
        return PlaceError(400, "BAD_REQUEST", "입고 사유가 목록 밖",
                          {"reason": req.reason, "allowed": list(INBOUND_REASONS)})
    if req.reason == "OTHER" and _inbound_note(req) is None:
        return PlaceError(400, "BAD_REQUEST", "사유가 OTHER면 메모가 있어야 함")
    return None


def inbound(conn: psycopg.Connection, req: InboundRequest,
            idem_key: str) -> OutboundOk | PlaceError:
    """재고 입고 하나(한 요청 = 한 상품). 트랜잭션은 여기서 연다. 답 꼴은 반출과 같다.

    마감이 열려 있으면(IN_PROGRESS) 실사를 열기 전이라도 409 CLOSING(원장 트리거보다 엄함).
    일시적 오류는 반출처럼 그대로 올린다.
    """
    error = check_inbound(req)
    if error:
        return error
    return _run_keyed(conn, req, idem_key, _inbound, _inbound_replay)


def _inbound(conn: psycopg.Connection, req: InboundRequest, idem_key: str) -> OutboundOk:
    # 순서와 까닭은 _outbound와 같다
    conn.execute("SELECT pg_advisory_xact_lock_shared(7001)")
    found = _replayed(_inbound_replay(conn, req, idem_key))
    if found is not None:
        return found
    _require_product(conn, req.product_id)
    _refuse_if_closing(conn)  # 7001 공유를 쥔 뒤라 커밋까지 마감이 새로 열리지 않음
    lock_products(conn, [req.product_id])
    found = _replayed(_inbound_replay(conn, req, idem_key))
    if found is not None:
        return found
    avail = available(conn, [req.product_id])[req.product_id]
    ledger_id, stock_qty = _insert_keyed(
        conn, req, "INBOUND", req.qty, _inbound_note(req), idem_key)
    return OutboundOk(ledger_id, stock_qty, avail + req.qty)


def _inbound_replay(conn: psycopg.Connection, req: InboundRequest,
                    idem_key: str) -> OutboundOk | PlaceError | None:
    return _replay(conn, idem_key, req.product_id,
                   ["INBOUND", req.account_id, req.product_id, req.qty, req.reason,
                    _inbound_note(req), None])


def _inbound_note(req: InboundRequest) -> str | None:
    return (req.note or "").strip() or None


# ---- 반출 · 입고 공통 ----
def _run_keyed(conn: psycopg.Connection, req, idem_key: str, body: Callable,
               replay: Callable) -> OutboundOk | PlaceError:
    """body(conn, req, idem_key)를 한 트랜잭션으로. 거절은 되돌리고 답, 키 경쟁은 다시 읽음."""
    try:
        try:
            with conn.transaction():
                return body(conn, req, idem_key)
        except _KeyRace:
            # 같은 키가 동시에 들어옴: 먼저 커밋된 쪽을 새 트랜잭션에서 읽어 답한다
            with conn.transaction():
                found = replay(conn, req, idem_key)
            if found is None:  # 충돌했는데 줄이 없음: 그 사이 지워질 수 없으니(원장은 INSERT만) 버그
                raise RuntimeError(f"원장 키 {idem_key} 충돌 뒤 줄이 없음") from None
            return found
    except _Refuse as rf:
        return rf.error


def _replay(conn: psycopg.Connection, idem_key: str, product_id: int,
            expected: list) -> OutboundOk | PlaceError | None:
    """같은 키로 이미 넣은 줄이 있으면 처음 결과(OutboundOk replayed) 또는 409, 없으면 None.

    expected는 [entry_type, account_id, product_id, change_qty, reason, note, corrects_ledger_id].
    처음 결과 가운데 ledger_id는 그대로, stock_qty · available_qty는 지금 값이다(창이 다시 보낸 까닭은
    답을 못 받은 것이라 지금 값을 보여 주는 편이 맞다. 그 사이 바뀐 것이 없으면 처음 답과 같다).
    """
    row = conn.execute(
        "SELECT ledger_id, entry_type, account_id, product_id, change_qty, reason, note, "
        "corrects_ledger_id FROM stock_ledger WHERE request_id = %s", (idem_key,)).fetchone()
    if row is None:
        return None
    ledger_id, *stored = row
    if stored != expected:
        return PlaceError(409, "IDEMPOTENCY_CONFLICT", "같은 키로 다른 본문이 왔음")
    now = read_available(conn, product_id)
    return OutboundOk(ledger_id, now["stock_qty"], now["available_qty"], replayed=True)


def _replayed(found: OutboundOk | PlaceError | None) -> OutboundOk | None:
    """트랜잭션 안에서 다시 보냄 확인 결과를 풀기: 409면 되돌리는 신호를 올린다."""
    if isinstance(found, PlaceError):
        raise _Refuse(found)
    return found


def _require_product(conn: psycopg.Connection, product_id: int) -> None:
    if conn.execute("SELECT 1 FROM product WHERE product_id = %s",
                    (product_id,)).fetchone() is None:
        raise _Refuse(PlaceError(422, "UNKNOWN_PRODUCT", "모르는 상품",
                                 {"product_ids": [product_id]}))


def _refuse_if_closing(conn: psycopg.Connection) -> None:
    """열린 마감이 있으면 409 CLOSING. 7001 공유를 잡은 뒤에 불러야 그 사이 마감이 시작되지 않는다."""
    if conn.execute("SELECT 1 FROM stock_close WHERE status = 'IN_PROGRESS'").fetchone():
        raise _Refuse(PlaceError(409, "CLOSING", "마감 중에는 재고를 고칠 수 없음"))


def _insert_keyed(conn: psycopg.Connection, req, entry_type: str, change_qty: int,
                  note: str | None, idem_key: str,
                  corrects_ledger_id: int | None = None) -> tuple[int, int]:
    """키가 있는 원장 한 줄. (ledger_id, qty_after).

    stock_qty는 BEFORE 트리거가 고친다. ON CONFLICT는 쓰지 않는다(트리거가 충돌 판정보다
    먼저 재고를 바꿈): 같은 키 충돌은 UniqueViolation으로 받아 바깥(_run_keyed)에서 다시 읽는다.
    """
    try:
        return conn.execute(
            "INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason, account_id, "
            "note, request_id, corrects_ledger_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "RETURNING ledger_id, qty_after",
            (req.product_id, entry_type, change_qty, req.reason, req.account_id, note,
             idem_key, corrects_ledger_id)).fetchone()
    except errors.UniqueViolation as e:
        if e.diag.constraint_name == _REQUEST_ID_KEY:
            raise _KeyRace() from e
        if e.diag.constraint_name == _CORRECTS_KEY:
            raise _not_correctable("ALREADY_CORRECTED") from e
        raise
    except errors.NumericValueOutOfRange as e:
        # 재고 + 입고 수가 integer를 넘음(트리거의 product UPDATE)
        raise _Refuse(PlaceError(400, "BAD_REQUEST", "수량이 너무 큼", {"qty": req.qty})) from e
    except errors.CheckViolation as e:
        refused = outbound_error(e, req.product_id, req.qty)
        if refused is None:
            raise
        raise _Refuse(refused) from e


# ---- 입구 ----
def ship_stock(conn: psycopg.Connection, trip_id: str, order_id: str, *,
               status: str, epoch: int, n: int) -> None:
    """운반 건의 담은 수만큼 원장 SHIP 줄을 넣어 재고를 뺀다(설계 6.2). 부르는 쪽의 트랜잭션 안.

    `apply_report`가 상태가 SHIPPED · PARTIAL로 바뀐 때만 부른다. 상품마다 SAVEPOINT 하나,
    `product_id` 순서(교착 방지). 이미 SHIP 줄이 있는 상품은 건너뛴다(같은 끝 보고가 다시 와도 한 번만).
    재고가 모자라면 0까지만 빼고 NEGATIVE_STOCK, 그 밖의 무결성 오류는 STOCK_SHIP_FAILED 알림을 열고
    다음 상품으로 간다. 어느 쪽이든 출고 상태는 저장된다.
    잠금 대기 · 교착 · 연결 오류 같은 일시적 오류만 밖으로 올린다(→ run_tx_guarded).
    """
    stamp = {"status": status, "epoch": epoch, "n": n}
    rows = conn.execute(
        "SELECT product_id, qty_placed FROM trip_item "
        "WHERE trip_id = %s AND qty_placed > 0 ORDER BY product_id", (trip_id,)).fetchall()
    for product_id, placed in rows:
        # 원장에는 ON CONFLICT를 쓰지 않는다: BEFORE 트리거가 충돌 판정보다 먼저 재고를 바꾼다
        if conn.execute(
                "SELECT EXISTS (SELECT 1 FROM stock_ledger "
                "WHERE entry_type = 'SHIP' AND trip_id = %s AND product_id = %s)",
                (trip_id, product_id)).fetchone()[0]:
            continue
        # SAVEPOINT 블록 바깥에서 잡아야 그 SAVEPOINT만 되돌아가고 바깥 트랜잭션이 산다
        try:
            with conn.transaction():
                _insert_ship(conn, trip_id, product_id, -placed)
        except errors.IntegrityError as e:
            if _is_short(e):
                _ship_short(conn, trip_id, order_id, product_id, placed, stamp)
            else:
                # 그 밖의 23xxx(UniqueViolation · 이름 없는 23514 포함): 늘 같은 결과라 다시 해도 소용없음
                _ship_failed(conn, trip_id, order_id, product_id, placed, e, stamp)


def _is_short(e: psycopg.Error) -> bool:
    """재고 부족 위반인지. 트리거 정책의 RAISE(제약 이름 없음)는 아니다."""
    return (isinstance(e, errors.CheckViolation)
            and e.diag.constraint_name in _SHORT_CONSTRAINTS)


# ---- 원장 SHIP 줄 ----
def _insert_ship(conn: psycopg.Connection, trip_id: str, product_id: int, change_qty: int,
                 note: str | None = None) -> None:
    conn.execute(
        "INSERT INTO stock_ledger (product_id, entry_type, change_qty, trip_id, note) "
        "VALUES (%s, 'SHIP', %s, %s, %s)", (product_id, change_qty, trip_id, note))


# ---- 재고 부족: 0까지만 빼기 (E10 (b)) ----
def _ship_short(conn: psycopg.Connection, trip_id: str, order_id: str, product_id: int,
                placed: int, stamp: dict) -> None:
    """지금 재고 s만큼만 빼고(s = 0이면 줄 없음) NEGATIVE_STOCK 알림을 연다.

    FOR UPDATE로 상품 행을 잠그지 않는다(G2 뒤 브리지 계정에는 그 권한이 없음). 그래서 읽은 뒤
    다른 출고가 재고를 또 줄일 수 있어 한 번 더 읽고 넣는다. 그래도 모자라면 일시적 충돌로 보고 올린다
    (→ DB_ERROR, fleet이 같은 번호로 다시 보내면 처음부터 다시 함).
    다시 넣을 때 재고 부족이 아닌 무결성 오류가 나면 STOCK_SHIP_FAILED로 돌리고 이 상품은 그만한다.
    """
    for attempt in range(1, _SHORT_TRIES + 1):
        s = conn.execute(
            "SELECT stock_qty FROM product WHERE product_id = %s", (product_id,)).fetchone()[0]
        # 그사이 입고로 재고가 늘었을 수도 있어 담은 수를 넘겨 빼지 않는다
        deducted = min(placed, s)
        short = placed - deducted
        if deducted == 0:
            break  # change_qty <> 0이라 줄을 넣지 않는다
        try:
            with conn.transaction():
                _insert_ship(conn, trip_id, product_id, -deducted,
                             note=f"모자람 {short}" if short else None)
            break
        except errors.IntegrityError as e:
            if not _is_short(e):
                _ship_failed(conn, trip_id, order_id, product_id, placed, e, stamp)
                return
            if attempt == _SHORT_TRIES:
                log.warning("출고 재고 차감 재시도 한도 초과(재고 경합): %s 상품 %s", trip_id, product_id)
                raise
    if short == 0:
        return  # 다시 읽어 보니 모자라지 않았음
    log.warning("출고 재고 부족: %s 상품 %s 담은 수 %s, 재고 %s만 뺌 (모자람 %s)",
                trip_id, product_id, placed, deducted, short)
    _alert(conn, "NEGATIVE_STOCK", f"NEG:{trip_id}:{product_id}", order_id, trip_id, product_id,
           f"출고 재고 부족: {trip_id} 상품 {product_id} 모자람 {short}",
           {"placed": placed, "deducted": deducted, "short": short, "stock_before": s, **stamp})


# ---- 그 밖의 무결성 오류 ----
def _ship_failed(conn: psycopg.Connection, trip_id: str, order_id: str, product_id: int,
                 placed: int, e: psycopg.Error, stamp: dict) -> None:
    """빼지 못한 상품을 STOCK_SHIP_FAILED로 알린다. 버그일 수 있어 ERROR 로그도 남긴다."""
    log.error("출고 재고 빼기 실패: %s 상품 %s 담은 수 %s, %s (%s): %s",
              trip_id, product_id, placed, e.sqlstate, e.diag.constraint_name, e)
    _alert(conn, "STOCK_SHIP_FAILED", f"SHIPFAIL:{trip_id}:{product_id}", order_id, trip_id,
           product_id, f"출고 재고 빼기 실패: {trip_id} 상품 {product_id} ({e.sqlstate})",
           {"placed": placed, "sqlstate": e.sqlstate, "constraint": e.diag.constraint_name,
            **stamp})


# ---- 관리자 알림 ----
def _alert(conn: psycopg.Connection, code: str, event_id: str, order_id: str, trip_id: str,
           product_id: int, message: str, detail: dict) -> None:
    """ERROR 알림 하나. 같은 event_id는 한 번만(알림 표는 BEFORE 트리거가 없어 ON CONFLICT를 써도 됨).

    알림 실패가 출고를 되돌리지 않게 SAVEPOINT 안에서 넣고 무결성 · 값 오류는 로그만 남긴다.
    일시적 오류는 올린다.
    """
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO alert (level, code, event_id, source, order_id, trip_id, product_id, "
                "message, detail) VALUES ('ERROR', %s, %s, 'order_service', %s, %s, %s, %s, %s) "
                "ON CONFLICT (event_id) DO NOTHING",
                (code, event_id, order_id, trip_id, product_id, message, Jsonb(detail)))
    except (errors.IntegrityError, psycopg.DataError) as e:
        log.error("알림 %s %s를 넣지 못함: %s", code, event_id, e)
