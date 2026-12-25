"""clean_no_prewait: 홀에서는 운반 로봇의 예약 · 앞길 때문에 청소 줄을 미리 막지 않는다.

장면: pode1이 O_IN에서 M_E로 Nav2로 간다. 줄 6은 (1.163, 0.638)-(1.663, 0.638)이라 갈림 지점 M_E (1.645, 0.55) 둘레를 지난다.
줄 10은 (1.863, 0.288)-(1.663, 0.288)이라 대기 지점 Q1 · Q2 둘레다. 줄 7은 W에서 나오는 정해진 길(W_F → M_E)과 겹친다.
"""
from __future__ import annotations

import math
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.cleaning import BACK, DETOUR, LINE, _path_gap
from fleet_core.traffic.zone.robots import Dispatch, Goal
from fleet_core.traffic.zone.routes import Route
from test_zone_clean_wait_holder import _head, _ready
from test_zone_cleaning import CLEANER_NAME, World

LINE_1, LINE_6, LINE_7, LINE_10, LINE_13 = 1, 6, 7, 10, 13


def _drive(w, way, at, goal=None, granted=None, hold=None):
    """pode1이 way의 첫 지점 쪽 at에 있고 앞 granted개 구간을 쥐고 간다."""
    t, site, m = w.t, w.site, w.t._robots["pode1"]
    edges = [site.edge(a, b) for a, b in zip(way, way[1:])]
    granted = len(edges) if granted is None else granted
    w.pos["pode1"] = site.node_pose(at) if isinstance(at, str) else at
    w.report("pode1")
    m.route = Route(goal or way[-1], edges, granted=granted, sent=granted)
    m.goal = Goal("move", 900, granted, way[granted], "nav_goal")
    m.phase, m.dest, m.dispatch = "TO_WORK", t._work, Dispatch(77, t._work)
    assert t.grants.force("pode1", [], list(way[1:granted + 1]) if hold is None else hold)


def _scene(k, way=("O_IN", "M_E"), at="O_IN", on=True, goal=None, granted=None, hold=None, **over):
    w = _ready(clean_no_prewait=on, **over)
    _head(w, k)
    w.pos[CLEANER_NAME] = w.job.segs[k][0]
    _drive(w, way, at, goal, granted, hold)
    w.report(CLEANER_NAME)
    return w


def _cleaner(w):
    return w.t._robots[CLEANER_NAME]


def _pick(w):
    return w.t._clean_line(_cleaner(w), w.job, w.t._clock())


def _wait_note(w):
    notes = [e.detail for e in w.t._out if getattr(e, "code", "") == "CLEAN_LINE_WAIT"]
    return notes[-1] if notes else ""


def _send(w, k):
    """줄 k를 보내고, 로봇이 움직이기 시작한 것으로 둔다."""
    w.step()
    assert w.job.leg is not None and w.job.leg.kind == LINE and w.job.leg.line == k
    w.state[CLEANER_NAME] = "MOVING"


def test_off_by_default():
    assert load_params().clean_no_prewait is False


def test_off_stands_before_the_line():
    w = _scene(LINE_6, on=False)
    assert _pick(w) is None
    assert _wait_note(w) == f"line {LINE_6}: M_E is held by pode1"


def test_a_held_fork_does_not_stop_the_line_and_stays_with_the_transport():
    w = _scene(LINE_6)
    leg = _pick(w)
    assert leg is not None and leg.line == LINE_6 and "M_E" not in leg.nodes
    assert w.t.grants.node_holder("M_E") == "pode1" and not _wait_note(w)


def test_a_fork_the_transport_waits_for_is_passed_without_taking_it():
    w = _scene(LINE_6, granted=0, hold=[])
    w.t.grants.note_waiting("pode1", ("M_E",))
    assert "M_E" in w.t._wanted(w.t._robots["pode1"])
    leg = _pick(w)
    assert leg is not None and "M_E" not in leg.nodes and w.t.grants.node_holder("M_E") == ""


