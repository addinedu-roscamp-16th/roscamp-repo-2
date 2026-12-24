"""추적 노드 시험(ROS 2). TF는 버퍼에 직접 넣고, 검출 콜백과 낼 값을 바로 부른다(망 쓰지 않음)."""

import json
import math
import os
import threading
import time

import pytest

os.environ.setdefault("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")
rclpy = pytest.importorskip("rclpy")
pytest.importorskip("vision_msgs")
tf2_ros = pytest.importorskip("tf2_ros")

from builtin_interfaces.msg import Time  # noqa: E402
from geometry_msgs.msg import TransformStamped  # noqa: E402
from pode_vision import track_node as N  # noqa: E402
from rclpy.context import Context  # noqa: E402
from rclpy.executors import SingleThreadedExecutor  # noqa: E402
from rclpy.node import Node  # noqa: E402
from std_msgs.msg import String  # noqa: E402
from vision_msgs.msg import Detection3D, Detection3DArray, ObjectHypothesisWithPose  # noqa: E402

DOMAIN = 43


def stamp(t):
    sec = math.floor(t)
    return Time(sec=int(sec), nanosec=int(round((t - sec) * 1e9)) % 1_000_000_000)


def transform(parent, child, t, x, y, yaw=0.0):
    m = TransformStamped()
    m.header.frame_id, m.child_frame_id = parent, child
    m.header.stamp = stamp(t)
    m.transform.translation.x, m.transform.translation.y = x, y
    m.transform.rotation.z, m.transform.rotation.w = math.sin(yaw / 2), math.cos(yaw / 2)
    return m


def detections(image_t, scan_t, items, kind_lost=None):
    """검출 노드와 같은 시각 규칙: 묶음은 영상 시각, 검출마다는 스캔 시각. scan_t가 None이면 검출 header를 비움."""
    msg = Detection3DArray()
    msg.header.stamp, msg.header.frame_id = stamp(image_t), "base_footprint"
    for kind, x, y in (items if kind_lost is None else [(kind_lost, 0.0, 0.0)]):
        d = Detection3D()
        if scan_t is not None:
            d.header.stamp, d.header.frame_id = stamp(scan_t), "base_footprint"
        h = ObjectHypothesisWithPose()
        h.hypothesis.class_id, h.hypothesis.score = kind, 0.9
        d.results.append(h)
        d.bbox.center.position.x, d.bbox.center.position.y = x, y
        msg.detections.append(d)
    return msg


@pytest.fixture
def node():
    ctx = Context()
    rclpy.init(context=ctx, domain_id=DOMAIN)
    buf = tf2_ros.Buffer()
    n = N.TrackNode(tf_buffer=buf, context=ctx, namespace="pode1")
    yield n
    n.destroy_node()
    ctx.try_shutdown()


def now_s(n):
    return N.seconds(n.get_clock().now().to_msg())


def test_position_uses_the_scan_time_not_the_image_time(node):
    t = now_s(node) - 1.0
    for k in range(11):   # 로봇이 odom x로 1 m/s: t에서 x = 0, t + 1에서 x = 1
        node.tf.set_transform(transform("odom", "base_footprint", t + 0.1 * k, 0.1 * k, 0.0), "test")
    # 영상 시각은 t + 1(로봇 x = 1), 자리를 잰 스캔 시각은 t + 0.8(로봇 x = 0.8)
    node.on_detections(detections(t + 1.0, t + 0.8, [("person", 1.0, 0.2)]))
    out = node.snapshot()
    (e,) = out["tracks"]
    assert (e["x"], e["y"]) == pytest.approx((1.8, 0.2), abs=1e-3)
    assert out["stamp"] == pytest.approx(t + 0.8)
    assert out["frame"] == "odom" and out["valid"] is False   # map←odom가 없음
    # 검출 header가 빈 예전 메시지는 묶음 시각(t + 1)을 쓴다
    node.on_detections(detections(t + 1.0, None, [("object", 1.0, 0.0)]))
    obj = [e for e in node.snapshot()["tracks"] if e["kind"] == "object"]
    assert (obj[0]["x"], obj[0]["y"]) == pytest.approx((2.0, 0.0), abs=1e-3)


