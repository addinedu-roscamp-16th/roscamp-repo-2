"""가장자리 한 바퀴(계획 6-1): 줄을 다 쓴 뒤 벽을 따라가는 다리, 다리 사이 규칙, 가장자리에서 멈추면 후진.

교통 층(ZoneTraffic)만 v7 지도로 세우고 보고와 결과를 손으로 넣는다(test_zone_cleaning의 World).
"""
from __future__ import annotations

import math
from dataclasses import replace

import pytest

from fleet_core.common.commands import CancelCmd, MoveCmd, RetreatCmd
from fleet_core.common.params import load_params
from fleet_core.traffic.zone.cleaning import BACK, BAY_IN, EDGE, EDGE_BACK, LINES
from test_zone_cleaning import CLEANER_NAME, World


def _world(starts=None):
    """가장자리 한 바퀴를 켠 세계(기본 파일은 clean_edge_every 0 = 끔)."""
    return World(starts, params=replace(load_params(), clean_edge_every=1))


def test_the_fleet_corner_radius_rounds_the_wall_corner_of_the_edge_leg():
    """clean_edge_corner_radius_m(gap4 계획 8.2)을 주면 2번 다리의 벽-벽 모서리 점만 원호로.
    기본 0은 지금 경로 그대로(목표 틈 3 cm에서 모서리 점은 (1.894, 0.086))."""
    base = replace(load_params(), clean_edge_every=1)
    sharp = World(params=base).t._clean_plan
    arc = World(params=replace(base, clean_edge_corner_radius_m=0.12)).t._clean_plan
    assert sharp.params.edge_corner_radius_m == 0.0 and arc.params.edge_corner_radius_m == 0.12
    corner = (1.894, 0.086)
    assert any(math.dist(p, corner) < 1e-3 for p in sharp.edges[2])
    assert not any(math.dist(p, corner) < 1e-3 for p in arc.edges[2])
    assert arc.lines == sharp.lines
    assert [arc.edges[k] for k in (0, 1, 3)] == [sharp.edges[k] for k in (0, 1, 3)]


def test_the_default_corner_radius_keeps_the_plan_of_the_shipped_coverage():
    """기본 설정(키 0)의 청소 계획은 원호를 모르는 coverage.make_plan(site)와 같다."""
    plan = _world().t._clean_plan
    ref = plan.cov.make_plan(World().site)
    assert plan.params.edge_corner_radius_m == 0.0
    assert [list(map(tuple, leg)) for leg in plan.edges] == [list(map(tuple, leg)) for leg in ref.edges]


# ---- clean_edge_gap_m(12-14): 가장자리 선을 벽에서 더 떼어 선 위 제자리 회전이 벽에 닿지 않게 ----
def _wall_dist(site, p):
    """점에서 바깥 벽과 진열대(시뮬 진열대 포함) 사각형까지 가장 가까운 거리."""
    x0, y0, x1, y1 = site.bounds()
    d = min(p[0] - x0, x1 - p[0], p[1] - y0, y1 - p[1])
    for a, b, c, e in (*site.shelves, *site.sim_shelves):
        d = min(d, math.hypot(max(a - p[0], 0, p[0] - c), max(b - p[1], 0, p[1] - e)))
    return d


