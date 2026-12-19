"""비상정지를 노드에 이은 것(ES-09 Task 7). 그래프 없이 진짜 FleetManagerNode를 node_bench로 돌린다.

/safety/estop 값은 실제 구독 콜백으로 받은 편지함에 넣는다(conftest.send_estop). 시험마다 정지 전에 goal이
실제로 나갔음을 먼저 단언하고, 정지 · 값 모름 · 해제 뒤 PAUSE 동안 가짜 서버에 새 goal이 0인지 본다.
"""
import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from conftest import send_estop  # noqa: E402
from fleet_core.common.commands import GATE_ESTOP, FillCmd, SwapCmd  # noqa: E402
from fleet_manager.fleet_manager_node import FleetManagerNode  # noqa: E402
from node_bench import (  # noqa: E402
    DOCK,
    FILL,
    MOVE,
    SWAP,
    Bench,
)

O1 = {"O-001": {"A": 1, "C": 2}}


@pytest.fixture
def bench(request):
    robots = getattr(request, "param", ("pode1",))
    rclpy.init(args=["--ros-args", "-p", f"robots:=[{','.join(robots)}]",
                     "-p", "use_order_model:=false"])
    fms = FleetManagerNode()
    try:
        yield Bench(fms, robots)
    finally:
        fms.destroy_node()
        rclpy.shutdown()


def spy(obj, name):
    """부른 인자를 모으고 진짜 함수도 부른다."""
    calls, real = [], getattr(obj, name)

    def call(*args):
        calls.append(args)
        return real(*args)
    setattr(obj, name, call)
    return calls


def running(bench, orders=O1, sec=1):
    """값 false → 첫 판 RUN(주문 있음)까지. 정지를 본 적 없으니 첫 false가 바로 막음을 푼다(CLEAR)."""
    bench.start()
    bench.post_estop(False, sec)
    bench.post_board("RUN", orders)


# ---- Review Focus 7: estop 값을 한 번도 받지 않은 노드 ----
def test_no_estop_value_no_goal(bench):
    fms = bench.fms
    bench.start()
    bench.post_board("RUN", O1)
    bench.tick(30)
    assert bench.goals() == [] and bench.reports == []
    assert fms._estop.blocks_goals and fms._estop.value is None
    bench.post_estop(False, 1)                       # EStop(false) 하나로 움직인다
    bench.until(lambda: bench.goals(FILL))
    assert bench.goals(MOVE) and bench.held() == []


def logs(fms):
    """노드 INFO 로그 글을 모은다."""
    logged = []
    fms.get_logger().info = lambda text, *a, **k: logged.append(text)
    return logged


def test_no_estop_value_logs_estop_wait_every_5_s(bench):
    """값을 받기 전에는 5 s마다 ESTOP_WAIT 한 줄(MODE_WAIT과 같은 꼴), 값을 받으면 그친다 (최종 리뷰 F1)."""
    fms = bench.fms
    logged = logs(fms)
    t = 1000.0  # 0.5초 간격이 정확히 떨어지는 값
    for step in range(21):  # 10초 동안 0.5초마다
        fms._sync_modes(t + 0.5 * step)
    wait = "ESTOP_WAIT no /safety/estop value yet: no goals to robots or arms"
    assert logged.count(wait) == 3
    send_estop(fms, False)
    logged.clear()
    for step in range(21):
        fms._sync_modes(t + 20.0 + 0.5 * step)
    assert not any(text.startswith("ESTOP_WAIT") for text in logged)


def one_trip_done(bench):
    """O-001을 끝까지(SHIPPED) 하고 대기 자리에 선 뒤. 정지 전에 goal이 실제로 나갔음을 단언한다."""
    running(bench)
    bench.until(lambda: [r for r in bench.reports if r.status == "SHIPPED"])
    bench.until(lambda: bench.fms.core.robot_view("pode1")["phase"] == "PARKED"
                and all(s.ended for s in bench.sent))
    assert bench.goals(MOVE) and bench.goals(DOCK) and bench.goals(FILL) and bench.goals(SWAP)


def gate(bench):
    return bench.fms.core.dispatch_gate


def moving(bench, robot="pode1"):
    """O-001로 robot에 이동 goal이 나가 로봇이 받아들인 뒤(결과는 아직). 그 goal을 돌려준다."""
    bench.auto.discard(MOVE)
    running(bench)
    bench.until(lambda: bench.goals(MOVE, robot))
    [move] = bench.goals(MOVE, robot)
    bench.accept(move)
    bench.tick()
    assert move.response.done() and not move.ended
    return move


