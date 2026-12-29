# 학습에 쓴 관측 생성 코드(reference_source/observation.py) 그대로. 시험 코드만 뺐다.
import math

import torch

OBS_DIM = 44


# ============================================================
# Quaternion utilities (WXYZ)
# ============================================================

def normalize_quat(q):
    q = q / torch.linalg.vector_norm(
        q, dim=-1, keepdim=True
    ).clamp_min(1e-8)

    # q와 -q의 표현 통일
    return torch.where(q[..., :1] < 0, -q, q)


def quat_conjugate(q):
    return torch.cat(
        [q[..., :1], -q[..., 1:]],
        dim=-1,
    )


def quat_multiply(q1, q2):
    w1, v1 = q1[..., :1], q1[..., 1:]
    w2, v2 = q2[..., :1], q2[..., 1:]

    w = w1 * w2 - (v1 * v2).sum(
        dim=-1, keepdim=True
    )

    v = (
        w1 * v2
        + w2 * v1
        + torch.cross(v1, v2, dim=-1)
    )

    return torch.cat([w, v], dim=-1)


def quat_rotate(q, v):
    q_vec = q[..., 1:]
    q_w = q[..., :1]

    t = 2.0 * torch.cross(q_vec, v, dim=-1)

    return v + q_w * t + torch.cross(
        q_vec, t, dim=-1
    )


def quat_rotate_inverse(q, v):
    return quat_rotate(quat_conjugate(q), v)


# ============================================================
# Box tilt
# ============================================================

def compute_box_tilt(box_quat):
    """
    박스 로컬 Z축과 월드 Z축 사이의 각도.

    반환 단위: radian
    """

    q = normalize_quat(box_quat)

    x = q[..., 1]
    y = q[..., 2]

    # Rotation matrix R[2, 2]
    r33 = 1.0 - 2.0 * (x * x + y * y)

    theta = torch.acos(
        torch.clamp(r33, -1.0, 1.0)
    )

    return theta.unsqueeze(-1)


# ============================================================
# Closest point on box surface
# ============================================================

def closest_surface_point(point, half_size):
    """
    박스 로컬 좌표계 기준.

    point:     (N, 3)
    half_size: (N, 3)

    반환: 직육면체 표면 위 최근접점 (N, 3)
    """

    # 박스 내부 또는 외부의 최근접 위치
    clamped = torch.maximum(
        torch.minimum(point, half_size),
        -half_size,
    )

    candidates = []

    # 6개의 면에 대한 최근접점 계산
    for axis in range(3):
        for sign in (-1.0, 1.0):

            candidate = clamped.clone()

            candidate[..., axis] = (
                sign * half_size[..., axis]
            )

            candidates.append(candidate)

    candidates = torch.stack(candidates, dim=1)

    distances_sq = (
        candidates - point.unsqueeze(1)
    ).square().sum(dim=-1)

    nearest_idx = distances_sq.argmin(dim=1)

    batch_idx = torch.arange(
        point.shape[0],
        device=point.device,
    )

    return candidates[batch_idx, nearest_idx]


# ============================================================
# Closest point on box edges
# ============================================================

def closest_edge_point(point, half_size):
    """
    박스의 12개 모서리 선분 중 최근접점 계산.

    point:     (N, 3)
    half_size: (N, 3)

    반환: 모서리 위 최근접점 (N, 3)
    """

    clamped = torch.maximum(
        torch.minimum(point, half_size),
        -half_size,
    )

    candidates = []

    # 각 축에 평행한 모서리 4개씩
    for free_axis in range(3):

        fixed_axes = [
            axis for axis in range(3)
            if axis != free_axis
        ]

        axis1, axis2 = fixed_axes

        for sign1 in (-1.0, 1.0):
            for sign2 in (-1.0, 1.0):

                candidate = clamped.clone()

                candidate[..., axis1] = (
                    sign1 * half_size[..., axis1]
                )

                candidate[..., axis2] = (
                    sign2 * half_size[..., axis2]
                )

                candidates.append(candidate)

    candidates = torch.stack(candidates, dim=1)

    distances_sq = (
        candidates - point.unsqueeze(1)
    ).square().sum(dim=-1)

    nearest_idx = distances_sq.argmin(dim=1)

    batch_idx = torch.arange(
        point.shape[0],
        device=point.device,
    )

    return candidates[batch_idx, nearest_idx]


