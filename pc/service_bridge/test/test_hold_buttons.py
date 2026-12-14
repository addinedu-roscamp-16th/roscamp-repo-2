"""설계 5-1 표 (떨어진 보류의 버튼). 웹 admin/state.js holdButtons와 같은 사례 파일을 읽는다."""
import json
import pathlib

import pytest

from service_bridge.core.hold_buttons import HOLD_COMMANDS, HoldView, hold_buttons

CASES = pathlib.Path(__file__).parents[1] / "service_bridge/web/static/test/hold_buttons_cases.json"


@pytest.mark.parametrize("c", json.loads(CASES.read_text(encoding="utf-8")))
def test_cases_follow_the_table(c):
    v = HoldView(c["status"], c["hold_reason"], c["held_from"], c["revived"], c["placed"])
    want = tuple(c["buttons"]) if c["buttons"] is not None else None
    assert hold_buttons(v) == want


def test_view_of_event_data_sums_placed():
    data = {"status": "HELD", "hold_reason": None, "held_from": "FILLING", "revived": True,
            "items": [{"qty_placed": 1}, {"qty_placed": 2}]}
    assert HoldView.of(data).placed == 3


def test_hold_commands():
    assert HOLD_COMMANDS == ("force_ship", "requeue_trip", "force_partial")
