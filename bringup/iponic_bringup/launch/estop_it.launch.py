"""5차 통합 실행: 실제 estop 노드를 먼저 띄운 뒤 가짜 Pode · 가짜 팔 · fleet을 띄운다 (ES-10).

ros2 launch iponic_bringup estop_it.launch.py estop_state_file:=/tmp/it/estop_state.json

5차 실행 순서(설계 7장 "실제 estop 노드 우선"):
  DB -> 이 launch(estop 노드가 먼저) -> 준비 확인 -> 브리지 -> central
브리지와 central은 이 launch가 띄우지 않는다(지금처럼 별도 프로세스, docs/개발_규칙.md 실행 절).

- estop 노드가 먼저 뜬다. pc.launch.py(가짜 Pode · 가짜 팔 · fleet)는 estop 노드 프로세스가 시작된 뒤에 포함한다.
  프로세스 시작은 "준비 완료"가 아니므로 준비는 예행에서 직접 확인한다(Task 9 손 확인 5의 1).
- estop 노드가 죽으면 실행 전체를 끝낸다(정지 길이 없는 채로 로봇만 도는 일이 없게).
- 이 실행은 실제 노드가 있는 연동 시험용이라 estop_required는 true여야 한다(아니면 거절).
  (가짜 로봇(fake-arm) · core-fleet PR 병합 전에는 로봇 쪽이 estop_required를 아직 읽지 않아 효과가 없다.)
  대역(estop_stub) · 가짜 central · 브리지 대역은 띄우지 않는다.
- dock_node_robots(띄어 쓴 실물 Pode 이름, 기본 빈 값)를 주면 그 로봇마다 PC 도킹 노드(pode_dock, pc.launch.py가
  띄움)와 영상 받기(pode_vision vision.launch.py robot:=podeN, with_dock 꺼짐)를 함께 띄운다. 실물 도킹에는 둘이
  다 있어야 한다(영상이 없으면 CAMERA_LOST). 로봇은 DOCK_STUB=1로 시작하고 camera_tx.sh <이 PC 주소>로 영상을 보낸다.
  영상 받기는 config/robots.yaml을 robots_file 인자 또는 $IPONIC_REPO에서 찾는다.
- estop_state_file을 비우면 노드 기본값(~/.ros/estop_state.json)을 쓴다. 시험 실행은 임시 경로를 명시한다.
- with_estop(기본 true). false: 브리지 컨테이너가 비상정지를 띄울 때, 설계 2026-12-28. estop 노드와 그 시작 · 종료
  처리 없이 pc.launch.py · 영상 받기를 바로 포함한다(estop_required는 true 그대로, 로봇은 브리지 쪽 비상정지를 받음).
  estop_* 노드 인자(state_file · http_host · http_port)는 쓰지 않는다.
"""
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    GroupAction,
    IncludeLaunchDescription,
    OpaqueFunction,
    RegisterEventHandler,
    Shutdown,
)
from launch.event_handlers import OnProcessExit, OnProcessStart
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare

DEFAULTS = {
    "estop_state_file": "",
    "estop_http_host": "0.0.0.0",
    "estop_http_port": "8100",
    "estop_required": "true",
    "scenario": "real_three_orders",
    "robots": "pode1 pode2 pode3",
    "fake_robots": "pode1 pode2 pode3",
    "fake_arms": "arm_left arm_right arm_ship",  # none이면 가짜 팔 없음
    "params_file": "",
    "contract_file": "",
    "dock_node_robots": "",  # 실물 Pode: PC 도킹 노드 + 영상 받기. fake_robots와 겹치면 pc.launch.py가 거절
    "fake_stand_box": "true",  # false: 가짜 출고 팔이 stand_box를 열지 않음(고래밥 RL 실물 운영, 실물 세우기 노드)
    "with_estop": "true",  # false: estop 노드를 띄우지 않음(브리지 컨테이너가 띄움)
}


def estop_it_problems(get) -> list[str]:
    """이 실행을 거절할 이유. 비면 통과."""
    problems = []
    if get("estop_required").lower() != "true":
        problems.append("estop_required must be true: this run uses the real estop node, "
                        "robots must not ignore the stop "
                        "(until the fake-arm / core-fleet PRs merge, robots do not read it yet: no effect)")
    return problems


def include_arguments(get) -> dict[str, str]:
    """pc.launch.py에 넘기는 인자. 고정 값과 받은 인자."""
    return {
        "use_fake": "true",
        "use_sim_clock": "false",
        "fake_central": "false",
        "monitor": "false",
        "bridge_stub": "false",
        "dock_node_robots": get("dock_node_robots"),
        "dock_wait_robots": "",
        "estop_stub": "false",
        "estop_required": get("estop_required"),
        "scenario": get("scenario"),
        "robots": get("robots"),
        "fake_robots": get("fake_robots"),
        "fake_arms": get("fake_arms"),
        "params_file": get("params_file"),
        "contract_file": get("contract_file"),
        "fake_stand_box": get("fake_stand_box"),
    }


def vision_includes(get) -> list:
    """dock_node_robots의 로봇마다 영상 받기(vision.launch.py). 도킹 노드는 pc.launch.py가 띄우므로 with_dock은 끔.

    포함마다 GroupAction(scoped)으로 감싸 robot · with_dock 설정이 다음 포함으로 새지 않게 한다.
    """
    return [
        GroupAction(scoped=True, actions=[IncludeLaunchDescription(
            PythonLaunchDescriptionSource(PathJoinSubstitution(
                [FindPackageShare("pode_vision"), "launch", "vision.launch.py"])),
            launch_arguments={"robot": robot, "with_dock": "false"}.items(),
        )])
        for robot in get("dock_node_robots").split()
    ]


def build_actions(get) -> list:
    """estop 노드 -> (시작 뒤) pc.launch.py · 영상 받기 포함, estop 노드가 죽으면 전체 종료.

    with_estop=false면 estop 노드 없이 pc.launch.py · 영상 받기만 바로 포함.
    """
    pc = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(PathJoinSubstitution(
            [FindPackageShare("iponic_bringup"), "launch", "pc.launch.py"])),
        launch_arguments=include_arguments(get).items(),
    )
    if get("with_estop").lower() == "false":
        return [pc, *vision_includes(get)]
    params = {
        "http_host": get("estop_http_host"),
        "http_port": int(get("estop_http_port")),
    }
    if get("estop_state_file"):
        params["state_file"] = get("estop_state_file")
    estop_node = Node(
        package="estop",
        executable="estop_node",
        name="estop",
        output="screen",
        parameters=[params],
    )
    return [
        estop_node,
        RegisterEventHandler(OnProcessStart(target_action=estop_node,
                                             on_start=[pc, *vision_includes(get)])),
        RegisterEventHandler(OnProcessExit(target_action=estop_node, on_exit=[Shutdown()])),
    ]


def _setup(context):
    def get(name):
        return LaunchConfiguration(name).perform(context)

    problems = estop_it_problems(get)
    if problems:
        raise RuntimeError("; ".join(problems))
    return build_actions(get)


def generate_launch_description():
    declared = [DeclareLaunchArgument(k, default_value=v) for k, v in DEFAULTS.items()]
    return LaunchDescription([*declared, OpaqueFunction(function=_setup)])
