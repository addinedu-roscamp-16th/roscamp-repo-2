"""load_params가 yaml 파일을 검사한다: 빠진 키는 오류(OPTIONAL에 적은 키만 예외)고, 시간·거리 값은 유한하고 양수여야 하며 0이 '끔'인 키만 0을 허용한다."""
import dataclasses
import json
import math
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from fleet_core.common.params import (
    DEFAULT_PARAMS,
    OPTIONAL,
    ZERO_MEANS_OFF,
    FleetParams,
    load_params,
)

SHIPPED = yaml.safe_load(DEFAULT_PARAMS.read_text(encoding="utf-8"))
FIELDS = {f.name: f for f in dataclasses.fields(FleetParams)}


def write(tmp_path, data):
    path = tmp_path / "params.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def without(key):
    return {k: v for k, v in SHIPPED.items() if k != key}


def test_the_shipped_file_loads():
    assert load_params().stall_s == SHIPPED["stall_s"]


def test_the_only_intended_omission_is_zone_clear_m():
    """zone_clear_m은 0이면 footprint_radius_m + release_margin_m로 놓는다(test_zone_release)."""
    assert OPTIONAL == frozenset({"zone_clear_m", "clean_edge_every", "clean_max_laps",
                                  "clean_wait_run_mode", "clean_wait_first_order",
                                  # 첫 주문 뒤 청소 시작 지연(12-23): 없으면 0(바로)
                                  "clean_order_delay_s",
                                  "clean_band_from_plan", "clean_plan_max_age_s",
                                  "clean_plan_off_m",
                                  "skip_cancel_before_move",
                                  "eta_from_plan", "queue_spot_wait", "queue_spot_soon_s",
                                  # 선 동안의 예상 기다림(12-16): 없으면 끔
                                  "eta_expected_wait", "person_wait_s",
                                  # ETA 시간 계획(12-16): 없으면 끔
                                  "clean_yield_eta_s", "merge_slowdown", "merge_min_speed_mps", "merge_zone_m",
                                  "clean_hold_eta", "clean_hold_eta_s",
                                  # 홀에서는 미리 서지 않기(12-17): 없으면 끔
                                  "clean_no_prewait",
                                  # 비킬 자리 찾기 시간 상한 · 새 자세로만 다가옴 판단(12-18): 없으면 끔
                                  "clean_yield_fast", "clean_yield_budget_s", "clean_close_on_pose", "clean_close_margin_m", "clean_close_skip_dock", "clean_home_meet", "start_settle_s",
                                  # 곁에 선 로봇 검사에서 다리 첫 점 빼기(12-18): 없으면 끔
                                  "clean_conflict_skip_start",
                                  # 비킬 자리 후보를 거르는 띠 줄이기 · 여유 0(12-18): 없으면 끔
                                  "clean_yield_band_ahead", "clean_yield_margin_zero",
                                  # 복귀점 앞 줄 검사(12-18): 없으면 끔
                                  "clean_rejoin_check", "clean_rejoin_min_m",
                                  "queue_spot_wait_max_s", "swap_timeout_by_arm",
                                  "report_retry_max_s",
                                  "clean_edge_corner_radius_m", "dock_exit_replan",
                                  # 금지 구역 안에서 막히면 되돌아 나오기(12-17): 없으면 끔
                                  "keepout_backout",
                                  # clean_avoid(12-13): 실물 파일(fleet_params_real.yaml)에는 없어도 끔으로 읽힌다
                                  "clean_avoid", "clean_avoid_look_m", "clean_avoid_margin_m",
                                  "clean_avoid_map_age_s", "clean_avoid_costmap_topic",
                                  # 지도에 있는 것 둘레에서 세지 않을 거리(12-16): 없으면 0.07
                                  "clean_avoid_known_m",
                                  # 돌아가는 다리 띠 반폭(12-13 14:30): 없으면 0(다른 우회 띠와 같은 반폭)
                                  "clean_avoid_detour_half_m",
                                  # 집 다리를 노드 길로(12-14): 없으면 끔
                                  "clean_route_legs",
                                  # 줄 앞 기다림 두 스위치(12-14): 없으면 끔
                                  "clean_wait_near_m", "clean_skip_parked",
                                  # 청소 회피 · 줄 사이 이동을 Nav2 goal로(12-16): 없으면 끔
                                  "clean_nav2_avoid",
                                  # 주차 로봇에 걸리는 줄 끝만 남기기(12-16): 없으면 끔
                                  "clean_trim_parked",
                                  # 막힌 물체 구간 기억(12-16): 없으면 끔
                                  "clean_avoid_remember",
                                  # 앞 막힘 검사의 빈틈 메우기 네 스위치(12-17): 없으면 끔
                                  "clean_avoid_near_shelf", "clean_avoid_edge",
                                  # 소리 없는 멈춤 두 스위치(12-17): 없으면 끔
                                  "clean_private_leave", "clean_private_goal_m",
                                  "clean_avoid_hold", "clean_avoid_sweep",
                                  # 청소 로봇 집 칸 마커 도킹(12-14, 팀 dee75d3b0): 없으면 끔
                                  "clean_home_dock",
                                  # 넓은 곳 나눠 쓰기(12-13): 없으면 끔
                                  "clean_share", "clean_share_width_m", "clean_share_band_m",
                                  "clean_share_ahead_m",
                                  # ETA 프로필 이름(12-11): 없으면 rpp
                                  "eta_profile",
                                  # 가장자리 틈(12-14): 없으면 0(coverage 기본 3 cm)
                                  "clean_edge_gap_m",
                                  # 가장자리 다리 끝점 안쪽으로(12-17): 없으면 0(끔)
                                  "clean_edge_end_in_m",
                                  # RL 상품 종류(12-22, PR #97 K-2): 없으면 box_blue
                                  "stand_kinds",
                                  # RL 운영(12-23, RL 계획 2): 없으면 끔 · 360 s
                                  "stand_enabled", "stand_timeout_s"})
    assert set(FIELDS) - set(SHIPPED) == {"zone_clear_m"}


