"""apply_hello (F-06, 설계 6.3) 시험: 실제 PostgreSQL 시험 DB."""
import logging

import pytest
from service_bridge.core import transitions
from service_bridge.core.hello import apply_hello
from service_bridge.core.reports import apply_report
from service_bridge.core.types import HelloIn, HelloOut, ReportIn, ReportOut
from test_reports import D, count, order_status, trip_of, trip_state


def rep(trip, epoch, n, status):
    return ReportIn(trip_id=trip, epoch=epoch, n=n, status=status, reason="", robot_id="pode1",
                    placed={}, missing={})


def test_epoch_starts_at_1_and_same_boot_id_keeps_it(pool):
    assert apply_hello(pool, HelloIn("fleet", "b1"), D()) == HelloOut(True, 1)
    assert apply_hello(pool, HelloIn("fleet", "b1"), D()) == HelloOut(True, 1)


def test_restart_holds_active_and_filters_old_epoch(pool, conn, seeded):
    assert apply_hello(pool, HelloIn("fleet", "b1"), D()) == HelloOut(True, 1)
    t1, t2, t3 = (trip_of(seeded, conn, {"mentos": 1}) for _ in range(3))
    for n, st in enumerate(["ASSIGNED", "FILLING", "TRANSPORTING"], 1):
        assert apply_report(pool, rep(t1, 1, n, st), D()).result == "APPLIED"
    assert apply_report(pool, rep(t3, 1, 1, "SHIPPED"), D()).result == "APPLIED"
    assert trip_state(conn, t1)[:3] == ("TRANSPORTING", 1, 3)
    before = {t: trip_state(conn, t) for t in (t2, t3)}

    assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)

    assert trip_state(conn, t1)[:3] == ("HELD", 2, 0)
    assert {t: trip_state(conn, t) for t in (t2, t3)} == before  # t2 RECEIVED, t3 SHIPPED 그대로
    assert conn.execute(
        "select from_status, to_status, reason, actor, robot_id from status_history "
        "where trip_id = %s order by history_id desc limit 1", (t1,)
    ).fetchone() == ("TRANSPORTING", "HELD", "FLEET_RESTART", "SYSTEM", "pode1")
    assert order_status(conn, t1) == "HELD"
    assert conn.execute(
        "select to_status from status_history where order_id = (select order_id from trip "
        "where trip_id = %s) and trip_id is null order by history_id desc limit 1", (t1,)
    ).fetchone() == ("HELD",)
    assert order_status(conn, t2) == "RECEIVED" and order_status(conn, t3) == "SHIPPED"

    assert apply_report(pool, rep(t1, 1, 9, "SHIPPED"), D()) == \
        ReportOut(True, "LATE_REPORT", "STALE_EPOCH")
    assert apply_report(pool, rep(t1, 2, 1, "ASSIGNED"), D()) == ReportOut(True, "APPLIED")
    assert trip_state(conn, t1)[:3] == ("ASSIGNED", 2, 1)


def test_restart_without_active_trips_only_bumps_epoch(pool, conn, seeded):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    t = trip_of(seeded, conn, {"mentos": 1})
    hist = count(conn, "status_history")
    assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)
    assert trip_state(conn, t)[:3] == ("RECEIVED", None, None)
    assert count(conn, "status_history") == hist


@pytest.mark.parametrize("hello, reason", [(HelloIn("central", "b1"), "UNKNOWN_NODE"),
                                           (HelloIn("fleet", ""), "INVALID_REQUEST")])
def test_bad_hello_rejected(pool, conn, hello, reason):  # Review Focus 4
    assert apply_hello(pool, hello, D()) == HelloOut(False, reason=reason)
    assert count(conn, "bridge_session") == 0


def test_order_that_turns_active_between_queries_is_locked_and_reverted(pool, conn, seeded,
                                                                        monkeypatch):
    """후보 주문을 잠그는 사이 다른 트랜잭션이 다른 주문의 건을 ASSIGNED로 커밋해도 되돌린다."""
    from service_bridge.core import hello as hello_mod

    apply_hello(pool, HelloIn("fleet", "b1"), D())
    t1, t2 = (trip_of(seeded, conn, {"mentos": 1}) for _ in range(2))
    assert apply_report(pool, rep(t1, 1, 1, "ASSIGNED"), D()).result == "APPLIED"
    real, fired = hello_mod._lock_orders, []

    def racing(c, ids):
        out = real(c, ids)
        if not fired:  # 첫 잠금 직후, 다른 트랜잭션이 t2를 진행 중으로 커밋
            fired.append(1)
            conn.execute("update trip set status = 'ASSIGNED' where trip_id = %s", (t2,))
        return out

    monkeypatch.setattr(hello_mod, "_lock_orders", racing)
    assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)
    assert fired
    for t in (t1, t2):
        assert trip_state(conn, t)[:3] == ("RECEIVED", 2, 0)
        assert order_status(conn, t) == "RECEIVED"


