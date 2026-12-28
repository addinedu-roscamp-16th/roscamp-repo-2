"""estop_it.launch.py 시험 (ES-10). 설치본을 ament 색인으로 찾는다."""
import importlib.util
import os

import pytest

pytest.importorskip("launch_ros")
pytest.importorskip("ament_index_python")

from ament_index_python.packages import PackageNotFoundError, get_package_share_directory  # noqa: E402
from launch import LaunchContext  # noqa: E402
from launch.actions import (  # noqa: E402
    DeclareLaunchArgument,
    GroupAction,
    IncludeLaunchDescription,
    RegisterEventHandler,
    Shutdown,
)
from launch.utilities import perform_substitutions  # noqa: E402
from launch_ros.actions import Node  # noqa: E402

DEFAULTS = {
    "estop_state_file": "",
    "estop_http_host": "0.0.0.0",
    "estop_http_port": "8100",
    "estop_required": "true",
    "scenario": "real_three_orders",
    "robots": "pode1 pode2 pode3",
    "fake_robots": "pode1 pode2 pode3",
    "fake_arms": "arm_left arm_right arm_ship",
    "params_file": "",
    "contract_file": "",
    "dock_node_robots": "",
    "fake_stand_box": "true",
    "with_estop": "true",
}


def defaults(name):
    return DEFAULTS[name]


def _param_texts(node):
    """Node가 가진 파라미터의 글(이름 · 값)을 모은다. launch가 사전을 치환 객체로 바꿔 두므로 내부 칸을 읽는다."""
    texts = []
    # 비공개 칸: launch_ros 버전에 달려 있다(Jazzy의 Node에는 공개 `parameters`가 없음)
    for params in node._Node__parameters:
        for key, value in params.items():
            for part in (*key, *(value if isinstance(value, tuple) else (value,))):
                texts.append(getattr(part, "text", str(part)))
    return texts


