"""12-18 user (가): a first A approach goal refused by the gate because the other arm's
path blocks it (no Pi goal sent) is handled like a plan failure; other failures are not."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import sam_multi_dual_a as d  # noqa: E402  (loads sam_multi_real as d.base)

real = d.base

BLOCKED = ('DUAL AUTO ERROR RuntimeError: right failed: status=6, error=-4, detail=right joint '
           'goal collides with the other arm path; no Pi goal sent')


def make(folder):
    app = object.__new__(real.MultiApp if hasattr(real, 'MultiApp') else d.DualAApp)
    app.preview_file = Path(folder) / 'preview.json'
    return app


def write(folder, name, lines, age=0.0):
    path = Path(folder) / name
    path.write_text('\n'.join(lines) + '\n')
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))


class ApproachPeerBlockedTests(unittest.TestCase):
    def test_first_goal_refused_is_blocked(self):       # 16:47 moveit_approach.log
        with tempfile.TemporaryDirectory() as folder:
            write(folder, 'moveit_plan.log', ['SELECTED RIGHT: PLAN ONLY.'], age=5)
            write(folder, 'moveit_approach.log',
                  ['EXECUTE SAVED: RIGHT arm; peer=hold', 'EXECUTE 1/1 right direct joint goal', BLOCKED])
            self.assertTrue(make(folder)._approach_blocked_before_motion())

    def test_later_goal_refused_is_not(self):           # an earlier goal may have moved
        with tempfile.TemporaryDirectory() as folder:
            write(folder, 'moveit_approach.log',
                  ['EXECUTE 1/2 right direct joint goal', 'EXECUTE 2/2 right direct joint goal', BLOCKED])
            self.assertFalse(make(folder)._approach_blocked_before_motion())

    def test_other_error_is_not(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, 'moveit_approach.log',
                  ['EXECUTE 1/1 right direct joint goal', 'DUAL AUTO ERROR RuntimeError: right Pi route failed'])
            self.assertFalse(make(folder)._approach_blocked_before_motion())

    def test_newest_log_not_approach_is_not(self):      # grasp failed after the approach
        with tempfile.TemporaryDirectory() as folder:
            write(folder, 'moveit_approach.log', ['EXECUTE 1/1 right direct joint goal', BLOCKED], age=5)
            write(folder, 'moveit_grasp.log', ['DUAL AUTO ERROR RuntimeError: grasp failed'])
            self.assertFalse(make(folder)._approach_blocked_before_motion())


if __name__ == '__main__':
    unittest.main()
