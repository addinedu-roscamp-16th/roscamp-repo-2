"""실제 액션과 토픽 인터페이스로 FakePode를 시험한다."""
import math
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from action_msgs.msg import GoalStatus  # noqa: E402
from conftest import CONTRACT, wait_until, write_scenario  # noqa: E402
from fake_robots.nav_speed import nav_speed_mps  # noqa: E402
from fake_robots.pode_retreat import REVERSE_SPEED_MPS  # noqa: E402
from fake_robots.recovery import RecoveryParams  # noqa: E402
from fake_robots.world.geom import segment_gap  # noqa: E402
from fleet_core.common.contract import load_contract, to_ros_qos  # noqa: E402
from fleet_core.common.params import load_params  # noqa: E402
from fleet_core.fleet_map import load_fleet_map  # noqa: E402
from fleet_interfaces.action import Dock, MoveTo  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from geometry_msgs.msg import Point, Pose, Pose2D  # noqa: E402
from rclpy.action import ActionClient  # noqa: E402

CONTRACT_OBJ = load_contract(CONTRACT)
SITE = load_fleet_map("d2")

# 이동을 기다리는 시간은 거리 ÷ (출처 속도 × 배율) × 여유로 잰다(출처가 바뀌어도 시험이 깨지지 않게)
TOP = nav_speed_mps()
# 가짜 Pode는 거리 ÷ 속도로 간다(20 Hz 걸음). 여유 1.5배는 실행기와 시계 발행이 밀리는 몫이다
MOVE_MARGIN = 1.5
START_S = 2.0  # 목표 접수와 첫 보고까지처럼 거리와 무관한 몫(실제 초)
# 긴 이동 시험의 시뮬 시계 배율
FAST_CLOCK = 4.0


def path_m(*cells):
    points = [SITE.node_pose(c) for c in cells]
    return sum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))


def move_wait(metres, scale=1.0, clock=1.0):
    """이동 하나를 기다릴 실제 초: 거리 ÷ (출처 속도 × 배율) × 여유 ÷ 시계 배율 + 시작 몫."""
    return metres / (TOP * scale) * MOVE_MARGIN / clock + START_S


class Probe:
    """pode1용 구독과 액션 클라이언트 한 벌."""

    def __init__(self, harness):
        import rclpy.node
        self.node = harness.add(rclpy.node.Node("probe"))
        self.states = []
        self.node.create_subscription(
            RobotState, CONTRACT_OBJ.name("robot_state", pode="pode1"),
            lambda m: self.states.append((time.monotonic(), m)),
            to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
        self.move = ActionClient(self.node, MoveTo, CONTRACT_OBJ.name("move_to", pode="pode1"))
        self.dock = ActionClient(self.node, Dock, CONTRACT_OBJ.name("dock", pode="pode1"))
        assert self.move.wait_for_server(10.0) and self.dock.wait_for_server(10.0)
        self.feedback = []

    def goal(self, cell):
        x, y = SITE.node_pose(cell)
        msg = MoveTo.Goal(target_id=f"c{cell}", target_pose=Pose2D(x=x, y=y))
        fut = self.move.send_goal_async(msg, feedback_callback=self.feedback.append)
        assert wait_until(fut.done, 5.0)
        return fut.result()


def start(harness, tmp_path, heartbeat_timeout_s=0.0, node=None, clock=1.0, mode="NORMAL",
          **scenario):
    """여기엔 FMS가 없으니 기본적으로 로봇은 FMS 소식을 기다리지 않는다. node: 노드 파라미터.

    clock이 1이 아니면 /clock을 그 배율로 내고 로봇은 시뮬 시간을 쓴다(하트비트는 실제 시간).
    mode: 관제처럼 목표 전에 보낼 운영 모드(IR-72). None이면 보내지 않는다.
    """
    from fake_robots.fake_pode_node import FakePodeNode
    # 시험 좌표는 d2(SITE)라 지도도 d2로 준다. 기본 배치는 v7이다
    values = {"robot_id": "pode1", "scenario_file": write_scenario(tmp_path, **scenario),
              "state_rate_hz": 20.0, "heartbeat_timeout_s": heartbeat_timeout_s,
              "map_file": "d2", **(node or {})}
    if clock != 1.0:
        from fake_robots.sim_clock_node import SimClockNode
        harness.add(SimClockNode(parameter_overrides=harness.params(
            speed_factor=clock, rate_hz=400.0)))
        values["use_sim_time"] = True
    harness.add(FakePodeNode(parameter_overrides=harness.params(**values)))
    probe = Probe(harness)
    if mode is not None:
        assert _set_mode(probe, mode, "start-mode").accepted
    return probe


def result_of(handle, timeout=15.0):
    fut = handle.get_result_async()
    assert wait_until(fut.done, timeout), "no result"
    return fut.result()


def test_move_to_publishes_state_feedback_and_succeeds(harness, tmp_path):
    p = start(harness, tmp_path)
    assert wait_until(lambda: p.states, 5.0)
    assert p.states[-1][1].robot_id == "pode1" and p.states[-1][1].state == RobotState.STATE_IDLE
    handle = p.goal("O_Q")
    assert handle.accepted
    end = time.monotonic() + move_wait(path_m("P-1", "O_Q"))
    res = result_of(handle, end - time.monotonic()).result
    assert res.success is True
    x, y = SITE.node_pose("O_Q")
    # 결과보다 늦게 닿는 보고가 있다. 같은 기한 안에서 끝 자리 보고를 기다린다
    assert wait_until(lambda: math.dist((p.states[-1][1].pose.x, p.states[-1][1].pose.y),
                                        (x, y)) < 1e-3, max(end - time.monotonic(), 0.0))
    last = p.states[-1][1]
    assert (last.pose.x, last.pose.y) == pytest.approx((x, y), abs=1e-3)
    assert any(s.state == RobotState.STATE_MOVING for _, s in p.states)
    assert p.feedback


def test_a_path_goal_follows_the_lanes_round_the_corner(harness, tmp_path):
    """path 모드: 꺾인 선을 그대로 따르고 끝에서 성공한다."""
    p = start(harness, tmp_path, clock=FAST_CLOCK, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}})
    assert wait_until(lambda: p.states, 5.0)
    points = [SITE.node_pose(w) for w in ("P-1", "N_W", "N_E")]
    msg = MoveTo.Goal(target_id="N_E", target_pose=Pose2D(x=points[-1][0], y=points[-1][1]))
    msg.path = [Pose(position=Point(x=x, y=y)) for x, y in points]
    fut = p.move.send_goal_async(msg)
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    wait = move_wait(path_m("P-1", "N_W", "N_E"), clock=FAST_CLOCK)
    assert result_of(fut.result(), wait).result.success is True
    seen = [(s.pose.x, s.pose.y) for _, s in p.states]
    off = max(min(segment_gap((x, y), a, b) for a, b in zip(points, points[1:], strict=False))
              for x, y in seen)
    assert off < 0.01, "it cut the corner"
    assert seen[-1] == pytest.approx(points[-1], abs=1e-3)


def test_a_path_goal_waits_for_a_robot_on_the_line_ahead(harness, tmp_path):
    """path 모드도 바로 앞에 다른 로봇이 있으면 서서 BLOCKED를 보고하고, 비키면 이어 간다(R3)."""
    from fake_robots.common import TRUTH_TOPIC
    p = start(harness, tmp_path, clock=FAST_CLOCK, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0},
        "pode2": {"start": "P-2", "speed_scale": 1.0, "pose_noise_m": 0.0}})
    points = [SITE.node_pose(w) for w in ("P-1", "N_W", "N_E")]
    (x0, y), (x1, _) = points[1:]
    spot = [(x0 + x1) / 2, y]  # pode2가 선 한가운데에 서 있다
    pub = p.node.create_publisher(RobotState, TRUTH_TOPIC.format(robot="pode2"),
                                  to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    p.node.create_timer(0.05, lambda: pub.publish(
        RobotState(robot_id="pode2", pose=Pose2D(x=spot[0], y=spot[1]))))
    assert wait_until(lambda: p.states and pub.get_subscription_count() > 0, 5.0)
    time.sleep(0.3)  # pode2의 자리가 닿을 때까지
    msg = MoveTo.Goal(target_id="N_E", target_pose=Pose2D(x=x1, y=y))
    msg.path = [Pose(position=Point(x=px, y=py)) for px, py in points]
    fut = p.move.send_goal_async(msg)
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    to_spot = path_m("P-1", "N_W") + (x1 - x0) / 2
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_BLOCKED,
                      move_wait(to_spot, clock=FAST_CLOCK))
    stood = p.states[-1][1].pose.x
    assert x0 + 0.1 < stood <= spot[0] - 2 * 0.08, "it did not stop short of the other robot"
    spot[:] = SITE.node_pose("P-2")
    wait = move_wait(path_m("P-1", "N_W", "N_E"), clock=FAST_CLOCK)
    assert result_of(fut.result(), wait).result.success is True


def send_nav_goal(p, x, y, target_id="P-3"):
    msg = MoveTo.Goal(target_id=target_id, target_pose=Pose2D(x=x, y=y),
                      mode=MoveTo.Goal.MODE_NAV_GOAL)
    fut = p.move.send_goal_async(msg)
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    return fut.result()


