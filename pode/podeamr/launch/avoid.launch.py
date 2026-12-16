"""회피 노드를 로봇 이름 공간 하나에 띄운다 (회피 문제정의 4.1).

    ros2 launch podeamr avoid.launch.py robot:=pode1
    ros2 launch podeamr avoid.launch.py robot:=pode1 debug_image:=true

영상은 비전의 camera_rx가 내는 `/<robot>/camera/image_raw`를 받는다(UDP 직접 받기 없음).
YOLO 가상환경(비전 문서 4.5)을 켠 터미널에서 띄운다. 실행 파일 첫 줄이 `#!/usr/bin/env python3`이라
켜 둔 가상환경의 파이썬으로 뜬다(setup.cfg [build_scripts]).
비전 `vision.launch.py with_avoid:=true`도 이 launch를 robot · debug_image 인자로 부른다(비전 S6).
바퀴 명령은 `cmd_vel_avoid`로만 내고, 받는 쪽은 없다(주행 연결은 문서 2.1, 정해지지 않음).
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def make_node(context):
    debug = LaunchConfiguration("debug_image").perform(context).strip().lower()
    if debug not in ("true", "false"):
        raise RuntimeError(f"debug_image must be true or false: {debug!r}")
    return [Node(
        package="podeamr",
        executable="avoid_node",
        name="avoid_node",
        namespace=LaunchConfiguration("robot"),
        parameters=[LaunchConfiguration("params_file"), {"debug_image": debug == "true"}],
        output="screen",
        emulate_tty=True,
    )]


def generate_launch_description():
    default_params = os.path.join(get_package_share_directory("podeamr"), "config", "avoid.yaml")
    return LaunchDescription([
        # 기본값을 두지 않는다: 다른 로봇 이름 공간에 잘못 띄우지 않게
        DeclareLaunchArgument("robot", description="pode1 | pode2 | pode3"),
        DeclareLaunchArgument("params_file", default_value=default_params),
        DeclareLaunchArgument("debug_image", default_value="false",
                              description="true면 avoidance/debug_image 발행"),
        OpaqueFunction(function=make_node),
    ])
