"""출고 팔 락: 일반 운영은 /arm_ship/state, RL 운영(FleetParams.stand_enabled)은 /arm_ship/stand_state (A-12).

실제 노드와 실제 토픽 · 서비스로 본다. 출고 팔 쪽은 한 노드가 대신한다.
- /arm_ship/state: 가짜 출고 팔(lock 늘 true, 바구니 교환에 씀)
- /arm_ship/stand_state: 세우기 노드(lock은 set_lock을 받은 대로)
- /arm_ship/set_lock: 세우기 노드(RL 운영) 또는 Phony(일반 운영)
"""
import os
import tempfile
import threading
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from fleet_core.common.contract import to_ros_qos  # noqa: E402
from fleet_core.common.params import DEFAULT_PARAMS  # noqa: E402
from fleet_interfaces.msg import ArmState  # noqa: E402
from fleet_interfaces.srv import SetLock  # noqa: E402
from fleet_manager.fleet_manager_node import STAND_STALE_S, FleetManagerNode  # noqa: E402
from fleet_manager.open_trips import Recovered  # noqa: E402
from rclpy.callback_groups import ReentrantCallbackGroup  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.node import Node  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("ROS_DOMAIN_ID", "") in ("", "6")
    or os.environ.get("ROS_AUTOMATIC_DISCOVERY_RANGE") != "LOCALHOST",
    reason="set ROS_DOMAIN_ID (not 6) and ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST first")

FAST = ["-p", "robot_call_try_s:=0.3", "-p", "robot_call_gap_s:=0.1", "-p",
        "robot_call_tries:=3", "-p", "robot_call_confirm_s:=3.0"]
ARM = "arm_ship"


class ShipArm(Node):
    """출고 팔 대역. answer: accept · reject · silent(답하지 않음).
    state_lock: /arm_ship/state의 lock(가짜 출고 팔은 늘 true). stand: stand_state를 내는지."""

    def __init__(self, contract):
        super().__init__("ship_arm")
        group = ReentrantCallbackGroup()
        self.contract, self.group = contract, group
        self.answer = "accept"
        self.asked = []
        self.state_lock = True
        self.state_boot = "fake1"
        self.state = True  # /arm_ship/state를 내는지
        self.stand = True
        self.stand_lock = True  # 세우기 노드는 켜질 때 잠김
        self.stand_state = ArmState.STATE_IDLE
        self.stand_boot = "stand1"
        self.follow = True  # set_lock을 받으면 stand_lock을 그 값으로
        name, qos = contract.name, lambda key: to_ros_qos(contract.qos(key))
        self._state_pub = self.create_publisher(ArmState, name("arm_state", arm=ARM),
                                                qos("arm_state"))
        self._stand_pub = self.create_publisher(ArmState, name("stand_state", arm=ARM),
                                                qos("stand_state"))
        self.create_timer(0.05, self._publish, callback_group=group)
        self.create_service(SetLock, name("robot_set_lock", robot=ARM), self._serve,
                            callback_group=group)

    def _publish(self):
        if self.state:
            self._state_pub.publish(ArmState(arm_id=ARM, boot_id=self.state_boot,
                                             state=ArmState.STATE_IDLE, lock=self.state_lock))
        if self.stand:
            self._stand_pub.publish(ArmState(arm_id=ARM, boot_id=self.stand_boot,
                                             state=self.stand_state, lock=self.stand_lock))

    def _serve(self, request, response):
        self.asked.append((request.request_id, request.locked))
        if self.answer == "silent":
            time.sleep(5.0)  # 답이 늦어 관제가 결과 모름으로 둔다
        accept = self.answer != "reject"
        if accept and self.follow:
            self.stand_lock = request.locked
        response.accepted, response.request_id = accept, request.request_id
        response.reason = "" if accept else "NOT_STOPPED"
        return response


def _rl_params_file() -> str:
    """기본 관제 설정에서 stand_enabled만 켠 파일(RL 운영은 FleetParams가 정함)."""
    text = DEFAULT_PARAMS.read_text(encoding="utf-8")
    assert text.count("stand_enabled: false") == 1
    out = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8")
    with out:
        out.write(text.replace("stand_enabled: false", "stand_enabled: true"))
    return out.name


