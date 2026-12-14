"""관리 명령 접수 · 읽기 core (설계 4.1 · 4.2 ①)."""
import threading
import time
import uuid

import pytest
import yaml

from service_bridge.core import intake
from service_bridge.core.admin_commands import (
    ADMIN_ROLES, ARMS, BASKETS, COMMANDS, PODES, DETAIL_NO_ANSWER, DETAIL_NOT_SENT, DETAIL_RESTART,
    AdminCommandIn, AdminCommandView, SendItem, check_key, pending_sends, place_command,
    read_command, record_not_sent, record_reply, record_unconfirmed)
from service_bridge.core.commands import apply_command
from service_bridge.core.types import CommandIn, CommandOut, OrderLine, OrderRequest, PlaceError
from conftest import REPO, revived_hold

K1 = str(uuid.uuid4())

ROW = ("account_id, action, trip_id, order_id, robot_id, result, final_result, payload")


def make_trip(conn, seeded, robot="pode2"):
    ok = intake.place_order(
        conn, OrderRequest(seeded["account_id"], (OrderLine(seeded["products"]["mentos"], 1),)),
        str(uuid.uuid4()))
    trip_id = ok.trip_ids[0]
    conn.execute("UPDATE trip SET status='HELD', robot_id=%s WHERE trip_id=%s", (robot, trip_id))
    return ok.order_id, trip_id


@pytest.fixture
def admin(seeded):
    return seeded["accounts"]["admin"]


@pytest.fixture
def held(conn, seeded):
    order_id, trip_id = make_trip(conn, seeded)

    class H:
        pass
    h = H()
    h.order_id, h.trip_id = order_id, trip_id
    return h


def rows(conn, key=None):
    sql = f"SELECT {ROW} FROM admin_action"
    if key:
        return conn.execute(sql + " WHERE request_id = %s", (key,)).fetchall()
    return conn.execute(sql).fetchall()


def n_events(conn):
    return conn.execute("SELECT count(*) FROM ws_event WHERE type = 'command_result'").fetchone()[0]


def test_check_key():
    assert check_key(None).status == 400 and check_key("").code == "BAD_REQUEST"
    assert check_key("abc").code == "BAD_REQUEST"
    assert check_key(str(uuid.uuid4())) is None


def test_place_writes_one_sent_row(conn, seeded, admin, held):
    v = place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id))
    assert v.body() == {"request_id": K1, "command": "force_partial", "target": held.trip_id,
                        "result": "SENT", "reason": "", "final_result": None}
    assert v.replayed is False
    assert rows(conn) == [(admin, "FORCE_PARTIAL", held.trip_id, held.order_id, "pode2",
                           "SENT", None, {"via": "button", "confirm": None})]
    assert n_events(conn) == 0


def test_script_via_and_confirm_are_kept(conn, seeded, admin, held):
    place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id,
                                       via="script", confirm={"checked": True}))
    assert rows(conn, K1)[0][7] == {"via": "script", "confirm": {"checked": True}}


def test_same_key_same_body_replays_without_writing(conn, seeded, admin, held):
    first = place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id))
    second = place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id,
                                                via="script"))
    assert second.body() == first.body() and second.replayed is True
    assert len(rows(conn)) == 1


@pytest.mark.parametrize("change", ["target", "account", "command"])
def test_same_key_other_body_is_409(conn, seeded, admin, held, change):
    place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id))
    if change == "target":
        other = AdminCommandIn("force_partial", K1, admin, make_trip(conn, seeded)[1])
    elif change == "account":
        other_admin = conn.execute(
            "INSERT INTO account (login_id, password_hash, role, name) "
            "VALUES ('admin2', 'x', 'ADMIN', 'admin2') RETURNING account_id").fetchone()[0]
        other = AdminCommandIn("force_partial", K1, other_admin, held.trip_id)
    else:
        other = AdminCommandIn("fault_resolved", K1, admin, "arm_left")
    err = place_command(conn, other)
    assert isinstance(err, PlaceError) and err.status == 409 and err.code == "IDEMPOTENCY_CONFLICT"
    assert len(rows(conn)) == 1


