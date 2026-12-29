"""도킹 노드를 로봇 이름 공간 하나에 띄운다.

    ros2 launch pode_dock dock.launch.py robot:=pode1
    ros2 launch pode_dock dock.launch.py robot:=pode1 dry_run:=true      # 움직이지 않고 재기만(S4)
    ros2 launch pode_dock dock.launch.py robot:=pode1 debug_image:=true  # dock/debug_image 발행

dry_run · debug_image는 줄 때만 params_file 값을 덮어쓴다(주지 않으면 yaml 값 그대로).
같은 로봇에 도킹 대역(real_dock_wait)을 같이 띄우지 않는다(Dock 서버가 둘이 됨).
로봇은 DOCK_STUB=1로 떠 있어야 한다(로봇 쪽 pode_fsm Dock 서버가 /<ns>/dock_fsm으로 비켜 남).
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

BOOL_ARGS = ("dry_run", "debug_image")


def overrides(context) -> dict:
    out = {}
    for name in BOOL_ARGS:
        text = LaunchConfiguration(name).perform(context).strip().lower()
        if not text:
            continue
        if text not in ("true", "false"):
            raise ValueError(f"{name} must be true or false: {text!r}")
        out[name] = text == "true"
    return out


def make_node(context):
    return [Node(
        package="pode_dock",
        executable="dock_server",
        name="dock_server",
        namespace=LaunchConfiguration("robot"),
        parameters=[LaunchConfiguration("params_file"), overrides(context)],
        output="screen",
        emulate_tty=True,
    )]


def generate_launch_description():
    default_params = os.path.join(get_package_share_directory("pode_dock"), "config", "dock.yaml")
    return LaunchDescription([
        # 기본값을 두지 않는다: 로봇을 잘못 골라 다른 로봇을 움직이지 않게
        DeclareLaunchArgument("robot", description="pode1 | pode2 | pode3"),
        DeclareLaunchArgument("params_file", default_value=default_params),
        DeclareLaunchArgument("dry_run", default_value="",
                              description="true | false (비우면 params_file 값)"),
        DeclareLaunchArgument("debug_image", default_value="",
                              description="true | false (비우면 params_file 값)"),
        OpaqueFunction(function=make_node),
    ])
