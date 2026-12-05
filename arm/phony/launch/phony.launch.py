# Phony 노드 실행. 예: ros2 launch phony phony.launch.py target_side:=RIGHT
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

ARGS = ["robot_host", "target_side", "camera_port", "vision_timeout_s"]


def generate_launch_description():
    config = os.path.join(get_package_share_directory("phony"), "config", "phony.yaml")
    defaults = {"robot_host": "jetcobot@192.168.0.80", "target_side": "LEFT",
                "camera_port": "5003", "vision_timeout_s": "10.0"}
    return LaunchDescription(
        [DeclareLaunchArgument(name, default_value=defaults[name]) for name in ARGS]
        + [Node(
            package="phony",
            executable="swap_node",
            name="phony_arm_ship",
            output="screen",
            emulate_tty=True,
            parameters=[config, {name: LaunchConfiguration(name) for name in ARGS}],
        )]
    )
