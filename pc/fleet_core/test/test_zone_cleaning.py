"""청소 로봇 실행부(cleaning.py): 역할, 줄 보내기, BLOCKED 기다림, 우회, 빈틈, 미루기.

교통 층(ZoneTraffic)만 v7 지도로 세우고 보고와 결과를 손으로 넣는다. 로봇은 움직이지 않으니
보고 자리를 시험이 정한다.
"""
from __future__ import annotations

import json
from dataclasses import replace
import math
from types import SimpleNamespace

import numpy as np
import pytest
from fleet_core.common.commands import (CancelCmd, DispatchResult, EventOut, MoveCmd, MoveOrderCmd,
                                      OrderRecord)
from fleet_core.common.params import load_params
from fleet_core.fleet_map import load_fleet_map
from fleet_core.manager import FleetManager
from fleet_core.traffic.zone.cleaning import CLEANER, LINES, TRANSPORT
from fleet_core.traffic.zone.controller import ZoneTraffic

CLEANER_NAME = "pode3"


class World:
    def __init__(self, starts=None, params=None):
        self.now = 0.0
        self.site = load_fleet_map("v7")
        # 운반 로봇은 도크 자리까지 몰고 가는 흐름(되돌림)으로 둔다 (S7-2)
        self.params = replace(params or load_params(), dock_front=False)
        self.starts = starts or {CLEANER_NAME: "P-1"}
        self.t = ZoneTraffic(self.site, self.params, list(self.starts), lambda: self.now,
                             cleaners=(CLEANER_NAME,))
        self.pos = {name: self.site.node_pose(node) for name, node in self.starts.items()}
        self.state = dict.fromkeys(self.starts, "IDLE")
        self.out: list = []

    @property
    def job(self):
        return self.t._cleaners[CLEANER_NAME]

    def report(self, name=CLEANER_NAME, obstacle=None):
        x, y = self.pos[name]
        self.t.on_robot_state(name, x, y, 0.0, self.state[name], obstacle=obstacle)

    def step(self, dt=0.1, obstacle=None):
        self.now += dt
        for name in self.starts:
            self.report(name, obstacle if name == CLEANER_NAME else None)
        self.out += self.t.tick()

    def events(self, code):
        return [o for o in self.out if isinstance(o, EventOut) and o.code == code]

    def moves(self, mode=None):
        return [o for o in self.out if isinstance(o, MoveCmd) and o.robot == CLEANER_NAME
                and (mode is None or o.mode == mode)]

    def finish(self, goal_id, success=True, reason=""):
        self.t.on_move_result(CLEANER_NAME, goal_id, success, reason)
        self.out += self.t.take_output()

    def to_line(self, k=None):
        """나가기를 끝내고 줄 k(기본: 앞 0.8 m 띠가 금지 구역에 안 닿는 가장 긴 줄)를 첫 줄로 받아 그 시작점에 선다."""
        self.step()
        out = self.moves()[-1]
        self.pos[CLEANER_NAME] = (out.x, out.y)
        self.finish(out.goal_id)
        job = self.job
        if k is None:
            half = self.params.footprint_radius_m + self.params.clean_detour_margin_m / 2
            open_lines = [i for i, (a, b) in enumerate(job.segs) if not self.t._strip_refusal(
                [self.at(a, b, 0.0), self.at(a, b, min(math.dist(a, b), 0.8))], half)]
            k = max(open_lines, key=lambda i: math.dist(*job.segs[i]))
        job.queue = [k] + [i for i in job.queue if i != k]
        self.step()
        line = self.moves()[-1]
        assert job.stage == LINES and job.leg.line == k
        a, b = job.segs[k]
        self.pos[CLEANER_NAME] = a
        self.state[CLEANER_NAME] = "MOVING"
        self.step()
        return k, a, b, line

    def east_line(self):
        """위 통로에서 동쪽으로 가는 가장 긴 줄(충전 칸과 남쪽 통로의 운반 로봇에서 멀다)."""
        lines = self.t._clean_plan.lines
        return max((k for k, (a, b) in enumerate(lines) if a[0] < b[0] and a[1] > 0.5),
                   key=lambda k: math.dist(*lines[k]))

    def at(self, a, b, s):
        span = math.dist(a, b)
        return (a[0] + (b[0] - a[0]) * s / span, a[1] + (b[1] - a[1]) * s / span)


def _blocked(w, seconds, obstacle=None):
    w.state[CLEANER_NAME] = "BLOCKED"
    for _ in range(round(seconds / 0.1)):
        w.step(obstacle=obstacle)


# ---- 역할 ----
def test_roles_and_cleaner_refuses_calls():
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"})
    assert w.t.role(CLEANER_NAME) == CLEANER and w.t.role("pode1") == TRANSPORT
    w.step()
    w.t.on_dispatch(77, "WORK", CLEANER_NAME)
    w.out += w.t.take_output()
    answers = [o for o in w.out if isinstance(o, DispatchResult) and o.goal_id == 77]
    assert answers and not answers[0].success
    assert not [o for o in w.out if isinstance(o, MoveOrderCmd) and o.robot == CLEANER_NAME]


