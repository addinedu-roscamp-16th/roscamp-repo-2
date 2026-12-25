"""추적 노드 track_node: 검출(`vision/detections`)을 물체마다 이어 자리 · 속도 · 2초 뒤 자리를 낸다.

로봇 이름 공간에서 하나씩 띄운다(이름은 모두 상대). 바퀴 명령은 내지 않는다. 기본 꺼짐:

    ros2 launch pode_vision vision.launch.py robot:=pode1 detector:=true tracks:=true

- 받음: `vision/detections`(Detection3DArray). 검출마다 자기 header의 시각(검출 노드가 스캔 시각을 넣음)과 틀로
  `odom` 틀에 옮긴다. 그래서 로봇이 움직인 만큼이 빠진 자리에서 속도를 잰다. 그 시각의 TF가 아직 없으면
  기다렸다가 다시 보고(노드 주기마다), `tf_timeout_s` 넘게 없으면 그 프레임은 버리고 센다.
- 냄: `vision/tracks`(std_msgs/String, JSON, `rate_hz`마다). 최신 map←odom TF로 map 틀에 돌려 낸다.
  그 TF가 없으면 `"frame": "odom"`, `"valid": false`. 형식은 README "추적 노드". 읽는 노드가 없는 기록용이라 contract에는 아직 없다.
계산은 `tracks.py`(출처 pinky_dynamic_v424.py, 그 파일 머리 참고).
"""

import json
import math
import sys
from dataclasses import fields

import rclpy
from pode_vision import matching as M
from pode_vision import tracks as T
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from rclpy.time import Time
from std_msgs.msg import String
from vision_msgs.msg import Detection3DArray

IN_QOS = QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE)       # 검출 노드 OUT_QOS와 같음
OUT_QOS = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT)   # contract STATE
LOST = (M.CAMERA_LOST, M.SCAN_LOST)
ROUNDED = ("x", "y", "vx", "vy", "speed", "x2", "y2", "age_s")
REPORT_PERIOD_S = 10.0


def seconds(stamp):
    return stamp.sec + stamp.nanosec * 1e-9


def planar(tf):
    """TransformStamped → (x, y, yaw)."""
    t, q = tf.transform.translation, tf.transform.rotation
    return t.x, t.y, math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def frames_of(msg):
    """한 메시지의 검출을 (스캔 시각, 틀)마다 [(종류, x, y)]로. 끊김 표시면 None.

    검출마다 자기 header를 쓰고, 시각이 비었으면 묶음 header(예전 검출 노드 · 팀 avoid_node)를 쓴다."""
    out = {}
    for d in msg.detections:
        if not d.results:
            continue
        kind = d.results[0].hypothesis.class_id
        if kind in LOST:
            return None
        h = d.header if (d.header.stamp.sec or d.header.stamp.nanosec) else msg.header
        frame = d.header.frame_id or msg.header.frame_id
        p = d.bbox.center.position
        if math.isfinite(p.x) and math.isfinite(p.y):
            out.setdefault((h.stamp.sec, h.stamp.nanosec, frame), []).append((kind, p.x, p.y))
    return out   # 빈 메시지는 빈 dict: 스캔 시각이 없으므로 추적에 넣지 않는다(오래된 추적은 snapshot이 버림)


