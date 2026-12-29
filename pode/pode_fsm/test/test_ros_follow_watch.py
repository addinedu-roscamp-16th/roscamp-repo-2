"""FollowPath 명령 유실(H2) 감지 기록과 (가) 다시 보내기를 노드 단위로 본다.

가짜 Nav2가 첫 FollowPath를 수락만 하고 실행하지 않는다(대기 칸에 남은 goal 흉내)."""
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")

from conftest import wait_until  # noqa: E402
from probe import lane_goal  # noqa: E402
from test_ros_fsm import start  # noqa: E402

LOST = "NAV_CMD_LOST H2 seq="


def _details(probe, t0=0.0):
    return [m.detail for t, m in list(probe.states) if t >= t0]


def test_a_normal_drive_sets_no_lost_detail(harness):
    _, probe = start(harness)
    t0 = time.monotonic()
    res = probe.result(probe.send(lane_goal(["P-3", "P-4", "P-5"])))
    assert res.result.success is True
    time.sleep(0.5)
    assert set(_details(probe, t0)) == {""}


def test_a_held_follow_path_is_recorded_and_left_alone_by_default(harness):
    fake, probe = start(harness)
    fake.hold_follow = 1
    probe.send(lane_goal(["P-3", "P-4"]))
    assert wait_until(lambda: any(d.startswith(LOST) for d in _details(probe)), 3.0)
    seen = next(t for t, m in list(probe.states) if m.detail.startswith(LOST))
    time.sleep(1.0)
    assert len(fake.goals) == 1, "watch off: nothing is resent"
    # 3 s 뒤 빈 값으로 돌아간다
    assert wait_until(lambda: probe.states[-1][0] > seen + 3.3, 5.0)
    assert _details(probe, seen + 3.3)[-1] == ""


def test_the_watch_resends_a_held_follow_path_and_the_robot_arrives(harness):
    fake, probe = start(harness, follow_watch_s=1.0)
    fake.hold_follow = 1
    t0 = time.monotonic()
    res = probe.result(probe.send(lane_goal(["P-3", "P-4"])))
    assert res.result.success is True
    assert len(fake.goals) >= 2
    assert [c for c in fake.cancels if c <= fake.goals[1][0]] == [], "resent without a cancel"
    assert fake.goals[1][0] - t0 < 2.0
    assert any(d.startswith(LOST) for d in _details(probe, t0))
