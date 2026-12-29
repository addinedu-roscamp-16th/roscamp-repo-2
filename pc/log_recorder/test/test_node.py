"""기록 노드: 구독 → 거르기 → 대기열. DB 없이 대기열만 본다 (rclpy는 이 컴퓨터 안에서만)."""
import os
import threading
import time

import pytest

os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

import yaml  # noqa: E402
from ament_index_python.packages import get_package_share_directory  # noqa: E402
from fleet_core.common.contract import load_contract, to_ros_qos  # noqa: E402
from fleet_interfaces.msg import FleetEvent, SystemMode  # noqa: E402
from log_recorder.buffer import RowBuffer  # noqa: E402
from log_recorder.config import HARD_LIMIT, TopicSpec  # noqa: E402
from log_recorder.main import main  # noqa: E402
from log_recorder.node import LogRecorderNode  # noqa: E402
from rcl_interfaces.msg import Log  # noqa: E402
from rclpy.executors import SingleThreadedExecutor  # noqa: E402
from rclpy.qos import QoSProfile  # noqa: E402

DOMAIN = 87
CONTRACT = load_contract(get_package_share_directory("fleet_interfaces") + "/contract.yaml")


def _spec(key, state=False):
    return TopicSpec(CONTRACT.name(key), CONTRACT.type(key), CONTRACT.qos(key), key, state, None)


MODE = _spec("system_mode")
EVENTS = _spec("events")


@pytest.fixture
def ros():
    rclpy.init(domain_id=DOMAIN)
    try:
        yield
    finally:
        rclpy.shutdown()


@pytest.fixture
def run(ros):
    """(specs) -> (node, buffer, pub_node). 실행기는 뒤 스레드에서 돈다."""
    made = []

    def start(specs, mode_topic=MODE):
        buf = RowBuffer()
        node = LogRecorderNode(specs, buf, mode_topic)
        pub = rclpy.create_node("test_pub")
        ex = SingleThreadedExecutor()
        ex.add_node(node)
        t = threading.Thread(target=ex.spin, daemon=True)
        t.start()
        made.append((ex, t, node, pub))
        return node, buf, pub

    yield start
    for ex, t, node, pub in made:
        ex.shutdown(timeout_sec=2.0)
        t.join(timeout=3)
        node.destroy_node()
        pub.destroy_node()


def _publisher(pub, spec, msg_cls):
    p = pub.create_publisher(msg_cls, spec.name, to_ros_qos(spec.qos))
    deadline = time.monotonic() + 5
    while p.get_subscription_count() < 1 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert p.get_subscription_count() >= 1
    return p


def _collect(buf, n, timeout=3.0):
    rows, deadline = [], time.monotonic() + timeout
    while len(rows) < n and time.monotonic() < deadline:
        rows += buf.take(100)
        time.sleep(0.02)
    return rows


def _event(code="X"):
    m = FleetEvent()
    m.level, m.source, m.code = "WARN", "test", code
    m.stamp = rclpy.clock.Clock().now().to_msg()
    return m


def test_records_event_topic(run):
    node, buf, pub = run([EVENTS])
    p = _publisher(pub, EVENTS, FleetEvent)
    for i in range(3):
        p.publish(_event(f"E{i}"))
    rows = _collect(buf, 3)
    assert len(rows) == 3
    assert {r.topic for r in rows} == {EVENTS.name}
    assert all(r.key == "events" and r.ts_source == "stamp" for r in rows)
    assert sorted(r.data["code"] for r in rows) == ["E0", "E1", "E2"]


def test_state_topic_filtered(run):
    spec = _spec("events", state=True)  # 어떤 토픽이든 state 거르기만 확인
    node, buf, pub = run([spec])
    p = _publisher(pub, spec, FleetEvent)
    for _ in range(10):
        p.publish(_event("SAME"))
        time.sleep(0.1)
    time.sleep(0.3)
    rows = _collect(buf, 1, timeout=1.0)
    assert 1 <= len(rows) <= 2


def test_state_quick_changes_all_kept(run):
    """상태 토픽 값이 0.1초 간격으로 A → B → C로 바뀌면 쓰기 전에도 셋 다 남는다."""
    spec = _spec("events", state=True)
    node, buf, pub = run([spec])
    p = _publisher(pub, spec, FleetEvent)
    for code in ("A", "B", "C"):
        p.publish(_event(code))
        time.sleep(0.1)
    time.sleep(0.3)  # 쓰기 스레드 없이 대기열에 모두 쌓인 뒤 꺼낸다
    rows = _collect(buf, 3)
    assert [r.data["code"] for r in rows] == ["A", "B", "C"]


