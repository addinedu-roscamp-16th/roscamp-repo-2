"""Nav2가 길을 못 만드는 고장(no_plan)과 실물 pode_fsm의 재시도(plan_fail_retry) 흉내. ROS를 쓰지 않는다.

물러날지 기다릴지 포기할지는 실물과 같은 코드(pode_fsm.plan_retry)가 정한다. 여기서는 그 시간과 움직임만 흉내 낸다.
끔이면 실물의 지금 동작이다: 서서 다시 짜다가 BT_GIVE_UP_S 뒤 NAV_ABORTED(관제가 goal을 바꿔도 이어 센다).
"""
from __future__ import annotations

import math

from pode_fsm.params import FsmParams
from pode_fsm.plan_retry import BACK_UP, GIVE_UP, WAIT, PlanRetry, RetryLimits

BT_GIVE_UP_S = 25.0  # 12-14 실물 pode3: 첫 실패부터 NAV_ABORTED까지
OWN_CELL_M = 0.08  # own_cell 고장은 선 자리에서 이만큼 벗어나면 풀린다
RETRY = "retry"
STEP_NAMES = {BACK_UP: "backup", WAIT: "wait", RETRY: RETRY}  # RobotState.local_yield와 같은 글


class NoPlan:
    """한 로봇의 길 만들기 실패. 노드는 nav_goal 조각을 달리는 매 틱 step()을 부른다."""

    def __init__(self, retry: bool, params: FsmParams | None = None):
        self.p = params or FsmParams()
        self.retry = PlanRetry(RetryLimits(self.p.plan_fail_count, self.p.plan_fail_max,
                                           self.p.recovery_reset_m)) if retry else None
        self.doing = ""  # "", back_up, wait, retry
        self.until = self.left = 0.0
        self._nav = None  # 지금 조각(NavGoalDrive)
        self._since: float | None = None  # BT가 처음 실패한 시각
        self._fault = None
        self._at = (0.0, 0.0)  # 고장을 처음 만난 자리
        self._left_cell: set[int] = set()

    @property
    def reports(self) -> str:
        """RECOVERING으로 알릴 단계. 빈 글이면 재시도 중이 아니다."""
        return STEP_NAMES.get(self.doing, "")

    def active(self, fault, here) -> bool:
        """길이 없는가. own_cell이면 벗어난 뒤로는 없는 고장이다."""
        if fault is None or id(fault) in self._left_cell:
            self._fault = None
            return False
        if self._fault is not fault:
            self._fault, self._at = fault, here
        if fault.own_cell and math.dist(here, self._at) >= OWN_CELL_M:
            self._left_cell.add(id(fault))
            return False
        return True

    def holds(self, t: float, dt: float, nav, motion) -> bool:
        """멈춰 기다리거나 물러나는 중이면 True(Nav2 goal이 없다)."""
        if nav is not self._nav:
            self._nav, self.doing = nav, ""  # 새 goal이 오면 하던 일을 멈춘다. 쓴 횟수는 남는다
            if self.retry is not None:
                self.retry.ok()
        if self.retry is None:
            return False
        self.retry.moved((motion.x, motion.y))
        if self.doing == BACK_UP:
            d = min(self.p.backup_speed_mps * dt, self.left)
            motion.x -= d * math.cos(motion.yaw)
            motion.y -= d * math.sin(motion.yaw)
            self.left -= d
            if self.left > 1e-9:
                return True
        elif self.doing != WAIT:
            return False
        elif t < self.until - 1e-9:
            return True
        self.doing, self._since = RETRY, None
        nav.again(t, (motion.x, motion.y))
        return False

    def planned(self, t: float, nav, motion, found: bool, fault) -> bool:
        """길 만들기 한 번의 결과. True면 이 goal을 NAV_ABORTED로 끝낸다.

        fault: 지금 걸린 no_plan 고장. None이면 다른 로봇 때문이라 BT 흉내로 끝내지 않는다."""
        if found:
            self._since = None
            if self.retry is not None:
                self.retry.ok()
                self.doing = ""
            return False
        if fault is None:
            self._since = None
        elif self._since is None:
            self._since = t
        elif t - self._since >= BT_GIVE_UP_S - 1e-9:
            self._since = None
            return True
        if self.retry is None or self.retry.spent or not self.retry.failed(
                (motion.x, motion.y)):
            return False
        step = self.retry.next(fault is not None and fault.own_cell)
        self.doing = "" if step == GIVE_UP else step
        if step == GIVE_UP:
            nav.held_at = (motion.x, motion.y)  # 막힘을 알리고 goal은 둔다
            return False
        self.until, self.left = t + self.p.plan_fail_wait_s, self.p.plan_fail_backup_m
        return False
