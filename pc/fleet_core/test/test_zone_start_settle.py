"""start_settle_s: 관제를 켠 뒤 자세 보고가 한동안 끊기지 않은 로봇부터 첫 goal을 받는다.

12-23 실물 3 · 4단계: 관제를 켜는 순간 로봇 보드 CPU가 튀어 자세가 끊겼고, 그때 보낸 청소 로봇의 첫 이동이
NAV_ABORTED로 끝났다(results/2026-12-23/real_1223/result.md 3.3).
"""
from __future__ import annotations

from dataclasses import replace

import pytest
from fleet_core.common.commands import EventOut, MoveCmd
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.progress import START_SETTLE_MAX_S
from test_zone_cleaning import CLEANER_NAME, World


def _world(settle):
    return World({CLEANER_NAME: "P-1", "pode1": "P-2"}, replace(load_params(), start_settle_s=settle))


def _run(w, seconds, every=2, state="IDLE"):
    """0.1 s 차례, every 차례마다 보고. 보낸 청소 goal의 첫 시각을 돌려준다(없으면 None)."""
    w.state[CLEANER_NAME] = state
    for n in range(round(seconds / 0.1)):
        w.now += 0.1
        if n % every == 0:
            for name in w.starts:
                w.report(name)
        w.out += w.t.tick()
        if any(isinstance(o, MoveCmd) and o.robot == CLEANER_NAME for o in w.out):
            return w.now
    return None


def _codes(w):
    return [o.code for o in w.out if isinstance(o, EventOut) and o.robot == CLEANER_NAME]


def test_off_by_default_sends_at_once():
    assert load_params().start_settle_s == 0.0
    w = _world(0.0)
    assert _run(w, 2.0) <= 0.3 and "START_SETTLE" not in _codes(w)


def test_the_first_goal_waits_for_steady_poses():
    w = _world(5.0)
    at = _run(w, 10.0)
    assert 5.0 <= at <= 5.5 and _codes(w).count("START_SETTLE") == 1


@pytest.mark.parametrize("how", ["gap", "localizing"])
def test_a_break_starts_the_count_again(how):
    w = _world(5.0)
    assert _run(w, 3.0) is None
    if how == "gap":
        w.now += 0.9  # 보고가 0.9 s 끊겼다
    else:
        assert _run(w, 0.4, state="LOCALIZING") is None
    broke = w.now
    at = _run(w, 10.0)
    assert at is not None and at >= broke + 4.8


def test_it_does_not_wait_for_ever():
    """끊김이 계속돼도 상한이 지나면 알리고 보낸다."""
    w = _world(5.0)
    at = _run(w, START_SETTLE_MAX_S + 5.0, every=8)  # 0.8 s마다 보고: 늘 끊긴 것으로 센다
    assert at is not None and START_SETTLE_MAX_S - 0.1 <= at <= START_SETTLE_MAX_S + 1.0
    assert "START_NOT_STEADY" in _codes(w)


def test_it_looks_only_once():
    """첫 goal 뒤의 끊김에는 다시 기다리지 않는다."""
    w = _world(5.0)
    assert _run(w, 10.0) is not None
    w.now += 2.0
    for name in w.starts:
        w.report(name)
    assert not w.t._robots[CLEANER_NAME].start.waits


@pytest.mark.parametrize("bad", [-1.0, float("nan")])
def test_bad_values_are_refused(bad):
    with pytest.raises(ValueError, match="start_settle_s"):
        replace(load_params(), start_settle_s=bad)
