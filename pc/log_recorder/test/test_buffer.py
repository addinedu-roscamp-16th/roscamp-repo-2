import threading
import time

from log_recorder.buffer import Row, RowBuffer


def mk(topic, recv, n=0, key=None):
    return Row(ts_ns=recv, ts_source="recv", recv_ns=recv, topic=topic, key=key,
               type="t", system_mode="NORMAL", data={"n": n})


def test_state_slot_keeps_latest_and_counts_merged():
    b = RowBuffer()
    b.put_state(mk("/s", 1, 1))
    b.put_state(mk("/s", 2, 2))
    assert b.pending() == 1
    rows = b.take(10)
    assert [r.data["n"] for r in rows] == [2]
    dropped, merged = b.take_counts()
    assert merged == {"/s": 1} and dropped == {}


def test_event_overflow_drops_oldest():
    b = RowBuffer(event_cap=3)
    for i in range(1, 6):
        b.put_event(mk("/central/events", i, i))
    assert [r.data["n"] for r in b.take(10)] == [3, 4, 5]
    dropped, _ = b.take_counts()
    assert dropped == {"/central/events": 2}


def test_take_respects_limit_and_order():
    b = RowBuffer()
    b.put_event(mk("/e", 5))
    b.put_state(mk("/s1", 2))
    b.put_event(mk("/e", 4))
    b.put_state(mk("/s2", 6))
    b.put_event(mk("/e", 1))
    first = b.take(3)
    assert [r.recv_ns for r in first] == [1, 2, 4]
    assert b.pending() == 2
    assert [r.recv_ns for r in b.take(10)] == [5, 6]
    assert b.pending() == 0


def test_take_counts_resets():
    b = RowBuffer(event_cap=1)
    b.put_event(mk("/e", 1))
    b.put_event(mk("/e", 2))
    b.put_state(mk("/s", 1))
    b.put_state(mk("/s", 2))
    assert b.take_counts() == ({"/e": 1}, {"/s": 1})
    assert b.take_counts() == ({}, {})


def test_wait_returns_early_when_min_rows():
    b = RowBuffer()
    threading.Timer(0.05, lambda: b.put_event(mk("/e", 1))).start()
    t0 = time.monotonic()
    b.wait(5.0, 1)
    assert time.monotonic() - t0 < 2.0
    assert b.pending() == 1


def test_wait_times_out():
    b = RowBuffer()
    t0 = time.monotonic()
    b.wait(0.1, 1)
    assert 0.08 <= time.monotonic() - t0 < 2.0


def test_wake_returns_promptly():
    b = RowBuffer()
    threading.Timer(0.05, b.wake).start()
    t0 = time.monotonic()
    b.wait(5.0, 1)
    assert time.monotonic() - t0 < 2.0


def test_wake_before_wait_is_not_lost_and_is_one_shot():
    b = RowBuffer()
    b.wake()
    t0 = time.monotonic()
    b.wait(5.0, 1)
    assert time.monotonic() - t0 < 1.0
    t0 = time.monotonic()
    b.wait(0.15, 1)
    assert time.monotonic() - t0 >= 0.12
