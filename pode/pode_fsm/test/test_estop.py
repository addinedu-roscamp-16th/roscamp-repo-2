"""비상정지(RQ-F10, contract 1.10)의 판단 부분. ROS 없이 돈다."""
import pytest
from pode_fsm.admin import (
    ESTOP,
    FORCE_CLEAR,
    FORCE_CONDITION,
    FORCE_STATE,
    MODE_MISMATCH,
    NOT_TEST_MODE,
    UNKNOWN_TARGET,
    AdminState,
)
from pode_fsm.backup import BackUp, CancelBackUp
from pode_fsm.core import (
    DOCKED,
    IDLE,
    MOVING,
    RECOVERING,
    CancelNav,
    Finish,
    FsmParams,
    SendPath,
)
from pode_fsm.nav_goal import CancelNavGoal, SendNavGoal
from pode_fsm.order_fsm import OrderFsm
from pode_fsm.order_queue import MODE_FOLLOW_PATH, MODE_NAV_GOAL, OrderGoal, Seg

HERE = (0.3, 0.3, 0.0)
STILL = (0.0, 0.0)
MOTION = (SendPath, SendNavGoal, BackUp)
LINE = Seg(1, MODE_FOLLOW_PATH, "FollowPath", ((0.3, 0.3, 0.0), (0.8, 0.3, 0.0)), None, "N1")
NAV = Seg(1, MODE_NAV_GOAL, "", (), (1.3, 0.3, 0.0), "N1")
NAV2 = Seg(2, MODE_NAV_GOAL, "", (), (1.8, 0.3, 0.0), "N2")


def clear(_points):
    return False


def wall(_points):
    return True


def ready(**params):
    params.setdefault("local_yield", False)
    fsm = OrderFsm(FsmParams(**params))
    fsm.tick(0.0, HERE, STILL, clear)
    return fsm


def plain(fsm, gid="g", now=0.0, mode=""):
    return fsm.move(gid, now, "P-5", (0.8, 0.3, 0.0), [(0.3, 0.3), (0.8, 0.3)], HERE, mode=mode)


def order(fsm, base, gid="o", now=0.0, horizon=(), update=0, stitch=""):
    return fsm.move(gid, now, "", (0.0, 0.0, 0.0), [], HERE,
                    order=OrderGoal("o1", update, stitch, tuple(base), tuple(horizon)))


def kinds(cmds):
    return [type(c) for c in cmds]


def later(fsm, start=1.1, until=20.0):
    """한참 tick을 돌려 나온 움직임 명령."""
    out, t = [], start
    while t < until:
        fsm.heartbeat(t)
        out += [c for c in fsm.tick(t, HERE, STILL, clear) if isinstance(c, MOTION)]
        t += 0.1
    return out


# ---- 하던 일을 멈추고 ESTOP으로 끝낸다 ----
def test_estop_stops_a_follow_path_move():
    fsm = ready()
    plain(fsm)
    cmds = fsm.estop(True, 1.0)
    assert CancelNav in kinds(cmds) and Finish("g", False, ESTOP) in cmds
    assert fsm.state() == ESTOP and not fsm.has_goal()


def test_estop_stops_a_nav_goal_move():
    fsm = ready()
    plain(fsm, mode="nav_goal")
    cmds = fsm.estop(True, 1.0)
    assert CancelNavGoal in kinds(cmds) and Finish("g", False, ESTOP) in cmds


@pytest.mark.parametrize("base, cancel", [([LINE], CancelNav), ([NAV, NAV2], CancelNavGoal)])
def test_estop_ends_the_order_and_never_starts_the_next_segment(base, cancel):
    fsm = ready()
    order(fsm, base)
    cmds = fsm.estop(True, 1.0)
    assert cancel in kinds(cmds)
    assert [c for c in cmds if isinstance(c, Finish)] == [Finish("o", False, ESTOP)]
    assert fsm.order_view() == ([], []) and not fsm.has_goal()
    assert later(fsm) == []


