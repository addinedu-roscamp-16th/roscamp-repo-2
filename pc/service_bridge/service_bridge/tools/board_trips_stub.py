# ---- 브리지 대역(DB 없음): 브리지 없이 central · fleet · 가짜 시나리오를 돌릴 때 쓴다 ----
#     python -m service_bridge.tools.board_trips_stub [--trips FILE.json] [--run-mode RUN|PAUSE] [--mode TEST|NORMAL]
#         [--open-trips FILE.json] [--list-delay SEC] [--list-reject N] [--list-no-reply] [--list-wrong-epoch]
#         [--no-mode] [--switch-mode MODE:SEC ...]
#         [--fake-central-state [--central-lead SEC] [--central-sync SEC] [--central-stuck]]
# 하는 일: /system/mode 한 번 발행(기본 TEST, --mode NORMAL),
#          /bridge/list_board_trips(FILE.json 또는 빈 목록),
#          /bridge/list_open_trips(fleet 재시작 복구용. hello로 받은 epoch와 같을 때만 --open-trips 파일
#            (없으면 --trips와 같은 목록, 둘 다 주지 않으면 마지막으로 본 /central/orders의 주문을
#            RECEIVED로. 주문판을 아직 못 봤으면 DB_ERROR로 거절)을 돌려준다. 시험 옵션: --list-delay 지연, --list-reject N번 DB_ERROR,
#            --list-no-reply 답 없음, --list-wrong-epoch 늘 INVALID_REQUEST),
#          /bridge/hello(epoch는 메모리: 같은 boot_id는 같은 값, 새 boot_id는 하나 큼),
#          /bridge/report_trip(늘 APPLIED, 한 줄 로그. 진짜 브리지가 거절할 전이면 WARN), /bridge/report_command(늘 accepted),
#          /bridge/report_event(늘 accepted, 한 줄 로그. 진짜 브리지는 알림 코드만 alert에 씀, C-09a),
#          /central/state를 보고 새 boot_id마다 /central/set_run_mode를 한 번 보냄(기본 RUN, --run-mode PAUSE.
#          가짜 central은 /central/state를 내지 않으므로 가짜 시나리오에서는 아무것도 보내지 않는다),
#          모드 전환 시험(C-01 ⑤): --no-mode는 시작 때 /system/mode를 내지 않고, --switch-mode MODE:SEC는
#            시작 SEC초 뒤 /system/mode를 MODE로 다시 낸다(여러 번 줄 수 있음),
#          --fake-central-state는 가짜 /central/state를 1초마다 낸다(시작 SYNCING → --central-sync초 뒤
#            RUNNING, 전환마다 --central-lead초 먼저 SYNCING → RUNNING, --central-stuck이면 전환 뒤 RUNNING 없음).
#            진짜 · 가짜 central이 이 토픽을 내면 쓰지 말 것(대역은 자기 가짜 상태에는 set_run_mode를 보내지 않음).
# 주의: 진짜 브리지와 같은 도메인에서 띄우지 말 것. epoch와 보고를 가로채고
#       /system/mode를 --mode 값으로 덮어쓴다. psycopg를 부르지 않아 venv 없이(시스템 python3)도 돈다.
# FILE.json: [{"trip_id": "...", "items": {"mentos": 1}, "status": "RECEIVED",
#              "submitted_at": "2026-11-28T09:00:00+00:00"}]. 없으면 빈 목록으로 답한다.
#   선택 칸: "reason"(기본 ""), "robot_id"(""), "placed"({}), "missing"({}) (HELD 예:
#   {"trip_id": "T-1", "items": {"A": 2}, "status": "HELD", "reason": "FLEET_RESTART",
#    "robot_id": "pode1", "placed": {"A": 1}, "submitted_at": "..."}).
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timezone

import rclpy
from builtin_interfaces.msg import Time
from fleet_core.common.contract import to_ros_qos
from fleet_interfaces.msg import CentralState, OpenTrip, OrderBoard, OrderItem, SystemMode
from fleet_interfaces.srv import (Hello, ListOpenTrips, ReportCommand, ReportEvent, ReportTrip,
                                  SetRunMode)
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.node import Node
from rclpy.task import Future

