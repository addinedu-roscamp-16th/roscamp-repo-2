"""가짜 출고 팔의 StandBox · stand_state(contract 1.11, 설계 6판 9장)를 실제 액션으로 시험한다."""
import uuid

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from conftest import CONTRACT, wait_until, write_scenario  # noqa: E402
from fleet_core.common.contract import load_contract, to_ros_qos  # noqa: E402
from fleet_interfaces.action import StandBox, SwapBasket  # noqa: E402
from fleet_interfaces.msg import ArmState  # noqa: E402
from rclpy.action import ActionClient  # noqa: E402
from test_ros_arm import send, ship_mode  # noqa: E402

C = load_contract(CONTRACT)
PHASES = ["DETECTING", "STANDING", "VERIFYING", "PICKING", "LOADING", "RETURNING"]
FAST = {"seconds_per_item": 0.2, "swap_seconds": 0.4, "fail_rate": 0.0, "stand_seconds": 0.6}


class Arm:
    def __init__(self, harness, tmp_path, mode="NORMAL", enabled=True, **arm):
        import rclpy.node
        from fake_robots.fake_arm_node import FakeArmNode
        scn = write_scenario(tmp_path, arm={**FAST, **arm})
        harness.add(FakeArmNode(parameter_overrides=harness.params(
            arm_id="arm_ship", scenario_file=scn, stand_box_enabled=enabled)))
        self.probe = harness.add(rclpy.node.Node("stand_probe"))
        self.stand_client = ActionClient(self.probe, StandBox, C.name("stand_box", arm="arm_ship"))
        self.swap_client = ActionClient(self.probe, SwapBasket, C.name("swap_basket", arm="arm_ship"))
        self.states = []
        self.probe.create_subscription(ArmState, C.name("stand_state", arm="arm_ship"), self.states.append,
                                       to_ros_qos(C.qos("stand_state")))
        assert self.swap_client.wait_for_server(10.0)
        if enabled:
            assert self.stand_client.wait_for_server(10.0)
        if mode is not None:
            assert ship_mode(self.probe, mode, "start-mode").accepted

    def send(self, request_id=None, kind="box_blue"):
        feedback = []
        fut = self.stand_client.send_goal_async(
            StandBox.Goal(request_id=request_id or str(uuid.uuid4()), order_id="T-RL-1", kind=kind),
            feedback_callback=lambda m: feedback.append(m.feedback.phase))
        assert wait_until(fut.done, 5.0)
        assert fut.result().accepted, "goals are always accepted; refusals come as results"
        return fut.result(), feedback

    @staticmethod
    def result(handle):
        fut = handle.get_result_async()
        assert wait_until(fut.done, 20.0)
        r = fut.result().result
        return r.success, r.reason, r.box_at, r.home_pending

    def stand(self, **kwargs):
        handle, feedback = self.send(**kwargs)
        return self.result(handle), feedback

    def state(self, state, detail=""):
        assert wait_until(lambda: self.states and (self.states[-1].state, self.states[-1].detail) == (state, detail),
                          10.0), (self.states[-1:] or None)
        return self.states[-1]


def test_a_stand_goes_through_six_phases_and_loads(harness, tmp_path):
    arm = Arm(harness, tmp_path)
    assert arm.state("IDLE").arm_id == "arm_ship"
    result, feedback = arm.stand()
    assert result == (True, "", "BASKET", False)
    assert feedback == PHASES


@pytest.mark.parametrize("outcome, expected, phases", [
    ("RECOGNITION_ERROR", (False, "RECOGNITION_ERROR", "PLATE", False), 1),
    ("STAND_FAILED", (False, "STAND_FAILED", "PLATE", True), 3),
    ("PICK_FAILED", (False, "PICK_FAILED", "PLATE", True), 4),
    ("LOAD_MISS", (False, "PICK_FAILED", "UNKNOWN", True), 5),
    ("HELD_IN_GRIPPER", (False, "ARM_FAULT", "GRIPPER", True), 5),
    ("ARM_FAULT", (False, "ARM_FAULT", "UNKNOWN", True), 2),
    ("HOME_FAIL", (True, "", "BASKET", True), 6)])
