"""merge_slowdown: 곧 빌 도크의 대기 지점 바로 앞에서만 줄여 서지 않고 들어간다(관제 merge_pace.py, 세계는 PaceCmd를 속도 상한으로 쓴다)."""
from __future__ import annotations

import math

import pytest
from fake_robots.world.world import ZoneWorld
from fleet_core import coverage
from fleet_core.common.commands import PaceCmd
from fleet_core.common.params import load_params
from fleet_core.fleet_map.geometry import point_segment_distance
from fleet_core.manager import FleetManager

ROBOTS = {"pode1": "P-2", "pode2": "P-3"}
SEED = 2  # 대기 지점 앞 merge_zone_m 안에서 늦추는 일이 생기는 판


def run(on, seed=3, seconds=None, **extra):
    w = ZoneWorld(layout="v7", seed=seed, robots=dict(ROBOTS), dock_s=26.0, rng_per_robot=True,
                  overrides={"merge_slowdown": on, **extra})
    w.stood = []  # 위반이 날 때마다 (그 로봇의 자리, 코드)
    for _ in range(round((seconds or 900.0) / w.dt)):
        seen = len(w.violations)
        w.step()
        w.stood += [(w.robots[v.robot].pose if v.robot else None, v.code) for v in w.violations[seen:]]
        if seconds is None and w.orders_done():
            break
    return w, sum(w.order_metrics.base_waits)


@pytest.fixture(scope="module")
def pair():
    return run(False, seed=SEED), run(True, seed=SEED)


def test_off_by_default_and_no_command_when_off(pair):
    assert load_params().merge_slowdown is False
    (off, _), _ = pair
    assert not off.commands_of(PaceCmd)


def test_on_the_wait_before_the_docks_does_not_grow_and_nothing_is_violated(pair):
    (off, waited), (on, less) = pair
    assert on.orders_done() and off.orders_done()
    assert less < waited
    # 급행 끝 대기 자리 O_X에서 출고가 비기를 5 s 조금 넘게 기다리는 것만 허용한다
    o_x = on.site.node_pose("O_X")
    for pose, code in on.stood:
        assert code == "I5_STANDING" and math.dist(pose[:2], o_x[:2]) < 0.02, (pose, code)
    assert len(on.stood) == len(on.violations) <= len(off.violations) and on.guard_stops == 0


def test_speeds_stay_between_the_bounds(pair):
    _, (on, _) = pair
    sent = on.commands_of(PaceCmd)
    p = on.params
    assert sent and all(c.speed_mps == 0.0 or p.merge_min_speed_mps <= c.speed_mps < p.nav_speed_mps
                        for c in sent)


def test_a_robot_in_a_dock_zone_is_not_paced():
    w = ZoneWorld(layout="v7", seed=3, robots=dict(ROBOTS), dock_s=26.0, rng_per_robot=True,
                  overrides={"merge_slowdown": True})
    for _ in range(4000):
        before = len(w.commands)
        w.step()
        for _, c in w.commands[before:]:
            if isinstance(c, PaceCmd) and c.speed_mps > 0.0:
                held = w.grants().held_by(c.robot)
                assert all(w.site.zones[z].kind != "dock" for z in held)


def test_the_world_caps_the_speed_until_it_is_cleared():
    w, _ = run(False, seconds=5.0)
    r = w.robots["pode1"]
    full = r.run.sub.speed
    w.send(PaceCmd("pode1", r.run.goal_id, 0.05))
    assert r.run.sub.speed == 0.05
    w.send(PaceCmd("pode1", r.run.goal_id, 0.0))
    assert r.run.sub.speed == full


def test_a_limit_for_another_goal_is_ignored():
    w, _ = run(False, seconds=5.0)
    r = w.robots["pode1"]
    full = r.run.sub.speed
    w.send(PaceCmd("pode1", r.run.goal_id - 1, 0.05))
    assert r.run.sub.speed == full


def test_the_limit_is_scaled_from_the_speed_the_eta_uses():
    w, _ = run(True, seed=904, nav_eta_speed_ratio=0.6)
    sent = [c.speed_mps for c in w.commands_of(PaceCmd) if c.speed_mps > 0.0]
    assert sent and max(sent) <= 0.6 * w.params.nav_speed_mps


def test_slows_only_in_the_last_stretch_and_clear_of_the_cleaning_lines():
    """대기 지점(W는 Q1, O는 O_X) 앞 merge_zone_m 밖이나 청소 줄 위에서는 늦추지 않는다."""
    paced = 0
    for seed in (901, 902, 903):
        w = ZoneWorld(layout="v7", seed=seed, robots={**ROBOTS, "pode3": "P-1"},
                      manager_factory=lambda *args: FleetManager(*args, cleaners=("pode3",)),
                      dock_s=26.0, rng_per_robot=True, overrides={"merge_slowdown": True})
        lines, p = coverage.make_plan(w.site, coverage.Params()).lines, w.params
        moved = p.nav_speed_mps * w.dt * 2  # 보고와 명령이 늦는 동안 움직인 거리
        while w.t < 600.0 and not w.orders_done():
            w.step()
            for name in ROBOTS:
                r = w.robots[name]
                if not r.speed_cap:
                    continue
                gate = "Q1" if w.traffic.robot_view(name)["state"] == "TO_WORK" else "O_X"
                assert math.dist(r.pose, w.site.node_pose(gate)) <= p.merge_zone_m + moved
                assert all(point_segment_distance(r.pose, a, b) > p.clean_conflict_reach_m - moved
                           for a, b, _ in lines)
                paced += 1
    assert paced
