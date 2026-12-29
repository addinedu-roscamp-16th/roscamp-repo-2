"""DB 시험 틀: 시험마다 lr_<uuid8> DB를 새로 만들고 log_db.sql과 002_comm_log.sql을 적용한다.

design/logdb/tests/conftest.py와 같은 일을 한다(시험 폴더 간 import는 하지 않음).
IFP_LOGDB_ADMIN_DSN이 없으면 DB를 쓰는 시험만 건너뛴다.
"""
import logging
import os
import pathlib
import uuid

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

DSN = os.environ.get("IFP_LOGDB_ADMIN_DSN")
SKIP_REASON = ("IFP_LOGDB_ADMIN_DSN이 없습니다. "
               "IFP_LOGDB_ADMIN_DSN=service=ifp_log_admin 을 앞에 붙여 돌리세요")
_ROOT = pathlib.Path(__file__).resolve().parents[3]
SQL_FILE = _ROOT / "design/logdb/log_db.sql"
SQL_FILE_002 = _ROOT / "design/logdb/migrations/002_comm_log.sql"


def dsn_of(dbname: str) -> str:
    return make_conninfo(DSN, dbname=dbname)


@pytest.fixture
def log_db_v2():
    """스키마 판 2까지 적용한 새 DB의 DSN을 준다. 끝나면 DB를 지운다."""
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


@pytest.fixture(autouse=True)
def _log_ingest_logs_propagate():
    """ROS를 source한 셸에서는 launch가 로거 종류를 LaunchLogger(propagate=False)로 바꿔 두어,
    그 뒤에 만들어진 log_ingest 로거의 기록이 caplog까지 오지 않는다. 시험에서는 늘 올려 보낸다."""
    for name in ("log_ingest.server", "log_ingest.sender"):
        logging.getLogger(name).propagate = True
    yield
