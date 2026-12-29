"""매니저의 RL 입력 넷과 틱 자리(RL 계획 2 Task 3).

`tick()`은 팔 시간 한도 다음에 Pode 반복 밖에서 `step_stand`를 부르므로 Pode가 다 오기 전에도 StandBox를
보낸다. `StandCmd` · `StandCancelCmd`는 바깥 출력이고, 비상정지의 미발송 goal 제거가 지우지 않는다.
새 입력 넷은 기록되고 재생 결과가 처음과 같다.
"""
import dataclasses
import json

from fleet_core.common.commands import (
    TRIP_FILLING,
    OrderRecord,
    ReportTripCmd,
    StandCancelCmd,
    StandCmd,
)
from fleet_core.common.params import load_params
from fleet_core.manager import FleetManager
from test_manager import SITE, report
from test_manager_recovery import _replay

RL1 = OrderRecord("T-5", {"box_blue": 1})


def recorded():
    """r1 · r2 가운데 r1만 보고한 매니저(Pode가 다 오지 않음). (코어, 시계, 기록 줄)."""
    now, lines = [0.0], []
    params = dataclasses.replace(load_params(), stand_enabled=True)
    core = FleetManager(SITE, params, ["r1", "r2"], lambda: now[0])
    core.record_to(lines.append)
    report(core, "r1", "P-1")
    core.on_order_board("RUN", [RL1])
    core.on_stand_ready(True)
    assert core.on_rl_basket_ready() == (True, "", "")
    return core, now, lines


def test_tick_sends_stand_before_everyone_is_here():
    core, now, _ = recorded()
    out = core.tick()
    assert [c for c in out if isinstance(c, (StandCmd, ReportTripCmd))] == [
        ReportTripCmd("T-5", "arm_ship", TRIP_FILLING, {}, {}), StandCmd("T-5", 1, "box_blue")]
    assert core.switch_waits() == "stand box job running"


def test_cancel_goes_out_and_estop_keeps_unsent_stand():
    core, now, _ = recorded()
    core.tick()
    core.on_trip_command("abort_trip", "T-5", {})
    assert [c for c in core.tick() if isinstance(c, StandCancelCmd)] == [StandCancelCmd("T-5", 1)]
    # 비상정지 때 아직 내보내지 않은 StandCmd는 지우지 않는다(노드가 막고 REJECTED를 돌려줌)
    core, now, _ = recorded()
    core.orchestrator.step_stand(now[0])
    core._pump()
    core.set_estop(True)
    out = core.tick()
    assert StandCmd("T-5", 1, "box_blue") in out and StandCancelCmd("T-5", 1) in out


def test_stand_inputs_are_recorded_and_play_back_the_same(tmp_path, monkeypatch):
    core, now, lines = recorded()
    core.tick()
    core.on_stand_feedback("T-5", 1, "PICK")
    now[0] = 1.0
    core.on_stand_result("T-5", 1, False, "NOT_READY", "PLATE", False)
    core.tick()
    now[0] = 4.0
    core.tick()
    core.on_stand_result("T-5", 2, True, "", "", False)
    core.tick()
    ins = [json.loads(line)["in"] for line in lines[1:] if '"in"' in line]
    assert {"on_stand_ready", "on_stand_feedback", "on_stand_result",
            "on_rl_basket_ready"} <= set(ins)
    assert not any("unrecordable" in line for line in lines)
    assert any('"out": "StandCmd"' in line for line in lines)
    path = tmp_path / "run.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = _replay(path, monkeypatch)
    assert result.compared and result.same, (result.line, result.recorded, result.produced)
