# ---- 도킹 계산 (ROS 없음) ----
# 마커 고르기, 중앙값, 허용 범위 판정, 각속도 계산, 끝 오차(R8).
# 마커 값의 뜻과 부호는 지금 도킹 코드 그대로다(R16):
#   forward = z, lateral = -x (지금 코드 주석: 오른쪽 +),
#   heading = atan2(n_x, -n_z), bearing = atan2(lateral, forward)
from __future__ import annotations

import math
import statistics
from typing import NamedTuple

EPS = 1e-9  # 허용 범위 경계(정확히 5 mm)가 부동소수 오차로 밖이 되지 않게

# ---- R8: 지금 코드 값 → 로봇 기준(앞 + · 왼쪽 + · 반시계 +) ----
# S3 실물 확인(2026-12-09, pode3 192.168.0.201, 처리기록 10.5 · 10.6): 두 값 모두 맞음, 바꾸지 않음.
#   lateral: "오른쪽 양수, 왼쪽 음수"(pose_callback) → 마커가 로봇 왼쪽에 보이는 양 = -lateral
#            실물: 마커가 로봇 왼쪽으로 30 mm 가자 lateral -30.5 mm, bearing -10.8°
#   heading: wall_yaw = yaw - h(begin_side · APPROACH 끝)
#            → 로봇이 벽 수직 방향보다 반시계로 h만큼 돌아 있음
#            실물: 로봇을 시계 방향으로 약 20° 돌리자 heading 중앙값 +2.3° → -23.5°
LATERAL_TO_LEFT = -1.0
HEADING_TO_CCW = 1.0


class MarkerPose(NamedTuple):
    """카메라 좌표의 마커 자세(지금 CameraWorker가 내는 값 그대로)."""
    marker_id: int
    x: float
    y: float
    z: float
    qx: float
    qy: float
    qz: float
    qw: float


class MarkerValues(NamedTuple):
    forward: float   # m
    lateral: float   # m, 지금 코드의 lateral(-x)
    heading: float   # rad, 지금 코드의 heading
    bearing: float   # rad, atan2(lateral, forward)


def wrap(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))


def within(value: float, tol: float) -> bool:
    """|value| <= tol. 경계값은 통과."""
    return abs(value) <= tol + EPS


def marker_values(pose: MarkerPose) -> MarkerValues | None:
    """지금 코드(pose_callback · CameraWorker)와 같은 계산. 쓸 수 없는 자세면 None."""
    x, z = pose.x, pose.z
    q = (pose.qx, pose.qy, pose.qz, pose.qw)
    if not all(math.isfinite(v) for v in (x, z, *q)) or z <= 0:
        return None
    norm = math.sqrt(sum(v * v for v in q))
    if norm < 1e-6:
        return None
    qx, qy, qz, qw = (v / norm for v in q)
    normal_x = 2.0 * (qx * qz + qw * qy)
    normal_z = 1.0 - 2.0 * (qx * qx + qy * qy)
    if normal_z >= 0:  # 마커 뒷면
        return None
    lateral = -x
    return MarkerValues(z, lateral, math.atan2(normal_x, -normal_z), math.atan2(lateral, z))


def allowed_marker_ids(dock_id: str, dock_markers: dict[str, int], all_ids=(1, 2, 3)) -> tuple:
    """R3: dock_markers에 dock_id가 있으면 그 ID만, 없으면 ID 1 · 2 · 3."""
    if dock_id in dock_markers:
        return (dock_markers[dock_id],)
    return tuple(all_ids)


def select_marker(poses, allowed_ids) -> MarkerPose | None:
    """R3: 허용 ID 중 |bearing|이 가장 작은 마커. 없으면 None."""
    best, best_bearing = None, math.inf
    for pose in poses:
        if pose.marker_id not in allowed_ids:
            continue
        values = marker_values(pose)
        if values is None:
            continue
        if abs(values.bearing) < best_bearing:
            best, best_bearing = pose, abs(values.bearing)
    return best


