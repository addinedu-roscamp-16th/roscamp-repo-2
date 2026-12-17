"""12-17 user: self-recovery turns auto-execute on for both arms; abort clears the other arm."""
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import sam_multi_dual_a as d  # noqa: E402


class _App(d.DualAApp):
    pass


def make():
    app = object.__new__(_App)
    app._lanes = {'left': {'active_arm': 'left', 'motion_stage': 'PLAN',
                           'motion_child': object(), 'auto_execute_pending': False},
                  'right': {'active_arm': 'right', 'auto_execute_pending': True}}
    app._lane = 'right'
    app.operator_paused = True
    app.self_recovery = {'n': 1}
    app.queue_auto_started = True
    app._returns_running = lambda: False
    return app


class RecoveryTests(unittest.TestCase):
    def test_u_turns_auto_execute_on_for_the_other_arm(self):
        app = make()

        def base_u(self):
            self.self_recovery = None
            self.operator_paused = False
        with unittest.mock.patch.object(d.LaneApp, '_poll_self_recovery', base_u):
            app._poll_self_recovery()
        self.assertTrue(app._lanes['left']['auto_execute_pending'])

    def test_no_u_run_changes_nothing(self):
        app = make()
        with unittest.mock.patch.object(d.LaneApp, '_poll_self_recovery', lambda self: None):
            app._poll_self_recovery()
        self.assertFalse(app._lanes['left']['auto_execute_pending'])


class AbortTests(unittest.TestCase):
    def test_returned_abort_clears_the_other_arm(self):
        app = make()
        app._lanes['left']['motion_child'] = None
        app._lanes['left']['execute_phase'] = 'fine'
        app.dual = {'ready': set()}
        with unittest.mock.patch.object(d.LaneApp, '_finish_operator_abort', lambda self, r: None):
            app._finish_operator_abort(True)
        self.assertEqual(app._lanes['left'], {})
        self.assertIn('active_arm', app._lanes['right'])
        self.assertIsNone(app.dual)

    def test_failed_return_or_running_worker_kept(self):
        app = make()
        app.dual = None
        with unittest.mock.patch.object(d.LaneApp, '_finish_operator_abort', lambda self, r: None):
            app._finish_operator_abort(False)
        self.assertIn('active_arm', app._lanes['left'])
        child = unittest.mock.Mock()
        child.poll.return_value = None
        app._lanes['left']['motion_child'] = child
        with unittest.mock.patch.object(d.LaneApp, '_finish_operator_abort', lambda self, r: None):
            app._finish_operator_abort(True)
        self.assertIn('active_arm', app._lanes['left'])


if __name__ == '__main__':
    unittest.main()
