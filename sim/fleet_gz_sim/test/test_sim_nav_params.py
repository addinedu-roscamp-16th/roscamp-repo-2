"""시뮬 전용 Nav2 파라미터: AMCL은 실물 값(legacy면 옛 시뮬 값), 모든 controller가 충돌 검사, 속도 상한은 앞으로 가는 controller 전부, 실물 파일은 그대로."""
import re
from pathlib import Path

import pytest
import yaml

launch = pytest.importorskip("launch")
pytest.importorskip("launch.actions")  # ROS가 없으면 launch 폴더가 빈 패키지로 잡힌다
from fleet_gz_sim import launch_parts  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
MAPS = {"nav_map": "/m/arena_d2.yaml", "nav_map_fine": "/m/arena_d2_fine.yaml"}
NAV = REPO / "pode" / "pode_nav_config" / "params" / "nav2_params.yaml"
SPEED_FILE = REPO / "pode" / "pode_nav_config" / "params" / "nav_speed.yaml"
# 회피 담당의 파일(기본 회피 패키지)
AVOIDANCE = REPO / "pode" / "pode_avoidance" / "params" / "avoidance.yaml"
URDF = REPO / "sim" / "fleet_gz_sim" / "urdf" / "pode_sim.urdf.xacro"


def _sim(base, out, **kw):
    return launch_parts.sim_nav_params(base, out, avoidance=AVOIDANCE, **kw)


def _base() -> dict:
    """실물 설정: 주행 파일에 회피 담당의 goal controller를 얹은 것."""
    data = yaml.safe_load(NAV.read_text(encoding="utf-8"))
    theirs = yaml.safe_load(AVOIDANCE.read_text(encoding="utf-8"))
    data["controller_server"]["ros__parameters"]["FollowPathGoal"] = theirs["follow_path_goal"]
    return data


def _amcl(data: dict) -> dict:
    return data["amcl"]["ros__parameters"]


def test_sim_params_change_only_the_mppi_entry_and_leave_the_real_file(tmp_path):
    """sim_nav_params()의 기본값(amcl 없음, fixed_line_check 참)은 AMCL까지 실물 설정과 같다(MPPI 목록 한 줄만
    다르다). launch 기본값은 고정 경로 충돌 검사도 끈다(fixed_line_collision_check, AMCL과 무관)."""
    before = NAV.read_bytes(), AVOIDANCE.read_bytes()
    out = _sim(NAV, tmp_path / "nav2_sim.yaml")
    assert (NAV.read_bytes(), AVOIDANCE.read_bytes()) == before
    base, sim = _base(), yaml.safe_load(out.read_text(encoding="utf-8"))
    base["controller_server"]["ros__parameters"]["controller_plugins"].append("FollowPathMPPI")
    assert sim == base
    # nav2.launch.py가 로봇마다 채운다
    assert "<robot_namespace>" in out.read_text(encoding="utf-8")


def test_legacy_sim_amcl_changes_only_its_six_amcl_keys(tmp_path):
    """legacy는 12-13 15시 전 시뮬 판의 값 그대로다(옛 판을 다시 잴 때)."""
    assert launch_parts.LEGACY_SIM_AMCL == {
        "z_hit": 0.95, "z_rand": 0.05, "max_beams": 120, "laser_max_range": 12.0,
        "update_min_d": 0.05, "update_min_a": 0.05}
    base = _base()
    sim = yaml.safe_load(_sim(NAV, tmp_path / "old.yaml", amcl=launch_parts.LEGACY_SIM_AMCL)
                         .read_text(encoding="utf-8"))
    base["controller_server"]["ros__parameters"]["controller_plugins"].append("FollowPathMPPI")
    assert {k: v for k, v in sim.items() if k != "amcl"} == {
        k: v for k, v in base.items() if k != "amcl"}
    assert {k: _amcl(sim)[k] for k in launch_parts.LEGACY_SIM_AMCL} == launch_parts.LEGACY_SIM_AMCL
    untouched = set(_amcl(base)) - set(launch_parts.LEGACY_SIM_AMCL)
    assert {k: _amcl(sim)[k] for k in untouched} == {k: _amcl(base)[k] for k in untouched}