def _graph(stand_enabled, before_start=None):
    args = ["--ros-args", "-p", "robots:=[pode1]", "-p", "tick_hz:=50.0", *FAST]
    if stand_enabled:
        path = _rl_params_file()
        args += ["-p", f"params_file:={path}"]
    rclpy.init(args=args)
    try:
        fms = FleetManagerNode()
    finally:
        if stand_enabled:
            os.unlink(path)  # 노드가 켜질 때 한 번 읽는다
    fms._gate.discard("recovery")  # 복구는 test_node_recovery가 봄. 여기서는 락만
    fms.core.set_dispatch_gate(fms._gate)
    arm = ShipArm(fms.contract)
    arm.fms = fms
    if before_start:
        before_start(arm)
    executor = MultiThreadedExecutor(num_threads=8)
    executor.add_node(fms)
    executor.add_node(arm)
    thread = threading.Thread(target=executor.spin, daemon=True)
    thread.start()
    return arm, executor, thread


def _close(arm, executor, thread):
    executor.shutdown()
    thread.join(timeout=5)
    fms = arm.fms
    arm.destroy_node()
    fms.destroy_node()
    rclpy.shutdown()


@pytest.fixture
def normal():
    parts = _graph(False)
    assert wait_for(lambda: ARM in parts[0].fms._arm_states)
    yield parts[0]
    _close(*parts)


@pytest.fixture
def rl():
    parts = _graph(True)
    assert wait_for(lambda: parts[0].fms._stand_state is not None and ARM in parts[0].fms._arm_states)
    yield parts[0]
    _close(*parts)


def wait_for(predicate, timeout_s=10.0):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def set_lock(arm, rid, locked):
    client = arm.create_client(SetLock, arm.fms.contract.name("set_lock"),
                               callback_group=arm.group)
    assert client.wait_for_service(timeout_sec=10.0)
    future = client.call_async(SetLock.Request(request_id=rid, robot_id=ARM, locked=locked))
    assert wait_for(future.done), "no reply"
    return future.result()


def results(arm, rid):
    return [r[3] for r in list(arm.fms.command_reports) if r[0] == rid]


def details(arm, rid):
    return [r[5] for r in list(arm.fms.command_reports) if r[0] == rid]


def released(arm):
    return ARM in arm.fms._released


# ---- 일반 운영: 지금과 같다 ----
def test_normal_operation_does_not_judge_the_lock_by_stand_state(normal):
    # 구독은 RL 준비 판정(RL 계획 2)과 함께 쓰는 하나뿐이다. 일반 운영은 그 값을 락에 쓰지 않는다
    assert normal.fms._stand_arms == frozenset() and normal.fms._stand_unsynced == set()
    topic = normal.fms.contract.name("stand_state", arm=ARM)
    assert [s.topic_name for s in normal.fms.subscriptions].count(topic) == 1
    # stand_state가 움직이는 중 · 풀림을 보여도 락 판단 · 풀림 표시는 /arm_ship/state를 따른다
    normal.stand_state, normal.stand_lock = ArmState.STATE_PICKING, False
    assert wait_for(lambda: normal.fms._stand_state is not None
                    and not normal.fms._stand_state[0].lock)
    time.sleep(0.3)
    assert not released(normal)
    normal.follow = False
    assert set_lock(normal, "N-0", False).accepted


def test_normal_release_and_lock_are_confirmed_by_the_arm_state(normal):
    normal.follow = False  # 일반 운영은 Phony 상태(/arm_ship/state)가 락을 싣는다
    reply = set_lock(normal, "N-1", False)
    assert reply.accepted
    assert wait_for(lambda: results(normal, "N-1") == ["ACCEPTED"])
    assert released(normal)
    reply = set_lock(normal, "N-2", True)
    assert reply.accepted
    assert wait_for(lambda: results(normal, "N-2") == ["ACCEPTED"])
    assert wait_for(lambda: not released(normal), 1.0)  # 결과 보고 뒤에 풀림 표시를 바꾼다


