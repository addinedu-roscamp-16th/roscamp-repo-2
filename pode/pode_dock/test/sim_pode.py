"""닫힌 고리 가짜 로봇 (시험 도구, 설치하지 않음, 실물 아님).

cmd_vel을 받아 자세를 적분하고(미끄럼 · 지연 없음) odom을 낸다. 그 자세에서 카메라가 볼 마커를
합성 영상(test_aruco.render)으로 그려 camera/image_raw(bgr8) · camera/camera_info로 낸다.
영상 header.stamp는 camera_rx처럼 "낸 시각(노드 시계)"이다.

좌표 약속은 conftest.Sim과 같다: 카메라 x = 로봇 기준 왼쪽(카메라가 거꾸로 달린 실물과 같음),
z = 앞, 마커 heading h = 로봇 yaw - (마커 면 방향 + π).

혼자 띄울 때(CLI 시험, 반드시 격리된 도메인에서):
    ROS_DOMAIN_ID=87 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
      python3 test/sim_pode.py --robot pode1 --marker-id 3 --forward 0.25 \
        --heading-deg 5 --left 0.02
"""
from __future__ import annotations

import argparse
import math
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rclpy  # noqa: E402
from geometry_msgs.msg import Twist  # noqa: E402
from nav_msgs.msg import Odometry  # noqa: E402
from pode_dock.geometry import wrap  # noqa: E402
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.qos import qos_profile_sensor_data  # noqa: E402
from sensor_msgs.msg import CameraInfo, Image  # noqa: E402
from test_aruco import SIZE, K, render  # noqa: E402

FOV = math.radians(35)
MIN_FORWARD = 0.06          # 이보다 가까우면 그리지 않음(실물 카메라도 초점 · 화각 밖)
MAX_HEADING = math.radians(60)


class Marker:
    def __init__(self, marker_id, x, y, facing_yaw):
        """facing_yaw: 마커 면이 바라보는 방향."""
        self.id, self.x, self.y, self.facing = marker_id, x, y, facing_yaw


def facing_marker(marker_id, forward, heading_deg=0.0, left_offset=0.0):
    """conftest.facing_marker와 같다: 마커(원점, 면은 -x 방향)를 보는 로봇 자세."""
    marker = Marker(marker_id, 0.0, 0.0, math.pi)
    yaw = math.radians(heading_deg)
    return marker, -forward * math.cos(yaw), -forward * math.sin(yaw) + left_offset, yaw


def image_msg(array, stamp, frame_id="camera_optical_frame"):
    msg = Image()
    msg.header.stamp = stamp
    msg.header.frame_id = frame_id
    msg.height, msg.width = array.shape[:2]
    msg.encoding = "bgr8"
    msg.step = msg.width * 3
    msg.data = array.tobytes()
    return msg


def info_msg(stamp, frame_id="camera_optical_frame"):
    msg = CameraInfo()
    msg.header.stamp = stamp
    msg.header.frame_id = frame_id
    msg.width, msg.height = SIZE
    msg.distortion_model = "plumb_bob"
    msg.d = [0.0] * 5
    msg.k = [float(v) for v in K.ravel()]
    return msg


