#!/usr/bin/env python3
"""Two-arm simultaneous A, test copy (2026-12-05; pick_dual_a.launch.py).
Design: docs/설계안_A_동시.md. sam_multi_lane.py / pick_mult.launch.py are not changed.

Step 1 (user 12-05): pair check + queue only. The robot does exactly what sam_multi_lane does;
after the queue is made the app logs which (left-zone bar, left arm) x (right-zone bar,
right arm) pair would run A at the same time, the queue that would follow, and the time:
  PAIR CHECK L=<id> R=<id>: OK|NO (<reason>) x.xx s
  DUAL A QUEUE: pair L=<id> R=<id> first | no pair -> same as now

Step 2 (user 12-05): the A state lives in one bundle per arm (self._lanes['left'|'right']).
The old attribute names (LANE_ATTRS, and args.arm / group / tip_link / object_type) read and
write the bundle of the current arm (self._lane), so the existing functions are unchanged.
The current arm changes only when an A starts: start_next_object / _adopt_background, once
the pick slot is free for that arm and no A worker of the current arm is running. Still one
A at a time; at a switch the new bundle gets a copy of the current one, so the robot does
exactly what the single state did (separate values start in step 3).
Log: DUAL A LANE: left -> right

Step 3a (user 12-05): the pair (PAIR CHECK OK) goes first in the queue and both arms do A at
the same time:
  - two pick slots for the pair (DualWork); after the pair one slot again, as before.
  - Q1 (12-05): per-arm approach goals sent together once both plans are ready (the gate
    runs one-arm goals of the two arms at once and checks the other arm). TODO: combined goal.
  - the main loop polls both arms' A (poll_motion, maybe_auto_fine) every tick; fine window
    per arm (Q4).
  - B: the arm that is back at see_center first goes first; the other waits there (existing
    held_jobs / basket wait). No background next-object plan while the pair runs.
  - Q2: one arm fails during the pair -> both arms stop; automatic recovery is off for that
    pause (U with two A's is step 4).
  - From the first switch on each arm keeps its own values (no copy as in step 2).
Logs: DUAL A PAIR START, DUAL A: ... waiting for ..., DUAL A: both approaches sent, DUAL A PAUSE
"""
import copy
import os
import time

from sam_multi_scan import base, sam, MULTI
from sam_multi_lane import LaneApp
from pair_check import PairChecker
from reach_check import reach_of


# Step 2: per-arm A state (docs/설계안_A_동시.md 4절). Queue, B, C, recovery, fleet, scan and
# UI state stay shared.
LANE_ATTRS = (
    'motion_child', 'motion_log_writer', 'motion_log_reader', 'motion_stage', 'exec_retry',
    'execute_phase', 'plan_ready', 'preview_file', 'active_arm', 'active_object',
    'selected_object_type', 'approach_camera_enabled', 'capture_consumed', 'capture_time_unix',
    'frozen_joints', 'frozen_stamps', 'grasp_preview_file', 'last_fine_observation',
    'align_roi', 'align_drag', 'align_roi_at', 'align_template', 'auto_align_pending',
    'align_wait_frame_count', 'align_prev_error',
    'fine_axis', 'fine_request', 'fine_stop_requested', 'fine_direction_signs',
    'fine_watch_start', 'fine_saved_key',
    'auto_grasp_attempted', 'auto_grasp_cancelled', 'auto_grasp_ready_at',
    'auto_fine_deadline', 'auto_fine_detection', 'auto_fine_detection_kind',
    'auto_fine_detector', 'auto_fine_diag', 'auto_fine_filter', 'auto_fine_last_count',
    'auto_fine_mask', 'auto_fine_moves', 'auto_fine_ok', 'auto_fine_paused',
    'auto_fine_profile_type', 'auto_fine_reason', 'auto_fine_stable',
    'mentos_search_done', 'mentos_search_pending', 'mentos_seen_detection',
    'auto_execute_pending')   # 3a: each arm's plan auto-executes its own approach
LANE_ARGS = ('arm', 'group', 'tip_link', 'object_type')


def _class_default(obj, name):
    for cls in type(obj).__mro__:
        value = cls.__dict__.get(name, _class_default)
        if value is not _class_default and not isinstance(value, property):
            return value
    raise AttributeError(name)


