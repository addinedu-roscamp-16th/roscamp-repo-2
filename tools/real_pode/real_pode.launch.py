"""실물 Pode 한 대를 /<namespace> 안에서 띄운다: 제조사 bringup, cmd_vel 감시, Nav2 + AMCL, pode_fsm,
(avoidance:=observe|drive면) 볼트 거르기 · LiDAR 회피 노드 · 바퀴 선택기.

하나라도 끝나면 전체를 내린다(bringup이 모터를 끈다).
"""
import sys
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    ExecuteProcess,
    GroupAction,
    IncludeLaunchDescription,
    LogInfo,
    OpaqueFunction,
    RegisterEventHandler,
    SetLaunchConfiguration,
    Shutdown,
)
from launch.conditions import IfCondition, UnlessCondition
from launch.event_handlers import OnProcessExit
from launch.launch_description_sources import (
    AnyLaunchDescriptionSource,
    PythonLaunchDescriptionSource,
)
from launch.substitutions import Command, LaunchConfiguration, PathJoinSubstitution, TextSubstitution
from launch_ros.actions import Node, PushRosNamespace, SetParameter, SetRemap
from launch_ros.substitutions import FindPackageShare

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from make_params import horizon_cap  # noqa: E402

MAPS = HERE / "maps"
PARAMS = HERE / "params"
# nav2.launch.py에 넘기는 인자(이 launch의 같은 이름 인자, 아래 FIXED는 고정값)
NAV2_ARGS = ("namespace", "use_sim_time", "map", "map_fine", "keepout_mask", "params_file",
             "avoidance_params_file", "initial_x", "initial_y", "initial_yaw",
             "peer_obstacles", "peer_robots", "log_level", "use_composition", "plan_keep",
             "follow_wall", "mppi_timed", "bt_after_plan_keep", "goal_controller",
             "cmd_vel_output", "pose_relay", "nav_lean")
# pode_fsm.launch.py에 넘기는 인자
FSM_ARGS = ("namespace", "use_sim_time", "heartbeat_timeout_s", "through_controller_id",
            "horizon_cap_mps", "battery_topic", "battery_type", "loc_trust", "avoidance_switch")
FIXED = {"use_sim_time": "false", "use_composition": "true",
         "through_controller_id": "FollowPathThrough"}
FOLLOW_WALL = "FollowWall"  # 청소 로봇의 다섯째 controller(pode_follow_wall)
# 볼트 거르기(팀원 코드 podeamr, 고치지 않음): 로봇에는 deploy.sh가 이 폴더로, PC에서는 저장소 자리를 쓴다
BOLT_FILTER = "lidar_filtered_pub.py"
AVOID_MODES = ("off", "observe", "drive")


def _bolt_filter_path() -> Path:
    for path in (HERE / BOLT_FILTER, HERE.parents[1] / "pode" / "podeamr" / BOLT_FILTER):
        if path.is_file():
            return path
    raise FileNotFoundError(f"{BOLT_FILTER} not found next to the launch file; run deploy.sh again")


def _avoidance_mode(context) -> str:
    mode = LaunchConfiguration("avoidance").perform(context).strip().lower()
    if mode not in AVOID_MODES:
        raise ValueError(f"avoidance must be one of {', '.join(AVOID_MODES)}, not '{mode}'")
    # Nav2 벽 띠 거르기(pode_scan_filter)도 /<ns>/scan_filtered를 낸다. 두 거르개가 한 이름에 겹치지 않게 막는다
    strips = context.launch_configurations.get("narrow_strips", "").strip()
    if mode != "off" and strips:
        raise ValueError("avoidance does not take narrow_strips: both filters publish scan_filtered")
    return mode


def _avoid_switch(context):
    # ---- Nav2 출력 이름과 FSM 스위치: drive일 때만 선택기 앞(cmd_vel_nav)으로 ----
    drive = _avoidance_mode(context) == "drive"
    return [SetLaunchConfiguration("cmd_vel_output", "cmd_vel_nav" if drive else "cmd_vel"),
            SetLaunchConfiguration("avoidance_switch", "true" if drive else "false")]


