# ---- 브리지 노드: /system/mode 발행, /central/state 지켜보기, DB 준비 뒤 서버들 ----
from __future__ import annotations

import time
import traceback
from collections.abc import Callable

from ament_index_python.packages import get_package_share_directory
from fleet_core.common.comm_log import CommLog
from fleet_core.common.contract import load_contract, to_ros_qos
from fleet_interfaces.msg import CentralState, EStop, RobotStatusArray, SystemMode
from fleet_interfaces.srv import Hello, ListOpenTrips, ReportCommand, ReportEvent, ReportTrip
from psycopg_pool import ConnectionPool
from rcl_interfaces.msg import ParameterDescriptor
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.exceptions import ParameterException
from rclpy.node import Node
from rclpy.parameter import Parameter

from service_bridge.core.board_trips import list_board_trips, list_open_trips
from service_bridge.core.central_watch import VIEW_LOST, CentralWatch, record_central_restart
from service_bridge.core.admin_commands import SEND_WINDOW_SEC
from service_bridge.core.db import DbHolder
from service_bridge.core.estop import EStopState
from service_bridge.core.commands import apply_command
from service_bridge.core.fleet_events import apply_event, mode_switched_of
from service_bridge.core.hello import apply_hello
from service_bridge.core.reports import apply_report
from service_bridge.ros import convert
from service_bridge.ros.command_sender import CommandSender
from service_bridge.ros.dispatcher import Dispatcher
from service_bridge.ros.run_mode_sender import RunModeSender

MODES = (SystemMode.MODE_NORMAL, SystemMode.MODE_TEST)
REQUEST_BUDGET_SEC = 2.5   # 요청 마감 = 받은 시각 + 2.5초 (fleet 호출 한도 3초보다 짧게)
DB_PROBE_PERIOD_SEC = 0.5  # DB 첫 연결 확인 주기
DB_PROBE_TIMEOUT_SEC = 0.2  # 실행기 스레드를 오래 잡지 않게 짧게
# 메시지가 끊겨 LOST로 바뀌는 것은 받는 콜백이 없으니 주기적으로 본다 (신선함 한도 3초보다 짧게)
CENTRAL_CHECK_SEC = 1.0
CENTRAL_DB_TIMEOUT_SEC = 1.0  # 재시작 기록 한 번: 드문 일이라 넘기기보다 조금 길게 기다린다
SWITCH_TICK_SEC = 1.0  # 모드 전환 절차 타이머(② 기다림 · ④ · ⑥ 판정, 7회차 C-15 TM-03)