# ---- skip_cancel_before_move: 이동 취소 빼기(명령 유실 H1 · H2)는 기본 끔 ----
def test_the_shipped_file_keeps_the_cancel_before_a_move():
    assert SHIPPED["skip_cancel_before_move"] is False
    assert load_params().skip_cancel_before_move is False


def test_an_old_file_without_skip_cancel_before_move_reads_as_off(tmp_path):
    assert load_params(write(tmp_path, without("skip_cancel_before_move"))
                       ).skip_cancel_before_move is False


# ---- eta_from_plan은 기본 켬(12-07 사용자 결정), queue_spot_wait는 기본 끔 ----
def test_the_shipped_file_and_an_old_file_turn_the_plan_eta_on(tmp_path):
    assert SHIPPED["eta_from_plan"] is True and load_params().eta_from_plan is True
    assert load_params(write(tmp_path, without("eta_from_plan"))).eta_from_plan is True


def test_the_shipped_file_and_an_old_file_keep_the_spot_wait_off(tmp_path):
    assert SHIPPED["queue_spot_wait"] is False and load_params().queue_spot_wait is False
    assert load_params(write(tmp_path, without("queue_spot_wait"))).queue_spot_wait is False


# ---- clean_edge_every: 가장자리 한 바퀴(FollowWall)는 기본 끔 ----
def test_the_shipped_file_turns_the_edge_lap_off():
    assert SHIPPED["clean_edge_every"] == 0
    assert load_params().clean_edge_every == 0
    assert FIELDS["clean_edge_every"].default == 0


def test_an_old_file_without_clean_edge_every_reads_as_off(tmp_path):
    assert load_params(write(tmp_path, without("clean_edge_every"))).clean_edge_every == 0


# ---- clean_edge_corner_radius_m: 벽-벽 안쪽 모서리 원호(gap4 계획 8.2)는 기본 0 = 끔 ----
def test_the_shipped_file_keeps_the_wall_corner_sharp():
    assert SHIPPED["clean_edge_corner_radius_m"] == 0
    assert load_params().clean_edge_corner_radius_m == 0
    assert FIELDS["clean_edge_corner_radius_m"].default == 0


