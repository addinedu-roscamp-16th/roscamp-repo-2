"""회피 노드 avoid_node (회피 문제정의 4.1 · 4.2 · 4.4).

판단은 `fusion.Fusion`, YOLO는 `detector.Detector`가 한다. 이 노드는 구독 · 타이머 · YOLO 스레드 · 발행만 한다.
- 구독(상대 이름): `scan`(LaserScan), `camera/image_raw`(Image, 비전 camera_rx), `avoidance/enable`(Bool)
- 발행(상대 이름): `cmd_vel_avoid`(Twist, enable일 때만, `publish_output` 한 곳 · R5), `avoidance/state`(String,
  바뀔 때와 1 Hz · R6), `avoidance/obstacle_detected`(Bool, 주기마다 · R6), `avoidance/target_angle` ·
  `avoidance/target_distance`(Float32), `avoidance/target_point`(PointStamped), `vision/detections`
  (Detection3DArray, enable과 상관없이 주기마다 · R10), 선택 `avoidance/debug_image`
- 판단과 출력은 `control_hz` 타이머가 하고, 영상을 기다리지 않는다(R4). YOLO는 따로 돈다(R3).
- 바퀴 명령 이름 · 값은 원본 그대로 `cmd_vel_avoid`이고 받는 쪽은 없다(주행 연결은 문서 2.1, 하지 않음).
"""
from __future__ import annotations

import math
import sys
import threading
import time

import rclpy
from geometry_msgs.msg import PointStamped, Twist
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import Image, LaserScan
from std_msgs.msg import Bool, Float32, String
from vision_msgs.msg import Detection3D, Detection3DArray, ObjectHypothesisWithPose

from podeamr import fusion as F

DETECTIONS_QOS = QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE)   # R10: 기본(reliable, 5)
DETECTIONS_FRAME = "base_footprint"     # R10: 이름 공간 접두어 없음
STATE_PERIOD_S = 1.0                    # R6: 상태는 바뀔 때와 1 Hz
YOLO_FPS_PERIOD_S = 10.0                # R3: 10 s마다 YOLO fps 로그


def stamp_to_s(stamp) -> float:
    return stamp.sec + stamp.nanosec * 1e-9


def image_to_bgr(msg: Image):
    """sensor_msgs/Image(bgr8 · rgb8) → numpy BGR. camera_rx는 bgr8을 낸다."""
    import numpy as np
    channels = 3
    data = np.frombuffer(msg.data, dtype=np.uint8)
    frame = data.reshape(msg.height, msg.step)[:, :msg.width * channels].reshape(
        msg.height, msg.width, channels)
    if msg.encoding == "rgb8":
        return frame[:, :, ::-1].copy()
    if msg.encoding != "bgr8":
        raise ValueError(f"unsupported image encoding {msg.encoding!r} (bgr8 or rgb8)")
    return frame


