# ---- 운영 모드 왕복 시험(S7)의 순수 판정: ROS · DB 없이 (CI pytest가 ROS 없이 불러옴) ----
from __future__ import annotations

import time

SYNCING = "SYNCING"


def saw_syncing(events: list[tuple[float, str]], since: float) -> bool:
    """events는 (받은 시각, state). since 이후에 SYNCING을 받았으면 참(since와 같은 시각 포함)."""
    return any(t >= since and state == SYNCING for t, state in events)


def switch_idle(snapshot: dict | None) -> bool:
    """스냅샷의 work_state.switch가 비었으면(전환이 끝났으면) 참. 스냅샷을 못 읽으면 거짓."""
    if not isinstance(snapshot, dict):
        return False
    work = snapshot.get("work_state")
    return isinstance(work, dict) and "switch" in work and work["switch"] is None


def confirm_syncing(get_events, since: float, grace: float, sleep=time.sleep,
                    now=time.monotonic, step: float = 0.2) -> bool:
    """전환이 끝난 뒤 SYNCING을 이미 봤으면 참. 못 봤으면 grace초까지 짧게 더 기다려 다시 본다."""
    deadline = now() + grace
    while True:
        if saw_syncing(get_events(), since):
            return True
        if now() >= deadline:
            return False
        sleep(step)


def summary_line(planned: int, finished: int, bad: int, interrupted: bool) -> tuple[str, int]:
    """(요약 글, 종료 코드). 끊기거나 계획보다 덜 돌았으면 놓침이 0이어도 0이 아닌 코드."""
    text = f"요약: 계획 {planned}번 중 끝낸 전환 {finished}번, 놓침·실패 {bad}"
    if interrupted:
        text += " (중간에 끊김)"
    elif finished < planned:
        text += " (계획보다 덜 돎)"
    ok = bad == 0 and not interrupted and finished >= planned
    return text, 0 if ok else 1


def directions(rounds: int) -> list[str]:
    return ["TEST" if i % 2 == 0 else "NORMAL" for i in range(rounds * 2)]
