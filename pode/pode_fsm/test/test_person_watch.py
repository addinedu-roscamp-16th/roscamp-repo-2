"""비전 연결(vision_link): 사람 앞에서 기다리고 이어 간다. ROS 없이 돌고 시각은 초로 준다."""
import math
from types import SimpleNamespace as NS

import pytest
from pode_fsm.core import BLOCKED, MOVING, CancelNav, Finish, FsmParams, PodeFsm, SendPath
from pode_fsm.geometry import Polyline
from pode_fsm.nav_goal import MODE_NAV_GOAL, CancelNavGoal, SendNavGoal
from pode_fsm.order_fsm import OrderFsm
from pode_fsm.order_queue import MODE_FOLLOW_PATH, OrderGoal, Seg
from pode_fsm.person_watch import PersonParams, Seen, along_on
from pode_fsm.vision_msg import read, to_map

NORTH = math.pi / 2
START, END = (0.35, 1.55), (0.35, 2.85)
POSE = (0.35, 1.60, NORTH)
AT = (0.35, 2.10)  # 로봇 중심에서 길을 따라 0.50
STILL, DRIVING = (0.0, 0.0), (0.12, 0.0)
LEGS = ["", MODE_NAV_GOAL]
STAY = {"local_yield": False}  # 자세를 움직이지 않는 시험: 정체 감시가 끼어들지 않게


def clear(_points):
    return False


def lidar_at(x, y, r=0.08):
    return lambda points: any(math.dist(p, (x, y)) <= r for p in points)


def seen(kind="person", x=AT[0], y=AT[1]):
    return [Seen(kind, x, y)]


def make(cls=PodeFsm, enabled=True, fsm=None, **person):
    f = cls(FsmParams(**{"heartbeat_timeout_s": 0.0, **(fsm or {})}),
            person=PersonParams(enabled=enabled, **person))
    f.tick(0.0, POSE, STILL, clear)
    return f


def go(fsm, mode="", path=(START, END)):
    cmds = fsm.move("g", 0.0, "T", (*END, NORTH), list(path), POSE, mode=mode)
    if mode:
        fsm.nav_path(list(path))
    return cmds


def sent(cmds):
    return [c for c in cmds if isinstance(c, (SendPath, SendNavGoal))]


def canceled(fsm, seq, t, mode):
    """멈춘 Nav2 동작의 취소 결과."""
    if mode:
        return fsm.nav_goal_result(seq, "canceled", t, POSE)
    return fsm.nav_result(seq, "canceled", t, POSE, clear)


def run(fsm, t0, t1, items=None, obstacle=clear, speed=STILL):
    """t0~t1을 0.05 s마다 돈다. items가 None이면 검출을 넣지 않는다(끊김)."""
    out, n = [], round((t1 - t0) / 0.05)
    for i in range(n + 1):
        t = t0 + i * 0.05
        if items is not None:
            fsm.see(t, items)
        out += fsm.tick(t, POSE, speed, obstacle)
    return out


def held(mode="", kind="person", **kw):
    """1.0 s에 길 위 상대를 보고 선 상태."""
    fsm = make(**kw)
    seq = sent(go(fsm, mode))[-1].seq
    fsm.see(1.0, seen(kind))
    cmds = fsm.tick(1.0, POSE, DRIVING, clear)
    assert [type(c) for c in cmds if isinstance(c, (CancelNav, CancelNavGoal))]
    assert canceled(fsm, seq, 1.05, mode) == []
    return fsm


# ---- 서기 ----
@pytest.mark.parametrize("mode", LEGS)
def test_it_stops_and_waits_for_a_person_on_the_way(mode):
    fsm = held(mode)
    assert fsm.state() == BLOCKED and fsm.has_goal()
    assert fsm.person_obstacle() == (*AT, "person")
    assert not sent(run(fsm, 1.1, 3.9, seen()))


