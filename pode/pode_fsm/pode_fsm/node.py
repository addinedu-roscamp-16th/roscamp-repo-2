# ---- Pode 상태 기계 ROS 노드 ----
from __future__ import annotations

import dataclasses
import math
import threading
import time
import uuid

import rclpy
from fleet_interfaces.msg import (AvoidanceCandidate, AvoidanceState, MovePlan,
                                  RobotState, RobotStatusArray)
from fleet_interfaces.srv import (CheckClear, ForceInput, RobotCommand, SetAvoidance,
                                  SetDriveSource, SetLock, SetMode)
from geometry_msgs.msg import Point32, Pose2D
from nav2_msgs.msg import SpeedLimit
from nav2_msgs.srv import ClearEntireCostmap
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from rclpy._rclpy_pybind11 import RCLError
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.clock import Clock, ClockType
from rclpy.event_handler import PublisherEventCallbacks, SubscriptionEventCallbacks
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor, SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import (
    DurabilityPolicy,
    QoSProfile,
    ReliabilityPolicy,
    qos_profile_sensor_data,
)
from rclpy.time import Time
from sensor_msgs.msg import BatteryState
from std_msgs.msg import Float32, Header, String
from std_srvs.srv import Trigger
from tf2_msgs.msg import TFMessage
from tf2_ros import Buffer, TransformException, TransformListener

from pode_fsm.admin import AdminState
from pode_fsm.backup import BackUp, CancelBackUp, reason_of
from pode_fsm.backup_ros import BackUpRunner
from pode_fsm.commands import CancelNav, ClearCostmap, LimitSpeed, SendPath
from pode_fsm.contract import default_contract_path, load_contract, to_ros_qos
from pode_fsm.costmap import Grid, obstacle_on, to_frame
from pode_fsm.follow_ros import FollowPathRunner
from pode_fsm.follow_watch import DETAIL_S, H2, FollowWatch, lost_detail, lost_log
from pode_fsm.geometry import pose_here, quaternion_yaw
from pode_fsm.local_yield import peers_from
from pode_fsm.loc_trust import START_RECOVERED, Log
from pode_fsm.loc_trust_ros import StartWatch, declare_loc_trust
from pode_fsm.no_motion import (
    BACKUP,
    DOCK,
    FOLLOW,
    BackUpStub,
    FollowStub,
    NavGoalStub,
    NoMotion,
    NoMotionParams,
)
from pode_fsm.nav_active import ActiveCheck
from pode_fsm.nav_goal import CancelNavGoal, NavGoal, SendNavGoal
from pode_fsm.nav_goal_ros import NavGoalRunner
from pode_fsm.obstacle_report import CLEAR, UNKNOWN, clear_answer, nearest_ahead
from pode_fsm.order_fsm import OrderFsm
from pode_fsm.order_ros import OrderMaps, OrderMarkers
from pode_fsm.params_ros import declare_fsm_params
from pode_fsm.plan_report import PlanParams, PlanReport, reduce_path
from pode_fsm.results import RECOVERING, Finish
from pode_fsm.server_ros import GoalServers

# ---- 배터리 미상 값과 마커 발행 주기 ----
UNKNOWN_BATTERY = -1.0
MARKER_PERIOD_S = 0.5
START_CHECK_PERIOD_S = 0.5


def emit_logs(logger, out) -> None:
    """out 안의 Log를 그 수준으로 낸다.

    rclpy 로거는 호출 자리마다 처음 쓴 심각도를 기억하고 다른 심각도면 ValueError를 내므로
    심각도마다 호출 자리를 따로 둔다(G11 Gazebo: 복구 warn 뒤 믿음 info에서 노드가 죽었다).
    """
    for item in out:
        if not isinstance(item, Log):
            continue
        if item.level == "warn":
            logger.warn(item.text)
        else:
            logger.info(item.text)


# 회피 중 RobotState.detail. fleet_core traffic/mission.py의 AVOIDING과 같은 글
AVOIDING = "AVOIDING"
# 재발동 방지: 같은 목적지로 보는 거리, 실패 자리에서 이만큼 벗어나면 다시 받는다
AVOID_SAME_TARGET_M = 0.05
AVOID_RETRY_CLEAR_M = 0.30
# 12-18 실물: 선택기가 NAV를 받았는데 응답이 와이파이 너머 디스커버리 지연으로 FSM에 오지 못해
# ("failed to send response (timeout)") FSM이 끝없이 기다리며 회피를 꺼 두었다. 이 시간 안에 답이 없으면 다시 묻는다
NAV_REQUEST_TIMEOUT_S = 2.0


