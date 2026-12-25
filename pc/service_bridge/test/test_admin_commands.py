"""관리 명령 접수 · 읽기 core (설계 4.1 · 4.2 ①)."""
import json
import pathlib
import threading
import time
import uuid

import pytest
import yaml

from service_bridge.core import admin_commands, intake
from service_bridge.core.admin_commands import (
    ADMIN_ROLES, ALL_COMMANDS, ALL_ROBOTS, ARMS, BASKETS, COMMANDS, FORCE_ACTIONS, FORCE_KEYS, PODES,
    TEST_COMMANDS, DETAIL_NO_ANSWER, DETAIL_NOT_SENT, DETAIL_RESTART,
    AdminCommandIn, AdminCommandView, SendItem, check_force, check_key, pending_sends,
    place_command, read_command, record_not_sent, record_reply, record_unconfirmed)
from service_bridge.core.commands import apply_command
from service_bridge.core.estop import EStopState, EStopView, record_estop
from service_bridge.core.run_mode import read_run_mode
from service_bridge.core.types import CommandIn, CommandOut, OrderLine, OrderRequest, PlaceError
from conftest import REPO, revived_hold
from conftest import admin_action_count as _rows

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
                              "final_result": None, "trip_status": "HELD", "detail": ""}
    assert read_command(conn, str(uuid.uuid4())) is None
    k2 = str(uuid.uuid4())
    place_command(conn, AdminCommandIn("fault_resolved", k2, admin, "arm_right"))
    got = read_command(conn, k2)
    assert got.target == "arm_right" and got.trip_status is None
    assert got.get_body()["trip_status"] is None


def test_read_command_carries_fleet_detail(conn, seeded, admin, held):
    place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id))
    sentence = "pode1 still has a revived or estop hold, finish it first"
    record_reply(conn, K1, False, "ORDER_STATE", sentence)
    body = read_command(conn, K1).get_body()
    assert body["detail"] == sentence
    assert body["reason"] == "ORDER_STATE"


def test_read_command_detail_ignores_events_of_another_result(conn, seeded, admin, held):
    place_command(conn, AdminCommandIn("force_partial", K1, admin, held.trip_id))
    assert read_command(conn, K1).get_body()["detail"] == ""   # 사건 없음
    record_unconfirmed(conn, K1, DETAIL_NO_ANSWER)
    got = read_command(conn, K1).get_body()
    assert got["final_result"] == "UNCONFIRMED" and got["detail"] == DETAIL_NO_ANSWER
    sentence = "pode1 is not on the map yet, wait until it reports"
    record_reply(conn, K1, False, "NOT_READY", sentence)
    got = read_command(conn, K1).get_body()
    assert got["final_result"] == "REJECTED" and got["detail"] == sentence
    # 늦은 수락은 끝 상태를 바꾸지 않음: 결과 모름이 최종이면 그 사건 글만
    k2 = str(uuid.uuid4())
    place_command(conn, AdminCommandIn("force_partial", k2, admin, held.trip_id))
    record_unconfirmed(conn, k2, DETAIL_NO_ANSWER)
    record_reply(conn, k2, True, "", "")
    got = read_command(conn, k2).get_body()
    assert got["final_result"] == "UNCONFIRMED" and got["detail"] == DETAIL_NO_ANSWER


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


# ---- [RL 바구니 준비] (RL 계획 2): 대상은 출고 팔 하나. fleet이 /fleet/rl_basket_ready로 받는다 ----
def test_rl_basket_ready_registered():
    spec = COMMANDS["rl_basket_ready"]
    assert (spec.srv, spec.target_field, spec.actions) == ("RobotCommand", "robot_id", ("RL_BASKET_READY",))
    assert spec.targets == frozenset({"arm_ship"})
    services = {s["key"]: s for s in yaml.safe_load(
        (REPO / "interfaces/fleet_interfaces/contract.yaml").read_text())["services"]}
    assert services["rl_basket_ready"]["type"] == "fleet_interfaces/srv/RobotCommand"


def test_rl_basket_ready_is_placed_for_arm_ship(conn, seeded, admin):
    v = place_command(conn, AdminCommandIn("rl_basket_ready", K1, admin, "arm_ship"))
    assert (v.command, v.target, v.result) == ("rl_basket_ready", "arm_ship", "SENT")
    assert rows(conn, K1) == [(admin, "RL_BASKET_READY", None, None, "arm_ship", "SENT", None,
                               {"via": "button", "confirm": None})]
    assert pending_sends(conn, 15.0) == [SendItem(K1, "rl_basket_ready", "arm_ship", False)]