def test_a_nav_goal_plans_its_own_way_and_arrives(harness, tmp_path):
    """계약 5절: nav_goal 모드는 path 없이 지도 위에서 스스로 길을 짠다."""
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}})
    assert wait_until(lambda: p.states, 5.0)
    there = SITE.node_pose("P-3")
    assert result_of(send_nav_goal(p, *there)).result.success is True
    assert wait_until(lambda: (p.states[-1][1].pose.x, p.states[-1][1].pose.y)
                      == pytest.approx(there, abs=1e-3), 2.0)


def test_a_nav_goal_off_the_map_is_nav_aborted(harness, tmp_path):
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}})
    res = result_of(send_nav_goal(p, -1.0, -1.0, "nowhere"), 5.0).result
    assert res.success is False and res.reason == MoveTo.Result.REASON_NAV_ABORTED


def test_new_goal_supersedes_the_active_one(harness, tmp_path):
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}})
    first = p.goal("N_E")
    assert first.accepted
    second = p.goal("O_Q")
    old = result_of(first).result
    assert old.success is False and old.reason == MoveTo.Result.REASON_CANCELED
    assert result_of(second, move_wait(path_m("P-1", "O_Q"))).result.success is True


def test_cancel_is_honoured(harness, tmp_path):
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}})
    handle = p.goal("N_E")
    cancel = handle.cancel_goal_async()
    assert wait_until(cancel.done, 5.0)
    res = result_of(handle).result
    assert res.success is False and res.reason == MoveTo.Result.REASON_CANCELED


def test_nav_abort_hits_the_next_goals_only(harness, tmp_path):
    p = start(harness, tmp_path, faults=[
        {"at_s": 0, "robot": "pode1", "type": "nav_abort", "count": 1}])
    time.sleep(0.3)
    res = result_of(p.goal("O_Q")).result
    assert res.success is False and res.reason == MoveTo.Result.REASON_NAV_ABORTED
    assert result_of(p.goal("O_Q"), move_wait(path_m("P-1", "O_Q"))).result.success is True


def test_a_nav_abort_comes_before_the_robot_reaches_the_release_distance(harness, tmp_path):
    """관제는 해제 거리(0.2 m)를 지나야 선을 늘린다. 그 전에 중단해야 늘림과 겹치지 않는다."""
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}}, faults=[
        {"at_s": 0, "robot": "pode1", "type": "nav_abort", "count": 1}])
    assert wait_until(lambda: p.states, 5.0)
    x0, y0 = p.states[-1][1].pose.x, p.states[-1][1].pose.y
    res = result_of(p.goal("N_E")).result
    assert res.reason == MoveTo.Result.REASON_NAV_ABORTED
    last = p.states[-1][1].pose
    assert ((last.x - x0) ** 2 + (last.y - y0) ** 2) ** 0.5 < 0.1


def test_a_nav_abort_is_not_lost_on_a_goal_superseded_before_it_fires(harness, tmp_path):
    """FMS가 선을 늘려 목표를 바꿔도 중단 횟수만큼 NAV_ABORTED가 난다."""
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}}, faults=[
        {"at_s": 0, "robot": "pode1", "type": "nav_abort", "count": 1}])
    time.sleep(0.3)
    first = p.goal("N_E")
    second = p.goal("N_E")
    assert result_of(first).result.reason == MoveTo.Result.REASON_CANCELED
    res = result_of(second).result
    assert res.success is False and res.reason == MoveTo.Result.REASON_NAV_ABORTED


def test_comm_loss_silences_state_rejects_goals_and_recovers(harness, tmp_path):
    p = start(harness, tmp_path, faults=[
        {"at_s": 2.0, "robot": "pode1", "type": "comm_loss", "duration_s": 3.0}])
    assert wait_until(lambda: p.states, 5.0)

    def silent():
        return time.monotonic() - p.states[-1][0] > 0.5

    assert wait_until(silent, 5.0), "state kept coming during comm_loss"
    assert not p.goal("O_Q").accepted
    mark = time.monotonic()
    assert wait_until(lambda: p.states[-1][0] > mark, 6.0), "state did not resume"


