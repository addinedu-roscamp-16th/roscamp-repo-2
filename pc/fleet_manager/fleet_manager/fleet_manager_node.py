# ---- fleet_core의 FleetManager를 ROS 노드로 감싼다 ----
from __future__ import annotations

import argparse
import math
import threading
import time
import uuid
from collections import deque
from functools import partial, wraps

import rclpy
from ament_index_python.packages import get_package_share_directory
from fleet_core.common.comm_log import CommLog
from fleet_core.common.commands import (
    CANCELED,
    GATE_ESTOP,
    GATE_MODE_SWITCH,
    GATE_RECOVERY,
    HELD,
    NO_ANSWER,
    RESULT_ESTOP,
    RESUME_SET_PAUSE_OFF,
    CancelCmd,
    CheckClearCmd,
    DockCmd,
    EventOut,
    FillCmd,
    MoveCmd,
    MoveOrderCmd,
    PaceCmd,
    ReportOrderCmd,
    ReportTripCmd,
    RetreatCmd,
    StandCancelCmd,
    StandCmd,
    SwapCmd,
)
from fleet_core.common.contract import load_contract, to_ros_qos
from fleet_core.common.params import REPORT_REPLY_LIMIT_S, load_params, timing_warnings
from fleet_core.fleet_map import FILL
from fleet_core.manager import SWITCH_WAIT_REPORTS, FleetManager
from fleet_core.traffic.site import load_site
from fleet_interfaces.action import Dock, FillBasket, MoveTo, Retreat, StandBox, SwapBasket
from fleet_interfaces.msg import (
    ArmState,
    AssignmentArray,
    CentralState,
    EStop,
    FleetEvent,
    MovePlan,
    OrderBoard,
    RobotState,
    RobotStatusArray,
    SystemMode,
    ZoneStateArray,
)
from fleet_interfaces.srv import (
    CheckClear,
    ConfirmClear,
    ForceInput,
    Hello,
    ListOpenTrips,
    Reinstate,
    ReportCommand,
    ReportEvent,
    ReportOrder,
    ReportTrip,
    RobotCommand,
    SetLock,
    SetMode,
    SetPause,
    TripCommand,
)
from nav_msgs.msg import OccupancyGrid
from rcl_interfaces.msg import ParameterDescriptor
from rclpy.action import ActionClient
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.clock import Clock, ClockType
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy.utilities import remove_ros_args
from std_msgs.msg import Header

from fleet_manager import adapters
from fleet_manager.admin import (
    AdminCommands,
    Codes,
    Facts,
    Reply,
    Targets,
    judge_set_lock,
    judge_target,
    judge_test_only,
)
from fleet_manager.estop_block import EStopBlock, release_checks
from fleet_manager.goal_tracker import GoalTracker
from fleet_manager.inbox import Inbox
from fleet_manager.mode_switch import MODE_SWITCHED, ModeSwitch
from fleet_manager.mode_sync import RECONNECT_GAP_S, ModeSync
from fleet_manager.open_trips import ListCaller, Recovered, outside_rest_spot
from fleet_manager.order_goals import apply_overrides
from fleet_manager.report_queue import (
    COMM_NAMES,
    COMMAND,
    EVENT,
    HELLO,
    LATE_REPORT,
    NOT_READY,
    ORDER,
    TRIP,
    CommandReport,
    EventReport,
    ReportQueue,
    Send,
    comm_ref,
)
from fleet_manager.robot_calls import (
    ACCEPTED,
    REJECTED,
    TIMEOUT,
    UNCONFIRMED,
    CallParams,
    RobotCalls,
)

SLOW_TICK_WARN_S = 5.0  # 느린 틱 경고 사이 최소 간격
GATE_MODE = "mode"  # 배정을 닫는 이유: /system/mode를 아직 못 받음 (RQ-F2)
# 배정을 닫는 이유 GATE_MODE_SWITCH("mode_switch", 코어와 같은 이름): 시스템 모드가 바뀌어 주문 코어를
# 리셋하고 새 epoch로 열린 운반 건을 다시 받는 중 (C-01 ⑤ RQ-F7). 되살리기 입력이 들어간 뒤 지운다
MODE_WAIT_LOG_S = 5.0  # 모드를 받기 전 MODE_WAIT 로그 간격
ESTOP_WAIT_LOG_S = 5.0  # /safety/estop 값을 받기 전 ESTOP_WAIT 로그 간격
# 전환 시작 때 같은 묶음에서 막 생긴 주문 보고만 남았으면 이만큼은 경고 없이 기다린다(TT-120 검토 4-3(c))
SWITCH_REPORT_GRACE_S = 5.0
# 배정을 닫는 또 하나의 이유 GATE_RECOVERY("recovery", 코어와 같은 이름): 켜진 뒤 열린 운반 건을
# 아직 못 되살림 (RQ-F1). 이때 관리자 버튼은 주문 코어가 NOT_READY로 거절한다(Q-17)
RECOVERY_WAIT_LOG_S = 5.0  # 복구 중 RECOVERY_WAIT 로그 간격
MODE_SETTLE_S = 2.0  # 모드를 받은 뒤 Pode가 모두 맞추길 기다리는 한도. 지나면 배정을 연다 (RQ-F2)
DOCK_SERVER_CHECK_S = 2.0  # 로봇마다 Dock 서버가 하나인지 보는 간격 (S7-5)
# 겹침이 이만큼 이어져야 알린다. 꺼진 노드가 DDS 그래프에 남는 시간(Fast DDS 기본 lease 20 s)보다 길게
DOCK_SERVER_DUP_S = 30.0
COMMAND_REPORTS_KEPT = 100  # 최근 관리 명령 결과를 기억하는 수(시험 · 확인용). 브리지 송신은 보고 대기열이 맡음
POD_MOVING = (RobotState.STATE_MOVING, RobotState.STATE_DOCKING, RobotState.STATE_RECOVERING)
ARM_STOPPED = (ArmState.STATE_IDLE, ArmState.STATE_PAUSED, ArmState.STATE_ERROR)
# 통신 기록 줄에 적는 응답 한도(ms)
_COMM_LIMIT_MS = int(REPORT_REPLY_LIMIT_S * 1000)

# RL 운영(stand_enabled): arm_ship 락은 세우기 노드의 /arm_ship/stand_state로 본다(A-12).
# 이 한도보다 오래된 stand_state는 없는 것으로 본다(IR-34: 0.2 s 주기, 1.5 s 넘으면 오래됨)
STAND_STALE_S = 1.5

TRIP_COMMANDS = ("resume_fill", "force_ship", "force_partial", "return_to_shelf", "resume_held",
                 "requeue_trip", "abort_trip")
# 보고 종류마다 요청 만들기 (payload: HELLO는 boot_id, TRIP은 TripReport, ORDER는 ReportOrderCmd,
# COMMAND는 CommandReport, EVENT는 EventReport). 받는 쪽: HELLO · TRIP · COMMAND · EVENT는 브리지,
# ORDER는 central.
# COMMAND(관리 명령 결과, 로드맵 #7)는 report_command()가 넣은 그대로 보낸다. request_id · stamp를
# 대기열이 새로 만들지 않으므로 다시 보내도 같은 요청이다.
_REQUEST = {
    HELLO: adapters.hello_request,
    TRIP: adapters.report_trip_request,
    ORDER: adapters.report_request,
    COMMAND: adapters.report_command_request,
    EVENT: adapters.report_event_request,
}
# 토픽 말고 ReportEvent로도 브리지에 보내는 사건 등급 (IR-12, 통신 규칙 토픽 표 "WARN 이상", C-09a).
# 어느 것을 관리자 알림으로 띄울지는 브리지가 코드로 고른다
EVENT_REPORT_LEVELS = ("WARN", "ERROR")
# INFO지만 ReportEvent로도 보내는 사건. MODE_SWITCHED는 브리지 모드 전환 절차(C-15)가 끝을 판정하는 근거라
# 받을 때까지 다시 보내야 한다. /central/events는 기록용이라(명세 3.5, IR-11 · IR-55) 그 판정에 쓰지 않는다
# (사용자 결정 2026-12-11). 브리지는 알림 줄을 만들지 않고 받는다
EVENT_REPORT_CODES = (MODE_SWITCHED,)
# 복구가 막혀 배정이 닫힌 채 남을 때 한 번 내는 사건 (ERROR, 관리자 알림. 사용자 결정 2026-12-11, contract 1.9).
# 기다리는 동안의 RECOVERY_WAIT 로그는 알림으로 내지 않지만(알림 홍수), 사람이 손대야 풀리는 막힘은 알린다
RECOVERY_BLOCKED = "RECOVERY_BLOCKED"
# 비상정지 막음 중 보내지 않는 goal (로봇 이동 · 도킹 · 물러나기, 팔 담기 · 교환, RL 세우기)
GOAL_COMMANDS = (MoveCmd, MoveOrderCmd, DockCmd, RetreatCmd, FillCmd, SwapCmd, StandCmd)


def _core_callback(method):
    """코어 그룹 콜백 표시: 지금 코어를 쥔 스레드를 남긴다 (코어는 이 스레드에서만 바뀐다)."""
    @wraps(method)
    def run(self, *args):
        self._core_thread = threading.get_ident()
        try:
            return method(self, *args)
        finally:
            self._core_thread = None
    return run


