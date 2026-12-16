#!/usr/bin/env python3
"""Three-zone scan pick UI (copy for testing; pick_mult.launch.py).

2026-11-28 user decisions (docs/설계안_작업공간_전체_보기.md 9). sam_multi_real.py
and pick.launch.py are NOT changed; this subclasses MultiApp.

  1. Capture (fill or M): see_center capture + recognition (as before), then both
     arms to see_left -> capture, see_right -> capture, back to see_center.
     Every fill and every [복구] recapture does the three zones.
  2. Merge: same class and centre within 30 mm = the same bar; the larger mask wins
     (12-16 user (가); was the centre view).
     Each object gets zone = center | left | right. Saved in multi_capture_*/scan.json.
  3. Order: each arm's turn takes a centre bar first; when the centre has none left,
     its own zone (left zone -> left arm, right zone -> right arm), then the other
     zone (helping). Plan failures / spares use the same order.
  4. A zone that cannot be captured (move failed, no camera pose) is skipped and logged.
  5. Pick (A) is still one arm at a time (A concurrency is a later step).

Camera pose per zone: table markers first (as before), else the zone's fixed stereo
correction (calibration/stereo_see_{left,right}_correction_20261128.json).
Plan-only mode (no --enable-execute) captures the centre only.
"""
import json
import os
import signal
import subprocess
import time
from datetime import datetime

import numpy as np

import sam_multi_real as base
from sam_multi_real import MULTI, sam
from scan_zones import SAME_BAR_MM, ZONES, merge_zone_objects, order_by_zone

SCAN_POSE = {'left': 'see_left', 'right': 'see_right'}
CALIBRATION = base.HERE.parent / 'moveit_pick' / 'calibration'
ZONE_CORRECTION = {
    'center': sam.DEFAULT_STEREO_CORRECTION,
    'left': CALIBRATION / 'stereo_see_left_correction_20261128.json',
    'right': CALIBRATION / 'stereo_see_right_correction_20261128.json',
}
SCAN_STAGE = 'SCAN_MOVE'
IDLE_RETRY_MIN_S = 100.0   # 12-07: an idle see_left worker that lived this long (go timeout
                           # 120 s) is started again; one that ended sooner is not (no churn)


def _stop_side(entry):
    """End a worker the app started beside motion_child (idle or next scan worker)."""
    if entry['child'].poll() is None:
        try:
            os.killpg(entry['child'].pid, signal.SIGTERM)
            entry['child'].wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f'SCAN: side worker {entry["child"].pid} exit unconfirmed ({exc}).', flush=True)
    entry['log'].close()


