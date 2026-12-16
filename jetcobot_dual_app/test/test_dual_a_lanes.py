"""12-05 dual A steps 2 / 3a: per-arm A state, two pick slots, pair queue (sam_multi_dual_a.py)."""
import sys
import types
import unittest
import unittest.mock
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

    def reset(self):
        self.active_object = None     # like MultiApp.reset: the current lane only
        return getattr(self, 'reset_result', None)


class _App(d._LaneState, _Base):
    pass


def make():
    d.MULTI.first_arm = 'left'
    return _App(types.SimpleNamespace(arm='left', group='arm_left', above_mm=40.0))


class LaneTests(unittest.TestCase):
    def test_reset_clears_the_other_arms_object(self):
        # 12-09: a stale right-lane object crashed P / forced PAUSED while idle (multi_folder None)
        app = make()
        app._lanes['right'] = {'active_object': {'id': 'object_2'}, 'active_arm': 'right',
                               'motion_child': None, 'exec_retry': None, 'auto_execute_pending': True}
        app.active_object = {'id': 'object_1'}
        app.reset()
        self.assertIsNone(app.active_object)
        self.assertEqual((app._lanes['right']['active_object'], app._lanes['right']['active_arm'],
                          app._lanes['right']['auto_execute_pending']), (None, None, False))
        # the other arm's worker still runs -> left alone; a refused reset changes nothing
        app._lanes['right'].update(active_object={'id': 'x'}, motion_child=_Child(running=True))
        app.reset()
        self.assertEqual(app._lanes['right']['active_object'], {'id': 'x'})
        app._lanes['right']['motion_child'] = None
        app.reset_result = False
        app.reset()
        self.assertEqual(app._lanes['right']['active_object'], {'id': 'x'})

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
    def test_find_pair_own_zone_first(self):
        # 12-07 17:52: left_object_1 + right_object_1 before the centre Mentos.
        app = make3()
        app.fleet_goal = None
        bars = [{'id': 'c1', 'zone': 'center'}, {'id': 'l1', 'zone': 'left'},
                {'id': 'r1', 'zone': 'right'}]
        app.pair_checker = types.SimpleNamespace(check=lambda l, r, *a: (True, 'ok'))
        app._object_type_of = lambda o: 'chocobar'
        app._arm_order = lambda objs, arm: list(objs)
        old = d.reach_of
        d.reach_of = lambda o: {'left': True, 'right': True}
        try:
            pair = app._find_pair(bars)
        finally:
            d.reach_of = old
        self.assertEqual((pair[0]['id'], pair[1]['id']), ('l1', 'r1'))

    def test_reach_from_pair_ik(self):
        # 12-09 user (가): pair check found no left IK -> right takes it; both none -> unchanged
        app = make3()
        app.pair_checker = types.SimpleNamespace(_ik_cache={
            ('left', 'a'): [], ('right', 'a'): [('q', 'q')],
            ('left', 'b'): [], ('right', 'b'): [],
            ('left', 'c'): [('q', 'q')]})
        objs = [{'id': i, 'reach': {'left': True, 'right': True}} for i in 'abcd']
        app._reach_from_pair_ik(objs)
        self.assertEqual([o['reach'] for o in objs],
                         [{'left': False, 'right': True}] + [{'left': True, 'right': True}] * 3)

    def test_find_pair_any_zone(self):
        # 12-07 17:30: centre bars pair too; the same bar is never both arms'.
        app = make3()
        app.fleet_goal = None
        bars = [{'id': 'c1', 'zone': 'center'}, {'id': 'c3', 'zone': 'center'}]
        checked = []
        app.pair_checker = types.SimpleNamespace(
            check=lambda l, r, *a: (checked.append((l['id'], r['id'])), (True, 'ok'))[1])
        app._object_type_of = lambda o: 'chocobar'
        app._arm_order = lambda objs, arm: list(objs)
        old = d.reach_of
        d.reach_of = lambda o: {'left': o['id'] == 'c1', 'right': True}
        try:
            pair = app._find_pair(bars)
        finally:
            d.reach_of = old
        self.assertEqual((pair[0]['id'], pair[1]['id']), ('c1', 'c3'))
        self.assertEqual(checked, [('c1', 'c3')])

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

    def test_rest_only_kinds_still_needed(self):
        # 12-07 11:04: 2 Mentos + 1 chocolate, Mentos pair -> the one left must be the chocolate
        app = make3()
        app.fleet_goal = {'need_by': {'mentos': 2, 'chocolate_bar': 1}}
        pair = ({'id': 'l1', 'class_name': 'mentos'}, {'id': 'r1', 'class_name': 'mentos'})
        app._find_pair = lambda pool: pair
        seen = {}

        def rest(self, objects, assignments):
            seen['ids'] = [o['id'] for o in objects]
            return [dict(objects[0], assigned_arm=assignments[0])]
        old, old_mode = d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place
        d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place = rest, True
        try:
            queue = app._order_by_side(list(pair) + [{'id': 'm3', 'class_name': 'mentos'},
                                                     {'id': 'c1', 'class_name': 'chocolate_bar'}],
                                       ['left', 'right', 'left'])
        finally:
            d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place = old, old_mode
        self.assertEqual(seen['ids'], ['c1'])
        self.assertEqual([o['id'] for o in queue], ['l1', 'r1', 'c1'])

    def test_nothing_left_after_pair_queues_the_pair_only(self):
        # 12-09 H-11: 2 Mentos + 1 chocolate, found 3 Mentos -> rest empty, one turn left
        app = make3()
        app.fleet_goal = {'need_by': {'mentos': 2, 'chocolate_bar': 1}}
        pair = ({'id': 'l1', 'class_name': 'mentos'}, {'id': 'r1', 'class_name': 'mentos'})
        app._find_pair = lambda pool: pair
        called = []

        def rest(self, objects, assignments):
            called.append(list(objects))
            return min(objects)   # the real one-arm order crashed on min([])
        old, old_mode = d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place
        d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place = rest, True
        try:
            queue = app._order_by_side(list(pair) + [{'id': 'm3', 'class_name': 'mentos'}],
                                       ['left', 'right', 'left'])
        finally:
            d.LaneApp._order_by_side, d.MULTI.concurrent_pick_place = old, old_mode
        self.assertEqual(called, [])
        self.assertEqual([o['id'] for o in queue], ['l1', 'r1'])


