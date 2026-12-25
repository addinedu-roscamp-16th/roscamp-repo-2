"""nav2.launch.py가 use_composition에 따라 노드 아홉을 프로세스 아홉 또는 컨테이너 하나로 띄우는지 본다.

프로세스는 띄우지 않고 launch의 조건과 namespace 범위로 액션을 훑는다. ROS 2(launch_ros)와 설치된 pode_nav_config가 필요하다."""
import importlib.util
from pathlib import Path

import pytest
import yaml

launch = pytest.importorskip("launch")
launch_ros = pytest.importorskip("launch_ros")
from launch_ros.actions import ComposableNodeContainer, Node  # noqa: E402
from launch_ros.actions.load_composable_nodes import get_composable_node_load_request  # noqa: E402
from rclpy.parameter import parameter_value_to_python  # noqa: E402

PKG = Path(__file__).resolve().parents[1]
NAMES = ["map_server", "map_server_fine", "amcl", "controller_server", "planner_server",
         "behavior_server", "bt_navigator", "lifecycle_manager_localization",
         "lifecycle_manager_navigation"]
PLUGINS = {
    "map_server": "nav2_map_server::MapServer",
    "map_server_fine": "nav2_map_server::MapServer",
    "amcl": "nav2_amcl::AmclNode",
    "controller_server": "nav2_controller::ControllerServer",
    "planner_server": "nav2_planner::PlannerServer",
    "behavior_server": "behavior_server::BehaviorServer",
    "bt_navigator": "nav2_bt_navigator::BtNavigator",
    "lifecycle_manager_localization": "nav2_lifecycle_manager::LifecycleManager",
    "lifecycle_manager_navigation": "nav2_lifecycle_manager::LifecycleManager",
}


