# ---- 시험 주문 준비: 시험 모드 DB에 T 접두 주문을 넣는다 (7회차 C-15 TM-07, 설계 3-5 · 로드맵 4-3 준비) ----
#     IPONIC_DB_DSN_TEST=service=ifp_mode_test \
#         python -m service_bridge.tools.prepare_test_orders --account 3 --items mygummy:2,참붕어빵:1 [--count 2]
# 복제 도구(clone_test_db) 뒤에 돌린다. 시험 모드에서는 고객 주문이 503이라 새 시험 주문은 이 도구가 만든다.
# 주문 번호는 T-YYYYMMDD-NNNN(운반 건 T-…-1): 복제한 DB의 운영 주문(O-…)과 번호가 겹치지 않게 한다.
# 브리지를 거치지 않고 DB에 바로 넣는다(접수 규칙은 웹과 같은 place_order). 주문을 1건 이상 넣었으면 끝에 작업 모드를
# 정지로 쓴다(setup_db로 만든 DB는 seed가 RUN이라). 0건이면 바꾸지 않고, --keep-run이면 쓰지 않는다.
# 주문 뒤 예외가 나도 정지는 써 본다(C-15 3-5).
# 정지는 사람 없이 쓴다(updated_by NULL, admin_action 줄 없음). --account는 주문할 고객일 뿐이다.
from __future__ import annotations

import argparse
import os
import sys
import uuid

import psycopg

from service_bridge.core.db import NORMAL_DSN_ENV, TEST_DSN_ENV
from service_bridge.core.intake import place_order
from service_bridge.core.run_mode import pause_by_tool
from service_bridge.core.types import OrderLine, OrderRequest, PlaceError, PlaceOk
from service_bridge.tools.clone_test_db import refuse_operating_db, refuse_same_db

PREFIX = "T"
_STATE_LINES = {
    "PAUSED": "prepare_test_orders: 작업 모드 정지",
    "KEPT": "prepare_test_orders: 작업 상태 그대로(진행 중이면 바로 배정됨)",
    "NONE": "prepare_test_orders: 넣은 주문이 없어 작업 상태를 바꾸지 않음",
}


def parse_named_items(text: str) -> list[tuple[str, int]]:
    """"마이구미:2,참붕어빵:1" → [("마이구미", 2), ("참붕어빵", 1)]. 개수는 1 이상 정수. 모양이 틀리면 ValueError."""
    out: list[tuple[str, int]] = []
    for part in filter(None, (p.strip() for p in text.split(","))):
        name, sep, qty = part.rpartition(":")
        name = name.strip()
        if not sep or not name:
            raise ValueError(f"품목 형식은 상품:개수: {part!r}")
        try:
            n = int(qty)
        except ValueError:
            raise ValueError(f"개수는 정수여야 합니다: {part!r}") from None
        if n < 1:
            raise ValueError(f"개수는 1 이상: {part!r}")
        out.append((name, n))
    if not out:
        raise ValueError("--items에 품목이 없습니다")
    return out


def _squash(s: str) -> str:
    return "".join(s.split()).casefold()


def resolve_products(conn: psycopg.Connection, wanted: list[tuple[str, int]]
                     ) -> tuple[tuple[OrderLine, ...], list[str], list[str]]:
    """(주문 줄, 줄별 상품 이름, 모르는 이름 목록). kind 대소문자 무시 같음, 또는 name에서 공백을 빼고
    대소문자 무시 같음으로 맞춘다. 숫자만인 글은 맞추지 않는다."""
    rows = conn.execute("SELECT product_id, kind, name FROM product ORDER BY product_id").fetchall()
    lines: list[OrderLine] = []
    names: list[str] = []
    unknown: list[str] = []
    for text, qty in wanted:
        hit = None
        if not text.isdigit():
            key = _squash(text)
            hit = next((r for r in rows if r[1].casefold() == text.casefold() or _squash(r[2]) == key), None)
        if hit is None:
            unknown.append(text)
        else:
            lines.append(OrderLine(hit[0], qty))
            names.append(hit[2])
    return tuple(lines), names, unknown


def _available(conn: psycopg.Connection) -> str:
    rows = conn.execute("SELECT kind, name FROM product ORDER BY product_id").fetchall()
    return ", ".join(f"{k}({n})" for k, n in rows)


def _tag(exc: BaseException, placed: int, outcome: str, pause_error: psycopg.Error | None) -> None:
    """main이 정확히 말할 수 있게 예외에 결과를 싣는다(예외 객체는 바꾸지 않음)."""
    exc.placed = placed  # type: ignore[attr-defined]
    exc.pause_outcome = outcome  # type: ignore[attr-defined]
    exc.pause_error = pause_error  # type: ignore[attr-defined]


