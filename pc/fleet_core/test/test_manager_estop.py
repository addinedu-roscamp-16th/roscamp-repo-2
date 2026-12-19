"""비상정지 매니저 입력(ES-09, TT-120 Task 5).

`set_estop(True | None | False)`는 기록 · 재생되는 매니저 입력이다. 정지(True)는 주문 코어 → 교통 층 순으로
걸고, 아직 `tick()`이 내보내지 않은 goal(이동 · 물러나기 · 도킹 · 담기 · 교환)을 버린다(Critical 1).
값 모름(None)은 새 goal · 팔 goal을 막기만 하고, 해제(False)는 막음을 푼다. 해제 때 바구니 확인 대기
Pode는 제자리에서 기다리고 빈 바구니도 받으러 가지 않는다(`_checking`). `hold_robots()`는 해제 때 확인
대기로 둘 Pode(판단 전 포함, Critical 3), `switch_waits()`는 전환 리셋을 미룰 까닭(Critical 2)이다.

fleet에는 StandBox 클라이언트가 없다: `grep -rn StandBox pc/fleet_core pc/fleet_manager`는 계약 시험의
액션 목록(test_contract.py) 한 곳뿐이라 StandBox 결과의 셈 제외는 해당 없음.
"""
import json

import pytest
from core_helpers import codes
from fleet_core.common.commands import (
    HELD,
    PARTIAL,
    SHIPPED,
    DockCmd,
    FillCmd,
    MoveCmd,
    MoveOrderCmd,
    OpenTripIn,
    OrderRecord,
    ReportOrderCmd,
    ReportTripCmd,
    RetreatCmd,
    SwapCmd,
)
from fleet_core.common.params import load_params
from fleet_core.manager import FleetManager
from test_manager import O1, O2, SITE, finish, report, report_at
from test_manager_recovery import _replay
from test_zone_estop import V7_SPOTS
from zone_harness import Harness

GOALS = (MoveCmd, MoveOrderCmd, DockCmd, RetreatCmd)
ARM_GOALS = (FillCmd, SwapCmd)


# ---- 도우미 ----

def recorded(nodes, orders=()):
    """입력을 처음부터 기록하는 매니저. (코어, 시각, 기록 줄)."""
    now, lines = [0.0], []
    core = FleetManager(SITE, load_params(), list(nodes), lambda: now[0])
    core.record_to(lines.append)
    for robot, node in nodes.items():
        report(core, robot, node)
    core.on_order_board("RUN", list(orders))
    return core, now, lines


def inside(lines, kind, since=0):
    """기록 줄 가운데 코어 사이로 오간 kind 항목(since번째 줄부터)."""
    return [e for e in map(json.loads, lines[1 + since:]) if e.get("inside") == kind]


def holds(out, reason="ESTOP"):
    return [c for c in out if isinstance(c, ReportOrderCmd) and c.status == HELD
            and c.hold_reason == reason]


def finals(out):
    return [c for c in out if isinstance(c, ReportOrderCmd) and c.status in (SHIPPED, PARTIAL)]


def of(out, kinds, robot=None):
    return [c for c in out if isinstance(c, kinds) and (robot is None or c.robot == robot)]


def serve(core, robots, out):
    """finish에 더해 받은 담기는 전부 담았다고, 교환은 성공했다고 곧바로 답한다."""
    finish(core, robots, out)
    for c in out:
        if isinstance(c, FillCmd) and c.robot in robots:
            core.on_fill_result(c.goal_id, True, dict(c.items), {}, "")
        elif isinstance(c, SwapCmd) and c.robot in robots:
            core.on_swap_result(c.goal_id, True, c.take_full, c.put_empty, "")


def run(core, robots, until, limit=300, first=()):
    """관제를 돌리며 robots의 이동 · 도킹 · 팔 일을 끝낸다. until이 참이 되면 그동안의 출력을 돌려준다."""
    robots = (robots,) if isinstance(robots, str) else tuple(robots)
    seen = list(first)
    serve(core, robots, first)
    for _ in range(limit):
        if until():
            return seen
        out = core.tick()
        seen += out
        serve(core, robots, out)
    raise AssertionError(f"not reached: {[core.robot_view(r) for r in robots]}")


def ticks(core, n=5, robot="r1", node=None, state="IDLE"):
    """n번 돈다. node를 주면 돌 때마다 robot이 그 자리에서 보고한다(통신 끊김 없이)."""
    out = []
    for _ in range(n):
        if node is not None:
            report(core, robot, node, state)
        out += core.tick()
    return out


def until_goal(core, robot, kind, want=lambda c: True, limit=300):
    """robot(이름 하나 또는 여럿)이 kind goal(want에 맞는 것)을 받을 때까지 돌리고, 그 goal은 끝내지
    않고 돌려준다. 그동안 robot의 다른 일은 serve로 끝낸다."""
    robots = (robot,) if isinstance(robot, str) else tuple(robot)
    seen = []
    for _ in range(limit):
        out = core.tick()
        seen += out
        hit = [c for c in of(out, kind) if c.robot in robots and want(c)]
        if hit:
            serve(core, robots, [c for c in out if c is not hit[0]])
            return hit[0], seen
        serve(core, robots, out)
    raise AssertionError(f"no {kind}: {core.robot_view(robot)}")