def _launch_description():
    spec = importlib.util.spec_from_file_location("nav2_launch", PKG / "launch" / "nav2.launch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.generate_launch_description()


def _walk(entities, context, found):
    """조건을 따지며 액션을 방문한다. Node는 실행하지 않고 그때의 context로 펼친다."""
    for entity in entities:
        condition = getattr(entity, "condition", None)
        if condition is not None and not condition.evaluate(context):
            continue
        if isinstance(entity, launch.actions.TimerAction) or (
                type(entity).__name__ == "StartAfterServer"):
            # 타이머와 켜는 순서 action은 실행하지 않고 그대로 모은다
            found.append((entity, []))
            continue
        if isinstance(entity, Node):
            entity._perform_substitutions(context)
            requests = []
            if isinstance(entity, ComposableNodeContainer):
                descriptions = entity._ComposableNodeContainer__composable_node_descriptions
                requests = [get_composable_node_load_request(d, context) for d in descriptions
                            if d.condition() is None or d.condition().evaluate(context)]
            found.append((entity, requests))
            continue
        _walk(entity.visit(context) or [], context, found)


def _expand(use_composition, use_sim_time="true", keepout_mask=None, vision_obstacles=None,
            avoidance=None, narrow_strips=None, peer_obstacles=None, peer_robots=None,
            peer_node=None, plan_keep="false", **more):
    # 길 유지는 기본 켬이지만, 그것을 보는 시험 말고는 끈 채로 센다(None이면 launch 기본값)
    context = launch.LaunchContext()
    context.launch_configurations.update({
        "use_composition": use_composition, "use_sim_time": use_sim_time,
        "map": "/maps/coarse.yaml", "map_fine": "/maps/fine.yaml",
        "initial_x": "0.35", "initial_y": "1.55", "initial_yaw": "1.5708",
    })
    if keepout_mask is not None:
        context.launch_configurations["keepout_mask"] = keepout_mask
    if vision_obstacles is not None:
        context.launch_configurations["vision_obstacles"] = vision_obstacles
    if avoidance is not None:
        context.launch_configurations["avoidance_params_file"] = avoidance
    if narrow_strips is not None:
        context.launch_configurations["narrow_strips"] = narrow_strips
    if peer_obstacles is not None:
        context.launch_configurations["peer_obstacles"] = peer_obstacles
    if peer_robots is not None:
        context.launch_configurations["peer_robots"] = peer_robots
    if peer_node is not None:
        context.launch_configurations["peer_node"] = peer_node
    if plan_keep is not None:
        context.launch_configurations["plan_keep"] = plan_keep
    context.launch_configurations.update(more)
    found = []
    _walk(_launch_description().entities, context, found)
    return context, found


def _params(request):
    return {p.name: parameter_value_to_python(p.value) for p in request.parameters}


def test_without_composition_nine_nodes_run_as_today():
    _, found = _expand("false")
    nodes = [node for node, _ in found]
    assert not any(isinstance(n, ComposableNodeContainer) for n in nodes)
    assert [n.node_name for n in nodes] == [f"/pode1/{name}" for name in NAMES]
    executables = [n.node_executable for n in nodes]
    assert executables == ["map_server", "map_server", "amcl", "controller_server",
                           "planner_server", "behavior_server", "bt_navigator",
                           "lifecycle_manager", "lifecycle_manager"]
    for node in nodes[:7]:
        assert node.expanded_remapping_rules == [("/tf", "tf"), ("/tf_static", "tf_static")]


def test_with_composition_one_container_loads_the_nine_nodes():
    _, found = _expand("true")
    assert len(found) == 1
    container, requests = found[0]
    assert isinstance(container, ComposableNodeContainer)
    assert container.node_package == "rclcpp_components"
    assert container.node_executable == "component_container_isolated"
    assert container.node_name == "/pode1/nav2_container"
    assert [r.node_name for r in requests] == NAMES
    assert {r.node_name: r.plugin_name for r in requests} == PLUGINS
    for request in requests:
        assert request.node_namespace == "/pode1"
        assert _params(request)["use_sim_time"] is True
    for request in requests[:7]:  # lifecycle manager는 프로세스로 띄울 때처럼 TF를 쓰지 않는다
        assert list(request.remap_rules) == ["/tf:=tf", "/tf_static:=tf_static"]
    # 컨테이너 안에서 만드는 하위 노드(costmap)를 위해 컨테이너 프로세스에도 같은 remap을 준다
    assert container.expanded_remapping_rules == [("/tf", "tf"), ("/tf_static", "tf_static")]


def test_composed_nodes_get_the_same_parameters_as_the_processes():
    _, [(_, requests)] = _expand("true")
    params = {r.node_name: _params(r) for r in requests}
    # 파라미터 파일의 namespace 뿌리 키(pode1:)가 노드마다 맞아 들어가야 한다
    assert params["controller_server"]["controller_plugins"] == [
        "FollowPath", "FollowPathThrough", "FollowPathReverse", "FollowPathGoal"]
    assert params["amcl"]["map_topic"] == "map_fine"
    assert params["map_server"]["yaml_filename"] == "/maps/coarse.yaml"
    assert params["map_server_fine"]["yaml_filename"] == "/maps/fine.yaml"
    assert params["amcl"]["set_initial_pose"] is True
    assert (params["amcl"]["initial_pose.x"], params["amcl"]["initial_pose.y"],
            params["amcl"]["initial_pose.yaw"]) == (0.35, 1.55, 1.5708)
    assert params["bt_navigator"]["default_nav_to_pose_bt_xml"].endswith(
        "navigate_to_pose_w_replanning_and_recovery_goal.xml")
    loc, nav = params["lifecycle_manager_localization"], params["lifecycle_manager_navigation"]
    assert loc["node_names"] == ["map_server", "map_server_fine", "amcl"]
    assert nav["node_names"] == ["controller_server", "planner_server", "behavior_server",
                                 "bt_navigator"]
    assert loc["autostart"] is True and nav["autostart"] is True


def _timers(found):
    return [e for e, _ in found if isinstance(e, launch.actions.TimerAction)]


def _seconds(context, timer):
    # TimerAction이 기다릴 때 계산하는 그대로
    from launch.utilities import type_utils
    return type_utils.perform_typed_substitution(context, timer.period, float)


@pytest.mark.parametrize("delay", [None, "0", "0.0"])
def test_navigation_comes_up_with_localization_by_default(delay):
    more = {} if delay is None else {"navigation_delay_s": delay}
    _, found = _expand("true", **more)
    assert not _timers(found)
    params = {r.node_name: _params(r) for r in found[0][1]}
    assert params["lifecycle_manager_navigation"]["autostart"] is True


@pytest.mark.parametrize("autostart", ["true", "True", "1"])
def test_navigation_autostart_takes_every_true_spelling(autostart):
    _, found = _expand("true", autostart=autostart)
    params = {r.node_name: _params(r) for r in found[0][1]}
    assert params["lifecycle_manager_navigation"]["autostart"] is True


def test_the_delay_is_fixed_when_the_robot_s_launch_is_read():
    """include로 넘긴 인자는 밖으로 새어 나가 다음 로봇의 값으로 바뀐다. 타이머는 제 값을 지킨다."""
    context, found = _expand("true", navigation_delay_s="40")
    [timer] = _timers(found)
    context.launch_configurations["navigation_delay_s"] = "0.0"
    context.launch_configurations["namespace"] = "pode3"
    assert _seconds(context, timer) == 40.0
    [call] = timer.actions
    name = launch.utilities.perform_substitutions(context, call.cmd[3])
    assert name == "/pode1/lifecycle_manager_navigation/manage_nodes"


def test_the_late_startup_call_has_a_valid_name_without_a_namespace():
    context, found = _expand("false", namespace="", navigation_delay_s="5")
    [timer] = _timers(found)
    [call] = timer.actions
    name = launch.utilities.perform_substitutions(context, call.cmd[3])
    assert name == "/lifecycle_manager_navigation/manage_nodes"


@pytest.mark.parametrize("composition", ["false", "true"])
def test_a_navigation_delay_brings_up_only_the_driving_side_later(composition):
    """시험용: 위치(AMCL)는 먼저 뜨고 controller·planner·bt_navigator만 늦게 켠다."""
    context, found = _expand(composition, navigation_delay_s="40")
    if composition == "true":
        params = {r.node_name: _params(r) for r in found[0][1]}
        loc, nav = params["lifecycle_manager_localization"], params["lifecycle_manager_navigation"]
    else:
        import yaml

        def given(name):
            # launch_ros가 쓴 파라미터 파일(node_names가 tuple이라 safe_load로는 못 읽는다)
            [node] = [n for n, _ in found if isinstance(n, Node) and n.node_name == name]
            [path] = [p for p, is_file in node._Node__expanded_parameter_arguments if is_file]
            [body] = yaml.unsafe_load(Path(path).read_text(encoding="utf-8")).values()
            return body["ros__parameters"]
        loc = given("/pode1/lifecycle_manager_localization")
        nav = given("/pode1/lifecycle_manager_navigation")
    assert loc["autostart"] is True and nav["autostart"] is False
    [timer] = _timers(found)
    assert _seconds(context, timer) == 40.0
    [call] = timer.actions
    cmd = [launch.utilities.perform_substitutions(context, part) for part in call.cmd]
    assert cmd[:3] == ["ros2", "service", "call"]
    assert cmd[3] == "/pode1/lifecycle_manager_navigation/manage_nodes"
    assert cmd[4] == "nav2_msgs/srv/ManageLifecycleNodes" and "command: 0" in cmd[5]


def test_composed_use_sim_time_follows_the_argument():
    _, [(_, requests)] = _expand("true", use_sim_time="false")
    assert all(_params(r)["use_sim_time"] is False for r in requests)


# ---- keepout(급행 레인과 도크 구역을 Nav2 goal 경로에서 닫음) -----------------------

KEEPOUT_NAMES = ["keepout_mask_server", "costmap_filter_info_server",
                 "lifecycle_manager_keepout"]
MASK = "/maps/keepout_mask.yaml"


def _param_files(node):
    """프로세스가 받는 파라미터 파일(launch_ros는 dict도 파일로 쓴다)."""
    import yaml
    out = {}
    for path, is_file in node._Node__expanded_parameter_arguments:
        if is_file:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
            for key, value in data.items():
                out.setdefault(key, {}).update(value) if isinstance(value, dict) else None
    return out


def _global_costmap(node):
    return _param_files(node)["pode1"]["global_costmap"]["global_costmap"]["ros__parameters"]


@pytest.mark.parametrize("mask", [None, ""])
def test_without_a_keepout_mask_nothing_changes(mask):
    _, found = _expand("false", keepout_mask=mask)
    nodes = [node for node, _ in found]
    assert [n.node_name for n in nodes] == [f"/pode1/{name}" for name in NAMES]
    planner = nodes[NAMES.index("planner_server")]
    assert "filters" not in _global_costmap(planner)


def test_a_keepout_mask_adds_the_filter_to_the_global_costmap_and_starts_its_servers():
    _, found = _expand("false", keepout_mask=MASK)
    nodes = {n.node_name.rsplit("/", 1)[1]: n for n, _ in found}
    assert list(nodes) == NAMES + KEEPOUT_NAMES
    glob = _global_costmap(nodes["planner_server"])
    assert glob["filters"] == ["keepout_filter"]
    assert glob["keepout_filter"]["filter_info_topic"] == "/pode1/costmap_filter_info"
    assert glob["plugins"] == ["static_layer", "obstacle_layer", "inflation_layer"]
    local = _param_files(nodes["controller_server"])["pode1"]["local_costmap"]
    assert "filters" not in local["local_costmap"]["ros__parameters"], "FollowPath unaffected"
    info = _param_files(nodes["costmap_filter_info_server"])["pode1"][
        "costmap_filter_info_server"]["ros__parameters"]
    assert info["mask_topic"] == "/pode1/keepout_filter_mask"
    assert nodes["costmap_filter_info_server"].node_executable == "costmap_filter_info_server"
    assert nodes["keepout_mask_server"].node_executable == "map_server"
    assert nodes["keepout_mask_server"].expanded_remapping_rules == [
        ("/tf", "tf"), ("/tf_static", "tf_static")]


def test_the_keepout_servers_are_brought_up_by_their_own_lifecycle_manager():
    _, [(_, requests)] = _expand("true", keepout_mask=MASK)
    params = {r.node_name: _params(r) for r in requests}
    assert [r.node_name for r in requests] == NAMES + KEEPOUT_NAMES
    assert params["lifecycle_manager_keepout"]["node_names"] == [
        "keepout_mask_server", "costmap_filter_info_server"]
    assert params["lifecycle_manager_keepout"]["autostart"] is True
    assert params["keepout_mask_server"]["yaml_filename"] == MASK
    assert params["keepout_mask_server"]["topic_name"] == "keepout_filter_mask"
    plugins = {r.node_name: r.plugin_name for r in requests}
    assert plugins["costmap_filter_info_server"] == "nav2_map_server::CostmapFilterInfoServer"
    assert plugins["keepout_mask_server"] == "nav2_map_server::MapServer"


def test_the_composed_container_carries_the_keepout_filter_for_the_costmap_sub_node():
    _, [(container, _)] = _expand("true", keepout_mask=MASK)
    assert _global_costmap(container)["filters"] == ["keepout_filter"]
    _, [(container, _)] = _expand("true")
    assert "filters" not in _global_costmap(container)


# ---- vision 장애물(회피 담당의 점구름 자리) -----------------------------------------

def _obstacle_layers(found):
    nodes = [node for node, _ in found]
    layers = {}
    for name, which in (("controller_server", "local"), ("planner_server", "global")):
        costmap = _param_files(nodes[NAMES.index(name)])["pode1"][f"{which}_costmap"]
        layers[which] = costmap[f"{which}_costmap"]["ros__parameters"]["obstacle_layer"]
    return layers


@pytest.mark.parametrize("value", [None, "false"])
def test_without_vision_obstacles_the_costmaps_read_only_the_scan(value):
    _, found = _expand("false", vision_obstacles=value)
    for layer in _obstacle_layers(found).values():
        assert layer["observation_sources"] == "scan" and "vision" not in layer


def test_vision_obstacles_adds_the_point_cloud_to_both_costmaps():
    _, found = _expand("false", vision_obstacles="true")
    for layer in _obstacle_layers(found).values():
        assert layer["observation_sources"] == "scan vision"
        assert layer["vision"]["topic"] == "/pode1/vision_obstacles"
        assert layer["vision"]["data_type"] == "PointCloud2"
        assert layer["vision"]["expected_update_rate"] == 0.0, "a silent topic stops nothing"
        assert layer["scan"]["topic"] == "/pode1/scan", "the scan stays as it was"


def test_vision_obstacles_and_keepout_work_together():
    _, found = _expand("false", keepout_mask=MASK, vision_obstacles="true")
    planner = [node for node, _ in found][NAMES.index("planner_server")]
    glob = _global_costmap(planner)
    assert glob["filters"] == ["keepout_filter"]
    assert glob["obstacle_layer"]["observation_sources"] == "scan vision"


# ---- 설정의 주인 ---------------------------------------------------------------------

def _avoidance_file() -> dict:
    import yaml
    path = PKG.parent / "pode_avoidance" / "params" / "avoidance.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_the_goal_controller_comes_from_the_avoidance_file():
    _, found = _expand("false")
    controller = [node for node, _ in found][NAMES.index("controller_server")]
    server = _param_files(controller)["pode1"]["controller_server"]["ros__parameters"]
    theirs = _avoidance_file()["follow_path_goal"]
    assert server["FollowPathGoal"]["plugin"] == theirs["plugin"]
    assert server["FollowPathGoal"]["desired_linear_vel"] == theirs["desired_linear_vel"]
    assert server["FollowPath"]["plugin"], "the user's controllers are there as before"


def test_an_avoidance_file_with_a_user_owned_key_stops_the_launch(tmp_path):
    import yaml
    bad = tmp_path / "avoidance.yaml"
    bad.write_text(yaml.safe_dump({**_avoidance_file(), "local_costmap": {"width": 9}}),
                   encoding="utf-8")
    with pytest.raises(ValueError, match="local_costmap"):
        _expand("false", avoidance=str(bad))


# ---- 스캔 거르개 ---------------------------------------------------------------------

STRIPS = "0.0,0.79,0.30,0.99; 0.30,0.79,0.50,0.99"


@pytest.mark.parametrize("strips", [None, ""])
def test_without_narrow_strips_the_costmaps_read_the_raw_scan_and_no_filter_runs(strips):
    _, found = _expand("false", narrow_strips=strips)
    assert [n.node_name for n, _ in found] == [f"/pode1/{name}" for name in NAMES]
    for layer in _obstacle_layers(found).values():
        assert layer["scan"]["topic"] == "/pode1/scan"


@pytest.mark.parametrize("composition", ["false", "true"])
def test_narrow_strips_start_the_filter_and_only_the_costmaps_read_its_scan(composition):
    _, found = _expand(composition, narrow_strips=STRIPS)
    nodes = [n for n, _ in found]
    [scan_filter] = [n for n in nodes if n.node_name == "/pode1/scan_filter"]
    assert scan_filter.node_package == "pode_scan_filter"
    assert scan_filter.node_executable == "scan_filter"
    assert scan_filter.expanded_remapping_rules == [
        ("/tf", "tf"), ("/tf_static", "tf_static"), ("scan", "scan")]
    given = "".join(Path(path).read_text(encoding="utf-8")
                    for path, is_file in scan_filter._Node__expanded_parameter_arguments if is_file)
    assert "wall_band_m: 0.05" in given and STRIPS in given
    if composition == "false":
        layers = _obstacle_layers(found)
        for layer in layers.values():
            assert layer["scan"]["topic"] == "/pode1/scan_filtered"
        amcl = _param_files(nodes[NAMES.index("amcl")])["pode1"]["amcl"]["ros__parameters"]
        assert amcl["scan_topic"] == "scan", "AMCL keeps the raw scan"
    else:
        container = nodes[0]
        costmap = _param_files(container)["pode1"]["local_costmap"]["local_costmap"]
        assert costmap["ros__parameters"]["obstacle_layer"]["scan"]["topic"] == (
            "/pode1/scan_filtered")


# ---- 다른 로봇의 몸을 costmap에(peer 층, 임시: 주행 시험용) ----------------------------------

def _costmaps(found):
    nodes = [node for node, _ in found]
    out = {}
    for name, which in (("controller_server", "local"), ("planner_server", "global")):
        costmap = _param_files(nodes[NAMES.index(name)])["pode1"][f"{which}_costmap"]
        out[which] = costmap[f"{which}_costmap"]["ros__parameters"]
    return out


@pytest.mark.parametrize("value", [None, "false"])
def test_without_peer_obstacles_nothing_changes(value):
    _, found = _expand("false", peer_obstacles=value)
    assert [n.node_name for n, _ in found] == [f"/pode1/{name}" for name in NAMES]
    for costmap in _costmaps(found).values():
        assert "peer_layer" not in costmap["plugins"] and "peer_layer" not in costmap


def test_peer_obstacles_adds_the_layer_to_both_costmaps_and_starts_the_node():
    _, found = _expand("false", peer_obstacles="true", peer_robots="pode1,pode2,pode3")
    nodes = [n for n, _ in found]
    [peer] = [n for n in nodes if n.node_name == "/pode1/peer_obstacles"]
    assert peer.node_package == "pode_peer_obstacles"
    assert peer.node_executable == "peer_obstacles"
    given = "".join(Path(path).read_text(encoding="utf-8")
                    for path, is_file in peer._Node__expanded_parameter_arguments if is_file)
    assert "robot_id: pode1" in given and "pode1,pode2,pode3" in given
    for costmap in _costmaps(found).values():
        at = costmap["plugins"].index("peer_layer")
        assert costmap["plugins"][at + 1] == "inflation_layer"
        assert costmap["peer_layer"]["peers"]["topic"] == "/pode1/peer_obstacles"
        assert costmap["peer_layer"]["sweep"]["topic"] == "/pode1/peer_sweep"
        assert costmap["obstacle_layer"]["observation_sources"] == "scan"


def test_the_lane_of_a_standing_robot_is_a_source_of_the_global_costmap_only():
    """선 로봇에서 늘인 띠는 계획만 본다: local costmap에 넣으면 운반 로봇이 그 앞에서 선다."""
    _, found = _expand("false", peer_obstacles="true", peer_robots="pode1,pode2,pode3")
    costmaps = _costmaps(found)
    assert costmaps["local"]["peer_layer"]["observation_sources"] == "peers sweep"
    assert "lane" not in costmaps["local"]["peer_layer"]
    avoidance = yaml.safe_load((PKG.parent / "pode_avoidance" / "params" / "avoidance.yaml")
                               .read_text(encoding="utf-8"))
    if "lane" not in avoidance["peer_layer"]:  # 띠 관측원은 회피 담당 파일에 있을 때만 쓴다
        assert costmaps["global"]["peer_layer"]["observation_sources"] == "peers sweep"
        return
    assert costmaps["global"]["peer_layer"]["observation_sources"] == "peers sweep lane"
    lane = costmaps["global"]["peer_layer"]["lane"]
    assert lane["topic"] == "/pode1/peer_lane" and lane["marking"] and not lane["clearing"]


def test_the_composed_container_carries_the_peer_layer_for_the_costmap_sub_nodes():
    _, found = _expand("true", peer_obstacles="true", peer_robots="pode1,pode2")
    container = found[0][0]
    for which in ("local", "global"):
        costmap = _param_files(container)["pode1"][f"{which}_costmap"][f"{which}_costmap"]
        assert "peer_layer" in costmap["ros__parameters"]["plugins"]
    assert [n.node_name for n, _ in found][1:] == ["/pode1/peer_obstacles"]


def test_peer_obstacles_works_with_keepout_and_the_scan_filter():
    _, found = _expand("false", keepout_mask=MASK, narrow_strips=STRIPS, peer_obstacles="true",
                       peer_robots="pode1,pode2")
    costmaps = _costmaps(found)
    assert costmaps["global"]["filters"] == ["keepout_filter"]
    assert costmaps["global"]["plugins"] == ["static_layer", "obstacle_layer", "peer_layer",
                                             "inflation_layer"]
    assert costmaps["local"]["obstacle_layer"]["scan"]["topic"] == "/pode1/scan_filtered"
    names = [n.node_name for n, _ in found]
    assert "/pode1/scan_filter" in names and "/pode1/peer_obstacles" in names


def test_peer_obstacles_without_the_robot_list_stops_the_launch():
    with pytest.raises(ValueError, match="peer_robots"):
        _expand("false", peer_obstacles="true")


def test_the_layer_alone_can_be_asked_for_when_another_process_sends_the_bodies():
    _, found = _expand("false", peer_obstacles="true", peer_node="false")
    assert [n.node_name for n, _ in found] == [f"/pode1/{name}" for name in NAMES]
    for costmap in _costmaps(found).values():
        assert "peer_layer" in costmap["plugins"]


def test_peer_node_alone_starts_nothing():
    _, found = _expand("false", peer_node="true", peer_robots="pode1,pode2")
    assert [n.node_name for n, _ in found] == [f"/pode1/{name}" for name in NAMES]


@pytest.mark.parametrize("name", ["peer_obstacles", "peer_node"])
@pytest.mark.parametrize("value", ["1", "yes", "ture", ""])
def test_a_peer_switch_that_is_not_true_or_false_stops_the_launch(name, value):
    """층을 넣는 쪽과 노드를 띄우는 쪽이 같은 글자를 다르게 읽으면 하나만 켜진다: 둘 다 멈춘다."""
    given = {"peer_obstacles": "true", "peer_node": "true", "peer_robots": "pode1,pode2"}
    given[name] = value
    # 조건 안에서 읽힌 스위치는 launch가 SubstitutionFailure로 싸서 낸다
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match=f"{name} must be true or false"):
        _expand("false", **given)


