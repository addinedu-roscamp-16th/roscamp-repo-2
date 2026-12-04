# ---- nav_goal 구간에서 따라가는 길 보고: 줄이기와 보낼지 판단 (ROS 없음) ----
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from pode_fsm.geometry import Point, Polyline

Segment = tuple[str, int]  # (order_id, seq_id)
SAMPLE_M = 0.05  # 새 길을 이 간격으로 짚어 지난 길과 잰다
END_M = 0.10  # 길 끝이 구간 목표에서 이보다 멀면 그 구간의 길이 아니다
_GROW = 1.5


@dataclass(frozen=True)
class PlanParams:
    tolerance_m: float = 0.02
    max_points: int = 40
    change_m: float = 0.05
    min_period_s: float = 1.0
    refresh_s: float = 10.0  # 길이 그대로여도 이 간격으로 다시 알린다. 0이면 끔

    def __post_init__(self):
        if self.tolerance_m <= 0.0 or self.max_points < 2:
            raise ValueError("move_plan_tolerance_m must be > 0 and move_plan_max_points >= 2")
        if self.change_m < 0.0 or self.min_period_s < 0.0 or self.refresh_s < 0.0:
            raise ValueError("move_plan_change_m, move_plan_min_period_s and"
                             " move_plan_refresh_s must be >= 0")


@dataclass(frozen=True)
class PlanSend:
    order_id: str
    seq_id: int
    points: tuple[Point, ...]  # 비면 구간이 끝남


# ---- 길 줄이기: 양 끝과 꺾인 점만 남긴다(Ramer-Douglas-Peucker) ----
def _off(p: Point, a: Point, b: Point) -> float:
    # 선분까지의 거리: 같은 선 위로 나갔다 돌아오는 구간도 남는다
    dx, dy = b[0] - a[0], b[1] - a[1]
    span = dx * dx + dy * dy
    if span == 0.0:
        return math.dist(p, a)
    k = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / span))
    return math.hypot(p[0] - a[0] - k * dx, p[1] - a[1] - k * dy)


def _rdp(points: list[Point], tol: float) -> list[Point]:
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        far, at = 0.0, -1
        for k in range(i + 1, j):
            d = _off(points[k], points[i], points[j])
            if d > far:
                far, at = d, k
        if at >= 0 and far > tol:
            keep[at] = True
            stack += [(i, at), (at, j)]
    return [p for p, k in zip(points, keep) if k]


def reduce_path(points: Sequence[Sequence[float]], tolerance_m: float,
                max_points: int) -> list[Point]:
    if not points:
        return []
    clean = Polyline([(p[0], p[1]) for p in points]).points
    if len(clean) < 3:
        return clean
    cap, tol = max(2, max_points), tolerance_m
    out = _rdp(clean, tol)
    while len(out) > cap:
        tol *= _GROW
        out = _rdp(clean, tol)
    return out


# ---- 새 길이 지난 길에서 change_m 넘게 벗어났나 ----
def _moved(new: Sequence[Point], old: Polyline, change_m: float) -> bool:
    line = Polyline(new)
    marks = list(line.points) + line.sample(0.0, line.length, SAMPLE_M)
    return any(old.project(p)[1] > change_m for p in marks)


# ---- 보낼지 판단: 구간 첫 길, 바뀐 길(최소 간격), 그대로인 길(다시 알리는 간격), 구간 끝의 빈 보고 한 번 ----
class PlanReport:
    def __init__(self, params: PlanParams):
        self.p = params
        self._seg: Segment | None = None  # 길을 보냈고 아직 끝을 알리지 않은 구간
        self._sent: Polyline | None = None
        self._at = 0.0  # 길을 마지막으로 보낸 때(최소 간격)
        self._told = 0.0  # 길이든 다시 알림이든 마지막으로 보낸 때(다시 알리는 간격)

    def on_segment(self, segment: Segment | None) -> list[PlanSend]:
        if self._seg is None or segment == self._seg:
            return []
        out = [PlanSend(self._seg[0], self._seg[1], ())]
        self._seg, self._sent = None, None
        return out

    def on_tick(self, segment: Segment | None, now: float) -> list[PlanSend]:
        """주기마다: 구간이 끝났으면 빈 보고, 새 길이 오지 않아도 다시 알릴 때가 되면 마지막 길."""
        out = self.on_segment(segment)
        if (self._seg is not None and segment == self._seg
                and 0.0 < self.p.refresh_s <= now - self._told):
            self._told = now
            out.append(PlanSend(segment[0], segment[1], tuple(self._sent.points)))
        return out

    def on_path(self, segment: Segment | None, points: Sequence[Point], now: float,
                target: Point | None = None) -> list[PlanSend]:
        out = self.on_segment(segment)
        if segment is None or len(points) < 2:
            return out
        if target is not None and math.dist(points[-1], target) > END_M:
            return out
        if segment == self._seg:
            if now - self._at < self.p.min_period_s:
                return out
            due = 0.0 < self.p.refresh_s <= now - self._told
            if not due and not _moved(points, self._sent, self.p.change_m):
                return out
        self._seg, self._sent, self._at, self._told = segment, Polyline(points), now, now
        return out + [PlanSend(segment[0], segment[1], tuple(points))]
