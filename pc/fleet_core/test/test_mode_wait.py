"""로봇 모드가 맞기 전 목표 보류와 배정 닫기(RQ-F2). 보류는 교통 층에서 한다: goal을 내지 않으므로
멈춤 감시(GOAL_STALLED)도 재시도도 세지 않는다."""
import json

from fleet_core.common.commands import DockCmd, RobotIsolated
from zone_harness import Harness

ROBOTS = ("pode1", "pode2", "pode3")
TROUBLE = ("GOAL_STALLED", "GOAL_RETRY", "GOAL_FAILED", "ROBOT_ISOLATED")


def waiting_world(**kwargs):
    world = Harness(**kwargs)
    for robot in ROBOTS:
        assert world.traffic.set_mode_wait(robot, True)
    world.step()
    return world


def troubles(world):
    return [c for c in world.codes() if c in TROUBLE]


def test_robots_waiting_for_their_mode_take_no_call_and_get_no_goal_for_30_s():
    world = waiting_world()
    call = world.call("WORK")
    world.run(30.0)
    assert world.legs() == [] and world.sent(DockCmd) == []
    assert world.result_of(call) is None
    assert troubles(world) == []
    assert not any(isinstance(c, RobotIsolated) for c in world.commands)
    world.traffic.set_mode_wait("pode2", False)
    assert world.run_until(lambda: world.legs("pode2"), 10.0), "the settled robot answers the call"
    assert world.legs("pode1") == [] and world.legs("pode3") == []


def test_a_robot_called_by_name_holds_its_goals_until_its_mode_matches():
    """이름으로 부른 호출(출고 등)도 goal은 보류한다."""
    world = waiting_world()
    call = world.call("WORK", "pode2")
    world.run(30.0)
    assert world.legs("pode2") == [] and troubles(world) == []
    world.traffic.set_mode_wait("pode2", False)
    assert world.run_until(lambda: world.result_of(call) is not None, 200.0)
    assert world.result_of(call).success
    assert troubles(world) == []


def test_a_running_goal_goes_on_and_the_next_one_waits_without_a_stall():
    world = Harness()
    world.step()
    call = world.call("WORK", "pode2")
    assert world.run_until(lambda: world.legs("pode2"), 10.0)
    world.traffic.set_mode_wait("pode2", True)  # 하던 goal 중에 모드가 바뀌었다
    sent = len(world.legs("pode2"))
    goal = world.view("pode2")["goal_id"]
    world.run(40.0)
    assert world.view("pode2")["goal_id"] in (goal, None)
    assert len(world.legs("pode2")) <= sent + 1, "at most the leg it was driving"
    assert troubles(world) == [], "no stall while it waits without a goal"
    world.traffic.set_mode_wait("pode2", False)
    assert world.run_until(lambda: world.result_of(call) is not None, 200.0)
    assert world.result_of(call).success


def test_a_closed_dispatch_answers_no_call_and_opening_it_lets_a_robot_answer():
    world = Harness()
    world.step()
    assert world.traffic.set_dispatch_open(False)
    assert not world.traffic.set_dispatch_open(False), "no change"
    call = world.call("WORK")
    world.run(30.0)
    assert world.legs() == [] and world.result_of(call) is None and troubles(world) == []
    world.traffic.set_dispatch_open(True)
    assert world.run_until(lambda: world.legs(), 10.0)


def test_a_robot_waiting_for_its_mode_is_not_sent_to_park_to_make_way():
    world = waiting_world()
    m = world.traffic._robots["pode1"]
    assert world.traffic._to_parking(m, "INFO", "HALL_YIELD", "test") is False
    assert world.legs("pode1") == []


def test_the_manager_records_the_gate_and_the_mode_wait_and_replays_them():
    lines = []
    world = Harness(tick_order="manager", manager_inputs=True)
    core = world.manager
    core._write = lines.append
    world.step()
    core.set_dispatch_gate({"mode"})
    core.set_mode_wait("pode1", True)
    assert core.dispatch_gate == frozenset({"mode"})
    assert world.traffic._dispatch_open is False
    assert world.traffic._robots["pode1"].mode_wait is True
    core.set_dispatch_gate([])
    assert core.dispatch_gate == frozenset() and world.traffic._dispatch_open is True
    entries = [json.loads(line) for line in lines]
    inputs = [(e["in"], e["args"]) for e in entries if e.get("in", "").startswith("set_")]
    assert inputs == [("set_dispatch_gate", [["mode"]]), ("set_mode_wait", ["pode1", True]),
                      ("set_dispatch_gate", [[]])]
    replayed = Harness(tick_order="manager", manager_inputs=True)
    for name, args in inputs[:2]:
        getattr(replayed.manager, name)(*args)  # tools/replay.py와 같은 부르기
    assert replayed.traffic._dispatch_open is False
    assert replayed.traffic._robots["pode1"].mode_wait is True


def test_bad_gate_reasons_and_unknown_robots_are_refused():
    world = Harness(tick_order="manager", manager_inputs=True)
    core = world.manager
    world.step()
    core.set_dispatch_gate("mode")  # 문자열 하나는 이유 목록이 아니다
    core.set_dispatch_gate([""])
    core.set_mode_wait("pode9", True)
    world.step()
    assert core.dispatch_gate == frozenset() and world.traffic._dispatch_open is True
    rejected = [e.detail for e in world.events if e.code == "INPUT_REJECTED"]
    assert any("dispatch gate refused" in d for d in rejected)
    assert any("mode wait refused" in d for d in rejected)
