# ---- RL 한 걸음 계산: 실측 관절 · 상자 자세 → 보낼 관절 명령. 로봇에는 아무것도 보내지 않는다 ----
# 원본: 실물 코드 rl_core.py와 rl_episode_comp.py의 걸음 계산(전송 앞까지). 검사 순서도 같다.
# 기본값은 실물에서 가장 많이 시험한 조건(ep20s · 이동 1.5배 · B1, 15회 중 5회 섬)의 실행 옵션이다.
from dataclasses import dataclass

import numpy as np
import torch
from scipy.spatial.transform import Rotation

from arm_stand_box.motion import kinematics as kin
from arm_stand_box.motion.servo_comp import compensated_command, gravity_tau
from arm_stand_box.policy.action import compute_target_pose
from arm_stand_box.policy.actor import act
from arm_stand_box.policy.observation import build_observation

BOX_SIZE_M = np.array([0.06, 0.08, 0.035])
FLOOR_Z_MM = 12.5                                                  # 베이스 기준 작업판 높이(정합값)
FIRMWARE_MAX_DEG = np.array([168, 135, 150, 145, 165, 180.0])      # 펌웨어는 이 밖의 목표를 조용히 무시한다

OK = "ok"
IK_FAILED = "ik_failed"                        # 이번 걸음은 움직이지 않고 다음 걸음으로
OUTSIDE_FIRMWARE_LIMITS = "outside_firmware_limits"
STEP_TOO_LARGE = "step_too_large"
FLOOR_RISK = "floor_risk"


@dataclass(frozen=True)
class StepParams:
    target_scale: float = 1.5        # 정책이 낸 TCP 이동 · 회전의 배율
    min_tcp_h_mm: float = 20.0       # 목표 TCP 높이 하한(작업판 위). 0이면 하한 없이 처짐 허용을 쓴다
    max_step_deg: float = 30.0       # 한 걸음 관절 이동 한도. Pi 중계의 --max-step-deg와 같아야 한다
    shape_offset_mm: float = 8.0     # 실물 손가락이 시뮬레이션 TCP보다 낮은 만큼
    floor_margin_mm: float = 1.0     # 바닥 여유


@dataclass(frozen=True)
class StepPlan:
    status: str
    action: np.ndarray               # 정책 출력 6개
    tcp_target_mm: np.ndarray
    policy_target_h_mm: float        # 높이 하한을 적용하기 전 목표 높이
    height_clamped: bool
    q_target: np.ndarray | None = None      # IK 목표(도)
    q_command: np.ndarray | None = None     # 보상을 더한 명령(도). status가 ok일 때만 보낸다
    path_min_h_mm: float | None = None


# ---- 높이 ----
def tcp_height_mm(q_deg) -> float:
    return float(kin.fast_tcp_fk(np.radians(q_deg))[2, 3] * 1000 - FLOOR_Z_MM)


def path_min_height_mm(q0_deg, q1_deg) -> float:
    return min(tcp_height_mm(q0_deg + (q1_deg - q0_deg) * s) for s in np.linspace(0, 1, 21))


# ---- 관측 ----
def make_observation(q_deg, box_pos_m, box_quat_wxyz):
    """SDK 관절각(도)과 베이스 기준 상자 자세 → (관측 (44,) float32, TCP 자세 4x4)."""
    q = np.radians(np.asarray(q_deg, float))
    flange, tcp = kin.flange_fk(q), kin.tcp_fk(q)
    joints = 2 * (q - kin.LOWER) / (kin.UPPER - kin.LOWER) - 1

    def row(v):
        return torch.as_tensor(np.asarray(v, float), dtype=torch.float32).unsqueeze(0)

    obs = build_observation(
        row(tcp[:3, 3]), row(kin.quat_wxyz(tcp[:3, :3])), row(box_pos_m), row(box_quat_wxyz),
        row(BOX_SIZE_M), row(joints), row(flange[:3, 3]), row(kin.quat_wxyz(flange[:3, :3])))[0]
    return obs.numpy(), tcp