def test_true_pose_has_no_noise_and_keeps_coming_during_comm_loss(harness, tmp_path):
    from fake_robots.common import TRUTH_TOPIC
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-3", "speed_scale": 1.0, "pose_noise_m": 0.05}},
        faults=[{"at_s": 1.0, "robot": "pode1", "type": "comm_loss", "duration_s": 60.0}])
    truth = []
    p.node.create_subscription(
        RobotState, TRUTH_TOPIC.format(robot="pode1"),
        lambda m: truth.append((time.monotonic(), m)),
        to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    assert wait_until(lambda: p.states and truth, 5.0)

    assert wait_until(lambda: time.monotonic() - p.states[-1][0] > 0.5, 5.0), "state kept coming"
    mark = time.monotonic()
    assert wait_until(lambda: truth[-1][0] > mark, 2.0), "truth stopped during comm_loss"
    x, y = SITE.node_pose("P-3")
    assert (truth[-1][1].pose.x, truth[-1][1].pose.y) == pytest.approx((x, y), abs=1e-9)


def truth_of(p):
    from fake_robots.common import TRUTH_TOPIC
    truth = []
    p.node.create_subscription(
        RobotState, TRUTH_TOPIC.format(robot="pode1"), truth.append,
        to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    return truth


def test_a_late_report_says_where_the_robot_was_when_it_was_measured(harness, tmp_path):
    p = start(harness, tmp_path, robots={"pode1": {
        "start": "P-1", "speed_scale": 0.83, "pose_noise_m": 0.0, "report_delay_s": 1.0}})
    truth = truth_of(p)
    got = []  # (받은 시각, 보고). 시각은 로봇 stamp와 같은 ROS 시계
    p.node.create_subscription(
        RobotState, CONTRACT_OBJ.name("robot_state", pode="pode1"),
        lambda m: got.append((p.node.get_clock().now().nanoseconds / 1e9, m)),
        to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    assert wait_until(lambda: p.states and truth, 5.0)
    p.goal("N_W")
    x0 = SITE.node_pose("P-1")[0]

    def moving():
        return [(w, s) for w, s in got
                if s.state == RobotState.STATE_MOVING and s.pose.x != x0]
    # 0.5초 고정 대기 대신 움직이는 보고가 열 개 넘게 모이기를 기다린다
    assert wait_until(lambda: len(moving()) > 10, 5.0)
    told = moving()[-1][1]
    assert wait_until(lambda: stamp_s(truth[-1]) >= stamp_s(told) + 1.0, 3.0)

    def truth_at(when):
        return min(truth, key=lambda m: abs(stamp_s(m) - when))
    then = truth_at(stamp_s(told))
    assert abs(stamp_s(then) - stamp_s(told)) < 0.01
    # 보고 자세는 잰 때(stamp)의 진실 자세다
    assert (told.pose.x, told.pose.y) == pytest.approx((then.pose.x, then.pose.y), abs=1e-6)
    now = truth_at(stamp_s(told) + 1.0)  # 보고가 닿을 때(지연 1 s 뒤)의 진실 자세
    gap = ((told.pose.x - now.pose.x) ** 2 + (told.pose.y - now.pose.y) ** 2) ** 0.5
    assert gap == pytest.approx(0.1, abs=0.04)  # 속도 * 지연
    # 받는 쪽이 밀린 몫은 빼려고 가장 덜 늦게 받은 보고로 잰다
    age = min(w - stamp_s(s) for w, s in moving())
    assert age == pytest.approx(1.0, abs=0.3)


def test_reports_measured_during_a_comm_loss_never_come(harness, tmp_path):
    p = start(harness, tmp_path, robots={"pode1": {
        "start": "P-1", "speed_scale": 0.83, "pose_noise_m": 0.0, "report_delay_s": 1.0}},
        faults=[{"at_s": 2.0, "robot": "pode1", "type": "comm_loss", "duration_s": 2.0}])
    assert wait_until(lambda: p.states, 5.0)

    def gap_at():
        # 받는 쪽이 밀린 빈틈과 가르려고, 로봇이 잰 시각(stamp)이 건너뛴 자리를 찾는다
        stamps = [stamp_s(s) for _, s in p.states]
        return next((i + 1 for i, (a, b) in enumerate(zip(stamps, stamps[1:], strict=False))
                     if b - a > 2.5), None)
    assert wait_until(lambda: gap_at() is not None, 12.0), "never went silent and came back"
    came = p.states[gap_at()][1].stamp
    # 통신은 시계 첫 틱 4초 뒤에 돌아온다. 그 전에 잰 값은 사라진다.
    first = p.states[0][1].stamp
    assert (came.sec + came.nanosec / 1e9) - (first.sec + first.nanosec / 1e9) > 2.5


def test_a_move_ends_off_its_target_by_the_stop_error(harness, tmp_path):
    p = start(harness, tmp_path, robots={"pode1": {
        "start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0, "stop_error_m": 0.05}})
    truth = truth_of(p)
    target = SITE.node_pose("N_W")
    assert result_of(p.goal("N_W")).result.success
    assert wait_until(lambda: truth, 5.0)
    time.sleep(0.2)
    stopped = truth[-1].pose
    off = ((stopped.x - target[0]) ** 2 + (stopped.y - target[1]) ** 2) ** 0.5
    assert 0.0 < off < 0.3


def test_start_accepts_a_waiting_cell_name(harness, tmp_path):
    p = start(harness, tmp_path)  # pode1은 P-1에서 시작
    assert wait_until(lambda: p.states, 5.0)
    x, y = SITE.node_pose("P-1")
    assert (p.states[-1][1].pose.x, p.states[-1][1].pose.y) == pytest.approx((x, y), abs=1e-6)


def test_operator_remove_takes_the_robot_off_the_course_for_good(harness, tmp_path):
    from fake_robots.common import TRUTH_TOPIC
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}},
        faults=[{"at_s": 1.5, "robot": "pode1", "type": "operator_remove"}])
    truth = []
    p.node.create_subscription(
        RobotState, TRUTH_TOPIC.format(robot="pode1"), truth.append,
        to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    moving = p.goal("N_E")
    assert moving.accepted
    res = result_of(moving).result
    assert res.success is False  # 목표가 멈추지 않고 끝났다
    assert wait_until(lambda: truth and truth[-1].pose.x < 0.0, 5.0)
    assert all(SITE.distance_to_zone(truth[-1].pose.x, truth[-1].pose.y, z) > 0.5
               for z in SITE.zones)
    assert wait_until(lambda: time.monotonic() - p.states[-1][0] > 0.5, 5.0), "still reporting"
    assert not p.goal("O_Q").accepted


def test_operator_reinstate_puts_the_robot_back_and_it_reports_again(harness, tmp_path):
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}},
        faults=[{"at_s": 0.5, "robot": "pode1", "type": "operator_remove"},
                {"at_s": 2.0, "robot": "pode1", "type": "operator_reinstate", "start": "P-3"}])
    assert wait_until(lambda: p.states, 5.0)
    assert wait_until(lambda: time.monotonic() - p.states[-1][0] > 0.5, 5.0), "still reporting"
    x, y = SITE.node_pose("P-3")
    assert wait_until(lambda: time.monotonic() - p.states[-1][0] < 0.3
                      and (p.states[-1][1].pose.x, p.states[-1][1].pose.y)
                      == pytest.approx((x, y), abs=1e-6), 8.0), "never back on P-3"
    assert p.states[-1][1].state == RobotState.STATE_IDLE
    assert p.goal("O_Q").accepted


def test_dock_reports_phase_and_error(harness, tmp_path):
    p = start(harness, tmp_path)
    phases = []
    fut = p.dock.send_goal_async(
        Dock.Goal(dock_id="OUTBOUND"),
        feedback_callback=lambda m: phases.append(m.feedback.phase))
    assert wait_until(fut.done, 5.0)
    res = result_of(fut.result()).result
    assert res.success is True and res.error_x_cm == pytest.approx(1.0, abs=0.5)
    assert phases
    assert p.states[-1][1].state == RobotState.STATE_DOCKED


def test_a_dock_reports_its_dock_id_as_the_current_goal(harness, tmp_path):
    """current_goal은 돌고 있는 goal의 target_id 또는 dock_id다(Pode 계약 2절)."""
    p = start(harness, tmp_path, dock={"duration_s": 30.0, "error_cm": 1.0})
    fut = p.dock.send_goal_async(Dock.Goal(dock_id="WORK"))
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    assert wait_until(lambda: any(s.state == RobotState.STATE_DOCKING for _, s in p.states), 5.0)
    assert {s.current_goal for _, s in p.states if s.state == RobotState.STATE_DOCKING} == {"WORK"}


def test_a_dock_fails_as_often_as_the_scenario_says_at_that_station(harness, tmp_path):
    """S7-6: dock.fails의 수만큼 그 스테이션 도킹이 success=false로 끝나고, 그 뒤와 다른 스테이션은 성공."""
    p = start(harness, tmp_path,
              dock={"duration_s": 0.3, "error_cm": 1.0, "fails": {"pode1": {"WORK": 1}}})

    def dock(dock_id):
        fut = p.dock.send_goal_async(Dock.Goal(dock_id=dock_id))
        assert wait_until(fut.done, 5.0) and fut.result().accepted
        return result_of(fut.result()).result.success

    assert [dock("OUTBOUND"), dock("WORK"), dock("WORK")] == [True, False, True]


def test_a_dock_whose_cancel_is_waiting_neither_ends_nor_uses_up_a_failure(harness, tmp_path):
    """취소를 받은 Dock은 끝 시각이 지나도 _tick이 끝내지 않는다. 끝내기는 실행 쪽이 CANCELED로 한다."""
    from types import SimpleNamespace

    from fake_robots.fake_pode_node import FakePodeNode
    from fake_robots.pode_goal import _Goal
    scenario = write_scenario(tmp_path, dock={"duration_s": 0.0, "error_cm": 1.0,
                                              "fails": {"pode1": {"WORK": 1}}})
    node = harness.add(FakePodeNode(parameter_overrides=harness.params(
        robot_id="pode1", scenario_file=scenario, state_rate_hz=20.0, heartbeat_timeout_s=0.0,
        map_file="d2")))
    goal = _Goal("dock", SimpleNamespace(is_cancel_requested=True))
    goal.target_id, goal.end_at = "WORK", 0.0
    with node._lock:
        node._active = goal
    time.sleep(0.5)  # 타이머의 _tick이 여러 번 돈다
    assert not goal.done.is_set()
    assert node._dock_fails_left == {"WORK": 1}


# ---- 하트비트 ----

SLOW = {"pode1": {"start": "P-1", "speed_scale": 0.83, "pose_noise_m": 0.0}}
BEAT_TIMEOUT_S = 0.5


def beat(p):
    """FMS 역할: 지금부터 하트비트를 보낸다."""
    from std_msgs.msg import Header
    pub = p.node.create_publisher(Header, CONTRACT_OBJ.name("heartbeat"),
                                  to_ros_qos(CONTRACT_OBJ.qos("heartbeat")))
    return p.node.create_timer(0.1, lambda: pub.publish(Header(frame_id="fms")))


def watch_truth(p, when=lambda m: time.monotonic()):
    """진실 자세를 (when(메시지), x, y)로 모은다. when의 기본은 받은 때다."""
    from fake_robots.common import TRUTH_TOPIC
    truth = []
    p.node.create_subscription(
        RobotState, TRUTH_TOPIC.format(robot="pode1"),
        lambda m: truth.append((when(m), m.pose.x, m.pose.y)),
        to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    return truth


def test_a_move_stops_when_no_heartbeat_comes(harness, tmp_path):
    p = start(harness, tmp_path, heartbeat_timeout_s=BEAT_TIMEOUT_S, robots=SLOW)
    assert wait_until(lambda: p.states, 5.0)
    truth = watch_truth(p)
    sent = time.monotonic()
    sent_ros = p.node.get_clock().now().nanoseconds / 1e9  # 로봇 stamp와 같은 시계
    handle = p.goal("O_Q")
    assert handle.accepted, "the goal itself shows somebody is there"
    res = result_of(handle, 5.0).result
    assert res.success is False and res.reason == MoveTo.Result.REASON_HEARTBEAT_LOST
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_IDLE, 2.0)
    # 멈춘 때는 로봇이 잰 시각(stamp)으로 본다.
    # 아래 한계는 보내기 전 시각(목표 접수보다 이르다)부터,
    # 위 한계는 목표를 받은 뒤 첫 보고부터 잰다.
    # 어느 쪽도 받는 쪽이 밀린 몫 때문에 넘지 않는다
    after = [s for w, s in p.states if w >= sent]
    go = next(i for i, s in enumerate(after) if s.state == RobotState.STATE_MOVING)
    stop = next(s for s in after[go:] if s.state == RobotState.STATE_IDLE)
    assert BEAT_TIMEOUT_S * 0.8 <= stamp_s(stop) - sent_ros, stamp_s(stop) - sent_ros
    took = stamp_s(stop) - stamp_s(after[go])
    assert took <= BEAT_TIMEOUT_S + 1.0, took
    mark = time.monotonic()
    assert wait_until(lambda: truth and truth[-1][0] > mark + 0.3, 3.0)
    stopped = [(x, y) for when, x, y in truth if when >= mark]
    assert len(set(stopped)) == 1, "it kept going"


def test_a_heartbeat_keeps_a_move_going_past_the_timeout(harness, tmp_path):
    p = start(harness, tmp_path, heartbeat_timeout_s=BEAT_TIMEOUT_S, clock=FAST_CLOCK, robots={
        "pode1": {"start": "P-3", "speed_scale": 1.0, "pose_noise_m": 0.0}})
    beat(p)
    time.sleep(0.3)
    target = "P-1"
    sent = time.monotonic()
    res = result_of(p.goal(target), move_wait(path_m("P-3", target), clock=FAST_CLOCK)).result
    assert res.success is True
    assert time.monotonic() - sent > BEAT_TIMEOUT_S, "the move has to outlast the timeout"


def test_a_robot_that_stopped_takes_the_next_goal(harness, tmp_path):
    p = start(harness, tmp_path, heartbeat_timeout_s=BEAT_TIMEOUT_S, robots=SLOW)
    assert result_of(p.goal("O_Q"), 5.0).result.success is False
    beat(p)
    second = p.goal("P-2")  # 선 자리에서 가까운 곳(D2의 P-1..P-3은 1.7 m)
    assert second.accepted
    assert result_of(second, 15.0).result.success is True


def test_a_dock_stops_too(harness, tmp_path):
    p = start(harness, tmp_path, heartbeat_timeout_s=BEAT_TIMEOUT_S,
              dock={"duration_s": 30.0, "error_cm": 1.0})
    fut = p.dock.send_goal_async(Dock.Goal(dock_id="WORK"))
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    assert result_of(fut.result(), 5.0).result.success is False
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_IDLE, 2.0)


