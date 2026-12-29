"""강제 입력이 가짜 로봇 동작을 바꾼다: Pode nav_fail · ERROR, 양팔 ERROR · PAUSED · hide_kind, 출고 팔 swap_fail (RQ-F4)."""
import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from conftest import wait_until  # noqa: E402
from fleet_interfaces.action import Dock, MoveTo, Retreat  # noqa: E402
from fleet_interfaces.msg import ArmState, RobotState  # noqa: E402
from fleet_interfaces.srv import ForceInput, RobotCommand, SetPause  # noqa: E402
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

ARMS = ("arm_left", "arm_right")
SLOW = {"seconds_per_item": 2.0, "swap_seconds": 0.4, "fail_rate": 0.0}


def cell_in_test(harness, tmp_path, **scenario):
    cell = Cell(harness, tmp_path, **scenario)
    for arm in ARMS:
        assert set_mode(cell.probe, arm, "TEST").accepted
    return cell


def set_pause(node, arm, paused, request_id):
    client = node.create_client(SetPause, C.name("arm_set_pause", arm=arm))
    assert client.wait_for_service(5.0)
    fut = client.call_async(SetPause.Request(request_id=request_id, paused=paused))
    assert wait_until(fut.done, 5.0)
    return fut.result()


def test_the_pair_takes_a_forced_key_only_when_both_arms_are_in_test(harness, tmp_path):
    cell = Cell(harness, tmp_path, mode=None)  # 다른 팔은 켜질 때의 UNKNOWN
    seen = arm_states(cell)
    assert set_mode(cell.probe, "arm_left", "TEST").accepted
    assert force(cell.probe, "arm_left", "STATE", "ERROR", "x", "e1").reason == "NOT_TEST_MODE"
    assert set_mode(cell.probe, "arm_right", "TEST").accepted
    assert force(cell.probe, "arm_right", "STATE", "PAUSED", "x").reason == "NOT_FOUND"
    assert force(cell.probe, "arm_right", "STATE", "ERROR", "x", "e2").accepted
    assert wait_until(lambda: now(seen, "arm_right").state == "ERROR"
                      and list(now(seen, "arm_right").forced) == ["ERROR"], 5.0)


@pytest.mark.parametrize("arm, other", [("arm_left", "arm_right"), ("arm_right", "arm_left")])
def test_each_key_is_taken_by_one_arm_and_leaves_the_other_alone(harness, tmp_path, arm, other):
    cell = cell_in_test(harness, tmp_path)
    seen = arm_states(cell)
    for kind, key, value, state in (("CONDITION", "hide_kind", "mentos", "IDLE"),
                                    ("STATE", "PAUSED", "", "PAUSED"),
                                    ("STATE", "ERROR", "test", "ERROR")):
        assert force(cell.probe, arm, kind, key, value).accepted, key
        assert wait_until(lambda k=key, s=state: list(now(seen, arm).forced) == [k]
                          and now(seen, arm).state == s, 5.0), key
        assert force(cell.probe, arm, "CLEAR", key, "", f"clear-{key}").accepted
        assert wait_until(lambda: list(now(seen, arm).forced) == [], 5.0), key
    assert {(m.state, tuple(m.forced)) for m in seen[other]} == {("IDLE", ())}


def test_clearing_one_arm_keeps_the_key_of_the_other(harness, tmp_path):
    cell = cell_in_test(harness, tmp_path)
    seen = arm_states(cell)
    for arm in ARMS:
        assert force(cell.probe, arm, "CONDITION", "hide_kind", "mentos").accepted
    assert force(cell.probe, "arm_left", "CLEAR").accepted
    assert wait_until(lambda: list(now(seen, "arm_left").forced) == []
                      and list(now(seen, "arm_right").forced) == ["hide_kind"], 5.0)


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
    assert wait_until(lambda: now(seen, "arm_left").state == "ERROR", 5.0)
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
    assert fault_resolved(cell.probe, "arm_left", "r-left").accepted
    assert wait_until(lambda: seen["arm_left"][-1].state == "IDLE", 5.0)
    assert not seen["arm_left"][-1].holding
    assert all(m.state != "ERROR" and not m.forced for m in seen["arm_right"])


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
    assert force(cell.probe, "arm_right", "STATE", "ERROR", "test").accepted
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