def test_the_peer_switches_take_capital_letters():
    _, found = _expand("false", peer_obstacles="True", peer_node="TRUE",
                       peer_robots="pode1,pode2")
    assert "/pode1/peer_obstacles" in [n.node_name for n, _ in found]
    for costmap in _costmaps(found).values():
        assert "peer_layer" in costmap["plugins"]


# ---- 회피 패키지 바꾸기(avoidance_package) ------------------------------------------------------

AVOIDANCE_ARGS = ["namespace", "use_sim_time", "log_level", "peer_obstacles", "peer_node",
                  "peer_robots", "vision_obstacles", "vision_stand_in"]
# 회피 담당의 패키지 흉내: 인자를 모두 기본값 없이 받는다(nav2.launch.py가 다 넘겨야 뜬다)
TEAM_LAUNCH = """
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

NAMES = {names!r}


def generate_launch_description():
    return LaunchDescription([
        *(DeclareLaunchArgument(name) for name in NAMES),
        Node(package="team_avoidance", executable="team_vision", name="team_vision",
             parameters=[{{name: LaunchConfiguration(name) for name in NAMES}}]),
    ])
"""
TEAM_GOAL = {"plugin": "nav2_mppi_controller::MPPIController", "vx_max": 0.12}


def _team_package(tmp_path, monkeypatch, peer_layer=None):
    import os

    import yaml
    prefix = tmp_path / "team_prefix"
    share = prefix / "share" / "team_avoidance"
    (share / "params").mkdir(parents=True)
    (share / "launch").mkdir()
    index = prefix / "share" / "ament_index" / "resource_index" / "packages"
    index.mkdir(parents=True)
    (index / "team_avoidance").write_text("", encoding="utf-8")
    theirs = {"follow_path_goal": TEAM_GOAL,
              "vision_obstacles": {**_avoidance_file()["vision_obstacles"],
                                   "obstacle_max_range": 3.0}}
    if peer_layer is not None:
        theirs["peer_layer"] = peer_layer
    (share / "params" / "avoidance.yaml").write_text(yaml.safe_dump(theirs), encoding="utf-8")
    (share / "launch" / "avoidance.launch.py").write_text(
        TEAM_LAUNCH.format(names=AVOIDANCE_ARGS), encoding="utf-8")
    monkeypatch.setenv("AMENT_PREFIX_PATH",
                       f"{prefix}{os.pathsep}{os.environ.get('AMENT_PREFIX_PATH', '')}")


