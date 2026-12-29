"""[수동 출고 완료] fleet 몫 (RQ-F8): 접수 판단, 교환 멈춤, 늦은 결과 버리기, Pode 풀기 한 번."""
import importlib.util
import sys
from pathlib import Path

from core_helpers import cmds, codes
from fleet_core.common.commands import (
    MANUAL_SHIP_DONE,
    ArmFault,
    ArmSwapResult,
    ManualShipReleaseCmd,
)
from fleet_core.orders.orchestrator import OrderOrchestrator
from test_manager import O1, O2, SITE, drive, finish, make, report

REPLAY = Path(__file__).parents[3] / "tools" / "replay.py"


def _handler(core, answer=(True, "", "")):
    """주문 쪽 자리에 넣는 가짜 on_manual_ship: 부른 로봇을 남긴다."""
    asked = []

    def handler(robot):
        asked.append(robot)
        return answer
    core.orchestrator.on_manual_ship = handler
    return asked


def _spy(core):
    """주문 쪽이 받은 팔 보고."""
    seen = []
    real = core.orchestrator.on_arm_report

    def spy(report_):
        seen.append(report_)
        real(report_)
    core.orchestrator.on_arm_report = spy
    return seen


def _at_outbound():
    """채운 바구니로 출고 도크에 닿아 교환 목표가 나간 코어. (코어, 시계, 교환 목표 번호)."""
    core, now = make({"r1": "P-1"}, [O1])
    core.on_arm_state("arm_ship", "IDLE", "", False, "s1", True)
    out = drive(core, "r1", lambda: core.robot_view("r1")["order"] == "O-001")
    core.on_fill_result(cmds(out, "FillCmd")[0].goal_id, True, {"A": 1}, {}, "")
    out = drive(core, "r1", lambda: core.arm.swap_running("r1"))
    assert core.traffic.robot_view("r1")["node"] == SITE.stations["OUTBOUND"].dock
    return core, now, cmds(out, "SwapCmd")[-1].goal_id


def _swap_failed(core, now, goal):
    """교환을 재시도 한도 넘게 실패시켜 SWAP_FAILED로 끝낸다."""
    seen = []
    for _ in range(core.params.move_retry_limit + 1):
        core.on_swap_result(goal, False, False, False, "GRIP")
        now[0] += core.params.arm_retry_wait_s
        report(core, "r1", "O", "DOCKED")
        out = core.tick()
        seen += out
        swaps = cmds(out, "SwapCmd")
        if swaps:
            goal = swaps[0].goal_id
    assert "SWAP_FAILED" in codes(seen)
    assert not core.arm.swap_running("r1")


# ---- 접수 판단 ----
def test_without_the_order_side_it_is_not_implemented_and_nothing_stops():
    core, _, goal = _at_outbound()
    core.orchestrator.on_manual_ship = None   # 주문 쪽이 아직 없는 꼴
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1") == (False, "NOT_IMPLEMENTED", "주문 쪽 미구현")
    assert not core.arm.in_manual_ship("r1")


def test_an_unknown_robot_is_unknown_target():
    core, _ = make({"r1": "P-1"})
    _handler(core)
    assert core.on_manual_ship("r9")[:2] == (False, "UNKNOWN_TARGET")


def test_a_pode_away_from_outbound_is_order_state():
    core, _ = make({"r1": "P-1"})
    asked = _handler(core)
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    accepted, reason, detail = core.on_manual_ship("r1")
    assert (accepted, reason) == (False, "ORDER_STATE") and "P-1" in detail
    assert asked == []
    assert codes(core.tick()).count("INPUT_REJECTED") == 1


def test_a_pode_on_the_outbound_queue_spot_is_taken():
    core, _ = make({"r1": "O_Q"})
    asked = _handler(core)
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1") == (True, "", "")
    assert asked == ["r1"]


def test_a_healthy_locked_arm_without_a_failed_swap_is_not_ready():
    core, _, _ = _at_outbound()
    asked = _handler(core)
    accepted, reason, detail = core.on_manual_ship("r1")
    assert (accepted, reason) == (False, "NOT_READY") and "arm_ship" in detail
    assert asked == [] and core.arm.swap_running("r1")


def test_an_arm_in_error_is_taken():
    core, _, _ = _at_outbound()
    asked = _handler(core)
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1") == (True, "", "")
    assert asked == ["r1"] and core.arm.in_manual_ship("r1")


