"""라이다 덩어리와 YOLO 상자 짝짓기(ROS 없이 돈다)."""

import math

import pytest
from pode_vision import matching as M

N = 720
INC = 2 * math.pi / N
P = M.MatchParams()


def scan_with(*things, stamp=10.0):
    """things: (로봇 기준 각도 °, 거리 m, 폭 °). 나머지 점은 inf. 라이다 0°는 로봇 뒤쪽이다."""
    ranges = [math.inf] * N
    for deg, r, width in things:
        for k in range(round(width / 0.5)):
            ranges[round((deg - width / 2 + k * 0.5) / 0.5) % N] = r
    return M.Scan(ranges, -math.pi, INC, 0.05, 40.0, stamp)


def seen_at(deg, name="person", score=0.9, half=40, stamp=10.0):
    u = 320 * (1 - math.tan(math.radians(deg)) / math.tan(math.radians(31)))
    return M.Boxes(stamp, 640, (M.PixelBox(u - half, 100, u + half, 300, score, name),))


def detect(scan, seen=None, scan_age=0.0, image_age=0.0, p=P):
    return M.detect(100.0, scan, 100.0 - scan_age, 100.0 - image_age, seen, p)


def test_thing_ahead_left_has_positive_y():
    d, = detect(scan_with((10, 0.5, 4)))
    assert d.class_id == "unknown" and d.score == 0.0
    assert math.hypot(d.x, d.y) == pytest.approx(0.5) and d.x > 0.45 and d.y > 0.05


@pytest.mark.parametrize("name, kind", [("person", "person"), ("amr_pode", "robot"),
                                        ("cart", "object"), ("box", "object"), (" Person ", "person")])
def test_box_over_the_cluster_gives_its_kind(name, kind):
    d, = detect(scan_with((10, 0.5, 4)), seen_at(10, name))
    assert (d.class_id, d.score) == (kind, 0.9)


def test_box_on_the_other_side_is_not_matched():
    assert detect(scan_with((10, 0.5, 4)), seen_at(-10))[0].class_id == "unknown"


def test_best_score_wins():
    a, b = seen_at(0, "cart", 0.6), seen_at(0, "person", 0.8)
    both = M.Boxes(10.0, 640, a.boxes + b.boxes)
    assert detect(scan_with((0, 0.5, 4)), both)[0].class_id == "person"


def test_out_of_range_out_of_view_and_single_points_are_dropped():
    assert detect(scan_with((0, 1.2, 4))) == []
    assert detect(scan_with((40, 0.5, 4))) == []
    assert detect(scan_with((0, 0.5, 0.5))) == []
    assert detect(scan_with()) == []


def test_clusters_split_by_distance_and_by_gap():
    assert len(detect(scan_with((2, 0.5, 4), (-2, 0.7, 4)))) == 2
    assert len(detect(scan_with((2, 0.5, 4), (-2, 0.6, 4)))) == 1
    assert len(detect(scan_with((5, 0.5, 4), (-5, 0.5, 4)))) == 2


def test_old_boxes_are_not_used():
    scan = scan_with((0, 0.5, 4), stamp=11.1)
    assert detect(scan, seen_at(0, stamp=10.0))[0].class_id == "unknown"
    assert detect(scan, seen_at(0, stamp=10.2))[0].class_id == "person"


def test_lost_inputs():
    scan = scan_with((0, 0.5, 4))
    assert detect(scan, image_age=0.6) == [M.Detection("camera_lost", 0.0)]
    assert detect(scan, scan_age=1.1, image_age=0.6) == [M.Detection("scan_lost", 0.0)]
    assert M.detect(1.0, None, None, None, None, P) == [M.Detection("scan_lost", 0.0)]
    assert M.detect(1.0, scan, 1.0, None, None, P) == [M.Detection("camera_lost", 0.0)]
    assert detect(scan, image_age=0.4, scan_age=0.9)[0].class_id == "unknown"
