"""검출 노드 시험(ROS 2, 가짜 YOLO · 스캔 · 영상. 가상환경 · GPU 필요 없음)."""

import math
import os
import threading
import time

import pytest

os.environ.setdefault("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")
rclpy = pytest.importorskip("rclpy")
pytest.importorskip("vision_msgs")

from builtin_interfaces.msg import Time  # noqa: E402
from pode_vision import detector as D  # noqa: E402
from pode_vision.matching import PixelBox  # noqa: E402
from rclpy.context import Context  # noqa: E402
from rclpy.executors import SingleThreadedExecutor  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.qos import qos_profile_sensor_data  # noqa: E402
from sensor_msgs.msg import Image, LaserScan  # noqa: E402
from vision_msgs.msg import Detection2DArray, Detection3DArray  # noqa: E402

DOMAIN = 71
W, H = 64, 48


class Rig:
    def __init__(self, yolo):
        self.ctx = Context()
        rclpy.init(context=self.ctx, domain_id=DOMAIN)
        self.node = D.DetectorNode(yolo=yolo, context=self.ctx, namespace="pode1")
        self.peer = Node("peer", context=self.ctx, namespace="pode1")
        self.dets, self.boxes, self.image_stamps, self.scan_stamps = [], [], [], []
        self.peer.create_subscription(Detection3DArray, "/pode1/vision/detections",
                                      lambda m: self.dets.append((time.monotonic(), m)), D.OUT_QOS)
        self.peer.create_subscription(Detection2DArray, "/pode1/vision/boxes", self.boxes.append, D.OUT_QOS)
        self.scans = self.peer.create_publisher(LaserScan, "scan", qos_profile_sensor_data)
        self.images = self.peer.create_publisher(Image, "camera/image_raw", qos_profile_sensor_data)
        self.scans_on = self.images_on = True
        self.peer.create_timer(0.1, self._scan)
        self.peer.create_timer(1 / 15, self._image)
        self.ex = SingleThreadedExecutor(context=self.ctx)
        self.ex.add_node(self.node)
        self.ex.add_node(self.peer)
        self.thread = threading.Thread(target=self.ex.spin, daemon=True)
        self.thread.start()

    def _scan(self):
        if not self.scans_on:
            return
        m = LaserScan(angle_min=-math.pi, angle_increment=2 * math.pi / 720, range_min=0.05, range_max=40.0)
        m.header.stamp = self.peer.get_clock().now().to_msg()
        self.scan_stamps.append((m.header.stamp.sec, m.header.stamp.nanosec))
        m.ranges = [2.5] * 720
        for i in range(-4, 5):       # 로봇 정면
            m.ranges[i] = 0.5
        self.scans.publish(m)

    def _image(self):
        if not self.images_on:
            return
        m = Image(height=H, width=W, encoding="bgr8", step=W * 3, data=bytes(W * H * 3))
        m.header.stamp, m.header.frame_id = self.peer.get_clock().now().to_msg(), "camera_optical_frame"
        self.image_stamps.append((m.header.stamp.sec, m.header.stamp.nanosec))
        self.images.publish(m)

    def kinds(self):
        return [d.results[0].hypothesis.class_id for d in self.dets[-1][1].detections]

    def wait(self, ok, limit=8.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if ok():
                return True
            time.sleep(0.02)
        return False

    def close(self):
        self.ex.shutdown(timeout_sec=2.0)
        self.thread.join(timeout=2.0)
        self.node.stop()
        self.node.destroy_node()
        self.peer.destroy_node()
        self.ctx.try_shutdown()


@pytest.fixture
def rig():
    made = []

    def make(yolo):
        made.append(Rig(yolo))
        return made[-1]

    yield make
    for r in made:
        r.close()


def person_ahead(frame):
    assert frame.shape == (H, W, 3)
    return W, (PixelBox(20.0, 10.0, 44.0, 40.0, 0.75, "person"),
               PixelBox(0.0, 4.0, 6.0, 8.0, 0.5, "amr_pode"))


def test_detections_format_and_rate(rig):
    r = rig(person_ahead)
    assert r.wait(lambda: r.dets and r.kinds() == ["person"])
    start = len(r.dets)
    time.sleep(3.0)
    times = [t for t, _ in r.dets[start:]]
    assert 9.0 <= (len(times) - 1) / (times[-1] - times[0]) <= 11.0
    m = r.dets[-1][1]
    d, = m.detections
    assert m.header.frame_id == d.header.frame_id == "base_footprint"
    assert (m.header.stamp.sec, m.header.stamp.nanosec) in r.image_stamps
    # 자리는 스캔에서 나오므로 검출마다의 시각은 스캔 시각이다(묶음 시각은 영상 시각 그대로)
    assert (d.header.stamp.sec, d.header.stamp.nanosec) in r.scan_stamps
    assert d.results[0].hypothesis.score == pytest.approx(0.75)
    assert d.bbox.center.position.x == pytest.approx(0.5, abs=1e-3)
    assert abs(d.bbox.center.position.y) < 0.02
    names = {n for n, _ in r.node.get_topic_names_and_types() if n.startswith("/pode1/")}
    assert not {n for n in names if "cmd_vel" in n or "avoidance" in n}


def test_boxes_are_the_yolo_boxes(rig):
    r = rig(person_ahead)
    assert r.wait(lambda: r.boxes)
    m = r.boxes[-1]
    assert m.header.frame_id == "camera_optical_frame"
    assert (m.header.stamp.sec, m.header.stamp.nanosec) in r.image_stamps
    a, b = m.detections
    assert (a.results[0].hypothesis.class_id, b.results[0].hypothesis.class_id) == ("person", "amr_pode")
    assert a.results[0].hypothesis.score == pytest.approx(0.75)
    c = a.bbox.center.position
    assert (c.x, c.y, a.bbox.size_x, a.bbox.size_y) == (32.0, 25.0, 24.0, 30.0)
    assert a.header == m.header


def test_empty_boxes_are_published(rig):
    r = rig(lambda frame: (W, ()))
    assert r.wait(lambda: len(r.boxes) > 3 and r.dets)
    assert len(r.boxes[-1].detections) == 0
    assert r.kinds() == ["unknown"]


def test_lost_inputs_and_back(rig):
    r = rig(person_ahead)
    assert r.wait(lambda: r.dets and r.kinds() == ["person"])
    r.images_on = False
    assert r.wait(lambda: r.kinds() == ["camera_lost"])
    r.scans_on = False
    assert r.wait(lambda: r.kinds() == ["scan_lost"])
    r.images_on = r.scans_on = True
    assert r.wait(lambda: r.kinds() == ["person"])


def test_yolo_failure_is_kept_for_main(rig):
    def broken(frame):
        raise RuntimeError("no model")

    r = rig(broken)
    assert r.wait(lambda: r.node.failed)
    assert "no model" in r.node.failed


def test_main_exits_1_when_yolo_fails(monkeypatch):
    class Failing(D.DetectorNode):
        def __init__(self):
            super().__init__(yolo=lambda frame: None)
            self.failed = "YOLO failed: test"

    monkeypatch.setenv("ROS_DOMAIN_ID", str(DOMAIN))
    monkeypatch.setattr(D, "DetectorNode", Failing)
    with pytest.raises(SystemExit) as end:
        D.main([])
    assert end.value.code == 1


def test_detections_msg_stamps():
    image, scan = Time(sec=10, nanosec=500), Time(sec=9, nanosec=900_000_000)
    m = D.detections_msg(image, [D.M.Detection("person", 0.9, 0.5, 0.1),
                                 D.M.Detection("unknown", 0.0, 0.7, -0.2)], scan)
    assert m.header.stamp == image and m.header.frame_id == "base_footprint"
    assert all(d.header.stamp == scan and d.header.frame_id == "base_footprint"
               for d in m.detections)
    old = D.detections_msg(image, [D.M.Detection("person", 0.9, 0.5, 0.1)])
    assert old.detections[0].header.stamp == image   # 스캔 시각이 없으면 예전처럼 영상 시각


def test_bgr_reads_row_padding_and_rgb():
    m = Image(height=2, width=2, encoding="rgb8", step=8, data=bytes(range(16)))
    assert D.to_bgr(m)[1, 0].tolist() == [10, 9, 8]
    m.encoding = "bgr8"
    assert D.to_bgr(m)[1, 0].tolist() == [8, 9, 10]
    m.encoding = "mono8"
    with pytest.raises(ValueError):
        D.to_bgr(m)