@pytest.mark.parametrize("target", ["pode1", "arm_left"])
def test_rl_basket_ready_to_other_robot_is_unknown_robot(conn, seeded, admin, target):
    err = place_command(conn, AdminCommandIn("rl_basket_ready", K1, admin, target))
    assert (err.status, err.code, err.message) == (404, "UNKNOWN_ROBOT", "RL 바구니 준비 대상이 아님")
    assert rows(conn) == []


def test_the_same_request_id_replays_rl_basket_ready(conn, seeded, admin):
    first = place_command(conn, AdminCommandIn("rl_basket_ready", K1, admin, "arm_ship"))
    second = place_command(conn, AdminCommandIn("rl_basket_ready", K1, admin, "arm_ship"))
    assert second.body() == first.body() and second.replayed is True
    assert len(rows(conn)) == 1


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


def test_confirm_clear_is_placed_for_a_pode_with_its_zones(conn, seeded, admin):
    v = place_command(conn, AdminCommandIn("confirm_clear", K1, admin, "pode1", zone_ids=("HALL",)))
    assert (v.command, v.target, v.result) == ("confirm_clear", "pode1", "SENT")
    assert rows(conn, K1) == [(admin, "CONFIRM_CLEAR", None, None, "pode1", "SENT", None,
                               {"via": "button", "confirm": None, "zone_ids": ["HALL"]})]


def test_confirm_clear_same_key_other_zones_is_409(conn, seeded, admin):
    place_command(conn, AdminCommandIn("confirm_clear", K1, admin, "pode1", zone_ids=("HALL",)))
    err = place_command(conn, AdminCommandIn("confirm_clear", K1, admin, "pode1",
                                             zone_ids=("WORK_DOCK",)))
    assert (err.status, err.code) == (409, "IDEMPOTENCY_CONFLICT")


def test_confirm_clear_empty_zones_is_kept(conn, seeded, admin):
    place_command(conn, AdminCommandIn("confirm_clear", K1, admin, "pode1", zone_ids=()))
    assert rows(conn, K1)[0][7]["zone_ids"] == []
    assert pending_sends(conn, 15.0)[0].zone_ids == ()
    # 같은 키 · 같은 빈 목록은 다시 보냄(replay), 구역이 생기면 충돌
    again = place_command(conn, AdminCommandIn("confirm_clear", K1, admin, "pode1", zone_ids=()))
    assert again.request_id == K1
    err = place_command(conn, AdminCommandIn("confirm_clear", K1, admin, "pode1", zone_ids=("HALL",)))
    assert (err.status, err.code) == (409, "IDEMPOTENCY_CONFLICT")


def test_confirm_clear_targets_podes_only(conn, seeded, admin):
    err = place_command(conn, AdminCommandIn("confirm_clear", K1, admin, "arm_left", zone_ids=()))
    assert (err.status, err.code) == (404, "UNKNOWN_ROBOT")
    assert conn.execute("SELECT count(*) FROM admin_action").fetchone()[0] == 0   # 거절은 기록을 남기지 않음


def test_pending_sends_carries_the_zones(conn, seeded, admin):
    place_command(conn, AdminCommandIn("confirm_clear", K1, admin, "pode1", zone_ids=("HALL",)))
    items = pending_sends(conn, 15.0)
    assert [(i.command, i.target, i.zone_ids) for i in items] == [("confirm_clear", "pode1", ("HALL",))]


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


# ---- 시험 명령 표: 강제 입력 · 충전 끝내기 (7회차 C-15 TM-13, 명세 4.4 끝 "강제 입력 키" 표) ----
FORCE_CASES = (pathlib.Path(__file__).parents[1]
               / "service_bridge/web/static/test/force_keys_cases.json")


def test_force_keys_match_cases_file():
    table: dict = {}
    for row in json.loads(FORCE_CASES.read_text()):
        for robot in row["robots"]:
            table.setdefault(robot, {})[(row["kind"], row["key"])] = row["rule"]
    assert FORCE_KEYS == table
    assert set(FORCE_KEYS) == ALL_ROBOTS == PODES | ARMS
    assert FORCE_ACTIONS == {"CONDITION": "FORCE_CONDITION", "STATE": "FORCE_STATE",
                             "CLEAR": "FORCE_CLEAR"}


