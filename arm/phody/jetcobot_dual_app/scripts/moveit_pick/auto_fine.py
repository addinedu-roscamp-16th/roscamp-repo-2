"""Bounded automatic fine alignment for chocolate or Mentos."""
import json
from pathlib import Path
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from left_detail import (WrapperDetector, TemporalFilter, image_to_view,
                         tolerance_status, PRESET_BEST_X,
                         PRESET_BEST_TOP_Y, DEFAULT_X_TOL, DEFAULT_Y_UP,
                         DEFAULT_Y_DOWN)
from fine_roi_real import roi_translation
from left_mentos_detail import (
    MentosDetector, StableCoords, PRESET_BEST_X as MENTOS_BEST_X,
    PRESET_BEST_Y as MENTOS_BEST_Y, PRESET_X_TOL as MENTOS_X_TOL,
    PRESET_Y_TOL_UP as MENTOS_Y_UP,
    PRESET_Y_TOL_DOWN as MENTOS_Y_DOWN)

def dashed_line(image, start, end, color, thickness=1, dash=8, gap=6):
    a = np.asarray(start, dtype=float)
    b = np.asarray(end, dtype=float)
    length = float(np.linalg.norm(b - a))
    if length == 0:
        return
    direction = (b - a) / length
    for offset in np.arange(0, length, dash + gap):
        first = a + direction * offset
        last = a + direction * min(offset + dash, length)
        cv2.line(image, tuple(np.rint(first).astype(int)),
                 tuple(np.rint(last).astype(int)), color, thickness, cv2.LINE_AA)



FINE_MAX_M = .02          # 12-16 user (다): fine move limit per axis
MENTOS_STILL_S = 1.0      # 12-07: Mentos search once this arm is still this long, no detection
MENTOS_STILL_DEG = 0.5


