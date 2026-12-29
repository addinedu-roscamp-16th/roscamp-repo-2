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
d.b_entry_record = lambda arm: _FLAGS / f'b_entry_{arm}'  # 12-16: never the real record
d.b_return_plan = lambda arm: _FLAGS / f'b_return_plan_{arm}'   # 12-16: same
d.b_enter_flag = lambda arm: _FLAGS / f'b_enter_{arm}'          # 12-16: same
import rclpy.action  # noqa: E402


def _path_cdr(arm, travel):
    """12-16: serialized stored path of this arm from 0 to `travel` rad (joint travel)."""
    from moveit_msgs.msg import MotionPlanResponse
    from rclpy.serialization import serialize_message
    from trajectory_msgs.msg import JointTrajectoryPoint
    response = MotionPlanResponse()
    traj = response.trajectory.joint_trajectory
    traj.joint_names = [f'{arm}_{i}_Joint' for i in range(1, 7)]
    traj.points = [JointTrajectoryPoint(positions=[0.0] * 6),
                   JointTrajectoryPoint(positions=[travel] * 6)]
    return serialize_message(response)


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

    def test_peer_returning_still_sections(self):
        # 12-16 user: the 12-07 17:14 "combined goal at once" branch is gone.
        d.peer_returning = lambda coord, arm: 9.6
        self._blocked(True)
        self.assertEqual(self.calls, ['sections'])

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
        (folder / 'phase.cdr').write_bytes(_path_cdr('left', end_value))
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

    def test_shortest_path_not_peer_closest(self):
        # 12-16 user (가): shortest joint travel (was: other arm closest, entry_near 0.3).
        phases = d.own_arm_cache(self._state(0.0), 'left', 'mentos_pair', 'L')
        self.assertEqual(len(phases), 1)
        self.assertTrue(phases[0]['lane_enter'])
        self.assertEqual(phases[0]['end']['left_1_Joint'], 0.2)    # entry_far, shorter
        self.assertEqual(phases[0]['end']['right_1_Joint'], -1.0)   # peer: measured, not stored

    def test_peer_far_from_every_path_still_uses_it(self):
        # 12-16 user: no PEER_DRIFT_DEG limit; the stored path is used anyway.
        self.entries = [self.far]
        self.assertIsNotNone(d.own_arm_cache(self._state(0.0), 'left', 'mentos_pair', 'L'))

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

    def test_peer_picking_off_its_b_path_still_uses_path(self):
        # 12-16 user: no PEER_DRIFT_DEG limit (was None: 12-07 (나) 15:38).
        self.assertIsNotNone(self._with_peer_on_b(False))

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
        self.forwards = []

        def lane_return(coord, arm, fwd, already_at_pre_place=False):
            self.forwards.append(fwd)
            return self._phases()
        d.lc.lane_preplace_return = lane_return
        self.tmp = _tempfile.TemporaryDirectory()
        self.saved_cache = d.crc.PREPLACE_CACHE
        d.crc.PREPLACE_CACHE = Path(self.tmp.name)      # 12-16: no stored path unless added

    def tearDown(self):
        d.lc.lane_preplace_return = self.saved
        d.crc.PREPLACE_CACHE = self.saved_cache
        self.tmp.cleanup()

    def _stored(self, held, name, travel):
        folder = Path(self.tmp.name) / f'left_{held}' / name
        folder.mkdir(parents=True)
        (folder / 'phase.cdr').write_bytes(_path_cdr('left', travel))
        (folder / 'manifest.json').write_text('{}')

    def test_solo_return_uses_shortest_stored_path_ending_here(self):
        # 12-16 user: the solo B enter path reversed, not the path the arm entered by.
        self._stored('chocobar', 'entry_long', 0.4)     # ends 0.4 rad: far from the arm
        self._stored('mnms', 'entry_here', 0.01)        # ends at the arm (any held object)
        d.dual_preplace_return(self._coord(0.01), 'left', {'result': 'entered'},
                               already_at_pre_place=True)
        traj = self.forwards[0]['result'].trajectory.joint_trajectory
        self.assertAlmostEqual(traj.points[-1].positions[0], 0.01)

    def test_no_stored_path_here_keeps_entered_path(self):
        self._stored('chocobar', 'entry_long', 0.4)
        d.dual_preplace_return(self._coord(0.01), 'left', {'result': 'entered'},
                               already_at_pre_place=True)
        self.assertEqual(self.forwards[0], {'result': 'entered'})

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
        (own_entry / 'phase.cdr').write_bytes(_path_cdr('left', 0.5))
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
            # 12-16 user: no PEER_DRIFT_DEG limit (was None).
            self.assertIsNotNone(d.own_arm_cache(state, 'left', 'chocobar', 'L', center))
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