from service_bridge.core.transitions import rejection
from service_bridge.tools.common import load_default_contract


# ---- 파일 → 목록 (core.board_trips는 psycopg를 부르므로 OpenTrip을 직접 만든다) ----
def load_trips(path: str) -> list[OpenTrip]:
    """파일 항목마다 trip_id · items · status · submitted_at(ISO)과 선택 칸 reason · robot_id ·
    placed · missing을 읽는다. 나머지 칸은 빈 값."""
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    trips = []
    for i, r in enumerate(raw, start=1):
        at = datetime.fromisoformat(r["submitted_at"])
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        at = at.astimezone(timezone.utc)
        trips.append(OpenTrip(
            trip_id=r["trip_id"], order_id=r.get("order_id", f"STUB-{i}"), trip_index=1,
            trip_count=1, items=[OrderItem(kind=k, count=int(n)) for k, n in r["items"].items()],
            status=r.get("status", "RECEIVED"), reason=r.get("reason", ""),
            robot_id=r.get("robot_id", ""),
            placed=[OrderItem(kind=k, count=int(n)) for k, n in r.get("placed", {}).items()],
            missing=[OrderItem(kind=k, count=int(n)) for k, n in r.get("missing", {}).items()],
            submitted_at=Time(sec=int(at.replace(microsecond=0).timestamp()),
                              nanosec=at.microsecond * 1000),
            report_epoch=0, report_n=0))
    return trips


MODE_REPLY_WAIT_SEC = 5.0   # 이 시간 동안 답이 없으면 다시 보낸다

_KNOWN = frozenset({"RECEIVED", "ASSIGNED", "FILLING", "FILLING_PAUSE", "TRANSPORTING",
                    "SHIPPED", "PARTIAL", "HELD", "CANCELLED"})


def parse_switch(text: str) -> tuple[str, float]:
    """'NORMAL:40' -> ('NORMAL', 40.0). 모드는 TEST · NORMAL만, 초는 0 이상."""
    mode, sep, sec = text.partition(":")
    try:
        at = float(sec)
    except ValueError:
        at = -1.0
    if not sep or mode not in (SystemMode.MODE_TEST, SystemMode.MODE_NORMAL) or not at >= 0:
        raise argparse.ArgumentTypeError(f"MODE:SECONDS 꼴이어야 함(MODE는 TEST · NORMAL, 초는 0 이상): {text!r}")
    return mode, at


def central_plan(switch_at: list[float], lead_s: float, sync_s: float,
                 stuck: bool) -> list[tuple[float, str]]:
    """가짜 central의 (대역 시작부터 잰 초, 상태) 바뀜 목록(시각순).
    처음 SYNCING → sync_s 뒤 RUNNING, 전환마다 SYNCING을 at - lead_s에, RUNNING을 그 + sync_s에
    (stuck이면 전환 뒤 RUNNING 없음)."""
    plan = [(0.0, "SYNCING"), (sync_s, "RUNNING")]
    for at in sorted(switch_at):
        start = max(0.0, at - lead_s)
        plan.append((start, "SYNCING"))
        if not stuck:
            plan.append((start + sync_s, "RUNNING"))
    return sorted(plan, key=lambda p: p[0])


def _counts(items) -> dict[str, int]:
    return {i.kind: i.count for i in items}


def rejection_note(prev: str, new: str, reason: str, robot_id: str, trip_id: str) -> str:
    """진짜 브리지가 이 보고를 거절할 때의 경고문. 허용이면 빈 문자열."""
    if prev not in _KNOWN or new not in _KNOWN or not rejection(prev, new, reason, robot_id):
        return ""
    return (f"진짜 브리지는 거절: {prev}→{new} 사유={reason!r} 로봇={robot_id!r} ({trip_id})")


