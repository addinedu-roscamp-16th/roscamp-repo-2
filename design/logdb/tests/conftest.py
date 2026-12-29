"""로그 DB 시험 틀: 시험마다 lr_<uuid8> DB를 새로 만들고 log_db.sql을 적용한다.

IFP_LOGDB_ADMIN_DSN이 없으면 DB를 쓰는 시험만 건너뛴다(다른 폴더와 함께 돌려도 멈추지 않게).
"""
import os
import pathlib
import uuid

import psycopg
import pytest

DSN = os.environ.get("IFP_LOGDB_ADMIN_DSN")
SKIP_REASON = ("IFP_LOGDB_ADMIN_DSN이 없습니다. tools/db/setup_logdb_secrets.sh 뒤 "
               "IFP_LOGDB_ADMIN_DSN=service=ifp_log_admin")
SQL_FILE = pathlib.Path(__file__).resolve().parents[1] / "log_db.sql"
SQL_FILE_002 = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "002_comm_log.sql"


def dsn_of(dbname: str) -> str:
    return psycopg.conninfo.make_conninfo(DSN, dbname=dbname)


@pytest.fixture
def log_db():
    """log_db.sql을 적용한 새 DB의 DSN을 준다. 끝나면 DB를 지운다."""
    if not DSN:
        pytest.skip(SKIP_REASON)
    name = f"lr_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    try:
        with psycopg.connect(dsn_of(name), autocommit=True) as c:
            c.execute(SQL_FILE.read_text(encoding="utf-8"))
        yield dsn_of(name)
    finally:
        with psycopg.connect(DSN, autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture
def log_db_v2():
    """log_db.sql에 002_comm_log.sql까지 적용한 새 DB의 DSN을 준다. 끝나면 DB를 지운다."""
    if not DSN:
        pytest.skip(SKIP_REASON)
    name = f"lr_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    try:
        with psycopg.connect(dsn_of(name), autocommit=True) as c:
            c.execute(SQL_FILE.read_text(encoding="utf-8"))
            c.execute(SQL_FILE_002.read_text(encoding="utf-8"))
        yield dsn_of(name)
    finally:
        with psycopg.connect(DSN, autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