def test_estop_ends_an_order_waiting_at_the_end_of_base():
    fsm = ready()
    order(fsm, [], horizon=[NAV])
    assert fsm.state() == MOVING
    assert Finish("o", False, ESTOP) in fsm.estop(True, 1.0)


def test_estop_keeps_its_reason_for_a_retreat():
    fsm = ready()
    fsm.retreat("r", 0.0, 0.1, 0.05, pose=HERE)
    fsm.tick(0.1, HERE, STILL, clear)
    cmds = fsm.estop(True, 1.0)
    assert CancelBackUp in kinds(cmds) and Finish("r", False, ESTOP) in cmds


def test_estop_without_an_order_or_a_goal_only_changes_the_state():
    fsm = ready()
    assert fsm.estop(True, 1.0) == []
    assert fsm.state() == ESTOP


def test_estop_drops_a_running_self_recovery():
    fsm = ready()
    plain(fsm)
    there = (0.62, 0.3, 0.0)  # 경로를 0.32 m 간 자리. 후진할 거리가 있어야 복구를 시작한다
    backups, t = [], 1.0
    for t in (1.0, 2.05):
        fsm.heartbeat(t)
        backups = [c for c in fsm.tick(t, there, STILL, wall) if isinstance(c, BackUp)]
    assert backups and fsm.state() == RECOVERING
    assert CancelBackUp in kinds(fsm.estop(True, t))
    assert fsm.backup_result(backups[0].seq, "canceled", t + 0.1, HERE) == []
    assert later(fsm, t + 0.2) == []
    fsm.estop(False, 20.0)
    assert fsm.state() == IDLE
    assert later(fsm, 20.1, 25.0) == []


def test_a_late_nav_result_after_the_estop_starts_nothing():
    fsm = ready()
    [send] = [c for c in order(fsm, [LINE, NAV2]) if isinstance(c, SendPath)]
    fsm.estop(True, 1.0)
    cmds = fsm.nav_result(send.seq, "succeeded", 1.1, (0.8, 0.3, 0.0), clear)
    assert not [c for c in cmds if isinstance(c, (*MOTION, Finish))]


# ---- 비상정지 중(값 모름 포함) 받은 목표 ----
@pytest.mark.parametrize("send", [
    plain,
    lambda f: plain(f, mode="nav_goal"),
    lambda f: order(f, [NAV], gid="g"),
    lambda f: order(f, [NAV], gid="g", update=1, stitch="N1"),
    lambda f: f.retreat("g", 0.0, 0.1, 0.05, pose=HERE),
    lambda f: f.dock("g", 0.0, "WORK"),
    lambda f: f.dock_wait("g", 0.0, "WORK"),
])
def test_goals_during_an_estop_end_at_once_with_estop(send):
    fsm = ready()
    fsm.estop(True, 0.0)
    assert send(fsm) == [Finish("g", False, ESTOP)]
    assert not fsm.has_goal() and fsm.state() == ESTOP


def test_goals_end_with_estop_before_nav2_is_ready_and_before_a_pose():
    fsm = OrderFsm(FsmParams())
    fsm.set_nav_ready(False)
    fsm.estop(True, 0.0)
    assert fsm.state() == ESTOP
    assert plain(fsm) == [Finish("g", False, ESTOP)]


# ---- 해제 ----
def test_release_after_moving_is_idle_and_resumes_nothing():
    fsm = ready()
    order(fsm, [NAV, NAV2])
    fsm.estop(True, 1.0)
    assert fsm.estop(False, 2.0) == []
    assert fsm.state() == IDLE and not fsm.has_goal()
    assert later(fsm, 2.1) == []


def test_release_of_a_docked_robot_is_docked():
    fsm = ready()
    fsm.dock_wait("d", 0.0, "WORK")
    fsm.dock_done("d")
    fsm.estop(True, 1.0)
    assert fsm.state() == ESTOP
    fsm.estop(False, 2.0)
    assert fsm.state() == DOCKED


