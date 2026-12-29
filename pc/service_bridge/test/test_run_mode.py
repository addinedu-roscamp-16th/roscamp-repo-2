"""작업 모드 (로드맵 #9): DB 현재 값 run_state."""
import threading
import uuid
from dataclasses import replace
from functools import partial
from unittest.mock import ANY

import psycopg
import pytest
import service_bridge.core.run_mode as run_mode_mod
from service_bridge.core.run_mode import (
    INITIAL_VIEW,
    RunModeOut,
    RunModeSync,
    RunModeView,
    read_run_mode,
    write_run_mode,
)
from service_bridge.core.types import PlaceError

set_run_mode = partial(run_mode_mod.set_run_mode, estop=lambda: False)   # 정지가 없는 상태에서


def test_seed_sets_run(conn, seeded):
    """seed는 처음 값 PAUSE를 RUN으로 바꾼다 (시험 DB는 바로 일하는 상태)."""
    assert conn.execute("select run_mode from run_state").fetchone()[0] == "RUN"


# ---- 시험 도우미 ----

def _key() -> str:
    return str(uuid.uuid4())


def _actions(conn):
    return conn.execute("SELECT action, result, request_id, payload FROM admin_action "
                        "ORDER BY action_id").fetchall()


def test_initial_view():
    assert INITIAL_VIEW == RunModeView("PAUSE", False)


def test_no_row_reads_pause(conn, seeded):
    conn.execute("delete from run_state")
    assert read_run_mode(conn) == "PAUSE"


def test_change_writes_state_and_action(conn, seeded):
    admin, key = seeded["accounts"]["admin"], _key()
    assert set_run_mode(conn, "PAUSE", admin, key) == RunModeOut("PAUSE", True)
    assert conn.execute("select run_mode, updated_by from run_state").fetchall() == [("PAUSE", admin)]
    assert _actions(conn) == [("SERVICE_PAUSE", "LOCAL", key,
                               {"from": "RUN", "to": "PAUSE", "via": "button"})]


def test_same_mode_still_records(conn, seeded):
    admin, key = seeded["accounts"]["admin"], _key()
    before = conn.execute("select updated_at from run_state").fetchone()[0]
    assert set_run_mode(conn, "RUN", admin, key) == RunModeOut("RUN", False)
    rows = _actions(conn)
    assert len(rows) == 1 and rows[0][0] == "SERVICE_RESUME"
    assert rows[0][3]["from"] == rows[0][3]["to"] == "RUN"
    assert conn.execute("select updated_at from run_state").fetchone()[0] == before


def test_same_key_replays_even_after_change(conn, seeded):
    admin, k1, k2 = seeded["accounts"]["admin"], _key(), _key()
    set_run_mode(conn, "PAUSE", admin, k1)
    set_run_mode(conn, "RUN", admin, k2)
    assert set_run_mode(conn, "PAUSE", admin, k1) == RunModeOut("PAUSE", True, replayed=True)
    assert read_run_mode(conn) == "RUN"
    assert len(_actions(conn)) == 2


