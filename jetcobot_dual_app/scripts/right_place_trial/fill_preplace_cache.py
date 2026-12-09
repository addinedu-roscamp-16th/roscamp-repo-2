#!/usr/bin/env python3
"""12-07 user (1): fill the stored see_center -> pre_place paths for dual A ahead of a run.

Plan only, no arm goal is sent. Run with the PC system up and the pick app OFF, both arms
standing (the MoveIt padding is enlarged while this runs, as in every B enter planning).

For each arm x held object (chocobar, mentos_pair) x other-arm pick pose (the "G descent IK"
joints of every moveit_grasp.log under sam_yaw_output/multi_capture_<since>*, the arm from its
"closing LEFT|RIGHT gripper" line; grouped within PEER_DRIFT_DEG): if no stored path
has this arm within 3 deg (see_center) and the other arm within 10 deg -> plan with the usual
planning margin (crc.preplace_route, the same call as a B enter) and save it
(lane_case_dual.dual_save_preplace_cache, up to 20 per arm + object). The other arm is
modelled at that pose with an empty gripper.

  python3 fill_preplace_cache.py            # plan and save
  python3 fill_preplace_cache.py --dry-run  # list poses and which would be planned
  python3 fill_preplace_cache.py --since 20261205
"""
import argparse
import glob
import json
import math
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_case_dual as d  # noqa: E402  (dual cache size, same planning functions)

crc = d.crc
HELD_TYPES = ('chocobar', 'mentos_pair', 'mnms')   # 12-09 mnms


def logged_pick_poses(paths):
    """{arm: [[6 deg]]}: descent IK joints of each grasp log, arm from its gripper close line
    (the app log interleaves the two arms' lines, so it is not used)."""
    poses = {'left': [], 'right': []}
    for path in paths:
        row, arm = None, None
        for line in open(path, errors='ignore'):
            m = re.search(r'G descent IK total .*joints deg \[([^\]]+)\]', line)
            if m:
                row = [float(x) for x in m.group(1).split(',')]
            m = re.search(r'closing (LEFT|RIGHT) gripper', line)
            if m:
                arm = m.group(1).lower()
        if row and arm:
            poses[arm].append(row)
    grouped = {}
    for arm, rows in poses.items():
        reps = []
        for row in rows:
            if not any(max(abs(a - b) for a, b in zip(row, r)) <= d.PEER_DRIFT_DEG for r in reps):
                reps.append(row)
        grouped[arm] = reps
    return grouped


def covered(arm, held, state):
    """A stored path with this arm within OWN_DRIFT_DEG and the other within PEER_DRIFT_DEG."""
    own = d.lc.arm_joints(arm)
    peer = d.lc.arm_joints(crc.other(arm))
    for folder in crc._preplace_entries(arm, held):
        try:
            start = json.loads((folder / 'manifest.json').read_text())['start']
        except Exception:
            continue
        if (max(abs(math.degrees(state[n] - start[n])) for n in own) <= d.OWN_DRIFT_DEG and
                max(abs(math.degrees(state[n] - start[n])) for n in peer) <= d.PEER_DRIFT_DEG):
            return folder.name
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--since', default='20261203',
                        help='capture folders from this date (12-03: right base rotated)')
    args = parser.parse_args()
    output = Path(__file__).resolve().parents[1] / 'sam_yaw_output'
    logs = [p for p in sorted(glob.glob(str(output / 'multi_capture_*/run_*/moveit_grasp.log')))
            if Path(p).parts[-3][len('multi_capture_'):][:8] >= args.since]
    poses = logged_pick_poses(logs)
    print(f'other-arm pick poses (grouped within {d.PEER_DRIFT_DEG:g} deg): '
          f'left {len(poses["left"])}, right {len(poses["right"])} from {len(logs)} logs',
          flush=True)
    import held_object
    coord = crc.DualArmCoordinator(crc.URDF, velocity=.10, acceleration=.10,
                                   plan_time=8.0, max_plans=4, planning_budget=40.0)
    wait = lambda f, t: coord.wait(f, t)
    done = {'saved': 0, 'covered': 0, 'failed': 0}
    started = time.monotonic()
    try:
        measured = coord.ready()
        for arm in ('left', 'right'):
            if held_object.held_type(coord.node, wait, arm):
                raise RuntimeError(f'{arm} arm has a held object in MoveIt; empty both first')
        for arm in ('left', 'right'):
            peer = crc.other(arm)
            see_center = crc.named_goals(coord, 'see_center')[arm]
            for held in HELD_TYPES:
                todo = []
                for row in poses[peer]:
                    state = dict(measured)
                    state.update(see_center)
                    state.update({f'{peer}_{i}_Joint': math.radians(v)
                                  for i, v in enumerate(row, 1)})
                    hit = covered(arm, held, state)
                    print(f'{arm} {held} other arm {[round(v) for v in row]}: '
                          f'{"stored (" + hit + ")" if hit else "to plan"}', flush=True)
                    if hit:
                        done['covered'] += 1
                    else:
                        todo.append((row, state))
                if args.dry_run or not todo:
                    continue
                held_object.apply(coord.node, wait, held, arm)
                try:
                    grip = held_object.planning_grip_value(coord.node, wait, arm)
                    with crc.PlanningMargin(coord, 0.015):
                        for row, state in todo:
                            state[f'{arm}_gripper_controller'] = grip
                            label = f'{arm.upper()} SEE_CENTER->PRE_PLACE'
                            try:
                                phases = crc.preplace_route(coord, state, arm, held,
                                                            use_cache=True, from_center=True)
                            except RuntimeError as exc:
                                phases = None
                                print(f'  skipped: {exc}', flush=True)
                            ok = bool(phases) and covered(arm, held, state) is not None
                            done['saved' if ok else 'failed'] += 1
                            print(f'  {arm} {held} other arm {[round(v) for v in row]}: '
                                  f'{"saved" if ok else "no path"}', flush=True)
                finally:
                    held_object.apply(coord.node, wait, arm=arm, remove=True)
    finally:
        print(f'DONE in {time.monotonic() - started:.0f} s: {done}', flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print('INTERRUPTED; the MoveIt padding / held object may still be enlarged: restart the '
              'PC system before a run.', flush=True)
        raise SystemExit(130)