def _lane_property(name):
    def get(self):
        lane = self._lanes[self._lane]
        return lane[name] if name in lane else _class_default(self, name)

    def put(self, value):
        self._lanes[self._lane][name] = value
    return property(get, put)


class _LaneArgs:
    """self.args: arm / group / tip_link / object_type per arm, the rest shared."""
    def __init__(self, app, shared):
        object.__setattr__(self, '_app', app)
        object.__setattr__(self, '_shared', shared)

    def __getattr__(self, name):
        if name in LANE_ARGS:
            lane = self._app._lanes[self._app._lane]
            if 'args.' + name in lane:
                return lane['args.' + name]
        return getattr(self._shared, name)

    def __setattr__(self, name, value):
        if name in LANE_ARGS:
            self._app._lanes[self._app._lane]['args.' + name] = value
        else:
            setattr(self._shared, name, value)


class _LaneState:
    """Mixin placed before LaneApp: per-arm bundles + switching (step 2, 3a)."""
    # A new arm bundle starts from the current one without its workers / object (3a).
    FRESH = {'motion_child': None, 'motion_log_writer': None, 'motion_log_reader': None,
             'motion_stage': None, 'exec_retry': None, 'active_arm': None,
             'active_object': None, 'auto_execute_pending': False}

    def __init__(self, *args, **kwargs):
        self._lanes = {'left': {}, 'right': {}}
        self._lane = MULTI.first_arm if MULTI.first_arm in self._lanes else 'left'
        super().__init__(*args, **kwargs)

    @property
    def _lane(self):
        return self.__dict__['_lane_name']

    @_lane.setter
    def _lane(self, arm):
        # 3a: the two arms' A workers (move_dual_sam_yaw_real.py etc.) run at once; two nodes
        # named 'dual_arm_coordinator' lost service replies (11-20) -> one name per arm.
        # Workers that set their own name (place, prestart, next plan) are unchanged.
        self.__dict__['_lane_name'] = arm
        os.environ['JETCOBOT_COORD_NODE'] = f'dual_arm_coordinator_{arm}'

    @property
    def args(self):
        return self._args_view

    @args.setter
    def args(self, value):
        self._args_view = value if isinstance(value, _LaneArgs) else _LaneArgs(self, value)

    def _use_lane(self, arm, force=False):
        if arm not in self._lanes or arm == self._lane:
            return
        if not force:
            if self.work.pick_owner not in (None, arm):
                return      # request_pick will refuse; the current arm keeps its A
            child = self.motion_child
            if child is not None and child.poll() is None:
                return      # the current arm's worker still runs
        if not self._lanes[arm]:
            new = dict(self._lanes[self._lane])
            new.update(self.FRESH)
            for name in ('auto_fine_filter', 'fine_direction_signs'):
                if name in new:
                    new[name] = copy.deepcopy(new[name])
            self._lanes[arm] = new
        print(f'DUAL A LANE: {self._lane} -> {arm}', flush=True)
        self._lane = arm

    def start_next_object(self):
        if self.queue:
            self._use_lane(self.queue[0].get('assigned_arm'))
        return super().start_next_object()

    def _adopt_background(self):
        if self.bg is not None:
            self._use_lane(self.bg['arm'])
        return super()._adopt_background()


for _name in LANE_ATTRS:
    setattr(_LaneState, _name, _lane_property(_name))


def _other(arm):
    return 'right' if arm == 'left' else 'left'