def filling(orders=(O1,), nodes=None):
    """r1이 O-001을 담는 중(담기 goal이 나가 답을 기다림). (코어, 시각, 기록, 담기 goal, 그동안의 출력)."""
    core, now, lines = recorded(nodes or {"r1": "P-1"}, orders)
    fill, seen = until_goal(core, "r1", FillCmd)
    assert core.orchestrator._robots["r1"].asked == "fill"
    assert core.orchestrator.order_of("r1") == "O-001"
    return core, now, lines, fill, seen


def docking_out(core, robot="r1"):
    """담기를 끝내고 출고대 Dock goal을 받을 때까지. Dock goal은 끝내지 않는다."""
    return until_goal(core, robot, DockCmd,
                      lambda c: core.traffic.robot_view(robot)["destination"] == "OUTBOUND")


def swapping(core, robot="r1"):
    """출고대에 닿아 교환 goal이 나갈 때까지. 교환 goal은 답하지 않는다."""
    dock, seen = docking_out(core, robot)
    core.on_dock_result(robot, dock.goal_id, True)
    swap, more = until_goal(core, robot, SwapCmd)
    assert core.orchestrator._robots[robot].asked == "swap"
    return swap, seen + more


def start(core, robot, goal=None, order=None):
    """시작 상태 단언(브리프): robot이 교통 층에서 쓸 수 있고, goal이 있으면 그 goal이 지금 나가 있는 것
    (로봇 goal은 교통 층의 goal id, 담기 · 교환은 팔 작업 층이 맡고 있음), order가 있으면 그 주문이 묶여 있음."""
    assert core.traffic.available(robot), core.traffic.robot_view(robot)
    if isinstance(goal, ARM_GOALS):
        assert core.arm.holds(goal.goal_id), goal
    elif goal is not None:
        assert core.traffic.robot_view(robot)["goal_id"] == goal.goal_id, goal
    if order is not None:
        assert core.orchestrator.order_of(robot) == order


def here(core, robot="r1"):
    v = core.traffic.robot_view(robot)
    return v["x"], v["y"]


# ---- 기록 · 재생 ----

def test_set_estop_replays(tmp_path, monkeypatch):
    """브리프 차례: 값 모름 → 주문 · 운반 → 정지(버림 포함) → 결과 → 값 모름 → 해제를 기록 · 재생.

    값 모름 동안은 goal이 나가지 않으므로 주문은 그때 올리고, 해제(False) 뒤에 묶여 운반된다.
    버림(_drop_unsent_goals)은 정지 입력 안에서 같은 상태에 대해 하는 일이라 재생 결과가 구조상 같다.
    다만 기록된 장면 가운데 goal이 `_out`에 남은 채 정지가 오는 것은 없다(d2 흐름에서는 입력 길로
    goal이 남지 않고, 그런 비키기 장면은 하네스의 world.call이 기록되지 않아 재생할 수 없다).
    """
    core, now, lines = recorded({"r1": "P-1"})
    start(core, "r1", order="")
    core.set_estop(None)
    assert core.traffic._estop_hold and core.orchestrator._estop_block
    core.on_order_board("RUN", [O1])  # 값 모름 동안 들어온 주문: 묶이지도 움직이지도 않는다
    out = ticks(core, 3, node="P-1")
    assert not of(out, GOALS + ARM_GOALS) and core.orchestrator.order_of("r1") == ""
    core.set_estop(False)
    assert not core.traffic._estop_hold and not core.orchestrator._estop_block
    fill, _ = until_goal(core, "r1", FillCmd)
    start(core, "r1", fill, "O-001")
    # 정지: 담기 답을 기다리는 Pode를 정지에 걸고, 팔 답(ESTOP)으로 판단
    core.set_estop(True)
    out = ticks(core, 2)
    core.on_fill_result(fill.goal_id, False, {}, {}, "ESTOP")
    core.set_estop(None)
    out += ticks(core, 2)
    core.set_estop(False)
    out += ticks(core, 3)
    assert len(holds(out)) == 1 and not of(out, ARM_GOALS)
    # 값이 True · False · None 밖이면 거절하고 상태를 바꾸지 않는다
    for bad in ("yes", 1, 0.0):
        core.set_estop(bad)
    rejected = [e for e in core.tick() if getattr(e, "code", "") == "INPUT_REJECTED"]
    assert len(rejected) == 3 and "estop" in rejected[0].detail
    assert not core.traffic._estop_hold and not core.orchestrator._estop_block
    entries = [json.loads(line) for line in lines[1:]]
    ins = [e["in"] for e in entries if e.get("in") in ("set_estop", "on_order_board")]
    assert ins[:3] == ["on_order_board", "set_estop", "on_order_board"]
    assert [e["args"] for e in entries if e.get("in") == "set_estop"] == [
        [None], [False], [True], [None], [False], ["yes"], [1], [0.0]]
    path = tmp_path / "run.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = _replay(path, monkeypatch)
    assert result.compared and result.same, (result.line, result.recorded, result.produced)


# ---- Critical 1: 정지 전에 만들고 아직 내보내지 않은 goal ----

BODY_M = 0.12


