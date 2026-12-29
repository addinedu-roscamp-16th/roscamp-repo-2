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
R1 (user 12-07 (나) + 1차, docs/구간_정의.md): only C holds the basket. The B return runs in its
own worker slot; when the returning arm's measured joints move > RETURN_MOVED_DEG off pre_place
(its lane goal passed the gate and the Pi moves) the basket is free and the next arm's B enter
starts. The gate checks that enter against the return's remaining path (overlap -> it waits).
The returning arm stays 'placing' (no new pick) until its return worker ends.
Logs: R1 RETURN SLOT, R1 BASKET FREE, R1 RETURN DONE, R1 RETURN FAILED.
Logs: DUAL A PAIR START, DUAL A: ... waiting for ..., DUAL A: both approaches sent, DUAL A PAUSE
"""
import copy
import json
import math
import os
import signal
import subprocess
import time

from sam_multi_scan import base, sam, MULTI
from sam_multi_lane import LaneApp
from pair_check import PairChecker
from reach_check import reach_of


# 12-17 user (docs/설계안_A_일꾼_미리띄우기_2026-12-17.md): A plan/execute workers started when
# the scan's see_center return starts; they connect, then wait for their go file.
A_IDLE_WAIT_S = 100.0        # same as the scan's idle worker (sam_multi_scan.IDLE_RETRY_MIN_S)
A_IDLE_SCRIPT = base.HERE.parent / 'moveit_pick' / 'move_dual_sam_yaw_real_idle.py'
A_LANE_SCRIPT = 'move_dual_sam_yaw_real_lane.py'
# 12-17 user: the fine/grasp worker server (move_right_sam_yaw.py, one per arm) restarts after a
# code change, 15 min idle or 60 steps; the first step then waited 2.7-5 s for ROS. Warm it up here.
FINE_WORKER = base.HERE.parent / 'moveit_pick' / 'move_right_sam_yaw.py'


def b_return_flag(arm):
    """12-07 18:54 (user (가)): exists while the arm's B return runs in the R1 slot, so the
    other arm's B enter worker (right_place_trial/lane_case_dual.py, same path) knows it is
    returning even off its stored path (lift-rotate-lower)."""
    return base.Path.home() / '.cache' / f'jetcobot_b_return_{arm}'


def b_return_plan(arm):
    """12-16 (user "응"): the B return worker writes which path it runs and how far it is
    (lane_case_dual.b_return_plan, same path); deleted with the flag."""
    return base.Path.home() / '.cache' / f'jetcobot_b_return_plan_{arm}'


def b_enter_flag(arm):
    """12-16 (aside): made by the B enter worker while the other arm's B return stands
    aside for it (lane_case_dual.b_enter_flag, same path); deleted when that worker exits."""
    return base.Path.home() / '.cache' / f'jetcobot_b_enter_{arm}'


for _arm in ('left', 'right'):       # a flag left by a stopped app is stale
    b_return_flag(_arm).unlink(missing_ok=True)
    b_return_plan(_arm).unlink(missing_ok=True)
    b_enter_flag(_arm).unlink(missing_ok=True)


# 12-07 user (매칭 (가), "해보고 안 나아지면 되돌림"): stereo-matched points come only from the
# textured band of the top, so the fitted top was 6-14 mm wide and real bars were dropped as
# "unstable or implausible footprint dimensions" (15 of 39 unmatched today). Lower bounds only;
# upper bounds, class match, epipolar and pair score checks unchanged. Revert: delete these lines.
base.PERCEPTION_SETTINGS.length_range_m = (0.020, base.PERCEPTION_SETTINGS.length_range_m[1])
base.PERCEPTION_SETTINGS.width_range_m = (0.005, base.PERCEPTION_SETTINGS.width_range_m[1])

# 12-07 user ("둘 다 고치자", 15:26 left fine stop): the 12-04 rule (a joint stream gap waits up
# to STALE_WAIT_S for a new message) was skipped when the sample turned > 1.5 s old during the
# 1 s left/right time-alignment wait inside snapshot(): it raised "joints are stale" at once.
# Here (dual A app only): that error -> snapshot() once more, which does the 6 s wait.
_ORIGINAL_SNAPSHOT = sam.LivePoses.snapshot


def _snapshot_with_stale_wait(self):
    try:
        return _ORIGINAL_SNAPSHOT(self)
    except RuntimeError as exc:
        if 'joints are stale' not in str(exc):
            raise
        print(f'JOINTS: {exc} after the time-alignment wait; waiting as for any gap.', flush=True)
        return _ORIGINAL_SNAPSHOT(self)


sam.LivePoses.snapshot = _snapshot_with_stale_wait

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
    'mentos_search_done', 'mentos_search_pending', 'mentos_seen_detection', 'mentos_still',
    'auto_execute_pending',   # 3a: each arm's plan auto-executes its own approach
    'fine_stop_pending',      # 12-07: a fine stop is paused in the arm that set it (was shared:
                              # the right arm's stop was taken by the left arm's turn)
    'fine_wait')              # 12-07 timing log only (auto_fine.py TIME fine wait)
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

    def reset(self, *args, **kwargs):
        # 12-09 fix: R cleared only the current arm's bundle; the other arm kept its last
        # active_object, so a later P / set_pause(true) / forced PAUSED while idle wrote
        # recovery.json into multi_folder=None and the app died. Clear the other arm's object
        # too (not while its worker still runs).
        result = super().reset(*args, **kwargs)
        if result is not False and not getattr(self, '_keep_queue', False):
            for arm, lane in self._lanes.items():
                child = lane.get('motion_child')
                if arm == self._lane or (child is not None and child.poll() is None):
                    continue
                for name in ('active_object', 'active_arm', 'exec_retry', 'auto_execute_pending'):
                    if name in lane:
                        lane[name] = self.FRESH[name]
        return result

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
    pair_warmed = False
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
        else:
            self._reach_from_pair_ik(objects)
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
                # 12-07 11:04: one object left -> LaneApp's one-arm branch ignores the counts
                # (picked a 3rd Mentos for 2 Mentos + 1 chocolate). Drop kinds with none left.
                rest = [o for o in rest if need.get(o.get('class_name'), 0) > 0]
            # 12-09 H-11: nothing left after the pair -> pair only (min([]) crashed the app).
            queue = (super()._order_by_side(rest, assignments[2:])
                     if assignments[2:] and rest else [])
        finally:
            self.fleet_goal = goal
        queue = [dict(pair[0], assigned_arm='left', dual_pair=True),
                 dict(pair[1], assigned_arm='right', dual_pair=True)] + queue
        print(f'DUAL A QUEUE: pair L={pair[0]["id"]} R={pair[1]["id"]} first, then '
              f'{[o["id"] for o in queue[2:]]}', flush=True)
        return queue

    def _fleet_held_classes(self):
        """12-09 H-10: active_object / preview_file are per arm, so the base counted only the
        current arm's descending item. Count both arms; held_jobs (shared) once."""
        current = self._lane
        held = super()._fleet_held_classes()
        base = len([job for job in self.held_jobs if not job.get('fleet_released')])
        for side in ('left', 'right'):
            if side == current or not self._lanes[side]:
                continue    # 12-10: an arm never used since start has no state (AttributeError)
            self._lane = side
            try:
                held += super()._fleet_held_classes()[base:]
            finally:
                self._lane = current
        return held

    def _reach_from_pair_ik(self, objects):
        """12-09 user (가): an arm the pair check found no IK for (cached, nothing new solved)
        does not take that object when the other arm reaches it (16:37 left took object_2 with
        a 272 deg move and grazed the right gripper). Both arms without IK: unchanged."""
        cache = getattr(self.pair_checker, '_ik_cache', None) or {}
        for obj in objects:
            none = {side for side in ('left', 'right') if cache.get((side, obj['id'])) == []}
            if len(none) != 1:
                continue
            reach = reach_of(obj)
            for side, other in (('left', 'right'), ('right', 'left')):
                if none == {side} and reach[side] and reach[other]:
                    reach[side] = False
                    print(f'REACH {obj["id"]}: {other} only (pair check: {side} IK none).', flush=True)

    def _pair_checker(self):
        if self.pair_checker is None:
            self.pair_checker = PairChecker(self.args.above_mm, self.args.tcp_closing_axis,
                                            self.args.yaw_offset_deg)
        return self.pair_checker

    def _warm_pair_check(self):
        """12-07 user (가): once, while idle, before the first scan (see PairChecker.warm)."""
        if self.pair_warmed or self._scanning() or self.queue_started:
            return
        self.pair_warmed = True
        try:
            took = self._pair_checker().warm()
            print(f'PAIR CHECK: MoveIt services connected ({took:.2f} s).', flush=True)
        except Exception as exc:  # noqa: BLE001 (the first real check connects as before)
            print(f'PAIR CHECK: warm-up failed ({type(exc).__name__}: {exc}).', flush=True)

    def _find_pair(self, pool):
        self._pair_checker()
        goal = self.fleet_goal
        quota = dict(goal['need_by']) if goal is not None else None
        # 12-07 17:30 (user "동시에 잡을 수 있으면 잡아"): any zone. Before: left zone + right
        # zone only, and a bar seen from see_center is 'center' even on the right side.
        # 12-07 17:52 (user): for the pair each arm's own zone first (centre-first is the order
        # without a pair); then the rest in the arm's usual order.
        # 12-10: finger on a neighbour (finger_clearance) -> after every clear object
        lefts = sorted(self._arm_order([o for o in pool if reach_of(o)['left']], 'left'),
                       key=lambda o: (bool(o.get('finger_blocked')), o.get('zone') != 'left'))
        rights = sorted(self._arm_order([o for o in pool if reach_of(o)['right']], 'right'),
                        key=lambda o: (bool(o.get('finger_blocked')), o.get('zone') != 'right'))
        started = time.monotonic()
        for left in lefts:
            for right in rights:
                if right['id'] == left['id']:
                    continue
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
        t_pair = time.monotonic()      # 12-17 user: time log only
        try:
            super().start_next_object()
            print(f'TIME A start {head["assigned_arm"]} (first of the pair): '
                  f'{time.monotonic()-t_pair:.2f} s', flush=True)
            if not self.queue or self.queue[0] is head or self.motion_child is None:
                self.dual = None          # first arm did not start; retried as before
                return
            second = self.queue[0]
            if not second.get('dual_pair'):
                self.dual = None
                return
            first_arm = self._lane
            self._use_lane(second['assigned_arm'], force=True)
            t_second = time.monotonic()
            super().start_next_object()
            print(f'TIME A start {second["assigned_arm"]} (second of the pair): '
                  f'{time.monotonic()-t_second:.2f} s, {time.monotonic()-t_pair:.2f} s after the '
                  'first began', flush=True)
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

    # ---------------------------------------------- 12-17 A workers started early
    def _a_idle(self):
        return self.__dict__.setdefault('_a_idle_workers', {})   # (arm, 'plan'|'exec') -> entry

    def _a_idle_maybe_start(self):
        scan = getattr(self, 'scan', None)
        if not scan or scan.get('moving_to') != 'center' or scan.get('a_idle'):
            return
        scan['a_idle'] = True
        if self._estop_refuse('A idle workers', quiet=True):
            return
        self._a_idle_stop('new scan')
        self._a_idle_folder = scan['folder']
        stamp = base.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        for arm in ('left', 'right'):
            for kind in ('plan', 'exec'):
                self._a_idle_spawn(arm, kind)
        print(f'A IDLE: {len(self._a_idle())} workers started with the see_center return '
              f'(connect now, wait for go); logs in {scan["folder"]}', flush=True)
        self._fine_warmup(scan['folder'], stamp)

    def _a_idle_spawn(self, arm, kind):
        folder = self._a_idle_folder
        # 12-17 user: every A (not only the scan's first) uses one -> a new one replaces a used
        # one; unique go file and node name (11-20: two nodes with one name lost replies).
        self._a_idle_count = n = getattr(self, '_a_idle_count', 0) + 1
        go = folder / f'.a_idle_go_{arm}_{kind}_{n}'
        go.unlink(missing_ok=True)
        stamp = base.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        path = folder / f'a_idle_{arm}_{kind}_{n}_{stamp}.log'
        log = path.open('w')
        env = dict(os.environ, JETCOBOT_COORD_NODE=f'dual_arm_coordinator_{arm}_idle{kind}{n}')
        try:
            child = subprocess.Popen(
                [str(self.args.motion_python), str(A_IDLE_SCRIPT), '--go-file', str(go),
                 '--wait-s', str(A_IDLE_WAIT_S)],
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=env)
        except Exception as exc:
            log.close()
            print(f'A IDLE: {arm} {kind} worker not started ({exc}); starts as before.',
                  flush=True)
            return
        self._a_idle()[arm, kind] = {'child': child, 'log': log, 'go': go, 'path': path}
        return child

    def _fine_warmup(self, folder, stamp):
        """12-17 user: ask both arms' fine worker servers to get ready (no motion)."""
        for arm in ('left', 'right'):
            path = folder / f'fine_warmup_{arm}_{stamp}.log'
            try:
                with path.open('w') as log:
                    subprocess.Popen([str(self.args.motion_python), str(FINE_WORKER),
                                      '--warmup', '--arm', arm],
                                     stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     start_new_session=True)
            except Exception as exc:
                print(f'FINE WARMUP: {arm} not started ({exc}); first fine step as before.',
                      flush=True)
                continue
            print(f'FINE WARMUP: {arm} worker server getting ready; log={path}', flush=True)

    def _a_idle_stop(self, why):
        workers = self._a_idle()
        if not workers:
            return
        for (arm, kind), entry in list(workers.items()):
            child = entry['child']
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGTERM)
                    child.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    print(f'A IDLE: {arm} {kind} worker {child.pid} exit unconfirmed ({exc}).',
                          flush=True)
            entry['log'].close()
        print(f'A IDLE: unused workers ended ({why}): '
              f'{", ".join(f"{a} {k}" for a, k in workers)}', flush=True)
        workers.clear()

    # 12-17 user: time log only (where an A start spends its time)
    def _wait_arms_still(self, *args, side=None, **kwargs):
        started = time.monotonic()
        # 12-17 user (docs/설계안_팔정지확인_줄이기_2026-12-17.md): the samples already received
        # show the arm(s) still -> no new 1.5 s wait. Otherwise, and for require_new_samples, as before.
        if not kwargs.get('require_new_samples') and self._recent_still(side):
            print(f'TIME A start {side or "both"}: arms-still wait 0.00 s (recent samples still)',
                  flush=True)
            return True
        result = super()._wait_arms_still(*args, side=side, **kwargs)
        print(f'TIME A start {side or "both"}: arms-still wait {time.monotonic()-started:.2f} s '
              f'(still={result})', flush=True)
        return result

    STILL_SAMPLES = 3          # distinct messages, ~1 s at 2 Hz
    STILL_SPAN_S = 0.5         # first to last received at least this far apart
    STILL_MAX_AGE_S = 1.5      # every one received within this (same as the stale limit)
    STILL_TOL_DEG = 0.3        # neighbour difference (same as _wait_arms_still)

    def _recent_still(self, side):
        live = getattr(self, 'live_poses', None)
        if live is None:
            return False
        live.poll()
        history = getattr(live, 'history', {})
        now = time.monotonic()
        for arm in ((side,) if side else ('left', 'right')):
            rows = history.get(arm, [])[-self.STILL_SAMPLES:]
            if len(rows) < self.STILL_SAMPLES:
                return False
            if any(now - received > self.STILL_MAX_AGE_S for received, _, _ in rows):
                return False
            if len({stamp for _, stamp, _ in rows}) < len(rows):
                return False             # the same Pi message twice
            if rows[-1][0] - rows[0][0] < self.STILL_SPAN_S:
                return False
            for (_, _, a), (_, _, b) in zip(rows, rows[1:]):
                if max(abs(math.degrees(a[n] - b[n])) for n in a) > self.STILL_TOL_DEG:
                    return False
        return True

    def _write_object_target(self, *args, **kwargs):
        started = time.monotonic()
        result = super()._write_object_target(*args, **kwargs)
        print(f'TIME A start: target file {time.monotonic()-started:.2f} s', flush=True)
        return result

    def _finish_operator_abort(self, returned):
        # 12-17 user: the abort reset only the current arm's A state; 17:24 the next order's
        # left start found the old order's phase there ("Select the object after a successful
        # stereo match") -> PLAN pause. Both arms are at see_center now: the other arm starts
        # fresh like its first use (copy of the current arm + FRESH, _use_lane).
        result = super()._finish_operator_abort(returned)
        if returned:
            for arm, lane in self._lanes.items():
                child = lane.get('motion_child') if lane else None
                if arm != self._lane and lane and (child is None or child.poll() is not None):
                    self._lanes[arm] = {}
                    print(f'ABORT: {arm} A state cleared too.', flush=True)
            self.dual = None
        return result

    def _fleet_estop(self, command):
        result = super()._fleet_estop(command)
        self._a_idle_stop('ESTOP')
        return result

    def _spawn_motion_worker(self, cmd, logpath):
        kind = 'exec' if '--execute-saved-plan' in cmd else 'plan'
        entry = (self._a_idle().pop((self._lane, kind), None)
                 if self.execute_phase == 'approach' and base.Path(cmd[1]).name == A_LANE_SCRIPT
                 else None)
        if entry is not None:
            child = entry['child']
            if child.poll() is None:
                go = entry['go']
                tmp = go.with_name(go.name + '.tmp')
                tmp.write_text(json.dumps({'argv': [str(c) for c in cmd[2:]], 'log': str(logpath)}))
                tmp.replace(go)
                entry['log'].close()
                print(f'A IDLE: using the {self._lane} {kind} worker {child.pid} (connected '
                      f'already); before go: {entry["path"]}', flush=True)
                # 12-17 user: the next A of this arm gets one ready too (while items remain).
                if self.queue and getattr(self, '_a_idle_folder', None) is not None:
                    new = self._a_idle_spawn(self._lane, kind)
                    if new is not None:
                        print(f'A IDLE: new {self._lane} {kind} worker {new.pid} for the next A.',
                              flush=True)
                return child
            entry['log'].close()
            print(f'A IDLE: {self._lane} {kind} worker ended (exit={child.returncode}); '
                  f'starting one as before; log={entry["path"]}', flush=True)
        return super()._spawn_motion_worker(cmd, logpath)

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

    def _abort_workers_running(self):
        # 12-17 user: Enter waits for every arm's workers (both A lanes, B returns).
        if super()._abort_workers_running():
            return True
        for arm, lane in self._lanes.items():
            child = lane.get('motion_child') if arm != self._lane and lane else None
            if child is not None and child.poll() is None:
                return True
        return any(run['child'].poll() is None for run in self._return_runs().values())

    def _poll_abort_pending(self):
        pass                      # once per poll, outside the lane loop (below)

    def poll_motion(self):
        if self.abort_pending:
            super()._poll_abort_pending()
        self._a_idle_maybe_start()
        self._warm_pair_check()
        self._poll_returns()
        for arm in ('left', 'right'):
            self._next_pick_on_return(arm)
        self._each_lane(super().poll_motion)
        self._dual_tick()

    # 12-17 user (docs/설계안_복귀즉시_다음집기_2026-12-17.md): an arm idle at see_center
    # (B return done, item skipped, or not used yet) starts the next item it reaches at
    # once; the other arm in A -> only when the pair check is OK. Was: only the base idle
    # start (one condition set, 16:55 3rd item never started).
    NEXT_PICK_RETRY_S = 0.5

    def _peer_in_a(self, arm):
        """12-19 user: the other arm owns a pick slot (in A until lifted to see_center height)."""
        owners = getattr(self.work, 'owners', None)
        peer = _other(arm)
        return peer in owners if owners is not None else self.work.pick_owner == peer

    def _next_pick_wait(self, arm, reason):
        said = self.__dict__.setdefault('_next_pick_said', {})
        if said.get(arm) != reason:
            said[arm] = reason
            print(f'NEXT PICK {arm}: waiting ({reason})', flush=True)

    def _next_pick_on_return(self, arm):
        if (not self.queue_started or not self.queue or self.dual is not None or
                self.operator_paused or self.work.stopped or self._scanning()):
            return
        if self.work.arms.get(arm) not in ('idle', 'pick_waiting') or self._lane_busy(arm):
            return
        if arm in self._return_runs() or any(job['arm'] == arm for job in self.held_jobs):
            return
        if self.bg is not None and self.bg.get('arm') == arm:
            return                    # its background plan is adopted as before
        retry = self.__dict__.setdefault('_next_pick_retry', {})
        if time.monotonic() < retry.get(arm, 0.0):
            return
        retry[arm] = time.monotonic() + self.NEXT_PICK_RETRY_S
        pick = next((o for o in self.queue if o.get('assigned_arm') == arm), None)
        if pick is None:
            # 12-17 18:08: not an item this arm already failed to plan (it went back and forth
            # 13 times: plan failure -> other arm, NEXT PICK -> this arm again).
            pick = next((o for o in self.queue if reach_of(o).get(arm)
                         and arm not in o.get('plan_failed_arms', ())), None)
        if pick is None:
            self._next_pick_wait(arm, 'nothing left it reaches')
            return
        peer = _other(arm)
        peer_obj = self._lanes.get(peer, {}).get('active_object') if self._lanes.get(peer) else None
        owners = getattr(self.work, 'owners', None)
        in_a = peer in owners if owners is not None else self.work.pick_owner == peer
        if in_a and peer_obj is None:
            self._next_pick_wait(arm, f'{peer} holds the pick slot')
            return
        # 12-19 user: an item that failed while the other arm was in A is picked alone, and
        # nothing starts beside an arm that picks such an item.
        if in_a and (pick.get('single_only') or peer_obj.get('single_only')):
            self._next_pick_wait(arm, f'{peer} in A with {peer_obj["id"]}; single only '
                                      f'({pick["id"] if pick.get("single_only") else peer_obj["id"]})')
            return
        if in_a:
            left, right = (pick, peer_obj) if arm == 'left' else (peer_obj, pick)
            ok, reason = self._pair_checker().check(left, right, self._object_type_of(left),
                                                    self._object_type_of(right))
            if not ok:
                self._next_pick_wait(arm, f'{peer} in A with {peer_obj["id"]}; pair check NO '
                                          f'for {pick["id"]}: {reason}')
                return
        if pick.get('assigned_arm') != arm:
            print(f'NEXT PICK {arm}: takes {pick["id"]} (was {pick.get("assigned_arm")}; '
                  f'{arm} reaches it too)', flush=True)
            pick['assigned_arm'] = arm
        self.queue.remove(pick)
        self.queue.insert(0, pick)
        self.__dict__.setdefault('_next_pick_said', {}).pop(arm, None)
        print(f'NEXT PICK {arm}: {pick["id"]} now ({peer} '
              f'{"in A, pair check OK" if in_a else self.work.arms.get(peer)})', flush=True)
        self._use_lane(arm, force=True)
        self.work.allow_second = in_a
        try:
            self.start_next_object()
        finally:
            self.work.allow_second = False

    def maybe_auto_fine(self):
        return self._each_lane(super().maybe_auto_fine)

    def maybe_auto_grasp(self):
        # 12-05 14:33 run: the main loop calls this too; only the last-polled arm grasped,
        # the other arm waited ~25 s after its fine was OK.
        return self._each_lane(super().maybe_auto_grasp)

    ARM_CAMERA_WINDOW = 'Arm camera | {} arm'

    def approach_camera_frame(self):
        """12-16 user: one window per arm, open only while that arm does A, named and
        labelled with the arm (was: 'Approach camera' for the left or only arm plus a
        ' | RIGHT' window that stayed open)."""
        shown = self.__dict__.setdefault('_arm_camera_windows', set())
        me = self._lane
        try:
            for arm in ('left', 'right'):
                name = self.ARM_CAMERA_WINDOW.format(arm.upper())
                frame = None
                if self._lane_busy(arm):
                    self._lane = arm
                    frame = super().approach_camera_frame()
                if frame is None:
                    if arm in shown:
                        shown.discard(arm)
                        try:
                            base.cv2.destroyWindow(name)
                        except Exception:
                            pass
                    continue
                frame = frame.copy()
                text = f'{arm.upper()} ARM CAMERA'
                for color, width in (((0, 0, 0), 5), ((255, 255, 255), 2)):
                    base.cv2.putText(frame, text, (10, frame.shape[0] - 14),
                                     base.cv2.FONT_HERSHEY_SIMPLEX, .9, color, width)
                base.cv2.imshow(name, frame)
                shown.add(arm)
        finally:
            self._lane = me
        return None              # the base 'Approach camera' window is not used here

    # ---------------------------------------------- Q2: one arm fails -> both stop
    def pause_motion(self, reason='operator pressed P', *, stage=None, retry_fine=False):
        self._a_idle_stop(f'pause: {reason}')
        me = self._lane
        peer = _other(me)
        # 12-07 fix 3: the other arm failed without moving (pick plan, or B enter before any
        # goal was sent) -> a running B return goes on to see_center (not interrupted).
        no_motion = (not str(reason).startswith(('operator pressed', 'fleet ')) and
                     (stage == 'PLAN' or (stage == 'STAGE2_ENTER' and not self._enter_sent)))
        self._keep_returns = no_motion
        returning = (not no_motion and
                     any(run['child'].poll() is None for run in self._return_runs().values()))
        try:
            result = super().pause_motion(reason, stage=stage, retry_fine=retry_fine)
        finally:
            self._keep_returns = False
        if returning:
            # R1: base only looks at place_child / motion_child; a running B return may have
            # sent a Pi goal too -> same latch handling (fleet shows it, self-recovery resets).
            self.fleet_gate_latched = True
            if self.self_recovery is not None:
                self.self_recovery['need_reset'] = True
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
        # 12-10: also when the item was found dropped at pre_place (grip check, B return next)
        if (MULTI.concurrent_pick_place and stage == 'STAGE2_ENTER' and
                child.returncode in (0, base.GRIP_DROPPED_EXIT) and self.held_jobs):
            arm = self.held_jobs[0]['arm']
            # 12-21 (O-20261219-0004): this method was shadowed by a second _finish_custom
            # (12-16, B enter flags) and never ran; only LaneApp's release ran (pick_owner ==
            # this arm), which misses this arm while the other arm is in A on its lane ->
            # the slot stayed, a later B return failure paused this arm too (pick_owner) and
            # U left it PAUSED, no fleet result. B entry done = this arm's A is over.
            if arm in self.work.owners:
                self.work.release(arm)
                print(f'STATE PICK RELEASED by {arm.upper()}: reached pre_place (B entry done)',
                      flush=True)
        if stage == 'STAGE2_ENTER':
            # 12-16 (aside): one B enter at a time (the basket), so both flags may go.
            for side in ('left', 'right'):
                b_enter_flag(side).unlink(missing_ok=True)
        return super()._finish_custom(child, stage)

    # B worker (12-05 (가)): lane_case_dual.py = lane_case.py + B enter as a lane goal.
    def _map_place_script(self, script):
        script = super()._map_place_script(script)
        return script.with_name('lane_case_dual.py') if script.name == 'lane_case.py' else script

    def _launch_worker(self, stage, script, args, folder):
        if stage == 'STAGE2_ENTER':
            self._enter_sent = False
        script = base.Path(script)
        if script.name in ('coordinated_right_case.py', 'lane_case.py'):
            script = script.with_name('lane_case_dual.py')
        return super()._launch_worker(stage, script, args, folder)

    # ---------------------------------------------- R1 (12-07): basket free when B return starts
    RETURN_MOVED_DEG = 3.0   # measured joints shake ~0.5 deg at rest (12-03); 3 deg = really moving

    def _return_runs(self):
        return self.__dict__.setdefault('_r1_runs', {})      # arm -> running B return

    def _return_failed(self):
        return self.__dict__.setdefault('_r1_failed', {})    # arm -> job (basket already free)

    def _arm_now(self, arm):
        try:
            _, joints, _ = self.live_poses.snapshot()
        except RuntimeError:
            return None
        return {n: v for n, v in self._joint_dict(joints).items() if n.startswith(f'{arm}_')}

    def _continue_place(self, job, stage, released=False):
        super()._continue_place(job, stage)
        if not (MULTI.concurrent_pick_place and stage == 'STAGE2_RETURN' and
                self.place_child is not None):
            return
        arm = job['arm']
        self._return_runs()[arm] = {
            'job': job, 'child': self.place_child, 'reader': self.place_log_reader,
            'writer': self.place_log_writer, 'start': self._arm_now(arm), 'released': released}
        b_return_flag(arm).parent.mkdir(parents=True, exist_ok=True)
        b_return_flag(arm).touch()
        print(f'R1 RETURN SLOT: {arm} B return worker {self.place_child.pid} runs in its own slot; '
              + ('basket already free.' if released else
                 'basket is freed now (12-16: the next B enter starts with this return).'),
              flush=True)
        self.place_child = self.place_stage = None
        self.place_log_reader = self.place_log_writer = None
        if not released:
            # 12-16 user: the other arm's B enter (see_center -> pre_place) goes together with
            # this B return (pre_place -> see_center); was: after this arm moved 3 deg.
            self._release_basket(arm, 'goes')

    def _release_basket(self, arm, why):
        run = self._return_runs()[arm]
        run['released'] = True
        if run['job'] in self.held_jobs:
            self.held_jobs.remove(run['job'])
        if self.work.basket_owner == arm:
            self.work.basket_owner = None
        print(f'R1 BASKET FREE: {arm} B return {why}; the next placement may start '
              '(stored B paths: no arm-to-arm check, 12-16).', flush=True)
        if self.held_jobs and self.place_child is None and not self.operator_paused:
            job = self.held_jobs[0]
            try:
                self._start_place(job)
            except Exception as exc:
                self.pause_motion(f'{job["arm"]} placement start failed: {exc}', stage='STAGE2_ENTER')

    def _poll_returns(self):
        runs = self._return_runs()
        for arm in list(runs):
            run = runs[arm]
            text = run['reader'].read()
            if text:
                print(text, end='', flush=True)
            if not run['released']:
                now = self._arm_now(arm)
                if now is not None and run['start'] is None:
                    run['start'] = now
                elif now is not None:
                    moved = max(abs(math.degrees(now[n] - run['start'][n])) for n in run['start'])
                    if moved > self.RETURN_MOVED_DEG:
                        self._release_basket(arm, f'moving ({moved:.1f} deg off pre_place)')
            code = run['child'].poll()
            if code is None:
                continue
            rest = run['reader'].read()
            if rest:
                print(rest, end='', flush=True)
            run['reader'].close()
            run['writer'].close()
            del runs[arm]
            b_return_flag(arm).unlink(missing_ok=True)
            b_return_plan(arm).unlink(missing_ok=True)
            print(f'STATE STAGE2_RETURN ({arm}) worker exit={code}', flush=True)
            if code != 0:
                self._return_failed_now(arm, run, f'STAGE2_RETURN worker exit={code}')
                continue
            if not run['released']:
                self._release_basket(arm, 'finished')
            if self.work.arms.get(arm) == 'placing':
                self.work.arms[arm] = 'idle'
            print(f'R1 RETURN DONE: {arm} at see_center.', flush=True)
            if (self.queue_started and not self.queue and not self.held_jobs and not runs and
                    self.place_child is None and self.motion_child is None and
                    self.active_arm is None):
                self.queue_started = False
                self.status = f'ALL {self.queue_total} OBJECTS DONE - R NEW CAPTURE'
                self.auto_reset_pending = True
                print(self.status, flush=True)

    def _return_failed_now(self, arm, run, reason):
        # Not freed yet: the job is still in held_jobs (stage STAGE2_RETURN, not ok) and the
        # old U (_recover_place) runs the return again. Freed: kept here for U.
        if run['released']:
            self._return_failed()[arm] = run['job']
        print(f'R1 RETURN FAILED: {arm} ({reason}); basket '
              f'{"already free" if run["released"] else "still held"}.', flush=True)
        if not self.work.stopped and self.work.arms.get(arm) != 'paused':
            self.work.pause(arm, reason)
        if not self.operator_paused:
            self.pause_motion(reason, stage='STAGE2_RETURN')

    def _schedule_self_recovery(self, reason, need_reset=False):
        failed = self._return_failed()
        if self.recovery is not None or self.held_jobs or not failed:
            return super()._schedule_self_recovery(reason, need_reset=need_reset)
        # Same as the base for a failed B return (it used to be held_jobs[0]).
        if str(reason).startswith(('operator pressed', 'fleet ')):
            return
        key = f'place/{next(iter(failed))}/STAGE2_RETURN'
        used = self.self_recovery_used.get(key, 0)
        if used >= base.SELF_RECOVERY_MAX:
            print(f'STATE: self-recovery {base.SELF_RECOVERY_MAX}/{base.SELF_RECOVERY_MAX} used '
                  f'for {key}; waiting for the operator / fleet.', flush=True)
            return
        self.self_recovery_used = dict(self.self_recovery_used, **{key: used + 1})
        self.self_recovery = {'n': used + 1, 'at': time.monotonic() + 1.0, 'state': 'PLACING',
                              'key': key, 'reason': str(reason), 'need_reset': bool(need_reset)}
        print(f'STATE: self-recovery {used + 1}/{base.SELF_RECOVERY_MAX} (U) for {key}.',
              flush=True)

    def _returns_running(self):
        return any(run['child'].poll() is None for run in self._return_runs().values())

    def _poll_self_recovery(self):
        if self.operator_paused and self._returns_running():
            return       # fix 3: a kept B return is still moving; U after it (no attempt used)
        ran = self.self_recovery is not None and self.operator_paused
        result = super()._poll_self_recovery()
        if ran and self.self_recovery is None and not self.operator_paused:
            # 12-17 user: the base U turns auto-execute back on for the current arm only;
            # 17:25 the pair's left plan then waited for E and the right waited for the left.
            value = bool(self.queue_auto_started or MULTI.auto_execute)
            for arm, lane in self._lanes.items():
                if (arm == self._lane or not lane or lane.get('active_arm') is None or
                        lane.get('auto_execute_pending') or not value):
                    continue
                if lane.get('motion_stage') == 'PLAN' or lane.get('motion_child') is None:
                    lane['auto_execute_pending'] = True
                    print(f'STATE: self-recovery: {arm} plan executes by itself too.', flush=True)
        return result

    def recover_fine(self, recovery, **kwargs):
        # 12-07 user (나): a fine retry looks at the live camera, so its 120 s limit counts from
        # this object's own capture (capture_time_unix), not the first scan. The 3rd object in
        # dual A starts > 120 s after the scan, so U was always refused ("product capture
        # expired"). Other recoveries keep the scan time.
        saved = self.multi_capture_time
        own = getattr(self, 'capture_time_unix', None)
        if own is not None and saved is not None:
            self.multi_capture_time = max(saved, float(own))
        try:
            return super().recover_fine(recovery, **kwargs)
        finally:
            self.multi_capture_time = saved

    def recover_work(self):
        if self.operator_paused and self._returns_running():
            # fix 3: U (e.g. a pick re-plan resets the work state) only after the return ended.
            print('STATE: wait for the B return to reach see_center before recovery.', flush=True)
            return
        failed = self._return_failed()
        if not self.operator_paused or not failed:
            return super().recover_work()
        if (self.place_child is not None or self.motion_child is not None or
                any(run['child'].poll() is None for run in self._return_runs().values())):
            print('STATE: wait for workers to exit before recovery.', flush=True)
            return
        for arm, job in list(failed.items()):
            del failed[arm]
            self.work.arms[arm] = 'placing'
            self.work.reasons.pop(arm, None)
            print(f'STATE: U resumes {arm} B return (basket already free) -> STAGE2_RETURN',
                  flush=True)
            try:
                self._continue_place(job, 'STAGE2_RETURN', released=True)
            except (RuntimeError, OSError) as exc:
                failed[arm] = job
                self.pause_motion(f'U B return resume failed: {exc}', stage='STAGE2_RETURN')
                return
        if self.held_jobs or self.recovery is not None:
            return super().recover_work()      # the other arm's pick / placement, as before
        self.operator_paused = False
        self.auto_fine_paused = False
        self.auto_fine_reason = None
        self.status = 'B RETURN RESUMED'
        print(f'STATE: {self.status}', flush=True)

    _keep_returns = False
    _enter_sent = False

    def _on_place_output(self, stage, text):
        if stage == 'STAGE2_ENTER' and 'PHASE ' in text:
            self._enter_sent = True       # fix 3: the B enter worker sent (or is sending) a goal
        return super()._on_place_output(stage, text)

    # ---------------------------------------------- C prestart (12-07 user "미리 띄우자")
    # C (stage3_place.py) started cold after the B enter: ~3.4 s at pre_place before the
    # descent (14:46 run: process, ROS connect, service / gate / case checks). Now started when
    # the B enter starts and waiting for its go file, in its own slot (place_next is often the
    # other arm's prestarted B enter). Not taken (stop, other order) -> dropped as before.
    c_next = None

    def _start_place(self, job):
        super()._start_place(job)
        if (job.get('stage') == 'STAGE2_ENTER' and self.place_child is not None and
                self.place_stage == 'STAGE2_ENTER'):
            self._prestart_c(job)

    def _prestart_c(self, job):
        saved, self.place_next = self.place_next, None
        try:
            if self.c_next is not None:
                self.place_next, self.c_next = self.c_next, None
                self._drop_place_next('a newer C prestart')
            self._prestart_place(job, 'STAGE3_PLACE')
        finally:
            self.c_next, self.place_next = self.place_next, saved

    # ------------------------------ B enter prestart, own slot per arm (12-16 user "수정안대로")
    # The B enter worker is prestarted when the grasp starts (MultiApp.start_grasp). It used to
    # share place_next with the other arm's prestarted B return and was skipped then, so it started
    # cold after the basket was freed (12-16 10:37 run: 5.4 s setup while the left B return ended).
    def _enter_next(self):
        return self.__dict__.setdefault('_enter_next_slots', {})    # arm -> prestarted B enter

    def _prestart_place(self, job, stage):
        if stage != 'STAGE2_ENTER':
            return super()._prestart_place(job, stage)
        slots = self._enter_next()
        arm = job['arm']
        saved, self.place_next = self.place_next, slots.pop(arm, None)
        try:
            if self.place_next is not None:
                self._drop_place_next('a newer B enter prestart')
            super()._prestart_place(job, stage)
        finally:
            if self.place_next is not None:
                slots[arm] = self.place_next
            self.place_next = saved

    def _drop_enter_next(self, why, arm=None):
        slots = self._enter_next()
        for side in ([arm] if arm is not None else list(slots)):
            nxt = slots.pop(side, None)
            if nxt is None:
                continue
            saved, self.place_next = self.place_next, nxt
            try:
                self._drop_place_next(why)
            finally:
                self.place_next = saved

    def _grip_result(self, code):
        self._drop_enter_next('nothing held', self.active_arm)   # was: place_next check in base
        return super()._grip_result(code)

    def _take_place_next(self, stage, args, folder):
        arm = base.job_arm(args) if stage == 'STAGE2_ENTER' else None
        if arm is not None and arm in self._enter_next():
            slots = self._enter_next()
            saved, self.place_next = self.place_next, slots.pop(arm)
            try:
                return super()._take_place_next(stage, args, folder)
            finally:
                if self.place_next is not None:   # not taken (other folder): keep it for later
                    slots[arm] = self.place_next
                self.place_next = saved
        if stage != 'STAGE3_PLACE' or self.c_next is None:
            return super()._take_place_next(stage, args, folder)
        saved, self.place_next, self.c_next = self.place_next, self.c_next, None
        try:
            return super()._take_place_next(stage, args, folder)
        finally:
            if self.place_next is not None and self.place_next is not saved:
                self._drop_place_next('not this C')        # other arm / folder
            self.place_next = saved

    def _grip_drop_c_prestart(self, arm):
        # 12-10: the C worker prestarted at B enter start sits in c_next here.
        if self.c_next is not None and self.c_next['arm'] == arm:
            self._drop_c_next('nothing held at pre_place')
        super()._grip_drop_c_prestart(arm)

    def _drop_c_next(self, why):
        if self.c_next is None:
            return
        saved, self.place_next, self.c_next = self.place_next, self.c_next, None
        try:
            self._drop_place_next(why)
        finally:
            self.place_next = saved

    def stop_motion(self):
        self._a_idle_stop('stop requested')
        super().stop_motion()
        self._drop_c_next('stop requested')
        self._drop_enter_next('stop requested')
        if self._keep_returns and self._return_runs():
            print(f'R1: other arm failed without moving; B return of '
                  f'{"/".join(self._return_runs())} goes on.', flush=True)
            return
        for arm, run in self._return_runs().items():
            child = run['child']
            if child.poll() is None:
                print(f'Requesting {arm} B return worker cancellation.', flush=True)
                child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=5.)
                except subprocess.TimeoutExpired:
                    print(f'{arm} B return worker still active, PID={child.pid}.', flush=True)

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
