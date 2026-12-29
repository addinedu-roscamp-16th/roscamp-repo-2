"""12-17 A plan/execute workers started early (docs/설계안_A_일꾼_미리띄우기_2026-12-17.md)."""
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import sam_multi_dual_a as d  # noqa: E402


class _Child:
    def __init__(self, code=None, pid=4321):
        self.code, self.pid, self.returncode = code, pid, code

    def poll(self):
        return self.code


class _Log:
    closed = False

    def close(self):
        self.closed = True


def make(folder):
    app = object.__new__(d.DualAApp)
    app.queue = []
    app._lanes, app._lane = {'left': {'execute_phase': 'approach'},
                             'right': {'execute_phase': 'approach'}}, 'left'
    return app


def cmd(execute=False):
    return ['python3', '/x/moveit_pick/move_dual_sam_yaw_real_lane.py', '--target-file', '/t.json',
            '--joint-goal', *(['--execute-saved-plan'] if execute else [])]


class SpawnTests(unittest.TestCase):
    def test_idle_worker_gets_the_command_and_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            app = make(folder)
            child, log = _Child(), _Log()
            go = folder / '.a_idle_go_left_exec'
            app._a_idle()['left', 'exec'] = {'child': child, 'log': log, 'go': go,
                                              'path': folder / 'a.log'}
            with unittest.mock.patch.object(d.LaneApp, '_spawn_motion_worker') as spawn:
                got = app._spawn_motion_worker(cmd(execute=True), folder / 'moveit_approach.log')
            self.assertIs(got, child)
            spawn.assert_not_called()
            self.assertEqual(json.loads(go.read_text()),
                             {'argv': cmd(execute=True)[2:], 'log': str(folder / 'moveit_approach.log')})
            self.assertTrue(log.closed)
            self.assertNotIn(('left', 'exec'), app._a_idle())

    def test_plan_uses_the_plan_worker_of_the_current_arm(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            app = make(folder)
            app._lane = 'right'
            plan = {'child': _Child(), 'log': _Log(), 'go': folder / 'g', 'path': folder / 'a.log'}
            other = {'child': _Child(), 'log': _Log(), 'go': folder / 'h', 'path': folder / 'b.log'}
            app._a_idle().update({('right', 'plan'): plan, ('left', 'plan'): other})
            with unittest.mock.patch.object(d.LaneApp, '_spawn_motion_worker') as spawn:
                self.assertIs(app._spawn_motion_worker(cmd(), folder / 'moveit_plan.log'),
                              plan['child'])
            spawn.assert_not_called()
            self.assertIn(('left', 'plan'), app._a_idle())

    def test_no_or_dead_worker_starts_as_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            app = make(folder)
            with unittest.mock.patch.object(d.LaneApp, '_spawn_motion_worker',
                                            return_value='new') as spawn:
                self.assertEqual(app._spawn_motion_worker(cmd(), folder / 'p.log'), 'new')
                dead = {'child': _Child(code=1), 'log': _Log(), 'go': folder / 'g',
                        'path': folder / 'a.log'}
                app._a_idle()['left', 'plan'] = dead
                self.assertEqual(app._spawn_motion_worker(cmd(), folder / 'p.log'), 'new')
            self.assertEqual(spawn.call_count, 2)
            self.assertFalse((folder / 'g').exists())
            self.assertTrue(dead['log'].closed)

    def test_other_scripts_and_phases_are_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            app = make(folder)
            entry = {'child': _Child(), 'log': _Log(), 'go': folder / 'g', 'path': folder / 'a.log'}
            app._a_idle()['left', 'plan'] = entry
            other = ['python3', '/x/move_right_sam_yaw.py', '--target-file', '/t.json']
            with unittest.mock.patch.object(d.LaneApp, '_spawn_motion_worker',
                                            return_value='new'):
                self.assertEqual(app._spawn_motion_worker(other, folder / 'p.log'), 'new')
                app._lanes['left']['execute_phase'] = 'grasp'
                self.assertEqual(app._spawn_motion_worker(cmd(), folder / 'p.log'), 'new')
            self.assertIn(('left', 'plan'), app._a_idle())


class RefillTests(unittest.TestCase):
    def test_used_worker_is_replaced_while_items_remain(self):
        # 12-17 user: every A gets a prestarted worker, not only the scan's first.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for queue, refills in (([{'id': 'o'}], 1), ([], 0)):
                app = make(folder)
                app.queue = queue
                app._a_idle_folder = folder
                entry = {'child': _Child(), 'log': _Log(), 'go': folder / 'g', 'path': folder / 'a.log'}
                app._a_idle()['left', 'exec'] = entry
                with unittest.mock.patch.object(d.DualAApp, '_a_idle_spawn',
                                                return_value=_Child()) as spawn:
                    self.assertIs(app._spawn_motion_worker(cmd(execute=True), folder / 'e.log'),
                                  entry['child'])
                self.assertEqual(spawn.call_count, refills)
                if refills:
                    spawn.assert_called_with('left', 'exec')


class StartTests(unittest.TestCase):
    def test_four_workers_once_per_scan_at_the_center_return(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            app = make(folder)
            app.scan = {'folder': folder, 'moving_to': 'right'}
            app.args = type('A', (), {'motion_python': 'python3'})()
            app._estop_refuse = lambda *a, **k: False
            started = []

            warm = []

            def popen(argv, **kw):
                if '--warmup' in argv:          # 12-17 fine worker server warm-up
                    warm.append(argv[argv.index('--arm') + 1])
                    self.assertEqual(argv[1], str(d.FINE_WORKER))
                    return _Child()
                started.append((argv, kw['env']['JETCOBOT_COORD_NODE']))
                return _Child(pid=len(started))

            with unittest.mock.patch.object(d.subprocess, 'Popen', side_effect=popen):
                app._a_idle_maybe_start()
                self.assertEqual(started, [])
                app.scan['moving_to'] = 'center'
                app._a_idle_maybe_start()
                app._a_idle_maybe_start()
            self.assertEqual([name for _, name in started],
                             ['dual_arm_coordinator_left_idleplan1', 'dual_arm_coordinator_left_idleexec2',
                              'dual_arm_coordinator_right_idleplan3', 'dual_arm_coordinator_right_idleexec4'])
            self.assertEqual(started[0][0][1], str(d.A_IDLE_SCRIPT))
            self.assertEqual(warm, ['left', 'right'])          # once, with the four workers
            self.assertTrue(d.FINE_WORKER.is_file())
            self.assertTrue(d.A_IDLE_SCRIPT.is_file())
            self.assertEqual(len(app._a_idle()), 4)
            for entry in app._a_idle().values():
                entry['log'].close()

    def test_stop_ends_unused_workers(self):
        app = make(None)
        child = _Child()
        entry = {'child': child, 'log': _Log(), 'go': None, 'path': None}
        app._a_idle()['right', 'exec'] = entry
        child.wait = lambda timeout: 0
        with unittest.mock.patch.object(d.os, 'killpg') as kill:
            app._a_idle_stop('test')
        kill.assert_called_once()
        self.assertEqual(app._a_idle(), {})
        self.assertTrue(entry['log'].closed)


if __name__ == '__main__':
    unittest.main()