def _one_core(context, executable):
    core = LaunchConfiguration("avoid_core").perform(context).strip()
    if not core:
        return []
    if core not in ("0", "1", "2", "3"):
        raise ValueError(f"avoid_core must be 0~3 or empty, not '{core}'")
    return [SetLaunchConfiguration("launch-prefix", f"taskset -c {core}"),
            SetLaunchConfiguration("launch-prefix-filter", executable)]


def _avoidance(context):
    # ---- observe: 판단 로그만(Nav2가 cmd_vel로 달린다). drive: 선택기가 cmd_vel의 유일한 움직임 발행자 ----
    mode = _avoidance_mode(context)
    if mode == "off":
        return []
    ns = LaunchConfiguration("namespace").perform(context).strip("/")
    drive = mode == "drive"
    out = [
        LogInfo(msg=f"real_pode: avoidance {mode}"
                    + (" (wheels: selector, isolated test zone)" if drive else " (no wheels)")),
        ExecuteProcess(cmd=["python3", str(_bolt_filter_path()), "--ros-args",
                            "-r", f"__ns:=/{ns}", "-r", f"/scan:=/{ns}/scan",
                            "-r", f"/scan_filtered:=/{ns}/scan_filtered"],
                       name="bolt_filter", output="screen"),
        # 파이썬 스레드끼리 코어를 다투면 판단이 느려져, 회피 노드만 한 코어에 묶는다(비면 묶지 않음)
        *_one_core(context, "lidar_avoidance"),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(Path(get_package_share_directory("pode_avoidance"))
                                              / "launch" / "lidar_avoidance.launch.py")),
            launch_arguments={"namespace": ns, "use_sim_time": "false",
                              "enable_motion": "1" if drive else "0",
                              "external_selector_ready": "true" if drive else "false",
                              # 허가 영역 검사가 아직 없다: drive는 사람을 비운 시험장에서만 쓴다
                              "isolated_zone_approved": "1" if drive else "0",
                              "scan_topic": "scan_filtered"}.items()),
        SetLaunchConfiguration("launch-prefix", ""),
    ]
    if drive:
        out.append(Node(package="pode_avoidance", executable="drive_selector",
                        name="drive_selector", namespace=ns, output="screen",
                        parameters=[{"use_sim_time": False}]))
    return out


def _fsm(context):
    # ---- horizon_cap_mps: 비면 params_file의 FollowPath 속도 ----
    def value(name):
        return LaunchConfiguration(name).perform(context)

    cap = horizon_cap(value("horizon_cap_mps"), value("params_file"))
    given = {name: FIXED.get(name) or LaunchConfiguration(name) for name in FSM_ARGS}
    given["horizon_cap_mps"] = cap
    # 길 유지(plan_keep)를 끄면 plan_kept를 낼 노드가 없다. nav_goal 구간 길 보고는 planner의 plan을 읽는다(시뮬과 같다).
    # plan_keep을 선언하지 않고 _fsm만 부르는 launch는 기본(켬)과 같다
    keep = context.launch_configurations.get("plan_keep", "true")
    given["move_plan_source_topic"] = "plan_kept" if keep.strip().lower() == "true" else "plan"
    # 자세 중계를 켜면 FSM도 /tf · odom 대신 그것을 받는다. 두 스위치 모두 선언하지 않은 launch에서는 끔
    relay = context.launch_configurations.get("pose_relay", "false")
    given["pose_relay_topic"] = "pose_relay" if relay.strip().lower() == "true" else ""
    given["lean_timers"] = context.launch_configurations.get("lean_timers", "false")
    wall = value("follow_wall").strip().lower() == "true"
    if wall:  # 청소 로봇: through를 비워 앞 경로가 모두 controller_id(FollowWall)
        given["through_controller_id"] = ""
    fsm = Path(get_package_share_directory("pode_fsm"))
    include = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(fsm / "launch" / "pode_fsm.launch.py")),
        launch_arguments=given.items())
    out = [LogInfo(msg=f"real_pode: pode_fsm horizon_cap_mps {cap}")]
    scoped = []
    if value("dock_aside") == "true":
        # 서버 이름은 계약의 절대 이름(/<ns>/dock)이라 절대 이름으로 비킨다(시뮬과 같다)
        ns = value("namespace")
        out.append(LogInfo(msg=f"real_pode: dock_aside on, pode_fsm Dock -> /{ns}/dock_fsm"
                               f" (PC dock stub must serve /{ns}/dock)"))
        scoped.append(SetRemap(f"/{ns}/dock", f"/{ns}/dock_fsm"))
    if wall:  # pode_fsm.launch.py에 인자가 없어 이 무리에서만 바꾼다
        out.append(LogInfo(msg=f"real_pode: cleaner, pode_fsm controller_id {FOLLOW_WALL}"))
        scoped.append(SetParameter("controller_id", FOLLOW_WALL))
    out.append(GroupAction([*scoped, include]) if scoped else include)
    return out