class HeldClassesTests(unittest.TestCase):
    def test_both_arms_descending_items_counted(self):
        # 12-09 H-10: forced ERROR while both arms are in A -> both items in uncertain
        import tempfile
        app = make3()
        with tempfile.TemporaryDirectory() as tmp:
            for arm, cls in (('left', 'mentos'), ('right', 'chocolate_bar')):
                folder = Path(tmp) / arm
                folder.mkdir()
                (folder / 'descend_attempt.json').write_text('{}')
                app._lanes[arm].update(active_arm=arm, preview_file=folder / 'preview.json',
                                       active_object={'class_name': cls})
            app.held_jobs = [{'arm': 'left', 'class_name': 'mnms'}]   # lifted earlier
            app._lanes['left']['active_object'] = {'class_name': 'mentos'}
            self.assertEqual(sorted(app._fleet_held_classes()), ['chocolate_bar', 'mnms'])
            app.held_jobs = []
            self.assertEqual(sorted(app._fleet_held_classes()), ['chocolate_bar', 'mentos'])
            self.assertEqual(app._lane, 'left')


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


class _Log:
    def read(self):
        return ''

    def close(self):
        pass


class R1BasketTests(unittest.TestCase):
    """12-07 R1 (나): the basket is free once the returning arm moves off pre_place."""

    def setUp(self):
        app = make3()
        app.held_jobs, app.queue, app.queue_total = [], [], 3
        app.place_child = None
        app.motion_child = app.active_arm = None
        app.operator_paused, app.queue_started = False, True
        app.started, app.paused = [], []
        app._start_place = lambda job: app.started.append(job['arm'])

        def pause(reason, stage=None, **kw):
            app.paused.append(reason)
            app.operator_paused = True
        app.pause_motion = pause
        self.now = {'left_1_Joint': 0.0}
        app._arm_now = lambda arm: dict(self.now)
        self.left, self.right = {'arm': 'left'}, {'arm': 'right'}
        app.work.arms.update(left='placing', right='place_waiting')
        app.work.basket_owner = 'left'
        app.held_jobs[:] = [self.left, self.right]
        self.child = _Child(True)
        app._return_runs()['left'] = {'job': self.left, 'child': self.child, 'reader': _Log(),
                                      'writer': _Log(), 'start': {'left_1_Joint': 0.0},
                                      'released': False}
        self.app = app

    def test_small_shake_keeps_basket(self):
        self.now['left_1_Joint'] = 0.02           # 1.1 deg
        self.app._poll_returns()
        self.assertEqual(self.app.work.basket_owner, 'left')
        self.assertEqual(self.app.started, [])

    def test_move_frees_basket_and_starts_next_enter(self):
        self.now['left_1_Joint'] = 0.1            # 5.7 deg
        self.app._poll_returns()
        self.assertIsNone(self.app.work.basket_owner)
        self.assertEqual(self.app.held_jobs, [self.right])
        self.assertEqual(self.app.started, ['right'])
        self.assertEqual(self.app.work.arms['left'], 'placing')    # no new pick yet

    def test_done_sets_idle_and_all_done(self):
        self.now['left_1_Joint'] = 0.1
        self.app._poll_returns()
        self.app.held_jobs.clear()
        self.child.running = False
        self.app._poll_returns()
        self.assertEqual(self.app.work.arms['left'], 'idle')
        self.assertFalse(self.app.queue_started)
        self.assertEqual(self.app._return_runs(), {})

    def test_failure_after_free_then_u_reruns_return(self):
        self.now['left_1_Joint'] = 0.1
        self.app._poll_returns()
        self.child.running = False
        self.child.poll = lambda: 1
        self.app._poll_returns()
        self.assertEqual(self.app._return_failed(), {'left': self.left})
        self.assertEqual(len(self.app.paused), 1)
        reran = []
        self.app._continue_place = lambda job, stage, released=False: reran.append(
            (job['arm'], stage, released))
        self.app.recovery = None
        self.app.held_jobs.clear()
        self.app.recover_work()
        self.assertEqual(reran, [('left', 'STAGE2_RETURN', True)])
        self.assertFalse(self.app.operator_paused)


