"""비상정지 교통 층(ES-09, TT-120 Task 4).

막음(set_estop_hold) 동안 새 goal(이동 · 물러나기 · 도킹 · 주차 · order 늘리기)은 0이고 새 호출도 받지 않는다.
정지(stop=True)는 goal만 거두고 길 · 단계 · 목적지 · 점유 · 호출은 둔다(통신 끊김과 같은 꼴). 풂 뒤 바구니 확인
대기가 아닌 Pode는 남은 길을 이어 가고, 확인 대기 Pode는 제자리에서 판단을 기다렸다가 받은 길 끝 노드까지 간 뒤
대기 자리 · 주차로 새로 짠다. 사유 ESTOP 결과와 정지에 걸린 Dock 실패는 실패 · 재시도 · 격리로 세지 않는다.
"""
from __future__ import annotations

from dataclasses import replace

import pytest
from fleet_core.common.commands import (
    CancelCmd,
    DockCmd,
    MoveCmd,
    MoveOrderCmd,
    RetreatCmd,
)
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.controller import ZoneTraffic
from test_mode_wait import TROUBLE
from test_zone_clean_home_dock import HomeDockWorld, _turning, to_back, to_bay
from test_zone_clean_route_legs import _routed
from test_zone_cleaning import CLEANER_NAME, World, _blocked
from test_zone_move_orders import ON, orders, waiting_at_the_queue_spot
from test_zone_result_lost import isolations, lose, reports, sent_once
from test_zone_silent import LIMIT, quiet_goal
from test_zone_standby import world_with_a_busy_line
from test_zone_yard_retreat import blocked_toward_work
from zone_harness import Harness

GOALS = (MoveCmd, MoveOrderCmd, RetreatCmd, DockCmd)
GOING = ("TO_WORK", "TO_OUTBOUND", "TO_PARK", "DOCKING")


# ---- 도우미 ----

def troubles(world, robot=""):
    return [c for c in world.codes(robot) if c in TROUBLE]


def flush(world):
    """교통 층이 쌓은 출력(취소 명령 등)을 바로 로봇에 닿게 한다."""
    for item in world.traffic.take_output():
        world._apply(item)


def stop(world):
    world.traffic.set_estop_hold(True, stop=True)
    flush(world)


def release(world):
    world.traffic.set_estop_hold(False)
    flush(world)


def robot(world, name):
    return world.traffic._robots[name]


def live_goal(world, name, kinds=GOALS):
    """실제 활성 goal id: 교통 층의 goal이 그 로봇에 마지막으로 나간 goal 명령과 같다."""
    m = robot(world, name)
    assert m.goal is not None, f"{name} has no goal"
    assert m.goal.id == world.sent(kinds, name)[-1].goal_id
    return m.goal.id


def eligible(world, name):
    return world.traffic._robot_info(robot(world, name), False).eligible


def snapshot(world, name):
    m = robot(world, name)
    route = m.route
    edges = None if route is None else [(e.a, e.b) for e in route.edges]
    done = None if route is None else route.done
    return (m.phase, m.dest, edges, done, m.docking_to, tuple(world.traffic.grants.held_by(name)),
            m.called, m.dispatch)


def max_goalless_s(world, name, seconds, until=None):
    """seconds 동안 돌리며 이동 단계에서 goal 없이 이어진 가장 긴 시간(초)."""
    longest = run = 0.0
    for _ in range(round(seconds / 0.1)):
        world.step()
        m = robot(world, name)
        if m.goal is None and m.phase in GOING:
            run += 0.1
            longest = max(longest, run)
        else:
            run = 0.0
        if until is not None and until():
            break
    return longest


# ---- RQ-F11 U ①: 정지는 goal만 거둔다 ----

def three_moving():
    world = Harness()
    world.step()
    calls = {name: world.call(station, name)
             for name, station in (("pode1", "WORK"), ("pode2", "OUTBOUND"), ("pode3", "OUTBOUND"))}
    assert world.run_until(lambda: all(robot(world, n).goal is not None for n in calls), 20.0)
    return world, calls


def test_estop_cancels_three_moving_robots():
    world, calls = three_moving()
    ids = {name: live_goal(world, name) for name in calls}
    assert {robot(world, n).phase for n in calls} <= {"TO_WORK", "TO_OUTBOUND"}
    before = {name: snapshot(world, name) for name in calls}
    stop(world)
    cancelled = {c.robot: c.goal_id for c in world.sent(CancelCmd)}
    assert {name: cancelled.get(name) for name in calls} == ids
    for name in calls:
        m = robot(world, name)
        assert m.goal is None and m.estop_stopped
        after = snapshot(world, name)
        assert after[:3] == before[name][:3], "phase, destination and route stay"
        assert after[4:] == before[name][4:], "dock, zones, call and dispatch stay"
    stopped = {name: snapshot(world, name) for name in calls}
    sent = len(world.sent(GOALS))
    world.run(5.0)
    assert len(world.sent(GOALS)) == sent, "no new goal while stopped"
    assert {name: snapshot(world, name) for name in calls} == stopped, "nothing moves on"
    assert not any(eligible(world, n) for n in calls)
    for name, goal_id in ids.items():
        world.traffic.on_move_result(name, goal_id, False, "ESTOP")
    world.run(1.0)
    assert troubles(world) == []


