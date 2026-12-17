"""지도 광선 계산(cast_map_rays)이 12-17 이전의 빔별 Python 반복과 같은 결과를 내는지 본다(노드를 띄우지 않음)."""
import math
import random
from types import SimpleNamespace

import numpy as np
import pytest

la = pytest.importorskip('pode_avoidance.lidar_avoidance')


def old_cast(scan, cells, resolution, origin, lidar):
    """12-17 이전 map_reference 안의 반복을 그대로 옮긴 것(비교 기준)."""
    ox, oy, origin_yaw = origin
    tx, ty, yaw = lidar
    height, width = cells.shape

    def map_cell(x, y):
        dx, dy = x - ox, y - oy
        local_x = math.cos(origin_yaw) * dx + math.sin(origin_yaw) * dy
        local_y = -math.sin(origin_yaw) * dx + math.cos(origin_yaw) * dy
        col = math.floor(local_x / resolution)
        row = math.floor(local_y / resolution)
        if 0 <= row < height and 0 <= col < width:
            return row, col
        return None

    residuals, unmapped_returns, uncertain = {}, set(), set()
    max_range = min(scan.range_max, 2.0)
    step = resolution / 2
    for index, observed in enumerate(scan.ranges):
        if not math.isfinite(observed) or not scan.range_min <= observed <= scan.range_max:
            continue
        raw_angle = scan.angle_min + index * scan.angle_increment
        if abs(math.degrees(la.lidar_to_robot_angle(raw_angle))) > la.CAMERA_HALF_FOV_DEG:
            continue
        heading = yaw + raw_angle
        c, s = math.cos(heading), math.sin(heading)
        predicted = None
        left_known_map = False
        travel = scan.range_min
        while travel <= max_range:
            cell = map_cell(tx + travel * c, ty + travel * s)
            if cell is None or cells[cell] < 0:
                left_known_map = True
                break
            if cells[cell] >= 65:
                predicted = travel
                break
            travel += step
        if predicted is not None:
            residuals[index] = predicted - observed
        elif left_known_map:
            uncertain.add(index)
        elif observed < max_range:
            unmapped_returns.add(index)
    return residuals, unmapped_returns, uncertain


def arena(rng, unknown=True):
    """경기장 비슷한 지도: 벽 테두리, 안쪽 블록 몇 개, (선택) 모르는 칸."""
    cells = np.zeros((128, 228), dtype=np.int16)
    cells[:15, :] = cells[-15:, :] = 100
    cells[:, :15] = cells[:, -15:] = 100
    for _ in range(6):
        r, c = rng.randrange(20, 100), rng.randrange(20, 200)
        cells[r:r + rng.randrange(3, 12), c:c + rng.randrange(3, 30)] = 100
    if unknown:
        r, c = rng.randrange(20, 100), rng.randrange(20, 200)
        cells[r:r + 8, c:c + 8] = -1
    return cells


def make_scan(rng, n=455):
    ranges = []
    for _ in range(n):
        roll = rng.random()
        ranges.append(math.inf if roll < 0.05 else
                      float('nan') if roll < 0.08 else
                      0.0 if roll < 0.1 else rng.uniform(0.05, 3.0))
    return SimpleNamespace(ranges=ranges, range_min=0.05, range_max=12.0,
                           angle_min=-math.pi, angle_increment=2 * math.pi / n)


@pytest.mark.parametrize('seed', range(40))
def test_same_result_as_the_old_loop(seed):
    rng = random.Random(seed)
    cells = arena(rng, unknown=seed % 2 == 0)
    origin = (-0.15, -0.15, 0.0) if seed % 3 else (-0.15, -0.15, rng.uniform(-0.2, 0.2))
    lidar = (rng.uniform(0.0, 2.0), rng.uniform(0.0, 1.0), rng.uniform(-math.pi, math.pi))
    scan = make_scan(rng)
    new = la.cast_map_rays(scan, cells, 0.01, origin, lidar)
    old = old_cast(scan, cells, 0.01, origin, lidar)
    assert new[0] == old[0]          # 예상 - 측정 값까지 정확히 같다
    assert new[1] == old[1]
    assert new[2] == old[2]
    assert new[0] or new[1] or new[2], 'the case must look at some beams'


def test_lidar_outside_the_map_marks_beams_uncertain():
    rng = random.Random(1)
    cells = arena(rng)
    scan = make_scan(rng)
    new = la.cast_map_rays(scan, cells, 0.01, (-0.15, -0.15, 0.0), (5.0, 5.0, 0.0))
    assert new == old_cast(scan, cells, 0.01, (-0.15, -0.15, 0.0), (5.0, 5.0, 0.0))
    assert not new[0] and new[2]


@pytest.mark.parametrize('seed', range(200))
def test_median_small_matches_numpy(seed):
    rng = random.Random(seed)
    values = [rng.uniform(-0.5, 0.5) for _ in range(rng.choice([3, 4, 5]))]
    assert la.median_small(values) == float(np.median(values))