def test_no_heartbeat_gets_through_a_comm_loss(harness, tmp_path):
    lost_at = 1.5
    p = start(harness, tmp_path, heartbeat_timeout_s=BEAT_TIMEOUT_S, robots=SLOW, faults=[
        {"at_s": lost_at, "robot": "pode1", "type": "comm_loss", "duration_s": 60.0}])
    robot = harness.nodes[0]
    truth = watch_truth(p, when=stamp_s)
    beat(p)
    assert wait_until(lambda: p.states, 5.0)
    assert p.goal("O_Q").accepted
    assert wait_until(lambda: robot._active is not None, 2.0)
    # 끊긴 동안에는 결과도 나오지 않으므로 정지를 정했는지는 로봇에서 바로 보고, 때는 로봇이 찍은
    # stamp로 잰다. 보고가 끊긴 때부터 정한 시간을 재면, 이 프로세스가 잠깐 멈췄을 때 정지보다 먼저 본다
    goal = robot._active
    assert wait_until(goal.done.is_set, lost_at + BEAT_TIMEOUT_S + 3.0), "it never stopped"
    assert goal.reason == MoveTo.Result.REASON_HEARTBEAT_LOST
    spot = (robot._motion.x, robot._motion.y)
    assert wait_until(lambda: truth[-1][1:] == spot, 2.0), "it kept going"
    stop = next(i for i, (_, x, y) in enumerate(truth) if (x, y) == spot)
    stop_s = truth[stop][0]
    took = stop_s - (robot._sc._base + lost_at)
    assert 0.0 < took <= BEAT_TIMEOUT_S + 1.0, took
    assert wait_until(lambda: truth[-1][0] > stop_s + 0.5, 3.0)
    assert {(x, y) for _, x, y in truth[stop:]} == {spot}, "it kept going"
    assert stamp_s(p.states[-1][1]) < stop_s, "state kept coming"


def test_a_robot_with_nothing_to_do_does_not_mind_the_silence(harness, tmp_path):
    p = start(harness, tmp_path, heartbeat_timeout_s=BEAT_TIMEOUT_S)
    assert wait_until(lambda: p.states, 5.0)
    time.sleep(BEAT_TIMEOUT_S + 0.3)
    assert p.states[-1][1].state == RobotState.STATE_IDLE
    assert time.monotonic() - p.states[-1][0] < 0.5, "it keeps reporting"



# ---- 앞 물체와 위치 잡기(계약 3절 6번, 4절) -----------------------------------------------

ONE = {"pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}}
NO_RECOVERY = {"recovery_attempts": 0}  # 자기 복구 없이 BLOCKED로 바로 가는 동작(계약 4절)


def states_since(p, mark=0.0):
    return [s.state for when, s in p.states if when >= mark]


def test_an_obstacle_holds_a_move_that_says_blocked_and_then_goes_on(harness, tmp_path):
    """1초 서면 BLOCKED. 목표는 끝내지 않고, 물체가 1초 안 보이면 이어 가서 도착한다."""
    p = start(harness, tmp_path, robots=ONE, node=NO_RECOVERY, faults=[
        {"at_s": 3.0, "robot": "pode1", "type": "blocked", "duration_s": 3.0}])
    truth = watch_truth(p)
    assert wait_until(lambda: p.states, 5.0)
    handle = p.goal("O_Q")  # 3초에 아직 가는 중이어야 한다
    assert handle.accepted
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_BLOCKED, 8.0)
    mark = time.monotonic()
    assert wait_until(lambda: truth and truth[-1][0] > mark + 0.3, 2.0)
    assert len({(x, y) for when, x, y in truth if when >= mark}) == 1, "it moved while blocked"
    res = result_of(handle, 20.0).result
    assert res.success is True
    seen = states_since(p)
    assert RobotState.STATE_MOVING in seen[seen.index(RobotState.STATE_BLOCKED):]


def test_blocked_lasts_past_a_cancel_while_the_obstacle_is_there(harness, tmp_path):
    p = start(harness, tmp_path, robots=ONE, node=NO_RECOVERY, faults=[
        {"at_s": 1.0, "robot": "pode1", "type": "blocked", "duration_s": 5.0}])
    assert wait_until(lambda: p.states, 5.0)
    handle = p.goal("N_W")
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_BLOCKED, 8.0)
    cancel = handle.cancel_goal_async()
    assert wait_until(cancel.done, 5.0)
    res = result_of(handle).result
    assert res.success is False and res.reason == MoveTo.Result.REASON_CANCELED
    mark = time.monotonic()
    time.sleep(0.5)
    assert set(states_since(p, mark)) == {RobotState.STATE_BLOCKED}
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_IDLE, 8.0)


def test_a_robot_put_back_does_not_keep_saying_blocked(harness, tmp_path):
    """막혀 선 로봇을 치웠다 다른 곳에 놓으면 앞 막힘을 잊는다."""
    began = time.monotonic()
    p = start(harness, tmp_path, robots=ONE, node=NO_RECOVERY, faults=[
        {"at_s": 1.0, "robot": "pode1", "type": "blocked", "duration_s": 20.0},
        {"at_s": 3.0, "robot": "pode1", "type": "operator_remove"},
        {"at_s": 4.0, "robot": "pode1", "type": "operator_reinstate", "start": "P-3"}])
    truth = watch_truth(p)
    assert wait_until(lambda: p.states, 5.0)
    p.goal("N_W")
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_BLOCKED, 8.0)
    assert wait_until(lambda: time.monotonic() - p.states[-1][0] > 0.5, 5.0), "still reporting"
    assert wait_until(lambda: time.monotonic() - p.states[-1][0] < 0.3, 8.0), "never back"
    mark = time.monotonic()
    time.sleep(1.0)
    assert set(states_since(p, mark - 0.3)) == {RobotState.STATE_IDLE}
    # 물체는 들어낸 자리에 남았다. 다시 달려도 막히지 않는다(물체 구간은 21초까지)
    assert wait_until(lambda: truth, 2.0)
    x0, y0 = truth[-1][1], truth[-1][2]
    px, py = SITE.node_pose("P-3")
    assert ((x0 - px) ** 2 + (y0 - py) ** 2) ** 0.5 < 0.1, "not yet back on P-3"
    assert time.monotonic() - began < 14.0, "too late: the goal must start well inside the window"
    mark = time.monotonic()
    assert p.goal("P-1").accepted

    def moved():
        return max((((x - x0) ** 2 + (y - y0) ** 2) ** 0.5
                    for when, x, y in list(truth) if when >= mark), default=0.0)

    assert wait_until(lambda: moved() > 0.2, 5.0), f"it moved only {moved():.2f} m"
    seen = set(states_since(p, mark))
    assert RobotState.STATE_BLOCKED not in seen, seen  # 도착 뒤 IDLE은 괜찮다
    assert time.monotonic() - began < 20.0, "the watch must end inside the obstacle window"


def test_a_robot_says_localizing_until_it_has_a_pose(harness, tmp_path):
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0, "localizing_s": 3.0}})
    assert wait_until(lambda: p.states and p.states[-1][1].state == RobotState.STATE_IDLE, 8.0)
    seen = [s for _, s in p.states]
    first = next(i for i, s in enumerate(seen) if s.state == RobotState.STATE_IDLE)
    assert first > 0, "no LOCALIZING report came first"
    assert {s.state for s in seen[:first]} == {RobotState.STATE_LOCALIZING}
    x, y = SITE.node_pose("P-1")
    assert (seen[first].pose.x, seen[first].pose.y) == pytest.approx((x, y), abs=1e-9)


def test_the_heartbeat_is_heard_with_the_reliable_profile_of_the_contract(harness, tmp_path):
    """FakePode도 heartbeat QoS를 계약에서 읽는다."""
    from rclpy.qos import DurabilityPolicy, ReliabilityPolicy
    p = start(harness, tmp_path)
    topic, fake = CONTRACT_OBJ.name("heartbeat"), harness.nodes[0].get_name()

    def mine():
        return [i for i in p.node.get_subscriptions_info_by_topic(topic) if i.node_name == fake]

    assert wait_until(mine, 5.0), "FakePode has no heartbeat subscription"
    qos = mine()[0].qos_profile
    assert (qos.reliability, qos.durability) == (ReliabilityPolicy.RELIABLE,
                                                 DurabilityPolicy.VOLATILE)
    # depth는 탐색 정보에 실리지 않으므로 구독 객체에서 본다
    depths = [s.qos_profile.depth for s in harness.nodes[0].subscriptions
              if s.topic_name == topic]
    assert depths == [1]


# ---- path 연결 ----

def send_path(p, points, target_id):
    tx, ty = points[-1]
    msg = MoveTo.Goal(target_id=target_id, target_pose=Pose2D(x=tx, y=ty))
    msg.path = [Pose(position=Point(x=x, y=y)) for x, y in points]
    fut = p.move.send_goal_async(msg)
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    return fut.result()


def lane_points(*waypoints, shift=0.0):
    return [(x + shift, y + shift) for x, y in (SITE.node_pose(w) for w in waypoints)]


def test_a_path_that_misses_the_robot_is_refused_and_the_robot_stays(harness, tmp_path):
    """path가 로봇 자리에서 lane_error_warn_m(0.15 m)보다 멀면 따라가지 않는다."""
    p = start(harness, tmp_path, robots=SLOW)
    assert wait_until(lambda: p.states, 5.0)
    truth = watch_truth(p)
    res = result_of(send_path(p, lane_points("P-1", "N_W", "N_E", shift=0.2), "N_E")).result
    assert (res.success, res.reason) == (False, MoveTo.Result.REASON_PATH_NOT_CONNECTED)
    time.sleep(0.5)
    assert truth and {(x, y) for _, x, y in truth} == {SITE.node_pose("P-1")}