def _controller_server(found):
    controller = [node for node, _ in found][NAMES.index("controller_server")]
    return _param_files(controller)["pode1"]["controller_server"]["ros__parameters"]


def _given(node):
    """프로세스가 받는 파라미터를 이름으로 찾는다(launch_ros가 쓰는 노드 키와 상관없이)."""
    import yaml
    params = {}
    for path, is_file in node._Node__expanded_parameter_arguments:
        if is_file:
            for value in yaml.safe_load(Path(path).read_text(encoding="utf-8")).values():
                params.update(value["ros__parameters"])
    return params


def test_the_default_avoidance_package_is_the_temporary_one():
    _, found = _expand("false")
    assert _controller_server(found)["FollowPathGoal"] == _avoidance_file()["follow_path_goal"]


def test_another_avoidance_package_swaps_the_goal_controller_and_the_nodes(tmp_path, monkeypatch):
    _team_package(tmp_path, monkeypatch)
    _, found = _expand("false", avoidance_package="team_avoidance", vision_obstacles="true")
    assert _controller_server(found)["FollowPathGoal"] == TEAM_GOAL
    assert _controller_server(found)["FollowPath"]["plugin"], "the user's controllers stay"
    for layer in _obstacle_layers(found).values():
        assert layer["vision"]["obstacle_max_range"] == 3.0
    [team] = [n for n, _ in found if isinstance(n, Node) and n.node_name == "/pode1/team_vision"]
    given = _given(team)
    assert set(given) >= set(AVOIDANCE_ARGS)
    assert given["namespace"] == "pode1"
    assert given["vision_obstacles"] is True and given["peer_obstacles"] is False
    assert "/pode1/peer_obstacles" not in [n.node_name for n, _ in found]


def test_an_avoidance_params_file_still_wins_over_the_package(tmp_path, monkeypatch):
    import yaml
    _team_package(tmp_path, monkeypatch)
    mine = tmp_path / "mine.yaml"
    mine.write_text(yaml.safe_dump({"follow_path_goal": {"plugin": "mine::Goal"}}),
                    encoding="utf-8")
    _, found = _expand("false", avoidance=str(mine), avoidance_package="team_avoidance")
    assert _controller_server(found)["FollowPathGoal"] == {"plugin": "mine::Goal"}
    assert "/pode1/team_vision" in [n.node_name for n, _ in found], "nodes stay the package's"


def test_peer_obstacles_with_a_package_without_the_peer_layer_stops_the_launch(
        tmp_path, monkeypatch):
    _team_package(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="peer_layer"):
        _expand("false", avoidance_package="team_avoidance", peer_obstacles="true",
                peer_node="false")


def test_the_peer_layer_comes_from_the_chosen_package(tmp_path, monkeypatch):
    layer = {**_avoidance_file()["peer_layer"], "enabled": False}
    _team_package(tmp_path, monkeypatch, peer_layer=layer)
    _, found = _expand("false", avoidance_package="team_avoidance", peer_obstacles="true",
                       peer_robots="pode1,pode2")
    for costmap in _costmaps(found).values():
        assert costmap["peer_layer"]["enabled"] is False
    [team] = [n for n, _ in found if isinstance(n, Node) and n.node_name == "/pode1/team_vision"]
    assert _given(team)["peer_robots"] == "pode1,pode2"


def test_an_unknown_avoidance_package_stops_the_launch():
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((LookupError, SubstitutionFailure, ValueError)):
        _expand("false", avoidance_package="no_such_avoidance_package")


# ---- 임시 비전 대역(pode_avoidance, 시뮬레이션 전용) ----------------------------------------

@pytest.mark.parametrize("value", [None, "false"])
def test_without_the_vision_stand_in_nothing_changes(value):
    more = {} if value is None else {"vision_stand_in": value}
    _, found = _expand("false", **more)
    assert [n.node_name for n, _ in found] == [f"/pode1/{name}" for name in NAMES]


def test_the_vision_stand_in_starts_its_node_and_turns_the_vision_source_on():
    _, found = _expand("false", vision_stand_in="true")
    [stand_in] = [n for n, _ in found
                  if isinstance(n, Node) and n.node_name == "/pode1/vision_stand_in"]
    assert stand_in.node_package == "pode_avoidance"
    assert stand_in.node_executable == "vision_stand_in"
    for layer in _obstacle_layers(found).values():
        assert layer["observation_sources"] == "scan vision"
        assert layer["vision"]["topic"] == "/pode1/vision_obstacles"