def test_unknown_trip_is_404(conn, seeded, admin):
    err = place_command(conn, AdminCommandIn("force_partial", K1, admin, "T-없음"))
    assert (err.status, err.code) == (404, "UNKNOWN_TRIP")
    assert rows(conn) == []


def test_fault_resolved_needs_an_arm(conn, seeded, admin):
    err = place_command(conn, AdminCommandIn("fault_resolved", K1, admin, "pode1"))
    assert (err.status, err.code) == (404, "UNKNOWN_ROBOT")
    assert rows(conn) == []
    v = place_command(conn, AdminCommandIn("fault_resolved", K1, admin, "arm_left"))
    assert v.target == "arm_left" and v.result == "SENT"
    assert rows(conn) == [(admin, "FAULT_RESOLVED", None, None, "arm_left", "SENT", None,
                           {"via": "button", "confirm": None})]


def test_same_key_at_once_makes_one_row(pool, conn, seeded, admin, held):
    barrier = threading.Barrier(2, timeout=5)
    out = []

    def go():
        with pool.connection() as c:
            barrier.wait()
            out.append(place_command(c, AdminCommandIn("force_partial", K1, admin, held.trip_id)))

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(out) == 2 and all(isinstance(v, AdminCommandView) for v in out)
    assert {v.request_id for v in out} == {K1}
    assert sorted(v.replayed for v in out) == [False, True]
    assert len(rows(conn)) == 1


def test_read_command_adds_trip_status(conn, seeded, admin, held):
    place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id))
    got = read_command(conn, K1)
    assert got.get_body() == {"request_id": K1, "command": "force_partial",
                              "target": held.trip_id, "result": "SENT", "reason": "",
                              "final_result": None, "trip_status": "HELD"}
    assert read_command(conn, str(uuid.uuid4())) is None
    k2 = str(uuid.uuid4())
    place_command(conn, AdminCommandIn("fault_resolved", k2, admin, "arm_right"))
    got = read_command(conn, k2)
    assert got.target == "arm_right" and got.trip_status is None
    assert got.get_body()["trip_status"] is None


def test_commands_and_arms_match_contract():
    contract = yaml.safe_load((REPO / "interfaces/fleet_interfaces/contract.yaml").read_text())
    assert set(contract["placeholders"]["arm"]) == ARMS
    services = {s["key"]: s for s in contract["services"]}
    for key, spec in COMMANDS.items():
        assert services[key]["type"] == f"fleet_interfaces/srv/{spec.srv}"
    assert ADMIN_ROLES == {"ADMIN", "DEV"}


def test_podes_match_the_robots_config():
    robots = yaml.safe_load((REPO / "config/robots.yaml").read_text())
    assert {n for n, r in robots.items() if r["type"] == "pode"} == PODES


def test_manual_ship_is_placed_for_a_pode(conn, seeded, admin):
    v = place_command(conn, AdminCommandIn("manual_ship", K1, admin, "pode2"))
    assert (v.command, v.target, v.result) == ("manual_ship", "pode2", "SENT")
    assert rows(conn, K1) == [(admin, "MANUAL_SHIP", None, None, "pode2", "SENT", None,
                               {"via": "button", "confirm": None})]


def test_manual_ship_to_an_arm_is_unknown_robot(conn, seeded, admin):
    err = place_command(conn, AdminCommandIn("manual_ship", K1, admin, "arm_ship"))
    assert (err.status, err.code) == (404, "UNKNOWN_ROBOT")
    assert rows(conn) == []


