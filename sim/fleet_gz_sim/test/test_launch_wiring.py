"""gz.launch.py: 격리 검사 후 배치의 월드, 지도, keepout으로 Pode 3대, 진짜 관제, 가짜 central과 팔을 잇는지 본다."""
import importlib.util
import math
import re
from pathlib import Path

import pytest
import yaml

launch = pytest.importorskip("launch")
rclpy = pytest.importorskip("rclpy")

LAUNCH = Path(__file__).parents[1] / "launch" / "gz.launch.py"
FAST_DDS = ("ROS_STATIC_PEERS", "RMW_IMPLEMENTATION", "ROS_DISCOVERY_SERVER",
            "FASTRTPS_DEFAULT_PROFILES_FILE", "FASTDDS_DEFAULT_PROFILES_FILE",
            "FASTDDS_ENVIRONMENT_FILE", "FASTDDS_BUILTIN_TRANSPORTS")
ROBOTS = ["pode1", "pode2", "pode3"]
STARTS = {"pode1": (0.13, 0.15, math.pi / 2), "pode2": (0.38, 0.15, math.pi / 2),
          "pode3": (1.85, 0.15, math.pi / 2)}  # gz_d2: P-1, P-2, P-3


@pytest.fixture
def gz(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("gz_launch", LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("ROS_DOMAIN_ID", "44")
    monkeypatch.setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "LOCALHOST")
    for name in FAST_DDS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "get_rmw_implementation_identifier", lambda: "rmw_fastrtps_cpp")
    return module


def run(gz, **overrides):
    """ros2 launch처럼 인자 기본값을 넣고(overrides로 바꾸고) OpaqueFunction을 실행한다."""
    context = launch.LaunchContext()
    *args, start = gz.generate_launch_description().entities
    for action in args:
        action.visit(context)
    context.launch_configurations.update(overrides)
    return start.execute(context)


