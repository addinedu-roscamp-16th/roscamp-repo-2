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
  - 12-07 "둘 다 가자" (15:38 graze): no straight lane goal for B enter or B return; the
    stored path in sections right away (_NoStraight). Fix 1 only while the other arm is on
    its own stored B path (peer_on_b_path, (나)).
  - Lane blocked (straight line hits the other arm): the stored path in straight sections
    as lane goals first (lane_case.path_section_return, like the B return), then the old
    combined goal once only if the arm is still at see_center.
  - 12-07 17:14 (user "1번 2번 둘다"): blocked while the other arm is on its B return (R1)
    -> no section search, the combined goal at once (peer_returning).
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


PEER_ON_PATH_DEG = 10.0     # 12-07 (나): "on its B path" = within this of a stored segment


def b_return_flag(arm):
    """12-07 18:54 (user (가)): the app (multi_pick/sam_multi_dual_a.py, same path) keeps this
    file while the arm's B return runs. 18:54 run: the left return went lift-rotate-lower (off
    its stored path) -> not 'on its B path' -> right enter compared it as is (81.7 deg) and
    planned anew (16.3 s)."""
    return Path.home() / '.cache' / f'jetcobot_b_return_{arm}'


def peer_in_b(state, peer):
    """The other arm is on B: its B return runs (app flag) or it is on its stored B path."""
    return b_return_flag(peer).exists() or peer_on_b_path(state, peer)


def peer_on_b_path(state, peer):
    """12-07 (나): True if the other arm is within PEER_ON_PATH_DEG (its joints) of a segment
    between two neighbouring points of any of its own stored see_center <-> pre_place paths
    (it is on B, or at see_center). 12-07 15:59 fix (가): points only and 5 deg missed the left
    arm on its return section (sections leave the stored path by up to 5 deg) -> segments, 10."""
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    names = lc.arm_joints(peer)
    for base in sorted(crc.PREPLACE_CACHE.glob(f'{peer}_*')):
        for folder in crc._preplace_entries(peer, base.name[len(peer) + 1:]):
            try:
                trajectory = deserialize_message((folder / 'phase.cdr').read_bytes(),
                                                 MotionPlanResponse).trajectory.joint_trajectory
                index = [trajectory.joint_names.index(n) for n in names]
            except Exception:
                continue
            now = {n: state[n] for n in names}
            points = [{n: float(p.positions[i]) for n, i in zip(names, index)}
                      for p in trajectory.points]
            for a, b in zip(points, points[1:] or points):
                if _deviation_deg(a, b, now, names) <= PEER_ON_PATH_DEG:
                    return True
    return False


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
    peer_on_b = peer_center is not None and peer_in_b(state, 'right' if arm == 'left' else 'left')
    for folder in crc._preplace_entries(arm, held_type):
        try:
            row = json.loads((folder / 'manifest.json').read_text())
            drift = max(abs(math.degrees(state[n] - row['start'][n])) for n in own)
            peer_drift = max(abs(math.degrees(state[n] - row['start'][n])) for n in peer)
            if peer_center and peer_on_b:
                # 12-07 fix 1: with R1 the other arm is usually on its B return to see_center;
                # a path planned with it at see_center is the right one (the gate waits).
                # 12-07 (나) 15:38: only while it is on its B path (it was picking 55 deg away).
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


PEER_AT_CENTER_DEG = 3.0    # 12-07: within this of see_center = not returning (same as R1's 3 deg)


def peer_returning(coord, arm):
    """12-07: deg from see_center if the other arm is on its stored B path and not at
    see_center (with R1 that is its B return), else None."""
    peer = 'right' if arm == 'left' else 'left'
    state = coord.state()
    if not peer_in_b(state, peer):
        return None
    center = crc.named_goals(coord, 'see_center')[peer]
    away = max(abs(math.degrees(state[n] - center[n])) for n in lc.arm_joints(peer))
    return away if away > PEER_AT_CENTER_DEG else None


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
        returning = peer_returning(coord, arm)
        if returning is not None:
            # 12-07 17:14 (user "1번 2번 둘다"): R1 starts this enter while the other arm is
            # still on its B return; the section search checks one snapshot of it near the
            # basket, so every section collides (16.9 s, then the combined goal passed at once).
            print(f'{label}: other arm on its B return ({returning:.1f} deg from see_center); '
                  'no section search, combined goal at once (the gate waits for it).', flush=True)
            return lc.ORIGINAL_EXECUTE(coord, [dict(phase, lane_enter=False)])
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


class _NoStraight:
    """12-07 user ("둘 다 가자", 15:38 left chocobar grazed right_2_Link): the real arm leaves
    the straight joint line by 3-5 deg, more than the gate padding. B enter and B return no
    longer send the straight lane goal: it counts as blocked, so the existing blocked flow
    runs at once (stored path in sections within 5 deg of it; then as before: enter = combined
    goal once, return = lift-rotate-lower / wait / fresh plan)."""


STRAIGHT_SKIPPED = ('straight lane goal not sent (12-07: stored path in sections instead); '
                    'collides with the other arm path; no Pi goal sent')
_WAIT_ACTION = crc.wait_action


def _no_straight_goal(trajectory, arm):
    return _NoStraight()


def _wait_action(coord, client, goal, label, **kwargs):
    if isinstance(goal, _NoStraight):
        raise RuntimeError(f'{label}: {STRAIGHT_SKIPPED}')
    return _WAIT_ACTION(coord, client, goal, label, **kwargs)


DUAL_CACHE_MAX = 20          # 12-07 (1) fill_preplace_cache.py: one path per other-arm pose


def dual_save_preplace_cache(phase, arm, held_type):
    """crc._save_preplace_cache keeps 5 paths per arm + held object (oldest deleted); dual A
    needs one per other-arm pick pose (~10 per arm), so keep DUAL_CACHE_MAX here."""
    from rclpy.serialization import serialize_message
    base = crc.PREPLACE_CACHE / f'{arm}_{held_type or "none"}'
    for old in sorted(base.glob('entry_*'))[:-(DUAL_CACHE_MAX - 1)]:
        for f in old.iterdir():
            f.unlink()
        old.rmdir()
    folder = base / f'entry_{int(time.time()*1000)}'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'phase.cdr').write_bytes(serialize_message(phase['result']))
    (folder / 'manifest.json').write_text(json.dumps({
        'start': {n: float(phase['start'][n]) for n in crc.ALL_JOINTS},
        'end': {n: float(v) for n, v in phase['end'].items() if n in crc.ALL_JOINTS},
        'goal': {n: float(v) for n, v in phase['goal'].items()}}, indent=2))


crc._save_preplace_cache = dual_save_preplace_cache
lc.lane_goal = _no_straight_goal
crc.wait_action = _wait_action
lc.path_sections = dual_path_sections
lc.SECTION_MAX = DUAL_SECTION_MAX    # 12-07: only the "no sections (max N)" message reads it now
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
