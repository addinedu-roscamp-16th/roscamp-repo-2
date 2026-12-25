"""청소 로봇 앞 띠 나눠 쓰기(clean_share): 넓은 곳 판정, 앞 띠 쥐기, 보내기 · 만남 검사, 운반 로봇 길 막기.

v7 교통 층에 운반 pode1과 청소 pode3을 놓고 다리 · 자리 · goal을 손으로 정해 검사 함수를 바로 부른다.
설계 docs/clean_share_design_2026-12-13.md.
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from fleet_core.common.params import load_params
from fleet_core.fleet_map import load_fleet_map
from fleet_core.traffic.zone import clean_share as cs
from fleet_core.traffic.zone.cleaning import LINE, LINES
from fleet_core.traffic.zone.controller import ZoneTraffic
from fleet_core.traffic.zone.robots import Goal
from fleet_core.traffic.zone.routes import Route

# 진열대 서쪽 줄(v7 청소 줄 2와 같은 높이): 동쪽으로 간다. 실제 기준 폭 0.45에서는 좁은 곳이라
# 시험은 기준 폭을 LOOSE_WIDTH_M으로 낮춰 넓은 곳으로 쓴다(검사 함수의 동작을 보는 시험)
WIDE = [(0.138, 0.488), (0.613, 0.488)]
LOOSE_WIDTH_M = 0.38
# 진열대 서쪽 줄(v7 청소 줄 4와 같은 높이): 실제 기준 폭에서도 넓은 곳
WEST4 = [(0.1375, 0.6625), (0.5875, 0.6625)]
# 칸 입구 줄 E-1 · E-2 · E-3(y 0.24) 위를 지나는 넓은 곳 줄(v7 청소 줄 0과 같은 높이)
WEST0 = [(0.138, 0.312), (0.588, 0.312)]
# 가운데 통로 줄(v7 청소 줄 8과 같은 높이): 폭 0.35
AISLE = [(1.163, 0.537), (0.663, 0.537)]


def _traffic(share=True, pode1=(1.66, 0.15), clock=None, **changes):
    """두 로봇을 집 자리(P-2, P-1)에 세운 뒤 운반 로봇을 pode1 자리로 옮긴다(쥔 지점 · goal 없음).
    clock: [지금 시각] 목록(시험이 바꿔 가며 쓴다). 없으면 0. 기준 폭은 따로 주지 않으면 LOOSE_WIDTH_M."""
    site = load_fleet_map("v7")
    changes.setdefault("clean_share_width_m", LOOSE_WIDTH_M)
    params = replace(load_params(), clean_share=share, **changes)
    clock = clock if clock is not None else [0.0]
    t = ZoneTraffic(site, params, ["pode1", "pode3"], lambda: clock[0], cleaners=("pode3",))
    t.on_robot_state("pode1", *site.node_pose("P-2"), 0.0, "IDLE")
    t.on_robot_state("pode3", *site.node_pose("P-1"), 0.0, "IDLE")
    t.tick()
    other = t._robots["pode1"]
    for node in list(t.grants.nodes_of("pode1")):
        t.grants.release_node("pode1", node)
    other.route, other.goal = None, None
    _put(t, "pode1", *pode1)
    return t, t._robots["pode3"], other


def _put(t, name, x, y):
    robot = t._robots[name]
    robot.x, robot.y = x, y


def _going(t, other, to: str):
    """other가 지금 자리에서 지도 지점 to로 가는 goal을 받았다(경로는 곧은 선 한 조각)."""
    end = t.site.node_pose(to)
    other.route = Route(to, [SimpleNamespace(points=((other.x, other.y), end), b=to, zones=())],
                        done=0, granted=1)
    other.goal = Goal("move", 900, 0, to, "nav_goal")


def _drive(t, me, pts, at):
    """청소 로봇이 줄 다리 pts를 받아 at에 와 있다."""
    leg = t._leg(LINE, "clean_line_2", pts, None, 2)
    job = t._cleaners["pode3"]
    job.stage, job.leg, job.goal_id = LINES, leg, 4242
    me.goal = Goal("move", 4242, 0, "clean_line_2", "follow_path")
    _put(t, "pode3", *at)
    return job


# ---- 파라미터: 기본 끔, 키 없는 옛 파일도 끔, 0 이하 거절 ----
def test_shipped_files_keep_it_off():
    p = load_params()
    assert p.clean_share is False
    assert (p.clean_share_width_m, p.clean_share_band_m, p.clean_share_ahead_m) == (0.45, 0.20,
                                                                                   0.30)


@pytest.mark.parametrize("name", ["clean_share_width_m", "clean_share_band_m",
                                  "clean_share_ahead_m"])
@pytest.mark.parametrize("value", [0.0, -0.1, float("nan")])
def test_sizes_must_be_above_zero(name, value):
    with pytest.raises(ValueError):
        replace(load_params(), **{name: value})


# ---- 넓은 곳 판정: 지도 기하로만 ----
def test_west_lines_with_room_on_one_side_are_wide_and_aisle_lines_are_not():
    t, _, _ = _traffic()
    p = load_params()
    assert p.clean_share_width_m == 0.45
    rects, box = cs.solid_rects(t.site), t.site.bounds()
    wide = [k for k, (a, b) in enumerate(t._clean_plan.lines)
            if cs.is_wide([a, b], rects, box, p)]
    # 줄 2(y 0.488)는 서쪽 끝에서 북쪽 0.277 · 남쪽 0.288이라 한쪽에 앞 띠 + 운반 로봇이 들지 않는다
    assert wide == [0, 1, 3, 4]
    assert cs.roomiest_side(WEST0, rects, box) == pytest.approx(0.463, abs=0.002)
    assert cs.roomiest_side(WIDE, rects, box) == pytest.approx(0.288, abs=0.002)
    assert max(cs.sides((0.9, 0.537), *AISLE, rects, box)) == pytest.approx(0.217, abs=0.002)


def test_a_line_in_the_middle_of_a_corridor_is_not_wide_even_if_the_sum_is():
    p = load_params()
    box = (0.0, 0.0, 1.0, 1.0)
    rects = [(0.0, 0.0, 1.0, 0.275), (0.0, 0.725, 1.0, 1.0)]  # 폭 0.45 복도
    assert not cs.is_wide([(0.0, 0.5), (1.0, 0.5)], rects, box, p)  # 양쪽 0.225
    assert cs.is_wide([(0.0, 0.30), (1.0, 0.30)], rects, box, p)  # 한쪽 0.425


def test_a_thin_wall_between_two_samples_is_seen():
    p = load_params()
    box = (0.0, 0.0, 1.0, 1.0)
    rects = [(0.0, 0.6, 1.0, 1.0)]
    line = [(0.0, 0.5), (1.0, 0.5)]
    assert cs.is_wide(line, rects, box, p)
    # 0.02 간격 잴 자리(0.50, 0.52) 사이의 5 mm 벽
    assert not cs.is_wide(line, [*rects, (0.501, 0.0, 0.506, 0.45)], box, p)


def test_dock_and_lane_zones_count_as_walls():
    t, _, _ = _traffic()
    rects = cs.solid_rects(t.site)
    for name in ("OUT_DOCK", "EXPRESS", "WORK_DOCK", "J_E"):
        assert all(tuple(r) in rects for r in t.site.zones[name].rects)
    assert all(tuple(r) not in rects for r in t.site.zones["HALL"].rects)


def test_cut_and_ways_gap():
    got = cs.cut([(0, 0), (0.2, 0), (0.2, 0.5)], 0.3)
    assert [tuple(round(v, 9) for v in q) for q in got] == [(0, 0), (0.2, 0), (0.2, 0.1)]
    assert cs.cut([(0, 0), (0.1, 0)], 0.3) == [(0, 0), (0.1, 0)]
    assert cs.ways_gap([(0, -1), (0, 1)], [(-1, 0), (1, 0)]) == 0.0
    assert cs.ways_gap([(0, 0.3), (1, 0.3)], [(0, 0), (1, 0)]) == pytest.approx(0.3)
    assert cs.ways_gap([(0.5, 0.2)], [(0, 0), (1, 0)]) == pytest.approx(0.2)


def test_reach_is_half_band_plus_body():
    p = load_params()
    assert cs.reach(p) == pytest.approx(0.10 + 0.085)


# ---- 꺼짐: 지금 판정 그대로 ----
def test_off_holds_the_whole_line_and_sees_no_band():
    t, me, _ = _traffic(share=False)
    leg = t._leg(LINE, "clean_line_2", WIDE, None, 2)
    assert t._share_ahead(leg) is None
    admitted, why = t._clean_admit(me, leg)
    assert why == "" and admitted.nodes == leg.nodes
    job = _drive(t, me, WIDE, WIDE[0])
    assert t._share_band(me, job) is None and t._share_bands() == []


def test_off_and_on_agree_on_aisle_lines():
    for share in (False, True):
        t, me, _ = _traffic(share=share)
        leg = t._leg(LINE, "clean_line_8", AISLE, None, 8)
        assert t._share_ahead(leg) is None
        admitted, why = t._clean_admit(me, leg)
        assert why == "" and admitted.nodes == leg.nodes


# ---- 켬: 보낼 때 앞 띠 둘레 지점과 줄의 갈림길을 쥔다 ----
def test_on_keeps_every_fork_of_the_line_for_the_whole_leg():
    t, me, _ = _traffic()
    _put(t, "pode3", *WEST0[0])
    leg = t._leg(LINE, "clean_line_0", WEST0, None, 0)
    assert set(leg.nodes) == {"E-1", "E-2", "E-3"}  # 지금: 줄 전체 둘레
    # 앞 0.30 m(x 0.138 ~ 0.438)에서 0.18 안은 E-1 · E-2뿐이다(E-3은 0.214)
    assert set(t._share_nodes(t._share_ahead(leg))) == {"E-1", "E-2"}
    admitted, why = t._clean_admit(me, leg)
    assert why == ""
    # 그래도 갈림길(kind fork)인 E-3은 지금처럼 다리 내내 쥔다
    assert set(admitted.nodes) == {"E-1", "E-2", "E-3"}
    assert t.grants.node_holder("E-3") == "pode3"


def test_on_leaves_a_wait_node_beyond_the_band_free():
    t, me, _ = _traffic(clean_share_ahead_m=0.08)
    _put(t, "pode3", *WEST4[0])
    leg = t._leg(LINE, "clean_line_4", WEST4, None, 4)
    assert set(leg.nodes) == {"O_IN", "O_OUT"}
    admitted, why = t._clean_admit(me, leg)
    # 앞 0.08 m(x 0.1375 ~ 0.2175)에서 O_IN(대기 지점)은 0.194 떨어져 있다. O_OUT은 갈림길
    assert why == "" and set(admitted.nodes) == {"O_OUT"}
    assert t.grants.node_holder("O_IN") == ""


def test_on_lets_a_moving_carrier_near_the_far_end_through_but_not_a_standing_one():
    t, me, other = _traffic(pode1=(0.62, 0.36))
    leg = t._leg(LINE, "clean_line_2", WIDE, None, 2)
    _put(t, "pode3", *WIDE[0])
    _going(t, other, "E-3")
    assert t._clean_conflict(me, leg, "", t._share_ahead(leg)) == ""
    # 꺼짐이면 줄 끝 둘레의 로봇 때문에 보내지 않는다
    t_off, me_off, other_off = _traffic(share=False, pode1=(0.62, 0.36))
    _put(t_off, "pode3", *WIDE[0])
    _going(t_off, other_off, "E-3")
    assert t_off._clean_conflict(me_off, leg) == "pode1 stands near"
    # 가는 곳이 없는 로봇은 켬에서도 다리 전체에서 본다(고정 다리는 충돌 검사가 꺼져 있다)
    other.goal, other.route = None, None
    assert t._clean_conflict(me, leg, "", t._share_ahead(leg)) == "pode1 stands near"


def test_on_refuses_a_line_whose_band_ahead_meets_a_carrier_way():
    t, me, other = _traffic(pode1=(0.30, 0.70))
    leg = t._leg(LINE, "clean_line_2", WIDE, None, 2)
    _put(t, "pode3", *WIDE[0])
    _going(t, other, "E-2")  # (0.30, 0.70) -> (0.38, 0.24): 앞 띠를 가로지른다
    # 쥔 base(곧은 선 한 조각)가 앞 띠를 가로지르므로 base 검사가 먼저 막는다
    assert t._clean_conflict(me, leg, "", t._share_ahead(leg)) == "pode1's base passes near"
    # base가 없고 가는 곳만 있으면(아직 못 잡음) 띠로 막는다
    other.route.granted = 0
    assert t._clean_conflict(me, leg, "", t._share_ahead(leg)) == (
        "its band ahead meets pode1's way")


# ---- 켬: 달리는 동안의 만남 ----
def test_a_carrier_passing_beside_does_not_stop_the_cleaner():
    clock = [0.0]
    t, me, other = _traffic(pode1=(0.30, 0.70), clock=clock)
    job = _drive(t, me, WIDE, (0.30, 0.488))
    # 줄에서 0.21 위를 서쪽으로 지나간다(앞 띠 반폭 + 몸 0.185 밖)
    _put(t, "pode1", 0.36, 0.698)
    other.goal = Goal("move", 900, 0, "O_OUT", "nav_goal")
    other.route = Route("O_OUT", [SimpleNamespace(points=((0.36, 0.698), (0.10, 0.698)), b="O_OUT",
                                                       zones=())],
                        done=0, granted=1)
    t._clean_meeting(me, job)  # 지난 자리 기록
    clock[0] = 0.2  # 0.15 m/s로 서쪽: 0.5 s 뒤 자리(0.255, 0.698)도 띠 밖이다
    _put(t, "pode1", 0.33, 0.698)
    met, why = t._clean_meeting(me, job)
    assert met is None, why
    # 꺼짐이면 다가옴(closes in)으로 선다
    t_off, me_off, other_off = _traffic(share=False, pode1=(0.36, 0.698))
    job_off = _drive(t_off, me_off, WIDE, (0.30, 0.488))
    other_off.goal, other_off.route = other.goal, other.route
    t_off._clean_meeting(me_off, job_off)
    _put(t_off, "pode1", 0.33, 0.698)
    met, why = t_off._clean_meeting(me_off, job_off)
    assert met is other_off and "closes in" in why


def test_a_carrier_in_the_band_ahead_stops_the_cleaner():
    t, me, other = _traffic(pode1=(0.45, 0.56))
    job = _drive(t, me, WIDE, (0.30, 0.488))
    met, why = t._clean_meeting(me, job)
    assert met is other and why == "pode1 is in its band ahead"


def test_a_carrier_heading_into_the_band_stops_the_cleaner_before_it_is_in():
    clock = [0.0]
    t, me, other = _traffic(pode1=(0.45, 0.75), clock=clock)
    job = _drive(t, me, WIDE, (0.30, 0.488))
    other.goal = Goal("move", 900, 0, "", "nav_goal")  # 달리는 중(앞보기는 goal이 있는 로봇만 본다)
    assert t._clean_meeting(me, job)[0] is None  # 0.262 떨어짐, 지난 자리 없음
    clock[0] = 0.2
    _put(t, "pode1", 0.45, 0.70)  # 0.212 떨어짐(띠 반폭 + 몸 0.185 밖), 0.25 m/s로 남쪽
    met, why = t._clean_meeting(me, job)
    assert met is other and why == "pode1 is in its band ahead"
    # 같은 자리에 서 있으면(속도 0) 선 밖이므로 서지 않는다
    clock[0] = 0.4
    assert t._clean_meeting(me, job)[0] is None


def test_a_standing_carrier_whose_reported_spot_jitters_does_not_stop_the_cleaner():
    clock = [0.0]
    t, me, other = _traffic(pode1=(0.38, 0.095), clock=clock)
    job = _drive(t, me, WEST0, (0.25, 0.312))
    assert other.goal is None
    assert t._clean_meeting(me, job) == (None, "")
    # 0.1 s 사이 1 cm 흔들림: 앞으로 늘리면 띠에 들지만 goal이 없어 가지 않는다(지금 자리는 띠에서 0.207)
    clock[0] = 0.1
    _put(t, "pode1", 0.38, 0.105)
    assert t._clean_meeting(me, job) == (None, "")
    # 지금 자리가 띠에 들면 goal이 없어도 선다
    _put(t, "pode1", 0.38, 0.14)
    met, why = t._clean_meeting(me, job)
    assert met is other and why == "pode1 is in its band ahead"


def test_a_bent_granted_way_through_the_band_stops_the_cleaner():
    t, me, other = _traffic(pode1=(0.30, 0.75))
    job = _drive(t, me, WIDE, (0.30, 0.488))
    # 받은 구간이 (0.45, 0.55)로 꺾여 앞 띠에 들어간다. 양 끝은 띠에서 0.262 떨어져 있다
    other.goal = Goal("move", 900, 0, "O_IN", "nav_goal")
    other.route = Route("O_IN", [SimpleNamespace(points=((0.30, 0.75), (0.45, 0.55), (0.60, 0.75)),
                                                  b="O_IN", zones=())], done=0, granted=1)
    met, why = t._clean_meeting(me, job)
    assert met is other and why == "its band ahead meets pode1's way"
    band = t._clean_band(other)
    assert band is None or cs.ways_gap(band, t._share_band(me, job)) > cs.reach(t.params)


def test_the_band_follows_progress_on_a_leg_that_doubles_back():
    t, me, _ = _traffic()
    pts = [(0.45, 0.6625), (0.15, 0.6625), (0.55, 0.6625)]
    job = _drive(t, me, pts, pts[0])
    for x in (0.45, 0.40, 0.35, 0.30, 0.25, 0.20, 0.15, 0.20, 0.25):
        _put(t, "pode3", x, 0.6625)
        band = t._share_band(me, job)
    # 되돌아온 뒤 0.25에 있으면 띠는 동쪽 0.55까지다(서쪽 첫 구간으로 그리지 않는다)
    assert band[-1] == pytest.approx((0.55, 0.6625))
    assert all(p[0] >= 0.25 - 1e-9 for p in band)


def test_the_band_does_not_slide_back_on_a_leg_that_retraces_itself():
    t, me, _ = _traffic()
    pts = [(0.15, 0.6625), (0.45, 0.6625), (0.15, 0.6625)]
    job = _drive(t, me, pts, pts[0])
    xs = [0.15 + 0.01 * i for i in range(31)] + [0.45 - 0.005 * i for i in range(1, 21)]
    for x in xs:  # 0.45에서 돌아 0.005 m씩 서쪽으로(보고 사이 0.02 m보다 작게)
        _put(t, "pode3", x, 0.6625)
        band = t._share_band(me, job)
    # 0.35에 서쪽으로 가는 중: 띠는 서쪽 0.15까지(줄 끝), 동쪽 0.45로 그리지 않는다
    assert band[-1] == pytest.approx((0.15, 0.6625))
    assert all(p[0] <= 0.35 + 1e-9 for p in band)


def test_a_carrier_way_crossing_the_band_ahead_stops_the_cleaner():
    t, me, other = _traffic(pode1=(0.50, 0.70))
    job = _drive(t, me, WIDE, (0.30, 0.488))
    _going(t, other, "E-3")  # (0.50, 0.70) -> (0.64, 0.24): 앞 띠(x 0.30 ~ 0.60)를 가로지른다
    met, why = t._clean_meeting(me, job)
    assert met is other and why == "its band ahead meets pode1's way"


def test_the_band_ahead_takes_free_nodes_and_stops_before_a_held_one():
    t, me, other = _traffic(pode1=(1.66, 0.15), clean_share_ahead_m=0.08)
    job = _drive(t, me, WEST4, WEST4[0])
    t._clean_meeting(me, job)
    assert t.grants.node_holder("O_OUT") == "pode3" and t.grants.node_holder("O_IN") == ""
    # 쥘 때 이미 몸 둘레(0.06)에 든 지점은 든 것으로 적어, 몸이 벗어나면 놓인다
    assert "O_OUT" in job.entered
    # 운반 로봇이 O_IN을 쥐고(멀리 있다) 청소 로봇의 앞 띠가 O_IN 둘레에 닿으면 선다
    assert t.grants.take("pode1", [], ["O_IN"])
    _put(t, "pode3", 0.30, 0.6625)
    met, why = t._clean_meeting(me, job)
    assert met is other and why == "its band ahead reaches O_IN held by pode1"
    _put(t, "pode3", 0.40, 0.6625)  # O_OUT에서 0.201: 몸 둘레를 벗어났다
    t._clean_release(me, job, False)
    assert t.grants.node_holder("O_OUT") == ""


def test_after_the_line_ends_there_is_no_band():
    t, me, _ = _traffic()
    job = _drive(t, me, WIDE, (0.30, 0.488))
    assert t._share_bands()
    job.goal_id = None
    assert t._share_bands() == []


# ---- 켬: 운반 로봇 길에서 앞 띠는 막힌 곳 ----
def _carrier_route(t, other, a, b):
    edge = t.site.edge(a, b)
    other.route = Route(b, [edge])
    return edge


def test_a_carrier_waits_while_its_stretch_crosses_the_band_and_goes_after():
    t, me, other = _traffic(pode1=t_pose("O_OUT"))
    job = _drive(t, me, WIDE, (0.138, 0.488))
    _carrier_route(t, other, "O_OUT", "E-2")  # (0.18, 0.62) -> (0.38, 0.24): 앞 띠를 가로지른다
    want = t._take(other, other.route)
    assert want is not None and want.share == ("pode3",)
    assert other.route.granted == 0
    t._note_wait(other, want)
    assert other.watch.wait.key == ("pode3 band",)
    # 청소 로봇이 서면(goal 끝) 앞 띠가 없어 잡는다
    job.goal_id = None
    assert t._take(other, other.route) is None and other.route.granted == 1


def test_route_cost_adds_a_wait_for_edges_through_the_band():
    t, me, other = _traffic(pode1=t_pose("O_OUT"))
    _drive(t, me, WIDE, (0.138, 0.488))
    cost_on = t._cost(other)(t.site.edge("O_OUT", "E-2"))
    t_off, me_off, other_off = _traffic(share=False, pode1=t_pose("O_OUT"))
    _drive(t_off, me_off, WIDE, (0.138, 0.488))
    cost_off = t_off._cost(other_off)(t_off.site.edge("O_OUT", "E-2"))
    assert cost_on == pytest.approx(cost_off + 6.0)


def t_pose(node):
    return load_fleet_map("v7").node_pose(node)


# ---- 쥘 수 없는 지점(W · W_X · O · O_X)과 앞 띠: D15 (나)와 함께 켤 때 ----
def _beside_o(t):
    """청소 줄 4에서 O 쪽으로 3 cm 벗어난 자리(O에서 0.17 m, 쥐는 거리 0.18 안)와 줄 끝."""
    ox, oy = t.site.node_pose("O")
    return (ox, oy - 0.17), (0.5875, 0.6625)


def test_a_wide_line_that_leaves_a_private_node_is_sent_when_both_switches_are_on():
    t, me, _ = _traffic(clean_private_leave=True, clean_share_width_m=0.45)
    start, end = _beside_o(t)
    _put(t, "pode3", *start)
    leg = t._leg(LINE, "clean_line_4", [start, end], None, 4)
    assert t._share_leg(leg) and "O" not in leg.nodes
    sent, why = t._clean_admit(me, leg)
    assert why == "" and "O" not in sent.nodes


def test_a_wide_line_toward_a_private_node_is_still_refused():
    t, me, _ = _traffic(clean_private_leave=True)
    start, end = _beside_o(t)
    _put(t, "pode3", *end)
    leg = t._leg(LINE, "clean_line_4", [end, start], None, 4)
    assert "O" in leg.nodes and t._clean_off_floor(leg)


@pytest.mark.parametrize("holder", ["", "pode1"])
def test_the_band_ahead_never_takes_or_waits_for_a_private_node(holder):
    t, me, other = _traffic(clean_share_width_m=0.45)
    start, end = _beside_o(t)
    if holder:
        _put(t, "pode1", *t.site.node_pose("O"))
        assert t.grants.force("pode1", [], ["O"])
    job = _drive(t, me, [start, end], start)
    assert t._share_extend(me, job, t._share_band(me, job)) == {}
    assert t.grants.node_holder("O") == holder