# ---- 노드 ----
class BoardTripsStub(Node):
    def __init__(self, trips: list[OpenTrip] | None, run_mode: str = "RUN", mode: str = "TEST",
                 *, open_trips: list[OpenTrip] | None = None, list_delay: float = 0.0,
                 list_reject: int = 0, list_no_reply: bool = False,
                 list_wrong_epoch: bool = False, publish_mode: bool = True,
                 switches: list[tuple[str, float]] = (), fake_central: bool = False,
                 central_lead: float = 0.0, central_sync: float = 1.0,
                 central_stuck: bool = False, **kwargs):
        super().__init__("board_trips_stub", **kwargs)
        # 두 파일을 다 주지 않았으면(None) 마지막으로 본 주문판을 열린 건으로 돌려준다(없으면 fleet이
        # 켜질 때 모든 주문을 끝난 건으로 굳혀 배정이 0이 된다). 빈 파일이라도 주면 따라 하지 않는다.
        self._mirror_board = open_trips is None and trips is None
        trips = self._trips = trips if trips is not None else []
        # fleet 복구용 목록. 없으면 central용과 같은 목록(진짜 브리지도 두 목록 내용이 같다)
        self._open_trips = trips if open_trips is None else open_trips
        self._board: OrderBoard | None = None
        self.open_asked = 0                      # list_open_trips 요청을 받은 횟수(시험용)
        self._list_delay = list_delay
        self._list_reject = list_reject          # 남은 DB_ERROR 거절 횟수
        self._list_no_reply = list_no_reply
        self._list_wrong_epoch = list_wrong_epoch
        self._run_mode = run_mode
        self._mode = mode
        self._mode_done: str | None = None   # accepted=True를 받은 마지막 boot_id
        self._mode_busy = False              # 보내는 중이면 다음 상태 메시지는 기다림
        self._mode_future = None
        self._mode_sent_at = 0.0
        self._epoch = 0
        self._boots: dict[str, int] = {}   # boot_id -> epoch (메모리만)
        # 건별 마지막 상태(메모리만). 진짜 브리지가 거절할 전이를 WARN으로만 알린다.
        self._last = {t.trip_id: t.status for t in trips}
        contract = load_default_contract()
        self._mode_pub = self.create_publisher(
            SystemMode, contract.name("system_mode"), to_ros_qos(contract.qos("system_mode")))
        if publish_mode:
            self._publish_mode(self._mode)
        # 모드 전환 · 가짜 central 시험(C-01 ⑤): 0.1초 타이머 하나가 시작부터 지난 시간을 본다
        self._switches = sorted(switches, key=lambda s: s[1])
        self._fake_central = fake_central
        self._fake_boot_id = uuid.uuid4().hex     # _on_central_state가 자기 발행을 가려내는 값
        self._plan = central_plan([at for _, at in self._switches], central_lead, central_sync,
                                  central_stuck)
        self._t0 = time.monotonic()
        self._fake_last = ("", 0.0)               # 마지막으로 낸 (상태, 낸 시각)
        if fake_central:
            self._central_pub = self.create_publisher(
                CentralState, contract.name("central_state"),
                to_ros_qos(contract.qos("central_state")))
        if self._switches or fake_central:
            self.create_timer(0.1, self._on_schedule)
        if self._mirror_board:
            # 콜백은 기본 그룹. 마지막 주문판만 기억한다
            self.create_subscription(OrderBoard, contract.name("order_board"), self._on_board,
                                     to_ros_qos(contract.qos("order_board")))
        self.create_service(ListOpenTrips, contract.name("list_board_trips"), self._on_list)
        # 기다리는 list_open_trips 콜백이 기본 그룹(상호 배제)을 잡고 있으면 hello · report_trip ·
        # 지연 타이머까지 멈춘다. 따로 재진입 그룹을 둔다.
        self._list_group = ReentrantCallbackGroup()
        self.create_service(ListOpenTrips, contract.name("list_open_trips"),
                            self._on_list_open, callback_group=self._list_group)
        self.create_service(Hello, contract.name("hello"), self._on_hello)
        self.create_service(ReportTrip, contract.name("report_trip"), self._on_report_trip)
        self.create_service(ReportCommand, contract.name("report_command"),
                            self._on_report_command)
        # 없으면 fleet 사건이 대기열 상한(200)까지 쌓였다가 버린다는 WARN만 남는다 (C-09a)
        self.create_service(ReportEvent, contract.name("report_event"), self._on_report_event)
        # central 상태를 보고 새 boot_id마다 작업 모드를 한 번 보낸다(보기 전에는 보내지 않음)
        self._mode_client = self.create_client(SetRunMode, contract.name("set_run_mode"))
        self.create_subscription(
            CentralState, contract.name("central_state"), self._on_central_state,
            to_ros_qos(contract.qos("central_state")))
        opts = []
        if list_delay > 0:
            opts.append(f"지연 {list_delay:g} s")
        if list_reject > 0:
            opts.append(f"거절 {list_reject}번")
        if list_no_reply:
            opts.append("답 없음")
        if list_wrong_epoch:
            opts.append("늘 번호 불일치")
        if not publish_mode:
            opts.append("mode 발행 안 함")
        if self._switches:
            opts.append("모드 전환 " + " ".join(f"{m}@{at:g}s" for m, at in self._switches))
        if fake_central:
            opts.append(f"가짜 /central/state(앞서기 {central_lead:g} s, 동기 {central_sync:g} s"
                        f"{', 멈춤' if central_stuck else ''})")
        self.get_logger().info(
            f"브리지 대역(DB 없음): list_board_trips {len(trips)}건 · "
            f"{'list_open_trips: 주문판 따라 함' if self._mirror_board else 'list_open_trips ' + str(len(self._open_trips)) + '건'}"
            f"{' (' + ', '.join(opts) + ')' if opts else ''} · hello · report_trip · "
            f"report_command 서버 열림, {'mode ' + self._mode + ' 발행' if publish_mode else 'mode 발행 안 함'}. "
            "진짜 브리지와 같은 도메인 금지")

    def _publish_mode(self, mode):
        self._mode_pub.publish(SystemMode(mode=mode, stamp=self.get_clock().now().to_msg()))

    def _on_schedule(self):
        elapsed = time.monotonic() - self._t0
        while self._switches and self._switches[0][1] <= elapsed:
            mode, _ = self._switches.pop(0)
            self.get_logger().info(f"모드 전환: /system/mode {mode}")
            self._publish_mode(mode)
        if not self._fake_central:
            return
        state = next(s for t, s in reversed(self._plan) if t <= elapsed)
        last_state, last_at = self._fake_last
        if state != last_state or elapsed - last_at >= 1.0:
            self._fake_last = (state, elapsed)
            self._central_pub.publish(CentralState(
                boot_id=self._fake_boot_id, state=state, stamp=self.get_clock().now().to_msg()))

    def _on_central_state(self, msg):
        boot_id = msg.boot_id
        if boot_id == self._fake_boot_id:
            return   # 대역 자신의 가짜 central 상태
        if not boot_id or boot_id == self._mode_done:
            return
        if self._mode_busy:
            if time.monotonic() - self._mode_sent_at <= MODE_REPLY_WAIT_SEC:
                return
            # 답이 없다(central이 보낸 뒤 죽은 경우): 그 요청을 버리고 다시 보낸다
            self._mode_client.remove_pending_request(self._mode_future)
            self._mode_busy = False
            self.get_logger().warning(f"set_run_mode 답 없음 {MODE_REPLY_WAIT_SEC:g} s, 다시 보냄")
        if not self._mode_client.service_is_ready():
            return   # 서버가 아직 안 보임. 다음 상태 메시지에 다시
        self._mode_busy = True
        self._mode_sent_at = time.monotonic()
        future = self._mode_future = self._mode_client.call_async(
            SetRunMode.Request(mode=self._run_mode))
        future.add_done_callback(lambda f, b=boot_id: self._on_mode_reply(f, b))

    def _on_mode_reply(self, future, boot_id):
        if future is not self._mode_future:
            return   # 이미 버린 요청의 늦은 답
        self._mode_busy = False
        try:
            result = future.result()
        except Exception as e:  # noqa: BLE001 - 예외면 다음 상태 메시지에 다시
            self.get_logger().warning(f"set_run_mode 호출 실패 boot_id={boot_id}: {e}")
            return
        if result is None or not result.accepted:
            reason = getattr(result, "reason", "")
            self.get_logger().warning(f"set_run_mode 거절 boot_id={boot_id}: {reason}")
            return
        self._mode_done = boot_id
        self.get_logger().info(f"set_run_mode {self._run_mode} boot_id={boot_id} 받음")

    def _on_board(self, msg):
        self._board = msg

    def _board_trips(self) -> list[OpenTrip]:
        """마지막 주문판의 주문을 RECEIVED 열린 건으로(trip_id = order_id). 주문판을 본 뒤에만 부른다."""
        return [OpenTrip(trip_id=o.order_id, order_id=o.order_id, trip_index=1, trip_count=1,
                         items=list(o.items), status="RECEIVED", reason="", robot_id="",
                         placed=[], missing=[], submitted_at=Time(), report_epoch=0, report_n=0)
                for o in self._board.orders]

    def _on_list(self, request, response):
        response.accepted = True
        response.trips = list(self._trips)
        response.reason = ""
        return response

    async def _on_list_open(self, request, response):
        self.open_asked += 1
        # 기다림은 rclpy Future로 한다(실행기 스레드를 막으면 hello · report_trip도 멈춘다)
        if self._list_no_reply:
            self.get_logger().warning("list_open_trips 답 없음 옵션: 응답을 보내지 않음")
            await Future()   # 아무도 채우지 않는다
        if self._list_delay > 0:
            fut = Future()
            timer = None

            def fire():
                timer.cancel()
                self.destroy_timer(timer)
                fut.set_result(None)

            timer = self.create_timer(self._list_delay, fire,
                                      callback_group=self._list_group)
            await fut
        if self._list_reject > 0:
            self._list_reject -= 1
            response.accepted, response.reason = False, "DB_ERROR"
            response.trips = []
            return response
        if self._list_wrong_epoch or self._epoch == 0 or request.epoch != self._epoch:
            self.get_logger().warning(
                f"list_open_trips 거절: 받은 epoch {request.epoch}, 지금 epoch "
                f"{self._epoch if self._epoch else '없음'} (INVALID_REQUEST)")
            response.accepted, response.reason = False, "INVALID_REQUEST"
            response.trips = []
            return response
        if self._mirror_board and self._board is None:
            # 따라 할 주문판을 아직 못 봄: 빈 목록으로 답하면 fleet이 주문판의 주문을 끝난 건으로 굳힌다
            self.get_logger().warning("list_open_trips 거절: 주문판을 아직 못 봄 (DB_ERROR)")
            response.accepted, response.reason = False, "DB_ERROR"
            response.trips = []
            return response
        response.accepted = True
        response.trips = self._board_trips() if self._mirror_board else list(self._open_trips)
        response.reason = ""
        return response

    def _on_hello(self, request, response):
        epoch = self._boots.get(request.boot_id)
        if epoch is None:
            self._epoch += 1
            epoch = self._boots[request.boot_id] = self._epoch
        self.get_logger().info(f"hello {request.node} boot_id={request.boot_id} epoch={epoch}")
        response.accepted = True
        response.epoch = epoch
        response.reason = ""
        return response

    def _on_report_trip(self, request, response):
        self.get_logger().info(
            f"report_trip {request.trip_id} {request.status} {request.reason!r} "
            f"placed={_counts(request.placed)} missing={_counts(request.missing)}")
        note = rejection_note(self._last.get(request.trip_id, "RECEIVED"), request.status,
                              request.reason, request.robot_id, request.trip_id)
        if note:
            self.get_logger().warning(note)
        self._last[request.trip_id] = request.status
        response.accepted = True
        response.result = "APPLIED"
        response.reason = ""
        return response

    def _on_report_command(self, request, response):
        self.get_logger().info(
            f"report_command {request.request_id} {request.command} {request.target} "
            f"{request.result}")
        response.accepted = True
        return response

    def _on_report_event(self, request, response):
        self.get_logger().info(
            f"report_event {request.level} {request.code} {request.robot_id} {request.trip_id} "
            f"{request.detail}")
        response.accepted = True
        return response


