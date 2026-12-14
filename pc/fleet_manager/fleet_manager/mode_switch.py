# ---- 모드 전환 판단 (C-01 ⑤ RQ-F7 · F-20): 판단만 하고 ROS를 모른다 ----
# 시스템 모드가 바뀌면 fleet은 주문 코어를 리셋하고 새 boot_id로 다시 시작한다. 이 모듈은 그 전환이
#  - 이번 전환의 central 동기화를 봤는지(같은 전환만: 이번 SYNCING → 그 뒤 RUNNING → 그 뒤 주문판),
#  - 끝났는지(MODE_SWITCHED), 30초 안에 못 끝났는지(MODE_SWITCH_INCOMPLETE)
# 를 판단해 사건(EventOut)으로 돌려준다. 시각은 부르는 쪽이 time.monotonic()으로 준다. 사건의 source는 노드가 붙인다.
#
# 이번 전환의 SYNCING = 아래 셋 중 가장 이른 것
#  (가) 시작 뒤에 본 SYNCING, (나) 시작 lead_s(5초) 안쪽에 본 SYNCING(새 모드를 받기 직전 central이 먼저 움직인 경우),
#  (다) 시작 때 이미 SYNCING이던 것(시작 직전 마지막 바뀜).
# central은 1초마다 같은 상태를 다시 내므로 직전과 다른 값만 "바뀜"으로 센다. 순번은 central 바뀜 · 주문판 · 시작이
# 함께 쓰는 카운터라 "앞 · 뒤"는 받은 순서로 가린다.
from __future__ import annotations

from collections import deque

from fleet_core.common.commands import EventOut

SWITCH_LIMIT_S = 30.0   # 전환을 시작해 이 안에 못 끝나면 MODE_SWITCH_INCOMPLETE (한 번)
CENTRAL_LEAD_S = 5.0    # 새 모드를 받기 직전 이만큼 안의 SYNCING도 이번 전환으로 센다
KEPT_STATES = 20        # 보관하는 central 바뀜 수
MODE_SWITCHED = "MODE_SWITCHED"
MODE_SWITCH_INCOMPLETE = "MODE_SWITCH_INCOMPLETE"

_SYNCING, _RUNNING = "SYNCING", "RUNNING"


