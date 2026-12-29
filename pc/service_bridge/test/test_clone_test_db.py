"""시험 DB 복제 · 정리 도구 시험 (7회차 C-15 TM-07, 설계 3-5).

시험 틀의 t_ DB만 쓴다. 운영 DB(ifp_test) · 시험 모드 DB(ifp_mode_test) 이름은 쓰지 않는다.
"""
import os
import shutil
import subprocess

import psycopg
import pytest
from conftest import _dsn
from psycopg.types.json import Jsonb
from service_bridge.core.intake import place_order
from service_bridge.core.types import OrderLine, OrderRequest, PlaceError
from service_bridge.tools import clone_test_db
from service_bridge.tools.clone_test_db import (
    cleanup,
    dump_restore,
    pg_exec_from_env,
    refuse_open_close,
    refuse_operating_db,
    refuse_same_db,
)
from service_bridge.tools.seed import seed

ENDED = ("SHIPPED", "PARTIAL", "CANCELLED")


def _order(conn, seeded, key, kind="mentos", qty=1):
    req = OrderRequest(seeded["account_id"], (OrderLine(seeded["products"][kind], qty),))
    return place_order(conn, req, key)


def _start_close(conn, admin) -> None:
    """IN_PROGRESS 마감 한 줄. 트리거가 7001 배타 보유를 요구하므로 같은 트랜잭션에서 잠근다."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(7001)")
        conn.execute("INSERT INTO stock_close (started_by, close_kind) VALUES (%s, 'MANUAL')",
                     (admin,))


# ---- 대상 확인 ----
def test_refuse_same_db(test_db, monkeypatch):
    dsn = _dsn(test_db)
    with psycopg.connect(dsn, autocommit=True) as c:
        seed(c)
    with pytest.raises(SystemExit, match="같은 DB"):
        refuse_same_db(dsn, dsn)
    # main도 지우기 전에 멈춘다(덤프 명령이 불리면 false라 실패 코드가 됨)
    monkeypatch.setenv("IPONIC_DB_DSN", dsn)
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", dsn)
    monkeypatch.setenv("IPONIC_PG_EXEC", "false")
    with pytest.raises(SystemExit, match="같은 DB"):
        clone_test_db.main([])
    with psycopg.connect(dsn, autocommit=True) as c:
        assert c.execute("SELECT count(*) FROM account").fetchone()[0] == 3


def test_refuse_same_db_allows_other_and_missing_target(test_db, test_db2):
    refuse_same_db(_dsn(test_db), _dsn(test_db2))
    # 처음 복제할 때는 대상 DB가 아직 없다
    refuse_same_db(_dsn(test_db), _dsn(f"{test_db}_none"))


def test_refuse_open_close(test_db, test_db2):
    with psycopg.connect(_dsn(test_db), autocommit=True) as c:
        _start_close(c, seed(c)["accounts"]["admin"])
    with pytest.raises(SystemExit, match="마감"):
        refuse_open_close(_dsn(test_db))
    refuse_open_close(_dsn(test_db2))   # 진행 중 마감이 없으면 지나감


# ---- 정리 ----
def test_cleanup_result(conn, seeded):
    trips = {}
    for status in ("RECEIVED", "ASSIGNED", "HELD", "TRANSPORTING", "CANCELLED"):
        res = _order(conn, seeded, f"key-{status}")
        trips[status] = res.trip_ids[0]
        if status != "RECEIVED":
            conn.execute("UPDATE trip SET status = %s, robot_id = 'pode1' WHERE trip_id = %s",
                         (status, res.trip_ids[0]))
            conn.execute("UPDATE orders SET status = %s WHERE order_id = %s",
                         (status, res.order_id))
    conn.execute("DELETE FROM trip_dispatch WHERE trip_id = %s", (trips["CANCELLED"],))
    conn.execute("INSERT INTO alert (level, code, source, message) "
                 "VALUES ('WARN', 'LATE_REPORT', 'service_bridge', '늦은 보고')")
    assert conn.execute("SELECT run_mode FROM run_state").fetchone()[0] == "RUN"
    stock = conn.execute("SELECT product_id, stock_qty FROM product ORDER BY 1").fetchall()

    out = cleanup(conn)

    assert out == {"trips": 4, "orders": 4, "dispatch": 4, "alerts": 1}
    assert conn.execute("SELECT count(*) FROM trip WHERE status <> ALL(%s)",
                        (list(ENDED),)).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM orders WHERE status <> 'CANCELLED'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM trip_dispatch").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM alert WHERE status = 'OPEN'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM alert WHERE resolved_at IS NULL").fetchone()[0] == 0
    assert conn.execute("SELECT run_mode FROM run_state").fetchone()[0] == "PAUSE"
    # 정지는 사람 없이: 기록 줄 없음, updated_by NULL
    assert conn.execute("SELECT count(*) FROM admin_action").fetchone()[0] == 0
    assert conn.execute("SELECT updated_by FROM run_state").fetchone()[0] is None
    assert conn.execute("SELECT product_id, stock_qty FROM product ORDER BY 1").fetchall() == stock
    hist = conn.execute(
        "SELECT trip_id, from_status, reason, actor FROM status_history "
        "WHERE to_status = 'CANCELLED' AND trip_id IS NOT NULL ORDER BY trip_id").fetchall()
    assert sorted(hist) == sorted(
        (trips[s], s, "OPERATOR_ABORT", "SYSTEM")
        for s in ("RECEIVED", "ASSIGNED", "HELD", "TRANSPORTING"))
    # 이미 끝난 건은 건드리지 않는다
    assert all(row[0] != trips["CANCELLED"] for row in hist)


def test_cleanup_twice_changes_nothing(conn, seeded):
    _order(conn, seeded, "key-1")
    cleanup(conn)
    assert cleanup(conn) == {"trips": 0, "orders": 0, "dispatch": 0, "alerts": 0}


def test_clone_closes_pending_safety_commands(conn, seeded):
    admin = seeded["accounts"]["admin"]
    conn.execute("insert into admin_action (account_id, action, request_id, result, payload) values "
                 "(%s, 'ESTOP_RELEASE', 'k-c1', 'SENT', %s)", (admin, Jsonb({"stamp": {"sec": 1, "nanosec": 0}})))
    conn.execute("insert into admin_action (account_id, action, robot_id, request_id, result) values "
                 "(%s, 'REINSTATE', 'pode1', 'k-c2', 'SENT')", (admin,))
    cleanup(conn)
    assert conn.execute("select count(*) from admin_action where result='SENT' and final_result is null").fetchone()[0] == 0
    assert conn.execute("select final_result from admin_action where request_id='k-c1'").fetchone()[0] == "UNCONFIRMED"


# ---- 덤프 · 복원 (컨테이너 안 pg_dump · pg_restore) ----
def _pg_exec_ready() -> bool:
    """덤프 명령을 쓸 수 있는가: IPONIC_PG_EXEC를 따로 주었거나, 기본 컨테이너(db-pg-1)가 돌고 있음.
    CI는 docker는 있어도 이 컨테이너가 없어(PostgreSQL은 서비스 컨테이너) 건너뜀(PR #82 CI 12-17)."""
    if os.environ.get("IPONIC_PG_EXEC"):
        return True
    if shutil.which("docker") is None:
        return False
    r = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", "db-pg-1"],
                       capture_output=True, text=True, timeout=10, check=False)
    return r.returncode == 0 and r.stdout.strip() == "true"