def prepare(conn: psycopg.Connection, account_id: int, items: tuple[OrderLine, ...],
            count: int, keep_run: bool = False) -> list[PlaceOk | PlaceError]:
    """주문 count개를 넣는다. 거절이 나오면 거기서 멈춘다(앞 주문은 남음).

    넣은 주문(PlaceOk)이 1건 이상이고 keep_run이 아니면 작업 모드를 정지로 쓴다. 0건이면 건드리지 않는다.
    예외가 나도 같다. 정지까지 실패하면 처음 예외를 그대로 올린다. 올리는 예외에
    placed(넣은 주문 수) · pause_outcome(PAUSED | KEPT | NONE | FAILED) · pause_error를 싣는다.
    """
    out: list[PlaceOk | PlaceError] = []
    try:
        for _ in range(count):
            res = place_order(conn, OrderRequest(account_id, items), str(uuid.uuid4()), prefix=PREFIX)
            out.append(res)
            if isinstance(res, PlaceError):
                break
    except BaseException as exc:
        placed = sum(isinstance(r, PlaceOk) for r in out)
        pause_error: psycopg.Error | None = None
        if keep_run:
            outcome = "KEPT"
        elif placed == 0:
            outcome = "NONE"
        else:
            try:
                _pause(conn)
                outcome = "PAUSED"
            except psycopg.Error as pe:   # 연결이 끊겨 정지도 실패하면 처음 예외를 그대로 올린다
                outcome, pause_error = "FAILED", pe
        _tag(exc, placed, outcome, pause_error)
        raise
    placed = sum(isinstance(r, PlaceOk) for r in out)
    if keep_run or placed == 0:
        return out
    try:
        _pause(conn)
    except psycopg.Error as pe:
        _tag(pe, placed, "FAILED", pe)
        raise
    return out


def _pause(conn: psycopg.Connection) -> None:
    with conn.transaction():
        pause_by_tool(conn)


def main(args=None) -> int:
    p = argparse.ArgumentParser(description=f"시험 모드 DB({TEST_DSN_ENV})에 T 접두 시험 주문을 넣는다")
    p.add_argument("--account", type=int, required=True, help="주문할 계정 account_id")
    p.add_argument("--items", required=True, help="상품:개수,… 상품은 코드나 이름. 예 mygummy:2,참붕어빵:1")
    p.add_argument("--count", type=int, default=1, help="같은 품목으로 넣을 주문 수 (기본 1)")
    p.add_argument("--keep-run", action="store_true",
                   help="주문을 넣은 뒤 작업 모드를 정지로 바꾸지 않음. 진행 중인 시험에 주문을 더 넣을 때만. "
                        "처음 준비 때는 쓰지 않음")
    opts = p.parse_args(args)
    if opts.count < 1:
        p.error("--count는 1 이상")
    try:
        wanted = parse_named_items(opts.items)
    except ValueError as e:
        p.error(str(e))
    dst = os.environ.get(TEST_DSN_ENV)
    if not dst:
        raise SystemExit(f"prepare_test_orders: {TEST_DSN_ENV}가 없습니다. 예: {TEST_DSN_ENV}=service=ifp_mode_test")
    # 운영 DB에 시험 주문을 넣지 않게: 이름 검사는 늘(붙기 전), 같은 DB 검사는 운영 주소가 있을 때
    refuse_operating_db(dst, "prepare_test_orders")
    if os.environ.get(NORMAL_DSN_ENV):
        refuse_same_db(os.environ[NORMAL_DSN_ENV], dst)
    try:
        with psycopg.connect(dst, autocommit=True) as conn:
            items, names, unknown = resolve_products(conn, wanted)
            if unknown:
                print(f"prepare_test_orders: 모르는 상품: {', '.join(unknown)}. "
                      f"쓸 수 있는 이름: {_available(conn)}", file=sys.stderr)
                print(_STATE_LINES["NONE"])
                return 1
            results = prepare(conn, opts.account, items, opts.count, opts.keep_run)
    except psycopg.Error as e:
        print(f"prepare_test_orders: DB 오류로 멈춤: {e}", file=sys.stderr)
        placed = getattr(e, "placed", 0)
        outcome = getattr(e, "pause_outcome", "NONE")
        if placed:
            print(f"prepare_test_orders: 넣은 주문 {placed}건", file=sys.stderr)
        if outcome == "FAILED":
            print(f"prepare_test_orders: 작업 모드 정지 실패: {e.pause_error}", file=sys.stderr)  # type: ignore[attr-defined]
        else:
            print(_STATE_LINES[outcome], file=sys.stderr)
        return 1
    summary = " · ".join(f"{n} {q}" for n, (_, q) in zip(names, wanted, strict=True))
    code = 0
    for res in results:
        if isinstance(res, PlaceOk):
            print(f"prepare_test_orders: 주문 {res.order_id} 운반 건 {', '.join(res.trip_ids)} ({summary})")
        else:
            print(f"prepare_test_orders: 거절 {res.status} {res.code} {res.message} {res.detail or ''}",
                  file=sys.stderr)
            code = 1
    placed = sum(isinstance(r, PlaceOk) for r in results)
    print(_STATE_LINES["KEPT" if opts.keep_run else "PAUSED" if placed else "NONE"])
    return code


if __name__ == "__main__":
    sys.exit(main())