def test_a_released_lock_is_taken():
    core, _, _ = _at_outbound()
    _handler(core)
    core.on_arm_state("arm_ship", "IDLE", "", False, "s1", False)
    assert core.on_manual_ship("r1")[0]


def test_after_a_failed_swap_it_is_taken_even_when_the_arm_is_idle_and_locked_again():
    core, now, goal = _at_outbound()
    _swap_failed(core, now, goal)
    core.on_arm_state("arm_ship", "IDLE", "", False, "s1", True)
    _handler(core)
    assert core.on_manual_ship("r1") == (True, "", "")


def test_a_refusal_from_the_order_side_stops_nothing():
    core, _, _ = _at_outbound()
    _handler(core, (False, "ORDER_STATE", "no trip"))
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1") == (False, "ORDER_STATE", "no trip")
    assert not core.arm.in_manual_ship("r1")
    assert codes(core.tick()).count("INPUT_REJECTED") == 1


def test_a_second_manual_ship_on_the_same_pode_is_not_ready():
    core, _, _ = _at_outbound()
    asked = _handler(core)
    core.on_arm_state("arm_ship", "IDLE", "", False, "s1", False)
    assert core.on_manual_ship("r1")[0]
    assert core.on_manual_ship("r1")[:2] == (False, "NOT_READY")
    assert asked == ["r1"]


# ---- 교환 멈춤과 늦은 결과 ----
def test_the_running_swap_is_canceled_no_new_swap_and_its_late_result_is_dropped():
    core, now, goal = _at_outbound()
    seen = _spy(core)
    _handler(core)
    core.on_arm_state("arm_ship", "IDLE", "", False, "s1", False)
    assert core.on_manual_ship("r1")[0]
    out = core.tick()
    assert [c.goal_id for c in cmds(out, "CancelCmd")] == [goal]
    assert core.arm.swap_running("r1"), "취소 확인까지 기다린다"
    core.on_swap_result(goal, True, True, True)
    out = core.tick()
    assert not [r for r in seen if isinstance(r, ArmSwapResult)]
    assert "ARM_LATE_RESULT" in codes(out)
    assert core.robot_view("r1")["basket"] == "FULL", "주문 쪽 바구니를 덮어쓰지 않는다"
    for _ in range(3):
        now[0] += core.params.arm_retry_wait_s
        report(core, "r1", "O", "DOCKED")
        out = core.tick()
        assert not cmds(out, "SwapCmd") and "SWAP_RETRY" not in codes(out)


def test_a_cancel_never_confirmed_keeps_the_pode_until_the_arm_restarts():
    core, now, _ = _at_outbound()
    seen = _spy(core)
    _handler(core)
    core.on_arm_state("arm_ship", "IDLE", "", False, "s1", False)
    assert core.on_manual_ship("r1")[0]
    core.tick()
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    now[0] += core.params.arm_cancel_wait_s + core.params.robot_timeout_settle_s + 1.0
    assert MANUAL_SHIP_DONE not in codes(core.tick())
    assert core.arm.swap_running("r1"), "확인 없이 시간만으로는 끝내지 않는다"
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", False)
    assert MANUAL_SHIP_DONE not in codes(core.tick()) and core.arm.swap_running("r1")
    assert not [r for r in seen if isinstance(r, ArmFault)]
    # 팔 재시작(boot_id 바뀜)은 목표가 사라졌다는 확인이다
    core.on_arm_state("arm_ship", "IDLE", "", False, "s2", True)
    out = core.tick()
    assert not core.arm.swap_running("r1")
    assert codes(out).count(MANUAL_SHIP_DONE) == 1


def test_a_swap_lost_to_an_arm_error_before_the_command_is_still_waited_for():
    core, _, goal = _at_outbound()
    _handler(core)
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1")[0]
    out = core.tick()
    assert [c.goal_id for c in cmds(out, "CancelCmd")] == [goal]
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert MANUAL_SHIP_DONE not in codes(core.tick()) and core.arm.swap_running("r1")
    core.on_swap_result(goal, False, False, False, "CANCELED")
    assert codes(core.tick()).count(MANUAL_SHIP_DONE) == 1


