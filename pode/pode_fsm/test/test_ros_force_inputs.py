"""pode_fsm 노드의 시험용 강제 입력과 모드 전 거절(RQ-F5)을 동작 없음 모드와 FakePode로 맞대어 본다."""
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")
pytest.importorskip("fake_robots.fake_pode_node")

from conftest import Harness, wait_until  # noqa: E402
from fleet_interfaces.action import Dock, Retreat  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from fleet_interfaces.srv import ForceInput  # noqa: E402
from test_ros_estop import ended, fake_pode, is_state  # noqa: E402
from test_ros_no_motion import C, Fleet, nav_goal, no_motion, order_goal, seg  # noqa: E402


def fake_side(harness, tmp_path):
    return fake_pode(harness, tmp_path, estop_required=False)


def real_side(harness, tmp_path):
    return no_motion(harness, tmp_path, 0.0)


def run(rclpy_session, tmp_path, make, steps, mode="TEST"):
    harness = Harness(rclpy_session)
    try:
        make(harness, tmp_path)
        fleet = harness.add(Fleet())
        assert fleet.ready()
        if mode:
            assert fleet.set_mode(mode)
        assert is_state(fleet, RobotState.STATE_IDLE, 10.0)
        return steps(fleet)
    finally:
        harness.close()


def force(fleet, kind, key="", value=""):
    client = fleet.create_client(ForceInput, C.name("robot_force", robot="pode1"))
    assert client.wait_for_service(5.0)
    fut = client.call_async(ForceInput.Request(
        request_id=f"{kind}-{key}-{value}-{time.monotonic()}", robot_id="pode1", kind=kind,
        key=key, value=value))
    assert wait_until(fut.done, 5.0)
    return fut.result().accepted, fut.result().reason


def here(fleet):
    return fleet.last().pose.x, fleet.last().pose.y


def before_mode_steps(fleet):
    start = here(fleet)
    out = {"move": ended(fleet, fleet.send(nav_goal("E-2"))),
           "order": ended(fleet, fleet.send(order_goal([seg(1, "nav_goal", "P-1", "E-1")]))),
           "dock": ended(fleet, fleet.send(Dock.Goal(dock_id="WORK"), fleet.dock)),
           "states": sorted({m.state for _, m in fleet.states}), "still": here(fleet) == start}
    out["retreat"] = ended(fleet, fleet.send(Retreat.Goal(distance_m=0.02, speed_mps=0.05),
                                             fleet.retreat), 10.0)
    assert fleet.set_mode("NORMAL")
    out["after"] = ended(fleet, fleet.send(nav_goal("E-2")), 20.0)
    return out


def nav_fail_steps(fleet):
    out = {"unknown": force(fleet, "CONDITION", "battery_pct", "20"),
           "zero": force(fleet, "CONDITION", "nav_fail", "0"),
           "two": force(fleet, "CONDITION", "nav_fail", "2")}
    assert wait_until(lambda: list(fleet.last().forced) == ["nav_fail"], 2.0)
    start = here(fleet)
    # 도킹은 세지 않는다. 도크 앞이 아니라 결과는 서로 다르다(가짜만 실패)
    ended(fleet, fleet.send(Dock.Goal(dock_id="WORK"), fleet.dock), 10.0)
    out["counted"] = list(fleet.last().forced)
    out["first"] = ended(fleet, fleet.send(nav_goal("E-2")))
    out["second"] = ended(fleet, fleet.send(
        order_goal([seg(1, "nav_goal", "P-1", "E-1"), seg(2, "nav_goal", "E-1", "E-2")])))
    out["still"] = here(fleet) == start
    assert wait_until(lambda: list(fleet.last().forced) == [], 2.0)
    out["third"] = ended(fleet, fleet.send(nav_goal("E-2")), 20.0)
    out["again"] = force(fleet, "CONDITION", "nav_fail", "1")
    assert fleet.set_mode("NORMAL")
    assert wait_until(lambda: list(fleet.last().forced) == [], 2.0)
    out["normal"] = force(fleet, "CONDITION", "nav_fail", "1")
    return out


def test_goals_before_a_mode_are_refused_like_fake_pode(rclpy_session, tmp_path):
    fake = run(rclpy_session, tmp_path, fake_side, before_mode_steps, mode=None)
    real = run(rclpy_session, tmp_path, real_side, before_mode_steps, mode=None)
    assert real == fake
    assert real["move"] == real["order"] == (False, "MODE_MISMATCH")
    assert real["dock"] == (False, "") and real["states"] == ["IDLE"] and real["still"]
    assert real["retreat"] == real["after"] == (True, "")


def test_nav_fail_counts_like_fake_pode(rclpy_session, tmp_path):
    fake = run(rclpy_session, tmp_path, fake_side, nav_fail_steps)
    real = run(rclpy_session, tmp_path, real_side, nav_fail_steps)
    assert real == fake
    assert real["unknown"] == real["zero"] == (False, "NOT_FOUND")
    assert real["counted"] == ["nav_fail"]
    assert real["first"] == real["second"] == (False, "NAV_ABORTED") and real["still"]
    assert real["third"] == (True, "") and real["normal"] == (False, "NOT_TEST_MODE")


def test_a_forced_error_stops_the_move_and_clear_gives_idle(rclpy_session, tmp_path):
    def steps(fleet):
        sent = fleet.send(nav_goal("E-2"))
        assert is_state(fleet, RobotState.STATE_MOVING, 5.0)
        assert force(fleet, "STATE", "ERROR", "bumper") == (True, "")
        assert is_state(fleet, RobotState.STATE_ERROR, 1.0)
        assert fleet.last().detail == "FORCED bumper" and list(fleet.last().forced) == ["ERROR"]
        assert ended(fleet, sent) == (False, "NAV_ABORTED")
        start = here(fleet)
        assert ended(fleet, fleet.send(nav_goal("E-2"))) == (False, "NAV_ABORTED")
        time.sleep(0.5)
        assert here(fleet) == start and fleet.last().state == RobotState.STATE_ERROR
        assert force(fleet, "CLEAR", "ERROR") == (True, "")
        assert is_state(fleet, RobotState.STATE_IDLE, 2.0)
        assert fleet.last().detail == ""
        assert ended(fleet, fleet.send(nav_goal("E-2")), 20.0) == (True, "")

    run(rclpy_session, tmp_path, real_side, steps)
