"""PC에서 플릿 매니저를 띄운다. 가짜와 실물 장치를 섞어 쓸 수 있다.

모두 가짜:  ros2 launch iponic_bringup pc.launch.py use_fake:=true scenario:=shared_lane_failure
섞기:       ros2 launch iponic_bringup pc.launch.py use_fake:=true fake_robots:="pode2 pode3"
실물 팔:    ros2 launch iponic_bringup pc.launch.py use_fake:=true fake_arms:="arm_ship"
모두 실물:  ros2 launch iponic_bringup pc.launch.py use_fake:=false
실물 두 대 시험(로봇만 실물, 도킹은 PC가 받고 로봇은 DOCK_STUB=1):
            ros2 launch iponic_bringup pc.launch.py use_fake:=true use_sim_clock:=false \
                fake_robots:=none robots:="pode1 pode2" map_file:=v7 \
                scenario:=real_two_orders monitor:=false dock_wait_robots:="pode1 pode2"
세 대는 robots와 dock_wait_robots에 pode3을 더하고 scenario:=real_three_orders로 둔다.

record:=PATH는 tools/replay.py용 FMS 기록을 남긴다.
fake_arms: arm_left와 arm_right는 함께 적는다(fill_basket 서버 하나가 둘을 맡는다). arm_ship은 가짜 출고 팔이고,
none은 가짜 팔 없음(셋 모두 실물)이다.
monitor는 시뮬 전용 자세(/sim/truth)를 읽으므로 실물 시험에서는 false로 둔다.
fake_stand_box: false면 가짜 출고 팔이 stand_box · stand_state를 열지 않는다. RL 운영(실물 세우기 노드)에서 false.
dock_wait_robots: 실물 로봇의 도킹을 PC가 대신 받는다(fake_robots real_dock_wait_node).
dock_node_robots: 실물 로봇마다 PC에서 도킹 노드(pode_dock dock.launch.py robot:=podeN
params_file:=pode_dock의 config/dock.yaml)를 띄운다. 그 로봇은
DOCK_STUB=1로 띄운다(tools/real_pode/start.sh, 로봇 쪽 Dock 서버가 비켜 남). 같은 로봇을 dock_wait_robots에
같이 적거나 가짜 Pode(use_fake:=true의 fake_robots)로 띄우면 Dock 서버가 둘이 되므로 띄우지 않는다.
로봇은 robots에 있어야 한다.
cleaners: 청소 로봇 이름. 비면(기본) 모두 운반 로봇이다. 실물 운반 2 + 청소 1은 tools/real_pode/transport_cleaner.
bridge_stub: 가짜 central(use_fake:=true fake_central:=true)과 함께 브리지 대역(board_trips_stub, /system/mode TEST)을
띄운다(기본 true). 진짜 브리지를 쓰거나 대역을 따로 띄우면 false. 대역도 브리지도 없으면 FMS는 /system/mode를 받지 못해
MODE_WAIT 로그만 남기고 배정 · 목표를 내지 않는다.
"""
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    ExecuteProcess,
    GroupAction,
    IncludeLaunchDescription,
    OpaqueFunction,
)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare


def _scenario_map(scenario: str) -> str:
    """시나리오 파일의 `map`이 고른 지도. 없으면 빈 값."""
    import os

    from ament_index_python.packages import get_package_share_directory
    from fake_robots.scenario import scenario_map_file
    share = get_package_share_directory("fake_robots")
    path = scenario if os.path.isfile(scenario) else os.path.join(
        share, "scenarios", scenario if scenario.endswith(".yaml") else scenario + ".yaml")
    return scenario_map_file(path) if os.path.isfile(path) else ""


def _order_params(get) -> dict:
    """order 모델 인자. 비우면 params 파일의 값이 쓰인다."""
    out = {}
    if get("use_order_model"):
        out["use_order_model"] = get("use_order_model").lower() == "true"
    if get("lookahead_s"):
        out["lookahead_s"] = float(get("lookahead_s"))
    return out


def _setup(context):
    get = lambda name: LaunchConfiguration(name).perform(context)  # noqa: E731
    use_fake = get("use_fake").lower() == "true"
    use_sim_clock = use_fake and get("use_sim_clock").lower() == "true"
    record = get("record")
    map_file = get("map_file")
    if use_fake and not map_file:
        map_file = _scenario_map(get("scenario"))

    actions = [
        Node(
            package="fleet_manager",
            executable="fleet_manager_node",
            name="fleet_manager",
            output="screen",
            arguments=["--record", record] if record else [],
            parameters=[{
                "use_sim_time": use_sim_clock,
                "robots": get("robots").split(),
                "map_file": map_file,
                "params_file": get("params_file"),
                "contract_file": get("contract_file"),
                "cleaners": LaunchConfiguration("cleaners", default="").perform(context),
                **_order_params(lambda name: LaunchConfiguration(name, default="").perform(
                    context)),
            }],
        ),
    ]
    if use_fake:
        share = FindPackageShare("fake_robots").perform(context)
        actions.append(IncludeLaunchDescription(
            PythonLaunchDescriptionSource(f"{share}/launch/fakes.launch.py"),
            launch_arguments={
                "scenario": get("scenario"),
                "fake_robots": get("fake_robots"),
                "fake_arms": get("fake_arms"),
                "fake_central": get("fake_central"),
                "use_sim_clock": str(use_sim_clock).lower(),
                "result_dir": get("result_dir"),
                "map_file": map_file,
                "params_file": get("params_file"),
                "contract_file": get("contract_file"),
                "monitor": LaunchConfiguration("monitor", default="true").perform(context),
                "dock_wait_robots": LaunchConfiguration(
                    "dock_wait_robots", default="").perform(context),
                # 기본값은 아래 DeclareLaunchArgument와 같게(선언을 거치지 않는 시험 · 포함 실행용)
                "estop_stub": LaunchConfiguration("estop_stub", default="false").perform(context),
                "estop_required": LaunchConfiguration(
                    "estop_required", default="false").perform(context),
                "fake_stand_box": LaunchConfiguration(
                    "fake_stand_box", default="true").perform(context),
            }.items(),
        ))
    dock_nodes = _dock_robots(LaunchConfiguration("dock_wait_robots", default="").perform(context),
                              LaunchConfiguration("dock_node_robots", default="").perform(context),
                              get("robots"), _running_fakes(get))
    if dock_nodes:
        actions += _dock_nodes(dock_nodes, FindPackageShare("pode_dock").perform(context))
    if _stub_wanted(lambda name: LaunchConfiguration(name, default="true").perform(context)):
        actions.append(ExecuteProcess(cmd=BRIDGE_STUB, name="bridge_stub", output="screen"))
    return actions


