# ---- central 단계: 연결 설정 → 주문판 갱신 → 실행 중 (ROS 의존 없음, 시각은 부르는 쪽이 챙김) ----
from __future__ import annotations

import random
from typing import Callable

from central.board import Board

CONNECTING = "CONNECTING"  # 브리지 목록 서비스와 /system/mode를 기다리는 중
SYNCING = "SYNCING"  # 브리지에서 끝나지 않은 건 목록과 작업 모드를 받는 중
RUNNING = "RUNNING"  # 주문판을 발행하고 SubmitTrip · ReportOrder를 받는 중

HELD = "HELD"
# TODO(Q-09): IR-40 Report* 임시 값(1 → 2 → 4 → 8 → 10초, 최대 10초, ±20%)
RETRY_STEPS = (1, 2, 4, 8, 10)
JITTER = 0.2


def waiting_note(service_ready: bool, mode_seen: bool) -> str:
    """CONNECTING 대기 로그에 적을, 아직 없는 것 (판단에는 쓰지 않는 문구)."""
    if not service_ready and not mode_seen:
        return "목록 서비스 · system mode 대기"
    if not service_ready:
        return "목록 서비스 대기"
    if not mode_seen:
        return "system mode 대기"
    return ""


class Lifecycle:
    def __init__(self, board: Board, boot_id: str, rand: Callable[[], float] = random.random):
        self._board = board
        self._rand = rand
        self._failures = 0
        self.boot_id = boot_id
        self.state = CONNECTING
        self._list_loaded = False  # 목록으로 주문판을 세웠는가
        self._mode_received = False  # 작업 모드(SetRunMode)를 한 번이라도 받았는가

    def ready_to_sync(self, service_ready: bool, mode_seen: bool) -> bool:
        """목록 서비스가 보이고 /system/mode도 한 번 받았을 때만 SYNCING으로 간다."""
        if self.state != CONNECTING or not (service_ready and mode_seen):
            return False
        self.state = SYNCING
        return True

    def on_list(self, accepted: bool, trips: list[tuple[str, dict, object, str]]) -> bool:
        """trips: (trip_id, items, submitted_at, status).

        True = 목록으로 주문판을 세움. 작업 모드를 이미 받았으면 RUNNING, 아니면 SYNCING에 남는다.
        False = 거절 · SYNCING 아님 · 이미 세움."""
        if self.state != SYNCING or self._list_loaded or not accepted:
            return False
        self._board.load([(trip_id, items, submitted_at, status == HELD)
                          for trip_id, items, submitted_at, status in trips])
        self._list_loaded = True
        if self._mode_received:
            self.state = RUNNING
        return True

    def on_run_mode(self) -> bool:
        """작업 모드를 받았다고 표시한다(어느 단계에서 불러도 됨). 이 부름으로 RUNNING이 되면 True."""
        self._mode_received = True
        if self.state == SYNCING and self._list_loaded:
            self.state = RUNNING
            return True
        return False

    def resync(self) -> bool:
        """운영 모드가 바뀌었다: SYNCING으로 다시 들어가 주문판을 비우고 목록을 새로 받는다 (TM-02).

        SYNCING · RUNNING에서만 한다(CONNECTING이면 아무것도 안 하고 False).
        작업 모드(_mode_received)는 그대로라 목록만 오면 바로 RUNNING이 된다. boot_id도 그대로."""
        if self.state not in (SYNCING, RUNNING):
            return False
        self.state = SYNCING
        self._list_loaded = False
        self._failures = 0
        self._board.clear()
        return True

    @property
    def waiting_for_mode(self) -> bool:
        """SYNCING이고 목록은 세웠는데 작업 모드는 아직."""
        return self.state == SYNCING and self._list_loaded and not self._mode_received

    def next_retry_sec(self) -> float:
        """실패 때마다 한 칸씩 늘어나는 다시 부르기 간격(±20% 흩뜨림)."""
        base = RETRY_STEPS[min(self._failures, len(RETRY_STEPS) - 1)]
        self._failures += 1
        return base * (1 + JITTER * (2 * self._rand() - 1))

    def accepts_work(self) -> bool:
        return self.state == RUNNING
