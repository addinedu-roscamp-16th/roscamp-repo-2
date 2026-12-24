"""검출 노드 detector. YOLO는 여기서만 돈다.

로봇 이름 공간의 `camera/image_raw` · `scan`을 받아 둘을 낸다.
- `vision/detections`(Detection3DArray): `rate_hz`마다. 라이다 덩어리에 YOLO 종류를 붙인 것.
  묶음 header.stamp는 영상 시각(예전 그대로. pode_fsm 끊김 판단은 stamp를 보지 않음), 검출마다의 header.stamp는
  자리를 잰 스캔 시각이다. 자리를 다른 틀로 옮기는 쪽(track_node)은 검출마다의 시각으로 TF를 찾는다.
- `vision/boxes`(Detection2DArray): 영상 한 장을 볼 때마다 YOLO 상자 그대로

바퀴 명령과 회피 상태는 내지 않는다. 로봇마다 하나씩 PC에서 띄운다.
팀 `avoid_node`도 `vision/detections`를 내므로 같은 로봇에 함께 띄우지 않는다.

    ros2 launch pode_vision vision.launch.py robot:=pode1 detector:=true
"""

import sys
import threading
import time
from dataclasses import fields

import numpy as np
import rclpy
from pode_vision import matching as M
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import Image, LaserScan
from std_msgs.msg import Header
from vision_msgs.msg import (
    Detection2D,
    Detection2DArray,
    Detection3D,
    Detection3DArray,
    ObjectHypothesisWithPose,
)

OUT_QOS = QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE)
DETECTIONS_FRAME = "base_footprint"
REPORT_PERIOD_S = 10.0
SPIN_TIMEOUT_S = 0.2
STOP_JOIN_S = 5.0


def seconds(stamp):
    return stamp.sec + stamp.nanosec * 1e-9


def to_bgr(msg):
    if msg.encoding not in ("bgr8", "rgb8"):
        raise ValueError(f"unsupported image encoding {msg.encoding!r} (bgr8 or rgb8)")
    rows = np.frombuffer(msg.data, dtype=np.uint8).reshape(msg.height, msg.step)
    frame = rows[:, :msg.width * 3].reshape(msg.height, msg.width, 3)
    return frame if msg.encoding == "bgr8" else frame[:, :, ::-1].copy()


def hypothesis(class_id, score):
    h = ObjectHypothesisWithPose()
    h.hypothesis.class_id = class_id
    h.hypothesis.score = float(score)
    return h


def boxes_msg(header, boxes):
    out = Detection2DArray(header=header)
    for b in boxes:
        det = Detection2D(header=header)
        det.results.append(hypothesis(b.name, b.score))
        det.bbox.center.position.x = (b.x1 + b.x2) / 2.0
        det.bbox.center.position.y = (b.y1 + b.y2) / 2.0
        det.bbox.size_x = b.x2 - b.x1
        det.bbox.size_y = b.y2 - b.y1
        out.detections.append(det)
    return out


def detections_msg(stamp, detections, scan_stamp=None):
    """stamp: 영상 시각(묶음 header), scan_stamp: 자리를 잰 스캔 시각(검출마다의 header, 없으면 stamp)."""
    out = Detection3DArray()
    if stamp is not None:
        out.header.stamp = stamp
    out.header.frame_id = DETECTIONS_FRAME
    own = Header(stamp=out.header.stamp if scan_stamp is None else scan_stamp, frame_id=DETECTIONS_FRAME)
    for d in detections:
        det = Detection3D(header=own)
        det.results.append(hypothesis(d.class_id, d.score))
        det.bbox.center.position.x = float(d.x)
        det.bbox.center.position.y = float(d.y)
        out.detections.append(det)
    return out


