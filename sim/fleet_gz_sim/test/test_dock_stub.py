"""sim_dock_stub: 기본 꺼짐, 격리된 시뮬의 Gazebo 시각에서만 켜진다. 실물 bringup에서는 안 닿는다.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest
from fleet_gz_sim.dock_stand_in import dock_stub_problems, require_dock_stub_allowed

REPO = Path(__file__).resolve().parents[3]
ISOLATED = {"ROS_DOMAIN_ID": "97", "ROS_AUTOMATIC_DISCOVERY_RANGE": "LOCALHOST",
            "RMW_IMPLEMENTATION": "rmw_fastrtps_cpp"}
ROBOT_NETWORK = {"ROS_DOMAIN_ID": "6", "ROS_AUTOMATIC_DISCOVERY_RANGE": "SUBNET"}


def test_allowed_only_on_sim_time_in_an_isolated_sim(tmp_path):
    assert dock_stub_problems(True, ISOLATED, workdir=tmp_path) == []
    assert any("use_sim_time" in p for p in dock_stub_problems(False, ISOLATED))


def test_the_robot_network_blocks_the_stub_even_on_sim_time():
    found = dock_stub_problems(True, ROBOT_NETWORK)
    assert any("ROS_DOMAIN_ID" in p for p in found)
    assert any("LOCALHOST" in p for p in found)
    with pytest.raises(RuntimeError, match="sim_dock_stub"):
        require_dock_stub_allowed(True, ROBOT_NETWORK)


def test_a_wall_clock_run_blocks_the_stub_even_when_isolated():
    with pytest.raises(RuntimeError, match="use_sim_time"):
        require_dock_stub_allowed(False, ISOLATED)


def test_the_loaded_rmw_and_fast_dds_files_count(tmp_path):
    with pytest.raises(RuntimeError, match="rmw_cyclonedds_cpp"):
        require_dock_stub_allowed(True, ISOLATED, rmw="rmw_cyclonedds_cpp")
    (tmp_path / "DEFAULT_FASTRTPS_PROFILES.xml").write_text("<dds/>", encoding="utf-8")
    with pytest.raises(RuntimeError, match="DEFAULT_FASTRTPS_PROFILES.xml"):
        require_dock_stub_allowed(True, ISOLATED, workdir=tmp_path)


# ---- 실물 bringup은 대역에 닿지 않는다 ----

# 따옴표 친 패키지 이름은 패키지 사용이고, 설명 글은 언급해도 된다
STUB_WORDS = ("sim_dock_stub", "dock_stub", "sim_stand_in", "\"fleet_gz_sim\"", "'fleet_gz_sim'")


def real_launch_files() -> list[Path]:
    """실물 실행의 시작점인 launch 파일: PC bringup, 포함하는 가짜들, pode."""
    found = sorted((REPO / "bringup").rglob("*.launch.py"))
    found += sorted((REPO / "sim" / "fake_robots" / "launch").glob("*.launch.py"))
    found += sorted((REPO / "pode").glob("*/launch/*.launch.py"))
    return found


def test_no_real_launch_file_names_the_stub():
    files = real_launch_files()
    assert any(f.name == "pc.launch.py" for f in files)
    assert any(f.name == "pode_fsm.launch.py" for f in files)
    for path in files:
        text = path.read_text(encoding="utf-8")
        for word in STUB_WORDS:
            assert word not in text, f"{path.relative_to(REPO)} mentions {word}"


def test_the_bringup_package_does_not_depend_on_the_sim():
    text = (REPO / "bringup" / "iponic_bringup" / "package.xml").read_text(encoding="utf-8")
    assert "fleet_gz_sim" not in text


def test_passing_sim_dock_stub_to_the_pc_bringup_starts_nothing_from_the_sim():
    """ros2 launch는 선언 안 한 인자를 조용히 받는다. 이 인자가 아무것도 바꾸지 않아야 한다."""
    launch = pytest.importorskip("launch")
    pytest.importorskip("ament_index_python")  # ROS가 없으면 launch 폴더가 빈 패키지로 잡힌다
    import importlib.util

    from ament_index_python.packages import PackageNotFoundError, get_package_share_directory
    try:
        get_package_share_directory("fake_robots")
    except PackageNotFoundError:
        pytest.skip("fake_robots is not installed")
    path = REPO / "bringup" / "iponic_bringup" / "launch" / "pc.launch.py"
    spec = importlib.util.spec_from_file_location("pc_launch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def made(**overrides):
        context = launch.LaunchContext()
        *args, setup = module.generate_launch_description().entities
        for action in args:
            action.visit(context)
        context.launch_configurations.update(overrides)
        return setup.execute(context)

    def describe(actions) -> str:
        return repr([(type(a).__name__, vars(a)) for a in actions])

    assert "sim_dock_stub" not in {a.name for a in module.generate_launch_description().entities
                                   if type(a).__name__ == "DeclareLaunchArgument"}
    plain = made()
    stubbed = made(sim_dock_stub="true")
    assert len(stubbed) == len(plain)
    for word in STUB_WORDS:
        assert word not in describe(stubbed)


# ---- 노드는 무엇이 띄웠든 스스로 거부한다 ----

@pytest.fixture
def ros(monkeypatch, tmp_path):
    rclpy = pytest.importorskip("rclpy")
    pytest.importorskip("fake_robots")
    for name, value in ISOLATED.items():
        monkeypatch.setenv(name, value)
    for name in ("ROS_STATIC_PEERS", "ROS_DISCOVERY_SERVER", "FASTRTPS_DEFAULT_PROFILES_FILE",
                 "FASTDDS_DEFAULT_PROFILES_FILE", "FASTDDS_ENVIRONMENT_FILE",
                 "FASTDDS_BUILTIN_TRANSPORTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    if rclpy.get_rmw_implementation_identifier() != "rmw_fastrtps_cpp":
        pytest.skip("needs rmw_fastrtps_cpp")
    rclpy.init()
    yield rclpy
    rclpy.try_shutdown()


def stand_in(rclpy, **params):
    from fleet_gz_sim.stand_in_node import SimStandIn
    from rclpy.parameter import Parameter
    return SimStandIn(parameter_overrides=[Parameter(k, value=v) for k, v in params.items()])


def test_the_stand_in_serves_no_dock_unless_asked(ros):
    node = stand_in(ros, use_sim_time=True)
    try:
        assert node.dock_servers == []
    finally:
        node.destroy_node()


def test_the_stand_in_refuses_the_stub_on_the_wall_clock(ros):
    with pytest.raises(RuntimeError, match="use_sim_time"):
        stand_in(ros, dock_stub=True)


def test_the_stand_in_refuses_the_stub_outside_the_sim_domains(ros, monkeypatch):
    # 컨텍스트는 격리된 도메인에서 열렸고 검사만 이 값을 본다
    monkeypatch.setenv("ROS_DOMAIN_ID", "42")
    with pytest.raises(RuntimeError, match="ROS_DOMAIN_ID"):
        stand_in(ros, dock_stub=True, use_sim_time=True)


def test_the_stub_answers_only_while_gazebo_time_runs():
    """/clock이 없으면(Gazebo 꺼짐) 도크 목표는 성공하지 않고 실패한다."""
    from fleet_gz_sim.dock_stand_in import stub_may_answer
    assert stub_may_answer(ros_time_active=True, now_s=12.0)
    assert not stub_may_answer(ros_time_active=False, now_s=12.0)
    assert not stub_may_answer(ros_time_active=True, now_s=0.0)


def test_a_stalled_clock_counts_as_stopped():
    """한 번 돌다 멈춘 /clock은 마지막 값을 유지하므로 대역이 알아채야 한다."""
    from fleet_gz_sim.dock_stand_in import ClockWatch
    watch = ClockWatch(limit_s=5.0)
    assert not watch.stalled(sim_now=10.0, wall_now=100.0)
    assert not watch.stalled(sim_now=10.5, wall_now=104.0)
    assert not watch.stalled(sim_now=10.5, wall_now=108.9)
    assert watch.stalled(sim_now=10.5, wall_now=109.1)
    assert not watch.stalled(sim_now=10.6, wall_now=109.2)  # runs again


def test_a_dock_ends_only_after_gazebo_time_moved():
    """duration_s 0이어도 목표 전에 멈춘 시계에서 성공하면 안 된다.
    시계가 움직이거나 ClockWatch가 멈춤으로 볼 때까지 기다린다.
    """
    from fleet_gz_sim.dock_stand_in import dock_done
    assert not dock_done(elapsed=0.0, duration=0.0)
    assert dock_done(elapsed=0.004, duration=0.0)
    assert not dock_done(elapsed=1.9, duration=2.0)
    assert dock_done(elapsed=2.0, duration=2.0)


def test_the_stub_keeps_gazebo_time_once_started(ros):
    """use_sim_time을 나중에 끄면 대역이 벽시계에 놓인다."""
    from ament_index_python.packages import get_package_share_directory
    from rclpy.parameter import Parameter
    scenario = f"{get_package_share_directory('fake_robots')}/scenarios/basic_orders.yaml"
    node = stand_in(ros, dock_stub=True, use_sim_time=True, scenario_file=scenario)
    try:
        [result] = node.set_parameters([Parameter("use_sim_time", value=False)])
        assert not result.successful
        assert node.get_parameter("use_sim_time").value is True
    finally:
        node.destroy_node()


def test_the_stand_in_serves_every_dock_when_allowed(ros):
    from ament_index_python.packages import get_package_share_directory
    scenario = f"{get_package_share_directory('fake_robots')}/scenarios/basic_orders.yaml"
    node = stand_in(ros, dock_stub=True, use_sim_time=True, scenario_file=scenario)
    try:
        assert len(node.dock_servers) == 3
    finally:
        node.destroy_node()


class _Handle:
    """SimStandIn._dock이 쓰는 도크 목표 핸들의 최소 대역."""

    def __init__(self, dock_id):
        from types import SimpleNamespace
        self.request = SimpleNamespace(dock_id=dock_id)
        self.is_cancel_requested = False
        self.ended = ""

    def abort(self):
        self.ended = "aborted"

    def succeed(self):
        self.ended = "succeeded"

    def canceled(self):
        self.ended = "canceled"

    def publish_feedback(self, feedback):
        pass


class _WallClock:
    """루프가 잘 때만 움직이는 벽시계. 루프가 고장나면 걸리지 않고 실패하도록 상한을 둔다."""

    def __init__(self, cap: int = 2000):
        self.t = 0.0
        self.sleeps = 0
        self.cap = cap

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        assert self.sleeps <= self.cap, "the dock loop did not end"
        self.t += seconds


def _docking_stub(ros, monkeypatch, sim_of_wall, duration=0.0):
    """로봇이 WORK 도크에 있는 대역. Gazebo 시각은 루프의 sleep으로 움직이는 _WallClock이고 실제 시간은 안 흐른다."""
    from types import SimpleNamespace

    from ament_index_python.packages import get_package_share_directory
    from fleet_gz_sim import stand_in_node
    scenario = f"{get_package_share_directory('fake_robots')}/scenarios/basic_orders.yaml"
    node = stand_in(ros, dock_stub=True, use_sim_time=True, scenario_file=scenario)
    node._duration = duration
    wall = _WallClock()
    monkeypatch.setattr(stand_in_node, "time",
                        SimpleNamespace(monotonic=wall.monotonic, sleep=wall.sleep))
    monkeypatch.setattr(stand_in_node, "stub_may_answer", lambda active, now: True)
    monkeypatch.setattr(node, "_now", lambda: sim_of_wall(wall.t))
    x, y = node._site.node_pose(node._site.stations["WORK"].dock)[:2]
    node._pose["pode1"] = (x, y, 0.0)
    return node, wall


def _dock(node):
    handle = _Handle("WORK")
    result = node._dock("pode1", handle)
    return result.success, handle.ended


def test_the_dock_loop_fails_a_goal_on_a_clock_that_stopped_before_it(ros, monkeypatch):
    """dock_done만이 아니라 _dock 루프 자체."""
    from fleet_gz_sim.stand_in_node import CLOCK_STALL_S
    node, wall = _docking_stub(ros, monkeypatch, lambda wall_s: 12.0)
    try:
        assert _dock(node) == (False, "aborted")
        assert wall.t > CLOCK_STALL_S, "failed by ClockWatch, not before"
    finally:
        node.destroy_node()


def test_the_dock_loop_succeeds_once_a_stopped_clock_moves_again(ros, monkeypatch):
    """목표 뒤 벽 2초 동안 Gazebo 시각이 서 있다가 흐른다: 루프가 기다리다 duration_s가 지나면 끝난다."""
    node, wall = _docking_stub(ros, monkeypatch, lambda wall_s: 12.0 + max(0.0, wall_s - 2.0),
                               duration=1.0)
    try:
        assert _dock(node) == (True, "succeeded")
        assert 3.0 <= wall.t < 3.1
    finally:
        node.destroy_node()


def test_the_dock_loop_fails_a_goal_when_the_clock_stops_partway(ros, monkeypatch):
    from fleet_gz_sim.stand_in_node import CLOCK_STALL_S
    node, wall = _docking_stub(ros, monkeypatch, lambda wall_s: 12.0 + min(wall_s, 0.5),
                               duration=2.0)
    try:
        assert _dock(node) == (False, "aborted")
        assert wall.t > 0.5 + CLOCK_STALL_S
    finally:
        node.destroy_node()


def test_a_dock_goal_fails_at_once_without_gazebo_time(ros):
    """/clock이 없으면 루프 전에 stub_may_answer 검사가 거부한다."""
    from ament_index_python.packages import get_package_share_directory
    scenario = f"{get_package_share_directory('fake_robots')}/scenarios/basic_orders.yaml"
    node = stand_in(ros, dock_stub=True, use_sim_time=True, scenario_file=scenario)
    try:
        assert node._now() == 0.0
        assert _dock(node) == (False, "aborted")
    finally:
        node.destroy_node()


# ---- 주차 칸 마커 도킹: 대역이 cmd_vel로 로봇을 칸에 넣는다 ----

class _ParkHandle(_Handle):
    def __init__(self, dock_id):
        super().__init__(dock_id)
        self.phases = []

    def publish_feedback(self, feedback):
        self.phases.append(feedback.phase)

    def canceled(self):  # rclpy: is_cancel_requested는 CANCELING 상태일 때만 참이다
        super().canceled()
        self.is_cancel_requested = False


class _Wheels:
    """cmd_vel 발행자 대역: 받은 명령을 기억하고, 루프가 잘 때 그 명령으로 실제 위치를 옮긴다."""

    def __init__(self):
        self.sent = []
        self.stuck = False  # 참이면 바퀴가 헛돈다(실제 위치는 그대로, 보고는 계속 온다)
        self.truth_until = float("inf")  # 이 Gazebo 시각 뒤로는 실제 위치 보고가 끊긴다

    def publish(self, msg):
        self.sent.append((msg.linear.x, msg.angular.z))


def _parking_stub(ros, monkeypatch, start_node="E-1", sim_of_wall=lambda wall_s: 12.0 + wall_s):
    import math
    from types import SimpleNamespace

    from ament_index_python.packages import get_package_share_directory
    from fleet_gz_sim import stand_in_node
    scenario = f"{get_package_share_directory('fake_robots')}/scenarios/basic_orders.yaml"
    node = stand_in(ros, dock_stub=True, use_sim_time=True, scenario_file=scenario)
    if not hasattr(node._site, "fronts"):
        node.destroy_node()
        pytest.skip("this fleet_core has no dock_markers (team S7-2 not merged)")
    wall, wheels = _WallClock(), _Wheels()
    node._cmd["pode1"] = wheels

    def sleep(seconds):
        dt = sim_of_wall(wall.t + seconds) - sim_of_wall(wall.t)
        wall.sleep(seconds)
        now = sim_of_wall(wall.t)
        if now > wheels.truth_until:
            return
        node._pose_at["pode1"] = now
        if wheels.sent and not wheels.stuck:
            v, w = wheels.sent[-1]
            x, y, yaw = node._pose["pode1"]
            node._pose["pode1"] = (x + v * math.cos(yaw) * dt, y + v * math.sin(yaw) * dt,
                                   yaw + w * dt)

    monkeypatch.setattr(stand_in_node, "time", SimpleNamespace(monotonic=wall.monotonic,
                                                               sleep=sleep))
    monkeypatch.setattr(stand_in_node, "stub_may_answer", lambda active, now: True)
    monkeypatch.setattr(node, "_now", lambda: sim_of_wall(wall.t))
    node.said = []
    logger = SimpleNamespace(info=node.said.append, warn=node.said.append)
    monkeypatch.setattr(node, "get_logger", lambda: logger)
    x, y = node._site.node_pose(start_node)
    node._pose["pode1"] = (x, y, -math.pi / 2)  # 앞 자리에서 남쪽 벽 마커를 본다
    node._pose_at["pode1"] = sim_of_wall(0.0)
    return node, wall, wheels


def test_a_parking_dock_drives_the_robot_into_the_spot(ros, monkeypatch):
    import math
    node, _wall, wheels = _parking_stub(ros, monkeypatch)
    try:
        handle = _ParkHandle("P-1")
        result = node._dock("pode1", handle)
        assert (result.success, handle.ended) == (True, "succeeded")
        assert handle.phases == ["APPROACH", "ALIGN", "DONE"]
        x, y, yaw = node._pose["pode1"]
        assert math.dist((x, y), node._site.node_pose("P-1")) < 0.01
        assert abs(math.remainder(yaw - math.pi / 2, math.tau)) < math.radians(3)
        assert wheels.sent[-1] == (0.0, 0.0)
        assert any(v < 0 for v, _w in wheels.sent), "backs into the spot"
        [line] = [m for m in node.said if m.startswith("PARK_DOCK ")]
        fields = dict(f.split("=") for f in line.split()[1:])
        assert fields["robot"] == "pode1" and fields["dock"] == "P-1" and fields["ok"] == "1"
        assert float(fields["min_wall_m"]) == pytest.approx(0.103 - 0.085, abs=0.01)
        assert float(fields["min_shelf_m"]) > float(fields["min_wall_m"])
    finally:
        node.destroy_node()


def test_a_cancelled_parking_dock_stops_the_wheels(ros, monkeypatch):
    node, wall, wheels = _parking_stub(ros, monkeypatch)
    try:
        handle = _ParkHandle("P-2")
        original = wheels.publish

        def publish(msg):
            original(msg)
            if len(wheels.sent) == 20:
                handle.is_cancel_requested = True
        wheels.publish = publish
        node._pose["pode1"] = (*node._site.node_pose("E-2"), node._pose["pode1"][2])
        result = node._dock("pode1", handle)
        assert (result.success, handle.ended) == (False, "canceled")
        assert len(wheels.sent) == 21 and wheels.sent[-1] == (0.0, 0.0)
        [line] = [m for m in node.said if m.startswith("PARK_DOCK ")]  # 끊겨도 틈은 남긴다
        assert "ok=0" in line.split() and "why=canceled" in line.split()
    finally:
        node.destroy_node()


def test_a_parking_dock_fails_when_gazebo_time_stops_and_stops_the_wheels(ros, monkeypatch):
    from fleet_gz_sim.stand_in_node import CLOCK_STALL_S
    node, wall, wheels = _parking_stub(ros, monkeypatch,
                                       sim_of_wall=lambda wall_s: 12.0 + min(wall_s, 0.5))
    try:
        result = node._dock("pode1", _ParkHandle("P-1"))
        assert result.success is False
        assert wall.t > 0.5 + CLOCK_STALL_S
        assert wheels.sent[-1] == (0.0, 0.0)
    finally:
        node.destroy_node()


def test_a_robot_that_cannot_move_fails_the_parking_dock_at_the_time_limit(ros, monkeypatch):
    """E-n은 P-n에서 0.137 m라 15 cm 판정만으로는 성공이 된다. 끝내지 못한 주차는 실패다."""
    from fleet_gz_sim.dock_stand_in import PARK_LIMIT_S
    node, wall, wheels = _parking_stub(ros, monkeypatch)
    wheels.stuck = True
    try:
        handle = _ParkHandle("P-1")
        result = node._dock("pode1", handle)
        assert (result.success, handle.ended) == (False, "aborted")
        assert PARK_LIMIT_S < wall.t < PARK_LIMIT_S + 0.1
        assert wheels.sent[-1] == (0.0, 0.0)
    finally:
        node.destroy_node()


def test_a_parking_dock_fails_when_the_truth_pose_stops_coming(ros, monkeypatch):
    """/clock은 흐르는데 실제 위치 보고만 끊기면 마지막 자세로 계속 돌지 않고 멈춘다."""
    from fleet_gz_sim.stand_in_node import TRUTH_STALE_S
    node, wall, wheels = _parking_stub(ros, monkeypatch)
    wheels.truth_until = 12.0 + 2.0  # 다가가기 끝, 회전하는 도중
    try:
        handle = _ParkHandle("P-1")
        result = node._dock("pode1", handle)
        assert (result.success, handle.ended) == (False, "aborted")
        assert 1.95 + TRUTH_STALE_S < wall.t < 2.0 + TRUTH_STALE_S + 0.1  # 마지막 보고 1.98 s
        assert wheels.sent[-1] == (0.0, 0.0)
    finally:
        node.destroy_node()


def test_each_truth_report_stamps_its_gazebo_time(ros, monkeypatch):
    """주차 도킹의 실제 위치 신선도 검사는 _on_truth가 적는 받은 시각을 본다."""
    from nav_msgs.msg import Odometry
    node, _wall, _wheels = _parking_stub(ros, monkeypatch)
    try:
        monkeypatch.setattr(node, "_now", lambda: 42.5)
        msg = Odometry()
        msg.pose.pose.position.x, msg.pose.pose.orientation.w = 0.3, 1.0
        node._on_truth("pode1", SimpleNamespace(publish=lambda _m: None), msg)
        assert node._pose_at["pode1"] == 42.5 and node._pose["pode1"][0] == 0.3
    finally:
        node.destroy_node()


def test_a_dock_that_is_neither_a_station_nor_a_parking_spot_is_refused(ros, monkeypatch):
    node, _wall, wheels = _parking_stub(ros, monkeypatch)
    try:
        handle = _ParkHandle("E-1")
        assert node._dock("pode1", handle).success is False
        assert handle.ended == "aborted" and wheels.sent == []
    finally:
        node.destroy_node()


# ---- 비상정지(contract 1.10): 도킹 중이면 바퀴를 세우고 실패로 끝낸다 ----

def _estop(active):
    from fleet_interfaces.msg import EStop
    return EStop(active=active, source=EStop.SOURCE_ADMIN)


@pytest.mark.parametrize("after", [5, 100, 300])
def test_an_estop_stops_a_parking_dock_at_once(ros, monkeypatch, after):
    """다가가기, 회전, 후진 어느 단계든 다음 명령은 0이고 풀려도 다시 붙지 않는다."""
    node, wall, wheels = _parking_stub(ros, monkeypatch)
    try:
        handle = _ParkHandle("P-1")
        original = wheels.publish

        def publish(msg):
            original(msg)
            if len(wheels.sent) == after:
                node._on_estop(_estop(True))
        wheels.publish = publish
        result = node._dock("pode1", handle)
        assert (result.success, handle.ended) == (False, "aborted")
        assert len(wheels.sent) == after + 1 and wheels.sent[-1] == (0.0, 0.0)
        [line] = [m for m in node.said if m.startswith("PARK_DOCK ")]
        assert "ok=0" in line.split() and "why=estop" in line.split()
        node._on_estop(_estop(False))
        assert len(wheels.sent) == after + 1
    finally:
        node.destroy_node()


def test_an_estop_between_the_check_and_the_command_sends_no_command(ros, monkeypatch):
    """속도를 계산하는 사이 비상정지가 와도 그 명령은 나가지 않는다."""
    from fleet_gz_sim import stand_in_node
    node, _wall, wheels = _parking_stub(ros, monkeypatch)
    real = stand_in_node.park_step

    def step(*args):
        node._on_estop(_estop(True))
        return real(*args)
    monkeypatch.setattr(stand_in_node, "park_step", step)
    try:
        assert node._dock("pode1", _ParkHandle("P-1")).success is False
        assert wheels.sent == [(0.0, 0.0)]
    finally:
        node.destroy_node()


def test_an_estop_ends_a_station_dock_and_refuses_new_ones(ros, monkeypatch):
    node, wall = _docking_stub(ros, monkeypatch, lambda wall_s: 12.0 + wall_s, duration=2.0)
    try:
        monkeypatch.setattr(_Handle, "publish_feedback",
                            lambda self, _fb: node._on_estop(_estop(True)))
        assert _dock(node) == (False, "aborted")
        assert wall.t < 0.1
        assert _dock(node) == (False, "aborted")
    finally:
        node.destroy_node()


def test_with_estop_required_docks_fail_until_a_release_arrives(ros, monkeypatch):
    from ament_index_python.packages import get_package_share_directory
    scenario = f"{get_package_share_directory('fake_robots')}/scenarios/basic_orders.yaml"
    node = stand_in(ros, dock_stub=True, use_sim_time=True, scenario_file=scenario,
                    estop_required=True)
    try:
        assert node._estopped()
        node._on_estop(_estop(False))
        assert not node._estopped()
    finally:
        node.destroy_node()


def test_the_stand_in_hosts_no_peer_nodes_unless_asked(ros):
    from fleet_gz_sim.stand_in_node import peer_nodes
    node = stand_in(ros, use_sim_time=True)
    try:
        assert peer_nodes(node) == []
    finally:
        node.destroy_node()


def test_the_stand_in_hosts_a_peer_node_for_every_robot_when_asked(ros):
    """다른 로봇의 몸을 costmap에 넣는 노드(임시, 주행 시험용)를 로봇마다 이 프로세스에 둔다."""
    pytest.importorskip("pode_peer_obstacles")
    from fleet_gz_sim.stand_in_node import peer_nodes
    node = stand_in(ros, use_sim_time=True, peer_obstacles=True)
    peers = peer_nodes(node)
    try:
        assert [peer.get_namespace() for peer in peers] == ["/pode1", "/pode2", "/pode3"]
        assert [peer.robot_id for peer in peers] == ["pode1", "pode2", "pode3"]
        assert all(peer.get_parameter("use_sim_time").value for peer in peers)
    finally:
        for each in (node, *peers):
            each.destroy_node()


def test_the_stand_in_hosts_no_plan_keep_nodes_unless_asked(ros):
    from fleet_gz_sim.stand_in_node import plan_keep_nodes
    node = stand_in(ros, use_sim_time=True)
    try:
        assert plan_keep_nodes(node) == []
    finally:
        node.destroy_node()


def test_the_stand_in_hosts_a_plan_keep_node_for_every_robot_when_asked(ros):
    """길 유지 노드(pode_plan_keep)를 로봇마다 이 프로세스에 둔다(DDS 참여자를 늘리지 않는다)."""
    pytest.importorskip("pode_plan_keep")
    from fleet_gz_sim.stand_in_node import plan_keep_nodes
    node = stand_in(ros, use_sim_time=True, plan_keep_nodes=True)
    keepers = plan_keep_nodes(node)
    try:
        assert [k.get_fully_qualified_name() for k in keepers] == [
            "/pode1/plan_keep", "/pode2/plan_keep", "/pode3/plan_keep"]
        assert [k.keep for k in keepers] == [True] * 3
        assert all(k.get_parameter("use_sim_time").value for k in keepers)
    finally:
        for each in (node, *keepers):
            each.destroy_node()


def test_the_stand_in_leaves_out_the_keepers_of_the_skipped_robots(ros):
    """plan_keep_skip에 적은 로봇(청소 로봇)은 길 유지 노드를 두지 않는다. 기본은 빈 값."""
    pytest.importorskip("pode_plan_keep")
    from fleet_gz_sim.stand_in_node import plan_keep_nodes
    node = stand_in(ros, use_sim_time=True, plan_keep_nodes=True, plan_keep_skip="pode3")
    keepers = plan_keep_nodes(node)
    try:
        assert [k.get_fully_qualified_name() for k in keepers] == [
            "/pode1/plan_keep", "/pode2/plan_keep"]
    finally:
        for each in (node, *keepers):
            each.destroy_node()
