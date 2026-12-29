"""비상정지 상태 · 기록 core/estop.py (7회차 ES-04 4-1). ROS 없음."""
import threading
import time
import uuid

import psycopg
import pytest
import service_bridge.core.run_mode as run_mode_mod
from conftest import admin_action_count as _rows
from service_bridge.core.estop import UNKNOWN, EStopState, EStopView, record_estop
from service_bridge.core.run_mode import read_run_mode

A = EStopView(True, "ADMIN", (100, 1))
B = EStopView(True, "TABLET", (200, 2))


def test_first_stop_writes_pause_and_one_estop_row(pool, conn, seeded):
    with pool.connection() as c:
        assert record_estop(c, A) is True
    assert read_run_mode(conn) == "PAUSE"
    assert (_rows(conn, "SERVICE_PAUSE", "estop"), _rows(conn, "ESTOP")) == (1, 1)
    row = conn.execute("select account_id, request_id, result, payload from admin_action "
                       "where action='ESTOP'").fetchone()
    assert row == (None, None, "LOCAL", {"source": "ADMIN", "stamp": {"sec": 100, "nanosec": 1}})


def test_estop_audit_row_per_transition(pool, conn, seeded):
    admin = seeded["accounts"]["admin"]
    for _ in range(3):                      # 같은 stamp 매초 · 재시작 뒤 다시 받음
        with pool.connection() as c:
            record_estop(c, A)
    assert _rows(conn, "ESTOP") == 1
    with pool.connection() as c:            # 해제 뒤 RUN, 새 정지
        run_mode_mod.set_run_mode(c, "RUN", admin, str(uuid.uuid4()), estop=lambda: False)
    with pool.connection() as c:
        record_estop(c, B)
    assert _rows(conn, "ESTOP") == 2 and _rows(conn, "SERVICE_PAUSE", "estop") == 2


def test_already_paused_writes_no_service_pause(pool, conn, seeded):
    conn.execute("update run_state set run_mode = 'PAUSE'")
    with pool.connection() as c:
        record_estop(c, A)
    assert (_rows(conn, "SERVICE_PAUSE", "estop"), _rows(conn, "ESTOP")) == (0, 1)


@pytest.mark.parametrize("view", [UNKNOWN, EStopView(False, "ADMIN", (5, 0))])
def test_unknown_writes_nothing(pool, conn, seeded, view):
    with pool.connection() as c:
        assert record_estop(c, view) is False
    assert read_run_mode(conn) == "RUN" and _rows(conn, "ESTOP") == 0


def test_record_estop_commits_before_returning(pool, conn, seeded):
    with pool.connection() as c:
        record_estop(c, A)
        assert c.info.transaction_status == psycopg.pq.TransactionStatus.IDLE   # 열린 트랜잭션 없음
        assert _rows(conn, "ESTOP") == 1                                       # 다른 연결에서 이미 보임


def test_state_put_counts_changes_only():
    st = EStopState()
    assert st.get() == UNKNOWN and st.version == 0
    assert st.put(A) is True and st.put(A) is False and st.version == 1
    assert st.active() is True and st.get().body() == {
        "active": True, "source": "ADMIN", "stamp": {"sec": 100, "nanosec": 1}}
    assert UNKNOWN.body() == {"active": None, "source": "", "stamp": None}


def _wait_lock_waiters(conn, n, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = conn.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                           "AND wait_event_type = 'Lock'").fetchone()[0]
        if got >= n:
            return
        time.sleep(0.02)
    raise AssertionError("잠금 대기가 생기지 않음")


def _record_in_thread(c, read, out):
    def go():
        try:
            out.append(record_estop(c, read))
        except Exception as e:  # noqa: BLE001  스레드 예외는 본 스레드에서 확인
            out.append(e)
    t = threading.Thread(target=go)
    t.start()
    return t


def test_release_while_waiting_for_lock_writes_no_pause(conn, conn_factory, seeded):
    """정지 기록이 잠금을 기다리는 사이 해제 · RUN이 커밋되면 PAUSE로 되돌리지 않는다(잠금 뒤 다시 읽음)."""
    st = EStopState()
    st.put(A)
    with conn_factory() as c:
        record_estop(c, A)                                   # 정지 기록(PAUSE · ESTOP 줄)
    holder, rec, out = conn_factory(), conn_factory(), []
    with holder.transaction():
        holder.execute("SELECT 1 FROM run_state WHERE id = 1 FOR UPDATE")
        t = _record_in_thread(rec, st.get, out)              # 잠금 전에 읽은 값은 정지
        _wait_lock_waiters(conn, 1)
        st.put(EStopView(False, "ADMIN", (150, 0)))          # 그사이 해제가 들어오고
        holder.execute("UPDATE run_state SET run_mode = 'RUN' WHERE id = 1")   # [작업 시작]이 RUN을 씀
    t.join(10)
    assert not t.is_alive() and out == [False]
    assert read_run_mode(conn) == "RUN"
    assert (_rows(conn, "SERVICE_PAUSE", "estop"), _rows(conn, "ESTOP")) == (1, 1)


def test_newer_stop_while_waiting_for_lock_uses_new_stamp(conn, conn_factory, seeded):
    """잠금을 기다리는 사이 새 정지가 오면 새 stamp로 ESTOP 줄을 쓴다."""
    st = EStopState()
    st.put(A)
    holder, rec, out = conn_factory(), conn_factory(), []
    with holder.transaction():
        holder.execute("SELECT 1 FROM run_state WHERE id = 1 FOR UPDATE")
        t = _record_in_thread(rec, st.get, out)
        _wait_lock_waiters(conn, 1)
        st.put(B)
    t.join(10)
    assert not t.is_alive() and out == [True]
    stamps = [r[0] for r in conn.execute(
        "SELECT payload->'stamp' FROM admin_action WHERE action = 'ESTOP'").fetchall()]
    assert stamps == [{"sec": 200, "nanosec": 2}]
