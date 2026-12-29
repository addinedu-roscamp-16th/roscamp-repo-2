# ---- 바닥 좌표계의 마커 자세 → 로봇 베이스 기준 상자 자세 ----
# 원본: 실물 코드 box_pose.py의 BoxTracker. 등록(정합) 파일을 읽어 쓰는 부분만 옮겼다.
# 정합은 "등록할 때 상자가 시뮬레이션 시작 위치에 있었다"는 가정 위에 있다.
# 바닥 마커 · 작업판 · 로봇 베이스가 움직이면 등록 파일을 다시 만들어야 한다.
import numpy as np
from scipy.spatial.transform import Rotation

from arm_stand_box.assets import load_json


def _inv(T):
    out = np.eye(4)
    out[:3, :3] = T[:3, :3].T
    out[:3, 3] = -T[:3, :3].T @ T[:3, 3]
    return out


class BoxTracker:
    def __init__(self, T_base_floor_mm, T_box_marker_mm, max_spread_deg=5.0, max_spread_mm=5.0):
        self.T_base_floor = np.array(T_base_floor_mm)
        self.T_box_marker = {int(k): np.array(v) for k, v in T_box_marker_mm.items()}
        self.max_spread_deg = max_spread_deg
        self.max_spread_mm = max_spread_mm

    @classmethod
    def from_registration(cls, registration: dict | None = None):
        data = registration or load_json("calibration/registration.json")
        return cls(data["T_base_floor_mm"], data["T_box_marker_mm"])

    def update(self, markers: dict):
        """→ (위치 m (3,), 쿼터니언 WXYZ (4,)) 또는 None(등록된 마커가 없거나 서로 어긋남).

        등록된 마커와 함께 보인 새 마커는 그 자리에서 등록한다.
        """
        estimates = {m: T @ _inv(self.T_box_marker[m]) for m, T in markers.items()
                     if m in self.T_box_marker}
        if not estimates:
            return None
        rotations = {m: Rotation.from_matrix(T[:3, :3]) for m, T in estimates.items()}
        middle_r = Rotation.concatenate(list(rotations.values())).mean()
        middle_p = np.median([T[:3, 3] for T in estimates.values()], axis=0)
        keep = [m for m, T in estimates.items()
                if np.degrees((middle_r.inv() * rotations[m]).magnitude()) <= self.max_spread_deg
                and np.linalg.norm(T[:3, 3] - middle_p) <= self.max_spread_mm]
        if not keep:
            return None
        T = np.eye(4)
        T[:3, :3] = Rotation.concatenate([rotations[m] for m in keep]).mean().as_matrix()
        T[:3, 3] = np.mean([estimates[m][:3, 3] for m in keep], axis=0)
        for m, T_floor_marker in markers.items():
            if m not in self.T_box_marker:
                self.T_box_marker[m] = _inv(T) @ T_floor_marker
        base = self.T_base_floor @ T
        x, y, z, w = Rotation.from_matrix(base[:3, :3]).as_quat()
        q = np.array([w, x, y, z])
        return base[:3, 3] / 1000.0, -q if q[0] < 0 else q


def tilt_deg(box_quat_wxyz) -> float:
    """상자 z축과 위 방향 사이 각(누움 0, 섬 90)."""
    _, x, y, _ = np.asarray(box_quat_wxyz, float) / np.linalg.norm(box_quat_wxyz)
    return float(np.degrees(np.arccos(np.clip(1 - 2 * (x * x + y * y), -1, 1))))
