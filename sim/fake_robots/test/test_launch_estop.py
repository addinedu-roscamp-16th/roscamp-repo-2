"""fakes.launch.py · pc.launch.py: 대역 선택 인자 estop_stub · estop_required (ES-10).

설치된 launch 파일을 읽는다(colcon build 뒤). 설치본이 없으면 건너뛴다.
"""
import importlib.util
from pathlib import Path

import pytest
import yaml

pytest.importorskip("launch_ros")

from ament_index_python.packages import (  # noqa: E402
    PackageNotFoundError,
    get_package_share_directory,
)
from launch import LaunchContext  # noqa: E402
from launch.actions import IncludeLaunchDescription  # noqa: E402
from launch_ros.actions import Node  # noqa: E402

ARGS = dict(scenario="basic_orders", fake_robots="pode1 pode2", fake_arms="arm_left arm_right arm_ship",
            fake_central="false", use_sim_clock="false", monitor="false", map_file="",
            contract_file="", params_file="", result_dir="/tmp/x", dock_wait_robots="")


def _load(package, relative):
    try:
        path = Path(get_package_share_directory(package)) / relative
    except PackageNotFoundError:
        pytest.skip(f"{package} is not installed")
    if not path.is_file():
        pytest.skip(f"{path} is not installed")
    spec = importlib.util.spec_from_file_location(path.stem.replace(".", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _context(args):
    context = LaunchContext()
    context.launch_configurations.update(args)
    return context


def _params_of(node, context):
    """노드의 명령줄에 실린 --params-file YAML을 읽어 ros__parameters를 돌려준다.

    launch_ros의 비공개 이름(_perform_substitutions)은 이 함수 한 곳에서만 쓴다(jazzy에서 확인).
    """
    node._perform_substitutions(context)
    merged = {}
    for path, is_file in getattr(node, "_Node__expanded_parameter_arguments", []):
        assert is_file
        data = yaml.unsafe_load(Path(path).read_text(encoding="utf-8"))
        for body in data.values():
            merged.update(body["ros__parameters"])
    return merged


def nodes_for(args) -> dict[str, dict]:
    """fakes.launch.py가 만드는 노드 이름 -> 노드가 실제로 받는 파라미터."""
    context = _context(args)
    actions = _load("fake_robots", "launch/fakes.launch.py")._setup(context)
    return {a._Node__node_name: _params_of(a, context) for a in actions if isinstance(a, Node)}


def pc_include_arguments(args) -> dict[str, str]:
    """pc.launch.py가 fakes.launch.py에 넘기는 launch_arguments(이름 -> 값)."""
    module = _load("iponic_bringup", "launch/pc.launch.py")
    context = LaunchContext()
    *declared, setup = module.generate_launch_description().entities
    for action in declared:  # 선언된 기본값(estop_* 는 "false")이 그대로 들어가게
        action.visit(context)
    context.launch_configurations.update(
        {"scenario": "basic_orders", "fake_robots": "pode1", "fake_arms": "none",
         "fake_central": "false", "use_sim_clock": "false", "map_file": "v7", "monitor": "false",
         "bridge_stub": "false", "result_dir": "/tmp/x", **args})
    actions = setup.execute(context)
    [include] = [a for a in actions if isinstance(a, IncludeLaunchDescription)]
    return {k: v for k, v in include.launch_arguments}


def test_fakes_launch_hands_estop_required_to_every_robot_node():
    params = nodes_for({**ARGS, "estop_required": "true", "estop_stub": "false"})
    robots = {n: p for n, p in params.items()
              if n in ("fake_pode1", "fake_pode2", "fake_workcell", "fake_arm_ship")}
    assert set(robots) == {"fake_pode1", "fake_pode2", "fake_workcell", "fake_arm_ship"}
    assert all(p["estop_required"] is True for p in robots.values())


def test_fakes_launch_estop_required_false_by_default():
    params = nodes_for({**ARGS, "estop_stub": "false"})  # 인자를 안 줌 -> 기본 false
    assert all(p.get("estop_required") is False
               for n, p in params.items() if n.startswith("fake_pode"))


def test_estop_required_stays_out_of_the_other_fakes():
    params = nodes_for({**ARGS, "fake_central": "true", "estop_required": "true",
                        "estop_stub": "false"})
    assert "fake_central" in params
    assert "estop_required" not in params["fake_central"]


def test_fakes_launch_stub_only_when_asked():
    assert "estop_stub" not in nodes_for({**ARGS, "estop_stub": "false", "estop_required": "false"})
    assert "estop_stub" in nodes_for({**ARGS, "estop_stub": "true", "estop_required": "false"})


def test_pc_launch_forwards_both_arguments_to_fakes():
    forwarded = pc_include_arguments({"estop_stub": "true", "estop_required": "true"})
    assert forwarded["estop_stub"] == "true" and forwarded["estop_required"] == "true"


def test_pc_launch_forwards_false_by_default():
    forwarded = pc_include_arguments({})
    assert forwarded["estop_stub"] == "false" and forwarded["estop_required"] == "false"


def _stub_exit_handlers(args):
    """estop_stub 노드를 대상으로 한 OnProcessExit 처리기들(그 안에 Shutdown이 있는 것)."""
    from launch.actions import RegisterEventHandler, Shutdown
    from launch.event_handlers import OnProcessExit
    actions = _load("fake_robots", "launch/fakes.launch.py")._setup(_context(args))
    stubs = [a for a in actions if isinstance(a, Node) and a._Node__node_name == "estop_stub"]
    found = []
    for a in actions:
        if not isinstance(a, RegisterEventHandler):
            continue
        handler = a.event_handler
        if isinstance(handler, OnProcessExit) and any(handler._OnActionEventBase__action_matcher is s
                                                      for s in stubs):
            found.append(any(isinstance(e, Shutdown) for e in handler._OnActionEventBase__actions_on_event))
    return found


def test_fakes_launch_shuts_down_when_the_stub_exits():
    assert _stub_exit_handlers({**ARGS, "estop_stub": "true", "estop_required": "false"}) == [True]


def test_fakes_launch_has_no_stub_exit_handler_without_the_stub():
    assert _stub_exit_handlers({**ARGS, "estop_stub": "false", "estop_required": "false"}) == []
