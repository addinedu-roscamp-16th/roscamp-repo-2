"""보고 대기열 시험(ROS 없이 돈다). 시계는 now 인자로 넣는다."""
import pytest
from fleet_core.common.commands import (
    CANCELED,
    HELD,
    HOLD_ROBOT_FAULT,
    PARTIAL,
    SHIPPED,
    ReportOrderCmd,
    ReportTripCmd,
)
from fleet_manager.report_queue import (
    COMM_NAMES,
    COMMAND,
    EVENT,
    HELLO,
    ORDER,
    TRIP,
    CommandReport,
    EventReport,
    ReportQueue,
    TripReport,
    comm_ref,
)

READY = {HELLO: True, TRIP: True, ORDER: True, COMMAND: True, EVENT: True}


def new_queue(max_in_flight=4):
    # 지연 배수 1.0: 시각 시험이 지터 없이 돈다
    return ReportQueue("boot-1", 1.0, 10.0, 3.0, max_in_flight, rand=lambda: 0.5)


def ready_queue(**kw):
    # hello에 epoch 7을 받은 큐
    q = new_queue(**kw)
    [h] = q.due(0.0, READY)
    q.answer(h.key, 0.0, True, 7)
    return q


def trip(trip_id="T-1", status="ASSIGNED"):
    return ReportTripCmd(trip_id, "pode1", status, {}, {})


def test_hello_is_sent_first_and_resent_with_the_same_boot_id():
    q = new_queue()
    [s] = q.due(0.0, READY)
    assert (s.kind, s.payload) == (HELLO, "boot-1")
    assert q.expire(3.0) == [s.key]
    assert q.due(3.9, READY) == [] and q.due(4.0, READY)[0].payload == "boot-1"


def test_reports_wait_for_the_epoch():
    q = new_queue()
    q.add(ReportTripCmd("T-1", "pode1", "ASSIGNED", {}, {}))
    [h] = q.due(0.0, READY)
    assert h.kind == HELLO and q.epoch is None
    q.answer(h.key, 0.0, True, 7)
    assert q.epoch == 7
    [s] = q.due(0.1, READY)
    assert s.kind == TRIP and (s.payload.epoch, s.payload.n, s.payload.status) == (7, 1, "ASSIGNED")


def test_backoff_doubles_to_ten_seconds_after_each_failure():
    # 답 없음 → 3초 한도 → 1, 2, 4, 8, 10, 10초 뒤 다시 보냄. 다시 보낼 때 n은 같음
    q = ready_queue()
    q.add(trip())
    sent_at = []  # due가 TRIP을 낸 시각 목록
    sends = []
    for i in range(140):
        t = i * 0.5
        q.expire(t)
        for s in q.due(t, READY):
            sent_at.append(t)
            sends.append(s)
    gaps = [b - a for a, b in zip(sent_at, sent_at[1:], strict=False)][:6]
    assert gaps == [3 + 1, 3 + 2, 3 + 4, 3 + 8, 3 + 10, 3 + 10]
    assert {s.payload.n for s in sends} == {1}


def test_a_trip_refusal_is_retried_like_no_answer():
    q = ready_queue()
    q.add(trip())
    [s] = q.due(1.0, READY)
    assert q.answer(s.key, 1.5, False) is None
    assert q.due(2.4, READY) == []
    [again] = q.due(2.5, READY)
    assert again.kind == TRIP and again.payload.n == s.payload.n
    assert again.key != s.key


def test_a_waiting_report_is_replaced_by_the_newest():
    q = ready_queue()
    q.add(trip(status="ASSIGNED"))
    [s] = q.due(1.0, READY)
    q.add(trip(status="FILLING"))
    q.add(trip(status="TRANSPORTING"))
    assert q.due(1.1, READY) == []
    q.answer(s.key, 1.2, True)
    [nxt] = q.due(1.2, READY)
    assert (nxt.payload.status, nxt.payload.n) == ("TRANSPORTING", 2)
    q.answer(nxt.key, 1.3, True)
    assert q.due(60.0, READY) == []


def test_a_replacing_report_after_a_failure_gets_a_new_number():
    q = ready_queue()
    q.add(trip(status="ASSIGNED"))
    [s] = q.due(1.0, READY)
    q.add(trip(status="FILLING"))
    q.answer(s.key, 1.5, None)
    [nxt] = q.due(2.5, READY)
    assert (nxt.payload.status, nxt.payload.n, nxt.payload.stamp) == ("FILLING", 2, 2.5)


