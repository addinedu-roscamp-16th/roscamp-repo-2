"""one_pode.launch.py와 gz.launch.py가 같이 쓰는 launch 조각: Gazebo 월드, 브리지, Pode.
LOCALHOST 탐색에서 DDS 참여자는 32개 정도만 서로 보이므로 브리지는 하나, 3대일 때 Nav2는 로봇마다 프로세스 하나로 묶는다.
"""
from __future__ import annotations

import copy
import math
import os
import sys
import tempfile
from pathlib import Path

import yaml
from launch.actions import (
    AppendEnvironmentVariable,
    ExecuteProcess,
    GroupAction,
    IncludeLaunchDescription,
    RegisterEventHandler,
    SetEnvironmentVariable,
    Shutdown,
)
from launch.event_handlers import OnProcessExit
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import Command
from launch_ros.actions import Node, SetParameter, SetRemap
from launch_ros.parameter_descriptions import ParameterValue

from fleet_gz_sim import pode_model
from fleet_gz_sim.arena import WORLD

TF_REMAPS = [("/tf", "tf"), ("/tf_static", "tf_static")]
FOLLOW_WALL = "FollowWall"  # 청소 로봇의 다섯째 controller(pode_follow_wall)


def share(package: str) -> Path:
    from ament_index_python.packages import get_package_share_directory
    return Path(get_package_share_directory(package))


def bridge_args(ns: str) -> tuple[list[str], list[tuple[str, str]]]:
    """gz 토픽 /model/<ns>/... ↔ ROS 토픽 /<ns>/... (/clock은 bridge()가 한 번만 넣는다)."""
    pairs = [
        ("scan", "scan", "sensor_msgs/msg/LaserScan", "[", "gz.msgs.LaserScan"),
        ("odom", "odom", "nav_msgs/msg/Odometry", "[", "gz.msgs.Odometry"),
        ("tf", "tf", "tf2_msgs/msg/TFMessage", "[", "gz.msgs.Pose_V"),
        ("joint_states", "joint_states", "sensor_msgs/msg/JointState", "[", "gz.msgs.Model"),
        ("cmd_vel", "cmd_vel", "geometry_msgs/msg/Twist", "]", "gz.msgs.Twist"),
        ("truth", "sim/truth", "nav_msgs/msg/Odometry", "[", "gz.msgs.Odometry"),
    ]
    args, remaps = [], []
    for gz_name, ros_name, ros_type, direction, gz_type in pairs:
        gz_topic = f"/model/{ns}/{gz_name}"
        args.append(f"{gz_topic}@{ros_type}{direction}{gz_type}")
        remaps.append((gz_topic, f"/{ns}/{ros_name}"))
    return args, remaps


def world(gui: bool, world_file: str) -> list:
    """Gazebo 서버(끝나면 launch도 끝)와 화면. 월드 이름은 WORLD다."""
    server = ExecuteProcess(cmd=["gz", "sim", "-r", "-s", "-v", "2", world_file],
                            name="gz_server", output="screen")
    actions = [
        # gz-transport도 이 컴퓨터 안에서만 쓰고, 다른 시뮬과 섞이지 않게 칸막이를 나눈다
        SetEnvironmentVariable("GZ_IP", "127.0.0.1"),
        SetEnvironmentVariable("GZ_PARTITION", os.environ.get(
            "GZ_PARTITION", f"fleet_gz_{os.environ['ROS_DOMAIN_ID']}")),
        # 제조사 메시(package://pinky_description/...)를 Gazebo가 찾게 한다
        AppendEnvironmentVariable("GZ_SIM_RESOURCE_PATH", str(share("pinky_description").parent)),
        server,
        RegisterEventHandler(OnProcessExit(target_action=server, on_exit=[Shutdown()])),
    ]
    if gui:
        actions.append(ExecuteProcess(cmd=["gz", "sim", "-g", "-v", "2"], name="gz_gui",
                                      output="screen"))
    return actions