# ---- 노드 만들기와 켜질 때 순서 ----
class BridgeNode(Node):
    def __init__(self, db: DbHolder | ConnectionPool,
                 on_robots: Callable[[list[dict]], None] | None = None,
                 on_central: Callable[[str], None] | None = None,
                 on_run_mode: Callable[[str, bool], None] | None = None,
                 command_window_s: float = SEND_WINDOW_SEC,
                 estop_state: EStopState | None = None, **kwargs):
        """db: DB 쥐개(모드별 묶음). 풀 하나를 주면(옛 시험) 그 풀 하나짜리 쥐개로 감싼다.
        켤 때 모드(매개변수 mode)로 db.start를 부른다.
        on_central: 보이는 central 상태(CONNECTING · SYNCING · RUNNING · LOST)가 바뀔 때 부름.
        on_run_mode: (DB 작업 모드, central 반영 여부)가 바뀔 때 부름.
        command_window_s: 관리 명령을 보내 보는 창(초). 시험이 줄여 쓴다.
        estop_state: 비상정지 값 칸(웹과 함께 씀). 없으면 새로 만든다."""
        super().__init__("service_bridge", **kwargs)
        if not isinstance(db, DbHolder):
            db = DbHolder.fixed(db, db, db.conninfo)
        self._db = db
        self._on_robots = on_robots
        self._on_central = on_central
        self._on_run_mode = on_run_mode
        self._run_mode_sender: RunModeSender | None = None
        self._central = CentralWatch()
        self._central_view = VIEW_LOST  # 마지막으로 알린 값 (_central_group 안에서만 바꿈)
        self._dispatcher: Dispatcher | None = None
        self._command_sender: CommandSender | None = None
        self._command_window_s = command_window_s
        self._switcher = None       # 모드 전환기(attach_switcher). 없으면 MODE_SWITCHED는 로그만
        self._switch_timer = None
        # 켤 때 모드(P4). 그 뒤의 모드는 쥐개가 쥔다(전환 ④의 swap)
        self._db.start(self._read_mode())
        self._estop_state = estop_state if estop_state is not None else EStopState()
        # 화면이 비상정지 장치에 부를 주소 전체(예 http://localhost:8100/estop). 비면 쓰지 않음
        self.declare_parameter("estop_url", "")
        # 통신 로그: 세 보내는 객체가 함께 쓴다 (끌 때 destroy_node에서 비운다)
        self._comm = CommLog(self, mode=lambda: self._db.current().mode)
        self._contract = load_contract(
            get_package_share_directory("fleet_interfaces") + "/contract.yaml")
        self._services = []

        # 1. DB와 상관없이 바로 모드 발행 (LATCHED, 바뀌는 때는 전환 ⑥의 publish_mode뿐)
        self._mode_pub = self.create_publisher(
            SystemMode, self._contract.name("system_mode"),
            to_ros_qos(self._contract.qos("system_mode")))
        self.publish_mode()

        # 로봇 상태 구독 (DB와 무관, LATCHED라 늦게 켜져도 마지막 값을 받음)
        self._robots_sub = self.create_subscription(
            RobotStatusArray, self._contract.name("robots"), self._on_robots_msg,
            to_ros_qos(self._contract.qos("robots")),
            callback_group=MutuallyExclusiveCallbackGroup())

        # central 상태 구독 (DB와 무관). 구독 · 확인 타이머는 한 그룹: _central_view를 하나씩 바꿈
        self._central_group = MutuallyExclusiveCallbackGroup()
        self._central_sub = self.create_subscription(
            CentralState, self._contract.name("central_state"), self._on_central_msg,
            to_ros_qos(self._contract.qos("central_state")), callback_group=self._central_group)
        self._central_timer = self.create_timer(
            CENTRAL_CHECK_SEC, self._check_central, callback_group=self._central_group)

        # 비상정지 값 구독 (LATCHED, DB와 무관). 메모리 먼저, DB 기록은 1 s 확인이 함
        self._estop_sub = self.create_subscription(
            EStop, self._contract.name("estop"), self._on_estop_msg,
            to_ros_qos(self._contract.qos("estop")),
            callback_group=MutuallyExclusiveCallbackGroup())

        # 2. DB 첫 연결이 될 때까지 확인. 되면 3 · 4 · 5.
        # 서버가 없는 동안 fleet은 시간 초과 뒤 다시 보내므로 잃는 보고가 없다
        self._probe_timer = self.create_timer(DB_PROBE_PERIOD_SEC, self._probe_db)

    # 기본값 없는 필수 매개변수: 빠지거나 NORMAL · TEST가 아니면 켜지지 않는다
    def _read_mode(self) -> str:
        try:
            self.declare_parameter(
                "mode", Parameter.Type.STRING,
                ParameterDescriptor(description="운영 모드 NORMAL · TEST (기본값 없음)"))
            mode = self.get_parameter("mode").value
        except ParameterException as e:
            raise ValueError(f"매개변수 mode가 없거나 잘못됨: {e}") from e
        if mode not in MODES:
            raise ValueError(f"매개변수 mode는 NORMAL · TEST 중 하나여야 함: {mode!r}")
        return mode

    def _probe_db(self) -> None:
        if self._probe_timer is None:
            return
        pool = self._db.current().bundle.bridge_pool  # 한 번 읽은 값을 끝까지 (P7)
        try:
            with pool.connection(timeout=DB_PROBE_TIMEOUT_SEC) as conn:
                conn.execute("select 1")
                sessions = conn.execute(
                    "select node, epoch, boot_id, hello_at from bridge_session order by node"
                ).fetchall()
        except Exception as e:  # 아직 DB 없음: 다음 주기에 다시
            self.get_logger().warn(f"DB 연결 대기 중: {e}", throttle_duration_sec=5.0)
            return
        # 3. 브리지 재시작은 fleet 재시작이 아님: epoch · HELD는 건드리지 않고 기록만
        if not sessions:
            self.get_logger().info("bridge_session 비어 있음")
        for node, epoch, boot_id, hello_at in sessions:
            self.get_logger().info(
                f"bridge_session node={node} epoch={epoch} boot_id={boot_id} hello_at={hello_at}")
        # 4. 서버. 각자 MutuallyExclusive 그룹이라 Hello와 보고는 서로 막지 않고,
        # 같은 서버의 요청은 하나씩 처리된다. 실행기 스레드 4개는 풀 크기와 같다(main.py)
        self._services = [
            self.create_service(
                Hello, self._contract.name("hello"), self._on_hello,
                callback_group=MutuallyExclusiveCallbackGroup()),
            self.create_service(
                ReportTrip, self._contract.name("report_trip"), self._on_report,
                callback_group=MutuallyExclusiveCallbackGroup()),
            self.create_service(
                ReportCommand, self._contract.name("report_command"), self._on_command,
                callback_group=MutuallyExclusiveCallbackGroup()),
            # fleet WARN 이상 사건 → 관리자 알림 줄 (C-09a)
            self.create_service(
                ReportEvent, self._contract.name("report_event"), self._on_event,
                callback_group=MutuallyExclusiveCallbackGroup()),
            # fleet이 재시작 뒤 세대 번호로 부른다 (C-01, IR-71)
            self.create_service(
                ListOpenTrips, self._contract.name("list_open_trips"), self._on_list_open_trips,
                callback_group=MutuallyExclusiveCallbackGroup()),
            # central이 켜질 때 주문판을 다시 세우려고 부른다 (설계 6.3)
            self.create_service(
                ListOpenTrips, self._contract.name("list_board_trips"), self._on_list_board_trips,
                callback_group=MutuallyExclusiveCallbackGroup()),
        ]
        # 5. 운반 건 넘기기 시작: 켜질 때 남은 줄도 다시 보낸다
        self._dispatcher = Dispatcher(
            self, self._db, self._contract,
            can_dispatch=lambda: self._central.can_dispatch(time.monotonic()),
            comm=self._comm)
        self._dispatcher.start()
        # 6. 관리 명령 보내기: 켜질 때 창 안의 남은 행은 같은 request_id로 이어 보내고 창이 지난 행은 ⑦로 마무리
        self._command_sender = CommandSender(
            self, self._db, self._contract, self._command_window_s, comm=self._comm)
        self._command_sender.start()
        # 7. 작업 모드 보내기: DB의 run_state를 central에 맞춘다
        self._run_mode_sender = RunModeSender(
            self, self._db, self._contract, self._central, self._on_run_mode,
            comm=self._comm, estop=self._estop_state.get)
        self._run_mode_sender.start()
        self._probe_timer.cancel()
        self.destroy_timer(self._probe_timer)
        self._probe_timer = None
        self.get_logger().info("DB 연결됨, Hello · ReportTrip · ReportCommand · ReportEvent · list_open_trips · list_board_trips 서버 열림, 운반 건 넘기기 · 관리 명령 보내기 · 작업 모드 보내기 시작")

    @property
    def estop_state(self) -> EStopState:
        return self._estop_state

    @property
    def estop_url(self) -> str:
        return str(self.get_parameter("estop_url").value or "")

    @property
    def mode(self) -> str:
        """지금 운영 모드(쥐개의 값). 어느 스레드에서 읽어도 됨."""
        return self._db.current().mode

    def publish_mode(self) -> None:
        """지금 모드로 /system/mode를 한 번 낸다. 같은 값이어도 낸다(P3: 받는 쪽은 같은 값이면
        아무것도 하지 않아 다시 불러도 안전). 켤 때와 전환 ⑥에서 부른다. 어느 스레드에서 불러도 됨."""
        mode = self.mode
        self._mode_pub.publish(SystemMode(mode=mode, stamp=self.get_clock().now().to_msg()))
        self.get_logger().info(f"system mode {mode} 발행")

    def wake_dispatch(self) -> None:
        """웹 스레드에서 불러도 됨. 아직 켜지는 중이면 start()가 남은 줄을 보낸다."""
        if self._dispatcher is not None:
            self._dispatcher.wake()

    def wake_commands(self) -> None:
        """웹 스레드에서 불러도 됨. 아직 켜지는 중이면 start()가 첫 확인에서 읽는다."""
        if self._command_sender is not None:
            self._command_sender.wake()

    def wake_run_mode(self) -> None:
        """웹 스레드에서 불러도 됨. 아직 켜지는 중이면 start()가 첫 확인에서 읽는다."""
        if self._run_mode_sender is not None:
            self._run_mode_sender.wake()

    def forget_backoff(self) -> None:
        """넘기기의 다시 보낼 시각을 버린다(전환 ④ 뒤). 어느 스레드에서 불러도 됨."""
        if self._dispatcher is not None:
            self._dispatcher.forget_backoff()

    # ---- 모드 전환 (7회차 C-15 TM-03, core/mode_switch.py) ----
    def attach_switcher(self, sw) -> None:
        """전환기를 붙이고 절차 타이머(SWITCH_TICK_SEC)를 건다. 타이머는 자기 그룹이라 ④가 몇 초 걸려도
        서버 · central 구독을 막지 않는다. 실행기를 돌리기 전에 부른다(main.build)."""
        self._switcher = sw
        self._switch_timer = self.create_timer(
            SWITCH_TICK_SEC, self._switch_tick, callback_group=MutuallyExclusiveCallbackGroup())

    def _switch_tick(self) -> None:
        try:
            self._switcher.step()
        except Exception:
            self.get_logger().error(f"모드 전환 절차 예외\n{traceback.format_exc()}")

    def pause_applied(self) -> bool:
        """전환 ②: central이 RUNNING이고 지금 boot_id로 정지를 반영했나. 전환 잠금 안에서 불리므로
        전환기로 되돌아 부르는 잠금을 쥐지 않는 단순 읽기다(CentralWatch 잠금만 잠깐)."""
        sender = self._run_mode_sender
        return (self._central.view(time.monotonic()) == "RUNNING"
                and sender is not None and sender.is_applied("PAUSE"))

    def arm_central(self, t: float) -> None:
        """전환 ⑥의 T를 central 판정에 넘긴다."""
        self._central.arm(t)

    def central_resynced(self) -> bool:
        """전환 ⑥: T 뒤 SYNCING을 본 central이 같은 boot_id로 신선한 RUNNING인가."""
        return self._central.resynced(time.monotonic())

    def _on_robots_msg(self, msg: RobotStatusArray) -> None:
        if self._on_robots is None:
            return
        try:
            self._on_robots(convert.robots(msg))
        except Exception:
            self.get_logger().error(f"on_robots 예외\n{traceback.format_exc()}")

    def _on_estop_msg(self, msg: EStop) -> None:
        try:
            view = convert.estop(msg)
            changed = self._estop_state.put(view)          # 메모리 먼저
            if changed:
                self.get_logger().info(
                    f"비상정지 값 active={view.active} source={view.source} stamp={view.stamp}")
            if view.active is True:
                self.wake_run_mode()                       # DB는 그다음 틱에
        except Exception:
            self.get_logger().error(f"/safety/estop 처리 예외\n{traceback.format_exc()}")

    # ---- central 지켜보기 (설계 6.4) ----
    def _on_central_msg(self, msg: CentralState) -> None:
        try:
            old = self._central.on_state(msg.boot_id, msg.state, time.monotonic())
            if old is not None:
                self._central_restarted(old, msg.boot_id)
            self._check_central()
        except Exception:
            self.get_logger().error(f"/central/state 처리 예외\n{traceback.format_exc()}")

    def _central_restarted(self, old: str, new: str) -> None:
        # DB가 아직 없거나 잠깐 끊겼으면 한 번만 시도하고 넘어간다: 안내 알림이고, 넘기기도 DB가
        # 있어야 돌므로 풀 기록이 없어 생기는 일은 앞 실패 기록에 따른 쉼이 남는 것뿐이다
        pool = self._db.current().bundle.bridge_pool  # 한 번 읽은 값을 끝까지 (P7)
        try:
            with pool.connection(timeout=CENTRAL_DB_TIMEOUT_SEC) as conn:
                n = record_central_restart(conn, old, new)
        except Exception as e:
            self.get_logger().error(
                f"central 재시작 기록 못 함 old_boot_id={old} new_boot_id={new}: {e!r}")
            return
        self.get_logger().info(
            f"central 재시작 알아챔 old_boot_id={old} new_boot_id={new}, 실패 기록 푼 줄 {n}")
        if self._dispatcher is not None:
            self._dispatcher.forget_backoff()

    def _check_central(self) -> None:
        view = self._central.view(time.monotonic())
        if view == self._central_view:
            return
        self._central_view = view
        self.get_logger().info(f"central 상태 {view}")
        if view == "RUNNING" and self._dispatcher is not None:
            self._dispatcher.wake()
        if self._on_central is not None:
            try:
                self._on_central(view)
            except Exception:
                self.get_logger().error(f"on_central 예외\n{traceback.format_exc()}")

    # ---- 끌 때 ----
    def destroy_node(self) -> None:
        # 쓰기 스레드를 비워 남은 줄을 파일에 남긴다. __init__이 도중에 실패했으면 _comm이 없을 수 있다
        comm = getattr(self, "_comm", None)
        try:
            if comm is not None:
                comm.close()
        finally:
            super().destroy_node()

    def close_servers(self) -> None:
        """끌 때 실행기를 멈추기 전에 서버부터 없앤다 (설계 6.1)."""
        for srv in self._services:
            self.destroy_service(srv)
        self._services = []

    # ---- 서버 콜백 ----
    # 다른 서비스를 부르거나 기다리지 않음 (IR-31). 커밋한 뒤 답함 (IR-12).
    # 예외를 밖으로 내보내면 실행기가 멈추므로 모두 잡아 accepted=false로 답한다.
    # 풀은 요청을 받을 때 쥐개에서 한 번 읽어 끝까지 쓴다(P7: 한 요청이 두 DB에 걸치지 않게)
    def _bridge_pool(self) -> ConnectionPool:
        return self._db.current().bundle.bridge_pool

    def _on_hello(self, request, response):
        deadline = time.monotonic() + REQUEST_BUDGET_SEC
        try:
            out = apply_hello(self._bridge_pool(), convert.hello_in(request), deadline)
            response.accepted, response.epoch, response.reason = out.accepted, out.epoch, out.reason
        except Exception:
            self.get_logger().error(
                f"Hello 처리 중 예외: node={request.node} boot_id={request.boot_id}\n"
                f"{traceback.format_exc()}")
            response.accepted, response.epoch, response.reason = False, 0, "DB_ERROR"
        return response

    def _on_report(self, request, response):
        deadline = time.monotonic() + REQUEST_BUDGET_SEC
        try:
            out = apply_report(self._bridge_pool(), convert.report_in(request), deadline)
            response.accepted, response.result, response.reason = (
                out.accepted, out.result, out.reason)
        except Exception:
            self.get_logger().error(
                f"ReportTrip 처리 중 예외: trip_id={request.trip_id} "
                f"({request.report_epoch}, {request.report_n})\n{traceback.format_exc()}")
            response.accepted, response.result, response.reason = False, "", "DB_ERROR"
        return response

    def _on_event(self, request, response):
        deadline = time.monotonic() + REQUEST_BUDGET_SEC
        try:
            # 응답에는 accepted만 있다. 판정(APPLIED · DUPLICATE · SKIPPED)은 core가 로그에 남긴다
            ev = convert.event_in(request)
            self._tell_switcher(ev)
            response.accepted = apply_event(self._bridge_pool(), ev, deadline).accepted
        except Exception:
            self.get_logger().error(
                f"ReportEvent 처리 중 예외: event_id={request.event_id} code={request.code}\n"
                f"{traceback.format_exc()}")
            response.accepted = False
        return response

    def _tell_switcher(self, ev) -> None:
        """fleet MODE_SWITCHED를 ACK 전에 전환기에 알린다(설계 3-3 (다)). 실패해도 사건 처리는 이어 간다."""
        found = mode_switched_of(ev)
        if found is None or self._switcher is None:
            return
        try:
            self._switcher.on_mode_switched(*found)
        except Exception:
            self.get_logger().error(f"MODE_SWITCHED 전환기 알림 예외\n{traceback.format_exc()}")

    def _on_list_open_trips(self, request, response):
        deadline = time.monotonic() + REQUEST_BUDGET_SEC
        try:
            out = list_open_trips(self._bridge_pool(), request.epoch, deadline)
            response.accepted, response.reason = out.accepted, out.reason
            response.trips = [convert.open_trip(t) for t in out.trips]
        except Exception:
            self.get_logger().error(
                f"list_open_trips 처리 중 예외: epoch={request.epoch}\n{traceback.format_exc()}")
            response.accepted, response.trips, response.reason = False, [], "DB_ERROR"
        return response

    def _on_list_board_trips(self, request, response):
        # request.epoch는 보지 않는다(central은 0)
        deadline = time.monotonic() + REQUEST_BUDGET_SEC
        try:
            out = list_board_trips(self._bridge_pool(), deadline)
            response.accepted, response.reason = out.accepted, out.reason
            response.trips = [convert.open_trip(t) for t in out.trips]
        except Exception:
            self.get_logger().error(f"list_board_trips 처리 중 예외\n{traceback.format_exc()}")
            response.accepted, response.trips, response.reason = False, [], "DB_ERROR"
        return response

    def _on_command(self, request, response):
        deadline = time.monotonic() + REQUEST_BUDGET_SEC
        try:
            out = apply_command(self._bridge_pool(), convert.command_in(request), deadline)
            response.accepted = out.accepted
            # 응답에 result 칸이 없어 판정(APPLIED · DUPLICATE · LATE)은 로그에만 남긴다 (설계 4.4).
            # fleet은 accepted만 보고 다시 보낼지 정하며, 늦은 결과의 경보는 core.commands가 DB에 쓴다
            self.get_logger().info(
                f"ReportCommand {out.result or out.reason}: request_id={request.request_id} "
                f"result={request.result}")
        except Exception:
            self.get_logger().error(
                f"ReportCommand 처리 중 예외: request_id={request.request_id}\n"
                f"{traceback.format_exc()}")
            response.accepted = False
        return response
