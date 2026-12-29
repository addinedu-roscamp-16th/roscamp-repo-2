"""12-09/12-10 mnms (M&M's tetrahedron): class priors, object type, grasp height, fine vertex, fleet kind."""
import sys
import types
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
for sub in ('multi_pick', 'moveit_pick'):
    sys.path.insert(0, str(SCRIPTS / sub))


class MnmsTests(unittest.TestCase):
    def test_class_priors_only_for_mnms(self):
        import multi_roi_perception as m
        p = m.MultiROIPerception.__new__(m.MultiROIPerception)
        p.args = types.SimpleNamespace(floor_z_m=0.008, object_height_mm=15.0, height_tolerance_mm=15.0,
                                       length_range_m=(0.02, 0.12), width_range_m=(0.005, 0.05))
        self.assertAlmostEqual(p.top_z('chocolate_bar'), 0.023)
        self.assertAlmostEqual(p.top_z(None), 0.023)
        self.assertAlmostEqual(p.top_z('mnms'), 0.033)
        self.assertEqual(p.prior('mentos', 'width_range_m'), (0.005, 0.05))
        self.assertEqual(p.prior('mnms', 'width_range_m'), (0.03, 0.09))
        self.assertEqual(p.prior('mnms', 'height_tolerance_mm'), 25.0)
        # 12-09/12-10: pairing skips the top slice / rectangle / its size check, mnms only
        self.assertIs(m.CLASS_PRIORS['mnms']['top_rectangle'], False)
        self.assertNotIn('chocolate_bar', m.CLASS_PRIORS)

    def test_grasp_raised_for_mnms(self):
        import move_right_sam_yaw as g
        for side, raised in (('left', 0.004), ('right', 0.009)):   # 12-10: left 5 mm lower
            self.assertAlmostEqual(g.grasp_tcp_target_z_m(side, 'mnms') - g.grasp_tcp_target_z_m(side),
                                   raised)

    def test_held_mnms_two_boxes_lowered(self):
        """12-10: mnms = two stacked boxes; left bottom 4 mm further below the tips (gripped higher)."""
        try:
            import held_object as h
            boxes = {t: h.attached_object(t, 'left') for t in ('mnms', 'chocobar')}
        except ImportError as exc:      # moveit_msgs not in this interpreter
            self.skipTest(str(exc))
        mnms = boxes['mnms'].object
        dims = [[round(v * 1000, 1) for v in p.dimensions] for p in mnms.primitives]
        self.assertEqual(dims, [[68.0, 59.0, 25.0], [34.0, 30.0, 25.0]])
        # left: tips 40 mm below TCP, bottom 3 + 4 mm below the tips
        z = [round(p.position.z * 1000, 1) for p in mnms.primitive_poses]
        self.assertEqual(z, [40 + 3 + 4 - 12.5, 40 + 3 + 4 - 37.5])
        bar = boxes['chocobar'].object.primitive_poses[0].position.z * 1000
        self.assertAlmostEqual(bar, 40 + 3 - 7.5)          # unchanged

    def test_triangle_edge_yaw(self):
        """12-10 (가): mnms grip yaw from the enclosing triangle; compared mod 60."""
        import math
        import numpy as np
        try:
            import sam_dual_yaw_moveit as sam
        except ImportError as exc:
            self.skipTest(str(exc))
        r, rot = 0.04, math.radians(17.0)          # equilateral, one edge at 17 + 90 deg
        corners = [(r * math.cos(rot + k * 2 * math.pi / 3), r * math.sin(rot + k * 2 * math.pi / 3))
                   for k in range(3)]
        pts = []
        for i in range(3):
            a, b = np.array(corners[i]), np.array(corners[(i + 1) % 3])
            pts += [a + (b - a) * t for t in np.linspace(0, 1, 40)]
        yaw = sam.triangle_edge_yaw(np.array(pts))
        self.assertLess(sam.yaw_difference_60(yaw, 17.0 + 90.0), 1.0)
        self.assertAlmostEqual(sam.yaw_difference_60(10.0, 65.0), 5.0)
        self.assertAlmostEqual(sam.yaw_difference_60(-61.7, 0.5), 2.2)
        import multi_roi_perception as m
        self.assertIs(m.CLASS_PRIORS['mnms']['triangle_yaw'], True)

    def test_mask_centroid_fallback_flag(self):
        """12-10 (나): mnms pairs by mask centroids only when feature matching found nothing."""
        try:
            import multi_roi_perception as m
        except ImportError as exc:
            self.skipTest(str(exc))
        self.assertIs(m.CLASS_PRIORS['mnms']['mask_centroid_fallback'], True)
        for cls, prior in m.CLASS_PRIORS.items():
            if cls != 'mnms':
                self.assertFalse(prior.get('mask_centroid_fallback', False))
        self.assertTrue(hasattr(m.MultiROIPerception, 'mask_centroid_trial'))

    def test_object_type_of(self):
        import sam_multi_lane as lane
        of = lane.LaneApp._object_type_of
        self.assertEqual(of(None, {'class_name': 'mnms'}), 'mnms')
        self.assertEqual(of(None, {'class_name': 'mentos'}), 'mentos_pair')
        self.assertEqual(of(None, {'class_name': 'chocolate_bar'}), 'chocobar')

    def test_fine_vertex_for_mnms(self):
        """12-10: mnms fine anchor = topmost mask row (mean x there); chocobar keeps box centre."""
        import numpy as np
        import fine_yolo

        mask = np.zeros((480, 640), np.float32)
        for y in range(100, 300):          # triangle: apex at (200, 100), widening downward
            half = (y - 100) // 2
            mask[y, 200 - half:201 + half] = 1.0

        class _T:
            def __init__(self, a): self.a = a
            def cpu(self): return self
            def numpy(self): return self.a
            def __len__(self): return len(self.a)

        class _Model:
            names = {0: 'chocolate_bar', 1: 'mentos', 2: 'mnms'}
            def predict(self, *a, **k):
                r = types.SimpleNamespace(masks=types.SimpleNamespace(data=_T(mask[None])),
                                          boxes=types.SimpleNamespace(xyxy=_T(np.array([[100., 100., 300., 300.]]))))
                return [r]

        image = np.zeros((480, 640, 3), np.uint8)
        det, _ = fine_yolo.YoloFineDetector(_Model(), 'cpu', class_name='mnms').detect(image)
        self.assertEqual((det['x'], det['y']), (200.0, 100.0))
        self.assertAlmostEqual(det['mask_cx'], 200.0)   # symmetric triangle: vertex above centre
        mask[200:300, 200:300] = 1.0                     # bulk to the right -> vertex upper-left
        det, _ = fine_yolo.YoloFineDetector(_Model(), 'cpu', class_name='mnms').detect(image)
        self.assertLess(det['x'], det['mask_cx'])
        mask[200:300, 200:300] = 0.0
        det, _ = fine_yolo.YoloFineDetector(_Model(), 'cpu', class_name='chocolate_bar').detect(image)
        self.assertEqual(det['x'], 200.0)    # box centre (100 + 300) / 2

    def test_mnms_fine_best(self):
        import sam_multi_lane as lane
        self.assertEqual(lane.MNMS_BEST_X_CHOICES, {'left': (167.0, 467.0), 'right': (167.0, 467.0)})
        self.assertEqual(lane.MNMS_Y_RANGE, (216.0, 254.0))
        self.assertEqual(lane.MNMS_X_TOL, 30.0)
        app = lane.LaneApp.__new__(lane.LaneApp)
        app.__dict__['auto_fine_profile_type'] = 'mnms'
        app.__dict__['args'] = type('A', (), {'arm': 'left'})()
        try:
            self.assertEqual(app.auto_fine_best_x_choices(), (167.0, 467.0))
            self.assertIsNone(app.auto_fine_j6_deg({'edge_tilt_deg': 1.9}))
            self.assertEqual(app.auto_fine_j6_deg({'edge_tilt_deg': 5.0}), -5.0)
        except AttributeError as exc:   # per-arm property wrappers in some app classes
            self.skipTest(str(exc))

    def test_mnms_edge_tilt(self):
        """12-10: right-triangle look = one edge from the top vertex straight down."""
        import numpy as np
        import fine_yolo
        mask = np.zeros((480, 640), np.uint8)
        cv2_tri = np.array([[150, 200], [150, 470], [450, 470]], np.int32)
        import cv2
        cv2.fillPoly(mask, [cv2_tri], 1)
        self.assertLess(abs(fine_yolo.mnms_edge_tilt_deg(mask)), 1.0)
        mask[:] = 0
        tip = np.array([300, 200]); edge = np.array([np.sin(np.radians(10)), np.cos(np.radians(10))]) * 270
        cv2.fillPoly(mask, [np.array([tip, tip + edge, [100, 470]], np.int32)], 1)
        self.assertAlmostEqual(fine_yolo.mnms_edge_tilt_deg(mask), 10.0, delta=1.5)

    def test_fine_move_uses_vertex(self):
        """12-10 15:59: the move used the box centre (198.2 = BEST) while the vertex sat at x=2."""
        import numpy as np
        from fine_roi_real import roi_translation
        camera = np.diag([1., -1., -1., 1.]); camera[2, 3] = 0.3   # looking down
        K = np.array([[500., 0, 320], [0, 500., 240], [0, 0, 1]])
        box = (0, 171, 396, 480)                       # centre x 198 -> no move
        self.assertEqual(np.linalg.norm(roi_translation(box, 'x', camera, K, np.zeros(5), 0.,
                                                        target_pixel_xy=(198., 163.))), 0.)
        vertex = (1, 171, 3, 172)                      # what auto_fine passes for mnms (vertex x 2)
        moved = roi_translation(vertex, 'x', camera, K, np.zeros(5), 0., max_distance=.01,
                                target_pixel_xy=(198., 163.))
        self.assertGreater(np.linalg.norm(moved), .003)

    def test_fleet_kinds(self):
        import yaml
        path = Path(__file__).resolve().parents[1] / 'config' / 'fleet_names_pending.yaml'
        kinds = yaml.safe_load(path.read_text(encoding='utf-8'))['kinds']
        self.assertEqual(kinds, {'choco_bar': 'chocolate_bar', 'mentos': 'mentos', 'mnms': 'mnms'})


if __name__ == '__main__':
    unittest.main()
