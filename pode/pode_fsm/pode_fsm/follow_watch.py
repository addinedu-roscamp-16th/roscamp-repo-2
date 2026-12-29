# ---- FollowPath 명령 유실(H1 · H2) 감지, ROS 없이 시각만 받는다 ----
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

H1, H2 = "H1", "H2"
H1_WINDOW_S = 0.5  # 취소 뒤 이 안에 다음 goal이 피드백 없이 ABORTED면 H1
DETAIL_S = 3.0  # RobotState.detail에 사유 코드를 싣는 시간


def lost_log(kind: str, seq: int) -> str:
    return f"FOLLOW_LOST_{kind} seq={seq}"


def lost_detail(kind: str, seq: int) -> str:
    return f"NAV_CMD_LOST {kind} seq={seq}"


# ---- 보냈고 결과가 아직 없는 goal 하나 ----
@dataclass
class _Open:
    accepted_at: float | None = None
    fed: bool = False
    canceled: bool = False  # 로봇이 일부러 취소함: H2로 보지 않는다
    reported: bool = False
    staled: bool = False


# ---- 열린 seq별 수락 · 피드백 · 취소와 마지막 취소 시각 ----
class FollowWatch:
    """detect_s: H2 감지(0이면 H1 · H2 감지 끔). watch_s: 다시 보낼 때(0이면 끔).
    보낸 뒤 결과가 오기 전인 seq만 둔다. 그 밖의 알림은 버린다."""

    def __init__(self, detect_s: float, watch_s: float = 0.0):
        self._detect_s = float(detect_s)
        self._watch_s = float(watch_s)
        self._open: dict[int, _Open] = {}
        self._cancel_at = -math.inf
        self._after_cancel: int | None = None  # 취소 뒤 처음 보낸 seq
        self._cancel_pending = False

    def open_count(self) -> int:
        return len(self._open)

    # ---- 노드가 보낸 명령 ----
    def sent(self, seq: int) -> None:
        self._open[seq] = _Open()
        if self._cancel_pending:
            self._after_cancel, self._cancel_pending = seq, False

    def canceled(self, now: float, seqs: Iterable[int]) -> None:
        # seqs: 취소가 실제로 간 goal. 없으면 H1 기준 취소로 치지 않는다
        seqs = list(seqs)
        if not seqs:
            return
        for seq in seqs:
            g = self._open.get(seq)
            if g is not None:
                g.canceled = True
        self._cancel_at, self._after_cancel, self._cancel_pending = now, None, True

    # ---- 액션 알림 ----
    def accepted(self, seq: int, now: float) -> None:
        g = self._open.get(seq)
        if g is not None:
            g.accepted_at = now

    def feedback(self, seq: int) -> None:
        g = self._open.get(seq)
        if g is not None:
            g.fed = True

    def result(self, seq: int, outcome: str, now: float, lost: bool = False) -> str:
        # H1이면 H1, 아니면 ""
        g = self._open.pop(seq, None)
        if g is None:
            return ""
        if (self._detect_s > 0 and not lost and not g.fed and outcome == "aborted"
                and seq == self._after_cancel and now - self._cancel_at <= H1_WINDOW_S):
            return H1
        return ""

    # ---- 주기 확인: (H2로 알릴 seq, 다시 보낼 seq) ----
    def due(self, now: float) -> tuple[list[int], list[int]]:
        lost, stale = [], []
        for seq, g in self._open.items():
            if g.accepted_at is None or g.fed or g.canceled:
                continue
            age = now - g.accepted_at
            if self._detect_s > 0 and not g.reported and age >= self._detect_s:
                g.reported = True
                lost.append(seq)
            if self._watch_s > 0 and not g.staled and age >= self._watch_s:
                g.staled = True
                stale.append(seq)
        return lost, stale
