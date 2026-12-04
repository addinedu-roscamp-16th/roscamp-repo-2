"""nav_goal 구간 길 보고(ROS 없음): 줄이기, 보낼지 판단, 구간 끝의 빈 보고."""
import math

import pytest
from pode_fsm.plan_report import PlanParams, PlanReport, PlanSend, reduce_path

SEG = ("o1", 2)
P = PlanParams()  # 0.02 m, 40점, 0.05 m, 1.0 s


def dense(points, step=0.01):
    """꼭짓점 사이를 step 간격으로 채운 길(플래너 길처럼)."""
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        n = max(1, round(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
                for i in range(1, n + 1)]
    return out


L_PATH = dense([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)])


def report(path, seg=SEG, now=0.0, r=None, target=None):
    r = r or PlanReport(P)
    return r, r.on_path(seg, reduce_path(path, P.tolerance_m, P.max_points), now, target)


# ---- 줄이기 ----
def test_reduction_keeps_both_ends_and_the_bend():
    assert reduce_path(L_PATH, 0.02, 40) == [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]


def test_points_within_the_tolerance_are_dropped_and_points_beyond_are_kept():
    wobble = [(0.0, 0.0), (0.5, 0.01), (1.0, 0.0), (1.5, 0.05), (2.0, 0.0)]
    assert reduce_path(wobble, 0.02, 40) == [(0.0, 0.0), (1.0, 0.0), (1.5, 0.05), (2.0, 0.0)]


def test_the_point_count_is_capped_by_raising_the_tolerance():
    zigzag = [(0.1 * i, 0.1 * (i % 2)) for i in range(100)]
    out = reduce_path(zigzag, 0.02, 10)
    assert 2 <= len(out) <= 10
    assert out[0] == zigzag[0] and out[-1] == zigzag[-1]


def test_a_straight_path_keeps_two_points_and_a_single_point_path_stays_short():
    assert reduce_path(dense([(0.0, 0.0), (2.0, 0.0)]), 0.02, 40) == [(0.0, 0.0), (2.0, 0.0)]
    assert reduce_path([(1.0, 1.0), (1.0, 1.0)], 0.02, 40) == [(1.0, 1.0)]
    assert reduce_path([], 0.02, 40) == []


def test_two_points_survive_even_a_cap_below_two():
    assert len(reduce_path(L_PATH, 0.02, 1)) == 2


# ---- 보낼지 판단 ----
def test_the_first_path_of_a_segment_is_sent():
    _, out = report(L_PATH)
    assert out == [PlanSend("o1", 2, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0)))]


def test_nothing_is_sent_when_no_nav_goal_segment_runs():
    _, out = report(L_PATH, seg=None)
    assert out == []


def test_the_same_path_again_is_not_sent():
    r, _ = report(L_PATH)
    _, out = report(L_PATH, now=5.0, r=r)
    assert out == []


def test_the_remaining_part_of_the_sent_path_is_not_sent():
    r, _ = report(L_PATH)
    # 로봇이 (1.0, 0.3)까지 오고 1 cm 비켜 선 자리에서 다시 계획한 길
    rest = dense([(0.99, 0.3), (1.0, 0.31), (1.0, 1.0)])
    _, out = report(rest, now=5.0, r=r)
    assert out == []


def test_a_path_moved_by_more_than_change_m_is_sent_again():
    r, _ = report(L_PATH)
    other = dense([(0.0, 0.0), (0.0, 1.0), (1.0, 1.0)])
    _, out = report(other, now=5.0, r=r)
    assert out == [PlanSend("o1", 2, ((0.0, 0.0), (0.0, 1.0), (1.0, 1.0)))]


def test_a_detour_in_the_middle_of_a_segment_is_seen_between_the_reduced_points():
    r, _ = report(dense([(0.0, 0.0), (2.0, 0.0)]))
    # 끝점은 같고 가운데만 0.10 m 비킨 길
    detour = dense([(0.0, 0.0), (0.8, 0.0), (0.9, 0.1), (1.1, 0.1), (1.2, 0.0), (2.0, 0.0)])
    _, out = report(detour, now=5.0, r=r)
    assert len(out) == 1


def test_a_changed_path_waits_for_the_minimum_period():
    r, _ = report(L_PATH, now=10.0)
    other = dense([(0.0, 0.0), (0.0, 1.0), (1.0, 1.0)])
    _, early = report(other, now=10.5, r=r)
    _, late = report(other, now=11.0, r=r)
    assert early == [] and len(late) == 1


def test_a_path_that_does_not_end_at_the_segment_target_is_not_sent():
    """앞 구간 goal의 길이 늦게 와도 새 구간의 길로 보내지 않는다."""
    _, out = report(L_PATH, target=(2.0, 2.0))
    assert out == []
    _, out = report(L_PATH, target=(1.0, 1.03))
    assert len(out) == 1