class ScanApp(base.MultiApp):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.scan = None
        self.idle_scan = None        # 12-07 (가'): see_left worker started while idle
        self.idle_scan_spent = False

    # ------------------------------------------------------------- reset
    def reset(self, *, observation_returned=False):
        result = super().reset(observation_returned=observation_returned)
        if result is not False and not getattr(self, '_keep_queue', False):
            self._scan_next_stop()
            self.scan = None
        return result

    def _scanning(self):
        return self.scan is not None and self.scan['active']

    # ------------------------------------------------------- scan start
    def run(self):
        if self.yolo is None:          # --seg sam: old single capture
            return super().run()
        if self.queue_started or self.capture_consumed or self._scanning():
            print('Objects already recognised or scan running; R resets.', flush=True)
            return
        if self.frozen is None and not self._freeze():
            return
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        folder = self.args.out_dir / f'multi_capture_{stamp}'
        folder.mkdir(parents=True, exist_ok=True)
        self.multi_folder = folder     # MISS_RETURN ([복구]) writes here during a scan
        self.capture_consumed = True
        self.scan = {'active': True, 'folder': folder, 'objects': {}, 'overlays': {},
                     'failed': {}, 'capture_time': float(self.capture_time_unix),
                     'started': time.monotonic(), 'moving_to': None,
                     'steps': ['left', 'right'] if self.args.enable_execute else []}
        print(f'SCAN: three-zone capture -> {folder}', flush=True)
        self.idle_scan_spent = False
        if not self._adopt_idle_scan():
            self._scan_prestart()      # 12-03: see_left worker plans during this capture
        self._scan_capture('center', fresh=False)

    def _scan_capture(self, zone, fresh=True):
        """Capture + recognise the current pose as `zone`; failures skip the zone."""
        self.status = f'SCAN {zone.upper()}: RECOGNISING'
        started = time.monotonic()
        try:
            if fresh and not self._fresh_frames():
                raise RuntimeError('no new camera frame after the arms stopped (3 s)')
            if fresh and not self._freeze():
                raise RuntimeError(getattr(self, 'freeze_error', '') or 'cameras not LIVE or no measured poses')
            if zone == 'center':
                self.scan['capture_time'] = float(self.capture_time_unix)
            # 12-07 user ("계산하는 동안 다음 포즈로"): the pair, joints and camera poses are
            # frozen copies, so the prestarted next move goes now and the arms move during
            # the recognition below (before: it went after it, 2-3 s per zone).
            self._scan_release_go()
            if self._yolo_detect():
                objects, overlay = self._perceive(zone)
            else:
                objects, overlay = [], None   # nothing in at least one image: zone has none
            self.scan['objects'][zone] = objects
            if overlay is not None:
                self.scan['overlays'][zone] = overlay
            print(f'SCAN {zone}: {len(objects)} object(s) in {time.monotonic()-started:.1f} s',
                  flush=True)
        except Exception as exc:
            self.scan['failed'][zone] = f'{type(exc).__name__}: {exc}'
            print(f'SCAN {zone}: skipped ({type(exc).__name__}: {exc})', flush=True)
        self._scan_show(zone)
        self._scan_next()

    def _fresh_frames(self, timeout=3.0):
        """11-28 fix: _wait_arms_still() does not read the UDP cameras, so after a move
        they were not LIVE (> 1 s old) and both side zones were skipped. Read the
        cameras until each has a frame received after the arms stopped."""
        since = time.monotonic()
        deadline = since + timeout
        while time.monotonic() < deadline:
            self.live_poses.poll()
            for cam in self.cameras:
                cam.poll()
            if all(cam.received is not None and cam.received > since for cam in self.cameras):
                return True
            time.sleep(0.02)
        return False

    def _scan_show(self, zone):
        """11-28 user request: every zone updates the ROI view, the 3D result and the top
        view (they stayed on the centre). The ROI view is also saved per zone."""
        self.scan['shown'] = zone
        overlay = self.scan['overlays'].get(zone)
        if overlay is not None:
            self.result = overlay.copy()
            base.cv2.putText(self.result, f'SCAN ZONE: {zone.upper()}', (10, 30),
                             base.cv2.FONT_HERSHEY_SIMPLEX, .8, (0, 255, 255), 2)
        seen = [obj for name in ZONES for obj in self.scan['objects'].get(name, ())]
        try:
            self.topview = self.topdown_map(seen)
        except Exception as exc:   # display only
            print(f'SCAN {zone}: top view not drawn ({exc})', flush=True)
        folder = self.scan['folder'] / zone
        folder.mkdir(parents=True, exist_ok=True)
        base.cv2.imwrite(str(folder / 'roi_view.png'), self.view())

    def view(self):
        out = super().view()
        scan = getattr(self, 'scan', None)
        if scan is not None and scan.get('shown') and not self.queue_started and self.frozen is not None:
            zone = scan['shown']
            pose = 'see_center' if zone == 'center' else SCAN_POSE[zone]
            text = f'SCAN ZONE: {zone.upper()} ({pose})'
            if zone in scan['failed']:
                text += ' - SKIPPED'
            base.cv2.putText(out, text, (10, 134), base.cv2.FONT_HERSHEY_SIMPLEX, .7, (0, 255, 255), 2)
        return out

    def _perceive(self, zone):
        """Camera poses + perception for the frozen pair (copy of MultiApp._run_multi's
        first half; only the fixed stereo correction file depends on the zone)."""
        folder = self.scan['folder'] / zone
        folder.mkdir(parents=True, exist_ok=True)
        marker_info = None
        if not MULTI.no_table_markers and base.TABLE_MARKERS_PATH.is_file():
            try:
                from table_markers import TableMarkers
                poses, marker_info = TableMarkers(base.TABLE_MARKERS_PATH).camera_poses(
                    self.frozen, sam.K, sam.DIST)
                fk_shift = [float(np.linalg.norm(a[:3, 3] - b[:3, 3]) * 1000)
                            for a, b in zip(poses, self.T_wc_measured)]
                self.T_wc = poses
                print(f'SCAN {zone} TABLE MARKERS: '
                      f'L{marker_info["left"]["markers"]} {marker_info["left"]["rmse_px"]:.2f} px, '
                      f'R{marker_info["right"]["markers"]} {marker_info["right"]["rmse_px"]:.2f} px; '
                      f'differs from joint FK by {fk_shift[0]:.0f} / {fk_shift[1]:.0f} mm', flush=True)
            except Exception as exc:
                marker_info = None
                print(f'SCAN {zone}: table markers unavailable ({exc}); fixed stereo correction.',
                      flush=True)
        fixed = None
        if marker_info is None and self.args.stereo_fixed_see_center:
            self.T_wc, fixed = sam.fixed_see_center_camera_poses(
                self.T_wc_measured, self.frozen_joints, ZONE_CORRECTION[zone])
            print(f'SCAN {zone}: fixed stereo correction {ZONE_CORRECTION[zone].name}, '
                  f'max joint difference {fixed["max_joint_difference_deg"]:.2f} deg', flush=True)
        self_fix = {'applied': False, 'reason': 'disabled'}
        if marker_info is not None:
            self_fix = {'applied': False, 'reason': 'table markers'}
        elif not MULTI.no_self_correct:
            self.T_wc, self_fix = base.correct_right_rotation(self.T_wc, self.frozen, sam.K, sam.DIST)
            print(f'SCAN {zone}: stereo self-correction '
                  f'{"applied" if self_fix["applied"] else "not applied"}', flush=True)
        metadata = {'capture_time_unix': float(self.capture_time_unix),
                    'joint_positions_rad': self._joint_dict(self.frozen_joints),
                    'stereo_fixed_see_center': bool(self.args.stereo_fixed_see_center),
                    'stereo_fixed_file': str(ZONE_CORRECTION[zone]) if fixed else None,
                    'stereo_self_correction': self_fix,
                    'table_markers': marker_info, 'zone': zone,
                    'segmentation': MULTI.seg}
        report, overlay = self.perception.run(self.frozen, self.multi_rois, self.T_wc, folder,
                                              metadata, progress=print,
                                              masks_in=self.yolo_masks, classes=self.yolo_classes)
        objects = []
        for obj in report['objects']:
            obj = dict(obj, zone=zone)
            if zone != 'center':
                obj['id'] = f'{zone}_{obj["id"]}'
            objects.append(obj)
        return objects, overlay

    # ------------------------------------------------------- scan moves
    def _next_target(self):
        scan = self.scan
        if scan['steps']:
            return scan['steps'].pop(0)
        if scan['moving_to'] not in (None, 'center'):
            return 'center'                  # back to see_center before picking
        return None

    def _scan_prestart(self):
        """12-03 user decision: start the next move's worker before the capture. It
        connects and plans while the app captures, then waits for the go file."""
        scan = self.scan
        if self.motion_child is not None:
            return
        before = (list(scan['steps']), scan['moving_to'])
        target = self._next_target()
        if target is None:
            return
        try:
            self._scan_move(target, hold=True)
        except (RuntimeError, OSError) as exc:
            scan['steps'], scan['moving_to'] = before
            scan['go'] = None
            print(f'SCAN: prestart of {target} failed ({exc}); it starts after the capture.',
                  flush=True)

    def _scan_release_go(self):
        if self._estop_refuse('scan go'):   # 12-16 RQ-H8
            return
        scan = self.scan
        go = scan.pop('go', None)
        if go is None:
            return
        go.touch()
        scan['released'] = True
        print(f'SCAN: frozen; go -> {scan["moving_to"]} (recognition runs while it moves).',
              flush=True)
        self._scan_spawn_next()

    # ------------------------------------- 12-07 next move's worker starts with this move
    def _scan_spawn_next(self):
        """12-07 user (2번): the worker of the move after this one used to start on arrival
        and needed 1.7-4.3 s (process, ROS, plan). Start it now beside the moving worker; it
        plans from the moving arms and, at its go, replans from the measured arms (drift > 5
        deg, execute_phases). If it ends early, the arrival starts one as before."""
        scan = self.scan
        if scan['steps']:
            target = scan['steps'][0]
        elif scan['moving_to'] not in (None, 'center'):
            target = 'center'
        else:
            return
        script, args = self._scan_worker(target)
        go = scan['folder'] / f'.scan_go_{target}'
        go.unlink(missing_ok=True)
        path = scan['folder'] / f'scan_move_next_{target}_{datetime.now():%Y%m%d_%H%M%S_%f}.log'
        log = path.open('w')
        try:
            child = subprocess.Popen(
                [str(self.args.motion_python), str(script), *args, '--go-file', str(go)],
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except Exception as exc:
            log.close()
            print(f'SCAN: next worker for {target} not started ({exc}); it starts on arrival.',
                  flush=True)
            return
        scan['next'] = {'target': target, 'child': child, 'go': go, 'path': path, 'log': log}
        print(f'SCAN: next worker {child.pid} for {target} starts now (plans during this move); '
              f'log={path}', flush=True)

    def _adopt_scan_next(self):
        scan = self.scan
        nxt = scan.pop('next', None)
        if nxt is None:
            return False
        if nxt['child'].poll() is not None or self.motion_child is not None:
            print(f'SCAN: next worker for {nxt["target"]} ended early '
                  f'(exit={nxt["child"].returncode}); starting one now; log={nxt["path"]}',
                  flush=True)
            _stop_side(nxt)
            return False
        target = self._next_target()     # same as nxt['target']: steps did not change
        scan['moving_to'] = target
        scan['go'] = nxt['go']
        self.motion_child = nxt['child']
        self.motion_log_writer = nxt['log']
        self.motion_log_reader = nxt['path'].open('r')
        self.motion_stage = SCAN_STAGE
        self.status = f'SCAN: MOVING TO {"see_center" if target == "center" else SCAN_POSE[target]}'
        print(f'SCAN: using the next worker {nxt["child"].pid} for {target} (planned already).',
              flush=True)
        return True

    def _scan_next_stop(self):
        if self.scan is not None:
            nxt = self.scan.pop('next', None)
            if nxt is not None:
                _stop_side(nxt)

    # ------------------------------------------------ 12-07 (가') idle see_left worker
    def _idle_scan_ok(self):
        return (self.yolo is not None and self.args.enable_execute and not self._scanning()
                and not self.queue_started and not self.operator_paused and not self.held_jobs
                and self.motion_child is None and self.place_child is None
                and all(state == 'idle' for state in self.work.arms.values()))

    def _idle_scan_tick(self):
        """12-07 user (가'): while both arms rest, keep a see_left scan worker connected and
        planned, waiting for its go file, so the next scan's first move goes at the centre
        freeze (it took 5.7 s to start and plan after the capture)."""
        idle = self.idle_scan
        if idle is not None:
            if idle['child'].poll() is None:
                return
            idle['log'].close()
            self.idle_scan = None
            lived = time.monotonic() - idle['started']
            print(f'SCAN: idle see_left worker ended (exit={idle["child"].returncode}, '
                  f'{lived:.0f} s); log={idle["path"]}', flush=True)
            if lived < IDLE_RETRY_MIN_S:
                self.idle_scan_spent = True     # not the go timeout: start one at the scan
            return
        if self.idle_scan_spent or not self._idle_scan_ok():
            return
        folder = self.args.out_dir / 'scan_idle'
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        go = folder / f'.scan_go_left_{stamp}'      # unique: an orphan never gets a go
        path = folder / f'scan_move_idle_{stamp}.log'
        script = base.HERE.parent / 'right_place_trial' / 'trial_scan_pose.py'
        log = path.open('w')
        try:
            child = subprocess.Popen(
                [str(self.args.motion_python), str(script), '--execute', '--pose',
                 SCAN_POSE['left'], '--go-file', str(go)],
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except Exception as exc:
            log.close()
            self.idle_scan_spent = True
            print(f'SCAN: idle see_left worker not started ({exc}).', flush=True)
            return
        self.idle_scan = {'child': child, 'go': go, 'path': path, 'log': log,
                          'started': time.monotonic()}
        print(f'SCAN: idle see_left worker {child.pid} plans now and waits for the next scan; '
              f'log={path}', flush=True)

    def _adopt_idle_scan(self):
        idle, scan = self.idle_scan, self.scan
        if (idle is None or idle['child'].poll() is not None or self.motion_child is not None
                or not scan['steps'] or scan['steps'][0] != 'left'):
            return False
        scan['steps'].pop(0)
        scan['moving_to'] = 'left'
        scan['go'] = idle['go']
        self.motion_child = idle['child']
        self.motion_log_writer = idle['log']
        self.motion_log_reader = idle['path'].open('r')
        self.motion_stage = SCAN_STAGE
        self.idle_scan = None
        self.status = 'SCAN: MOVING TO see_left'
        print(f'SCAN: using the idle see_left worker {idle["child"].pid} (planned already); '
              f'log={idle["path"]}', flush=True)
        return True

    def _idle_scan_stop(self):
        idle, self.idle_scan = self.idle_scan, None
        if idle is not None:
            _stop_side(idle)

    def stop_motion(self):
        self._idle_scan_stop()
        self._scan_next_stop()
        return super().stop_motion()

    def _scan_next(self):
        if self._estop_refuse('scan next move'):   # 12-16 RQ-H8
            return
        scan = self.scan
        if scan.pop('released', False):      # 12-07: the next move already went at the freeze
            return
        go = scan.pop('go', None)
        if go is not None:                   # prestarted worker: release it now
            go.touch()
            print(f'SCAN: capture done; go -> {scan["moving_to"]}.', flush=True)
            return
        target = self._next_target()
        if target is None:
            self._scan_finish()
            return
        try:
            self._scan_move(target, hold=False)
        except (RuntimeError, OSError) as exc:
            self._scan_move_failed(target, f'worker did not start ({exc})')

    def _scan_move(self, target, hold=False):
        """Start the move worker. hold: it waits for the go file (written after the capture);
        otherwise the go file exists already and it moves as soon as it has planned."""
        scan = self.scan
        scan['moving_to'] = target
        go = scan['folder'] / f'.scan_go_{target}'
        go.unlink(missing_ok=True)
        if not hold:
            go.touch()
        script, args = self._scan_worker(target)
        self.status = f'SCAN: MOVING TO {"see_center" if target == "center" else SCAN_POSE[target]}'
        self._launch_worker(SCAN_STAGE, script, [*args, '--go-file', str(go)], scan['folder'])
        if hold:
            scan['go'] = go

    def _scan_worker(self, target):
        workers = base.HERE.parent / 'right_place_trial'
        if target == 'center':
            # Same target as C (start_reset_return).
            fixed_only = MULTI.no_table_markers and self.args.stereo_fixed_see_center
            return workers / 'trial_see_center.py', [
                '--execute', *([] if fixed_only else ['--named-see-center'])]
        return workers / 'trial_scan_pose.py', ['--execute', '--pose', SCAN_POSE[target]]

    def _scan_move_failed(self, target, reason):
        self._scan_next_stop()           # 12-07: its plan assumed this move succeeded
        if target == 'center':
            # Picking needs see_center; stop like any worker failure.
            self.scan['active'] = False
            self.pause_motion(f'scan return to see_center failed: {reason}', stage='SCAN')
            return
        self.scan['failed'][target] = f'move: {reason}'
        print(f'SCAN {target}: skipped (move {reason})', flush=True)
        self._scan_next()

    def poll_motion(self):
        self._idle_scan_tick()
        if self.fleet is not None and self.motion_child is None:
            # 12-10 16:11: a fleet goal started the scan inside the base poll (_fleet_tick); the
            # adopted see_left worker ended during the centre recognition and the base poll
            # below took its exit -> the scan never went on. Take the goal here first, so the
            # scan branch below owns the worker from this same poll.
            self._fleet_tick()
        if (self.motion_stage == SCAN_STAGE and self.motion_child is not None and
                not self.operator_paused):
            if self.fleet is not None:
                self._fleet_tick()
            pending = self.motion_log_reader.read()
            if pending:
                print(pending, end='', flush=True)
            child = self.motion_child
            if child.poll() is None:
                return
            rest = self.motion_log_reader.read()
            if rest:
                print(rest, end='', flush=True)
            self.motion_log_reader.close()
            self.motion_log_writer.close()
            self.motion_log_reader = self.motion_log_writer = self.motion_child = None
            self.motion_stage = None
            target = self.scan['moving_to']
            print(f'STATE {SCAN_STAGE} ({target}) worker exit={child.returncode}', flush=True)
            if child.returncode != 0:
                self._scan_move_failed(target, f'exit={child.returncode}')
                return
            if target != 'center' and not self._adopt_scan_next():
                self._scan_prestart()        # 12-03: next move plans during this capture
            self._wait_arms_still()
            if target == 'center':
                self._scan_finish()
            else:
                self._scan_capture(target)
            return
        super().poll_motion()

    # ------------------------------------------------------- scan finish
    def _scan_finish(self):
        scan = self.scan
        scan['active'] = False
        objects, dropped = merge_zone_objects(scan['objects'])
        for gone, kept in dropped:
            print(f'SCAN merge: {gone} = {kept} (within {SAME_BAR_MM:.0f} mm)', flush=True)
        counts = {zone: sum(obj['zone'] == zone for obj in objects) for zone in ZONES}
        print(f'SCAN done in {time.monotonic()-scan["started"]:.1f} s: {len(objects)} object(s) '
              f'{counts}; skipped zones {scan["failed"] or "none"}', flush=True)
        (scan['folder'] / 'scan.json').write_text(json.dumps({
            'zones': {zone: scan['objects'].get(zone) for zone in ZONES},
            'failed': scan['failed'], 'merged_duplicates': dropped,
            'same_bar_mm': SAME_BAR_MM, 'objects': objects}, indent=2, ensure_ascii=False,
            default=lambda value: np.asarray(value).tolist()))
        # The 3D result window keeps the last zone shown (_scan_show); the top view shows all.
        self.topview = self.topdown_map(objects)
        base.cv2.imwrite(str(scan['folder'] / 'topdown_map.png'), self.topview)
        self.multi_folder = scan['folder']
        self.multi_capture_time = scan['capture_time']
        if self.fleet_goal is not None:
            self.fleet_goal['captured'] = True
            # 12-09 H-7: a zone that could not be captured (no frame, cameras not LIVE, perception
            # error) is a capture failure, not "not on the table". A move failure stays a skip.
            camera = {zone: why for zone, why in scan['failed'].items()
                      if not str(why).startswith('move:')}
            if camera:
                self.fleet_goal['error'] = True
                self.fleet_goal['error_text'] = '; '.join(f'{zone} {why}' for zone, why in camera.items())
                return
        self._queue_objects(objects)

    def _queue_objects(self, objects):
        """Second half of MultiApp._run_multi (queue), unchanged except the input list."""
        folder = self.multi_folder
        if self.fleet_short_stop(objects):   # 12-09 RQ-H6 (off unless --fleet-short-no-pick)
            return
        if not objects:
            self.status = 'NO CONFIRMED OBJECT - R RECAPTURE'
            print('No object passed the stereo association in any zone. R to recapture.', flush=True)
            return
        for obj in objects:
            xyz = obj['center_xyz_mm']
            print(f'  {obj["id"]} [{obj["zone"]}] {obj.get("class_name") or ""}: '
                  f'XYZ {np.round(xyz, 1).tolist()} mm, long yaw {obj["object_long_yaw_deg"]:+.1f} deg, '
                  f'{obj["valid_points"]} points', flush=True)
        if MULTI.order_ids:
            by_id = {obj['id']: obj for obj in objects}
            missing = sorted(set(MULTI.order_ids) - by_id.keys())
            if missing or len(set(MULTI.order_ids)) != len(MULTI.order_ids):
                self.status = 'ORDER IDS INVALID - R RECAPTURE'
                print(f'{self.status}: missing={missing}, repeated IDs are not allowed', flush=True)
                return
            objects = [by_id[object_id] for object_id in MULTI.order_ids]
        if self.fleet_goal is not None:
            objects = self._fleet_candidates(objects)
        assignments = base.alternating_assignments(len(objects), MULTI.first_arm)
        if self.fleet_goal is not None:
            assignments = assignments[:self.fleet_goal.get('need', self.fleet_goal['requested'])]
        self.queue = self._order_by_side(objects, assignments)
        self.work = base.WorkState()
        self.see_center_z = self._load_see_center_z()
        self.queue_total = len(objects)
        if self.fleet_goal is not None:
            self.queue_total = len(self.queue)
            queued = {obj['id'] for obj in self.queue}
            self.fleet_spares = [obj for obj in objects if obj['id'] not in queued]
            print(f'FLEET: {len(self.queue)} of {len(objects)} recognised '
                  f'{sorted(self.fleet_goal["classes"])} queued, {len(self.fleet_spares)} spare.',
                  flush=True)
        self.queue_started = True
        (folder / 'queue.json').write_text(json.dumps(self.queue, indent=2, ensure_ascii=False,
                                                      default=lambda value: np.asarray(value).tolist()))
        print(f'STATE QUEUE: {len(objects)} object(s); '
              f'assignment={[(item["id"], item["zone"], item["assigned_arm"]) for item in self.queue]}.',
              flush=True)
        self.start_next_object()

    # ------------------------------------------------------- ordering
    def _order_by_side(self, objects, assignments):
        if not any('zone' in obj for obj in objects):
            return super()._order_by_side(objects, assignments)
        try:
            bases = {'right': np.zeros(2),
                     'left': np.asarray(self.live_poses.T_right_left[:2, 3]) * 1000.0}
        except Exception as exc:
            print(f'STATE: left base unknown ({exc}); zone order only.', flush=True)
            bases = {'right': np.zeros(2), 'left': np.zeros(2)}
        return order_by_zone(objects, assignments, bases)

    # ------------------------------------------------------- fleet
    def _hold_capture(self):
        # Base marks the goal captured right after run(); the scan is still moving.
        if self.fleet_goal is not None and self._scanning():
            self.fleet_goal['captured'] = False

    def _fleet_start_fill(self, command):
        super()._fleet_start_fill(command)
        self._hold_capture()

    def _fleet_recapture(self):
        super()._fleet_recapture()
        self._hold_capture()

    def _fleet_short_recapture(self):
        # 12-09 H-7: the capture-again path (RQ-H6 / H-7) also scans; wait for _scan_finish.
        super()._fleet_short_recapture()
        self._hold_capture()


if __name__ == '__main__':
    mode = 'CONCURRENT PICK + PLACE' if MULTI.concurrent_pick_place else 'SEQUENTIAL PICK + PLACE'
    print(f'PICK MODE: {mode}; THREE-ZONE SCAN (sam_multi_scan.py)', flush=True)
    defaults = [('--fine-roi', ()), ('--match-rotation', ('--no-match-rotation',)),
                ('--enable-execute', ('--plan-only',))]
    if '--plan-only' not in base.sys.argv:
        defaults.append(('--auto-fine', ('--no-auto-fine', '--auto-left-fine',
                                        '--no-auto-left-fine')))
    for flag, alternatives in defaults:
        if flag not in base.sys.argv and not any(a in base.sys.argv for a in alternatives):
            base.sys.argv.insert(1, flag)
    sam.SAMYawApp = ScanApp
    base.install_abort_key()     # 12-02: Enter force abort (sam_multi_real.py)
    sam.SKIP_SAM = MULTI.seg == 'yolo'
    sam.TOP_WINDOW = 'Top view | objects, case, pick order'
    sam.main(max_state_change_deg=3.0, pause_key=True)
