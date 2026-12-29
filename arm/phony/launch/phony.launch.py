# Phony 노드 실행. 예: ros2 launch phony phony.launch.py target_side:=RIGHT
#
# 설정 값은 config/phony.yaml 한 곳에서 고친다. 아래 ARGS는 실행할 때 잠깐 바꾸고 싶을 때만
# `이름:=값`으로 덮어쓴다. 인자를 안 주면 yaml 값을 그대로 쓴다.
import os

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

ARGS = ["robot_host", "target_side", "camera_port", "vision_timeout_s", "estop_required",
        "return_home"]


def generate_launch_description():
    config = os.path.join(get_package_share_directory("phony"), "config", "phony.yaml")
    with open(config, encoding="utf-8") as f:
        values = yaml.safe_load(f)["phony_arm_ship"]["ros__parameters"]
    return LaunchDescription(
        [DeclareLaunchArgument(name, default_value=str(values[name])) for name in ARGS]
        + [Node(
            package="phony",
            executable="swap_node",
            name="phony_arm_ship",
            output="screen",
            emulate_tty=True,
            parameters=[config, {name: LaunchConfiguration(name) for name in ARGS}],
        )]
    )
