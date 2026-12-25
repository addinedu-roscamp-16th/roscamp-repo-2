# ---- 코어 사이에 오가는 명령, 보고, 조회 데이터 클래스 ----
from __future__ import annotations

from dataclasses import dataclass, field

# ---- 주문 상태, 보류 사유, 강제 출고 거절 사유 상수와 주문 기록 ----
SHIPPED = "SHIPPED"
PARTIAL = "PARTIAL"
HELD = "HELD"
CANCELED = "CANCELED"
HOLD_ROBOT_FAULT = "ROBOT_FAULT"
HOLD_ARM_FAULT = "ARM_FAULT"
HOLD_ESTOP = "ESTOP"  # 비상정지로 멈춘 운반 건 (ES-09)
# 강제 출고 거절은 계약 request_rejected 코드로 낸다
FORCE_NOT_HELD = "ORDER_STATE"
FORCE_ROBOT_FAULT = "NOT_READY"
FORCE_UNKNOWN_ORDER = "NOT_FOUND"
FORCE_NOT_IMPLEMENTED = "NOT_IMPLEMENTED"  # 주문 쪽이 아직 받지 않는 운반 건 명령
# 치우기 · 다시 투입 거절도 계약 request_rejected 코드로 낸다
REJECT_UNKNOWN_TARGET = "UNKNOWN_TARGET"
REJECT_NOT_FOUND = "NOT_FOUND"
REJECT_NOT_STOPPED = "NOT_STOPPED"
REJECT_NOT_READY = "NOT_READY"
REJECT_ORDER_STATE = "ORDER_STATE"
REJECT_INVALID_REQUEST = "INVALID_REQUEST"  # 명세 2.2 공통 거절 코드(뺀 수가 맞지 않음)
REJECT_LOCK_RELEASED = "LOCK_RELEASED"

# 로봇이 RobotState.detail로 알리는 시작 자리 확인(G11) 결과. pode_fsm loc_trust.py와 같은 글
START_POSE_SUSPECT = "START_POSE_SUSPECT"
START_POSE_RECOVERED = "START_POSE_RECOVERED"
FSM_RESTARTED = "FSM_RESTARTED"  # pode_fsm이 교착으로 멈춰 로봇이 스스로 다시 띄웠다


@dataclass(frozen=True)
class OrderRecord:
    order_id: str
    items: dict[str, int]


# ---- 이동, 물러나기, 막힘 지점 확인 명령 ----
@dataclass(frozen=True)
class MoveCmd:
    robot: str
    goal_id: int
    target_id: str
    x: float
    y: float
    yaw: float
    path: tuple = ()
    final_goal: bool = True
    mode: str = "follow_path"
    priority: int = -1
    # 취소를 빼고 이 goal로 덮어쓴 앞 이동 goal 번호(skip_cancel_before_move). 못 가면 노드가 취소한다
    replaces: tuple = field(default=(), repr=False)


@dataclass(frozen=True)
class RetreatCmd:
    robot: str
    goal_id: int
    distance_m: float
    speed_mps: float
    path: tuple = ()


@dataclass(frozen=True)
class CheckClearCmd:
    robot: str
    check_id: int
    x: float
    y: float
    radius_m: float


# ---- 합류 감속: 지금 이동 주문의 속도 상한. 0이면 푼다. 주문이 끝나면 저절로 풀린다 ----
# 로봇 인터페이스에는 아직 없다. 머리 없는 세계만 따른다
@dataclass(frozen=True)
class PaceCmd:
    robot: str
    goal_id: int
    speed_mps: float


# ---- 막힘 지점 확인 답, 장애물 종류, 로봇단 교착 처리 단계 상수 ----
CLEAR = "clear"
BLOCKED_AT = "blocked"
UNKNOWN = "unknown"
NO_ANSWER = ""
OBSTACLE_KINDS = ("unknown", "person", "object", "robot")
LOCAL_YIELD_STEPS = ("wait", "backup", "retry")


# ---- 구간 출력과 이동 주문 명령 ----
@dataclass(frozen=True)
class SegmentOut:
    seq_id: int
    mode: str
    end_node: str
    zones: tuple = ()
    path: tuple = ()
    x: float = 0.0
    y: float = 0.0
    yaw: float = 0.0
    controller_id: str = ""


