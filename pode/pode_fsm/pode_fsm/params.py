# ---- 상태 기계 설정값 정의 ----
from __future__ import annotations

from dataclasses import dataclass

COMM_LOSS_POLICIES = ("stop", "base_end")


# ---- 주행, 막힘, 후진, 복구, 양보 설정 기본값 ----
@dataclass(frozen=True)
class FsmParams:
    arrival_tolerance_m: float = 0.15
    connect_tolerance_m: float = 0.15
    refresh_within_m: float = 0.15
    refresh_every_s: float = 0.5
    heartbeat_timeout_s: float = 1.5
    comm_loss_policy: str = "stop"
    stopped_speed_mps: float = 0.02
    stopped_turn_rps: float = 0.1
    block_report_s: float = 1.0
    block_clear_s: float = 1.0
    unblock_m: float = 0.15  # 막힌 자리에서 이만큼 벗어나야 BLOCKED 해제(추정)
    unblock_clear_s: float = 3.0  # 경로 모드: 물체가 이만큼 계속 안 보여도 해제(추정)
    block_lookahead_m: float = 0.5
    block_timeout_s: float = 90.0
    block_sample_m: float = 0.02
    path_step_m: float = 0.05
    turn_radius_m: float = 0.10
    join_min_off_m: float = 0.02
    join_slope: float = 3.0
    far_success_limit: int = 3
    track_back_m: float = 0.2
    track_ahead_m: float = 1.0
    recovery_attempts: int = 2
    backup_max_m: float = 0.15
    release_distance_m: float = 0.2
    backup_margin_m: float = 0.03
    backup_min_m: float = 0.02
    backup_lateral_limit_m: float = 0.03
    backup_speed_mps: float = 0.08
    backup_time_allowance_s: float = 5.0
    retreat_stop_wait_s: float = 3.0
    reverse_speed_mps: float = 0.05
    backup_result_grace_s: float = 2.0
    nav_result_grace_s: float = 2.0
    recovery_pass_m: float = 0.05
    recovery_timeout_s: float = 10.0
    recovery_reset_m: float = 0.3
    horizon_decel_mps2: float = 0.25
    horizon_min_mps: float = 0.05
    horizon_cap_mps: float = 0.12
    horizon_latency_s: float = 0.3
    blocked_after_s: float = 10.0
    nav_progress_m: float = 0.05
    nav_turn_progress_rad: float = 0.2
    nav_turn_window_s: float = 4.0
    nav_turn_one_way: bool = True  # 한쪽으로 꾸준히 돈 회전만 진행(반 바퀴까지). False면 예전 규칙
    nav_turn_one_way_step_rad: float = 0.05
    local_yield: bool = True
    local_wait_s: float = 2.0
    local_backup_m: float = 0.10
    local_peer_near_m: float = 0.20
    peers_timeout_s: float = 3.0
    # 닿기 전 양보: 상대 로봇이 앞길 가까이에서 다가오면 낮은 쪽(청소 로봇은 늘 낮음)이 선다. 기본 끔
    early_yield: bool = False
    early_yield_ahead_m: float = 0.60  # 앞길에서 이만큼 안(길 따라)의 상대만 본다
    early_yield_corridor_m: float = 0.20  # 길 가운데 선에서 상대 중심까지(local_peer_near_m과 같음)
    early_yield_window_s: float = 1.0  # 다가옴을 재는 시간 폭
    early_yield_close_m: float = 0.02  # 그 사이 상대가 내 자리에 이만큼 넘게 다가와야 다가옴
    early_yield_wait_s: float = 5.0  # 서 있는 상한. 지나면 다시 가고, 막히면 지금 양보가 잇는다
    early_yield_clear_s: float = 1.0  # 상대가 앞길에서 이만큼 계속 없으면 다시 간다
    follow_lost_detect_s: float = 1.0  # 수락 뒤 피드백 · 결과 없이 이만큼이면 H2 기록(0이면 감지 끔)
    follow_watch_s: float = 0.0  # 수락 뒤 피드백 · 결과 없이 이만큼이면 다시 보냄(0이면 끔)
    follow_resend_max: int = 2  # 한 목표에 다시 보내기 상한
    plan_fail_retry: bool = False  # Nav2가 길을 못 만들면 물러나거나 기다렸다 다시 짠다
    plan_fail_count: int = 2  # 이어서 이만큼 실패하면 나선다
    plan_fail_backup_m: float = 0.10  # 상한. 관제가 놓은 구역에 몸이 들지 않게 0.12 이하로
    plan_fail_wait_s: float = 3.0
    plan_fail_max: int = 3  # 기다렸다 다시 짜는 상한

    # ---- 통신 끊김 정책 값 검사 ----
    def __post_init__(self):
        if self.comm_loss_policy not in COMM_LOSS_POLICIES:
            raise ValueError(f"comm_loss_policy must be one of {COMM_LOSS_POLICIES}, "
                             f"got {self.comm_loss_policy!r}")
