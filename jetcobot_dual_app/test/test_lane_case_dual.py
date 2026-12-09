"""12-05 (가): B enter as a lane goal; blocked -> the old combined goal once (lane_case_dual.py)."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'right_place_trial'))
import lane_case_dual as d  # noqa: E402
import tempfile as _tempfile  # noqa: E402

_FLAGS = Path(_tempfile.mkdtemp())
d.b_return_flag = lambda arm: _FLAGS / f'b_return_{arm}'   # never the app's real flag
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
                      rclpy.action.ActionClient, d.lc.path_section_return, d.peer_returning)
        rclpy.action.ActionClient = lambda *a, **k: 'client'
        d.peer_returning = lambda coord, arm: None
        d.lc.ORIGINAL_EXECUTE = lambda coord, phases: self.calls.append(('combined', phases))

    def tearDown(self):
        (d.crc.wait_action, d.lc.ORIGINAL_EXECUTE, d.LANE_EXECUTE,
         rclpy.action.ActionClient, d.lc.path_section_return, d.peer_returning) = self.saved

    def test_straight_not_sent_sections_first(self):
        # 12-07 "둘 다 가자": no straight lane goal even when it would be free.
        saved = d._WAIT_ACTION
        d._WAIT_ACTION = lambda *a, **k: self.calls.append('lane')
        d.crc.wait_action = d._wait_action
        d.lc.path_section_return = lambda *a, **k: (self.calls.append('sections'), True)[1]
        try:
            d.dual_execute_phases(_Coord(), [_phase()])
        finally:
            d._WAIT_ACTION = saved
        self.assertEqual(self.calls, ['sections'])

    def test_return_straight_not_sent_sections_first(self):
        saved = d._WAIT_ACTION
        d._WAIT_ACTION = lambda *a, **k: self.calls.append('lane')
        d.crc.wait_action = d._wait_action
        d.lc.path_section_return = lambda *a, **k: (self.calls.append('sections'), True)[1]
        phase = dict(_phase(lane_enter=False), lane=True)
        try:
            d.lc.lane_execute_phases(_Coord(), [phase])
        finally:
            d._WAIT_ACTION = saved
        self.assertEqual(self.calls, ['sections'])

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

    def test_blocked_peer_returning_combined_at_once(self):
        # 12-07 17:14: other arm on its B return -> no section search (16.9 s), combined goal.
        d.peer_returning = lambda coord, arm: 9.6
        self._blocked(True)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0], 'combined')
        self.assertFalse(self.calls[0][1][0]['lane_enter'])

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
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.far = self._entry('entry_far', 1.0, 0.2)       # planned with the peer far away
        self.near = self._entry('entry_near', -0.95, 0.3)   # peer 2.9 deg from now
        self.entries = [self.far, self.near]
        self.saved = d.crc._preplace_entries
        d.crc._preplace_entries = lambda arm, held: self.entries

    def _entry(self, name, peer, end_value):
        import json
        from moveit_msgs.msg import MotionPlanResponse
        from rclpy.serialization import serialize_message
        folder = Path(self.tmp.name) / name
        folder.mkdir()
        (folder / 'phase.cdr').write_bytes(serialize_message(MotionPlanResponse()))
        start = {f'left_{i}_Joint': 0.0 for i in range(1, 7)}
        start.update({f'right_{i}_Joint': peer for i in range(1, 7)})
        end = {k: end_value for k in start}
        (folder / 'manifest.json').write_text(json.dumps(
            {'start': start, 'end': end, 'goal': {'left_1_Joint': end_value}}))
        return folder

    def tearDown(self):
        d.crc._preplace_entries = self.saved
        self.tmp.cleanup()

    def _state(self, own):
        state = {f'left_{i}_Joint': own for i in range(1, 7)}
        state.update({f'right_{i}_Joint': -1.0 for i in range(1, 7)})
        return state

    def test_path_planned_with_peer_closest(self):
        phases = d.own_arm_cache(self._state(0.0), 'left', 'mentos_pair', 'L')
        self.assertEqual(len(phases), 1)
        self.assertTrue(phases[0]['lane_enter'])
        self.assertEqual(phases[0]['end']['left_1_Joint'], 0.3)    # entry_near
        self.assertEqual(phases[0]['end']['right_1_Joint'], -1.0)   # peer: measured, not stored

    def test_peer_far_from_every_path_plans(self):
        self.entries = [self.far]
        self.assertIsNone(d.own_arm_cache(self._state(0.0), 'left', 'mentos_pair', 'L'))

    def _with_peer_on_b(self, on_b):
        self.entries = [self.far]
        center = {f'right_{i}_Joint': 1.0 for i in range(1, 7)}     # where far was planned
        saved = d.peer_on_b_path
        d.peer_on_b_path = lambda state, peer: on_b
        try:
            return d.own_arm_cache(self._state(0.0), 'left', 'mentos_pair', 'L', center)
        finally:
            d.peer_on_b_path = saved

    def test_peer_returning_to_see_center_uses_path(self):
        self.assertEqual(self._with_peer_on_b(True)[0]['end']['left_1_Joint'], 0.2)

    def test_peer_picking_off_its_b_path_not_compared_with_see_center(self):
        # 12-07 (나) 15:38: the right arm was picking 55 deg from see_center.
        self.assertIsNone(self._with_peer_on_b(False))

    def test_own_drift_over_3_deg_plans(self):
        self.assertIsNone(d.own_arm_cache(self._state(0.06), 'left', 'mentos_pair', 'L'))


class ResumeReturnTests(unittest.TestCase):
    def _phases(self):
        from moveit_msgs.msg import MotionPlanResponse
        from trajectory_msgs.msg import JointTrajectoryPoint
        from builtin_interfaces.msg import Duration
        result = MotionPlanResponse()
        traj = result.trajectory.joint_trajectory
        traj.joint_names = [f'left_{i}_Joint' for i in range(1, 7)]
        for k in range(5):                       # 0, 0.1, ... 0.4 rad, 1 s apart
            traj.points.append(JointTrajectoryPoint(positions=[0.1 * k] * 6,
                                                    time_from_start=Duration(sec=k)))
        return [{'side': 'left', 'lane': True, 'result': result,
                 'start': {n: 0.0 for n in traj.joint_names}}]

    def setUp(self):
        self.saved = d.lc.lane_preplace_return
        d.lc.lane_preplace_return = lambda coord, arm, fwd, already_at_pre_place=False: self._phases()

    def tearDown(self):
        d.lc.lane_preplace_return = self.saved

    def _coord(self, value):
        return types.SimpleNamespace(state=lambda: {f'left_{i}_Joint': value for i in range(1, 7)})

    def test_at_pre_place_unchanged(self):
        phases = d.dual_preplace_return(self._coord(0.01), 'left', None, already_at_pre_place=True)
        self.assertEqual(len(phases[0]['result'].trajectory.joint_trajectory.points), 5)

    def test_midway_starts_at_closest_point(self):
        phases = d.dual_preplace_return(self._coord(0.21), 'left', None, already_at_pre_place=True)
        points = phases[0]['result'].trajectory.joint_trajectory.points
        self.assertEqual(len(points), 3)
        self.assertAlmostEqual(points[0].positions[0], 0.2)
        self.assertEqual(points[0].time_from_start.sec, 0)
        self.assertEqual(points[-1].time_from_start.sec, 2)
        self.assertAlmostEqual(phases[0]['start']['left_1_Joint'], 0.2)

    def test_far_from_path_unchanged(self):
        phases = d.dual_preplace_return(self._coord(1.5), 'left', None, already_at_pre_place=True)
        self.assertEqual(len(phases[0]['result'].trajectory.joint_trajectory.points), 5)


class DeviationSectionTests(unittest.TestCase):
    """12-07 (가): sections follow the stored path within 5 deg."""

    def _traj(self, rows):
        from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
        traj = JointTrajectory()
        traj.joint_names = [f'left_{i}_Joint' for i in range(1, 7)]
        for j1, j2 in rows:
            traj.points.append(JointTrajectoryPoint(positions=[j1, j2, 0.0, 0.0, 0.0, 0.0]))
        return traj

    def _coord(self, valid=lambda q: True):
        state = {f'{s}_{i}_Joint': 0.0 for s in ('left', 'right') for i in range(1, 7)}
        return types.SimpleNamespace(state=lambda: dict(state),
                                     valid=lambda q, group_name=None: valid(q))

    def test_straight_path_one_section(self):
        traj = self._traj([(0.1 * k, 0.0) for k in range(6)])
        self.assertEqual(len(d.dual_path_sections(self._coord(), 'left', traj)), 1)

    def test_bend_keeps_the_corner(self):
        # J1 0 -> 0.5 rad, then J2 0 -> 0.5 rad: cutting the corner is ~14 deg off the path
        rows = [(0.1 * k, 0.0) for k in range(6)] + [(0.5, 0.1 * k) for k in range(1, 6)]
        sections = d.dual_path_sections(self._coord(), 'left', self._traj(rows))
        self.assertEqual(len(sections), 2)
        self.assertAlmostEqual(sections[0]['left_1_Joint'], 0.5)
        self.assertAlmostEqual(sections[0]['left_2_Joint'], 0.0)


if __name__ == '__main__':
    unittest.main()


class PeerOnPathTests(unittest.TestCase):
    def test_near_a_stored_point_only(self):
        import tempfile
        from moveit_msgs.msg import MotionPlanResponse
        from rclpy.serialization import serialize_message
        from trajectory_msgs.msg import JointTrajectoryPoint
        tmp = tempfile.TemporaryDirectory()
        entry = Path(tmp.name) / 'right_chocobar' / 'entry_1'
        entry.mkdir(parents=True)
        response = MotionPlanResponse()
        traj = response.trajectory.joint_trajectory
        traj.joint_names = [f'right_{i}_Joint' for i in range(1, 7)]
        traj.points = [JointTrajectoryPoint(positions=[0.0] * 6),
                       JointTrajectoryPoint(positions=[1.0] * 6)]
        (entry / 'phase.cdr').write_bytes(serialize_message(response))
        (entry / 'manifest.json').write_text('{}')
        saved = d.crc.PREPLACE_CACHE
        d.crc.PREPLACE_CACHE = Path(tmp.name)
        try:
            on = {f'right_{i}_Joint': 1.15 for i in range(1, 7)}     # 8.6 deg past the end
            mid = {f'right_{i}_Joint': 0.5 for i in range(1, 7)}     # between points, on the line
            mid['right_1_Joint'] = 0.6                                 # 5.7 deg off the line
            off = {f'right_{i}_Joint': 0.5 for i in range(1, 7)}
            off['right_1_Joint'] = 0.75                                # 14 deg off the line
            self.assertTrue(d.peer_on_b_path(on, 'right'))
            self.assertTrue(d.peer_on_b_path(mid, 'right'))
            self.assertFalse(d.peer_on_b_path(off, 'right'))
        finally:
            d.crc.PREPLACE_CACHE = saved
            tmp.cleanup()


class OwnArmCachePeerOnPathTests(unittest.TestCase):
    """12-07 16:20 bug: own_arm_cache passed the joint-name list, not the arm, to
    peer_on_b_path (always False). Not patched here."""

    def test_peer_returning_uses_see_center_path(self):
        import json
        import tempfile
        from moveit_msgs.msg import MotionPlanResponse
        from rclpy.serialization import serialize_message
        from trajectory_msgs.msg import JointTrajectoryPoint
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        peer_entry = root / 'right_chocobar' / 'entry_1'       # right B path: 1.0 -> 0.0 rad
        peer_entry.mkdir(parents=True)
        response = MotionPlanResponse()
        traj = response.trajectory.joint_trajectory
        traj.joint_names = [f'right_{i}_Joint' for i in range(1, 7)]
        traj.points = [JointTrajectoryPoint(positions=[1.0] * 6),
                       JointTrajectoryPoint(positions=[0.0] * 6)]
        (peer_entry / 'phase.cdr').write_bytes(serialize_message(response))
        (peer_entry / 'manifest.json').write_text('{}')
        own_entry = root / 'left_chocobar' / 'entry_1'          # planned with right at 1.0
        own_entry.mkdir(parents=True)
        (own_entry / 'phase.cdr').write_bytes(serialize_message(MotionPlanResponse()))
        start = {f'left_{i}_Joint': 0.0 for i in range(1, 7)}
        start.update({f'right_{i}_Joint': 1.0 for i in range(1, 7)})
        (own_entry / 'manifest.json').write_text(json.dumps(
            {'start': start, 'end': start, 'goal': {'left_1_Joint': 0.0}}))
        saved = d.crc.PREPLACE_CACHE
        d.crc.PREPLACE_CACHE = root
        try:
            state = dict(start)
            state.update({f'right_{i}_Joint': 0.1 for i in range(1, 7)})   # returning, near end
            center = {f'right_{i}_Joint': 1.0 for i in range(1, 7)}
            self.assertIsNotNone(d.own_arm_cache(state, 'left', 'chocobar', 'L', center))
            state.update({f'right_{i}_Joint': -1.0 for i in range(1, 7)})  # off its B path
            self.assertIsNone(d.own_arm_cache(state, 'left', 'chocobar', 'L', center))
        finally:
            d.crc.PREPLACE_CACHE = saved
            tmp.cleanup()


class PeerReturningTests(unittest.TestCase):
    """12-07: the other arm on its stored B path and > 3 deg from see_center = returning."""
    def setUp(self):
        self.saved = (d.peer_on_b_path, d.crc.named_goals)
        d.crc.named_goals = lambda coord, name: {
            'right': {f'right_{i}_Joint': 0.0 for i in range(1, 7)}}

    def tearDown(self):
        d.peer_on_b_path, d.crc.named_goals = self.saved

    def _coord(self, right):
        state = {f'left_{i}_Joint': 0.0 for i in range(1, 7)}
        state.update({f'right_{i}_Joint': right for i in range(1, 7)})
        return types.SimpleNamespace(state=lambda: state)

    def test_on_path_away_from_center(self):
        d.peer_on_b_path = lambda state, peer: peer == 'right'
        self.assertAlmostEqual(d.peer_returning(self._coord(0.2), 'left'), 11.459, places=2)

    def test_at_see_center(self):
        d.peer_on_b_path = lambda state, peer: True
        self.assertIsNone(d.peer_returning(self._coord(0.04), 'left'))   # 2.3 deg

    def test_flag_counts_off_path(self):
        # 18:54: left lift-rotate-lower (off its stored path) while its B return runs.
        d.peer_on_b_path = lambda state, peer: False
        d.b_return_flag('right').touch()
        try:
            self.assertAlmostEqual(d.peer_returning(self._coord(0.5), 'left'), 28.648, places=2)
        finally:
            d.b_return_flag('right').unlink()

    def test_not_on_path(self):
        d.peer_on_b_path = lambda state, peer: False
        self.assertIsNone(d.peer_returning(self._coord(0.5), 'left'))