def test_a_path_within_the_tolerance_is_followed(harness, tmp_path):
    """0.15 m 안이면 연결된 것이다. 위치 잡음과 보고 지연만큼은 받아 준다."""
    p = start(harness, tmp_path, clock=FAST_CLOCK, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}})
    assert wait_until(lambda: p.states, 5.0)
    handle = send_path(p, lane_points("P-1", "N_W", "N_E", shift=0.07), "N_E")
    res = result_of(handle, move_wait(path_m("P-1", "N_W", "N_E"), clock=FAST_CLOCK)).result
    assert res.success is True


def test_a_refused_path_ends_the_old_goal_and_a_path_from_here_arrives(harness, tmp_path):
    """이전 목표는 새 목표를 받는 순간 끝나므로(R6) 로봇은 선다. 지금 자리에서 다시 만든 path로
    도착한다. 관제는 이 실패를 한 번으로 세고 move_retry_wait_s 뒤 그렇게 다시 보낸다."""
    p = start(harness, tmp_path, robots={
        "pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}})
    assert wait_until(lambda: p.states, 5.0)
    first = send_path(p, lane_points("P-1", "N_W", "N_E"), "N_E")
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_MOVING, 5.0)
    time.sleep(0.5)
    truth = watch_truth(p)
    bad = send_path(p, lane_points("P-1", "N_W", "N_E", shift=0.3), "N_E")
    old, res = result_of(first).result, result_of(bad).result
    assert (old.success, old.reason) == (False, MoveTo.Result.REASON_CANCELED)
    assert (res.success, res.reason) == (False, MoveTo.Result.REASON_PATH_NOT_CONNECTED)
    time.sleep(0.3)
    mark = len(truth)
    time.sleep(0.5)
    assert len(truth) > mark and len({(x, y) for _, x, y in truth[mark - 1:]}) == 1, "it moved"
    here = p.states[-1][1].pose
    rest = [w for w in ("N_W", "N_E")
            if math.dist((here.x, here.y), SITE.node_pose(w)) > 1e-3]
    again = send_path(p, [(here.x, here.y), *lane_points(*rest)], "N_E")
    assert result_of(again).result.success is True


# ---- 자기 복구 ----

RECOVERING = RobotState.STATE_RECOVERING
LONG = {"pode1": {"start": "P-1", "speed_scale": 1.0, "pose_noise_m": 0.0}}  # O_Q까지 2.3 m
# 물체는 로봇이 0.6 m쯤 간 뒤에 나타난다(0.4 m보다 멀어야 0.15 m를 다 후진한다). 목표 전송까지 1초를 더한다
BLOCK_AT_S = 1.0 + 0.6 / TOP
BACKUP_MPS = RecoveryParams().backup_speed_mps
# 서기 1 s, 0.15 m 후진, 되돌아가기(주행 속도)를 두 번, 마지막에 1 s 서서 BLOCKED
RECOVERY_S = 2 * (1.0 + 0.15 / BACKUP_MPS + 0.15 / TOP) + 1.0


# 물체는 시나리오 시각 대신 로봇이 간 거리를 보고 시험이 사건으로 띄운다.
# 시각으로 띄우면 목표가 늦게 갈 때(느린 PC) 로봇이 덜 간 자리에서 만난다.
# 기다리는 시간은 예전 시각 고장과 같다
GO = "TEST_OBSTACLE"
# 5 s 물체를 만나는 자리. 0.38 m를 넘으면 후진이 0.15 m로 차서(간 거리 - 0.23 m) 두 시도가
# 물체가 사라진 뒤 1 s 안에 끝나지 않는다. 그래서 BLOCKED 없이 다시 간다. 늦게 만나도 같다
FIRST_M = 0.45


def blocked_after(code=GO, duration_s=60.0):
    """사건 code를 받으면 바로 나타나는 물체."""
    return {"at_s": 0.0, "robot": "pode1", "type": "blocked", "duration_s": duration_s,
            "after_event": code}


class Trigger:
    """시험이 내는 관제 사건. 로봇 구독이 붙은 뒤에 보낸다(volatile이라 먼저 보내면 사라진다)."""

    def __init__(self, p):
        from fleet_interfaces.msg import FleetEvent
        self._msg = FleetEvent
        self._pub = p.node.create_publisher(FleetEvent, CONTRACT_OBJ.name("events"),
                                            to_ros_qos(CONTRACT_OBJ.qos("events")))
        assert wait_until(lambda: self._pub.get_subscription_count() > 0, 10.0)

    def when(self, ready, timeout, code=GO):
        assert wait_until(ready, timeout), f"never ready for {code}"
        self._pub.publish(self._msg(source="pode1", code=code))


def went(truth, metres):
    """진실 자세로 시작점에서 목표 쪽으로 metres 넘게 갔다."""
    return lambda: bool(truth) and along(truth[-1:])[0] >= metres


def stamp_s(msg):
    return msg.stamp.sec + msg.stamp.nanosec / 1e9


def runs(states):
    """연달아 같은 상태를 하나로."""
    out = []
    for s in states:
        if not out or out[-1] != s:
            out.append(s)
    return out


def along(truth, start="P-1", end="O_Q"):
    """시작점에서 목표 쪽으로 간 거리(진실 자세)."""
    (x0, y0), (x1, y1) = SITE.node_pose(start), SITE.node_pose(end)
    n = math.dist((x0, y0), (x1, y1))
    return [((x - x0) * (x1 - x0) + (y - y0) * (y1 - y0)) / n for _, x, y in truth]


def back_ups(distances, eps=1e-4):
    """앞으로 가다 뒤로 가기 시작한 횟수."""
    count, going = 0, 1
    for a, b in zip(distances, distances[1:], strict=False):
        if b - a < -eps and going > 0:
            count, going = count + 1, -1
        elif b - a > eps:
            going = 1
    return count


def dip_depths(distances, eps=1e-4):
    """후진마다 깊이: 후진 직전의 꼭대기에서 그 후진의 바닥까지. 다시 선 자리와 무관하다."""
    depths, peak, bottom = [], distances[0], None
    for a, b in zip(distances, distances[1:], strict=False):
        if b - a < -eps and bottom is None:
            peak, bottom = a, b
        elif bottom is not None and b < bottom:
            bottom = b
        elif bottom is not None and b - bottom > eps:
            depths.append(peak - bottom)
            bottom = None
    if bottom is not None:
        depths.append(peak - bottom)
    return depths


def ended(handle):
    fut = handle.get_result_async()
    time.sleep(0.2)
    return fut.done()


def test_a_persistent_obstacle_gives_two_recovering_attempts_then_blocked(harness, tmp_path):
    """명세 3~5번: 1 s 서면 RECOVERING, 0.15 m 후진 뒤 다시 가서 또 서면 두 번째 시도,
    그래도 서면 BLOCKED. 목표는 끝내지 않는다."""
    p = start(harness, tmp_path, robots=LONG, faults=[blocked_after()])
    truth = watch_truth(p)
    go = Trigger(p)
    assert wait_until(lambda: p.states, 5.0)
    handle = p.goal("O_Q")
    go.when(went(truth, 0.6), BLOCK_AT_S)
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_BLOCKED,
                      RECOVERY_S * MOVE_MARGIN + START_S)
    seen = runs(states_since(p))
    assert seen[seen.index(RobotState.STATE_MOVING):] == [
        RobotState.STATE_MOVING, RECOVERING, RobotState.STATE_BLOCKED]
    d = along(truth)
    assert back_ups(d) == 2
    assert max(d) > 0.4, "too near the start: it would back up less than 0.15 m"
    assert dip_depths(d) == pytest.approx([0.15, 0.15], abs=0.02)
    # 로봇이 잰 시각(stamp)으로 본다. 받은 시각은 실행기가 밀린 만큼 늘어난다.
    # 위 한계는 RECOVERING 보고의 처음과 끝(안쪽), 아래 한계는 앞뒤 보고(바깥쪽)로 잰다
    seen = [s for _, s in p.states]
    rec = [i for i, s in enumerate(seen) if s.state == RECOVERING]
    inner = stamp_s(seen[rec[-1]]) - stamp_s(seen[rec[0]])
    outer = stamp_s(seen[rec[-1] + 1]) - stamp_s(seen[rec[0] - 1])
    # 후진 0.15 m(0.08 m/s), 되돌아가기(주행 속도), 1 s 서기를 두 번
    assert inner <= RECOVERY_S - 1.0 + 0.8, inner
    assert outer >= RECOVERY_S - 1.0 - 0.8, outer
    assert not ended(handle), "the goal is held, not ended"


