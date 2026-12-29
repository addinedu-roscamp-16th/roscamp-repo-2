"""시작 자리 확인(G11)을 켠 pode_fsm 노드: 스캔이 지도와 맞아야 IDLE, 아니면 LOCALIZING과 의심."""
import math
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")

from conftest import CONTRACT, wait_until  # noqa: E402
from fake_nav import FakeNav  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from loc_scan_sim import ANGLE_INC, ANGLE_MIN, RANGE_MAX, RANGE_MIN, RayMap, cast  # noqa: E402
from nav_msgs.msg import OccupancyGrid  # noqa: E402
from probe import Probe  # noqa: E402
from rclpy.duration import Duration  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy  # noqa: E402
from sensor_msgs.msg import LaserScan  # noqa: E402

START = (0.35, 1.55, math.pi / 2)  # FakeNav 시작 자세(map 기준)


def room():
    """x 0~1.2, y 0.8~2.3 방, 벽 두께 5 cm, 1 cm 칸."""
    res, w, h, ox, oy = 0.01, 120, 150, 0.0, 0.8
    data = [100 if (i < 5 or i >= w - 5 or j < 5 or j >= h - 5) else 0
            for j in range(h) for i in range(w)]
    return {"width": w, "height": h, "resolution": res, "origin_x": ox, "origin_y": oy,
            "data": data}


class MapAndScan(Node):
    def __init__(self, truth, scans=-1, stamp_age_s=0.0):
        super().__init__("map_and_scan")
        grid = room()
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._map_pub = self.create_publisher(OccupancyGrid, "map_fine", latched)
        m = OccupancyGrid()
        m.header.frame_id = "map"
        m.info.resolution = grid["resolution"]
        m.info.width, m.info.height = grid["width"], grid["height"]
        m.info.origin.position.x, m.info.origin.position.y = grid["origin_x"], grid["origin_y"]
        m.info.origin.orientation.w = 1.0
        m.data = grid["data"]
        self._map_pub.publish(m)
        self._scan = LaserScan()
        self._scan.header.frame_id = "base_footprint"
        self._scan.angle_min, self._scan.angle_increment = ANGLE_MIN, ANGLE_INC
        self._scan.angle_max = ANGLE_MIN + ANGLE_INC * 639
        self._scan.range_min, self._scan.range_max = RANGE_MIN, RANGE_MAX
        self._scan.ranges = [float(r) for r in cast(RayMap(grid), truth, mount=(0.0, 0.0, 0.0))]
        self._pub = self.create_publisher(LaserScan, "scan", 10)
        self._left = scans  # 보낼 스캔 수, -1이면 계속
        self._age = Duration(seconds=stamp_age_s)  # 측정 시각을 이만큼 옛날로
        self.create_timer(0.2, self._send)

    def _send(self):
        if self._left == 0:
            return
        self._left -= 1
        self._scan.header.stamp = (self.get_clock().now() - self._age).to_msg()
        self._pub.publish(self._scan)


def start(harness, truth, scans=-1, settle_s=0.3, stamp_age_s=0.0, node_default=False):
    from pode_fsm.node import PodeFsmNode
    harness.add(FakeNav(start=START))
    harness.add(MapAndScan(truth, scans, stamp_age_s))
    params = harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), heartbeat_timeout_s=0.0,
        local_yield=False, loc_trust=True, loc_trust_recover=False,
        loc_trust_settle_s=settle_s)
    if node_default:  # loc_trust를 주지 않아 노드 기본값을 쓴다
        params = [x for x in params if x.name != "loc_trust"]
    harness.fsm = harness.add(PodeFsmNode(parameter_overrides=params))
    probe = harness.add(Probe())
    assert probe.ready()
    probe.set_mode()
    return probe


def test_a_matching_scan_lets_the_robot_turn_idle(harness):
    probe = start(harness, START)
    assert wait_until(lambda: (s := probe.last_state()) is not None
                      and s.state == RobotState.STATE_IDLE, 15.0)
    assert probe.last_state().detail == ""


def test_the_node_default_turns_the_start_check_on(harness):
    probe = start(harness, START, node_default=True)
    assert harness.fsm.get_parameter("loc_trust").value is True
    assert harness.fsm._start is not None  # 확인(StartWatch)이 붙었다
    assert wait_until(lambda: (s := probe.last_state()) is not None
                      and s.state == RobotState.STATE_IDLE, 15.0)


def test_a_scan_from_25_cm_away_keeps_localizing_and_reports_the_suspect(harness):
    probe = start(harness, (START[0] + 0.25, START[1], START[2]))
    assert wait_until(lambda: (s := probe.last_state()) is not None
                      and s.detail.startswith("START_POSE_SUSPECT"), 15.0)
    states = {m.state for _, m in probe.states}
    assert states == {RobotState.STATE_LOCALIZING}


def test_an_old_scan_is_not_trusted(harness):
    """라이다가 멈추면 마지막 스캔으로 통과시키지 않는다(그 사이 로봇이 옮겨졌을 수 있다)."""
    # 스캔 3장(0.6 s)만 오고, 판정은 2 s 기다린 뒤라 그때 스캔은 1 s보다 오래되었다
    probe = start(harness, START, scans=3, settle_s=2.0)
    time.sleep(5.0)
    assert {m.state for _, m in probe.states} == {RobotState.STATE_LOCALIZING}


def test_a_scan_measured_long_ago_is_not_trusted(harness):
    """늦게 도착한 스캔도 측정 시각이 1 s보다 오래되었으면 쓰지 않는다."""
    probe = start(harness, START, stamp_age_s=5.0)
    time.sleep(3.0)
    assert {m.state for _, m in probe.states} == {RobotState.STATE_LOCALIZING}
