"""drive_check의 직접 MoveTo도 회피용 Nav2 경로를 보관하고 인계한다."""
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from fleet_interfaces.msg import AvoidanceCandidate  # noqa: E402
from geometry_msgs.msg import PoseStamped  # noqa: E402
from nav_msgs.msg import Path  # noqa: E402
from pode_fsm.nav_goal import NavGoal  # noqa: E402
from pode_fsm.node import PodeFsmNode  # noqa: E402


def test_direct_nav_goal_can_handoff_to_avoidance():
    goal = NavGoal("direct-action", "M_E", (1.645, 0.55, 0.0), 0.0, seq=7)
    fsm = SimpleNamespace(_active=goal, nav_goal_segment=lambda: None)
    node = SimpleNamespace(_lock=threading.RLock(), _fsm=fsm, _map_frame="map",
                           _plan=None, _latest_nav_path=None, _avoid_enabled=True,
                           _avoid=None, _avoid_nav_selected=True, _avoid_failed=None,
                           _drive_request=lambda source: object(),
                           get_logger=lambda: SimpleNamespace(info=lambda _: None))
    node._avoid_rejoin = lambda obstacle: PodeFsmNode._avoid_rejoin(node, obstacle)
    path = Path()
    path.header.frame_id = "map"
    for x in (0.41, 0.70, 0.90, 1.20, 1.645):
        pose = PoseStamped()
        pose.pose.position.x, pose.pose.position.y = x, 0.55
        pose.pose.orientation.w = 1.0
        path.poses.append(pose)
    PodeFsmNode._on_plan(node, path)
    assert node._latest_nav_path is path

    candidate = AvoidanceCandidate()
    candidate.detected = True
    candidate.obstacle_kind = "object"
    candidate.obstacle_map.x, candidate.obstacle_map.y = 0.85, 0.55
    PodeFsmNode._on_avoid_candidate(node, candidate)
    assert node._avoid is not None
    assert node._avoid["phase"] == "stop"
    assert node._avoid["rejoin"][0] > candidate.obstacle_map.x