class AvoidNode(Node):
    def __init__(self, detector=None, **kwargs):
        super().__init__("avoid_node", **kwargs)
        d = F.FusionParams()
        p = {name: self.declare_parameter(name, getattr(d, name)).value
             for name in F.FusionParams.__dataclass_fields__}
        self.params = F.FusionParams(**p)
        self.model_path = self.declare_parameter("model_path", "").value
        self.device = self.declare_parameter("device", "").value
        self.yolo_image_size = int(self.declare_parameter("yolo_image_size", 640).value)
        self.yolo_confidence = float(self.declare_parameter("yolo_confidence", 0.5).value)
        self.image_rotate_180 = bool(self.declare_parameter("image_rotate_180", True).value)
        self.control_hz = float(self.declare_parameter("control_hz", 10.0).value)
        self.debug_image = bool(self.declare_parameter("debug_image", False).value)

        self.fusion = F.Fusion(self.params)
        self.lock = threading.Lock()
        self.scan = None
        self.scan_received_at = None
        self.image = None               # 최신 영상(YOLO가 가져감)
        self.image_seq = 0
        self.image_received_at = None
        self.image_stamp = None
        self.yolo = None                # 최신 YoloResult
        self.yolo_done = 0
        self.last_state = None
        self.last_state_pub = 0.0
        self.running = True
        self.failed = None
        self.exit_code = 0

        log = self.get_logger()
        import cv2
        log.info(f"python={sys.executable} cv2={cv2.__file__}")     # R9
        if detector is None:
            from podeamr.detector import Detector
            detector = Detector(self.model_path, self.device, self.yolo_image_size,
                                self.yolo_confidence, self.image_rotate_180)
        self.detector = detector
        log.info(f"YOLO model={getattr(detector, 'model_path', '?')} "
                 f"device={getattr(detector, 'device', '?')} names={getattr(detector, 'names', '?')}")

        self.cmd_pub = self.create_publisher(Twist, "cmd_vel_avoid", 10)
        self.state_pub = self.create_publisher(String, "avoidance/state", 10)
        self.obstacle_pub = self.create_publisher(Bool, "avoidance/obstacle_detected", 10)
        self.angle_pub = self.create_publisher(Float32, "avoidance/target_angle", 10)
        self.distance_pub = self.create_publisher(Float32, "avoidance/target_distance", 10)
        self.point_pub = self.create_publisher(PointStamped, "avoidance/target_point", 10)
        self.detections_pub = self.create_publisher(Detection3DArray, "vision/detections",
                                                    DETECTIONS_QOS)
        self.debug_pub = (self.create_publisher(Image, "avoidance/debug_image", 1)
                          if self.debug_image else None)
        self.create_subscription(LaserScan, "scan", self._on_scan, qos_profile_sensor_data)
        self.create_subscription(Image, "camera/image_raw", self._on_image, qos_profile_sensor_data)
        self.create_subscription(Bool, "avoidance/enable", self._on_enable, 10)
        self.timer = self.create_timer(1.0 / self.control_hz, self._on_timer)
        self.yolo_thread = threading.Thread(target=self._yolo_loop, daemon=True)
        self.yolo_thread.start()
        self.fps_t0, self.fps_n0 = time.monotonic(), 0
        log.info(f"avoid_node started: control_hz={self.control_hz} "
                 f"image_timeout={self.params.image_timeout} lidar_yaw_deg={self.params.lidar_yaw_deg}")

    # ---- 받기 ----
    def _on_scan(self, msg: LaserScan):
        scan = F.Scan(list(msg.ranges), msg.angle_min, msg.angle_increment, msg.range_min,
                      msg.range_max, stamp_to_s(msg.header.stamp), msg.header.frame_id)
        with self.lock:
            self.scan, self.scan_received_at = scan, time.monotonic()

    def _on_image(self, msg: Image):
        with self.lock:      # 최신 영상 하나만 들고 있다(밀린 영상은 버림, R3)
            self.image = msg
            self.image_seq += 1
            self.image_received_at = time.monotonic()
            self.image_stamp = stamp_to_s(msg.header.stamp)

    def _on_enable(self, msg: Bool):
        with self.lock:
            self.fusion.set_enabled(bool(msg.data))

    # ---- YOLO 스레드 (R3) ----
    def _yolo_loop(self):
        done_seq = 0
        while self.running:
            with self.lock:
                msg, seq = self.image, self.image_seq
            if msg is None or seq == done_seq:
                time.sleep(0.005)
                continue
            done_seq = seq
            try:
                frame = image_to_bgr(msg)
                width, boxes = self.detector.detect(frame)
                result = F.YoloResult(stamp_to_s(msg.header.stamp), F.boxes_from_xyxy(
                    [(b.x1, b.y1, b.x2, b.y2) for b in boxes], [b.confidence for b in boxes],
                    [b.class_name for b in boxes], width, self.params.camera_hfov_deg))
            # R7: 로그를 남기고 노드를 끝낸다
            except Exception as exc:   # noqa: BLE001
                self.failed = f"YOLO failed: {exc!r}"
                return
            with self.lock:
                self.yolo = result
                self.yolo_done += 1
            if self.debug_pub is not None:
                self._publish_debug(frame, boxes, msg)

    def _publish_debug(self, frame, boxes, msg):
        import cv2
        image = self.detector.prepare(frame).copy()
        for b in boxes:
            cv2.rectangle(image, (int(b.x1), int(b.y1)), (int(b.x2), int(b.y2)), (0, 255, 0), 2)
            cv2.putText(image, f"{b.class_name} {b.confidence:.2f}", (int(b.x1), int(b.y1) - 5),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
        out = Image()
        out.header = msg.header
        out.height, out.width = image.shape[:2]
        out.encoding, out.step = "bgr8", image.shape[1] * 3
        out.data = image.tobytes()
        self.debug_pub.publish(out)

    # ---- 판단 · 출력 타이머 (R4) ----
    def _on_timer(self):
        if self.exit_code:
            return
        if self.failed:
            self._fail(self.failed)
            return
        now = time.monotonic()
        try:
            with self.lock:
                out = self.fusion.step(now, self.scan, self.scan_received_at,
                                       self.image_received_at, self.yolo)
                image_stamp = self.yolo.stamp if self.yolo is not None else self.image_stamp
                n_done = self.yolo_done
            self.publish_output(out, image_stamp)
        except Exception as exc:   # noqa: BLE001
            self._fail(f"control failed: {exc!r}")
            return
        if now - self.fps_t0 >= YOLO_FPS_PERIOD_S:
            fps = (n_done - self.fps_n0) / (now - self.fps_t0)
            self.get_logger().info(f"YOLO fps={fps:.1f}")
            self.fps_t0, self.fps_n0 = now, n_done

    def publish_output(self, out: F.Output, image_stamp):
        """모든 발행이 여기 한 곳(R5). 바퀴 명령은 out.cmd가 있을 때(enable)만."""
        log = self.get_logger()
        for level, text in out.events:
            # rclpy는 한 줄에서 서로 다른 수준으로 부르면 ValueError를 낸다: 수준마다 다른 줄에서 부른다
            if level == "warn":
                log.warn(text)
            else:
                log.info(text)
        if out.cmd is not None:
            cmd = Twist()
            cmd.linear.x, cmd.angular.z = float(out.cmd[0]), float(out.cmd[1])
            self.cmd_pub.publish(cmd)
        now = time.monotonic()
        if out.state != self.last_state or now - self.last_state_pub >= STATE_PERIOD_S:
            self.state_pub.publish(String(data=out.state))
            self.last_state, self.last_state_pub = out.state, now
        self.obstacle_pub.publish(Bool(data=bool(out.obstacle_detected)))
        if out.invalid_distance:
            self.distance_pub.publish(Float32(data=0.0))      # 원본 publish_invalid_distance
        if out.target is not None:
            t = out.target
            self.angle_pub.publish(Float32(data=float(t.angle)))       # 라디안, 왼쪽 +(R2)
            self.distance_pub.publish(Float32(data=float(t.distance)))
            point = PointStamped()
            point.header.stamp = self.get_clock().now().to_msg()
            point.header.frame_id = t.frame_id
            point.point.x, point.point.y = float(t.lidar_x), float(t.lidar_y)
            self.point_pub.publish(point)
        self.detections_pub.publish(self._detections_msg(out.detections, image_stamp))

    def _detections_msg(self, detections, image_stamp) -> Detection3DArray:
        msg = Detection3DArray()
        if image_stamp is not None:
            msg.header.stamp.sec = int(math.floor(image_stamp))
            msg.header.stamp.nanosec = int(round((image_stamp - math.floor(image_stamp)) * 1e9)) % 1_000_000_000
        msg.header.frame_id = DETECTIONS_FRAME
        for d in detections:
            det = Detection3D()
            det.header = msg.header
            hyp = ObjectHypothesisWithPose()
            hyp.hypothesis.class_id = d.class_id
            hyp.hypothesis.score = float(d.score)
            det.results.append(hyp)
            det.bbox.center.position.x = float(d.x)
            det.bbox.center.position.y = float(d.y)
            msg.detections.append(det)
        return msg

    # ---- 오류 · 끝 (R7) ----
    def _fail(self, text):
        """R7: 로그를 남기고 ERROR를 한 번 낸 뒤 노드를 끝낸다(종료 코드 1).

        콜백 안에서 SystemExit를 던지면 실행기 작업 스레드만 끝나고 노드는 계속 돈다(S4에서 확인).
        그래서 종료 코드를 적고 컨텍스트를 내려 main의 spin이 빠져나오게 한다.
        """
        if self.exit_code:
            return
        self.exit_code = 1
        self.get_logger().error(text)
        try:
            self.state_pub.publish(String(data=F.ERROR))
        except Exception:   # noqa: BLE001
            pass
        self.running = False
        self.context.try_shutdown()

    def stop(self):
        """끝내기 전에 부른다: YOLO 스레드를 멈추고 기다린다. enable이면 원본처럼 (0, 0)을 한 번 낸다."""
        self.running = False
        self.yolo_thread.join(timeout=5.0)
        # 원본 934행: 끝날 때 정지. Ctrl+C면 rclpy가 컨텍스트를 먼저 내려 발행할 수 없다(받는 쪽도 아직 없음)
        if self.fusion.avoid_enabled and self.context.ok():
            self.cmd_pub.publish(Twist())


def main(args=None):
    rclpy.init(args=args)
    node = None
    executor = None
    code = 0
    try:
        node = AvoidNode()
        executor = MultiThreadedExecutor(num_threads=3)
        executor.add_node(node)
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    # R7: print 대신 로그, 종료 코드 1
    except Exception as exc:   # noqa: BLE001
        if node is not None:
            node.get_logger().error(f"avoid_node failed: {exc!r}")
        else:
            rclpy.logging.get_logger("avoid_node").error(f"avoid_node failed to start: {exc!r}")
        code = 1
    finally:
        if node is not None:
            code = code or node.exit_code
            node.stop()
        if executor is not None:
            executor.shutdown(timeout_sec=2.0)
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    sys.exit(code)


if __name__ == "__main__":
    main()