def test_an_obstacle_at_the_path_start_gives_no_back_up(harness, tmp_path):
    """명세 3번 d < 0.02: 처음부터 물체가 앞에 있으면 후진하지 않고 RECOVERING 두 번 뒤 BLOCKED.
    pode_fsm 비교 시험(물체 0.2 m 앞)과 같은 순서다."""
    p = start(harness, tmp_path, robots=LONG, faults=[
        {"at_s": 0.0, "robot": "pode1", "type": "blocked", "duration_s": 60.0}])
    truth = watch_truth(p)
    assert wait_until(lambda: p.states, 5.0)
    sent = time.monotonic()
    sent_ros = p.node.get_clock().now().nanoseconds / 1e9  # 로봇 stamp와 같은 시계
    p.goal("O_Q")
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_BLOCKED, 8.0)
    # BLOCKED 첫 보고까지 로봇이 잰 시각(stamp)으로. 아래 한계는 보내기 전 시각부터,
    # 위 한계는 목표를 받은 뒤 첫 보고부터 잰다. 느린 CI 몫을 더하되, 1 s 멈춤이
    # 한 번 더 들어간 4 s보다는 작게 둔다
    after = [s for w, s in p.states if w >= sent and s.state != RobotState.STATE_IDLE]
    blocked = stamp_s(next(s for s in after if s.state == RobotState.STATE_BLOCKED))
    assert blocked - sent_ros >= 3.0 - 0.6, blocked - sent_ros
    assert blocked - stamp_s(after[0]) <= 3.0 + 0.9, blocked - stamp_s(after[0])
    # 목표를 받기 전에 잰 IDLE 보고가 보낸 뒤에 닿을 수 있다. 그 앞머리만 빼고 순서를 본다
    seen = runs(states_since(p, sent))
    go = seen.index(RobotState.STATE_MOVING)
    assert set(seen[:go]) <= {RobotState.STATE_IDLE}, seen
    assert seen[go:] == [RobotState.STATE_MOVING, RECOVERING, RobotState.STATE_BLOCKED]
    assert {(x, y) for _, x, y in truth} == {SITE.node_pose("P-1")}


def stood(p, truth, still_s=0.3, timeout=10.0):
    """물체 앞에 서기를 기다린다. 선 자리를 돌려준다."""
    def standing():
        recent = [(x, y) for w, x, y in list(truth) if w >= time.monotonic() - still_s]
        return len(recent) > 3 and len(set(recent)) == 1 and recent[0] != SITE.node_pose("P-1")
    assert wait_until(standing, timeout), "it never stood"
    return truth[-1][1], truth[-1][2]


def test_no_back_up_into_a_robot_behind(harness, tmp_path):
    """명세 3번: 다른 로봇이 뒤로 후진 거리 + 반지름 안에 있으면 후진하지 않는다. 시도는 센다."""
    from fake_robots.common import TRUTH_TOPIC
    robots = {**LONG, "pode2": {"start": "P-3"}}  # 시나리오의 다른 로봇만 본다
    p = start(harness, tmp_path, robots=robots, faults=[blocked_after()])
    truth = watch_truth(p)
    go = Trigger(p)
    other = p.node.create_publisher(RobotState, TRUTH_TOPIC.format(robot="pode2"),
                                    to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    assert wait_until(lambda: p.states and truth, 5.0)
    (x0, y0), (x1, y1) = SITE.node_pose("P-1"), SITE.node_pose("O_Q")
    n = math.dist((x0, y0), (x1, y1))

    def follow():
        # 다른 로봇이 처음부터 0.25 m 뒤를 따라온다. 서면 후진 끝에서 0.10 m다
        _, x, y = truth[-1]
        other.publish(RobotState(robot_id="pode2", pose=Pose2D(
            x=x - 0.25 * (x1 - x0) / n, y=y - 0.25 * (y1 - y0) / n)))
    p.node.create_timer(0.05, follow)
    p.goal("O_Q")
    go.when(went(truth, 0.6), BLOCK_AT_S + START_S)
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_BLOCKED, 10.0)
    assert max(along(truth)) > 0.4, "too near the start: it would back up less than 0.15 m"
    assert RECOVERING in states_since(p)
    assert back_ups(along(truth)) == 0, "it backed up into the robot behind"


def test_no_back_up_into_an_obstacle_behind(harness, tmp_path):
    p = start(harness, tmp_path, robots=LONG, faults=[
        {"at_s": BLOCK_AT_S, "robot": "pode1", "type": "blocked", "duration_s": 60.0},
        {"at_s": 0.0, "robot": "pode1", "type": "obstacle_behind", "duration_s": 60.0,
         "distance_m": 0.1}])
    truth = watch_truth(p)
    assert wait_until(lambda: p.states, 5.0)
    p.goal("O_Q")
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_BLOCKED,
                      BLOCK_AT_S + RECOVERY_S * MOVE_MARGIN + START_S)
    assert RECOVERING in states_since(p)
    assert max(along(truth)) > 0.4, "too near the start: it would back up less than 0.15 m"
    assert back_ups(along(truth)) == 0


def test_after_the_obstacle_goes_it_resumes_says_moving_and_arrives(harness, tmp_path):
    p = start(harness, tmp_path, robots=LONG, faults=[
        {"at_s": 3.0, "robot": "pode1", "type": "blocked", "duration_s": 2.0}])
    truth = watch_truth(p)
    assert wait_until(lambda: p.states, 5.0)
    res = result_of(p.goal("O_Q"), 30.0).result
    assert res.success is True
    seen = runs(states_since(p))
    assert seen[seen.index(RobotState.STATE_MOVING):] == [
        RobotState.STATE_MOVING, RECOVERING, RobotState.STATE_MOVING, RobotState.STATE_IDLE]
    assert back_ups(along(truth)) == 1


def test_attempts_reset_after_the_robot_gets_three_tenths_of_a_metre_on(harness, tmp_path):
    """두 시도를 쓴 뒤 0.3 m 넘게 가면 다음 물체에서 다시 RECOVERING부터 한다(명세 6번)."""
    # 예전 시각 고장(3초에 5초, 13초에 2초)과 같은 자리: 두 번째는 첫 자리에서 0.6 m 더 간 뒤
    p = start(harness, tmp_path, robots=LONG, faults=[
        blocked_after(GO, 5.0), blocked_after(GO + "_2", 2.0)])
    truth = watch_truth(p)
    go = Trigger(p)
    assert wait_until(lambda: p.states, 5.0)
    handle = p.goal("O_Q")
    end = time.monotonic() + 40.0  # 예전처럼 모두 합쳐 40 s

    def left():
        return max(end - time.monotonic(), 0.0)
    go.when(went(truth, FIRST_M), left())
    go.when(went(truth, FIRST_M + 0.6), left(), code=GO + "_2")
    assert result_of(handle, left()).result.success is True
    seen = runs(states_since(p))
    assert RobotState.STATE_BLOCKED not in seen
    assert seen[seen.index(RobotState.STATE_MOVING):] == [
        RobotState.STATE_MOVING, RECOVERING, RobotState.STATE_MOVING, RECOVERING,
        RobotState.STATE_MOVING, RobotState.STATE_IDLE]
    assert back_ups(along(truth)) == 3, "two in the first episode, one after the reset"


def test_cancel_during_recovering_ends_canceled_and_idle(harness, tmp_path):
    """명세 7번: 후진을 멈추고 CANCELED, 상태는 IDLE(물체가 아직 있어도)."""
    p = start(harness, tmp_path, robots=LONG, faults=[
        {"at_s": 3.0, "robot": "pode1", "type": "blocked", "duration_s": 60.0}])
    truth = watch_truth(p)
    assert wait_until(lambda: p.states, 5.0)
    handle = p.goal("O_Q")
    assert wait_until(lambda: p.states[-1][1].state == RECOVERING, 10.0)
    time.sleep(0.5)  # 후진하는 중
    cancel = handle.cancel_goal_async()
    assert wait_until(cancel.done, 5.0)
    res = result_of(handle).result
    assert res.success is False and res.reason == MoveTo.Result.REASON_CANCELED
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_IDLE, 2.0)
    mark = time.monotonic()
    time.sleep(1.5)
    assert set(states_since(p, mark)) == {RobotState.STATE_IDLE}
    assert len({(x, y) for w, x, y in truth if w >= mark}) == 1, "it kept backing up"


def test_a_replacing_goal_during_recovering_cancels_the_old_one(harness, tmp_path):
    """명세 7번: 이전 목표는 CANCELED, 후진은 멈추고 새 목표를 간다. 시도 수는 이어진다."""
    p = start(harness, tmp_path, robots=LONG, faults=[
        {"at_s": 3.0, "robot": "pode1", "type": "blocked", "duration_s": 60.0}])
    assert wait_until(lambda: p.states, 5.0)
    first = p.goal("O_Q")
    assert wait_until(lambda: p.states[-1][1].state == RECOVERING, 10.0)
    second = p.goal("O_Q")
    old = result_of(first).result
    assert (old.success, old.reason) == (False, MoveTo.Result.REASON_CANCELED)
    mark = time.monotonic()
    # 첫 목표에서 시도 하나를 썼다. 새 목표에서 하나 더 쓰고 BLOCKED다
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_BLOCKED, 10.0)
    assert runs(states_since(p, mark))[-2:] == [RECOVERING, RobotState.STATE_BLOCKED]
    assert not ended(second)


def test_heartbeat_loss_during_recovering_stops_everything(harness, tmp_path):
    p = start(harness, tmp_path, heartbeat_timeout_s=BEAT_TIMEOUT_S, robots=LONG,
              faults=[blocked_after()])
    truth = watch_truth(p)
    go = Trigger(p)
    timer = beat(p)
    assert wait_until(lambda: p.states, 5.0)
    handle = p.goal("O_Q")
    end = time.monotonic() + 10.0  # 예전처럼 모두 합쳐 10 s
    go.when(went(truth, FIRST_M), end - time.monotonic())
    assert wait_until(lambda: p.states[-1][1].state == RECOVERING,
                      max(end - time.monotonic(), 0.0))
    timer.cancel()
    res = result_of(handle, 5.0).result
    assert (res.success, res.reason) == (False, MoveTo.Result.REASON_HEARTBEAT_LOST)
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_IDLE, 2.0)
    mark = time.monotonic()
    time.sleep(0.8)
    assert len({(x, y) for w, x, y in truth if w >= mark}) == 1, "it kept moving"


