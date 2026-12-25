"""apply_event (ReportEvent 수신, C-09a) 시험: 실제 PostgreSQL 시험 DB."""
import time

import pytest
from service_bridge.core.db import make_pool
from service_bridge.core.fleet_events import ALERT_CODES, apply_event
from service_bridge.core.types import FleetEventIn, FleetEventOut
from service_bridge.tools.trips import insert_trip


def D() -> float:
    return time.monotonic() + 2.5


def ev(code="SWAP_FAILED", event_id="E-1", level="ERROR", trip_id="", detail="arm_ship: GRIPPER",
       **kw):
    base = dict(event_id=event_id, level=level, source="pode1", code=code, robot_id="pode1",
                trip_id=trip_id, detail=detail, stamp="2026-12-10T01:02:03+00:00")
    base.update(kw)
    return FleetEventIn(**base)


def alerts(conn):
    return conn.execute(
        "select level, code, event_id, source, robot_id, order_id, trip_id, message, detail "
        "from alert order by alert_id").fetchall()


def raised(conn):
    return conn.execute(
        "select data from ws_event where type='alert_raised' order by seq").fetchall()


def test_alert_code_becomes_an_alert_row_and_a_ws_event(pool, conn, seeded):
    """허용 목록 코드는 알림 줄 하나와 WS alert_raised 하나가 된다."""
    assert apply_event(pool, ev(), D()) == FleetEventOut(True, "APPLIED")
    [row] = alerts(conn)
    assert row[:7] == ("ERROR", "SWAP_FAILED", "E-1", "pode1", "pode1", None, None)
    assert row[7] == "arm_ship: GRIPPER"
    assert row[8] == {"text": "arm_ship: GRIPPER", "stamp": "2026-12-10T01:02:03+00:00"}
    [(data,)] = raised(conn)
    assert data["code"] == "SWAP_FAILED" and data["robot_id"] == "pode1"


def test_same_event_id_makes_one_alert(pool, conn, seeded):
    """다시 보낸 사건(같은 event_id)은 알림을 더 만들지 않고 accepted=true."""
    apply_event(pool, ev(), D())
    assert apply_event(pool, ev(), D()) == FleetEventOut(True, "DUPLICATE")
    assert len(alerts(conn)) == 1


def test_other_codes_are_accepted_without_an_alert(pool, conn, seeded, log_of):
    """허용 목록 밖 코드(예: GOAL_RETRY)는 알림 없이 받고 로그에만 남긴다."""
    with log_of("service_bridge.core.fleet_events", 20) as cap:
        out = apply_event(pool, ev("GOAL_RETRY", level="WARN"), D())
    assert out == FleetEventOut(True, "SKIPPED")
    assert alerts(conn) == []
    assert "GOAL_RETRY" in cap.text


def test_info_level_is_skipped(pool, conn, seeded):
    assert apply_event(pool, ev(level="INFO"), D()) == FleetEventOut(True, "SKIPPED")
    assert alerts(conn) == []


def test_mode_switched_is_received_without_an_alert(pool, conn, seeded, log_of):
    """fleet이 ReportEvent로 보내는 MODE_SWITCHED(INFO)는 받기만 한다(알림 아님, 모드 전환 끝 판정은 C-15 나머지)."""
    with log_of("service_bridge.core.fleet_events", 20) as cap:
        out = apply_event(pool, ev("MODE_SWITCHED", level="INFO", source="fleet_manager", robot_id="",
                                   detail="mode=TEST epoch=2 open_trips=0 offline="), D())
    assert out == FleetEventOut(True, "SKIPPED")
    assert alerts(conn) == []
    assert "MODE_SWITCHED" in cap.text and "epoch=2" in cap.text


def test_known_trip_links_the_order(pool, conn, seeded):
    order_id, trip_id = insert_trip(conn, seeded["account_id"], {"mentos": 1})
    apply_event(pool, ev(trip_id=trip_id), D())
    [row] = alerts(conn)
    assert (row[5], row[6]) == (order_id, trip_id)


def test_unknown_trip_is_kept_in_detail_only(pool, conn, seeded):
    """trip 표에 없는 trip_id는 FK 때문에 비우고 detail에 남긴다."""
    assert apply_event(pool, ev(trip_id="T-NOPE"), D()) == FleetEventOut(True, "APPLIED")
    [row] = alerts(conn)
    assert (row[5], row[6]) == (None, None)
    assert row[8]["fleet_trip_id"] == "T-NOPE"


