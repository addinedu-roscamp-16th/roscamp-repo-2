"""Add table-sheet markers (ids not in the layout) into the EXISTING frame F.
Old corners and T_world_F stay unchanged. Camera pose per image from old markers only."""
import sys, glob, json, cv2, numpy as np
sys.path.insert(0, '.')
import table_markers as T
old = json.load(open(T.LAYOUT_PATH))
layout = {int(k): np.asarray(v) for k, v in old['corners_F_m'].items()}
det = T._detector()
samples, used = {}, 0
for z in sorted(glob.glob('../sam_yaw_output/multi_capture_20261204_*/*/stereo_capture.npz')):
    d = np.load(z, allow_pickle=True); K, D = d['K'], d['DIST']
    for side in ('left', 'right'):
        found = T.detect(cv2.imread(z.replace('stereo_capture.npz', f'{side}.png')), det)
        known = layout.keys() & found.keys()
        if len(known) < 3: continue
        T_c_F, rmse = T._board_pose(layout, found, K, D)
        if rmse > 1.5: continue
        used += 1
        T_F_c = np.linalg.inv(T_c_F)
        for m in found.keys() - layout.keys():
            rays = cv2.undistortPoints(found[m].reshape(-1, 1, 2), K, D).reshape(-1, 2)
            dirs = (T_F_c[:3, :3] @ np.c_[rays, np.ones(4)].T).T
            o = T_F_c[:3, 3]
            samples.setdefault(m, []).append(o + dirs * (-o[2] / dirs[:, 2])[:, None])
new = {}
for m, s in sorted(samples.items()):
    s = np.asarray(s)
    if len(s) < 3: continue
    c = np.median(s, axis=0); spread = float(np.max(np.linalg.norm(s - c, axis=2)) * 1000)
    side = np.mean([np.linalg.norm(c[k] - c[(k + 1) % 4]) for k in range(4)]) * 1000
    print(f'id {m}: {len(s)} views, spread max {spread:.1f} mm, side {side:.1f} mm')
    new[m] = c
print('views used', used, 'added', sorted(new))
rec = dict(old); rec['dictionary'] = 'DICT_6X6_250'
rec['corners_F_m'] = {str(m): c.tolist() for m, c in sorted({**layout, **new}.items())}
rec['extended_12_04'] = 'ids not in the 11-25 layout added in its frame from 12-04 scan images; old corners and T_world_F unchanged'
json.dump(rec, open(sys.argv[1], 'w'), indent=2)
"""Iterate: camera pose from ALL layout markers, re-place only the added ids on z=0 (old fixed)."""
import sys, glob, json, cv2, numpy as np
sys.path.insert(0, '.')
import table_markers as T
rec = json.load(open(sys.argv[1])); old_ids = set(json.load(open(T.LAYOUT_PATH))['corners_F_m'])
layout = {int(k): np.asarray(v) for k, v in rec['corners_F_m'].items()}
det = T._detector(); views = []
for z in sorted(glob.glob('../sam_yaw_output/multi_capture_20261204_*/*/stereo_capture.npz')):
    d = np.load(z, allow_pickle=True)
    for side in ('left', 'right'):
        f = T.detect(cv2.imread(z.replace('stereo_capture.npz', f'{side}.png')), det)
        if len(layout.keys() & f.keys()) >= 4: views.append((f, d['K'], d['DIST']))
for it in range(8):
    samples, errs = {}, []
    for f, K, D in views:
        Tcf, rmse = T._board_pose(layout, f, K, D); errs.append(rmse)
        Tfc = np.linalg.inv(Tcf)
        for m in layout.keys() & f.keys():
            if str(m) in old_ids: continue
            r = cv2.undistortPoints(f[m].reshape(-1, 1, 2), K, D).reshape(-1, 2)
            dd = (Tfc[:3, :3] @ np.c_[r, np.ones(4)].T).T; o = Tfc[:3, 3]
            samples.setdefault(m, []).append(o + dd * (-o[2] / dd[:, 2])[:, None])
    print(f'iter {it}: views {len(views)}, RMSE median {np.median(errs):.2f} max {max(errs):.2f} px, >2.5: {sum(e > 2.5 for e in errs)}')
    for m, s in samples.items(): layout[m] = np.median(np.asarray(s), axis=0)
rec['corners_F_m'] = {str(m): c.tolist() for m, c in sorted(layout.items())}
json.dump(rec, open(sys.argv[2], 'w'), indent=2)