def test_an_old_file_without_the_corner_radius_reads_as_0(tmp_path):
    old = without("clean_edge_corner_radius_m")
    assert load_params(write(tmp_path, old)).clean_edge_corner_radius_m == 0


@pytest.mark.parametrize("radius", [0, 0.0, 0.10, 0.12, 0.15])
def test_a_corner_radius_of_0_or_10_to_15_cm_loads(tmp_path, radius):
    params = load_params(write(tmp_path, {**SHIPPED, "clean_edge_corner_radius_m": radius}))
    assert params.clean_edge_corner_radius_m == radius


@pytest.mark.parametrize("radius", [0.05, 0.099, 0.151, 0.2, -0.12, True])
def test_a_corner_radius_outside_10_to_15_cm_is_refused(tmp_path, radius):
    with pytest.raises(ValueError, match="clean_edge_corner_radius_m"):
        load_params(write(tmp_path, {**SHIPPED, "clean_edge_corner_radius_m": radius}))


# ---- clean_edge_gap_m: 가장자리 선의 몸 옆-벽 틈(12-14 동쪽 끝 회전 고침)은 기본 0 = coverage 기본 3 cm ----
def test_the_shipped_file_keeps_the_coverage_edge_gap():
    assert SHIPPED["clean_edge_gap_m"] == 0
    assert load_params().clean_edge_gap_m == 0
    assert FIELDS["clean_edge_gap_m"].default == 0


def test_an_old_file_without_the_edge_gap_reads_as_0(tmp_path):
    assert load_params(write(tmp_path, without("clean_edge_gap_m"))).clean_edge_gap_m == 0


@pytest.mark.parametrize("gap", [0, 0.0, 0.03, 0.045, 0.06])
def test_an_edge_gap_of_0_or_3_to_6_cm_loads(tmp_path, gap):
    params = load_params(write(tmp_path, {**SHIPPED, "clean_edge_gap_m": gap}))
    assert params.clean_edge_gap_m == gap


@pytest.mark.parametrize("gap", [0.01, 0.029, 0.061, 0.1, -0.045, True, float("nan"), float("inf")])
def test_an_edge_gap_outside_3_to_6_cm_is_refused(tmp_path, gap):
    with pytest.raises(ValueError, match="clean_edge_gap_m"):
        load_params(write(tmp_path, {**SHIPPED, "clean_edge_gap_m": gap}))


@pytest.mark.parametrize("gap", [0.02, 0.061, True, float("nan"), float("inf"), "0.045"])
def test_replace_also_checks_the_edge_gap(gap):
    with pytest.raises(ValueError, match="clean_edge_gap_m"):
        replace(load_params(), clean_edge_gap_m=gap)


# ---- clean_edge_end_in_m: 모서리 바로 뒤에서 끝나는 가장자리 다리의 끝점을 안쪽으로(12-17)는 기본 0 = 끔 ----
def test_the_edge_end_shift_is_off_by_default(tmp_path):
    assert SHIPPED["clean_edge_end_in_m"] == 0 and FIELDS["clean_edge_end_in_m"].default == 0
    assert load_params(write(tmp_path, without("clean_edge_end_in_m"))).clean_edge_end_in_m == 0


@pytest.mark.parametrize("end_in", [0, 0.025, 0.075, 0.1])
def test_an_edge_end_shift_of_0_or_2_5_to_10_cm_loads(tmp_path, end_in):
    params = load_params(write(tmp_path, {**SHIPPED, "clean_edge_end_in_m": end_in}))
    assert params.clean_edge_end_in_m == end_in


@pytest.mark.parametrize("end_in", [0.01, 0.11, -0.075, True, float("nan"), float("inf"), "0.075"])
def test_a_wrong_edge_end_shift_is_refused(end_in):
    with pytest.raises(ValueError, match="clean_edge_end_in_m"):
        replace(load_params(), clean_edge_end_in_m=end_in)


# ---- clean_max_laps: 기본 0(끝없이), 키 없는 옛 파일도 0 ----
def test_the_shipped_file_has_no_lap_limit():
    assert SHIPPED["clean_max_laps"] == 0
    assert load_params().clean_max_laps == 0


