# ---- ROS 파라미터로 상태 기계 설정값 선언과 읽기 ----
from __future__ import annotations

from pode_fsm.order_fsm import OrderParams
from pode_fsm.params import FsmParams
from pode_fsm.person_watch import PersonParams

# ---- ROS 파라미터 이름 목록 ----
_FLOAT_PARAMS = (
    "arrival_tolerance_m", "connect_tolerance_m", "refresh_within_m", "refresh_every_s",
    "heartbeat_timeout_s", "stopped_speed_mps", "stopped_turn_rps", "block_report_s",
    "block_clear_s", "unblock_m", "unblock_clear_s", "block_timeout_s", "block_lookahead_m",
    "path_step_m", "turn_radius_m",
    "join_min_off_m", "join_slope",
    "backup_max_m", "release_distance_m", "backup_margin_m", "backup_min_m",
    "backup_lateral_limit_m", "backup_speed_mps", "backup_time_allowance_s",
    "backup_result_grace_s", "recovery_pass_m", "recovery_timeout_s", "recovery_reset_m",
    "retreat_stop_wait_s", "reverse_speed_mps", "nav_result_grace_s",
    "horizon_decel_mps2", "horizon_min_mps", "horizon_cap_mps", "horizon_latency_s",
    "blocked_after_s", "nav_progress_m", "nav_turn_progress_rad", "nav_turn_window_s",
    "nav_turn_one_way_step_rad",
    "local_wait_s", "local_backup_m", "local_peer_near_m", "peers_timeout_s",
    "early_yield_ahead_m", "early_yield_corridor_m", "early_yield_window_s",
    "early_yield_close_m", "early_yield_wait_s", "early_yield_clear_s",
    "follow_lost_detect_s", "follow_watch_s", "plan_fail_backup_m", "plan_fail_wait_s")
_INT_PARAMS = ("recovery_attempts", "follow_resend_max", "plan_fail_count", "plan_fail_max")
_ORDER_PARAMS = ("join_m", "pass_m")


# ---- 파라미터 선언 후 FsmParams와 OrderParams 만들기 ----
def declare_fsm_params(node) -> tuple[FsmParams, OrderParams]:
    d = FsmParams()
    declare = node.declare_parameter
    o = OrderParams()
    for name in _ORDER_PARAMS:
        declare(f"order_{name}", float(getattr(o, name)))
    for name in _FLOAT_PARAMS:
        declare(name, float(getattr(d, name)))
    for name in _INT_PARAMS:
        declare(name, int(getattr(d, name)))
    declare("comm_loss_policy", d.comm_loss_policy)
    declare("local_yield", d.local_yield)
    declare("early_yield", d.early_yield)
    declare("nav_turn_one_way", d.nav_turn_one_way)
    declare("plan_fail_retry", d.plan_fail_retry)
    get = node.get_parameter
    return (
        FsmParams(**{name: float(get(name).value) for name in _FLOAT_PARAMS},
                  **{name: int(get(name).value) for name in _INT_PARAMS},
                  comm_loss_policy=str(get("comm_loss_policy").value),
                  local_yield=bool(get("local_yield").value),
                  early_yield=bool(get("early_yield").value),
                  nav_turn_one_way=bool(get("nav_turn_one_way").value),
                  plan_fail_retry=bool(get("plan_fail_retry").value)),
        OrderParams(**{name: float(get(f"order_{name}").value) for name in _ORDER_PARAMS}),
    )


# ---- 비전 연결(사람 앞 기다리기) 파라미터. vision_link가 거짓이면 아무것도 구독하지 않는다 ----
_PERSON_PARAMS = {
    "person_stop_m": "stop_m", "person_wait_s": "wait_s", "person_corridor_m": "corridor_m",
    "person_plan_bend_m": "plan_bend_m", "person_clear_s": "clear_s",
    "person_forget_s": "forget_s", "person_near_m": "near_m", "vision_stale_s": "stale_s",
    "vision_score_min": "score_min", "vision_match_m": "match_m"}


def declare_person_params(node) -> PersonParams:
    d = PersonParams()
    on = bool(node.declare_parameter("vision_link", d.enabled).value)
    node.declare_parameter("vision_topic", "vision/detections")
    return PersonParams(enabled=on, **{
        field: float(node.declare_parameter(name, float(getattr(d, field))).value)
        for name, field in _PERSON_PARAMS.items()})
