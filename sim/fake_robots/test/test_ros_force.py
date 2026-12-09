"""강제 입력이 가짜 로봇 동작을 바꾼다: Pode nav_fail · ERROR, 양팔 ERROR, 출고 팔 swap_fail (RQ-F4)."""
import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from conftest import wait_until  # noqa: E402
from fleet_interfaces.action import Dock, MoveTo, Retreat  # noqa: E402
from fleet_interfaces.msg import ArmState, RobotState  # noqa: E402
from fleet_interfaces.srv import ForceInput, RobotCommand  # noqa: E402
from fleet_core.common.contract import to_ros_qos  # noqa: E402
from rclpy.action import ActionClient  # noqa: E402
from test_ros_arm import start_arm, swap  # noqa: E402
from test_ros_pode import CONTRACT_OBJ as C  # noqa: E402
from test_ros_pode import SITE, _set_mode, result_of, start  # noqa: E402
from test_ros_workcell import Cell, arm_states, counts, set_mode  # noqa: E402
from test_ros_workcell import result_of as fill_result  # noqa: E402


def force(node, robot, kind, key="", value="", request_id=None):
    client = node.create_client(ForceInput, C.name("robot_force", robot=robot))
    assert client.wait_for_service(10.0)
    fut = client.call_async(ForceInput.Request(
        request_id=request_id or f"{robot}-{kind}-{key}-{value}", robot_id=robot, kind=kind,
        key=key, value=value))
    assert wait_until(fut.done, 5.0)
    return fut.result()


def last(p):
    return p.states[-1][1]


def now(seen, arm):
    """그 팔의 마지막 상태. 아직 없으면 빈 상태."""
    return seen[arm][-1] if seen.get(arm) else ArmState()


# ---- Pode ----

def test_nav_fail_aborts_the_next_moves_in_place_then_lets_one_through(harness, tmp_path):
    p = start(harness, tmp_path)
    assert _set_mode(p, "TEST", "m1").accepted
    assert force(p.node, "pode1", "CONDITION", "nav_fail", "2").accepted
    assert wait_until(lambda: p.states and list(last(p).forced) == ["nav_fail"], 5.0)
    here = (last(p).pose.x, last(p).pose.y)
    for _ in range(2):
        res = result_of(p.goal("O_Q"), 5.0).result
        assert (res.success, res.reason) == (False, MoveTo.Result.REASON_NAV_ABORTED)
    assert wait_until(lambda: list(last(p).forced) == [], 5.0), "used up, the key clears"
    assert (last(p).pose.x, last(p).pose.y) == pytest.approx(here, abs=1e-3), "it never moved"
    assert result_of(p.goal("O_Q"), 30.0).result.success is True


def test_nav_fail_does_not_count_a_retreat_or_a_dock(harness, tmp_path):
    p = start(harness, tmp_path)
    assert _set_mode(p, "TEST", "m1").accepted
    assert force(p.node, "pode1", "CONDITION", "nav_fail", "1").accepted
    retreat = ActionClient(p.node, Retreat, C.name("retreat", pode="pode1"))
    assert retreat.wait_for_server(5.0)
    fut = retreat.send_goal_async(Retreat.Goal(distance_m=0.05, speed_mps=0.1))
    assert wait_until(fut.done, 5.0)
    assert result_of(fut.result(), 10.0).result.success is True
    fut = p.dock.send_goal_async(Dock.Goal(dock_id="WORK"))
    assert wait_until(fut.done, 5.0)
    assert result_of(fut.result(), 10.0).result.success is True
    assert list(last(p).forced) == ["nav_fail"]
    res = result_of(p.goal("O_Q"), 5.0).result
    assert res.reason == MoveTo.Result.REASON_NAV_ABORTED


def test_a_forced_error_stops_the_wheels_and_clearing_lets_it_go_on(harness, tmp_path):
    p = start(harness, tmp_path)
    assert _set_mode(p, "TEST", "m1").accepted
    assert wait_until(lambda: p.states, 5.0)
    handle = p.goal("O_Q")
    assert wait_until(lambda: last(p).state == RobotState.STATE_MOVING, 5.0)
    assert force(p.node, "pode1", "STATE", "ERROR", "bumper").accepted
    assert wait_until(lambda: last(p).state == RobotState.STATE_ERROR, 5.0)
    assert last(p).detail == "FORCED bumper" and list(last(p).forced) == ["ERROR"]
    stopped = (last(p).pose.x, last(p).pose.y)
    assert not wait_until(lambda: (last(p).pose.x, last(p).pose.y) != stopped, 1.0)
    assert not handle.get_result_async().done(), "the fleet cancels the goal, not the robot"
    assert force(p.node, "pode1", "CLEAR", "ERROR").accepted
    assert wait_until(lambda: last(p).state == RobotState.STATE_MOVING, 5.0)
    assert last(p).detail == ""
    assert result_of(handle, 30.0).result.success is True
    x, y = SITE.node_pose("O_Q")
    assert (last(p).pose.x, last(p).pose.y) == pytest.approx((x, y), abs=1e-3)


