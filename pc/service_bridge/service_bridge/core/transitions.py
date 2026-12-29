# ---- 운반 건 허용 전이 표와 주문 상태 요약 규칙 (DB 없는 순수 함수) ----

# ---- 상태 묶음 ----
STATUSES = frozenset({
    "RECEIVED", "ASSIGNED", "FILLING", "FILLING_PAUSE", "TRANSPORTING",
    "SHIPPED", "PARTIAL", "HELD", "CANCELLED",
})
# fleet이 진행 중인 건(fleet 재시작 때 HELD로 보류할 대상)
ACTIVE = frozenset({"ASSIGNED", "FILLING", "FILLING_PAUSE", "TRANSPORTING"})
TERMINAL = frozenset({"SHIPPED", "PARTIAL", "CANCELLED"})

# status_history CHECK(ck_status_history_reason)와 같은 15개. 밖의 값은 이력 reason에 못 쓴다
TRIP_REASONS = frozenset({
    "OUT_OF_STOCK", "PICK_FAILED", "RECOGNITION_ERROR", "ROBOT_FAULT", "ARM_FAULT",
    "FLEET_RESTART", "USER_CANCEL", "NOTHING_TO_FILL", "STOCK_RECHECK", "FORCED_SHIP",
    "FORCED_PARTIAL", "REASSIGN", "RETURNED_TO_SHELF", "OPERATOR_ABORT", "ESTOP",
})

# ---- 허용 전이 표 (SB-03, 주문 DB 설계 5절) ----
# 단계를 건너뛰는 전진은 허용(보고를 최신 상태로 합쳐 보내면 중간 단계가 빠짐).
# 끝난 상태에서 다른 상태로는 불허. 접수됨 복귀는 번호 비교가 가린다.
# 같은 상태는 is_allowed가 따로 허용
_ALLOWED = {
    "RECEIVED": frozenset({"ASSIGNED", "FILLING", "FILLING_PAUSE", "TRANSPORTING", "SHIPPED",
                           "PARTIAL", "HELD", "CANCELLED"}),
    "ASSIGNED": frozenset({"FILLING", "FILLING_PAUSE", "TRANSPORTING", "SHIPPED", "PARTIAL",
                           "HELD", "CANCELLED", "RECEIVED"}),
    "FILLING": frozenset({"FILLING_PAUSE", "TRANSPORTING", "SHIPPED", "PARTIAL", "HELD",
                          "CANCELLED", "RECEIVED"}),
    # FILLING_PAUSE → ASSIGNED는 재배정 대기(로봇 없음)에서 접수됨 · 배정됨이 합쳐진 보고만(C-03 R1)
    "FILLING_PAUSE": frozenset({"FILLING", "TRANSPORTING", "SHIPPED", "PARTIAL", "HELD",
                                "CANCELLED", "RECEIVED", "ASSIGNED"}),
    "TRANSPORTING": frozenset({"SHIPPED", "PARTIAL", "HELD"}),
    # HELD → CANCELLED는 개발자 강제 종료(OPERATOR_ABORT)만, HELD → FILLING_PAUSE는 로봇을 비운
    # 재배정 대기만(U-02 · U-03, 2026-12-08). 조건은 rejection이 가린다
    "HELD": frozenset({"SHIPPED", "PARTIAL", "RECEIVED", "ASSIGNED", "FILLING", "FILLING_PAUSE",
                       "TRANSPORTING", "CANCELLED"}),
    "SHIPPED": frozenset(),
    "PARTIAL": frozenset(),
    "CANCELLED": frozenset(),
}

# 규칙 4의 단계 순서: 배정됨 < 담는 중 = 담기 일시 중지 < 운반 중
_STAGE = {"ASSIGNED": 0, "FILLING": 1, "FILLING_PAUSE": 1, "TRANSPORTING": 2}


def is_allowed(current: str, new: str) -> bool:
    """번호가 더 큰 보고의 상태 `new`를 `current`에서 반영해도 되는지. 같은 상태는 언제나 True."""
    return current == new or new in _ALLOWED[current]


def rejection(prev: str, new: str, reason: str, robot_id: str, cur_robot: str = "") -> str:
    """보고를 반영하지 않을 이유. 반영해도 되면 빈 문자열, 아니면 "NOT_ALLOWED".

    robot_id는 보고의 로봇, cur_robot은 DB 운반 건의 지금 로봇(없으면 "").
    순서: 전이 표 → HELD → CANCELLED는 사유가 OPERATOR_ABORT여야 함 →
    HELD → FILLING_PAUSE는 로봇이 비어 있어야 함(재배정 대기) →
    FILLING_PAUSE → ASSIGNED는 지금 로봇이 비어 있어야 함(재배정 대기).
    """
    if not is_allowed(prev, new):
        return "NOT_ALLOWED"
    if prev == "HELD" and new == "CANCELLED" and reason != "OPERATOR_ABORT":
        return "NOT_ALLOWED"
    if prev == "HELD" and new == "FILLING_PAUSE" and robot_id != "":
        return "NOT_ALLOWED"
    if prev == "FILLING_PAUSE" and new == "ASSIGNED" and cur_robot != "":
        return "NOT_ALLOWED"
    return ""


# ---- 주문 상태 요약 (주문 DB 설계 4.4) ----
def order_summary(trip_statuses: list[str]) -> str:
    """운반 건 상태들로 주문 상태를 계산한다 (주문 DB 설계 4.4 규칙 1 ~ 4).

    입력은 비어 있지 않다.
    """
    statuses = set(trip_statuses)
    # 규칙 1: 모두 끝남
    if statuses <= TERMINAL:
        if statuses == {"CANCELLED"}:
            return "CANCELLED"
        if statuses == {"SHIPPED"}:
            return "SHIPPED"
        return "PARTIAL"
    # 규칙 2: 모두 접수됨
    if statuses == {"RECEIVED"}:
        return "RECEIVED"
    # 규칙 3: 끝나지 않은 건 중 보류
    if "HELD" in statuses:
        return "HELD"
    # 규칙 4: 가장 덜 진행된 단계를 따른다(모두 운반 중일 때만 운반 중).
    # 시작한 주문의 남은 접수됨은 배정됨으로 센다(여기 오면 접수됨 아닌 건이 있다)
    stages = {_STAGE[s] if s in _STAGE else 0 for s in statuses - TERMINAL}
    behind = min(stages)
    # 같은 단계에 담는 중과 담기 일시 중지가 섞이면 일시 중지
    if behind == 1:
        return "FILLING_PAUSE" if "FILLING_PAUSE" in statuses else "FILLING"
    return "TRANSPORTING" if behind == 2 else "ASSIGNED"