def yield_goal_made():
    """로봇 상태 입력 하나로 비키기(_to_parking, HALL_YIELD) goal이 생겨 매니저 `_out`에 남은 세계.

    test_zone_make_way의 queued_in_the_way와 같은 자리: pode3이 출고 도크로 가다 막히고, 대기 자리에서
    비켜 선 pode2가 길 위에 있다. 운영과 같이 로봇 보고가 매니저 입력(+_pump)으로 들어간다.
    """
    world = Harness(starts={"pode1": "P-1", "pode2": "O_Q", "pode3": "P-3"}, manager_inputs=True)
    core = world.manager
    world.report()
    world.call("OUTBOUND", "pode3")
    world.now += 0.05
    world.call("OUTBOUND", "pode2")
    world.step()
    bot = world.bots["pode2"]
    bot.x, bot.y = 1.69, 0.55
    for _ in range(400):
        world.obstacles[:] = [(bot.x, bot.y, BODY_M)]
        world.now = round(world.now + 0.1, 6)
        for b in world.bots.values():
            world._move(b)
        assert not of(core._out, GOALS, "pode2")
        world.report()
        made = of(core._out, GOALS, "pode2")
        if made:
            return world, made
        for item in world._tick():
            world._apply(item)
    raise AssertionError("no yield goal")


def test_goal_made_then_stop_sends_nothing():
    world, made = yield_goal_made()
    core = world.manager
    assert [type(c).__name__ for c in made] == ["MoveOrderCmd"]
    start(core, "pode2", made[0])  # 교통 층은 만든 goal을 이미 맡고 있다(아직 tick이 내보내지 않음)
    assert "HALL_YIELD" in codes(core._out)
    core.set_estop(True)
    assert not of(core._out, GOALS + ARM_GOALS)
    out = core.tick()
    assert not of(out, GOALS + ARM_GOALS)
    assert core.traffic._robots["pode2"].goal is None


def test_fill_made_then_stop_sends_nothing():
    """담기 goal이 `_out`에 있을 때 정지. 담기 goal은 tick 안의 step만 만들므로 tick이 부르는 것과 같은
    `_step_robot`으로 `_out`에 넣는다(입력 길에서는 생기지 않음, 막음은 지킴용)."""
    core, now, lines = recorded({"r1": "P-1"}, [O1])
    out = core.tick()
    for _ in range(300):
        finish(core, ("r1",), out)
        if core.orchestrator.order_of("r1"):
            break
        out = core.tick()
    rec = core.orchestrator._robots["r1"]
    assert rec.stage == "FILLING" and rec.asked == "" and not of(core._out, ARM_GOALS)
    core._step_robot("r1")
    [fill] = of(core._out, FillCmd)
    assert rec.asked == "fill"
    start(core, "r1", fill, "O-001")
    core.set_estop(True)
    assert not of(core._out, GOALS + ARM_GOALS)
    out = core.tick()
    assert not of(out, GOALS + ARM_GOALS)
    assert len(holds(out)) == 1 and holds(out)[0].order_id == "O-001"
    assert rec.asked == "" and core.orchestrator.order_of("r1") == ""
    assert core.arm.holds(fill.goal_id) is False


def test_unknown_value_blocks_arm_goals():
    core, now, lines = recorded({"r1": "P-1"}, [O1])
    dock, _ = until_goal(core, "r1", DockCmd)
    start(core, "r1", dock, "")
    core.set_estop(None)
    core.on_dock_result("r1", dock.goal_id, True)  # 값 모름 동안 작업대에 닿음: 묶이기는 한다
    rec = core.orchestrator._robots["r1"]
    assert core.orchestrator.order_of("r1") == "O-001" and rec.asked == ""
    out = ticks(core, 8, node="W")
    assert not of(out, ARM_GOALS + GOALS) and not holds(out) and not finals(out)
    assert not [c for c in out if isinstance(c, ReportOrderCmd)]
    assert rec.estop_caught is False and rec.asked == ""


# ---- 출고대 닿음과 정지의 두 순서 ----

@pytest.mark.parametrize("first", ["arrival", "stop"])
def test_arrival_then_stop_and_stop_then_arrival(first):
    core, now, lines = recorded({"r1": "P-1"}, [O1])
    dock, _ = docking_out(core)
    start(core, "r1", dock, "O-001")
    rec = core.orchestrator._robots["r1"]
    assert rec.outbound_goal is not None and rec.stage == ""
    mark = len(lines)
    if first == "arrival":
        core.on_dock_result("r1", dock.goal_id, True)
        assert rec.stage == "SWAPPING"
        core.set_estop(True)
    else:
        core.set_estop(True)
        core.on_dock_result("r1", dock.goal_id, True)  # 거둔 Dock의 늦은 성공
        assert rec.stage != "SWAPPING"
        assert not [r for r in inside(lines, "DispatchResult", mark - 1) if r["success"]]
    out = ticks(core, 5, node="O", state="ESTOP")
    assert len(holds(out)) == 1
    assert not inside(lines, "DispatchCmd", mark - 1)
    assert "ORDER_BOUND" not in codes(out) and not of(out, ARM_GOALS + GOALS)


# ---- RQ-F11 U ②: 정지에 걸린 Dock · 팔 결과는 셈 · 재시도 · 자동 출고 0 ----