def test_the_real_laser_max_range_still_reads_the_whole_sim_lidar():
    """AMCL은 scan range_max와 laser_max_range 가운데 작은 것을 쓴다. 실물 값은 시뮬 라이다보다 길어
    시뮬에서도 그 한계가 옛 값과 같은 12.0 m이므로 이 키를 시뮬 값으로 남기지 않는다."""
    lidar_max = float(re.search(r"<max>([^<]+)</max>", URDF.read_text(encoding="utf-8")).group(1))
    assert lidar_max == pytest.approx(12.0)
    assert _amcl(_base())["laser_max_range"] >= lidar_max


@pytest.mark.parametrize("text, mode", [("", "real"), ("real", "real"), (" REAL ", "real"),
                                        ("legacy", "legacy"), ("Legacy", "legacy")])
def test_sim_amcl_switch_reads_real_or_legacy(text, mode):
    assert launch_parts.sim_amcl_of(text) == mode


@pytest.mark.parametrize("text", ["sim", "old", "true", "lagacy"])
def test_a_misspelt_sim_amcl_stops(text):
    with pytest.raises(ValueError, match="sim_amcl"):
        launch_parts.sim_amcl_of(text)


def _need(*packages):
    from ament_index_python.packages import PackageNotFoundError, get_package_share_directory
    for package in packages:
        try:
            get_package_share_directory(package)
        except PackageNotFoundError:
            pytest.skip(f"{package} is not installed")


def test_each_pode_starts_nav2_with_the_sim_params(tmp_path, monkeypatch):
    _need("fleet_gz_sim", "pode_nav_config")
    from launch.actions import IncludeLaunchDescription
    from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
    monkeypatch.setattr(launch_parts.tempfile, "gettempdir", lambda: str(tmp_path))
    context = launch.LaunchContext()
    real = _amcl(yaml.safe_load((launch_parts.share("pode_nav_config") / "params"
                                 / "nav2_params.yaml").read_text(encoding="utf-8")))

    def text(value):
        return perform_substitutions(context, normalize_to_list_of_substitutions(value))

    def amcl_of(ns, **kw):
        includes = [a for a in launch_parts.pode(ns, 0.5, 0.5, 0.0, fsm=False, **MAPS, **kw)
                    if isinstance(a, IncludeLaunchDescription)]
        args = [{text(k): text(v) for k, v in a.launch_arguments} for a in includes]
        nav = next(a for a in args if "map_fine" in a)
        path = Path(nav["params_file"])
        assert path.parent == tmp_path
        # launch 프로세스마다 파일 하나: 같은 로봇 이름의 시뮬 둘이 나누지 않는다
        assert ns in path.name and str(launch_parts.os.getpid()) in path.name
        return _amcl(yaml.safe_load(path.read_text(encoding="utf-8")))

    for ns in ("pode1", "pode2"):
        assert amcl_of(ns) == real  # 기본은 실물 AMCL 블록 그대로
        assert amcl_of(ns, sim_amcl="real") == real
        old = amcl_of(ns, sim_amcl="legacy")
        assert old == {**real, **launch_parts.LEGACY_SIM_AMCL}
    with pytest.raises(ValueError, match="sim_amcl"):
        launch_parts.pode("pode1", 0.5, 0.5, 0.0, fsm=False, sim_amcl="lagacy", **MAPS)