class AutoFineMixin:
    mentos_still = None   # 12-07 (class default: per-arm copies read it before the first reset)
    fine_wait = None      # 12-07 timing log only: app wait from a finished fine worker to the next step

    def init_auto_fine(self):
        self.auto_fine_detector = WrapperDetector()
        self.auto_fine_filter = TemporalFilter()
        self.auto_fine_profile_type = 'chocobar'
        self.auto_fine_detection = None
        self.auto_fine_detection_kind = None
        self.auto_fine_stable = None
        self.auto_fine_mask = None
        self.auto_fine_last_count = -1
        self.auto_fine_deadline = None
        self.auto_fine_moves = 0
        self.auto_fine_paused = False
        self.auto_fine_ok = False
        self.auto_fine_reason = None
        self.mentos_search_done = False
        self.mentos_search_pending = False
        self.mentos_seen_detection = False
        self.mentos_still = None

    def auto_fine_profile(self):
        object_type = self.selected_object_type
        if object_type not in ('chocobar', 'mentos_pair', 'mnms'):   # 12-09 mnms
            raise ValueError('Choose chocolate or Mentos before automatic fine alignment')
        if object_type != self.auto_fine_profile_type:
            self.auto_fine_detector = (MentosDetector() if object_type == 'mentos_pair'
                                       else WrapperDetector())
            self.auto_fine_filter = (StableCoords() if object_type == 'mentos_pair'
                                     else TemporalFilter())
            self.auto_fine_profile_type = object_type
            self.auto_fine_filter.reset()
        if object_type == 'mentos_pair':
            return (MENTOS_BEST_X, MENTOS_BEST_Y, MENTOS_X_TOL,
                    MENTOS_Y_UP, MENTOS_Y_DOWN)
        return (PRESET_BEST_X, PRESET_BEST_TOP_Y, DEFAULT_X_TOL,
                DEFAULT_Y_UP, DEFAULT_Y_DOWN)

    def _auto_fine_ok(self, stable):
        self.execute_phase = 'fine_done'
        self.fine_request = None
        self.auto_fine_paused = True
        self.auto_fine_ok = True
        self.auto_grasp_ready_at = time.monotonic() + .75
        self.status = (f'AUTO FINE OK x={stable[0]:.1f} top={stable[1]:.1f}'
                       ' - AUTO GRASP STARTING')
        self._fine_wait_print('fine OK')
        print(self.status, flush=True)

    def auto_fine_j6_deg(self, detection):
        """12-10 mnms: J6 rotation (deg) to send before the x/y steps; None = no rotation."""
        return None

    def start_auto_fine_rotate(self, j6_deg, side_index):
        """12-10 user (mnms): rotate J6 only, then re-detect (same worker as the x/y steps)."""
        self._fine_wait_print(f'move {self.auto_fine_moves + 1} (J6)')
        _, joints, _ = self.live_poses.snapshot()
        self.execute_phase = 'fine_j6'
        self.fine_request = dict(axis='j6', j6_delta_deg=float(j6_deg), delta_xyz_m=[0., 0., 0.],
            target_pixel_xy=[0., 0.], roi_xyxy=(0, 0, 0, 0),
            start_joints_rad=joints[side_index].tolist(), target_file=str(self.preview_file),
            arm=self.args.arm, group=self.args.group, tip_link=self.args.tip_link,
            above_mm=self.args.above_mm, yaw_camera=self.args.yaw_camera,
            move_action=self.args.move_action, execute_action=self.args.execute_action,
            display_topic=self.args.display_topic,
            tcp_closing_axis=self.args.tcp_closing_axis,
            yaw_offset_deg=self.args.yaw_offset_deg,
            max_joint_change_deg=self.args.max_joint_change_deg,
            max_state_change_deg=self.args.max_state_change_deg,
            min_valid_points=self.args.min_valid_points,
            allow_uncertain_yaw=self.args.allow_uncertain_yaw)
        self.auto_fine_moves += 1
        print(f'AUTO FINE J6 move {self.auto_fine_moves}: J6 {j6_deg:+.1f} deg', flush=True)
        self.start_fine()
        self.auto_fine_detection = None
        self.auto_fine_stable = None
        self.auto_fine_mask = None

    def auto_fine_best_x_choices(self):
        """12-10: extra BEST X values (the nearest one to the object is used). None = profile."""
        return ()

    def reset_auto_fine(self, clear_moves=False):
        self.auto_fine_filter.reset()
        self.auto_fine_detection = None
        self.auto_fine_detection_kind = None
        self.auto_fine_stable = None
        self.auto_fine_mask = None
        camera_index = 0 if self.args.arm == 'left' else 1
        self.auto_fine_last_count = self.cameras[camera_index].count
        self.auto_fine_deadline = time.monotonic() + 20.
        self.mentos_seen_detection = False
        self.mentos_still = None
        # Diagnostics only (2026-11-25): printed when the 20 s stability wait fails.
        self.auto_fine_diag = {'frames': 0, 'missed': 0, 'peer_start': None, 'peer_max_deg': 0.0}
        if clear_moves:
            self.auto_fine_moves = 0
            self.auto_fine_paused = False
            self.auto_fine_ok = False
            self.auto_fine_reason = None
            self.mentos_search_done = False
            self.mentos_search_pending = False

    def _auto_fine_diag_update(self, detection):
        diag = getattr(self, 'auto_fine_diag', None)
        if diag is None:
            return
        diag['frames'] += 1
        if detection is None:
            diag['missed'] += 1
        peer = 'right' if self.args.arm == 'left' else 'left'
        sample = self.live_poses.samples.get(peer)
        if sample is not None:
            q = np.array([sample[2][f'{peer}_{i}_Joint'] for i in range(1, 7)])
            if diag['peer_start'] is None:
                diag['peer_start'] = q
            else:
                diag['peer_max_deg'] = max(diag['peer_max_deg'],
                                           float(np.rad2deg(np.max(np.abs(q - diag['peer_start'])))))

    def _auto_fine_diag_print(self):
        diag = getattr(self, 'auto_fine_diag', None)
        if diag is None:
            return
        f = self.auto_fine_filter
        xs, ys = list(getattr(f, 'xs', [])), list(getattr(f, 'ys', []))
        spread = (f'x std {np.std(xs):.1f} px, y std {np.std(ys):.1f} px over last {len(xs)} detections'
                  if xs else 'no recent detections')
        peer = 'right' if self.args.arm == 'left' else 'left'
        print(f'AUTO FINE DIAG {self.args.arm.upper()}: frames {diag["frames"]}, '
              f'no detection {diag["missed"]}; {spread} '
              f'(stable needs {getattr(f, "size", "?")} in a row, std <= {getattr(f, "max_std", "?")} px); '
              f'{peer} arm moved up to {diag["peer_max_deg"]:.1f} deg during the wait', flush=True)

    def _fine_wait_tick(self, outcome):
        """12-07 timing log only (no behaviour change): count what each new frame showed."""
        w = self.fine_wait
        if w is None:
            return
        now = time.monotonic()
        if outcome != 'no_video':
            w['frames'] += 1
            if w['first_frame'] is None:
                w['first_frame'] = now - w['t0']
        w[outcome] = w.get(outcome, 0) + 1
        if outcome in ('filling', 'jitter') and w['first_detection'] is None:
            w['first_detection'] = now - w['t0']
        peer = 'right' if self.args.arm == 'left' else 'left'
        sample = self.live_poses.samples.get(peer)
        if sample is not None:
            q = np.array([sample[2][f'{peer}_{i}_Joint'] for i in range(1, 7)])
            if w['peer0'] is None:
                w['peer0'] = q
            w['peer_max'] = max(w['peer_max'], float(np.rad2deg(np.max(np.abs(q - w['peer0'])))))

    def _fine_wait_print(self, what):
        w, self.fine_wait = self.fine_wait, None
        if w is None:
            return
        f = self.auto_fine_filter
        need = getattr(f, 'size', getattr(f, 'count', '?'))
        limit = getattr(f, 'max_std', getattr(f, 'jitter_limit', '?'))
        def at(v):
            return 'none' if v is None else f'{v:.2f} s'
        peer = 'right' if self.args.arm == 'left' else 'left'
        print(f'TIME fine wait {self.args.arm.upper()}: {time.monotonic() - w["t0"]:.2f} s until '
              f'{what}; new frames {w["frames"]} (first after {at(w["first_frame"])}), '
              f'no detection {w.get("missed", 0)}, detected but fewer than {need} in a row '
              f'{w.get("filling", 0)}, {need} in a row but std > {limit} px {w.get("jitter", 0)}, '
              f'ticks without video {w.get("no_video", 0)}; first detection after '
              f'{at(w["first_detection"])}; {peer} arm moved up to {w["peer_max"]:.1f} deg',
              flush=True)

    def pause_auto_fine(self, reason):
        self._fine_wait_print(f'pause ({reason})')
        self.auto_fine_paused = True
        self.auto_fine_reason = reason
        self.fine_request = None
        self.status = f'AUTO FINE PAUSED: {reason} - CHECK ROBOT'
        print(self.status, flush=True)

    def auto_fine_view(self, frame):
        """Only the detected box, current lines, allowed range, and BEST lines."""
        image = frame.copy()
        if image.shape[:2] != (480, 640):
            image = cv2.resize(image, (640, 480))

        # The allowed position of (wrapper center X, top edge Y).
        best_x, best_y, x_tol, y_up, y_down = self.auto_fine_profile()
        # 12-10: mnms accepts mirrored BEST X values -> draw a box for each.
        best_xs = self.auto_fine_best_x_choices() or (best_x,)
        top = round(best_y - y_up)
        bottom = round(best_y + y_down)
        allowed = (225, 225, 225)  # dashed white
        best = (220, 110, 45)
        for box_x in best_xs:
            left = round(box_x - x_tol)
            right = round(box_x + x_tol)
            for a, b in (((left, top), (right, top)),
                         ((right, top), (right, bottom)),
                         ((right, bottom), (left, bottom)),
                         ((left, bottom), (left, top))):
                dashed_line(image, a, b, allowed, thickness=2)
            # BEST X and Y are solid blue lines.
            cv2.line(image, (round(box_x), 0),
                     (round(box_x), 479), best, 1, cv2.LINE_AA)
        cv2.line(image, (0, round(best_y)),
                 (639, round(best_y)), best, 1, cv2.LINE_AA)

        detection = self.auto_fine_detection
        if detection is not None:
            x, y, w, h = detection.get('box', detection.get('bbox'))
            cv2.rectangle(image, (x, y), (x + w, y + h),
                          (255, 185, 35), 2, cv2.LINE_AA)
            current = (self.auto_fine_stable if self.auto_fine_stable is not None
                       else (detection['x'], detection['y']))
            current_x, current_y = map(round, current)
            # Current judged center X and top edge Y are solid white lines.
            current_color = (255, 255, 255)
            cv2.line(image, (current_x, 0), (current_x, 479),
                     current_color, 1, cv2.LINE_AA)
            cv2.line(image, (0, current_y), (639, current_y),
                     current_color, 1, cv2.LINE_AA)
            if detection.get('triangle'):
                # 12-10 mnms: enclosing triangle (yellow); its top corner is the judged vertex.
                cv2.polylines(image, [np.round(np.asarray(detection['triangle'])).astype(np.int32)],
                              True, (0, 230, 255), 2, cv2.LINE_AA)
            # Detection anchor: wrapper center X and detected top edge Y.
            anchor = (round(detection['x']), round(detection['y']))
            cv2.circle(image, anchor, 5, (0, 0, 220), -1, cv2.LINE_AA)
            cv2.circle(image, anchor, 6, (255, 255, 255), 1, cv2.LINE_AA)
        return image

    def start_auto_fine_move(self, axis, roi, target_px, side_index, search=False):
        self._fine_wait_print(f'{"Mentos search" if search else "move " + str(self.auto_fine_moves + 1)} '
                              f'({axis})')
        transforms, joints, _ = self.live_poses.snapshot()
        target = json.loads(self.preview_file.read_text())
        # 12-09 mnms: the target z was raised for the approach; the fine scale uses the real plane.
        z_object = (target['center_xyz_mm'][2] - float(target.get('approach_extra_mm', 0.0))) / 1000.
        # 12-16 user (다): one fine move up to 20 mm per axis (was 10 mm); the blind Mentos
        # search keeps 10 mm.
        limit = .01 if search else FINE_MAX_M
        if axis == 'xy':
            # 12-16 user (나): both axes out of range -> the x and y corrections in one move
            # (the same per-axis calculation and sign as two single-axis moves).
            parts = {a: roi_translation(roi, a, transforms[side_index], self.camera_K,
                                        self.camera_DIST, z_object, max_distance=limit,
                                        target_pixel_xy=target_px) for a in ('x', 'y')}
            model_delta = parts['x'] + parts['y']
            direction_sign = {a: self.fine_direction_signs[a] for a in ('x', 'y')}
            delta = parts['x'] * direction_sign['x'] + parts['y'] * direction_sign['y']
        else:
            model_delta = roi_translation(roi, axis, transforms[side_index], self.camera_K,
                self.camera_DIST, z_object, max_distance=limit, target_pixel_xy=target_px)
            # Search uses the same Y correction and sign as a detected box below range.
            direction_sign = self.fine_direction_signs[axis]
            delta = model_delta * direction_sign
        if np.linalg.norm(delta[:2]) < .003:
            if getattr(self.auto_fine_detector, 'vertex', False) and not search:
                # 12-10 user (가), mnms only: the narrow y range (202..240) left the vertex a
                # few px out while the move was under 3 mm -> treat as aligned (the same as
                # start_fine's 'ALREADY CENTERED') instead of pausing both arms.
                print(f'AUTO FINE: {axis.upper()} move {(delta[:2]*1000).round(2).tolist()} mm is '
                      'below 3 mm -> fine OK (mnms).', flush=True)
                self._auto_fine_ok(self.auto_fine_stable)
                return
            raise ValueError('calculated fine movement below 3 mm')
        self.execute_phase = f'fine_{axis}'
        self.fine_request = dict(axis=axis, delta_xyz_m=delta.tolist(),
            model_delta_xyz_m=model_delta.tolist(),
            fine_xy_sign=direction_sign,
            target_pixel_xy=target_px.tolist(), roi_xyxy=roi,
            start_joints_rad=joints[side_index].tolist(), target_file=str(self.preview_file),
            arm=self.args.arm, group=self.args.group, tip_link=self.args.tip_link,
            above_mm=self.args.above_mm, yaw_camera=self.args.yaw_camera,
            move_action=self.args.move_action, execute_action=self.args.execute_action,
            display_topic=self.args.display_topic,
            tcp_closing_axis=self.args.tcp_closing_axis,
            yaw_offset_deg=self.args.yaw_offset_deg,
            max_joint_change_deg=self.args.max_joint_change_deg,
            max_state_change_deg=self.args.max_state_change_deg,
            min_valid_points=self.args.min_valid_points,
            allow_uncertain_yaw=self.args.allow_uncertain_yaw)
        if search:
            self.mentos_search_done = True
            self.mentos_search_pending = True
            print(f'MENTOS SEARCH: same camera-Y direction as a box below range; '
                  f'bounded SDK XY {(delta[:2]*1000).round(2).tolist()} mm, then re-detect.',
                  flush=True)
        else:
            self.auto_fine_moves += 1
            print(f'AUTO FINE {axis.upper()} move {self.auto_fine_moves}: '
                  f'SDK XY {(delta[:2]*1000).round(2).tolist()} mm', flush=True)
        self.start_fine()
        self.auto_fine_detection = None
        self.auto_fine_stable = None
        self.auto_fine_mask = None

    def _mentos_still_empty(self, detection):
        """12-07: True once this arm stood still MENTOS_STILL_S with no detection meanwhile."""
        sample = self.live_poses.samples.get(self.args.arm)
        if sample is None:
            return False
        q = np.array([sample[2][f'{self.args.arm}_{i}_Joint'] for i in range(1, 7)])
        now = time.monotonic()
        still = self.mentos_still
        if (still is None or detection is not None or
                float(np.rad2deg(np.max(np.abs(q - still['ref'])))) > MENTOS_STILL_DEG):
            self.mentos_still = {'ref': q, 'since': now}
            return False
        return now - still['since'] >= MENTOS_STILL_S

    def maybe_auto_fine(self):
        if (not self.args.auto_fine or self.auto_fine_paused or
                self.execute_phase not in ('fine_y', 'fine_x', 'fine_xy', 'fine_done') or
                self.motion_child is not None or self.preview_file is None):
            return
        if self.fine_wait is None:
            self.fine_wait = {'t0': time.monotonic(), 'frames': 0, 'first_frame': None,
                              'first_detection': None, 'peer0': None, 'peer_max': 0.0}
        side_index = 0 if self.args.arm == 'left' else 1
        camera = self.cameras[side_index]
        if not camera.is_live() or camera.frame is None or camera.frame.shape[:2] != (480, 640):
            self._fine_wait_tick('no_video')
            if self.auto_fine_deadline and time.monotonic() > self.auto_fine_deadline:
                self.pause_auto_fine(f'no fresh {self.args.arm.upper()} video')
            return
        if camera.count == self.auto_fine_last_count:
            return
        self.auto_fine_last_count = camera.count
        try:
            best_x, best_y, x_tol, y_up, y_down = self.auto_fine_profile()
            frame = image_to_view(camera.frame)
            if isinstance(self.auto_fine_detector, WrapperDetector):
                detection, mask = self.auto_fine_detector.detect(frame, prefer_xy=(best_x, best_y))
            else:
                detection, mask = self.auto_fine_detector.detect(frame)
            kind = (detection.get('kind', 'chocobar') if detection is not None else None)
            if kind is not None and kind != self.auto_fine_detection_kind:
                self.auto_fine_filter.reset()
            self.auto_fine_detection_kind = kind
            # Both orientations use the selected Mentos BEST range. Never mix
            # magenta and yellow samples in one stability window.
            stable = self.auto_fine_filter.update(detection)
            self._auto_fine_diag_update(detection)
            if detection is None:
                self._fine_wait_tick('missed')
            elif stable is None:
                f = self.auto_fine_filter
                held = len(getattr(f, 'xs', getattr(f, 'x', ())))
                self._fine_wait_tick('filling' if held < getattr(f, 'size', getattr(f, 'count', 0))
                                     else 'jitter')
            else:
                self._fine_wait_tick('stable')
            self.auto_fine_detection, self.auto_fine_stable, self.auto_fine_mask = detection, stable, mask
            if detection is not None:
                self.mentos_seen_detection = True
            if stable is None:
                # 12-07 user decision: search as soon as the image is still (this arm's joints
                # within MENTOS_STILL_DEG for MENTOS_STILL_S) with no detection in that time,
                # instead of after 20 s with no detection at all (10:42: 6 stray detections in
                # 366 frames skipped the search). Still once only; 20 s without a stable
                # detection -> pause as before.
                if (self.selected_object_type == 'mentos_pair' and not self.mentos_search_done
                        and self._mentos_still_empty(detection)):
                    print(f'MENTOS SEARCH: {self.args.arm} still {MENTOS_STILL_S:g} s with no '
                          'detection.', flush=True)
                    virtual_y = min(479, round(best_y + y_down + 40.))
                    virtual_roi = (round(best_x) - 1, virtual_y,
                                   round(best_x) + 1, virtual_y + 1)
                    self.start_auto_fine_move('y', virtual_roi,
                        np.array([best_x, best_y], dtype=float), side_index, search=True)
                elif self.auto_fine_deadline and time.monotonic() > self.auto_fine_deadline:
                    self._auto_fine_diag_print()
                    self.pause_auto_fine('selected object not stable within 20 s')
                return
            j6_deg = self.auto_fine_j6_deg(detection)
            if j6_deg is not None:     # 12-10 mnms: make the edge vertical first
                self.start_auto_fine_rotate(j6_deg, side_index)
                return
            choices = self.auto_fine_best_x_choices()
            if choices:     # 12-10 mnms: mirrored BEST X
                # 12-10 user: vertex left of the mask centre (upper-left diagonal) -> left
                # range, right of it -> right range; equal -> the nearer one.
                mask_cx = detection.get('mask_cx') if detection is not None else None
                if mask_cx is not None and stable[0] != mask_cx:
                    best_x = min(choices) if stable[0] < mask_cx else max(choices)
                else:
                    best_x = min(choices, key=lambda c: abs(stable[0] - c))
            target = {'x': best_x, 'y': best_y}
            status, ok_x, ok_y = tolerance_status(stable, target,
                x_tol, y_up, y_down)
            if status == 'OK':
                self._auto_fine_ok(stable)
                return
            axis = 'y' if not ok_y else 'x'
            if not ok_x and not ok_y and not getattr(self.auto_fine_detector, 'vertex', False):
                axis = 'xy'     # 12-16 user (나); mnms vertex steps stay one axis at a time
            x, y, w, h = detection.get('box', detection.get('bbox'))
            roi = (x, y, x + w, y + h)
            if getattr(self.auto_fine_detector, 'vertex', False):
                # 12-10 mnms: move the top vertex (the judged point), not the box centre.
                # 2 x 1 px ROI at the vertex, like the Mentos search's virtual ROI.
                vx = min(max(round(stable[0]) - 1, 0), 638)
                vy = min(max(round(stable[1]), 0), 479)
                roi = (vx, vy, vx + 2, vy + 1)
            self.start_auto_fine_move(axis, roi,
                np.array([best_x, best_y], dtype=float), side_index)
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            self.pause_auto_fine(str(exc))