def test_fault_resolved_to_a_pode_is_still_unknown_robot(conn, seeded, admin):
    err = place_command(conn, AdminCommandIn("fault_resolved", K1, admin, "pode1"))
    assert (err.status, err.code) == (404, "UNKNOWN_ROBOT")
    assert rows(conn) == []


def test_the_same_request_id_replays_manual_ship(conn, seeded, admin):
    first = place_command(conn, AdminCommandIn("manual_ship", K1, admin, "pode1"))
    second = place_command(conn, AdminCommandIn("manual_ship", K1, admin, "pode1"))
    assert second.body() == first.body() and second.replayed is True
    assert len(rows(conn)) == 1


def test_pending_sends_returns_manual_ship_for_the_pode(conn, seeded, admin):
    place_command(conn, AdminCommandIn("manual_ship", K1, admin, "pode3"))
    assert pending_sends(conn, 15.0) == [SendItem(K1, "manual_ship", "pode3", False)]


def test_abort_trip_is_recorded_as_abort_trip_once(conn, seeded, admin, held):
    assert COMMANDS["abort_trip"].action == "ABORT_TRIP"
    place_command(conn, AdminCommandIn("abort_trip", K1, admin, held.trip_id))
    place_command(conn, AdminCommandIn("abort_trip", K1, admin, held.trip_id))
    got = rows(conn, K1)
    assert len(got) == 1 and got[0][1] == "ABORT_TRIP"


def test_account_role(conn, seeded):
    assert intake.account_role(conn, seeded["accounts"]["admin"]) == "ADMIN"
    assert intake.account_role(conn, seeded["accounts"]["tester"]) == "USER"
    assert intake.account_role(conn, 999999) is None


# ---- Task 1 리뷰 보완: 명령 표 밖의 action 행 ----
def test_row_with_other_action_is_conflict_and_unreadable(conn, seeded, admin, held):
    conn.execute("INSERT INTO admin_action (account_id, action, trip_id, request_id, result) "
                 "VALUES (%s, 'RETURN_TO_SHELF', %s, %s, 'SENT')", (admin, held.trip_id, K1))
    out = place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id))
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert read_command(conn, K1) is None


# ---- 보내기 결과 쓰기 ②~⑦ (설계 4.2) ----
def D() -> float:
    return time.monotonic() + 2.5


def placed(conn, admin, held, key=K1):
    place_command(conn, AdminCommandIn("force_partial", key, admin, held.trip_id))


def state(conn, key=K1):
    return conn.execute("SELECT result, result_detail, final_result FROM admin_action "
                        "WHERE request_id = %s", (key,)).fetchone()


def events(conn):
    return [r[0] for r in conn.execute(
        "SELECT data FROM ws_event WHERE type = 'command_result' ORDER BY seq").fetchall()]


def unconfirmed(conn):
    return conn.execute(
        "SELECT event_id, level, source, order_id, trip_id, robot_id, status, message, "
        "detail FROM alert WHERE code = 'COMMAND_UNCONFIRMED'").fetchall()


def ev(held, result, reason="", detail=""):
    return {"request_id": K1, "command": "force_partial", "target": held.trip_id,
            "result": result, "reason": reason, "detail": detail}


def test_accepted_reply_changes_only_result(conn, seeded, admin, held):
    placed(conn, admin, held)
    record_reply(conn, K1, True, "", "")
    assert state(conn) == ("ACCEPTED", None, None)
    assert events(conn) == []


def test_rejected_reply_writes_final_and_one_event_no_alert(pool, conn, seeded, admin, held):
    placed(conn, admin, held)
    record_reply(conn, K1, False, "NOT_IMPLEMENTED", "주문 쪽 미구현")
    assert state(conn) == ("REJECTED", "NOT_IMPLEMENTED", "REJECTED")
    assert events(conn) == [ev(held, "REJECTED", "NOT_IMPLEMENTED", "주문 쪽 미구현")]
    assert unconfirmed(conn) == []
    rep = CommandIn(K1, "force_partial", held.trip_id, "REJECTED", "NOT_IMPLEMENTED", "")
    assert apply_command(pool, rep, D()) == CommandOut(True, "DUPLICATE")
    assert len(events(conn)) == 1


