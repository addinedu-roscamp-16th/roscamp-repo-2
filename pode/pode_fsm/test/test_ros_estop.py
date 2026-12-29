"""비상정지를 따르는 pode_fsm(RQ-F10, contract 1.10). 동작 없음 모드는 FakePode와 맞대고,
Nav2 취소가 실제로 바퀴를 세우는지는 FakeNav로 본다."""
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")
pytest.importorskip("fake_robots.fake_pode_node")

import rclpy.node  # noqa: E402
from conftest import CONTRACT, Harness, wait_until  # noqa: E402
from fake_nav import FakeNav  # noqa: E402
from fleet_interfaces.action import Dock, MoveTo, Retreat  # noqa: E402
from fleet_interfaces.msg import EStop, RobotState  # noqa: E402
from fleet_interfaces.srv import ForceInput, RobotCommand, SetLock  # noqa: E402
from pode_fsm.contract import to_ros_qos  # noqa: E402
from probe import Probe, lane_goal  # noqa: E402
from test_ros_no_motion import (  # noqa: E402
    C,
    Fleet,
    nav_goal,
    no_motion,
    order_goal,
    pose_of,
    scenario_file,
    seg,
)

ESTOP = RobotState.STATE_ESTOP


class Side(rclpy.node.Node):
    """estop 노드와 관리 화면 흉내."""

    def __init__(self):
        super().__init__("estop_side")
        self._pub = self.create_publisher(EStop, C.name("estop"), to_ros_qos(C.qos("estop")))

    def say(self, active):
        self._pub.publish(EStop(active=active, source=EStop.SOURCE_ADMIN,
                                stamp=self.get_clock().now().to_msg()))

    def call(self, srv, name, **fields):
        client = self.create_client(srv, name)
        assert client.wait_for_service(5.0), name
        fut = client.call_async(srv.Request(robot_id="pode1", **fields))
        assert wait_until(fut.done, 5.0), name
        return fut.result()


def fake_pode(harness, tmp_path, estop_required=True):
    from fake_robots.fake_pode_node import FakePodeNode
    return harness.add(FakePodeNode(parameter_overrides=harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), scenario_file=scenario_file(tmp_path),
        state_rate_hz=10.0, heartbeat_timeout_s=0.0, estop_required=estop_required)))


def real_fsm(harness, tmp_path):
    return no_motion(harness, tmp_path, 0.0, estop_required=True, no_motion_move_s=4.0)


def run(rclpy_session, tmp_path, make, steps, active=False, mode="NORMAL"):
    harness = Harness(rclpy_session)
    try:
        side = harness.add(Side())
        if active is not None:
            side.say(active)
        make(harness, tmp_path)
        fleet = harness.add(Fleet())
        assert fleet.ready()
        if mode:
            assert fleet.set_mode(mode)
        want = RobotState.STATE_IDLE if active is False else ESTOP
        assert is_state(fleet, want, 10.0)
        return steps(fleet, side)
    finally:
        harness.close()


def is_state(fleet, state, timeout):
    return wait_until(lambda: (s := fleet.last()) is not None and s.state == state, timeout)


def ended(fleet, sent, timeout=2.0):
    res = fleet.result(sent[0], timeout)
    return res.success, getattr(res, "reason", "")


def stop_steps(fleet, side):
    out = {}
    for name, goal, client in (
            ("nav", nav_goal("E-2"), None),
            ("order", order_goal([seg(1, "nav_goal", "P-1", "E-1"),
                                  seg(2, "nav_goal", "E-1", "E-2")]), None),
            ("dock", Dock.Goal(dock_id="WORK"), fleet.dock)):
        sent = fleet.send(goal, client)
        busy = RobotState.STATE_DOCKING if name == "dock" else RobotState.STATE_MOVING
        assert is_state(fleet, busy, 5.0), name
        side.say(True)
        assert is_state(fleet, ESTOP, 1.0), name
        out[name] = ended(fleet, sent)
        here = (fleet.last().pose.x, fleet.last().pose.y)
        time.sleep(0.7)
        out[name, "still"] = (fleet.last().pose.x, fleet.last().pose.y) == here
        side.say(False)
        assert is_state(fleet, RobotState.STATE_IDLE, 2.0), name
        time.sleep(0.3)
        out[name, "after"] = fleet.last().state
    return out


