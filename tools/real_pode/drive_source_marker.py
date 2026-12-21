#!/usr/bin/env python3
"""RViz 표시 (12-21): 로봇 위에 지금 바퀴를 쥔 소스를 글자로 띄운다.

    python3 tools/real_pode/drive_source_marker.py pode1     # rviz_pc.sh가 띄운다

- 받는 것: /<ns>/drive_source_state (선택기 drive_selector, contract LATCHED, std_msgs/String)
  값: STOP · NAV · AVOID · DOCK · PERSON_STOP
- 내는 것: /<ns>/drive_source_marker (visualization_msgs/Marker). 틀은 base_footprint라
  RViz가 로봇을 따라 그린다(로봇별 창은 /tf를 /<ns>/tf로 바꿔 띄운다).
- 3 s 넘게 소식이 없으면 회색 "NO STATE"로 바꾼다(선택기가 죽었거나 옛 코드).
"""
import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from visualization_msgs.msg import Marker

# 값 → (글자, RGB)
LOOK = {
    "NAV": ("NAV", (0.2, 0.9, 0.2)),
    "AVOID": ("AVOID", (1.0, 0.55, 0.0)),
    "DOCK": ("DOCK", (0.25, 0.55, 1.0)),
    "PERSON_STOP": ("PERSON STOP", (1.0, 0.15, 0.15)),
    "STOP": ("STOP", (0.85, 0.85, 0.85)),
}
STALE_S = 3.0


class DriveSourceMarker(Node):
    def __init__(self, ns):
        super().__init__("drive_source_marker", namespace=ns)
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.value, self.at = None, None
        self.create_subscription(String, f"/{ns}/drive_source_state", self._on_state, latched)
        self.pub = self.create_publisher(Marker, f"/{ns}/drive_source_marker", 10)
        self.create_timer(0.2, self._draw)
        self.get_logger().info(f"drive_source_marker: /{ns}/drive_source_state -> /{ns}/drive_source_marker")

    def _on_state(self, msg):
        self.value, self.at = msg.data, time.monotonic()
        self._draw()

    def _draw(self):
        if self.at is None or time.monotonic() - self.at > STALE_S:
            text, rgb = "NO STATE", (0.5, 0.5, 0.5)
        else:
            text, rgb = LOOK.get(self.value, (self.value, (1.0, 1.0, 1.0)))
        m = Marker()
        m.header.frame_id = "base_footprint"     # stamp 0 = 가장 최근 TF
        m.ns, m.id = "drive_source", 0
        m.type, m.action = Marker.TEXT_VIEW_FACING, Marker.ADD
        m.frame_locked = True
        m.pose.position.z = 0.30
        m.pose.orientation.w = 1.0
        m.scale.z = 0.12                          # 글자 높이(m). 시험장은 약 2.3 m × 1.3 m
        m.color.r, m.color.g, m.color.b = rgb
        m.color.a = 1.0
        m.text = text
        self.pub.publish(m)


def main():
    if len(sys.argv) < 2:
        print("usage: drive_source_marker.py pode1")
        sys.exit(2)
    rclpy.init()
    node = DriveSourceMarker(sys.argv[1])
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