def test_report_command_first_then_accepted_reply_keeps_final(pool, conn, seeded, admin, held):
    placed(conn, admin, held)
    rep = CommandIn(K1, "force_partial", held.trip_id, "ACCEPTED", "", "")
    assert apply_command(pool, rep, D()) == CommandOut(True, "APPLIED")
    record_reply(conn, K1, True, "", "")
    assert state(conn) == ("ACCEPTED", None, "ACCEPTED")
    assert len(events(conn)) == 1


def test_unconfirmed_once_with_one_alert(conn, seeded, admin, held):
    placed(conn, admin, held)
    assert record_unconfirmed(conn, K1, DETAIL_NO_ANSWER) is True
    assert record_unconfirmed(conn, K1, DETAIL_RESTART) is False
    assert state(conn)[2] == "UNCONFIRMED"
    assert events(conn) == [ev(held, "UNCONFIRMED", "", "fleet 응답 없음 5번")]
    (a,) = unconfirmed(conn)
    assert a[:7] == (K1, "WARN", "service_bridge", held.order_id, held.trip_id, "pode2", "OPEN")
    assert a[7] == f"관리 명령 결과 모름: force_partial {held.trip_id}"
    assert a[8] == {"request_id": K1, "command": "force_partial", "target": held.trip_id,
                    "why": "fleet 응답 없음 5번"}


def test_late_rejection_after_unconfirmed_corrects_once(conn, seeded, admin, held):
    placed(conn, admin, held)
    record_unconfirmed(conn, K1, DETAIL_NO_ANSWER)
    record_reply(conn, K1, False, "ORDER_STATE", "")
    record_reply(conn, K1, False, "ORDER_STATE", "")
    assert state(conn) == ("REJECTED", "ORDER_STATE", "REJECTED")
    assert [e["result"] for e in events(conn)] == ["UNCONFIRMED", "REJECTED"]
    assert [a[6] for a in unconfirmed(conn)] == ["OPEN"]


def test_late_acceptance_after_unconfirmed_keeps_unconfirmed(conn, seeded, admin, held):
    placed(conn, admin, held)
    record_unconfirmed(conn, K1, DETAIL_NO_ANSWER)
    record_reply(conn, K1, True, "", "")
    assert (state(conn)[0], state(conn)[2]) == ("ACCEPTED", "UNCONFIRMED")


def test_unconfirmed_then_report_command_accepted_changes_once(pool, conn, seeded, admin, held):
    placed(conn, admin, held)
    record_unconfirmed(conn, K1, DETAIL_NO_ANSWER)
    acc = CommandIn(K1, "force_partial", held.trip_id, "ACCEPTED", "", "")
    assert apply_command(pool, acc, D()) == CommandOut(True, "APPLIED")
    assert state(conn)[2] == "ACCEPTED"
    rej = CommandIn(K1, "force_partial", held.trip_id, "REJECTED", "X", "")
    assert apply_command(pool, rej, D()) == CommandOut(True, "LATE", "FINAL_ALREADY")
    assert state(conn)[2] == "ACCEPTED"


def test_not_sent_writes_rejected_without_alert(conn, seeded, admin, held):
    placed(conn, admin, held)
    assert record_not_sent(conn, K1) is True
    assert state(conn)[2] == "REJECTED"
    assert events(conn)[-1] == ev(held, "REJECTED", "", DETAIL_NOT_SENT)
    assert unconfirmed(conn) == []
    before = (state(conn), events(conn))
    assert record_not_sent(conn, K1) is False
    assert record_unconfirmed(conn, K1, DETAIL_RESTART) is False
    assert (state(conn), events(conn)) == before and unconfirmed(conn) == []


