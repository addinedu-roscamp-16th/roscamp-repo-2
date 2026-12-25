"""apply_command (ReportCommand 수신, 설계 4장) 시험: 실제 PostgreSQL 시험 DB."""
import time

import pytest
from service_bridge.core.commands import apply_command
from service_bridge.core.db import make_pool
from service_bridge.core.types import CommandIn, CommandOut


def D() -> float:
    return time.monotonic() + 2.5


def cmd(result, request_id="R-1", reason="", **kw):
    base = dict(request_id=request_id, command="set_lock", target="pode1",
                result=result, reason=reason, detail="")
    base.update(kw)
    return CommandIn(**base)


@pytest.fixture
def row(conn, seeded):
    """접수 응답까지 끝나 final_result가 아직 NULL인 관리 명령 행."""
    def make(result_detail=None):
        conn.execute(
            "INSERT INTO admin_action (account_id, action, robot_id, request_id, result, "
            "result_detail) VALUES (%s, 'LOCK_RELEASE', 'pode1', 'R-1', 'SENT', %s)",
            (seeded["account_id"], result_detail))
    return make


def final_of(conn, rid="R-1"):
    return conn.execute(
        "select final_result, result_detail from admin_action where request_id=%s",
        (rid,)).fetchone()


def n_events(conn):
    return conn.execute("select count(*) from ws_event where type='command_result'").fetchone()[0]


def alerts(conn):
    return conn.execute(
        "select event_id, robot_id, detail->>'late_reason' from alert "
        "where code='LATE_COMMAND_RESULT'").fetchall()


def test_first_result_is_written_with_its_event(pool, conn, row):
    """처음 온 끝 상태 결과가 final_result에 쓰이고 사건 data가 여섯 칸 그대로 나간다."""
    row()
    assert apply_command(pool, cmd("ACCEPTED", detail="ok"), D()) == CommandOut(True, "APPLIED")
    assert final_of(conn) == ("ACCEPTED", None)
    data = conn.execute("select data from ws_event where type='command_result'").fetchall()
    assert [d[0] for d in data] == [{"request_id": "R-1", "command": "set_lock",
                                     "target": "pode1", "result": "ACCEPTED", "reason": "",
                                     "detail": "ok"}]


def test_unconfirmed_then_final_is_written(pool, conn, row):
    """결과 모름(UNCONFIRMED) 뒤 온 끝 상태가 덮어쓰고 사유가 result_detail에 남는다."""
    row()
    assert apply_command(pool, cmd("UNCONFIRMED", reason="ROBOT_TIMEOUT"), D()) == \
        CommandOut(True, "APPLIED")
    assert apply_command(pool, cmd("REJECTED", reason="ROBOT_REJECTED"), D()) == \
        CommandOut(True, "APPLIED")
    assert final_of(conn) == ("REJECTED", "ROBOT_REJECTED")
    assert n_events(conn) == 2


def test_same_result_again_is_duplicate(pool, conn, row):
    """같은 결과 재전송은 사건도 알림도 만들지 않는다."""
    row()
    apply_command(pool, cmd("ACCEPTED"), D())
    assert apply_command(pool, cmd("ACCEPTED"), D()) == CommandOut(True, "DUPLICATE")
    assert n_events(conn) == 1
    assert alerts(conn) == []


def test_unconfirmed_twice_is_duplicate(pool, conn, row):
    """UNCONFIRMED 재전송(표 3번 줄)은 사건을 하나 더 만들지 않고 UNCONFIRMED로 남는다."""
    row()
    apply_command(pool, cmd("UNCONFIRMED", reason="ROBOT_TIMEOUT"), D())
    assert apply_command(pool, cmd("UNCONFIRMED", reason="ROBOT_TIMEOUT"), D()) == \
        CommandOut(True, "DUPLICATE")
    assert n_events(conn) == 1
    assert final_of(conn)[0] == "UNCONFIRMED"


def test_unconfirmed_after_final_is_duplicate(pool, conn, row):
    """끝 상태 뒤에 늦게 온 UNCONFIRMED가 끝 상태를 되돌리지 못한다."""
    row()
    apply_command(pool, cmd("TIMEOUT"), D())
    assert apply_command(pool, cmd("UNCONFIRMED"), D()) == CommandOut(True, "DUPLICATE")
    assert final_of(conn)[0] == "TIMEOUT"