def test_an_old_file_without_clean_max_laps_has_no_lap_limit(tmp_path):
    assert load_params(write(tmp_path, without("clean_max_laps"))).clean_max_laps == 0


def test_an_old_file_without_the_move_plan_keys_still_loads(tmp_path):
    """move_plan 키가 생기기 전에 만든 파일로도 관제가 뜬다(코드 기본값을 쓴다)."""
    gone = {"clean_band_from_plan", "clean_plan_max_age_s", "clean_plan_off_m"}
    old = {k: v for k, v in SHIPPED.items() if k not in gone}
    params = load_params(write(tmp_path, old))
    assert params.clean_band_from_plan is True
    assert (params.clean_plan_max_age_s, params.clean_plan_off_m) == (60.0, 0.15)


def test_clean_edge_every_may_be_turned_on(tmp_path):
    assert load_params(write(tmp_path, {**SHIPPED, "clean_edge_every": 2})).clean_edge_every == 2


def test_a_negative_clean_edge_every_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="clean_edge_every"):
        load_params(write(tmp_path, {**SHIPPED, "clean_edge_every": -1}))


def test_optional_keys_have_a_code_default():
    for name in OPTIONAL:
        assert (FIELDS[name].default is not dataclasses.MISSING
                or FIELDS[name].default_factory is not dataclasses.MISSING)


@pytest.mark.parametrize("key", ["stall_s", "idle_watch_s", "silent_limit_s", "start_limit_s"])
def test_a_missing_key_with_a_code_default_is_an_error(tmp_path, key):
    with pytest.raises(ValueError, match=key):
        load_params(write(tmp_path, without(key)))


def test_a_missing_key_without_a_code_default_names_the_key(tmp_path):
    with pytest.raises(ValueError, match="basket_capacity"):
        load_params(write(tmp_path, without("basket_capacity")))


def test_an_unknown_key_names_the_key(tmp_path):
    with pytest.raises(ValueError, match="stall_secs"):
        load_params(write(tmp_path, {**SHIPPED, "stall_secs": 12.0}))


def test_an_optional_key_may_be_given(tmp_path):
    assert load_params(write(tmp_path, {**SHIPPED, "zone_clear_m": 0.11})).zone_clear_m == 0.11


def test_a_file_that_is_not_a_mapping_is_an_error(tmp_path):
    path = tmp_path / "params.yaml"
    path.write_text("- 1\n- 2\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_params(path)


@pytest.mark.parametrize("bad", [-1.0, math.inf, math.nan])
@pytest.mark.parametrize("key", ["stall_s", "footprint_radius_m", "nav_speed_mps",
                                 "silent_limit_s", "battery_low_pct"])
def test_time_distance_and_speed_values_are_finite_and_not_negative(tmp_path, key, bad):
    with pytest.raises(ValueError, match=key):
        load_params(write(tmp_path, {**SHIPPED, key: bad}))


@pytest.mark.parametrize("key", ["stall_s", "heartbeat_period_s", "follow_speed_mps",
                                 "release_margin_m", "blocked_reset_m", "blocked_reset_s"])
def test_zero_is_an_error_where_zero_does_not_mean_off(tmp_path, key):
    with pytest.raises(ValueError, match=key):
        load_params(write(tmp_path, {**SHIPPED, key: 0.0}))


def test_zero_means_off_keys_are_the_documented_ones():
    assert ZERO_MEANS_OFF == frozenset({"zone_clear_m", "idle_watch_s", "silent_limit_s",
                                        "start_limit_s", "battery_low_pct", "nav_pass_m",
                                        "nav_turn_rps", "clean_edge_corner_radius_m",
                                        # 0이면 다른 우회 띠와 같은 반폭(12-13 14:30)
                                        "clean_avoid_detour_half_m",
                                        # 0이면 멀리 있는 주인도 줄 앞에서 기다린다(12-14)
                                        "clean_wait_near_m",
                                        # 0이면 운반 로봇이 언제 오든 비킨다(12-16)
                                        "clean_yield_eta_s",
                                        # 0이면 설 자리를 옮기지 않는다(12-17)
                                        "clean_private_goal_m",
                                        # 0이면 coverage 기본 틈 3 cm(12-14)
                                        "clean_edge_gap_m",
                                        # 0이면 가장자리 다리 끝점 그대로(12-17)
                                        "clean_edge_end_in_m",
                                        # 0이면 다가옴 판단에 문턱 여유 없음(12-18)
                                        "clean_close_margin_m", "start_settle_s",
                                        # 0이면 첫 주문을 보자마자 청소를 시작한다(12-23)
                                        "clean_order_delay_s"})


@pytest.mark.parametrize("key", sorted(ZERO_MEANS_OFF - OPTIONAL))
def test_zero_is_allowed_where_it_means_off(tmp_path, key):
    assert getattr(load_params(write(tmp_path, {**SHIPPED, key: 0.0})), key) == 0.0


def test_a_percentage_above_100_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="battery_charged_pct"):
        load_params(write(tmp_path, {**SHIPPED, "battery_charged_pct": 120.0}))