def test_the_base_and_the_way_ahead_do_not_stop_the_line():
    """쥔 지점이 없어도 base · 앞길 띠가 줄과 겹치면 끔에서는 막고, 켬에서는 막지 않는다."""
    for on in (False, True):
        w = _scene(LINE_6, on=on, hold=[])
        t = w.t
        leg = t._line_leg(_cleaner(w), w.job, LINE_6)
        assert t._base_near(t._robots["pode1"], leg.points, t.params.clean_conflict_reach_m)
        assert bool(t._clean_conflict(_cleaner(w), leg)) is (not on)


@pytest.mark.parametrize("node", ["Q1", "Q2"])
def test_a_waiting_node_is_kept_clear_while_the_transport_comes(node):
    w = _scene(LINE_10, way=("O_OUT", "E-3", "Q2"), at="O_OUT", hold=[node])
    assert _pick(w) is None
    assert _wait_note(w) == f"line {LINE_10}: {node} is held by pode1"


def test_a_waiting_node_the_transport_waits_for_is_kept_clear():
    w = _scene(LINE_10, way=("O_OUT", "E-3", "Q2"), at="O_OUT", granted=1, hold=["E-3"])
    w.t.grants.note_waiting("pode1", ("Q2",))
    assert _pick(w) is None and "waits for" in _wait_note(w) and "Q2" in _wait_note(w)


def test_the_spot_before_the_dock_is_kept_clear():
    """W_F는 지도에 만들어 넣은 자리라 줄의 지점에는 없다. 둘레를 지나는 줄을 그래도 막는다."""
    w = _scene(LINE_7, hold=["W_F"])
    leg = w.t._line_leg(_cleaner(w), w.job, LINE_7)
    x, y = w.site.node_pose("W_F")
    far, near = (replace(leg, points=((x, y + d), (x - 0.3, y + d))) for d in (0.19, 0.17))
    assert w.t._clean_conflict(_cleaner(w), far) == ""
    assert w.t._clean_conflict(_cleaner(w), near) == "W_F is held by pode1"
    assert w.t.grants.release_node("pode1", "W_F")
    assert w.t._clean_conflict(_cleaner(w), near) == ""
    w.t.grants.note_waiting("pode1", ("W_F",))
    assert w.t._clean_conflict(_cleaner(w), near) == "pode1 waits for W_F"


def test_the_spot_before_a_parking_bay_is_kept_clear_only_for_a_transport_going_there():
    w = _scene(LINE_13, way=("O_OUT", "E-3", "Q2"), at="O_OUT")
    assert w.t._will_stand("E-3", "pode1") is False
    w.t._robots["pode1"].route.goal = "P-3"
    assert w.t._will_stand("E-3", "pode1") is True


def test_a_line_on_the_fixed_way_out_of_the_dock_is_blocked_as_before():
    """정해진 길에서는 운반 로봇의 충돌 검사가 꺼져 있다: 쥔 구간도, 곧 받을 다음 구간도 미리 막는다."""
    w = _scene(LINE_7, way=("W_F", "M_E", "O_IN"), at="W_F")
    assert _pick(w) is None and _wait_note(w) == f"line {LINE_7}: M_E is held by pode1"
    # W_F 노드 위(1.82)는 줄 7에 붙어 "stands near"로 먼저 막히므로 1 cm 떨어진 곳에 둔다
    w = _scene(LINE_7, way=("W_F", "M_E", "O_IN"), at=(1.83, 0.465), granted=0, hold=[])
    w.t.grants.note_waiting("pode1", ("M_E",))
    assert _pick(w) is None and "waits for" in _wait_note(w)


def test_the_same_line_goes_once_the_transport_is_past_the_fixed_way():
    w = _scene(LINE_7, way=("W_F", "M_E", "O_IN"), at=(1.10, 0.75))
    w.t._robots["pode1"].route.done = 1
    leg = _pick(w)
    assert leg is not None and leg.line == LINE_7


def test_a_standing_transport_still_blocks_the_line():
    w = _scene(LINE_6, at=(1.45, 0.70))
    w.t._robots["pode1"].goal = None
    assert _pick(w) is None and "stands near" in _wait_note(w)


def test_a_dock_node_still_refuses_the_line(monkeypatch):
    w = _scene(LINE_6)
    leg = w.t._line_leg(_cleaner(w), w.job, LINE_6)
    locked = replace(leg, nodes=(*leg.nodes, "W"))
    assert "not a shared zone" in w.t._clean_conflict(_cleaner(w), locked)