def test_a_forced_error_holds_on_its_arm_and_the_other_ends_like_a_cancel(harness, tmp_path):
    cell = cell_in_test(harness, tmp_path, arm=SLOW)
    seen = arm_states(cell)
    handle, _ = cell.send(A=1, C=1)  # 두 팔이 함께 집고, 한 팔이 놓는 동안 다른 팔은 기다린다
    assert handle.accepted
    assert wait_until(lambda: "PLACING" in [now(seen, a).state for a in ARMS], 10.0)
    placing = next(a for a in ARMS if now(seen, a).state == "PLACING")
    waiting = next(a for a in ARMS if a != placing)
    kind = {"arm_left": "A", "arm_right": "C"}
    assert force(cell.probe, waiting, "STATE", "ERROR", "test").accepted
    result = fill_result(handle)
    assert (result.success, result.reason) == (False, "CANCELED")
    assert counts(result.placed) == {kind[placing]: 1}, "the other arm puts down what it holds"
    assert counts(result.uncertain) == {kind[waiting]: 1}
    assert wait_until(lambda: now(seen, waiting).holding and now(seen, waiting).state == "ERROR", 5.0)
    assert wait_until(lambda: now(seen, placing).state == "IDLE"
                      and not now(seen, placing).holding, 5.0)


def test_a_forced_pause_keeps_the_goal_and_resume_finishes_it(harness, tmp_path):
    cell = cell_in_test(harness, tmp_path, arm=SLOW)
    seen = arm_states(cell)
    handle, _ = cell.send(A=2)
    assert handle.accepted
    assert wait_until(lambda: now(seen, "arm_left").state == "PICKING", 5.0)
    assert force(cell.probe, "arm_left", "STATE", "PAUSED").accepted
    assert wait_until(lambda: now(seen, "arm_left").state == "PAUSED", 5.0)
    left = now(seen, "arm_left")
    assert list(left.forced) == ["PAUSED"] and left.detail.startswith("FORCED")
    res = handle.get_result_async()
    assert not wait_until(res.done, 4.5), "the goal waits for resume"
    # 강제 값이 남아 있으면 [복구]는 거절, 지워도 PAUSED는 남는다
    assert set_pause(cell.probe, "arm_left", False, "p1").reason == "NOT_READY"
    assert force(cell.probe, "arm_left", "CLEAR", "PAUSED").accepted
    assert not wait_until(lambda: now(seen, "arm_left").state != "PAUSED", 1.0)
    # 관제는 [복구]를 두 팔에 같은 번호로 보낸다
    for arm in ARMS:
        assert set_pause(cell.probe, arm, False, "p2").accepted, arm
    result = fill_result(handle)
    assert result.success is True and counts(result.placed) == {"A": 2}
    assert result.uncertain == []
    assert all(m.state != "PAUSED" for m in seen["arm_right"])


def test_an_item_held_at_the_pause_ends_up_uncertain_after_resume(harness, tmp_path):
    cell = cell_in_test(harness, tmp_path, arm=SLOW)
    seen = arm_states(cell)
    handle, _ = cell.send(A=2)
    assert handle.accepted
    assert wait_until(lambda: now(seen, "arm_left").state == "PLACING", 5.0)
    assert force(cell.probe, "arm_left", "STATE", "PAUSED").accepted
    assert wait_until(lambda: now(seen, "arm_left").state == "PAUSED"
                      and now(seen, "arm_left").holding, 5.0)
    assert force(cell.probe, "arm_left", "CLEAR", "PAUSED").accepted
    for arm in ARMS:
        assert set_pause(cell.probe, arm, False, "p1").accepted
    result = fill_result(handle)
    assert (result.success, result.reason) == (False, "")
    assert counts(result.placed) == {"A": 1} and counts(result.uncertain) == {"A": 1}
    assert wait_until(lambda: now(seen, "arm_left").state == "IDLE"
                      and not now(seen, "arm_left").holding, 5.0)


@pytest.mark.parametrize("key, reason", [("PAUSED", ""), ("ERROR", "CANCELED")])
def test_a_stop_at_the_last_moment_of_placing_is_not_counted_as_placed(harness, tmp_path,
                                                                       key, reason):
    cell = cell_in_test(harness, tmp_path)
    node = cell.node
    sleep_until, pressed = node._sc.sleep_until, []

    def press_at_the_end(deadline, alive):
        done = sleep_until(deadline, alive)
        if done and not pressed and node._state["arm_left"] == "PLACING":
            pressed.append(key)  # 마지막 상태 확인과 다 놓음 사이에 들어온 강제 입력
            node._on_force("arm_left", "STATE", key, "")
        return done

    node._sc.sleep_until = press_at_the_end
    handle, _ = cell.send(A=1)
    assert handle.accepted
    if key == "PAUSED":
        assert wait_until(lambda: node._holding["arm_left"], 5.0)
        assert set_pause(cell.probe, "arm_left", False, "p1").accepted
    result = fill_result(handle)
    assert (result.success, result.reason) == (False, reason)
    assert result.placed == [] and counts(result.uncertain) == {"A": 1}