def test_score_values_may_be_negative(tmp_path):
    params = load_params(write(tmp_path, {**SHIPPED, "score_same_call": -9.0}))
    assert params.score_same_call == -9.0


RECORD_COMPAT = {"idle_watch_s", "silent_limit_s", "start_limit_s", "nav_pass_m", "nav_turn_rps"}


def test_code_defaults_match_the_shipped_file_except_record_compat_watches():
    """FleetParams(**fields)로 바로 만들 때(tools/replay.py의 옛 기록)의 기본값. 0이 '끔'인 감시는 그 키가 없는 옛 기록을 감시 없이 재생하려고 0이다."""
    shipped = {k: tuple(v) if isinstance(v, list) else v for k, v in SHIPPED.items()}
    differ = {name: (f.default, shipped[name]) for name, f in FIELDS.items()
              if f.default is not dataclasses.MISSING and name in shipped
              and f.default != shipped[name]}
    assert set(differ) == RECORD_COMPAT
    assert all(FIELDS[name].default == 0.0 for name in RECORD_COMPAT)
    assert RECORD_COMPAT <= ZERO_MEANS_OFF
    assert FIELDS["stall_s"].default == SHIPPED["stall_s"] == 12.0


# ---- 접미사 밖 숫자 키와 타입 검사 ----
@pytest.mark.parametrize("bad", [0, -1, True, 2.5, "3"])
def test_release_confirm_samples_is_a_positive_integer(tmp_path, bad):
    """0이나 음수면 첫 보고만으로 구역을 놓는다(progress.py _counted)."""
    with pytest.raises(ValueError, match="release_confirm_samples"):
        load_params(write(tmp_path, {**SHIPPED, "release_confirm_samples": bad}))


@pytest.mark.parametrize("bad", [0, -1, True, 2.5, "3"])
def test_report_max_in_flight_is_a_positive_integer(tmp_path, bad):
    """IR-41 동시 보고 상한. 0이면 보고가 하나도 나가지 않는다."""
    with pytest.raises(ValueError, match="report_max_in_flight"):
        load_params(write(tmp_path, {**SHIPPED, "report_max_in_flight": bad}))


def test_report_max_in_flight_ships_as_4():
    assert load_params().report_max_in_flight == 4


def test_the_station_time_estimates_are_gone():
    assert not {"eta_fill_s_per_item", "eta_fill_base_s", "eta_swap_s"} & set(FIELDS)


NUMBER_KEYS = sorted(name for name, f in FIELDS.items() if f.type in ("int", "float"))


@pytest.mark.parametrize("key", NUMBER_KEYS)
@pytest.mark.parametrize("bad", [True, "1"])
def test_every_number_key_refuses_booleans_and_strings(tmp_path, key, bad):
    with pytest.raises(ValueError, match=key):
        load_params(write(tmp_path, {**SHIPPED, key: bad}))


@pytest.mark.parametrize("key", sorted(n for n, f in FIELDS.items() if f.type == "float"))
def test_every_float_key_refuses_nan(tmp_path, key):
    with pytest.raises(ValueError, match=key):
        load_params(write(tmp_path, {**SHIPPED, key: math.nan}))