def test_a_held_swap_lost_to_an_arm_error_is_not_waited_for_since_it_was_never_sent():
    """RQ-F2 · RQ-F8: 노드가 들고 있던(팔에 보낸 적 없는) 교환은 결과가 올 수 없으니 기다리지 않는다."""
    core, _, goal = _at_outbound()
    _handler(core)
    core.on_arm_goal_held(goal, True)  # 출고 팔이 모드를 보고하기 전이라 노드가 들고 있다
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert not core.arm.swap_running("r1")
    assert core.on_manual_ship("r1")[0]
    out = core.tick()
    assert goal not in [c.goal_id for c in cmds(out, "CancelCmd")], "nothing was sent to cancel"
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert codes(core.tick()).count(MANUAL_SHIP_DONE) == 1


def test_a_swap_lost_to_an_arm_error_ends_with_an_arm_restart():
    core, _, _ = _at_outbound()
    _handler(core)
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1")[0]
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert MANUAL_SHIP_DONE not in codes(core.tick())
    core.on_arm_state("arm_ship", "IDLE", "", False, "s2", True)
    assert codes(core.tick()).count(MANUAL_SHIP_DONE) == 1


def test_a_stale_release_does_not_free_a_later_manual_ship_with_no_trip_bound():
    core, _, goal = _at_outbound()
    _handler(core)
    trip = ["O-001"]
    core.orchestrator.order_of = lambda robot: trip[0]
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    core.on_swap_result(goal, False, False, False, "ABORTED")
    assert core.on_manual_ship("r1")[0]
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert codes(core.tick()).count(MANUAL_SHIP_DONE) == 1
    trip[0] = ""
    assert core.on_manual_ship("r1")[0]
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert MANUAL_SHIP_DONE not in codes(core.tick()) and core.arm.in_manual_ship("r1")
    core._route(ManualShipReleaseCmd("r1", "O-002", "SHIPPED"))
    assert codes(core.tick()).count(MANUAL_SHIP_DONE) == 1


def test_a_stale_release_of_an_earlier_trip_does_not_free_a_later_manual_ship():
    core, _, goal = _at_outbound()
    _handler(core)
    trip = ["O-001"]
    core.orchestrator.order_of = lambda robot: trip[0]
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    core.on_swap_result(goal, False, False, False, "ABORTED")
    assert core.on_manual_ship("r1")[0]
    core.tick()
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert codes(core.tick()).count(MANUAL_SHIP_DONE) == 1
    trip[0] = "O-002"
    assert core.on_manual_ship("r1")[0]
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert MANUAL_SHIP_DONE not in codes(core.tick()) and core.arm.in_manual_ship("r1")
    core._route(ManualShipReleaseCmd("r1", "O-002", "PARTIAL"))
    done = [e for e in cmds(core.tick(), "EventOut") if e.code == MANUAL_SHIP_DONE]
    assert [e.detail for e in done] == ["O-002 PARTIAL"]


# ---- Pode 풀기 ----
def test_the_release_waits_for_the_swap_then_frees_the_pode_once():
    core, now, goal = _at_outbound()
    _handler(core)
    core.on_arm_state("arm_ship", "IDLE", "", False, "s1", False)
    assert core.on_manual_ship("r1")[0]
    core.tick()
    released = []
    real = core.traffic.end_manual_hold
    core.traffic.end_manual_hold = lambda robot: released.append(robot) or real(robot)
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert released == [] and MANUAL_SHIP_DONE not in codes(core.tick())
    core.on_swap_result(goal, False, False, False, "CANCELED")
    out = core.tick()
    done = [e for e in cmds(out, "EventOut") if e.code == MANUAL_SHIP_DONE]
    assert [(e.level, e.robot, e.detail) for e in done] == [("INFO", "r1", "O-001 SHIPPED")]
    assert released == ["r1"] and not core.arm.in_manual_ship("r1")
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    out = core.tick()
    assert MANUAL_SHIP_DONE not in codes(out) and released == ["r1"]


def test_the_released_pode_leaves_the_outbound_dock_for_a_wait_spot():
    core, _, goal = _at_outbound()
    _handler(core)
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1")[0]
    for _ in range(5):
        report(core, "r1", "O", "DOCKED")
        core.tick()
    assert core.traffic.robot_view("r1")["node"] == "O", "풀기 전에는 그 자리에 둔다"
    core.on_swap_result(goal, False, False, False, "CANCELED")
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    out = drive(core, "r1", lambda: core.traffic.robot_view("r1")["node"] in SITE.parking)
    assert codes(out).count(MANUAL_SHIP_DONE) == 1
    assert "O" not in core.traffic.robot_view("r1")["nodes"]