class TrackNode(Node):
    def __init__(self, tf_buffer=None, **kwargs):
        super().__init__("track_node", **kwargs)

        def param(name, default):
            return self.declare_parameter(name, default).value

        self.params = T.TrackParams(**{f.name: param(f.name, f.default) for f in fields(T.TrackParams)})
        self.odom_frame = param("odom_frame", "odom")
        self.map_frame = param("map_frame", "map")
        self.tf_timeout_s = float(param("tf_timeout_s", 0.2))
        self.latency_max_s = float(param("latency_max_s", 2.0))
        rate_hz = float(param("rate_hz", 10.0))
        self.tracker = T.Tracker(self.params)
        self.pending = []           # TF를 기다리는 프레임 [(스캔 시각, 틀, 검출, 받은 때, 늦음)]
        self.newest = None          # 쓴 프레임 가운데 가장 늦은 스캔 시각(s, 로봇 시계)
        self.newest_at = None       # 그 프레임을 받은 때(이 노드의 ROS 시계, Gazebo면 시뮬 시각)
        self.newest_lag = 0.0       # 그 프레임이 스캔에서 받기까지 늦은 시간(s, 받은 때 - 스캔 시각, 0 아래는 0)
        self.off_at = None          # 창(-0.05 ~ latency_max_s) 밖이라 버린 프레임을 마지막으로 받은 때
        self.newest_off = False     # 마지막에 온 프레임이 그렇게 버린 것인가(그러면 snapshot valid false)
        self.received = None        # 마지막 검출 메시지를 받은 때(이 노드의 ROS 시계)
        self.lost = False           # 마지막 메시지가 camera_lost · scan_lost였나
        self.counts = {"frames": 0, "no_tf": 0, "old": 0, "clock_off": 0}
        if tf_buffer is None:
            from tf2_ros import Buffer, TransformListener
            tf_buffer = Buffer()
            self._listener = TransformListener(tf_buffer, self)
        self.tf = tf_buffer
        self.pub = self.create_publisher(String, "vision/tracks", OUT_QOS)
        self.create_subscription(Detection3DArray, "vision/detections", self.on_detections, IN_QOS)
        self.create_timer(1.0 / rate_hz, self.publish)
        self.create_timer(REPORT_PERIOD_S, self._report)

    def _pose(self, target, source, sec=0, nsec=0):
        try:
            return planar(self.tf.lookup_transform(target, source, Time(seconds=sec, nanoseconds=nsec)))
        except Exception:   # noqa: BLE001  tf2 예외 종류가 여럿이다
            return None

    def on_detections(self, msg):
        self.received = clock = self.clock()
        frames = frames_of(msg)
        self.lost = frames is None
        if self.lost:
            return   # 끊김: 추적을 바꾸지 않는다(오래되면 reset_gap_s로 버려진다)
        for (sec, nsec, frame), items in frames.items():
            lag = clock - (sec + nsec * 1e-9)
            # IR-42: PC와 로봇 시계는 chrony로 맞춘다. 늦음이 -0.05(출처 받는 규칙) ~ latency_max_s 밖이면
            # 늦게 온 프레임이거나 시계가 어긋난 것이다. 어느 쪽이든 추적에 넣지 않고(앞날 시각 하나가 뒤의
            # 정상 프레임을 묵은 것으로 만들지 않게), 정상 프레임이 다시 올 때까지 valid false로 낸다
            if not -0.05 <= lag <= self.latency_max_s:
                self.counts["clock_off"] += 1
                self.newest_off, self.off_at = True, self.received
                continue
            self.pending.append(((sec, nsec), frame, items, self.received, max(lag, 0.0)))
        self.pending.sort(key=lambda f: f[0])
        self._drain()

    def _drain(self):
        """기다리는 프레임을 스캔 시각 순서로 추적에 넣는다. TF가 아직 없으면 거기서 멈추고 다음에 다시 본다."""
        while self.pending:
            (sec, nsec), frame, items, at, lag = self.pending[0]
            stamp = sec + nsec * 1e-9
            if self.newest is not None and stamp <= self.newest:
                self.counts["old"] += 1
                self.pending.pop(0)
                continue
            pose = self._pose(self.odom_frame, frame, sec, nsec)
            if pose is None:
                if self.clock() - at <= self.tf_timeout_s:
                    return
                self.counts["no_tf"] += 1
                self.pending.pop(0)
                continue
            items = [(kind, *self._moved(pose, x, y)) for kind, x, y in items]
            self.pending.pop(0)
            self.tracker.update(stamp, items)
            self.newest, self.newest_at, self.newest_lag = stamp, at, lag
            if self.off_at is None or at >= self.off_at:   # TF를 기다리던 앞 프레임은 뒤에 온 나쁜 프레임을 덮지 않는다
                self.newest_off = False
            self.counts["frames"] += 1

    @staticmethod
    def _moved(pose, x, y):
        e = T.moved([{"x": x, "y": y, "x2": 0.0, "y2": 0.0, "vx": 0.0, "vy": 0.0}], *pose)[0]
        return e["x"], e["y"]

    def clock(self):
        """이 노드의 ROS 시계(s). 받은 뒤 지난 시간도 이것으로 재어 시뮬이 느리거나 멈춰도 맞게 한다."""
        return seconds(self.get_clock().now().to_msg())

    def now(self):
        """스캔 시계(로봇 시계)로 본 지금: 마지막 프레임의 스캔 시각 + 받기까지 늦음 + 받은 뒤 지난 시간.

        늦음은 받은 때 이 노드 시계 - 스캔 시각이다(IR-42: 두 시계는 chrony로 맞춘다). 그 값이 -0.05 ~
        latency_max_s 밖인 프레임은 쓰지 않고(clock_off로 셈), 그 뒤에는 snapshot이 valid false를 낸다."""
        if self.newest is None:
            return self.clock()
        return self.newest + self.newest_lag + (self.clock() - self.newest_at)

    def snapshot(self):
        self._drain()
        entries = self.tracker.snapshot(self.now())
        pose = self._pose(self.map_frame, self.odom_frame)
        alive = (self.received is not None and not self.lost and not self.newest_off
                 and self.clock() - self.received <= self.params.max_age_s)
        if pose is None:
            frame, valid = self.odom_frame, False
        else:
            frame, valid, entries = self.map_frame, alive, T.moved(entries, *pose)
        for e in entries:
            e["valid"] = bool(e["valid"] and valid)
            for k in ROUNDED:
                e[k] = round(e[k], 3)
        return {"stamp": self.newest, "frame": frame, "valid": valid, "tracks": entries}

    def publish(self):
        self.pub.publish(String(data=json.dumps(self.snapshot(), separators=(",", ":"))))

    def _report(self):
        c = self.counts
        self.get_logger().info(f"tracks: frames={c['frames']} no_tf={c['no_tf']} old={c['old']} "
                               f"clock_off={c['clock_off']} now={len(self.tracker.tracks)}")
        if c["no_tf"]:
            self.get_logger().warning(f"{c['no_tf']} frames had no {self.odom_frame} TF at scan time")
        self.counts = {k: 0 for k in c}


def main(args=None):
    rclpy.init(args=args)
    node, code = None, 0
    try:
        node = TrackNode()
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except Exception as exc:   # noqa: BLE001
        rclpy.logging.get_logger("track_node").error(f"track_node stopped: {exc!r}")
        code = 1
    finally:
        if node is not None:
            node.destroy_node()
        rclpy.try_shutdown()
    sys.exit(code)


if __name__ == "__main__":
    main()
