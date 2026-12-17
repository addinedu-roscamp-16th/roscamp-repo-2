"""Isolated LiDAR avoidance observation. Motion output requires an external cmd selector."""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _node(context):
    value = lambda name: LaunchConfiguration(name).perform(context).strip()
    namespace = value('namespace').strip('/')
    if not namespace or '/' in namespace:
        raise ValueError('namespace must be one robot name')
    motion = value('enable_motion')
    if motion not in ('0', '1'):
        raise ValueError('enable_motion must be 0 or 1')
    topic = value('cmd_topic')
    if topic in ('cmd_vel', f'/{namespace}/cmd_vel'):
        raise ValueError('direct cmd_vel output is not allowed; use a selector input')
    if motion == '1' and value('external_selector_ready') != 'true':
        raise ValueError('motion requires an independently verified external selector')
    return [Node(
        package='pode_avoidance', executable='lidar_avoidance',
        namespace=namespace, name='lidar_avoidance', output='screen',
        parameters=[{'use_sim_time': value('use_sim_time') == 'true'}],
        remappings=[('/tf', 'tf'), ('/tf_static', 'tf_static')],
        additional_env={
            'AMR_ENABLE_MOTION': motion,
            'AMR_EXTERNAL_SELECTOR_READY': value('external_selector_ready'),
            'AMR_CMD_TOPIC': topic,
            # 실물: 볼트 점을 지운 podeamr lidar_filtered_pub 출력
            'AMR_SCAN_TOPIC': value('scan_topic'),
            'AMR_DEMO_ZONE_APPROVED': value('isolated_zone_approved'),
        },
    )]


def generate_launch_description():
    defaults = {
        'namespace': 'pode1', 'use_sim_time': 'false',
        'enable_motion': '0', 'cmd_topic': 'cmd_vel_avoid',
        'external_selector_ready': 'false',
        'isolated_zone_approved': '0',
        'scan_topic': 'scan_filtered',
    }
    return LaunchDescription([
        *(DeclareLaunchArgument(k, default_value=v) for k, v in defaults.items()),
        OpaqueFunction(function=_node),
    ])
