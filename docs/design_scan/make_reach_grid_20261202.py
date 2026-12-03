"""12-02: build jetcobot_dual_app/config/reach_grid_20261202.json with multi_pick/reach_check.arm_reaches.
Run from jetcobot_dual_app/scripts/multi_pick with the camera venv (ROS sourced):
  ~/camera_code/.venv/bin/python ~/pinky_ws/src/jetcobot_dual/docs/design_scan/make_reach_grid_20261202.py ../../config/reach_grid_20261202.json
"""
import sys, json, time, numpy as np
from multiprocessing import Pool
sys.path.insert(0, '.'); sys.path.insert(0, '../moveit_pick')
import reach_check as rc
XS = list(range(-260, -50, 10)); YS = list(range(-120, 351, 10))
def cell(p):
    return [rc.arm_reaches('left', p), rc.arm_reaches('right', p)]
if __name__ == '__main__':
    pts = [(x, y) for y in YS for x in XS]
    t = time.time()
    with Pool(8) as pool:
        res = pool.map(cell, pts, chunksize=4)
    grid = {'frame': 'right_base_link', 'step_mm': 10, 'x_mm': XS, 'y_mm': YS,
            'approach_z_m': rc.APPROACH_Z_M, 'grasp_z_m': rc.GRASP_Z_M,
            'left': [[int(res[j*len(XS)+i][0]) for i in range(len(XS))] for j in range(len(YS))],
            'right': [[int(res[j*len(XS)+i][1]) for i in range(len(XS))] for j in range(len(YS))],
            'made_by': 'multi_pick/reach_check.py arm_reaches (2026-12-02)'}
    open(sys.argv[1], 'w').write(json.dumps(grid))
    print('cells', len(pts), 'time', round(time.time()-t, 1), 's')
