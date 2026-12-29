"""비상정지를 따르는 가짜 Pode(RQ-F10, contract 1.10): 멈춤, 유지, 거절, 해제."""
import math
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

import rclpy.node  # noqa: E402
from conftest import wait_until, write_scenario  # noqa: E402
from fleet_core.common.contract import to_ros_qos  # noqa: E402
from fleet_interfaces.action import Dock, MoveTo, Retreat  # noqa: E402
from fleet_interfaces.msg import EStop, RobotState  # noqa: E402
from fleet_interfaces.srv import RobotCommand, SetLock, SetMode  # noqa: E402
from geometry_msgs.msg import Pose2D  # noqa: E402
from rclpy.action import ActionClient  # noqa: E402
from test_ros_force import force, last  # noqa: E402
from test_ros_pode import CONTRACT_OBJ as C  # noqa: E402
from test_ros_pode import SITE, _set_mode, result_of, start  # noqa: E402

ESTOP = RobotState.STATE_ESTOP


class EstopSide:
    """estop 노드 흉내: 마지막 값을 들고 있는 LATCHED 발행자."""

    def __init__(self, harness):
        self.node = harness.add(rclpy.node.Node("estop_side"))
        self._pub = self.node.create_publisher(EStop, C.name("estop"), to_ros_qos(C.qos("estop")))

    def say(self, active):
        self._pub.publish(EStop(active=active, source=EStop.SOURCE_ADMIN,
                                stamp=self.node.get_clock().now().to_msg()))


def begin(harness, tmp_path, active=False, mode="NORMAL", **scenario):
    estop = EstopSide(harness)
    if active is not None:
        estop.say(active)
    p = start(harness, tmp_path, node={"estop_required": True}, mode=mode, **scenario)
    want = RobotState.STATE_IDLE if active is False else ESTOP
    assert wait_until(lambda: p.states and last(p).state == want, 5.0)
    return estop, p


def at(p):
    return last(p).pose.x, last(p).pose.y


def call(p, srv, key, **fields):
    names = {"robot_set_lock": "robot", "pode_charge_end": "pode"}
    client = p.node.create_client(srv, C.name(key, **{names[key]: "pode1"}))
    assert client.wait_for_service(5.0)
    fut = client.call_async(srv.Request(robot_id="pode1", **fields))
    assert wait_until(fut.done, 5.0)
    return fut.result()


def send(p, kind, goal):
    client = {"dock": p.dock, "move": p.move}.get(kind)
    if client is None:
        client = ActionClient(p.node, Retreat, C.name("retreat", pode="pode1"))
        assert client.wait_for_server(5.0)
    fut = client.send_goal_async(goal)
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    return fut.result()


def test_estop_stops_a_move_within_a_second_and_release_resumes_nothing(harness, tmp_path):
    estop, p = begin(harness, tmp_path)
    handle = p.goal("O_Q")
    assert wait_until(lambda: last(p).state == RobotState.STATE_MOVING, 5.0)
    estop.say(True)
    assert wait_until(lambda: last(p).state == ESTOP, 1.0)
    here = at(p)
    res = result_of(handle, 2.0).result
    assert (res.success, res.reason) == (False, MoveTo.Result.REASON_ESTOP)
    time.sleep(1.5)
    assert at(p) == here and last(p).state == ESTOP and last(p).current_goal == ""
    estop.say(False)
    assert wait_until(lambda: last(p).state == RobotState.STATE_IDLE, 2.0)
    time.sleep(1.0)
    assert at(p) == here and last(p).state == RobotState.STATE_IDLE


def test_estop_keeps_its_reason_for_a_running_retreat(harness, tmp_path):
    estop, p = begin(harness, tmp_path)
    assert result_of(p.goal("O_Q"), 30.0).result.success
    handle = send(p, "retreat", Retreat.Goal(distance_m=0.3, speed_mps=0.05))
    assert wait_until(lambda: last(p).state == RobotState.STATE_MOVING, 5.0)
    estop.say(True)
    res = result_of(handle, 1.0).result
    assert (res.success, res.reason) == (False, Retreat.Result.REASON_ESTOP)


def test_a_docked_robot_is_docked_again_after_the_release(harness, tmp_path):
    estop, p = begin(harness, tmp_path)
    assert result_of(send(p, "dock", Dock.Goal(dock_id="WORK")), 10.0).result.success
    assert wait_until(lambda: last(p).state == RobotState.STATE_DOCKED, 2.0)
    estop.say(True)
    assert wait_until(lambda: last(p).state == ESTOP, 1.0)
    estop.say(False)
    assert wait_until(lambda: last(p).state == RobotState.STATE_DOCKED, 2.0)


def test_without_a_value_everything_that_moves_is_refused_before_the_mode(harness, tmp_path):
    """값을 아직 못 받았으면 정지와 같다. 모드를 받기 전이어도 사유는 ESTOP이다."""
    estop, p = begin(harness, tmp_path, active=None, mode=None)
    x, y = SITE.node_pose("O_Q")
    move = MoveTo.Goal(target_id="O_Q", target_pose=Pose2D(x=x, y=y))
    assert result_of(send(p, "move", move), 2.0).result.reason == MoveTo.Result.REASON_ESTOP
    res = result_of(send(p, "retreat", Retreat.Goal(distance_m=0.05, speed_mps=0.05)), 2.0)
    assert res.result.reason == Retreat.Result.REASON_ESTOP
    assert result_of(send(p, "dock", Dock.Goal(dock_id="WORK")), 2.0).result.success is False
    assert force(p.node, "pode1", "CLEAR").reason == "ESTOP"
    assert call(p, RobotCommand, "pode_charge_end", request_id="c").reason == "ESTOP"
    assert _set_mode(p, "TEST", "m").accepted
    unlock = call(p, SetLock, "robot_set_lock", request_id="l", locked=False)
    assert (unlock.accepted, unlock.reason) == (True, "")
    assert wait_until(lambda: last(p).lock is False and last(p).mode == "TEST", 2.0)
    assert last(p).state == ESTOP
    estop.say(False)
    assert wait_until(lambda: last(p).state == RobotState.STATE_IDLE, 2.0)


