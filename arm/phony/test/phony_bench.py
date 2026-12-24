"""Phony 노드를 가짜 ssh · 가짜 로봇팔과 함께 띄우는 시험대. 실물 Pi에는 접속하지 않는다."""
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path

import rclpy
from action_msgs.msg import GoalStatus
from builtin_interfaces.msg import Time
from fleet_interfaces.action import SwapBasket
from fleet_interfaces.msg import ArmState, EStop
from fleet_interfaces.srv import ForceInput, SetLock, SetMode
from rclpy.action import ActionClient
from rclpy.executors import MultiThreadedExecutor
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data

HERE = Path(__file__).resolve().parent
DOMAIN = 96                                # 실물 망(6)과 다른 시험이 쓰지 않는 번호
STATUS = {GoalStatus.STATUS_SUCCEEDED: "SUCCEEDED", GoalStatus.STATUS_CANCELED: "CANCELED",
          GoalStatus.STATUS_ABORTED: "ABORTED"}


def setup_environment(tmp_path, monkeypatch, move_s=0.15):
    monkeypatch.setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")
    monkeypatch.delenv("ROS_DISCOVERY_SERVER", raising=False)
    monkeypatch.setenv("PATH", f"{HERE / 'fake_pi/bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("PYTHONPATH", f"{HERE / 'fake_pi'}:{os.environ.get('PYTHONPATH', '')}")
    monkeypatch.setenv("FAKE_ARM_LOG", str(tmp_path / "arm.jsonl"))
    monkeypatch.setenv("FAKE_ARM_MOVE_S", str(move_s))


class FakeCamera:
    """LEFT 더미를 wait_s 뒤에 찾는다."""
    wait_s = 0.1

    def detect(self, side, fallback, timeout_s, should_stop=lambda: False, log=print):
        from types import SimpleNamespace
        end = time.monotonic() + self.wait_s
        while time.monotonic() < end:
            if should_stop():
                return None
            time.sleep(0.01)
        return SimpleNamespace(side="LEFT", box=(0, 0, 10, 10), left_count=2, right_count=2,
                               fallback_used=False)

    def close(self):
        pass


def wait_until(condition, timeout_s=15.0, what="condition"):
    deadline = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < deadline, f"{what}: not met in {timeout_s} s"
        time.sleep(0.01)


def wait(future, timeout_s=30.0):
    done = threading.Event()
    future.add_done_callback(lambda _: done.set())
    assert done.wait(timeout_s), "no answer"
    return future.result()


class Goal:
    def __init__(self, handle, phases):
        self.handle, self.phases = handle, phases
        self._future = handle.get_result_async()

    def done(self):
        return self._future.done()

    def result(self):
        answer = wait(self._future)
        return STATUS[answer.status], answer.result

    def cancel(self):
        wait(self.handle.cancel_goal_async())


class Bench:
    def __init__(self, tmp_path, domain=DOMAIN, **parameters):
        """domain: 다른 패키지 시험(arm_stand_box test_with_phony)이 함께 돌아도 섞이지 않게 바꿔 쓴다."""
        from phony import swap_node
        self.log_path = tmp_path / "arm.jsonl"
        self.context = rclpy.Context()
        rclpy.init(context=self.context, domain_id=domain)
        values = {"robot_host": "nobody@fake-pi", "take_full_python": sys.executable,
                  "put_empty_python": sys.executable, "robot_port": str(tmp_path / "arm_port"),
                  "arm_lock_file": str(tmp_path / "arm.lock"),
                  "unfinished_file": str(tmp_path / "unfinished"), **parameters}
        overrides = [Parameter(k, value=v) for k, v in values.items()]
        original = swap_node.Node.__init__

        def init(node, name, **kwargs):
            original(node, name, context=self.context, parameter_overrides=overrides)

        swap_node.Node.__init__ = init
        try:
            self.node = swap_node.PhonyNode()
        finally:
            swap_node.Node.__init__ = original
        self.node._camera = FakeCamera()
        self.user = rclpy.create_node("bench", context=self.context)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.estop_pub = self.user.create_publisher(EStop, "/safety/estop", latched)
        self.states = []
        self.user.create_subscription(                     # 먼저 켠 노드가 남아 있어도 이 노드의 상태만 본다
            ArmState, "/arm_ship/state",
            lambda m: self.states.append(m) if m.boot_id == self.node._boot_id else None,
            qos_profile_sensor_data)
        self.swap_client = ActionClient(self.user, SwapBasket, "/arm_ship/swap_basket")
        self.services = {
            "mode": self.user.create_client(SetMode, "/arm_ship/set_mode"),
            "lock": self.user.create_client(SetLock, "/arm_ship/set_lock"),
            "force": self.user.create_client(ForceInput, "/arm_ship/force")}
        self.executor = MultiThreadedExecutor(num_threads=8, context=self.context)
        self.executor.add_node(self.node)
        self.executor.add_node(self.user)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True)
        self.thread.start()
        assert self.swap_client.wait_for_server(timeout_sec=10)
        for service in self.services.values():
            assert service.wait_for_service(timeout_sec=10)

    # ---- 보내기
    def estop(self, active):
        before = self.node._estop.value
        self.estop_pub.publish(EStop(active=active, source=EStop.SOURCE_ADMIN, stamp=Time(sec=1)))
        if before != active:
            wait_until(lambda: self.node._estop.value == active, what="estop value")

    def call(self, name, **values):
        request = {"mode": SetMode, "lock": SetLock, "force": ForceInput}[name].Request(
            request_id=values.pop("request_id", str(uuid.uuid4())), **values)
        answer = wait(self.services[name].call_async(request))
        return answer.accepted, answer.reason

    def mode(self, mode="TEST"):
        return self.call("mode", mode=mode)

    def lock(self, locked, confirm_drop=False):
        return self.call("lock", robot_id="arm_ship", locked=locked, confirm_drop=confirm_drop)

    def force(self, kind="CONDITION", key="swap_fail", value="TAKE_FULL"):
        return self.call("force", robot_id="arm_ship", kind=kind, key=key, value=value)

    def swap(self, take_full=True, put_empty=True):
        return self.send(self.swap_client, SwapBasket.Goal(
            order_id="T1", robot_id="pode1", station_id="OUTBOUND", take_full=take_full,
            put_empty=put_empty))

    def send(self, client, goal):
        phases = []
        handle = wait(client.send_goal_async(
            goal, feedback_callback=lambda m: phases.append(m.feedback.phase)))
        return Goal(handle, phases)

    # ---- 보기
    def state(self):
        """지금부터 새로 온 상태 하나."""
        seen = len(self.states)
        wait_until(lambda: len(self.states) > seen + 1, what="arm state")
        return self.states[-1]

    def arm(self, *names):
        """가짜 로봇팔이 받은 명령. names를 주면 그 종류만."""
        if not self.log_path.exists():
            return []
        rows = [json.loads(line) for line in self.log_path.read_text().splitlines()]
        return [r for r in rows if not names or r["cmd"] in names]

    def wait_moves(self, count):
        wait_until(lambda: len(self.arm("move")) >= count, what=f"{count} moves")

    def close(self):
        self.node._alive = False
        self.executor.shutdown(timeout_sec=10)
        self.thread.join(timeout=10)
        self.swap_client.destroy()
        self.node.destroy_node()
        self.user.destroy_node()
        rclpy.shutdown(context=self.context)
