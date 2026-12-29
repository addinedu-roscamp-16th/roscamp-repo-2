# ---- 영상 → 마커 자세 (도킹 S3, ROS 없음) ----
# 지금 도킹 코드(podeamr/aruco_parking_integrated.py, CameraWorker.run 60 ~ 125행)의
# 계산을 값 · 부호 그대로 옮긴다(R16). 영상은 돌리지 않은 원래 영상(camera_rx가 내는 것)이다.
#   사전 DICT_4X4_50, 한 변 0.05 m, 모서리 (-h,h) (h,h) (h,-h) (-h,-h), SOLVEPNP_IPPE_SQUARE
#   버림: 값이 유한하지 않음, z <= 0, 마커 법선 n_z >= 0(뒷면)
# 지금 코드는 처음 쓸 수 있는 마커 하나에서 멈추지만(break), 여기서는 보이는 마커를 모두 돌려주고
# 고르기는 geometry.select_marker(R3: |bearing|이 가장 작은 것)가 한다.
from __future__ import annotations

import math

import cv2
import numpy as np

from pode_dock.geometry import MarkerPose, marker_values

MARKER_LENGTH = 0.05
MARKER_IDS = (1, 2, 3)
DICTIONARY_ID = cv2.aruco.DICT_4X4_50

_HALF = MARKER_LENGTH / 2
OBJECT_POINTS = np.array(
    [[-_HALF, _HALF, 0], [_HALF, _HALF, 0], [_HALF, -_HALF, 0], [-_HALF, -_HALF, 0]],
    dtype=np.float32,
)


def rotation_to_quaternion(r):
    """지금 코드의 rotation_to_quaternion 그대로. (qx, qy, qz, qw)."""
    trace = np.trace(r)
    if trace > 0:
        s = np.sqrt(trace + 1.0) * 2
        qw, qx, qy, qz = (
            0.25 * s, (r[2, 1] - r[1, 2]) / s, (r[0, 2] - r[2, 0]) / s, (r[1, 0] - r[0, 1]) / s)
    elif r[0, 0] > r[1, 1] and r[0, 0] > r[2, 2]:
        s = np.sqrt(1 + r[0, 0] - r[1, 1] - r[2, 2]) * 2
        qw, qx, qy, qz = (
            (r[2, 1] - r[1, 2]) / s, 0.25 * s, (r[0, 1] + r[1, 0]) / s, (r[0, 2] + r[2, 0]) / s)
    elif r[1, 1] > r[2, 2]:
        s = np.sqrt(1 + r[1, 1] - r[0, 0] - r[2, 2]) * 2
        qw, qx, qy, qz = (
            (r[0, 2] - r[2, 0]) / s, (r[0, 1] + r[1, 0]) / s, 0.25 * s, (r[1, 2] + r[2, 1]) / s)
    else:
        s = np.sqrt(1 + r[2, 2] - r[0, 0] - r[1, 1]) * 2
        qw, qx, qy, qz = (
            (r[1, 0] - r[0, 1]) / s, (r[0, 2] + r[2, 0]) / s, (r[1, 2] + r[2, 1]) / s, 0.25 * s)
    return tuple(map(float, (qx, qy, qz, qw)))


class Detector:
    """ArUco 검출(R17).

    OpenCV 4.6(DetectorParameters_create)과 4.7 이상(ArucoDetector)을 다 받는다.
    """

    def __init__(self, aruco=None):
        self.aruco = aruco if aruco is not None else cv2.aruco
        self.dictionary = self.aruco.getPredefinedDictionary(DICTIONARY_ID)
        if hasattr(self.aruco, "ArucoDetector"):
            self.api = "ArucoDetector"
            self._detector = self.aruco.ArucoDetector(
                self.dictionary, self.aruco.DetectorParameters())
        else:
            self.api = "DetectorParameters_create"
            self._parameters = self.aruco.DetectorParameters_create()

    def detect(self, gray):
        """(corners, ids). ids는 없으면 None."""
        if self.api == "ArucoDetector":
            corners, ids, _ = self._detector.detectMarkers(gray)
        else:
            corners, ids, _ = self.aruco.detectMarkers(
                gray, self.dictionary, parameters=self._parameters)
        return corners, ids


def camera_from_info(k, d):
    """CameraInfo의 k(9개) · d → (3×3 행렬, 왜곡 계수)."""
    matrix = np.asarray(k, dtype=np.float64).reshape(3, 3)
    dist = np.asarray(d, dtype=np.float64).reshape(1, -1)
    return matrix, dist


def pose_from_pnp(marker_id, rvec, tvec) -> MarkerPose | None:
    """solvePnP 결과 → MarkerPose. 지금 코드와 같은 조건으로 버린다."""
    x, y, z = map(float, np.asarray(tvec).ravel())
    rotation, _ = cv2.Rodrigues(np.asarray(rvec, dtype=np.float64))
    normal = rotation[:, 2]
    if not np.isfinite([x, y, z, *rotation.ravel()]).all() or z <= 0 or normal[2] >= 0:
        return None
    return MarkerPose(int(marker_id), x, y, z, *rotation_to_quaternion(rotation))


def detect_markers(image, matrix, dist, marker_ids=MARKER_IDS, selected_id=None,
                   detector: Detector | None = None) -> list[MarkerPose]:
    """bgr8(또는 회색) 영상에서 쓸 수 있는 마커 자세를 모두 돌려준다(검출 순서)."""
    detector = detector or Detector()
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    corners, ids = detector.detect(gray)
    poses = []
    if ids is None:
        return poses
    for i, marker_id in enumerate(ids.flatten()):
        if marker_id not in marker_ids or (selected_id is not None and marker_id != selected_id):
            continue
        success, rvec, tvec = cv2.solvePnP(
            OBJECT_POINTS, corners[i].reshape(4, 2), matrix, dist,
            flags=cv2.SOLVEPNP_IPPE_SQUARE)
        if not success:
            continue
        pose = pose_from_pnp(marker_id, rvec, tvec)
        if pose is not None:
            poses.append(pose)
    return poses


def label(pose: MarkerPose) -> str:
    """지금 코드가 영상 창에 쓰는 글자와 같은 값 · 형식(ID, Forward, Lateral, Heading, Bearing)."""
    v = marker_values(pose)
    if v is None:
        return f"ID: {pose.marker_id} | (unusable pose)"
    return (f"ID: {pose.marker_id} | Forward: {v.forward:.3f}m | Lateral: {v.lateral:+.3f}m | "
            f"Heading: {math.degrees(v.heading):+.1f}deg | "
            f"Bearing: {math.degrees(v.bearing):+.1f}deg")