def bridge(robots) -> Node:
    """Gazebo 시계와 모든 로봇의 토픽을 잇는 브리지 프로세스 하나. /clock은 한 번만 넣는다."""
    args, remaps = ["/clock@rosgraph_msgs/msg/Clock[gz.msgs.Clock"], []
    for ns in robots:
        robot_args, robot_remaps = bridge_args(ns)
        args += robot_args
        remaps += robot_remaps
    return Node(package="ros_gz_bridge", executable="parameter_bridge", name="gz_bridge",
                output="screen", arguments=args, remappings=remaps,
                parameters=[{"use_sim_time": True}])


def _rviz_config(ns: str) -> str:
    text = (share("pode_nav_config") / "rviz" / "pode_nav.rviz").read_text(encoding="utf-8")
    out = Path(tempfile.gettempdir()) / f"pode_nav_{ns}.rviz"
    out.write_text(text.replace("<robot_namespace>", f"/{ns}"), encoding="utf-8")
    return str(out)


# 시뮬 AMCL(sim_amcl 인자). real(기본)이면 실물 nav2_params.yaml의 AMCL 블록을 그대로 쓴다.
# laser_max_range(실물 100.0)도 남기지 않는다: AMCL은 scan의 range_max(시뮬 라이다 12.0)와
# 이 값 가운데 작은 것을 쓰므로 시뮬에서도 옛 값과 같은 12.0이다.
# legacy는 12-13 15시 전 시뮬 판의 값(옛 판을 다시 잴 때만). 지도 밖 카트 옆에서 방향이
# 22 ~ 50° 틀어졌고 실물 값은 3.4° 이하였다(exp/turn-band-watch-1213 README).
SIM_AMCL_REAL, SIM_AMCL_LEGACY = "real", "legacy"
LEGACY_SIM_AMCL = {"z_hit": 0.95, "z_rand": 0.05, "max_beams": 120, "laser_max_range": 12.0,
                   "update_min_d": 0.05, "update_min_a": 0.05}
SIM_AMCL_VALUES = {SIM_AMCL_REAL: {}, SIM_AMCL_LEGACY: LEGACY_SIM_AMCL}


def sim_amcl_of(text: str) -> str:
    """sim_amcl 인자를 real이나 legacy로. 비면 real, 그 밖이면 멈춘다(오타가 옛 값으로 바뀌지 않게)."""
    mode = text.strip().lower() or SIM_AMCL_REAL
    if mode not in SIM_AMCL_VALUES:
        raise ValueError(f"sim_amcl must be {SIM_AMCL_REAL} or {SIM_AMCL_LEGACY}, got {text!r}")
    return mode

# Nav2 controller 넷(pode_nav_config): 잠금 경계 경로, Retreat 경로, nav_goal(bt_navigator)용.
THROUGH_CONTROLLER = "FollowPathThrough"
REVERSE_CONTROLLER = "FollowPathReverse"
GOAL_CONTROLLER = "FollowPathGoal"
# 비교용 Nav2 goal MPPI(ControllerSelector로 고를 때만 씀). 속도 상한은 vx_max
MPPI_CONTROLLER = "FollowPathMPPI"
# ---- 회피 패키지 ----
AVOIDANCE_PACKAGE = "pode_avoidance"
AVOIDANCE_FILE = Path("params") / "avoidance.yaml"
GOAL_CONTROLLER_KEY = "follow_path_goal"
CONTROLLERS = ("FollowPath", THROUGH_CONTROLLER, REVERSE_CONTROLLER, GOAL_CONTROLLER)
# 고정 경로를 모는 controller. fixed_line_collision_check가 거짓이면 이 셋만 충돌 검사를 끈다(시뮬 전용, launch 인자 기본은 끔).
# 마당 goal(FollowPathGoal)은 늘 켠다.
FIXED_LINE_CONTROLLERS = ("FollowPath", THROUGH_CONTROLLER, REVERSE_CONTROLLER)
# 경기장 속도 상한. 기본과 위 끝은 pode_nav_config/params/nav_speed.yaml이 단일 출처다.
NAV_SPEED_FILE = Path("params") / "nav_speed.yaml"
SLOWEST_SPEED_MPS = 0.05
# sim_stand_in이 내는 로봇별 시뮬 배터리 토픽. low_battery가 있으면 pode_fsm이 본다
BATTERY_TOPIC = "/{robot}/sim/battery"