def test_a_release_for_a_pode_not_in_manual_ship_does_nothing():
    core, _, _ = _at_outbound()
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert MANUAL_SHIP_DONE not in codes(core.tick())
    assert core.arm.swap_running("r1")


def test_the_new_input_is_recorded_and_plays_back_the_same(tmp_path, monkeypatch):
    def handler(self, robot):
        self._out.append(ManualShipReleaseCmd(robot, self.order_of(robot), "SHIPPED"))
        return True, "", ""
    monkeypatch.setattr(OrderOrchestrator, "on_manual_ship", handler, raising=False)
    lines = []
    core, goal = _recorded_at_outbound(lines)
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1") == (True, "", "")
    core.on_swap_result(goal, False, False, False, "CANCELED")
    out = core.tick()
    assert codes(out).count(MANUAL_SHIP_DONE) == 1
    core.on_report_applied("O-001", "APPLIED")
    assert any('"in": "on_report_applied"' in line for line in lines)
    assert any('"in": "on_manual_ship"' in line for line in lines)
    assert any('"inside": "ManualShipReleaseCmd"' in line for line in lines)
    path = tmp_path / "run.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    spec = importlib.util.spec_from_file_location("replay_tool", REPLAY)
    tool = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, tool)
    spec.loader.exec_module(tool)
    result = tool.replay(path)
    assert result.compared and result.same, (result.line, result.recorded, result.produced)


def _recorded_at_outbound(lines):
    from fleet_core.common.params import load_params
    from fleet_core.manager import FleetManager
    now = [0.0]
    core = FleetManager(SITE, load_params(), ["r1"], lambda: now[0])
    core.record_to(lines.append)
    report(core, "r1", "P-1")
    core.on_order_board("RUN", [O1])
    core.on_arm_state("arm_ship", "IDLE", "", False, "s1", True)
    out = drive(core, "r1", lambda: core.robot_view("r1")["order"] == "O-001")
    core.on_fill_result(cmds(out, "FillCmd")[0].goal_id, True, {"A": 1}, {}, "")
    out = drive(core, "r1", lambda: core.arm.swap_running("r1"))
    return core, cmds(out, "SwapCmd")[-1].goal_id


def test_a_result_landing_right_after_the_wait_ends_still_ends_the_swap():
    core, now, goal = _at_outbound()
    now[0] += core.params.swap_timeout_s + 1.0
    core.tick()  # 시간 초과: 취소하고 결과를 기다린다
    now[0] += core.params.robot_timeout_settle_s + 1.0
    core.on_swap_result(goal, False, False, False, "CANCELED")  # 틱보다 먼저 온 결과
    assert not core.arm.swap_running("r1")


def test_late_releases_of_any_earlier_trip_are_dropped_but_empty_ids_are_not():
    core, _, goal = _at_outbound()
    _handler(core)
    trip = ["O-001"]
    core.orchestrator.order_of = lambda robot: trip[0]
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    core.on_swap_result(goal, False, False, False, "ABORTED")
    for done in ("O-001", "O-002"):
        trip[0] = done
        assert core.on_manual_ship("r1")[0]
        core._route(ManualShipReleaseCmd("r1", done, "SHIPPED"))
        assert codes(core.tick()).count(MANUAL_SHIP_DONE) == 1
    trip[0] = ""
    assert core.on_manual_ship("r1")[0]
    core._route(ManualShipReleaseCmd("r1", "O-001", "SHIPPED"))
    assert MANUAL_SHIP_DONE not in codes(core.tick())
    core._route(ManualShipReleaseCmd("r1", "", "SHIPPED"))
    assert codes(core.tick()).count(MANUAL_SHIP_DONE) == 1
    assert core.on_manual_ship("r1")[0]
    core._route(ManualShipReleaseCmd("r1", "", "SHIPPED"))
    assert codes(core.tick()).count(MANUAL_SHIP_DONE) == 1


# ---- 진짜 주문 코어와 함께: 접수 때 붙잡기, 승인 · 교환 끝 뒤 호출 거두고 대기 자리로 (C-05) ----
MOVES = ("MoveOrderCmd", "MoveCmd", "RetreatCmd", "DockCmd")
ITEMS = {"O-001": {"A": 1}, "O-002": {"B": 1}}


def _moves(out, robot):
    """robot에 나간 이동 · 물러나기 · 도킹 명령."""
    return [c for name in MOVES for c in cmds(out, name) if c.robot == robot]