# ---- Critical 3: 풂 뒤 이어 감 / 확인 대기는 제자리 ----

def three_cases():
    """A(pode1)는 빈 바구니로 작업대에 가는 중, B(pode2)는 출고대로 가는 중, C(pode3)는 출고대에서 Dock 중."""
    world = Harness()
    world.step()
    c_call = world.call("OUTBOUND", "pode3")
    b_call = world.call("OUTBOUND", "pode2")
    assert world.run_until(lambda: world.sent(DockCmd, "pode3"), 30.0)
    a_call = world.call("WORK", "pode1")
    assert world.run_until(lambda: robot(world, "pode1").goal is not None
                           and world.bots["pode1"].x != world.site.node_pose("P-1")[0], 2.0)
    assert robot(world, "pode3").phase == "DOCKING"
    live_goal(world, "pode3", DockCmd)
    assert robot(world, "pode2").phase == "TO_OUTBOUND"
    live_goal(world, "pode2")
    assert robot(world, "pode1").phase == "TO_WORK"
    live_goal(world, "pode1")
    return world, a_call, b_call, c_call


def judged(world, name, judge):
    """바구니 확인 대기를 끝낸다: 바구니 확인(표시만 끔) 또는 [치움] → [다시 투입](Robot을 새로 만든다)."""
    if judge == "basket_check":
        world.traffic.set_basket_check(name, False)
        return
    m = robot(world, name)
    assert m.goal is None and m.base_until <= world.now, "it stands: the remove is not refused"
    assert world.traffic.confirm_clear(name, list(world.traffic.grants.held_by(name)), "test")
    assert not m.estop_stopped, "the remove drops the way, so the mark goes too"
    assert world.traffic.reinstate(name)


@pytest.mark.parametrize("judge", ["basket_check", "clear_reinstate"])
def test_estop_release_resumes_or_waits(judge):
    world, a_call, b_call, c_call = three_cases()
    a = robot(world, "pode1")
    a_route, a_left = a.route, a.route.nodes_left()
    stop(world)
    world.run(1.0)
    world.traffic.set_basket_check("pode2", True)
    world.traffic.set_basket_check("pode3", True)
    sent = {n: len(world.sent(GOALS, n)) for n in ("pode1", "pode2", "pode3")}
    release(world)
    # (B · C) 이름을 댄 출고 호출은 ESTOP으로 한 번 끝나고, 제자리에서 기다린다
    for name, call in (("pode2", b_call), ("pode3", c_call)):
        result = world.result_of(call)
        assert result is not None and (result.success, result.reason) == (False, "ESTOP")
        assert robot(world, name).dispatch is None and robot(world, name).estop_stopped
    # (A) 같은 길의 남은 부분을 이어 간다
    assert world.run_until(lambda: len(world.sent(GOALS, "pode1")) > sent["pode1"], 3.0)
    assert a.route is a_route and a.dest == "WORK"
    assert world.legs("pode1")[-1].target_id in a_left
    world.run(5.0)
    assert [len(world.sent(GOALS, n)) for n in ("pode2", "pode3")] == [sent["pode2"],
                                                                        sent["pode3"]]
    assert [r.goal_id for r in world.results].count(b_call) == 1
    assert [r.goal_id for r in world.results].count(c_call) == 1
    assert world.run_until(lambda: world.result_of(a_call) is not None, 120.0)
    assert world.result_of(a_call).success
    # (B · C) 판단이 끝나면 옛 출고대가 아니라 대기 자리 · 주차로
    legs = {n: len(world.legs(n)) for n in ("pode2", "pode3")}
    docks = {n: len(world.sent(DockCmd, n)) for n in ("pode2", "pode3")}
    for name in ("pode2", "pode3"):
        judged(world, name, judge)
        assert not robot(world, name).estop_stopped
    assert world.run_until(lambda: all(robot(world, n).phase == "PARKED"
                                       for n in ("pode2", "pode3")), 120.0)
    for name in ("pode2", "pode3"):
        assert world.legs(name)[legs[name]:], f"{name} got a new goal"
        assert "O" not in [leg.target_id for leg in world.legs(name)[legs[name]:]]
        assert world.sent(DockCmd, name)[docks[name]:] == [], "no Dock at the old station"
    assert troubles(world) == [] and not world.problems


def test_held_pode_raises_no_robot_idle():
    """정지 중 멈춘 Pode와 풂 뒤 바구니 확인 대기 Pode는 goal 없이 이동 단계에 서 있어도 ROBOT_IDLE을 남기지
    않는다(기다리는 까닭이 있다, 최종 리뷰 F2). 대조로 확인 대기가 아닌 pode1은 풂 뒤 이어 간다."""
    world, *_ = three_cases()
    assert world.params.idle_watch_s > 0
    seen = len(world.events)
    stop(world)
    world.run(65.0)
    idle = [e.robot for e in world.events[seen:] if e.code == "ROBOT_IDLE"]
    assert idle == [], "stopped Podes"
    world.traffic.set_basket_check("pode2", True)
    world.traffic.set_basket_check("pode3", True)
    release(world)
    seen = len(world.events)
    world.run(65.0)
    assert [robot(world, n).estop_stopped for n in ("pode2", "pode3")] == [True, True]
    idle = [e.robot for e in world.events[seen:] if e.code == "ROBOT_IDLE"]
    assert idle == [], "basket-check Podes after the release"


