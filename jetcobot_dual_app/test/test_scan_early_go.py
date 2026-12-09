"""12-07: the prestarted next scan move goes right after the freeze, before recognition."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import sam_multi_scan as s  # noqa: E402


def _app(folder, go_exists=True):
    app = object.__new__(s.ScanApp)
    go = folder / '.scan_go_left'
    app.scan = {'objects': {}, 'overlays': {}, 'failed': {}, 'moving_to': 'left',
                'folder': folder, 'steps': ['right']}
    if go_exists:
        app.scan['go'] = go
    app.capture_time_unix = 0.0
    app.events = []
    app._fresh_frames = lambda: True
    app._freeze = lambda: True
    app._scan_show = lambda zone: None
    app._scan_move = lambda target, hold=False: app.events.append(('move', target))
    app._scan_spawn_next = lambda: app.events.append(('spawn',))

    def detect():
        app.events.append(('detect', go.exists()))
        return True
    app._yolo_detect = detect
    app._perceive = lambda zone: ([{'id': 'a'}], None)
    return app, go


class EarlyGoTests(unittest.TestCase):
    def test_go_before_recognition_and_no_second_move(self):
        with tempfile.TemporaryDirectory() as d:
            app, go = _app(Path(d))
            app._scan_capture('center', fresh=False)
            # go written and the next worker started before detection
            self.assertEqual(app.events, [('spawn',), ('detect', True)])
            self.assertNotIn('go', app.scan)
            self.assertNotIn('released', app.scan)
            self.assertEqual(app.scan['objects']['center'], [{'id': 'a'}])

    def test_freeze_failure_goes_after_as_before(self):
        with tempfile.TemporaryDirectory() as d:
            app, go = _app(Path(d))
            app._fresh_frames = lambda: False
            app._scan_capture('left')
            self.assertTrue(go.exists())
            self.assertIn('left', app.scan['failed'])
            self.assertEqual(app.events, [])

    def test_no_prestart_moves_after_recognition(self):
        with tempfile.TemporaryDirectory() as d:
            app, go = _app(Path(d), go_exists=False)
            app._scan_capture('left')
            self.assertEqual(app.events, [('detect', False), ('move', 'right')])


class _Child:
    def __init__(self, code=None):
        self.code, self.pid = code, 4242

    def poll(self):
        return self.code

    @property
    def returncode(self):
        return self.code


class IdleWorkerTests(unittest.TestCase):
    """12-07 (가'): a see_left worker started while idle is used by the next scan."""
    def _idle_app(self, folder):
        import types
        app = object.__new__(s.ScanApp)
        app.scan = None
        app.idle_scan, app.idle_scan_spent = None, False
        app.yolo = object()
        app.args = types.SimpleNamespace(enable_execute=True, out_dir=folder,
                                         motion_python='python3')
        app.queue_started = app.operator_paused = False
        app.held_jobs = []
        app.motion_child = app.place_child = None
        app.work = types.SimpleNamespace(arms={'left': 'idle', 'right': 'idle'})
        return app

    def test_starts_when_idle_and_is_adopted(self):
        with tempfile.TemporaryDirectory() as d:
            app = self._idle_app(Path(d))
            launched = []
            old = s.subprocess.Popen
            s.subprocess.Popen = lambda cmd, **k: (launched.append(cmd), _Child())[1]
            try:
                app._idle_scan_tick()
                app._idle_scan_tick()            # still running: no second worker
            finally:
                s.subprocess.Popen = old
            self.assertEqual(len(launched), 1)
            self.assertIn('see_left', launched[0])
            go = app.idle_scan['go']
            app.scan = {'steps': ['left', 'right'], 'moving_to': None}
            self.assertTrue(app._adopt_idle_scan())
            self.assertEqual((app.scan['steps'], app.scan['moving_to'], app.scan['go']),
                             (['right'], 'left', go))
            self.assertEqual(app.motion_stage, s.SCAN_STAGE)
            self.assertIsNone(app.idle_scan)
            app.motion_log_writer.close()
            app.motion_log_reader.close()

    def test_not_started_while_busy(self):
        with tempfile.TemporaryDirectory() as d:
            app = self._idle_app(Path(d))
            app.work.arms['right'] = 'placing'
            app._idle_scan_tick()
            self.assertIsNone(app.idle_scan)

    def test_early_exit_not_restarted(self):
        with tempfile.TemporaryDirectory() as d:
            app = self._idle_app(Path(d))
            path = Path(d) / 'x.log'
            app.idle_scan = {'child': _Child(1), 'go': Path(d) / '.go', 'path': path,
                             'log': path.open('w'), 'started': s.time.monotonic()}
            app._idle_scan_tick()
            self.assertTrue(app.idle_scan_spent)
            app._idle_scan_tick()
            self.assertIsNone(app.idle_scan)


class NextWorkerTests(unittest.TestCase):
    """12-07 (2번): the next move's worker starts when this move is released."""
    def _app(self, folder, steps, moving_to):
        import types
        app = object.__new__(s.ScanApp)
        app.scan = {'folder': folder, 'steps': list(steps), 'moving_to': moving_to}
        app.args = types.SimpleNamespace(motion_python='python3', stereo_fixed_see_center=False)
        app.motion_child = None
        return app

    def _spawn(self, app):
        launched = []
        old = s.subprocess.Popen
        s.subprocess.Popen = lambda cmd, **k: (launched.append(cmd), _Child())[1]
        try:
            app._scan_spawn_next()
        finally:
            s.subprocess.Popen = old
        return launched

    def test_left_move_spawns_right_then_adopts(self):
        with tempfile.TemporaryDirectory() as d:
            app = self._app(Path(d), ['right'], 'left')
            launched = self._spawn(app)
            self.assertIn('see_right', launched[0])
            self.assertEqual(app.scan['steps'], ['right'])      # not taken before arrival
            self.assertTrue(app._adopt_scan_next())
            self.assertEqual((app.scan['steps'], app.scan['moving_to']), ([], 'right'))
            self.assertEqual(app.scan['go'], Path(d) / '.scan_go_right')
            self.assertFalse(app.scan['go'].exists())          # waits for the capture
            app.motion_log_writer.close()
            app.motion_log_reader.close()

    def test_right_move_spawns_center_return(self):
        with tempfile.TemporaryDirectory() as d:
            app = self._app(Path(d), [], 'right')
            launched = self._spawn(app)
            self.assertTrue(any('trial_see_center.py' in str(x) for x in launched[0]))

    def test_center_return_spawns_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            app = self._app(Path(d), [], 'center')
            self.assertEqual(self._spawn(app), [])

    def test_early_exit_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            app = self._app(Path(d), ['right'], 'left')
            path = Path(d) / 'x.log'
            app.scan['next'] = {'target': 'right', 'child': _Child(1), 'go': Path(d) / '.g',
                                'path': path, 'log': path.open('w')}
            self.assertFalse(app._adopt_scan_next())
            self.assertEqual(app.scan['steps'], ['right'])
            self.assertNotIn('next', app.scan)


if __name__ == '__main__':
    unittest.main()