def docking_out(bench):
    """O-001을 담고 출고대로 도킹하는 중(Dock goal은 로봇이 받아들였고 결과 전). 운반 건이 Pode에 묶여 있다."""
    bench.hold_if = lambda sent: sent.kind == DOCK and sent.goal.dock_id == "OUTBOUND"
    running(bench)
    bench.until(lambda: bench.keep)
    [dock] = bench.keep
    bench.accept(dock)
    bench.tick()
    assert bench.goals(FILL) and bench.fms.core.orchestrator.order_of("pode1") == "O-001"
    return dock


def release_pause_run(bench, sec):
    """해제 → 첫 판(버림) → PAUSE → RUN: 막음이 풀리는 순서."""
    bench.post_estop(False, sec)
    for mode in ("RUN", "PAUSE", "RUN"):
        bench.post_board(mode)
        bench.tick()


def cancels(bench):
    return sum(s.cancels for s in bench.sent)


# ---- Minor 1: 같은 값 다시 받음 · 정지 중 새 stamp ----
def test_estop_stop_once_per_value(bench):
    fms = bench.fms
    dock = docking_out(bench)
    sets = spy(fms.core, "set_estop")
    bench.post_estop(True, 2)
    bench.tick(3)
    assert sets == [(True,)] and dock.cancels == 1 and len(bench.held()) == 1
    mark = len(bench.sent)
    for sec in (2, 3):       # LATCHED 재연결의 같은 값, estop 노드를 다시 켜 새 stamp로 낸 true
        bench.post_estop(True, sec)
        bench.tick(3)
    assert sets == [(True,)] and cancels(bench) == 1 and len(bench.held()) == 1
    bench.post_estop(False, 4)
    for mode in ("RUN", "PAUSE"):
        bench.post_board(mode)
        bench.tick()
    bench.post_estop(True, 5)   # 해제 뒤 PAUSE 동안 다시 정지: 새 정지로 한 번 더
    bench.tick(2)
    assert sets == [(True,), (None,), (True,)]
    bench.post_estop(False, 6)
    for mode in ("RUN", "RUN"):   # 첫 판은 버리고, PAUSE 없이 RUN만: 막음 유지
        bench.post_board(mode)
        bench.tick()
    assert GATE_ESTOP in gate(bench) and sets[-1] == (None,)
    assert bench.goals(since=mark) == []


# ---- Review Focus 5 · Important 1: 해제 뒤 어떤 주문판을 세는지 ----
O2 = {"O-002": {"B": 1}}
BOARDS = {
    "ga_pause_before_release": (["PAUSE", "release", "RUN", "RUN"], True),
    "da_run_only": (["release", "RUN", "RUN", "RUN"], True),
    "ra_first_pause_run": (["release", "RUN", "PAUSE", "RUN"], False),
    "ma_first_board_pause": (["release", "PAUSE", "RUN"], True),
    "ma2_late_run_pause_pause": (["release", "RUN", "PAUSE", "PAUSE", "blocked", "RUN"], False),
    "ba_refused_board": (["release", "NOPE", "PAUSE", "RUN"], True),
    "na_before_this_switchs_central": (
        ["release", "RUN", "switch", "PAUSE", "central", "RUN", "blocked", "PAUSE", "RUN"], False),
}


@pytest.mark.parametrize("case", list(BOARDS))
def test_board_counting_rules(bench, case):
    steps, blocked = BOARDS[case]
    fms = bench.fms
    one_trip_done(bench)
    bench.post_estop(True, 2)
    bench.tick(2)
    assert GATE_ESTOP in gate(bench)
    mark = len(bench.sent)
    lifts = spy(fms.core, "set_estop")
    for step in steps:
        if step == "release":
            bench.post_estop(False, 3)
        elif step == "switch":   # 모드 전환 리셋까지(이번 central 동기화 전)
            boot = fms._fleet_boot_id
            bench.mode = "NORMAL"
            bench.post_mode("NORMAL")
            bench.until(lambda boot=boot: fms._fleet_boot_id != boot)
            assert not fms._switch.board_usable()
        elif step == "central":
            bench.post_central("SYNCING", "RUNNING")
        elif step == "blocked":
            assert GATE_ESTOP in gate(bench) and (False,) not in lifts
            assert bench.goals(since=mark) == []
            continue
        else:
            bench.post_board(step, O2)
        bench.tick()
    bench.tick(10)
    if blocked:
        assert GATE_ESTOP in gate(bench) and (False,) not in lifts
        assert bench.goals(since=mark) == []
    else:
        assert GATE_ESTOP not in gate(bench) and lifts[-1] == (False,)
        bench.post_board("RUN", O2)
        bench.until(lambda: bench.goals(MOVE, since=mark))


