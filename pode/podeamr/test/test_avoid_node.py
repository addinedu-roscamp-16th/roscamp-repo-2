"""avoid_node 노드 시험(ROS 2, 가짜 검출기 · 가짜 scan · 가짜 영상. YOLO · GPU 필요 없음).

회피 S4에서 찾은 문제가 다시 생기지 않는지 본다:
- 꺼진 동안 DISABLED, 바퀴 명령 없음, vision/detections가 control_hz로 나옴
- enable이면 빈 앞에서 직진(0.05, 0), 영상이 끊기면 NO_CAMERA · (0, 0) · camera_lost
- 경고 · 정보 로그가 섞여도 판단이 멈추지 않음(rclpy 로그 수준 ValueError)
- YOLO가 실패하면 ERROR를 내고 노드가 끝남(종료 코드 1, R7)
"""
import math
import sys
import threading
import time
from pathlib import Path

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("vision_msgs")

from geometry_msgs.msg import Twist  # noqa: E402
from rclpy.context import Context  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data  # noqa: E402
from sensor_msgs.msg import Image, LaserScan  # noqa: E402
from std_msgs.msg import Bool, String  # noqa: E402
from vision_msgs.msg import Detection3DArray  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from podeamr import avoid_node as A  # noqa: E402

TEST_DOMAIN = 89


class FakeDetector:
    """YOLO 대신: 상자 없음(또는 일부러 실패)."""
    model_path, device, names = "fake", "cpu", {0: "person", 1: "amr_pode", 2: "cart"}

    def __init__(self, fail=False):
        self.fail = fail

    def prepare(self, frame):
        return frame

    def detect(self, frame):
        if self.fail:
            raise RuntimeError("fake detector failure")
        return frame.shape[1], []


class Rig:
    """avoid_node 하나 + 시험 노드(가짜 scan 10 Hz · 가짜 영상 15 Hz · 기록)."""

    def __init__(self, detector):
        self.ctx = Context()
        rclpy.init(context=self.ctx, domain_id=TEST_DOMAIN)
        self.node = A.AvoidNode(detector=detector, context=self.ctx, namespace="pode1")
        self.tester = Node("tester", context=self.ctx, namespace="pode1")
        self.states, self.cmds, self.dets = [], [], []
        self.tester.create_subscription(String, "avoidance/state",
                                        lambda m: self.states.append(m.data), 10)
        self.tester.create_subscription(Twist, "cmd_vel_avoid",
                                        lambda m: self.cmds.append((m.linear.x, m.angular.z)), 10)
        self.tester.create_subscription(
            Detection3DArray, "vision/detections",
            lambda m: self.dets.append((time.monotonic(),
                                        [d.results[0].hypothesis.class_id for d in m.detections])),
            QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE))
        self.scan_pub = self.tester.create_publisher(LaserScan, "scan", qos_profile_sensor_data)
        self.image_pub = self.tester.create_publisher(Image, "camera/image_raw", qos_profile_sensor_data)
        self.enable_pub = self.tester.create_publisher(Bool, "avoidance/enable", 10)
        self.images_on = True
        self.stop = threading.Event()
        self.executor = MultiThreadedExecutor(num_threads=4, context=self.ctx)
        self.executor.add_node(self.node)
        self.executor.add_node(self.tester)
        self.spin = threading.Thread(target=self.executor.spin, daemon=True)
        self.spin.start()
        self.feeder = threading.Thread(target=self._feed, daemon=True)
        self.feeder.start()

    def _feed(self):
        next_scan = next_image = time.monotonic()
        while not self.stop.is_set():
            now = time.monotonic()
            stamp = self.tester.get_clock().now().to_msg()
            if now >= next_scan:
                next_scan += 0.1
                m = LaserScan()
                m.header.stamp, m.header.frame_id = stamp, "rplidar_link"
                m.angle_min, m.angle_increment = -math.pi, 2 * math.pi / 720
                m.range_min, m.range_max = 0.05, 40.0
                m.ranges = [2.5] * 720           # 시야 안 장애물은 1 m 밖(빈 앞)
                self.scan_pub.publish(m)
            if now >= next_image and self.images_on:
                next_image += 1 / 15
                im = Image()
                im.header.stamp, im.header.frame_id = stamp, "camera_optical_frame"
                im.height, im.width, im.encoding, im.step = 48, 64, "bgr8", 64 * 3
                im.data = bytes(64 * 3 * 48)
                self.image_pub.publish(im)
            time.sleep(0.005)

    def wait(self, seconds):
        time.sleep(seconds)

    def close(self):
        self.stop.set()
        self.feeder.join(timeout=2.0)
        self.node.stop()
        self.executor.shutdown(timeout_sec=2.0)
        self.spin.join(timeout=2.0)
        self.node.destroy_node()
        self.tester.destroy_node()
        if self.ctx.ok():
            rclpy.shutdown(context=self.ctx)
        self.ctx.destroy()


@pytest.fixture
def rig():
    made = []

    def make(detector=None):
        r = Rig(detector or FakeDetector())
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def test_disabled_quiet_and_detections_at_control_hz(rig):
    r = rig()
    r.wait(2.0)
    assert set(r.states) == {"DISABLED"}
    assert r.cmds == []
    times = [t for t, _ in r.dets if t > r.dets[0][0] + 0.5]
    rate = (len(times) - 1) / (times[-1] - times[0])
    assert 8.0 <= rate <= 12.0
    assert all(classes == [] for _, classes in r.dets[-5:])   # 빈 앞: 빈 목록이라도 낸다


def test_enabled_forward_then_camera_lost_stops(rig):
    r = rig()
    r.wait(1.0)
    r.enable_pub.publish(Bool(data=True))
    r.wait(1.0)
    assert r.cmds and r.cmds[-1] == (pytest.approx(0.05), 0.0)
    assert r.states[-1] == "FORWARD"
    r.images_on = False
    r.wait(1.0)                       # image_timeout 0.5 s
    assert r.states[-1] == "NO_CAMERA"
    assert r.cmds[-1] == (0.0, 0.0)
    assert r.dets[-1][1] == ["camera_lost"]
    r.images_on = True
    r.wait(1.0)
    assert r.states[-1] == "FORWARD"
    n = len(r.cmds)
    r.enable_pub.publish(Bool(data=False))
    r.wait(0.5)
    assert r.states[-1] == "DISABLED"
    assert len(r.cmds) <= n + 1      # 끄는 순간 한 주기 이내만


def test_failing_yolo_publishes_error_and_stops(rig):
    r = rig(FakeDetector(fail=True))
    deadline = time.monotonic() + 5.0
    while r.ctx.ok() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert r.node.exit_code == 1
    assert not r.ctx.ok()            # 컨텍스트를 내려 spin이 빠져나옴(R7)
