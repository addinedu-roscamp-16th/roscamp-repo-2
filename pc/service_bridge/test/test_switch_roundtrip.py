# ---- 왕복 시험 도구(S7)의 순수 판정: DB · ROS 없이 ----
from __future__ import annotations

from service_bridge.tools import switch_roundtrip_judge as sr


def test_syncing_after_since_counts():
    assert sr.saw_syncing([(1.0, "RUNNING"), (5.0, "SYNCING"), (6.0, "RUNNING")], since=4.0)


def test_syncing_before_since_is_a_miss():
    assert not sr.saw_syncing([(1.0, "SYNCING"), (5.0, "RUNNING")], since=4.0)


def test_no_events_is_a_miss():
    assert not sr.saw_syncing([], since=0.0)


def test_syncing_at_since_counts():
    assert sr.saw_syncing([(4.0, "SYNCING")], since=4.0)


def test_switch_idle():
    assert sr.switch_idle({"work_state": {"switch": None}})
    assert not sr.switch_idle({"work_state": {"switch": {"phase": "WAITING"}}})
    assert not sr.switch_idle(None)
    assert not sr.switch_idle({"work_state": {}})


def test_directions_alternate_starting_with_test():
    assert sr.directions(2) == ["TEST", "NORMAL", "TEST", "NORMAL"]


def test_confirm_syncing_waits_grace_then_sees_it():
    events, clock = [], [0.0]

    def sleep(sec):
        clock[0] += sec
        if clock[0] >= 1.0:
            events.append((clock[0], "SYNCING"))

    assert sr.confirm_syncing(lambda: list(events), 0.0, 2.0, sleep=sleep, now=lambda: clock[0])


def test_confirm_syncing_gives_up_after_grace():
    clock = [0.0]

    def sleep(sec):
        clock[0] += sec

    assert not sr.confirm_syncing(lambda: [], 0.0, 1.0, sleep=sleep, now=lambda: clock[0])
    assert clock[0] >= 1.0


def test_confirm_syncing_no_wait_when_already_seen():
    assert sr.confirm_syncing(lambda: [(1.0, "SYNCING")], 0.5, 2.0,
                              sleep=lambda s: 1 / 0, now=lambda: 0.0)


def test_summary_exit_codes():
    assert sr.summary_line(40, 40, 0, False)[1] == 0
    assert sr.summary_line(40, 40, 1, False)[1] == 1
    assert sr.summary_line(40, 12, 0, False)[1] == 1   # 계획보다 덜 돎
    text, code = sr.summary_line(40, 12, 0, True)       # Ctrl-C
    assert code == 1 and "끊김" in text and "12" in text