def test_run_board_before_pause_after_release_logs_once(bench):
    """해제 뒤 PAUSE/STOP 판 없이 RUN 판만 오면 막음은 그대로(P9)이고 ESTOP_RELEASE_WAIT 한 줄을 해제마다
    한 번 남긴다. 그 뒤 PAUSE → RUN이면 풀린다 (최종 리뷰 3 I-2, F7)."""
    fms = bench.fms
    one_trip_done(bench)
    bench.post_estop(True, 2)
    bench.tick(2)
    logged = logs(fms)
    bench.post_estop(False, 3)
    for _ in range(4):           # 첫 판은 버리고, RUN 판만 셋 더
        bench.post_board("RUN", O2)
        bench.tick()
    wait = ("ESTOP_RELEASE_WAIT run board before pause after release: press service stop "
            "then start")
    assert logged.count(wait) == 1 and GATE_ESTOP in gate(bench)
    for mode in ("PAUSE", "RUN"):
        bench.post_board(mode, O2)
        bench.tick()
    assert GATE_ESTOP not in gate(bench) and logged.count(wait) == 1


# ---- Critical 1: 같은 받은 편지함 묶음에서 goal을 만든 뒤 정지 ----
@pytest.mark.parametrize("stop", [False, True])
def test_goal_made_then_stop_in_one_batch(bench, stop):
    """로봇 상태 입력이 비키기(_to_parking, HALL_YIELD) goal을 만들게 하고, 같은 묶음 뒤에 EStop(true).

    비키기를 만드는 자리(다른 Pode에 막힘)는 코어 시험(test_manager_estop.yield_goal_made)이 실제로 만든다.
    여기서는 그 입력 길 안의 _to_parking을 상태 입력 하나에 붙여, 노드의 묶음 처리 순서만 본다."""
    fms = bench.fms
    one_trip_done(bench)
    real, armed = fms.core.on_robot_state, [True]

    def state_then_yield(robot, *args):
        real(robot, *args)
        if robot == "pode1" and armed:
            armed.clear()
            m = fms.core.traffic._robots["pode1"]
            assert fms.core.traffic._to_parking(m, "INFO", "HALL_YIELD", "test")
            fms.core._pump()
    fms.core.on_robot_state = state_then_yield
    mark = len(bench.sent)
    bench.post_states()
    if stop:
        bench.post_estop(True, 2)
    bench.tick(states=False)
    assert not armed and "HALL_YIELD" in [e.code for e in bench.events]
    assert bool(bench.goals(MOVE, "pode1", since=mark)) is not stop
    if stop:
        bench.tick(5)
        assert bench.goals(since=mark) == []


def test_sent_then_stop_then_late_accept_cancels(bench):
    fms = bench.fms
    bench.auto.discard(MOVE)
    running(bench)
    bench.until(lambda: bench.goals(MOVE))
    [move] = bench.goals(MOVE)
    assert not move.response.done()             # 보냈고 아직 수락 전 (GoalTracker pending)
    bench.post_estop(True, 2)
    bench.tick(2)
    assert move.cancels == 0 and fms._goals.canceling(("pode1", _goal_id(fms, move)))
    bench.accept(move)                           # 늦은 수락: 그 handle에 취소가 한 번 간다
    bench.tick()
    assert move.cancels == 1


def _goal_id(fms, sent):
    [key] = [k for k in fms._goals._cancels if k[0] == sent.robot]
    return key[1]


@pytest.mark.parametrize("kind", [FILL, SWAP])
def test_arm_goal_blocked_at_dispatch(bench, kind):
    """팔 모드가 이미 맞아 _arm_goal_or_hold가 바로 보낼 goal도 값 모름이면 보내지 않고 ESTOP 결과로 끝낸다."""
    fms = bench.fms
    bench.start()
    assert fms._estop.value is None
    make = ((lambda gid: FillCmd(gid, "pode1", "WORK", "O-9", {"A": 1})) if kind == FILL else
            (lambda gid: SwapCmd("arm_ship", gid, "pode1", "OUTBOUND", "O-9", True, True)))
    assert fms._arms_waiting(make(99)) == []
    name = "on_fill_result" if kind == FILL else "on_swap_result"
    results = spy(fms.core, name)
    fms._dispatch(make(99), fms._now())
    assert bench.goals((FILL, SWAP)) == [] and fms._held_arm_goals == []
    assert results == [(99, False, {}, {}, "ESTOP") if kind == FILL
                       else (99, False, False, False, "ESTOP")]
    send_estop(fms, False)                       # 대조: 값 false면 같은 goal이 바로 나간다
    fms._dispatch(make(100), fms._now())
    assert [s.kind for s in bench.goals((FILL, SWAP))] == [kind]


