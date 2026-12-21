"""12-17 user: an arm idle at see_center starts its next item at once
(docs/설계안_복귀즉시_다음집기_2026-12-17.md)."""
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'multi_pick'))
import sam_multi_dual_a as d  # noqa: E402


class _App(d.DualAApp):
    pass


def obj(oid, arm, reach):
    return {'id': oid, 'assigned_arm': arm, 'reach': {'left': 'L' in reach, 'right': 'R' in reach}}


def make(queue, pair_ok=True):
    app = object.__new__(_App)
    app._lanes, app._lane = {'left': {}, 'right': {}}, 'left'
    app.work = d.base.WorkState()
    app.queue = list(queue)
    app.queue_started = True
    app.dual = None
    app.operator_paused = False
    app.bg = None
    app.held_jobs = []
    app.started = []
    app.checks = []
    checker = unittest.mock.Mock()
    checker.check.side_effect = lambda l, r, *_: (app.checks.append((l['id'], r['id'])) or
                                                  (pair_ok, 'ok' if pair_ok else 'collides'))
    app._pair_checker = lambda: checker
    app._object_type_of = lambda o: 'mentos_pair'
    app._scanning = lambda: False
    app._return_runs = lambda: {}

    def start():
        item = app.queue.pop(0)
        app.started.append((app._lane, item['id'], item['assigned_arm'], app.work.allow_second))
        app.work.request_pick(item['assigned_arm'])
        app.active_object = item
    app.start_next_object = start
    return app


class NextPickTests(unittest.TestCase):
    def test_four_items_each_arm_takes_its_next_when_back(self):
        app = make([obj('a', 'left', 'L'), obj('b', 'right', 'R'), obj('c', 'left', 'LR'),
                    obj('d', 'right', 'R')])
        with unittest.mock.patch.object(_App, '_lane_busy', lambda self, arm: False):
            app._next_pick_on_return('right')
        self.assertEqual(app.started, [('right', 'b', 'right', False)])
        # the left arm back while the right is in A with b: pair check OK -> both in A
        with unittest.mock.patch.object(_App, '_lane_busy', lambda self, arm: arm == 'right'):
            app._next_pick_on_return('left')
        self.assertEqual(app.started[-1], ('left', 'a', 'left', True))
        self.assertEqual(app.checks, [('a', 'b')])

    def test_takes_an_item_of_the_other_arm_it_reaches(self):
        app = make([obj('x', 'right', 'R'), obj('y', 'right', 'LR')])
        with unittest.mock.patch.object(_App, '_lane_busy', lambda self, arm: False):
            app._next_pick_on_return('left')
        self.assertEqual(app.started, [('left', 'y', 'left', False)])
        self.assertEqual([o['id'] for o in app.queue], ['x'])

    def test_not_an_item_this_arm_failed_to_plan(self):
        # 12-17 18:08: left failed to plan y -> y went to right; left must not take it back.
        y = obj('y', 'right', 'LR')
        y['plan_failed_arms'] = ['left']
        app = make([y])
        with unittest.mock.patch.object(_App, '_lane_busy', lambda self, arm: False):
            app._next_pick_on_return('left')
        self.assertEqual(app.started, [])
        self.assertEqual([o['id'] for o in app.queue], ['y'])

    def test_nothing_it_reaches_or_pair_no_waits(self):
        app = make([obj('x', 'right', 'R')])
        with unittest.mock.patch.object(_App, '_lane_busy', lambda self, arm: False):
            app._next_pick_on_return('left')
        self.assertEqual(app.started, [])
        app = make([obj('a', 'left', 'L'), obj('b', 'right', 'R')], pair_ok=False)
        app._lanes['right'] = {'active_object': obj('r1', 'right', 'R')}
        app.work.request_pick('right')
        with unittest.mock.patch.object(_App, '_lane_busy', lambda self, arm: arm == 'right'):
            app._next_pick_on_return('left')
        self.assertEqual(app.started, [])
        self.assertEqual(app.checks, [('a', 'r1')])

    def test_single_only_waits_while_other_arm_in_a(self):
        # 12-19 user: an item failed while the other arm was in A is picked alone.
        for mine, theirs in ((True, False), (False, True)):
            a, r1 = obj('a', 'left', 'L'), obj('r1', 'right', 'R')
            a['single_only'], r1['single_only'] = mine, theirs
            app = make([a])
            app._lanes['right'] = {'active_object': r1}
            app.work.request_pick('right')
            with unittest.mock.patch.object(_App, '_lane_busy', lambda self, arm: arm == 'right'):
                app._next_pick_on_return('left')
            self.assertEqual(app.started, [])
            self.assertEqual(app.checks, [])
        a = obj('a', 'left', 'L')
        a['single_only'] = True
        app = make([a])
        with unittest.mock.patch.object(_App, '_lane_busy', lambda self, arm: False):
            app._next_pick_on_return('left')
        self.assertEqual(app.started, [('left', 'a', 'left', False)])

    def test_not_while_busy_paused_pair_or_returning(self):
        for setup in (lambda a: setattr(a, 'dual', {}), lambda a: setattr(a, 'operator_paused', True),
                      lambda a: a.work.arms.__setitem__('left', 'placing'),
                      lambda a: setattr(a, '_return_runs', lambda: {'left': {}})):
            app = make([obj('a', 'left', 'L')])
            setup(app)
            with unittest.mock.patch.object(_App, '_lane_busy', lambda self, arm: False):
                app._next_pick_on_return('left')
            self.assertEqual(app.started, [])


if __name__ == '__main__':
    unittest.main()