class DualWork(base.WorkState):
    """Pick slot for 3a: up to two owners while the pair starts (allow_second).
    pick_owner as the old code sees it: the current arm if it owns a slot, else the other
    owner, else None. Setting None frees the current arm's slot (the old code only sets None
    right after checking pick_owner == that arm)."""
    allow_second = False

    @property
    def owners(self):
        return self.__dict__.setdefault('_owners', set())

    @property
    def pick_owner(self):
        lane = self._app._lane
        if lane in self.owners:
            return lane
        return min(self.owners) if self.owners else None

    @pick_owner.setter
    def pick_owner(self, value):
        if value is not None:
            self.owners.add(value)
            return
        lane = self._app._lane
        if lane in self.owners:
            self.owners.discard(lane)
        elif len(self.owners) == 1:
            self.owners.clear()

    def request_pick(self, side):
        self._check_side(side)
        if self.arms[side] not in ('idle', 'pick_waiting'):
            raise RuntimeError(f'{side} cannot pick from {self.arms[side]}')
        if self.owners - {side} and not self.allow_second:
            self.arms[side] = 'pick_waiting'
            return False
        self.owners.add(side)
        self.arms[side] = 'picking'
        return True

    def release(self, side):
        self.owners.discard(side)

    def release_pick_at_height(self, side, measured_z_m, see_center_z_m, tolerance_m=0.015):
        self._check_side(side)
        if side not in self.owners:
            return False
        if measured_z_m >= see_center_z_m - tolerance_m:
            self.owners.discard(side)
            return True
        return False

    def pause(self, side, reason, release_pick=False):
        self._check_side(side)
        self.arms[side] = 'paused'
        self.reasons[side] = str(reason)
        if release_pick:
            self.owners.discard(side)

    def resume_pick(self, side):
        if self.stopped or side not in self.owners or self.arms.get(side) != 'paused':
            raise RuntimeError(f'{side} has no paused pick to resume')
        self.arms[side] = 'picking'


