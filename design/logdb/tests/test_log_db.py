"""로그 DB 스키마 · 권한 시험."""
import pathlib
import uuid

import psycopg
import pytest
from psycopg import errors


SQL_FILE = pathlib.Path(__file__).resolve().parents[1] / "log_db.sql"


def q(dsn, sql, params=None):
    with psycopg.connect(dsn, autocommit=True) as c:
        return c.execute(sql, params).fetchone()[0]


def as_role(dsn, role):
    c = psycopg.connect(dsn, autocommit=True)
    c.execute(f"SET ROLE {role}")
    return c


TOPIC_INSERT = ("INSERT INTO topic_log(ts, ts_source, recv_ts, topic, type, system_mode, run_id, data) "
                "VALUES (now(), 'header', now(), '/t', 'x/Y', 'NORMAL', %s, '{}')")
REC_INSERT = "INSERT INTO recorder_log(run_id, kind) VALUES (%s, 'START')"


def test_tables_and_hypertable(log_db):
    # topic_log가 hypertable이고 recorder_log는 보통 표
    assert q(log_db, "SELECT count(*) FROM timescaledb_information.hypertables WHERE hypertable_name='topic_log'") == 1
    assert q(log_db, "SELECT count(*) FROM timescaledb_information.hypertables WHERE hypertable_name='recorder_log'") == 0


def test_owner_is_log_owner_nologin(log_db):
    assert q(log_db, "SELECT tableowner FROM pg_tables WHERE tablename='topic_log'") == "log_owner"
    assert q(log_db, "SELECT tableowner FROM pg_tables WHERE tablename='recorder_log'") == "log_owner"
    assert q(log_db, "SELECT rolcanlogin FROM pg_roles WHERE rolname='log_owner'") is False


def test_writer_inserts_only(log_db):
    with as_role(log_db, "log_writer") as c:
        c.execute(TOPIC_INSERT, (uuid.uuid4(),))
        c.execute(REC_INSERT, (uuid.uuid4(),))
        for table in ("topic_log", "recorder_log"):
            for sql in (f"SELECT 1 FROM {table}", f"UPDATE {table} SET run_id = run_id",
                        f"DELETE FROM {table}", f"TRUNCATE {table}"):
                with pytest.raises(errors.InsufficientPrivilege):
                    c.execute(sql)


def test_reader_selects_only(log_db):
    with as_role(log_db, "log_reader") as c:
        assert c.execute("SELECT count(*) FROM topic_log").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM recorder_log").fetchone()[0] == 0
        with pytest.raises(errors.InsufficientPrivilege):
            c.execute(TOPIC_INSERT, (uuid.uuid4(),))
        with pytest.raises(errors.InsufficientPrivilege):
            c.execute(REC_INSERT, (uuid.uuid4(),))


def test_checks_reject_bad_values(log_db):
    with psycopg.connect(log_db, autocommit=True) as c:
        for sql in (TOPIC_INSERT.replace("'header'", "'x'"),
                    TOPIC_INSERT.replace("'NORMAL'", "'RUN'"),
                    REC_INSERT.replace("'START'", "'OTHER'")):
            with pytest.raises(errors.CheckViolation):
                c.execute(sql, (uuid.uuid4(),))


def test_sql_is_rerunnable(log_db):
    with psycopg.connect(log_db, autocommit=True) as c:
        c.execute(SQL_FILE.read_text(encoding="utf-8"))
