"""집기 계산(motion/pick_geom.py)이 옮겨 온 원본(~/jetcobot_rl_real/box_lay5.py)과 같은 답을 내는지."""
from dataclasses import replace

import numpy as np
import pytest
from arm_stand_box.motion import pick_geom as pg
from arm_stand_box.settings import PickParams

V3 = (-0.46, -4.86, 1.68, -0.06, 0.0, 0.0)          # box_lay가 쓴 영점(k2f_frame v3)
J6 = np.array([0, 0, 0, 0, 0, 39.19])               # 원본 기록은 노트북 각(서보 J6 − 39.19)
# 2026-12-20 01:33 box_lay5 실물 실행(--depth 24): HOME에서 잰 상자와 그때 계산 · 보낸 목표(logs/box_lay5_20261220_013336)
BOX = (308.08553170054336, -52.03868270347941, -1.4293142333194355)
PRE = [0.95, -54.76, -31.25, 14.08, -0.46, -127.34]
DESCEND_1 = [0.94, -56.98, -31.41, 16.47, -0.47, -127.35]


def params(**changes):
    return replace(PickParams(), zero_offset_deg=V3, **changes)


def test_the_gripper_model_is_the_original():
    assert pg.inner(0) == pytest.approx(15.0, abs=0.1)
    assert pg.inner(100) == pytest.approx(49.7, abs=0.1)
    assert pg.inner(pg.V_BOX) == pytest.approx(35.0, abs=0.1)


def test_the_frame_turns_servo_angles_into_model_angles_and_back():
    frame = pg.Frame(V3)
    q = np.array([10.0, -20.0, 30.0, -40.0, 5.0, -88.0])
    assert np.degrees(frame.to_model_rad(q)) == pytest.approx(q + V3)
    assert frame.to_sdk_deg(frame.to_model_rad(q)) == pytest.approx(q)
    with pytest.raises(ValueError):
        pg.Frame([0.0] * 5)


def test_the_grasp_plan_matches_the_real_run_of_box_lay5():
    plan = pg.plan_grasp(pg.Frame(V3), *BOX, params(depth_mm=24.0))
    assert plan["p0"] == -15.0
    assert plan["pre"] - J6 == pytest.approx(PRE, abs=0.02)
    assert plan["approach"][0] - J6 == pytest.approx(DESCEND_1, abs=0.02)
    assert len(plan["approach"]) == 6
    assert plan["gap_finger"] == pytest.approx(4.0, abs=0.05)       # 원본 출력 "손가락 4.0 · 몸체 25.8 mm"
    assert plan["gap_body"] == pytest.approx(25.8, abs=0.05)


def test_the_lift_raises_the_fingertips_by_lift_mm():
    frame = pg.Frame(V3)
    plan = pg.plan_grasp(frame, *BOX, params())
    rise = (frame.tcp(plan["lift"])[2, 3] - frame.tcp(plan["grasp"])[2, 3]) * 1000
    assert rise == pytest.approx(8.0, abs=0.3)


def test_a_box_out_of_reach_has_no_plan():
    with pytest.raises(pg.PlanError):
        pg.plan_grasp(pg.Frame(V3), 520.0, -52.0, 0.0, params())


def test_a_leg_into_the_plate_or_the_box_is_not_clear():
    frame, g = pg.Frame(V3), params()
    plan = pg.plan_grasp(frame, *BOX, g)
    box = pg.box_of(BOX[0], BOX[1], BOX[2])
    ok, _ = pg.leg_clear(frame, pg.j2_up(plan["pre"]), plan["pre"], g.open_value, g, box, 10.0)
    assert ok
    low = plan["grasp"] + [0, -12, 0, 0, 0, 0]                       # 더 숙임 → 바닥
    ok, worst = pg.leg_clear(frame, plan["grasp"], low, g.open_value, g)
    assert not ok and worst["finger_floor"] < g.min_finger_floor_mm
    ok, worst = pg.leg_clear(frame, plan["pre"], plan["grasp"], 0, g, box, 10.0)   # 닫힌 손으로 상자에 내려감
    assert not ok and worst["box"] < 10.0


def _tips(frame, q_sdk, v=100):
    """원본 box_lay3 photos()의 손끝 8점 계산을 그대로."""
    T = frame.tcp(q_sdk)
    g = pg.inner(v) / 2
    return [T[:3, :3] @ np.array([s * (g + a), b, -pg.ret(v)]) + T[:3, 3] * 1000
            for s in (-1, 1) for a in (0, 10) for b in (-7, 7)]


def test_the_j6_zero_shift_is_applied_exactly_once():
    """서보 각(노트북 각 + 39.19)으로 계산한 손끝이 원본 기록과 같아야 한다. 안 더하거나 두 번 더하면 크게 어긋난다."""
    import json
    from pathlib import Path
    data = json.loads((Path(__file__).parent / "data" / "box_lay3_pred_20261220.json").read_text(encoding="utf-8"))
    laptop = np.array(data["joints_laptop_deg"])
    want = np.array(list(data["pred_tip_mm"].values()))
    frame = pg.Frame(V3)

    def error(q_sdk):
        got = np.array(_tips(frame, q_sdk))
        return float(max(np.linalg.norm(got - w, axis=1).min() for w in want))
    assert error(laptop + J6) < 0.05                     # 한 번(원본은 소수 둘째 자리까지 기록)
    assert error(laptop) > 10 and error(laptop + 2 * J6) > 10   # 안 함 · 두 번
