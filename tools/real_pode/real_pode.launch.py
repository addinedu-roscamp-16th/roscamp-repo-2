"""실물 Pode 한 대를 /<namespace> 안에서 띄운다: 제조사 bringup, cmd_vel 감시, Nav2 + AMCL, pode_fsm.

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
from launch.substitutions import (
    AndSubstitution,
    Command,
    IfElseSubstitution,
    LaunchConfiguration,
    NotSubstitution,
    PathJoinSubstitution,
    TextSubstitution,
)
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
             "aisle_first", "pose_relay", "nav_lean", "plan_keep_timed",
             "rpp_center", "keepout_escape", "tray_filter")
# pode_fsm.launch.py에 넘기는 인자
FSM_ARGS = ("namespace", "use_sim_time", "heartbeat_timeout_s", "through_controller_id",
            "horizon_cap_mps", "battery_topic", "battery_type", "loc_trust")
FIXED = {"use_sim_time": "false", "use_composition": "true",
         "through_controller_id": "FollowPathThrough"}
FOLLOW_WALL = "FollowWall"  # 청소 로봇의 다섯째 controller(pode_follow_wall)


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
    # 자세 중계를 켜면 FSM도 /tf · odom 대신 그것을 받는다. 아래 스위치는 선언하지 않은 launch에서는 끔
    relay = context.launch_configurations.get("pose_relay", "false")
    given["pose_relay_topic"] = "pose_relay" if relay.strip().lower() == "true" else ""
    for name in ("lean_timers", "plan_fail_retry", "hold_last_pose", "early_yield", "vision_link",
                 "estop_required", "amcl_refresh", "fsm_watch"):
        given[name] = context.launch_configurations.get(name, "false")
    given["fsm_hang_dir"] = context.launch_configurations.get("fsm_hang_dir", "")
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


def _restarting(event, context) -> bool:
    """교착 감시(fsm_watch)가 다시 띄우려고 끈 pode_fsm인지."""
    if context.launch_configurations.get("fsm_watch", "false").strip().lower() != "true":
        return False
    from pode_fsm.hang import beat_file_of, killed_by_watch  # 켰을 때만 읽는다
    return killed_by_watch(beat_file_of(context.launch_configurations["namespace"]),
                           event.pid, event.returncode)


def down_with_any(imu) -> RegisterEventHandler:
    """imu 말고 하나라도 끝나면 모두 내린다. 감시가 다시 띄우는 pode_fsm과 감시 자신은 뺀다."""
    def on_exit(event, context):
        if event.process_name.startswith("pode_fsm_watch"):
            return [LogInfo(msg="real_pode: the hang watch ended, driving goes on without it")]
        if _restarting(event, context):
            return [LogInfo(msg="real_pode: pode_fsm is being restarted by the hang watch")]
        return [LogInfo(msg="real_pode: a process ended, shutting everything down"),
                Shutdown(reason="a process of the robot launch ended")]
    return RegisterEventHandler(OnProcessExit(target_action=lambda action: action is not imu,
                                              on_exit=on_exit))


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
    battery = Node(package="pinky_bringup", executable="battery_publisher")
    # EKF를 켜면 바퀴는 다른 이름 범위에서 띄운다(_ekf)
    return [rsp, lidar, *_wheels(NotSubstitution(LaunchConfiguration("ekf"))), battery]


def _wheels(on):
    """on일 때 뜨는 제조사 bringup(바퀴)."""
    def bringup(**kwargs):
        text = TextSubstitution
        return Node(
            package="pinky_bringup", executable="bringup",
            parameters=[PathJoinSubstitution([FindPackageShare("pinky_bringup"), "config",
                                              "pinky_params.yaml"]),
                        {"wheel_radius": text(text="0.027")},
                        {"wheel_separation": text(text="0.0961")}], **kwargs)

    # bringup의 관절 이름은 URDF와 달라, robot_state_publisher가 받으면 빈 tf를 낸다.
    # 끄면 아무도 안 듣는 이름으로 돌린다
    joint_states = LaunchConfiguration("bringup_joint_states")
    return [bringup(condition=IfCondition(AndSubstitution(on, joint_states))),
            bringup(condition=IfCondition(AndSubstitution(on, NotSubstitution(joint_states))),
                    remappings=[("joint_states", "joint_states_unused")])]


def _ekf(ns):
    """바퀴 odom · TF를 odom_wheel · tf_wheel로 비키고, 바퀴 + 자이로 EKF가 odom과 odom → base_footprint를 낸다."""
    return [
        GroupAction([PushRosNamespace(ns), SetRemap("/tf", "tf_wheel"),
                     SetRemap("odom", "odom_wheel"), *_wheels(TextSubstitution(text="true"))]),
        GroupAction([
            PushRosNamespace(ns),
            Node(package="pinky_imu_bno055", executable="main_node", name="pinky_imu_bno055",
                 output="screen", sigterm_timeout="1", sigkill_timeout="1"),
            Node(package="pode_gyro_fix", executable="gyro_fix", output="screen"),
            Node(package="robot_localization", executable="ekf_node", name="ekf_filter_node",
                 output="screen", parameters=[str(HERE / "ekf.yaml")],
                 remappings=[("/tf", "tf"), ("/tf_static", "tf_static"),
                             ("odometry/filtered", "odom")])])]


def generate_launch_description():
    arg = LaunchConfiguration
    ns = arg("namespace")
    nav = Path(get_package_share_directory("pode_nav_config"))
    bringup = Path(get_package_share_directory("pinky_bringup"))
    nav2_given = {name: FIXED.get(name) or arg(name) for name in NAV2_ARGS}
    # 녹화만 하는 IMU 노드: 이것이 끝나도 주행 묶음은 내리지 않는다
    imu = Node(package="pinky_imu_bno055", executable="main_node", name="pinky_imu_bno055",
               namespace=ns, output="screen", condition=IfCondition(arg("imu_rec")),
               sigterm_timeout="1", sigkill_timeout="1")  # launch가 스스로 내릴 때. stop.sh 쪽은 stop.sh가 본다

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
        DeclareLaunchArgument("plan_keep_timed", default_value="false",
                              description="true면 길 유지 노드의 시간 조건을 켠다(기본 꺼짐,"
                                          " start.sh의 KEEP_TIMED=1)"),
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
        DeclareLaunchArgument("aisle_first", default_value="false",
                              description="true면 통로 먼저: 전역 costmap 장애물 층을 끈 채"
                                          " 통로로 가 보고, 5 s 동안 0.05 m 못 가면 켜서"
                                          " 돌아간다(pode_aisle_first가 깔려 있어야)"),
        DeclareLaunchArgument("rpp_center", default_value="false",
                              description="true면 고정 경로 RPP가 좁은 통로에서 라이다로 잰 양쪽"
                                          " 벽 가운데로 달린다(pode_rpp_center가 깔려 있어야)"),
        DeclareLaunchArgument("keepout_escape", default_value="false",
                              description="true면 keepout 안에 선 로봇이 빠져나올 길을 Nav2가 만든다"),
        DeclareLaunchArgument("pose_relay", default_value="false",
                              description="true면 C++ 자세 중계(pode_pose_relay)를 띄우고 pode_fsm ·"
                                          " aisle_first가 /tf · odom 대신 그것을 듣는다"),
        DeclareLaunchArgument("nav_lean", default_value="false",
                              description="true면 Nav2 bond 토픽을 manager마다 나누고 노드 박동을"
                                          " 0.5 s로(끊김 판단 4.0 s는 그대로)"),
        DeclareLaunchArgument("lean_timers", default_value="false",
                              description="true면 pode_fsm의 제어 · 상태 · 마커를 타이머 하나로"),
        DeclareLaunchArgument("plan_fail_retry", default_value="false",
                              description="true면 pode_fsm이 Nav2가 길을 못 만들 때 물러나거나"
                                          " 기다렸다 다시 짠다(최대 3번)"),
        DeclareLaunchArgument("early_yield", default_value="false",
                              description="true면 pode_fsm이 다른 로봇이 앞길 가까이에서 다가올 때"
                                          " 낮은 쪽이 닿기 전에 선다(청소 로봇은 늘 낮음)"),
        DeclareLaunchArgument("hold_last_pose", default_value="false",
                              description="true면 pode_fsm이 자세가 낡았을 때 빈 자세 대신 마지막"
                                          " 자세를 그때 시각으로 보낸다"),
        DeclareLaunchArgument("vision_link", default_value="false",
                              description="true면 pode_fsm이 팀 검출(vision/detections)을 받아 길 위"
                                          " 사람 앞에서 기다린다"),
        DeclareLaunchArgument("amcl_refresh", default_value="false",
                              description="true면 pode_fsm이 서 있는 동안 AMCL에 움직임 없는"
                                          " 갱신을 2 s마다 부른다(선 로봇의 낡은 위치 오차를 줄인다)"),
        DeclareLaunchArgument("fsm_watch", default_value="false",
                              description="true면 pode_fsm 교착 감시를 같이 띄운다(멈추면 스레드 위치를"
                                          " 남기고 pode_fsm만 다시 띄운다)"),
        DeclareLaunchArgument("fsm_hang_dir", default_value="",
                              description="fsm_watch일 때 스레드 위치를 남길 폴더. 비면 ~/.ros/fsm_hang"),
        DeclareLaunchArgument("watchdog_cpp", default_value="false",
                              description="true면 cmd_vel 감시를 C++ 판(pode_cmd_watchdog)으로"),
        DeclareLaunchArgument("imu_rec", default_value="false",
                              description="true면 IMU 노드(pinky_imu_bno055)를 띄워 imu_raw를 낸다."
                                          " bag 녹화용이고 아무 노드도 쓰지 않는다"),
        DeclareLaunchArgument("ekf", default_value="false",
                              description="true면 바퀴 odom + 자이로 EKF가 odom과"
                                          " odom → base_footprint를 낸다(바퀴 것은 odom_wheel ·"
                                          " tf_wheel로 비킨다. joint_state_publisher:=false가 아니면"
                                          " 켜지지 않는다)"),
        DeclareLaunchArgument("tray_filter", default_value="true",
                              description="true(기본)면 두 costmap이 트레이 기둥을 지운 스캔을"
                                          " 읽는다(pode_tray_filter)"),
        DeclareLaunchArgument("scan_deskew", default_value="false",
                              description="true면 라이다를 scan_raw로 비키고, 도는 동안 번진 스캔을"
                                          " 바퀴 TF로 펴서 scan으로 낸다(pode_scan_deskew)"),
        DeclareLaunchArgument("estop_required", default_value="false",
                              description="true면 비상정지(/safety/estop)를 따른다. estop 노드가"
                                          " active=false를 내기 전까지 움직이지 않는다"),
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
            SetRemap("scan", "scan_raw", condition=IfCondition(arg("scan_deskew"))),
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
        # ---- 바퀴 + 자이로 EKF(기본 끔) ----
        GroupAction(_ekf(ns), condition=IfCondition(AndSubstitution(
            arg("ekf"), NotSubstitution(arg("joint_state_publisher"))))),
        # ---- 스캔 번짐 펴기(기본 끔) ----
        Node(package="pode_scan_deskew", executable="scan_deskew", name="scan_deskew",
             namespace=ns, output="screen", condition=IfCondition(arg("scan_deskew")),
             remappings=[("tf", IfElseSubstitution(arg("ekf"), "tf_wheel", "tf"))]),
        # ---- cmd_vel 감시 ----
        ExecuteProcess(cmd=["python3", str(HERE / "cmd_watchdog.py"), ["/", ns, "/cmd_vel"]],
                       name="cmd_watchdog", output="screen",
                       condition=UnlessCondition(arg("watchdog_cpp"))),
        Node(package="pode_cmd_watchdog", executable="cmd_watchdog", output="screen",
             arguments=[["/", ns, "/cmd_vel"]], condition=IfCondition(arg("watchdog_cpp"))),
        # ---- Nav2 + AMCL ----
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(nav / "launch" / "nav2.launch.py")),
            launch_arguments=nav2_given.items()),
        LogInfo(msg="real_pode: MPPI measure on, Nav2 goals use FollowPathMPPI (L1 + TimingShim)",
                condition=IfCondition(arg("mppi_timed"))),
        # ---- pode_fsm ----
        OpaqueFunction(function=_fsm),
        # ---- IMU(녹화만) ----
        imu,
        # ---- 하나라도 끝나면 모두 내린다(IMU 노드만 뺀다) ----
        down_with_any(imu),
    ])