def test_the_way_ahead_does_not_stop_a_moving_cleaner_but_closing_in_does():
    for on in (False, True):
        w = _scene(LINE_6)
        _send(w, LINE_6)
        w.t.params = replace(w.t.params, clean_no_prewait=on)
        w.report(CLEANER_NAME)
        other, why = w.t._clean_meeting(_cleaner(w), w.job)
        assert (other is None) is on, why
    x, y = w.pos[CLEANER_NAME]
    for gap, met in ((0.40, False), (0.29, True)):
        w.pos["pode1"] = (x, y + gap)
        w.report("pode1")
        other, why = w.t._clean_meeting(_cleaner(w), w.job)
        assert (other is not None) is met
    assert "closes in" in why


def test_a_moving_cleaner_yields_once_the_transport_takes_a_fixed_way_over_its_line():
    w = _scene(LINE_7, way=("O_IN", "M_E"), at="O_IN")
    _send(w, LINE_7)
    w.report(CLEANER_NAME)
    assert w.t._clean_meeting(_cleaner(w), w.job)[0] is None
    _drive(w, ("W_F", "M_E"), "W_F")
    other, why = w.t._clean_meeting(_cleaner(w), w.job)
    assert other is w.t._robots["pode1"] and "its way meets" in why


def test_the_next_line_goes_without_making_way_first_but_a_waiting_cleaner_makes_way():
    w = _scene(LINE_6)
    t, m, job = w.t, _cleaner(w), w.job
    w.pos[CLEANER_NAME] = (1.0, 0.60)
    w.report(CLEANER_NAME)
    assert _path_gap((1.0, 0.60), t._clean_band(t._robots["pode1"], full=True)) <= t._band_reach()
    job.wait_line = None
    assert t._clean_meeting(m, job)[0] is None
    job.wait_line = LINE_6
    assert "stands in" in t._clean_meeting(m, job)[1]


def test_a_wide_line_is_sent_and_kept_while_the_transport_is_still_far():
    """넓은 곳 줄(clean_share)의 앞 띠 검사도 같다: 앞길이 겹쳐도 가고, 다가오면 멈춘다."""
    for on in (False, True):
        w = _scene(LINE_1, way=("O_OUT", "E-2"), at="O_OUT", on=on, clean_share=True)
        assert (_pick(w) is not None) is on
    w = _scene(LINE_1, way=("O_OUT", "E-2"), at="O_OUT", clean_share=True)
    _send(w, LINE_1)
    w.report(CLEANER_NAME)
    assert w.t._share_band(_cleaner(w), w.job) is not None
    assert w.t._clean_meeting(_cleaner(w), w.job)[0] is None
    x, y = w.pos[CLEANER_NAME]
    w.pos["pode1"] = (x - 0.20, y + 0.05)
    w.report("pode1")
    assert w.t._clean_meeting(_cleaner(w), w.job)[0] is w.t._robots["pode1"]


def _freed_under_the_cleaner(at=None, on=True):
    """청소 로봇이 남이 쥔 M_E를 쥐지 않고 줄 7을 닦는 동안 M_E가 풀리고, pode1이 W_F에서 정해진 길을 받으려 한다."""
    w = _scene(LINE_7)
    _send(w, LINE_7)
    assert "M_E" not in w.t.grants.nodes_of(CLEANER_NAME)
    if at is not None:
        w.pos[CLEANER_NAME] = at
    w.report(CLEANER_NAME)
    assert w.t.grants.release_node("pode1", "M_E")
    _drive(w, ("W_F", "M_E", "O_IN"), "W_F", granted=0, hold=[])
    w.t.params = replace(w.t.params, clean_no_prewait=on)
    return w, w.t._robots["pode1"]


def test_a_fixed_way_is_not_given_while_the_cleaner_is_on_it_without_holding_the_node():
    w, m = _freed_under_the_cleaner()
    assert w.t._take(m, m.route) is not None and w.t.grants.node_holder("M_E") == ""
    other, why = w.t._clean_meeting(_cleaner(w), w.job)
    assert other is m, why
    w, m = _freed_under_the_cleaner(at=(1.40, 0.537))
    assert w.t._take(m, m.route) is None and w.t.grants.node_holder("M_E") == "pode1"
    w, m = _freed_under_the_cleaner(on=False)
    assert w.t._take(m, m.route) is None


