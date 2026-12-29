"""도크 앞 자리(S7-2 · 4): 마커 도크(W · O · 주차 칸)로 가면 앞 자리에서 마커를 보고 서서 Dock을 부른다.
도킹 노드가 도크 자리까지 옮긴다(하네스는 앞 자리에 선 로봇만 옮긴다). 스위치(dock_front)를 끄면 예전처럼
도크 자리까지 몰고 가고 주차는 후진으로 들어간다."""
import math
from dataclasses import replace

import pytest
from fleet_core.common.commands import DockCmd, RetreatCmd
from fleet_core.common.params import load_params
from fleet_core.fleet_map import DOCK_IN, load_fleet_map
from zone_harness import Harness

ORDER_MODEL = pytest.mark.parametrize("order_model", [False, True])
# O_F(0.30, 0.78)에서 북쪽 벽 마커 중심(0.25, 0.98)을 보는 방향
O_F_DEG = math.degrees(math.atan2(0.98 - 0.78, 0.25 - 0.30))
STATIONS = pytest.mark.parametrize("station, dock, front, yaw_deg", [
    ("WORK", "W", "W_F", 0.0), ("OUTBOUND", "O", "O_F", O_F_DEG)])


def front_world(order_model=False, starts=None, dock_front=True):
    world = Harness(layout="v7", starts=starts or {"pode1": "P-1"},
                    params=replace(load_params(), use_order_model=order_model),
                    dock_front=dock_front)
    world.report()
    return world


def last_leg_before(world, robot, goal_id):
    return [leg for leg in world.legs(robot) if leg.goal_id < goal_id][-1]


def parked(world, robot):
    return world.phase(robot) == "PARKED"


# ---- 지도: 앞 자리와 도킹 구간 ----

def test_the_v7_map_gives_each_marker_dock_a_front_and_a_dock_id():
    site = load_fleet_map("v7")
    assert {dock: front.node for dock, front in site.fronts.items()} == {
        "W": "W_F", "O": "O_F", "P-1": "E-1", "P-2": "E-2", "P-3": "E-3"}
    assert site.dock_ids == {"W": "WORK", "O": "OUTBOUND", "P-1": "P-1", "P-2": "P-2",
                             "P-3": "P-3"}
    assert site.front_only == {"W_F", "O_F"}
    for dock, edge in site.dock_ins.items():
        assert (edge.a, edge.b, edge.mode) == (site.fronts[dock].node, dock, DOCK_IN)
        assert edge not in list(site.edges()), "도킹 구간은 지도의 길이 아니다"
    # 작업대는 앞 자리에서 오른쪽으로 돌면 측면 마커(동쪽)를 본다. 출고는 북쪽 벽 측면 마커(ID 1)를 왼쪽으로 비스듬히 본다
    assert math.degrees(site.fronts["W"].yaw) == pytest.approx(0.0)
    assert math.degrees(site.fronts["O"].yaw) == pytest.approx(O_F_DEG)
    for spot in site.parking:
        assert math.degrees(site.fronts[spot].yaw) == pytest.approx(-90.0), "주차 마커는 남쪽 벽"


def test_a_map_without_markers_has_no_fronts():
    site = load_fleet_map("d2")
    assert site.fronts == {} and site.dock_ins == {} and site.front_only == frozenset()


# ---- 스테이션: 앞 자리에서 Dock ----

@ORDER_MODEL
@STATIONS
def test_a_call_stops_at_the_front_facing_the_marker_then_docks(order_model, station, dock,
                                                                front, yaw_deg):
    world = front_world(order_model)
    goal = world.call(station, "pode1")
    assert world.run_until(lambda: world.result_of(goal), 120.0), world.log[-30:]
    assert world.result_of(goal).success
    docks = world.sent(DockCmd, "pode1")
    assert [c.dock_id for c in docks] == [station]
    last = last_leg_before(world, "pode1", docks[0].goal_id)
    assert last.target_id == front
    assert math.remainder(last.yaw - math.radians(yaw_deg), math.tau) == pytest.approx(0.0, abs=1e-9)
    assert dock not in [leg.target_id for leg in world.legs("pode1")], "도크 자리로는 몰지 않는다"
    assert world.view("pode1")["node"] == dock
    assert world.codes("pode1").count("DOCK_FRONT") == 1
    assert not world.problems