def test_same_key_other_body_conflicts(conn, seeded):
    admin, other, k1 = seeded["accounts"]["admin"], seeded["accounts"]["tester"], _key()
    set_run_mode(conn, "PAUSE", admin, k1)
    for res in (set_run_mode(conn, "RUN", admin, k1), set_run_mode(conn, "PAUSE", other, k1)):
        assert isinstance(res, PlaceError)
        assert (res.status, res.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert len(_actions(conn)) == 1


def test_key_used_by_other_action_conflicts(conn, seeded):
    admin, key = seeded["accounts"]["admin"], _key()
    conn.execute("INSERT INTO admin_action (account_id, action, request_id, result) "
                 "VALUES (%s, 'FORCE_PARTIAL', %s, 'SENT')", (admin, key))
    res = set_run_mode(conn, "PAUSE", admin, key)
    assert isinstance(res, PlaceError) and (res.status, res.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert read_run_mode(conn) == "RUN"


def test_two_keys_same_mode_change_once(conn, seeded, test_db):
    from conftest import _dsn
    admin = seeded["accounts"]["admin"]
    barrier = threading.Barrier(2, timeout=10)
    out: list = []
    errors: list = []

    def run(key):
        try:
            with psycopg.connect(_dsn(test_db), autocommit=True) as c:
                barrier.wait()
                out.append(set_run_mode(c, "PAUSE", admin, key))
        except Exception as e:  # noqa: BLE001  스레드 예외를 모아 본 스레드에서 실패시킴
            errors.append(e)

    ts = [threading.Thread(target=run, args=(_key(),)) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
        assert not t.is_alive()
    assert not errors, errors
    assert sorted(o.changed for o in out) == [False, True]
    assert len(_actions(conn)) == 2
    assert read_run_mode(conn) == "PAUSE"


# ---- RunModeSync (DB 없음) ----
def test_sends_once_per_target():
    s = RunModeSync()
    assert s.next_send(0, "b1", "SYNCING", "RUN") == ("b1", "RUN")
    assert s.next_send(0, "b1", "SYNCING", "RUN") is None
    assert s.on_answer(0.1, ("b1", "RUN"), True) == "applied"
    assert s.next_send(5, "b1", "SYNCING", "RUN") is None
    assert s.is_applied("b1", "RUN") is True


def test_lost_or_unknown_sends_nothing():
    s = RunModeSync()
    assert s.next_send(0, "b1", "LOST", "RUN") is None
    assert s.next_send(0, None, "SYNCING", "RUN") is None
    assert s.next_send(0, "b1", "SYNCING", None) is None


def test_five_misses_then_every_ten_seconds():
    s = RunModeSync()
    t = 0.0
    for i in range(1, 5):
        assert s.next_send(t, "b1", "SYNCING", "RUN") == ("b1", "RUN")
        assert s.on_answer(t, ("b1", "RUN"), None) == "retry"
        assert s.next_send(t + 0.9, "b1", "SYNCING", "RUN") is None
        t += 1.0
    assert s.next_send(t, "b1", "SYNCING", "RUN") == ("b1", "RUN")
    assert s.on_answer(t, ("b1", "RUN"), None) == "slow"
    assert s.next_send(t + 9.9, "b1", "SYNCING", "RUN") is None
    assert s.next_send(t + 10.0, "b1", "SYNCING", "RUN") == ("b1", "RUN")
    assert s.on_answer(t + 10.0, ("b1", "RUN"), None) == "retry"  # 여섯 번째는 다시 slow가 아님
    assert s.next_send(t + 19.9, "b1", "SYNCING", "RUN") is None
    assert s.next_send(t + 20.0, "b1", "SYNCING", "RUN") == ("b1", "RUN")


def test_rejected_logs_once_and_retries_every_30s():
    s = RunModeSync()
    assert s.next_send(0, "b1", "SYNCING", "RUN")
    assert s.on_answer(0, ("b1", "RUN"), False) == "rejected_first"
    assert s.next_send(29.9, "b1", "SYNCING", "RUN") is None
    assert s.next_send(30.0, "b1", "SYNCING", "RUN") == ("b1", "RUN")
    assert s.on_answer(30.0, ("b1", "RUN"), False) == "rejected"
    assert s.is_applied("b1", "RUN") is False


@pytest.mark.parametrize("change", [("b1", "PAUSE"), ("b2", "RUN")])
def test_new_boot_or_want_restarts_at_once(change):
    s = RunModeSync()
    t = 0.0
    for _ in range(5):
        assert s.next_send(t, "b1", "SYNCING", "RUN")
        s.on_answer(t, ("b1", "RUN"), None)
        t += 1.0
    assert s.next_send(t + 1, "b1", "SYNCING", "RUN") is None  # 10 s 대기 중
    assert s.next_send(t + 1, change[0], "SYNCING", change[1]) == change


@pytest.mark.parametrize("new", [("b1", "PAUSE"), ("b2", "RUN")])
def test_late_answer_for_old_target_does_not_apply_new_one(new):
    s = RunModeSync()
    assert s.next_send(0, "b1", "SYNCING", "RUN") == ("b1", "RUN")
    assert s.next_send(0.5, new[0], "SYNCING", new[1]) is None  # 보내는 중
    assert s.on_answer(1.0, ("b1", "RUN"), True) == "stale"
    assert s.is_applied(*new) is False
    assert s.next_send(1.0, new[0], "SYNCING", new[1]) == new


def test_unanswered_other_value_clears_old_applied():
    s = RunModeSync()
    assert s.next_send(0, "b1", "SYNCING", "RUN")
    assert s.on_answer(0, ("b1", "RUN"), True) == "applied"
    assert s.next_send(1, "b1", "SYNCING", "PAUSE") == ("b1", "PAUSE")
    assert s.on_answer(1, ("b1", "PAUSE"), None) == "retry"
    assert s.next_send(2, "b1", "SYNCING", "RUN") == ("b1", "RUN")  # 되돌린 RUN을 다시 보냄
    assert s.is_applied("b1", "RUN") is False


def test_revert_while_sending_with_no_answer_does_not_stick():
    s = RunModeSync()
    assert s.next_send(0, "b1", "SYNCING", "RUN")
    s.on_answer(0, ("b1", "RUN"), True)
    assert s.next_send(1, "b1", "SYNCING", "PAUSE") == ("b1", "PAUSE")
    assert s.next_send(1.5, "b1", "SYNCING", "RUN") is None  # 보내는 중
    assert s.on_answer(2, ("b1", "PAUSE"), None) == "stale"
    assert s.is_applied("b1", "RUN") is False
    assert s.next_send(2, "b1", "SYNCING", "RUN") == ("b1", "RUN")


# ---- 마감 중 거절과 쓰기 도우미 (C-13) ----

def _start_close(conn, admin) -> int:
    """IN_PROGRESS 마감 한 줄. 트리거가 7001 배타 보유를 요구하므로 같은 트랜잭션에서 잠근다."""
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(7001)")
        return conn.execute("insert into stock_close (started_by, close_kind) values (%s, 'MANUAL') "
                            "returning close_id", (admin,)).fetchone()[0]


def test_run_mode_rejected_while_closing(conn, seeded):
    admin = seeded["accounts"]["admin"]
    _start_close(conn, admin)
    for mode in ("RUN", "PAUSE"):
        res = set_run_mode(conn, mode, admin, _key())
        assert isinstance(res, PlaceError)
        assert (res.status, res.code) == (409, "CLOSING")
    assert read_run_mode(conn) == "RUN"
    assert _actions(conn) == []


def test_run_mode_replay_wins_over_closing(conn, seeded):
    admin, key = seeded["accounts"]["admin"], _key()
    assert set_run_mode(conn, "PAUSE", admin, key) == RunModeOut("PAUSE", True)
    _start_close(conn, admin)
    assert set_run_mode(conn, "PAUSE", admin, key) == RunModeOut("PAUSE", True, replayed=True)
    res = set_run_mode(conn, "RUN", admin, key)       # 같은 키 다른 본문은 마감 중에도 충돌이 먼저
    assert isinstance(res, PlaceError) and res.code == "IDEMPOTENCY_CONFLICT"
    assert len(_actions(conn)) == 1


def test_write_run_mode_writes_only_on_change(conn, seeded):
    admin = seeded["accounts"]["admin"]
    close_id = _start_close(conn, admin)
    with conn.transaction():
        conn.execute("select run_mode from run_state where id = 1 for update")
        assert write_run_mode(conn, "PAUSE", admin, "close", close_id) == "RUN"
        assert write_run_mode(conn, "PAUSE", admin, "close", close_id) == "PAUSE"   # 같은 값: 줄 없음
    assert read_run_mode(conn) == "PAUSE"
    rows = conn.execute("SELECT action, result, request_id, close_id, payload FROM admin_action "
                        "ORDER BY action_id").fetchall()
    assert rows == [("SERVICE_PAUSE", "LOCAL", None, close_id,
                     {"from": "RUN", "to": "PAUSE", "via": "close"})]
    with conn.transaction():
        conn.execute("select run_mode from run_state where id = 1 for update")
        assert write_run_mode(conn, "RUN", admin, "close", close_id) == "PAUSE"
    rows = conn.execute("SELECT action, close_id, payload FROM admin_action "
                        "ORDER BY action_id").fetchall()
    assert [r[0] for r in rows] == ["SERVICE_PAUSE", "SERVICE_RESUME"]
    assert rows[1][1:] == (close_id, {"from": "PAUSE", "to": "RUN", "via": "close"})
    assert conn.execute("select updated_by from run_state").fetchone()[0] == admin


def test_run_rejected_while_switching(conn, seeded):
    # 모드 전환 중 [작업 시작](RUN)은 409 MODE_SWITCHING, 정지(PAUSE)는 받음 (7회차 C-15 설계 3-3 (나))
    admin, first = seeded["accounts"]["admin"], _key()
    assert set_run_mode(conn, "RUN", admin, first) == RunModeOut("RUN", False)
    conn.execute("UPDATE run_state SET run_mode = 'PAUSE'")   # 전환 ①이 정지로 쓴 뒤
    n = len(_actions(conn))
    res = set_run_mode(conn, "RUN", admin, _key(), switching=lambda: True)
    assert isinstance(res, PlaceError) and (res.status, res.code) == (409, "MODE_SWITCHING")
    assert len(_actions(conn)) == n and read_run_mode(conn) == "PAUSE"
    # 정지는 받는다: 새 키면 기록 한 줄, 값 그대로
    assert set_run_mode(conn, "PAUSE", admin, _key(), switching=lambda: True) == RunModeOut("PAUSE", False)
    assert len(_actions(conn)) == n + 1 and read_run_mode(conn) == "PAUSE"
    # 같은 키 다시 보냄은 전환 검사보다 먼저: 처음 답 그대로
    assert set_run_mode(conn, "RUN", admin, first, switching=lambda: True) == RunModeOut(
        "RUN", False, replayed=True)
    # 전환이 끝나면(또는 취소) 받는다
    assert set_run_mode(conn, "RUN", admin, _key(), switching=lambda: False) == RunModeOut("RUN", True)


def test_write_run_mode_carries_key_and_extra(conn, seeded):
    admin, key = seeded["accounts"]["admin"], _key()
    with conn.transaction():
        conn.execute("select run_mode from run_state where id = 1 for update")
        assert write_run_mode(conn, "PAUSE", admin, "mode_switch", request_id=key,
                              extra={"switch": {"from": "NORMAL", "to": "TEST"}}) == "RUN"
    assert _actions(conn) == [("SERVICE_PAUSE", "LOCAL", key,
                               {"from": "RUN", "to": "PAUSE", "via": "mode_switch",
                                "switch": {"from": "NORMAL", "to": "TEST"}})]


def test_write_run_mode_extra_cannot_override_base_fields(conn, seeded):
    # extra는 기본 칸(from · to · via)을 덮지 못한다(Task 5 검토 S5)
    admin = seeded["accounts"]["admin"]
    with conn.transaction():
        conn.execute("select run_mode from run_state where id = 1 for update")
        write_run_mode(conn, "PAUSE", admin, "mode_switch",
                       extra={"from": "X", "to": "Y", "via": "Z", "switch": {"from": "NORMAL"}})
    assert _actions(conn)[0][3] == {"from": "RUN", "to": "PAUSE", "via": "mode_switch",
                                    "switch": {"from": "NORMAL"}}


# ---- 비상정지 중 작업 시작 거절 (ES-04 4-2) ----

@pytest.mark.parametrize("value, code", [(True, "ACTIVE"), (None, "UNKNOWN")])
def test_run_rejected_while_estop(conn, seeded, value, code):
    admin = seeded["accounts"]["admin"]
    conn.execute("update run_state set run_mode = 'PAUSE'")
    out = run_mode_mod.set_run_mode(conn, "RUN", admin, _key(), estop=lambda: value)
    assert out == PlaceError(409, "ESTOP", ANY, {"estop": code})
    assert read_run_mode(conn) == "PAUSE" and _actions(conn) == []


def test_run_rejected_while_estop_unknown(conn, seeded):        # 인자를 빠뜨림 = 모름
    conn.execute("update run_state set run_mode = 'PAUSE'")
    out = run_mode_mod.set_run_mode(conn, "RUN", seeded["accounts"]["admin"], _key())
    assert (out.code, out.detail) == ("ESTOP", {"estop": "UNKNOWN"})


def test_pause_accepted_while_estop(conn, seeded):
    out = run_mode_mod.set_run_mode(conn, "PAUSE", seeded["accounts"]["admin"], _key(),
                                    estop=lambda: True)
    assert out == RunModeOut("PAUSE", True)


def test_replay_answers_before_estop_check(conn, seeded):
    admin, key = seeded["accounts"]["admin"], _key()
    conn.execute("update run_state set run_mode = 'PAUSE'")
    first = run_mode_mod.set_run_mode(conn, "RUN", admin, key, estop=lambda: False)
    again = run_mode_mod.set_run_mode(conn, "RUN", admin, key, estop=lambda: True)
    assert again == replace(first, replayed=True)


def test_estop_checked_before_closing(conn, seeded):             # 마감 중 RUN
    admin = seeded["accounts"]["admin"]
    _start_close(conn, admin)
    out = run_mode_mod.set_run_mode(conn, "RUN", admin, _key(), estop=lambda: True)
    assert out.code == "ESTOP"
    assert run_mode_mod.set_run_mode(conn, "RUN", admin, _key(), estop=lambda: False).code == "CLOSING"
