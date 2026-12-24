# ---- Nav2 노드들을 띄우는 launch 파일 ----
import sys
import tempfile
from pathlib import Path

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    ExecuteProcess,
    GroupAction,
    IncludeLaunchDescription,
    OpaqueFunction,
    TimerAction,
)
from launch.conditions import IfCondition, UnlessCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitution import Substitution
from launch.substitutions import (
    AndSubstitution,
    IfElseSubstitution,
    LaunchConfiguration,
    NotEqualsSubstitution,
    OrSubstitution,
    PythonExpression,
)
from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
from launch_ros.actions import ComposableNodeContainer, Node, PushRosNamespace, SetParameter
from launch_ros.descriptions import ComposableNode, ParameterFile, ParameterValue
from launch_ros.substitutions import FindPackageShare
from nav2_common.launch import ReplaceString, RewrittenYaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pode_nav_params import (  # noqa: E402
    MPPI,
    merge,
    tree_with_goal_controller,
    with_aisle_first,
    with_avoidance,
    with_follow_wall,
    with_mppi_timed,
    with_peers,
    with_rpp_center,
)
from start_order import StartAfterServer  # noqa: E402

# ---- 경로와 노드 그룹 상수 ----
SHARE = Path(get_package_share_directory("pode_nav_config"))
LOCALIZATION = ["map_server", "map_server_fine", "amcl"]
NAVIGATION = ["controller_server", "planner_server", "behavior_server", "bt_navigator"]
KEEPOUT = ["keepout_mask_server", "costmap_filter_info_server"]
TF_REMAPS = [("/tf", "tf"), ("/tf_static", "tf_static")]
# bond는 manager와 노드가 서로 살아 있는지 보는 신호다. 모두가 토픽 하나를 같이 들어 배달 수가
# (노드 + manager)의 제곱으로 는다. nav_lean은 manager마다 토픽을 나누고 노드 박동만 늘린다.
# 끊김 판단(bond_timeout, Nav2 기본 4.0 s)은 그대로다
BOND_TOPICS = {"bond_localization": LOCALIZATION, "bond_navigation": NAVIGATION,
               "bond_keepout": KEEPOUT}
BOND_PERIOD_S = 0.5  # Nav2 기본은 0.1
AVOIDANCE_PACKAGE = "pode_avoidance"
AVOIDANCE_PARAMS = Path("params") / "avoidance.yaml"
AVOIDANCE_LAUNCH = "/launch/avoidance.launch.py"
BT_DEFAULT = SHARE / "bt" / "navigate_to_pose_w_replanning_and_recovery_goal.xml"
BT_KEEP = SHARE / "bt" / "navigate_to_pose_w_replanning_and_recovery_goal_keep.xml"
FOLLOW_WALL_PARAMS = Path("params") / "cleaner_follow_wall.yaml"  # pode_follow_wall 안