def test_a_fixed_way_is_not_given_while_the_cleaner_stands_by_the_node_without_holding_it():
    w, m = _freed_under_the_cleaner()
    w.job.goal_id, w.job.leg, _cleaner(w).goal = None, None, None
    assert w.t._take(m, m.route) is not None
    other, why = w.t._clean_meeting(_cleaner(w), w.job)
    assert other is m and "stands in" in why


@pytest.mark.parametrize("moving", [True, False])
def test_the_cleaner_makes_way_for_a_transport_still_choosing_its_first_way(monkeypatch, moving):
    """길을 고르는 중이라 route가 없는 로봇도, 정해진 길이 청소 로봇 때문에 막혔으면 비켜 준다."""
    w, m = _freed_under_the_cleaner()
    m.route, m.goal, m.node = None, None, "W_F"
    if not moving:
        w.job.goal_id, w.job.leg, _cleaner(w).goal = None, None, None
    monkeypatch.setattr(w.t, "_candidates", lambda robot: [("O_IN", False)])
    assert [(e.a, e.b) for e in w.t._way(m, "O_IN")][0] == ("W_F", "M_E")
    assert w.t._choose(m) is None and w.t.grants.node_holder("M_E") == ""
    assert w.t._clean_meeting(_cleaner(w), w.job)[0] is m
    w.pos[CLEANER_NAME] = (1.30, 0.537)
    w.job.goal_id, w.job.leg, _cleaner(w).goal = None, None, None
    w.report(CLEANER_NAME)
    assert w.t._choose(m) is not None and w.t.grants.node_holder("M_E") == "pode1"


def test_a_way_driven_by_nav2_is_given_while_the_cleaner_is_near_the_node():
    w = _scene(LINE_7)
    _send(w, LINE_7)
    w.report(CLEANER_NAME)
    assert w.t.grants.release_node("pode1", "M_E")
    _drive(w, ("O_IN", "M_E"), "O_IN", granted=0, hold=[])
    m = w.t._robots["pode1"]
    assert w.t._take(m, m.route) is None and w.t.grants.node_holder("M_E") == "pode1"


def test_legs_that_are_not_lines_keep_every_check():
    w = _scene(LINE_6)
    leg = replace(w.t._line_leg(_cleaner(w), w.job, LINE_6), kind=BACK)
    assert w.t._no_prewait(leg) is False
    assert "M_E is held by pode1" in w.t._clean_conflict(_cleaner(w), leg)


def test_a_fixed_way_far_from_the_line_does_not_matter():
    w = _scene(LINE_6, way=("W", "W_X"), at="W", hold=["W_X"])
    assert w.t._on_fixed_way(w.t._line_leg(_cleaner(w), w.job, LINE_6).points) is False


# ---- 예약한 로봇이 이미 지난 지점은 청소 판단에서 뺀다 ----
E3 = (0.64, 0.24)  # E-3. 줄 13은 여기서 0.023 m인 (0.663, 0.238)에서 동쪽으로 간다
PAST, BESIDE, BEFORE = (1.36, 0.49), (0.72, 0.40), (0.45, 0.45)  # E-3을 쥐고 Q2로 가는 pode1의 자리


def _back_leg(w):
    """E-3 옆을 지나는 줄 아닌 다리: 켬에서도 남이 쥔 지점을 보는 다리라 예약이 빠지는지 드러난다."""
    return w.t._leg(BACK, "x", [(1.0, 0.238), (0.5, 0.238)], None)


def _passing(at, on=True, hold=("E-3", "Q2"), **over):
    """pode1이 E-2 > E-3 > Q2를 Nav2 goal 하나로 달린다(seed 318 · 302). 지점은 goal이 끝날 때까지 쥐고 있다."""
    w = _scene(LINE_13, way=("E-2", "E-3", "Q2"), at=at, on=on, hold=list(hold), **over)
    w.t.grants.release_node("pode1", "P-3")  # 출발한 주차 칸은 떠난 뒤다
    _reported(w, at, w.site.node_pose("Q2"))
    w.pos[CLEANER_NAME] = (1.0, 0.238)
    w.report(CLEANER_NAME)
    assert w.t.grants.node_holder("E-3") == "pode1" and w.t._robots["pode1"].route.done == 0
    return w


