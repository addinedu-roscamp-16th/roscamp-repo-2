"""로봇 한 대의 카메라 받기(+ 도킹, + 회피)를 그 로봇 이름 공간으로 띄운다 (비전 문제정의 4.4).

    ros2 launch pode_vision vision.launch.py robot:=pode1
    ros2 launch pode_vision vision.launch.py robot:=pode1 with_dock:=true   # 도킹 노드도 같이

로봇마다 다른 값(포트 · 캘리브레이션 파일 이름)은 저장소 루트 `config/robots.yaml`의 그 로봇 항목에서 읽는다
(개발 규칙). 파일 위치는 `robots_file`, 비면 `$IPONIC_REPO/config/robots.yaml`이다.

with_dock 기본값은 false다. 관제 `pc.launch.py`의 `dock_node_robots`가 같은 도킹 노드(`pode_dock`
dock.launch.py)를 띄우므로, 둘 다 켜면 `/<robot>/dock` 서버가 둘이 된다. with_dock:=true는 관제가 그 로봇의
도킹 노드를 띄우지 않을 때만 쓴다.
with_avoid는 회피 문서 4절의 회피 노드 launch(`podeamr` launch/avoid.launch.py)가 생긴 뒤(비전 S6) 쓴다.
없으면 무엇이 없는지 말하고 멈춘다(예전 avoidance.launch.py는 카메라 포트를 직접 잡으므로 대신 띄우지 않는다).

이름 공간은 한 번만 붙인다: camera_rx는 namespace=robot, 도킹 · 회피는 그 launch에 robot만 넘긴다.
"""
import os

from ament_index_python.packages import PackageNotFoundError, get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from pode_vision.calib import load_robot_table, pode_camera_table, robot_camera

BOOL_ARGS = ("with_dock", "with_avoid", "debug_image")


def robots_file_path(given: str, env: dict) -> str:
    """robots.yaml 위치: 인자가 있으면 그것, 없으면 $IPONIC_REPO/config/robots.yaml."""
    if given:
        return given
    repo = env.get("IPONIC_REPO", "")
    if not repo:
        raise RuntimeError("robots_file is empty and IPONIC_REPO is not set: give "
                           "robots_file:=<repo>/config/robots.yaml (docs/개발_규칙.md 작업 공간)")
    return os.path.join(repo, "config", "robots.yaml")


def _flag(context, name: str) -> bool:
    text = LaunchConfiguration(name).perform(context).strip().lower()
    if text not in ("true", "false"):
        raise RuntimeError(f"{name} must be true or false: {text!r}")
    return text == "true"


def _include(package: str, launch_file: str, why: str, robot: str, debug_image: bool):
    try:
        share = get_package_share_directory(package)
    except PackageNotFoundError:
        raise RuntimeError(f"{why}: package {package!r} is not installed") from None
    path = os.path.join(share, "launch", launch_file)
    if not os.path.isfile(path):
        raise RuntimeError(f"{why}: {path} not found")
    return IncludeLaunchDescription(
        PythonLaunchDescriptionSource(path),
        launch_arguments={"robot": robot, "debug_image": str(debug_image).lower()}.items())


def _setup(context):
    robot = LaunchConfiguration("robot").perform(context).strip()
    path = robots_file_path(LaunchConfiguration("robots_file").perform(context).strip(),
                            os.environ)
    table = pode_camera_table(load_robot_table(path))
    share = get_package_share_directory("pode_vision")
    port, calibration = robot_camera(table, robot, share)
    if not os.path.isfile(calibration):
        raise RuntimeError(f"calibration file for {robot} not found: {calibration}")
    debug_image = _flag(context, "debug_image")
    actions = [Node(
        package="pode_vision",
        executable="camera_rx",
        name="camera_rx",
        namespace=robot,
        parameters=[{"robot": robot, "udp_port": port, "calibration_file": calibration}],
        output="screen",
    )]
    if _flag(context, "with_dock"):
        actions.append(_include("pode_dock", "dock.launch.py", "with_dock:=true", robot,
                                debug_image))
    if _flag(context, "with_avoid"):
        actions.append(_include("podeamr", "avoid.launch.py",
                                "with_avoid:=true (avoid node of the avoidance doc, vision S6)",
                                robot, debug_image))
    return actions


def generate_launch_description():
    return LaunchDescription([
        # 기본값을 두지 않는다: 다른 로봇의 포트를 잘못 받지 않게
        DeclareLaunchArgument("robot", description="pode1 | pode2 | pode3 (config/robots.yaml)"),
        DeclareLaunchArgument("robots_file", default_value="",
                              description="config/robots.yaml (비면 $IPONIC_REPO/config/robots.yaml)"),
        DeclareLaunchArgument("with_dock", default_value="false",
                              description="true면 pode_dock dock.launch.py도 띄움(관제 "
                                          "dock_node_robots와 같이 쓰지 않음)"),
        DeclareLaunchArgument("with_avoid", default_value="false",
                              description="true면 podeamr avoid.launch.py도 띄움(비전 S6)"),
        DeclareLaunchArgument("debug_image", default_value="false",
                              description="도킹 · 회피 노드에 넘김"),
        OpaqueFunction(function=_setup),
    ])
