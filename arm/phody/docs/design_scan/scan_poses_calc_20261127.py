import sys, glob, math, numpy as np, cv2
import xml.etree.ElementTree as ET
sys.path.insert(0, 'moveit_pick'); sys.path.insert(0, 'multi_pick')
import sam_dual_yaw_moveit as s
from multi_roi_geometry import rays_on_plane

lp = object.__new__(s.LivePoses)
lp.joints = {j.find('child').get('link'): j for j in ET.parse(s.DEFAULT_URDF).getroot().findall('joint')}
lp.T_right_left, _ = s.urdf_base_transforms(s.DEFAULT_URDF)
HE = {'left': s.load_handeye(s.DEFAULT_HAND_EYE, 'left')[0], 'right': s.load_handeye(s.DEFAULT_RIGHT_HAND_EYE, 'right')[0]}
K, D = s.load_camera_calibration(s.DEFAULT_CAMERA_CALIBRATION)
limits = {}
for j in ET.parse(s.DEFAULT_URDF).getroot().findall('joint'):
    lim = j.find('limit')
    if lim is not None and j.get('type') == 'revolute':
        limits[j.get('name')] = (float(lim.get('lower')), float(lim.get('upper')))
SEE = {'left': (-103.53, 54.31, -72.86, -44.12, -10.37, -11.07), 'right': (160.75, 47.54, -69.16, -49.57, -5.62, -2.54)}
Z = 0.023
T_lr = np.linalg.inv(lp.T_right_left)

def qdict(side, q): return {f'{side}_{i+1}_Joint': q[i] for i in range(6)}
def cam(side, q):
    base = lp.T_right_left if side == 'left' else np.eye(4)
    return base @ lp.wrist_transform(side, qdict(side, q)) @ HE[side]
def footprint(T):
    W, H = 640, 480
    g = np.array([[u, v] for v in np.linspace(0, H-1, 13) for u in np.linspace(0, W-1, 17)], float)
    w, ok = rays_on_plane(g, T, K, D, Z); w = w[ok]
    wl = (T_lr[:3, :3] @ w.T).T + T_lr[:3, 3]
    return wl[:, 0].min()*100, wl[:, 0].max()*100, wl[:, 1].min()*100, wl[:, 1].max()*100
def seen(T, pts_right):
    Tcw = np.linalg.inv(T); pc = (Tcw[:3, :3] @ pts_right.T).T + Tcw[:3, 3]
    uv, _ = cv2.projectPoints(pc.reshape(-1, 1, 3), np.zeros(3), np.zeros(3), K, D); uv = uv.reshape(-1, 2)
    return (pc[:, 2] > 0) & (uv[:, 0] >= 0) & (uv[:, 0] < 640) & (uv[:, 1] >= 0) & (uv[:, 1] < 480)
def tilt_deg(T):  # optical axis vs straight down
    return math.degrees(math.acos(np.clip(-T[2, 2], -1, 1)))

def rotvec(Rm): return cv2.Rodrigues(Rm)[0].ravel()

def least_squares_dls(res, start, lo, hi, iters=200):
    q = start.copy(); lam = 1e-3
    for _ in range(iters):
        r = res(q); J = np.zeros((len(r), 6)); h = 1e-5
        for i in range(6):
            dq = q.copy(); dq[i] += h; J[:, i] = (res(dq) - r) / h
        step = np.linalg.solve(J.T @ J + lam * np.eye(6), -J.T @ r)
        qn = np.clip(q + step, lo, hi)
        if np.sum(res(qn)**2) < np.sum(r**2): q, lam = qn, lam * 0.5
        else: lam *= 4
        if np.linalg.norm(step) < 1e-7: break
    class R: pass
    out = R(); out.x = q; out.cost = 0.5*np.sum(res(q)**2); return out

def ik(side, q0, target):
    lo = np.array([limits[f'{side}_{i+1}_Joint'][0] for i in range(6)])
    hi = np.array([limits[f'{side}_{i+1}_Joint'][1] for i in range(6)])
    def res(q):
        T = cam(side, q)
        dp = (T[:3, 3] - target[:3, 3])
        dr = rotvec(target[:3, :3].T @ T[:3, :3]) * 0.05
        return np.concatenate([dp, dr])
    best = None
    for jitter in (0.0, 0.3, -0.3):
        start = np.clip(np.array(q0) + np.array([jitter, 0, 0, 0, 0, 0]), lo, hi)
        r = least_squares_dls(res, start, lo, hi)
        if best is None or r.cost < best.cost: best = r
    T = cam(side, best.x)
    return best.x, np.linalg.norm(T[:3, 3] - target[:3, 3]) * 1000, math.degrees(np.linalg.norm(rotvec(target[:3, :3].T @ T[:3, :3])))

xs = np.arange(-22.5, -7.29, 0.5) / 100; ys = np.arange(-36.5, 3.21, 0.5) / 100
grid_l = np.array([[x, y, Z] for y in ys for x in xs]); grid_r = (lp.T_right_left[:3, :3] @ grid_l.T).T + lp.T_right_left[:3, 3]
ycol = grid_l[:, 1] * 100

q_see = {side: np.radians(SEE[side]) for side in SEE}
T_see = {side: cam(side, q_see[side]) for side in SEE}
print('== see_center (FK + hand-eye)')
for side in SEE: print(f'  {side:5s} camera z {T_see[side][2,3]*1000:.0f} mm, tilt {tilt_deg(T_see[side]):.1f} deg, sees x %.1f..%.1f y %.1f..%.1f cm' % footprint(T_see[side]))
f = sorted(glob.glob('sam_yaw_output/multi_capture_*/stereo_capture.npz'))[-1]; cams = np.load(f)['cameras']
for side, Tm in zip(('left', 'right'), cams):
    print(f'  {side:5s} (markers, last capture) camera z {Tm[2,3]*1000:.0f} mm, sees x %.1f..%.1f y %.1f..%.1f cm' % footprint(Tm), f'; FK-vs-marker {np.linalg.norm(Tm[:3,3]-T_see[side][:3,3])*1000:.0f} mm')