def test_other_final_after_final_alerts_once(pool, conn, row):
    """이미 확정된 뒤 다른 끝 상태는 덮어쓰지 않고, 같은 보고가 다시 와도 알림은 하나."""
    row()
    apply_command(pool, cmd("ACCEPTED"), D())
    for _ in range(2):
        assert apply_command(pool, cmd("REJECTED"), D()) == \
            CommandOut(True, "LATE", "FINAL_ALREADY")
    assert final_of(conn)[0] == "ACCEPTED"
    assert alerts(conn) == [("LATECMD:R-1:REJECTED", "pode1", "FINAL_ALREADY")]
    assert n_events(conn) == 1


def test_unknown_request_id_alerts_once(pool, conn, row):
    """모르는 request_id는 반영하지 않고 알림 하나, 알림 robot_id는 보고의 target."""
    row()
    for _ in range(2):
        assert apply_command(pool, cmd("ACCEPTED", request_id="R-NONE", target="arm_left"),
                             D()) == CommandOut(True, "LATE", "NOT_FOUND")
    assert alerts(conn) == [("LATECMD:R-NONE:ACCEPTED", "arm_left", "NOT_FOUND")]
    assert n_events(conn) == 0


def test_empty_request_id_is_not_found(pool, conn, row):
    """빈 request_id가 request_id NULL인 행에 걸려 쓰이지 않는다."""
    row()
    conn.execute("update admin_action set request_id = NULL")
    assert apply_command(pool, cmd("ACCEPTED", request_id=""), D()) == \
        CommandOut(True, "LATE", "NOT_FOUND")
    assert conn.execute("select final_result from admin_action").fetchone()[0] is None
    assert n_events(conn) == 0


def test_result_outside_the_four_alerts(pool, conn, row):
    """네 값 밖의 result는 DB CHECK에 닿기 전에 걸러져 알림이 되고 행은 그대로다."""
    row()
    assert apply_command(pool, cmd("DONE"), D()) == CommandOut(True, "LATE", "INVALID_RESULT")
    assert final_of(conn)[0] is None
    assert alerts(conn)[0][2] == "INVALID_RESULT"
    assert n_events(conn) == 0


def test_empty_reason_keeps_result_detail(pool, conn, row):
    """끝 상태 보고의 빈 reason이 접수 응답 때 쓴 거절 사유를 지우지 않는다."""
    row("NOT_STOPPED")
    assert apply_command(pool, cmd("ACCEPTED", reason=""), D()) == CommandOut(True, "APPLIED")
    assert final_of(conn) == ("ACCEPTED", "NOT_STOPPED")


def test_timeout_raises_no_alert(pool, conn, row):
    """TIMEOUT 알림은 fleet 몫이라 브리지는 받아 적기만 한다."""
    row()
    assert apply_command(pool, cmd("TIMEOUT"), D()) == CommandOut(True, "APPLIED")
    assert alerts(conn) == []


def test_db_error_is_not_accepted():
    """닿지 않는 DB면 accepted=false, DB_ERROR (fleet이 다시 보낸다)."""
    p = make_pool("postgresql://postgres:x@localhost:55999/none", open=True)
    try:
        start = time.monotonic()
        assert apply_command(p, cmd("ACCEPTED"), D()) == CommandOut(False, reason="DB_ERROR")
        assert time.monotonic() - start < 2.5
    finally:
        p.close()


# ---- P-5: [수동 출고 완료] 받아들임이 그 Pode의 열린 SWAP_FAILED 알림을 닫는다 ----
@pytest.fixture
def ms_row(conn, seeded):
    conn.execute(
        "INSERT INTO admin_action (account_id, action, robot_id, request_id, result) "
        "VALUES (%s, 'MANUAL_SHIP', 'pode2', 'R-1', 'SENT')", (seeded["account_id"],))


def ms(result, request_id="R-1", target="pode2", reason=""):
    return cmd(result, request_id, reason, command="manual_ship", target=target)


def swap_alert(conn, robot, event_id, after=False):
    """교환 실패 알림. 보통은 [수동 출고 완료] 명령보다 먼저 열린 것(1분 앞), after면 지금 시각."""
    when = "now()" if after else "now() - interval '1 minute'"
    conn.execute(
        "INSERT INTO alert (level, code, event_id, source, robot_id, message, created_at) "
        f"VALUES ('ERROR', 'SWAP_FAILED', %s, 'fleet', %s, 'm', {when})", (event_id, robot))


def swap_status(conn, robot="pode2"):
    return conn.execute(
        "select event_id, status, resolved_by from alert "
        "where code='SWAP_FAILED' and robot_id=%s order by event_id", (robot,)).fetchall()