# ---- 재시작 처리를 상태별로 (C-01, F-14 ①) ----
def _park_pause(conn, trip):
    """로봇 없는 일시 중지(재배정 대기)로 만든다."""
    conn.execute("UPDATE trip SET status='FILLING_PAUSE', robot_id=NULL, report_epoch=1, "
                 "report_n=5 WHERE trip_id=%s", (trip,))


def _add_trip(conn, trip, seq=2):
    """trip이 속한 주문에 운반 건 하나를 더 넣고 trip_id를 돌려준다."""
    order_id = conn.execute("SELECT order_id FROM trip WHERE trip_id=%s", (trip,)).fetchone()[0]
    new = f"{order_id}-{seq}"
    conn.execute("INSERT INTO trip (trip_id, order_id, seq, status) VALUES (%s, %s, %s, "
                 "'RECEIVED')", (new, order_id, seq))
    return new


def _last_history(conn, trip):
    return conn.execute(
        "select from_status, to_status, reason, actor, robot_id from status_history "
        "where trip_id = %s order by history_id desc limit 1", (trip,)).fetchone()


@pytest.mark.parametrize("first", [True, False])  # 첫 세션 / 새 boot_id 두 경우
def test_restart_reverts_assigned_to_received(pool, conn, seeded, first):
    t = trip_of(seeded, conn, {"mentos": 1})
    if first:
        conn.execute("UPDATE trip SET status='ASSIGNED', robot_id='pode1' WHERE trip_id=%s", (t,))
        epoch = 1
        dispatches = count(conn, "trip_dispatch")
        assert apply_hello(pool, HelloIn("fleet", "b1"), D()) == HelloOut(True, 1)
    else:
        apply_hello(pool, HelloIn("fleet", "b1"), D())
        assert apply_report(pool, rep(t, 1, 1, "ASSIGNED"), D()).result == "APPLIED"
        epoch = 2
        dispatches = count(conn, "trip_dispatch")
        assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)
    assert trip_state(conn, t)[:3] == ("RECEIVED", epoch, 0)
    assert conn.execute("SELECT robot_id FROM trip WHERE trip_id=%s", (t,)).fetchone()[0] is None
    assert _last_history(conn, t) == ("ASSIGNED", "RECEIVED", "FLEET_RESTART", "SYSTEM", "pode1")
    assert order_status(conn, t) == "RECEIVED"
    assert count(conn, "trip_dispatch") == dispatches


def test_restart_keeps_parked_pause_untouched(pool, conn, seeded):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    t = trip_of(seeded, conn, {"mentos": 1})
    _park_pause(conn, t)
    hist = count(conn, "status_history")
    assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)
    assert trip_state(conn, t)[:3] == ("FILLING_PAUSE", 1, 5)
    assert conn.execute("SELECT robot_id FROM trip WHERE trip_id=%s", (t,)).fetchone()[0] is None
    assert count(conn, "status_history") == hist


@pytest.mark.parametrize("status", ["FILLING", "FILLING_PAUSE", "TRANSPORTING"])
def test_restart_holds_working_trips(pool, conn, seeded, status):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    t = trip_of(seeded, conn, {"mentos": 1})
    conn.execute("UPDATE trip SET status=%s, robot_id='pode1', report_epoch=1, report_n=3 "
                 "WHERE trip_id=%s", (status, t))
    assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)
    assert trip_state(conn, t)[:3] == ("HELD", 2, 0)
    assert _last_history(conn, t) == (status, "HELD", "FLEET_RESTART", "SYSTEM", "pode1")


def test_restart_in_order_with_parked_pause_recomputes_with_both(pool, conn, seeded):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    a = trip_of(seeded, conn, {"mentos": 1})
    b = _add_trip(conn, a)
    conn.execute("UPDATE trip SET status='ASSIGNED', robot_id='pode1' WHERE trip_id=%s", (a,))
    _park_pause(conn, b)
    assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)
    assert trip_state(conn, a)[:3] == ("RECEIVED", 2, 0)
    assert trip_state(conn, b)[:3] == ("FILLING_PAUSE", 1, 5)
    assert order_status(conn, a) == transitions.order_summary(["RECEIVED", "FILLING_PAUSE"])