@pytest.mark.parametrize("name", ["vision_obstacles", "vision_stand_in"])
def test_a_vision_switch_that_is_not_true_or_false_stops_the_launch(name):
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match=f"{name} must be true or false"):
        _expand("false", **{name: "ture"})


# ---- 길 유지(pode_plan_keep): 기본 켬(11-26 실물 확인 뒤) ----

def _plan_keep(found):
    [node] = [n for n, _ in found if isinstance(n, Node) and n.node_name == "/pode1/plan_keep"]
    return node


def _respawn(node, context):
    from launch.utilities.type_utils import perform_typed_substitution
    for owner in ("ExecuteLocal", "ExecuteProcess"):
        if hasattr(node, f"_{owner}__respawn"):
            value = getattr(node, f"_{owner}__respawn")
            return value if isinstance(value, bool) else perform_typed_substitution(
                context, value, bool)
    raise AssertionError("launch keeps respawn somewhere else")


def _bt_xml(found):
    navigator = [n for n, _ in found
                 if isinstance(n, Node) and n.node_name == "/pode1/bt_navigator"]
    if navigator:
        import yaml
        trees = []
        for path, is_file in navigator[0]._Node__expanded_parameter_arguments:
            if not is_file:
                continue
            for value in yaml.safe_load(Path(path).read_text(encoding="utf-8")).values():
                given = value.get("ros__parameters", {}) if isinstance(value, dict) else {}
                trees += [given["default_nav_to_pose_bt_xml"]] if (
                    "default_nav_to_pose_bt_xml" in given) else []
        [tree] = trees
        return tree
    [(_, requests)] = [(n, r) for n, r in found if r]
    [request] = [r for r in requests if r.node_name == "bt_navigator"]
    return _params(request)["default_nav_to_pose_bt_xml"]


@pytest.mark.parametrize("composition", ["false", "true"])
def test_plan_keep_false_runs_no_node_and_the_default_tree_plans(composition):
    _, found = _expand(composition, plan_keep="false")
    assert not [n for n, _ in found if isinstance(n, Node) and n.node_name == "/pode1/plan_keep"]
    assert _bt_xml(found).endswith("bt/navigate_to_pose_w_replanning_and_recovery_goal.xml")


@pytest.mark.parametrize("composition", ["false", "true"])
def test_by_default_the_plan_keep_node_runs_with_the_keep_tree(composition):
    context, found = _expand(composition, plan_keep=None)
    node = _plan_keep(found)
    assert node.node_package == "pode_plan_keep" and node.node_executable == "plan_keep"
    assert _respawn(node, context) is True
    assert _bt_xml(found).endswith("bt/navigate_to_pose_w_replanning_and_recovery_goal_keep.xml")


def _keep_params(node):
    import yaml
    given = {}
    for path, is_file in node._Node__expanded_parameter_arguments:
        if is_file:
            for value in yaml.safe_load(Path(path).read_text(encoding="utf-8")).values():
                given.update(value.get("ros__parameters", {}) if isinstance(value, dict) else {})
    return given


def test_the_plan_keep_node_runs_without_time_conditions_by_default():
    _, found = _expand("false", plan_keep="true")
    assert _keep_params(_plan_keep(found)) == {"timed": False}


def test_plan_keep_timed_true_turns_the_time_conditions_on():
    _, found = _expand("false", plan_keep="true", plan_keep_timed="true")
    assert _keep_params(_plan_keep(found)) == {"timed": True}


def test_a_late_plan_keep_node_gets_the_same_switch():
    from launch.actions import TimerAction
    context, found = _expand("false", plan_keep="true", plan_keep_delay_s="2",
                             plan_keep_timed="true")
    [timer] = [e for e, _ in found if isinstance(e, TimerAction)]
    late = []
    _walk(timer.actions, context, late)
    [node] = [n for n, _ in late if isinstance(n, Node) and n.node_name == "/pode1/plan_keep"]
    assert _keep_params(node) == {"timed": True}


def test_plan_keep_node_false_leaves_the_node_to_another_process():
    # 다른 프로세스가 낸 compute_path_keep도 행동 트리가 쓰므로 그것을 기다리는 노드는 뜬다
    _, found = _expand("false", plan_keep="true", plan_keep_node="false")
    assert [n.node_name for n, _ in found if isinstance(n, Node)] == [
        f"/pode1/{name}" for name in NAMES]
    assert _gate(found)["server"] == "/pode1/compute_path_keep"
    assert _bt_xml(found).endswith("_keep.xml")


@pytest.mark.parametrize("composition", ["false", "true"])
def test_plan_keep_true_starts_the_node_and_switches_to_the_keep_tree(composition):
    _, found = _expand(composition, plan_keep="true")
    assert _plan_keep(found).node_package == "pode_plan_keep"
    assert _bt_xml(found).endswith("bt/navigate_to_pose_w_replanning_and_recovery_goal_keep.xml")


def test_a_given_tree_wins_over_the_plan_keep_choice():
    _, found = _expand("false", bt_xml="/trees/mine.xml")
    assert _bt_xml(found) == "/trees/mine.xml"


# ---- 청소 로봇: FollowWall(follow_wall) ----
def _controllers(found):
    node = [n for n, _ in found][NAMES.index("controller_server")]
    return _param_files(node)["pode1"]["controller_server"]["ros__parameters"]


@pytest.mark.parametrize("value", [None, "false"])
def test_without_follow_wall_the_four_controllers_stay(value):
    more = {} if value is None else {"follow_wall": value}
    server = _controllers(_expand("false", **more)[1])
    assert "FollowWall" not in server["controller_plugins"] and "FollowWall" not in server


def test_follow_wall_adds_the_fifth_controller_with_followpath_s_rpp():
    server = _controllers(_expand("false", follow_wall="true")[1])
    assert server["controller_plugins"] == ["FollowPath", "FollowPathThrough",
                                            "FollowPathReverse", "FollowPathGoal", "FollowWall"]
    assert server["FollowWall"]["plugin"] == "pode_follow_wall::FollowWall"
    path = {k: v for k, v in server["FollowPath"].items() if k != "plugin"}
    assert server["FollowWall"]["rpp"] == path


def test_the_composed_controller_server_gets_follow_wall_too():
    _, [(_, requests)] = _expand("true", follow_wall="true")
    server = {r.node_name: _params(r) for r in requests}["controller_server"]
    assert server["controller_plugins"][-1] == "FollowWall"
    assert server["FollowWall.plugin"] == "pode_follow_wall::FollowWall"
    assert server["FollowWall.rpp.desired_linear_vel"] == server["FollowPath.desired_linear_vel"]


@pytest.mark.parametrize("name", ["plan_keep", "plan_keep_node", "plan_keep_timed"])
def test_a_plan_keep_switch_that_is_not_true_or_false_stops_the_launch(name):
    from launch.substitutions.substitution_failure import SubstitutionFailure
    more = {"plan_keep": "true"} if name != "plan_keep" else {}
    with pytest.raises((ValueError, SubstitutionFailure), match=f"{name} must be true or false"):
        _expand("false", **{**more, name: "ture"})


# ---- 켜는 순서(12-06 G12): bt_navigator는 compute_path_keep 서버가 보인 뒤에 켠다 ----
# 행동 트리를 읽을 때 BT 노드가 action 서버를 1초(wait_for_service_timeout) 기다리고 없으면
# "Error loading XML"로 bt_navigator activate가 실패해 lifecycle manager가 bringup을 멈춘다.
def _gate(found):
    """StartAfterServer(launch 프로세스 안에서 기다린다. 프로세스를 늘리지 않는다)의 값."""
    gates = [e for e, _ in found if type(e).__name__ == "StartAfterServer"]
    if not gates:
        return None
    [gate] = gates
    return {"server": gate.server, "manager": gate.manager, "delay_s": gate.delay_s,
            "name": gate.name}