def test_the_rmw_comes_from_rclpy():
    spec = importlib.util.spec_from_file_location("gz_launch_plain", LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.get_rmw_implementation_identifier is rclpy.get_rmw_implementation_identifier


def test_launch_reads_the_current_environment(gz, monkeypatch):
    monkeypatch.setenv("ROS_DOMAIN_ID", "6")
    with pytest.raises(RuntimeError, match="ROS_DOMAIN_ID"):
        run(gz)


def test_launch_checks_the_loaded_rmw(gz, monkeypatch):
    monkeypatch.setattr(gz, "get_rmw_implementation_identifier", lambda: "rmw_cyclonedds_cpp")
    with pytest.raises(RuntimeError, match="rmw_cyclonedds_cpp"):
        run(gz)


def test_launch_checks_the_working_directory(gz, tmp_path):
    (tmp_path / "DEFAULT_FASTRTPS_PROFILES.xml").write_text("<dds/>", encoding="utf-8")
    with pytest.raises(RuntimeError, match="DEFAULT_FASTRTPS_PROFILES.xml"):
        run(gz)


def test_the_launch_takes_a_layout_and_no_site_argument(gz):
    assert gz.ARGS["layout"][0] == "v7"
    assert "site" not in gz.ARGS and "traffic_mode" not in gz.ARGS
    # 마당 goal의 충돌 검사는 끌 수 없고, 고정 경로 셋은 fixed_line_collision_check로 정한다
    assert "nav_collision_check" not in gz.ARGS


# -- 배선: launch 동작 대신 만든 인자를 기록해 본다 --

KINDS = ("Node", "IncludeLaunchDescription", "PythonLaunchDescriptionSource", "ExecuteProcess",
         "GroupAction", "SetRemap", "SetParameter", "RegisterEventHandler", "OnProcessExit")


class Made:
    def __init__(self, kind, args, kwargs):
        self.kind, self.args, self.kw = kind, args, kwargs

    def flat(self):
        yield self
        if self.kind == "GroupAction":
            for child in self.args[0]:
                yield from (child.flat() if isinstance(child, Made) else [child])


def need(*packages):
    from ament_index_python.packages import PackageNotFoundError, get_package_share_directory
    for package in packages:
        try:
            get_package_share_directory(package)
        except PackageNotFoundError:
            pytest.skip(f"{package} is not installed")


@pytest.fixture
def made(gz, monkeypatch, tmp_path):
    from fleet_gz_sim import launch_parts
    need("pinky_description", "pode_nav_config", "pode_fsm", "fake_robots", "fleet_manager",
         "fleet_gz_sim")
    monkeypatch.setattr(launch_parts.tempfile, "gettempdir", lambda: str(tmp_path))
    for module in (gz, launch_parts):
        for kind in KINDS:
            if hasattr(module, kind):
                monkeypatch.setattr(module, kind, lambda *a, _k=kind, **kw: Made(_k, a, kw))
    return gz


def flat(actions):
    for a in actions:
        yield from (a.flat() if isinstance(a, Made) else [a])


def nodes(actions, executable=None):
    return [a for a in flat(actions) if isinstance(a, Made) and a.kind == "Node"
            and (executable is None or a.kw["executable"] == executable)]


def params(node) -> dict:
    out = {}
    for p in node.kw.get("parameters", []):
        out.update(p)
    return out


def includes(actions, launch_file):
    return [a for a in flat(actions) if isinstance(a, Made) and a.kind == "IncludeLaunchDescription"
            and str(a.args[0].args[0]).endswith(launch_file)]


def launch_args(include) -> dict:
    return dict(include.kw["launch_arguments"])


def after_wait(actions):
    [on_exit] = [a.args[0].kw["on_exit"] for a in flat(actions) if isinstance(a, Made)
                 and a.kind == "RegisterEventHandler" and callable(a.args[0].kw["on_exit"])]
    return on_exit(type("Exit", (), {"returncode": 0})(), None)


def scenario(name="gz_d2") -> str:
    from ament_index_python.packages import get_package_share_directory
    return str(Path(get_package_share_directory("fleet_gz_sim")) / "scenarios" / f"{name}.yaml")


def test_three_podes_start_on_the_parking_nodes_in_order(made):
    actions = run(made, layout="d2")
    spawned = {}
    for create in nodes(actions, "create"):
        a = create.kw["arguments"]
        spawned[a[a.index("-name") + 1]] = tuple(float(a[a.index(k) + 1])
                                                 for k in ("-x", "-y", "-Y"))
    assert spawned.keys() == STARTS.keys()
    for robot, pose in STARTS.items():
        assert spawned[robot] == pytest.approx(pose)
    navs = {launch_args(i)["namespace"]: launch_args(i)
            for i in includes(actions, "nav2.launch.py")}
    for robot, nav in navs.items():  # AMCL 시작 자세가 놓은 자리와 같다
        assert tuple(float(nav[k]) for k in ("initial_x", "initial_y", "initial_yaw")) == \
            pytest.approx(spawned[robot])


def test_the_test_layout_has_its_default_scenario_and_it_names_that_layout():
    path = Path(scenario("gz_d2_shelf"))
    assert path.is_file()
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["map"] == "d2_shelf"


@pytest.mark.parametrize("layout", ["d2", "d", "c", "d2_shelf"])
def test_each_layout_runs_its_world_maps_and_keepout_mask(made, layout):
    actions = run(made, layout=layout)
    [server] = [a for a in flat(actions) if isinstance(a, Made) and a.kind == "ExecuteProcess"
                and "-s" in a.kw["cmd"]]
    assert server.kw["cmd"][-1].endswith(f"worlds/arena_{layout}.sdf")
    navs = [launch_args(i) for i in includes(actions, "nav2.launch.py")]
    assert len(navs) == 3
    for nav in navs:
        assert nav["map"].endswith(f"maps/arena_{layout}.yaml")
        assert nav["map_fine"].endswith(f"maps/arena_{layout}_fine.yaml")
        assert nav["keepout_mask"].endswith(f"maps/arena_{layout}_keepout.yaml")
        assert Path(nav["keepout_mask"]).is_file()


def test_keepout_can_be_left_off_for_a_comparison(made):
    navs = [launch_args(i) for i in includes(run(made, keepout="false"), "nav2.launch.py")]
    assert [nav["keepout_mask"] for nav in navs] == ["", "", ""]


# ---- 가운데 통로 갈래: 5 cm 지도 대신 고른 지도, global costmap 덮어쓰기 ----
@pytest.mark.parametrize("variant", ["a", "b", "ab", "a1"])
def test_nav_map_variant_gives_every_robot_that_costmap_map_only(made, variant):
    actions = run(made, layout="v7", nav_map_variant=variant)
    [server] = [a for a in flat(actions) if isinstance(a, Made) and a.kind == "ExecuteProcess"
                and "-s" in a.kw["cmd"]]
    assert server.kw["cmd"][-1].endswith("worlds/arena_v7.sdf")
    navs = [launch_args(i) for i in includes(actions, "nav2.launch.py")]
    assert len(navs) == 3
    for nav in navs:
        assert nav["map"].endswith(f"maps/arena_v7_{variant}.yaml")
        assert Path(nav["map"]).is_file()
        assert nav["map_fine"].endswith("maps/arena_v7_fine.yaml")
        assert nav["keepout_mask"].endswith("maps/arena_v7_keepout.yaml")


def test_nav_map_variant_is_empty_by_default_and_refuses_a_layout_without_it(made):
    from fleet_gz_sim.fleet_setup import ScenarioUnfit
    assert made.ARGS["nav_map_variant"][0] == ""
    # 비면 v7은 1 cm 지도(갈래 a1), base는 5 cm 지도
    navs = [launch_args(i) for i in includes(run(made, layout="v7"), "nav2.launch.py")]
    assert navs and all(nav["map"].endswith("maps/arena_v7_a1.yaml") for nav in navs)
    navs = [launch_args(i) for i in includes(run(made, layout="v7", nav_map_variant="base"),
                                             "nav2.launch.py")]
    assert navs and all(nav["map"].endswith("maps/arena_v7.yaml") for nav in navs)
    with pytest.raises(ScenarioUnfit, match="only for layout v7"):
        run(made, layout="d2", nav_map_variant="b")
    with pytest.raises(ScenarioUnfit, match="nav_map_variant"):
        run(made, layout="v7", nav_map_variant="x")


NAV_OVERRIDES = Path(__file__).parents[1] / "nav_overrides"


@pytest.mark.parametrize("name, padding", [("global_padding_0p01", 0.01),
                                           ("global_padding_0", 0.0)])
def test_global_padding_overrides_touch_only_the_global_costmap_padding(made, name, padding):
    path = NAV_OVERRIDES / f"{name}.yaml"
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {
        "global_costmap": {"global_costmap": {"ros__parameters": {
            "footprint_padding": padding}}}}
    plain = yaml.safe_load(Path(launch_args(includes(run(made), "nav2.launch.py")[0])[
        "params_file"]).read_text(encoding="utf-8"))
    base_padding = plain["global_costmap"]["global_costmap"]["ros__parameters"]["footprint_padding"]
    navs = includes(run(made, nav_overrides=str(path)), "nav2.launch.py")
    assert len(navs) == len(ROBOTS)
    for nav in navs:
        data = yaml.safe_load(Path(launch_args(nav)["params_file"]).read_text(encoding="utf-8"))
        assert data["global_costmap"]["global_costmap"]["ros__parameters"][
            "footprint_padding"] == padding
        data["global_costmap"]["global_costmap"]["ros__parameters"][
            "footprint_padding"] = base_padding
        assert data == plain


@pytest.mark.parametrize("name, padding", [("global_inflation_tight", None),
                                           ("global_padding_0p01_inflation_tight", 0.01)])
def test_tight_global_inflation_overrides_change_only_the_global_costmap(made, name, padding):
    path = NAV_OVERRIDES / f"{name}.yaml"
    want = {"inflation_layer": {"cost_scaling_factor": 15.0, "inflation_radius": 0.15}}
    if padding is not None:
        want["footprint_padding"] = padding
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {
        "global_costmap": {"global_costmap": {"ros__parameters": want}}}
    plain = yaml.safe_load(Path(launch_args(includes(run(made), "nav2.launch.py")[0])[
        "params_file"]).read_text(encoding="utf-8"))
    navs = includes(run(made, nav_overrides=str(path)), "nav2.launch.py")
    # nav2 include가 로봇 수만큼 있어야 아래 검사가 건너뛰어지지 않는다
    assert len(navs) == len(ROBOTS)
    for nav in navs:
        data = yaml.safe_load(Path(launch_args(nav)["params_file"]).read_text(encoding="utf-8"))
        glob = data["global_costmap"]["global_costmap"]["ros__parameters"]
        assert glob["inflation_layer"]["cost_scaling_factor"] == 15.0
        assert glob["inflation_layer"]["inflation_radius"] == 0.15
        assert glob["inflation_layer"]["plugin"] == "nav2_costmap_2d::InflationLayer"
        base_glob = plain["global_costmap"]["global_costmap"]["ros__parameters"]
        assert glob["footprint_padding"] == (base_glob["footprint_padding"] if padding is None
                                             else padding)
        # 로컬 costmap과 나머지는 그대로
        assert data["local_costmap"] == plain["local_costmap"]
        glob["inflation_layer"] = base_glob["inflation_layer"]
        glob["footprint_padding"] = base_glob["footprint_padding"]
        assert data == plain


def test_a_scenario_for_another_layout_starts_nothing(made):
    from fleet_gz_sim.fleet_setup import ScenarioUnfit
    with pytest.raises(ScenarioUnfit, match="layout"):
        run(made, layout="c", scenario="gz_d2")


def test_an_unknown_layout_starts_nothing(made):
    from fleet_gz_sim.fleet_setup import ScenarioUnfit
    with pytest.raises(ScenarioUnfit, match="layout"):
        run(made, layout="lane_arena")


def _controllers(path) -> dict:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return data["controller_server"]["ros__parameters"]


def test_every_controller_checks_collisions_when_asked_and_keeps_the_speed_cap(made):
    from fleet_gz_sim.launch_parts import CONTROLLERS
    for speed in ("", "0.10"):
        made_with = run(made, nav_max_speed=speed, fixed_line_collision_check="true")
        for nav in includes(made_with, "nav2.launch.py"):
            controllers = _controllers(launch_args(nav)["params_file"])
            for name in CONTROLLERS:
                assert controllers[name]["use_collision_detection"] is True, name
            forward = [controllers[n]["desired_linear_vel"] for n in CONTROLLERS
                       if n != "FollowPathReverse"]
            assert forward == [float(speed or 0.12)] * 3
            assert controllers["FollowPathReverse"]["desired_linear_vel"] == 0.05
            assert controllers["FollowPathMPPI"]["vx_max"] == float(speed or 0.12)


def test_no_controller_turns_faster_than_the_simulated_drive_can(made):
    """Gazebo의 DiffDrive는 max_velocity(1.0)를 회전에도 건다. 시뮬이 내지 못하는 회전 속도를 기본값의 근거로 삼지 않는다."""
    from fleet_gz_sim.launch_parts import CONTROLLERS
    urdf = Path(__file__).parents[1] / "urdf" / "pode_sim.urdf.xacro"
    cap = float(re.search(r"<max_velocity>([^<]+)</max_velocity>",
                          urdf.read_text(encoding="utf-8")).group(1))
    for nav in includes(run(made), "nav2.launch.py"):
        controllers = _controllers(launch_args(nav)["params_file"])
        for name in CONTROLLERS:
            assert controllers[name]["rotate_to_heading_angular_vel"] <= cap, name


@pytest.mark.parametrize("asked", [{}, {"fixed_line_collision_check": "false"}])
def test_the_fixed_line_check_is_off_for_every_robot_unless_asked(made, asked):
    # 켠 세 대 경기가 끝나지 않아 기본은 끔이다
    navs = includes(run(made, **asked), "nav2.launch.py")
    assert len(navs) == 3
    for nav in navs:
        controllers = _controllers(launch_args(nav)["params_file"])
        assert [controllers[n]["use_collision_detection"] for n in
                ("FollowPath", "FollowPathThrough", "FollowPathReverse", "FollowPathGoal")] == [
            False, False, False, True]
    with pytest.raises(ValueError, match="fixed_line_collision_check"):
        run(made, fixed_line_collision_check="off")


def test_nav_overrides_lays_a_yaml_file_over_every_robots_nav2_params(made, tmp_path):
    """주행 성능 조정: 파일을 고치지 않고 Nav2 값을 바꿔 Gazebo 판을 비교한다."""
    extra = tmp_path / "faster.yaml"
    extra.write_text(yaml.safe_dump({"controller_server": {"ros__parameters": {
        "FollowPathGoal": {"approach_velocity_scaling_dist": 0.4}}}}), encoding="utf-8")
    navs = includes(run(made, nav_overrides=str(extra)), "nav2.launch.py")
    assert len(navs) == 3
    for nav in navs:
        goal = _controllers(launch_args(nav)["params_file"])["FollowPathGoal"]
        assert goal["approach_velocity_scaling_dist"] == 0.4
        assert goal["use_collision_detection"] is True, "overrides never turn the check off"
    plain = includes(run(made), "nav2.launch.py")[0]
    assert _controllers(launch_args(plain)["params_file"])["FollowPathGoal"][
        "approach_velocity_scaling_dist"] == 0.2
    with pytest.raises(FileNotFoundError):
        run(made, nav_overrides=str(tmp_path / "missing.yaml"))


def _amcl(path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))["amcl"]["ros__parameters"]