def _entry(root, key, travel):
    """12-16: a stored path folder <root>/<key> (left or right arm), 0 -> travel rad."""
    import json
    arm = key.split('_', 1)[0]
    folder = root / key
    folder.mkdir(parents=True)
    (folder / 'phase.cdr').write_bytes(_path_cdr(arm, travel))
    zero = {f'{s}_{i}_Joint': 0.0 for s in ('left', 'right') for i in range(1, 7)}
    end = {f'{arm}_{i}_Joint': travel for i in range(1, 7)}
    (folder / 'manifest.json').write_text(json.dumps({'start': zero, 'end': end, 'goal': end}))
    return folder


class ConcurrentEnterTests(unittest.TestCase):
    """12-16 (user "응"): B enter with the other arm's B return running (b_concurrent.json)."""
    def setUp(self):
        import json
        self.tmp = _tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.saved = (d.crc.PREPLACE_CACHE, d.CONCURRENT_FILE, d.crc._preplace_entries,
                      d.crc.named_goals, d.ORIGINAL_ROUTE)
        d.crc.PREPLACE_CACHE = root
        d.CONCURRENT_FILE = root / 'b_concurrent.json'
        self.short = _entry(root, 'left_chocobar/entry_short', 0.5)
        _entry(root, 'left_mnms/entry_detour', 2.0)
        d.CONCURRENT_FILE.write_text(json.dumps({
            'right_return_left_chocobar': {'x_return': 'right_mnms/entry_x', 'x_reversed': True,
                                           'y_entry': 'left_mnms/entry_detour',
                                           'y_go_until': 0.7, 'x_past': 0.6},
            'right_return_left_mnms': None}))
        d.crc._preplace_entries = lambda arm, held: [self.short]
        d.crc.named_goals = lambda coord, name: {'right': {f'right_{i}_Joint': 0.0
                                                           for i in range(1, 7)}}
        d.ORIGINAL_ROUTE = lambda *a, **k: None
        self.state = {f'{s}_{i}_Joint': 0.0 for s in ('left', 'right') for i in range(1, 7)}
        d.b_return_flag('right').touch()
        d.SPLIT.clear()

    def tearDown(self):
        (d.crc.PREPLACE_CACHE, d.CONCURRENT_FILE, d.crc._preplace_entries,
         d.crc.named_goals, d.ORIGINAL_ROUTE) = self.saved
        for f in (d.b_return_flag('right'), d.b_return_plan('right'), d.b_entry_record('left')):
            f.unlink(missing_ok=True)
        d.SPLIT.clear()
        self.tmp.cleanup()

    def _coord(self, on_spin=None):
        coord = types.SimpleNamespace(stop=False, spins=0)

        def spin():
            coord.spins += 1
            if on_spin:
                on_spin(coord.spins)
        coord.spin = spin
        coord.state = lambda: dict(self.state)
        return coord

    def _route(self, coord, held='chocobar'):
        return d.dual_preplace_route(coord, dict(self.state), 'left', held,
                                     from_center=True, cache_only=True)

    def test_table_path_then_waits_for_return_end(self):
        d._write_return_plan('right', 'right_return_left_chocobar', 0.0)
        coord = self._coord(on_spin=lambda n: n == 3 and d.b_return_flag('right').unlink())
        phases = self._route(coord)
        self.assertEqual(d.b_entry_record('left').read_text(), 'left_mnms/entry_detour')
        self.assertEqual(coord.spins, 0)                 # goes at once
        go, wait = d.SPLIT['left']
        self.assertEqual(go, 0.7)
        wait()                                           # until the return has ended
        self.assertEqual(coord.spins, 3)
        self.assertTrue(phases[0]['lane_enter'])

    def test_waits_for_the_return_to_say_its_path(self):
        coord = self._coord(on_spin=lambda n: n == 2 and d._write_return_plan(
            'right', 'right_return_left_chocobar', 0.0))
        self._route(coord)
        self.assertEqual(coord.spins, 2)
        self.assertEqual(d.b_entry_record('left').read_text(), 'left_mnms/entry_detour')

    def test_return_runs_other_path_waits_until_end(self):
        d._write_return_plan('right', '', 0.0)
        coord = self._coord(on_spin=lambda n: n == 4 and d.b_return_flag('right').unlink())
        phases = self._route(coord)
        self.assertEqual(coord.spins, 4)
        self.assertNotIn('left', d.SPLIT)
        self.assertEqual(d.b_entry_record('left').read_text(), 'left_chocobar/entry_short')
        self.assertIsNotNone(phases)

    def test_no_table_row_waits_until_end(self):
        d._write_return_plan('right', 'right_return_left_mnms', 0.0)
        coord = self._coord(on_spin=lambda n: n == 2 and d.b_return_flag('right').unlink())
        self._route(coord, held='mnms')
        self.assertEqual(coord.spins, 2)
        self.assertNotIn('left', d.SPLIT)

    def test_no_return_running_shortest(self):
        d.b_return_flag('right').unlink()
        coord = self._coord()
        self._route(coord)
        self.assertEqual(coord.spins, 0)
        self.assertEqual(d.b_entry_record('left').read_text(), 'left_chocobar/entry_short')