def test_robot_moving_past_a_standing_person_gives_no_speed(node):
    t0 = now_s(node) - 2.0
    person = (2.0, 0.3)
    for k in range(21):
        t, rx, ryaw = t0 + 0.1 * k, 0.2 * 0.1 * k, 0.1 * 0.1 * k   # 0.2 m/s로 가며 천천히 돈다
        node.tf.set_transform(transform("odom", "base_footprint", t, rx, 0.0, ryaw), "test")
        dx, dy = person[0] - rx, person[1]
        bx = math.cos(ryaw) * dx + math.sin(ryaw) * dy
        by = -math.sin(ryaw) * dx + math.cos(ryaw) * dy
        node.on_detections(detections(t + 0.03, t, [("person", bx, by)]))
    node.tf.set_transform(transform("map", "odom", t0, 1.0, 2.0, math.pi / 2), "test_static")
    out = node.snapshot()
    (e,) = out["tracks"]
    assert out["frame"] == "map" and out["valid"] is True and e["valid"] is True
    assert e["speed"] < 0.02
    # map 틀: (1, 2)에서 90° 돈 odom → person (2, 0.3)은 map (0.7, 4.0)
    assert (e["x"], e["y"]) == pytest.approx((0.7, 4.0), abs=0.01)
    assert (e["x2"], e["y2"]) == pytest.approx((0.7, 4.0), abs=0.05)


def test_passing_person_while_robot_stands_rotated(node):
    t0 = now_s(node) - 2.0
    node.tf.set_transform(transform("odom", "base_footprint", t0 - 1.0, 0.0, 0.0, math.pi / 2), "t")
    node.tf.set_transform(transform("odom", "base_footprint", t0 + 3.0, 0.0, 0.0, math.pi / 2), "t")
    node.tf.set_transform(transform("map", "odom", t0, 0.0, 0.0), "t")
    for k in range(21):   # odom에서 +x로 0.5 m/s. 로봇이 +y를 보므로 로봇 기준으로는 오른쪽(-y)으로 간다
        ox, oy = -0.5 + 0.05 * k, 1.0
        node.on_detections(detections(t0 + 0.1 * k, t0 + 0.1 * k, [("person", oy, -ox)]))
    (e,) = node.snapshot()["tracks"]
    assert (e["vx"], e["vy"]) == pytest.approx((0.5, 0.0), abs=0.05)
    assert e["x2"] == pytest.approx(e["x"] + e["vx"] * (2.0 + e["age_s"]), abs=0.01)


def test_lost_input_and_no_tf(node):
    t = now_s(node)
    node.on_detections(detections(t, t, [], kind_lost="camera_lost"))
    out = node.snapshot()
    assert out == {"stamp": None, "frame": "odom", "valid": False, "tracks": []}
    node.tf_timeout_s = 0.0
    node.on_detections(detections(t, t, [("person", 1.0, 0.0)]))   # odom TF 없음: 버리고 센다
    time.sleep(0.01)
    assert node.snapshot()["tracks"] == [] and node.counts["no_tf"] == 1


def test_waits_for_late_tf(node):
    t = now_s(node) - 0.2
    node.tf.set_transform(transform("odom", "base_footprint", t - 0.5, 0.0, 0.0), "t")
    node.on_detections(detections(t, t, [("person", 1.0, 0.0)]))   # 그 시각 TF가 아직 없다
    assert node.snapshot()["tracks"] == [] and node.pending
    node.tf.set_transform(transform("odom", "base_footprint", t + 0.1, 0.5, 0.0), "t")
    (e,) = node.snapshot()["tracks"]
    assert e["x"] == pytest.approx(1.0 + 0.5 * 0.5 / 0.6, abs=1e-3)


