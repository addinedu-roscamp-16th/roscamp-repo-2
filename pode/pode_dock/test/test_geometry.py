"""geometry.py 시험 (도킹 문서 4.7)."""
import math

from conftest import make_pose
from pode_dock import geometry as g


def test_marker_values_match_code_formula():
    pose = make_pose(2, 0.20, 0.02, math.radians(4.0))
    v = g.marker_values(pose)
    assert math.isclose(v.forward, 0.20)
    assert math.isclose(v.lateral, 0.02)
    assert math.isclose(math.degrees(v.heading), 4.0, abs_tol=1e-9)
    assert math.isclose(v.bearing, math.atan2(0.02, 0.20))


def test_marker_values_rejects_back_side_and_behind():
    back = g.MarkerPose(1, 0.0, 0.0, 0.2, 0.0, 0.0, 0.0, 1.0)   # 마커 법선이 카메라와 같은 쪽
    assert g.marker_values(back) is None
    behind = make_pose(1, -0.1, 0.0, 0.0)
    assert g.marker_values(behind) is None


def test_select_marker():
    poses = (make_pose(1, 0.3, 0.05, 0.0),    # bearing 약 9.5°
             make_pose(2, 0.3, -0.01, 0.0),   # 약 -1.9° ← 가장 정면
             make_pose(3, 0.3, 0.02, 0.0))    # 약 3.8°
    assert g.select_marker(poses, (1, 2, 3)).marker_id == 2
    markers = {"WORK": 1}
    assert g.allowed_marker_ids("WORK", markers) == (1,)
    assert g.select_marker(poses, g.allowed_marker_ids("WORK", markers)).marker_id == 1
    assert g.allowed_marker_ids("OUTBOUND", markers) == (1, 2, 3)   # 목록에 없는 dock_id
    assert g.select_marker(poses, (4,)) is None


def test_median_pose():
    good = g.MarkerValues(0.150, 0.002, math.radians(1.0), 0.01)
    same = [good] * 8
    spiky = [good] * 7 + [g.MarkerValues(0.500, -0.080, math.radians(-30.0), -0.5)]
    assert g.median_values(spiky) == g.median_values(same) == good


def test_measure_window():
    stopped_at, settle = 10.0, 0.4
    stamps = [10.1, 10.39, 10.4, 10.55, 11.0]
    kept = [s for s in stamps if g.in_measure_window(s, stopped_at, settle)]
    assert kept == [10.4, 10.55, 11.0]


def test_converged():
    tol = 0.005
    assert g.within(0.005, tol)
    assert g.within(-0.005, tol)
    assert g.within(0.105 - 0.10, tol)     # 부동소수로 0.0050000000000000044
    assert not g.within(0.0051, tol)
    assert not g.within(-0.0051, tol)


def test_error_sign():
    planned = g.Pose2(1.0, 2.0, math.radians(30.0))
    ahead = g.advance(planned, 0.01)
    ex, ey, eyaw = g.end_pose_error(ahead, planned)
    assert math.isclose(ex * 100, 1.0, abs_tol=1e-9) and abs(ey) < 1e-12 and abs(eyaw) < 1e-12
    turned = g.Pose2(planned.x, planned.y, planned.yaw + math.radians(2.0))
    assert math.isclose(math.degrees(g.end_pose_error(turned, planned)[2]), 2.0, abs_tol=1e-9)
    c, s = math.cos(planned.yaw), math.sin(planned.yaw)
    left = g.Pose2(planned.x - 0.02 * s, planned.y + 0.02 * c, planned.yaw)
    assert math.isclose(g.end_pose_error(left, planned)[1], 0.02, abs_tol=1e-12)


def test_ideal_wall_pose_signs():
    origin = g.Pose2(0.0, 0.0, 0.0)
    # 목표보다 1 cm 가까이(앞 거리 0.14, 목표 0.15): 로봇은 이상적 자세보다 1 cm 앞
    ideal = g.ideal_wall_pose(origin, 0.14, 0.0, 0.0, 0.15)
    assert math.isclose(g.end_pose_error(origin, ideal)[0], 0.01, abs_tol=1e-12)
    # 마커가 오른쪽에 보임(lateral +): 로봇은 마커 선보다 왼쪽(왼쪽 +)
    ideal = g.ideal_wall_pose(origin, 0.15, 0.004, 0.0, 0.15)
    assert math.isclose(g.end_pose_error(origin, ideal)[1], 0.004, abs_tol=1e-12)
    # heading +: 로봇이 벽 수직 방향보다 반시계로 돌아 있음
    ideal = g.ideal_wall_pose(origin, 0.15, 0.0, math.radians(2.0), 0.15)
    assert math.isclose(math.degrees(g.end_pose_error(origin, ideal)[2]), 2.0, abs_tol=1e-9)
    # 비스듬하면 옆 위치는 지금 코드의 ID 3 식 side = l·cos h − f·sin h와 같다
    f, lat, h = 0.10, 0.003, math.radians(-4.0)
    ideal = g.ideal_wall_pose(origin, f, lat, h, 0.10)
    assert math.isclose(g.end_pose_error(origin, ideal)[1], lat * math.cos(h) - f * math.sin(h),
                        abs_tol=1e-12)


def test_calc_angular():
    assert g.calc_angular(1.0, 1.2, 0.25, 0.05) == 0.25
    assert g.calc_angular(0.01, 1.2, 0.25, 0.05) == 0.05
    assert g.calc_angular(-0.01, 1.2, 0.25, 0.05) == -0.05
    assert g.calc_angular(0.0, 1.2, 0.25, 0.05) == 0.0