def test_long_estop_raises_no_silent_stall():
    """60 s 넘는 정지: 달리던 · 도킹하던 Pode가 서 있어도 SILENT_STALL을 내지 않는다(비상정지로 선 것이 확실하다).
    풂 뒤 바구니 확인 대기 Pode도 판단 전까지 같다 (재검토 Minor, F2 뒤 드러남)."""
    world, *_ = three_cases()
    seen = len(world.events)
    stop(world)
    world.run(LIMIT + 5.0)
    world.traffic.set_basket_check("pode2", True)
    world.traffic.set_basket_check("pode3", True)
    release(world)
    world.run(LIMIT + 5.0)
    assert [robot(world, n).estop_stopped for n in ("pode2", "pode3")] == [True, True]
    assert [e.robot for e in world.events[seen:] if e.code == "SILENT_STALL"] == []


def test_a_stuck_pode_still_raises_silent_stall_after_the_stop():
    """대조: 정지 동안은 세지 않지만, 풂 뒤에도 goal을 쥔 채 나아가지 않는(붙잡히지 않은) Pode는 한 번 알린다."""
    world = quiet_goal()
    stop(world)
    world.run(LIMIT + 5.0)
    assert world.codes("pode2").count("SILENT_STALL") == 0
    release(world)
    assert not robot(world, "pode2").estop_stopped
    world.run(LIMIT + 2.0)
    assert world.codes("pode2").count("SILENT_STALL") == 1


# ---- 막음 동안 호출 배정을 건드리지 않음 · 이름을 댄 새 호출은 ESTOP ----

def test_estop_hold_keeps_an_open_call_answer():
    """열린 호출(이름 없음)에 응해 가던 Pode: 막음 동안 tick_pick이 배정 · called · 다음 목적지를 그대로 둔다."""
    world = Harness()
    world.step()
    world.call("WORK")
    assert world.run_until(lambda: any(robot(world, n).goal is not None
                                       and robot(world, n).phase == "TO_WORK"
                                       for n in ("pode1", "pode2", "pode3")), 10.0)
    name = next(n for n in ("pode1", "pode2", "pode3") if robot(world, n).phase == "TO_WORK")
    m = robot(world, name)
    assert m.called and m.dispatch is None
    live_goal(world, name)
    stop(world)
    before = (m.phase, m.dest, m.route, m.route.edges[:], m.called)
    world.run(5.0)
    assert (m.phase, m.dest, m.route, m.route.edges, m.called) == before


def test_estop_hold_refuses_a_named_dispatch():
    world = Harness()
    world.step()
    world.traffic.set_estop_hold(True)
    call = world.call("WORK", "pode1")
    world.step()
    result = world.result_of(call)
    assert result is not None and (result.success, result.reason) == (False, "ESTOP")
    assert robot(world, "pode1").dispatch is None and world.sent(GOALS) == []


# ---- 로봇이 ESTOP을 보고하지만 fleet 막음이 없을 때: 재시도 간격 · 멈춤 감시 ----

def test_estop_state_rejections_resend_once_per_retry_window():
    """세지 않고 잊은 goal도 move_retry_wait_s 뒤에 다시 보낸다(곧바로 다시 보내는 폭주 없음)."""
    world, call = sent_once(speed=0.12)
    m = robot(world, "pode2")
    live_goal(world, "pode2")
    reports(world, "pode2", "ESTOP")
    world.report()
    sent = len(world.sent(GOALS, "pode2"))
    for _ in range(20):
        if m.goal is not None:
            world.traffic.on_goal_rejected("pode2", m.goal.id)
        world.step()
    resent = len(world.sent(GOALS, "pode2")) - sent
    window = world.params.move_retry_wait_s
    assert resent <= 2.0 / window + 1 and troubles(world) == []


def test_estop_state_results_resend_once_per_retry_window():
    world, call = sent_once(speed=0.12)
    m = robot(world, "pode2")
    live_goal(world, "pode2")
    reports(world, "pode2", "ESTOP")
    world.report()
    sent = len(world.sent(GOALS, "pode2"))
    for _ in range(20):
        if m.goal is not None:
            world.traffic.on_move_result("pode2", m.goal.id, False, "ESTOP")
        world.step()
    resent = len(world.sent(GOALS, "pode2")) - sent
    assert resent <= 2.0 / world.params.move_retry_wait_s + 1 and troubles(world) == []


def test_a_goal_held_while_the_robot_reports_estop_is_not_stalled():
    world, call = sent_once(speed=0.0)
    goal_id = live_goal(world, "pode2")
    reports(world, "pode2", "ESTOP")
    world.run(world.params.stall_s + 3.0)
    assert robot(world, "pode2").goal.id == goal_id
    assert "GOAL_STALLED" not in world.codes("pode2") and troubles(world) == []


# ---- 회신 3 ②: 길을 못 짜는 자리에서 정지 ----

