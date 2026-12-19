"""자세가 낡았을 때 RobotState에 싣는 값(hold_last_pose, 기본 끔)과 낡은 자세 경고."""
import math
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")

from conftest import CONTRACT, wait_until  # noqa: E402
from fake_nav import FakeNav  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from probe import Probe  # noqa: E402
from rcl_interfaces.msg import Log  # noqa: E402
from rclpy.time import Time  # noqa: E402


class Sent:
    """발행자 대역: 보낸 메시지를 모은다."""

    def __init__(self):
        self.msgs = []

    def publish(self, msg):
        self.msgs.append(msg)


def start(harness, publish_tf=True, idle=True, **fsm_params):
    from pode_fsm.node import PodeFsmNode
    logs = []
    probe = harness.add(Probe())
    probe.create_subscription(Log, "/rosout", lambda m: logs.append(m.msg), 100)
    fake = harness.add(FakeNav(publish_tf=publish_tf))
    fsm = harness.add(PodeFsmNode(parameter_overrides=harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), heartbeat_timeout_s=0.0,
        local_yield=False, **fsm_params)))
    assert probe.ready()
    if idle:
        assert wait_until(lambda: (s := probe.last_state()) is not None
                          and s.state == RobotState.STATE_IDLE, 10.0)
    return fake, fsm, probe, logs


def publish_once(fsm):
    """상태 하나를 지금 내게 하고 그 메시지를 돌려준다(부르는 쪽이 잠금을 쥔다)."""
    real, fsm._state_pub = fsm._state_pub, Sent()
    try:
        fsm._publish_state()
        return fsm._state_pub.msgs[0]
    finally:
        fsm._state_pub = real


def stale_between_ticks(fake, fsm):
    """잠금을 쥐어 제어 박자를 세운 채 자세를 낡게 하고 상태를 낸다: 상태는 아직 LOCALIZING이 아니다."""
    fake.publish_tf = False
    time.sleep(0.3)  # 제어 박자가 마지막 TF까지 본 뒤(낡는 것은 1.0 s)
    with fsm._lock:
        assert fsm._pose() is not None
        assert wait_until(lambda: fsm._pose() is None, 3.0)
        stamp = fsm._tf.lookup_transform("map", "base_footprint", Time()).header.stamp
        msg = publish_once(fsm)
    assert msg.state == RobotState.STATE_IDLE
    return msg, stamp


def xyt(msg):
    return (msg.pose.x, msg.pose.y, msg.pose.theta)


def age(fsm, stamp):
    return (fsm.get_clock().now() - Time.from_msg(stamp)).nanoseconds * 1e-9


# ---- 합격 1: 켬, 자세가 낡음 ----
def test_on_a_stale_pose_is_sent_as_the_last_one_with_its_own_stamp(harness):
    fake, fsm, _, _ = start(harness, hold_last_pose=True)
    want = (0.80, 1.20, 0.30)  # 처음 자세가 아니라 마지막 자세인지 보려고 옮긴다
    with fake.lock:
        fake.pose[:] = want
    assert wait_until(lambda: fsm._pose()[:3] == pytest.approx(want, abs=1e-3), 3.0)
    msg, stamp = stale_between_ticks(fake, fsm)
    assert xyt(msg) == pytest.approx(want, abs=1e-3)
    assert msg.stamp == stamp and age(fsm, msg.stamp) > 1.0


def test_on_a_fresh_pose_is_sent_as_before(harness):
    fake, fsm, _, _ = start(harness, hold_last_pose=True)
    with fsm._lock:
        msg = publish_once(fsm)
    assert xyt(msg) == pytest.approx(tuple(fake.pose), abs=1e-3)
    assert age(fsm, msg.stamp) < 0.5


