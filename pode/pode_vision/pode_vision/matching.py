"""라이다 덩어리와 YOLO 상자 짝짓기 (ROS 없이 돈다).

팀 저장소 `feat/pode-avoid-vision`(015fd440e)의 `podeamr/fusion.py`에서 검출에 쓰는 규칙과 값을 참고해 새로 썼다.
같은 입력이면 그 `detections_of`와 같은 답이 나온다(`test/test_matches_avoid_node.py`). 회피 판단은 없다.
각도는 로봇 정면 0, 왼쪽 +, 라디안이다.
"""

import math
from dataclasses import dataclass

PERSON = "person"
ROBOT = "robot"
OBJECT = "object"
UNKNOWN = "unknown"          # 덩어리는 있는데 짝지은 상자가 없음
CAMERA_LOST = "camera_lost"
SCAN_LOST = "scan_lost"

# 모델 클래스 이름 → class_id. 없는 이름(cart 등)은 object
KINDS = {"person": PERSON, "amr_pode": ROBOT}


@dataclass(frozen=True)
class MatchParams:
    camera_hfov_deg: float = 62.0
    cluster_distance_threshold: float = 0.15   # 이웃 점의 거리 차이가 이 안이면 같은 덩어리(m)
    cluster_min_points: int = 2
    cluster_max_gap_deg: float = 1.5
    yolo_match_margin_deg: float = 3.0
    detection_timeout: float = 1.0             # 스캔과 영상의 stamp 차이 한도(s)
    scan_timeout: float = 1.0
    image_timeout: float = 0.5
    lidar_yaw_deg: float = 180.0               # 라이다 0°와 로봇 정면이 이루는 각
    detect_range_m: float = 1.0


@dataclass(frozen=True)
class Scan:
    ranges: list
    angle_min: float
    angle_increment: float
    range_min: float
    range_max: float
    stamp: float


@dataclass(frozen=True)
class PixelBox:
    """YOLO 상자. 좌표는 YOLO가 본 영상(돌렸으면 돌린 뒤)의 픽셀."""

    x1: float
    y1: float
    x2: float
    y2: float
    score: float
    name: str


@dataclass(frozen=True)
class Boxes:
    """영상 한 장의 상자들. stamp는 그 영상의 header.stamp(s)."""

    stamp: float
    width: int
    boxes: tuple = ()


@dataclass(frozen=True)
class Detection:
    """base_footprint 기준 x 앞, y 왼쪽(m)."""

    class_id: str
    score: float
    x: float = 0.0
    y: float = 0.0


def kind_of(name):
    return KINDS.get(name.strip().lower(), OBJECT)


def pixel_angle(u, width, hfov_deg):
    """바로 선 영상의 가로 픽셀 → 로봇 기준 각도. 왼쪽 끝이 +hfov/2."""
    return -math.atan((2.0 * u / width - 1.0) * math.tan(math.radians(hfov_deg / 2.0)))


def points_in_view(scan, p):
    """카메라 시야 안의 라이다 점 [(각도, 거리)], 왼쪽부터."""
    yaw = math.radians(p.lidar_yaw_deg)
    half = p.camera_hfov_deg / 2.0
    points = []
    for i, r in enumerate(scan.ranges):
        if not math.isfinite(r) or not scan.range_min <= r <= scan.range_max:
            continue
        a = scan.angle_min + i * scan.angle_increment + yaw
        a = math.atan2(math.sin(a), math.cos(a))
        if abs(math.degrees(a)) <= half:
            points.append((a, float(r)))
    points.sort(key=lambda q: -q[0])
    return points


def clusters(scan, p):
    """거리와 각도가 이어지는 점끼리 묶는다. 점이 적은 묶음은 버린다."""
    if scan.angle_increment == 0.0:
        return []
    groups = []
    for a, r in points_in_view(scan, p):
        if groups:
            last_a, last_r = groups[-1][-1]
            if (abs(r - last_r) <= p.cluster_distance_threshold
                    and abs(math.degrees(a - last_a)) <= p.cluster_max_gap_deg):
                groups[-1].append((a, r))
                continue
        groups.append([(a, r)])
    return [g for g in groups if len(g) >= p.cluster_min_points]


def match(group, seen, p):
    """덩어리의 평균 각도를 품은(± 여유) 상자 가운데 점수가 가장 높은 것. 없으면 None."""
    mean = math.degrees(math.atan2(sum(math.sin(a) for a, _ in group),
                                   sum(math.cos(a) for a, _ in group)))
    best = None
    for box in seen.boxes:
        ends = [math.degrees(pixel_angle(u, seen.width, p.camera_hfov_deg)) for u in (box.x1, box.x2)]
        if (min(ends) - p.yolo_match_margin_deg <= mean <= max(ends) + p.yolo_match_margin_deg
                and (best is None or box.score > best.score)):
            best = box
    return best


def detect(now, scan, scan_at, image_at, seen, p):
    """한 주기의 검출 목록. now · scan_at · image_at은 같은 단조 시계의 받은 때(s)."""
    if scan is None or scan_at is None or now - scan_at > p.scan_timeout:
        return [Detection(SCAN_LOST, 0.0)]
    if image_at is None or now - image_at > p.image_timeout:
        return [Detection(CAMERA_LOST, 0.0)]
    fresh = seen is not None and abs(scan.stamp - seen.stamp) <= p.detection_timeout
    out = []
    for group in clusters(scan, p):
        a, r = min(group, key=lambda q: q[1])
        if r > p.detect_range_m:
            continue
        box = match(group, seen, p) if fresh else None
        out.append(Detection(kind_of(box.name) if box else UNKNOWN, box.score if box else 0.0,
                             r * math.cos(a), r * math.sin(a)))
    return out