def test_manual_ship_accepted_closes_open_swap_failed(pool, conn, ms_row):
    swap_alert(conn, "pode2", "E-1")
    swap_alert(conn, "pode2", "E-2")
    assert apply_command(pool, ms("ACCEPTED"), D()) == CommandOut(True, "APPLIED")
    assert swap_status(conn) == [("E-1", "RESOLVED", None), ("E-2", "RESOLVED", None)]


def test_manual_ship_rejected_or_unconfirmed_keeps_open(pool, conn, ms_row):
    swap_alert(conn, "pode2", "E-1")
    apply_command(pool, ms("UNCONFIRMED", reason="ROBOT_TIMEOUT"), D())
    assert swap_status(conn) == [("E-1", "OPEN", None)]
    apply_command(pool, ms("REJECTED", reason="ROBOT_REJECTED"), D())
    assert swap_status(conn) == [("E-1", "OPEN", None)]


def test_unconfirmed_then_accepted_closes(pool, conn, ms_row):
    swap_alert(conn, "pode2", "E-1")
    apply_command(pool, ms("UNCONFIRMED", reason="ROBOT_TIMEOUT"), D())
    assert apply_command(pool, ms("ACCEPTED"), D()) == CommandOut(True, "APPLIED")
    assert swap_status(conn) == [("E-1", "RESOLVED", None)]


def test_late_accepted_keeps_alert_opened_after_the_command(pool, conn, ms_row):
    """검토 12-18 경미 1(설계 4-2): 결과 모름 뒤 그 Pode의 새 교환 실패가 열리고 늦은 ACCEPTED가 오면
    명령 전 알림만 닫고, 명령 뒤에 열린 새 실패는 열어 둔다."""
    swap_alert(conn, "pode2", "E-1")
    apply_command(pool, ms("UNCONFIRMED", reason="ROBOT_TIMEOUT"), D())
    swap_alert(conn, "pode2", "E-2", after=True)
    assert apply_command(pool, ms("ACCEPTED"), D()) == CommandOut(True, "APPLIED")
    assert swap_status(conn) == [("E-1", "RESOLVED", None), ("E-2", "OPEN", None)]


def test_duplicate_accepted_does_not_touch_later_alert(pool, conn, ms_row):
    apply_command(pool, ms("ACCEPTED"), D())
    swap_alert(conn, "pode2", "E-3", after=True)
    assert apply_command(pool, ms("ACCEPTED"), D()) == CommandOut(True, "DUPLICATE")
    assert swap_status(conn) == [("E-3", "OPEN", None)]


def test_other_robot_alert_stays_open(pool, conn, ms_row):
    swap_alert(conn, "pode1", "E-1")
    apply_command(pool, ms("ACCEPTED"), D())
    assert swap_status(conn, "pode1") == [("E-1", "OPEN", None)]


def test_other_command_accepted_keeps_swap_failed_open(pool, conn, row):
    row()
    swap_alert(conn, "pode1", "E-1")
    assert apply_command(pool, cmd("ACCEPTED"), D()) == CommandOut(True, "APPLIED")
    assert swap_status(conn, "pode1") == [("E-1", "OPEN", None)]


def test_manual_ship_close_emits_alert_resolved_event(pool, conn, ms_row):
    swap_alert(conn, "pode2", "E-1")
    swap_alert(conn, "pode2", "E-2")
    ids = sorted(r[0] for r in conn.execute(
        "select alert_id from alert where code='SWAP_FAILED' and robot_id='pode2'").fetchall())
    apply_command(pool, ms("ACCEPTED"), D())
    got = sorted(r[0] for r in conn.execute(
        "select (data->>'alert_id')::bigint from ws_event where type='alert_resolved'").fetchall())
    assert got == ids


def test_command_mismatch_does_not_close(pool, conn, row):
    row()   # 행 action은 LOCK_RELEASE (pode1)
    swap_alert(conn, "pode1", "E-1")
    apply_command(pool, ms("ACCEPTED", target="pode1"), D())
    assert swap_status(conn, "pode1") == [("E-1", "OPEN", None)]


def test_report_command_mismatch_does_not_close(pool, conn, ms_row):
    swap_alert(conn, "pode2", "E-1")
    apply_command(pool, cmd("ACCEPTED", target="pode2"), D())   # command=set_lock
    assert swap_status(conn) == [("E-1", "OPEN", None)]


def test_target_mismatch_does_not_close(pool, conn, ms_row):
    swap_alert(conn, "pode1", "E-1")
    swap_alert(conn, "pode2", "E-2")
    apply_command(pool, ms("ACCEPTED", target="pode1"), D())
    assert swap_status(conn, "pode1") == [("E-1", "OPEN", None)]
    assert swap_status(conn, "pode2") == [("E-2", "OPEN", None)]


