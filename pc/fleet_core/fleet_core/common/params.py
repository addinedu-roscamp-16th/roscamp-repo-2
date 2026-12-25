# ---- 운영 파라미터 정의와 파일에서 읽기 ----
from __future__ import annotations

import math
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml

DEFAULT_PARAMS = Path(__file__).parents[1] / "data" / "fleet_params.yaml"
COMM_LOSS_POLICIES = ("stop", "base_end")
# 청소 로봇 겹침 검사 대상: 전부, 가까운 앞쪽만, 끔
CLEAN_CHECK_MODES = ("all", "ahead", "off")
# clean_avoid가 켜져 있어야 하는 앞 막힘 검사 스위치(12-17)
CLEAN_AVOID_MORE = ("clean_avoid_near_shelf", "clean_avoid_edge", "clean_avoid_hold", "clean_avoid_sweep")
# yaml에 없어도 되는 키(zone_clear_m 0이면 footprint_radius_m + release_margin_m)
OPTIONAL = frozenset({"zone_clear_m", "clean_edge_every", "clean_max_laps",
                       "clean_wait_run_mode", "clean_wait_first_order", "clean_order_delay_s",
                       "clean_band_from_plan", "clean_plan_max_age_s", "clean_plan_off_m",
                       "skip_cancel_before_move", "eta_from_plan",
                       "eta_expected_wait", "person_wait_s",
                       "clean_yield_eta_s", "merge_slowdown", "merge_min_speed_mps", "merge_zone_m",
                       "clean_hold_eta", "clean_hold_eta_s",
                       "clean_no_prewait", "clean_yield_fast", "clean_yield_budget_s", "clean_close_on_pose",
                       "clean_close_margin_m", "clean_close_skip_dock", "clean_home_meet", "start_settle_s",
                       "clean_conflict_skip_start",
                       "clean_yield_band_ahead", "clean_yield_margin_zero",
                       "clean_rejoin_check", "clean_rejoin_min_m",
                       "queue_spot_wait", "queue_spot_soon_s", "queue_spot_wait_max_s",
                       "swap_timeout_by_arm", "report_retry_max_s",
                       "clean_edge_corner_radius_m", "dock_exit_replan", "keepout_backout", "clean_avoid",
                       "clean_avoid_look_m", "clean_avoid_margin_m", "clean_avoid_map_age_s",
                       "clean_avoid_known_m",
                       "clean_avoid_costmap_topic", "clean_avoid_detour_half_m",
                       *CLEAN_AVOID_MORE, "clean_private_leave", "clean_private_goal_m",
                       "clean_share", "clean_share_width_m", "clean_share_band_m", "clean_share_ahead_m",
                       "clean_edge_gap_m", "clean_edge_end_in_m",
                       "clean_route_legs", "clean_wait_near_m", "clean_skip_parked",
                       "clean_nav2_avoid", "clean_trim_parked", "clean_avoid_remember", "clean_home_dock",
                       "eta_profile", "stand_kinds", "stand_enabled", "stand_timeout_s"})
# 0이 '끔'인 키. 다른 시간·거리 키는 0보다 커야 한다
ZERO_MEANS_OFF = frozenset({"zone_clear_m", "idle_watch_s", "silent_limit_s", "start_limit_s",
                            "battery_low_pct", "nav_pass_m", "nav_turn_rps",
                            "clean_edge_corner_radius_m", "clean_avoid_detour_half_m",
                            "clean_wait_near_m", "clean_yield_eta_s", "clean_private_goal_m",
                            "clean_edge_gap_m", "clean_edge_end_in_m", "clean_close_margin_m",
                            "start_settle_s", "clean_order_delay_s"})
# ETA 프로필: Nav2 controller에 따라 달라지고 ETA에만 쓰는 값. 맨 위 키가 기본 프로필 rpp의 값이고,
# 다른 프로필(eta_profiles)은 이 키만 덮는다. 설명과 controller가 바뀔 때 할 일은 docs/eta_profile.md
ETA_PROFILE_KEYS = ("nav_eta_speed_ratio", "nav_turn_rps", "nav_goal_tolerance_m")
BASE_ETA_PROFILE = "rpp"
# 값의 단위를 나타내는 키 끝말
MEASURE_SUFFIXES = ("_s", "_m", "_mps", "_rps", "_pct", "_deg")
# Pode 기본 blocked_after_s(계약에 없어 값을 따로 적는다)
ROBOT_BLOCKED_AFTER_S = 10.0
# 상태 보고 주기와 두 쪽 진전 측정 차이에 대한 여유
BLOCKED_REPORT_MARGIN_S = 2.0
# IR-41: 보고·취소를 다시 보낼 때 간격을 ±20% 무작위로 늘이고 줄인다
RETRY_JITTER = 0.2
# IR-40 표: Report* 응답 한도. 이보다 오래 답이 없는 요청만 클라이언트가 버린다(IR-41)
REPORT_REPLY_LIMIT_S = 3.0