V7_SPOTS = {
    # 급행 차선 한가운데: W_X → O_X 사이, EXPRESS(lane) 구역, 노드 위가 아니다. 작업대 → 출고대 길
    "express": ({"pode1": "W"}, "OUTBOUND",
                lambda x, y: 0.9 < x < 1.5 and y > 0.85, False),
    # Q2 → Q1 원호 위: HALL(shared) 안이다. 지도상 _plannable은 참(SHARED 구역에서 길을 짤 수 있다)
    "arc": ({"pode1": "P-3"}, "WORK",
            lambda x, y: 1.70 < x < 1.80 and y < 0.23, True),
    # W 진입 길: Q1 → W, 아직 HALL 안. WORK_DOCK 구역에 들어서면 W에 닿은 것으로 보므로(허용 거리 안) 그 앞
    "w_entry": ({"pode1": "P-3"}, "WORK",
                lambda x, y: x > 1.835 and 0.31 < y < 0.38, True),
}


def stopped_at(spot):
    starts, station, where, _ = V7_SPOTS[spot]
    world = Harness(layout="v7", starts=starts)
    world.report()
    call = world.call(station, "pode1")
    bot = world.bots["pode1"]
    assert world.run_until(lambda: where(bot.x, bot.y), 60.0), spot
    live_goal(world, "pode1")
    stop(world)
    return world, call


@pytest.mark.parametrize("spot", sorted(V7_SPOTS))
def test_estop_mid_lane_resume(spot):
    """(가) 확인 대기 없이 풂 → 같은 목적지에 도착하고 이름을 댄 호출이 성공한다."""
    world, call = stopped_at(spot)
    m = robot(world, "pode1")
    assert world.traffic._plannable(m) is V7_SPOTS[spot][3]
    dest = m.dest
    world.run(3.0)
    release(world)
    assert max_goalless_s(world, "pode1", 120.0,
                          lambda: world.result_of(call) is not None) < 1.5
    assert world.result_of(call) is not None and world.result_of(call).success
    assert m.dest == dest and troubles(world) == [] and not world.problems


@pytest.mark.parametrize("spot", sorted(V7_SPOTS))
def test_estop_mid_lane_replan_after_basket_check(spot):
    """(나) 확인 대기 → 풂 → 판단 끝 → 받은 길 끝 노드까지 간 뒤 대기 자리 · 주차로 새로 짜 도착한다."""
    world, call = stopped_at(spot)
    m = robot(world, "pode1")
    granted_end = m.route.edges[m.route.granted - 1].b
    world.traffic.set_basket_check("pode1", True)
    release(world)
    result = world.result_of(call)
    assert result is not None and result.reason == "ESTOP"
    world.run(3.0)
    assert robot(world, "pode1").goal is None
    world.traffic.set_basket_check("pode1", False)
    assert m.phase == "TO_PARK"
    if not V7_SPOTS[spot][3]:
        assert m.route is not None and m.route.stale, "keeps the granted way to its end node"
    assert max_goalless_s(world, "pode1", 120.0, lambda: m.phase == "PARKED") < 1.5
    assert m.phase == "PARKED"
    targets = [leg.target_id for leg in world.legs("pode1")]
    if not V7_SPOTS[spot][3]:
        assert granted_end in targets
    assert troubles(world) == [] and not world.problems


# ---- 회신 3 ①: 긴 정지에도 경보 0 ----

ALARMS = ("GOAL_STALLED", "DEADLOCK_SEEN", "ROBOT_ISOLATED", "CLEAN_STUCK")


TRANSPORTS = ("pode1", "pode2", "pode4")


def driving(bot):
    """하네스 로봇이 받은 goal을 실제로 달리는 중이다(base 끝에서 기다리거나 선 것이 아님)."""
    run = bot.run
    return bot.cmd is not None or (run is not None and not run.waiting and not run.held
                                   and (run.current is not None or bool(run.queue)))


def busy_scene(world):
    """운반 Pode 셋이 모두 이동 단계이고 그 가운데 하나만 남이 쥔 구역을 기다리며(grants.waiting) 나머지 둘은
    실제로 달린다. 청소 로봇은 청소 goal을 달린다."""
    t = world.traffic
    waiting = [n for n in TRANSPORTS if t.grants.waiting().get(n)]
    moving = [n for n in TRANSPORTS if n not in waiting and t._robots[n].goal is not None
              and driving(world.bots[n])]
    return (len(waiting) == 1 and len(moving) == 2 and t._cleaners[CLEANER_NAME].goal_id is not None
            and all(t._robots[n].phase in ("TO_WORK", "TO_OUTBOUND", "TO_PARK") for n in TRANSPORTS))


def busy_world():
    """v7에 운반 Pode 셋과 청소 로봇 하나가 일한다(HALL은 셋까지라 pode4는 작업 도크에서 시작).
    pode1 · pode4는 출고대로, pode2는 작업대로 불려 한 대가 남이 쥔 구역을 기다리는 때까지 돌린다."""
    starts = {CLEANER_NAME: "P-1", "pode1": "P-2", "pode2": "P-3", "pode4": "W"}
    world = Harness(layout="v7", starts=starts, tick_order="zone")
    world.traffic = ZoneTraffic(world.site, world.params, list(starts), lambda: world.now,
                                cleaners=(CLEANER_NAME,))
    world.inputs = world.traffic
    world.report()
    world.call("OUTBOUND", "pode1")
    world.call("WORK", "pode2")
    world.call("OUTBOUND", "pode4")
    assert world.run_until(lambda: busy_scene(world), 40.0)
    t = world.traffic
    assert t.grants.waiting(), "one Pode waits for a zone another holds"
    for name in TRANSPORTS:
        if not t.grants.waiting().get(name):
            live_goal(world, name)
    assert t._cleaners[CLEANER_NAME].goal_id == robot(world, CLEANER_NAME).goal.id
    return world


