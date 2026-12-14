"""파일 지정 인자가 가짜 노드에도 전달된다."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("launch_ros")

from ament_index_python.packages import (  # noqa: E402
    PackageNotFoundError,
    get_package_share_directory,
)
from launch import LaunchContext  # noqa: E402
from launch.actions import IncludeLaunchDescription  # noqa: E402
from launch.utilities import (  # noqa: E402
    normalize_to_list_of_substitutions,
    perform_substitutions,
)

PC_LAUNCH = Path(__file__).parents[3] / "bringup" / "iponic_bringup" / "launch" / "pc.launch.py"
FILES = {"map_file": "/m.yaml", "params_file": "/p.yaml", "contract_file": "/c.yaml"}


def test_file_overrides_are_forwarded_to_the_fake_launch():
    try:
        get_package_share_directory("fake_robots")
    except PackageNotFoundError:
        pytest.skip("fake_robots is not built in this workspace")
    spec = importlib.util.spec_from_file_location("pc_launch", PC_LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    context = LaunchContext()
    context.launch_configurations.update({
        "use_fake": "true", "use_sim_clock": "true", "scenario": "basic_orders",
        "robots": "pode1", "fake_robots": "pode1", "fake_arms": "arm_left", "fake_central": "true",
        "result_dir": "/tmp/x", "record": "", **FILES,
    })
    include = next(a for a in module._setup(context) if isinstance(a, IncludeLaunchDescription))

    def text(value):
        return perform_substitutions(context, normalize_to_list_of_substitutions(value))

    forwarded = {text(k): text(v) for k, v in include.launch_arguments}
    assert {k: forwarded.get(k) for k in FILES} == FILES


def test_order_arguments_become_node_parameters_only_when_given():
    spec = importlib.util.spec_from_file_location("pc_launch", PC_LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    declared = {a.name for a in module.generate_launch_description().entities
                if hasattr(a, "default_value")}
    assert {"use_order_model", "lookahead_s"} <= declared
    assert module._order_params(lambda name: "") == {}
    given = {"use_order_model": "true", "lookahead_s": "3.5"}
    assert module._order_params(given.get) == {"use_order_model": True, "lookahead_s": 3.5}
    assert module._order_params({"use_order_model": "false"}.get) == {"use_order_model": False}


def test_real_test_arguments_are_declared_and_forwarded():
    """감시 노드를 끄고 PC 도킹 대역을 켜는 인자가 fakes.launch.py까지 간다."""
    try:
        get_package_share_directory("fake_robots")
    except PackageNotFoundError:
        pytest.skip("fake_robots is not built in this workspace")
    spec = importlib.util.spec_from_file_location("pc_launch", PC_LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    declared = {a.name: a.default_value for a in module.generate_launch_description().entities
                if hasattr(a, "default_value")}
    assert {"monitor", "dock_wait_robots"} <= set(declared)
    context = LaunchContext()
    context.launch_configurations.update({
        "use_fake": "true", "use_sim_clock": "false", "scenario": "basic_orders",
        "robots": "pode1 pode2", "fake_robots": "none", "fake_arms": "arm_left arm_right arm_ship",
        "fake_central": "true", "result_dir": "/tmp/x", "record": "", "map_file": "v7",
        "params_file": "", "contract_file": "", "monitor": "false",
        "dock_wait_robots": "pode1 pode2",
    })
    include = next(a for a in module._setup(context) if isinstance(a, IncludeLaunchDescription))

    def text(value):
        return perform_substitutions(context, normalize_to_list_of_substitutions(value))

    forwarded = {text(k): text(v) for k, v in include.launch_arguments}
    assert forwarded["monitor"] == "false"
    assert forwarded["dock_wait_robots"] == "pode1 pode2"
    assert forwarded["fake_robots"] == "none"
    doc = PC_LAUNCH.read_text(encoding="utf-8")
    # 빈 값은 ros2 launch가 거부한다
    assert "fake_robots:= " not in doc and "fake_robots:=none" in doc


def test_the_bridge_stub_comes_with_the_fake_central_unless_turned_off():
    """F-7: 가짜 central이면 브리지 대역(/system/mode TEST)도 띄워 FMS가 MODE_WAIT에 머물지 않게 한다."""
    try:
        get_package_share_directory("fake_robots")
    except PackageNotFoundError:
        pytest.skip("fake_robots is not built in this workspace")
    from launch.actions import ExecuteProcess

    spec = importlib.util.spec_from_file_location("pc_launch", PC_LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    declared = {a.name: a.default_value for a in module.generate_launch_description().entities
                if hasattr(a, "default_value")}
    assert "bridge_stub" in declared

    def stubs(**given):
        context = LaunchContext()
        context.launch_configurations.update({
            "use_fake": "true", "use_sim_clock": "true", "scenario": "basic_orders",
            "robots": "pode1", "fake_robots": "pode1", "fake_arms": "arm_left", "result_dir": "/x",
            "record": "", "fake_central": "true", **FILES, **given})
        found = [a for a in module._setup(context) if type(a) is ExecuteProcess]  # Node는 뺌
        # 글자 조각만 본다(ExecuteProcess가 실행 때 채우는 ROS 인자 자리는 빼고)
        return [" ".join(sub.text for part in a.cmd for sub in part if hasattr(sub, "text"))
                for a in found]

    assert stubs() == ["python3 -m service_bridge.tools.board_trips_stub"]
    assert stubs(bridge_stub="true") == ["python3 -m service_bridge.tools.board_trips_stub"]
    assert stubs(bridge_stub="false") == []
    assert stubs(fake_central="false") == []
    assert stubs(use_fake="false") == []


def _pc_launch():
    spec = importlib.util.spec_from_file_location("pc_launch", PC_LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_dock_node_robots_argument_is_declared_and_empty_by_default():
    """S7-5: 도킹 노드(pode_dock)를 PC에서 띄울 실물 로봇. 기본은 아무도 없다."""
    declared = {a.name: a.default_value for a in _pc_launch().generate_launch_description().entities
                if hasattr(a, "default_value")}
    assert "dock_node_robots" in declared
    context = LaunchContext()
    value = perform_substitutions(context, declared["dock_node_robots"])
    assert value == ""


def test_one_robot_may_not_have_two_dock_servers_from_this_launch():
    """대역(real_dock_wait) · 가짜 Pode · 도킹 노드 가운데 둘이 같은 로봇이면 Dock 서버가 둘이 된다."""
    module = _pc_launch()
    robots = "pode1 pode2 pode3"
    with pytest.raises(RuntimeError, match="pode2.*dock_wait_robots"):
        module._dock_robots("pode1 pode2", "pode2 pode3", robots, [])
    with pytest.raises(RuntimeError, match="pode3.*fake_robots"):
        module._dock_robots("", "pode3", robots, ["pode1", "pode3"])
    with pytest.raises(RuntimeError, match="pode2.*twice"):
        module._dock_robots("", "pode2 pode2", robots, [])
    with pytest.raises(RuntimeError, match="pode4"):
        module._dock_robots("", "pode4", robots, [])
    assert module._dock_robots("pode1", "pode2 pode3", robots, ["pode1"]) == ["pode2", "pode3"]
    assert module._dock_robots("pode1 pode2", "", "pode1 pode2", ["pode1"]) == []


def test_fake_robots_count_only_when_the_fakes_run():
    module = _pc_launch()
    assert module._running_fakes({"use_fake": "true", "fake_robots": "pode1 pode2"}.get) == [
        "pode1", "pode2"]
    assert module._running_fakes({"use_fake": "true", "fake_robots": "none"}.get) == []
    assert module._running_fakes({"use_fake": "false", "fake_robots": "pode1"}.get) == []


def _pode_dock_share(tmp_path, launch_text=""):
    """launch/dock.launch.py와 config/dock.yaml이 있는 가짜 pode_dock share."""
    for rel, text in (("launch/dock.launch.py", launch_text), ("config/dock.yaml", "")):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    return tmp_path


def test_each_dock_node_robot_gets_the_dock_launch_of_pode_dock(tmp_path):
    module = _pc_launch()
    share = _pode_dock_share(tmp_path)
    groups = module._dock_nodes(["pode2", "pode3"], str(share))
    # include마다 설정 범위를 따로 둔다(넘긴 params_file이 include 뒤로 새지 않게)
    entities = [g.get_sub_entities() for g in groups]
    assert all(type(e[0]).__name__ == "PushLaunchConfigurations"
               and type(e[-1]).__name__ == "PopLaunchConfigurations" for e in entities)
    includes = [x for e in entities for x in e if isinstance(x, IncludeLaunchDescription)]
    context = LaunchContext()

    def text(value):
        return perform_substitutions(context, normalize_to_list_of_substitutions(value))

    params = str(share / "config" / "dock.yaml")
    assert [dict((text(k), text(v)) for k, v in i.launch_arguments) for i in includes] == [
        {"robot": "pode2", "params_file": params}, {"robot": "pode3", "params_file": params}]
    assert module._dock_nodes([], str(share)) == []


def test_a_pode_dock_without_the_dock_launch_is_refused_with_the_reason(tmp_path):
    with pytest.raises(RuntimeError, match="dock.launch.py"):
        _pc_launch()._dock_nodes(["pode2"], str(tmp_path))


def test_a_pode_dock_without_its_params_file_is_refused_with_the_reason(tmp_path):
    (tmp_path / "launch").mkdir()
    (tmp_path / "launch" / "dock.launch.py").write_text("", encoding="utf-8")
    with pytest.raises(RuntimeError, match="dock.yaml"):
        _pc_launch()._dock_nodes(["pode2"], str(tmp_path))


# 도킹 launch를 흉내 낸다: params_file 기본값을 두고, 실제로 받은 값을 파일에 적는다
SEEN_CHILD = """
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration


