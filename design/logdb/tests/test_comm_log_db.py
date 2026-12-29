"""통신 기록 표(comm_log) · 계정(comm_ingest) · 스키마 판 시험 (CL-12)."""
import os
import pathlib
import uuid

import psycopg
import pytest
from psycopg import errors

from test_log_db import REC_INSERT, TOPIC_INSERT, as_role, q

# conftest는 다른 폴더(pc/log_recorder/test)에도 있어 import하지 않고 필요한 값을 여기서 다시 정한다
DSN = os.environ.get("IFP_LOGDB_ADMIN_DSN")
SKIP_REASON = "IFP_LOGDB_ADMIN_DSN이 없습니다"
_DB_DIR = pathlib.Path(__file__).resolve().parents[1]
SQL_FILE = _DB_DIR / "log_db.sql"
SQL_FILE_002 = _DB_DIR / "migrations" / "002_comm_log.sql"
RUN_ID = "00000000-0000-0000-0000-000000000001"


def dsn_of(dbname):
    return psycopg.conninfo.make_conninfo(DSN, dbname=dbname)

INSERT = ("INSERT INTO comm_log(ts, v, host, node, boot_id, seq, system_mode, kind, side, name, "
          "phase, result, sender) "
          "VALUES (now(), 1, 'h', 'n', %(boot)s, %(seq)s, %(mode)s, 'srv', 'client', '/x', 'call', 'ok', 's')")


def row(seq=1, mode="NORMAL", boot="b1"):
    return {"boot": boot, "seq": seq, "mode": mode}


def test_tables(log_db_v2):
    assert q(log_db_v2, "SELECT count(*) FROM timescaledb_information.hypertables "
                        "WHERE hypertable_name='comm_log'") == 1
    assert q(log_db_v2, "SELECT array_agg(version ORDER BY version) FROM log_schema_version") == [1, 2]
    assert q(log_db_v2, "SELECT tableowner FROM pg_tables WHERE tablename='comm_log'") == "log_owner"
    # 계정은 클러스터 전체라 실제 DB에서 로그인이 켜졌을 수 있으므로 LOGIN 여부는 보지 않는다
    assert q(log_db_v2, "SELECT count(*) FROM pg_roles WHERE rolname='comm_ingest'") == 1
    for role in ("comm_ingest", "log_reader"):
        assert q(log_db_v2, "SELECT has_database_privilege(%s, current_database(), 'CONNECT')", (role,)) is True


def test_reapply_same(log_db_v2):
    with psycopg.connect(log_db_v2, autocommit=True) as c:
        c.execute(SQL_FILE_002.read_text(encoding="utf-8"))
        c.execute(SQL_FILE_002.read_text(encoding="utf-8"))
    assert q(log_db_v2, "SELECT count(*) FROM log_schema_version") == 2


def _snapshot(dsn):
    with psycopg.connect(dsn, autocommit=True) as c:
        cols = c.execute(
            "SELECT column_name, data_type, is_nullable, column_default, character_maximum_length "
            "FROM information_schema.columns WHERE table_name='comm_log' ORDER BY ordinal_position").fetchall()
        idx = c.execute("SELECT indexname, indexdef FROM pg_indexes WHERE tablename='comm_log' "
                        "AND indexname NOT LIKE 'comm_log_ts_idx%' ORDER BY indexname").fetchall()
        privs = c.execute(
            "SELECT r, p, has_table_privilege(r, 'comm_log', p) FROM "
            "unnest(ARRAY['comm_ingest','log_reader','log_writer','public']) r, "
            "unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE']) p ORDER BY 1, 2").fetchall()
        owner = c.execute("SELECT tableowner FROM pg_tables WHERE tablename='comm_log'").fetchone()
    return cols, idx, privs, owner


def test_fresh_equals_upgrade():
    if not DSN:
        pytest.skip(SKIP_REASON)
    names = [f"lr_{uuid.uuid4().hex[:8]}" for _ in range(2)]
    try:
        with psycopg.connect(DSN, autocommit=True) as c:
            for n in names:
                c.execute(f"CREATE DATABASE {n}")
        fresh, upgraded = (dsn_of(n) for n in names)
        with psycopg.connect(fresh, autocommit=True) as c:
            c.execute(SQL_FILE.read_text(encoding="utf-8"))
            c.execute(SQL_FILE_002.read_text(encoding="utf-8"))
        with psycopg.connect(upgraded, autocommit=True) as c:
            c.execute(SQL_FILE.read_text(encoding="utf-8"))
            c.execute(TOPIC_INSERT, (RUN_ID,))
            c.execute(REC_INSERT, (RUN_ID,))
            c.execute(SQL_FILE_002.read_text(encoding="utf-8"))
        assert _snapshot(fresh) == _snapshot(upgraded)
        assert q(upgraded, "SELECT count(*) FROM topic_log") == 1
        assert q(upgraded, "SELECT count(*) FROM recorder_log") == 1
    finally:
        with psycopg.connect(DSN, autocommit=True) as c:
            for n in names:
                c.execute(f"DROP DATABASE IF EXISTS {n} WITH (FORCE)")


def test_ingest_insert_only(log_db_v2):
    with as_role(log_db_v2, "comm_ingest") as c:
        c.execute(INSERT, row())
        for sql in ("SELECT 1 FROM comm_log", "UPDATE comm_log SET v = v", "DELETE FROM comm_log",
                    "TRUNCATE comm_log"):
            with pytest.raises(errors.InsufficientPrivilege):
                c.execute(sql)


def test_ingest_cannot_touch_others(log_db_v2):
    with as_role(log_db_v2, "comm_ingest") as c:
        with pytest.raises(errors.InsufficientPrivilege):
            c.execute(TOPIC_INSERT, (RUN_ID,))
        with pytest.raises(errors.InsufficientPrivilege):
            c.execute(REC_INSERT, (RUN_ID,))


def test_on_conflict_as_ingest(log_db_v2):
    sql = INSERT + " ON CONFLICT DO NOTHING RETURNING 1"
    with as_role(log_db_v2, "comm_ingest") as c:
        # 같은 ts를 쓰도록 ts를 고정한다(now()는 문장마다 달라 유일 색인에 안 걸림)
        fixed = sql.replace("now(), 1,", "'2026-12-10T00:00:00Z', 1,")
        assert len(c.execute(fixed, row()).fetchall()) == 1
        assert len(c.execute(fixed, row()).fetchall()) == 0


@pytest.mark.parametrize("params, code", [
    (row(seq=0), "23514"),
    (row(mode="X"), "23514"),
])
def test_checks_insert(log_db_v2, params, code):
    with pytest.raises(errors.IntegrityError) as e:
        q(log_db_v2, INSERT + " RETURNING 1", params)
    assert e.value.sqlstate == code


def test_checks_ms_and_reason(log_db_v2):
    base = INSERT.replace("phase, result, sender)", "phase, result, sender, {col})").replace(
        "'s')", "'s', {val})")
    with pytest.raises(errors.IntegrityError) as e:
        q(log_db_v2, base.format(col="ms", val="-1") + " RETURNING 1", row())
    assert e.value.sqlstate == "23514"
    with pytest.raises((errors.DataError, errors.IntegrityError)) as e:
        q(log_db_v2, base.format(col="reason", val="repeat('가', 201)") + " RETURNING 1", row())
    assert e.value.sqlstate == "22001"


def test_reader_can_select(log_db_v2):
    with as_role(log_db_v2, "log_reader") as c:
        assert c.execute("SELECT count(*) FROM comm_log").fetchone()[0] == 0
        with pytest.raises(errors.InsufficientPrivilege):
            c.execute(INSERT, row())
