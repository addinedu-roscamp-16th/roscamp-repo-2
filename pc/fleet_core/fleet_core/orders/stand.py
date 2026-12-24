# ---- RL 세우기 흐름(StandFlow, RL 계획 2): 시작 조건 · 결과 대응 · 시간 한도 ----
# 출고 팔의 StandBox 액션에 RL 상품을 언제 보낼지, 결과를 운반 건에 어떻게 옮길지 정한다.
# ROS를 쓰지 않고 시각은 인자로만 받는다. 이름은 StandBox.action(contract 1.11)과 같은 글이다.
from __future__ import annotations

from dataclasses import dataclass

from fleet_core.common.commands import HOLD_ARM_FAULT, HOLD_ESTOP, StandCancelCmd, StandCmd

# ---- 결과 판정 종류 ----
NOT_STARTED = "NOT_STARTED"  # 시작하지 못함: 같은 건을 다시 보냄
SHIPPED = "SHIPPED"
PAUSE = "PAUSE"  # 일시 중지(FILLING_PAUSE)
HOLD = "HOLD"  # 보류(HELD)
ABORTED = "ABORTED"  # 강제 종료로 취소됨

# ---- 운반 건 사유(기존 넷만) ----
PICK_FAILED = "PICK_FAILED"
RECOGNITION_ERROR = "RECOGNITION_ERROR"

# ---- 세우기 결과 사유. REJECTED · NO_RESULT는 노드가 정하는 내부 이름(운반 건 사유로 나가지 않음) ----
NOT_READY = "NOT_READY"
REJECTED = "REJECTED"  # goal을 보내지 못함 · 서버가 거절함
NO_RESULT = "NO_RESULT"  # 수락 뒤 결과를 잃음
MODE_MISMATCH = "MODE_MISMATCH"
LOCK_RELEASED = "LOCK_RELEASED"
STAND_FAILED = "STAND_FAILED"

# ---- 상자 자리(box_at) ----
PLATE = "PLATE"
GRIPPER = "GRIPPER"

# ---- 취소 까닭 ----
CANCEL_ESTOP = "ESTOP"
CANCEL_ABORT = "ABORT"


@dataclass(frozen=True)
class StandOutcome:
    trip_id: str  # 결과 없이 끝난 경우에도 늘 채운다
    kind: str  # NOT_STARTED · SHIPPED · PAUSE · HOLD · ABORTED
    reason: str = ""  # 운반 건 사유 또는 빈 값
    detail: str = ""
    arm_error: bool = False  # HOME 확인 없이 끝나 막혔는데 그 결과가 FILL_FAILED를 내지 않음


@dataclass
class _Job:
    trip_id: str
    attempt: int
    sent_at: float
    phase: str = ""  # 마지막 feedback 단계. 판정에 쓰지 않고 detail에만 남긴다
    cancel_why: str = ""  # "" · ESTOP · ABORT
    cancel_pending: bool = False  # 취소했고 취소 시각을 아직 적지 않음
    canceled_at: float | None = None
    timed_out: bool = False


# ---- 결과 대응표: 위에서 먼저 맞는 줄. (kind, reason, detail) ----
# 판정 순서: 비상정지 > 강제 종료(결과 모름 제외) > 시간 한도 · 결과 모름 > 나머지
def judge_stand(success: bool, reason: str, box_at: str, cancel_why: str, timed_out: bool,
                phase: str, home_pending: bool = False) -> tuple[str, str, str]:
    if success:
        return SHIPPED, "", ""
    detail = f"{reason} phase={phase} box_at={box_at}"
    if reason == NO_RESULT:
        detail = f"no result phase={phase} box_at={box_at}"
    if cancel_why == CANCEL_ESTOP:
        return HOLD, HOLD_ESTOP, detail
    # 결과를 잃으면 팔 상태를 모름(상자가 바구니에 들었을 수 있음): 강제 종료 뒤여도 취소로 끝내지 않음
    if cancel_why == CANCEL_ABORT and reason != NO_RESULT:
        return ABORTED, "", detail
    if timed_out or reason == NO_RESULT:
        return HOLD, HOLD_ARM_FAULT, detail
    # 계획 판단 4(v0.5): 노드가 팔을 움직인 뒤에도 NOT_READY를 낼 수 있다(PR #106 채희주 님). 상자가 받침 위이고
    # 팔이 HOME으로 돌아갈 일이 없을 때만 시작 안 함으로 다시 보낸다. 그 밖은 상자 자리를 몰라 보류
    if reason == NOT_READY and (box_at != PLATE or home_pending):
        return HOLD, HOLD_ARM_FAULT, detail
    if reason in (NOT_READY, REJECTED):
        return NOT_STARTED, "", ""
    if reason in (MODE_MISMATCH, LOCK_RELEASED) and box_at == PLATE:
        return NOT_STARTED, "", ""
    if box_at == GRIPPER:
        return HOLD, HOLD_ARM_FAULT, detail
    if reason == RECOGNITION_ERROR:
        return PAUSE, RECOGNITION_ERROR, detail
    if reason in (STAND_FAILED, PICK_FAILED):
        return PAUSE, PICK_FAILED, detail
    return HOLD, HOLD_ARM_FAULT, detail