# ---- FleetManagerNode 생성과 인터페이스 설정 ----
class FleetManagerNode(Node):
    def __init__(self, record=None):
        super().__init__("fleet_manager")
        self.declare_parameter("robots", ["pode1", "pode2", "pode3"])
        self.declare_parameter("contract_file", "")
        self.declare_parameter("map_file", "")
        self.declare_parameter("params_file", "")
        self.declare_parameter("tick_hz", 10.0)
        self.declare_parameter("robots_hz", 5.0)  # 팀 명세 F-11: /fleet/robots 5 Hz 안팎
        self.declare_parameter("cleaners", "")  # 청소 로봇 이름(띄어 쓰거나 쉼표). 비면 모두 운반
        # 관리 명령 (W-30 · W-31, Q-09 잠정 값)
        self.declare_parameter("admin_cache_size", 256)
        self.declare_parameter("admin_cache_s", 600.0)
        self.declare_parameter("robot_call_try_s", CallParams.try_s)
        self.declare_parameter("robot_call_gap_s", CallParams.gap_s)
        self.declare_parameter("robot_call_tries", CallParams.tries)
        self.declare_parameter("robot_call_confirm_s", CallParams.confirm_s)
        self.declare_parameter("robot_call_max_in_flight", CallParams.max_in_flight)
        unset = ParameterDescriptor(dynamic_typing=True)
        self.declare_parameter("use_order_model", None, unset)
        self.declare_parameter("lookahead_s", None, unset)
        robots = list(self.get_parameter("robots").value)
        robots_hz = self.get_parameter("robots_hz").value
        if not (math.isfinite(robots_hz) and robots_hz > 0.0):
            raise ValueError(f"robots_hz must be > 0, got {robots_hz!r}")

        contract_file = self.get_parameter("contract_file").value or (
            get_package_share_directory("fleet_interfaces") + "/contract.yaml")
        self.contract = load_contract(contract_file)
        self.site = load_site(self.get_parameter("map_file").value or None)
        params = apply_overrides(
            load_params(self.get_parameter("params_file").value or None),
            self.get_parameter("use_order_model").value,
            self.get_parameter("lookahead_s").value)
        for text in timing_warnings(params):
            self.get_logger().warning(text)
        cleaners = str(self.get_parameter("cleaners").value).replace(",", " ").split()
        self._cleaners = list(cleaners)
        self.core = FleetManager(self.site, params, robots, self._now, cleaners)
        self._record_file = None
        if record:
            self.core.check_recordable()
            self._record_file = open(record, "w", buffering=1, encoding="utf-8")
            self.core.record_to(lambda line: self._record_file.write(line + "\n"))

        self._goals = GoalTracker()
        # 보고: Hello 뒤 ReportTrip, 끝 상태 · HELD는 브리지가 받은 뒤 ReportOrder
        self._fleet_boot_id = str(uuid.uuid4())
        # 통신 기록(TT-103): 보고 다섯 종류의 보냄 · 답 · 버림을 파일에 남긴다. 모드는 시스템 모드
        self._comm = CommLog(self, mode=lambda: self._mode_sync.system_mode or "UNKNOWN")
        self._reports = ReportQueue(self._fleet_boot_id, params.report_retry_s,
                                    params.report_retry_max_s, REPORT_REPLY_LIMIT_S,
                                    params.report_max_in_flight)
        self._pending = {}  # 요청 번호 → (종류, 답을 기다리는 future)
        # 재시작 복구(C-01 RQ-F1): Hello로 epoch를 받고 주문판이 오면 열린 운반 건 목록을 부른다.
        # 보고 대기열과 따로 센다(동시 한도 · 재시도가 보고를 막지 않게). 자동 Hello는 하지 않는다(F-11)
        self._open_trips = ListCaller(params.report_retry_s, params.report_retry_max_s,
                                      REPORT_REPLY_LIMIT_S)
        self._list_pending = None  # (ListAsk, future): 답을 기다리는 목록 요청
        self._recovery_found = None  # (Recovered, epoch): 받은 목록을 들고 첫 위치를 기다림 (Ruling F12)
        self._recovery_rejected = False  # 주문 코어가 되살리기를 거절해 배정을 닫아 둠 (Ruling F11)
        self._recovery_blocked_sent = False  # 이번 복구에서 RECOVERY_BLOCKED를 이미 냈나 (복구 한 번에 한 번)
        self._recovery_wait_logged_at: float | None = None
        self._recovery_wait_kind = ""
        self._first_pose: dict[str, tuple[float, float]] = {}  # 운반 Pode마다 첫 비 LOCALIZING 위치 (F-18)
        self._not_ready_logged = set()  # central가 NOT_READY로 답한 ReportOrder의 order_id (INFO는 처음 한 번만)
        self._reached = set()
        self._dock_dupes: dict[str, float] = {}  # Dock 서버가 둘 이상으로 보이기 시작한 시각
        self._dock_told: set[str] = set()  # 그 겹침을 이미 알린 로봇
        self._dock_checked_at: float | None = None
        self._last_zones = None
        self._last_assignments = None
        self._pode_states = {}
        self._pode_heard: dict[str, float] = {}  # 로봇 상태를 마지막으로 받은 시각 (비상정지 해제 판정)
        self._lost_notes: dict[str, str] = {}
        self._replaced: dict = {}
        self._arm_states = {}
        self._stand_arms = frozenset()  # stand_state로 락을 보는 팔 (일반 운영은 비어 있음)
        self._stand_unsynced = set()  # 켜진 뒤 아직 stand_state로 풀림 표시를 맞추지 않은 팔
        self._stand_warned = set()  # 재시작 복구 때 stand_state가 없어 경고한 팔
        self._arm_fed = {}
        self._arm_lost = set()  # 상태가 끊겨 코어에 알린 팔
        # 켜진 시각: 한 번도 상태가 없는 팔이 이때부터 센다
        self._started_at = time.monotonic()
        # 재시작 복구의 첫 위치 기다림(startup_wait_s)을 세는 시각. 켜진 때, 모드 전환 리셋 뒤에는 리셋한 때
        # (Ruling M2). _started_at은 팔 쉼 판단에도 쓰여 그대로 둔다
        self._pose_wait_from = self._started_at
        self._setup_admin(robots)
        # IR-30: 코어 그룹만 코어와 노드 상태를 바꾸고, 받은 편지함 그룹은 큐에 넣기만 한다
        self._core_group = MutuallyExclusiveCallbackGroup()
        self._inbox_group = MutuallyExclusiveCallbackGroup()
        self._inbox = Inbox()
        self._core_thread = None
        self._tick_period_s = 1.0 / self.get_parameter("tick_hz").value
        self._slow_warned_at = -math.inf
        self._create_interfaces(robots)
        self.create_timer(self._tick_period_s, self._on_tick, callback_group=self._core_group)
        self.create_timer(1.0 / robots_hz, self._publish_robots, callback_group=self._core_group)
        self._silent_until = (time.monotonic() + params.heartbeat_timeout_s
                              + params.heartbeat_period_s)
        # 코어가 멈추면 heartbeat도 끊겨 로봇이 IR-34대로 서도록 일부러 코어 그룹에 둔다
        self.create_timer(params.heartbeat_period_s, self._publish_heartbeat,
                          clock=Clock(clock_type=ClockType.STEADY_TIME),
                          callback_group=self._core_group)

    def destroy_node(self) -> None:
        if self._record_file:
            self._record_file.close()
        comm = getattr(self, "_comm", None)
        if comm is not None:
            comm.close()
        super().destroy_node()

    def _now(self) -> float:
        return self.get_clock().now().nanoseconds / 1e9

    def silent(self) -> bool:
        return time.monotonic() < self._silent_until

    def _qos(self, key):
        return to_ros_qos(self.contract.qos(key))

    def _create_interfaces(self, robots) -> None:
        name = self.contract.name
        self._zones_pub = self.create_publisher(
            ZoneStateArray, name("zones"), self._qos("zones"))
        self._assignments_pub = self.create_publisher(
            AssignmentArray, name("assignments"), self._qos("assignments"))
        self._robots_pub = self.create_publisher(
            RobotStatusArray, name("robots"), self._qos("robots"))
        self._heartbeat_pub = self.create_publisher(
            Header, name("heartbeat"), self._qos("heartbeat"))
        self._events_pub = self.create_publisher(FleetEvent, name("events"), self._qos("events"))
        inbox = self._inbox_group
        self.create_subscription(
            OrderBoard, name("order_board"), partial(self._post, self._on_order_board),
            self._qos("order_board"), callback_group=inbox)
        self._transports = [r for r in robots if r not in self.core.cleaners]  # 운반 Pode (청소 로봇 뺌)
        self._move = {}
        self._dock = {}
        self._retreat = {}
        self._check_clear = {}
        for robot in robots:
            self.create_subscription(
                RobotState, name("robot_state", pode=robot),
                partial(self._post, self._on_robot_state, robot), self._qos("robot_state"),
                callback_group=inbox)
            self.create_subscription(
                MovePlan, name("move_plan", pode=robot),
                partial(self._post, self._on_move_plan, robot), self._qos("move_plan"),
                callback_group=inbox)
            self._move[robot] = ActionClient(self, MoveTo, name("move_to", pode=robot),
                                             callback_group=inbox)
            self._dock[robot] = ActionClient(self, Dock, name("dock", pode=robot),
                                             callback_group=inbox)
            self._retreat[robot] = ActionClient(self, Retreat, name("retreat", pode=robot),
                                                callback_group=inbox)
            self._check_clear[robot] = self.create_client(
                CheckClear, name("check_clear", pode=robot), callback_group=inbox)
            # clean_avoid: 청소 로봇의 Nav2 전역 비용 지도(map 틀, transient local로 내보냄)
            if self.core.params.clean_avoid and robot in self._cleaners:
                topic = self.core.params.clean_avoid_costmap_topic.format(robot=robot)
                qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                 durability=DurabilityPolicy.TRANSIENT_LOCAL)
                self.create_subscription(OccupancyGrid, topic,
                                         partial(self._post, self._on_costmap, robot), qos,
                                         callback_group=inbox)
        for arm in self.contract.placeholders.get("arm", []):
            self.create_subscription(
                ArmState, name("arm_state", arm=arm), partial(self._post_arm_state, arm),
                self._qos("arm_state"), callback_group=inbox)
        self._fill = {}
        self._swap = {}
        for station in self.site.stations.values():
            if station.action == FILL:
                self._fill[station.id] = ActionClient(self, FillBasket, name("fill_basket"),
                                                      callback_group=inbox)
            else:
                self._swap[station.id] = ActionClient(
                    self, SwapBasket, name("swap_basket", arm=station.server),
                    callback_group=inbox)
        # RL 세우기(RL 계획 2): 출고 팔의 StandBox 하나. 키는 (trip_id, attempt).
        # 준비 상태 stand_state는 팔 상태(_arm_states · 모드 맞춤 · 락)와 따로 두고 준비 판정에만 쓴다
        self._stand_arm = self._instances("stand_box", "arm")[0]
        self._stand = ActionClient(self, StandBox, name("stand_box", arm=self._stand_arm),
                                   callback_group=inbox)
        self._stand_state = None  # (ArmState, 도착 시각)
        self._stand_ready = False  # 코어에 마지막으로 알린 준비 판정 (코어도 거짓에서 시작)
        self._stand_lost = {}  # 결과를 잃은 세우기 goal 키 → 핸들을 놓는 시각
        self.create_subscription(
            ArmState, name("stand_state", arm=self._stand_arm), self._post_stand_state,
            self._qos("stand_state"), callback_group=inbox)
        # RL 운영(FleetParams.stand_enabled)이면 같은 stand_state로 출고 팔 락도 본다(A-12).
        # 구독은 위의 하나뿐이고, 받은 값은 _stand_state 한 곳에 둔다
        if self.core.params.stand_enabled:
            self._stand_arms = frozenset({self._stand_arm})
            self._stand_unsynced = set(self._stand_arms)
        # 순서 HELLO · TRIP · ORDER · COMMAND · EVENT. Node가 이미 self._clients를 쓰므로 다른 이름.
        # COMMAND는 /bridge/report_command(관리 명령 결과 2단계, IR-60). 다른 보고와 같이 Hello로
        # epoch를 받은 뒤에만 보내고, 답을 기다리는 요청 수 한도(IR-41)에는 세지 않는다.
        # 시간 한도 · 다시 보내기 간격은 ReportTrip 값을 따른다(통신 규칙 IR-40 표)
        self._report_clients = {
            HELLO: self.create_client(Hello, name("hello"), callback_group=inbox),
            TRIP: self.create_client(ReportTrip, name("report_trip"), callback_group=inbox),
            ORDER: self.create_client(ReportOrder, name("report_order"), callback_group=inbox),
            COMMAND: self.create_client(
                ReportCommand, name("report_command"), callback_group=inbox),
            # EVENT는 /bridge/report_event(WARN 이상 사건, C-09a). COMMAND와 같이 Hello 뒤에만 보내고
            # event_id마다 한 번씩, 동시 한도는 운반 건 보고와 따로 센다
            EVENT: self.create_client(ReportEvent, name("report_event"), callback_group=inbox),
        }
        # 재시작 복구 목록(RQ-F1). 보고 대기열에 넣지 않는다(보고 · C-09a 동시 한도와 따로)
        self._list_client = self.create_client(ListOpenTrips, name("list_open_trips"),
                                               callback_group=inbox)
        # 운영 모드: 브리지가 내면 로봇마다 set_mode, 받기 전에는 아무것도 하지 않는다 (IR-73)
        arms = list(self.contract.placeholders.get("arm", []))
        self._mode_sync = ModeSync(robots, arms)
        # 모드 전환 리셋 판단(C-01 ⑤ RQ-F7 · F-20). central 운영 단계는 늘 받아 바뀜만 기록한다
        self._switch = ModeSwitch()
        self._switch_from: str | None = None  # 이번 전환 앞의 시스템 모드 (로그용)
        self.create_subscription(CentralState, name("central_state"),
                                 partial(self._post, self._on_central_state),
                                 self._qos("central_state"), callback_group=inbox)
        # 모드를 받기 전에는 배정을 닫고, 로봇 모드가 맞기 전에는 그 Pode에 새 goal을 내지 않는다 (RQ-F2).
        # 열린 운반 건을 되살리고 바구니 확인 대기를 걸기 전에도 닫는다 (RQ-F1)
        self._gate = {GATE_MODE, GATE_RECOVERY}
        self.core.set_dispatch_gate(self._gate)
        # 비상정지(ES-09): 값을 받기 전에는 정지와 같이 새 goal을 막는다(규칙 2). GATE_ESTOP은 정지를 받은 뒤
        # 걸고, 해제 뒤 [작업 중지] → [작업 시작] 판을 세어(EStopBlock) 지운다
        self._estop = EStopBlock()
        self.core.set_estop(None)
        self._switch_warning = None  # 리셋을 미룬 전환의 경고(MODE_SWITCH_INCOMPLETE), 낸 뒤 None
        self._switch_wait_logged = ""  # 전환 리셋을 미룬 까닭 가운데 마지막으로 로그에 남긴 것
        self._switch_quiet_until: float | None = None  # 막 생긴 보고만 남은 기다림에 경고하지 않는 끝
        self._push_mode_waits()
        self._mode_wait_logged_at: float | None = None
        self._estop_wait_logged_at: float | None = None
        self._mode_came_at: float | None = None  # 시스템 모드를 받거나 바뀐 때 (배정 열기 기다림)
        self._held_arm_goals: list[FillCmd | SwapCmd] = []  # 팔의 모드 보고를 기다리는 담기 · 교환 목표
        self._set_mode = {r: self.create_client(SetMode, name("robot_set_mode", robot=r),
                                                callback_group=inbox)
                          for r in list(robots) + arms}
        self._mode_futures = {}
        self.create_subscription(SystemMode, name("system_mode"),
                                 partial(self._post, self._on_system_mode),
                                 self._qos("system_mode"), callback_group=inbox)
        self.create_subscription(EStop, name("estop"), partial(self._post, self._on_estop),
                                 self._qos("estop"), callback_group=inbox)
        core = self._core_group
        self.create_service(ConfirmClear, name("confirm_clear"), self._on_confirm_clear,
                            callback_group=core)
        self.create_service(Reinstate, name("reinstate"), self._on_reinstate, callback_group=core)
        for key in TRIP_COMMANDS:
            self.create_service(TripCommand, name(key), partial(self._on_trip_command, key),
                                callback_group=core)
        self._create_admin_interfaces()

    # ---- 관리 명령: 판단, 같은 번호, 로봇 부르기 (W-30 ~ W-34) ----
    def _setup_admin(self, robots) -> None:
        get = lambda key: self.get_parameter(key).value  # noqa: E731
        codes = Codes(self.contract.reason_codes)
        self.command_reports = deque(maxlen=COMMAND_REPORTS_KEPT)
        self._admin = AdminCommands(codes, self.report_command, time.monotonic,
                                    int(get("admin_cache_size")), float(get("admin_cache_s")))
        self._robot_calls = RobotCalls(
            CallParams(float(get("robot_call_try_s")), float(get("robot_call_gap_s")),
                       int(get("robot_call_tries")), float(get("robot_call_confirm_s")),
                       int(get("robot_call_max_in_flight"))),
            codes, self.report_command, self._command_event)
        pods = list(robots)
        arms = list(self.contract.placeholders.get("arm", []))
        within = lambda key, field, names: frozenset(  # noqa: E731
            n for n in names if n in self._instances(key, field))
        self._admin_targets = Targets(
            set_lock=within("robot_set_lock", "robot", pods + arms),
            fault_resolved=within("arm_fault_resolved", "arm", arms),
            charge_end=within("pode_charge_end", "pode", pods),
            force_input=within("robot_force", "robot", pods + arms))
        self._pause_arms = within("arm_set_pause", "arm", arms)
        self._released = {}  # 락이 풀린 로봇 -> 풀 때 본 boot_id

    def _instances(self, key, field) -> list:
        entry = self.contract.entries[key]
        return list(entry.instances.get(field, self.contract.placeholders.get(field, [])))

    def _create_admin_interfaces(self) -> None:
        name, inbox, core, t = (self.contract.name, self._inbox_group, self._core_group,
                                self._admin_targets)
        self._lock_clients = {r: self.create_client(SetLock, name("robot_set_lock", robot=r),
                                                    callback_group=inbox)
                              for r in sorted(t.set_lock)}
        self._fault_clients = {a: self.create_client(
            RobotCommand, name("arm_fault_resolved", arm=a), callback_group=inbox)
            for a in sorted(t.fault_resolved)}
        self._charge_clients = {p: self.create_client(
            RobotCommand, name("pode_charge_end", pode=p), callback_group=inbox)
            for p in sorted(t.charge_end)}
        self._force_clients = {r: self.create_client(ForceInput, name("robot_force", robot=r),
                                                     callback_group=inbox)
                               for r in sorted(t.force_input)}
        self._pause_clients = {a: self.create_client(
            SetPause, name("arm_set_pause", arm=a), callback_group=inbox)
            for a in sorted(self._pause_arms)}
        self.create_service(SetLock, name("set_lock"), self._on_set_lock, callback_group=core)
        self.create_service(RobotCommand, name("fault_resolved"), self._on_fault_resolved,
                            callback_group=core)
        self.create_service(RobotCommand, name("charge_end"), self._on_charge_end,
                            callback_group=core)
        self.create_service(ForceInput, name("force_input"), self._on_force_input,
                            callback_group=core)
        self.create_service(RobotCommand, name("resume_arm"), self._on_resume_arm,
                            callback_group=core)
        self.create_service(RobotCommand, name("manual_ship"), self._on_manual_ship,
                            callback_group=core)
        self.create_service(RobotCommand, name("rl_basket_ready"), self._on_rl_basket_ready,
                            callback_group=core)

    def _command(self, key, **fields) -> str:
        """ReportCommand의 command: 계약 서비스 이름의 끝 (예: set_lock)."""
        return self.contract.name(key, **fields).rsplit("/", 1)[-1]

    def _command_event(self, level, code, detail, source) -> None:
        self._dispatch(EventOut(level, code, detail, source), self._now())

    # ---- 받은 편지함: 넣기(받은 편지함 그룹, 아무 스레드)와 꺼내 처리하기(코어 그룹) ----
    def _post(self, handler, *args) -> None:
        self._inbox.put(handler, args)

    def _drain(self) -> None:
        for handler, args in self._inbox.take():
            handler(*args)

    # ---- 받은 사건 처리: 큐에서 꺼낸 뒤 코어 그룹에서만 돈다 ----
    def _on_costmap(self, robot, msg) -> None:
        try:
            grid = adapters.costmap_runs(msg)
        except ValueError as exc:
            self.get_logger().warning(f"costmap of {robot} dropped: {exc}")
            return
        self.core.on_costmap(robot, *grid)

    def _on_robot_state(self, robot, msg: RobotState) -> None:
        # 첫 위치: 켜진 뒤 LOCALIZING이 아닌 첫 보고. 침묵 · 도달 검사 전에 본다 (F-18).
        # 바구니 확인 대기는 "켜진 순간 어디 있었나"로 가르므로 첫 값만 두고 뒤에 움직여도 바꾸지 않는다.
        # LOCALIZING 위치는 아직 믿을 수 없어 건너뛴다(비상정지 중에는 detail에 LOCALIZING이 온다)
        if (robot not in self._first_pose and robot in self._transports
                and RobotState.STATE_LOCALIZING not in (msg.state, msg.detail)):
            self._first_pose[robot] = (msg.pose.x, msg.pose.y)
        self._pode_states[robot] = msg
        self._pode_heard[robot] = time.monotonic()
        self._mode_sync.on_state(robot, msg.mode, msg.boot_id, time.monotonic())
        self._observe_lock(robot, msg)
        if not self.silent() and self._reachable(robot):
            self._push_mode_waits()  # 모드가 맞은 보고에서 바로 푼다
            self.core.on_robot_state(robot, *adapters.robot_report(msg),
                                     adapters.robot_report_id(msg),
                                     *adapters.robot_obstacle(msg),
                                     adapters.robot_local_yield(msg),
                                     adapters.robot_error_detail(msg))
            self._open_after_settle(time.monotonic())  # 마지막 Pode가 맞춘 보고에서 바로 연다
            # 같은 사유는 3 s 동안 실려 오므로 바뀔 때 한 번만 넘긴다
            note = adapters.robot_lost_note(msg)
            if note and note != self._lost_notes.get(robot):
                self.core.on_robot_note(robot, note)
            self._lost_notes[robot] = note

    def _on_move_plan(self, robot, msg: MovePlan) -> None:
        if self.silent() or not self._reachable(robot):
            return
        handler = getattr(self.core, "on_move_plan", None)
        if handler is None:
            self.get_logger().warning("the core has no on_move_plan; move plans dropped",
                                      once=True)
            return
        handler(robot, *adapters.move_plan(msg))

    def _post_arm_state(self, arm, msg: ArmState) -> None:
        # 끊김은 도착 시각으로 센다(코어가 늦게 꺼내도)
        self._post(self._on_arm_state, arm, msg, time.monotonic())

    def _on_arm_state(self, arm, msg: ArmState, at: float | None = None) -> None:
        now = time.monotonic() if at is None else at
        before = self._arm_heard_at(arm)
        self._arm_states[arm] = (msg, now)
        self._mode_sync.on_state(arm, msg.mode, msg.boot_id, now)
        self._observe_lock(arm, msg, stand=False)
        if self.silent():
            return
        # 틱 검사 전에 한도를 넘겨 들어온 상태도 끊김을 먼저 알린다
        if (before is not None and arm not in self._arm_lost
                and now - before > self.core.params.comm_timeout_s):
            self._tell_arm_lost(arm)
        # 5 Hz 상태 가운데 바뀐 것만 코어에 넣는다(기록이 부풀지 않게)
        seen = (msg.state, msg.detail, msg.holding, msg.boot_id, msg.lock)
        if self._arm_fed.get(arm) != seen:
            self._arm_fed[arm] = seen
            self._arm_lost.discard(arm)
            self.core.on_arm_state(arm, *seen)

    # ---- RL 운영: 세우기 노드의 stand_state로 출고 팔 락 판단 (A-12). 받기는 _on_stand_state ----
    def _sync_stand_lock(self, arm, msg: ArmState) -> None:
        """켜지거나 다시 켜진 관제가 세우기 노드의 지금 락을 처음 맞춘다(풀린 채 남은 경우)."""
        self._stand_unsynced.discard(arm)
        if not msg.lock:
            self._set_released(arm, True, "stand_state shows the lock off")
        self.get_logger().info(f"{arm} lock from stand_state: {'on' if msg.lock else 'off'}")

    def _fresh_lock_state(self, robot):
        """락 판단에 쓸 팔 상태. RL 운영의 출고 팔은 stand_state(1.5 s), 다른 팔은 arm_state."""
        if robot in self._stand_arms:
            msg, at = self._stand_state or (None, None)
            limit = STAND_STALE_S
        else:
            msg, at = self._arm_states.get(robot, (None, None))
            limit = self.core.params.comm_timeout_s
        if msg is None or time.monotonic() - at > limit:
            return None
        return msg

    def _arm_heard_at(self, arm) -> float | None:
        # 작업대 팔은 한 번도 보내지 않았어도 시작 시각부터 센다
        start = self._started_at if arm in self._pause_arms else None
        return self._arm_states.get(arm, (None, start))[1]

    def _tell_arm_lost(self, arm) -> None:
        self._arm_lost.add(arm)
        self._arm_fed.pop(arm, None)
        self.core.on_arm_state_lost(arm)

    def _check_arms_lost(self) -> None:
        """comm_timeout_s 동안 상태가 없으면 한 번 알린다. 다음 상태는 바뀐 것으로 다시 넣는다."""
        limit = self.core.params.comm_timeout_s
        for arm in sorted(set(self._arm_states) | self._pause_arms):
            if arm not in self._arm_lost and time.monotonic() - self._arm_heard_at(arm) > limit:
                self._tell_arm_lost(arm)

    # ---- RL 세우기 노드 준비 상태 (RL 계획 2): 도착 시각과 함께 두기만 하고 틱에서 판정한다 ----
    def _post_stand_state(self, msg: ArmState) -> None:
        self._post(self._on_stand_state, msg, time.monotonic())

    def _on_stand_state(self, msg: ArmState, at: float) -> None:
        """값을 둔다(준비 판정은 틱에서). RL 운영이면 이어서 출고 팔 락을 본다(A-12). 코어 · 모드 맞추기 ·
        끊김 판단에는 넣지 않는다. 바구니 교환은 /arm_ship/state가 맡는다."""
        self._stand_state = (msg, at)
        arm = self._stand_arm
        if arm not in self._stand_arms or time.monotonic() - at > STAND_STALE_S:
            return  # 일반 운영이거나, 늦게 꺼낸 오래된 값으로 락 명령을 확정하지 않는다
        self._observe_lock(arm, msg, stand=True)
        if arm in self._stand_unsynced and self._robot_calls.pending(
                self._command("set_lock"), arm) is None:
            self._sync_stand_lock(arm, msg)

    def _stand_not_ready(self) -> str:
        """준비가 아닌 까닭(준비면 빈 값): 1.5 s 안에 온 값 · IDLE · 시스템 모드와 같음 · 락."""
        if self._stand_state is None or time.monotonic() - self._stand_state[1] > RECONNECT_GAP_S:
            return "stale"
        msg = self._stand_state[0]
        if msg.state != ArmState.STATE_IDLE:
            return f"state={msg.state}:{msg.detail}" if msg.detail else f"state={msg.state}"
        if msg.mode != self._mode_sync.system_mode:
            return f"mode {msg.mode or '-'}, system {self._mode_sync.system_mode or '-'}"
        if not msg.lock:
            return "lock released"
        return ""

    def _check_stand_ready(self) -> None:
        """준비 판정이 바뀔 때만 코어에 넣는다. 거짓이 된 까닭은 로그 한 줄."""
        why = self._stand_not_ready()
        if (not why) == self._stand_ready:
            return
        self._stand_ready = not why
        self.get_logger().info(f"stand node not ready: {why}" if why else "stand node ready")
        self.core.on_stand_ready(self._stand_ready)

    def _drop_stand_lost(self) -> None:
        """결과를 잃은 세우기 goal의 핸들을 취소 답 없이도 arm_cancel_wait_s 뒤 놓는다."""
        now = time.monotonic()
        for key, until in list(self._stand_lost.items()):
            if now >= until:
                self._release_stand(key)

    def _on_system_mode(self, msg: SystemMode) -> None:
        prev = self._mode_sync.system_mode
        if self._mode_sync.on_system_mode(msg.mode):
            # 받거나 바뀌면 Pode가 모두 맞출 때까지(최대 MODE_SETTLE_S) 배정을 닫는다
            self._mode_came_at = time.monotonic()
            if GATE_MODE not in self._gate:
                self._gate.add(GATE_MODE)
                self.core.set_dispatch_gate(self._gate)
            self.get_logger().info(f"system mode {msg.mode}, telling the robots; dispatch waits "
                                   f"until every Pode reports it or {MODE_SETTLE_S:.0f} s")
            if prev is not None:  # 처음 받은 값은 전환이 아니다 (F-13, RQ-F2)
                self._switch_from = prev
                self._start_mode_switch(msg.mode)
        self._push_mode_waits()

    # ---- 비상정지 (ES-09, /safety/estop) ----
    # 막음 · 풂 판단은 ROS를 모르는 EStopBlock이 하고, 노드는 그 답대로 코어에 넣는다.
    #   STOP: GATE_ESTOP → set_estop(True)(코어가 goal을 거두고 운반 건을 정지에 검) → 모드 보고를 기다리며
    #         들고 있던 담기 · 교환 goal을 사유 ESTOP 결과로 끝냄(보내지 않음).
    #   RELEASE: set_estop(None)(막음은 그대로) → 다시 투입 전에 확인이 필요한 Pode를 바구니 확인 대기로.
    #         확인 대기를 set_estop(False)보다 먼저 걸어야 그 Pode가 옛 길을 다시 가지 않는다.
    #   CLEAR: 정지를 본 적 없이 처음 받은 false. 막음을 바로 푼다.
    # 해제 뒤 막음은 [작업 중지] → [작업 시작] 판(_on_order_board)이 와야 풀린다(set_estop(False)).
    def _on_estop(self, msg: EStop) -> None:
        action = self._estop.on_value(bool(msg.active))
        detail = ""
        if action == "STOP":
            self._gate.add(GATE_ESTOP)
            self.core.set_dispatch_gate(self._gate)
            self.core.set_estop(True)
            self._drop_held_arm_goals(RESULT_ESTOP)
        elif action == "RELEASE":
            self.core.set_estop(None)
            checks = release_checks(self._transports, self.core.hold_robots(), self._latest_pose,
                                    self._pose_stale, self._outside_rest_spot)
            for robot in sorted(checks):
                self.core.set_basket_check(robot, True)
            detail = (f", basket check {sorted(checks)}, new goals wait for the order board "
                      "to go PAUSE then RUN")
        elif action == "CLEAR":
            self.core.set_estop(False)
        if action:
            self.get_logger().info(
                f"ESTOP {action} active={bool(msg.active)} source={msg.source}{detail}")

    def _latest_pose(self, robot):
        """가장 최근 로봇 상태의 위치. 상태가 없거나 위치를 잡는 중(LOCALIZING)이면 None."""
        msg = self._pode_states.get(robot)
        if msg is None or msg.state == RobotState.STATE_LOCALIZING:
            return None
        return msg.pose

    def _pose_stale(self, robot) -> bool:
        """그 위치를 믿을 수 없음: comm_timeout_s 넘게 상태가 없었거나 코어가 통신 끊김 · 복구 중으로 둠."""
        heard = self._pode_heard.get(robot)
        if heard is None or time.monotonic() - heard > self.core.params.comm_timeout_s:
            return True
        return bool(self.core.traffic.robot_view(robot).get("comm"))

    def _outside_rest_spot(self, x: float, y: float) -> bool:
        # 재시작 복구(F-18)와 같은 판정 · 허용 거리(도착 판정 거리)
        return outside_rest_spot(self.site, x, y, self.core.params.arrival_tolerance_m)

    # ---- 모드 전환 리셋 (C-01 ⑤ RQ-F7 · F-20) ----
    # 시스템 모드(TEST ↔ NORMAL)가 바뀌면 central은 주문 DB를 새 모드 쪽으로 다시 맞춘다(SYNCING → RUNNING).
    # fleet은 프로세스를 다시 켜지 않고 "켜진 직후"와 같은 상태로 돌아가 재시작 복구 길을 한 번 더 탄다.
    #   1. _start_mode_switch: 배정을 닫는다(GATE_MODE_SWITCH). 보낼 운반 건 · 끝 상태 보고가 남았으면
    #      경고(MODE_SWITCH_INCOMPLETE "report queue not empty") 하나를 내고 멈춘다. 남은 보고가 DB에
    #      들어가기 전에 리셋하면 받아 올 목록이 그 보고 앞의 상태이고, 남은 보고는 옛 epoch로 나간다.
    #   2. _reset_for_switch: 주문 코어 리셋 → 새 boot_id로 Hello → 목록 부르기 · 첫 위치를 처음부터.
    #      Pode 주행은 그대로 둔다. 팔의 담기 작업은 주문 코어가 취소한다(orders/recovery.on_reset).
    #   3. 새 epoch를 받으면 재시작 복구(_step_recovery)가 그대로 목록을 부르고 되살린다. 다만 목록에 묶는
    #      주문판은 이번 전환의 central SYNCING → RUNNING 뒤에 온 것만 쓴다(_on_order_board, F-20).
    #      켜질 때와 같이 대기 자리 밖에 있던 Pode는 바구니 확인 대기가 된다(설계 5-5 5번).
    #   4. _step_mode_switch: 되살리기가 들어가면 GATE_MODE_SWITCH를 지우고, 배정이 열리고 켜진 로봇이 모두
    #      새 모드를 보고하면 MODE_SWITCHED(INFO). 30초 안에 못 끝나면 무엇이 빠졌는지 MODE_SWITCH_INCOMPLETE(WARN) 한 번.
    # 판단(같은 전환의 central 순환인지, 끝 · 30초)은 ROS를 모르는 ModeSwitch가 하고 노드는 입력과 출력만 잇는다.
    # 알려진 한계: 5초 안에 모드를 두 번 바꾸면 앞 전환의 central 순환이 뒤 전환의 판단에 쓰일 수 있다(설계 5-6 4번).
    def _on_central_state(self, msg: CentralState) -> None:
        # 전환 중이 아니어도 늘 넣는다: 새 모드를 받기 직전 central이 먼저 SYNCING으로 바뀌는 경우를 잡으려고
        self._switch.on_central_state(msg.state, time.monotonic())

    def _start_mode_switch(self, mode: str) -> None:
        """배정을 닫고 전환 시작만 적는다. 리셋은 이 받은 편지함 묶음을 다 처리한 뒤 _step_mode_switch가
        판정한다(P14): 같은 묶음에 SystemMode보다 늦게 온 EStop(true)도 리셋 전에 반영되게."""
        self._gate.add(GATE_MODE_SWITCH)
        self.core.set_dispatch_gate(self._gate)
        # 리셋 전까지는 멈춘 전환과 같다(이번 central 동기화 전 판을 쓰지 않음). 경고는 틱에서 못 할 때만 낸다
        now = time.monotonic()
        self._switch_warning = self._switch.start(mode, now, False)
        self._switch_wait_logged = ""
        # 시작 때 보고 대기열이 비어 있었으면, 같은 묶음에서 막 생긴 보고만 남은 기다림은 잠깐 경고하지
        # 않는다(TT-120 검토 4-3(c)). 이미 차 있었거나 정지 판단을 기다리면 예전처럼 첫 틱에 경고한다
        self._switch_quiet_until = now + SWITCH_REPORT_GRACE_S if self._reports.idle() else None

    def _switch_can_reset(self) -> bool:
        """전환 리셋을 해도 되나: 보낼 운반 건 · 끝 상태 보고가 없고, 코어에 정지 판단이 팔 답을 기다리는
        Pode나 아직 꺼내지 않은 주문 보고가 없다(Critical 2)."""
        return self._reports.idle() and not self.core.switch_waits()

    def _reset_for_switch(self, prev: str | None, mode: str) -> None:
        """주문 코어 리셋 → 새 boot_id로 Hello → 새 epoch를 받으면 PR 3 복구 길(목록 부르기)로 다시 받는다.

        새 boot_id를 쓰는 까닭: 새 boot_id로 Hello하면 브리지가 새 epoch를 준다. 그 epoch로 부른 목록만
        리셋 뒤의 DB 상태라고 믿을 수 있다. 옛 Hello · 옛 목록 요청의 늦은 답은 요청 번호가 달라 버려진다.
        """
        # 켜진 직후처럼 GATE_RECOVERY도 다시 건다(되살리기가 끝나야 지워짐)
        self._gate.add(GATE_RECOVERY)
        self.core.set_dispatch_gate(self._gate)
        self.core.reset_orders()
        # 리셋 전에 본 [작업 중지]는 잊는다(R2-10): 도착 모드의 판에서 다시 PAUSE → RUN이 와야 풂.
        # GATE_ESTOP은 지우지 않는다(규칙 5)
        self._estop.forget_pause()
        # 새 boot_id: epoch를 비우고 Hello를 다시 한다. 답을 기다리던 옛 Hello는 버린다(늦은 답은 대기열이 무시)
        self._fleet_boot_id = str(uuid.uuid4())
        self._drop_reports(self._reports.restart(self._fleet_boot_id), "RESYNC")
        # 목록 부르기를 시작 전으로. 새 epoch의 Hello 답이 _report_answered에서 다시 시작한다.
        # stop은 보관한 주문판도 지워 리셋 전에 온 판정용 주문판은 버려진다: central이 RUNNING 동안
        # 1초마다 다시 내므로 최대 1초 늦을 뿐이다(설계 5-6 4번 "리셋 전에 왔어도 씀"과 다른 점, 최종 리뷰)
        self._open_trips.stop()
        if self._list_pending is not None:
            self._list_client.remove_pending_request(self._list_pending[1])
            self._list_pending = None
        # 앞 세대 복구 상태와 첫 위치를 버리고, 첫 위치 기다림은 지금부터 센다 (Ruling M2)
        self._recovery_found = None
        self._recovery_rejected = False
        self._recovery_blocked_sent = False
        self._recovery_wait_logged_at, self._recovery_wait_kind = None, ""
        self._first_pose.clear()
        self._pose_wait_from = time.monotonic()
        self.get_logger().info(
            f"MODE_SWITCH {prev or '-'}→{mode}: orders reset, hello with new boot_id "
            f"{self._fleet_boot_id}, dispatch closed until the open trips are back")

    def _step_mode_switch(self, now: float) -> None:
        """틱마다: 미룬 전환 리셋 판정 → 되살렸으면 mode_switch 지우기 → 끝 · 30초 판단."""
        # 리셋을 기다리는 전환: 리셋해도 되는 첫 틱에 이어 하고 30초는 이때부터 다시 센다.
        # 못 하면 경고(report queue not empty) 하나와 그 까닭 로그를 바뀔 때 한 줄
        if self._switch.waiting_queue:
            if self._switch_can_reset():
                warned = self._switch_warning is None
                self._switch_warning, self._switch_wait_logged = None, ""
                self._switch.resume(now)
                if warned:
                    self.get_logger().info(
                        f"MODE_SWITCH report queue is empty now, going on with the switch to "
                        f"{self._switch.mode}")
                self._reset_for_switch(self._switch_from, self._switch.mode)
            else:
                why = self.core.switch_waits()
                quiet = (self._switch_quiet_until is not None and now < self._switch_quiet_until
                         and why in ("", SWITCH_WAIT_REPORTS))
                if self._switch_warning is not None and not quiet:
                    event, self._switch_warning = self._switch_warning, None
                    self._dispatch(event, self._now())
                why = why or "report queue not empty"
                if why != self._switch_wait_logged:
                    self._switch_wait_logged = why
                    self.get_logger().info(f"MODE_SWITCH to {self._switch.mode} waits: {why}")
        if self._switch.recovered and GATE_MODE_SWITCH in self._gate:
            self._gate.discard(GATE_MODE_SWITCH)
            self.core.set_dispatch_gate(self._gate)
        # 꺼진 로봇은 끝을 막지 않고 MODE_SWITCHED의 offline에 이름만 적는다. 켜진 채 새 모드를 보고하지 않은
        # 로봇은 끝을 막고, 30초가 지나면 MODE_SWITCH_INCOMPLETE의 missing에 이름이 들어간다
        unsettled, offline = self._mode_sync.switch_gaps(now)
        # 비상정지 막음(GATE_ESTOP)은 전환 끝을 막지 않는다(R2-04). 배정은 닫힌 채 둔다
        event = self._switch.check(now, not (self.core.dispatch_gate - {GATE_ESTOP}), unsettled,
                                   offline)
        if event is not None:
            self._dispatch(event, self._now())

    def _open_after_settle(self, now: float) -> None:
        """모드를 받은 뒤 Pode가 모두 그 모드를 보고하거나 MODE_SETTLE_S가 지나면 배정을 연다.

        먼저 맞춘 로봇이 첫 건을 다 가져가지 않게, 시작 배정은 모두가 맞춘 뒤에 한다 (RQ-F2).
        """
        mode = self._mode_sync.system_mode
        if mode is None or GATE_MODE not in self._gate or self._mode_came_at is None:
            return
        settled = self._mode_sync.pods_settled(now)
        if not settled and now - self._mode_came_at < MODE_SETTLE_S:
            return
        self._gate.discard(GATE_MODE)
        self.core.set_dispatch_gate(self._gate)
        state = f"closed by {', '.join(sorted(self._gate))}" if self._gate else "opens"
        why = ("every Pode reports it" if settled
               else f"not every Pode reports it after {MODE_SETTLE_S:.0f} s")
        self.get_logger().info(f"system mode {mode} came, dispatch {state} ({why})")

    def _push_mode_waits(self) -> None:
        for robot, waiting in self._mode_sync.wait_changes():
            self.core.set_mode_wait(robot, waiting)

    def _arm_rows(self) -> list:
        rows = []
        for arm in self.contract.placeholders.get("arm", []):
            # 판단(_fresh_lock_state)과 표시를 같은 원천으로(G-6, 12-24)
            if arm in self._stand_arms:
                msg, at = self._stand_state or (None, None)
                limit = STAND_STALE_S
            else:
                msg, at = self._arm_states.get(arm, (None, None))
                limit = self.core.params.comm_timeout_s
            fresh = at is not None and time.monotonic() - at <= limit
            rows.append((arm, msg, fresh, *self.core.arm_task(arm)))
        return rows

    # ---- 로봇마다 Dock 서버는 하나: 대역과 도킹 노드, 또는 DOCK_STUB 없는 로봇 쪽 서버가 겹치면 알린다 ----
    def _check_dock_servers(self, now: float) -> None:
        if self._dock_checked_at is not None and now - self._dock_checked_at < DOCK_SERVER_CHECK_S:
            return
        self._dock_checked_at = now
        for robot in self._dock:
            name = self.contract.name("dock", pode=robot)
            count = self.count_services(f"{name}/_action/send_goal")
            if count <= 1:
                self._dock_dupes.pop(robot, None)
                self._dock_told.discard(robot)
                continue
            since = self._dock_dupes.setdefault(robot, now)
            if robot not in self._dock_told and now - since >= DOCK_SERVER_DUP_S:
                self._dock_told.add(robot)
                self._command_event(
                    "ERROR", "DOCK_SERVER_DUPLICATE",
                    f"{count} Dock servers on {name}: run either the dock stand-in or the dock "
                    "node, and start the robot with DOCK_STUB=1", robot)

    def _reachable(self, robot) -> bool:
        if (robot not in self._reached and self._move[robot].server_is_ready()
                and self._dock[robot].server_is_ready()):
            self._reached.add(robot)
        return robot in self._reached

    def _on_order_board(self, msg: OrderBoard) -> None:
        # 판정용 주문판(F-1)은 주문 코어가 받아들인 것만. 거절된 주문판으로 끝난 건을 가르지 않는다
        # 모드 전환 중에는 이번 전환의 central SYNCING → RUNNING 뒤 주문판만 목록 부르기에 묶는다 (F-20).
        # 이 주문판이 그 조건을 채울 수 있게 전환 판단에 먼저 넣는다 (Ruling M1)
        # 비상정지 해제 뒤 막음 풂(규칙 4 · 5)도 같은 판만 센다: 받아들여졌고 이번 전환에서 쓸 수 있는 판.
        # 해제 뒤 이 콜백으로 새로 받은 것만 센다(보관한 판을 다시 읽지 않음)
        mode = adapters.order_board_mode(msg)
        if self.core.on_order_board(mode, adapters.order_board_orders(msg)):
            self._switch.on_board(time.monotonic())
            usable = self._switch.board_usable()
            if usable:
                self._open_trips.on_board(adapters.board_ids(msg))
            if usable and self._estop.on_board(mode):
                self._gate.discard(GATE_ESTOP)
                self.core.set_dispatch_gate(self._gate)
                self.core.set_estop(False)
                self.get_logger().info(f"ESTOP block lifted by the order board {mode}")
            elif usable and self._estop.run_before_pause:
                # 해제 뒤 PAUSE/STOP 판 없이 RUN 판이 옴: 막음은 그대로(P9). 해제마다 한 번 알린다
                self.get_logger().info("ESTOP_RELEASE_WAIT run board before pause after release: "
                                       "press service stop then start")

    @_core_callback
    def _on_confirm_clear(self, request, response):
        self._drain()

        def apply():
            released = self.core.confirm_clear(*adapters.confirm_clear_args(request))
            return Reply(released is not None, self.core.last_clear_code,
                         self.core.last_clear_reason, tuple(released or ()))
        rid = _request_id(request)
        reply = self._admin.local(self._command("confirm_clear"), rid, request.robot_id, apply)
        response = adapters.confirm_clear_response(
            response, list(reply.extra) if reply.accepted else None, reply.reason, rid)
        response.detail = reply.detail
        return response

    @_core_callback
    def _on_reinstate(self, request, response):
        self._drain()

        def apply():
            accepted = self.core.reinstate(*adapters.reinstate_args(request))
            return Reply(accepted, self.core.last_reinstate_code, self.core.last_reinstate_reason)
        rid = _request_id(request)
        return _answer(response, rid, self._admin.local(
            self._command("reinstate"), rid, request.robot_id, apply))

    @_core_callback
    def _on_set_lock(self, request, response):
        self._drain()
        rid, robot, locked = _request_id(request), request.robot_id, bool(request.locked)

        def judge():
            # 같은 로봇의 set_lock은 하나씩: 앞 명령이 끝나야 다음을 받는다
            busy = self._robot_calls.pending(self._command("set_lock"), robot)
            if busy is not None:
                return Reply(False, self._admin.codes.NOT_READY, f"set_lock {busy} still pending")
            return judge_set_lock(self._admin.codes, self._admin_targets, robot, locked,
                                  request.confirm_drop, self._lock_facts)
        return _answer(response, rid, self._admin.robot(
            self._command("set_lock"), rid, robot, judge,
            partial(self._send_set_lock, rid, robot, locked, bool(request.confirm_drop))))

    @_core_callback
    def _on_fault_resolved(self, request, response):
        self._drain()
        rid, robot = _request_id(request), request.robot_id
        judge = lambda: judge_target(  # noqa: E731
            self._admin.codes, self._admin_targets.fault_resolved, robot)
        send = lambda: self._call_robot(  # noqa: E731
            rid, "fault_resolved", robot, self._fault_clients,
            RobotCommand.Request(request_id=rid, robot_id=robot),
            # 보낼 때 ERROR였던 팔은 받았다는 답도 ERROR를 벗어나야 확정 (첫 요청부터 30 s)
            observe=self._left_error if self._in_error(robot) else None, confirm_accepted=True)
        return _answer(response, rid, self._admin.robot(
            self._command("fault_resolved"), rid, robot, judge, send))

    @_core_callback
    def _on_charge_end(self, request, response):
        self._drain()
        rid, robot = _request_id(request), request.robot_id
        judge = lambda: judge_test_only(  # noqa: E731
            self._admin.codes, self._admin_targets.charge_end, robot,
            self._mode_sync.system_mode)
        send = lambda: self._call_robot(  # noqa: E731
            rid, "charge_end", robot, self._charge_clients,
            RobotCommand.Request(request_id=rid, robot_id=robot),
            then=partial(self._charge_result, robot))
        return _answer(response, rid, self._admin.robot(
            self._command("charge_end"), rid, robot, judge, send))

    @_core_callback
    def _on_force_input(self, request, response):
        self._drain()
        rid, robot = _request_id(request), request.robot_id
        judge = lambda: judge_test_only(  # noqa: E731
            self._admin.codes, self._admin_targets.force_input, robot,
            self._mode_sync.system_mode)
        send = lambda: self._call_robot(  # noqa: E731
            rid, "force_input", robot, self._force_clients,
            ForceInput.Request(request_id=rid, robot_id=robot, kind=request.kind,
                               key=request.key, value=request.value))
        return _answer(response, rid, self._admin.robot(
            self._command("force_input"), rid, robot, judge, send))

    @_core_callback
    def _on_resume_arm(self, request, response):
        """관리자 [복구]: 코어가 두 팔 set_pause(false) · 새 담기 목표 · 거절을 정한다."""
        self._drain()
        rid, target = _request_id(request), request.robot_id
        command, how = self._command("resume_arm"), []

        def judge():
            # 앞 [복구]의 set_pause가 끝나야 다음을 받는다
            for arm in sorted(self._pause_clients):
                busy = self._robot_calls.pending(self._command("arm_set_pause", arm=arm), arm)
                if busy is not None:
                    return Reply(False, self._admin.codes.NOT_READY,
                                 f"set_pause {busy} on {arm} still pending")
            answer, reason = self.core.on_resume_arm(target)
            if not answer:
                return Reply(False, reason, f"resume_arm refused on {target!r}")
            how.append(answer)
            return Reply(True)

        def send():
            if how[0] == RESUME_SET_PAUSE_OFF:
                self._send_set_pause_off(rid, target)
            else:
                # 남은 상품의 새 담기 목표는 코어가 이미 냈다
                self.report_command(rid, command, target, ACCEPTED, "", f"{how[0]} queued")
        return _answer(response, rid, self._admin.robot(command, rid, target, judge, send))

    @_core_callback
    def _on_manual_ship(self, request, response):
        """관리자 [수동 출고 완료] (RQ-F8): 접수 판단만 곧바로 ReportCommand. 완료는 MANUAL_SHIP_DONE."""
        self._drain()
        rid, robot = _request_id(request), request.robot_id

        def apply():
            accepted, reason, detail = self.core.on_manual_ship(robot)
            return Reply(accepted, "" if accepted else reason, detail)
        return _answer(response, rid, self._admin.local(
            self._command("manual_ship"), rid, robot, apply))

    @_core_callback
    def _on_rl_basket_ready(self, request, response):
        """관리자 [RL 바구니 준비] (RL 계획 2): 출고 팔만 받는다. 같은 번호는 한 번만 코어에 넣는다."""
        self._drain()
        rid, robot = _request_id(request), request.robot_id

        def apply():
            reply = judge_target(self._admin.codes, {self._stand_arm}, robot)
            if not reply.accepted:
                return reply
            accepted, reason, detail = self.core.on_rl_basket_ready()
            return Reply(accepted, "" if accepted else reason, detail)
        return _answer(response, rid, self._admin.local(
            self._command("rl_basket_ready"), rid, robot, apply))

    def _send_set_pause_off(self, rid, target) -> None:
        """두 팔에 set_pause(false). 같은 번호의 끝 상태는 한 번이라 두 결과를 모아 알린다."""
        command, arms = self._command("resume_arm"), sorted(self._pause_clients)
        ends, unsure = {}, []

        def report(arm, _rid, _command, _target, result, reason="", detail=""):
            if result == UNCONFIRMED:
                if not unsure:
                    unsure.append(arm)
                    self.report_command(rid, command, target, result, reason, f"{arm}: {detail}")
                return
            ends[arm] = (result, reason, detail)
            if len(ends) == len(arms):
                self.report_command(rid, command, target, *_joined(ends))
        for arm in arms:
            self._robot_calls.add(
                rid, self._command("arm_set_pause", arm=arm), arm, self._pause_clients[arm],
                SetPause.Request(request_id=rid, paused=False), time.monotonic(),
                observe=self._left_paused if self._paused(arm) else None,
                key=(rid, arm), report=partial(report, arm))

    # ---- 로봇 부르기와 락 상태 ----
    def _call_robot(self, rid, key, robot, clients, request, observe=None, then=None,
                    confirm_accepted=False) -> None:
        self._robot_calls.add(rid, self._command(key), robot, clients[robot], request,
                              time.monotonic(), observe, then,
                              confirm_accepted=confirm_accepted)

    def _send_set_lock(self, rid, robot, locked, confirm_drop) -> None:
        was = robot in self._released
        if not locked:
            # 풀기는 받자마자 배정에서 뺀다. 로봇이 거절하면 되돌린다
            self._set_released(robot, True, f"set_lock {rid}")
        self._call_robot(rid, "set_lock", robot, self._lock_clients,
                         SetLock.Request(request_id=rid, robot_id=robot, locked=locked,
                                         confirm_drop=confirm_drop),
                         observe=lambda state: bool(state.lock) == locked,
                         then=partial(self._lock_result, robot, locked, was))

    def _lock_result(self, robot, locked, was_released, accepted) -> None:
        if accepted:
            self._set_released(robot, not locked, "set_lock confirmed")
        elif accepted is False and not locked:
            self._set_released(robot, was_released, "the robot refused set_lock")
        # 결과 모름(None)이면 그대로 둔다: 풀렸을 수 있다

    def _charge_result(self, robot, accepted) -> None:
        # 충전은 충전 칸에 들어가는 것만 보여 주므로, 로봇이 받아들이면 관제가 충전을 끝낸다
        if accepted:
            self.core.end_charge(robot, "charge_end confirmed")

    def _set_released(self, robot, released, detail) -> None:
        if released:
            if robot not in self._released:
                self._released[robot] = self._boot_id(robot)
        else:
            self._released.pop(robot, None)
        if robot in self.core.traffic.robots:
            self.core.set_lock_released(robot, released, detail)
        # 양팔 묶음. 쥔 채 락 해제는 PAUSED로 이어 가고 목표 끝에 보류

    def _in_error(self, arm) -> bool:
        msg = self._arm_states.get(arm, (None,))[0]
        return msg is not None and msg.state == ArmState.STATE_ERROR

    def _paused(self, arm) -> bool:
        msg = self._arm_states.get(arm, (None,))[0]
        return msg is not None and msg.state == ArmState.STATE_PAUSED

    @staticmethod
    def _left_paused(state) -> bool:
        # 결과 모름은 PAUSED였던 팔이 PAUSED를 벗어나면 확정한다
        return state.state != ArmState.STATE_PAUSED

    @staticmethod
    def _left_error(state) -> bool:
        # 결과 모름은 ERROR였던 팔이 ERROR를 벗어나면 확정한다 (Phody DECIDE-5 제안)
        return state.state != ArmState.STATE_ERROR

    def _boot_id(self, robot) -> str:
        if robot in self._stand_arms:
            arm_msg = (self._stand_state or (None,))[0]
        else:
            arm_msg = self._arm_states.get(robot, (None,))[0]
        msg = self._pode_states.get(robot) or arm_msg
        return msg.boot_id if msg is not None else ""

    def _lock_facts(self, robot) -> Facts:
        """멈춤: Pode는 관제 goal이 없고 MOVING · DOCKING · RECOVERING이 아님, 팔은 IDLE · PAUSED · ERROR."""
        if robot in self.core.traffic.robots:
            msg = self._pode_states.get(robot)
            view = self.core.traffic.robot_view(robot)
            if msg is None or view.get("comm"):
                return Facts(False, why=f"no fresh state from {robot}")
            if msg.state in POD_MOVING:
                return Facts(False, why=f"{robot} is {msg.state}")
            if view.get("goal_id") is not None:
                return Facts(False, why=f"{robot} has goal {view['goal_id']}")
            return Facts(True)
        msg = self._fresh_lock_state(robot)
        if msg is None:
            source = "stand_state" if robot in self._stand_arms else "state"
            return Facts(False, why=f"no fresh {source} from {robot}")
        if msg.state not in ARM_STOPPED:
            return Facts(False, holding=bool(msg.holding), why=f"{robot} is {msg.state}")
        return Facts(True, holding=bool(msg.holding))

    def _observe_lock(self, robot, msg, stand=False) -> None:
        """RL 운영의 출고 팔: set_lock 확정과 다시 켜짐 판단은 stand_state만 쓰고, 가짜 출고 팔의
        /arm_ship/state(lock 늘 true)는 그 밖의 명령 확정에만 쓴다(A-12). 다른 로봇은 그대로."""
        only, skip = None, ()
        if robot in self._stand_arms:
            lock = {self._command("set_lock")}
            only, skip = (lock, ()) if stand else (None, lock)
        elif stand:
            return
        for client, future in self._robot_calls.observe(robot, msg, time.monotonic(),
                                                        only=only, skip=skip):
            client.remove_pending_request(future)
        if robot in self._stand_arms and not stand:
            return
        boot = self._released.get(robot)
        # 다시 켜진 로봇은 잠긴 채 시작한다 (RobotState.lock: 켜질 때 true)
        if boot is not None and msg.lock and msg.boot_id and msg.boot_id != boot:
            self._set_released(robot, False, "rebooted with the lock on")

    def _step_robot_calls(self) -> None:
        step = self._robot_calls.step(time.monotonic(), lambda client: client.service_is_ready())
        for client, future in step.drop:
            client.remove_pending_request(future)
        for key, client, request in step.send:
            future = client.call_async(request)
            self._robot_calls.track(key, future)
            future.add_done_callback(partial(self._post, self._robot_answered, key))

    def _robot_answered(self, key, future) -> None:
        try:
            reply = future.result()
        except Exception as exc:  # noqa: BLE001
            self.get_logger().warning(f"command {key} got no reply: {exc}")
            self._robot_calls.on_failed(key, future)
            return
        # 답을 받을 때의 마지막 상태로도 확정한다(상태가 답보다 먼저 바뀐 경우)
        target = self._robot_calls.target(key)
        view = self._arm_states.get(target, (None,))[0] if target else None
        for client, old in self._robot_calls.on_answer(key, future, reply.accepted,
                                                       reply.reason, reply.detail,
                                                       time.monotonic(), view):
            client.remove_pending_request(old)

    @_core_callback
    def _on_trip_command(self, key, request, response):
        """운반 건 명령 7개: 판단은 주문 쪽, 처리 직후 ReportCommand 한 번 (W-32)."""
        self._drain()
        command = self._command(key)

        def apply():
            if key == "force_ship":
                accepted, reason = self.core.force_ship(adapters.force_ship_args(request))
                return Reply(accepted, "" if accepted else reason)
            accepted, reason, detail = self.core.on_trip_command(
                command, request.trip_id, adapters.from_order_items(request.mark_missing))
            return Reply(accepted, "" if accepted else reason, detail)
        rid = _request_id(request)
        return _answer(response, rid, self._admin.local(command, rid, request.trip_id, apply))

    # ---- 주기 틱: 받은 사건 처리, 명령 내보내기, 취소 재시도, 주문 보고, 상태 발행 ----
    @_core_callback
    def _on_tick(self) -> None:
        started = time.monotonic()
        waiting = self._inbox.qsize()
        self._drain()
        self._step_robot_calls()
        now = self._now()
        if now > 0.0 and not self.silent():
            self._sync_modes(time.monotonic())
            self._step_mode_switch(time.monotonic())
            self._check_arms_lost()
            self._check_stand_ready()
            self._drop_stand_lost()
            self._check_dock_servers(time.monotonic())
            for command in self.core.tick():
                self._dispatch(command, now)
            # 코어가 낸 취소 · 타임아웃을 먼저 처리한 뒤 보낸다
            self._release_arm_goals()
            self._retry_cancels(now)
            self._step_recovery(time.monotonic())
            self._flush_reports(now)
            self._publish_snapshots(now)
        ended = time.monotonic()
        took = ended - started
        if took > self._tick_period_s and ended - self._slow_warned_at >= SLOW_TICK_WARN_S:
            self._slow_warned_at = ended
            self.get_logger().warning(
                f"tick took {took * 1000:.1f} ms, over the {self._tick_period_s * 1000:.0f} ms "
                f"period ({waiting} events waited, inbox peak {self._inbox.peak})")

    # ---- 운영 모드: set_mode 부르기, 모드가 다른 Pode · 팔을 코어에 알리기 ----
    def _sync_modes(self, now: float) -> None:
        mode = self._mode_sync.system_mode
        if mode is None and (self._mode_wait_logged_at is None
                             or now - self._mode_wait_logged_at >= MODE_WAIT_LOG_S):
            self._mode_wait_logged_at = now
            self.get_logger().info("MODE_WAIT no /system/mode yet: dispatch closed, "
                                   "no goals to the robots (IR-73)")
        # 비상정지 값을 아직 모르면 goal을 보내지 않는다(규칙 2). estop 노드 · 대역 없이 띄운 경우를 로그로 보인다
        if self._estop.value is None and (self._estop_wait_logged_at is None
                                          or now - self._estop_wait_logged_at >= ESTOP_WAIT_LOG_S):
            self._estop_wait_logged_at = now
            self.get_logger().info("ESTOP_WAIT no /safety/estop value yet: no goals to robots "
                                   "or arms")
        self._push_mode_waits()
        self._open_after_settle(now)
        missing = set(self._mode_sync.no_server)
        ready = lambda r: self._set_mode[r].service_is_ready()  # noqa: E731
        calls = self._mode_sync.due(now, ready)
        for robot in self._mode_sync.expired:
            old = self._mode_futures.pop(robot, None)
            if old is not None and not old.done():
                self._set_mode[robot].remove_pending_request(old)
        for robot, request_id in calls:
            client = self._set_mode[robot]
            old = self._mode_futures.pop(robot, None)
            if old is not None and not old.done():
                client.remove_pending_request(old)
            future = client.call_async(SetMode.Request(request_id=request_id, mode=mode))
            future.add_done_callback(partial(self._post, self._mode_answered, robot, request_id))
            self._mode_futures[robot] = future
        for robot in sorted(self._mode_sync.no_server - missing):
            self.get_logger().warning(f"{robot} has no set_mode server, mode {mode} not told")
        for robot, blocked, detail in self._mode_sync.changes():
            self.core.set_mode_blocked(robot, blocked, detail)
        for arm, blocked, detail in self._mode_sync.arm_changes():
            self.core.set_arm_mode_blocked(arm, blocked, detail)

    def _mode_answered(self, robot, request_id, future) -> None:
        try:
            reply = future.result()
        except Exception as exc:  # noqa: BLE001
            # 답이 없던 것으로 두어 같은 번호로 다시 보낸다 (IR-20)
            self.get_logger().warning(f"set_mode on {robot} failed: {exc}")
            return
        self._mode_sync.on_answer(robot, request_id)
        if not reply.accepted:
            self.get_logger().warning(
                f"{robot} refused mode: {reply.reason} {reply.detail}".rstrip())

    def _retry_cancels(self, now: float) -> None:
        params = self.core.params
        # 코어가 취소하지 않고 정한 결과 잃은 goal의 handle은 정하는 시간의 두 배 뒤 놓는다
        self._goals.drop_stale_lost(now, 2 * params.robot_timeout_settle_s)
        for server, goal_id in self._goals.retry_cancels(now, params.cancel_retry_s,
                                                         params.cancel_warn_after):
            waited = params.cancel_warn_after * params.cancel_retry_s
            detail = (f"goal {goal_id} on {server} has no result about {waited:.0f} s after it was "
                      "canceled; the cancel stays open while a result can still come")
            self._dispatch(EventOut("WARN", "CANCEL_UNCONFIRMED", detail, server), now)
        for robot, goal_id in self._goals.take_dropped():
            self.core.on_goal_lost(robot, goal_id)

    def _drop_reports(self, keys: list[int], result: str) -> None:
        # 답을 기다리던 요청을 버린다. 통신 기록에 버림 줄을 남기고(늦은 답은 줄을 늘리지 않음) 클라이언트에서도 지운다
        for key in keys:
            pending = self._pending.pop(key, None)
            if pending is not None:
                kind, future = pending
                self._comm.dropped(future, result)
                self._report_clients[kind].remove_pending_request(future)

    def _flush_reports(self, now: float) -> None:
        # IR-41: 응답 한도를 넘긴 요청은 그 클라이언트에서 버린다 (대기열이 다시 보낼 때를 정함)
        self._drop_reports(self._reports.expire(now), "TIMEOUT")
        ready = {kind: self._comm.ready(client, COMM_NAMES[kind])
                 for kind, client in self._report_clients.items()}
        for send in self._reports.due(now, ready):
            try:
                future = self._report_clients[send.kind].call_async(
                    _REQUEST[send.kind](send.payload))
            except Exception as exc:
                # 이 요청만 실패(답 없음)로 넘기고 같은 틱의 다른 보고는 계속 보낸다 (Codex 검토 4)
                self.get_logger().warning(f"{send.kind} report {send.key} was not sent: {exc}")
                self._reports.answer(send.key, now, None)
                continue
            self._pending[send.key] = (send.kind, future)
            future.add_done_callback(partial(self._post, self._report_answered, send))
            # 기록은 등록을 마친 뒤에 한다: 기록이 실패해도 요청 등록과 같은 틱의 다른 보고는 영향이 없다
            self._comm.sent(future, COMM_NAMES[send.kind], ref=comm_ref(send.kind, send.payload),
                            limit_ms=_COMM_LIMIT_MS)

    def _report_answered(self, send: Send, future) -> None:
        # _post로 코어 그룹에서 돈다. 한도를 넘겨 버린 요청의 늦은 답은 대기열이 무시한다
        self._pending.pop(send.key, None)
        now = self._now()
        epoch = 0
        reason = ""
        try:
            response = future.result()
            if send.kind == HELLO:
                accepted, epoch = adapters.hello_answer(response)
            elif send.kind == TRIP:
                accepted, reason = adapters.report_trip_answer(response)
            elif send.kind == COMMAND:
                # 브리지는 DB에 쓴 뒤 답한다. 처음 반영 · 같은 결과 다시 옴 · 늦은 결과는 모두
                # accepted=true이고(판정은 브리지 로그 · DB에만), false는 DB 오류 · 브리지 내부 예외뿐이다.
                # 그래서 false · 답 없음은 대기열이 포기하지 않고 같은 요청을 다시 보낸다
                accepted = adapters.report_command_accepted(response)
            elif send.kind == EVENT:
                # 브리지는 알림으로 띄우지 않는 코드 · 같은 event_id도 accepted=true로 답한다.
                # false는 DB 오류뿐이라 대기열이 같은 event_id로 다시 보낸다
                accepted = adapters.report_event_accepted(response)
            else:
                accepted, reason = adapters.report_answer(response)
        except Exception as exc:
            self.get_logger().warning(f"{send.kind} report {send.key} got no reply: {exc}")
            self._reports.answer(send.key, now, None)
            return
        if send.kind == ORDER:
            order_id = send.payload.order_id
            if accepted:
                self._not_ready_logged.discard(order_id)
            elif reason == NOT_READY and order_id not in self._not_ready_logged:
                self._not_ready_logged.add(order_id)
                self.get_logger().info(
                    f"ReportOrder {order_id} answered NOT_READY: central is not running yet, will send again")
        first = self._reports.epoch is None  # 처음 epoch를 받은 때만 INFO 한 줄
        refused = self._reports.answer(send.key, now, accepted, epoch, reason)
        for order_id, result in self._reports.take_applied():
            if result == LATE_REPORT:
                self.get_logger().warning(
                    f"ReportTrip {order_id} answered LATE_REPORT: not applied in DB, "
                    f"not sent to central (Q-29)")
            self.core.on_report_applied(order_id, result)
        if first and self._reports.epoch is not None:
            self.get_logger().info(
                f"bridge epoch {self._reports.epoch} (boot_id {self._fleet_boot_id})")
            # 처음 epoch를 받으면 열린 운반 건 목록을 부르기 시작한다 (RQ-F1). 목록 요청은 이 epoch를 싣는다.
            # 브리지는 자기가 준 최신 epoch와 다르면 INVALID_REQUEST로 거절한다(다른 fleet이 Hello한 경우)
            self._open_trips.start(self._reports.epoch, time.monotonic())
        if refused is not None:
            self._dispatch(EventOut("ERROR", "ORDER_REPORT_REFUSED",
                                    f"{refused.order_id} {refused.status} refused by central "
                                    f"{f'(reason={reason}) ' if reason else ''}"
                                    f"nobody will work or report it now",
                                    refused.robot), now)

    # ---- 재시작 복구: 열린 운반 건 목록 부르기 · 되살리기 · 바구니 확인 대기 (C-01 RQ-F1 · F-18) ----
    # fleet이 다시 켜지면 메모리에 있던 주문 상태(어느 Pode가 어느 운반 건을 들고 있었는지)가 모두 사라진다.
    # 그래서 켜진 직후에는 배정을 닫아 두고(GATE_RECOVERY) 아래 순서로 DB 쪽 사실을 다시 받아 온다.
    #   1. Hello 답으로 첫 epoch를 받으면(_report_answered) 목록 부르기를 시작한다.
    #   2. 주문 코어가 받아들인 주문판이 한 번이라도 와 있어야 첫 요청을 보낸다(_on_order_board → on_board).
    #      요청을 보내는 순간의 주문판을 그 요청에 묶는다: 목록에 없는 주문판 건 = 끝난 건으로 가르는 근거(F-1).
    #   3. 3초 안에 답이 없거나 거절되면 report_queue와 같은 간격(1 → 2 → 4 … 상한)으로 다시 부른다.
    #      INVALID_REQUEST(epoch 불일치)만 ERROR로 남긴다: 다른 fleet이 Hello해 epoch가 바뀌었을 수 있다(F-11).
    #   4. 목록을 받으면 운반 Pode의 첫 위치가 다 올 때까지 켜진 뒤(모드 전환 리셋 뒤에는 리셋한 뒤)
    #      startup_wait_s(10초)까지 기다린다(Ruling F12 · M2).
    #   5. 주문 코어에 되살리기 입력(recover_trips) → 바구니 확인 대기 표시 → GATE_RECOVERY를 지워 배정을 연다.
    #      코어가 목록을 거절하면 배정을 닫은 채 두고 ERROR 로그를 5초마다 낸다(Ruling F11, 다시 켜야 풀림).
    # 기다리는 동안 무엇을 기다리는지 RECOVERY_WAIT 로그를 바뀔 때 한 줄, 그 뒤 5초마다 낸다.
    # 이 로그들은 EventOut으로 내지 않는다(WARN 이상 사건은 모두 브리지로 가므로 기다림마다 내면 넘침).
    # 사람이 손대야 풀리는 막힘 둘(코어가 목록을 거절, 목록 요청이 INVALID_REQUEST)만 RECOVERY_BLOCKED(ERROR)
    # 사건을 복구 한 번에 한 번 내 관리자 알림으로 보인다(사용자 결정 2026-12-11, _recovery_blocked)
    def _step_recovery(self, now: float) -> None:
        """틱마다(코어 그룹): 시간 넘긴 요청 정리 → 보낼 때가 된 요청 보내기 → 첫 위치 기다림 판단 → 대기 로그."""
        caller = self._open_trips
        # 3초(REPORT_REPLY_LIMIT_S)를 넘긴 요청은 ListCaller가 실패로 셈하고 번호를 돌려준다.
        # 그 future를 rclpy 클라이언트에서도 지워야 답이 영영 안 와도 대기 목록에 쌓이지 않는다
        number = caller.expire(now)
        if number is not None:
            ask, future = self._list_pending or (None, None)
            if ask is not None and ask.number == number:
                self._list_client.remove_pending_request(future)
                self._list_pending = None
                self.get_logger().info(
                    f"list_open_trips epoch={ask.epoch} got no reply in "
                    f"{REPORT_REPLY_LIMIT_S:.0f} s, will ask again")
        # 시작 전 · 끝남 · 기다리는 요청 있음 · 주문판 없음 · 서버 없음 · 다시 부를 때 전이면 None
        ask = caller.due(now, self._list_client.service_is_ready())
        if ask is not None:
            try:
                future = self._list_client.call_async(adapters.list_open_trips_request(ask.epoch))
            except Exception as exc:
                self.get_logger().info(
                    f"list_open_trips epoch={ask.epoch} was not sent: {exc}, will ask again")
                caller.answer(ask.number, now, None)  # 보내지 못한 것도 실패로 셈해 간격을 늘린다
            else:
                self._list_pending = (ask, future)
                # 답은 받은 편지함 그룹에서 오므로 _post로 큐에 넣어 코어 그룹에서 처리한다 (IR-30)
                future.add_done_callback(partial(self._post, self._list_answered, ask))
        # 목록은 받았는데 첫 위치를 기다리는 중이면, 위치가 다 왔거나 시간이 지났는지 틱마다 본다
        if self._recovery_found is not None:
            self._try_finish_recovery(now)
        wait = self._recovery_wait(now)
        if wait is None:
            self._recovery_wait_logged_at, self._recovery_wait_kind = None, ""
        elif (self._recovery_wait_logged_at is None or wait[1] != self._recovery_wait_kind
              or now - self._recovery_wait_logged_at >= RECOVERY_WAIT_LOG_S):
            level, kind, line = wait
            self._recovery_wait_logged_at, self._recovery_wait_kind = now, kind
            # rclpy는 한 호출 자리에서 등급이 바뀌면 ValueError를 던지므로 등급마다 자리를 따로 둔다
            if level == "error":
                self.get_logger().error(f"RECOVERY_WAIT {kind}: {line}")
            else:
                self.get_logger().info(f"RECOVERY_WAIT {kind}: {line}")

    def _recovery_wait(self, now: float):
        """(로그 등급, 무엇을 기다리나, 글) 또는 None. 기다림이 바뀌면 바로 한 줄, 그 뒤 5초마다.

        무엇을 기다리나(kind)는 늦은 단계부터 본다:
        rejected(코어가 목록을 거절, ERROR) → pose(목록은 받고 첫 위치 기다림) →
        board(주문판을 아직 못 받음) · list(목록 답 기다림) → hello(아직 epoch 없음).
        복구가 끝났으면(GATE_RECOVERY 없음) None."""
        closed = "dispatch closed until the open trips are back (RQ-F1)"
        if self._recovery_rejected:
            return ("error", "rejected", "open trips were refused, dispatch stays closed; "
                    "check the order data and restart fleet (RQ-F1)")
        if self._recovery_found is not None:
            return "info", "pose", f"waiting for first pose of {self._pose_missing()}, {closed}"
        waiting = self._open_trips.waiting(now)
        if waiting:
            return "info", waiting, closed
        if GATE_RECOVERY in self._gate:  # 아직 Hello 답(첫 epoch)이 없어 목록 요청을 시작하지 못함 (Ruling F9)
            return "info", "hello", f"no bridge epoch yet, {closed}"
        return None

    def _pose_missing(self) -> list[str]:
        """켜진 뒤 LOCALIZING이 아닌 위치를 한 번도 보고하지 않은 운반 Pode (청소 로봇은 세지 않음)."""
        return [robot for robot in self._transports if robot not in self._first_pose]

    def _try_finish_recovery(self, now: float) -> None:
        # 첫 위치가 없는 운반 Pode가 있으면 켜진 지(모드 전환 뒤에는 리셋한 지) startup_wait_s까지 기다린다.
        # 지나면 위치 없음 = 확인 대기.
        # 목록 답이 먼저 와도 Pode 위치를 모르면 "대기 자리에 있나"를 가를 수 없어서 기다린다(Ruling F12).
        # 꺼진 Pode가 있으면 배정이 그만큼(최대 10초) 늦게 열린다
        found, epoch = self._recovery_found
        if self._pose_missing() and now - self._pose_wait_from < self.core.params.startup_wait_s:
            return
        self._recovery_found = None
        self._finish_recovery(found, epoch)

    def _list_answered(self, ask, future) -> None:
        # _post로 코어 그룹에서 돈다. 시간을 넘겨 버린 요청의 늦은 답은 ListCaller가 번호로 버린다.
        # current: 이 답이 지금 기다리는 요청의 답인가. 아니면(이미 시간 넘김 처리) 로그도 남기지 않는다
        current = self._list_pending is not None and self._list_pending[0].number == ask.number
        if current:
            self._list_pending = None
        now = time.monotonic()
        trips = []
        try:
            accepted, reason, trips = adapters.list_open_trips_answer(future.result())
        except Exception as exc:  # noqa: BLE001
            accepted, reason = None, ""
            if current:
                self.get_logger().info(
                    f"list_open_trips epoch={ask.epoch} got no reply: {exc}, will ask again")
        if current and accepted is False:
            if reason == "INVALID_REQUEST":
                self.get_logger().error(
                    f"list_open_trips epoch={ask.epoch} refused INVALID_REQUEST: another fleet "
                    "may have said Hello; check there is one fleet process and restart it (F-11)")
                # 세대 번호가 어긋난 채로는 다시 불러도 풀리지 않는다: 계속 부르되 알림은 한 번
                self._recovery_blocked("invalid_request", ask.epoch)
            else:
                self.get_logger().info(
                    f"list_open_trips epoch={ask.epoch} refused {reason}, will ask again")
        # accepted가 True면 묶어 둔 주문판과 목록을 Recovered로 돌려받는다. False · None이면 다시 부를 때를 잡는다
        found = self._open_trips.answer(ask.number, now, accepted, trips if accepted else ())
        if found is not None:
            self._recovery_found = (found, ask.epoch)
            self._try_finish_recovery(now)

    def _finish_recovery(self, found: Recovered, epoch: int | None = None) -> None:
        """되살리기 입력 → 바구니 확인 대기 표시 → 배정 열기 순서. recovery는 앞 둘을 넣은 뒤에만 지운다.
        주문 코어가 되살리기를 거절하면 표시도 걸지 않고 배정을 닫아 둔다(목록도 다시 부르지 않음, Ruling F11).

        순서가 중요하다: 배정을 먼저 열면 확인 대기 표시가 걸리기 전의 틱에서 바구니에 무엇이 들었는지
        모르는 Pode가 새 운반 건을 받을 수 있다. 한 콜백 안에서 셋을 잇달아 하므로 그 사이에 틱이 끼지 않는다.

        바구니 확인 대기(F-18)를 거는 Pode:
        - 되살린 HELD 건이 이름을 댄 운반 Pode: 담다가 멈춘 바구니를 들고 있을 수 있다.
        - 첫 위치가 대기 · 충전 자리 밖인 운반 Pode: 출고대를 오가거나 작업대에 서 있던 중이라
          바구니가 비었는지 알 수 없다.
        - 첫 위치가 없는 운반 Pode: 어디 있는지 모른다.
        표시된 Pode는 새 호출만 받지 않고, 관리자가 바구니를 확인한 뒤 [다시 투입]하면 풀린다
        (FleetManager.reinstate의 확인 대기 길)."""
        trips = adapters.open_trips_in(found.trips)
        if not self.core.recover_trips(found.board_ids, trips):
            self._recovery_rejected = True
            self._recovery_blocked("rejected", self._reports.epoch if epoch is None else epoch,
                                   f" open_trips={len(trips)}")
            return
        # 확인 대기(F-18): 되살린 HELD 건의 Pode, 첫 위치가 대기 · 충전 자리 밖이거나 없는 운반 Pode
        check = set()
        for t in trips:
            if t.status != HELD:
                continue
            if t.robot_id in self._transports:
                check.add(t.robot_id)
            elif t.robot_id:  # 로봇에서 떨어진 보류(robot_id 빈 값)는 정상이라 조용히 건너뜀
                self.get_logger().warning(
                    f"recovered HELD trip {t.trip_id} names {t.robot_id!r}, not a transport Pode "
                    "here; no basket check for it")
        # 대기 자리 안인지는 도착 판정과 같은 허용 거리로 가른다
        tolerance = self.core.params.arrival_tolerance_m
        for robot in self._transports:
            pose = self._first_pose.get(robot)
            if pose is None or outside_rest_spot(self.site, *pose, tolerance):
                check.add(robot)
        for robot in sorted(check):
            self.core.set_basket_check(robot, True)
        self._check_stand_locks()
        # GATE_RECOVERY만 지운다. 모드를 아직 못 받았거나(GATE_MODE) 모드 전환 중이면(GATE_MODE_SWITCH,
        # 다음 틱 _step_mode_switch가 지움) 배정은 그대로 닫혀 있다
        self._gate.discard(GATE_RECOVERY)
        self.core.set_dispatch_gate(self._gate)
        shown = self._reports.epoch if epoch is None else epoch
        # 모드 전환 중이면 되살리기가 들어갔음을 알린다(다음 틱에 mode_switch를 지움). 아니면 무시됨
        self._switch.on_recovered(shown, len(trips))
        state = f"closed by {', '.join(sorted(self._gate))}" if self._gate else "opens"
        self.get_logger().info(
            f"recovered epoch {shown}: {len(trips)} open trips, basket check {sorted(check)}, "
            f"dispatch {state}")

    def _check_stand_locks(self) -> None:
        """재시작 복구: RL 운영 출고 팔의 락을 stand_state로 맞춘다. 없거나 오래됐으면 경고만 하고,
        새 값이 오면 _on_stand_state가 맞춘다. 그 전까지 락 명령은 NOT_READY, 확정도 하지 않는다."""
        for arm in sorted(self._stand_unsynced):
            msg = self._fresh_lock_state(arm)
            if msg is not None:
                if self._robot_calls.pending(self._command("set_lock"), arm) is None:
                    self._sync_stand_lock(arm, msg)
            elif arm not in self._stand_warned:
                self._stand_warned.add(arm)
                self.get_logger().warning(
                    f"{arm} lock unknown at recovery: no fresh stand_state; "
                    "set_lock waits for it")

    def _recovery_blocked(self, cause: str, epoch, extra: str = "") -> None:
        """복구가 막혀 배정이 닫힌 채 남을 때 RECOVERY_BLOCKED(ERROR)를 복구 한 번에 한 번 낸다.

        cause: rejected = 주문 코어가 목록을 거절(같은 건 두 번 등, fleet을 다시 켜야 풀림, Ruling F11),
               invalid_request = 목록 요청의 세대 번호가 브리지와 다름(다른 fleet이 Hello했을 수 있음, F-11).
        detail은 MODE_SWITCHED처럼 키=값: "cause=rejected epoch=3 open_trips=2".
        모드 전환 리셋은 새 복구라 다시 낼 수 있다(_reset_for_switch가 표시를 지움).
        """
        if self._recovery_blocked_sent:
            return
        self._recovery_blocked_sent = True
        self._dispatch(EventOut("ERROR", RECOVERY_BLOCKED, f"cause={cause} epoch={epoch}{extra}"),
                       self._now())

    def _publish_snapshots(self, now: float) -> None:
        zones = self.core.zones_view()
        if self.core.traffic.everyone_placed and zones != self._last_zones:
            self._last_zones = zones
            self._zones_pub.publish(adapters.zones_to_msg(zones, now))
        assignments = self.core.assignments_view()
        if assignments != self._last_assignments:
            self._last_assignments = assignments
            self._assignments_pub.publish(adapters.assignments_to_msg(assignments, now))

    @_core_callback
    def _publish_heartbeat(self) -> None:
        if not self.silent() and self.core.traffic.everyone_placed:
            self._heartbeat_pub.publish(Header(stamp=self.get_clock().now().to_msg(),
                                               frame_id=self.get_name()))

    @_core_callback
    def _publish_robots(self) -> None:
        now = self._now()
        if now > 0.0:
            self._robots_pub.publish(adapters.robots_to_msg(
                self.core.robots_view(), now, self._pode_states, self._arm_rows()))

    # ---- 코어 명령 처리: 액션, 막힘 지점 확인, 취소, 주문 보고, 사건 ----
    def _dispatch(self, command, now: float) -> None:
        # 마지막 입구(Critical 1): 정지 · 값 모름 · 해제 뒤 PAUSE 동안 goal은 보내지 않는다.
        # 코어가 먼저 막으므로(set_estop) 여기 오면 코어가 막음 중 goal을 낸 것이다
        if isinstance(command, GOAL_COMMANDS) and self._estop.blocks_goals:
            self._goal_blocked(command, now)
            return
        match command:
            case MoveCmd():
                self._hold_replaced(command)
                self._send(self._move[command.robot], adapters.move_goal(command),
                           (command.robot, command.goal_id), self._move_done,
                           self._robot_rejected)
            case MoveOrderCmd():
                key = (command.robot, command.goal_id)
                self._hold_replaced(command)
                self._send(self._move[command.robot], adapters.move_order_goal(command), key,
                           self._move_done, self._robot_rejected,
                           feedback=partial(self._post, self._on_move_feedback, key))
            case DockCmd():
                key = (command.robot, command.goal_id)
                self._send(self._dock[command.robot], adapters.dock_goal(command), key,
                           self._dock_done, self._robot_rejected,
                           feedback=partial(self._post, self._on_dock_feedback, key))
            case RetreatCmd():
                self._send(self._retreat[command.robot], adapters.retreat_goal(command),
                           (command.robot, command.goal_id), self._retreat_done,
                           self._robot_rejected)
            case FillCmd() | SwapCmd():
                self._arm_goal_or_hold(command)
            case StandCmd():
                key = (command.trip_id, command.attempt)
                self._send(self._stand, adapters.stand_goal(command, self._fleet_boot_id), key,
                           self._stand_done, self._stand_rejected,
                           feedback=partial(self._post, self._on_stand_feedback, key))
            case StandCancelCmd():
                # 수락 전이면 수락되는 즉시 나간다(GoalTracker). 비상정지 중에도 막지 않는다
                self._goals.cancel((command.trip_id, command.attempt), now)
            case CheckClearCmd():
                self._ask_clear(command)
            case PaceCmd():
                # 로봇에 속도 상한을 보내는 인터페이스가 아직 없다. 켜도 로봇은 제 속도로 간다
                self.get_logger().warning("merge_slowdown has no robot interface yet: the speed "
                                          "limit is not sent", once=True)
            case CancelCmd():
                if not self._drop_held_arm_goal(command):
                    self._goals.cancel((command.robot, command.goal_id), now)
            case ReportTripCmd() | ReportOrderCmd():
                self._reports.add(command)
            case EventOut():
                self._events_pub.publish(adapters.event_to_msg(command, now))
                self._log_event(command)
                self._queue_event(command, now)

    def _goal_blocked(self, command, now: float) -> None:
        """막음 중 goal을 보내지 않고 끝낸다. 로봇 goal은 보내지 못한 것으로(교통 층이 잊음, P12),
        담기 · 교환은 사유 ESTOP 결과로(정지 판단으로 감), 세우기는 보내지 못한 것(REJECTED)으로."""
        if isinstance(command, StandCmd):
            self.get_logger().error(
                f"StandCmd {command.trip_id} attempt {command.attempt} came while the emergency "
                f"stop blocks goals (value {self._estop.value}); not sent")
            self._stand_rejected((command.trip_id, command.attempt))
            return
        self.get_logger().error(
            f"{type(command).__name__} {command.goal_id} for {command.robot} came while the "
            f"emergency stop blocks goals (value {self._estop.value}); not sent")
        if isinstance(command, SwapCmd):
            self.core.on_swap_result(command.goal_id, False, False, False, RESULT_ESTOP)
        elif isinstance(command, FillCmd):
            self.core.on_fill_result(command.goal_id, False, {}, {}, RESULT_ESTOP)
        else:
            # 취소를 뺀 새 이동이면 _send의 서버 없음 길처럼 그 앞 이동 goal을 취소한다
            for goal_id in getattr(command, "replaces", ()) or ():
                self._goals.cancel((command.robot, goal_id), now)
            self.core.on_goal_not_sent(command.robot, command.goal_id)

    # ---- 담기 · 교환: 그 팔이 시스템 모드를 보고하기 전에는 보내지 않는다 (IR-72, PI-20, RQ-F2) ----
    def _arms_waiting(self, command) -> list[str]:
        arms = (command.arm,) if isinstance(command, SwapCmd) else (
            self.site.stations[command.station_id].arms)
        return [arm for arm in arms if not self._mode_sync.settled(arm)]

    def _arm_goal_or_hold(self, command) -> None:
        waiting = self._arms_waiting(command)
        if not waiting:
            self._send_arm_goal(command)
            return
        self._held_arm_goals.append(command)
        self.core.on_arm_goal_held(command.goal_id, True)  # 들고 있는 동안 시간 초과를 세지 않는다
        kind = "swap" if isinstance(command, SwapCmd) else "fill"
        self.get_logger().info(
            f"{kind} goal {command.goal_id} waits until {', '.join(waiting)} report mode "
            f"{self._mode_sync.system_mode}")

    def _release_arm_goals(self) -> None:
        # 비상정지 막음 중에는 들고 있는 goal도 보내지 않는다(정지 때 버리므로 보통 비어 있음)
        if not self._held_arm_goals or self._estop.blocks_goals:
            return
        # 팔 ERROR · 초기화로 코어가 이미 포기한 목표는 취소 명령 없이 버린다
        for command in self._held_arm_goals:
            if not self.core.arm.holds(command.goal_id):
                self.get_logger().info(f"held arm goal {command.goal_id} dropped: "
                                       "the core gave the job up")
        live = [c for c in self._held_arm_goals if self.core.arm.holds(c.goal_id)]
        ready = [c for c in live if not self._arms_waiting(c)]
        self._held_arm_goals = [c for c in live if all(c is not r for r in ready)]
        for command in ready:
            self.core.on_arm_goal_held(command.goal_id, False)
            self._send_arm_goal(command)

    def _send_arm_goal(self, command) -> None:
        if isinstance(command, SwapCmd):
            self._send(self._swap[command.station_id], adapters.swap_goal(command),
                       (command.arm, command.goal_id), self._swap_done, self._swap_rejected)
        else:
            self._send_fill(command)

    def _send_fill(self, command) -> None:
        server = self.site.stations[command.station_id].server
        key = (server, command.goal_id)
        self._send(self._fill[command.station_id], adapters.fill_goal(command), key,
                   self._fill_done, self._fill_rejected,
                   feedback=partial(self._post, self._on_fill_feedback, key))

    def _drop_held_arm_goals(self, reason: str) -> None:
        """들고 있던 담기 · 교환 goal을 모두 보내지 않고 reason 결과로 끝낸다(취소 명령 없음, 비상정지)."""
        held, self._held_arm_goals = self._held_arm_goals, []
        for command in held:
            self.get_logger().info(f"held arm goal {command.goal_id} dropped: {reason}")
            if isinstance(command, SwapCmd):
                self.core.on_swap_result(command.goal_id, False, False, False, reason)
            else:
                self.core.on_fill_result(command.goal_id, False, {}, {}, reason)

    def _drop_held_arm_goal(self, command) -> bool:
        """보내기 전에 취소된 담기 · 교환 목표는 버리고 취소된 결과로 끝낸다."""
        for held in self._held_arm_goals:
            swap = isinstance(held, SwapCmd)
            server = held.arm if swap else self.site.stations[held.station_id].server
            if (server, held.goal_id) == (command.robot, command.goal_id):
                self._held_arm_goals.remove(held)
                if swap:
                    self.core.on_swap_result(held.goal_id, False, False, False, CANCELED)
                else:
                    self.core.on_fill_result(held.goal_id, False, {}, {}, CANCELED)
                return True
        return False

    def report_command(self, request_id: str, command: str, target: str, result: str,
                       reason: str = "", detail: str = "") -> None:
        """관리 명령 결과를 남기고 브리지에 ReportCommand로 보낸다. 코어 그룹에서만 부른다.

        - 부르는 곳: 관리 명령 판단(AdminCommands) · 로봇 부르기(RobotCalls) · [복구] 처리.
          로봇에 보내지 않는 명령도 처리 직후 한 번 부른다(IR-60).
        - 같은 request_id로 잠정 결과(UNCONFIRMED) 뒤에 최종 결과가 다시 올 수 있다.
          대기열은 request_id마다 칸 하나라, 보내는 중이면 최종 결과를 기다리는 자리에 두었다가
          앞 요청의 답이 온 뒤에 보낸다.
        - stamp는 여기서 한 번 정한다(결과가 생긴 시각). 다시 보낼 때도 바꾸지 않는다.
        - 빈 request_id는 대기열이 받지 않는다(브리지가 기록할 수 없음). 로그에는 남는다.
        """
        self.command_reports.append((request_id, command, target, result, reason, detail))
        self.get_logger().info(
            f"command {command} {request_id} on {target}: {result} {reason} {detail}".rstrip())
        # 보내기는 _flush_reports가 Hello 뒤에 한다(보고 대기열, report_queue.py 머리 설명)
        self._reports.add_command(CommandReport(
            request_id, command, target, result, reason, detail, self._now()))

    def _ask_clear(self, command) -> None:
        client = self._check_clear[command.robot]
        if not client.service_is_ready():
            self.core.on_clear_check(command.robot, command.check_id, NO_ANSWER)
            return
        try:
            future = client.call_async(adapters.check_clear_request(command))
        except Exception as exc:
            self.get_logger().warning(f"check_clear on {command.robot} was not sent: {exc}")
            self.core.on_clear_check(command.robot, command.check_id, NO_ANSWER)
            return
        future.add_done_callback(partial(self._post, self._clear_answered, command))

    def _clear_answered(self, command, future) -> None:
        try:
            answer = adapters.check_clear_answer(future.result())
        except Exception as exc:
            self.get_logger().warning(f"check_clear on {command.robot} got no reply: {exc}")
            answer = NO_ANSWER
        self.core.on_clear_check(command.robot, command.check_id, answer)

    def _queue_event(self, event, now: float) -> None:
        """WARN 이상 사건과 MODE_SWITCHED(INFO)를 ReportEvent 대기열에 넣는다 (C-09a). event_id는 여기서 한 번 만든다."""
        if event.level not in EVENT_REPORT_LEVELS and event.code not in EVENT_REPORT_CODES:
            return
        dropped = self._reports.add_event(EventReport(
            str(uuid.uuid4()), event.level, event.robot or adapters.SOURCE, event.code,
            event.robot, event.trip_id, event.detail, now))
        if dropped:
            self.get_logger().warning(
                f"event queue is full, dropped {len(dropped)} unsent event(s): {dropped}")

    def _log_event(self, event) -> None:
        text = f"{event.code} {event.detail}"
        if event.level == "ERROR":
            self.get_logger().error(text)
        elif event.level == "WARN":
            self.get_logger().warning(text)
        else:
            self.get_logger().info(text)

    # ---- 액션 goal 보내기와 feedback, 수락, 결과 받기 ----
    def _on_move_feedback(self, key, msg) -> None:
        self.core.on_move_feedback(key[0], key[1], *adapters.move_feedback(msg.feedback))

    def _on_dock_feedback(self, key, msg) -> None:
        self.core.on_dock_feedback(key[0], key[1], msg.feedback.phase)

    def _on_stand_feedback(self, key, msg) -> None:
        self.core.on_stand_feedback(key[0], key[1], msg.feedback.phase)

    def _on_fill_feedback(self, key, msg) -> None:
        # key[1] = goal_id. 메시지 → 값 바꾸기는 adapters.fill_feedback 한 곳에 둔다(종류별 placed 포함)
        self.core.on_fill_feedback(key[1], *adapters.fill_feedback(msg.feedback))

    # ---- 취소를 뺀 새 이동이 못 가면 그 앞 이동 goal을 그때 취소한다 ----
    def _hold_replaced(self, command) -> None:
        if command.replaces:
            self._replaced[(command.robot, command.goal_id)] = command.replaces

    def _cancel_replaced(self, key) -> None:
        now = self._now()
        for goal_id in self._replaced.pop(key, ()):
            self._goals.cancel((key[0], goal_id), now)

    def _send(self, client, goal, key, on_result, on_rejected, feedback=None) -> None:
        if not client.server_is_ready():
            self._cancel_replaced(key)
            if on_rejected == self._robot_rejected:
                self.core.on_goal_not_sent(key[0], key[1])
            else:
                on_rejected(key)
            return
        self._goals.sent(key)
        try:
            future = (client.send_goal_async(goal, feedback_callback=feedback) if feedback
                      else client.send_goal_async(goal))
        except Exception:
            self._cancel_replaced(key)
            raise
        future.add_done_callback(
            partial(self._post, self._goal_response, key, on_result, on_rejected))

    def _goal_response(self, key, on_result, on_rejected, future) -> None:
        try:
            handle = future.result()
        except Exception as exc:
            self.get_logger().error(f"goal {key} failed to send: {exc}")
            self._goals.finished(key)
            self._cancel_replaced(key)
            on_rejected(key)
            return
        if not handle.accepted:
            self._goals.finished(key)
            self._cancel_replaced(key)
            on_rejected(key)
            return
        self._replaced.pop(key, None)
        self._goals.accepted(key, handle)
        handle.get_result_async().add_done_callback(
            partial(self._post, self._goal_result, key, on_result, on_rejected))

    def _goal_result(self, key, on_result, on_rejected, future) -> None:
        try:
            result = adapters.goal_result(future.result())
        except Exception as exc:
            self.get_logger().error(f"goal {key} lost its result: {exc}")
            if on_rejected == self._stand_rejected:
                self._stand_result_lost(key)
                return
            if on_rejected == self._robot_rejected and self._goals.canceling(key):
                self._goals.lost(key)
                return
            if on_rejected == self._robot_rejected:
                # 받아들인 로봇 goal의 결과를 잃음은 거절이 아니라 결과 모름(IR-62). 취소할 handle은 쥔다
                self._goals.result_lost(key)
                self.core.on_goal_lost(key[0], key[1])
                return
            self._goals.finished(key)
            on_rejected(key)
            return
        self._goals.finished(key)
        on_result(key, result)

    # ---- 받아들인 세우기의 결과를 잃음: 팔이 아직 돌 수 있어 거절이 아니라 결과 모름 ----
    def _stand_result_lost(self, key) -> None:
        """그 핸들에 취소를 보내고 코어에 NO_RESULT. 핸들은 취소 답이 오거나 arm_cancel_wait_s 뒤 놓는다."""
        handle = self._goals.handle(key)
        if handle is not None:
            handle.cancel_goal_async().add_done_callback(
                partial(self._post, self._stand_cancel_answered, key))
        self._stand_lost[key] = time.monotonic() + self.core.params.arm_cancel_wait_s
        self.core.on_stand_result(key[0], key[1], False, "NO_RESULT", "", False)

    def _stand_cancel_answered(self, key, future) -> None:
        self._release_stand(key)

    def _release_stand(self, key) -> None:
        if self._stand_lost.pop(key, None) is not None:
            self._goals.finished(key)

    # ---- 액션 거절과 결과를 코어에 전달 ----
    def _robot_rejected(self, key) -> None:
        self.core.on_goal_rejected(key[0], key[1])

    def _fill_rejected(self, key) -> None:
        self.core.on_fill_result(key[1], False, {}, {}, "REJECTED")

    def _swap_rejected(self, key) -> None:
        self.core.on_swap_result(key[1], False, False, False, "REJECTED")

    def _stand_rejected(self, key) -> None:
        # 보내지 못함 · 명시적 거절: 팔은 움직이지 않았다
        self.core.on_stand_result(key[0], key[1], False, "REJECTED", "PLATE", False)

    def _move_done(self, key, result) -> None:
        self.core.on_move_result(key[0], key[1], *adapters.move_result(result))

    def _retreat_done(self, key, result) -> None:
        handler = getattr(self.core, "on_retreat_result", None)
        if handler is None:
            self.get_logger().warning(f"retreat {key} ended but the core has no "
                                      "on_retreat_result; result dropped")
            return
        handler(key[0], key[1], *adapters.retreat_result(result))

    def _dock_done(self, key, result) -> None:
        self.core.on_dock_result(key[0], key[1], *adapters.dock_result(result))

    def _fill_done(self, key, result) -> None:
        self.core.on_fill_result(key[1], *adapters.fill_result(result))

    def _swap_done(self, key, result) -> None:
        self.core.on_swap_result(key[1], *adapters.swap_result(result))

    def _stand_done(self, key, result) -> None:
        self.core.on_stand_result(key[0], key[1], *adapters.stand_result(result))