def test_numbers_count_across_trips():
    q = ready_queue()
    q.add(trip("T-1"))
    q.add(trip("T-2"))
    sends = q.due(1.0, READY)
    assert [(s.payload.trip_id, s.payload.n) for s in sends] == [("T-1", 1), ("T-2", 2)]


def test_one_trip_has_one_request_in_flight():
    q = ready_queue()
    q.add(trip(status="ASSIGNED"))
    [s] = q.due(1.0, READY)
    q.add(trip(status="FILLING"))
    assert q.due(1.5, READY) == []
    assert q.due(2.9, READY) == []


def test_final_report_goes_to_central_only_after_the_bridge_accepts():
    q = ready_queue()
    q.add(ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, ""))
    [t] = q.due(1.0, READY)
    assert t.kind == TRIP and t.payload.status == "SHIPPED"
    assert t.payload.placed == {"A": 1}
    assert q.due(1.1, READY) == []  # 아직 ORDER 없음
    q.answer(t.key, 1.2, True)
    [o] = q.due(1.2, READY)
    assert o.kind == ORDER and o.payload.status == SHIPPED


@pytest.mark.parametrize("status, hold, end, trip_status, reason", [
    (CANCELED, "", "", "CANCELLED", "NOTHING_TO_FILL"),
    (CANCELED, "", "OPERATOR_ABORT", "CANCELLED", "OPERATOR_ABORT"),
    (PARTIAL, "", "OPERATOR_ABORT", "PARTIAL", "OPERATOR_ABORT"),
    (PARTIAL, "", "", "PARTIAL", ""),
    (SHIPPED, "", "", "SHIPPED", ""),
    (HELD, HOLD_ROBOT_FAULT, "", HELD, HOLD_ROBOT_FAULT)])
def test_order_status_is_spelled_for_the_bridge(status, hold, end, trip_status, reason):
    q = ready_queue()
    cmd = ReportOrderCmd("T-1", "pode1", status, {}, {"A": 1}, "detail", hold, end)
    q.add(cmd)
    [t] = q.due(1.0, READY)
    assert (t.payload.status, t.payload.reason) == (trip_status, reason)
    q.answer(t.key, 1.1, True)
    [o] = q.due(1.1, READY)
    assert o.payload == cmd


def test_central_refusal_is_returned_and_not_retried():
    q = ready_queue()
    cmd = ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, "")
    q.add(cmd)
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, True)
    [o] = q.due(1.0, READY)
    now = 1.5
    assert q.answer(o.key, now, False) == cmd
    assert q.due(now + 60, READY) == []


def _order_in_flight(q, cmd):
    q.add(cmd)
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, True)
    [o] = q.due(1.0, READY)
    return o


def test_central_not_ready_is_retried_like_no_answer():
    q = ready_queue()
    cmd = ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, "")
    o = _order_in_flight(q, cmd)
    assert q.answer(o.key, 1.5, False, reason="NOT_READY") is None
    assert q.due(2.4, READY) == []  # 첫 간격 1 s (rand 0.5 -> 배수 1.0)
    [again] = q.due(2.5, READY)
    assert (again.kind, again.payload) == (ORDER, cmd)


def test_not_ready_backs_off_to_the_cap():
    q = ready_queue()
    cmd = ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, "")
    o = _order_in_flight(q, cmd)
    now = 1.5
    gaps = []
    for _ in range(5):
        assert q.answer(o.key, now, False, reason="NOT_READY") is None
        t = now
        while not (sends := q.due(t, READY)):
            t = round(t + 0.1, 6)
        gaps.append(round(t - now, 1))
        [o] = sends
        now = t
    assert gaps == [1.0, 2.0, 4.0, 8.0, 10.0]


def test_a_newer_report_replaces_one_waiting_after_not_ready():
    q = ready_queue()
    held = ReportOrderCmd("T-1", "pode1", HELD, {}, {"A": 1}, "", HOLD_ROBOT_FAULT)
    shipped = ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, "")
    o = _order_in_flight(q, held)
    assert q.answer(o.key, 1.5, False, reason="NOT_READY") is None  # HELD가 기다림
    q.add(shipped)
    [t2] = q.due(1.6, READY)
    assert t2.kind == TRIP and t2.payload.status == SHIPPED
    q.answer(t2.key, 1.7, True)
    [o2] = q.due(2.5, READY)
    assert (o2.kind, o2.payload) == (ORDER, shipped)


