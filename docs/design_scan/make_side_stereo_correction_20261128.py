#!/usr/bin/env python3
"""Fixed stereo correction for see_left / see_right from a table-marker capture.

Same idea as moveit_pick/make_stereo_correction.py (LEFT camera world pose =
anchor, stored C maps the RIGHT measured camera pose onto the board-derived one),
but uses the DICT_6X6_250 17 mm marker strips both cameras see instead of the
7x5 ChArUco board:
  1. left image: each marker pose (IPPE_SQUARE) -> fit one plane to the marker
     centres -> re-intersect every left corner ray with that plane (3D, left cam);
  2. right image: one PnP over all shared corners -> T_right_cam <- left_cam;
  3. right_world = left_world @ inv(T_right<-left);  C = right_world @ inv(right_measured).
Writes calibration/stereo_<pose>_correction_20261128.json (NOT loaded by the UI).
Run from jetcobot_dual_app/scripts:  python <this> --capture <dir> --pose see_left [--write]
"""
import argparse, json, time
from pathlib import Path
import cv2, numpy as np

ap = argparse.ArgumentParser()
ap.add_argument('--capture', type=Path, required=True)
ap.add_argument('--pose', choices=('see_left', 'see_right'), required=True)
ap.add_argument('--marker-size-m', type=float, default=0.017)
ap.add_argument('--min-id', type=int, default=37, help='skip older table markers (DICT_6X6_50 ids 0..34)')
ap.add_argument('--exclude', type=int, nargs='*', default=[], help='marker ids to skip (e.g. partly hidden)')
ap.add_argument('--write', action='store_true')
a = ap.parse_args()
d = np.load(a.capture / 'triangulation.npz', allow_pickle=True)
K, dist = d['K'], d['DIST']
Lw, Rw = d['T_world_left_camera_measured'], d['T_world_right_camera_measured']
det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_6X6_250))
def detect(name):
    c, ids, _ = det.detectMarkers(cv2.cvtColor(cv2.imread(str(a.capture / name)), cv2.COLOR_BGR2GRAY))
    return {} if ids is None else {int(i): x.reshape(4, 2).astype(np.float64) for i, x in zip(ids.reshape(-1), c)}
L, R = detect('left.png'), detect('right.png')
shared = sorted(i for i in set(L) & set(R) if i >= a.min_id and i not in a.exclude)
h = a.marker_size_m / 2
sq = np.array([[-h, h, 0], [h, h, 0], [h, -h, 0], [-h, -h, 0]], np.float64)
centres = []
for i in shared:
    ok, rv, tv = cv2.solvePnP(sq, L[i], K, dist, flags=cv2.SOLVEPNP_IPPE_SQUARE)
    centres.append(tv.reshape(3))
centres = np.array(centres); c0 = centres.mean(0)
n = np.linalg.svd(centres - c0)[2][-1]
plane_rms = float(np.sqrt(np.mean(((centres - c0) @ n) ** 2)))
obj, img = [], []
for i in shared:
    uv = cv2.undistortPoints(L[i].reshape(-1, 1, 2), K, dist).reshape(-1, 2)
    rays = np.c_[uv, np.ones(4)]
    obj += list(rays * ((c0 @ n) / (rays @ n))[:, None]); img += list(R[i])
obj, img = np.array(obj), np.array(img)
ok, rv, tv = cv2.solvePnP(obj, img, K, dist)
proj, _ = cv2.projectPoints(obj, rv, tv, K, dist)
rmse = float(np.sqrt(np.mean(np.sum((proj.reshape(-1, 2) - img) ** 2, 1))))
T_rl = np.eye(4); T_rl[:3, :3] = cv2.Rodrigues(rv)[0]; T_rl[:3, 3] = tv.reshape(3)
right_world = Lw @ np.linalg.inv(T_rl)
C = right_world @ np.linalg.inv(Rw)
ang = lambda M: float(np.degrees(np.linalg.norm(cv2.Rodrigues(M[:3, :3])[0])))
print(f'capture {a.capture.name}  pose {a.pose}')
print('joints deg', np.round(np.degrees(d["measured_joint_positions_rad"]), 1).tolist())
print(f'markers left {len(L)} right {len(R)} shared {len(shared)}; left plane fit rms {plane_rms*1000:.1f} mm; right PnP RMSE {rmse:.2f} px')
print(f'correction: translation {np.round(C[:3,3]*1000,1).tolist()} mm ({np.linalg.norm(C[:3,3])*1000:.1f} mm), rotation {ang(C):.2f} deg')
old = json.loads(Path('moveit_pick/calibration/stereo_see_center_correction_20261117.json').read_text())
oc = np.asarray(old['right_world_pose_left_multiply'])
print(f'(see_center file for comparison: translation {np.linalg.norm(oc[:3,3])*1000:.1f} mm, rotation {ang(oc):.2f} deg)')
if a.write:
    out = Path(f'moveit_pick/calibration/stereo_{a.pose}_correction_20261128.json')
    out.write_text(json.dumps({
        'frame': 'right_base_link', 'pose': a.pose,
        'method': 'one-time same-capture DICT_6X6_250 17 mm table markers (left plane + right PnP); LEFT world pose anchor',
        'source_capture': str(a.capture), 'right_world_pose_left_multiply': C.tolist(),
        'reference_joint_positions_rad': np.asarray(d['measured_joint_positions_rad']).tolist(),
        'max_joint_difference_deg': 2.0,
        'board_detection': {'shared_markers': shared, 'excluded': a.exclude, 'right_pnp_rmse_px': rmse, 'left_plane_rms_m': plane_rms},
        'scope': 'fixed stereo correction near recorded joint pose (not loaded by the UI yet)',
        'created_by': 'docs/design_scan/make_side_stereo_correction_20261128.py', 'created_unix': time.time()}, indent=2) + '\n')
    print('written', out)
