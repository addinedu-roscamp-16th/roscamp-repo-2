import os
import sys

from ament_index_python.packages import get_package_share_directory

from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    IncludeLaunchDescription,
    ExecuteProcess,
    SetEnvironmentVariable,
)
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration


def generate_launch_description():

    package_dir = get_package_share_directory("phony")

    original_launch = os.path.join(
        package_dir,
        "launch",
        "phony.launch.py"
    )

    return LaunchDescription([

        DeclareLaunchArgument(
            "auto_start",
            default_value="false"
        ),

        DeclareLaunchArgument(
            "target_side",
            default_value="LEFT"
        ),

        SetEnvironmentVariable(
            "PHONY_VISION_PREVIEW",
            "1"
        ),

        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(
                original_launch
            ),
            launch_arguments={
                "target_side": LaunchConfiguration(
                    "target_side"
                )
            }.items()
        ),

        ExecuteProcess(
            cmd=[
                sys.executable,
                "-u",
                "-m",
                "phony.swap_basket_client"
            ],
            name="swap_basket_client",
            output="screen",
            condition=IfCondition(
                LaunchConfiguration("auto_start")
            )
        )

    ])