@dataclass(frozen=True)
class MoveOrderCmd:
    robot: str
    goal_id: int
    order_id: str
    update_id: int
    stitch_node: str
    base: tuple = ()
    horizon: tuple = ()
    priority: int = -1
    replaces: tuple = field(default=(), repr=False)


# ---- 도킹, 취소, 채우기, 교환, 주문 보고 명령 ----
@dataclass(frozen=True)
class DockCmd:
    robot: str
    goal_id: int
    dock_id: str


@dataclass(frozen=True)
class CancelCmd:
    robot: str
    goal_id: int


@dataclass(frozen=True)
class FillCmd:
    goal_id: int
    robot: str
    station_id: str
    order_id: str
    items: dict[str, int]


@dataclass(frozen=True)
class SwapCmd:
    arm: str
    goal_id: int
    robot: str
    station_id: str
    order_id: str
    take_full: bool
    put_empty: bool


@dataclass(frozen=True)
class ReportOrderCmd:
    order_id: str
    robot: str
    status: str
    placed: dict[str, int]
    missing: dict[str, int]
    detail: str
    hold_reason: str = ""  # HELD일 때만 채움
    end_reason: str = ""  # 끝 보고(SHIPPED · PARTIAL · CANCELED)가 개발자 강제 종료 때문이면 OPERATOR_ABORT


# 개발자 강제 종료로 담기가 끝났을 때의 이유(팔 쪽 fill_outcome.ABORT와 같은 값)
OPERATOR_ABORT = "OPERATOR_ABORT"
# 관리자 force_partial로 일부만 담고 출고했을 때의 끝 보고 이유 (D-05f-4)
FORCED_PARTIAL = "FORCED_PARTIAL"


# ---- 운반 건 진행 보고: 끝 상태는 ReportOrderCmd가 맡는다 ----
TRIP_ASSIGNED = "ASSIGNED"
TRIP_FILLING = "FILLING"
TRIP_TRANSPORTING = "TRANSPORTING"
TRIP_FILLING_PAUSE = "FILLING_PAUSE"  # 관리자 [담기 재개] · [보충 불가] 대기
TRIP_RECEIVED = "RECEIVED"  # HELD · 치움 0개 되돌림 (Q-03). TRIP_STATUSES에는 넣지 않음
TRIP_STATUSES = (TRIP_ASSIGNED, TRIP_FILLING, TRIP_TRANSPORTING, TRIP_FILLING_PAUSE)


@dataclass(frozen=True)
class ReportTripCmd:
    trip_id: str  # 주문판 Order.order_id 값
    robot: str
    status: str  # TRIP_STATUSES 중 하나 또는 RECEIVED(TRIP_RECEIVED)
    placed: dict[str, int]  # 누적
    missing: dict[str, int]
    reason: str = ""  # 사유 코드, 이번 주에는 비움


# ---- 이벤트 출력과 화면 조회 구조 ----
@dataclass(frozen=True)
class EventOut:
    level: str
    code: str
    detail: str
    robot: str = ""
    trip_id: str = ""  # 운반 건을 아는 사건만 채움. ReportEvent.trip_id로 나감 (C-09a)


@dataclass(frozen=True)
class ZoneView:
    zone_id: str
    holder: str
    queue: tuple[str, ...]
    acquired_at: float | None


@dataclass(frozen=True)
class AssignmentView:
    robot_id: str
    order_id: str
    station_id: str
    task_type: str


@dataclass(frozen=True)
class RobotStatusView:
    robot_id: str
    fsm_state: str
    task_type: str
    order_id: str
    fault: str
    fault_reason: str
    wait_zone: str
    wait_robots: tuple[str, ...]
    battery: float
    x: float
    y: float
    yaw: float
    base: tuple[str, ...] = ()
    horizon: tuple[str, ...] = ()
    priority: int = -1


# ---- 배차와 로봇 해제, 고장 명령 ----
@dataclass(frozen=True)
class DispatchCmd:
    goal_id: int
    station_id: str
    robot_id: str = ""


@dataclass(frozen=True)
class CancelDispatchCmd:
    goal_id: int


# ---- 배정 열림 · 복구 입력 (C-01 ②) ----
# 배정 닫힘 이유 이름. FleetManager.set_dispatch_gate가 주문 코어에 그대로 넘긴다. fleet 노드의
# GATE_MODE와 같은 값이다.
GATE_MODE = "mode"
GATE_RECOVERY = "recovery"
GATE_MODE_SWITCH = "mode_switch"
GATE_ESTOP = "estop"  # 비상정지 중 · 값 모름 (ES-09)

