"""11-28: three-zone scan merge and zone-first order (multi_pick/scan_zones.py)."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
from scan_zones import merge_zone_objects, order_by_zone, zone_rank  # noqa: E402

# right_base_link mm; left base at y +300 (left arm side), right base at the origin.
BASES = {'right': np.zeros(2), 'left': np.array([0.0, 300.0])}


def bar(oid, zone, x, y, cls='chocolate_bar'):
    return {'id': oid, 'zone': zone, 'class_name': cls, 'center_xyz_mm': [x, y, 23.0]}


class MergeTests(unittest.TestCase):
    def test_overlap_keeps_centre(self):
        kept, dropped = merge_zone_objects({
            'center': [bar('c1', 'center', -150, 150)],
            'left': [bar('left_o1', 'left', -152, 170), bar('left_o2', 'left', -150, 180)],
        })
        self.assertEqual([o['id'] for o in kept], ['c1', 'left_o2'])   # 20 mm twin dropped, 30 mm kept
        self.assertEqual(dropped, [('left_o1', 'c1')])

    def test_other_class_is_not_a_twin(self):
        kept, _ = merge_zone_objects({'center': [bar('c1', 'center', 0, 0)],
                                      'right': [bar('right_o1', 'right', 5, 0, cls='mentos')]})
        self.assertEqual(len(kept), 2)

    def test_larger_mask_wins(self):
        # 12-16 19:14: centre view cut the Mentos (51 x 16 mm), the right view saw all of it.
        centre, right = bar('object_1', 'center', -173, 35, 'mentos'), bar('right_object_1', 'right', -174, 25, 'mentos')
        centre['estimated_footprint_mm'], right['estimated_footprint_mm'] = [51.3, 15.6], [55.0, 33.4]
        kept, dropped = merge_zone_objects({'center': [centre], 'right': [right]})
        self.assertEqual(([o['id'] for o in kept], dropped), (['right_object_1'], [('object_1', 'right_object_1')]))

    def test_equal_or_no_size_keeps_centre(self):
        kept, _ = merge_zone_objects({'center': [bar('c1', 'center', 0, 0)], 'left': [bar('l1', 'left', 5, 0)]})
        self.assertEqual([o['id'] for o in kept], ['c1'])

    def test_missing_zone(self):
        kept, dropped = merge_zone_objects({'right': [bar('right_o1', 'right', 0, 0)]})
        self.assertEqual(([o['id'] for o in kept], dropped), (['right_o1'], []))


class OrderTests(unittest.TestCase):
    def test_rank(self):
        self.assertEqual([zone_rank(bar('a', z, 0, 0), 'left') for z in ('center', 'left', 'right')],
                         [0, 1, 2])

    def test_centre_first_then_own_zone(self):
        objects = [bar('L', 'left', -150, 330), bar('R', 'right', -150, -30),
                   bar('C1', 'center', -150, 200), bar('C2', 'center', -150, 100)]
        queue = order_by_zone(objects, ['left', 'right', 'left', 'right'], BASES)
        self.assertEqual([(o['id'], o['assigned_arm']) for o in queue],
                         [('C1', 'left'), ('C2', 'right'), ('L', 'left'), ('R', 'right')])

    def test_idle_arm_helps_other_zone(self):
        objects = [bar('L1', 'left', -150, 330), bar('L2', 'left', -150, 320)]
        queue = order_by_zone(objects, ['left', 'right'], BASES)
        self.assertEqual([o['assigned_arm'] for o in queue], ['left', 'right'])
        self.assertEqual({o['id'] for o in queue}, {'L1', 'L2'})

    def test_requested_count_takes_centre_only(self):
        objects = [bar('L', 'left', -150, 330), bar('C', 'center', -150, 150)]
        queue = order_by_zone(objects, ['right'], BASES)   # fill 1
        self.assertEqual(queue[0]['id'], 'C')

    def test_fewer_objects_than_turns(self):
        self.assertEqual(len(order_by_zone([bar('C', 'center', 0, 0)], ['left', 'right'], BASES)), 1)


if __name__ == '__main__':
    unittest.main()
