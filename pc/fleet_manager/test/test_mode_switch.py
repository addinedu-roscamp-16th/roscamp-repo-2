"""모드 전환 판단(C-01 ⑤ RQ-F7 · F-20): 같은 전환의 central SYNCING · RUNNING · 주문판, 30초, 사건."""
from fleet_manager.mode_switch import ModeSwitch

S, R = "SYNCING", "RUNNING"


def started(sw=None, at=100.0, idle=True):
    sw = sw or ModeSwitch()
    assert sw.start("NORMAL", at, idle) is None
    return sw


def test_not_switching_every_board_is_usable():
    assert ModeSwitch().board_usable() is True


def test_syncing_running_board_after_the_start_is_usable():
    sw = started()
    assert sw.board_usable() is False
    sw.on_central_state(S, 101.0); sw.on_board(101.5)
    assert sw.board_usable() is False            # RUNNING 전 주문판
    sw.on_central_state(R, 102.0)
    assert sw.board_usable() is False            # RUNNING 뒤 주문판 아직 없음
    sw.on_board(103.0)
    assert sw.board_usable() is True


def test_central_that_finished_just_before_the_mode_counts():
    sw = ModeSwitch()
    sw.on_central_state(R, 10.0)
    sw.on_central_state(S, 96.0); sw.on_central_state(R, 97.0); sw.on_board(98.0)
    started(sw, at=100.0)
    assert sw.board_usable() is True


def test_a_syncing_older_than_five_seconds_does_not_count():
    sw = ModeSwitch()
    sw.on_central_state(S, 94.0); sw.on_central_state(R, 95.0); sw.on_board(99.0)
    started(sw, at=100.0)
    assert sw.board_usable() is False


def test_still_syncing_at_the_start_counts():
    sw = ModeSwitch()
    sw.on_central_state(S, 50.0)
    started(sw, at=100.0)
    sw.on_central_state(R, 101.0); sw.on_board(101.2)
    assert sw.board_usable() is True


def test_repeated_states_are_not_changes():
    sw = ModeSwitch()
    sw.on_central_state(S, 90.0); sw.on_central_state(R, 91.0)
    for t in range(92, 100):
        sw.on_central_state(R, float(t))          # 1초마다 같은 RUNNING
    started(sw, at=100.0)
    sw.on_board(100.5)
    assert sw.board_usable() is False


def test_a_full_queue_stops_with_one_warning():
    sw = ModeSwitch()
    ev = sw.start("NORMAL", 100.0, False)
    assert (ev.level, ev.code, ev.detail) == ("WARN", "MODE_SWITCH_INCOMPLETE", "report queue not empty")
    assert sw.active and sw.waiting_queue and not sw.board_usable()
    sw.on_recovered(2, 0)
    assert not sw.recovered
    assert sw.check(200.0, True, [], []) is None


def test_a_stopped_switch_resumes_once_and_counts_thirty_seconds_from_then():
    sw = ModeSwitch()
    sw.start("NORMAL", 100.0, False)
    sw.resume(150.0)
    assert not sw.waiting_queue and sw.mode == "NORMAL"
    sw.resume(151.0)                                        # 두 번째는 아무것도 안 함
    assert sw.check(179.9, False, [], []) is None           # 150부터 30초
    assert sw.check(180.0, False, [], []).detail == "mode=NORMAL missing=central,list"
    sw.on_central_state(S, 181.0); sw.on_central_state(R, 182.0); sw.on_board(183.0)
    sw.on_recovered(2, 0)
    assert sw.check(184.0, True, [], []).code == "MODE_SWITCHED"


def test_switched_when_recovered_open_and_settled():
    sw = started()
    sw.on_central_state(S, 101.0); sw.on_central_state(R, 102.0); sw.on_board(103.0)
    sw.on_recovered(2, 3)
    assert sw.check(104.0, False, [], []) is None          # 배정이 아직 닫힘
    assert sw.check(104.1, True, ["pode2"], []) is None    # 로봇이 아직 못 맞춤
    ev = sw.check(104.2, True, [], ["pode3"])
    assert (ev.level, ev.code, ev.detail) == (
        "INFO", "MODE_SWITCHED", "mode=NORMAL epoch=2 open_trips=3 offline=pode3")
    assert not sw.active and sw.check(105.0, True, [], []) is None


def test_incomplete_once_after_thirty_seconds_then_switched():
    sw = started()
    assert sw.check(129.9, False, ["pode2"], []) is None
    ev = sw.check(130.0, False, ["pode2"], [])
    assert (ev.level, ev.code, ev.detail) == (
        "WARN", "MODE_SWITCH_INCOMPLETE", "mode=NORMAL missing=central,list,pode2")
    assert sw.check(131.0, False, ["pode2"], []) is None
    sw.on_central_state(S, 132.0); sw.on_central_state(R, 133.0); sw.on_board(134.0)
    sw.on_recovered(2, 0)
    assert sw.check(135.0, True, [], []).code == "MODE_SWITCHED"


def test_a_second_switch_replaces_the_first():
    sw = started(at=100.0)
    sw.on_recovered(2, 0)                                   # 앞 전환의 회복
    assert sw.start("TEST", 110.0, True) is None
    assert not sw.recovered
    assert sw.check(135.0, True, [], []) is None            # 앞 전환의 30초(130)로 세지 않음
    assert sw.check(140.0, True, [], []).detail == "mode=TEST missing=central,list"


# ---- 앞 전환 뒤 다시 전환 (최종 리뷰 M8 되돌림, Ruling M10) ----
def test_a_switch_after_an_incomplete_one_uses_the_syncing_just_before_it():
    sw = ModeSwitch()
    sw.on_central_state(R, 90.0)
    sw.start("REAL", 100.0, True)                           # A: central이 끝내 SYNCING을 안 냄
    assert sw.check(131.0, True, [], []).code == "MODE_SWITCH_INCOMPLETE"
    sw.on_central_state(S, 497.0); sw.on_central_state(R, 498.0)
    sw.start("TEST", 498.5, True)                           # B: central이 먼저 움직임 ((나))
    sw.on_board(499.0)
    assert sw.central_ready() is True


def test_a_second_switch_while_central_still_syncing_can_finish():
    sw = ModeSwitch()
    sw.on_central_state(R, 90.0)
    started(sw, at=100.0)
    sw.on_central_state(S, 100.5)
    sw.start("TEST", 103.0, True)                           # (다): 시작 때 이미 SYNCING
    sw.on_central_state(R, 104.0); sw.on_board(104.5)
    assert sw.central_ready() is True