def test_pending_sends_marks_expired_rows(conn, seeded, admin, held):
    order_b, trip_b = make_trip(conn, seeded)
    order_c, trip_c = make_trip(conn, seeded)
    ka, kb, kc = (str(uuid.uuid4()) for _ in range(3))
    place_command(conn, AdminCommandIn("force_partial", ka, admin, held.trip_id))
    place_command(conn, AdminCommandIn("force_partial", kb, admin, trip_b))
    place_command(conn, AdminCommandIn("force_partial", kc, admin, trip_c))
    conn.execute("UPDATE admin_action SET created_at = now() - interval '20 seconds' "
                 "WHERE request_id = %s", (kb,))
    record_reply(conn, kc, True, "", "")
    assert pending_sends(conn, 15.0) == [
        SendItem(kb, "force_partial", trip_b, True),
        SendItem(ka, "force_partial", held.trip_id, False)]


# ---- resume_fill · mark_missing (C-03 설계 4-3) ----
def test_resume_fill_actions_follow_mark_missing(conn, seeded, admin, held):
    k2 = str(uuid.uuid4())
    place_command(conn, AdminCommandIn("resume_fill", K1, admin, held.trip_id))
    place_command(conn, AdminCommandIn("resume_fill", k2, admin, held.trip_id,
                                       mark_missing={"mentos": 2}))
    got = {r[0]: r[1:] for r in conn.execute(
        "SELECT request_id, action, payload FROM admin_action").fetchall()}
    assert got[K1][0] == "RESUME_FILL" and got[k2][0] == "MARK_MISSING"
    assert got[k2][1]["mark_missing"] == {"mentos": 2}
    assert pending_sends(conn, 15.0) == [
        SendItem(K1, "resume_fill", held.trip_id, False, {}),
        SendItem(k2, "resume_fill", held.trip_id, False, {"mentos": 2})]
    assert read_command(conn, k2).command == "resume_fill"


def test_resume_fill_same_key_other_mark_missing_is_409(conn, seeded, admin, held):
    place_command(conn, AdminCommandIn("resume_fill", K1, admin, held.trip_id,
                                       mark_missing={"mentos": 1}))
    same = place_command(conn, AdminCommandIn("resume_fill", K1, admin, held.trip_id,
                                              mark_missing={"mentos": 1}))
    assert isinstance(same, AdminCommandView) and same.replayed
    for other in ({"mentos": 2}, {}):
        err = place_command(conn, AdminCommandIn("resume_fill", K1, admin, held.trip_id,
                                                 mark_missing=other))
        assert isinstance(err, PlaceError) and err.status == 409


def test_baskets_match_the_reinstate_srv():
    # CI pytest 작업은 ROS 없이 돈다: 메시지 패키지가 없으면 이 시험만 건너뛴다(ros 작업에서 돎)
    srv = pytest.importorskip("fleet_interfaces.srv")
    assert (srv.Reinstate.Request.BASKET_EMPTY, srv.Reinstate.Request.BASKET_NONE) == BASKETS


@pytest.mark.parametrize("command, action", [("force_ship", "FORCE_SHIP"),
                                              ("requeue_trip", "REQUEUE_TRIP")])
def test_force_ship_and_requeue_trip_are_placed_for_a_trip(conn, seeded, admin, held,
                                                           command, action):
    v = place_command(conn, AdminCommandIn(command, K1, admin, held.trip_id))
    assert (v.command, v.target, v.result) == (command, held.trip_id, "SENT")
    assert rows(conn, K1) == [(admin, action, held.trip_id, held.order_id, "pode2", "SENT", None,
                               {"via": "button", "confirm": None})]


def test_reinstate_is_placed_for_a_pode_with_its_basket(conn, seeded, admin):
    v = place_command(conn, AdminCommandIn("reinstate", K1, admin, "pode1", basket="EMPTY"))
    assert (v.command, v.target, v.result) == ("reinstate", "pode1", "SENT")
    assert rows(conn, K1) == [(admin, "REINSTATE", None, None, "pode1", "SENT", None,
                               {"via": "button", "confirm": None, "basket": "EMPTY"})]