@pytest.mark.parametrize("key", sorted(n for n, f in FIELDS.items() if f.type == "bool"))
def test_every_flag_refuses_numbers(tmp_path, key):
    with pytest.raises(ValueError, match=key):
        load_params(write(tmp_path, {**SHIPPED, key: 1}))


def test_a_huge_integer_in_a_float_key_names_the_key(tmp_path):
    """math.isfinite(10**400)은 OverflowError다. 칸 이름이 든 ValueError여야 한다."""
    with pytest.raises(ValueError, match="stall_s"):
        load_params(write(tmp_path, {**SHIPPED, "stall_s": 10**400}))


def test_a_float_key_written_as_an_integer_loads(tmp_path):
    assert load_params(write(tmp_path, {**SHIPPED, "stall_s": 12})).stall_s == 12


# ---- 옛 기록 재생: stall_s 없는 기록은 그때 기본값 6 s ----
REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools"))
import replay  # noqa: E402
from fleet_core.common.params import RETRY_JITTER


def recorded_head():
    from fleet_core.fleet_map import load_fleet_map
    from fleet_core.manager import FleetManager
    core = FleetManager(load_fleet_map("d2"), load_params(), ["pode1"], lambda: 0.0)
    lines = []
    core.record_to(lines.append)
    return json.loads(lines[0])


def test_replay_of_a_record_without_stall_s_uses_the_old_6_s():
    head = recorded_head()
    del head["params"]["stall_s"]
    assert replay.start_core(head, lambda: 0.0).params.stall_s == 6.0


@pytest.mark.parametrize("recorded, played", [(None, False), (False, False), (True, True)],
                         ids=["missing", "false", "true"])
def test_replay_keeps_the_order_model_of_the_record(recorded, played):
    """use_order_model 키가 없는 옛 기록은 그때의 기본값(끔)으로 재생하고, 키가 있으면 그 값이다."""
    head = recorded_head()
    if recorded is None:
        del head["params"]["use_order_model"]
    else:
        head["params"]["use_order_model"] = recorded
    assert replay.start_core(head, lambda: 0.0).params.use_order_model is played


def test_replay_of_a_record_with_stall_s_uses_it():
    head = recorded_head()
    assert replay.start_core(head, lambda: 0.0).params.stall_s == SHIPPED["stall_s"] == 12.0


def old_stall_record(path):
    """stall_s 키가 없던 때의 기록 흉내: 6 s 코어로 기록하고 머리에서 stall_s를 지운다."""
    from fleet_core.common.commands import OrderRecord
    from fleet_core.fleet_map import load_fleet_map
    from fleet_core.manager import FleetManager
    now = [0.0]
    core = FleetManager(load_fleet_map("d2"), replace(load_params(), stall_s=6.0), ["pode1"],
                        lambda: now[0])
    lines = []
    core.record_to(lines.append)
    x, y = core.site.node_pose("P-1")
    for _ in range(3):
        core.on_robot_state("pode1", x, y, 0.0, "IDLE", 90.0)
    core.on_order_board("RUN", [OrderRecord("O-001", {"A": 1})])
    for _ in range(100):
        now[0] += 0.1
        core.on_robot_state("pode1", x, y, 0.0, "MOVING", 90.0)
        core.tick()
    head = json.loads(lines[0])
    del head["params"]["stall_s"]
    path.write_text("\n".join([json.dumps(head), *lines[1:]]) + "\n", encoding="utf-8")
    return path, stall_times(lines)


def stall_times(lines):
    """pode1의 GOAL_STALLED 사건 시각."""
    events = (json.loads(line) for line in lines[1:])
    return [e["t"] for e in events
            if e.get("code") == "GOAL_STALLED" and e.get("robot") == "pode1"]


def replay_lines(path, monkeypatch):
    """replay()를 돌리고 재생 코어가 낸 줄도 받는다(기록 쓰기를 갈라 받음)."""
    produced = []
    start = replay.start_core

    def start_and_tee(head, clock):
        core = start(head, clock)
        record_to = core.record_to

        def tee(write):
            record_to(lambda line: (write(line), produced.append(line)))
        core.record_to = tee
        return core

    monkeypatch.setattr(replay, "start_core", start_and_tee)
    return replay.replay(path), produced