def seen(context):
    with open({out!r}, "a", encoding="utf-8") as f:
        f.write(LaunchConfiguration("robot").perform(context) + " "
                + LaunchConfiguration("params_file").perform(context) + " dry_run="
                + LaunchConfiguration("dry_run").perform(context) + "\\n")
    return []


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("robot"),
        DeclareLaunchArgument("params_file", default_value="/default/dock.yaml"),
        DeclareLaunchArgument("dry_run", default_value=""),
        OpaqueFunction(function=seen),
    ])
"""


def test_the_fleet_params_file_does_not_reach_the_dock_node(tmp_path):
    """관제 params_file(관제 파라미터 파일)을 주고 띄워도 도킹 노드는 pode_dock의 dock.yaml을 받는다.

    같은 이름이 물려 내려가면 도킹 노드가 관제 파일을 ROS 파라미터 파일로 읽다가 바로 죽는다.
    도킹 include 뒤의 액션은 관제 params_file을 그대로 보고, dry_run은 도킹 launch까지 간다."""
    from launch import LaunchDescription, LaunchService
    from launch.actions import DeclareLaunchArgument, OpaqueFunction
    from launch.substitutions import LaunchConfiguration

    out = tmp_path / "seen.txt"
    share = _pode_dock_share(tmp_path / "pode_dock", SEEN_CHILD.format(out=str(out)))

    def after(context):
        with open(out, "a", encoding="utf-8") as f:
            f.write("after " + LaunchConfiguration("params_file").perform(context) + "\n")
        return []

    for fleet_params, dry_run in (("/fleet/fleet_params_real.yaml", "true"), ("", "")):
        out.unlink(missing_ok=True)
        service = LaunchService()
        service.include_launch_description(LaunchDescription([
            DeclareLaunchArgument("params_file", default_value=fleet_params),
            DeclareLaunchArgument("dry_run", default_value=dry_run),
            *_pc_launch()._dock_nodes(["pode2", "pode3"], str(share)),
            OpaqueFunction(function=after),
        ]))
        assert service.run() == 0
        params = str(share / "config" / "dock.yaml")
        assert out.read_text(encoding="utf-8").split("\n")[:-1] == [
            f"pode2 {params} dry_run={dry_run}", f"pode3 {params} dry_run={dry_run}",
            f"after {fleet_params}"], fleet_params
