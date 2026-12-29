# ---- JetCobot 순기구학과 수치 IK ----
# 원본: 실물 코드 kinematics.py + kinematics_fast.py. 계산 순서까지 그대로 두었다.
#   flange_fk · tcp_fk: 관측을 만들 때 쓰는 FK(원본 kinematics.py)
#   fast_tcp_fk · ik: 높이 검사와 IK에 쓰는 FK(원본 kinematics_fast.py, 관절 프레임을 미리 계산)
# 관절 순서 J1 ~ J6과 부호는 SDK get_angles()와 같다. 길이 m, 각도 rad, 쿼터니언 WXYZ.
# TCP는 시뮬레이션 정의다. 실물 손가락 끝은 이보다 수 mm 낮다(step_plan의 shape_offset_mm).
import numpy as np

from arm_stand_box.assets import load_json

MODEL = load_json("kinematics/jetcobot_arm.json")
LOWER = np.array(MODEL["arm_lower_rad"])
UPPER = np.array(MODEL["arm_upper_rad"])


def _rot(axis, q):
    a = np.asarray(axis, float)
    a /= np.linalg.norm(a)
    K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    T = np.eye(4)
    T[:3, :3] = np.eye(3) + np.sin(q) * K + (1 - np.cos(q)) * K @ K
    return T


def flange_fk(q):
    """q (6,) rad → 4x4 로봇 베이스 → 플랜지."""
    T = np.eye(4)
    angles = iter(q)
    for joint in MODEL["chain"]:
        T = T @ np.array(joint["parent_frame"])
        if joint["kind"] == "revolute":
            T = T @ _rot(joint["axis"], next(angles))
        T = T @ np.linalg.inv(np.array(joint["child_frame"]))
    return T


# ---- 쿼터니언과 자세 행렬 ----
def quat_wxyz(R):
    w = np.sqrt(max(0.0, 1 + R[0, 0] + R[1, 1] + R[2, 2])) / 2
    x = np.sqrt(max(0.0, 1 + R[0, 0] - R[1, 1] - R[2, 2])) / 2
    y = np.sqrt(max(0.0, 1 - R[0, 0] + R[1, 1] - R[2, 2])) / 2
    z = np.sqrt(max(0.0, 1 - R[0, 0] - R[1, 1] + R[2, 2])) / 2
    x = np.copysign(x, R[2, 1] - R[1, 2])
    y = np.copysign(y, R[0, 2] - R[2, 0])
    z = np.copysign(z, R[1, 0] - R[0, 1])
    q = np.array([w, x, y, z])
    q /= np.linalg.norm(q)
    return -q if q[0] < 0 else q


def quat_to_R(q):
    w, x, y, z = np.asarray(q, float) / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def pose(p, q):
    T = np.eye(4)
    T[:3, :3] = quat_to_R(q)
    T[:3, 3] = p
    return T


# ---- 플랜지 → 시뮬레이션 TCP 고정 변환: RL README의 같은 순간 TCP · 플랜지 자세에서 구함 ----
_EXAMPLE_TCP = pose([0.3048, -0.0566, 0.0930], [0.0453, -0.9555, 0.1542, -0.2472])
_EXAMPLE_FLANGE = pose([0.2458, -0.0494, 0.2001], [0.0436, -0.9527, 0.1547, -0.2580])
TCP_IN_FLANGE = np.linalg.inv(_EXAMPLE_FLANGE) @ _EXAMPLE_TCP


def tcp_fk(q):
    return flange_fk(q) @ TCP_IN_FLANGE


# ---- 미리 계산한 프레임을 쓰는 FK와 해석적 야코비안 ----
def _precompute():
    out = []
    for joint in MODEL["chain"]:
        revolute = joint["kind"] == "revolute"
        if revolute and not np.allclose(joint["axis"], [0, 0, 1]):
            raise ValueError(f"{joint['name']}: joint axis must be z")
        out.append((np.array(joint["parent_frame"], float),
                    np.linalg.inv(np.array(joint["child_frame"], float)), revolute))
    return out


_FRAMES = _precompute()


def joint_chain(q):
    """→ (베이스 → 플랜지, [(회전축 z, 원점)] 관절 여섯, 베이스 좌표)."""
    T = np.eye(4)
    i = 0
    axes = []
    for parent, child_inv, revolute in _FRAMES:
        T = T @ parent
        if revolute:
            axes.append((T[:3, 2].copy(), T[:3, 3].copy()))
            c, s = np.cos(q[i]), np.sin(q[i])
            i += 1
            T = T @ np.array([[c, -s, 0, 0], [s, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1.0]])
        T = T @ child_inv
    return T, axes


def fast_tcp_fk(q):
    return joint_chain(q)[0] @ TCP_IN_FLANGE


def _jacobian(q):
    flange, axes = joint_chain(q)
    T = flange @ TCP_IN_FLANGE
    p = T[:3, 3]
    J = np.zeros((6, 6))
    for k, (z, origin) in enumerate(axes):
        J[:3, k] = np.cross(z, p - origin)
        J[3:, k] = z
    return T, J


def _pose_error(T, T_target):
    dp = T_target[:3, 3] - T[:3, 3]
    R = T_target[:3, :3] @ T[:3, :3].T
    angle = np.arccos(np.clip((np.trace(R) - 1) / 2, -1, 1))
    if angle < 1e-9:
        dr = np.zeros(3)
    else:
        dr = angle / (2 * np.sin(angle)) * np.array(
            [R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])
    return np.r_[dp, dr]


IK_TOL_ROT = np.radians(0.1)


def ik(T_target, q_seed, iters=200, tol_pos=1e-4, tol_rot=IK_TOL_ROT, damping=1e-3,
       rot_weight=0.1):
    """감쇠 최소제곱 IK(시작값 = 지금 관절각). → (q rad, 수렴했는지, 반복 수)."""
    q = np.array(q_seed, float)
    W = np.diag([1, 1, 1, rot_weight, rot_weight, rot_weight])
    for it in range(iters):
        T, J = _jacobian(q)
        e = _pose_error(T, T_target)
        if np.linalg.norm(e[:3]) < tol_pos and np.linalg.norm(e[3:]) < tol_rot:
            return q, True, it
        Jw, ew = W @ J, W @ e
        q = np.clip(q + Jw.T @ np.linalg.solve(Jw @ Jw.T + damping * np.eye(6), ew), LOWER, UPPER)
    e = _pose_error(fast_tcp_fk(q), T_target)
    ok = bool(np.linalg.norm(e[:3]) < tol_pos and np.linalg.norm(e[3:]) < tol_rot)
    return q, ok, iters
