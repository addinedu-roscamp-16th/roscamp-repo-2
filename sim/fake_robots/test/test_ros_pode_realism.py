"""가짜 Pode를 실물에 가깝게: 끝 노드 앞에서 넘어가기, 끝에서 제자리 돌기, 시뮬 시간 진행 소식.

넘김 거리와 회전 각속도는 관제 파일(fleet_params.yaml의 nav_pass_m, nav_turn_rps)에서 읽는다.
"""
import math
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from conftest import wait_until  # noqa: E402
from fake_robots.common import load_fleet_params  # noqa: E402
from fleet_interfaces.action import MoveTo  # noqa: E402
from fleet_interfaces.msg import Segment  # noqa: E402
from geometry_msgs.msg import Pose2D, PoseStamped  # noqa: E402
from test_ros_pode import (  # noqa: E402
    FAST_CLOCK,
    MOVE_MARGIN,
    SITE,
    START_S,
    TOP,
    move_wait,
    path_m,
    result_of,
    start,
    watch_truth,
)

PARAMS = load_fleet_params()
PASS_M = PARAMS["nav_pass_m"]
TURN_RPS = PARAMS["nav_turn_rps"]
ROBOT = {"pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0, "stop_error_m": 0.0}}
NODES = {1: "N_W", 2: "N_E"}
SLOW_CLOCK = 0.25  # 소식 주기 시험의 시뮬 시계 배율


def turn_wait(rad):
    """제자리 회전을 기다릴 실제 초(이동 대기와 같은 여유와 시계 배율)."""
    return rad / TURN_RPS * MOVE_MARGIN / FAST_CLOCK


def nav_seg(seq, yaw=0.0):
    x, y = SITE.node_pose(NODES[seq])
    msg = Segment(seq_id=seq, mode=Segment.MODE_NAV_GOAL, end_node_id=NODES[seq])
    msg.target_pose = PoseStamped()
    msg.target_pose.header.frame_id = "map"
    msg.target_pose.pose.position.x, msg.target_pose.pose.position.y = x, y
    msg.target_pose.pose.orientation.z = math.sin(yaw / 2)
    msg.target_pose.pose.orientation.w = math.cos(yaw / 2)
    return msg


def nav_order(p, segs):
    goal = MoveTo.Goal(order_id="pode1-1", base=segs)
    goal.target_id = segs[-1].end_node_id
    fut = p.move.send_goal_async(goal)
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    return fut.result()


def watch_truth_yaw(p):
    from fake_robots.common import TRUTH_TOPIC
    from fleet_core.common.contract import to_ros_qos
    from fleet_interfaces.msg import RobotState
    from test_ros_pode import CONTRACT_OBJ
    seen = []  # (로봇이 잰 시각, x, y, 방향). 시각은 시뮬 초라 받는 쪽이 밀려도 그대로다
    p.node.create_subscription(
        RobotState, TRUTH_TOPIC.format(robot="pode1"),
        lambda m: seen.append((m.stamp.sec + m.stamp.nanosec / 1e9, m.pose.x, m.pose.y,
                               m.pose.theta)),
        to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    return seen


def test_a_nav_goal_segment_with_the_next_one_held_passes_its_end_early(harness, tmp_path):
    """pode_fsm order_fsm._passes: 다음 조각을 이미 받았으면 끝 노드 nav_pass_m 앞에서 넘어간다."""
    p = start(harness, tmp_path, clock=FAST_CLOCK, robots=ROBOT)
    assert wait_until(lambda: p.states, 5.0)
    truth = watch_truth(p)
    handle = nav_order(p, [nav_seg(1), nav_seg(2)])
    res = result_of(handle, move_wait(path_m("P-1", "N_W", "N_E"), clock=FAST_CLOCK)).result
    assert (res.success, res.last_done_seq_id) == (True, 2)
    nearest = min(math.dist((x, y), SITE.node_pose("N_W")) for _, x, y in truth)
    assert 0.5 * PASS_M < nearest <= PASS_M + 0.01, "it went to the end node itself"


def test_the_last_nav_goal_segment_goes_to_its_end_and_turns_there(harness, tmp_path):
    """다음 조각이 없으면 끝 노드까지 가서 제자리에서 nav_turn_rps로 끝 방향으로 돈다."""
    p = start(harness, tmp_path, clock=FAST_CLOCK, robots=ROBOT)
    assert wait_until(lambda: p.states, 5.0)
    seen = watch_truth_yaw(p)
    end = SITE.node_pose("N_W")
    handle = nav_order(p, [nav_seg(1, yaw=math.pi)])
    wait = move_wait(path_m("P-1", "N_W"), clock=FAST_CLOCK) + turn_wait(math.pi)
    deadline = time.monotonic() + wait
    res = result_of(handle, wait).result
    assert res.success is True

    def facing(yaw):
        return abs(math.remainder(yaw - math.pi, math.tau)) < 1e-6
    # 결과보다 늦게 닿는 진실 자세가 있다. 같은 기한 안에서 기다린다
    assert wait_until(lambda: facing(seen[-1][3]), max(deadline - time.monotonic(), 0.0))
    at_end = [(w, yaw) for w, x, y, yaw in seen if math.dist((x, y), end) < 1e-6]
    assert at_end and facing(at_end[-1][1])
    approach = math.atan2(end[1] - SITE.node_pose("P-1")[1], end[0] - SITE.node_pose("P-1")[0])
    turn_s = abs(math.remainder(math.pi - approach, math.tau)) / TURN_RPS
    # 돈 시간은 로봇이 잰 시각(시뮬 stamp)으로 본다. 위 한계는 끝에 선 첫 표본부터 다 돌기 전
    # 마지막 표본까지(안쪽), 아래 한계는 끝에 닿기 전 마지막 표본부터 다 돈 첫 표본까지(바깥쪽)
    arrived, arrived_yaw = max((w, yaw) for w, x, y, yaw in seen if w < at_end[0][0])
    # 도는 중 표본이 없으면(받는 쪽이 밀려 건너뜀) 안쪽은 0이다.
    # 한꺼번에 돌았는지는 아래 속도로 본다
    turning = [w for w, yaw in at_end if not facing(yaw)]
    inner = turning[-1] - at_end[0][0] if turning else 0.0
    outer = next(w for w, yaw in at_end if facing(yaw)) - arrived
    assert inner <= turn_s + 0.6 and outer >= turn_s - 0.6, \
        f"it did not turn at nav_turn_rps: {inner:.2f} .. {outer:.2f} vs {turn_s:.2f}"
    # 한꺼번에 돌지 않는다: 끝에 닿은 뒤 지난 시간 동안 nav_turn_rps로 돌 수 있는 만큼만 돌았다
    for w, yaw in at_end:
        turned = abs(math.remainder(yaw - arrived_yaw, math.tau))
        assert turned <= TURN_RPS * (w - arrived) + 1e-3, "it turned at once"


def test_a_nav_goal_move_turns_to_its_target_heading(harness, tmp_path):
    p = start(harness, tmp_path, clock=FAST_CLOCK, robots=ROBOT)
    assert wait_until(lambda: p.states, 5.0)
    seen = watch_truth_yaw(p)
    x, y = SITE.node_pose("N_W")
    msg = MoveTo.Goal(target_id="N_W", target_pose=Pose2D(x=x, y=y, theta=-2.0),
                      mode=MoveTo.Goal.MODE_NAV_GOAL)
    fut = p.move.send_goal_async(msg)
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    wait = move_wait(path_m("P-1", "N_W"), clock=FAST_CLOCK) + turn_wait(math.pi)
    assert result_of(fut.result(), wait).result.success is True
    assert wait_until(lambda: abs(math.remainder(seen[-1][3] + 2.0, math.tau)) < 1e-6, 2.0)


def test_progress_feedback_runs_on_sim_time(harness, tmp_path):
    """FEEDBACK_PERIOD_S는 시뮬 초다. 시계를 4분의 1로 늦추면 소식도 실제 초로 4배 드물게 온다.

    느린 시계로 보는 까닭: 부하는 소식을 줄이기만 한다. 빠른 시계에서 '충분히 잦다'를 보면 부하로
    틀리고, 느린 시계에서 '시뮬 주기보다 잦지 않다'를 보면 부하로 틀리지 않는다. 실제 초로 돌았다면
    소식이 시뮬 0.05 s마다 온다. 소식 사이 시뮬 시간은 남은 거리가 준 만큼 ÷ 속도로 잰다.
    """
    from fake_robots.fake_pode_node import CONTROL_RATE_HZ
    from fake_robots.pode_goals import FEEDBACK_PERIOD_S
    p = start(harness, tmp_path, clock=SLOW_CLOCK, robots=ROBOT)
    assert wait_until(lambda: p.states, 5.0)
    p.goal("P-3")

    def gaps():
        d = [f.feedback.distance_remaining for f in p.feedback]
        return [(a - b) / TOP for a, b in zip(d, d[1:], strict=False) if a - b > 1e-6]
    assert wait_until(lambda: len(gaps()) >= 5, 6 * FEEDBACK_PERIOD_S / SLOW_CLOCK + START_S)
    seen = sorted(gaps())
    # 거리는 틱(시뮬 1/CONTROL_RATE_HZ s)마다 바뀐다. 그 몫만큼 짧게 보일 수 있다
    assert seen[len(seen) // 2] >= FEEDBACK_PERIOD_S - 1.0 / CONTROL_RATE_HZ - 1e-6, seen
    per_sim_s = len(seen) / sum(seen)
    assert per_sim_s >= 0.6 / FEEDBACK_PERIOD_S, per_sim_s


def test_a_segment_heading_reads_the_full_quaternion():
    """실물 quaternion_yaw와 같다: x, y 성분이 있어도 yaw만 꺼낸다."""
    from fake_robots.pode_order import segment
    roll, pitch, yaw = 0.3, 0.2, 1.0
    cr, sr = math.cos(roll / 2), math.sin(roll / 2)
    cp, sp = math.cos(pitch / 2), math.sin(pitch / 2)
    cy, sy = math.cos(yaw / 2), math.sin(yaw / 2)
    msg = nav_seg(1)
    q = msg.target_pose.pose.orientation
    q.w, q.x = cr * cp * cy + sr * sp * sy, sr * cp * cy - cr * sp * sy
    q.y, q.z = cr * sp * cy + sr * cp * sy, cr * cp * sy - sr * sp * cy
    assert segment(msg).yaw == pytest.approx(yaw)


def test_the_pass_rule_measures_from_the_reported_pose():
    """실물은 넘김과 다음 path의 연결 검사를 둘 다 보고 자세로 잰다(drift가 들어간 자리)."""
    from types import SimpleNamespace

    from fake_robots.motion import Motion
    from fake_robots.pode_order import FOLLOW_PATH, NAV_GOAL, PodeOrder, Seg
    end = Seg(1, NAV_GOAL, "a", (), 1.0, 0.0)
    # 진짜 자리(0.9, 0)는 다음 path에서 0.141 m, 보고 자리(0.9, 0.05)는 0.180 m(허용 0.15).
    # 끝 노드까지는 둘 다 넘김 거리 안이다
    nxt = Seg(2, FOLLOW_PATH, "b", ((1.0, -0.1), (2.0, -0.1)), 2.0, -0.1)
    goal = SimpleNamespace(seg_mode=NAV_GOAL, seg=end, order=SimpleNamespace(queue=[nxt]))

    def node(drift):
        return SimpleNamespace(_motion=Motion(0.9, 0.0, yaw=0.0), _pass_m=0.15,
                               _connect_tolerance=0.15,
                               _faults=SimpleNamespace(drift=lambda t: drift))
    assert PodeOrder._passes(node(0.0), goal, 0.0) is True
    assert PodeOrder._passes(node(0.05), goal, 0.0) is False, "the next path would be refused"


def test_feedback_is_due_again_after_the_sim_clock_goes_back():
    from fake_robots.pode_goals import FEEDBACK_PERIOD_S, feedback_due
    assert feedback_due(10.0, 9.75) and FEEDBACK_PERIOD_S < 0.25
    assert not feedback_due(10.0, 9.9)
    assert feedback_due(0.5, 100.0), "a rewound clock would stop feedback for 100 s"
