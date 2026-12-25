"""작업대 팔 [복구] (TT-124 설계 5-6 K-1 · K-2) 시험: 실제 PostgreSQL 시험 DB.

- ARM_RESTARTED는 WARN · 작업대 팔일 때만 관리자 알림
- resume_arm은 그 알림이 지금 담는 중인 작업대 운반 건의 담기 시작 뒤에 열려 있을 때만 접수
- 받아들여지면 그 전에 열린 기다림 알림을 닫음
"""
import time
import uuid

import pytest
import yaml
from conftest import REPO
from service_bridge.core import intake
from service_bridge.core.admin_commands import COMMANDS, AdminCommandIn, place_command
from service_bridge.core.commands import apply_command
from service_bridge.core.fleet_events import apply_event
from service_bridge.core.types import (
    CommandIn,
    CommandOut,
    FleetEventIn,
    FleetEventOut,
    OrderLine,
    OrderRequest,
)

K1 = str(uuid.uuid4())


def D() -> float:
    return time.monotonic() + 2.5


@pytest.fixture
def admin(seeded):
    return seeded["accounts"]["admin"]


def filling_trip(conn, seeded, robot="pode3", started="now() - interval '5 minutes'"):
    """담는 중 운반 건과 FILLING 이력 한 줄(담기 시작 시각 started)."""
    ok = intake.place_order(
        conn, OrderRequest(seeded["account_id"], (OrderLine(seeded["products"]["mentos"], 1),)),
        str(uuid.uuid4()))
    trip_id = ok.trip_ids[0]
    conn.execute("UPDATE trip SET status='FILLING', robot_id=%s WHERE trip_id=%s", (robot, trip_id))
    conn.execute(
        "INSERT INTO status_history (order_id, trip_id, from_status, to_status, robot_id, actor, created_at) "
        f"VALUES (%s, %s, 'ASSIGNED', 'FILLING', %s, 'SYSTEM', {started})", (ok.order_id, trip_id, robot))
    return trip_id


def wait_alert(conn, robot="arm_left", event_id="E-1", level="WARN", when="now() - interval '1 minute'"):
    conn.execute(
        "INSERT INTO alert (level, code, event_id, source, robot_id, message, created_at) "
        f"VALUES (%s, 'ARM_RESTARTED', %s, 'fleet', %s, 'm', {when})", (level, event_id, robot))


def alert_status(conn):
    return conn.execute("SELECT event_id, status FROM alert WHERE code='ARM_RESTARTED' "
                        "ORDER BY event_id").fetchall()


def ev(level="WARN", robot_id="arm_left"):
    return FleetEventIn(event_id="E-9", level=level, source="fleet", code="ARM_RESTARTED", robot_id=robot_id,
                        trip_id="", detail="arm_left restarted during workcell goal 14, placed {}: waits for [복구]",
                        stamp="2026-12-24T10:49:46+00:00")


# ---- 알림 (K-1) ----
def test_warn_from_a_workcell_arm_is_an_alert(pool, conn, seeded):
    assert apply_event(pool, ev(), D()) == FleetEventOut(True, "APPLIED")
    assert alert_status(conn) == [("E-9", "OPEN")]


@pytest.mark.parametrize("level, robot", [("ERROR", "arm_left"), ("WARN", "arm_ship")])
def test_other_restarts_are_not_alerts(pool, conn, seeded, level, robot):
    """쥔 채 재시작(ERROR, 보류)과 출고 팔(수동 출고는 그대로)은 [복구] 대상이 아니라 로그만."""
    assert apply_event(pool, ev(level, robot), D()) == FleetEventOut(True, "SKIPPED")
    assert alert_status(conn) == []


# ---- 접수 조건 (K-2) ----
def test_resume_arm_registered():
    spec = COMMANDS["resume_arm"]
    assert (spec.srv, spec.target_field, spec.actions) == ("RobotCommand", "robot_id", ("RESUME_ARM",))
    assert spec.targets == frozenset({"arm_left", "arm_right"})
    services = {s["key"]: s for s in yaml.safe_load(
        (REPO / "interfaces/fleet_interfaces/contract.yaml").read_text())["services"]}
    assert services["resume_arm"]["type"] == "fleet_interfaces/srv/RobotCommand"


@pytest.mark.parametrize("target", ["arm_left", "arm_right"])
def test_placed_while_the_fill_waits(conn, seeded, admin, target):
    """fleet은 두 팔 어느 이름으로도 같은 작업대로 보므로, 알림이 다른 팔이어도 받는다."""
    filling_trip(conn, seeded)
    wait_alert(conn)
    v = place_command(conn, AdminCommandIn("resume_arm", K1, admin, target))
    assert (v.command, v.target, v.result) == ("resume_arm", target, "SENT")
    assert conn.execute("SELECT action FROM admin_action WHERE request_id=%s", (K1,)).fetchone() == ("RESUME_ARM",)


def _refused(conn, admin):
    err = place_command(conn, AdminCommandIn("resume_arm", K1, admin, "arm_left"))
    assert (err.status, err.code, err.message) == (409, "ORDER_STATE", "[복구]를 기다리는 담기가 없음")
    assert conn.execute("SELECT count(*) FROM admin_action").fetchone()[0] == 0


