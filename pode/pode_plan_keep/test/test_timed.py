"""route.Timed: 키퍼 시간 조건(스위치 timed, 기본 꺼짐). ROS 없이 돈다.

근거: 12-14 실물에서 카트 가장자리 막힘 칸이 1 Hz 전역 비용 지도에서 깜빡일 때마다
키퍼가 막힘(바꿈)과 짧음(되돌아감)을 번갈아 내 길이 왔다 갔다 했다(D24).
"""
import math

import pytest
from pode_plan_keep.route import (
    BLOCKED,
    HELD,
    KEEP,
    NO_RETURN,
    OFF,
    OPEN,
    REMEMBERED,
    SHORTER,
    UNKNOWN,
    Timed,
    Timing,
    choose,
)

STEP = 0.05
TIMING = Timing(hold_s=2.0, return_s=6.0, memory_s=6.0, memory_m=0.10)


def line(*corners, step=STEP):
    points = [corners[0]]
    for a, b in zip(corners, corners[1:], strict=False):
        n = max(1, round(math.dist(a, b) / step))
        points += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
                   for i in range(1, n + 1)]
    return points


GOAL = (1.0, 1.0)
EAST = line((0.0, 0.0), (1.0, 0.0), GOAL)  # 막히는 길(카트 가장자리 (0.5, 0.0))
NORTH = line((0.0, 0.0), (0.0, 1.0), GOAL)  # 돌아가는 길
CART = (0.5, 0.0, 99)


def test_the_default_timing_is_positive_and_hold_is_shorter_than_return():
    t = Timing()
    assert 0 < t.hold_s < t.return_s and t.memory_s > 0 and t.memory_m > 0


@pytest.mark.parametrize("bad", [dict(hold_s=-1.0), dict(return_s=-0.1), dict(memory_s=-2.0),
                                 dict(memory_m=-0.1), dict(hold_s=math.nan)])
def test_negative_or_nan_values_are_refused(bad):
    with pytest.raises(ValueError):
        Timing(**bad)


# ---- ① 막힘은 hold_s 동안 끊김 없이 계속될 때만 ----
def test_a_block_is_held_until_it_lasts_hold_s():
    timed = Timed(TIMING)
    assert timed.judge(BLOCKED, CART, NORTH, 10.0) == (KEEP, HELD)
    assert timed.judge(BLOCKED, CART, NORTH, 11.9) == (KEEP, HELD)
    assert timed.judge(BLOCKED, CART, NORTH, 12.0) == (BLOCKED, None)


def test_a_blink_that_clears_starts_the_hold_again():
    timed = Timed(TIMING)
    assert timed.judge(BLOCKED, CART, NORTH, 10.0) == (KEEP, HELD)
    assert timed.judge(KEEP, OPEN, NORTH, 11.0) == (KEEP, None)  # 깜빡임이 꺼짐
    assert timed.judge(BLOCKED, CART, NORTH, 12.5) == (KEEP, HELD)  # 다시 셈
    assert timed.judge(BLOCKED, CART, NORTH, 14.4) == (KEEP, HELD)
    assert timed.judge(BLOCKED, CART, NORTH, 14.5) == (BLOCKED, None)


def test_an_unknown_look_neither_starts_nor_clears_the_hold():
    timed = Timed(TIMING)
    timed.judge(BLOCKED, CART, NORTH, 10.0)
    timed.judge(KEEP, UNKNOWN, NORTH, 11.0)  # 판정 못 함(묵은 격자): 시계는 그대로
    assert timed.judge(BLOCKED, CART, NORTH, 12.0) == (BLOCKED, None)


def test_a_same_route_or_a_change_clears_the_hold():
    timed = Timed(TIMING)
    timed.judge(BLOCKED, CART, NORTH, 10.0)
    timed.same()
    assert timed.judge(BLOCKED, CART, NORTH, 12.0) == (KEEP, HELD)
    timed.changed(OFF, EAST, 12.5)
    assert timed.judge(BLOCKED, CART, NORTH, 13.0) == (KEEP, HELD)


# ---- ② 바꾼 뒤 return_s 동안은 떠난 길이 계속 깨끗할 때만 되돌아감 ----
def _left_east_by_block(now=10.0):
    """EAST가 막혀 NORTH로 바꾼 상태(hold를 넘긴 뒤)."""
    timed = Timed(TIMING)
    timed.judge(BLOCKED, CART, NORTH, now - TIMING.hold_s)
    assert timed.judge(BLOCKED, CART, NORTH, now) == (BLOCKED, None)
    timed.changed(BLOCKED, EAST, now)
    return timed