@STATIONS
def test_the_robot_holds_the_dock_while_it_docks_from_the_front(station, dock, front, yaw_deg):
    world = front_world()
    world.call(station, "pode1")
    assert world.run_until(lambda: world.sent(DockCmd, "pode1"), 120.0), world.log[-30:]
    grants = world.traffic.grants
    assert grants.node_holder(dock) == "pode1" and grants.node_holder(front) == "pode1"
    assert grants.holders(world.site.nodes[dock].zone) == ("pode1",)
    world.run(1.0)  # 하네스 도킹은 끝나기 전이다
    assert grants.node_holder(dock) == "pode1", "도킹하는 동안 도크 노드를 놓지 않는다"


@STATIONS
def test_a_failed_dock_at_the_front_docks_again_from_there(station, dock, front, yaw_deg):
    world = front_world()
    world.dock_fails.add("pode1")
    goal = world.call(station, "pode1")
    assert world.run_until(lambda: "GOAL_RETRY" in world.codes("pode1"), 120.0), world.log[-30:]
    world.dock_fails.clear()
    assert world.run_until(lambda: world.result_of(goal), 60.0), world.log[-30:]
    assert world.result_of(goal).success
    assert [c.dock_id for c in world.sent(DockCmd, "pode1")] == [station, station]
    assert not world.retreats("pode1"), "물러났다 다시 들어오기(DOCK_REAPPROACH)는 하지 않는다"
    assert "DOCK_REAPPROACH" not in world.codes("pode1")
    assert world.view("pode1")["node"] == dock


# ---- 주차: 앞 자리(칸 입구)에서 마커 도킹 ----

@ORDER_MODEL
def test_parking_docks_into_the_bay_from_its_entrance_without_backing_in(order_model):
    world = front_world(order_model, starts={"pode1": "W"})
    world.traffic.on_release("pode1")
    assert world.run_until(lambda: parked(world, "pode1"), 120.0), world.log[-30:]
    docks = world.sent(DockCmd, "pode1")
    assert len(docks) == 1 and docks[0].dock_id in world.site.parking
    spot = docks[0].dock_id
    last = last_leg_before(world, "pode1", docks[0].goal_id)
    assert last.target_id == world.site.fronts[spot].node
    assert math.degrees(last.yaw) == pytest.approx(-90.0), "칸 입구에서 남쪽 벽 마커를 본다"
    assert not world.retreats("pode1") and not world.sent(RetreatCmd, "pode1")
    assert world.view("pode1")["node"] == spot
    assert not world.problems


def test_a_failed_parking_dock_docks_again_from_the_entrance():
    world = front_world(starts={"pode1": "W"})
    world.dock_fails.add("pode1")
    world.traffic.on_release("pode1")
    assert world.run_until(lambda: "GOAL_RETRY" in world.codes("pode1"), 120.0), world.log[-30:]
    world.dock_fails.clear()
    assert world.run_until(lambda: parked(world, "pode1"), 60.0), world.log[-30:]
    spots = [c.dock_id for c in world.sent(DockCmd, "pode1")]
    assert len(spots) == 2 and spots[0] == spots[1]
    assert world.view("pode1")["node"] == spots[0]


def test_three_failed_parking_docks_isolate_the_robot():
    """Q-28 기록대로: 재시도 한도를 넘으면 스테이션 도킹처럼 격리한다."""
    world = front_world(starts={"pode1": "W"})
    world.dock_fails.add("pode1")
    world.traffic.on_release("pode1")
    assert world.run_until(lambda: "GOAL_FAILED" in world.codes("pode1"), 180.0), world.log[-30:]
    limit = world.params.move_retry_limit
    assert len(world.sent(DockCmd, "pode1")) == limit + 1
    assert world.phase("pode1") != "PARKED"


# ---- 스위치를 끄면 예전 흐름 ----

def test_with_the_switch_off_the_robot_drives_to_the_dock_and_backs_into_the_bay():
    world = front_world(dock_front=False)
    goal = world.call("WORK", "pode1")
    assert world.run_until(lambda: world.result_of(goal), 120.0), world.log[-30:]
    targets = [leg.target_id for leg in world.legs("pode1")]
    assert "W" in targets and not set(targets) & world.site.front_only
    assert "DOCK_FRONT" not in world.codes("pode1")
    world.traffic.on_release("pode1")
    assert world.run_until(lambda: parked(world, "pode1"), 120.0), world.log[-30:]
    assert world.retreats("pode1"), "주차는 후진(bay_in)으로 들어간다"
    assert [c.dock_id for c in world.sent(DockCmd, "pode1")] == ["WORK"]


# ---- 줄이 차서 칸에서 기다리기(standby) ----

