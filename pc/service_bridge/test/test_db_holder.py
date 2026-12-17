"""DB 쥐개(DbHolder): 모드별 묶음 · 세대 · 같은 DB 거절 · 켤 때 검사 (TM-04, 설계 3-2)."""
import logging

import psycopg
import pytest
from conftest import DSN, _dsn
from service_bridge.core.db import (
    DbBundle,
    DbHolder,
    db_identity,
    dsns_from_env,
    same_database,
    same_identity,
)

UNREACHABLE = "postgresql://postgres:x@127.0.0.1:1/none"


def _ids(snap):
    return snap.gen, snap.mode


def test_start_then_swap_bumps_gen_and_returns_old(test_db, test_db2):
    holder = DbHolder({"NORMAL": _dsn(test_db), "TEST": _dsn(test_db2)})
    first = holder.start("NORMAL")
    try:
        assert _ids(first) == (1, "NORMAL")
        assert holder.current() is first
        bundle = holder.open_for("TEST")
        old = holder.swap("TEST", bundle)
        assert old is first and _ids(old) == (1, "NORMAL")
        assert _ids(holder.current()) == (2, "TEST")
        assert holder.current().bundle is bundle
        with bundle.bridge_pool.connection(timeout=5) as c:
            assert c.execute("select current_database()").fetchone()[0] == test_db2
        with old.bundle.web_pool.connection(timeout=5) as c:
            assert c.execute("select current_database()").fetchone()[0] == test_db
    finally:
        holder.current().bundle.close()
        first.bundle.close()


def test_open_for_opens_a_new_bundle_each_time(test_db, test_db2):
    # psycopg_pool은 닫은 풀을 다시 열 수 없다: 같은 모드로 돌아와도 새 묶음
    holder = DbHolder({"NORMAL": _dsn(test_db), "TEST": _dsn(test_db2)})
    a, b = holder.open_for("TEST"), holder.open_for("TEST")
    try:
        assert a is not b and a.bridge_pool is not b.bridge_pool
        assert a.dsn == b.dsn == _dsn(test_db2)
    finally:
        a.close()
        b.close()


def test_has_test_only_with_test_dsn(monkeypatch):
    monkeypatch.setenv("IPONIC_DB_DSN", "service=a")
    monkeypatch.delenv("IPONIC_DB_DSN_TEST", raising=False)
    assert dsns_from_env() == {"NORMAL": "service=a"}
    holder = DbHolder(dsns_from_env(), opener=lambda dsn: DbBundle(dsn, None, None))
    assert holder.has("NORMAL") and not holder.has("TEST")
    assert holder.dsn_for("TEST") is None
    # 자기 DSN이 없는 모드로 켜면 운영 DSN 하나로 돈다(6회차 방식, Ruling F2)
    snap = holder.start("TEST")
    assert (snap.mode, snap.bundle.dsn) == ("TEST", "service=a")
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", "service=b")
    assert dsns_from_env() == {"NORMAL": "service=a", "TEST": "service=b"}
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", "")
    assert dsns_from_env() == {"NORMAL": "service=a"}


def test_fixed_holds_one_bundle_and_optional_dsns():
    holder = DbHolder.fixed("bp", "wp", "service=a")
    with pytest.raises(RuntimeError):
        holder.current()  # mode를 안 주면 start 전
    snap = holder.start("NORMAL")
    assert (snap.gen, snap.mode, snap.bundle.bridge_pool, snap.bundle.web_pool) == (
        1, "NORMAL", "bp", "wp")
    assert holder.start("NORMAL") is snap  # 같은 모드로 다시 부르면 그대로
    with pytest.raises(RuntimeError):
        holder.start("TEST")
    assert holder.has("NORMAL") and not holder.has("TEST")
    two = DbHolder.fixed("bp", "wp", "service=a", mode="TEST",
                         dsns={"NORMAL": "service=a", "TEST": "service=b"})
    assert _ids(two.current()) == (1, "TEST")
    assert two.has("TEST") and two.dsn_for("TEST") == "service=b"


def test_close_closes_shared_pool_once():
    closed = []

    class P:
        def close(self, timeout=None):
            closed.append(timeout)

    p = P()
    DbBundle("d", p, p).close(timeout=1.0)
    assert closed == [1.0]


