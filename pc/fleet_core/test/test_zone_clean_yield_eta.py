"""clean_yield_eta_s: 청소 로봇은 운반 로봇이 만날 자리에 이 시간 안에 올 때만 비킨다(0이면 끔)."""
from __future__ import annotations

from dataclasses import replace

import pytest
from fleet_core.common.params import load_params
from test_zone_clean_yield import AT_Q1, _at_q1
from test_zone_cleaning import CLEANER_NAME


def scene(limit_s, pode1_at="E-3"):
    w = _at_q1(pode1_at)
    w.t.params = w.params = replace(w.params, clean_yield_eta_s=limit_s)
    return w


def test_off_by_default():
    assert load_params().clean_yield_eta_s == 0.0


@pytest.mark.parametrize("limit_s, yields", [(0.0, True), (5.0, False), (10.0, True)])
def test_the_cleaner_on_the_way_yields_only_when_the_transport_comes_soon(limit_s, yields):
    w = scene(limit_s)
    eta = w.t.eta_to_point("pode1", *AT_Q1, w.params.clean_conflict_reach_m)
    assert 5.0 < eta < 10.0
    w.step()
    assert bool(w.events("CLEAN_YIELD")) is yields


def test_it_decides_to_make_way_once_the_transport_comes_within_the_limit():
    w = scene(8.0)
    w.step()
    assert not w.events("CLEAN_YIELD")
    x, y = w.pos["pode1"]
    w.pos["pode1"] = (x + 0.08, y)
    w.step()
    # 이 막다른 자리에서는 늦게 정하면 비킬 곳이 없어 집으로 간다
    assert w.events("CLEAN_YIELD") or "cannot yield to pode1" in w.events("CLEAN_HOME")[0].detail


def test_a_transport_that_waits_for_a_held_node_is_always_yielded_to():
    w = scene(0.1, "Q2")
    other, why = w.t._clean_meeting(w.t._robots[CLEANER_NAME], w.job)
    assert other.name == "pode1" and "waits for" in why


def test_an_unknown_eta_means_yield_as_before(monkeypatch):
    w = scene(5.0)
    monkeypatch.setattr(w.t, "eta_to_point", lambda *a: None)
    w.step()
    assert w.events("CLEAN_YIELD")
