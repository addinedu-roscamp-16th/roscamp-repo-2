import sys
import math
import time
import os
import threading
import json
from nav_msgs.msg import Odometry, OccupancyGrid
from rclpy.signals import SignalHandlerOptions
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.executors import MultiThreadedExecutor

# ==========================================
# 1. GStreamer 지원 시스템 OpenCV 로드
# ==========================================

sys.path.insert(0, '/usr/lib/python3/dist-packages')
import cv2
import numpy as np
sys.path.remove('/usr/lib/python3/dist-packages')

# ==========================================
# 2. 가상환경 패키지 로드
# ==========================================

import rclpy

from rclpy.node import Node
from std_msgs.msg import Float32, String
from fleet_interfaces.msg import AvoidanceCandidate, AvoidanceState
from fleet_interfaces.srv import SetAvoidance
from sensor_msgs.msg import LaserScan
from sensor_msgs.msg import Image
from geometry_msgs.msg import PointStamped, Twist
from rclpy.qos import qos_profile_sensor_data
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
from rclpy.time import Time
from tf2_ros import Buffer, TransformListener, TransformException
from pode_avoidance.local_feasibility import local_route_exists, signed_footprint_distance


# ==========================================
# 3. 설정
# ==========================================

PORT = 4002
CAMERA_HFOV_DEG = 62.0
#MODEL_PATH = "/home/ane/pinky_pro/amr/runs/yolo11n_person_amr_cart/weights/best.pt"
MODEL_PATH = None  # Gazebo LiDAR 시연: YOLO 모델을 로드하지 않음
CAMERA_SOURCE = 'none'
CAMERA_TOPIC = os.getenv('AMR_CAMERA_TOPIC', '/camera/image_raw')
SHOW_IMAGE = os.getenv('AMR_SHOW_IMAGE', '1') == '1'

YOLO_IMAGE_SIZE = 640
YOLO_CONFIDENCE = 0.5

# 카메라가 실제로 보는 전방 영역만 LiDAR 후보로 사용
CAMERA_HALF_FOV_DEG = CAMERA_HFOV_DEG / 2.0

# LiDAR 군집화 설정
CLUSTER_DISTANCE_THRESHOLD = 0.15  # 인접 포인트 간 거리 차이(m)
CLUSTER_MIN_POINTS = 2
CLUSTER_MAX_GAP_DEG = 1.5          # 군집 내 인접 측정점의 최대 각도 간격

# YOLO와 LiDAR 장애물 방향 매칭 시 Bounding Box 바깥 허용 각도
YOLO_MATCH_MARGIN_DEG = 3.0

# 센서 데이터 유효시간
DETECTION_TIMEOUT = 1.0
SCAN_TIMEOUT = 1.0

# 시간적 안정화 설정
EMA_ALPHA = 0.3

# 타깃 연속성 유지 설정
TRACKING_ANGLE_THRESHOLD_DEG = 8.0
TRACKING_DISTANCE_THRESHOLD = 0.30

# 새로운 장애물이 기존 타깃보다 충분히 가까우면 타깃 변경
TARGET_SWITCH_DISTANCE_MARGIN = 0.07

# 장애물 회피 설정
LINEAR_SPEED = 0.05
AVOID_ANGULAR_SPEED = 0.35
AVOID_DISTANCE = 0.15       # LiDAR에서 측정한 장애물 거리(m), 원본 회피 코드 기준
HANDOFF_DISTANCE = 0.25     # Nav2가 먼저 정지하기 전에 속도 소유권을 넘기는 거리
RELEASE_DISTANCE = 0.20    # 이 거리 이상이면 회피 종료

# 사람 정지 거리 (m)
PERSON_STOP_DISTANCE = 0.20

# The exact asymmetric footprint is shared with the local feasibility check.
ROBOT_WIDTH = 0.11
ROBOT_LENGTH = 0.12
SAFETY_MARGIN = 0.001
EARLY_CLEARANCE = 0.015
HARD_MARGIN = 0.0035
ESCAPE_SPEED = 0.015
RECOVERY_OPTIONS = (0.05, 0.04, 0.03, 0.02, 0.01)
BRAKE_ALLOWANCE = 0.01
LIDAR_X = -0.017  # verify TF on each robot
LIDAR_Y = 0.0
LOOKAHEAD = 0.25
FORWARD_LOOKAHEAD = 0.05
ANGLE_STEP = 5
CANDIDATE_DISTANCES = (0.25, 0.15, 0.10, 0.05)
MAX_REPLAN = 3
REPLAN_WAIT = 0.5
MAX_TURN_DEG = 90
AVOID_TIMEOUT = 120.0
NO_PROGRESS_TIMEOUT = 8.0
PROGRESS_DISTANCE = 0.01
PROGRESS_ANGLE = math.radians(2.0)
REVISIT_DISTANCE = 0.025
REVISIT_ANGLE = math.radians(10.0)
ODOM_TIMEOUT = 0.3
CONTROL_TIMEOUT = 0.3
TURN_TOL = math.radians(0.5)
RECOVERY_DISTANCE = 0.05
RECOVERY_SPEED = 0.025
MAX_RECOVERY = 2
MAX_TOTAL_PLANS = 20
LOOKAHEAD_TOP_K = 8
EXPANDED_TOP_K = 24
MICRO_DISTANCES = (0.03, 0.02)
MICRO_ARC_ANGLES = (5, 10)
ARC_ENABLED = os.getenv('AMR_ENABLE_ARC', '1') == '1'
ARC_RADII = (0.10, 0.15, 0.20, 0.30)
ARC_ANGLES = (15, 30, 45, 60)
ARC_SPEED = 0.03
ARC_POSITION_TOL = 0.008
ARC_YAW_TOL = math.radians(3)
ARC_BONUS = 0.015
NEXT_ANGLES = (0, -15, 15, -30, 30, -45, 45, -60, 60, -90, 90)
NEXT_DISTANCES = (0.10, 0.05)
ALIGN_TOL = math.radians(3)
DIST_TOL = 0.005
DRY_RUN = os.getenv('AMR_ENABLE_MOTION', '0') != '1'
SCAN_TOPIC = os.getenv('AMR_SCAN_TOPIC', 'scan')
ODOM_TOPIC = os.getenv('AMR_ODOM_TOPIC', 'odom')
CMD_TOPIC = os.getenv('AMR_CMD_TOPIC', 'cmd_vel_avoid')
if not DRY_RUN:
    if CMD_TOPIC.strip('/') == 'cmd_vel' or CMD_TOPIC.endswith('/cmd_vel'):
        raise RuntimeError('direct cmd_vel output is forbidden; use selector input')
    if os.getenv('AMR_EXTERNAL_SELECTOR_READY') != 'true':
        raise RuntimeError('motion requires independently verified external selector')
MAP_FILTER = os.getenv('AMR_MAP_FILTER', '1') == '1'
MAP_TOPIC = os.getenv('AMR_MAP_TOPIC', 'map')
MAP_MATCH_M = float(os.getenv('AMR_MAP_MATCH_M', '0.06'))
MAP_MATCH_RATIO = 0.7
MAP_PROTRUSION_M = float(os.getenv('AMR_MAP_PROTRUSION_M', '0.035'))
MAP_PROTRUSION_BEAMS = 3
MAP_CONFIRM_SCANS = 3
LIDAR_NEAR_LIMIT_M = 0.03
LOCAL_CLEARANCE_M = 0.015
LOCAL_LATERAL_M = float(os.getenv('AMR_MAX_LATERAL_M', '0.10'))
LOCAL_FORWARD_M = float(os.getenv('AMR_MAX_FORWARD_M', '0.65'))
LOCAL_PATH_M = float(os.getenv('AMR_MAX_PATH_M', '0.80'))
# Only for the isolated one_pode scene. A real fleet zone grant must replace this.
DEMO_ZONE_APPROVED = os.getenv('AMR_DEMO_ZONE_APPROVED', '0') == '1'
ACTIVE_AVOID_STATES = frozenset((
    'REPLAN', 'AVOID_TURN', 'AVOID_PASS', 'AVOID_ARC', 'ALIGN', 'RECOVERY'))

print("OpenCV:", cv2.__version__)
print("LiDAR-only avoidance")


def normalize_angle(angle):
    """각도를 [-pi, pi] 범위로 정규화."""
    return math.atan2(math.sin(angle), math.cos(angle))


def robot_to_lidar_angle(robot_angle):
    """
    로봇 기준 각도 -> LiDAR 원본 각도.
    """
    return normalize_angle(-robot_angle - math.pi)


def lidar_to_robot_angle(lidar_angle):
    """LiDAR 원본 각도 -> 로봇 기준 각도.
    전방 0도, 오른쪽(시계 방향) 양수, 왼쪽 음수.
    """
    return normalize_angle(-(lidar_angle + math.pi))


def camera_x_to_angle(x_pixel, image_width):
    """영상의 x 픽셀 위치를 카메라 중심 기준 각도로 변환."""
    normalized_x = (2.0 * x_pixel / image_width) - 1.0
    return math.degrees(
        math.atan(
            normalized_x * math.tan(math.radians(CAMERA_HFOV_DEG / 2.0))
        )
    )