def _done_for(out, robot):
    return [e for e in cmds(out, "EventOut") if e.code == MANUAL_SHIP_DONE and e.robot == robot]


def _dispatch_results(core):
    """주문 쪽이 받은 배차 결과 (goal, 성공, 로봇, 까닭)."""
    seen = []
    real = core.orchestrator.on_dispatch_result

    def spy(goal_id, success, robot_id, reason=""):
        seen.append((goal_id, success, robot_id, reason))
        real(goal_id, success, robot_id, reason)
    core.orchestrator.on_dispatch_result = spy
    return seen


def _run(core, robots, until, limit=300):
    """drive와 같되 담기 명령도 바로 성공시킨다. 지나온 출력을 돌려준다."""
    filled = core.__dict__.setdefault("_test_filled", set())
    seen = []
    for _ in range(limit):
        out = core.tick()
        seen += out
        finish(core, robots, out)
        for c in cmds(out, "FillCmd"):
            if c.goal_id not in filled:
                filled.add(c.goal_id)
                core.on_fill_result(c.goal_id, True, dict(ITEMS[c.order_id]), {}, "")
        if until():
            return seen
    raise AssertionError(f"not reached: {[core.traffic.robot_view(r) for r in robots]}")


def _queued_behind_the_dock():
    """r2가 O-001로 출고 도크에서 교환 중이고, r1이 O-002를 담아 O_Q에서 도크 차례를 기다린다.

    (코어, 시계, r2 교환 목표 번호)."""
    core, now = make({"r1": "P-1", "r2": "P-2"}, [O1, O2])
    core.on_arm_state("arm_ship", "IDLE", "", False, "s1", True)
    seen = _run(core, ("r1", "r2"), lambda: core.arm.swap_running("r2"))
    goal = cmds(seen, "SwapCmd")[-1].goal_id
    _run(core, ("r1",), lambda: core.traffic.robot_view("r1")["node"] == "O_Q"
         and not core.traffic.robot_view("r1")["base"])
    assert core.robot_view("r2")["order"] == "O-001" and core.traffic.robot_view("r2")["node"] == "O"
    assert core.robot_view("r1")["order"] == "O-002" and core.robot_view("r1")["basket"] == "FULL"
    return core, now, goal


def test_case1_take_full_failure_ships_after_approval_and_frees_once():
    core, now, goal = _at_outbound()
    _swap_failed(core, now, goal)                       # TAKE_FULL 실패 → ArmFault 보류
    assert core.on_manual_ship("r1") == (True, "", "O-001 SHIPPED")
    out = core.tick()
    assert [c.status for c in cmds(out, "ReportOrderCmd")] == ["SHIPPED"]
    assert MANUAL_SHIP_DONE not in codes(out)
    core.on_report_applied("O-001", "APPLIED")
    out = core.tick()
    assert codes(out).count(MANUAL_SHIP_DONE) == 1
    assert core.robot_view("r1")["basket"] == "EMPTY"
    for _ in range(3):
        now[0] += core.params.arm_retry_wait_s
        assert MANUAL_SHIP_DONE not in codes(core.tick())


def test_while_waiting_no_swap_and_no_second_report():
    core, now, goal = _at_outbound()
    _swap_failed(core, now, goal)
    assert core.on_manual_ship("r1")[0]
    core.tick()
    for _ in range(5):
        now[0] += core.params.arm_retry_wait_s
        report(core, "r1", "O", "DOCKED")
        out = core.tick()
        assert not cmds(out, "SwapCmd") and not cmds(out, "ReportOrderCmd")
        assert not _moves(out, "r1")
        assert core.traffic.robot_view("r1")["node"] == "O"


def test_a_db_error_keeps_the_pode_until_the_answer_then_frees_once():
    core, now, goal = _at_outbound()
    _swap_failed(core, now, goal)
    assert core.on_manual_ship("r1")[0]
    core.tick()
    # 브리지 DB_ERROR: 승인 입력이 오지 않는 동안 시간을 길게 넘긴다
    for _ in range(10):
        now[0] += core.params.swap_timeout_s
        report(core, "r1", "O", "DOCKED")
        out = core.tick()
        assert MANUAL_SHIP_DONE not in codes(out) and not _moves(out, "r1")
        assert core.traffic.robot_view("r1")["node"] == "O"
    core.on_report_applied("O-001", "APPLIED")
    out = drive(core, "r1", lambda: core.traffic.robot_view("r1")["node"] in SITE.parking)
    assert len(_done_for(out, "r1")) == 1


