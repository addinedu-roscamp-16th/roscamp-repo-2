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
from rclpy.duration import Duration
from rclpy.time import Time
from tf2_ros import Buffer, TransformListener, TransformException
from pode_avoidance.footprint_geometry import signed_footprint_distance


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
ALIGN_TOL = math.radians(10)  # 12-16: 3°는 합류 정렬이 잘 안 맞아 넓힘. Nav2 제자리 회전 시작(29°)보다 작게
DIST_TOL = 0.005
REJOIN_POS_TOL = 0.10  # 12-16: 합류점 3 cm는 0.15~0.25 m 걸음으로 맞추기 어려워 넓힘. 나머지는 Nav2가 맞춘다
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
# 묶음 점 가운데 이 비율 이상이 지도보다 튀어나오면, 지도 칸 가까이 있어도(벽에 붙은 상자) new로 본다
MAP_PROTRUSION_FRACTION = float(os.getenv('AMR_MAP_PROTRUSION_FRACTION', '0.8'))
MAP_CONFIRM_SCANS = 3
# 스캔 시각의 TF가 아직 안 왔으면 이만큼 기다린다(0이면 기다리지 않음). 회피가 되면 줄인다
MAP_TF_WAIT_S = float(os.getenv('AMR_MAP_TF_WAIT_S', '0.5'))
# 12-21: 회피 끝 합류 확인에서 스캔 시각 TF가 늦으면 바로 실패하지 않는다. 가장 최근 TF(이만큼 안의 것)로
# 보고, 그것도 없으면 REJOIN_TF_WAIT_S까지 멈춘 채 다시 본다(실물 17:58 TF 0.68 s 늦어 REJOIN_TF_UNAVAILABLE)
REJOIN_TF_WAIT_S = 2.0
REJOIN_TF_MAX_AGE_S = 2.0
# 판단 시간 요약 로그 간격(s)
TIMING_LOG_S = 5.0
# ---- 통과 폭 문(12-17): 새 장애물 옆 틈이 넓으면 Nav2에 맡기고, 좁을 때만 바퀴를 달라고 한다 ----
# 0이면 예전처럼 새 장애물이 가까우면 늘 요청한다
WIDTH_GATE = os.getenv('AMR_WIDTH_GATE', '1') == '1'
# 장애물 옆 틈(장애물 끝에서 바깥 경계까지)이 이 값 이하인 쪽만 있으면 좁다고 본다. Nav2 몸 폭 0.112 m + 여유
NARROW_GAP_M = float(os.getenv('AMR_NARROW_GAP_M', '0.20'))
WIDTH_CONFIRM_SCANS = 3     # 좁음이 연속으로 이만큼 스캔에서 보여야 요청한다
GAP_DEPTH_M = 0.10          # 앞면만 보이는 장애물의 깊이를 이만큼으로 본다(틈을 재는 x 구간)
GAP_SIDE_M = 0.35           # 장애물 끝에서 옆으로 이만큼까지 경계를 찾는다
GAP_MIN_FREE_BEAMS = 2      # 경계가 없을 때 이만큼 빔이 옆 칸을 지나가야 열렸다고 본다
GAP_MAP_RADIUS_M = 0.6      # 이 반경 안의 지도 벽 칸도 경계로 쓴다(라이다가 가린 벽)
# 넓다고 넘기지 않았는데 장애물 앞에서 바퀴가 이만큼 서 있으면(Nav2가 못 지나감) 폭과 관계없이 요청한다
STALL_HANDOFF_S = float(os.getenv('AMR_STALL_HANDOFF_S', '2.0'))
# Only for the isolated one_pode scene. A real fleet zone grant must replace this.
DEMO_ZONE_APPROVED = os.getenv('AMR_DEMO_ZONE_APPROVED', '0') == '1'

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


def median_small(values):
    """np.median과 같은 값(홀수면 가운데, 짝수면 가운데 둘의 평균)을 numpy 호출 없이 낸다(점마다 불려 Pi에서 무거웠음)."""
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return float((ordered[middle - 1] + ordered[middle]) / 2)


