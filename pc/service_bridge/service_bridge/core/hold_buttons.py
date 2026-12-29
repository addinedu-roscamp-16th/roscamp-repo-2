"""떨어진 보류의 관리 명령 표 (C-01 설계 5-1).

웹 `admin/state.js` `holdButtons`와 같은 표다. 사례 파일 `web/static/test/hold_buttons_cases.json`을
두 시험(파이썬 · 화면)이 함께 읽어 같음을 지킨다. ROS · DB에 기대지 않는다.

떨어진 보류 = status가 HELD이고 revived이거나 hold_reason이 ROBOT_FAULT 또는 ESTOP.
ESTOP 보류는 치움 · 격리와 같은 줄(5-2), 담은 수는 확정 placed(0이면 [강제 출고 처리]를 보이지 않음, Q6 12-17).
담은 수 = 품목 qty_placed 합(브리지는 uncertain을 모름, 주문 코어가 다시 보고 ORDER_STATE로 거절).
운반 중이던 건은 팔 작업이 끝나 uncertain이 없으므로 담은 수로 가른다: 1 이상이면 출고, 0이면 되돌림
(주문 코어는 담은 것 0의 force_ship을 거절하고 requeue_trip은 받음, 12-11).
치움 · 격리(ROBOT_FAULT) 보류의 담은 수 0은 팔이 쥔 상품(uncertain)에 따라 둘 중 하나만 받히므로 둘 다 보인다.
"""
from dataclasses import dataclass

HOLD_COMMANDS = ("force_ship", "requeue_trip", "force_partial")


@dataclass(frozen=True)
class HoldView:
    status: str
    hold_reason: str | None
    held_from: str | None
    revived: bool
    placed: int

    @staticmethod
    def of(data: dict) -> "HoldView":
        """trip_event_data(DB 함수) 결과에서 만든다."""
        return HoldView(data["status"], data.get("hold_reason"), data.get("held_from"),
                        bool(data.get("revived")),
                        sum(i["qty_placed"] for i in data.get("items") or []))


def hold_buttons(v: HoldView) -> tuple[str, ...] | None:
    """받을 수 있는 명령(force_ship 먼저). 떨어진 보류가 아니면 None(검사하지 않음)."""
    if v.status != "HELD" or not (v.revived or v.hold_reason in ("ROBOT_FAULT", "ESTOP")):
        return None
    if v.held_from == "TRANSPORTING":
        return ("force_ship",) if v.placed else ("requeue_trip",)
    out = []
    if v.hold_reason == "ROBOT_FAULT" or (v.hold_reason == "ESTOP" and v.placed):
        out.append("force_ship")
    out.append("requeue_trip" if v.placed == 0 else "force_partial")
    return tuple(out)
