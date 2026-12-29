"""stall_s가 로봇의 BLOCKED 보고보다 짧으면 경고 문장을 낸다(오류가 아니다). 로봇 값은 계약에 없어 기본값(ROBOT_BLOCKED_AFTER_S)과 비교한다."""
from dataclasses import replace

from fleet_core.common.params import (
    BLOCKED_REPORT_MARGIN_S,
    DEFAULT_PARAMS,
    ROBOT_BLOCKED_AFTER_S,
    load_params,
    timing_warnings,
)

P = load_params()


def test_the_constants():
    assert (ROBOT_BLOCKED_AFTER_S, BLOCKED_REPORT_MARGIN_S) == (10.0, 2.0)


def test_the_shipped_params_give_no_warning():
    assert timing_warnings(P) == []


def test_a_6_s_stall_gives_one_warning_with_the_numbers():
    warnings = timing_warnings(replace(P, stall_s=6.0))
    assert len(warnings) == 1
    assert "stall_s" in warnings[0] and "6" in warnings[0] and "12" in warnings[0]


def test_the_limit_itself_is_enough():
    assert timing_warnings(replace(P, stall_s=12.0)) == []
    assert len(timing_warnings(replace(P, stall_s=11.9))) == 1


def test_dock_stall_s_is_not_compared():
    """DOCK goal은 BLOCKED여도 멈춤 시계가 돈다(watch.py:27)."""
    assert timing_warnings(replace(P, dock_stall_s=1.0)) == []


# 도킹 노드(pode_dock config/dock.yaml)의 목표 하나 전체 시간 상한. 관제는 그보다 오래 기다려
# 도킹 노드가 먼저 TIMEOUT 결과를 내게 한다 (S7-1)
DOCK_NODE_GOAL_TIMEOUT_S = 120.0


def test_the_dock_stall_time_is_longer_than_the_dock_node_goal_timeout():
    for name in ("fleet_params.yaml", "fleet_params_real.yaml"):
        assert load_params(DEFAULT_PARAMS.with_name(name)).dock_stall_s > DOCK_NODE_GOAL_TIMEOUT_S, name


# pode_fsm person_watch.py wait_s: 사람 앞에서 서 있는 합의 한도
PERSON_STOP_S = 3.0


def test_the_cleaner_waits_longer_than_a_person_stop_before_giving_up():
    for name in ("fleet_params.yaml", "fleet_params_real.yaml"):
        assert load_params(DEFAULT_PARAMS.with_name(name)).clean_blocked_s > PERSON_STOP_S + 0.5, name