# 이동 · 물러나기 · 담기 · 교환 결과 사유: 비상정지로 멈춤. 고장 · 재시도로 세지 않는다 (ES-09)
RESULT_ESTOP = "ESTOP"


@dataclass(frozen=True)
class DispatchGate:
    """배정 닫힘 이유 집합. 비어 있으면 열림(F-10)."""

    reasons: frozenset


@dataclass(frozen=True)
class OpenTripIn:
    """브리지 열린 운반 건 목록(OpenTrip)의 한 줄. fleet 노드 adapters가 바꿔 넣는다(설계 4-1)."""

    trip_id: str
    status: str  # RECEIVED · FILLING_PAUSE · HELD(그 밖은 브리지 Hello가 바꿨어야 함)
    reason: str
    robot_id: str  # 없으면 ""
    items: dict[str, int]
    placed: dict[str, int]
    missing: dict[str, int]


@dataclass(frozen=True)
class RecoverTrips:
    """재시작 · 모드 전환 뒤 되살리기 입력(on_recover). board_ids는 판정용 주문판의 id(F-1)."""

    board_ids: frozenset[str]
    trips: tuple[OpenTripIn, ...]


@dataclass(frozen=True)
class ResetOrders:
    """모드 전환 리셋 입력(on_reset). 칸 없음."""


@dataclass(frozen=True)
class BasketChecked:
    """확인 대기 Pode의 [다시 투입]에서 관리자가 확인한 바구니(on_basket_checked). EMPTY · NONE."""

    robot: str
    basket: str


@dataclass(frozen=True)
class ReleaseCmd:
    robot: str


@dataclass(frozen=True)
class RobotFaultCmd:
    robot: str
    reason: str


# ---- 수동 출고 완료 (RQ-F8, Q-11 · F-15) ----
MANUAL_SHIP_DONE = "MANUAL_SHIP_DONE"  # 계약 reason_codes.event


@dataclass(frozen=True)
class ManualShipReleaseCmd:
    """수동 출고 뒤 Pode 풀기. 주문 코어가 내고 FleetManager가 받는다.

    주문 코어가 내는 때: FleetManager.on_manual_ship이 넘긴 건(orchestrator.on_manual_ship)의
    끝 보고 승인을 받은 뒤 한 번. 승인은 브리지 답 APPLIED, 앞선 보고가 이미 반영돼 같은
    (epoch, n)으로 다시 보낸 보고의 accepted=true · DUPLICATE, 또는 이미 끝난 건이다.
    승인 전 · 실패(DB_ERROR 등) · 불확실이면 내지 않고 다시 확인한다.
    주문 코어가 이 명령과 함께 할 일: 바구니 EMPTY, 단계 · 보류 · 팔 물음 비우기
    (fleet은 주문 코어 상태를 바꾸지 않는다). ReleaseCmd는 따로 내지 않는다.
    fleet이 하는 일: 진행 중 교환이 끝나길 기다린 뒤 팔 작업 리셋, 교통 층 on_release,
    사건 MANUAL_SHIP_DONE 한 번. 수동 출고 중이 아닌 Pode에 온 것은 버린다.
    order_id: 건 id, result: 출고 결과(SHIPPED · PARTIAL).
    """
    robot: str
    order_id: str = ""
    result: str = ""


# ---- 팔 작업 종류와 팔 명령 ----
FILL = "fill"
SWAP = "swap"


@dataclass(frozen=True)
class ArmFillCmd:
    robot: str
    station_id: str
    order_id: str
    items: dict[str, int]


@dataclass(frozen=True)
class ArmSwapCmd:
    robot: str
    station_id: str
    order_id: str
    take_full: bool
    put_empty: bool


@dataclass(frozen=True)
class ArmStopCmd:
    robot: str


@dataclass(frozen=True)
class ArmDropCmd:
    robot: str
    isolated: bool = False
    order_id: str = ""
    bound: int = 0


@dataclass(frozen=True)
class ArmFailedCmd:
    robot: str


@dataclass(frozen=True)
class ArmResetCmd:
    robot: str
    forget: bool = False


ARM_COMMANDS = (ArmFillCmd, ArmSwapCmd, ArmStopCmd, ArmDropCmd, ArmFailedCmd, ArmResetCmd)


