#!/usr/bin/env python3
"""Three-zone scan + B return as lane goal + YOLO fine detection (2026-11-30 copy;
pick_mult.launch.py). sam_multi_scan.py and the shared fine code are not changed.

  - Stage-2 worker: right_place_trial/lane_case.py instead of coordinated_right_case.py
    (B return per arm; needs the PC system with lane_path_goals:=true).
  - Fine alignment (chocobar): the app's YOLO-seg model (fine_yolo.YoloFineDetector)
    instead of the colour detector; same x / top-y output, same stability filter.
  - Training frames: the wrist frame the detector sees is saved at approach arrival and
    before every fine move -> ~/camera_code/dataset/auto/<arm>/ (11-30 user request).
  - Scan frames: each three-zone capture (center / left / right) saves the frozen pair
    YOLO sees, per camera -> ~/camera_code/dataset/scan/{left,right}/ (11-30 user request).
  - Fine recovery: paused before the first fine move (no fine request yet) -> U checks
    the drift against the approach arrival pose instead of failing on start_joints_rad.
  - Pick slot (12-01 user correction, docs/구간_정의.md): in concurrent mode the arm frees the
    pick slot when its B entry reaches pre_place (STAGE2_ENTER exit 0), not when it lifts the
    bar to see_center height. The other arm starts A only after that.
  - U after a failed B entry (no A running): retry the B entry holding the bar, instead of
    the missed-grasp return that opens the grippers (12-01 user request).
  - Mentos (12-01 user decision): YOLO class `mentos` -> object type `mentos_pair` (held
    object, grip, place width already exist). Fine alignment = YOLO class `mentos` with the
    old Mentos BEST / tolerances and the one-time search move. Fleet code `mentos` here only.
  - Enter = developer force abort: moved to sam_multi_real.py on 12-02 (shared with
    pick.launch.py). Here only the return differs: planned first (start_miss_return).
"""
from datetime import datetime
from pathlib import Path

import sam_multi_scan as scan
import finger_clearance
from sam_multi_scan import ScanApp, base, sam, MULTI
from fine_yolo import YoloFineDetector
from reach_check import reach_of
from left_detail import image_to_view

# 12-10: mnms top vertex BEST (px). Earlier today: x 198 / 442 (09-38-51 and its mirror), top y
# left 198 / right 183 (replaced below at 19:40).
# 12-10 user (screenshots 18-50-21 / 19-02-41, left arm): left BEST X 132 (left box) / 442
# (right box); right arm keeps 198 / 442. Both arms: vertex y 207..245 is OK.
# 12-10 20:00 user: works on the left -> right arm the same.
# 20:25 user: BEST 107 / 407, then 20:30 corrected to 167 / 467 (+-30 -> 137..197 / 437..497).
MNMS_BEST_X_CHOICES = {'left': (167.0, 467.0), 'right': (167.0, 467.0)}
MNMS_X_TOL = 30.0   # 12-10 user: +-65 (chocobar default) too wide -> +-30
MNMS_Y_RANGE = (216.0, 254.0)   # 12-10 user: 207..245, 202..240, then BEST y 235 (+-19, 20:45)
# 12-10 user: first rotate J6 until the near-vertical triangle edge is within 2 deg of vertical.
MNMS_EDGE_VERTICAL_DEG = 2.0
# J6 degrees per degree of edge tilt. Sign from geometry (J6 axis along the camera's optical
# axis); NOT confirmed on hardware: if the tilt grows after a J6 step, flip to +1.0.
MNMS_J6_PER_TILT = -1.0

DATASET = Path.home() / 'camera_code' / 'dataset' / 'auto'
SCAN_DATASET = Path.home() / 'camera_code' / 'dataset' / 'scan'
# 12-01 user approval: Mentos tops measure 44 - 48 mm long (stereo top features), below the
# chocobar minimum 50 mm -> min length 35 mm here (pick_mult only). Max / width unchanged.
base.PERCEPTION_SETTINGS.length_range_m = (0.035, base.PERCEPTION_SETTINGS.length_range_m[1])
C_PLANNED_RETURN = base.HERE.parent / 'right_place_trial' / 'trial_see_center.py'



