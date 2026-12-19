"""팔 결과의 비상정지(ES-09): 사유 ESTOP은 고장 · 재시도로 세지 않는다."""
from core_helpers import cmds, codes
from fleet_core.arm.jobs import ArmJobs
from fleet_core.common.commands import (
    ArmFailedCmd,
    ArmFillCmd,
    ArmFillResult,
    ArmSwapCmd,
    ArmSwapResult,
)
from fleet_core.common.params import load_params
from stations import STATIONS

ASK_FILL = ArmFillCmd("r1", "WORK", "O-001", {"A": 1, "C": 1})
ASK_SWAP = ArmSwapCmd("r1", "OUTBOUND", "O-001", take_full=True, put_empty=True)


def arm():
    now = [0.0]
    return ArmJobs(STATIONS, load_params(), ["r1", "r2"], lambda: now[0])


def test_fill_result_estop_is_not_a_fault():
    jobs = arm()
    jobs.on_command(ASK_FILL)
    goal = jobs.take_output()[0]
    jobs.on_fill_result(goal.goal_id, False, {"A": 1}, {}, "ESTOP", uncertain={"B": 1})
    out = jobs.take_output()
    assert not cmds(out, "ArmFault") and not cmds(out, "ArmFillPaused")
    assert [o.reason for o in out if isinstance(o, ArmFillResult)] == ["ESTOP"]
    assert "FILL_FAILED" not in codes(out)
    jobs.on_command(ArmFailedCmd("r1"))
    assert not cmds(jobs.take_output(), "FillCmd"), "r.last가 비어 재시도로 이어지지 않음"


def test_swap_result_carries_reason():
    jobs = arm()
    jobs.on_command(ASK_SWAP)
    goal = jobs.take_output()[0]
    jobs.on_swap_result(goal.goal_id, False, True, False, "ESTOP")
    assert jobs.take_output() == [ArmSwapResult("r1", True, False, reason="ESTOP")]


def test_arm_state_estop_is_not_error():
    jobs = arm()
    jobs.on_command(ASK_FILL)
    jobs.take_output()
    jobs.on_arm_state("arm_left", "ESTOP", "", False)
    out = jobs.take_output()
    assert not cmds(out, "ArmFault") and not cmds(out, "CancelCmd")
    assert jobs.sent_at("r1") == 0.0