class ConcurrentReturnTests(unittest.TestCase):
    """12-16 (user "응"): B return with the other arm holding an object."""
    def setUp(self):
        import json
        self.tmp = _tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.saved = (d.crc.PREPLACE_CACHE, d.CONCURRENT_FILE, d.crc.held_object.held_type)
        d.crc.PREPLACE_CACHE = root
        d.CONCURRENT_FILE = root / 'b_concurrent.json'
        _entry(root, 'right_mnms/entry_x', 0.5)
        d.CONCURRENT_FILE.write_text(json.dumps({
            'right_return_left_chocobar': {'x_return': 'right_mnms/entry_x', 'x_reversed': True,
                                           'y_entry': 'left_mnms/entry_detour',
                                           'y_go_until': 0.7, 'x_past': 0.6}}))
        self.held = None
        d.crc.held_object.held_type = lambda node, wait, arm: self.held
        d.SPLIT.clear()

    def tearDown(self):
        (d.crc.PREPLACE_CACHE, d.CONCURRENT_FILE, d.crc.held_object.held_type) = self.saved
        d.b_return_plan('right').unlink(missing_ok=True)
        d.SPLIT.clear()
        self.tmp.cleanup()

    def _coord(self, value=0.5):
        return types.SimpleNamespace(node=None, wait=lambda f, t: None,
                                     state=lambda: {f'right_{i}_Joint': value for i in range(1, 7)})

    def test_peer_holds_uses_table_path_and_says_so(self):
        self.held = 'chocobar'
        response = d.concurrent_return(self._coord(), 'right')
        self.assertAlmostEqual(response.trajectory.joint_trajectory.points[-1].positions[0], 0.5)
        self.assertEqual(d._read_return_plan('right'),
                         {'plan': 'right_return_left_chocobar', 'past': 0.0, 'stage': ''})
        self.assertNotIn('right', d.SPLIT)              # 12-16 14:44: return not split

    def test_peer_empty_says_no_plan(self):
        self.assertIsNone(d.concurrent_return(self._coord(), 'right'))
        self.assertEqual(d._read_return_plan('right'), {'plan': '', 'past': 0.0, 'stage': ''})
        self.assertNotIn('right', d.SPLIT)

    def test_table_path_far_from_arm_not_used(self):
        self.held = 'chocobar'
        self.assertIsNone(d.concurrent_return(self._coord(0.0), 'right'))
        self.assertEqual(d._read_return_plan('right')['plan'], '')


