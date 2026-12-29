"""쓰기 스레드 시험(로그 DB 필요). IFP_LOGDB_ADMIN_DSN이 없으면 이 파일만 건너뛴다."""
import datetime as dt
import os
import time
import uuid

import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("IFP_LOGDB_ADMIN_DSN"), reason="IFP_LOGDB_ADMIN_DSN이 없습니다")

from log_recorder.buffer import Row, RowBuffer  # noqa: E402
from log_recorder.writer import LogWriter  # noqa: E402

SUMMARY = {"topic_count": 2, "topics": ["/a", "/b"], "state_topics": ["/a"]}
FAST = dict(flush_s=0.05, retry_s=(0.1,))


def mk(topic="/e", n=0, *, recv_ns=None, ts_source="recv", key=None, mode="NORMAL", data=None):
    recv = recv_ns if recv_ns is not None else time.time_ns()
    return Row(ts_ns=recv, ts_source=ts_source, recv_ns=recv, topic=topic, key=key,
               type="pkg/msg/T", system_mode=mode, data=data if data is not None else {"n": n})


def wait_until(pred, timeout_s, step=0.05):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return pred()


def count(db, table, where="", params=None):
    return db.query(f"SELECT count(*) FROM {table} {where}", params)[0][0]


@pytest.fixture
def writers():
    made = []
    yield made
    for w in made:
        w.stop(1.0)


def start(writers, dsn, buf, **kw):
    opts = {**FAST, **kw}
    w = LogWriter(dsn, buf, uuid.uuid4(), config_summary=SUMMARY, **opts)
    w.start()
    writers.append(w)
    return w


def test_start_row_and_batch_written(db, writers):
    buf = RowBuffer()
    w = start(writers, db.writer_dsn, buf)
    for i in range(3):
        buf.put_event(mk(n=i))
    assert wait_until(lambda: count(db, "topic_log") == 3, 1.0)
    rows = db.query("SELECT run_id, detail FROM recorder_log WHERE kind = 'START'")
    assert len(rows) == 1
    assert rows[0][0] == w.run_id
    assert rows[0][1]["topic_count"] == 2
    assert w.connected


def test_batch_flushes_at_500_before_timer(db, writers):
    buf = RowBuffer()
    start(writers, db.writer_dsn, buf, flush_s=10.0)
    assert wait_until(lambda: count(db, "recorder_log") == 1, 2.0)  # START
    for i in range(500):
        buf.put_event(mk(n=i))
    assert wait_until(lambda: count(db, "topic_log") == 500, 2.0)


def test_values_roundtrip(db, writers):
    buf = RowBuffer()
    start(writers, db.writer_dsn, buf)
    ts_ns = 1_764_633_600_123_456_789  # 2025-12-02 00:00:00.123456789 UTC
    data = {"a": [1, 2.5, "x"], "b": {"c": None, "d": True}}
    buf.put_event(Row(ts_ns=ts_ns, ts_source="header", recv_ns=ts_ns + 1_000_000, topic="/t",
                      key=None, type="pkg/msg/T", system_mode="TEST", data=data))
    assert wait_until(lambda: count(db, "topic_log") == 1, 1.0)
    (ts, src, recv, topic, key, typ, mode, d), = db.query(
        "SELECT ts, ts_source, recv_ts, topic, key, type, system_mode, data FROM topic_log")
    want = dt.datetime(2025, 12, 2, 0, 0, 0, 123456, tzinfo=dt.timezone.utc)
    assert ts == want
    assert recv == want + dt.timedelta(milliseconds=1)
    assert (src, topic, key, typ, mode, d) == ("header", "/t", None, "pkg/msg/T", "TEST", data)


def test_reconnect_after_backend_killed(db, writers):
    buf = RowBuffer()
    w = start(writers, db.writer_dsn, buf)
    buf.put_event(mk(n=1))
    assert wait_until(lambda: count(db, "topic_log") == 1, 1.0)
    db.query("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
             "WHERE datname = current_database() AND pid <> pg_backend_pid()")
    for i in range(2, 5):
        buf.put_event(mk(n=i))
    assert wait_until(lambda: count(db, "topic_log") == 4, 5.0)
    assert wait_until(lambda: count(db, "recorder_log", "WHERE kind = 'GAP'") == 1, 2.0)
    (since, until), = db.query("SELECT since, until FROM recorder_log WHERE kind = 'GAP'")
    assert since < until
    assert w.connected