def test_test_commands_match_contract_and_stay_out_of_commands():
    contract = yaml.safe_load((REPO / "interfaces/fleet_interfaces/contract.yaml").read_text())
    services = {s["key"]: s for s in contract["services"]}
    for key, spec in TEST_COMMANDS.items():
        assert services[key]["type"] == f"fleet_interfaces/srv/{spec.srv}"
    assert set(TEST_COMMANDS) == {"force_input", "charge_end"}
    assert not set(TEST_COMMANDS) & set(COMMANDS)
    assert ALL_COMMANDS == {**COMMANDS, **TEST_COMMANDS}


def test_check_force_rejects_outside_table():
    for args in (("pode1", "CONDITION", "nav_fail", "0"), ("pode1", "CONDITION", "nav_fail", "x"),
                 ("pode1", "CONDITION", "nav_fail", ""), ("pode1", "CONDITION", "nav_fail", "-2"),
                 ("pode1", "CONDITION", "nav_fail", "1.5"),
                 ("arm_left", "CONDITION", "hide_kind", "cola"), ("arm_ship", "STATE", "ERROR", "r"),
                 ("pode1", "STATE", "PAUSED", ""), ("arm_left", "STATE", "PAUSED", "x"),
                 ("arm_ship", "CONDITION", "swap_fail", "take_full"),
                 ("pode1", "STATE", "nav_fail", "1"), ("pode1", "BATTERY", "nav_fail", "1"),
                 ("pode1", "CLEAR", "swap_fail", ""), ("pode1", "CLEAR", "", "x")):
        err = check_force(*args)
        assert isinstance(err, PlaceError), args
        assert (err.status, err.code) == (400, "BAD_REQUEST"), args
        assert err.detail == {"robot_id": args[0], "kind": args[1], "key": args[2]}
    # 옛 값 mnms는 팀 상품 코드 choco_ball로 바뀌어 거절
    err = check_force("arm_left", "CONDITION", "hide_kind", "mnms")
    assert isinstance(err, PlaceError) and (err.status, err.code) == (400, "BAD_REQUEST")
    for args in (("pode1", "CONDITION", "nav_fail", "1"), ("pode3", "CONDITION", "nav_fail", "12"),
                 ("pode2", "STATE", "ERROR", "아무 사유"), ("arm_right", "STATE", "ERROR", ""),
                 ("arm_left", "STATE", "PAUSED", ""),
                 ("arm_left", "CONDITION", "hide_kind", "choco_ball"),
                 ("arm_ship", "CONDITION", "swap_fail", "TAKE_FULL"),
                 ("arm_ship", "CONDITION", "swap_fail", "PUT_EMPTY"),
                 ("pode1", "CLEAR", "", ""), ("arm_ship", "CLEAR", "", ""),
                 ("pode1", "CLEAR", "nav_fail", ""), ("arm_left", "CLEAR", "hide_kind", "")):
        assert check_force(*args) is None, args
    # 로봇 이름이 아니면 관리 명령과 같은 404 UNKNOWN_ROBOT
    err = check_force("pode9", "CLEAR", "", "")
    assert (err.status, err.code) == (404, "UNKNOWN_ROBOT")


@pytest.mark.parametrize("kind,robot,force", [
    ("CONDITION", "pode2", {"kind": "CONDITION", "key": "nav_fail", "value": "3"}),
    ("STATE", "arm_left", {"kind": "STATE", "key": "PAUSED", "value": ""}),
    ("CLEAR", "arm_ship", {"kind": "CLEAR", "key": "", "value": ""}),
])
def test_force_command_round_trip(pool, conn, seeded, admin, kind, robot, force):
    v = place_command(conn, AdminCommandIn("force_input", K1, admin, robot, force=force))
    assert (v.command, v.target, v.result) == ("force_input", robot, "SENT")
    assert rows(conn, K1) == [(admin, FORCE_ACTIONS[kind], None, None, robot, "SENT", None,
                               {"via": "button", "confirm": None, "force": force})]
    assert pending_sends(conn, 15.0) == [SendItem(K1, "force_input", robot, False, force=force)]
    got = read_command(conn, K1)
    assert (got.command, got.target, got.trip_status) == ("force_input", robot, None)
    # fleet 응답 · 결과(ReportCommand) 뒤의 GET 값도 같은 대상
    record_reply(conn, K1, True, "", "")
    rep = CommandIn(K1, "force_input", robot, "ACCEPTED", "", "")
    assert apply_command(pool, rep, D()) == CommandOut(True, "APPLIED")
    got = read_command(conn, K1)
    assert (got.command, got.target, got.result, got.final_result) == \
        ("force_input", robot, "ACCEPTED", "ACCEPTED")
    assert pending_sends(conn, 15.0) == []


