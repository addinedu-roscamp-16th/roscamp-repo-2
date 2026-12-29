"""도킹 S3: aruco.py 시험 (ROS 없이, 합성 영상).

알려진 자세에 마커를 그린 영상을 만들어 검출하고,
- 앞 거리 · 옆(-x) · heading · bearing의 값과 부호가 지금 도킹 코드의 식과 같은지
- 지금 도킹 코드(CameraWorker.run)의 계산을 그대로 옮긴 기준 함수와 같은 값이 나오는지
를 본다. 카메라 행렬은 pode_vision/calib/pode1.npz와 같은 값, 왜곡은 0(합성 영상이라).
"""
import math

import cv2
import numpy as np
import pytest
from pode_dock import aruco
from pode_dock.geometry import marker_values

K = np.array([[560.8857319566072, 0.0, 311.97121276923923],
              [0.0, 561.2034700174637, 255.33622499916578],
              [0.0, 0.0, 1.0]])
D0 = np.zeros((1, 5))
SIZE = (640, 480)
MARKER_PX = 240


def rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


FACING = np.diag([1.0, -1.0, -1.0])  # 마커가 카메라를 정면으로 봄(Rx(pi))


def marker_image(marker_id):
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    if hasattr(cv2.aruco, "generateImageMarker"):
        return cv2.aruco.generateImageMarker(dictionary, marker_id, MARKER_PX)
    return cv2.aruco.drawMarker(dictionary, marker_id, MARKER_PX)


def render(markers, matrix=K):
    """markers: [(id, x, y, z, yaw_rad)] → 흰 바탕 bgr8 영상. yaw는 카메라 y축 둘레 마커 회전."""
    canvas = np.full((SIZE[1], SIZE[0]), 255, np.uint8)
    e = MARKER_PX - 0.5
    src = np.array([[-0.5, -0.5], [e, -0.5], [e, e], [-0.5, e]], np.float32)
    for marker_id, x, y, z, yaw in markers:
        rvec, _ = cv2.Rodrigues(rot_y(yaw) @ FACING)
        dst, _ = cv2.projectPoints(aruco.OBJECT_POINTS, rvec, np.array([x, y, z]), matrix, D0)
        h = cv2.getPerspectiveTransform(src, dst.reshape(4, 2).astype(np.float32))
        img = cv2.warpPerspective(marker_image(marker_id), h, SIZE, borderValue=255)
        mask = cv2.warpPerspective(np.full((MARKER_PX, MARKER_PX), 255, np.uint8), h, SIZE) > 0
        canvas[mask] = img[mask]
    return cv2.cvtColor(canvas, cv2.COLOR_GRAY2BGR)


def expected(x, z, yaw):
    """참 자세에서 지금 코드 식으로 낸 값: (forward, lateral, heading, bearing)."""
    normal = (rot_y(yaw) @ FACING)[:, 2]
    return z, -x, math.atan2(normal[0], -normal[2]), math.atan2(-x, z)


def only(poses):
    assert len(poses) == 1, poses
    return marker_values(poses[0])


# ---- 지금 도킹 코드(CameraWorker.run 73 ~ 108행)를 그대로 옮긴 기준 함수 ----
def original_camera_worker(frame, matrix, dist, selected_id=None):
    marker_ids = (1, 2, 3)
    half = 0.05 / 2
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    parameters = cv2.aruco.DetectorParameters_create()
    obj = np.array([[-half, half, 0], [half, half, 0], [half, -half, 0], [-half, -half, 0]],
                   dtype=np.float32)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    corners, ids, _ = cv2.aruco.detectMarkers(gray, dictionary, parameters=parameters)
    pose, labels = None, []
    if ids is not None:
        for i, marker_id in enumerate(ids.flatten()):
            if marker_id not in marker_ids or (selected_id is not None
                                                and marker_id != selected_id):
                continue
            success, rvec, tvec = cv2.solvePnP(obj, corners[i].reshape(4, 2), matrix, dist,
                                               flags=cv2.SOLVEPNP_IPPE_SQUARE)
            if not success:
                continue
            x, y, z = map(float, tvec.ravel())
            rotation, _ = cv2.Rodrigues(rvec)
            normal = rotation[:, 2]
            if not np.isfinite([x, y, z, *rotation.ravel()]).all() or z <= 0 or normal[2] >= 0:
                continue
            pose = (int(marker_id), x, y, z, *aruco.rotation_to_quaternion(rotation))
            heading = np.degrees(np.arctan2(normal[0], -normal[2]))
            bearing = np.degrees(np.arctan2(-x, z))
            labels = [f'ID: {marker_id}', f'Forward: {z:.3f}m', f'Lateral: {-x:+.3f}m',
                      f'Heading: {heading:+.1f}deg', f'Bearing: {bearing:+.1f}deg']
            break
    return pose, labels


# ---------------------------------------------------------------- 시험
def test_front_015m():
    """S3 확인 1의 합성판: 정면 0.15 m → 앞 거리 0.14 ~ 0.16 m(여기서는 ±2 mm)."""
    v = only(aruco.detect_markers(render([(1, 0.0, 0.0, 0.15, 0.0)]), K, D0))
    assert v.forward == pytest.approx(0.15, abs=0.002)
    assert v.lateral == pytest.approx(0.0, abs=0.002)
    assert math.degrees(v.bearing) == pytest.approx(0.0, abs=1.0)
    # 정면 근처의 heading은 모서리 0.5 ~ 0.9 px 오차로도 수 도 흔들린다(한 변 5 cm 마커 한 장의
    # PnP 성질. 같은 영상에서 지금 도킹 코드도 같은 값을 낸다: test_same_values_as_current_code).
    # 참 모서리로 풀면 0.0°다. 지금 코드는 EMA로 이를 누른다.
    assert math.degrees(v.heading) == pytest.approx(0.0, abs=10.0)