def test_a_nav_abort_recovers_twice_then_ends_nav_aborted(harness, tmp_path):
    """pode_fsm(core.py nav_result)처럼: FollowPath abort마다 시도를 쓰고, 다 쓰면 NAV_ABORTED."""
    p = start(harness, tmp_path, robots=LONG, faults=[
        {"at_s": 0, "robot": "pode1", "type": "nav_abort", "count": 1}])
    truth = watch_truth(p)
    assert wait_until(lambda: p.states, 5.0)
    sent = time.monotonic()
    res = result_of(p.goal("O_Q")).result
    took = time.monotonic() - sent
    assert (res.success, res.reason) == (False, MoveTo.Result.REASON_NAV_ABORTED)
    assert RECOVERING in states_since(p, sent)
    # 배선만 본다. 시도 수와 후진 깊이는 test_recovery.py가 고정한다.
    # 걸린 시간은 중단이 적어도 두 번(각 0.2 s)이었다는 것만 보인다
    assert took >= 3 * 0.2 - 0.1, took
    # 보고 표본으로 본 위치가 처음 중단한 자리(0.2 s * 0.2 m/s) + 0.02 m를 넘지 않는다
    assert max(along(truth)) <= 0.04 + 0.02
    assert result_of(p.goal("O_Q"), 30.0).result.success is True, "one fault, one goal"


def test_without_attempts_a_nav_abort_ends_the_goal_at_once(harness, tmp_path):
    p = start(harness, tmp_path, robots=LONG, node=NO_RECOVERY, faults=[
        {"at_s": 0, "robot": "pode1", "type": "nav_abort", "count": 1}])
    assert wait_until(lambda: p.states, 5.0)
    sent = time.monotonic()
    res = result_of(p.goal("O_Q")).result
    assert res.reason == MoveTo.Result.REASON_NAV_ABORTED
    assert time.monotonic() - sent < 0.6
    time.sleep(0.3)
    assert RECOVERING not in states_since(p, sent)


def test_the_battery_is_90_without_a_low_battery_fault(harness, tmp_path):
    p = start(harness, tmp_path)
    assert wait_until(lambda: len(p.states) >= 3, 5.0)
    assert {s.battery for _, s in p.states} == {90.0}


def test_a_low_battery_drops_and_charges_back_at_the_parking_spot(harness, tmp_path):
    """P-1은 주차(충전) 자리다. 서 있으면 duration_s 동안 10에서 90으로 다시 찬다."""
    p = start(harness, tmp_path, faults=[
        {"type": "low_battery", "robot": "pode1", "at_s": 1.0, "duration_s": 2.0}])
    assert wait_until(lambda: any(s.battery < 20.0 for _, s in p.states), 5.0)
    assert wait_until(lambda: p.states[-1][1].battery == 90.0, 5.0)
    levels = [s.battery for _, s in p.states]
    low = levels.index(min(levels))
    assert levels[0] == 90.0 and min(levels) < 20.0
    assert levels[low:] == sorted(levels[low:])  # 서 있는 동안 계속 찬다
    assert any(20.0 < v < 80.0 for v in levels[low:])


# ---- 관제가 시키는 물러나기(계약 0.9-draft. path는 자유바닥) ------------------------------


def _retreat(p, distance_m, speed_mps=0.1, path=()):
    from fleet_interfaces.action import Retreat
    client = ActionClient(p.node, Retreat, CONTRACT_OBJ.name("retreat", pode="pode1"))
    assert client.wait_for_server(10.0)
    goal = Retreat.Goal(distance_m=distance_m, speed_mps=speed_mps)
    for x, y in path:
        pose = Pose()
        pose.position.x, pose.position.y = x, y
        goal.path.append(pose)
    fut = client.send_goal_async(goal)
    assert wait_until(fut.done, 5.0) and fut.result().accepted
    return fut.result()


def test_a_retreat_ends_the_move_and_backs_straight_up_facing_the_same_way(harness, tmp_path):
    p = start(harness, tmp_path, robots=LONG)
    truth = watch_truth(p)
    assert wait_until(lambda: p.states, 5.0)
    move = p.goal("O_Q")
    assert wait_until(lambda: max(along(truth), default=0.0) > 0.4, 10.0)
    yaw = p.states[-1][1].pose.theta
    handle = _retreat(p, 0.15)
    assert result_of(move).result.reason == MoveTo.Result.REASON_CANCELED
    peak = max(along(truth))
    res = result_of(handle).result
    assert (res.success, res.reason) == (True, "")
    assert peak - along(truth)[-1] == pytest.approx(0.15, abs=0.03)
    assert p.states[-1][1].pose.theta == pytest.approx(yaw, abs=1e-6), "it backs, not turns"
    assert RobotState.STATE_MOVING in states_since(p)