def test_other_central_refusals_are_still_returned():
    q = ready_queue()
    cmd = ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, "")
    o = _order_in_flight(q, cmd)
    assert q.answer(o.key, 1.5, False, reason="ORDER_STATE") == cmd
    assert q.due(60.0, READY) == []


def test_central_acceptance_returns_nothing():
    q = ready_queue()
    q.add(ReportOrderCmd("T-1", "pode1", SHIPPED, {}, {}, ""))
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, True)
    [o] = q.due(1.0, READY)
    assert q.answer(o.key, 1.5, True) is None
    assert q.due(60.0, READY) == []


def test_order_without_answer_is_retried():
    q = ready_queue()
    cmd = ReportOrderCmd("T-1", "pode1", SHIPPED, {}, {}, "")
    q.add(cmd)
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, True)
    [o] = q.due(1.0, READY)
    assert q.expire(4.0) == [o.key]
    assert q.due(4.9, READY) == []
    [again] = q.due(5.0, READY)
    assert (again.kind, again.payload) == (ORDER, cmd)


def test_order_reports_of_one_trip_replace_the_waiting_one():
    q = ready_queue()
    held = ReportOrderCmd("T-1", "pode1", HELD, {}, {"A": 1}, "", HOLD_ROBOT_FAULT)
    shipped = ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, "")
    q.add(held)
    [t1] = q.due(1.0, READY)
    q.answer(t1.key, 1.0, True)
    [o1] = q.due(1.0, READY)
    assert o1.payload == held
    q.add(shipped)
    [t2] = q.due(1.1, READY)
    assert t2.kind == TRIP and t2.payload.status == SHIPPED
    q.answer(t2.key, 1.2, True)
    assert q.due(1.2, READY) == []  # HELD의 ORDER가 아직 보내는 중
    q.answer(o1.key, 1.5, None)
    [o2] = q.due(2.5, READY)
    assert (o2.kind, o2.payload) == (ORDER, shipped)


def test_in_flight_limit_counts_trip_and_order():
    q = ready_queue(max_in_flight=1)
    q.add(trip("T-1"))
    q.add(trip("T-2"))
    [s1] = q.due(1.0, READY)
    assert s1.payload.trip_id == "T-1"
    assert q.due(1.1, READY) == []
    q.answer(s1.key, 1.2, True)
    [s2] = q.due(1.2, READY)
    assert s2.payload.trip_id == "T-2"


def test_in_flight_limit_counts_order_requests_too():
    q = ready_queue(max_in_flight=1)
    q.add(ReportOrderCmd("T-1", "pode1", SHIPPED, {}, {}, ""))
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, True)
    [o] = q.due(1.0, READY)
    assert o.kind == ORDER
    q.add(trip("T-2"))
    assert q.due(1.1, READY) == []
    q.answer(o.key, 1.2, True)
    [s] = q.due(1.2, READY)
    assert s.payload.trip_id == "T-2"


def test_not_ready_sends_nothing_and_does_not_back_off():
    q = ready_queue()
    q.add(trip())
    not_ready = {HELLO: True, TRIP: False, ORDER: True}
    assert q.due(1.0, not_ready) == []
    assert q.due(4.0, not_ready) == []
    [s] = q.due(5.0, READY)
    assert s.payload.n == 1
    q.expire(8.0)
    assert q.due(8.9, READY) == []
    assert q.due(9.0, READY)[0].payload.n == 1


def test_missing_ready_entry_means_not_ready():
    q = ready_queue()
    q.add(trip())
    assert q.due(1.0, {HELLO: True}) == []
    assert len(q.due(1.0, READY)) == 1