@pytest.mark.skipif(not _pg_exec_ready(), reason="덤프 명령 없음(IPONIC_PG_EXEC 없고 db-pg-1 컨테이너가 돌지 않음)")
def test_dump_restore_copies_accounts_and_stock(test_db, test_db2):
    src, dst = _dsn(test_db), _dsn(test_db2)
    with psycopg.connect(src, autocommit=True) as c:
        seeded = seed(c)
        c.execute("INSERT INTO account (login_id, password_hash, role, name) "
                  "VALUES ('dev1', 'x', 'DEV', '개발')")
        _order(c, seeded, "key-1", qty=2)
        want_accounts = c.execute("SELECT account_id, login_id, role FROM account ORDER BY 1").fetchall()
        want_stock = c.execute("SELECT product_id, stock_qty FROM product ORDER BY 1").fetchall()
    dump_restore(src, dst, pg_exec_from_env())
    with psycopg.connect(dst, autocommit=True) as c:
        assert c.execute("SELECT account_id, login_id, role FROM account ORDER BY 1").fetchall() == want_accounts
        assert c.execute("SELECT product_id, stock_qty FROM product ORDER BY 1").fetchall() == want_stock
        assert c.execute("SELECT count(*) FROM trip").fetchone()[0] == 1
    # 원본은 그대로
    with psycopg.connect(src, autocommit=True) as c:
        assert c.execute("SELECT count(*) FROM account").fetchone()[0] == len(want_accounts)


