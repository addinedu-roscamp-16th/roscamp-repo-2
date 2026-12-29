"""허용 전이 표(SB-03)와 주문 요약 규칙(주문 DB 설계 4.4) 시험."""
import re
from pathlib import Path

import pytest
from service_bridge.core.transitions import (
    TRIP_REASONS,
    is_allowed,
    order_summary,
    rejection,
)

REPO = Path(__file__).resolve().parents[3]

ALLOWED = {
    "RECEIVED": {"ASSIGNED", "FILLING", "FILLING_PAUSE", "TRANSPORTING", "SHIPPED", "PARTIAL",
                 "HELD", "CANCELLED"},
    "ASSIGNED": {"FILLING", "FILLING_PAUSE", "TRANSPORTING", "SHIPPED", "PARTIAL", "HELD",
                 "CANCELLED", "RECEIVED"},
    "FILLING": {"FILLING_PAUSE", "TRANSPORTING", "SHIPPED", "PARTIAL", "HELD", "CANCELLED",
                "RECEIVED"},
    "FILLING_PAUSE": {"FILLING", "TRANSPORTING", "SHIPPED", "PARTIAL", "HELD", "CANCELLED",
                      "RECEIVED", "ASSIGNED"},
    "TRANSPORTING": {"SHIPPED", "PARTIAL", "HELD"},
    "HELD": {"SHIPPED", "PARTIAL", "RECEIVED", "ASSIGNED", "FILLING", "FILLING_PAUSE",
             "TRANSPORTING", "CANCELLED"},
    "SHIPPED": set(), "PARTIAL": set(), "CANCELLED": set(),
}


@pytest.mark.parametrize("cur", sorted(ALLOWED))
@pytest.mark.parametrize("new", sorted(ALLOWED))
def test_transition_table(cur, new):
    assert is_allowed(cur, new) == (cur == new or new in ALLOWED[cur])


@pytest.mark.parametrize("trips, expected", [
    (["SHIPPED", "CANCELLED"], "PARTIAL"),          # 규칙 1
    (["RECEIVED", "RECEIVED"], "RECEIVED"),         # 규칙 2
    (["HELD", "TRANSPORTING"], "HELD"),             # 규칙 3
    (["SHIPPED", "RECEIVED"], "ASSIGNED"),          # 규칙 4: 시작한 주문의 남은 접수됨은 배정됨
    (["TRANSPORTING", "FILLING"], "FILLING"),       # 규칙 4: 가장 늦은 단계
    (["TRANSPORTING"], "TRANSPORTING"),             # 운반 건 하나는 그대로
])
def test_order_summary(trips, expected):
    assert order_summary(trips) == expected


def test_trip_reasons_match_db_check():
    sql = (REPO / "design/db/order_db_extra.sql").read_text(encoding="utf-8")
    block = sql.split("ck_status_history_reason")[1].split("ck_status_history_actor")[0]
    assert TRIP_REASONS == set(re.findall(r"'([A-Z_]+)'", block))


# ---- 표 밖 조건(rejection) ----
@pytest.mark.parametrize("reason, ok", [("OPERATOR_ABORT", True), ("", False), ("NOTHING_TO_FILL", False)])
def test_rejection_held_to_cancelled_needs_operator_abort(reason, ok):
    assert rejection("HELD", "CANCELLED", reason, "") == ("" if ok else "NOT_ALLOWED")


@pytest.mark.parametrize("robot, ok", [("", True), ("pode1", False)])
def test_rejection_held_to_filling_pause_needs_no_robot(robot, ok):
    assert rejection("HELD", "FILLING_PAUSE", "ARM_FAULT", robot) == ("" if ok else "NOT_ALLOWED")


@pytest.mark.parametrize("prev, new, reason, robot", [
    ("FILLING", "CANCELLED", "OPERATOR_ABORT", "pode1"),
    ("FILLING", "CANCELLED", "NOTHING_TO_FILL", "pode1"),
    ("FILLING", "FILLING_PAUSE", "ARM_FAULT", ""),
    ("FILLING_PAUSE", "FILLING_PAUSE", "RECOGNITION_ERROR", ""),
    ("HELD", "ASSIGNED", "", "pode1"), ("HELD", "FILLING", "", "pode1"),
    ("HELD", "TRANSPORTING", "", "pode1"), ("HELD", "PARTIAL", "OPERATOR_ABORT", "pode1"),
])
def test_rejection_keeps_normal_reports(prev, new, reason, robot):
    assert rejection(prev, new, reason, robot) == ""


def test_rejection_follows_the_table_first():
    assert rejection("SHIPPED", "FILLING", "", "pode1") == "NOT_ALLOWED"


@pytest.mark.parametrize("cur_robot, ok", [("", True), ("r1", False)])
def test_rejection_filling_pause_to_assigned_needs_empty_current_robot(cur_robot, ok):
    # 재배정 대기에서 접수됨 · 배정됨이 합쳐진 보고(C-03 R1)
    assert rejection("FILLING_PAUSE", "ASSIGNED", "", "r2", cur_robot=cur_robot) == \
        ("" if ok else "NOT_ALLOWED")