@pytest.mark.parametrize("first", ["result", "stop"])
@pytest.mark.parametrize("kind", ["dock", "fill", "swap"])
def test_estop_dock_and_arm_results_not_counted(kind, first):
    core, now, lines = recorded({"r1": "P-1"}, [O1])
    if kind == "dock":
        goal, seen = docking_out(core)
    elif kind == "fill":
        goal, seen = until_goal(core, "r1", FillCmd)
    else:
        goal, seen = swapping(core)
    start(core, "r1", goal, "O-001")

    def result():
        if kind == "dock":
            core.on_dock_result("r1", goal.goal_id, False)
        elif kind == "fill":
            core.on_fill_result(goal.goal_id, False, {}, {}, "ESTOP")
        else:
            core.on_swap_result(goal.goal_id, False, False, False, "ESTOP")

    mark = len(lines)
    if first == "result":
        if kind == "dock":
            report_at(core, "r1", *here(core), "ESTOP")  # Dock은 로봇 상태 ESTOP 보고가 먼저
        result()
        core.set_estop(True)
    else:
        core.set_estop(True)
        result()
    out = ticks(core, 5, node=None)
    # RELEASE(Task 7): 값 모름 → ESTOP 보류 Pode를 확인 대기로 → 풂
    core.set_estop(None)
    assert core.hold_robots() == frozenset({"r1"})
    core.set_basket_check("r1", True)
    core.set_estop(False)
    out += ticks(core, 3)
    assert len(holds(out)) == 1
    assert not holds(out, "ARM_FAULT") and not finals(out)
    assert not {"DOCK_FAILED", "GOAL_FAILED", "ARM_FAULT"} & set(codes(out))
    assert core.traffic._robots["r1"].dock_tries == 0
    assert core.orchestrator._robots["r1"].held == ""
    assert not inside(lines, "DispatchCmd", mark - 1)  # 자동 출고 · 빈 바구니 받기 0
    assert not of(out, ARM_GOALS + GOALS)


# ---- Important 2: 팔 결과를 잃음 (실제 시간 초과 길) ----

def time_out(core, now, node, settle=True):
    """담기 · 교환 시간 초과 뒤 기다림까지 지나 `_give_up`(ArmLost · ArmFault)이 나오게 돌린다."""
    p = core.params
    now[0] += max(p.fill_timeout_s, p.swap_timeout_s) + 1.0
    out = ticks(core, 1, node=node, state="ESTOP")
    assert "ROBOT_TIMEOUT" in codes(out)
    if settle:
        now[0] += p.robot_timeout_settle_s + 1.0
        out += ticks(core, 1, node=node, state="ESTOP")
        assert "ARM_NO_RESULT" in codes(out)
    return out


def test_lost_fill_by_real_timeout():
    core, now, lines, fill, _ = filling()
    start(core, "r1", fill, "O-001")
    core.set_estop(True)
    out = time_out(core, now, "W")
    assert len(holds(out)) == 1 and not holds(out, "ARM_FAULT")
    assert core.orchestrator._robots["r1"].held == ""
    core.on_fill_result(fill.goal_id, True, {"A": 1}, {})
    late = core.tick()
    [again] = holds(late)
    assert again.placed == {"A": 1} and again.hold_reason == "ESTOP"
    assert codes(late).count("ARM_LATE_RESULT") == 1
    out += late + ticks(core, 3, node="W", state="ESTOP")
    assert len(holds(out)) == 1 + 1 and not finals(out) and not of(out, ARM_GOALS)


def test_lost_swap_by_real_timeout():
    core, now, lines = recorded({"r1": "P-1"}, [O1])
    swap, _ = swapping(core)
    start(core, "r1", swap, "O-001")
    core.set_estop(True)
    mark = len(lines)
    out = time_out(core, now, "O")
    assert len(holds(out)) == 1
    core.on_swap_result(swap.goal_id, True, True, True, "")
    out += ticks(core, 3, node="O", state="ESTOP")
    assert not finals(out) and len(holds(out)) == 1
    assert core.orchestrator._robots["r1"].basket == "NONE"
    assert not inside(lines, "ArmResetCmd", mark - 1) and not inside(lines, "ReleaseCmd", mark - 1)


# ---- RQ-F11 U ③: 결과를 잃은 채 재시작 ----

def after_hello(status):
    """브리지 Hello가 바꾸는 상태(service_bridge/core/hello.py `_hold_active`): ASSIGNED → RECEIVED,
    FILLING · FILLING_PAUSE · TRANSPORTING → HELD(FLEET_RESTART). fleet_core 시험은 service_bridge를
    불러오지 않으므로 규칙을 옮겨 둔다."""
    if status == "ASSIGNED":
        return "RECEIVED", ""
    return "HELD", "FLEET_RESTART"


@pytest.mark.parametrize("reached", [True, False])
def test_estop_restart_with_lost_arm_result(reached):
    core, now, lines, fill, seen = filling()
    start(core, "r1", fill, "O-001")
    core.set_estop(True)
    out = time_out(core, now, "W")
    [held] = holds(out)
    if reached:  # (가) HELD(ESTOP) 보고가 브리지에 들어감
        trip = OpenTripIn("O-001", held.status, held.hold_reason, "r1", {"A": 1},
                          dict(held.placed), dict(held.missing))
    else:  # (나) 보고가 나가기 전에 fleet이 꺼짐: 브리지는 마지막으로 받은 상태에서 Hello로 바꿈
        last = [c for c in seen if isinstance(c, ReportTripCmd) and c.trip_id == "O-001"][-1]
        status, reason = after_hello(last.status)
        trip = OpenTripIn("O-001", status, reason, "r1", {"A": 1}, dict(last.placed), {})
        assert (last.status, status) == ("FILLING", "HELD")
    fresh, _, _ = recorded({"r1": "W"}, [O1])
    assert fresh.recover_trips(frozenset({"O-001"}), (trip,)) is True
    assert fresh.has_revived_hold("r1")
    # ESTOP 사유로 되살린 보류만 해제 때 확인 대기 대상. FLEET_RESTART는 재시작 복구가 따로 확인 대기로 둔다
    assert fresh.hold_robots() == (frozenset({"r1"}) if reached else frozenset())
    fresh.set_estop(None)
    fresh.set_estop(False)
    after = ticks(fresh, 8, node="W")
    assert not of(after, ARM_GOALS) and not finals(after) and not holds(after)


