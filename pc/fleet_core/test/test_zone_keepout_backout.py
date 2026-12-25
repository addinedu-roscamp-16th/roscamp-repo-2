"""도크로 들어가는 정해진 길에서 막힌 자리가 금지 구역 안이면 되돌아 나온다(keepout_backout, D44).

금지 구역은 도크 구역보다 몸 반폭만큼 넓어서, 그 띠에 선 로봇은 관제 눈에는 홀이지만 Nav2는 거기서 길을 못 만든다.
"""
from dataclasses import replace

import pytest
from fleet_core.common.params import load_params
from fleet_core.fleet_map import load_fleet_map
from fleet_core.fleet_map.keepout import in_keepout, mask
from fleet_core.traffic.zone.base import HERE
from test_zone_block_marks import Seeing

BEFORE_W = (1.83, 0.43, 0.05)  # Q1 -> W_F 길 위. 로봇은 띠(y 0.33 ~ 0.395) 안에 선다


def on(**kw):
    return replace(load_params(), keepout_backout=True, **kw)


def entering(params=None, obstacle=BEFORE_W, starts=None, dock_front=True):
    """Q2의 pode1을 작업대로 부른다."""
    world = Seeing(layout="v7", starts=starts or {"pode1": "Q2", "pode2": "P-2", "pode3": "P-3"},
                   params=params or load_params(), dock_front=dock_front)
    if obstacle:
        world.obstacles.append(obstacle)
    world.report()
    return world, world.call("WORK", "pode1")


def test_off_the_strip_still_counts_as_the_entrance_node_so_no_nav2_goal_leaves_it():
    """끔에서도 W 앞 띠의 로봇은 Q1 위로 쳐서, W로 가는 정해진 길이 다시 열릴 때까지 그 자리에서 기다린다."""
    world, _ = entering()
    assert marked_blocked(world)
    sent = len(world.legs("pode1"))
    world.run(50.0)
    assert len(world.legs("pode1")) == sent and world.traffic._on_node(world.traffic._robots["pode1"])


def marked_blocked(world):
    return world.run_until(lambda: "ZONE_MARKED_BLOCKED" in world.codes("pode1"), 90.0)


def stopped_in_the_strip(world):
    bot = world.bots["pode1"]
    assert world.site.zone_at(bot.x, bot.y) == "HALL"
    assert in_keepout(world.site, bot.x, bot.y)


def test_the_switch_is_off_in_the_shipped_params():
    assert load_params().keepout_backout is False


def test_in_keepout_agrees_with_every_cell_of_the_mask_picture():
    site, res, origin = load_fleet_map("v7"), 0.01, (-0.15, -0.15)
    grid = mask(site, 228, 128, res, origin)
    for j, row in enumerate(grid):
        for i, shut in enumerate(row):
            x, y = origin[0] + (i + 0.5) * res, origin[1] + (j + 0.5) * res
            assert in_keepout(site, x, y) == shut, (x, y)


@pytest.mark.parametrize("dock_front", [True, False])
def test_off_it_sends_another_way_from_inside_the_strip_as_before(dock_front):
    world, _ = entering(dock_front=dock_front)
    assert marked_blocked(world)
    stopped_in_the_strip(world)
    detail = [e.detail for e in world.events if e.code == "REROUTE"]
    assert detail == ["another way to W"]
    assert not world.retreats("pode1")


@pytest.mark.parametrize("dock_front", [True, False])
def test_on_it_backs_out_to_the_entrance_before_any_nav2_goal(dock_front):
    world, call = entering(on(), dock_front=dock_front)
    assert marked_blocked(world)
    stopped_in_the_strip(world)
    assert [e.detail for e in world.events if e.code == "REROUTE"] == [
        "backs out to Q1, then another way"]
    assert not any(a.startswith(HERE) for a, _ in world.traffic._blocked)
    first = world.legs("pode1")[-1]  # 막힘을 표시한 그 차례에 물러나기를 보낸다
    assert (first.mode, first.target_id) == ("retreat", "Q1")
    assert world.run_until(lambda: world.traffic._robots["pode1"].node == "Q1"
                           and world.traffic._robots["pode1"].goal is None, 20.0)
    bot = world.bots["pode1"]
    assert not in_keepout(world.site, bot.x, bot.y)
    world.obstacles.clear()
    assert world.run_until(lambda: world.result_of(call), 300.0), world.log[-15:]
    assert world.result_of(call).success
    assert not world.problems


def in_the_strip(params, others):
    """pode1을 띠 안에 막아 세운다. others는 남은 로봇의 자리."""
    world, _ = entering(params, starts={"pode1": "Q1", "pode2": "P-2", "pode3": "P-3"})
    assert world.run_until(lambda: world.bots["pode1"].stuck, 30.0)
    stopped_in_the_strip(world)
    m, other = world.traffic._robots["pode1"], world.traffic._robots["pode2"]
    other.x, other.y = others
    return world, m, other


def test_on_it_waits_for_a_robot_standing_behind_it():
    world, m, _ = in_the_strip(on(), (1.82, 0.20))
    assert world.traffic._behind_on_the_way_back(m) == "pode2"
    world, m, _ = in_the_strip(load_params(), (1.82, 0.20))
    assert world.traffic._behind_on_the_way_back(m) == ""


def test_on_it_backs_out_for_a_robot_ahead_of_it_too():
    world, m, other = in_the_strip(on(), (1.83, 0.52))
    assert world.traffic._yield_to_robot(m, other, world.now)
    assert m.avoid.retreat_to == "Q1"


def test_on_a_block_outside_the_keepout_still_takes_another_way():
    world, _ = entering(on(), obstacle=(1.82, 0.36, 0.04))
    assert marked_blocked(world)
    bot = world.bots["pode1"]
    assert not in_keepout(world.site, bot.x, bot.y)
    assert [e.detail for e in world.events if e.code == "REROUTE"] == ["another way to W"]


def test_on_a_planner_leg_is_left_alone():
    """정해진 길이 아니면(Nav2 goal) 되짚을 길이 없다."""
    site = load_fleet_map("v7")
    world, _ = entering(on(), obstacle=None, starts={"pode1": "E-3", "pode2": "P-2", "pode3": "P-1"})
    world.run(2.0)
    m = world.traffic._robots["pode1"]
    m.x, m.y = 1.745, 0.37
    assert in_keepout(site, m.x, m.y)
    assert not world.traffic._backs_out(m, site.edge("E-3", "Q2"))
