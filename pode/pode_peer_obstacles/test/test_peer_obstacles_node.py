"""PeerObstacles 노드: 다른 로봇의 보고 자세가 점구름으로 나가는지 본다(ROS 2 rclpy가 있을 때만)."""
import math
import time

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")
pytest.importorskip("sensor_msgs_py")

from fleet_interfaces.msg import RobotState  # noqa: E402
from rclpy.executors import SingleThreadedExecutor  # noqa: E402
from rclpy.parameter import Parameter  # noqa: E402
from rclpy.qos import QoSProfile, ReliabilityPolicy  # noqa: E402
from sensor_msgs.msg import LaserScan, PointCloud2  # noqa: E402
from sensor_msgs_py import point_cloud2  # noqa: E402

STATE_QOS = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT)


@pytest.fixture
def running():
    rclpy.init()
    from pode_peer_obstacles.node import PeerObstacles
    node = PeerObstacles(parameter_overrides=[
        Parameter("robot_id", value="pode1"),
        Parameter("robots", value="pode1,pode2,pode3"),
        Parameter("rate_hz", value=20.0)])
    other = rclpy.create_node("other_side")
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    executor.add_node(other)
    yield node, other, executor
    executor.shutdown()
    node.destroy_node()
    other.destroy_node()
    rclpy.try_shutdown()


def _state(robot, x, y, yaw=0.0, state="MOVING"):
    msg = RobotState()
    msg.robot_id = robot
    msg.state = state
    msg.pose.x, msg.pose.y, msg.pose.theta = x, y, yaw
    return msg