class KeepReturnTests(unittest.TestCase):
    """12-07 fix 3: the other arm failed without moving -> the B return is not interrupted."""

    def setUp(self):
        self.app = make3()
        self.signals = []
        child = _Child(True)
        child.send_signal = lambda sig: self.signals.append(sig)
        child.wait = lambda timeout=None: 0
        self.app._return_runs()['left'] = {'child': child}
        self.saved = d.LaneApp.stop_motion
        d.LaneApp.stop_motion = lambda self: None

    def tearDown(self):
        d.LaneApp.stop_motion = self.saved

    def test_kept(self):
        self.app._keep_returns = True
        self.app.stop_motion()
        self.assertEqual(self.signals, [])

    def test_interrupted_otherwise(self):
        self.app.stop_motion()
        self.assertEqual(len(self.signals), 1)

    def test_enter_goal_seen(self):
        self.app._enter_sent = False
        saved = d.LaneApp._on_place_output
        d.LaneApp._on_place_output = lambda self, stage, text: None
        try:
            self.app._on_place_output('STAGE2_ENTER', 'TIME setup\n')
            self.assertFalse(self.app._enter_sent)
            self.app._on_place_output('STAGE2_ENTER', 'PHASE 1/1: RIGHT ...\n')
            self.assertTrue(self.app._enter_sent)
        finally:
            d.LaneApp._on_place_output = saved

    def test_self_recovery_waits_for_return(self):
        self.app.operator_paused = True
        self.app.self_recovery = {'n': 1}
        self.app._poll_self_recovery()            # returns early; base not called
        self.assertEqual(self.app.self_recovery, {'n': 1})