# ---- FleetParams: 운영 파라미터 목록 ----
@dataclass(frozen=True)
class FleetParams:
    basket_capacity: int
    robot_radius_m: float
    release_margin_extra_m: float
    release_distance_m: float
    release_confirm_samples: int
    lane_error_warn_m: float
    move_retry_limit: int
    move_retry_wait_s: float
    arrival_tolerance_m: float
    arrival_settle_s: float
    startup_wait_s: float
    comm_timeout_s: float
    heartbeat_period_s: float
    heartbeat_timeout_s: float
    recover_check_s: float
    arm_cancel_wait_s: float
    robot_timeout_settle_s: float
    arm_retry_wait_s: float
    fill_timeout_s: float
    swap_timeout_s: float
    cancel_retry_s: float
    cancel_warn_after: int
    report_retry_s: float
    zone_wait_warn_s: float
    deadlock_grace_s: float
    score_same_call: float
    score_distance_weight: float
    priority_at_station: int
    priority_has_cargo: int
    input_pose_margin_m: float = 1.0
    stall_s: float = 12.0
    stall_move_m: float = 0.05
    dock_stall_s: float = 130.0
    blocked_mark_s: float = 10.0
    blocked_timeout_s: float = 60.0
    blocked_reset_m: float = 0.30
    blocked_reset_s: float = 20.0
    idle_watch_s: float = 0.0  # 기록 호환 기본값(파일 값은 따로)
    battery_low_pct: float = 0.0
    battery_charged_pct: float = 80.0
    dispatch_retry_wait_s: float = 2.0
    dispatch_retry_limit: int = 3
    self_recovery_limit_s: float = 45.0
    traffic_mode: str = "zones"
    nav_speed_mps: float = 0.12
    nav_eta_speed_ratio: float = 1.0  # 기록 호환 기본값
    follow_speed_mps: float = 0.12
    retreat_speed_mps: float = 0.05
    nav_pass_m: float = 0.0  # 기록 호환 기본값
    nav_turn_rps: float = 0.0  # 기록 호환 기본값
    nav_goal_tolerance_m: float = 0.05
    footprint_radius_m: float = 0.085
    release_margin_m: float = 0.05
    zone_clear_m: float = 0.0
    node_clear_m: float = 0.20
    lane_follow_gap_s: float = 4.0
    lane_hysteresis_s: float = 5.0
    lane_handover_s: float = 30.0
    dock_wait_estimate_s: float = 30.0
    blocked_retry_s: float = 60.0
    near_m: float = 0.30
    near_stuck_s: float = 5.0
    outside_zone_m: float = 0.05
    outside_zone_samples: int = 5
    pose_jump_window_s: float = 2.0
    pose_jump_m: float = 0.15
    pose_jump_quiet_s: float = 5.0
    redock_wait_s: float = 10.0
    lost_dock_reach_m: float = 0.15
    lost_dock_yaw_deg: float = 15.0
    retreat_clear_m: float = 0.20
    use_order_model: bool = True
    dock_front: bool = True  # 도크 앞 자리에서 마커를 보고 Dock (S7-2). 끄면 도크 자리까지 몰고 간다
    clean_home_dock: bool = False  # 청소 로봇도 집 칸에 마커 도킹으로 들어간다(dock_front일 때만). 끄면 후진 다리
    lookahead_s: float = 2.0
    standby_lookahead_s: float = 0.5
    comm_base_hold_extra_s: float = 3.0
    comm_loss_policy: str = "stop"
    silent_limit_s: float = 0.0  # 기록 호환 기본값
    start_limit_s: float = 0.0  # 기록 호환 기본값
    blocked_by_position: bool = True
    obstacle_look_m: float = 0.30
    check_range_m: float = 0.6
    check_radius_m: float = 0.10
    check_interval_s: float = 5.0
    clear_confirm: int = 2
    blocked_retry_max_s: float = 300.0
    plan_split: bool = False  # 해결안 B: 지도 splits대로 Nav2 goal을 둘로 나눈다. 기록 호환: 끔
    # 도크 출구 계획 실패(12-13): 도크 노드 위에서 계획기 출구 다리가 막히면 그 로봇에게 그 다리만 닫고
    # 표시 · 물러나기 · CheckClear 없이 다른 길로. 기록 호환: 끔
    dock_exit_replan: bool = False
    # 도크로 들어가는 정해진 길에서 막힌 자리가 Nav2 금지 구역 안이면 다른 길 전에 입구까지 되돌아 나온다(D44). 기록 호환: 끔
    keepout_backout: bool = False
    report_max_in_flight: int = 4
    report_retry_max_s: float = 10.0
    clean_reach_m: float = 0.18
    clean_blocked_s: float = 4.0
    clean_retry_s: float = 5.0
    clean_defer_limit: int = 3
    clean_detour_margin_m: float = 0.20
    clean_block_look_m: float = 0.5
    clean_conflict_reach_m: float = 0.18
    clean_hold_check: str = "all"
    clean_base_check: str = "all"
    clean_conflict_ahead_m: float = 1.0
    clean_yield_band_m: float = 0.30
    clean_yield_margin_m: float = 0.05
    # 운반 로봇이 보고한 실제 Nav2 경로로 띠를 그린다
    clean_band_from_plan: bool = True
    clean_plan_max_age_s: float = 60.0
    clean_plan_off_m: float = 0.15
    clean_yield_near_m: float = 0.30
    clean_yield_wait_s: float = 10.0
    clean_stuck_s: float = 5.0
    clean_wait_max_s: float = 10.0
    clean_wait_check_s: float = 1.0
    clean_backup_max_m: float = 0.30
    clean_tuck_rows: int = 3
    clean_tuck_clear_m: float = 0.05
    clean_tuck_wait_s: float = 30.0
    clean_tuck_lane_m: float = 0.30
    clean_edge_every: int = 0  # 이 바퀴 수마다 줄 뒤 가장자리 한 바퀴(계획 6-1). 0이면 끔(기본, 키 없는 옛 파일도)
    # 가장자리 다리의 벽-벽 안쪽 모서리 원호 반지름(coverage.edge_corner_radius_m, gap4 계획 8.2).
    # 0이면 꺾인 점(기본, 키 없는 옛 파일도). 0이 아니면 0.10 ~ 0.15
    clean_edge_corner_radius_m: float = 0.0
    # 가장자리 선에서 몸 옆과 벽 사이 틈(coverage.edge_gap_m). 0이면 coverage 기본 3 cm(기본, 키 없는 옛 파일도).
    # 0이 아니면 0.03 ~ 0.06. 3 cm 선 위 제자리 회전은 몸 가장 먼 꼭짓점이 벽에서 1.5 mm라 닿을 수 있다(12-13 s2 1)
    clean_edge_gap_m: float = 0.0
    # 벽 모서리 바로 뒤에서 끝나는 가장자리 다리의 끝점을 벽에서 이만큼 더 안쪽으로(coverage.edge_end_in_m).
    # 0이면 그대로(기본, 키 없는 옛 파일도). 0이 아니면 0.025 ~ 0.10
    clean_edge_end_in_m: float = 0.0
    # 이만큼 바퀴를 마치면 집에 선다(0이면 끝없이)
    clean_max_laps: int = 0
    # 관제를 켠 뒤 로봇마다 자세 보고가 이만큼(s) 끊기지 않고 이어져야 첫 goal을 보낸다. 30 s가 지나면 알리고
    # 보낸다(progress.py _watch_start). 0이면 바로 보낸다(기본)
    start_settle_s: float = 0.0
    # 켜면 첫 운영 상태(주문 보드)를 받기 전에는 바퀴를 시작하지 않는다
    clean_wait_run_mode: bool = False
    # 켜면 주문판에 첫 주문이 보이기 전에는 바퀴를 시작하지 않는다
    clean_wait_first_order: bool = False
    # clean_wait_first_order가 켜져 있을 때 첫 주문을 본 뒤 이만큼(s) 더 기다렸다가 바퀴를 시작한다
    # (운반 로봇과 함께 나오지 않게). 0이면 바로
    clean_order_delay_s: float = 0.0
    # 켜면 넓은 곳 줄에서 청소 로봇이 앞 띠만 쥐고 운반 로봇은 그 옆으로 지나간다(clean_share). 기본 끔(키 없는 옛 파일도).
    # 넓은 곳: 줄 다리 모든 점의 빈 폭(벽 · 진열대 · keepout · 공유 아닌 구역까지) >= width.
    # 앞 띠: 줄 위 band 폭, 지금 자리부터 ahead 길이. 설계 docs/clean_share_design_2026-12-13.md
    clean_share: bool = False
    clean_share_width_m: float = 0.45
    clean_share_band_m: float = 0.20
    clean_share_ahead_m: float = 0.30
    # 켜면 같은 tick에 새 이동이 바로 이어질 때 그 앞 이동 취소를 보내지 않는다(명령 유실 H1 · H2)
    skip_cancel_before_move: bool = False
    # 켜면 ETA의 nav_goal 첫 조각 남은 거리를 보고받은 경로(move_plan) 길이로 잰다. 기본 켬
    eta_from_plan: bool = True
    # 켜면 로봇이 조각 중간에 서 있는 동안 ETA에 예상 기다림을 더한다(stand_wait.py). 기본 끔
    eta_expected_wait: bool = False
    person_wait_s: float = 3.0  # 사람 앞에서 기다리는 시간(로봇 pode_fsm 사람 모델의 person_wait_s와 같게)
    # 0보다 크면 청소 로봇은 운반 로봇이 만날 자리에 이 시간 안에 올 때만 비킨다. 0이면 끔(기본)
    clean_yield_eta_s: float = 0.0
    # 켜면 곧 빌 도크의 대기 지점 앞 merge_zone_m 안에서만 줄여 서지 않고 들어간다(merge_pace.py). 기본 끔
    merge_slowdown: bool = False
    merge_min_speed_mps: float = 0.05
    merge_zone_m: float = 0.40
    # 켜면 청소 로봇은 남이 쥔 지점이 clean_hold_eta_s보다 늦게 풀릴 줄 앞에 서지 않고, 걸리는 끝을 빼고 닦거나
    # 다음 빈 줄을 먼저 닦는다(clean_hold.py). 기본 끔
    clean_hold_eta: bool = False
    clean_hold_eta_s: float = 5.0
    # 켜면 청소 줄을 운반 로봇이 쥔 지점 · 앞길 · base 때문에 미리 막지 않는다. 운반 로봇이 설 자리(대기 지점,
    # 도크 앞)와 정해진 길로 곧 지날 구간만 비워 두고 가까이 오면 비킨다(clean_prewait.py). 기본 끔
    clean_no_prewait: bool = False
    # 켜면 비킬 자리 후보를 다듬지 않은 칸 길로 고르고 고른 하나만 다듬는다. 한 번 찾는 데 clean_yield_budget_s를
    # 넘기면 그만 찾고 집으로 간다(관제가 한 차례에 오래 멈추지 않게, cleaning.py _clean_yield_leg). 기본 끔
    clean_yield_fast: bool = False
    clean_yield_budget_s: float = 0.3
    # 켜면 운반 로봇이 다가오는지(closes in)를 그 로봇의 새 자세가 들어온 차례에만 다시 판단하고, 아니면 앞
    # 판단을 쓴다(새 자세가 없는 차례에 다시 보냈다 세우기를 되풀이하지 않게, cleaning.py _closes_in). 기본 끔
    clean_close_on_pose: bool = False
    # clean_close_on_pose에서 세운 뒤에는 clean_yield_near_m + 이 값 밖으로 나가거나, 가장 가까웠던 때보다 이 값만큼
    # 멀어지거나, goal이 없어져야 다시 보낸다(자세 흔들림 · 조금씩 다가옴으로 되풀이하지 않게). 0이면 여유 없음
    clean_close_margin_m: float = 0.0
    # 켜면 도킹 중(DOCK goal)인 운반 로봇은 다가오는 로봇으로 보지 않고, clean_yield_near_m 안에서 청소 로봇의
    # 남은 길이 그 로봇 자리나 도크로 들어가는 길에 닿을 때만 선다(12-23 실물에서 줄을 두 번 끊음,
    # cleaning.py _meets_docking). 기본 끔
    clean_close_skip_dock: bool = False
    # 켜면 청소 로봇이 집으로 가는 다리(피난 · 경로 다리)에서도 만남 검사를 하고 만나면 선다. 만남이
    # clean_yield_wait_s 넘게 이어지면 끔처럼 다시 집으로 간다(12-18 box3_1 접촉, cleaning.py _clean_home_meet). 기본 끔
    # clean_close_on_pose와 함께 켠다: 없으면 새 자세가 없는 차례마다 다가옴이 풀려 집 가는 다리를 0.2 s마다 보냈다 거둔다
    clean_home_meet: bool = False
    # 켜면 "곁에 선 로봇" 검사에서 다리 첫 점(청소 로봇 자기 자리)이 이미 clean_conflict_reach_m 안일 때 첫 점으로는
    # 막지 않고, 그 로봇에서 멀어지는 다리인지로 본다(곁에 선 채 남은 줄을 모두 넘기지 않게, cleaning.py _stands_near). 기본 끔
    clean_conflict_skip_start: bool = False
    # 켜면 비킬 자리 후보를 거르는 띠를 운반 로봇의 남은 길 전체가 아니라 곧 지날 앞 띠(_band_ahead: 첫 구간과
    # 그 뒤 clean_conflict_ahead_m)로 줄인다(cleaning.py _clean_yield_leg). 길 검사는 그대로다. 기본 끔
    clean_yield_band_ahead: bool = False
    # 켜면 비킬 자리 후보를 거를 때 띠 밖 여유 clean_yield_margin_m을 0으로 본다(띠 반폭 밖이면 후보).
    # 길 검사(앞 띠 가로지름 · 상대 곁 지남 등)는 그대로다. 기본 끔
    clean_yield_margin_zero: bool = False
    # 켜면 청소 회피의 우회 · 줄 시작까지 가기 · 바퀴 끝 다시 시도를 보내기 전에 복귀점에서 줄 앞(clean_avoid_look_m)을
    # 지금 비용 지도와 앞서 본 물체 칸(avoid_seen)으로 보고, 막혔거나 남은 줄이 clean_rejoin_min_m 이하이면 보내지 않고
    # 건너뜀으로 적는다(clean_avoid.py _rejoin_why). 기본 끔
    clean_rejoin_check: bool = False
    clean_rejoin_min_m: float = 0.10
    # 켜면 출고 같은 줄 아닌 스테이션의 가장 싼 대기 자리를 지나가는 로봇이 곧 비우면
    # 선 자리에서 기다린다(spot_wait.py). 기본 끔
    queue_spot_wait: bool = False
    queue_spot_soon_s: float = 10.0  # 지나가는 로봇이 그 자리에 닿을 ETA가 이 안이면 "곧 비워짐"
    queue_spot_wait_max_s: float = 20.0  # 이만큼 기다려도 안 비면 지금 규칙(다른 자리, 주차)으로
    # 팔 서버 이름(arm_ship) -> swap 제한 시간(s). 없는 팔은 swap_timeout_s. 기본은 비어 있다
    swap_timeout_by_arm: dict = field(default_factory=dict)
    # RL 상품(출고 팔이 세워 싣는 상품) 종류. 이 상품이 든 운반 건은 Pode에 배차하지 않는다(설계 6판 K-2). 빈 목록이면 거르지 않음
    stand_kinds: tuple = ("box_blue",)
    # RL 운영(설계 4-1): 켜면 RL 상품이 든 운반 건을 출고 팔이 세워 싣는다. 켜는 동안 바꾸지 않음. 기본 끔
    stand_enabled: bool = False
    stand_timeout_s: float = 360.0  # StandBox 결과 한도(RL-F7)
    # 켜면 청소 줄 위 장애물을 청소 로봇 Nav2 전역 비용 지도의 치명 칸으로 보고 닿기 전에 멈춘 뒤,
    # 같은 줄에서 장애물 너머 첫 빈자리로 Nav2 다리를 보내 줄을 잇는다(clean_avoid.py). 기본 끔
    clean_avoid: bool = False
    clean_avoid_look_m: float = 0.20  # 로봇 중심에서 다리를 따라 이만큼 앞까지 몸 자리(footprint_radius_m)를 본다
    clean_avoid_margin_m: float = 0.03  # 너머 빈자리: 몸 반지름 + 이만큼 안에 치명 칸이 없어야 한다
    clean_avoid_known_m: float = 0.07  # 진열대 · 벽 · 금지 구역에서 이 안의 치명 칸은 물체로 세지 않는다
    clean_avoid_map_age_s: float = 3.0  # 비용 지도가 이보다 오래되면 피하기를 하지 않는다(지금 흐름)
    clean_avoid_costmap_topic: str = "/{robot}/global_costmap/costmap"  # 관제 노드가 구독할 이름
    # 돌아가는 다리(CLEAN_AVOID_AROUND)의 금지 구역 띠 검사 반폭. 0(기본)이면 다른 우회 띠와 같은
    # footprint_radius_m + clean_detour_margin_m / 2(지금 0.185)를 쓴다. 띠 안 지도 지점 쥐기, 다른 다리 띠,
    # BLOCKED 뒤 우회는 이 값을 쓰지 않는다. 0이 아니면 몸 반지름보다 작게 둘 수 없다
    clean_avoid_detour_half_m: float = 0.0
    # 켜면 청소 로봇의 집 다리(BACK · BACK_NAV)를 운반 로봇처럼 지도 노드 길(route)로 쥐고 Nav2 goal로 보낸다.
    # 남이 쥔 노드는 기다리거나 다른 길로 다시 짠다. 청소 줄과 집 칸 들어가기는 그대로. 기본 끔
    clean_route_legs: bool = False
    # 다음 줄을 막는 지점을 쥔 운반 로봇이 그 지점에서 이 거리(m)보다 멀면 서서 기다리지 않고 뒤의 빈 줄부터 보낸다.
    # 막힌 줄은 맨 앞에 남고, 빈 줄이 없으면 전처럼 기다린다. 0이면 끔(기본)
    clean_wait_near_m: float = 0.0
    # 켜면 줄을 막는 운반 로봇이 주문 없이 주차해 있을 때(PARKED, 주차 칸, 경로 · goal · 배차 · 호출 없음)
    # 기다리지 않고 이 바퀴에서 그 줄을 바로 넘긴다. 기본 끔
    clean_skip_parked: bool = False
    # 켜면 돌아가는 다리를 금지 구역 띠로 거절하지 않고, 줄 시작까지 가는 길이 비용 지도의 물체를 지나면
    # 그 길도 Nav2 goal로 보낸다. 다른 로봇과의 겹침 검사는 그대로. clean_avoid가 켜져 있어야 한다. 기본 끔
    clean_nav2_avoid: bool = False
    # 켜면 clean_skip_parked가 줄을 통째로 넘기기 전에, 주차한 운반 로봇에 걸리는 부분만 다음 바퀴의 빈틈으로
    # 남기고 나머지를 닦는다. clean_skip_parked가 켜져 있어야 한다. 기본 끔
    clean_trim_parked: bool = False
    # 켜면 clean_avoid가 건너뛴 구간을 바퀴 끝에 다시 보냈는데 물체(다른 로봇이 아닌 치명 칸)에 또 막혔을 때
    # 그 구간을 기억하고, 다음 바퀴부터는 그 구간을 뺀 줄을 보낸다. 관제를 다시 띄우거나 reinstate하면 잊는다.
    # clean_avoid가 켜져 있어야 한다. 기본 끔
    clean_avoid_remember: bool = False
    # 앞 막힘 검사의 빈틈 메우기(clean_avoid.py). 모두 clean_avoid가 켜져 있어야 한다. 기본 끔
    # 켜면 진열대 · 벽 · 금지 구역에서 clean_avoid_known_m 안의 치명 칸도, 지도와 라이다가 어긋나는 크기 밖에
    # 잇달아 찍히면 물체로 센다
    clean_avoid_near_shelf: bool = False
    clean_avoid_edge: bool = False  # 켜면 가장자리 다리도 줄 다리처럼 앞을 보고, 물체가 있으면 물러났다가 한 번만 더 간다
    clean_avoid_hold: bool = False  # 켜면 다른 로봇 곁(near_m)의 경계 밖에서 안으로 옮겨 찍힌 물체 칸도 이어 쥔다
    clean_avoid_sweep: bool = False  # 켜면 비키기 다리에서 검사 자리 사이에 쓸린 몸까지 본다
    # 공유 구역이 아닌 지점(W · W_X · O · O_X) 둘레 clean_reach_m 안에 선 청소 로봇이 소리 없이 멈추는 것을 막는다
    # 켜면 다리가 출발 자리보다 다가가지 않는 그런 지점은 쥘 목록에서 뺀다. 기본 끔
    clean_private_leave: bool = False
    # 청소 로봇이 설 자리(줄의 시작과 끝, 비켜 설 자리)를 그런 지점에서 이 거리(m)보다 멀리 둔다.
    # 줄은 그 안에 드는 부분을 뺀다(격자 한 칸도 안 남는 줄은 그대로 둔다). 0이면 끔(기본), 아니면 clean_reach_m 이상
    clean_private_goal_m: float = 0.0
    # ETA_PROFILE_KEYS 값을 고른 프로필 이름(기록용). 값은 load_params가 맨 위 키에 넣는다
    eta_profile: str = BASE_ETA_PROFILE

    # ---- 파라미터 값 검사 ----
    def __post_init__(self):
        # replace() · 직접 생성도 yaml 읽기와 같은 검사 · 변환을 거친다(frozen이라 object.__setattr__)
        object.__setattr__(self, "stand_kinds", _stand_kinds(self.stand_kinds))
        if self.comm_loss_policy not in COMM_LOSS_POLICIES:
            raise ValueError(f"comm_loss_policy must be one of {COMM_LOSS_POLICIES}, "
                             f"got {self.comm_loss_policy!r}")
        if isinstance(self.clean_edge_every, int) and self.clean_edge_every < 0:
            raise ValueError(f"clean_edge_every must be 0 (off) or more, got {self.clean_edge_every}")
        # 로봇이 도는 반지름(약 0.10 ~ 0.12 m)과 덮는 범위(0.15 m에서 0.25 %p 줄어듦) 사이만 받는다
        corner = self.clean_edge_corner_radius_m
        if (isinstance(corner, (int, float)) and not isinstance(corner, bool) and corner != 0
                and not 0.10 <= corner <= 0.15):
            raise ValueError("clean_edge_corner_radius_m must be 0 (off) or in [0.10, 0.15], "
                             f"got {corner!r}")
        # 3 cm보다 좁히지 않고, 6 cm까지는 v7 가장자리 다리 4개가 모두 남는다
        gap = self.clean_edge_gap_m
        if (isinstance(gap, bool) or not isinstance(gap, (int, float)) or not _finite(gap)
                or (gap != 0 and not 0.03 <= gap <= 0.06)):
            raise ValueError(f"clean_edge_gap_m must be 0 (off) or in [0.03, 0.06], got {gap!r}")
        end_in = self.clean_edge_end_in_m
        if (isinstance(end_in, bool) or not isinstance(end_in, (int, float)) or not _finite(end_in)
                or (end_in != 0 and not 0.025 <= end_in <= 0.10)):
            raise ValueError(f"clean_edge_end_in_m must be 0 (off) or in [0.025, 0.10], got {end_in!r}")
        # replace()는 load_params의 타입 검사를 거치지 않으므로 여기서도 본다(NaN · 불리언이면 띠 검사가 비켜 간다)
        half, body = self.clean_avoid_detour_half_m, self.footprint_radius_m
        if (isinstance(half, bool) or not isinstance(half, (int, float)) or not _finite(half)
                or half < 0):
            raise ValueError(f"clean_avoid_detour_half_m must be a finite number >= 0, got {half!r}")
        if (half and isinstance(body, (int, float)) and not isinstance(body, bool)
                and half < body):
            raise ValueError(f"clean_avoid_detour_half_m must be 0 (same as the other detour strips) or "
                             f">= footprint_radius_m {body!r}, got {half!r}")
        if self.clean_nav2_avoid is True and self.clean_avoid is not True:
            raise ValueError("clean_nav2_avoid needs clean_avoid: it uses the same costmap")
        if self.clean_trim_parked is True and self.clean_skip_parked is not True:
            raise ValueError("clean_trim_parked needs clean_skip_parked: it trims the lines that one skips")
        if self.clean_avoid_remember is True and self.clean_avoid is not True:
            raise ValueError("clean_avoid_remember needs clean_avoid: it remembers what that one skips")
        for name in CLEAN_AVOID_MORE:
            if getattr(self, name) is True and self.clean_avoid is not True:
                raise ValueError(f"{name} needs clean_avoid: it widens what that one sees")
        late = self.clean_yield_eta_s
        if (isinstance(late, bool) or not isinstance(late, (int, float)) or not _finite(late)
                or late < 0):
            raise ValueError(f"clean_yield_eta_s must be a finite number >= 0 (0 = off), got {late!r}")
        far, reach = self.clean_private_goal_m, self.clean_reach_m
        if isinstance(far, bool) or not isinstance(far, (int, float)) or not _finite(far) or far < 0:
            raise ValueError(f"clean_private_goal_m must be a finite number >= 0 (0 = off), got {far!r}")
        if far and isinstance(reach, (int, float)) and not isinstance(reach, bool) and far < reach:
            raise ValueError(f"clean_private_goal_m must be 0 (off) or >= clean_reach_m {reach!r}, got {far!r}")
        near = self.clean_wait_near_m
        if (isinstance(near, bool) or not isinstance(near, (int, float)) or not _finite(near)
                or near < 0):
            raise ValueError(f"clean_wait_near_m must be a finite number >= 0 (0 = off), got {near!r}")
        settle = self.start_settle_s
        if (isinstance(settle, bool) or not isinstance(settle, (int, float)) or not _finite(settle)
                or settle < 0):
            raise ValueError(f"start_settle_s must be a finite number >= 0 (0 = off), got {settle!r}")
        margin = self.clean_close_margin_m
        if (isinstance(margin, bool) or not isinstance(margin, (int, float)) or not _finite(margin)
                or margin < 0):
            raise ValueError(f"clean_close_margin_m must be a finite number >= 0 (0 = off), got {margin!r}")
        for name in ("clean_share_width_m", "clean_share_band_m", "clean_share_ahead_m", "clean_yield_budget_s",
                     "clean_rejoin_min_m"):
            value = getattr(self, name)
            if (isinstance(value, (int, float)) and not isinstance(value, bool)
                    and not (_finite(value) and value > 0)):
                raise ValueError(f"{name} must be a finite number above 0, got {value!r}")
        delay = self.clean_order_delay_s
        if (isinstance(delay, bool) or not isinstance(delay, (int, float)) or not _finite(delay)
                or delay < 0):
            raise ValueError(f"clean_order_delay_s must be a finite number >= 0 (0 = at once), got {delay!r}")
        if isinstance(self.clean_max_laps, int) and self.clean_max_laps < 0:
            raise ValueError(f"clean_max_laps must be 0 (no end) or more, got {self.clean_max_laps}")
        for name in ("clean_hold_check", "clean_base_check"):
            if getattr(self, name) not in CLEAN_CHECK_MODES:
                raise ValueError(f"{name} must be one of {CLEAN_CHECK_MODES}, "
                                 f"got {getattr(self, name)!r}")
        ratio = self.nav_eta_speed_ratio
        if (isinstance(ratio, bool) or not isinstance(ratio, (int, float))
                or not _finite(ratio) or not 0.0 < ratio <= 1.0):
            raise ValueError(f"nav_eta_speed_ratio must be a number in (0, 1], got {ratio!r}")
        # 너무 작은 속도는 ETA 나누기를 깨므로 막는다
        speed = self.nav_speed_mps
        if isinstance(speed, (int, float)) and speed > 0.0 and not speed * ratio > 0.0:
            raise ValueError(f"nav_eta_speed_ratio {ratio!r} makes the ETA speed zero")


