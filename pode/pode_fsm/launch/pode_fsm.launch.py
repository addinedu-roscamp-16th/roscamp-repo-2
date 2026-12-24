"""Pode 한 대의 FSM을 띄운다. namespace가 robot_id가 된다.

  ros2 launch pode_fsm pode_fsm.launch.py namespace:=pode1

TF는 Nav2와 같이 namespace의 tf, tf_static을 쓴다.

동작 없음(설계 4.5): no_motion:=true면 Nav2 없이 혼자 돈다. 목표는 정해진 시간 뒤 성공하고
자세는 목표로 옮긴다. 시작 자세는 initial_x/y/yaw.

  ros2 launch pode_fsm pode_fsm.launch.py namespace:=pode1 no_motion:=true
"""
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    ExecuteProcess,
    LogInfo,
    OpaqueFunction,
    RegisterEventHandler,
    SetLaunchConfiguration,
)
from launch.event_handlers import OnProcessExit
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from pode_fsm.core import FsmParams
from pode_fsm.hang import beat_file_of, drop_ticket, killed_by_watch
from pode_fsm.loc_trust import TrustParams
from pode_fsm.loc_trust_ros import V7_SLOTS


# ---- pode_fsm 노드 ----
def _fsm_node(namespace):
    return Node(
        package="pode_fsm", executable="pode_fsm_node", name="pode_fsm",
        namespace=namespace, output="screen",
        parameters=[{
            "robot_id": namespace,
            "use_sim_time": ParameterValue(LaunchConfiguration("use_sim_time"),
                                           value_type=bool),
            "heartbeat_timeout_s": ParameterValue(
                LaunchConfiguration("heartbeat_timeout_s"), value_type=float),
            "estop_required": ParameterValue(
                LaunchConfiguration("estop_required"), value_type=bool),
            "comm_loss_policy": ParameterValue(
                LaunchConfiguration("comm_loss_policy"), value_type=str),
            "through_controller_id": ParameterValue(
                LaunchConfiguration("through_controller_id"), value_type=str),
            "horizon_cap_mps": ParameterValue(
                LaunchConfiguration("horizon_cap_mps"), value_type=float),
            "battery_topic": ParameterValue(
                LaunchConfiguration("battery_topic"), value_type=str),
            "battery_type": ParameterValue(
                LaunchConfiguration("battery_type"), value_type=str),
            "move_plan_source_topic": ParameterValue(
                LaunchConfiguration("move_plan_source_topic"), value_type=str),
            "follow_lost_detect_s": ParameterValue(
                LaunchConfiguration("follow_lost_detect_s"), value_type=float),
            "follow_watch_s": ParameterValue(
                LaunchConfiguration("follow_watch_s"), value_type=float),
            "follow_resend_max": ParameterValue(
                LaunchConfiguration("follow_resend_max"), value_type=int),
            "loc_trust": ParameterValue(LaunchConfiguration("loc_trust"), value_type=bool),
            "loc_trust_recover": ParameterValue(LaunchConfiguration("loc_trust_recover"), value_type=bool),
            "loc_trust_slots": ParameterValue(LaunchConfiguration("loc_trust_slots"), value_type=str),
            "loc_trust_threshold": ParameterValue(LaunchConfiguration("loc_trust_threshold"), value_type=float),
            "pose_relay_topic": ParameterValue(
                LaunchConfiguration("pose_relay_topic"), value_type=str),
            "lean_timers": ParameterValue(LaunchConfiguration("lean_timers"), value_type=bool),
            "plan_fail_retry": ParameterValue(LaunchConfiguration("plan_fail_retry"),
                                              value_type=bool),
            "early_yield": ParameterValue(LaunchConfiguration("early_yield"), value_type=bool),
            "hold_last_pose": ParameterValue(LaunchConfiguration("hold_last_pose"),
                                             value_type=bool),
            "vision_link": ParameterValue(LaunchConfiguration("vision_link"), value_type=bool),
            "amcl_refresh": ParameterValue(LaunchConfiguration("amcl_refresh"),
                                           value_type=bool),
            "no_motion": ParameterValue(LaunchConfiguration("no_motion"), value_type=bool),
            "beat_file": ParameterValue(LaunchConfiguration("fsm_beat_file"), value_type=str),
            "initial_x": ParameterValue(LaunchConfiguration("initial_x"), value_type=float),
            "initial_y": ParameterValue(LaunchConfiguration("initial_y"), value_type=float),
            "initial_yaw": ParameterValue(LaunchConfiguration("initial_yaw"),
                                          value_type=float),
        }],
        remappings=[("/tf", "tf"), ("/tf_static", "tf_static")])