def test_one_pode_sends_lock_boundary_paths_to_the_through_rpp_by_default(tmp_path, monkeypatch):
    _need("fleet_gz_sim", "pode_nav_config", "pode_fsm")
    from launch.actions import IncludeLaunchDescription
    from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
    monkeypatch.setattr(launch_parts.tempfile, "gettempdir", lambda: str(tmp_path))
    context = launch.LaunchContext()

    def text(value):
        return perform_substitutions(context, normalize_to_list_of_substitutions(value))

    def fsm_args(**kw):
        includes = [a for a in launch_parts.pode("pode1", 0.5, 0.5, 0.0, **MAPS, **kw)
                    if isinstance(a, IncludeLaunchDescription)]
        args = [{text(k): text(v) for k, v in a.launch_arguments} for a in includes]
        return next(a for a in args if "heartbeat_timeout_s" in a)

    assert fsm_args()["through_controller_id"] == "FollowPathThrough"
    assert fsm_args(through_controller_id="")["through_controller_id"] == ""
    # 속도 상한은 FSM의 잠금 경계 속도 제한도 자른다: RPP는 그 제한을 desired_linear_vel로 받는다.
    assert fsm_args()["horizon_cap_mps"] == str(launch_parts.nav_speed_mps())
    assert fsm_args(nav_max_speed=0.10)["horizon_cap_mps"] == "0.1"
    # 길 보고는 길 유지를 끄면 planner의 plan을 읽는다
    assert fsm_args()["move_plan_source_topic"] == "plan_kept"
    assert fsm_args(plan_keep=False)["move_plan_source_topic"] == "plan"


def _rpp(data: dict, name: str) -> dict:
    return data["controller_server"]["ros__parameters"][name]


def test_sim_params_cap_every_forward_controller_and_change_nothing_else(tmp_path):
    """단일 출처보다 낮은 상한은 앞으로 가는 controller 전부를 늦추고 후진은 0.05 m/s를 유지한다."""
    top = launch_parts.nav_speed_mps(SPEED_FILE)
    capped = yaml.safe_load(_sim(
        NAV, tmp_path / "capped.yaml", max_speed=0.10).read_text(encoding="utf-8"))
    plain = yaml.safe_load(_sim(
        NAV, tmp_path / "plain.yaml").read_text(encoding="utf-8"))
    for name in launch_parts.CONTROLLERS:
        if name == launch_parts.REVERSE_CONTROLLER:
            assert _rpp(capped, name)["desired_linear_vel"] == 0.05
            continue
        assert _rpp(capped, name)["desired_linear_vel"] == 0.10
        assert _rpp(plain, name)["desired_linear_vel"] == top
        _rpp(plain, name)["desired_linear_vel"] = 0.10
    assert _rpp(capped, launch_parts.MPPI_CONTROLLER)["vx_max"] == 0.10
    assert _rpp(plain, launch_parts.MPPI_CONTROLLER)["vx_max"] == top
    _rpp(plain, launch_parts.MPPI_CONTROLLER)["vx_max"] = 0.10
    steps = _rpp(plain, launch_parts.MPPI_CONTROLLER)["time_steps"]
    assert _rpp(capped, launch_parts.MPPI_CONTROLLER)["time_steps"] == round(steps * top / 0.10)
    _rpp(plain, launch_parts.MPPI_CONTROLLER)["time_steps"] = round(steps * top / 0.10)
    assert capped == plain


def test_a_speed_cap_keeps_the_mppi_horizon_distance(tmp_path):
    """더 낮은 상한은 MPPI의 time_steps를 늘려 같은 거리를 내다보게 한다."""
    def mppi(out, **kw):
        data = yaml.safe_load(_sim(NAV, tmp_path / out, **kw).read_text(encoding="utf-8"))
        return _rpp(data, launch_parts.MPPI_CONTROLLER)

    def reach(m):
        return m["time_steps"] * m["model_dt"] * m["vx_max"]
    plain = mppi("plain.yaml")
    for speed in (0.05, 0.08, 0.10, launch_parts.nav_speed_mps(SPEED_FILE)):
        capped = mppi(f"c{speed}.yaml", max_speed=speed)
        assert abs(reach(capped) - reach(plain)) <= capped["model_dt"] * speed / 2 + 1e-9
    assert mppi("same.yaml", max_speed=plain["vx_max"])["time_steps"] == plain["time_steps"]