def all_report(world, state):
    world._state = lambda bot: state


def alarms_after(world, seen):
    return [e.code for e in world.events[seen:] if e.code in ALARMS]


def test_long_estop_no_alarms():
    world = busy_world()
    marks, seen = set(world.traffic._blocked), len(world.events)
    stop(world)
    plain = world._state
    all_report(world, "ESTOP")
    world.run(65.0)
    world._state = plain
    release(world)
    world.run(5.0)
    assert alarms_after(world, seen) == []
    assert set(world.traffic._blocked) <= marks, "no new block marks"
    assert not any(robot(world, n).health.fault for n in world.bots)


def test_long_estop_while_backing_out_no_failure():
    """물러나기(HALL_YIELD) 중 60 s 넘는 정지: 정지가 물러나기 goal을 거두어도 기다림 한도(blocked_timeout_s)로
    GOAL_FAILED · 격리하지 않는다. 풂 때 물러나기 · 뒤 비기 기다림 시작 시각을 다시 재고, 물러나기를 마저 해
    작업대에 닿는다 (최종 리뷰 2 I-1, F3)."""
    world, call = blocked_toward_work(docked=False)
    assert world.run_until(lambda: world.retreats("pode1"), 200.0)
    m = robot(world, "pode1")
    assert m.avoid.retreat_to and m.avoid.retreat_since is not None
    m.avoid.behind_since = world.now  # 뒤가 비기를 기다리던 중이기도 했다고 둔다(다시 재는지만 본다)
    seen = len(world.events)
    stop(world)
    plain = world._state
    all_report(world, "ESTOP")
    world.run(world.params.blocked_timeout_s + 5.0)
    world._state = plain
    failed = [e.code for e in world.events[seen:]
              if e.robot == "pode1" and e.code in ("GOAL_FAILED", "ROBOT_ISOLATED")]
    assert failed == [] and not m.health.fault and m.estop_stopped
    release(world)
    assert (m.avoid.retreat_since, m.avoid.behind_since) == (world.now, world.now)
    m.avoid.behind_since = None
    assert world.run_until(lambda: world.result_of(call), 300.0)
    assert world.result_of(call).success and not world.problems
    assert "RETREAT_DONE" in world.codes("pode1")
    assert not [c for c in world.codes("pode1") if c in ("GOAL_FAILED", "ROBOT_ISOLATED")]


def test_backing_out_pode_in_basket_check_waits_for_the_decision():
    """물러나던 Pode는 쉬는 자리 밖이라 풂 때 바구니 확인 대기에 든다(노드 RELEASE). 판단이 풂 뒤 60 s를 넘겨도
    물러나기 기다림 한도로 GOAL_FAILED · 격리하지 않고, 판단 때부터 다시 잰다. 판단 뒤 물러나기를 마치고
    대기 자리로 간다 (재검토 I-1, F3b)."""
    world, call = blocked_toward_work(docked=False)
    assert world.run_until(lambda: world.retreats("pode1"), 200.0)
    m = robot(world, "pode1")
    assert m.avoid.retreat_to and m.avoid.retreat_since is not None
    seen = len(world.events)
    stop(world)
    world.run(10.0)
    world.traffic.set_basket_check("pode1", True)
    release(world)
    world.run(world.params.blocked_timeout_s + 30.0)
    failed = [e.code for e in world.events[seen:]
              if e.robot == "pode1" and e.code in ("GOAL_FAILED", "ROBOT_ISOLATED")]
    assert failed == [] and not m.health.fault and m.estop_stopped and m.basket_check
    world.traffic.set_basket_check("pode1", False)
    assert m.avoid.retreat_to and m.avoid.retreat_since == world.now
    assert world.run_until(lambda: m.phase == "PARKED", 300.0)
    assert "RETREAT_DONE" in world.codes("pode1") and not world.problems
    assert not [c for c in world.codes("pode1") if c in ("GOAL_FAILED", "ROBOT_ISOLATED")]


def test_without_estop_a_held_robot_does_raise_an_alarm(monkeypatch):
    """대조: 정지 없이 같은 차례에서 달리던 pode1의 속도를 0으로 하면(멈춰 서도 MOVING 보고) 경보가 난다."""
    world = busy_world()
    seen = len(world.events)
    frozen = next(n for n in TRANSPORTS if not world.traffic.grants.waiting().get(n))
    advance = world._advance
    monkeypatch.setattr(world, "_advance", lambda bot, speed: advance(
        bot, 0.0 if bot.name == frozen else speed))
    world.run(65.0)
    assert "GOAL_STALLED" in alarms_after(world, seen)


# ---- 회신 2: _held(m)가 mode_wait 자리를 모두 덮는다 ----

def _mode_wait(traffic, name):
    traffic.set_mode_wait(name, True)