def test_a_robot_started_during_an_estop_never_reports_anything_else(harness, tmp_path):
    _, p = begin(harness, tmp_path, active=True)
    assert {s.state for _, s in p.states} == {ESTOP}


def test_estop_hides_localizing_but_says_so_in_the_detail(harness, tmp_path):
    _, p = begin(harness, tmp_path, active=True, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "localizing_s": 600.0}})
    assert last(p).detail == RobotState.STATE_LOCALIZING


def test_estop_clears_forced_values_and_an_error_from_before_stays(harness, tmp_path):
    estop, p = begin(harness, tmp_path, mode="TEST")
    assert force(p.node, "pode1", "CONDITION", "nav_fail", "2").accepted
    assert force(p.node, "pode1", "STATE", "ERROR", "bumper").accepted
    assert wait_until(lambda: last(p).state == RobotState.STATE_ERROR, 2.0)
    estop.say(True)
    assert wait_until(lambda: last(p).state == ESTOP and list(last(p).forced) == [], 1.0)
    assert last(p).detail == ""
    estop.say(False)
    assert wait_until(lambda: last(p).state == RobotState.STATE_ERROR, 2.0)
    assert list(last(p).forced) == []
    assert force(p.node, "pode1", "CLEAR", "ERROR").accepted
    assert wait_until(lambda: last(p).state == RobotState.STATE_IDLE, 2.0)


def test_the_same_value_again_does_not_touch_a_running_goal(harness, tmp_path):
    estop, p = begin(harness, tmp_path)
    handle = p.goal("O_Q")
    assert wait_until(lambda: last(p).state == RobotState.STATE_MOVING, 5.0)
    estop.say(False)
    assert result_of(handle, 30.0).result.success


def test_without_estop_required_the_signal_is_ignored(harness, tmp_path):
    estop = EstopSide(harness)
    estop.say(True)
    p = start(harness, tmp_path)
    assert result_of(p.goal("O_Q"), 30.0).result.success


def test_three_robots_stop_together_for_five_seconds(harness, tmp_path):
    """운반 중 active=true, 5초 뒤 active=false (RQ-F10 S 시험의 Pode 몫)."""
    from fake_robots.fake_pode_node import FakePodeNode
    estop = EstopSide(harness)
    estop.say(False)
    scenario = write_scenario(tmp_path)
    node = harness.add(rclpy.node.Node("three"))
    seen, clients = {}, {}
    for robot in ("pode1", "pode2", "pode3"):
        harness.add(FakePodeNode(parameter_overrides=harness.params(
            robot_id=robot, scenario_file=scenario, state_rate_hz=20.0, heartbeat_timeout_s=0.0,
            map_file="d2", estop_required=True)))
        node.create_subscription(
            RobotState, C.name("robot_state", pode=robot),
            lambda m, r=robot: seen.setdefault(r, []).append((time.monotonic(), m)),
            to_ros_qos(C.qos("robot_state")))
        clients[robot] = ActionClient(node, MoveTo, C.name("move_to", pode=robot))
        mode = node.create_client(SetMode, C.name("robot_set_mode", robot=robot))
        assert clients[robot].wait_for_server(10.0) and mode.wait_for_service(10.0)
        fut = mode.call_async(SetMode.Request(request_id=f"m-{robot}", mode="NORMAL"))
        assert wait_until(fut.done, 5.0)

    def every(state, timeout):
        return wait_until(lambda: len(seen) == 3 and all(
            s[-1][1].state == state for s in seen.values()), timeout)

    assert every(RobotState.STATE_IDLE, 5.0)
    handles = []
    for robot, client in clients.items():
        x, y = seen[robot][-1][1].pose.x, seen[robot][-1][1].pose.y
        goal = MoveTo.Goal(target_id="N_E", mode=MoveTo.Goal.MODE_FOLLOW_PATH,
                           target_pose=Pose2D(x=x + 1.0, y=y))
        fut = client.send_goal_async(goal)
        assert wait_until(fut.done, 5.0)
        handles.append(fut.result())
    assert wait_until(lambda: all(
        math.dist((s[0][1].pose.x, s[0][1].pose.y), (s[-1][1].pose.x, s[-1][1].pose.y)) > 0.02
        for s in seen.values()), 10.0), "they are moving"
    t0 = time.monotonic()
    estop.say(True)
    assert every(ESTOP, 1.0)
    time.sleep(max(0.0, t0 + 5.0 - time.monotonic()))
    for states in seen.values():
        stopped = [m for t, m in states if t0 + 1.0 <= t <= t0 + 5.0]
        assert {m.state for m in stopped} == {ESTOP}
        assert len({(m.pose.x, m.pose.y) for m in stopped}) == 1
    estop.say(False)
    assert every(RobotState.STATE_IDLE, 2.0)
    for handle in handles:
        assert result_of(handle, 2.0).result.reason == MoveTo.Result.REASON_ESTOP