def test_publishes_json_on_vision_tracks():
    ctx = Context()
    rclpy.init(context=ctx, domain_id=DOMAIN)
    n = N.TrackNode(tf_buffer=tf2_ros.Buffer(), context=ctx, namespace="pode1")
    peer = Node("peer", context=ctx)
    got = []
    peer.create_subscription(String, "/pode1/vision/tracks", got.append, N.OUT_QOS)
    ex = SingleThreadedExecutor(context=ctx)
    ex.add_node(n)
    ex.add_node(peer)
    th = threading.Thread(target=ex.spin, daemon=True)
    th.start()
    try:
        end = time.monotonic() + 5.0
        while len(got) < 5 and time.monotonic() < end:
            time.sleep(0.05)
        assert len(got) >= 5
        assert json.loads(got[-1].data) == {"stamp": None, "frame": "odom", "valid": False,
                                            "tracks": []}
        names = {name for name, _ in n.get_topic_names_and_types()}
        assert "/pode1/vision/detections" in names and not any("cmd_vel" in x for x in names)
    finally:
        ex.shutdown(timeout_sec=2.0)
        th.join(timeout=2.0)
        n.destroy_node()
        peer.destroy_node()
        ctx.try_shutdown()


@pytest.mark.parametrize("offset", [-100.0, -3.0, 100.0])
def test_a_scan_time_outside_the_delay_window_is_not_valid(node, offset):
    """IR-42: 시계는 관제 PC 기준으로 맞춘다(chrony). 늦음이 -0.05 ~ 2 s 밖이면 늦게 온 프레임이거나
    시계가 어긋난 것이라 어느 쪽이든 새 값으로 내지 않는다(전에는 늦음을 0으로 두어 3 s 늦은 프레임이 새것처럼 보였다)."""
    t0 = now_s(node) + offset
    node.tf.set_transform(transform("odom", "base_footprint", t0 - 1.0, 0.0, 0.0), "t")
    node.tf.set_transform(transform("odom", "base_footprint", t0 + 3.0, 0.0, 0.0), "t")
    node.tf.set_transform(transform("map", "odom", t0, 0.0, 0.0), "t")
    for k in range(8):
        node.on_detections(detections(t0 + 0.1 * k, t0 + 0.1 * k, [("person", 1.0, 0.0)]))
    out = node.snapshot()
    assert not out["valid"] and not any(e["valid"] for e in out["tracks"])
    assert out["stamp"] is None and out["tracks"] == []   # 창 밖 프레임은 추적에 넣지 않는다
    assert node.counts["clock_off"] == 8


def test_an_in_window_frame_after_a_late_one_is_valid_again(node):
    t0 = now_s(node) - 3.0   # 3 s 늦게 온 프레임 여덟
    node.tf.set_transform(transform("odom", "base_footprint", t0 - 1.0, 0.0, 0.0), "t")
    node.tf.set_transform(transform("odom", "base_footprint", t0 + 4.0, 0.0, 0.0), "t")
    node.tf.set_transform(transform("map", "odom", t0, 0.0, 0.0), "t")
    for k in range(8):
        node.on_detections(detections(t0 + 0.1 * k, t0 + 0.1 * k, [("person", 1.0, 0.0)]))
    assert not node.snapshot()["valid"]
    t1 = now_s(node) - 0.1   # 그 뒤 제때 온 프레임 여덟
    for k in range(8):
        node.on_detections(detections(t1 + 0.01 * k, t1 + 0.01 * k, [("person", 1.0, 0.0)]))
    out = node.snapshot()
    assert out["valid"] and node.counts["clock_off"] == 8


def test_a_frame_from_the_future_does_not_drop_the_good_ones_after_it(node):
    """시계가 한 번 튄 프레임(+100 s)이 가장 새 시각이 되면 그 뒤 정상 프레임이 모두 묵은 것으로 버려졌다."""
    t0 = now_s(node) - 0.5
    for t in (t0 - 1.0, t0 + 200.0):
        node.tf.set_transform(transform("odom", "base_footprint", t, 0.0, 0.0), "t")
    node.tf.set_transform(transform("map", "odom", t0, 0.0, 0.0), "t")
    for k in range(4):
        node.on_detections(detections(t0 + 0.05 * k, t0 + 0.05 * k, [("person", 1.0, 0.0)]))
    node.on_detections(detections(t0 + 100.0, t0 + 100.0, [("person", 1.0, 0.0)]))
    assert not node.snapshot()["valid"]
    for k in range(4, 9):
        node.on_detections(detections(t0 + 0.05 * k, t0 + 0.05 * k, [("person", 1.0, 0.0)]))
    out = node.snapshot()
    (e,) = out["tracks"]
    assert out["valid"] and e["samples"] == 9
    assert node.counts["old"] == 0 and node.counts["clock_off"] == 1


