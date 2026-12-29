"""로그 DB 시험 고정물. IFP_LOGDB_ADMIN_DSN이 없어도 읽을 수 있어야 한다.

DB 없는 시험(test_buffer 등)도 이 폴더를 같이 쓰므로, 환경 변수가 없을 때는
고정물을 쓰는 시험만 건너뛴다(DB 시험 파일은 pytestmark로 따로 건너뜀).
"""
import os
import pathlib
import uuid

import pytest

ADMIN_DSN = os.environ.get("IFP_LOGDB_ADMIN_DSN")
SQL_FILE = pathlib.Path(__file__).resolve().parents[3] / "design" / "logdb" / "log_db.sql"


class LogDbAdmin:
    """관리자 DSN으로 lr_<uuid8> DB를 만들고 지운다. 만든 DB는 끝에 모두 지운다."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._made: list[str] = []

    @staticmethod
    def new_name() -> str:
        return f"lr_{uuid.uuid4().hex[:8]}"

    def dsn_of(self, name: str) -> str:
        import psycopg
        return psycopg.conninfo.make_conninfo(self.dsn, dbname=name)

    def writer_dsn(self, name: str) -> str:
        """관리자로 붙되 log_writer 역할로 바꿔 권한(INSERT만)도 같이 확인한다."""
        import psycopg
        return psycopg.conninfo.make_conninfo(
            self.dsn, dbname=name, options="-c role=log_writer")

    def create(self, name: str) -> None:
        import psycopg
        self._made.append(name)
        with psycopg.connect(self.dsn, autocommit=True) as c:
            c.execute(f"CREATE DATABASE {name}")
        with psycopg.connect(self.dsn_of(name), autocommit=True) as c:
            c.execute(SQL_FILE.read_text(encoding="utf-8"))

    def query(self, name: str, sql: str, params=None) -> list[tuple]:
        import psycopg
        with psycopg.connect(self.dsn_of(name), autocommit=True) as c:
            return c.execute(sql, params).fetchall()

    def drop_all(self) -> None:
        import psycopg
        with psycopg.connect(self.dsn, autocommit=True) as c:
            for name in self._made:
                c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        self._made.clear()


@pytest.fixture
def admin():
    if not ADMIN_DSN:
        pytest.skip("IFP_LOGDB_ADMIN_DSN이 없습니다")
    a = LogDbAdmin(ADMIN_DSN)
    try:
        yield a
    finally:
        a.drop_all()


class LogDb:
    def __init__(self, admin: LogDbAdmin, name: str):
        self.admin = admin
        self.name = name
        self.writer_dsn = admin.writer_dsn(name)
        self.admin_dsn = admin.dsn_of(name)

    def query(self, sql: str, params=None) -> list[tuple]:
        return self.admin.query(self.name, sql, params)


@pytest.fixture
def db(admin):
    """log_db.sql을 적용한 새 DB. 끝나면 admin 고정물이 지운다."""
    name = admin.new_name()
    admin.create(name)
    return LogDb(admin, name)
