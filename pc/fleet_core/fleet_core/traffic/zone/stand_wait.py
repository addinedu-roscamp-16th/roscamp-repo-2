# ---- 조각 중간에 선 로봇의 예상 기다림(eta_expected_wait) ----
from __future__ import annotations

import math

from .robots import ORDER

# ---- 서 있음: 이 거리 · 각도 안에 머문 시간. 종류를 모르면 STAND_MIN_S 넘게 서 있을 때부터 더한다 ----
STAND_MOVE_M = 0.02
STAND_TURN_RAD = 0.10
STAND_MIN_S = 2.0
STAND_GAP_S = 1.0  # 쓸 수 있는 위치 보고가 이보다 오래 비면(끊김, 위치 다시 잡기) 새로 잰다
PERSON, OBJECT = "person", "object"


def leg_key(m):
    """지금 달리는 조각. 조각이 없거나 base 끝에서 다음 구간을 기다리면 None(막혀 선 것이 아니다)."""
    mo, goal, route = m.move_order, m.goal, m.route
    if (mo is None or goal is None or route is None or goal.mode != ORDER or mo.waiting
            or route.done >= len(route.edges)):
        return None
    return mo.id, route.done


class StandClock:
    """한 로봇이 같은 조각에서 움직이지 않은 시간."""

    def __init__(self):
        self.key = None
        self.since = self.at = 0.0
        self.pose = None

    def see(self, key, x: float, y: float, yaw: float, now: float) -> None:
        if (key is None or key != self.key or self.pose is None or now - self.at > STAND_GAP_S
                or math.dist(self.pose[:2], (x, y)) >= STAND_MOVE_M
                or abs(math.remainder(yaw - self.pose[2], math.tau)) >= STAND_TURN_RAD):
            self.key, self.since, self.pose = key, now, (x, y, yaw)
        self.at = now

    def stood_s(self, key) -> float:
        """key 조각에서 마지막 보고까지 서 있은 시간."""
        return self.at - self.since if key is not None and key == self.key else 0.0


def wait_s(clock, m, now: float, person_wait_s: float, blocked_mark_s: float) -> float:
    """선 로봇 m에 더할 예상 기다림. 움직이면 0."""
    stood = clock.stood_s(leg_key(m)) if clock is not None else 0.0
    if stood <= 0.0:
        return 0.0
    kind = m.report.obstacle[2] if m.report.obstacle is not None else ""
    if kind == PERSON:
        return max(0.0, person_wait_s - stood)
    if kind == OBJECT and m.watch.blocked.since is not None:
        # 우회 길이는 보고받은 전역 길에 이미 들어 있어 더하지 않는다
        return max(0.0, blocked_mark_s - (now - m.watch.blocked.since))
    return stood if stood >= STAND_MIN_S else 0.0