def nav_speed_mps(path: Path | None = None) -> float:
    """단일 출처의 주행 최고 속도(m/s)."""
    path = share("pode_nav_config") / NAV_SPEED_FILE if path is None else Path(path)
    value = float(yaml.safe_load(path.read_text(encoding="utf-8"))["nav_speed_mps"])
    if not (math.isfinite(value) and value > 0):
        raise ValueError(f"{path}: nav_speed_mps must be above 0, got {value!r}")
    return value


def speed_of(text) -> float:
    """launch 인자 nav_max_speed. 비면 nav_speed_mps(). 오타가 최고 속도로 바뀌지 않게 막는다."""
    top = nav_speed_mps()
    if not str(text).strip():
        return top
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"nav_max_speed must be a number in m/s, got {text!r}") from None
    low, high = min(SLOWEST_SPEED_MPS, top), top
    if not (math.isfinite(value) and low <= value <= high):
        raise ValueError(f"nav_max_speed must be from {low} to {high} m/s, got {text!r}")
    return value


def merge(into: dict, extra: dict) -> dict:
    """extra를 into에 깊이 덮는다(dict끼리는 안으로, 나머지는 바꿔 넣음). into를 돌려준다."""
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            merge(into[key], value)
        else:
            into[key] = value
    return into


# ---- 덮어쓰기가 매핑을 통째로 바꾸는 곳 ----
def replaced_mappings(into: dict, extra: dict, prefix: str = "") -> list[str]:
    found = []
    for key, value in extra.items():
        if not isinstance(into.get(key), dict):
            continue
        if isinstance(value, dict):
            found += replaced_mappings(into[key], value, f"{prefix}{key}.")
        else:
            found.append(f"{prefix}{key}")
    return found


# ---- 통로 먼저(시뮬 시험): 전역 장애물 층을 끈 채 시작하고 aisle_first 노드가 켜고 끈다 ----
AISLE_FIRST_OVERRIDES = {"global_costmap": {"global_costmap": {"ros__parameters": {
    "obstacle_layer": {"enabled": False}}}}}

# 회피 연동 시연: Nav2 전역 계획은 상자를 무시하고, 로봇의 LiDAR 회피가 상자를 맡는다.
# local costmap과 controller의 충돌 검사는 그대로 켠다.
AVOIDANCE_DEMO_PATH_OVERRIDES = {"global_costmap": {"global_costmap": {"ros__parameters": {
    "obstacle_layer": {"enabled": False}}}}}


def with_avoidance_demo_path(overrides: dict | None) -> dict:
    return merge(copy.deepcopy(overrides or {}), copy.deepcopy(AVOIDANCE_DEMO_PATH_OVERRIDES))


def with_aisle_first(overrides: dict | None) -> dict:
    """nav_overrides 위에 전역 장애물 층 끔을 덮은 새 dict. overrides는 바꾸지 않는다."""
    return merge(copy.deepcopy(overrides or {}), copy.deepcopy(AISLE_FIRST_OVERRIDES))


def aisle_first(ns: str) -> Node:
    return Node(package="fleet_gz_sim", executable="aisle_first", name="aisle_first",
                namespace=ns, output="screen", remappings=TF_REMAPS,
                parameters=[{"use_sim_time": True}])


def avoidance_file(package: str = AVOIDANCE_PACKAGE) -> Path:
    return share(package) / AVOIDANCE_FILE


