"""회피 판단 (ROS를 import하지 않음). 회피 문제정의 4.1 · 4.4.

원본 `sensor_fusion_avoid_learn_fleet.py`(#22, 62e9ec4)의 판단 부분을 값 · 순서 그대로 옮겼다(R1).
행 번호는 그 파일 기준이다. 원본과 달라진 곳은 "달라짐:" 주석에 적었다.

- 각도(R2): 안과 밖 모두 ROS 관례, 로봇 정면 0 · 왼쪽 + · 라디안. 원본은 오른쪽 + · 도였다.
  원본 각도와는 부호만 반대이고 크기는 같다. 회피 방향(왼쪽 장애물이면 오른쪽으로 회전)은 그대로다.
- 시각은 모두 초(float). `now` · `*_received_at`은 같은 단조 시계, `stamp`는 메시지 stamp다.
- 출력: `step()`이 돌려주는 `Output` 하나. 바퀴 명령은 `Output.cmd`(enable이 false면 None)뿐이고,
  실제 발행은 노드의 `publish_output` 한 곳에서 한다(R5).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# ---- 상태 (R6) ----
DISABLED = "DISABLED"
FORWARD = "FORWARD"
AVOID = "AVOID"
PERSON_STOP = "PERSON_STOP"
NO_SCAN = "NO_SCAN"
NO_CAMERA = "NO_CAMERA"
ERROR = "ERROR"

# ---- 판단 결과 class_id (R10) ----
PERSON = "person"
ROBOT = "robot"
OBJECT = "object"
UNKNOWN = "unknown"
CAMERA_LOST = "camera_lost"
SCAN_LOST = "scan_lost"
# 모델(models/best.pt) 클래스 이름 → R10 class_id. 회피 S3에서 model.names로 확인:
# {0: 'person', 1: 'amr_pode', 2: 'cart'} → person / robot / object. 목록에 없는 이름도 object
ROBOT_CLASS_NAMES = ("amr_pode",)

PERSON_LOG_PERIOD_S = 1.0   # 612행: 사람 정지 로그 1초 간격


@dataclass
class FusionParams:
    """원본 declare_parameter 기본값(104 ~ 121행) 그대로 + 문서 4.3에서 더한 것."""
    camera_hfov_deg: float = 62.0
    cluster_distance_threshold: float = 0.15
    cluster_min_points: int = 2
    cluster_max_gap_deg: float = 1.5
    yolo_match_margin_deg: float = 3.0
    detection_timeout: float = 1.0
    scan_timeout: float = 1.0
    ema_alpha: float = 0.3
    tracking_angle_threshold_deg: float = 8.0
    tracking_distance_threshold: float = 0.30
    target_switch_distance_margin: float = 0.07
    linear_speed: float = 0.05
    avoid_angular_speed: float = 0.35
    avoid_distance: float = 0.15
    release_distance: float = 0.20
    person_stop_distance: float = 0.20
    # ---- 문서 4.3에서 더함 ----
    lidar_yaw_deg: float = 180.0    # 라이다 0°가 로봇 정면과 이루는 각(원본 78행이 전제, 회피 S0 확인)
    image_timeout: float = 0.5      # R4: 영상이 이만큼 안 오면 NO_CAMERA
    detect_range_m: float = 1.0     # R10에 넣을 덩어리의 최대 거리


# ---- 각도 ----
def normalize_angle(angle: float) -> float:
    """각도를 [-pi, pi]로(원본 68행 그대로)."""
    return math.atan2(math.sin(angle), math.cos(angle))


def lidar_to_robot_angle(lidar_angle: float, lidar_yaw_deg: float = 180.0) -> float:
    """LiDAR 원래 각도 → 로봇 기준(정면 0, 왼쪽 +).

    달라짐(R2): 원본 80행 `-(θ + π)`(오른쪽 +)는 ROS 관례로 `θ + lidar_yaw`.
    """
    return normalize_angle(lidar_angle + math.radians(lidar_yaw_deg))


def robot_to_lidar_angle(robot_angle: float, lidar_yaw_deg: float = 180.0) -> float:
    """로봇 기준(왼쪽 +) → LiDAR 원래 각도. 원본 73행 `-r - π`와 같은 점을 가리킨다."""
    return normalize_angle(robot_angle - math.radians(lidar_yaw_deg))


def camera_x_to_angle(x_pixel: float, image_width: float, camera_hfov_deg: float) -> float:
    """180° 돌린 영상의 가로 위치 → 로봇 기준 각도(라디안, 왼쪽 +).

    원본 87행(도, 오른쪽 +)과 같은 식에 부호만 뒤집었다(R2): 왼쪽 끝 u = 0이 +hfov/2.
    """
    normalized_x = (2.0 * x_pixel / image_width) - 1.0
    return -math.atan(normalized_x * math.tan(math.radians(camera_hfov_deg / 2.0)))


# ---- 입력 ----
@dataclass
class Scan:
    """LaserScan에서 판단에 쓰는 칸."""
    ranges: list
    angle_min: float
    angle_increment: float
    range_min: float
    range_max: float
    stamp: float = 0.0          # header.stamp(초)
    frame_id: str = ""


@dataclass
class Box:
    """YOLO 상자 하나. lo ≤ hi, 로봇 기준 각도(라디안, 왼쪽 +)."""
    lo: float
    hi: float
    confidence: float
    class_name: str


@dataclass
class YoloResult:
    """YOLO 한 번의 결과와 그 영상의 header.stamp(R3)."""
    stamp: float
    boxes: list = field(default_factory=list)


def boxes_from_xyxy(xyxy, confidences, class_names, image_width, camera_hfov_deg) -> list:
    """돌린 영상의 상자(x1, y1, x2, y2) → Box 목록(원본 882 ~ 902행)."""
    boxes = []
    for (x1, _y1, x2, _y2), confidence, name in zip(xyxy, confidences, class_names, strict=True):
        a = camera_x_to_angle(x1, image_width, camera_hfov_deg)
        b = camera_x_to_angle(x2, image_width, camera_hfov_deg)
        boxes.append(Box(min(a, b), max(a, b), float(confidence), str(name)))
    return boxes


# ---- 출력 ----
@dataclass
class Detection:
    """R10 판단 결과 하나: base_footprint 좌표(x 앞 +, y 왼쪽 +, z 0)."""
    class_id: str
    score: float
    x: float
    y: float


@dataclass
class Target:
    """선택된 장애물(원본 758 ~ 780행에서 내던 값)."""
    angle: float            # 로봇 기준, 라디안, 왼쪽 +(R2. 원본은 도 · 오른쪽 +)
    distance: float         # m(원본과 같음)
    lidar_x: float          # scan.frame_id 좌표(원본 775 ~ 778행과 같은 값)
    lidar_y: float
    frame_id: str
    class_name: str | None  # 짝지어진 YOLO 클래스(없으면 None)
    points: int             # 덩어리 점 수


@dataclass
class Output:
    state: str                      # 밖으로 알릴 상태(enable false면 DISABLED)
    judged_state: str               # enable과 상관없는 판단 상태
    cmd: tuple | None               # (linear, angular). enable false면 None(원본 publish_cmd 246행)
    obstacle_detected: bool         # R6
    detections: list                # R10, enable과 상관없이
    target: Target | None = None
    invalid_distance: bool = False  # 원본 publish_invalid_distance(308행): 거리 0.0을 한 번 냄
    events: list = field(default_factory=list)   # (level, 글) 로그


# ---- 판단 ----
class Fusion:
    """원본 SensorFusion의 판단 상태와 process_fusion(527행)을 옮긴 것."""

    def __init__(self, params: FusionParams | None = None):
        self.p = params or FusionParams()
        self.camera_half_fov_deg = self.p.camera_hfov_deg / 2.0
        # 원본 136 ~ 218행의 상태
        self.target_valid = False
        self.filtered_angle = None
        self.filtered_distance = None
        self.previous_target_angle = None
        self.previous_target_distance = None
        self.person_stop_active = False
        self.last_person_log_time = 0.0
        self.avoid_enabled = False
        self.avoid_state = FORWARD
        self.avoid_direction = 0.0

    # ---- enable (원본 231행) ----
    def set_enabled(self, enabled: bool) -> None:
        if self.avoid_enabled == enabled:
            return
        self.avoid_enabled = enabled
        self.avoid_state = FORWARD
        self.avoid_direction = 0.0

    # ---- 1) 덩어리 (원본 334행) ----
    def extract_lidar_clusters(self, scan: Scan) -> list:
        if not scan.ranges or scan.angle_increment == 0.0:
            return []
        points = []
        for i, distance in enumerate(scan.ranges):
            if not math.isfinite(distance):
                continue
            if distance < scan.range_min or distance > scan.range_max:
                continue
            raw_angle = scan.angle_min + i * scan.angle_increment
            robot_angle = lidar_to_robot_angle(raw_angle, self.p.lidar_yaw_deg)
            # 카메라 시야각 안쪽만(351행)
            if abs(math.degrees(robot_angle)) > self.camera_half_fov_deg:
                continue
            points.append({"raw_angle": raw_angle, "robot_angle": robot_angle,
                           "distance": float(distance)})
        if not points:
            return []
        # 365행: 원본은 왼쪽에서 오른쪽 순서로 줄 세웠다(오른쪽 + 각도의 오름차순).
        # 왼쪽 + 각도에서는 내림차순이 같은 순서다. 덩어리 순서 · 동점 처리까지 원본과 같게 한다
        points.sort(key=lambda pt: -pt["robot_angle"])
        clusters = []
        current = [points[0]]
        for point in points[1:]:
            previous = current[-1]
            range_difference = abs(point["distance"] - previous["distance"])
            angle_gap_deg = abs(math.degrees(point["robot_angle"] - previous["robot_angle"]))
            if (range_difference <= self.p.cluster_distance_threshold
                    and angle_gap_deg <= self.p.cluster_max_gap_deg):
                current.append(point)
            else:
                if len(current) >= self.p.cluster_min_points:
                    clusters.append(current)
                current = [point]
        if len(current) >= self.p.cluster_min_points:
            clusters.append(current)
        return clusters

    # ---- 2) 덩어리 각도 · 거리 (원본 400행) ----
    @staticmethod
    def get_cluster_info(cluster) -> tuple:
        angle = math.atan2(sum(math.sin(pt["robot_angle"]) for pt in cluster),
                           sum(math.cos(pt["robot_angle"]) for pt in cluster))
        distance = min(pt["distance"] for pt in cluster)   # 보수적: 덩어리의 가장 가까운 점
        return angle, distance

    # ---- EMA (원본 415행) ----
    def apply_temporal_filter(self, current_angle, current_distance) -> tuple:
        if self.filtered_angle is None:
            self.filtered_angle = current_angle
            self.filtered_distance = current_distance
        else:
            alpha = self.p.ema_alpha
            sin_angle = (1 - alpha) * math.sin(self.filtered_angle) + alpha * math.sin(current_angle)
            cos_angle = (1 - alpha) * math.cos(self.filtered_angle) + alpha * math.cos(current_angle)
            self.filtered_angle = math.atan2(sin_angle, cos_angle)
            if current_distance < self.filtered_distance:   # 가까워지면 바로
                self.filtered_distance = current_distance
            else:                                            # 멀어지면 EMA
                self.filtered_distance = (alpha * current_distance
                                          + (1 - alpha) * self.filtered_distance)
        return self.filtered_angle, self.filtered_distance

    # ---- YOLO 짝짓기 (원본 496행) ----
    def match_yolo_detection(self, obstacle_angle, boxes) -> Box | None:
        """덩어리 각도가 상자 각도 범위(± margin) 안이면 짝. 여럿이면 confidence 가장 높은 것."""
        obstacle_angle_deg = math.degrees(obstacle_angle)
        margin = self.p.yolo_match_margin_deg
        matched = [b for b in boxes
                   if math.degrees(b.lo) - margin <= obstacle_angle_deg <= math.degrees(b.hi) + margin]
        if not matched:
            return None
        return max(matched, key=lambda b: b.confidence)

    # ---- 타깃 잃음 (원본 308행 publish_invalid_distance) ----
    def _invalidate(self) -> bool:
        """타깃이 있었으면 EMA · 추적을 지우고 True(거리 0.0을 낼 때)."""
        if not self.target_valid:
            return False
        self.filtered_angle = None
        self.filtered_distance = None
        self.previous_target_angle = None
        self.previous_target_distance = None
        self.target_valid = False
        return True

    # ---- 회피 상태 기계 (원본 254행 control_obstacle) ----
    def _control_obstacle(self, angle, distance, events) -> tuple:
        if self.avoid_state == FORWARD:
            if 0.0 < distance < self.p.avoid_distance:
                # 왼쪽 장애물은 오른쪽 회전, 오른쪽 장애물은 왼쪽 회전.
                # 달라짐(R2): 원본 `-1 if angle < 0 else 1`(오른쪽 +)과 같은 회전이 되게 왼쪽 + 기준으로 씀.
                # 원본 angle < 0(왼쪽) ⇔ 여기 angle > 0. 정면(0)은 원본처럼 +1(왼쪽 회전)
                self.avoid_direction = -1.0 if angle > 0.0 else 1.0
                self.avoid_state = AVOID
                turn = "LEFT" if self.avoid_direction > 0.0 else "RIGHT"
                events.append(("warn", f"[AVOID START] Angle: {math.degrees(angle):.1f} deg | "
                                       f"Distance: {distance:.2f} m | Turn: {turn}"))
        elif self.avoid_state == AVOID:
            if distance >= self.p.release_distance:
                self.avoid_state = FORWARD
                self.avoid_direction = 0.0
                events.append(("info", "[AVOID END] Obstacle is far enough"))
        if self.avoid_state == AVOID:
            return (0.0, self.p.avoid_angular_speed * self.avoid_direction)
        return (self.p.linear_speed, 0.0)

    def _obstacle_lost(self, events) -> tuple:
        """원본 279행: 앞 시야에서 장애물이 사라짐 → 직진."""
        if self.avoid_state == AVOID:
            events.append(("info", "[AVOID END] Obstacle no longer detected in front FOV"))
        self.avoid_state = FORWARD
        self.avoid_direction = 0.0
        return (self.p.linear_speed, 0.0)

    # ---- R10 판단 결과 ----
    def _class_of(self, box: Box | None) -> tuple:
        if box is None:
            return UNKNOWN, 0.0
        name = box.class_name.strip().lower()
        if name == "person":
            return PERSON, box.confidence
        if name in ROBOT_CLASS_NAMES:
            return ROBOT, box.confidence
        return OBJECT, box.confidence

    def detections_of(self, clusters, boxes) -> list:
        """시야 안 · detect_range_m 안 덩어리마다 하나(가장 가까운 점, base_footprint 좌표)."""
        out = []
        for cluster in clusters:
            nearest = min(cluster, key=lambda pt: pt["distance"])
            if nearest["distance"] > self.p.detect_range_m:
                continue
            angle, _ = self.get_cluster_info(cluster)
            box = self.match_yolo_detection(angle, boxes) if boxes else None
            class_id, score = self._class_of(box)
            a = nearest["robot_angle"]
            out.append(Detection(class_id, score, nearest["distance"] * math.cos(a),
                                 nearest["distance"] * math.sin(a)))
        return out

    # ---- 한 주기 (원본 527행 process_fusion + R3 · R4 · R6 · R10) ----
    def step(self, now: float, scan: Scan | None, scan_received_at: float | None,
             image_received_at: float | None, yolo: YoloResult | None) -> Output:
        events = []

        # 원본 542행: LiDAR가 없거나 오래되면 정지(R4 NO_SCAN). 판단 상태(avoid_state)는 그대로
        if scan is None or scan_received_at is None or now - scan_received_at > self.p.scan_timeout:
            invalid = self._invalidate()
            if invalid:
                events.append(("warn", "LiDAR Target Invalid (distance = 0.0)"))
            return self._out(NO_SCAN, (0.0, 0.0), False,
                             [Detection(SCAN_LOST, 0.0, 0.0, 0.0)], None, invalid, events)

        # 달라짐(R4): 영상이 image_timeout보다 오래되면 사람을 확인할 수 없으므로 정지.
        # 원본에는 없던 규칙(원본은 cap.read()에서 기다려 판단이 멈출 수 있었음, 2.3)
        if image_received_at is None or now - image_received_at > self.p.image_timeout:
            return self._out(NO_CAMERA, (0.0, 0.0), False,
                             [Detection(CAMERA_LOST, 0.0, 0.0, 0.0)], None, False, events)

        # 달라짐(R3): YOLO 결과는 그 영상 stamp와 지금 scan stamp 차이가 detection_timeout 안일 때만 씀.
        # 원본 533행은 "상자가 나온 마지막 시각"과 지금 시각의 차이였다
        detection_fresh = (yolo is not None and len(yolo.boxes) > 0
                           and abs(scan.stamp - yolo.stamp) <= self.p.detection_timeout)
        boxes = yolo.boxes if detection_fresh else []

        clusters = self.extract_lidar_clusters(scan)
        detections = self.detections_of(clusters, boxes)

        if not clusters:                                     # 원본 554행
            invalid = self._invalidate()
            if invalid:
                events.append(("warn", "LiDAR Target Invalid (distance = 0.0)"))
            cmd = self._obstacle_lost(events)
            return self._out(self.avoid_state, cmd, False, detections, None, invalid, events)

        candidates = []
        for cluster in clusters:                             # 원본 563행
            angle, distance = self.get_cluster_info(cluster)
            candidates.append({"cluster": cluster, "angle": angle, "distance": distance})

        # 사람 정지(원본 576 ~ 623행)
        person_obstacle = None
        if detection_fresh:
            for candidate in candidates:
                box = self.match_yolo_detection(candidate["angle"], boxes)
                if (box is not None and box.class_name.strip().lower() == "person"
                        and candidate["distance"] <= self.p.person_stop_distance):
                    person_obstacle = (candidate, box)
                    break
        if person_obstacle is not None:
            candidate, box = person_obstacle
            self.person_stop_active = True
            if now - self.last_person_log_time >= PERSON_LOG_PERIOD_S:
                events.append(("warn", f"[PERSON STOP] Distance: {candidate['distance']:.2f} m | "
                                       f"Angle: {math.degrees(candidate['angle']):.1f} deg | "
                                       f"Confidence: {box.confidence:.2f}"))
                self.last_person_log_time = now
            # R6: obstacle_detected는 "회피 대상 덩어리가 선택됐으면 true". 사람 정지는 원본처럼
            # 타깃 선택(640행) 전에 끝나 회피 대상이 선택되지 않으므로 false(사람은 detections의 person으로 알림)
            return self._out(PERSON_STOP, (0.0, 0.0), False, detections, None, False, events)
        if self.person_stop_active:                          # 원본 627행
            self.person_stop_active = False
            events.append(("info", "[PERSON CLEARED] Resume obstacle avoidance"))

        # 타깃 연속성(원본 640 ~ 688행)
        nearest = min(candidates, key=lambda item: item["distance"])
        selected = nearest
        if self.previous_target_angle is not None:
            previous_target = min(candidates, key=lambda item: abs(math.degrees(
                normalize_angle(item["angle"] - self.previous_target_angle))))
            angle_difference = abs(math.degrees(normalize_angle(
                previous_target["angle"] - self.previous_target_angle)))
            distance_difference = abs(previous_target["distance"] - self.previous_target_distance)
            same_target = (angle_difference <= self.p.tracking_angle_threshold_deg
                           and distance_difference <= self.p.tracking_distance_threshold)
            if same_target:
                if nearest["distance"] < previous_target["distance"] - self.p.target_switch_distance_margin:
                    selected = nearest
                else:
                    selected = previous_target
        obstacle_angle = selected["angle"]
        obstacle_distance = selected["distance"]

        # 타깃 바뀜이면 EMA 초기화(원본 698 ~ 727행)
        if self.previous_target_angle is not None:
            angle_difference = abs(math.degrees(normalize_angle(
                obstacle_angle - self.previous_target_angle)))
            distance_difference = abs(obstacle_distance - self.previous_target_distance)
            if (angle_difference > self.p.tracking_angle_threshold_deg
                    or distance_difference > self.p.tracking_distance_threshold):
                self.filtered_angle = None
                self.filtered_distance = None
                events.append(("info", "Target Switched - EMA Reset"))

        obstacle_angle, obstacle_distance = self.apply_temporal_filter(obstacle_angle, obstacle_distance)
        self.previous_target_angle = obstacle_angle          # 원본 739행
        self.previous_target_distance = obstacle_distance

        matched = self.match_yolo_detection(obstacle_angle, boxes) if detection_fresh else None
        lidar_angle = robot_to_lidar_angle(obstacle_angle, self.p.lidar_yaw_deg)   # 원본 775행
        target = Target(obstacle_angle, obstacle_distance,
                        obstacle_distance * math.cos(lidar_angle),
                        obstacle_distance * math.sin(lidar_angle),
                        scan.frame_id, matched.class_name if matched else None,
                        len(selected["cluster"]))
        self.target_valid = True

        cmd = self._control_obstacle(obstacle_angle, obstacle_distance, events)   # 원본 784행
        status = f"{matched.class_name} ({matched.confidence:.2f})" if matched else "Unclassified obstacle"
        events.append(("info", f"Nearest LiDAR Obstacle | Angle: {math.degrees(obstacle_angle):.1f} deg | "
                               f"Distance: {obstacle_distance:.2f} m | YOLO: {status} | "
                               f"Cluster Points: {target.points}"))
        return self._out(self.avoid_state, cmd, True, detections, target, False, events)

    def _out(self, judged, cmd, obstacle, detections, target, invalid, events) -> Output:
        enabled = self.avoid_enabled
        return Output(state=judged if enabled else DISABLED, judged_state=judged,
                      cmd=cmd if enabled else None, obstacle_detected=obstacle,
                      detections=detections, target=target, invalid_distance=invalid, events=events)
