"""gz.launch.py: 대역 선택 인자 estop_stub · estop_required (ES-10).

CI ros 작업은 fleet_gz_sim을 빌드하지 않아 로컬 전용이다(run_ros_local.sh fleet_gz_sim 또는 colcon test).

fleet()이 만든 노드를 본다(가짜 작업셀 · 가짜 팔의 파라미터 파일, estop_stub 노드).
"""
import importlib.util
from pathlib import Path

import pytest
import yaml

launch = pytest.importorskip("launch")
rclpy = pytest.importorskip("rclpy")
pytest.importorskip("launch_ros")

LAUNCH = Path(__file__).parents[1] / "launch" / "gz.launch.py"
RUN_SCENARIOS = Path(__file__).parents[3] / "tools" / "sim" / "run_scenarios.sh"
ROBOTS = ["pode1", "pode2", "pode3"]


@pytest.fixture
def gz():
    spec = importlib.util.spec_from_file_location("gz_launch_estop", LAUNCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fleet(gz, tmp_path, **estop):
    from launch import LaunchContext
    from launch_ros.actions import Node
    context = LaunchContext()
    actions = gz.fleet("", ROBOTS, str(tmp_path), False, "v7", **estop)
    nodes = {}
    for action in actions:
        if not isinstance(action, Node):
            continue
        action._perform_substitutions(context)  # 비공개 이름은 여기 한 곳
        merged = {}
        for path, _is_file in getattr(action, "_Node__expanded_parameter_arguments", []):
            for body in yaml.unsafe_load(Path(path).read_text(encoding="utf-8")).values():
                merged.update(body["ros__parameters"])
        nodes[action._Node__node_name] = merged
    return nodes


def test_the_arguments_are_declared_and_off_by_default(gz):
    assert gz.ARGS["estop_stub"][0] == "false"
    assert gz.ARGS["estop_required"][0] == "false"


def test_the_stub_only_when_asked(gz, tmp_path):
    assert "estop_stub" not in _fleet(gz, tmp_path)
    assert "estop_stub" not in _fleet(gz, tmp_path, estop_stub=False)
    assert "estop_stub" in _fleet(gz, tmp_path, estop_stub=True)


def test_estop_required_reaches_the_fake_workcell_and_arm(gz, tmp_path):
    nodes = _fleet(gz, tmp_path, estop_required=True)
    assert nodes["fake_workcell"]["estop_required"] is True
    assert nodes["fake_arm_ship"]["estop_required"] is True
    assert "estop_required" not in nodes["fake_central"]


def test_estop_required_is_false_by_default(gz, tmp_path):
    nodes = _fleet(gz, tmp_path)
    assert nodes["fake_workcell"]["estop_required"] is False
    assert nodes["fake_arm_ship"]["estop_required"] is False


def test_run_scenarios_passes_both_arguments():
    text = RUN_SCENARIOS.read_text(encoding="utf-8")
    assert "estop_stub:=true" in text and "estop_required:=true" in text


def _stub_exit_handlers(gz, tmp_path, **estop):
    """estop_stub 노드를 대상으로 한 OnProcessExit 처리기들(그 안에 Shutdown이 있는 것)."""
    from launch.actions import RegisterEventHandler, Shutdown
    from launch.event_handlers import OnProcessExit
    from launch_ros.actions import Node
    actions = gz.fleet("", ROBOTS, str(tmp_path), False, "v7", **estop)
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


def test_gz_launch_shuts_down_when_the_stub_exits(gz, tmp_path):
    assert _stub_exit_handlers(gz, tmp_path, estop_stub=True) == [True]


def test_gz_launch_has_no_stub_exit_handler_without_the_stub(gz, tmp_path):
    assert _stub_exit_handlers(gz, tmp_path, estop_stub=False) == []
