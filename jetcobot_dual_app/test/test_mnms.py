"""12-09 mnms (M&M's tetrahedron) start values: class priors, object type, grasp height."""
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

    def test_grasp_raised_for_mnms(self):
        import move_right_sam_yaw as g
        for side in ('left', 'right'):
            self.assertAlmostEqual(g.grasp_tcp_target_z_m(side, 'mnms') - g.grasp_tcp_target_z_m(side),
                                   0.019)

    def test_object_type_of(self):
        import sam_multi_lane as lane
        of = lane.LaneApp._object_type_of
        self.assertEqual(of(None, {'class_name': 'mnms'}), 'mnms')
        self.assertEqual(of(None, {'class_name': 'mentos'}), 'mentos_pair')
        self.assertEqual(of(None, {'class_name': 'chocolate_bar'}), 'chocobar')


if __name__ == '__main__':
    unittest.main()