def _nav_autostart(found, composition):
    if composition == "true":
        [(_, requests)] = [(n, r) for n, r in found if r]
        return {r.node_name: _params(r) for r in requests}[
            "lifecycle_manager_navigation"]["autostart"]
    import yaml
    [node] = [n for n, _ in found if isinstance(n, Node)
              and n.node_name == "/pode1/lifecycle_manager_navigation"]
    [path] = [p for p, is_file in node._Node__expanded_parameter_arguments if is_file]
    [body] = yaml.unsafe_load(Path(path).read_text(encoding="utf-8")).values()
    return body["ros__parameters"]["autostart"]


@pytest.mark.parametrize("composition", ["false", "true"])
def test_by_default_navigation_starts_only_after_the_plan_keep_server_is_up(composition):
    _, found = _expand(composition, plan_keep=None)
    assert _nav_autostart(found, composition) is False
    assert _gate(found) == {"server": "/pode1/compute_path_keep",
                            "manager": "/pode1/lifecycle_manager_navigation",
                            "delay_s": 0.0, "name": "pode1.start_after_plan_keep"}
    assert not _timers(found)
    # 프로세스는 늘지 않는다(Gazebo 세 대의 LOCALHOST DDS 참여자 한도)
    assert len([n for n, _ in found if isinstance(n, Node)]) == len(
        [n for n, _ in _expand(composition, plan_keep=None, bt_after_plan_keep="false")[1]
         if isinstance(n, Node)])


def test_the_gate_names_are_fixed_and_valid_without_a_namespace():
    context, found = _expand("false", plan_keep="true", namespace="")
    assert _gate(found)["server"] == "/compute_path_keep"
    assert _gate(found)["manager"] == "/lifecycle_manager_navigation"


@pytest.mark.parametrize("composition", ["false", "true"])
def test_bt_after_plan_keep_false_restores_the_old_order(composition):
    _, found = _expand(composition, plan_keep="true", bt_after_plan_keep="false")
    assert _nav_autostart(found, composition) is True
    assert _gate(found) is None


@pytest.mark.parametrize("plan_keep", ["false", "true"])
def test_nothing_waits_without_plan_keep_or_without_autostart(plan_keep):
    more = {} if plan_keep == "false" else {"autostart": "false"}
    _, found = _expand("true", plan_keep=plan_keep, **more)
    assert _gate(found) is None
    assert _nav_autostart(found, "true") is (plan_keep == "false")


def test_a_navigation_delay_is_kept_by_the_gate_instead_of_a_second_startup_call():
    """둘이 함께 STARTUP을 부르면 이미 켠 노드를 다시 configure하려다 실패한다."""
    _, found = _expand("true", plan_keep="true", navigation_delay_s="40")
    assert not _timers(found)
    assert _gate(found)["delay_s"] == 40.0
    assert _nav_autostart(found, "true") is False


def test_a_bt_after_plan_keep_switch_that_is_not_true_or_false_stops_the_launch():
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure),
                       match="bt_after_plan_keep must be true or false"):
        _expand("false", plan_keep="true", bt_after_plan_keep="ture")


# ---- 시험용: 길 유지 노드를 일부러 늦게 띄워 위 경합을 재현한다 ----
@pytest.mark.parametrize("delay", [None, "0", "0.0"])
def test_the_plan_keep_node_starts_at_once_by_default(delay):
    more = {} if delay is None else {"plan_keep_delay_s": delay}
    _, found = _expand("false", plan_keep="true", **more)
    assert _plan_keep(found).node_package == "pode_plan_keep"
    assert not _timers(found)


def test_a_plan_keep_delay_starts_the_node_later_with_its_own_namespace():
    context, found = _expand("false", plan_keep="true", plan_keep_delay_s="15",
                             log_level="debug")
    assert not [n for n, _ in found if isinstance(n, Node) and n.node_name == "/pode1/plan_keep"]
    [timer] = _timers(found)
    # include 인자는 밖으로 새어 다음 로봇 값이 된다. 타이머 안은 읽을 때 값을 지킨다
    context.launch_configurations.update({"plan_keep_delay_s": "0", "namespace": "pode3",
                                          "log_level": "info"})
    assert _seconds(context, timer) == 15.0
    later = []
    _walk(timer.actions, context, later)
    [node] = [n for n, _ in later]
    assert node.node_name == "/pode1/plan_keep"
    assert node.node_package == "pode_plan_keep"
    assert _respawn(node, context) is True
    from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
    given = [perform_substitutions(context, normalize_to_list_of_substitutions(a))
             for a in node._Node__arguments]
    assert given[-2:] == ["--log-level", "debug"]


def test_a_plan_keep_delay_starts_nothing_when_another_process_runs_the_node():
    _, found = _expand("false", plan_keep="true", plan_keep_node="false",
                       plan_keep_delay_s="15")
    assert not _timers(found)


# ---- 실물 MPPI 측정(mppi_timed): FollowPathMPPI(L1 + TimingShim)와 그것을 고르는 트리 ----
def _selector(tree_path):
    import xml.etree.ElementTree as ET
    [sel] = list(ET.parse(tree_path).getroot().iter("ControllerSelector"))
    return sel.get("default_controller")


@pytest.mark.parametrize("value", [None, "false"])
@pytest.mark.parametrize("keep", ["false", "true"])
def test_without_mppi_timed_no_mppi_and_the_tree_is_the_package_file(value, keep):
    more = {} if value is None else {"mppi_timed": value}
    _, found = _expand("false", plan_keep=keep, **more)
    server = _controllers(found)
    assert not [n for n in server["controller_plugins"] if "MPPI" in n]
    assert server["FollowPathMPPI"]["primary_controller"] == "nav2_mppi_controller::MPPIController"
    tree = _bt_xml(found)
    assert Path(tree).parent.name == "bt"  # 패키지의 트리 파일 그대로(사본이 아니다)
    assert _selector(tree) == "FollowPathGoal"


@pytest.mark.parametrize("composition", ["false", "true"])
@pytest.mark.parametrize("keep", ["false", "true"])
def test_mppi_timed_adds_the_timed_mppi_and_the_goal_tree_drives_with_it(composition, keep):
    _, found = _expand(composition, plan_keep=keep, mppi_timed="true")
    tree = _bt_xml(found)
    assert _selector(tree) == "FollowPathMPPI"
    # 고른 트리(기본 또는 길 유지)의 사본이다
    keep_server = 'server_name="compute_path_keep"' in Path(tree).read_text(encoding="utf-8")
    assert keep_server is (keep == "true")
    if composition == "false":
        server = _controllers(found)
        assert server["controller_plugins"][-1] == "FollowPathMPPI"
        assert server["FollowPathMPPI"]["primary_controller"] == "pode_timing_shim::TimingShim"
        assert server["FollowPathMPPI"]["batch_size"] == 500
    else:
        [(_, requests)] = [(n, r) for n, r in found if r]
        server = {r.node_name: _params(r) for r in requests}["controller_server"]
        assert server["controller_plugins"][-1] == "FollowPathMPPI"
        assert server["FollowPathMPPI.primary_controller"] == "pode_timing_shim::TimingShim"
        assert server["FollowPathMPPI.timed_controller"] == "nav2_mppi_controller::MPPIController"


def test_mppi_timed_rewrites_a_given_tree_too(tmp_path):
    given = tmp_path / "mine.xml"
    given.write_text((PKG / "bt" / "navigate_to_pose_w_replanning_and_recovery_goal.xml")
                     .read_text(encoding="utf-8"), encoding="utf-8")
    _, found = _expand("false", bt_xml=str(given), mppi_timed="true")
    assert _selector(_bt_xml(found)) == "FollowPathMPPI"
    assert _selector(given) == "FollowPathGoal"  # 준 파일은 그대로


def test_a_mppi_timed_switch_that_is_not_true_or_false_stops_the_launch():
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match="mppi_timed must be true or false"):
        _expand("false", mppi_timed="1")


# ---- 시연 묶음(12-14) goal_controller: Nav2 goal을 params에 있는 다른 controller로 ----
A3G = "FollowPathMPPI_G_settle_A3_e_f_g"