def test_cleaner_priority_is_lowest():
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"})
    robots = w.t._robots
    assert robots[CLEANER_NAME].sent_priority == 0
    assert robots["pode1"].sent_priority > 0


def test_one_cleaner_only_and_known_names():
    site, params = load_fleet_map("v7"), load_params()
    with pytest.raises(ValueError):
        ZoneTraffic(site, params, ["pode1", "pode2"], lambda: 0.0, cleaners=("pode1", "pode2"))
    with pytest.raises(ValueError):
        ZoneTraffic(site, params, ["pode1"], lambda: 0.0, cleaners=("pode9",))


def test_home_is_closed_to_transports():
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"})
    m = w.t._robots["pode1"]
    assert "P-1" in w.t._reserved(m)
    assert not w.t._reserved(w.t._robots[CLEANER_NAME])


def test_cleaner_cannot_take_dock_or_lane_zones():
    w = World()
    barred = [z.id for z in w.site.zones.values() if z.kind != "shared"]
    assert barred and w.t._barred(barred[:1], [])


# ---- 줄 보내기 ----
def test_lines_are_follow_path_in_the_floor_zone():
    w = World()
    k, a, b, line = w.to_line()
    assert line.mode == "follow_path" and line.path
    assert math.dist((line.x, line.y), b) < 1e-6
    for node in w.job.leg.nodes:
        assert w.site.zones[w.site.nodes[node].zone].kind == "shared"


def test_a_line_goal_not_sent_is_sent_again():
    w = World()
    k, a, b, line = w.to_line()
    w.t.on_goal_not_sent(CLEANER_NAME, line.goal_id)
    for _ in range(round(w.params.move_retry_wait_s / 0.1) + 2):
        w.step()
    again = w.moves("follow_path")[-1]
    assert again.goal_id != line.goal_id and again.target_id == f"clean_line_{k}"


def test_a_rejected_detour_puts_its_line_back():
    w = World()
    k, a, b, line = w.to_line()
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    _blocked(w, w.params.clean_blocked_s + 0.3, obstacle=(*w.at(a, b, 0.2), "unknown"))
    nav = w.moves("nav_goal")[-1]
    w.t.on_goal_rejected(CLEANER_NAME, nav.goal_id)
    w.state[CLEANER_NAME] = "IDLE"
    for _ in range(round(w.params.move_retry_wait_s / 0.1) + 2):
        w.step()
    assert w.job.detour is None
    assert w.moves("follow_path")[-1].target_id == f"clean_line_{k}"


def test_a_late_answer_of_a_withdrawn_goal_is_dropped():
    w = World()
    k, a, b, line = w.to_line()
    m = w.t._robots[CLEANER_NAME]
    w.t._cancel_goal(m)
    w.t.on_goal_rejected(CLEANER_NAME, line.goal_id)
    w.out += w.t.take_output()
    assert m.attempts == 0 and not w.events("GOAL_RETRY")


def test_a_goal_not_sent_lets_go_of_its_nodes():
    w = World()
    k, a, b, line = w.to_line()
    held = set(w.t.grants.nodes_of(CLEANER_NAME))
    w.t.on_goal_not_sent(CLEANER_NAME, line.goal_id)
    m = w.t._robots[CLEANER_NAME]
    left = set(w.t.grants.nodes_of(CLEANER_NAME))
    assert left <= held
    # 둘레 밖에 남는 것은 그 지점을 지나야만 나갈 수 있는 길목뿐이다(막다른 자리)
    reach, here, plan = w.params.clean_reach_m, (m.x, m.y), w.t._clean_plan
    assert all(w.t._gap(m, node) <= reach or plan.shut_in(here, w.t.site.node_pose(node), reach)
               for node in left)
    assert {"O_IN", "E-2"} <= held - left


def test_the_cleaner_is_not_placed_in_a_dock_or_lane_zone():
    site = load_fleet_map("v7")
    dock = next(n for n, node in site.nodes.items()
                if node.zone and site.zones[node.zone].kind != "shared")
    w = World({CLEANER_NAME: dock})
    w.step()
    m = w.t._robots[CLEANER_NAME]
    assert not m.placed and not w.t.grants.nodes_of(CLEANER_NAME)


def test_the_cleaner_is_not_placed_when_it_stands_in_a_dock_zone_near_a_shared_node():
    w = World()
    # 12-14 OUT_DOCK을 [0, 0.785, 0.42, 0.98]로 줄인 뒤의 동쪽 아래 모서리 안(전 (0.49, 0.77))
    w.pos[CLEANER_NAME] = (0.41, 0.79)
    zone = w.site.zone_at(0.41, 0.79)
    assert zone is not None and w.site.zones[zone].kind != "shared"
    w.step()
    assert not w.t._robots[CLEANER_NAME].placed


def test_a_transport_does_not_step_up_onto_the_cleaner_home():
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"})
    m = w.t._robots["pode1"]
    m.node = "P-2"
    station = SimpleNamespace(line=True, queue=("P-1", "P-2"))
    assert w.t._line_step(m, station) is None


