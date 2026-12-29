"""IFP_PG_DSN이 이 PC 안의 DB를 가리키는지 본다. (tools/ci/run_ros_local.sh가 부름)

맞으면 아무것도 찍지 않고 0, 아니면 까닭 한 줄을 찍고 1로 끝난다. 접속 정보 값은 찍지 않는다.
service=이름 형식이면 ~/.pg_service.conf(또는 PGSERVICEFILE)에서 host를 읽는다. 접속은 하지 않는다.
"""
import configparser
import os
import sys
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict

LOCAL = {"", "localhost", "127.0.0.1", "::1"}


def host_of(dsn: str) -> str | None:
    info = conninfo_to_dict(dsn)
    host = info.get("host")
    service = info.get("service") or os.environ.get("PGSERVICE")
    if host is None and service:
        conf = configparser.ConfigParser(interpolation=None)
        path = os.environ.get("PGSERVICEFILE") or str(Path.home() / ".pg_service.conf")
        conf.read(path, encoding="utf-8")
        if not conf.has_section(service):
            return None
        host = conf[service].get("host")
    if host is None:
        host = os.environ.get("PGHOST", "")
    return host


def main() -> int:
    try:
        host = host_of(os.environ.get("IFP_PG_DSN", ""))
    except Exception:  # 값이 출력되지 않게 예외 내용을 찍지 않는다
        print("IFP_PG_DSN 형식을 읽지 못함")
        return 1
    if host is None:
        print("IFP_PG_DSN의 service 설정을 ~/.pg_service.conf에서 찾지 못함")
        return 1
    hosts = [h.strip() for h in host.split(",")]
    if all(h in LOCAL or h.startswith("/") for h in hosts):
        return 0
    print("IFP_PG_DSN이 이 PC 밖의 DB를 가리킴(시험이 DB를 지우고 다시 만들기 때문에 막음)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