class LaneApp(ScanApp):
    fine_saved_key = None
    fine_watch_start = None   # (preview key, arm joints at approach arrival)
    scan_zone = None
    c_step = None             # 'planned' while the C planned return runs (12-01)
    c_open_grippers = True

    # ---------------------------------------------- pick slot freed at pre_place (12-01)
    def _watch_pick_height(self):
        if MULTI.concurrent_pick_place:
            return      # no release by lift height; see _finish_custom
        return super()._watch_pick_height()

    def _finish_custom(self, child, stage):
        if (MULTI.concurrent_pick_place and stage == 'STAGE2_ENTER' and child.returncode == 0
                and self.held_jobs and self.work.pick_owner == self.held_jobs[0]['arm']):
            side = self.held_jobs[0]['arm']
            self.work.pick_owner = None
            print(f'STATE PICK RELEASED by {side.upper()}: reached pre_place (B entry done)',
                  flush=True)
        result = super()._finish_custom(child, stage)
        # 12-02 user goal: the other arm's pick was planned during this B entry -> start it
        # the moment this arm reaches pre_place.
        bg = self.bg
        if (MULTI.concurrent_pick_place and stage == 'STAGE2_ENTER' and child.returncode == 0
                and bg is not None and bg.get('pre_place') and self.work.pick_owner is None
                and self.active_arm is None and self.motion_child is None
                and not self.operator_paused):
            self.bg_waiting = True
            if bg['child'] is None:
                self._adopt_background()
            else:
                self.status = f'WAITING FOR {bg["arm"].upper()} APPROACH PLAN'
                print(f'STATE: {self.status}', flush=True)
        return result

    def _on_place_output(self, stage, text):
        """12-02: B entry planned -> plan the other arm's pick from its pre_place endpoint
        while this arm moves (same background plan as the sequential return)."""
        if not (MULTI.concurrent_pick_place and stage == 'STAGE2_ENTER' and self.held_jobs):
            return
        prefix = 'PRE_PLACE_ENDPOINT '
        for line in text.splitlines():
            if not line.startswith(prefix):
                continue
            try:
                endpoint = base.json.loads(line[len(prefix):])
            except ValueError:
                continue
            side = self.held_jobs[0]['arm']
            if self.bg is None and self.active_arm is None and self.motion_child is None:
                self._start_background_plan(side, endpoint,
                                            timing=f'while {side.upper()} moves to pre_place (B)')
                if self.bg is not None:
                    self.bg['pre_place'] = True

    def _adopt_background(self):
        pre_place = bool(self.bg and self.bg.get('pre_place'))
        result = super()._adopt_background()
        if (self.active_object is not None and
                self._object_type_of(self.active_object) in ('mentos_pair', 'mnms')):   # 12-09 mnms
            self.selected_object_type = self.args.object_type = self._object_type_of(self.active_object)
        if pre_place and self.return_settling is not None:
            # 12-02: this arm did not move (it waited at see_center), and the other arm starts C
            # now, so no wait for both arms to stand still (that is for a return). The execute
            # drift check of this arm (start_motion) stays.
            self.return_settling = None
            if self.queue_auto_started or (MULTI.auto_execute and not self.manual_restart):
                self.start_motion(execute=True)
            else:
                self.status = 'PLAN READY - E EXECUTE'
        return result

    # ---------------------------------------------- reach check before planning (12-02)
    # User decision (가): pick only bars an arm can reach, with an arm that reaches it
    # (reach_check.py grid: TCP straight down at approach and grasp height, real joint limits,
    # J1 <= 180 deg from see_center). Bars no arm reaches are not queued and not spares.
    def _queue_objects(self, objects):
        # 12-10 (12-09 user): a finger landing on a neighbour -> that object last.
        # Neighbours = every scanned object, before the reach filter.
        finger_clearance.mark(objects)
        reachable = [obj for obj in objects if any(reach_of(obj).values())]
        for obj in objects:
            reach = reach_of(obj)
            arms = [side for side in ('left', 'right') if reach[side]]
            print(f'REACH {obj["id"]}: {"+".join(arms) if arms else "NO ARM (skipped)"}',
                  flush=True)
        return super()._queue_objects(reachable)

    def _order_by_side(self, objects, assignments):
        if len(assignments) == 1:
            # One arm (spare / postponed object): the bars it reaches first.
            arm = assignments[0]
            mine = [obj for obj in objects if reach_of(obj)[arm]]
            return super()._order_by_side(mine or objects, assignments)
        # Queue: each turn's arm takes the best bar it reaches; if it reaches none, the turn
        # goes to the other arm (zone / side order unchanged inside one arm's choice).
        # 12-04 (관제 K-S1, 사용자 결정 (가)): fleet 목표면 클래스별 남은 수까지만 고른다. 종류는 섞어,
        # 차례마다 개수가 남은 종류 중 가장 알맞은 바(지금 고르는 방식 그대로).
        goal = self.fleet_goal
        quota = dict(goal['need_by']) if goal is not None else None
        remaining, queue = list(objects), []
        for arm in assignments:
            other = 'right' if arm == 'left' else 'left'
            for side in (arm, other):
                mine = [obj for obj in remaining if reach_of(obj)[side] and
                        (quota is None or quota.get(obj.get('class_name'), 0) > 0)]
                if mine:
                    best = super()._order_by_side(mine, [side])[0]
                    remaining = [obj for obj in remaining if obj['id'] != best['id']]
                    queue.append(best)
                    if quota is not None:
                        quota[best.get('class_name')] -= 1
                    break
        return queue

    def _fleet_replan_with_spare(self, code):
        # User decision (나): a plan failure takes a spare bar this arm reaches (11-26 flow).
        # No such spare: same as without spares (the failed bar goes to the other arm).
        arm = self.active_arm
        # 12-04 (관제 K-S1): spare of the failed bar's class only (per-kind counts stay right).
        cls = (self.active_object or {}).get('class_name')
        mine = [obj for obj in self.fleet_spares
                if reach_of(obj)[arm] and obj.get('class_name') == cls]
        if mine:
            ids = {obj['id'] for obj in mine}
            others = [obj for obj in self.fleet_spares if obj['id'] not in ids]
            self.fleet_spares = mine
            result = super()._fleet_replan_with_spare(code)
            self.fleet_spares = list(self.fleet_spares) + others
            return result
        print(f'FLEET: no spare {cls} bar {arm} reaches; plan failure handled as without spares.',
              flush=True)
        if self._postpone_failed_plan(code):
            return None
        if self.held_jobs or self.place_child:
            print(f'STATE: {arm} plan failed; pausing after the other arm finishes '
                  'its placement.', flush=True)
            self.fine_stop_pending = ('PLAN', f'PLAN worker exit={code}')
            return None
        self.pause_motion(f'PLAN worker exit={code}', stage='PLAN')
        return None

    # ---------------------------------------------- U after a failed B entry (12-01)
    def recover_work(self):
        job = self.held_jobs[0] if self.held_jobs else None
        # 12-04 user decision (나)(ㄱ): C failed before any motion (checkpoint still
        # at_pre_place, 11:18 a ROS reply timed out) while the other arm was picking:
        # U restarts C holding the item, then the other arm's fine again from live video.
        recovery = self.recovery
        if (self.operator_paused and job is not None and job.get('stage') == 'STAGE3_PLACE'
                and not job.get('stage_ok') and recovery is not None
                and recovery.get('arm') != job['arm'] and self._c_not_started(job)
                and self._fine_resumable(recovery)):
            print(f'STATE: C failed before any motion; U restarts {job["arm"]} C holding the item, '
                  f'then {recovery["arm"]} fine again from live video.', flush=True)
            self._recover_place()
            if self.place_child is None:
                return       # C did not start; _recover_place said why
            self.recover_fine(recovery, peer_placing=True)
            if self.recovery is not None:
                print(f'STATE: {recovery["arm"]} fine could not resume; its pick stays paused '
                      '(P, then U after checking the robot).', flush=True)
            return
        if (self.operator_paused and job is not None and job.get('stage') == 'STAGE2_ENTER'
                and not job.get('stage_ok') and self.active_object is None):
            print('STATE: B entry failed; U retries the B entry holding the item.', flush=True)
            self._recover_place()
            return
        return super().recover_work()

    def poll_motion(self):
        c_child = self.motion_child if self.c_step == 'planned' else None
        miss_child = self.motion_child if self.motion_stage == 'MISS_PLANNED' else None
        result = super().poll_motion()
        if c_child is not None and self.motion_child is None:
            self.c_step = None
            if c_child.returncode == 0:
                if self.c_open_grippers:
                    print('STATE: planned return reached see_center -> open grippers.', flush=True)
                    self._c_straight(self.c_open_grippers)
            else:
                print('STATE: planned see_center return failed -> old straight return once.',
                      flush=True)
                self._c_straight(self.c_open_grippers)
        if miss_child is not None and self.motion_child is None:
            if miss_child.returncode == 0:
                print('STATE: planned return reached see_center -> detach held, open grippers.',
                      flush=True)
            else:
                print('STATE: planned see_center return failed -> old straight return once.',
                      flush=True)
            self._miss_straight()
        return result

    # ---------------------------------------------- see_center returns: planned first (12-01)
    # User decision 12-01: returns plan with MoveIt to see_center (the other arm where it is),
    # like trial_see_center.py (C while paused). If that fails: the old straight line once.
    def _planned_reference(self):
        fixed_only = MULTI.no_table_markers and self.args.stereo_fixed_see_center
        return [] if fixed_only else ['--named-see-center']

    def start_miss_return(self):
        """U / [복구] / Enter / lock release: planned return, then the old MISS_RETURN at
        see_center (near-zero line) detaches the held object and opens both grippers."""
        if not self.operator_paused:
            return self._miss_straight()
        folder = self.preview_file.parent if self.preview_file is not None else self.multi_folder
        if folder is None:
            folder = (self.args.out_dir / 'see_center_returns' /
                      datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        print('STATE: both arms to see_center (MoveIt planned, trial_see_center.py), then '
              'open grippers. If an item is held it will be dropped there.', flush=True)
        try:
            self._launch_worker('MISS_PLANNED', C_PLANNED_RETURN,
                                ['--execute', *self._planned_reference()], folder)
        except (RuntimeError, OSError) as exc:
            print(f'STATE: cannot start the planned return ({exc}); old straight return.',
                  flush=True)
            self._miss_straight()

    def _miss_straight(self):
        return super().start_miss_return()

    def start_return_see_center(self, open_grippers=True):
        """C (not paused): planned return first, then grippers open at see_center."""
        if not self.args.enable_execute or self.queue_started or (
                self.motion_child is not None and self.motion_child.poll() is None):
            return self._c_straight(open_grippers)   # same refusals / messages as before
        out_dir = (self.args.out_dir / 'see_center_returns' /
                   datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        out_dir.mkdir(parents=True, exist_ok=True)
        logpath = out_dir / 'return_planned.log'
        try:
            self.motion_log_writer = logpath.open('w')
            self.motion_log_reader = logpath.open('r')
            self.motion_child = base.subprocess.Popen(
                [str(self.args.motion_python), str(C_PLANNED_RETURN), '--execute',
                 *self._planned_reference()],
                stdout=self.motion_log_writer, stderr=base.subprocess.STDOUT,
                start_new_session=True)
        except Exception as exc:  # noqa: BLE001 (same as the base C start)
            print(f'Could not start the planned see_center return: {exc}', flush=True)
            for f in (self.motion_log_reader, self.motion_log_writer):
                if f:
                    f.close()
            self.motion_log_reader = self.motion_log_writer = self.motion_child = None
            return self._c_straight(open_grippers)
        self.motion_stage = 'RETURN'   # same exit handling as C (reset on success)
        self.c_step, self.c_open_grippers = 'planned', open_grippers
        self.status = 'BOTH ARMS RETURNING TO SEE_CENTER (PLANNED) - S STOP'
        print(f'See-center planned return worker PID={self.motion_child.pid}, log={logpath}',
              flush=True)

    def _c_straight(self, open_grippers=True):
        return super().start_return_see_center(open_grippers=open_grippers)

    def _map_place_script(self, script):
        script = Path(script)    # 12-03: the prestarted B worker uses the same lane worker
        return script.with_name('lane_case.py') if script.name == 'coordinated_right_case.py' else script

    def _launch_worker(self, stage, script, args, folder):
        script = Path(script)
        if script.name == 'coordinated_right_case.py':
            script = script.with_name('lane_case.py')
        return super()._launch_worker(stage, script, args, folder)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.fleet is not None:
            # 12-01: fleet code mentos -> YOLO class mentos (pick_mult only; the shared
            # config/fleet_names_pending.yaml stays chocobar-only for the team test path).
            self.fleet.kinds.setdefault('mentos', 'mentos')
            self.fleet.kinds.setdefault('mnms', 'mnms')   # 12-09 user: team code = YOLO class mnms

    # ---------------------------------------------- object type per YOLO class (12-01)
    def _object_type_of(self, obj):
        # 12-09 user: YOLO class mnms -> object type mnms (pick_objects.yaml)
        return {'mentos': 'mentos_pair', 'mnms': 'mnms'}.get((obj or {}).get('class_name'), 'chocobar')

    def _write_object_target(self, obj, number, arm, joints, stamps, assumed=None):
        preview, target = super()._write_object_target(obj, number, arm, joints, stamps,
                                                       assumed=assumed)
        if target.get('object_type') and self._object_type_of(obj) in ('mentos_pair', 'mnms'):
            target['object_type'] = self._object_type_of(obj)
            preview.write_text(base.json.dumps(target, indent=2, ensure_ascii=False))
        return preview, target

    def select_object_type(self, object_type):
        if object_type == 'chocobar':   # the queue always asks for chocobar (sam_multi_real)
            object_type = self._object_type_of(self.active_object)
        return super().select_object_type(object_type)


    # ---------------------------------------------- fine detection (YOLO)
    def auto_fine_best_x_choices(self):
        # 12-10 user: both arms accept the vertex at either BEST X (mirror images), y the same.
        return MNMS_BEST_X_CHOICES[self.args.arm] if self.auto_fine_profile_type == 'mnms' else ()

    def auto_fine_j6_deg(self, detection):
        tilt = (detection or {}).get('edge_tilt_deg')
        if self.auto_fine_profile_type != 'mnms' or tilt is None or abs(tilt) <= MNMS_EDGE_VERTICAL_DEG:
            return None
        print(f'MNMS EDGE: near-vertical edge {tilt:+.1f} deg from vertical', flush=True)
        return MNMS_J6_PER_TILT * tilt

    def auto_fine_profile(self):
        # chocobar: old BEST (320, top 125); mentos_pair: old Mentos BEST X 320, Y 330,
        # X +-30, Y -40/+40 and StableCoords (left_mentos_detail.py, 11-18).
        # TODO(12-01): Y 330 was the top of the pink band (colour detector); fine_yolo y is the
        # mask top (cap included), so it is off by the cap length. Re-set Y from the first
        # close-up Mentos photos.
        profile = super().auto_fine_profile()
        if self.auto_fine_profile_type == 'mnms':
            # 12-10 user: BEST = top vertex (left: screenshot 09-38-51, right: mirrored);
            # X / Y tolerance the same as chocobar.
            low, high = MNMS_Y_RANGE     # 12-10 user (가): y range; x tolerance MNMS_X_TOL
            profile = (MNMS_BEST_X_CHOICES[self.args.arm][0], (low + high) / 2, MNMS_X_TOL,
                       (high - low) / 2, (high - low) / 2)
        fine_class = {'chocobar': 'chocolate_bar', 'mentos_pair': 'mentos', 'mnms': 'mnms'}.get(
            self.auto_fine_profile_type)
        if (fine_class and self.yolo is not None and
                getattr(self.auto_fine_detector, 'fine_class', None) != fine_class):
            self.auto_fine_detector = YoloFineDetector(self.yolo.model, self.yolo.device,
                                                       class_name=fine_class)
            self.auto_fine_detector.fine_class = fine_class
            self.auto_fine_filter.reset()
            print(f'AUTO FINE: YOLO-seg {fine_class} detection (fine_yolo.py)', flush=True)
        return profile

    # ---------------------------------------------- training frames
    def _save_dataset_frame(self, tag):
        camera = self.cameras[0 if self.args.arm == 'left' else 1]
        if camera.frame is None:
            return
        folder = DATASET / self.args.arm
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f'{self.args.arm}_{datetime.now():%Y%m%d_%H%M%S_%f}_{tag}.jpg'
            base.cv2.imwrite(str(path), image_to_view(camera.frame))
        except OSError as exc:
            print(f'FINE FRAME not saved: {exc}', flush=True)

    def maybe_auto_fine(self):
        key = (str(self.preview_file), self.args.arm)
        if (self.args.auto_fine and not self.auto_fine_paused and self.auto_fine_moves == 0 and
                self.execute_phase in ('fine_y', 'fine_x') and self.motion_child is None and
                self.preview_file is not None):
            if (self.fine_watch_start is None or self.fine_watch_start[0] != key):
                try:
                    _, joints, _ = self.live_poses.snapshot()
                    index = 0 if self.args.arm == 'left' else 1
                    self.fine_watch_start = (key, joints[index].tolist())
                except RuntimeError:
                    pass
            camera = self.cameras[0 if self.args.arm == 'left' else 1]
            if self.fine_saved_key != key and camera.is_live() and camera.frame is not None:
                self.fine_saved_key = key
                self._save_dataset_frame('approach')
        return super().maybe_auto_fine()

    # ---------------------------------------------- fine recovery gap
    @staticmethod
    def _c_not_started(job):
        try:
            record = base.json.loads((job['folder'] / 'placement_checkpoint.json').read_text())
        except (OSError, ValueError):
            return False
        return record.get('stage') == 'at_pre_place'

    def _fine_resumable(self, recovery):
        phase = recovery.get('phase')
        return phase in ('fine_x', 'fine_y', 'fine_xy', 'fine_done') or (
            phase == 'approach' and self.preview_file is not None and
            (self.preview_file.parent / 'approach_complete.json').exists())

    def recover_fine(self, recovery, **kwargs):
        """Paused while waiting for a stable bar (no fine move sent yet): there is no
        fine request pose, so check the drift against the approach arrival pose."""
        start = self.fine_watch_start
        if (not (self.last_fine_observation or {}).get('start_joints_rad') and start is not None
                and start[0] == (str(self.preview_file), recovery.get('arm'))):
            print('STATE: no fine move yet; checking drift against the approach arrival pose.',
                  flush=True)
            self.last_fine_observation = {'start_joints_rad': start[1],
                                          'capture_id': self.capture_id}
        return super().recover_fine(recovery, **kwargs)

    # ---------------------------------------------- scan frames
    def _scan_capture(self, zone, fresh=True):
        self.scan_zone = zone
        try:
            return super()._scan_capture(zone, fresh=fresh)
        finally:
            self.scan_zone = None

    def _yolo_detect(self):
        if self.scan_zone is not None and self.frozen is not None:
            stamp = f'{datetime.now():%Y%m%d_%H%M%S_%f}'
            for side, image in zip(('left', 'right'), self.frozen):
                folder = SCAN_DATASET / side
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                    base.cv2.imwrite(str(folder / f'{side}_{stamp}_{self.scan_zone}.jpg'), image)
                except OSError as exc:
                    print(f'SCAN FRAME not saved: {exc}', flush=True)
        return super()._yolo_detect()

    def start_auto_fine_move(self, axis, roi, target_px, side_index, search=False):
        self._save_dataset_frame(f'move{self.auto_fine_moves + 1}_{axis}')
        return super().start_auto_fine_move(axis, roi, target_px, side_index, search=search)


if __name__ == '__main__':
    mode = 'CONCURRENT PICK + PLACE' if MULTI.concurrent_pick_place else 'SEQUENTIAL PICK + PLACE'
    print(f'PICK MODE: {mode}; THREE-ZONE SCAN + LANE B RETURN + YOLO FINE (sam_multi_lane.py)', flush=True)
    defaults = [('--fine-roi', ()), ('--match-rotation', ('--no-match-rotation',)),
                ('--enable-execute', ('--plan-only',))]
    if '--plan-only' not in base.sys.argv:
        defaults.append(('--auto-fine', ('--no-auto-fine', '--auto-left-fine',
                                        '--no-auto-left-fine')))
    for flag, alternatives in defaults:
        if flag not in base.sys.argv and not any(a in base.sys.argv for a in alternatives):
            base.sys.argv.insert(1, flag)
    sam.SAMYawApp = LaneApp
    base.install_abort_key()     # Enter force abort (sam_multi_real.py, 12-02)
    sam.SKIP_SAM = MULTI.seg == 'yolo'
    sam.TOP_WINDOW = 'Top view | objects, case, pick order'
    sam.main(max_state_change_deg=3.0, pause_key=True)
