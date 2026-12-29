"""관리자 화면 버튼 ↔ 주문 코어 (이음매 시험, 2026-12-11).

브리지 · 웹은 떨어진 보류의 버튼을 DB 이력(직전 상태 · 담은 수)으로 고르고(hold_buttons_cases.json),
주문 코어는 담은 수 + 팔이 쥔 상품(uncertain)만 보고 받거나 거절한다(orders/recovery.py
_detached_command). 두 쪽이 따로 바뀌어도 다음 둘이 늘 맞는지 본다.
  1. 막다른 보류가 없다: 보이는 버튼 가운데 주문 코어가 받는 것이 하나 이상 있다.
  2. 쓸모없는 버튼이 없다: 보이는 버튼마다 받히는 경우가 하나 이상 있다.
브리지는 uncertain을 모르므로, uncertain이 있을 수 있는 보류(치움 · 격리로 생긴, 운반 중이 아니던 건)는
0과 1을 모두 따진다.
"""
import json
from pathlib import Path

import pytest
from fleet_core.orders.recovery import _DetachedHold
from test_orders_fill_ship import make

ROOT = Path(__file__).parents[3]
CASES = ROOT / "pc/service_bridge/service_bridge/web/static/test/hold_buttons_cases.json"
ITEMS = {"A": 3}


def detached_cases():
    # buttons가 None이면 로봇에 묶인 보류이거나 보류가 아니라 주문 코어의 떨어진 보류가 아니다
    for c in json.loads(CASES.read_text(encoding="utf-8")):
        if c["buttons"] is not None:
            kept = "revived" if c["revived"] else "kept"
            yield pytest.param(c, id=f"{c['hold_reason']}-{c['held_from']}-{kept}-placed{c['placed']}")


def uncertain_options(case) -> tuple[int, ...]:
    # 되살린 보류는 DB 담은 수뿐이고, 운반 중이던 건은 팔 일이 끝나 쥔 상품이 없다
    if case["hold_reason"] == "ROBOT_FAULT" and not case["revived"] and case["held_from"] != "TRANSPORTING":
        return (0, 1)
    return (0,)


def accepted(command: str, placed: int, uncertain: int) -> bool:
    o = make()
    o._detached["T-1"] = _DetachedHold(
        "r1", "X", dict(ITEMS), {"A": placed} if placed else {}, {},
        {"A": uncertain} if uncertain else {})
    if command == "force_ship":
        return o.on_force_ship("T-1")[0]
    return o.on_trip_command(command, "T-1", {})[0]


CASE_PARAMS = list(detached_cases())


def test_the_case_file_has_detached_holds():
    assert len(CASE_PARAMS) >= 10


@pytest.mark.parametrize("case", CASE_PARAMS)
def test_some_shown_button_is_accepted(case):
    for u in uncertain_options(case):
        ok = [b for b in case["buttons"] if accepted(b, case["placed"], u)]
        assert ok, f"uncertain={u}: 보이는 버튼 {case['buttons']}을 주문 코어가 모두 거절"


@pytest.mark.parametrize("case", CASE_PARAMS)
def test_every_shown_button_is_accepted_in_some_case(case):
    for b in case["buttons"]:
        assert any(accepted(b, case["placed"], u) for u in uncertain_options(case)), \
            f"{b}: 어느 경우에도 주문 코어가 받지 않는 버튼"