@pytest.fixture(scope="module")
def mod():
    try:
        path = os.path.join(get_package_share_directory("iponic_bringup"),
                            "launch", "estop_it.launch.py")
    except PackageNotFoundError:
        pytest.skip("iponic_bringup이 설치되어 있지 않음")
    if not os.path.isfile(path):
        pytest.skip("설치본에 estop_it.launch.py가 없음(빌드 필요)")
    spec = importlib.util.spec_from_file_location("estop_it_launch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_include_arguments_are_the_fixed_it_set(mod):
    args = mod.include_arguments(defaults)
    assert args["use_fake"] == "true" and args["use_sim_clock"] == "false"
    assert args["fake_central"] == "false" and args["monitor"] == "false"
    assert args["bridge_stub"] == "false"
    assert args["dock_node_robots"] == "" and args["dock_wait_robots"] == ""
    assert args["estop_required"] == "true" and args["estop_stub"] == "false"
    assert args["scenario"] == "real_three_orders"


def test_fake_stand_box_defaults_true_and_passes_through(mod):
    """고래밥(RL) 실물 운영에서 가짜 출고 팔의 세우기를 끈다(운영 화면 설계 2026-12-25 4-1)."""
    assert mod.DEFAULTS["fake_stand_box"] == "true"
    assert mod.include_arguments(defaults)["fake_stand_box"] == "true"

    def get(n):
        return "false" if n == "fake_stand_box" else defaults(n)

    assert mod.include_arguments(get)["fake_stand_box"] == "false"


def test_dock_node_robots_pass_through(mod):
    def get(n):
        return "pode1 pode3" if n == "dock_node_robots" else defaults(n)

    assert mod.include_arguments(get)["dock_node_robots"] == "pode1 pode3"
    assert mod.include_arguments(get)["dock_wait_robots"] == ""


def _on_start(actions):
    """시작 핸들러가 띄우는 것들(공개 describe()의 두 번째 칸)."""
    start = next(a for a in actions if isinstance(a, RegisterEventHandler)
                 and type(a.event_handler).__name__ == "OnProcessStart")
    return start.event_handler.describe()[1]


def _includes(entities):
    """포함(IncludeLaunchDescription)을 순서대로. GroupAction 안의 것도 펼침."""
    out = []
    for a in entities:
        if isinstance(a, GroupAction):
            out.extend(_includes(a.get_sub_entities()))
        elif isinstance(a, IncludeLaunchDescription):
            out.append(a)
    return out


def _location(include):
    return str(include.launch_description_source.location)


def _args(include):
    return dict((k[0].text if isinstance(k, tuple) else str(k),
                 v[0].text if isinstance(v, tuple) else str(v))
                for k, v in include.launch_arguments)


def _vision_robots(actions):
    """시작 핸들러 안 pode_vision vision.launch.py 포함의 (robot, with_dock)들(순서대로)."""
    return [(_args(i).get("robot"), _args(i).get("with_dock"))
            for i in _includes(_on_start(actions))
            if "pode_vision" in _location(i) and "vision.launch.py" in _location(i)]


def test_pc_include_first_then_vision_scoped(mod):
    def get(n):
        return "pode2" if n == "dock_node_robots" else defaults(n)

    on_start = _on_start(mod.build_actions(get))
    first = on_start[0]
    assert isinstance(first, IncludeLaunchDescription)
    assert "iponic_bringup" in _location(first) and "pc.launch.py" in _location(first)
    # 영상 받기는 로봇마다 scoped GroupAction으로 감쌈(robot 설정이 새지 않게)
    assert all(isinstance(a, GroupAction) for a in on_start[1:]) and len(on_start) == 2


def test_vision_per_dock_node_robot(mod):
    def get(n):
        return "pode1 pode3" if n == "dock_node_robots" else defaults(n)

    assert _vision_robots(mod.build_actions(get)) == [("pode1", "false"), ("pode3", "false")]


def test_no_vision_without_dock_node_robots(mod):
    assert _vision_robots(mod.build_actions(defaults)) == []


def test_estop_required_false_is_refused(mod):
    assert mod.estop_it_problems(lambda n: "false" if n == "estop_required" else defaults(n))
    assert mod.estop_it_problems(defaults) == []


def test_estop_node_first_then_pc_after_start_and_shutdown_on_exit(mod):
    actions = mod.build_actions(defaults)
    assert actions[0].node_executable == "estop_node" and actions[0].node_package == "estop"
    handlers = [a for a in actions if isinstance(a, RegisterEventHandler)]
    kinds = {type(h.event_handler).__name__ for h in handlers}
    assert kinds == {"OnProcessStart", "OnProcessExit"}
    exit_handler = next(h for h in handlers if type(h.event_handler).__name__ == "OnProcessExit")
    # 비공개 칸: launch 버전에 달려 있다(Jazzy의 핸들러에는 공개 `entities`가 없음)
    on_exit = exit_handler.event_handler._OnActionEventBase__actions_on_event
    assert any(isinstance(a, Shutdown) for a in on_exit), f"종료 핸들러에 Shutdown이 없음: {on_exit}"
    start_handler = next(h for h in handlers if type(h.event_handler).__name__ == "OnProcessStart")
    on_start = start_handler.event_handler._OnActionEventBase__actions_on_event
    assert any(isinstance(a, IncludeLaunchDescription) for a in on_start), \
        f"시작 핸들러에 pc.launch.py 포함이 없음: {on_start}"
    assert not any(getattr(a, "node_executable", "") == "estop_stub" for a in actions)


def test_estop_state_file_goes_to_node_when_given(mod):
    def get(n):
        return "/tmp/it/estop_state.json" if n == "estop_state_file" else defaults(n)

    node = mod.build_actions(get)[0]
    texts = _param_texts(node)
    assert "state_file" in texts, f"state_file 파라미터가 없음: {texts}"
    assert any(t.startswith("/tmp/it/estop_state.json") for t in texts), f"경로가 없음: {texts}"


def test_estop_state_file_not_passed_when_empty(mod):
    assert "state_file" not in _param_texts(mod.build_actions(defaults)[0])


def test_declares_with_estop_default_true(mod):
    declared = {a.name: a for a in mod.generate_launch_description().entities
                if isinstance(a, DeclareLaunchArgument)}
    assert "with_estop" in declared
    assert perform_substitutions(LaunchContext(), declared["with_estop"].default_value) == "true"


def test_with_estop_default_unchanged(mod):
    actions = mod.build_actions(defaults)
    assert len(actions) == 3
    assert actions[0].node_package == "estop" and actions[0].node_executable == "estop_node"
    assert [type(a.event_handler).__name__ for a in actions[1:]] == ["OnProcessStart", "OnProcessExit"]


@pytest.mark.parametrize("value", ["false", "False"])
def test_without_estop_has_no_estop_node(mod, value):
    """브리지 컨테이너가 비상정지를 띄울 때(설계 2026-12-28 3-4)."""
    def get(n):
        if n == "with_estop":
            return value
        return "pode2" if n == "dock_node_robots" else defaults(n)

    actions = mod.build_actions(get)
    assert not any(isinstance(a, Node) and a.node_package == "estop" for a in actions)
    assert not any(isinstance(a, RegisterEventHandler) for a in actions)
    first = actions[0]
    assert isinstance(first, IncludeLaunchDescription)
    assert "iponic_bringup" in _location(first) and "pc.launch.py" in _location(first)
    assert _args(first)["estop_required"] == "true"
    # 영상 받기는 기다리지 않고 바로 포함
    assert len(actions) == 2 and isinstance(actions[1], GroupAction)
    assert len(_includes(actions[1:])) == 1 and "vision.launch.py" in _location(_includes(actions[1:])[0])
