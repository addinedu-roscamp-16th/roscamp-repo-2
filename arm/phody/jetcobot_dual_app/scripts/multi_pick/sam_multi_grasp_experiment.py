#!/usr/bin/env python3
"""EXPERIMENT ONLY (2026-12-10, user): manual grasp test for mnms. NOT for operation / fleet.

Why: the left arm never gripped mnms in auto runs; the user wants to place the object by
hand and try descend / close / lift with keys to see when it works.

What it is: sam_multi_lane.LaneApp (one arm at a time, same scan, YOLO, mnms pairing,
approach and auto fine as now) with only the grasp part made manual. Nothing else imports
this file; the normal apps (sam_multi_dual_a etc.) are unchanged.

Flow after AUTO FINE OK (no auto grasp, no placement, no basket):
  E  descend from the current TCP XY to the grasp height of the object type (mnms 45 mm,
     tilt rule of move_right_sam_yaw.descent_ik_goal), then STOP (no auto close)
  G  close the gripper, then STOP (no auto lift)
  L  lift 5 cm, then STOP there (worker: target 'grasp_experiment' -> no see_center return)
  O  open the gripper
  Repeat E -> G -> L as often as wanted; move the object by hand between L and E.
  Q quits. P / S pause as usual.

Run:  ros2 launch jetcobot_dual_app pick.launch.py script:=multi_pick/sam_multi_grasp_experiment ...
"""
import json

from sam_multi_lane import LaneApp, base, sam, MULTI

EXPERIMENT_PHASE = 'experiment'     # waiting for E / G / L / O


class GraspExperimentApp(LaneApp):
    def _experiment_wait(self, what):
        self.execute_phase = EXPERIMENT_PHASE
        self.status = f'EXPERIMENT: {what} - E down / G close / L up 5 cm / O open'
        print(f'EXPERIMENT: {what}. Keys: E down, G close, L up 5 cm, O open.', flush=True)

    def _experiment_target(self):
        target = json.loads(self.preview_file.read_text())
        target['grasp_experiment'] = True      # worker: lift stops at the lift height
        self.preview_file.write_text(json.dumps(target, indent=2, ensure_ascii=False))

    # Fine OK -> wait for keys instead of the auto grasp.
    def maybe_auto_grasp(self):
        if self.execute_phase == 'fine_done' and self.motion_child is None:
            self._experiment_target()
            self._experiment_wait('fine OK, arm above the object')

    # E key (main loop calls start_motion(execute=True) outside the fine phases).
    # The base chain after a descent also calls start_motion (phase 'close'): stop there.
    def start_motion(self, execute=False):
        if self.execute_phase == EXPERIMENT_PHASE and execute:
            if self.motion_child is not None:
                print('EXPERIMENT: wait for the current motion.', flush=True)
                return
            # The worker refuses a second descent of one capture; this is a test loop.
            (self.preview_file.parent / 'descend_attempt.json').unlink(missing_ok=True)
            self.execute_phase = 'descend'
            print('EXPERIMENT: E -> descend.', flush=True)
            return super().start_motion(execute=True)
        if self.execute_phase == 'close' and execute:
            return self._experiment_wait('down at the grasp height')
        return super().start_motion(execute=execute)

    # G key -> close only.
    def start_grasp(self, automatic=False):
        if self.execute_phase != EXPERIMENT_PHASE or self.motion_child is not None:
            print('EXPERIMENT: G works while waiting for keys.', flush=True)
            return
        self.execute_phase = 'close'
        print('EXPERIMENT: G -> close the gripper.', flush=True)
        super().start_motion(execute=True)      # LaneApp's (skips this class's E handling)

    # L key -> lift 5 cm. The base chain after a close calls start_lift too: stop there.
    def start_lift(self):
        if self.execute_phase == 'done':     # the base chain right after a close
            return self._experiment_wait('gripper closed')
        if self.execute_phase != EXPERIMENT_PHASE or self.motion_child is not None:
            print('EXPERIMENT: L works while waiting for keys.', flush=True)
            return
        if not (self.preview_file.parent / 'gripper_close_complete.json').exists():
            print('EXPERIMENT: L needs one G first (the lift worker reads the close record).',
                  flush=True)
            return
        self.execute_phase = 'lift'
        print('EXPERIMENT: L -> lift 5 cm (stays there).', flush=True)
        super().start_motion(execute=True)      # LaneApp's (skips this class's E handling)

    # After the lift the base starts the placement: stop there instead.
    def start_place_after_lift(self):
        self._experiment_wait('lifted 5 cm; move the object by hand, then E')

    # O key: the queue apps block O during a queue; allowed here (test only).
    def start_open_gripper(self):
        if self.motion_child is not None:
            print('EXPERIMENT: wait for the current motion.', flush=True)
            return
        sam.SAMYawApp_original.start_open_gripper(self)
        self.execute_phase = EXPERIMENT_PHASE


if __name__ == '__main__':
    print('PICK MODE: *** GRASP EXPERIMENT (manual E/G/L/O after fine; no placement) *** '
          '(sam_multi_grasp_experiment.py)', flush=True)
    if MULTI.fleet:
        raise SystemExit('sam_multi_grasp_experiment.py is a test tool: run it with fleet:=false')
    defaults = [('--fine-roi', ()), ('--match-rotation', ('--no-match-rotation',)),
                ('--enable-execute', ('--plan-only',)),
                ('--auto-fine', ('--no-auto-fine', '--auto-left-fine', '--no-auto-left-fine'))]
    for flag, alternatives in defaults:
        if flag not in base.sys.argv and not any(a in base.sys.argv for a in alternatives):
            base.sys.argv.insert(1, flag)
    sam.SAMYawApp_original = sam.SAMYawApp
    sam.SAMYawApp = GraspExperimentApp
    base.install_abort_key()
    sam.SKIP_SAM = MULTI.seg == 'yolo'
    sam.TOP_WINDOW = 'Top view | objects, case, pick order'
    sam.main(max_state_change_deg=3.0, pause_key=True)
