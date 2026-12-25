"""eta_expected_wait: 로봇이 조각 중간에 서 있는 동안에만 관제 ETA에 예상 기다림을 더한다.

- 사람에 막힘: person_wait_s에서 서 있은 시간을 뺀 만큼. 물체에 막힘: 막힘 판정(blocked_mark_s)까지 남은 시간.
- 종류를 모르면 서 있은 시간만큼(STAND_MIN_S 넘게 서 있을 때부터).
- 끄면 ETA는 그대로다. 끊김 때 base 끝 시간(_hold_base)에는 더하지 않는다.
"""
from __future__ import annotations

from dataclasses import replace

import pytest
from fleet_core.common.params import DEFAULT_PARAMS, load_params
from fleet_core.traffic.zone.stand_wait import STAND_MIN_S, STAND_MOVE_M
from test_zone_clean_plan import PODE1_AT, _aisle_meeting

BLOCKED, MOVING = "BLOCKED", "MOVING"


def scene(**changed):
    w = _aisle_meeting(**{"eta_expected_wait": True, **changed})
    return w, w.t._robots["pode1"]


def stay(w, seconds, state=MOVING, kind=None, at=PODE1_AT, yaw=0.0, dt=0.1):
    """pode1이 at에 seconds 동안 서서 보고한다."""
    obstacle = None if kind is None else (at[0], at[1] + 0.2, kind)
    for _ in range(round(seconds / dt)):
        w.now += dt
        w.t.on_robot_state("pode1", *at, yaw, state, 0.0, obstacle)


def eta(w, m):
    return w.t._eta_left_s(m, m.route, 2)


def added(w, m):
    """켠 ETA - 같은 순간의 끈 ETA."""
    on = eta(w, m)
    keep, w.t.params = w.t.params, replace(w.t.params, eta_expected_wait=False)
    try:
        return on - eta(w, m)
    finally:
        w.t.params = keep


def test_the_switch_is_off_by_default_in_both_files():
    for path in (DEFAULT_PARAMS, DEFAULT_PARAMS.with_name("fleet_params_real.yaml")):
        params = load_params(path)
        assert params.eta_expected_wait is False
        assert params.person_wait_s == 3.0


def test_off_a_standing_robot_keeps_the_current_eta():
    w, m = scene(eta_expected_wait=False)
    stay(w, 0.1)
    before = eta(w, m)
    stay(w, 6.0)
    assert eta(w, m) == before


def test_an_unknown_stand_grows_the_eta_by_the_time_already_stood():
    w, m = scene()
    stay(w, 0.1)
    stay(w, 3.0)
    assert added(w, m) == pytest.approx(3.0)
    stay(w, 2.0, BLOCKED, "unknown")
    assert added(w, m) == pytest.approx(5.0)


def test_a_short_unknown_stand_adds_nothing():
    w, m = scene()
    stay(w, 0.1)
    stay(w, STAND_MIN_S - 0.2)
    assert added(w, m) == 0.0


def test_a_robot_kind_is_treated_as_unknown():
    w, m = scene()
    stay(w, 0.1)
    stay(w, 4.0, BLOCKED, "robot")
    assert added(w, m) == pytest.approx(4.0)


def test_a_person_adds_the_rest_of_the_person_wait():
    w, m = scene(person_wait_s=3.0)
    stay(w, 0.1)
    stay(w, 1.0, BLOCKED, "person")
    assert added(w, m) == pytest.approx(2.0)
    stay(w, 4.0, BLOCKED, "person")
    assert added(w, m) == 0.0


def test_an_object_adds_the_time_left_until_the_blocked_mark():
    w, m = scene()
    stay(w, 2.0)  # 서 있다가 나중에 BLOCKED: 막힘 시계는 처음 들은 BLOCKED부터다
    stay(w, 0.1, BLOCKED, "object")
    stay(w, 4.0, BLOCKED, "object")
    assert added(w, m) == pytest.approx(w.params.blocked_mark_s - 4.0)


def test_moving_again_drops_the_wait():
    w, m = scene()
    stay(w, 4.0)
    stay(w, 0.1, at=(PODE1_AT[0], PODE1_AT[1] + STAND_MOVE_M + 0.01))
    assert added(w, m) == 0.0


def test_a_creeping_or_turning_robot_does_not_stand():
    w, m = scene()
    for k in range(40):
        stay(w, 0.1, at=(PODE1_AT[0], PODE1_AT[1] + 0.01 * k))
    assert added(w, m) == 0.0
    for k in range(40):
        stay(w, 0.1, yaw=0.1 * k)
    assert added(w, m) == 0.0


def test_waiting_for_the_next_stretch_is_not_a_stand():
    w, m = scene()
    stay(w, 0.1)
    m.move_order.waiting = True
    stay(w, 5.0)
    assert added(w, m) == 0.0


def test_the_clock_starts_again_with_a_new_leg():
    w, m = scene()
    stay(w, 5.0)
    m.route.done, m.route.granted, m.move_order.given, m.move_order.done_seq = 2, 3, 2, 1
    assert w.t._eta_left_s(m, m.route, 3) == w.t._left_s(m, m.route, 3)


def test_the_comm_loss_hold_and_another_route_do_not_get_the_wait():
    w, m = scene()
    stay(w, 5.0)
    from fleet_core.traffic.zone.routes import Route
    other = Route(m.route.goal, list(m.route.edges), granted=2, sent=2)
    assert w.t._eta_left_s(m, other, 2) == w.t._left_s(m, other, 2)
    said = w.t._hold_base(m, w.now)
    until = m.base_until
    w2, m2 = scene(eta_expected_wait=False)
    stay(w2, 5.0)
    assert (w2.t._hold_base(m2, w2.now), m2.base_until) == (said, until)


@pytest.mark.parametrize("gap", ["localizing", "silent"])
def test_the_time_out_of_sight_is_not_a_stand(gap):
    w, m = scene()
    stay(w, 1.0)
    if gap == "localizing":
        stay(w, 5.0, "LOCALIZING")
    else:
        w.now += 5.0
    stay(w, 0.5)
    assert added(w, m) == 0.0
    stay(w, 2.0)
    assert added(w, m) == pytest.approx(2.4)
