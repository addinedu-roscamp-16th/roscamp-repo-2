"""쓰기 스레드의 DB 없는 시험: DSN 검사 · 끊김 판단 · 끊긴 동안 경고."""
import logging
import time
import uuid

import psycopg
import psycopg.errors as E
import pytest

from log_recorder.buffer import Row, RowBuffer
from log_recorder.writer import LogWriter


class FakeConn:
    closed = False
    broken = False


def mk_writer():
    w = LogWriter("dbname=x", RowBuffer(), uuid.uuid4(), config_summary={})
    w._conn = FakeConn()
    return w


def test_malformed_dsn_raises_before_start():
    with pytest.raises(psycopg.ProgrammingError):
        LogWriter("this is = not = a dsn", RowBuffer(), uuid.uuid4(), config_summary={})


@pytest.mark.parametrize("err", [
    psycopg.OperationalError("no sqlstate"),
    psycopg.InterfaceError("the connection is closed"),
    E.AdminShutdown(),
    E.ConnectionFailure(),
])
def test_connection_errors_are_lost(err):
    assert mk_writer()._is_lost(err)


@pytest.mark.parametrize("err", [
    E.QueryCanceled(),
    E.ProgramLimitExceeded(),
    E.InvalidTextRepresentation(),
    TypeError("not serializable"),
])
def test_value_errors_are_not_lost(err):
    assert not mk_writer()._is_lost(err)


def test_broken_conn_is_lost():
    w = mk_writer()
    w._conn.broken = True
    assert w._is_lost(E.QueryCanceled())


def test_query_canceled_is_transient():
    assert LogWriter._is_transient(E.QueryCanceled())
    assert not LogWriter._is_transient(E.ProgramLimitExceeded())
    assert not LogWriter._is_transient(TypeError("x"))


@pytest.mark.parametrize("error", [E.DiskFull, E.InsufficientPrivilege])
def test_failed_db_write_keeps_rows_until_recovery(error):
    class FailingConn(FakeConn):
        writable = False
        committed = []

        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def executemany(self, query, params):
            if not self.writable:
                raise error("DB 쓰기 실패")
            self.committed.extend(p[3] for p in params)

        def execute(self, *_, **__):
            raise error("DB 쓰기 실패")

        def rollback(self):
            pass

        def commit(self):
            pass

    writer = mk_writer()
    writer._conn = conn = FailingConn()
    rows = [Row(i, "recv", i, f"/event/{i}", None, "pkg/msg/T", "NORMAL", {})
            for i in range(3)]

    with pytest.raises(error):
        writer._write_rows(rows)
    assert writer._held == rows

    conn.writable = True
    writer._write_rows(writer._held)
    assert conn.committed == [r.topic for r in rows]
    assert not writer._held


@pytest.mark.parametrize("err, state", [
    (E.InvalidPassword(), "28P01"),
    (E.InvalidCatalogName(), "3D000"),
    (psycopg.OperationalError('connection failed: ... FATAL:  password authentication failed '
                              'for user "log_writer"'), "28P01"),
    (psycopg.OperationalError('connection failed: ... FATAL:  database "nope" does not exist'),
     "3D000"),
    (psycopg.OperationalError('connection failed: ... FATAL:  role "x" does not exist'), None),
    (psycopg.OperationalError("connection failed: ... Connection refused"), None),
])
def test_connect_cause(err, state):
    cause = LogWriter._connect_cause(err)
    assert (cause.split()[0] if cause else None) == state


def test_still_down_warns_repeatedly(caplog, monkeypatch):
    """처음부터 닿지 않는 DSN: 끊긴 동안 still_down_log_s마다 WARN이 다시 나온다."""
    # ROS의 launch_testing pytest 플러그인이 불러오는 launch.logging이 로거의 propagate를
    # 끄므로 caplog(루트 처리기)까지 오도록 이 시험 동안만 켠다
    monkeypatch.setattr(logging.getLogger("log_recorder"), "propagate", True)
    buf = RowBuffer(event_cap=1)
    for i in range(3):  # 1줄 남고 2줄 버림
        buf.put_event(Row(i, "recv", i, "/e", None, "pkg/msg/T", "NORMAL", {"n": i}))
    w = LogWriter("host=127.0.0.1 port=1 dbname=none user=none connect_timeout=1", buf,
                  uuid.uuid4(), config_summary={}, flush_s=0.05, retry_s=(0.05,),
                  still_down_log_s=0.3)
    with caplog.at_level(logging.WARNING, logger="log_recorder"):
        w.start()
        time.sleep(1.2)
        w.stop(1.0)
    first = [r for r in caplog.records if "붙지 못했습니다(다시 시도" in r.getMessage()]
    again = [r.getMessage() for r in caplog.records if "아직 붙지 못했습니다" in r.getMessage()]
    assert len(first) == 1
    assert len(again) >= 2
    assert "들고 있는 줄 1" in again[-1] and "버린 줄 2" in again[-1]
    assert not w.is_alive()
