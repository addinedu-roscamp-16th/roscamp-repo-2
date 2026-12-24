#!/usr/bin/env python3
"""Isolated cooperative pick scheduler for alternating JetCobot arms.

The single-object system (moveit_pick/, right_place_trial/) is NOT modified.
This file subclasses the real pick UI (moveit_pick/sam_dual_yaw_moveit.py) and
replaces only the ROI selection and perception:

  1. Freeze both cameras (first left-drag), drag ONE ROI PER OBJECT in each
     image (any order, up to 12 per image). Right-click deletes an ROI.
  2. M: SAM2 -> SuperPoint -> LightGlue per ROI, then a global one-to-one
     left/right association (copied from the Gazebo multi_roi_perception).
  3. The confirmed objects become a queue. They are recognised ONCE and used
     until the end (user decision 2026-11-19); the arms return to see_center
     between objects but no new capture is taken.
  4. Alternate arm assignments (each arm's turn takes the remaining object most
     on its own side). After E (or --auto-execute): approach, fine, grasp/lift,
     then carry and place at once. During the return to see_center, the next
     approach is planned from the return path's projected endpoint. Execution
     checks the measured start or re-plans.

One gate goal runs at a time, so arm motions are sequential; only planning
overlaps with motion.

Extra options (parsed here, the rest go to the original UI):
  --first-arm           first assigned arm (default left), then alternate
  --object-height-mm    top-surface prior (default 15)
  --floor-z-m           floor prior in metres (default: configured grasp floor)
  --height-tolerance-mm (default 15; was 10 until 2026-11-20)
  --reproj-px-multi / --epipolar-px  stereo checks used only to pair ROIs (12 / 10; were 8 / 6 until 2026-11-20 --
                        about 0.5 deg camera drift after a return already costs ~5 px);
                        final positions use the single UI's --reproj-px (30) like one object
"""
import argparse
import json
import os
import shlex
import signal
import subprocess
import sys
import time
import types
from datetime import datetime
from pathlib import Path


def _pkg_share(name, fallback):
    """Installed ROS package share dir; old source path when not built."""
    try:
        from ament_index_python.packages import get_package_share_directory
        return Path(get_package_share_directory(name))
    except Exception:
        return Path(fallback).expanduser()


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent / 'moveit_pick'))
sys.path.append(str(HERE.parent.parent))  # shared perception helpers in camera_code
shared_path = str(HERE.parent.parent)
pythonpath = os.environ.get('PYTHONPATH', '').split(os.pathsep)
if shared_path not in pythonpath:
    os.environ['PYTHONPATH'] = os.pathsep.join([shared_path, *filter(None, pythonpath)])

import cv2  # noqa: E402
import numpy as np  # noqa: E402

import sam_dual_yaw_moveit as sam  # noqa: E402
from move_right_sam_yaw import FINE_PRE_MOTION_RETRY_EXIT, GRASP_FLOOR_Z_MM  # noqa: E402
from grip_check import GRIP_DROPPED_EXIT, GRIP_EMPTY_EXIT, UNREACHABLE_EXIT  # noqa: E402
from multi_roi_perception import MultiROIPerception  # noqa: E402
from state_machine import WorkState, alternating_assignments  # noqa: E402
from stereo_self_correct import correct_right_rotation  # noqa: E402

MAX_ROIS = 12
TABLE_MARKERS_PATH = HERE.parent / 'moveit_pick' / 'calibration' / 'table_markers.json'
# Newest model folder that has a best.pt first: v9 (12-10, bar_mantos_v9_merged: v6 scan poses +
# bar_mantos2.v3i close-ups, chocolate_bar / mentos / mnms) -> v8 -> ... -> v1.
_YOLO_RELS = [Path('models') / name / 'best.pt'
              for name in ('bar_mentos_yolo26s_seg_v9', 'bar_mentos_yolo26s_seg_v8', 'bar_mentos_yolo26s_seg_v7', 'bar_mentos_yolo26s_seg_v6', 'bar_mentos_yolo26s_seg_v5', 'bar_mentos_yolo26s_seg_v2',
                           'bar_mentos_yolo26s_seg')]
DEFAULT_YOLO_WEIGHTS = next(
    (root / rel for rel in _YOLO_RELS
     for root in (HERE.parents[2], Path('~/pinky_ws/src/jetcobot_dual').expanduser())
     if (root / rel).is_file()),
    HERE.parents[2] / _YOLO_RELS[-1])


def parse_multi_args():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument('--auto-execute', action='store_true')
    ap.add_argument('--fleet', action='store_true',
                    help='team fleet link (docs/worklog/2026-11-26_fleet연결_작업지시.md)')
    # 12-09 시험 모드 요청 RQ-H6 (Phody 재고 부족 설계안 수용): 찍은 뒤 종류별로 모자라면 하나도 집지 않고
    # RECOGNITION_ERROR로 끝낸다. 관제 쪽(0개면 Pode 풀기 · [담기 재개])이 들어간 뒤 켠다 -> 기본 끔.
    # 12-16 RQ-H8 (7회차 2-2절 8번): /safety/estop을 받기 전에는 정지와 같음. estop 노드가 없는
    # 실행(혼자 시험)만 false. 기본 true: 실물에서 빠뜨려 정지를 무시하지 않게.
    ap.add_argument('--estop-required', choices=('true', 'false'), default='true',
                    help='fleet: wait for /safety/estop active=false before any motion (RQ-H8)')
    ap.add_argument('--fleet-short-no-pick', action='store_true',
                    help='fleet goal: if fewer of a kind are seen than needed, pick none (RQ-H6)')
    ap.add_argument('--fleet-short-recaptures', type=int, default=1,
                    help='with --fleet-short-no-pick: capture again this many times before ending')
    ap.add_argument('--order-ids', nargs='+', metavar='OBJECT_ID',
                    help='Pick only these matched ROI IDs (for example object_1 object_3)')
    ap.add_argument('--first-arm', choices=('left', 'right'), default='left',
                    help='Alternate assignments from this arm; an unreachable assigned arm fails closed')
    ap.add_argument('--object-height-mm', type=float, default=15.0)
    ap.add_argument('--floor-z-m', type=float, default=GRASP_FLOOR_Z_MM / 1000.0)
    ap.add_argument('--height-tolerance-mm', type=float, default=15.0)
    ap.add_argument('--max-height-offset-mm', type=float, default=50.0,
                    help='Accept a pair whose stereo top height is within this of the prior '
                         '(right-arm return scatter biases height); 0 = fixed prior only')
    ap.add_argument('--reproj-px-multi', dest='reproj_px', type=float, default=12.0)
    ap.add_argument('--epipolar-px', type=float, default=10.0)
    ap.add_argument('--no-self-correct', action='store_true',
                    help='Disable the per-capture right-camera rotation fix from scene features')
    ap.add_argument('--min-valid-points-multi', dest='min_valid_points', type=int, default=8)
    ap.add_argument('--min-valid-ratio', type=float, default=0.30)
    ap.add_argument('--assignment-margin', type=float, default=0.2)
    # 2026-11-24: YOLO-seg replaces ROI + SAM by default. --seg sam = old manual ROI + SAM
    # (full old file: sam_multi_real_roi_sam.py).
    ap.add_argument('--seg', choices=('yolo', 'sam'), default='yolo')
    ap.add_argument('--fine-moveit-planning', choices=('true', 'false'), default='true')
    ap.add_argument('--concurrent-pick-place', '--concurrent-return-pick',
                    dest='concurrent_pick_place', action='store_true',
                    help='Pair the next grasp with the current placement at pre_place')
    ap.add_argument('--no-table-markers', action='store_true',
                    help='Ignore calibration/table_markers.json and use joint FK + stereo corrections')
    ap.add_argument('--center-source', choices=('left', 'stereo'), default='left',
                    help='left: object center from the left mask on the known top plane '
                         '(right-arm pose drift does not bias it); stereo: previous behavior')
    ap.add_argument('--yolo-weights', type=Path, default=DEFAULT_YOLO_WEIGHTS)
    ap.add_argument('--yolo-conf', type=float, default=0.5)
    ap.add_argument('--yolo-classes', nargs='+', default=['chocolate_bar'],
                    help='YOLO classes to pick (mentos pick handling is not finished)')
    known, rest = ap.parse_known_args(sys.argv[1:])
    sys.argv = [sys.argv[0]] + rest
    return known


MULTI = parse_multi_args()
if MULTI.fleet:
    MULTI.auto_execute = True  # 사용자 결정(11-26): fleet 모드는 항상 자동 실행
PLACE_STAGES = ('STAGE2_ENTER', 'STAGE3_PLACE', 'STAGE2_RETURN')
FLEET_CAPTURE_RETRIES = 1     # 12-09 H-7: capture-itself failure -> capture once more, then ERROR
EXEC_STALE_WAIT_SEC = 30.0   # 11-27 user decision (same as the gate's fresh-state wait)
SELF_RECOVERY_MAX = 2        # 11-27 user decision: Phody tries U by itself twice, then reports
GATE_RESET_SERVICE = '/jetcobot_dual/reset_execution_fault'
GATE_RESET_WAIT_SEC = 15.0   # the gate confirms both arms stationary before it clears
# 11-27: FLEET_PICK_STAGES removed (a pause no longer ends the fleet goal; was PICK_FAILED for A).


def job_arm(args):
    """Arm named in a placement worker's arguments (for the log line)."""
    for flag in ('--arm', '--placing'):
        if flag in args:
            return args[args.index(flag) + 1]
    return '?'
PERCEPTION_SETTINGS = types.SimpleNamespace(
    mask_erode=2, max_keypoints=1024, min_angle_deg=1.5,
    reproj_px=MULTI.reproj_px, epipolar_px=MULTI.epipolar_px,
    min_valid_points=MULTI.min_valid_points, min_valid_ratio=MULTI.min_valid_ratio,
    assignment_margin=MULTI.assignment_margin,
    object_height_mm=MULTI.object_height_mm, floor_z_m=MULTI.floor_z_m,
    height_tolerance_mm=MULTI.height_tolerance_mm,
    max_height_offset_mm=MULTI.max_height_offset_mm,
    center_source=MULTI.center_source,
    # Chocobar 90 x 35 x 15 mm (pick_objects.yaml); generous for sparse features.
    max_spread_m=0.14, length_range_m=(0.05, 0.12), width_range_m=(0.015, 0.05))

# Enter = developer force abort (12-01 user decision; P stays pause). 12-02: moved here from
# sam_multi_lane.py so pick.launch.py (sam_multi_real / sam_multi_scan) has it too, and it is
# taken also while an arm is at the basket (B / C) (12-02 user request).
ABORT_KEYS = (13, 10)          # Enter (OpenCV gives 13 or 10)
OPERATOR_ABORT = 'OPERATOR_ABORT'   # contract 1.3 FillBasket.Result.REASON_OPERATOR_ABORT (copy is 0.9)
ESTOP = 'ESTOP'                     # 12-16 RQ-H8: contract 1.10 FillBasket.Result.REASON_ESTOP
ESTOP_KEYS = (ord('p'), ord('P'), ord('s'), ord('S'), ord('q'), 27)   # 12-16: keys still taken during ESTOP


def install_abort_key():
    """Enter hook without touching the shared key loop (sam_dual_yaw_moveit.main): this
    process only. Enter is not bound there, so it is taken here and hidden from the loop."""
    wait_key = sam.cv2.waitKey  # gitleaks:allow (cv2.waitKey 함수, 비밀 아님)

    def wait_key_with_abort(*args):
        key = wait_key(*args)
        app = MultiApp.instance
        if (key != -1 and app is not None and app.fleet is not None and
                app.fleet.estop_blocked() and (key & 255) not in ESTOP_KEYS):
            # 12-16 RQ-H8 (2-2절 2번): only stop (P · S) and quit (q · Esc) during ESTOP.
            print(f'ESTOP: ignored key {chr(key & 255)!r}', flush=True)
            return -1
        if key != -1 and (key & 255) in ABORT_KEYS and MultiApp.instance is not None:
            MultiApp.instance.operator_abort()
            return -1
        return key
    sam.cv2.waitKey = wait_key_with_abort