def test_an_unknown_key_is_not_found_and_normal_clears_everything(harness, tmp_path):
    p = start(harness, tmp_path)
    assert _set_mode(p, "TEST", "m1").accepted
    assert force(p.node, "pode1", "STATE", "ERROR", "x").accepted
    res = force(p.node, "pode1", "CONDITION", "battery_lowish", "1")
    assert (res.accepted, res.reason) == (False, "NOT_FOUND")
    assert wait_until(lambda: p.states and list(last(p).forced) == ["ERROR"], 5.0)
    assert _set_mode(p, "NORMAL", "m2").accepted
    assert wait_until(lambda: list(last(p).forced) == [], 5.0)
    assert wait_until(lambda: last(p).state == RobotState.STATE_IDLE, 5.0)


# ---- 양팔 ----

def test_the_pair_takes_a_forced_key_only_when_both_arms_are_in_test(harness, tmp_path):
    cell = Cell(harness, tmp_path, mode=None)  # 다른 팔은 켜질 때의 UNKNOWN
    seen = arm_states(cell)
    assert set_mode(cell.probe, "arm_left", "TEST").accepted
    assert force(cell.probe, "arm_left", "STATE", "ERROR", "x", "e1").reason == "NOT_TEST_MODE"
    assert set_mode(cell.probe, "arm_right", "TEST").accepted
    assert force(cell.probe, "arm_right", "STATE", "PAUSED", "x").reason == "NOT_FOUND"
    assert force(cell.probe, "arm_right", "STATE", "ERROR", "x", "e2").accepted
    for arm in ("arm_left", "arm_right"):
        assert wait_until(lambda a=arm: now(seen, a).state == "ERROR"
                          and list(now(seen, a).forced) == ["ERROR"], 5.0)


def test_a_forced_arm_error_cancels_the_fill_holding_and_stays_until_resolved(harness, tmp_path):
    cell = Cell(harness, tmp_path, arm={"seconds_per_item": 2.0, "swap_seconds": 0.4,
                                        "fail_rate": 0.0})
    seen = arm_states(cell)
    for arm in ("arm_left", "arm_right"):
        assert set_mode(cell.probe, arm, "TEST").accepted
    handle, fb = cell.send(A=3)
    assert handle.accepted
    assert wait_until(lambda: fb, 10.0), "one item placed"
    after = len(seen["arm_left"])
    picked = lambda: [m.state for m in seen["arm_left"][after:]]  # noqa: E731
    assert wait_until(lambda: "PICKING" in picked(), 5.0)
    assert wait_until(lambda: picked()[-1] == "PLACING", 5.0), "the second item is in the hand"
    assert force(cell.probe, "arm_left", "STATE", "ERROR", "test").accepted
    res = handle.get_result_async()
    assert wait_until(lambda: now(seen, "arm_right").state == "ERROR", 5.0)
    assert not res.done(), "the fleet sees ERROR before the result"
    result = fill_result(handle)
    assert (result.success, result.reason) == (False, "CANCELED")
    assert counts(result.placed) == {"A": 1} and counts(result.uncertain) == {"A": 1}
    left = seen["arm_left"][-1]
    assert left.state == "ERROR" and left.holding and left.gripper == ArmState.GRIPPER_CLOSED
    # 지워도 ERROR는 남고, 장애 처리 완료로 풀린다
    assert force(cell.probe, "arm_left", "CLEAR", "ERROR").accepted
    assert wait_until(lambda: list(seen["arm_left"][-1].forced) == [], 5.0)
    assert not wait_until(lambda: seen["arm_left"][-1].state != "ERROR", 1.0)
    for arm in ("arm_left", "arm_right"):
        client = cell.probe.create_client(RobotCommand, C.name("arm_fault_resolved", arm=arm))
        assert client.wait_for_service(5.0)
        fut = client.call_async(RobotCommand.Request(request_id=f"r-{arm}", robot_id=arm))
        assert wait_until(fut.done, 5.0) and fut.result().accepted
        assert wait_until(lambda a=arm: seen[a][-1].state == "IDLE", 5.0)
    assert not seen["arm_left"][-1].holding


def fault_resolved(node, arm, request_id):
    client = node.create_client(RobotCommand, C.name("arm_fault_resolved", arm=arm))
    assert client.wait_for_service(5.0)
    fut = client.call_async(RobotCommand.Request(request_id=request_id, robot_id=arm))
    assert wait_until(fut.done, 5.0)
    return fut.result()


