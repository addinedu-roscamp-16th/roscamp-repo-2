"""12-05 dual A steps 2 / 3a: per-arm A state, two pick slots, pair queue (sam_multi_dual_a.py)."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import sam_multi_dual_a as d  # noqa: E402


class _Work:
    pick_owner = None


class _Child:
    def __init__(self, running):
        self.running = running

    def poll(self):
        return None if self.running else 0


class _Base:
    """Stands in for LaneApp: records which lane each start ran on."""
    exec_retry = None

    def __init__(self, args):
        self.args = args
        self.work = _Work()
        self.queue = []
        self.bg = None
        self.started_on = []
        self.motion_child = None
        self.preview_file = 'initial'

    def start_next_object(self):
        self.started_on.append(self._lane)
        self.args.arm = self.queue[0]['assigned_arm']
        self.active_arm = self.queue[0]['assigned_arm']

    def _adopt_background(self):
        self.started_on.append(self._lane)


class _App(d._LaneState, _Base):
    pass


def make():
    d.MULTI.first_arm = 'left'
    return _App(types.SimpleNamespace(arm='left', group='arm_left', above_mm=40.0))


class LaneTests(unittest.TestCase):
    def test_initial_values_and_class_default(self):
        app = make()
        self.assertEqual(app._lane, 'left')
        self.assertEqual(app.preview_file, 'initial')
        self.assertIsNone(app.exec_retry)               # base class default
        self.assertIn('preview_file', app._lanes['left'])

    def test_switch_new_bundle_without_workers_then_values_stay_per_arm(self):
        app = make()
        app.motion_child = _Child(running=False)
        app.queue = [{'assigned_arm': 'right'}]
        app.start_next_object()
        self.assertEqual((app._lane, app.started_on), ('right', ['right']))
        self.assertEqual(app.preview_file, 'initial')    # first switch: from the current one
        self.assertIsNone(app._lanes['right']['motion_child'])   # 3a: not the other's worker
        app.preview_file = 'right object'
        app.queue = [{'assigned_arm': 'left'}]
        app.start_next_object()
        self.assertEqual(app.preview_file, 'initial')    # 3a: no copy on later switches
        app._lane = 'right'
        self.assertEqual(app.preview_file, 'right object')
        self.assertEqual((app.args.arm, app.active_arm), ('right', 'right'))
        app._lane = 'left'
        self.assertEqual((app.args.arm, app.active_arm), ('left', 'left'))

    def test_shared_args_stay_shared(self):
        app = make()
        app.args.above_mm = 55.0
        app.queue = [{'assigned_arm': 'right'}]
        app.start_next_object()
        self.assertEqual(app.args.above_mm, 55.0)
        self.assertEqual(app.args.group, 'arm_left')    # lane field falls back to the shared value

    def test_no_switch_while_other_arm_owns_pick(self):
        app = make()
        app.work.pick_owner = 'left'   # _Work: plain attribute
        app.queue = [{'assigned_arm': 'right'}]
        app.start_next_object()
        self.assertEqual(app.started_on, ['left'])

    def test_no_switch_while_worker_runs(self):
        app = make()
        app.motion_child = _Child(running=True)
        app.queue = [{'assigned_arm': 'right'}]
        app.start_next_object()
        self.assertEqual(app._lane, 'left')
        app.motion_child = _Child(running=False)
        app.start_next_object()
        self.assertEqual(app._lane, 'right')

    def test_background_adopt_switches(self):
        app = make()
        app.bg = {'arm': 'right'}
        app._adopt_background()
        self.assertEqual(app.started_on, ['right'])

    def test_real_app_class_defaults(self):
        app = object.__new__(d.DualAApp)
        app._lanes, app._lane = {'left': {}, 'right': {}}, 'left'
        self.assertIsNone(app.exec_retry)        # MultiApp class attribute
        self.assertIsNone(app.fine_saved_key)    # LaneApp class attribute
        with self.assertRaises(AttributeError):
            app.motion_child                     # no class default: set by __init__ as before


class _App3(d.DualAApp):
    """DualAApp without __init__ (no cameras): lanes + a DualWork only."""


def make3():
    app = object.__new__(_App3)
    app._lanes, app._lane = {'left': {}, 'right': {}}, 'left'
    app.work = d.base.WorkState()
    return app


class DualWorkTests(unittest.TestCase):
    def test_one_slot_unless_pair_start(self):
        app = make3()
        work = app.work
        self.assertIsInstance(work, d.DualWork)
        self.assertTrue(work.request_pick('left'))
        self.assertFalse(work.request_pick('right'))         # as before: one slot
        work.arms['right'] = 'idle'
        work.allow_second = True
        self.assertTrue(work.request_pick('right'))          # pair start: second slot
        self.assertEqual(work.owners, {'left', 'right'})

    def test_old_code_view_and_release(self):
        app = make3()
        work = app.work
        work.allow_second = True
        work.request_pick('left')
        work.request_pick('right')
        app._lane = 'right'
        self.assertEqual(work.pick_owner, 'right')           # current arm first
        work.pick_owner = None                               # old code frees the current arm
        self.assertEqual(work.owners, {'left'})
        self.assertEqual(work.pick_owner, 'left')            # other owner still blocks a start
        work.release('left')
        self.assertIsNone(work.pick_owner)

    def test_existing_owner_survives_conversion(self):
        app = make3()
        plain = d.base.WorkState()
        plain.request_pick('right')
        app.work = plain
        self.assertEqual(app.work.owners, {'right'})


class PairQueueTests(unittest.TestCase):
    def test_pair_first_then_rest(self):
        app = make3()
        app.fleet_goal = None
        bars = [{'id': i, 'zone': z} for i, z in (('c1', 'center'), ('l1', 'left'),
                                                   ('r1', 'right'), ('c2', 'center'))]
        app._find_pair = lambda pool: (bars[1], bars[2])
        seen = {}

        def rest(self, objects, assignments):
            seen['ids'] = [o['id'] for o in objects]
            seen['assign'] = list(assignments)
            return [dict(o, assigned_arm=a) for o, a in zip(objects, assignments)]
        old, old_mode = d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place
        d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place = rest, True
        try:
            queue = app._order_by_side(bars, ['left', 'right', 'left', 'right'])
        finally:
            d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place = old, old_mode
        self.assertEqual([(o['id'], o['assigned_arm'], o.get('dual_pair')) for o in queue[:2]],
                         [('l1', 'left', True), ('r1', 'right', True)])
        self.assertEqual((seen['ids'], seen['assign']), (['c1', 'c2'], ['left', 'right']))

    def test_fleet_counts_left_for_the_rest(self):
        app = make3()
        app.fleet_goal = {'need_by': {'mentos': 2, 'chocolate_bar': 1}}
        pair = ({'id': 'l1', 'class_name': 'chocolate_bar'}, {'id': 'r1', 'class_name': 'mentos'})
        app._find_pair = lambda pool: pair
        seen = {}

        def rest(self, objects, assignments):
            seen['need'] = dict(self.fleet_goal['need_by'])
            return []
        old, old_mode = d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place
        d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place = rest, True
        try:
            app._order_by_side(list(pair) + [{'id': 'c1', 'class_name': 'mentos'}],
                               ['left', 'right', 'left'])
        finally:
            d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place = old, old_mode
        self.assertEqual(seen['need'], {'mentos': 1, 'chocolate_bar': 0})
        self.assertEqual(app.fleet_goal['need_by'], {'mentos': 2, 'chocolate_bar': 1})


class ApproachTogetherTests(unittest.TestCase):
    def setUp(self):
        self.sent = []
        app = make3()
        app.dual = {'ready': set(), 'go': False}
        for arm in ('left', 'right'):
            app._lanes[arm].update(active_arm=arm, execute_phase='approach', motion_child=None)
        app.status = ''
        self.old = d.LaneApp.start_motion
        sent = self.sent
        d.LaneApp.start_motion = lambda s, execute=False: sent.append(s._lane)
        self.app = app

    def tearDown(self):
        d.LaneApp.start_motion = self.old

    def test_first_plan_waits_second_sends_both(self):
        app = self.app
        app.start_motion(execute=True)
        self.assertEqual(self.sent, [])                      # left waits for right's plan
        app._lane = 'right'
        app.start_motion(execute=True)
        self.assertEqual(self.sent, ['left', 'right'])       # both sent together
        self.assertEqual(app._lane, 'right')

    def test_alone_when_other_arm_has_no_a(self):
        app = self.app
        app.operator_paused = False
        app.start_motion(execute=True)
        app._lanes['right']['active_arm'] = None             # e.g. its plan was postponed
        app._dual_tick()
        self.assertEqual(self.sent, ['left'])


if __name__ == '__main__':
    unittest.main()