# ---- BLOCKED 기다림 ----
def test_wait_short_block_does_nothing():
    w = World()
    k, a, b, line = w.to_line()
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    _blocked(w, 1.5)
    assert w.events("BLOCKED_WAIT")
    assert not [o for o in w.out if isinstance(o, CancelCmd)]
    assert not w.events("CLEAN_DETOUR")


def test_wait_ends_when_progress_moves_on():
    """보고가 BLOCKED로 남아도(hold) 진행점이 나아가면 우회하지 않는다."""
    w = World()
    k, a, b, line = w.to_line()
    w.state[CLEANER_NAME] = "BLOCKED"
    n = round((w.params.clean_blocked_s + 1.0) / 0.1)
    for i in range(n):
        w.pos[CLEANER_NAME] = w.at(a, b, 0.1 + 0.3 * i / n)
        w.step()
    assert not [o for o in w.out if isinstance(o, CancelCmd)]
    assert not w.events("CLEAN_DETOUR")


def test_local_yield_is_not_counted():
    w = World()
    k, a, b, line = w.to_line()
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    # 영역 줄은 짧아서 0.5 m 앞을 장애물로 보면 복귀점이 줄 밖이다: 장애물 자리를 준다
    seen = (*w.at(a, b, 0.2), "unknown")
    short = w.params.clean_blocked_s - 0.5
    _blocked(w, short, obstacle=seen)
    w.state[CLEANER_NAME] = "RECOVERING"
    for _ in range(10):
        w.step()
    _blocked(w, short, obstacle=seen)
    assert not w.events("CLEAN_DETOUR")
    _blocked(w, 0.8, obstacle=seen)
    assert w.events("CLEAN_DETOUR")


# ---- 우회 ----
def test_detour_goes_to_a_return_point_past_the_obstacle_and_leaves_a_gap():
    w = World()
    k, a, b, line = w.to_line()
    p = w.params
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    seen = w.at(a, b, 0.25)
    _blocked(w, w.params.clean_blocked_s + 0.3, obstacle=(*seen, "unknown"))
    cancels = [o for o in w.out if isinstance(o, CancelCmd)]
    assert [c.goal_id for c in cancels] == [line.goal_id]
    nav = w.moves("nav_goal")
    assert len(nav) == 1 and w.events("CLEAN_DETOUR")
    back = (nav[0].x, nav[0].y)
    span = math.dist(a, b)
    s_back = math.dist(a, back)
    assert s_back >= 0.25 + p.footprint_radius_m + p.clean_detour_margin_m - 1e-6
    assert s_back <= span + 1e-6
    # 우회 goal도 같은 goal 수명이다
    m = w.t._robots[CLEANER_NAME]
    assert m.goal is not None and m.goal.id == nav[0].goal_id
    d = w.job.detour
    assert math.dist(d.start, w.at(a, b, 0.1)) < 1e-6 and d.back == back
    # 옆으로 비켜 돌아간다: 0.1~0.15는 줄 위, 그 뒤는 줄에서 0.2 m 옆
    w.state[CLEANER_NAME] = "MOVING"
    nx, ny = -(b[1] - a[1]) / span, (b[0] - a[0]) / span
    for i in range(6):
        w.pos[CLEANER_NAME] = w.at(a, b, 0.1 + 0.01 * i)
        w.step()
    for s in (0.2, 0.3, 0.4, s_back - 0.05):
        x, y = w.at(a, b, s)
        w.pos[CLEANER_NAME] = (x + 0.2 * nx, y + 0.2 * ny)
        w.step()
    w.pos[CLEANER_NAME] = back
    w.step()
    # 취소한 줄 goal의 늦은 결과는 버린다
    w.finish(line.goal_id, False, "CANCELED")
    assert w.job.detour is not None
    w.finish(nav[0].goal_id)
    gaps = w.events("CLEAN_GAP")
    assert len(gaps) == 1 and len(w.job.gaps) == 1
    g0, g1 = w.job.gaps[0]
    # 받은 위치로 덮인 진행점 근처는 빈틈이 아니다
    assert math.dist(a, g0) > 0.1 + 0.02
    assert math.dist(a, g1) <= s_back + 1e-6
    # 복귀점부터 남은 줄을 FOLLOW_PATH로 잇는다
    w.step()
    rest = w.moves("follow_path")[-1]
    assert math.dist((rest.x, rest.y), b) < 1e-6
    assert math.dist(rest.path[0][:2], back) < 1e-6


def test_gap_becomes_a_short_line_next_lap():
    w = World()
    k, a, b, line = w.to_line()
    w.job.gaps.append((w.at(a, b, 0.2), w.at(a, b, 0.4)))
    count = len(w.job.segs)
    w.job.stage, w.job.queue, w.job.waiting, w.job.leg = "home", [], [], None
    w.t._cancel_goal(w.t._robots[CLEANER_NAME])
    w.job.goal_id = None
    w.pos[CLEANER_NAME] = w.site.node_pose("P-1")
    w.state[CLEANER_NAME] = "IDLE"
    w.step()
    w.step()
    starts = w.events("CLEAN_LAP_START")
    assert "(1 gaps)" in starts[-1].detail
    assert len(w.job.segs) == count + 1 and w.job.gaps == []


