"""사람 정지 판단 노드 person_detector (12-18).

`camera/image_raw`(camera_rx, PC 안)를 YOLO(yolo11n.pt, person 클래스)로 보고,
가까운 사람이 있으면 `person_stop`(Bool) 참을 낸다. 바퀴는 로봇의 drive_selector가 막는다.

    ros2 run pode_vision person_detector --ros-args -r __ns:=/pode1

- 거리(카메라 + 라이다): 사람 상자 좌우 끝을 camera_info(fx, cx)로 각도로 바꾸고,
  `scan`에서 그 각도 범위(+ `match_margin_deg`) 안의 가장 가까운 점을 사람 거리로 본다.
  그 거리가 `stop_distance_m`(0.20 m, 라이다 중심 기준) 이하면 가까움.
- 범위 안에 라이다 점이 없거나 스캔 · camera_info가 없으면 상자 높이 비율(`near_height_frac`)로 판단.
- 흔들림 막기: `on_frames`장 연속 가까우면 켜고, `off_s` 동안 가까운 사람이 없으면 끈다.
- 처리한 영상마다 한 번 낸다. 영상이 끊기면 내지 않는다(선택기가 오래된 값으로 보고 무시).
- 영상은 ROS로 다시 내지 않는다(통신 부족, 사용자 결정). 판단은 로그로만 남긴다.
- 12-21: 사람 상자의 방향 · 거리를 `person_detections`(String JSON)로도 낸다. 동적 회피(pode_dyn_avoid)가
  v4.24 인식 형식 그대로 받는다: {"stamp_ns", "detections": [{class_name, confidence,
  left_angle, right_angle(도, 로봇 기준 오른쪽 양수), height_frac, clipped, distance_m(라이다, 없으면 null)}]}.
  camera_info를 받기 전에는 내지 않는다.
"""

import json
import math
import time

import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import CameraInfo, Image, LaserScan
from std_msgs.msg import Bool, String

PERSON_CLASS = 0  # COCO person
SCAN_FRESH_S = 0.3


def lidar_to_robot_angle(lidar_angle):
    """라이다 원본 각도 → 로봇 기준 각도(전방 0, 오른쪽 양수). lidar_avoidance.py와 같은 식."""
    a = -(lidar_angle + math.pi)
    return math.atan2(math.sin(a), math.cos(a))


def box_bearings(x1, x2, fx, cx):
    """돌린 영상의 상자 좌우 끝 x → 로봇 기준 각도 범위(rad, 오른쪽 양수)."""
    return math.atan((x1 - cx) / fx), math.atan((x2 - cx) / fx)


def scan_distance(ranges, angle_min, angle_inc, range_min, range_max, lo, hi):
    """로봇 기준 각도 [lo, hi] 안의 가장 가까운 유효 거리. 없으면 None."""
    best = None
    for i, r in enumerate(ranges):
        if not (range_min <= r <= range_max) or not math.isfinite(r):
            continue
        if lo <= lidar_to_robot_angle(angle_min + i * angle_inc) <= hi and (best is None or r < best):
            best = r
    return best


class Hysteresis:
    """on_frames장 연속 참이면 켜고, off_s 동안 참이 없으면 끈다."""

    def __init__(self, on_frames, off_s):
        self.on_frames = on_frames
        self.off_s = off_s
        self.active = False
        self.streak = 0
        self.last_seen = None

    def update(self, seen, now):
        if seen:
            self.streak += 1
            self.last_seen = now
            if self.streak >= self.on_frames:
                self.active = True
        else:
            self.streak = 0
            if self.active and (self.last_seen is None or now - self.last_seen >= self.off_s):
                self.active = False
        return self.active


def to_bgr(msg):
    if msg.encoding != "bgr8":
        raise ValueError(f"unsupported encoding {msg.encoding!r} (bgr8 only)")
    rows = np.frombuffer(msg.data, dtype=np.uint8).reshape(msg.height, msg.step)
    return rows[:, : msg.width * 3].reshape(msg.height, msg.width, 3)


