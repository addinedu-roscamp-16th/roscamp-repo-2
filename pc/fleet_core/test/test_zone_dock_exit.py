"""도크 출구 계획 실패(dock_exit_replan, 12-13).

도크 노드 위에 선 로봇이 그 도크를 떠나는 계획기 다리(v7 W -> M_E)에서 막히면, 켰을 때는 그 로봇에게 그 다리만
닫는다. 둘레 이음은 막힘 표시하지 않고, 물러나지 않고, CheckClear 없이 다른 길(고정 길 W -> W_X)을 고른다.
닫은 다리는 로봇이 도크 노드를 떠나거나 blocked_retry_max_s가 지나면 다시 연다. 끄면 지금과 같다.
"""
import math
from dataclasses import replace
from pathlib import Path

import pytest
from fleet_core.common.params import load_params
from fleet_core.fleet_map import fleet_map_from_text
from test_zone_block_marks import Seeing, marked

EXIT = ("W", "M_E")
EXPRESS = ("W_X", "O_X")
# W -> M_E 선 위, W에서 0.12 m. W -> W_X 고정 길(W에서 북쪽)에서는 0.2 m 넘게 떨어져 있다
BEFORE_W = (1.77, 0.52, 0.05)


def on(**kw):
    return replace(load_params(), dock_exit_replan=True, **kw)


def at_work(params=None, express_shut=True, obstacle=BEFORE_W, dock_front=False, site=None):
    """W의 pode1을 출고로 부른다. 급행을 막아 두면 W -> M_E -> O_IN으로 나가려다 W 앞에서 막힌다."""
    world = Seeing(layout="v7", starts={"pode1": "W", "pode2": "P-2", "pode3": "P-3"},
                   params=params or load_params(), dock_front=dock_front, site=site)
    if express_shut:
        world.traffic._blocked[EXPRESS] = 1e9
    world.obstacles.append(obstacle)
    world.report()
    return world, world.call("OUTBOUND", "pode1")


def robot(world, name="pode1"):
    return world.traffic._robots[name]


def detail(world, code):
    return [e.detail for e in world.events if e.code == code]


def test_the_switch_is_off_in_the_shipped_params():
    assert load_params().dock_exit_replan is False


# ---- 끄면 지금과 같다 ----

def test_off_a_planner_exit_block_at_work_marks_every_way_out_as_before():
    world, _ = at_work()
    assert world.run_until(lambda: "ZONE_MARKED_BLOCKED" in world.codes("pode1"), 60.0)
    assert {EXIT, ("W", "W_X"), ("Q1", "W"), ("Q1", "W_F"), ("W_F", "M_E")} <= marked(world)
    assert "DOCK_EXIT_PLAN_FAIL" not in world.codes()
    assert robot(world).avoid.exit_shut is None
    assert world.run_until(lambda: "RETREAT_START" in world.codes("pode1"), 5.0)


# ---- 켜면 그 로봇에게 그 다리만 닫는다 ----

@pytest.mark.parametrize("dock_front", [False, True])
def test_on_only_the_planner_exit_is_shut_and_only_for_that_robot(dock_front):
    world, _ = at_work(on(), dock_front=dock_front)
    assert world.run_until(lambda: "DOCK_EXIT_PLAN_FAIL" in world.codes("pode1"), 60.0)
    world.run(5.0)
    codes = world.codes("pode1")
    assert "ZONE_MARKED_BLOCKED" not in codes
    assert "RETREAT_START" not in codes and not world.retreats("pode1")
    assert marked(world) == {EXPRESS}  # 시험이 막아 둔 급행뿐
    assert not world.traffic._marks
    m = robot(world)
    shut, until = m.avoid.exit_shut
    assert shut == EXIT
    assert until == pytest.approx(world.traffic._clock() - 5.0 + world.params.blocked_retry_max_s,
                                  abs=0.2)
    text = detail(world, "DOCK_EXIT_PLAN_FAIL")[0]
    assert text.startswith("W->M_E shut for it until it leaves W or 300 s pass, at (")
    assert "no marks, no backing out" in text
    # 그 로봇의 길 값만 무한이다
    edge = world.site.edge(*EXIT)
    assert math.isinf(world.traffic._cost(m)(edge))
    assert math.isfinite(world.traffic._cost(robot(world, "pode2"))(edge))
    # 급행이 막혀 있는 동안 W에서 기다린다(도크 노드 위)
    assert m.node == "W" and world.traffic._on_node(m) and m.goal is None
    assert not world.problems


