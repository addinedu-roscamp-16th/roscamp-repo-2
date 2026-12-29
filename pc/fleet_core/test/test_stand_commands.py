"""RL 세우기 명령 형: 노드가 StandBox를 보내고 취소하는 명령. 팔 관제(ARM_COMMANDS)를 거치지 않는다."""
import dataclasses

import pytest
from fleet_core.common.commands import (
    ARM_COMMANDS,
    STAND_COMMANDS,
    StandCancelCmd,
    StandCmd,
)


def test_stand_commands_are_frozen():
    cmd = StandCmd("T-1", 1, "box_blue")
    assert (cmd.trip_id, cmd.attempt, cmd.kind) == ("T-1", 1, "box_blue")
    cancel = StandCancelCmd("T-1", 1)
    assert (cancel.trip_id, cancel.attempt) == ("T-1", 1)
    for command in (cmd, cancel):
        with pytest.raises(dataclasses.FrozenInstanceError):
            command.attempt = 2


def test_stand_commands_are_grouped_apart_from_arm_commands():
    for kind in (StandCmd, StandCancelCmd):
        assert kind in STAND_COMMANDS
        assert kind not in ARM_COMMANDS