def test_a_robot_behind_ends_a_retreat_with_obstacle_behind(harness, tmp_path):
    from fake_robots.common import TRUTH_TOPIC
    from fleet_interfaces.action import Retreat
    robots = {**LONG, "pode2": {"start": "P-3"}}
    p = start(harness, tmp_path, robots=robots)
    truth = watch_truth(p)
    other = p.node.create_publisher(RobotState, TRUTH_TOPIC.format(robot="pode2"),
                                    to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    assert wait_until(lambda: p.states and truth, 5.0)
    x, y = SITE.node_pose("P-1")
    (x1, y1) = SITE.node_pose("O_Q")
    n = math.dist((x, y), (x1, y1))
    bx, by = x - 0.2 * (x1 - x) / n, y - 0.2 * (y1 - y) / n  # 뒤 0.2 m, 몸 둘은 0.16 m
    p.node.create_timer(0.05, lambda: other.publish(RobotState(
        robot_id="pode2", pose=Pose2D(x=bx, y=by))))
    time.sleep(0.5)
    res = result_of(_retreat(p, 0.15)).result
    assert (res.success, res.reason) == (False, Retreat.Result.REASON_OBSTACLE_BEHIND)
    assert math.dist((truth[-1][1], truth[-1][2]), (x, y)) < 0.05, "it stopped before the robot"


def test_a_lost_heartbeat_ends_a_retreat_with_a_contract_reason(harness, tmp_path):
    """Retreat 결과 reason은 계약의 값만 쓴다(heartbeat가 끊기면 FAILED)."""
    from fleet_interfaces.action import Retreat
    p = start(harness, tmp_path, heartbeat_timeout_s=0.5, robots=LONG)
    assert wait_until(lambda: p.states, 5.0)
    res = result_of(_retreat(p, 0.3, speed_mps=0.05)).result
    assert (res.success, res.reason) == (False, Retreat.Result.REASON_FAILED)


def _drive_out(p, truth, metres):
    """P-1에서 O_Q 쪽으로 metres 넘게 간 뒤 그 자리(진실 자세)를 돌려준다. 이동은 아직 열려 있다."""
    move = p.goal("O_Q")
    assert wait_until(lambda: max(along(truth), default=0.0) > metres, 10.0)
    return move, (truth[-1][1], truth[-1][2])


def test_the_fake_reverses_a_path_at_the_fleet_retreat_speed():
    """path 후진은 retreat_speed_mps로 보내고 시간도 그것으로 재므로, 가짜도 같은 속도로 제한한다."""
    assert REVERSE_SPEED_MPS == load_params().retreat_speed_mps


def test_a_retreat_with_a_path_backs_along_it_round_the_corner(harness, tmp_path):
    """path는 지나온 길을 거꾸로 적은 것이다. 첫 점은 로봇 자리, 끝 점은 설 곳. 로봇은 돌지
    않고 꺾인 곳까지 간 뒤 다음 선분을 따라 끝 점에 선다. 속도는 실물(FollowPathReverse)처럼
    REVERSE_SPEED_MPS(0.05 m/s)를 넘지 않는다."""
    p = start(harness, tmp_path, robots=LONG)
    truth = watch_truth(p)
    assert wait_until(lambda: p.states and truth, 5.0)
    move, here = _drive_out(p, truth, 0.1)
    yaw = p.states[-1][1].pose.theta
    corner, end = SITE.node_pose("P-1"), SITE.node_pose("P-2")
    length = math.dist(here, corner) + math.dist(corner, end)
    sent = time.monotonic()
    handle = _retreat(p, length, speed_mps=0.2, path=[here, corner, end])
    assert result_of(move).result.reason == MoveTo.Result.REASON_CANCELED
    res = result_of(handle, 30.0).result
    took = time.monotonic() - sent
    assert (res.success, res.reason) == (True, "")
    assert math.dist((truth[-1][1], truth[-1][2]), end) < 0.02
    passed = min(math.dist((x, y), corner) for w, x, y in truth if w >= sent)
    assert passed < 0.02, "it went through the corner, not straight to the end"
    assert took == pytest.approx(length / REVERSE_SPEED_MPS, abs=1.5), (
        "0.2 m/s asked, the reverse cap driven")
    assert p.states[-1][1].pose.theta == pytest.approx(yaw, abs=1e-6), "it backs, not turns"


def test_a_path_retreat_starts_from_the_point_of_the_path_nearest_the_robot(harness, tmp_path):
    """실물 pode_fsm처럼 제 자리를 path에 투영해 거기서부터 간다. 이미 지난 앞 점으로 되돌아
    가지 않는다."""
    p = start(harness, tmp_path, robots=LONG)
    truth = watch_truth(p)
    assert wait_until(lambda: p.states and truth, 5.0)
    move, _ = _drive_out(p, truth, 0.1)
    corner = SITE.node_pose("P-1")
    (x1, y1) = SITE.node_pose("O_Q")
    n = math.dist(corner, (x1, y1))

    def out(d):
        return (corner[0] + d * (x1 - corner[0]) / n, corner[1] + d * (y1 - corner[1]) / n)
    handle = _retreat(p, 0.5, speed_mps=0.05, path=[out(0.6), out(0.4), corner])
    result_of(move)
    sent = time.monotonic()
    reached = max(along(truth))
    res = result_of(handle, 30.0).result
    assert (res.success, res.reason) == (True, "")
    after = [d for (w, _, _), d in zip(truth, along(truth), strict=True) if w >= sent]
    assert max(after) <= reached + 0.01, "it went forward to the first points"
    assert math.dist((truth[-1][1], truth[-1][2]), corner) < 0.02


def test_a_path_retreat_at_its_end_already_fails(harness, tmp_path):
    from fleet_interfaces.action import Retreat
    p = start(harness, tmp_path, robots=LONG)
    truth = watch_truth(p)
    assert wait_until(lambda: p.states and truth, 5.0)
    here = SITE.node_pose("P-1")
    res = result_of(_retreat(p, 0.4, path=[SITE.node_pose("P-3"), here])).result
    assert (res.success, res.reason) == (False, Retreat.Result.REASON_FAILED)


def _frame_at_p6():
    """P-1에서 O_Q 쪽(u)과 그 왼쪽(v)으로 잰 점."""
    (x0, y0), (x1, y1) = SITE.node_pose("P-1"), SITE.node_pose("O_Q")
    n = math.dist((x0, y0), (x1, y1))
    ux, uy = (x1 - x0) / n, (y1 - y0) / n
    return lambda u, v: (x0 + u * ux - v * uy, y0 + u * uy + v * ux)


def test_a_path_retreat_whose_end_is_beside_the_robot_fails(harness, tmp_path):
    """실물처럼 남은 길은 제 자리를 투영한 점부터 끝까지 잰다. 끝 점 0.1 m
    옆의 로봇은 남은 길이 0이라 FAILED이고 움직이지 않는다."""
    from fleet_interfaces.action import Retreat
    p = start(harness, tmp_path, robots=LONG)
    truth = watch_truth(p)
    assert wait_until(lambda: p.states and truth, 5.0)
    at = _frame_at_p6()
    res = result_of(_retreat(p, 0.5, path=[at(0.0, 0.5), at(0.0, 0.1)])).result
    assert (res.success, res.reason) == (False, Retreat.Result.REASON_FAILED)
    assert math.dist((truth[-1][1], truth[-1][2]), at(0.0, 0.0)) < 1e-6


def test_a_path_retreat_as_near_two_segments_takes_the_earlier_one(harness, tmp_path):
    """두 선분이 똑같이 가까우면 실물(Polyline.project)처럼 앞 선분이다. 접힌
    path를 처음부터 끝까지 간다."""
    p = start(harness, tmp_path, robots=LONG)
    truth = watch_truth(p)
    assert wait_until(lambda: p.states and truth, 5.0)
    at = _frame_at_p6()
    sent = time.monotonic()
    fold = [at(0.0, 0.02), at(0.15, 0.02), at(0.15, -0.02), at(0.0, -0.02)]
    res = result_of(_retreat(p, 0.4, speed_mps=0.05, path=fold), 30.0).result
    assert (res.success, res.reason) == (True, "")
    far = max(math.dist((x, y), at(0.0, 0.0)) for w, x, y in truth if w >= sent)
    assert far > 0.14, "it went round the fold, not straight to the end"
    assert math.dist((truth[-1][1], truth[-1][2]), fold[-1]) < 0.02


def test_a_robot_on_the_path_ends_a_path_retreat_with_obstacle_behind(harness, tmp_path):
    from fake_robots.common import TRUTH_TOPIC
    from fleet_interfaces.action import Retreat
    robots = {**LONG, "pode2": {"start": "P-3"}}
    p = start(harness, tmp_path, robots=robots)
    truth = watch_truth(p)
    other = p.node.create_publisher(RobotState, TRUTH_TOPIC.format(robot="pode2"),
                                    to_ros_qos(CONTRACT_OBJ.qos("robot_state")))
    assert wait_until(lambda: p.states and truth, 5.0)
    corner, end = SITE.node_pose("P-1"), SITE.node_pose("P-3")
    n = math.dist(corner, end)
    bx, by = (corner[0] + 0.3 * (end[0] - corner[0]) / n,
              corner[1] + 0.3 * (end[1] - corner[1]) / n)  # 꺾인 뒤 0.3 m, 경로 위
    p.node.create_timer(0.05, lambda: other.publish(RobotState(
        robot_id="pode2", pose=Pose2D(x=bx, y=by))))
    time.sleep(0.5)
    here = (truth[-1][1], truth[-1][2])
    res = result_of(_retreat(p, n, speed_mps=0.2, path=[here, end]), 30.0).result
    assert (res.success, res.reason) == (False, Retreat.Result.REASON_OBSTACLE_BEHIND)
    assert math.dist((truth[-1][1], truth[-1][2]), (bx, by)) > 0.16 - 1e-6, "it stopped short"


def test_a_retreat_path_that_does_not_start_at_the_robot_fails(harness, tmp_path):
    from fleet_interfaces.action import Retreat
    p = start(harness, tmp_path, robots=LONG)
    truth = watch_truth(p)
    assert wait_until(lambda: p.states and truth, 5.0)
    far = [SITE.node_pose("P-3"), SITE.node_pose("P-2")]
    res = result_of(_retreat(p, 0.5, path=far)).result
    assert (res.success, res.reason) == (False, Retreat.Result.REASON_FAILED)
    assert math.dist((truth[-1][1], truth[-1][2]), SITE.node_pose("P-1")) < 1e-6


# ---- 운영 모드(SetMode) ----

def _set_mode(p, mode, request_id=""):
    from fleet_interfaces.srv import SetMode
    client = p.node.create_client(SetMode, CONTRACT_OBJ.name("robot_set_mode", robot="pode1"))
    assert client.wait_for_service(10.0)
    fut = client.call_async(SetMode.Request(request_id=request_id, mode=mode))
    assert wait_until(fut.done, 5.0)
    return fut.result()


def test_mode_starts_unknown_and_set_mode_normal_shows_in_state(harness, tmp_path):
    p = start(harness, tmp_path, mode=None)
    assert wait_until(lambda: p.states, 5.0)
    assert p.states[-1][1].mode == "UNKNOWN"
    res = _set_mode(p, "NORMAL", "r1")
    assert res.accepted and res.request_id == "r1"
    assert wait_until(lambda: p.states[-1][1].mode == "NORMAL", 5.0)


def test_set_mode_rejects_an_unknown_mode(harness, tmp_path):
    p = start(harness, tmp_path, mode=None)
    res = _set_mode(p, "FAST", "r2")
    assert not res.accepted and res.reason == "MODE_MISMATCH" and "FAST" in res.detail
    assert wait_until(lambda: p.states, 5.0)
    assert p.states[-1][1].mode == "UNKNOWN"


def test_set_mode_answers_a_repeated_request_id_the_same(harness, tmp_path):
    p = start(harness, tmp_path, mode=None)
    first = _set_mode(p, "TEST", "same")
    again = _set_mode(p, "BOGUS", "same")
    assert first.accepted and again.accepted and again.reason == first.reason
    assert wait_until(lambda: p.states and p.states[-1][1].mode == "TEST", 5.0)


def test_a_move_or_dock_before_set_mode_ends_with_mode_mismatch_in_place(harness, tmp_path):
    """IR-72: 모드를 받기 전 주행 · 도킹 목표는 움직이지 않고 MODE_MISMATCH로 끝낸다."""
    p = start(harness, tmp_path, mode=None)
    assert wait_until(lambda: p.states, 5.0)
    handle = p.goal("O_Q")
    assert handle.accepted
    out = result_of(handle, 5.0)
    assert out.status == GoalStatus.STATUS_ABORTED
    assert (out.result.success, out.result.reason) == (False, "MODE_MISMATCH")
    fut = p.dock.send_goal_async(Dock.Goal(dock_id="WORK"))
    assert wait_until(fut.done, 5.0)
    out = result_of(fut.result(), 5.0)
    assert out.status == GoalStatus.STATUS_ABORTED and out.result.success is False
    assert {s.state for _, s in p.states} == {RobotState.STATE_IDLE}
    last = p.states[-1][1]
    assert math.dist((last.pose.x, last.pose.y), SITE.node_pose("P-1")) < 1e-3
    assert _set_mode(p, "NORMAL", "m1").accepted
    assert p.goal("O_Q").accepted
    assert wait_until(lambda: p.states[-1][1].state == RobotState.STATE_MOVING, 5.0)


def test_state_carries_the_admin_fields_like_pode_fsm(harness, tmp_path):
    """실물 pode_fsm처럼 켜질 때 만든 boot_id, 잠김, 강제 없음, 마지막으로 받은 요청 번호를 싣는다."""
    p = start(harness, tmp_path, mode=None)
    assert wait_until(lambda: p.states, 5.0)
    first = p.states[-1][1]
    assert len(first.boot_id) == 36 and first.lock and list(first.forced) == []
    assert first.last_request_id == ""
    assert _set_mode(p, "TEST", "r9").accepted
    assert wait_until(lambda: p.states[-1][1].last_request_id == "r9", 5.0)
    assert p.states[-1][1].boot_id == first.boot_id
