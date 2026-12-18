"""person_detector 판단 부분 시험(YOLO 없이)."""
import numpy as np
from sensor_msgs.msg import Image

import math

from pode_vision.person_detector import Hysteresis, box_bearings, lidar_to_robot_angle, scan_distance, to_bgr


def test_lidar_angle_convention_front_is_pi():
    assert abs(lidar_to_robot_angle(math.pi)) < 1e-9
    assert abs(lidar_to_robot_angle(-math.pi - 0.3) - 0.3) < 1e-9  # 오른쪽 양수


def test_box_bearings_center_and_right():
    lo, hi = box_bearings(300, 340, fx=400.0, cx=320.0)
    assert lo < 0 < hi
    lo, hi = box_bearings(520, 600, fx=400.0, cx=320.0)
    assert 0 < lo < hi


def test_scan_distance_takes_nearest_in_sector():
    # 라이다 각도 -pi ~ pi, 1도 간격. 로봇 앞(라이다 pi 근처)에 0.18 m, 옆에 0.05 m
    n = 360
    inc = 2 * math.pi / n
    ranges = [2.0] * n
    front = n - 1                         # 라이다 각도 pi - inc → 로봇 약 +1도
    ranges[front] = 0.18
    side = n // 4                         # 로봇 기준 옆(90도쯤)
    ranges[side] = 0.05
    ranges[front - 2] = float("inf")
    d = scan_distance(ranges, -math.pi, inc, 0.02, 8.0, math.radians(-10), math.radians(10))
    assert abs(d - 0.18) < 1e-9
    assert scan_distance(ranges, -math.pi, inc, 0.02, 8.0, math.radians(40), math.radians(42)) == 2.0
    assert scan_distance([0.0, float("nan")], -math.pi, inc, 0.02, 8.0, -4.0, 4.0) is None


def test_hysteresis_needs_streak_and_holds_off_time():
    g = Hysteresis(on_frames=2, off_s=1.0)
    assert g.update(True, 0.0) is False
    assert g.update(True, 0.1) is True
    assert g.update(False, 0.5) is True      # 1 s 안 지남
    assert g.update(False, 1.2) is False
    assert g.update(True, 2.0) is False      # 연속이 다시 필요
    assert g.update(False, 2.1) is False


def test_to_bgr_respects_step_padding():
    msg = Image(height=2, width=2, encoding="bgr8", step=8)
    msg.data = bytes(range(16))
    img = to_bgr(msg)
    assert img.shape == (2, 2, 3)
    assert img[1, 0].tolist() == [8, 9, 10]
