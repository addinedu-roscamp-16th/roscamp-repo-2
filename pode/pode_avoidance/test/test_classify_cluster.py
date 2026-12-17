"""지도 대조 분류: 벽에 붙은 상자는 new, 위치가 조금 어긋난 벽은 new가 아닌지 본다(노드를 띄우지 않음)."""
from types import SimpleNamespace

import numpy as np
import pytest

la = pytest.importorskip('pode_avoidance.lidar_avoidance')

N = 30  # 묶음 점 수


def classify(residuals, near_map=True, baseline=0.0):
    """점 N개 묶음을 분류한다. residuals: 점마다 (지도 예상 거리 - 측정 거리)."""
    distances = np.full((1, 1), 0.01 if near_map else 0.5)  # 가장 가까운 지도 칸까지(m)
    reference = (
        lambda x, y: (0, 0),                 # 모든 점이 지도 안 같은 칸
        dict(enumerate(residuals)),
        baseline,
        set(),                               # 지도 밖으로 열린 빔 없음
        set(),                               # 모르는 빔 없음
        (0.0, 0.0, 0.0),
        (0.0, 0.0, 0.0),
    )
    fake = SimpleNamespace(map_reference=lambda scan: reference,
                           static_map=(None, distances, 'map', None))
    cluster = [{'index': i, 'raw_angle': 0.0, 'distance': 0.3} for i in range(N)]
    return la.SensorFusion.classify_cluster(fake, cluster, scan=None)


def test_box_against_wall_is_new():
    """모든 점이 지도 칸 1 cm 안인데 전부 5 cm 튀어나옴: 실물 12-17 벽에 붙인 상자."""
    result = classify([0.05] * N)
    assert result[1] == 1.0
    assert result[8] == 1.0
    assert result[0] == 'new'


def test_slightly_misaligned_wall_stays_uncertain():
    """지도 칸 가까이, 일부 점만 튀어나옴: 위치 추정이 어긋나 보이는 벽."""
    residuals = [0.05] * 6 + [0.0] * (N - 6)
    result = classify(residuals)
    assert result[8] == pytest.approx(0.2)
    assert result[0] == 'uncertain'


def test_wall_that_matches_is_fixed():
    assert classify([0.0] * N)[0] == 'fixed'


def test_just_below_fraction_stays_uncertain():
    count = int(np.ceil(la.MAP_PROTRUSION_FRACTION * N)) - 1
    residuals = [0.05] * count + [0.0] * (N - count)
    assert classify(residuals)[0] == 'uncertain'


def test_far_from_map_is_new_as_before():
    assert classify([0.05] * 6 + [0.0] * (N - 6), near_map=False)[0] == 'new'