def pose_of(poses, marker_id: int) -> MarkerPose | None:
    """한 영상에서 그 ID의 마커(같은 ID가 둘이면 더 정면의 것)."""
    return select_marker(poses, (marker_id,))


def median_values(samples) -> MarkerValues:
    """성분마다 중앙값(R5b · dry_run의 MEASURE). 빈 목록은 ValueError."""
    samples = list(samples)
    if not samples:
        raise ValueError("no samples")
    return MarkerValues(*(statistics.median(s[i] for s in samples) for i in range(4)))


def in_measure_window(stamp: float, stopped_at: float, settle_s: float) -> bool:
    """멈춘 시각 + settle_s 뒤에 PC가 받은 영상만 쓴다(R5b-1)."""
    return stamp >= stopped_at + settle_s


def ema(previous: float | None, current: float, alpha: float) -> float:
    """지금 코드의 ema_filter."""
    if previous is None:
        return current
    return alpha * current + (1.0 - alpha) * previous


def calc_angular(error: float, kp: float, max_angular: float, min_angular: float) -> float:
    """지금 코드의 calculate_angular: 비례, 상한, 0이 아니면 하한."""
    angular = max(-max_angular, min(max_angular, kp * error))
    if 0 < abs(angular) < min_angular:
        angular = math.copysign(min_angular, angular)
    return angular


def clamp(value: float, limit: float) -> float:
    return max(-limit, min(limit, value))


# ---- R8: 끝 오차 ----
class Pose2(NamedTuple):
    x: float
    y: float
    yaw: float


def advance(pose: Pose2, distance: float, yaw: float | None = None) -> Pose2:
    """pose에서 방향 yaw(없으면 pose.yaw)로 distance만큼 간 자세. 끝 방향은 yaw."""
    yaw = pose.yaw if yaw is None else yaw
    return Pose2(pose.x + distance * math.cos(yaw), pose.y + distance * math.sin(yaw), yaw)


def end_pose_error(actual: Pose2, planned: Pose2) -> tuple[float, float, float]:
    """(가) 계획 끝 자세 기준 오차 (앞 + m, 왼쪽 + m, 반시계 + rad)."""
    dx, dy = actual.x - planned.x, actual.y - planned.y
    c, s = math.cos(planned.yaw), math.sin(planned.yaw)
    return dx * c + dy * s, -dx * s + dy * c, wrap(actual.yaw - planned.yaw)


def marker_in_odom(here: Pose2, forward: float, lateral: float) -> tuple[float, float]:
    """잰 순간 로봇 자세(here)와 마커 값으로 마커 위치(odom 좌표).

    카메라는 회전 중심에 있다고 본다(camera_offset_x_m은 S3에서 반영).
    """
    left = LATERAL_TO_LEFT * lateral
    c, s = math.cos(here.yaw), math.sin(here.yaw)
    return here.x + forward * c - left * s, here.y + forward * s + left * c


def ideal_wall_pose(here: Pose2, forward: float, lateral: float, heading: float,
                    target: float) -> Pose2:
    """(나) 마커 기준 이상적 자세(odom 좌표).

    마커 면에 수직으로 마커를 보고, 마커에서 target만큼 떨어진 자세.

    로봇 방향은 벽 수직 방향보다 반시계로 heading만큼 돌아 있다(wall_yaw = yaw - h).
    """
    wall_yaw = wrap(here.yaw - HEADING_TO_CCW * heading)
    mx, my = marker_in_odom(here, forward, lateral)
    return Pose2(mx - target * math.cos(wall_yaw), my - target * math.sin(wall_yaw), wall_yaw)


def marker_shift(here: Pose2, lateral: float) -> tuple[float, float]:
    """마커가 카메라 가운데에서 lateral만큼 벗어나 있을 때 더할 이동(odom 좌표).

    마커가 가운데라고 보고 세운 계획에 더한다.
    """
    left = LATERAL_TO_LEFT * lateral
    return -left * math.sin(here.yaw), left * math.cos(here.yaw)
