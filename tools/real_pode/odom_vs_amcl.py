#!/usr/bin/env python3
"""회피 중 odom과 AMCL 비교 (12-21): 회피 동안 AMCL 위치만 튀는지 RViz와 로그로 본다.

    python3 tools/real_pode/odom_vs_amcl.py pode1 --ros-args -r /tf:=/pode1/tf -r /tf_static:=/pode1/tf_static
    (rviz_pc.sh가 띄운다)

- 선택기 /<ns>/drive_source_state가 AVOID가 되는 순간을 출발점으로 잡는다.
  · 빨강 = odom만: 출발점의 지도 위치에 그 뒤 odom 이동량만 더한 길
  · 초록 = AMCL: 지도 기준 로봇 위치(TF map → base_footprint, AMCL 보정 포함)
  두 선이 갈라지면 그만큼 AMCL이 odom과 다르게 움직인 것이다.
- NAV나 DOCK으로 돌아오면 한 판이 끝나고 한 줄을 남긴다(터미널 + logs/odom_vs_amcl_<ns>_*.log):
  [ODOM VS AMCL] odom 0.42 m, amcl 1.31 m, 끝점 차이 0.89 m, 방향 차이 3.1°, 가장 컸던 차이 0.95 m
- 선은 다음 회피가 시작될 때 지우고 새로 그린다. /<ns>/odom_vs_amcl (MarkerArray, 틀 map)
- 12-22: 사람 회피(동적, /<ns>/avoid_impl이 DYN)면 색을 바꾼다: 분홍 = odom만, 보라 = AMCL
  (RViz 상태 패널의 "사람 회피" 보라와 같은 색). 로그 줄 앞에 [사람 회피] · [장애물 회피]를 붙인다.
"""
import math
import sys
import time
from pathlib import Path

import rclpy
from rclpy.executors import ExternalShutdownException
from geometry_msgs.msg import Point
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from rclpy.time import Time
from std_msgs.msg import String
from tf2_ros import Buffer, TransformListener
from visualization_msgs.msg import Marker, MarkerArray

LOGS = Path(__file__).resolve().parent / "logs"
STEP_M = 0.005          # 이보다 적게 움직이면 선에 점을 더하지 않는다
ENDS = ("NAV", "DOCK")  # 이 소스로 돌아오면 한 판 끝(중간의 STOP · PERSON_STOP은 이어 간다)
COLORS = {False: (("odom", (1.0, 0.2, 0.2)), ("amcl", (0.2, 0.9, 0.2))),    # 장애물 회피: 빨강 · 초록
          True: (("odom", (1.0, 0.45, 0.8)), ("amcl", (0.55, 0.24, 0.78)))}  # 12-22 사람 회피: 분홍 · 보라