def test_json_detail_is_stored_as_is(pool, conn, seeded):
    """RECOGNITION_SHORT처럼 detail이 JSON 객체면 그대로 jsonb에 넣는다 (U-13)."""
    detail = '{"need": {"A": 2}, "order_id": "T-1", "short": {"A": 1}}'
    apply_event(pool, ev("RECOGNITION_SHORT", level="WARN", detail=detail), D())
    [row] = alerts(conn)
    assert row[8] == {"need": {"A": 2}, "order_id": "T-1", "short": {"A": 1},
                      "stamp": "2026-12-10T01:02:03+00:00"}
    assert row[7] == "필요 A=2, 모자람 A=1"


def test_empty_event_id_still_raises_one_alert(pool, conn, seeded):
    """event_id가 없으면 중복을 가릴 수 없지만 알림은 띄운다 (event_id NULL)."""
    assert apply_event(pool, ev(event_id=""), D()) == FleetEventOut(True, "APPLIED")
    [row] = alerts(conn)
    assert row[2] is None


def test_empty_detail_uses_the_code_as_message(pool, conn, seeded):
    apply_event(pool, ev(detail=""), D())
    [row] = alerts(conn)
    assert row[7] == "SWAP_FAILED"


@pytest.mark.parametrize("code", sorted(ALERT_CODES))
def test_every_alert_code_is_raised(pool, conn, seeded, code):
    # ARM_RESTARTED는 작업대 팔만 알림(core/resume_arm.py)
    robot = "arm_left" if code == "ARM_RESTARTED" else "pode1"
    assert apply_event(pool, ev(code, level="WARN", robot_id=robot), D()).result == "APPLIED"


def test_db_error_is_not_accepted():
    """닿지 않는 DB면 accepted=false, DB_ERROR (fleet이 같은 event_id로 다시 보낸다)."""
    p = make_pool("postgresql://postgres:x@localhost:55999/none", open=True)
    try:
        assert apply_event(p, ev(), D()) == FleetEventOut(False, reason="DB_ERROR")
    finally:
        p.close()


def test_odd_json_detail_is_still_accepted(pool, conn, seeded):
    """need가 객체가 아니어도 예외 없이 알림을 띄우고 accepted=true (끝없는 재전송 막기, Codex 3)."""
    detail = '{"need": [2], "short": {}}'
    out = apply_event(pool, ev("RECOGNITION_SHORT", level="WARN", detail=detail), D())
    assert out == FleetEventOut(True, "APPLIED")
    [row] = alerts(conn)
    assert row[7] == detail


def test_json_detail_with_leading_space_is_parsed(pool, conn, seeded):
    detail = '  {"need": {"A": 1}, "short": {"A": 1}}'
    apply_event(pool, ev("RECOGNITION_SHORT", level="WARN", detail=detail), D())
    [row] = alerts(conn)
    assert row[8]["need"] == {"A": 1} and row[7] == "필요 A=1, 모자람 A=1"


# ---- 모드 전환 ⑥ fleet 완료 신호 읽기 (7회차 C-15 TM-03, 설계 3-3 (다)) ----
def test_mode_switched_detail_parsed():
    from service_bridge.core.fleet_events import mode_switched_of
    ok = ev("MODE_SWITCHED", level="INFO", detail="mode=TEST epoch=5 open_trips=3 offline=pode2")
    assert mode_switched_of(ok) == ("TEST", 5)
    empty_offline = ev("MODE_SWITCHED", level="INFO", detail="mode=NORMAL epoch=12 open_trips=0 offline=")
    assert mode_switched_of(empty_offline) == ("NORMAL", 12)
    for bad in ("", "mode=TEST", "epoch=5 open_trips=0", "mode=TEST epoch=x open_trips=0 offline=",
                "mode= epoch=5", "mode=TEST epoch=5 garbage", "{\"mode\": \"TEST\", \"epoch\": 5}"):
        assert mode_switched_of(ev("MODE_SWITCHED", level="INFO", detail=bad)) is None, bad
    other = ev("MODE_SWITCH_INCOMPLETE", level="WARN", detail="mode=TEST epoch=5")
    assert mode_switched_of(other) is None
