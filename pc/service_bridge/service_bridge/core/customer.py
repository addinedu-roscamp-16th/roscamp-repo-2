# ---- 고객 화면에 보이는 주문 상태 말 (설계 5.5) ----
STATUS_TEXT: dict[str, str] = {
    "RECEIVED": "접수됨",
    "ASSIGNED": "준비 중",
    "FILLING": "준비 중",
    "FILLING_PAUSE": "준비 중",
    "HELD": "준비 중",
    "TRANSPORTING": "출고 중",
    "SHIPPED": "출고 완료",
    "PARTIAL": "일부 출고",
    "CANCELLED": "취소됨",
}


RL_WAIT_TEXT = "RL 상품 준비 중"


# RL 대기 주문의 DB 읽기 결과: (account_id, 일반 상품이 하나라도 출고됐는가)
RlWait = tuple[int, bool]


def status_text(status: str, rl_wait: bool = False) -> str:
    """rl_wait: 일반 운반 건은 끝나고 RL 운반 건만 남은 주문(v_order_rl_wait)이면 전용 말."""
    return RL_WAIT_TEXT if rl_wait else STATUS_TEXT[status]


def rl_pickup(rl: RlWait) -> str:
    """받는 곳 안내 글을 가르는 값: 먼저 출고된 일반 상품이 있으면 WITH_GENERAL, 없으면 RL_ONLY."""
    return "WITH_GENERAL" if rl[1] else "RL_ONLY"


def rl_wait_of(conn, order_id: str) -> RlWait | None:
    """주문 하나가 RL 상품 준비 중이면 (account_id, general_placed), 아니면 None (v_order_rl_wait)."""
    row = conn.execute(
        "SELECT account_id, general_placed FROM v_order_rl_wait WHERE order_id = %s",
        (order_id,)).fetchone()
    return (row[0], row[1]) if row else None