def test_starts_without_db_then_connects(admin, writers):
    name = admin.new_name()
    buf = RowBuffer()
    t0 = dt.datetime.now(dt.timezone.utc)
    w = start(writers, admin.writer_dsn(name), buf, retry_s=(0.2,))
    time.sleep(0.5)
    assert w.is_alive() and not w.connected
    buf.put_event(mk(n=1))
    buf.put_event(mk(n=2))
    admin.create(name)
    assert wait_until(lambda: admin.query(name, "SELECT count(*) FROM topic_log")[0][0] == 2, 10.0)
    assert wait_until(
        lambda: admin.query(name, "SELECT count(*) FROM recorder_log WHERE kind = 'GAP'")[0][0] == 1,
        2.0)
    kinds = admin.query(name, "SELECT kind FROM recorder_log ORDER BY ts")
    assert sorted(k for k, in kinds) == ["GAP", "START"]
    (since, until), = admin.query(name, "SELECT since, until FROM recorder_log WHERE kind = 'GAP'")
    assert abs((since - t0).total_seconds()) < 1.0
    assert since < until
    assert w.connected


def test_stop_without_db_returns(writers):
    buf = RowBuffer()
    w = LogWriter("host=127.0.0.1 port=1 dbname=none user=none", buf, uuid.uuid4(),
                  config_summary=SUMMARY, **FAST)
    w.start()
    buf.put_event(mk())
    time.sleep(0.3)
    t = time.monotonic()
    w.stop()
    assert time.monotonic() - t < 3.0
    assert not w.connected


def test_bad_row_skipped_not_batch(db, writers):
    buf = RowBuffer()
    start(writers, db.writer_dsn, buf, flush_s=10.0, batch=5)
    assert wait_until(lambda: count(db, "recorder_log") == 1, 2.0)  # START
    base = time.time_ns()
    for i in range(2):
        buf.put_event(mk(n=i, recv_ns=base + i))
    buf.put_event(mk("/bad", recv_ns=base + 2, data={"x": float("nan")}))
    for i in range(3, 5):
        buf.put_event(mk(n=i, recv_ns=base + i))
    assert wait_until(lambda: count(db, "topic_log") == 4, 2.0)
    assert wait_until(lambda: count(db, "recorder_log", "WHERE kind = 'BAD_ROW'") == 1, 1.0)
    (detail,), = db.query("SELECT detail FROM recorder_log WHERE kind = 'BAD_ROW'")
    assert detail["topic"] == "/bad"
    assert 0 < len(detail["error"]) <= 200
    assert count(db, "topic_log", "WHERE topic = '/bad'") == 0


def test_drop_row_written(db, writers):
    buf = RowBuffer(event_cap=2)
    for i in range(5):
        buf.put_event(mk(n=i))
    start(writers, db.writer_dsn, buf)
    assert wait_until(lambda: count(db, "recorder_log", "WHERE kind = 'DROP'") == 1, 2.0)
    (dropped, detail), = db.query("SELECT dropped, detail FROM recorder_log WHERE kind = 'DROP'")
    assert dropped == 3
    assert detail["dropped"] == {"/e": 3}
    assert detail["merged"] == {}
    assert wait_until(lambda: count(db, "topic_log") == 2, 1.0)


def test_drop_row_carries_merged(db, writers):
    """DROP 줄 detail.merged에 한 칸에 합친 수도 함께 남는다. 합친 것만으로는 DROP을 쓰지 않는다."""
    buf = RowBuffer(event_cap=1)
    for i in range(3):
        buf.put_state(mk("/s", i))  # 2번 합침
    buf.put_event(mk(n=0))
    buf.put_event(mk(n=1))  # 1줄 버림
    start(writers, db.writer_dsn, buf)
    assert wait_until(lambda: count(db, "recorder_log", "WHERE kind = 'DROP'") == 1, 2.0)
    (dropped, detail), = db.query("SELECT dropped, detail FROM recorder_log WHERE kind = 'DROP'")
    assert dropped == 1
    assert detail == {"dropped": {"/e": 1}, "merged": {"/s": 2}}


def test_merged_only_writes_no_drop(db, writers):
    buf = RowBuffer()
    for i in range(3):
        buf.put_state(mk("/s", i))
    start(writers, db.writer_dsn, buf)
    assert wait_until(lambda: count(db, "topic_log") == 1, 2.0)
    time.sleep(0.3)
    assert count(db, "recorder_log", "WHERE kind = 'DROP'") == 0