class SensorFusion(Node):

    def __init__(self):
        super().__init__('sensor_fusion')

        # ==================================
        # 센서 데이터
        # ==================================

        self.scan_data = None
        self.last_scan_time = 0.0
        self.target_valid = False

        # EMA 필터 상태
        self.filtered_angle = None
        self.filtered_distance = None

        # 타깃 추적 상태
        self.previous_target_angle = None
        self.previous_target_distance = None

        # 사람 정지
        self.person_stop_active = False

        # ==================================
        # ROS 2 구독
        # ==================================

        # Map raycasting can take longer than a scan period. Receive fresh
        # scans and odometry while the control timer examines a snapshot.
        self.sensor_group = MutuallyExclusiveCallbackGroup()
        self.scan_sub = self.create_subscription(
            LaserScan,
            SCAN_TOPIC,
            self.scan_callback,
            qos_profile_sensor_data,
            callback_group=self.sensor_group,
        )

        # ==================================
        # ROS 2 발행
        # 기존 토픽 이름을 유지해 기존 구독 코드와의 호환성 보존
        # /yolo/target_angle에는 최종 선택된 장애물의 로봇 기준 각도를 발행
        # ==================================

        self.angle_pub = self.create_publisher(
            Float32,
            '/yolo/target_angle',
            10
        )

        self.distance_pub = self.create_publisher(
            Float32,
            '/sensor_fusion/target_distance',
            10
        )

        self.point_pub = self.create_publisher(
            PointStamped,
            '/sensor_fusion/target_point',
            10
        )

        # /cmd_vel 발행 및 회피 상태
        self.cmd_pub = None if DRY_RUN else self.create_publisher(Twist, CMD_TOPIC, 10)
        status_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.avoid_status_pub = self.create_publisher(String, 'avoidance/state_debug', status_qos)
        self.typed_status_pub = self.create_publisher(AvoidanceState, 'avoidance/state', 5)
        self.candidate_pub = self.create_publisher(AvoidanceCandidate, 'avoidance/candidate', 5)
        self.create_service(SetAvoidance, 'avoidance/control', self.control_request)
        self.control_phase = 'IDLE'
        self.control_session = ''
        self.rejoin_pose = None
        self.odom_speed = None
        self.last_candidate_at = 0.0
        self.status_report = None
        self.status_timer = self.create_timer(0.2, self.publish_status)
        self.avoid_state = 'FORWARD'
        self.handoff_reason = None
        self.local_precheck_target = None
        self.local_origin = None
        self.avoid_direction = 0.0
        self.avoid_started = 0.0
        self.last_dry_log = 0.0
        self.odom = None
        self.last_odom_time = 0.0
        self.odom_sub = self.create_subscription(
            Odometry, ODOM_TOPIC, self.odom_callback, qos_profile_sensor_data,
            callback_group=self.sensor_group)
        self.static_map = None
        self.scan_reference_cache = None
        self.pending_new = None
        self.active_target_map = None
        self.active_target_log_time = 0.0
        self.map_log_time = 0.0
        self.map_warning_time = 0.0
        self.map_tf_error = ''
        self.near_limit_log_time = 0.0
        decision_log_path = os.getenv('AMR_DECISION_LOG')
        self.decision_log = open(decision_log_path, 'a', buffering=1) if decision_log_path else None
        if MAP_FILTER:
            map_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                 durability=DurabilityPolicy.TRANSIENT_LOCAL)
            self.create_subscription(OccupancyGrid, MAP_TOPIC, self.map_callback, map_qos)
            self.tf_buffer = Buffer()
            self.tf_listener = TransformListener(self.tf_buffer, self)
        self.command_lock = threading.Lock()
        self.last_command_time = 0.0
        self.watchdog = self.create_timer(0.05, self.watchdog_tick)
        self.fusion_timer = self.create_timer(0.05, lambda: self.process_fusion([]))
        self.reference_yaw = None
        self.replan_count = 0
        self.recovery_count = 0
        self.total_plans = 0
        self.last_frame_time = 0.0

        # person 감지 시 최우선 정지 상태
        self.person_stop_active = False
        self.last_person_log_time = 0.0

        self.get_logger().info(
            'LiDAR-first Sensor Fusion + Obstacle Avoidance Started'
        )

    def map_callback(self, msg):
        if not msg.info.width or not msg.info.height or msg.info.resolution <= 0:
            self.get_logger().warn('[MAP INVALID] empty map or nonpositive resolution')
            return
        cells = np.asarray(msg.data, dtype=np.int16).reshape(msg.info.height, msg.info.width)
        free = np.where(cells >= 65, 0, 255).astype(np.uint8)
        distances = cv2.distanceTransform(free, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        self.static_map = (msg.info, distances * msg.info.resolution,
                           msg.header.frame_id, cells)
        self.scan_reference_cache = None
        self.get_logger().info(f'[MAP READY] {msg.info.width}x{msg.info.height} '
                               f'resolution={msg.info.resolution:.3f} frame={msg.header.frame_id}')

    def map_reference(self, scan):
        if self.static_map is None:
            return None
        key = (scan.header.stamp.sec, scan.header.stamp.nanosec)
        if self.scan_reference_cache is not None and self.scan_reference_cache[0] == key:
            return self.scan_reference_cache[1]
        info, distances, map_frame, cells = self.static_map
        try:
            stamp = Time.from_msg(scan.header.stamp) if key != (0, 0) else Time()
            transform = self.tf_buffer.lookup_transform(map_frame, scan.header.frame_id, stamp)
        except TransformException as error:
            self.map_tf_error = str(error)
            return None
        translation = transform.transform.translation
        rotation = transform.transform.rotation
        yaw = math.atan2(2 * (rotation.w * rotation.z + rotation.x * rotation.y),
                         1 - 2 * (rotation.y * rotation.y + rotation.z * rotation.z))
        origin = info.origin
        origin_yaw = math.atan2(
            2 * (origin.orientation.w * origin.orientation.z +
                 origin.orientation.x * origin.orientation.y),
            1 - 2 * (origin.orientation.y ** 2 + origin.orientation.z ** 2))
        def map_cell(x, y):
            dx, dy = x - origin.position.x, y - origin.position.y
            local_x = math.cos(origin_yaw) * dx + math.sin(origin_yaw) * dy
            local_y = -math.sin(origin_yaw) * dx + math.cos(origin_yaw) * dy
            col = math.floor(local_x / info.resolution)
            row = math.floor(local_y / info.resolution)
            if 0 <= row < info.height and 0 <= col < info.width:
                return row, col
            return None

        residuals = {}
        unmapped_returns = set()
        uncertain = set()
        max_range = min(scan.range_max, 2.0)
        step = info.resolution / 2
        for index, observed in enumerate(scan.ranges):
            if not math.isfinite(observed) or not scan.range_min <= observed <= scan.range_max:
                continue
            raw_angle = scan.angle_min + index * scan.angle_increment
            if abs(math.degrees(lidar_to_robot_angle(raw_angle))) > CAMERA_HALF_FOV_DEG:
                continue
            heading = yaw + raw_angle
            c, s = math.cos(heading), math.sin(heading)
            predicted = None
            left_known_map = False
            travel = scan.range_min
            while travel <= max_range:
                cell = map_cell(translation.x + travel * c, translation.y + travel * s)
                if cell is None or cells[cell] < 0:
                    left_known_map = True
                    break
                if cells[cell] >= 65:
                    predicted = travel
                    break
                travel += step
            if predicted is not None:
                residual = predicted - observed
                residuals[index] = residual
            elif left_known_map:
                uncertain.add(index)
            elif observed < max_range:
                unmapped_returns.add(index)
        smoothed = {}
        for index in residuals:
            nearby = [residuals[(index + offset) % len(scan.ranges)]
                      for offset in range(-2, 3)
                      if (index + offset) % len(scan.ranges) in residuals]
            if len(nearby) >= 3:
                smoothed[index] = float(np.median(nearby))
        baseline = float(np.percentile(list(smoothed.values()), 25)) if smoothed else 0.0
        reference = (map_cell, smoothed, baseline, unmapped_returns, uncertain,
                     (translation.x, translation.y, yaw),
                     (round(translation.x, 3), round(translation.y, 3),
                      round(math.degrees(yaw), 1)))
        self.scan_reference_cache = (key, reference)
        return reference

    def classify_cluster(self, cluster, scan):
        reference = self.map_reference(scan)
        if reference is None:
            return None
        info, distances, map_frame, cells = self.static_map
        (map_cell, residuals, baseline, unmapped_returns, uncertain,
         (lidar_x, lidar_y, yaw), lidar_pose) = reference
        matches = 0
        valid = 0
        nearest = math.inf
        closest_point = None
        protruding = 0
        max_run = 0
        open_run = 0
        max_open_run = 0
        for point in cluster:
            angle = point['raw_angle'] + yaw
            x = lidar_x + point['distance'] * math.cos(angle)
            y = lidar_y + point['distance'] * math.sin(angle)
            cell = map_cell(x, y)
            if cell is not None:
                row, col = cell
                distance = float(distances[row, col])
                valid += 1
                matches += distance <= MAP_MATCH_M
                if distance < nearest:
                    nearest = distance
                    closest_point = (round(x, 3), round(y, 3))
            residual = residuals.get(point['index'])
            if residual is not None and residual - baseline >= MAP_PROTRUSION_M:
                protruding += 1
                max_run = max(max_run, protruding)
            else:
                protruding = 0
            if point['index'] in unmapped_returns:
                open_run += 1
                max_open_run = max(max_open_run, open_run)
            else:
                open_run = 0
        ratio = matches / valid if valid else 0.0
        anomaly = max(max_run, max_open_run) >= MAP_PROTRUSION_BEAMS
        if valid != len(cluster) or any(point['index'] in uncertain for point in cluster):
            kind = 'unknown'
        elif anomaly and ratio >= MAP_MATCH_RATIO:
            kind = 'uncertain'
        elif anomaly:
            kind = 'new'
        else:
            kind = 'fixed'
        return (kind, ratio, nearest, closest_point, lidar_pose,
                max_run, max_open_run, baseline)

    def remember_target_map(self, candidate):
        """Freeze a confirmed obstacle point in map coordinates before avoidance starts."""
        point = min(candidate['cluster'], key=lambda item: item['distance'])
        lidar_x, lidar_y, yaw_deg = candidate['map_match'][4]
        bearing = math.radians(yaw_deg) + point['raw_angle']
        distance = point['distance']
        self.active_target_map = (
            lidar_x + distance * math.cos(bearing),
            lidar_y + distance * math.sin(bearing))

    def continue_active_avoidance(self, scan, now):
        """Keep the FSM active when the originally seen box leaves the front FOV."""
        if self.avoid_state == 'BLOCKED':
            self.publish_cmd(0.0, 0.0)
            return
        if self.active_target_map is None:
            self.block_motion('Active avoidance lost its map target')
            return
        reference = self.map_reference(scan)
        if reference is None:
            self.publish_cmd(0.0, 0.0)
            return
        lidar_x, lidar_y, lidar_yaw = reference[5]
        target_x, target_y = self.active_target_map
        raw_angle = normalize_angle(math.atan2(target_y - lidar_y,
                                               target_x - lidar_x) - lidar_yaw)
        angle = lidar_to_robot_angle(raw_angle)
        distance = math.hypot(target_x - lidar_x, target_y - lidar_y)
        if now - self.active_target_log_time >= 1.0:
            self.get_logger().info(
                f'[TARGET OUT OF FOV] continue {self.avoid_state} '
                f'target_map=({target_x:.3f},{target_y:.3f}) '
                f'range={distance:.3f} angle={math.degrees(angle):.1f}')
            self.active_target_log_time = now
        # control_obstacle checks the complete current LiDAR scan for every motion.
        self.control_obstacle(angle, distance)

    def destroy_node(self):
        if self.decision_log is not None:
            self.decision_log.close()
        return super().destroy_node()

    # ======================================
    # /cmd_vel 속도 명령 및 장애물 회피 제어
    # ======================================

    def odom_callback(self, msg):
        p = msg.pose.pose.position
        q = msg.pose.pose.orientation
        yaw = math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
        if all(math.isfinite(v) for v in (p.x,p.y,yaw)):
            twist = msg.twist.twist
            self.odom_speed = (math.hypot(twist.linear.x, twist.linear.y),
                               abs(twist.angular.z), time.monotonic())
            self.odom = (p.x,p.y,yaw,time.monotonic())

    def sensors_ready(self):
        now = time.monotonic()
        odom = self.odom
        return (odom is not None and now-odom[3] <= ODOM_TIMEOUT
                and now-self.last_scan_time <= CONTROL_TIMEOUT
                and (CAMERA_SOURCE == 'none' or
                     now-self.last_frame_time <= CONTROL_TIMEOUT))

    def watchdog_tick(self):
        with self.command_lock:
            if self.cmd_pub is not None and rclpy.ok():
                if not self.sensors_ready() or time.monotonic()-self.last_command_time > CONTROL_TIMEOUT:
                    self.cmd_pub.publish(Twist())

    def publish_cmd(self, linear, angular):
        with self.command_lock:
            if self.avoid_state == 'HANDOFF_REQUIRED' or self.control_phase != 'STARTED':
                linear = angular = 0.0
            if (linear or angular) and not self.sensors_ready():
                linear = angular = 0.0
            self.last_command_time = time.monotonic()
            if DRY_RUN:
                if self.last_command_time-self.last_dry_log >= 0.5:
                    self.get_logger().info(f'[DRY RUN] {self.avoid_state} v={linear:.3f} w={angular:.3f}')
                    self.last_dry_log = self.last_command_time
                return
            if rclpy.ok():
                cmd = Twist()
                cmd.linear.x = float(linear)
                cmd.angular.z = float(angular)
                self.cmd_pub.publish(cmd)

    def footprint_points(self):
        """All finite returns in base coordinates; no camera FOV restriction."""
        scan = self.scan_data
        if scan is None or time.monotonic() - self.last_scan_time > SCAN_TIMEOUT:
            return None
        if not scan.ranges or scan.angle_increment == 0.0:
            return None
        # Require approximately full-circle scan and adequate usable samples.
        if abs(scan.angle_increment) * len(scan.ranges) < math.radians(350):
            return None
        points = []
        usable = 0
        for i, r in enumerate(scan.ranges):
            if r == math.inf:
                # Assumes +inf means no return, not a sensor fault.
                usable += 1
                continue
            if not math.isfinite(r) or not scan.range_min <= r <= scan.range_max:
                continue
            usable += 1
            theta = lidar_to_robot_angle(scan.angle_min + i * scan.angle_increment)
            points.append((LIDAR_X + r * math.cos(theta),
                           LIDAR_Y - r * math.sin(theta)))
        if usable < 0.8 * len(scan.ranges):
            return None
        return points

    @staticmethod
    def path_metrics(points, heading_deg, travel, escape=False, require_exit=False, debug=False):
        # Signed distance to rectangular footprint, sampled over swept motion.
        if points is None:
            return False, -math.inf
        pts = np.asarray(points, dtype=float).reshape(-1, 2)
        if not len(pts):
            return True, math.inf
        hx = ROBOT_LENGTH / 2 + SAFETY_MARGIN + 0.005
        hy = ROBOT_WIDTH / 2 + SAFETY_MARGIN + 0.005
        def clearance(x, y, h, ax, ay):
            c, sn = math.cos(h), math.sin(h)
            dx, dy = pts[:,0]-x, pts[:,1]-y
            qx = np.abs(c*dx+sn*dy)-ax
            qy = np.abs(-sn*dx+c*dy)-ay
            return np.hypot(np.maximum(qx,0),np.maximum(qy,0))+np.minimum(np.maximum(qx,qy),0)
        initial = clearance(0,0,0,hx,hy)
        intruded = initial <= 0
        escape = escape and bool(intruded.any())
        previous = initial.copy()
        n = max(1, math.ceil(abs(heading_deg)/2))
        h = math.radians(heading_deg)
        poses = [(0.,0.,h*i/n) for i in range(n+1)]
        m = max(1,math.ceil(abs(travel)/0.005))
        poses += [(travel*i/m*math.cos(h),travel*i/m*math.sin(h),h) for i in range(1,m+1)]
        minimum = math.inf
        for x,y,yaw in poses:
            d = clearance(x,y,yaw,hx,hy)
            minimum = min(minimum,float(d.min()))
            if escape:
                hard = clearance(x,y,yaw,ROBOT_LENGTH/2+HARD_MARGIN,ROBOT_WIDTH/2+HARD_MARGIN)
                bad = (hard <= 0) | (~intruded & (d <= 0)) | (intruded & (d < previous-1e-8))
                previous = d
            else:
                bad = d <= 0
            if bad.any():
                if debug:
                    px,py=pts[np.flatnonzero(bad)[0]]
                    print(f'[COLLISION] point=({px:.3f},{py:.3f}) pose=({x:.3f},{y:.3f}) yaw={math.degrees(yaw):.1f}',flush=True)
                return False,minimum
        if escape:
            if require_exit and (previous <= 0).any():
                return False,minimum
            if not require_exit and not (previous[intruded] > initial[intruded]+1e-6).any():
                return False,minimum
        return True,minimum

    @staticmethod
    def path_clear(points, heading_deg, travel=LOOKAHEAD, debug=False):
        return SensorFusion.path_metrics(points,heading_deg,travel,debug=debug)[0]

    @staticmethod
    def endpoint_points(points, deg, travel):
        h = math.radians(deg)
        c, sn = math.cos(h), math.sin(h)
        pts = np.asarray(points, dtype=float).reshape(-1, 2)
        return np.column_stack((c*pts[:,0]+sn*pts[:,1]-travel,
                                -sn*pts[:,0]+c*pts[:,1]))

    def rotation_clear(self, points, deg, debug=False):
        horizon = deg + math.copysign(1.0, deg) if abs(deg) > 1e-9 else 0.0
        return self.path_clear(points, horizon, 0, debug=debug)

    def rotation_failed(self, x, y, yaw, deg):
        # Reject longer turns crossing a previously blocked angular sweep.
        return any(math.hypot(x-fx,y-fy) <= 0.005 and
                   abs(normalize_angle(yaw-fyaw)) <= math.radians(3) and
                   deg*fd > 0 and abs(deg) >= max(0,abs(fd)-3)
                   for fx,fy,fyaw,fd in self.failed_turns)

    def checked_candidate(self, points, deg, travel):
        ok, clearance = self.path_metrics(points, deg, travel+BRAKE_ALLOWANCE)
        if not ok:
            return False, clearance
        if not self.rotation_clear(points, deg):
            return False, clearance
        for offset in (-0.5, 0.5):
            ok, margin = self.path_metrics(points, deg+offset, travel+BRAKE_ALLOWANCE)
            clearance = min(clearance, margin)
            if not ok:
                return False, clearance
        return True, clearance

    @staticmethod
    def arc_pose(k, distance):
        h = k * distance
        return math.sin(h)/k, (1-math.cos(h))/k, h

    @staticmethod
    def arc_metrics(points, k, distance, debug=False):
        if points is None:
            return False, -math.inf
        pts = np.asarray(points, dtype=float).reshape(-1,2)
        if not len(pts):
            return True, math.inf
        hx = ROBOT_LENGTH/2 + SAFETY_MARGIN + 0.005
        hy = ROBOT_WIDTH/2 + SAFETY_MARGIN + 0.005
        n = max(1, math.ceil(distance/0.005), math.ceil(abs(k*distance)/math.radians(2)))
        minimum = math.inf
        for i in range(n+1):
            x,y,h = SensorFusion.arc_pose(k,distance*i/n)
            c,sn = math.cos(h),math.sin(h)
            dx,dy = pts[:,0]-x,pts[:,1]-y
            qx = np.abs(c*dx+sn*dy)-hx
            qy = np.abs(-sn*dx+c*dy)-hy
            d = np.hypot(np.maximum(qx,0),np.maximum(qy,0))+np.minimum(np.maximum(qx,qy),0)
            minimum = min(minimum,float(d.min()))
            if minimum <= 0:
                if debug:
                    px,py = pts[int(np.argmin(d))]
                    print(f'[ARC COLLISION] point=({px:.3f},{py:.3f}) pose=({x:.3f},{y:.3f}) yaw={math.degrees(h):.1f}',flush=True)
                return False,minimum
        return True,minimum

    def arc_candidates(self, pts, yaw, x, y, micro=False):
        result = []
        for radius in ARC_RADII:
            for angle in (MICRO_ARC_ANGLES if micro else ARC_ANGLES):
                for sign in (-1,1):
                    k = sign/radius
                    travel = radius*math.radians(angle)
                    if not (0.02 if micro else 0.045) <= travel <= LOOKAHEAD:
                        continue
                    ex,ey,h = self.arc_pose(k,travel)
                    target = normalize_angle(yaw+h)
                    if any(math.hypot(x-fx,y-fy)<=0.025 and abs(normalize_angle(target-fh))<=math.radians(5) and travel>=fd-0.005 for fx,fy,fh,fd,fk in self.failed_arcs if abs(k-fk) <= 0.05*abs(k)):
                        continue
                    checks = [self.arc_metrics(pts,k*f,travel+BRAKE_ALLOWANCE) for f in (0.95,1.,1.05)]
                    if not all(ok for ok,_ in checks):
                        continue
                    clearance = min(m for _,m in checks)
                    c,sn = math.cos(h),math.sin(h)
                    dx,dy = pts[:,0]-ex,pts[:,1]-ey
                    end = np.column_stack((c*dx+sn*dy,-sn*dx+c*dy))
                    err = normalize_angle(self.reference_yaw-target)
                    restore = self.checked_candidate(end,math.degrees(err),0.15)[0]
                    margin = self.path_metrics(end,0,0)[1]
                    ref = normalize_angle(self.reference_yaw-yaw)
                    score = ex*math.cos(ref)+ey*math.sin(ref)+0.07*int(restore)+3*min(clearance,0.03)+3*min(margin,0.03)+ARC_BONUS
                    result.append((score,math.degrees(h),travel,target,end,restore,k))
        return result

    def next_step(self, points, yaw, expanded=False):
        # Predict a second motion from the first endpoint using current scan only.
        best = None
        for distance in (NEXT_DISTANCES + MICRO_DISTANCES if expanded else NEXT_DISTANCES):
            for deg in NEXT_ANGLES:
                ok, clearance = self.checked_candidate(points, deg, distance)
                if not ok:
                    continue
                err = normalize_angle(self.reference_yaw-yaw-math.radians(deg))
                forward = distance*math.cos(err)
                score = forward + 2*min(clearance,0.03)-0.0005*abs(deg)
                if best is None or score > best[0]:
                    best = (score, deg, distance)
        if expanded and ARC_ENABLED:
            for radius in ARC_RADII:
                for angle in (10, 15, 30):
                    distance = radius*math.radians(angle)
                    if not 0.02 <= distance <= 0.10:
                        continue
                    for sign in (-1, 1):
                        k = sign/radius
                        checks = [self.arc_metrics(points,k*f,distance+BRAKE_ALLOWANCE) for f in (0.95,1.,1.05)]
                        if not all(ok for ok,_ in checks):
                            continue
                        ex,ey,h = self.arc_pose(k,distance)
                        ref = normalize_angle(self.reference_yaw-yaw)
                        score = ex*math.cos(ref)+ey*math.sin(ref)+2*min(min(m for _,m in checks),0.03)-0.0005*angle
                        if best is None or score > best[0]:
                            best = (score, math.degrees(h), distance, k)
        return best

    def choose_direction(self, points, obstacle_angle, yaw, x, y):
        preferred = -1 if obstacle_angle < 0 else 1
        pts = np.asarray(points,dtype=float).reshape(-1,2)
        # All tested motions fit within this radius, including both steps.
        pts = pts[np.hypot(pts[:,0],pts[:,1]) <= 0.55]
        candidates = []
        angles = [0]+[sign*m for m in range(ANGLE_STEP,MAX_TURN_DEG+1,ANGLE_STEP) for sign in (preferred,-preferred)]
        def add_straight(distances):
            for travel in distances:
                for deg in angles:
                    target = normalize_angle(yaw+math.radians(deg))
                    if self.rotation_failed(x,y,yaw,deg):
                        continue
                    if any(math.hypot(x-fx,y-fy) <= 0.025 and
                           abs(normalize_angle(target-fh)) <= math.radians(5) and
                           travel >= fd-0.005 for fx,fy,fh,fd in self.failed_paths):
                        continue
                    ok, clearance = self.checked_candidate(pts,deg,travel)
                    if not ok:
                        continue
                    end = self.endpoint_points(pts,deg,travel)
                    err = normalize_angle(self.reference_yaw-target)
                    restore = self.checked_candidate(end,math.degrees(err),0.15)[0]
                    endpoint_margin = self.path_metrics(end,0,0)[1]
                    score = travel*math.cos(err)-0.0005*abs(deg)+0.07*int(restore)+3*min(clearance,0.03)+3*min(endpoint_margin,0.03)
                    candidates.append((score,deg,travel,target,end,restore,0.0))
        add_straight(CANDIDATE_DISTANCES)
        if ARC_ENABLED:
            candidates.extend(self.arc_candidates(pts,yaw,x,y))
        candidates.sort(key=lambda item:item[0],reverse=True)
        def evaluate(pool, expanded):
            best = None
            for score,deg,travel,target,end,restore,k in pool:
                second = self.next_step(end,target,expanded=expanded)
                if second is None and not restore:
                    continue
                combined = score + (0.5*second[0] if second is not None else 0.0)
                if best is None or combined > best[0]:
                    best = (combined,deg,travel,second,restore,k)
            return best
        best = evaluate(candidates[:LOOKAHEAD_TOP_K], False)
        if best is None:
            self.get_logger().info(f'[SEARCH EXPAND] safe first-step candidates={len(candidates)}; top={EXPANDED_TOP_K}')
            best = evaluate(candidates[:EXPANDED_TOP_K], True)
        if best is None:
            candidates.clear()
            add_straight(MICRO_DISTANCES)
            if ARC_ENABLED:
                candidates.extend(self.arc_candidates(pts,yaw,x,y,micro=True))
            candidates.sort(key=lambda item:item[0],reverse=True)
            self.get_logger().info(f'[SEARCH MICRO] safe first-step candidates={len(candidates)}')
            best = evaluate(candidates[:EXPANDED_TOP_K], True)
        if best is None:
            self.get_logger().warn('[LOOKAHEAD] No verified continuation after adaptive search')
            return None
        _,deg,travel,second,restore,k = best
        self.get_logger().info(f'[LOOKAHEAD] first={deg} deg/{travel:.3f} m next={second} restore={restore}')
        return (1,deg,travel,k)

    def guarded_speed(self, points, travel, speed):
        ok, clearance = self.path_metrics(points,0,travel)
        if not ok:
            return 0.0
        return min(speed,ESCAPE_SPEED) if clearance < EARLY_CLEARANCE else speed

    def reset_progress(self, x, y, yaw, now):
        self.progress_pose = (x, y, yaw)
        self.progress_time = now

    def update_progress(self, x, y, yaw, now):
        px, py, ph = self.progress_pose
        if (math.hypot(x-px, y-py) >= PROGRESS_DISTANCE or
                abs(normalize_angle(yaw-ph)) >= PROGRESS_ANGLE):
            self.reset_progress(x, y, yaw, now)
        return now-self.progress_time <= NO_PROGRESS_TIMEOUT

    def recovery_clear(self, points, direction, distance, debug=False):
        return (self.path_metrics(points,0,direction*distance,escape=True,require_exit=True,debug=debug)[0]
                and self.path_metrics(points,0,direction*(distance+BRAKE_ALLOWANCE),escape=True,require_exit=True,debug=debug)[0])

    def start_recovery(self, points, x, y, yaw):
        if self.recovery_count >= MAX_RECOVERY:
            self.block_motion('Recovery limit reached')
            return
        # Escape only by straight translation; never relax physical guard.
        for direction in (-1,1):
            for distance in RECOVERY_OPTIONS:
                if not self.recovery_clear(points,direction,distance):
                    continue
                self.recovery_count+=1
                self.recovery_start=(x,y,yaw)
                self.recovery_goal=distance
                self.recovery_sign=direction
                self.avoid_state='RECOVERY'
                self.get_logger().warn(f'[RECOVERY START] direction={direction} distance={distance:.3f}')
                return
        self.block_motion('No safe translation recovery')

    def block_motion(self, reason):
        if MAP_FILTER and self.active_target_map is not None and reason in (
                'Recovery limit reached', 'No safe translation recovery',
                'Avoidance timeout', 'No odometry progress for 8 s',
                'Total plan limit reached'):
            self.require_handoff('LOCAL_AVOIDANCE_FAILED', self.active_target_map)
            return
        if self.avoid_state != 'BLOCKED':
            self.get_logger().warn(f'[BLOCKED] {reason}')
        self.avoid_state = 'BLOCKED'
        self.set_status('FAILED', reason, self.active_target_map)
        self.avoid_direction = 0.0
        self.publish_cmd(0.0, 0.0)

    def control_request(self, request, response):
        response.accepted = False
        response.stopped = self.is_stopped()
        if not request.request_id or not request.session_id:
            response.reason = 'REQUEST_ID_REQUIRED'
        elif request.command == 'PREPARE':
            if self.control_phase != 'IDLE':
                response.reason = 'BUSY'
            elif not self.sensors_ready() or self.static_map is None:
                response.reason = 'SENSOR_OR_MAP_UNAVAILABLE'
            elif not DEMO_ZONE_APPROVED:
                response.reason = 'ZONE_CHECK_NOT_IMPLEMENTED'
            else:
                self.control_session = request.session_id
                self.rejoin_pose = (request.rejoin_pose.x, request.rejoin_pose.y,
                                    request.rejoin_pose.theta)
                self.control_phase = 'PREPARED'
                self.set_status('READY')
                response.accepted = True
                response.reason = ''
        elif request.command == 'START':
            if self.control_phase == 'PREPARED' and request.session_id == self.control_session:
                self.control_phase = 'STARTED'
                response.accepted = True
                response.reason = ''
            else:
                response.reason = 'NOT_PREPARED'
        elif request.command == 'STOP':
            if request.session_id != self.control_session:
                response.reason = 'WRONG_SESSION'
                return response
            self.control_phase = 'IDLE'
            self.publish_cmd(0.0, 0.0)
            response.stopped = self.is_stopped()
            if response.stopped:
                self.control_session = ''
                self.rejoin_pose = None
                self.set_status('IDLE')
                response.accepted = True
                response.reason = ''
            else:
                response.reason = 'NOT_STOPPED'
        else:
            response.reason = 'UNKNOWN_COMMAND'
        return response

    def is_stopped(self):
        speed = self.odom_speed
        return (speed is not None and time.monotonic() - speed[2] <= ODOM_TIMEOUT
                and speed[0] <= 0.005 and speed[1] <= 0.02)

    def publish_candidate(self, detected=False, angle=0.0, distance=0.0, kind='object'):
        # The FSM already owns this episode. A candidate would raycast the map
        # again and delay the active cmd_vel loop without changing control.
        if self.control_phase == 'STARTED':
            return
        now = time.monotonic()
        if now - self.last_candidate_at < 0.2:
            return
        self.last_candidate_at = now
        msg = AvoidanceCandidate()
        msg.robot_id = self.get_namespace().strip('/') or 'unknown'
        msg.detected = detected
        msg.obstacle_kind = kind if detected else 'unknown'
        msg.body_gap_m = self.obstacle_body_gap(angle, distance) if detected else math.inf
        msg.stamp = self.get_clock().now().to_msg()
        if detected and self.scan_data is not None:
            ref = self.map_reference(self.scan_data)
            if ref is not None:
                x, y, yaw = ref[5]
                raw = robot_to_lidar_angle(angle)
                msg.obstacle_map.x = x + distance * math.cos(yaw + raw)
                msg.obstacle_map.y = y + distance * math.sin(yaw + raw)
        self.candidate_pub.publish(msg)

    def publish_status(self):
        if self.status_report is None:
            return
        message = String()
        message.data = json.dumps(self.status_report, ensure_ascii=False)
        self.avoid_status_pub.publish(message)
        typed = AvoidanceState()
        typed.robot_id = self.status_report['robot']
        typed.session_id = self.control_session
        typed.state = self.status_report['state']
        typed.reason = self.status_report['reason']
        typed.stopped = self.is_stopped()
        typed.stamp = self.get_clock().now().to_msg()
        self.typed_status_pub.publish(typed)

    def set_status(self, state, reason='', target=None, expanded=0):
        self.status_report = {
            'state': state, 'reason': reason,
            'robot': self.get_namespace().strip('/') or 'unknown',
            'target_map': ([round(float(v), 3) for v in target]
                           if target is not None else None),
            'expanded_states': int(expanded),
            'stamp': self.get_clock().now().to_msg().sec,
        }
        self.publish_status()

    def require_handoff(self, reason, target=None, expanded=0):
        """Latch a stop and report the request; a fleet controller must accept it."""
        if self.avoid_state == 'HANDOFF_REQUIRED':
            return
        self.avoid_state = 'HANDOFF_REQUIRED'
        self.handoff_reason = reason
        self.avoid_direction = 0.0
        self.publish_cmd(0.0, 0.0)
        self.set_status('FAILED', reason, target, expanded)
        self.get_logger().warn('[HANDOFF REQUIRED] ' + json.dumps(self.status_report))
        if self.decision_log is not None:
            self.decision_log.write(json.dumps(self.status_report) + '\n')

    def precheck_local_route(self, candidate, scan):
        """Check a confirmed target once before the existing avoidance FSM starts."""
        if not DEMO_ZONE_APPROVED:
            return False, 'ZONE_UNAVAILABLE', 0
        if self.static_map is None:
            return False, 'MAP_UNAVAILABLE', 0
        if not self.sensors_ready():
            return False, 'SENSOR_OR_ODOM_STALE', 0
        reference = self.map_reference(scan)
        if reference is None:
            return False, 'TF_UNAVAILABLE', 0
        lidar_x, lidar_y, lidar_yaw = reference[5]
        points = [(lidar_x + item['distance'] * math.cos(lidar_yaw + item['raw_angle']),
                   lidar_y + item['distance'] * math.sin(lidar_yaw + item['raw_angle']))
                  for item in candidate['cluster']]
        info, _, _, cells = self.static_map
        return local_route_exists(
            info, cells, reference[5], points, clearance_m=LOCAL_CLEARANCE_M,
            lateral_m=LOCAL_LATERAL_M, max_forward_m=LOCAL_FORWARD_M,
            max_path_m=LOCAL_PATH_M)

    def request_replan(self, reason):
        self.publish_cmd(0, 0)
        if self.avoid_state in ('AVOID_TURN','ALIGN') and reason == 'Rotation blocked':
            x,y,yaw,_ = self.odom
            goal = self.reference_yaw if self.avoid_state == 'ALIGN' else self.goal_yaw
            self.failed_turns.append((x,y,yaw,math.degrees(normalize_angle(goal-yaw))))
            self.failed_turns = self.failed_turns[-30:]
            self.get_logger().warn('[FAILED TURN] Remembered blocked angular sweep')
        elif self.avoid_state in ('AVOID_TURN','AVOID_PASS') and reason in (
                'Pass blocked','Early clearance warning','Pass heading drift','Pass start blocked'):
            x,y,yaw,_ = self.odom
            remaining = self.goal_travel
            if self.avoid_state == 'AVOID_PASS':
                sx,sy,sh = self.pass_start
                remaining -= (x-sx)*math.cos(sh)+(y-sy)*math.sin(sh)
            self.failed_paths.append((x,y,self.goal_yaw,max(0.005,remaining)))
            self.failed_paths = self.failed_paths[-30:]
            self.get_logger().warn('[FAILED PATH] Remembered blocked direction and distance')
        if self.avoid_state == 'AVOID_ARC' and reason in ('Arc blocked','Arc tracking drift'):
            x,y,yaw,_ = self.odom
            self.failed_arcs.append((x,y,self.goal_yaw,max(0.005,self.goal_travel-normalize_angle(yaw-self.arc_start[2])/self.arc_k),self.arc_k))
            self.failed_arcs = self.failed_arcs[-30:]
            self.get_logger().warn('[FAILED PATH] Remembered blocked arc')
        self.avoid_state = 'REPLAN'
        self.replan_started = time.monotonic()
        self.get_logger().warn(f'[REPLAN START] {reason}')

    @staticmethod
    def obstacle_body_gap(angle, distance):
        """Distance from the Nav2 body outline to a LiDAR return, not sensor range."""
        point = (LIDAR_X + distance * math.cos(angle),
                 LIDAR_Y - distance * math.sin(angle))
        return float(signed_footprint_distance([point])[0])

    def control_obstacle(self, angle, distance):
        now = time.monotonic()
        if self.avoid_state in ('BLOCKED', 'HANDOFF_REQUIRED'):
            self.publish_cmd(0, 0)
            return
        if not self.sensors_ready():
            self.publish_cmd(0, 0)
            return
        points = self.footprint_points()
        if points is None:
            self.publish_cmd(0, 0)
            return
        x,y,yaw,_ = self.odom
        if self.local_origin is not None:
            ox, oy, oh = self.local_origin
            dx, dy = x - ox, y - oy
            lateral = -math.sin(oh) * dx + math.cos(oh) * dy
            forward = math.cos(oh) * dx + math.sin(oh) * dy
            if abs(lateral) > LOCAL_LATERAL_M or not -.12 <= forward <= LOCAL_FORWARD_M:
                self.require_handoff('OUTSIDE_LOCAL_ENVELOPE', self.active_target_map)
                return
        if self.reference_yaw is None:
            self.reference_yaw = yaw
        state = self.avoid_state
        if state == 'FORWARD':
            if distance >= AVOID_DISTANCE and self.path_clear(points, 0, FORWARD_LOOKAHEAD):
                self.publish_cmd(self.guarded_speed(points, FORWARD_LOOKAHEAD, LINEAR_SPEED), 0)
                return
            # Each avoidance episode returns to its own entry heading.
            self.reference_yaw = yaw
            self.set_status('AVOIDING')
            self.avoid_started = now
            self.reset_progress(x, y, yaw, now)
            self.plan_history = []
            self.failed_paths = []
            self.failed_turns = []
            self.failed_arcs = []
            self.force_replan = False
            self.replan_count = 0
            self.total_plans = 0
            self.recovery_count = 0
            self.request_replan('Obstacle ahead')
            return
        if now-self.avoid_started > AVOID_TIMEOUT:
            self.block_motion('Avoidance timeout')
            return
        if not self.update_progress(x, y, yaw, now):
            self.block_motion('No odometry progress for 8 s')
            return
        if state == 'RECOVERY':
            sx, sy, sh = self.recovery_start
            progress = self.recovery_sign*((x-sx)*math.cos(sh)+(y-sy)*math.sin(sh))
            remaining = self.recovery_goal-progress
            if remaining <= 0.002:
                self.replan_count = 0
                self.get_logger().info(f'[RECOVERY DONE] actual={progress:.3f} m')
                self.force_replan = True
                self.plan_history.clear()
                self.get_logger().info('[RECOVERY REPLAN] Fresh search after translation')
                self.request_replan('Recovery completed')
                return
            if abs(normalize_angle(sh-yaw)) > math.radians(3) or not self.recovery_clear(points,self.recovery_sign,remaining,debug=True):
                self.replan_count = 0
                self.request_replan('Recovery interrupted; search again')
                return
            self.publish_cmd(self.recovery_sign*ESCAPE_SPEED, 0)
            return
        if state == 'REPLAN':
            self.publish_cmd(0,0)
            if now-self.replan_started < REPLAN_WAIT:
                return
            if self.total_plans >= MAX_TOTAL_PLANS:
                self.block_motion('Total plan limit reached')
                return
            if self.replan_count >= MAX_REPLAN:
                self.start_recovery(points, x, y, yaw)
                return
            visits = sum(math.hypot(x-px, y-py) <= REVISIT_DISTANCE and
                         abs(normalize_angle(yaw-ph)) <= REVISIT_ANGLE
                         for px, py, ph in self.plan_history)
            if visits >= 2 and not self.force_replan:
                self.get_logger().warn('[LOOP DETECTED] Repeated planning pose')
                self.start_recovery(points, x, y, yaw)
                return
            self.force_replan = False
            self.plan_history.append((x, y, yaw))
            self.replan_count += 1
            self.total_plans += 1
            choice = self.choose_direction(points, angle, yaw, x, y)
            if choice is None:
                self.request_replan('No feasible corridor')
                return
            sign, magnitude, travel, k = choice
            self.turn_start = yaw
            self.goal_yaw = normalize_angle(yaw+math.radians(sign*magnitude))
            self.goal_travel = travel
            if k:
                self.arc_start = (x,y,yaw)
                self.arc_k = k
                self.avoid_state = 'AVOID_ARC'
                self.get_logger().info(f'[ARC PLAN] radius={1/abs(k):.3f} m angle={magnitude:.1f} travel={travel:.3f} m')
                return
            self.avoid_state = 'AVOID_TURN'
            self.get_logger().info(f'[PLAN] angle={sign*magnitude} deg travel={travel:.3f} m')
            return
        if state == 'AVOID_ARC':
            sx,sy,sh = self.arc_start
            k = self.arc_k
            delta = normalize_angle(yaw-sh)
            progress = delta/k
            remaining = self.goal_travel-progress
            ex,ey,_ = self.arc_pose(k,max(0.,progress))
            dx,dy = x-sx,y-sy
            lx = math.cos(sh)*dx+math.sin(sh)*dy
            ly = -math.sin(sh)*dx+math.cos(sh)*dy
            drift = math.hypot(lx-ex,ly-ey)
            if drift > ARC_POSITION_TOL or progress < -0.005 or remaining < -0.005:
                self.request_replan('Arc tracking drift')
                return
            if remaining <= min(DIST_TOL,ARC_YAW_TOL/abs(k)):
                self.publish_cmd(0,0)
                self.get_logger().info(f'[ARC DONE] target={self.goal_travel:.3f} actual={progress:.3f} drift={drift:.3f} m')
                if progress >= 0.10:
                    self.replan_count = 0
                err = normalize_angle(self.reference_yaw-yaw)
                if self.checked_candidate(points,math.degrees(err),0.15)[0]:
                    self.avoid_state = 'ALIGN'
                else:
                    self.request_replan('Original heading not clear')
                return
            checks = [self.arc_metrics(points,k*f,remaining+BRAKE_ALLOWANCE,debug=(f==1.)) for f in (1.,0.95,1.05)]
            if not all(ok for ok,_ in checks):
                self.request_replan('Arc blocked')
                return
            speed = min(ARC_SPEED, AVOID_ANGULAR_SPEED/abs(k), max(0.008,remaining))
            if min(m for _,m in checks) < EARLY_CLEARANCE:
                speed = min(speed,ESCAPE_SPEED)
            self.publish_cmd(speed,k*speed)
            return
        if state in ('AVOID_TURN','ALIGN'):
            goal = self.goal_yaw if state == 'AVOID_TURN' else self.reference_yaw
            err = normalize_angle(goal-yaw)
            tol = TURN_TOL if state == 'AVOID_TURN' else ALIGN_TOL
            if abs(err) <= tol:
                self.publish_cmd(0,0)
                if state == 'AVOID_TURN':
                    self.get_logger().info(f'[TURN DONE] actual={math.degrees(normalize_angle(yaw-self.turn_start)):.1f} error={math.degrees(err):.1f} deg')
                    if not self.path_clear(points,0,self.goal_travel+BRAKE_ALLOWANCE,debug=True):
                        self.request_replan('Pass start blocked')
                        return
                    self.pass_start = (x,y,yaw)
                    self.avoid_state = 'AVOID_PASS'
                else:
                    self.get_logger().info(f'[ALIGN DONE] error={math.degrees(err):.1f} deg')
                    if self.rejoin_pose is None:
                        self.require_handoff('REJOIN_UNAVAILABLE', self.active_target_map)
                        return
                    reference = self.map_reference(self.scan_data)
                    if reference is None:
                        self.require_handoff('REJOIN_TF_UNAVAILABLE', self.active_target_map)
                        return
                    lx, ly, lidar_yaw = reference[5]
                    base_yaw = normalize_angle(lidar_yaw - math.pi)
                    bx = lx + 0.017 * math.cos(base_yaw)
                    by = ly + 0.017 * math.sin(base_yaw)
                    rx, ry, rh = self.rejoin_pose
                    if math.hypot(rx - bx, ry - by) > 0.03:
                        self.reference_yaw = math.atan2(ry - by, rx - bx)
                        self.request_replan('Continue to rejoin point')
                        return
                    heading_error = normalize_angle(rh - base_yaw)
                    if abs(heading_error) > ALIGN_TOL:
                        self.reference_yaw = rh
                        self.avoid_state = 'ALIGN'
                        return
                    if not self.is_stopped():
                        return
                    self.avoid_state = 'FORWARD'
                    self.control_phase = 'FINISHED'
                    self.active_target_map = None
                    self.local_origin = None
                    self.local_precheck_target = None
                    self.set_status('DONE')
                    self.get_logger().info('[AVOID COMPLETE] pass and heading alignment finished')
                return
            # Check remaining rotation plus a small braking allowance.
            if not self.rotation_clear(points,math.degrees(err),debug=True):
                self.request_replan('Rotation blocked')
                return
            self.publish_cmd(0,math.copysign(min(AVOID_ANGULAR_SPEED,max(0.04,abs(err)*1.5)),err))
            return
        if state == 'AVOID_PASS':
            sx,sy,sh = self.pass_start
            progress = (x-sx)*math.cos(sh)+(y-sy)*math.sin(sh)
            remaining = self.goal_travel-progress
            if remaining <= DIST_TOL:
                self.publish_cmd(0,0)
                self.get_logger().info(f'[PASS DONE] target={self.goal_travel:.3f} actual={progress:.3f} m')
                if progress >= 0.10:
                    self.replan_count = 0
                err = normalize_angle(self.reference_yaw-yaw)
                if self.checked_candidate(points,math.degrees(err),0.15)[0]:
                    self.avoid_state = 'ALIGN'
                else:
                    self.request_replan('Original heading not clear')
                return
            if abs(normalize_angle(sh-yaw)) > math.radians(5):
                self.request_replan('Pass heading drift')
                return
            horizon = min(0.05,remaining+BRAKE_ALLOWANCE)
            if not self.path_clear(points,0,horizon,debug=True):
                self.request_replan('Pass blocked')
                return
            speed = self.guarded_speed(points,horizon,min(LINEAR_SPEED,max(0.015,remaining)))
            if speed <= ESCAPE_SPEED and not self.path_clear(points,0,remaining+BRAKE_ALLOWANCE):
                self.request_replan('Early clearance warning')
                return
            self.publish_cmd(speed,0)
            return
        self.block_motion('Unknown state')

    def obstacle_lost(self):
        # Losing the fused target does not bypass geometric collision checks.
        self.control_obstacle(0.0, math.inf)

    # ======================================
    # LiDAR 데이터 수신
    # ======================================

    def scan_callback(self, msg):
        self.scan_data = msg
        self.last_scan_time = time.monotonic()

    # ======================================
    # 잘못된 거리 데이터 발행
    # ======================================

    def publish_invalid_distance(self):
        if not self.target_valid:
            return

        msg = Float32()
        msg.data = 0.0
        self.distance_pub.publish(msg)

        # EMA 필터 초기화
        self.filtered_angle = None
        self.filtered_distance = None

        # 타깃 추적 정보 초기화
        self.previous_target_angle = None
        self.previous_target_distance = None

        self.target_valid = False

        self.get_logger().warn(
            'LiDAR Target Invalid (distance = 0.0)'
        )

    # ======================================
    # 1) LiDAR 전체 스캔에서 전방 장애물 군집 생성
    # ======================================

    def extract_lidar_clusters(self, scan):
        if not scan.ranges or scan.angle_increment == 0.0:
            return []

        points = []

        for i, distance in enumerate(scan.ranges):
            if not math.isfinite(distance):
                continue

            if distance < scan.range_min or distance > scan.range_max:
                continue

            raw_angle = scan.angle_min + i * scan.angle_increment
            robot_angle = lidar_to_robot_angle(raw_angle)
            robot_angle_deg = math.degrees(robot_angle)

            # 카메라 시야각 안쪽의 전방 장애물만 후보로 사용
            if abs(robot_angle_deg) > CAMERA_HALF_FOV_DEG:
                continue

            points.append({
                'index': i,
                'raw_angle': raw_angle,
                'robot_angle': robot_angle,
                'distance': float(distance)
            })

        if not points:
            return []

        # 로봇 기준 각도 순으로 정렬: 왼쪽(-) -> 오른쪽(+)
        points.sort(key=lambda p: p['robot_angle'])

        clusters = []
        current_cluster = [points[0]]

        for point in points[1:]:
            previous = current_cluster[-1]

            range_difference = abs(
                point['distance'] - previous['distance']
            )
            angle_gap_deg = abs(math.degrees(
                point['robot_angle'] - previous['robot_angle']
            ))

            if (
                range_difference <= CLUSTER_DISTANCE_THRESHOLD
                and angle_gap_deg <= CLUSTER_MAX_GAP_DEG
            ):
                current_cluster.append(point)
            else:
                if len(current_cluster) >= CLUSTER_MIN_POINTS:
                    clusters.append(current_cluster)
                current_cluster = [point]

        if len(current_cluster) >= CLUSTER_MIN_POINTS:
            clusters.append(current_cluster)

        return clusters

    # ======================================
    # 2) 군집 중심 각도 / 거리 계산
    # ======================================

    @staticmethod
    def get_cluster_info(cluster):
        angle = math.atan2(
            sum(math.sin(p['robot_angle']) for p in cluster),
            sum(math.cos(p['robot_angle']) for p in cluster)
        )

        # 장애물 표면까지의 보수적인 거리: 군집 내 최소 거리
        distance = min(p['distance'] for p in cluster)

        return angle, distance

    # ======================================
    # 3) LiDAR 최단거리 장애물과 YOLO 결과 매칭
    # ======================================

    def apply_temporal_filter(self, current_angle, current_distance):

        # 최초 측정이면 현재값으로 초기화
        if self.filtered_angle is None:
            self.filtered_angle = current_angle
            self.filtered_distance = current_distance

        else:
            # 각도 EMA (원형 각도 계산)
            alpha = EMA_ALPHA

            sin_angle = (
                (1 - alpha) * math.sin(self.filtered_angle)
                + alpha * math.sin(current_angle)
            )

            cos_angle = (
                (1 - alpha) * math.cos(self.filtered_angle)
                + alpha * math.cos(current_angle)
            )

            self.filtered_angle = math.atan2(
                sin_angle,
                cos_angle
            )

            # 거리 필터
            # 장애물이 가까워지면 즉시 반영
            if current_distance < self.filtered_distance:
                self.filtered_distance = current_distance

            # 장애물이 멀어지면 EMA 적용
            else:
                self.filtered_distance = (
                    alpha * current_distance
                    + (1 - alpha) * self.filtered_distance
                )

        return self.filtered_angle, self.filtered_distance

    # ======================================
    # 타깃 연속성 판단
    # ======================================

    def is_same_target(self, current_angle, current_distance):

        # 이전 타깃이 없으면 새로운 타깃으로 판단
        if (
            self.previous_target_angle is None
            or self.previous_target_distance is None
        ):
            return False

        previous_angle_deg = math.degrees(
            self.previous_target_angle
        )

        current_angle_deg = math.degrees(
            current_angle
        )

        # 각도 차이 계산
        angle_difference = abs(
            math.degrees(
                normalize_angle(
                    current_angle - self.previous_target_angle
                )
            )
        )

        # 거리 차이 계산
        distance_difference = abs(
            current_distance - self.previous_target_distance
        )

        # 각도와 거리 모두 허용 범위 안이면 동일 타깃
        return (
            angle_difference <= TRACKING_ANGLE_THRESHOLD_DEG
            and distance_difference <= TRACKING_DISTANCE_THRESHOLD
        )

    def match_yolo_detection(self, obstacle_angle, detections):
        """
        LiDAR가 선정한 장애물 각도가 YOLO Bounding Box의 각도 범위에
        들어가는지 확인한다. 매칭 실패 시 None을 반환한다.
        """
        obstacle_angle_deg = math.degrees(obstacle_angle)
        margin = YOLO_MATCH_MARGIN_DEG

        matched = []

        for detection in detections:
            left_angle = detection['left_angle']
            right_angle = detection['right_angle']

            if (
                left_angle - margin
                <= obstacle_angle_deg
                <= right_angle + margin
            ):
                matched.append(detection)

        if not matched:
            return None

        # 겹치는 박스가 여러 개면 confidence가 가장 높은 탐지 결과 사용
        return max(matched, key=lambda d: d['confidence'])

    # ======================================
    # 4) 전체 센서 퓨전 처리
    # ======================================

    def process_fusion(self, detections):
        now = time.monotonic()

        # ==================================
        # YOLO 탐지 데이터 유효성 확인
        # ==================================
        detection_fresh = (
            len(detections) > 0
            and self.last_detection_time is not None
            and now - self.last_detection_time <= DETECTION_TIMEOUT
        )



        # LiDAR 데이터가 없거나 오래된 경우
        if (
            self.scan_data is None
            or now - self.last_scan_time > SCAN_TIMEOUT
        ):
            self.publish_invalid_distance()
            # LiDAR 데이터가 오래되면 안전을 위해 정지
            self.publish_cmd(0.0, 0.0)
            return

        if self.avoid_state == 'HANDOFF_REQUIRED':
            self.publish_cmd(0.0, 0.0)
            return

        scan = self.scan_data
        near_limit = max(LIDAR_NEAR_LIMIT_M, scan.range_min) + 0.005
        near_returns = [distance for distance in scan.ranges
                        if math.isfinite(distance) and 0.0 < distance <= near_limit]
        if near_returns:
            if now - self.near_limit_log_time >= 1.0:
                self.get_logger().warn(
                    f'[LIDAR NEAR LIMIT] stop: reported_min={min(near_returns):.3f} m '
                    f'measurement_floor={near_limit:.3f} m count={len(near_returns)}')
                self.near_limit_log_time = now
            self.publish_cmd(0.0, 0.0)
            return
        clusters = self.extract_lidar_clusters(scan)

        if not clusters:
            self.publish_invalid_distance()
            self.publish_candidate()
            self.pending_new = None
            # 최신 스캔에서 전방 장애물이 보이지 않으면 직진
            if self.person_stop_active:
                self.publish_cmd(0.0, 0.0)
                return
            if MAP_FILTER:
                if self.control_phase == 'STARTED' and (
                        self.avoid_state in ACTIVE_AVOID_STATES or self.avoid_state == 'BLOCKED'):
                    self.continue_active_avoidance(scan, now)
                else:
                    self.publish_cmd(0.0, 0.0)
            else:
                self.obstacle_lost()
            return

        # 각 군집의 거리와 방향 계산
        obstacle_candidates = []

        for cluster in clusters:
            cluster_angle, cluster_distance = self.get_cluster_info(cluster)

            obstacle_candidates.append({
                'cluster': cluster,
                'angle': cluster_angle,
                'distance': cluster_distance
            })

        # ==================================
        # LiDAR + YOLO 사람 감지 거리 확인
        # ==================================

        person_obstacle = None

        if detection_fresh:

            for candidate in obstacle_candidates:

                # LiDAR 장애물 방향과 YOLO 객체 방향 비교
                matched_detection = self.match_yolo_detection(
                    candidate['angle'],
                    detections
                )

                # 같은 방향에 사람이 있고 거리가 20cm 이하인지 확인
                if (
                    matched_detection is not None
                    and matched_detection['class_name'].strip().lower() == 'person'
                    and candidate['distance'] <= PERSON_STOP_DISTANCE
                ):
                    person_obstacle = (candidate, matched_detection)
                    break


        # ==================================
        # 사람 정지 처리
        # ==================================

        if person_obstacle is not None:

            candidate, person_detection = person_obstacle

            self.person_stop_active = True

            # 로봇 즉시 정지
            self.publish_cmd(0.0, 0.0)

            # 1초 간격으로 로그 출력
            if now - self.last_person_log_time >= 1.0:

                self.get_logger().warn(
                    f'[PERSON STOP] '
                    f'Distance: {candidate["distance"]:.2f} m | '
                    f'Angle: {math.degrees(candidate["angle"]):.1f} deg | '
                    f'Confidence: {person_detection["confidence"]:.2f}'
                )

                self.last_person_log_time = now

            return


        # 사람 정지 조건 해제
        if self.person_stop_active:

            if not detection_fresh:
                self.publish_cmd(0.0, 0.0)
                return
            self.person_stop_active = False
            if self.avoid_state not in ('FORWARD', 'BLOCKED'):
                if self.odom is not None:
                    x, y, yaw, _ = self.odom
                    self.reset_progress(x, y, yaw, time.monotonic())
                self.request_replan('Person cleared')

            self.get_logger().info(
                '[PERSON CLEARED] Resume obstacle avoidance'
            )

        # ==================================
        # 타깃 연속성 기반 장애물 선택
        # ==================================

        # Once this node owns motion and has selected the new obstacle, control
        # each fresh scan with the original geometric checks. Full map raycasting
        # takes longer than the 0.3 s command watchdog in Gazebo and must not
        # interleave zero commands with an active turn or arc.
        if MAP_FILTER and not (self.control_phase == 'STARTED' and
                               self.avoid_state in ACTIVE_AVOID_STATES):
            classified = []
            for candidate in obstacle_candidates:
                result = self.classify_cluster(candidate['cluster'], scan)
                if result is None:
                    if now - self.map_warning_time >= 1.0:
                        self.get_logger().warn(
                            '[MAP UNAVAILABLE] stopping until map and TF are ready: '
                            + self.map_tf_error[:180])
                        self.map_warning_time = now
                    self.publish_cmd(0.0, 0.0)
                    return
                candidate['map_match'] = result
                classified.append(candidate)
            new_candidates = [item for item in classified
                              if item['map_match'][0] == 'new']
            scan_key = (scan.header.stamp.sec, scan.header.stamp.nanosec)
            if new_candidates:
                nearest_new = min(new_candidates, key=lambda item: item['distance'])
                pending = self.pending_new
                if pending is None or scan_key != pending[2]:
                    count = (pending[1] + 1 if pending is not None and
                             abs(normalize_angle(nearest_new['angle'] - pending[0]))
                             <= math.radians(TRACKING_ANGLE_THRESHOLD_DEG) else 1)
                    self.pending_new = (nearest_new['angle'], count, scan_key)
            else:
                self.pending_new = None
            confirmed = (self.pending_new is not None and
                         self.pending_new[1] >= MAP_CONFIRM_SCANS)
            uncertain_near = any(
                item['map_match'][0] == 'uncertain' and
                item['distance'] <= AVOID_DISTANCE
                for item in classified)
            map_unknown = any(item['map_match'][0] == 'unknown' for item in classified)
            if now - self.map_log_time >= 1.0:
                summary = [{
                    'kind': item['map_match'][0],
                    'angle_deg': round(math.degrees(item['angle']), 1),
                    'range_m': round(item['distance'], 3),
                    'map_match_ratio': round(item['map_match'][1], 2),
                    'map_distance_m': (round(item['map_match'][2], 3)
                                       if math.isfinite(item['map_match'][2]) else None),
                    'map_point': item['map_match'][3],
                    'points': len(item['cluster']),
                    'protrusion_beams': item['map_match'][5],
                    'unmapped_beams': item['map_match'][6],
                    'map_range_bias_m': round(item['map_match'][7], 3),
                } for item in classified]
                record = {
                    'time_s': round(now, 3),
                    'scan_stamp': [scan.header.stamp.sec, scan.header.stamp.nanosec],
                    'lidar_pose_map': classified[0]['map_match'][4],
                    'state': self.avoid_state,
                    'decision': ('hold_uncertain' if uncertain_near or map_unknown else
                                 'avoid_new' if confirmed else
                                 'hold_pending' if new_candidates else
                                 'watch_uncertain' if any(item['map_match'][0] == 'uncertain'
                                                          for item in classified) else
                                 'hold_fixed'),
                    'confirmation_scans': self.pending_new[1] if self.pending_new else 0,
                    'clusters': summary,
                }
                line = json.dumps(record)
                self.get_logger().info('[OBSTACLE DECISION] ' + line)
                if self.decision_log is not None:
                    self.decision_log.write(line + '\n')
                self.map_log_time = now
            if not new_candidates:
                self.publish_candidate()
            if uncertain_near or map_unknown:
                self.publish_cmd(0.0, 0.0)
                return
            if new_candidates and not confirmed and self.avoid_state == 'FORWARD':
                self.publish_cmd(0.0, 0.0)
                return
            obstacle_candidates = new_candidates
            if not obstacle_candidates:
                if self.control_phase == 'STARTED' and (
                        self.avoid_state in ACTIVE_AVOID_STATES or self.avoid_state == 'BLOCKED'):
                    self.continue_active_avoidance(scan, now)
                else:
                    self.previous_target_angle = None
                    self.previous_target_distance = None
                    self.filtered_angle = None
                    self.filtered_distance = None
                    self.publish_cmd(0.0, 0.0)
                return

        # 가장 가까운 장애물
        nearest_obstacle = min(
            obstacle_candidates,
            key=lambda item: item['distance']
        )

        selected_obstacle = nearest_obstacle

        # 이전 타깃이 존재하면 연속성 확인
        if self.previous_target_angle is not None:

            previous_target = min(
                obstacle_candidates,
                key=lambda item: abs(
                    math.degrees(
                        normalize_angle(
                            item['angle'] - self.previous_target_angle
                        )
                    )
                )
            )

            angle_difference = abs(
                math.degrees(
                    normalize_angle(
                        previous_target['angle'] - self.previous_target_angle
                    )
                )
            )

            distance_difference = abs(
                previous_target['distance'] - self.previous_target_distance
            )

            same_target = (
                angle_difference <= TRACKING_ANGLE_THRESHOLD_DEG
                and distance_difference <= TRACKING_DISTANCE_THRESHOLD
            )

            if same_target:

                # 기존 타깃을 유지하되,
                # 새로운 장애물이 충분히 가까우면 타깃 전환
                if (
                    nearest_obstacle['distance']
                    < previous_target['distance'] - TARGET_SWITCH_DISTANCE_MARGIN
                ):
                    selected_obstacle = nearest_obstacle
                else:
                    selected_obstacle = previous_target

        # 선택된 장애물의 각도와 거리 가져오기
        obstacle_angle = selected_obstacle['angle']
        obstacle_distance = selected_obstacle['distance']
        gap = self.obstacle_body_gap(obstacle_angle, obstacle_distance)
        self.publish_candidate(gap <= HANDOFF_DISTANCE, obstacle_angle, obstacle_distance)

        # ==================================
        # 타깃 전환 여부 확인
        # ==================================

        target_switched = False

        if self.previous_target_angle is not None:

            angle_difference = abs(
                math.degrees(
                    normalize_angle(
                        obstacle_angle - self.previous_target_angle
                    )
                )
            )

            distance_difference = abs(
                obstacle_distance - self.previous_target_distance
            )

            if (
                angle_difference > TRACKING_ANGLE_THRESHOLD_DEG
                or distance_difference > TRACKING_DISTANCE_THRESHOLD
            ):
                target_switched = True

        # 새로운 타깃이면 기존 EMA 초기화
        if target_switched:
            self.filtered_angle = None
            self.filtered_distance = None

            self.get_logger().info(
                'Target Switched - EMA Reset'
            )

        # 시간적 안정화 적용
        obstacle_angle, obstacle_distance = self.apply_temporal_filter(
            obstacle_angle,
            obstacle_distance
        )

        # ==================================
        # 이전 타깃 정보 갱신
        # ==================================

        self.previous_target_angle = obstacle_angle
        self.previous_target_distance = obstacle_distance

        # YOLO 탐지 결과가 오래되었으면 객체 분류 없이 LiDAR 장애물로 처리
        matched_detection = None
        if detection_fresh:
            matched_detection = self.match_yolo_detection(
                obstacle_angle,
                detections
            )

        if matched_detection is not None:
            object_name = matched_detection['class_name']
            confidence = matched_detection['confidence']
            yolo_status = f'{object_name} ({confidence:.2f})'
        else:
            object_name = 'Unknown'
            yolo_status = 'Unclassified obstacle'

        # 최종 타깃 각도 발행: 로봇 기준 전방 0도, 오른쪽 양수
        angle_msg = Float32()
        angle_msg.data = float(math.degrees(obstacle_angle))
        self.angle_pub.publish(angle_msg)

        # 거리 발행
        distance_msg = Float32()
        distance_msg.data = float(obstacle_distance)
        self.distance_pub.publish(distance_msg)

        # 로봇 기준 좌표 계산
        point = PointStamped()
        point.header.stamp = self.get_clock().now().to_msg()
        point.header.frame_id = scan.header.frame_id

        # PointStamped는 scan.header.frame_id(LiDAR 프레임)이므로
        # 로봇 기준 각도가 아닌 LiDAR 원본 각도로 좌표를 계산
        obstacle_lidar_angle = robot_to_lidar_angle(obstacle_angle)
        point.point.x = obstacle_distance * math.cos(obstacle_lidar_angle)
        point.point.y = obstacle_distance * math.sin(obstacle_lidar_angle)
        point.point.z = 0.0

        self.point_pub.publish(point)
        self.target_valid = True

        # YOLO 클래스와 관계없이 LiDAR 장애물의 각도/거리로 회피
        if (MAP_FILTER and self.control_phase == 'STARTED' and
                self.avoid_state == 'FORWARD' and
                obstacle_distance <= AVOID_DISTANCE):
            self.remember_target_map(selected_obstacle)
            target = self.active_target_map
            if (self.local_precheck_target is None or
                    math.dist(target, self.local_precheck_target) > 0.08):
                ok, reason, expanded = self.precheck_local_route(selected_obstacle, scan)
                self.get_logger().info(
                    f'[LOCAL PRECHECK] result={reason} expanded={expanded} '
                    f'clearance={LOCAL_CLEARANCE_M:.3f} m '
                    f'lateral_limit={LOCAL_LATERAL_M:.3f} m')
                if not ok:
                    self.require_handoff(reason, target, expanded)
                    return
                self.local_precheck_target = target
                if self.odom is not None:
                    self.local_origin = self.odom[:3]
        if self.control_phase != 'STARTED':
            return
        self.control_obstacle(obstacle_angle, obstacle_distance)

        self.get_logger().info(
            f'Nearest LiDAR Obstacle | '
            f'Angle: {math.degrees(obstacle_angle):.1f} deg | '
            f'Distance: {obstacle_distance:.2f} m | '
            f'YOLO: {yolo_status} | '
            f'Cluster Points: {len(selected_obstacle["cluster"])}'
        )


# ==========================================
# 5. Gazebo LiDAR 단독 시연 실행
# ==========================================

def main():
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = SensorFusion()
    executor = MultiThreadedExecutor(num_threads=3)
    executor.add_node(node)
    node.get_logger().info('LiDAR-only avoidance: YOLO/person detection disabled')
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.publish_cmd(0.0, 0.0)
        executor.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