# ---- RQ-F11 U ⑧: 해제 → PAUSE → RUN에서 확인 대기가 아닌 Pode부터 ----

def test_release_pause_run_dispatches_unchecked_first():
    core, now, lines = recorded({"r1": "P-1", "r2": "P-2"}, [O1])
    fill, _ = until_goal(core, ("r1", "r2"), FillCmd)
    a, b = fill.robot, ({"r1", "r2"} - {fill.robot}).pop()
    start(core, a, fill, "O-001")
    start(core, b, order="")
    core.set_dispatch_gate({"estop"})
    core.set_estop(True)
    core.on_fill_result(fill.goal_id, False, {}, {}, "ESTOP")
    out = ticks(core, 3)
    assert [h.order_id for h in holds(out)] == ["O-001"]
    recs = core.orchestrator._robots
    assert recs[a].basket == "NONE" and recs[a].estop_caught
    # b는 일이 없어 정지에 걸리지 않았다. 바구니를 모르게 두려고 치웠다가 NONE으로 넣는다
    core.set_estop(None)
    assert core.confirm_clear(b, core.traffic.robot_view(b)["held"], "basket unknown") is not None
    assert core.reinstate(b, "NONE", "unknown basket") is True
    report(core, b, "P-1" if b == "r1" else "P-2")
    assert recs[b].basket == "NONE"
    # RELEASE: a만 확인 대기(풂보다 먼저) → 풂 → PAUSE → 게이트 비움 → RUN
    core.set_basket_check(a, True)
    mark = len(lines)
    core.set_estop(False)
    core.on_order_board("PAUSE", [O1, O2])
    core.set_dispatch_gate(set())
    ticks(core, 3)
    assert not inside(lines, "DispatchCmd", mark - 1), "PAUSE: nobody fetches a basket yet"
    core.on_order_board("RUN", [O1, O2])
    # b가 빈 바구니를 받고 O-002의 작업대 호출을 받는다. 작업대 도크에는 확인 대기 a가 서 있어 b는 대기 자리까지
    seen = run(core, (b,), lambda: (recs[b].basket == "EMPTY"
                                    and core.traffic.robot_view(b)["destination"] == "WORK"),
               limit=400)
    calls = inside(lines, "DispatchCmd", mark - 1)
    assert [c["station_id"] for c in calls if c["robot_id"] == b] == ["OUTBOUND"]
    assert not [c for c in calls if c["robot_id"] == a], "the Pode in basket check is not called"
    assert not of(seen, GOALS + ARM_GOALS, a) and core.traffic.robot_view(a)["goal_id"] is None
    assert recs[a].outbound_goal is None and recs[a].order is None and recs[a].basket == "NONE"
    # 보류를 정리하고 [다시 투입]한 뒤에야 a도 일을 받는다(도크에 선 a가 먼저 묶임)
    assert core.on_trip_command("requeue_trip", "O-001") == (True, "", "")
    core.on_report_applied("O-001", "APPLIED")
    assert core.reinstate(a, "EMPTY", "checked") is True
    run(core, (a,), lambda: core.orchestrator.order_of(a) != "", limit=600)


# ---- v0.5 회신 3 ②: 길 위에서 정지 → 확인 대기 → 정리 → 주문이 끝남 ----

class ArmWorld:
    """하네스 세계에서 팔 명령(담기 · 교환)에 곧바로 성공으로 답한다."""

    def __init__(self, world):
        self.world, self.core, self.seen = world, world.manager, 0

    def step(self):
        self.world.step()
        cmds = self.world.commands[self.seen:]
        self.seen = len(self.world.commands)
        for c in cmds:
            if isinstance(c, FillCmd):
                self.core.on_fill_result(c.goal_id, True, dict(c.items), {}, "")
            elif isinstance(c, SwapCmd):
                self.core.on_swap_result(c.goal_id, True, c.take_full, c.put_empty, "")

    def until(self, done, seconds=300.0):
        for _ in range(round(seconds / 0.1)):
            if done():
                return True
            self.step()
        return done()

    def reports(self, status, order="o1"):
        return [c for c in self.world.commands if isinstance(c, ReportOrderCmd)
                and c.order_id == order and c.status == status]