def refuse_steps(fleet, side):
    out = {}
    for name, goal, client in (
            ("move", nav_goal("E-2"), None),
            ("retreat", Retreat.Goal(distance_m=0.05, speed_mps=0.05), fleet.retreat),
            ("dock", Dock.Goal(dock_id="WORK"), fleet.dock)):
        out[name] = ended(fleet, fleet.send(goal, client))
    out["clear"] = side.call(ForceInput, C.name("robot_force", robot="pode1"), request_id="f",
                             kind="CLEAR").reason
    reply = side.call(RobotCommand, C.name("pode_charge_end", pode="pode1"), request_id="c")
    out["charge_end"] = reply.accepted, reply.reason
    out["mode"] = fleet.set_mode("TEST")
    reply = side.call(SetLock, C.name("robot_set_lock", robot="pode1"), request_id="l",
                      locked=False)
    out["unlock"] = reply.accepted, reply.reason
    assert wait_until(lambda: fleet.last().lock is False, 2.0)
    out["states"] = sorted({m.state for _, m in fleet.states})
    return out


def test_estop_stops_like_fake_pode(rclpy_session, tmp_path):
    fake = run(rclpy_session, tmp_path, fake_pode, stop_steps)
    real = run(rclpy_session, tmp_path, real_fsm, stop_steps)
    assert real == fake
    assert fake["nav"] == fake["order"] == (False, MoveTo.Result.REASON_ESTOP)
    assert fake["dock"] == (False, "")
    for name in ("nav", "order", "dock"):
        assert fake[name, "still"] and fake[name, "after"] == RobotState.STATE_IDLE


@pytest.mark.parametrize("active", [None, True])
def test_goals_and_commands_before_a_release_are_refused_like_fake_pode(
        rclpy_session, tmp_path, active):
    """값을 모를 때와 정지 중이 같고, 모드를 받기 전이어도 사유는 ESTOP이다."""
    fake = run(rclpy_session, tmp_path, fake_pode, refuse_steps, active=active, mode=None)
    real = run(rclpy_session, tmp_path, real_fsm, refuse_steps, active=active, mode=None)
    assert real == fake
    assert real["move"] == real["retreat"] == (False, "ESTOP")
    assert real["dock"] == (False, "")
    assert real["clear"] == "ESTOP" and real["charge_end"] == (False, "ESTOP")
    assert real["mode"] and real["unlock"] == (True, "")
    assert real["states"] == [ESTOP]


def test_the_lock_can_be_released_right_after_a_stopped_move(rclpy_session, tmp_path):
    """정지가 목표를 끝냈으므로 NOT_STOPPED가 아니다. 락이 풀려 있어도 목표는 ESTOP으로 끝난다."""
    def steps(fleet, side):
        sent = fleet.send(nav_goal("E-2"))
        assert is_state(fleet, RobotState.STATE_MOVING, 5.0)
        side.say(True)
        assert ended(fleet, sent) == (False, "ESTOP")
        reply = side.call(SetLock, C.name("robot_set_lock", robot="pode1"), request_id="l",
                          locked=False)
        assert (reply.accepted, reply.reason) == (True, "")
        assert wait_until(lambda: fleet.last().lock is False, 2.0)
        return ended(fleet, fleet.send(nav_goal("E-2")))

    assert run(rclpy_session, tmp_path, real_fsm, steps) == (False, "ESTOP")


def test_a_restarted_node_stays_stopped_from_its_first_report(rclpy_session, tmp_path):
    harness = Harness(rclpy_session)
    try:
        side = harness.add(Side())
        side.say(True)
        fleet = harness.add(Fleet())
        first = real_fsm(harness, tmp_path)
        assert is_state(fleet, ESTOP, 10.0)
        boot = fleet.last().boot_id
        harness.executor.remove_node(first)
        harness.nodes.remove(first)
        first.destroy_node()
        real_fsm(harness, tmp_path)
        assert wait_until(lambda: fleet.last().boot_id != boot, 10.0)
        assert fleet.ready()
        assert ended(fleet, fleet.send(nav_goal("E-2"))) == (False, "ESTOP")
        assert {m.state for _, m in fleet.states if m.boot_id != boot} == {ESTOP}
        assert (fleet.last().pose.x, fleet.last().pose.y) == pytest.approx(pose_of("P-1"))
    finally:
        harness.close()


def test_the_startup_log_names_estop_required(rclpy_session, tmp_path, capfd):
    for on in (False, True):
        harness = Harness(rclpy_session)
        try:
            no_motion(harness, tmp_path, 0.0, estop_required=on)
            time.sleep(0.2)
        finally:
            harness.close()
        out = "".join(capfd.readouterr())
        assert f"estop_required={str(on).lower()}" in out