def test_going_back_needs_the_left_route_clean_for_hold_s():
    timed = _left_east_by_block(10.0)
    # 깜빡임이 꺼져 EAST가 다시 짧은 길로 나옴: 떠난 길은 11.0부터 깨끗
    assert timed.judge(SHORTER, OPEN, EAST, 11.0, left_found=OPEN) == (KEEP, NO_RETURN)
    assert timed.judge(SHORTER, OPEN, EAST, 12.9, left_found=OPEN) == (KEEP, NO_RETURN)
    # 13.0: 2 s 깨끗, 다만 막혔던 자리 기억(③)이 아직이라 짧음으로는 안 감
    assert timed.judge(SHORTER, OPEN, EAST, 13.0, left_found=OPEN) == (KEEP, REMEMBERED)


def test_a_blink_on_the_left_route_restarts_its_clean_clock():
    timed = _left_east_by_block(10.0)
    timed.judge(KEEP, OPEN, EAST, 11.0, left_found=OPEN)
    timed.judge(KEEP, OPEN, EAST, 12.0, left_found=CART)  # 떠난 길이 다시 깜빡임
    assert timed.judge(SHORTER, OPEN, EAST, 13.0, left_found=OPEN) == (KEEP, NO_RETURN)
    assert timed.judge(SHORTER, OPEN, EAST, 14.9, left_found=OPEN) == (KEEP, NO_RETURN)
    # 15.0: 13.0부터 2 s 깨끗(②는 풀림), 막혔던 자리 기억(③)은 남음
    assert timed.judge(SHORTER, OPEN, EAST, 15.0, left_found=OPEN) == (KEEP, REMEMBERED)


def test_a_real_block_on_the_new_route_goes_back_after_hold_s():
    # 안전: 지금 길이 hold_s 넘게 막히면 떠난 길이 막 깨끗해졌어도 바로 바꾼다(반응 hold_s + 1 s 안)
    timed = _left_east_by_block(10.0)
    nb = (0.0, 0.5, 99)
    assert timed.judge(BLOCKED, nb, EAST, 11.0, left_found=OPEN) == (KEEP, HELD)
    assert timed.judge(BLOCKED, nb, EAST, 12.5, left_found=CART) == (KEEP, HELD)
    assert timed.judge(BLOCKED, nb, EAST, 13.0, left_found=OPEN) == (BLOCKED, None)


def test_after_return_s_the_usual_rules_come_back():
    timed = _left_east_by_block(10.0)
    # 떠난 길을 다시 보지 못했어도(격자 없음) return_s가 지나면 막힘은 보통 규칙
    timed.judge(BLOCKED, (0.0, 0.5, 99), EAST, 14.0)
    assert timed.judge(BLOCKED, (0.0, 0.5, 99), EAST, 16.0) == (BLOCKED, None)


def test_a_return_may_start_with_a_short_link_from_the_robot():
    timed = _left_east_by_block(10.0)
    back = line((0.0, 0.15), (0.0, 0.0), (1.0, 0.0), GOAL)  # 로봇이 NORTH로 0.15 m 간 뒤
    assert timed.judge(SHORTER, OPEN, back, 11.0, left_found=OPEN) == (KEEP, NO_RETURN)


def test_a_new_plan_that_is_not_the_left_route_is_not_a_return():
    timed = _left_east_by_block(10.0)
    west = line((0.0, 0.0), (-0.5, 0.0), (-0.5, 1.0), GOAL)
    assert timed.judge(SHORTER, OPEN, west, 11.0, left_found=OPEN) == (SHORTER, None)


def test_a_switch_for_shorter_counts_the_left_route_as_clean_from_then():
    timed = Timed(TIMING)
    timed.changed(SHORTER, EAST, 10.0)  # EAST가 깨끗한 채 더 짧은 NORTH로 바꿈
    assert timed.judge(SHORTER, OPEN, EAST, 11.0, left_found=OPEN) == (KEEP, NO_RETURN)
    assert timed.judge(SHORTER, OPEN, EAST, 12.0, left_found=OPEN) == (SHORTER, None)


def test_off_or_fresh_forgets_the_left_route():
    timed = _left_east_by_block(10.0)
    timed.changed(OFF, NORTH, 10.5)
    timed.spots.clear()
    assert timed.judge(SHORTER, OPEN, EAST, 11.0, left_found=OPEN) == (SHORTER, None)
    timed = _left_east_by_block(10.0)
    timed.fresh()
    timed.spots.clear()
    assert timed.judge(SHORTER, OPEN, EAST, 11.0, left_found=OPEN) == (SHORTER, None)


def test_the_left_route_is_cut_at_the_robot():
    timed = _left_east_by_block(10.0)
    assert timed.left_rest((0.6, 0.0), 11.0)[0] == pytest.approx((0.6, 0.0))
    assert timed.left_rest((0.6, 0.0), 16.1) is None  # return_s가 지남
    assert Timed(TIMING).left_rest((0.0, 0.0), 10.0) is None


