"""경로 ETA(eta_from_plan), leg_left 끝 보정, 곧 비워질 출고 대기 자리 기다리기(queue_spot_wait).

- leg_left 끝 보정: nav_goal 조각은 다음 조각을 이미 보냈으면 끝 nav_pass_m 앞에서 끝났다고 알리고,
  아니면 끝에 서서 끝 방향으로 돈다. done_m · done_s는 그 순간까지의 거리 · 시간이다.
- eta_from_plan: 켜면 ETA(_eta_left_s: 차선 차례 · 주문 늘리기 · 대기 자리 기다리기)의
  nav_goal 첫 사슬 남은 거리를 보고받은 경로 길이로 잰다.
  끝 보정(nav_end_s)과 뒤 조각 시간은 지금 ETA와 같다. 끄면 지금 ETA(_left_s) 그대로다.
  끊김 때 base 끝 시간(_hold_base)은 늘 _left_s다.
- queue_spot_wait: W에서 출고로 갈 때 O_X를 지나가는 로봇이 곧 비우면 O_IN으로 돌지 않고 W에서
  기다렸다가 O_X를 잡는다. 오래 안 비면(상한) 지금 규칙으로 간다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest
from fleet_core.common.params import load_params
from fleet_core.fleet_map import FOLLOW_PATH, NAV_GOAL
from fleet_core.traffic.zone.routes import PASS, STOP, Route, eta_speed, nav_end_s
from test_zone_clean_plan import AISLE_PLAN, ORDER_ID, SEQ, _aisle_meeting
from zone_harness import Harness


def _leg(w):
    return next(leg for leg in w.t.leg_left() if leg.robot == "pode1")


def _given_next(w):
    """pode1이 다음 조각(Q2 -> Q1 follow_path)까지 받았다."""
    m = w.t._robots["pode1"]
    m.move_order.given, m.goal.edges, m.route.granted, m.route.sent = 2, 3, 3, 3
    return m


# ---- leg_left 끝 보정 ----
def test_a_nav_leg_that_ends_the_base_stands_and_turns_at_its_end():
    w = _aisle_meeting()
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    m, leg = w.t._robots["pode1"], _leg(w)
    turn = nav_end_s(w.params, w.site, m.route.edges, 2, m.x, m.y, m.yaw, STOP)
    assert turn > 0.0
    assert leg.end_s == pytest.approx(turn)
    assert leg.done_m == leg.left_m
    assert leg.done_s == pytest.approx(leg.eta_s + turn)


def test_a_nav_leg_with_the_next_leg_given_ends_nav_pass_m_before_its_end_point():
    w = _aisle_meeting()
    _given_next(w)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    leg, speed = _leg(w), eta_speed(w.params, NAV_GOAL)
    assert w.params.nav_pass_m > 0.0
    assert leg.end_s == pytest.approx(-w.params.nav_pass_m / speed)
    assert leg.done_m == pytest.approx(leg.left_m - w.params.nav_pass_m)
    assert leg.done_s == pytest.approx(leg.eta_s - w.params.nav_pass_m / speed)
    # 곧은 선이든 경로든 같은 보정이다
    w.now += w.params.clean_plan_max_age_s + 1.0
    leg = _leg(w)
    assert leg.source == "line"
    assert leg.done_m == pytest.approx(leg.straight_m - w.params.nav_pass_m)


def test_the_corrected_distance_and_time_never_go_below_zero():
    w = _aisle_meeting()
    m = _given_next(w)
    end = m.route.edges[1].points[-1]
    m.x, m.y = end[0], end[1] + 0.05  # 끝 점 0.05 m 앞(nav_pass_m 안)
    leg = _leg(w)
    assert leg.left_m < w.params.nav_pass_m
    assert leg.done_m == 0.0 and leg.done_s == 0.0


def test_a_follow_path_leg_has_no_end_correction():
    w = _aisle_meeting()
    m = w.t._robots["pode1"]
    m.route.done, m.move_order.done_seq, m.route.granted, m.move_order.given = 2, SEQ, 3, 2
    m.goal.edges = 3
    m.x, m.y = m.route.edges[2].points[4]
    leg = _leg(w)
    assert leg.mode == FOLLOW_PATH
    assert (leg.end_s, leg.done_m, leg.done_s) == (0.0, leg.left_m, leg.eta_s)


# ---- eta_from_plan ----
def _base_left_s(w, m, end, ending=PASS):
    return w.t._left_s(m, m.route, end, ending)


@pytest.mark.parametrize("end", [2, 4])
def test_off_the_eta_ignores_the_reported_path(end):
    w = _aisle_meeting(eta_from_plan=False)  # 기본은 켬
    m = w.t._robots["pode1"]
    before = w.t._eta_left_s(m, m.route, end)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    assert w.t._eta_left_s(m, m.route, end) == before == _base_left_s(w, m, end)


@pytest.mark.parametrize("end", [2, 4])
@pytest.mark.parametrize("ending", [PASS, STOP])
def test_on_the_eta_measures_the_first_nav_chain_along_the_reported_path(end, ending):
    w = _aisle_meeting(eta_from_plan=True)
    m = w.t._robots["pode1"]
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    leg, speed = _leg(w), eta_speed(w.params, NAV_GOAL)
    assert leg.source == "path" and leg.path_m > leg.straight_m + 0.1
    on, off = w.t._eta_left_s(m, m.route, end, ending), _base_left_s(w, m, end, ending)
    # 끝 보정과 뒤 조각 시간은 같고, 첫 사슬 거리만 곧은 선 대신 경로다
    assert on - off == pytest.approx((leg.path_m - leg.straight_m) / speed)


def test_on_without_a_usable_path_the_eta_is_the_current_one():
    w = _aisle_meeting(eta_from_plan=True)
    m = w.t._robots["pode1"]
    assert w.t._eta_left_s(m, m.route, 2) == _base_left_s(w, m, 2)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ + 1, AISLE_PLAN)  # 다른 조각의 경로
    assert w.t._eta_left_s(m, m.route, 2) == _base_left_s(w, m, 2)


def test_on_a_route_that_is_not_the_robots_own_keeps_the_current_eta():
    w = _aisle_meeting(eta_from_plan=True)
    m = w.t._robots["pode1"]
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    other = Route(m.route.goal, list(m.route.edges), granted=2, sent=2)
    assert w.t._eta_left_s(m, other, 2) == w.t._left_s(m, other, 2)


def test_on_the_eta_does_not_need_the_cleaner_band_flag():
    w = _aisle_meeting(from_plan=False, eta_from_plan=True)
    m = w.t._robots["pode1"]
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    assert w.t._nav_plan(m) is None
    assert w.t._eta_left_s(m, m.route, 2) > _base_left_s(w, m, 2)


def test_on_the_comm_loss_base_hold_keeps_the_current_eta():
    w = _aisle_meeting(eta_from_plan=True)
    m = w.t._robots["pode1"]
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    said = w.t._hold_base(m, w.now)
    left = w.t._left_s(m, m.route, m.route.granted, STOP)
    assert left < w.t._eta_left_s(m, m.route, m.route.granted, STOP)
    assert said.endswith(f"(about {left:.0f} s)")
    assert m.base_until == pytest.approx(w.now + left + w.params.comm_base_hold_extra_s)


# ---- queue_spot_wait: W에서 출고로 갈 때 O_X 기다리기 ----
def _express_pass(**changed):
    """pode1이 W_X에서 급행으로 O_X를 지나 빈 출고 O로 가고, 그 뒤 W에 선 pode2가 출고를 바란다."""
    params = replace(load_params(), **changed)
    w = Harness(layout="v7", starts={"pode1": "W_X", "pode2": "W", "pode3": "P-3"},
                params=params)
    w.report()
    first = w.call("OUTBOUND", "pode1")
    w.now += 0.05
    second = w.call("OUTBOUND", "pode2")
    assert w.run_until(lambda: w.result_of(first) is not None, 60.0), w.log[-10:]
    w.traffic.on_release("pode1")
    assert w.run_until(lambda: w.result_of(second) is not None, 60.0), w.log[-10:]
    assert w.result_of(first).success and w.result_of(second).success
    return w


def _targets(w, robot):
    return [c.target_id for c in w.legs(robot) if c.mode != "retreat"]


def _said(w, robot="pode2"):
    return [(e.code, e.detail) for e in w.events
            if e.code.startswith("QUEUE_SPOT") and e.robot == robot]


def test_off_a_robot_at_work_goes_round_by_the_hall_while_o_x_is_passed():
    w = _express_pass()
    assert _targets(w, "pode2") == ["M_E", "O_IN", "O"]
    assert _said(w) == []
    assert not w.problems


def test_on_a_robot_at_work_waits_for_o_x_to_be_passed_and_then_takes_it():
    w = _express_pass(queue_spot_wait=True)
    assert _targets(w, "pode2") == ["O_X", "O"]
    said = _said(w)
    assert [code for code, _ in said] == ["QUEUE_SPOT_WAIT", "QUEUE_SPOT_WAIT_END"]
    assert said[0][1].startswith("waits at W for O_X: pode1 passes it in ")
    assert said[1][1].startswith("O_X is free after ")
    waited = float(said[1][1].split()[-2])
    assert 0.0 < waited < w.params.queue_spot_wait_max_s
    # 기다리는 동안 pode2는 아무 이동도 받지 않았다(W에 서 있었다)
    assert not w.problems


def test_on_a_robot_that_will_not_pass_o_x_soon_is_not_waited_for():
    w = _express_pass(queue_spot_wait=True, queue_spot_soon_s=1.0)
    assert _targets(w, "pode2") == ["M_E", "O_IN", "O"]
    assert _said(w) == []


def test_on_the_wait_ends_at_the_limit_and_the_current_rule_takes_over():
    w = _express_pass(queue_spot_wait=True, queue_spot_wait_max_s=3.0)
    assert _targets(w, "pode2") == ["M_E", "O_IN", "O"]
    said = _said(w)
    assert [code for code, _ in said] == ["QUEUE_SPOT_WAIT", "QUEUE_SPOT_WAIT_END"]
    assert said[1][1].startswith("O_X is still held by pode1 after ")
    assert float(said[1][1].split()[-2]) == pytest.approx(3.0, abs=0.15)
    assert not w.problems


@pytest.mark.parametrize("on", [False, True])
def test_a_robot_that_will_stand_at_o_x_is_not_waited_for(on):
    """출고가 바빠 pode1이 O_X에 설 route면 곧 비워지지 않는다: 켜도 끈 것과 같다."""
    params = replace(load_params(), queue_spot_wait=on)
    w = Harness(layout="v7", starts={"pode1": "W_X", "pode2": "W", "pode3": "O"}, params=params)
    w.report()
    busy = w.call("OUTBOUND", "pode3")
    assert w.run_until(lambda: w.result_of(busy) is not None, 30.0), w.log[-10:]
    w.call("OUTBOUND", "pode1")
    w.now += 0.05
    w.call("OUTBOUND", "pode2")
    w.run(30.0)
    assert _targets(w, "pode1") == ["O_X"] and w.view("pode1")["node"] == "O_X"
    assert _targets(w, "pode2")[0] == "M_E", "round by the hall at once"
    assert _said(w) == []
    assert not w.problems


# ---- 기다림 시작 장면(주인 pode1이 급행으로 O_X를 지나가고 pode2가 W에서 기다림) ----
def _waiting_at_work(**changed):
    params = replace(load_params(), queue_spot_wait=True, **changed)
    w = Harness(layout="v7", starts={"pode1": "W_X", "pode2": "W", "pode3": "P-3"},
                params=params)
    w.report()
    w.call("OUTBOUND", "pode1")
    w.now += 0.05
    w.call("OUTBOUND", "pode2")
    assert w.run_until(lambda: "QUEUE_SPOT_WAIT" in w.codes("pode2"), 10.0), w.log[-10:]
    w.step()
    assert w.traffic._robots["pode2"].spot_wait is not None
    assert "QUEUE_SPOT_WAIT_END" not in w.codes("pode2")
    return w


def _ends(w, robot="pode2"):
    return [d for code, d in _said(w, robot) if code == "QUEUE_SPOT_WAIT_END"]


def test_the_wait_ends_at_once_when_the_holder_waits_for_what_the_waiter_holds():
    """주인이 기다리는 로봇이 쥔 W를 기다리면 순환이다: 바로 끝내고 지금 규칙으로 간다."""
    w = _waiting_at_work()
    t = w.traffic
    pode1 = t._robots["pode1"]
    t.grants.note_waiting("pode1", ["W"])
    pode1.watch.wait.since, pode1.watch.wait.key = w.now, ("W",)
    w.step()
    ends = _ends(w)
    assert len(ends) == 1 and ends[0].startswith("pode1 cannot move on after ")
    w.run(3.0)
    assert _targets(w, "pode2")[0] == "M_E"
    assert len(_ends(w)) == 1


def test_a_holder_that_waits_is_not_waited_for_from_the_start():
    params = replace(load_params(), queue_spot_wait=True)
    w = Harness(layout="v7", starts={"pode1": "W_X", "pode2": "W", "pode3": "P-3"},
                params=params)
    w.report()
    w.call("OUTBOUND", "pode1")
    assert w.run_until(lambda: w.traffic.grants.node_holder("O_X") == "pode1", 5.0)
    t = w.traffic
    pode1 = t._robots["pode1"]
    assert t._frees_in(pode1, "O_X") is not None
    pode1.watch.wait.since, pode1.watch.wait.key = w.now, ("W",)
    assert t._frees_in(pode1, "O_X") is None
    pode1.watch.wait.clear()
    t.grants.note_waiting("pode1", ["W"])
    assert t._frees_in(pode1, "O_X") is None


def test_the_wait_ends_with_a_reason_when_the_dock_frees_first():
    w = _waiting_at_work()
    t = w.traffic
    t._is_next = lambda m, station_id: m.name == "pode2" or type(t)._is_next(t, m, station_id)
    t._dock_free = lambda m, dock: m.name == "pode2" or type(t)._dock_free(t, m, dock)
    w.step()
    assert _ends(w) and _ends(w)[0].startswith("OUTBOUND dock is free after ")
    w.run(1.0)
    assert len(_ends(w)) == 1


def test_the_wait_ends_with_a_reason_when_the_robot_is_isolated():
    w = _waiting_at_work()
    t = w.traffic
    t._fail(t._robots["pode2"], "TEST_FAULT")
    w.step()
    ends = _ends(w)
    assert len(ends) == 1 and ends[0].startswith("robot is not available after ")
    w.run(1.0)
    assert len(_ends(w)) == 1


def test_the_wait_ends_with_a_reason_when_the_destination_changes():
    w = _waiting_at_work()
    t = w.traffic
    t._head_for(t._robots["pode2"], "TO_PARK", None)
    w.step()
    ends = _ends(w)
    assert len(ends) == 1 and ends[0].startswith("destination changed after ")
    w.run(1.0)
    assert len(_ends(w)) == 1


@pytest.mark.parametrize("changed", [{}, {"queue_spot_wait_max_s": 3.0}])
def test_every_wait_has_exactly_one_end(changed):
    w = _express_pass(queue_spot_wait=True, **changed)
    codes = [code for code, _ in _said(w)]
    assert codes.count("QUEUE_SPOT_WAIT") == codes.count("QUEUE_SPOT_WAIT_END") >= 1


def test_the_wait_ends_at_once_when_the_holder_stands_blocked():
    """주인이 앞에 막혀 BLOCKED를 보고하면(그 앞이 기다리는 로봇일 수 있다) 바로 끝낸다."""
    w = _waiting_at_work()
    bot = w.bots["pode1"]
    px, py = bot.points[0]
    w.obstacles.append((px, py, math.hypot(px - bot.x, py - bot.y) + 0.01))
    assert w.run_until(lambda: w.traffic._robots["pode1"].report.robot_state == "BLOCKED", 1.0)
    w.step()
    ends = _ends(w)
    assert len(ends) == 1 and ends[0].startswith("pode1 cannot move on after ")


def _holder_passing_o_x():
    params = replace(load_params(), queue_spot_wait=True)
    w = Harness(layout="v7", starts={"pode1": "W_X", "pode2": "W", "pode3": "P-3"},
                params=params)
    w.report()
    w.call("OUTBOUND", "pode1")
    assert w.run_until(lambda: w.traffic.grants.node_holder("O_X") == "pode1", 5.0)
    pode1 = w.traffic._robots["pode1"]
    assert w.traffic._frees_in(pode1, "O_X") is not None
    return w, pode1


@pytest.mark.parametrize("state", ["BLOCKED", "RECOVERING"])
def test_a_holder_that_reports_it_cannot_go_on_is_not_waited_for(state):
    w, pode1 = _holder_passing_o_x()
    pode1.report.robot_state = state
    assert w.traffic._frees_in(pode1, "O_X") is None


def test_a_holder_whose_earlier_order_waits_at_its_base_end_is_not_waited_for():
    """갱신 수락을 기다리는 동안 이전 주문이 base 끝에서 기다리면(mo.before의 끝 칸) 나아가지 못한다."""
    w, pode1 = _holder_passing_o_x()
    mo = pode1.move_order
    assert mo is not None and not mo.waiting
    mo.before = (pode1.goal.id, mo.cuts[0][2], False)
    assert w.traffic._frees_in(pode1, "O_X") is not None
    mo.before = (pode1.goal.id, mo.cuts[0][2], True)
    assert w.traffic._frees_in(pode1, "O_X") is None


def test_the_wait_ends_at_once_when_the_holders_earlier_order_waits_at_its_base_end():
    w = _waiting_at_work()
    pode1 = w.traffic._robots["pode1"]
    mo = pode1.move_order
    # 이전 goal(지금 goal보다 하나 앞)이 base 끝에서 기다리고 갱신 수락은 아직 안 닿았다
    w.hold_answers = True
    mo.before = (pode1.goal.id - 1, mo.cuts[0][2], True)
    w.step()
    ends = _ends(w)
    assert len(ends) == 1 and ends[0].startswith("pode1 cannot move on after ")