def test_every_robot_runs_the_real_amcl_values_unless_legacy_is_asked(made):
    """시뮬 AMCL은 실물 nav2_params.yaml 블록 그대로가 기본이다. legacy는 12-13 전 시뮬 값."""
    from fleet_gz_sim import launch_parts
    real = yaml.safe_load((launch_parts.share("pode_nav_config") / "params" / "nav2_params.yaml")
                          .read_text(encoding="utf-8"))["amcl"]["ros__parameters"]
    assert made.ARGS["sim_amcl"][0] == "real"
    for asked in ({}, {"sim_amcl": "real"}):
        navs = includes(run(made, **asked), "nav2.launch.py")
        assert len(navs) == 3
        assert all(_amcl(launch_args(nav)["params_file"]) == real for nav in navs)
    navs = includes(run(made, sim_amcl="legacy"), "nav2.launch.py")
    assert len(navs) == 3
    for nav in navs:
        assert _amcl(launch_args(nav)["params_file"]) == {**real, **launch_parts.LEGACY_SIM_AMCL}
    with pytest.raises(ValueError, match="sim_amcl"):
        run(made, sim_amcl="old")


MPPI = "nav2_mppi_controller::MPPIController"
SWAP = {"controller_server": {"ros__parameters": {"FollowPathGoal": {"plugin": MPPI}}}}
DOTTED = {"controller_server": {"ros__parameters": {"FollowPathGoal.plugin": MPPI}}}
LISTED = {"controller_server": {"ros__parameters": {"FollowPath": [{"plugin": MPPI}]}}}
NEW_LISTED = {"controller_server": {"ros__parameters": {"Other": {"steps": [{"plugin": MPPI}]}}}}