def test_a_robot_waiting_in_a_bay_for_the_line_docks_in_and_keeps_its_call():
    """대기 자리가 모두 차면 칸으로 기다리러 간다: 칸 입구에서 마커 도킹으로 들어가고, 부름은 그대로다."""
    world = Harness(layout="v7", starts={"pode1": "O", "pode2": "W", "pode3": "P-3"},
                    dock_front=True)
    world.report()
    at_work, at_out = world.call("WORK", "pode2"), world.call("OUTBOUND", "pode1")
    assert world.run_until(lambda: world.result_of(at_work) and world.result_of(at_out), 60.0)
    for _ in range(3):
        world.call("WORK")
    assert world.run_until(lambda: world.traffic.grants.node_holder("Q2") == "pode3", 60.0)
    world.traffic.on_release("pode1")
    assert world.run_until(lambda: any(c.dock_id in world.site.parking
                                       for c in world.sent(DockCmd, "pode1")), 120.0), \
        world.log[-30:]
    assert world.run_until(lambda: world.view("pode1")["node"] in world.site.parking, 30.0)
    assert world.phase("pode1") == "TO_WORK", "칸에 들어가도 작업대 부름을 놓지 않는다"
    assert not world.problems


# ---- 결과 모름: 보고 자세가 들어갈 도크(주차 칸)면 성공 ----

@pytest.mark.parametrize("in_bay", [True, False])
def test_a_parking_dock_that_lost_its_result_settles_from_the_bay_pose(in_bay):
    world = front_world(starts={"pode1": "W"})
    world.traffic.on_release("pode1")
    assert world.run_until(lambda: world.sent(DockCmd, "pode1"), 120.0), world.log[-30:]
    cmd = world.sent(DockCmd, "pode1")[0]
    bot = world.bots["pode1"]
    bot.dock = None  # 결과가 오지 않는다
    if in_bay:
        bot.x, bot.y = world.site.node_pose(cmd.dock_id)
        bot.yaw = world.site.nodes[cmd.dock_id].yaw
    world.traffic.on_goal_lost("pode1", cmd.goal_id)
    if in_bay:
        assert world.run_until(lambda: parked(world, "pode1"), 30.0), world.log[-30:]
        assert world.view("pode1")["node"] == cmd.dock_id
    else:
        assert world.run_until(lambda: "GOAL_RETRY" in world.codes("pode1"), 30.0), \
            world.log[-30:]
        assert world.phase("pode1") == "TO_PARK"


# ---- 도킹 중에 단계가 바뀜, 칸 입구에 다른 방향으로 선 로봇 ----

def test_a_call_during_a_parking_dock_keeps_the_bay_and_leaves_from_it():
    """주차 Dock이 도는 동안 부름이 와도 칸을 쥐고, 성공하면 칸에 선 것으로 보고 거기서 작업대로 간다."""
    world = front_world(starts={"pode1": "W"})
    world.traffic.on_release("pode1")
    assert world.run_until(lambda: world.sent(DockCmd, "pode1"), 120.0), world.log[-30:]
    spot = world.sent(DockCmd, "pode1")[0].dock_id
    goal = world.call("WORK")
    world.step()
    assert world.phase("pode1") == "TO_WORK"
    assert world.traffic.grants.node_holder(spot) == "pode1", "도킹하는 동안 칸을 놓지 않는다"
    assert world.run_until(lambda: world.bots["pode1"].dock is None, 30.0)
    world.step()
    assert world.view("pode1")["node"] == spot and world.phase("pode1") == "TO_WORK"
    assert world.result_of(goal) is None, "칸 도킹을 작업대 도착으로 보지 않는다"
    assert world.run_until(lambda: world.result_of(goal), 120.0), world.log[-30:]
    assert [c.dock_id for c in world.sent(DockCmd, "pode1")] == [spot, "WORK"]
    assert not world.problems


def test_a_robot_at_a_bay_entrance_facing_away_turns_to_the_marker_before_docking():
    world = front_world(starts={"pode1": "E-1"})  # 하네스 로봇은 동쪽(yaw 0)을 본다
    assert world.run_until(lambda: parked(world, "pode1"), 60.0), world.log[-30:]
    docks = world.sent(DockCmd, "pode1")
    assert [c.dock_id for c in docks] == ["P-1"]
    turn = last_leg_before(world, "pode1", docks[0].goal_id)
    assert turn.target_id == "E-1" and math.degrees(turn.yaw) == pytest.approx(-90.0)