def test_an_mppi_from_the_overrides_is_capped_without_changing_the_callers_dict(tmp_path):
    """overrides로 통째로 넘긴 MPPI 매핑은 출력에서만 상한을 받고, time_steps를 Nav2 기본에 맡긴 것은 비워 둔다."""
    base = _base()
    del base["controller_server"]["ros__parameters"][launch_parts.MPPI_CONTROLLER]
    path = tmp_path / "base.yaml"
    path.write_text(yaml.safe_dump(base), encoding="utf-8")
    for extra in ({}, {"time_steps": 40}):
        mppi = {"plugin": "nav2_mppi_controller::MPPIController", "vx_max": 0.12,
                "model_dt": 0.05, **extra}
        overrides = {"controller_server": {"ros__parameters": {
            launch_parts.MPPI_CONTROLLER: mppi}}}
        out = launch_parts.sim_nav_params(path, tmp_path / "sim.yaml", avoidance=AVOIDANCE,
                                          overrides=overrides, max_speed=0.06)
        sim = _rpp(yaml.safe_load(out.read_text(encoding="utf-8")), launch_parts.MPPI_CONTROLLER)
        assert mppi == {"plugin": "nav2_mppi_controller::MPPIController", "vx_max": 0.12,
                        "model_dt": 0.05, **extra}
        assert sim["vx_max"] == 0.06
        assert sim.get("time_steps") == (80 if extra else None)


def test_a_goal_controller_from_the_overrides_is_capped_without_changing_the_callers_dict(
        tmp_path):
    goal = yaml.safe_load(AVOIDANCE.read_text(encoding="utf-8"))["follow_path_goal"]
    overrides = {"controller_server": {"ros__parameters": {"FollowPathGoal": goal}}}
    before = yaml.safe_dump(overrides)
    out = launch_parts.sim_nav_params(NAV, tmp_path / "sim.yaml", avoidance=None,
                                      overrides=overrides, max_speed=0.06)
    assert yaml.safe_dump(overrides) == before
    sim = _rpp(yaml.safe_load(out.read_text(encoding="utf-8")), "FollowPathGoal")
    assert sim["desired_linear_vel"] == 0.06 and sim["use_collision_detection"] is True


@pytest.mark.parametrize("bad", [0.0, -0.1, float("nan"), float("inf"), 0.3, True, "0.1"])
def test_a_speed_cap_must_be_a_number_between_zero_and_the_robot_speed(tmp_path, bad):
    with pytest.raises(ValueError, match="max_speed"):
        _sim(NAV, tmp_path / "a.yaml", max_speed=bad)


def test_every_controller_checks_collisions_even_if_the_base_file_turned_it_off(tmp_path):
    """충돌 검사는 모든 실행에서 켜 있다."""
    base = _base()
    for name in launch_parts.CONTROLLERS:
        _rpp(base, name)["use_collision_detection"] = False
    off = tmp_path / "off.yaml"
    off.write_text(yaml.safe_dump(base), encoding="utf-8")
    sim = yaml.safe_load(launch_parts.sim_nav_params(off, tmp_path / "sim.yaml")
                         .read_text(encoding="utf-8"))
    assert launch_parts.CONTROLLERS == ("FollowPath", "FollowPathThrough", "FollowPathReverse",
                                        "FollowPathGoal")
    for name in launch_parts.CONTROLLERS:
        assert _rpp(sim, name)["use_collision_detection"] is True, name


def test_overrides_go_deep_and_cannot_turn_the_collision_check_off(tmp_path):
    local = {"resolution": 0.01, "obstacle_layer": {"scan": {"obstacle_min_range": 0.1}}}
    overrides = {"local_costmap": {"local_costmap": {"ros__parameters": local}},
                 "controller_server": {"ros__parameters": {
                     "FollowPath": {"use_collision_detection": False}}}}
    sim = yaml.safe_load(_sim(NAV, tmp_path / "o.yaml", overrides=overrides)
                         .read_text(encoding="utf-8"))
    params = sim["local_costmap"]["local_costmap"]["ros__parameters"]
    assert params["resolution"] == 0.01
    assert params["obstacle_layer"]["scan"]["obstacle_min_range"] == 0.1
    assert params["obstacle_layer"]["scan"]["topic"]  # 층의 나머지는 그대로
    assert _rpp(sim, "FollowPath")["use_collision_detection"] is True