# ---- ③ 막혔던 자리를 memory_s 동안 기억 ----
def test_a_shorter_plan_through_a_remembered_spot_is_not_taken():
    timed = Timed(TIMING)
    timed.judge(KEEP, CART, NORTH, 10.0)  # 지켜 둔 길에서 (0.5, 0.0) 막힘을 봄
    timed.same()
    near = line((0.0, 0.0), (0.45, 0.08), (1.0, 0.0), GOAL)  # 막혔던 자리 0.10 m 안을 지남
    assert timed.judge(SHORTER, OPEN, near, 12.0) == (KEEP, REMEMBERED)
    far = line((0.0, 0.0), (0.5, 0.3), GOAL)  # 0.3 m 떨어져 지남
    assert timed.judge(SHORTER, OPEN, far, 12.0) == (SHORTER, None)
    assert timed.judge(SHORTER, OPEN, near, 16.1) == (SHORTER, None)  # 6 s 지남


def test_a_spot_seen_again_is_remembered_from_the_last_sight():
    timed = Timed(TIMING)
    timed.judge(KEEP, CART, NORTH, 10.0)
    timed.judge(KEEP, (0.52, 0.0, 100), NORTH, 14.0)
    assert len(timed.spots) == 1
    assert timed.judge(SHORTER, OPEN, EAST, 19.0) == (KEEP, REMEMBERED)
    assert timed.judge(SHORTER, OPEN, EAST, 20.1) == (SHORTER, None)


def test_memory_does_not_stop_a_change_for_a_block_or_for_leaving_the_route():
    timed = Timed(TIMING)
    timed.judge(KEEP, CART, NORTH, 10.0)
    timed.same()
    assert timed.judge(OFF, UNKNOWN, EAST, 11.0) == (OFF, None)


def test_verdicts_other_than_blocked_and_shorter_pass_through():
    timed = Timed(TIMING)
    for verdict in (KEEP, OFF, "silent"):
        assert timed.judge(verdict, OPEN, NORTH, 10.0) == (verdict, None)


# ---- choose: 노드와 bag 재생이 같이 쓰는 요청 하나의 판정 ----
def _grid(cells=()):
    from pode_plan_keep.route import Grid
    data = [0] * (40 * 40)
    for x, y in cells:
        data[math.floor((y + 0.525) / 0.05) * 40 + math.floor((x + 0.525) / 0.05)] = 99
    return Grid(-0.525, -0.525, 0.0, 0.05, 40, 40, data)


def test_choose_without_timing_is_the_old_rule():
    got = choose(EAST, GOAL, NORTH, GOAL, _grid([(0.51, 0.01)]), False, 10.0)
    assert (got.look, got.verdict, got.note) == ("other", BLOCKED, None)
    assert got.found[:2] == pytest.approx((0.5, 0.0))
    got = choose(EAST, GOAL, NORTH, GOAL, _grid(), False, 10.0)
    assert (got.verdict, got.found) == (KEEP, OPEN)
    got = choose(EAST, GOAL, NORTH, GOAL, _grid([(0.51, 0.01)]), True, 10.0)  # 묵은 격자
    assert (got.verdict, got.found) == ("silent", UNKNOWN)
    assert choose(EAST, GOAL, EAST, GOAL, None, False, 10.0).verdict == "same"


def test_choose_with_timing_holds_then_reports_the_change():
    timed = Timed(TIMING)
    grid = _grid([(0.51, 0.01)])
    around = line((0.0, 0.0), (0.0, 1.4), (1.0, 1.4), GOAL)  # 2.8 m(격자 안), EAST는 2.0 m
    got = choose(EAST, GOAL, around, GOAL, grid, False, 10.0, timed=timed)
    assert (got.verdict, got.note) == (KEEP, HELD)
    timed.answered(got.look, got.verdict, EAST[got.start:], 10.0)
    got = choose(EAST, GOAL, around, GOAL, grid, False, 12.0, timed=timed)
    assert (got.verdict, got.note) == (BLOCKED, None)
    timed.answered(got.look, got.verdict, EAST[got.start:], 12.0)
    # 깜빡임이 꺼져 더 짧은 EAST가 다시 나와도 떠난 길이 hold_s 동안 깨끗해야 한다
    got = choose(around, GOAL, EAST, GOAL, _grid(), False, 13.0, timed=timed)
    assert (got.verdict, got.note) == (KEEP, NO_RETURN)
    assert choose(around, GOAL, EAST, GOAL, _grid(), False, 13.0).verdict == SHORTER  # 끄면 바로
