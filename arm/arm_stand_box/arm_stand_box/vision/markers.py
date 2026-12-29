# ---- 스테레오 영상 한 짝 → 바닥 좌표계에서 본 마커 자세. 카메라를 열지 않는다 ----
# 원본: stereo_marker_lab의 detect · triangulate · floor_plane · floor_frame과 실물 코드 vision_worker.py의 한 프레임 처리.
# 길이 mm. 바닥 좌표계: 원점 = 바닥 마커(ID 0) 중심, x = 모서리 0 → 1, z = 위.
from dataclasses import dataclass

import cv2 as cv
import numpy as np


@dataclass(frozen=True)
class MarkerParams:
    floor_id: int = 0
    floor_marker_mm: float = 50.0
    box_marker_mm: float = 22.0
    box_ids: tuple = tuple(range(4, 50))
    max_reprojection_px: float = 2.0
    max_floor_size_error: float = 0.25
    max_box_size_error: float = 0.15
    min_depth_mm: float = 20.0
    max_depth_mm: float = 5000.0


# ---- 마커 검출과 삼각측량 ----
def detect(image) -> dict:
    """→ {마커 ID: 모서리 4x2}. 같은 ID가 둘 이상 보이면 None."""
    dictionary = cv.aruco.getPredefinedDictionary(cv.aruco.DICT_4X4_50)
    new_api = hasattr(cv.aruco, "ArucoDetector")
    params = cv.aruco.DetectorParameters() if new_api else cv.aruco.DetectorParameters_create()
    params.cornerRefinementMethod = cv.aruco.CORNER_REFINE_SUBPIX
    if new_api:
        corners, ids, _ = cv.aruco.ArucoDetector(dictionary, params).detectMarkers(image)
    else:
        corners, ids, _ = cv.aruco.detectMarkers(image, dictionary, parameters=params)
    found = {}
    if ids is not None:
        for corner, marker_id in zip(corners, ids.flatten(), strict=True):
            marker_id = int(marker_id)
            found[marker_id] = (None if marker_id in found
                                else corner.reshape(4, 2).astype(np.float64))
    return found


def triangulate(left, right, cal):
    """모서리 4개 → (왼쪽 카메라 좌표 4x3, 재투영 오차 최댓값 px)."""
    u = cv.undistortPoints(left.reshape(-1, 1, 2), cal["K1"], cal["D1"]).reshape(-1, 2)
    v = cv.undistortPoints(right.reshape(-1, 1, 2), cal["K2"], cal["D2"]).reshape(-1, 2)
    h = cv.triangulatePoints(np.c_[np.eye(3), np.zeros(3)],
                             np.c_[cal["R"], cal["T"].reshape(3, 1)], u.T, v.T)
    if np.any(np.abs(h[3]) < 1e-10):
        raise ValueError("point_at_infinity")
    xyz = (h[:3] / h[3]).T
    a, _ = cv.projectPoints(xyz, np.zeros(3), np.zeros(3), cal["K1"], cal["D1"])
    b, _ = cv.projectPoints(xyz, cv.Rodrigues(cal["R"])[0], cal["T"], cal["K2"], cal["D2"])
    error = np.r_[np.linalg.norm(a.reshape(-1, 2) - left, axis=1),
                  np.linalg.norm(b.reshape(-1, 2) - right, axis=1)]
    return xyz, float(error.max())


# ---- 바닥 좌표계 ----
def floor_transform(left, right, cal, params: MarkerParams):
    """바닥 마커 모서리 → 4x4 카메라 → 바닥. 마커가 이상하면 ValueError."""
    points, error = triangulate(left, right, cal)
    other = (cal["R"] @ points.T + cal["T"].reshape(3, 1)).T
    for p in (points, other):
        if np.any((p[:, 2] < params.min_depth_mm) | (p[:, 2] > params.max_depth_mm)):
            raise ValueError("floor_invalid_depth")
    if error > params.max_reprojection_px:
        raise ValueError("floor_reprojection_error")
    side = np.linalg.norm(points - np.roll(points, -1, axis=0), axis=1)
    if np.max(np.abs(side / params.floor_marker_mm - 1)) > params.max_floor_size_error:
        raise ValueError("floor_marker_size_mismatch")
    center = points.mean(axis=0)
    normal = np.linalg.svd(points - center)[2][-1]
    if normal @ (-center) < 0:          # 법선은 카메라 쪽(위)
        normal = -normal
    if np.max(np.abs((points - center) @ normal)) > 2.0:
        raise ValueError("floor_nonplanar")
    edges = np.roll(points, -1, axis=0) - points
    after = np.roll(edges, -1, axis=0)
    cosine = np.sum(edges * after, axis=1) / (
        np.linalg.norm(edges, axis=1) * np.linalg.norm(after, axis=1))
    if np.max(np.abs(cosine)) > 0.2:
        raise ValueError("floor_shape")
    x = points[1] - points[0]
    x -= normal * (x @ normal)
    x /= np.linalg.norm(x)
    basis = np.column_stack((x, np.cross(normal, x), normal))
    T = np.eye(4)
    T[:3, :3] = basis.T
    T[:3, 3] = -basis.T @ center
    return T


# ---- 상자 마커 ----
def marker_pose(p):
    """모서리 4개(TL TR BR BL) → 4x4. 원점 = 중심, x = TL → TR, y = BL → TL, z = 바깥."""
    x = (p[1] - p[0]) + (p[2] - p[3])
    y = (p[0] - p[3]) + (p[1] - p[2])
    x /= np.linalg.norm(x)
    y -= x * (x @ y)
    y /= np.linalg.norm(y)
    T = np.eye(4)
    T[:3, :3] = np.column_stack((x, y, np.cross(x, y)))
    T[:3, 3] = p.mean(axis=0)
    return T


def box_markers(left: dict, right: dict, cal, T_floor_cam, params: MarkerParams) -> dict:
    """양쪽에서 보이는 상자 마커 → {ID: 4x4 바닥 ← 마커}. 오차나 크기가 이상한 마커는 뺀다."""
    out = {}
    for marker_id in params.box_ids:
        a, b = left.get(marker_id), right.get(marker_id)
        if a is None or b is None:
            continue
        try:
            xyz, error = triangulate(a, b, cal)
        except ValueError:
            continue
        points = (T_floor_cam[:3, :3] @ xyz.T).T + T_floor_cam[:3, 3]
        side = np.linalg.norm(points - np.roll(points, -1, axis=0), axis=1)
        size_error = np.max(np.abs(side / params.box_marker_mm - 1))
        if error <= params.max_reprojection_px and size_error <= params.max_box_size_error:
            out[marker_id] = marker_pose(points)
    return out
