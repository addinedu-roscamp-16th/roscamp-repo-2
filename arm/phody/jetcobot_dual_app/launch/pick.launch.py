"""Pick UI: ros2 launch jetcobot_dual_app pick.launch.py first_arm:=left

2026-12-07 (user: merge the dual A copy into the main path): default script
multi_pick/sam_multi_dual_a (two-arm simultaneous A + R1 + lane B; same as pick_dual_a.launch.py).
Needs the PC system with lane_path_goals:=true (system.launch.py default since 12-07).
Older apps: script:=multi_pick/sam_multi_lane | sam_multi_scan | sam_multi_real
(sam_multi_scan / sam_multi_real want lane_path_goals:=false and args:='--stereo-fixed-see-center').

Runs scripts/<script>.py with the perception venv (`python`, default
~/camera_code/.venv/bin/python: torch, SAM2, LightGlue). The UI is an
OpenCV window; keys are read from that window.
Other tools: script:=moveit_pick/compare_board_captures python:=python3 args:='-n 4'
"""
import os
import shlex

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, OpaqueFunction
from launch.substitutions import LaunchConfiguration


APPS = ('multi_pick/sam_multi_real', 'multi_pick/sam_multi_scan', 'multi_pick/sam_multi_lane',
        'multi_pick/sam_multi_dual_a')


def _app(context):
    get = lambda name: LaunchConfiguration(name).perform(context)
    share = get_package_share_directory('jetcobot_dual_app')
    python = os.path.expanduser(get('python'))
    script = os.path.realpath(os.path.join(share, 'scripts', get('script') + '.py'))
    if not os.path.isfile(script):
        raise RuntimeError(f'Not found: {script}')
    cmd = [python, script] + shlex.split(get('args'))
    if get('script').startswith(APPS):
        cmd += ['--first-arm', get('first_arm')]
    if get('concurrent_pick_place').lower() == 'true':
        if get('script') not in APPS:
            raise ValueError('concurrent_pick_place requires sam_multi_real, sam_multi_scan or sam_multi_lane')
        cmd.append('--concurrent-pick-place')
    if get('script') in APPS:
        cmd += ['--fine-moveit-planning', get('fine_moveit_planning')]
    if get('fleet').lower() == 'true':
        if get('script') not in APPS:
            raise ValueError('fleet requires sam_multi_real, sam_multi_scan or sam_multi_lane')
        cmd.append('--fleet')
        # 12-16 RQ-H8: false only without an estop node (fake_fleet.py publishes active=false)
        cmd += ['--estop-required', get('estop_required')]
    # 12-09 RQ-H6: short -> pick none (off until the order/ops side is in)
    if get('fleet_short_no_pick').lower() == 'true':
        cmd.append('--fleet-short-no-pick')
    # realpath: with --symlink-install the script resolves to the source tree,
    # so captures land in scripts/sam_yaw_output (git-ignored).
    root = os.path.dirname(os.path.realpath(os.path.join(share, 'scripts', 'left_detail.py')))
    return [ExecuteProcess(cmd=cmd, cwd=root, output='screen',
                           emulate_tty=True, name='pick_app')]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('python', default_value='~/camera_code/.venv/bin/python'),
        DeclareLaunchArgument('script', default_value='multi_pick/sam_multi_dual_a'),
        DeclareLaunchArgument('first_arm', default_value='left', description='left or right'),
        DeclareLaunchArgument('concurrent_pick_place', default_value='false',
                              choices=['true', 'false'], description='pair pick and place stages'),
        DeclareLaunchArgument('fine_moveit_planning', default_value='true',
                              choices=['true', 'false'], description='plan camera fine corrections in MoveIt'),
        DeclareLaunchArgument('fleet_short_no_pick', default_value='false', choices=['true', 'false'],
                              description='fleet goal: fewer seen than ordered -> pick none (RQ-H6)'),
        DeclareLaunchArgument('fleet', default_value='false', choices=['true', 'false'],
                              description='team fleet link (auto execute)'),
        DeclareLaunchArgument('estop_required', default_value='true', choices=['true', 'false'],
                              description='fleet: wait for /safety/estop active=false before moving (RQ-H8)'),
        DeclareLaunchArgument('args', default_value='--stereo-fixed-see-center --yolo-classes chocolate_bar mentos mnms',  # 12-01 mentos, 12-09 mnms (v8)
                              description='extra arguments, one string'),
        OpaqueFunction(function=_app),
    ])