def test_replay_of_an_old_record_judges_the_stall_at_6_s(tmp_path, monkeypatch):
    path, recorded = old_stall_record(tmp_path / "old.jsonl")
    assert recorded and recorded[0] == pytest.approx(6.3, abs=0.05)
    result, produced = replay_lines(path, monkeypatch)
    assert result.same and result.compared, result
    assert stall_times(produced) == recorded


def test_without_the_compat_default_the_old_record_would_replay_differently(tmp_path,
                                                                            monkeypatch):
    """위 시험이 stall_s에 기대는지 확인: 호환 기본값을 빼면 12 s로 판정해 6.3 s 사건이 없다."""
    path, recorded = old_stall_record(tmp_path / "old.jsonl")
    monkeypatch.setattr(replay, "RECORD_DEFAULTS", {})
    result, produced = replay_lines(path, monkeypatch)
    assert result.compared and not result.same
    assert len(produced) > 1, "재생 줄을 받지 못하면 아래 단언이 빈 목록으로 통과한다"
    assert all(abs(t - recorded[0]) > 1.0 for t in stall_times(produced))


@pytest.mark.parametrize("bad", [-1.0, 0.0, float("inf")])
def test_the_lost_dock_heading_tolerance_is_a_positive_angle(tmp_path, bad):
    with pytest.raises(ValueError, match="lost_dock_yaw_deg"):
        load_params(write(tmp_path, {**SHIPPED, "lost_dock_yaw_deg": bad}))


# ---- clean_wait_run_mode: 기본 끔, 키 없는 옛 파일도 끔 ----
def test_the_shipped_file_does_not_wait_for_a_run_mode():
    assert SHIPPED["clean_wait_run_mode"] is False


def test_an_old_file_without_clean_wait_run_mode_does_not_wait(tmp_path):
    assert load_params(write(tmp_path, without("clean_wait_run_mode"))).clean_wait_run_mode is False


# ---- clean_wait_first_order: 기본 끔, 키 없는 옛 파일도 끔 ----
def test_the_shipped_file_does_not_wait_for_the_first_order():
    assert SHIPPED["clean_wait_first_order"] is False


def test_an_old_file_without_clean_wait_first_order_does_not_wait(tmp_path):
    params = load_params(write(tmp_path, without("clean_wait_first_order")))
    assert params.clean_wait_first_order is False


def test_an_old_file_without_clean_order_delay_starts_at_once(tmp_path):
    assert load_params(write(tmp_path, without("clean_order_delay_s"))).clean_order_delay_s == 0.0


@pytest.mark.parametrize("value", [-1.0, float("inf"), float("nan"), True, "5"])
def test_clean_order_delay_must_be_a_finite_number_at_least_zero(value):
    from dataclasses import replace
    with pytest.raises(ValueError, match="clean_order_delay_s"):
        replace(load_params(), clean_order_delay_s=value)


def test_swap_timeout_by_arm_is_optional_and_defaults_to_empty(tmp_path):
    # 기본 파일에는 arm_ship 120 s가 있다(12-23). 줄이 없으면 빈 값
    assert SHIPPED["swap_timeout_by_arm"] == {"arm_ship": 120.0}
    without = {k: v for k, v in SHIPPED.items() if k != "swap_timeout_by_arm"}
    assert load_params(write(tmp_path, without)).swap_timeout_by_arm == {}
    given = load_params(write(tmp_path, {**SHIPPED, "swap_timeout_by_arm": {"arm_ship": 90}}))
    assert given.swap_timeout_by_arm == {"arm_ship": 90}


@pytest.mark.parametrize("bad", [[1], "arm_ship", {"arm_ship": 0}, {"arm_ship": -1.0},
                                 {"arm_ship": math.inf}, {"arm_ship": True},
                                 {"arm_ship": "90"}, {1: 90.0}])
def test_swap_timeout_by_arm_must_map_names_to_positive_finite_seconds(tmp_path, bad):
    with pytest.raises(ValueError, match="swap_timeout_by_arm"):
        load_params(write(tmp_path, {**SHIPPED, "swap_timeout_by_arm": bad}))


