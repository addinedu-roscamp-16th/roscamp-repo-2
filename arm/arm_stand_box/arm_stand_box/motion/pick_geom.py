# ---- 선 상자 집기 자세 계산(로봇 통신 없음): 실물 실험 코드에서 옮긴 것 ----
# 원본: ~/jetcobot_rl_real/box_lay2_plan.py(그리퍼 모양 · 손 점 · 간격 · 바닥 · IK)와 box_lay5.py plan()의
#       집기 부분(상자 위 → 6걸음 내려가기 → 잡기 → 들기)과 offline() 구간 검사. 2026-12-20 새 팔에서 집어 든 계산이다.
# 원본에서 바꾼 것은 각도 틀 하나다.
#   - 원본은 노트북 각(서보 J6 − 39.19)을 받았다. 여기서는 중계가 주는 서보(SDK) 각을 그대로 받는다.
#   - 모델 각 = 서보 각 + zero_offset_deg(설정). 변환은 이 파일의 to_model 한 곳에서만 한다.
#   - 원본의 관절 한계 LO/HI(노트북 각)는 서보 각에서 모델 한계 그대로가 된다(J6 39.19만큼 옮긴 것과 같다).
# 세우기(episode.py · step_plan.py)는 옛 팔 틀(시뮬 TCP, 바닥 12.5 mm)을 그대로 쓴다. 이 파일은 그것과 섞지 않는다.
# 길이는 mm, 각은 도. p = 손 기울임(음수 = 손끝이 로봇 바깥쪽), yaw = 상자 회전.
import numpy as np

from arm_stand_box.motion import kinematics as kin

# ---- K2F 장면(새 팔): ~/jetcobot_rl_real/k2f_frame.py ----
TCP_IN_FLANGE = np.array([[-1.0, 0.0, 0.0, 0.0], [0.0, -1.0, 0.0, -0.009995],
                          [0.0, 0.0, 1.0, 0.114], [0.0, 0.0, 0.0, 1.0]])    # 손가락 기둥 끝면 중점, 플랜지 z 180°
FL = 2.6                                     # 작업판 윗면 z(mm)
HT, HY, HW = 17.5, 40.0, 30.0                # 선 상자 반크기: 앞뒤 · 좌우 · 높이
R = np.array([[0., 1, 0], [1, 0, 0], [0, 0, -1]])
LO, HI = np.degrees(kin.LOWER), np.degrees(kin.UPPER)
J6_LAPTOP_TO_SDK = np.array([0, 0, 0, 0, 0, 39.19])
# 원본 SEEDS(노트북 각) → 서보 각
SEEDS = [np.array(s, float) + J6_LAPTOP_TO_SDK for s in (
    [3, -63, -47, 44, -1, -127.], [3, -61, -70, 74, -1, -127.], [3, -72, -80, 110, -2, -127.],
    [4, -93, -67, 133, -3, -128.], [3, -30, -70, 30, 0, -127.])]


def Rz(d):
    c, s = np.cos(np.radians(d)), np.sin(np.radians(d))
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def Ry(d):
    c, s = np.cos(np.radians(d)), np.sin(np.radians(d))
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


# ---- 그리퍼(평행 링크): 그리퍼 값 v → 두 손가락 안쪽 틈 · 손끝이 손 쪽으로 물러난 길이 ----
def _th(v):
    return 35.6 - 0.494 * v


def inner(v):
    return -10.52 + 62.91 * np.sin(np.radians(59.5 - _th(v)))


def ret(v):
    return 31.45 * (np.cos(np.radians(23.9)) - np.cos(np.radians(59.5 - _th(v))))


V_BOX = 45.3                                 # 상자 폭에서의 그리퍼 값
RET = float(ret(V_BOX))