class DetectorNode(Node):
    def __init__(self, yolo=None, **kwargs):
        super().__init__("detector", **kwargs)

        def param(name, default):
            return self.declare_parameter(name, default).value

        self.params = M.MatchParams(**{f.name: param(f.name, f.default) for f in fields(M.MatchParams)})
        self.rate_hz = float(param("rate_hz", 10.0))
        model = {"model_path": param("model_path", ""), "device": param("device", ""),
                 "image_size": param("yolo_image_size", 640),
                 "confidence": param("yolo_confidence", 0.5),
                 "rotate_180": param("image_rotate_180", True)}
        if yolo is None:
            from pode_vision.yolo import Yolo

            yolo = Yolo(**model)
            self.get_logger().info(
                f"YOLO model={yolo.model_path} device={yolo.device} names={yolo.names}")
            if yolo.device == "cpu":
                self.get_logger().warning("YOLO runs on the CPU (no GPU found)")
        self.yolo = yolo

        self.wake = threading.Condition()   # 아래 칸들을 지키고, 새 영상이 오면 YOLO 스레드를 깨운다
        self.scan = self.scan_at = self.scan_stamp = None
        self.image = self.image_at = None
        self.image_new = False
        self.seen = self.seen_stamp = None
        self.frames = 0
        self.running = True
        self.failed = None

        self.pub_detections = self.create_publisher(Detection3DArray, "vision/detections", OUT_QOS)
        self.pub_boxes = self.create_publisher(Detection2DArray, "vision/boxes", OUT_QOS)
        self.create_subscription(LaserScan, "scan", self._on_scan, qos_profile_sensor_data)
        self.create_subscription(Image, "camera/image_raw", self._on_image, qos_profile_sensor_data)
        self.create_timer(1.0 / self.rate_hz, self._on_timer)
        self.create_timer(REPORT_PERIOD_S, self._report)
        self.worker = threading.Thread(target=self._look, name="yolo", daemon=True)
        self.worker.start()

    def _on_scan(self, msg):
        scan = M.Scan(msg.ranges, msg.angle_min, msg.angle_increment, msg.range_min, msg.range_max,
                      seconds(msg.header.stamp))
        with self.wake:
            self.scan, self.scan_at, self.scan_stamp = scan, time.monotonic(), msg.header.stamp

    def _on_image(self, msg):
        with self.wake:      # 최신 영상 하나만 둔다. 밀린 영상은 버린다
            self.image, self.image_at, self.image_new = msg, time.monotonic(), True
            self.wake.notify()

    def _look(self):
        while True:
            with self.wake:
                self.wake.wait_for(lambda: self.image_new or not self.running)
                if not self.running:
                    return
                msg, self.image_new = self.image, False
            try:
                width, boxes = self.yolo(to_bgr(msg))
                with self.wake:
                    if not self.running:
                        return
                    self.seen = M.Boxes(seconds(msg.header.stamp), width, boxes)
                    self.seen_stamp = msg.header.stamp
                    self.frames += 1
                self.pub_boxes.publish(boxes_msg(msg.header, boxes))
            except Exception as exc:   # noqa: BLE001
                self.failed = f"YOLO failed: {exc!r}"
                return

    def _on_timer(self):
        with self.wake:
            scan, scan_at, image_at, seen = self.scan, self.scan_at, self.image_at, self.seen
            scan_stamp = self.scan_stamp
            stamp = self.seen_stamp
            if stamp is None and self.image is not None:
                stamp = self.image.header.stamp
        found = M.detect(time.monotonic(), scan, scan_at, image_at, seen, self.params)
        self.pub_detections.publish(detections_msg(stamp, found, scan_stamp))

    def _report(self):
        with self.wake:
            frames, self.frames = self.frames, 0
        self.get_logger().info(f"YOLO {frames / REPORT_PERIOD_S:.1f} fps")
        if self.count_publishers("vision/detections") > 1:
            self.get_logger().warning("another node also publishes vision/detections (avoid_node?)")

    def stop(self):
        with self.wake:
            self.running = False
            self.wake.notify()
        self.worker.join(timeout=STOP_JOIN_S)


def main(args=None):
    rclpy.init(args=args)
    node, code = None, 0
    try:
        node = DetectorNode()
        while rclpy.ok() and node.failed is None:
            rclpy.spin_once(node, timeout_sec=SPIN_TIMEOUT_S)
        if node.failed:
            node.get_logger().error(node.failed)
            code = 1
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except Exception as exc:   # noqa: BLE001
        rclpy.logging.get_logger("detector").error(f"detector stopped: {exc!r}")
        code = 1
    finally:
        if node is not None:
            node.stop()
            node.destroy_node()
        rclpy.try_shutdown()
    sys.exit(code)


if __name__ == "__main__":
    main()