def test_normal_missing_answer_is_confirmed_by_the_arm_state_lock(normal):
    normal.answer = "silent"
    normal.state_lock = True
    set_lock(normal, "N-3", False)
    assert wait_for(lambda: results(normal, "N-3") == ["UNCONFIRMED"], 4.0)
    normal.state_lock = False  # Phony가 풀렸다고 내면 확정
    assert wait_for(lambda: results(normal, "N-3") == ["UNCONFIRMED", "ACCEPTED"], 2.0)
    assert "robot state" in details(normal, "N-3")[-1]


def test_normal_lost_arm_state_refuses_the_lock_command(normal):
    normal.state = False
    time.sleep(normal.fms.core.params.comm_timeout_s + 0.3)
    reply = set_lock(normal, "N-4", False)
    assert (reply.accepted, reply.reason) == (False, "NOT_STOPPED")
    assert "no fresh state" in reply.detail
    assert normal.asked == []


# ---- RL 운영: stand_state가 락을 정한다 ----
def test_rl_keeps_stand_state_apart_from_the_arm_state(rl):
    rl.stand_state = ArmState.STATE_PICKING
    assert wait_for(lambda: rl.fms._stand_state[0].state == ArmState.STATE_PICKING)
    # 가짜 출고 팔 값은 그대로 _arm_states에, 코어에 넣는 값도 가짜 팔 값
    assert rl.fms._arm_states[ARM][0].boot_id == "fake1"
    assert rl.fms._arm_states[ARM][0].state == ArmState.STATE_IDLE
    assert rl.fms._stand_state[0].boot_id == "stand1"


def test_rl_release_and_lock_go_to_the_same_service_and_follow_stand_state(rl):
    reply = set_lock(rl, "R-1", False)
    assert reply.accepted
    assert wait_for(lambda: results(rl, "R-1") == ["ACCEPTED"])
    assert rl.asked == [("R-1", False)]  # 보내는 방식은 그대로: /arm_ship/set_lock 한 번
    assert released(rl)
    reply = set_lock(rl, "R-2", True)
    assert wait_for(lambda: results(rl, "R-2") == ["ACCEPTED"])
    assert wait_for(lambda: not released(rl), 1.0)  # 결과 보고 뒤에 풀림 표시를 바꾼다


def test_rl_refuses_the_lock_command_while_standing(rl):
    rl.stand_state = ArmState.STATE_PICKING
    assert wait_for(lambda: rl.fms._stand_state[0].state == ArmState.STATE_PICKING)
    reply = set_lock(rl, "R-3", True)
    assert (reply.accepted, reply.reason) == (False, "NOT_STOPPED")
    assert rl.asked == []


def test_rl_missing_answer_is_not_confirmed_by_the_fake_arm_state(rl):
    """가짜 출고 팔은 lock을 늘 true로 낸다. 그 값으로 잠금 명령을 확정하면 안 된다."""
    rl.answer, rl.follow = "silent", False
    rl.stand_lock = False
    set_lock(rl, "R-4", False)  # 먼저 풀어 둔 것으로 본다: 풀기는 stand_state lock false로 확정
    assert wait_for(lambda: results(rl, "R-4")[-1:] == ["ACCEPTED"], 4.0)
    set_lock(rl, "R-5", True)
    assert wait_for(lambda: results(rl, "R-5") == ["UNCONFIRMED"], 4.0)
    time.sleep(0.5)
    assert results(rl, "R-5") == ["UNCONFIRMED"]  # /arm_ship/state lock true로는 확정하지 않음
    rl.stand_lock = True  # 세우기 노드가 잠김을 내면 확정
    assert wait_for(lambda: results(rl, "R-5") == ["UNCONFIRMED", "ACCEPTED"], 2.0)
    assert wait_for(lambda: not released(rl), 1.0)  # 결과 보고 뒤에 풀림 표시를 바꾼다


def test_rl_missing_answer_and_lost_stand_state_end_in_timeout(rl):
    rl.answer, rl.follow = "silent", False
    rl.stand_lock = False  # 잠금이 아직 반영되지 않음
    set_lock(rl, "R-6", True)
    assert wait_for(lambda: results(rl, "R-6") == ["UNCONFIRMED"], 4.0)
    rl.stand = False  # 세우기 노드가 꺼짐: 가짜 팔 lock true만 남음
    assert wait_for(lambda: results(rl, "R-6") == ["UNCONFIRMED", "TIMEOUT"], 4.0)