def test_a_late_answer_after_expiry_is_ignored():
    q = ready_queue()
    q.add(ReportOrderCmd("T-1", "pode1", SHIPPED, {}, {}, ""))
    [t] = q.due(1.0, READY)
    assert q.expire(4.0) == [t.key]
    assert q.answer(t.key, 4.1, True) is None
    assert q.due(4.5, READY) == []  # ORDER 줄에 오르지 않음
    [again] = q.due(5.0, READY)
    assert again.kind == TRIP
    q.answer(again.key, 5.1, True)
    [o] = q.due(5.1, READY)
    assert o.kind == ORDER
    assert q.due(5.2, READY) == []
    assert q.answer(t.key, 5.3, True) is None
    assert q.due(5.4, READY) == []


@pytest.mark.parametrize("rand, resend_at", [(0.0, 3.8), (1.0, 4.2)])
def test_retry_delay_is_within_plus_minus_20_percent(rand, resend_at):
    q = ReportQueue("boot-1", 1.0, 10.0, 3.0, 4, rand=lambda: rand)
    [s] = q.due(0.0, READY)
    assert q.expire(3.0) == [s.key]  # 응답 한도 3.0초 뒤 실패
    assert q.due(resend_at - 0.05, READY) == []
    assert q.due(resend_at + 0.05, READY)[0].kind == HELLO


# --- ReportCommand (관리 명령 결과) ---


def cmd(rid="r-1", result="ACCEPTED"):
    return CommandReport(rid, "force_partial", "T-1", result, "", "", 12.5)


def test_command_waits_for_epoch():
    q = new_queue()
    q.add_command(cmd())
    [h] = q.due(0.0, READY)
    assert h.kind == HELLO
    q.answer(h.key, 0.0, True, 7)
    [s] = q.due(0.1, READY)
    assert s.kind == COMMAND and s.payload == cmd()


@pytest.mark.parametrize("accepted", [False, None])
def test_command_is_resent_after_false_or_no_answer_and_dropped_after_true(accepted):
    q = ready_queue()
    q.add_command(cmd())
    [s] = q.due(1.0, READY)
    assert q.answer(s.key, 1.5, accepted) is None
    assert q.due(2.4, READY) == []
    [again] = q.due(2.5, READY)
    assert again.kind == COMMAND and again.payload == s.payload and again.key != s.key
    assert q.answer(again.key, 2.6, True) is None
    assert q.due(100.0, READY) == []


def test_final_after_unconfirmed_is_not_lost():
    q = ready_queue()
    q.add_command(cmd(result="UNCONFIRMED"))
    [u] = q.due(1.0, READY)
    q.add_command(cmd(result="ACCEPTED"))
    assert q.due(1.1, READY) == []  # 같은 칸은 한 번에 하나만
    assert q.answer(u.key, 1.2, True) is None
    [f] = q.due(1.2, READY)
    assert f.kind == COMMAND and f.payload.result == "ACCEPTED"
    assert q.answer(f.key, 1.3, True) is None
    assert q.due(100.0, READY) == []


def test_waiting_unconfirmed_is_replaced_by_final():
    q = ready_queue()
    q.add_command(cmd(result="UNCONFIRMED"))
    q.add_command(cmd(result="ACCEPTED"))
    [s] = q.due(1.0, READY)
    assert s.payload.result == "ACCEPTED"
    assert q.answer(s.key, 1.1, True) is None
    assert q.due(100.0, READY) == []


def test_command_is_not_counted_in_the_in_flight_limit():
    q = ready_queue(max_in_flight=1)
    q.add(trip("T-1"))
    [t] = q.due(1.0, READY)
    assert t.kind == TRIP
    q.add_command(cmd())
    [c] = q.due(1.0, READY)
    assert c.kind == COMMAND
    # 반대: COMMAND가 답을 기다리는 중에도 ReportTrip 하나는 나간다
    q2 = ready_queue(max_in_flight=1)
    q2.add_command(cmd())
    [c2] = q2.due(1.0, READY)
    q2.add(trip("T-2"))
    [t2] = q2.due(1.0, READY)
    assert c2.kind == COMMAND and t2.kind == TRIP


def test_command_does_not_bump_report_n():
    q = ready_queue()
    q.add_command(cmd())
    [c] = q.due(1.0, READY)
    q.answer(c.key, 1.1, True)
    q.add(trip())
    [t] = q.due(1.2, READY)
    assert t.kind == TRIP and t.payload.n == 1


def test_empty_request_id_is_not_queued():
    q = new_queue()
    q.add_command(cmd(rid=""))
    [h] = q.due(0.0, READY)
    q.answer(h.key, 0.0, True, 7)
    assert q.due(1.0, READY) == []


