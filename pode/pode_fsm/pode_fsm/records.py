# ---- 상태 기계 내부 goal 기록 자료형 ----
from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass

from pode_fsm.geometry import Polyline, Pose


# ---- 경로 이동 goal 기록(Move) ----
@dataclass
class Move:
    goal_id: Hashable
    target_id: str
    target: Pose
    route: Polyline
    s: float = 0.0
    s_start: float = 0.0
    final_goal: bool = True
    seq: int = 0
    sent: Polyline | None = None
    sent_from: float = 0.0
    sent_lead: float = 0.0
    nav_running: bool = False
    last_send: float = 0.0
    far_successes: int = 0
    waiting_since: float | None = None
    blocked_since: float | None = None
    handover_since: float | None = None
    free_heading: bool = False
    resends: int = 0  # 피드백이 없어 다시 보낸 수


# ---- 복구 진행 기록과 도킹 goal 기록 ----
@dataclass
class Recovery:
    stuck_s: float
    backup_seq: int | None = None
    backup_since: float = 0.0
    follow_since: float = 0.0
    local: bool = False
    wait_until: float | None = None
    stood_since: float = 0.0
    backup_m: float = 0.0
    plan: bool = False  # 길 만들기 실패 재시도
    backup_from: tuple | None = None  # 후진을 청한 자리


@dataclass
class Dock:
    goal_id: Hashable
    dock_id: str