def test_a_late_report_answer_also_frees():
    core, now, goal = _at_outbound()
    _swap_failed(core, now, goal)
    assert core.on_manual_ship("r1")[0]
    core.tick()
    core.on_report_applied("O-001", "LATE_REPORT")
    out = drive(core, "r1", lambda: core.traffic.robot_view("r1")["node"] in SITE.parking)
    assert [e.detail for e in _done_for(out, "r1")] == ["O-001 SHIPPED"]


def test_a_duplicate_after_a_lost_answer_frees_once():
    core, now, goal = _at_outbound()
    _swap_failed(core, now, goal)
    assert core.on_manual_ship("r1")[0]
    core.tick()
    core.on_report_applied("O-001", "DUPLICATE")
    first = core.tick()
    core.on_report_applied("O-001", "DUPLICATE")   # 앞 답을 잃어 같은 끝 보고를 다시 보낸 답
    out = drive(core, "r1", lambda: core.traffic.robot_view("r1")["node"] in SITE.parking, first)
    assert len(_done_for(first + out, "r1")) == 1


def test_a_pode_on_the_queue_stays_while_the_dock_frees_then_goes_to_park():
    core, _, swap = _queued_behind_the_dock()
    results = _dispatch_results(core)
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)   # 출고 팔 장애: r2 교환이 멈춤
    assert core.on_manual_ship("r1") == (True, "", "O-002 SHIPPED")  # 경우 2: 줄 자리의 Pode
    assert core.on_manual_ship("r2") == (True, "", "O-001 SHIPPED")
    core.tick()
    core.on_swap_result(swap, False, False, False, "CANCELED")
    core.on_report_applied("O-001", "APPLIED")
    # 도크가 빈다: r2는 대기 자리로, r1은 O_Q에 그대로
    out = _run(core, ("r1", "r2"), lambda: core.traffic.robot_view("r2")["node"] in SITE.parking)
    assert len(_done_for(out, "r2")) == 1
    for _ in range(20):
        tick = core.tick()
        out += tick
        finish(core, ("r1", "r2"), tick)
    assert not _moves(out, "r1"), "승인 전에는 도크로 가는 goal이 없다"
    assert core.traffic.robot_view("r1")["node"] == "O_Q"
    assert "O" not in core.traffic.robot_view("r1")["nodes"]
    assert not _done_for(out, "r1")
    assert not [r for r in results if r[2] == "r1" and r[1]], "도크에 닿지 않았다"
    # 승인: 출고 호출을 거두고(CANCELED) 대기 자리로
    core.on_report_applied("O-002", "APPLIED")
    nodes, phases, out = set(), set(), []
    for _ in range(300):
        tick = core.tick()
        out += tick
        finish(core, ("r1", "r2"), tick)
        view = core.traffic.robot_view("r1")
        nodes.add(view["node"])
        phases.add(view["phase"])
        if view["node"] in SITE.parking and view["phase"] == "PARKED":
            break
    assert [e.detail for e in _done_for(out, "r1")] == ["O-002 SHIPPED"]
    assert [r[3] for r in results if r[2] == "r1"] == ["CANCELED"]
    assert "TO_PARK" in phases and "O" not in nodes
    assert core.traffic.robot_view("r1")["node"] in SITE.parking


def test_a_pode_already_heading_to_the_dock_stops_there_and_leaves_after_approval():
    core, _, swap = _queued_behind_the_dock()
    results = _dispatch_results(core)
    core.on_swap_result(swap, True, True, True)          # r2 교환이 끝나 도크를 떠난다
    for _ in range(100):
        out = core.tick()
        finish(core, ("r2",), out)
        going = _moves(out, "r1")
        if going:
            break
    assert going and going[-1].base[-1].end_node == "O", "r1에 도크로 가는 goal이 나갔다"
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1") == (True, "", "O-002 SHIPPED")
    finish(core, ("r1",), going)                         # 하던 goal은 그대로 마친다
    out = []
    for _ in range(20):
        tick = core.tick()
        out += tick
        finish(core, ("r1", "r2"), tick)
    assert core.traffic.robot_view("r1")["node"] == "O", "도크에 닿아 거기서 기다린다"
    assert not _moves(out, "r1") and not cmds(out, "SwapCmd")
    assert not _done_for(out, "r1")
    core.on_report_applied("O-002", "APPLIED")
    out = drive(core, "r1", lambda: core.traffic.robot_view("r1")["node"] in SITE.parking)
    assert [e.detail for e in _done_for(out, "r1")] == ["O-002 SHIPPED"]
    assert [r[3] for r in results if r[2] == "r1"] == ["CANCELED"]