# ---- 교착 감시(fsm_watch, 기본 끔): heartbeat 기록 파일 자리, 감시 프로그램, 다시 띄우기 ----
def _on(context) -> bool:
    return LaunchConfiguration("fsm_watch").perform(context).strip().lower() == "true"


def _set_beat_file(context):
    ns = LaunchConfiguration("namespace").perform(context)
    return [SetLaunchConfiguration("fsm_beat_file", str(beat_file_of(ns)) if _on(context) else "")]


def _again(beat_file: str):
    """감시가 표를 남기고 끈(SIGKILL) pode_fsm만 같은 명령으로 다시 띄운다. 다른 이유로 꺼지면 그대로 둔다."""
    def on_exit(event, context):
        if context.is_shutdown or not killed_by_watch(beat_file, event.pid, event.returncode):
            return None
        return _watched(ExecuteProcess(cmd=event.cmd, cwd=event.cwd, env=event.env,
                                       name="pode_fsm_node", output="screen"), beat_file)
    return on_exit


def _watched(fsm, beat_file: str) -> list:
    return [RegisterEventHandler(OnProcessExit(target_action=fsm, on_exit=_again(beat_file))), fsm]


def _start(context, fsm):
    if not _on(context):
        return [fsm]
    beat_file = LaunchConfiguration("fsm_beat_file").perform(context)
    drop_ticket(beat_file)  # 앞 실행이 남긴 표
    watch = Node(
        package="pode_fsm", executable="pode_fsm_watch", name="fsm_watch",
        namespace=LaunchConfiguration("namespace"), output="screen",
        parameters=[{
            "robot_id": LaunchConfiguration("namespace"),
            "beat_file": beat_file,
            "dump_dir": ParameterValue(LaunchConfiguration("fsm_hang_dir"), value_type=str),
            "no_motion": ParameterValue(LaunchConfiguration("no_motion"), value_type=bool)}])
    return [LogInfo(msg=f"pode_fsm: hang watch on, {beat_file}"), *_watched(fsm, beat_file), watch]