# ---- 한 걸음 ----
def _target_tcp(tcp, action, scale):
    pos, quat = compute_target_pose(
        torch.tensor(tcp[:3, 3], dtype=torch.float32)[None],
        torch.tensor(kin.quat_wxyz(tcp[:3, :3]), dtype=torch.float32)[None], action[None])
    target = kin.pose(pos[0].numpy().astype(float), quat[0].numpy().astype(float))
    if scale != 1.0:
        dpos = target[:3, 3] - tcp[:3, 3]
        drot = Rotation.from_matrix(tcp[:3, :3].T @ target[:3, :3]).as_rotvec()
        target[:3, 3] = tcp[:3, 3] + scale * dpos
        target[:3, :3] = tcp[:3, :3] @ Rotation.from_rotvec(scale * drot).as_matrix()
    return target


def plan_step(actor, q_deg, box_pos_m, box_quat_wxyz, params: StepParams,
              track_sag_mm: float = 10.0, compensate=compensated_command) -> StepPlan:
    """track_sag_mm: 지금까지 본 처짐. min_tcp_h_mm이 0일 때만 바닥 검사에 쓴다.

    compensate(지금 관절, 목표 관절) → 보낼 명령. 기본은 B1.
    """
    q = np.asarray(q_deg, float)
    obs, tcp = make_observation(q, box_pos_m, box_quat_wxyz)
    action = act(actor, obs)
    target = _target_tcp(tcp, action, params.target_scale)
    policy_h = float(target[2, 3] * 1000 - FLOOR_Z_MM)
    clamped = params.min_tcp_h_mm > 0 and policy_h < params.min_tcp_h_mm
    if clamped:
        target[2, 3] = (params.min_tcp_h_mm + FLOOR_Z_MM) / 1000.0
    q_ik, converged, _ = kin.ik(target, np.radians(q))
    common = dict(action=action.numpy(), tcp_target_mm=target[:3, 3] * 1000,
                  policy_target_h_mm=policy_h, height_clamped=clamped)
    if not converged:
        return StepPlan(IK_FAILED, **common)

    q_target = np.degrees(q_ik)
    command = compensate(q, q_target)
    common.update(q_target=q_target, q_command=command)
    if np.any(np.abs(command) > FIRMWARE_MAX_DEG - 0.5):
        return StepPlan(OUTSIDE_FIRMWARE_LIMITS, **common)
    if float(np.abs(command - q).max()) > params.max_step_deg:
        return StepPlan(STEP_TOO_LARGE, **common)
    h_min = min(path_min_height_mm(q, q_target), path_min_height_mm(q, command))
    sag = 0.0 if params.min_tcp_h_mm > 0 else track_sag_mm
    risky = h_min - params.shape_offset_mm - sag < params.floor_margin_mm
    return StepPlan(FLOOR_RISK if risky else OK, path_min_h_mm=h_min, **common)


# ---- B2: J2가 올라가는 걸음을 두 번에 나눠 보내는 명령(기본 조건에서는 쓰지 않음) ----
def two_stage_j2(q_deg, plan: StepPlan, params: StepParams):
    """→ (1단계 명령, 2단계 명령). 나눌 필요가 없거나 1단계가 안전 검사에 걸리면 None."""
    q = np.asarray(q_deg, float)
    target2 = plan.q_target[1]
    if target2 - q[1] <= 0.3:
        return None
    first, second = plan.q_command.copy(), plan.q_command.copy()
    first[1] = min(target2 + 4.0, FIRMWARE_MAX_DEG[1] - 0.5)
    second[1] = target2 + (0.144 + 0.00117 * float(gravity_tau(plan.q_target)[1] * 100))
    too_low = path_min_height_mm(q, first) - params.shape_offset_mm < params.floor_margin_mm
    if too_low or float(np.abs(first - q).max()) > params.max_step_deg:
        return None
    return first, second