def test_reinstate_to_an_arm_is_unknown_robot(conn, seeded, admin):
    err = place_command(conn, AdminCommandIn("reinstate", K1, admin, "arm_left", basket="EMPTY"))
    assert (err.status, err.code, err.message) == (404, "UNKNOWN_ROBOT", "Pode 이름이 아님")
    assert rows(conn) == []


def test_reinstate_same_key_other_basket_is_409(conn, seeded, admin):
    place_command(conn, AdminCommandIn("reinstate", K1, admin, "pode1", basket="EMPTY"))
    err = place_command(conn, AdminCommandIn("reinstate", K1, admin, "pode1", basket="NONE"))
    assert (err.status, err.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert len(rows(conn)) == 1


def test_pending_sends_carries_the_basket(conn, seeded, admin):
    place_command(conn, AdminCommandIn("reinstate", K1, admin, "pode1", basket="NONE"))
    assert pending_sends(conn, 15.0) == [SendItem(K1, "reinstate", "pode1", False, {}, "NONE")]


# ---- 떨어진 보류는 접수 때 5-1 표로 거른다 (C-01 ④) ----
def test_detached_hold_rejects_a_command_off_the_table(conn, seeded, admin, held):
    revived_hold(conn, held.trip_id, "TRANSPORTING", 2)
    out = place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id))
    assert out == PlaceError(409, "ORDER_STATE", "보류 직전 상태 · 담은 수로는 받을 수 없는 명령",
                             {"allowed": ["force_ship"]})
    assert rows(conn) == []


def test_detached_hold_accepts_the_table_command(conn, seeded, admin, held):
    revived_hold(conn, held.trip_id, "TRANSPORTING", 2)
    v = place_command(conn, AdminCommandIn("force_ship", K1, admin, held.trip_id))
    assert v.result == "SENT"
    assert [r[1] for r in rows(conn)] == ["FORCE_SHIP"]


def test_requeue_with_zero_placed_is_sent_core_decides_uncertain(conn, seeded, admin, held):
    revived_hold(conn, held.trip_id, "FILLING", 0)
    v = place_command(conn, AdminCommandIn("requeue_trip", K1, admin, held.trip_id))
    assert v.result == "SENT"
    assert [r[1] for r in rows(conn)] == ["REQUEUE_TRIP"]


def test_robot_fault_hold_accepts_force_ship_from_filling(conn, seeded, admin, held):
    revived_hold(conn, held.trip_id, "FILLING", 1, reason="ROBOT_FAULT", number=(2, 1))
    k2 = str(uuid.uuid4())
    assert place_command(conn, AdminCommandIn("force_ship", K1, admin, held.trip_id)).result == "SENT"
    out = place_command(conn, AdminCommandIn("requeue_trip", k2, admin, held.trip_id))
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "ORDER_STATE")
    assert out.detail == {"allowed": ["force_ship", "force_partial"]}


def test_bound_hold_is_not_checked(conn, seeded, admin, held):
    v = place_command(conn, AdminCommandIn("requeue_trip", K1, admin, held.trip_id))
    assert v.result == "SENT"


def test_replay_is_answered_before_the_hold_check(conn, seeded, admin, held):
    revived_hold(conn, held.trip_id, "TRANSPORTING", 2)
    first = place_command(conn, AdminCommandIn("force_ship", K1, admin, held.trip_id))
    conn.execute("UPDATE trip SET status = 'SHIPPED' WHERE trip_id = %s", (held.trip_id,))
    again = place_command(conn, AdminCommandIn("force_ship", K1, admin, held.trip_id))
    assert again.replayed is True and again.request_id == first.request_id
    assert len(rows(conn)) == 1
