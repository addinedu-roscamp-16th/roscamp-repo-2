"""Which arm can reach a bar (2026-12-02, pick_mult only; same math as
docs/design_scan/reach_map_20261128.py). No MoveIt, no robot motion.

An arm reaches a bar when the TCP pointing straight down has an IK solution inside the
real SDK joint limits at the approach height (z 63 mm) and at the grasp height, and J1
moves <= 180 deg in one goal from see_center (Pi rule). Collisions and the grasp yaw
are not checked (MoveIt still plans and checks them).
"""
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

import sam_dual_yaw_moveit as s
from jetcobot_dual_control.model import LIMITS_DEG, LEFT_LIMITS_DEG

APPROACH_Z_M = 0.063
GRASP_Z_M = 0.036          # lowest grasp TCP Z in use (mentos 36 mm, chocobar 41 mm)
SEE_DEG = {'left': (-103.53, 54.31, -72.86, -44.12, -10.37, -11.07),
           'right': (70.75, 47.54, -69.16, -49.57, -5.62, -2.54)}  # 2026-12-03: right base rotated +90 deg -> right J1 = old - 90 (same pose in space)
LIM = {'left': np.radians(LEFT_LIMITS_DEG), 'right': np.radians(LIMITS_DEG)}

_model = {}


def _setup():
    if _model:
        return _model
    lp = object.__new__(s.LivePoses)
    lp.joints = {j.find('child').get('link'): j
                 for j in ET.parse(s.DEFAULT_URDF).getroot().findall('joint')}
    lp.T_right_left, _ = s.urdf_base_transforms(s.DEFAULT_URDF)
    _model.update(lp=lp, tcp={side: s.fixed_6_to_tcp(s.DEFAULT_URDF, side)
                              for side in ('left', 'right')})
    return _model


def _tcp(side, q):
    m = _setup()
    base = m['lp'].T_right_left if side == 'left' else np.eye(4)
    joints = {f'{side}_{i+1}_Joint': q[i] for i in range(6)}
    return base @ m['lp'].wrist_transform(side, joints) @ m['tcp'][side]


def _ik(side, target, starts):
    lo, hi = LIM[side][:, 0], LIM[side][:, 1]

    def res(q):
        T = _tcp(side, q)
        return np.r_[T[:3, 3] - target, (T[:3, 2] - [0, 0, -1]) * 0.05]
    for start in starts:
        q, lam = np.clip(start, lo, hi), 1e-3
        for _ in range(60):
            r = res(q)
            J = np.zeros((6, 6))
            for i in range(6):
                dq = q.copy()
                dq[i] += 1e-5
                J[:, i] = (res(dq) - r) / 1e-5
            try:
                step = np.linalg.solve(J.T @ J + lam * np.eye(6), -J.T @ r)
            except np.linalg.LinAlgError:
                break
            qn = np.clip(q + step, lo, hi)
            if np.sum(res(qn) ** 2) < np.sum(r ** 2):
                q, lam = qn, lam * .5
            else:
                lam *= 4
            if np.linalg.norm(step) < 1e-6:
                break
        e = res(q)
        if (np.linalg.norm(e[:3]) < 0.003 and np.linalg.norm(e[3:]) < 0.05 * 0.05 and
                abs(math.degrees(q[0]) - SEE_DEG[side][0]) <= 180):
            return q
    return None


def arm_reaches(side, xy_mm):
    """True when `side` can reach the bar centre xy (right_base_link, mm)."""
    x, y = xy_mm[0] / 1000.0, xy_mm[1] / 1000.0
    q0 = np.radians(SEE_DEG[side])
    starts = [q0 + np.radians([d, 0, 0, 0, 0, 0]) for d in (0, -20, 20, -60, 60)]
    approach = _ik(side, np.r_[x, y, APPROACH_Z_M], starts)
    if approach is None:
        return False
    return _ik(side, np.r_[x, y, GRASP_Z_M], [approach] + starts) is not None


# arm_reaches takes ~0.1 - 1.7 s per arm, so the app reads a 10 mm grid made once with it
# (config/reach_grid_20261202.json, 1008 cells, ~5 min on 8 processes). Remake it when the
# URDF, the joint limits or see_center change.
GRID_FILE = Path(__file__).resolve().parents[2] / 'config' / 'reach_grid_20261202.json'
_grid = {}


def _cell(side, xy_mm):
    if not _grid:
        _grid.update(json.loads(GRID_FILE.read_text()))
    xs, ys, step = _grid['x_mm'], _grid['y_mm'], _grid['step_mm']
    i = int(round((xy_mm[0] - xs[0]) / step))
    j = int(round((xy_mm[1] - ys[0]) / step))
    if not (0 <= i < len(xs) and 0 <= j < len(ys)):
        return False                 # outside the table area of the grid
    return bool(_grid[side][j][i])


def reach_of(obj):
    """{'left': bool, 'right': bool} from the grid (nearest 10 mm cell), cached on obj."""
    if 'reach' not in obj:
        xy = obj['center_xyz_mm'][:2]
        obj['reach'] = {side: _cell(side, xy) for side in ('left', 'right')}
        if not any(obj['reach'].values()):
            # 12-24 user (1): the grid had false holes (left x -130 at y 280: 12-24 Mentos
            # [-128.6, 282.4] skipped, IK at the exact XY solves). Neither arm in the grid ->
            # solve the same IK at the exact XY once (about 2 s per arm, only for these).
            obj['reach'] = {side: arm_reaches(side, xy) for side in ('left', 'right')}
            print(f'REACH {obj.get("id")}: grid none -> exact-XY IK '
                  f'left={obj["reach"]["left"]} right={obj["reach"]["right"]}', flush=True)
    return obj['reach']