# ---- 파라미터 파일 읽기 ----
def load_params(path=None) -> FleetParams:
    source = Path(path) if path else DEFAULT_PARAMS
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{source}: expected a mapping of parameters")
    data = apply_eta_profile(data, source)
    names = {f.name for f in fields(FleetParams)}
    missing = sorted(names - OPTIONAL - set(data))
    unknown = sorted(set(data) - names)
    if missing or unknown:
        raise ValueError(f"{source}: missing keys {missing}, unknown keys {unknown}")
    check_types(data, source)
    params = FleetParams(**data)
    check_measures(params, source)
    return params


# ---- ETA 프로필 고르기: eta_profile 값으로 ETA_PROFILE_KEYS를 덮고 eta_profiles는 뺀다 ----
# 고른 프로필에 빈 값(null · 빠짐)이 있으면 rpp 값으로 대신하지 않고 거절한다(잘못된 ETA로 돌지 않게)
def apply_eta_profile(data: dict, source="params") -> dict:
    data = dict(data)
    profiles = data.pop("eta_profiles", {})
    name = data.get("eta_profile", BASE_ETA_PROFILE)
    if not isinstance(profiles, dict) or not all(
            isinstance(k, str) and isinstance(v, dict) for k, v in profiles.items()):
        raise ValueError(f"{source}: eta_profiles must map profile names to their values, "
                         f"got {profiles!r}")
    if BASE_ETA_PROFILE in profiles:
        raise ValueError(f"{source}: eta_profiles must not list {BASE_ETA_PROFILE!r}: "
                         f"its values are the top-level keys {list(ETA_PROFILE_KEYS)}")
    for profile, values in profiles.items():
        extra = sorted(map(str, set(values) - set(ETA_PROFILE_KEYS)))
        if extra:
            raise ValueError(f"{source}: eta_profiles.{profile} may hold only "
                             f"{list(ETA_PROFILE_KEYS)}, got {extra}")
    known = [BASE_ETA_PROFILE, *profiles]
    if not isinstance(name, str) or name not in known:
        raise ValueError(f"{source}: unknown eta_profile {name!r}, known {known}")
    if name == BASE_ETA_PROFILE:
        return data
    values = profiles[name]
    empty = [key for key in ETA_PROFILE_KEYS if values.get(key) is None]
    if empty:
        raise ValueError(f"{source}: eta_profile {name!r} has no value for {empty}: "
                         f"measure and fill them, or pick eta_profile {BASE_ETA_PROFILE!r}")
    data.update(values)
    return data


