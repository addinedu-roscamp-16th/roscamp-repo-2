"""비전 연결: pode_fsm 노드 + FakeNav + 가짜 검출. 사람 앞에 서고, 비키면 주문을 마친다."""
import math
import os
import subprocess
import sys
import textwrap

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")
pytest.importorskip("vision_msgs.msg")

from conftest import CONTRACT, wait_until  # noqa: E402
from fake_nav import FakeNav  # noqa: E402
from fleet_interfaces.action import MoveTo  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from geometry_msgs.msg import Pose, Pose2D, PoseStamped  # noqa: E402
from nav_msgs.msg import Path  # noqa: E402
from probe import Probe  # noqa: E402
from rclpy.node import Node  # noqa: E402
from vision_msgs.msg import Detection3D, Detection3DArray, ObjectHypothesisWithPose  # noqa: E402

START, END = (0.35, 1.55), (0.35, 2.85)
SPOT = (0.35, 2.40)


class Vision(Node):
    """팀 avoid_node 대역: 로봇 1 m 안의 물체를 base_footprint 기준으로 10 Hz에 낸다."""

    def __init__(self, fake):
        super().__init__("fake_vision")
        self.fake, self.kind, self.frame = fake, None, "base_footprint"
        self.pub = self.create_publisher(Detection3DArray, "vision/detections", 5)
        self.path = self.create_publisher(Path, "plan_kept", 1)
        self.create_timer(0.1, self.publish)

    def publish(self):
        msg = Detection3DArray()
        msg.header.frame_id = self.frame
        x, y, yaw = self.fake.pose
        kind = self.kind  # 다른 스레드가 바꾼다
        dx, dy = SPOT[0] - x, SPOT[1] - y
        if kind and math.hypot(dx, dy) <= 1.0:
            hyp = ObjectHypothesisWithPose()
            hyp.hypothesis.class_id, hyp.hypothesis.score = kind, 0.9
            d = Detection3D(results=[hyp])
            d.bbox.center.position.x = math.cos(yaw) * dx + math.sin(yaw) * dy
            d.bbox.center.position.y = -math.sin(yaw) * dx + math.cos(yaw) * dy
            msg.detections.append(d)
        self.pub.publish(msg)
        line = Path()
        line.header.frame_id = "map"
        for px, py in ((x, y), END):
            p = PoseStamped()
            p.pose.position.x, p.pose.position.y = px, py
            line.poses.append(p)
        self.path.publish(line)


def goal(mode):
    g = MoveTo.Goal(target_id="T", target_pose=Pose2D(x=END[0], y=END[1], theta=math.pi / 2),
                    mode=mode)
    if not mode:
        for x, y in (START, END):
            p = Pose()
            p.position.x, p.position.y = x, y
            g.path.append(p)
    return g


def start(harness, **params):
    from pode_fsm.node import PodeFsmNode
    fake = harness.add(FakeNav(speed=0.3))
    values = {"robot_id": "pode1", "contract_file": str(CONTRACT), "heartbeat_timeout_s": 0.0,
              "vision_link": True, **params}
    fsm = harness.add(PodeFsmNode(parameter_overrides=harness.params(**values)))
    vision, probe = harness.add(Vision(fake)), harness.add(Probe())
    assert probe.ready()
    probe.set_mode()
    assert wait_until(lambda: (s := probe.last_state()) is not None
                      and s.state == RobotState.STATE_IDLE, 10.0)
    return fake, fsm, vision, probe


def blocked(probe):
    s = probe.last_state()
    return s if s.state == RobotState.STATE_BLOCKED else None


@pytest.mark.parametrize("mode", ["", MoveTo.Goal.MODE_NAV_GOAL])
def test_it_stands_before_the_stop_distance_reports_the_kind_and_goes_on(harness, mode):
    fake, _, vision, probe = start(harness, person_wait_s=30.0)
    vision.kind = RobotState.OBSTACLE_PERSON
    handle = probe.send(goal(mode))
    assert wait_until(lambda: blocked(probe), 10.0)
    assert wait_until(lambda: fake.v == 0.0, 2.0)
    s = blocked(probe)
    assert s.obstacle_kind == RobotState.OBSTACLE_PERSON
    assert math.dist((s.obstacle_x, s.obstacle_y), SPOT) < 0.10
    assert 0.45 < SPOT[1] - fake.pose[1] < 0.66
    vision.kind = None
    assert probe.result(handle).result.success
    assert math.dist(fake.pose[:2], END) < 0.15
    assert len(fake.nav_goals if mode else fake.goals) >= 2


@pytest.mark.parametrize("kind", ["object", RobotState.OBSTACLE_ROBOT])
def test_others_are_left_to_the_present_flow_and_the_kind_is_reported(harness, kind):
    fake, _, vision, probe = start(harness, local_yield=False, recovery_attempts=0)
    vision.kind = kind
    fake.obstacle = SPOT
    probe.send(goal(""))
    assert wait_until(lambda: (s := blocked(probe)) and s.obstacle_kind == kind, 15.0)
    assert SPOT[1] - fake.pose[1] < 0.30  # 비전이 아니라 라이다가 세웠다


def test_a_message_in_another_frame_is_not_used(harness):
    fake, _, vision, probe = start(harness)
    vision.kind, vision.frame = "person", "camera_link"
    assert probe.result(probe.send(goal(""))).result.success
    assert not fake.cancels


def test_off_has_no_subscription_and_drives_past(harness):
    fake, fsm, vision, probe = start(harness, vision_link=False)
    vision.kind = "person"
    assert vision.count_subscribers("/vision/detections") == 0
    assert probe.result(probe.send(goal(""))).result.success
    assert not fake.cancels and not fsm.get_parameter("vision_link").value


def test_off_does_not_import_vision_msgs():
    code = textwrap.dedent(f"""
        import sys
        import rclpy
        from rclpy.parameter import Parameter
        from pode_fsm.node import PodeFsmNode
        rclpy.init()
        node = PodeFsmNode(parameter_overrides=[
            Parameter("robot_id", value="pode1"),
            Parameter("contract_file", value={str(CONTRACT)!r}),
            Parameter("loc_trust", value=False)])
        loaded = "vision_msgs" in sys.modules
        node.stop()
        node.destroy_node()
        rclpy.shutdown()
        print("LOADED" if loaded else "CLEAN")
    """)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         timeout=60, env=dict(os.environ))
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "CLEAN"
