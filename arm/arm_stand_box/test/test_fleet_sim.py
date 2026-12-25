"""관제 통합 시험대(test/fleet_sim/run_sim.py)를 따로 띄워, 관제 자리에서 시나리오 결과를 받아 본다."""
import os
import subprocess
import sys
import threading
import uuid

import pytest
import rclpy
from action_msgs.msg import GoalStatus
from arm_stand_box import relay as relay_codes
from fleet_interfaces.action import StandBox
from fleet_interfaces.msg import ArmState
from rclpy.action import ActionClient
from rclpy.executors import MultiThreadedExecutor
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from stand_bench import HERE, wait_until

SIM = HERE / "fleet_sim" / "run_sim.py"
DOMAIN = 94                                   # 실물 망(6) · 노드 시험(95) · phony(96)과 나눔
STATE = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)
STATUS = {GoalStatus.STATUS_SUCCEEDED: "SUCCEEDED", GoalStatus.STATUS_CANCELED: "CANCELED",
          GoalStatus.STATUS_ABORTED: "ABORTED"}


def wait(future, timeout_s=60.0):
    done = threading.Event()
    future.add_done_callback(lambda _: done.set())
    assert done.wait(timeout_s), "no answer"
    return future.result()


class Fleet:
    """관제 자리: StandBox 액션 클라이언트, stand_state 구독. 락은 노드가 켜질 때의 잠김(IR-72)을 쓴다."""

    def __init__(self):
        self.context = rclpy.Context()
        rclpy.init(context=self.context, domain_id=DOMAIN)
        self.node = rclpy.create_node("fleet_sim_check", context=self.context)
        self.client = ActionClient(self.node, StandBox, "/arm_ship/stand_box")
        self.states = []
        self.node.create_subscription(ArmState, "/arm_ship/stand_state", self.states.append, STATE)
        self.executor = MultiThreadedExecutor(num_threads=4, context=self.context)
        self.executor.add_node(self.node)
        threading.Thread(target=self.executor.spin, daemon=True).start()

    def state_becomes(self, state, detail="", timeout_s=30.0):
        wait_until(lambda: self.states and (self.states[-1].state, self.states[-1].detail) == (state, detail),
                   timeout_s, f"stand_state {state} {detail}")

    def send(self):
        assert self.client.wait_for_server(timeout_sec=20)
        phases = []
        handle = wait(self.client.send_goal_async(
            StandBox.Goal(request_id=str(uuid.uuid4()), order_id="T1", kind="box_blue"),
            feedback_callback=lambda m: phases.append(m.feedback.phase)))
        return handle, phases

    @staticmethod
    def answer(handle):
        done = wait(handle.get_result_async())
        r = done.result
        return STATUS[done.status], r.success, r.reason, r.box_at, r.home_pending

    def close(self):
        self.executor.shutdown(timeout_sec=5)
        self.node.destroy_node()
        rclpy.shutdown(context=self.context)


def tool(folder, *words):
    subprocess.run([sys.executable, str(SIM), words[0], str(folder), *words[1:]], check=True,
                   capture_output=True)


@pytest.fixture
def sim(tmp_path):
    """→ start(선택…) → (관제 자리, 폴더). 끝나면 시험대를 끈다."""
    started = []

    def start(*options):
        env = {**os.environ, "ROS_DOMAIN_ID": str(DOMAIN), "ROS_AUTOMATIC_DISCOVERY_RANGE": "LOCALHOST",
               "FAKE_ARM_MOVE_S": "0.2"}
        env.pop("ROS_DISCOVERY_SERVER", None)
        process = subprocess.Popen([sys.executable, str(SIM), "start", str(tmp_path / "sim"), "--mode", "TEST",
                                    *options], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True)
        fleet = Fleet()
        started.append((process, fleet))
        return fleet, tmp_path / "sim"

    yield start
    for process, fleet in started:
        fleet.close()
        process.send_signal(2)
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def test_refuses_the_real_network_domain(tmp_path):
    env = {**os.environ, "ROS_DOMAIN_ID": "6"}
    done = subprocess.run([sys.executable, str(SIM), "start", str(tmp_path / "s")], env=env,
                          capture_output=True, text=True, timeout=30)
    assert done.returncode != 0 and "ROS_DOMAIN_ID" in done.stderr
    assert not (tmp_path / "s").exists()


def test_scenarios_reach_the_fleet_like_the_real_node(sim):
    """성공 → 집기 실패(팔이 HOME 밖) → 사람 HOME 확인 → 취소. 관제가 받는 결과 · stand_state를 본다."""
    fleet, folder = sim()
    fleet.state_becomes("IDLE", timeout_s=40)                      # 켜질 때 잠김(IR-72) · 점검 준비됨
    tool(folder, "queue", "success:phase_s=0.2", "pick_failed_plate:phase_s=0.2", "hang:phase_s=0.2")

    handle, phases = fleet.send()
    assert fleet.answer(handle) == ("SUCCEEDED", True, "", "BASKET", False)
    assert phases == ["DETECTING", "STANDING", "VERIFYING", "PICKING", "LOADING", "RETURNING"]

    handle, _ = fleet.send()
    assert fleet.answer(handle) == ("ABORTED", False, "PICK_FAILED", "PLATE", True)
    fleet.state_becomes("ERROR", relay_codes.HOLD_FILE)           # .hold가 남아 교환 · 세우기가 시작되지 않음
    handle, _ = fleet.send()
    assert fleet.answer(handle)[2] == "NOT_READY"                  # 팔을 움직이지 않고 거절

    tool(folder, "home")                                           # 사람이 HOME을 확인하고 .hold를 지운 셈
    fleet.state_becomes("IDLE", timeout_s=30)
    handle, phases = fleet.send()
    wait_until(lambda: "STANDING" in phases, 30, "STANDING")
    wait(handle.cancel_goal_async())
    assert fleet.answer(handle) == ("CANCELED", False, "CANCELED", "UNKNOWN", True)


def test_an_empty_pick_setting_is_not_ready(sim):
    fleet, _ = sim("--no-pick")
    fleet.state_becomes("ERROR", "PICK_LOAD_NOT_READY", timeout_s=40)
    handle, phases = fleet.send()
    assert fleet.answer(handle) == ("ABORTED", False, "NOT_READY", "PLATE", False) and phases == []
