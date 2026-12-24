"""clean_close_skip_dock: 도킹 중인 운반 로봇은 '다가오는 로봇'으로 보지 않는다.

12-23 실물 4단계(results/2026-12-23/real_1223/result.md 3.3): 도크 앞 자리에서 마커에 맞추던 운반 로봇의 자세가
조금씩 바뀌어 다가옴으로 보였고, 여유 3 cm 때문에 그 판단이 풀리지 않아 청소 로봇이 10 s 뒤 줄을 끊고 집으로 갔다.
거리로 보는 다른 검사(앞길에 로봇이 있음)는 그대로 둔다.
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest
from fleet_core.common.commands import EventOut
from fleet_core.common.params import load_params
from fleet_core.traffic.mission import DOCK
from fleet_core.traffic.zone.robots import Dispatch, Goal
from test_zone_cleaning import CLEANER_NAME, World


def _scene(on, kind=DOCK, on_pose=True):
    """줄을 닦는 청소 로봇 옆 0.29 m에 운반 로봇 pode1이 선다. kind: pode1이 지금 하는 goal의 종류."""
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"},
              replace(load_params(), clean_close_skip_dock=on, clean_close_on_pose=on_pose,
                      clean_close_margin_m=0.03 if on_pose else 0.0))
    k, a, b, line = w.to_line()
    m = w.t._robots["pode1"]
    here = w.at(a, b, 0.1)
    w.pos[CLEANER_NAME] = here
    m.goal = Goal(kind, 999, 0, "", "" if kind == DOCK else "nav_goal")
    m.phase, m.dest, m.dispatch = "TO_WORK", w.t._work, Dispatch(77, w.t._work)
    sign = 1.0 if here[1] < 0.4 else -1.0
    w.pos["pode1"] = (here[0], here[1] + sign * 0.29)
    w.step()
    return w, here, sign


def _jitter(w, here, sign, seconds):
    """pode1의 자세가 0.2 s마다 1 cm 안에서 흔들린다(실물에서 마커에 맞추는 동안의 모양)."""
    w.out.clear()
    for n in range(round(seconds / 0.1)):
        if n % 2 == 0:
            w.pos["pode1"] = (here[0], here[1] + sign * (0.28 if n % 4 == 0 else 0.29))
        w.step()
    return [o.code for o in w.out if isinstance(o, EventOut) and o.robot == CLEANER_NAME]


def test_off_is_the_default():
    assert load_params().clean_close_skip_dock is False


def test_off_reproduces_the_lap_cut_short_by_a_docking_robot():
    w, here, sign = _scene(False)
    assert w.t._clean_meeting(w.t._robots[CLEANER_NAME], w.job)[1].startswith("pode1 closes in")
    assert "CLEAN_HOME" in _jitter(w, here, sign, 12.0)


def test_on_keeps_cleaning_beside_a_docking_robot():
    w, here, sign = _scene(True)
    goal = w.job.goal_id
    codes = _jitter(w, here, sign, 12.0)
    assert "CLEAN_YIELD" not in codes and "CLEAN_HOME" not in codes
    assert goal is not None and w.job.goal_id == goal  # 보낸 줄을 거두지 않았다


@pytest.mark.parametrize("on_pose", [False, True])
def test_on_still_stops_for_a_driving_robot(on_pose):
    w, here, sign = _scene(True, kind="move", on_pose=on_pose)
    t, c = w.t, w.t._robots[CLEANER_NAME]
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.27)
    w.report("pode1")
    assert "closes in" in t._clean_meeting(c, w.job)[1]


@pytest.mark.parametrize("on_pose", [False, True])
def test_on_lets_go_of_a_closing_verdict_when_the_robot_starts_docking(on_pose):
    """달려와 다가오던 로봇이 도킹을 시작하면, 새 자세가 없어도 그 차례에 다가옴이 풀린다."""
    w, here, sign = _scene(True, kind="move", on_pose=on_pose)
    t, c, m = w.t, w.t._robots[CLEANER_NAME], w.t._robots["pode1"]
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.27)
    w.report("pode1")
    assert t._clean_meeting(c, w.job)[0] is m
    m.goal = Goal(DOCK, 1000)
    w.now += 0.1
    assert t._clean_meeting(c, w.job)[0] is None


def test_on_a_robot_that_leaves_the_dock_front_is_closing_again():
    """도킹이 끝나고 달리기 시작하면 다음 새 자세부터 전처럼 본다."""
    w, here, sign = _scene(True)
    t, c, m = w.t, w.t._robots[CLEANER_NAME], w.t._robots["pode1"]
    m.goal = Goal("move", 1001, 0, "", "nav_goal")
    w.now += 0.1
    w.pos["pode1"] = (here[0], here[1] + sign * 0.26)
    w.report("pode1")
    assert "closes in" in t._clean_meeting(c, w.job)[1]


@pytest.mark.parametrize("share", [False, True])
def test_on_still_stops_when_the_docking_robot_is_on_the_way(share):
    """도킹 중이어도 남은 줄 위에 있으면 선다(거리 검사는 그대로)."""
    w, here, sign = _scene(True)
    w.t.params = w.params = replace(w.params, clean_share=share)
    t, c = w.t, w.t._robots[CLEANER_NAME]
    end = w.job.leg.points[-1]
    d = max(abs(end[0] - here[0]), abs(end[1] - here[1]))
    w.now += 0.1
    w.pos["pode1"] = tuple(p + (q - p) * min(1.0, 0.25 / d) for p, q in zip(here, end, strict=True))
    w.report("pode1")
    other, why = t._clean_meeting(c, w.job)
    assert other is t._robots["pode1"] and "closes in" not in why


# ---- 실물 설정(홀에서 미리 서지 않기 켬): 앞길 검사가 꺼진 줄에서도 도킹 중인 로봇 앞에서는 선다 ----
# 12-23 Codex 지적 · 재현: 처음 고친 코드는 좁은 줄 11개 모두에서 도킹 중인 로봇 앞에 서지 않았다
def _real(share):
    return replace(load_params(), clean_close_skip_dock=True, clean_no_prewait=True, clean_share=share,
                   clean_close_on_pose=True, clean_close_margin_m=0.03, clean_yield_fast=True)


def _approach(k, side, share, toward=False):
    """줄 k를 달리는 동안 0.33 m 앞 · 옆 side m에 있던 로봇이 도킹을 시작한다. 선 까닭과 그때 중심 사이 거리."""
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"}, _real(share))
    _, a, b, _ = w.to_line(k)
    t, job = w.t, w.job
    c, m = t._robots[CLEANER_NAME], t._robots["pode1"]
    here, end = w.at(a, b, 0.02), job.leg.points[-1]
    span = math.dist(here, end)
    if span < 0.4:
        pytest.skip("줄이 짧다")
    u = ((end[0] - here[0]) / span, (end[1] - here[1]) / span)
    spot = (here[0] + u[0] * 0.33 - u[1] * side, here[1] + u[1] * 0.33 + u[0] * side)
    m.goal, m.route = Goal(DOCK, 999), None
    m.phase, m.dest = "TO_WORK", ""  # 도크 자리를 비워 로봇 자리만 본다(도크 쪽은 아래 시험)
    for n in range(round(span / 0.02)):
        w.now += 0.2
        w.pos[CLEANER_NAME] = w.at(here, end, min(span, 0.02 * n))
        w.report()
        w.pos["pode1"] = (spot[0], spot[1] + 0.004 * (n % 2))
        w.report("pode1")
        if job.goal_id is None:
            return "", None
        other, why = t._clean_meeting(c, job)
        if other is not None:
            return why, math.dist(w.pos[CLEANER_NAME], w.pos["pode1"])
    return "", None


@pytest.mark.parametrize("share", [False, True])
@pytest.mark.parametrize("k", range(14))
def test_real_settings_stop_before_a_docking_robot_on_the_line(k, share):
    why, gap = _approach(k, 0.0, share)
    assert why and gap >= 0.20, (why, gap)  # 몸통 반지름 둘(0.17) + 여유 3 cm 밖에서 선다


@pytest.mark.parametrize("k", range(14))
def test_real_settings_pass_a_docking_robot_beside_the_line(k):
    assert _approach(k, 0.23, False) == ("", None)


def test_real_settings_stop_when_the_dock_is_across_the_way(monkeypatch):
    """로봇은 옆에 있지만 들어갈 도크가 남은 길 쪽이면 선다."""
    w, here, sign = _scene(True)
    t, c, m = w.t, w.t._robots[CLEANER_NAME], w.t._robots["pode1"]
    assert t._clean_meeting(c, w.job)[0] is None
    m.docking_to = "P-3"
    monkeypatch.setitem(t.site.nodes, "P-3", replace(t.site.nodes["P-3"], x=here[0], y=here[1] - sign * 0.10))
    other, why = t._clean_meeting(c, w.job)
    assert other is m and "docking" in why


def test_real_settings_stop_when_the_dock_way_crosses_a_shared_line(monkeypatch):
    """넓은 줄(앞 띠만 봄)에서도 로봇 자리는 띠 밖이지만 도크로 들어가는 길이 앞 띠를 가로지르면 선다."""
    seen = 0
    for k in range(14):
        w = World({"pode1": "P-2", CLEANER_NAME: "P-1"}, _real(True))
        _, a, b, _ = w.to_line(k)
        t, job = w.t, w.job
        c, m = t._robots[CLEANER_NAME], t._robots["pode1"]
        here, end = w.at(a, b, 0.02), job.leg.points[-1]
        w.pos[CLEANER_NAME] = here
        w.now += 0.2
        w.report()
        if t._share_band(c, job) is None:
            continue
        span = math.dist(here, end)
        u = ((end[0] - here[0]) / span, (end[1] - here[1]) / span)
        side = 0.22
        w.pos["pode1"] = (here[0] + u[0] * 0.10 - u[1] * side, here[1] + u[1] * 0.10 + u[0] * side)
        m.goal, m.route, m.phase, m.dest = Goal(DOCK, 999), None, "TO_WORK", ""
        w.report("pode1")
        assert t._clean_meeting(c, job)[0] is None  # 도크가 없으면 옆에 선 로봇일 뿐이다
        monkeypatch.setitem(t.site.nodes, "P-3", replace(
            t.site.nodes["P-3"], x=here[0] + u[0] * 0.10 + u[1] * 0.10, y=here[1] + u[1] * 0.10 - u[0] * 0.10))
        m.docking_to = "P-3"
        other, why = t._clean_meeting(c, job)
        assert other is m and "docking" in why, k
        seen += 1
    assert seen