class Frame:
    """서보 각 ↔ 모델 각. zero_offset_deg는 현장에서 정한 영점 오프셋(설정)."""

    def __init__(self, zero_offset_deg):
        self.zero = np.asarray(zero_offset_deg, float)
        if self.zero.shape != (6,) or not np.all(np.isfinite(self.zero)):
            raise ValueError("zero_offset_deg must be 6 numbers")

    def to_model_rad(self, q_sdk):
        return np.radians(np.asarray(q_sdk, float) + self.zero)

    def to_sdk_deg(self, q_model_rad):
        return np.degrees(q_model_rad) - self.zero

    # ---- 순운동학 ----
    def tcp(self, q):
        return kin.joint_chain(self.to_model_rad(q))[0] @ TCP_IN_FLANGE

    def arm_pts(self, q):
        F, ax = kin.joint_chain(self.to_model_rad(q))
        return np.array([F[:3, 3]] + [o for _, o in ax[2:]]) * 1000

    def floor_min(self, q, v):
        """→ (손가락 최저, 몸체 · 팔 최저(팔 반지름 30)) 작업판 위 mm."""
        f, b = hand_pts(self.tcp(q), v)
        return float(f[:, 2].min() - FL), float(min(b[:, 2].min(), self.arm_pts(q)[:, 2].min() - 30) - FL)

    # ---- IK: 손가락 끝면 중심 pos(베이스 x, y, 판 위 z) · 손 기울임 p · 회전 yaw → 서보 각 ----
    def ik(self, pos, p, yaw=0., seed=None, hand=90):
        T = np.eye(4)
        T[:3, :3] = Rz(yaw) @ Ry(p) @ Rz(hand) @ R
        T[:3, 3] = (np.array(pos, float) + [0, 0, FL] + Rz(yaw) @ Ry(p) @ np.array([0, 0, -1.]) * RET) / 1000
        for s in ([seed] if seed is not None else []) + SEEDS:
            s = np.array(s, float)
            if hand < 0 and s[5] < 0:
                s[5] += 180
            q, ok = _ik_k2f(T, self.to_model_rad(s))
            if ok:
                q = self.to_sdk_deg(q)
                if lim(q) > 2:
                    return q
        return None


def lim(q):
    """관절 한계까지 가장 작은 여유(도)."""
    q = np.asarray(q, float)
    return float(min((q - LO).min(), (HI - q).min()))


def hand_pts(T, v):
    """손 점들(손가락 + 어림한 몸체). 손가락과 몸체 앞부분은 ret(v)만큼 물러남. 뒷부분(70 ~ 114 mm)은 ±32, 두께 ±18."""
    g = inner(v) / 2
    F = [[s * (g + a), b, c] for s in (-1, 1) for a in (0, 10) for b in (-7, 7)
         for c in np.array([0, -12, -25]) - ret(v)]
    B = ([[s * (g + 15), b, c] for s in (-1, 1) for b in (-12, 12) for c in np.array([-27, -40]) - ret(v)]
         + [[s * 32, b, c] for s in (-1, 1) for b in (-18, 18) for c in (-70, -92, -114)])

    def M(P):
        return np.array(P) @ T[:3, :3].T + T[:3, 3] * 1000
    return M(F), M(B)


def box_gap(P, c, Rb):
    """점들에서 상자(중심 c, 회전 Rb, 반크기 HT · HY · HW)까지 가장 가까운 거리."""
    return float(np.linalg.norm(np.maximum(np.abs((P - c) @ Rb) - [HT, HY, HW], 0), axis=1).min())


def _ik_k2f(T_target, q_seed, iters=80, tol_pos=2e-4, tol_rot=3e-3, damping=1e-3, rot_weight=0.1):
    """원본 kinematics_k2f.ik와 같은 감쇠 최소제곱(노드 kin.ik와도 같음). TCP만 K2F."""
    q = np.array(q_seed, float)
    W = np.diag([1, 1, 1, rot_weight, rot_weight, rot_weight])
    for _ in range(iters):
        F, axes = kin.joint_chain(q)
        T = F @ TCP_IN_FLANGE
        p = T[:3, 3]
        J = np.zeros((6, 6))
        for k, (z, o) in enumerate(axes):
            J[:3, k] = np.cross(z, p - o)
            J[3:, k] = z
        e = kin._pose_error(T, T_target)
        if np.linalg.norm(e[:3]) < tol_pos and np.linalg.norm(e[3:]) < tol_rot:
            return q, True
        Jw, ew = W @ J, W @ e
        q = np.clip(q + Jw.T @ np.linalg.solve(Jw @ Jw.T + damping * np.eye(6), ew), kin.LOWER, kin.UPPER)
    e = kin._pose_error(kin.joint_chain(q)[0] @ TCP_IN_FLANGE, T_target)
    return q, bool(np.linalg.norm(e[:3]) < tol_pos and np.linalg.norm(e[3:]) < tol_rot)