# ---- 시험 주문 준비 ----
def test_prepare_test_orders_t_prefix_and_pause(test_db, monkeypatch, capsys):
    from service_bridge.tools import prepare_test_orders
    dsn = _dsn(test_db)
    with psycopg.connect(dsn, autocommit=True) as c:
        seeded = seed(c)
        today = c.execute("SELECT to_char(current_date, 'YYYYMMDD')").fetchone()[0]
    monkeypatch.delenv("IPONIC_DB_DSN", raising=False)
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", dsn)
    assert prepare_test_orders.main(
        ["--account", str(seeded["account_id"]), "--items", "mentos:1", "--count", "2"]) == 0
    out = capsys.readouterr().out
    assert f"T-{today}-0001-1" in out and f"T-{today}-0002-1" in out
    with psycopg.connect(dsn, autocommit=True) as c:
        assert c.execute("SELECT run_mode FROM run_state").fetchone()[0] == "PAUSE"
        assert c.execute("SELECT count(*) FROM orders WHERE order_id LIKE 'T-%'").fetchone()[0] == 2


def test_dump_restore_failure_exits(test_db, test_db2):
    # 덤프 · 복원 명령이 실패하면 0이 아닌 종료(SystemExit). 대상은 빈 DB로 남는다
    with pytest.raises(SystemExit, match="pg_dump 실패"):
        dump_restore(_dsn(test_db), _dsn(test_db2), ["false"])


# ---- 운영 DB 막기 · _test 아닌 대상 · 복제된 진행 중 마감 (검토 1차) ----
def test_refuse_operating_db_by_name():
    for dsn in ("dbname=ifp_test", "host=127.0.0.1 port=55432 dbname=ifp_test user=postgres"):
        with pytest.raises(SystemExit, match="운영 DB"):
            refuse_operating_db(dsn)
    refuse_operating_db("dbname=ifp_mode_test")


def test_main_refuses_operating_target_before_connecting(test_db, monkeypatch):
    # 두 변수가 바뀐 경우: 대상이 운영 DB 이름이면 어느 DB에도 붙기 전에 멈춘다
    def boom(*_a, **_k):
        raise AssertionError("붙거나 지우면 안 됨")
    for name in ("refuse_same_db", "refuse_open_close", "dump_restore", "db_identity"):
        monkeypatch.setattr(clone_test_db, name, boom)
    monkeypatch.setenv("IPONIC_DB_DSN", _dsn(test_db))
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", "host=127.0.0.1 port=1 dbname=ifp_test")
    monkeypatch.setenv("IPONIC_PG_EXEC", "false")
    with pytest.raises(SystemExit, match="운영 DB"):
        clone_test_db.main([])


def test_main_refuses_non_test_target_and_keeps_data(test_db, test_db2, monkeypatch):
    # 시험 틀의 t_ DB는 _test로 끝나지 않는다: 지우기 전에 멈추고 대상 데이터는 그대로
    with psycopg.connect(_dsn(test_db2), autocommit=True) as c:
        seed(c)
    monkeypatch.setenv("IPONIC_DB_DSN", _dsn(test_db))
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", _dsn(test_db2))
    monkeypatch.setenv("IPONIC_PG_EXEC", "false")
    with pytest.raises(SystemExit, match="_test로 끝나지 않아"):
        clone_test_db.main([])
    with psycopg.connect(_dsn(test_db2), autocommit=True) as c:
        assert c.execute("SELECT count(*) FROM account").fetchone()[0] == 3


def test_cleanup_stops_on_copied_open_close(conn, seeded):
    _order(conn, seeded, "key-1")
    _start_close(conn, seeded["accounts"]["admin"])
    with pytest.raises(SystemExit, match="다시 돌리세요"):
        cleanup(conn)
    # 되돌려져 아무것도 바뀌지 않음
    assert conn.execute("SELECT count(*) FROM trip WHERE status = 'RECEIVED'").fetchone()[0] == 1
    assert conn.execute("SELECT run_mode FROM run_state").fetchone()[0] == "RUN"