def _params_with(tmp_path, name):
    """패키지 nav2_params.yaml에 name 블록(FollowPath 사본)과 목록 항목을 더한 사본."""
    data = yaml.safe_load((PKG / "params" / "nav2_params.yaml").read_text(encoding="utf-8"))
    server = data["controller_server"]["ros__parameters"]
    server["controller_plugins"] = [*server["controller_plugins"], name]
    server[name] = dict(server["FollowPath"])
    path = tmp_path / "nav2_params.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("value", [None, ""])
def test_without_goal_controller_the_tree_is_the_package_file(value):
    more = {} if value is None else {"goal_controller": value}
    _, found = _expand("false", **more)
    tree = _bt_xml(found)
    assert Path(tree).parent.name == "bt"
    assert _selector(tree) == "FollowPathGoal"


@pytest.mark.parametrize("composition", ["false", "true"])
@pytest.mark.parametrize("keep", ["false", "true"])
def test_goal_controller_drives_nav2_goals_with_the_named_block(tmp_path, composition, keep):
    _, found = _expand(composition, plan_keep=keep, params_file=_params_with(tmp_path, A3G),
                       goal_controller=A3G)
    tree = _bt_xml(found)
    assert _selector(tree) == A3G
    keep_server = 'server_name="compute_path_keep"' in Path(tree).read_text(encoding="utf-8")
    assert keep_server is (keep == "true")


def test_a_goal_controller_missing_from_the_params_stops_the_launch():
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match="goal_controller"):
        _expand("false", goal_controller=A3G)


def test_goal_controller_and_mppi_timed_together_stop_the_launch(tmp_path):
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match="goal_controller"):
        _expand("false", params_file=_params_with(tmp_path, A3G), goal_controller=A3G,
                mppi_timed="true")


# ---- 통로 먼저(aisle_first): 기본 끔. 켜면 전역 장애물 층을 끄고 pode_aisle_first 노드를 띄운다 ----
def _aisle_first(found):
    return [n for n, _ in found if n.node_name == "/pode1/aisle_first"]


@pytest.mark.parametrize("value", [None, "false"])
@pytest.mark.parametrize("composition", ["false", "true"])
def test_without_aisle_first_no_node_and_the_global_obstacle_layer_stays_on(value, composition):
    more = {} if value is None else {"aisle_first": value}
    _, found = _expand(composition, **more)
    assert not _aisle_first(found)
    if composition == "false":
        planner = [n for n, _ in found][NAMES.index("planner_server")]
        assert _global_costmap(planner)["obstacle_layer"]["enabled"] is True


def test_aisle_first_turns_off_only_the_global_obstacle_layer_and_starts_the_node():
    _, plain = _expand("false")
    _, found = _expand("false", aisle_first="true")
    [node] = _aisle_first(found)
    assert node.node_package == "pode_aisle_first" and node.node_executable == "aisle_first"
    assert node.expanded_remapping_rules == [("/tf", "tf"), ("/tf_static", "tf_static")]
    planner = [n for n, _ in found][NAMES.index("planner_server")]
    aisle = _param_files(planner)["pode1"]
    before = _param_files([n for n, _ in plain][NAMES.index("planner_server")])["pode1"]
    layer = aisle["global_costmap"]["global_costmap"]["ros__parameters"]["obstacle_layer"]
    assert layer["enabled"] is False
    layer["enabled"] = True
    assert aisle == before  # 다른 값은 모두 같다(지역 costmap의 장애물 층 포함)
    assert aisle["local_costmap"]["local_costmap"]["ros__parameters"]["obstacle_layer"][
        "enabled"] is True


def test_the_composed_global_costmap_gets_aisle_first_too():
    _, found = _expand("true", aisle_first="true")
    assert len(_aisle_first(found)) == 1
    [container] = [n for n, _ in found if isinstance(n, ComposableNodeContainer)]
    assert _global_costmap(container)["obstacle_layer"]["enabled"] is False


def test_an_aisle_first_switch_that_is_not_true_or_false_stops_the_launch():
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match="aisle_first must be true or false"):
        _expand("false", aisle_first="yes")


@pytest.mark.parametrize("sim_time", ["true", "false"])
def test_the_aisle_first_node_gets_the_robot_namespace_and_use_sim_time(sim_time):
    # 노드 파라미터 파일에는 전역 파라미터가 보이지 않으므로(훑기만 하는 이 시험 방식), 노드가 놓인 무리에
    # PushROSNamespace(namespace)와 SetParameter(use_sim_time)가 노드보다 앞에 있는지 본다
    from launch.utilities import perform_substitutions
    from launch_ros.actions import PushRosNamespace, SetParameter
    context = launch.LaunchContext()
    context.launch_configurations.update({"namespace": "pode3", "use_sim_time": sim_time})

    def is_aisle(action):
        return isinstance(action, Node) and action.node_package == "pode_aisle_first"

    groups = [e.get_sub_entities() for e in _launch_description().entities
              if isinstance(e, launch.actions.GroupAction)]
    [subs] = [s for s in groups if any(is_aisle(a) for a in s)]
    before = subs[:next(i for i, a in enumerate(subs) if is_aisle(a))]
    [ns] = [a for a in before if isinstance(a, PushRosNamespace)]
    assert perform_substitutions(context, ns.namespace) == "pode3"
    params = {perform_substitutions(context, a.name): perform_substitutions(context, a.value)
              for a in before if isinstance(a, SetParameter)}
    assert params == {"use_sim_time": sim_time}


# ---- 금지 구역 탈출(keepout_escape): 기본 끔. 켜면 keepout 필터에 키 하나만 더한다 ----
def _costmap_with_escape(found):
    server = [n for n, _ in found][NAMES.index("planner_server")]
    return _param_files(server)["pode1"]["global_costmap"]["global_costmap"]["ros__parameters"]


def test_keepout_escape_adds_one_key_to_the_filter_and_is_off_by_default():
    plain = _costmap_with_escape(_expand("false", keepout_mask=MASK)[1])
    assert "override_lethal_cost" not in plain["keepout_filter"]
    assert _costmap_with_escape(_expand("false", keepout_mask=MASK, keepout_escape="false")[1]) == plain
    found = _costmap_with_escape(_expand("false", keepout_mask=MASK, keepout_escape="true")[1])
    assert found["keepout_filter"].pop("override_lethal_cost") is True
    assert found == plain


def test_keepout_escape_without_a_mask_changes_nothing():
    assert "keepout_filter" not in _costmap_with_escape(_expand("false", keepout_escape="true")[1])


@pytest.mark.parametrize("mask", [None, MASK])
def test_a_keepout_escape_switch_that_is_not_true_or_false_stops_the_launch(mask):
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match="keepout_escape must be true or false"):
        _expand("false", keepout_mask=mask, keepout_escape="yes")


# ---- 통로 가운데 맞추기(rpp_center): 기본 끔. 켜면 앞으로 가는 고정 경로 RPP 둘만 감싼다 ----
RPP = "nav2_regulated_pure_pursuit_controller::RegulatedPurePursuitController"


def _controllers(found):
    server = [n for n, _ in found][NAMES.index("controller_server")]
    return _param_files(server)["pode1"]["controller_server"]["ros__parameters"]


@pytest.mark.parametrize("value", [None, "false"])
def test_without_rpp_center_the_fixed_paths_stay_plain_rpp(value):
    _, found = _expand("false", **({} if value is None else {"rpp_center": value}))
    for name in ("FollowPath", "FollowPathThrough", "FollowPathReverse"):
        assert _controllers(found)[name]["plugin"] == RPP


def test_rpp_center_wraps_only_the_forward_fixed_path_controllers():
    _, plain = _expand("false")
    _, found = _expand("false", rpp_center="true")
    before, after = _controllers(plain), _controllers(found)
    for name in ("FollowPath", "FollowPathThrough"):
        assert after[name].pop("plugin") == "pode_rpp_center::CenterShim"
        assert after[name].pop("center_inner_controller") == RPP
        assert before[name].pop("plugin") == RPP
    assert after == before  # RPP 값과 다른 controller는 그대로


def test_an_rpp_center_switch_that_is_not_true_or_false_stops_the_launch():
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match="rpp_center must be true or false"):
        _expand("false", rpp_center="yes")


