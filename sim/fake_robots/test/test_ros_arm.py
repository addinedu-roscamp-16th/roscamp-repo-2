"""실제 액션으로 FakeArm(arm_ship)과 시뮬 시계를 시험한다."""
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from conftest import CONTRACT, wait_until, write_scenario  # noqa: E402
from fleet_core.common.contract import load_contract, to_ros_qos  # noqa: E402
from fleet_interfaces.action import SwapBasket  # noqa: E402
from fleet_interfaces.msg import ArmState  # noqa: E402
from fleet_interfaces.srv import SetMode  # noqa: E402
from rclpy.action import ActionClient  # noqa: E402

C = load_contract(CONTRACT)


def start_arm(harness, tmp_path, mode="NORMAL", **scenario):
    """mode: 관제처럼 목표 전에 보낼 운영 모드(IR-72). None이면 보내지 않는다."""
    import rclpy.node
    from fake_robots.fake_arm_node import FakeArmNode
    scn = write_scenario(tmp_path, **scenario)
    harness.add(FakeArmNode(parameter_overrides=harness.params(arm_id="arm_ship",
                                                               scenario_file=scn)))
    probe = harness.add(rclpy.node.Node("arm_probe"))
    client = ActionClient(probe, SwapBasket, C.name("swap_basket", arm="arm_ship"))
    assert client.wait_for_server(10.0)
    if mode is not None:
        assert ship_mode(probe, mode, "start-mode").accepted
    return client


def ship_mode(node, mode, request_id=""):
    client = node.create_client(SetMode, C.name("robot_set_mode", robot="arm_ship"))
    assert client.wait_for_service(10.0)
    fut = client.call_async(SetMode.Request(request_id=request_id, mode=mode))
    assert wait_until(fut.done, 5.0)
    return fut.result()


def send(client, take_full=True, put_empty=True):
    fb = []
    fut = client.send_goal_async(
        SwapBasket.Goal(order_id="O-1", robot_id="pode1", station_id="OUTBOUND",
                        take_full=take_full, put_empty=put_empty),
        feedback_callback=fb.append)
    assert wait_until(fut.done, 5.0)
    handle = fut.result()
    assert handle.accepted
    return handle, fb


def result_of(handle):
    res = handle.get_result_async()
    assert wait_until(res.done, 20.0)
    return res.result().result


def swap(client, **kwargs):
    handle, fb = send(client, **kwargs)
    return result_of(handle), fb


def test_full_swap_does_both_steps(harness, tmp_path):
    client = start_arm(harness, tmp_path)
    result, fb = swap(client)
    assert result.success is True and result.took_full is True and result.put_empty_done is True
    assert result.reason == ""
    assert [f.feedback.phase for f in fb] == ["TAKE_FULL", "PUT_EMPTY"]


def test_only_put_empty_leaves_take_full_alone(harness, tmp_path):
    client = start_arm(harness, tmp_path)
    result, fb = swap(client, take_full=False, put_empty=True)
    assert result.success is True and result.took_full is False and result.put_empty_done is True
    assert [f.feedback.phase for f in fb] == ["PUT_EMPTY"]


def test_only_take_full_leaves_put_empty_alone(harness, tmp_path):
    client = start_arm(harness, tmp_path)
    result, _ = swap(client, take_full=True, put_empty=False)
    assert result.success is True and result.took_full is True and result.put_empty_done is False


def test_swap_partial_takes_the_full_basket_but_fails_the_empty_one(harness, tmp_path):
    client = start_arm(harness, tmp_path, faults=[
        {"at_s": 0, "type": "swap_partial", "count": 1}],
        expect={"orders_shipped_min": 1})
    result, _ = swap(client)
    assert result.success is False and result.took_full is True
    assert result.put_empty_done is False and result.reason
    # 재시도에는 열기 단계만 남고 고장은 이미 다 썼다.
    retry, _ = swap(client, take_full=False, put_empty=True)
    assert retry.success is True and retry.took_full is False and retry.put_empty_done is True


def test_swap_partial_with_count_left_also_fails_the_retry(harness, tmp_path):
    client = start_arm(harness, tmp_path, faults=[
        {"at_s": 0, "type": "swap_partial", "count": 2}],
        expect={"orders_shipped_min": 1})
    swap(client)
    retry, _ = swap(client, take_full=False, put_empty=True)
    assert retry.success is False and retry.took_full is False and retry.put_empty_done is False


def test_swap_partial_is_kept_for_a_goal_that_places_an_empty_basket(harness, tmp_path):
    client = start_arm(harness, tmp_path, faults=[
        {"at_s": 0, "type": "swap_partial", "count": 1}],
        expect={"orders_shipped_min": 1})
    take_only, _ = swap(client, take_full=True, put_empty=False)
    assert take_only.success is True
    put, _ = swap(client, take_full=False, put_empty=True)
    assert put.success is False


def test_fail_rate_fails_the_goal(harness, tmp_path):
    client = start_arm(harness, tmp_path, arm={
        "seconds_per_item": 0.2, "swap_seconds": 0.2, "fail_rate": 1.0})
    result, _ = swap(client)
    assert result.success is False and result.reason
    assert not (result.took_full and result.put_empty_done)