def test_charge_end_is_placed_for_a_pode_only(conn, seeded, admin):
    v = place_command(conn, AdminCommandIn("charge_end", K1, admin, "pode1"))
    assert (v.command, v.target) == ("charge_end", "pode1")
    assert [r[1] for r in rows(conn)] == ["CHARGE_END"]
    assert pending_sends(conn, 15.0) == [SendItem(K1, "charge_end", "pode1", False)]
    err = place_command(conn, AdminCommandIn("charge_end", str(uuid.uuid4()), admin, "arm_ship"))
    assert (err.status, err.code, err.message) == (404, "UNKNOWN_ROBOT", "Pode 이름이 아님")
    err = place_command(conn, AdminCommandIn("force_input", str(uuid.uuid4()), admin, "pode9",
                                             force={"kind": "CLEAR", "key": "", "value": ""}))
    assert (err.status, err.code, err.message) == (404, "UNKNOWN_ROBOT", "로봇 이름이 아님")


def test_force_replay_compares_force(conn, seeded, admin):
    force = {"kind": "CONDITION", "key": "nav_fail", "value": "1"}
    first = place_command(conn, AdminCommandIn("force_input", K1, admin, "pode1", force=force))
    again = place_command(conn, AdminCommandIn("force_input", K1, admin, "pode1", force=dict(force)))
    assert again.replayed is True and again.body() == first.body()
    for other in ({**force, "value": "2"}, {"kind": "STATE", "key": "ERROR", "value": "1"},
                  {"kind": "CLEAR", "key": "", "value": ""}):
        err = place_command(conn, AdminCommandIn("force_input", K1, admin, "pode1", force=other))
        assert (err.status, err.code) == (409, "IDEMPOTENCY_CONFLICT"), other
    assert len(rows(conn)) == 1


def test_int_rule_is_bounded_and_never_raises():
    """"int>=1"은 10자리 · int32까지. 아주 긴 숫자 글도 int 변환 오류(4300자리 제한) 없이 400."""
    assert check_force("pode1", "CONDITION", "nav_fail", "2147483647") is None
    for value in ("2147483648", "00000000001", "9" * 5000):
        err = check_force("pode1", "CONDITION", "nav_fail", value)
        assert (err.status, err.code) == (400, "BAD_REQUEST"), value[:20]


def test_place_command_checks_force_itself(conn, seeded, admin):
    """core 계약: 웹을 거치지 않고 불러도 force_input은 표 검사를 받는다(KeyError 없음)."""
    for force in (None, {}, {"kind": "BATTERY", "key": "nav_fail", "value": "1"},
                  {"kind": "CONDITION", "key": "nav_fail"},
                  {"kind": "CONDITION", "key": "nav_fail", "value": 1},
                  {"kind": "CONDITION", "key": "nav_fail", "value": "0"}):
        err = place_command(conn, AdminCommandIn("force_input", str(uuid.uuid4()), admin, "pode1",
                                                 force=force))
        assert isinstance(err, PlaceError) and (err.status, err.code) == (400, "BAD_REQUEST"), force
    assert rows(conn) == []
    # 같은 키의 행이 있으면 표 밖 kind도 KeyError 없이 409 충돌
    place_command(conn, AdminCommandIn("force_input", K1, admin, "pode1",
                                       force={"kind": "CLEAR", "key": "", "value": ""}))
    err = place_command(conn, AdminCommandIn("force_input", K1, admin, "pode1",
                                             force={"kind": "BATTERY", "key": "", "value": ""}))
    assert (err.status, err.code) == (409, "IDEMPOTENCY_CONFLICT")


# ---- 비상정지 해제 estop_release (7회차 ES-04 4-3) ----
ACTIVE = EStopView(True, "ADMIN", (600, 7))


def _req(command, key, account, target=""):
    return AdminCommandIn(command, key, account, target)


def test_release_from_run_commits_pause_and_outbox_together(pool, conn, seeded):
    admin = seeded["accounts"]["admin"]
    with pool.connection() as c:                                            # 다른 연결에서 커밋을 봄
        out = place_command(c, _req("estop_release", "k-r1", admin), estop=lambda: ACTIVE)
    assert (out.command, out.target, out.result) == ("estop_release", "", "SENT")
    assert read_run_mode(conn) == "PAUSE"
    row = conn.execute("select action, trip_id, robot_id, account_id, payload from admin_action "
                       "where request_id='k-r1'").fetchone()
    assert row[:4] == ("ESTOP_RELEASE", None, None, admin) and row[4]["stamp"] == {"sec": 600, "nanosec": 7}
    assert (_rows(conn, "SERVICE_PAUSE", "estop"), _rows(conn, "ESTOP")) == (1, 1)