def test_restart_mixed_order_assigned_and_transporting(pool, conn, seeded):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    a = trip_of(seeded, conn, {"mentos": 1})
    b = _add_trip(conn, a)
    conn.execute("UPDATE trip SET status='ASSIGNED', robot_id='pode1' WHERE trip_id=%s", (a,))
    conn.execute("UPDATE trip SET status='TRANSPORTING', robot_id='pode2' WHERE trip_id=%s", (b,))
    apply_hello(pool, HelloIn("fleet", "b2"), D())
    assert trip_state(conn, a)[0] == "RECEIVED" and trip_state(conn, b)[0] == "HELD"
    assert order_status(conn, a) == transitions.order_summary(["RECEIVED", "HELD"])


def test_reverted_trip_old_epoch_final_report_is_stale(pool, conn, seeded):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    t = trip_of(seeded, conn, {"mentos": 1})
    assert apply_report(pool, rep(t, 1, 1, "ASSIGNED"), D()).result == "APPLIED"
    apply_hello(pool, HelloIn("fleet", "b2"), D())
    assert apply_report(pool, rep(t, 1, 9, "SHIPPED"), D()) == \
        ReportOut(True, "LATE_REPORT", "STALE_EPOCH")
    assert trip_state(conn, t)[:3] == ("RECEIVED", 2, 0)


def test_reverted_trip_can_be_assigned_again_in_new_epoch(pool, conn, seeded):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    t = trip_of(seeded, conn, {"mentos": 1})
    assert apply_report(pool, rep(t, 1, 1, "ASSIGNED"), D()).result == "APPLIED"
    apply_hello(pool, HelloIn("fleet", "b2"), D())
    again = ReportIn(trip_id=t, epoch=2, n=1, status="ASSIGNED", reason="", robot_id="pode2",
                     placed={}, missing={})
    assert apply_report(pool, again, D()) == ReportOut(True, "APPLIED")
    assert trip_state(conn, t)[:3] == ("ASSIGNED", 2, 1)


def test_restart_logs_counts_by_kind(pool, conn, seeded, log_of):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    a, b, c = (trip_of(seeded, conn, {"mentos": 1}) for _ in range(3))
    conn.execute("UPDATE trip SET status='TRANSPORTING', robot_id='pode1' WHERE trip_id=%s", (a,))
    conn.execute("UPDATE trip SET status='ASSIGNED', robot_id='pode2' WHERE trip_id=%s", (b,))
    _park_pause(conn, c)
    with log_of("service_bridge.core.hello", logging.WARNING) as caplog:
        apply_hello(pool, HelloIn("fleet", "b2"), D())
    warns = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert sorted(warns) == sorted([
        "fleet 재시작: 진행 중 운반 건 1개를 보류 (epoch 2)",
        "fleet 재시작: 배정됨 운반 건 1개를 접수됨으로 되돌림 (epoch 2)",
        "fleet 재시작: 재배정 대기 운반 건 (전체) 1개는 그대로 (epoch 2)"])
    with log_of("service_bridge.core.hello", logging.WARNING) as caplog:
        caplog.clear()
        apply_hello(pool, HelloIn("fleet", "b3"), D())  # 보류 · 접수됨은 대상이 아니고 대기만 남음
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING] == [
        "fleet 재시작: 재배정 대기 운반 건 (전체) 1개는 그대로 (epoch 3)"]


def test_restart_without_trips_logs_no_warning(pool, conn, seeded, log_of):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    trip_of(seeded, conn, {"mentos": 1})
    with log_of("service_bridge.core.hello", logging.WARNING) as caplog:
        apply_hello(pool, HelloIn("fleet", "b2"), D())
    assert [r for r in caplog.records if r.levelno == logging.WARNING] == []


def test_hello_logs_one_info_line_per_hello(pool, log_of):  # R-10
    import logging
    with log_of("service_bridge.core.hello", logging.INFO) as caplog:
        apply_hello(pool, HelloIn("fleet", "b1"), D())
        apply_hello(pool, HelloIn("fleet", "b1"), D())
        apply_hello(pool, HelloIn("fleet", "b2"), D())
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Hello 받음")]
    assert len(lines) == 3
    assert "boot_id=b1 -> 첫 세션, epoch 1" in lines[0]
    assert "boot_id=b1 -> 같은 boot_id 다시 보냄, epoch 1" in lines[1]
    assert "boot_id=b2 -> 새 세션" in lines[2] and lines[2].endswith("epoch 2")


# ---- 브리지 기본 실행의 로그 설정 (C-08 Codex 검토, C-3) ----
@pytest.fixture
def clean_bridge_logger():
    import logging
    lg = logging.getLogger("service_bridge")
    saved = (list(lg.handlers), lg.level, lg.propagate)
    lg.handlers[:] = []
    lg.setLevel(logging.NOTSET)
    yield lg
    lg.handlers[:], lg.level, lg.propagate = saved[0], saved[1], saved[2]