class AsideTests(unittest.TestCase):
    """12-16 (user "그렇게 고쳐줘"): left return stands aside, right enter goes at once."""
    def setUp(self):
        import json
        self.tmp = _tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.saved = (d.crc.PREPLACE_CACHE, d.CONCURRENT_FILE, d.crc.held_object.held_type,
                      d.crc._preplace_entries, d.crc.named_goals, d.ORIGINAL_ROUTE)
        d.crc.PREPLACE_CACHE = root
        d.CONCURRENT_FILE = root / 'b_concurrent.json'
        _entry(root, 'left_mnms/entry_l', 0.5)
        self.short = _entry(root, 'right_chocobar/entry_short', 0.4)
        _entry(root, 'right_chocobar/entry_r', 0.6)
        d.CONCURRENT_FILE.write_text(json.dumps({'left_return_right_chocobar': {
            'mode': 'aside', 'x_return': 'left_mnms/entry_l', 'x_reversed': True,
            'x_aside': 0.325, 'y_entry': 'right_chocobar/entry_r'}}))
        d.crc.held_object.held_type = lambda node, wait, arm: 'chocobar'
        d.crc._preplace_entries = lambda arm, held: [self.short]
        d.crc.named_goals = lambda coord, name: {'left': {f'left_{i}_Joint': 0.0
                                                          for i in range(1, 7)}}
        d.ORIGINAL_ROUTE = lambda *a, **k: None
        self.state = {f'{s}_{i}_Joint': 0.0 for s in ('left', 'right') for i in range(1, 7)}
        d.SPLIT.clear()

    def tearDown(self):
        (d.crc.PREPLACE_CACHE, d.CONCURRENT_FILE, d.crc.held_object.held_type,
         d.crc._preplace_entries, d.crc.named_goals, d.ORIGINAL_ROUTE) = self.saved
        for arm in ('left', 'right'):
            for f in (d.b_return_flag(arm), d.b_return_plan(arm), d.b_enter_flag(arm),
                      d.b_entry_record(arm)):
                f.unlink(missing_ok=True)
        d.SPLIT.clear()
        self.tmp.cleanup()

    def _coord(self, on_spin=None, value=None):
        coord = types.SimpleNamespace(stop=False, spins=0, node=None)

        def spin():
            coord.spins += 1
            if on_spin:
                on_spin(coord.spins)
        coord.spin = spin
        state = dict(self.state)
        if value is not None:
            state.update({f'left_{i}_Joint': value for i in range(1, 7)})
        coord.state = lambda: dict(state)
        coord.wait = lambda f, t: None
        return coord

    def test_return_stands_aside_until_enter_ends(self):
        coord = self._coord(on_spin=lambda n: n == 3 and d.b_enter_flag('right').unlink(),
                            value=0.5)
        self.assertIsNotNone(d.concurrent_return(coord, 'left'))
        self.assertEqual(d._read_return_plan('left')['stage'], 'part1')
        aside, stand = d.SPLIT['left']
        self.assertEqual(aside, 0.325)
        d.b_enter_flag('right').touch()
        stand()
        self.assertEqual(coord.spins, 3)
        self.assertEqual(d._read_return_plan('left')['stage'], 'rest')

    def test_no_enter_at_aside_goes_on(self):
        coord = self._coord(value=0.5)
        d.concurrent_return(coord, 'left')
        d.SPLIT['left'][1]()
        self.assertEqual(coord.spins, 0)
        self.assertEqual(d._read_return_plan('left')['stage'], 'rest')

    def _route(self, coord):
        return d.dual_preplace_route(coord, dict(self.state), 'right', 'chocobar',
                                     from_center=True, cache_only=True)

    def test_enter_waits_for_aside_then_goes_whole(self):
        d.b_return_flag('left').touch()
        d._write_return_plan('left', 'left_return_right_chocobar', 0.0, 'part1')
        coord = self._coord(on_spin=lambda n: n == 2 and d._write_return_plan(
            'left', 'left_return_right_chocobar', 0.325, 'aside'))
        phases = self._route(coord)
        self.assertEqual(coord.spins, 2)
        self.assertTrue(d.b_enter_flag('right').exists())     # kept until the worker exits
        self.assertEqual(d.b_entry_record('right').read_text(), 'right_chocobar/entry_r')
        self.assertNotIn('right', d.SPLIT)                    # no stop on the way
        self.assertTrue(phases[0]['lane_enter'])

    def test_return_went_on_enter_waits_until_end(self):
        d.b_return_flag('left').touch()
        d._write_return_plan('left', 'left_return_right_chocobar', 0.325, 'rest')
        coord = self._coord(on_spin=lambda n: n == 3 and d.b_return_flag('left').unlink())
        self._route(coord)
        self.assertEqual(coord.spins, 3)
        self.assertFalse(d.b_enter_flag('right').exists())
        self.assertEqual(d.b_entry_record('right').read_text(), 'right_chocobar/entry_short')


