"""헤드리스 세계가 nav_goal 조각에서 따라가는 길을 관제에 알린다(로봇의 move_plan 보고 흉내, H4)."""
from __future__ import annotations

import math

from fake_robots.world.order_run import OrderRun
from fake_robots.world.world import ZoneWorld
from fleet_core.fleet_map.geometry import point_segment_distance

ROBOTS = {"pode1": "P-1", "pode2": "P-2"}


def _run(on: bool, seconds: float = 60.0):
    w = ZoneWorld(layout="v7", seed=3, robots=dict(ROBOTS),
                  overrides={"clean_band_from_plan": on})
    calls, seen, real = [], [], w.manager.on_move_plan

    def spy(robot, order_id, seq_id, points):
        r = w.robots[robot]
        calls.append((w.t, robot, order_id, seq_id, [tuple(p) for p in points]))
        # 알릴 때 로봇 자리와, 관제가 준 주문에서 지금 달리는 조각
        seen.append(((r.x, r.y), r.run and (r.run.order_id, r.run.current)))
        real(robot, order_id, seq_id, points)

    w.manager.on_move_plan = spy
    w.run(seconds)
    return w, calls, seen


def test_a_long_way_keeps_its_end_when_capped():
    from fake_robots.world.link import MOVE_PLAN_POINTS, capped
    way = [(0.01 * k, 0.0) for k in range(100)]
    out = capped(way)
    assert len(out) == MOVE_PLAN_POINTS and out[0] == way[0] and out[-1] == way[-1]
    assert capped(way[:5]) == way[:5]


def test_off_no_plan_is_reported():
    _, calls, _ = _run(False)
    assert calls == []


def test_on_a_nav_goal_segment_reports_its_way_once_and_clears_it_at_the_end():
    w, calls, seen = _run(True)
    plans = [(c, at) for c, at in zip(calls, seen) if c[4]]
    assert plans
    for (_, robot, order_id, seq, points), (at, running) in plans:
        # 관제가 준 주문의, 지금 달리는 nav_goal 조각의 길이다
        assert running is not None and running[0] == order_id
        segment = running[1]
        assert segment.seq_id == seq and segment.mode == "nav_goal"
        assert math.dist(points[-1], (segment.x, segment.y)) < 0.15
        assert 2 <= len(points) <= 40
        # 길은 보고할 때의 로봇 자리 근처에서 시작한다
        assert min(point_segment_distance(at, a, b)
                   for a, b in zip(points, points[1:])) < 0.05
        assert all(math.isfinite(v) for p in points for v in p)
    # 길이 바뀌지 않으면 조각마다 한 번만 보낸다(1 Hz 보고가 아니다)
    keys = [(c[1], c[2], c[3]) for c, _ in plans]
    assert len(keys) < 3 * len(set(keys))
    # 끝난 조각은 빈 목록으로 지운다
    cleared = {(c[1], c[2], c[3]) for c in calls if not c[4]}
    running = {(name, r.run.order_id, r.run.current.seq_id) for name, r in w.robots.items()
               if isinstance(r.run, OrderRun) and r.run.sub is not None}
    done = set(keys) - running
    assert done and done <= cleared