# ---- Pode 상태 기계 노드 PodeFsmNode ----
class PodeFsmNode(Node):
    def __init__(self, **kwargs):
        super().__init__("pode_fsm", **kwargs)
        # ---- 노드 파라미터 선언 ----
        declare = self.declare_parameter
        # TODO(no-motion): 실주행으로 돌아가면 no_motion:=false(기본)
        no_motion = bool(declare("no_motion", False).value)
        nm_defaults = NoMotionParams()
        declare("no_motion_move_s", nm_defaults.move_s)
        declare("no_motion_retreat_s", nm_defaults.retreat_s)
        declare("no_motion_dock_s", nm_defaults.dock_s)
        declare("no_motion_dock_ids", list(nm_defaults.dock_ids))
        declare("initial_x", 0.12)
        declare("initial_y", 0.10)
        declare("initial_yaw", 1.5708)
        declare("robot_id", self.get_namespace().strip("/") or "pode1")
        declare("contract_file", "")
        declare("map_frame", "map")
        declare("base_frame", "base_footprint")
        declare("follow_path_action", "follow_path")
        declare("backup_action", "backup")
        declare("navigate_to_pose_action", "navigate_to_pose")
        declare("nav_active_service", "lifecycle_manager_navigation/is_active")
        declare("clear_costmap_service", "local_costmap/clear_entirely_local_costmap")
        declare("controller_id", "FollowPath")
        declare("through_controller_id", "")
        declare("reverse_controller_id", "FollowPathReverse")
        declare("goal_checker_id", "general_goal_checker")
        declare("reverse_goal_checker_id", "retreat_goal_checker")
        declare("free_heading_goal_checker_id", "free_heading_goal_checker")
        declare("progress_checker_id", "progress_checker")
        declare("odom_topic", "odom")
        # 주면 /tf와 odom 대신 이 토픽(pode_pose_relay/PoseRelay)에서 자세와 속도를 받는다
        declare("pose_relay_topic", "")
        # true면 제어 · 상태 · 마커를 타이머 하나로 돌린다(주 실행기를 덜 깨운다)
        declare("lean_timers", False)
        declare("costmap_topic", "local_costmap/costmap")
        declare("speed_limit_topic", "speed_limit")
        declare("battery_topic", "")
        declare("battery_type", "BatteryState")
        declare("avoidance_switch", False)
        declare("avoidance_timeout_s", 150.0)
        # 12-22: 사람 회피(PC v4.24, avoid_impl=DYN)가 실패해도 "실패한 자리 0.3 m 안 회피 안 받음"을 걸지 않는다.
        # false면 원래대로 건다. 돌아가는 중에도 바꿀 수 있다(ros2 param set /pode1/pode_fsm ...)
        declare("avoidance_person_fail_free", True)
        declare("state_rate_hz", 5.0)
        declare("control_rate_hz", 20.0)
        declare("pose_timeout_s", 1.0)
        declare("obstacle_look_m", 0.30)
        declare("map_topic", "map")
        declare("keepout_mask_topic", "keepout_filter_mask")
        declare("order_markers_topic", "order_markers")
        plan_defaults = PlanParams()
        declare("move_plan_report", True)
        declare("move_plan_source_topic", "plan_kept")
        declare("move_plan_tolerance_m", plan_defaults.tolerance_m)
        declare("move_plan_max_points", plan_defaults.max_points)
        declare("move_plan_change_m", plan_defaults.change_m)
        declare("move_plan_min_period_s", plan_defaults.min_period_s)
        declare("move_plan_refresh_s", plan_defaults.refresh_s)
        fsm_params, order_params = declare_fsm_params(self)
        start_cfg = declare_loc_trust(self)
        if no_motion:
            # 바퀴가 없으니 로봇단 교착 처리(후진 양보)는 끈다
            fsm_params = dataclasses.replace(fsm_params, local_yield=False)
            start_cfg = None  # 라이다 · AMCL이 없어 시작 자리 확인도 끈다
        # ---- 파라미터 읽기와 상태 기계, 주문 지도, 마커 만들기 ----
        get = self.get_parameter
        self.robot_id = get("robot_id").value
        self._map_frame = get("map_frame").value
        self._base_frame = get("base_frame").value
        self._pose_timeout = float(get("pose_timeout_s").value)
        self._look_m = float(get("obstacle_look_m").value)
        self._nav_ids = (get("controller_id").value, get("goal_checker_id").value,
                         get("progress_checker_id").value)
        self._through_id = get("through_controller_id").value
        self._reverse_id = (get("reverse_controller_id").value,
                            get("reverse_goal_checker_id").value)
        group = ReentrantCallbackGroup()
        self._maps = OrderMaps(self, get("map_topic").value, get("keepout_mask_topic").value,
                               callback_group=group)
        self._fsm = OrderFsm(
            fsm_params, order_params,
            horizon_check=self._maps.check, robot_id=self.robot_id)
        self._nav_ready = False
        self._fsm.set_nav_ready(False)
        # 시작 자리 확인(G11, 기본 끔): 켜면 처음부터 막고 판정이 나야 IDLE이 된다
        self._fsm.set_start_hold(start_cfg is not None)
        self._markers = OrderMarkers(self, get("order_markers_topic").value, self._map_frame)
        self._last_state = ("", "")
        contract = load_contract(get("contract_file").value or default_contract_path())

        # ---- 공유 상태 초기화 ----
        self._lock = threading.RLock()
        self._alive = True
        self._late: list[tuple[int, str]] = []
        self._late_backup: list[tuple[int, str]] = []
        self._late_goal: list[int] = []
        self._speed = (0.0, 0.0)
        self._costmap: tuple[Grid, str, float] | None = None
        self._battery = UNKNOWN_BATTERY
        self._admin = AdminState(self.robot_id, str(uuid.uuid4()))
        # FollowPath 명령 유실 감지와 RobotState.detail 사유 코드(문구, 끝 시각)
        self._watch = FollowWatch(fsm_params.follow_lost_detect_s, fsm_params.follow_watch_s)
        self._detail = ("", -math.inf)
        self._start_note = ""  # 시작 자리 의심 중 detail에 계속 싣는 글
        self._peer_xy: list[tuple[float, float]] = []
        self._avoid = None
        self._avoid_nav_selected = False
        self._avoid_nav_future = None
        self._avoid_nav_sent_at = 0.0
        self._latest_nav_path = None
        self._avoid_rejoin_warn_at = 0.0
        self._avoid_ignored_at = 0.0
        # 12-16 재발동 방지: 회피가 실패한 목적지와 자리. 같은 목적지로 가는 동안 그 자리 0.3 m 안에서는
        # 회피 후보를 받지 않는다(관제 재시도는 같은 목적지의 새 goal이라 목적지로 가른다)
        self._avoid_failed = None
        self._avoid_impl = "NONE"   # 12-22 PC 회피 전환 노드가 알리는 지금 회피 종류(DYN/STATIC/NONE)
        self._avoid_enabled = bool(get("avoidance_switch").value) and not no_motion
        self._avoid_timeout_s = float(get("avoidance_timeout_s").value)
        if self._avoid_timeout_s <= 0:
            raise ValueError("avoidance_timeout_s must be positive")
        if self._avoid_enabled:
            self._drive_client = self.create_client(
                SetDriveSource, contract.name("set_drive_source", pode=self.robot_id),
                callback_group=group)
            self._avoid_client = self.create_client(
                SetAvoidance, contract.name("set_avoidance", pode=self.robot_id),
                callback_group=group)
            self.create_subscription(AvoidanceCandidate,
                contract.name("avoidance_candidate", pode=self.robot_id),
                self._on_avoid_candidate, to_ros_qos(contract.qos("avoidance_candidate")),
                callback_group=group)
            self.create_subscription(AvoidanceState,
                contract.name("avoidance_state", pode=self.robot_id),
                self._on_avoid_state, to_ros_qos(contract.qos("avoidance_state")),
                callback_group=group)
            try:
                self.create_subscription(String, contract.name("avoid_impl", pode=self.robot_id),
                    self._on_avoid_impl, to_ros_qos(contract.qos("avoid_impl")),
                    callback_group=group)
            except KeyError:
                # 옛 contract에는 avoid_impl이 없다: 사람 회피를 가를 수 없으니 실패 규칙은 원래대로 건다
                self.get_logger().warn("contract has no avoid_impl: person avoidance failure is treated as before")

        # ---- TF, 발행자, 구독자 만들기 ----
        self._tf = Buffer()
        self._start = (StartWatch(self, self._tf, self._base_frame, self._map_frame, start_cfg,
                                  group) if start_cfg is not None else None)
        self._speed_pub = self.create_publisher(SpeedLimit, get("speed_limit_topic").value, 10)
        self._state_pub = self.create_publisher(
            RobotState, contract.name("robot_state", pode=self.robot_id),
            to_ros_qos(contract.qos("robot_state")))
        # nav_goal 구간 길 보고: 길은 보조 노드(FrequentInputs)가 받는다
        self._plan: PlanReport | None = None
        plan_input = None
        if get("move_plan_report").value:
            self._plan = PlanReport(PlanParams(
                tolerance_m=float(get("move_plan_tolerance_m").value),
                max_points=int(get("move_plan_max_points").value),
                change_m=float(get("move_plan_change_m").value),
                min_period_s=float(get("move_plan_min_period_s").value),
                refresh_s=float(get("move_plan_refresh_s").value)))
            self._plan_pub = self.create_publisher(
                MovePlan, contract.name("move_plan", pode=self.robot_id),
                to_ros_qos(contract.qos("move_plan")))
            plan_input = (get("move_plan_source_topic").value, self._on_plan)
        elif self._avoid_enabled:
            plan_input = (get("move_plan_source_topic").value, self._on_plan)
        self.create_subscription(Header, contract.name("heartbeat"), self._on_heartbeat,
                                 to_ros_qos(contract.qos("heartbeat")), callback_group=group)
        self.create_subscription(RobotStatusArray, contract.name("robots"), self._on_fleet_robots,
                                 to_ros_qos(contract.qos("robots")), callback_group=group)
        self.create_subscription(
            OccupancyGrid, get("costmap_topic").value, self._on_costmap,
            QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE), callback_group=group)
        if get("battery_topic").value:
            kinds = {"BatteryState": (BatteryState, self._on_battery),
                     "Float32": (Float32, self._on_battery_percent)}
            kind = get("battery_type").value
            if kind not in kinds:
                raise ValueError(f"battery_type must be one of {sorted(kinds)}, got {kind!r}")
            msg_type, callback = kinds[kind]
            self.create_subscription(msg_type, get("battery_topic").value, callback,
                                     qos_profile_sensor_data)
        # ---- Nav2 액션 실행기(동작 없음이면 대역), 서비스, 액션 서버 만들기 ----
        self._nm: NoMotion | None = None
        self._actions: SideNode | None = None
        self._active: ActiveCheck | None = None
        if no_motion:
            self._start_no_motion()
        else:
            self._start_runners(group)
        self._clear = self.create_client(ClearEntireCostmap, get("clear_costmap_service").value,
                                         callback_group=group)
        self.create_service(CheckClear, contract.name("check_clear", pode=self.robot_id),
                            self._on_check_clear, callback_group=group)
        self.create_service(SetLock, contract.name("robot_set_lock", robot=self.robot_id),
                            self._on_set_lock, callback_group=group)
        self.create_service(SetMode, contract.name("robot_set_mode", robot=self.robot_id),
                            self._on_set_mode, callback_group=group)
        self.create_service(RobotCommand, contract.name("pode_charge_end", pode=self.robot_id),
                            self._on_charge_end, callback_group=group)
        self.create_service(ForceInput, contract.name("robot_force", robot=self.robot_id),
                            self._on_force, callback_group=group)
        self._servers = GoalServers(self, contract, self.robot_id, group, self._lock, self._fsm,
                                    self._pose, self._run, lambda: self._alive, self._nm,
                                    locked=lambda: self._admin.lock)
        # ---- 제어, 상태, 마커 타이머 시작 ----
        steady = Clock(clock_type=ClockType.STEADY_TIME)
        control_s = 1.0 / float(get("control_rate_hz").value)
        state_s = 1.0 / float(get("state_rate_hz").value)
        if get("lean_timers").value:
            self._slow_jobs = [SlowJob(state_s, self._publish_state, control_s / 2),
                               SlowJob(MARKER_PERIOD_S, self._publish_markers, control_s / 2)]
            self.create_timer(control_s, self._tick_all, callback_group=group, clock=steady)
        else:
            self.create_timer(control_s, self._tick, callback_group=group, clock=steady)
            self.create_timer(state_s, self._publish_state, callback_group=group, clock=steady)
            self.create_timer(MARKER_PERIOD_S, self._publish_markers, callback_group=group,
                              clock=steady)
        if self._start is not None:
            self._start_timer = self.create_timer(START_CHECK_PERIOD_S, self._check_start,
                                                  callback_group=group, clock=steady)
        # 보조 스레드는 맨 끝에 띄운다: 앞에서 초기화가 실패하면 스레드가 남지 않는다
        relay = get("pose_relay_topic").value
        self._inputs = FrequentInputs(self, self._tf, get("odom_topic").value, self._on_odom,
                                      plan_input, (relay, self._on_twist) if relay else None)
        if self._actions is not None:
            self._actions.start()
        mode =" (NO MOTION: goals succeed after a wait, nothing drives)" if no_motion else ""
        self.get_logger().info(f"pode_fsm for {self.robot_id} ready{mode}")

    # ---- QoS 이벤트 처리기 끄기: 깨어날 때마다 wait set에 들어가는 실체를 줄인다 ----
    # QoS가 맞는지는 시험(test_ros_qos.py)이 실물 상대 QoS로 대신 본다
    def create_publisher(self, *args, event_callbacks=None, **kwargs):
        if event_callbacks is None:
            event_callbacks = PublisherEventCallbacks(use_default_callbacks=False)
        return super().create_publisher(*args, event_callbacks=event_callbacks, **kwargs)

    def create_subscription(self, *args, event_callbacks=None, **kwargs):
        if event_callbacks is None:
            event_callbacks = SubscriptionEventCallbacks(use_default_callbacks=False)
        return super().create_subscription(*args, event_callbacks=event_callbacks, **kwargs)

    def _start_runners(self, group) -> None:
        # 액션 클라이언트는 보조 노드에 둔다: 주행 중 FollowPath 피드백(20 Hz)이 주 실행기를 깨우지 않게
        # 결과 콜백은 보조 스레드에서 돌고 self._lock을 잡고 FSM에 알린다
        get = self.get_parameter
        self._actions = SideNode(self, "actions")
        side = self._actions.node

        def name(key):
            # 주 노드가 푼 이름(이름공간, 다시 잇기 포함) 그대로 쓴다
            return self.resolve_topic_name(get(key).value)
        self._follow = FollowPathRunner(
            self, name("follow_path_action"), self._map_frame, self._nav_ids,
            self._through_id, self._reverse_id, get("free_heading_goal_checker_id").value,
            self._on_follow_rejected,
            self._on_follow_result, self._on_follow_cancel, client_node=side,
            on_accepted=self._on_follow_accepted, on_feedback=self._on_follow_feedback)
        self._backup = BackUpRunner(self, name("backup_action"), self._on_backup_result,
                                    client_node=side)
        self._goals = NavGoalRunner(self, name("navigate_to_pose_action"), self._map_frame,
                                    self._on_goal_feedback, self._on_goal_result,
                                    self._on_goal_cancel, client_node=side)
        # 서비스라 create_client가 이름을 푼다(토픽 전용 remap은 따르지 않는다)
        self._active = ActiveCheck(self.create_client(Trigger, get("nav_active_service").value,
                                                      callback_group=group), Trigger.Request())

    # ---- 동작 없음 대역 만들기 ----
    # TODO(no-motion): 실주행으로 돌아가면 지운다
    def _start_no_motion(self) -> None:
        get = self.get_parameter
        start = (get("initial_x").value, get("initial_y").value, get("initial_yaw").value)
        self._nm = NoMotion(start, NoMotionParams(
            move_s=float(get("no_motion_move_s").value),
            retreat_s=float(get("no_motion_retreat_s").value),
            dock_s=float(get("no_motion_dock_s").value),
            dock_ids=tuple(str(d) for d in get("no_motion_dock_ids").value)))
        self._follow = FollowStub(self._nm, time.monotonic)
        self._backup = BackUpStub(self._nm, time.monotonic)
        self._goals = NavGoalStub(self._nm, time.monotonic)
        # 대역은 처음부터 준비됨: 첫 tick 전에 온 goal도 NAV_UNAVAILABLE로 끝나지 않게
        self._note_nav_ready()

    # ---- 때가 된 대역 일을 Nav2 결과처럼 FSM에 알린다 ----
    def _step_no_motion(self, now: float) -> None:
        for job in self._nm.step(now):
            if job.kind == DOCK:
                if not job.canceled:
                    self._run(self._fsm.dock_done(job.key))
            elif job.kind == FOLLOW:
                if job.canceled:
                    self._on_follow_cancel(job.key)
                self._on_follow_result(job.key, "canceled" if job.canceled else "succeeded",
                                       0, False)
            elif job.kind == BACKUP:
                self._on_backup_result(job.key, "canceled" if job.canceled else "succeeded",
                                       0, 0.0)
            else:
                if job.canceled:
                    self._on_goal_cancel(job.key)
                self._on_goal_result(job.key, "canceled" if job.canceled else "succeeded",
                                     False)

    # ---- 노드 정지와 정리 ----
    def stop(self) -> None:
        with self._lock:
            self._alive = False
            self._follow.cancel_all()
            self._backup.cancel_all()
            self._goals.cancel_all()

    def destroy_node(self):
        self.stop()
        self._inputs.destroy()
        self._servers.destroy()
        # 보조 실행기를 먼저 멈춘 뒤 클라이언트를 없앤다
        if self._actions is not None:
            self._actions.shutdown()
        self._follow.destroy()
        self._backup.destroy()
        self._goals.destroy()
        if self._actions is not None:
            self._actions.destroy()
        return super().destroy_node()

    # ---- 하트비트, 상대 로봇, 속도, 코스트맵, 배터리 구독 콜백 ----
    def _on_heartbeat(self, _msg) -> None:
        with self._lock:
            self._fsm.heartbeat(time.monotonic())

    def _on_fleet_robots(self, msg: RobotStatusArray) -> None:
        peers = peers_from(msg.robots)
        with self._lock:
            self._fsm.see_peers(time.monotonic(), peers)
            self._peer_xy = [(p.x, p.y) for p in peers if p.name != self.robot_id]

    def _on_odom(self, msg: Odometry) -> None:
        self._on_twist(msg.twist.twist)

    def _on_twist(self, t) -> None:
        self._speed = (math.hypot(t.linear.x, t.linear.y), t.angular.z)

    # ---- 따라가는 길: 줄이기는 잠금 밖, 구간 확인과 보낼지 판단은 잠금 안 ----
    def _on_plan(self, msg: Path) -> None:
        if msg.header.frame_id and msg.header.frame_id != self._map_frame:
            return
        with self._lock:
            goal = self._fsm._active
            if not isinstance(goal, NavGoal) or not msg.poses:
                return
            end = msg.poses[-1].pose.position
            if math.hypot(end.x - goal.target[0], end.y - goal.target[1]) > 0.15:
                return
            # drive_check의 직접 MoveTo에도 경로가 필요하다. 주문 구간 보고는 아래에서만 한다.
            self._latest_nav_path = msg
            segment = self._fsm.nav_goal_segment()
        if segment is None or self._plan is None:
            return
        p = self._plan.p
        points = reduce_path([(s.pose.position.x, s.pose.position.y) for s in msg.poses],
                             p.tolerance_m, p.max_points)
        with self._lock:
            # 줄이는 사이 구간이 바뀌었으면 앞 구간의 길이다
            if self._fsm.nav_goal_segment() == segment:
                self._send_plans(self._plan.on_path(segment, points, time.monotonic(),
                                                    self._fsm.nav_goal_target()))

    def _avoid_rejoin(self, obstacle):
        path = self._latest_nav_path
        if path is None or len(path.poses) < 2:
            return None
        poses = path.poses
        nearest = min(range(len(poses)), key=lambda i: math.hypot(
            poses[i].pose.position.x - obstacle.x, poses[i].pose.position.y - obstacle.y))
        x0, y0 = poses[nearest].pose.position.x, poses[nearest].pose.position.y
        for pose in poses[nearest + 1:]:
            x, y = pose.pose.position.x, pose.pose.position.y
            if math.hypot(x - x0, y - y0) >= 0.20:
                q = pose.pose.orientation
                return (x, y, quaternion_yaw(q.x, q.y, q.z, q.w))
        return None

    def _drive_request(self, source, session=''):
        if not self._drive_client.service_is_ready():
            return None
        return self._drive_client.call_async(SetDriveSource.Request(
            request_id=str(uuid.uuid4()), source=source, session_id=session))

    def _avoid_request(self, command, episode):
        if not self._avoid_client.service_is_ready():
            return None
        req = SetAvoidance.Request()
        req.request_id = str(uuid.uuid4())
        req.session_id = episode['session']
        req.command = command
        req.rejoin_pose.x, req.rejoin_pose.y, req.rejoin_pose.theta = episode['rejoin']
        return self._avoid_client.call_async(req)

    def _on_avoid_candidate(self, msg):
        if not self._avoid_enabled or not msg.detected or msg.obstacle_kind != 'object':
            return
        with self._lock:
            if self._avoid is not None:
                return
            if not self._avoid_nav_selected:
                self._avoid_ignored('drive selector has not accepted NAV')
                return
            g = self._fsm._active
            if not isinstance(g, NavGoal):
                self._avoid_ignored(f'active goal is {type(g).__name__}, not NavGoal')
                return
            if self._avoid_failed is not None:
                target, spot = self._avoid_failed
                pose = self._pose()
                if (pose is not None and math.dist(target, g.target[:2]) <= AVOID_SAME_TARGET_M
                        and math.dist(spot, pose[:2]) <= AVOID_RETRY_CLEAR_M):
                    self._avoid_ignored('within 0.3 m of the last failed avoidance')
                    return
                self._avoid_failed = None
            rejoin = self._avoid_rejoin(msg.obstacle_map)
            if rejoin is None:
                now = time.monotonic()
                if now - self._avoid_rejoin_warn_at >= 2.0:
                    self.get_logger().warn('avoidance candidate has no rejoin point on Nav2 path')
                    self._avoid_rejoin_warn_at = now
                return
            future = self._drive_request('STOP')
            if future is None:
                self._avoid_ignored('drive selector service is not ready')
                return
            self._avoid = {'phase': 'stop', 'future': future, 'goal': g,
                           'seq': g.seq, 'session': str(uuid.uuid4()),
                           'rejoin': rejoin, 'since': time.monotonic()}
            self._avoid_nav_selected = False
            self.get_logger().info(f"avoidance requested for nav goal #{g.seq}")

    def _avoid_ignored(self, reason):
        """회피 후보(detected, object)를 받지 않은 이유를 2 s에 한 번 남긴다(진단용)."""
        now = time.monotonic()
        if now - self._avoid_ignored_at >= 2.0:
            self.get_logger().warn(
                f'avoidance candidate ignored: {reason} (state {self._fsm.state()})')
            self._avoid_ignored_at = now

    def _on_avoid_impl(self, msg):
        with self._lock:
            self._avoid_impl = msg.data
            if self._avoid is not None and msg.data == "DYN":
                self._avoid["person"] = True   # 이 회피 회차는 사람 회피(v4.24)였다

    def _on_avoid_state(self, msg):
        with self._lock:
            episode = self._avoid
            if episode is None or msg.session_id != episode['session']:
                return
            if episode['phase'] == 'active' and msg.state in ('DONE', 'FAILED'):
                episode['outcome'] = msg.state
                episode['phase'] = 'return_stop'
                episode['future'] = self._drive_request('STOP')

    def _avoid_step(self, now, here):
        episode = self._avoid
        if episode is None:
            if not self._avoid_nav_selected and self._avoid_nav_future is None:
                self._avoid_nav_future = self._drive_request('NAV')
                self._avoid_nav_sent_at = now
            if (self._avoid_nav_future is not None and not self._avoid_nav_future.done()
                    and now - self._avoid_nav_sent_at > NAV_REQUEST_TIMEOUT_S):
                self.get_logger().warn(
                    f"drive selector NAV answer not received in {NAV_REQUEST_TIMEOUT_S:.0f} s: asking again")
                self._avoid_nav_future = None   # 다음 주기에 새 request_id로 다시 묻는다
                return False
            if self._avoid_nav_future is not None and self._avoid_nav_future.done():
                try:
                    self._avoid_nav_selected = bool(self._avoid_nav_future.result().accepted)
                except Exception:
                    self._avoid_nav_selected = False
                self._avoid_nav_future = None
            return False
        if now - episode['since'] > self._avoid_timeout_s and episode['phase'] not in (
                'return_stop', 'avoid_stop', 'select_nav'):
            self.get_logger().warn(
                f"avoidance episode timed out after {self._avoid_timeout_s:.0f} s")
            episode['outcome'] = 'FAILED'
            episode['phase'] = 'return_stop'
            episode['future'] = self._drive_request('STOP')
        future = episode.get('future')
        if future is not None and not future.done():
            return True
        if future is not None:
            try:
                answer = future.result()
            except Exception:
                answer = None
            episode['future'] = None
            if answer is None or not answer.accepted:
                self.get_logger().error(f"avoidance switch {episode['phase']} rejected")
                # The selector remains stopped; leave the goal to the normal FSM failure path.
                self._drive_request('STOP')
                self._avoid = None
                if self._fsm._active is episode['goal']:
                    self._run(self._fsm._end_active('NAV_ABORTED', stop=True))
                return True
        phase = episode['phase']
        if phase == 'stop':
            if abs(self._speed[0]) > 0.005 or abs(self._speed[1]) > 0.02:
                return True
            self._run(self._fsm._goals.stop())
            episode['phase'] = 'cancel'
        elif phase == 'prepare':
            episode['future'] = self._avoid_request('PREPARE', episode)
            if episode['future'] is None:
                episode['outcome'] = 'FAILED'
                episode['phase'] = 'return_stop'
                episode['future'] = self._drive_request('STOP')
            else:
                episode['phase'] = 'prepared'
        elif phase == 'prepared':
            episode['future'] = self._drive_request('AVOID', episode['session'])
            episode['phase'] = 'select_avoid' if episode['future'] is not None else 'return_stop'
        elif phase == 'select_avoid':
            episode['future'] = self._avoid_request('START', episode)
            episode['phase'] = 'start' if episode['future'] is not None else 'return_stop'
        elif phase == 'start':
            episode['phase'] = 'active'
        elif phase == 'return_stop':
            if abs(self._speed[0]) > 0.005 or abs(self._speed[1]) > 0.02:
                return True
            episode['future'] = self._avoid_request('STOP', episode)
            episode['phase'] = 'avoid_stop'
        elif phase == 'avoid_stop':
            episode['future'] = self._drive_request('NAV')
            episode['phase'] = 'select_nav' if episode['future'] is not None else 'return_stop'
        elif phase == 'select_nav':
            self._avoid = None
            self._avoid_nav_selected = True
            if episode.get('outcome') == 'DONE' and self._fsm._active is episode['goal']:
                self._run(self._fsm._goals.send(episode['goal'], now, here))
            elif self._fsm._active is episode['goal']:
                self._run(self._fsm._end_active('NAV_ABORTED', stop=True))
            if episode.get('outcome') == 'FAILED':
                pose = self._pose()
                if episode.get('person') and bool(self.get_parameter("avoidance_person_fail_free").value):
                    self.get_logger().info(
                        "person avoidance failed: no retry block (avoidance_person_fail_free=true)")
                elif pose is not None:
                    self._avoid_failed = (tuple(episode['goal'].target[:2]), tuple(pose[:2]))
                    self.get_logger().info(
                        f"avoidance failed at ({pose[0]:.2f}, {pose[1]:.2f}): no retry for this "
                        f"target within {AVOID_RETRY_CLEAR_M} m")
        return True

    def _send_plans(self, sends) -> None:
        for s in sends:
            self._plan_pub.publish(MovePlan(
                robot_id=self.robot_id, order_id=s.order_id, seq_id=s.seq_id,
                points=[Point32(x=float(x), y=float(y)) for x, y in s.points],
                stamp=self.get_clock().now().to_msg()))

    def _on_costmap(self, msg: OccupancyGrid) -> None:
        o = msg.info.origin
        grid = Grid(msg.info.resolution, o.position.x, o.position.y,
                    quaternion_yaw(o.orientation.x, o.orientation.y, o.orientation.z,
                                   o.orientation.w),
                    msg.info.width, msg.info.height, msg.data)
        self._costmap = (grid, msg.header.frame_id, time.monotonic())

    def _on_battery(self, msg: BatteryState) -> None:
        if not math.isnan(msg.percentage):
            self._battery = float(msg.percentage) * 100.0

    def _on_battery_percent(self, msg: Float32) -> None:
        # 핑키 프로 battery_publisher: 0~100 퍼센트
        if math.isfinite(msg.data):
            self._battery = min(max(float(msg.data), 0.0), 100.0)

    # ---- TF로 로봇 위치와 코스트맵 변환 얻기 ----
    def _pose(self):
        if self._nm is not None:
            x, y, yaw = self._nm.pose
            return (x, y, yaw, self.get_clock().now().to_msg())
        try:
            tf = self._tf.lookup_transform(self._map_frame, self._base_frame, Time())
        except TransformException:
            return None
        stamp = Time.from_msg(tf.header.stamp)
        if (self.get_clock().now() - stamp).nanoseconds * 1e-9 > self._pose_timeout:
            return None
        q, p = tf.transform.rotation, tf.transform.translation
        return (p.x, p.y, quaternion_yaw(q.x, q.y, q.z, q.w), tf.header.stamp)

    def _costmap_tf(self, frame):
        if not frame or frame == self._map_frame:
            return (0.0, 0.0, 0.0)
        try:
            tf = self._tf.lookup_transform(frame, self._map_frame, Time())
        except TransformException:
            return None
        q, p = tf.transform.rotation, tf.transform.translation
        return (p.x, p.y, quaternion_yaw(q.x, q.y, q.z, q.w))

    # ---- 앞 장애물 위치 찾기와 CheckClear 서비스 응답 ----
    def _obstacle_ahead(self, pose):
        costmap = self._costmap
        if costmap is None or pose is None:
            return None
        grid, frame, _ = costmap
        tf = self._costmap_tf(frame)
        if tf is None:
            return None
        [(x, y)] = to_frame([pose[:2]], tf)
        found = nearest_ahead(grid, x, y, pose[2] + tf[2], self._look_m)
        if found is None:
            return None
        dx, dy = found[0] - tf[0], found[1] - tf[1]
        c, s = math.cos(-tf[2]), math.sin(-tf[2])
        return (c * dx - s * dy, s * dx + c * dy)

    def _on_check_clear(self, request, response):
        if self._nm is not None:
            response.answer = CLEAR
            return response
        costmap = self._costmap
        response.answer = UNKNOWN
        if costmap is not None:
            grid, frame, at = costmap
            tf = self._costmap_tf(frame)
            if tf is not None:
                [(x, y)] = to_frame([(request.x, request.y)], tf)
                response.answer = clear_answer(grid, x, y, float(request.r),
                                               age_s=time.monotonic() - at)
        return response

    # ---- 관리 명령 서비스: 락, 운영 모드, 충전 끝내기, 강제 입력 ----
    def _on_set_lock(self, request, response):
        with self._lock:
            stopped = not self._fsm.has_goal()
            reply = self._admin.set_lock(request.request_id, request.robot_id, request.locked,
                                         stopped, time.monotonic())
        return _answer(response, request.request_id, reply)

    def _on_set_mode(self, request, response):
        with self._lock:
            reply = self._admin.set_mode(request.request_id, request.mode, time.monotonic())
        return _answer(response, request.request_id, reply)

    def _on_charge_end(self, request, response):
        with self._lock:
            reply = self._admin.charge_end(request.request_id, request.robot_id,
                                           float(self._battery), time.monotonic())
        return _answer(response, request.request_id, reply)

    def _on_force(self, request, response):
        with self._lock:
            reply = self._admin.force(request.request_id, request.robot_id, request.kind,
                                      request.key, request.value, time.monotonic())
        return _answer(response, request.request_id, reply)

    # ---- 경로 점에 장애물이 있는지 검사 ----
    def _obstacle(self, points) -> bool:
        costmap = self._costmap
        if self._nm is not None or costmap is None or not points:
            return False
        grid, frame, _ = costmap
        if frame and frame != self._map_frame:
            tf = self._costmap_tf(frame)
            if tf is None:
                return False
            points = to_frame(points, tf)
        return obstacle_on(grid, points)

    # ---- 상태 기계 명령을 액션, 서비스, 토픽으로 실행 ----
    def _run(self, cmds) -> None:
        for cmd in cmds:
            if isinstance(cmd, SendPath):
                if not self._follow.send(cmd.seq, cmd.poses, cmd.final_goal, cmd.reverse,
                                         cmd.free_heading):
                    self.get_logger().warn("follow_path server is not available")
                    self._late.append((cmd.seq, "unavailable"))
                else:
                    self._watch.sent(cmd.seq)
            elif isinstance(cmd, CancelNav):
                self._watch.canceled(time.monotonic(), self._follow.cancel_all() or ())
            elif isinstance(cmd, BackUp):
                self.get_logger().info(
                    f"backup #{cmd.seq} {cmd.distance_m:.3f} m (self-recovery attempts "
                    f"{self._fsm.recovery_attempts_used})")
                if not self._backup.send(cmd.seq, cmd.distance_m, cmd.speed_mps,
                                         cmd.time_allowance_s):
                    self.get_logger().warn("backup server is not available")
                    self._late_backup.append((cmd.seq, "unavailable"))
            elif isinstance(cmd, CancelBackUp):
                self._backup.cancel_all()
            elif isinstance(cmd, SendNavGoal):
                if not self._goals.send(cmd.seq, cmd.pose):
                    self.get_logger().warn("navigate_to_pose server is not available")
                    self._late_goal.append(cmd.seq)
            elif isinstance(cmd, CancelNavGoal):
                self._goals.cancel_all()
            elif isinstance(cmd, ClearCostmap):
                self._clear_costmap()
            elif isinstance(cmd, LimitSpeed):
                msg = SpeedLimit(percentage=False, speed_limit=float(cmd.mps))
                msg.header.stamp = self.get_clock().now().to_msg()
                self._speed_pub.publish(msg)
            elif isinstance(cmd, Finish):
                self._servers.finish(cmd.goal_id, cmd.success, cmd.reason, cmd.last_done_seq_id)
                if not cmd.success:
                    self.get_logger().info(f"goal ended: {cmd.reason}")

    def _clear_costmap(self) -> None:
        if not self._clear.service_is_ready():
            self.get_logger().warn("clear costmap service is not available")
            return
        self._clear.call_async(ClearEntireCostmap.Request())

    # ---- 후진, NavigateToPose, FollowPath 결과 콜백 ----
    def _on_backup_result(self, seq: int, outcome: str, error_code: int,
                          travelled: float) -> None:
        reason = reason_of(outcome, error_code)
        self.get_logger().info(f"backup #{seq} {outcome} {reason or 'OK'} "
                               f"after {travelled:.3f} m")
        with self._lock:
            pose = self._pose()
            self._run(self._fsm.backup_result(seq, outcome, time.monotonic(),
                                              pose_here(pose), error_code))

    def _on_goal_feedback(self, seq: int, distance: float) -> None:
        with self._lock:
            self._fsm.nav_goal_feedback(seq, distance)

    def _on_goal_result(self, seq: int, outcome: str, lost: bool) -> None:
        with self._lock:
            pose = self._pose()
            episode = self._avoid
            if episode is not None and seq == episode['seq'] and episode['phase'] == 'cancel':
                self._fsm._goals.forget(seq)
                episode['phase'] = 'prepare' if outcome == 'canceled' else 'return_stop'
                if outcome != 'canceled':
                    episode['outcome'] = 'FAILED'
                    episode['future'] = self._drive_request('STOP')
                return
            self._run(self._fsm.nav_goal_result(seq, outcome, time.monotonic(),
                                                pose_here(pose), lost=lost))

    def _on_goal_cancel(self, seq: int) -> None:
        with self._lock:
            self._run(self._fsm.nav_goal_cancel_accepted(seq, time.monotonic()))

    def _on_follow_rejected(self, seq: int) -> None:
        with self._lock:
            self._watch.result(seq, "rejected", time.monotonic())
            self._late.append((seq, "rejected"))

    def _on_follow_accepted(self, seq: int) -> None:
        with self._lock:
            self._watch.accepted(seq, time.monotonic())

    def _on_follow_feedback(self, seq: int) -> None:
        with self._lock:
            self._watch.feedback(seq)

    # ---- 명령 유실 기록: WARN 로그와 detail 사유 코드 ----
    def _note_lost(self, kind: str, seq: int, now: float) -> None:
        self.get_logger().warn(lost_log(kind, seq))
        self._detail = (lost_detail(kind, seq), now + DETAIL_S)

    def _on_follow_result(self, seq: int, outcome: str, code: int, lost: bool) -> None:
        with self._lock:
            kind = self._watch.result(seq, outcome, time.monotonic(), lost)
            if kind:
                self._note_lost(kind, seq, time.monotonic())
            pose = self._pose()
            here = pose_here(pose)
            if lost:
                cmds = self._fsm.nav_lost(seq, time.monotonic(), here, self._obstacle)
            else:
                cmds = self._fsm.nav_result(seq, outcome, time.monotonic(), here,
                                            self._obstacle, code)
            self._run(cmds)

    def _on_follow_cancel(self, seq: int) -> None:
        with self._lock:
            self._run(self._fsm.nav_cancel_accepted(seq, time.monotonic()))

    # ---- Nav2 서버 준비: 둘 다 보이고 Nav2가 active가 되기 전에는 LOCALIZING으로 보고한다 ----
    # configure만 끝난 서버는 보여도 goal을 거절한다. 대역(동작 없음)은 물을 곳이 없다(_active None)
    def _note_nav_ready(self) -> None:
        if self._nav_ready:
            return
        if (self._follow.ready() and self._goals.ready()
                and (self._active is None or self._active.poll(time.monotonic()))):
            self._nav_ready = True
            self.get_logger().info("follow_path and navigate_to_pose servers are ready"
                                   " and Nav2 is active")
        self._fsm.set_nav_ready(self._nav_ready)

    # ---- 타이머 하나로 돌리기(lean_timers): 제어 뒤에 때가 된 상태 · 마커를 낸다 ----
    def _tick_all(self) -> None:
        self._tick()
        with self._lock:  # 박자가 겹쳐 불려도 한 번만 낸다
            now = time.monotonic()
            ready = [job for job in self._slow_jobs if job.due(now)]
        for job in ready:
            job.run()

    # ---- 제어 주기: 미뤄 둔 결과 처리 후 tick ----
    def _tick(self) -> None:
        with self._lock:
            if not self._alive:
                return
            pose = self._pose()
            here = pose_here(pose)
            now = time.monotonic()
            late, self._late = self._late, []
            for seq, outcome in late:
                self._run(self._fsm.nav_result(seq, outcome, now, here, self._obstacle))
            late_backup, self._late_backup = self._late_backup, []
            for seq, outcome in late_backup:
                self._run(self._fsm.backup_result(seq, outcome, now, here))
            late_goal, self._late_goal = self._late_goal, []
            for seq in late_goal:
                self._run(self._fsm.nav_goal_result(seq, "unavailable", now, here))
            self._note_nav_ready()
            lost, stale = self._watch.due(now)
            for seq in lost:
                self._note_lost(H2, seq, now)
            for seq in stale:
                cmds = self._fsm.follow_stale(seq, now, here, self._obstacle)
                again = [c.seq for c in cmds if isinstance(c, SendPath)]
                if again:
                    self.get_logger().warn(f"follow_path #{seq} got no feedback, resent as "
                                           f"#{again[-1]}")
                self._run(cmds)
            avoiding = self._avoid_step(now, here) if self._avoid_enabled else False
            if not avoiding:
                self._run(self._fsm.tick(now, here, self._speed, self._obstacle))
            if self._nm is not None:
                # heartbeat 끊김을 먼저 본 뒤에 끝난 대역 일을 알린다
                self._step_no_motion(now)
            if self._plan is not None:
                # nav_goal 구간이 끝났거나 바뀌면 빈 길을 한 번, 길이 그대로면 간격마다 다시 알린다
                self._send_plans(self._plan.on_tick(self._fsm.nav_goal_segment(),
                                                    time.monotonic()))
            self._log_state()

    # ---- 시작 자리 확인(G11): 재기는 잠금 밖, 결과 반영은 잠금 안 ----
    def _check_start(self) -> None:
        with self._lock:
            if not self._alive:
                return
            pose = self._pose() if self._nav_ready else None
            peers = list(self._peer_xy)
        out = self._start.step(time.monotonic(), pose_here(pose), peers)
        emit_logs(self.get_logger(), out)  # initialpose는 StartWatch가 이미 보냈다
        with self._lock:
            hold = self._start.check.hold
            self._fsm.set_start_hold(hold)
            self._start_note = self._start.check.note
            for item in out:
                if isinstance(item, Log) and item.text.startswith(START_RECOVERED):
                    self._detail = (item.text, time.monotonic() + DETAIL_S)
        if not hold:
            self._start_timer.cancel()

    # ---- 복구 상태 변화 로그 ----
    def _log_state(self) -> None:
        state = self._fsm.state()
        step = self._fsm.local_yield_step()
        if (state, step) != self._last_state and RECOVERING in (state, self._last_state[0]):
            self.get_logger().info(f"state {self._last_state[0]} -> {state} {step} "
                                   f"(self-recovery attempts used "
                                   f"{self._fsm.recovery_attempts_used})")
        self._last_state = (state, step)

    # ---- 주문 경로 마커와 RobotState 발행 ----
    def _publish_markers(self) -> None:
        with self._lock:
            self._fsm.recheck_horizon()
            base, horizon = self._fsm.order_view()
            pose = self._pose() if base or horizon else None
        start = (round(pose[0], 1), round(pose[1], 1)) if pose else None
        self._markers.publish(start, base, horizon)

    def _publish_state(self) -> None:
        with self._lock:
            state, goal = self._fsm.state(), self._fsm.current_goal()
            step = self._fsm.local_yield_step()
            pose = self._pose()
            admin = self._admin
            msg = RobotState(robot_id=self.robot_id, battery=float(self._battery), state=state,
                             current_goal=goal, obstacle_x=math.nan, obstacle_y=math.nan,
                             local_yield=step, boot_id=admin.boot_id, lock=admin.lock,
                             mode=admin.mode, forced=list(admin.forced),
                             last_request_id=admin.last_request_id)
            text, until = self._detail
            if time.monotonic() < until:
                msg.detail = text
            if self._start_note:
                msg.detail = self._start_note
            if self._avoid is not None:
                # 회피 노드에 바퀴를 넘긴 동안(정지 확인부터 NAV로 되돌릴 때까지) 관제에 알린다.
                # 관제는 RECOVERING 동안 정지 · 출발 감시를 멈추고, AVOIDING이면 회피 한도를 본다
                msg.state, msg.detail = RECOVERING, AVOIDING
        seen = self._obstacle_ahead(pose) if state == RobotState.STATE_BLOCKED else None
        if seen is not None:
            msg.obstacle_x, msg.obstacle_y = float(seen[0]), float(seen[1])
            msg.obstacle_kind = RobotState.OBSTACLE_UNKNOWN
        if pose is not None and state != RobotState.STATE_LOCALIZING:
            msg.pose = Pose2D(x=float(pose[0]), y=float(pose[1]), theta=float(pose[2]))
            msg.stamp = pose[3]
        else:
            msg.stamp = self.get_clock().now().to_msg()
        self._state_pub.publish(msg)


