from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():

    parking_node = Node(
        package='podeamr',
        executable='aruco_parking_integrated',
        name='aruco_parking_integrated',
        output='screen',
        emulate_tty=True
    )

    return LaunchDescription([
        parking_node
    ])