class ModeSwitch:
    """전환 한 번의 진행을 기억한다. 새 start가 오면 앞 전환은 버리고 새로 센다.

    상태: 쉼(active False) → start → [보고 대기열 기다림(waiting_queue) → resume] → 되살림 기다림 →
    on_recovered → check가 MODE_SWITCHED를 내면 쉼. 30초 안에 못 끝나면 check가 MODE_SWITCH_INCOMPLETE를
    한 번 내고, 그 뒤에도 끝나면 MODE_SWITCHED를 낸다.
    """

    def __init__(self, limit_s: float = SWITCH_LIMIT_S, lead_s: float = CENTRAL_LEAD_S):
        self._limit_s, self._lead_s = limit_s, lead_s
        self._seq = 0
        self._states: deque[tuple[int, float, str]] = deque(maxlen=KEPT_STATES)  # (순번, 시각, 상태)
        self._board: tuple[int, float] | None = None  # 마지막 주문판 (순번, 시각)
        self._active = False
        self._waiting_queue = False
        self._mode = ""
        self._start_seq = 0
        self._start_now = 0.0
        self._start_syncing = False  # 시작 때 central이 이미 SYNCING
        self._timer_at = 0.0         # 30초를 세는 시작 시각 (멈춤이 풀리면 그때부터)
        self._notified = False
        self._recovered = False
        self._epoch = 0
        self._open_trips = 0

    # ---- 읽기 ----
    @property
    def active(self) -> bool:
        return self._active

    @property
    def waiting_queue(self) -> bool:
        return self._active and self._waiting_queue

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def recovered(self) -> bool:
        return self._recovered

    # ---- 입력 ----
    def on_central_state(self, state: str, now: float) -> None:
        """/central/state 하나. 직전과 같은 값(1초마다 다시 내는 것)은 버리고 바뀜만 순번을 붙여 둔다."""
        if self._states and self._states[-1][2] == state:
            return
        self._seq += 1
        self._states.append((self._seq, now, state))

    def on_board(self, now: float) -> None:
        """주문 코어가 받아들인 주문판 하나. 마지막 것만 순번과 함께 둔다(central_ready가 RUNNING 뒤인지 본다)."""
        self._seq += 1
        self._board = (self._seq, now)

    def start(self, mode: str, now: float, queue_idle: bool) -> EventOut | None:
        """이번 전환 값을 모두 새로 둔다(앞 전환은 버림). 보고 대기열이 안 비었으면 멈추고 경고 하나."""
        self._seq += 1
        self._active, self._mode = True, mode
        self._start_seq, self._start_now, self._timer_at = self._seq, now, now
        self._start_syncing = bool(self._states) and self._states[-1][2] == _SYNCING
        self._notified = False
        self._recovered, self._epoch, self._open_trips = False, 0, 0
        self._waiting_queue = not queue_idle
        if self._waiting_queue:
            return EventOut("WARN", MODE_SWITCH_INCOMPLETE, "report queue not empty")
        return None

    def resume(self, now: float) -> None:
        """멈춤을 풀고 30초를 now부터 다시 센다. 멈춤이 아니면 아무것도 안 한다."""
        if not self.waiting_queue:
            return
        self._waiting_queue = False
        self._timer_at, self._notified = now, False

    def on_recovered(self, epoch: int, open_trips: int) -> None:
        """노드가 되살리기 입력을 넣은 뒤 부른다. 전환 중이고 멈춤이 아닐 때만 기록한다(켜질 때 복구는 무시)."""
        if self._active and not self._waiting_queue:
            self._recovered, self._epoch, self._open_trips = True, epoch, open_trips

    # ---- 판단 ----
    def central_ready(self) -> bool:
        """이번 전환의 SYNCING 뒤 RUNNING이 있고, 그 뒤 주문판이 있다.

        이번 전환의 SYNCING은 보관한 바뀜 가운데 (가) 시작 뒤 · (나) 시작 lead_s 안쪽 · (다) 시작 때 이미
        SYNCING이던 것 중 가장 이른 것이다. 그보다 앞의 순환(앞 전환의 SYNCING → RUNNING)과 그 뒤 주문판은
        리셋 앞의 DB 상태를 보여 줄 수 있어 쓰지 않는다.
        """
        if not self._active:
            return False
        syncing_seq = None
        for seq, at, state in self._states:
            if state != _SYNCING:
                continue
            if (seq > self._start_seq or at >= self._start_now - self._lead_s
                    or (self._start_syncing and seq == self._last_before_start())):
                syncing_seq = seq
                break
        if syncing_seq is None:
            return False
        running_seq = next((s for s, _, st in self._states if s > syncing_seq and st == _RUNNING), None)
        return running_seq is not None and self._board is not None and self._board[0] > running_seq

    def _last_before_start(self) -> int:
        return max((s for s, _, _ in self._states if s < self._start_seq), default=-1)

    def board_usable(self) -> bool:
        """지금 온 주문판을 목록 부르기(판정용 주문판, F-1)에 넘겨도 되나.
        전환 중이 아니면 늘 True. 보고 대기열을 기다리는 중이면 False(아직 리셋 전).
        전환 중이면 central_ready일 때만 True. 노드는 on_board 다음에 부른다."""
        if not self._active:
            return True
        if self._waiting_queue:
            return False
        return self.central_ready()

    def check(self, now: float, dispatch_open: bool, unsettled: list[str], offline: list[str]) -> EventOut | None:
        """틱마다 부른다. 끝났으면 MODE_SWITCHED(INFO), 시작(또는 멈춤 풀림) 뒤 limit_s를 넘겼으면
        MODE_SWITCH_INCOMPLETE(WARN) 한 번, 아니면 None.

        끝 = 되살리기가 들어감 + 배정이 열림 + 켜진 채 새 모드를 보고하지 않은 로봇(unsettled)이 없음.
        꺼진 로봇(offline)은 끝을 막지 않고 MODE_SWITCHED에 이름만 적는다.
        INCOMPLETE의 missing: central(이번 순환을 못 봄) · list(되살리기 전) · 못 맞춘 로봇 이름 ·
        dispatch(다른 까닭으로 배정이 닫혀 있음).
        """
        if not self._active or self._waiting_queue:
            return None
        if self._recovered and dispatch_open and not unsettled:
            self._active = False
            return EventOut("INFO", MODE_SWITCHED,
                            f"mode={self._mode} epoch={self._epoch} open_trips={self._open_trips} "
                            f"offline={','.join(offline)}")
        if self._notified or now - self._timer_at < self._limit_s:
            return None
        self._notified = True
        missing = []
        if not self.central_ready():
            missing.append("central")
        if not self._recovered:
            missing.append("list")
        missing.extend(unsettled)
        if not missing and not dispatch_open:
            missing.append("dispatch")
        return EventOut("WARN", MODE_SWITCH_INCOMPLETE, f"mode={self._mode} missing={','.join(missing)}")