@pytest.mark.parametrize("text", ["", "just words", "- 1\n- 2", "[]", yaml.safe_dump(SWAP),
                                  yaml.safe_dump(DOTTED), "controller_server: null",
                                  "controller_server: []",
                                  "controller_server:\n  ros__parameters: null",
                                  yaml.safe_dump(LISTED), yaml.safe_dump(NEW_LISTED),
                                  "controller_server:\n  ros__parameters:\n    FollowPath: 3",
                                  "amcl: 5"])
def test_nav_overrides_must_be_a_mapping_and_never_swaps_a_plugin(made, tmp_path, text):
    """빈 파일, 목록, plugin 교체(목록 안 포함), 매핑을 통째로 바꾸는 값은 launch 전에 거부한다.
    그렇지 않으면 병합이 깨지거나 RPP 속도 상한과 충돌 검사를 빠져나간다.
    """
    extra = tmp_path / "bad.yaml"
    extra.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="nav_overrides"):
        run(made, nav_overrides=str(extra))


@pytest.mark.parametrize("bad", ["0.25", "0.13", "0.04", "fast", "nan"])
def test_a_speed_outside_the_arena_range_stops_the_launch(made, bad):
    with pytest.raises(ValueError, match="nav_max_speed"):
        run(made, nav_max_speed=bad)


def test_the_speed_cap_also_caps_the_fsm_speed_limit_of_every_robot(made):
    caps = [launch_args(i)["horizon_cap_mps"]
            for i in includes(run(made, nav_max_speed="0.10"), "pode_fsm.launch.py")]
    assert caps == ["0.1"] * 3


def test_gazebo_time_and_every_pode_share_one_bridge(made):
    [bridge] = nodes(run(made), "parameter_bridge")
    topics = [str(x).split("@")[0] for x in bridge.kw["arguments"]]
    assert topics.count("/clock") == 1
    for robot in ROBOTS:
        for name in ("scan", "odom", "tf", "joint_states", "cmd_vel", "truth"):
            assert topics.count(f"/model/{robot}/{name}") == 1


def test_the_fleet_runs_the_layout_map_after_every_pode_is_ready(made):
    actions = run(made, layout="d")
    [wait] = nodes(actions, "wait_ready")
    assert params(wait)["robots"] == ROBOTS
    assert not nodes(actions, "fleet_manager_node")  # 기다린 뒤에 띄운다
    fleet = after_wait(run(made, layout="d", scenario=scenario("gz_d")))
    [manager] = nodes(fleet, "fleet_manager_node")
    assert params(manager)["map_file"] == "d" and params(manager)["robots"] == ROBOTS
    for node in nodes(fleet):
        if "map_file" in params(node):
            assert params(node)["map_file"] == "d", node.kw["executable"]
    fakes = sorted(n.kw["executable"] for n in nodes(fleet) if n.kw["package"] == "fake_robots")
    # 끝 보고는 브리지(Hello · ReportTrip)를 거쳐 central에 간다(fleet_manager report_queue.py)
    assert fakes == sorted(["fake_workcell_node", "fake_arm_node", "fake_central_node",
                            "fake_bridge_node", "scenario_monitor_node"])