def report(name, Ts, zone):
    L = seen(Ts['left'], grid_r); R = seen(Ts['right'], grid_r); m = (ycol <= zone[0]) & (ycol >= zone[1])
    print(f'  zone y {zone[0]}..{zone[1]} cm: both {100*np.mean((L&R)[m]):.0f}%  one {100*np.mean((L^R)[m]):.0f}%  none {100*np.mean((~L&~R)[m]):.0f}%')
    return L, R

L0, R0 = seen(T_see['left'], grid_r), seen(T_see['right'], grid_r)
results = {}
for name, dy_list, zone in (('see_left', [0.10, 0.12, 0.14, 0.16], (3.2, -10.0)), ('see_right', [-0.08, -0.10, -0.12], (-28.0, -36.5))):
    print(f'== {name}: shift cameras along y (same orientation)')
    for dy in dy_list:
        Ts, qs, ok = {}, {}, True
        line = f' dy {dy*100:+.0f} cm:'
        for side in ('left', 'right'):
            tgt = T_see[side].copy(); tgt[1, 3] += dy
            q, ep, er = ik(side, q_see[side], tgt); Ts[side] = cam(side, q); qs[side] = q
            line += f' {side} err {ep:.0f} mm/{er:.1f} deg tilt {tilt_deg(Ts[side]):.1f};'
            ok &= ep < 5 and er < 3
        print(line, 'OK' if ok else 'NOT REACHED')
        for side in ('left', 'right'):
            print(f'    {side:5s} joints deg {np.round(np.degrees(qs[side]),1).tolist()}  sees x %.1f..%.1f y %.1f..%.1f' % footprint(Ts[side]))
        report(name, Ts, zone)
        results[(name, dy)] = (ok, Ts)

print('\n== look-at search: optical axis through zone point, camera height ~ see_center, tilt <= 35 deg (any yaw)')
def axis_hit(T):
    o = T[:3, 3]; d = T[:3, 2]
    if abs(d[2]) < 1e-6: return o[:2] * 0 + 1e3
    t = (Z - o[2]) / d[2]
    return (o + t * d)[:2]
def look_ik(side, q0, P_right, height):
    lo = np.array([limits[f'{side}_{i+1}_Joint'][0] for i in range(6)])
    hi = np.array([limits[f'{side}_{i+1}_Joint'][1] for i in range(6)])
    def res(q):
        T = cam(side, q); tl = tilt_deg(T)
        return np.concatenate([(axis_hit(T) - P_right[:2]), [(T[2, 3] - height) * 0.5, max(0.0, tl - 35.0) * 0.01]])
    best = None
    for j1 in np.radians(np.arange(-60, 61, 20)):
        for j2 in np.radians((-20, 0, 20)):
            start = np.clip(np.array(q0) + np.array([j1, j2, 0, 0, 0, 0]), lo, hi)
            r = least_squares_dls(res, start, lo, hi, iters=120)
            if best is None or r.cost < best.cost: best = r
    T = cam(side, best.x)
    return best.x, T, np.linalg.norm(axis_hit(T) - P_right[:2]) * 1000, tilt_deg(T)

for name, zone, ycenter in (('see_left', (3.2, -10.0), -3.4), ('see_right', (-28.0, -36.5), -32.0)):
    P_left = np.array([-0.149, ycenter / 100, Z]); P_right = lp.T_right_left[:3, :3] @ P_left + lp.T_right_left[:3, 3]
    Ts = {}
    print(f'-- {name}: aim at left-base (x -14.9, y {ycenter}) cm')
    for side in ('left', 'right'):
        q, T, miss, tl = look_ik(side, q_see[side], P_right, T_see[side][2, 3]); Ts[side] = T
        print(f'   {side:5s} aim miss {miss:.0f} mm, tilt {tl:.1f} deg, cam z {T[2,3]*1000:.0f} mm, joints deg {np.round(np.degrees(q),1).tolist()}')
        print(f'         sees x %.1f..%.1f y %.1f..%.1f cm' % footprint(T))
    report(name, Ts, zone)

print('\n== union of the three captures (both cameras), whole workspace')
JL = {'see_left': {'left': [-153.6, 50.4, -28.7, -85.8, 0.0, -20.9], 'right': [168.0, 37.7, -70.8, -41.4, -28.4, -6.2]},
      'see_right': {'left': [-124.4, 14.8, -79.1, 3.1, 15.7, -8.1], 'right': [123.9, 39.2, -28.3, -96.6, 31.1, -10.7]}}
both_any = (L0 & R0); one_any = (L0 | R0)
for name, js in JL.items():
    Ls = seen(cam('left', np.radians(js['left'])), grid_r); Rs = seen(cam('right', np.radians(js['right'])), grid_r)
    both_any |= (Ls & Rs); one_any |= (Ls | Rs)
for lo, hi in [(3.2, -5), (-5, -10), (-10, -16), (-16, -22), (-22, -28), (-28, -36.5)]:
    m = (ycol <= lo) & (ycol > hi)
    print('  y %5.1f..%5.1f cm: both %3d%%  at least one %3d%%' % (lo, hi, 100*np.mean(both_any[m]), 100*np.mean(one_any[m])))
print('  total: both %d%%, at least one %d%%, none %d%%' % (100*np.mean(both_any), 100*np.mean(one_any), 100*np.mean(~one_any)))