def yaw_of(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def compose(a, b):
    """2D 자세 a 위에 b를 얹는다."""
    c, s = math.cos(a[2]), math.sin(a[2])
    return (a[0] + c * b[0] - s * b[1], a[1] + s * b[0] + c * b[1], a[2] + b[2])


def inverse(a):
    c, s = math.cos(a[2]), math.sin(a[2])
    return (-c * a[0] - s * a[1], s * a[0] - c * a[1], -a[2])


def wrap(a):
    return math.atan2(math.sin(a), math.cos(a))


def length(points):
    return sum(math.dist(p[:2], q[:2]) for p, q in zip(points, points[1:]))


class OdomVsAmcl(Node):
    def __init__(self, ns):
        super().__init__("odom_vs_amcl", namespace=ns)
        self.ns = ns
        self.tf = Buffer()
        TransformListener(self.tf, self)     # /tf · /tf_static은 띄울 때 /<ns>/tf로 바꾼다
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(String, f"/{ns}/drive_source_state", self._on_source, latched)
        self.create_subscription(Odometry, f"/{ns}/odom", self._on_odom, qos_profile_sensor_data)
        # 12-22 dyn_switch(AVOID_IMPL=dyn)가 낼 때만 있다. 없으면 늘 장애물 회피 색
        self.create_subscription(String, f"/{ns}/avoid_impl", self._on_impl, latched)
        self.impl = "NONE"
        self.pub = self.create_publisher(MarkerArray, f"/{ns}/odom_vs_amcl", 10)
        self.odom = None                     # 최근 odom 자세 (x, y, yaw)
        self.source = None
        self.run = None                      # 진행 중인 한 판
        self.last = None                     # 마지막으로 끝난 판(선을 계속 보여 줌)
        LOGS.mkdir(exist_ok=True)
        self.log_path = LOGS / f"odom_vs_amcl_{ns}_{time.strftime('%H%M%S')}.log"
        self.create_timer(0.1, self._tick)
        self.get_logger().info(f"odom_vs_amcl: {ns}, log {self.log_path}")

    # ---- 입력 ----
    def _on_odom(self, msg):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        self.odom = (p.x, p.y, yaw_of(q))

    def _on_impl(self, msg):
        self.impl = msg.data
        if self.run is not None and msg.data == "DYN":
            self.run["person"] = True        # 회피 도중 DYN으로 알려 와도 사람 회피로 본다

    def _map_pose(self):
        try:
            t = self.tf.lookup_transform("map", "base_footprint", Time())
        except Exception:  # noqa: BLE001 - TF가 아직 없으면 다음 박자에 다시
            return None
        tr, q = t.transform.translation, t.transform.rotation
        return (tr.x, tr.y, yaw_of(q))

    def _on_source(self, msg):
        before, self.source = self.source, msg.data
        if self.source == before:
            return
        if self.source == "AVOID" and self.run is None:
            self._start()
        elif self.source in ENDS and self.run is not None:
            self._finish()

    # ---- 한 판 ----
    def _start(self):
        here = self._map_pose()
        if here is None or self.odom is None:
            self.get_logger().warn("AVOID started but map TF or odom is missing: not compared")
            return
        self.run = {"anchor_map": here, "anchor_odom": self.odom, "odom": [here], "amcl": [here],
                    "max_gap": 0.0, "since": time.monotonic(), "person": self.impl == "DYN"}
        self.last = None
        self.get_logger().info(f"[ODOM VS AMCL] start at map ({here[0]:.3f}, {here[1]:.3f}, "
                               f"{math.degrees(here[2]):.1f} deg)")

    def _finish(self):
        r, self.run = self.run, None
        self._sample(r)
        o, a = r["odom"][-1], r["amcl"][-1]
        kind = "[사람 회피]" if r.get("person") else "[장애물 회피]"
        line = (f"[ODOM VS AMCL] {kind} {time.strftime('%H:%M:%S')} {time.monotonic() - r['since']:.0f} s, "
                f"odom {length(r['odom']):.2f} m, amcl {length(r['amcl']):.2f} m, "
                f"끝점 차이 {math.dist(o[:2], a[:2]):.2f} m, "
                f"방향 차이 {math.degrees(wrap(a[2] - o[2])):.1f}°, 가장 컸던 차이 {r['max_gap']:.2f} m")
        self.get_logger().info(line)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        self.last = r

    def _sample(self, r):
        here = self._map_pose()
        if here is None or self.odom is None:
            return
        moved = compose(inverse(r["anchor_odom"]), self.odom)   # 출발 뒤 odom 이동량(로봇 기준)
        by_odom = compose(r["anchor_map"], moved)
        for key, pose in (("odom", by_odom), ("amcl", here)):
            if math.dist(pose[:2], r[key][-1][:2]) >= STEP_M:
                r[key].append(pose)
        r["max_gap"] = max(r["max_gap"], math.dist(by_odom[:2], here[:2]))

    # ---- 그리기 ----
    def _tick(self):
        if self.run is not None:
            self._sample(self.run)
        r = self.run or self.last
        out = MarkerArray()
        if r is None:
            clear = Marker()
            clear.action = Marker.DELETEALL
            out.markers.append(clear)
        else:
            for i, (key, rgb) in enumerate(COLORS[bool(r.get("person"))]):
                m = Marker()
                m.header.frame_id = "map"
                m.ns, m.id = "odom_vs_amcl", i
                m.type, m.action = Marker.LINE_STRIP, Marker.ADD
                m.pose.orientation.w = 1.0
                m.scale.x = 0.012
                m.color.r, m.color.g, m.color.b = rgb
                m.color.a = 1.0
                m.points = [Point(x=p[0], y=p[1], z=0.02) for p in r[key]]
                if len(m.points) == 1:
                    m.points.append(m.points[0])
                out.markers.append(m)
        self.pub.publish(out)


def main():
    if len(sys.argv) < 2 or sys.argv[1].startswith("-"):
        print("usage: odom_vs_amcl.py pode1 --ros-args -r /tf:=/pode1/tf -r /tf_static:=/pode1/tf_static")
        sys.exit(2)
    rclpy.init(args=sys.argv)
    node = OdomVsAmcl(sys.argv[1])
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node.run is not None:
            node._finish()           # 회피 도중 내리면 그때까지를 남긴다
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