def test_refused_without_a_waiting_alert(conn, seeded, admin):
    """일시 정지만(알림 없음)은 L-01 · 12-24 취소라 받지 않는다."""
    filling_trip(conn, seeded)
    _refused(conn, admin)


def test_refused_when_no_workcell_trip_is_filling(conn, seeded, admin):
    wait_alert(conn)
    _refused(conn, admin)


def test_refused_for_an_alert_from_an_earlier_fill(conn, seeded, admin):
    """알림이 지금 담기 시작보다 먼저 열렸으면 지난 담기 것(터미널로 풀어 닫히지 않음 등)."""
    filling_trip(conn, seeded, started="now() - interval '1 minute'")
    wait_alert(conn, when="now() - interval '5 minutes'")
    _refused(conn, admin)


def test_refused_for_an_rl_trip(conn, seeded, admin):
    """출고 팔(RL) 운반 건은 작업대 담기가 아니다."""
    filling_trip(conn, seeded, robot="arm_ship")
    wait_alert(conn)
    _refused(conn, admin)


def test_refused_for_an_error_alert(conn, seeded, admin):
    filling_trip(conn, seeded)
    wait_alert(conn, level="ERROR")
    _refused(conn, admin)


def test_pode_is_not_a_target(conn, seeded, admin):
    err = place_command(conn, AdminCommandIn("resume_arm", K1, admin, "arm_ship"))
    assert (err.status, err.code, err.message) == (404, "UNKNOWN_ROBOT", "작업대 팔 이름이 아님")


def test_replay_answers_even_after_the_wait_ended(conn, seeded, admin):
    """같은 키로 다시 오면 조건을 다시 보지 않고 처음 답(멱등)."""
    filling_trip(conn, seeded)
    wait_alert(conn)
    first = place_command(conn, AdminCommandIn("resume_arm", K1, admin, "arm_left"))
    conn.execute("UPDATE alert SET status='RESOLVED'")
    second = place_command(conn, AdminCommandIn("resume_arm", K1, admin, "arm_left"))
    assert second.body() == first.body() and second.replayed is True


# ---- 받아들임 뒤 알림 닫기 ----
def _row(conn, seeded):
    conn.execute(
        "INSERT INTO admin_action (account_id, action, robot_id, request_id, result) "
        "VALUES (%s, 'RESUME_ARM', 'arm_left', 'R-1', 'SENT')", (seeded["account_id"],))


def _rep(result):
    return CommandIn(request_id="R-1", command="resume_arm", target="arm_left", result=result, reason="", detail="")


def test_accepted_closes_the_waiting_alerts_before_it(pool, conn, seeded):
    wait_alert(conn, "arm_left", "E-1")
    wait_alert(conn, "arm_right", "E-2")
    _row(conn, seeded)
    wait_alert(conn, "arm_left", "E-3", when="now() + interval '1 minute'")   # 명령 뒤 새 재시작
    assert apply_command(pool, _rep("ACCEPTED"), D()) == CommandOut(True, "APPLIED")
    assert alert_status(conn) == [("E-1", "RESOLVED"), ("E-2", "RESOLVED"), ("E-3", "OPEN")]


@pytest.mark.parametrize("result", ["REJECTED", "TIMEOUT", "UNCONFIRMED"])
def test_not_accepted_keeps_the_alert(pool, conn, seeded, result):
    # 다시 누를 수 있게 남김. A가 이미 돌았는데 set_pause가 거절 · 시간 초과면 남는 틈(설계 5-6)
    wait_alert(conn)
    _row(conn, seeded)
    apply_command(pool, _rep(result), D())
    assert alert_status(conn) == [("E-1", "OPEN")]


def test_accepted_after_unconfirmed_closes(pool, conn, seeded):
    wait_alert(conn)
    _row(conn, seeded)
    apply_command(pool, _rep("UNCONFIRMED"), D())
    assert apply_command(pool, _rep("ACCEPTED"), D()) == CommandOut(True, "APPLIED")
    assert alert_status(conn) == [("E-1", "RESOLVED")]


def _terminal_rep(result, target="arm_left"):
    # 터미널 resume_arm: 브리지에 admin_action 행이 없음
    return CommandIn(request_id="T-1", command="resume_arm", target=target, result=result, reason="", detail="")


@pytest.mark.parametrize("target", ["arm_left", "workcell"])
def test_rowless_accepted_closes_the_waiting_alerts(pool, conn, seeded, target):
    # 사용자 12-25 (나): 남은 알림이 같은 담기 중 일시정지에 [복구]를 다시 열지 않게. 서버 이름 workcell로 불러도
    wait_alert(conn, "arm_left", "E-1")
    wait_alert(conn, "arm_right", "E-2")
    assert apply_command(pool, _terminal_rep("ACCEPTED", target), D()) == CommandOut(True, "LATE", "NOT_FOUND")
    assert alert_status(conn) == [("E-1", "RESOLVED"), ("E-2", "RESOLVED")]


@pytest.mark.parametrize("result,target", [("REJECTED", "arm_left"), ("ACCEPTED", "pode3")])
def test_rowless_rejected_or_other_target_keeps_the_alert(pool, conn, seeded, result, target):
    wait_alert(conn, "arm_left", "E-1")
    apply_command(pool, _terminal_rep(result, target), D())
    assert alert_status(conn) == [("E-1", "OPEN")]