def test_a_robot_at_a_bay_entrance_already_facing_the_marker_docks_at_once():
    world = Harness(layout="v7", starts={"pode1": "E-1"}, dock_front=True)
    world.bots["pode1"].yaw = -math.pi / 2
    world.report()
    assert world.run_until(lambda: parked(world, "pode1"), 60.0), world.log[-30:]
    assert not world.legs("pode1") and len(world.sent(DockCmd, "pode1")) == 1


def test_a_failed_turn_at_the_front_is_not_taken_for_facing_the_marker():
    """선 자리 회전이 실패해 노드 위에서 '도착한 셈'이 되어도, 틀어진 채로는 Dock을 부르지 않고 다시 돈다."""
    from fleet_core.common.commands import MoveCmd
    world = front_world(starts={"pode1": "E-1"})  # 동쪽(yaw 0)을 본다
    assert world.run_until(lambda: world.sent(MoveCmd, "pode1"), 10.0), world.log[-30:]
    turn = world.sent(MoveCmd, "pode1")[0]
    world.bots["pode1"].cmd = None  # 돌지 못하고 중단된다
    world.inputs.on_move_result("pode1", turn.goal_id, False, "NAV_ABORTED")
    world.run(0.5)
    assert not world.sent(DockCmd, "pode1"), "틀어진 채 Dock을 부르지 않는다"
    assert "GOAL_RETRY" in world.codes("pode1")
    assert world.run_until(lambda: parked(world, "pode1"), 60.0), world.log[-30:]
    assert len(world.sent(MoveCmd, "pode1")) == 2 and len(world.sent(DockCmd, "pode1")) == 1


def turns(world, robot):
    """보낸 이동 명령(조각 하나씩, 또는 order의 첫 update)."""
    from fleet_core.common.commands import MoveCmd, MoveOrderCmd
    return [c for c in world.sent((MoveCmd, MoveOrderCmd), robot)
            if not isinstance(c, MoveOrderCmd) or c.update_id == 0]


def hold(world, robot):
    """하네스 로봇이 받은 이동을 하지 않는다."""
    bot = world.bots[robot]
    bot.cmd = bot.run = None
    bot.points = []


@pytest.mark.parametrize("order_model", [False, True])
def test_a_turn_at_the_front_that_keeps_failing_ends_in_goal_failed(order_model):
    """회전이 실패해 노드 위에서 '도착한 셈'이 되어 시도 수가 지워져도, 이어서 세어 한도에서 멈춘다."""
    world = front_world(order_model, starts={"pode1": "E-1"})  # 동쪽(yaw 0)을 본다
    aborted = set()

    def abort_turns():
        for cmd in turns(world, "pode1"):
            if cmd.goal_id not in aborted:
                aborted.add(cmd.goal_id)
                hold(world, "pode1")  # 돌지 못하고 중단된다
                world.inputs.on_move_result("pode1", cmd.goal_id, False, "NAV_ABORTED")
        return "GOAL_FAILED" in world.codes("pode1")

    assert world.run_until(abort_turns, 60.0), world.log[-30:]
    limit = world.traffic.params.move_retry_limit
    assert world.codes("pode1").count("GOAL_RETRY") == limit
    assert len(aborted) == limit + 1 and not world.sent(DockCmd, "pode1")


@pytest.mark.parametrize("order_model", [False, True])
def test_a_turn_reported_done_before_a_fresh_state_waits_for_one(order_model):
    """회전 성공 결과가 마지막 상태 보고보다 먼저 와도, 회전 전 방향으로 실패를 세지 않고 새 보고를 기다린다."""
    world = front_world(order_model, starts={"pode1": "E-1"})  # 동쪽(yaw 0)을 본다
    world.silent.add("pode1")  # 명령을 받아도 움직이지 않고, 결과 뒤 보고도 아직 오지 않았다
    assert world.run_until(lambda: turns(world, "pode1"), 10.0), world.log[-30:]
    turn = turns(world, "pode1")[0]
    hold(world, "pode1")
    world.inputs.on_move_result("pode1", turn.goal_id, True, "", 1)
    world.step()
    assert "GOAL_RETRY" not in world.codes("pode1") and not world.sent(DockCmd, "pode1")
    world.bots["pode1"].yaw = -math.pi / 2  # 실제로는 돌았다
    world.silent.discard("pode1")
    world.step()
    assert [c.dock_id for c in world.sent(DockCmd, "pode1")] == ["P-1"]
    assert "GOAL_RETRY" not in world.codes("pode1")
