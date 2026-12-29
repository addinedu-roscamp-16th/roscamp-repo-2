"""clean_home_meet: 청소 로봇이 집으로 가는 다리(피난 · 경로 다리)에서도 만남 검사를 하고, 만나면 선다.

12-18 Gazebo box3_1 198.7 s 접촉: 청소 로봇이 "비킬 곳이 없다"며 집으로 가는 동안 만남 검사가 꺼져 있었다
(test/real1217-gz-2026-12-18 README 10.7). 교통 층만 v7 지도로 세우고 보고 · 결과를 손으로 넣는다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest
from fleet_core.common.commands import CancelCmd, EventOut, MoveOrderCmd
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.cleaning import BACK, LINES
from fleet_core.traffic.zone.robots import Dispatch, Goal
from test_zone_cleaning import CLEANER_NAME, World

EAST = (1.30, 0.30)  # 진열대 남쪽 길, 집 칸 입구에서 먼 자리(test_zone_clean_route_legs와 같음)


def _drive(m, t, goal_id=999, end=""):
    m.goal = Goal("move", goal_id, 0, end, "nav_goal")
    m.phase, m.dest, m.dispatch = "TO_WORK", t._work, Dispatch(77, t._work)


def _home_stops(w, robot="pode1"):
    return [o for o in w.out if isinstance(o, EventOut) and o.robot == CLEANER_NAME and o.code == "CLEAN_YIELD"
            and o.detail.startswith(f"stops for {robot} on the way home")]


def _plain_home(on, **changed):
    """줄 위의 청소 로봇이 pode1을 피해 집으로 간다(경로 다리 끔: 청소 다리 goal). pode1은 0.40 m에서 달린다."""
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"}, replace(load_params(), clean_home_meet=on, **changed))
    k, a, b, line = w.to_line()
    t, job = w.t, w.job
    c, m = t._robots[CLEANER_NAME], t._robots["pode1"]
    here = w.at(a, b, 0.1)
    w.pos[CLEANER_NAME] = here
    w.step()
    assert t._clean_go_home(c, job, "test", "pode1") and job.goal_id is not None and job.homing
    _drive(m, t)
    sign = 1.0 if here[1] < 0.4 else -1.0
    w.pos["pode1"] = (here[0], here[1] + sign * 0.40)
    w.step()
    return w, here, sign


def _routed_home(on, more=(), **changed):
    """EAST에서 경로 다리로 집에 가는 청소 로봇(피난). pode1은 아직 멀리 있다. more: 더 둘 (로봇, 지점)."""
    w = World({CLEANER_NAME: "P-1", "pode1": "P-2", **dict(more)},
              replace(load_params(), clean_route_legs=True, clean_home_meet=on, **changed))
    job, c = w.job, w.t._robots[CLEANER_NAME]
    w.to_line()
    w.t._cancel_goal(c)
    job.goal_id, job.leg = None, None
    job.queue, job.waiting, job.stage = [], [], BACK
    job.homing, job.escape_from = True, "pode1"
    w.pos[CLEANER_NAME] = EAST
    w.state[CLEANER_NAME] = "MOVING"
    w.step()
    orders = [o for o in w.out if isinstance(o, MoveOrderCmd) and o.robot == CLEANER_NAME]
    assert orders and c.goal is not None and c.goal.id == orders[-1].goal_id
    return w, c, orders[-1]


def test_home_meet_is_off_by_default():
    assert load_params().clean_home_meet is False


@pytest.mark.parametrize("on", [False, True])
def test_a_transport_closing_in_on_the_plain_way_home(on):
    """off: 집으로 가는 다리는 만남 검사를 건너뛰고 계속 간다(지금 동작). on: 서고 까닭을 남긴다."""
    w, here, sign = _plain_home(on)
    goal = w.job.goal_id
    w.out.clear()
    w.pos["pode1"] = (here[0], here[1] + sign * 0.28)
    w.step()
    cancelled = any(isinstance(o, CancelCmd) and o.robot == CLEANER_NAME and o.goal_id == goal for o in w.out)
    if on:
        stops = _home_stops(w)
        assert stops and "closes in" in stops[0].detail and cancelled
        assert w.job.goal_id is None and w.job.homing and w.job.stage == BACK
    else:
        assert not _home_stops(w) and not cancelled and w.job.goal_id == goal


@pytest.mark.parametrize("on", [False, True])
def test_a_transport_meeting_a_routed_way_home(on):
    """경로 다리(실물 설정)에서는 지금 만남 검사가 아예 돌지 않는다. on: 경로를 거두고 선다."""
    w, c, order = _routed_home(on)
    t = w.t
    _drive(t._robots["pode1"], t, end="E-3")
    w.out.clear()
    w.pos["pode1"] = (EAST[0] + 0.40, EAST[1])
    w.step()
    cancelled = any(isinstance(o, CancelCmd) and o.robot == CLEANER_NAME and o.goal_id == order.goal_id
                    for o in w.out)
    if on:
        assert _home_stops(w) and cancelled and c.goal is None and c.route is None
        assert w.job.homing and w.job.stage == BACK
    else:
        assert not _home_stops(w) and not cancelled and c.goal is not None


def test_on_waits_while_met_and_goes_home_when_the_meeting_ends():
    """만나는 동안 집 다리를 다시 보내지 않는다(그 로봇 길 위면 비키기 다리는 보낸다). 만남이 끝나면 집으로 간다."""
    w, here, sign = _plain_home(True)
    t, job = w.t, w.job
    gap = 0.28
    w.pos["pode1"] = (here[0], here[1] + sign * gap)
    w.step()
    assert _home_stops(w) and job.goal_id is None
    sent = len(w.moves())
    for _ in range(5):  # 계속 다가온다
        gap -= 0.01
        w.pos["pode1"] = (here[0], here[1] + sign * gap)
        w.step()
    assert all(o.target_id == "clean_yield" for o in w.moves()[sent:]) and len(_home_stops(w)) == 1
    t._robots["pode1"].goal = None  # 상대가 섰고 멀리 갔다
    w.pos["pode1"] = (here[0], here[1] + sign * 1.0)
    if job.goal_id is not None:  # 비키기 다리를 마친다
        w.pos[CLEANER_NAME] = job.leg.points[-1]
        w.step()
        w.finish(job.goal_id)
    for _ in range(3):
        w.step()
    back = [o for o in w.moves()[sent:] if o.target_id != "clean_yield"]
    assert back and job.goal_id is not None and job.homing and job.leg.kind == "back"


def test_on_goes_on_home_after_waiting_clean_yield_wait_s(monkeypatch):
    """같은 로봇 때문에 clean_yield_wait_s 넘게 서 있으면 끔처럼 다시 집으로 가고, 이 집 가기에서는 그 로봇에 다시 서지 않는다."""
    w, c, order = _routed_home(True)
    t, p = w.t, w.params
    other = t._robots["pode1"]
    monkeypatch.setattr(t, "_clean_meeting",
                        lambda m, job, skip=(), **kw: (None, "") if other.name in skip else (other, "test meeting"))
    monkeypatch.setattr(t, "_clean_yield_on_the_way_home", lambda *a: False)
    w.out.clear()
    w.step()
    assert len(_home_stops(w)) == 1 and c.goal is None
    orders = lambda: [o for o in w.out if isinstance(o, MoveOrderCmd) and o.robot == CLEANER_NAME]  # noqa: E731
    start = w.now
    while w.now < start + p.clean_yield_wait_s - 0.15:
        w.step()
    assert not orders()
    for _ in range(3):
        w.step()
    goes = [o for o in w.out if isinstance(o, EventOut) and o.code == "CLEAN_YIELD" and "goes on home" in o.detail]
    assert goes and orders() and c.goal is not None
    for _ in range(20):
        w.step()
    assert len(_home_stops(w)) == 1


def test_on_a_pass_for_one_robot_ends_with_the_way_home():
    w, c, order = _routed_home(True)
    job = w.job
    job.home_pass.add("pode1")
    job.stage = LINES
    w.t._clean_home_meet_reset(job)
    assert not job.home_pass


@pytest.mark.parametrize("on", [False, True])
def test_a_yield_leg_on_the_way_home_is_not_stopped(on, monkeypatch):
    """집으로 가다 보낸 비키기 다리는 만남으로 세우지 않는다(비키기 다리는 지금처럼 끝까지 간다)."""
    w, here, sign = _plain_home(on)
    t, job = w.t, w.job
    other = t._robots["pode1"]
    job.leg = replace(job.leg, kind="yield")
    monkeypatch.setattr(t, "_yield_end_in_the_way", lambda job: None)
    monkeypatch.setattr(t, "_clean_meeting", lambda m, job, skip=(), **kw: (other, "test meeting"))
    goal = job.goal_id
    w.step()
    assert job.goal_id == goal and not _home_stops(w)


def _reserve_under(w, robot="pode2"):
    """청소 로봇을 가장 가까운 지도 지점 위로 옮기고, 그 지점을 robot이 예약한 것으로 둔다."""
    t, c = w.t, w.t._robots[CLEANER_NAME]
    node = min(t.site.nodes, key=lambda n: math.dist((c.x, c.y), t.site.node_pose(n)))
    w.pos[CLEANER_NAME] = t.site.node_pose(node)[:2]
    t.grants._grant(robot, (), [node], None)
    return node


@pytest.mark.parametrize("reserved", [False, True])
def test_on_does_not_stop_on_a_node_another_robot_reserved(reserved, monkeypatch):
    """남이 예약한 지점 위에 서면 그 로봇이 못 온다(불변식 8번). 그 둘레에서는 서지 않고 끔처럼 집으로 간다."""
    w, here, sign = _plain_home(True)
    t, job = w.t, w.job
    other = t._robots["pode1"]
    node = min(t.site.nodes, key=lambda n: math.dist(here, t.site.node_pose(n)))
    w.pos[CLEANER_NAME] = t.site.node_pose(node)[:2]
    w.step()
    if reserved:
        t.grants._grant("pode2", (), [node], None)
    monkeypatch.setattr(t, "_clean_meeting", lambda m, job, skip=(), **kw: (other, "test meeting"))
    goal = job.goal_id
    w.step()
    assert (job.goal_id == goal and not _home_stops(w)) if reserved else (job.goal_id is None and _home_stops(w))


def test_on_a_stopped_cleaner_goes_home_when_its_spot_gets_reserved(monkeypatch):
    w, c, order = _routed_home(True)
    t = w.t
    other = t._robots["pode1"]
    monkeypatch.setattr(t, "_clean_meeting", lambda m, job, skip=(), **kw: (other, "test meeting"))
    monkeypatch.setattr(t, "_clean_yield_on_the_way_home", lambda *a: False)
    w.step()
    assert _home_stops(w) and c.goal is None
    w.out.clear()
    _reserve_under(w)
    for _ in range(3):
        w.step()
    assert [o for o in w.out if isinstance(o, MoveOrderCmd) and o.robot == CLEANER_NAME] and c.goal is not None


def test_on_goes_on_home_when_robots_take_turns_meeting_it(monkeypatch):
    """만난 로봇이 번갈아 바뀌어도 만남이 clean_yield_wait_s 넘게 이어지면 다시 집으로 간다(시계는 만남이 이어진 시간)."""
    w, c, order = _routed_home(True, more=[("pode2", "P-3")])
    t, p = w.t, w.params
    turns = [t._robots["pode1"], t._robots["pode2"]]
    calls = [0]

    def meeting(m, job, skip=(), **kw):
        calls[0] += 1
        live = [o for o in turns if o.name not in skip]
        return (live[calls[0] % len(live)], "test meeting") if live else (None, "")
    monkeypatch.setattr(t, "_clean_meeting", meeting)
    monkeypatch.setattr(t, "_clean_yield_on_the_way_home", lambda *a: False)
    w.out.clear()
    start = w.now
    while w.now < start + p.clean_yield_wait_s + 1.0:
        w.step()
    goes = [o for o in w.out if isinstance(o, EventOut) and o.code == "CLEAN_YIELD" and "goes on home" in o.detail]
    assert goes and c.goal is not None


@pytest.mark.parametrize("routed", [False, True])
def test_on_does_not_stop_for_a_robot_waiting_for_a_node_it_holds(routed, monkeypatch):
    """집으로 가며 쥔 지점을 운반 로봇이 기다리면 서지 않고 간다(서면 그 지점을 더 오래 쥔다). 다가옴 등은 그대로 본다."""
    if routed:
        w, c, order = _routed_home(True)
        held = w.t.grants.nodes_of(CLEANER_NAME)
    else:
        w, here, sign = _plain_home(True)
        c = w.t._robots[CLEANER_NAME]
        held = w.t.grants.nodes_of(CLEANER_NAME)
        w.t._robots["pode1"].goal = None
        w.pos["pode1"] = (2.0, 0.9)
        w.step()
    t, job = w.t, w.job
    assert held
    other = t._robots["pode1"]
    _drive(other, t)
    monkeypatch.setattr(t, "_wanted", lambda o: list(held) if o is other else [])
    band = t._clean_band
    monkeypatch.setattr(t, "_clean_band", lambda o, **kw: None if o is other else band(o, **kw))  # 길 · 띠 까닭은 빼고
    assert "waits for" in t._clean_meeting(c, job)[1]
    goal = (job.goal_id, c.goal)
    w.out.clear()
    w.step()
    assert not _home_stops(w) and (job.goal_id, c.goal) == goal


@pytest.mark.parametrize("routed", [False, True])
def test_on_still_stops_for_a_waiting_robot_that_also_closes_in(routed, monkeypatch):
    """쥔 지점을 기다리는 로봇이라도 다가오면 그 까닭으로 선다(held_wait=False는 기다림만 뺀다)."""
    if routed:
        w = _routed_home(True)[0]
    else:
        w = _plain_home(True)[0]
        w.t._robots["pode1"].goal = None
        w.pos["pode1"] = (2.0, 0.9)
        w.step()
    t = w.t
    held = t.grants.nodes_of(CLEANER_NAME)
    other = t._robots["pode1"]
    _drive(other, t)
    monkeypatch.setattr(t, "_wanted", lambda o: list(held) if o is other else [])
    band = t._clean_band
    monkeypatch.setattr(t, "_clean_band", lambda o, **kw: None if o is other else band(o, **kw))
    monkeypatch.setattr(t, "_closes_in", lambda m, job, o, *a: o is other)
    w.out.clear()
    w.step()
    stops = _home_stops(w)
    assert stops and "pode1 closes in" in stops[0].detail


# ---- 집에 가기로 한 로봇(home_pass) 때문에 집 가는 경로를 곧바로 거두지 않는다 ----
# 12-23 실물 3단계: "더 서지 않고 집으로 간다" 0.4 s 뒤 _watch_near가 경로를 거두기를 세 번 되풀이해 16 s를 더 섰다
def _passed_home(passed=True):
    w, c, order = _routed_home(True)
    t, job = w.t, w.job
    m = t._robots["pode1"]
    _drive(m, t, end="E-3")
    if passed:
        job.home_pass.add("pode1")
    w.pos["pode1"] = (EAST[0], EAST[1] + 0.13)  # 바로 옆에 서서 못 나아간다
    w.out.clear()
    return w, c, order


def _cancelled(w, goal_id):
    return any(isinstance(o, CancelCmd) and o.robot == CLEANER_NAME and o.goal_id == goal_id for o in w.out)


def test_the_way_home_past_a_passed_robot_is_not_taken_back_at_once():
    w, c, order = _passed_home()
    for _ in range(80):  # 8 s: near_stuck_s(5 s)를 넘긴다
        w.step()
    assert not _cancelled(w, order.goal_id) and c.goal is not None and c.goal.id == order.goal_id


def test_the_way_home_is_taken_back_when_it_stays_stuck():
    """집 가는 길로도 못 나아가면 전처럼 거두고 비킬 자리를 찾는다(끝없이 기다리지 않는다)."""
    w, c, order = _passed_home()
    for _ in range(250):
        w.step()
    assert _cancelled(w, order.goal_id)


@pytest.mark.parametrize("why", ["pode1 is blocked by it", "stands on pode1's way to Q2"])
def test_every_caller_leaves_the_way_home_past_a_passed_robot(why):
    w, c, order = _passed_home()
    t = w.t
    assert t._clean_make_way(c, t._robots["pode1"], why) is True  # 이미 비켜 가는 중이다
    assert c.goal is not None and c.goal.id == order.goal_id
    w2, c2, order2 = _passed_home(passed=False)
    w2.t._clean_make_way(c2, w2.t._robots["pode1"], why)
    assert c2.goal is None or c2.goal.id != order2.goal_id  # 지나가기로 한 로봇이 아니면 전과 같다
