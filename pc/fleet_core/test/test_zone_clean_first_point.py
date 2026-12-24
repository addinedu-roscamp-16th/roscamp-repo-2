"""clean_conflict_skip_start: "곁에 선 로봇" 검사에서 다리 첫 점(청소 로봇 자기 자리)을 빼고 멀어지는 다리인지로 본다.

장면(run1 517.7 s, results/2026-12-18/real1217_gz README 10.4): 운반 pode1이 P-2에 주차해 (0.427, 0.115)에 있고,
청소 로봇은 줄 시작으로 우회한 끝에 (0.505, 0.272)에 섰다. 둘 사이는 0.175 m로 clean_conflict_reach_m 0.18 안이다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.cleaning import LINE, LINES, _path_gap
from test_zone_cleaning import CLEANER_NAME, World

PARKED = (0.427, 0.115)  # P-2 (0.38, 0.103)에서 4.9 cm: 도착 허용치 안이라 주차로 본다
HERE = (0.505, 0.272)


def _scene(on: bool, here=HERE):
    """pode1이 P-2에 주차하고, 청소 로봇은 나가기를 끝내 here에 섰다(아직 줄을 고르지 않음)."""
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"},
              params=replace(load_params(), clean_skip_parked=True, clean_conflict_skip_start=on))
    w.step()
    out = w.moves()[-1]
    w.pos[CLEANER_NAME] = out.x, out.y
    w.report()
    w.finish(out.goal_id)
    w.pos["pode1"], w.pos[CLEANER_NAME] = PARKED, here
    w.report("pode1")
    w.report()
    return w


def _why(w, pts):
    """그 점들의 다리를 겹침 검사한다. 지도 지점은 빼서 다른 로봇 검사만 본다."""
    t = w.t
    leg = replace(t._leg(LINE, "probe", list(pts), None, 0), nodes=())
    return t._clean_conflict(t._robots[CLEANER_NAME], leg)


def _unit(a, b):
    d = math.dist(a, b)
    return (b[0] - a[0]) / d, (b[1] - a[1]) / d


def _at(o, u, r):
    return o[0] + u[0] * r, o[1] + u[1] * r


AWAY = _unit(PARKED, HERE)
SIDE = (-AWAY[1], AWAY[0])
START = math.dist(PARKED, HERE)
NEAR = "pode1 stands near"


def test_off_by_default():
    assert load_params().clean_conflict_skip_start is False


def test_the_scene_starts_inside_reach():
    assert START < load_params().clean_conflict_reach_m


def test_off_a_leg_leaving_from_inside_reach_is_refused():
    w = _scene(False)
    assert _why(w, [HERE, _at(HERE, AWAY, 0.30)]) == NEAR


def test_on_a_leg_moving_away_passes():
    w = _scene(True)
    assert _why(w, [HERE, _at(HERE, AWAY, 0.30)]) == ""
    # 옆으로 비스듬히 나가도 처음보다 다가가지 않으면 통과
    slant = _unit((0, 0), (AWAY[0] + SIDE[0], AWAY[1] + SIDE[1]))
    assert _why(w, [HERE, _at(HERE, slant, 0.30)]) == ""


def test_on_a_leg_closing_in_is_refused():
    w = _scene(True)
    assert _why(w, [HERE, _at(PARKED, AWAY, 0.12)]) == NEAR
    # 1 mm 넘게 다가가는 꺾임도 막는다
    assert _why(w, [HERE, _at(PARKED, SIDE, START - 0.003), _at(PARKED, SIDE, 0.40)]) == NEAR


def test_on_a_leg_passing_alongside_is_refused():
    w = _scene(True)
    out = _at(PARKED, _unit((0, 0), (AWAY[0] + SIDE[0], AWAY[1] + SIDE[1])), 0.26)
    back = _at(PARKED, SIDE, 0.179)
    pts = [HERE, _at(PARKED, AWAY, 0.24), out, back, _at(back, SIDE, 0.3)]
    assert _path_gap(PARKED, pts) >= START - 1e-3  # 처음보다 다가가지는 않는다
    assert _why(w, pts) == NEAR  # 나간 뒤 다시 0.18 m 안으로 들어온다


def test_on_a_leg_staying_inside_reach_too_long_is_refused():
    w = _scene(True)
    reach = w.params.clean_conflict_reach_m
    r = (START + reach) / 2
    a0 = math.atan2(AWAY[1], AWAY[0])
    arc = [_at(PARKED, (math.cos(a0 + i * 0.1), math.sin(a0 + i * 0.1)), r) for i in range(1, 30)]
    pts = [HERE, *arc, _at(arc[-1], _unit(PARKED, arc[-1]), 0.3)]
    assert _path_gap(PARKED, pts) >= START - 1e-3
    assert _why(w, pts) == NEAR  # clean_yield_band_m 안에 나가지 않는다


@pytest.mark.parametrize("gap", [0.19, 0.25])
def test_a_start_outside_reach_is_the_same_on_and_off(gap):
    here = _at(PARKED, AWAY, gap)
    legs = [[here, _at(here, AWAY, 0.3)],
            [here, _at(PARKED, AWAY, 0.12)],
            [here, _at(PARKED, SIDE, 0.17), _at(PARKED, SIDE, 0.5)],
            [here, _at(here, SIDE, 0.4)]]
    off, on = _scene(False, here), _scene(True, here)
    assert [_why(off, p) for p in legs] == [_why(on, p) for p in legs]
    assert {_why(off, p) for p in legs} == {"", NEAR}


def test_run1_scene_off_skips_every_line_on_sends_one():
    off = _scene(False)
    off.step()
    skipped = off.events("CLEAN_LINE_SKIPPED")
    assert skipped and all("pode1 stands near (pode1 is parked)" in e.detail for e in skipped)
    assert not [e for e in off.events("CLEAN_SENT") if e.detail.startswith("line ")]

    on = _scene(True)
    on.step()
    assert not on.events("CLEAN_LINE_SKIPPED")
    (sent,) = [e for e in on.events("CLEAN_SENT") if e.detail.startswith("line ")]
    assert on.job.stage == LINES and on.job.leg.points[0] == pytest.approx(HERE)
    assert _path_gap(PARKED, on.job.leg.points) >= START - 1e-3