def test_mppi_is_loaded_only_in_the_sim(tmp_path):
    """실물 Nav2는 nav2_mppi_controller 없이 떠서 nav2_params.yaml 목록에 FollowPathMPPI가 없다. 시뮬은 블록이 있으면 목록 끝에 한 번 더한다."""
    base = _base()["controller_server"]["ros__parameters"]
    assert "FollowPathMPPI" not in base["controller_plugins"] and "FollowPathMPPI" in base
    sim = yaml.safe_load(_sim(NAV, tmp_path / "s.yaml").read_text(encoding="utf-8"))
    assert sim["controller_server"]["ros__parameters"]["controller_plugins"] == [
        *base["controller_plugins"], "FollowPathMPPI"]


def test_the_mppi_auto_entry_can_be_turned_off_for_the_10hz_levels(tmp_path):
    """10 Hz 단계 묶음은 dt 0.05인 FollowPathMPPI를 목록에 더하지 않는다. 목록과 주기는 overrides대로."""
    path = REPO / "sim" / "fleet_gz_sim" / "nav_overrides" / "mppi_levels_10hz.yaml"
    overrides = yaml.safe_load(path.read_text(encoding="utf-8"))
    sim = yaml.safe_load(_sim(NAV, tmp_path / "m.yaml", overrides=overrides, max_speed=0.12,
                              auto_mppi=False).read_text(encoding="utf-8"))
    server = sim["controller_server"]["ros__parameters"]
    assert server["controller_plugins"] == [*_base()["controller_server"]["ros__parameters"][
        "controller_plugins"], "FollowPathMPPI_L3", "FollowPathMPPI_L4"]
    assert server["controller_frequency"] == 10.0
    assert server["FollowPathMPPI_L3"]["model_dt"] == 0.1
    assert server["FollowPathMPPI_L3"]["vx_max"] == 0.12
    on = yaml.safe_load(_sim(NAV, tmp_path / "n.yaml", overrides=overrides)
                        .read_text(encoding="utf-8"))
    assert on["controller_server"]["ros__parameters"]["controller_plugins"][-1] == "FollowPathMPPI"


def test_pode_passes_the_mppi_auto_switch(tmp_path, monkeypatch):
    _need("fleet_gz_sim", "pode_nav_config")
    from launch.actions import IncludeLaunchDescription
    from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
    monkeypatch.setattr(launch_parts.tempfile, "gettempdir", lambda: str(tmp_path))
    context = launch.LaunchContext()

    def text(value):
        return perform_substitutions(context, normalize_to_list_of_substitutions(value))

    includes = [a for a in launch_parts.pode("pode1", 0.5, 0.5, 0.0, fsm=False, auto_mppi=False,
                                              **MAPS)
                if isinstance(a, IncludeLaunchDescription)]
    args = [{text(k): text(v) for k, v in a.launch_arguments} for a in includes]
    nav = next(a for a in args if "map_fine" in a)
    sim = yaml.safe_load(Path(nav["params_file"]).read_text(encoding="utf-8"))
    assert "FollowPathMPPI" not in sim["controller_server"]["ros__parameters"]["controller_plugins"]


def test_the_launch_speed_default_is_the_one_source():
    assert launch_parts.speed_of("") == launch_parts.nav_speed_mps(SPEED_FILE)


def test_overrides_win_over_the_sim_amcl_values(tmp_path):
    """nav_overrides로 AMCL 값도 바꿀 수 있다(위치 추정을 조사할 때 쓴다). 실물 값 위에도, legacy 위에도."""
    overrides = {"amcl": {"ros__parameters": {"z_hit": 0.7}}}
    real = _amcl(_base())
    sim = yaml.safe_load(_sim(NAV, tmp_path / "a.yaml", overrides=overrides)
                         .read_text(encoding="utf-8"))
    assert _amcl(sim)["z_hit"] == 0.7
    assert _amcl(sim)["max_beams"] == real["max_beams"]
    old = yaml.safe_load(_sim(NAV, tmp_path / "b.yaml", overrides=overrides,
                              amcl=launch_parts.LEGACY_SIM_AMCL).read_text(encoding="utf-8"))
    assert _amcl(old)["z_hit"] == 0.7
    assert _amcl(old)["max_beams"] == launch_parts.LEGACY_SIM_AMCL["max_beams"]


