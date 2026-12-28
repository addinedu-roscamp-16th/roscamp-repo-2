# ---- Pode 상태 기계 ROS 노드 ----
from __future__ import annotations

import dataclasses
import math
import os
import sys
import threading
import time
import types
import uuid

import rclpy
from action_msgs.msg import GoalStatusArray
from fleet_interfaces.msg import EStop, MovePlan, RobotState, RobotStatusArray
from fleet_interfaces.srv import CheckClear, ForceInput, RobotCommand, SetLock, SetMode
from geometry_msgs.msg import Point32, Pose2D
from nav2_msgs.msg import SpeedLimit
from nav2_msgs.srv import ClearEntireCostmap
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from rclpy._rclpy_pybind11 import RCLError
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.clock import Clock, ClockType
from rclpy.event_handler import PublisherEventCallbacks, SubscriptionEventCallbacks
from rclpy.executors import (Executor, ExternalShutdownException, MultiThreadedExecutor,
                             SingleThreadedExecutor)
from rclpy.node import Node
from rclpy.qos import (
    DurabilityPolicy,
    QoSProfile,
    ReliabilityPolicy,
    qos_profile_sensor_data,
)
from rclpy.time import Time
from sensor_msgs.msg import BatteryState
from std_msgs.msg import Float32, Header
from std_srvs.srv import Empty, Trigger
from tf2_msgs.msg import TFMessage
from tf2_ros import Buffer, TransformException, TransformListener

from pode_fsm import vision_msg
from pode_fsm.admin import BOOT_MODE, AdminState
from pode_fsm.amcl_refresh import CALL_STALE_S, AmclRefresh, RefreshParams
from pode_fsm.backup import BackUp, CancelBackUp, reason_of
from pode_fsm.backup_ros import BackUpRunner
from pode_fsm.commands import CancelNav, ClearCostmap, LimitSpeed, SendPath
from pode_fsm.contract import default_contract_path, load_contract, to_ros_qos
from pode_fsm.costmap import INSCRIBED, Grid, obstacle_on, to_frame
from pode_fsm.follow_ros import FollowPathRunner
from pode_fsm.follow_watch import DETAIL_S, H2, FollowWatch, lost_detail, lost_log
from pode_fsm.geometry import pose_here, quaternion_yaw
from pode_fsm.hang import BeatFile, allow_dump, restart_note, take_ticket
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
from pode_fsm.nav_goal import CancelNavGoal, SendNavGoal
from pode_fsm.nav_goal_ros import NavGoalRunner
from pode_fsm.obstacle_report import CLEAR, UNKNOWN, clear_answer, nearest_ahead
from pode_fsm.order_fsm import OrderFsm
from pode_fsm.order_ros import OrderMaps, OrderMarkers
from pode_fsm.params_ros import declare_fsm_params, declare_person_params
from pode_fsm.plan_report import PlanParams, PlanReport, reduce_path
from pode_fsm.plan_retry import OwnCell, PlanStatus
from pode_fsm.results import RECOVERING, Finish
from pode_fsm.server_ros import GoalServers

# ---- 로봇을 움직이는 명령: 비상정지 중이면 보내기 직전에 버린다 ----
MOTION = (SendPath, SendNavGoal, BackUp)