class CPrestartTests(unittest.TestCase):
    """12-07: C worker prestarted in its own slot, taken at its turn."""

    def setUp(self):
        app = make3()
        app.place_next = {'name': 'other arm B enter'}
        app.dropped = []
        app._drop_place_next = lambda why: (app.dropped.append((app.place_next, why)),
                                            setattr(app, 'place_next', None))
        self.app = app

    def test_prestart_keeps_place_next(self):
        def fake(job, stage):
            self.assertIsNone(self.app.place_next)      # own slot while starting
            self.app.place_next = {'name': 'C', 'stage': stage}
        self.app._prestart_place = fake
        self.app._prestart_c({'arm': 'left'})
        self.assertEqual(self.app.c_next, {'name': 'C', 'stage': 'STAGE3_PLACE'})
        self.assertEqual(self.app.place_next, {'name': 'other arm B enter'})

    def test_take_c_and_restore(self):
        self.app.c_next = {'name': 'C'}
        saved = d.LaneApp._take_place_next

        def take(self_, stage, args, folder):
            self.assertEqual(self_.place_next, {'name': 'C'})
            self_.place_next = None
            return True
        d.LaneApp._take_place_next = take
        try:
            self.assertTrue(self.app._take_place_next('STAGE3_PLACE', [], None))
        finally:
            d.LaneApp._take_place_next = saved
        self.assertIsNone(self.app.c_next)
        self.assertEqual(self.app.place_next, {'name': 'other arm B enter'})

    def test_mismatch_dropped(self):
        self.app.c_next = {'name': 'C'}
        saved = d.LaneApp._take_place_next
        d.LaneApp._take_place_next = lambda self_, stage, args, folder: False
        try:
            self.assertFalse(self.app._take_place_next('STAGE3_PLACE', [], None))
        finally:
            d.LaneApp._take_place_next = saved
        self.assertEqual(self.app.dropped[0][0], {'name': 'C'})
        self.assertEqual(self.app.place_next, {'name': 'other arm B enter'})


class BEnterPrestartTests(unittest.TestCase):
    """12-16: B enter prestarted in its own slot per arm, beside the other arm's B return."""

    def setUp(self):
        app = make3()
        app.place_next = {'name': 'left B return', 'arm': 'left', 'stage': 'STAGE2_RETURN'}
        app.dropped = []
        app._drop_place_next = lambda why: (app.dropped.append((app.place_next, why)),
                                            setattr(app, 'place_next', None))
        self.app = app

    def _patch(self, name, func):
        saved = getattr(d.LaneApp, name)
        setattr(d.LaneApp, name, func)
        self.addCleanup(setattr, d.LaneApp, name, saved)

    def test_prestart_beside_the_other_arm_b_return(self):
        def start(self_, job, stage):
            self.assertIsNone(self_.place_next)      # own slot while starting
            self_.place_next = {'name': 'right B enter', 'arm': job['arm'], 'stage': stage}
        self._patch('_prestart_place', start)
        self.app._prestart_place({'arm': 'right', 'folder': None}, 'STAGE2_ENTER')
        self.assertEqual(self.app._enter_next()['right']['name'], 'right B enter')
        self.assertEqual(self.app.place_next['name'], 'left B return')   # untouched
        self.assertEqual(self.app.dropped, [])

    def test_take_enter_of_that_arm_and_restore(self):
        self.app._enter_next()['right'] = {'name': 'right B enter'}

        def take(self_, stage, args, folder):
            self.assertEqual(self_.place_next, {'name': 'right B enter'})
            self_.place_next = None
            return True
        self._patch('_take_place_next', take)
        self.assertTrue(self.app._take_place_next('STAGE2_ENTER', ['--arm', 'right'], None))
        self.assertEqual(self.app._enter_next(), {})
        self.assertEqual(self.app.place_next['name'], 'left B return')

    def test_not_taken_stays_for_later(self):
        self.app._enter_next()['right'] = {'name': 'right B enter'}
        self._patch('_take_place_next', lambda self_, stage, args, folder: False)
        self.assertFalse(self.app._take_place_next('STAGE2_ENTER', ['--arm', 'right'], None))
        self.assertEqual(self.app._enter_next(), {'right': {'name': 'right B enter'}})
        self.assertEqual(self.app.dropped, [])

    def test_other_arm_enter_goes_through_place_next(self):
        self.app._enter_next()['right'] = {'name': 'right B enter'}
        seen = []
        self._patch('_take_place_next', lambda self_, stage, args, folder: seen.append(self_.place_next))
        self.app._take_place_next('STAGE2_ENTER', ['--arm', 'left'], None)
        self.assertEqual(seen[0]['name'], 'left B return')
        self.assertIn('right', self.app._enter_next())

    def test_newer_prestart_of_same_arm_drops_the_old(self):
        self.app._enter_next()['right'] = {'name': 'old'}
        self._patch('_prestart_place', lambda self_, job, stage: setattr(
            self_, 'place_next', {'name': 'new'}))
        self.app._prestart_place({'arm': 'right', 'folder': None}, 'STAGE2_ENTER')
        self.assertEqual(self.app.dropped, [({'name': 'old'}, 'a newer B enter prestart')])
        self.assertEqual(self.app._enter_next()['right'], {'name': 'new'})

    def test_drop_on_stop_and_on_empty_grip(self):
        self.app._enter_next().update(left={'name': 'L'}, right={'name': 'R'})
        self.app._drop_enter_next('nothing held', 'right')
        self.assertEqual(self.app.dropped, [({'name': 'R'}, 'nothing held')])
        self.app._drop_enter_next('stop requested')
        self.assertEqual(self.app._enter_next(), {})
        self.assertEqual(self.app.place_next['name'], 'left B return')