# ---- 빠른 박자에 얹어 도는 느린 일 ----
class SlowJob:
    """빠른 박자마다 due를 불러 period_s마다 한 번 참을 받는다. slack_s는 박자가 흔들려도 되는 폭."""

    def __init__(self, period_s: float, run, slack_s: float = 0.0):
        self._period, self._slack, self.run = period_s, slack_s, run
        self._next = None

    def due(self, now: float) -> bool:
        if self._next is None:
            self._next = now + self._period
            return False
        if now < self._next - self._slack:
            return False
        self._next += self._period
        if self._next <= now:  # 오래 멈췄으면 밀린 만큼 몰아서 하지 않는다
            self._next = now + self._period
        return True


# ---- 실체가 적은 보조 노드와 그 전용 실행기 스레드 ----
class SideNode:
    """주 노드는 실체가 많아 깨어날 때마다 wait set을 다시 만드는 비용이 크다.
    자주 깨우는 것을 이 노드로 옮겨 주 실행기를 덜 깨운다. 이름은 <주 노드>_<suffix>."""

    def __init__(self, owner: Node, suffix: str, cli_args=None):
        self.node = Node(
            f"{owner.get_name()}_{suffix}", namespace=owner.get_namespace(),
            context=owner.context, use_global_arguments=False, cli_args=cli_args,
            enable_rosout=False, start_parameter_services=False)
        self._executor = SingleThreadedExecutor(context=owner.context)
        self._executor.add_node(self.node)
        self._thread = threading.Thread(target=self._spin, daemon=True,
                                        name=f"{self.node.get_name()} (_spin)")

    def start(self) -> None:
        self._thread.start()

    def _spin(self) -> None:
        try:
            self._executor.spin()
        except ExternalShutdownException:
            pass
        except RCLError:
            # 신호로 context가 먼저 닫히면 wait set을 못 만든다: 종료 중이면 조용히 끝낸다
            if self.node.context.ok():
                raise

    def shutdown(self) -> None:
        self._executor.shutdown()
        if self._thread.ident is not None:
            self._thread.join(2.0)

    def destroy(self) -> None:
        self.shutdown()
        self.node.destroy_node()