@pytest.mark.parametrize("mode", LEGS)
def test_a_robot_on_the_way_does_not_prolong_the_wait_for_a_person(mode):
    """사람 앞에서 기다리는 중에 길 앞쪽에 로봇이 함께 보여도, 사람이 비키면 이어 가고 다시 서지 않는다."""
    fsm, robot = held(mode, fsm=STAY), seen("robot", y=AT[1] + 0.35)
    assert not sent(run(fsm, 1.1, 2.0, seen() + robot))
    assert fsm.person_obstacle() == (*AT, "person")
    assert len(sent(run(fsm, 2.05, 2.7, robot))) == 1
    assert not run(fsm, 2.75, 4.0, robot, speed=DRIVING)
    assert fsm.state() == MOVING and fsm.person_obstacle() is None


@pytest.mark.parametrize("mode", LEGS)
@pytest.mark.parametrize("items", [
    seen("robot"),  # 다른 로봇은 관제 구역 잠금과 다른 로봇 층이 다룬다
    seen("object"), seen("unknown"), [],
    seen(y=POSE[1] + 0.70),  # 0.65 m 밖
    seen(x=AT[0] + 0.30),  # 길 옆
    seen(y=POSE[1] - 0.30)])  # 지나온 쪽
def test_it_drives_on_for_anything_else(mode, items):
    fsm = make(fsm=STAY)
    go(fsm, mode)
    assert not run(fsm, 0.5, 3.0, items, speed=DRIVING)
    assert fsm.state() == MOVING and fsm.person_obstacle() is None


def test_the_stop_distance_is_measured_on_the_full_nav2_path():
    """관제에 알리려고 줄인 길(2 cm)로 재면 모서리가 깎여 5 cm까지 일찍 선다."""
    raw = [(0.5294, 2.3556), (1.1649, 2.1970), (1.2078, 2.1970), (1.4648, 2.2037), (2.35, 2.4)]
    line, at, yaw = Polyline(raw), (1.225, 2.395), -0.245
    fsm = make(fsm=STAY)
    fsm.move("g", 0.0, "T", (2.35, 2.4, 0.0), [], (*raw[0], yaw), mode=MODE_NAV_GOAL)
    fsm.nav_path(raw)
    s, t = 0.0, 0.5
    while fsm.state() != BLOCKED:
        fsm.see(t, seen(x=at[0], y=at[1]))
        fsm.tick(t, (*line.point_at(s), yaw), DRIVING, clear)
        s, t = s + 0.006, t + 0.05
    assert line.project(at)[0] - s == pytest.approx(0.65, abs=0.015)


def test_off_ignores_a_person():
    fsm = make(enabled=False)
    go(fsm)
    assert not run(fsm, 0.5, 3.0, seen(), speed=DRIVING)
    assert fsm.state() == MOVING and fsm.seen_kind(3.0, AT) == "unknown"


def test_without_a_nav2_path_a_nav_goal_is_not_judged():
    fsm = make(fsm=STAY)
    fsm.move("g", 0.0, "T", (*END, NORTH), [], POSE, mode=MODE_NAV_GOAL)
    assert not run(fsm, 0.5, 1.0, seen(), speed=DRIVING)
    fsm.nav_path([START, (1.5, 2.0)])  # 다른 목표의 길
    assert not run(fsm, 1.0, 1.5, seen(), speed=DRIVING)
    fsm.nav_path([START, END])
    assert run(fsm, 1.5, 1.6, seen(), speed=DRIVING)


# ---- 비키면 이어 간다 ----
@pytest.mark.parametrize("mode", LEGS)
def test_it_goes_on_after_the_person_leaves(mode):
    fsm = held(mode)
    run(fsm, 1.1, 2.0, seen())
    assert not sent(run(fsm, 2.05, 2.45, seen(x=AT[0] + 0.5)))  # 0.5 s는 더 본다
    cmds = run(fsm, 2.5, 2.6, seen(x=AT[0] + 0.5))
    assert len(sent(cmds)) == 1 and fsm.state() == MOVING
    assert not any(isinstance(c, Finish) for c in cmds)