def _reported(w, *pts):
    """pode1이 보고한 Nav2 경로. 없으면 관제는 그 로봇이 실제로 어디로 가는지 모른다."""
    path = (len(w.t._robots["pode1"].route.edges), 0, pts) if pts else None
    w.t._nav_plan = w.t._plan_on_leg = lambda m: path if m.name == "pode1" else None


def test_a_node_left_behind_does_not_block_the_cleaner_and_stays_with_the_transport():
    w = _passing(PAST, clean_base_check="off")  # 길 겹침은 빼고 예약만 본다
    assert w.t._left_behind("E-3") is True and w.t._left_behind("Q2") is False
    leg, why = w.t._clean_admit(_cleaner(w), _back_leg(w))
    assert why == "" and "E-3" not in leg.nodes
    assert w.t.grants.node_holder("E-3") == "pode1"


@pytest.mark.parametrize("at", [BEFORE, BESIDE])
def test_a_node_still_ahead_or_beside_the_transport_blocks_as_before(at):
    w = _passing(at)
    assert w.t._left_behind("E-3") is False
    assert w.t._clean_conflict(_cleaner(w), _back_leg(w)) == "E-3 is held by pode1"


def test_off_keeps_the_node_until_it_is_released():
    w = _passing(PAST, on=False)
    assert w.t._left_behind("E-3") is False
    assert w.t._clean_conflict(_cleaner(w), _back_leg(w)) == "E-3 is held by pode1"


@pytest.mark.parametrize("case", ["blocked", "recovering", "no goal", "stale", "retreat", "backing", "no reported path", "lost"])
def test_a_transport_that_may_come_back_keeps_its_node(case):
    w = _passing(PAST)
    m = w.t._robots["pode1"]
    if case == "blocked":
        m.report.robot_state = "BLOCKED"
    elif case == "recovering":
        m.report.robot_state = "RECOVERING"
    elif case == "no goal":
        m.goal = None
    elif case == "stale":
        m.route.stale = True
    elif case == "retreat":
        m.avoid.retreat_to = "E-3"
    elif case == "backing":
        m.goal = replace(m.goal, mode="retreat")
    elif case == "no reported path":
        _reported(w)
    else:
        m.health.comm = "COMM_LOST"
    assert w.t._left_behind("E-3") is False


def test_a_node_the_rest_of_the_way_or_the_reported_path_comes_back_to_is_not_behind():
    w = _passing(PAST)
    _reported(w, PAST, E3, (1.66, 0.15))
    assert w.t._left_behind("E-3") is False
    _reported(w, PAST, (1.66, 0.15))
    assert w.t._left_behind("E-3") is True
    _drive(w, ("E-2", "E-3", "Q2", "E-3"), PAST, hold=["E-3", "Q2"])
    assert w.t._left_behind("E-3") is False


def test_a_spot_before_the_dock_left_behind_does_not_block_the_line(monkeypatch):
    """지도에 만들어 넣은 도크 앞 자리도 같다. 여기서는 E-3을 그런 자리로 본다."""
    for at, why in ((PAST, ""), (BEFORE, "E-3 is held by pode1")):
        w = _passing(at)
        monkeypatch.setattr(w.t, "_fronts", lambda: {"P-3": SimpleNamespace(node="E-3", made=True)})
        assert w.t._front_held(_cleaner(w), w.t._line_leg(_cleaner(w), w.job, LINE_13)) == why


def test_a_band_ahead_does_not_stop_before_a_node_left_behind():
    for at, held in ((PAST, {}), (BEFORE, {"pode1": "E-3"})):
        w = _passing(at)
        assert w.t._share_extend(_cleaner(w), w.job, [(1.0, 0.238), (0.5, 0.238)]).items() == held.items()