def test_each_scenario_outcome(harness, tmp_path, outcome, expected, phases):
    arm = Arm(harness, tmp_path, stand_outcomes=[outcome])
    result, feedback = arm.stand()
    assert result == expected
    assert feedback == PHASES[:phases]
    assert arm.stand()[0] == (True, "", "BASKET", False), "after the list it is ok"


def test_the_outcomes_are_used_in_order(harness, tmp_path):
    arm = Arm(harness, tmp_path, stand_outcomes=["STAND_FAILED", "ok", "LOAD_MISS"])
    assert [arm.stand()[0][1] for _ in range(3)] == ["STAND_FAILED", "", "PICK_FAILED"]


def test_a_finished_request_id_gets_the_first_answer(harness, tmp_path):
    arm = Arm(harness, tmp_path, stand_outcomes=["STAND_FAILED"])
    request_id = str(uuid.uuid4())
    first, _ = arm.stand(request_id=request_id)
    again, feedback = arm.stand(request_id=request_id)
    assert first == again == (False, "STAND_FAILED", "PLATE", True)
    assert feedback == [], "not run again"


@pytest.mark.parametrize("kind", ["box_red", ""])
def test_an_unknown_kind(harness, tmp_path, kind):
    arm = Arm(harness, tmp_path)
    assert arm.stand(kind=kind) == ((False, "UNKNOWN_TARGET", "PLATE", False), [])


def test_before_the_mode_nothing_starts(harness, tmp_path):
    arm = Arm(harness, tmp_path, mode=None)
    arm.state("ERROR", "MODE_UNKNOWN")
    request_id = str(uuid.uuid4())
    assert arm.stand(request_id=request_id) == ((False, "MODE_MISMATCH", "PLATE", False), [])
    assert ship_mode(arm.probe, "TEST", "later").accepted
    arm.state("IDLE")
    assert arm.stand(request_id=request_id)[0][0] is True, "a refused request may be sent again"


def test_busy_while_swapping_and_swap_refused_while_standing(harness, tmp_path):
    arm = Arm(harness, tmp_path, swap_seconds=2.0, stand_seconds=2.0)
    swap, _ = send(arm.swap_client)
    arm.state("SWAPPING")
    assert arm.stand()[0] == (False, "NOT_READY", "PLATE", False)
    fut = swap.get_result_async()
    assert wait_until(fut.done, 10.0) and fut.result().result.success
    arm.state("IDLE")
    handle, _ = arm.send()
    assert arm.state("PICKING").order_id == "T-RL-1"
    refused = arm.swap_client.send_goal_async(SwapBasket.Goal(take_full=True, put_empty=True))
    assert wait_until(refused.done, 5.0) and not refused.result().accepted
    assert arm.result(handle)[0] is True
    assert arm.state("IDLE").order_id == ""


def test_a_cancel(harness, tmp_path):
    arm = Arm(harness, tmp_path, stand_seconds=6.0)
    handle, feedback = arm.send()
    assert wait_until(lambda: "STANDING" in feedback, 5.0)
    cancel = handle.cancel_goal_async()
    assert wait_until(cancel.done, 5.0)
    assert arm.result(handle) == (False, "CANCELED", "UNKNOWN", True)


def test_disabled_for_rl_operation(harness, tmp_path):
    """설계 4-1 · 9장: RL 운영에서는 실물 세우기 노드가 stand_box · stand_state를 열므로 가짜 출고 팔은 교환만."""
    import time
    arm = Arm(harness, tmp_path, enabled=False)
    assert not arm.stand_client.wait_for_server(1.0)
    time.sleep(1.0)
    assert arm.states == []
    assert arm.probe.count_publishers(C.name("stand_state", arm="arm_ship")) == 0