def test_the_fleet_params_must_run_the_zone_traffic(gz, tmp_path):
    from fleet_core.common.params import DEFAULT_PARAMS
    values = yaml.safe_load(DEFAULT_PARAMS.read_text(encoding="utf-8"))
    assert values["traffic_mode"] == "zones"
    assert gz.params_for("", str(tmp_path)) == ""
    values["traffic_mode"] = "lanes"
    other = tmp_path / "lanes.yaml"
    other.write_text(yaml.safe_dump(values), encoding="utf-8")
    with pytest.raises((ValueError, TypeError)):
        gz.params_for(str(other), str(tmp_path / "out"))


def test_battery_low_pct_goes_into_a_params_copy(gz, tmp_path):
    copy = gz.params_for("", str(tmp_path / "out"), "35")
    assert yaml.safe_load(Path(copy).read_text(encoding="utf-8"))["battery_low_pct"] == 35.0
    with pytest.raises(ValueError, match="battery_low_pct"):
        gz.params_for("", str(tmp_path / "out"), "120")


def test_the_real_pode_fsm_answers_dock_by_default(made):
    actions = run(made, layout="d2")
    assert not [a for a in flat(actions) if isinstance(a, Made) and a.kind == "SetRemap"]
    [stand_in] = nodes(actions, "sim_stand_in")
    assert params(stand_in)["dock_stub"] is False and params(stand_in)["map_file"] == "d2"


def test_sim_dock_stub_moves_the_pode_fsm_dock_aside(made):
    actions = run(made, sim_dock_stub="true")
    remaps = [a.args for a in flat(actions) if isinstance(a, Made) and a.kind == "SetRemap"]
    assert sorted(remaps) == [(f"/{r}/dock", f"/{r}/dock_fsm") for r in ROBOTS]
    [stand_in] = nodes(actions, "sim_stand_in")
    assert params(stand_in)["dock_stub"] is True


@pytest.mark.parametrize("name", ["sim_dock_stub", "fleet_check", "gui", "monitor",
                                  "nav_composition", "keepout"])
def test_a_misspelt_switch_stops_the_launch(made, name):
    with pytest.raises(ValueError, match=name):
        run(made, **{name: "ture"})


def test_obstacles_take_an_edge_schedule_checked_against_the_layout(made):
    fleet = after_wait(run(made, layout="d2", obstacles="d2_yard_express"))
    [node] = nodes(fleet, "sim_obstacles")
    assert params(node)["obstacles_file"].endswith("obstacles/d2_yard_express.yaml")
    assert params(node)["map_file"] == "d2"
    from fleet_gz_sim.obstacles import ScheduleError
    with pytest.raises(ScheduleError, match="no_such_schedule"):
        run(made, obstacles="no_such_schedule")


@pytest.mark.parametrize("text, value", [("true", True), ("false", False), ("", None)])
def test_use_order_model_reaches_the_fleet_manager_only_when_given(made, text, value):
    [manager] = nodes(after_wait(run(made, use_order_model=text)), "fleet_manager_node")
    assert params(manager).get("use_order_model") == value


def test_a_use_order_model_typo_stops_the_launch(made):
    with pytest.raises(ValueError, match="use_order_model"):
        run(made, use_order_model="yes")


def test_one_rviz_shows_the_whole_fleet_by_default(made):
    actions = run(made, layout="d2")
    [view] = nodes(actions, "fleet_view")
    assert params(view)["robots"] == ROBOTS and params(view)["map_file"] == "d2"
    closed = run(made, rviz="none")
    assert not nodes(closed, "fleet_view") and not nodes(closed, "rviz2")


NAV2_NODES = 12  # keepout이 있는 pode_nav_config: 노드 열, lifecycle manager 셋을 넉넉히
LOCALHOST_PARTICIPANTS = 32  # Fast DDS LOCALHOST 탐색에서 서로 보이는 참여자 수(실측)
SPARE = 6  # launch 프로세스, RViz, 사람이 띄우는 ros2 명령 몇 개


def test_ros_process_budget_leaves_room_under_the_localhost_limit(made):
    actions = run(made, layout="d2", obstacles="d2_yard_express")
    fleet = after_wait(actions)
    count = len(nodes(actions)) + len(nodes(fleet))
    for nav in includes(actions, "nav2.launch.py"):
        count += 1 if launch_args(nav)["use_composition"] == "true" else NAV2_NODES
        given = launch_args(nav)  # 길 유지 노드(켰고 nav2가 띄울 때만)
        count += given.get("plan_keep") == "true" and given.get("plan_keep_node") == "true"
    count += len(includes(actions, "pode_fsm.launch.py"))
    assert count + SPARE <= LOCALHOST_PARTICIPANTS


def test_the_fleet_record_is_kept_in_the_result_folder_only_when_asked(made, tmp_path):
    """tools/triage와 tools/avoid_regression.py가 Gazebo 판의 기록을 읽는다."""
    [manager] = nodes(after_wait(run(made)), "fleet_manager_node")
    assert not manager.kw.get("arguments")
    out = tmp_path / "result"
    [manager] = nodes(after_wait(run(made, fleet_record="true", result_dir=str(out))),
                      "fleet_manager_node")
    assert manager.kw["arguments"] == ["--record", str(out / "fleet_record.jsonl")]
    with pytest.raises(ValueError, match="fleet_record"):
        run(made, fleet_record="yes")



def test_the_bridge_stand_in_runs_with_the_fake_central_unless_switched_off(made):
    """진짜 브리지(service_bridge)를 따로 띄울 때는 fake_bridge:=false로 대역을 끈다."""
    assert made.ARGS["fake_bridge"][0] == "true"
    on = after_wait(run(made, layout="d", scenario=scenario("gz_d")))
    assert len(nodes(on, "fake_bridge_node")) == 1 and nodes(on, "fake_central_node")
    off = after_wait(run(made, layout="d", scenario=scenario("gz_d"), fake_bridge="false"))
    assert not nodes(off, "fake_bridge_node") and nodes(off, "fake_central_node")
    with pytest.raises(ValueError, match="fake_bridge"):
        run(made, fake_bridge="yes")

