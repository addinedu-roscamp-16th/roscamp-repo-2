# ---- Nav2 goal 주행 중 로봇단 교착 처리 믹스인 ----
from __future__ import annotations

import math
from collections.abc import Sequence

from pode_fsm.backup import CancelBackUp
from pode_fsm.local_yield import extend_trail, straight_back_m
from pode_fsm.nav_goal import NavGoal
from pode_fsm.records import Recovery

# ---- 궤적 기록 간격과 후진 대기 표시 상수 ----
TRAIL_STEP_M = 0.02
TRAIL_KEEP_M = 0.5
PENDING = 0


# ---- NavGoal 정체 감시와 양보 단계 진행 ----
class NavYield:
    def _watch_nav_yield(self, now: float, g: NavGoal, pose, speed) -> list:
        if pose is None or g.seq == 0:
            return []
        # ---- 궤적 기록과 정체 시 양보 시작 ----
        r = self._recovery
        if r is None or r.backup_seq is None:
            g.driven += extend_trail(g.trail, pose, TRAIL_STEP_M, TRAIL_KEEP_M)
        if r is None:
            stalled = now - max(g.anchor_at, g.turned_at) >= self.p.block_report_s
            if stalled and not g.blocked and self._can_recover(pose):
                self._count_attempt(pose)
                g.held_at = None
                self._recovery = Recovery(
                    stuck_s=math.dist(pose[:2], g.target[:2]), local=True,
                    wait_until=now + self.p.local_wait_s, stood_since=self._goals.progress_at(g))
            return []
        # ---- 오래 막히면 포기, 대기 단계에서 진행 확인 후 후진 준비 ----
        if not r.local:
            return []
        if now - r.stood_since >= self.p.blocked_after_s:
            return self._nav_yield_blocked(g, now, pose)
        if r.wait_until is not None:
            if self._goals.progress_at(g) > r.stood_since:
                if g.anchor_at <= r.stood_since:
                    # 회전으로 풀림: 양보 한 번을 쓰지 않은 것으로 돌린다(다시 서면 다시 대기)
                    self._refund_attempt()
                self._recovery = None
                return []
            if now < r.wait_until:
                return []
            r.wait_until = None
            d = self._nav_backup_m(g, pose) if self._backs_up(self._ray(pose), now) else 0.0
            if d < self.p.backup_min_m:
                return self._nav_yield_blocked(g, now, pose)
            r.backup_seq, r.backup_since, r.backup_m = PENDING, now, d
            return self._goals.stop()
        # ---- 후진 단계: 멈춤 뒤 후진, 시간 초과 처리 ----
        if r.backup_seq == PENDING:
            if self._motion_ended(now, speed):
                return self._nav_backup(r, now)
            if now - r.backup_since >= self.p.retreat_stop_wait_s:
                return self._nav_yield_blocked(g, now, pose)
            return []
        if r.backup_seq is not None:
            limit = self.p.backup_time_allowance_s + self.p.backup_result_grace_s
            if now - r.backup_since < limit:
                return []
            self._backup_running = False
            return [CancelBackUp()] + self._nav_follow_again(g, r, now, pose)
        # ---- 재주행 단계: 통과 확인과 다시 막힘 판정 ----
        if math.dist(pose[:2], g.target[:2]) <= r.stuck_s - self.p.recovery_pass_m:
            self._recovery = None
            return []
        if (now - self._goals.progress_at(g) >= self.p.block_report_s
                and now - r.follow_since >= self.p.block_report_s):
            return self._nav_yield_blocked(g, now, pose)
        return []

    # ---- 앞쪽 검사 선과 후진 거리 계산 ----
    def _ray(self, pose: Sequence[float]) -> list:
        n = max(1, math.ceil(self.p.block_lookahead_m / 0.05))
        c, s = math.cos(pose[2]), math.sin(pose[2])
        return [(pose[0] + c * self.p.block_lookahead_m * i / n,
                 pose[1] + s * self.p.block_lookahead_m * i / n) for i in range(n + 1)]

    def _nav_backup_m(self, g: NavGoal, pose: Sequence[float]) -> float:
        keep = self.p.release_distance_m + self.p.backup_margin_m
        straight = straight_back_m(g.trail, pose, self.p.local_backup_m,
                                   self.p.backup_lateral_limit_m)
        return max(0.0, min(straight, g.driven - keep))

    # ---- 후진 보내기와 끝난 뒤 goal 다시 보내기 ----
    def _nav_backup(self, r: Recovery, now: float) -> list:
        return self._send_backup(r, now, r.backup_m)

    def _nav_follow_again(self, g: NavGoal, r: Recovery, now: float, pose) -> list:
        r.backup_seq, r.follow_since = None, now
        return self._goals.send(g, now, pose)

    def _nav_backup_result(self, g: NavGoal, now: float, pose) -> list:
        self._backup_running = False
        return self._nav_follow_again(g, self._recovery, now, pose)

    # ---- 양보 포기하고 막힘 표시 ----
    def _nav_yield_blocked(self, g: NavGoal, now: float, pose) -> list:
        r, cmds = self._recovery, []
        if r.backup_seq is not None:
            if self._backup_running:
                self._backup_running = False
                cmds.append(CancelBackUp())
            cmds += self._goals.send(g, now, pose)
        self._recovery = None
        here = (float(pose[0]), float(pose[1])) if pose is not None else None
        self._goals.mark_blocked(g, here)
        return cmds
