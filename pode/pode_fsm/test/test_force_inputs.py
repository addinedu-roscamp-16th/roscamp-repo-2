"""시험용 강제 입력(RQ-F5)의 판단 부분: nav_fail과 ERROR. ROS 없이 돈다."""
import pytest
from pode_fsm.admin import AdminState
from pode_fsm.backup import FAILED
from pode_fsm.core import IDLE, MOVING, CancelNav, Finish, FsmParams
from pode_fsm.nav_goal import CancelNavGoal
from pode_fsm.order_fsm import OrderFsm
from pode_fsm.order_queue import MODE_RETREAT, Seg
from pode_fsm.results import CANCELED, DOCKED, ERROR, ESTOP, NAV_ABORTED, NAV_UNAVAILABLE
from test_estop import HERE, LINE, MOTION, NAV, NAV2, STILL, clear, kinds, later, order, plain

BACK = Seg(1, MODE_RETREAT, "", ((0.3, 0.3, 0.0), (0.1, 0.3, 0.0)), None, "N0")


def robot(nav_fail=0):
    admin = AdminState("pode1", "boot-1")
    admin.set_mode("m", "TEST", 0.0)
    if nav_fail:
        assert admin.force("f", "pode1", "CONDITION", "nav_fail", str(nav_fail), 0.0).accepted
    fsm = OrderFsm(FsmParams(local_yield=False), take_nav_fail=admin.take_nav_fail)
    fsm.tick(0.0, HERE, STILL, clear)
    return fsm, admin


def drives(cmds):
    return any(isinstance(c, MOTION) for c in cmds)


# ---- nav_fail: 새 이동이 출발할 때만 센다 ----
@pytest.mark.parametrize("send", [
    lambda f, g: plain(f, g), lambda f, g: plain(f, g, mode="nav_goal"),
    lambda f, g: order(f, [LINE], g), lambda f, g: order(f, [NAV, NAV2], g)])
def test_nav_fail_ends_the_next_moves_without_driving_then_lets_one_through(send):
    fsm, admin = robot(2)
    for i in range(2):
        assert send(fsm, f"g{i}") == [Finish(f"g{i}", False, NAV_ABORTED)]
        assert fsm.state() == IDLE and not fsm.has_goal()
    assert admin.forced == []
    assert drives(send(fsm, "g2")) and fsm.state() == MOVING


def test_nav_fail_stops_and_cancels_the_move_it_replaces():
    fsm, admin = robot()
    order(fsm, [NAV, NAV2], "old")
    admin.force("f", "pode1", "CONDITION", "nav_fail", "1", 0.0)
    cmds = plain(fsm, "new", now=1.0)
    assert Finish("old", False, CANCELED) in cmds and Finish("new", False, NAV_ABORTED) in cmds
    assert CancelNavGoal in kinds(cmds) and not drives(cmds)
    assert later(fsm) == []


def test_an_order_update_a_dock_and_a_retreat_do_not_use_up_nav_fail():
    fsm, admin = robot()
    order(fsm, [NAV], "o1", horizon=[NAV2])
    admin.force("f", "pode1", "CONDITION", "nav_fail", "1", 0.0)
    cmds = order(fsm, [NAV2], "o2", now=0.5, update=1, stitch="N1")
    assert not any(isinstance(c, Finish) and c.reason == NAV_ABORTED for c in cmds)
    fsm.dock("d", 1.0, "WORK")
    fsm.retreat("r", 1.1, 0.1, 0.05, pose=HERE)
    fsm.cancel("r", 1.2)
    assert admin.forced_values == {"nav_fail": "1"}
    assert order(fsm, [NAV], "o3", now=2.0)[-1] == Finish("o3", False, NAV_ABORTED)
    assert admin.forced == []


def test_an_order_without_a_move_segment_does_not_use_up_nav_fail():
    fsm, admin = robot(1)
    order(fsm, [BACK], "o")
    assert admin.forced_values == {"nav_fail": "1"}


def test_a_move_that_could_not_start_anyway_does_not_use_up_nav_fail():
    admin = robot(1)[1]
    fsm = OrderFsm(FsmParams(local_yield=False), take_nav_fail=admin.take_nav_fail)
    fsm.set_nav_ready(False)
    fsm.tick(0.0, HERE, STILL, clear)
    assert plain(fsm)[-1].reason == NAV_UNAVAILABLE
    assert order(fsm, [LINE])[-1].reason == NAV_UNAVAILABLE
    assert admin.forced_values == {"nav_fail": "1"}


# ---- ERROR: 멈추고 ERROR로 알린다. 지우면 쉼 상태다 ----
@pytest.mark.parametrize("send, cancel", [
    (lambda f: plain(f), CancelNav), (lambda f: order(f, [NAV, NAV2], "g"), CancelNavGoal)])
def test_a_fault_stops_the_move_and_clearing_it_is_idle(send, cancel):
    fsm, _ = robot()
    send(fsm)
    cmds = fsm.fault(True, 1.0)
    assert [c for c in cmds if isinstance(c, Finish)] == [Finish("g", False, NAV_ABORTED)]
    assert cancel in kinds(cmds) and not drives(cmds)
    assert fsm.state() == ERROR and fsm.fault(True, 1.1) == []
    assert later(fsm) == []
    assert fsm.fault(False, 21.0) == [] and fsm.state() == IDLE
    plain(fsm, "again", now=21.0)
    assert fsm.state() == MOVING


def test_goals_during_a_fault_fail_at_once():
    fsm, admin = robot(1)
    fsm.fault(True, 0.0)
    assert plain(fsm, "m") == [Finish("m", False, NAV_ABORTED)]
    assert order(fsm, [LINE], "o") == [Finish("o", False, NAV_ABORTED)]
    assert fsm.retreat("r", 0.0, 0.1, 0.05, pose=HERE) == [Finish("r", False, FAILED)]
    assert fsm.dock_wait("d", 0.0, "WORK") == [Finish("d", False, NAV_ABORTED)]
    assert admin.forced_values == {"nav_fail": "1"}, "a robot in ERROR starts no move"


def test_a_docked_robot_is_docked_again_after_the_fault():
    fsm, _ = robot()
    fsm.dock_wait("d", 0.0, "WORK")
    fsm.dock_done("d")
    fsm.fault(True, 1.0)
    assert fsm.state() == ERROR
    fsm.fault(False, 2.0)
    assert fsm.state() == DOCKED


def test_an_estop_shows_before_the_fault_and_the_error_comes_back_after_it():
    fsm, _ = robot()
    fsm.fault(True, 0.0)
    fsm.estop(True, 1.0)
    assert fsm.state() == ESTOP
    assert plain(fsm, "m") == [Finish("m", False, ESTOP)]
    fsm.estop(False, 2.0)
    assert fsm.state() == ERROR
