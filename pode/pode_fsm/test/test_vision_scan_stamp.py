"""검출 노드가 검출마다 스캔 시각을 넣어도(묶음 시각은 영상 시각 그대로) 비전 읽기 · 끊김 판단이 같은지."""
import pytest

pytest.importorskip("vision_msgs.msg")

from builtin_interfaces.msg import Time  # noqa: E402
from pode_fsm.vision_msg import read  # noqa: E402
from std_msgs.msg import Header  # noqa: E402
from vision_msgs.msg import Detection3D, Detection3DArray, ObjectHypothesisWithPose  # noqa: E402

IMAGE, SCAN = Time(sec=100, nanosec=500_000_000), Time(sec=100, nanosec=200_000_000)
CASES = [
    [("person", 0.9, 0.6, 0.1), ("unknown", 0.0, 0.8, -0.3)],
    [("person", 0.3, 0.6, 0.1)],               # 점수 낮음 → 모름
    [],
    [("camera_lost", 0.0, 0.0, 0.0)],
    [("scan_lost", 0.0, 0.0, 0.0)],
]


def message(items, own_stamp):
    msg = Detection3DArray(header=Header(stamp=IMAGE, frame_id="base_footprint"))
    for kind, score, x, y in items:
        d = Detection3D(header=Header(stamp=own_stamp, frame_id="base_footprint"))
        h = ObjectHypothesisWithPose()
        h.hypothesis.class_id, h.hypothesis.score = kind, score
        d.results.append(h)
        d.bbox.center.position.x, d.bbox.center.position.y = x, y
        msg.detections.append(d)
    return msg


@pytest.mark.parametrize("items", CASES)
def test_scan_stamp_in_each_detection_changes_nothing(items):
    before, after = message(items, IMAGE), message(items, SCAN)
    assert after.header == before.header            # _on_vision이 보는 묶음 틀 · 시각은 그대로
    assert read(after, 0.5) == read(before, 0.5)


def test_lost_still_reads_as_none():
    assert read(message(CASES[3], SCAN), 0.5) is None
    assert read(message(CASES[4], SCAN), 0.5) is None
