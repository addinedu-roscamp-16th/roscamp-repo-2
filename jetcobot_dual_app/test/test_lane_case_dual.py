"""12-05 (가): B enter as a lane goal; blocked -> the old combined goal once (lane_case_dual.py)."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'right_place_trial'))
import lane_case_dual as d  # noqa: E402
import rclpy.action  # noqa: E402


class _Coord:
    node = None

    def __init__(self, away=0.0):
        self.away = away

    def state(self):
        return {f'left_{i}_Joint': self.away for i in range(1, 7)}


def _phase(lane_enter=True):
    from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
    traj = JointTrajectory(joint_names=[f'left_{i}_Joint' for i in range(1, 7)])
    traj.points = [JointTrajectoryPoint(positions=[0.0] * 6)]
    result = types.SimpleNamespace(trajectory=types.SimpleNamespace(joint_trajectory=traj))
    return {'side': 'left', 'goal': {'left_1_Joint': 0.0}, 'label': 'L ENTER',
            'result': result, 'lane_enter': lane_enter}


class EnterTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.saved = (d.crc.wait_action, d.lc.ORIGINAL_EXECUTE, d.LANE_EXECUTE,
                      rclpy.action.ActionClient, d.lc.path_section_return)
        rclpy.action.ActionClient = lambda *a, **k: 'client'
        d.lc.ORIGINAL_EXECUTE = lambda coord, phases: self.calls.append(('combined', phases))

    def tearDown(self):
        (d.crc.wait_action, d.lc.ORIGINAL_EXECUTE, d.LANE_EXECUTE,
         rclpy.action.ActionClient, d.lc.path_section_return) = self.saved

    def test_lane_goal_when_free(self):
        d.crc.wait_action = lambda *a, **k: self.calls.append('lane')
        d.dual_execute_phases(_Coord(), [_phase()])
        self.assertEqual(self.calls, ['lane'])

    def _blocked(self, sections_ok, away=0.0):
        def blocked(*a, **k):
            raise RuntimeError('left joint goal collides with the other arm path; no Pi goal sent')
        d.crc.wait_action = blocked
        d.lc.path_section_return = lambda *a, **k: (self.calls.append('sections'), sections_ok)[1]
        d.dual_execute_phases(_Coord(away), [_phase()])

    def test_blocked_then_sections(self):
        self._blocked(True)
        self.assertEqual(self.calls, ['sections'])

    def test_blocked_sections_fail_then_combined_once(self):
        self._blocked(False)
        self.assertEqual(self.calls[0], 'sections')
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1][0], 'combined')
        self.assertFalse(self.calls[1][1][0]['lane_enter'])

    def test_section_blocked_midway_no_combined(self):
        with self.assertRaises(RuntimeError):
            self._blocked(False, away=0.5)      # 0.5 rad ~ 29 deg off see_center
        self.assertEqual(self.calls, ['sections'])

    def test_other_error_not_hidden(self):
        def failed(*a, **k):
            raise RuntimeError('Pi rejected goal')
        d.crc.wait_action = failed
        with self.assertRaises(RuntimeError):
            d.dual_execute_phases(_Coord(), [_phase()])
        self.assertEqual(self.calls, [])

    def test_return_and_c_unchanged(self):
        seen = []
        d.LANE_EXECUTE = lambda coord, phases: seen.append(phases)
        d.dual_execute_phases(_Coord(), [_phase(lane_enter=False)])
        self.assertEqual(len(seen), 1)


class OwnArmCacheTests(unittest.TestCase):
    def setUp(self):
        import json
        import tempfile
        from moveit_msgs.msg import MotionPlanResponse
        from rclpy.serialization import serialize_message
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name) / 'entry_1'
        folder.mkdir()
        (folder / 'phase.cdr').write_bytes(serialize_message(MotionPlanResponse()))
        start = {f'{s}_{i}_Joint': 0.0 for s in ('left', 'right') for i in range(1, 7)}
        start.update({f'right_{i}_Joint': 1.0 for i in range(1, 7)})   # peer far away
        end = {k: 0.2 for k in start}
        (folder / 'manifest.json').write_text(json.dumps(
            {'start': start, 'end': end, 'goal': {'left_1_Joint': 0.2}}))
        self.saved = d.crc._preplace_entries
        d.crc._preplace_entries = lambda arm, held: [folder]

    def tearDown(self):
        d.crc._preplace_entries = self.saved
        self.tmp.cleanup()

    def _state(self, own):
        state = {f'left_{i}_Joint': own for i in range(1, 7)}
        state.update({f'right_{i}_Joint': -1.0 for i in range(1, 7)})
        return state

    def test_peer_pose_ignored(self):
        phases = d.own_arm_cache(self._state(0.0), 'left', 'mentos_pair', 'L')
        self.assertEqual(len(phases), 1)
        self.assertTrue(phases[0]['lane_enter'])
        self.assertEqual(phases[0]['end']['left_1_Joint'], 0.2)
        self.assertEqual(phases[0]['end']['right_1_Joint'], -1.0)   # peer: measured, not stored

    def test_own_drift_over_3_deg_plans(self):
        self.assertIsNone(d.own_arm_cache(self._state(0.06), 'left', 'mentos_pair', 'L'))


if __name__ == '__main__':
    unittest.main()
