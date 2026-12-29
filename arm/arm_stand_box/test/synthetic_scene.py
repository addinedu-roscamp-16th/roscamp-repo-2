"""카메라 보정값으로 만든 합성 스테레오 영상: 자세를 아는 바닥 마커와 상자 마커를 그린다."""
import cv2 as cv
import numpy as np

SIZE = (1280, 720)
FINE = 4                     # 이 배율로 크게 그린 뒤 줄여 경계를 부드럽게 한다
FLOOR_MM, BOX_MM = 50.0, 22.0


def square(mm):
    h = mm / 2
    return np.array([[-h, h, 0], [h, h, 0], [h, -h, 0], [-h, -h, 0]], float)   # TL TR BR BL


def place(T, points):
    return (T[:3, :3] @ points.T).T + T[:3, 3]


def _draw(image, marker_id, corners_px):
    side, border = 480, 80
    dictionary = cv.aruco.getPredefinedDictionary(cv.aruco.DICT_4X4_50)
    tile = np.full((side + 2 * border,) * 2, 255, np.uint8)
    make = getattr(cv.aruco, "generateImageMarker", None) or cv.aruco.drawMarker
    tile[border:-border, border:-border] = make(dictionary, marker_id, side)
    a, b = border - 0.5, border + side - 0.5
    source = np.float32([[a, a], [b, a], [b, b], [a, b]])
    H = cv.getPerspectiveTransform(source, np.float32((corners_px + 0.5) * FINE - 0.5))
    size = (SIZE[0] * FINE, SIZE[1] * FINE)
    warped = cv.warpPerspective(tile, H, size)
    mask = cv.warpPerspective(np.full_like(tile, 255), H, size)
    image[mask > 127] = warped[mask > 127]


def render(cal, T_cam_floor, T_floor_markers, floor_id=0):
    """→ (왼쪽, 오른쪽) BGR 영상. T_floor_markers = {ID: 4x4 바닥 ← 마커 mm}."""
    views = [(np.zeros(3), np.zeros(3), cal["K1"], cal["D1"]),
             (cv.Rodrigues(cal["R"])[0], cal["T"], cal["K2"], cal["D2"])]
    out = []
    for rvec, tvec, K, D in views:
        image = np.full((SIZE[1] * FINE, SIZE[0] * FINE), 200, np.uint8)
        targets = [(floor_id, place(T_cam_floor, square(FLOOR_MM)))]
        targets += [(m, place(T_cam_floor, place(T, square(BOX_MM))))
                    for m, T in T_floor_markers.items()]
        for marker_id, points in targets:
            px, _ = cv.projectPoints(points, rvec, tvec, K, D)
            _draw(image, marker_id, px.reshape(4, 2))
        image = cv.resize(image, SIZE, interpolation=cv.INTER_AREA)
        out.append(cv.cvtColor(image, cv.COLOR_GRAY2BGR))
    return out


def scene(cal, registration, box_in_floor):
    """등록된 상자 마커 가운데 카메라를 향한 것을 상자 자세에 맞춰 놓는다."""
    baseline = (-cal["R"].T @ cal["T"].reshape(3)) / 2
    T = np.eye(4)                                    # 카메라 ← 바닥: 위에서 25° 기울여 봄
    tilt = np.radians(25)
    T[:3, :3] = np.array([[1, 0, 0], [0, -np.cos(tilt), -np.sin(tilt)],
                          [0, np.sin(tilt), -np.cos(tilt)]])
    T[:3, 3] = [baseline[0] - 40, -60, 560]
    markers = {int(m): box_in_floor @ np.array(v)
               for m, v in registration["T_box_marker_mm"].items()}
    facing = {m: v for m, v in markers.items() if v[2, 2] > 0.7}
    return T, facing
