"""clean_route_legs(켬): 경로 다리를 달리는 청소 로봇에도 운반 로봇의 놓기 · 막힘 · 근접 정체 규칙이 걸린다.

교통 층만 v7 지도로 세우고 보고 · 결과를 손으로 넣는다(test_zone_cleaning의 World).
"""
from __future__ import annotations

from dataclasses import replace

from fleet_core.common.commands import CancelCmd, EventOut, MoveOrderCmd
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.cleaning import BACK
from fleet_core.traffic.zone.robots import Goal
from test_zone_cleaning import CLEANER_NAME, World

EAST = (1.30, 0.30)  # 진열대 남쪽 길, 집 칸 입구(E-1)에서 먼 자리


def _routed(starts=None):
    """줄을 다 쓴 청소 로봇을 EAST에 세우고 집 다리(경로 다리)를 보내게 한다."""
    w = World(starts=starts, params=replace(load_params(), clean_route_legs=True))
    job, m = w.job, w.t._robots[CLEANER_NAME]
    w.to_line()
    w.t._cancel_goal(m)
    job.goal_id, job.leg = None, None
    job.queue, job.waiting, job.stage = [], [], BACK
    w.pos[CLEANER_NAME] = EAST
    w.state[CLEANER_NAME] = "MOVING"
    w.step()
    orders = _orders(w)
    assert orders and m.goal is not None and m.goal.id == orders[-1].goal_id
    return w, m, orders[-1]


def _orders(w):
    return [o for o in w.out if isinstance(o, MoveOrderCmd) and o.robot == CLEANER_NAME]


def _codes(w, robot=CLEANER_NAME):
    return [o.code for o in w.out if isinstance(o, EventOut) and o.robot == robot]


def _cancelled(w, goal_id):
    return any(isinstance(o, CancelCmd) and o.robot == CLEANER_NAME and o.goal_id == goal_id
               for o in w.out)


def test_a_route_leg_gives_back_a_zone_it_has_left():
    # v7의 공유 구역은 HALL 하나라 경로 밖 구역 하나를 손으로 쥐여 둔다(운반 로봇의 _release_behind 규칙)
    w, m, _ = _routed()
    t = w.t
    assert t.grants.force(CLEANER_NAME, ["WORK_DOCK"], [])
    # 거둔 뒤 자리 잡는 시간(arrival_settle_s)이 지나고 연속 확인 수만큼 본다
    for _ in range(round(t.params.arrival_settle_s / 0.1) + t.params.release_confirm_samples + 1):
        w.step()
    assert "WORK_DOCK" not in t.grants.held_by(CLEANER_NAME)
    assert t._clean_plan.floor in t.grants.held_by(CLEANER_NAME)


def test_a_cancelled_route_leg_leaves_no_zone_but_the_floor():
    w, m, order = _routed()
    t = w.t
    assert t.grants.force(CLEANER_NAME, ["WORK_DOCK"], [])
    w.state[CLEANER_NAME] = "IDLE"
    t.on_move_result(CLEANER_NAME, order.goal_id, False, "NAV_ABORTED", 0)
    w.out += t.take_output()
    # 다시 보낼 때(move_retry_wait_s 뒤) 남은 쥠을 정리하고 길을 새로 짠다
    for _ in range(round((t.params.move_retry_wait_s + 0.5) / 0.1)):
        w.step()
        if len(_orders(w)) > 1:
            break
    assert len(_orders(w)) == 2
    assert t.grants.held_by(CLEANER_NAME) == (t._clean_plan.floor,)


def test_a_route_leg_blocked_without_a_result_is_marked_and_planned_again():
    w, m, order = _routed()
    w.state[CLEANER_NAME] = "BLOCKED"
    for _ in range(round((w.params.blocked_mark_s + 1.0) / 0.1)):
        w.step()
    assert _cancelled(w, order.goal_id)
    assert "ZONE_MARKED_BLOCKED" in _codes(w) and "REROUTE" in _codes(w)
    again = _orders(w)[-1]
    assert again.goal_id != order.goal_id