NAV_CTL_BLOCKS = Path("params") / "nav_ctl_blocks.yaml"


def nav_ctl_blocks() -> dict:
    """시연 묶음의 Nav2 goal controller 블록(pode_nav_config/params/nav_ctl_blocks.yaml): 이름 -> 설정."""
    text = (share("pode_nav_config") / NAV_CTL_BLOCKS).read_text(encoding="utf-8")
    return yaml.safe_load(text)["controller_server"]["ros__parameters"]


def goal_controller_of(text: str) -> str:
    """goal_controller 인자를 블록 이름으로. 비면 비고, 블록에 없는 이름이면 멈춘다(오타가 그냥 지나가지 않게)."""
    name = text.strip()
    if name and name not in nav_ctl_blocks():
        raise ValueError(f"goal_controller {text!r} is not a block of {NAV_CTL_BLOCKS}: "
                         + ", ".join(nav_ctl_blocks()))
    return name


def sim_nav_params(base: Path, out: Path, amcl: dict | None = None,
                   max_speed: float | None = None, overrides: dict | None = None,
                   fixed_line_check: bool = True, avoidance: Path | None = None,
                   auto_mppi: bool = True, goal_controller: str = "") -> Path:
    """base(실물 Nav2 설정)에 시뮬 값을 덮어 out에 쓴다. base는 바꾸지 않는다.
    덮는 것: FollowPathGoal(회피 파일), AMCL(amcl을 줄 때만, 비면 실물 블록 그대로), overrides, controller 충돌 검사(fixed_line_check가 거짓일 때만 고정 경로 셋을 끔), max_speed 속도 상한.
    auto_mppi: 거짓이면 FollowPathMPPI를 목록에 저절로 더하지 않는다(10 Hz MPPI 단계 묶음).
    goal_controller: 주면 nav_ctl_blocks.yaml의 같은 이름 블록을 controller_server에 더하고 controller_plugins 끝에 붙인다
      (실물 키트 make_params.py --nav-ctl과 같다). vx_max는 max_speed(None이면 블록 값). 없는 이름이거나 이미 있으면 멈춘다.
    """
    data = yaml.safe_load(base.read_text(encoding="utf-8"))
    if GOAL_CONTROLLER not in data["controller_server"]["ros__parameters"] and avoidance:
        data["controller_server"]["ros__parameters"][GOAL_CONTROLLER] = yaml.safe_load(
            Path(avoidance).read_text(encoding="utf-8"))[GOAL_CONTROLLER_KEY]
    data["amcl"]["ros__parameters"].update(amcl or {})
    replaced = replaced_mappings(data, overrides or {})
    if replaced:
        raise ValueError("nav_overrides may not replace a mapping with a non-mapping: "
                         + ", ".join(replaced))
    merge(data, copy.deepcopy(overrides or {}))
    controllers = data["controller_server"]["ros__parameters"]
    if (auto_mppi and MPPI_CONTROLLER in controllers
            and MPPI_CONTROLLER not in controllers["controller_plugins"]):
        controllers["controller_plugins"] = [*controllers["controller_plugins"], MPPI_CONTROLLER]
    missing = [name for name in CONTROLLERS if name not in controllers]
    if missing:
        raise ValueError(f"{base} has no controller {', '.join(missing)}")
    if goal_controller:
        blocks = nav_ctl_blocks()
        if goal_controller not in blocks:
            raise ValueError(f"goal_controller {goal_controller!r} is not a block of "
                             f"{NAV_CTL_BLOCKS}: {', '.join(blocks)}")
        if goal_controller in controllers or goal_controller in controllers["controller_plugins"]:
            raise ValueError(f"goal_controller {goal_controller!r} is already in {base}")
        block = copy.deepcopy(blocks[goal_controller])
        if max_speed is not None:
            block["vx_max"] = float(max_speed)
        controllers[goal_controller] = block
        controllers["controller_plugins"] = [*controllers["controller_plugins"], goal_controller]
    # FollowPathGoal은 RPP가 아닐 수 있어, 아래 두 RPP 키는 다른 플러그인에 넣지 않는다(속도 상한은 회피 파일이 지킨다)
    names = [name for name in CONTROLLERS
             if name != GOAL_CONTROLLER or "desired_linear_vel" in controllers[name]]
    rpps = [controllers[name] for name in names]
    for name in names:
        controllers[name]["use_collision_detection"] = (
            fixed_line_check or name not in FIXED_LINE_CONTROLLERS)
    if max_speed is not None:
        top = max(rpp["desired_linear_vel"] for rpp in rpps)
        if (isinstance(max_speed, bool) or not isinstance(max_speed, int | float)
                or not 0 < max_speed <= top):
            raise ValueError(f"max_speed {max_speed!r} must be a number above 0 and at most "
                             f"the robot's {top} m/s")
        for rpp in rpps:
            rpp["desired_linear_vel"] = min(float(rpp["desired_linear_vel"]), float(max_speed))
        if MPPI_CONTROLLER in controllers:
            mppi = controllers[MPPI_CONTROLLER]
            own = float(mppi["vx_max"])
            capped = {**mppi, "vx_max": min(own, float(max_speed))}
            if "time_steps" in mppi:
                capped["time_steps"] = round(int(mppi["time_steps"]) * own / capped["vx_max"])
            controllers[MPPI_CONTROLLER] = capped
    out.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return out


