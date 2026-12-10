"""가짜 Pode의 마커 도킹(S7-2 · 4): 도크 앞 자리에서 마커를 보고 Dock을 받으면 도킹 노드처럼 도크 자리로
옮기고, 마커를 보지 못하면 실패한다. 도크 자리에 이미 섰으면(스위치를 끈 관제) 그 자리에서 끝난다.
고정 경로 끝에서는 실물(RPP)처럼 끝 방향으로 돈다."""
import math

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from conftest import wait_until, write_scenario  # noqa: E402
from fleet_core.fleet_map import load_fleet_map  # noqa: E402
from fleet_interfaces.action import Dock, MoveTo  # noqa: E402
from geometry_msgs.msg import Pose, Pose2D  # noqa: E402
from test_ros_pode import Probe, _set_mode, result_of  # noqa: E402

V7 = load_fleet_map("v7")
DOCK_S = 0.3
FRONTS = pytest.mark.parametrize("dock_id, front, dock", [
    ("WORK", "W_F", "W"), ("OUTBOUND", "O_F", "O"), ("P-2", "E-2", "P-2")])


def v7_pode(harness, tmp_path, at=None, yaw=0.0, **dock):
    """v7 지도의 pode1. at이면 그 노드에 yaw로 세운다."""
    from fake_robots.fake_pode_node import FakePodeNode
    robots = {"pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}}
    scenario = write_scenario(tmp_path, robots=robots, map="v7",
                              dock={"duration_s": DOCK_S, "error_cm": 1.0, **dock})
    node = harness.add(FakePodeNode(parameter_overrides=harness.params(
        robot_id="pode1", scenario_file=scenario, state_rate_hz=20.0, heartbeat_timeout_s=0.0,
        map_file="v7")))
    if at is not None:
        with node._lock:
            node._motion.x, node._motion.y = V7.node_pose(at)
            node._motion.yaw = yaw
    probe = Probe(harness)
    assert _set_mode(probe, "NORMAL", "start-mode").accepted
    return node, probe


def send_dock(p, dock_id):
    fut = p.dock.send_goal_async(Dock.Goal(dock_id=dock_id))
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    return result_of(fut.result()).result.success


def pose(node):
    with node._lock:
        return node._motion.x, node._motion.y, node._motion.yaw


@FRONTS
def test_a_dock_from_the_front_facing_the_marker_ends_at_the_dock(harness, tmp_path, dock_id,
                                                                   front, dock):
    node, p = v7_pode(harness, tmp_path, at=front, yaw=V7.fronts[dock].yaw)
    assert send_dock(p, dock_id) is True
    x, y, yaw = pose(node)
    assert (x, y) == pytest.approx(V7.node_pose(dock), abs=1e-6)
    assert abs(math.remainder(yaw - V7.nodes[dock].yaw, math.tau)) < 1e-6


def test_a_dock_not_facing_the_marker_fails_and_leaves_the_robot_there(harness, tmp_path):
    node, p = v7_pode(harness, tmp_path, at="W_F", yaw=math.pi / 2)
    assert send_dock(p, "WORK") is False
    assert pose(node) == pytest.approx((*V7.node_pose("W_F"), math.pi / 2))


def test_a_dock_far_from_the_front_fails(harness, tmp_path):
    node, p = v7_pode(harness, tmp_path, at="Q1", yaw=0.0)
    assert send_dock(p, "WORK") is False
    assert pose(node)[:2] == pytest.approx(V7.node_pose("Q1"))


@FRONTS
def test_a_dock_the_scenario_fails_leaves_the_robot_at_the_front(harness, tmp_path, dock_id,
                                                                  front, dock):
    """dock.fails(S7-6): 실패하는 도킹은 움직이지 않고, 다음 도킹은 도크 자리까지 간다."""
    node, p = v7_pode(harness, tmp_path, at=front, yaw=V7.fronts[dock].yaw,
                      fails={"pode1": {dock_id: 1}})
    assert send_dock(p, dock_id) is False
    assert pose(node)[:2] == pytest.approx(V7.node_pose(front))
    assert send_dock(p, dock_id) is True
    assert pose(node)[:2] == pytest.approx(V7.node_pose(dock))


def test_a_robot_driven_to_the_dock_docks_where_it_stands(harness, tmp_path):
    """도크 앞 자리를 끈 관제는 도크 자리까지 몰고 와서 Dock을 부른다."""
    node, p = v7_pode(harness, tmp_path, at="W", yaw=math.pi / 2)
    assert send_dock(p, "WORK") is True
    assert pose(node)[:2] == pytest.approx(V7.node_pose("W"))


def test_a_path_move_turns_to_its_target_heading_at_the_end(harness, tmp_path):
    node, p = v7_pode(harness, tmp_path, at="Q1", yaw=math.pi / 2)
    x0, y0 = V7.node_pose("Q1")
    x1, y1 = V7.node_pose("W_F")
    path = []
    for x, y in ((x0, y0), (x1, y1)):
        point = Pose()
        point.position.x, point.position.y = x, y
        path.append(point)
    goal = MoveTo.Goal(target_id="W_F", target_pose=Pose2D(x=x1, y=y1, theta=0.0), path=path,
                       mode=MoveTo.Goal.MODE_FOLLOW_PATH)
    fut = p.move.send_goal_async(goal)
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    assert result_of(fut.result(), 30.0).result.success is True
    x, y, yaw = pose(node)
    assert (x, y) == pytest.approx((x1, y1), abs=1e-3)
    assert abs(math.remainder(yaw, math.tau)) < 1e-6, "마커 쪽(동쪽)으로 돌아 끝난다"


def test_a_follow_path_segment_ends_at_the_heading_of_its_last_pose():
    """관제는 고정 경로 조각의 끝 방향을 마지막 path 점에 담는다(실물 RPP가 그 방향으로 돈다)."""
    from fake_robots.pode_order import segment
    from fleet_interfaces.msg import Segment
    from geometry_msgs.msg import PoseStamped
    from nav_msgs.msg import Path
    msg = Segment(seq_id=1, mode=Segment.MODE_FOLLOW_PATH, end_node_id="W_F")
    poses = []
    for x, y, yaw in ((1.835, 0.33, 1.5), (1.83, 0.465, 0.0)):
        stamped = PoseStamped()
        stamped.pose.position.x, stamped.pose.position.y = x, y
        stamped.pose.orientation.z = math.sin(yaw / 2)
        stamped.pose.orientation.w = math.cos(yaw / 2)
        poses.append(stamped)
    msg.path = Path(poses=poses)
    seg = segment(msg)
    assert (seg.x, seg.y) == pytest.approx((1.83, 0.465))
    assert seg.yaw == pytest.approx(0.0, abs=1e-9)