def test_near_a_stuck_transport_the_route_leg_yields_and_waits():
    w, m, order = _routed(starts={CLEANER_NAME: "P-1", "pode1": "P-2"})
    t = w.t
    other = t._robots["pode1"]
    # 운반 로봇은 Nav2 goal을 받은 채 청소 로봇 곁에 서 있다
    w.pos["pode1"] = (EAST[0] - 0.2, EAST[1])
    other.goal = Goal("move", 900, 0, "E-3", "nav_goal")
    for _ in range(round((w.params.near_stuck_s + 0.5) / 0.1)):
        w.step()
    assert _cancelled(w, order.goal_id)
    # 운반 로봇끼리의 서기(HALL_YIELD)가 아니라 청소 쪽 비키기(_clean_make_way)가 맡는다
    assert "HALL_YIELD" not in _codes(w)
    sent = len(_orders(w))
    for _ in range(round((w.params.near_stuck_s - 1.0) / 0.1)):
        w.step()
    assert len(_orders(w)) == sent


def _settled(w):
    """거둔 뒤 자리 잡는 시간과 연속 확인 수만큼의 걸음 수."""
    return round(w.params.arrival_settle_s / 0.1) + w.params.release_confirm_samples + 1


def test_a_route_leg_stopped_gives_back_its_zones_while_standing():
    w, m, order = _routed()
    t = w.t
    assert t.grants.force(CLEANER_NAME, ["WORK_DOCK"], [])
    t.on_run_mode("STOP")
    w.out += t.take_output()
    w.state[CLEANER_NAME] = "IDLE"
    for _ in range(_settled(w)):
        w.step()
    assert _cancelled(w, order.goal_id) and len(_orders(w)) == 1
    assert t.grants.held_by(CLEANER_NAME) == (t._clean_plan.floor,)


def test_a_failed_route_leg_gives_back_its_zones_before_it_is_sent_again():
    w, m, order = _routed()
    t = w.t
    assert t.grants.force(CLEANER_NAME, ["WORK_DOCK"], [])
    w.state[CLEANER_NAME] = "IDLE"
    t.on_move_result(CLEANER_NAME, order.goal_id, False, "NAV_ABORTED", 0)
    w.out += t.take_output()
    assert _settled(w) * 0.1 < w.params.move_retry_wait_s
    for _ in range(_settled(w)):
        w.step()
    assert len(_orders(w)) == 1
    assert t.grants.held_by(CLEANER_NAME) == (t._clean_plan.floor,)


def test_a_route_leg_keeps_a_zone_within_zone_clear_m():
    # 놓는 거리는 운반 로봇과 같다: zone_clear_m이 있으면 그 거리 안의 구역은 쥔 채 둔다
    w, m, order = _routed()
    t = w.t
    near = t.site.distance_to_zone(*EAST, "WORK_DOCK") + 0.5
    t.params = w.params = replace(t.params, zone_clear_m=near)
    assert t.grants.force(CLEANER_NAME, ["WORK_DOCK"], [])
    w.state[CLEANER_NAME] = "IDLE"
    t.on_move_result(CLEANER_NAME, order.goal_id, False, "NAV_ABORTED", 0)
    w.out += t.take_output()
    for _ in range(round((t.params.move_retry_wait_s + 0.5) / 0.1)):
        w.step()
        if len(_orders(w)) > 1:
            break
    assert len(_orders(w)) == 2
    assert "WORK_DOCK" in t.grants.held_by(CLEANER_NAME)


def test_going_home_after_a_long_meeting_waits_out_the_yield():
    # 만남 한도를 넘겨 집으로 가는 갈래도 비켜 선 동안(yield_until)은 경로를 다시 보내지 않는다
    w, m, order = _routed(starts={CLEANER_NAME: "P-1", "pode1": "P-2"})
    t, job = w.t, w.job
    other = t._robots["pode1"]
    w.pos["pode1"] = (EAST[0] - 0.2, EAST[1])
    w.step()
    job.yield_for, job.yield_since = "pode1", w.now - w.params.clean_yield_wait_s - 1.0
    t._clean_make_way(m, other, "test")
    w.out += t.take_output()
    assert _cancelled(w, order.goal_id)
    assert len(_orders(w)) == 1 and m.goal is None
    until = m.avoid.yield_until
    while w.now < until - 0.05:
        w.step()
        assert len(_orders(w)) == 1