# ---- 사건 알림 ReportEvent (C-09a) ----

READY_ALL = {**READY, EVENT: True}


def ev(event_id="E-1", level="WARN", code="SWAP_FAILED"):
    return EventReport(event_id, level, "pode1", code, "pode1", "", "detail", 1.0)


def test_event_waits_for_epoch_and_is_sent_as_is():
    q = new_queue()
    q.add_event(ev())
    [h] = q.due(0.0, READY_ALL)
    assert h.kind == HELLO
    q.answer(h.key, 0.0, True, 7)
    [s] = q.due(0.1, READY_ALL)
    assert (s.kind, s.payload) == (EVENT, ev())


def test_each_event_has_its_own_slot():
    """사건은 바꿔 끼우지 않는다: 두 개를 넣으면 두 개가 나간다."""
    q = ready_queue()
    q.add_event(ev("E-1"))
    q.add_event(ev("E-2"))
    assert [s.payload.event_id for s in q.due(0.1, READY_ALL)] == ["E-1", "E-2"]


@pytest.mark.parametrize("accepted", [False, None])
def test_event_is_resent_after_false_or_no_answer(accepted):
    q = ready_queue()
    q.add_event(ev())
    [s] = q.due(0.1, READY_ALL)
    q.answer(s.key, 0.1, accepted)
    assert q.due(1.0, READY_ALL) == []
    [again] = q.due(1.2, READY_ALL)
    assert again.payload == ev()
    q.answer(again.key, 1.2, True)
    assert q.due(30.0, READY_ALL) == []


def test_events_have_their_own_in_flight_limit():
    """사건은 운반 건 보고의 동시 한도를 쓰지 않고, 같은 크기의 따로 된 한도를 쓴다."""
    q = ready_queue(max_in_flight=2)
    for i in range(3):
        q.add_event(ev(f"E-{i}"))
    q.add(trip("T-1"))
    q.add(trip("T-2"))
    sends = q.due(0.1, READY_ALL)
    assert sorted(s.kind for s in sends) == [EVENT, EVENT, TRIP, TRIP]


def test_event_does_not_bump_report_n():
    q = ready_queue()
    q.add_event(ev())
    q.add(trip())
    [t] = [s for s in q.due(0.1, READY_ALL) if s.kind == TRIP]
    assert t.payload.n == 1


def test_event_cap_drops_the_oldest_waiting_warn_first():
    """상한을 넘으면 아직 보내지 않은 것 중 오래된 WARN부터 버리고, ERROR는 남긴다."""
    q = ReportQueue("boot-1", 1.0, 10.0, 3.0, 4, rand=lambda: 0.5, max_events=3)
    assert q.add_event(ev("E-1", "ERROR")) == []
    assert q.add_event(ev("E-2", "WARN")) == []
    assert q.add_event(ev("E-3", "WARN")) == []
    assert q.add_event(ev("E-4", "WARN")) == ["E-2"]
    assert q.add_event(ev("E-5", "ERROR")) == ["E-3"]
    # WARN이 없으면 가장 오래된 것
    assert q.add_event(ev("E-6", "ERROR")) == ["E-4"]
    assert q.add_event(ev("E-7", "ERROR")) == ["E-1"]


def test_event_cap_keeps_the_one_being_sent():
    q = ReportQueue("boot-1", 1.0, 10.0, 3.0, 4, rand=lambda: 0.5, max_events=1)
    [h] = q.due(0.0, READY_ALL)
    q.answer(h.key, 0.0, True, 7)
    q.add_event(ev("E-1"))
    [s] = q.due(0.1, READY_ALL)
    # 보내는 중인 E-1은 버리지 않고, 새로 온 것이 넘치면 새 것을 버린다
    assert q.add_event(ev("E-2")) == ["E-2"]
    q.answer(s.key, 0.2, True)
    assert q.due(0.3, READY_ALL) == []


def test_event_without_id_is_not_queued():
    q = ready_queue()
    assert q.add_event(ev("")) == []
    assert q.due(0.1, READY_ALL) == []


