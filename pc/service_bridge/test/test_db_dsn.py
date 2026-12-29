# ---- DSN 기본값 없음, 서비스 파일 따라 _test 검사 (ROS · DB 접속 불필요) ----
import pytest

from service_bridge.core.db import dsn_from_env
from service_bridge.tools.setup_db import require_test_db


def test_no_dsn_stops_with_the_setup_hint(monkeypatch):
    monkeypatch.delenv("IPONIC_DB_DSN", raising=False)
    with pytest.raises(SystemExit, match="setup_db_secrets.sh"):
        dsn_from_env()


def test_empty_dsn_stops_too(monkeypatch):
    monkeypatch.setenv("IPONIC_DB_DSN", "")
    with pytest.raises(SystemExit):
        dsn_from_env()


def test_service_dsn_names_its_db_from_the_service_file(tmp_path, monkeypatch):
    f = tmp_path / "pg_service.conf"
    f.write_text("[ifp_test]\nhost=127.0.0.1\ndbname=ifp_test\n[ifp_admin]\ndbname=ifp\n")
    monkeypatch.setenv("PGSERVICEFILE", str(f))
    assert require_test_db("service=ifp_test") == "ifp_test"
    with pytest.raises(SystemExit):
        require_test_db("service=ifp_admin")      # Review Focus 2
    assert require_test_db("service=ifp_admin dbname=x_test") == "x_test"  # 문자열의 dbname이 이김


def test_unknown_service_stops(tmp_path, monkeypatch):
    monkeypatch.setenv("PGSERVICEFILE", str(tmp_path / "none.conf"))
    with pytest.raises(SystemExit, match=r"\[nope\] 섹션이 없어"):
        require_test_db("service=nope")