@pytest.mark.parametrize("x", [0.03, -0.03])
def test_lateral_and_bearing_sign_follow_current_code(x):
    """옆 = -x, bearing = atan2(-x, z). 카메라 x가 +이면 옆은 -(지금 코드 그대로, R16)."""
    v = only(aruco.detect_markers(render([(2, x, 0.0, 0.20, 0.0)]), K, D0))
    fwd, lat, _, brg = expected(x, 0.20, 0.0)
    assert v.forward == pytest.approx(fwd, abs=0.003)
    assert v.lateral == pytest.approx(lat, abs=0.002)
    assert math.copysign(1, v.lateral) == -math.copysign(1, x)
    assert v.bearing == pytest.approx(brg, abs=math.radians(1.0))


@pytest.mark.parametrize("yaw_deg", [20.0, -20.0])
def test_heading_sign_follows_current_code(yaw_deg):
    """heading = atan2(n_x, -n_z)(지금 코드 그대로).

    마커를 카메라 y축 둘레로 +돌리면 heading은 -.
    """
    yaw = math.radians(yaw_deg)
    v = only(aruco.detect_markers(render([(3, 0.0, 0.0, 0.20, yaw)]), K, D0))
    _, _, heading, _ = expected(0.0, 0.20, yaw)
    assert math.degrees(v.heading) == pytest.approx(math.degrees(heading), abs=1.5)
    assert math.copysign(1, v.heading) == -math.copysign(1, yaw_deg)


@pytest.mark.skipif(not hasattr(cv2.aruco, "DetectorParameters_create"),
                    reason="기준 함수는 지금 도킹 코드처럼 OpenCV 4.6 API를 쓴다")
@pytest.mark.parametrize("scene", [
    [(1, 0.0, 0.0, 0.15, 0.0)],
    [(2, 0.025, -0.01, 0.22, math.radians(15))],
    [(3, -0.04, 0.02, 0.30, math.radians(-25))],
])
def test_same_values_as_current_code(scene):
    """같은 영상에서 지금 도킹 코드와 x · y · z · 쿼터니언 · 화면 글자 값이 같다."""
    frame = render(scene)
    ref_pose, ref_labels = original_camera_worker(frame, K, D0)
    poses = aruco.detect_markers(frame, K, D0)
    assert ref_pose is not None and poses
    assert tuple(poses[0]) == pytest.approx(ref_pose, abs=1e-12)
    assert aruco.label(poses[0]) == " | ".join(ref_labels)


def test_marker_id_filter_and_selected_id():
    frame = render([(1, -0.05, 0.0, 0.25, 0.0), (2, 0.05, 0.0, 0.25, 0.0),
                    (7, 0.0, -0.06, 0.25, 0.0)])
    ids = sorted(p.marker_id for p in aruco.detect_markers(frame, K, D0))
    assert ids == [1, 2]  # 7은 쓰지 않는 ID
    assert [p.marker_id for p in aruco.detect_markers(frame, K, D0, selected_id=2)] == [2]
    assert [p.marker_id for p in aruco.detect_markers(frame, K, D0, marker_ids=(1,))] == [1]


def test_no_marker_gives_empty_list():
    blank = np.full((SIZE[1], SIZE[0], 3), 255, np.uint8)
    assert aruco.detect_markers(blank, K, D0) == []
    gray = np.full((SIZE[1], SIZE[0]), 128, np.uint8)
    assert aruco.detect_markers(gray, K, D0) == []


def test_pose_from_pnp_rejects_like_current_code():
    facing, _ = cv2.Rodrigues(FACING)
    assert aruco.pose_from_pnp(1, facing, [0.0, 0.0, 0.2]) is not None
    assert aruco.pose_from_pnp(1, facing, [0.0, 0.0, -0.2]) is None       # 카메라 뒤
    assert aruco.pose_from_pnp(1, np.zeros(3), [0.0, 0.0, 0.2]) is None   # 뒷면(n_z >= 0)
    assert aruco.pose_from_pnp(1, facing, [math.nan, 0.0, 0.2]) is None


def test_camera_from_info():
    matrix, dist = aruco.camera_from_info(K.ravel().tolist(), [0.1, -0.2, 0.0, 0.0, 0.3])
    assert matrix.shape == (3, 3) and np.allclose(matrix, K)
    assert dist.shape == (1, 5)


def test_detector_api_choice():
    """R17: ArucoDetector가 있으면 그것을, 없으면 DetectorParameters_create를 쓴다."""
    class Old:
        DICT = cv2.aruco.DICT_4X4_50

        def getPredefinedDictionary(self, _):
            return "dict"

        def DetectorParameters_create(self):
            return "params"

        def detectMarkers(self, gray, dictionary, parameters=None):
            return ("old", dictionary, parameters), None, None

    class New(Old):
        def DetectorParameters(self):
            return "params"

        def ArucoDetector(self, dictionary, parameters):
            class _D:
                def detectMarkers(self, gray):
                    return ("new", dictionary, parameters), None, None
            return _D()

    old = aruco.Detector(Old())
    assert old.api == "DetectorParameters_create"
    assert old.detect(None)[0] == ("old", "dict", "params")
    new = aruco.Detector(New())
    assert new.api == "ArucoDetector"
    assert new.detect(None)[0] == ("new", "dict", "params")