def test_a_waiting_frame_does_not_make_a_later_bad_one_valid_again(node):
    """제때 온 프레임이 TF를 기다리는 사이 창 밖 프레임이 왔다. 기다리던 것을 넣어도 마지막에 온 것은 나쁜 프레임이다."""
    t0 = now_s(node) - 0.2
    node.tf.set_transform(transform("map", "odom", t0, 0.0, 0.0), "t")
    for k in range(8):
        node.on_detections(detections(t0 + 0.01 * k, t0 + 0.01 * k, [("person", 1.0, 0.0)]))
    node.on_detections(detections(t0 + 100.0, t0 + 100.0, [("person", 1.0, 0.0)]))
    for t in (t0 - 1.0, t0 + 1.0):   # 이제 TF가 온다
        node.tf.set_transform(transform("odom", "base_footprint", t, 0.0, 0.0), "t")
    assert not node.snapshot()["valid"] and node.counts["frames"] == 8
    node.on_detections(detections(t0 + 0.1, t0 + 0.1, [("person", 1.0, 0.0)]))
    assert node.snapshot()["valid"]


def test_empty_message_with_a_later_image_time_does_not_drop_the_next_scan(node):
    t = now_s(node) - 0.5
    node.tf.set_transform(transform("odom", "base_footprint", t - 1.0, 0.0, 0.0), "t")
    node.tf.set_transform(transform("odom", "base_footprint", t + 1.0, 0.0, 0.0), "t")
    node.on_detections(detections(t + 0.2, t + 0.0, [("person", 1.0, 0.0)]))
    node.on_detections(detections(t + 0.3, None, []))              # 빈 묶음: 영상 시각만 있음
    node.on_detections(detections(t + 0.35, t + 0.1, [("person", 1.0, 0.0)]))
    (e,) = node.snapshot()["tracks"]
    assert e["samples"] == 2 and node.counts["old"] == 0


@pytest.mark.parametrize("delay", [0.3, 0.7])
def test_delivery_delay_counts_in_the_age(node, delay):
    t0 = now_s(node) - delay - 0.7   # 마지막 스캔이 받는 때보다 delay초 앞
    node.tf.set_transform(transform("odom", "base_footprint", t0 - 1.0, 0.0, 0.0), "t")
    node.tf.set_transform(transform("odom", "base_footprint", t0 + 3.0, 0.0, 0.0), "t")
    node.tf.set_transform(transform("map", "odom", t0, 0.0, 0.0), "t")
    for k in range(8):
        node.on_detections(detections(t0 + 0.1 * k, t0 + 0.1 * k, [("person", 1.0, 0.0)]))
    tracks = node.snapshot()["tracks"]
    assert node.counts["clock_off"] == 0
    if delay < 0.5:
        (e,) = tracks
        assert e["valid"] and e["age_s"] == pytest.approx(delay, abs=0.1)
    else:
        assert tracks == []   # 0.5 s(reset_gap_s)보다 늦게 온 측정만 있으면 추적이 없다


def test_slow_simulation_does_not_expire_tracks_by_wall_time(node, monkeypatch):
    sim = [now_s(node)]
    monkeypatch.setattr(node, "clock", lambda: sim[0])   # 시뮬 시계: 실제 시간이 흘러도 그대로
    t0 = sim[0] - 0.7
    node.tf.set_transform(transform("odom", "base_footprint", t0 - 1.0, 0.0, 0.0), "t")
    node.tf.set_transform(transform("odom", "base_footprint", t0 + 3.0, 0.0, 0.0), "t")
    node.tf.set_transform(transform("map", "odom", t0, 0.0, 0.0), "t")
    for k in range(8):
        node.on_detections(detections(t0 + 0.1 * k, t0 + 0.1 * k, [("person", 1.0, 0.0)]))
    time.sleep(0.6)                                       # 실제로는 reset_gap_s보다 오래 지남
    out = node.snapshot()
    (e,) = out["tracks"]
    assert out["valid"] and e["valid"] and e["age_s"] == pytest.approx(0.0, abs=1e-6)
    sim[0] += 0.6                                         # 시뮬 시각이 0.6 s 흐르면 버림
    assert node.snapshot()["tracks"] == []