def test_a_nav_goal_waits_until_the_straight_way_is_free_too():
    """Nav2 길은 상대를 비켜 휘어 있다: 그 길에서만 벗어나면 다시 짠 길 위에 또 있다."""
    bent = [(0.35, 1.55), (0.10, 2.0), (0.10, 2.2), END]
    fsm = make()
    seq = sent(go(fsm, MODE_NAV_GOAL, path=bent))[-1].seq
    fsm.see(1.0, seen(x=0.30))
    assert fsm.tick(1.0, POSE, DRIVING, clear)
    canceled(fsm, seq, 1.05, MODE_NAV_GOAL)
    run(fsm, 1.1, 2.5, seen(x=0.55))  # 휜 길에서 0.45, 곧은 줄에서 0.20
    assert fsm.state() == BLOCKED
    assert len(sent(run(fsm, 2.55, 3.1, seen(x=0.70)))) == 1


def test_one_just_past_the_stop_distance_is_still_in_the_way_while_waiting():
    """서는 거리 경계에서 섰다 갔다 하지 않게, 서 있는 동안은 조금 더 멀리까지 본다."""
    fsm = held()
    assert not sent(run(fsm, 1.1, 2.0, seen(y=POSE[1] + 0.70)))
    assert len(sent(run(fsm, 2.05, 2.7, seen(y=POSE[1] + 0.80)))) == 1


def test_it_does_not_send_again_before_the_old_motion_ends():
    fsm = make()
    seq = sent(go(fsm))[-1].seq
    fsm.see(1.0, seen())
    fsm.tick(1.0, POSE, DRIVING, clear)
    assert not sent(run(fsm, 1.05, 2.5, []))  # 비켰지만 취소 결과가 아직 없다
    canceled(fsm, seq, 2.55, "")
    assert len(sent(run(fsm, 2.6, 2.65, []))) == 1


def test_a_person_seen_for_a_moment_as_unknown_is_still_there():
    fsm = held()
    assert not sent(run(fsm, 1.1, 2.5, seen("unknown")))
    assert fsm.state() == BLOCKED


def test_when_lidar_still_sees_something_the_present_flow_takes_over():
    fsm = held()
    cmds = run(fsm, 1.1, 1.8, [], obstacle=lidar_at(0.35, 2.0))
    assert not sent(cmds) and fsm.has_goal()
    assert fsm.take_person_logs()[-1].startswith("VISION_GO why=clear")
    run(fsm, 1.85, 4.0, [], obstacle=lidar_at(0.35, 2.0))
    assert fsm.local_yield_step() == "wait"
    assert len(sent(run(fsm, 4.0, 5.5, []))) == 1


@pytest.mark.parametrize("mode", LEGS)
def test_out_of_the_camera_view_is_not_out_of_the_way(mode):
    """카메라는 앞 62°만 본다: 검출이 사라져도 기다리던 자리에 라이다가 무언가 보면 그대로 선다."""
    fsm = held(mode)
    assert not sent(run(fsm, 1.1, 1.5, seen()))
    assert not sent(run(fsm, 1.55, 3.0, [], obstacle=lidar_at(*AT)))
    assert fsm.state() == BLOCKED
    assert len(sent(run(fsm, 3.05, 3.7, []))) == 1


def test_something_left_at_the_spot_holds_only_up_to_the_limit():
    fsm = held()
    run(fsm, 1.1, 4.2, [], obstacle=lidar_at(*AT))
    assert fsm.take_person_logs()[-1].startswith("VISION_GO why=limit")


# ---- 한도를 넘으면 지금 흐름 ----
@pytest.mark.parametrize("mode", LEGS)
def test_past_the_limit_it_goes_on_and_does_not_stop_for_the_same_one_again(mode):
    fsm = held(mode)
    assert not sent(run(fsm, 1.1, 3.95, seen()))
    cmds = run(fsm, 4.0, 4.05, seen())
    assert len(sent(cmds)) == 1
    assert fsm.take_person_logs()[-1].startswith("VISION_GO why=limit")
    assert not run(fsm, 4.1, 6.0, seen(), speed=DRIVING)
    # 움직여도 같은 상대다
    for i in range(6):
        assert not run(fsm, 6.1 + i / 10, 6.1 + i / 10, seen(y=AT[1] - 0.05 * i), speed=DRIVING)