def test_other_code_and_already_resolved_untouched(pool, conn, ms_row):
    swap_alert(conn, "pode2", "E-1")
    conn.execute("UPDATE alert SET status='RESOLVED', resolved_at='2026-01-01' "
                 "WHERE event_id='E-1'")
    conn.execute("INSERT INTO alert (level, code, event_id, source, robot_id, message) "
                 "VALUES ('ERROR','OTHER_CODE','E-9','fleet','pode2','m')")
    apply_command(pool, ms("ACCEPTED"), D())
    assert conn.execute("select to_char(resolved_at,'YYYY-MM-DD') from alert "
                        "where event_id='E-1'").fetchone()[0] == "2026-01-01"
    assert conn.execute("select status from alert where event_id='E-9'").fetchone()[0] == "OPEN"


# ---- N-2(12-25): [RL 바구니 준비] 받아들임이 출고 팔의 열린 ARM_ERROR(HOME 밖 멈춤) 알림을 닫는다 ----
@pytest.fixture
def rl_row(conn, seeded):
    conn.execute(
        "INSERT INTO admin_action (account_id, action, robot_id, request_id, result) "
        "VALUES (%s, 'RL_BASKET_READY', 'arm_ship', 'R-1', 'SENT')", (seeded["account_id"],))


def rl(result, request_id="R-1", target="arm_ship", reason=""):
    return cmd(result, request_id, reason, command="rl_basket_ready", target=target)


def arm_alert(conn, robot, event_id, after=False, code="ARM_ERROR"):
    """팔 알림. 보통은 [RL 바구니 준비] 명령보다 먼저 열린 것(1분 앞), after면 지금 시각."""
    when = "now()" if after else "now() - interval '1 minute'"
    conn.execute(
        "INSERT INTO alert (level, code, event_id, source, robot_id, message, created_at) "
        f"VALUES ('ERROR', %s, %s, 'fleet', %s, 'm', {when})", (code, event_id, robot))


def arm_status(conn, robot="arm_ship", code="ARM_ERROR"):
    return conn.execute(
        "select event_id, status, resolved_by from alert "
        "where code=%s and robot_id=%s order by event_id", (code, robot)).fetchall()


def test_rl_basket_ready_accepted_closes_open_arm_error(pool, conn, rl_row):
    arm_alert(conn, "arm_ship", "E-1")
    arm_alert(conn, "arm_ship", "E-2")
    assert apply_command(pool, rl("ACCEPTED"), D()) == CommandOut(True, "APPLIED")
    assert arm_status(conn) == [("E-1", "RESOLVED", None), ("E-2", "RESOLVED", None)]


def test_rl_basket_ready_rejected_or_unconfirmed_keeps_open(pool, conn, rl_row):
    arm_alert(conn, "arm_ship", "E-1")
    apply_command(pool, rl("UNCONFIRMED", reason="ROBOT_TIMEOUT"), D())
    assert arm_status(conn) == [("E-1", "OPEN", None)]
    apply_command(pool, rl("REJECTED", reason="ROBOT_REJECTED"), D())
    assert arm_status(conn) == [("E-1", "OPEN", None)]


def test_rl_basket_ready_keeps_arm_error_opened_after_the_command(pool, conn, rl_row):
    """명령 전 알림만 닫고, 명령 뒤에 열린 새 HOME 밖 멈춤은 열어 둔다(close_swap_failed와 같은 모양)."""
    arm_alert(conn, "arm_ship", "E-1")
    apply_command(pool, rl("UNCONFIRMED", reason="ROBOT_TIMEOUT"), D())
    arm_alert(conn, "arm_ship", "E-2", after=True)
    assert apply_command(pool, rl("ACCEPTED"), D()) == CommandOut(True, "APPLIED")
    assert arm_status(conn) == [("E-1", "RESOLVED", None), ("E-2", "OPEN", None)]


def test_rl_basket_ready_leaves_other_arms_and_codes(pool, conn, rl_row):
    arm_alert(conn, "arm_left", "E-1")
    arm_alert(conn, "arm_ship", "E-2", code="FILL_FAILED")
    apply_command(pool, rl("ACCEPTED"), D())
    assert arm_status(conn, "arm_left") == [("E-1", "OPEN", None)]
    assert arm_status(conn, code="FILL_FAILED") == [("E-2", "OPEN", None)]


def test_other_command_accepted_keeps_arm_error_open(pool, conn, ms_row):
    arm_alert(conn, "arm_ship", "E-1")
    apply_command(pool, ms("ACCEPTED"), D())
    assert arm_status(conn) == [("E-1", "OPEN", None)]