def _by_address(dbname: str) -> str:
    """IFP_PG_DSN과 같은 서버를 주소(hostaddr)로 가리키는 다른 문자열. 비밀번호도 직접 넣는다.
    시험 서버 주소를 박지 않는다: 이 PC는 127.0.0.1:55432, CI는 postgres:5432(IFP_PG_DSN 그대로)."""
    with psycopg.connect(_dsn("postgres")) as c:
        hostaddr, password = c.info.hostaddr, c.info.password
    return psycopg.conninfo.make_conninfo(DSN, dbname=dbname, hostaddr=hostaddr, password=password)


def test_same_database_through_different_dsn_strings(test_db):
    # (Review Focus 5) 문자열이 달라도(이름 · 주소) 같은 DB면 참
    a = _dsn(test_db)
    b = _by_address(test_db)
    assert a != b
    assert db_identity(a)[2] == test_db
    assert same_database(a, b) is True


def test_socket_side_compares_names_only():
    # 유닉스 소켓 연결은 주소 · 포트가 NULL: 이름만 같아도 같은 DB로 봄(켜지 않는 쪽, PR 전 검토 12-17)
    assert same_identity((None, None, "ifp_test"), ("127.0.0.1", 5432, "ifp_test")) is True
    assert same_identity(("127.0.0.1", 5432, "ifp_test"), (None, None, "ifp_test")) is True
    assert same_identity((None, None, "ifp_test"), ("127.0.0.1", 5432, "ifp_mode_test")) is False
    # 둘 다 TCP면 주소 · 포트 · 이름 셋을 견줌(지금 그대로)
    assert same_identity(("127.0.0.1", 5432, "a"), ("127.0.0.1", 5432, "a")) is True
    assert same_identity(("127.0.0.1", 5432, "a"), ("127.0.0.1", 55432, "a")) is False


def test_two_test_dbs_are_not_same(test_db, test_db2):
    assert same_database(_dsn(test_db), _dsn(test_db2)) is False


def test_same_database_raises_when_unreachable(test_db):
    with pytest.raises(psycopg.OperationalError):
        same_database(_dsn(test_db), UNREACHABLE, timeout=1.0)


# ---- 켤 때 검사 (main) ----
@pytest.fixture
def main_mod(monkeypatch):
    pytest.importorskip("rclpy")
    pytest.importorskip("fleet_interfaces")
    from service_bridge import main as m
    built = []

    def fake_build(db, **kw):
        built.append(db)
        raise m._Terminated()  # 노드를 만드는 대신 바로 끄기 순서로

    monkeypatch.setattr(m, "build", fake_build)
    monkeypatch.setattr(m.signal, "signal", lambda *a: None)
    m.built = built
    return m


def test_main_refuses_same_db(monkeypatch, test_db, main_mod):
    import rclpy
    monkeypatch.setenv("IPONIC_DB_DSN", _dsn(test_db))
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", _by_address(test_db))
    with pytest.raises(SystemExit, match="같은 DB"):
        main_mod.main()
    assert main_mod.built == []
    assert not rclpy.ok()


def test_main_starts_when_test_db_unreachable(monkeypatch, test_db, main_mod, log_of):
    # 사용자 결정 12-16: 켤 때 시험 DB에 붙지 못하면 경고만 남기고 켠다
    monkeypatch.setenv("IPONIC_DB_DSN", _dsn(test_db))
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", UNREACHABLE)
    with log_of("service_bridge", logging.WARNING) as cap:
        main_mod.main()  # SystemExit 없음
    assert len(main_mod.built) == 1 and isinstance(main_mod.built[0], DbHolder)
    assert any("시험 DB에 붙지 못함" in r.getMessage() for r in cap.records)


def test_main_starts_without_test_dsn(monkeypatch, test_db, main_mod):
    monkeypatch.setenv("IPONIC_DB_DSN", _dsn(test_db))
    monkeypatch.delenv("IPONIC_DB_DSN_TEST", raising=False)
    main_mod.main()
    holder = main_mod.built[0]
    assert holder.has("NORMAL") and not holder.has("TEST")