# ---- 파라미터 읽기와 launch 치환 클래스 ----
def _read(path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


class Flag(Substitution):
    def __init__(self, name, value):
        super().__init__()
        self._name = name
        self._value = normalize_to_list_of_substitutions(value)

    def perform(self, context) -> str:
        text = perform_substitutions(context, self._value).strip().lower()
        if text not in ("true", "false"):
            raise ValueError(f"{self._name} must be true or false, got {text!r}")
        return text


class BtXml(Substitution):
    """bt_xml이 비면 plan_keep에 따라 기본 트리나 길 유지 트리, 주면 그 파일.
    mppi_timed면 그 트리의 사본에서 Nav2 goal의 기본 controller만 FollowPathMPPI로 바꾼다.
    goal_controller를 주면 같은 방법으로 그 controller로 바꾼다(mppi_timed와 함께는 멈춘다)."""

    def __init__(self, given, keep, mppi, goal):
        super().__init__()
        self._given = normalize_to_list_of_substitutions(given)
        self._keep = keep
        self._mppi = mppi
        self._goal = normalize_to_list_of_substitutions(goal)

    def perform(self, context) -> str:
        given = perform_substitutions(context, self._given).strip()
        tree = given or str(BT_KEEP if self._keep.perform(context) == "true" else BT_DEFAULT)
        controller = MPPI if self._mppi.perform(context) == "true" else None
        goal = perform_substitutions(context, self._goal).strip()
        if goal:
            if controller:
                raise ValueError("goal_controller cannot be given with mppi_timed:=true"
                                 " (one test controller at a time)")
            controller = goal
        if controller is None:
            return tree
        text = tree_with_goal_controller(Path(tree).read_text(encoding="utf-8"), controller)
        prefix = "nav2_tree_mppi_" if controller == MPPI else "nav2_tree_goal_"
        with tempfile.NamedTemporaryFile("w", suffix=".xml", prefix=prefix,
                                         delete=False, encoding="utf-8") as out:
            out.write(text)
        return out.name


class AvoidanceFile(Substitution):
    def __init__(self, given, package):
        super().__init__()
        self._given = normalize_to_list_of_substitutions(given)
        self._package = normalize_to_list_of_substitutions(package)

    def perform(self, context) -> str:
        given = perform_substitutions(context, self._given).strip()
        if given:
            return given
        package = perform_substitutions(context, self._package).strip()
        return str(Path(get_package_share_directory(package)) / AVOIDANCE_PARAMS)


class WithOverlays(Substitution):
    def __init__(self, source, avoidance, mask, vision, strips, peers, follow_wall, mppi, goal,
                 aisle_first, center, escape, tray):
        super().__init__()
        self._goal = normalize_to_list_of_substitutions(goal)
        self._source = normalize_to_list_of_substitutions(source)
        self._avoidance = normalize_to_list_of_substitutions(avoidance)
        self._mask = normalize_to_list_of_substitutions(mask)
        self._vision = normalize_to_list_of_substitutions(vision)
        self._strips = normalize_to_list_of_substitutions(strips)
        self._peers = normalize_to_list_of_substitutions(peers)
        self._follow_wall = normalize_to_list_of_substitutions(follow_wall)
        self._mppi = normalize_to_list_of_substitutions(mppi)
        self._aisle_first = normalize_to_list_of_substitutions(aisle_first)
        self._center = normalize_to_list_of_substitutions(center)
        self._escape = normalize_to_list_of_substitutions(escape)
        self._tray = normalize_to_list_of_substitutions(tray)

    def perform(self, context) -> str:
        data = _read(perform_substitutions(context, self._source))
        avoidance = _read(perform_substitutions(context, self._avoidance))
        vision = perform_substitutions(context, self._vision).lower() == "true"
        with_avoidance(data, avoidance, vision)
        escape = perform_substitutions(context, self._escape) == "true"
        if perform_substitutions(context, self._mask):
            merge(data, _read(SHARE / "params" / "keepout.yaml"))
            if escape:
                costmap = data["global_costmap"]["global_costmap"]["ros__parameters"]
                costmap["keepout_filter"]["override_lethal_cost"] = True
        # 띠 거르개도 켜면 그 출력(scan_filtered)을 읽도록 먼저 덧붙인다
        if perform_substitutions(context, self._tray) == "true":
            merge(data, _read(SHARE / "params" / "tray_filter.yaml"))
        if perform_substitutions(context, self._strips).strip():
            merge(data, _read(SHARE / "params" / "scan_filter.yaml"))
        if perform_substitutions(context, self._peers) == "true":
            with_peers(data, avoidance)
        if perform_substitutions(context, self._follow_wall) == "true":
            share = Path(get_package_share_directory("pode_follow_wall"))
            with_follow_wall(data, _read(share / FOLLOW_WALL_PARAMS))
        if perform_substitutions(context, self._mppi) == "true":
            with_mppi_timed(data)
        if perform_substitutions(context, self._aisle_first) == "true":
            with_aisle_first(data)
        if perform_substitutions(context, self._center) == "true":
            with_rpp_center(data)
        # goal_controller는 이 params의 controller 목록에 있어야 한다(없으면 첫 goal에서야 실패한다)
        goal = perform_substitutions(context, self._goal).strip()
        plugins = data["controller_server"]["ros__parameters"]["controller_plugins"]
        if goal and goal not in plugins:
            raise ValueError(f"goal_controller {goal} is not in controller_plugins {plugins}"
                             " (make_params.py --nav-ctl adds the demo blocks)")
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", prefix="nav2_overlay_",
                                         delete=False, encoding="utf-8") as out:
            yaml.safe_dump(data, out, sort_keys=False, allow_unicode=True)
        return out.name