# ---- 교차 검토 반영 (C-09a, Codex 12-10) ----
def test_many_failures_do_not_overflow_and_stay_at_ten_seconds():
    """간격이 상한에 닿으면 단계를 더 올리지 않는다. 1,024번째 실패에서 OverflowError가 나던 결함."""
    q = ready_queue()
    q.add(trip())
    t = 0.0
    for _ in range(1100):
        [s] = q.due(t, READY)
        q.answer(s.key, t, False)
        t += 20.0
    [s] = q.due(t, READY)
    q.answer(s.key, t, False)
    assert q.due(t + 9.9, READY) == [] and len(q.due(t + 10.0, READY)) == 1


def test_late_answer_after_expire_is_ignored_and_the_same_event_is_resent():
    q = ready_queue()
    q.add_event(ev())
    [s] = q.due(0.1, READY_ALL)
    assert q.expire(3.1) == [s.key]
    q.answer(s.key, 3.2, True)  # 버린 요청의 늦은 답
    [again] = q.due(4.1, READY_ALL)
    assert again.payload.event_id == "E-1" and again.key != s.key


def test_retrying_warns_do_not_push_out_a_new_error():
    """한 번 보냈다가 거절돼 다시 보내려고 기다리는 WARN도 버릴 수 있다. 새 ERROR는 남는다."""
    q = ReportQueue("boot-1", 1.0, 10.0, 3.0, 1000, rand=lambda: 0.5, max_events=3)
    [h] = q.due(0.0, READY_ALL)
    q.answer(h.key, 0.0, True, 7)
    for i in range(3):
        q.add_event(ev(f"W-{i}", "WARN"))
    for s in q.due(0.1, READY_ALL):
        q.answer(s.key, 0.1, False)
    assert q.add_event(ev("E-1", "ERROR")) == ["W-0"]
    assert "E-1" in [s.payload.event_id for s in q.due(5.0, READY_ALL)]


def _final_answered(q, result, status=SHIPPED):
    q.add(ReportOrderCmd("T-1", "pode1", status, {"A": 1}, {}, ""))
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, True, reason=result)


@pytest.mark.parametrize("status", [SHIPPED, PARTIAL, CANCELED])
@pytest.mark.parametrize("result", ["APPLIED", "DUPLICATE", "LATE_REPORT", ""])
def test_an_accepted_final_report_is_handed_out_once(result, status):
    q = ready_queue()
    _final_answered(q, result, status)
    assert q.take_applied() == [("T-1", result)]
    assert q.take_applied() == []


def test_a_late_report_is_not_sent_to_central():
    q = ready_queue()
    _final_answered(q, "LATE_REPORT")
    assert q.due(1.1, READY) == []


def test_a_duplicate_final_still_goes_to_central():
    q = ready_queue()
    _final_answered(q, "DUPLICATE")
    [o] = q.due(1.1, READY)
    assert o.kind == ORDER


def test_a_failed_final_is_not_handed_out_and_is_sent_again():
    q = ready_queue()
    q.add(ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, ""))
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, False, reason="")
    assert q.take_applied() == []
    assert [s.kind for s in q.due(3.0, READY)] == [TRIP]


def test_held_and_progress_reports_are_not_handed_out():
    q = ready_queue()
    q.add(ReportOrderCmd("T-1", "pode1", HELD, {}, {"A": 1}, "", HOLD_ROBOT_FAULT))
    q.add(trip("T-2"))
    for s in q.due(1.0, READY):
        q.answer(s.key, 1.0, True, reason="APPLIED")
    assert q.take_applied() == []


@pytest.mark.parametrize("result", ["APPLIED", "DUPLICATE", "LATE_REPORT"])
def test_an_accepted_received_report_is_handed_out_once(result):
    q = ready_queue()
    q.add(ReportTripCmd("T-1", "", "RECEIVED", {}, {"A": 1}))
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, True, reason=result)
    assert q.take_applied() == [("T-1", result)] and q.take_applied() == []
    assert q.due(1.1, READY) == []  # central에 보내지 않음


def test_a_failed_received_report_is_not_handed_out():
    q = ready_queue()
    q.add(ReportTripCmd("T-1", "", "RECEIVED", {}, {"A": 1}))
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, False, reason="")
    assert q.take_applied() == []
    assert [s.kind for s in q.due(3.0, READY)] == [TRIP]