# ---- 배터리 미상 값과 마커 발행 주기 ----
UNKNOWN_BATTERY = -1.0
MARKER_PERIOD_S = 0.5
START_CHECK_PERIOD_S = 0.5
STALE_POSE_LOG_S = 5.0  # 낡은 자세 경고 간격
RESTART_NOTE_SENDS = 20  # 교착으로 다시 뜬 글을, heartbeat를 받은 뒤(관제와 이어진 뒤) 싣는 횟수
ESTOP_CANCEL_PERIOD_S = 0.2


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
        # plan_fail_retry일 때만 듣는다: 금지 구역은 전역 코스트맵에만 있다
        declare("compute_path_action", "compute_path_to_pose")
        declare("global_costmap_topic", "global_costmap/costmap")
        declare("speed_limit_topic", "speed_limit")
        declare("battery_topic", "")
        declare("battery_type", "BatteryState")
        declare("state_rate_hz", 5.0)
        declare("control_rate_hz", 20.0)
        declare("pose_timeout_s", 1.0)
        # true면 자세가 낡았을 때 빈 자세 대신 마지막 자세를 그때 시각으로 보낸다(LOCALIZING은 그대로)
        declare("hold_last_pose", False)
        # true면 서 있는 동안 AMCL에 움직임 없는 갱신을 주기적으로 부른다(기본 끔, amcl_refresh.py)
        refresh_defaults = RefreshParams()
        declare("amcl_refresh", False)
        declare("amcl_refresh_period_s", refresh_defaults.period_s)
        declare("amcl_refresh_still_s", refresh_defaults.still_s)
        declare("amcl_refresh_service", "request_nomotion_update")
        declare("obstacle_look_m", 0.30)
        # 교착 감시(hang_watch)에 heartbeat 받은 때를 넘기는 로컬 파일. 비면 끔
        declare("beat_file", "")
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
        # 비상정지 확인(contract 1.10): 켜면 /safety/estop의 active=false를 받기 전까지 선다
        estop_required = bool(declare("estop_required", False).value)
        fsm_params, order_params = declare_fsm_params(self)
        person_params = declare_person_params(self)
        start_cfg = declare_loc_trust(self)
        if no_motion:
            # 바퀴가 없으니 로봇단 교착 처리(후진 양보 · 닿기 전 양보)는 끈다
            fsm_params = dataclasses.replace(fsm_params, local_yield=False,
                                             plan_fail_retry=False, early_yield=False)
            person_params = dataclasses.replace(person_params, enabled=False)
            start_cfg = None  # 라이다 · AMCL이 없어 시작 자리 확인도 끈다
        # ---- 파라미터 읽기와 상태 기계, 주문 지도, 마커 만들기 ----
        get = self.get_parameter
        self.robot_id = get("robot_id").value
        self._map_frame = get("map_frame").value
        self._base_frame = get("base_frame").value
        self._pose_timeout = float(get("pose_timeout_s").value)
        self._hold_pose = bool(get("hold_last_pose").value)
        # 동작 없음은 AMCL이 없어 끈다. 값이 틀리면 여기서 멈춘다(RefreshParams가 거절)
        self._refresh = (AmclRefresh(RefreshParams(
            period_s=float(get("amcl_refresh_period_s").value),
            still_s=float(get("amcl_refresh_still_s").value)))
            if get("amcl_refresh").value and not no_motion else None)
        self._refresh_lock = threading.Lock()
        self._refresh_cli = None  # 입력 보조 노드에 단다(odom을 받는 그 스레드에서 부른다)
        self._refresh_call, self._refresh_call_at = None, 0.0
        # 시작 자리 확인이 AMCL을 놓고 판정하는 동안은 부르지 않는다(_check_start가 푼다)
        self._refresh_gate = start_cfg is not None
        self._last_pose = None  # 마지막으로 얻은 (x, y, yaw, stamp)
        self._look_m = float(get("obstacle_look_m").value)
        self._nav_ids = (get("controller_id").value, get("goal_checker_id").value,
                         get("progress_checker_id").value)
        self._through_id = get("through_controller_id").value
        self._reverse_id = (get("reverse_controller_id").value,
                            get("reverse_goal_checker_id").value)
        group = ReentrantCallbackGroup()
        self._maps = OrderMaps(self, get("map_topic").value, get("keepout_mask_topic").value,
                               callback_group=group)
        self._admin = AdminState(self.robot_id, str(uuid.uuid4()), estop_required)
        self._fsm = OrderFsm(
            fsm_params, order_params,
            horizon_check=self._maps.check, robot_id=self.robot_id, person=person_params,
            take_nav_fail=self._admin.take_nav_fail)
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
        self._fsm.estop(self._admin.estopped, time.monotonic())
        self._estop_cancel_at = -math.inf
        self._faulted = False
        self._estop_left: list[tuple[object, set[int]]] = []  # 풀릴 때 취소가 확인되지 않은 goal
        # FollowPath 명령 유실 감지와 RobotState.detail 사유 코드(문구, 끝 시각)
        self._watch = FollowWatch(fsm_params.follow_lost_detect_s, fsm_params.follow_watch_s)
        self._detail = ("", -math.inf)
        self._start_note = ""  # 시작 자리 의심 중 detail에 계속 싣는 글
        self._peer_xy: list[tuple[float, float]] = []
        # 교착 감시용 heartbeat 기록. 교착으로 다시 떴으면 detail로 관제에 알린다
        beat_file = str(get("beat_file").value)
        self._beat_file = BeatFile(beat_file) if beat_file else None
        if beat_file:
            allow_dump(os.getppid())
        ticket = take_ticket(beat_file) if beat_file else None
        self._restart_note = restart_note(ticket) if ticket is not None else ""
        self._restart_sends = RESTART_NOTE_SENDS
        if self._restart_note:
            self.get_logger().warn(self._restart_note)
            if start_cfg is not None:  # 길 위에서 다시 떴으니 AMCL을 주차 자리로 옮기지 않는다
                start_cfg["recover"] = False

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
        self._vision_link = person_params.enabled
        # 사람 앞 기다리기와 닿기 전 양보는 Nav2 길 위의 상대를 본다
        self._nav_path_wanted = self._vision_link or fsm_params.early_yield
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
        # 비전 연결도 쓴다: 사람이 Nav2 길 위에 있는지 본다
        plan_input = ((get("move_plan_source_topic").value, self._on_plan)
                      if self._plan is not None or self._nav_path_wanted else None)
        self.create_subscription(Header, contract.name("heartbeat"), self._on_heartbeat,
                                 to_ros_qos(contract.qos("heartbeat")), callback_group=group)
        self.create_subscription(RobotStatusArray, contract.name("robots"), self._on_fleet_robots,
                                 to_ros_qos(contract.qos("robots")), callback_group=group)
        if estop_required:
            self.create_subscription(EStop, contract.name("estop"), self._on_estop,
                                     to_ros_qos(contract.qos("estop")), callback_group=group)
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
        self._plan_retry = fsm_params.plan_fail_retry
        self._nm: NoMotion | None = None
        self._actions: SideNode | None = None
        self._active: ActiveCheck | None = None
        if no_motion:
            self._start_no_motion()
        else:
            self._start_runners(group)
        if self._vision_link:
            self._watch_vision(person_params)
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
                                    locked=lambda: self._admin.lock,
                                    estopped=lambda: self._admin.estopped,
                                    no_mode=lambda: self._admin.mode == BOOT_MODE)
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
        refresh_name = self.resolve_service_name(get("amcl_refresh_service").value)
        self._inputs = FrequentInputs(
            self, self._tf, get("odom_topic").value, self._on_odom, plan_input,
            (relay, self._on_twist) if relay else None,
            setup=(lambda node: setattr(self, "_refresh_cli", node.create_client(Empty, refresh_name)))
            if self._refresh is not None else None)
        if self._refresh is not None:
            p = self._refresh.params
            self.get_logger().info(f"amcl refresh on: {refresh_name} every {p.period_s:.1f} s"
                                   f" after {p.still_s:.1f} s standing")
        if self._actions is not None:
            self._actions.start()
        mode =" (NO MOTION: goals succeed after a wait, nothing drives)" if no_motion else ""
        self.get_logger().info(f"pode_fsm for {self.robot_id} ready{mode},"
                               f" estop_required={str(estop_required).lower()}")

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
        if self._plan_retry:
            self._watch_planner(side, name("compute_path_action"), name("global_costmap_topic"))
        # 서비스라 create_client가 이름을 푼다(토픽 전용 remap은 따르지 않는다)
        self._active = ActiveCheck(self.create_client(Trigger, get("nav_active_service").value,
                                                      callback_group=group), Trigger.Request())

    # ---- 길 만들기 실패 재시도: planner 액션 상태와 전역 코스트맵을 보조 노드로 듣는다 ----
    def _watch_planner(self, side, action: str, costmap: str) -> None:
        self._plan_status, self._own_cell = PlanStatus(), OwnCell(INSCRIBED)
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        quiet = SubscriptionEventCallbacks(use_default_callbacks=False)
        side.create_subscription(GoalStatusArray, f"{action}/_action/status",
                                 self._on_planner_status, latched, event_callbacks=quiet)
        side.create_subscription(OccupancyGrid, costmap, self._on_global_costmap, latched,
                                 event_callbacks=quiet)

    # ---- 비전 연결: 팀 검출을 보조 노드로 듣는다(vision_msgs는 켰을 때만 import) ----
    def _watch_vision(self, params) -> None:
        from vision_msgs.msg import Detection3DArray
        topic = self.resolve_topic_name(self.get_parameter("vision_topic").value)
        self._score_min = params.score_min
        self._actions.node.create_subscription(
            Detection3DArray, topic, self._on_vision,
            QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE),
            event_callbacks=SubscriptionEventCallbacks(use_default_callbacks=False))
        self.get_logger().info(f"vision link: waits for a person or a robot seen on {topic}")

    def _on_vision(self, msg) -> None:
        if msg.header.frame_id != self._base_frame:
            self.get_logger().warn(f"vision: frame '{msg.header.frame_id}' is not "
                                   f"{self._base_frame}", throttle_duration_sec=5.0)
            return
        items = vision_msg.read(msg, self._score_min)
        if items is None:
            return  # 카메라 · 스캔 끊김: 검출이 온 것으로 치지 않는다
        with self._lock:
            # 자리는 최신 스캔에서 나오고 header.stamp는 영상 시각이라, 지금 자세로 옮긴다
            pose = self._pose()
            if pose is not None and self._alive:
                self._fsm.see(time.monotonic(), vision_msg.to_map(items, pose))

    def _on_planner_status(self, msg: GoalStatusArray) -> None:
        results = self._plan_status.read(
            (bytes(s.goal_info.goal_id.uuid),
             (s.goal_info.stamp.sec, s.goal_info.stamp.nanosec), s.status)
            for s in msg.status_list)
        with self._lock:
            if not results or not self._alive:
                return
            now, here = time.monotonic(), pose_here(self._pose())
            own = self._own_cell.blocked(now, here)
            for ok in results:
                before = self._fsm.local_yield_step()
                self._run(self._fsm.plan_result(ok, now, here, own))
                step = self._fsm.local_yield_step()
                if not ok and step != before:
                    self.get_logger().warn(f"no path, retry step '{step or 'give up'}' "
                                           f"(own cell blocked: {own})")

    def _on_global_costmap(self, msg: OccupancyGrid) -> None:
        pose = self._pose()
        if pose is None or msg.header.frame_id != self._map_frame:
            return
        cost = _grid_of(msg).cost_at(pose[0], pose[1])
        with self._lock:
            self._own_cell.see(time.monotonic(), pose, cost)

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
            now = time.monotonic()
            self._fsm.heartbeat(now)
            if self._beat_file is not None:
                self._beat_file.mark(now)

    # ---- 비상정지: tick을 기다리지 않고 그 자리에서 멈춘다 ----
    def _on_estop(self, msg: EStop) -> None:
        with self._lock:
            forced = dict(self._admin.forced_values)
            if not self._admin.set_estop(msg.active):
                return
            now = time.monotonic()
            self._run(self._fsm.estop(msg.active, now))
            self._show_fault(now)
            self._estop_cancel_at = now
            self._estop_left = self._open_goals()
        if msg.active:
            cleared = f", forced values cleared: {forced}" if forced else ""
            self.get_logger().warn(f"ESTOP on (source {msg.source}){cleared}")
        else:
            self.get_logger().info(f"ESTOP released (source {msg.source})")

    # ---- 강제 ERROR: 켜지면 ERROR를 먼저 알리고 하던 목표를 끝낸다(관제가 격리부터 하게) ----
    def _show_fault(self, now: float) -> None:
        on = self._admin.error is not None
        cmds = self._fsm.fault(on, now)
        if on != self._faulted:
            self._faulted = on
            self._estop_cancel_at = now
            self._estop_left = self._open_goals()
            if on:
                self.get_logger().warn(f"forced ERROR: {self._admin.error}")
                self._publish_state()
            else:
                self.get_logger().info("forced ERROR cleared")
        self._run(cmds)

    def _runners(self) -> tuple:
        return self._follow, self._goals, self._backup

    def _held(self) -> bool:
        return self._admin.estopped or self._admin.error is not None

    def _open_goals(self) -> list[tuple[object, set[int]]]:
        return [] if self._held() else [
            (runner, left) for runner in self._runners() if (left := runner.open_seqs())]

    # ---- 비상정지나 강제 ERROR 전 Nav2 goal: 앞 취소가 닿지 않았을 수 있어 확인될 때까지(풀린 뒤에도) 다시 취소 ----
    def _cancel_again(self, now: float) -> None:
        if now - self._estop_cancel_at < ESTOP_CANCEL_PERIOD_S:
            return
        if self._held():
            self._estop_cancel_at = now
            for runner in self._runners():
                runner.cancel_all()
        elif self._estop_left:
            self._estop_cancel_at = now
            self._estop_left = [(runner, left) for runner, seqs in self._estop_left
                                if (left := runner.cancel_only(seqs))]

    def _on_fleet_robots(self, msg: RobotStatusArray) -> None:
        peers = peers_from(msg.robots)
        with self._lock:
            self._fsm.see_peers(time.monotonic(), peers)
            self._peer_xy = [(p.x, p.y) for p in peers if p.name != self.robot_id]

    def _on_odom(self, msg: Odometry) -> None:
        self._on_twist(msg.twist.twist)

    def _on_twist(self, t) -> None:
        self._speed = speed = (math.hypot(t.linear.x, t.linear.y), t.angular.z)
        if self._refresh is not None:
            self._refresh_amcl(time.monotonic(), speed)

    # ---- 따라가는 길: 줄이기는 잠금 밖, 구간 확인과 보낼지 판단은 잠금 안 ----
    def _on_plan(self, msg: Path) -> None:
        if msg.header.frame_id and msg.header.frame_id != self._map_frame:
            return
        with self._lock:
            segment = self._fsm.nav_goal_segment() if self._plan is not None else None
        if segment is None and not self._nav_path_wanted:
            return
        raw = [(s.pose.position.x, s.pose.position.y) for s in msg.poses]
        if self._nav_path_wanted:
            with self._lock:
                self._fsm.nav_path(raw)
            if segment is None:
                return
        points = reduce_path(raw, self._plan.p.tolerance_m, self._plan.p.max_points)
        with self._lock:
            # 줄이는 사이 구간이 바뀌었으면 앞 구간의 길이다
            if self._fsm.nav_goal_segment() == segment:
                self._send_plans(self._plan.on_path(segment, points, time.monotonic(),
                                                    self._fsm.nav_goal_target()))

    def _send_plans(self, sends) -> None:
        for s in sends:
            self._plan_pub.publish(MovePlan(
                robot_id=self.robot_id, order_id=s.order_id, seq_id=s.seq_id,
                points=[Point32(x=float(x), y=float(y)) for x, y in s.points],
                stamp=self.get_clock().now().to_msg()))

    def _on_costmap(self, msg: OccupancyGrid) -> None:
        self._costmap = (_grid_of(msg), msg.header.frame_id, time.monotonic())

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

    # ---- 마지막 자세 기억과 낡은 자세 경고(잠금을 쥐고 부른다) ----
    # 제어 박자가 LOCALIZING을 풀기 전에 부르므로, LOCALIZING이 아니면 기억한 자세가 늘 있다
    def _note_pose(self, pose) -> None:
        if pose is not None:
            self._last_pose = pose
        elif self._last_pose is not None:
            age = (self.get_clock().now() - Time.from_msg(self._last_pose[3])).nanoseconds * 1e-9
            self.get_logger().warn(f"stale pose: last one is {age:.2f} s old",
                                   throttle_duration_sec=STALE_POSE_LOG_S)

    def _pose_to_send(self, pose, state: str):
        """RobotState에 실을 자세. None이면 비운다."""
        if state == RobotState.STATE_LOCALIZING:
            return None
        if pose is None:
            held = self._last_pose if self._hold_pose else None
            self.get_logger().warn(
                f"stale pose in state {state}: sent {'an empty' if held is None else 'the last'}"
                " pose", throttle_duration_sec=STALE_POSE_LOG_S)
            return held
        return pose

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
            self._show_fault(time.monotonic())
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
            self._show_fault(time.monotonic())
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
            if isinstance(cmd, MOTION) and self._admin.estopped:
                self.get_logger().warn(f"{type(cmd).__name__} dropped: ESTOP")
            elif isinstance(cmd, SendPath):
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
            self._note_pose(pose)
            here = pose_here(pose)
            now = time.monotonic()
            self._cancel_again(now)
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
            self._run(self._fsm.tick(now, here, self._speed, self._obstacle))
            for text in self._fsm.take_person_logs() + self._fsm.take_peer_logs():
                self.get_logger().info(text)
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
        self._refresh_gate = hold
        if not hold:
            self._start_timer.cancel()

    # ---- 서 있는 동안 AMCL 다시 맞추기(amcl_refresh): odom을 받는 입력 스레드에서, 주 실행기를 깨우지 않는다 ----
    def _refresh_amcl(self, now: float, speed) -> None:
        with self._refresh_lock:
            self._refresh.see(now, *speed)
            if self._refresh_gate or not self._alive or not self._refresh.due(now):
                return
            cli = self._refresh_cli
            busy = self._refresh_call is not None and not self._refresh_call.done()
            if busy and now - self._refresh_call_at > CALL_STALE_S:
                cli.remove_pending_request(self._refresh_call)  # 답이 사라진 요청(AMCL이 다시 뜸)은 버린다
                busy = False
            if busy or cli is None or not cli.service_is_ready():
                self._refresh.mark(now, called=False)  # 앞 요청이 안 끝났거나 AMCL이 없다: 쌓지 않고 다음 주기에
                return
            self._refresh.mark(now)
            self._refresh_call, self._refresh_call_at = cli.call_async(Empty.Request()), now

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
            person = self._fsm.person_obstacle()
            pose = self._pose()
            self._note_pose(pose)
            sent = self._pose_to_send(pose, state)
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
            if self._restart_note:
                msg.detail = self._restart_note
            if state == RobotState.STATE_ERROR:
                msg.detail = f"FORCED {admin.error}"
            if state == RobotState.STATE_ESTOP and not self._fsm.located():
                # 상태 칸은 ESTOP이 차지하므로 자세를 믿지 못함은 detail로 알린다
                sent, msg.detail = None, RobotState.STATE_LOCALIZING
            if (self._restart_note and msg.detail == self._restart_note
                    and self._beat_file.fresh(time.monotonic())):
                self._restart_sends -= 1
                if self._restart_sends <= 0:
                    self._restart_note = ""
        seen = self._obstacle_ahead(pose) if state == RobotState.STATE_BLOCKED else None
        if person is not None and state == RobotState.STATE_BLOCKED:
            seen, kind = person[:2], person[2]
        elif seen is not None:
            with self._lock:
                kind = self._fsm.seen_kind(time.monotonic(), seen)
        if seen is not None:
            msg.obstacle_x, msg.obstacle_y = float(seen[0]), float(seen[1])
            msg.obstacle_kind = kind  # 검출이 없거나 끊기면 unknown
        if sent is not None:
            msg.pose = Pose2D(x=float(sent[0]), y=float(sent[1]), theta=float(sent[2]))
            msg.stamp = sent[3]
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


