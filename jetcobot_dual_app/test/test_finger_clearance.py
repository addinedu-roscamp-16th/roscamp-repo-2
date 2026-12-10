"""12-10: finger on a neighbour -> picked last (12-09 user decision); mnms not checked."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import finger_clearance as f  # noqa: E402


def bar(oid, x, y, yaw=0.0, cls='chocolate_bar', size=(90.0, 35.0)):
    return {'id': oid, 'class_name': cls, 'center_xyz_mm': [x, y, 23.0],
            'object_long_yaw_deg': yaw, 'estimated_footprint_mm': list(size)}


class FingerClearanceTests(unittest.TestCase):
    def test_finger_positions(self):
        # long axis +x -> closing axis +y; finger centres at y = +-29 mm, 8 mm thick
        a, b = f.fingers(bar('a', 0, 0))
        self.assertAlmostEqual(float(a[:, 1].min()), 25.0, places=3)
        self.assertAlmostEqual(float(a[:, 1].max()), 33.0, places=3)
        self.assertAlmostEqual(float(b[:, 1].max()), -25.0, places=3)
        self.assertAlmostEqual(float(a[:, 0].max() - a[:, 0].min()), 15.0, places=3)

    def test_side_by_side_blocks_both(self):
        # parallel bars 45 mm apart: neighbour edge at 27.5 mm < finger outer face 33 mm
        objs = [bar('a', 0, 0), bar('b', 0, 45)]
        self.assertEqual(f.blocked_by(objs[0], objs), ['b'])
        self.assertEqual(f.blocked_by(objs[1], objs), ['a'])

    def test_end_to_end_is_clear(self):
        # same line, 100 mm apart along the long axis: fingers are beside, not on it
        objs = [bar('a', 0, 0), bar('b', 100, 0)]
        self.assertEqual(f.blocked_by(objs[0], objs), [])

    def test_mnms_not_checked_but_is_a_neighbour(self):
        objs = [bar('m', 0, 0, cls='mnms', size=(60.0, 53.0)), bar('b', 0, 45)]
        self.assertEqual(f.blocked_by(objs[0], objs), [])
        self.assertEqual(f.blocked_by(objs[1], objs), ['m'])

    def test_mark_and_order_key(self):
        objs = f.mark([bar('a', 0, 0), bar('b', 0, 45), bar('c', 300, 0)])
        self.assertEqual([o['finger_blocked'] for o in objs], [True, True, False])
        order = sorted(objs, key=lambda o: bool(o.get('finger_blocked')))
        self.assertEqual(order[0]['id'], 'c')


if __name__ == '__main__':
    unittest.main()
