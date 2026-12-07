#!/usr/bin/env python3
"""Stage 3 placement: pre_place -> descent joint goal -> open gripper -> pre_place.

The placing arm starts at pre_place (stage 2 entry done). In concurrent mode the
other arm keeps picking meanwhile; the gate runs both arms' goals per arm.
"""
import argparse
import json
from pathlib import Path

import numpy as np

from coordinated_right_case import named_goals, require_coordinated_gate, write_json_atomic
from dual_arm_coordinator_real import DualArmCoordinator
from place_right_in_case import (
    CASE_CONFIG, URDF, case_arrival_pose, case_center_and_rim, check_case_scene,
    measured_tcp, wait_action,
)
from joint_goal import JOINT_GOAL_ACTION, endpoint_request, pose_joint_goal
import held_object
import place_steps


def use_arm(arm):
    place_steps.ARM = arm
    place_steps.ARM_JOINTS = tuple(f'{arm}_{i}_Joint' for i in range(1, 7))


def place_down(coord, state, arm, target):
    pose = measured_tcp(coord, state, f'{arm}_TCP')
    q = pose.orientation
    goal = pose_joint_goal(coord.node, coord.wait, state, arm, target, (q.x, q.y, q.z, q.w))
    if goal is None:
        raise RuntimeError(f'{arm} has no placement IK goal')
    return goal


def send_joint_goal(coord, goal, label):
    from control_msgs.action import FollowJointTrajectory

    action = held_object.cached_action(coord.node, FollowJointTrajectory, JOINT_GOAL_ACTION)
    wait_action(coord, action, endpoint_request(goal), label, timeout=150.0)


# 12-04 user decision (가): a ROS reply that does not come before the first motion (11:18 four
# workers started at once) checks the same step again, up to this many times; nothing has moved.
BEFORE_MOTION_RETRIES = 2


def before_motion(label, step):
    for attempt in range(BEFORE_MOTION_RETRIES + 1):
        try:
            return step()
        except RuntimeError as exc:
            if 'timed out' not in str(exc) or attempt == BEFORE_MOTION_RETRIES:
                print(f'STAGE3 {label}: {exc}', flush=True)
                raise
            print(f'STAGE3 {label}: {exc}; nothing moved yet, checking again '
                  f'({attempt + 1}/{BEFORE_MOTION_RETRIES}).', flush=True)


def place(coord, arm, checkpoint, case_xy, rim_z_mm):
    wait = lambda future, timeout: coord.wait(future, timeout)
    kind = before_motion('held object', lambda: held_object.held_type(coord.node, wait, arm))
    if not kind:
        raise RuntimeError('Placement arm has no modeled object')
    record = json.loads(checkpoint.read_text())

    def mark(stage):
        record['stage'] = stage
        write_json_atomic(checkpoint, record)

    target = np.asarray(case_arrival_pose(case_xy, rim_z_mm, arm)[0], float)
    goal = before_motion('descent IK', lambda: place_down(coord, coord.state(), arm, target))
    send_joint_goal(coord, goal, 'PLACE DESCENT JOINT GOAL')

    use_arm(arm)
    place_steps.open_slightly(coord, {'mentos_pair': 37.0}.get(kind, 40.0))
    mark('gripper_released')
    held_object.apply(coord.node, wait, arm=arm, remove=True)
    mark('scene_detached')
    send_joint_goal(coord, named_goals(coord, 'pre_place')[arm], 'PLACE RISE TO PRE_PLACE')
    mark('at_pre_place_after_release')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--placing', choices=('left', 'right'), required=True)
    parser.add_argument('--checkpoint', type=Path, required=True)
    parser.add_argument('--go-file', type=Path,
                        help='12-07 prestart (pick_dual_a): connect and check first, then wait for '
                             'this file (the app writes it when C is due). Without it: as before.')
    args = parser.parse_args()
    case_xy, rim_z_mm = case_center_and_rim(CASE_CONFIG)
    coord = DualArmCoordinator(URDF, velocity=.10, acceleration=.10, plan_time=8.0)
    try:
        before_motion('services', coord.ready)
        before_motion('gate parameters', lambda: require_coordinated_gate(coord))
        before_motion('case scene',
                      lambda: check_case_scene(coord, case_xy, CASE_CONFIG, allow_absent=True))
        if args.go_file is not None:
            # Held object, checkpoint, arm pose and descent IK are read only after go.
            from trial_scan_pose import wait_go
            wait_go(coord, args.go_file)
        place(coord, args.placing, args.checkpoint, case_xy, rim_z_mm)
    finally:
        coord.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        raise SystemExit(f'STAGE3 PLACE STOP: {type(exc).__name__}: {exc}')