# ---- 자주 오는 입력(TF, odom)을 받는 보조 노드 ----
class FrequentInputs:
    """가장 자주 오는 /tf, odom을 보조 노드가 받는다. plan이 있으면 따라가는 길(약 1 Hz)도.
    relay(토픽, 속도 콜백)를 주면 /tf, odom 대신 자세 중계 하나를 받아 같은 buffer에 넣는다."""

    def __init__(self, owner: Node, buffer: Buffer, odom_topic: str, on_odom, plan=None,
                 relay=None):
        # 주 노드가 쓰던 이름(이름공간, 다시 잇기 포함) 그대로 받는다
        tf_name = owner.resolve_topic_name("/tf")
        static_name = owner.resolve_topic_name("/tf_static")
        self._side = SideNode(owner, "inputs", cli_args=[
            "--ros-args", "-r", f"/tf:={tf_name}", "-r", f"/tf_static:={static_name}"])
        self.node = self._side.node
        self._listener = None
        if relay is not None:
            topic, on_twist = relay
            self._take_relay(owner.resolve_topic_name(topic), static_name, buffer, on_twist)
        else:
            self._listener = TransformListener(buffer, self.node)
            self.node.create_subscription(Odometry, owner.resolve_topic_name(odom_topic),
                                          on_odom, qos_profile_sensor_data)
        if plan is not None:
            # 이미 깨어 있는 작은 노드에 둔다: 주 노드 wait set에 실체를 더하지 않는다
            topic, on_plan = plan
            self.node.create_subscription(
                Path, owner.resolve_topic_name(topic), on_plan,
                QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE),
                event_callbacks=SubscriptionEventCallbacks(use_default_callbacks=False))
        self._side.start()

    def _take_relay(self, topic: str, static_name: str, buffer: Buffer, on_twist) -> None:
        from pode_pose_relay.msg import PoseRelay  # 이 패키지가 없어도 기본 모드는 돈다
        stamps = {}  # 변환마다 마지막으로 넣은 시각

        def on_relay(msg) -> None:
            for t in (msg.map_to_odom, msg.odom_to_base):
                # 시각이 같은 변환을 다시 넣으면 tf2가 매번 경고한다
                if stamps.get(t.child_frame_id) != t.header.stamp:
                    stamps[t.child_frame_id] = t.header.stamp
                    buffer.set_transform(t, "pose_relay")
            on_twist(msg.twist)

        def on_static(msg) -> None:
            for t in msg.transforms:
                buffer.set_transform_static(t, "tf_static")

        quiet = SubscriptionEventCallbacks(use_default_callbacks=False)
        self.node.create_subscription(
            PoseRelay, topic, on_relay,
            QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE), event_callbacks=quiet)
        # 고정 변환(라이다 자리)은 시작 자리 확인이 쓴다
        self.node.create_subscription(
            TFMessage, static_name, on_static,
            QoSProfile(depth=100, durability=DurabilityPolicy.TRANSIENT_LOCAL),
            event_callbacks=quiet)

    def destroy(self) -> None:
        self._side.shutdown()
        if self._listener is not None:
            self._listener.unregister()
        self._side.destroy()


# ---- 관리 명령 공통 응답 채우기 ----
def _answer(response, request_id: str, reply):
    response.accepted, response.reason = reply.accepted, reply.reason
    response.request_id, response.detail = request_id, reply.detail
    return response


# ---- 노드 실행 진입점 ----
def main(args=None):
    rclpy.init(args=args)
    node = PodeFsmNode()
    executor = MultiThreadedExecutor(num_threads=8)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    except Exception:
        if rclpy.ok():
            raise
    finally:
        node.stop()
        executor.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
