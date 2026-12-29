# ---- 시작 자리 확인(G11)의 ROS 쪽: 스캔 · AMCL 지도, 라이다 장착 위치, initialpose 보내기 ----
# 판단은 loc_trust.StartCheck가 한다. loc_trust:=false면 이 파일은 쓰이지 않는다.
from __future__ import annotations

import math
import threading
import time

from geometry_msgs.msg import PoseWithCovarianceStamped
from nav_msgs.msg import OccupancyGrid
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import LaserScan
from tf2_ros import TransformException

from pode_fsm.geometry import quaternion_yaw, yaw_quaternion
from pode_fsm.loc_trust import (
    InitialPose,
    StartCheck,
    TrustParams,
    WallMap,
    beams_from_scan,
    parse_slots,
)

V7_SLOTS = "P-1:0.12,0.10,90;P-2:0.38,0.10,90;P-3:0.64,0.10,90"
# 다시 놓을 때 AMCL에 주는 불확실성: 자리 오차 3 cm, 방향 5도
REINIT_XY_VAR = 0.03 ** 2
REINIT_YAW_VAR = math.radians(5.0) ** 2
SCAN_FRESH_S = 1.0  # 이보다 오래된 스캔은 쓰지 않는다(라이다가 멈춘 뒤 옮겨졌을 수 있다)


# ---- 파라미터: loc_trust가 false면 None ----
def declare_loc_trust(node):
    d = TrustParams()
    declare = node.declare_parameter
    declare("loc_trust", True)
    declare("loc_trust_recover", True)
    declare("loc_trust_slots", V7_SLOTS)
    declare("loc_trust_scan_topic", "scan")
    declare("loc_trust_map_topic", "map_fine")  # AMCL이 읽는 지도
    declare("loc_trust_initialpose_topic", "initialpose")
    floats = ("hit_m", "near_min_m", "use_max_m", "peer_clear_m", "threshold", "margin",
              "slot_busy_m", "settle_s", "recheck_s")
    for name in floats:
        declare(f"loc_trust_{name}", float(getattr(d, name)))
    declare("loc_trust_max_recoveries", int(d.max_recoveries))
    get = node.get_parameter
    if not get("loc_trust").value:
        return None
    params = TrustParams(**{name: float(get(f"loc_trust_{name}").value) for name in floats},
                         max_recoveries=int(get("loc_trust_max_recoveries").value))
    return {"params": params, "slots": parse_slots(get("loc_trust_slots").value),
            "recover": bool(get("loc_trust_recover").value),
            "scan_topic": get("loc_trust_scan_topic").value,
            "map_topic": get("loc_trust_map_topic").value,
            "initialpose_topic": get("loc_trust_initialpose_topic").value}


class StartWatch:
    def __init__(self, node, tf, base_frame: str, map_frame: str, cfg: dict, group):
        self._node = node
        self._tf = tf
        self._base_frame = base_frame
        self._map_frame = map_frame
        self.p: TrustParams = cfg["params"]
        self.check = StartCheck(self.p, cfg["slots"], cfg["recover"])
        self._guard = threading.Lock()
        self._running = threading.Lock()  # 타이머가 겹쳐 불러도 한 번에 하나만 잰다
        self._scan: tuple[LaserScan, float] | None = None  # (스캔, 받은 시각 monotonic)
        self._map: WallMap | None = None
        self._mount = None
        self._scan_sub = node.create_subscription(LaserScan, cfg["scan_topic"], self._on_scan,
                                                  qos_profile_sensor_data, callback_group=group)
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._map_sub = node.create_subscription(OccupancyGrid, cfg["map_topic"], self._on_map,
                                                 latched, callback_group=group)
        self._pub = node.create_publisher(PoseWithCovarianceStamped, cfg["initialpose_topic"], 1)
        slots = ", ".join(f"{s.name}({s.x:.2f}, {s.y:.2f})" for s in cfg["slots"])
        node.get_logger().info(
            f"start pose check on: stays LOCALIZING until the scan matches the map "
            f"(threshold {self.p.threshold:.2f}, recover {cfg['recover']}, slots {slots})")

    def _on_scan(self, msg: LaserScan) -> None:
        # 측정 시각도 본다: 늦게 도착한 옛 스캔은 받은 시각만으로는 새것처럼 보인다
        age = (self._node.get_clock().now() - Time.from_msg(msg.header.stamp)).nanoseconds * 1e-9
        if age > SCAN_FRESH_S:
            return
        with self._guard:
            self._scan = (msg, time.monotonic())

    def _on_map(self, msg: OccupancyGrid) -> None:
        info = msg.info
        q = info.origin.orientation
        if abs(quaternion_yaw(q.x, q.y, q.z, q.w)) > 1e-6:
            self._node.get_logger().error("start pose check: a rotated map origin is not"
                                          " supported, the robot stays LOCALIZING")
            return
        walls = WallMap.from_occupancy(info.width, info.height, info.resolution,
                                       info.origin.position.x, info.origin.position.y, msg.data)
        with self._guard:
            self._map = walls

    def _mount_pose(self, frame: str):
        if self._mount is None:
            try:
                tf = self._tf.lookup_transform(self._base_frame, frame, Time())
            except TransformException:
                return None
            q, t = tf.transform.rotation, tf.transform.translation
            self._mount = (t.x, t.y, quaternion_yaw(q.x, q.y, q.z, q.w))
        return self._mount

    # ---- 한 번 재기(잠금 밖에서 부른다: 복구 후보를 고르면 1 s 가까이 걸린다) ----
    def step(self, now: float, base, peers) -> list:
        if not self._running.acquire(blocking=False):
            return []
        try:
            return self._step(now, base, peers)
        finally:
            self._running.release()

    def _step(self, now: float, base, peers) -> list:
        with self._guard:
            got, walls = self._scan, self._map
        scan = got[0] if got is not None and now - got[1] <= SCAN_FRESH_S else None
        beams = mount = None
        if scan is not None:
            mount = self._mount_pose(scan.header.frame_id)
            beams = beams_from_scan(scan.ranges, scan.angle_min, scan.angle_increment,
                                    scan.range_min, scan.range_max, self.p)
        out = self.check.step(now, base, beams, walls, mount, peers)
        for item in out:
            if isinstance(item, InitialPose):
                # 다음 재기보다 먼저 보내고, 기다림은 보낸 뒤부터 센다
                self._send_initial_pose(item.x, item.y, item.yaw)
                self.check.reinit_sent(time.monotonic())
        if not self.check.hold and self._scan_sub is not None:
            # 다 믿었으면 스캔 · 지도 구독을 끊는다(주 실행기를 덜 깨운다)
            self._node.destroy_subscription(self._scan_sub)
            self._node.destroy_subscription(self._map_sub)
            self._scan_sub = self._map_sub = None
            with self._guard:
                self._scan = self._map = None
        return out

    def _send_initial_pose(self, x: float, y: float, yaw: float) -> None:
        msg = PoseWithCovarianceStamped()
        msg.header.frame_id = self._map_frame
        msg.header.stamp = self._node.get_clock().now().to_msg()
        msg.pose.pose.position.x, msg.pose.pose.position.y = float(x), float(y)
        qx, qy, qz, qw = yaw_quaternion(yaw)
        o = msg.pose.pose.orientation
        o.x, o.y, o.z, o.w = qx, qy, qz, qw
        cov = [0.0] * 36
        cov[0] = cov[7] = REINIT_XY_VAR
        cov[35] = REINIT_YAW_VAR
        msg.pose.covariance = cov
        self._pub.publish(msg)
