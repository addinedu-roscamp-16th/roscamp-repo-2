# ---- Nav2가 길을 못 만들 때 물러날지, 기다릴지, 포기할지 정하는 규칙(ROS 없음) ----
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from pode_fsm.geometry import Point

# ---- 다음에 할 일과 액션 상태 번호(action_msgs/GoalStatus) ----
BACK_UP, WAIT, GIVE_UP = "back_up", "wait", "give_up"
SUCCEEDED, ABORTED = 4, 6


@dataclass(frozen=True)
class RetryLimits:
    fails: int = 2  # 이어서 이만큼 실패하면 나선다(BT가 한 번 지우고 다시 짠 뒤)
    waits: int = 3
    reset_m: float = 0.3  # 처음 막힌 자리에서 이만큼 가면 새로 센다


# ---- 한 자리에서 이어지는 재시도 기록: 관제가 goal을 바꿔도 이어 센다 ----
class PlanRetry:
    def __init__(self, limits: RetryLimits | None = None):
        self.limits = limits or RetryLimits()
        self.reset()

    def reset(self) -> None:
        self.fails = self.waits = 0
        self.backed = self.spent = False
        self.origin: Point | None = None

    def ok(self) -> None:
        """길이 났다. 쓴 횟수는 실제로 벗어날 때까지 둔다(났다 안 났다 하면 끝없이 돈다)."""
        self.fails = 0

    def moved(self, here: Sequence[float]) -> None:
        if self.origin is not None and math.dist(self.origin, here[:2]) >= self.limits.reset_m:
            self.reset()

    def failed(self, here: Sequence[float]) -> bool:
        """실패 하나를 센다. 나설 때면 True."""
        if self.origin is None:
            self.origin = (float(here[0]), float(here[1]))
        self.fails += 1
        return self.fails >= self.limits.fails

    def next(self, own_blocked: bool) -> str:
        self.fails = 0
        if own_blocked and not self.backed:
            self.backed = True
            return BACK_UP
        if self.waits < self.limits.waits:
            self.waits += 1
            return WAIT
        self.spent = True
        return GIVE_UP


# ---- planner 액션 상태 목록에서 새로 끝난 것만 시각 순서로 고른다(True = 길을 만듦) ----
class PlanStatus:
    def __init__(self):
        self._seen: set = set()

    def read(self, goals: Iterable[tuple]) -> list[bool]:
        """goals: (goal id, 받은 시각, 상태)"""
        done = [g for g in goals if g[2] in (SUCCEEDED, ABORTED)]
        new = sorted((g for g in done if g[0] not in self._seen), key=lambda g: g[1])
        self._seen = {g[0] for g in done}
        return [g[2] == SUCCEEDED for g in new]


# ---- 로봇이 선 칸이 막혔나: 지도를 지운 직후 잠깐 비어 보여도 hold_s 동안 기억한다 ----
class OwnCell:
    def __init__(self, threshold: int, hold_s: float = 2.5, stay_m: float = 0.03):
        self.threshold, self.hold_s, self.stay_m = threshold, hold_s, stay_m
        self._at, self._where = -math.inf, (0.0, 0.0)

    def see(self, now: float, here: Sequence[float], cost: int | None) -> None:
        if cost is not None and cost >= self.threshold:
            self._at, self._where = now, (here[0], here[1])

    def blocked(self, now: float, here: Sequence[float] | None) -> bool:
        return (here is not None and now - self._at <= self.hold_s
                and math.dist(self._where, here[:2]) <= self.stay_m)
