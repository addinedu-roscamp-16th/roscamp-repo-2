"""수동 출고 승인 대기 Pode 붙잡기 manual_hold (C-05): mode_wait와 같은 보류 꼴, 배차는 end에서 거둔다."""
from fleet_core.common.commands import MoveCmd, MoveOrderCmd
from test_manager import SITE, drive, make
from zone_harness import Harness

DOCK = SITE.stations["OUTBOUND"].dock


def _queued_for_outbound():
    """pode2가 출고 도크를 쓰는 동안 pode1이 O_Q 줄 자리까지 와서 도크 차례를 기다린다. (세계, pode1 배차 번호)."""
    world = Harness(starts={"pode1": "W", "pode2": "O", "pode3": "P-3"})
    world.report()
    world.call("OUTBOUND", "pode2")
    goal = world.call("OUTBOUND", "pode1")
    assert world.run_until(lambda: "BASE_END_WAIT" in world.codes("pode1"), 60.0)
    assert world.view("pode1")["node"] == "O_Q"
    return world, goal


def _orders_of(world, robot):
    return world.sent(MoveOrderCmd, robot)


def test_set_manual_hold_says_whether_it_changed():
    core, _ = make({"r1": "P-1"})
    assert core.traffic.set_manual_hold("r1", True) is True
    assert core.traffic.set_manual_hold("r1", True) is False
    assert core.traffic.set_manual_hold("r9", True) is False


def test_a_held_pode_on_the_queue_spot_does_not_go_to_the_freed_dock():
    world, goal = _queued_for_outbound()
    world.traffic.set_manual_hold("pode1", True)
    sent = len(_orders_of(world, "pode1")) + len(world.sent(MoveCmd, "pode1"))
    world.traffic.on_release("pode2")
    world.run(30.0)
    assert world.view("pode2")["node"] != "O", "the dock is free"
    assert world.view("pode1")["node"] == "O_Q"
    assert len(_orders_of(world, "pode1")) + len(world.sent(MoveCmd, "pode1")) == sent
    assert world.result_of(goal) is None


def test_end_manual_hold_cancels_the_call_and_sends_the_pode_to_a_wait_spot():
    world, goal = _queued_for_outbound()
    world.traffic.set_manual_hold("pode1", True)
    world.traffic.on_release("pode2")
    world.run(10.0)
    world.traffic.end_manual_hold("pode1")
    nodes = set()
    for _ in range(round(60.0 / 0.1)):
        world.step()
        nodes.add(world.view("pode1")["node"])
    assert [(r.goal_id, r.success, r.robot_id, r.reason) for r in world.results if r.goal_id == goal] \
        == [(goal, False, "pode1", "CANCELED")]
    assert "O" not in nodes
    assert world.view("pode1")["phase"] in ("PARKED", "TO_PARK") and world.view("pode1")["node"] != "O_Q"


def test_a_held_pode_is_not_picked_for_an_open_call():
    core, _ = make({"r1": "P-1"})
    core.traffic.on_dispatch(1000, "WORK")
    core.traffic.set_manual_hold("r1", True)
    core.tick()
    assert core.traffic.robot_view("r1")["called"] is False


def test_end_manual_hold_on_a_docked_pode_releases_it():
    core, _ = make({"r1": "P-1"})
    core.traffic.on_dispatch(900, "OUTBOUND", "r1")
    drive(core, "r1", lambda: core.traffic.robot_view("r1")["phase"] == "AT_STATION")
    assert core.traffic.robot_view("r1")["node"] == DOCK
    core.traffic.set_manual_hold("r1", True)
    core.tick()
    assert core.traffic.robot_view("r1")["phase"] == "AT_STATION"
    core.traffic.end_manual_hold("r1")
    core.tick()
    assert core.traffic.robot_view("r1")["phase"] == "TO_PARK"