@pytest.mark.parametrize("spot", sorted(V7_SPOTS))
def test_stop_on_lane_then_order_finishes(spot):
    starts, station, where, _ = V7_SPOTS[spot]
    world = Harness(layout="v7", starts=starts, manager_inputs=True)
    core, arm = world.manager, ArmWorld(world)
    world.step()
    core.on_order_board("RUN", [OrderRecord("o1", {"red": 1})])
    bot = world.bots["pode1"]
    assert arm.until(lambda: where(bot.x, bot.y), 120.0), spot
    m = core.traffic._robots["pode1"]
    assert m.goal is not None and m.dest == station
    start(core, "pode1", order="o1" if station == "OUTBOUND" else "")
    bound = core.orchestrator.order_of("pode1") == "o1"
    # 출고 길(급행 차선)은 담은 주문이 묶여 있고, 작업대 길은 열린 호출을 받아 가는 중이라 묶이기 전(P1)
    assert bound is (station == "OUTBOUND")
    core.set_estop(True)
    arm.step()
    assert len(arm.reports(HELD)) == (1 if bound else 0)
    assert m.goal is None and m.estop_stopped
    # RELEASE: 값 모름 → 확인 대기 → 풂 (Task 7 순서)
    core.set_estop(None)
    core.set_basket_check("pode1", True)
    core.set_estop(False)
    sent = len(world.commands)
    world.run(3.0)
    assert not of(world.commands[sent:], GOALS + ARM_GOALS, "pode1")
    assert m.goal is None
    # 보류 정리: 담은 것이 있으면 주문을 다시 대기로 돌릴 수 없어 [출고], 없으면 보류도 없음
    if bound:
        assert core.on_trip_command("requeue_trip", "o1")[0] is False
        assert core.force_ship("o1") == (True, "")
        core.on_report_applied("o1", "APPLIED")
    assert core.reinstate("pode1", "EMPTY", "checked") is True
    assert arm.until(lambda: arm.reports(SHIPPED), 400.0), "\n".join(world.log[-30:])
    assert len(arm.reports(SHIPPED)) == 1
    # [다시 투입]한 Pode가 실제로 다시 일한다: 다음 주문이 이 Pode에 묶여 출고까지 간다
    # (급행 자리는 o1이 [출고] 버튼 보고로 끝났으므로 이것이 Pode가 다시 움직였다는 근거다)
    core.on_order_board("RUN", [OrderRecord("o2", {"red": 1})])
    assert arm.until(lambda: core.orchestrator.order_of("pode1") == "o2", 300.0), \
        "\n".join(world.log[-30:])
    assert arm.until(lambda: arm.reports(SHIPPED, "o2"), 400.0), "\n".join(world.log[-30:])
    [o2] = arm.reports(SHIPPED, "o2")
    assert o2.robot == "pode1" and o2.placed == {"red": 1} and not world.problems


@pytest.mark.parametrize("spot", sorted(V7_SPOTS))
def test_stop_on_lane_without_basket_check_finishes_the_call(spot):
    """대조: 주문 없는 빈 Pode가 같은 자리에서 정지 → 확인 대기 없이 풂이면 하던 호출을 마친다."""
    starts, station, where, _ = V7_SPOTS[spot]
    world = Harness(layout="v7", starts=starts, manager_inputs=True)
    world.report()
    call = world.call(station, "pode1")
    bot = world.bots["pode1"]
    assert world.run_until(lambda: where(bot.x, bot.y), 60.0), spot
    m = world.manager.traffic._robots["pode1"]
    assert m.goal is not None and m.dispatch is not None and m.dispatch.goal_id == call
    start(world.manager, "pode1", order="")
    world.manager.set_estop(True)
    world.run(3.0)
    assert world.manager.traffic._robots["pode1"].goal is None
    world.manager.set_estop(None)
    world.manager.set_estop(False)
    assert world.run_until(lambda: world.result_of(call) is not None, 120.0)
    assert world.result_of(call).success and not world.problems


# ---- 리뷰 이월 4: 확인 대기는 풂보다 먼저 ----

@pytest.mark.parametrize("check_first", [True, False])
def test_basket_check_must_come_before_release(check_first):
    """Task 7 RELEASE가 기대는 순서. 풂 뒤에 확인 대기를 켜면 Pode는 옛 길을 이어 간다."""
    core, now, lines = recorded({"r1": "P-1"}, [O1])
    leg, _ = until_goal(core, "r1", (MoveCmd, MoveOrderCmd),
                        lambda c: core.traffic.robot_view("r1")["destination"] == "OUTBOUND")
    start(core, "r1", leg, "O-001")
    core.set_estop(True)
    m = core.traffic._robots["r1"]
    assert m.estop_stopped and m.goal is None
    core.set_estop(None)
    if check_first:
        core.set_basket_check("r1", True)
        core.set_estop(False)
    else:
        core.set_estop(False)
        core.set_basket_check("r1", True)
    out = ticks(core, 3)
    if check_first:
        assert not of(out, GOALS + ARM_GOALS, "r1") and m.goal is None
    else:
        # 거꾸로 하면 확인 대기 표시가 있어도 옛 출고 길을 다시 보낸다
        assert of(out, GOALS, "r1") and m.dest == "OUTBOUND"


# ---- Critical 3 · 2: 조회 ----

def test_hold_robots_includes_undecided():
    core, now, lines, fill, _ = filling()
    start(core, "r1", fill, "O-001")
    assert core.hold_robots() == frozenset()
    core.set_estop(True)
    core.set_estop(None)
    assert core.hold_robots() == frozenset({"r1"})  # 판단 전(담기 답을 기다림)
    core.on_fill_result(fill.goal_id, False, {}, {}, "ESTOP")
    assert core.hold_robots() == frozenset({"r1"})  # 떨어진 ESTOP 보류
    assert core.on_trip_command("requeue_trip", "O-001") == (True, "", "")
    assert core.hold_robots() == frozenset({"r1"})  # 답을 기다림
    core.on_report_applied("O-001", "APPLIED")
    assert core.hold_robots() == frozenset()