def test_main_logging_emits_hello_info_without_raising_level(pool, clean_bridge_logger,
                                                              monkeypatch, tmp_path):
    import io
    import logging

    import uvicorn
    from fastapi import FastAPI
    from service_bridge.logging_setup import setup_logging
    # 시험 환경(launch 플러그인)은 로거를 propagate=False로 만든다. 실제 브리지 프로세스에서는
    # 켜져 있으므로 그 상태로 맞춰 둔다
    monkeypatch.setattr(logging.getLogger("service_bridge.core.hello"), "propagate", True)
    monkeypatch.setattr(logging.getLogger(), "level", logging.WARNING)  # 기본 실행의 루트 수준
    setup_logging(str(tmp_path))
    # 운영과 같은 uvicorn 설정(로그 설정을 건드리지 않음)을 만들어도 그대로여야 한다
    uvicorn.Config(FastAPI(), log_config=None, access_log=False)
    setup_logging(str(tmp_path))  # 두 번 불러도 브리지 핸들러는 하나씩
    # pytest 로그 잡기 핸들러(LogCaptureHandler)도 붙을 수 있어 브리지가 단 것만 센다
    ours = [h for h in clean_bridge_logger.handlers if getattr(h, "_bridge_handler", False)]
    files = [h for h in clean_bridge_logger.handlers if getattr(h, "_bridge_file_handler", False)]
    assert len(ours) == 1 and len(files) == 1
    assert clean_bridge_logger.propagate is False
    buf = io.StringIO()
    ours[0].setStream(buf)
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    files[0].flush()
    out = buf.getvalue()
    assert "Hello 받음: fleet boot_id=b1" in out and "[INFO]" in out
    text = (tmp_path / "bridge.log").read_text()
    assert "Hello 받음: fleet boot_id=b1" in text and "[INFO]" in text


# ---- 옛 세대 보류 알림 (C-01 ④) ----
def _trip_events(conn, trip):
    return [d for (d,) in conn.execute(
        "SELECT data FROM ws_event WHERE type = 'trip_changed' AND data->>'trip_id' = %s "
        "ORDER BY seq", (trip,)).fetchall()]


def test_restart_announces_older_holds_as_revived(pool, conn, seeded):
    assert apply_hello(pool, HelloIn("fleet", "b1"), D()) == HelloOut(True, 1)
    t = trip_of(seeded, conn, {"mentos": 1})
    order_id = conn.execute("SELECT order_id FROM trip WHERE trip_id=%s", (t,)).fetchone()[0]
    conn.execute("UPDATE trip SET status='HELD', robot_id='pode1', report_epoch=1, report_n=3 "
                 "WHERE trip_id=%s", (t,))
    conn.execute(
        "INSERT INTO status_history (order_id, trip_id, from_status, to_status, reason, "
        "robot_id, actor) VALUES (%s, %s, 'FILLING', 'HELD', 'ARM_FAULT', 'pode1', 'SYSTEM')",
        (order_id, t))
    before = len(_trip_events(conn, t))

    assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)

    events = _trip_events(conn, t)
    assert len(events) == before + 1
    assert events[-1]["revived"] is True
    assert events[-1]["held_from"] == "FILLING"
    assert events[-1]["hold_reason"] == "ARM_FAULT"


def test_restart_does_not_announce_twice_the_trips_it_holds(pool, conn, seeded):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    t = trip_of(seeded, conn, {"mentos": 1})
    conn.execute("UPDATE trip SET status='TRANSPORTING', robot_id='pode1', report_epoch=1, "
                 "report_n=2 WHERE trip_id=%s", (t,))
    before = len(_trip_events(conn, t))

    apply_hello(pool, HelloIn("fleet", "b2"), D())

    events = _trip_events(conn, t)
    assert len(events) == before + 1  # 이 Hello가 보류한 건은 트리거 사건 하나뿐
    assert events[-1]["revived"] is True


def test_same_boot_id_hello_announces_nothing(pool, conn, seeded):
    apply_hello(pool, HelloIn("fleet", "b1"), D())
    t = trip_of(seeded, conn, {"mentos": 1})
    conn.execute("UPDATE trip SET status='HELD', robot_id='pode1', report_epoch=1, report_n=3 "
                 "WHERE trip_id=%s", (t,))
    # 새 boot_id Hello로 epoch 2를 만들면 옛 세대(1) 보류가 한 번 알려진다
    assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)
    before = count(conn, "ws_event")
    # 같은 boot_id Hello는 epoch가 그대로(2)이고, 옛 세대 보류(1 < 2)가 남아 있어도 아무것도 알리지 않는다
    assert apply_hello(pool, HelloIn("fleet", "b2"), D()) == HelloOut(True, 2)
    assert count(conn, "ws_event") == before
