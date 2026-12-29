# ---- Nav2 NavigateToPose goal 기록과 진행 감시 ----
from __future__ import annotations

import math
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field

from pode_fsm.geometry import Point, Pose

# ---- 주행 모드 상수와 NavGoal 명령, 기록 자료형 ----
MODE_FOLLOW_PATH = "follow_path"
MODE_NAV_GOAL = "nav_goal"
MODES = ("", MODE_FOLLOW_PATH, MODE_NAV_GOAL)


@dataclass(frozen=True)
class SendNavGoal:
    seq: int
    pose: Pose


@dataclass(frozen=True)
class CancelNavGoal:
    pass


@dataclass
class NavGoal:
    goal_id: Hashable
    target_id: str
    target: Pose
    since: float
    seq: int = 0
    distance: float = 0.0
    far_successes: int = 0
    anchor: Point | None = None
    anchor_at: float = 0.0
    turn_yaw: float | None = None
    turn_pending: float = 0.0
    turned_at: float = 0.0
    turn_net: float = 0.0  # 마지막 이동 뒤 돈 각(부호 있음)
    turn_far: float = 0.0  # 그중 가장 크게 돈 각
    turn_from: float | None = None  # 한쪽 회전을 처음 진행으로 친 시각
    blocked: bool = False
    held_at: Point | None = None  # 보고용 막힘을 켠 자리
    trail: list[Point] = field(default_factory=list)
    driven: float = 0.0


# ---- 자세에서 방향 꺼내기 ----
def _yaw_of(pose: Sequence[float] | None) -> float | None:
    return float(pose[2]) if pose is not None and len(pose) > 2 else None


# ---- NavGoal 전송, 취소, 진행 중 goal 관리 ----
class NavGoals:
    def __init__(self, blocked_after_s: float, progress_m: float, result_grace_s: float,
                 turn_step_rad: float = 0.0, turn_window_s: float = 0.0,
                 unblock_m: float = 0.0, one_way: bool = False, one_way_step_rad: float = 0.05):
        self.blocked_after_s = blocked_after_s
        self.one_way = one_way
        self.one_way_step_rad = one_way_step_rad
        self.unblock_m = unblock_m
        self.progress_m = progress_m
        self.result_grace_s = result_grace_s
        self.turn_step_rad = turn_step_rad
        self.turn_window_s = turn_window_s
        self._seq = 0
        self._live: dict[int, float] = {}
        self._uncancelled: set[int] = set()

    def send(self, g: NavGoal, now: float, pose: Sequence[float] | None) -> list:
        self._seq += 1
        g.seq, g.distance, g.blocked, g.held_at = self._seq, 0.0, False, None
        g.anchor = (float(pose[0]), float(pose[1])) if pose is not None else None
        g.anchor_at = now
        self._reset_turn(g, now, _yaw_of(pose))
        self._live[g.seq] = math.inf
        self._uncancelled.add(g.seq)
        return [SendNavGoal(g.seq, g.target)]

    def stop(self) -> list:
        if not self._uncancelled:
            return []
        self._uncancelled.clear()
        return [CancelNavGoal()]

    # 주행만 멈춘다: goal은 열어 두고, 늦게 오는 옛 결과는 새 seq와 달라 흘려보낸다
    def pause(self, g: NavGoal) -> list:
        cmds = self.stop()
        self._seq += 1
        g.seq = self._seq
        return cmds

    def forget(self, seq: int) -> None:
        self._live.pop(seq, None)
        self._uncancelled.discard(seq)

    def cancel_accepted(self, seq: int, now: float) -> None:
        if self._live.get(seq) == math.inf:
            self._live[seq] = now + self.result_grace_s

    def busy(self, now: float) -> bool:
        for seq, until in list(self._live.items()):
            if now >= until:
                del self._live[seq]
        return bool(self._live)

    # ---- 제자리 정체 감시와 남은 거리 계산 ----
    def watch(self, g: NavGoal, now: float, pose: Sequence[float] | None) -> None:
        if pose is None or g.seq == 0:
            return
        here = (float(pose[0]), float(pose[1]))
        yaw = _yaw_of(pose)
        moved = g.anchor is None or math.dist(here, g.anchor) >= self.progress_m
        if moved:
            g.anchor, g.anchor_at, g.blocked = here, now, False
            self._reset_turn(g, now, yaw)
        self._watch_hold(g, here)
        if moved:
            return
        self._count_turn(g, now, yaw)
        # 긴 시계는 이동만 본다: 관제 멈춤 감시(stall_s)보다 먼저 BLOCKED를 내야 한다
        if now - g.anchor_at >= self.blocked_after_s:
            self.mark_blocked(g, here)

    # ---- 마지막 진행 시각: 예전 규칙은 이동만, 한쪽 회전 규칙은 이동과 회전 ----
    def progress_at(self, g: NavGoal) -> float:
        return max(g.anchor_at, g.turned_at) if self.one_way else g.anchor_at

    @staticmethod
    def _reset_turn(g: NavGoal, now: float, yaw: float | None) -> None:
        g.turned_at, g.turn_yaw, g.turn_pending = now, yaw, 0.0
        g.turn_net = g.turn_far = 0.0
        g.turn_from = None

    # ---- 막힘 표시와 보고용 막힘 유지: 막힌 자리에서 unblock_m 벗어나야 보고를 끈다 ----
    @staticmethod
    def mark_blocked(g: NavGoal, here: Point | None) -> None:
        if not g.blocked:
            g.held_at = here
        g.blocked = True

    def _watch_hold(self, g: NavGoal, here: Point) -> None:
        if g.held_at is None or g.blocked:
            return
        if math.dist(here, g.held_at) >= max(self.unblock_m, self.progress_m):
            g.held_at = None

    # ---- 움직인 뒤 잠깐의 제자리 회전을 기록 ----
    def _count_turn(self, g: NavGoal, now: float, yaw: float | None) -> None:
        if self.turn_step_rad <= 0.0 or yaw is None:
            return
        if self.one_way:
            self._count_one_way_turn(g, now, yaw)
            return
        if g.turn_yaw is not None:
            g.turn_pending += abs(math.remainder(yaw - g.turn_yaw, math.tau))
        g.turn_yaw = yaw
        if g.turn_pending >= self.turn_step_rad and now - g.anchor_at <= self.turn_window_s:
            g.turned_at, g.turn_pending = now, 0.0

    # ---- 한쪽 회전: 순회전 크기가 최대를 넘을 때만 진행. 좌우 흔들기 · 반 바퀴 넘는 회전은 아님 ----
    def _count_one_way_turn(self, g: NavGoal, now: float, yaw: float) -> None:
        if g.turn_yaw is not None:
            g.turn_net += math.remainder(yaw - g.turn_yaw, math.tau)
        g.turn_yaw = yaw
        far = abs(g.turn_net)
        if g.turn_far >= math.pi or far < g.turn_far + self.one_way_step_rad:
            return
        g.turn_far = far
        if g.turn_from is None:
            g.turn_from = now
        # 창은 회전을 처음 센 때부터 잰다
        if now - g.turn_from <= self.turn_window_s:
            g.turned_at = now

    @staticmethod
    def distance_remaining(g: NavGoal, pose: Sequence[float] | None) -> float:
        if g.distance > 0.0 or pose is None:
            return g.distance
        return math.dist(pose[:2], g.target[:2])