class EnterArrivedTests(unittest.TestCase):
    """12-16 user (가): the B enter frees the aside return when it is at pre_place."""
    def test_flag_removed_at_pre_place(self):
        saved = (rclpy.action.ActionClient, d.lc.path_section_return)
        rclpy.action.ActionClient = lambda *a, **k: None
        d.lc.path_section_return = lambda *a, **k: True
        d.b_enter_flag('left').touch()
        try:
            d.dual_execute_phases(_Coord(), [_phase()])
        finally:
            rclpy.action.ActionClient, d.lc.path_section_return = saved
        self.assertFalse(d.b_enter_flag('left').exists())


class SplitTests(unittest.TestCase):
    def test_split_at_share(self):
        from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
        traj = JointTrajectory(joint_names=[f'left_{i}_Joint' for i in range(1, 7)])
        traj.points = [JointTrajectoryPoint(positions=[v] * 6) for v in (0.0, 1.0, 2.0)]
        first, rest = d.split_trajectory(traj, d.lc.arm_joints('left'), 0.75)
        self.assertEqual([p.positions[0] for p in first.points], [0.0, 1.0, 1.5])
        self.assertEqual([p.positions[0] for p in rest.points], [1.5, 2.0])

    def test_sections_in_two_parts_with_call_between(self):
        from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
        traj = JointTrajectory(joint_names=[f'left_{i}_Joint' for i in range(1, 7)])
        traj.points = [JointTrajectoryPoint(positions=[v] * 6) for v in (0.0, 1.0)]
        events = []
        saved = (d.lc.path_sections, d.crc.wait_action)
        d.lc.path_sections = lambda coord, arm, t: [t.points[-1].positions[0]]
        d.crc.wait_action = lambda coord, client, goal, label, **k: events.append(
            goal.trajectory.points[0].positions[0])
        d.lc.single_goal_saved = d.lc.single_goal
        d.SPLIT['left'] = (0.4, lambda: events.append('between'))
        try:
            d.lc.single_goal = lambda arm, v: d.lc.single_goal_saved(
                arm, {n: v for n in d.lc.arm_joints(arm)})
            self.assertTrue(d.dual_path_section_return(None, None, 'left', traj, 'L'))
        finally:
            d.lc.path_sections, d.crc.wait_action = saved
            d.lc.single_goal = d.lc.single_goal_saved
            d.SPLIT.clear()
        self.assertEqual(events, [0.4, 'between', 1.0])


class ViaGoalTests(unittest.TestCase):
    """12-16 멈춤 줄이기 2단계 (S6): several stored-path sections go as one marked goal."""

    def test_via_goal(self):
        names = d.lc.arm_joints('left')
        sections = [{n: 0.1 * k for n in names} for k in (1, 2, 3)]
        goal = d.via_goal('left', {n: 0.0 for n in names}, sections)
        self.assertEqual(goal.trajectory.header.frame_id, d.B_STORED_VIA)
        pts = goal.trajectory.points
        self.assertEqual([round(p.positions[0], 6) for p in pts], [0.0, 0.1, 0.2, 0.3])
        times = [p.time_from_start.sec + p.time_from_start.nanosec / 1e9 for p in pts]
        self.assertEqual(times[0], 0.0)
        for k in range(1, len(pts)):   # 12-17: passes the gate's 0.08 rad/s check
            step = max(abs(a-b) for a, b in zip(pts[k].positions, pts[k-1].positions))
            self.assertLess(step / (times[k] - times[k-1]), 0.08)