def test_release_rolls_back_pause_when_outbox_fails(conn, seeded, monkeypatch):
    monkeypatch.setattr(admin_commands, "_insert_release",
                        lambda *a: (_ for _ in ()).throw(RuntimeError("쓰기 실패 흉내")))
    with pytest.raises(RuntimeError):
        place_command(conn, _req("estop_release", "k-r1b", seeded["accounts"]["admin"]),
                      estop=lambda: ACTIVE)
    assert read_run_mode(conn) == "RUN" and _rows(conn, "ESTOP") == 0      # 같은 트랜잭션이라 함께 되돌림


def test_release_after_failed_first_tick_keeps_estop_row(pool, conn, seeded):
    st = EStopState()
    st.put(ACTIVE)                                                          # 첫 틱은 잠금 대기로 실패해 아무것도 못 씀
    with pool.connection() as c:
        place_command(c, _req("estop_release", "k-r1c", seeded["accounts"]["admin"]), estop=st.get)
    st.put(EStopView(False, "ADMIN", (600, 7)))                             # 해제가 먼저 들어옴
    with pool.connection() as c:
        assert record_estop(c, st.get()) is False                           # 다음 틱은 False라 쓰지 않음
    ids = dict(conn.execute("select action, action_id from admin_action "
                            "where action in ('ESTOP', 'ESTOP_RELEASE')").fetchall())
    assert set(ids) == {"ESTOP", "ESTOP_RELEASE"} and ids["ESTOP"] < ids["ESTOP_RELEASE"]
    assert conn.execute("select payload->'stamp' from admin_action where action='ESTOP'"
                        ).fetchone()[0] == {"sec": 600, "nanosec": 7}


def test_release_rejected_while_unknown(conn, seeded):
    out = place_command(conn, _req("estop_release", "k-r2", seeded["accounts"]["admin"]))   # 기본 = 모름
    assert (out.status, out.code, out.detail) == (409, "ESTOP", {"estop": "UNKNOWN"})
    assert read_run_mode(conn) == "RUN" and _rows(conn, "ESTOP") == 0


def test_release_rejected_when_not_estop(conn, seeded):
    out = place_command(conn, _req("estop_release", "k-r3", seeded["accounts"]["admin"]),
                        estop=lambda: EStopView(False))
    assert (out.status, out.code) == (409, "NOT_ESTOP")


def test_release_replay_before_estop_check(conn, seeded):
    admin = seeded["accounts"]["admin"]
    place_command(conn, _req("estop_release", "k-r4", admin), estop=lambda: ACTIVE)
    again = place_command(conn, _req("estop_release", "k-r4", admin), estop=lambda: EStopView(False))
    assert again.replayed and again.result == "SENT"


def test_pending_release_item_carries_stored_stamp(conn, seeded):
    place_command(conn, _req("estop_release", "k-r5", seeded["accounts"]["admin"]), estop=lambda: ACTIVE)
    [item] = [i for i in pending_sends(conn, 15.0) if i.request_id == "k-r5"]
    assert (item.command, item.target, item.stamp) == ("estop_release", "", (600, 7))


def test_release_reply_is_final(conn, seeded):
    place_command(conn, _req("estop_release", "k-r6", seeded["accounts"]["admin"]), estop=lambda: ACTIVE)
    record_reply(conn, "k-r6", True, "", "")
    assert conn.execute("select result, final_result from admin_action where request_id='k-r6'"
                        ).fetchone() == ("ACCEPTED", "ACCEPTED")
    ev = conn.execute("select data from ws_event where type='command_result' order by seq desc limit 1"
                      ).fetchone()[0]
    assert (ev["command"], ev["target"], ev["result"]) == ("estop_release", "", "ACCEPTED")


def test_release_invalid_request_is_rejected(conn, seeded):
    place_command(conn, _req("estop_release", "k-r7", seeded["accounts"]["admin"]), estop=lambda: ACTIVE)
    record_reply(conn, "k-r7", False, "INVALID_REQUEST", "stamp mismatch")
    assert conn.execute("select result, final_result from admin_action where request_id='k-r7'"
                        ).fetchone() == ("REJECTED", "REJECTED")
