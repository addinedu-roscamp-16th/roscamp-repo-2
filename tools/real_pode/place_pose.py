#!/usr/bin/env python3
"""손으로 대기 자리에 옮긴 Pode의 위치를 AMCL에 다시 넣고 맞았는지 본다(RQ-F5).

  source tools/real_pode/pc_env.sh
  python3 tools/real_pode/place_pose.py pode2 P-2

자리 좌표는 관제 지도(fleet_map_v7.yaml)에서 읽고 방향은 주차 방향(북쪽, 90도)이다.
initialpose를 보낸 뒤 AMCL을 몇 번 갱신해 amcl_pose가 3 cm · 5도 안이면 통과(종료 0), 아니면 1.
이동이 막혀 있고(락 풀림 · 격리 · 비상정지) 로봇이 서 있는 것을 사람이 확인한 뒤 쓴다.
"""
from __future__ import annotations

import argparse
import math
import sys
import time

PASS_M = 0.03
PASS_DEG = 5.0
NORTH = math.pi / 2
UPDATES = 8
UPDATE_GAP_S = 0.4
WAIT_S = 10.0
BUSY = ("MOVING", "DOCKING", "RECOVERING", "BLOCKED")


def slot_pose(name: str, layout: str = "v7") -> tuple[float, float, float]:
    from fleet_core.traffic.site import load_site
    site = load_site(layout)
    if name not in site.parking:
        raise SystemExit(f"{name}은 대기 자리가 아닙니다. 있는 자리: {', '.join(site.parking)}")
    x, y = site.node_pose(name)[:2]
    return float(x), float(y), NORTH


def judge(want, got) -> tuple[float, float, bool]:
    """(거리 m, 각도 차 도, 통과)."""
    away = math.dist(want[:2], got[:2])
    turn = abs(math.degrees(math.remainder(got[2] - want[2], math.tau)))
    return away, turn, away <= PASS_M and turn <= PASS_DEG


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ns", help="로봇 이름. 예: pode2")
    parser.add_argument("slot", help="대기 자리. 예: P-2")
    args = parser.parse_args(argv)
    ns = args.ns.strip("/")
    want = slot_pose(args.slot)

    import rclpy
    from fleet_interfaces.msg import RobotState
    from geometry_msgs.msg import PoseWithCovarianceStamped
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
    from std_srvs.srv import Empty
    rclpy.init()
    node = rclpy.create_node("place_pose")
    seen, states = [], []
    latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                         durability=DurabilityPolicy.TRANSIENT_LOCAL)
    node.create_subscription(PoseWithCovarianceStamped, f"/{ns}/amcl_pose", seen.append, latched)
    node.create_subscription(RobotState, f"/{ns}/state", states.append, qos_profile_sensor_data)
    pub = node.create_publisher(PoseWithCovarianceStamped, f"/{ns}/initialpose", 1)
    update = node.create_client(Empty, f"/{ns}/request_nomotion_update")

    def spin(done, limit):
        end = time.monotonic() + limit
        while time.monotonic() < end and not done():
            rclpy.spin_once(node, timeout_sec=0.05)
        return done()

    try:
        if not spin(lambda: states and pub.get_subscription_count() > 0
                    and update.service_is_ready(), WAIT_S):
            print(f"{ns}의 상태 보고나 AMCL을 {WAIT_S:.0f}초 안에 찾지 못했습니다.")
            return 1
        if states[-1].state in BUSY:
            print(f"{ns}이 움직이는 중입니다({states[-1].state}). 세운 뒤 다시 하세요.")
            return 1
        msg = PoseWithCovarianceStamped()
        msg.header.frame_id, msg.header.stamp = "map", node.get_clock().now().to_msg()
        msg.pose.pose.position.x, msg.pose.pose.position.y = want[:2]
        msg.pose.pose.orientation.z = math.sin(want[2] / 2)
        msg.pose.pose.orientation.w = math.cos(want[2] / 2)
        msg.pose.covariance[0] = msg.pose.covariance[7] = PASS_M ** 2
        msg.pose.covariance[35] = math.radians(PASS_DEG) ** 2
        pub.publish(msg)
        spin(lambda: False, 1.0)
        seen.clear()
        for _ in range(UPDATES):
            call = update.call_async(Empty.Request())
            spin(call.done, 2.0)
            spin(lambda: False, UPDATE_GAP_S)
        if not seen:
            print("위치를 넣은 뒤 amcl_pose가 오지 않았습니다. 라이다와 AMCL을 확인하세요.")
            return 1
        p = seen[-1].pose.pose
        q = p.orientation
        got = (p.position.x, p.position.y,
               math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z)))
        away, turn, ok = judge(want, got)
        print(f"{ns} {args.slot}: 넣은 값 ({want[0]:.3f}, {want[1]:.3f}, 90도),"
              f" AMCL ({got[0]:.3f}, {got[1]:.3f}, {math.degrees(got[2]):.1f}도)")
        print(f"차이 {away * 100:.1f} cm, {turn:.1f}도 → {'통과' if ok else '미통과'}"
              f" (기준 {PASS_M * 100:.0f} cm, {PASS_DEG:.0f}도)")
        return 0 if ok else 1
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    sys.exit(main())