# ============================================================
# Observation construction
# ============================================================

def build_observation(
    tcp_pos,
    tcp_quat,
    box_pos,
    box_quat,
    box_size,
    joint_angles,
    flange_pos,
    flange_quat,
    env_origin=None,
):
    """
    Actor / Critic 공통 44D Observation.

    Parameters
    ----------
    tcp_pos:  (N, 3), meter
    tcp_quat: (N, 4), WXYZ

    box_pos:  (N, 3), meter
    box_quat: (N, 4), WXYZ

    box_size: (N, 3), meter
    env_origin: (N, 3), optional

    Returns
    -------
    observation: (N, 44)
    """

    tcp_quat = normalize_quat(tcp_quat)
    box_quat = normalize_quat(box_quat)

    flange_quat = normalize_quat(flange_quat)

    if env_origin is not None:
        flange_world_pos = flange_pos - env_origin
    else:
        flange_world_pos = flange_pos

    # --------------------------------------------------------
    # 1. TCP 기준 박스 상대 위치 (3)
    # --------------------------------------------------------

    relative_pos = quat_rotate_inverse(
        tcp_quat,
        box_pos - tcp_pos,
    )

    # --------------------------------------------------------
    # 2. TCP 기준 박스 상대 회전 (4)
    # --------------------------------------------------------

    relative_quat = normalize_quat(
        quat_multiply(
            quat_conjugate(tcp_quat),
            box_quat,
        )
    )

    # --------------------------------------------------------
    # 3. 환경별 월드 위치
    # --------------------------------------------------------

    if env_origin is not None:
        tcp_world_pos = tcp_pos - env_origin
        box_world_pos = box_pos - env_origin
    else:
        tcp_world_pos = tcp_pos
        box_world_pos = box_pos

    # --------------------------------------------------------
    # 4. 박스 기울기 (1)
    # --------------------------------------------------------

    theta = compute_box_tilt(box_quat)

    normalized_theta = theta / (math.pi / 2.0)

    # --------------------------------------------------------
    # 5. TCP 위치를 박스 로컬 좌표계로 변환
    # --------------------------------------------------------

    tcp_in_box = quat_rotate_inverse(
        box_quat,
        tcp_pos - box_pos,
    )

    half_size = box_size / 2.0

    # --------------------------------------------------------
    # 6. 최근접 표면점 (3)
    # --------------------------------------------------------

    surface_local = closest_surface_point(
        tcp_in_box,
        half_size,
    )

    surface_world = (
        box_pos
        + quat_rotate(box_quat, surface_local)
    )

    surface_vector = quat_rotate_inverse(
        tcp_quat,
        surface_world - tcp_pos,
    )

    # --------------------------------------------------------
    # 7. 최근접 모서리점 (3)
    # --------------------------------------------------------

    edge_local = closest_edge_point(
        tcp_in_box,
        half_size,
    )

    edge_world = (
        box_pos
        + quat_rotate(box_quat, edge_local)
    )

    edge_vector = quat_rotate_inverse(
        tcp_quat,
        edge_world - tcp_pos,
    )

    # --------------------------------------------------------
    # 8. 최종 44D Observation
    # --------------------------------------------------------

    observation = torch.cat(
        [
            relative_pos,       # 3
            relative_quat,      # 4

            tcp_world_pos,      # 3
            tcp_quat,           # 4

            box_world_pos,      # 3
            box_quat,           # 4

            box_size,           # 3
            normalized_theta,   # 1

            surface_vector,     # 3
            edge_vector,        # 3

            joint_angles,       # 6
            flange_world_pos,   # 3
            flange_quat,        # 4
        ],
        dim=-1,
    )

    assert observation.shape[-1] == OBS_DIM

    return observation