BRIDGE_STUB = ["python3", "-m", "service_bridge.tools.board_trips_stub"]


def _running_fakes(get) -> list[str]:
    """이 launch가 띄우는 가짜 Pode. 가짜 Pode도 Dock 서버를 가진다."""
    if get("use_fake").lower() != "true" or get("fake_robots").strip().lower() == "none":
        return []
    return get("fake_robots").split()


def _dock_robots(dock_wait: str, dock_node: str, robots: str, fakes: list[str]) -> list[str]:
    """도킹 노드를 띄울 로봇. 다른 Dock 서버(대역 · 가짜 Pode)와 겹치거나, 두 번 적었거나,
    robots에 없는 로봇이 있으면 띄우지 않는다 (S7-5)."""
    node = dock_node.split()
    twice = sorted({r for r in node if node.count(r) > 1})
    if twice:
        raise RuntimeError(f"dock_node_robots names {twice} twice: one Dock server per robot")
    for name, others in (("dock_wait_robots", dock_wait.split()), ("fake_robots", fakes)):
        both = sorted(set(others) & set(node))
        if both:
            raise RuntimeError(f"{both} in both {name} and dock_node_robots: "
                               "one Dock server per robot, pick one")
    unknown = sorted(set(node) - set(robots.split()))
    if unknown:
        raise RuntimeError(f"dock_node_robots {unknown} are not in robots")
    return node


def _dock_nodes(robots: list[str], share: str) -> list:
    """로봇마다 pode_dock의 dock.launch.py를 그 이름 공간으로 띄운다."""
    import os

    path = os.path.join(share, "launch", "dock.launch.py")
    if robots and not os.path.isfile(path):
        raise RuntimeError(f"{path} not found: build pode_dock with its dock.launch.py first")
    # 이 launch의 params_file(관제 파일)이 같은 이름으로 물려 내려가지 않게 도킹 설정 파일을 직접 준다
    params = os.path.join(share, "config", "dock.yaml")
    if robots and not os.path.isfile(params):
        raise RuntimeError(f"{params} not found: build pode_dock with its config/dock.yaml first")
    # include가 넘긴 params_file이 뒤 액션으로 새지 않게 include마다 설정 범위를 따로 둔다(dry_run 등은 그대로 받음)
    return [GroupAction([IncludeLaunchDescription(
                PythonLaunchDescriptionSource(path),
                launch_arguments={"robot": robot, "params_file": params}.items())], scoped=True)
            for robot in robots]


def _stub_wanted(get) -> bool:
    """가짜 central을 쓰면 브리지 대역을 같이 띄운다. bridge_stub:=false면 띄우지 않는다."""
    return all(get(name).lower() == "true" for name in ("use_fake", "fake_central", "bridge_stub"))


def generate_launch_description():
    defaults = {
        "use_fake": "true",
        "scenario": "real_three_orders",
        "robots": "pode1 pode2 pode3",
        "fake_robots": "pode1 pode2 pode3",
        "fake_arms": "arm_left arm_right arm_ship",
        "fake_central": "true",
        "use_sim_clock": "true",
        "result_dir": "/tmp/iponic_result",
        "map_file": "",
        "params_file": "",
        "contract_file": "",
        "record": "",
        "use_order_model": "",  # true/false
        "lookahead_s": "",  # 초
        "monitor": "true",  # 시나리오 감시 노드
        "dock_wait_robots": "",  # 도킹을 PC가 받을 실물 로봇
        "dock_node_robots": "",  # 도킹 노드(pode_dock)를 PC에서 띄울 실물 로봇. 로봇은 DOCK_STUB=1
        "cleaners": "",  # 청소 로봇 이름(띄어 씀). 비면 모두 운반
        "bridge_stub": "true",  # 가짜 central과 함께 브리지 대역
        "estop_stub": "false",  # true면 비상정지 대역(estop_stub). use_fake:=true일 때만
        "estop_required": "false",  # true면 가짜 로봇 노드가 비상정지 상태를 받을 때까지 서 있음
        "fake_stand_box": "true",  # false면 가짜 출고 팔이 stand_box를 열지 않음(RL 운영, 실물 세우기 노드)
    }
    declared = [DeclareLaunchArgument(k, default_value=v) for k, v in defaults.items()]
    return LaunchDescription([*declared, OpaqueFunction(function=_setup)])