def test_system_mode_applied(run):
    node, buf, pub = run([MODE, EVENTS])
    pe = _publisher(pub, EVENTS, FleetEvent)
    pm = _publisher(pub, MODE, SystemMode)
    pe.publish(_event("BEFORE"))
    rows = _collect(buf, 1)
    assert [r.system_mode for r in rows] == ["UNKNOWN"]
    assert node.system_mode == "UNKNOWN"

    m = SystemMode()
    m.mode = "TEST"
    pm.publish(m)
    deadline = time.monotonic() + 3
    while node.system_mode != "TEST" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert node.system_mode == "TEST"
    pe.publish(_event("AFTER"))
    rows = _collect(buf, 2)
    by_topic = {r.topic: r for r in rows}
    assert by_topic[EVENTS.name].system_mode == "TEST"
    assert by_topic[MODE.name].data["mode"] == "TEST"  # 설정에 있으므로 모드 행도 기록


def test_mode_followed_without_recording(run):
    node, buf, pub = run([EVENTS])  # 설정에 system_mode 없음
    pm = _publisher(pub, MODE, SystemMode)
    m = SystemMode()
    m.mode = "TEST"
    pm.publish(m)
    deadline = time.monotonic() + 3
    while node.system_mode != "TEST" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert node.system_mode == "TEST"
    pe = _publisher(pub, EVENTS, FleetEvent)
    pe.publish(_event())
    rows = _collect(buf, 2, timeout=1.0)
    assert [r.topic for r in rows] == [EVENTS.name]
    assert rows[0].system_mode == "TEST"


def test_unknown_mode_value(run):
    node, buf, pub = run([EVENTS])
    pm = _publisher(pub, MODE, SystemMode)
    m = SystemMode()
    m.mode = "WEIRD"
    pm.publish(m)
    time.sleep(0.5)
    assert node.system_mode == "UNKNOWN"


def test_rosout_warn_only(run):
    spec = TopicSpec("/rosout", "rcl_interfaces/msg/Log", CONTRACT.profiles["EVENT"],
                     None, False, 30)
    node, buf, pub = run([spec])
    p = pub.create_publisher(Log, "/rosout", QoSProfile(depth=10))
    deadline = time.monotonic() + 5
    while p.get_subscription_count() < 1 and time.monotonic() < deadline:
        time.sleep(0.05)
    for level in (20, 30):
        m = Log()
        m.level, m.name, m.msg = level, "t", f"lvl{level}"
        m.stamp = rclpy.clock.Clock().now().to_msg()
        p.publish(m)
    rows = _collect(buf, 2, timeout=1.5)
    assert [r.data["level"] for r in rows] == [30]
    assert rows[0].key is None
    # 내용 거르기 구독이 켜졌는지는 미들웨어에 달림(켜지지 않아도 콜백에서 거름)
    print(f"/rosout is_cft_enabled={node._subs[0].is_cft_enabled}")


def _write_cfg(path, n):
    topics = [{"name": f"/t{i}", "type": "std_msgs/msg/String", "qos": "EVENT"} for i in range(n)]
    path.write_text(yaml.safe_dump({"topics": topics}), encoding="utf-8")
    return path


def test_main_rejects_51_topics(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("IPONIC_LOGDB_DSN", "service=ifp_log")
    cfg = _write_cfg(tmp_path / "c.yaml", HARD_LIMIT + 1)
    assert main(["--config", str(cfg)]) == 2
    assert "51" in capsys.readouterr().err


def test_main_config_checked_before_dsn(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("IPONIC_LOGDB_DSN", raising=False)
    cfg = _write_cfg(tmp_path / "c.yaml", HARD_LIMIT + 1)
    assert main(["--config", str(cfg)]) == 2
    assert "51" in capsys.readouterr().err


def test_main_requires_dsn(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("IPONIC_LOGDB_DSN", raising=False)
    cfg = _write_cfg(tmp_path / "c.yaml", 2)
    assert main(["--config", str(cfg)]) == 2
    assert "IPONIC_LOGDB_DSN=service=ifp_log" in capsys.readouterr().err


def test_main_rejects_bad_dsn(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("IPONIC_LOGDB_DSN", "this is not a dsn")
    cfg = _write_cfg(tmp_path / "c.yaml", 2)
    assert main(["--config", str(cfg)]) == 2
    assert "DSN" in capsys.readouterr().err