def test_nav2_really_stops_driving(harness):
    """취소 로그가 아니라 FakeNav가 낸 실제 자리로 본다. 정지 전에 보낸 goal도 되살아나지 않는다."""
    from pode_fsm.node import PodeFsmNode
    side = harness.add(Side())
    side.say(False)
    harness.add(FakeNav())
    harness.add(PodeFsmNode(parameter_overrides=harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), heartbeat_timeout_s=0.0,
        local_yield=False, estop_required=True)))
    probe = harness.add(Probe())
    assert probe.ready()
    probe.set_mode()
    assert wait_until(lambda: (s := probe.last_state()) is not None
                      and s.state == RobotState.STATE_IDLE, 10.0)
    handle = probe.send(lane_goal(["P-3", "P-4", "P-5", "P-6"]))
    assert wait_until(lambda: probe.last_state().pose.y > 1.65, 5.0)
    t0 = time.monotonic()
    side.say(True)
    res = probe.result(handle, 1.0).result
    assert (res.success, res.reason) == (False, MoveTo.Result.REASON_ESTOP)
    time.sleep(2.0)
    late = {(round(m.pose.x, 3), round(m.pose.y, 3)) for t, m in probe.states if t > t0 + 1.0}
    assert len(late) == 1
    side.say(False)
    assert wait_until(lambda: probe.last_state().state == RobotState.STATE_IDLE, 2.0)
    t1 = time.monotonic()
    time.sleep(1.0)
    assert {(round(m.pose.x, 3), round(m.pose.y, 3))
            for t, m in probe.states if t > t1} == late


def test_an_error_from_before_the_estop_is_error_again_after_the_release(rclpy_session, tmp_path):
    def steps(fleet, side):
        name = C.name("robot_force", robot="pode1")
        assert side.call(ForceInput, name, request_id="f1", kind="STATE", key="ERROR",
                         value="bumper").accepted
        assert is_state(fleet, RobotState.STATE_ERROR, 2.0)
        side.say(True)
        assert is_state(fleet, ESTOP, 1.0) and list(fleet.last().forced) == []
        side.say(False)
        assert is_state(fleet, RobotState.STATE_ERROR, 2.0)
        out = list(fleet.last().forced), fleet.last().detail
        assert side.call(ForceInput, name, request_id="f2", kind="CLEAR").accepted
        assert is_state(fleet, RobotState.STATE_IDLE, 2.0)
        return out

    fake = run(rclpy_session, tmp_path, fake_pode, steps, mode="TEST")
    assert run(rclpy_session, tmp_path, real_fsm, steps, mode="TEST") == fake == (
        [], "FORCED bumper")


def test_a_goal_whose_cancel_was_refused_is_still_cancelled_after_the_release(harness):
    """정지하는 동안 Nav2가 취소를 모두 거절해도, 해제 뒤 그 goal이 로봇을 계속 몰지 않는다."""
    from pode_fsm.node import PodeFsmNode
    from rclpy.action import CancelResponse

    class Stubborn(FakeNav):
        refuse = True

        def _on_cancel(self, handle):
            return CancelResponse.REJECT if self.refuse else super()._on_cancel(handle)

        def _on_nav_goal_cancel(self, handle):
            return CancelResponse.REJECT if self.refuse else super()._on_nav_goal_cancel(handle)

    side = harness.add(Side())
    side.say(False)
    nav = harness.add(Stubborn(speed=0.05))
    harness.add(PodeFsmNode(parameter_overrides=harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), heartbeat_timeout_s=0.0,
        local_yield=False, estop_required=True)))
    probe = harness.add(Probe())
    assert probe.ready()
    probe.set_mode()
    assert wait_until(lambda: (s := probe.last_state()) is not None
                      and s.state == RobotState.STATE_IDLE, 10.0)
    handle = probe.send(lane_goal(["P-3", "P-4", "P-5", "P-6"]))
    assert wait_until(lambda: nav.current is not None and nav.v > 0.0, 5.0)
    side.say(True)
    assert probe.result(handle, 1.0).result.reason == MoveTo.Result.REASON_ESTOP
    side.say(False)
    assert wait_until(lambda: probe.last_state().state == RobotState.STATE_IDLE, 2.0)
    assert nav.current is not None
    nav.refuse = False
    assert wait_until(lambda: nav.current is None, 1.0)
