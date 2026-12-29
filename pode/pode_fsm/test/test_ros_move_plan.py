"""nav_goal 구간 길 보고를 실제 토픽으로 본다: 길(plan_kept)을 받아 /pode1/move_plan으로 줄여 내고 끝에 빈 보고."""
import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")

from conftest import CONTRACT, wait_until  # noqa: E402
from fleet_interfaces.action import MoveTo  # noqa: E402
from fleet_interfaces.msg import MovePlan, Segment  # noqa: E402
from geometry_msgs.msg import PoseStamped  # noqa: E402
from nav_msgs.msg import Path  # noqa: E402
from pode_fsm.contract import load_contract, to_ros_qos  # noqa: E402
from probe import WAYPOINTS  # noqa: E402
from rclpy.node import Node  # noqa: E402
from test_ros_fsm import start  # noqa: E402


def nav_order(target="P-4"):
    s = Segment(seq_id=1, mode=Segment.MODE_NAV_GOAL, end_node_id=target)
    s.target_pose.header.frame_id = "map"
    s.target_pose.pose.position.x, s.target_pose.pose.position.y = WAYPOINTS[target]
    s.target_pose.pose.orientation.w = 1.0
    return MoveTo.Goal(order_id="o1", base=[s])


def path_to(target="P-4", start=(0.35, 1.55)):
    msg = Path()
    msg.header.frame_id = "map"
    (ax, ay), (bx, by) = start, WAYPOINTS[target]
    for i in range(41):
        p = PoseStamped()
        p.pose.position.x, p.pose.position.y = ax + (bx - ax) * i / 40, ay + (by - ay) * i / 40
        msg.poses.append(p)
    return msg


class Planner(Node):
    def __init__(self):
        super().__init__("fake_planner")
        contract = load_contract(CONTRACT)
        self.plans = []
        self.pub = self.create_publisher(Path, "/plan_kept", 10)
        self.create_subscription(MovePlan, contract.name("move_plan", pode="pode1"),
                                 self.plans.append, to_ros_qos(contract.qos("move_plan")))


def test_a_nav_goal_segment_reports_its_path_once_and_an_empty_one_at_the_end(harness):
    fake, probe = start(harness)
    fake.speed = 0.1
    planner = harness.add(Planner())
    h = probe.send(nav_order())
    assert wait_until(lambda: fake.nav_goals, 3.0)
    assert wait_until(lambda: planner.pub.publish(path_to()) or planner.plans, 3.0)
    first = planner.plans[0]
    assert (first.robot_id, first.order_id, first.seq_id) == ("pode1", "o1", 1)
    assert [(round(p.x, 2), round(p.y, 2)) for p in first.points] == [(0.35, 1.55), (0.35, 1.95)]
    for _ in range(5):
        planner.pub.publish(path_to())
    res = probe.result(h)
    assert res.result.success is True
    assert wait_until(lambda: len(planner.plans) >= 2, 2.0)
    assert [(m.seq_id, len(m.points)) for m in planner.plans] == [(1, 2), (1, 0)]


def test_nothing_is_reported_without_a_nav_goal_segment(harness):
    _, _probe = start(harness)
    planner = harness.add(Planner())
    assert wait_until(lambda: planner.pub.get_subscription_count() > 0, 3.0)
    for _ in range(5):
        planner.pub.publish(path_to())
    assert not wait_until(lambda: planner.plans, 1.0)
