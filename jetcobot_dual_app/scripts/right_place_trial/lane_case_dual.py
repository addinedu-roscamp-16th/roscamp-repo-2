#!/usr/bin/env python3
"""Stage 2 (B) worker copy for two-arm A (2026-12-05, pick_dual_a / sam_multi_dual_a.py only).

lane_case.py (pick_mult) is imported unchanged; on top of it:
  - B enter (user 12-05 (가)): the stored see_center -> pre_place path is sent as ONE ARM's
    lane goal (/jetcobot_dual/guarded_joint_goal), like the B return. The gate checks it
    against the other arm's remaining path, so the other arm keeps doing A meanwhile
    (before: a combined goal; the gate held the other arm's goals until it ended).
  - Blocked by the other arm (user 12-05): the old combined goal once (the gate waits for the
    other arm's running motion, as before).
  - A freshly planned enter path (no stored one) is sent the same way (the gate moves a lane
    goal as one straight line from see_center to pre_place either way).
  - Everything else (B return, C): as lane_case.py.

12-07 (user "그렇게 하자", from the 12-05 14:54 stop table):
  - Stored path picked by THIS arm's joints only (within 3 deg), the other arm ignored: the
    gate moves the lane goal as one straight line to the stored end and checks it against
    the other arm, so the stored path's peer pose never mattered. Before, the other arm in
    A was never within 3 deg -> MoveIt plan with the margin every time (14:54: 12 s).
    No stored path for this arm -> planning as before.
  - Lane blocked (straight line hits the other arm): the stored path in straight sections
    as lane goals first (lane_case.path_section_return, like the B return), then the old
    combined goal once only if the arm is still at see_center.
"""
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_case as lc  # noqa: E402  (patches coordinated_right_case for the B return)

crc = lc.crc
ORIGINAL_ROUTE = crc.preplace_route
LANE_EXECUTE = crc.execute_phases          # lane_case.lane_execute_phases


OWN_DRIFT_DEG = 3.0         # same limit as the stored-path lookup (crc._load_preplace_cache)


def own_arm_cache(state, arm, held_type, label):
    """12-07: the stored see_center -> pre_place path closest in THIS arm's joints, or None."""
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    own = lc.arm_joints(arm)
    best = None
    for folder in crc._preplace_entries(arm, held_type):
        try:
            row = json.loads((folder / 'manifest.json').read_text())
            drift = max(abs(math.degrees(state[n] - row['start'][n])) for n in own)
        except Exception:
            continue
        if best is None or drift < best[0]:
            best = (drift, folder, row)
    if best is None or best[0] > OWN_DRIFT_DEG:
        closest = 'none' if best is None else f'closest {best[0]:.1f} deg'
        print(f'{label}: no stored path for this arm ({closest}); planning as before.',
              flush=True)
        return None
    drift, folder, row = best
    result = deserialize_message((folder / 'phase.cdr').read_bytes(), MotionPlanResponse)
    start = state.copy()
    end = state.copy()
    end.update({n: row['end'][n] for n in own})
    print(f'{label}: stored path by this arm only (start drift {drift:.1f} deg, other arm '
          'not compared; the gate checks it).', flush=True)
    return [{'side': arm, 'goal': row['goal'], 'label': label, 'result': result,
             'start': start, 'end': end, 'reusable': True, 'lane_enter': True}]


def dual_preplace_route(coord, state, arm, held_type, use_cache=True, *, from_center=False,
                        cache_only=False):
    if from_center and cache_only:      # B enter, stored-path try (crc main, 12-03 (가))
        phases = own_arm_cache(state, arm, held_type, f'{arm.upper()} SEE_CENTER->PRE_PLACE')
        if phases is not None:
            return phases
    phases = ORIGINAL_ROUTE(coord, state, arm, held_type, use_cache, from_center=from_center,
                            cache_only=cache_only)
    if phases and from_center and len(phases) == 1:   # B enter: see_center -> pre_place only
        phases[0]['lane_enter'] = True
    return phases


def dual_execute_phases(coord, phases):
    if not (len(phases) == 1 and phases[0].get('lane_enter')):
        return LANE_EXECUTE(coord, phases)
    from control_msgs.action import FollowJointTrajectory
    from rclpy.action import ActionClient
    phase = phases[0]
    arm, goal, label = phase['side'], phase['goal'], phase['label']
    trajectory = phase['result'].trajectory.joint_trajectory
    client = ActionClient(coord.node, FollowJointTrajectory, lc.LANE_ACTION)
    print(f'PHASE 1/1: {label} as a {arm} lane path goal (B enter; the other arm keeps '
          'doing A).', flush=True)
    started = time.monotonic()
    try:
        crc.wait_action(coord, client, lc.lane_goal(trajectory, arm), label, timeout=600.0)
    except RuntimeError as exc:
        if 'collides with the other arm path; no Pi goal sent' not in str(exc):
            raise
        print(f'{label}: lane blocked by the other arm ({exc}); stored-path sections as lane '
              'goals, else combined goal once.', flush=True)
        if not lc.path_section_return(coord, client, arm, trajectory, label):
            start = dict(zip(trajectory.joint_names, trajectory.points[0].positions))
            state = coord.state()
            away = max(abs(math.degrees(state[n] - start[n])) for n in lc.arm_joints(arm))
            if away > OWN_DRIFT_DEG:
                # A section was blocked midway: the stored combined path starts at see_center.
                raise RuntimeError(f'{label}: section blocked {away:.1f} deg from see_center; '
                                   'no combined goal from here')
            print(f'{label}: combined goal once (waits for the other arm as before).',
                  flush=True)
            return lc.ORIGINAL_EXECUTE(coord, [dict(phase, lane_enter=False)])
    measured = coord.state()
    error = max(abs(math.degrees(measured[joint] - goal[joint])) for joint in goal)
    print(f'{label}: measured goal difference {error:.1f} deg '
          f'({time.monotonic() - started:.1f} s with gate check).', flush=True)
    if error > 5.0:
        raise RuntimeError(f'{label}: measured goal differs by {error:.1f} deg')


crc.preplace_route = dual_preplace_route
crc.execute_phases = dual_execute_phases

if __name__ == '__main__':
    try:
        raise SystemExit(crc.main())
    except KeyboardInterrupt:
        print('INTERRUPTED; inspect both robots before retrying.', flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f'ERROR {type(exc).__name__}: {exc}', flush=True)
        raise SystemExit(1)