def test_rl_stale_stand_state_refuses_even_with_a_fresh_arm_state(rl):
    rl.stand = False
    time.sleep(STAND_STALE_S + 0.3)
    assert time.monotonic() - rl.fms._arm_states[ARM][1] < 0.5  # 가짜 팔 상태는 살아 있음
    reply = set_lock(rl, "R-7", False)
    assert (reply.accepted, reply.reason) == (False, "NOT_STOPPED")
    assert "no fresh stand_state" in reply.detail
    assert rl.asked == []
    rl.stand = True  # 다시 오면 받는다
    assert wait_for(lambda: time.monotonic() - rl.fms._stand_state[1] < 0.3)
    assert set_lock(rl, "R-8", False).accepted


def test_rl_a_stand_node_restart_relocks_but_a_fake_arm_restart_does_not(rl):
    assert set_lock(rl, "R-9", False).accepted
    assert wait_for(lambda: results(rl, "R-9") == ["ACCEPTED"])
    rl.state_boot = "fake2"  # 가짜 출고 팔이 다시 켜져도 세우기 락과는 상관없음
    time.sleep(0.4)
    assert released(rl)
    rl.stand_boot, rl.stand_lock = "stand2", True  # 세우기 노드가 다시 켜지면 잠김(IR-72)
    assert wait_for(lambda: not released(rl))


# ---- 관리자 화면의 출고 팔 줄: 락 판단과 같은 원천 (G-6) ----
def _row(fms):
    return next(r for r in fms._arm_rows() if r[0] == ARM)


def test_normal_arm_row_follows_the_arm_state(normal):
    _, msg, fresh, *_ = _row(normal.fms)
    assert fresh and msg.boot_id == "fake1"


def test_rl_arm_row_follows_stand_state(rl):
    rl.stand_state = ArmState.STATE_PICKING
    assert wait_for(lambda: _row(rl.fms)[1].state == ArmState.STATE_PICKING)
    assert _row(rl.fms)[1].boot_id == "stand1" and _row(rl.fms)[2]


def test_rl_arm_row_goes_stale_with_stand_state(rl):
    rl.stand = False
    time.sleep(STAND_STALE_S + 0.3)
    assert time.monotonic() - rl.fms._arm_states[ARM][1] < 0.5   # 가짜 팔 상태는 살아 있음
    assert _row(rl.fms)[2] is False


# ---- RL 운영: 관제 재시작 ----
def test_rl_restart_picks_up_a_lock_left_off_by_the_old_fleet():
    parts = _graph(True, lambda arm: setattr(arm, "stand_lock", False))
    arm = parts[0]
    try:
        assert wait_for(lambda: released(arm)), "the lock left off was not picked up"
        arm.fms._post(arm.fms._finish_recovery, Recovered(frozenset(), ()), 1)
        time.sleep(0.3)
        assert released(arm)
        assert set_lock(arm, "S-1", True).accepted
        assert wait_for(lambda: results(arm, "S-1") == ["ACCEPTED"])
        assert wait_for(lambda: not released(arm), 1.0)  # 결과 보고 뒤에 풀림 표시를 바꾼다
    finally:
        _close(*parts)


def test_rl_restart_without_stand_state_waits_and_syncs_when_it_comes():
    parts = _graph(True, lambda arm: (setattr(arm, "stand", False),
                                      setattr(arm, "stand_lock", False)))
    arm = parts[0]
    try:
        assert wait_for(lambda: ARM in arm.fms._arm_states)
        arm.fms._post(arm.fms._finish_recovery, Recovered(frozenset(), ()), 1)
        assert wait_for(lambda: ARM in arm.fms._stand_warned)
        assert ARM in arm.fms._stand_unsynced and not released(arm)
        reply = set_lock(arm, "S-2", True)
        assert (reply.accepted, reply.reason) == (False, "NOT_STOPPED")
        arm.stand = True
        assert wait_for(lambda: released(arm) and ARM not in arm.fms._stand_unsynced)
    finally:
        _close(*parts)