def _estop_hold(traffic, name):
    traffic.set_estop_hold(True)


HOLDS = pytest.mark.parametrize("hold", [_mode_wait, _estop_hold])


@pytest.mark.parametrize("hold", [None, _mode_wait, _estop_hold])
def test_held_covers_to_parking(hold):
    """HALL(W_Q)에 goal 없이 선 TO_WORK Pode: 보류가 없으면 빈 주차 칸으로 비키고(대조), 보류면 goal 0."""
    world = Harness(starts={"pode1": "W_Q", "pode2": "P-2"})
    world.report()  # 지도에만 올린다(관제는 돌지 않아 goal이 없다)
    m = robot(world, "pode1")
    m.phase, m.dest = "TO_WORK", "WORK"
    assert m.goal is None
    world.traffic.take_output()
    if hold is not None:
        hold(world.traffic, "pode1")
    sent = world.traffic._to_parking(m, "WARN", "DEADLOCK_SEEN", "test")
    goals = [c for c in world.traffic.take_output() if isinstance(c, GOALS)]
    assert sent is (hold is None)
    assert bool(goals) is (hold is None)


@HOLDS
def test_held_covers_order_extension(hold):
    world, call = waiting_at_the_queue_spot()
    live_goal(world, "pode1")
    count = len(orders(world, "pode1"))
    hold(world.traffic, "pode1")
    world.traffic.on_release("pode2")
    world.run(20.0)
    assert len(orders(world, "pode1")) == count, "no order update while held"


@pytest.mark.parametrize("hold", [None, _mode_wait, _estop_hold])
def test_held_covers_leave_standby(hold, monkeypatch):
    """주차하러 가는 길(standby)에서 대기 자리를 다시 잡지 않는다. 대조(None)는 자리를 찾아본다."""
    world = world_with_a_busy_line()
    assert world.run_until(lambda: world.bots["pode3"].x >= 1.3, 60.0)
    world.traffic.on_release("pode1")
    world.step()
    m = robot(world, "pode1")
    assert world.run_until(lambda: m.goal is not None and m.goal.mode == "nav_goal", 30.0)
    assert m.route.standby and m.phase == "TO_WORK"
    live_goal(world, "pode1")
    looked = []
    monkeypatch.setattr(type(world.traffic), "_grab",
                        lambda self, m, spots, after: looked.append(m.name) or (None, None))
    if hold is not None:
        hold(world.traffic, "pode1")
    assert world.traffic._leave_standby(m) is False
    assert looked == ([] if hold is not None else ["pode1"])


@HOLDS
def test_held_covers_cleaning_goals(hold):
    w = World()
    hold(w.t, CLEANER_NAME)
    for _ in range(50):
        w.step()
    assert w.moves() == []


# ---- 결과 셈 제외 ----

def test_estop_result_before_hold_not_counted():
    world, call = sent_once(speed=0.12)
    m = robot(world, "pode2")
    goal_id = live_goal(world, "pode2")
    world.traffic.on_move_result("pode2", goal_id, False, "ESTOP")
    world.step()
    assert troubles(world) == [] and m.attempts == 0


def docking(name="pode1"):
    """name이 작업대에서 실제 Dock 중이다. 하네스가 결과를 내지 않게 Dock을 손에 쥔다."""
    world = Harness()
    world.step()
    world.call("WORK", name)
    assert world.run_until(lambda: world.sent(DockCmd, name), 60.0)
    goal_id = live_goal(world, name, DockCmd)
    world.bots[name].dock = None  # 결과는 시험이 낸다
    assert robot(world, name).phase == "DOCKING"
    return world, robot(world, name), goal_id


def fail_dock(world, name, goal_id):
    world.traffic.on_dock_result(name, goal_id, False)
    world.step()


def test_dock_failure_normal_counts():
    world, m, goal_id = docking()
    fail_dock(world, "pode1", goal_id)
    assert m.dock_tries == 1


def test_dock_failure_after_robot_estop_state_not_counted():
    world, m, goal_id = docking()
    reports(world, "pode1", "ESTOP")
    world.report()
    fail_dock(world, "pode1", goal_id)
    assert m.dock_tries == 0 and troubles(world) == []
    assert not isolations(world)


def test_dock_failure_during_hold_dropped():
    world, m, goal_id = docking()
    stop(world)
    fail_dock(world, "pode1", goal_id)
    assert m.dock_tries == 0 and troubles(world) == []


def test_dock_failure_after_release_not_counted():
    world, m, goal_id = docking()
    stop(world)
    release(world)
    world.traffic.on_dock_result("pode1", goal_id, False)
    world.run(3.0)
    assert m.dock_tries == 0 and troubles(world) == [] and not isolations(world)


def test_dock_failure_before_any_estop_sign_counts():
    """가설의 한계(설계 7장 규칙 6): Dock 실패가 로봇 상태 ESTOP과 fleet 막음보다 모두 먼저 오면 정지 근거가
    없어 DOCK_FAILED로 센다. 그 뒤에 온 ESTOP · 막음은 이미 센 수를 되돌리지 않는다."""
    world, m, goal_id = docking()
    fail_dock(world, "pode1", goal_id)
    assert m.dock_tries == 1
    reports(world, "pode1", "ESTOP")
    world.report()
    stop(world)
    world.run(1.0)
    assert m.dock_tries == 1