def test_a_held_report_answered_late_still_goes_to_central():
    q = ready_queue()
    q.add(ReportOrderCmd("T-1", "pode1", HELD, {}, {"A": 1}, "", HOLD_ROBOT_FAULT))
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.0, True, reason="LATE_REPORT")
    [o] = q.due(1.1, READY)
    assert o.kind == ORDER


def test_accepted_events_are_not_handed_out():
    """받아 준 사건(ReportEvent)은 take_applied로 넘기지 않는다: 끝 보고(order_id, result)만 나온다 (C-09a)."""
    q = ready_queue()
    q.add_event(ev("E-1", "WARN"))
    q.add(ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, ""))
    for s in q.due(1.0, READY_ALL):
        q.answer(s.key, 1.0, True, reason="APPLIED")
    assert q.take_applied() == [("T-1", "APPLIED")]


# --- 모드 전환 리셋 (C-01 ⑤ RQ-F7): idle · restart ---

def event(eid="e-1", level="WARN"):
    return EventReport(eid, level, "fleet_manager", "X", "", "", "", 0.0)


def test_an_empty_queue_is_idle():
    assert ready_queue().idle() is True


@pytest.mark.parametrize("status", ["ASSIGNED", SHIPPED])
def test_a_trip_or_order_report_makes_it_busy(status):
    q = ready_queue()
    q.add(trip() if status == "ASSIGNED" else ReportOrderCmd("T-1", "pode1", SHIPPED, {"A": 1}, {}, ""))
    assert q.idle() is False


def test_events_and_command_results_do_not_count_as_pending_reports():
    q = ready_queue()
    q.add_command(cmd())
    q.add_event(event())
    assert q.idle() is True


def test_restart_sends_a_new_hello_and_holds_reports_until_its_epoch():
    q = ready_queue()
    q.add(trip("T-1"))
    [t] = q.due(1.0, READY)
    q.answer(t.key, 1.1, True, reason="APPLIED")
    assert q.restart("boot-2") == []
    assert q.epoch is None
    q.add(trip("T-2"))
    [h] = q.due(2.0, READY)
    assert (h.kind, h.payload) == (HELLO, "boot-2")
    q.answer(h.key, 2.1, True, 8)
    [t2] = q.due(2.2, READY)
    assert (t2.payload.epoch, t2.payload.n) == (8, 2)   # 번호는 이어 셈


def test_a_hello_answer_from_before_the_restart_is_ignored():
    q = new_queue()
    [h] = q.due(0.0, READY)
    assert q.restart("boot-2") == [h.key]
    assert q.answer(h.key, 0.5, True, 7) is None
    assert q.epoch is None
    [h2] = q.due(0.6, READY)
    assert h2.payload == "boot-2"


def test_restart_keeps_waiting_command_results_and_events():
    q = ready_queue()
    q.add_command(cmd())
    q.add_event(event())
    q.restart("boot-2")
    [h] = q.due(1.0, READY)                                      # epoch 전에는 Hello만
    assert h.kind == HELLO
    q.answer(h.key, 1.1, True, 8)
    assert sorted(s.kind for s in q.due(1.2, READY)) == [COMMAND, EVENT]


def test_comm_names_cover_every_kind():
    assert COMM_NAMES == {HELLO: "hello", TRIP: "report_trip", ORDER: "report_order",
                          COMMAND: "report_command", EVENT: "report_event"}


@pytest.mark.parametrize("kind, payload, ref", [
    (HELLO, "boot-1", "boot-1"),
    (TRIP, TripReport("T-1", "pode1", "ASSIGNED", "", {}, {}, 7, 1, 0.0), "T-1#7.1"),
    (TRIP, TripReport("T-1", "pode1", "FILLING", "", {}, {}, 7, 2, 0.0), "T-1#7.2"),
    (ORDER, ReportOrderCmd("O-1", "pode1", SHIPPED, {"A": 1}, {}, ""), "O-1"),
    (COMMAND, CommandReport("r-1", "abort_trip", "T-1", "ACCEPTED", "", "", 0.0), "r-1"),
    (EVENT, EventReport("e-1", "WARN", "fleet", "X", "pode1", "T-1", "", 0.0), "e-1"),
])
def test_comm_ref_per_kind(kind, payload, ref):
    assert comm_ref(kind, payload) == ref


def test_comm_ref_unknown_kind_raises():
    with pytest.raises(KeyError):
        comm_ref("nope", "x")