def cast_map_rays(scan, cells, resolution, origin, lidar):
    """카메라 시야 안 빔마다 지도 위로 광선을 쏴, 지도가 예상하는 거리와 측정 거리를 비교한다.

    돌려주는 것: (residuals {빔: 예상 - 측정}, 지도에 없는 곳에서 돌아온 빔, 지도 밖·모르는 칸으로 나간 빔).
    빔마다 0.5칸 간격으로 칸을 하나씩 보던 Python 반복(12-17 Pi에서 판단 1.2 ~ 1.9 s)을
    numpy 배열 한 번으로 바꿨다. 간격 · 최대 거리 · 판정과 결과 값은 예전 반복과 같다.
    """
    origin_x, origin_y, origin_yaw = origin
    lidar_x, lidar_y, yaw = lidar
    height, width = cells.shape
    max_range = min(scan.range_max, 2.0)
    step = resolution / 2
    travels = []
    travel = scan.range_min
    while travel <= max_range:          # 예전 반복과 같은 덧셈 순서로 거리 칸을 만든다
        travels.append(travel)
        travel += step
    indices, observed, cos_h, sin_h = [], [], [], []
    for index, value in enumerate(scan.ranges):
        if not math.isfinite(value) or not scan.range_min <= value <= scan.range_max:
            continue
        raw_angle = scan.angle_min + index * scan.angle_increment
        if abs(math.degrees(lidar_to_robot_angle(raw_angle))) > CAMERA_HALF_FOV_DEG:
            continue
        heading = yaw + raw_angle
        indices.append(index)
        observed.append(value)
        cos_h.append(math.cos(heading))
        sin_h.append(math.sin(heading))
    residuals = {}
    unmapped_returns = set()
    uncertain = set()
    if not indices:
        return residuals, unmapped_returns, uncertain
    if not travels:
        unmapped_returns.update(i for i, v in zip(indices, observed) if v < max_range)
        return residuals, unmapped_returns, uncertain
    t = np.asarray(travels)[None, :]
    x = lidar_x + t * np.asarray(cos_h)[:, None]
    y = lidar_y + t * np.asarray(sin_h)[:, None]
    dx, dy = x - origin_x, y - origin_y
    co, so = math.cos(origin_yaw), math.sin(origin_yaw)
    col = np.floor((co * dx + so * dy) / resolution)
    row = np.floor((-so * dx + co * dy) / resolution)
    inside = (row >= 0) & (row < height) & (col >= 0) & (col < width)
    value = np.full(row.shape, -1, dtype=np.int16)
    value[inside] = cells[row[inside].astype(np.intp), col[inside].astype(np.intp)]
    left = ~inside | (value < 0)
    occupied = value >= 65
    event = left | occupied
    first = np.argmax(event, axis=1)
    hit = event[np.arange(len(indices)), first]
    for beam, index in enumerate(indices):
        if not hit[beam]:
            if observed[beam] < max_range:
                unmapped_returns.add(index)
        elif occupied[beam, first[beam]]:
            residuals[index] = travels[first[beam]] - observed[beam]
        else:
            uncertain.add(index)
    return residuals, unmapped_returns, uncertain


def scan_rays_robot(scan):
    """스캔 빔을 로봇 좌표(x 앞, y 왼쪽)로. (x, y, dx, dy, reach, hit) 배열.

    로봇 점 = LIDAR - r (cos a, sin a) (라이다가 180° 돌아 달림, lidar_to_robot_angle과 같다).
    reach는 반사점까지 거리, 무반사(+inf)나 최대 거리 너머는 inf, 못 쓰는 값은 nan.
    """
    r = np.asarray(scan.ranges, dtype=float)
    raw = scan.angle_min + np.arange(r.size) * scan.angle_increment
    dx, dy = -np.cos(raw), -np.sin(raw)
    hit = np.isfinite(r) & (r >= scan.range_min) & (r <= scan.range_max)
    through = np.isposinf(r) | (np.isfinite(r) & (r > scan.range_max))
    reach = np.where(hit, r, np.where(through, np.inf, np.nan))
    rr = np.where(hit, r, 0.0)
    return LIDAR_X + rr * dx, LIDAR_Y + rr * dy, dx, dy, reach, hit