def test_the_fixed_line_check_can_be_turned_off_and_the_yard_check_stays_on(tmp_path):
    """고정 경로는 RPP 검사 없이, 마당 goal은 검사와 함께. 기본은 실물 설정과 같다."""
    sim = yaml.safe_load(_sim(NAV, tmp_path / "f.yaml",
                                                     fixed_line_check=False)
                         .read_text(encoding="utf-8"))
    assert launch_parts.FIXED_LINE_CONTROLLERS == ("FollowPath", "FollowPathThrough",
                                                   "FollowPathReverse")
    for name in launch_parts.FIXED_LINE_CONTROLLERS:
        assert _rpp(sim, name)["use_collision_detection"] is False, name
    assert _rpp(sim, "FollowPathGoal")["use_collision_detection"] is True
    default = yaml.safe_load(_sim(NAV, tmp_path / "d.yaml")
                             .read_text(encoding="utf-8"))
    assert all(_rpp(default, n)["use_collision_detection"] is True
               for n in launch_parts.CONTROLLERS)


def test_pode_passes_the_fixed_line_switch_to_its_nav2_params(tmp_path, monkeypatch):
    _need("fleet_gz_sim", "pode_nav_config")
    from launch.actions import IncludeLaunchDescription
    from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
    monkeypatch.setattr(launch_parts.tempfile, "gettempdir", lambda: str(tmp_path))
    context = launch.LaunchContext()

    def text(value):
        return perform_substitutions(context, normalize_to_list_of_substitutions(value))

    includes = [a for a in launch_parts.pode("pode1", 0.5, 0.5, 0.0, fsm=False,
                                              fixed_line_check=False, **MAPS)
                if isinstance(a, IncludeLaunchDescription)]
    args = [{text(k): text(v) for k, v in a.launch_arguments} for a in includes]
    nav = next(a for a in args if "map_fine" in a)
    sim = yaml.safe_load(Path(nav["params_file"]).read_text(encoding="utf-8"))
    assert _rpp(sim, "FollowPath")["use_collision_detection"] is False
    assert _rpp(sim, "FollowPathGoal")["use_collision_detection"] is True


def test_the_goal_controller_comes_from_the_avoidance_file(tmp_path):
    """goal controller 값은 회피 담당의 것이다. 시뮬이 자기 변경보다 먼저 넣어 속도 상한과 충돌 검사가 닿게 한다."""
    sim = yaml.safe_load(_sim(NAV, tmp_path / "s.yaml", max_speed=0.12)
                         .read_text(encoding="utf-8"))
    theirs = yaml.safe_load(AVOIDANCE.read_text(encoding="utf-8"))["follow_path_goal"]
    assert _rpp(sim, "FollowPathGoal") == {**theirs, "desired_linear_vel": 0.12,
                                           "use_collision_detection": True}


def test_a_goal_controller_that_is_no_rpp_is_left_as_the_avoidance_teammate_wrote_it(tmp_path):
    """담당이 plugin을 바꿀 수 있다. 시뮬의 속도 상한과 충돌 스위치는 RPP 키라 다른 plugin에는 넣지 않고, 고정 경로 RPP 셋은 그대로 갖는다."""
    base = _base()
    mppi = {"plugin": "nav2_mppi_controller::MPPIController", "vx_max": 0.12}
    base["controller_server"]["ros__parameters"]["FollowPathGoal"] = dict(mppi)
    path = tmp_path / "mppi.yaml"
    path.write_text(yaml.safe_dump(base), encoding="utf-8")
    sim = yaml.safe_load(launch_parts.sim_nav_params(path, tmp_path / "sim.yaml", max_speed=0.12)
                         .read_text(encoding="utf-8"))
    assert _rpp(sim, "FollowPathGoal") == mppi
    assert _rpp(sim, "FollowPath")["desired_linear_vel"] == 0.12
    assert _rpp(sim, "FollowPath")["use_collision_detection"] is True