def test_another_person_gets_a_new_wait():
    fsm = held()
    run(fsm, 1.1, 4.05, seen())
    both = seen() + seen(y=AT[1] - 0.30)
    assert any(isinstance(c, CancelNav) for c in run(fsm, 4.1, 4.2, both, speed=DRIVING))


def test_the_limit_counts_the_time_already_waited_for_the_same_one():
    fsm = held()
    run(fsm, 1.1, 2.0, seen())
    run(fsm, 2.05, 2.6, seen(y=AT[1] + 0.3))  # 0.80 앞으로 갔다
    assert fsm.state() == MOVING
    seq = fsm._seq
    assert run(fsm, 2.65, 2.65, seen(), speed=DRIVING)  # 다시 길 위
    canceled(fsm, seq, 2.7, "")
    run(fsm, 2.75, 3.9, seen())
    assert fsm.state() == BLOCKED
    run(fsm, 3.95, 4.3, seen())
    assert fsm.state() == MOVING  # 처음 1.55 s + 1.45 s


def test_one_not_seen_for_long_is_forgotten():
    fsm = held()
    run(fsm, 1.1, 4.05, seen())
    run(fsm, 4.1, 9.2, [], speed=DRIVING)
    assert any(isinstance(c, CancelNav) for c in run(fsm, 9.3, 9.3, seen(), speed=DRIVING))


# ---- 검출이 끊기면 지금 동작 ----
@pytest.mark.parametrize("mode", LEGS)
def test_a_cut_during_the_wait_goes_back_to_the_present_flow(mode):
    fsm = held(mode)
    run(fsm, 1.1, 1.5, seen())
    assert not sent(run(fsm, 1.55, 2.45))
    assert len(sent(run(fsm, 2.55, 2.6))) == 1
    assert fsm.take_person_logs()[-1].startswith("VISION_GO why=lost")


def test_old_detections_do_not_stop_the_robot():
    fsm = make()
    fsm.see(0.0, seen())
    go(fsm)
    assert not run(fsm, 1.1, 2.0, speed=DRIVING)


# ---- 다른 흐름과의 사이 ----
def test_no_wait_starts_while_the_present_flow_is_recovering():
    fsm = make()
    go(fsm)
    run(fsm, 0.5, 2.0, obstacle=lidar_at(0.35, 1.9))
    assert fsm.local_yield_step() == "wait"
    run(fsm, 2.05, 2.2, seen(), obstacle=lidar_at(0.35, 1.9))
    assert fsm.person_obstacle() is None


@pytest.mark.parametrize("mode", LEGS)
def test_cancel_ends_the_wait(mode):
    fsm = held(mode)
    cmds = fsm.cancel("g", 2.0)
    assert any(isinstance(c, Finish) for c in cmds)
    assert fsm.person_obstacle() is None and not fsm.has_goal()


def test_a_new_goal_ends_the_wait():
    fsm = held()
    assert sent(fsm.move("h", 2.0, "T", (*END, NORTH), [START, END], POSE))
    assert fsm.person_obstacle() is None and fsm.is_running("h")


def test_planner_failures_are_not_counted_while_waiting():
    fsm = held(MODE_NAV_GOAL, fsm={"plan_fail_retry": True})
    for i in range(3):
        assert fsm.plan_result(False, 1.2 + i / 10, POSE, False) == []
    assert fsm.state() == BLOCKED


def test_the_order_layer_stops_at_once_when_contact_is_lost_during_the_wait():
    fsm = held(cls=OrderFsm, fsm={"heartbeat_timeout_s": 1.5, "comm_loss_policy": "base_end"})
    cmds = run(fsm, 1.2, 1.7, seen())
    assert any(isinstance(c, Finish) and not c.success for c in cmds)


