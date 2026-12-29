"""실물 회차 기록과 같은 행동 · 목표 · 명령이 나오는지, 안전 검사가 걸리는지 본다(로봇 · 카메라 없음)."""
import json
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path

import numpy as np
import pytest
from arm_stand_box import assets

# 파일 전체를 importorskip으로 건너뛰면 ROS의 pytest 플러그인이 다른 시험 파일까지 모으지 않아, 시험마다 건너뛴다.
HAS_TORCH = find_spec("torch") is not None
if HAS_TORCH:
    from arm_stand_box.motion import step_plan as sp
    from arm_stand_box.policy.actor import load_actor
needs_torch = pytest.mark.skipif(not HAS_TORCH, reason="torch is only in the stand_box venv")

REAL = json.loads((Path(__file__).parent / "data" / "real_steps.json").read_text(encoding="utf-8"))
START_DEG = [-12.85, -26.58, -123.23, 80.67, -6.86, -73.24]
START_BOX = ([0.2732, -0.05, 0.03], [1.0, 0.0, 0.0, 0.0])
TOL = 1e-3          # 도 · mm. 만든 PC에서는 차이가 0이고, CPU가 다르면 float32 끝자리가 달라질 수 있다


@pytest.fixture(scope="module")
def actor():
    return load_actor("ep20s")


@needs_torch
@pytest.mark.parametrize("name", sorted(REAL))
def test_every_step_matches_the_real_run(actor, name):
    episode = REAL[name]
    params = sp.StepParams(**episode["params"])
    for step in episode["steps"]:
        plan = sp.plan_step(actor, step["q"], np.array(step["box_mm"]) / 1000, step["box_quat"],
                            params, step.get("track_sag_mm", 10.0))
        assert plan.status == step["status"], step["step"]
        assert plan.action == pytest.approx(step["action"], abs=1e-5)
        assert plan.tcp_target_mm == pytest.approx(step["tcp_target_mm"], abs=TOL)
        if "q_target" in step:
            assert plan.q_target == pytest.approx(step["q_target"], abs=TOL)
        if "q_cmd" in step:
            assert plan.q_command == pytest.approx(step["q_cmd"], abs=TOL)


@needs_torch
def test_the_defaults_are_the_tested_real_condition():
    successes = [e for e in REAL.values() if e["policy"] == "ep20s"]
    assert successes and all(sp.StepParams(**e["params"]) == sp.StepParams() for e in successes)


@needs_torch
def test_a_step_over_the_joint_limit_is_not_ok(actor):
    plan = sp.plan_step(actor, START_DEG, *START_BOX, replace(sp.StepParams(), max_step_deg=5.0))
    assert plan.status == sp.STEP_TOO_LARGE


@needs_torch
def test_a_path_too_close_to_the_floor_is_not_ok(actor):
    plan = sp.plan_step(actor, START_DEG, *START_BOX, replace(sp.StepParams(), floor_margin_mm=30.0))
    assert plan.status == sp.FLOOR_RISK


@needs_torch
def test_the_height_floor_lifts_a_low_target(actor):
    plan = sp.plan_step(actor, START_DEG, *START_BOX, replace(sp.StepParams(), min_tcp_h_mm=28.0))
    assert plan.height_clamped and plan.policy_target_h_mm < 28.0
    assert plan.tcp_target_mm[2] == pytest.approx(28.0 + sp.FLOOR_Z_MM)


def test_a_changed_policy_file_is_refused(monkeypatch):
    changed = {"ep20s": {**assets.MANIFEST["ep20s"], "sha256": "0" * 64}}
    monkeypatch.setattr(assets, "MANIFEST", changed)
    with pytest.raises(ValueError, match="sha256"):
        assets.model_path("ep20s")
    with pytest.raises(ValueError, match="unknown policy"):
        assets.model_path("ep99s")