def test_on_a_stale_pose_is_not_used_to_look_for_the_obstacle(harness):
    """장애물 좌표는 신선한 자세로만 찾는다. 마지막 자세를 보내도 좌표는 비운다."""
    fake, fsm, _, _ = start(harness, hold_last_pose=True)
    want = tuple(fake.pose)
    fake.obstacle = (want[0], want[1] + 0.2)
    assert wait_until(lambda: fsm._obstacle_ahead(fsm._pose()) is not None, 5.0)
    fsm._fsm.state = lambda: RobotState.STATE_BLOCKED
    try:
        with fsm._lock:
            assert not math.isnan(publish_once(fsm).obstacle_x)
        fake.publish_tf = False
        time.sleep(0.3)
        with fsm._lock:
            assert wait_until(lambda: fsm._pose() is None, 3.0)
            msg = publish_once(fsm)
    finally:
        del fsm._fsm.state
    assert xyt(msg) == pytest.approx(want, abs=1e-3)
    assert math.isnan(msg.obstacle_x) and msg.obstacle_kind != RobotState.OBSTACLE_UNKNOWN


# ---- 합격 2: 켬, LOCALIZING은 그대로 ----
def test_on_localizing_still_sends_an_empty_pose_stamped_now(harness):
    fake, fsm, probe, _ = start(harness, hold_last_pose=True)
    fake.publish_tf = False
    assert wait_until(lambda: probe.last_state().state == RobotState.STATE_LOCALIZING, 3.0)
    with fsm._lock:
        msg = publish_once(fsm)
    assert msg.state == RobotState.STATE_LOCALIZING
    assert xyt(msg) == (0.0, 0.0, 0.0) and age(fsm, msg.stamp) < 0.5
    fake.publish_tf = True
    assert wait_until(lambda: probe.last_state().state == RobotState.STATE_IDLE, 3.0)
    assert xyt(probe.last_state()) == pytest.approx(tuple(fake.pose), abs=1e-3)


def test_on_without_any_pose_yet_nothing_changes(harness):
    """기억한 자세가 없으면 지금과 같다. 그때 상태는 늘 LOCALIZING이라 상태를 억지로 바꿔 본다."""
    _, fsm, probe, logs = start(harness, publish_tf=False, idle=False, hold_last_pose=True)
    assert wait_until(lambda: len(probe.states) >= 5, 5.0)
    assert {m.state for _, m in probe.states} == {RobotState.STATE_LOCALIZING}
    with fsm._lock:
        fsm._fsm.state = lambda: RobotState.STATE_IDLE
        msg = publish_once(fsm)
        del fsm._fsm.state
    assert xyt(msg) == (0.0, 0.0, 0.0) and age(fsm, msg.stamp) < 0.5


# ---- 합격 3: 끔(기본)은 그대로 ----
def test_off_by_default_a_stale_pose_is_sent_empty(harness):
    fake, fsm, _, _ = start(harness)
    assert fsm.get_parameter("hold_last_pose").value is False
    msg, _ = stale_between_ticks(fake, fsm)
    assert xyt(msg) == (0.0, 0.0, 0.0) and age(fsm, msg.stamp) < 0.5


# ---- 낡은 자세 경고: 켜고 끔과 상관없음 ----
@pytest.mark.parametrize("hold, tail", [(False, "sent an empty pose"), (True, "sent the last pose")])
def test_a_stale_pose_is_warned_about_once_in_a_while(harness, hold, tail):
    fake, fsm, _, logs = start(harness, hold_last_pose=hold)
    time.sleep(0.5)
    assert not [m for m in logs if "stale pose" in m]
    stale_between_ticks(fake, fsm)
    time.sleep(1.5)  # 제어 박자 30번, 상태 7번: 경고는 종류마다 한 번
    assert len([m for m in logs if m.startswith("stale pose: last")]) == 1
    assert len([m for m in logs if m.startswith("stale pose in state IDLE") and tail in m]) == 1


def test_no_stale_warning_before_the_first_pose(harness):
    _, _, probe, logs = start(harness, publish_tf=False, idle=False)
    assert wait_until(lambda: len(probe.states) >= 8, 5.0)
    assert not [m for m in logs if "stale pose" in m]
