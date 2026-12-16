"""회피 판단 fusion.py 단위 시험(회피 문제정의 4.7, ROS 없이 돈다).

각도는 로봇 기준 정면 0 · 왼쪽 + · 라디안(R2). 합성 스캔은 실물 pinky 라이다와 같은 모양
(−180° ~ 180°, 0.5° 간격 720점, 라이다 yaw 180°, 회피 S0)이다.
"""
import math
import sys
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PKG))

from podeamr import fusion as F  # noqa: E402

N_BEAMS = 720
INC = 2 * math.pi / N_BEAMS
ANGLE_MIN = -math.pi
W = 640  # 영상 폭
BOX_HALF = math.radians(5)


def scan_with(obstacles, stamp=10.0, frame_id="rplidar_link"):
    """obstacles: [(로봇 기준 각도 rad, 거리 m, 폭 rad)]. 나머지 빔은 inf(무시됨)."""
    ranges = [float("inf")] * N_BEAMS
    for angle, distance, width in obstacles:
        n = max(1, int(round(width / INC)))
        for k in range(-(n // 2), n - n // 2):
            raw = F.robot_to_lidar_angle(angle + k * INC)
            i = int(round((raw - ANGLE_MIN) / INC)) % N_BEAMS
            ranges[i] = distance
    return F.Scan(ranges, ANGLE_MIN, INC, 0.05, 40.0, stamp, frame_id)


def box_at(angle, half_width=BOX_HALF, conf=0.9, name="person"):
    return F.Box(angle - half_width, angle + half_width, conf, name)


def fusion(enabled=True):
    f = F.Fusion()
    f.set_enabled(enabled)
    return f


def step(f, scan, yolo=None, now=10.0, image_age=0.05, scan_age=0.05):
    return f.step(now, scan, now - scan_age, now - image_age, yolo)


def test_clusters_split():
    f = fusion()
    p = f.p
    # 같은 방향 근처에 거리가 threshold보다 더 차이 나는 두 무리 → 두 덩어리
    far_gap = p.cluster_distance_threshold + 0.10
    scan = scan_with([(math.radians(5), 0.50, math.radians(3)),
                      (math.radians(-5), 0.50 + far_gap, math.radians(3))])
    assert len(f.extract_lidar_clusters(scan)) == 2
    # 거리 차이가 threshold 안이고 붙어 있으면 한 덩어리
    scan = scan_with([(math.radians(0), 0.50, math.radians(3)),
                      (math.radians(2), 0.55, math.radians(2))])
    assert len(f.extract_lidar_clusters(scan)) == 1
    # cluster_min_points(2)보다 적은 점(1점)은 덩어리가 아님
    single = [float("inf")] * N_BEAMS
    single[int(round((F.robot_to_lidar_angle(0.0) - ANGLE_MIN) / INC)) % N_BEAMS] = 0.4
    assert f.extract_lidar_clusters(F.Scan(single, ANGLE_MIN, INC, 0.05, 40.0)) == []
    # 시야(±31°) 밖은 버림
    assert f.extract_lidar_clusters(scan_with([(math.radians(60), 0.3, math.radians(5))])) == []


def test_angle_convention():
    # 라이다 원래 각도 π(로봇 정면)가 로봇 기준 0, π − 0.5(지금 코드 기준 오른쪽)가 −0.5
    assert F.lidar_to_robot_angle(math.pi) == pytest.approx(0.0, abs=1e-12)
    assert F.lidar_to_robot_angle(math.pi - 0.5) == pytest.approx(-0.5)
    # 원본 식 −(θ + π)(오른쪽 +)과 부호만 반대
    for raw in (math.pi - 0.3, math.pi + 0.2, -math.pi + 0.4):
        original = F.normalize_angle(-(raw + math.pi))
        assert F.lidar_to_robot_angle(raw) == pytest.approx(-original)
    # 돌린 영상의 왼쪽 끝(u = 0)이 +hfov/2, 오른쪽 끝이 −hfov/2
    half = math.radians(62.0 / 2)
    assert F.camera_x_to_angle(0, W, 62.0) == pytest.approx(half)
    assert F.camera_x_to_angle(W, W, 62.0) == pytest.approx(-half)
    assert F.camera_x_to_angle(W / 2, W, 62.0) == pytest.approx(0.0, abs=1e-12)


def test_avoid_direction_same():
    # 왼쪽(+) 장애물 0.10 m → AVOID, 오른쪽 회전(−0.35)
    f = fusion()
    out = step(f, scan_with([(math.radians(10), 0.10, math.radians(4))]))
    assert out.state == F.AVOID and out.cmd == (0.0, pytest.approx(-0.35))
    assert out.target.angle > 0
    # 오른쪽(−) 장애물 → 왼쪽 회전(+0.35)
    f = fusion()
    out = step(f, scan_with([(math.radians(-10), 0.10, math.radians(4))]))
    assert out.state == F.AVOID and out.cmd == (0.0, pytest.approx(0.35))


def test_release():
    f = fusion()
    assert step(f, scan_with([(math.radians(10), 0.10, math.radians(4))])).state == F.AVOID
    # 같은 타깃이 멀어지면 거리는 EMA로 천천히 오른다. 0.20 m 이상이 되는 주기에 FORWARD
    distances = [0.12, 0.14, 0.16, 0.18, 0.20, 0.22, 0.24, 0.26, 0.28, 0.30, 0.32, 0.34]
    released = None
    for k, d in enumerate(distances):
        out = step(f, scan_with([(math.radians(10), d, math.radians(4))]), now=10.0 + 0.1 * (k + 1))
        if out.state == F.FORWARD:
            released = out
            break
        assert out.target.distance < f.p.release_distance
    assert released is not None
    assert released.target.distance >= f.p.release_distance
    assert released.cmd == (pytest.approx(0.05), 0.0)


def test_person_stop():
    f = fusion()
    scan = scan_with([(math.radians(5), 0.18, math.radians(4))])
    out = step(f, scan, F.YoloResult(10.0, [box_at(math.radians(5), name="person")]))
    assert out.state == F.PERSON_STOP and out.cmd == (0.0, 0.0)
    # R6: 회피 대상 덩어리가 선택되지 않으므로 obstacle_detected는 false, 사람은 판단 결과로 알림
    assert not out.obstacle_detected
    assert [d.class_id for d in out.detections] == [F.PERSON]
    # 0.20 m보다 멀면 사람 정지가 아님(직진)
    f = fusion()
    scan = scan_with([(math.radians(5), 0.25, math.radians(4))])
    out = step(f, scan, F.YoloResult(10.0, [box_at(math.radians(5), name="person")]))
    assert out.state == F.FORWARD and out.cmd == (pytest.approx(0.05), 0.0)


def test_stale_scan_stops():
    f = fusion()
    scan = scan_with([(0.0, 0.5, math.radians(4))])
    out = step(f, scan, scan_age=1.01)
    assert out.state == F.NO_SCAN and out.cmd == (0.0, 0.0)
    assert not out.obstacle_detected
    assert step(f, None).state == F.NO_SCAN


def test_stale_image_stops():
    f = fusion()
    scan = scan_with([(0.0, 0.5, math.radians(4))])
    out = step(f, scan, image_age=f.p.image_timeout + 0.01)
    assert out.state == F.NO_CAMERA and out.cmd == (0.0, 0.0)
    out = f.step(10.0, scan, 9.95, None, None)   # 영상을 한 번도 못 받음
    assert out.state == F.NO_CAMERA and out.cmd == (0.0, 0.0)


def test_old_detection_ignored():
    # 사람이 0.10 m에 있지만 그 YOLO 결과의 영상 stamp가 scan stamp보다 1.0 s 넘게 차이 → 짝짓지 않음
    f = fusion()
    scan = scan_with([(math.radians(5), 0.10, math.radians(4))], stamp=10.0)
    out = step(f, scan, F.YoloResult(8.9, [box_at(math.radians(5), name="person")]))
    assert out.state == F.AVOID          # 사람 정지가 아니라 장애물 회피
    assert out.target.class_name is None
    assert out.detections[0].class_id == F.UNKNOWN
    # 1.0 s 안이면 짝지음 → 사람 정지
    f = fusion()
    out = step(f, scan, F.YoloResult(9.1, [box_at(math.radians(5), name="person")]))
    assert out.state == F.PERSON_STOP


def test_disabled_no_output():
    f = fusion(enabled=False)
    out = step(f, scan_with([(math.radians(10), 0.10, math.radians(4))]))
    assert out.cmd is None and out.state == F.DISABLED
    assert out.judged_state == F.AVOID      # 판단은 원본처럼 계속(원본 publish_cmd만 막음)
    for o in (step(f, None), step(f, scan_with([]), image_age=1.0)):
        assert o.cmd is None and o.state == F.DISABLED


def test_detections_classes():
    f = fusion()
    scan = scan_with([(math.radians(20), 0.6, math.radians(3)),
                      (math.radians(8), 0.7, math.radians(3)),
                      (math.radians(-8), 0.8, math.radians(3)),
                      (math.radians(-22), 0.9, math.radians(3))])
    yolo = F.YoloResult(10.0, [box_at(math.radians(20), math.radians(3), 0.8, "person"),
                               box_at(math.radians(8), math.radians(3), 0.7, "amr_pode"),
                               box_at(math.radians(-8), math.radians(3), 0.6, "cart")])
    out = step(f, scan, yolo)
    by_angle = sorted(out.detections, key=lambda d: -math.atan2(d.y, d.x))
    assert [d.class_id for d in by_angle] == [F.PERSON, F.ROBOT, F.OBJECT, F.UNKNOWN]
    assert [d.score for d in by_angle] == [pytest.approx(0.8), pytest.approx(0.7),
                                           pytest.approx(0.6), 0.0]


def test_detections_frame_sign():
    f = fusion()
    # 왼쪽 덩어리: 가장 가까운 점이 0.40 m(나머지는 0.45 m)
    left = math.radians(15)
    scan = scan_with([(left, 0.45, math.radians(4))])
    i = int(round((F.robot_to_lidar_angle(left) - ANGLE_MIN) / INC)) % N_BEAMS
    scan.ranges[i] = 0.40
    det = step(f, scan).detections
    assert len(det) == 1
    beam_angle = F.lidar_to_robot_angle(ANGLE_MIN + i * INC)
    assert det[0].y > 0
    assert det[0].x == pytest.approx(0.40 * math.cos(beam_angle))
    assert det[0].y == pytest.approx(0.40 * math.sin(beam_angle))
    # detect_range_m(1.0) 밖은 넣지 않음
    assert step(fusion(), scan_with([(left, 1.5, math.radians(4))])).detections == []


def test_detections_when_disabled():
    f = fusion(enabled=False)
    scan = scan_with([(math.radians(5), 0.5, math.radians(4))])
    out = step(f, scan, F.YoloResult(10.0, [box_at(math.radians(5), name="person")]))
    assert out.cmd is None
    assert [d.class_id for d in out.detections] == [F.PERSON]
    # 시야 안이 비면 빈 목록(메시지는 노드가 빈 채로 냄)
    assert step(f, scan_with([(math.radians(80), 0.5, math.radians(4))])).detections == []


def test_detections_lost():
    f = fusion()
    scan = scan_with([(0.0, 0.5, math.radians(4))])
    lost = step(f, scan, image_age=1.0).detections
    assert [(d.class_id, d.x, d.y) for d in lost] == [(F.CAMERA_LOST, 0.0, 0.0)]
    lost = step(f, scan, scan_age=2.0).detections
    assert [(d.class_id, d.x, d.y) for d in lost] == [(F.SCAN_LOST, 0.0, 0.0)]


# ---- 영상 끊김(NO_CAMERA) 뒤 복구: 오래된 판단 정보를 쓰지 않는지 (S2 확인 요청) ----
def test_recovery_old_yolo_ignored():
    """끊기기 전 사람 상자는, 복구 뒤 scan stamp와 1.0 s 넘게 차이 나면 쓰지 않는다(R3)."""
    f = fusion()
    person = F.YoloResult(10.0, [box_at(math.radians(5), name="person")])
    near = [(math.radians(5), 0.12, math.radians(4))]
    assert step(f, scan_with(near, stamp=10.0), person, now=10.0).state == F.PERSON_STOP
    assert step(f, scan_with(near, stamp=11.0), person, now=11.0, image_age=0.9).state == F.NO_CAMERA
    out = step(f, scan_with(near, stamp=11.5), person, now=11.5)    # 영상 복구, YOLO는 아직 옛 결과
    assert out.state == F.AVOID                      # 사람 정지가 아니라 LiDAR 장애물로만 판단
    assert out.target.class_name is None and out.detections[0].class_id == F.UNKNOWN


def test_recovery_new_target_resets_ema():
    """끊김 동안 장애물이 바뀌었으면(8° 또는 0.30 m 넘게) 복구 첫 주기에 EMA를 지우고 새 값을 쓴다."""
    f = fusion()
    for k in range(3):
        step(f, scan_with([(math.radians(15), 0.60, math.radians(4))]), now=10.0 + 0.1 * k)
    assert step(f, scan_with([(math.radians(15), 0.60, math.radians(4))]),
                now=11.0, image_age=0.9).state == F.NO_CAMERA
    new = scan_with([(math.radians(-20), 0.70, math.radians(4))])
    out = step(f, new, now=11.5)
    expect_angle, expect_dist = f.get_cluster_info(f.extract_lidar_clusters(new)[0])
    assert out.target.angle == pytest.approx(expect_angle)        # 옛 각도와 섞이지 않음
    assert out.target.distance == pytest.approx(expect_dist)
    assert ("info", "Target Switched - EMA Reset") in out.events


def test_recovery_closer_obstacle_used_at_once():
    """같은 타깃이라도 끊김 동안 가까워졌으면 복구 첫 주기에 가까운 거리를 바로 쓴다(EMA 거리 규칙)."""
    f = fusion()
    for k in range(3):
        step(f, scan_with([(math.radians(10), 0.40, math.radians(4))]), now=10.0 + 0.1 * k)
    step(f, scan_with([(math.radians(10), 0.40, math.radians(4))]), now=11.0, image_age=0.9)
    out = step(f, scan_with([(math.radians(10), 0.12, math.radians(4))]), now=11.5)
    assert out.target.distance == pytest.approx(0.12)
    assert out.state == F.AVOID and out.cmd == (0.0, pytest.approx(-0.35))