def test_the_cancel_warning_waits_as_long_as_the_core_waits_for_an_arm():
    """노드의 CANCEL_UNCONFIRMED는 코어가 아직 기다리는 팔을 일찍 부르면 안 된다.
    재시도 간격이 ±20%로 흔들리므로 가장 짧은 경우로 본다(IR-41)."""
    params = load_params()
    shortest = params.cancel_warn_after * params.cancel_retry_s * (1.0 - RETRY_JITTER)
    assert shortest >= params.arm_cancel_wait_s
    # 시간 초과한 팔은 결과 모름으로 robot_timeout_settle_s까지 기다린다(IR-62)
    assert shortest >= params.robot_timeout_settle_s


def test_the_settle_time_of_a_timeout_is_no_shorter_than_a_plain_cancel_wait():
    """IR-62의 결과 모름 시간은 정지 취소를 기다리는 arm_cancel_wait_s보다 짧지 않다."""
    params = load_params()
    assert params.robot_timeout_settle_s == 30.0
    assert params.robot_timeout_settle_s >= params.arm_cancel_wait_s


def test_report_retry_defaults_follow_ir40():
    params = load_params(None)
    assert params.report_retry_s == 1.0
    assert params.report_retry_max_s == 10.0


def test_report_retry_max_is_not_below_the_first(tmp_path):
    with pytest.raises(ValueError, match="report_retry_max_s"):
        load_params(write(tmp_path, {**SHIPPED, "report_retry_s": 4.0, "report_retry_max_s": 2.0}))


# ---- stand_kinds: RL 상품 종류(Pode에 배차하지 않음) ----
def test_the_shipped_file_holds_back_box_blue():
    assert load_params().stand_kinds == ("box_blue",)


def test_an_old_file_without_stand_kinds_reads_as_box_blue(tmp_path):
    assert load_params(write(tmp_path, without("stand_kinds"))).stand_kinds == ("box_blue",)


def test_stand_kinds_reads_a_list_as_a_tuple(tmp_path):
    params = load_params(write(tmp_path, {**SHIPPED, "stand_kinds": ["box_blue", "box_red"]}))
    assert params.stand_kinds == ("box_blue", "box_red")


def test_an_empty_stand_kinds_is_allowed(tmp_path):
    assert load_params(write(tmp_path, {**SHIPPED, "stand_kinds": []})).stand_kinds == ()


@pytest.mark.parametrize("bad", ["box_blue", [1], [""], [True], None])
def test_stand_kinds_must_be_a_list_of_names(tmp_path, bad):
    path = write(tmp_path, {**SHIPPED, "stand_kinds": bad})
    with pytest.raises(ValueError, match="params.yaml: stand_kinds must be a list of product kinds"):
        load_params(path)


def test_direct_construction_turns_stand_kinds_into_a_tuple():
    """tools/replay.py처럼 yaml을 거치지 않는 길."""
    params = dataclasses.replace(load_params(), stand_kinds=["box_blue"])
    assert params.stand_kinds == ("box_blue",)
    with pytest.raises(ValueError, match="stand_kinds must be a list of product kinds"):
        dataclasses.replace(load_params(), stand_kinds="box_blue")


# ---- RL 운영 설정(RL 계획 2): 기본 끔, StandBox 결과 한도 360 s ----
def test_the_shipped_file_and_an_old_file_keep_rl_off(tmp_path):
    assert SHIPPED["stand_enabled"] is False and SHIPPED["stand_timeout_s"] == 360.0
    old = {k: v for k, v in SHIPPED.items() if k not in ("stand_enabled", "stand_timeout_s")}
    for params in (load_params(), load_params(write(tmp_path, old))):
        assert params.stand_enabled is False
        assert params.stand_timeout_s == 360.0


def test_stand_enabled_must_be_a_boolean(tmp_path):
    with pytest.raises(ValueError, match="stand_enabled must be a finite bool"):
        load_params(write(tmp_path, {**SHIPPED, "stand_enabled": "yes"}))


def test_stand_timeout_zero_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="stand_timeout_s must be > 0"):
        load_params(write(tmp_path, {**SHIPPED, "stand_timeout_s": 0}))
