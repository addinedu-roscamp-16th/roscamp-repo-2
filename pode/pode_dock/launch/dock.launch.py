"""도킹 노드를 로봇 이름 공간 하나에 띄운다.

    ros2 launch pode_dock dock.launch.py robot:=pode1

같은 로봇에 도킹 대역(real_dock_wait)을 같이 띄우지 않는다(Dock 서버가 둘이 됨).
로봇은 DOCK_STUB=1로 떠 있어야 한다(로봇 쪽 pode_fsm Dock 서버가 /<ns>/dock_fsm으로 비켜 남).
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    default_params = os.path.join(get_package_share_directory("pode_dock"), "config", "dock.yaml")
    return LaunchDescription([
        # 기본값을 두지 않는다: 로봇을 잘못 골라 다른 로봇을 움직이지 않게
        DeclareLaunchArgument("robot", description="pode1 | pode2 | pode3"),
        DeclareLaunchArgument("params_file", default_value=default_params),
        Node(
            package="pode_dock",
            executable="dock_server",
            name="dock_server",
            namespace=LaunchConfiguration("robot"),
            parameters=[LaunchConfiguration("params_file")],
            output="screen",
            emulate_tty=True,
        ),
    ])