# ---- launch 인자와 노드 구성을 만드는 함수 ----
def generate_launch_description():
    arg = LaunchConfiguration
    namespace = arg("namespace")
    keepout = IfCondition(NotEqualsSubstitution(arg("keepout_mask"), ""))
    filtered = IfCondition(NotEqualsSubstitution(arg("narrow_strips"), ""))
    peers_on = Flag("peer_obstacles", arg("peer_obstacles"))
    wall_on = Flag("follow_wall", arg("follow_wall"))
    mppi_on = Flag("mppi_timed", arg("mppi_timed"))
    aisle_on = Flag("aisle_first", arg("aisle_first"))
    center_on = Flag("rpp_center", arg("rpp_center"))
    escape_on = Flag("keepout_escape", arg("keepout_escape"))
    relay_on = Flag("pose_relay", arg("pose_relay"))
    tray_on = Flag("tray_filter", arg("tray_filter"))
    lean_on = Flag("nav_lean", arg("nav_lean"))
    stand_in = Flag("vision_stand_in", arg("vision_stand_in"))
    vision = OrSubstitution(Flag("vision_obstacles", arg("vision_obstacles")), stand_in)
    avoidance_file = AvoidanceFile(arg("avoidance_params_file"), arg("avoidance_package"))
    params = ParameterFile(RewrittenYaml(
        source_file=ReplaceString(source_file=WithOverlays(arg("params_file"), avoidance_file,
                                                           arg("keepout_mask"), vision,
                                                           arg("narrow_strips"), peers_on,
                                                           wall_on, mppi_on,
                                                           arg("goal_controller"), aisle_on,
                                                           center_on, escape_on, tray_on),
                                  replacements={"<robot_namespace>": ("/", namespace)}),
        root_key=namespace, param_rewrites={}, convert_types=True), allow_substs=True)
    log = ["--ros-args", "--log-level", arg("log_level")]
    keep = Flag("plan_keep", arg("plan_keep"))
    keep_node = AndSubstitution(keep, Flag("plan_keep_node", arg("plan_keep_node")))
    keep_params = [{"timed": ParameterValue(Flag("plan_keep_timed", arg("plan_keep_timed")),
                                            value_type=bool)}]

    # ---- 라이프사이클 매니저 파라미터와 초기 위치 ----
    def manager_params(nodes, autostart=None):
        return {"autostart": ParameterValue(autostart or arg("autostart"), value_type=bool),
                "node_names": nodes}

    # ---- 켜는 순서: 행동 트리가 쓰는 compute_path_keep 서버가 보인 뒤에 주행 쪽을 켠다 ----
    # bt_navigator가 트리를 읽을 때 서버가 없으면 "Error loading XML"로 bringup이 멈춘다(G12).
    # 그래서 주행 쪽 manager는 autostart 없이 띄우고 StartAfterServer(start_order.py)가
    # 서버를 본 뒤 켠다.
    # bt_after_plan_keep:=false면 예전 순서(manager autostart, 기다리지 않음)
    autostart_on = PythonExpression(["'", arg("autostart"), "'.lower() in ('true', '1')"])
    gate_on = AndSubstitution(AndSubstitution(autostart_on, keep),
                              Flag("bt_after_plan_keep", arg("bt_after_plan_keep")))
    # ---- 시험용: 주행 쪽만 늦게 켜기(위치는 먼저 뜬다) ----
    delay = arg("navigation_delay_s")
    nav_autostart = PythonExpression([autostart_on, " and float('", delay, "') <= 0 and '",
                                      gate_on, "' != 'true'"])

    def absolute(context, name):
        ns = perform_substitutions(context, [namespace]).strip("/")
        return "/" + "/".join(p for p in (ns, name) if p)

    def late_navigation(context):
        # 지연과 이름은 읽을 때 숫자·글자로 고정한다(include 인자는 밖으로 새어 다음 로봇 값이 된다)
        seconds = float(perform_substitutions(context, [delay]))
        if gate_on.perform(context) == "true":  # 서버를 기다린 뒤 켠다. 지연도 거기서 지킨다
            return [StartAfterServer(server=absolute(context, "compute_path_keep"),
                                     manager=absolute(context, "lifecycle_manager_navigation"),
                                     delay_s=max(0.0, seconds),
                                     name=absolute(context, "start_after_plan_keep")
                                     .lstrip("/").replace("/", "."))]
        if seconds <= 0:
            return []
        service = absolute(context, "lifecycle_manager_navigation/manage_nodes")
        return [TimerAction(period=seconds, actions=[ExecuteProcess(output="screen", cmd=[
            "ros2", "service", "call", service,
            "nav2_msgs/srv/ManageLifecycleNodes", "{command: 0}"])])]

    initial_pose = {
        "set_initial_pose": True,
        "initial_pose.x": ParameterValue(arg("initial_x"), value_type=float),
        "initial_pose.y": ParameterValue(arg("initial_y"), value_type=float),
        "initial_pose.yaw": ParameterValue(arg("initial_yaw"), value_type=float),
    }
    # ---- Nav2·keepout 노드와 라이프사이클 매니저 목록 ----
    nav_nodes = [
        ("nav2_map_server", "map_server", "nav2_map_server::MapServer", "map_server",
         [{"yaml_filename": arg("map")}], None),
        ("nav2_map_server", "map_server", "nav2_map_server::MapServer", "map_server_fine",
         [{"yaml_filename": arg("map_fine")}], None),
        ("nav2_amcl", "amcl", "nav2_amcl::AmclNode", "amcl", [initial_pose], None),
        ("nav2_controller", "controller_server", "nav2_controller::ControllerServer",
         "controller_server", [], None),
        ("nav2_planner", "planner_server", "nav2_planner::PlannerServer", "planner_server", [],
         None),
        ("nav2_behaviors", "behavior_server", "behavior_server::BehaviorServer",
         "behavior_server", [], None),
        ("nav2_bt_navigator", "bt_navigator", "nav2_bt_navigator::BtNavigator", "bt_navigator",
         [{"default_nav_to_pose_bt_xml": BtXml(arg("bt_xml"), keep, mppi_on,
                                                     arg("goal_controller"))}], None),
    ]
    keepout_nodes = [
        ("nav2_map_server", "map_server", "nav2_map_server::MapServer", "keepout_mask_server",
         [{"yaml_filename": arg("keepout_mask")}], keepout),
        ("nav2_map_server", "costmap_filter_info_server",
         "nav2_map_server::CostmapFilterInfoServer", "costmap_filter_info_server", [], keepout),
    ]
    managers = [("lifecycle_manager_localization", LOCALIZATION, None, None),
                ("lifecycle_manager_navigation", NAVIGATION, None, nav_autostart)]
    keepout_manager = [("lifecycle_manager_keepout", KEEPOUT, keepout, None)]

    # ---- 노드를 프로세스·컴포넌트로 만드는 헬퍼. lean이면 bond 설정을 더한다 ----
    def bond_remap(names, lean):
        return [("bond", t) for t, group in BOND_TOPICS.items() if lean and names[0] in group]

    def bond_params(lean):
        return [{"bond_heartbeat_period": BOND_PERIOD_S}] if lean else []

    def processes(nodes, lean):
        return [Node(package=package, executable=executable, name=name, output="screen",
                     parameters=[params, *extra, *bond_params(lean)], arguments=log,
                     remappings=TF_REMAPS + bond_remap([name], lean), condition=cond)
                for package, executable, _, name, extra, cond in nodes]

    def manager_processes(entries, lean):
        return [Node(package="nav2_lifecycle_manager", executable="lifecycle_manager",
                     name=name, output="screen", arguments=log,
                     remappings=bond_remap(nodes, lean),
                     parameters=[manager_params(nodes, auto)], condition=cond)
                for name, nodes, cond, auto in entries]

    def components(nodes, lean):
        return [ComposableNode(package=package, plugin=plugin, name=name,
                               parameters=[params, *extra, *bond_params(lean)],
                               remappings=TF_REMAPS + bond_remap([name], lean), condition=cond)
                for package, _, plugin, name, extra, cond in nodes]

    def manager_components(entries, lean):
        return [ComposableNode(package="nav2_lifecycle_manager",
                               plugin="nav2_lifecycle_manager::LifecycleManager", name=name,
                               remappings=bond_remap(nodes, lean),
                               parameters=[manager_params(nodes, auto)], condition=cond)
                for name, nodes, cond, auto in entries]

    # ---- 자세 중계(pode_pose_relay): 수명 주기 노드가 아니라 manager 목록에 넣지 않는다 ----
    relay_process = Node(
        package="pode_pose_relay", executable="pose_relay", name="pose_relay", output="screen",
        arguments=log, remappings=TF_REMAPS, condition=IfCondition(relay_on))
    relay_component = ComposableNode(
        package="pode_pose_relay", plugin="pode_pose_relay::PoseRelayNode", name="pose_relay",
        remappings=TF_REMAPS, condition=IfCondition(relay_on))

    # ---- 트레이 기둥 지우기(pode_tray_filter): costmap이 읽을 scan_no_tray를 낸다 ----
    tray_process = Node(
        package="pode_tray_filter", executable="tray_filter", name="tray_filter", output="screen",
        arguments=log, remappings=TF_REMAPS, condition=IfCondition(tray_on))
    tray_component = ComposableNode(
        package="pode_tray_filter", plugin="pode_tray_filter::TrayFilterNode", name="tray_filter",
        remappings=TF_REMAPS, condition=IfCondition(tray_on))

    # ---- 컴포넌트 컨테이너와 보조 노드 ----
    def container(context):
        lean = lean_on.perform(context) == "true"
        return [ComposableNodeContainer(
            name="nav2_container", namespace="", package="rclcpp_components",
            executable="component_container_isolated", output="screen", arguments=log,
            parameters=[params], remappings=TF_REMAPS,
            composable_node_descriptions=(components(nav_nodes, lean)
                                          + manager_components(managers, lean)
                                          + components(keepout_nodes, lean)
                                          + manager_components(keepout_manager, lean)
                                          + [relay_component, tray_component]))]

    def separate(context):
        lean = lean_on.perform(context) == "true"
        return [*processes(nav_nodes, lean), *manager_processes(managers, lean),
                *processes(keepout_nodes, lean), *manager_processes(keepout_manager, lean),
                relay_process, tray_process]

    scan_filter = Node(
        package="pode_scan_filter", executable="scan_filter", name="scan_filter",
        output="screen", arguments=log, condition=filtered,
        remappings=[*TF_REMAPS, ("scan", IfElseSubstitution(tray_on, "scan_no_tray", "scan"))],
        parameters=[{"wall_band_m": ParameterValue(arg("wall_band_m"), value_type=float),
                     "strips": ParameterValue(arg("narrow_strips"), value_type=str)}])
    keep_delay = arg("plan_keep_delay_s")
    plan_keep = Node(
        package="pode_plan_keep", executable="plan_keep", name="plan_keep", output="screen",
        arguments=log, respawn=True, parameters=keep_params,
        condition=IfCondition(AndSubstitution(
            keep_node, PythonExpression(["float('", keep_delay, "') <= 0"]))))

    def late_plan_keep(context):
        # 시험용(경합 재현): 길 유지 노드를 이만큼 늦게 띄운다. 값은 읽을 때 고정한다
        seconds = float(perform_substitutions(context, [keep_delay]))
        if seconds <= 0 or keep_node.perform(context) != "true":
            return []
        ns, sim, level = (perform_substitutions(context, [a]) for a in
                          (namespace, arg("use_sim_time"), arg("log_level")))
        return [TimerAction(period=seconds, actions=[GroupAction([
            PushRosNamespace(ns), SetParameter("use_sim_time", sim),
            Node(package="pode_plan_keep", executable="plan_keep", name="plan_keep",
                 output="screen", arguments=["--ros-args", "--log-level", level],
                 respawn=True, parameters=keep_params)])])]
    # 모드가 바뀔 때만 INFO 한 줄을 남기므로 log_level을 넘기지 않는다(벤치마크가 그 줄을 찾는다)
    aisle_first = Node(
        package="pode_aisle_first", executable="aisle_first", name="aisle_first",
        output="screen", remappings=TF_REMAPS, condition=IfCondition(aisle_on),
        parameters=[{"pose_relay_topic": ParameterValue(PythonExpression(
            ["'pose_relay_slow' if '", relay_on, "' == 'true' else ''"]), value_type=str)}])
    avoidance = IncludeLaunchDescription(
        PythonLaunchDescriptionSource([FindPackageShare(arg("avoidance_package")),
                                       AVOIDANCE_LAUNCH]),
        launch_arguments={
            "namespace": namespace, "use_sim_time": arg("use_sim_time"),
            "log_level": arg("log_level"), "peer_obstacles": peers_on,
            "peer_node": Flag("peer_node", arg("peer_node")), "peer_robots": arg("peer_robots"),
            "vision_obstacles": vision, "vision_stand_in": stand_in,
        }.items())
    use_composition = arg("use_composition")
    # ---- LaunchDescription 반환 ----
    return LaunchDescription([
        DeclareLaunchArgument("namespace", default_value="pode1"),
        DeclareLaunchArgument("use_sim_time", default_value="false"),
        DeclareLaunchArgument("map", description="costmap 지도 yaml(v7 기본 arena_v7_a1, 1 cm)"),
        DeclareLaunchArgument("map_fine", default_value=arg("map"),
                              description="AMCL 지도 yaml(R15. 시뮬 arena_v7_fine 1 cm,"
                                          " 실물도 arena_v7_fine). 없으면 map"),
        DeclareLaunchArgument("params_file",
                              default_value=str(SHARE / "params" / "nav2_params.yaml"),
                              description="주행 담당의 Nav2 설정"),
        DeclareLaunchArgument("avoidance_package", default_value=AVOIDANCE_PACKAGE,
                              description="회피 패키지. 그 share의 params/avoidance.yaml을 읽고"
                                          " launch/avoidance.launch.py를 로봇 namespace 안에서"
                                          " 띄운다. 회피 담당의 패키지로 바꿀 수 있다"),
        DeclareLaunchArgument("avoidance_params_file", default_value="",
                              description="회피 담당의 설정(FollowPathGoal 값, 비전 관측원 값,"
                                          " peer 층). 비면 avoidance_package의 것."
                                          " 주행 담당의 키가 들어 있으면 뜨지 않는다"),
        DeclareLaunchArgument("bt_xml", default_value="",
                              description="navigate_to_pose 행동 트리 파일. 비면 plan_keep에 따라"
                                          " bt/의 기본 트리나 길 유지 트리(_keep)"),
        DeclareLaunchArgument("keepout_mask", default_value="",
                              description="급행·도크 구역 keepout 마스크 yaml(map_server 형식)."
                                          " 비면 keepout 필터와 그 서버를 띄우지 않는다"),
        DeclareLaunchArgument("keepout_escape", default_value="false",
                              description="true면 로봇이 keepout 안에 있는 동안만 그 칸들을 막힘이"
                                          " 아닌 가장 비싼 칸으로 낮춰 빠져나올 길을 만들게 한다"
                                          "(KeepoutFilter override_lethal_cost). false면 지금과 같다"),
        DeclareLaunchArgument("vision_obstacles", default_value="false",
                              description="true면 두 costmap의 장애물 층에"
                                          " /<로봇>/vision_obstacles(PointCloud2)를 더한다"),
        DeclareLaunchArgument("vision_stand_in", default_value="false",
                              description="true면(시뮬레이션 전용, 임시) 회피 패키지가 비전 대역"
                                          " 노드를 띄우고 vision_obstacles도 켠다"),
        DeclareLaunchArgument("narrow_strips", default_value="",
                              description="좁은 띠 사각형 \"x0,y0,x1,y1; ...\"(map 좌표)."
                                          " 주면 스캔 거르개를 띄우고"
                                          " costmap이 거른 스캔을 읽는다"),
        DeclareLaunchArgument("wall_band_m", default_value="0.05",
                              description="스캔 거르개: 벽·진열대에서 이만큼 안의 점을 지운다"),
        DeclareLaunchArgument("peer_obstacles", default_value="false",
                              description="true면(임시, 주행 시험용) 다른 로봇의 몸을 두 costmap에"
                                          " 찍는 peer 층(회피 파일의 peer_layer)을 넣고, 회피"
                                          " 패키지가 그 노드를 띄운다"),
        DeclareLaunchArgument("follow_wall", default_value="false",
                              description="true면(청소 로봇) controller_server에 다섯째 controller"
                                          " FollowWall(pode_follow_wall)을 더한다. 품은 RPP의"
                                          " 속도와 충돌 검사는 FollowPath 값을 쓴다"),
        DeclareLaunchArgument("mppi_timed", default_value="false",
                              description="true면(실물 MPPI 측정) FollowPathMPPI를 L1 값과"
                                          " TimingShim(pode_timing_shim)으로 더하고, Nav2 goal의"
                                          " 기본 controller를 FollowPathMPPI로 바꾼 트리 사본을"
                                          " 쓴다. nav2_mppi_controller와 pode_timing_shim이"
                                          " 깔려 있어야"),
        DeclareLaunchArgument("goal_controller", default_value="",
                              description="비면 트리 그대로(Nav2 goal은 FollowPathGoal). 주면"
                                          " Nav2 goal의 기본 controller를 그것으로 바꾼 트리 사본을"
                                          " 쓴다. params의 controller_plugins에 있어야 하고"
                                          " mppi_timed와 함께는 멈춘다(시연 묶음 12-14)"),
        DeclareLaunchArgument("aisle_first", default_value="false",
                              description="true면 통로 먼저: 전역 costmap 장애물 층을 끈 채"
                                          " 시작하고, 주행 중 5 s 동안 0.05 m 못 가면"
                                          " aisle_first 노드(pode_aisle_first)가 층을 켜서"
                                          " 돌아가게 한다. false면 지금과 같다"),
        DeclareLaunchArgument("rpp_center", default_value="false",
                              description="true면 고정 경로 RPP(FollowPath · FollowPathThrough)가"
                                          " 좁은 통로에서 라이다로 잰 양쪽 벽 가운데로 달린다"
                                          "(pode_rpp_center). false면 지금과 같다"),
        DeclareLaunchArgument("pose_relay", default_value="false",
                              description="true면 자세 중계 노드(pode_pose_relay)를 띄우고"
                                          " aisle_first가 /tf 대신 pose_relay_slow를 듣는다."
                                          " false면 지금과 같다"),
        DeclareLaunchArgument("tray_filter", default_value="false",
                              description="true면 라이다에 찍힌 트레이 기둥을 지운 스캔"
                                          "(pode_tray_filter의 scan_no_tray)을 두 costmap이"
                                          " 읽는다. false면 costmap이 원래 scan을 읽는다"),
        DeclareLaunchArgument("nav_lean", default_value="false",
                              description="true면 bond 토픽을 lifecycle manager마다 나누고 노드"
                                          " 박동을 0.5 s로 늘린다(CPU 줄이기. 끊김 판단 4.0 s는"
                                          " 그대로). false면 Nav2 기본"),
        DeclareLaunchArgument("peer_node", default_value="true",
                              description="false면 peer 층만 넣고 그 노드는"
                                          " 띄우지 않는다(다른 프로세스가 토픽을 낸다)"),
        DeclareLaunchArgument("peer_robots", default_value="",
                              description="peer_obstacles:=true일 때 로봇 이름들"
                                          "(pode1,pode2,pode3). 나를 뺀 로봇의 몸을 찍는다"),
        DeclareLaunchArgument("plan_keep", default_value="true",
                              description="true(기본)면 Nav2 goal을 다시 계획할 때"
                                          " 길이가 비슷한 다른 길로 바꾸지 않고 지금 길을 지킨다:"
                                          " 행동 트리가 길 유지 노드(pode_plan_keep)를 거쳐"
                                          " 계획한다. false면 기본 트리로 계획한다"),
        DeclareLaunchArgument("plan_keep_node", default_value="true",
                              description="plan_keep:=true일 때 false면 길 유지 노드를 띄우지"
                                          " 않는다(다른 프로세스가 compute_path_keep을 낸다)"),
        DeclareLaunchArgument("bt_after_plan_keep", default_value="true",
                              description="plan_keep:=true일 때 true(기본)면 controller·planner·"
                                          "behavior·bt_navigator를 compute_path_keep 서버가 보인"
                                          " 뒤에 켠다(bt_navigator가 트리를 읽다 실패하지 않게)."
                                          " false면 예전 순서(기다리지 않고 바로 켬)"),
        DeclareLaunchArgument("plan_keep_timed", default_value="false",
                              description="plan_keep:=true일 때 true면 길 유지 노드에 시간 조건"
                                          "(막힘 hold_s · 되돌아감 return_s · 막힌 자리 memory_s)을"
                                          " 켠다. false(기본)면 지금 규칙 그대로"),
        DeclareLaunchArgument("plan_keep_delay_s", default_value="0",
                              description="시험용(켜는 순서 경합 재현): 0보다 크면 길 유지 노드를"
                                          " 이만큼(초) 늦게 띄운다"),
        DeclareLaunchArgument("initial_x", default_value="0.0"),
        DeclareLaunchArgument("initial_y", default_value="0.0"),
        DeclareLaunchArgument("initial_yaw", default_value="0.0"),
        DeclareLaunchArgument("autostart", default_value="true"),
        DeclareLaunchArgument("navigation_delay_s", default_value="0",
                              description="시험용: 0보다 크면 controller·planner·behavior·"
                                          "bt_navigator를 이만큼(초) 늦게 켠다. 위치는 먼저 뜬다"),
        DeclareLaunchArgument("log_level", default_value="info"),
        DeclareLaunchArgument("use_composition", default_value="false",
                              description="true면 노드들을 컨테이너 한 프로세스로 띄운다"),
        GroupAction([
            PushRosNamespace(namespace),
            SetParameter("use_sim_time", arg("use_sim_time")),
            OpaqueFunction(function=separate),
        ], condition=UnlessCondition(use_composition)),
        GroupAction([
            PushRosNamespace(namespace),
            SetParameter("use_sim_time", arg("use_sim_time")),
            OpaqueFunction(function=container),
        ], condition=IfCondition(use_composition)),
        GroupAction([
            PushRosNamespace(namespace),
            SetParameter("use_sim_time", arg("use_sim_time")),
            scan_filter,
            plan_keep,
            aisle_first,
            avoidance,
        ]),
        OpaqueFunction(function=late_navigation),
        OpaqueFunction(function=late_plan_keep),
    ])
