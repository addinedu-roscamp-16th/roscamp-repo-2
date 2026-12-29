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


# ---- Codex 검토: 진행 중 order 연장, 팔 목표 보류 ----
def test_a_moving_order_is_not_extended_while_its_robot_waits_for_its_mode():
    from dataclasses import replace

    from fleet_core.common.commands import MoveOrderCmd
    from fleet_core.common.params import load_params

    world = Harness(starts={"pode1": "W", "pode2": "O", "pode3": "P-3"},
                    params=replace(load_params(), use_order_model=True))
    world.report()
    world.call("OUTBOUND", "pode2")
    call = world.call("OUTBOUND", "pode1")
    assert world.run_until(lambda: "BASE_END_WAIT" in world.codes("pode1"), 60.0)
    sent = len(world.sent(MoveOrderCmd, "pode1"))
    world.traffic.set_mode_wait("pode1", True)
    world.traffic.on_release("pode2")  # 출고 도크가 비었지만 모드가 맞기 전에는 늘리지 않는다
    world.run(30.0)
    assert len(world.sent(MoveOrderCmd, "pode1")) == sent
    assert "ORDER_UPDATED" not in world.codes("pode1") and troubles(world) == []
    world.traffic.set_mode_wait("pode1", False)
    assert world.run_until(lambda: world.result_of(call) is not None, 120.0)
    assert world.result_of(call).success


def test_the_arm_jobs_hold_a_swap_goal_too():
    from fleet_core.arm.jobs import ArmJobs
    from fleet_core.common.commands import ArmSwapCmd
    from fleet_core.common.params import load_params
    from stations import STATIONS

    jobs = ArmJobs(STATIONS, load_params(), ["r1"], lambda: 0.0)
    jobs.on_command(ArmSwapCmd("r1", "OUTBOUND", "O-001", take_full=True, put_empty=True))
    [swap] = jobs.take_output()
    assert jobs.holds(swap.goal_id)


def test_a_held_arm_goal_does_not_time_out_and_its_clock_starts_when_it_is_sent():
    from fleet_core.arm.jobs import ArmJobs
    from fleet_core.common.commands import ArmSwapCmd, EventOut
    from fleet_core.common.params import load_params
    from stations import STATIONS

    from dataclasses import replace

    # 시계 규칙만 본다: 팔마다 제한(기본 arm_ship 120 s)은 빼고 swap_timeout_s 하나로
    params, now = replace(load_params(), swap_timeout_by_arm={}), [0.0]
    jobs = ArmJobs(STATIONS, params, ["r1"], lambda: now[0])
    jobs.on_command(ArmSwapCmd("r1", "OUTBOUND", "O-001", take_full=True, put_empty=True))
    [swap] = jobs.take_output()
    jobs.hold_goal(swap.goal_id, True)
    now[0] = params.swap_timeout_s * 3
    jobs.check_timeouts(now[0])

    def timeouts():
        return [o for o in jobs.take_output() if isinstance(o, EventOut)
                and o.code == "ROBOT_TIMEOUT"]

    assert timeouts() == [], "a goal that waits for the arm mode was never sent"
    jobs.hold_goal(swap.goal_id, False)
    assert jobs.sent_at("r1") == now[0]
    jobs.check_timeouts(now[0] + params.swap_timeout_s - 1.0)
    assert timeouts() == []
    jobs.check_timeouts(now[0] + params.swap_timeout_s + 1.0)
    assert len(timeouts()) == 1


def test_the_manager_records_an_arm_goal_held_and_released():
    lines = []
    world = Harness(tick_order="manager", manager_inputs=True)
    core = world.manager
    core._write = lines.append
    core.on_arm_goal_held(5, True)
    core.on_arm_goal_held(5, False)
    inputs = [(e["in"], e["args"]) for e in map(json.loads, lines)
              if e.get("in") == "on_arm_goal_held"]
    assert inputs == [("on_arm_goal_held", [5, True]), ("on_arm_goal_held", [5, False])]


def test_paused_time_while_a_fill_was_held_is_not_taken_off_after_it_is_sent():
    """Codex 검토 2회차: 들고 있던 동안의 PAUSED 시간은 보낸 뒤 기한에서 빼지 않는다."""
    from fleet_core.arm.jobs import ArmJobs
    from fleet_core.common.commands import ArmFillCmd, EventOut
    from fleet_core.common.params import load_params
    from stations import STATIONS

    params, now = load_params(), [0.0]
    jobs = ArmJobs(STATIONS, params, ["r1"], lambda: now[0])
    jobs.on_command(ArmFillCmd("r1", "WORK", "O-001", {"A": 1}))
    [fill] = jobs.take_output()
    jobs.hold_goal(fill.goal_id, True)
    jobs.on_arm_state("arm_left", "PAUSED", "", True)
    now[0] = 100.0
    jobs.on_arm_state("arm_left", "IDLE", "", True)  # 들고 있는 동안 100초 PAUSED였다
    now[0] = 200.0
    jobs.hold_goal(fill.goal_id, False)
    jobs.take_output()
    jobs.check_timeouts(200.0 + params.fill_timeout_s + 1.0)
    timeouts = [o for o in jobs.take_output() if isinstance(o, EventOut)
                and o.code == "ROBOT_TIMEOUT"]
    assert len(timeouts) == 1


def test_the_manager_passes_the_gate_to_the_order_core():
    lines = []
    world = Harness(tick_order="manager", manager_inputs=True)
    core = world.manager
    core._write = lines.append
    world.step()
    core.set_dispatch_gate({"recovery"})
    assert core.orchestrator._gate == frozenset({"recovery"})
    assert core.force_ship("X") == (False, "NOT_READY")
    inputs = [(e["in"], e["args"]) for e in map(json.loads, lines)
              if e.get("in", "") == "set_dispatch_gate"]
    assert inputs == [("set_dispatch_gate", [["recovery"]])]
    core.set_dispatch_gate([])
    assert core.orchestrator._gate == frozenset()