# ---- 막은 것의 종류 ----
def test_the_kind_is_taken_from_the_nearest_known_detection():
    fsm = make()
    fsm.see(1.0, [Seen("unknown", 1.0, 1.0), Seen("object", 1.1, 1.0), Seen("robot", 1.5, 1.0)])
    assert fsm.seen_kind(1.1, (1.0, 1.0)) == "object"
    assert fsm.seen_kind(1.1, (1.45, 1.0)) == "robot"
    assert fsm.seen_kind(1.1, (1.0, 1.5)) == "unknown"  # 너무 멀다
    assert fsm.seen_kind(2.1, (1.0, 1.0)) == "unknown"  # 끊김


def test_along_the_path():
    line = Polyline([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)])
    assert along_on(line, 0.5, (1.0, 0.1), 0.12, 0.65) == pytest.approx(0.6)
    assert along_on(line, 0.5, (0.2, 0.0), 0.12, 0.65) is None
    assert along_on(line, 0.5, (1.0, 0.2), 0.12, 0.65) is None


# ---- 팀 메시지 읽기 ----
def det(kind, x=0.5, y=0.0, score=0.9):
    return NS(results=[NS(hypothesis=NS(class_id=kind, score=score))],
              bbox=NS(center=NS(position=NS(x=x, y=y, z=0.0))))


def test_team_classes_are_read():
    msg = NS(detections=[det("person"), det("robot", 0.6), det("object", 0.7),
                         det("unknown", 0.8, score=0.0), det("person", 0.9, score=0.3),
                         det("cart", 0.4), det("person", math.nan), NS(results=[])])
    assert [(d.kind, d.x) for d in read(msg, 0.5)] == [
        ("person", 0.5), ("robot", 0.6), ("object", 0.7), ("unknown", 0.8), ("unknown", 0.9),
        ("unknown", 0.4)]
    assert read(NS(detections=[]), 0.5) == []


@pytest.mark.parametrize("lost", ["camera_lost", "scan_lost"])
def test_a_lost_sensor_is_not_a_detection(lost):
    assert read(NS(detections=[det(lost, 0.0, score=0.0)]), 0.5) is None


def test_detections_are_moved_to_the_map():
    (d,) = to_map([Seen("person", 0.5, 0.1)], (1.0, 2.0, NORTH, None))
    assert (d.kind, d.x, d.y) == ("person", pytest.approx(0.9), pytest.approx(2.5))


def test_waiting_near_the_end_of_a_nav_goal_does_not_start_the_next_part():
    """끝 pass_m 안에서 서 있으면 다음 조각으로 넘기지 않는다. 비킨 뒤에 넘긴다."""
    here, after = (0.35, 2.80, NORTH), (0.35, 3.40)
    fsm = OrderFsm(FsmParams(heartbeat_timeout_s=0.0), person=PersonParams(enabled=True))
    fsm.tick(0.0, here, STILL, clear)
    parts = (Seg(1, MODE_NAV_GOAL, "", (), (*END, NORTH), "N1"),
             Seg(2, MODE_FOLLOW_PATH, "FollowPath", ((*END, NORTH), (*after, NORTH)), None, "N2"))
    [first] = sent(fsm.move("g", 0.5, "", (0.0, 0.0, 0.0), [], (0.35, 2.60, NORTH),
                            order=OrderGoal("o1", 0, "", parts, ())))
    fsm.nav_path([(0.35, 2.60), END])
    fsm.see(1.0, seen(y=2.83))
    fsm.tick(1.0, (0.35, 2.70, NORTH), DRIVING, clear)
    assert fsm.state() == BLOCKED
    fsm.nav_goal_result(first.seq, "canceled", 1.05, here)
    for i in range(20):
        fsm.see(1.1 + i * 0.05, seen(y=2.83))
        assert not sent(fsm.tick(1.1 + i * 0.05, here, STILL, clear))
    assert fsm.state() == BLOCKED and fsm.order_feedback()[0] == 0
    for i in range(30):
        fsm.see(2.1 + i * 0.05, [])
        fsm.tick(2.1 + i * 0.05, here, STILL, clear)
    assert fsm.order_feedback()[0] == 1 and fsm.current_goal() == "N2"
