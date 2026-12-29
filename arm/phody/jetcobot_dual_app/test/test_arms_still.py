"""12-17 arm stillness from recent samples (docs/설계안_팔정지확인_줄이기_2026-12-17.md)."""
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import sam_multi_dual_a as d  # noqa: E402


class _Live:
    def __init__(self, history):
        self.history = history

    def poll(self):
        pass


def rows(arm, values_deg, *, ages=(1.0, 0.5, 0.0), stamps=(1.0, 1.5, 2.0)):
    now = time.monotonic()
    import math
    return [(now - age, stamp, {f'{arm}_{i}_Joint': math.radians(v) for i in range(1, 7)})
            for age, stamp, v in zip(ages, stamps, values_deg)]


def make(history):
    app = object.__new__(d.DualAApp)
    app._lanes, app._lane = {'left': {}, 'right': {}}, 'left'
    app.live_poses = _Live(history)
    return app


class RecentStillTests(unittest.TestCase):
    def test_still_samples_pass_at_once(self):
        app = make({'left': rows('left', [10, 10.1, 10.2])})
        with unittest.mock.patch.object(d.LaneApp, '_wait_arms_still') as wait:
            self.assertTrue(app._wait_arms_still(side='left'))
        wait.assert_not_called()

    def test_both_arms_need_both_still(self):
        app = make({'left': rows('left', [10, 10, 10]), 'right': rows('right', [5, 6, 7])})
        self.assertTrue(app._recent_still('left'))
        self.assertFalse(app._recent_still(None))

    def test_not_still_cases_wait_as_before(self):
        cases = {
            'moving': rows('left', [10, 10.5, 11]),
            'old': rows('left', [10, 10, 10], ages=(2.0, 1.6, 0.1)),
            'same message': rows('left', [10, 10, 10], stamps=(1.0, 1.0, 2.0)),
            'too few': rows('left', [10, 10, 10])[:2],
            'too short': rows('left', [10, 10, 10], ages=(0.3, 0.2, 0.0)),
        }
        for name, history in cases.items():
            with self.subTest(name):
                app = make({'left': history})
                with unittest.mock.patch.object(d.LaneApp, '_wait_arms_still',
                                                return_value='waited') as wait:
                    self.assertEqual(app._wait_arms_still(side='left'), 'waited')
                wait.assert_called_once()

    def test_require_new_samples_waits_as_before(self):
        app = make({'left': rows('left', [10, 10, 10])})
        with unittest.mock.patch.object(d.LaneApp, '_wait_arms_still',
                                        return_value='waited') as wait:
            self.assertEqual(app._wait_arms_still(require_new_samples=True, side='left'), 'waited')
        wait.assert_called_once()


class HistoryTests(unittest.TestCase):
    def test_live_poses_keeps_last_six(self):
        live = object.__new__(d.sam.LivePoses)
        live.samples, live.history = {}, {}
        msg = type('M', (), {})()
        msg.name = [f'{i}_Joint' for i in range(1, 7)]
        for k in range(8):
            msg.position = [0.1 * k] * 6
            msg.header = type('H', (), {'stamp': type('S', (), {'sec': k, 'nanosec': 0})()})()
            live.receive('left', msg)
        self.assertEqual(len(live.history['left']), 6)
        self.assertEqual(live.history['left'][-1], live.samples['left'])
        self.assertEqual(live.history['left'][0][1], 2.0)


if __name__ == '__main__':
    unittest.main()