# ---- 집기 계획: box_lay5.py plan()의 앞부분 ----
class PlanError(Exception):
    pass


def depth_of(base_mm, p0):
    """21°보다 더 기울이면 바깥 손가락이 얕아지는 만큼 더 깊이(원본 그대로)."""
    return base_mm + 22.5 * max(0., np.sin(np.radians(abs(p0))) - np.sin(np.radians(21)))


# 손 위치가 실물에서 0 ~ 6 mm 달라도 상자에 닿지 않게 보는 어긋남(원본 그대로)
HAND_ERRORS = np.array([[0, 0, 0], [-1.5, 0, 0], [-3.5, 0, 0], [0, 3, 0], [-3.5, -3, 0]])


def plan_grasp(frame, bx, by, yaw, g):
    """선 상자(중심 x, y mm, 회전 yaw°) → 자세 dict(서보 각). g는 PickParams.

    pre(상자 위) · approach(내려가기 6) · grasp(잡기) · lift(들기, lift_mm) · p0 · depth · 간격.
    """
    def good(q, v):
        f, b = frame.floor_min(q, v)
        return f >= g.min_finger_floor_mm and b >= g.min_body_floor_mm and lim(q) >= g.min_joint_margin_deg

    def ax(p):
        return Rz(yaw) @ Ry(p) @ np.array([0, 0, -1.])
    c, Rb, off, why = np.array([bx, by, FL + HW]), Rz(yaw), np.asarray(g.hand_offset_mm, float), []
    for p0 in g.tilt_candidates_deg:
        depth = float(depth_of(g.depth_mm, p0))
        t = np.array([bx, by, 2 * HW - depth]) - off
        q = frame.ik(t, p0, yaw)
        pre_t = t - ax(p0) * g.pre_mm
        qp = frame.ik(pre_t, p0, yaw, q)
        if q is None or qp is None or not (good(q, g.open_value) and good(qp, g.open_value)):
            why.append(f"{p0}: grasp_pose")
            continue
        S = [frame.ik(pre_t + (t - pre_t) * s, p0, yaw, qp) for s in np.linspace(0, 1, 7)]
        if any(x is None for x in S):
            why.append(f"{p0}: descend_path")
            continue
        gaps = [(box_gap(f + w, c, Rb), box_gap(b + w, c, Rb)) for x in S for w in HAND_ERRORS
                for f, b in [hand_pts(frame.tcp(x), g.open_value)]]
        finger, body = min(x for x, _ in gaps), min(x for _, x in gaps)
        if finger < g.min_finger_gap_mm or body < g.min_body_gap_mm:
            why.append(f"{p0}: touches_box {finger:.1f}/{body:.1f}")
            continue
        ql = frame.ik(t + [0, 0, g.lift_mm], p0, yaw, q)
        if ql is None or not good(ql, g.held_value):
            why.append(f"{p0}: lift")
            continue
        # 더 높이 들기는 계산하지 않는다: 손 기울임을 둔 채 25 mm쯤 넘게 올리면 팔꿈치가 펴져 닿지 않는다(12-24 확인).
        # 원본(12-17)처럼 녹화한 운반 경로의 첫 자세가 들어 올린다
        return dict(p0=float(p0), depth=depth, pre=S[0], approach=S[1:], grasp=q, lift=ql,
                    gap_finger=finger, gap_body=body)
    raise PlanError("; ".join(why) or "no_tilt_candidates")