def _finite(value) -> bool:
    # 실수로 바꿀 수 없는 큰 정수는 유한하지 않은 값으로 본다
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _stand_kinds(value) -> tuple:
    """RL 상품 종류 목록을 tuple[str, ...]로 돌려준다. 목록이 아니거나 빈 글자 · 문자열이 아닌 원소가 있으면 오류."""
    if isinstance(value, (list, tuple)) and all(isinstance(k, str) and k for k in value):
        return tuple(value)
    raise ValueError(f"stand_kinds must be a list of product kinds, got {value!r}")


# ---- 타입 검사: 불리언·문자열은 숫자가 아니고, 실수는 유한 ----
def check_types(data: dict, source="params") -> None:
    for f in fields(FleetParams):
        if f.name not in data:
            continue
        value = data[f.name]
        if f.name == "swap_timeout_by_arm":
            ok = isinstance(value, dict) and all(
                isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)
                and _finite(v) and v > 0 for k, v in value.items())
        elif f.name == "stand_kinds":
            try:
                _stand_kinds(value)
            except ValueError as exc:
                raise ValueError(f"{source}: {exc}") from None
            continue
        elif f.type == "bool":
            ok = isinstance(value, bool)
        elif f.type == "str":
            ok = isinstance(value, str)
        elif f.type == "int":
            ok = isinstance(value, int) and not isinstance(value, bool)
        else:
            ok = (isinstance(value, (int, float)) and not isinstance(value, bool)
                  and _finite(value))
        if not ok:
            raise ValueError(f"{source}: {f.name} must be a finite {f.type}, got {value!r}")
    if data.get("release_confirm_samples", 1) < 1:
        raise ValueError(f"{source}: release_confirm_samples must be >= 1, "
                         f"got {data['release_confirm_samples']!r}")
    if data.get("report_max_in_flight", 1) < 1:
        raise ValueError(f"{source}: report_max_in_flight must be >= 1, "
                         f"got {data['report_max_in_flight']!r}")
    if data.get("report_retry_max_s", 10.0) < data["report_retry_s"]:
        max_s = data.get("report_retry_max_s", 10.0)
        raise ValueError(f"{source}: report_retry_max_s must be >= report_retry_s, "
                         f"got {max_s!r} < {data['report_retry_s']!r}")


