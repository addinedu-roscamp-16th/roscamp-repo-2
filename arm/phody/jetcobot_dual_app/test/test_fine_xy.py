"""12-16 user (나)(다): fine alignment moves x and y in one step when both are out of range,
up to 20 mm per axis (Mentos search keeps 10 mm)."""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
for sub in ('multi_pick', 'moveit_pick'):
    sys.path.insert(0, str(SCRIPTS / sub))


def fake_app(tmp):
    import auto_fine
    camera = np.diag([1., -1., -1., 1.]); camera[2, 3] = 0.3     # looking down
    target = Path(tmp) / 'target.json'
    target.write_text(json.dumps({'center_xyz_mm': [0, 0, 0]}))
    app = types.SimpleNamespace(
        live_poses=types.SimpleNamespace(snapshot=lambda: ([camera, camera], [np.zeros(6)] * 2, None)),
        preview_file=target, camera_K=np.array([[500., 0, 320], [0, 500., 240], [0, 0, 1]]),
        camera_DIST=np.zeros(5), fine_direction_signs={'x': 1., 'y': -1.},
        auto_fine_detector=object(), auto_fine_moves=0, started=[],
        args=types.SimpleNamespace(**{k: 'v' for k in (
            'arm', 'group', 'tip_link', 'yaw_camera', 'move_action', 'execute_action',
            'display_topic', 'tcp_closing_axis')}, above_mm=40, yaw_offset_deg=0,
            max_joint_change_deg=1, max_state_change_deg=1, min_valid_points=6,
            allow_uncertain_yaw=False))
    app._fine_wait_print = lambda *a: None
    app.start_fine = lambda: app.started.append(dict(app.fine_request))
    move = types.MethodType(auto_fine.AutoFineMixin.start_auto_fine_move, app)
    return app, move


class FineXYTests(unittest.TestCase):
    def test_xy_is_sum_of_single_axis_moves(self):
        from fine_roi_real import roi_translation
        with tempfile.TemporaryDirectory() as tmp:
            app, move = fake_app(tmp)
            roi, best = (360, 260, 400, 300), np.array([320., 240.])
            move('xy', roi, best, 0)
            request = app.started[-1]
            self.assertEqual((request['axis'], app.execute_phase), ('xy', 'fine_xy'))
            K, D, cam = app.camera_K, app.camera_DIST, app.live_poses.snapshot()[0][0]
            want = (roi_translation(roi, 'x', cam, K, D, 0., max_distance=.02, target_pixel_xy=best) * 1.
                    + roi_translation(roi, 'y', cam, K, D, 0., max_distance=.02, target_pixel_xy=best) * -1.)
            np.testing.assert_allclose(request['delta_xyz_m'], want)
            self.assertGreater(abs(want[0]), .003); self.assertGreater(abs(want[1]), .003)

    def test_limit_20_mm_per_axis(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, move = fake_app(tmp)
            move('x', (600, 260, 640, 300), np.array([100., 240.]), 0)      # far: clipped
            self.assertAlmostEqual(np.linalg.norm(app.started[-1]['delta_xyz_m']), .02)

    def test_search_keeps_10_mm(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, move = fake_app(tmp)
            app.mentos_search_done = False
            move('y', (319, 470, 321, 471), np.array([320., 100.]), 0, search=True)
            self.assertAlmostEqual(np.linalg.norm(app.started[-1]['delta_xyz_m']), .01)


if __name__ == '__main__':
    unittest.main()
