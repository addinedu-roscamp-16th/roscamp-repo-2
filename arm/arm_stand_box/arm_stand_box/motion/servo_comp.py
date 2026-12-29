# ---- 서보 추종 오차 보상 B1: 보내는 명령에만 더한다(IK 목표와 관측은 그대로) ----
# 원본: 실물 코드 servo_comp.py(v2) + servo_comp_j3.py(new36). 계수는 이 팔 한 대에서 잰 값이다.
#   J3 밖: 예상 오차 = w_dir · 방향 + w_tau · τ, 명령 = 목표 − 예상 오차
#   J3   : 상승 · 하강 · 유지로 나눈 모델
#   관절마다 보상은 ±1.5° 안. τ는 그 자세의 중력 크기 근사다.
import numpy as np

from arm_stand_box.assets import load_json
from arm_stand_box.motion import kinematics as kin

FIT = load_json("calibration/servo_comp_v2.json")
J3_MODEL = load_json("calibration/servo_comp_j3.json")
MAX_COMP_DEG = 1.5
LO, HI = np.degrees(kin.LOWER), np.degrees(kin.UPPER)
J3 = 2


def gravity_tau(q_deg):
    """관절 하나를 돌릴 때 팔의 근사 무게점 높이가 바뀌는 크기(0.1 m/rad 단위)."""
    q = np.radians(q_deg)
    h = 1e-4

    def points(angles):
        flange, axes = kin.joint_chain(angles)
        tcp = flange @ kin.TCP_IN_FLANGE
        return np.array([axes[2][1], axes[3][1], flange[:3, 3], (flange[:3, 3] + tcp[:3, 3]) / 2])

    z0 = points(q)[:, 2].sum()
    g = np.zeros(6)
    for k in range(6):
        dq = np.zeros(6)
        dq[k] = h
        g[k] = (points(q + dq)[:, 2].sum() - z0) / h
    return g * 1000 / 100


def _j3_comp(now_deg, target_deg, tau_mm, model):
    line = {k: v[0] + v[1] * tau_mm for k, v in model["lines"].items()}
    d = target_deg - now_deg
    if d > model["eps_deg"]:
        comp = min(max(line["b_up"], 0.0), model["lim_deg"])
    elif d < -model["eps_deg"]:
        comp = min(max(-line["e_dn"], 0.0), model["lim_deg"])
    else:
        comp = 0.0
    return float(np.clip(comp, -MAX_COMP_DEG, MAX_COMP_DEG))


def compensated_command(q_now_deg, q_target_deg, fit=FIT, j3_model=J3_MODEL):
    """지금 실측과 IK 목표(도) → 보낼 관절 명령(도). 계수는 프로필에서 다른 파일로 바꿀 수 있다."""
    now = np.asarray(q_now_deg, float)
    target = np.asarray(q_target_deg, float)
    d = target - now
    direction = np.where(np.abs(d) >= 0.5, np.sign(d), 0.0)
    tau = gravity_tau(target)
    expected = np.array([fit[str(j + 1)]["w_dir"] * direction[j] + fit[str(j + 1)]["w_tau"] * tau[j]
                         for j in range(6)])
    command = np.clip(target + np.clip(-expected, -MAX_COMP_DEG, MAX_COMP_DEG), LO, HI)
    t3 = float(target[J3])
    comp3 = _j3_comp(float(now[J3]), t3, float(tau[J3] * 100), j3_model)
    command[J3] = float(np.clip(t3 + comp3, LO[J3], HI[J3]))
    return command