def test_switch_waits_reports_unsent_and_undecided():
    core, now, lines, fill, _ = filling()
    start(core, "r1", fill, "O-001")
    assert core.switch_waits() == ""
    core.set_estop(True)
    assert core.switch_waits() == "estop hold waits for the arm answer on r1"
    core.on_fill_result(fill.goal_id, False, {}, {}, "ESTOP")
    assert holds(core._out)
    assert core.switch_waits() == "order reports not taken out yet"
    core.tick()
    assert core.switch_waits() == ""


# ---- 리뷰 이월 2: 해제 뒤 판단된 빈 바구니 받기 Pode ----

def test_judged_after_release_without_order_waits_for_reinstate():
    """빈 바구니를 받던(교환 답을 기다리는, 주문 없음) Pode가 정지 → 풂 → 그 뒤 ESTOP 답으로 판단된다.

    판단 끝에 `estop_caught`를 지우지 않는다: ArmLost 뒤 ArmFault가 이어 오고(`_give_up`), 정지 신호보다
    먼저 온 ESTOP 결과 뒤의 틈도 있다(test_orders_estop). 대신 판단 전 Pode라 RELEASE 때 `hold_robots()`에
    들어 확인 대기가 되고, [다시 투입]이 `estop_caught`를 지운다. 그 뒤에야 빈 바구니를 받으러 간다.
    """
    core, now, lines = recorded({"r1": "P-1"})
    assert core.confirm_clear("r1", core.traffic.robot_view("r1")["held"], "x") is not None
    assert core.reinstate("r1", "NONE", "unknown") is True
    report(core, "r1", "P-1")
    swap, _ = until_goal(core, "r1", SwapCmd)
    rec = core.orchestrator._robots["r1"]
    assert rec.order is None and rec.asked == "swap" and not swap.take_full
    start(core, "r1", swap, "")
    core.set_estop(True)
    core.set_estop(None)
    assert core.hold_robots() == frozenset({"r1"})  # 주문이 없어도 판단 전
    core.set_basket_check("r1", True)
    core.set_estop(False)
    assert rec.estop_caught
    mark = len(lines)
    core.on_swap_result(swap.goal_id, False, False, False, "ESTOP")
    assert rec.basket == "NONE" and rec.asked == ""
    ticks(core, 3, node="O")
    assert not inside(lines, "DispatchCmd", mark - 1)
    assert core.reinstate("r1", "NONE", "still unknown") is True
    assert not rec.estop_caught
    out = ticks(core, 3, node="O")
    assert [c["station_id"] for c in inside(lines, "DispatchCmd", mark - 1)] == ["OUTBOUND"]
    # 출고대에 선 채 빈 바구니를 받는다: 도크를 떠났다 다시 들어오지 않는다(리뷰 I1)
    assert not of(out, GOALS, "r1") and len(of(out, SwapCmd, "r1")) == 1


# ---- 리뷰 이월 5: 팔 답이 오지 않는 판단 전 Pode의 탈출 길 ----

def test_confirm_clear_judges_an_undecided_stopped_pode():
    core, now, lines, fill, _ = filling()
    start(core, "r1", fill, "O-001")
    core.set_estop(True)
    core.set_estop(None)
    core.set_basket_check("r1", True)
    assert core.reinstate("r1", "EMPTY", "before the answer") is False
    held = core.traffic.robot_view("r1")["held"]
    assert core.confirm_clear("r1", held, "arm never answers") is not None
    out = core.tick()
    assert len(holds(out)) == 1 and core.orchestrator.order_of("r1") == ""
    assert core.hold_robots() == frozenset({"r1"})
    assert core.reinstate("r1", "EMPTY", "hold left") is False
    assert core.on_trip_command("requeue_trip", "O-001") == (True, "", "")
    core.on_report_applied("O-001", "APPLIED")
    assert core.reinstate("r1", "EMPTY", "checked") is True
    assert "r1" not in core.orchestrator._checking
    core.set_estop(False)
    now[0] += core.params.arm_cancel_wait_s + 1.0  # 치움이 버린 담기 목표의 기다림이 지난 뒤 다시 묻는다
    report(core, "r1", "W")
    fill2, _ = until_goal(core, "r1", FillCmd)
    assert fill2.order_id == "O-001"


# ---- TT-120 검토(12-18) 3-1: 빈 바구니를 받으러 가던 Pode는 정지 · 풂 뒤 하던 호출을 잇는다 ----

def test_outbound_fetch_stopped_then_released_goes_on_without_isolation():
    """주문 코어의 이름을 댄 출고 호출(바구니 NONE) → 정지 → 확인 대기 없이 풂 → PAUSE → RUN.
    교통 층은 v0.5대로 옛 dispatch를 잇고, 주문 코어도 그 호출(outbound_goal)을 잊지 않아 도착 답을 받는다.
    새 호출을 겹쳐 내 BUSY로 4번 실패해 격리되지 않는다."""
    world = Harness(layout="v7", starts={"pode1": "P-3"}, manager_inputs=True)
    core = world.manager
    rec = core.orchestrator._robots["pode1"]
    rec.basket = "NONE"
    core.set_estop(False)
    core.on_order_board("RUN", [])
    m = core.traffic._robots["pode1"]
    assert world.run_until(lambda: m.goal is not None and m.dest == "OUTBOUND", 30.0)
    goal = rec.outbound_goal
    assert goal is not None and m.dispatch.goal_id == goal
    core.set_estop(True)
    world.run(2.0)
    assert rec.outbound_goal == goal  # 주문 없는 호출은 정지 판단 뒤에도 남는다
    core.set_estop(None)
    core.set_estop(False)
    assert world.run_until(lambda: rec.stage == "SWAPPING", 90.0)
    assert not rec.isolated and rec.dispatch_failures == 0
    assert not [x for x in world.log if "DISPATCH_RETRY" in x or "ROBOT_ISOLATED" in x]