# ---- 구간 검사: 직선 보간한 관절 경로에서 바닥 · 관절 한계 · 상자 간격(원본 offline()의 legs) ----
def leg_clear(frame, a, b, v, g, box=None, min_box_mm=10.0, n=21, hang_mm=0.0):
    """→ (통과, 가장 나쁜 값 dict). box = (중심 c, 회전 Rb) 또는 None(상자를 보지 않음, 든 뒤).

    hang_mm: 손가락 최저점에서 쥔 상자 바닥까지. 손가락 바닥 여유에 더한다(작업판 위에서 드는 구간).
    """
    a, b = np.asarray(a, float), np.asarray(b, float)
    worst = dict(finger_floor=99.0, body_floor=99.0, margin=99.0, box=99.0)
    for s in np.linspace(0, 1, n):
        q = a + (b - a) * s
        f, m = frame.floor_min(q, v)
        worst.update(finger_floor=min(worst["finger_floor"], f), body_floor=min(worst["body_floor"], m),
                     margin=min(worst["margin"], lim(q)))
        if box is not None:
            worst["box"] = min(worst["box"], box_gap(np.vstack(hand_pts(frame.tcp(q), v)), *box))
    ok = (worst["finger_floor"] >= g.min_finger_floor_mm + hang_mm and worst["body_floor"] >= g.min_body_floor_mm
          and worst["margin"] >= 0 and (box is None or worst["box"] >= min_box_mm))
    return ok, {k: round(float(x), 1) for k, x in worst.items()}


def recorded_legs(frame, plan, poses, g):
    """든 뒤 녹화 자세 구간: 들기 → 운반 … → 놓기 → 이탈 … → HOME 길 … → HOME(서보 0).

    → [(이름, 시작, 끝, 그리퍼 값, 상자, 상자 간격 하한, 매달린 길이)]. 상자는 손에 있거나 놓았으므로 바닥 · 한계만 본다.
    들기 → 운반 첫 자세는 작업판 위에서 매달린 상자 바닥까지 본다. 잡을 때 상자 바닥은 작업판(0)이므로
    그때 손가락 최저점 높이가 손가락 최저점에서 상자 바닥까지다.
    """
    hang = frame.floor_min(plan["grasp"], g.held_value)[0]
    carry = [plan["lift"], *map(np.array, poses["carry"]), np.array(poses["place"])]
    out = [np.array(poses["place"]), *map(np.array, poses["exit"]), *map(np.array, poses["home_path"]),
           np.zeros(6)]
    legs = [(f"carry_{i}", a, b, g.held_value, None, 0.0, hang if i == 0 else 0.0)
            for i, (a, b) in enumerate(zip(carry, carry[1:], strict=False))]
    legs += [(f"exit_{i}", a, b, g.open_value, None, 0.0, 0.0)
             for i, (a, b) in enumerate(zip(out, out[1:], strict=False))]
    return legs


def check_legs(frame, legs, g):
    """→ 구간마다 dict(leg, ok, 가장 나쁜 값). 집기 실행과 녹화 검사 도구가 같이 쓴다."""
    report = []
    for name, a, b, v, box, min_box, hang in legs:
        ok, worst = leg_clear(frame, a, b, v, g, box, min_box, hang_mm=hang)
        report.append(dict(leg=name, ok=ok, **worst))
    return report


def upright(q):
    """J1만 남기고 세운 팔(서보 HOME 쪽). 원본 UP(j1)은 노트북 HOME이라 J6이 39.19 달랐다."""
    return np.array([q[0], 0, 0, 0, 0, 0.])


def j2_up(q):
    """J2만 0으로 든 자세(원본 hi)."""
    h = np.array(q, float)
    h[1] = 0.
    return h


def box_of(x, y, yaw):
    """측정한 선 상자 → (중심, 회전) 간격 검사용."""
    return np.array([x, y, FL + HW]), Rz(yaw)
