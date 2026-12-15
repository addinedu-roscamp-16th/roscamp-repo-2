"""One Pode final velocity publisher. Use only with Nav2 cmd_vel remapped."""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    ns = LaunchConfiguration('namespace')
    return LaunchDescription([
        DeclareLaunchArgument('namespace', default_value='pode1'),
        DeclareLaunchArgument('use_sim_time', default_value='true'),
        Node(package='pode_avoidance', executable='drive_selector',
             name='drive_selector', namespace=ns, output='screen',
             parameters=[{'use_sim_time': LaunchConfiguration('use_sim_time')}]),
    ])