def test_the_bodies_of_other_robots_stay_out_of_the_costmaps_when_switched_off(made):
    actions = run(made, peer_obstacles="false")
    [stand_in] = nodes(actions, "sim_stand_in")
    assert params(stand_in)["peer_obstacles"] is False
    for nav in includes(actions, "nav2.launch.py"):
        assert launch_args(nav)["peer_obstacles"] == "false"


@pytest.mark.parametrize("asked", [{}, {"peer_obstacles": "true"}])
def test_peer_obstacles_adds_the_layer_to_every_robot_and_the_stand_in_sends_the_bodies(
        made, asked):
    # 기본은 켜짐이다
    before = len(nodes(run(made, peer_obstacles="false")))
    actions = run(made, **asked)
    navs = includes(actions, "nav2.launch.py")
    assert len(navs) == 3
    for nav in navs:
        assert launch_args(nav)["peer_obstacles"] == "true"
        assert launch_args(nav)["peer_node"] == "false", "no extra process per robot"
    [stand_in] = nodes(actions, "sim_stand_in")
    assert params(stand_in)["peer_obstacles"] is True
    assert params(stand_in)["robots"] == ["pode1", "pode2", "pode3"]
    assert len(nodes(actions)) == before, "no new process: the DDS participant budget is full"
    with pytest.raises(ValueError, match="peer_obstacles"):
        run(made, peer_obstacles="on")


# ---- 시험용: 한 로봇의 주행 서버만 늦게 켜기 ----

def test_no_robot_starts_its_driving_side_late_by_default(made):
    assert made.ARGS["nav_late"][0] == ""
    navs = includes(run(made), "nav2.launch.py")
    assert [launch_args(nav)["navigation_delay_s"] for nav in navs] == ["0.0"] * 3


def test_nav_late_starts_only_that_robots_driving_side_late(made):
    navs = includes(run(made, nav_late="pode2:40"), "nav2.launch.py")
    assert [launch_args(nav)["navigation_delay_s"] for nav in navs] == ["0.0", "40.0", "0.0"]


@pytest.mark.parametrize("bad", ["pode2", "pode9:40", "pode2:-1", "pode2:x"])
def test_a_bad_nav_late_stops_the_launch(made, bad):
    with pytest.raises(ValueError, match="nav_late"):
        run(made, nav_late=bad)


# ---- 회피 패키지와 임시 비전 대역 ----

def test_every_robot_gets_the_avoidance_package_and_no_vision_stand_in_by_default(made):
    assert made.ARGS["avoidance_package"][0] == "pode_avoidance"
    assert made.ARGS["vision_stand_in"][0] == "false"
    navs = includes(run(made), "nav2.launch.py")
    assert len(navs) == 3
    for nav in navs:
        assert launch_args(nav)["avoidance_package"] == "pode_avoidance"
        assert launch_args(nav)["vision_stand_in"] == "false"


def test_the_vision_stand_in_can_be_turned_on_for_every_robot(made):
    navs = includes(run(made, vision_stand_in="true"), "nav2.launch.py")
    assert [launch_args(nav)["vision_stand_in"] for nav in navs] == ["true"] * 3
    with pytest.raises(ValueError, match="vision_stand_in"):
        run(made, vision_stand_in="on")


def test_an_unknown_avoidance_package_stops_the_launch(made):
    from ament_index_python.packages import PackageNotFoundError
    with pytest.raises(PackageNotFoundError):
        run(made, avoidance_package="no_such_avoidance_package")


# ---- 길 유지(pode_plan_keep): 프로세스를 늘리지 않게 sim_stand_in 안에서 ------------------------

def test_plan_keep_false_runs_the_default_tree_and_no_keepers(made):
    assert made.ARGS["plan_keep"][0] == "true"
    actions = run(made, plan_keep="false")
    navs = includes(actions, "nav2.launch.py")
    assert [launch_args(nav)["plan_keep"] for nav in navs] == ["false"] * 3
    assert [launch_args(nav)["bt_xml"] for nav in navs] == [""] * 3
    [stand_in] = nodes(actions, "sim_stand_in")
    assert params(stand_in)["plan_keep_nodes"] is False


def test_the_pode_helper_also_defaults_to_plan_keep_on():
    # 인자 없이 부르는 곳이 nav2 기본값(켬)을 덮어 끄지 않게
    import inspect
    from fleet_gz_sim import launch_parts
    assert inspect.signature(launch_parts.pode).parameters["plan_keep"].default is True


def test_plan_keep_runs_every_keeper_inside_the_stand_in_process(made):
    # 기본이 켬이다(11-26 실물 확인 뒤)
    before = len(nodes(run(made, plan_keep="false")))
    actions = run(made)
    navs = includes(actions, "nav2.launch.py")
    assert len(navs) == 3
    for nav in navs:
        assert launch_args(nav)["plan_keep"] == "true"
        assert launch_args(nav)["plan_keep_node"] == "false", "no extra process per robot"
    [stand_in] = nodes(actions, "sim_stand_in")
    assert params(stand_in)["plan_keep_nodes"] is True
    assert len(nodes(actions)) == before
    with pytest.raises(ValueError, match="plan_keep"):
        run(made, plan_keep="on")