def _along(leg, step=0.005):
    pts = [tuple(p[:2]) for p in leg]
    out = []
    for a, b in zip(pts, pts[1:]):
        n = max(1, int(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]
    return out + [pts[-1]]


def _gap_world(gap, corner=0.0):
    return World(params=replace(load_params(), clean_edge_every=1, clean_edge_gap_m=gap,
                                clean_edge_corner_radius_m=corner))


def test_the_default_edge_gap_is_the_coverage_gap_of_3_cm():
    """키 0(기본)은 지금 계획 그대로: coverage 기본 틈 3 cm, 가장자리 선은 벽에서 반폭 + 3 cm = 0.086 m."""
    w = _world()
    plan = w.t._clean_plan
    assert plan.params.edge_gap_m == plan.cov.EDGE_GAP_M == 0.03
    near = min(_wall_dist(w.site, p) for leg in plan.edges for p in _along(leg))
    assert near == pytest.approx(plan.cov.body_half_width() + 0.03, abs=1e-6)


@pytest.mark.parametrize("corner", [0.0, 0.12])
def test_a_wider_edge_gap_leaves_room_to_turn_on_the_edge_line(corner):
    """틈 4.5 cm면 가장자리 선 위 어느 자세에서 제자리로 돌아도 몸(FOOTPRINT 가장 먼 꼭짓점)이 벽 · 진열대에
    닿지 않는다(여유 1.65 cm). 기본 3 cm에서는 여유가 0.15 cm뿐이라 12-13 Gazebo s2 1판 동쪽 끝 회전에서 닿았다."""
    reach = max(math.hypot(x, y) for x, y in World().t._clean_plan.cov.FOOTPRINT)
    for gap, room in ((0.0, 0.0015), (0.045, 0.0165)):
        w = _gap_world(gap, corner)
        near = min(_wall_dist(w.site, p) for leg in w.t._clean_plan.edges for p in _along(leg))
        assert near - reach == pytest.approx(room, abs=5e-4)


@pytest.mark.parametrize("corner", [0.0, 0.12])
def test_a_wider_edge_gap_changes_only_the_edge_legs(corner):
    """줄 14개 · 집 · 출발점 · 붙어 서기 입력(진열대 · 지도 상자 · 몸 반지름) · 원호 반지름은 그대로고, 가장자리
    다리 4개는 하나도 버려지지 않으며 다리마다 끝점(재연결 점)도 그대로다. 바뀌는 것은 벽을 따라가는 선과, 선에
    들어가는 비스듬한 구간이 달라져 다리 0 · 1이 함께 쓰는 시작점이 한 칸(2.5 cm) 옮겨지는 것뿐이다."""
    now, wide = _gap_world(0.0, corner).t._clean_plan, _gap_world(0.045, corner).t._clean_plan
    assert wide.params.edge_gap_m == 0.045
    assert replace(wide.params, edge_gap_m=0.03) == now.params
    assert wide.params.edge_corner_radius_m == corner
    assert wide.lines == now.lines and len(wide.lines) == 14
    assert (wide.start, wide.home, wide.solids) == (now.start, now.home, now.solids)
    assert wide.grid.box == now.grid.box and (wide.free == now.free).all()
    assert len(wide.edges) == len(now.edges) == 4
    assert not wide.cov.make_plan(World().site, replace(wide.params)).edge_dropped
    for a, b in zip(wide.edges, now.edges):
        assert tuple(a[-1][:2]) == tuple(b[-1][:2])
        assert math.dist(a[0][:2], b[0][:2]) <= now.params.grid_m + 1e-9
    assert wide.edges != now.edges


def test_a_wider_edge_gap_keeps_the_corner_arc():
    """원호 0.12를 켜면 틈 4.5 cm에서도 2번 다리의 벽-벽 모서리 꺾인 점(반폭 + 틈 = 0.101 m 안쪽)이 원호로 바뀐다."""
    sharp, arc = _gap_world(0.045).t._clean_plan, _gap_world(0.045, 0.12).t._clean_plan
    x0, y0, x1, y1 = World().site.bounds()
    off = sharp.cov.body_half_width() + 0.045
    corner = (x1 - off, y0 + off)
    assert any(math.dist(p[:2], corner) < 1e-3 for p in sharp.edges[2])
    assert not any(math.dist(p[:2], corner) < 1e-3 for p in arc.edges[2])
    assert [arc.edges[k] for k in (0, 1, 3)] == [sharp.edges[k] for k in (0, 1, 3)]


# ---- clean_edge_end_in_m(12-17): 벽 모서리 바로 뒤에서 끝나는 다리의 끝점을 안쪽으로 ----
def _end_world(end_in, gap=0.045, corner=0.12):
    return World(params=replace(load_params(), clean_edge_every=1, clean_edge_gap_m=gap,
                                clean_edge_corner_radius_m=corner, clean_edge_end_in_m=end_in))


def _stop(leg, tol=0.05):
    """끝점까지 tol(Nav2 목표 허용 거리) 안에 처음 드는 경로 위 점 = 로봇이 멈춰 도는 자리."""
    return next(p for p in _along(leg, 0.001) if math.dist(p, leg[-1][:2]) <= tol)


@pytest.mark.parametrize("corner", [0.0, 0.12])
def test_the_edge_end_shift_moves_only_the_end_of_the_leg_past_the_wall_corner(corner):
    """v7 2번 다리(남동 모서리를 돌아 바로 끝남)의 끝점만 동쪽 벽에서 7.5 cm 더 떨어진 빈칸으로 바뀐다. 줄, 다른 다리,
    2번 다리의 나머지 점, 가장자리까지 넣은 덮는 비율은 그대로다."""
    now, moved = _end_world(0.0, corner=corner).t._clean_plan, _end_world(0.075, corner=corner).t._clean_plan
    assert moved.lines == now.lines and moved.start == now.start
    assert [moved.edges[k] for k in (0, 1, 3)] == [now.edges[k] for k in (0, 1, 3)]
    assert moved.edges[2][:-1] == now.edges[2][:-1]
    assert now.edges[2][-1] == pytest.approx((1.8625, 0.2875))
    assert moved.edges[2][-1] == pytest.approx((1.7875, 0.2875))
    cov, site = now.cov, World().site
    a, b = (cov.make_plan(site, p.params) for p in (now, moved))
    assert not cov.rounded_problems(b) and not b.edge_dropped
    assert cov.edge_coverage(b) >= cov.edge_coverage(a)


def test_the_edge_end_stays_when_the_moved_leg_fails_the_sweep():
    """기본 틈 3 cm와 원호에서는 벽 가까이서 꺾는 새 끝 구간이 쓸기 검사를 못 지나므로 지금 다리를 그대로 쓴다."""
    now, moved = _end_world(0.0, gap=0.0).t._clean_plan, _end_world(0.075, gap=0.0).t._clean_plan
    assert moved.edges == now.edges


def test_the_edge_end_shift_gives_room_to_turn_at_the_end_of_leg_2():
    """목표 허용 거리 5 cm에서 멈춰 돌 때 몸 가장 먼 꼭짓점과 벽 사이 여유: 2.1 cm에서 6.9 cm로."""
    reach = max(math.hypot(x, y) for x, y in World().t._clean_plan.cov.FOOTPRINT)
    room = {}
    for end_in in (0.0, 0.075):
        w = _end_world(end_in)
        room[end_in] = _wall_dist(w.site, _stop(w.t._clean_plan.edges[2])) - reach
    assert room[0.0] == pytest.approx(0.0211, abs=1e-3)
    assert room[0.075] == pytest.approx(0.0690, abs=1e-3)


@pytest.mark.parametrize("gap", [0.0, 0.045, 0.06])
def test_on_the_edge_follows_the_edge_line_of_the_gap(gap):
    """가장자리에서 멈췄을 때 지나온 선을 따라 후진할지(on_edge)는 그 틈의 가장자리 선에서 잰다: 선에서 방 쪽으로 1.6 cm
    안은 가장자리 위, 2 cm 밖은 아니다. 기본 틈 3 cm에서는 지금 값(벽에서 0.103 m 미만) 그대로다."""
    plan = _gap_world(gap).t._clean_plan
    off = plan.cov.body_half_width() + (gap or 0.03)
    x = 1.0  # 남쪽 벽 가운데(진열대에서 먼 곳)
    assert plan.on_edge((x, off)) and plan.on_edge((x, off + 0.016))
    assert not plan.on_edge((x, off + 0.02))
    if gap == 0.0:
        assert plan.on_edge((x, 0.1029)) and not plan.on_edge((x, 0.1031))


@pytest.mark.parametrize("gap", [0.0, 0.045, 0.06])
def test_on_the_edge_moves_only_along_the_outer_walls(gap):
    """v7 가장자리 선은 바깥 벽만 따라간다(진열대는 따라가지 않음). 그래서 틈을 넓혀도 진열대 둘레 문턱은 지금 그대로다:
    가운데 통로 줄 6(y 0.6375, 북쪽 진열대 아래 면 0.754에서 0.1165 m)과 남쪽 진열대 아래 (1.0, 0.24)(0.124 m)는 가장자리 위가 아니다."""
    plan = _gap_world(gap).t._clean_plan
    assert not plan.params.edge_shelves
    assert not plan.on_edge((1.3, 0.6375)) and not plan.on_edge((1.0, 0.24))
    # 진열대 둘레의 지금 문턱(원 검사 거리 0.113 - 0.01): 북쪽 진열대에서 0.102 m는 가장자리 위, 0.104 m는 아니다
    assert plan.on_edge((1.3, 0.754 - 0.102)) and not plan.on_edge((1.3, 0.754 - 0.104))


def _lines_done(w):
    """나가기를 끝내고 줄을 모두 쓴 것으로 둔다. 다음 tick에 가장자리로 간다."""
    w.step()
    out = w.moves()[-1]
    w.pos[CLEANER_NAME] = (out.x, out.y)
    w.report()
    w.finish(out.goal_id)
    job = w.job
    assert job.stage == LINES
    job.done, job.queue = list(range(len(job.segs))), []
    return job


def _edge_sent(w):
    return [e for e in w.events("CLEAN_SENT") if e.detail.startswith("edge ")]


def _retreats(w):
    return [o for o in w.out if isinstance(o, RetreatCmd) and o.robot == CLEANER_NAME]


def _drive(w, cmd):
    """보낸 다리 끝에 서서 성공으로 끝낸다."""
    w.pos[CLEANER_NAME] = cmd.path[-1][:2] if cmd.path else (cmd.x, cmd.y)
    w.report()
    w.finish(cmd.goal_id)


def _mid_edge(pts):
    """가장자리 선 위(재연결 점이 아닌) 가운데 점."""
    a, b = pts[1], pts[2]
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def _walk(w, path, stop):
    """보낸 경로를 따라 0.01 m씩 걸어 stop에서 선다(자세 튐 경고가 나지 않게)."""
    w.state[CLEANER_NAME] = "MOVING"
    pts = [p[:2] for p in path]
    for a, b in zip(pts, pts[1:], strict=False):
        n = max(1, math.ceil(math.dist(a, b) / 0.01))
        for i in range(1, n + 1):
            q = (a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
            if math.dist(q, stop) < 0.006:
                w.pos[CLEANER_NAME] = stop
                w.step()
                return
            w.pos[CLEANER_NAME] = q
            w.step()
    raise AssertionError(f"{stop} is not on the path")


# ---- 줄을 다 쓰면 가장자리 다리를 차례로 보내고 끝나면 집으로 ----
def test_after_the_lines_the_cleaner_follows_the_walls_then_goes_home():
    w = _world()
    job = _lines_done(w)
    plan = w.t._clean_plan
    assert plan.edges
    for k in range(len(plan.edges)):
        w.step()
        assert job.stage == EDGE and job.leg.kind == EDGE and job.leg.line == k
        cmd = w.moves()[-1]
        assert cmd.mode == "follow_path"
        # 보낸 경로의 꼬리는 계획한 가장자리 다리 그대로다
        tail = [p[:2] for p in cmd.path[-len(plan.edges[k]):]]
        assert all(math.dist(p, q) < 1e-9 for p, q in zip(tail, plan.edges[k], strict=True))
        _drive(w, cmd)
        assert k in job.edge_done
    w.step()
    assert w.events("CLEAN_EDGE_DONE") and job.stage == BACK
    assert len(_edge_sent(w)) == len(plan.edges)


# ---- 실물 12-04 판 설정(clean_edge_every 1, clean_max_laps 1): 가장자리 뒤 집에 서고 다음 바퀴 없음 ----
@pytest.mark.parametrize("corner, gap, end_in",
                         [(0.0, 0.0, 0.0), (0.12, 0.0, 0.0), (0.12, 0.045, 0.0), (0.12, 0.045, 0.075)])
def test_one_lap_with_the_edge_ends_at_home_and_starts_no_second_lap(corner, gap, end_in):
    w = World(params=replace(load_params(), clean_edge_every=1, clean_max_laps=1,
                             clean_edge_corner_radius_m=corner, clean_edge_gap_m=gap,
                             clean_edge_end_in_m=end_in))
    job = _lines_done(w)
    plan = w.t._clean_plan
    finished = set()
    for _ in range(200):
        w.step()
        if w.events("CLEAN_LAP_DONE"):
            break
        cmds = [o for o in w.out if isinstance(o, (MoveCmd, RetreatCmd)) and o.robot == CLEANER_NAME
                and o.goal_id not in finished]
        for cmd in cmds:
            finished.add(cmd.goal_id)
            if isinstance(cmd, RetreatCmd) and not cmd.path:
                w.pos[CLEANER_NAME] = w.site.node_pose(job.home)
            else:
                w.pos[CLEANER_NAME] = cmd.path[-1][:2] if cmd.path else (cmd.x, cmd.y)
            w.report()
            w.finish(cmd.goal_id)
    assert w.events("CLEAN_EDGE_DONE") and len(_edge_sent(w)) == len(plan.edges)
    assert len(w.events("CLEAN_LAP_DONE")) == 1
    n = len(w.moves())
    for _ in range(20):
        w.step()
    assert len(w.events("CLEAN_LAP_START")) == 1 and len(w.moves()) == n
    assert len(w.events("CLEAN_LAPS_END")) == 1


# ---- 못 한 줄이 남은 바퀴도 가장자리를 돈 뒤 다음 바퀴를 그 줄부터 ----
def test_a_lap_with_skipped_lines_follows_the_walls_before_the_next_lap():
    w = _world()
    job = _lines_done(w)
    job.done, job.skipped = job.done[1:], [0]
    plan = w.t._clean_plan
    for _ in range(len(plan.edges)):
        w.step()
        _drive(w, w.moves()[-1])
    w.step()
    assert w.events("CLEAN_EDGE_DONE") and "skipped [0]" in w.events("CLEAN_LAP_DONE")[0].detail
    assert job.lap == 2 and job.stage == LINES and job.edge_lap == 1


# ---- clean_edge_every 0이면 가장자리를 돌지 않는다(지금과 같음) ----
def test_edge_every_zero_goes_home_after_the_lines():
    w = World(params=replace(load_params(), clean_edge_every=0))
    job = _lines_done(w)
    w.step()
    assert job.stage == BACK and not _edge_sent(w) and not w.events("CLEAN_EDGE_DONE")


def test_edge_every_two_skips_the_first_lap():
    w = World(params=replace(load_params(), clean_edge_every=2))
    job = _lines_done(w)
    assert job.lap == 1
    w.step()
    assert job.stage == BACK and not _edge_sent(w)
    job.lap = 2
    assert w.t._edge_due(job)
    job.edge_lap = 2
    assert not w.t._edge_due(job)


def test_the_default_is_off():
    assert load_params().clean_edge_every == 0


def test_by_default_the_lap_goes_home_after_the_lines():
    w = World()
    job = _lines_done(w)
    w.step()
    assert job.stage == BACK and not _edge_sent(w) and not w.events("CLEAN_EDGE_DONE")


# ---- 다리는 줄과 같이 지나는 지점을 쥔다 ----
def test_an_edge_leg_holds_the_nodes_it_passes():
    w = _world()
    _lines_done(w)
    w.step()
    leg = w.job.leg
    assert leg.kind == EDGE
    held = set(w.t.grants.nodes_of(CLEANER_NAME))
    assert set(leg.nodes) <= held


# ---- 운반 로봇과 겹치면 줄처럼 기다렸다가 미룬다 ----
def test_an_edge_leg_waits_for_a_transport_standing_near_then_defers():
    w = _world({"pode1": "P-2", CLEANER_NAME: "P-1"})
    job = _lines_done(w)
    first = w.t._clean_plan.edges[0]
    w.pos["pode1"] = _mid_edge(first)
    for _ in range(30):
        w.step()
    waits = w.events("CLEAN_LINE_WAIT")
    assert waits and waits[0].detail.startswith("edge 0: pode1 stands near")
    assert not _edge_sent(w) and job.stage == EDGE
    for _ in range(round(w.params.clean_wait_max_s / 0.1) + 5):
        w.step()
    assert [e for e in w.events("CLEAN_LINE_DEFERRED") if e.detail.startswith("edge 0")]


# ---- 가장자리 선 위에서 멈추면 지나온 선을 따라 재연결 점까지 후진한 뒤 잇는다 ----
def _on_the_edge(w):
    job = _lines_done(w)
    w.step()
    cmd = w.moves()[-1]
    pts = w.t._clean_plan.edges[0]
    _walk(w, cmd.path, _mid_edge(pts))
    assert w.t._clean_plan.on_edge(w.pos[CLEANER_NAME]) and job.leg.kind == EDGE
    return job, cmd, pts


@pytest.mark.parametrize("gap", [0.0, 0.045])
def test_blocked_on_the_edge_backs_off_along_the_edge_then_tries_again(gap):
    w = _gap_world(gap)
    job, cmd, pts = _on_the_edge(w)
    w.state[CLEANER_NAME] = "BLOCKED"
    for _ in range(round((w.params.clean_blocked_s + 0.3) / 0.1)):
        w.step()
    assert [o for o in w.out if isinstance(o, CancelCmd) and o.goal_id == cmd.goal_id]
    w.state[CLEANER_NAME] = "IDLE"
    w.step()
    back = _retreats(w)
    assert back and job.leg.kind == EDGE_BACK
    path = [p[:2] for p in back[-1].path]
    # 지금 자리에서 지나온 가장자리 선을 거꾸로 따라 재연결 점(다리 시작)까지
    assert math.dist(path[0], w.pos[CLEANER_NAME]) < 1e-9
    assert math.dist(path[-1], pts[0]) < 1e-9
    assert any(e.detail.startswith("edge 0") for e in w.events("CLEAN_LINE_DEFERRED"))
    w.pos[CLEANER_NAME] = pts[0]
    w.report()
    w.t.on_move_result(CLEANER_NAME, back[-1].goal_id, True, "")
    w.out += w.t.take_output()
    assert job.edge_trail is None and job.leg is None


@pytest.mark.parametrize("gap, x", [(0.0, 1.8775), (0.045, 1.8625), (0.045, 1.8655)])
def test_a_stop_away_from_the_edge_leg_it_was_sent_does_not_back_off_along_that_leg(gap, x):
    """다리 2 끝(동쪽 줄 끝 (1.8625, 0.2875)) 근처에서 다리 3(서쪽 벽)을 받고 움직이기 전에 목표가 끊겨도, 그 다리 선에서 먼
    자리라 다리 3을 거꾸로 따라 후진하지 않는다(벽 문턱 안이어도). Codex 12-14: 틈 0.045면 그 자리에서 CLEAN_STUCK으로 계속 섰다."""
    w = _gap_world(gap)
    job = _lines_done(w)
    plan = w.t._clean_plan
    here = (x, 0.2875)
    w.pos[CLEANER_NAME] = here
    w.report()
    assert plan.on_edge(here)
    job.edge_trail = tuple(plan.edges[3])
    assert not w.t._clean_edge_off(w.t._robots[CLEANER_NAME], job, w.t._clock())
    w.out += w.t.take_output()
    assert job.edge_trail is None
    assert not w.events("CLEAN_STUCK") and not w.events("CLEAN_EDGE_BACK")


@pytest.mark.parametrize("gap", [0.0, 0.045])
def test_a_stop_a_little_inside_the_edge_line_still_backs_off_along_it(gap):
    """다리 선에서 안쪽으로 1.5 cm(따라가기 오차) 비켜 서도 그 다리 위로 보고 지나온 선을 따라 후진한다."""
    w = _gap_world(gap)
    job = _lines_done(w)
    plan = w.t._clean_plan
    pts = plan.edges[0]
    mx, my = _mid_edge(pts)
    here = (mx, my + 0.015)  # 다리 0은 남쪽 벽을 따라간다: 안쪽은 +y
    w.pos[CLEANER_NAME] = here
    w.report()
    assert plan.on_edge(here)
    job.edge_trail = tuple(pts)
    assert w.t._clean_edge_off(w.t._robots[CLEANER_NAME], job, w.t._clock())
    w.out += w.t.take_output()
    assert job.leg.kind == EDGE_BACK and math.dist(job.leg.points[-1][:2], pts[0]) < 1e-9
    assert w.events("CLEAN_EDGE_BACK") and not w.events("CLEAN_STUCK")


def test_a_transport_meeting_it_on_the_edge_makes_it_back_off_first():
    w = _world({"pode1": "P-2", CLEANER_NAME: "P-1"})
    job, cmd, pts = _on_the_edge(w)
    m, other = w.t._robots[CLEANER_NAME], w.t._robots["pode1"]
    assert w.t._clean_make_way(m, other, "test")
    w.out += w.t.take_output()
    assert [o for o in w.out if isinstance(o, CancelCmd) and o.goal_id == cmd.goal_id]
    # 비킨 뒤 가장자리 선 위에 선 채 다른 다리를 보내지 않고 먼저 후진한다
    w.step()
    back = _retreats(w)
    assert back and job.leg.kind == EDGE_BACK
    assert math.dist(back[-1].path[-1][:2], pts[0]) < 1e-9
    # 물러나는 동안 다시 만나도 후진을 거두지 않는다
    assert w.t._clean_make_way(m, other, "again")
    assert job.leg.kind == EDGE_BACK
    # 다리는 바퀴 목록 맨 앞으로 돌아간다
    assert job.edge_queue[0] == 0


def test_a_transport_right_beside_it_on_the_edge_gets_the_back_off_not_a_tuck():
    w = _world({"pode1": "P-2", CLEANER_NAME: "P-1"})
    job, cmd, pts = _on_the_edge(w)
    m, other = w.t._robots[CLEANER_NAME], w.t._robots["pode1"]
    x, y = w.pos[CLEANER_NAME]
    other.x, other.y = x, y + 0.20  # 띠 안(몸 반지름 + 띠 반폭)
    assert not w.t._clear_of(m, other)
    assert w.t._clean_make_way(m, other, "test")
    w.out += w.t.take_output()
    back = _retreats(w)
    assert back and job.leg.kind == EDGE_BACK and job.tuck is None
    assert any("backs off the edge" in e.detail for e in w.events("CLEAN_YIELD"))


def test_going_home_from_the_edge_backs_off_first():
    w = _world()
    job, cmd, pts = _on_the_edge(w)
    m = w.t._robots[CLEANER_NAME]
    assert w.t._clean_go_home(m, job, "test")
    w.out += w.t.take_output()
    assert _retreats(w) and job.leg.kind == EDGE_BACK and job.homing
    w.pos[CLEANER_NAME] = pts[0]
    w.report()
    w.t.on_move_result(CLEANER_NAME, _retreats(w)[-1].goal_id, True, "")
    w.out += w.t.take_output()
    w.step()
    assert job.leg.kind == BACK


def test_reaching_home_from_the_edge_with_edge_legs_left_keeps_the_lap():
    w = _world()
    job, cmd, pts = _on_the_edge(w)
    m = w.t._robots[CLEANER_NAME]
    assert w.t._clean_go_home(m, job, "test")
    w.out += w.t.take_output()
    job.edge_trail = None  # 물러나기는 끝난 것으로 둔다
    job.leg, job.goal_id, job.stage, job.homing = None, None, BAY_IN, True
    w.t._clean_leg_done(m, job, w.t._leg(BAY_IN, "home", [pts[0], pts[0]], None))
    w.out += w.t.take_output()
    assert not w.events("CLEAN_LAP_DONE") and w.events("CLEAN_AT_HOME")
    assert job.edge_queue or job.edge_waiting


def test_a_way_back_that_fails_the_sweep_stands_still_as_stuck(monkeypatch):
    w = _world()
    job, cmd, pts = _on_the_edge(w)
    monkeypatch.setattr(w.t._clean_plan, "edge_clear", lambda pts: False)
    w.finish(cmd.goal_id, False, "NAV_ABORTED")
    w.step()
    assert not _retreats(w)
    assert any("back off the edge" in e.detail for e in w.events("CLEAN_STUCK"))


def test_a_blocked_back_off_is_reported_stuck():
    w = _world()
    job, cmd, pts = _on_the_edge(w)
    w.finish(cmd.goal_id, False, "NAV_ABORTED")
    w.step()
    assert job.leg.kind == EDGE_BACK
    w.state[CLEANER_NAME] = "BLOCKED"
    for _ in range(round((w.params.clean_blocked_s + 0.3) / 0.1)):
        w.step()
    assert any("back off the edge" in e.detail for e in w.events("CLEAN_STUCK"))


def test_a_failed_back_off_is_reported_stuck_and_tried_again():
    w = _world()
    job, cmd, pts = _on_the_edge(w)
    w.finish(cmd.goal_id, False, "NAV_ABORTED")
    w.step()
    back = _retreats(w)
    assert back
    w.t.on_move_result(CLEANER_NAME, back[-1].goal_id, False, "NAV_ABORTED")
    w.out += w.t.take_output()
    assert w.events("CLEAN_STUCK") and job.edge_trail is not None
    for _ in range(round((w.params.clean_retry_s + 0.5) / 0.1)):
        w.step()
    assert len(_retreats(w)) == 2


def test_stopped_at_the_join_point_needs_no_back_off():
    w = _world()
    job = _lines_done(w)
    w.step()
    cmd = w.moves()[-1]
    w.pos[CLEANER_NAME] = w.t._clean_plan.edges[0][0]
    w.report()
    w.finish(cmd.goal_id, False, "NAV_ABORTED")
    w.step()
    # 후진하지 않고 다음 다리로 간다
    assert not _retreats(w) and job.leg.kind == EDGE and job.leg.line == 1