def test_release_of_a_robot_stopped_while_docking_is_idle():
    fsm = ready()
    fsm.dock_wait("d", 0.0, "WORK")
    assert Finish("d", False, ESTOP) in fsm.estop(True, 1.0)
    assert fsm.dock_done("d") == []
    fsm.estop(False, 2.0)
    assert fsm.state() == IDLE


def test_the_same_value_again_changes_nothing():
    fsm = ready()
    plain(fsm)
    assert fsm.estop(False, 0.5) == [] and fsm.state() == MOVING
    fsm.estop(True, 1.0)
    assert fsm.estop(True, 1.1) == [] and fsm.state() == ESTOP
    fsm.estop(False, 2.0)
    plain(fsm, "h", 2.1)
    assert fsm.estop(False, 2.2) == [] and fsm.is_running("h")


# ---- AdminState ----
def admin_in_test(**kwargs):
    a = AdminState("pode1", "boot", **kwargs)
    a.set_mode("m", "TEST", 0.0)
    return a


def test_without_estop_required_the_admin_never_counts_as_stopped():
    assert AdminState("pode1", "boot").estopped is False


def test_an_unknown_value_counts_as_stopped_until_a_release_arrives():
    a = admin_in_test(estop_required=True)
    assert a.estop is None and a.estopped
    assert a.force("f", "pode1", FORCE_STATE, "ERROR", "x", 0.0).reason == ESTOP
    assert a.set_estop(False) is True
    assert not a.estopped


def test_estop_clears_forced_values_and_they_do_not_come_back():
    a = admin_in_test()
    a.force("f", "pode1", FORCE_CONDITION, "nav_fail", "2", 0.0)
    assert a.set_estop(True) is True
    assert a.forced == []
    a.set_estop(False)
    assert a.forced == []


def test_the_same_estop_value_is_not_a_change():
    a = admin_in_test()
    assert a.set_estop(False) is False
    a.set_estop(True)
    assert a.set_estop(True) is False


def test_force_clear_and_charge_end_are_refused_during_an_estop():
    a = admin_in_test()
    a.set_estop(True)
    assert a.force("f1", "pode1", FORCE_STATE, "ERROR", "x", 0.0).reason == ESTOP
    assert a.force("f2", "pode1", FORCE_CLEAR, "", "", 0.0).reason == ESTOP
    assert a.charge_end("c", "pode1", 90.0, 0.0).reason == ESTOP


def test_estop_is_checked_after_the_target_and_before_the_mode():
    a = AdminState("pode1", "boot", estop_required=True)
    assert a.force("f1", "pode2", FORCE_CLEAR, "", "", 0.0).reason == UNKNOWN_TARGET
    assert a.force("f2", "pode1", FORCE_CLEAR, "", "", 0.0).reason == ESTOP
    assert a.charge_end("c1", "pode2", 90.0, 0.0).reason == UNKNOWN_TARGET
    assert a.charge_end("c2", "pode1", 90.0, 0.0).reason == ESTOP
    a.set_estop(False)
    assert a.force("f3", "pode1", FORCE_CLEAR, "", "", 0.0).reason == NOT_TEST_MODE


def test_mode_and_lock_are_accepted_during_an_estop():
    a = AdminState("pode1", "boot", estop_required=True)
    assert a.set_mode("m", "TEST", 0.0).accepted
    assert a.set_mode("m2", "X", 0.0).reason == MODE_MISMATCH
    assert a.set_lock("l", "pode1", False, True, 0.0).accepted
    assert a.lock is False


def test_an_error_from_before_the_estop_stays_until_it_is_cleared():
    a = admin_in_test()
    a.force("f", "pode1", FORCE_STATE, "ERROR", "wheel", 0.0)
    assert a.error == "wheel"
    a.set_estop(True)
    a.set_estop(False)
    assert a.forced == [] and a.error == "wheel"
    a.force("c", "pode1", FORCE_CLEAR, "ERROR", "", 1.0)
    assert a.error is None