def test_nav_bt_xml_names_a_tree_in_pode_nav_config_or_an_absolute_file(made, tmp_path):
    name = "navigate_to_pose_w_replanning_and_recovery_goal_replan_3s.xml"
    navs = includes(run(made, nav_bt_xml=name), "nav2.launch.py")
    trees = {launch_args(nav)["bt_xml"] for nav in navs}
    [tree] = trees
    assert tree.endswith(f"pode_nav_config/bt/{name}") and Path(tree).is_file()
    mine = tmp_path / "mine.xml"
    mine.write_text("<root/>")
    navs = includes(run(made, nav_bt_xml=str(mine)), "nav2.launch.py")
    assert {launch_args(nav)["bt_xml"] for nav in navs} == {str(mine)}
    with pytest.raises(ValueError, match="nav_bt_xml"):
        run(made, nav_bt_xml="no_such_tree.xml")


# ---- 청소 로봇: FollowWall(cleaners, cleaner_follow_wall) ----
def _fsm_scope(actions):
    """로봇마다 (pode_fsm 인자, 그 include를 감싼 무리 안의 SetParameter 인자들)."""
    out = {}
    groups = [a for a in flat(actions) if isinstance(a, Made) and a.kind == "GroupAction"]
    for include in includes(actions, "pode_fsm.launch.py"):
        args = launch_args(include)
        sets = [c.args for g in groups if include in g.args[0] for c in g.args[0]
                if isinstance(c, Made) and c.kind == "SetParameter"]
        out[args["namespace"]] = (args, sets)
    return out


def test_only_the_cleaner_gets_follow_wall_when_switched_on(made):
    actions = run(made, layout="d2", cleaners="pode3", cleaner_follow_wall="true")
    navs = {launch_args(i)["namespace"]: launch_args(i)["follow_wall"]
            for i in includes(actions, "nav2.launch.py")}
    assert navs == {"pode1": "false", "pode2": "false", "pode3": "true"}
    fsm = _fsm_scope(actions)
    assert fsm["pode3"] == ({**fsm["pode3"][0], "through_controller_id": ""},
                            [("controller_id", "FollowWall")])
    for robot in ("pode1", "pode2"):
        args, sets = fsm[robot]
        assert args["through_controller_id"] == "FollowPathThrough" and sets == []


@pytest.mark.parametrize("over", [{}, {"cleaners": "pode3"},
                                  {"cleaners": "pode3", "cleaner_follow_wall": "false"}],
                         ids=["no_cleaner", "cleaner_default", "cleaner_off"])
def test_without_a_cleaner_or_with_the_switch_off_no_robot_follows_the_wall(made, over):
    actions = run(made, layout="d2", **over)
    assert {launch_args(i)["follow_wall"] for i in includes(actions, "nav2.launch.py")} == {"false"}
    assert all(sets == [] and args["through_controller_id"] == "FollowPathThrough"
               for args, sets in _fsm_scope(actions).values())


def test_a_misspelt_follow_wall_switch_stops_the_launch(made):
    with pytest.raises(ValueError, match="cleaner_follow_wall"):
        run(made, cleaners="pode3", cleaner_follow_wall="ture")


# ---- 청소 로봇의 길 유지(cleaner_plan_keep): 12-12 cartq, 오래된 지킨 길로 진열대 모서리 ----
def _keeping(actions):
    """로봇마다 (nav2 plan_keep, nav2 bt_xml, pode_fsm move_plan_source_topic), sim_stand_in 파라미터."""
    navs = {launch_args(i)["namespace"]: launch_args(i) for i in includes(actions, "nav2.launch.py")}
    fsm = _fsm_scope(actions)
    [stand_in] = nodes(actions, "sim_stand_in")
    return ({ns: (args["plan_keep"], args["bt_xml"], fsm[ns][0]["move_plan_source_topic"])
             for ns, args in navs.items()}, params(stand_in))


def test_cleaner_plan_keep_false_turns_the_keeper_off_for_the_cleaner_only(made):
    assert made.ARGS["cleaner_plan_keep"][0] == "true"
    robots, stand_in = _keeping(run(made, layout="d2", cleaners="pode3",
                                    cleaner_plan_keep="false"))
    assert robots == {"pode1": ("true", "", "plan_kept"), "pode2": ("true", "", "plan_kept"),
                      "pode3": ("false", "", "plan")}
    # 운반 로봇의 길 유지 노드는 sim_stand_in 안에 그대로, 청소 로봇 것만 뺀다
    assert stand_in["plan_keep_nodes"] is True
    assert stand_in["plan_keep_skip"] == "pode3"


@pytest.mark.parametrize("over", [{}, {"cleaners": "pode3"},
                                  {"cleaners": "pode3", "cleaner_plan_keep": "true"},
                                  {"cleaner_plan_keep": "false"}],
                         ids=["no_cleaner", "cleaner_default", "cleaner_on", "no_cleaner_off"])
def test_without_a_cleaner_or_by_default_every_robot_keeps_its_route(made, over):
    robots, stand_in = _keeping(run(made, layout="d2", **over))
    assert set(robots.values()) == {("true", "", "plan_kept")} and len(robots) == 3
    assert stand_in["plan_keep_nodes"] is True and stand_in["plan_keep_skip"] == ""


def test_plan_keep_false_still_turns_every_keeper_off_with_a_cleaner(made):
    robots, stand_in = _keeping(run(made, layout="d2", cleaners="pode3", plan_keep="false",
                                    cleaner_plan_keep="false"))
    assert set(robots.values()) == {("false", "", "plan")}
    assert stand_in["plan_keep_nodes"] is False


def test_a_misspelt_cleaner_plan_keep_stops_the_launch(made):
    with pytest.raises(ValueError, match="cleaner_plan_keep"):
        run(made, cleaners="pode3", cleaner_plan_keep="off")