def free_beams(rays, x0, x1, y0, y1, range_max):
    """상자 [x0,x1]x[y0,y1]을 끝까지 지나간(그 너머에서 반사되거나 무반사) 빔 수."""
    _, _, dx, dy, reach, _ = rays
    with np.errstate(divide='ignore', invalid='ignore'):
        tx0, tx1 = (x0 - LIDAR_X) / dx, (x1 - LIDAR_X) / dx
        ty0, ty1 = (y0 - LIDAR_Y) / dy, (y1 - LIDAR_Y) / dy
        t_in = np.maximum(np.minimum(tx0, tx1), np.minimum(ty0, ty1))
        t_out = np.minimum(np.maximum(tx0, tx1), np.maximum(ty0, ty1))
        crosses = np.isfinite(t_in) & np.isfinite(t_out) & (t_out > np.maximum(t_in, 0.0))
        passed = crosses & (t_out <= range_max) & (reach >= t_out)
    return int(np.count_nonzero(passed))


def side_gaps(obstacle, boundary, rays=None, range_max=math.inf):
    """새 장애물 좌우의 틈(m). 로봇 좌표, y 왼쪽 양수.

    obstacle: 장애물 점 (N,2). boundary: 그 밖의 점(다른 반사점 · 지도 벽 칸) (M,2).
    장애물의 x 구간(앞면부터 보이는 뒤 끝, 적어도 GAP_DEPTH_M)에서 장애물 끝 바깥으로
    GAP_SIDE_M 안의 가장 가까운 경계까지를 그쪽 틈으로 본다. 경계가 없으면 빔이 그 칸을
    지나갔는지로 'open'(inf) · 'unknown'(None)을 가른다.
    돌려줌: {'left', 'right', 'passable'}. passable은 두 쪽 중 넓은 값, 둘 다 모르면 None.
    """
    obstacle = np.asarray(obstacle, dtype=float).reshape(-1, 2)
    boundary = np.asarray(boundary, dtype=float).reshape(-1, 2)
    x0 = float(obstacle[:, 0].min())
    x1 = max(float(obstacle[:, 0].max()), x0 + GAP_DEPTH_M)
    inside = boundary[(boundary[:, 0] >= x0) & (boundary[:, 0] <= x1)]
    out = {}
    for name, sign in (('left', 1.0), ('right', -1.0)):
        edge = float((sign * obstacle[:, 1]).max())
        lateral = sign * inside[:, 1] - edge
        near = lateral[(lateral > 0.0) & (lateral <= GAP_SIDE_M)]
        if near.size:
            out[name] = float(near.min())
            continue
        if rays is None:
            out[name] = None
            continue
        y0, y1 = sorted((sign * edge, sign * (edge + GAP_SIDE_M)))
        out[name] = (math.inf if free_beams(rays, x0, x1, y0, y1, range_max) >= GAP_MIN_FREE_BEAMS
                     else None)
    known = [v for v in (out['left'], out['right']) if v is not None]
    out['passable'] = max(known) if known else None
    return out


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
        self.rejoin_tf_since = None   # 12-21: 합류 확인 TF를 기다리기 시작한 때
        self.odom_speed = None
        self.last_candidate_at = 0.0
        self.status_report = None
        self.status_timer = self.create_timer(0.2, self.publish_status)
        self.avoid_state = 'FORWARD'
        self.handoff_reason = None
        self.avoid_direction = 0.0
        self.avoid_started = 0.0
        self.last_dry_log = 0.0
        self.odom = None
        self.last_odom_time = 0.0
        self.odom_sub = self.create_subscription(
            Odometry, ODOM_TOPIC, self.odom_callback, qos_profile_sensor_data,
            callback_group=self.sensor_group)
        self.static_map = None
        self.map_occupied = np.zeros((0, 2))
        self.width = self.new_width_track()
        self.width_log_time = 0.0
        self.scan_reference_cache = None
        self.pending_new = None
        self.map_log_time = 0.0
        self.map_warning_time = 0.0
        self.map_tf_error = ''
        self.last_tf_wait_s = 0.0
        self.timing = self.new_timing()
        self.timing_log_time = time.monotonic()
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
        # 통과 폭 문이 경계로 쓰는 벽 칸 가운데(지도 좌표)
        rows, cols = np.nonzero(cells >= 65)
        o = msg.info.origin
        oyaw = math.atan2(2 * (o.orientation.w * o.orientation.z + o.orientation.x * o.orientation.y),
                          1 - 2 * (o.orientation.y ** 2 + o.orientation.z ** 2))
        lx, ly = (cols + 0.5) * msg.info.resolution, (rows + 0.5) * msg.info.resolution
        self.map_occupied = np.column_stack((
            o.position.x + math.cos(oyaw) * lx - math.sin(oyaw) * ly,
            o.position.y + math.sin(oyaw) * lx + math.cos(oyaw) * ly))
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
            started = time.monotonic()
            try:
                transform = self.tf_buffer.lookup_transform(
                    map_frame, scan.header.frame_id, stamp,
                    timeout=Duration(seconds=MAP_TF_WAIT_S))
            finally:
                self.last_tf_wait_s = time.monotonic() - started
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

        residuals, unmapped_returns, uncertain = cast_map_rays(
            scan, cells, info.resolution, (origin.position.x, origin.position.y, origin_yaw),
            (translation.x, translation.y, yaw))
        smoothed = {}
        for index in residuals:
            nearby = [residuals[(index + offset) % len(scan.ranges)]
                      for offset in range(-2, 3)
                      if (index + offset) % len(scan.ranges) in residuals]
            if len(nearby) >= 3:
                smoothed[index] = median_small(nearby)
        baseline = float(np.percentile(list(smoothed.values()), 25)) if smoothed else 0.0
        reference = (map_cell, smoothed, baseline, unmapped_returns, uncertain,
                     (translation.x, translation.y, yaw),
                     (round(translation.x, 3), round(translation.y, 3),
                      round(math.degrees(yaw), 1)))
        self.scan_reference_cache = (key, reference)
        return reference

    @staticmethod
    def new_timing():
        return {'calls': 0, 'scans': set(), 'map_unavailable': 0,
                'scan_age_s': [], 'prep_s': [], 'tf_wait_s': [], 'classify_s': []}

    def record_timing(self, scan_key, values, unavailable):
        timing = self.timing
        timing['calls'] += 1
        timing['scans'].add(scan_key)
        timing['map_unavailable'] += unavailable
        for name, value in values.items():
            timing[name].append(value)
        now = time.monotonic()
        if now - self.timing_log_time < TIMING_LOG_S:
            return
        def stats(items):
            if not items:
                return None
            items = sorted(items)
            return {'median': round(items[len(items) // 2], 3), 'max': round(items[-1], 3)}
        record = {
            'window_s': round(now - self.timing_log_time, 1),
            'calls': timing['calls'],
            'scans': len(timing['scans']),
            'map_unavailable': timing['map_unavailable'],
            **{name: stats(timing[name])
               for name in ('scan_age_s', 'prep_s', 'tf_wait_s', 'classify_s')},
        }
        self.get_logger().info('[AVOID TIMING] ' + json.dumps(record))
        self.timing = self.new_timing()
        self.timing_log_time = now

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
        protruding_total = 0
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
                protruding_total += 1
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
        protrusion_fraction = protruding_total / len(cluster) if cluster else 0.0
        if valid != len(cluster) or any(point['index'] in uncertain for point in cluster):
            kind = 'unknown'
        elif (anomaly and ratio >= MAP_MATCH_RATIO and
              protrusion_fraction < MAP_PROTRUSION_FRACTION):
            kind = 'uncertain'
        elif anomaly:
            kind = 'new'
        else:
            kind = 'fixed'
        return (kind, ratio, nearest, closest_point, lidar_pose,
                max_run, max_open_run, baseline, protrusion_fraction)

    # ---- 통과 폭 문 ----
    @staticmethod
    def new_width_track():
        return {'scan': None, 'narrow': 0, 'gaps': None, 'verdict': None, 'stall_since': None,
                'reason': None, 'want': None}

    def obstacle_gaps(self, selected, scan):
        """선택된 새 장애물의 좌우 틈. 지도나 TF가 없으면 None."""
        reference = self.map_reference(scan)
        if reference is None:
            return None
        _, residuals, baseline, unmapped, _, (lx, ly, yaw), _ = reference
        rays = scan_rays_robot(scan)
        x, y, _, _, _, hit = rays
        cluster = selected['cluster']
        # 지도보다 튀어나온 점만 장애물로 본다(벽에 붙은 상자면 벽 점은 경계가 된다)
        own = [p['index'] for p in cluster
               if p['index'] in unmapped or
               residuals.get(p['index'], -math.inf) - baseline >= MAP_PROTRUSION_M]
        if not own:
            own = [p['index'] for p in cluster]
        mask = np.zeros(len(scan.ranges), dtype=bool)
        mask[own] = True
        obstacle = np.column_stack((x[mask & hit], y[mask & hit]))
        if not len(obstacle):
            return None
        others = np.column_stack((x[~mask & hit], y[~mask & hit]))
        walls = self.map_occupied
        if len(walls):
            dxm, dym = walls[:, 0] - lx, walls[:, 1] - ly
            close = dxm * dxm + dym * dym <= GAP_MAP_RADIUS_M ** 2
            c, sn = math.cos(yaw), math.sin(yaw)
            px = c * dxm[close] + sn * dym[close]
            py = -sn * dxm[close] + c * dym[close]
            others = np.vstack((others, np.column_stack((LIDAR_X - px, LIDAR_Y - py))))
        return side_gaps(obstacle, others, rays, scan.range_max)

    def width_gate(self, selected, scan, now):
        """가까운 새 장애물에 바퀴를 달라고 할지. (요청, 이유)."""
        if not WIDTH_GATE or not MAP_FILTER or 'map_match' not in selected:
            return True, 'gate_off'
        track = self.width
        key = (scan.header.stamp.sec, scan.header.stamp.nanosec)
        if key != track['scan']:
            track['scan'] = key
            gaps = self.obstacle_gaps(selected, scan)
            track['gaps'] = gaps
            passable = gaps['passable'] if gaps else None
            verdict = ('unknown' if passable is None else
                       'narrow' if passable <= NARROW_GAP_M else 'wide')
            track['verdict'] = verdict
            track['narrow'] = track['narrow'] + 1 if verdict == 'narrow' else 0
        if self.is_stopped():
            track['stall_since'] = track['stall_since'] or now
        else:
            track['stall_since'] = None
        stall = now - track['stall_since'] if track['stall_since'] is not None else 0.0
        if track['narrow'] >= WIDTH_CONFIRM_SCANS:
            want, reason = True, 'narrow'
        elif track['verdict'] == 'unknown':
            want, reason = True, 'unknown'
        elif stall >= STALL_HANDOFF_S:
            want, reason = True, 'stalled'
        else:
            want, reason = False, track['verdict']
        changed = reason != track['reason'] or want != track.get('want')
        if changed or now - self.width_log_time >= 1.0:
            gaps = track['gaps'] or {}
            def m(v):
                return None if v is None else ('open' if v == math.inf else round(v, 3))
            self.get_logger().info('[WIDTH GATE] ' + json.dumps({
                'handoff': want, 'reason': reason, 'passable_m': m(gaps.get('passable')),
                'left_m': m(gaps.get('left')), 'right_m': m(gaps.get('right')),
                'narrow_scans': track['narrow'], 'stall_s': round(stall, 1),
                'narrow_gap_m': NARROW_GAP_M, 'changed': changed}))
            self.width_log_time = now
        track['reason'] = reason
        track['want'] = want
        return want, reason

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
        if self.avoid_state != 'BLOCKED':
            self.get_logger().warn(f'[BLOCKED] {reason}')
        self.avoid_state = 'BLOCKED'
        self.set_status('FAILED', reason)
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
                self.rejoin_tf_since = None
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
                # 12-16: 실패(BLOCKED) · 인계 요청 상태가 남으면 다음 회피 요청을 받아도 움직이지 않는다.
                # 다음 회피는 FORWARD에서 새로 시작한다(실패 기억은 회피 시작 때 비운다)
                self.avoid_state = 'FORWARD'
                self.handoff_reason = None
                self.avoid_direction = 0.0
                self.reference_yaw = None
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

    def rejoin_lidar_pose(self):
        """12-21: 합류 확인용 지도 위 라이다 자세 (x, y, yaw).
        스캔 시각 TF → 없으면 가장 최근 TF(REJOIN_TF_MAX_AGE_S 안) → 그것도 없으면 멈춘 채 다시 보고,
        REJOIN_TF_WAIT_S가 지나면 REJOIN_TF_UNAVAILABLE로 인계를 요청한다."""
        reference = self.map_reference(self.scan_data)
        if reference is not None:
            self.rejoin_tf_since = None
            return reference[5]
        map_frame = self.static_map[2]
        try:
            transform = self.tf_buffer.lookup_transform(
                map_frame, self.scan_data.header.frame_id, Time())
            age = (self.get_clock().now().nanoseconds
                   - Time.from_msg(transform.header.stamp).nanoseconds) / 1e9
            if age > REJOIN_TF_MAX_AGE_S:
                raise TransformException(f'latest TF is {age:.2f} s old')
        except TransformException as error:
            self.map_tf_error = str(error)
        else:
            t, q = transform.transform.translation, transform.transform.rotation
            yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
            self.get_logger().info(f'[REJOIN TF] scan-time TF missing, using latest TF ({age:.2f} s old)')
            self.rejoin_tf_since = None
            return (t.x, t.y, yaw)
        now = time.monotonic()
        if self.rejoin_tf_since is None:
            self.rejoin_tf_since = now
            self.get_logger().warn(f'[REJOIN TF] no map TF, waiting up to {REJOIN_TF_WAIT_S:.0f} s: '
                                   + self.map_tf_error[:160])
        self.publish_cmd(0.0, 0.0)
        if now - self.rejoin_tf_since >= REJOIN_TF_WAIT_S:
            self.rejoin_tf_since = None
            self.require_handoff('REJOIN_TF_UNAVAILABLE')
        return None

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
            # 12-17: 무진행 감시는 움직이라고 한 뒤부터 센다. 서서 길 찾던 시간(Pi에서 15 s)은 빼고,
            # 계획이 정해진 지금(탐색이 끝난 시각)을 기준점으로 다시 잡는다
            self.reset_progress(x, y, yaw, time.monotonic())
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
                        self.require_handoff('REJOIN_UNAVAILABLE')
                        return
                    pose = self.rejoin_lidar_pose()
                    if pose is None:
                        return   # TF를 기다리는 중(멈춤) 또는 2 s 넘어 인계 요청
                    lx, ly, lidar_yaw = pose
                    base_yaw = normalize_angle(lidar_yaw - math.pi)
                    bx = lx + 0.017 * math.cos(base_yaw)
                    by = ly + 0.017 * math.sin(base_yaw)
                    rx, ry, rh = self.rejoin_pose
                    # 12-16: 제어 루프의 yaw · reference_yaw는 odom 방향이다. 지도 방향을 넣을 때는
                    # 지금 지도 방향과 odom 방향의 차이만큼 빼서 odom 방향으로 바꾼다
                    map_to_odom = normalize_angle(base_yaw - yaw)
                    # 12-16: 경로 진행 방향으로 합류점을 이미 지났으면 되돌아가지 않고 방향 정렬만 한다
                    passed = (bx - rx) * math.cos(rh) + (by - ry) * math.sin(rh) > 0.0
                    if not passed and math.hypot(rx - bx, ry - by) > REJOIN_POS_TOL:
                        self.reference_yaw = normalize_angle(
                            math.atan2(ry - by, rx - bx) - map_to_odom)
                        self.request_replan('Continue to rejoin point')
                        return
                    heading_error = normalize_angle(rh - base_yaw)
                    if abs(heading_error) > ALIGN_TOL:
                        self.reference_yaw = normalize_angle(rh - map_to_odom)
                        self.avoid_state = 'ALIGN'
                        return
                    if not self.is_stopped():
                        return
                    self.avoid_state = 'FORWARD'
                    self.control_phase = 'FINISHED'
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
        clusters = self.extract_lidar_clusters(scan)

        if not clusters:
            self.publish_invalid_distance()
            self.publish_candidate()
            self.pending_new = None
            self.width = self.new_width_track()
            # 최신 스캔에서 전방 장애물이 보이지 않으면 직진
            if self.person_stop_active:
                self.publish_cmd(0.0, 0.0)
                return
            if self.control_phase == 'STARTED':
                self.obstacle_lost()
            else:
                self.publish_cmd(0.0, 0.0)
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

        # Map classification is only used to request control for a new object.
        # After START, the original LiDAR avoidance drives without map gates.
        if MAP_FILTER and self.control_phase != 'STARTED':
            classify_started = time.monotonic()
            scan_age = (self.get_clock().now() - Time.from_msg(scan.header.stamp)).nanoseconds / 1e9
            self.last_tf_wait_s = 0.0
            classified = []
            for candidate in obstacle_candidates:
                result = self.classify_cluster(candidate['cluster'], scan)
                if result is None:
                    self.record_timing(
                        (scan.header.stamp.sec, scan.header.stamp.nanosec),
                        {'scan_age_s': scan_age, 'tf_wait_s': self.last_tf_wait_s}, 1)
                    if now - self.map_warning_time >= 1.0:
                        self.get_logger().warn(
                            '[MAP UNAVAILABLE] stopping until map and TF are ready: '
                            + self.map_tf_error[:180])
                        self.map_warning_time = now
                    self.publish_cmd(0.0, 0.0)
                    return
                candidate['map_match'] = result
                classified.append(candidate)
            timing = {
                'scan_age_s': round(scan_age, 3),
                'prep_s': round(classify_started - now, 3),
                'tf_wait_s': round(self.last_tf_wait_s, 3),
                'classify_s': round(time.monotonic() - classify_started - self.last_tf_wait_s, 3),
            }
            self.record_timing((scan.header.stamp.sec, scan.header.stamp.nanosec), timing, 0)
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
                    'protrusion_fraction': round(item['map_match'][8], 2),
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
                    'timing': timing,
                }
                line = json.dumps(record)
                self.get_logger().info('[OBSTACLE DECISION] ' + line)
                if self.decision_log is not None:
                    self.decision_log.write(line + '\n')
                self.map_log_time = now
            if not new_candidates:
                self.publish_candidate()
                self.width = self.new_width_track()
            if uncertain_near or map_unknown:
                self.publish_cmd(0.0, 0.0)
                return
            if new_candidates and not confirmed and self.avoid_state == 'FORWARD':
                self.publish_cmd(0.0, 0.0)
                return
            obstacle_candidates = new_candidates
            if not obstacle_candidates:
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
        want = False
        if self.control_phase == 'STARTED':
            # 회피하는 동안 선 시간은 Nav2가 못 지나간 시간이 아니다. 끝나면 새로 센다
            self.width['stall_since'] = None
        elif gap <= HANDOFF_DISTANCE:
            # 12-17: 옆 틈이 넓으면 Nav2가 돌아가게 두고, 좁거나 모르거나 Nav2가 멈추면 요청한다
            want, _ = self.width_gate(selected_obstacle, scan, now)
        else:
            self.width = self.new_width_track()
        self.publish_candidate(want, obstacle_angle, obstacle_distance)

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
