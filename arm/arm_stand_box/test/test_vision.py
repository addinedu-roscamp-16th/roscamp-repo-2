"""합성 스테레오 영상에서 상자 자세를 되찾는지, 어긋난 마커를 걸러내는지 본다."""
import numpy as np
import pytest
from arm_stand_box.assets import ASSETS, load_json
from arm_stand_box.vision.box_tracker import BoxTracker, tilt_deg
from arm_stand_box.vision.markers import (
    MarkerParams,
    box_markers,
    detect,
    floor_transform,
)
from synthetic_scene import render, scene

CAL = dict(np.load(ASSETS / "calibration" / "stereo_1280.npz"))
REGISTRATION = load_json("calibration/registration.json")
PARAMS = MarkerParams()
START_M = np.array([0.2732, -0.05, 0.03])        # 정합의 기준 = 시뮬레이션 시작 위치


def floor_from_base(T_base_box):
    return np.linalg.inv(np.array(REGISTRATION["T_base_floor_mm"])) @ T_base_box


def start_box(dx_mm=0.0, dy_mm=0.0):
    T = np.eye(4)
    T[:3, 3] = START_M * 1000 + [dx_mm, dy_mm, 0]
    return T


def see(T_base_box):
    T_cam_floor, markers = scene(CAL, REGISTRATION, floor_from_base(T_base_box))
    left, right = (detect(image) for image in render(CAL, T_cam_floor, markers))
    T_floor_cam = floor_transform(left[0], right[0], CAL, PARAMS)
    return box_markers(left, right, CAL, T_floor_cam, PARAMS), markers


@pytest.mark.parametrize("shift", [(0.0, 0.0), (12.0, -8.0)])
def test_the_box_pose_is_recovered_from_a_stereo_pair(shift):
    seen, drawn = see(start_box(*shift))
    assert set(seen) == set(drawn) and len(seen) >= 3
    position, quat = BoxTracker.from_registration().update(seen)
    expected = START_M * 1000 + [*shift, 0]
    assert position * 1000 == pytest.approx(expected, abs=1.5)
    assert tilt_deg(quat) < 1.0


def test_a_marker_that_disagrees_is_left_out():
    seen, _ = see(start_box())
    good, _ = BoxTracker.from_registration().update(seen)
    bad = dict(seen)
    moved = bad[min(bad)].copy()
    moved[0, 3] += 30.0
    bad[min(bad)] = moved
    position, _ = BoxTracker.from_registration().update(bad)
    assert position * 1000 == pytest.approx(good * 1000, abs=1.5)


def test_no_registered_marker_gives_no_pose():
    assert BoxTracker.from_registration().update({}) is None
    assert BoxTracker.from_registration().update({49: np.eye(4)}) is None


def test_a_floor_marker_of_the_wrong_size_is_refused():
    T_cam_floor, markers = scene(CAL, REGISTRATION, floor_from_base(start_box()))
    left, right = (detect(image) for image in render(CAL, T_cam_floor, markers))
    with pytest.raises(ValueError, match="size"):
        floor_transform(left[0], right[0], CAL, MarkerParams(floor_marker_mm=80.0))


def test_tilt_is_zero_lying_and_ninety_standing():
    assert tilt_deg([1, 0, 0, 0]) == pytest.approx(0.0)
    assert tilt_deg([np.sqrt(0.5), 0, np.sqrt(0.5), 0]) == pytest.approx(90.0)
