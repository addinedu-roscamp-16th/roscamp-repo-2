"""CPU 줄이기 스위치: 자세 중계 입력(pose_relay_topic)과 타이머 묶기(lean_timers). 둘 다 기본 끔."""
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")
PoseRelay = pytest.importorskip("pode_pose_relay.msg").PoseRelay

from conftest import CONTRACT, wait_until  # noqa: E402
from fake_nav import FakeNav  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from nav_msgs.msg import Odometry  # noqa: E402
from probe import WAYPOINTS, Probe, lane_goal  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy  # noqa: E402
from tf2_msgs.msg import TFMessage  # noqa: E402

RELAY_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE)


class FakeRelay(Node):
    """pode_pose_relay 대역: 마지막 두 변환과 속도를 20 Hz로, 새 입력이 있을 때만 낸다."""

    def __init__(self):
        super().__init__("pose_relay")
        self.on, self.new, self.sent = True, False, 0
        self.msg = PoseRelay()
        latched = QoSProfile(depth=10, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(TFMessage, "/tf", self._on_tf, 100)
        self.create_subscription(TFMessage, "/tf_static", self._on_tf, latched)
        self.create_subscription(Odometry, "odom", self._on_odom, 10)
        self.pub = self.create_publisher(PoseRelay, "pose_relay", RELAY_QOS)
        self.create_timer(0.05, self._send)

    def _on_tf(self, msg):
        for t in msg.transforms:
            if (t.header.frame_id, t.child_frame_id) == ("map", "odom"):
                self.msg.map_to_odom = t
            elif (t.header.frame_id, t.child_frame_id) == ("odom", "base_footprint"):
                self.msg.odom_to_base, self.new = t, True
                # 가짜 Nav2의 map -> odom은 고정 변환이다: AMCL처럼 계속 새 시각으로 낸다
                self.msg.map_to_odom.header.stamp = t.header.stamp

    def _on_odom(self, msg):
        self.msg.twist = msg.twist.twist

    def _send(self):
        if self.on and self.new and self.msg.map_to_odom.header.frame_id:
            self.new = False
            self.sent += 1
            self.pub.publish(self.msg)


def start(harness, relay=True, **fsm_params):
    from pode_fsm.node import PodeFsmNode
    fake = harness.add(FakeNav())
    helper = harness.add(FakeRelay()) if relay else None
    fsm = harness.add(PodeFsmNode(parameter_overrides=harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), heartbeat_timeout_s=0.0,
        local_yield=False, **fsm_params)))
    probe = harness.add(Probe())
    assert probe.ready()
    assert wait_until(lambda: (s := probe.last_state()) is not None
                      and s.state == RobotState.STATE_IDLE, 10.0)
    probe.set_mode()
    return fake, helper, fsm, probe


def test_both_switches_are_off_by_default(harness):
    _, _, fsm, _ = start(harness, relay=False)
    assert fsm.get_parameter("pose_relay_topic").value == ""
    assert fsm.get_parameter("lean_timers").value is False
    assert "/tf" in {s.topic_name for s in fsm._inputs.node.subscriptions}


# ---- 자세 중계 입력 ----
def test_the_relay_replaces_tf_and_odom(harness):
    fake, _, fsm, probe = start(harness, pose_relay_topic="pose_relay")
    topics = {s.topic_name for n in (fsm, fsm._inputs.node) for s in n.subscriptions}
    assert "/pose_relay" in topics and not topics & {"/tf", "/odom"}
    assert "/tf_static" in topics  # 라이다 자리(시작 자리 확인)는 그대로 여기서 안다
    s = probe.last_state()
    assert (s.pose.x, s.pose.y) == (pytest.approx(0.35, abs=1e-3), pytest.approx(1.55, abs=1e-3))
    goal = probe.send(lane_goal(["P-3", "P-4"]))
    assert wait_until(lambda: fsm._speed[0] > 0.05, 3.0)
    assert probe.result(goal, timeout=10.0).result.success
    x, y = WAYPOINTS["P-4"]
    assert wait_until(lambda: abs(probe.last_state().pose.y - y) < 0.06
                      and abs(probe.last_state().pose.x - x) < 0.06, 3.0)


def test_the_costmap_frame_is_found_through_the_relay(harness):
    _, _, fsm, _ = start(harness, pose_relay_topic="pose_relay")
    assert fsm._costmap_tf("odom") == pytest.approx((0.0, 0.0, 0.0), abs=1e-6)


def test_a_silent_relay_ages_the_pose_like_lost_tf(harness):
    """중계가 끊기면 TF가 끊긴 때와 같이 pose_timeout_s 뒤 자세를 모른다."""
    _, helper, fsm, probe = start(harness, pose_relay_topic="pose_relay")
    helper.on = False
    t0 = time.monotonic()
    assert wait_until(lambda: fsm._pose() is None, 3.0)
    assert 0.7 <= time.monotonic() - t0 <= 1.6
    assert wait_until(lambda: probe.last_state().state == RobotState.STATE_LOCALIZING, 3.0)


def test_the_same_transform_is_stored_once(harness):
    """같은 시각의 변환을 다시 넣으면 tf2가 매번 경고를 낸다."""
    _, _, fsm, _ = start(harness, pose_relay_topic="pose_relay")
    stored = []
    real = fsm._tf.set_transform
    fsm._tf.set_transform = lambda t, who: (stored.append((t.child_frame_id, t.header.stamp.sec,
                                                          t.header.stamp.nanosec)), real(t, who))
    time.sleep(1.0)
    assert len(stored) >= 10
    assert len(stored) == len(set(stored))


# ---- 타이머 묶기 ----
def test_lean_timers_keep_the_rates_with_one_timer(harness):
    _, _, fsm, probe = start(harness, pose_relay_topic="pose_relay", lean_timers=True)
    assert len(list(fsm.timers)) == 1
    marks = []
    real = fsm._publish_markers
    fsm._slow_jobs[1].run = lambda: (marks.append(time.monotonic()), real())
    t0 = time.monotonic()
    time.sleep(4.0)
    states = [t for t, _ in probe.states if t >= t0]
    assert 18 <= len(states) <= 22  # state_rate_hz 5
    gaps = [b - a for a, b in zip(states, states[1:])]
    assert max(gaps) < 0.35
    assert 7 <= len(marks) <= 9  # MARKER_PERIOD_S 0.5


def test_lean_timers_drive_a_goal_to_the_end(harness):
    _, _, _, probe = start(harness, relay=False, lean_timers=True)
    assert probe.result(probe.send(lane_goal(["P-3", "P-4"])), timeout=10.0).result.success


def test_a_slow_job_does_not_drift_or_burst():
    from pode_fsm.node import SlowJob
    job = SlowJob(0.2, lambda: None, slack_s=0.025)
    # 20 Hz로 부르면 한 주기 뒤부터 네 번에 한 번(흔들려도 한 박자 안에서 잡는다)
    times = [0.05 * k + (0.004 if k % 2 else -0.004) for k in range(1, 81)]
    hits = [t for t in times if job.due(t)]
    assert len(hits) == 19
    assert all(0.18 <= b - a <= 0.22 for a, b in zip(hits, hits[1:]))
    # 오래 멈췄다가 다시 불리면 밀린 만큼 몰아서 하지 않는다
    assert job.due(10.0)
    assert not job.due(10.05) and not job.due(10.1)
    assert job.due(10.2)
