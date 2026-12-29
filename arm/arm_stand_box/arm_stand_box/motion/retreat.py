# ---- 세운 뒤 HOME으로 돌아가는 길과, 움직이기 전의 거리 검사 ----
# 길은 하나다: 위 · 뒤로 조금 뺀 뒤(J2 +15도, J4 -10도) HOME. 실물 실험에서 사람이 쓰던 방법이다(보고서 46.2절).
# 끝 자세와 상자 위치는 회차마다 다르므로, 매번 계산해서 상자나 작업판에 너무 가까우면 움직이지 않고 사람을 부른다.
# 팔은 팔꿈치 - 손목 - 플랜지 - TCP를 잇는 선에 두께를 준 것으로, 상자는 직육면체로 본다.
import numpy as np

from arm_stand_box.motion import kinematics as kin
from arm_stand_box.motion.step_plan import BOX_SIZE_M, FLOOR_Z_MM

HOME_DEG = np.zeros(6)
BACK_OFF_DEG = np.array([0.0, 15.0, 0.0, -10.0, 0.0, 0.0])
ARM_RADIUS_MM = 25.0          # 선에서 팔 · 그리퍼 겉면까지. 실물 기록의 "선 상자까지 17 mm"와 맞춘 값
MIN_BOX_MM = 10.0
MIN_FLOOR_MM = 10.0


def _arm_points(q_deg):
    """→ (N, 3) m. 팔꿈치부터 TCP까지."""
    flange, axes = kin.joint_chain(np.radians(q_deg))
    corners = [axes[2][1], axes[3][1], axes[4][1], flange[:3, 3], (flange @ kin.TCP_IN_FLANGE)[:3, 3]]
    return np.vstack([np.linspace(a, b, 8) for a, b in zip(corners, corners[1:], strict=False)])


def _gaps_mm(q_deg, box):
    points = _arm_points(q_deg)
    inside_box = (points - box.pos_m) @ kin.quat_to_R(box.quat_wxyz)
    outside = np.maximum(np.abs(inside_box) - BOX_SIZE_M / 2, 0)
    return (np.linalg.norm(outside, axis=1).min() * 1000 - ARM_RADIUS_MM,
            points[:, 2].min() * 1000 - FLOOR_Z_MM)


def plan(q_deg, box):
    """→ (거칠 관절각 목록, 상자까지 최소 거리 mm, 작업판까지 최소 높이 mm)."""
    q = np.asarray(q_deg, float)
    stops = [q, q + BACK_OFF_DEG, HOME_DEG]
    gaps = [_gaps_mm(a + (b - a) * s, box)
            for a, b in zip(stops, stops[1:], strict=False) for s in np.linspace(0, 1, 61)]
    box_mm, floor_mm = np.min(gaps, axis=0)
    return stops[1:], float(box_mm), float(floor_mm)


def is_clear(box_mm, floor_mm) -> bool:
    return box_mm >= MIN_BOX_MM and floor_mm >= MIN_FLOOR_MM