def model(ns: str, x, y, yaw, lidar_noise: float | None = None,
          wheel_shape: str = pode_model.REAL) -> list:
    """Pode 모델만(robot_state_publisher와 Gazebo에 놓기). Nav2와 pode_fsm은 없다.
    lidar_noise: 라이다 거리 잡음 표준편차(m). None이면 모델 기본값(0.02).
    wheel_shape: 바퀴 충돌 모양. real(기본)은 실물 폭 0.112 m(바닥은 원판만 닿는다), sphere는 제조사 모델 그대로,
      disc는 구동 바퀴 간격 자리의 얇은 원판(pode_model.py).
    """
    if wheel_shape not in pode_model.SHAPES:
        raise ValueError(f"wheel_shape must be one of {pode_model.SHAPES}, got {wheel_shape!r}")
    me = share("fleet_gz_sim")
    noise = "" if lidar_noise is None else f" lidar_noise:={float(lidar_noise)}"
    xacro = ("xacro " if wheel_shape == pode_model.SPHERE
             else f"{sys.executable} -m fleet_gz_sim.pode_model {wheel_shape} ")
    description = ParameterValue(
        Command([xacro, str(me / "urdf" / "pode_sim.urdf.xacro"), f" name:={ns}{noise}"]),
        value_type=str)
    return [
        Node(package="robot_state_publisher", executable="robot_state_publisher",
             namespace=ns, output="screen", remappings=TF_REMAPS,
             parameters=[{"robot_description": description, "use_sim_time": True}]),
        Node(package="ros_gz_sim", executable="create", namespace=ns, output="screen",
             arguments=["-world", WORLD, "-name", ns, "-topic", f"/{ns}/robot_description",
                        "-x", str(x), "-y", str(y), "-z", "0.01", "-Y", str(yaw)]),
    ]