def _spin_until(executor, done, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        executor.spin_once(timeout_sec=0.05)
    return done()


def _all_points(cloud):
    return [(float(p[0]), float(p[1]), float(p[2]))
            for p in point_cloud2.read_points(cloud, field_names=("x", "y", "z"))]


def _points(cloud):
    """몸을 찍는 점들(늘 함께 나가는 먼 점 하나는 뺀다)."""
    return [p for p in _all_points(cloud) if math.hypot(p[0], p[1]) < 100.0]


def test_the_bodies_of_the_other_robots_go_out_as_points_in_the_map_frame(running):
    node, other, executor = running
    clouds = []
    other.create_subscription(PointCloud2, "peer_obstacles", clouds.append, 5)
    senders = {name: other.create_publisher(RobotState, f"/{name}/state", STATE_QOS)
               for name in ("pode1", "pode2", "pode3")}

    def seen():
        senders["pode1"].publish(_state("pode1", 0.2, 0.2))
        senders["pode2"].publish(_state("pode2", 1.0, 0.5))
        senders["pode3"].publish(_state("pode3", 1.6, 0.3))
        return bool(clouds) and len(_points(clouds[-1])) > 40

    assert _spin_until(executor, seen)
    cloud = clouds[-1]
    assert cloud.header.frame_id == "map"
    points = _points(cloud)
    near = {name: [p for p in points if math.dist(p[:2], spot) < 0.12]
            for name, spot in (("pode1", (0.2, 0.2)), ("pode2", (1.0, 0.5)),
                               ("pode3", (1.6, 0.3)))}
    assert not near["pode1"], "my own body is not an obstacle"
    assert len(near["pode2"]) > 20 and len(near["pode3"]) > 20
    assert len(near["pode2"]) + len(near["pode3"]) == len(points)
    assert all(0.0 < p[2] < 0.5 for p in points), "inside the costmap's height window"


def test_before_any_report_no_body_is_marked_but_the_cloud_is_never_empty(running):
    """빈 구름을 보내지 않는다(Nav2 점구름 반복자가 빈 data에서 front()를 부른다): 늘 먼 점 하나를 함께 낸다."""
    node, other, executor = running
    clouds = []
    other.create_subscription(PointCloud2, "peer_obstacles", clouds.append, 5)
    assert _spin_until(executor, lambda: len(clouds) >= 2)
    for cloud in clouds:
        assert not _points(cloud)
        [far] = _all_points(cloud)
        assert math.hypot(far[0], far[1]) >= 1000.0


@pytest.mark.parametrize("report", [_state("pode2", 0.0, 0.0, 0.0, state="LOCALIZING"),
                                    _state("pode2", 0.0, 0.0, 0.0, state="IDLE"),
                                    _state("pode2", 0.7, 0.2, 0.0, state="LOCALIZING")])
def test_a_report_without_a_known_pose_marks_nothing(running, report):
    """위치를 모르는 보고(자세 칸 0, 0, 0)는 map 원점의 몸으로 찍지 않는다."""
    node, other, executor = running
    clouds = []
    other.create_subscription(PointCloud2, "peer_obstacles", clouds.append, 5)
    sender = other.create_publisher(RobotState, "/pode2/state", STATE_QOS)

    def sent():
        sender.publish(report)
        return len(clouds) >= 6

    assert _spin_until(executor, sent)
    assert not _points(clouds[-1])


def test_a_robot_that_loses_its_pose_stays_where_it_last_was(running):
    node, other, executor = running
    clouds = []
    other.create_subscription(PointCloud2, "peer_obstacles", clouds.append, 5)
    sender = other.create_publisher(RobotState, "/pode2/state", STATE_QOS)

    def seen():
        sender.publish(_state("pode2", 1.0, 0.5))
        return bool(clouds) and bool(_points(clouds[-1]))

    assert _spin_until(executor, seen)
    count = len(clouds)

    def lost():
        sender.publish(_state("pode2", 0.0, 0.0, 0.0, state="LOCALIZING"))
        return len(clouds) >= count + 5

    assert _spin_until(executor, lost)
    points = _points(clouds[-1])
    assert points and all(math.dist(p[:2], (1.0, 0.5)) < 0.12 for p in points)


def test_a_robot_that_went_silent_stays_where_it_last_was(running):
    """조용해진 로봇은 그 자리에 서 있다(통신이 끊기면 로봇은 선다): 자리를 지우지 않는다."""
    node, other, executor = running
    clouds = []
    other.create_subscription(PointCloud2, "peer_obstacles", clouds.append, 5)
    sender = other.create_publisher(RobotState, "/pode2/state", STATE_QOS)

    def seen():
        sender.publish(_state("pode2", 1.0, 0.5))
        return bool(clouds) and bool(_points(clouds[-1]))

    assert _spin_until(executor, seen)
    count = len(clouds)
    assert _spin_until(executor, lambda: len(clouds) >= count + 5)
    assert _points(clouds[-1]), "still marked after the reports stopped"


def test_the_sweep_scan_clears_all_around_the_robot(running):
    """peer 층은 이 스캔으로 둘레를 매번 지우고 지금 자리만 다시 찍어, 지나간 자리가 남지 않는다."""
    node, other, executor = running
    scans = []
    other.create_subscription(LaserScan, "peer_sweep", scans.append, 5)
    assert _spin_until(executor, lambda: bool(scans))
    scan = scans[-1]
    assert scan.header.frame_id == "base_footprint"
    assert len(scan.ranges) >= 1440 and all(math.isinf(r) for r in scan.ranges)
    turn = scan.angle_increment * len(scan.ranges)
    assert turn == pytest.approx(2.0 * math.pi, rel=1e-6)
    assert scan.range_max > 3.0, "longer than the layer's raytrace range (3 m)"
    # 3 m 밖 둘레에서도 빔 사이가 2.5 cm보다 좁고, local 창(2 m) 모서리 1.42 m에서는 local 칸(1.25 cm)보다 좁다
    assert 3.0 * scan.angle_increment < 0.025
    assert math.hypot(1.0, 1.0) * scan.angle_increment < 0.0125


def test_the_sweep_is_stamped_a_little_in_the_past(running):
    """costmap이 스캔 시각의 TF로 빔을 놓는데 지금 시각의 TF가 아직 없을 수 있어, 조금 지난 시각을 적는다."""
    node, other, executor = running
    scans, clouds = [], []
    other.create_subscription(LaserScan, "peer_sweep", scans.append, 5)
    other.create_subscription(PointCloud2, "peer_obstacles", clouds.append, 5)
    assert _spin_until(executor, lambda: bool(scans) and bool(clouds))

    def seconds(stamp):
        return stamp.sec + stamp.nanosec * 1e-9

    by_stamp = {round(seconds(c.header.stamp), 6) for c in clouds}
    assert any(round(seconds(s.header.stamp) + 0.2, 6) in by_stamp for s in scans)


def test_one_process_can_run_a_node_for_every_robot():
    """시뮬레이션은 한 프로세스에 로봇마다 노드를 두므로 저마다 제 namespace에 남의 몸만 낸다."""
    rclpy.init()
    from pode_peer_obstacles.node import make_fleet
    fleet = make_fleet("pode1,pode2")
    other = rclpy.create_node("other_side")
    executor = SingleThreadedExecutor()
    for node in (*fleet, other):
        executor.add_node(node)
    try:
        assert [node.get_namespace() for node in fleet] == ["/pode1", "/pode2"]
        assert [node.robot_id for node in fleet] == ["pode1", "pode2"]
        clouds = {"pode1": [], "pode2": []}
        for name, got in clouds.items():
            other.create_subscription(PointCloud2, f"/{name}/peer_obstacles", got.append, 5)
        sender = other.create_publisher(RobotState, "/pode2/state", STATE_QOS)

        def seen():
            sender.publish(_state("pode2", 1.0, 0.5))
            return (bool(clouds["pode1"]) and bool(_points(clouds["pode1"][-1]))
                    and bool(clouds["pode2"]))

        assert _spin_until(executor, seen)
        assert all(math.dist(p[:2], (1.0, 0.5)) < 0.12 for p in _points(clouds["pode1"][-1]))
        assert not _points(clouds["pode2"][-1]), "pode2 does not mark itself"
    finally:
        executor.shutdown()
        for node in (*fleet, other):
            node.destroy_node()
        rclpy.try_shutdown()


# ---- 선 로봇의 모양과 띠 ----
@pytest.fixture
def passing():
    """pode1이 보는 쪽: 선 로봇은 발자국 모양, 선 pode3에서는 띠 0.30 m."""
    rclpy.init()
    from pode_peer_obstacles.node import PeerObstacles
    node = PeerObstacles(parameter_overrides=[
        Parameter("robot_id", value="pode1"),
        Parameter("robots", value="pode1,pode2,pode3"),
        Parameter("standing_shape", value="footprint"),
        Parameter("lane_robots", value="pode3"),
        Parameter("lane_m", value=0.30),
        Parameter("rate_hz", value=20.0)])
    other = rclpy.create_node("other_side")
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    executor.add_node(other)
    yield node, other, executor
    executor.shutdown()
    node.destroy_node()
    other.destroy_node()
    rclpy.try_shutdown()


def _senders(other):
    return {name: other.create_publisher(RobotState, f"/{name}/state", STATE_QOS)
            for name in ("pode1", "pode2", "pode3")}


def test_a_standing_robot_is_marked_as_its_footprint_and_a_moving_one_as_the_disc(passing):
    node, other, executor = passing
    clouds = []
    other.create_subscription(PointCloud2, "peer_obstacles", clouds.append, 5)
    senders = _senders(other)

    def seen():
        senders["pode2"].publish(_state("pode2", 0.6, 0.6, state="MOVING"))
        senders["pode3"].publish(_state("pode3", 1.40, 0.2615, state="IDLE"))
        return bool(clouds) and len(_points(clouds[-1])) > 60

    assert _spin_until(executor, seen)
    points = _points(clouds[-1])
    standing = [p for p in points if math.dist(p[:2], (1.40, 0.2615)) < 0.2]
    moving = [p for p in points if math.dist(p[:2], (0.6, 0.6)) < 0.2]
    assert min(p[1] for p in standing) == pytest.approx(0.2615 - 0.058, abs=1e-3)
    assert min(p[1] for p in moving) == pytest.approx(0.6 - 0.075, abs=1e-3)


def test_the_lane_goes_out_only_for_a_standing_cleaner_toward_this_robot(passing):
    node, other, executor = passing
    lanes = []
    other.create_subscription(PointCloud2, "peer_lane", lanes.append, 5)
    senders = _senders(other)
    state = {"pode3": "IDLE"}

    def send():
        senders["pode1"].publish(_state("pode1", 0.64, 0.24))
        senders["pode2"].publish(_state("pode2", 0.6, 0.6, state="IDLE"))
        senders["pode3"].publish(_state("pode3", 1.40, 0.2615, state=state["pode3"]))

    def seen():
        send()
        return bool(lanes) and len(_points(lanes[-1])) > 20

    assert _spin_until(executor, seen)
    points = _points(lanes[-1])
    assert lanes[-1].header.frame_id == "map"
    assert min(p[0] for p in points) == pytest.approx(1.024, abs=1e-3)
    assert max(p[0] for p in points) == pytest.approx(1.324, abs=1e-3)
    assert min(p[1] for p in points) == pytest.approx(0.2035, abs=1e-3)
    assert max(p[1] for p in points) == pytest.approx(0.3195, abs=1e-3)
    # 달리기 시작하면 띠는 사라지고 먼 점 하나만 남는다
    state["pode3"] = "MOVING"

    def gone():
        send()
        return not _points(lanes[-1]) and len(_all_points(lanes[-1])) == 1

    assert _spin_until(executor, gone)


def test_a_standing_robot_that_loses_its_pose_is_the_disc_again_without_a_lane(passing):
    """자리를 잃은 로봇은 선 것으로 보지 않는다: 마지막 자리에 원으로 남고 띠는 사라진다."""
    node, other, executor = passing
    clouds, lanes = [], []
    other.create_subscription(PointCloud2, "peer_obstacles", clouds.append, 5)
    other.create_subscription(PointCloud2, "peer_lane", lanes.append, 5)
    senders = _senders(other)
    state = {"pode3": ("IDLE", 1.40, 0.2615)}

    def send():
        senders["pode1"].publish(_state("pode1", 0.64, 0.24))
        name, x, y = state["pode3"]
        senders["pode3"].publish(_state("pode3", x, y, state=name))

    def standing():
        send()
        return (bool(clouds) and bool(lanes) and len(_points(lanes[-1])) > 20
                and bool(_points(clouds[-1])))

    assert _spin_until(executor, standing)
    assert min(p[1] for p in _points(clouds[-1])) == pytest.approx(0.2615 - 0.058, abs=1e-3)
    state["pode3"] = ("LOCALIZING", 0.0, 0.0)

    def lost():
        send()
        points = _points(clouds[-1])
        return (not _points(lanes[-1]) and bool(points)
                and min(p[1] for p in points) == pytest.approx(0.2615 - 0.075, abs=1e-3))

    assert _spin_until(executor, lost)


def test_no_lane_goes_out_by_default(running):
    node, other, executor = running
    lanes = []
    other.create_subscription(PointCloud2, "peer_lane", lanes.append, 5)
    senders = _senders(other)

    def sent():
        senders["pode1"].publish(_state("pode1", 0.64, 0.24))
        senders["pode3"].publish(_state("pode3", 1.40, 0.2615, state="IDLE"))
        return len(lanes) >= 6

    assert _spin_until(executor, sent)
    assert not _points(lanes[-1]) and len(_all_points(lanes[-1])) == 1


def test_an_unknown_standing_shape_is_refused():
    rclpy.init()
    try:
        from pode_peer_obstacles.node import PeerObstacles
        with pytest.raises(ValueError, match="standing_shape"):
            PeerObstacles(parameter_overrides=[Parameter("robot_id", value="pode1"),
                                               Parameter("standing_shape", value="ball")])
    finally:
        rclpy.try_shutdown()
