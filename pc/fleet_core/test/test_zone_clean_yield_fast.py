"""관제 멈춤 두 고침(12-18, results/2026-12-18/yield_stall).

clean_yield_fast: 비킬 자리 후보마다 길을 두 번 다듬느라(coverage._shorten) 관제가 최대 9.79 s 멈췄다.
켜면 후보는 다듬지 않은 칸 길로 검사하고 고른 하나만 다듬으며, 한 번 찾는 데 clean_yield_budget_s를 넘기면 그만 찾는다.
clean_close_on_pose: 관제는 0.1 s마다, 상대 자세는 약 0.2 s마다 와서 새 자세가 없는 차례를 '다가오지 않음'으로 보고
다시 보냈다가 세우기를 되풀이했다. 켜면 새 자세가 들어온 차례에만 다가옴을 다시 판단한다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest
from fleet_core import coverage
from fleet_core.common.commands import EventOut
from fleet_core.common.params import load_params
from fleet_core.traffic.zone import cleaning
from fleet_core.traffic.zone.cleaning import _path_gap
from fleet_core.traffic.zone.robots import Dispatch, Goal
from test_zone_clean_plan import AISLE_PLAN, ORDER_ID, SEQ, _aisle_meeting, _reach, _robots
from test_zone_cleaning import CLEANER_NAME, World


def _meeting(fast, **changed):
    w = _aisle_meeting(clean_yield_fast=fast, **changed)
    w.t.on_move_plan("pode1", ORDER_ID, SEQ, AISLE_PLAN)
    return w


def _count_shorten(monkeypatch):
    calls = []
    real = coverage._shorten

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(coverage, "_shorten", counted)
    return calls


def _fake_clock(monkeypatch, step):
    now = [0.0]

    def clock():
        now[0] += step
        return now[0]

    monkeypatch.setattr(cleaning, "work_clock", clock)
    return now


# ---- clean_yield_fast: 후보는 다듬지 않고, 고른 하나만 다듬는다 ----
def test_off_is_the_default_and_both_find_a_place_off_the_real_path():
    assert load_params().clean_yield_fast is False
    for fast in (False, True):
        w = _meeting(fast)
        c, pode1 = _robots(w)
        leg = w.t._clean_yield_leg(c, pode1)
        assert leg is not None
        assert _path_gap(leg.points[-1], AISLE_PLAN) > _reach(w) - 1e-9
        # 가는 길도 실제 경로를 가로지르지 않고 멀어지기만 한다(test_zone_clean_plan과 같은 기준)
        assert min(_path_gap(q, AISLE_PLAN) for q in leg.points) >= _path_gap((c.x, c.y), AISLE_PLAN) - 1e-6


def test_on_straightens_only_the_chosen_way(monkeypatch):
    on, off = _meeting(True), _meeting(False)  # 청소 계획을 세울 때의 다듬기는 세지 않는다
    calls = _count_shorten(monkeypatch)
    assert on.t._clean_yield_leg(*_robots(on)) is not None
    assert len(calls) == 1
    calls.clear()
    assert off.t._clean_yield_leg(*_robots(off)) is not None
    assert len(calls) >= 1  # 끔은 후보마다 transit 안에서 다듬는다


def test_on_sends_the_straightened_way_when_it_passes_the_same_checks():
    w = _meeting(True)
    c, pode1 = _robots(w)
    leg = w.t._clean_yield_leg(c, pode1)
    raw, _ = w.t._clean_plan.way((c.x, c.y), leg.points[-1], straighten=False)
    assert len(leg.points) < len(raw)  # 칸 길보다 점이 적다(다듬었다)


def test_on_keeps_the_unstraightened_way_when_the_straightened_one_fails(monkeypatch):
    w = _meeting(True)
    t = w.t
    passed = []
    real = t._yield_way_leg

    def straightened_fails(m, other, sent, checked, ahead, rest):
        leg = real(m, other, sent, checked, ahead, rest)
        if leg is not None and passed:
            return None  # 고른 뒤 다듬은 길은 검사를 못 넘었다고 친다
        if leg is not None:
            passed.append(leg)
        return leg

    monkeypatch.setattr(t, "_yield_way_leg", straightened_fails)
    leg = t._clean_yield_leg(*_robots(w))
    assert passed and leg == passed[0]  # 다듬지 않은 칸 길(검사를 넘은 그 다리)을 보낸다


def test_on_stops_looking_after_the_time_budget(monkeypatch):
    _fake_clock(monkeypatch, 0.2)  # 부를 때마다 0.2 s가 지난다: 0.3 s 상한이면 두 번째 후보 앞에서 그친다
    w = _meeting(True, clean_yield_budget_s=0.3)
    t = w.t
    monkeypatch.setattr(t, "_yield_way_leg", lambda *a: None)  # 어느 후보도 못 쓴다
    assert t._clean_yield_leg(*_robots(w)) is None
    notes = [o for o in t.take_output() if isinstance(o, EventOut) and o.code == "CLEAN_YIELD"]
    assert notes and "stops looking" in notes[-1].detail and "(1 spots tried)" in notes[-1].detail


def test_off_ignores_the_time_budget(monkeypatch):
    _fake_clock(monkeypatch, 10.0)
    w = _meeting(False, clean_yield_budget_s=0.3)
    assert w.t._clean_yield_leg(*_robots(w)) is not None
    assert not [o for o in w.t.take_output() if isinstance(o, EventOut) and "stops looking" in o.detail]


def test_straightening_past_the_deadline_keeps_the_cell_way():
    w = _meeting(True)
    plan = w.t._clean_plan
    c, _ = _robots(w)
    to = w.t._clean_yield_leg(*_robots(w)).points[-1]
    sent, checked = plan.way((c.x, c.y), to, straighten=False)
    assert plan.straighten(sent, checked, (), until=1.0, clock=lambda: 2.0) == (sent, checked)
    short, short_checked = plan.straighten(sent, checked)
    assert (short, short_checked) == plan.way((c.x, c.y), to)  # 시간 안이면 way()와 같다
    assert len(short) < len(sent)


def test_the_budget_must_be_positive():
    with pytest.raises(ValueError):
        replace(load_params(), clean_yield_budget_s=0.0)


# ---- clean_close_on_pose: 새 자세가 들어온 차례에만 다가옴을 다시 판단 ----
def _closing_scene(on, margin=0.0):
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"},
              replace(load_params(), clean_close_on_pose=on, clean_close_margin_m=margin))
    k, a, b, line = w.to_line()
    t = w.t
    m = t._robots["pode1"]
    here = w.at(a, b, 0.1)
    w.pos[CLEANER_NAME] = here
    m.goal = Goal("move", 999, 0, "", "nav_goal")
    m.phase, m.dest, m.dispatch = "TO_WORK", t._work, Dispatch(77, t._work)
    sign = 1.0 if here[1] < 0.4 else -1.0
    w.pos["pode1"] = (here[0], here[1] + sign * 0.40)
    w.step()
    return w, here, sign


@pytest.mark.parametrize("on", [False, True])
def test_a_tick_without_a_new_pose(on):
    """off: 새 자세가 없는 차례는 '다가오지 않음'(되풀이의 까닭). on: 앞 판단(다가옴)을 쓴다."""
    w, here, sign = _closing_scene(on)
    t, job = w.t, w.job
    c, m = t._robots[CLEANER_NAME], t._robots["pode1"]
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.28)
    w.report("pode1")
    assert "closes in" in t._clean_meeting(c, job)[1]
    w.now += 0.1  # 자세 없이 다음 차례
    other, why = t._clean_meeting(c, job)
    assert (other is m and "closes in" in why) if on else other is None


def test_on_a_new_pose_that_does_not_come_closer_ends_the_meeting():
    w, here, sign = _closing_scene(True)
    t, job = w.t, w.job
    c = t._robots[CLEANER_NAME]
    for gap in (0.28, 0.28):  # 두 번째 새 자세는 더 다가오지 않았다
        w.now += 0.1
        w.pos["pode1"] = (here[0], here[1] + sign * gap)
        w.report("pode1")
        other, why = t._clean_meeting(c, job)
    assert other is None


def test_on_an_old_judgement_is_dropped_after_a_long_gap():
    w, here, sign = _closing_scene(True)
    t, job, p = w.t, w.job, w.params
    c = t._robots[CLEANER_NAME]
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.28)
    w.report("pode1")
    assert "closes in" in t._clean_meeting(c, job)[1]
    w.now += 2 * p.move_retry_wait_s + 0.1  # 그동안 보지 않았다
    assert t._clean_meeting(c, job)[0] is None


def _flaps(on) -> tuple[int, int]:
    """운반 로봇이 0.2 s마다 자세를 보내며 0.01 m씩 다가올 때 (세움 뒤 1 s 안에 다시 보냄 · 다시 세움의 되풀이 수, 세움 수)."""
    w, here, sign = _closing_scene(on)
    t = w.t
    w.out.clear()
    gap = 0.29
    for n in range(20):
        w.now += 0.1
        w.report(CLEANER_NAME)
        if n % 2 == 0:
            gap -= 0.01
            w.pos["pode1"] = (here[0], here[1] + sign * gap)
            w.report("pode1")
        w.out += t.tick()
    seq = []
    for o in w.out:
        if isinstance(o, EventOut) and o.robot == CLEANER_NAME:
            if o.code == "CLEAN_YIELD" and o.detail.startswith("stops for"):
                seq.append("stop")
            elif o.code == "CLEAN_SENT":
                seq.append("send")
    again = sum(1 for a, b, c_ in zip(seq, seq[1:], seq[2:], strict=False) if (a, b, c_) == ("stop", "send", "stop"))
    return again, seq.count("stop")


def test_off_reproduces_the_send_stop_flapping_and_on_does_not():
    again_off, stops_off = _flaps(False)
    again_on, stops_on = _flaps(True)
    assert again_off >= 3  # 12-18 Gazebo 네 판의 모양: 0.1 s마다 세웠다 보냈다
    assert again_on == 0 and stops_on >= 1  # 켬도 다가오는 로봇 앞에서는 선다


def test_close_on_pose_is_off_by_default():
    assert load_params().clean_close_on_pose is False
    assert math.isclose(load_params().clean_yield_budget_s, 0.3)


# ---- Codex 지적(12-18) ----
@pytest.mark.parametrize("fast", [False, True])
def test_a_node_its_holder_left_behind_does_not_block_the_yield_way(monkeypatch, fast):
    """clean_no_prewait: 쥔 로봇이 이미 지나 뒤에 둔 지점은 비킬 길을 막지 않는다(98c51664d의 조건)."""
    w = _meeting(fast, clean_no_prewait=True)
    t = w.t
    c, pode1 = _robots(w)
    sent = list(t._clean_yield_leg(c, pode1).points)
    pose = w.site.node_pose
    nodes = t._leg(cleaning.YIELD, "clean_yield", sent, None).nodes
    assert any(_path_gap(pose(n), sent) < math.dist(pose(n), (c.x, c.y)) - 1e-6 for n in nodes)
    monkeypatch.setattr(t.grants, "node_holder", lambda n: "pode2")  # 모든 지점을 다른 운반 로봇이 쥐었다
    assert t._yield_way_leg(c, pode1, sent, sent, [], []) is None
    monkeypatch.setattr(t, "_left_behind", lambda n: True)
    assert t._yield_way_leg(c, pode1, sent, sent, [], []) is not None


def test_straightening_checks_the_clock_inside_a_step(monkeypatch):
    """시간을 넘기면 한 점에서 뒤 점들을 하나씩 보는 중에도 그친다."""
    w = _meeting(True)
    plan = w.t._clean_plan
    c, pode1 = _robots(w)
    to = w.t._clean_yield_leg(c, pode1).points[-1]
    _, checked = plan.way((c.x, c.y), to, straighten=False)
    assert len(checked) > 4
    seen = []
    real = coverage.path_clear
    monkeypatch.setattr(coverage, "path_clear", lambda *a: seen.append(1) or real(*a))
    ticks = iter([0.0] + [10.0] * 1000)
    assert coverage._shorten(plan.grid, list(checked), plan.radius, (), 1.0, lambda: next(ticks)) == checked
    assert len(seen) <= 2


def test_on_a_kept_judgement_ends_when_the_pose_gets_old():
    """새 자세가 끊긴 채 차례가 이어져도 앞 판단은 자세가 2 x move_retry_wait_s보다 오래되면 쓰지 않는다."""
    w, here, sign = _closing_scene(True)
    t, job, p = w.t, w.job, w.params
    c = t._robots[CLEANER_NAME]
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.28)
    w.report("pode1")
    assert "closes in" in t._clean_meeting(c, job)[1]
    for _ in range(round(2 * p.move_retry_wait_s / 0.1) + 2):
        w.now += 0.1
        last = t._clean_meeting(c, job)[0]
    assert last is None


# ---- 문턱 여유 clean_close_margin_m(12-18 사용자 결정): 세운 뒤에는 문턱 + 여유 밖이거나 가장 가까웠던 때보다
# 여유만큼 멀어져야 다시 보낸다(자세 2 ~ 5 mm 흔들림 · 조금씩 다가옴으로 되풀이하지 않게) ----
def _met_after(gaps, margin, goal=True):
    """다가와 세운 뒤 새 자세들을 차례로 넣고 마지막 판단(만났는가)."""
    w, here, sign = _closing_scene(True, margin)
    t, job = w.t, w.job
    c, m = t._robots[CLEANER_NAME], t._robots["pode1"]
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.28)
    w.report("pode1")
    assert "closes in" in t._clean_meeting(c, job)[1]
    if not goal:
        m.goal = None
    other = None
    for gap in gaps:
        w.now += 0.1
        w.pos["pode1"] = (here[0], here[1] + sign * gap)
        w.report("pode1")
        other, _ = t._clean_meeting(c, job)
    return other is not None


def test_margin_zero_is_the_judged_behavior():
    assert load_params().clean_close_margin_m == 0.0
    assert not _met_after([0.283], 0.0)  # 3 mm 멀어지면 다시 보낸다(4.2절의 되풀이)


def test_margin_keeps_a_stop_through_small_jitter():
    assert _met_after([0.283, 0.279, 0.284, 0.281], 0.03)


def test_margin_lets_go_outside_the_threshold_plus_margin():
    assert not _met_after([0.30, 0.32, 0.335], 0.03)


def test_margin_lets_go_when_the_transport_backs_off_by_the_margin():
    assert not _met_after([0.26, 0.25, 0.285], 0.03)  # 가장 가까웠던 0.25 m보다 3.5 cm 멀어짐


def test_margin_lets_go_when_the_transport_has_no_goal():
    assert not _met_after([0.28], 0.03, goal=False)


def test_the_margin_must_not_be_negative():
    with pytest.raises(ValueError):
        replace(load_params(), clean_close_margin_m=-0.01)


def _jitter_flaps(margin) -> int:
    """0.29 m 둘레에서 새 자세마다 2 ~ 5 mm 흔들리는 운반 로봇(4.2절 box3_2 142 s의 모양) 앞 되풀이 수."""
    w, here, sign = _closing_scene(True, margin)
    t = w.t
    w.out.clear()
    for gap in [0.295, 0.290, 0.288, 0.291, 0.286, 0.290, 0.287, 0.292, 0.288, 0.291] * 2:
        w.now += 0.1
        w.report(CLEANER_NAME)
        w.pos["pode1"] = (here[0], here[1] + sign * gap)
        w.report("pode1")
        w.out += t.tick()
    seq = [("stop" if o.code == "CLEAN_YIELD" and o.detail.startswith("stops for") else "send")
           for o in w.out if isinstance(o, EventOut) and o.robot == CLEANER_NAME
           and (o.code == "CLEAN_SENT" or (o.code == "CLEAN_YIELD" and o.detail.startswith("stops for")))]
    return sum(1 for a, b, c_ in zip(seq, seq[1:], seq[2:], strict=False) if (a, b, c_) == ("stop", "send", "stop"))


def test_jitter_flaps_without_the_margin_and_not_with_it():
    assert _jitter_flaps(0.0) >= 1
    assert _jitter_flaps(0.03) == 0


def test_a_stop_is_let_go_when_the_transport_drops_its_goal_without_a_new_pose():
    """새 자세 없이 상대 goal이 없어져도 놓는다(앞 판단을 쓰는 차례에도 goal을 본다)."""
    w, here, sign = _closing_scene(True, 0.03)
    t, job = w.t, w.job
    c, m = t._robots[CLEANER_NAME], t._robots["pode1"]
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.28)
    w.report("pode1")
    assert "closes in" in t._clean_meeting(c, job)[1]
    m.goal = None
    w.now += 0.1
    assert t._clean_meeting(c, job)[0] is None


def test_a_let_go_stop_does_not_come_back_when_a_new_goal_comes_before_a_new_pose():
    """goal이 없어져 놓은 다가옴은 새 자세 없이 새 goal이 생겨도 되살아나지 않는다(놓았다 다시 세우는 되풀이)."""
    w, here, sign = _closing_scene(True, 0.03)
    t, job = w.t, w.job
    c, m = t._robots[CLEANER_NAME], t._robots["pode1"]
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.28)
    w.report("pode1")
    assert "closes in" in t._clean_meeting(c, job)[1]
    goal, m.goal = m.goal, None
    w.now += 0.1
    assert t._clean_meeting(c, job)[0] is None
    m.goal = goal
    w.now += 0.1
    assert t._clean_meeting(c, job)[0] is None


def test_a_closing_verdict_does_not_come_back_after_the_poses_went_silent():
    """자세가 2 x move_retry_wait_s 넘게 끊겼다가 오면 앞 판단 · 가장 가까운 거리를 쓰지 않고 새로 본다."""
    w, here, sign = _closing_scene(True, 0.03)
    t, job, p = w.t, w.job, w.params
    c = t._robots[CLEANER_NAME]
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.28)
    w.report("pode1")
    assert "closes in" in t._clean_meeting(c, job)[1]
    for _ in range(round((2 * p.move_retry_wait_s + 1.0) / 0.1)):
        w.now += 0.1
        t._clean_meeting(c, job)
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.30)
    w.report("pode1")
    assert t._clean_meeting(c, job)[0] is None


@pytest.mark.parametrize("on", [False, True])
def test_the_first_pose_after_a_silence_that_comes_closer_is_closing(on):
    """자세가 2 x move_retry_wait_s 넘게 끊겼다가 더 가까이 오면 그 첫 자세에서 다가옴으로 본다(끔과 같다).
    앞 판단과 가장 가까운 거리는 버려도, 견줄 앞 자리는 버리지 않는다."""
    w, here, sign = _closing_scene(on, 0.03 if on else 0.0)
    t, job, p = w.t, w.job, w.params
    c, m = t._robots[CLEANER_NAME], t._robots["pode1"]
    assert t._clean_meeting(c, job)[0] is None  # 0.40 m: 문턱 밖
    for _ in range(round((2 * p.move_retry_wait_s + 1.0) / 0.1)):
        w.now += 0.1
        t._clean_meeting(c, job)
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.25)
    w.report("pode1")
    other, why = t._clean_meeting(c, job)
    assert other is m and "closes in" in why
