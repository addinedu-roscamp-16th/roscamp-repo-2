import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess
from launch.substitutions import LaunchConfiguration
from ament_index_python.packages import get_package_share_directory


def generate_launch_description():

    package_dir = get_package_share_directory('podeamr')

    default_config = os.path.join(
        package_dir,
        'config',
        'pinky1.yaml'
    )

    default_python = os.path.expanduser(
        '~/yolo_env/bin/python3'
    )

    config_file = LaunchConfiguration('config_file')
    python_executable = LaunchConfiguration('python_executable')
    namespace = LaunchConfiguration('namespace')

    return LaunchDescription([

        DeclareLaunchArgument(
            'config_file',
            default_value=default_config
        ),

        DeclareLaunchArgument(
            'python_executable',
            default_value=default_python
        ),

        DeclareLaunchArgument(
            'namespace',
            default_value='/'
        ),

        ExecuteProcess(
            cmd=[
                python_executable,
                '-m',
                'podeamr.sensor_fusion_avoid_learn_fleet',
                '--ros-args',
                '--params-file',
                config_file,
                '-r',
                ['__ns:=', namespace]
            ],
            output='screen'
        )

    ])