# ---- 단일 스레드 실행기의 깨우개: 콜백을 돌린 handler가 스핀 스레드에서 당긴 것만 건너뛴다 ----
def _handler_code():
    """rclpy Executor._make_handler 안의 handler 함수 코드. 못 찾으면 None(그때는 아무것도 건너뛰지 않는다)."""
    make = getattr(Executor, "_make_handler", None)
    for const in getattr(getattr(make, "__code__", None), "co_consts", ()):
        if isinstance(const, types.CodeType) and const.co_name == "handler":
            return const
    return None


class SelfWakeSkip:
    """rclpy 실행기는 콜백 하나를 돌릴 때마다 handler 안에서 자기 깨우개를 두 번 당겨, 다음 wait가 빈 채로
    바로 끝나고 wait set을 한 번 더 짠다. 단일 스레드 실행기에서는 handler가 끝난 뒤 wait set을 늘 새로 짜므로
    이 두 번은 필요 없어, 스핀 스레드의 handler가 당긴 것만 건너뛴다. 일 만들기(create_task) · 노드 추가 ·
    종료처럼 handler 밖에서 당긴 것과 다른 스레드가 당긴 것은 그대로 넘긴다(이번 wait 전에 꺼내지 못한 일이
    있을 수 있다). skip이 None이면 아무것도 건너뛰지 않는다."""

    def __init__(self, guard, skip=None):
        self._guard = guard
        self._skip = skip  # 건너뛸 호출자의 코드(rclpy handler)
        self.spin_ident = None  # 스핀 스레드가 시작할 때 적는다

    def trigger(self) -> None:
        if (self._skip is not None and threading.get_ident() == self.spin_ident
                and sys._getframe(1).f_code is self._skip):
            return
        self._guard.trigger()

    def __getattr__(self, name):
        return getattr(self._guard, name)


