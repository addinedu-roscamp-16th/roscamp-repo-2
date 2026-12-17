"""PC에서 로봇 한 대의 볼트 거르기와 LiDAR 회피 노드를 띄운다(로봇은 AVOID_HOST=pc start.sh).

로봇의 scan · odom · tf · map을 Wi-Fi로 받고, 바퀴 명령(cmd_vel_avoid)은 로봇의 선택기로 보낸다.
하나라도 끝나면 둘 다 내린다.
"""
import sys
from pathlib import Path

from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    LogInfo,
    OpaqueFunction,
    RegisterEventHandler,
    Shutdown,
)
from launch.event_handlers import OnProcessExit
from launch.substitutions import LaunchConfiguration

sys.path.insert(0, str(Path(__file__).resolve().parent))
from avoid_nodes import avoidance_nodes  # noqa: E402

MODES = ("observe", "drive")


def _nodes(context):
    ns = LaunchConfiguration("namespace").perform(context).strip().strip("/")
    mode = LaunchConfiguration("avoidance").perform(context).strip().lower()
    if not ns or "/" in ns:
        raise ValueError("namespace must be one robot name like pode1")
    if mode not in MODES:
        raise ValueError(f"avoidance must be one of {', '.join(MODES)}, not '{mode}'")
    return [LogInfo(msg=f"avoid_pc: {ns} avoidance {mode} on this PC"
                        f" (robot must run AVOID={mode} AVOID_HOST=pc start.sh)"),
            *avoidance_nodes(ns, mode == "drive")]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("namespace", default_value="pode1"),
        DeclareLaunchArgument("avoidance", default_value="observe",
                              description="observe(판단 로그만) 또는 drive(로봇 선택기로 바퀴 명령)"),
        OpaqueFunction(function=_nodes),
        RegisterEventHandler(OnProcessExit(on_exit=[
            LogInfo(msg="avoid_pc: a process ended, shutting down"),
            Shutdown(reason="a process of avoid_pc ended")])),
    ])