# ---- 자세 중계(pose_relay): 기본 끔. 켜면 중계 노드를 더하고 aisle_first가 그 토픽을 듣는다 ----
def _names(found):
    """띄우는 노드 이름. 컨테이너는 안의 컴포넌트 이름까지."""
    return [(n.node_name, [r.node_name for r in requests]) for n, requests in found]


def _relay_topic(found):
    [node] = _aisle_first(found)
    return _param_files(node)[node.node_name]["ros__parameters"]["pose_relay_topic"]


@pytest.mark.parametrize("value", [None, "false"])
def test_without_pose_relay_the_nodes_stay_the_same(value):
    more = {} if value is None else {"pose_relay": value}
    _, found = _expand("false", aisle_first="true", **more)
    assert _names(found) == [(f"/pode1/{n}", []) for n in NAMES + ["aisle_first"]]
    assert _relay_topic(found) == ""
    _, found = _expand("true", aisle_first="true", **more)
    assert _names(found) == [("/pode1/nav2_container", NAMES), ("/pode1/aisle_first", [])]
    assert _relay_topic(found) == ""


def test_pose_relay_adds_one_component_to_the_container():
    _, found = _expand("true", aisle_first="true", pose_relay="true")
    assert _names(found) == [("/pode1/nav2_container", NAMES + ["pose_relay"]),
                             ("/pode1/aisle_first", [])]
    requests = found[0][1]
    relay = requests[-1]
    assert (relay.package_name, relay.plugin_name) == (
        "pode_pose_relay", "pode_pose_relay::PoseRelayNode")
    assert relay.node_namespace == "/pode1"
    assert list(relay.remap_rules) == ["/tf:=tf", "/tf_static:=tf_static"]
    managed = [_params(r).get("node_names", []) for r in requests]
    assert not any("pose_relay" in names for names in managed)
    assert _relay_topic(found) == "pose_relay_slow"


def test_pose_relay_without_composition_starts_one_process():
    _, found = _expand("false", aisle_first="true", pose_relay="true")
    assert _names(found) == [(f"/pode1/{n}", []) for n in NAMES + ["pose_relay", "aisle_first"]]
    relay = found[len(NAMES)][0]
    assert (relay.node_package, relay.node_executable) == ("pode_pose_relay", "pose_relay")
    assert relay.expanded_remapping_rules == [("/tf", "tf"), ("/tf_static", "tf_static")]
    assert _relay_topic(found) == "pose_relay_slow"


@pytest.mark.parametrize("composition", ["false", "true"])
def test_a_pose_relay_switch_that_is_not_true_or_false_stops_the_launch(composition):
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match="pose_relay must be true or false"):
        _expand(composition, pose_relay="yes")


# ---- 트레이 기둥 지우기(tray_filter): 기본 끔. 켜면 두 costmap만 기둥을 지운 스캔을 읽는다 ----
def _scan_topics(found):
    data = _param_files(found[0][0])["pode1"]
    return [data[c][c]["ros__parameters"]["obstacle_layer"]["scan"]["topic"]
            for c in ("local_costmap", "global_costmap")]


@pytest.mark.parametrize("value", [None, "false"])
def test_tray_filter_off_leaves_the_nodes_and_topics_as_they_are(value):
    more = {} if value is None else {"tray_filter": value}
    _, found = _expand("true", **more)
    assert _names(found) == [("/pode1/nav2_container", NAMES)]
    assert _scan_topics(found) == ["/pode1/scan"] * 2


def test_tray_filter_adds_one_component_and_only_the_costmaps_read_its_scan():
    _, found = _expand("true", tray_filter="true")
    assert _names(found) == [("/pode1/nav2_container", NAMES + ["tray_filter"])]
    tray = found[0][1][-1]
    assert (tray.package_name, tray.plugin_name) == (
        "pode_tray_filter", "pode_tray_filter::TrayFilterNode")
    assert list(tray.remap_rules) == ["/tf:=tf", "/tf_static:=tf_static"]
    assert _scan_topics(found) == ["/pode1/scan_no_tray"] * 2
    amcl = _param_files(found[0][0])["pode1"]["amcl"]["ros__parameters"]
    assert amcl["scan_topic"] == "scan", "AMCL keeps the raw scan"


def test_a_costmap_that_reads_the_filter_goes_stale_when_its_scan_stops():
    # 0이면 필터가 안 뜨거나 멈춰도 최신 지도로 보고 계속 달린다
    for value, rate in (("true", 1.0), ("false", None)):
        data = _param_files(_expand("true", tray_filter=value)[1][0][0])["pode1"]
        for c in ("local_costmap", "global_costmap"):
            scan = data[c][c]["ros__parameters"]["obstacle_layer"]["scan"]
            assert scan.get("expected_update_rate") == rate, (value, c)


def test_tray_filter_without_composition_starts_one_process():
    _, found = _expand("false", tray_filter="true")
    assert _names(found) == [(f"/pode1/{n}", []) for n in NAMES + ["tray_filter"]]
    tray = found[len(NAMES)][0]
    assert (tray.node_package, tray.node_executable) == ("pode_tray_filter", "tray_filter")


def test_the_strip_filter_reads_the_scan_without_the_tray():
    _, found = _expand("true", tray_filter="true", narrow_strips=STRIPS)
    [strips] = [n for n, _ in found if n.node_name == "/pode1/scan_filter"]
    assert ("scan", "scan_no_tray") in strips.expanded_remapping_rules
    assert _scan_topics(found) == ["/pode1/scan_filtered"] * 2


# ---- bond 줄이기(nav_lean): 기본 끔. 켜면 manager마다 bond 토픽을 나누고 노드 박동을 늘린다 ----
BOND_GROUPS = {
    "bond_localization": ["map_server", "map_server_fine", "amcl", "lifecycle_manager_localization"],
    "bond_navigation": ["controller_server", "planner_server", "behavior_server", "bt_navigator",
                        "lifecycle_manager_navigation"],
    "bond_keepout": ["keepout_mask_server", "costmap_filter_info_server",
                     "lifecycle_manager_keepout"]}


def _bonds(found, composition):
    """노드 이름 -> (bond 토픽, 노드 박동 주기). manager의 주기는 None."""
    out = {}
    for node, requests in found:
        if composition == "true" and requests:
            for r in requests:
                rules = dict(rule.split(":=") for rule in r.remap_rules)
                out[r.node_name] = (rules.get("bond"), _params(r).get("bond_heartbeat_period"))
        elif composition == "false":
            name = node.node_name.split("/")[-1]
            # manager의 파라미터 파일은 튜플이 들어 있어 safe_load로 못 읽는다
            files = {} if "manager" in name else _param_files(node)
            own = files.get(node.node_name, {}).get("ros__parameters", {})
            out[name] = (dict(node.expanded_remapping_rules or []).get("bond"),
                         own.get("bond_heartbeat_period"))
    return out


@pytest.mark.parametrize("composition", ["false", "true"])
@pytest.mark.parametrize("value", [None, "false"])
def test_without_nav_lean_every_node_keeps_the_bond_defaults(composition, value):
    _, found = _expand(composition, keepout_mask="mask.yaml",
                       **({} if value is None else {"nav_lean": value}))
    bonds = _bonds(found, composition)
    for names in BOND_GROUPS.values():
        for name in names:
            assert bonds[name] == (None, None), name  # 아무것도 더하지 않는다


@pytest.mark.parametrize("composition", ["false", "true"])
def test_nav_lean_splits_the_bond_topic_by_manager_and_keeps_the_watch(composition):
    _, found = _expand(composition, keepout_mask="mask.yaml", nav_lean="true")
    bonds = _bonds(found, composition)
    for topic, names in BOND_GROUPS.items():
        for name in names:
            assert bonds[name] == (topic, None if "manager" in name else 0.5), name
    # 노드가 죽은 것을 알아채는 감시는 끄지 않는다(bond_timeout은 Nav2 기본 4.0 s)
    for node, requests in found:
        for r in requests:
            assert "bond_timeout" not in _params(r)


def test_a_nav_lean_switch_that_is_not_true_or_false_stops_the_launch():
    from launch.substitutions.substitution_failure import SubstitutionFailure
    with pytest.raises((ValueError, SubstitutionFailure), match="nav_lean must be true or false"):
        _expand("true", nav_lean="yes")
