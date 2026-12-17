"""12-17: 통과 폭 문. 새 장애물 옆 틈이 넓으면 Nav2에 맡기고, 좁거나 모르거나 Nav2가 멈추면 요청한다."""
import math
import types

import numpy as np
import pode_avoidance.lidar_avoidance as la


def box(x0, x1, y0, y1, step=0.005):
    """앞에서 본 상자 앞면 점(로봇 좌표)."""
    ys = np.arange(y0, y1 + 1e-9, step)
    return np.column_stack((np.full_like(ys, x0), ys))


def wall(y, x0=0.0, x1=0.6, step=0.01):
    xs = np.arange(x0, x1 + 1e-9, step)
    return np.column_stack((xs, np.full_like(xs, y)))


def test_gap_between_box_and_walls():
    obstacle = box(0.20, 0.20, -0.05, 0.05)
    boundary = np.vstack((wall(0.20), wall(-0.12)))
    gaps = la.side_gaps(obstacle, boundary)
    assert math.isclose(gaps['left'], 0.15, abs_tol=1e-6)
    assert math.isclose(gaps['right'], 0.07, abs_tol=1e-6)
    assert math.isclose(gaps['passable'], 0.15, abs_tol=1e-6)


def test_boundary_outside_obstacle_depth_is_ignored():
    obstacle = box(0.20, 0.20, -0.05, 0.05)
    # 장애물 x 구간(0.20~0.30) 밖의 좁은 점은 틈을 줄이지 않는다
    boundary = np.vstack((wall(0.08, x0=0.40, x1=0.6), wall(0.30), wall(-0.30)))
    gaps = la.side_gaps(obstacle, boundary)
    assert math.isclose(gaps['left'], 0.25, abs_tol=1e-6)


def test_no_boundary_without_rays_is_unknown():
    gaps = la.side_gaps(box(0.20, 0.20, -0.05, 0.05), np.zeros((0, 2)))
    assert gaps == {'left': None, 'right': None, 'passable': None}


def scan_of(points_by_angle, n=720, range_max=8.0):
    """로봇 좌표의 점을 넣은 가짜 360° 스캔. 나머지 빔은 무반사(+inf)."""
    inc = 2 * math.pi / n
    ranges = [math.inf] * n
    for x, y in points_by_angle:
        lx, ly = la.LIDAR_X - x, la.LIDAR_Y - y        # 로봇 점 = LIDAR - r(cos, sin)
        raw = math.atan2(ly, lx)
        i = int(round((raw + math.pi) / inc)) % n
        ranges[i] = min(ranges[i], math.hypot(lx, ly))
    return types.SimpleNamespace(ranges=ranges, angle_min=-math.pi, angle_increment=inc,
                                 range_min=0.05, range_max=range_max)


def test_open_side_counts_passing_beams():
    obstacle = box(0.20, 0.20, -0.05, 0.05)
    scan = scan_of([tuple(p) for p in np.vstack((obstacle, wall(-0.10)))])
    rays = la.scan_rays_robot(scan)
    gaps = la.side_gaps(obstacle, wall(-0.10), rays, scan.range_max)
    assert gaps['left'] == math.inf          # 왼쪽은 빔이 지나감
    assert math.isclose(gaps['right'], 0.05, abs_tol=1e-6)
    assert gaps['passable'] == math.inf


def test_scan_rays_match_footprint_points_frame():
    scan = scan_of([(0.30, 0.10)])
    x, y, _, _, _, hit = la.scan_rays_robot(scan)
    assert hit.sum() == 1
    assert math.isclose(x[hit][0], 0.30, abs_tol=0.005)
    assert math.isclose(y[hit][0], 0.10, abs_tol=0.005)


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def gate_node(passables, stopped=False):
    node = la.SensorFusion.__new__(la.SensorFusion)
    log = types.SimpleNamespace(info=lambda *a, **k: None)
    node.get_logger = lambda: log
    node.width = node.new_width_track()
    node.width_log_time = 0.0
    seq = iter(passables)
    node.obstacle_gaps = lambda sel, scan: {'left': None, 'right': None, 'passable': next(seq)}
    node.is_stopped = lambda: stopped
    return node


