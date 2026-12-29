"""작업 모드 보내기: DB run_state를 central의 SetRunMode에 맞춤 (로드맵 #9, 도메인 66)."""
import threading
import time
import uuid

import pytest
from conftest import admin_action_count

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from fleet_core.common.comm_log import CommLog  # noqa: E402
from fleet_core.common.contract import to_ros_qos  # noqa: E402
from fleet_interfaces.msg import CentralState  # noqa: E402
from fleet_interfaces.srv import SetRunMode  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from service_bridge.core import run_mode as run_mode_mod  # noqa: E402
from service_bridge.core.central_watch import CentralWatch  # noqa: E402
from service_bridge.core.db import DbBundle, DbHolder  # noqa: E402
from service_bridge.core.estop import UNKNOWN, EStopView  # noqa: E402
from service_bridge.core.run_mode import read_run_mode, set_run_mode  # noqa: E402
from service_bridge.ros import run_mode_sender  # noqa: E402
from service_bridge.ros.run_mode_sender import RunModeSender  # noqa: E402
from service_bridge.tools.common import load_default_contract  # noqa: E402
from service_bridge.tools.seed import seed  # noqa: E402

DOMAIN = 66


class Env:
    def __init__(self, pool, answer=(True, ""), holder=None):
        self.estop = UNKNOWN
        self.contract = load_default_contract()
        self.requests: list[str] = []
        self.calls: list[tuple[str, bool]] = []
        self.answer = answer
        self.serve_enabled = True
        self.watch = CentralWatch()
        self.peer = rclpy.create_node("run_mode_test_peer")
        self.peer.create_service(SetRunMode, self.contract.name("set_run_mode"), self._on_set)
        self.pub = self.peer.create_publisher(
            CentralState, self.contract.name("central_state"),
            to_ros_qos(self.contract.qos("central_state")))
        self.node = rclpy.create_node("run_mode_test_bridge")
        self.comm_out: list[dict] = []
        self.sender = RunModeSender(
            self.node, holder or DbHolder.fixed(pool, pool, pool.conninfo, mode="TEST"), self.contract, self.watch, lambda w, a: self.calls.append((w, a)),
            comm=CommLog(self.node, mode=lambda: "TEST", sink=self.comm_out, thread=False),
            estop=lambda: self.estop)
        self.sender.start()
        self.ex = MultiThreadedExecutor(num_threads=3)
        self.ex.add_node(self.peer)
        self.ex.add_node(self.node)
        self.thread = threading.Thread(target=self.ex.spin, daemon=True)
        self.thread.start()

    def _on_set(self, request, response):
        self.requests.append(request.mode)
        response.accepted, response.reason = self.answer
        return response

    def publish(self, boot_id, seconds, state="SYNCING"):
        """central 상태를 0.2 s마다 내고 CentralWatch에도 넣는다(브리지 노드가 하는 일)."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.pub.publish(CentralState(boot_id=boot_id, state=state))
            self.watch.on_state(boot_id, state, time.monotonic())
            time.sleep(0.2)

    def wait(self, cond, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not cond():
            time.sleep(0.05)
        return cond()

    def close(self):
        self.ex.shutdown(timeout_sec=2.0)
        self.thread.join(timeout=3)
        self.peer.destroy_node()
        self.node.destroy_node()


@pytest.fixture
def make_env(pool):
    rclpy.init(domain_id=DOMAIN)
    made = []

    def make(**kw):
        env = Env(pool, **kw)
        made.append(env)
        return env

    try:
        yield make
    finally:
        for e in made:
            e.close()
        rclpy.shutdown()


def test_sends_once_per_new_boot_id(make_env, seeded):
    env = make_env()
    env.publish("b1", 3.0)
    assert env.requests == ["RUN"]
    env.publish("b1", 3.0)
    assert env.requests == ["RUN"]
    env.publish("b2", 3.0)
    assert env.requests == ["RUN", "RUN"]
    lines = [x for x in env.comm_out if x["kind"] != "header"]
    assert len(lines) == 2
    assert all(x["name"] == "set_run_mode" and x["ref"] == "" and x["result"] == "OK"
               for x in lines)


def test_db_change_and_wake_send_again(make_env, seeded, conn):
    env = make_env()
    env.publish("b1", 2.0)
    assert env.requests == ["RUN"]
    set_run_mode(conn, "PAUSE", seeded["account_id"], str(uuid.uuid4()))
    env.sender.wake()
    assert env.wait(lambda: env.requests == ["RUN", "PAUSE"], 1.5)


def test_lost_sends_nothing(make_env, seeded):
    env = make_env()
    time.sleep(3.0)
    assert env.requests == []


def test_db_change_while_lost_sends_nothing(make_env, seeded, conn):
    env = make_env()
    env.publish("b1", 1.5)
    assert env.requests == ["RUN"]
    time.sleep(3.5)  # central 상태가 끊겨 3초가 지나면 LOST
    set_run_mode(conn, "PAUSE", seeded["account_id"], str(uuid.uuid4()))
    env.sender.wake()
    assert not env.wait(lambda: len(env.requests) > 1, 2.0)
    assert env.requests == ["RUN"]


def test_callback_values(make_env, seeded):
    env = make_env()
    env.publish("b1", 3.0)
    assert env.calls == [("RUN", False), ("RUN", True)]


def test_rejected_answer_keeps_applied_false(make_env, seeded):
    env = make_env(answer=(False, "INVALID_REQUEST"))
    env.publish("b1", 3.0)
    assert env.requests == ["RUN"]
    assert env.calls == [("RUN", False)]
    # 거절 로그는 ROS 로거로 나가므로 상태와 보낸 횟수로 판단한다
    assert env.sender._sync.is_applied("b1", "RUN") is False


def test_db_read_failure_keeps_last_want(make_env, seeded, monkeypatch):
    env = make_env()
    env.publish("b1", 2.0)
    assert env.requests == ["RUN"]

    def boom(_conn):
        raise RuntimeError("DB 끊김")
    monkeypatch.setattr("service_bridge.ros.run_mode_sender.read_run_mode", boom)
    env.publish("b2", 3.0)
    assert env.requests == ["RUN", "RUN"]


def test_never_read_sends_nothing(make_env, seeded, monkeypatch):
    def boom(_conn):
        raise RuntimeError("DB 끊김")
    monkeypatch.setattr("service_bridge.ros.run_mode_sender.read_run_mode", boom)
    env = make_env()
    env.publish("b1", 3.0)
    assert env.requests == []


def _hold_acked(conn) -> bool:
    return conn.execute("SELECT hold_acked_at IS NOT NULL FROM stock_close").fetchone()[0]


def test_tick_records_hold_ack_when_running_and_applied(make_env, seeded, conn):
    from service_bridge.core.close import start_close
    start_close(conn, seeded["accounts"]["admin"], str(uuid.uuid4()), switching=False)
    env = make_env()
    env.publish("b1", 3.0, "SYNCING")   # PAUSE는 반영돼도 central이 RUNNING이 아니면 적지 않는다
    assert not _hold_acked(conn)
    env.publish("b1", 3.0, "RUNNING")
    assert _hold_acked(conn)


def test_tick_no_ack_when_lost(make_env, seeded, conn):
    from service_bridge.core.close import start_close
    start_close(conn, seeded["accounts"]["admin"], str(uuid.uuid4()), switching=False)
    make_env()
    time.sleep(3.0)
    assert not _hold_acked(conn)


@pytest.fixture
def seeded2(conn2):
    return seed(conn2)


def _count(conn, action):
    return admin_action_count(conn, action)


def test_tick_records_estop_to_current_db(make_env, seeded, seeded2, pool, pool2, conn, conn2):
    holder = DbHolder.fixed(pool, pool, pool.conninfo, mode="NORMAL")
    env = make_env(holder=holder)
    env.estop = EStopView(True, "ADMIN", (400, 0))
    env.sender.wake()
    assert env.wait(lambda: _count(conn, "ESTOP") == 1, 3)
    holder.swap("TEST", DbBundle(pool2.conninfo, pool2, pool2))     # 전환 ④와 같은 바꿈
    env.estop = EStopView(True, "ADMIN", (401, 0))
    env.sender.wake()
    assert env.wait(lambda: _count(conn2, "ESTOP") == 1, 3)
    assert _count(conn, "ESTOP") == 1                                 # 옛 DB에는 더 쓰지 않음


def test_tick_unknown_writes_nothing(make_env, seeded, conn):
    env = make_env()                                                  # estop 기본 UNKNOWN
    env.sender.wake()
    time.sleep(1.5)
    assert _count(conn, "ESTOP") == 0 and read_run_mode(conn) == "RUN"


def test_tick_estop_commit_separate_from_acks(make_env, seeded, conn, conn_factory, monkeypatch):
    """정지 기록은 ACK와 다른 트랜잭션이다. 바꿔 낀 record_acks는 호출 순간 다른 연결에서
    ESTOP 줄 수를 세어 둔다(이미 커밋됐으면 1). 같은 연결 블록에 넣은 구현이면 아직 커밋 전이라 0."""
    other = conn_factory()
    seen = []

    def fake_acks(*a, **k):
        seen.append((_count(other, "ESTOP"), read_run_mode(other)))
        raise RuntimeError("ACK 실패 흉내")
    monkeypatch.setattr(run_mode_sender, "record_acks", fake_acks)
    env = make_env()
    env.estop = EStopView(True, "ADMIN", (402, 0))
    env.sender.wake()
    assert env.wait(lambda: _count(conn, "ESTOP") == 1 and read_run_mode(conn) == "PAUSE", 3)
    # ACK 처리 시작 때 이미 다른 연결에 보임 = 따로 커밋. 첫 틱이 값을 넣기 전에 돌았어도 흔들리지 않음
    assert env.wait(lambda: (1, "PAUSE") in seen, 3)