class DualAApp(_LaneState, LaneApp):
    pair_checker = None
    dual = None          # 3a: {'ready': set of arms with a planned approach, 'go': sent}

    # ---------------------------------------------- pick slot (3a)
    @property
    def work(self):
        return self.__dict__.get('_work')

    @work.setter
    def work(self, value):
        if value is not None and not isinstance(value, DualWork):
            owner = value.__dict__.pop('pick_owner', None)
            value.__class__ = DualWork
            if owner is not None:
                value.owners.add(owner)
        if value is not None:
            value._app = self
        self.__dict__['_work'] = value

    # ---------------------------------------------- queue: the pair first (3a)
    def _order_by_side(self, objects, assignments):
        if len(assignments) < 2 or not MULTI.concurrent_pick_place:
            return super()._order_by_side(objects, assignments)
        try:
            pair = self._find_pair(objects)
        except Exception as exc:  # noqa: BLE001 (no pair check -> the queue as before)
            print(f'PAIR CHECK skipped: {type(exc).__name__}: {exc}', flush=True)
            pair = None
        if pair is None:
            return super()._order_by_side(objects, assignments)
        ids = {pair[0]['id'], pair[1]['id']}
        rest = [o for o in objects if o['id'] not in ids]
        goal = self.fleet_goal
        try:
            if goal is not None:     # the rest fills what the pair leaves (per kind)
                need = dict(goal['need_by'])
                for obj in pair:
                    need[obj.get('class_name')] = need.get(obj.get('class_name'), 0) - 1
                self.fleet_goal = dict(goal, need_by=need)
            queue = super()._order_by_side(rest, assignments[2:]) if assignments[2:] else []
        finally:
            self.fleet_goal = goal
        queue = [dict(pair[0], assigned_arm='left', dual_pair=True),
                 dict(pair[1], assigned_arm='right', dual_pair=True)] + queue
        print(f'DUAL A QUEUE: pair L={pair[0]["id"]} R={pair[1]["id"]} first, then '
              f'{[o["id"] for o in queue[2:]]}', flush=True)
        return queue

    def _find_pair(self, pool):
        if self.pair_checker is None:
            self.pair_checker = PairChecker(self.args.above_mm, self.args.tcp_closing_axis,
                                            self.args.yaw_offset_deg)
        goal = self.fleet_goal
        quota = dict(goal['need_by']) if goal is not None else None
        lefts = self._arm_order([o for o in pool if o.get('zone') == 'left' and
                                 reach_of(o)['left']], 'left')
        rights = self._arm_order([o for o in pool if o.get('zone') == 'right' and
                                  reach_of(o)['right']], 'right')
        started = time.monotonic()
        for left in lefts:
            for right in rights:
                if quota is not None:   # fleet: the pair must fit the per-kind counts
                    kinds = [left.get('class_name'), right.get('class_name')]
                    if any(quota.get(k, 0) < kinds.count(k) for k in kinds):
                        continue
                t0 = time.monotonic()
                ok, reason = self.pair_checker.check(left, right, self._object_type_of(left),
                                                     self._object_type_of(right))
                print(f'PAIR CHECK L={left["id"]} R={right["id"]}: {"OK" if ok else "NO"} '
                      f'({reason}) {time.monotonic() - t0:.2f} s', flush=True)
                if ok:
                    return left, right
        print(f'DUAL A QUEUE: no pair -> same as now; check {time.monotonic() - started:.2f} s',
              flush=True)
        return None

    def _arm_order(self, objects, arm):
        """One arm's bars in the order sam_multi_lane's turn for that arm takes them."""
        remaining, ordered = list(objects), []
        while remaining:
            best = super(LaneApp, self)._order_by_side(remaining, [arm])[0]
            ordered.append(best)
            remaining = [o for o in remaining if o['id'] != best['id']]
        return ordered

    # ---------------------------------------------- approach worker: lock per arm (3a)
    def approach_command(self, preview, execute=False):
        cmd = super().approach_command(preview, execute)
        return [str(base.Path(c).with_name('move_dual_sam_yaw_real_lane.py'))
                if str(c).endswith('move_dual_sam_yaw_real.py') else c for c in cmd]

    # ---------------------------------------------- start both arms (3a)
    def _lane_busy(self, arm):
        lane = self._lanes[arm]
        return (lane.get('active_arm') is not None or lane.get('motion_child') is not None
                or lane.get('exec_retry') is not None)

    def start_next_object(self):
        head = self.queue[0] if self.queue else None
        if head is None or not head.get('dual_pair') or self.dual is not None:
            return super().start_next_object()
        self.dual = {'ready': set(), 'go': False}
        self.work.allow_second = True
        try:
            super().start_next_object()
            if not self.queue or self.queue[0] is head or self.motion_child is None:
                self.dual = None          # first arm did not start; retried as before
                return
            second = self.queue[0]
            if not second.get('dual_pair'):
                self.dual = None
                return
            first_arm = self._lane
            self._use_lane(second['assigned_arm'], force=True)
            super().start_next_object()
            if self.queue and self.queue[0] is second:
                print('DUAL A: second arm did not start; one arm as before.', flush=True)
                self.dual = None
                self._lane = first_arm
                return
            print(f'DUAL A PAIR START: L={head["id"] if head["assigned_arm"] == "left" else second["id"]} '
                  f'R={second["id"] if second["assigned_arm"] == "right" else head["id"]}',
                  flush=True)
        finally:
            self.work.allow_second = False

    def start_motion(self, execute=False):
        dual, arm = self.dual, self.active_arm
        if (execute and dual is not None and not dual['go'] and arm in self._lanes
                and self.execute_phase == 'approach'):
            dual['ready'].add(arm)
            peer = _other(arm)
            if peer not in dual['ready'] and self._lane_busy(peer):
                self.status = f'{arm.upper()} APPROACH PLANNED - WAITING FOR {peer.upper()} PLAN'
                print(f'DUAL A: {arm} approach planned, waiting for {peer} plan.', flush=True)
                return None
            dual['go'] = True
            if peer in dual['ready']:
                me = self._lane
                self._lane = peer
                try:
                    super().start_motion(execute=True)
                finally:
                    self._lane = me
                print('DUAL A: both approaches sent.', flush=True)
        return super().start_motion(execute=execute)

    def _dual_tick(self):
        dual = self.dual
        if dual is None:
            return
        if not any(self._lane_busy(arm) for arm in self._lanes):
            self.dual = None      # both A's are over (lifted / paused and cleared)
            return
        if not dual['go'] and len(dual['ready']) == 1 and not self.operator_paused:
            arm = next(iter(dual['ready']))
            if not self._lane_busy(_other(arm)):     # the other arm's A ended without a plan
                dual['go'] = True
                me, self._lane = self._lane, arm
                print(f'DUAL A: {_other(arm)} has no A; {arm} approach goes alone.', flush=True)
                try:
                    super().start_motion(execute=True)
                finally:
                    if self._lane_busy(me):
                        self._lane = me

    # ---------------------------------------------- both arms every tick (3a)
    def _each_lane(self, call):
        busy = [arm for arm in ('left', 'right') if self._lane_busy(arm)]
        if len(busy) == 2:
            for arm in busy:
                self._lane = arm
                call()
            return
        if len(busy) == 1:
            self._lane = busy[0]
        call()

    def poll_motion(self):
        self._each_lane(super().poll_motion)
        self._dual_tick()

    def maybe_auto_fine(self):
        return self._each_lane(super().maybe_auto_fine)

    def maybe_auto_grasp(self):
        # 12-05 14:33 run: the main loop calls this too; only the last-polled arm grasped,
        # the other arm waited ~25 s after its fine was OK.
        return self._each_lane(super().maybe_auto_grasp)

    def approach_camera_frame(self):
        busy = [arm for arm in ('left', 'right') if self._lane_busy(arm)]
        if self.dual is None or len(busy) < 2:
            return super().approach_camera_frame()
        me, frames = self._lane, {}
        try:
            for arm in busy:
                self._lane = arm
                frames[arm] = super().approach_camera_frame()
        finally:
            self._lane = me
        if frames.get('right') is not None:     # Q4: second window for the right arm
            base.cv2.imshow(sam.APPROACH_CAMERA_WINDOW + ' | RIGHT', frames['right'])
        return frames.get('left')

    # ---------------------------------------------- Q2: one arm fails -> both stop
    def pause_motion(self, reason='operator pressed P', *, stage=None, retry_fine=False):
        me = self._lane
        peer = _other(me)
        result = super().pause_motion(reason, stage=stage, retry_fine=retry_fine)
        if self.dual is not None and self._lane_busy(peer):
            self._lane = peer
            try:
                if not self.work.stopped and self.work.arms[peer] != 'paused':
                    self.work.pause(peer, f'other arm paused: {reason}')
                self.auto_execute_pending = False
                self.auto_grasp_cancelled = True
                if self.args.auto_fine:
                    self.pause_auto_fine(f'other arm paused: {reason}')
                self.stop_motion()
            finally:
                self._lane = me
            self.self_recovery = None
            print(f'DUAL A PAUSE: {me} paused ({reason}) -> {peer} stopped too (Q2). Automatic '
                  'recovery off for this pause; U with two A\'s is step 4.', flush=True)
        return result

    # ---------------------------------------------- B / background with the pair (3a)
    def _finish_custom(self, child, stage):
        if (MULTI.concurrent_pick_place and stage == 'STAGE2_ENTER' and child.returncode == 0
                and self.held_jobs):
            arm = self.held_jobs[0]['arm']
            if arm in self.work.owners and self.work.pick_owner != arm:
                self.work.release(arm)   # the old check sees the current arm (still in A)
                print(f'STATE PICK RELEASED by {arm.upper()}: reached pre_place (B entry done)',
                      flush=True)
        return super()._finish_custom(child, stage)

    # B worker (12-05 (가)): lane_case_dual.py = lane_case.py + B enter as a lane goal.
    def _map_place_script(self, script):
        script = super()._map_place_script(script)
        return script.with_name('lane_case_dual.py') if script.name == 'lane_case.py' else script

    def _launch_worker(self, stage, script, args, folder):
        script = base.Path(script)
        if script.name in ('coordinated_right_case.py', 'lane_case.py'):
            script = script.with_name('lane_case_dual.py')
        return super()._launch_worker(stage, script, args, folder)

    def _start_background_plan(self, placing_arm, endpoint, *, timing=None):
        if self.dual is not None:
            return None      # the pair is still picking; the next object starts as before
        return super()._start_background_plan(placing_arm, endpoint, timing=timing)


if __name__ == '__main__':
    mode = 'CONCURRENT PICK + PLACE' if MULTI.concurrent_pick_place else 'SEQUENTIAL PICK + PLACE'
    print(f'PICK MODE: {mode}; DUAL A COPY step 3a (two-arm A for the first pair; '
          'sam_multi_dual_a.py)', flush=True)
    defaults = [('--fine-roi', ()), ('--match-rotation', ('--no-match-rotation',)),
                ('--enable-execute', ('--plan-only',))]
    if '--plan-only' not in base.sys.argv:
        defaults.append(('--auto-fine', ('--no-auto-fine', '--auto-left-fine',
                                        '--no-auto-left-fine')))
    for flag, alternatives in defaults:
        if flag not in base.sys.argv and not any(a in base.sys.argv for a in alternatives):
            base.sys.argv.insert(1, flag)
    sam.SAMYawApp = DualAApp
    base.install_abort_key()
    sam.SKIP_SAM = MULTI.seg == 'yolo'
    sam.TOP_WINDOW = 'Top view | objects, case, pick order'
    sam.main(max_state_change_deg=3.0, pause_key=True)