# ---- RL 세우기 명령: 노드가 출고 팔의 StandBox를 보내고 취소한다(RL 계획 2, 팔 관제를 거치지 않음) ----
@dataclass(frozen=True)
class StandCmd:
    trip_id: str
    attempt: int  # 주문 코어 안에서 늘기만 하는 시도 번호. 노드가 request_id에 넣는다
    kind: str  # 상품 종류


@dataclass(frozen=True)
class StandCancelCmd:
    trip_id: str
    attempt: int  # 취소할 goal의 시도 번호


STAND_COMMANDS = (StandCmd, StandCancelCmd)


# ---- 팔 보고 ----
@dataclass(frozen=True)
class ArmDeclined:
    robot: str


@dataclass(frozen=True)
class ArmFillResult:
    robot: str
    success: bool
    placed: dict[str, int]
    # 주문 층이 쓰는 칸: 실패 사유(W-41), 못 담은 것, 확인된 담은 수, 쥐고 있던 상품(W-43)
    reason: str = ""
    missing: dict[str, int] = field(default_factory=dict)
    placed_confirmed: dict[str, int] = field(default_factory=dict)
    uncertain: dict[str, int] = field(default_factory=dict)
    held: bool = False  # 쥔 채 락이 풀렸던 목표: 상품 행방을 몰라 격리여도 보류


@dataclass(frozen=True)
class ArmSwapResult:
    robot: str
    took_full: bool
    put_empty_done: bool
    reason: str = ""  # 교환 결과 사유(비상정지면 ESTOP)


@dataclass(frozen=True)
class ArmLost:
    robot: str
    goal_id: int
    server: str
    kind: str
    cleared: bool = False
    isolated: bool = False
    order_id: str | None = None
    bound: int = 0


@dataclass(frozen=True)
class ArmLate:
    goal_id: int
    kind: str
    placed: dict[str, int] | None = None
    took_full: bool = False
    put_empty_done: bool = False
    uncertain: dict[str, int] | None = None


# 팔 고장: 재시도 한도 초과나 무응답
@dataclass(frozen=True)
class ArmFault:
    robot: str
    kind: str
    server: str
    reason: str


# 결과로 끝난 담기 실패: 관제는 다시 보내지 않고 관리자를 기다린다 (팔 관제 합의 ①)
# ---- 관리자 [복구] 답: 두 팔에 set_pause(false) · 남은 상품으로 새 담기 목표 ----
RESUME_SET_PAUSE_OFF = "SET_PAUSE_OFF"
RESUME_REFILL = "REFILL"


@dataclass(frozen=True)
class ArmFillPaused:
    robot: str
    server: str
    reason: str
    detail: str


# ---- 담기 진행 · 재개 · 작업대 막힘 보고 (팔 관제 합의 ④ · ⑥ · ⑪ · ⑫) ----
@dataclass(frozen=True)
class ArmFillProgress:
    robot: str
    # 이번 목표에서 담은 것: 마지막 feedback의 종류별 값을 목표로 자름
    # (종류별 값이 비면 goal items 순서대로 placed_total만큼)
    placed: dict[str, int]


@dataclass(frozen=True)
class ArmFillPlaced:
    robot: str
    placed: dict[str, int]  # 끝난 목표에서 담은 것: 주문에 더하고 남은 상품을 다시 요청
    held: bool = False  # 쥐고 있던 상품의 행방을 모름: 격리여도 보류


@dataclass(frozen=True)
class ArmFillResumed:
    robot: str  # 관리자 [복구]: 남은 상품을 다시 요청해도 됨


@dataclass(frozen=True)
class ArmStationBlocked:
    station_id: str
    reason: str  # 비면 다시 열림


ARM_REPORTS = (ArmDeclined, ArmFillResult, ArmSwapResult, ArmLost, ArmLate, ArmFault,
               ArmFillPaused, ArmFillProgress, ArmFillPlaced, ArmFillResumed,
               ArmStationBlocked)


# ---- 배차 보고와 로봇 격리 ----
NO_ROBOT = "NO_ROBOT"


@dataclass(frozen=True)
class RobotIsolated:
    robot: str
    reason: str


@dataclass(frozen=True)
class DispatchFeedback:
    goal_id: int
    robot_id: str
    phase: str


@dataclass(frozen=True)
class DispatchResult:
    goal_id: int
    success: bool
    robot_id: str
    reason: str = ""
    error_x_cm: float = 0.0
    error_y_cm: float = 0.0
    error_yaw_deg: float = 0.0
