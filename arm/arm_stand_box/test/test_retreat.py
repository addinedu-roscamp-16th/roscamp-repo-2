"""HOME 복귀: 길과 거리 검사(실물 회차의 끝 자세), 상자가 섰을 때만 돌아가는지."""
import json
from importlib.util import find_spec
from pathlib import Path

import numpy as np
import pytest
from arm_stand_box.vision.box_pose import BoxPose

HAS_TORCH = find_spec("torch") is not None
pytestmark = pytest.mark.skipif(not HAS_TORCH, reason="torch is only in the stand_box venv")
if HAS_TORCH:
    from arm_stand_box.motion import retreat

REAL = json.loads((Path(__file__).parent / "data" / "real_steps.json").read_text(encoding="utf-8"))


def last_step(name):
    step = REAL[name]["steps"][-1]
    return np.array(step["q"]), BoxPose(np.array(step["box_mm"]) / 1000, np.array(step["box_quat"]), 0.0)


def test_the_way_back_from_a_real_success_is_clear():
    q, box = last_step("rl_episode_comp_20261214_172801_ep20s")
    stops, box_mm, floor_mm = retreat.plan(q, box)
    assert np.allclose(stops[0] - q, [0, 15, 0, -10, 0, 0]) and np.allclose(stops[1], 0)
    assert retreat.is_clear(box_mm, floor_mm) and box_mm > 20 and floor_mm > 30


def test_too_close_to_the_box_is_not_clear():
    q, box = last_step("rl_episode_comp_20261214_174426_ep20s")          # 그리퍼가 누운 상자에 붙어 끝난 회차
    _, box_mm, floor_mm = retreat.plan(q, box)
    assert not retreat.is_clear(box_mm, floor_mm)


def test_home_itself_stays_home():
    stops, *_ = retreat.plan(np.zeros(6), BoxPose(np.array([0.3, 0, 0.04]), np.array([1.0, 0, 0, 0]), 0.0))
    assert np.allclose(stops[-1], 0)
