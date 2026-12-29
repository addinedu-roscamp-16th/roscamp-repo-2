# ---- OrderOrchestrator: 주문판을 받아 로봇에 주문을 묶고 진행하는 자리 ----
"""주문 처리. 주문판 처리, 배정 응답, 채우기 · 출고 · 교환 step, 팔 보고(`on_arm_report`: 결과 ·
진행 · 일시 중지 · 재시작 · 팔 고장 · 작업대 막힘), 조회(`order_of` · `robot_view`)가 채워져 있다.
강제 출고(`on_force_ship`. 로봇에서 떨어진 보류에는 보고만 냄, orders/recovery.py), 치움
(`on_robot_removed`), 다시 투입(`on_robot_reinstated`)도 채워져 있다.
격리(`on_robot_isolated`, C-02)는 기다리던 팔 답 · 결과를 잃은 작업(`_lost`)의 늦은 결과를 기다린 뒤
`_judge_isolated`로 판단한다: 담은 것(담은 수 + uncertain)이 있거나 이미 보류면 로봇에서 떨어진
`ROBOT_FAULT` 보류, 없으면 대기 주문으로 되돌린다. 격리되지 않은 로봇의 늦은 결과(`ArmLate`)는 무시한다.
서비스 정지(`run_mode == "PAUSE"`, 설계 4.8)에서는 이미 묶인 주문만 끝까지 진행하고
새 일(작업대 호출 · 묶기 · 빈 바구니 받으러 가기)은 막는다(`service_paused`).
비상정지(ES-04)는 `on_estop`이 진행 중 운반 건을 정지에 걸고(`estop_caught`), 팔 답을 기다린 뒤
`_judge_estop`이 담은 수와 상관없이 로봇에서 떨어진 `ESTOP` 보류로 한 번 보고한다. 전역 막음
(`on_estop_block`) 동안 step은 아무것도 묻지 않는다.
RL 상품(`stand_kinds`) 건은 Pode에 묶지 않고 `step_stand`가 출고 팔의 세우기(StandBox, `StandFlow`)로
보낸다(RL 계획 2). 보고의 robot은 늘 `RL_ARM`("arm_ship")이다.
흐름은 같은 폴더의 pseudocode.md에 있다.

FleetManager가 이 클래스를 하나 만들어 아래 입력 함수를 부르고, `take_output()`으로 명령을
가져간다. 이름과 시그니처는 FleetManager와 맞물려 있으니 바꾸지 않는다.
낼 수 있는 명령은 모두 fleet_core.common.commands에 있다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from fleet_core.common.commands import (
    CANCELED,
    FILL,
    FORCE_NOT_HELD,
    FORCE_NOT_IMPLEMENTED,
    REJECT_INVALID_REQUEST,
    REJECT_NOT_READY,
    REJECT_ORDER_STATE,
    FORCE_UNKNOWN_ORDER,
    FORCED_PARTIAL,
    GATE_MODE_SWITCH,
    GATE_RECOVERY,
    HELD,
    HOLD_ARM_FAULT,
    HOLD_ESTOP,
    HOLD_ROBOT_FAULT,
    NO_ROBOT,
    OPERATOR_ABORT,
    PARTIAL,
    RESULT_ESTOP,
    SHIPPED,
    SWAP,
    TRIP_ASSIGNED,
    TRIP_FILLING,
    TRIP_FILLING_PAUSE,
    TRIP_RECEIVED,
    TRIP_TRANSPORTING,
    ArmDeclined,
    ArmFailedCmd,
    ArmFault,
    ArmFillCmd,
    ArmFillPaused,
    ArmFillPlaced,
    ArmFillProgress,
    ArmFillResult,
    ArmFillResumed,
    ArmLate,
    ArmLost,
    ArmDropCmd,
    ArmResetCmd,
    ArmStationBlocked,
    ArmStopCmd,
    ArmSwapCmd,
    ArmSwapResult,
    CancelDispatchCmd,
    DispatchCmd,
    EventOut,
    ManualShipReleaseCmd,
    ReleaseCmd,
    ReportOrderCmd,
    ReportTripCmd,
    RobotFaultCmd,
)
from fleet_core.orders import stand
from fleet_core.orders.recovery import RL_ARM, OrderRecovery, _count, _DetachedHold
from fleet_core.orders.stand import StandFlow, StandOutcome

# ---- 다른 모듈이 가져다 쓰는 상태 이름 ----
FILLING = "FILLING"
SWAPPING = "SWAPPING"
EMPTY = "EMPTY"
FULL = "FULL"
NONE = "NONE"

# ---- 로봇이 답을 기다리는 팔 작업 종류(`_RobotRecord.asked`, 설계 4.1) ----
ASK_FILL = "fill"
ASK_SWAP = "swap"
# 담기 일시 중지(팔의 FILLING_PAUSE) 중. ArmFillPaused가 두고, 관리자가 풀 때까지 step이 다시 묻지
# 않는다. 서비스 정지(run_mode PAUSE)와는 무관하다(설계 4.4).
ASK_PAUSED = "paused"
# 팔 재시작(ArmFillPlaced)으로 목표가 사라진 뒤 관리자 [복구](ArmFillResumed)를 기다리는 중.
# 그동안 step이 남은 상품을 다시 묻지 않는다(설계 4.4, 팔 관제 합의 ⑪).
ASK_RESUME = "resume_wait"
# arm/jobs.py _block_of가 팔 상태 끊김 때 막힘 글에 넣는 조각(읽기만 한다)
ARM_STATE_UNKNOWN = "state unknown"


@dataclass
class _Bound:
    """로봇에 묶인 주문 한 건의 진행(설계 4.1). 묶을 때 만들고 담기 결과 · 보고가 칸을 채운다."""
    order_id: str
    items: dict[str, int]  # 주문한 품목별 수(묶을 때 복사, 바뀌지 않음)
    placed: dict[str, int]  # 확정된 품목별 담은 수. 결과 · 재시작 보고 · HELD 때 더해진다
    missing: dict[str, int]  # 확정된 품목별 못 담은 수. 담기 성공 결과 또는 마무리에서 정해진다
    # 지금 목표의 진행 보고(ArmFillProgress)로 받은 품목별 수. placed에는 아직 안 들어 있다.
    # 결과(ArmFillResult) · 재시작(ArmFillPlaced) 보고의 placed는 그 목표 몫 전체를 다시 실어
    # 오므로, 그때 progress는 placed에 더하지 않고 버린다(더하면 두 번 센다). progress를 placed에
    # 더하는 것은 결과 없이 HELD가 되는 ArmFault 때뿐이다. 더한 뒤 비우므로 두 번 세지 않는다.
    progress: dict[str, int]
    reported_filling: bool  # 이 주문의 FILLING 보고를 이미 냈는지(주문당 첫 담기 요청에서 한 번만)
    # 개발자 강제 종료(OPERATOR_ABORT) 결과를 받았는지. 켜지면 끝 보고가 PARTIAL(담은 게 없으면
    # CANCELED)이고 end_reason에 이유를 싣는다. 시간 초과 뒤 늦게 온 결과로 켜진 뒤 ArmFault가
    # 따라오면(HELD) 되돌린다.
    aborted: bool = False
    missing_before_abort: dict[str, int] | None = None  # 강제 종료 표시 전의 missing(되돌릴 값)
    # 관리자 force_partial로 담은 만큼만 출고하는지. 켜지면 끝 보고가 PARTIAL, end_reason FORCED_PARTIAL
    forced: bool = False
    # 지금 담기 목표로 팔에 요청한 품목별 수(_remaining 값). RECOGNITION_SHORT 사건의 need에 쓴다.
    asked_items: dict[str, int] = field(default_factory=dict)
    # 담기 결과(ArmFillResult)의 쥐고 있던 상품(행방을 모름), 품목별 누적. 보고에는 싣지 않고
    # 담은 수 판단(_count(placed, progress, uncertain) > 0)에만 쓴다(설계 5-1).
    uncertain: dict[str, int] = field(default_factory=dict)


@dataclass
class _LastFinal:
    """로봇이 마지막으로 낸 끝 보고(수동 출고 C-05). acked는 브리지가 그 보고를 받았다는 표시."""
    order_id: str
    status: str
    acked: bool = False


@dataclass
class _RobotRecord:
    """로봇 한 대의 주문 쪽 기록(설계 4.1, pseudocode.md 2장)."""
    stage: str = ""
    basket: str = EMPTY
    order: _Bound | None = None
    last_order_id: str = ""
    outbound_goal: int | None = None
    # 출고대(OUTBOUND) 호출이 연달아 실패한 횟수. 성공하면 0. 한도(dispatch_retry_limit)를 넘으면
    # RobotFaultCmd를 내고 값을 남겨 두어, 빈 바구니 받기가 같은 로봇에 곧바로 호출을 다시 내지
    # 못하게 한다.
    dispatch_failures: int = 0
    dispatch_retry_at: float | None = None
    dispatch_reason: str = ""
    asked: str = ""
    bound: int = 0  # 묶을 때마다 +1. 늦은 팔 결과가 같은 묶음인지 가리는 번호
    held: str = ""  # 팔 고장으로 붙잡혔으면 "ARM_FAULT"
    isolated: str = ""  # 교통 층이 격리했으면 그 이유(C-02). 치움 · 다시 투입에서 지워진다
    # 이 Pode의 운반이 비상정지에 걸렸는지(ES-04). 켜져 있으면 팔 보고는 `_estop_report`로 간다.
    # 팔 답을 기다리는 동안은 해제로 지우지 않는다(해제 뒤에 온 팔 답도 정지 판단으로 가게). 판단이
    # 끝난 로봇은 막음을 풀 때(on_estop_block(False)) 지워지고, 새 일(묶기 · 출고 호출) · 바구니 확인 ·
    # 치움 · 리셋 · 다시 투입에서도 지워진다.
    estop_caught: bool = False


class OrderOrchestrator(OrderRecovery):
    def __init__(self, stations, params, robots, clock):
        """FleetManager가 시작할 때 한 번 만든다.

        stations: 스테이션 id -> 스테이션. action이 FILL인 곳이 WORK, SWAP인 곳이 OUTBOUND다.
        params: FleetParams. 주문 처리는 basket_capacity, ship_partial, dispatch_retry_wait_s,
            dispatch_retry_limit, stand_kinds(RL 상품은 대기 주문에서 뺌)를 쓴다.
        robots: 로봇 이름들.
        clock: 지금 시각(초)을 주는 함수.
        """
        self.params = params
        self.shipped = 0
        self._stations = stations
        self._clock = clock
        self._names = tuple(robots)
        # ---- 주문판과 작업대 호출 ----
        self._work = next(sid for sid, st in stations.items() if st.action == FILL)
        self._run_mode = "RUN"
        self._board = []
        self._over_capacity = set()  # 용량 초과를 이미 알린 주문 id
        self._open_calls = []  # 열어 둔 WORK 호출 id, 연 순서
        self._next_call = 1
        # 설계 4.1: 로봇별 기록. 예전 `_bound`(로봇 -> OrderRecord)는 `_robots[...].order`로 옮겼다.
        self._robots = {name: _RobotRecord() for name in robots}
        self._final = set()  # 최종 보고(SHIPPED/PARTIAL/CANCELED)를 낸 주문 id
        self._holds = {}  # 로봇에 묶인 보류: 주문 id -> (로봇, 사유)
        # 로봇에서 떨어진 보류(설계 5-1): 주문 id -> _DetachedHold(품목별 주문 · 담은 · 뺀 · uncertain 수).
        # 치움(on_robot_removed)이 담은 것이 있는 주문을 Pode에서 떼며 넣는다.
        self._detached = {}
        # 재시작 · 모드 전환 뒤 되살린 떨어진 보류의 id(설계 5-2 2번, on_recover가 채움). 버튼 보고의 답이
        # LATE_REPORT면 이 보류만 풀지 않는다(5-2 6번).
        self._revived: set[str] = set()
        # 재배정 대기(C-04, H-6): 로봇에서 뗀 주문 id -> 떼어 낸 주문 기록(items · placed 그대로).
        # 끝나지 않은 주문이라 central 주문판에 남으므로 _waiting_orders에서 따로 뺀다. fleet을 다시
        # 켜면 브리지 목록(on_recover, 로봇 없는 FILLING_PAUSE)으로 되살린다.
        self._parked = {}
        # 확정된 뺀 수([보충 불가])를 다시 묶을 때까지 지니는 곳: 주문 id -> {상품: 수}. 재배정 대기에서
        # 꺼낼 때와 다시 묶인 Pode를 첫 담기 전에 치울 때 넣고, _bind가 꺼내 새 _Bound에 채운다.
        # 주문판에 없는 id는 on_order_board가 지운다(C-03 설계 4-1).
        self._carry_missing = {}
        # 교환(SWAP) 스테이션 = OUTBOUND. _start_outbound의 DispatchCmd 목적지이자 ArmSwapCmd
        # 스테이션.
        self._outbound = next((sid for sid, st in stations.items() if st.action == SWAP), "")
        # 수동 출고(C-05): 로봇 -> (건, SHIPPED/PARTIAL). 끝 보고 승인을 기다리는 동안 그 Pode는
        # step이 아무것도 묻지 않는다. 승인(on_report_applied)이 오면 풀고 ManualShipReleaseCmd를 낸다.
        self._manual = {}
        # 로봇 -> 마지막 끝 보고. 빈 바구니 놓기까지 끝난 뒤 수동 출고가 들어와도 보고 승인을 기다릴지
        # 가리는 데 쓴다. 메모리에만 있다.
        self._last_final = {}
        self._blocked = {}  # 막힌 스테이션 id -> 막힘 글(설계 4.5). ArmStationBlocked가 넣고 뺀다
        # 배정 닫힘 이유(C-01 ②). 비어 있으면 열림(F-10). set_dispatch_gate가 on_dispatch_gate로 넘긴다.
        self._gate = frozenset()
        # 배정이 닫혀 거둔 WORK 호출 id. 거두기 전에 닿은 Pode의 늦은 답을 묶지 않고 놓아 주려고 둔다.
        self._withdrawn = set()
        # 결과를 잃은 팔 작업(C-02, pseudocode 5장 "늦은 팔 결과"): goal id -> (로봇, 주문 id, bound,
        # 잃을 때의 진행 수). 치움이 아닌 ArmLost가 주문이 묶인 로봇에 오면 적는다. 격리된 로봇은 이
        # 작업의 늦은 결과(ArmLate)나 치움을 기다린 뒤 판단한다. 정지 보류(ESTOP)는 기다리지 않고 늦은
        # 결과를 수량에만 넣는다(ES-04 결정 2). 치움 · 다시 투입 · 리셋에서 그 로봇 것을 지운다.
        self._lost = {}
        # 비상정지 전역 막음(ES-04): 정지 중 · 값 모름 · 해제 뒤 PAUSE. 켜져 있으면 step이 아무것도
        # 묻지 않는다(담기 · 교환 · 출고 호출 · 빈 바구니 받기 0). on_estop이 켜고 on_estop_block이 바꾼다.
        self._estop_block = False
        # 바구니 확인 대기(C-01 F-18 · ES-09) Pode. 매니저 set_basket_check가 교통 층 다음에 넣고, 확인 대기
        # 길 [다시 투입](on_basket_checked) · 격리 길 [다시 투입](on_robot_reinstated)이 뺀다. 이 Pode는
        # 바구니를 모르므로 빈 바구니를 받으러 가지 않는다(새 호출은 교통 층이 이미 주지 않음).
        self._checking: set[str] = set()
        # ---- RL 세우기(RL 계획 2) ----
        # 세우기 작업 하나와 시작 조건. 재시작하면 새로 만들어져 바구니는 "모름"(거짓)이다.
        self._stand = StandFlow(params)
        # 보낸 RL 건의 품목(운반 건 -> {상품: 수}). 결과 보고 · 보류에 싣는다. 주문판에서 빠져도 지금
        # 작업의 결과를 받을 수 있게 그 건은 남긴다.
        self._stand_items: dict[str, dict[str, int]] = {}
        # 멈춘 RL 건(FILLING_PAUSE). [담기 재개] · [보충 불가] · [강제 종료]를 기다린다(S-7).
        self._stand_paused: set[str] = set()
        self._out = []

    @property
    def service_paused(self) -> bool:
        """마지막 주문판의 run_mode가 PAUSE인지(설계 4.8).

        FleetManager.tick이 이 값을 읽어, 정지 중에도 로봇별 step을 불러
        이미 묶인 주문을 끝까지 진행시킨다.
        """
        return self._run_mode == "PAUSE"

    def _recovering(self) -> bool:
        """fleet 재시작 복구 중(또는 모드 바꾸는 중)인지. 이때 관리자 버튼은 NOT_READY(Q-17)."""
        return bool(self._gate & {GATE_RECOVERY, GATE_MODE_SWITCH})

    def on_dispatch_gate(self, reasons) -> None:
        """배정 닫힘 이유가 바뀔 때 불린다. 닫히면 정지처럼 열린 WORK 호출을 거두고, 열리면 다시 맞춘다."""
        self._gate = frozenset(reasons)
        if not self._gate:
            self._withdrawn.clear()
        self._match_calls()

    # ---- 주문판, 배차, 팔 보고 입력 ----
    def on_order_board(self, run_mode, orders) -> None:
        """central의 주문판이 올 때마다 불린다. 검사를 통과한 주문판만 온다.

        run_mode: "RUN", "PAUSE", "STOP". orders: OrderRecord 목록이고 목록 순서가 우선순위다.
        낼 수 있는 출력: DispatchCmd(로봇 이름 없이 WORK를 부르는 열린 호출), CancelDispatchCmd,
        EventOut(WARN, ORDER_OVER_CAPACITY).
        """
        self._run_mode = run_mode
        self._board = list(orders)
        # ---- 설계 4.6 / pseudocode 2단계: 새 주문판에 없는 id는 집합 · 목록에서 지움 ----
        # 최종 보고 집합, 보류 목록, 재배정 대기 목록에서 지운다.
        # (안 지우면 같은 id가 다시 올 때 이미 끝난 주문으로 오해하고, 집합도 끝없이 커짐)
        on_board = {o.order_id for o in self._board}
        self._final &= on_board
        self._holds = {k: v for k, v in self._holds.items() if k in on_board}
        # 되살린 보류 · 재배정 대기(_revived)와 ESTOP 보류(R2-09)는 이 정리와 뗀다(설계 5-2 2번).
        # 주문판이 늦거나 한 번 비어 와도 지우지 않아야 다시 들어올 때 새 주문으로 다른 Pode에 묶이지 않는다.
        keep = on_board | self._revived | {k for k in self._detached if self._like_revived(k)}
        self._detached = {k: v for k, v in self._detached.items() if k in keep}
        self._parked = {k: v for k, v in self._parked.items() if k in keep}
        self._carry_missing = {k: v for k, v in self._carry_missing.items() if k in on_board}
        # RL: 멈춘 건(_stand_paused) · 다시 보내기를 기다리는 건(retry_trip)과 그 품목도 같은 까닭으로
        # 여기서 지우지 않는다. 지우면 다시 들어올 때 [담기 재개] 없이 다시 보내거나 다른 RL 건이 같은
        # 작업대를 쓴다. 끝 보고 · [강제 종료] · 리셋 · 비상정지 보류로만 빠진다. 지금 작업도 그대로 결과를
        # 기다린다. 감수하는 값: central이 다른 길로 그 건을 닫으면 리셋까지 S-7이 막는다(판단 8의 RL 보류와 같음).
        # ---- 설계 4.6: held 로봇의 주문이 빠지면 로봇의 주문만 비움 ----
        # 로봇은 붙잡은 채 둔다. 풀기는 2차의 치움 몫이라 여기서 하지 않는다.
        for rec in self._robots.values():
            if rec.held and rec.order is not None and rec.order.order_id not in on_board:
                rec.order = None
        # ---- 용량 초과 기록: 새 주문판에 남아 있고 여전히 넘는 id만 ----
        capacity = self.params.basket_capacity
        over = {o.order_id for o in self._board if sum(o.items.values()) > capacity}
        for order in self._board:
            if order.order_id in over and order.order_id not in self._over_capacity:
                n = sum(order.items.values())
                self._out.append(EventOut(
                    "WARN", "ORDER_OVER_CAPACITY",
                    f"{order.order_id}: {n} items exceed the basket capacity of {capacity}"))
        self._over_capacity = over
        self._match_calls()

    def on_dispatch_feedback(self, goal_id, robot_id, phase) -> None:
        """교통 층이 호출의 진행을 알릴 때 불린다.

        goal_id: DispatchCmd에 넣은 번호. robot_id: 호출을 맡은 로봇(없으면 ""). phase: 진행 단계.
        phase가 NO_ROBOT이면 맡을 로봇이 없다는 뜻이다.
        낼 수 있는 출력: EventOut(WARN, NO_ROBOT_AVAILABLE).
        """
        if phase != NO_ROBOT:
            return
        ids = [o.order_id for o in self._waiting_orders()]
        self._out.append(EventOut("WARN", "NO_ROBOT_AVAILABLE",
                                  f"{ids} wait and no robot can take them"))

    def on_dispatch_result(self, goal_id, success, robot_id, reason="") -> None:
        """로봇이 스테이션에 닿았거나 호출이 실패했을 때 불린다.

        goal_id: DispatchCmd에 넣은 번호. success: 스테이션에 닿았는지. robot_id: 닿은 로봇.
        reason: 실패 이유.
        낼 수 있는 출력: EventOut(ORDER_BOUND), ReportTripCmd(ASSIGNED), DispatchCmd,
        CancelDispatchCmd.
        """
        # ---- 설계 4.3 / pseudocode 5단계: outbound_goal과 같으면 그 로봇의 OUTBOUND 결과 ----
        # outbound_goal은 로봇마다 새 id라 겹치지 않고, WORK 열린 호출 id와도 같은 번호표에서 나와
        # 겹치지 않는다.
        for orec in self._robots.values():
            if orec.outbound_goal == goal_id:
                orec.outbound_goal = None
                if success:
                    orec.stage = SWAPPING
                    orec.dispatch_failures = 0
                    orec.dispatch_retry_at = None
                elif reason == RESULT_ESTOP:
                    # 비상정지가 끝낸 호출(확인 대기로 풂 · 막음 중 거절): 지우기만 하고 실패로 세거나 다시
                    # 부르지 않는다(TT-120 검토 12-18 2차). 확인 대기면 [다시 투입]이 바구니를 정하고, 아니면
                    # 풂 뒤 빈 바구니 받기(_step_idle)가 다시 부른다. 세면 확인 대기 Pode가 2초 뒤 새 출고
                    # 호출로 떠나 [다시 투입](EMPTY) 뒤 출고대로 헛걸음한다
                    pass
                else:
                    # 바로 다시 부르지 않고 dispatch_retry_wait_s(2.0 s) 뒤 step이 다시 부른다(고장
                    # 폭주 방지).
                    orec.dispatch_failures += 1
                    orec.dispatch_retry_at = self._clock() + self.params.dispatch_retry_wait_s
                    orec.dispatch_reason = reason
                return
        # ---- 열린 호출이 아닌 답은 무시 ----
        if goal_id in self._withdrawn:
            # 배정이 닫혀 거둔 호출에 거두기 전 닿은 Pode의 답이 늦게 옴: 묶지 않고 놓아 준다.
            self._withdrawn.discard(goal_id)
            rec = self._robots.get(robot_id)
            if success and self._gate and rec is not None and self._can_bind(rec):
                self._out.append(ReleaseCmd(robot_id))
            return
        if goal_id not in self._open_calls:
            return
        self._open_calls.remove(goal_id)
        # ---- 설계 4.3: 묶을 자격이 있는 로봇이 닿았을 때만 묶거나 놓아 줌 ----
        # 모르는 로봇의 답은 자격이 없어 아래를 건너뛰고, 호출만 아래 _match_calls에서 다시 열린다.
        rec = self._robots.get(robot_id)
        if success and rec is not None and self._can_bind(rec):
            waiting = self._waiting_orders()
            # 설계 4.8 방어 코드: 정지가 되면 _match_calls가 열린 호출을 모두 거두므로 정상
            # 흐름에서는 여기 안 온다. 거두기 전에 닿은 답이 같은 틱에 늦게 오는 경우만 막으려고
            # 묶지 않고 놓아 준다.
            if waiting and not self.service_paused and not self._gate:
                self._bind(robot_id, waiting[0])
            else:
                # pseudocode 2단계: 묶을 주문이 그새 사라졌으면 놓아 준다. 안 놓으면 작업대 구역을
                # 잡은 채 남음.
                self._out.append(ReleaseCmd(robot_id))
        # 자격 없음(예: held 로봇)이면 묶지도 놓지도 않는다. 놓으면 붙잡아 둔 뜻이 사라진다(설계
        # 4.3).
        # ---- 실패한 호출은 새 id로 다시 열림 ----
        self._match_calls()

    def on_arm_report(self, report) -> None:
        """팔 작업 층(ArmJobs)의 보고가 올 때 불린다.

        report: ARM_REPORTS(common/commands.py) 가운데 하나. 로봇 이름이 없는 ArmLate ·
        ArmStationBlocked는 로봇 기록 없이 처리한다.
        낼 수 있는 출력: ArmFailedCmd, ArmResetCmd, ReportOrderCmd, ReportTripCmd, ReleaseCmd,
        DispatchCmd, CancelDispatchCmd, EventOut.
        """
        # ---- 로봇 기록이 필요 없는 보고(설계 4.4 ArmLate, 4.5 ArmStationBlocked) ----
        if isinstance(report, ArmStationBlocked):
            # 설계 4.5: reason이 있으면 막힘, 비면 풀림. EventOut은 내지 않는다(ArmJobs가 이미 냄).
            # 막힘이 바뀌면 열린 호출 수를 바로 다시 맞춘다(막히면 0으로 거두고, 풀리면 대기 주문
            # 수로 다시 연다).
            if report.reason:
                self._blocked[report.station_id] = report.reason
            else:
                self._blocked.pop(report.station_id, None)
            self._match_calls()
            return
        if isinstance(report, ArmLate):
            self._on_late(report)
            return
        # 설계 4.4: 모르는 로봇 이름은 무시.
        rec = self._robots.get(getattr(report, "robot", None))
        if rec is None:
            return
        # 설계 3-3: 수동 출고 승인을 기다리는 Pode의 팔 보고는 이미 사람이 끝낸 일이라 버린다.
        if report.robot in self._manual and isinstance(
                report, (ArmSwapResult, ArmFault, ArmDeclined, ArmLost)):
            return
        # C-02: 격리된 로봇의 팔 답은 격리 뒤 판단으로 간다(진행 보고만 아래 보통 길).
        if rec.isolated and not isinstance(report, ArmFillProgress):
            self._isolated_report(rec, report)
            return
        # ES-04: 정지에 걸린 로봇의 팔 답은 정지 판단으로 간다(진행 보고만 아래 보통 길). 기다리던 답의
        # 사유가 ESTOP이면 fleet의 정지보다 먼저 온 것이라 이 로봇도 정지에 걸린 것으로 본다.
        if not isinstance(report, ArmFillProgress) and (
                rec.estop_caught or (self._estop_result(report) and rec.asked in (ASK_FILL, ASK_SWAP))):
            rec.estop_caught = True
            self._estop_report(rec, report)
            return
        if self._estop_result(report):
            # 기다리지 않던 ESTOP 결과(이미 버린 목표 등): 보통 길로 보내면 took_full이면 출고, 아니면
            # ArmFailedCmd(재시도)가 될 수 있어 아무것도 하지 않는다. 결과 사건은 팔 작업 층이 이미 남긴다.
            return
        if isinstance(report, ArmDeclined):
            # 설계 4.4: 팔이 거절하면 asked만 비워 다음 step이 다시 묻게 한다. 보고는 내지 않는다.
            if rec.asked in (ASK_FILL, ASK_SWAP):
                rec.asked = ""
        elif isinstance(report, ArmFillResult):
            b = rec.order
            # 담기를 물어 둔 상태(asked fill)의 결과만 받는다. 묻지 않았거나 일시 중지 · 재개 대기
            # 중에 온 결과는 이미 ArmJobs가 버린 목표의 것이라 수량에 더하면 두 번 센다(설계 4.4).
            if b is None or rec.asked != ASK_FILL:
                return
            rec.asked = ""
            # 결과의 placed는 이번 목표 몫 전체라 진행 값을 비워야 같은 상품이 두 번 더해지지
            # 않는다(설계 4.4). placed_confirmed는 쓰지 않는다(설계 4.4: Phody는 둘을 같게 보냄).
            for item, n in report.placed.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            # 쥐고 있던 상품은 담은 수 판단에만 더한다(설계 5-1). 보고 · missing에는 넣지 않는다.
            for item, n in report.uncertain.items():
                b.uncertain[item] = b.uncertain.get(item, 0) + n
            if report.success:
                # pseudocode 4단계: 성공이면 못 담은 것을 확정한다(없으면 빈 dict라 전량 출고).
                b.missing = self._remaining_of(b.items, b.placed)
            elif report.reason == OPERATOR_ABORT:
                # 개발자 강제 종료: 다시 담지 않고 담은 것으로 끝낸다. 못 담은 것은 items - placed
                # (쥔 채 행방을 모르는 상품은 placed에 없으므로 못 담음에 든다). ArmFault가 따라오면
                # (시간 초과 뒤 늦은 결과) 되돌릴 수 있게 이전 missing을 둔다.
                b.missing_before_abort = dict(b.missing)
                b.missing = self._remaining_of(b.items, b.placed)
                b.aborted = True
            else:
                # 재시도 여부는 ArmJobs가 정한다(NOT_READY만). 여기서는 알리기만 하고 missing은
                # 건드리지 않는다.
                self._out.append(ArmFailedCmd(report.robot))
                if report.reason == "RECOGNITION_ERROR":
                    # U-13: 요청한 수와 못 담은 수를 사건으로 남긴다. 이 수는 확정된 missing
                    # (DB qty_missing)이 아니므로 b.missing에 넣지 않는다.
                    # C-09a ④: detail은 브리지가 alert.detail(jsonb)에 그대로 넣는 JSON이다
                    detail = json.dumps({"order_id": b.order_id, "need": dict(b.asked_items),
                                         "short": dict(report.missing)},
                                        sort_keys=True, ensure_ascii=False)
                    self._out.append(EventOut("WARN", "RECOGNITION_SHORT", detail, report.robot,
                                              trip_id=b.order_id))
        elif isinstance(report, ArmFillProgress):
            b = rec.order
            # asked fill일 때만: 결과로 progress를 비운 뒤 늦게 온 진행이 되살아나 placed를 두 번
            # 세게 하지 않는다 (설계 4.4). 일시 중지 · 재개 대기 중에는 목표가 없어 진행이 올 수
            # 없다.
            if b is None or rec.asked != ASK_FILL:
                return
            # 설계 4.4: 진행은 지금 목표의 것이라 덮어쓴다. 보고의 missing은 실제로 못 담은
            # 것(order.missing)만.
            b.progress = dict(report.placed)
            self._report_trip(report.robot, TRIP_FILLING)
        elif isinstance(report, ArmFillPaused):
            # 설계 4.4 / 팔 관제 합의 ①: 결과로 끝난 담기 실패(NOT_READY 외)는 관제가 다시 보내지
            # 않고 관리자를 기다린다. ArmFillResult(asked 비움) 바로 뒤에 오므로 asked를 paused로
            # 두어 step이 다시 묻지 않게 한다. missing은 order.missing만 싣는다(팔 결과의 missing
            # 확정은 [보충 불가]라 2차). 풀 길이는 1차에 없다.
            rec.asked = ASK_PAUSED
            b = rec.order
            if b is not None:
                # C-03: 인식 부족인데 하나도 못 담았으면 Pode를 붙잡아 두지 않고 재배정 대기로
                # 보낸다(담은 합계 = placed + progress + uncertain). 그 밖에는 Pode 작업대 대기다.
                if (report.reason == "RECOGNITION_ERROR"
                        and _count(b.placed, b.progress, b.uncertain) == 0):
                    self._park(report.robot, report.reason)
                else:
                    self._report_trip(report.robot, TRIP_FILLING_PAUSE, report.reason)
        elif isinstance(report, ArmFillPlaced):
            # 팔 관제 합의 ⑪: 팔 재시작으로 목표가 사라졌다. 담은 수는 바로 더해 이후 고장 ·
            # 보류에도 빠지지 않게 한다. 담기를 묻고 있거나(fill) 일시 중지(paused)였던 로봇만: 그
            # 밖에는 ArmJobs가 보낼 수 없는 보고다.
            b = rec.order
            if b is None or rec.asked not in (ASK_FILL, ASK_PAUSED):
                return
            for item, n in report.placed.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            # 운반 건 보고는 내지 않는다: [복구]를 기다리는 동안 FILLING 그대로고 관리자는
            # ARM_RESTARTED(WARN)로 안다(설계 4.4). held(쥔 상품의 행방을 모름)여도 여기서는 같다.
            # 바로 뒤 ArmFault가 asked를 비우고 보류한다.
            rec.asked = ASK_RESUME
        elif isinstance(report, ArmFillResumed):
            # 팔 관제 합의 ⑪: 관리자 [복구]. resume_wait일 때만 비워 다음 step이 남은 상품으로 새
            # 목표를 낸다. 그 밖의 상태(예: 이미 ArmFault로 비워졌거나 담기 중)에서는 asked를
            # 건드리지 않는다.
            if rec.asked == ASK_RESUME:
                rec.asked = ""
        elif isinstance(report, ArmFault):
            # 설계 4.4: 재시도 한도 초과나 무응답으로 팔 작업을 포기했다. 로봇을 붙잡고 주문은
            # 로봇에 묶어 둔다. 주문이 없으면(이미 끝난 뒤의 고장) 보고할 곳이 없어 붙잡기만 한다.
            rec.asked = ""
            rec.held = HOLD_ARM_FAULT
            b = rec.order
            if b is not None:
                # 담는 중에 받은 진행분(progress)은 결과(ArmFillResult)가 오지 않을 것이라 여기서
                # placed로 옮긴다. 안 옮기면 직전 FILLING 보고가 2개였는데 HELD 보고는 0개가 된다.
                # 옮기고 비우므로, 결과 · 재시작 보고로 이미 비워진 경우(progress가 {})와 겹쳐 두 번
                # 세지 않는다.
                for item, n in b.progress.items():
                    b.placed[item] = b.placed.get(item, 0) + n
                b.progress = {}
                if b.aborted and report.kind == FILL and b.missing_before_abort is not None:
                    # 앱의 강제 종료 결과(missing_before_abort가 있음) 바로 뒤의 FILL ArmFault(시간 초과
                    # 뒤 늦은 결과)는 강제 종료가 아니라 보류로 처리한다: 표시와 missing을 되돌린다.
                    # abort_trip 경로는 missing_before_abort를 채우지 않아 되돌리지 않는다. 출고대
                    # 교환(SWAP)의 고장도 강제 종료 뒤의 일이라 되돌리지 않는다.
                    b.aborted = False
                    b.missing = b.missing_before_abort or {}
                    b.missing_before_abort = None
                self._holds[b.order_id] = (report.robot, HOLD_ARM_FAULT)
                # 못 담은 것은 items - placed(확정 전이라 order.missing이 아님). 강제 출고(2차)가 이
                # 값으로 끝낸다.
                self._out.append(ReportOrderCmd(
                    b.order_id, report.robot, HELD, dict(b.placed),
                    self._remaining_of(b.items, b.placed), report.reason, HOLD_ARM_FAULT))
        elif isinstance(report, ArmLost):
            # 설계 4.4: asked만 비운다. 바로 뒤 ArmFault가 보류한다. paused · resume_wait는 목표가
            # 이미 없는 상태라 건드리지 않는다. 치움 · 격리로 버린 목표(cleared)가 아니면 잃은 작업으로
            # 적어, 나중에 격리되면 그 늦은 결과를 기다린다(C-02).
            if rec.asked in (ASK_FILL, ASK_SWAP):
                rec.asked = ""
            self._remember_lost(rec, report)
        elif isinstance(report, ArmSwapResult):
            # pseudocode 6단계 / 설계 4.4: asked를 비운 뒤 차례로 판단한다. 격리 로봇은 위에서 따로 간다.
            rec.asked = ""
            if report.took_full and rec.basket == FULL:
                self._ship_taken(report.robot, rec)
            if report.put_empty_done and rec.basket == NONE:
                rec.basket = EMPTY
                rec.stage = ""
                self._out.append(ArmResetCmd(report.robot))
                self._out.append(ReleaseCmd(report.robot))
            else:
                # 빈 바구니를 못 놓았거나 찬 바구니를 못 뺐다. 다음 step이 남은 일만 다시 묻는다
                # (이미 뺐으면 basket NONE이라 take_full=False). 재시도 한도는 ArmJobs가 ArmFault로
                # 끝낸다.
                self._out.append(ArmFailedCmd(report.robot))

    def _ship_taken(self, robot, rec) -> None:
        """찬 바구니를 뺐다: basket NONE, 7단계 끝 보고(pseudocode 6 · 7단계).

        보고는 찬 바구니를 뺀 순간에 나가고 빈 바구니 놓기는 그 뒤다. 주문이 이미 없으면(held 주문이
        주문판에서 빠진 경우 등) 보고할 곳이 없어 건너뛴다."""
        rec.basket = NONE
        b = rec.order
        if b is not None:
            self._report_final(robot, PARTIAL if b.missing or b.aborted or b.forced else SHIPPED)

    # ---- 격리와 결과를 잃은 팔 작업 (C-02, 설계 5-2 7 · 8번, pseudocode 5장) ----
    def _remember_lost(self, rec, report) -> None:
        """치움 · 격리로 버린 것(cleared)이 아닌 ArmLost를 주문이 묶인 로봇이면 `_lost`에 적는다."""
        if not report.cleared and rec.order is not None:
            # 잃을 때의 진행 수도 적는다: 늦은 결과가 이 수를 대체한다(_add_late_fill, P13)
            self._lost[report.goal_id] = (report.robot, rec.order.order_id, rec.bound,
                                          dict(rec.order.progress))

    def _forget_lost(self, robot) -> None:
        """robot의 결과를 잃은 작업 기록을 지운다(치움 · 다시 투입)."""
        self._lost = {g: v for g, v in self._lost.items() if v[0] != robot}

    def _isolated_report(self, rec, report) -> None:
        """격리된 로봇의 팔 답. 성공 · 실패 · ArmFailedCmd · 보류 갈래로 가지 않고 격리 뒤 판단으로 간다.

        ArmFillPlaced(팔 재시작)는 담은 수로 더하고 판단한다. ArmFillPaused · ArmFillResumed · 치움 ·
        격리로 버린 ArmLost(cleared)는 무시한다.
        """
        robot = report.robot
        b = rec.order
        if isinstance(report, ArmFillResult):
            # 묻지 않았던 결과는 버린 목표의 것이라 세지 않는다(보통 길과 같음)
            if b is None or rec.asked != ASK_FILL:
                return
            rec.asked = ""
            for item, n in report.placed.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            for item, n in report.uncertain.items():
                b.uncertain[item] = b.uncertain.get(item, 0) + n
        elif isinstance(report, ArmFillPlaced):
            # 격리 중 팔 재시작: 결과는 오지 않고 ArmJobs는 [복구]를 기다린다. 보통 길처럼 담은 수를
            # 더하고, [복구] 대기를 버린 뒤(ArmDropCmd) 판단한다. 쥔 상품의 행방을 모르면(held) 담은
            # 것이 없어도 보류로 가게 로봇에 묶인 보류로 적어 둔다(최종 리뷰 I1).
            if b is None or rec.asked != ASK_FILL:
                return
            for item, n in report.placed.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            if report.held:
                self._holds[b.order_id] = (robot, HOLD_ARM_FAULT)
            else:
                self._out.append(ArmDropCmd(robot, True, b.order_id, rec.bound))
            rec.asked = ""
        elif isinstance(report, ArmSwapResult):
            rec.asked = ""
            # 사유 ESTOP이면 took_full이어도 출고하지 않는다(정지로 멈춘 교환, ES-09 최종 리뷰 M-1)
            if report.took_full and rec.basket == FULL and report.reason != RESULT_ESTOP:
                self._ship_taken(robot, rec)
            if report.put_empty_done and rec.basket == NONE:
                rec.basket = EMPTY
            # ArmResetCmd · ReleaseCmd는 내지 않는다: Pode는 격리된 채 [다시 투입]으로 풀린다
        elif isinstance(report, (ArmFault, ArmDeclined)):
            # held를 두지 않고 HELD 보고도 내지 않는다. 판단이 ROBOT_FAULT로 한 번 보고한다.
            rec.asked = ""
        elif isinstance(report, ArmLost):
            if report.cleared:
                return
            rec.asked = ""
            self._remember_lost(rec, report)
        else:
            return
        self._judge_isolated(robot)

    def _on_late(self, report) -> None:
        """결과를 잃은 팔 작업의 늦은 결과(ArmLate). `_lost`에 없으면 무시한다.

        주문이 정지 보류(떨어진 ESTOP 보류)면 수량만 넣는다(`_late_on_estop_hold`, ES-04 결정 2).
        그 밖에는 격리된 로봇이고 주문 id · bound가 지금과 같을 때만 수량에 넣고 ARM_LATE_RESULT를 낸 뒤
        격리 뒤 판단을 따진다. 담기 결과는 잃을 때의 진행 수를 대체한다(`_add_late_fill`, P13).
        격리되지 않은 로봇이면 꺼내기만 한다(늦은 placed_confirmed는 F-22 범위 밖).
        늦은 결과로는 ReleaseCmd를 내지 않는다.
        """
        lost = self._lost.pop(report.goal_id, None)
        if lost is None:
            return
        robot, order_id, bound, moved = lost
        h = self._detached.get(order_id)
        if h is not None and h.reason == HOLD_ESTOP:
            self._late_on_estop_hold(report, robot, order_id, h, moved)
            return
        rec = self._robots.get(robot)
        if (rec is None or not rec.isolated or rec.order is None
                or (rec.order.order_id, rec.bound) != (order_id, bound)):
            gone = rec is None or rec.order is None or rec.order.order_id != order_id
            if h is None and gone and self._late_moved_goods(report):
                # 보류를 정리한 뒤 온 결과 등: 그 주문이 이 로봇에도 보류에도 없어 셀 곳이 없지만, 실제로 옮긴
                # 것이 있으면 사건 한 줄은 남긴다(TT-120 검토 4-4). 수량 · 보고는 바꾸지 않는다(결정 2).
                # 아직 그 주문을 쥔, 격리되지 않은 로봇의 늦은 결과는 예전대로 조용히 버린다(F-22 범위 밖)
                self._out.append(EventOut(
                    "WARN", "ARM_LATE_RESULT",
                    f"{robot}: late {report.kind} result of goal {report.goal_id} not counted: "
                    f"{order_id} is no longer held",
                    robot, order_id))
            return
        b = rec.order
        if report.kind == FILL:
            # 격리 뒤에 잃었으면 진행 수가 아직 progress에 있다. 판단이 옮길 것을 먼저 옮기고(격리된
            # 로봇은 step이 없고 잃은 뒤 진행 보고는 받지 않으므로 progress는 잃을 때의 것) 결과로 바꾼다.
            for item, n in b.progress.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            self._add_late_fill(b.placed, report.placed or {}, moved)
            for item, n in (report.uncertain or {}).items():
                b.uncertain[item] = b.uncertain.get(item, 0) + n
        elif report.took_full and rec.basket == FULL:
            self._ship_taken(robot, rec)
            if report.put_empty_done:
                rec.basket = EMPTY
        self._out.append(EventOut(
            "WARN", "ARM_LATE_RESULT",
            f"{robot}: late {report.kind} result of goal {report.goal_id} counted for {order_id}",
            robot, order_id))  # C-09a: 운반 건 번호(order_id)를 채움
        self._judge_isolated(robot)

    @staticmethod
    def _late_moved_goods(report) -> bool:
        """늦은 결과가 실제로 상품을 옮겼는지: 담은 수가 있거나 가득 찬 바구니를 내림."""
        if report.kind == FILL:
            return any(n > 0 for n in (report.placed or {}).values())
        return bool(report.took_full)

    def _judge_isolated(self, robot) -> None:
        """격리 뒤 판단(pseudocode 5장). 격리됐고, 팔 답을 기다리지 않고, 이 로봇 · 지금 주문 ·
        지금 bound의 결과를 잃은 작업이 없을 때만 한다. 아니면 기다린다.

        주문이 있으면 진행 수를 담은 수로 옮긴 뒤, 이미 보류(로봇에 묶인 ARM_FAULT)거나 담은 것(담은
        수 + uncertain)이 있으면 로봇에서 떨어진 ROBOT_FAULT 보류(HELD 보고), 없으면 대기 주문으로
        되돌린다(ORDER_REQUEUED, RECEIVED). 이미 떨어진 보류에 있는 id면 다시 보고하지 않는다.
        주문 유무와 상관없이 held · stage · OUTBOUND 기록을 지우고 basket을 NONE으로 둔다.
        """
        rec = self._robots[robot]
        if not rec.isolated or rec.asked:
            return
        b = rec.order
        if b is not None and any(v[:3] == (robot, b.order_id, rec.bound) for v in self._lost.values()):
            return
        if b is not None:
            for item, n in b.progress.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            oid = b.order_id
            held_before = self._holds.pop(oid, None) is not None
            if oid in self._detached:
                pass  # 이미 떨어진 보류(답을 기다리는 버튼 보고 포함): 보고를 다시 내지 않는다
            elif held_before or _count(b.placed, b.uncertain) > 0:
                # 이미 보류인 주문은 담은 수와 상관없이 사유만 ROBOT_FAULT로 바꿔 보고한다(설계 5-2 7번)
                self._detached[oid] = _DetachedHold(
                    robot, HOLD_ROBOT_FAULT, dict(b.items), dict(b.placed), dict(b.missing),
                    dict(b.uncertain))
                self._out.append(ReportOrderCmd(
                    oid, robot, HELD, dict(b.placed), self._remaining_of(b.items, b.placed),
                    f"robot isolated: {rec.isolated}", HOLD_ROBOT_FAULT))
            else:
                self._out.append(EventOut("INFO", "ORDER_REQUEUED",
                                          f"{oid}: {robot} was isolated ({rec.isolated})", robot, oid))
                if b.missing:
                    self._carry_missing[oid] = dict(b.missing)
                self._report_received(oid, b.missing)
            rec.order = None
        rec.held = ""
        rec.basket = NONE
        rec.stage = ""
        rec.outbound_goal = None
        rec.dispatch_failures = 0
        rec.dispatch_retry_at = None
        rec.dispatch_reason = ""
        self._match_calls()

    @staticmethod
    def _add_late_fill(placed, late, moved) -> None:
        """늦은 담기 결과(ArmLate FILL)의 담은 수를 placed에 넣는다(P13).

        결과의 placed는 그 목표 몫 전체이고, 잃을 때의 진행 수 moved는 이미 placed로 옮겨져 있다
        (ArmFault · 판단이 옮김). 그래서 품목마다 late - moved를 더해 옮긴 진행 수를 결과로 바꾼다.
        결과가 진행 수보다 작으면 결과(팔이 확정한 수)를 따르고, 0 밑으로는 내려가지 않는다.
        """
        for item in dict.fromkeys([*late, *moved]):
            placed[item] = max(0, placed.get(item, 0) + late.get(item, 0) - moved.get(item, 0))

    # ---- 비상정지 (ES-04 · ES-09, 설계 5-1) ----
    def on_estop_block(self, on: bool) -> None:
        """비상정지 전역 막음을 켜거나 끈다(값 모름 · 정지 · 해제 뒤 PAUSE).

        끌 때(실제 풂) 판단이 끝난 로봇(팔 답을 기다리지 않음)의 `estop_caught`를 지운다. 그래야 바구니를
        모르는(NONE) Pode가 [작업 시작] 뒤 빈 바구니를 받으러 간다(설계 한계 6). 담기 · 교환 답을 기다리는
        로봇은 그대로 둔다: 해제 뒤 온 팔 답도 정지 판단으로 간다.
        출력 없음.
        """
        self._estop_block = bool(on)
        if self._estop_block:
            return
        for rec in self._robots.values():
            if rec.estop_caught and rec.asked not in (ASK_FILL, ASK_SWAP):
                rec.estop_caught = False

    def on_basket_check(self, robot, on: bool) -> None:
        """바구니 확인 대기 표시를 켜고 끈다(매니저 set_basket_check). 모르는 로봇은 무시. 출력 없음."""
        if robot not in self._robots:
            return
        if on:
            self._checking.add(robot)
        else:
            self._checking.discard(robot)

    def _undecided(self, rec) -> bool:
        """정지에 걸리고 아직 판단 전인지: 담기 · 교환 답을 기다리거나 주문이 아직 묶여 있다."""
        return rec.estop_caught and (rec.order is not None or rec.asked in (ASK_FILL, ASK_SWAP))

    def estop_undecided(self) -> tuple[str, ...]:
        """정지 판단이 팔 답을 기다리는 Pode 이름들(이름 순). 조회만(Critical 2, 전환 리셋 대기)."""
        return tuple(sorted(r for r, rec in self._robots.items() if self._undecided(rec)))

    def estop_hold_robots(self) -> frozenset:
        """해제 때 바구니 확인 대기로 둘 Pode: 사유 ESTOP인 떨어진 보류의 Pode와 판단 전 Pode(Critical 3).
        조회만."""
        # Pode만(RL_ARM 보류는 바구니 확인 대상이 아님)
        held = {h.robot for h in self._detached.values()
                if h.reason == HOLD_ESTOP and h.robot in self._robots}
        return frozenset(held | set(self.estop_undecided()))

    def on_estop(self) -> None:
        """비상정지가 걸렸을 때 불린다(설계 5-1). 전역 막음을 켜고 진행 중 운반 건을 정지에 건다.

        격리된 Pode와 수동 출고 대기 Pode는 건드리지 않는다. 쉬던 Pode(주문 · stage · 출고 호출 · 팔
        대기가 모두 없음)도 건드리지 않는다(P1). 나머지는 `estop_caught`를 켜고, 일시 중지 · [복구]
        대기는 팔 작업을 버린 뒤(ArmDropCmd), 로봇마다 `_judge_estop`으로 판단한다. 담기 · 교환 답을
        기다리는 로봇은 그 답이 온 뒤 판단한다.
        RL 세우기 작업은 취소하고(결과가 오면 ESTOP 보류), 다시 보내기를 기다리던 RL 건(DB는 이미
        FILLING)은 곧바로 ESTOP 보류로 둔다. 멈춘 RL 건(FILLING_PAUSE)은 버튼 없이 움직이지 않으므로 둔다.
        낼 수 있는 출력: ArmDropCmd, ReportOrderCmd(HELD), DispatchCmd, CancelDispatchCmd, StandCancelCmd.
        """
        self._estop_block = True
        cancel = self._stand.cancel(stand.CANCEL_ESTOP)
        if cancel is not None:
            self._out.append(cancel)
        retry = self._stand.take_retry()
        if retry:
            self._stand_outcome(StandOutcome(retry, stand.HOLD, HOLD_ESTOP,
                                             "estop while waiting to resend"))
        caught = []
        for robot, rec in self._robots.items():
            if rec.isolated or robot in self._manual:
                continue
            if (rec.order is None and not rec.stage and rec.outbound_goal is None
                    and not rec.asked):
                continue
            rec.estop_caught = True
            caught.append(robot)
            if rec.asked in (ASK_PAUSED, ASK_RESUME) and rec.order is not None:
                self._out.append(ArmDropCmd(robot, True, rec.order.order_id, rec.bound))
                rec.asked = ""
        for robot in caught:
            self._judge_estop(robot)

    @staticmethod
    def _estop_result(report) -> bool:
        """비상정지로 멈춘 담기 · 교환 결과(사유 ESTOP)인지."""
        return (isinstance(report, (ArmFillResult, ArmSwapResult))
                and report.reason == RESULT_ESTOP)

    def _judge_estop(self, robot) -> None:
        """정지 판단(설계 5-1). 정지에 걸렸고 담기 · 교환 답을 기다리지 않을 때만 한다.

        잃은 결과(`_lost`)는 기다리지 않는다(결정 2, P2). 주문이 있으면 진행 수를 담은 수로 옮긴 뒤
        담은 수와 상관없이 로봇에서 떨어진 ESTOP 보류로 한 번 보고한다(대기 주문으로 되돌리지 않음).
        로봇에 묶인 보류(ARM_FAULT)였으면 사유만 바뀐다. 이미 떨어진 보류에 있는 id면 다시 보고하지
        않는다. 주문 유무와 상관없이 held · stage를 지우고 basket을 NONE으로 둔다. 출고 호출 기록은 주문이
        묶여 있었을 때만 지운다: 주문 없는 출고 호출(빈 바구니 받기)은 확인 대기가 아니면 교통 층이 풂 뒤
        이어 가므로(v0.5 "이어 가기"), 그 도착 답을 받으려고 남긴다(TT-120 검토 3-1). 지우면 풂 뒤 새
        호출이 겹쳐 BUSY로 거절되고 끝내 격리된다.
        """
        rec = self._robots[robot]
        if not rec.estop_caught or rec.asked in (ASK_FILL, ASK_SWAP):
            return
        b = rec.order
        if b is not None:
            for item, n in b.progress.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            oid = b.order_id
            self._holds.pop(oid, None)
            if oid not in self._detached:
                self._detached[oid] = _DetachedHold(
                    robot, HOLD_ESTOP, dict(b.items), dict(b.placed), dict(b.missing),
                    dict(b.uncertain))
                self._out.append(ReportOrderCmd(
                    oid, robot, HELD, dict(b.placed), self._remaining_of(b.items, b.placed),
                    "estop", HOLD_ESTOP))
            rec.order = None
        rec.held = ""
        rec.basket = NONE
        rec.stage = ""
        if b is not None:
            rec.outbound_goal = None
        rec.dispatch_failures = 0
        rec.dispatch_retry_at = None
        rec.dispatch_reason = ""
        self._match_calls()

    def _estop_report(self, rec, report) -> None:
        """정지에 걸린 로봇의 팔 답. 성공 · 실패 · ArmFailedCmd · 보류 · 출고 갈래로 가지 않고 정지
        판단으로 간다(`_isolated_report`와 같은 꼴).

        교환 결과는 사유 · took_full과 상관없이 출고하지 않는다(P6): 바구니는 NONE으로 두고
        ArmResetCmd · ReleaseCmd · ArmFailedCmd를 내지 않는다(팔 작업 층은 교환 ESTOP 뒤에도 마지막
        작업을 남겨 두므로 ArmFailedCmd는 재시도가 된다). ArmFault · ArmDeclined는 held를 두지 않는다.
        ArmFillPaused · ArmFillResumed는 무시한다.
        """
        robot = report.robot
        b = rec.order
        if isinstance(report, ArmFillResult):
            # 묻지 않았던 결과는 버린 목표의 것이라 세지 않는다(보통 길과 같음)
            if rec.asked != ASK_FILL:
                return
            rec.asked = ""
            if b is not None:
                for item, n in report.placed.items():
                    b.placed[item] = b.placed.get(item, 0) + n
                b.progress = {}
                for item, n in report.uncertain.items():
                    b.uncertain[item] = b.uncertain.get(item, 0) + n
        elif isinstance(report, ArmFillPlaced):
            # 정지 중 팔 재시작: 담은 수를 더하고 [복구] 대기를 버린다. 판단이 담은 수와 상관없이 보류한다
            if b is None or rec.asked != ASK_FILL:
                return
            for item, n in report.placed.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            self._out.append(ArmDropCmd(robot, True, b.order_id, rec.bound))
            rec.asked = ""
        elif isinstance(report, ArmSwapResult):
            rec.asked = ""
        elif isinstance(report, (ArmFault, ArmDeclined)):
            rec.asked = ""
        elif isinstance(report, ArmLost):
            if rec.asked in (ASK_FILL, ASK_SWAP):
                rec.asked = ""
            # 늦은 결과의 수량을 정지 보류에 넣으려고 적는다(기다리지는 않음, P11)
            self._remember_lost(rec, report)
        else:
            return
        self._judge_estop(robot)

    def _late_on_estop_hold(self, report, robot, order_id, h, moved) -> None:
        """정지 보류(떨어진 ESTOP 보류)가 된 주문의 늦은 팔 결과(결정 2, P11).

        담기 결과는 수량만 넣는다(진행 수는 대체, P13). 버튼 보고의 답을 기다리는 중이 아니면 같은
        상태 HELD를 다시 보고해 DB 수량을 고친다(브리지는 수량만 고치고 이력 줄을 쓰지 않음). 교환
        결과는 took_full이어도 출고하지 않는다. 둘 다 ARM_LATE_RESULT(WARN)를 낸다.
        낼 수 있는 출력: ReportOrderCmd(HELD), EventOut(WARN, ARM_LATE_RESULT).
        """
        self._out.append(EventOut(
            "WARN", "ARM_LATE_RESULT",
            f"{robot}: late {report.kind} result of goal {report.goal_id} recorded for {order_id}, "
            "not shipped: emergency stop hold",
            robot, order_id))
        if report.kind != FILL:
            return
        self._add_late_fill(h.placed, report.placed or {}, moved)
        for item, n in (report.uncertain or {}).items():
            h.uncertain[item] = h.uncertain.get(item, 0) + n
        if not h.pending:
            self._out.append(ReportOrderCmd(
                order_id, robot, HELD, dict(h.placed), self._remaining_of(h.items, h.placed),
                "estop late arm result", HOLD_ESTOP))

    # ---- 운영자 조작 ----
    def on_force_ship(self, order_id) -> tuple[bool, str]:
        """운영자가 /fleet/force_ship으로 보류된 주문의 강제 출고를 부를 때 불린다.

        order_id: 주문 id(문자열).
        돌려주는 값: (받아들였는지, 거절 사유). 거절 사유는 commands의 FORCE_* 가운데 하나.
        담는 중 보류에 담은 것(담은 수 + uncertain)이 없으면 거절한다(FORCE_NOT_HELD, C-04 P1-3).
        로봇에서 떨어진 보류(`_detached`, 치움 · 격리 · 되살림)는 끝 보고만 낸다(설계 5-1 · 5-2 9번).
        낼 수 있는 출력: ArmResetCmd, DispatchCmd, ReportTripCmd, ReportOrderCmd.
        """
        if self._recovering():
            return False, REJECT_NOT_READY
        if order_id in self._detached:
            return self._detached_command("force_ship", order_id)[:2]
        # pseudocode 5장: 보류 목록에 없으면 거절. 주문판이나 로봇에 있으면 NOT_HELD, 없으면 UNKNOWN.
        hold = self._holds.get(order_id)
        if hold is None:
            known = (any(o.order_id == order_id for o in self._board)
                     or any(r.order is not None and r.order.order_id == order_id
                            for r in self._robots.values()))
            return False, FORCE_NOT_HELD if known else FORCE_UNKNOWN_ORDER
        robot, _reason = hold
        rec = self._robots.get(robot)
        # 격리된 로봇의 묶인 보류는 격리 뒤 판단(늦은 결과 대기)이 떨어진 보류로 옮긴다(pseudocode 5장).
        if (rec is None or rec.isolated or not rec.held or rec.order is None
                or rec.order.order_id != order_id or rec.stage not in (FILLING, SWAPPING)):
            return False, FORCE_NOT_HELD
        if rec.stage == FILLING and _count(rec.order.placed, rec.order.uncertain) == 0:
            # 담은 것이 없으면 거절하고 보류를 그대로 둔다. 관리자 0개는 바구니 · 쥔 상품 확인
            # 창이 있는 force_partial(재배정 대기)로 모은다(C-04 P1-3, H-6). 그 전에는 취소였다.
            return False, FORCE_NOT_HELD
        del self._holds[order_id]
        rec.held = ""
        if rec.stage == FILLING:
            self._finish_fill(robot)
        else:
            self._out.append(ArmResetCmd(robot))
        return True, ""

    def on_trip_command(self, command, trip_id, mark_missing) -> tuple[bool, str, str]:
        """관리자 운반 건 명령(설계 4.7). force_partial · abort_trip · resume_fill · requeue_trip만 받는다.

        force_partial(관리자): 담은 것이 있으면 FORCED_PARTIAL 일부 출고, 0개면 재배정 대기(H-6).
        abort_trip(개발자 강제 종료, U-02): 담은 것이 있으면 OPERATOR_ABORT 일부 출고, 0개면
        OPERATOR_ABORT 취소. 재배정 대기 건도 받아 로봇 명령 없이 취소한다.
        resume_fill(C-03 설계 4-1): 재배정 대기와 Pode 작업대 대기만 받는다. mark_missing이 빈 값이면
        [담기 재개], 있으면 [보충 불가](_resume_fill).
        로봇에서 떨어진 보류(`_detached`)의 force_partial · requeue_trip은 보고만 낸다(설계 5-1,
        `_detached_command`). requeue_trip은 이 보류만 받는다.
        돌려주는 값: (받아들였는지, 거절 코드, 까닭). 응답은 곧바로 하고 팔 · Pode 동작을 기다리지
        않는다(IR-60). 재시작 뒤 되살린 HELD(FLEET_RESTART 포함)는 `_detached`라 위 떨어진 보류 길로 간다.
        비상정지에 걸려 팔 답을 기다리는 로봇에 묶인 건은 ORDER_STATE로 거절한다(ES-04).
        낼 수 있는 출력: ArmDropCmd, ArmResetCmd, ReportTripCmd, ReportOrderCmd, ReleaseCmd,
        DispatchCmd.
        """
        if command not in ("force_partial", "abort_trip", "resume_fill", "requeue_trip"):
            return False, FORCE_NOT_IMPLEMENTED, "주문 쪽 미구현"
        if self._recovering():
            return False, REJECT_NOT_READY, "recovering after a fleet restart"
        hold = self._detached.get(trip_id)
        if command == "requeue_trip" and hold is not None and hold.robot == RL_ARM:
            # RL 보류의 [접수됨으로 되돌림]: 보고는 기존 그대로, 받았으면 S-6 막힘을 푼다
            answer = self._detached_command(command, trip_id)
            if answer[0]:
                self._stand.clear_block()
            return answer
        if command in ("force_partial", "requeue_trip") and trip_id in self._detached:
            return self._detached_command(command, trip_id)
        if command == "requeue_trip":
            return self._requeue_unknown(trip_id)
        if command == "resume_fill":
            return self._resume_fill(trip_id, mark_missing)
        abort = command == "abort_trip"
        if abort:
            answer = self._stand_abort(trip_id)
            if answer is not None:
                return answer
        if abort and trip_id in self._parked:
            self._cancel_parked(trip_id)
            return True, "", ""
        robot = next((n for n, r in self._robots.items()
                      if r.order is not None and r.order.order_id == trip_id), None)
        if robot is None:
            if any(o.order_id == trip_id for o in self._board):
                return False, FORCE_NOT_HELD, f"{trip_id}: 보류 · 끝난 주문이거나 로봇에 묶이지 않음"
            return False, FORCE_UNKNOWN_ORDER, f"{trip_id}: 모르는 주문"
        rec = self._robots[robot]
        if rec.isolated:
            # 격리 뒤 판단이 팔 답 · 늦은 결과를 기다리는 동안: Pode · 팔 명령을 내지 않는다(C-02)
            return (False, REJECT_ORDER_STATE,
                    f"{trip_id}: {robot} isolated, waiting for the arm result")
        if rec.estop_caught:
            # 정지 판단이 팔 답을 기다리는 동안: Pode · 팔 명령을 내지 않는다(ES-04). 판단 뒤에는 주문이
            # 떨어진 보류(_detached)라 위 길로 간다.
            return (False, REJECT_ORDER_STATE,
                    f"{trip_id}: {robot} emergency stop, waiting for the arm answer")
        b = rec.order
        if rec.held == HOLD_ARM_FAULT and rec.stage == SWAPPING:
            # 교환 중 팔 고장: 이미 찬 바구니가 출고대에 있다. 팔만 초기화하고 다음 step이 교환을
            # 다시 묻는다(on_force_ship과 같다). 끝은 담은 수와 상관없이 일부 출고다.
            rec.held = ""
            self._holds.pop(trip_id, None)
            if abort:
                b.aborted = True
            else:
                b.forced = True
            self._out.append(ArmResetCmd(robot))
            return True, "", ""
        if rec.held == HOLD_ARM_FAULT and rec.stage == FILLING:
            rec.held = ""
            self._holds.pop(trip_id, None)
            self._end_fill_by_command(robot, abort)
            return True, "", ""
        if (rec.held == "" and rec.stage == FILLING and rec.asked == ASK_FILL
                and ARM_STATE_UNKNOWN in self._blocked.get(self._work, "")):
            # 팔 상태를 몰라 결과가 오지 않을 담기: 버리고 진행 보고가 말한 만큼으로 끝낸다.
            self._out.append(ArmDropCmd(robot, order_id=trip_id, bound=rec.bound))
            rec.asked = ""
            for item, n in b.progress.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            self._end_fill_by_command(robot, abort)
            return True, "", ""
        return False, FORCE_NOT_HELD, f"{trip_id}: 지금 일부 출고를 받을 상태가 아님"

    def _resume_fill(self, trip_id, mark) -> tuple[bool, str, str]:
        """[담기 재개](mark가 빈 값) · [보충 불가](mark 있음)를 받는다(C-03 설계 4-1).

        갈래: 재배정 대기 -> 로봇에 묶인 건(asked paused만 받음) -> 주문판에만 있음 -> 모름.
        뺀 수 검사는 갈래를 고른 뒤, 상태를 바꾸기 전에 한다."""
        mark = dict(mark or {})
        if trip_id in self._stand_paused:
            return self._stand_resume(trip_id, mark)
        if trip_id in self._parked:
            b = self._parked[trip_id]
            bad = self._check_mark(b, mark)
            if bad:
                return False, REJECT_INVALID_REQUEST, bad
            self._parked.pop(trip_id)
            self._revived.discard(trip_id)
            missing = dict(b.missing)
            for item, n in mark.items():
                missing[item] = missing.get(item, 0) + n
            # 앞 _Bound는 버린다(reported_filling · progress가 남아 FILLING 보고가 빠지지 않게).
            # 뺀 수만 _carry_missing로 넘기고 _bind가 새 _Bound에 채운다.
            if not self._remaining_of(b.items, {k: b.placed.get(k, 0) + missing.get(k, 0)
                                                for k in b.items}):
                # 남은 것이 없다: 팔 · Pode 명령 없이 끝 보고만(_cancel_parked와 같은 꼴, end_reason 없음)
                missing = self._remaining_of(b.items, b.placed)
                self._out.append(ReportOrderCmd(
                    b.order_id, "", CANCELED, dict(b.placed), dict(missing),
                    f"nothing could be placed, missing {missing}"))
                self._final.add(b.order_id)
                return True, "", ""
            self._carry_missing[trip_id] = missing
            self._report_received(trip_id, missing)
            return True, "", ""
        robot = next((n for n, r in self._robots.items()
                      if r.order is not None and r.order.order_id == trip_id), None)
        if robot is None:
            if any(o.order_id == trip_id for o in self._board):
                return False, FORCE_NOT_HELD, f"{trip_id}: 지금 [담기 재개]를 받을 상태가 아님"
            return False, FORCE_UNKNOWN_ORDER, f"{trip_id}: 모르는 주문"
        rec = self._robots[robot]
        b = rec.order
        if rec.asked == ASK_RESUME:
            return False, FORCE_NOT_HELD, "팔 재시작 뒤 [복구]를 먼저 누르세요"
        if rec.asked != ASK_PAUSED or rec.held:
            return False, FORCE_NOT_HELD, f"{trip_id}: 지금 [담기 재개]를 받을 상태가 아님"
        bad = self._check_mark(b, mark)
        if bad:
            return False, REJECT_INVALID_REQUEST, bad
        for item, n in mark.items():
            b.missing[item] = b.missing.get(item, 0) + n
        # 두 길 모두 일시 중지 대기를 푼다. 안 풀면 step이 늘 일찍 돌아가 교환 · 다음 주문 담기가 멈춘다.
        rec.asked = ""
        if self._remaining(b):
            # 막힘 표시(r.blocked)는 ArmResetCmd로만 지워진다. asked만 비우면 ArmDeclined가
            # 되풀이된다(설계 4-1).
            self._out.append(ArmResetCmd(robot))
            self._report_trip(robot, TRIP_FILLING)
        else:
            self._finish_fill(robot)
        return True, "", ""

    def _check_mark(self, b, mark) -> str:
        """뺀 수가 남은 수(items - placed - missing) 안인지 본다. 어긋나면 까닭 글, 맞으면 빈 글."""
        remaining = self._remaining(b)
        for item, n in mark.items():
            if item not in b.items or not isinstance(n, int) or n <= 0:
                return f"{b.order_id}: 뺄 수 없는 상품 · 수 {item}={n}"
            if n > remaining.get(item, 0):
                return f"{b.order_id}: {item} 뺀 수 {n}가 남은 수 {remaining.get(item, 0)}보다 큼"
        return ""

    def _end_fill_by_command(self, robot, abort) -> None:
        """담는 중인 주문을 관리자 · 개발자 명령으로 끝낸다(C-04 설계 4-1).

        담은 것이 있으면 일부 출고(force_partial은 FORCED_PARTIAL, abort_trip은 OPERATOR_ABORT).
        없으면 abort_trip은 취소(OPERATOR_ABORT), force_partial은 재배정 대기(H-6). 재배정 대기는
        접수됨으로 되돌리지 않아 같은 Pode에 바로 다시 묶이지 않는다(12-04 R-2)."""
        b = self._robots[robot].order
        if abort:
            b.aborted = True
        elif _count(b.placed, b.progress, b.uncertain) >= 1:
            b.forced = True
        else:
            self._park(robot)
            return
        self._finish_fill(robot)

    def _park(self, robot, reason=HOLD_ARM_FAULT) -> None:
        """담은 것이 없는 주문을 로봇에서 떼어 재배정 대기로 보낸다(C-04 설계 4-1, H-6).

        순서는 _finish_fill의 0개 취소 길과 같고, 끝 보고 대신 로봇 없는 FILLING_PAUSE 진행 보고를
        낸다. 사유는 reason(기본은 원래 보류 사유 ARM_FAULT, 팔 상태 모름 길도 같음). 확정된 뺀 수
        b.missing은 보고에 싣고 기록에도 남겨, 꺼낼 때 이어 받는다. 주문은 끝나지 않았으므로
        최종 집합에 넣지 않는다. Pode는 빈 바구니를 실은 채 보통 흐름으로 돌아간다."""
        rec = self._robots[robot]
        b = rec.order
        self._out.append(ArmResetCmd(robot))
        self._out.append(ReportTripCmd(b.order_id, "", TRIP_FILLING_PAUSE, dict(b.placed), dict(b.missing),
                                       reason))
        self._parked[b.order_id] = b
        self._holds.pop(b.order_id, None)
        rec.order = None
        rec.held = ""
        rec.asked = ""  # 작업대 대기(paused)에서 온 길도 비운다
        rec.stage = ""
        self._out.append(ReleaseCmd(robot))

    def _cancel_parked(self, order_id) -> None:
        """재배정 대기 주문을 개발자 강제 종료로 취소한다(C-04 설계 4-1). 로봇이 없으므로 끝 보고만
        내고 ArmResetCmd · ReleaseCmd는 내지 않는다. 글은 _finish_fill의 0개 취소와 같은 꼴."""
        b = self._parked.pop(order_id)
        self._revived.discard(order_id)
        b.missing = self._remaining_of(b.items, b.placed)
        self._out.append(ReportOrderCmd(b.order_id, "", CANCELED, dict(b.placed), dict(b.missing),
                                        f"nothing could be placed, missing {b.missing}",
                                        end_reason=OPERATOR_ABORT))
        self._final.add(b.order_id)

    def parked_orders(self) -> list[str]:
        """재배정 대기 주문 id(넣은 순서). C-03의 [담기 재개] · [보충 불가]가 찾을 때 쓴다."""
        return list(self._parked)

    def _report_received(self, order_id, missing=None) -> None:
        """묶었던 주문을 대기로 되돌릴 때 central에 RECEIVED를 알린다(Q-03). 브리지 DB가 담는 중 ·
        보류에 머물지 않게 한다. 브리지는 보고마다 qty_missing을 덮어쓰므로(IR-23) 확정된 뺀 수
        missing을 싣는다."""
        self._out.append(ReportTripCmd(order_id, "", TRIP_RECEIVED, {}, dict(missing or {})))

    # ---- 고장 입력 ----
    def on_robot_removed(self, robot) -> None:
        """운영자가 로봇을 치웠다고 확인했을 때 불린다. 묶인 주문을 대기로 돌려야 한다.

        낼 수 있는 출력: ArmDropCmd, ReportOrderCmd(HELD), EventOut(ORDER_REQUEUED),
        DispatchCmd, CancelDispatchCmd.
        """
        rec = self._robots.get(robot)
        if rec is None:
            return
        self._manual.pop(robot, None)
        # 격리 표시와 결과를 잃은 작업 기록을 지운다. 그 늦은 결과는 _lost에 없어 무시된다(C-02).
        rec.isolated = ""
        self._forget_lost(robot)
        b = rec.order
        # 1. 기다리던 팔 작업은 버린다. 버린 작업의 늦은 결과는 asked가 비어 무시된다.
        if rec.asked:
            self._out.append(ArmDropCmd(robot, False, b.order_id if b else "", rec.bound))
            rec.asked = ""
        if b is not None:
            # 진행 중이던 것은 결과가 오지 않을 것이라 담은 것으로 센다(ArmFault와 같은 길).
            for item, n in b.progress.items():
                b.placed[item] = b.placed.get(item, 0) + n
            b.progress = {}
            if rec.estop_caught:
                # 정지에 걸린 건은 담은 수와 상관없이 ESTOP 보류로 판단한다(ES-04). _judge_estop이 주문을
                # 비우고 held · stage · OUTBOUND 기록을 지우며 basket을 NONE으로 둔 뒤 호출을 다시 맞추므로
                # 아래 4단계 꼬리는 건너뛴다.
                self._judge_estop(robot)
                rec.estop_caught = False
                return
            elif _count(b.placed, b.uncertain) > 0:
                # 2. 담은 것(쥐고 있던 상품 포함)이 있으면 보류(ROBOT_FAULT)로 보고하고 주문을 비운다.
                # 다시 배정하지 않는다. 로봇에서 떨어진 보류라 수량과 함께 _detached에 둔다(설계 5-1).
                self._holds.pop(b.order_id, None)
                self._detached[b.order_id] = _DetachedHold(
                    robot, HOLD_ROBOT_FAULT, dict(b.items), dict(b.placed), dict(b.missing),
                    dict(b.uncertain))
                self._out.append(ReportOrderCmd(
                    b.order_id, robot, HELD, dict(b.placed),
                    self._remaining_of(b.items, b.placed), "robot cleared", HOLD_ROBOT_FAULT))
            else:
                # 3. 담은 것이 없으면 놓아 대기 주문으로 돌린다.
                self._holds.pop(b.order_id, None)
                # R3: 확정된 뺀 수는 다음 배정까지 이어 간다(C-03 설계 4-1)
                if b.missing:
                    self._carry_missing[b.order_id] = dict(b.missing)
                self._report_received(b.order_id, b.missing)
                self._out.append(EventOut("INFO", "ORDER_REQUEUED",
                                          f"{b.order_id}: {robot} was cleared", robot))
            rec.order = None
        # 4. held · stage · OUTBOUND 기록을 지우고 호출을 다시 맞춘다. basket은 그대로(주문이 있던 정지
        # 갈래는 위에서 _judge_estop이 NONE으로 두고 끝남).
        rec.held = ""
        rec.stage = ""
        rec.outbound_goal = None
        rec.dispatch_failures = 0
        rec.dispatch_retry_at = None
        rec.dispatch_reason = ""
        rec.estop_caught = False
        self._match_calls()

    def on_robot_reinstated(self, robot, basket) -> None:
        """치웠던 로봇을 다시 넣을 때 불린다. basket은 "EMPTY" 또는 "NONE"이다.

        낼 수 있는 출력: ArmResetCmd(forget=True).
        """
        if robot not in self._robots:
            return
        self._manual.pop(robot, None)
        # _last_final은 일부러 지우지 않는다: 승인 전 끝 보고는 승인될 때까지 report_queue가 다시 보낸다.
        # pseudocode 5장: 기록을 새로 만든다. bound는 이어 가야 치우기 전 묶음의 늦은 결과가
        # 새 묶음과 헷갈리지 않는다.
        old = self._robots[robot]
        self._forget_lost(robot)
        self._checking.discard(robot)
        rec = _RobotRecord(basket=basket)
        rec.bound = old.bound
        self._robots[robot] = rec
        self._out.append(ArmResetCmd(robot, forget=True))

    def on_robot_isolated(self, robot, reason) -> None:
        """교통 층이 로봇을 격리했을 때 불린다. reason은 격리 이유다.

        묶인 주문이 없으면(치움 · 앞선 격리 판단이 이미 처리함) 주문을 다시 처리하지 않는다(설계 5-2
        8번): 기다리던 팔 작업만 버린다. 주문이 있으면 교환은 멈추고(ArmStopCmd) 답을 기다리고, 담기는
        결과를 기다리고, 그 밖의 팔 대기(paused · resume_wait)는 버린 뒤 격리 뒤 판단(`_judge_isolated`)을
        한다. 결과를 잃은 작업(`_lost`)이 남았으면 판단은 그 늦은 결과나 치움을 기다린다.
        낼 수 있는 출력: ArmStopCmd, ArmDropCmd, ReportOrderCmd(HELD), ReportTripCmd(RECEIVED),
        EventOut(ORDER_REQUEUED), DispatchCmd, CancelDispatchCmd.
        """
        rec = self._robots.get(robot)
        if rec is None:
            return
        self._manual.pop(robot, None)
        rec.isolated = reason or "isolated"
        b = rec.order
        if b is None:
            if rec.asked:
                self._out.append(ArmDropCmd(robot, True, "", rec.bound))
                rec.asked = ""
            return
        if rec.asked == ASK_SWAP:
            self._out.append(ArmStopCmd(robot))
        elif rec.asked and rec.asked != ASK_FILL:
            self._out.append(ArmDropCmd(robot, True, b.order_id, rec.bound))
            rec.asked = ""
        self._judge_isolated(robot)

    # ---- 수동 출고 완료(C-05) ----
    def on_manual_ship(self, robot) -> tuple[bool, str, str]:
        """관리자가 [수동 출고 완료]를 눌렀을 때 FleetManager가 부른다. (받음, 거절 코드, 글)을 돌려준다.

        건이 출고 쪽에 있으면 끝 보고를 내고 그 보고의 승인(on_report_applied)을 기다린다. 승인이
        오면 Pode를 비우고 ManualShipReleaseCmd를 낸다. 건이 이미 없으면 마지막 끝 보고의 승인
        여부에 따라 기다리거나 바로 비운다.
        낼 수 있는 출력: ReportOrderCmd, ManualShipReleaseCmd.
        """
        rec = self._robots.get(robot)
        if rec is None:
            return False, REJECT_ORDER_STATE, f"{robot} is not a transport robot"
        if self._recovering():
            return False, REJECT_NOT_READY, "recovering after a fleet restart"
        if rec.isolated:
            # 격리 Pode에 ManualShipReleaseCmd를 내지 않는다. [다시 투입]으로 푼다(C-02)
            return False, REJECT_ORDER_STATE, f"{robot} is isolated"
        if rec.estop_caught:
            # 정지에 걸린 Pode는 판단 앞뒤 모두 거절한다. 보류는 보류 버튼으로, Pode는 [다시 투입]으로 푼다
            return (False, REJECT_ORDER_STATE,
                    f"{robot}: emergency stop hold, clear it with the hold buttons and reinstate")
        if robot in self._manual:
            return False, REJECT_NOT_READY, "manual ship pending"
        b = rec.order
        if b is not None:
            if rec.basket == FULL and rec.stage in ("", SWAPPING):
                status = PARTIAL if b.missing or b.aborted or b.forced else SHIPPED
                rec.asked = ""
                order_id = b.order_id
                self._report_final(robot, status, "manual_ship")
                self._manual[robot] = (order_id, status)
                return True, "", f"{order_id} {status}"
            return (False, REJECT_ORDER_STATE,
                    f"{b.order_id} is not on the outbound side "
                    f"(stage {rec.stage or 'idle'}, basket {rec.basket})")
        last = self._last_final.get(robot)
        rec.basket = EMPTY
        rec.stage = rec.asked = rec.held = ""
        if last is not None and not last.acked and last.status in (SHIPPED, PARTIAL):
            self._manual[robot] = (last.order_id, last.status)
            return True, "", f"{last.order_id} {last.status} pending"
        self._free_after_manual(rec)
        self._out.append(ManualShipReleaseCmd(robot, "", ""))
        return True, "", "no order"

    def on_report_applied(self, order_id, result) -> None:
        """브리지가 끝 보고 · RECEIVED 보고를 받았을 때 부른다(report_queue.take_applied).

        먼저 떨어진 보류의 버튼 보고인지 본다(`_detached_applied`: 되살린 보류만 result를 가림).
        그 밖은 result를 판단에 쓰지 않고 어느 값이든 승인이다(APPLIED · DUPLICATE · LATE_REPORT).
        수동 출고를 기다리던 Pode면 비우고 ManualShipReleaseCmd를 한 번 낸다.
        낼 수 있는 출력: ManualShipReleaseCmd, DispatchCmd, CancelDispatchCmd(_match_calls가 열린 호출을 맞출 때).
        """
        self._detached_applied(order_id, result)
        for last in self._last_final.values():
            if last.order_id == order_id:
                last.acked = True
        for robot, (pending, status) in list(self._manual.items()):
            if pending != order_id:
                continue
            self._free_after_manual(self._robots[robot])
            del self._manual[robot]
            self._out.append(ManualShipReleaseCmd(robot, order_id, status))
            self._match_calls()

    @staticmethod
    def _free_after_manual(rec) -> None:
        """수동 출고로 풀 Pode를 빈 바구니의 쉬는 로봇으로 되돌리고 출고 호출 기록도 비운다.

        풀기(end_manual_hold)가 거둔 출고 호출의 DispatchResult(CANCELED)는 outbound_goal이 비어
        있어야 실패로 세지 않는다(설계 3-1 · 4-3). 승인 뒤 풀기와 건 없는 즉시 풀기가 함께 쓴다.
        """
        rec.basket = EMPTY
        rec.stage = rec.asked = rec.held = ""
        rec.outbound_goal = None
        rec.dispatch_failures = 0
        rec.dispatch_retry_at = None
        rec.dispatch_reason = ""

    # ---- tick마다 로봇별 진행 ----
    def step(self, robot) -> None:
        """운행 중(RUN)이고 모든 로봇이 위치를 보고했을 때 tick마다 로봇별로 두 번 불린다.

        채우기, 출고 이동, 교환을 한 걸음씩 진행한다.
        낼 수 있는 출력: ArmFillCmd, ArmSwapCmd, ArmResetCmd, DispatchCmd, ReleaseCmd,
        ReportOrderCmd, RobotFaultCmd, EventOut.
        """
        if self._estop_block:
            return  # ES-04: 비상정지 · 값 모름 · 해제 뒤 PAUSE 동안 아무것도 묻지 않는다
        if robot in self._manual:
            return
        rec = self._robots.get(robot)
        # 설계 4.2: held면 멈춤, asked가 있으면 팔 답을 기다림. 모르는 로봇은 무시.
        if rec is None or rec.held or rec.asked:
            return
        b = rec.order
        if rec.stage == "":
            self._step_idle(robot, rec)
            return
        if rec.stage == SWAPPING:
            # pseudocode 6단계: 바구니가 이미 비었으면 교환할 것이 없다. 놓아 주고 쉼으로.
            if rec.basket == EMPTY:
                rec.stage = ""
                self._out.append(ReleaseCmd(robot))
                return
            # 찬 바구니를 아직 못 뺐으면 take_full=True, 이미 뺐고 빈 바구니만 남았으면 False.
            rec.asked = ASK_SWAP
            self._out.append(ArmSwapCmd(robot, self._outbound, rec.last_order_id,
                                        rec.basket == FULL, True))
            return
        if rec.stage != FILLING or b is None:
            return
        remaining = self._remaining(b)
        if remaining:
            # 설계 4.5: 작업대가 막혀 있으면 묻지 않는다. 물으면 ArmJobs가 ArmDeclined로 돌려주고
            # 다음 틱에 같은 요청 · 거절이 되풀이된다. 풀림(ArmStationBlocked reason "")이 오면 다음
            # step이 다시 묻는다.
            if self._work in self._blocked:
                return
            # pseudocode 4단계: 남은 것을 팔에 요청. FILLING 보고는 주문마다 첫 요청에서 한 번만
            # (재요청은 ArmDeclined · 실패 재시도 뒤에도 같은 값이라 다시 내지 않음. 설계 4.4).
            rec.asked = ASK_FILL
            if not b.reported_filling:
                b.reported_filling = True
                self._report_trip(robot, TRIP_FILLING)
            b.asked_items = dict(remaining)
            self._out.append(ArmFillCmd(robot, self._work, b.order_id, remaining))
            return
        self._finish_fill(robot)

    def _step_idle(self, robot, rec) -> None:
        """stage ""일 때의 step(설계 4.2 stage "" · OUTBOUND 재시도, pseudocode 1 · 5단계)."""
        if rec.outbound_goal is not None:
            return  # OUTBOUND 호출의 답을 기다리는 중
        if rec.dispatch_retry_at is not None:
            if self._clock() < rec.dispatch_retry_at:
                return
            rec.dispatch_retry_at = None
            if rec.dispatch_failures > self.params.dispatch_retry_limit:
                # 실패가 한도(3)를 넘는 4번째: 이 로봇은 코어가 더 못 한다. 고장으로 넘기고 재시도
                # 기록만 지운다. dispatch_failures는 일부러 남겨 둔다. 지우면 아래 빈 바구니 받기가
                # 바로 다시 호출을 낸다.
                self._out.append(RobotFaultCmd(robot, rec.dispatch_reason))
                self._out.append(EventOut(
                    "ERROR", "DISPATCH_FAILED",
                    f"{robot}: outbound call failed {rec.dispatch_failures} times "
                    f"({rec.dispatch_reason})",
                    robot))
                return
            self._out.append(EventOut(
                "WARN", "DISPATCH_RETRY",
                f"{robot}: outbound call failed ({rec.dispatch_reason}), "
                f"retry {rec.dispatch_failures}",
                robot))
            self._start_outbound(robot)
            return
        # pseudocode 1단계: 주문도 호출도 없이 바구니만 없으면 빈 바구니를 받으러 간다(5단계와 같은
        # 길). 다른 쉬는 로봇은 아무것도 하지 않는다(다음 일은 열린 호출에 교통 층이 고를 때 온다).
        # 격리 로봇은 하지 않는다(pseudocode 1단계, [다시 투입]이 바구니를 정함). 설계 4.8: 정지
        # 중에는 이것도 새 일이라 하지 않는다(RUN으로 돌아오면 다음 step이 부른다). 위 OUTBOUND 재시도는 이미 시작한 일이라 정지 중에도 한다.
        # 비상정지에 걸린 로봇도 하지 않는다(ES-04): 바구니를 모르므로 바구니 확인 · [다시 투입]이 정한다.
        # 바구니 확인 대기 Pode(_checking)도 하지 않는다(ES-09): [다시 투입]이 바구니를 정할 때까지 선다.
        if (rec.order is None and rec.basket == NONE and rec.dispatch_failures == 0
                and not rec.isolated and not rec.estop_caught and robot not in self._checking
                and not self.service_paused):
            self._start_outbound(robot)

    # ---- RL 세우기 (RL 계획 2) ----
    def on_stand_ready(self, ready: bool) -> None:
        """세우기 노드가 준비됐는지(S-3). 출력 없음."""
        self._stand.set_ready(bool(ready))

    def on_stand_feedback(self, trip_id, attempt, phase) -> None:
        """세우기 진행 단계. 보고하지 않고 결과의 detail에만 남긴다. 출력 없음."""
        self._stand.on_feedback(trip_id, attempt, phase)

    def on_stand_result(self, trip_id, attempt, success, reason, box_at, home_pending) -> None:
        """세우기 결과. 지금 작업(trip_id, attempt)의 것만 받는다(리셋 전 늦은 결과는 무시).
        낼 수 있는 출력: ReportOrderCmd, ReportTripCmd, EventOut."""
        outcome = self._stand.on_result(trip_id, attempt, success, reason, box_at, home_pending)
        if outcome is not None:
            self._stand_outcome(outcome)

    def on_rl_basket_ready(self) -> tuple[bool, str, str]:
        """관리자 [RL 바구니 준비](S-5). 늘 받는다. S-6 막힘도 푼다. 출력 없음."""
        self._stand.basket_ready()
        return True, "", ""

    def stand_busy(self) -> bool:
        """세우기 작업이 있는지(조회). 모드 전환 리셋을 미루는 데 쓴다."""
        return self._stand.job is not None

    def step_stand(self, now: float) -> None:
        """tick마다 한 번. 시간 한도 · 취소 뒤 기다림을 먼저 처리하고, 보낼 수 있으면 RL 건 하나를 보낸다.

        보낼 때는 같은 묶음에서 FILLING 보고를 StandCmd보다 먼저 낸다(판단 4).
        낼 수 있는 출력: StandCmd, StandCancelCmd, ReportOrderCmd, ReportTripCmd, EventOut.
        """
        for item in self._stand.check(now):
            if isinstance(item, StandOutcome):
                self._stand_outcome(item)
            else:
                self._out.append(item)
        run_ok = self._run_mode == "RUN" and not self._estop_block and not self._gate
        if not self._stand.can_start(run_ok, now):
            return
        order = self._stand_candidate()
        if order is None:
            return
        self._stand_items[order.order_id] = dict(order.items)
        self._out.append(ReportTripCmd(order.order_id, RL_ARM, TRIP_FILLING, {}, {}))
        self._out.append(self._stand.start(order.order_id, next(iter(order.items)), now))

    def _stand_candidate(self):
        """보낼 RL 건. 다시 보내기를 기다리는 건이 먼저다. 그다음 주문판 차례대로 품목이 모두 RL 상품이고
        끝 · 보류 · 재배정 대기 · 멈춤이 아니며 Pode에 묶이지 않은 건. 복구 목록에서는 고르지 않는다.
        멈춘 RL 건이나 RL 보류, 다시 보내기를 기다리는 건(주문판에서 잠시 빠져도)이 있으면 새 건을
        고르지 않는다(S-7)."""
        retry = self._stand.retry_trip
        for o in self._board:
            if retry and o.order_id == retry:
                return o
        if retry or self._stand_paused or any(h.robot == RL_ARM for h in self._detached.values()):
            return None
        kinds = self.params.stand_kinds
        bound = {r.order.order_id for r in self._robots.values() if r.order is not None}
        for o in self._board:
            tid = o.order_id
            if (o.items and all(k in kinds for k in o.items) and tid not in bound
                    and tid not in self._final and tid not in self._holds
                    and tid not in self._detached and tid not in self._parked
                    and tid not in self._stand_paused):
                return o
        return None

    def _stand_outcome(self, outcome) -> None:
        """세우기 판정(StandOutcome)을 운반 건 보고로 옮긴다. Pode 기록이 없으므로 _report_trip ·
        _report_final을 쓰지 않는다. NOT_STARTED는 보고 없음(DB는 FILLING, 같은 건을 다시 보냄)."""
        tid = outcome.trip_id
        items = dict(self._stand_items.get(tid, {}))
        if outcome.kind == stand.SHIPPED:
            self._out.append(ReportOrderCmd(tid, RL_ARM, SHIPPED, items, {}, ""))
            self._final.add(tid)
            self.shipped += 1
        elif outcome.kind == stand.PAUSE:
            self._out.append(ReportTripCmd(tid, RL_ARM, TRIP_FILLING_PAUSE, {}, {}, outcome.reason))
            self._out.append(EventOut("WARN", "FILL_PAUSED", outcome.detail, RL_ARM, tid))
            self._stand_paused.add(tid)
            self._stand_arm_error(outcome)
            return
        elif outcome.kind == stand.HOLD:
            self._detached[tid] = _DetachedHold(robot=RL_ARM, reason=outcome.reason, items=items,
                                                placed={}, missing={})
            self._out.append(ReportOrderCmd(tid, RL_ARM, HELD, {}, dict(items), outcome.detail,
                                            outcome.reason))
            if outcome.reason == HOLD_ARM_FAULT:
                self._out.append(EventOut("ERROR", "FILL_FAILED", outcome.detail, RL_ARM, tid))
        elif outcome.kind == stand.ABORTED:
            self._out.append(ReportOrderCmd(tid, RL_ARM, CANCELED, {}, items, outcome.detail,
                                            end_reason=OPERATOR_ABORT))
            self._final.add(tid)
        else:  # NOT_STARTED: 보고 없이 알림만. 같은 건을 다시 보내므로 _stand_items는 남김
            self._stand_arm_error(outcome)
            return
        self._stand_arm_error(outcome)
        self._stand_items.pop(tid, None)

    def _stand_arm_error(self, outcome) -> None:
        """팔이 HOME 밖에서 끝나 막혔고 FILL_FAILED가 없는 결과의 관리자 알림."""
        if outcome.arm_error:
            self._out.append(EventOut("ERROR", "ARM_ERROR", "stand box ended outside HOME",
                                      RL_ARM, outcome.trip_id))

    def _stand_resume(self, trip_id, mark) -> tuple[bool, str, str]:
        """멈춘 RL 건의 [담기 재개](mark 빈 값) · [보충 불가](mark 있음). S-6 막힘을 푼다.
        남은 것이 있으면 다음 step_stand가 같은 건을 다시 보내고, 없으면 취소로 끝낸다."""
        items = self._stand_items.get(trip_id, {})
        bad = self._check_mark(_Bound(trip_id, dict(items), {}, {}, {}, False), mark)
        if bad:
            return False, REJECT_INVALID_REQUEST, bad
        self._stand.clear_block()
        self._stand_paused.discard(trip_id)
        if mark and not self._remaining_of(items, mark):
            missing = dict(items)
            self._out.append(ReportOrderCmd(trip_id, RL_ARM, CANCELED, {}, missing,
                                            f"nothing could be placed, missing {missing}"))
            self._final.add(trip_id)
            self._stand_items.pop(trip_id, None)
            return True, "", ""
        self._stand.retry_trip = trip_id
        return True, "", ""

    def _stand_abort(self, trip_id):
        """RL 건의 [강제 종료]. RL 건이 아니면 None(기존 갈래로). 비상정지가 강제 종료보다 앞선다."""
        job = self._stand.job
        if job is not None and job.trip_id == trip_id:
            cancel = self._stand.cancel(stand.CANCEL_ABORT)
            if cancel is not None:
                self._out.append(cancel)
            elif job.cancel_why == stand.CANCEL_ESTOP:
                return (False, REJECT_ORDER_STATE,
                        f"{trip_id}: emergency stop, waiting for the arm answer")
            elif job.timed_out:
                return (False, REJECT_ORDER_STATE,
                        f"{trip_id}: timed out, waiting for the arm answer")
            return True, "", ""
        if trip_id in self._stand_paused or trip_id == self._stand.retry_trip:
            if trip_id == self._stand.retry_trip:
                self._stand.take_retry()
            self._stand_paused.discard(trip_id)
            self._stand.clear_block()
            self._stand_outcome(StandOutcome(trip_id, stand.ABORTED, "", "abort_trip"))
            return True, "", ""
        return None

    # ---- 출력과 조회 ----
    def take_output(self) -> list:
        """쌓아 둔 명령 목록을 주고 비운다. FleetManager가 입력을 넣은 뒤마다 부른다."""
        out, self._out = self._out, []
        return out

    # ---- 채우기 도움 함수 ----
    @staticmethod
    def _remaining_of(items, done) -> dict:
        """items에서 done을 뺀 것. 0 이하 품목은 뺀다."""
        return {k: n - done.get(k, 0) for k, n in items.items() if n - done.get(k, 0) > 0}

    def _remaining(self, b) -> dict:
        """아직 팔에 요청할 것 = items - placed - missing(설계 4.2). 0 이하 품목은 뺀다."""
        done = dict(b.placed)
        for k, n in b.missing.items():
            done[k] = done.get(k, 0) + n
        return self._remaining_of(b.items, done)

    def _report_trip(self, robot, status, reason="") -> None:
        """ReportTripCmd를 낸다. placed는 확정된 담은 수에 진행 중인 수를 더한 누적, missing은
        order.missing."""
        b = self._robots[robot].order
        placed = dict(b.placed)
        for k, n in b.progress.items():
            placed[k] = placed.get(k, 0) + n
        self._out.append(ReportTripCmd(b.order_id, robot, status, placed, dict(b.missing), reason))

    def _finish_fill(self, robot) -> None:
        """남은 것이 없을 때의 마무리(pseudocode 4단계, 설계 4.2). 출력 순서는 ArmResetCmd가
        먼저(설계 7절)."""
        rec = self._robots[robot]
        b = rec.order
        self._out.append(ArmResetCmd(robot))
        b.missing = self._remaining_of(b.items, b.placed)
        if _count(b.placed, b.uncertain) == 0:
            # 하나도 못 담음(담은 합계 0. {"A": 0}처럼 0으로 실려 온 품목이 있어도 빈 바구니로
            # 판정): CANCELED는 최종 보고(7단계)라 최종 집합에 넣고 보류 목록에서 빼며
            # 로봇의 주문과 held를 비운다. shipped는 올리지 않는다(내보낸 주문이 아님).
            self._report_final(robot, CANCELED, f"nothing could be placed, missing {b.missing}")
            rec.stage = ""
            self._out.append(ReleaseCmd(robot))
            return
        # 다 담았거나 일부만 담았거나 늘 내보낸다(v2.4에는 ship_partial 없음). 주문은 출고 보고까지
        # 묶어 둔다.
        rec.basket = FULL
        rec.stage = ""
        self._start_outbound(robot)
        self._report_trip(robot, TRIP_TRANSPORTING)

    def _report_final(self, robot, status, detail="") -> None:
        """끝 상태 보고(SHIPPED · PARTIAL · CANCELED) 한 곳(pseudocode 7단계, 설계 4.7).

        ReportOrderCmd를 내고, 주문 id를 최종 보고 집합에 넣고 보류 목록에서 빼며,
        로봇의 주문과 held를 비운다.
        shipped는 SHIPPED · PARTIAL일 때만 올린다(CANCELED는 내보낸 주문이 아니다).
        stage와 basket은 호출한 쪽이 정한다(CANCELED는 쉼, 출고는 교환 흐름이 이어 감).
        """
        rec = self._robots[robot]
        b = rec.order
        self._out.append(ReportOrderCmd(b.order_id, robot, status, dict(b.placed),
                                        dict(b.missing), detail,
                                        end_reason=(OPERATOR_ABORT if b.aborted
                                                    else FORCED_PARTIAL if b.forced else "")))
        self._final.add(b.order_id)
        self._last_final[robot] = _LastFinal(b.order_id, status)
        self._holds.pop(b.order_id, None)
        rec.order = None
        rec.held = ""
        if status in (SHIPPED, PARTIAL):
            self.shipped += 1

    def _start_outbound(self, robot) -> None:
        """OUTBOUND 호출을 새 id로 내고 outbound_goal에 둔다(pseudocode 5단계). 결과는
        on_dispatch_result가 받는다."""
        goal = self._next_call
        self._next_call += 1
        rec = self._robots[robot]
        rec.outbound_goal = goal
        rec.estop_caught = False  # 새 일을 시작함(ES-04)
        self._out.append(DispatchCmd(goal, self._outbound, robot))

    # ---- 대기 주문과 열린 호출 ----
    def _can_bind(self, rec) -> bool:
        """묶을 자격(설계 4.3): 주문이 없고, held가 아니고, 격리되지 않았고, 쉬는 중(stage "")이고,
        바구니가 비어 있다."""
        return (rec.order is None and rec.held == "" and not rec.isolated and rec.stage == ""
                and rec.basket == EMPTY and not self._is_manual(rec))

    def _is_manual(self, rec) -> bool:
        """수동 출고 승인을 기다리는 로봇의 기록인지(C-05). 기다리는 동안은 새 주문을 묶지 않는다."""
        return any(self._robots[r] is rec for r in self._manual)

    def _bind(self, robot, order) -> None:
        """대기 주문 하나를 로봇에 묶고 알린다(설계 4.3, pseudocode 2단계)."""
        rec = self._robots[robot]
        # 재배정 대기에서 꺼낼 때 · 치움으로 되돌릴 때 남긴 뺀 수를 새 _Bound에 채운다
        missing = self._carry_missing.pop(order.order_id, {})
        rec.order = _Bound(order.order_id, dict(order.items), {}, missing, {}, False)
        rec.last_order_id = order.order_id
        rec.bound += 1
        rec.stage = FILLING
        rec.estop_caught = False  # 새 일을 시작함(ES-04)
        self._out.append(EventOut("INFO", "ORDER_BOUND", order.order_id, robot))
        self._out.append(ReportTripCmd(order.order_id, robot, TRIP_ASSIGNED, {},
                                       dict(missing)))

    def _waiting_orders(self) -> list:
        """주문판 순서대로, 묶이지 않았고 최종 보고도 보류도 재배정 대기도 아니며 용량 안인
        주문(설계 4.6). 재배정 대기 주문은 central 주문판에 남으므로 여기서 빼지 않으면 풀려난
        Pode에 곧바로 다시 묶인다(C-04, 12-04 R-2).
        RL 상품(`stand_kinds`)이 든 주문은 Pode가 담을 수 없어 빼고 `RECEIVED`로 둔다
        (설계 6판 K-2, 처리는 계획 2 K-3)."""
        stand = self.params.stand_kinds
        bound = {r.order.order_id for r in self._robots.values() if r.order is not None}
        return [o for o in self._board
                if o.order_id not in bound and o.order_id not in self._final
                and o.order_id not in self._holds and o.order_id not in self._detached
                and o.order_id not in self._parked
                and o.order_id not in self._over_capacity
                and not any(k in stand for k in o.items)]

    def _match_calls(self) -> None:
        """열린 WORK 호출 수를 대기 주문 수에 맞춘다. 넘치면 나중에 연 것부터 거둔다."""
        # 설계 4.8: 서비스 정지 중에도 0으로 맞춘다. 작업대로 오던 빈 Pode는 교통 층이 대기
        # 자리로 보낸다(FleetManager.tick의 정지 처리).
        # 설계 4.5: 작업대가 막혀 있으면 대기 주문 수와 상관없이 0으로 맞춘다(열린 호출은 거둠).
        # 출고대(OUTBOUND)의 막힘은 다루지 않는다. ArmJobs(jobs.py `_update_stations`)는 FILL
        # 스테이션의 막힘만 보고하고 `_goal_allowed`도 같은 server의 막힘만 보므로, 교환 요청은
        # 막힘으로 거절되지 않는다. 교환 중 팔이 ERROR가 되면 ArmLost 뒤 ArmFault로 HELD가
        # 되고, 작업이 없을 때 ERROR가 되면 다음 교환 요청이 그대로 ArmSwapCmd로 나간다.
        # 배정 닫힘(C-01 ②): 이유가 하나라도 있으면 정지와 같이 0으로 맞춘다.
        closed = self.service_paused or self._work in self._blocked or bool(self._gate)
        want = 0 if closed else len(self._waiting_orders())
        while len(self._open_calls) < want:
            self._open_calls.append(self._next_call)
            self._out.append(DispatchCmd(self._next_call, self._work))
            self._next_call += 1
        while len(self._open_calls) > want:
            goal = self._open_calls.pop()
            if self._gate:
                self._withdrawn.add(goal)
            self._out.append(CancelDispatchCmd(goal))

    def order_of(self, robot) -> str:
        """로봇에 묶인 주문 id. 없거나 모르는 로봇이면 ""."""
        rec = self._robots.get(robot)
        return rec.order.order_id if rec and rec.order else ""

    def bound_order_while_isolated(self, robot) -> str:
        """격리된 채 주문이 아직 묶인(격리 뒤 판단이 팔 답 · 늦은 결과를 기다리는) 주문 id. 없으면 "".

        조회라 기록하지 않는다. [다시 투입] 검사용: 이 주문을 둔 채 다시 넣으면 주문이 보고 없이
        다른 Pode에 묶이므로 먼저 [치움]으로 판단하게 한다(최종 리뷰 I2, Ruling R5).
        """
        rec = self._robots.get(robot)
        return rec.order.order_id if rec and rec.isolated and rec.order else ""

    def robot_view(self, robot) -> dict:
        """로봇 한 대의 주문 쪽 상태. 모르는 로봇이면 {}.

        stage: "", FILLING, SWAPPING. basket: EMPTY, FULL, NONE. order: 묶인 주문 id 또는 None.
        placed: 품목별로 담긴 수.
        """
        if robot not in self._names:
            return {}
        rec = self._robots[robot]
        order = rec.order
        return {"stage": rec.stage, "basket": rec.basket,
                "order": order.order_id if order else None,
                "placed": dict(order.placed) if order else {}}