# ---- TT-120 검토 3-2: 주문 없는 교환 답을 기다리는 판단 전 Pode는 [다시 투입]을 거절 ----

def test_reinstate_refused_while_orderless_swap_answer_pending():
    core, now, lines = recorded({"r1": "P-1"})
    rec = core.orchestrator._robots["r1"]
    rec.basket = "NONE"
    swap, _ = until_goal(core, "r1", SwapCmd)
    assert rec.order is None and rec.asked == "swap"
    core.set_estop(True)
    core.set_estop(None)
    assert core.hold_robots() == frozenset({"r1"})
    core.set_basket_check("r1", True)
    core.set_estop(False)
    assert core.reinstate("r1", "EMPTY", "before the answer") is False
    assert rec.estop_caught
    time_out(core, now, "O")  # 팔 답이 끝내 오지 않음: 정지 판단으로(ARM_FAULT 아님)
    assert rec.held != "ARM_FAULT" and rec.asked == "" and rec.basket == "NONE"
    assert core.reinstate("r1", "EMPTY", "checked") is True
    assert not rec.estop_caught


# ---- TT-120 검토 4-1: fleet 정지 없이 사유 ESTOP 팔 결과만 오면 확인 대기로 ----

def test_estop_arm_result_without_fleet_stop_puts_the_pode_in_basket_check():
    """팔이 스스로 멈췄거나 정지 값을 놓친 경우. 막음이 없으니 풂(RELEASE)이 오지 않는다. ESTOP 보류의
    Pode는 확인 대기로 둔다는 원칙(설계 5-5)을 막음이 없을 때도 지켜, 보통 정지와 같은 길로 푼다."""
    core, now, lines, fill, _ = filling()
    rec = core.orchestrator._robots["r1"]
    core.on_fill_result(fill.goal_id, False, {}, {}, "ESTOP")
    out = ticks(core, 3, node="W")
    assert [h.order_id for h in holds(out)] == ["O-001"]
    assert core.traffic.robot_view("r1")["basket_check"] and "r1" in core.orchestrator._checking
    assert core.reinstate("r1", "EMPTY", "hold left") is False
    assert core.on_trip_command("requeue_trip", "O-001")[0]
    core.on_report_applied("O-001", "APPLIED")
    ticks(core, 2, node="W")
    assert core.reinstate("r1", "EMPTY", "checked") is True
    assert not rec.estop_caught and "r1" not in core.orchestrator._checking


# ---- TT-120 검토 4-4: 보류를 정리한 뒤 온 늦은 담기 결과도 사건 한 줄 ----

def test_late_fill_after_the_estop_hold_is_cleared_leaves_an_event():
    core, now, lines, fill, _ = filling()
    core.set_estop(True)
    out = time_out(core, now, "W")
    assert len(holds(out)) == 1
    assert core.on_trip_command("requeue_trip", "O-001")[0]
    core.on_report_applied("O-001", "APPLIED")
    ticks(core, 2, node="W", state="ESTOP")
    core.on_fill_result(fill.goal_id, True, {"A": 1}, {})
    late = core.tick()
    assert codes(late).count("ARM_LATE_RESULT") == 1
    assert not holds(late) and not finals(late)


# ---- TT-120 검토(12-18 2차): 확인 대기로 풀린 빈 바구니 받기 Pode에 새 출고 호출을 내지 않는다 ----

def test_outbound_fetch_released_into_basket_check_is_not_called_again():
    """빈 바구니를 받으러 가던 Pode가 정지 → 확인 대기로 풂. 교통 층은 호출을 사유 ESTOP 실패로 끝낸다.
    주문 코어는 그 호출을 지우기만 하고 실패로 세거나 다시 부르지 않는다. [다시 투입](EMPTY) 뒤 출고대로
    헛걸음하지 않는다(Review Focus 3 · 4)."""
    world = Harness(layout="v7", starts={"pode1": "P-3"}, manager_inputs=True)
    core = world.manager
    rec = core.orchestrator._robots["pode1"]
    rec.basket = "NONE"
    core.set_estop(False)
    core.on_order_board("RUN", [])
    m = core.traffic._robots["pode1"]
    assert world.run_until(lambda: m.goal is not None and m.dest == "OUTBOUND", 30.0)
    core.set_estop(True)
    world.run(2.0)
    core.set_estop(None)
    core.set_basket_check("pode1", True)
    core.set_estop(False)
    world.run(10.0)
    assert rec.outbound_goal is None and rec.dispatch_failures == 0 and rec.dispatch_retry_at is None
    assert not [x for x in world.log if "DISPATCH_RETRY" in x]
    assert core.reinstate("pode1", "EMPTY", "checked") is True
    world.run(30.0)
    assert rec.outbound_goal is None and core.traffic.robot_view("pode1")["destination"] != "OUTBOUND"
    assert not rec.isolated and not world.problems
