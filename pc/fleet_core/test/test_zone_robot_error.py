"""Pode가 상태 ERROR를 보고하면 교통 층이 격리한다(RQ-F3). 격리는 한 번이고, 운행 제외(OUT_OF_SERVICE)인
로봇에 온 고장 입력은 다시 격리하지 않는다(F-4)."""
import json

from fleet_core.common.commands import CancelCmd, DispatchResult, RobotIsolated
from fleet_core.manager import FleetManager
from zone_harness import Harness


def isolations(world, robot):
    return [c for c in world.commands if isinstance(c, RobotIsolated) and c.robot == robot]


def erroring(world, *robots):
    """이 로봇들은 다음 보고부터 ERROR를 보고한다."""
    plain = world._state
    world._state = lambda bot: "ERROR" if bot.name in robots else plain(bot)


def test_a_robot_reporting_error_is_isolated_once_with_robot_error():
    world = Harness(speed=0.0)
    world.step()
    call = world.call("WORK", "pode2")
    world.step()
    goal = world.view("pode2")["goal_id"]
    erroring(world, "pode2")
    world.step()
    assert isolations(world, "pode2") == [RobotIsolated("pode2", "ROBOT_ERROR")]
    assert world.result_of(call) == DispatchResult(call, False, "pode2", "ROBOT_ERROR")
    assert CancelCmd("pode2", goal) in world.commands
    world.run(5.0)  # ERROR가 계속 보고된다
    assert len(isolations(world, "pode2")) == 1, "the same robot is isolated once"
    assert world.codes("pode2").count("ROBOT_ISOLATED") == 1
    assert world.view("pode2")["state"] == "ERROR"


def test_a_robot_whose_first_report_is_error_is_isolated_by_that_report():
    """처음 보고로 지도에 오르면서 ERROR면 그 보고에서 바로 격리한다."""
    world = Harness()
    erroring(world, "pode3")
    world.step()
    assert world.view("pode3")["on_map"]
    assert isolations(world, "pode3") == [RobotIsolated("pode3", "ROBOT_ERROR")]


def test_the_robot_detail_goes_into_the_isolation_event():
    world = Harness()
    world.step()
    x, y = world.bots["pode1"].x, world.bots["pode1"].y
    world.traffic.on_robot_state("pode1", x, y, 0.0, "ERROR", detail="FORCED motor test")
    world.step()
    isolated = [e for e in world.events if e.code == "ROBOT_ISOLATED" and e.robot == "pode1"]
    assert [e.level for e in isolated] == ["ERROR"]
    assert isolated[0].detail.startswith("ROBOT_ERROR (FORCED motor test); holds ")


def test_other_states_with_a_detail_do_not_isolate():
    world = Harness()
    world.step()
    x, y = world.bots["pode1"].x, world.bots["pode1"].y
    world.traffic.on_robot_state("pode1", x, y, 0.0, "IDLE", detail="FORCED motor test")
    world.run(1.0)
    assert isolations(world, "pode1") == []


def test_a_robot_out_of_service_is_not_isolated_again():
    """격리 → 운영자가 치움(OUT_OF_SERVICE) 뒤에도 ERROR가 오거나 고장 입력이 와도 다시 격리하지 않는다."""
    world = Harness()
    world.step()
    erroring(world, "pode1")
    world.step()
    assert len(isolations(world, "pode1")) == 1
    assert world.traffic.confirm_clear("pode1", list(world.view("pode1")["held"]), "taken away")
    world.step()
    assert world.view("pode1")["state"] == "OUT_OF_SERVICE"
    world.run(2.0)
    world.traffic.on_robot_fault("pode1", "MOTOR")
    world.step()
    assert len(isolations(world, "pode1")) == 1, "out of service stays out of service"
    assert world.view("pode1")["state"] == "OUT_OF_SERVICE"
    assert world.traffic.status_view("pode1")["fault_reason"] != "MOTOR"


def test_a_robot_not_yet_on_the_map_is_not_isolated_by_its_error():
    """지도에 오르지 못한 로봇(자리 충돌)의 ERROR 보고는 격리하지 않는다. 오른 뒤의 ERROR만 센다."""
    world = Harness(starts={"pode1": "P-1", "pode2": "P-1", "pode3": "P-3"})
    erroring(world, "pode2")
    for _ in range(3):
        world.step()
    assert world.view("pode2")["on_map"] is False
    assert isolations(world, "pode2") == []


def test_the_manager_records_the_detail_only_when_there_is_one(tmp_path):
    lines = []
    world = Harness(tick_order="manager", manager_inputs=True)
    core = world.manager
    core._write = lines.append
    world.step()
    x, y = world.bots["pode1"].x, world.bots["pode1"].y
    lines.clear()
    core.on_robot_state("pode1", x, y, 0.0, "IDLE", 80.0)
    core.on_robot_state("pode1", x, y, 0.0, "ERROR", 80.0, "pode1", float("nan"), float("nan"),
                        "", "", "FORCED motor test")
    plain, error = [e for e in map(json.loads, lines) if e.get("in") == "on_robot_state"]
    assert plain["args"] == ["pode1", x, y, 0.0, "IDLE", 80.0]
    assert error["args"][-2:] == ["", "FORCED motor test"]
    assert len(error["args"]) == 12
    replayed = Harness(tick_order="manager", manager_inputs=True)
    replayed.step()
    getattr(replayed.manager, error["in"])(*error["args"])  # tools/replay.py와 같은 부르기
    replayed.step()
    isolated = [e for e in replayed.events if e.code == "ROBOT_ISOLATED" and e.robot == "pode1"]
    assert isolated and isolated[0].detail.startswith("ROBOT_ERROR (FORCED motor test)")
    assert isinstance(core, FleetManager)