def test_on_it_waits_at_work_then_leaves_by_the_fixed_exit_and_reopens():
    world, call = at_work(on())
    assert world.run_until(lambda: "DOCK_EXIT_PLAN_FAIL" in world.codes("pode1"), 60.0)
    sent = len(world.legs("pode1"))
    world.run(30.0)
    assert len(world.legs("pode1")) == sent  # 갈 길이 없어 W에 선 채 기다린다
    del world.traffic._blocked[EXPRESS]
    assert world.run_until(lambda: world.result_of(call), 300.0), world.log[-15:]
    assert world.result_of(call).success
    after = [leg.target_id for leg in world.legs("pode1")[sent:] if leg.mode != "retreat"]
    assert "M_E" not in after and after[-1] == "O"
    assert robot(world).avoid.exit_shut is None
    assert detail(world, "DOCK_EXIT_REOPENED") == ["W->M_E left W"]
    assert "ZONE_MARKED_BLOCKED" not in world.codes("pode1")
    assert not world.problems


def test_on_the_shut_exit_reopens_after_blocked_retry_max_s_and_fails_again():
    params = on(blocked_retry_max_s=120.0)
    world, _ = at_work(params)
    assert world.run_until(lambda: "DOCK_EXIT_PLAN_FAIL" in world.codes("pode1"), 60.0)
    assert world.run_until(lambda: "DOCK_EXIT_REOPENED" in world.codes("pode1"), 130.0)
    assert detail(world, "DOCK_EXIT_REOPENED") == ["W->M_E after 120 s"]
    # 다시 연 다리로 또 나가 보고, 같은 자리에서 막히면 또 닫는다
    assert world.run_until(lambda: world.codes("pode1").count("DOCK_EXIT_PLAN_FAIL") == 2, 60.0)
    assert "ZONE_MARKED_BLOCKED" not in world.codes("pode1")


# ---- 켜도 지금과 같은 경우 ----

def test_on_a_block_away_from_the_dock_node_is_marked_as_before():
    # W -> M_E(0.25 m) 끝 가까이: 로봇은 W에서 0.15 m 넘게 나와서 선다
    world, _ = at_work(on(), obstacle=(1.655, 0.548, 0.035))
    assert world.run_until(lambda: "ZONE_MARKED_BLOCKED" in world.codes("pode1"), 60.0)
    m = robot(world)
    assert math.dist((m.x, m.y), world.site.node_pose("W")) > world.params.arrival_tolerance_m
    assert "DOCK_EXIT_PLAN_FAIL" not in world.codes()
    assert m.avoid.exit_shut is None


def test_on_a_block_on_the_fixed_exit_is_marked_as_before():
    # 급행이 열려 있으면 W -> W_X 고정 길로 나간다. 그 길 위 W 가까이에서 막혀도 지금과 같다
    world, _ = at_work(on(), express_shut=False, obstacle=(1.876, 0.60, 0.04))
    assert world.run_until(lambda: "ZONE_MARKED_BLOCKED" in world.codes("pode1"), 60.0)
    assert "DOCK_EXIT_PLAN_FAIL" not in world.codes()
    assert ("W", "W_X") in marked(world)


