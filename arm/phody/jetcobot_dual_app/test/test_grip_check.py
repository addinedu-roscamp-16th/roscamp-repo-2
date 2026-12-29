"""12-10 grip check: 0 = nothing held, >0 = held, no valid value in 2 s = unknown (held)."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'moveit_pick'))


class _Node:
    def __init__(self, values):
        self.values, self.cb, self.logged = list(values), None, []

    def create_subscription(self, _type, topic, cb, _depth):
        self.topic, self.cb = topic, cb
        return object()

    def destroy_subscription(self, _sub):
        self.cb = None

    def get_logger(self):
        return types.SimpleNamespace(info=self.logged.append)

    def spin(self, _t):
        if self.values and self.cb:
            self.cb(types.SimpleNamespace(data=self.values.pop(0)))


class GripCheckTests(unittest.TestCase):
    def setUp(self):
        try:
            import std_msgs.msg  # noqa: F401
        except ImportError as exc:
            self.skipTest(str(exc))
        import grip_check
        self.g = grip_check

    def state(self, values, timeout=0.2):
        node = _Node(values)
        result = self.g.grip_state(node, 'left', node.spin, 'after lift', timeout=timeout)
        self.assertEqual(node.topic, '/left/gripper_value')
        self.assertEqual(len(node.logged), 1)          # one /rosout line
        return result

    def test_values(self):
        self.assertEqual(self.state([0]), 'empty')
        self.assertEqual(self.state([2]), 'held')       # chocobar
        self.assertEqual(self.state([-1, 27]), 'held')  # read failure skipped
        self.assertEqual(self.state([-1]), 'unknown')
        self.assertEqual(self.state([]), 'unknown')

    def test_exit_codes(self):
        self.assertEqual((self.g.GRIP_EMPTY_EXIT, self.g.GRIP_DROPPED_EXIT), (76, 77))
        self.assertEqual(self.g.GRIP_WAIT_S, 2.0)

    def test_reach_grid_after_fine(self):
        # 12-16 18:48 run: stereo (-148, 3) mm reachable by right; after fine (-124, 18) not.
        import grip_check
        self.assertEqual(grip_check.UNREACHABLE_EXIT, 78)
        self.assertTrue(grip_check.reach_grid_ok('right', (-148.3, 2.7)))
        self.assertFalse(grip_check.reach_grid_ok('right', (-124.0, 18.4)))
        self.assertFalse(grip_check.reach_grid_ok('left', (-124.0, 18.4)))
        self.assertFalse(grip_check.reach_grid_ok('right', (5000.0, 0.0)))   # off the grid


if __name__ == '__main__':
    unittest.main()