def _bringup_without_jsp():
    """핑키 bringup_robot.launch.xml을 joint_state_publisher만 빼고 펼친다(값은 원본과 같다).

    jsp는 바퀴 · 캐스터 프레임 4개만 내고 한 코어의 16.7 %를 쓴다(12-15 실물 pode3).
    """
    text = TextSubstitution
    # upload_robot.launch.py의 robot_state_publisher(namespace "", is_sim false, cam_tilt_deg 0)
    rsp = Node(
        package="robot_state_publisher", executable="robot_state_publisher",
        name="robot_state_publisher", namespace=LaunchConfiguration("namespace"),
        parameters=[{
            "ignore_timestamp": False,
            "use_sim_time": text(text="false"),
            "robot_description": Command([
                "xacro ",
                PathJoinSubstitution([FindPackageShare("pinky_description"), "urdf/robot.urdf.xacro"]),
                " namespace:=", text(text=""),
                " is_sim:=", text(text="false"),
                " cam_tilt_deg:=", text(text="0")]),
            "frame_prefix": [text(text="")],
        }])
    lidar = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(PathJoinSubstitution(
            [FindPackageShare("sllidar_ros2"), "launch", "sllidar_c1_launch.py"])),
        launch_arguments={"serial_port": "/dev/ttyS0", "frame_id": "rplidar_link",
                          "inverted": "false", "angle_compensate": "true",
                          "scan_mode": "DenseBoost"}.items())
    def bringup(**kwargs):
        return Node(
            package="pinky_bringup", executable="bringup",
            parameters=[PathJoinSubstitution([FindPackageShare("pinky_bringup"), "config",
                                              "pinky_params.yaml"]),
                        {"wheel_radius": text(text="0.027")},
                        {"wheel_separation": text(text="0.0961")}], **kwargs)

    # bringup의 관절 이름은 URDF와 달라, robot_state_publisher가 받으면 빈 tf를 낸다.
    # 끄면 아무도 안 듣는 이름으로 돌린다
    joint_states = LaunchConfiguration("bringup_joint_states")
    battery = Node(package="pinky_bringup", executable="battery_publisher")
    return [rsp, lidar, bringup(condition=IfCondition(joint_states)),
            bringup(condition=UnlessCondition(joint_states),
                    remappings=[("joint_states", "joint_states_unused")]), battery]