def test_on_a_dock_with_no_other_way_out_is_marked_as_before():
    text = (Path(__file__).parents[1] / "fleet_core" / "data" / "fleet_map_v7.yaml").read_text(
        encoding="utf-8")
    lines = text.splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith("  work_out:"))
    end = start + 1
    while not lines[end].lstrip().startswith(("#", "-")) and ":" not in lines[end].split("[")[0]:
        end += 1
    site = fleet_map_from_text("".join(lines[:start] + lines[end:]))
    assert site.edge("W", "W_X") is None
    assert [e.b for e in site.edges() if e.a == "W"] == ["M_E"]
    world, _ = at_work(on(), express_shut=False, site=site)
    assert world.run_until(lambda: "ZONE_MARKED_BLOCKED" in world.codes("pode1"), 60.0)
    assert "DOCK_EXIT_PLAN_FAIL" not in world.codes()


# ---- Codex 1회차: 규칙은 계약대로 좁다 ----

@pytest.mark.parametrize("switch", [False, True])
def test_a_robot_at_the_point_is_not_asked_to_yield_first_when_on(switch):
    """켜면 장애물 점에 다른 로봇이 보여도 비키기(물러나기)보다 출구 판단이 먼저다. 끄면 지금처럼 비키기가 먼저다."""
    world, _ = at_work(on() if switch else None)
    asked = []
    world.traffic._robot_at = lambda m, point: robot(world, "pode2")
    world.traffic._yield_to_robot = lambda m, other, now: asked.append(other.name) or False
    world.run(15.0)
    if switch:
        assert not asked
        assert "DOCK_EXIT_PLAN_FAIL" in world.codes("pode1")
        assert "RETREAT_START" not in world.codes("pode1")
    else:
        assert asked and asked[0] == "pode2"
        assert "DOCK_EXIT_PLAN_FAIL" not in world.codes()


@pytest.mark.parametrize("switch", [False, True])
def test_a_robot_behind_does_not_hold_the_dock_exit_when_on(switch):
    """켜면 되돌아갈 길 뒤에 로봇이 있어도 출구 판단이 먼저다(물러나지 않으므로). 끄면 지금처럼 RETREAT_WAIT로 기다린다."""
    world, _ = at_work(on() if switch else None)
    world.traffic._behind_on_the_way_back = lambda m: "pode2"
    world.run(15.0)
    codes = world.codes("pode1")
    if switch:
        assert "DOCK_EXIT_PLAN_FAIL" in codes and "RETREAT_WAIT" not in codes
    else:
        assert "RETREAT_WAIT" in codes and "DOCK_EXIT_PLAN_FAIL" not in codes


def test_on_only_a_live_blocked_report_is_a_dock_exit():
    """오래 이어진 자가 복구(SELF_RECOVERING)도 막힘 일화로 세지만, 출구 판단은 지금 BLOCKED 보고일 때만이다.
    (하네스에서는 자가 복구가 self_recovery_limit_s에 닿기 전에 정체 감시가 goal을 끝내 판단 함수를 바로 본다.)"""
    world, _ = at_work(on())
    assert world.run_until(lambda: "BLOCKED_WAIT" in world.codes("pode1"), 10.0)
    m = robot(world)
    assert world.traffic._dock_exit(m) is m.route.edges[m.route.done]
    m.report.robot_state = "SELF_RECOVERING"
    assert world.traffic._dock_exit(m) is None


def test_on_a_split_first_piece_that_is_not_a_map_leg_is_not_a_dock_exit():
    from fleet_core.fleet_map import NAV_GOAL, Edge
    world, _ = at_work(on())
    assert world.run_until(lambda: "BLOCKED_WAIT" in world.codes("pode1"), 10.0)
    m = robot(world)
    route = m.route
    assert world.traffic._dock_exit(m) is route.edges[route.done]
    w, via = world.site.node_pose("W"), (1.75, 0.53)
    route.edges[route.done] = Edge("W", "VIA", NAV_GOAL, "", (w, via), ("WORK_DOCK", "HALL"),
                                   math.dist(w, via))
    assert world.traffic._dock_exit(m) is None
