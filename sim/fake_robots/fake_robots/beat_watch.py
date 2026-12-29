"""가짜 Pode 하트비트 감시. 실제 시계(time.monotonic)로 잰다.

이 노드가 멈춰 있는 사이(틱 사이가 STALL_GAP_S보다 벌어짐) 기한이 지났거나 곧 지나면,
깨어난 뒤 WAKE_GRACE_S만큼 밀린 하트비트를 더 기다린다. 보내는 쪽이 같은 프로세스에 있으면(시험)
그쪽도 멈춰 있었다. 이 틈은 하트비트 한 구간에 한 번만 주어,
틱이 계속 늦어도 판정은 미뤄지지 않는다.
"""
from __future__ import annotations

STALL_GAP_S = 0.1  # 틱(20 Hz) 사이가 이보다 벌어지면 그동안 노드가 멈춰 있었다
WAKE_GRACE_S = 0.25  # 깨어난 뒤 밀린 하트비트를 받을 틈


class BeatWatch:
    def __init__(self, timeout_s: float, now: float):
        self.timeout_s = timeout_s  # 0 이하: 끊김을 보지 않는다
        self._last_beat = now
        self._last_tick = now
        self._wait_until: float | None = None  # 이번 구간에 준 틈의 끝

    def beat(self, now: float) -> None:
        self._last_beat = now
        self._wait_until = None

    def tick(self, now: float) -> None:
        # 노드가 마지막으로 돈 때(틱이나 하트비트 받기)부터 멈춘 시간을 본다
        woke = now - max(self._last_tick, self._last_beat) > STALL_GAP_S
        self._last_tick = now
        if (woke and self._wait_until is None and self.timeout_s > 0
                and self._last_beat + self.timeout_s < now + WAKE_GRACE_S):
            self._wait_until = now + WAKE_GRACE_S

    def lost(self, now: float) -> bool:
        if not 0 < self.timeout_s < now - self._last_beat:
            return False
        return self._wait_until is None or now >= self._wait_until
