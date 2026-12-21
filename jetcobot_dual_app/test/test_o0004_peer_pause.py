"""12-21 O-20261219-0004: right never released its pick slot at its B entry (lane on the right),
so the left B return failure paused the right too (base pause_motion: pick_owner) and the
automatic U resumed only the left -> right PAUSED, no fleet result.
Real app code (_finish_custom, _poll_returns, pause_motion, _poll_self_recovery, recover_work,
_fleet_check_goal_end); only workers, robot stop and the fleet send are fakes."""
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

TEST = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST.parent / 'scripts' / 'multi_pick'))
sys.path.insert(0, str(TEST.parent / 'scripts'))
import sam_multi_dual_a as d  # noqa: E402

base = d.base


class _Log:
    def read(self):
        return ''

    def close(self):
        pass


class _Child:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code


class _Fleet:
    def __init__(self):
        self.finished = []

    def finish_fill(self, *a, **kw):
        self.finished.append((a, kw))

    def estop_blocked(self):
        return False


class _App(d.DualAApp):
    pass


def make(lane):
    app = object.__new__(_App)
    app._lanes, app._lane = {'left': {}, 'right': {}}, lane
    app.work = base.WorkState()
    app.args = types.SimpleNamespace(arm=lane, group=f'arm_{lane}', auto_fine=True,
                                     above_mm=40.0)
    for name, value in dict(
            queue=[], queue_started=True, queue_total=2, held_jobs=[], place_child=None,
            place_stage=None, bg=None, operator_paused=False, recovery=None,
            self_recovery=None, self_recovery_used={}, dual=None, fleet=_Fleet(),
            fleet_gate_latched=False, fleet_last_error='', fleet_placed=2,
            fleet_spares=[], auto_reset_pending=False, status='', pending=False,
            return_settling=None, bg_waiting=False, bg_pending_arm=None,
            fine_stop_pending=None, auto_grasp_cancelled=False, queue_auto_started=True,
            manual_restart=False, auto_fine_paused=False, auto_fine_reason=None).items():
        setattr(app, name, value)
    for arm in ('left', 'right'):
        app._lanes[arm].update(motion_child=None, motion_stage=None, active_arm=None,
                               active_object=None, auto_execute_pending=False,
                               exec_retry=None, execute_phase=None)
    app.fleet_goal = {'order_id': 'O-TEST', 'goal': object(), 'captured': True, 'error': False,
                      'canceled': False, 'placed_start': 0, 'need_by': {'mentos': 2},
                      'found_by': {'mentos': 2}, 'requested_by': {'mentos': 2},
                      'placed_by': {'mentos': 2}, 'dropped_by': {}}
    return app


class O0004Tests(unittest.TestCase):
    def run_flow(self, lane, owners=()):
        app = make(lane)
        app.work.owners.update(owners)
        # 12-19 15:28 log 429 -> 473: right back (idle), left B return running, basket free
        app.work.arms.update(left='placing', right='idle')
        job = {'arm': 'left', 'stage': 'STAGE2_RETURN'}
        child = _Child()
        app._return_runs()['left'] = {'job': job, 'child': child, 'reader': _Log(),
                                      'writer': _Log(), 'start': None, 'released': True}
        patches = [
            mock.patch.object(_App, '_a_idle_stop', lambda self, why: None),
            mock.patch.object(_App, '_fleet_worker_error', lambda self: ''),
            mock.patch.object(_App, '_fleet_write_snapshot', lambda self: None),
            mock.patch.object(_App, '_fleet_kinds', lambda self, g, by: dict(by)),
            mock.patch.object(_App, '_fleet_held_classes', lambda self: []),
            mock.patch.object(_App, '_estop_refuse', lambda self, *a, **k: False),
            mock.patch.object(_App, '_record_stationary_plan_wait', lambda self: None),
            mock.patch.object(_App, 'pause_auto_fine',
                              lambda self, r: setattr(self, 'auto_fine_paused', True)),
            mock.patch.object(d.LaneApp, 'stop_motion', lambda self: None),
            mock.patch.object(d, 'b_return_flag', lambda arm: Path('/nonexistent/x')),
            mock.patch.object(d, 'b_return_plan', lambda arm: Path('/nonexistent/y')),
        ]
        new_child = _Child()

        def cont(job, stage, released=False):
            app._return_runs()['left'] = {'job': job, 'child': new_child, 'reader': _Log(),
                                          'writer': _Log(), 'start': None, 'released': True}
        for p in patches:
            p.start()
        self.addCleanup(mock.patch.stopall)
        app._continue_place = cont

        child.code = 1
        app._poll_returns()                     # R1 RETURN FAILED -> pause_motion
        if app.self_recovery:
            app.self_recovery['at'] = 0
        app._poll_self_recovery()               # automatic U
        new_child.code = 0
        app._poll_returns()                     # R1 RETURN DONE, ALL DONE
        app._fleet_check_goal_end()
        return app

    def test_return_fail_u_then_fleet_result(self):
        for lane in ('left', 'right'):
            app = self.run_flow(lane)
            self.assertEqual(dict(app.work.arms), {'left': 'idle', 'right': 'idle'})
            self.assertEqual(len(app.fleet.finished), 1, lane)
            self.assertIsNone(app.fleet_goal)

    def test_stale_right_slot_blocks_result(self):
        # what happened on 12-19 (no 'PICK RELEASED by RIGHT' in ~/benter_1528.log)
        app = self.run_flow('left', owners={'right'})
        self.assertEqual(app.work.arms['right'], 'paused')
        self.assertEqual(app.fleet.finished, [])

    def b_enter_done(self, lane, owners):
        app = make(lane)
        app.work.owners.update(owners)
        app.held_jobs[:] = [{'arm': 'right', 'stage': 'STAGE2_ENTER'}]
        child = types.SimpleNamespace(returncode=0)
        flags = []
        with mock.patch.object(d.MULTI, 'concurrent_pick_place', True), \
                mock.patch.object(d.LaneApp, '_finish_custom', lambda self, c, s: None), \
                mock.patch.object(d, 'b_enter_flag',
                                  lambda side: flags.append(side) or Path('/nonexistent/z')):
            app._finish_custom(child, 'STAGE2_ENTER')
        self.assertEqual(flags, ['left', 'right'])     # 12-16 B enter flags still cleared
        return app.work.owners

    def test_b_enter_done_releases_while_other_arm_in_a(self):
        # O-0004: lane on the left (left in A) when the right B enter ended -> was kept
        self.assertEqual(self.b_enter_done('left', {'left', 'right'}), {'left'})

    def test_b_enter_done_releases_on_own_lane(self):
        self.assertEqual(self.b_enter_done('right', {'right'}), set())

    def test_one_finish_custom_in_dual_app(self):
        # 12-16 a second definition shadowed the 12-10 release; keep a single one
        import inspect
        source = inspect.getsource(d.DualAApp)
        self.assertEqual(source.count('def _finish_custom('), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
