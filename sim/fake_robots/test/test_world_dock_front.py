"""헤드리스 세계(ZoneWorld)의 도킹도 가짜 Pode처럼 도크 앞 자리를 받는다(#61 후속, S7-2).

마커 표가 있는 도크는 도크 자리에서 5 cm 안이거나, 앞 자리에서 5 cm · 15도 안에서 Dock을 받고
도킹이 끝나면 로봇이 도크 자리에 있다. 그 밖에서는 예전처럼 실패한다.
"""
import math

from fake_robots.world import Stuck, ZoneWorld
from fleet_core.common.commands import DockCmd
from world_helpers import place, quiet_world, results


def _dock(world, dock_id, x, y, yaw):
    place(world, "pode1", x, y, yaw)
    world.send(DockCmd("pode1", 1, dock_id))
    assert world.run_until(lambda: results(world, "on_dock_result"), timeout_s=10)
    return results(world, "on_dock_result")[0][2]


def _codes(world):
    return [v.code for v in world.violations]


def _front(world, dock):
    front = world.site.fronts[dock]
    return (*world.site.node_pose(front.node), front.yaw)


def test_dock_from_the_front_spot_ends_on_the_dock():
    world = quiet_world("v7")
    assert _dock(world, "WORK", *_front(world, "W"))
    r = world.robots["pode1"]
    assert math.dist(r.pose, world.site.node_pose("W")) < 1e-6
    assert abs(math.remainder(r.yaw - world.site.nodes["W"].yaw, math.tau)) < 1e-6
    assert r.docked_at == "WORK"
    # 대역 관제는 WORK_DOCK을 쥐여 주지 않아 I3는 남는다. 명령 위반(I4)만 없으면 된다
    assert "I4_COMMAND" not in _codes(world)


def test_dock_into_a_parking_bay_from_its_entrance():
    world = quiet_world("v7", robots={"pode1": "E-2"})
    assert _dock(world, "P-1", *_front(world, "P-1"))
    assert math.dist(world.robots["pode1"].pose, world.site.node_pose("P-1")) < 1e-6
    assert "I4_COMMAND" not in _codes(world)


def test_dock_on_the_dock_itself_is_still_taken():
    world = quiet_world("v7")
    assert _dock(world, "WORK", *world.site.node_pose("W"), world.site.nodes["W"].yaw)
    assert math.dist(world.robots["pode1"].pose, world.site.node_pose("W")) < 1e-6


def test_dock_at_the_front_spot_facing_away_from_the_marker_fails():
    world = quiet_world("v7")
    x, y, yaw = _front(world, "W")
    assert not _dock(world, "WORK", x, y, yaw + math.radians(30))
    assert math.dist(world.robots["pode1"].pose, (x, y)) < 1e-6


def test_dock_far_from_the_dock_fails():
    world = quiet_world("v7")
    assert not _dock(world, "WORK", *world.site.node_pose("Q1"), 0.0)
    assert "I4_COMMAND" in _codes(world)


def test_dock_to_a_node_that_is_no_dock_fails():
    world = quiet_world("v7")
    assert not _dock(world, "Q1", *world.site.node_pose("Q1"), 0.0)
    assert "I4_COMMAND" in _codes(world)


def test_a_stuck_robot_is_not_carried_from_the_front_spot_to_the_dock():
    """바퀴 고장(Stuck)인 로봇은 앞 자리에서 도크 자리로 옮겨지지 않는다(가짜 Pode처럼 선다)."""
    world = quiet_world("v7", injections=[Stuck("pode1", 0.0)])
    x, y, yaw = _front(world, "W")
    place(world, "pode1", x, y, yaw)
    world.send(DockCmd("pode1", 1, "WORK"))
    world.run(5.0)
    assert not results(world, "on_dock_result")
    assert math.dist(world.robots["pode1"].pose, (x, y)) < 1e-6


def test_v7_transport_orders_finish_with_the_front_spot_on():
    world = ZoneWorld(layout="v7", seed=1)
    assert world.params.dock_front
    assert world.run_until(world.orders_done, timeout_s=900)
    assert "DOCK_FAILED" not in [res.reason for _, _, res in world.results]
