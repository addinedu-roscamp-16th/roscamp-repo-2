"""비킬 자리 후보를 거르는 띠 줄이기 · 여유 0(12-18, results/2026-12-18/clean_fixes).

real1217 Gazebo 판에서 비킬 자리 찾기가 "비킬 곳이 없다"로 끝났다(README 10.1 B · C). 후보는 운반 로봇의 남은 길
전체에서 띠 반폭 + clean_yield_margin_m 밖이어야 했다.
clean_yield_band_ahead: 후보를 거르는 띠를 곧 지날 앞 띠(_band_ahead)로 줄인다.
clean_yield_margin_zero: 후보를 거를 때 여유를 0으로 본다.
길 검사(앞 띠 가로지름 · 상대 곁 지남 · 다른 로봇 · 공유 구역 · 쥔 지점 · 물체)는 둘 다 그대로다.
"""
from __future__ import annotations

import math
from itertools import pairwise

import pytest
from fleet_core.common.params import load_params
from fleet_core.fleet_map.geometry import segments_cross
from fleet_core.traffic.zone.cleaning import _path_gap
from test_zone_clean_plan import _aisle_meeting, _robots

BAND_AHEAD, MARGIN_ZERO = "clean_yield_band_ahead", "clean_yield_margin_zero"


def _scene(fast=False, **switches):
    """곧은 띠: pode1 (0.958, 0.575) → (0.64, 0.24) → (1.66, 0.15) → W. 앞 띠는 (1.176, 0.193)에서 끝난다."""
    w = _aisle_meeting(from_plan=False, clean_yield_fast=fast, **switches)
    c, pode1 = _robots(w)
    band = w.t._clean_band(pode1, full=True)
    return w, c, pode1, band, w.t._band_ahead(band)


def _passed_band_sieve(monkeypatch, w):
    """띠 · 다른 로봇 거르기를 넘은 후보 전부(다음 검사에서 모두 버려 시도 수 상한에 걸리지 않게 한다)."""
    seen = []

    def spy(spot, reach):
        seen.append(spot)
        return True

    monkeypatch.setattr(w.t, "_beside_unheld_node", spy)
    assert w.t._clean_yield_leg(*_robots(w)) is None
    return seen


def test_both_are_off_by_default():
    p = load_params()
    assert getattr(p, BAND_AHEAD) is False and getattr(p, MARGIN_ZERO) is False


def test_off_sieves_with_the_whole_band_and_the_margin(monkeypatch):
    w, _, _, band, _ = _scene()
    keep = w.t._band_reach() + w.params.clean_yield_margin_m
    seen = _passed_band_sieve(monkeypatch, w)
    assert seen and min(_path_gap(q, band) for q in seen) > keep
    # 걸러진 후보도 있다(띠 위 칸)
    grid = w.t._clean_plan.grid
    js, iz = w.t._clean_plan.free.nonzero()
    near = [(float(grid.xs[i]), float(grid.ys[j])) for j, i in zip(js, iz, strict=True)]
    assert any(_path_gap(q, band) <= keep for q in near)


def test_off_gives_the_same_place_as_before():
    for fast in (False, True):
        w, c, pode1, _, _ = _scene(fast)
        same, _, _, _, _ = _scene(fast, **{BAND_AHEAD: False, MARGIN_ZERO: False})
        assert w.t._clean_yield_leg(c, pode1).points == same.t._clean_yield_leg(*_robots(same)).points


def test_band_ahead_lets_places_beside_the_far_band_through_but_not_beside_the_band_ahead(monkeypatch):
    w, _, _, band, ahead = _scene(**{BAND_AHEAD: True})
    reach, keep = w.t._band_reach(), w.t._band_reach() + w.params.clean_yield_margin_m
    seen = _passed_band_sieve(monkeypatch, w)
    # 앞 띠 밖이지만 남은 길(앞 띠 뒤의 (1.66, 0.15) 쪽) 위에 있는 후보가 넘는다
    assert any(_path_gap(q, band) <= reach for q in seen)
    # 앞 띠 안 후보는 여전히 막힌다
    assert min(_path_gap(q, ahead) for q in seen) > keep


def test_margin_zero_lets_places_inside_the_margin_through_but_not_inside_the_band(monkeypatch):
    w, _, _, band, _ = _scene(**{MARGIN_ZERO: True})
    reach, keep = w.t._band_reach(), w.t._band_reach() + w.params.clean_yield_margin_m
    seen = _passed_band_sieve(monkeypatch, w)
    assert any(reach < _path_gap(q, band) <= keep for q in seen)
    assert min(_path_gap(q, band) for q in seen) > reach


@pytest.mark.parametrize("switches", [{BAND_AHEAD: True}, {MARGIN_ZERO: True}, {BAND_AHEAD: True, MARGIN_ZERO: True}])
@pytest.mark.parametrize("fast", [False, True])
def test_chosen_way_keeps_the_way_checks(switches, fast):
    w, c, pode1, band, ahead = _scene(fast, **switches)
    leg = w.t._clean_yield_leg(c, pode1)
    assert leg is not None
    keep = w.t._band_reach() + (0.0 if switches.get(MARGIN_ZERO) else w.params.clean_yield_margin_m)
    assert _path_gap(leg.points[-1], ahead if switches.get(BAND_AHEAD) else band) > keep
    # 앞 띠를 가로지르지 않고, 운반 로봇 곁을 몸 폭 안으로 지나지 않는다
    assert not any(segments_cross(a, b, p, q) for a, b in pairwise(leg.points) for p, q in pairwise(ahead))
    pos = (pode1.x, pode1.y)
    assert _path_gap(pos, leg.points) >= min(2 * w.params.footprint_radius_m, math.dist((c.x, c.y), pos)) - 1e-6


@pytest.mark.parametrize("switches", [{}, {MARGIN_ZERO: True}, {BAND_AHEAD: True, MARGIN_ZERO: True}])
def test_crossing_behind_passes_and_crossing_ahead_is_still_refused(switches):
    """띠는 운반 로봇의 지금 자리에서 시작하므로 지난 쪽(뒤)을 가로지르는 것은 끔에서도 막지 않는다.
    켜도 앞 띠 가로지름은 막는다."""
    w, c, pode1, _, ahead = _scene(**switches)
    w.t._clean_plan.clear = lambda checked: True  # 청소 격자 길 검사는 이 시험의 대상이 아니다
    here, pos = (c.x, c.y), (pode1.x, pode1.y)
    to = ahead[1]
    back = (2 * pos[0] - to[0], 2 * pos[1] - to[1])  # 지나온 쪽으로 늘인 선
    behind = [here, (1.25, 0.60), (1.15, 0.85)]
    assert any(segments_cross(a, b, pos, back) for a, b in pairwise(behind))
    assert w.t._yield_way_leg(c, pode1, behind, behind, ahead, []) is not None
    across = [here, (0.85, 0.30), (0.70, 0.45)]
    assert any(segments_cross(a, b, p, q) for a, b in pairwise(across) for p, q in pairwise(ahead))
    assert w.t._yield_way_leg(c, pode1, across, across, ahead, []) is None