def _request_id(request) -> str:
    """IR-20: 번호가 없는 요청은 새 번호를 붙여 따로 다룬다 (응답에 실어 돌려준다)."""
    return request.request_id or str(uuid.uuid4())


def _joined(ends) -> tuple[str, str, str]:
    """팔마다 끝 상태를 하나로: 거절 > 시간 초과 > 받음."""
    for result in (REJECTED, TIMEOUT):
        bad = [(arm, end) for arm, end in sorted(ends.items()) if end[0] == result]
        if bad:
            return result, bad[0][1][1], "; ".join(f"{arm}: {end[2]}" for arm, end in bad)
    return ACCEPTED, "", ""


def _answer(response, request_id, reply):
    """관리 명령 공통 응답 (명세 4.4)."""
    response.accepted, response.reason = reply.accepted, reply.reason
    response.request_id, response.detail = str(request_id), reply.detail
    return response


# ---- 노드 실행 진입점 ----
def make_executor() -> MultiThreadedExecutor:
    """IR-30: 코어 그룹과 받은 편지함 그룹이 따로 돌도록 여러 스레드로 돈다."""
    return MultiThreadedExecutor(num_threads=4)


def main() -> None:
    parser = argparse.ArgumentParser(description="The FMS node.")
    parser.add_argument("--record", default=None, metavar="PATH",
                        help="keep a record for tools/replay.py, one JSON line per input")
    args = parser.parse_args(remove_ros_args()[1:])
    rclpy.init()
    node = FleetManagerNode(record=args.record)
    executor = make_executor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    except Exception:
        if rclpy.ok():
            raise
    finally:
        executor.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