class PersonDetector(Node):
    def __init__(self):
        super().__init__("person_detector")
        declare = self.declare_parameter
        model_path = declare("model", "yolo11n.pt").value
        self.device = declare("device", "").value  # ""면 ultralytics가 고름(GPU 있으면 GPU)
        self.min_conf = float(declare("min_conf", 0.5).value)
        self.stop_distance = float(declare("stop_distance_m", 0.20).value)
        self.margin = math.radians(float(declare("match_margin_deg", 3.0).value))
        self.near_frac = float(declare("near_height_frac", 0.45).value)  # 라이다 매칭 실패 때만
        self.rotate_180 = bool(declare("rotate_180", True).value)  # 카메라가 거꾸로 달림
        self.gate = Hysteresis(int(declare("on_frames", 2).value), float(declare("off_s", 1.0).value))
        self.fx_cx = None
        self.scan = None  # (msg, 받은 시각)

        from ultralytics import YOLO  # 무거워서 노드를 만들 때만 읽는다

        self.model = YOLO(model_path)
        self.pub = self.create_publisher(
            Bool, "person_stop", QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE))  # contract CONTROL
        self.pub_boxes = self.create_publisher(String, "person_detections", qos_profile_sensor_data)  # contract STATE(best_effort, depth 5)
        self.create_subscription(CameraInfo, "camera/camera_info", self._on_info, qos_profile_sensor_data)
        self.create_subscription(LaserScan, "scan", self._on_scan, qos_profile_sensor_data)
        self.create_subscription(Image, "camera/image_raw", self._on_image, qos_profile_sensor_data)
        self.get_logger().info(
            f"person_detector: model={model_path} stop_distance_m={self.stop_distance} "
            f"min_conf={self.min_conf} rotate_180={self.rotate_180}")

    def _on_info(self, msg):
        fx, cx = msg.k[0], msg.k[2]
        if self.rotate_180:
            cx = msg.width - 1 - cx
        self.fx_cx = (fx, cx)

    def _on_scan(self, msg):
        self.scan = (msg, time.monotonic())

    def _distance(self, x1, x2):
        if self.fx_cx is None or self.scan is None or time.monotonic() - self.scan[1] > SCAN_FRESH_S:
            return None
        lo, hi = box_bearings(x1, x2, *self.fx_cx)
        s = self.scan[0]
        return scan_distance(s.ranges, s.angle_min, s.angle_increment, s.range_min, s.range_max,
                             lo - self.margin, hi + self.margin)

    def _on_image(self, msg):
        frame = to_bgr(msg)
        if self.rotate_180:
            frame = np.ascontiguousarray(frame[::-1, ::-1])
        kwargs = {"classes": [PERSON_CLASS], "conf": self.min_conf, "verbose": False}
        if self.device:
            kwargs["device"] = self.device
        result = self.model(frame, **kwargs)[0]
        near, best, boxes = False, None, []
        for b in result.boxes:
            x1, y1, x2, y2 = b.xyxy[0].tolist()
            dist = self._distance(x1, x2)
            frac = (y2 - y1) / float(msg.height)
            if self.fx_cx is not None:
                lo, hi = box_bearings(x1, x2, *self.fx_cx)
                boxes.append({
                    "class_name": "person", "confidence": float(b.conf[0]),
                    "left_angle": math.degrees(min(lo, hi)), "right_angle": math.degrees(max(lo, hi)),
                    "height_frac": frac,
                    "clipped": bool(min(x1, y1, msg.width - x2, msg.height - y2) <= 2),
                    "distance_m": dist})
            hit = dist <= self.stop_distance if dist is not None else frac >= self.near_frac
            near = near or hit
            if best is None or (hit, -(dist if dist is not None else 9.9)) > best[0]:
                best = ((hit, -(dist if dist is not None else 9.9)), dist, frac, float(b.conf[0]))
        was = self.gate.active
        stop = self.gate.update(near, time.monotonic())
        if stop != was:
            _, dist, frac, conf = best if best else (None, None, 0.0, 0.0)
            dist_txt = f"{dist:.2f}m" if dist is not None else "none(height)"
            self.get_logger().warn(
                f"[PERSON] stop={stop} people={len(result.boxes)} dist={dist_txt} "
                f"height_frac={frac:.2f} conf={conf:.2f}")
        self.pub.publish(Bool(data=stop))
        if self.fx_cx is not None:
            stamp_ns = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
            self.pub_boxes.publish(String(data=json.dumps({"stamp_ns": stamp_ns, "detections": boxes})))


def main():
    rclpy.init()
    node = PersonDetector()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
