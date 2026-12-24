"""scripts/track_check.py의 셈(ROS 없이)과, 떠 있는 추적 노드에서 실제로 받는지."""
import importlib.util
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "track_check.py"
spec = importlib.util.spec_from_file_location("track_check", SCRIPT)
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)


def snap(x, speed, samples, kind="person", valid=True, frame="map", k=3, age=0.1):
    return {"stamp": 1.0, "frame": frame, "valid": valid, "tracks": [
        {"id": k, "kind": kind, "x": x, "y": 0.5, "vx": speed, "vy": 0.0, "speed": speed, "x2": x, "y2": 0.5, "valid": valid, "age_s": age, "samples": samples}]}


def test_a_walking_person_is_summed_up_by_track():
    lines = C.summary([["person", "unknown"], ["person", "person"], ["camera_lost"]],
                      [snap(0.0, 9.0, 4), snap(0.1, 0.3, 5), snap(0.3, 0.4, 6), snap(0.5, 0.5, 7, valid=False), snap(0.9, 8.0, 7, age=0.6)], 1.0)
    assert "검출 묶음 3번(3.0 Hz). 그 종류가 든 묶음: person 2," in lines[0] and "unknown 1, camera_lost 1, scan_lost 0" in lines[0]
    assert "추적 5번(5.0 Hz)" in lines[1] and "유효 4번" in lines[1]
    # 측정이 모자란 첫 값 9.0과 0.5 s 넘게 묵은 끝 값 8.0은 세지 않는다. valid가 거짓이어도(위치 추정 없음) 센다
    assert lines[2:] == ["사람 #3(map): 측정 7번, 속도 가운데값 0.40 · 최대 0.50 m/s, 처음 (0.10, 0.50) -> 끝 (0.50, 0.50), 옮긴 거리 0.40 m, 유효 2/3"]


def test_nobody_and_nothing_received():
    assert C.summary([], [], 5.0)[-1].startswith("사람 추적 없음")
    assert C.summary([["object"]], [snap(0.0, 0.0, 9, kind="object")], 5.0)[-1].startswith("사람 추적 없음")
    assert C.live([], snap(0.0, 0.0, 9, kind="object")) == "보이는 것: 없음 | 사람 속도: 없음"
    assert C.live(None, None) == "보이는 것: 검출이 안 온다 | 사람 속도: 추적이 안 온다"
    assert "#3 0.40 m/s" in C.live(["person"], snap(0.0, 0.4, 9, valid=False))
    assert C.live([], snap(0.0, 0.4, 9, age=0.6)).endswith("사람 속도: 없음")


def test_receives_from_the_running_nodes(tmp_path):
    rclpy = pytest.importorskip("rclpy")
    pytest.importorskip("vision_msgs.msg")
    from rclpy.executors import SingleThreadedExecutor
    from std_msgs.msg import String
    from vision_msgs.msg import Detection3D, Detection3DArray, ObjectHypothesisWithPose

    ctx = rclpy.Context()
    rclpy.init(context=ctx)
    node = rclpy.create_node("fake_vision", namespace="pode1", context=ctx)
    det, trk = node.create_publisher(Detection3DArray, "vision/detections", 5), node.create_publisher(String, "vision/tracks", 5)
    seen = Detection3D(results=[ObjectHypothesisWithPose()])
    seen.results[0].hypothesis.class_id = "person"

    until = []

    def tick():   # 받는 쪽이 붙고 2 s 뒤에 끊긴다
        if trk.get_subscription_count() and not until:
            until.append(time.monotonic() + 2.0)
        if until and time.monotonic() > until[0]:
            return
        det.publish(Detection3DArray(detections=[seen]))
        trk.publish(String(data=json.dumps(snap(0.2, 0.4, 9))))
    node.create_timer(0.1, tick)
    ex = SingleThreadedExecutor(context=ctx)
    ex.add_node(node)
    threading.Thread(target=ex.spin, daemon=True).start()
    try:
        run = subprocess.run([sys.executable, str(SCRIPT), "pode1", "5", str(tmp_path / "t.jsonl")], capture_output=True, text=True, timeout=60)
    finally:
        ex.shutdown()
        rclpy.shutdown(context=ctx)
    assert run.returncode == 0, run.stderr
    assert "camera_lost 0" in run.stdout and "사람 #3(map): 측정 9번, 속도 가운데값 0.40" in run.stdout
    shown = [x for x in run.stdout.splitlines() if x.startswith("[")]
    assert "#3 0.40 m/s" in shown[0]
    assert "검출이 안 온다" in shown[-1] and "추적이 안 온다" in shown[-1]   # 끊긴 뒤 옛 속도를 지금 값처럼 찍지 않는다
    rows = [json.loads(x) for x in (tmp_path / "t.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[0]["detections"][0] == ["person"] and rows[1]["tracks"][0]["id"] == 3
