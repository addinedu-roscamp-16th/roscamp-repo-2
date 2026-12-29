"""파이썬 판과 C++ 판 cmd_watchdog의 동작 비교(실제 ROS 통신)."""
import os
import subprocess
import sys
import time

import pytest

# 도메인 6은 실물 로봇이므로 시험은 72, 로컬만 쓴다
os.environ["ROS_DOMAIN_ID"] = "72"
os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
os.environ.pop("ROS_DISCOVERY_SERVER", None)

import rclpy  # noqa: E402
from geometry_msgs.msg import Twist  # noqa: E402

EXE = os.environ["CMD_WATCHDOG_EXE"]
PY = os.environ["CMD_WATCHDOG_PY"]
IMPLS = {"python": [sys.executable, PY], "cpp": [EXE]}


@pytest.fixture(scope="module")
def node():
    rclpy.init()
    n = rclpy.create_node("watchdog_behavior_test")
    yield n
    n.destroy_node()
    rclpy.shutdown()


class Run:
    def __init__(self, node, impl, topic):
        self.node, self.zeros = node, []
        self.pub = node.create_publisher(Twist, topic, 10)
        self.sub = node.create_subscription(Twist, topic, self._on, 10)
        self.proc = subprocess.Popen(IMPLS[impl] + [topic], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        # 감시 노드의 구독자가 붙을 때까지 기다린다(내 구독 + 감시 구독)
        end = time.monotonic() + 15
        while self.pub.get_subscription_count() < 2:
            assert time.monotonic() < end, "watchdog did not start"
            assert self.proc.poll() is None
            rclpy.spin_once(node, timeout_sec=0.05)
        time.sleep(0.3)

    def _on(self, msg):
        if msg.linear.x == 0.0 and msg.angular.z == 0.0:
            self.zeros.append(time.monotonic())

    def spin(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            rclpy.spin_once(self.node, timeout_sec=0.01)

    def send(self, x=0.1):
        msg = Twist()
        msg.linear.x = x
        self.pub.publish(msg)

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.node.destroy_publisher(self.pub)
        self.node.destroy_subscription(self.sub)


@pytest.fixture
def make(node, request):
    runs = []

    def _make(impl):
        r = Run(node, impl, f"/wdtest_{impl}_{request.node.name[:8]}_{os.getpid()}/cmd_vel")
        runs.append(r)
        return r
    yield _make
    for r in runs:
        r.close()


@pytest.mark.parametrize("impl", IMPLS)
def test_zero_after_last_command(make, impl):
    r = make(impl)
    for _ in range(10):
        r.send()
        r.spin(0.1)
    last = time.monotonic()
    r.send()
    r.spin(1.2)
    assert r.zeros, "no zero velocity"
    dt = r.zeros[0] - last
    print(f"STOP_TIME {impl} {dt:.3f}")
    assert 0.4 <= dt <= 0.6


@pytest.mark.parametrize("impl", IMPLS)
def test_no_zero_while_commands_arrive(make, impl):
    r = make(impl)
    for _ in range(30):
        r.send()
        r.spin(0.1)
    assert r.proc.poll() is None, "watchdog ended"
    assert not r.zeros


@pytest.mark.parametrize("impl", IMPLS)
def test_no_zero_without_commands(make, impl):
    r = make(impl)
    r.spin(1.5)
    assert r.proc.poll() is None, "watchdog ended"
    assert not r.zeros


@pytest.mark.parametrize("impl", IMPLS)
@pytest.mark.parametrize("args", [[], ["pode1/cmd_vel"]])
def test_bad_argument_exit_code(impl, args):
    cmd = IMPLS[impl] + args
    assert subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=20).returncode == 2
