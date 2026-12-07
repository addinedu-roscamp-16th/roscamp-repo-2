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
  - (가) later the same day: among those, the path planned with the other arm closest to
    where it is now, and only within 10 deg (else planning as before).
  - Fix 1 (same day): the other arm is compared with its current pose OR its see_center
    (R1: it is usually returning there).
  - Fix 2: a B return resumed midway (U) starts at the closest stored point (dual_preplace_return).
  - (가) sections: each stays within 5 deg of the stored path, up to 6 (dual_path_sections).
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
PEER_DRIFT_DEG = 10.0       # 12-07 (가): the other arm must be near where it was when planned


def own_arm_cache(state, arm, held_type, label, peer_center=None):
    """12-07: a stored see_center -> pre_place path within 3 deg in THIS arm's joints; among
    those the one planned with the other arm closest to where it is now (12-07 (가): left paths
    planned with the right arm at J1 160 deg touched the right arm at see_center, J1 ~72 deg).
    The other arm more than PEER_DRIFT_DEG away from every such path -> None (planning with
    the margin as before; that path is saved for the next time)."""
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    own = lc.arm_joints(arm)
    peer = lc.arm_joints('right' if arm == 'left' else 'left')
    best, closest = None, None
    for folder in crc._preplace_entries(arm, held_type):
        try:
            row = json.loads((folder / 'manifest.json').read_text())
            drift = max(abs(math.degrees(state[n] - row['start'][n])) for n in own)
            peer_drift = max(abs(math.degrees(state[n] - row['start'][n])) for n in peer)
            if peer_center:
                # 12-07 fix 1: with R1 the other arm is usually on its B return to see_center;
                # a path planned with it at see_center is the right one (the gate waits).
                peer_drift = min(peer_drift, max(abs(math.degrees(peer_center[n] - row['start'][n]))
                                                 for n in peer))
        except Exception:
            continue
        if closest is None or drift < closest:
            closest = drift
        if drift <= OWN_DRIFT_DEG and (best is None or peer_drift < best[1]):
            best = (drift, peer_drift, folder, row)
    if best is None or best[1] > PEER_DRIFT_DEG:
        why = ('none' if closest is None else f'closest {closest:.1f} deg') if best is None else \
            f'other arm {best[1]:.1f} deg from the closest stored one'
        print(f'{label}: no stored path for this arm ({why}); planning as before.', flush=True)
        return None
    drift, peer_drift, folder, row = best
    result = deserialize_message((folder / 'phase.cdr').read_bytes(), MotionPlanResponse)
    start = state.copy()
    end = state.copy()
    end.update({n: row['end'][n] for n in own})
    print(f'{label}: stored path (start drift {drift:.1f} deg, other arm {peer_drift:.1f} deg '
          'from when it was planned; the gate checks it).', flush=True)
    return [{'side': arm, 'goal': row['goal'], 'label': label, 'result': result,
             'start': start, 'end': end, 'reusable': True, 'lane_enter': True}]


def dual_preplace_route(coord, state, arm, held_type, use_cache=True, *, from_center=False,
                        cache_only=False):
    if from_center and cache_only:      # B enter, stored-path try (crc main, 12-03 (가))
        peer_center = crc.named_goals(coord, 'see_center')['right' if arm == 'left' else 'left']
        phases = own_arm_cache(state, arm, held_type, f'{arm.upper()} SEE_CENTER->PRE_PLACE',
                               peer_center)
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


RESUME_MAX_DEG = 5.0        # the gate rejects a lane path whose start is farther than this


def dual_preplace_return(coord, arm, forward, *, already_at_pre_place=False):
    """12-07 fix 2: a B return interrupted midway (U) sends only the rest of the stored path,
    from the stored point closest to the arm now. At pre_place (the normal case): unchanged."""
    phases = lc.lane_preplace_return(coord, arm, forward, already_at_pre_place=already_at_pre_place)
    if not (already_at_pre_place and phases and phases[0].get('lane')):
        return phases
    from builtin_interfaces.msg import Duration
    trajectory = phases[0]['result'].trajectory.joint_trajectory
    own = [trajectory.joint_names.index(n) for n in lc.arm_joints(arm)]
    state = coord.state()

    def away(point):
        return max(abs(math.degrees(state[trajectory.joint_names[i]] - point.positions[i]))
                   for i in own)
    if away(trajectory.points[0]) <= RESUME_MAX_DEG:
        return phases
    index = min(range(len(trajectory.points)), key=lambda k: away(trajectory.points[k]))
    if index == 0 or away(trajectory.points[index]) > RESUME_MAX_DEG:
        return phases          # nowhere near the stored path: as before (the gate rejects it)
    first = trajectory.points[index].time_from_start
    first = first.sec + first.nanosec / 1e9
    points = trajectory.points[index:]
    for point in points:
        t = point.time_from_start.sec + point.time_from_start.nanosec / 1e9 - first
        point.time_from_start = Duration(sec=int(t), nanosec=int((t % 1.0) * 1e9))
    trajectory.points = points
    phases[0]['start'].update(dict(zip(trajectory.joint_names, points[0].positions)))
    print(f'{arm.upper()} RETURN: resumed midway; stored path from point {index} '
          f'({away(points[0]):.1f} deg from the arm now), {len(points)} points left.', flush=True)
    return phases


SECTION_DEVIATION_DEG = 5.0   # 12-07 (가): a section stays this close to the stored path
DUAL_SECTION_MAX = 6          # more, shorter sections than lane_case (3)


def _deviation_deg(a, b, p, names):
    """Joint-space distance (max over joints, deg) of point p from the segment a-b."""
    d = [b[n] - a[n] for n in names]
    length = sum(x * x for x in d)
    t = 0.0 if length == 0 else max(0.0, min(1.0, sum((p[n] - a[n]) * x
                                                       for n, x in zip(names, d)) / length))
    return max(abs(math.degrees(a[n] + t * x - p[n])) for n, x in zip(names, d))


def dual_path_sections(coord, arm, trajectory):
    """12-07 (가): like lane_case.path_sections (farthest clear stored point first), but a
    section is used only if every stored point it skips is within SECTION_DEVIATION_DEG of
    it, so the sections follow the path planned with the margin instead of cutting the
    corner right up to the other arm (12:31 run: left Mentos touched the right arm)."""
    names = lc.arm_joints(arm)
    index = [trajectory.joint_names.index(n) for n in names]
    path = [{n: float(p.positions[i]) for n, i in zip(names, index)} for p in trajectory.points]
    state = coord.state()
    current = {n: state[n] for n in names}
    cache, sections, done = {}, [], -1
    while done != len(path) - 1:
        if len(sections) == DUAL_SECTION_MAX:
            return None
        for j in range(len(path) - 1, done, -1):
            if j > done + 1 and any(_deviation_deg(current, path[j], path[k], names) >
                                    SECTION_DEVIATION_DEG for k in range(done + 1, j)):
                continue
            if lc._straight_free(coord, state, arm, current, path[j], cache):
                sections.append(path[j])
                current, done = path[j], j
                break
        else:
            return None
    return sections


lc.path_sections = dual_path_sections
crc.preplace_return = dual_preplace_return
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