# ---- 실행 ----
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="브리지 대역(DB 없음)")
    parser.add_argument("--trips", help="목록으로 돌려줄 운반 건 JSON 파일")
    parser.add_argument("--run-mode", choices=("RUN", "PAUSE"), default="RUN",
                        help="새 central boot_id마다 보낼 작업 모드 (기본 RUN)")
    parser.add_argument("--mode", choices=(SystemMode.MODE_TEST, SystemMode.MODE_NORMAL),
                        default=SystemMode.MODE_TEST,
                        help="/system/mode로 한 번 발행할 값 (기본 TEST)")
    parser.add_argument("--open-trips", help="list_open_trips(fleet용)로 돌려줄 JSON 파일 "
                                             "(없으면 --trips와 같은 목록)")
    parser.add_argument("--list-delay", type=float, default=0.0,
                        help="list_open_trips 답을 이 초만큼 늦춤 (기본 0)")
    parser.add_argument("--list-reject", type=int, default=0,
                        help="list_open_trips를 처음 N번 DB_ERROR로 거절 (기본 0)")
    parser.add_argument("--list-no-reply", action="store_true",
                        help="list_open_trips에 답하지 않음")
    parser.add_argument("--list-wrong-epoch", action="store_true",
                        help="list_open_trips가 늘 INVALID_REQUEST(번호 불일치)로 답함")
    parser.add_argument("--no-mode", action="store_true",
                        help="시작 때 /system/mode를 내지 않음(--switch-mode로만 냄)")
    parser.add_argument("--switch-mode", type=parse_switch, action="append", metavar="MODE:SECONDS",
                        help="시작 SECONDS초 뒤 /system/mode를 MODE(TEST · NORMAL)로 다시 냄(여러 번 가능)")
    parser.add_argument("--fake-central-state", action="store_true",
                        help="가짜 /central/state를 1초마다 냄(진짜 · 가짜 central이 내면 쓰지 말 것)")
    parser.add_argument("--central-lead", type=float, default=0.0,
                        help="가짜 central이 전환보다 이 초만큼 먼저 SYNCING (기본 0)")
    parser.add_argument("--central-sync", type=float, default=1.0,
                        help="가짜 central의 SYNCING → RUNNING 걸리는 초 (기본 1.0)")
    parser.add_argument("--central-stuck", action="store_true",
                        help="가짜 central이 전환 뒤 RUNNING을 내지 않음")
    return parser


def main(args=None) -> int:
    parser = build_parser()
    ros_args = rclpy.utilities.remove_ros_args(args if args is not None else sys.argv)
    opts = parser.parse_args(ros_args[1:])
    trips = load_trips(opts.trips) if opts.trips else None   # None: --trips를 주지 않음
    rclpy.init(args=args)
    open_trips = load_trips(opts.open_trips) if opts.open_trips else None
    node = BoardTripsStub(trips, run_mode=opts.run_mode, mode=opts.mode,
                          open_trips=open_trips, list_delay=opts.list_delay,
                          list_reject=opts.list_reject, list_no_reply=opts.list_no_reply,
                          list_wrong_epoch=opts.list_wrong_epoch, publish_mode=not opts.no_mode,
                          switches=opts.switch_mode or [], fake_central=opts.fake_central_state,
                          central_lead=opts.central_lead, central_sync=opts.central_sync,
                          central_stuck=opts.central_stuck)
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        executor.shutdown(timeout_sec=2.0)
        node.destroy_node()
        rclpy.try_shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
