"""길 만들기 실패 재시도(plan_fail_retry)를 진짜 노드와 진짜 ComputePathToPose 액션 서버로 본다."""
import math
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")

from conftest import wait_until  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from nav2_msgs.action import ComputePathToPose  # noqa: E402
from nav_msgs.msg import OccupancyGrid  # noqa: E402
from rclpy.action import ActionClient, ActionServer  # noqa: E402
from rclpy.callback_groups import ReentrantCallbackGroup  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.qos import DurabilityPolicy, QoSProfile  # noqa: E402
from test_ros_fsm import start  # noqa: E402
from test_ros_nav_goal import nav_goal  # noqa: E402

RES = 0.05


class FakePlanner(Node):
    """NavigateToPose가 도는 동안 0.2 s마다 길을 묻고, 길이 없으면 실패로 끝낸다.

    cell: 이 점 둘레 0.2 m 네모가 막힌 전역 코스트맵을 낸다(실물의 금지 구역 자리)."""

    def __init__(self, fake, cell=None):
        super().__init__("fake_planner")
        self.fake, self.cell = fake, cell
        group = ReentrantCallbackGroup()
        self.server = ActionServer(self, ComputePathToPose, "compute_path_to_pose", self.plan,
                                   callback_group=group)
        self.client = ActionClient(self, ComputePathToPose, "compute_path_to_pose",
                                   callback_group=group)
        self.map = self.create_publisher(OccupancyGrid, "global_costmap/costmap", QoSProfile(
            depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.create_timer(0.2, self.ask, callback_group=group)

    def plan(self, handle):
        handle.abort() if self.fake.no_path() else handle.succeed()
        return ComputePathToPose.Result()

    def ask(self):
        w, h = 100, 60
        data = [0] * (w * h)
        if self.cell is not None:
            i, j = round(self.cell[0] / RES), round(self.cell[1] / RES)
            for k in range(j - 2, j + 2):
                data[k * w + i - 2:k * w + i + 2] = [100] * 4
        g = OccupancyGrid(data=data)
        g.header.frame_id = "map"
        g.info.resolution, g.info.width, g.info.height = RES, w, h
        g.info.origin.orientation.w = 1.0
        self.map.publish(g)
        if self.fake.current is not None and self.fake.navigating:
            self.client.send_goal_async(ComputePathToPose.Goal())


def drive(harness, no_path, cell=None, **params):
    fake, probe = start(harness, plan_fail_wait_s=0.6, **params)
    fake.no_path = no_path
    harness.add(FakePlanner(fake, cell))
    time.sleep(0.5)
    return fake, probe, probe.send(nav_goal("P-4"))


def states(probe):
    out = []
    for _, m in probe.states:
        if not out or out[-1] != m.state:
            out.append(m.state)
    return out


def test_a_cleared_aisle_is_driven_after_a_wait(harness):
    gone = time.monotonic() + 2.5
    fake, probe, h = drive(harness, lambda: time.monotonic() < gone, plan_fail_retry=True)
    res = probe.result(h)
    assert res.result.success is True, res.result.reason
    assert 2 <= len(fake.nav_goals) <= 4 and fake.backups == []
    assert RobotState.STATE_RECOVERING in states(probe)


def test_a_blocked_own_cell_is_left_by_a_tenth(harness):
    fake, probe = start(harness, plan_fail_retry=True, plan_fail_wait_s=0.6)
    x0, y0 = fake.pose[:2]
    freed = []
    fake.no_path = lambda: not freed and math.dist(fake.pose[:2], (x0, y0)) < 0.08
    harness.add(FakePlanner(fake, (x0, y0)))
    time.sleep(0.5)
    h = probe.send(nav_goal("P-4"))
    assert wait_until(lambda: fake.backups, 5.0)
    assert fake.backups[0][1] == pytest.approx(0.10)
    assert wait_until(lambda: len(fake.nav_goals) == 2, 3.0)
    freed.append(True)  # 물러난 자리에서 짠 길은 그 칸을 비켜 간다
    res = probe.result(h)
    assert res.result.success is True and len(fake.backups) == 1


def test_a_path_that_never_comes_ends_blocked(harness):
    fake, probe, h = drive(harness, lambda: True, plan_fail_retry=True)
    assert wait_until(lambda: probe.last_state().state == RobotState.STATE_BLOCKED
                      and len(fake.nav_goals) == 4, 10.0)
    time.sleep(1.0)
    assert len(fake.nav_goals) == 4 and not h.get_result_async().done()


def test_off_by_default_the_goal_is_sent_once(harness):
    fake, probe, _ = drive(harness, lambda: True)
    time.sleep(3.0)
    assert len(fake.nav_goals) == 1 and fake.backups == []