class StandFlow:
    """세우기 작업 하나(job)와 시작 조건(S-1 ~ S-6)을 들고 있는다. 열린 RL 건 고르기(S-7)는 코어가 한다."""

    def __init__(self, params):
        self.params = params
        self.job: _Job | None = None
        self.retry_trip = ""  # 시작하지 못해 다시 보내기를 기다리는 운반 건
        self.basket = False  # S-5: 빈 RL 바구니가 있음
        self.blocked = False  # S-6: 팔이 HOME 확인 없이 끝남, 버튼으로 풂
        self._ready = False  # S-3: 세우기 노드 준비됨
        self._attempt = 0  # 운반 건과 상관없이 늘기만(reset에도 그대로)
        self._not_ready_trip = ""
        self._not_ready_count = 0
        self._retry_pending = False  # 시작하지 못함 결과가 왔고 대기 시작 시각을 아직 적지 않음
        self._retry_from: float | None = None

    # ---- 시작 조건 입력 ----
    def set_ready(self, ready: bool) -> None:
        self._ready = ready

    def basket_ready(self) -> None:
        self.basket = True
        self.blocked = False

    def clear_block(self) -> None:
        self.blocked = False

    def can_start(self, run_ok: bool, now: float) -> bool:
        self._stamp(now)
        if self._retry_from is not None and now - self._retry_from < self.params.arm_retry_wait_s:
            return False
        return (self.params.stand_enabled and run_ok and self._ready and self.basket
                and not self.blocked and self.job is None)

    # ---- 보내기 · feedback · 결과 ----
    def start(self, trip_id: str, kind: str, now: float) -> StandCmd:
        self._attempt += 1
        self.job = _Job(trip_id, self._attempt, now)
        if self.retry_trip == trip_id:
            self.retry_trip = ""
        self._retry_pending = False
        self._retry_from = None
        return StandCmd(trip_id, self._attempt, kind)

    def on_feedback(self, trip_id: str, attempt: int, phase: str) -> None:
        if self._is_job(trip_id, attempt):
            self.job.phase = phase

    def on_result(self, trip_id: str, attempt: int, success: bool, reason: str, box_at: str,
                  home_pending: bool) -> StandOutcome | None:
        if not self._is_job(trip_id, attempt):
            return None
        job, self.job = self.job, None
        kind, trip_reason, detail = judge_stand(success, reason, box_at, job.cancel_why,
                                                job.timed_out, job.phase, home_pending)
        if home_pending:
            self.blocked = True
        if kind == SHIPPED:
            self.basket = False
        # 재시도 수에는 같은 건의 NOT_READY만 센다(RL-F4). 다른 결과가 오면 0으로
        if kind == NOT_STARTED and reason == NOT_READY:
            same = self._not_ready_trip == trip_id
            self._not_ready_count = self._not_ready_count + 1 if same else 1
            self._not_ready_trip = trip_id
        else:
            self._not_ready_trip, self._not_ready_count = "", 0
        if kind == NOT_STARTED and self._not_ready_count > self.params.move_retry_limit:
            n = self._not_ready_count
            self._not_ready_trip, self._not_ready_count = "", 0
            return StandOutcome(trip_id, HOLD, HOLD_ARM_FAULT, f"not ready {n} times")
        if kind == NOT_STARTED:
            self.retry_trip = trip_id
            self._retry_pending = True
        return StandOutcome(trip_id, kind, trip_reason, detail,
                            arm_error=home_pending and not (kind == HOLD and trip_reason == HOLD_ARM_FAULT))

    # ---- 취소 · 시간 한도 ----
    def cancel(self, why: str) -> StandCancelCmd | None:
        job = self.job
        if job is None:
            return None
        if job.cancel_why or job.cancel_pending or job.canceled_at is not None:
            if why == CANCEL_ESTOP:  # 비상정지가 앞선다
                job.cancel_why = CANCEL_ESTOP
            return None
        job.cancel_why = why
        job.cancel_pending = True  # 시각은 다음 check에서 적는다
        return StandCancelCmd(job.trip_id, job.attempt)

    def check(self, now: float) -> list:
        self._stamp(now)
        job = self.job
        if job is None:
            return []
        out: list = []
        if job.canceled_at is None and not job.cancel_pending:
            if now - job.sent_at < self.params.stand_timeout_s:
                return []
            job.timed_out = True
            job.canceled_at = now
            out.append(StandCancelCmd(job.trip_id, job.attempt))
        if job.cancel_pending:
            job.cancel_pending = False
            job.canceled_at = now
        wait = (self.params.arm_cancel_wait_s if job.cancel_why
                else self.params.robot_timeout_settle_s)
        if now - job.canceled_at >= wait:
            self.job = None
            kind, reason, detail = judge_stand(False, NO_RESULT, "", job.cancel_why,
                                               job.timed_out, job.phase)
            out.append(StandOutcome(job.trip_id, kind, reason, detail))
        return out

    # ---- 그 밖 ----
    def take_retry(self) -> str:
        trip, self.retry_trip = self.retry_trip, ""
        return trip

    def reset(self) -> None:
        self.job = None
        self.retry_trip = ""
        self.basket = False
        self.blocked = False
        self._not_ready_trip, self._not_ready_count = "", 0
        self._retry_pending = False
        self._retry_from = None

    def _is_job(self, trip_id: str, attempt: int) -> bool:
        return self.job is not None and self.job.trip_id == trip_id and self.job.attempt == attempt

    def _stamp(self, now: float) -> None:
        # on_result는 시각을 받지 않으므로 재시도 대기는 그 뒤 처음 받은 시각부터 센다
        if self._retry_pending:
            self._retry_pending = False
            self._retry_from = now