def test_a_given_tree_and_the_cleaner_keeper_off_stop_the_launch(made):
    """nav_bt_xml은 모든 로봇에 같은 트리를 준다. 길 유지 트리면 길 유지 노드를 뺀 청소 로봇이 계획 서버
    (compute_path_keep)를 못 찾아 움직이지 못한다. 둘을 함께 주면 띄우지 않는다."""
    with pytest.raises(ValueError, match="cleaner_plan_keep.*nav_bt_xml"):
        run(made, cleaners="pode3", cleaner_plan_keep="false",
            nav_bt_xml="navigate_to_pose_w_replanning_and_recovery_goal_keep.xml")


# ---- 명령 유실 시험용: 관제 없이 띄우기와 pode_fsm (가) 다시 보내기 인자 ----
def test_the_fleet_starts_by_default_and_can_be_left_off(made):
    assert made.ARGS["fleet"][0] == "true"
    assert nodes(after_wait(run(made, layout="d2")), "fleet_manager_node")
    assert after_wait(run(made, layout="d2", fleet="false")) == []


def test_follow_watch_args_reach_every_pode_fsm_only_when_given(made):
    plain = includes(run(made, layout="d2"), "pode_fsm.launch.py")
    assert plain and all("follow_watch_s" not in launch_args(i)
                         and "follow_resend_max" not in launch_args(i) for i in plain)
    given = includes(run(made, layout="d2", fsm_follow_watch_s="1.0", fsm_follow_resend_max="2"),
                     "pode_fsm.launch.py")
    assert given and all(launch_args(i)["follow_watch_s"] == "1.0"
                         and launch_args(i)["follow_resend_max"] == "2" for i in given)


# ---- 시작 자리 확인(G11) 시험용: pode_fsm 인자와 AMCL 시작 자세만 옮기기 ----
def test_loc_trust_args_reach_every_pode_fsm_only_when_given(made):
    plain = includes(run(made, layout="v7"), "pode_fsm.launch.py")
    assert plain and all("loc_trust" not in launch_args(i)
                         and "loc_trust_recover" not in launch_args(i) for i in plain)
    given = includes(run(made, layout="v7", fsm_loc_trust="true",
                         fsm_loc_trust_recover="false"), "pode_fsm.launch.py")
    assert given and all(launch_args(i)["loc_trust"] == "true"
                         and launch_args(i)["loc_trust_recover"] == "false" for i in given)


def test_amcl_start_offset_moves_only_the_amcl_start(made):
    actions = run(made, layout="v7", amcl_start_offset="pode1:0.26,0,0;pode2:0,0,-20")
    spawned = {}
    for create in nodes(actions, "create"):
        a = create.kw["arguments"]
        spawned[a[a.index("-name") + 1]] = tuple(float(a[a.index(k) + 1])
                                                 for k in ("-x", "-y", "-Y"))
    navs = {launch_args(i)["namespace"]: tuple(float(launch_args(i)[k]) for k in
                                                ("initial_x", "initial_y", "initial_yaw"))
            for i in includes(actions, "nav2.launch.py")}
    x, y, yaw = spawned["pode1"]
    assert navs["pode1"] == pytest.approx((x + 0.26, y, yaw))
    x, y, yaw = spawned["pode2"]
    assert navs["pode2"] == pytest.approx((x, y, yaw - math.radians(20)))
    assert navs["pode3"] == pytest.approx(spawned["pode3"])


@pytest.mark.parametrize("text", ["pode9:0.26,0,0", "pode1:0.26,0", "pode1=0.26,0,0"])
def test_a_wrong_amcl_start_offset_stops_the_launch(made, text):
    with pytest.raises(ValueError, match="amcl_start_offset"):
        run(made, layout="v7", amcl_start_offset=text)


def test_no_empty_default_argument_shadows_a_pode_fsm_launch_argument(gz):
    # 런치 설정은 포함된 런치에도 보인다: 빈 기본값이 pode_fsm 인자 이름과 같으면 그 기본값을 덮는다
    from ament_index_python.packages import get_package_share_directory
    need("pode_fsm")
    path = Path(get_package_share_directory("pode_fsm")) / "launch" / "pode_fsm.launch.py"
    spec = importlib.util.spec_from_file_location("fsm_launch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fsm_args = {e.name for e in module.generate_launch_description().entities
                if isinstance(e, launch.actions.DeclareLaunchArgument)}
    assert "follow_watch_s" in fsm_args
    empty = {name for name, (default, _) in gz.ARGS.items() if default == ""}
    assert not empty & fsm_args


# ---- 운반 로봇의 Nav2 goal controller(A3g 블록) ----

A3G = "FollowPathMPPI_G_settle_A3_e_f_g"


def _goal_args(actions) -> dict:
    return {launch_args(nav)["namespace"]: launch_args(nav)["goal_controller"]
            for nav in includes(actions, "nav2.launch.py")}


def test_goal_controller_goes_to_the_carriers_only_and_not_the_cleaner(made):
    args = _goal_args(run(made, goal_controller=A3G, cleaners="pode3"))
    assert args == {"pode1": A3G, "pode2": A3G, "pode3": ""}
    for nav in includes(run(made, goal_controller=A3G, cleaners="pode3"), "nav2.launch.py"):
        controllers = _controllers(launch_args(nav)["params_file"])
        assert (A3G in controllers) == (launch_args(nav)["namespace"] != "pode3")


def test_no_robot_gets_a_goal_controller_when_the_argument_is_empty(made):
    assert made.ARGS["goal_controller"][0] == ""
    assert _goal_args(run(made)) == {"pode1": "", "pode2": "", "pode3": ""}
    assert _goal_args(run(made, cleaners="pode3")) == {"pode1": "", "pode2": "", "pode3": ""}


def test_a_misspelt_goal_controller_stops_the_launch(made):
    with pytest.raises(ValueError, match="goal_controller"):
        run(made, goal_controller="FollowPathMPPI_G_settle_A3_e_f")
