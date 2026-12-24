"""보고 대기열: Hello 뒤 ReportTrip, 끝 상태는 ReportOrder, 관리 명령 결과는 ReportCommand,
WARN 이상 사건은 ReportEvent (ROS 없음).

번호 · 순서 · 바꿔 끼우기 · 늘어나는 간격 규칙을 여기서 모두 정한다.
노드는 due · expire · answer를 부르고 요청을 보내기만 한다.

흐름 (설계 docs/superpowers/specs/2026-11-26-fleet-report-trip-design.md 5.1)
- 켜지면 Hello부터. epoch를 받기 전에는 ReportTrip · ReportOrder를 내보내지 않는다(F-06).
- ReportTripCmd는 ReportTrip 하나. ReportOrderCmd(끝 상태 · HELD)는 먼저 ReportTrip으로
  브리지에 알리고, 그 보고가 accepted=true를 받은 뒤에야 ReportOrder로 central에 보낸다(F-10).
- 브리지가 받은 끝 보고의 답은 take_applied로 주문 코어에 넘긴다. RECEIVED 보고의 답도 take_applied로
  넘긴다(되살린 보류 [접수됨으로 되돌림] 승인, C-01). HELD · 진행 보고는 넘기지 않는다.
- 관리 명령 결과(ReportCommand)는 request_id마다 칸 하나. 역시 epoch가 생긴 뒤에만 내고,
  답 없음 · accepted=false면 포기 없이 다시 보낸다. 동시 한도(IR-41)에는 세지 않고 report_n도
  늘리지 않는다. 잠정 결과(UNCONFIRMED)를 보내는 중에 최종 결과가 오면 기다리는 자리에 두었다가
  그 답이 온 뒤에 보낸다.
- 사건 알림(ReportEvent, C-09a)은 event_id마다 칸 하나. 바꿔 끼우지 않고, epoch가 생긴 뒤에만
  내며, 답 없음 · accepted=false면 포기 없이 다시 보낸다. report_n은 늘리지 않는다.
  동시 한도는 운반 건 보고와 따로, 같은 크기(max_in_flight)를 쓴다. 쌓인 사건이 max_events를
  넘으면 답을 기다리지 않는 것 중 오래된 WARN부터(없으면 가장 오래된 것) 버린다. 메모리에만
  있으므로 fleet을 다시 켜면 보내지 못한 사건은 잃는다.
- 칸(slot)은 (종류, trip_id)마다 하나. 같은 운반 건은 한 번에 하나만 보내고(IR-23),
  보내는 동안 새 보고가 오면 기다리는 자리 하나를 최신 것으로 바꿔 끼운다.
- 실패(답 없음 · 응답 한도 넘김 · 거절)하면 그 뒤부터 1 → 2 → 4 → 8 → 10초(±20%)로
  다시 보내고 포기하지 않는다(IR-40 · IR-41). 성공하면 간격 단계를 처음으로 되돌린다.

모드 전환(RQ-F7): `restart`로 새 `boot_id` Hello. 옛 Hello의 늦은 답은 모르는 번호로 버려짐.

시각은 모두 부르는 쪽이 준 now를 쓴다. 시계 · 스레드가 없으므로 노드는 한 스레드
(코어 콜백 그룹)에서만 이 객체를 다뤄야 한다.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

from fleet_core.common.commands import (
    CANCELED,
    HELD,
    PARTIAL,
    SHIPPED,
    TRIP_RECEIVED,
    ReportOrderCmd,
    ReportTripCmd,
)

from fleet_manager.goal_tracker import _factor

HELLO, TRIP, ORDER, COMMAND, EVENT = "hello", "trip", "order", "command", "event"
# 통신 기록(comm_log)에 남기는 서비스 이름. 종류마다 하나 (TT-103)
COMM_NAMES = {
    HELLO: "hello",
    TRIP: "report_trip",
    ORDER: "report_order",
    COMMAND: "report_command",
    EVENT: "report_event",
}
MAX_EVENTS = 200  # 보내지 못하고 쌓아 두는 사건 수 상한 (C-09a ⑤)
_CANCELLED = "CANCELLED"  # 브리지 ReportTrip 철자 (주문판은 CANCELED)
# 하나도 못 담아 취소된 건의 사유. adapters.trip_status와 같은 규칙(설계 5장).
# adapters를 import하면 ROS 의존이 들어와 이 모듈은 ROS 없이 import되지 않으므로 값만 둠.
NOTHING_TO_FILL = "NOTHING_TO_FILL"
# central가 ReportOrder를 거절하며 돌려주는 사유 중 다시 보낼 것 (ReportOrder.REASON_NOT_READY와 같은 값)
NOT_READY = "NOT_READY"
# 브리지 ReportTrip 응답 result 값 (ROS 없이 값만). LATE_REPORT는 central에 보내지 않음(C-05)
APPLIED, DUPLICATE, LATE_REPORT = "APPLIED", "DUPLICATE", "LATE_REPORT"
_FINAL = (SHIPPED, PARTIAL, CANCELED)  # 브리지에 알리는 끝 상태 (주문판 철자)


@dataclass(frozen=True)
class TripReport:
    # ReportTrip 요청 칸 (ROS 타입 아님)
    trip_id: str
    robot: str
    status: str  # ASSIGNED · FILLING · TRANSPORTING · SHIPPED · PARTIAL · CANCELLED · HELD
    reason: str
    placed: dict[str, int]
    missing: dict[str, int]
    epoch: int
    n: int
    stamp: float  # 보고를 처음 보낼 때의 now


@dataclass(frozen=True)
class CommandReport:
    # ReportCommand 요청 칸 (ROS 타입 아님). 만들어진 그대로 보냄
    request_id: str
    command: str
    target: str
    result: str  # ACCEPTED · UNCONFIRMED 등
    reason: str
    detail: str
    stamp: float  # 결과가 만들어진 때


@dataclass(frozen=True)
class EventReport:
    # ReportEvent 요청 칸 (ROS 타입 아님). 만들어진 그대로 보냄
    event_id: str  # UUID. 브리지는 이 값으로 한 번만 쓴다
    level: str  # WARN · ERROR
    source: str
    code: str
    robot_id: str
    trip_id: str
    detail: str
    stamp: float  # 사건이 난 때


@dataclass(frozen=True)
class Send:
    key: int  # 요청 번호 (큐 안에서 유일)
    kind: str  # HELLO | TRIP | ORDER | COMMAND | EVENT
    payload: object  # HELLO: boot_id(str), TRIP: TripReport, ORDER: ReportOrderCmd,
    #                  COMMAND: CommandReport, EVENT: EventReport


def comm_ref(kind: str, payload: object) -> str:
    """통신 기록 줄의 ref 글. 알 수 없는 종류는 KeyError(빈 글을 조용히 쓰지 않음)."""
    return {
        HELLO: lambda p: str(p),
        # 운반 건의 보고마다 다른 번호(ReportTrip report_epoch · report_n): 다른 보고가 같은 요청의 다시 보냄으로 세어지지 않게
        TRIP: lambda p: f"{p.trip_id}#{p.epoch}.{p.n}",
        ORDER: lambda p: p.order_id,
        COMMAND: lambda p: p.request_id,
        EVENT: lambda p: p.event_id,
    }[kind](payload)


@dataclass
class _Slot:
    # (종류, trip_id)마다 하나. 보내는 중인 것 하나와 기다리는 최신 하나
    kind: str
    sending: object = None  # 보낸 적 있는 payload. 실패하면 이것을 다시 보냄
    origin: object = None  # sending을 만든 명령
    waiting: object = None  # 아직 보내지 않은 최신 명령
    key: int | None = None  # 답을 기다리는 요청 번호. None이면 보낼 수 있음
    step: int = 0  # 간격 단계: first_s * 2**step (max_s에서 멈춤). 성공하면 0
    next_at: float = 0.0  # 이 시각 전에는 다시 보내지 않음


@dataclass
class _Request:
    # 답을 기다리는 요청 하나. 답 · 한도 넘김 중 먼저 온 쪽이 지운다
    slot_id: tuple
    sent_at: float
    origin: object = None


class ReportQueue:
    """노드 하나의 보고 대기열.

    first_s · max_s: 다시 보내는 처음 간격과 상한. reply_limit_s: 답을 기다리는 한도.
    max_in_flight: 답을 기다리는 ReportTrip + ReportOrder 요청 수 상한(Hello는 세지 않음).
    사건(ReportEvent)은 따로 센 같은 크기의 상한을 쓴다.
    rand: 지연 배수용 난수(시험에서 고정). max_events: 쌓아 두는 사건 수 상한.
    """

    def __init__(self, boot_id: str, first_s: float, max_s: float, reply_limit_s: float,
                 max_in_flight: int, rand=random.random, max_events: int = MAX_EVENTS):
        self._first_s = first_s
        self._max_s = max_s
        self._reply_limit_s = reply_limit_s
        self._max_in_flight = max_in_flight
        self._rand = rand
        self._max_events = max_events
        self._epoch: int | None = None
        self._n = 0  # report_n: 운반 건과 상관없이 노드 하나에서 센다(IR-22)
        self._next_key = 0
        self._slots: dict[tuple, _Slot] = {(HELLO, ""): _Slot(HELLO, sending=boot_id)}
        self._requests: dict[int, _Request] = {}
        self._applied: list[tuple[str, str]] = []  # 브리지가 받은 끝 · RECEIVED 보고 (order_id, result)

    @property
    def epoch(self) -> int | None:
        return self._epoch

    def add(self, cmd) -> None:
        """주문 코어의 ReportTripCmd · ReportOrderCmd를 넣는다. 보내는 것은 due가 한다."""
        # ReportOrderCmd도 먼저 ReportTrip으로 브리지에 알림. order_id 값이 trip_id
        trip_id = cmd.order_id if isinstance(cmd, ReportOrderCmd) else cmd.trip_id
        self._put(TRIP, trip_id, cmd)

    def add_command(self, report: CommandReport) -> None:
        """관리 명령 결과를 넣는다. 칸은 request_id마다 하나. 빈 request_id는 넣지 않는다."""
        if not report.request_id:
            return
        self._put(COMMAND, report.request_id, report)

    def add_event(self, report: EventReport) -> list[str]:
        """WARN 이상 사건을 넣는다. 빈 event_id는 넣지 않는다.
        상한을 넘으면 버린 사건의 event_id를 돌려준다(노드가 로그에 남김)."""
        if not report.event_id:
            return []
        self._put(EVENT, report.event_id, report)
        return self._trim_events()

    def _trim_events(self) -> list[str]:
        dropped = []
        while sum(1 for s in self._slots.values() if s.kind == EVENT) > self._max_events:
            # 답을 기다리는 것(key 있음)만 남긴다. 다시 보내려고 기다리는 것도 버릴 수 있어야
            # 거절이 이어지는 WARN이 새 ERROR를 밀어내지 않는다 (Codex 검토 2)
            idle = [(sid, s) for sid, s in self._slots.items()
                    if s.kind == EVENT and s.key is None]
            if not idle:
                break
            warn = [(sid, s) for sid, s in idle if (s.waiting or s.origin).level == "WARN"]
            sid, _ = (warn or idle)[0]
            del self._slots[sid]
            dropped.append(sid[1])
        return dropped

    def due(self, now: float, ready: dict[str, bool]) -> list[Send]:
        """지금 보낼 요청들. ready[종류]가 거짓(서비스 준비 안 됨)이면 그 종류는 건너뛰고
        간격 단계도 늘리지 않는다. 돌려준 요청은 답을 기다리는 것으로 셈한다."""
        sends = []
        in_flight = sum(1 for r in self._requests.values() if r.slot_id[0] in (TRIP, ORDER))
        events_in_flight = sum(1 for r in self._requests.values() if r.slot_id[0] == EVENT)
        for slot_id, slot in self._slots.items():
            kind = slot.kind
            if slot.key is not None or now < slot.next_at or not ready.get(kind, False):
                continue
            if kind != HELLO:
                # 보고는 epoch가 생긴 뒤에만. IR-41: 답을 기다리는 요청 수 상한
                if self._epoch is None:
                    continue
                if kind in (TRIP, ORDER):
                    if in_flight >= self._max_in_flight:
                        continue
                    in_flight += 1
                elif kind == EVENT:
                    if events_in_flight >= self._max_in_flight:
                        continue
                    events_in_flight += 1
            if slot.waiting is not None:
                # 기다리는 최신 보고를 새 번호로 (단계는 이어 씀)
                slot.origin, slot.waiting = slot.waiting, None
                slot.sending = self._payload(kind, slot.origin, now)
            key = self._next_key
            self._next_key += 1
            slot.key = key
            self._requests[key] = _Request(slot_id, now, slot.origin)
            sends.append(Send(key, kind, slot.sending))
        return sends

    def expire(self, now: float) -> list[int]:
        """응답 한도를 넘긴 요청을 실패로 처리하고 그 번호를 돌려준다.
        노드는 이 번호의 future를 클라이언트에서 버린다(remove_pending_request)."""
        late = [k for k, r in self._requests.items() if now - r.sent_at >= self._reply_limit_s]
        for key in late:
            self._fail(self._requests.pop(key), now)
        return late

    def answer(self, key: int, now: float, accepted: bool | None,
               epoch: int = 0, reason: str = "") -> ReportOrderCmd | None:
        """요청 key의 답을 넣는다. accepted None은 답 없음 · 예외, epoch는 Hello 답일 때만 씀.
        reason은 ReportOrder에서는 거절 사유, ReportTrip에서는 브리지 응답 result(APPLIED 등).

        ReportTrip · Hello의 accepted=false는 실패로 보고 다시 보낸다(브리지 DB 쓰기 실패).
        ReportOrder의 accepted=false는 reason이 NOT_READY일 때만 다시 보내고(central가 아직 준비 안 됨),
        그 밖의 거절은 다시 보내지 않고 그 명령을 돌려준다(노드가 ORDER_REPORT_REFUSED를 냄).
        그 밖에는 None."""
        request = self._requests.pop(key, None)
        if request is None:
            return None  # 한도를 넘겨 버린 요청이거나 모르는 key
        slot_id = request.slot_id
        kind = slot_id[0]
        if (accepted is None or (accepted is False and kind != ORDER)
                or (accepted is False and reason == NOT_READY)):
            self._fail(request, now)
            return None
        slot = self._slots[slot_id]
        slot.key, slot.sending, slot.origin = None, None, None
        slot.step, slot.next_at = 0, now
        if kind == HELLO:
            self._epoch = epoch
        elif kind == TRIP and isinstance(request.origin, ReportOrderCmd):
            # 브리지가 받은 끝 상태는 take_applied로 꺼내 준다. 끝 상태가 LATE_REPORT면
            # central에 보내지 않고, 그 밖(HELD 포함)은 central에 알림
            is_final = request.origin.status in _FINAL
            if is_final:
                self._applied.append((request.origin.order_id, reason))
            if not (is_final and reason == LATE_REPORT):
                self._put(ORDER, slot_id[1], request.origin)
        elif (kind == TRIP and isinstance(request.origin, ReportTripCmd)
              and request.origin.status == TRIP_RECEIVED):
            # 접수됨으로 되돌린 보고의 답도 넘긴다(떨어진 보류 requeue_trip의 승인, C-01).
            # 운반 건 보고라 central에는 보내지 않는다(지금과 같음)
            self._applied.append((request.origin.trip_id, reason))
        if slot.waiting is None:
            del self._slots[slot_id]  # 할 일이 없는 칸은 지움. 다음 보고가 오면 새로 만듦
        if kind == ORDER and accepted is False:
            return request.origin  # central 거절. 다시 보내지 않음
        return None

    def take_applied(self) -> list[tuple[str, str]]:
        """브리지가 받아 준(accepted=true) 끝 보고 · RECEIVED 보고의 (order_id, result)를 받은 순서로
        돌려주고 비운다. result는 ReportTrip 답의 reason 그대로(빈 값 포함). HELD · 진행 보고
        (ASSIGNED · FILLING · FILLING_PAUSE · TRANSPORTING)는 넣지 않는다."""
        out, self._applied = self._applied, []
        return out

    def idle(self) -> bool:
        """운반 건 보고(TRIP)와 끝 상태 보고(ORDER)가 하나도 없으면 True.
        HELLO · COMMAND(관리 명령 결과) · EVENT(사건)는 보지 않는다. 사건 하나로 전환이 막히면 안 됨."""
        return not any(s.kind in (TRIP, ORDER) for s in self._slots.values())

    def restart(self, boot_id: str) -> list[int]:
        """모드 전환 리셋: epoch를 비우고 새 boot_id로 Hello 칸을 새로 만든다(바로 보낼 수 있음).
        답을 기다리던 Hello 요청은 지우고 그 번호를 돌려준다(노드가 remove_pending_request).
        옛 Hello의 늦은 답은 모르는 번호라 answer가 버린다. report_n은 이어 센다(IR-22).
        COMMAND · EVENT 칸과 그 요청은 그대로 둔다(epoch를 싣지 않아 새 epoch를 받은 뒤 다시 나감).
        idle()일 때만 부를 것: TRIP · ORDER가 남아 있으면 그 보고를 옛 epoch로 다시 보낸다."""
        self._epoch = None
        old = [k for k, r in self._requests.items() if r.slot_id[0] == HELLO]
        for key in old:
            del self._requests[key]
        self._slots[(HELLO, "")] = _Slot(HELLO, sending=boot_id)
        return old

    def _put(self, kind: str, trip_id: str, cmd) -> None:
        slot = self._slots.setdefault((kind, trip_id), _Slot(kind))
        # 기다리는 것이 있으면 바꿔 끼움. 기다리던 HELD(ReportOrderCmd)가 더 새 ReportTripCmd로
        # 바뀌면 그 보류는 보고하지 않음 (IR-23 최신 상태 규칙)
        slot.waiting = cmd

    def _payload(self, kind: str, cmd, now: float):
        # 처음 보낼 때 요청 칸을 만든다. 번호와 stamp는 여기서 정하고, 다시 보낼 때는 그대로 씀
        if kind in (ORDER, COMMAND, EVENT):
            return cmd  # 번호 · stamp를 새로 만들지 않고 넣은 그대로
        self._n += 1
        if isinstance(cmd, ReportOrderCmd):
            # ReportTrip 철자로 (adapters.trip_status와 같은 규칙, 설계 5.3):
            # CANCELED → CANCELLED + (end_reason 또는 NOTHING_TO_FILL), HELD → hold_reason,
            # 그 밖의 끝 상태(SHIPPED · PARTIAL)는 end_reason을 사유로 씀
            if cmd.status == CANCELED:
                status, reason = _CANCELLED, cmd.end_reason or NOTHING_TO_FILL
            elif cmd.status == HELD:
                status, reason = cmd.status, cmd.hold_reason
            else:
                status, reason = cmd.status, cmd.end_reason
            return TripReport(cmd.order_id, cmd.robot, status, reason,
                              dict(cmd.placed), dict(cmd.missing), self._epoch, self._n, now)
        return TripReport(cmd.trip_id, cmd.robot, cmd.status, cmd.reason,
                          dict(cmd.placed), dict(cmd.missing), self._epoch, self._n, now)

    def _fail(self, request: _Request, now: float) -> None:
        # 다음 간격은 실패(답 없음 · 한도 넘김 · 거절)한 뒤부터 셈
        # TODO(Q-09): IR-40 표에 Hello · ReportOrder 줄이 없어 Report* 값을 임시로 씀
        # (ReportCommand도 같은 값을 씀. IR-40 표에 줄이 있으나 값은 ReportTrip을 따름)
        slot = self._slots[request.slot_id]
        interval = min(self._first_s * 2 ** slot.step, self._max_s)
        slot.key = None
        slot.next_at = now + interval * _factor(self._rand)
        # 상한에 닿으면 단계를 더 올리지 않는다. 끝없이 올리면 2 ** step이 float로 바뀌지 못해
        # 1,024번째 실패에서 OverflowError가 났다 (Codex 검토 1, C-09a 전부터 있던 결함)
        if self._first_s * 2 ** slot.step < self._max_s:
            slot.step += 1