def test_stop_flushes_and_writes_stop(db, writers):
    buf = RowBuffer()
    w = start(writers, db.writer_dsn, buf, flush_s=10.0)
    assert wait_until(lambda: count(db, "recorder_log") == 1, 2.0)  # START
    for i in range(7):
        buf.put_event(mk(n=i))
    w.stop()
    assert not w.is_alive()
    assert count(db, "topic_log") == 7
    assert count(db, "recorder_log", "WHERE kind = 'STOP'") == 1


def test_unexpected_error_does_not_spin(db, writers, monkeypatch):
    calls = []

    def boom(self):
        calls.append(time.monotonic())
        raise RuntimeError("예상 밖")

    monkeypatch.setattr(LogWriter, "_cycle", boom)
    buf = RowBuffer()
    w = start(writers, db.writer_dsn, buf, retry_s=(0.3,))
    time.sleep(1.0)
    assert 1 <= len(calls) <= 5
    t = time.monotonic()
    w.stop()
    assert time.monotonic() - t < 1.0
    assert not w.is_alive()


def test_poison_batch_falls_back_to_rows(db, writers, monkeypatch):
    """끊김으로 보이는 오류가 같은 묶음에서 되풀이되면 3번 뒤 한 줄씩 넣는다."""
    import psycopg

    def always_lost(self, *a, **k):
        raise psycopg.OperationalError("가짜 끊김")

    monkeypatch.setattr(psycopg.Cursor, "executemany", always_lost)
    buf = RowBuffer()
    start(writers, db.writer_dsn, buf, retry_s=(0.2,))
    for i in range(3):
        buf.put_event(mk(n=i))
    assert wait_until(lambda: count(db, "topic_log") == 3, 5.0)


def _cancel_patch(monkeypatch, *, batch_value_error=False):
    """시간 초과가 난 행 단위 쓰기 횟수와 장애를 해제하는 함수를 돌려준다."""
    import psycopg
    import psycopg.errors as E
    state = {"blocked": True, "row_attempts": 0}
    real_many = psycopg.Cursor.executemany
    real_ex = psycopg.Connection.execute

    def many(self, query, *a, **k):
        if batch_value_error:
            raise E.InvalidTextRepresentation("가짜 값 문제")  # 늘 한 줄씩 넣기로 보냄
        if state["blocked"]:
            raise E.QueryCanceled("가짜 시간 초과")
        return real_many(self, query, *a, **k)

    def ex(self, query, *a, **k):
        if state["blocked"] and "INSERT INTO topic_log" in str(query):
            state["row_attempts"] += 1
            raise E.QueryCanceled("가짜 시간 초과")
        return real_ex(self, query, *a, **k)

    monkeypatch.setattr(psycopg.Cursor, "executemany", many)
    monkeypatch.setattr(psycopg.Connection, "execute", ex)
    return state, lambda: state.update(blocked=False)


def test_query_canceled_keeps_batch(db, writers, monkeypatch):
    """문장 시간 초과는 값 문제가 아니다: 줄을 버리지 않고 기다렸다 다시 쓴다."""
    _, release = _cancel_patch(monkeypatch)
    buf = RowBuffer()
    w = start(writers, db.writer_dsn, buf, retry_s=(0.1,))
    for i in range(3):
        buf.put_event(mk(n=i))
    time.sleep(1.0)
    assert count(db, "topic_log") == 0
    assert w.connected
    release()
    assert wait_until(lambda: count(db, "topic_log") == 3, 2.0)
    assert count(db, "recorder_log", "WHERE kind IN ('BAD_ROW', 'GAP')") == 0


def test_query_canceled_in_row_path_no_bad_row(db, writers, monkeypatch):
    state, release = _cancel_patch(monkeypatch, batch_value_error=True)
    buf = RowBuffer()
    start(writers, db.writer_dsn, buf, retry_s=(0.2,))
    for i in range(3):
        buf.put_event(mk(n=i))
    assert wait_until(lambda: state["row_attempts"] >= 4, 3.0)
    assert count(db, "recorder_log", "WHERE kind = 'BAD_ROW'") == 0
    release()
    assert wait_until(lambda: count(db, "topic_log") == 3, 3.0)
    assert count(db, "recorder_log", "WHERE kind = 'BAD_ROW'") == 0