class SimPode(Node):
    def __init__(self, markers, x=0.0, y=0.0, yaw=0.0, physics_hz=50.0, image_hz=15.0, **kwargs):
        super().__init__("sim_pode", **kwargs)
        self.markers = list(markers)
        self._lock = threading.Lock()
        self.x, self.y, self.yaw = x, y, yaw
        self.v = self.w = 0.0
        self.cmds: list[tuple[float, float, float]] = []   # (받은 시각, v, w)
        self.min_forward = math.inf
        self._last = time.monotonic()
        self.create_subscription(Twist, "cmd_vel", self._on_cmd, 10)
        self._odom_pub = self.create_publisher(Odometry, "odom", qos_profile_sensor_data)
        self._image_pub = self.create_publisher(Image, "camera/image_raw", qos_profile_sensor_data)
        self._info_pub = self.create_publisher(CameraInfo, "camera/camera_info",
                                               qos_profile_sensor_data)
        self.create_timer(1.0 / physics_hz, self._physics,
                          callback_group=MutuallyExclusiveCallbackGroup())
        self.create_timer(1.0 / image_hz, self._camera,
                          callback_group=MutuallyExclusiveCallbackGroup())

    def _on_cmd(self, msg: Twist) -> None:
        with self._lock:
            self.v, self.w = msg.linear.x, msg.angular.z
            self.cmds.append((time.monotonic(), self.v, self.w))

    def _physics(self) -> None:
        t = time.monotonic()
        with self._lock:
            dt, self._last = t - self._last, t
            self.x += self.v * math.cos(self.yaw) * dt
            self.y += self.v * math.sin(self.yaw) * dt
            self.yaw = wrap(self.yaw + self.w * dt)
            x, y, yaw, v, w = self.x, self.y, self.yaw, self.v, self.w
        msg = Odometry()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = "odom"
        msg.child_frame_id = "base_footprint"
        msg.pose.pose.position.x, msg.pose.pose.position.y = x, y
        msg.pose.pose.orientation.z = math.sin(yaw / 2)
        msg.pose.pose.orientation.w = math.cos(yaw / 2)
        msg.twist.twist.linear.x, msg.twist.twist.angular.z = v, w
        self._odom_pub.publish(msg)

    def visible(self):
        """지금 자세에서 보이는 마커: [(id, 카메라 x, y, z, render yaw)]."""
        with self._lock:
            x, y, yaw = self.x, self.y, self.yaw
        out = []
        for m in self.markers:
            dx, dy = m.x - x, m.y - y
            fwd = math.cos(yaw) * dx + math.sin(yaw) * dy
            left = -math.sin(yaw) * dx + math.cos(yaw) * dy
            h = wrap(yaw - (m.facing + math.pi))
            if fwd >= MIN_FORWARD and abs(math.atan2(left, fwd)) < FOV and abs(h) < MAX_HEADING:
                out.append((m.id, left, 0.0, fwd, -h))
                self.min_forward = min(self.min_forward, fwd)
        return out

    def _camera(self) -> None:
        image = render(self.visible())
        stamp = self.get_clock().now().to_msg()
        self._info_pub.publish(info_msg(stamp))
        self._image_pub.publish(image_msg(image, stamp))

    def forward_to(self, marker_id):
        m = next(m for m in self.markers if m.id == marker_id)
        with self._lock:
            dx, dy, yaw = m.x - self.x, m.y - self.y, self.yaw
        return math.cos(yaw) * dx + math.sin(yaw) * dy

    def pose(self):
        with self._lock:
            return self.x, self.y, self.yaw


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--robot", default="pode1")
    ap.add_argument("--marker-id", type=int, default=3)
    ap.add_argument("--forward", type=float, default=0.25)
    ap.add_argument("--heading-deg", type=float, default=0.0)
    ap.add_argument("--left", type=float, default=0.0)
    args = ap.parse_args()
    rclpy.init()
    marker, x, y, yaw = facing_marker(args.marker_id, args.forward, args.heading_deg, args.left)
    node = SimPode([marker], x, y, yaw, namespace=args.robot)
    node.get_logger().warn("FAKE robot (not real): integrates cmd_vel, publishes odom and"
                           " synthetic camera images")
    try:
        rclpy.spin(node, executor=rclpy.executors.MultiThreadedExecutor())
    except KeyboardInterrupt:
        pass
    finally:
        x, y, yaw = node.pose()
        print(f"sim_pode end pose x={x:+.4f} y={y:+.4f} yaw={math.degrees(yaw):+.2f}deg "
              f"forward_to_marker={node.forward_to(args.marker_id):.4f}m "
              f"cmd_vel received={len(node.cmds)}", flush=True)
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