def scans(k):
    return types.SimpleNamespace(header=types.SimpleNamespace(
        stamp=types.SimpleNamespace(sec=k, nanosec=0)))


SEL = {'map_match': ('new',)}


def test_narrow_needs_confirm_scans():
    node = gate_node([0.12] * 5)
    got = [node.width_gate(SEL, scans(k), 100.0 + k * 0.1)[0]
           for k in range(la.WIDTH_CONFIRM_SCANS)]
    assert got[:-1] == [False] * (la.WIDTH_CONFIRM_SCANS - 1)
    assert got[-1] is True


def test_same_scan_does_not_count_twice():
    node = gate_node([0.12] * 5)
    for _ in range(5):
        want, _ = node.width_gate(SEL, scans(1), 100.0)
    assert node.width['narrow'] == 1


def test_wide_leaves_nav2_until_stalled():
    node = gate_node([0.30] * 50, stopped=True)
    assert node.width_gate(SEL, scans(0), 100.0) == (False, 'wide')
    assert node.width_gate(SEL, scans(1), 100.0 + la.STALL_HANDOFF_S - 0.1) == (False, 'wide')
    assert node.width_gate(SEL, scans(2), 100.0 + la.STALL_HANDOFF_S) == (True, 'stalled')


def test_wide_and_moving_never_requests():
    node = gate_node([math.inf] * 50, stopped=False)
    assert all(not node.width_gate(SEL, scans(k), 100.0 + k)[0] for k in range(20))


def test_unknown_requests_like_before():
    node = gate_node([None])
    assert node.width_gate(SEL, scans(0), 100.0) == (True, 'unknown')


def test_gate_off_requests_like_before(monkeypatch):
    monkeypatch.setattr(la, 'WIDTH_GATE', False)
    node = gate_node([0.30])
    assert node.width_gate(SEL, scans(0), 100.0) == (True, 'gate_off')


def test_obstacle_gaps_uses_map_walls_hidden_from_lidar():
    """로봇이 지도 +x를 보고, 라이다는 180° 돌아 달림(yaw=pi). 지도 벽 y=+0.22만 있고 라이다엔 상자만 보인다."""
    obstacle = box(0.20, 0.20, -0.05, 0.05)
    scan = scan_of([tuple(p) for p in obstacle])
    scan.header = types.SimpleNamespace(stamp=types.SimpleNamespace(sec=1, nanosec=0))
    node = la.SensorFusion.__new__(la.SensorFusion)
    hit_idx = [i for i, r in enumerate(scan.ranges) if math.isfinite(r)]
    residuals = {i: 0.5 for i in hit_idx}       # 상자 점은 지도보다 튀어나옴
    lidar_pose = (1.0 + la.LIDAR_X, 2.0, math.pi)
    node.map_reference = lambda s: (None, residuals, 0.0, set(), set(), lidar_pose, None)
    xs = np.arange(0.9, 1.6, 0.05)
    node.map_occupied = np.column_stack((xs, np.full_like(xs, 2.22)))   # 왼쪽 벽
    cluster = [{'index': i} for i in hit_idx]
    gaps = node.obstacle_gaps({'cluster': cluster}, scan)
    assert math.isclose(gaps['left'], 0.17, abs_tol=0.01)
    assert gaps['right'] == math.inf


def test_log_marks_handoff_change():
    logged = []
    node = gate_node([0.12] * 5)
    node.get_logger = lambda: types.SimpleNamespace(info=logged.append)
    for k in range(la.WIDTH_CONFIRM_SCANS):
        node.width_gate(SEL, scans(k), 100.0 + k * 0.1)
    # 이유(narrow)는 그대로여도 요청이 바뀐 순간은 남긴다
    assert len(logged) == 2 and '"handoff": true' in logged[-1] and '"changed": true' in logged[-1]