def test_a_base_file_without_one_of_the_controllers_is_refused(tmp_path):
    base = yaml.safe_load(NAV.read_text(encoding="utf-8"))  # 사본 옆에 회피 파일 없음
    assert "FollowPathGoal" not in base["controller_server"]["ros__parameters"]
    path = tmp_path / "old.yaml"
    path.write_text(yaml.safe_dump(base), encoding="utf-8")
    with pytest.raises(ValueError, match="FollowPathGoal"):
        launch_parts.sim_nav_params(path, tmp_path / "sim.yaml")


@pytest.mark.parametrize("text, value", [("", 0.12), ("0.12", 0.12), ("0.05", 0.05), ("0.1", 0.1)])
def test_the_launch_speed_is_the_arena_range(text, value):
    assert launch_parts.speed_of(text) == value


@pytest.mark.parametrize("bad", ["0.04", "0.13", "0.25", "fast", "nan", "inf"])
def test_a_launch_speed_outside_the_arena_range_is_refused(bad):
    with pytest.raises(ValueError, match="nav_max_speed"):
        launch_parts.speed_of(bad)


def test_the_goal_controller_comes_from_the_chosen_avoidance_package_file(tmp_path):
    """avoidance_package: 담당 패키지가 제 파일을 내놓는다. base 옆에는 아무것도 없다."""
    theirs = yaml.safe_load(AVOIDANCE.read_text(encoding="utf-8"))
    theirs["follow_path_goal"] = {**theirs["follow_path_goal"], "lookahead_time": 0.9}
    path = tmp_path / "team" / "avoidance.yaml"
    path.parent.mkdir()
    path.write_text(yaml.safe_dump(theirs), encoding="utf-8")
    sim = yaml.safe_load(launch_parts.sim_nav_params(NAV, tmp_path / "s.yaml", avoidance=path)
                         .read_text(encoding="utf-8"))
    assert _rpp(sim, "FollowPathGoal")["lookahead_time"] == 0.9


def test_a_file_beside_the_base_is_not_read_any_more(tmp_path):
    (tmp_path / "nav2_params.yaml").write_bytes(NAV.read_bytes())
    (tmp_path / "avoidance.yaml").write_bytes(AVOIDANCE.read_bytes())
    with pytest.raises(ValueError, match="FollowPathGoal"):
        launch_parts.sim_nav_params(tmp_path / "nav2_params.yaml", tmp_path / "sim.yaml")


def _nav_args(tmp_path, monkeypatch, **kw):
    from launch.actions import IncludeLaunchDescription
    from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
    monkeypatch.setattr(launch_parts.tempfile, "gettempdir", lambda: str(tmp_path))
    context = launch.LaunchContext()

    def text(value):
        return perform_substitutions(context, normalize_to_list_of_substitutions(value))

    includes = [a for a in launch_parts.pode("pode1", 0.5, 0.5, 0.0, fsm=False, **MAPS, **kw)
                if isinstance(a, IncludeLaunchDescription)]
    args = [{text(k): text(v) for k, v in a.launch_arguments} for a in includes]
    return next(a for a in args if "map_fine" in a)


def test_pode_reads_the_goal_controller_from_the_avoidance_package(tmp_path, monkeypatch):
    _need("fleet_gz_sim", "pode_nav_config", "pode_avoidance")
    nav = _nav_args(tmp_path, monkeypatch)
    assert nav["avoidance_package"] == "pode_avoidance"
    assert nav["vision_stand_in"] == "false"
    sim = yaml.safe_load(Path(nav["params_file"]).read_text(encoding="utf-8"))
    installed = launch_parts.share("pode_avoidance") / "params" / "avoidance.yaml"
    theirs = yaml.safe_load(installed.read_text(encoding="utf-8"))["follow_path_goal"]
    assert _rpp(sim, "FollowPathGoal")["plugin"] == theirs["plugin"]
    assert _rpp(sim, "FollowPathGoal")["lookahead_dist"] == theirs["lookahead_dist"]


def test_pode_passes_the_vision_stand_in_switch(tmp_path, monkeypatch):
    _need("fleet_gz_sim", "pode_nav_config", "pode_avoidance")
    assert _nav_args(tmp_path, monkeypatch, vision_stand_in=True)["vision_stand_in"] == "true"


