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
- 12-22: 겹친 상자 합치기. 한 상자가 다른 상자 넓이의 `merge_contain`(0.8) 이상을 덮으면 conf가 높은 하나만 낸다
  (실물: 가까운 인형 하나에 상자 2개가 나와 v4.24가 `Multiple people`로 추적을 멈춤). `[PERSON MERGE]` 로그.
- 12-22: 먼 거리 감지 측정용으로 YOLO는 `log_conf`(0.25)까지 돌리고, `min_conf` 아래 상자는 내지 않고
  `[PERSON LOW]` 로그로만 남긴다(0.5 s에 한 번). 내는 상자 · 멈춤 판단은 그대로 `min_conf` 이상만.
- 12-22: `show:=true`면 확인용 창을 띄운다(PC 안 영상에 상자를 그림, ROS로 다시 내지 않음).
  초록 = 낸 상자, 빨강 = 합치기로 버린 상자, 회색 = min_conf 아래(로그만). 상자 위에 conf · 라이다 거리.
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


def merge_boxes(items, contain=0.8):
    """12-22 겹친 상자 합치기. items: [(x1, y1, x2, y2, conf)].
    conf 높은 순으로 보며, 이미 남긴 상자와 겹친 넓이가 둘 중 작은 상자 넓이의 contain 이상이면 버린다.
    (남긴 번호 목록, [(버린 번호, 덮은 번호, 겹침 비율)])"""
    def area(b):
        return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    kept, dropped = [], []
    for i in sorted(range(len(items)), key=lambda k: -items[k][4]):
        b = items[i]
        for j in kept:
            k = items[j]
            inter = (max(0.0, min(b[2], k[2]) - max(b[0], k[0]))
                     * max(0.0, min(b[3], k[3]) - max(b[1], k[1])))
            small = min(area(b), area(k))
            if small > 0 and inter / small >= contain:
                dropped.append((i, j, inter / small))
                break
        else:
            kept.append(i)
    return sorted(kept), dropped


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
        self.log_conf = min(float(declare("log_conf", 0.25).value), self.min_conf)  # 12-22 이 아래는 로그만
        self.merge_contain = float(declare("merge_contain", 0.8).value)            # 12-22 겹친 상자 합치기
        self.show = bool(declare("show", False).value)                             # 12-22 확인용 창
        self.stop_distance = float(declare("stop_distance_m", 0.20).value)
        self.margin = math.radians(float(declare("match_margin_deg", 3.0).value))
        self.near_frac = float(declare("near_height_frac", 0.45).value)  # 라이다 매칭 실패 때만
        self.rotate_180 = bool(declare("rotate_180", True).value)  # 카메라가 거꾸로 달림
        self.gate = Hysteresis(int(declare("on_frames", 2).value), float(declare("off_s", 1.0).value))
        self.fx_cx = None
        self.scan = None  # (msg, 받은 시각)
        self.last_count, self.multi_log_t = 0, 0.0  # 12-22 사람 수 로그
        self.low_log_t = 0.0                        # 12-22 min_conf 아래 상자 로그

        from ultralytics import YOLO  # 무거워서 노드를 만들 때만 읽는다

        self.model = YOLO(model_path)
        self.pub = self.create_publisher(
            Bool, "person_stop", QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE))  # contract CONTROL
        # v4.24 구독자가 reliable을 요구한다(best_effort면 QoS가 안 맞아 한 장도 안 감, 12-21 실물)
        self.pub_boxes = self.create_publisher(
            String, "person_detections", QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE))  # contract CONTROL
        self.create_subscription(CameraInfo, "camera/camera_info", self._on_info, qos_profile_sensor_data)
        self.create_subscription(LaserScan, "scan", self._on_scan, qos_profile_sensor_data)
        self.create_subscription(Image, "camera/image_raw", self._on_image, qos_profile_sensor_data)
        self.get_logger().info(
            f"person_detector: model={model_path} stop_distance_m={self.stop_distance} "
            f"min_conf={self.min_conf} log_conf={self.log_conf} merge_contain={self.merge_contain} "
            f"rotate_180={self.rotate_180}")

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

    def _log_count(self, msg, boxes, det_txt):
        """12-22: 사람 수 로그. 수가 바뀔 때마다, 2명 이상이면 0.5 s마다 상자별로 남긴다(v4.24 Multiple people 확인용)."""
        n, now = len(det_txt), time.monotonic()
        changed = n != self.last_count
        if not changed and not (n >= 2 and now - self.multi_log_t >= 0.5):
            return
        if n >= 2:
            self.multi_log_t = now
        parts = []
        for i, txt in enumerate(det_txt):
            if i < len(boxes):
                d = boxes[i]
                dist = f"{d['distance_m']:.2f}" if d["distance_m"] is not None else "none"
                txt += (f" ang=[{d['left_angle']:+.1f},{d['right_angle']:+.1f}] h={d['height_frac']:.2f} "
                        f"dist={dist} clip={d['clipped']}")
            parts.append(f"#{i} {txt}")
        stamp_ns = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
        self.get_logger().info(
            f"[PERSON DET] n={self.last_count}->{n} stamp_ns={stamp_ns}" + "".join(" | " + p for p in parts))
        self.last_count = n

    def _log_low(self, msg, low):
        """12-22: min_conf 아래 상자(내지 않음)를 0.5 s에 한 번 남긴다. 인형이 먼 거리에서 낮은 conf로라도 잡히는지 본다."""
        now = time.monotonic()
        if not low or now - self.low_log_t < 0.5:
            return
        self.low_log_t = now
        parts = []
        for x1, y1, x2, y2, conf in sorted(low, key=lambda r: -r[4]):
            txt = f"conf={conf:.2f} px=[{x1:.0f},{y1:.0f},{x2:.0f},{y2:.0f}] h={(y2 - y1) / float(msg.height):.2f}"
            if self.fx_cx is not None:
                lo, hi = box_bearings(x1, x2, *self.fx_cx)
                dist = self._distance(x1, x2)
                txt += (f" ang=[{math.degrees(min(lo, hi)):+.1f},{math.degrees(max(lo, hi)):+.1f}] "
                        f"dist={'none' if dist is None else f'{dist:.2f}'}")
            parts.append(txt)
        stamp_ns = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
        self.get_logger().info(
            f"[PERSON LOW] n={len(low)} below min_conf={self.min_conf} stamp_ns={stamp_ns}"
            + "".join(" | " + p for p in parts))

    def _show(self, msg, frame, kept, dropped, low):
        """12-22 확인용 창: 초록 = 낸 상자, 빨강 = 합치기로 버림, 회색 = min_conf 아래."""
        import cv2  # 창을 띄울 때만 읽는다
        img = frame.copy()
        for boxes, color in ((low, (150, 150, 150)), (dropped, (0, 0, 255)), (kept, (0, 200, 0))):
            for x1, y1, x2, y2, conf in boxes:
                dist = self._distance(x1, x2)
                label = f"{conf:.2f} " + ("-" if dist is None else f"{dist:.2f}m")
                cv2.rectangle(img, (int(x1), int(y1)), (int(x2), int(y2)), color, 2)
                cv2.putText(img, label, (int(x1) + 2, max(14, int(y1) + 14)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)
        cv2.putText(img, f"min_conf {self.min_conf}  green=sent red=merged gray=low",
                    (6, msg.height - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
        cv2.imshow(f"{self.get_namespace().strip('/')} person_detector", img)
        cv2.waitKey(1)

    def _on_image(self, msg):
        frame = to_bgr(msg)
        if self.rotate_180:
            frame = np.ascontiguousarray(frame[::-1, ::-1])
        kwargs = {"classes": [PERSON_CLASS], "conf": self.log_conf, "verbose": False}
        if self.device:
            kwargs["device"] = self.device
        result = self.model(frame, **kwargs)[0]
        raw = [(*b.xyxy[0].tolist(), float(b.conf[0])) for b in result.boxes]
        low = [r for r in raw if r[4] < self.min_conf]
        used = [r for r in raw if r[4] >= self.min_conf]
        keep, dropped = merge_boxes(used, self.merge_contain)
        self._log_low(msg, low)
        for i, j, ratio in dropped:
            a, k = used[i], used[j]
            self.get_logger().info(
                f"[PERSON MERGE] drop conf={a[4]:.2f} px=[{a[0]:.0f},{a[1]:.0f},{a[2]:.0f},{a[3]:.0f}] "
                f"inside conf={k[4]:.2f} px=[{k[0]:.0f},{k[1]:.0f},{k[2]:.0f},{k[3]:.0f}] overlap={ratio:.2f}",
                throttle_duration_sec=0.5)
        if self.show:
            self._show(msg, frame, [used[i] for i in keep], [used[i] for i, _, _ in dropped], low)
        used = [used[i] for i in keep]
        near, best, boxes, det_txt = False, None, [], []
        for x1, y1, x2, y2, conf in used:
            det_txt.append(f"conf={conf:.2f} px=[{x1:.0f},{y1:.0f},{x2:.0f},{y2:.0f}]")
            dist = self._distance(x1, x2)
            frac = (y2 - y1) / float(msg.height)
            if self.fx_cx is not None:
                lo, hi = box_bearings(x1, x2, *self.fx_cx)
                boxes.append({
                    "class_name": "person", "confidence": conf,
                    "left_angle": math.degrees(min(lo, hi)), "right_angle": math.degrees(max(lo, hi)),
                    "height_frac": frac,
                    "clipped": bool(min(x1, y1, msg.width - x2, msg.height - y2) <= 2),
                    "distance_m": dist})
            hit = dist <= self.stop_distance if dist is not None else frac >= self.near_frac
            near = near or hit
            if best is None or (hit, -(dist if dist is not None else 9.9)) > best[0]:
                best = ((hit, -(dist if dist is not None else 9.9)), dist, frac, conf)
        self._log_count(msg, boxes, det_txt)
        was = self.gate.active
        stop = self.gate.update(near, time.monotonic())
        if stop != was:
            _, dist, frac, conf = best if best else (None, None, 0.0, 0.0)
            dist_txt = f"{dist:.2f}m" if dist is not None else "none(height)"
            self.get_logger().warn(
                f"[PERSON] stop={stop} people={len(used)} dist={dist_txt} "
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