def test_a_fixed_way_waits_for_a_leg_that_passes_a_node_it_does_not_hold():
    """예약이 빠진 지점을 쥐지 않고 지나는 다리는 줄이 아니어도, 그 지점이 풀린 뒤 정해진 길을 먼저 주지 않는다."""
    w, m = _freed_under_the_cleaner(at=(1.20, 0.537))
    w.job.leg = replace(w.job.leg, kind=BACK, points=((1.20, 0.537), (1.60, 0.537)))
    assert w.t._take(m, m.route) is not None and w.t.grants.node_holder("M_E") == ""


# ---- 근접 비키기로 멈출 자리가 남이 예약한 지점 둘레면 벗어난 뒤 선다(I8_NODE) ----
def _closing(at, cleaner, other, start, step):
    """청소 로봇이 줄 13의 시작(E-3 둘레)을 지나는 동안 운반 로봇 other가 step씩 다가온다. 줄은 보낸 뒤다.
    pode1은 보고한 경로대로 E-3을 들르지 않고 y 0.49를 따라 Q2로 간다."""
    w = World({"pode1": "P-3", "pode2": "P-2", CLEANER_NAME: "P-1"}, params=replace(load_params(), clean_no_prewait=True))
    w.step()
    out = w.moves()[-1]
    w.pos["pode1"], w.pos["pode2"] = (1.36, 0.49), (0.9, 0.9)
    w.pos[CLEANER_NAME] = (0.688, 0.17)
    w.report()
    w.finish(out.goal_id)
    _head(w, LINE_13)
    _drive(w, ("E-2", "E-3", "Q2"), at, hold=["E-3", "Q2"])
    w.t.grants.release_node("pode1", "P-3")
    _reported(w, (0.60, 0.49), (1.40, 0.49), w.site.node_pose("Q2"))
    w.t._robots["pode2"].goal = Goal("dock", 901, 0, "P-2", "dock") if other == "pode2" else None
    w.report(CLEANER_NAME)
    leg = w.t._clean_line(_cleaner(w), w.job, w.t._clock())
    assert leg is not None and leg.line == LINE_13 and "E-3" not in leg.nodes
    w.t._clean_send(_cleaner(w), w.job, leg)
    w.state[CLEANER_NAME], w.job.stage = "MOVING", "lines"
    w.pos[other] = start
    w.report(other)
    w.t._clean_meeting(_cleaner(w), w.job)  # 지난 자리를 적어 둔다
    w.now += 0.1
    w.pos[CLEANER_NAME], w.pos[other] = cleaner, (start[0] + step[0], start[1] + step[1])
    w.report(CLEANER_NAME)
    w.report(other)
    return w


def _watch(w):
    """한 번 보고 (아직 가는가, 비키기 이벤트 글)."""
    w.t._clean_watch_meeting(_cleaner(w), w.job, w.t._clock())
    notes = [e.detail for e in w.t.take_output() if getattr(e, "code", "") == "CLEAN_YIELD"]
    return w.job.goal_id is not None, notes


# 318: pode2가 P-2에 도킹하는 동안 자리 보고가 몇 mm 흔들려 다가온 것으로 읽혔다. 302: pode1이 E-3 옆(0.25 m)을 지나간다
SEED_318 = dict(at=PAST, cleaner=(0.660, 0.232), other="pode2", start=(0.374, 0.134), step=(0.004, 0.0))
SEED_302 = dict(at=(0.671, 0.49), cleaner=(0.679, 0.221), other="pode1", start=(0.671, 0.494), step=(0.008, -0.004))


@pytest.mark.parametrize("scene", [SEED_318, SEED_302], ids=["seed 318", "seed 302"])
def test_closing_in_stops_only_after_leaving_the_node_another_robot_reserved(scene):
    other = scene["other"]
    w = _closing(**scene)
    w.t._leave_reserved = lambda *a: False  # 이 규칙이 없으면 그 자리(E-3 둘레 안)에 선다
    going, notes = _watch(w)
    assert not going and "closes in" in notes[0]
    assert w.t._gap(_cleaner(w), "E-3") <= 0.05
    w = _closing(**scene)
    assert _watch(w) == (True, [])
    (cx, cy), (ox, oy) = w.pos[CLEANER_NAME], w.pos[other]
    gap = math.dist((cx, cy), (ox, oy))
    stopped = None
    for i, x in enumerate((0.668, 0.680, 0.692, 0.704, 0.716), start=1):
        w.now += 0.1
        near = (gap - 0.002 * i) / gap  # 운반 로봇은 청소 로봇을 따라오며 계속 다가온다
        w.pos[CLEANER_NAME], w.pos[other] = (x, 0.238), (x + (ox - cx) * near, 0.238 + (oy - cy) * near)
        w.report(CLEANER_NAME)
        w.report(other)
        going, notes = _watch(w)
        if not going:
            stopped = notes
            break
    assert stopped and "closes in" in stopped[0]
    assert w.t._gap(_cleaner(w), "E-3") > 0.05  # I8_NODE가 보는 거리 밖에서 섰다