def generate_launch_description():
    arg = LaunchConfiguration
    ns = arg("namespace")
    nav = Path(get_package_share_directory("pode_nav_config"))
    bringup = Path(get_package_share_directory("pinky_bringup"))
    nav2_given = {name: FIXED.get(name) or arg(name) for name in NAV2_ARGS}

    return LaunchDescription([
        DeclareLaunchArgument("namespace", default_value="pode1"),
        DeclareLaunchArgument("initial_x", default_value="0.12"),
        DeclareLaunchArgument("initial_y", default_value="0.10"),
        DeclareLaunchArgument("initial_yaw", default_value="1.5708"),
        # costmap 지도(1 cm, 좁은 틈 costmap. 옛 2.5 cm는 map:=.../arena_v7_a.yaml)
        DeclareLaunchArgument("map", default_value=str(MAPS / "arena_v7_a1.yaml")),
        # 위치 추정은 도면 1 cm 지도(시뮬과 같다). 옛 SLAM 지도는 map_fine:=.../arena_real_slam.yaml
        DeclareLaunchArgument("map_fine", default_value=str(MAPS / "arena_v7_fine.yaml")),
        DeclareLaunchArgument("keepout_mask", default_value=str(MAPS / "arena_v7_keepout.yaml"),
                              description="비우면 keepout을 끈다"),
        DeclareLaunchArgument("params_file", default_value=str(PARAMS / "nav2_params.yaml"),
                              description="make_params.py가 만든 사본"),
        DeclareLaunchArgument("avoidance_params_file",
                              default_value=str(PARAMS / "avoidance.yaml"),
                              description="make_params.py가 만든 사본(FollowPathGoal 속도)"),
        DeclareLaunchArgument("peer_obstacles", default_value="false",
                              description="두 대 이상이면 true와 peer_robots"),
        DeclareLaunchArgument("peer_robots", default_value="",
                              description="예: pode1,pode2"),
        DeclareLaunchArgument("horizon_cap_mps", default_value="",
                              description="비면 params_file의 FollowPath 속도"),
        DeclareLaunchArgument("heartbeat_timeout_s", default_value="1.5",
                              description="0이면 관제 heartbeat가 끊겨도 서지 않는다"),
        # 핑키 프로 bringup의 battery_publisher가 /<ns>/battery/percent(Float32, 0~100)를 낸다
        DeclareLaunchArgument("battery_topic", default_value="battery/percent",
                              description="배터리 토픽(/<namespace> 안). 비면 배터리를 모름으로 알린다"),
        DeclareLaunchArgument("battery_type", default_value="Float32",
                              description="battery_topic의 메시지 형: Float32(퍼센트 0~100)"
                                          " 또는 BatteryState(percentage 0~1)"),
        DeclareLaunchArgument("dock_aside", default_value="false",
                              description="true면 pode_fsm Dock 서버를 /<ns>/dock_fsm으로 비킨다"),
        DeclareLaunchArgument("plan_keep", default_value="true",
                              description="true(기본)면 길 유지 노드(pode_plan_keep)와 _goal_keep 행동 트리를 쓴다"),
        DeclareLaunchArgument("bt_after_plan_keep", default_value="true",
                              description="true(기본)면 주행 쪽 Nav2를 compute_path_keep"
                                          " 서버가 보인 뒤에 켠다(bt_navigator"
                                          " 'Error loading XML' 경합 고침)."
                                          " false면 예전 순서"),
        DeclareLaunchArgument("follow_wall", default_value="false",
                              description="true면 청소 로봇: Nav2에 FollowWall을 더하고 pode_fsm의"
                                          " 앞 경로를 모두 그것으로(pode_follow_wall이 깔려 있어야)"),
        DeclareLaunchArgument("mppi_timed", default_value="false",
                              description="true면 MPPI 측정: Nav2 goal을 FollowPathMPPI(L1 +"
                                          " TimingShim)로(nav2_mppi_controller와"
                                          " pode_timing_shim이 깔려 있어야)"),
        DeclareLaunchArgument("goal_controller", default_value="",
                              description="비면 지금과 같다(FollowPathGoal). 주면 Nav2 goal을 그"
                                          " controller로 시작한다(params_file의 controller 목록에"
                                          " 있어야. start.sh NAV_CTL이 준다)"),
        DeclareLaunchArgument("loc_trust", default_value="true",
                              description="시작 자리 확인(pode_fsm). false면 끈다"),
        DeclareLaunchArgument("avoidance", default_value="off",
                              description="off(기본)면 지금과 같다. observe면 볼트 거르기와 회피 노드를"
                                          " 판단만 하게 띄운다(바퀴는 Nav2). drive면 Nav2를 cmd_vel_nav로,"
                                          " 회피 노드가 움직이고 선택기가 cmd_vel을 낸다(사람을 비운"
                                          " 시험장에서만: 허가 영역 검사가 없다)"),
        DeclareLaunchArgument("pose_relay", default_value="false",
                              description="true면 C++ 자세 중계(pode_pose_relay)를 띄우고 pode_fsm이"
                                          " /tf · odom 대신 그것을 듣는다"),
        DeclareLaunchArgument("nav_lean", default_value="false",
                              description="true면 Nav2 bond 토픽을 manager마다 나누고 노드 박동을"
                                          " 0.5 s로(끊김 판단 4.0 s는 그대로)"),
        DeclareLaunchArgument("lean_timers", default_value="false",
                              description="true면 pode_fsm의 제어 · 상태 · 마커를 타이머 하나로"),
        DeclareLaunchArgument("watchdog_cpp", default_value="false",
                              description="true면 cmd_vel 감시를 C++ 판(pode_cmd_watchdog)으로"),
        DeclareLaunchArgument("avoid_core", default_value="",
                              description="0~3이면 lidar_avoidance를 그 코어에만 돌린다. 비면 묶지 않는다"),
        DeclareLaunchArgument("log_level", default_value="warn"),
        DeclareLaunchArgument("joint_state_publisher", default_value="true",
                              description="false면 제조사 bringup을 joint_state_publisher만 빼고"
                                          " 펼친다(바퀴 · 캐스터 프레임 4개가 빠진다)"),
        DeclareLaunchArgument("bringup_joint_states", default_value="true",
                              description="false면 bringup의 joint_states를 아무도 안 듣는 이름으로"
                                          " 돌린다(빈 tf가 사라진다."
                                          " joint_state_publisher:=false와 함께만)"),
        # ---- 제조사 bringup ----
        GroupAction([
            PushRosNamespace(ns),
            SetRemap("/tf", "tf"),
            SetRemap("/tf_static", "tf_static"),
            # bringup 안의 upload_robot.launch.py에도 namespace 인자가 있다(틀 앞머리와 두 번째
            # namespace를 붙인다). 우리 값이 그리로 새면 안 된다
            SetLaunchConfiguration("namespace", ""),
            IncludeLaunchDescription(AnyLaunchDescriptionSource(
                str(bringup / "launch" / "bringup_robot.launch.xml")),
                condition=IfCondition(arg("joint_state_publisher"))),
            # 같은 범위 안에서 펼친다(scoped=False: 위 이름공간 · remap · namespace ""를 그대로 쓴다)
            GroupAction(_bringup_without_jsp(), scoped=False,
                        condition=UnlessCondition(arg("joint_state_publisher"))),
        ]),
        # ---- cmd_vel 감시 ----
        ExecuteProcess(cmd=["python3", str(HERE / "cmd_watchdog.py"), ["/", ns, "/cmd_vel"]],
                       name="cmd_watchdog", output="screen",
                       condition=UnlessCondition(arg("watchdog_cpp"))),
        Node(package="pode_cmd_watchdog", executable="cmd_watchdog", output="screen",
             arguments=[["/", ns, "/cmd_vel"]], condition=IfCondition(arg("watchdog_cpp"))),
        # ---- 회피 스위치(Nav2 출력 이름, FSM avoidance_switch) ----
        OpaqueFunction(function=_avoid_switch),
        # ---- Nav2 + AMCL ----
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(nav / "launch" / "nav2.launch.py")),
            launch_arguments=nav2_given.items()),
        LogInfo(msg="real_pode: MPPI measure on, Nav2 goals use FollowPathMPPI (L1 + TimingShim)",
                condition=IfCondition(arg("mppi_timed"))),
        # ---- pode_fsm ----
        OpaqueFunction(function=_fsm),
        # ---- 회피(볼트 거르기, 회피 노드, 선택기) ----
        OpaqueFunction(function=_avoidance),
        # ---- 하나라도 끝나면 모두 내린다 ----
        RegisterEventHandler(OnProcessExit(on_exit=[
            LogInfo(msg="real_pode: a process ended, shutting everything down"),
            Shutdown(reason="a process of the robot launch ended")])),
    ])
