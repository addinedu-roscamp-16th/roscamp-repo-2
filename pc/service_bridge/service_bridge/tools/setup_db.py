# ---- 시험 DB 준비: IPONIC_DB_DSN의 DB를 지우고 다시 만든 뒤 두 SQL과 seed 적용 ----
import argparse
import configparser
import os
import pathlib
import sys

import psycopg

from service_bridge.core.db import dsn_from_env
from service_bridge.tools.seed import seed

SQL_FILES = ("order_db.sql", "order_db_extra.sql")
MAINTENANCE_DB = "postgres"


# ---- pg_service 파일에서 DB 이름 찾기 (libpq와 같은 차례) ----
def _service_dbname(service: str) -> str:
    files = [os.environ.get("PGSERVICEFILE") or os.path.expanduser("~/.pg_service.conf")]
    sysconf = os.environ.get("PGSYSCONFDIR")
    if sysconf:
        files.append(os.path.join(sysconf, "pg_service.conf"))
    for f in files:
        cp = configparser.ConfigParser(interpolation=None)
        try:
            cp.read(f, encoding="utf-8")
        except configparser.Error:
            continue
        if cp.has_section(service):
            return cp.get(service, "dbname", fallback="")
    raise SystemExit(f"setup_db: pg_service에 [{service}] 섹션이 없어 멈춤")


def dsn_dbname(dsn: str) -> str:
    """DSN이 가리키는 DB 이름(붙지 않고 읽음). 문자열의 dbname, 없으면 pg_service 섹션의 값. 모르면 빈 글."""
    info = psycopg.conninfo.conninfo_to_dict(dsn)
    name = info.get("dbname") or ""
    if not name and info.get("service"):  # 문자열에 dbname이 있으면 그쪽이 이긴다
        name = _service_dbname(info["service"])
    return name


# ---- 지워도 되는 DB인지 확인 ----
def require_test_db(dsn: str) -> str:
    """DSN의 DB 이름. `_test`로 끝나지 않으면 SystemExit.

    DB를 통째로 지우는 명령이라, DSN을 잘못 줘도 운영 DB를 지우지 않게 이름으로 막는다.
    """
    name = dsn_dbname(dsn)
    if not name.endswith("_test"):
        raise SystemExit(f"setup_db: DB 이름이 _test로 끝나지 않아 멈춤 (지우는 명령): {name!r}")
    return name


# ---- 스키마 파일 찾기 ----
def find_sql_dir() -> pathlib.Path:
    """design/db 폴더: $IPONIC_REPO, 지금 폴더, 이 파일 위 폴더 순으로 찾는다."""
    bases = [pathlib.Path(p) for p in (os.environ.get("IPONIC_REPO"), os.getcwd()) if p]
    bases += pathlib.Path(__file__).resolve().parents
    for base in bases:
        d = base / "design" / "db"
        if all((d / f).is_file() for f in SQL_FILES):
            return d
    raise SystemExit("setup_db: design/db를 못 찾음. 저장소 폴더에서 부르거나 --sql-dir를 주세요")


# ---- 지우고 다시 만들기 ----
def setup_db(dsn: str, sql_dir: pathlib.Path) -> dict:
    name = require_test_db(dsn)
    # 지울 DB에는 접속한 채 DROP할 수 없어 관리용 DB로 붙는다. FORCE는 남은 연결을 끊는다
    admin = psycopg.conninfo.make_conninfo(dsn, dbname=MAINTENANCE_DB)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        c.execute(f'CREATE DATABASE "{name}"')
    with psycopg.connect(dsn, autocommit=True) as c:
        for f in SQL_FILES:  # order_db_extra.sql은 order_db.sql 위에 얹으므로 순서대로
            c.execute((sql_dir / f).read_text(encoding="utf-8"))
        return seed(c)


# ---- 실행 ----
def main(args=None):
    parser = argparse.ArgumentParser(description="시험 DB를 지우고 다시 만든다 (_test DB만)")
    parser.add_argument("--sql-dir", type=pathlib.Path, help="order_db.sql이 있는 폴더")
    opts = parser.parse_args(args)
    dsn = dsn_from_env()
    require_test_db(dsn)
    out = setup_db(dsn, opts.sql_dir or find_sql_dir())
    print(f"setup_db: {require_test_db(dsn)} 준비됨, 계정 {out['account_id']}, "
          f"상품 {out['products']}")


if __name__ == "__main__":
    sys.exit(main())