def _cleaner_move_result():
    w = World()
    k, a, b, line = w.to_line()
    assert w.job.goal_id == line.goal_id
    w.finish(line.goal_id, False, "ESTOP")
    assert w.job.goal_id is None and w.job.deferrals == {}
    assert not [e for e in w.out if getattr(e, "code", "").startswith("CLEAN_LINE")]


def _cleaner_home_dock(hold):
    w = HomeDockWorld()
    to_bay(w)
    dock = w.docks()[-1]
    if hold:
        w.t.set_estop_hold(True)
    else:
        w.state[CLEANER_NAME] = "ESTOP"
        w.report()
    w.dock_result(dock.goal_id, success=False)
    assert not w.events("CLEAN_HOME_DOCK_FAILED") and w.job.home_dock_fails == 0


def _cleaner_turn():
    w, m, job = _turning()
    assert w.t._clean_route(m, job) is True
    goal = m.goal.id
    assert job.home_turn_goal == goal and job.home_turns == 1
    w.t.on_move_result(CLEANER_NAME, goal, False, "ESTOP")
    w.out += w.t.take_output()
    assert job.home_turns == 0 and job.home_turn_goal is None and m.goal is None
    assert not w.events("GOAL_RETRY")


def _routed_cleaner():
    w, m, order = _routed()
    assert m.goal.id == order.goal_id
    w.t.on_move_result(CLEANER_NAME, order.goal_id, False, "ESTOP")
    w.out += w.t.take_output()
    w.step()
    assert not [e for e in w.out if getattr(e, "code", "") in TROUBLE]


def _update_pending(which):
    world, call = waiting_at_the_queue_spot()
    first = orders(world, "pode1")[-1]
    world.hold_answers = True
    world.traffic.on_release("pode2")
    assert world.run_until(lambda: len(orders(world, "pode1")) == 2, 30.0)
    update = orders(world, "pode1")[-1]
    m = robot(world, "pode1")
    assert m.move_order.before is not None and m.move_order.before[0] == first.goal_id
    assert m.goal.id == update.goal_id
    goal_id = first.goal_id if which == "old" else update.goal_id
    world.traffic.on_move_result("pode1", goal_id, False, "ESTOP", 0)
    world.step()
    codes = world.codes("pode1")
    assert "ORDER_UPDATE_REJECTED" not in codes and troubles(world, "pode1") == []


def _lost_then_hold():
    world, call = sent_once()
    lose(world, live_goal(world, "pode2"))
    world.step()
    world.traffic.set_estop_hold(True)
    world.run(world.params.robot_timeout_settle_s + 2.0)
    assert not isolations(world, "ROBOT_TIMEOUT")
    assert "GOAL_RESULT_LOST" not in world.codes("pode2")
    assert troubles(world) == []


def _rejected_in_estop_state():
    world, call = sent_once()
    goal_id = live_goal(world, "pode2")
    reports(world, "pode2", "ESTOP")
    world.report()
    world.traffic.on_goal_rejected("pode2", goal_id)
    world.step()
    assert troubles(world) == []


def _arrival_overdue_in_estop_state():
    world = Harness(params=replace(load_params(), use_order_model=False), speed=0.0)
    world.step()
    world.call("WORK", "pode2")
    world.step()
    goal_id = live_goal(world, "pode2", MoveCmd)
    world.bots["pode2"].cmd = None
    world.traffic.on_move_result("pode2", goal_id, True, "")  # 끝에서 먼 성공: 도착 보고를 기다린다
    assert robot(world, "pode2").arrival_by is not None
    reports(world, "pode2", "ESTOP")
    world.run(world.params.arrival_settle_s + 1.0)
    assert troubles(world) == [] and "NOT_AT_TARGET" not in str(world.log)


EXCLUSIONS = {
    "cleaner_move": _cleaner_move_result,
    "cleaner_home_dock_state": lambda: _cleaner_home_dock(False),
    "cleaner_home_dock_hold": lambda: _cleaner_home_dock(True),
    "cleaner_turn": _cleaner_turn,
    "routed_cleaner": _routed_cleaner,
    "update_old_goal": lambda: _update_pending("old"),
    "update_new_goal": lambda: _update_pending("new"),
    "lost_then_hold": _lost_then_hold,
    "rejected_in_estop_state": _rejected_in_estop_state,
    "arrival_overdue_in_estop_state": _arrival_overdue_in_estop_state,
}


@pytest.mark.parametrize("path", sorted(EXCLUSIONS))
def test_estop_exclusion_paths(path):
    EXCLUSIONS[path]()


# ---- 규칙 2: 값 모름(stop 없는 막음)은 새 goal 0, 하던 goal은 취소하지 않음 ----

def test_unknown_value_sends_no_goal():
    world = Harness()
    world.traffic.set_estop_hold(True)
    world.step()
    call = world.call("WORK")
    world.run(10.0)
    assert world.sent(GOALS) == [] and world.result_of(call) is None
    m = robot(world, "pode1")
    assert world.traffic._to_parking(m, "WARN", "DEADLOCK_SEEN", "test") is False
    world.traffic.set_estop_hold(False)
    assert world.run_until(lambda: world.sent(GOALS), 5.0)