def test_cancel_reports_what_was_done(harness, tmp_path):
    client = start_arm(harness, tmp_path, arm={
        "seconds_per_item": 0.2, "swap_seconds": 4.0, "fail_rate": 0.0})
    handle, _ = send(client)
    cancel = handle.cancel_goal_async()
    assert wait_until(cancel.done, 5.0)
    result = result_of(handle)
    assert result.success is False and result.reason == "CANCELED"
    assert result.took_full is False and result.put_empty_done is False


def test_a_second_goal_is_rejected_while_busy(harness, tmp_path):
    client = start_arm(harness, tmp_path, arm={
        "seconds_per_item": 0.2, "swap_seconds": 1.0, "fail_rate": 0.0})
    first, _ = send(client)
    fut = client.send_goal_async(SwapBasket.Goal(take_full=True, put_empty=True))
    assert wait_until(fut.done, 5.0)
    assert not fut.result().accepted
    assert result_of(first).success is True


@pytest.mark.parametrize("arm", ["arm_left", "arm_right"])
def test_a_workspace_arm_is_refused(harness, tmp_path, arm):
    from fake_robots.fake_arm_node import FakeArmNode
    scn = write_scenario(tmp_path)
    with pytest.raises(ValueError):
        FakeArmNode(parameter_overrides=harness.params(arm_id=arm, scenario_file=scn))


def test_sim_clock_runs_at_speed_factor(harness):
    import rclpy.node
    from fake_robots.sim_clock_node import SimClockNode
    from rosgraph_msgs.msg import Clock
    harness.add(SimClockNode(parameter_overrides=harness.params(speed_factor=10.0)))
    probe = harness.add(rclpy.node.Node("clock_probe"))
    stamps = []
    probe.create_subscription(Clock, "/clock", lambda m: stamps.append(
        (time.monotonic(), m.clock.sec + m.clock.nanosec * 1e-9)), 10)
    assert wait_until(lambda: stamps, 5.0)
    assert wait_until(lambda: stamps[-1][0] - stamps[0][0] >= 1.0, 10.0)
    # 받은 시각은 실행기가 밀린 만큼 늦다. 앞뒤 삼분의 일에서 가장 덜 늦게 받은 것끼리 견준다
    third = max(len(stamps) // 3, 1)

    def least_late(part):
        return min(part, key=lambda ws: ws[0] - ws[1] / 10.0)
    (w0, s0), (w1, s1) = least_late(stamps[:third]), least_late(stamps[-third:])
    assert (s1 - s0) / (w1 - w0) == pytest.approx(10.0, rel=0.25)


def test_sim_clock_holds_zero_during_the_start_delay(harness):
    import rclpy.node
    from fake_robots.sim_clock_node import SimClockNode
    from rosgraph_msgs.msg import Clock
    harness.add(SimClockNode(parameter_overrides=harness.params(
        speed_factor=10.0, start_delay_s=1.5)))
    probe = harness.add(rclpy.node.Node("clock_probe"))
    stamps = []
    probe.create_subscription(Clock, "/clock", lambda m: stamps.append(
        (time.monotonic(), m.clock.sec + m.clock.nanosec * 1e-9)), 10)
    assert wait_until(lambda: stamps, 5.0)
    first_wall = stamps[0][0]
    assert stamps[0][1] == 0.0
    assert wait_until(lambda: stamps[-1][1] > 0.0, 5.0)
    assert next(w for w, s in stamps if s > 0.0) - first_wall > 0.5, "it held zero for a while"



def test_a_swap_before_set_mode_ends_with_mode_mismatch_without_moving(harness, tmp_path):
    """IR-72: 모드를 받기 전 교환 목표는 팔을 움직이지 않고 MODE_MISMATCH로 끝낸다."""
    from action_msgs.msg import GoalStatus
    client = start_arm(harness, tmp_path, mode=None)
    handle, fb = send(client)
    fut = handle.get_result_async()
    assert wait_until(fut.done, 20.0)
    assert fut.result().status == GoalStatus.STATUS_ABORTED
    result = fut.result().result
    assert (result.success, result.took_full, result.put_empty_done) == (False, False, False)
    assert result.reason == "MODE_MISMATCH" and fb == []
    assert ship_mode(client._node, "NORMAL", "m1").accepted
    result, _ = swap(client)
    assert result.success is True and result.took_full is True


def test_arm_ship_starts_unknown_and_takes_a_mode(harness, tmp_path):
    import rclpy.node
    start_arm(harness, tmp_path, mode=None)
    probe = harness.add(rclpy.node.Node("arm_mode_probe"))
    seen = []
    probe.create_subscription(ArmState, C.name("arm_state", arm="arm_ship"), seen.append,
                              to_ros_qos(C.qos("arm_state")))
    assert wait_until(lambda: seen, 5.0)
    assert seen[-1].mode == "UNKNOWN" and len(seen[-1].boot_id) == 36
    client = probe.create_client(SetMode, C.name("robot_set_mode", robot="arm_ship"))
    assert client.wait_for_service(10.0)
    fut = client.call_async(SetMode.Request(request_id="s1", mode="TEST"))
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    assert wait_until(lambda: seen[-1].mode == "TEST", 5.0)
    fut = client.call_async(SetMode.Request(request_id="s2", mode="FAST"))
    assert wait_until(fut.done, 5.0)
    assert not fut.result().accepted and fut.result().reason == "MODE_MISMATCH"
