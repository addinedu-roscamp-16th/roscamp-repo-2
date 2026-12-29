"""도킹 S3 실물 측정 도구 aruco_probe (측정 전용).

같은 이름 공간의 camera/image_raw · camera/camera_info를 구독해 aruco.py로 마커 자세를 구하고,
지금 도킹 코드의 영상 창 글자와 같은 값(ID · Forward · Lateral · Heading · Bearing)을
log_period_s마다 로그에 남긴다.

    ros2 run pode_dock aruco_probe --ros-args -r __ns:=/pode1

**아무것도 발행하지 않는다.** 바퀴 명령을 포함해 발행자를 하나도 만들지 않는다
(test_aruco_probe.py가 확인한다). 로봇을 움직이지 않는다.
"""
import sys
import time
from collections import deque

import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CameraInfo, Image

from pode_dock import aruco
from pode_dock.geometry import marker_values, median_values, select_marker

IMAGE_STALE_S = 1.0


def image_to_bgr(msg):
    """sensor_msgs/Image(bgr8) → (h, w, 3) uint8 배열. 다른 인코딩이면 None."""
    if msg.encoding != "bgr8":
        return None
    rows = np.frombuffer(bytes(msg.data), np.uint8).reshape(msg.height, msg.step)
    return rows[:, : msg.width * 3].reshape(msg.height, msg.width, 3)


def summary(values):
    return (f"Forward: {values.forward:.3f}m | Lateral: {values.lateral:+.3f}m | "
            f"Heading: {np.degrees(values.heading):+.1f}deg | "
            f"Bearing: {np.degrees(values.bearing):+.1f}deg")


class ArucoProbe(Node):
    def __init__(self):
        super().__init__("aruco_probe")
        ids = self.declare_parameter("marker_ids", list(aruco.MARKER_IDS)).value
        self.marker_ids = tuple(int(i) for i in ids)
        selected = int(self.declare_parameter("selected_id", 0).value)
        self.selected_id = selected or None
        self.log_period_s = float(self.declare_parameter("log_period_s", 0.5).value)
        self.window = int(self.declare_parameter("median_window", 10).value)

        self.detector = aruco.Detector()
        self.matrix = self.dist = None
        self.frames = 0
        self.detected = 0
        self.last_image = None
        self.latest = None          # 마지막 영상에서 고른 MarkerPose (없으면 None)
        self.history = {}           # marker_id → deque[MarkerValues]
        self.bad_encoding = None

        self.create_subscription(CameraInfo, "camera/camera_info", self._on_info,
                                 qos_profile_sensor_data)
        self.create_subscription(Image, "camera/image_raw", self._on_image,
                                 qos_profile_sensor_data)
        self.create_timer(self.log_period_s, self._report)
        self.get_logger().info(
            f"measure only (publishes nothing). marker_ids={self.marker_ids} "
            f"selected_id={self.selected_id} OpenCV ArUco API={self.detector.api}")

    def _on_info(self, msg):
        self.matrix, self.dist = aruco.camera_from_info(msg.k, msg.d)

    def _on_image(self, msg):
        self.frames += 1
        self.last_image = time.monotonic()
        if self.matrix is None:
            return
        frame = image_to_bgr(msg)
        if frame is None:
            self.bad_encoding = msg.encoding
            return
        poses = aruco.detect_markers(frame, self.matrix, self.dist, self.marker_ids,
                                     self.selected_id, self.detector)
        pose = select_marker(poses, self.marker_ids)
        self.latest = pose
        if pose is None:
            return
        self.detected += 1
        values = marker_values(pose)
        self.history.setdefault(pose.marker_id, deque(maxlen=self.window)).append(values)

    def _report(self):
        log = self.get_logger()
        if self.bad_encoding:
            log.warning(f"image encoding is {self.bad_encoding!r}, expected 'bgr8'")
            return
        if self.matrix is None:
            log.warning("waiting for camera/camera_info")
            return
        if self.last_image is None or time.monotonic() - self.last_image > IMAGE_STALE_S:
            log.warning("no camera/image_raw for over 1 s")
            return
        counts = f"(frames {self.frames}, detected {self.detected})"
        if self.latest is None:
            log.info(f"no marker {counts}")
            return
        hist = self.history[self.latest.marker_id]
        log.info(f"{aruco.label(self.latest)} || median of last {len(hist)}: "
                 f"{summary(median_values(hist))} {counts}")


def main(args=None):
    rclpy.init(args=args)
    node = ArucoProbe()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    sys.exit(0)


if __name__ == "__main__":
    main()