def test_pode_with_an_unknown_avoidance_package_stops(tmp_path, monkeypatch):
    _need("fleet_gz_sim", "pode_nav_config")
    from ament_index_python.packages import PackageNotFoundError
    with pytest.raises(PackageNotFoundError):
        _nav_args(tmp_path, monkeypatch, avoidance_package="no_such_avoidance_package")


# ---- 운반 로봇 goal controller(nav_ctl_blocks.yaml의 블록) ----

BLOCKS = REPO / "pode" / "pode_nav_config" / "params" / "nav_ctl_blocks.yaml"
A3G = "FollowPathMPPI_G_settle_A3_e_f_g"


def _block(name=A3G) -> dict:
    return yaml.safe_load(BLOCKS.read_text(encoding="utf-8"))["controller_server"][
        "ros__parameters"][name]


def test_goal_controller_adds_the_block_and_the_name_with_the_speed_cap(tmp_path):
    base = _sim(NAV, tmp_path / "plain.yaml", max_speed=0.10)
    out = _sim(NAV, tmp_path / "a3g.yaml", max_speed=0.10, goal_controller=A3G)
    plain, sim = (yaml.safe_load(p.read_text(encoding="utf-8")) for p in (base, out))
    controllers = sim["controller_server"]["ros__parameters"]
    assert controllers["controller_plugins"][-1] == A3G
    assert controllers["controller_plugins"][:-1] == plain["controller_server"][
        "ros__parameters"]["controller_plugins"]
    assert controllers[A3G] == {**_block(), "vx_max": 0.10}
    # 블록과 목록 말고는 그대로
    del controllers[A3G]
    controllers["controller_plugins"].pop()
    assert sim == plain


def test_goal_controller_keeps_the_block_speed_when_no_cap_is_given(tmp_path):
    sim = yaml.safe_load(_sim(NAV, tmp_path / "x.yaml", goal_controller=A3G)
                         .read_text(encoding="utf-8"))
    assert sim["controller_server"]["ros__parameters"][A3G] == _block()


def test_an_empty_goal_controller_adds_no_block_and_matches_the_default_call(tmp_path):
    blocks = yaml.safe_load(BLOCKS.read_text(encoding="utf-8"))["controller_server"]["ros__parameters"]
    base = yaml.safe_load(NAV.read_text(encoding="utf-8"))["controller_server"]["ros__parameters"]
    for speed in (None, 0.10):
        a = _sim(NAV, tmp_path / "a.yaml", max_speed=speed)
        b = _sim(NAV, tmp_path / "b.yaml", max_speed=speed, goal_controller="")
        assert a.read_bytes() == b.read_bytes()
        controllers = yaml.safe_load(b.read_text(encoding="utf-8"))["controller_server"]["ros__parameters"]
        # 블록 이름은 설정에도 목록에도 없고, 목록은 실물 목록 + 시뮬 자동 MPPI뿐이다(고치기 전과 같은 목록)
        assert not set(blocks) & (set(controllers) | set(controllers["controller_plugins"]))
        assert controllers["controller_plugins"] == [*base["controller_plugins"], "FollowPathMPPI"]


def test_an_unknown_or_repeated_goal_controller_stops(tmp_path):
    with pytest.raises(ValueError, match="is not a block of"):
        _sim(NAV, tmp_path / "x.yaml", goal_controller="FollowPathNope")
    # 블록 이름이 base에 이미 있으면(설정만, 목록만) 멈춘다: 없는 이름 검사를 지나 중복 검사에 닿는다
    for where in ("block", "list"):
        data = yaml.safe_load(NAV.read_text(encoding="utf-8"))
        controllers = data["controller_server"]["ros__parameters"]
        if where == "block":
            controllers[A3G] = _block()
        else:
            controllers["controller_plugins"] = [*controllers["controller_plugins"], A3G]
        base = tmp_path / f"base_{where}.yaml"
        base.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        with pytest.raises(ValueError, match="is already in"):
            _sim(base, tmp_path / f"y_{where}.yaml", goal_controller=A3G)
