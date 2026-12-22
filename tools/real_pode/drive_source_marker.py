#!/usr/bin/env python3
"""RViz 상태 패널 (12-21): 지금 바퀴를 쥔 소스를 RViz 창 한쪽 패널에 큰 글씨로 띄운다.

    python3 tools/real_pode/drive_source_marker.py pode1     # rviz_pc.sh가 띄운다

- 받는 것: /<ns>/drive_source_state (선택기 drive_selector, contract LATCHED, std_msgs/String)
  값: STOP · NAV · AVOID · DOCK · PERSON_STOP
- 받는 것(12-21, AVOID_IMPL=dyn일 때만 있음): /<ns>/avoid_impl (dyn_switch, LATCHED) DYN · STATIC · NONE.
  AVOID인데 DYN이면 "AVOID · 사람 회피"(보라)로 따로 보인다. 없으면 지금처럼 AVOID(주황).
- 내는 것: /<ns>/drive_source_panel (sensor_msgs/Image, rgb8). 글씨를 PIL로 그린 그림이라
  RViz 기본 Image 표시로 보인다(추가 설치 없음). 지도 · 로봇 화면 위에는 겹치지 않는다.
  배경색: NAV 초록 · AVOID 주황 · 사람 회피(동적) 보라 · DOCK 파랑 · PERSON STOP 빨강 · STOP 회색.
  AVOID · DOCK · PERSON STOP은 둘째 줄에 그 상태로 지낸 시간.
- 3 s 넘게 소식이 없으면 어두운 회색 "NO STATE"(선택기가 죽었거나 옛 코드).
- 바뀔 때와 1 s마다 보낸다(PC 안에서만 오간다).
"""
import sys
import time

import rclpy
from rclpy.executors import ExternalShutdownException
from PIL import Image as Pil, ImageDraw, ImageFont
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Image
from std_msgs.msg import String

FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
FONT_KR = 1                      # ttc 안 순서: JP, KR, SC, TC, ...
W, H = 620, 150
# 값 → (첫 줄, 배경 RGB, 시간 줄을 띄울지)
LOOK = {
    "NAV": ("NAV · 주행", (34, 150, 70), False),
    "AVOID": ("AVOID · 장애물 회피", (230, 120, 0), True),
    "AVOID_DYN": ("AVOID · 사람 회피", (140, 60, 200), True),
    "DOCK": ("DOCK · 정밀 도킹", (40, 100, 220), True),
    "PERSON_STOP": ("PERSON STOP · 사람 정지", (210, 30, 40), True),
    "STOP": ("STOP · 정지", (110, 110, 110), False),
}
STALE_S = 3.0


def font(size):
    for index in (FONT_KR, 0):
        try:
            return ImageFont.truetype(FONT, size, index=index)
        except OSError:
            continue
    return ImageFont.load_default()


class DriveSourcePanel(Node):
    def __init__(self, ns):
        super().__init__("drive_source_marker", namespace=ns)
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.value, self.at, self.since = None, None, None
        self.impl = "NONE"
        self.big, self.small = font(44), font(32)
        self.create_subscription(String, f"/{ns}/drive_source_state", self._on_state, latched)
        self.create_subscription(String, f"/{ns}/avoid_impl", self._on_impl, latched)
        self.pub = self.create_publisher(Image, f"/{ns}/drive_source_panel", 10)
        self.create_timer(1.0, self._draw)
        self.get_logger().info(f"drive_source_marker: /{ns}/drive_source_state -> /{ns}/drive_source_panel")

    def _on_state(self, msg):
        now = time.monotonic()
        if msg.data != self.value:
            self.value, self.since = msg.data, now
            self.at = now
            self._draw()
        self.at = now

    def _on_impl(self, msg):
        if msg.data != self.impl:
            self.impl = msg.data
            self._draw()

    def _draw(self):
        now = time.monotonic()
        if self.at is None or now - self.at > STALE_S:
            title, rgb, timed = "NO STATE", (60, 60, 60), False
        else:
            key = "AVOID_DYN" if self.value == "AVOID" and self.impl == "DYN" else self.value
            title, rgb, timed = LOOK.get(key, (str(self.value), (80, 80, 80), False))
        img = Pil.new("RGB", (W, H), rgb)
        d = ImageDraw.Draw(img)
        y = 22 if timed else 46
        d.text((28, y), title, font=self.big, fill=(255, 255, 255))
        if timed and self.since is not None:
            d.text((30, y + 64), f"{now - self.since:.0f} s", font=self.small, fill=(255, 255, 255))
        msg = Image()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = "drive_source_panel"
        msg.height, msg.width, msg.encoding, msg.step = H, W, "rgb8", W * 3
        msg.data = img.tobytes()
        self.pub.publish(msg)


def main():
    if len(sys.argv) < 2:
        print("usage: drive_source_marker.py pode1")
        sys.exit(2)
    rclpy.init()
    node = DriveSourcePanel(sys.argv[1])
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