# ---- 시간·거리 값 검사: 유한, 음수 아님, 끔이 아니면 0보다 큼 ----
def check_measures(params: FleetParams, source="params") -> None:
    for name in (f.name for f in fields(FleetParams)):
        if not name.endswith(MEASURE_SUFFIXES):
            continue
        value = getattr(params, name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{source}: {name} must be a number, got {value!r}")
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{source}: {name} must be finite and >= 0, got {value!r}")
        if value == 0 and name not in ZERO_MEANS_OFF:
            raise ValueError(f"{source}: {name} must be > 0 (0 does not mean off), got {value!r}")
        if name.endswith("_pct") and value > 100:
            raise ValueError(f"{source}: {name} must be <= 100, got {value!r}")


# ---- PC·로봇 시간 관계 경고(오류 아님) ----
def timing_warnings(params: FleetParams) -> list[str]:
    # BLOCKED 보고가 멈춤 시계를 세우는 것은 move goal뿐이다(dock_stall_s는 대상 아님)
    need = ROBOT_BLOCKED_AFTER_S + BLOCKED_REPORT_MARGIN_S
    if params.stall_s < need:
        return [f"stall_s {params.stall_s:g} s is shorter than the robot default blocked_after_s "
                f"{ROBOT_BLOCKED_AFTER_S:g} s + {BLOCKED_REPORT_MARGIN_S:g} s = {need:g} s: "
                f"the fleet may take back a goal before the robot reports BLOCKED"]
    return []