# ---- RQ-F11 U ⑦: 해제 뒤 PAUSE 동안 goal 0, 확인 대기는 걸러서 ----
@pytest.mark.parametrize("bench", [("pode1", "pode2", "pode3")], indirect=True)
@pytest.mark.parametrize("third", ["rest", "away", "stale"])
def test_release_pause_sends_no_goal(bench, third):
    """담기 답을 기다리는 Pode(판단 전), 운반 건이 정지 보류가 된 Pode, 운반 건 없는 Pode 셋.

    셋째 Pode: rest = 대기 자리에 서 있고 상태가 새것(확인 대기 아님), away = 정지 때 대기 자리 밖,
    stale = 상태가 comm_timeout_s 넘게 끊김."""
    fms = bench.fms
    fills = []

    def hold(sent):   # 먼저 담은 Pode의 출고 도킹, 둘째 Pode의 담기는 답을 시험이 정함
        if sent.kind == FILL:
            fills.append(sent)
            return len(fills) == 2
        return sent.kind == DOCK and sent.goal.dock_id == "OUTBOUND"
    bench.hold_if = hold
    running(bench, {"O-001": {"A": 1}, "O-002": {"B": 1}})
    bench.until(lambda: len(bench.keep) == 2)
    [fill] = [s for s in bench.keep if s.kind == FILL]
    [dock] = [s for s in bench.keep if s.kind == DOCK]
    filler, carrier = fill.goal.robot_id, dock.robot
    [idle] = [r for r in bench.robots if r not in (filler, carrier)]
    carried = fms.core.orchestrator.order_of(carrier)
    assert carried and filler != carrier
    assert bench.goals(MOVE, filler) and bench.goals(MOVE, carrier) and bench.goals(DOCK, filler)
    if third == "away":       # 대기 자리로 돌아가던 중 정지(같은 묶음)
        bench.pose[idle] = (*fms.site.node_pose("Q1"), 0.0)
        bench.post_states()
    bench.post_estop(True, 2)
    bench.tick(3)
    mark = len(bench.sent)
    assert fill.ended is False and filler in fms.core.hold_robots()
    assert [(h.order_id, h.robot) for h in bench.held()] == [(carried, carrier)]
    if third == "stale":
        bench.quiet.add(idle)
        fms._pode_heard[idle] -= fms.core.params.comm_timeout_s + 1.0
    checks = spy(fms.core, "set_basket_check")
    bench.post_estop(False, 3)
    for mode in ("RUN", "PAUSE"):
        bench.post_board(mode)
        bench.tick()
    bench.tick(10)
    assert bench.goals(since=mark) == []
    want = {filler, carrier} | ({idle} if third != "rest" else set())
    assert sorted(checks) == sorted((r, True) for r in want)


# ---- Review Focus 2 · P6: 팔 모드를 기다리며 들고 있던 담기 goal ----
def test_estop_drops_held_arm_goal(bench):
    fms = bench.fms
    bench.arm_mode = ""            # 팔이 모드를 보고하지 않음: 담기 goal을 노드가 들고 있음
    running(bench)
    bench.until(lambda: fms._held_arm_goals)
    [held] = fms._held_arm_goals
    assert bench.goals(MOVE) and bench.goals(DOCK) and bench.goals(FILL) == []
    results = spy(fms.core, "on_fill_result")
    bench.post_estop(True, 2)
    bench.tick(3)
    assert fms._held_arm_goals == [] and results == [(held.goal_id, False, {}, {}, "ESTOP")]
    assert [(h.order_id, h.hold_reason) for h in bench.held()] == [("O-001", "ESTOP")]
    bench.arm_mode = None          # 팔이 모드를 보고해도
    release_pause_run(bench, 3)
    bench.tick(10)
    assert GATE_ESTOP not in gate(bench)
    assert bench.goals((FILL, SWAP)) == []


# ---- Critical 2: 해제 · 풂이 팔 답보다 앞섬 ----
def test_release_then_run_late_swap_not_shipped(bench):
    bench.hold_if = lambda sent: sent.kind == SWAP
    running(bench)
    bench.until(lambda: bench.keep)
    [swap] = bench.keep
    assert bench.goals(FILL) and bench.goals(DOCK)
    bench.post_estop(True, 2)
    bench.tick(2)
    release_pause_run(bench, 3)
    assert GATE_ESTOP not in gate(bench)
    bench.end(swap, took_full=True)              # 보통 성공(사유 없음, took_full)
    bench.tick(10)
    assert [r for r in bench.reports if r.status in ("SHIPPED", "PARTIAL")] == []
    assert [(h.order_id, h.hold_reason) for h in bench.held()] == [("O-001", "ESTOP")]
