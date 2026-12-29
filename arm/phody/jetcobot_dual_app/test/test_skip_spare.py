"""12-17 user: an unreachable item is replaced by a recognised spare of the same kind."""
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import sam_multi_dual_a as d  # noqa: E402  (loads sam_multi_real as d.base)
import reach_check  # noqa: E402

real = d.base


def obj(oid, kind, reach='LR'):
    return {'id': oid, 'class_name': kind, 'reach': {'left': 'L' in reach, 'right': 'R' in reach}}


def make(spares, goal=True):
    app = object.__new__(real.MultiApp if hasattr(real, 'MultiApp') else d.DualAApp)
    app.fleet_goal = {'need_by': {}} if goal else None
    app.fleet_spares = list(spares)
    app._order_by_side = lambda objects, arms: list(objects)
    return app


class SpareTests(unittest.TestCase):
    def test_same_kind_reachable_spare_is_taken(self):
        app = make([obj('a', 'choco_bar'), obj('b', 'mentos', 'L'), obj('c', 'mentos')])
        spare = app._fleet_spare_for(obj('x', 'mentos'), 'right')
        self.assertEqual(spare['id'], 'b')
        self.assertEqual(spare['assigned_arm'], 'left')       # right does not reach b
        self.assertEqual([o['id'] for o in app.fleet_spares], ['a', 'c'])

    def test_none_without_goal_kind_or_reach(self):
        self.assertIsNone(make([obj('b', 'mentos')], goal=False)._fleet_spare_for(obj('x', 'mentos'), 'left'))
        self.assertIsNone(make([obj('a', 'choco_bar')])._fleet_spare_for(obj('x', 'mentos'), 'left'))
        self.assertIsNone(make([obj('b', 'mentos', '')])._fleet_spare_for(obj('x', 'mentos'), 'left'))


if __name__ == '__main__':
    unittest.main()