def test_prepare_refuses_operating_db_without_normal_dsn(monkeypatch):
    """시험 DB 주소만 주고 실수로 운영 DB(ifp_test)를 넣어도, 붙기 전에 이름으로 막는다(PR 전 검토 12-17)."""
    from service_bridge.tools import prepare_test_orders
    monkeypatch.delenv("IPONIC_DB_DSN", raising=False)
    # 붙을 수 없는 주소: 이름 검사 없이 붙으려 했다면 SystemExit이 아니라 DB 오류(종료 코드)로 끝남
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", "host=127.0.0.1 port=1 dbname=ifp_test connect_timeout=1")
    with pytest.raises(SystemExit, match=r"^prepare_test_orders: .*운영 DB"):
        prepare_test_orders.main(["--account", "1", "--items", "mentos:1"])


def test_prepare_unknown_account_keeps_run(test_db, monkeypatch, capsys):
    from service_bridge.tools import prepare_test_orders
    dsn = _dsn(test_db)
    with psycopg.connect(dsn, autocommit=True) as c:
        seed(c)
        assert c.execute("SELECT run_mode FROM run_state").fetchone()[0] == "RUN"
    monkeypatch.delenv("IPONIC_DB_DSN", raising=False)
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", dsn)
    assert prepare_test_orders.main(["--account", "99999", "--items", "mentos:1"]) == 1
    assert "UNKNOWN_ACCOUNT" in capsys.readouterr().err
    with psycopg.connect(dsn, autocommit=True) as c:
        assert c.execute("SELECT run_mode FROM run_state").fetchone()[0] == "RUN"   # 0건이면 바꾸지 않음 (B-1)
        assert c.execute("SELECT count(*) FROM admin_action").fetchone()[0] == 0


# ---- 시험 주문 상품을 코드 · 이름으로 (C-15 보완) ----
def _prep_env(test_db, monkeypatch):
    dsn = _dsn(test_db)
    with psycopg.connect(dsn, autocommit=True) as c:
        seeded = seed(c)
    monkeypatch.delenv("IPONIC_DB_DSN", raising=False)
    monkeypatch.setenv("IPONIC_DB_DSN_TEST", dsn)
    return dsn, seeded


def _run_mode(dsn):
    with psycopg.connect(dsn, autocommit=True) as c:
        return c.execute("SELECT run_mode FROM run_state").fetchone()[0]


def _order_count(dsn):
    with psycopg.connect(dsn, autocommit=True) as c:
        return c.execute("SELECT count(*) FROM orders WHERE order_id LIKE 'T-%'").fetchone()[0]


