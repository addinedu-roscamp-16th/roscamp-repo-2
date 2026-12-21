"""PC에서 로봇 한 대의 회피를 '정적 + 동적 전환'으로 띄운다(12-21 사본 시험, AVOID_IMPL=dyn).

- 볼트 거르기: avoid_pc와 같음
- 정적 회피 lidar_avoidance: 코드 그대로, 이름만 avoid_static/*로 바꿈(FSM과 직접 말하지 않음)
- 전환 노드 dyn_switch(pode_dyn_avoid): FSM에는 avoidance/* · cmd_vel_avoid로 회피 노드 하나처럼 보이고,
  사람 인형이면 v4.24 사본(자식 프로세스), 아니면 정적 회피에 넘긴다
하나라도 끝나면 모두 내린다. 로봇은 AVOID=drive AVOID_HOST=pc start.sh(지금과 같음).
"""
import sys
import time
from pathlib import Path

from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, ExecuteProcess, LogInfo, OpaqueFunction,
                            RegisterEventHandler, Shutdown)
from launch.event_handlers import OnProcessExit
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from avoid_nodes import bolt_filter_path  # noqa: E402


def _nodes(context):
    ns = LaunchConfiguration("namespace").perform(context).strip().strip("/")
    if not ns or "/" in ns:
        raise ValueError("namespace must be one robot name like pode1")
    tf = [("/tf", f"/{ns}/tf"), ("/tf_static", f"/{ns}/tf_static")]
    log = HERE / "logs" / f"v424_{ns}_{time.strftime('%H%M%S')}.log"
    return [
        LogInfo(msg=f"dyn_pc: {ns} static + dynamic(v4.24) avoidance on this PC, v4.24 log {log}"),
        ExecuteProcess(cmd=["python3", str(bolt_filter_path()), "--ros-args",
                            "-r", f"__ns:=/{ns}", "-r", f"/scan:=/{ns}/scan",
                            "-r", f"/scan_filtered:=/{ns}/scan_filtered"],
                       name="bolt_filter", output="screen"),
        Node(package="pode_avoidance", executable="lidar_avoidance", namespace=ns,
             name="lidar_avoidance", output="screen",
             parameters=[{"use_sim_time": False}],
             remappings=[("/tf", "tf"), ("/tf_static", "tf_static"),
                         ("avoidance/control", "avoid_static/control"),
                         ("avoidance/state", "avoid_static/state"),
                         ("avoidance/candidate", "avoid_static/candidate")],
             additional_env={"AMR_ENABLE_MOTION": "1", "AMR_EXTERNAL_SELECTOR_READY": "true",
                             "AMR_CMD_TOPIC": "avoid_static/cmd_vel_avoid", "AMR_SCAN_TOPIC": "scan_filtered",
                             # 허가 영역 검사가 아직 없다: 사람을 비운 시험장에서만 쓴다(avoid_pc drive와 같음)
                             "AMR_DEMO_ZONE_APPROVED": "1"}),
        Node(package="pode_dyn_avoid", executable="dyn_switch", namespace=ns, name="dyn_switch",
             output="screen", remappings=tf, parameters=[{"v424_log": str(log)}]),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("namespace", default_value="pode1"),
        OpaqueFunction(function=_nodes),
        RegisterEventHandler(OnProcessExit(on_exit=[
            LogInfo(msg="dyn_pc: a process ended, shutting down"),
            Shutdown(reason="a process of dyn_pc ended")])),
    ])
