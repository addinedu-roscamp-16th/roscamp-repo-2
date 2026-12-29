"""팔 상태 모름 글 조각 맞물림: 주문 쪽(orchestrator)은 팔 막힘 글에서 ARM_STATE_UNKNOWN 조각을 찾아
force_partial을 받는다. 그 글은 팔 쪽(ArmJobs._block_of)이 만든다. 한쪽 글이 바뀌면 여기서 깨진다."""
from core_helpers import cmds
from fleet_core.arm.jobs import ArmJobs
from fleet_core.common.commands import ArmFillCmd, ArmStationBlocked
from fleet_core.common.params import load_params
from fleet_core.orders.orchestrator import ARM_STATE_UNKNOWN
from stations import STATIONS


def test_a_real_arm_state_loss_writes_the_text_the_order_core_looks_for():
    now = [0.0]
    jobs = ArmJobs(STATIONS, load_params(), ["r1", "r2"], lambda: now[0])
    for a in ("arm_left", "arm_right"):
        jobs.on_arm_state(a, "IDLE", "", False, "b1", True)
    jobs.on_command(ArmFillCmd("r1", "WORK", "O-004", {"A": 2}))
    assert cmds(jobs.take_output(), "FillCmd")
    jobs.on_arm_state_lost("arm_left")  # 팔 상태 통신 끊김(시간 초과) 때 실제로 지나는 길
    blocked = [b for b in jobs.take_output() if isinstance(b, ArmStationBlocked)]
    assert blocked and ARM_STATE_UNKNOWN in blocked[-1].reason
    assert ARM_STATE_UNKNOWN in jobs._block_of(STATIONS["WORK"])