def generate_launch_description():
    namespace = LaunchConfiguration("namespace")
    fsm = _fsm_node(namespace)
    return LaunchDescription([
        DeclareLaunchArgument("namespace", default_value="pode1"),
        DeclareLaunchArgument("use_sim_time", default_value="false"),
        DeclareLaunchArgument("heartbeat_timeout_s", default_value="1.5",
                              description="0이면 heartbeat가 끊겨도 서지 않는다"
                                          "(관제 없이 시험할 때)"),
        DeclareLaunchArgument("estop_required", default_value="false",
                              description="true면 비상정지(/safety/estop)를 따른다: active=false를"
                                          " 받기 전까지 서고, estop 노드가 없으면 움직이지 않는다"),
        DeclareLaunchArgument("comm_loss_policy", default_value=FsmParams().comm_loss_policy,
                              description="order 모델에서 heartbeat가 끊기면: stop(바로 선다)"
                                          " 또는 base_end(받은 base 끝까지 가서 선다)"),
        DeclareLaunchArgument("through_controller_id", default_value="FollowPathThrough",
                              description="잠금 경계에서 끝나는 경로에 쓸 Nav2 controller"
                                          "(pode_nav_config가 함께 띄운다)."
                                          " 비우면 모두 controller_id(접근 감속 그대로)"),
        DeclareLaunchArgument("horizon_cap_mps", default_value=str(FsmParams().horizon_cap_mps),
                              description="잠금 경계 속도 제한의 상한(m/s). RPP는 그 제한을"
                                          " 속도로 쓰므로 Nav2 desired_linear_vel 이하로"),
        DeclareLaunchArgument("battery_topic", default_value="",
                              description="BatteryState 토픽(percentage 0~1). 비면 배터리를"
                                          " 모름(-1)으로 알린다. 시뮬은 시뮬 배터리를 준다"),
        DeclareLaunchArgument("battery_type", default_value="BatteryState",
                              description="battery_topic의 메시지 형. BatteryState(percentage"
                                          " 0~1) 또는 Float32(퍼센트 0~100, 핑키 프로)"),
        DeclareLaunchArgument("move_plan_source_topic", default_value="plan_kept",
                              description="nav_goal 구간 길 보고가 읽는 길 토픽. 길 유지 노드가"
                                          " 내는 plan_kept(기본), plan_keep:=false면 planner의 plan"),
        DeclareLaunchArgument("follow_lost_detect_s",
                              default_value=str(FsmParams().follow_lost_detect_s),
                              description="수락된 FollowPath가 이만큼 피드백 · 결과가 없으면"
                                          " 명령 유실(H2)로 기록(s). 0이면 H1 · H2 감지 끔"),
        DeclareLaunchArgument("follow_watch_s", default_value=str(FsmParams().follow_watch_s),
                              description="수락된 FollowPath가 이만큼 피드백 · 결과가 없으면"
                                          " 취소 없이 다시 보냄(s). 0이면 끔"),
        DeclareLaunchArgument("follow_resend_max",
                              default_value=str(FsmParams().follow_resend_max),
                              description="한 목표에 다시 보내기 상한. 넘으면 실패로 끝냄"),
        DeclareLaunchArgument("loc_trust", default_value="true",
                              description="시작 자리 확인(G11, 기본 켬). true면 라이다가 지도와 맞을 때까지"
                                          " LOCALIZING으로 두고, 틀리면 START_POSE_SUSPECT를 알린다"),
        DeclareLaunchArgument("loc_trust_recover", default_value="true",
                              description="loc_trust일 때 시작 자리 후보 중 확실한 하나로만 AMCL을"
                                          " 다시 놓는다. false면 알리기만 한다"),
        DeclareLaunchArgument("loc_trust_slots", default_value=V7_SLOTS,
                              description="시작 자리 후보 '이름:x,y,도;...'(v7 P-1~P-3)"),
        DeclareLaunchArgument("loc_trust_threshold", default_value=str(TrustParams().threshold),
                              description="이 점수 이상이면 시작 자세를 믿는다(0~1)"),
        DeclareLaunchArgument("pose_relay_topic", default_value="",
                              description="주면 /tf와 odom 대신 이 토픽(pode_pose_relay가 내는"
                                          " pose_relay)에서 자세와 속도를 받는다. 비면 끔"),
        DeclareLaunchArgument("lean_timers", default_value="false",
                              description="true면 제어 · 상태 · 마커를 타이머 하나로 돌린다"
                                          "(횟수는 같고 깨어나는 횟수만 준다)"),
        DeclareLaunchArgument("plan_fail_retry", default_value="false",
                              description="true면 Nav2가 길을 못 만들 때 0.10 m 물러나거나(선 칸이"
                                          " 막힘) 3 s 기다렸다 다시 짠다(최대 3번)"),
        DeclareLaunchArgument("early_yield", default_value="false",
                              description="true면 다른 로봇이 앞길 가까이에서 다가올 때 우선순위가"
                                          " 낮은 쪽(청소 로봇은 늘 낮음)이 닿기 전에 선다"),
        DeclareLaunchArgument("hold_last_pose", default_value="false",
                              description="true면 자세가 낡았을 때 빈 자세(0, 0, 0) 대신 마지막"
                                          " 자세를 그때 시각으로 보낸다(LOCALIZING은 그대로)"),
        DeclareLaunchArgument("amcl_refresh", default_value="false",
                              description="true면 서 있는 동안 AMCL에 움직임 없는 갱신"
                                          "(request_nomotion_update)을 2 s마다 부른다"
                                          "(1 s 서 있은 뒤부터)"),
        DeclareLaunchArgument("vision_link", default_value="false",
                              description="true면 팀 검출(vision/detections)을 받아 길 위 사람"
                                          " 앞에서 3 s까지 기다리고, 막은 것의 종류를 알린다"),
        # TODO(no-motion): 실주행으로 돌아가면 no_motion은 기본(false) 그대로 둔다
        DeclareLaunchArgument("no_motion", default_value="false",
                              description="true면 주행하지 않고 정해진 시간 뒤 목표를 성공시키고"
                                          " 자세를 목표로 옮긴다(설계 4.5)"),
        DeclareLaunchArgument("initial_x", default_value="0.12",
                              description="no_motion일 때 시작 자세 x(m)"),
        DeclareLaunchArgument("initial_y", default_value="0.10",
                              description="no_motion일 때 시작 자세 y(m)"),
        DeclareLaunchArgument("initial_yaw", default_value="1.5708",
                              description="no_motion일 때 시작 방향(rad)"),
        DeclareLaunchArgument("fsm_watch", default_value="false",
                              description="true면 교착 감시(pode_fsm_watch)를 같이 띄운다: 감시에는 heartbeat가"
                                          " 오는데 pode_fsm만 못 받으면 로봇이 선 뒤 스레드 위치를 남기고"
                                          " pode_fsm만 다시 띄운다"),
        DeclareLaunchArgument("fsm_hang_dir", default_value="",
                              description="fsm_watch일 때 스레드 위치를 남길 폴더. 비면 ~/.ros/fsm_hang"),
        OpaqueFunction(function=_set_beat_file),
        OpaqueFunction(function=_start, args=[fsm]),
    ])