_HANDLER_CODE = _handler_code()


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
        # 콜백마다 실행기가 빈 wait set을 한 번 더 짜지 않게 한다(SelfWakeSkip).
        # rclpy의 비공개 속성이라, 없는 판이면 감싸지 않고 원래대로 돈다
        guard = getattr(self._executor, "_guard", None)
        self._wake = SelfWakeSkip(guard, _HANDLER_CODE) if guard is not None else None
        if self._wake is not None:
            self._executor._guard = self._wake
        self._thread = threading.Thread(target=self._spin, daemon=True,
                                        name=f"{self.node.get_name()} (_spin)")

    def start(self) -> None:
        self._thread.start()

    def _spin(self) -> None:
        if self._wake is not None:
            self._wake.spin_ident = threading.get_ident()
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
                 relay=None, setup=None):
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
        if setup is not None:  # 스레드를 띄우기 전에 더 달 것(예: amcl_refresh의 서비스 클라이언트)
            setup(self.node)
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


# ---- OccupancyGrid를 비용 조회용 격자로 ----
def _grid_of(msg: OccupancyGrid) -> Grid:
    o = msg.info.origin
    return Grid(msg.info.resolution, o.position.x, o.position.y,
                quaternion_yaw(o.orientation.x, o.orientation.y, o.orientation.z,
                               o.orientation.w),
                msg.info.width, msg.info.height, msg.data)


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