def test_unknown_value_keeps_a_running_goal():
    world, call = sent_once(speed=0.12)
    goal_id = live_goal(world, "pode2")
    world.traffic.set_estop_hold(True)
    flush(world)
    world.run(1.0)
    assert goal_id not in [c.goal_id for c in world.sent(CancelCmd)]


def test_unknown_value_sends_no_cleaning_goal():
    w = World()
    w.t.set_estop_hold(True)
    for _ in range(50):
        w.step()
    assert w.moves() == []
    w.t.set_estop_hold(False)
    w.step()
    assert len(w.moves()) == 1


def test_unknown_value_sends_no_cleaner_detour():
    w = World()
    k, a, b, line = w.to_line()
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    seen = w.at(a, b, 0.25)
    w.t.set_estop_hold(True)
    _blocked(w, 5.0, obstacle=(*seen, "unknown"))
    assert not [o for o in w.out if isinstance(o, CancelCmd)]
    assert w.moves("nav_goal") == [] and not w.events("CLEAN_DETOUR")


def test_unknown_value_sends_no_cleaner_home_dock_or_back_leg():
    w = HomeDockWorld()
    back = to_back(w)
    w.t.set_estop_hold(True)
    w.pos[CLEANER_NAME] = (back.x, back.y)
    w.finish(back.goal_id)
    sent = len(w.moves()) + len(w.docks()) + len(w.retreats())
    for _ in range(30):
        w.step()
    assert len(w.moves()) + len(w.docks()) + len(w.retreats()) == sent
    w.t.set_estop_hold(False)
    w.step()
    assert w.docks()


# ---- 규칙 6: 로봇 상태 ESTOP ----

def test_estop_robot_not_eligible():
    world = Harness()
    world.step()
    assert eligible(world, "pode1")
    reports(world, "pode1", "ESTOP")
    world.step()
    assert not eligible(world, "pode1")
    world._state = Harness._state.__get__(world)
    world.step()
    assert eligible(world, "pode1")


def test_estop_state_progress_quiet():
    world, call = sent_once(speed=0.12)
    m = robot(world, "pode2")
    live_goal(world, "pode2")
    stop(world)
    reports(world, "pode2", "ESTOP")
    bot = world.bots["pode2"]
    done = m.route.done
    world.run(1.0)
    bot.x += 0.05  # 밀려서 자리가 바뀌어도 위치는 받는다
    world.run(60.0)
    assert m.x == pytest.approx(bot.x)
    assert m.route.done == done, "no tracking while it reports ESTOP"
    codes = world.codes("pode2")
    assert "GOAL_STALLED" not in codes and "BLOCKED_WAIT" not in codes


# ---- Q3: 정지 중 [치움] ----

def silent_with_base():
    world = Harness(params=ON, manager_inputs=True)
    world.step()
    world.call("WORK", "pode2")
    world.run(2.0)
    live_goal(world, "pode2")
    world.silent.add("pode2")
    assert world.run_until(lambda: world.view("pode2")["state"] == "COMM_LOST", 10.0)
    m = robot(world, "pode2")
    assert m.base_until > world.now
    stop(world)
    return world, m


@pytest.mark.parametrize("talks", [True, False])
def test_remove_during_estop_not_refused(talks, monkeypatch):
    """설계 12장 D-03 · 5-1의 가정 "정지 중 [치움]은 받음"(Q3 결정): 다시 이어져 ESTOP을 보고하면 서 있는 것이
    확실하므로 base_until을 지우고 받는다. 끊긴 채면 base 끝까지 갈 수 있어 clear_moving으로 거절한다."""
    world, m = silent_with_base()
    removed = []
    monkeypatch.setattr(world.manager.orchestrator, "on_robot_removed", removed.append)
    if talks:
        world.silent.discard("pode2")
        reports(world, "pode2", "ESTOP")
        world.run(1.0)
        assert m.base_until == 0.0
    held = list(world.traffic.grants.held_by("pode2"))
    released = world.manager.confirm_clear("pode2", held, "estop test")
    if talks:
        assert released is not None and removed == ["pode2"]
    else:
        assert released is None and world.traffic.clear_moving and removed == []


# ---- v0.4 P16: 청소 로봇 결과 잃음 ----

@pytest.mark.parametrize("estop", [True, False])
def test_cleaner_lost_during_estop_not_counted(estop):
    w = HomeDockWorld()
    to_bay(w)
    dock = w.docks()[-1]
    assert w.job.goal_id == dock.goal_id
    if estop:
        w.state[CLEANER_NAME] = "ESTOP"
        w.report()
    w.t.on_goal_lost(CLEANER_NAME, dock.goal_id)
    w.out += w.t.take_output()
    if estop:
        w.t.set_estop_hold(True, stop=True)
        w.out += w.t.take_output()
        assert not [e for e in w.out if getattr(e, "code", "").startswith("CLEAN_")
                    and e.code not in ("CLEAN_SENT", "CLEAN_LAP_START", "CLEAN_LINE_DONE")
                    and "WARN" == e.level]
        assert w.job.home_dock_fails == 0
    else:
        assert w.events("CLEAN_HOME_DOCK_FAILED") and w.job.home_dock_fails == 1
