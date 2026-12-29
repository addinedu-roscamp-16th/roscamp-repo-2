"""가짜 Pode 하트비트 감시. ROS 없이 돈다."""
from fake_robots.beat_watch import STALL_GAP_S, WAKE_GRACE_S, BeatWatch

TICK = 0.05


def ticks(watch, start, end):
    t = start
    while t < end + 1e-9:
        watch.tick(t)
        t += TICK
    return t - TICK


def test_lost_after_the_timeout_while_the_node_runs():
    w = BeatWatch(0.5, now=0.0)
    last = ticks(w, 0.0, 0.45)
    assert not w.lost(last)
    last = ticks(w, last + TICK, 0.6)
    assert w.lost(last)


def test_a_beat_resets_it():
    w = BeatWatch(0.5, now=0.0)
    ticks(w, 0.0, 0.4)
    w.beat(0.4)
    last = ticks(w, 0.45, 0.85)
    assert not w.lost(last)


def test_zero_timeout_never_loses():
    w = BeatWatch(0.0, now=0.0)
    assert not w.lost(ticks(w, 0.0, 10.0))


def test_a_stall_past_the_deadline_waits_briefly_for_held_beats():
    # 같은 프로세스가 0.8 s 멈췄다 깨면 보내는 쪽도 멈춰 있었다. 깬 틱에서 끊김이라 하지 않는다
    w = BeatWatch(0.5, now=0.0)
    ticks(w, 0.0, 0.2)
    w.beat(0.2)
    w.tick(0.25)
    w.tick(1.05)
    assert not w.lost(1.05)
    w.beat(1.1)  # 깨어난 보내는 쪽의 하트비트가 들어온다
    assert not w.lost(ticks(w, 1.1, 1.55))


def test_a_real_loss_after_a_stall_is_found_after_the_brief_wait():
    w = BeatWatch(0.5, now=0.0)
    ticks(w, 0.0, 0.2)
    w.beat(0.2)
    w.tick(0.25)
    w.tick(1.05)  # 0.8 s 멈춤 뒤 하트비트가 더 오지 않는다
    assert not w.lost(ticks(w, 1.1, 1.05 + WAKE_GRACE_S - TICK))
    assert w.lost(ticks(w, 1.05 + WAKE_GRACE_S, 1.05 + WAKE_GRACE_S))


def test_a_stall_well_before_the_deadline_changes_nothing():
    # 기한보다 한참 전에 깨면 기다릴 까닭이 없다. 멈춘 시간도 기다린 시간이다
    w = BeatWatch(0.5, now=0.0)
    w.tick(0.05)
    w.tick(0.2)
    assert not w.lost(ticks(w, 0.25, 0.5))
    assert w.lost(ticks(w, 0.55, 0.55))


def test_waking_just_before_the_deadline_also_waits():
    w = BeatWatch(0.5, now=0.0)
    w.tick(0.05)
    w.tick(0.45)
    assert not w.lost(ticks(w, 0.5, 0.45 + WAKE_GRACE_S - TICK))
    assert w.lost(ticks(w, 0.45 + WAKE_GRACE_S, 0.45 + WAKE_GRACE_S))


def test_slow_ticks_cannot_put_off_a_loss_for_long():
    # 틱이 2 s마다만 돌아도 기다리는 틈은 한 구간에 한 번이다
    w = BeatWatch(0.5, now=0.0)
    w.tick(2.0)
    assert not w.lost(2.0)
    w.tick(4.0)
    assert w.lost(4.0)


def test_a_stall_before_the_beat_gives_no_extra_time():
    # 멈춘 동안 들어온 하트비트를 깬 틱보다 먼저 받았다. 기한은 그 하트비트에서 센다
    w = BeatWatch(0.5, now=0.0)
    w.tick(0.05)
    w.beat(1.0)
    w.tick(1.01)
    assert not w.lost(ticks(w, 1.06, 1.46))
    assert w.lost(ticks(w, 1.51, 1.51))


def test_a_beat_received_during_the_gap_gets_no_wait_even_with_a_short_timeout():
    # 시간 초과가 틈보다 짧아도, 틱 사이에 받은 하트비트 뒤로는 멈춘 적이 없다
    w = BeatWatch(0.2, now=0.0)
    w.tick(0.05)
    w.beat(1.0)
    w.tick(1.01)
    assert not w.lost(ticks(w, 1.06, 1.16))
    assert w.lost(ticks(w, 1.21, 1.21))


def test_a_stall_right_after_a_beat_still_waits():
    # 하트비트를 받은 바로 뒤에 멈췄다(목표 접수도 하트비트다). 멈춤은 그 하트비트부터 센다
    w = BeatWatch(0.5, now=0.0)
    w.tick(0.05)
    w.beat(0.06)
    w.tick(1.0)
    assert not w.lost(ticks(w, 1.0, 1.0 + WAKE_GRACE_S - TICK))
    assert w.lost(ticks(w, 1.0 + WAKE_GRACE_S, 1.0 + WAKE_GRACE_S))


def test_small_tick_delays_still_count():
    # 틱이 조금씩 늦는 것은 멈춤이 아니다
    w = BeatWatch(0.5, now=0.0)
    t = 0.0
    while t < 0.6:
        w.tick(t)
        t += STALL_GAP_S * 0.9
    assert w.lost(t - STALL_GAP_S * 0.9)