def test_the_hidden_kind_is_read_once_per_goal(harness, tmp_path):
    cell = cell_in_test(harness, tmp_path, stock={"arm_left": {"mentos": 2, "A": 2},
                                                  "arm_right": {"C": 3}})
    views = iter([{}, {"arm_left": "mentos"}])  # 첫 조회 바로 뒤에 강제 입력이 들어왔다
    cell.node._hidden = lambda: next(views)
    result, _ = cell.fill(A=1, mentos=1)
    assert result.success is True and counts(result.placed) == {"A": 1, "mentos": 1}


def test_canceling_a_paused_fill_ends_the_goal_and_the_arm_stays_paused(harness, tmp_path):
    cell = cell_in_test(harness, tmp_path, arm=SLOW)
    seen = arm_states(cell)
    handle, _ = cell.send(A=2)
    assert handle.accepted
    assert wait_until(lambda: now(seen, "arm_left").state == "PICKING", 5.0)
    assert force(cell.probe, "arm_left", "STATE", "PAUSED").accepted
    assert wait_until(lambda: now(seen, "arm_left").state == "PAUSED", 5.0)
    handle.cancel_goal_async()
    result = fill_result(handle)
    assert (result.success, result.reason) == (False, "CANCELED") and result.placed == []
    assert not wait_until(lambda: now(seen, "arm_left").state != "PAUSED", 1.0)


def test_a_paused_cell_does_not_start_a_new_fill_and_resume_needs_a_pause(harness, tmp_path):
    cell = cell_in_test(harness, tmp_path)
    seen = arm_states(cell)
    res = set_pause(cell.probe, "arm_left", False, "p0")
    assert (res.accepted, res.reason, res.request_id) == (False, "NOT_STOPPED", "p0")
    assert force(cell.probe, "arm_right", "STATE", "PAUSED").accepted
    assert wait_until(lambda: now(seen, "arm_right").state == "PAUSED", 5.0)
    result, _ = cell.fill(A=1)
    assert (result.success, result.reason) == (False, "NOT_READY")
    assert counts(result.missing) == {"A": 1}
    assert force(cell.probe, "arm_right", "CLEAR", "PAUSED").accepted
    for arm in ARMS:
        assert set_pause(cell.probe, arm, False, "p1").accepted
    assert wait_until(lambda: now(seen, "arm_right").state == "IDLE", 5.0)
    assert cell.fill(A=1)[0].success is True


def test_a_hidden_kind_stops_the_fill_before_any_pick(harness, tmp_path):
    cell = cell_in_test(harness, tmp_path, stock={"arm_left": {"mentos": 2, "A": 2},
                                                    "arm_right": {"C": 3}})
    assert force(cell.probe, "arm_left", "CONDITION", "hide_kind", "mentos").accepted
    result, fb = cell.fill(A=1, mentos=2)
    assert (result.success, result.reason) == (False, "RECOGNITION_ERROR")
    assert result.placed == [] and fb == [] and counts(result.missing) == {"mentos": 2}
    assert cell.shelf("arm_left") == {"mentos": 2, "A": 2}
    assert cell.fill(A=1)[0].success is True, "an order without the kind is not touched"
    assert force(cell.probe, "arm_left", "CLEAR", "hide_kind").accepted
    result, _ = cell.fill(mentos=2)
    assert result.success is True and counts(result.placed) == {"mentos": 2}


def test_a_kind_hidden_from_one_arm_is_still_picked_by_the_other(harness, tmp_path):
    cell = cell_in_test(harness, tmp_path, stock={"arm_left": {"mentos": 3},
                                                    "arm_right": {"mentos": 1}})
    assert force(cell.probe, "arm_left", "CONDITION", "hide_kind", "mentos").accepted
    result, fb = cell.fill(mentos=1)
    assert result.success is True and {f.feedback.arm_id for f in fb} == {"arm_right"}
    result, _ = cell.fill(mentos=1)
    assert result.reason == "RECOGNITION_ERROR" and cell.shelf("arm_left") == {"mentos": 3}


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