def test_without_an_obstacle_point_looks_half_a_metre_ahead():
    w = World()
    k, a, b, line = w.to_line()
    p = w.params
    w.pos[CLEANER_NAME] = w.at(a, b, 0.05)
    _blocked(w, w.params.clean_blocked_s + 0.3)
    nav = w.moves("nav_goal")
    if math.dist(a, b) < 0.05 + p.clean_block_look_m + p.footprint_radius_m + p.clean_detour_margin_m:
        assert w.events("CLEAN_DETOUR_FAILED")
        return
    assert nav
    assert math.dist(a, (nav[0].x, nav[0].y)) >= (0.05 + p.clean_block_look_m
                                                  + p.footprint_radius_m
                                                  + p.clean_detour_margin_m - 1e-6)


def test_no_return_point_defers_the_line():
    w = World()
    k, a, b, line = w.to_line()
    span = math.dist(a, b)
    w.pos[CLEANER_NAME] = w.at(a, b, span - 0.1)
    _blocked(w, w.params.clean_blocked_s + 0.3, obstacle=(*w.at(a, b, span - 0.02), "unknown"))
    failed = w.events("CLEAN_DETOUR_FAILED")
    assert failed and "no free return point" in failed[0].detail
    assert w.events("CLEAN_LINE_DEFERRED") and not w.moves("nav_goal")
    assert k in w.job.waiting


def test_failed_detour_goal_defers_the_line():
    w = World()
    k, a, b, line = w.to_line()
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    _blocked(w, w.params.clean_blocked_s + 0.3, obstacle=(*w.at(a, b, 0.2), "unknown"))
    nav = w.moves("nav_goal")[0]
    w.finish(nav.goal_id, False, "NAV_ABORTED")
    assert w.events("CLEAN_DETOUR_FAILED") and w.events("CLEAN_LINE_DEFERRED")
    assert w.job.detour is None and k in w.job.waiting and not w.job.gaps


def test_blocked_again_moves_the_return_point_once_then_defers():
    w = World()
    k, a, b, line = w.to_line()
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    _blocked(w, w.params.clean_blocked_s + 0.3, obstacle=(*w.at(a, b, 0.2), "unknown"))
    first = w.moves("nav_goal")[-1]
    w.state[CLEANER_NAME] = "MOVING"
    w.step()
    _blocked(w, w.params.clean_blocked_s + 0.3)
    second = w.moves("nav_goal")
    if len(second) == 1:  # 줄이 짧아 더 옮길 곳이 없다
        assert w.events("CLEAN_DETOUR_FAILED")
        return
    assert math.dist(a, (second[-1].x, second[-1].y)) > math.dist(a, (first.x, first.y))
    assert first.goal_id in [c.goal_id for c in w.out if isinstance(c, CancelCmd)]
    w.state[CLEANER_NAME] = "MOVING"
    w.step()
    _blocked(w, w.params.clean_blocked_s + 0.3)
    assert len(w.moves("nav_goal")) == 2
    assert "again" in w.events("CLEAN_DETOUR_FAILED")[-1].detail
    assert k in w.job.waiting and w.job.detour is None


def test_a_person_stop_does_not_cancel_the_detour():
    """사람 앞에서 최대 3초 서는 동안 우회를 취소하면 로봇이 돌아가기 전에 끊긴다(12-24 실물)."""
    w = World()
    k, a, b, line = w.to_line()
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    _blocked(w, w.params.clean_blocked_s + 0.3, obstacle=(*w.at(a, b, 0.2), "unknown"))
    detour = w.moves("nav_goal")[-1]
    w.state[CLEANER_NAME] = "MOVING"
    w.step()
    _blocked(w, 3.4)  # 정지 3초 + 상태 보고 지연
    w.state[CLEANER_NAME] = "MOVING"
    w.step()
    assert detour.goal_id not in [c.goal_id for c in w.out if isinstance(c, CancelCmd)]
    assert not w.events("CLEAN_DETOUR_FAILED") and w.moves("nav_goal")[-1] is detour


def test_a_transport_in_the_way_is_not_detoured():
    w = World({"pode1": "P-2", CLEANER_NAME: "P-1"})
    k, a, b, line = w.to_line()
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    w.pos["pode1"] = w.at(a, b, 0.3)
    w.state["pode1"] = "MOVING"
    _blocked(w, w.params.clean_blocked_s + 0.3, obstacle=(*w.at(a, b, 0.2), "unknown"))
    assert not w.moves("nav_goal") and not w.events("CLEAN_DETOUR")
    assert any(f"line {k} (1): blocked for 4 s by pode1" in e.detail
               for e in w.events("CLEAN_LINE_DEFERRED"))


