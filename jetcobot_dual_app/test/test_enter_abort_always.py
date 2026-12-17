"""12-17 user: Enter always resets (pause first, wait for workers by itself, always clear the gate)."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import sam_multi_real as real  # noqa: E402


def make(paused=True, running=False):
    app = object.__new__(real.MultiApp)
    app.operator_paused = paused
    app.abort_returning = False
    app.abort_pending = False
    app.motion_child = object() if running else None
    app.place_child = None
    app.bg = None
    app.fleet_gate_latched = False
    app.pause_motion = mock.Mock(side_effect=lambda *a, **k: setattr(app, 'operator_paused', True))
    app._abort_reset_gate = mock.Mock(return_value=True)
    app.start_miss_return = mock.Mock(side_effect=lambda: setattr(app, 'motion_child', object()))
    return app


class EnterAbortTests(unittest.TestCase):
    def test_not_paused_pauses_then_aborts(self):
        app = make(paused=False)
        app.operator_abort()
        app.pause_motion.assert_called_once()
        app._abort_reset_gate.assert_called_once()      # even though not marked latched
        app.start_miss_return.assert_called_once()
        self.assertTrue(app.abort_returning)

    def test_running_worker_waits_then_returns_by_itself(self):
        app = make(running=True)
        app.operator_abort()
        self.assertTrue(app.abort_pending)
        app.start_miss_return.assert_not_called()
        app._poll_abort_pending()                     # still running -> nothing
        app.start_miss_return.assert_not_called()
        app.motion_child = None
        app._poll_abort_pending()
        app.start_miss_return.assert_called_once()
        self.assertFalse(app.abort_pending)


if __name__ == '__main__':
    unittest.main()