def test_put_empty_with_the_db_answer_pending_waits_for_it():
    core, now, goal = _at_outbound()
    seen = []
    for _ in range(core.params.move_retry_limit + 1):   # 찬 바구니는 뺐고 빈 바구니 놓기가 한도 넘게 실패
        core.on_swap_result(goal, False, True, False, "GRIP")
        now[0] += core.params.arm_retry_wait_s
        report(core, "r1", "O", "DOCKED")
        out = core.tick()
        seen += out
        swaps = cmds(out, "SwapCmd")
        if swaps:
            goal = swaps[0].goal_id
    assert [c.status for c in cmds(seen, "ReportOrderCmd")] == ["SHIPPED"], "끝 보고가 이미 나감"
    assert not core.arm.swap_running("r1")
    assert core.on_manual_ship("r1") == (True, "", "O-001 SHIPPED pending")
    out = core.tick()
    assert not cmds(out, "ReportOrderCmd") and MANUAL_SHIP_DONE not in codes(out)
    core.on_report_applied("O-001", "APPLIED")
    out = drive(core, "r1", lambda: core.traffic.robot_view("r1")["node"] in SITE.parking)
    assert [e.detail for e in _done_for(out, "r1")] == ["O-001 SHIPPED"]


def test_clearing_a_pending_pode_then_reinstating_leaves_no_hold():
    core, now, goal = _at_outbound()
    _swap_failed(core, now, goal)
    assert core.on_manual_ship("r1")[0]
    core.tick()
    assert core.traffic._robots["r1"].manual_hold
    assert core.confirm_clear("r1", core.zones.held_by("r1"), "lifted") is not None
    assert not core.traffic._robots["r1"].manual_hold
    assert core.reinstate("r1", "EMPTY", "back")
    core.tick()
    assert not core.traffic._robots["r1"].manual_hold
    core.on_report_applied("O-001", "APPLIED")
    out = core.tick()
    assert MANUAL_SHIP_DONE not in codes(out) and not cmds(out, "ArmResetCmd")
    assert not core.traffic._robots["r1"].manual_hold


def test_an_isolated_pending_pode_keeps_its_hold_until_it_is_cleared_and_reinstated():
    """격리는 수동 출고 붙잡기를 풀지 않는다(12-10 사용자 정함). 치움 · 다시 투입에서만 푼다."""
    core, _, swap = _queued_behind_the_dock()
    core.on_arm_state("arm_ship", "ERROR", "E", False, "s1", True)
    assert core.on_manual_ship("r1")[0] and core.on_manual_ship("r2")[0]
    core.tick()
    report(core, "r1", "O_Q", "ERROR")                   # 승인 대기 중 r1이 ERROR를 보고해 격리됨
    out = core.tick()
    assert "ROBOT_ISOLATED" in codes(out)
    assert core.traffic._robots["r1"].manual_hold and core.arm.in_manual_ship("r1")
    # 도크를 비우고 r1 건의 승인까지 와도 r1은 그대로
    core.on_swap_result(swap, False, False, False, "CANCELED")
    core.on_report_applied("O-001", "APPLIED")
    out = _run(core, ("r1", "r2"), lambda: core.traffic.robot_view("r2")["node"] in SITE.parking)
    core.on_report_applied("O-002", "APPLIED")
    for _ in range(20):
        tick = core.tick()
        out += tick
        finish(core, ("r1", "r2"), tick)
    assert not _moves(out, "r1") and not _done_for(out, "r1")
    assert core.traffic.robot_view("r1")["node"] == "O_Q"
    assert core.traffic._robots["r1"].manual_hold
    assert core.confirm_clear("r1", core.zones.held_by("r1"), "lifted") is not None
    assert not core.traffic._robots["r1"].manual_hold
    assert core.reinstate("r1", "EMPTY", "back")
    out = core.tick()
    assert not core.traffic._robots["r1"].manual_hold and not core.arm.in_manual_ship("r1")
    assert not _done_for(out, "r1")