def test_detour_strip_must_stay_off_keepouts():
    w = World()
    rect = next(r for z in w.site.zones.values() if z.kind != "shared" for r in z.rects)
    inside = ((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)
    assert w.t._strip_refusal([inside, (inside[0] + 0.01, inside[1])], 0.1)


# ---- 기록 머리 ----
def test_the_record_head_names_the_cleaner():
    site = load_fleet_map("v7")
    core = FleetManager(site, load_params(), ["pode1", "pode2", CLEANER_NAME], lambda: 0.0,
                        (CLEANER_NAME,))
    written = []
    core.record_to(written.append)
    assert json.loads(written[0])["cleaners"] == [CLEANER_NAME]
    plain = FleetManager(site, load_params(), ["pode1", "pode2"], lambda: 0.0)
    written = []
    plain.record_to(written.append)
    assert "cleaners" not in json.loads(written[0])


# ---- 성공 결과의 도착 확인: 운반과 같은 arrival_tolerance_m, arrival_settle_s ----
KINDS = ("out", "line", "detour", "back_nav", "back", "bay_in")


def _leg_of(w, kind):
    """kind 다리를 보낸 상태로 만들고 (goal 번호, 끝 점, 결과 넣는 함수)를 돌려준다."""
    if kind == "out":
        w.step()
        cmd = w.moves()[-1]
        return cmd.goal_id, (cmd.x, cmd.y), w.finish
    k, a, b, line = w.to_line()
    if kind == "line":
        return line.goal_id, b, w.finish
    if kind == "detour":
        w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
        _blocked(w, w.params.clean_blocked_s + 0.3, obstacle=(*w.at(a, b, 0.2), "unknown"))
        nav = w.moves("nav_goal")[-1]
        w.state[CLEANER_NAME] = "MOVING"
        return nav.goal_id, (nav.x, nav.y), w.finish
    w.job.queue, w.job.waiting = [], []
    w.job.edge_lap = w.job.lap  # 가장자리는 이미 돌았다
    w.job.back_nav = kind == "back_nav"
    w.pos[CLEANER_NAME] = b
    w.finish(line.goal_id)
    w.step()
    assert w.job.leg.kind == ("back_nav" if kind == "back_nav" else "back")
    back = w.moves()[-1]
    if kind != "bay_in":
        return back.goal_id, (back.x, back.y), w.finish
    w.pos[CLEANER_NAME] = (back.x, back.y)
    w.finish(back.goal_id)
    w.step()
    assert w.job.leg.kind == "bay_in"

    def retreat(goal_id, success=True, reason=""):
        w.t.on_retreat_result(CLEANER_NAME, goal_id, success, reason)
        w.out += w.t.take_output()
    return w.job.goal_id, w.job.leg.points[-1], retreat


def _short_of(end):
    return (end[0] - 0.12, end[1] - 0.12)


@pytest.mark.parametrize("kind", KINDS)
def test_an_early_success_waits_for_the_arrival_report(kind):
    w = World()
    goal_id, end, result = _leg_of(w, kind)
    w.state[CLEANER_NAME] = "IDLE"
    w.pos[CLEANER_NAME] = _short_of(end)
    w.step()
    done = len(w.events("CLEAN_LINE_DONE")) + len(w.events("CLEAN_LAP_DONE"))
    result(goal_id)
    for _ in range(3):
        w.step()
    assert w.job.goal_id == goal_id
    assert len(w.events("CLEAN_LINE_DONE")) + len(w.events("CLEAN_LAP_DONE")) == done
    w.pos[CLEANER_NAME] = end
    w.step()
    assert w.job.goal_id != goal_id
    assert not w.events("GOAL_RETRY") and not [
        e for e in w.events("CLEAN_LINE_DEFERRED") if "NOT_AT_TARGET" in e.detail]


@pytest.mark.parametrize("kind", KINDS)
def test_an_early_success_without_arrival_fails_as_not_at_target(kind):
    w = World()
    goal_id, end, result = _leg_of(w, kind)
    w.state[CLEANER_NAME] = "IDLE"
    w.pos[CLEANER_NAME] = _short_of(end)
    w.step()
    result(goal_id)
    for _ in range(round(w.params.arrival_settle_s / 0.1) + 2):
        w.step()
    assert w.job.goal_id != goal_id
    if kind in ("line", "detour"):
        assert any("NOT_AT_TARGET" in e.detail for e in w.events("CLEAN_LINE_DEFERRED"))
    else:
        assert any("NOT_AT_TARGET" in e.detail for e in w.events("GOAL_RETRY"))
        assert not w.events("CLEAN_LAP_DONE")


# ---- 출발점에서 닿지 않는 빈칸: 길과 막다른 자리 판단에 쓰지 않는다 ----
def test_a_cell_the_start_cannot_reach_is_not_used_for_ways_or_pockets():
    plan = World().t._clean_plan
    alone = (0.6125, 0.2875)  # v7: 남쪽 서쪽 진열대 모서리 옆에 홀로 남은 빈칸
    i, j = plan.grid.cell(alone)
    assert plan.grid.free[j, i] and not plan.free[j, i]
    send, check = plan.way(alone, plan.start)
    assert send[0] == alone and check[-1] == pytest.approx(plan.start)
    assert plan.steps(alone)[plan.grid.cell(plan.start)[1], plan.grid.cell(plan.start)[0]] < 1e9
    assert not plan.shut_in(alone, (1.66, 0.15), 0.18)


# ---- 같은 away로 잇달아 찾는 길: 빈칸 마스크를 한 번만 셈하고 길은 셈할 때와 같다 ----
def test_ways_with_the_same_away_reuse_one_mask_and_find_the_same_paths():
    plan = World().t._clean_plan
    cov, here = plan.cov, plan.start
    js, iz = np.nonzero(plan.free)
    free_at = [plan.grid.centre((int(iz[k]), int(js[k]))) for k in range(0, len(js), max(1, len(js) // 12))]
    away = [(free_at[5], 0.12), (free_at[8], 0.1)]
    spots = [q for q in free_at if all(math.dist(q, c) > 0.25 for c, _ in away)
             and math.dist(q, here) > 0.25][:4]
    whole = cov._keep_away(plan.grid, plan.free, away)
    masks, found = [], 0
    for to in spots:
        for straighten in (True, False):
            try:
                got = plan.way(here, to, away, straighten)
            except ValueError:
                got = None
            masks.append(plan._kept_memo[1])
            try:
                pts = cov.transit(plan.grid, plan.free, here, to, plan.radius, away, straighten)
            except ValueError:
                pts = None
            assert (got[1] if got else None) == pts, to
            found += pts is not None
    assert found >= 4  # 길을 실제로 찾은 경우를 견준다
    assert all(mk is masks[0] for mk in masks)  # 같은 away면 다시 셈하지 않는다
    assert np.array_equal(masks[0], whole) and not masks[0].flags.writeable
    plan.way(here, spots[0], away[:1])  # away가 바뀌면 새로 셈한다
    assert plan._kept_memo[1] is not masks[0]
    assert np.array_equal(plan._kept_memo[1], cov._keep_away(plan.grid, plan.free, away[:1]))
    assert plan.way(here, spots[0]) == plan.way(here, spots[0], ())  # away 없으면 마스크를 쓰지 않는다


# ---- 연결 길: 멈춤 오차로 reach 안에 선 자리 ----
def test_a_stop_just_inside_reach_still_joins_the_next_lines():
    """칸은 빈칸이어도 지금 자리가 reach 안이면 가장 가까운 빈칸 중심부터 검사해 다음 줄로 간다."""
    w = World()
    plan, job = w.t._clean_plan, w.job
    here = (0.598, 0.338)  # 남쪽 진열대 서쪽 모서리에서 0.109 m(진열대에서 떨어질 0.113 m 안)
    cell = plan.grid.cell(here)
    assert plan.free[cell[1], cell[0]] and not plan.clear([here])
    w.pos[CLEANER_NAME] = here
    w.report()
    m = w.t._robots[CLEANER_NAME]
    job.segs = list(plan.lines)
    for k in range(len(plan.lines)):
        leg = w.t._line_leg(m, job, k)
        assert leg is not None, k
        assert math.dist(leg.points[0], here) < 1e-9


# ---- 바퀴 수 끝(clean_max_laps): 0이면 지금처럼 다음 바퀴, 1 이상이면 그만큼 마친 뒤 집에 선다 ----
def _first_lap_done_at_home(max_laps):
    from dataclasses import replace
    w = World(params=replace(load_params(), clean_max_laps=max_laps))
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1
    out = w.moves()[-1]
    w.pos[CLEANER_NAME] = (out.x, out.y)
    w.report()
    w.finish(out.goal_id)
    assert w.t._robots[CLEANER_NAME].goal is None
    w.t._clean_lap_done(w.t._robots[CLEANER_NAME], w.job)
    w.pos[CLEANER_NAME] = w.site.node_pose("P-1")
    return w


@pytest.mark.parametrize("max_laps", [0, 2])
def test_the_next_lap_starts_at_home_unless_the_laps_are_done(max_laps):
    w = _first_lap_done_at_home(max_laps)
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 2 and w.job.lap == 2
    assert not w.events("CLEAN_LAPS_END")


def test_after_clean_max_laps_the_cleaner_stays_home_and_says_so_once():
    w = _first_lap_done_at_home(1)
    n = len(w.moves())
    for _ in range(20):
        w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1 and w.job.lap == 1
    assert len(w.moves()) == n
    ends = w.events("CLEAN_LAPS_END")
    assert len(ends) == 1 and "P-1" in ends[0].detail


def test_a_negative_clean_max_laps_is_refused():
    from dataclasses import replace
    with pytest.raises(ValueError, match="clean_max_laps"):
        replace(load_params(), clean_max_laps=-1)


@pytest.mark.parametrize("max_laps", [0, 1])
def test_a_lap_with_skipped_lines_goes_home_when_the_laps_are_done(max_laps):
    """포기한 줄이 남으면 집에 가지 않고 다음 바퀴를 잇는다. 정한 바퀴 수를 마쳤으면 집으로."""
    from dataclasses import replace
    from fleet_core.traffic.zone.cleaning import BACK
    w = World(params=replace(load_params(), clean_max_laps=max_laps))
    w.to_line()
    job, m = w.job, w.t._robots[CLEANER_NAME]
    job.queue, job.waiting, job.skipped = [], [], [1]
    job.lap_since = w.now - 1.0
    w.t._clean_line(m, job, w.now)
    w.out += w.t.take_output()
    if max_laps == 0:
        assert job.lap == 2 and len(w.events("CLEAN_LAP_START")) == 2
    else:
        assert job.stage == BACK and job.lap == 1 and len(w.events("CLEAN_LAP_START")) == 1


# ---- clean_wait_run_mode: 켜면 첫 운영 상태(주문 보드)를 받기 전에는 바퀴를 시작하지 않는다 ----
@pytest.mark.parametrize("first", ["STOP", "RUN"])
def test_with_clean_wait_run_mode_the_lap_waits_for_the_first_run_mode(first):
    from dataclasses import replace
    w = World(params=replace(load_params(), clean_wait_run_mode=True))
    for _ in range(5):
        w.step()
    assert not w.events("CLEAN_LAP_START") and not w.moves()
    w.t.on_run_mode(first)
    w.step()
    assert bool(w.events("CLEAN_LAP_START")) == (first == "RUN")
    w.t.on_run_mode("RUN")
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1 and w.moves()


def test_without_clean_wait_run_mode_the_lap_starts_before_any_run_mode():
    w = World()
    assert w.params.clean_wait_run_mode is False
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1


# ---- clean_wait_first_order: 켜면 주문판에 첫 주문이 보이기 전에는 바퀴를 시작하지 않는다 ----
ORDER = OrderRecord("O-1", {"mentos": 1})


def test_with_clean_wait_first_order_the_lap_waits_for_the_first_order():
    from dataclasses import replace
    w = World(params=replace(load_params(), clean_wait_first_order=True))
    for _ in range(5):
        w.step()
    assert not w.events("CLEAN_LAP_START") and not w.moves()
    assert len(w.events("CLEAN_WAIT_ORDER")) == 1
    w.t.on_work_seen(False)
    w.step()
    assert not w.events("CLEAN_LAP_START")
    w.t.on_work_seen(True)
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1 and w.moves()


def test_the_first_order_is_remembered_after_the_board_empties():
    from dataclasses import replace
    w = World(params=replace(load_params(), clean_wait_first_order=True))
    w.t.on_work_seen(True)
    w.t.on_work_seen(False)
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1 and not w.events("CLEAN_WAIT_ORDER")


def test_the_first_order_does_not_start_a_lap_under_stop():
    from dataclasses import replace
    w = World(params=replace(load_params(), clean_wait_first_order=True))
    w.t.on_run_mode("STOP")
    w.t.on_work_seen(True)
    w.step()
    assert not w.events("CLEAN_LAP_START")
    w.t.on_run_mode("RUN")
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1


def test_with_clean_order_delay_the_lap_starts_that_long_after_the_first_order():
    """운반 로봇과 함께 나오지 않게 첫 주문을 본 뒤 clean_order_delay_s를 기다린다. 뒤 주문은 다시 세지 않는다."""
    from dataclasses import replace
    w = World(params=replace(load_params(), clean_wait_first_order=True, clean_order_delay_s=5.0))
    w.step()
    w.t.on_work_seen(True)
    seen = w.t._clock()
    while w.t._clock() < seen + 4.5:
        w.step()
        w.t.on_work_seen(True)
        assert not w.events("CLEAN_LAP_START") and not w.moves()
    while w.t._clock() < seen + 5.5:
        w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1 and w.moves()


@pytest.mark.parametrize("delay", [0.0, 5.0])
def test_a_clock_that_jumps_back_does_not_hold_the_lap(delay):
    from dataclasses import replace
    w = World(params=replace(load_params(), clean_wait_first_order=True, clean_order_delay_s=delay))
    w.now += 1000.0
    w.t.on_work_seen(True)
    w.now -= 900.0
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1


def test_clean_order_delay_alone_does_not_hold_the_lap():
    from dataclasses import replace
    w = World(params=replace(load_params(), clean_order_delay_s=5.0))
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1


def test_without_clean_wait_first_order_the_lap_starts_with_an_empty_board():
    w = World()
    assert w.params.clean_wait_first_order is False
    w.t.on_work_seen(False)
    w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1 and not w.events("CLEAN_WAIT_ORDER")


def test_the_manager_hands_the_order_board_to_the_first_order_wait():
    from dataclasses import replace
    site = load_fleet_map("v7")
    core = FleetManager(site, replace(load_params(), clean_wait_first_order=True),
                        [CLEANER_NAME], lambda: 0.0, (CLEANER_NAME,))
    x, y = site.node_pose("P-1")

    def codes(orders):
        core.on_order_board("RUN", orders)
        core.on_robot_state(CLEANER_NAME, x, y, 0.0, "IDLE")
        return [o.code for o in core.tick() if isinstance(o, EventOut)]

    assert "CLEAN_LAP_START" not in codes([])
    assert "CLEAN_LAP_START" in codes([ORDER])


def test_a_rejected_order_board_does_not_end_the_first_order_wait():
    """검증에서 버린 주문판은 첫 주문으로 치지 않는다(관제는 앞 주문판을 그대로 둔다)."""
    from dataclasses import replace
    site = load_fleet_map("v7")
    core = FleetManager(site, replace(load_params(), clean_wait_first_order=True),
                        [CLEANER_NAME], lambda: 0.0, (CLEANER_NAME,))
    x, y = site.node_pose("P-1")

    def codes(orders):
        core.on_order_board("RUN", orders)
        core.on_robot_state(CLEANER_NAME, x, y, 0.0, "IDLE")
        return [o.code for o in core.tick() if isinstance(o, EventOut)]

    assert "CLEAN_LAP_START" not in codes([])
    after_bad = codes([ORDER, ORDER])  # 같은 주문이 두 번: 버림
    assert "INPUT_REJECTED" in after_bad and "CLEAN_LAP_START" not in after_bad
    assert "CLEAN_LAP_START" in codes([ORDER])


def _first_order_core():
    from dataclasses import replace
    site = load_fleet_map("v7")
    core = FleetManager(site, replace(load_params(), clean_wait_first_order=True),
                        [CLEANER_NAME], lambda: 0.0, (CLEANER_NAME,))
    x, y = site.node_pose("P-1")

    def codes(run_mode, orders):
        core.on_order_board(run_mode, orders)
        core.on_robot_state(CLEANER_NAME, x, y, 0.0, "IDLE")
        return [o.code for o in core.tick() if isinstance(o, EventOut)]

    return codes


def test_a_restart_that_finds_an_open_order_starts_the_lap_at_once():
    """관제를 다시 띄우면 열린(HELD) 옛 주문이 첫 주문판에 들어온다. 기다리지 않고 바로 출발한다(12-04 5차 판)."""
    first = _first_order_core()("RUN", [ORDER])
    assert "CLEAN_LAP_START" in first and "CLEAN_WAIT_ORDER" not in first


def test_an_order_board_with_a_bad_run_mode_does_not_end_the_first_order_wait():
    codes = _first_order_core()
    assert "CLEAN_LAP_START" not in codes("RUN", [])
    after_bad = codes("BOGUS", [ORDER])
    assert "INPUT_REJECTED" in after_bad and "CLEAN_LAP_START" not in after_bad
    assert "CLEAN_LAP_START" in codes("RUN", [ORDER])


def test_a_new_manager_waits_again_even_after_an_earlier_one_saw_an_order():
    """첫 주문을 봤다는 기억은 관제 안에만 있다(다시 띄우면 처음부터)."""
    assert "CLEAN_LAP_START" in _first_order_core()("RUN", [ORDER])
    assert "CLEAN_LAP_START" not in _first_order_core()("RUN", [])


def _off_home_world(**changed):
    from dataclasses import replace
    w = World({CLEANER_NAME: "P-3"}, replace(load_params(), **changed))
    for _ in range(3):
        w.step()
    return w


def test_off_home_the_cleaner_says_not_home_with_or_without_the_first_order_wait():
    off = _off_home_world()
    assert len(off.events("CLEAN_NOT_HOME")) == 1 and not off.events("CLEAN_LAP_START")
    wait = _off_home_world(clean_wait_first_order=True)
    assert len(wait.events("CLEAN_NOT_HOME")) == 1
    assert not wait.events("CLEAN_WAIT_ORDER") and not wait.events("CLEAN_LAP_START")


# ---- 모드가 맞기 전(RQ-F2): 막혀도 우회 goal을 내지 않고 기다린다. 모드가 맞으면 우회한다 ----
def test_a_blocked_cleaner_waiting_for_its_mode_does_not_detour_until_it_matches():
    w = World()
    k, a, b, line = w.to_line()
    w.pos[CLEANER_NAME] = w.at(a, b, 0.1)
    seen = w.at(a, b, 0.25)
    assert w.t.set_mode_wait(CLEANER_NAME, True)
    _blocked(w, 5.0, obstacle=(*seen, "unknown"))
    assert not [o for o in w.out if isinstance(o, CancelCmd)]
    assert w.moves("nav_goal") == [] and not w.events("CLEAN_DETOUR")
    w.t.set_mode_wait(CLEANER_NAME, False)
    _blocked(w, 0.5, obstacle=(*seen, "unknown"))
    assert len(w.moves("nav_goal")) == 1 and w.events("CLEAN_DETOUR")


def test_a_cleaner_waiting_for_its_mode_gets_no_cleaning_goal():
    w = World()
    w.t.set_mode_wait(CLEANER_NAME, True)
    for _ in range(50):
        w.step()
    assert w.moves() == []
    w.t.set_mode_wait(CLEANER_NAME, False)
    w.step()
    assert len(w.moves()) == 1
