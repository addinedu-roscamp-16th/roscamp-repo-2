# ---- Nav2 goal 주행 중 길 만들기 실패 재시도 믹스인(plan_fail_retry) ----
from __future__ import annotations

import math
from collections.abc import Sequence

from pode_fsm.backup import NAV2_COLLISION_AHEAD, CancelBackUp
from pode_fsm.nav_goal import NavGoal
from pode_fsm.plan_retry import BACK_UP, GIVE_UP, WAIT
from pode_fsm.records import Recovery
from pode_fsm.yield_nav import PENDING

BACKUP_STEP_M, BACKUP_MIN_M = 0.02, 0.04  # 거절되면 줄이는 폭과 가장 짧은 후진
STOOD_M = 0.01  # 이보다 덜 움직였으면 후진을 시작도 못 한 것


class PlanRetryMoves:
    # ---- planner 결과 하나: 이어서 실패하면 멈추고 물러나거나 기다린다 ----
    def plan_result(self, ok: bool, now: float, pose: Sequence[float] | None,
                    own_blocked: bool) -> list:
        t, g, r = self._plan_retry, self._active, self._recovery
        if t is None or pose is None or not isinstance(g, NavGoal) or g.seq == 0:
            return []
        if self._hold is not None:
            return []  # 사람 앞에서 멈춘 goal의 결과
        if r is not None and r.backup_seq is not None:
            return []  # 멈추거나 기다리거나 물러나는 중에 온 옛 결과
        if ok:
            t.ok()
            if r is not None and r.plan:
                self._recovery = None
            return []
        if t.spent or not t.failed(pose):
            return []  # 한도를 다 쓴 자리에서는 스위치가 꺼진 것과 같다
        step = t.next(own_blocked)
        if step == GIVE_UP:
            # goal은 그대로 둔다: 장애물이 없어지면 Nav2가 다시 짜서 가고, 아니면 Nav2가 끝낸다
            self._recovery = None
            self._goals.mark_blocked(g, (float(pose[0]), float(pose[1])))
            return []
        if r is not None and not r.plan and r.wait_until is not None:
            self._refund_attempt()  # 교착 처리가 막 기다리던 참이면 그 시도는 쓰지 않은 것
        self._recovery = Recovery(
            stuck_s=0.0, local=True, plan=True, stood_since=now,
            backup_seq=PENDING, backup_since=now,
            backup_m=self.p.plan_fail_backup_m if step == BACK_UP else 0.0,
            wait_until=now + self.p.plan_fail_wait_s if step == WAIT else None)
        return self._goals.stop()

    # ---- 뒤가 좁아 거절된 후진은 줄여서 다시 청한다(Nav2는 청한 거리가 다 비어야 떠난다) ----
    def _plan_backup_shorter(self, r: Recovery, outcome: str, code: int, now: float,
                             pose) -> list | None:
        """다시 청할 후진 명령. 조금이라도 물러났거나 더 줄일 수 없으면 None."""
        left = r.backup_m - BACKUP_STEP_M
        if (outcome != "aborted" or code != NAV2_COLLISION_AHEAD or left < BACKUP_MIN_M - 1e-9
                or pose is None or r.backup_from is None
                or math.dist(pose[:2], r.backup_from) >= STOOD_M):
            return None
        r.backup_m = left
        return self._nav_backup(r, now)

    # ---- 기다림이 끝나거나 후진이 끝나면 같은 goal을 다시 보낸다 ----
    def _watch_plan_retry(self, now: float, g: NavGoal, pose, speed) -> list:
        r = self._recovery
        if r.backup_seq is None:
            if now - r.follow_since >= self.p.blocked_after_s:
                self._recovery = None  # planner가 답이 없다: 평소 막힘 감시에 맡긴다
            return []
        if r.wait_until is not None:
            if now < r.wait_until:
                return []
            r.wait_until = None
            return self._nav_follow_again(g, r, now, pose)
        if r.backup_seq == PENDING:
            if self._motion_ended(now, speed):
                r.backup_from = (float(pose[0]), float(pose[1]))
                return self._nav_backup(r, now)
            if now - r.backup_since >= self.p.retreat_stop_wait_s:
                return self._nav_follow_again(g, r, now, pose)
            return []
        if now - r.backup_since < self.p.backup_time_allowance_s + self.p.backup_result_grace_s:
            return []
        self._backup_running = False
        return [CancelBackUp()] + self._nav_follow_again(g, r, now, pose)