# ---- 구간 끝 ----
def test_the_end_of_a_segment_sends_one_empty_report():
    r, _ = report(L_PATH)
    assert r.on_segment(None) == [PlanSend("o1", 2, ())]
    assert r.on_segment(None) == []


def test_a_segment_that_never_sent_a_path_sends_no_empty_report():
    r = PlanReport(P)
    assert r.on_segment(SEG) == []
    assert r.on_segment(None) == []


def test_a_new_segment_ends_the_old_one_and_sends_its_first_path_at_once():
    r, _ = report(L_PATH, now=10.0)
    _, out = report(L_PATH, seg=("o1", 3), now=10.1, r=r)
    assert out == [PlanSend("o1", 2, ()),
                   PlanSend("o1", 3, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0)))]


def test_a_path_for_a_segment_that_has_ended_is_not_sent():
    r, _ = report(L_PATH)
    r.on_segment(None)
    _, out = report(L_PATH, seg=None, now=5.0, r=r)
    assert out == []


def test_an_unchanged_path_is_sent_again_after_the_refresh_period():
    # 관제는 오래된 길을 쓰지 않는다. 길이 그대로여도 구간이 길면 남은 길을 다시 알린다
    r, _ = report(L_PATH)
    rest = dense([(1.0, 0.3), (1.0, 1.0)])
    _, out = report(rest, now=P.refresh_s - 0.1, r=r)
    assert out == []
    _, out = report(rest, now=P.refresh_s, r=r)
    assert out == [PlanSend("o1", 2, ((1.0, 0.3), (1.0, 1.0)))]
    _, out = report(rest, now=P.refresh_s + 1.0, r=r)
    assert out == []
    _, out = report(rest, now=2 * P.refresh_s, r=r)
    assert len(out) == 1


def test_the_last_path_is_sent_again_on_the_tick_when_no_new_path_comes():
    # 로봇이 서서 기다리면 새 길이 오지 않는다. 그래도 달리는 구간의 길은 관제에서 낡지 않아야 한다
    r, first = report(L_PATH)
    assert r.on_tick(SEG, P.refresh_s - 0.1) == []
    assert r.on_tick(SEG, P.refresh_s) == first
    assert r.on_tick(SEG, P.refresh_s + 1.0) == []
    assert r.on_tick(SEG, 2 * P.refresh_s) == first
    # 구간이 끝나면 빈 보고 한 번이고 그 뒤에는 다시 알리지 않는다
    assert r.on_tick(None, 2 * P.refresh_s + 1.0) == [PlanSend("o1", 2, ())]
    assert r.on_tick(None, 5 * P.refresh_s) == []


def test_a_changed_path_right_after_a_refresh_is_not_held_back():
    # 다시 알림은 최소 간격을 새로 세지 않는다: 바로 뒤에 온 바뀐 길이 나간다
    r, _ = report(L_PATH)
    assert len(r.on_tick(SEG, P.refresh_s)) == 1
    moved = dense([(0.0, 0.0), (0.5, 0.5), (1.0, 1.0)])
    _, out = report(moved, now=P.refresh_s + 0.1, r=r)
    assert out == [PlanSend("o1", 2, ((0.0, 0.0), (1.0, 1.0)))]
    # 바뀐 길을 보낸 뒤에는 다시 알림도 그때부터 센다
    assert r.on_tick(SEG, P.refresh_s + 5.0) == []
    assert len(r.on_tick(SEG, 2 * P.refresh_s + 0.1)) == 1


def test_the_tick_sends_nothing_for_a_segment_without_a_path():
    r = PlanReport(P)
    assert r.on_tick(SEG, 100.0) == []


def test_reduction_keeps_a_stretch_that_goes_out_and_comes_back_on_the_same_line():
    out = reduce_path(dense([(0.0, 0.0), (2.0, 0.0), (1.0, 0.0)]), P.tolerance_m, P.max_points)
    assert out == [(0.0, 0.0), (2.0, 0.0), (1.0, 0.0)]


def test_a_zero_refresh_period_never_sends_an_unchanged_path_again():
    r = PlanReport(PlanParams(refresh_s=0.0))
    report(L_PATH, r=r)
    _, out = report(L_PATH, now=1000.0, r=r)
    assert out == []
    assert r.on_tick(SEG, 2000.0) == []


@pytest.mark.parametrize("bad", [{"max_points": 1}, {"tolerance_m": 0.0}, {"refresh_s": -1.0},
                                 {"change_m": -1.0}, {"min_period_s": -0.1}])
def test_bad_params_are_refused(bad):
    with pytest.raises(ValueError):
        PlanParams(**bad)