def test_fault_resolved_is_refused_while_the_forced_error_key_is_still_set(harness, tmp_path):
    """F-25 ①: 실물 Phody처럼 강제 ERROR 키가 남아 있으면 NOT_READY로 거절하고 팔은 그대로."""
    cell = Cell(harness, tmp_path)
    seen = arm_states(cell)
    for arm in ("arm_left", "arm_right"):
        assert set_mode(cell.probe, arm, "TEST").accepted
    assert force(cell.probe, "arm_left", "STATE", "ERROR", "test").accepted
    for arm in ("arm_left", "arm_right"):
        assert wait_until(lambda a=arm: now(seen, a).state == "ERROR", 5.0)
    res = fault_resolved(cell.probe, "arm_left", "r1")
    assert (res.accepted, res.reason, res.detail, res.request_id) == (
        False, "NOT_READY", "forced ERROR; clear first", "r1")
    assert not wait_until(lambda: now(seen, "arm_left").state != "ERROR", 1.0)
    assert list(now(seen, "arm_left").forced) == ["ERROR"]
    assert force(cell.probe, "arm_left", "CLEAR", "ERROR").accepted
    assert wait_until(lambda: list(now(seen, "arm_left").forced) == [], 5.0)
    assert fault_resolved(cell.probe, "arm_left", "r2").accepted
    assert wait_until(lambda: now(seen, "arm_left").state == "IDLE", 5.0)
    assert now(seen, "arm_right").state == "ERROR", "the other arm waits for its own resolve"


def test_an_arm_waiting_for_the_basket_space_also_stops_holding(harness, tmp_path):
    cell = Cell(harness, tmp_path, arm={"seconds_per_item": 2.0, "swap_seconds": 0.4,
                                        "fail_rate": 0.0})
    seen = arm_states(cell)
    for arm in ("arm_left", "arm_right"):
        assert set_mode(cell.probe, arm, "TEST").accepted
    handle, _ = cell.send(A=1, C=1)  # 두 팔이 함께 집고, 한 팔이 놓는 동안 다른 팔은 기다린다
    assert handle.accepted
    assert wait_until(lambda: "PLACING" in (now(seen, "arm_left").state,
                                            now(seen, "arm_right").state), 10.0)
    assert force(cell.probe, "arm_left", "STATE", "ERROR", "test").accepted
    result = fill_result(handle)
    assert (result.success, result.reason) == (False, "CANCELED")
    assert result.placed == [] and counts(result.uncertain) == {"A": 1, "C": 1}
    assert wait_until(lambda: now(seen, "arm_left").holding and now(seen, "arm_right").holding,
                      5.0)


# ---- 출고 팔 ----

def ship_states(harness):
    import rclpy.node
    probe = harness.add(rclpy.node.Node("ship_probe"))
    seen = []
    probe.create_subscription(ArmState, C.name("arm_state", arm="arm_ship"), seen.append,
                              to_ros_qos(C.qos("arm_state")))
    return probe, seen


def test_swap_fail_take_full_fails_every_time_without_moving(harness, tmp_path):
    client = start_arm(harness, tmp_path)
    probe, seen = ship_states(harness)
    assert set_mode(probe, "arm_ship", "TEST").accepted
    assert force(probe, "arm_ship", "CONDITION", "swap_fail", "BOTH").reason == "NOT_FOUND"
    assert force(probe, "arm_ship", "CONDITION", "swap_fail", "TAKE_FULL").accepted
    for _ in range(2):
        result, fb = swap(client)
        assert (result.success, result.took_full, result.put_empty_done, result.reason) == (
            False, False, False, "PICK_FAILED")
        assert fb == [], "the arm did not move"
    assert wait_until(lambda: seen and list(seen[-1].forced) == ["swap_fail"], 5.0)
    assert seen[-1].state == "IDLE", "a forced failure is not an arm error"
    assert force(probe, "arm_ship", "CLEAR", "swap_fail").accepted
    assert swap(client)[0].success is True


def test_swap_fail_put_empty_takes_the_full_basket_and_fails_each_retry(harness, tmp_path):
    client = start_arm(harness, tmp_path)
    probe, _ = ship_states(harness)
    assert set_mode(probe, "arm_ship", "TEST").accepted
    assert force(probe, "arm_ship", "CONDITION", "swap_fail", "PUT_EMPTY").accepted
    result, _ = swap(client)
    assert (result.success, result.took_full, result.put_empty_done, result.reason) == (
        False, True, False, "RECOGNITION_ERROR")
    retry, _ = swap(client, take_full=False)
    assert (retry.success, retry.put_empty_done, retry.reason) == (
        False, False, "RECOGNITION_ERROR")
    assert set_mode(probe, "arm_ship", "NORMAL").accepted  # NORMAL이면 강제 값이 지워진다
    assert swap(client, take_full=False)[0].success is True