def pode(ns: str, x, y, yaw, *, nav_map: str, nav_map_fine: str, keepout_mask: str = "",
          heartbeat_timeout_s="1.5", nav_log_level="warn", fsm=True, rviz=False,
          dock_aside=False, nav_composition=False, through_controller_id=THROUGH_CONTROLLER,
          nav_max_speed: float | None = None, battery_topic: str = "",
          nav_overrides: dict | None = None, lidar_noise: float | None = None,
          fixed_line_check: bool = True, narrow_strips: str = "",
          wall_band_m: float = 0.05, peer_layer: bool = False,
          avoidance_package: str = AVOIDANCE_PACKAGE, vision_stand_in: bool = False,
          plan_keep: bool = True, plan_keep_node: bool = True, bt_xml: str = "",
          navigation_delay_s: float = 0.0, bt_after_plan_keep: bool = True,
          plan_keep_delay_s: float = 0.0, wheel_shape: str = pode_model.REAL,
          auto_mppi: bool = True, follow_wall: bool = False,
          fsm_extra: dict | None = None,
          amcl_offset: tuple[float, float, float] | None = None,
          sim_amcl: str = SIM_AMCL_REAL, goal_controller: str = "",
          avoidance_switch: bool = False) -> list:
    """Pode 한 대: 모델, Nav2, pode_fsm, RViz. 브리지는 bridge()에 이 로봇 이름을 넣는다.
    nav_map, nav_map_fine: 배치의 5 cm, 1 cm 지도. keepout_mask: 비면 keepout 없음. dock_aside: dock 서버를 /<ns>/dock_fsm으로 비킴.
    nav_max_speed: controller 최고 속도(m/s), None이면 nav_speed_mps(). fixed_line_check: 거짓이면 고정 경로 셋의 충돌 검사를 끈다.
    narrow_strips, wall_band_m: 스캔 거르개 좁은 띠(비면 거르개 없음). peer_layer: 다른 로봇 몸을 costmap에 찍는 층(임시).
    plan_keep: 참(기본)이면 Nav2 goal을 다시 계획할 때 비슷한 다른 길로 바꾸지 않는다(pode_plan_keep). plan_keep_node가 거짓이면 그 노드를 sim_stand_in이 낸다.
    bt_xml: navigate_to_pose 행동 트리 파일, 비면 nav2.launch.py가 plan_keep에 따라 고른다.
    navigation_delay_s: 시험용, 0보다 크면 주행 쪽 서버만 이만큼 늦게 켠다.
    bt_after_plan_keep: 참(기본)이면 주행 쪽을 compute_path_keep 서버가 보인 뒤에 켠다.
      거짓이면 예전 순서.
    plan_keep_delay_s: 시험용(켜는 순서 경합 재현), 0보다 크면 nav2.launch.py가 띄우는
      길 유지 노드를 늦게 띄운다.
    wheel_shape: 바퀴 충돌 모양(model()). auto_mppi: sim_nav_params().
    follow_wall: 청소 로봇. Nav2에 FollowWall을 더하고 pode_fsm의 앞 경로를 모두 그것으로(계획 6-1).
    amcl_offset: 시험용, AMCL 시작 자세만 (dx, dy, dyaw rad) 옮긴다(시작 자리 확인 G11).
    sim_amcl: real(기본)이면 실물 AMCL 값, legacy면 12-13 전 시뮬 값(LEGACY_SIM_AMCL).
    goal_controller: Nav2 goal을 모는 controller 블록 이름(sim_nav_params()). 비면 pode_nav_config 기본.
    """
    nav = share("pode_nav_config")
    nav_max_speed = nav_speed_mps() if nav_max_speed is None else nav_max_speed
    # 시험용: AMCL 시작 자세만 amcl_offset (dx, dy, dyaw rad)만큼 옮긴다. 모델은 제자리
    start = (x, y, yaw) if amcl_offset is None else tuple(
        float(v) + d for v, d in zip((x, y, yaw), amcl_offset, strict=True))
    start = tuple(str(v) for v in start)
    x, y, yaw = str(x), str(y), str(yaw)
    actions = [
        *model(ns, x, y, yaw, lidar_noise, wheel_shape),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(nav / "launch" / "nav2.launch.py")),
            launch_arguments={
                "namespace": ns, "use_sim_time": "true",
                "cmd_vel_output": "cmd_vel_nav" if avoidance_switch else "cmd_vel",
                "map": nav_map, "map_fine": nav_map_fine, "keepout_mask": keepout_mask,
                "initial_x": start[0], "initial_y": start[1], "initial_yaw": start[2],
                "log_level": nav_log_level,
                "narrow_strips": narrow_strips, "wall_band_m": str(wall_band_m),
                "peer_obstacles": "true" if peer_layer else "false", "peer_node": "false",
                "avoidance_package": avoidance_package,
                "vision_stand_in": "true" if vision_stand_in else "false",
                "plan_keep": "true" if plan_keep else "false",
                "plan_keep_node": "true" if plan_keep_node else "false",
                "bt_xml": bt_xml,
                "follow_wall": "true" if follow_wall else "false",
                "use_composition": "true" if nav_composition else "false",
                "navigation_delay_s": str(float(navigation_delay_s)),
                "bt_after_plan_keep": "true" if bt_after_plan_keep else "false",
                "plan_keep_delay_s": str(float(plan_keep_delay_s)),
                "goal_controller": goal_controller,
                "params_file": str(sim_nav_params(
                    nav / "params" / "nav2_params.yaml",
                    Path(tempfile.gettempdir()) / f"nav2_params_sim_{ns}_{os.getpid()}.yaml",
                    amcl=SIM_AMCL_VALUES[sim_amcl_of(sim_amcl)],
                    max_speed=nav_max_speed, overrides=nav_overrides,
                    fixed_line_check=fixed_line_check,
                    avoidance=avoidance_file(avoidance_package), auto_mppi=auto_mppi,
                    goal_controller=goal_controller)),
            }.items()),
    ]
    if fsm:
        fsm_args = {"namespace": ns, "use_sim_time": "true",
                    "avoidance_switch": "true" if avoidance_switch else "false",
                    "heartbeat_timeout_s": str(heartbeat_timeout_s),
                    # 청소 로봇은 through를 비워 앞 경로가 모두 controller_id(FollowWall)
                    "through_controller_id": "" if follow_wall else through_controller_id,
                    "horizon_cap_mps": str(nav_max_speed),
                    # 길 유지를 끄면 planner_server가 내는 plan을 읽는다
                    "move_plan_source_topic": "plan_kept" if plan_keep else "plan"}
        if battery_topic:
            fsm_args["battery_topic"] = battery_topic
        # pode_fsm.launch.py 인자를 그대로 더한다(예: follow_watch_s)
        fsm_args.update(fsm_extra or {})
        include = IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(share("pode_fsm") / "launch" /
                                              "pode_fsm.launch.py")),
            launch_arguments=fsm_args.items())
        scoped = [SetRemap(f"/{ns}/dock", f"/{ns}/dock_fsm")] if dock_aside else []
        if follow_wall:  # pode_fsm.launch.py에 인자가 없어 이 무리에서만 바꾼다
            scoped.append(SetParameter("controller_id", FOLLOW_WALL))
        actions.append(GroupAction([*scoped, include]) if scoped else include)
    if avoidance_switch:
        actions.append(Node(package="pode_avoidance", executable="drive_selector",
                            name="drive_selector", namespace=ns, output="screen",
                            parameters=[{"use_sim_time": True}]))
        actions.append(Node(package="pode_avoidance", executable="lidar_avoidance",
                            name="lidar_avoidance", namespace=ns, output="screen",
                            remappings=TF_REMAPS, parameters=[{"use_sim_time": True}],
                            additional_env={"AMR_ENABLE_MOTION": "1",
                                            "AMR_EXTERNAL_SELECTOR_READY": "true",
                                            "AMR_DEMO_ZONE_APPROVED": "1",
                                            "AMR_MAX_LATERAL_M": "0.17",
                                            "AMR_CMD_TOPIC": "cmd_vel_avoid"}))
    if rviz:
        actions.append(Node(package="rviz2", executable="rviz2", namespace=ns, output="log",
                            arguments=["-d", _rviz_config(ns)], remappings=TF_REMAPS,
                            parameters=[{"use_sim_time": True}]))
    return actions
