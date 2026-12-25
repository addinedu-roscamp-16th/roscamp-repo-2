"""서 있는 로봇의 AMCL 다시 맞추기: 언제 부를지(ROS 없음)."""
import math

import pytest
from pode_fsm.amcl_refresh import STILL_V, STILL_W, AmclRefresh, RefreshParams


def ticks(refresh, t0, t1, v=0.0, w=0.0, step=0.1):
    """t0 ~ t1 동안 step마다(odom처럼) 속도를 넣고 due를 물어, 부른(mark한) 시각을 돌려준다."""
    out, n, t = [], 0, t0
    while t <= t1 + 1e-9:
        refresh.see(t, v, w)
        if refresh.due(t):
            refresh.mark(t)
            out.append(round(t, 3))
        n += 1
        t = t0 + n * step
    return out


def test_first_call_after_still_s_then_every_period():
    r = AmclRefresh(RefreshParams(period_s=2.0, still_s=1.0))
    assert ticks(r, 0.0, 7.0) == [1.0, 3.0, 5.0, 7.0]
    assert r.count == 4


def test_moving_never_calls():
    r = AmclRefresh()
    assert ticks(r, 0.0, 10.0, v=0.12) == []
    assert ticks(r, 10.0, 20.0, w=0.3) == []
    assert r.still_for(20.0) == 0.0


def test_motion_resets_both_clocks():
    r = AmclRefresh(RefreshParams(period_s=2.0, still_s=1.0))
    assert ticks(r, 0.0, 3.0) == [1.0, 3.0]
    assert ticks(r, 3.1, 4.0, v=0.1) == []  # 움직임
    # 다시 서면 처음처럼 still_s 뒤에 첫 번째(앞의 마지막 시각을 이어 쓰지 않는다)
    assert ticks(r, 4.1, 8.1) == [5.1, 7.1]


def test_short_pause_shorter_than_still_s_does_not_call():
    r = AmclRefresh(RefreshParams(still_s=1.0))
    out = []
    for k in range(20):  # 0.6 s 서고 0.4 s 가기를 되풀이
        out += ticks(r, k * 1.0, k * 1.0 + 0.5)
        out += ticks(r, k * 1.0 + 0.6, k * 1.0 + 0.9, v=0.1)
    assert out == []


@pytest.mark.parametrize("v, w, still", [
    (0.0, 0.0, True), (STILL_V, STILL_W, True), (-STILL_V, -STILL_W, True),
    (STILL_V * 1.01, 0.0, False), (0.0, STILL_W * 1.01, False), (0.0, -0.3, False),
    (math.nan, 0.0, False), (0.0, math.nan, False)])
def test_still_band_edges(v, w, still):
    r = AmclRefresh(RefreshParams(still_s=0.0))
    r.see(0.0, v, w)
    assert r.due(0.0) is still


def test_odom_tick_noise_inside_the_band_keeps_standing():
    # 실물 odom: 서 있어도 바퀴 눈금으로 |w|가 한 표본씩 0.03 ~ 0.047 rad/s 튄다
    r = AmclRefresh(RefreshParams(period_s=2.0, still_s=1.0))
    out = []
    for n in range(100):  # 30 Hz odom 3.3 s
        t = n / 30
        r.see(t, 0.0, 0.047 if n % 7 == 3 else 0.0)
        if r.due(t):
            r.mark(t)
            out.append(t)
    assert len(out) == 2
    assert 0.95 <= out[0] <= 1.0 and 1.95 <= out[1] - out[0] <= 2.0


def test_due_does_not_change_state_until_mark():
    r = AmclRefresh(RefreshParams(period_s=2.0, still_s=0.0))
    r.see(0.0, 0.0, 0.0)
    assert r.due(0.0) and r.due(0.0)
    r.mark(0.0)
    assert not r.due(1.0) and r.count == 1


def test_skipped_period_is_not_counted_and_waits_a_period():
    r = AmclRefresh(RefreshParams(period_s=2.0, still_s=0.0))
    r.see(0.0, 0.0, 0.0)
    r.mark(0.0, called=False)  # 앞 요청이 아직이거나 AMCL이 없어 건너뜀
    assert r.count == 0
    assert not r.due(1.0) and r.due(2.0)


def test_early_odom_within_slack_still_counts_but_not_twice_per_period():
    r = AmclRefresh(RefreshParams(period_s=2.0, still_s=1.0))
    r.see(0.0, 0.0, 0.0)
    assert r.due(0.98)  # odom이 20 ms 일찍
    r.mark(0.98)
    assert not r.due(1.5)
    assert r.due(2.97)
    r.mark(2.97)
    assert not r.due(3.0)


@pytest.mark.parametrize("kwargs", [dict(period_s=0.0), dict(period_s=0.4), dict(period_s=math.inf),
                                    dict(period_s=math.nan), dict(still_s=-1.0), dict(still_s=math.nan)])
def test_bad_params_are_refused(kwargs):
    with pytest.raises(ValueError):
        RefreshParams(**kwargs)
