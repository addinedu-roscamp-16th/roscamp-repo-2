# 상자 세우기 노드 실행. 예: ros2 launch arm_stand_box stand_box.launch.py dry_run:=true
# 설정 값은 config/stand_box_node.yaml에서 고친다. ARGS는 실행할 때 잠깐 바꾸고 싶을 때만 `이름:=값`으로 덮어쓴다.
import os

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

ARGS = ["robot_host", "config_file", "dry_run", "return_home", "stand_only", "serve_set_lock", "probe_period_s"]


def generate_launch_description():
    config = os.path.join(get_package_share_directory("arm_stand_box"), "config", "stand_box_node.yaml")
    with open(config, encoding="utf-8") as f:
        values = yaml.safe_load(f)["stand_box"]["ros__parameters"]
    return LaunchDescription(
        [DeclareLaunchArgument(name, default_value=str(values[name])) for name in ARGS]
        + [Node(package="arm_stand_box", executable="stand_box_node", name="stand_box",
                output="screen", emulate_tty=True,
                parameters=[config, {name: LaunchConfiguration(name) for name in ARGS}])])
