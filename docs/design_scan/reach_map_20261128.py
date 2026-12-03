"""11-28: which workspace points each arm can reach with the TCP pointing straight down
(approach height z 63 mm, right_base_link), inside the real SDK limits, and whether J1 moves
<= 180 deg in one goal from see_center (Pi rule). No robot motion.
Run from jetcobot_dual_app/scripts with the camera venv."""
import sys, math, numpy as np
sys.path.insert(0, 'moveit_pick'); sys.path.insert(0, 'multi_pick')
import xml.etree.ElementTree as ET
import sam_dual_yaw_moveit as s
from jetcobot_dual_control.model import LIMITS_DEG, LEFT_LIMITS_DEG
lp = object.__new__(s.LivePoses)
lp.joints = {j.find('child').get('link'): j for j in ET.parse(s.DEFAULT_URDF).getroot().findall('joint')}
lp.T_right_left, _ = s.urdf_base_transforms(s.DEFAULT_URDF)
TCP = {side: s.fixed_6_to_tcp(s.DEFAULT_URDF, side) for side in ('left', 'right')}
SEE = {'left': (-103.53, 54.31, -72.86, -44.12, -10.37, -11.07), 'right': (160.75, 47.54, -69.16, -49.57, -5.62, -2.54)}
LIM = {'left': np.radians(LEFT_LIMITS_DEG), 'right': np.radians(LIMITS_DEG)}
Z = 0.063
def tcp(side, q):
    base = lp.T_right_left if side == 'left' else np.eye(4)
    return base @ lp.wrist_transform(side, {f'{side}_{i+1}_Joint': q[i] for i in range(6)}) @ TCP[side]
def ik(side, target, starts):
    lo, hi = LIM[side][:, 0], LIM[side][:, 1]
    def res(q):
        T = tcp(side, q)
        return np.r_[T[:3, 3] - target, (T[:3, 2] - [0, 0, -1]) * 0.05]
    best = None
    for st in starts:
        q = np.clip(st, lo, hi); lam = 1e-3
        for _ in range(60):
            r = res(q); J = np.zeros((5 + 1, 6))
            for i in range(6):
                dq = q.copy(); dq[i] += 1e-5; J[:, i] = (res(dq) - r) / 1e-5
            try: step = np.linalg.solve(J.T @ J + lam * np.eye(6), -J.T @ r)
            except np.linalg.LinAlgError: break
            qn = np.clip(q + step, lo, hi)
            if np.sum(res(qn)**2) < np.sum(r**2): q, lam = qn, lam * .5
            else: lam *= 4
            if np.linalg.norm(step) < 1e-6: break
        e = res(q); pos = np.linalg.norm(e[:3]); 
        if pos < 0.003 and np.linalg.norm(e[3:]) < 0.05 * 0.05:
            ok180 = abs(math.degrees(q[0]) - SEE[side][0]) <= 180
            cand = (not ok180, abs(math.degrees(q[0]) - SEE[side][0]), q)
            if best is None or cand[:2] < best[:2]: best = cand
    return best
xs = np.arange(-22.5, -7.2, 1.0) / 100; ys = np.arange(3.2, -36.6, -1.0) / 100   # left-base frame
T_rl = lp.T_right_left
rows = []
for y in ys:
    line = ''
    for x in xs:
        p = (T_rl[:3, :3] @ [x, y, 0] + T_rl[:3, 3])[:2]; target = np.r_[p, Z]
        mark = ''
        for side in ('left', 'right'):
            q0 = np.radians(SEE[side])
            starts = [q0 + np.radians([d, 0, 0, 0, 0, 0]) for d in (-60, -20, 0, 20, 60)]
            starts += [np.r_[np.radians(a), q0[1:]] for a in (-165, -150, -120, -60, 0, 60, 120, 150, 165)]
            b = ik(side, target, starts)
            mark += '1' if b and not b[0] else ('2' if b else '0')
        rows.append((y, x, mark)); line += {'11': 'B', '10': 'L', '01': 'R', '00': '.'}.get(mark.replace('2', '0'), '?') if '2' not in mark else ('l' if mark[0]=='2' and mark[1]!='1' else 'r' if mark[1]=='2' and mark[0]!='1' else {'21':'R','12':'L','22':'x'}.get(mark,'?'))
    print(f'y {y*100:6.1f} | {line}')
marks = [m for _, _, m in rows]
n = len(marks)
one = sum(m[0] == '1' or m[1] == '1' for m in marks)
print(f'\nreachable by at least one arm in one goal: {100*one/n:.0f}%  (left {100*sum(m[0]=="1" for m in marks)/n:.0f}%, right {100*sum(m[1]=="1" for m in marks)/n:.0f}%)')
print(f'reachable only with a J1 move > 180 deg (two goals): {100*sum(("1" not in m) and ("2" in m) for m in marks)/n:.0f}%;  no IK at all: {100*sum(m=="00" for m in marks)/n:.0f}%')
for lo_, hi_, name in ((3.2, -10, 'left zone'), (-10, -28, 'centre'), (-28, -36.5, 'right zone')):
    sel = [m for y, _, m in rows if hi_ <= y*100 <= lo_]
    print(f'  {name:10s} y {lo_}..{hi_}: one goal {100*sum("1" in m for m in sel)/len(sel):3.0f}%, two goals {100*sum(("1" not in m) and ("2" in m) for m in sel)/len(sel):3.0f}%, none {100*sum(m=="00" for m in sel)/len(sel):3.0f}%')
