#!/usr/bin/env python3
"""Move both arms to a named scan pose (see_left / see_right) of the running MoveIt model.

2026-11-28, three-zone scan (docs/설계안_작업공간_전체_보기.md 9). Same path as
trial_see_center.py --named-see-center (one combined both-arm plan, coordinated
gate), only the target state name differs. Grippers are never commanded.
"""
import argparse
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from rcl_interfaces.srv import GetParameters

from coordinated_right_case import execute_phases, plan_phase, require_coordinated_gate
from coordinated_see_center import display_return
from dual_arm_coordinator_real import DualArmCoordinator, StopRequested
from place_right_in_case import URDF


def named_goal(coord, name):
    """Both arms' joints of group_state `name` (same lookup as see_center_goals)."""
    client = coord.node.create_client(
        GetParameters, '/jetcobot_dual/move_group/get_parameters')
    if not client.wait_for_service(timeout_sec=6.0):
        raise RuntimeError('MoveIt semantic model unavailable')
    response = coord.wait(client.call_async(GetParameters.Request(
        names=['robot_description_semantic'])), 8.0)
    root = ET.fromstring(response.values[0].string_value)
    goal = {}
    for side in ('left', 'right'):
        rows = [row for row in root.findall('group_state')
                if row.get('name') == name and row.get('group') == f'arm_{side}']
        if len(rows) != 1:
            raise RuntimeError(f'Missing unique {side} {name} state (restart system.launch.py?)')
        joints = {joint.get('name'): float(joint.get('value')) for joint in rows[0].findall('joint')}
        if len(joints) != 6:
            raise RuntimeError(f'Incomplete {side} {name} state')
        goal.update(joints)
    return goal


GO_TIMEOUT_S = 120.0


def wait_go(coord, go_file):
    """12-03 (scan prestart): the app starts this worker before its capture so the
    process start, connections and planning overlap the capture. Hold the checked plan
    until the app writes go_file (capture done). execute_phases then re-checks the start
    (drift <= 5 deg, else it replans from the measured arms)."""
    if go_file is None:
        return
    print(f'Ready; waiting for the app go signal ({go_file.name}).', flush=True)
    deadline = time.monotonic() + GO_TIMEOUT_S
    while not go_file.exists():
        if getattr(coord, 'stop', False):     # SIGINT/SIGTERM from the app (P, abort, reset)
            raise StopRequested()
        if time.monotonic() > deadline:
            raise RuntimeError(f'no go signal from the app in {GO_TIMEOUT_S:g} s')
        coord.spin()
        time.sleep(0.03)
    print('Go signal received.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pose', required=True, choices=('see_left', 'see_right', 'see_center'))
    parser.add_argument('--execute', action='store_true',
                        help='Send the checked path to the combined execution gate')
    parser.add_argument('--go-file', type=Path,
                        help='Plan first, then wait for this file before moving (scan prestart)')
    args = parser.parse_args()
    coord = DualArmCoordinator(URDF, velocity=.10, acceleration=.10,
                               plan_time=8.0, max_plans=2, planning_budget=30.0)
    try:
        state = coord.ready()
        if args.execute:
            require_coordinated_gate(coord)
        goal = named_goal(coord, args.pose)
        phase = plan_phase(coord, state, 'both', goal, f'SCAN {args.pose}')
        if phase is None:
            raise RuntimeError(f'No checked path to {args.pose}')
        display_return(coord, [phase])
        if not args.execute:
            print(f'SCAN POSE {args.pose} PLAN ONLY COMPLETE.', flush=True)
            return
        wait_go(coord, args.go_file)
        execute_phases(coord, [phase])
        print(f'SCAN POSE {args.pose} COMPLETE.', flush=True)
    finally:
        coord.close()


if __name__ == '__main__':
    try:
        main()
    except (KeyboardInterrupt, StopRequested):
        raise SystemExit('Scan move interrupted. Inspect the arm positions before retrying.')
    except (RuntimeError, OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f'Scan move failed: {exc}')
