"""[다시 투입]의 두 길(C-01 F-18): 격리 길은 로봇 객체를 새로 만들고, 바구니 확인 대기 길은 길 · 목표 ·
점유를 그대로 둔 채 표시만 푼다. 되살린 보류가 남았으면 두 길 모두 거절한다."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from core_helpers import cmds, codes
from fleet_core.common.commands import OpenTripIn
from fleet_core.common.params import load_params
from fleet_core.manager import FleetManager
from test_manager import O1, SITE, call, drive, finish, make, report

REPLAY = Path(__file__).parents[3] / "tools" / "replay.py"
HELD_R1 = OpenTripIn("T-1", "HELD", "FLEET_RESTART", "r1", {"A": 1}, {"A": 1}, {})


def recovered(core, trips=(HELD_R1,)):
    core.recover_trips(frozenset(t.trip_id for t in trips), tuple(trips))


def rejected(out):
    return [e for e in out if getattr(e, "code", "") == "INPUT_REJECTED"]


def events(out, code):
    return [e for e in out if getattr(e, "code", "") == code]


def moving(core, robot="r1", limit=40):
    """호출을 넣고 robot이 이동 goal을 받을 때까지 돌린다. 그동안 나온 출력을 돌려준다."""
    call(core, 1000)
    out = []
    for _ in range(limit):
        out += core.tick()
        if core.traffic.robot_view(robot)["goal_id"] is not None:
            return out
    raise AssertionError(f"no goal: {core.robot_view(robot)}")


def _replay(path, monkeypatch):
    spec = importlib.util.spec_from_file_location("replay_tool", REPLAY)
    tool = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, tool)
    spec.loader.exec_module(tool)
    return tool.replay(path)


def test_set_basket_check_is_recorded_and_unknown_robots_are_rejected():
    lines = []
    core = FleetManager(SITE, load_params(), ["r1", "c1"], lambda: 0.0, cleaners=("c1",))
    core.record_to(lines.append)
    core.set_basket_check("r1", True)
    entries = [json.loads(line) for line in lines[1:]]
    assert [{k: e[k] for k in ("in", "args")} for e in entries] == [
        {"in": "set_basket_check", "args": ["r1", True]}]
    assert core.traffic.status_view("r1")["fault_reason"] == "BASKET_CHECK"
    core.set_basket_check("r9", True)
    core.set_basket_check("c1", True)  # 청소 로봇은 대상이 아니다
    out = core.tick()
    assert len(rejected(out)) == 2


def test_reinstate_waits_until_the_revived_hold_is_done_on_both_paths():
    core, _ = make({"r1": "P-1"})
    recovered(core)
    assert core.has_revived_hold("r1")
    core.set_basket_check("r1", True)
    # 확인 대기 길
    assert core.reinstate("r1", "EMPTY", "checked") is False
    assert core.last_reinstate_code == "ORDER_STATE"
    assert "revived or estop hold" in core.last_reinstate_reason
    assert core.traffic._robots["r1"].basket_check is True
    # 격리 길
    assert core.confirm_clear("r1", core.zones.held_by("r1"), "lifted") is not None
    assert core.traffic.reinstate_refusal("r1") == ""
    assert core.reinstate("r1", "EMPTY", "back") is False
    assert core.last_reinstate_code == "ORDER_STATE"
    assert core.traffic.robot_view("r1")["fault"] == "OUT_OF_SERVICE"
    out = core.tick()
    assert len(rejected(out)) == 2 and not events(out, "ROBOT_REINSTATED")


def test_a_waiting_pode_is_freed_without_a_new_robot_object():
    core, _ = make({"r1": "P-1"})
    core.set_basket_check("r1", True)
    before = core.traffic._robots["r1"]
    assert core.reinstate("r1", "EMPTY", "checked") is True
    assert core.last_reinstate_code == "" and core.last_reinstate_reason == ""
    assert core.traffic._robots["r1"] is before and before.basket_check is False
    out = core.tick()
    done = events(out, "ROBOT_REINSTATED")
    assert len(done) == 1 and done[0].level == "INFO"
    assert done[0].detail == "basket check cleared, basket EMPTY, keeps its route: checked"
    # 그 뒤 호출에 응한다
    call(core, 1000)
    drive(core, "r1", lambda: core.robot_view("r1")["phase"] == "FILLING")


def test_the_waiting_path_keeps_route_goal_and_zones():
    core, _ = make({"r1": "P-1"})
    out = moving(core)
    core.set_basket_check("r1", True)
    finish(core, ("r1",), out)  # 받은 goal을 끝내고 멈춘다
    assert core.traffic._robots["r1"].goal is None
    before = core.traffic.robot_view("r1")
    assert before["held"] and before["destination"]
    assert core.reinstate("r1", "EMPTY", "checked") is True
    after = core.traffic.robot_view("r1")
    assert (after["held"], after["destination"]) == (before["held"], before["destination"])
    assert after["route"] == before["route"]
    # 받은 일을 그대로 이어 간다
    drive(core, "r1", lambda: core.robot_view("r1")["phase"] == "FILLING")


def test_a_moving_pode_is_refused_not_stopped():
    core, _ = make({"r1": "P-1"})
    moving(core)
    core.set_basket_check("r1", True)
    assert core.reinstate("r1", "EMPTY", "too early") is False
    assert core.last_reinstate_code == "NOT_STOPPED"
    assert core.last_reinstate_reason == "r1 is moving"
    assert core.traffic._robots["r1"].basket_check is True
    assert len(rejected(core.tick())) == 1


def test_a_pode_reporting_moving_is_refused_not_stopped():
    """fleet goal이 없어도 Pode가 주행 중이라 보고하면 NOT_STOPPED(F-18, Ruling F10)."""
    core, _ = make({"r1": "P-1"})
    core.set_basket_check("r1", True)
    report(core, "r1", "P-1", state="MOVING")
    assert core.reinstate("r1", "EMPTY", "too early") is False
    assert (core.last_reinstate_code, core.last_reinstate_reason) == ("NOT_STOPPED", "r1 is moving")
    assert core.traffic._robots["r1"].basket_check is True
    assert len(rejected(core.tick())) == 1


@pytest.mark.parametrize("state", [None, "LOCALIZING"])
def test_a_pode_not_on_the_map_yet_is_refused_not_ready(state):
    """보고가 없거나 LOCALIZING뿐인 Pode는 어디 있는지 모르니 확인 대기 길로 풀지 않는다(Ruling F10)."""
    core = FleetManager(SITE, load_params(), ["r1"], lambda: 0.0)
    if state:
        report(core, "r1", "P-1", state=state)
    core.on_order_board("RUN", [])
    core.set_basket_check("r1", True)
    assert core.reinstate("r1", "EMPTY", "checked") is False
    assert core.last_reinstate_code == "NOT_READY"
    assert core.last_reinstate_reason == "r1 is not on the map yet, wait until it reports"
    assert core.traffic._robots["r1"].basket_check is True
    out = core.tick()
    assert len(rejected(out)) == 1 and not events(out, "ROBOT_REINSTATED")


def test_a_faulted_waiting_pode_is_refused_until_it_is_cleared():
    core, _ = make({"r1": "P-1"})
    core.set_basket_check("r1", True)
    report(core, "r1", "P-1", state="ERROR")
    assert core.reinstate("r1", "EMPTY", "too early") is False
    assert core.last_reinstate_code == "NOT_READY"
    assert "clear it first" in core.last_reinstate_reason


def test_a_waiting_pode_out_of_contact_is_refused():
    """통신이 끊긴 Pode는 멈춰 있는지 알 수 없다."""
    core, now = make({"r1": "P-1"})
    core.set_basket_check("r1", True)
    now[0] += core.params.comm_timeout_s + 1.0
    core.tick()
    assert core.traffic.robot_view("r1")["comm"] == "COMM_LOST"
    assert core.reinstate("r1", "EMPTY", "checked") is False
    assert core.last_reinstate_code == "NOT_READY"
    assert "COMM_LOST" in core.last_reinstate_reason
    assert core.traffic._robots["r1"].basket_check is True


def test_an_isolated_pode_goes_the_old_way_and_loses_the_mark():
    core, _ = make({"r1": "P-1"})
    core.set_basket_check("r1", True)
    report(core, "r1", "P-1", state="ERROR")
    assert core.traffic.status_view("r1")["fault_reason"] == "ROBOT_ERROR"
    assert core.confirm_clear("r1", core.zones.held_by("r1"), "lifted") is not None
    before = core.traffic._robots["r1"]
    assert core.reinstate("r1", "EMPTY", "back") is True
    assert core.traffic._robots["r1"] is not before
    assert core.traffic._robots["r1"].basket_check is False
    done = events(core.tick(), "ROBOT_REINSTATED")
    assert len(done) == 1 and "on the map at its next report" in done[0].detail


def test_the_order_core_hears_the_basket_only_on_the_waiting_path(monkeypatch):
    def spied(core):
        heard = []
        real = core.orchestrator.on_basket_checked

        def spy(robot, basket):
            heard.append((robot, basket))
            real(robot, basket)
        monkeypatch.setattr(core.orchestrator, "on_basket_checked", spy)
        return heard

    core, _ = make({"r1": "P-1"})
    heard = spied(core)
    core.set_basket_check("r1", True)
    assert core.reinstate("r1", "EMPTY", "checked") is True
    assert heard == [("r1", "EMPTY")]

    core, _ = make({"r1": "P-1"})
    heard = spied(core)
    core.confirm_clear("r1", core.zones.held_by("r1"), "lifted")
    assert core.reinstate("r1", "EMPTY", "back") is True
    assert heard == []


def test_replay_gives_the_same_output(tmp_path, monkeypatch):
    lines = []
    core = FleetManager(SITE, load_params(), ["r1", "r2"], lambda: 0.0)
    core.record_to(lines.append)
    for robot, node in (("r1", "P-1"), ("r2", "P-2")):
        report(core, robot, node)
    core.on_order_board("RUN", [])
    recovered(core)
    core.set_basket_check("r1", True)
    core.set_basket_check("r2", True)
    core.tick()
    out = []
    assert core.reinstate("r1", "EMPTY", "refused while the hold is revived") is False
    assert core.reinstate("r2", "NONE", "waiting path") is True
    out += core.tick()
    core.confirm_clear("r1", core.zones.held_by("r1"), "lifted")
    assert core.reinstate("r1", "EMPTY", "isolated path, still refused") is False
    core.confirm_clear("r2", core.zones.held_by("r2"), "lifted")
    assert core.reinstate("r2", "EMPTY", "isolated path") is True
    out += core.tick()
    assert codes(out).count("ROBOT_REINSTATED") == 2
    assert not any("unrecordable" in line for line in lines)
    ins = [json.loads(line).get("in") for line in lines[1:]]
    assert "set_basket_check" in ins and ins.count("reinstate") == 4
    path = tmp_path / "run.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = _replay(path, monkeypatch)
    assert result.compared and result.same, (result.line, result.recorded, result.produced)


def test_recover_trips_says_whether_it_took_the_trips():
    """받아들였으면 True, 검사에 걸려 거절했으면 False (Ruling F11). 기록은 둘 다 남는다."""
    lines = []
    core = FleetManager(SITE, load_params(), ["r1"], lambda: 0.0)
    core.record_to(lines.append)
    assert core.recover_trips(frozenset({"T-1"}), (HELD_R1, HELD_R1)) is False  # 같은 건 두 번
    assert core.recover_trips(frozenset({"T-1"}), (HELD_R1,)) is True
    ins = [json.loads(line).get("in") for line in lines[1:]]
    assert ins.count("recover_trips") == 2


def test_on_order_board_says_whether_it_took_the_orders():
    """주문판을 받아들였으면 True. run_mode나 주문이 검사에 걸리면 False (Ruling F11)."""
    from fleet_core.common.commands import OrderRecord
    core = FleetManager(SITE, load_params(), ["r1"], lambda: 0.0)
    good = [OrderRecord("O-1", {"A": 1})]
    assert core.on_order_board("RUN", good) is True
    assert core.on_order_board("RUN", []) is True
    assert core.on_order_board("NOPE", good) is False
    assert core.on_order_board("RUN", good + good) is False  # 같은 주문 두 번


def _estop_while_filling():
    """r1이 O-001을 담는 중(담기 답을 기다림)에 비상정지가 걸린 매니저와 담기 목표 번호."""
    core, _ = make({"r1": "P-1"}, [O1])
    out = drive(core, "r1", lambda: core.robot_view("r1")["order"] == "O-001")
    goal = cmds(out, "FillCmd")[0].goal_id
    core.set_estop(True)
    core.tick()
    core.set_basket_check("r1", True)
    return core, goal


@pytest.mark.parametrize("button, placed", [("requeue_trip", {}), ("force_ship", {"A": 1})])
def test_reinstate_refused_with_estop_hold(button, placed):
    core, goal = _estop_while_filling()
    # 판단 전(담기 답을 기다림): 묶인 주문을 말없이 버리지 않게 거절
    assert core.orchestrator._robots["r1"].asked == "fill"
    assert core.reinstate("r1", "EMPTY", "before the arm answer") is False
    assert core.last_reinstate_code == "ORDER_STATE"
    assert "estop hold" in core.last_reinstate_reason
    assert core.orchestrator.order_of("r1") == "O-001"
    # 판단 뒤: 떨어진 ESTOP 보류가 남은 동안 거절
    core.on_fill_result(goal, False, placed, {}, "ESTOP")
    core.tick()
    assert core.orchestrator._detached["O-001"].reason == "ESTOP"
    assert core.has_revived_hold("r1")
    assert core.reinstate("r1", "EMPTY", "hold left") is False
    assert "estop hold" in core.last_reinstate_reason
    # 양성 대조: 보류를 버튼으로 정리하고 답이 오면 받는다
    if button == "force_ship":
        assert core.force_ship("O-001") == (True, "")
    else:
        assert core.on_trip_command(button, "O-001") == (True, "", "")
    assert core.reinstate("r1", "EMPTY", "before the answer") is False
    core.on_report_applied("O-001", "APPLIED")
    assert not core.has_revived_hold("r1")
    assert core.reinstate("r1", "EMPTY", "checked") is True
    assert core.last_reinstate_code == "" and core.traffic._robots["r1"].basket_check is False
    out = core.tick()
    assert len(events(out, "ROBOT_REINSTATED")) == 1


def test_a_waiting_pode_without_an_estop_hold_is_taken_at_once():
    # 음성 대조: 정지 중이라도 보류가 없는 확인 대기 Pode는 처음부터 받는다
    core, _ = make({"r1": "P-1"})
    core.orchestrator.on_estop()
    core.tick()
    core.set_basket_check("r1", True)
    assert not core.has_revived_hold("r1")
    assert core.reinstate("r1", "EMPTY", "checked") is True
    assert len(events(core.tick(), "ROBOT_REINSTATED")) == 1