def test_prepare_by_name_t_prefix_and_pause(test_db, monkeypatch, capsys):
    import re

    from service_bridge.tools import prepare_test_orders
    dsn, seeded = _prep_env(test_db, monkeypatch)
    assert prepare_test_orders.main(
        ["--account", str(seeded["account_id"]), "--items", "mygummy:2,참붕어빵:1"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"prepare_test_orders: 주문 T-\d{8}-0001 운반 건 T-\d{8}-0001-1 "
                     r"\(과즙팡 비타민 마이구미 2 · 참붕어빵 1\)", out), out
    assert _order_count(dsn) == 1
    assert _run_mode(dsn) == "PAUSE"


def test_prepare_name_ignores_space_and_case(test_db, monkeypatch):
    from service_bridge.tools import prepare_test_orders
    dsn, seeded = _prep_env(test_db, monkeypatch)
    assert prepare_test_orders.main(
        ["--account", str(seeded["account_id"]), "--items", "자유시간mini:1"]) == 0
    assert prepare_test_orders.main(
        ["--account", str(seeded["account_id"]), "--items", "MENTOS:1"]) == 0
    assert _order_count(dsn) == 2


def test_prepare_number_is_unknown(test_db, monkeypatch, capsys):
    from service_bridge.tools import prepare_test_orders
    dsn, seeded = _prep_env(test_db, monkeypatch)
    assert prepare_test_orders.main(["--account", str(seeded["account_id"]), "--items", "3:2"]) == 1
    cap = capsys.readouterr()
    assert "모르는 상품: 3. 쓸 수 있는 이름: " in cap.err
    assert "prepare_test_orders: 넣은 주문이 없어 작업 상태를 바꾸지 않음" in cap.out
    assert "작업 모드 정지" not in cap.out
    assert _order_count(dsn) == 0
    assert _run_mode(dsn) == "RUN"


def test_prepare_unknown_name_no_orders_keeps_run(test_db, monkeypatch, capsys):
    from service_bridge.tools import prepare_test_orders
    dsn, seeded = _prep_env(test_db, monkeypatch)
    assert prepare_test_orders.main(
        ["--account", str(seeded["account_id"]), "--items", "초코:1,mentos:1"]) == 1
    err = capsys.readouterr().err
    assert "모르는 상품: 초코" in err
    assert "mentos(미니멘토스 레인보우)" in err
    assert _order_count(dsn) == 0
    assert _run_mode(dsn) == "RUN"


# ---- 0건이면 정지로 바꾸지 않음, --keep-run, 오류 보고 (7회차 후속 B-1) ----
def _conn(dsn):
    return psycopg.connect(dsn, autocommit=True)


def _items(conn, kind="mentos", qty=1):
    pid = conn.execute("SELECT product_id FROM product WHERE kind = %s", (kind,)).fetchone()[0]
    return (OrderLine(pid, qty),)


def _fail_second_place(monkeypatch, exc):
    """첫 place_order는 진짜로 부르고(커밋), 두 번째에서 exc를 올린다."""
    from service_bridge.tools import prepare_test_orders as tool
    real = tool.place_order
    calls = []

    def fake(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise exc
        return real(*a, **k)
    monkeypatch.setattr(tool, "place_order", fake)
    return tool


def test_prepare_zero_placed_does_not_pause(test_db, monkeypatch):
    from service_bridge.tools import prepare_test_orders as tool
    dsn, seeded = _prep_env(test_db, monkeypatch)
    with _conn(dsn) as c:
        res = tool.prepare(c, seeded["account_id"], _items(c, qty=9999), 2)   # 재고 없음 거절
    assert len(res) == 1 and isinstance(res[0], PlaceError)
    assert _run_mode(dsn) == "RUN"


def test_prepare_exception_before_any_order_does_not_pause(test_db, monkeypatch):
    from service_bridge.tools import prepare_test_orders as tool
    dsn, seeded = _prep_env(test_db, monkeypatch)

    def boom(*a, **k):
        raise psycopg.OperationalError("boom")
    monkeypatch.setattr(tool, "place_order", boom)
    with _conn(dsn) as c, pytest.raises(psycopg.OperationalError, match="boom") as ei:
        tool.prepare(c, seeded["account_id"], _items(c), 2)
    assert ei.value.placed == 0 and ei.value.pause_outcome == "NONE"
    assert _run_mode(dsn) == "RUN"


def test_prepare_exception_after_one_order_pauses(test_db, monkeypatch):
    dsn, seeded = _prep_env(test_db, monkeypatch)
    tool = _fail_second_place(monkeypatch, psycopg.OperationalError("boom"))
    with _conn(dsn) as c, pytest.raises(psycopg.OperationalError, match="boom") as ei:
        tool.prepare(c, seeded["account_id"], _items(c), 2)
    assert ei.value.placed == 1 and ei.value.pause_outcome == "PAUSED" and ei.value.pause_error is None
    assert _order_count(dsn) == 1
    assert _run_mode(dsn) == "PAUSE"


def test_main_db_error_after_one_order_prints_pause(test_db, monkeypatch, capsys):
    dsn, seeded = _prep_env(test_db, monkeypatch)
    tool = _fail_second_place(monkeypatch, psycopg.OperationalError("boom"))
    assert tool.main(["--account", str(seeded["account_id"]), "--items", "mentos:1", "--count", "2"]) == 1
    cap = capsys.readouterr()
    assert "DB 오류로 멈춤: boom" in cap.err and "넣은 주문 1건" in cap.err
    assert "prepare_test_orders: 작업 모드 정지" in cap.err
    assert _run_mode(dsn) == "PAUSE"


def test_main_keep_run_db_error_after_one_order_keeps_run(test_db, monkeypatch, capsys):
    dsn, seeded = _prep_env(test_db, monkeypatch)
    tool = _fail_second_place(monkeypatch, psycopg.OperationalError("boom"))
    assert tool.main(["--account", str(seeded["account_id"]), "--items", "mentos:1", "--count", "2",
                      "--keep-run"]) == 1
    err = capsys.readouterr().err
    assert "넣은 주문 1건" in err and "작업 상태 그대로(진행 중이면 바로 배정됨)" in err
    assert "작업 모드 정지" not in err
    assert _run_mode(dsn) == "RUN"


def test_prepare_order_and_pause_both_fail_keeps_original(test_db, monkeypatch):
    dsn, seeded = _prep_env(test_db, monkeypatch)
    tool = _fail_second_place(monkeypatch, psycopg.OperationalError("boom"))

    def bad_pause(conn):
        raise psycopg.OperationalError("pause")
    monkeypatch.setattr(tool, "_pause", bad_pause)
    with _conn(dsn) as c, pytest.raises(psycopg.OperationalError, match="boom") as ei:
        tool.prepare(c, seeded["account_id"], _items(c), 2)
    e = ei.value
    assert e.placed == 1 and e.pause_outcome == "FAILED" and "pause" in str(e.pause_error)
    assert _run_mode(dsn) == "RUN"


def test_main_order_and_pause_both_fail_prints_both(test_db, monkeypatch, capsys):
    dsn, seeded = _prep_env(test_db, monkeypatch)
    tool = _fail_second_place(monkeypatch, psycopg.OperationalError("boom"))

    def bad_pause(conn):
        raise psycopg.OperationalError("pause")
    monkeypatch.setattr(tool, "_pause", bad_pause)
    assert tool.main(["--account", str(seeded["account_id"]), "--items", "mentos:1", "--count", "2"]) == 1
    cap = capsys.readouterr()
    assert "DB 오류로 멈춤: boom" in cap.err and "넣은 주문 1건" in cap.err
    assert "작업 모드 정지 실패: pause" in cap.err
    assert "작업 모드 정지" not in cap.out and "prepare_test_orders: 작업 모드 정지\n" not in cap.err
    assert _run_mode(dsn) == "RUN"


def test_prepare_final_pause_failure_tags_pause_error(test_db, monkeypatch):
    from service_bridge.tools import prepare_test_orders as tool
    dsn, seeded = _prep_env(test_db, monkeypatch)

    def bad_pause(conn):
        raise psycopg.OperationalError("pause")
    monkeypatch.setattr(tool, "_pause", bad_pause)
    with _conn(dsn) as c, pytest.raises(psycopg.OperationalError, match="pause") as ei:
        tool.prepare(c, seeded["account_id"], _items(c), 1)
    assert ei.value.placed == 1 and ei.value.pause_outcome == "FAILED" and ei.value.pause_error is ei.value


def test_prepare_keep_run_does_not_pause(test_db, monkeypatch):
    from service_bridge.tools import prepare_test_orders as tool
    dsn, seeded = _prep_env(test_db, monkeypatch)
    with _conn(dsn) as c:
        res = tool.prepare(c, seeded["account_id"], _items(c), 2, keep_run=True)
    assert len(res) == 2 and _order_count(dsn) == 2
    assert _run_mode(dsn) == "RUN"


def test_main_unknown_product_does_not_pause(test_db, monkeypatch, capsys):
    from service_bridge.tools import prepare_test_orders
    dsn, seeded = _prep_env(test_db, monkeypatch)
    assert prepare_test_orders.main(["--account", str(seeded["account_id"]), "--items", "없는상품:1"]) == 1
    cap = capsys.readouterr()
    assert "작업 모드 정지" not in cap.out + cap.err
    assert _run_mode(dsn) == "RUN"


def test_main_keep_run_prints_state_kept(test_db, monkeypatch, capsys):
    from service_bridge.tools import prepare_test_orders
    dsn, seeded = _prep_env(test_db, monkeypatch)
    assert prepare_test_orders.main(
        ["--account", str(seeded["account_id"]), "--items", "mentos:1", "--keep-run"]) == 0
    out = capsys.readouterr().out
    assert "prepare_test_orders: 작업 상태 그대로(진행 중이면 바로 배정됨)" in out
    assert "작업 모드 정지" not in out
    assert _run_mode(dsn) == "RUN"


def test_parse_named_items_shape_errors():
    from service_bridge.tools.prepare_test_orders import parse_named_items
    assert parse_named_items("마이구미:2,참붕어빵:1") == [("마이구미", 2), ("참붕어빵", 1)]
    for bad in ("mentos", "mentos:0", "mentos:x", ":1", ""):
        with pytest.raises(ValueError):
            parse_named_items(bad)
