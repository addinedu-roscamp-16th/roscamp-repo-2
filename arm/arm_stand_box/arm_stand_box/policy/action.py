# 학습에 쓴 행동 해석 코드(reference_source/action.py) 그대로. 상수는 rl_config.py에서 옮겼고 시험 코드는 뺐다.
import math

import torch

from arm_stand_box.policy.observation import normalize_quat, quat_multiply, quat_rotate

ACTION_DIM = 6
MIN_TRANSLATION = 0.005   # m
MAX_TRANSLATION = 0.010   # m
MAX_ROTATION_DEG = 10.0


# ============================================================
# Vector magnitude limit
# ============================================================

def limit_vector_norm(vector, min_norm, max_norm):

    norm = torch.linalg.vector_norm(
        vector, dim=-1, keepdim=True
    )

    target_norm = torch.clamp(
        norm,
        min=min_norm,
        max=max_norm,
    )

    scale = target_norm / norm.clamp_min(1e-8)

    return torch.where(
        norm > 1e-8,
        vector * scale,
        torch.zeros_like(vector),
    )


# ============================================================
# Rotation vector -> Quaternion (WXYZ)
# ============================================================

def rotvec_to_quat(rotvec):

    angle = torch.linalg.vector_norm(
        rotvec,
        dim=-1,
        keepdim=True,
    )

    half_angle = angle / 2.0

    # sin(angle / 2) / angle
    scale = 0.5 * torch.sinc(
        half_angle / math.pi
    )

    quat = torch.cat(
        [
            torch.cos(half_angle),
            rotvec * scale,
        ],
        dim=-1,
    )

    return normalize_quat(quat)


# ============================================================
# Actor output -> TCP displacement
# ============================================================

def decode_action(action):
    """
    action: (N, 6)

    Returns
    -------
    delta_pos: (N, 3), meter
    delta_rot: (N, 3), radian

    Both expressed in TCP frame.
    """

    assert action.shape[-1] == ACTION_DIM

    if not torch.isfinite(action).all():
        raise ValueError("Non-finite action")

    action = torch.clamp(
        action, -1.0, 1.0
    )

    # TCP translation
    delta_pos = (
        action[..., :3] * MAX_TRANSLATION
    )

    delta_pos = limit_vector_norm(
        delta_pos,
        MIN_TRANSLATION,
        MAX_TRANSLATION,
    )

    # TCP rotation
    max_rotation = math.radians(
        MAX_ROTATION_DEG
    )

    delta_rot = (
        action[..., 3:] * max_rotation
    )

    delta_rot = limit_vector_norm(
        delta_rot,
        0.0,
        max_rotation,
    )

    return delta_pos, delta_rot


# ============================================================
# TCP displacement -> Target pose
# ============================================================

def compute_target_pose(
    tcp_pos,
    tcp_quat,
    action,
):
    """
    tcp_pos:  (N, 3), world frame
    tcp_quat: (N, 4), WXYZ
    action:   (N, 6)

    Returns
    -------
    target_pos:  (N, 3)
    target_quat: (N, 4)
    """

    tcp_quat = normalize_quat(tcp_quat)

    delta_pos, delta_rot = decode_action(
        action
    )

    # TCP local translation -> world
    delta_pos_world = quat_rotate(
        tcp_quat,
        delta_pos,
    )

    target_pos = (
        tcp_pos + delta_pos_world
    )

    # TCP local rotation
    delta_quat = rotvec_to_quat(
        delta_rot
    )

    target_quat = normalize_quat(
        quat_multiply(
            tcp_quat,
            delta_quat,
        )
    )

    return target_pos, target_quat