def test_the_reach_matches_the_invariant():
    """I8_NODE는 goal 없이 지점의 0.05 m 안에 서면 위반이다. 관제가 쓰는 값(release_margin_m)이 그보다 작지 않아야 한다."""
    invariants = pytest.importorskip("fake_robots.world.invariants")
    assert load_params().release_margin_m >= invariants.NODE_NEAR_M


def test_it_stops_before_entering_the_reach_is_not_assumed():
    """보고 자리는 아직 둘레 밖이어도, 멈추라고 한 뒤 갈 거리 안에 둘레가 있으면 지나가고 나서 선다."""
    w = _closing(**{**SEED_318, "cleaner": (0.688, 0.185)})
    assert w.t._gap(_cleaner(w), "E-3") > 0.05
    assert _watch(w) == (True, [])


def test_it_stops_at_once_when_the_way_out_is_not_clear():
    """벗어날 자리가 다가오는 로봇의 길이나 다른 로봇에 가까우면, 지점 둘레라도 바로 선다(멈춤이 먼저다)."""
    w = _closing(**SEED_318)
    w.pos["pode1"] = (0.80, 0.35)
    w.report("pode1")
    w.job.gaps_seen["pode1"] = (w.t._clock(), w.pos["pode1"])
    going, notes = _watch(w)
    assert not going and "closes in" in notes[0]


def test_it_stops_at_once_when_another_robot_nearby_will_cross_the_way_out():
    """다가오는 로봇이 둘이면 만남은 앞의 하나만 알려 준다. 가까이 있는 다른 로봇의 앞길도 본다."""
    for goal, goes_on in ((Goal("move", 902, 0, "E-3", "nav_goal"), False), (None, True)):
        w = _closing(**SEED_318)
        _reported(w)
        m = w.t._robots["pode1"]
        w.pos["pode1"], m.route, m.goal = (0.85, 0.46), None, goal  # 벗어날 길에서 0.18 m 밖, E-3으로 가면 그 길을 가로지른다
        w.report("pode1")
        w.job.gaps_seen["pode1"] = (w.t._clock(), w.pos["pode1"])
        assert _watch(w)[0] is goes_on


def test_a_detour_stops_at_once():
    """우회는 목적지만 Nav2에 보내므로 관제가 남은 길을 모른다."""
    w = _closing(**SEED_318)
    w.job.leg = replace(w.job.leg, kind=DETOUR)
    going, notes = _watch(w)
    assert not going and "closes in" in notes[0]


@pytest.mark.parametrize("holder", ["", CLEANER_NAME])
def test_a_free_node_or_its_own_node_does_not_delay_the_stop(holder):
    w = _closing(**SEED_318)
    assert w.t.grants.release_node("pode1", "E-3")
    assert not holder or w.t.grants.force(holder, [], ["E-3"])
    going, notes = _watch(w)
    assert not going and "closes in" in notes[0]


def test_a_fixed_way_waits_until_a_cancelled_cleaner_reports_that_it_stopped():
    """취소를 보낸 뒤에도 로봇은 조금 더 간다. 멈췄다고 알릴 때까지 그 거리만큼 넓게 본다."""
    w, m = _freed_under_the_cleaner(at=(1.46, 0.537))  # M_E(1.645, 0.55)에서 0.185 m
    w.t._clean_cancel(_cleaner(w), w.job)
    for state, held in (("MOVING", True), ("IDLE", False)):
        w.state[CLEANER_NAME] = state
        w.report(CLEANER_NAME)
        assert bool(w.t._prewait_blocks(m, m.route.edges)) is held
