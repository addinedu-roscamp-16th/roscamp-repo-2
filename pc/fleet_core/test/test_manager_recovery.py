"""복구 입력(recover_trips · reset_orders · has_revived_hold)과 배정 열림의 매니저 통과 · 기록 · 재생 (C-01 ②)."""
import importlib.util
import json
import sys
from dataclasses import replace
from pathlib import Path

from core_helpers import codes
from fleet_core.common.commands import OpenTripIn
from fleet_core.common.params import load_params
from fleet_core.manager import FleetManager
from test_manager import O1, O2, SITE, report

REPLAY = Path(__file__).parents[3] / "tools" / "replay.py"


def _core(lines=None):
    now = [0.0]
    core = FleetManager(SITE, load_params(), ["r1"], lambda: now[0])
    if lines is not None:
        core.record_to(lines.append)
    report(core, "r1", "P-1")
    return core


def _replay(path, monkeypatch):
    spec = importlib.util.spec_from_file_location("replay_tool", REPLAY)
    tool = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, tool)
    spec.loader.exec_module(tool)
    return tool.replay(path)


def _held():
    return OpenTripIn("O-001", "HELD", "FLEET_RESTART", "r1", {"A": 1}, {"A": 1}, {})


def test_recovery_inputs_are_recorded_and_play_back_the_same(tmp_path, monkeypatch):
    lines = []
    core = _core(lines)
    core.set_dispatch_gate({"mode", "recovery"})
    core.on_order_board("RUN", [O1, O2])
    core.recover_trips(frozenset({"O-001", "O-002"}), (_held(),))
    core.recover_trips(frozenset(), ())  # 빈 목록도 기록 · 재생
    core.set_dispatch_gate(set())
    assert core.has_revived_hold("r1") and core.force_ship("O-001") == (True, "")
    core.reset_orders()
    core.tick()
    ins = [json.loads(line)["in"] for line in lines[1:] if '"in"' in line]
    assert {"recover_trips", "reset_orders"} <= set(ins)
    assert "has_revived_hold" not in ins and not any("unrecordable" in line for line in lines)
    path = tmp_path / "run.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = _replay(path, monkeypatch)
    assert result.compared and result.same, (result.line, result.recorded, result.produced)


def test_bad_recovery_inputs_are_refused(tmp_path, monkeypatch):
    lines = []
    core = _core(lines)
    core.on_order_board("RUN", [O1])
    core.recover_trips(frozenset({"O-001"}), (_held(),))
    core.recover_trips("O-001", ())
    out = core.tick()
    assert codes(out).count("INPUT_REJECTED") == 1
    core.recover_trips({"O-001"}, ({"trip_id": "x"},))
    bad_items = OpenTripIn("O-009", "HELD", "FLEET_RESTART", "r1", {"A": 0}, {}, {})
    core.recover_trips({"O-009"}, (bad_items,))
    core.recover_trips({"O-001"}, (_held(), _held()))
    core.recover_trips({1, "a"}, ())  # 순서를 못 매기는 섞인 종류
    for bad in ({"status": None}, {"reason": 3}, {"robot_id": None}):  # 글자가 아닌 칸(M3)
        core.recover_trips({"O-001"}, (replace(_held(), **bad),))
    out = core.tick()
    assert codes(out).count("INPUT_REJECTED") == 7
    assert not any("unrecordable" in line for line in lines)
    assert core.has_revived_hold("r1") is True
    assert core.has_revived_hold("zz") is False
    path = tmp_path / "bad.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = _replay(path, monkeypatch)
    assert result.compared and result.same, (result.line, result.recorded, result.produced)


def test_the_gate_reaches_the_order_core_through_the_manager():
    core = _core()
    core.on_order_board("RUN", [O1])
    core.set_dispatch_gate({"recovery"})
    assert core.force_ship("O-001") == (False, "NOT_READY")