class MultiApp(sam.SAMYawApp):
    instance = None           # for the Enter key hook (install_abort_key)
    abort_returning = False   # Enter force abort: see_center return running
    abort_pending = False     # 12-17 user: Enter while workers stop -> the return starts by itself
    # Team fleet link defaults (class level so every instance has them; set only with --fleet).
    fleet = None
    fleet_placed = 0          # STAGE3_PLACE successes (gripper opened above the basket)
    fleet_last_pause = None   # (reason, stage, auto fine was paused) of the last pause
    fleet_goal = None         # running /workcell/fill_basket goal (main thread only)
    fleet_spares = ()         # recognised bars of the requested class that were not queued
    fleet_gate_latched = False  # 11-27: sent motion canceled -> gate fault latch (fault_resolved clears)
    fleet_last_error = ''     # 11-27: last worker error line for the fleet detail
    fleet_capture_error = ''  # 12-09 H-7: capture itself failed twice -> both arms ERROR until fault_resolved
    place_next = None         # 12-03: prestarted B worker waiting for its turn (go file)
    place_next_count = 0
    exec_retry = None         # 11-27: {'deadline', 'next'} while waiting for fresh joints
    self_recovery = None      # 11-27: {'n', 'at', 'state', 'key', 'reason'} automatic U pending
    self_recovery_used = {}   # 11-27: key -> automatic U attempts (max SELF_RECOVERY_MAX)
    fleet_recover_pending = False  # 11-27: fleet [복구] -> after see_center, recapture the rest
    fleet_heartbeat_lost = False   # 11-27: /fleet/heartbeat lost for 30 s (shown on screen)
    auto_reset_pending = False     # 11-27: R by itself after all objects / a fleet goal ended
    fine_stop_pending = None       # 11-27: AUTO FINE PAUSED -> a real pause once the other arm is done
    fleet_after_stop = None   # 11-27: 'reset_return' (fleet cancel = C) or 'miss_return' (lock release)

    def board_capture_command(self, folder):
        if MULTI.no_table_markers:
            return super().board_capture_command(folder)
        builder = HERE.parent / 'moveit_pick' / 'table_markers.py'
        return shlex.join([sys.executable, str(builder), 'build', '--capture', str(folder)])

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        MultiApp.instance = self
        self.multi_rois = [[], []]
        self.multi_drag = None
        self.queue = []
        self.queue_total = 0
        self.queue_started = False
        self.multi_folder = None
        self.auto_execute_pending = False
        self.work = WorkState()
        self.active_arm = None
        self.held_jobs = []
        # Concurrent mode: stage 2/3 workers run in their own slot while the
        # pick slot (motion_child) continues with the other arm's stage 1.
        self.place_child = None
        self.place_stage = None
        self.place_log_reader = self.place_log_writer = None
        self.queue_auto_started = False
        self.bg = None
        self.bg_waiting = False
        self.bg_pending_arm = None
        self.operator_paused = False
        self.return_settling = None
        self.active_object = None
        self.recovery = None
        self.manual_restart = False
        self.place_planning = False
        self.plan_wait_sample = None
        self.plan_wait_seconds = 0.0
        self.next_start_retry_at = 0.0
        self.see_center_z = {}
        self.see_center_joints = {}
        self.tcp_mount = {side: sam.fixed_6_to_tcp(self.args.urdf, side)
                          for side in ('left', 'right')}
        # Final position = the single-object UI's triangulation settings.
        PERCEPTION_SETTINGS.single_reproj_px = self.args.reproj_px
        PERCEPTION_SETTINGS.single_min_angle_deg = self.args.min_angle_deg
        PERCEPTION_SETTINGS.single_min_valid_points = self.args.min_valid_points
        self.perception = MultiROIPerception(self.sam_predictor, self.extractor, self.matcher,
                                             self.device, PERCEPTION_SETTINGS)
        self.yolo = None
        self.yolo_masks = None
        self.yolo_classes = None
        if MULTI.seg == 'yolo':
            from yolo_seg import YoloSegmenter
            if not MULTI.yolo_weights.is_file():
                raise SystemExit(f'YOLO weights not found: {MULTI.yolo_weights} (use --yolo-weights or --seg sam)')
            self.yolo = YoloSegmenter(MULTI.yolo_weights, MULTI.yolo_conf, MULTI.yolo_classes)
            print(f'YOLO-seg: {MULTI.yolo_weights} conf {MULTI.yolo_conf} classes {MULTI.yolo_classes}',
                  flush=True)
        # Team fleet link: only with --fleet (fleet:=true). Off = no import, no node.
        if MULTI.fleet:
            import atexit
            from fleet_link import FleetLink
            self.fleet = FleetLink(estop_required=MULTI.estop_required == 'true')
            self.fleet.start()
            atexit.register(self.fleet.stop)
            # 12-09 RQ-H7: WARN lines (and FLEET GOAL INFO) also go to /rosout (fleet_link.rosout_level).
            from fleet_link import RosoutTee
            if self.fleet.node is not None:
                sys.stdout = RosoutTee(sys.stdout, self.fleet.node.get_logger())
            print('FLEET: link started (fleet:=true, auto execute).', flush=True)

    # ----------------------------------------------------------- ROI input
    def _freeze(self):
        # 12-09 H-7: the failure sentence is kept for the fleet ERROR detail ('capture failed: ...').
        self.freeze_error = ''
        if not all(c.is_live() for c in self.cameras):
            self.freeze_error = 'Both UDP cameras must be LIVE.'
            print(self.freeze_error, flush=True)
            return False
        if any(c.frame.shape[:2] != (480, 640) for c in self.cameras):
            self.freeze_error = 'Expected 640x480; calibration K is for 640x480.'
            print(self.freeze_error, flush=True)
            return False
        try:
            self.T_wc, self.frozen_joints, self.frozen_stamps = self.live_poses.snapshot()
            self.T_wc_measured = [transform.copy() for transform in self.T_wc]
        except RuntimeError as exc:
            self.freeze_error = f'Cannot capture measured poses: {exc}'
            print(self.freeze_error, flush=True)
            return False
        self.frozen = [cam.frame.copy() for cam in self.cameras]
        self.capture_time_unix = time.time()
        if self.yolo is not None:
            self.status = 'FROZEN - M = YOLO-SEG + MATCH'
            print('Captured frozen stereo pair. M = YOLO-seg detection + stereo match.', flush=True)
            return True
        self.status = 'FROZEN - ONE ROI PER OBJECT IN EACH IMAGE, THEN M'
        print('Captured frozen stereo pair. Drag one ROI per object in BOTH images; M = match.',
              flush=True)
        return True

    def _yolo_detect(self):
        """Fill ROIs/masks from YOLO-seg on the frozen pair; False if a side has nothing."""
        if self.frozen is None and not self._freeze():
            return False
        if any(self.multi_rois):
            print('YOLO mode: hand-drawn ROIs are replaced by YOLO detections (--seg sam keeps them).',
                  flush=True)
        # Markers are no longer painted out before YOLO: the v2 model was retrained
        # with the table markers in view (2026-11-24).
        detections = [self.yolo.detect(image) for image in self.frozen]
        self.multi_rois = [[d['roi'] for d in side] for side in detections]
        self.yolo_masks = [[d['mask'] for d in side] for side in detections]
        self.yolo_classes = [[d['class_name'] for d in side] for side in detections]
        for name, side in zip(('LEFT', 'RIGHT'), detections):
            print(f'YOLO {name}: ' + (', '.join(f'{k+1}:{d["class_name"]} {d["score"]:.2f}'
                                               for k, d in enumerate(side)) or 'nothing'), flush=True)
        if not all(detections):
            self.status = 'YOLO FOUND NOTHING IN ONE IMAGE - R RECAPTURE'
            print(self.status, flush=True)
            return False
        return True

    def on_mouse(self, event, x, y, flags, userdata):
        if self.queue_started:
            return  # The frozen multi-object result owns the queue until completion.
        if self.capture_consumed:
            return super().on_mouse(event, x, y, flags, userdata)
        if self.motion_child is not None and self.motion_child.poll() is None:
            return
        idx, pt = self.panel_coord(x, y)
        if event == cv2.EVENT_LBUTTONDOWN:
            if self.frozen is None and not self._freeze():
                return
            self.multi_drag = (idx, pt, pt)
        elif event == cv2.EVENT_MOUSEMOVE and self.multi_drag is not None:
            self.multi_drag = (self.multi_drag[0], self.multi_drag[1], pt if idx == self.multi_drag[0]
                               else self.multi_drag[2])
        elif event == cv2.EVENT_LBUTTONUP and self.multi_drag is not None:
            side, a, b = self.multi_drag
            self.multi_drag = None
            x1, x2 = sorted((a[0], b[0]))
            y1, y2 = sorted((a[1], b[1]))
            if x2 - x1 < 10 or y2 - y1 < 10:
                return
            if len(self.multi_rois[side]) >= MAX_ROIS:
                print(f'At most {MAX_ROIS} ROIs per image.', flush=True)
                return
            self.multi_rois[side].append([int(x1), int(y1), int(x2), int(y2)])
            print(f'{("LEFT", "RIGHT")[side]} ROI {len(self.multi_rois[side])}: {[x1, y1, x2, y2]}',
                  flush=True)
        elif event == cv2.EVENT_RBUTTONDOWN:
            for k, (x1, y1, x2, y2) in enumerate(self.multi_rois[idx]):
                if x1 <= pt[0] <= x2 and y1 <= pt[1] <= y2:
                    del self.multi_rois[idx][k]
                    print(f'{("LEFT", "RIGHT")[idx]} ROI {k+1} deleted.', flush=True)
                    break

    def view(self):
        out = super().view()
        if self.fleet_heartbeat_lost:  # 11-27 fleet note: show it on the Phody screen too
            cv2.putText(out, 'FLEET HEARTBEAT LOST (30 s) - work continues', (10, 108),
                        cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 0, 255), 2)
        if self.queue_started or self.frozen is None:
            if self.queue_started:
                cv2.putText(out, f'MULTI: object {self.queue_total-len(self.queue)}/{self.queue_total}',
                            (10, 56), cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 255, 255), 2)
                status = (f'L {self.work.arms["left"]} | R {self.work.arms["right"]} '
                          f'| PICK {self.work.pick_owner or "free"} '
                          f'| CASE {self.work.basket_owner or "free"}')
                if self.bg is not None:
                    status += (f' | NEXT {self.bg["arm"][0].upper()} '
                               f'{"planning" if self.bg["child"] is not None else "ready"}')
                cv2.putText(out, status, (10, 82), cv2.FONT_HERSHEY_SIMPLEX,
                            .52, (0, 255, 255), 2)
            return out
        for side in range(2):
            for k, (x1, y1, x2, y2) in enumerate(self.multi_rois[side]):
                ox = side * sam.PANEL_W
                cv2.rectangle(out, (x1+ox, y1), (x2+ox, y2), (0, 255, 0), 2)
                cv2.putText(out, f'{("L", "R")[side]}{k+1}', (x1+ox+3, max(48, y1-4)),
                            cv2.FONT_HERSHEY_SIMPLEX, .55, (0, 255, 0), 2)
        if self.multi_drag is not None:
            side, a, b = self.multi_drag
            ox = side * sam.PANEL_W
            cv2.rectangle(out, (a[0]+ox, a[1]), (b[0]+ox, b[1]), (0, 255, 255), 2)
        return out

    def reset(self, *, observation_returned=False):
        if getattr(self, '_keep_queue', False):
            return super().reset()
        child = self.motion_child
        if child is not None and child.poll() is None and self.motion_stage != 'PLAN':
            print('STATE: motion worker still active. Stop it before resetting.', flush=True)
            return False
        if self.args.enable_execute and self.queue_started:
            if self.held_jobs or self.work.basket_owner:
                print('STATE: confirm held item and placement before resetting.', flush=True)
                return False
            if self.work.pick_owner and not observation_returned:
                if self.preview_file is None:
                    motion_attempted = self.queue_auto_started
                else:
                    motion_attempted = (self.preview_file.parent / 'approach_execution_started').exists()
                if motion_attempted:
                    print('STATE: approach motion was attempted. While paused, C can return to observation before a new capture.',
                          flush=True)
                    return False

        # Cancel planners and dispose of their results without polling through
        # the normal completion path, which could schedule the next worker.
        if (child is not None and child.poll() is None) or self.bg is not None:
            self.stop_motion()
        if child is not None:
            if child.poll() is None:
                return False
            self.motion_log_reader.close()
            self.motion_log_writer.close()
            self.motion_log_reader = self.motion_log_writer = self.motion_child = None
        if self.bg is not None and self.bg['child'] is not None:
            if self.bg['child'].poll() is None:
                return False
            self.bg['log'].close()
        self.motion_stage = None
        super().reset()
        self.multi_rois = [[], []]
        self.yolo_masks = None
        self.yolo_classes = None
        self.multi_drag = None
        self.queue = []
        self.queue_total = 0
        self.queue_started = False
        self.auto_execute_pending = False
        self.work = WorkState()
        self.active_arm = None
        self.held_jobs = []
        # Concurrent mode: stage 2/3 workers run in their own slot while the
        # pick slot (motion_child) continues with the other arm's stage 1.
        self.place_child = None
        self.place_stage = None
        self.place_log_reader = self.place_log_writer = None
        self.queue_auto_started = False
        self.bg = None
        self.bg_waiting = False
        self.bg_pending_arm = None
        self.operator_paused = False
        self.return_settling = None
        self.active_object = None
        self.recovery = None
        self.manual_restart = False
        self.place_planning = False
        self.plan_wait_sample = None
        self.plan_wait_seconds = 0.0
        self.next_start_retry_at = 0.0
        self.exec_retry = None
        self.self_recovery = None
        self.self_recovery_used = {}
        self.fine_stop_pending = None
        self.see_center_z = {}
        self.multi_folder = None
        self.multi_capture_time = None

    # ---------------------------------------------------------- perception
    def run(self):
        if self.queue_started or self.capture_consumed:
            print('Objects already recognised; R resets (queue is discarded).', flush=True)
            return
        if self.yolo is not None:
            try:
                if not self._yolo_detect():
                    return
            except Exception as exc:
                self.status = 'YOLO-SEG FAILED - SEE TERMINAL / R RESET'
                print(f'YOLO failed: {type(exc).__name__}: {exc}', flush=True)
                return
        if self.frozen is None or not self.multi_rois[0] or not self.multi_rois[1]:
            print('Freeze and draw at least one ROI in EACH image first.', flush=True)
            return
        self.status = 'MULTI PERCEPTION WORKING...'
        try:
            self._run_multi()
        except Exception as exc:
            self.status = 'MULTI PERCEPTION FAILED - SEE TERMINAL / R RESET'
            print(f'Failed: {type(exc).__name__}: {exc}', flush=True)

    def _run_multi(self):
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        folder = self.args.out_dir / f'multi_capture_{stamp}'
        folder.mkdir(parents=True, exist_ok=True)
        marker_info = None
        if not MULTI.no_table_markers and TABLE_MARKERS_PATH.is_file():
            try:
                from table_markers import TableMarkers
                poses, marker_info = TableMarkers(TABLE_MARKERS_PATH).camera_poses(
                    self.frozen, sam.K, sam.DIST)
                fk_shift = [float(np.linalg.norm(a[:3, 3] - b[:3, 3]) * 1000)
                            for a, b in zip(poses, self.T_wc_measured)]
                self.T_wc = poses
                print(f'TABLE MARKERS: camera poses from markers '
                      f'L{marker_info["left"]["markers"]} {marker_info["left"]["rmse_px"]:.2f} px, '
                      f'R{marker_info["right"]["markers"]} {marker_info["right"]["rmse_px"]:.2f} px; '
                      f'differs from joint FK by {fk_shift[0]:.0f} / {fk_shift[1]:.0f} mm', flush=True)
            except Exception as exc:
                marker_info = None
                print(f'TABLE MARKERS unavailable ({exc}); checking stereo fallback.',
                      flush=True)
        if marker_info is None and self.args.stereo_fixed_see_center:
            try:
                self.T_wc, info = sam.fixed_see_center_camera_poses(
                    self.T_wc_measured, self.frozen_joints, sam.DEFAULT_STEREO_CORRECTION)
            except RuntimeError as exc:
                if MULTI.no_table_markers:
                    raise
                raise RuntimeError(
                    'Table marker pose unavailable and fixed stereo fallback is invalid for this pose. '
                    'Recapture with at least two mapped markers visible in each camera. '
                    f'({exc})') from exc
            print(f'Fixed see_center stereo correction: max joint difference '
                  f'{info["max_joint_difference_deg"]:.2f} deg', flush=True)
        self_fix = {'applied': False, 'reason': 'disabled'}
        if marker_info is not None:
            self_fix = {'applied': False, 'reason': 'table markers'}
        elif not MULTI.no_self_correct:
            self.T_wc, self_fix = correct_right_rotation(self.T_wc, self.frozen, sam.K, sam.DIST)
            if self_fix['applied']:
                print(f'STEREO SELF-CORRECTION: right camera {self_fix["rotation_fix_deg"]:.2f} deg, '
                      f'epipolar {self_fix["median_before_px"]:.1f} -> {self_fix["median_after_px"]:.1f} px '
                      f'({self_fix["points"]} scene points)', flush=True)
            else:
                print(f'STEREO SELF-CORRECTION not applied: {self_fix.get("reason")} '
                      f'{ {k: v for k, v in self_fix.items() if k.startswith("median")} }', flush=True)
        metadata = {'capture_time_unix': float(self.capture_time_unix),
                    'joint_positions_rad': self._joint_dict(self.frozen_joints),
                    'stereo_fixed_see_center': bool(self.args.stereo_fixed_see_center),
                    'stereo_self_correction': self_fix,
                    'table_markers': marker_info}
        started = time.monotonic()
        metadata['segmentation'] = MULTI.seg
        report, overlay = self.perception.run(self.frozen, self.multi_rois, self.T_wc, folder,
                                              metadata, progress=print,
                                              masks_in=self.yolo_masks if self.yolo else None,
                                              classes=self.yolo_classes if self.yolo else None)
        print(f'TIMING MULTI perception: {time.monotonic()-started:.1f} s', flush=True)
        self.result = overlay
        objects = report['objects']
        self.topview = self.topdown_map(objects)
        cv2.imwrite(str(folder / 'topdown_map.png'), self.topview)
        self.capture_consumed = True
        self.multi_folder = folder
        # The base UI's reset() after each place clears capture_time_unix;
        # keep the recognition time separately.
        self.multi_capture_time = float(self.capture_time_unix)
        if not objects:
            self.status = 'NO CONFIRMED OBJECT - R RECAPTURE'
            print('No object passed the stereo association. R to recapture.', flush=True)
            return
        for obj in objects:
            xyz = obj['center_xyz_mm']
            print(f'  {obj["id"]} {obj.get("class_name") or ""} L{obj["left_roi"]}-R{obj["right_roi"]}: '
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
        assignments = alternating_assignments(len(objects), MULTI.first_arm)
        if self.fleet_goal is not None:
            # Requested count only; _order_by_side picks each arm's nearest of all candidates.
            assignments = assignments[:self.fleet_goal.get('need', self.fleet_goal['requested'])]
        self.queue = self._order_by_side(objects, assignments)
        self.work = WorkState()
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
        (folder / 'queue.json').write_text(json.dumps(self.queue, indent=2, ensure_ascii=False))
        print(f'STATE QUEUE: {len(objects)} object(s); '
              f'assignment={[item["assigned_arm"] for item in self.queue]}.',
              flush=True)
        self.start_next_object()

    def topdown_map(self, objects, size=(560, 640), margin=50):
        """Top view in right_base_link: objects (pick order), case, arm bases."""
        height, width = size
        image = np.full((height, width, 3), 255, np.uint8)
        bases = [('R base', np.zeros(2))]
        try:
            bases.append(('L base', self.live_poses.T_right_left[:2, 3] * 1000.0))
        except Exception:
            pass
        case_corners = None
        try:
            import yaml
            case = yaml.safe_load((_pkg_share('jetcobot_dual_control', '~/pinky_ws/src/jetcobot_dual/jetcobot_dual_control') / 'config' / 'tin_case.yaml').read_text())
            cx, cy = case['bottom_center_xyz_mm'][:2]
            case_corners = np.array([[cx-37, cy-49], [cx+37, cy-49], [cx+37, cy+49], [cx-37, cy+49]], float)
        except Exception:
            pass
        shapes = []
        for obj in objects:
            c = np.asarray(obj['center_xyz_mm'][:2], float)
            length, widthm = (obj.get('estimated_footprint_mm') or [90.0, 35.0])[:2]
            yaw = np.deg2rad(obj['object_long_yaw_deg'])
            u = np.array([np.cos(yaw), np.sin(yaw)]); v = np.array([-u[1], u[0]])
            shapes.append((obj, c, np.array([c + a*length/2*u + b*widthm/2*v
                                             for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))])))
        points = [b for _, b in bases] + [p for _, _, k in shapes for p in k]
        if case_corners is not None:
            points += list(case_corners)
        points = np.array(points)
        low, high = points.min(axis=0) - 30, points.max(axis=0) + 30
        # screen: +X up, +Y left (view from above the robot base frame)
        scale = min((height - 2*margin) / (high[0]-low[0]), (width - 2*margin) / (high[1]-low[1]))

        def px(xy):
            return (int(width - margin - (xy[1]-low[1]) * scale), int(height - margin - (xy[0]-low[0]) * scale))
        for step in range(-600, 601, 50):
            cv2.line(image, px((step, -600)), px((step, 600)), (235, 235, 235), 1)
            cv2.line(image, px((-600, step)), px((600, step)), (235, 235, 235), 1)
        for name, b in bases:
            cv2.circle(image, px(b), 8, (60, 60, 60), -1)
            cv2.putText(image, name, (px(b)[0] + 10, px(b)[1] + 4), cv2.FONT_HERSHEY_SIMPLEX, .45, (60, 60, 60), 1)
        if case_corners is not None:
            cv2.polylines(image, [np.array([px(k) for k in case_corners])], True, (40, 120, 220), 2)
            centre = px(case_corners.mean(axis=0))
            cv2.putText(image, 'CASE', (centre[0] - 20, centre[1] + 5), cv2.FONT_HERSHEY_SIMPLEX, .5, (40, 120, 220), 2)
        for order, (obj, c, corners) in enumerate(shapes, 1):
            color = (0, 150, 0)
            cv2.polylines(image, [np.array([px(k) for k in corners])], True, color, 2)
            cv2.putText(image, str(order), (px(c)[0] - 6, px(c)[1] + 6), cv2.FONT_HERSHEY_SIMPLEX, .65, color, 2)
            cv2.putText(image, f'{order}: {obj["id"]} [{c[0]:.0f}, {c[1]:.0f}] mm, {obj["object_long_yaw_deg"]:+.0f} deg',
                        (10, 18 + 18 * order), cv2.FONT_HERSHEY_SIMPLEX, .45, (0, 0, 0), 1)
        cv2.putText(image, 'Top view, right_base_link (+X up, +Y left), grid 50 mm. Numbers = pick order',
                    (10, height - 10), cv2.FONT_HERSHEY_SIMPLEX, .42, (90, 90, 90), 1)
        return image

    def _order_by_side(self, objects, assignments):
        """Keep strict alternation, but give each arm's turn the remaining object
        most on its own side (2026-11-19: a far reach tilted and could not lift)."""
        try:
            bases = {'right': np.zeros(2),
                     'left': np.asarray(self.live_poses.T_right_left[:2, 3]) * 1000.0}
        except Exception as exc:  # keep ROI order if the base transform is missing
            print(f'STATE: left base unknown ({exc}); keeping ROI order.', flush=True)
            return [dict(obj, assigned_arm=arm) for obj, arm in zip(objects, assignments)]
        remaining, queue = list(objects), []
        for arm in assignments:
            other = 'left' if arm == 'right' else 'right'

            def side_score(obj):
                xy = np.asarray(obj['center_xyz_mm'][:2], float)
                return np.linalg.norm(xy - bases[arm]) - np.linalg.norm(xy - bases[other])
            # 12-10: finger on a neighbour (finger_clearance, lane apps) -> last
            best = min(remaining, key=lambda obj: (bool(obj.get('finger_blocked')), side_score(obj)))
            remaining.remove(best)
            queue.append(dict(best, assigned_arm=arm))
        return queue

    @staticmethod
    def _joint_dict(joints):
        joints = np.asarray(joints)
        return {f'{side}_{i}_Joint': float(joints[index, i-1])
                for index, side in enumerate(('left', 'right')) for i in range(1, 7)}

    # --------------------------------------------------------------- queue
    def _load_see_center_z(self):
        """Compute each TCP's base-frame Z from MoveIt's actual named state."""
        import xml.etree.ElementTree as ET
        from rcl_interfaces.srv import GetParameters
        node = self.live_poses.node
        client = node.create_client(GetParameters,
                                    '/jetcobot_dual/move_group/get_parameters')
        if not client.wait_for_service(timeout_sec=5.0):
            raise RuntimeError('Cannot read MoveIt see_center states')
        future = client.call_async(GetParameters.Request(
            names=['robot_description_semantic']))
        deadline = time.monotonic() + 8.0
        while not future.done() and time.monotonic() < deadline:
            self.live_poses.ros.spin_once(node, timeout_sec=0.05)
        if not future.done():
            raise RuntimeError('MoveIt see_center state query timed out')
        values = future.result().values
        if len(values) != 1 or not values[0].string_value:
            raise RuntimeError('MoveIt semantic model unavailable')
        xml = ET.fromstring(values[0].string_value)
        heights = {}
        self.see_center_joints = {}
        for side in ('left', 'right'):
            rows = [row for row in xml.findall('group_state')
                    if row.get('name') == 'see_center' and
                    row.get('group') == f'arm_{side}']
            if len(rows) != 1:
                raise RuntimeError(f'No unique {side} see_center state')
            joints = {row.get('name'): float(row.get('value'))
                      for row in rows[0].findall('joint')}
            if len(joints) != 6:
                raise RuntimeError(f'Incomplete {side} see_center state')
            tcp = self.live_poses.wrist_transform(side, joints) @ self.tcp_mount[side]
            heights[side] = float(tcp[2, 3])
            self.see_center_joints[side] = joints
        print(f'STATE see_center TCP Z (each base): '
              f'{ {side: round(z*1000, 1) for side, z in heights.items()} } mm', flush=True)
        return heights

    def _watch_pick_height(self):
        side = self.work.pick_owner
        if (side is None or side not in self.see_center_z or self.work.stopped or
                self.work.arms[side] in ('paused', 'error')):
            return
        # The arm starts its approach at see_center. That initial height must
        # not release the pick area before the object has actually been lifted.
        if not any(job['arm'] == side for job in self.held_jobs):
            return
        sample = self.live_poses.samples.get(side)
        if sample is None or time.monotonic() - sample[0] > 1.5:
            return
        tcp = self.live_poses.wrist_transform(side, sample[2]) @ self.tcp_mount[side]
        z = float(tcp[2, 3])
        if self.work.release_pick_at_height(side, z, self.see_center_z[side]):
            print(f'STATE PICK RELEASED by {side.upper()}: TCP Z={z*1000:.1f} mm '
                  f'>= see_center {self.see_center_z[side]*1000:.1f} mm', flush=True)

    def _await_pick_release(self, side, timeout=5.0):
        deadline = time.monotonic() + timeout
        while self.work.pick_owner == side and time.monotonic() < deadline:
            self.live_poses.poll()
            self._watch_pick_height()
            if self.work.pick_owner == side:
                time.sleep(0.05)
        return self.work.pick_owner != side

    def _write_object_target(self, obj, number, arm, joints, stamps, assumed=None):
        folder = self.multi_folder / f'run_{number:02d}_{obj["id"]}'
        folder.mkdir(parents=True, exist_ok=True)
        yaw = float(obj['closing_axis_yaw_deg'])
        long_yaw = float(obj['object_long_yaw_deg'])
        # Position/yaw come from the single recognition (world frame). Capture
        # time and joints are refreshed so the existing stale-capture checks
        # compare against the current pose; the object is assumed not to move.
        multi = {'index': number, 'total': self.queue_total, 'id': obj['id'],
                 'original_capture_time_unix': self.multi_capture_time,
                 'assigned_arm': arm, 'peer_holding': False,
                 # 12-24 user: dual pair (sam_multi_dual_a) -> reduced gate check on its A approach
                 'dual_pair': bool(obj.get('dual_pair')),
                 # TEMP (2026-11-25, B6): right arm 15/20 mm side approach candidates when
                 # the nominal IK fails (J1 +168 deg limit at 14:27). Revisit later; see
                 # approach_goals() in moveit_pick/dual_arm_coordinator_real.py.
                 'allow_right_approach_fallback': bool(self.args.auto_fine)}
        if assumed:
            multi['assumed_start_rad'] = dict(assumed)
        target = {
            'frame': 'right_base_link',
            'object_type': 'chocobar' if assumed else None,
            'center_xyz_mm': [float(v) for v in obj['center_xyz_mm']],
            # 12-09 mnms: center z includes this approach raise (multi_roi_perception.CLASS_PRIORS)
            'approach_extra_mm': float(obj.get('approach_extra_mm', 0.0)),
            'closing_axis_yaw_deg': yaw,
            'selected_arm': arm,
            'yaw_by_side': obj.get('yaw_by_side') or {
                side: {'closing_axis_yaw_deg': yaw, 'object_long_yaw_deg': long_yaw}
                for side in ('left', 'right')},
            'selected_yaw_camera': obj.get('selected_yaw_camera') or 'right',
            'yaw_view_scores': {},
            'yaw_view_details': {},
            'object_long_yaw_deg': long_yaw,
            'valid_points': int(obj['valid_points']),
            # 12-10 (나): 'mask_centroid' = one triangulated point, no feature matches
            'matching_mode': obj.get('matching_mode'),
            'warnings': list(obj.get('warnings', [])) + [
                'multi-object queue: recognised once at the first capture'],
            'capture_time_unix': time.time(),
            'joint_positions_rad': self._joint_dict(joints),
            'joint_stamps_unix': np.asarray(stamps).tolist(),
            'urdf': str(self.args.urdf),
            'approach_mode': 'tcp_above_target',
            'observation_tcp_xy_m': [0.0, 0.0],
            'observation_above_mm': float(self.args.above_mm),
            'source': str(self.multi_folder),
            'multi_object': multi,
        }
        preview = folder / 'moveit_target.json'
        preview.write_text(json.dumps(target, indent=2, ensure_ascii=False))
        return preview, target

    def _apply_object(self, arm, preview, target, joints, stamps):
        self.active_arm = arm
        self.args.arm = arm
        self.args.group = f'arm_{arm}'
        self.args.tip_link = f'{arm}_TCP'
        self.preview_file = preview
        self.frozen_joints = np.asarray(joints)
        self.frozen_stamps = stamps
        self.capture_time_unix = target['capture_time_unix']
        self.capture_consumed = True

    def start_next_object(self):
        if self._estop_refuse('next object'):
            return
        if not self.queue:
            self.queue_started = False
            self.status = f'ALL {self.queue_total} OBJECTS DONE - R NEW CAPTURE'
            self.auto_reset_pending = True  # 11-27: back to the first screen by itself
            print(self.status, flush=True)
            return
        obj = self.queue[0]
        number = self.queue_total - len(self.queue) + 1
        assigned_arm = obj['assigned_arm']
        self._wait_arms_still(side=assigned_arm)
        try:
            _, joints, stamps = self.live_poses.snapshot()
        except RuntimeError as exc:
            self.status = 'MULTI: NO FRESH JOINTS - CHECK PI / R'
            print(f'Cannot start object {number}: {exc}', flush=True)
            self.next_start_retry_at = time.monotonic() + 2.0
            return
        if not self.work.request_pick(assigned_arm):
            self.status = f'{assigned_arm.upper()} PICK WAITING - PRODUCT AREA OCCUPIED'
            print(self.status, flush=True)
            self.next_start_retry_at = time.monotonic() + 0.5
            return
        self.active_object = self.queue.pop(0)
        self.next_start_retry_at = 0.0
        preview, target = self._write_object_target(obj, number, assigned_arm, joints, stamps)
        self._apply_object(assigned_arm, preview, target, joints, stamps)
        print(f'STATE OBJECT {number}/{self.queue_total}: {obj["id"]} -> {assigned_arm.upper()} '
              f'XYZ {np.round(target["center_xyz_mm"], 1).tolist()} mm', flush=True)
        self.auto_execute_pending = self.queue_auto_started or (MULTI.auto_execute and not self.manual_restart)
        self.select_object_type('chocobar')
        if self.motion_child is None:
            self.pause_motion('approach planner did not start', stage='PLAN')

    # ------------------------------------------- background next-arm plan
    def _start_background_plan(self, placing_arm, endpoint, *, timing=None):
        """Plan the next approach from both arms' projected endpoint."""
        if self.bg is not None or not self.queue:
            return
        obj = self.queue[0]
        arm = obj['assigned_arm']
        names = [[f'{side}_{i}_Joint' for i in range(1, 7)]
                 for side in ('left', 'right')]
        if (arm == placing_arm or self.work.arms[arm] not in ('idle', 'pick_waiting') or
                set(endpoint) != {name for row in names for name in row}):
            return
        try:
            _, _, stamps = self.live_poses.snapshot()
        except RuntimeError as exc:
            print(f'STATE: no background plan ({exc}); will plan after placement.', flush=True)
            return
        joints = np.array([[endpoint[name] for name in row] for row in names], dtype=float)
        if not np.isfinite(joints).all():
            return
        assumed = self._joint_dict(joints)
        number = self.queue_total - len(self.queue) + 1
        preview, target = self._write_object_target(obj, number, arm, joints, stamps, assumed)
        cmd = self.approach_command(preview)
        logpath = preview.parent / 'moveit_plan_background.log'
        log = logpath.open('w')
        try:
            # Own node name: two simultaneous 'dual_arm_coordinator' nodes lost
            # the place worker's get_planning_scene response (2026-11-20).
            env = dict(os.environ, JETCOBOT_COORD_NODE='dual_arm_coordinator_next_plan')
            child = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                     start_new_session=True, env=env)
        except Exception as exc:
            log.close()
            print(f'STATE: background plan did not start ({exc}).', flush=True)
            return
        self.bg = {'obj': obj, 'number': number, 'arm': arm, 'preview': preview,
                   'target': target, 'joints': joints, 'stamps': stamps, 'child': child,
                   'log': log, 'logpath': logpath, 'code': None, 'started': time.monotonic()}
        timing = timing or f'while {placing_arm.upper()} returns to see_center'
        self.bg['timing'] = timing
        print(f'STATE NEXT PLAN: object {number} -> {arm.upper()} {timing}; log={logpath}',
              flush=True)

    def _poll_background(self):
        bg = self.bg
        if bg is None or bg['child'] is None:
            return
        code = bg['child'].poll()
        if code is None:
            return
        bg['log'].close()
        bg['child'] = None
        bg['code'] = code
        print(f'STATE NEXT PLAN exit={code} in {time.monotonic() - bg["started"]:.1f} s; '
              f'log={bg["logpath"]}', flush=True)
        if code != 0:
            try:
                print(''.join(bg['logpath'].read_text().splitlines(True)[-12:]), end='', flush=True)
            except OSError:
                pass
        if self.bg_waiting:
            self._record_stationary_plan_wait()
            self._adopt_background()
        elif not self.queue_auto_started and self.plan_ready and self._background_usable(bg):
            self.status = 'APPROACH PLANS READY - E EXECUTE'

    def _background_usable(self, bg):
        if bg['code'] != 0:
            return False
        try:
            summary = json.loads((bg['preview'].parent / 'moveit_plan_summary.json').read_text())
        except (OSError, ValueError):
            return False
        age = time.time() - bg['target']['capture_time_unix']
        return (summary.get('selected_arm') == bg['arm'] and
                summary.get('execution_allowed') is not False and
                age < self.args.max_capture_age - 15)

    def _prepare_next_at_return(self, placing_arm, endpoint):
        bg = self.bg
        if bg is not None and bg['child'] is None:
            assumed = bg['target']['multi_object']['assumed_start_rad']
            drift = max(abs(endpoint[name] - value) for name, value in assumed.items())
            if self._background_usable(bg) and np.rad2deg(drift) <= self.args.max_state_change_deg:
                return
            print('STATE: advance plan does not match the return; planning from its endpoint.',
                  flush=True)
            self.bg = None
        self._start_background_plan(placing_arm, endpoint)

    def _adopt_background(self):
        bg, self.bg = self.bg, None
        self.bg_waiting = False
        arm = bg['arm']
        usable = bool(self.queue and self.queue[0] is bg['obj'] and
                      self._background_usable(bg))
        super().reset()  # per-object UI state only; queue and work state are kept
        if not usable:
            print(f'STATE: background plan not usable (exit={bg["code"]}); '
                  'planning from the current pose.', flush=True)
            self.start_next_object()
            return
        if not self.work.request_pick(arm):
            self.status = f'{arm.upper()} PICK WAITING - PRODUCT AREA OCCUPIED'
            print(self.status, flush=True)
            self.next_start_retry_at = time.monotonic() + 0.5
            return
        self.active_object = self.queue.pop(0)
        self._apply_object(arm, bg['preview'], bg['target'], bg['joints'], bg['stamps'])
        self.selected_object_type = 'chocobar'
        self.args.object_type = 'chocobar'
        self.plan_ready = True
        print(f'STATE OBJECT {bg["number"]}/{self.queue_total}: {bg["obj"]["id"]} -> '
              f'{arm.upper()} (approach planned {bg["timing"]})', flush=True)
        now = time.monotonic()
        self.return_settling = {'after': now, 'deadline': now + 8.0,
                                'sample': None, 'since': None}
        self.status = 'WAITING FOR FRESH STABLE JOINTS'

    def _poll_return_settling(self):
        settling = self.return_settling
        now = time.monotonic()
        if now >= settling['deadline']:
            self.return_settling = None
            self.pause_motion('joint feedback did not settle after see_center return', stage='PLAN')
            return
        samples = [self.live_poses.samples.get(side) for side in ('left', 'right')]
        if any(sample is None or sample[0] < settling['after'] or now - sample[0] > 1.5
               for sample in samples):
            settling.update(sample=None, since=None)
            return
        received = tuple(sample[0] for sample in samples)
        if abs(received[0] - received[1]) > 0.75:
            settling.update(sample=None, since=None)
            return
        previous = settling['sample']
        if previous and not all(new > old for new, old in zip(received, previous[0])):
            return
        joints = np.array([list(sample[2].values()) for sample in samples])
        if previous is None or np.rad2deg(np.max(np.abs(joints - previous[1]))) > 0.3:
            settling['since'] = min(received)
            settling['sample'] = (received, joints)
            return
        if min(received) - settling['since'] < 0.5:
            return
        self.return_settling = None
        if self.queue_auto_started or (MULTI.auto_execute and not self.manual_restart):
            self.start_motion(execute=True)
        else:
            self.status = 'PLAN READY - E EXECUTE'

    def _wait_arms_still(self, timeout=8.0, tol_deg=0.3, needed=2, *, require_new_samples=False,
                         side=None):
        """After a return the joints still settle (1.14 deg in 1 s, 2026-11-19).

        side: only that arm must be still (the other arm may be placing)."""
        deadline = time.monotonic() + timeout
        previous, previous_stamps, still = None, None, 0
        while time.monotonic() < deadline:
            end = time.monotonic() + 0.5
            while time.monotonic() < end:
                self.live_poses.poll()
                time.sleep(0.02)
            try:
                _, joints, stamps = self.live_poses.snapshot()
            except RuntimeError:
                continue
            if require_new_samples and previous_stamps is not None and not np.all(stamps > previous_stamps):
                continue
            previous_stamps = stamps
            if side is not None:
                joints = joints[0 if side == 'left' else 1]
            if previous is not None and np.rad2deg(np.max(np.abs(joints - previous))) <= tol_deg:
                still += 1
                if still >= needed:
                    return True
            else:
                still = 0
            previous = joints
        if not require_new_samples:
            print('MULTI: arms did not settle within 8 s; continuing.', flush=True)
        return False

    def _refresh_target_joints(self):
        """Queue targets are world-frame: re-stamp joints/time to the current pose."""
        _, joints, stamps = self.live_poses.snapshot()
        target = json.loads(self.preview_file.read_text())
        target['joint_positions_rad'] = self._joint_dict(joints)
        target['joint_stamps_unix'] = np.asarray(stamps).tolist()
        target['capture_time_unix'] = time.time()
        target.get('multi_object', {}).pop('assumed_start_rad', None)
        self.preview_file.write_text(json.dumps(target, indent=2, ensure_ascii=False))
        self.frozen_joints = np.asarray(joints)
        self.frozen_stamps = stamps
        self.capture_time_unix = target['capture_time_unix']

    def approach_command(self, preview, execute=False):
        return [*super().approach_command(preview, execute), '--joint-goal']

    def start_motion(self, execute=False):
        if self._estop_refuse('motion'):
            return
        if self.return_settling is not None:
            return
        if (self.queue_started and self.execute_phase == 'approach' and self.preview_file is not None
                and self.frozen_joints is not None):
            # Only the assigned arm matters: the other arm may be placing meanwhile.
            row = 0 if self.active_arm == 'left' else 1
            try:
                _, joints, _ = self.live_poses.snapshot()
                drift = float(np.rad2deg(np.max(np.abs(joints[row] - self.frozen_joints[row]))))
            except RuntimeError:
                drift = 0.0
            if drift > self.args.max_state_change_deg:
                print(f'MULTI: {self.active_arm} moved {drift:.2f} deg since this object\'s plan; '
                      're-planning from the current pose (object position is world-frame).', flush=True)
                self._wait_arms_still(side=self.active_arm)
                self._refresh_target_joints()
                self.plan_ready = False
                self.auto_execute_pending = self.queue_auto_started or (MULTI.auto_execute and not self.manual_restart)
                return super().start_motion(execute=False)
        self.args.joint_goal_pick = True
        self.args.fine_moveit_planning = MULTI.fine_moveit_planning == 'true'
        result = super().start_motion(execute=execute)
        if execute and self.execute_phase == 'approach' and self.motion_child is not None:
            self.queue_auto_started = True
            self.manual_restart = False
        return result

    def _launch_worker(self, stage, script, args, folder):
        if self._estop_refuse('worker'):
            return
        if MULTI.concurrent_pick_place and stage in PLACE_STAGES:
            return self._launch_place_worker(stage, script, args, folder)
        if self.motion_child is not None:
            raise RuntimeError('Another state_pick worker is already active')
        folder.mkdir(parents=True, exist_ok=True)
        logpath = folder / f'{stage.lower()}_{datetime.now():%Y%m%d_%H%M%S_%f}.log'
        self.motion_log_writer = logpath.open('w')
        self.motion_log_reader = logpath.open('r')
        try:
            self.motion_child = subprocess.Popen(
                [str(self.args.motion_python), str(script), *args],
                stdout=self.motion_log_writer, stderr=subprocess.STDOUT,
                start_new_session=True)
        except Exception:
            self.motion_log_reader.close()
            self.motion_log_writer.close()
            self.motion_log_reader = self.motion_log_writer = None
            raise
        self.motion_stage = stage
        self.place_planning = False
        self.status = f'STATE {stage}: {self.motion_child.pid}'
        print(f'{self.status}; log={logpath}', flush=True)

    def _launch_place_worker(self, stage, script, args, folder):
        """Concurrent mode: stage 2/3 worker beside the pick worker."""
        if self.place_child is not None:
            raise RuntimeError('Another placement worker is already active')
        if self._take_place_next(stage, args, folder):
            return
        folder.mkdir(parents=True, exist_ok=True)
        logpath = folder / f'{stage.lower()}_{datetime.now():%Y%m%d_%H%M%S_%f}.log'
        writer = logpath.open('w')
        reader = logpath.open('r')
        # Own node name: two simultaneous 'dual_arm_coordinator' nodes lost
        # service replies (2026-11-20).
        env = dict(os.environ, JETCOBOT_COORD_NODE='dual_arm_coordinator_place')
        try:
            child = subprocess.Popen(
                [str(self.args.motion_python), str(script), *args],
                stdout=writer, stderr=subprocess.STDOUT, start_new_session=True, env=env)
        except Exception:
            reader.close()
            writer.close()
            raise
        self.place_child, self.place_stage = child, stage
        self.place_log_reader, self.place_log_writer = reader, writer
        print(f'STATE {stage} ({job_arm(args)}): {child.pid}; log={logpath}', flush=True)

    def _poll_place_worker(self):
        child, stage = self.place_child, self.place_stage
        pending = self.place_log_reader.read()
        if pending:
            print(pending, end='', flush=True)
            self._on_place_output(stage, pending)
        if child.poll() is None:
            return
        try:
            self._finish_custom(child, stage)
        except Exception as exc:
            self.pause_motion(f'{stage} handoff failed: {exc}', stage=stage)

    def _on_place_output(self, stage, text):
        """Placement worker output hook (12-02; used by sam_multi_lane.py only)."""

    # ------------------------------------------------ 12-03 B worker prestart (user decision (가))
    # Every B worker spent 2-5 s on process start, ROS connections and ready() before it
    # could plan (15:28 run: B return 3 + 4.9 s, B enter 2-3.7 s). In concurrent mode the next
    # B worker of a job is started early and waits for a go file: B return when C starts,
    # B enter when the grasp worker starts. When its turn comes _launch_place_worker writes
    # the go file and takes it over as place_child instead of starting a new process. It reads
    # the checkpoint, the held object and the measured arms only after go. No prestarted
    # worker (or it already exited) -> a new worker as before.
    def _place_command(self, job, stage):
        side = job['arm']
        checkpoint = str((job['folder'] / 'placement_checkpoint.json').resolve())
        workers = HERE.parent / 'right_place_trial'
        if stage == 'STAGE2_ENTER':
            return workers / 'coordinated_right_case.py', [
                '--execute', '--place', '--from-pick', '--transport-stage', 'enter',
                '--arm', side, '--checkpoint', checkpoint,
                # 12-10 (fleet only): grip check at pre_place (grip_check.py)
                *(['--grip-check'] if self.fleet_goal is not None else [])]
        if stage == 'STAGE2_RETURN':
            return workers / 'coordinated_right_case.py', [
                '--execute', '--transport-stage', 'return', '--arm', side,
                '--checkpoint', checkpoint]
        return workers / 'stage3_place.py', ['--placing', side, '--checkpoint', checkpoint]

    def _map_place_script(self, script):
        return Path(script)    # sam_multi_lane.py: coordinated_right_case.py -> lane_case.py

    def _drop_place_next(self, why):
        nxt, self.place_next = self.place_next, None
        if nxt is None:
            return
        child = nxt['child']
        if child.poll() is None:
            child.send_signal(signal.SIGINT)
            try:
                child.wait(timeout=5.)
            except subprocess.TimeoutExpired:
                print(f'STATE: prestarted worker still active, PID={child.pid}.', flush=True)
        nxt['reader'].close()
        nxt['writer'].close()
        print(f'STATE: prestarted {nxt["stage"]} ({nxt["arm"]}) dropped ({why}); '
              f'log={nxt["log"]}', flush=True)

    def _prestart_place(self, job, stage):
        if not (MULTI.concurrent_pick_place and self.args.enable_execute):
            return
        if self.place_next is not None:
            if self.place_next['child'].poll() is None:
                return                       # one waiting worker at a time
            self._drop_place_next('it exited before its turn')
        script, args = self._place_command(job, stage)
        folder = job['folder']
        folder.mkdir(parents=True, exist_ok=True)
        go = folder / f'.go_{stage.lower()}'
        go.unlink(missing_ok=True)
        logpath = folder / f'{stage.lower()}_{datetime.now():%Y%m%d_%H%M%S_%f}.log'
        writer = logpath.open('w')
        reader = logpath.open('r')
        # Own node name per prestart: two nodes with one name lost service replies (11-20).
        MultiApp.place_next_count += 1
        env = dict(os.environ,
                   JETCOBOT_COORD_NODE=f'dual_arm_coordinator_prestart_{MultiApp.place_next_count}')
        try:
            child = subprocess.Popen(
                [str(self.args.motion_python), str(self._map_place_script(script)), *args,
                 '--go-file', str(go)],
                stdout=writer, stderr=subprocess.STDOUT, start_new_session=True, env=env)
        except Exception as exc:
            reader.close()
            writer.close()
            print(f'STATE: {stage} prestart failed ({exc}); it starts at its turn.', flush=True)
            return
        self.place_next = {'stage': stage, 'arm': job['arm'], 'folder': folder, 'child': child,
                           'reader': reader, 'writer': writer, 'go': go, 'log': logpath}
        print(f'STATE {stage} ({job["arm"]}) prestarted: {child.pid}; waits for its turn; '
              f'log={logpath}', flush=True)

    def _take_place_next(self, stage, args, folder):
        if self._estop_refuse('prestarted place worker'):
            return False
        nxt = self.place_next
        if nxt is None or (nxt['stage'], nxt['arm'], nxt['folder']) != (stage, job_arm(args), folder):
            return False
        if nxt['child'].poll() is not None:
            self._drop_place_next(f'it exited ({nxt["child"].returncode}) before its turn')
            return False
        self.place_next = None
        nxt['go'].touch()
        self.place_child, self.place_stage = nxt['child'], stage
        self.place_log_reader, self.place_log_writer = nxt['reader'], nxt['writer']
        print(f'STATE {stage} ({nxt["arm"]}): prestarted worker {nxt["child"].pid} goes; '
              f'log={nxt["log"]}', flush=True)
        return True

    def start_grasp(self, automatic=False):
        if self._estop_refuse('grasp'):
            return
        before = self.motion_child
        if self.fleet_goal is not None and self.preview_file is not None:
            # 12-10 (fleet only): the grasp worker checks the gripper after the 5 cm lift and
            # at see_center (grip_check.py); attempt = this object's try (misses + 1).
            target = json.loads(self.preview_file.read_text())
            target['grip_check'] = {'attempt': int((self.active_object or {}).get('grip_misses', 0)) + 1}
            self.preview_file.write_text(json.dumps(target, indent=2, ensure_ascii=False))
        super().start_grasp(automatic=automatic)
        if (self.motion_child is not None and self.motion_child is not before and
                self.active_arm is not None and self.preview_file is not None):
            self._prestart_place({'arm': self.active_arm, 'folder': self.preview_file.parent},
                                 'STAGE2_ENTER')

    def _start_place(self, job):
        side = job['arm']
        if self.work.basket_owner != side:
            if not self.work.request_place(side):
                self.status = f'{side.upper()} PLACE WAITING - BASKET OCCUPIED'
                print(self.status, flush=True)
                return
        (job['folder'] / 'placement_checkpoint.json').unlink(missing_ok=True)
        script, args = self._place_command(job, 'STAGE2_ENTER')
        self._launch_worker('STAGE2_ENTER', script, args, job['folder'])
        job['stage'], job['stage_ok'] = 'STAGE2_ENTER', False  # 11-27: for U (_recover_place)

    def _continue_place(self, job, stage):
        script, args = self._place_command(job, stage)
        self._launch_worker(stage, script, args, job['folder'])
        job['stage'], job['stage_ok'] = stage, False  # 11-27: for U (_recover_place)
        if stage == 'STAGE3_PLACE':
            self._prestart_place(job, 'STAGE2_RETURN')   # 12-03: waits until C is done
        if stage == 'STAGE2_RETURN' and not MULTI.concurrent_pick_place:
            self.bg_pending_arm = job["arm"]  # plan the next approach from the return endpoint

    def _finish_custom(self, child, stage):
        separate = child is self.place_child
        reader, writer = ((self.place_log_reader, self.place_log_writer) if separate
                          else (self.motion_log_reader, self.motion_log_writer))
        rest = reader.read()
        if rest:
            print(rest, end='', flush=True)
        reader.close()
        writer.close()
        if separate:
            self.place_log_reader = self.place_log_writer = self.place_child = None
            self.place_stage = None
        else:
            self.motion_log_reader = self.motion_log_writer = self.motion_child = None
            self.motion_stage = None
        code = child.returncode
        print(f'STATE {stage} worker exit={code}', flush=True)
        if code == GRIP_DROPPED_EXIT and stage == 'STAGE2_ENTER' and self.held_jobs:
            self._grip_dropped_at_pre_place(self.held_jobs[0])
            return
        if code != 0:
            self.bg_waiting = False
            self.pause_motion(f'{stage} worker exit={code}', stage=stage)
            return
        if stage in PLACE_STAGES and self.held_jobs:
            self.held_jobs[0]['stage_ok'] = True  # 11-27: for U (_recover_place)
        if self.fleet is not None and stage == 'STAGE3_PLACE':
            self.fleet_placed += 1
            if self.fleet_goal is not None and self.held_jobs:
                # 12-04 (관제 K-S2): 담은 수를 클래스별로도 센다(feedback · 결과 placed).
                self._fleet_count(self.fleet_goal['placed_by'], [self.held_jobs[0].get('class_name')])
            # 11-27: the item is in the basket; B return no longer counts as holding.
            if self.held_jobs:
                self.held_jobs[0]['fleet_released'] = True
        if self.operator_paused:
            print(f'STATE: paused; {stage} finished, next placement stage not started.', flush=True)
            return
        job = self.held_jobs[0]
        if stage == 'STAGE3_PLACE':
            self._continue_place(job, 'STAGE2_RETURN')
            return
        if self.work.pick_owner == job['arm'] and not self._await_pick_release(job['arm']):
            self.pause_motion('TCP has not reached see_center Z after placement', stage='PLACE')
            return
        if stage == 'STAGE2_ENTER':
            self._continue_place(job, 'STAGE3_PLACE')
            return
        self.work.returned_from_place(job['arm'])
        self.held_jobs.pop(0)
        if separate:
            # The pick slot owns active_arm/active_object; it starts the next
            # object by itself (poll_motion).
            if self.held_jobs:
                self._start_place(self.held_jobs[0])
            elif not self.queue and self.motion_child is None and self.active_arm is None:
                self.queue_started = False
                self.status = f'ALL {self.queue_total} OBJECTS DONE - R NEW CAPTURE'
                self.auto_reset_pending = True  # 11-27: back to the first screen by itself
                print(self.status, flush=True)
            return
        self.active_arm = None
        self.active_object = None
        if self.held_jobs:
            self._start_place(self.held_jobs[0])
        elif self.bg is not None:
            self.bg_waiting = True
            if self.bg['child'] is None:
                self._adopt_background()
            else:
                self.status = f'WAITING FOR {self.bg["arm"].upper()} APPROACH PLAN'
                print(f'STATE: {self.status}', flush=True)
        elif self.queue:
            super().reset()
            self.start_next_object()
        else:
            self.queue_started = False
            self.status = f'ALL {self.queue_total} OBJECTS DONE - R NEW CAPTURE'
            self.auto_reset_pending = True  # 11-27: back to the first screen by itself
            print(self.status, flush=True)

    def _record_stationary_plan_wait(self):
        now = time.monotonic()
        waiting = (self.queue_started and not self.operator_paused and
                   ((self.motion_stage == 'PLAN' and self.motion_child is not None and
                     self.motion_child.poll() is None) or
                    (self.motion_stage == 'STAGE2_ENTER' and self.place_planning) or
                    (self.bg_waiting and self.bg and self.bg['child'] is not None)))
        samples = [self.live_poses.samples.get(side) for side in ('left', 'right')]
        if waiting and all(sample is not None and now - sample[0] <= 0.5 for sample in samples):
            received = tuple(sample[0] for sample in samples)
            previous = self.plan_wait_sample
            if previous is not None and not all(new > old for new, old in zip(received, previous[1])):
                return
            joints = np.array([list(sample[2].values()) for sample in samples])
            if previous is not None and np.rad2deg(np.max(np.abs(joints - previous[2]))) <= 0.3:
                elapsed = now - previous[0]
                if elapsed <= 0.5:
                    self.plan_wait_seconds += elapsed
            self.plan_wait_sample = (now, received, joints)
            return
        if not waiting and self.plan_wait_seconds > 0:
            seconds = self.plan_wait_seconds
            print(f'TIMING BOTH ARMS STATIONARY WAITING FOR PLAN: {seconds:.3f} s', flush=True)
            try:
                with (self.multi_folder / 'stationary_plan_wait.jsonl').open('a') as log:
                    obj = self.active_object or (self.queue[0] if self.queue else None)
                    log.write(json.dumps({'unix_time': time.time(), 'seconds': round(seconds, 3),
                                          'object': obj['id'] if obj else None}) + '\n')
            except OSError as exc:
                print(f'STATE: could not write planning wait measurement: {exc}', flush=True)
            self.plan_wait_seconds = 0.0
        self.plan_wait_sample = None

    def _fleet_tick(self):
        """Main thread only (R13): take fleet commands, then publish an app snapshot."""
        for command in self.fleet.pop_commands():
            if command.get('type') == 'fill':
                self._fleet_start_fill(command)
            elif command.get('type') == 'cancel':
                if self.fleet_goal is not None and self.fleet_goal['goal'] == command.get('goal'):
                    self.fleet_goal['canceled'] = True
                    # Same stop as P. TODO(DECIDE-9): a held item stays held (11-26 meeting).
                    self.pause_motion('fleet canceled')
                    # 11-27 user decision: fleet reset (cancel) = C after the stop.
                    self.fleet_after_stop = 'reset_return'
            elif command.get('type') == 'resume':
                # 11-27 user decision: fleet resume = U.
                # 11-27 Pode fleet: [복구] = set_pause(false) -> back to see_center (C, or
                # both arms to see_center + open grippers when C is not possible), then
                # recapture and fill only the remaining items. (U is Phody's own retry.)
                goal = self.fleet_goal
                if goal is not None and goal.get('returned') and not self.operator_paused:
                    print(f'FLEET: [복구] from arm_{command.get("arm")} -> recapture remaining',
                          flush=True)
                    self._fleet_recapture()
                elif self.operator_paused:
                    print(f'FLEET: [복구] from arm_{command.get("arm")} -> see_center, then '
                          'recapture remaining', flush=True)
                    self.fleet_recover_pending = goal is not None
                    self.fleet_after_stop = 'recover'
            elif command.get('type') == 'pause':
                # 11-27 Pode fleet: set_pause(true) = P. 12-09 RQ-H2: forced PAUSED is the same P.
                self.pause_motion(command.get('reason') or 'fleet set_pause(true)')
            elif command.get('type') == 'forced_error':
                # 12-09 RQ-H2 (test mode): stop holding the item, like a Pi bridge restart, and end
                # the goal CANCELED; held items go to uncertain (_fleet_end, H-10) and are not
                # picked on. The arm state shows ERROR until clear + fault_resolved (fleet_link).
                print(f'FLEET: {command.get("reason")} -> stopping, goal ended CANCELED.', flush=True)
                if (self.operator_paused or self.motion_child is not None or
                        self.place_child is not None or self.queue_started):
                    self.pause_motion(command.get('reason'))
                if self.fleet_goal is not None:
                    goal = self.fleet_goal
                    self._fleet_end(False, self.fleet_placed - goal['placed_start'], 'CANCELED')
            elif command.get('type') == 'estop':
                self._fleet_estop(command)
            elif command.get('type') == 'estop_release':
                # 12-16 RQ-H8 (2-2절 6번): no motion by itself. fleet_link shows ERROR while
                # there is something to clean up (H-15), else the state the app is in.
                cleanup = list(self.fleet.estop_cleanup)
                print('FLEET: ESTOP released; nothing moves by itself. ' +
                      (f'After ESTOP: {", ".join(cleanup)} -> ERROR; clean up, fault_resolved, '
                       'then [복구].' if cleanup else 'Nothing to clean up.'), flush=True)
            elif command.get('type') == 'bridge_restart':
                # 11-27 user decision: a Pi bridge restart is a restart ([초기화]) like an app
                # restart: new boot_id (fleet_link), stop, and drop the goal (the fleet sends a
                # new fill_basket for the rest on [복구]; it ignores this late result).
                if self.fleet.estop_blocked():   # 12-16 H-15: gate and pose unknown after it
                    self.fleet.add_estop_cleanup(['bridge restarted'])
                print(f'FLEET: {command.get("why")} -> new boot_id; stopping, goal dropped. '
                      'Check the robot, then C / R before the next goal.', flush=True)
                if (self.operator_paused or self.motion_child is not None or
                        self.place_child is not None or self.queue_started):
                    self.pause_motion(f'fleet: {command.get("why")}')
                if self.fleet_goal is not None:
                    goal = self.fleet_goal
                    self._fleet_end(False, self.fleet_placed - goal['placed_start'], 'CANCELED')
            elif command.get('type') == 'heartbeat':
                self.fleet_heartbeat_lost = bool(command.get('lost'))
                print('FLEET: /fleet/heartbeat ' + ('LOST for 30 s; work continues' if
                      self.fleet_heartbeat_lost else 'back'), flush=True)
            elif command.get('type') == 'capture_error_clear':
                # 12-09 H-7: fault_resolved after a capture failure ERROR.
                print(f'FLEET: capture error cleared ({self.fleet_capture_error})', flush=True)
                self.fleet_capture_error = ''
            elif command.get('type') == 'gate_reset':
                # 11-27 (가): fleet fault_resolved -> gate reset_execution_fault result.
                print(f'FLEET: gate reset {"OK" if command.get("ok") else "FAILED"}: '
                      f'{command.get("message")}', flush=True)
                if command.get('ok'):
                    self.fleet_gate_latched = False
            elif command.get('type') == 'lock_release':
                # 11-27 meeting: lock release = both arms to see_center + open grippers,
                # motors stay on (the same worker as the missed-grasp U recovery).
                print(f'FLEET: lock released on arm_{command.get("arm")} -> see_center + open grippers',
                      flush=True)
                # 11-27 fleet note: the goal stays open (PAUSED); items dropped by the gripper
                # opening are reported as uncertain when the goal ends.
                self.pause_motion('fleet lock released')
                self.fleet_after_stop = 'miss_return'
            else:
                print(f'FLEET: unknown command {command}', flush=True)
        if self.fleet_goal is not None:
            self._fleet_check_goal_end()
        if (self.fleet_after_stop is not None and self.motion_child is None and
                not (self.bg and self.bg['child'] is not None) and not self.fleet.estop_blocked()):
            action, self.fleet_after_stop = self.fleet_after_stop, None
            if action == 'reset_return':
                self.start_reset_return()   # same as C while paused
            elif action == 'recover':
                self.start_reset_return()   # C
                if self.motion_child is None:  # C not possible (holding / placing)
                    self.start_miss_return()
                if self.motion_child is None:
                    self.fleet_recover_pending = False
                    print('STATE: [복구] could not start a see_center return; check the robot.',
                          flush=True)
            else:
                self.start_miss_return()
        goal = self.fleet_goal
        if (goal is not None and goal.get('returned') and self.fleet_recover_pending and
                not self.operator_paused):
            self.fleet_recover_pending = False
            self._fleet_recapture()
        self._fleet_write_snapshot()

    def _fleet_estop(self, command):
        """12-16 RQ-H8 (7회차 2-2절 2 · 6번): stop like a forced ERROR, end the goal ESTOP, drop
        everything scheduled, and note what needs a person after the release (H-15)."""
        print(f'FLEET: ESTOP ({command.get("source")}) -> stopping; servos and grippers stay on.',
              flush=True)
        cleanup = []
        if any(not job.get('fleet_released') for job in self.held_jobs):   # same as ArmState.holding
            cleanup.append('holding item')
        returns = getattr(self, '_return_runs', None)
        moving = (self.motion_child is not None or self.place_child is not None or
                  bool(returns and any(run['child'].poll() is None for run in returns().values())))
        if self.fleet_goal is not None or self.queue_started:
            cleanup.append('fill interrupted')
        elif moving:
            cleanup.append('motion interrupted')
        if self.fleet_capture_error:
            cleanup.append('ERROR before ESTOP')
        if self.operator_paused or moving or self.queue_started:
            self.pause_motion('fleet ESTOP')   # 'fleet ...': no self-recovery, no B return resend
        idle_stop = getattr(self, '_idle_scan_stop', None)
        if idle_stop is not None:
            idle_stop()                       # see_left worker started while idle
        self._drop_place_next('ESTOP')
        if self.fleet_goal is not None:
            goal = self.fleet_goal
            self._fleet_end(False, self.fleet_placed - goal['placed_start'], ESTOP)
        # Dropped: nothing resumes by itself after the release.
        self.fleet_after_stop = None
        self.fleet_recover_pending = False
        self.self_recovery = None
        self.auto_reset_pending = False
        if self.fleet_gate_latched:
            cleanup.append('gate latched')
        self.fleet.add_estop_cleanup(cleanup)

    def _estop_refuse(self, what, quiet=False):
        """12-16 RQ-H8 (2-2절 2번): checked again right before a motion starts."""
        if self.fleet is None or not self.fleet.estop_blocked():
            return False
        if not quiet:
            print(f'ESTOP: {what} not started (emergency stop).', flush=True)
        return True

    def _fleet_idle(self):
        return (all(state == 'idle' for state in self.work.arms.values()) and
                not self.queue_started and not self.operator_paused and not self.held_jobs and
                self.motion_child is None and self.place_child is None and self.fleet_goal is None)

    def _fleet_start_fill(self, command):
        """Same steps a person does: R reset -> capture -> M (YOLO + match) -> auto execute."""
        if self._estop_refuse('fill goal'):   # 12-16: a fill taken just before the ESTOP
            self.fleet.finish_fill(command['goal'], False, 0, ESTOP)
            return
        if not self._fleet_idle() or self.reset() is False:
            # 12-03 log only: say which condition refused the goal.
            why = ([f'{arm}={state}' for arm, state in self.work.arms.items() if state != 'idle'] +
                   [text for flag, text in (
                       (self.queue_started, 'queue running'),
                       (self.operator_paused, 'PAUSED (C or resume first)'),
                       (self.held_jobs, 'holding an item'),
                       (self.motion_child is not None, 'pick worker running'),
                       (self.place_child is not None, 'place worker running'),
                       (self.fleet_goal is not None, 'goal still open')) if flag]
                   or ['reset refused'])
            print(f'FLEET NOT_READY: {", ".join(why)}.', flush=True)
            self.fleet.finish_fill(command['goal'], False, 0, 'NOT_READY')
            return
        items = command['items']
        # 12-04 (관제 K-S1): 종류별 요청 수. need_by = 클래스별 남은 수(큐 한도), class_kind = 결과에 쓸
        # 팀 상품 코드. 종류는 섞어 가까운 순으로 담는다(12-04 사용자 결정 (가)).
        need_by, class_kind = {}, {}
        for kind, cls, count in items:
            need_by[cls] = need_by.get(cls, 0) + int(count)
            class_kind.setdefault(cls, kind)
        self.fleet_goal = {'goal': command['goal'], 'order_id': command['order_id'],
                           'classes': set(need_by),
                           'requested': sum(need_by.values()),
                           'requested_by': dict(need_by), 'need_by': dict(need_by),
                           'class_kind': class_kind, 'placed_by': {}, 'dropped_by': {},
                           'found_by': {},
                           'found': None, 'placed_start': self.fleet_placed,
                           'captured': False, 'canceled': False, 'error': False}
        self.fleet_spares = []
        self.fleet_last_error = ''
        print(f'FLEET GOAL {command["order_id"]}: {[(k, n) for k, _, n in items]}', flush=True)
        self._fleet_write_snapshot()  # feedback shows CAPTURING while perception runs
        if self._freeze():
            self.run()
            # run() catches perception exceptions and only sets a ... FAILED status.
            failed = self.fleet_goal['found'] is None and 'FAILED' in str(self.status)
        else:
            failed = True  # cameras not LIVE / no measured poses
        self.fleet_goal['captured'] = True
        self.fleet_goal['error'] = failed

    def _fleet_candidates(self, objects):
        """Requested classes only (fleet goal)."""
        # 12-09 RQ-H5: a forced hide_kind (test mode) drops that class as if it were not seen.
        hidden = self.fleet.hidden_class()
        if hidden is not None:
            print(f'FLEET: forced hide_kind -> {hidden} not counted.', flush=True)
        found = [obj for obj in objects if obj.get('class_name') in self.fleet_goal['classes']
                 and obj.get('class_name') != hidden]
        self.fleet_goal['found'] = len(found)
        self.fleet_goal['found_by'] = {}
        self._fleet_count(self.fleet_goal['found_by'], [obj.get('class_name') for obj in found])
        return found

    @staticmethod
    def _fleet_count(counts, classes):
        for cls in classes:
            counts[cls] = counts.get(cls, 0) + 1

    def _fleet_held_classes(self):
        """Classes of the items still held (FillBasket.uncertain), PH-09."""
        held = [job.get('class_name') for job in self.held_jobs if not job.get('fleet_released')]
        # 12-04 사용자 결정(관제 K-S2 · K-V5 질문 4): 집기 단계(A)에서 이미 쥔 물건도 uncertain에 넣는다.
        # 앱은 그리퍼가 실제로 닫혔는지 모르므로 하강을 시작한 물건(descend_attempt.json, U 복구와 같은
        # 기준)을 쥔 것으로 센다. 그래서 잡기에 실패한 물건도 uncertain에 들어갈 수 있다.
        # 들어 올려 held_jobs에 넘어간 물건은 위에서 이미 셌으므로 뺀다.
        obj = self.active_object
        if (obj is not None and not obj.get('fleet_dropped') and self.preview_file is not None and
                (self.preview_file.parent / 'descend_attempt.json').exists() and
                not any(job['arm'] == self.active_arm for job in self.held_jobs)):
            held.append(obj.get('class_name'))
        return held

    def _fleet_kinds(self, goal, by_class):
        """{class: n} -> {team kind: n} for the fleet (0 left out)."""
        out = {}
        for cls, n in by_class.items():
            if not n:
                continue
            kind = goal['class_kind'].get(cls)
            if kind is None:
                print(f'FLEET: {n} item(s) of unknown class {cls!r} not reported by kind.', flush=True)
                continue
            out[kind] = out.get(kind, 0) + n
        return out

    def fleet_short_stop(self, objects):
        """12-09 RQ-H6: before the queue. True = do not queue (capture again, or end short).

        found_by vs need_by per class; short -> capture again up to --fleet-short-recaptures,
        then the goal ends RECOGNITION_ERROR with missing = this round's shortfall.
        """
        goal = self.fleet_goal
        if goal is None or not MULTI.fleet_short_no_pick:
            return False
        self._fleet_candidates(objects)
        found_by = goal['found_by']
        short = {cls: n - found_by.get(cls, 0) for cls, n in goal['need_by'].items()
                 if found_by.get(cls, 0) < n}
        print(f'FLEET SHORT CHECK: found_by={found_by} need_by={goal["need_by"]} '
              f'short={short or "none"}', flush=True)
        if not short:
            return False
        if goal.get('short_recaptures', 0) < MULTI.fleet_short_recaptures:
            goal['short_recaptures'] = goal.get('short_recaptures', 0) + 1
            goal['short_recapture'] = True    # _fleet_check_goal_end starts it (main loop)
            print(f'FLEET SHORT: capture again ({goal["short_recaptures"]}/'
                  f'{MULTI.fleet_short_recaptures}); picking none.', flush=True)
        else:
            goal['short_missing'] = short
            print('FLEET SHORT: picking none; goal ends RECOGNITION_ERROR.', flush=True)
        return True

    def _fleet_short_recapture(self):
        """12-09 RQ-H6: the arms are back at see_center (scan finished) -> R + capture again."""
        goal = self.fleet_goal
        if self.motion_child is not None or getattr(self, '_scanning', lambda: False)():
            return
        goal['short_recapture'] = False
        goal['capture_retry'] = False     # 12-09 H-7 uses the same capture-again path
        if self.reset() is False:
            goal.update(captured=True, error=True)
            return
        goal.update(captured=False, found=None, found_by={})
        self._fleet_write_snapshot()
        if self._freeze():
            self.run()
            failed = goal['found'] is None and 'FAILED' in str(self.status)
        else:
            failed = True
        goal['captured'] = True
        goal['error'] = failed

    def _fleet_check_goal_end(self):
        goal = self.fleet_goal
        if goal.get('short_recapture') or goal.get('capture_retry'):
            self._fleet_short_recapture()
            return
        if not goal['captured']:
            return
        placed = self.fleet_placed - goal['placed_start']
        if goal['error']:
            # 12-09 H-7 (user: 제안대로 구현): capture itself failed (cameras not LIVE, no frame,
            # perception error) -> capture once more; still failing -> both arms ERROR
            # ('capture failed: ...') and the goal ends CANCELED like a forced ERROR. Before: RECOGNITION_ERROR.
            text = str(goal.get('error_text') or getattr(self, 'freeze_error', '') or self.status or
                       'cameras not LIVE or no measured poses')
            if goal.get('capture_retries', 0) < FLEET_CAPTURE_RETRIES:
                goal['capture_retries'] = goal.get('capture_retries', 0) + 1
                goal['capture_retry'] = True
                goal['error_text'] = ''
                print(f'FLEET CAPTURE FAILED ({text}); capture again '
                      f'({goal["capture_retries"]}/{FLEET_CAPTURE_RETRIES}).', flush=True)
                return
            self.fleet_capture_error = f'capture failed: {text}'
            print(f'FLEET CAPTURE FAILED again ({text}) -> both arms ERROR, goal ended CANCELED; '
                  'fault_resolved clears it.', flush=True)
            self._fleet_end(False, placed, 'CANCELED')
        elif goal['canceled'] and self.operator_paused:
            self._fleet_end(False, placed, 'CANCELED')
        elif goal.get('returned'):
            # 11-27 fleet note: ARM_FAULT is not sent; wait for [재개]. (12-10: PICK_FAILED is
            # sent at the normal goal end after a 3rd miss, see below.)
            return
        elif self.operator_paused:
            # 11-27 user decision (나) + meeting: any pause (P, worker failure, fine failure)
            # keeps the goal open; the arms report PAUSED until the admin chooses
            # resume (= U) or reset (= cancel -> C). Old (가) ending: backup 20261127_111434.
            return
        elif (not self.queue_started and not self.held_jobs and
              self.motion_child is None and self.place_child is None and
              all(state == 'idle' for state in self.work.arms.values())):
            # 12-15 7회차 (12-10 잡기 실패 회신 4 · 5번): 두 팔이 IDLE이 된 뒤 결과를 보낸다.
            # 12-04 (관제 K-S1): 한 종류라도 모자라면 short.
            found_by = goal.get('found_by') or {}
            short = any(found_by.get(cls, 0) < n for cls, n in goal['need_by'].items())
            # 11-27 fleet note: out of stock or not recognised is unknown -> RECOGNITION_ERROR.
            # 11-27 arm-fleet contract 2nd ed.: success = every item of the goal was handled.
            # 12-10 (fleet reply): a drop (uncertain) or a 3rd miss -> success=false;
            # reason PICK_FAILED when an item was skipped after 3 misses.
            failed = bool(goal.get('pick_failed'))
            dropped = bool(goal.get('dropped'))
            reason = ('PICK_FAILED' if failed else 'RECOGNITION_ERROR' if short else '')
            # 12-15: 두 팔 IDLE을 스냅샷에 먼저 적어 fleet_link가 결과 직전에 그 상태를 발행하게 한다.
            self._fleet_write_snapshot()
            self._fleet_end(not (short or failed or dropped), placed, reason,
                            missing_by=goal.get('short_missing'))

    def _fleet_end(self, success, placed, reason, missing_by=None):
        goal, self.fleet_goal = self.fleet_goal, None
        self.fleet_spares = []
        print(f'FLEET GOAL {goal["order_id"]} END: success={success} placed={placed} '
              f'reason={reason or "-"}', flush=True)
        # 11-27 user decision (a): after every fleet goal end (success or not) -> R by itself,
        # done only once both arms are idle (see _poll_auto_reset).
        self.auto_reset_pending = True
        # PH-09: items still held (or dropped by a see_center return) go to FillBasket.uncertain.
        # 12-04 (관제 K-S4 · K-I6): 담은 수 · 쥔 수를 팀 상품 코드별로 넘긴다.
        uncertain_by = dict(goal['dropped_by'])
        self._fleet_count(uncertain_by, self._fleet_held_classes())
        extra = {}
        if missing_by is not None:   # 12-09 RQ-H6: this round's shortfall, not request - placed
            extra['missing'] = self._fleet_kinds(goal, missing_by)
        self.fleet.finish_fill(goal['goal'], success, self._fleet_kinds(goal, goal['placed_by']),
                               reason, uncertain=self._fleet_kinds(goal, uncertain_by), **extra)

    def _fleet_recapture(self):
        if self._estop_refuse('recapture'):
            return
        """11-27: [재개] after a see_center return -> capture again for the remaining items."""
        goal = self.fleet_goal
        # 12-04 (관제 K-S1): 남은 수를 클래스별로.
        goal['need_by'] = {cls: max(0, n - goal['placed_by'].get(cls, 0) - goal['dropped_by'].get(cls, 0))
                           for cls, n in goal['requested_by'].items()}
        goal['need'] = sum(goal['need_by'].values())
        goal.update(returned=False, captured=False, found=None, found_by={}, error=False,
                    short_recaptures=0, short_recapture=False, short_missing=None)  # 12-09 RQ-H6
        self.fleet_spares = []
        self.fleet_last_error = ''
        print(f'FLEET GOAL {goal["order_id"]}: recapture for {goal["need"]} remaining', flush=True)
        self._fleet_write_snapshot()
        if goal['need'] == 0:
            goal['captured'], goal['found'] = True, 0
            return
        if self._freeze():
            self.run()
            failed = goal['found'] is None and 'FAILED' in str(self.status)
        else:
            failed = True
        goal['captured'] = True
        goal['error'] = failed

    def _fleet_replan_with_spare(self, code):
        """11-26 user decision: plan-only failure + spare bar -> plan the spare for the same arm."""
        arm, failed = self.active_arm, self.active_object
        # The arm never moved (PLAN only), like pause(release_pick=True) for a plan failure.
        if self.work.pick_owner == arm:
            self.work.pick_owner = None
        self.work.arms[arm] = 'idle'
        spare = self._order_by_side(list(self.fleet_spares), [arm])[0]
        self.fleet_spares = [obj for obj in self.fleet_spares if obj['id'] != spare['id']]
        print(f'FLEET: {arm} plan failed (exit={code}) for {failed["id"] if failed else "?"}; '
              f'planning spare {spare["id"]} ({len(self.fleet_spares)} spare left).', flush=True)
        self.queue.insert(0, spare)
        self.active_object = None
        self.active_arm = None
        super().reset()  # per-object UI state only; queue and work state are kept
        self.start_next_object()

    def _schedule_self_recovery(self, reason, need_reset=False):
        """11-27 user decision: Phody's own stop -> U by itself up to SELF_RECOVERY_MAX times.

        Not for a person's P / S or fleet commands. Fleet on or off alike.
        need_reset: the gate probably latched; clear it first (reset_execution_fault).
        """
        text = str(reason)
        if text.startswith(('operator pressed', 'fleet ')):
            return
        if self.recovery is not None:
            key = f'pick/{self.recovery.get("object")}/{self.recovery.get("stage")}'
            state = 'PICKING'
        elif self.held_jobs:
            job = self.held_jobs[0]
            key, state = f'place/{job["arm"]}/{job.get("stage")}', 'PLACING'
        else:
            return
        used = self.self_recovery_used.get(key, 0)
        if used >= SELF_RECOVERY_MAX:
            print(f'STATE: self-recovery {SELF_RECOVERY_MAX}/{SELF_RECOVERY_MAX} used for {key}; '
                  'waiting for the operator / fleet.', flush=True)
            return
        self.self_recovery_used = dict(self.self_recovery_used, **{key: used + 1})
        self.self_recovery = {'n': used + 1, 'at': time.monotonic() + 1.0, 'state': state,
                              'key': key, 'reason': text, 'need_reset': bool(need_reset)}
        print(f'STATE: self-recovery {used + 1}/{SELF_RECOVERY_MAX} (U) for {key}.', flush=True)

    def _poll_self_recovery(self):
        if self._estop_refuse('self-recovery', quiet=True):
            return
        retry = self.self_recovery
        if not self.operator_paused:
            self.self_recovery = None
            return
        if (time.monotonic() < retry['at'] or self.motion_child is not None or
                self.place_child is not None or (self.bg and self.bg['child'] is not None)):
            return
        if retry['need_reset'] and not self._self_reset_gate(retry):
            return                      # waiting for the gate answer (or rescheduled)
        self.self_recovery = None
        if (retry['n'] == SELF_RECOVERY_MAX and self.recovery is not None and
                self.recovery.get('stage') == 'PLAN' and self.active_object is not None):
            # 11-27 user decision: a plan-only failure (e.g. no IK goal) -> the last try uses
            # the other arm. Nothing moved; the plan worker reads assigned_arm as required_arm.
            old = self.active_object.get('assigned_arm') or self.active_arm
            other = 'right' if old == 'left' else 'left'
            self.active_object['assigned_arm'] = other
            print(f'STATE: self-recovery {retry["n"]}/{SELF_RECOVERY_MAX}: plan failed on {old}; '
                  f'U with the other arm ({other})', flush=True)
        else:
            print(f'STATE: self-recovery {retry["n"]}/{SELF_RECOVERY_MAX}: U', flush=True)
        self.recover_work()
        if not self.operator_paused:
            # 11-27: a person's U waits for E (manual_restart); Phody's own retry keeps the
            # run mode it had, so a new plan executes by itself like the first one.
            self.manual_restart = False
            if getattr(self, 'motion_stage', None) == 'PLAN' or self.motion_child is None:
                self.auto_execute_pending = self.queue_auto_started or MULTI.auto_execute
        if self.operator_paused and self.motion_child is None and self.self_recovery is None:
            # U did not resume anything: count it and try again (or report).
            self._schedule_self_recovery(retry['reason'], need_reset=retry['need_reset'])

    def _self_reset_gate(self, retry):
        """Clear the gate fault latch for a self-recovery. True when cleared (go on with U).

        The gate itself clears only after fresh, stationary, collision-free joint feedback.
        """
        future = retry.get('reset_future')
        if future is None:
            from std_srvs.srv import SetBool
            node = self.live_poses.node
            client = getattr(self, '_gate_reset_client', None)
            if client is None:
                client = self._gate_reset_client = node.create_client(SetBool, GATE_RESET_SERVICE)
            if not client.service_is_ready():
                print(f'STATE: self-recovery {retry["n"]}/{SELF_RECOVERY_MAX}: {GATE_RESET_SERVICE} '
                      'not found; waiting for the operator / fleet.', flush=True)
                self.self_recovery = None
                return False
            print(f'STATE: self-recovery {retry["n"]}/{SELF_RECOVERY_MAX}: clearing the gate fault '
                  'latch', flush=True)
            retry['reset_future'] = client.call_async(SetBool.Request(data=True))
            retry['reset_sent'] = time.monotonic()
            return False
        self.live_poses.poll()          # spins the app node that owns the client
        if not future.done():
            if time.monotonic() - retry['reset_sent'] > GATE_RESET_WAIT_SEC:
                print('STATE: gate reset did not answer; waiting for the operator / fleet.', flush=True)
                self.self_recovery = None
            return False
        reply = future.result()
        print(f'STATE: gate reset {"OK" if reply.success else "FAILED"}: {reply.message}', flush=True)
        if not reply.success:
            self.self_recovery = None
            self._schedule_self_recovery(retry['reason'], need_reset=True)  # counts as a try
            return False
        self.fleet_gate_latched = False
        retry['need_reset'] = False
        return True

    def pause_auto_fine(self, reason):
        """11-27: also save the camera frame, and turn Phody's own fine stop into a pause."""
        first = not getattr(self, 'auto_fine_paused', False)
        fine_stop = not self.operator_paused   # pause_motion() calls this while already paused
        super().pause_auto_fine(reason)
        if first and fine_stop:
            self._save_fine_frame(reason)
        if not self.operator_paused and not str(reason).startswith('operator pressed'):
            # Fine search does not move anything; wait for the other arm to finish its
            # placement rather than cancel it (same idea as a plan-only failure).
            self.fine_stop_pending = str(reason)

    def _save_fine_frame(self, reason):
        """11-27 user request: keep the moving arm's camera image when fine alignment stops."""
        try:
            camera = self.cameras[0 if self.args.arm == 'left' else 1]
            folder = self.preview_file.parent if self.preview_file is not None else self.multi_folder
            if folder is None or not camera.is_live():
                return
            path = Path(folder) / f'auto_fine_paused_{self.args.arm}_{datetime.now():%H%M%S}.jpg'
            cv2.imwrite(str(path), camera.frame.copy())
            print(f'STATE: fine stop image saved: {path} ({reason})', flush=True)
        except Exception as exc:  # noqa: BLE001 (a diagnostic image must not stop the app)
            print(f'STATE: could not save the fine stop image ({exc}).', flush=True)

    def _poll_auto_reset(self):
        if self._estop_refuse('auto reset', quiet=True):
            return
        """11-27 user decision: same as R once everything is idle (fleet on or off)."""
        if self.operator_paused:
            self.auto_reset_pending = False   # a stop needs a person; no automatic reset
            return
        if (self.queue_started or self.held_jobs or self.motion_child is not None or
                self.place_child is not None or (self.bg and self.bg['child'] is not None) or
                self.fleet_goal is not None or
                any(state != 'idle' for state in self.work.arms.values())):
            return
        self.auto_reset_pending = False
        if self.reset() is not False:
            for name in (sam.RESULT_WINDOW, sam.TOP_WINDOW, sam.APPROACH_CAMERA_WINDOW):
                try:
                    cv2.destroyWindow(name)
                except cv2.error:
                    pass
            print('STATE: done -> reset to the first screen (same as R).', flush=True)

    def _joints_stale(self):
        try:
            self.live_poses.snapshot()
        except RuntimeError as exc:
            return 'stale' in str(exc) or 'Waiting for' in str(exc)
        return False

    def _poll_exec_retry(self):
        """11-27: auto-execute blocked by stale Pi joint state (see poll_motion)."""
        retry, now = self.exec_retry, time.monotonic()
        if now < retry['next']:
            return
        if not self._joints_stale():
            self.exec_retry = None
            print('STATE: joint state fresh again; auto-execute.', flush=True)
            self.start_motion(execute=True)
            if self.motion_child is None and self._joints_stale():
                self.exec_retry = retry          # lost again: keep the same 30 s deadline
                retry['next'] = now + 1.0
            return
        if now >= retry['deadline']:
            self.exec_retry = None
            self.pause_motion(f'joint state stale for {EXEC_STALE_WAIT_SEC:.0f} s before execute',
                              stage='EXECUTE')
            return
        retry['next'] = now + 1.0

    WORKER_ERROR_WORDS = ('ERROR', 'Error', 'STOP', 'rejected', 'failed', 'FAILURE', 'BLOCKED')

    def _fleet_worker_error(self):
        """Last error-like line of the newest worker log under this capture (fleet detail)."""
        folder = getattr(self, 'multi_folder', None)
        if folder is None:
            return ''
        try:
            logs = sorted(Path(folder).rglob('*.log'), key=lambda path: path.stat().st_mtime)
            if not logs:
                return ''
            lines = logs[-1].read_text(errors='replace').splitlines()
        except OSError:
            return ''
        for line in reversed(lines):
            if any(word in line for word in self.WORKER_ERROR_WORDS):
                return line.strip()[:200]
        return ''

    APPROACH_PEER_BLOCKED = 'collides with the other arm path; no Pi goal sent'

    def _approach_blocked_before_motion(self):
        """12-18 user (가): True only when the newest worker log of this object is the A
        approach log, its last step is the first goal (EXECUTE 1/n) and the gate refused it
        with APPROACH_PEER_BLOCKED (no Pi goal sent)."""
        try:
            folder = self.preview_file.parent
            logs = sorted(folder.glob('moveit_*.log'), key=lambda path: path.stat().st_mtime)
            if not logs or logs[-1].name != 'moveit_approach.log':
                return False
            lines = logs[-1].read_text(errors='replace').splitlines()
        except (OSError, AttributeError):
            return False
        steps = [line.split()[1] for line in lines
                 if line.startswith('EXECUTE ') and len(line.split()) > 1 and '/' in line.split()[1]]
        return (bool(steps) and steps[-1].startswith('1/') and
                any(self.APPROACH_PEER_BLOCKED in line for line in lines))

    def _peer_in_a(self, arm):
        """One A at a time here; sam_multi_dual_a overrides (other arm owns a pick slot)."""
        return False

    def _postpone_failed_plan(self, code):
        """11-27 user decision: a plan-only failure (nothing moved) does not stop the other arm.

        The failed object goes to the end of the queue for the other arm, and this arm plans
        another object of the queue. When both arms failed on the object, the normal pause
        (PAUSED, report) follows without self-recovery. Fleet on or off alike. False = pause.
        """
        arm, failed = self.active_arm, self.active_object
        if failed is None:
            return False
        # 12-10 user (가): 20:51 the left plan failed only because a MoveIt service did not
        # answer in 5 s (both arms planning); the object then went to the right arm, which
        # cannot reach it -> PAUSED. A timeout plans the same arm once more instead.
        try:
            plan_log = (self.preview_file.parent / 'moveit_plan.log').read_text(errors='replace')
        except (OSError, AttributeError):
            plan_log = ''
        if 'ROS service/action timed out' in plan_log and not failed.get('plan_timeout_retried'):
            failed['plan_timeout_retried'] = True
            if self.work.pick_owner == arm:
                self.work.pick_owner = None
            self.work.arms[arm] = 'idle'
            self.queue.insert(0, failed)
            print(f'STATE: {arm} plan for {failed["id"]} timed out (MoveIt service); '
                  f'planning it with {arm} once more.', flush=True)
            self.active_object = None
            self.active_arm = None
            super().reset()
            return True
        other = 'right' if arm == 'left' else 'left'
        # 12-19 user: the other arm is in A -> the failure may be its doing. Not counted as this
        # arm's failure; the same arm picks it alone (single_only) once the other arm's A is
        # over (pick slot free). Once only: a single_only failure goes on as below.
        if self._peer_in_a(arm) and not failed.get('single_only'):
            if self.work.pick_owner == arm:
                self.work.pick_owner = None
            self.work.arms[arm] = 'idle'
            failed['single_only'] = True
            failed.pop('dual_pair', None)
            self.queue.insert(0, failed)
            print(f'STATE: {arm} plan failed (exit={code}) for {failed["id"]} while {other} is in '
                  f'A; {arm} picks it alone after {other}\'s A (single only).', flush=True)
            self.active_object = None
            self.active_arm = None
            super().reset()
            return True
        tried = set(failed.get('plan_failed_arms', ())) | {arm}
        failed['plan_failed_arms'] = sorted(tried)
        if other in tried:
            print(f'STATE: {failed["id"]} could not be planned with either arm; reporting.',
                  flush=True)
            key = f'pick/{failed["id"]}/PLAN'
            self.self_recovery_used = dict(self.self_recovery_used, **{key: SELF_RECOVERY_MAX})
            return False
        # Nothing moved: release the pick slot as for a plan-only pause (release_pick).
        if self.work.pick_owner == arm:
            self.work.pick_owner = None
        self.work.arms[arm] = 'idle'
        failed['assigned_arm'] = other
        candidates = [obj for obj in self.queue if arm not in obj.get('plan_failed_arms', ())]
        if candidates:
            best_id = self._order_by_side(candidates, [arm])[0]['id']
            best = next(obj for obj in self.queue if obj['id'] == best_id)
            self.queue.remove(best)
            best['assigned_arm'] = arm
            self.queue.insert(0, best)
        self.queue.append(failed)
        print(f'STATE: {arm} plan failed (exit={code}) for {failed["id"]}; it moves to {other} '
              f'at the end of the queue'
              + (f'; {arm} plans {self.queue[0]["id"]} next.' if candidates else '.'), flush=True)
        self.active_object = None
        self.active_arm = None
        super().reset()  # per-object UI state only; queue and work state are kept
        return True     # poll_motion starts the next object when its arm is free

    # ------------------------------------------------ 12-10 grip check (fleet only)
    # Fleet reply 2026-12-10 (회신_Phody_잡기실패_처리): never PAUSED for these; the other arm
    # keeps working, the goal ends when the queue is done (success=false, see goal end).
    def _fleet_drop(self, class_name):
        """A held item was dropped while carrying -> FillBasket.uncertain."""
        goal = self.fleet_goal
        if goal is not None:
            goal['dropped'] = goal.get('dropped', 0) + 1
            self._fleet_count(goal['dropped_by'], [class_name])

    def _fleet_spare_for(self, obj, arm):
        """12-17 user: a spare of obj's kind that an arm reaches (this arm's side first), taken
        out of fleet_spares. None without a fleet goal or such a spare."""
        if self.fleet_goal is None or not self.fleet_spares:
            return None
        from reach_check import reach_of
        kind = obj.get('class_name')
        options = [o for o in self.fleet_spares
                   if o.get('class_name') == kind and any(reach_of(o).values())]
        if not options:
            return None
        spare = self._order_by_side(options, [arm])[0]
        self.fleet_spares = [o for o in self.fleet_spares if o['id'] != spare['id']]
        reach = reach_of(spare)
        spare['assigned_arm'] = arm if reach.get(arm) else ('right' if arm == 'left' else 'left')
        return spare

    def _grip_result(self, code):
        """Grasp worker: nothing held after the 5 cm lift (EMPTY) or at see_center (DROPPED)."""
        arm, obj = self.active_arm, self.active_object
        nxt = self.place_next
        if nxt is not None and nxt['arm'] == arm and nxt['stage'] == 'STAGE2_ENTER':
            self._drop_place_next('nothing held')
        if code == UNREACHABLE_EXIT:
            # 12-16 user (가): the worker took this arm back to see_center; skip the item
            # like the 3rd miss (PICK_FAILED at the goal end); the other arm goes on.
            # 12-17 user: a recognised spare of the same kind takes its place (an arm reaches
            # it); filled by spares -> the goal can still end success.
            spare = self._fleet_spare_for(obj, arm)
            goal = self.fleet_goal
            if spare is not None:
                self.queue.append(spare)
                print(f'FLEET: {arm} skipped {obj["id"]} (cannot reach after fine alignment); '
                      f'spare {spare["id"]} queued for {spare["assigned_arm"]} '
                      f'({len(self.fleet_spares)} spare left); no pause.', flush=True)
            else:
                if goal is not None:
                    goal['pick_failed'] = True
                    self._fleet_count(goal.setdefault('pick_failed_by', {}), [obj.get('class_name')])
                print(f'STATE GRIP: {arm} cannot reach {obj["id"]} after fine alignment -> skipped '
                      '(PICK_FAILED at the goal end); no pause.', flush=True)
        elif code == GRIP_EMPTY_EXIT:
            obj['grip_misses'] = misses = int(obj.get('grip_misses', 0)) + 1
            # The descent marker blocks a new descent and counts the item as held (uncertain).
            (self.preview_file.parent / 'descend_attempt.json').unlink(missing_ok=True)
            if misses == 1:
                # 1st miss: the worker opened the gripper at the lift height -> fine again.
                print(f'STATE GRIP: {arm} missed {obj["id"]} (1st) -> fine alignment again.',
                      flush=True)
                self.auto_grasp_attempted = False      # same resets as U (recover_fine)
                self.auto_grasp_cancelled = False
                self.auto_grasp_ready_at = None
                self.grasp_preview_file = None
                self._approach_completed()             # -> fine_y, reset_auto_fine
                return
            if misses == 2:
                obj['assigned_arm'] = arm
                self.queue.append(obj)
                # 18:16 fix: its next turn gets the same run folder name (number, id); the old
                # approach_complete.json there refused the new approach. Keep the old folder
                # under another name.
                old = self.preview_file.parent
                old.rename(old.with_name(f'{old.name}_miss{misses}'))
                print(f'STATE GRIP: {arm} missed {obj["id"]} (2nd) -> end of the queue; '
                      f'{arm} takes the next object.', flush=True)
            else:
                goal = self.fleet_goal
                if goal is not None:
                    goal['pick_failed'] = True
                    self._fleet_count(goal.setdefault('pick_failed_by', {}), [obj.get('class_name')])
                print(f'STATE GRIP: {arm} missed {obj["id"]} ({misses}th) -> skipped '
                      '(PICK_FAILED at the goal end).', flush=True)
        else:
            self._fleet_drop(obj.get('class_name'))
            obj['fleet_dropped'] = True
            print(f'STATE GRIP: {arm} dropped {obj["id"]} before see_center -> uncertain; '
                  f'{arm} takes the next object.', flush=True)
        # The arm is at see_center with an open gripper: free it like a plan-only failure.
        if self.work.pick_owner == arm:
            self.work.pick_owner = None
        self.work.arms[arm] = 'idle'
        self.active_object = None
        self.active_arm = None
        super().reset()  # per-object UI state only; queue and work state are kept
        self._grip_queue_done()

    def _grip_dropped_at_pre_place(self, job):
        """B enter worker: nothing held at pre_place -> skip C, B return as after a placement."""
        self._fleet_drop(job.get('class_name'))
        job['fleet_released'] = True      # counted in dropped_by, not as held
        job['stage_ok'] = True
        print(f'STATE GRIP: {job["arm"]} dropped its item before pre_place -> uncertain; '
              'C skipped, B return.', flush=True)
        self._grip_drop_c_prestart(job['arm'])
        self._continue_place(job, 'STAGE2_RETURN')

    def _grip_drop_c_prestart(self, arm):
        nxt = self.place_next
        if nxt is not None and nxt['arm'] == arm and nxt['stage'] == 'STAGE3_PLACE':
            self._drop_place_next('nothing held at pre_place')

    def _grip_queue_done(self):
        """Same end as after a placement when nothing is left (_finish_custom)."""
        returns = self._return_runs() if hasattr(self, '_return_runs') else {}   # dual A R1
        if (self.queue_started and not self.queue and not self.held_jobs and not returns and
                self.place_child is None and self.motion_child is None):
            self.queue_started = False
            self.status = f'ALL {self.queue_total} OBJECTS DONE - R NEW CAPTURE'
            self.auto_reset_pending = True
            print(self.status, flush=True)

    def _fleet_write_snapshot(self):
        goal = self.fleet_goal
        self.fleet.snapshot.write({
            'arms': dict(self.work.arms),
            'reasons': dict(self.work.reasons),
            'pick_owner': self.work.pick_owner,
            'basket_owner': self.work.basket_owner,
            'active_arm': self.active_arm,
            'place_stage': self.place_stage,
            'motion_stage': self.motion_stage,
            'queue_started': self.queue_started,
            'queue_left': len(self.queue),
            'held': len(self.held_jobs),
            # 11-27: back at see_center after [복구]/lock release with the goal open = PAUSED.
            # During Phody's own retry the fleet sees the work state instead (user decision).
            'paused': self.self_recovery is None and (
                self.operator_paused or bool(goal and goal.get('returned'))),
            'self_recovery': None if self.self_recovery is None else {
                'text': f'self-recovery {self.self_recovery["n"]}/{SELF_RECOVERY_MAX}',
                'state': self.self_recovery['state']},
            'placed': self.fleet_placed,
            'last_pause': self.fleet_last_pause,
            'held_arms': [job['arm'] for job in self.held_jobs if not job.get('fleet_released')],
            'gate_latched': self.fleet_gate_latched,
            'last_error': self.fleet_last_error if self.operator_paused else '',
            'capture_error': self.fleet_capture_error,   # 12-09 H-7 (fleet_link: ERROR)
            'motion_busy': self.motion_child is not None,
            'place_busy': self.place_child is not None,
            'fleet_goal': None if goal is None else {
                'order_id': goal['order_id'],
                'captured': goal['captured'], 'requested': goal['requested'],
                'found': goal['found'], 'placed': self.fleet_placed - goal['placed_start'],
                # 12-04 contract 1.5 feedback placed (fleet_link.placed_kinds)
                'placed_kinds': self._fleet_kinds(goal, goal['placed_by'])},
        })

    def poll_motion(self):
        self._poll_abort_pending()
        if self.fleet is not None:
            self._fleet_tick()
        if self.self_recovery is not None:
            self._poll_self_recovery()
        if self.auto_reset_pending:
            self._poll_auto_reset()
        if (self.fine_stop_pending is not None and not self.operator_paused and
                not self.held_jobs and self.place_child is None):
            # 11-27 user decision: the other arm finished its placement (no cancel, no gate
            # latch). Now a real pause: both arms PAUSED, self-recovery (U = fine again from
            # live video) twice, then the fleet is told.
            pending, self.fine_stop_pending = self.fine_stop_pending, None
            if isinstance(pending, tuple):      # ('PLAN', reason): plan failure on both arms
                self.pause_motion(pending[1], stage=pending[0])
            else:
                self.pause_motion(f'auto fine paused: {pending}', stage='FINE', retry_fine=True)
        self._record_stationary_plan_wait()
        self._poll_background()
        if self.place_child is not None:
            self._poll_place_worker()
        if self.operator_paused:
            child = self.motion_child
            if child is not None:
                pending = self.motion_log_reader.read()
                if pending:
                    print(pending, end='', flush=True)
                code = child.poll()
                if code is not None:
                    self._timing(code)
                    stage = self.motion_stage
                    self.motion_log_reader.close()
                    self.motion_log_writer.close()
                    self.motion_log_reader = self.motion_log_writer = self.motion_child = None
                    self.motion_stage = None
                    if stage == 'MISS_RETURN' and code == 0:
                        # Missed grasp: gripper opened and held object removed
                        # from MoveIt; drop the stale queue and recapture.
                        if self.recovery is not None:
                            self.recovery['resolution'] = 'missed_grasp_returned'
                            self._write_recovery()
                        if self.fleet_goal is not None:
                            # 11-27: grippers opened at see_center -> held items are uncertain.
                            # 12-04: by class too, incl. an item held in A (_fleet_held_classes).
                            dropped = self._fleet_held_classes()
                            self.fleet_goal['dropped'] = self.fleet_goal.get('dropped', 0) + len(dropped)
                            self._fleet_count(self.fleet_goal['dropped_by'], dropped)
                            if self.active_object is not None:
                                self.active_object['fleet_dropped'] = True  # counted once
                        self.held_jobs.clear()
                        self.work = WorkState()
                        self.bg = None
                        self.queue_started = False
                        stage = 'RESET_RETURN'
                    if stage == 'RESET_RETURN' and code == 0:
                        if self.fleet_goal is not None:
                            # 11-27 fleet note: back at see_center with the queue dropped; the
                            # goal stays open (PAUSED) until [재개] recaptures the rest.
                            # (Earlier today: ended PICK_FAILED, user decision (가).)
                            self.fleet_goal['returned'] = True
                        if self.recovery is not None:
                            self.recovery['resolution'] = 'returned_for_new_capture'
                            self._write_recovery()
                        if self.reset(observation_returned=True) is not False:
                            for name in (sam.RESULT_WINDOW, sam.TOP_WINDOW, sam.APPROACH_CAMERA_WINDOW):
                                try:
                                    cv2.destroyWindow(name)
                                except cv2.error:
                                    pass
                            self.status = 'OBSERVATION REACHED - DRAW NEW ROIS'
                            print(f'STATE: {self.status}', flush=True)
                            if self.abort_returning:
                                self._finish_operator_abort(True)
                            return
                    if self.abort_returning and stage in ('MISS_RETURN', 'RESET_RETURN'):
                        self._finish_operator_abort(code == 0)
                    self.status = 'PAUSED - CHECK ROBOT AND GATE'
                    self._write_recovery()
                    print(f'STATE: paused worker exited ({code}); verify robot and gate.',
                          flush=True)
            return
        if self.return_settling is not None:
            self._poll_return_settling()
            return
        if self.exec_retry is not None:
            self._poll_exec_retry()
            return
        if self.queue_started:
            self._watch_pick_height()
            if (self.motion_child is None and self.active_arm is None and self.queue and
                    self.bg is None and
                    self.work.pick_owner is None and
                    (MULTI.concurrent_pick_place or self.work.basket_owner is None) and
                    not self.work.stopped and
                    self.work.arms[self.queue[0]['assigned_arm']] in ('idle', 'pick_waiting') and
                    time.monotonic() >= self.next_start_retry_at):
                self.start_next_object()
                return
        child, stage = self.motion_child, self.motion_stage
        if stage in PLACE_STAGES:
            if child is None:
                return
            pending = self.motion_log_reader.read()
            if pending:
                print(pending, end='', flush=True)
                for line in pending.splitlines():
                    if line == 'STATE PLACE PLANNING BEGIN':
                        self.place_planning = True
                    elif line == 'STATE PLACE PLANNING END':
                        self.place_planning = False
                        self._record_stationary_plan_wait()
                    prefix = 'SEE_CENTER_RETURN_ENDPOINT '
                    if self.bg_pending_arm and line.startswith(prefix):
                        try:
                            endpoint = json.loads(line[len(prefix):])
                        except ValueError:
                            continue
                        side, self.bg_pending_arm = self.bg_pending_arm, None
                        if child.poll() is None:
                            self._prepare_next_at_return(side, endpoint)
            if child.poll() is not None:
                self.place_planning = False
                self._record_stationary_plan_wait()
                self.bg_pending_arm = None
                try:
                    self._finish_custom(child, stage)
                except Exception as exc:
                    self.pause_motion(f'{stage} handoff failed: {exc}', stage=stage)
            return
        self._keep_queue = self.queue_started
        try:
            try:
                super().poll_motion()
            except Exception as exc:
                self.pause_motion(f'Pick worker handoff failed: {exc}', stage=stage)
                return
        finally:
            self._keep_queue = False
        finished = child is not None and self.motion_child is None
        if not finished:
            return
        code = child.returncode
        if (stage == 'EXECUTE' and self.active_arm and self.active_object is not None and
                code in (GRIP_EMPTY_EXIT, GRIP_DROPPED_EXIT, UNREACHABLE_EXIT)):
            self._grip_result(code)
            return
        if (code != 0 and stage == 'PLAN' and self.active_arm and self.fleet_goal is not None
                and self.fleet_spares):
            self._fleet_replan_with_spare(code)
            return
        if code != 0 and stage == 'PLAN' and self.active_arm and self._postpone_failed_plan(code):
            return
        # 12-18 user (가): the gate refused the first A approach goal because the other arm's
        # path blocks it (no Pi goal sent, nothing moved) -> handled like a plan failure.
        if (code != 0 and stage == 'EXECUTE' and self.active_arm and
                self.active_object is not None and self._approach_blocked_before_motion()):
            print(f'STATE: {self.active_arm} A approach refused by the gate before any motion '
                  '(other arm path blocks it); handled like a plan failure.', flush=True)
            if self._postpone_failed_plan(code):
                return
        if code != 0 and stage == 'PLAN' and self.active_arm and (self.held_jobs or self.place_child):
            # 11-27: a plan failure moved nothing; do not cancel the other arm's placement.
            # Pause once it has finished (same as a fine stop, see poll_motion).
            print(f'STATE: {self.active_arm} plan failed; pausing after the other arm finishes '
                  'its placement.', flush=True)
            self.fine_stop_pending = ('PLAN', f'PLAN worker exit={code}')
            return
        if code != 0 and stage in ('PLAN', 'EXECUTE', 'FINE') and self.active_arm:
            retry_fine = stage == 'FINE' and code == FINE_PRE_MOTION_RETRY_EXIT
            reason = ('fine failed before motion; U retries from live video' if retry_fine
                      else f'{stage} worker exit={code}')
            self.pause_motion(reason, stage=stage, retry_fine=retry_fine)
            return
        if stage == 'PLAN' and code == 0 and self.auto_execute_pending and self.plan_ready:
            self.auto_execute_pending = False
            print('STATE: auto-execute next assigned arm approach.', flush=True)
            self.start_motion(execute=True)
            if self.motion_child is None and self._joints_stale():
                # 11-27 user decision: Pi joint state gap before execute -> retry every
                # 1 s; after 30 s pause (U re-plans, nothing was sent).
                now = time.monotonic()
                self.exec_retry = {'deadline': now + EXEC_STALE_WAIT_SEC, 'next': now + 1.0}
                print(f'STATE: joint state stale before execute; retrying every 1 s for '
                      f'{EXEC_STALE_WAIT_SEC:.0f} s.', flush=True)
        elif (stage == 'PLAN' and code == 0 and self.plan_ready and self.queue_started
              and not self.queue_auto_started and self.args.enable_execute
              and not MULTI.concurrent_pick_place):
            center = {name: value for joints in self.see_center_joints.values()
                      for name, value in joints.items()}
            self._start_background_plan(self.active_arm, center, timing='before first execution')

    def start_place_after_lift(self):
        if self._estop_refuse('place'):
            return
        """Stage 1 has returned to see_center; hand off to stage 2."""
        side = self.active_arm
        if side is None or any(job['arm'] == side for job in self.held_jobs):
            raise RuntimeError('No unique assigned arm for the held object')
        # 12-04 (관제 K-S2): class of the held item, for per-kind placed / uncertain.
        job = {'arm': side, 'folder': self.preview_file.parent,
               'class_name': (self.active_object or {}).get('class_name')}
        self.held_jobs.append(job)
        self._watch_pick_height()
        try:
            self._start_place(job)
        except Exception as exc:
            self.pause_motion(f'Cannot start carry/place worker: {exc}', stage='PLACE')
            return
        if MULTI.concurrent_pick_place:
            # Stage 1 of this arm is done: free the pick slot for the other arm.
            self.active_arm = None
            self.active_object = None
            super().reset()

    def start_reset_return(self):
        if self._estop_refuse('C return'):
            return
        """Discard an interrupted pick only after a checked observation return."""
        if not self.operator_paused or not self.args.enable_execute:
            return
        if self.motion_child is not None or (self.bg and self.bg['child'] is not None):
            print('STATE: wait for workers to stop before C return.', flush=True)
            return
        if (self.held_jobs or self.work.basket_owner is not None or self.work.stopped or
                self.active_object is None or self.preview_file is None or
                (self.preview_file.parent / 'descend_attempt.json').exists()):
            print('STATE: C reset requires an interrupted pick before grasp. Inspect the robot.',
                  flush=True)
            return
        script = HERE.parent / 'right_place_trial' / 'trial_see_center.py'
        fixed_only = MULTI.no_table_markers and self.args.stereo_fixed_see_center
        reference = [] if fixed_only else ['--named-see-center']
        print('STATE: returning to the observation pose; keep both grippers empty.', flush=True)
        try:
            self._launch_worker('RESET_RETURN', script, ['--execute', *reference],
                                self.preview_file.parent)
        except (RuntimeError, OSError) as exc:
            print(f'STATE: cannot start observation return ({exc}).', flush=True)

    # ---------------------------------------------- Enter = developer force abort
    def operator_abort(self):
        # 12-17 user: Enter always resets, top priority (was: P first, workers stopped, and the
        # gate cleared only when the app had marked it latched -> 17:47 "gripper open goal
        # rejected" after a pair stop).
        if self.abort_returning:
            print('ABORT: already returning to see_center.', flush=True)
            return
        if not self.operator_paused:
            print('ABORT: Enter while running -> pause first (like P), then the force abort.',
                  flush=True)
            self.pause_motion('operator pressed Enter (force abort)')
        if self._abort_workers_running():
            if not self.abort_pending:
                print('ABORT: workers are stopping; the see_center return starts by itself '
                      'when they end (no need to press Enter again).', flush=True)
            self.abort_pending = True
            return
        self.abort_pending = False
        # 12-02 user decision: P during a motion (e.g. B) latches the gate; clear it first, like
        # the self-recovery U. Blocking (the app window freezes until the gate answers; OK'd).
        # 12-17 user: always (the gate answers "already unlocked" when it is not latched).
        if not self._abort_reset_gate():
            return
        # 12-02 user decision: the held item is dropped at see_center (grippers open).
        print('ABORT: developer force abort -> both arms see_center, open grippers '
              '(held item is dropped).', flush=True)
        self.start_miss_return()
        if self.motion_child is None:
            print('ABORT: could not start the see_center return; check the robot.', flush=True)
            return
        self.abort_returning = True

    def _abort_workers_running(self):
        return (self.motion_child is not None or self.place_child is not None or
                bool(self.bg and self.bg['child'] is not None))

    def _poll_abort_pending(self):
        if self.abort_pending and not self._abort_workers_running():
            self.operator_abort()

    def _abort_reset_gate(self):
        """Clear the gate fault latch before the abort return. True when cleared."""
        from std_srvs.srv import SetBool
        client = getattr(self, '_gate_reset_client', None)
        if client is None:
            client = self._gate_reset_client = self.live_poses.node.create_client(
                SetBool, GATE_RESET_SERVICE)
        # 12-17: a client made just now needs discovery first -> wait for it (same limit).
        deadline = time.monotonic() + GATE_RESET_WAIT_SEC
        while not client.service_is_ready() and time.monotonic() < deadline:
            self.live_poses.poll()
            time.sleep(0.05)
        if not client.service_is_ready():
            print(f'ABORT: {GATE_RESET_SERVICE} not found; '
                  'clear it (fault) and press Enter again.', flush=True)
            return False
        print('ABORT: clearing the gate latch first (always on Enter; app waits).', flush=True)
        future = client.call_async(SetBool.Request(data=True))
        deadline = time.monotonic() + GATE_RESET_WAIT_SEC
        while not future.done() and time.monotonic() < deadline:
            self.live_poses.poll()          # spins the app node that owns the client
            time.sleep(0.05)
        if not future.done():
            print('ABORT: gate reset did not answer; clear it (fault) and press Enter again.',
                  flush=True)
            return False
        reply = future.result()
        print(f'ABORT: gate reset {"OK" if reply.success else "FAILED"}: {reply.message}', flush=True)
        if not reply.success:
            return False
        self.fleet_gate_latched = False
        return True

    def _finish_operator_abort(self, returned):
        """The abort's last return (MISS_RETURN) ended. Dropped items are in goal['dropped']
        and go to FillBasket.uncertain (_fleet_end)."""
        self.abort_returning = False
        goal = self.fleet_goal
        if returned and goal is not None:
            self._fleet_end(False, self.fleet_placed - goal['placed_start'], OPERATOR_ABORT)
        elif goal is not None:
            print('ABORT: see_center return failed; goal kept open. Check the robot.', flush=True)
        else:
            print('ABORT: done (no fleet goal).', flush=True)

    def start_miss_return(self):
        if self._estop_refuse('see_center return'):
            return
        script = HERE.parent / 'moveit_pick' / 'return_see_center.py'
        folder = self.preview_file.parent if self.preview_file is not None else self.multi_folder
        if folder is None:
            # 12-01: no capture yet (after a reset) -> same folder kind as the C return.
            folder = (self.args.out_dir / 'see_center_returns' /
                      datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        print('STATE: MISSED GRASP RECOVERY - both arms to see_center, then open grippers. '
              'If the item is actually held it will be dropped there.', flush=True)
        try:
            self._launch_worker('MISS_RETURN', script,
                                ['--out-dir', str(folder), '--detach-held', '--open-grippers'],
                                folder)
        except (RuntimeError, OSError) as exc:
            print(f'STATE: cannot start missed-grasp return ({exc}).', flush=True)

    def start_return_see_center(self, open_grippers=True):
        if self._estop_refuse('see_center return'):
            return
        if self.queue_started:
            print('STATE: C return blocked during an active queue; inspect the '
                  'robot and worker log before manual recovery.', flush=True)
            return
        return super().start_return_see_center(open_grippers=open_grippers)

    def start_open_gripper(self):
        if self._estop_refuse('gripper open'):
            return
        if self.queue_started:
            print('STATE: O blocked during active queue; held-object ownership '
                  'must be resolved before opening a gripper.', flush=True)
            return
        return super().start_open_gripper()

    def start_fine(self):
        if self._estop_refuse('fine'):   # 12-16 RQ-H8
            return
        return super().start_fine()

    def start_lift(self):
        if self._estop_refuse('lift'):
            return
        if any(job['arm'] == self.active_arm for job in self.held_jobs):
            print('STATE: this arm already completed its grasp lift.', flush=True)
            return
        return super().start_lift()

    def pause_motion(self, reason='operator pressed P', *, stage=None, retry_fine=False):
        worker_error = self._fleet_worker_error()   # newest worker log, last error line
        if self.fleet is not None:
            # Before pause_auto_fine() below, which sets auto_fine_paused on every pause.
            self.fleet_last_pause = (reason, stage, bool(getattr(self, 'auto_fine_paused', False)))
            # 11-27 user request: the worker's last error line goes to the fleet detail.
            self.fleet_last_error = worker_error or self.fleet_last_error
        self.exec_retry = None
        self.self_recovery = None
        self.fine_stop_pending = None
        # 11-27: the gate latches whenever a goal already sent to a Pi is canceled
        # (execution_gate.py: B, arm lane and gripper alike). A running worker other than
        # a plan-only one may have sent one. Fleet shows it; self-recovery skips it.
        running = [run_stage for child, run_stage in ((self.place_child, self.place_stage),
                                                      (self.motion_child, self.motion_stage))
                   if child is not None and child.poll() is None and run_stage != 'PLAN']
        latched_now = bool(running) or any(
            word in worker_error for word in ('latched', 'physical stop',
                                       'Gripper close failed',   # 12-01: SDK gripper failure latches the gate
                                       'gripper open failed'))   # 12-21: same for a failed open (grip_check release)
        if latched_now:
            self.fleet_gate_latched = True   # fleet shows it until fault_resolved
        first_pause = not self.operator_paused
        if not self.operator_paused:
            stage = stage or self.motion_stage
            if stage is None and self.return_settling is not None:
                stage = 'PLAN'
            self.operator_paused = True
            self._record_stationary_plan_wait()
            self.pending = False
            self.return_settling = None
            self.auto_execute_pending = False
            self.auto_grasp_cancelled = True
            self.bg_waiting = False
            self.bg_pending_arm = None
            side = self.active_arm or self.work.basket_owner or self.work.pick_owner
            if side and not self.work.stopped and self.work.arms[side] != 'paused':
                self.work.pause(side, reason, release_pick=(stage == 'PLAN'))
            if self.active_object is not None:
                self.recovery = {'object': self.active_object['id'], 'arm': side,
                                 'stage': stage, 'phase': self.execute_phase,
                                 'reason': reason, 'pick_owner': self.work.pick_owner,
                                 'basket_owner': self.work.basket_owner,
                                 'retry_fine': retry_fine}
                self._write_recovery()
            if self.args.auto_fine:
                self.pause_auto_fine(reason)
        if first_pause:
            # 11-27 user decision: a gate latch is cleared by Phody itself before its own U.
            self._schedule_self_recovery(reason, need_reset=latched_now)
        self.status = ('PAUSED - STOP REQUESTED' if self.motion_child
                       else f'PAUSED - {reason}')
        if self.recovery is not None:
            print('STATE: see recovery.json; U to recover after checking the robot and gate.',
                  flush=True)
        print(f'STATE: {self.status}', flush=True)
        self.stop_motion()

    def _write_recovery(self):
        if self.recovery is None:
            return
        checkpoint = {}
        if self.held_jobs:
            path = self.held_jobs[0]['folder'] / 'placement_checkpoint.json'
            try:
                checkpoint = json.loads(path.read_text())
            except (OSError, ValueError):
                pass
        self.recovery['placement'] = checkpoint.get('stage', 'unconfirmed')
        self.recovery['pending_objects'] = [obj['id'] for obj in self.queue]
        try:
            path = self.multi_folder / 'recovery.json'
            temporary = path.with_suffix('.tmp')
            temporary.write_text(json.dumps(self.recovery, indent=2, ensure_ascii=False))
            temporary.replace(path)
        except OSError as exc:
            print(f'STATE: could not write recovery record: {exc}', flush=True)

    def recover_fine(self, recovery, *, peer_placing=False):
        side = recovery['arm']
        # 12-04 user decision (ㄱ): peer_placing = the other arm's C was just restarted by U;
        # only then may the other arm hold the basket / an item while this arm's fine resumes.
        peer_ok = peer_placing and all(job['arm'] != side for job in self.held_jobs)
        if (not self.args.auto_fine or not self.args.enable_execute or self.work.stopped or
                side != self.active_arm or self.work.arms.get(side) != 'paused' or
                self.work.pick_owner != side or
                (self.work.basket_owner is not None and not
                 (peer_ok and self.work.basket_owner != side)) or
                self.active_object is None or (self.held_jobs and not peer_ok) or
                self.preview_file is None):
            print('STATE: current work no longer matches the interrupted fine step.', flush=True)
            return
        if time.time() - self.multi_capture_time > self.args.max_capture_age:
            print('STATE: product capture expired; inspect the robot, then restart the UI and recapture.', flush=True)
            return
        observation = self.last_fine_observation or {}
        try:
            reference = np.asarray(observation['start_joints_rad'], dtype=float)
            if reference.shape != (6,) or not np.isfinite(reference).all():
                raise ValueError('invalid fine start pose')
            if not self._wait_arms_still(require_new_samples=True, side=self.active_arm):
                print('STATE: fresh stationary joints unavailable; U can retry once feedback returns.',
                      flush=True)
                return
            _, joints, _ = self.live_poses.snapshot()
        except (RuntimeError, KeyError, ValueError) as exc:
            print(f'STATE: cannot confirm fine recovery ({exc}).', flush=True)
            return
        index = 0 if side == 'left' else 1
        drift = float(np.rad2deg(np.max(np.abs(joints[index] - reference))))
        if drift > self.args.max_state_change_deg:
            print(f'STATE: {side} changed {drift:.1f} deg since the fine request; inspect robot.',
                  flush=True)
            return

        recovery['resolution'] = 'fine_from_live_video'
        self._write_recovery()
        self.recovery = None
        self.work.resume_pick(side)
        self.execute_phase = 'fine_y'
        self.fine_request = None
        self.operator_paused = False
        self.auto_fine_paused = False
        self.auto_fine_reason = None
        self.auto_fine_ok = False
        self.auto_fine_moves = max(0, self.auto_fine_moves - 1)
        self.auto_grasp_cancelled = False
        self.auto_grasp_attempted = False
        self.auto_grasp_ready_at = None
        self.reset_auto_fine()
        self.status = 'FINE RESUMED - CHECKING NEW VIDEO'
        print(f'STATE: {self.status}', flush=True)

    def recover_work(self):
        if not self.operator_paused:
            return
        if self.recovery is None and self.held_jobs:
            # 11-27: concurrent mode keeps no pick recovery while an arm is in B / C.
            self._recover_place()
            return
        if self.recovery is None:
            return
        if self.motion_child is not None or (self.bg and self.bg['child'] is not None):
            print('STATE: wait for workers to exit before recovery.', flush=True)
            return
        self._write_recovery()
        recovery = self.recovery
        if recovery.get('retry_fine') and recovery['stage'] == 'FINE':
            self.recover_fine(recovery)
            return
        retry = (recovery['stage'] == 'PLAN' and not self.held_jobs and
                 self.work.pick_owner is None and self.work.basket_owner is None)
        # 2026-11-24: approach goal rejected by the gate before forwarding (stale
        # feedback): the worker removed approach_execution_started, nothing moved.
        if (not retry and recovery['stage'] == 'EXECUTE' and self.preview_file is not None and
                not (self.preview_file.parent / 'approach_execution_started').exists() and
                not (self.preview_file.parent / 'approach_complete.json').exists() and
                not self.held_jobs and self.work.basket_owner is None):
            print('STATE: approach was rejected before any motion; re-planning this object.', flush=True)
            retry = True
        if not retry:
            # 2026-11-25: gripper closed but nothing was released into the case
            # (missed grasp, or P during descent/lift/carry). U = open both
            # grippers, detach the held object in MoveIt, return to see_center,
            # then recapture.
            grasp_started = bool(self.held_jobs) or (
                self.preview_file is not None and
                (self.preview_file.parent / 'descend_attempt.json').exists())
            if recovery['placement'] == 'unconfirmed' and grasp_started:
                self.start_miss_return()
                return
            if recovery['placement'] not in ('scene_detached', 'returned'):
                print('STATE: physical progress unconfirmed; inspect robot, gate and recovery.json.',
                      flush=True)
                return
            try:
                _, joints, _ = self.live_poses.snapshot()
                actual = self._joint_dict(joints)
                error = max(abs(actual[name] - value) for center in self.see_center_joints.values()
                            for name, value in center.items())
            except (RuntimeError, ValueError, KeyError) as exc:
                print(f'STATE: cannot confirm see_center for recovery ({exc}).', flush=True)
                return
            if np.rad2deg(error) > self.args.max_state_change_deg:
                print('STATE: confirm the item is in the basket and recover both arms to see_center.',
                      flush=True)
                return
        if time.time() - self.multi_capture_time > self.args.max_capture_age and (retry or self.queue):
            print('STATE: item observations expired; recapture before continuing.', flush=True)
            return
        recovery['resolution'] = 'replan_pick' if retry else 'placement_confirmed_by_operator'
        if retry:
            self.queue.insert(0, self.active_object)
        self._write_recovery()
        self.active_object = self.active_arm = None
        self.held_jobs.clear()
        self.bg = None
        self.work = WorkState()
        self.queue_auto_started = False
        self.manual_restart = True
        self.operator_paused = False
        self.recovery = None
        super().reset()
        self.start_next_object()

    # 11-27 user decision: U during B / C resumes the placement from the current pose.
    #   interrupted B enter  -> B enter again -> C -> B return
    #   interrupted C        -> C again (re-opening an open gripper is fine) -> B return
    #   interrupted B return -> B return again -> next object
    #   a stage that finished while paused -> the next stage
    PLACE_NEXT = {'STAGE2_ENTER': 'STAGE3_PLACE', 'STAGE3_PLACE': 'STAGE2_RETURN',
                  'STAGE2_RETURN': 'DONE'}

    def _recover_place(self):
        if (self.place_child is not None or self.motion_child is not None or
                (self.bg and self.bg['child'] is not None)):
            print('STATE: wait for workers to exit before recovery.', flush=True)
            return
        job = self.held_jobs[0]
        side, stage, ok = job['arm'], job.get('stage'), job.get('stage_ok', False)
        if stage is None:
            step = 'START'          # was waiting for the basket
        elif ok:
            step = self.PLACE_NEXT[stage]
        else:
            step = stage            # run the interrupted stage again from the current pose
        print(f'STATE: U resumes {side} placement: {stage or "-"} '
              f'{"finished" if ok else "interrupted"} -> {step}', flush=True)
        if self.work.arms.get(side) == 'paused':
            self.work.arms[side] = 'placing' if self.work.basket_owner == side else 'place_waiting'
            self.work.reasons.pop(side, None)
        self.operator_paused = False
        self.auto_fine_paused = False
        self.auto_fine_reason = None
        self.status = f'{side.upper()} PLACEMENT RESUMED - {step}'
        try:
            if step in ('START', 'STAGE2_ENTER'):
                self._start_place(job)
            elif step == 'DONE':
                self.work.returned_from_place(side)
                self.held_jobs.pop(0)
                if self.held_jobs:
                    self._start_place(self.held_jobs[0])
                elif not self.queue and self.motion_child is None and self.active_arm is None:
                    self.queue_started = False
                    self.status = f'ALL {self.queue_total} OBJECTS DONE - R NEW CAPTURE'
                    self.auto_reset_pending = True  # 11-27: back to the first screen by itself
            else:
                self._continue_place(job, step)
        except (RuntimeError, OSError) as exc:
            self.pause_motion(f'U placement resume failed: {exc}', stage=step)
            return
        print(f'STATE: {self.status}', flush=True)

    def stop_motion(self):
        super().stop_motion()
        self._drop_place_next('stop requested')
        child = self.place_child
        if child is not None and child.poll() is None:
            print('Requesting placement worker cancellation.', flush=True)
            child.send_signal(signal.SIGINT)
            try:
                child.wait(timeout=5.)
            except subprocess.TimeoutExpired:
                print(f'Placement worker still active, PID={child.pid}.', flush=True)
        bg = self.bg
        if bg is not None and bg['child'] is not None and bg['child'].poll() is None:
            try:
                os.killpg(bg['child'].pid, signal.SIGTERM)
                bg['child'].wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired) as exc:
                print(f'STATE: background worker exit unconfirmed ({exc}).', flush=True)
                return
            bg['log'].close()
            self.bg = None
            self.bg_waiting = False
            print('STATE: background approach plan stopped.', flush=True)


if __name__ == '__main__':
    mode = 'CONCURRENT PICK + PLACE' if MULTI.concurrent_pick_place else 'SEQUENTIAL PICK + PLACE'
    print(f'PICK MODE: {mode}', flush=True)
    # Same defaults as moveit_pick/manual_roi_drag.py.
    defaults = [('--fine-roi', ()), ('--match-rotation', ('--no-match-rotation',)),
                ('--enable-execute', ('--plan-only',))]
    if '--plan-only' not in sys.argv:
        defaults.append(('--auto-fine', ('--no-auto-fine', '--auto-left-fine',
                                        '--no-auto-left-fine')))
    for flag, alternatives in defaults:
        if flag not in sys.argv and not any(a in sys.argv for a in alternatives):
            sys.argv.insert(1, flag)
    sam.SAMYawApp = MultiApp
    install_abort_key()
    sam.SKIP_SAM = MULTI.seg == 'yolo'
    sam.TOP_WINDOW = 'Top view | objects, case, pick order'
    sam.main(max_state_change_deg=3.0, pause_key=True)