class StaleSnapshotTests(unittest.TestCase):
    def test_stale_after_alignment_retries_once(self):
        calls = []

        def fake(self):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('left joints are stale (no valid message received within 1.5 s).')
            return 'ok'
        saved = d._ORIGINAL_SNAPSHOT
        d._ORIGINAL_SNAPSHOT = fake
        try:
            self.assertEqual(d._snapshot_with_stale_wait(object()), 'ok')
            self.assertEqual(len(calls), 2)
        finally:
            d._ORIGINAL_SNAPSHOT = saved

    def test_other_errors_raise(self):
        def fake(self):
            raise RuntimeError('Waiting for /left/real_joint_states')
        saved = d._ORIGINAL_SNAPSHOT
        d._ORIGINAL_SNAPSHOT = fake
        try:
            with self.assertRaises(RuntimeError):
                d._snapshot_with_stale_wait(object())
        finally:
            d._ORIGINAL_SNAPSHOT = saved


class FineRecoveryAgeTests(unittest.TestCase):
    def test_uses_object_capture_and_restores(self):
        seen = []

        class Parent:
            def recover_fine(self, recovery, **kwargs):
                seen.append(self.multi_capture_time)

        app = object.__new__(d.DualAApp)
        app._lanes, app._lane = {'left': {}, 'right': {}}, 'left'
        app.multi_capture_time, app.capture_time_unix = 100.0, 250.0
        with unittest.mock.patch.object(d.LaneApp, 'recover_fine', Parent.recover_fine):
            d.DualAApp.recover_fine(app, {'arm': 'left'})
        self.assertEqual(seen, [250.0])
        self.assertEqual(app.multi_capture_time, 100.0)


class PairWarmTests(unittest.TestCase):
    """12-07 (가): pair check services are connected once while idle."""
    def test_warm_once_when_idle(self):
        import sam_multi_dual_a as dual
        app = object.__new__(dual.DualAApp)
        calls = []

        class _Checker:
            def warm(self):
                calls.append(1)
                return 0.1
        app.pair_checker = _Checker()
        app.queue_started = True
        app._scanning = lambda: False
        app._warm_pair_check()
        self.assertEqual(calls, [])              # busy: not yet
        app.queue_started = False
        app._warm_pair_check()
        app._warm_pair_check()
        self.assertEqual(calls, [1])
