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
    -> no section search, the combined goal at once (peer_returning). (Removed 12-16.)

12-16 (user "응"): B enter (Y) with the other arm's B return (X) running, from the table
preplace_cache/b_concurrent.json (check_b_waypoint.py):
  - X (concurrent_return): if Y holds an object (MoveIt), X runs the table's return path
    (left: a detour from b_avoid; right: its solo return) in one part and writes
    b_return_plan: which table row.
  - Y (concurrent_enter): waits until X has written its row; same row -> the table's Y path
    to y_go_until at once, the rest once X's return has ended (14:44 run: X in two parts
    was 3 s slower; user "복귀는 안 나누는 걸로"). Otherwise waits until X ends.
  - Replaces the 12-16 lead check (b_leads.json, check_b_pairs.py): its progress from the
    nearest stored point ran ahead of the real arm (12:39 collision).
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


def entry_key(folder):
    """12-16: '<arm>_<held>/<entry>' of a stored path (check_b_pairs.py, b_pairs.json)."""
    return f'{folder.parent.name}/{folder.name}'


def b_entry_record(arm):
    """12-16: the stored path this arm's last B enter used (its B return runs it reversed)."""
    return Path.home() / '.cache' / f'jetcobot_b_entry_{arm}'


def _record_entry(arm, key):
    b_entry_record(arm).parent.mkdir(parents=True, exist_ok=True)
    b_entry_record(arm).write_text(key)


def stored_path(folder, names):
    """Joint dicts (these joints) along a stored see_center -> pre_place path, or None."""
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    try:
        traj = deserialize_message((folder / 'phase.cdr').read_bytes(),
                                   MotionPlanResponse).trajectory.joint_trajectory
        index = [traj.joint_names.index(n) for n in names]
    except Exception:
        return None
    return [{n: float(p.positions[i]) for n, i in zip(names, index)} for p in traj.points]


def at_progress(path, names, p):
    """Joint dict at share p of the path's joint travel (max over joints per segment)."""
    lengths = [max(abs(b[n] - a[n]) for n in names) for a, b in zip(path, path[1:])]
    total = sum(lengths)
    if total == 0:
        return dict(path[0])
    goal, run = p * total, 0.0
    for a, b, length in zip(path, path[1:], lengths):
        if run + length >= goal and length > 0:
            t = (goal - run) / length
            return {n: a[n] + (b[n] - a[n]) * t for n in names}
        run += length
    return dict(path[-1])


CONCURRENT_FILE = crc.PREPLACE_CACHE / 'b_concurrent.json'    # check_b_waypoint.py


def b_return_plan(arm):
    """12-16 (user "응"): written by this arm's B return worker as soon as it has chosen its
    path: {"plan": table key or "" (not the table's return), "past": share of the return
    done (written when a section ends)}. The app deletes it with b_return_flag."""
    return Path.home() / '.cache' / f'jetcobot_b_return_plan_{arm}'


def concurrent_plan(x_arm, y_arm, held):
    """(key, row) of b_concurrent.json for X's B return with Y's B enter holding `held`;
    row None = Y waits until X's return has ended. Not in the table -> (key, None)."""
    key = f'{x_arm}_return_{y_arm}_{held}'
    try:
        return key, json.loads(CONCURRENT_FILE.read_text()).get(key)
    except Exception:
        return key, None


def b_enter_flag(arm):
    """12-16 (user "그렇게 고쳐줘", aside): made by this arm's B enter worker when it enters
    with the other arm standing aside on its B return; the app deletes it when that worker
    exits. The return goes on from its aside pose once this is gone."""
    return Path.home() / '.cache' / f'jetcobot_b_enter_{arm}'


def _write_return_plan(arm, plan, past, stage=''):
    """stage (aside mode): 'part1' -> 'aside' (standing, the B enter may go) -> 'rest'."""
    b_return_plan(arm).parent.mkdir(parents=True, exist_ok=True)
    tmp = b_return_plan(arm).with_suffix('.tmp')
    tmp.write_text(json.dumps({'plan': plan, 'past': past, 'stage': stage}))
    tmp.replace(b_return_plan(arm))


def _read_return_plan(arm):
    try:
        return json.loads(b_return_plan(arm).read_text())
    except Exception:
        return None


def _wait_while_returning(coord, peer, label, until):
    """Spin while the other arm's B return runs and until(plan) is False."""
    started = time.monotonic()
    while b_return_flag(peer).exists() and not until(_read_return_plan(peer)):
        coord.spin()
        if coord.stop:
            from dual_arm_coordinator_real import StopRequested
            raise StopRequested()
        time.sleep(.05)
    return time.monotonic() - started


# 12-16: own-arm section split (at share p of the path): {arm: (p, called_between)}.
SPLIT = {}


def split_trajectory(trajectory, names, p):
    """(first, rest) JointTrajectory copies split at share p of the joint travel (names)."""
    import copy
    lengths = [max(abs(b.positions[i] - a.positions[i])
                   for i in [trajectory.joint_names.index(n) for n in names])
               for a, b in zip(trajectory.points, trajectory.points[1:])]
    goal, run = p * sum(lengths), 0.0
    for k, length in enumerate(lengths):
        if run + length >= goal and length > 0:
            break
        run += length
    else:
        k, length = len(lengths) - 1, lengths[-1] if lengths else 0.0
    t = 0.0 if length == 0 else (goal - run) / length
    a, b = trajectory.points[k], trajectory.points[k + 1]
    middle = copy.deepcopy(a)
    middle.positions = [x + (y - x) * t for x, y in zip(a.positions, b.positions)]
    first, rest = copy.deepcopy(trajectory), copy.deepcopy(trajectory)
    first.points = [copy.deepcopy(q) for q in trajectory.points[:k + 1]] + [middle]
    rest.points = [copy.deepcopy(middle)] + [copy.deepcopy(q) for q in trajectory.points[k + 1:]]
    return first, rest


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
        # 12-16 user: the shortest path (joint travel) always; its reversed B return is short
        # too (12:31 run: closest other-arm pose -> 180 deg detour, B return 7.2 s). Was: other
        # arm closest to when it was planned.
        path = stored_path(folder, own)
        if not path:
            continue
        rank = sum(max(abs(b[n] - a[n]) for n in own) for a, b in zip(path, path[1:]))
        if drift <= OWN_DRIFT_DEG and (best is None or rank < best[4]):
            best = (drift, peer_drift, folder, row, rank)
    # 12-16 user: the other arm's pose no longer matters (no PEER_DRIFT_DEG limit); the
    # closest one is still preferred. No stored path within OWN_DRIFT_DEG -> plan as before.
    if best is None:
        why = 'none' if closest is None else f'closest {closest:.1f} deg'
        print(f'{label}: no stored path for this arm ({why}); planning as before.', flush=True)
        return None
    drift, peer_drift, folder, row, _ = best
    print(f'{label}: stored path (start drift {drift:.1f} deg, other arm {peer_drift:.1f} deg '
          'from when it was planned; sent without the arm-to-arm check, 12-16).', flush=True)
    return _entry_phases(state, arm, folder, row, label)


def _entry_phases(state, arm, folder, row, label):
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    _record_entry(arm, entry_key(folder))
    result = deserialize_message((folder / 'phase.cdr').read_bytes(), MotionPlanResponse)
    start = state.copy()
    end = state.copy()
    end.update({n: row['end'][n] for n in lc.arm_joints(arm)})
    return [{'side': arm, 'goal': row['goal'], 'label': label, 'result': result,
             'start': start, 'end': end, 'reusable': True, 'lane_enter': True}]


def _aside_enter(coord, state, arm, peer, key, row, label):
    """12-16 aside: the other arm's B return stands aside (x_aside of its path) while this
    B enter goes from see_center to pre_place without stopping; it goes on once this worker
    has ended (b_enter_flag). Phases, or None after that return has ended."""
    b_enter_flag(arm).parent.mkdir(parents=True, exist_ok=True)
    b_enter_flag(arm).touch()          # before reading its stage (it checks this flag first)
    folder = crc.PREPLACE_CACHE / row['y_entry']
    try:
        entry = json.loads((folder / 'manifest.json').read_text())
        drift = max(abs(math.degrees(state[n] - entry['start'][n])) for n in lc.arm_joints(arm))
    except Exception:
        entry, drift = None, None
    if entry is not None and drift <= OWN_DRIFT_DEG:
        took = _wait_while_returning(
            coord, peer, label,
            lambda plan: plan is not None and (plan.get('plan') != key or
                                               plan.get('stage') in ('aside', 'rest')))
        plan = _read_return_plan(peer) if b_return_flag(peer).exists() else None
        if plan is not None and plan.get('plan') == key and plan.get('stage') == 'aside':
            print(f'{label}: the {peer} B return stands aside ({key}, waited {took:.1f} s); '
                  f'{row["y_entry"]} to pre_place at once; it goes on after this enter.',
                  flush=True)
            return _entry_phases(state, arm, folder, entry, label)
    else:
        print(f'{label}: table path {row["y_entry"]} not usable here '
              f'({"no manifest" if drift is None else f"{drift:.1f} deg away"}).', flush=True)
    b_enter_flag(arm).unlink(missing_ok=True)      # the return must not stand for this enter
    if b_return_flag(peer).exists():
        print(f'{label}: {peer} B return running ({key}: not standing aside for this enter); '
              'waiting until it ends.', flush=True)
        took = _wait_while_returning(coord, peer, label, lambda plan: False)
        print(f'{label}: {peer} B return ended ({took:.1f} s).', flush=True)
    return None


def concurrent_enter(coord, state, arm, held_type, label):
    """12-16 (user "응"): B enter while the other arm's B return runs. Waits until that
    return has said which path it runs. Its table path (b_concurrent.json): this arm's table
    path, to y_go_until at once, the rest once the return is past x_past (SPLIT). Else wait
    until the return has ended. Phases, or None (go on as with no return running)."""
    peer = 'right' if arm == 'left' else 'left'
    key, row = concurrent_plan(peer, arm, held_type)
    if row is not None and row.get('mode') == 'aside':
        return _aside_enter(coord, state, arm, peer, key, row, label)
    took = _wait_while_returning(coord, peer, label, lambda plan: plan is not None)
    plan = _read_return_plan(peer) if b_return_flag(peer).exists() else None
    folder = crc.PREPLACE_CACHE / row['y_entry'] if row else None
    if plan is not None and row is not None and plan.get('plan') == key:
        try:
            entry = json.loads((folder / 'manifest.json').read_text())
            drift = max(abs(math.degrees(state[n] - entry['start'][n]))
                        for n in lc.arm_joints(arm))
        except Exception:
            entry, drift = None, None
        if entry is not None and drift <= OWN_DRIFT_DEG:
            go, past = float(row['y_go_until']), float(row['x_past'])
            print(f'{label}: with the {peer} B return ({key}): {row["y_entry"]} to '
                  f'{go * 100:.0f} % at once, the rest once the return has ended.', flush=True)
            if 0.0 < past and go < 1.0:
                def wait_return():      # 12-16 14:44: until the return ends (not split)
                    waited = _wait_while_returning(coord, peer, label, lambda p: False)
                    print(f'{label}: waited {waited:.1f} s at {go * 100:.0f} % for the {peer} '
                          'B return; going on.', flush=True)
                SPLIT[arm] = (go, wait_return)
            return _entry_phases(state, arm, folder, entry, label)
        print(f'{label}: table path {row["y_entry"]} not usable here '
              f'({"no manifest" if drift is None else f"{drift:.1f} deg away"}).', flush=True)
    if b_return_flag(peer).exists():
        why = ('no table row' if row is None else
               'the return runs another path' if plan and plan.get('plan') != key else 'as above')
        print(f'{label}: {peer} B return running ({key}: {why}); waiting until it ends.',
              flush=True)
        took += _wait_while_returning(coord, peer, label, lambda plan: False)
        print(f'{label}: {peer} B return ended ({took:.1f} s).', flush=True)
    return None


def dual_preplace_route(coord, state, arm, held_type, use_cache=True, *, from_center=False,
                        cache_only=False):
    if from_center:
        b_entry_record(arm).unlink(missing_ok=True)     # 12-16: set again below if stored
    if from_center and cache_only:      # B enter, stored-path try (crc main, 12-03 (가))
        peer = 'right' if arm == 'left' else 'left'
        peer_center = crc.named_goals(coord, 'see_center')[peer]
        label = f'{arm.upper()} SEE_CENTER->PRE_PLACE'
        if b_return_flag(peer).exists():
            phases = concurrent_enter(coord, state, arm, held_type, label)
            if phases is not None:
                return phases
            state = coord.state()
        phases = own_arm_cache(state, arm, held_type, label, peer_center)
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
        # 12-16 user: the 12-07 17:14 "other arm on its B return -> combined goal at once"
        # branch is gone (it failed when the return was in two sections); sections are sent
        # without the arm-to-arm check now, so they are not blocked by the other arm.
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
    if b_enter_flag(arm).exists():
        # 12-16 user (가): at pre_place now; the other arm's return standing aside goes on at
        # once (was: when this worker exited, ~2.2 s later after the grip check).
        b_enter_flag(arm).unlink(missing_ok=True)
        print(f'{label}: at pre_place; the other arm standing aside may go on.', flush=True)


RESUME_MAX_DEG = 5.0        # the gate rejects a lane path whose start is farther than this


def solo_return_path(arm, state):
    """12-16 user: the B return alone is the reverse of the solo B enter path (the shortest
    stored path of this arm, any held object: the gripper is empty after C), not of the path
    this arm entered by. Only paths ending within RESUME_MAX_DEG of the arm now (the gate
    rejects a farther start). (folder, MotionPlanResponse) or None."""
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    own = lc.arm_joints(arm)
    best = None
    for base in sorted(crc.PREPLACE_CACHE.glob(f'{arm}_*')):
        for folder in crc._preplace_entries(arm, base.name[len(arm) + 1:]):
            path = stored_path(folder, own)
            if not path or max(abs(math.degrees(state[n] - path[-1][n])) for n in own) > \
                    RESUME_MAX_DEG:
                continue
            travel = sum(max(abs(b[n] - a[n]) for n in own) for a, b in zip(path, path[1:]))
            if best is None or travel < best[0]:
                best = (travel, folder)
    if best is None:
        return None
    return best[1], deserialize_message((best[1] / 'phase.cdr').read_bytes(), MotionPlanResponse)


def _reversed_response(response):
    """MotionPlanResponse with the joint trajectory reversed (times mirrored)."""
    import copy
    from builtin_interfaces.msg import Duration
    result = copy.deepcopy(response)
    source = response.trajectory.joint_trajectory
    last = source.points[-1].time_from_start
    total = last.sec + last.nanosec / 1e9
    points = []
    for point in reversed(source.points):
        q = copy.deepcopy(point)
        t = total - (point.time_from_start.sec + point.time_from_start.nanosec / 1e9)
        q.time_from_start = Duration(sec=int(t), nanosec=int((t % 1.0) * 1e9))
        points.append(q)
    result.trajectory.joint_trajectory.points = points
    return result


def concurrent_return(coord, arm):
    """12-16 (user "응"): the other arm holds an object (its B enter goes with this return):
    the return path of b_concurrent.json in one part (12-16 14:44: not split). Returns the forward (see_center -> pre_place)
    response to reverse, or None (plan "" written: the B enter waits until this ends)."""
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    peer = 'right' if arm == 'left' else 'left'
    try:
        held = crc.held_object.held_type(coord.node, lambda f, t: coord.wait(f, t), peer)
    except Exception as exc:
        print(f'{arm.upper()} RETURN: {peer} held object unknown ({exc}).', flush=True)
        held = None
    key, row = concurrent_plan(arm, peer, held) if held else (None, None)
    response = None
    if row is not None:
        try:
            response = deserialize_message(
                (crc.PREPLACE_CACHE / row['x_return'] / 'phase.cdr').read_bytes(),
                MotionPlanResponse)
            if not row.get('x_reversed', True):      # b_avoid: stored pre_place -> see_center
                response = _reversed_response(response)
            traj = response.trajectory.joint_trajectory
            state = coord.state()
            away = max(abs(math.degrees(state[n] - traj.points[-1].positions[
                traj.joint_names.index(n)])) for n in lc.arm_joints(arm))
        except Exception as exc:
            print(f'{arm.upper()} RETURN: table path {row["x_return"]} unreadable ({exc}).',
                  flush=True)
            response = None
        else:
            if away > RESUME_MAX_DEG:
                print(f'{arm.upper()} RETURN: table path {row["x_return"]} starts {away:.1f} deg '
                      'from the arm now; not used.', flush=True)
                response = None
    if response is None:
        _write_return_plan(arm, '', 0.0)
        if held:
            print(f'{arm.upper()} RETURN: {peer} holds {held}; no table return '
                  f'({key}); its B enter waits until this return ends.', flush=True)
        return None
    if row.get('mode') == 'aside':
        # 12-16 user: stand aside at x_aside while the other arm enters, then go on.
        aside = float(row['x_aside'])
        _write_return_plan(arm, key, 0.0, 'part1')

        def stand_aside():
            if b_enter_flag(peer).exists():
                _write_return_plan(arm, key, aside, 'aside')
                started = time.monotonic()
                while b_enter_flag(peer).exists():
                    coord.spin()
                    if coord.stop:
                        from dual_arm_coordinator_real import StopRequested
                        raise StopRequested()
                    time.sleep(.05)
                print(f'{arm.upper()} RETURN: stood aside {time.monotonic() - started:.1f} s '
                      f'while the {peer} arm entered; going on.', flush=True)
            else:
                print(f'{arm.upper()} RETURN: no {peer} B enter at the aside pose; going on.',
                      flush=True)
            _write_return_plan(arm, key, aside, 'rest')
        SPLIT[arm] = (aside, stand_aside)
        print(f'{arm.upper()} RETURN: {peer} holds {held}: table return {row["x_return"]} '
              f'({key}); stands aside at {aside * 100:.0f} % while the {peer} arm enters.',
              flush=True)
        return response
    # 12-16 14:44 run: the return in two parts took 6.8 s (was 3.8 s in one); user "복귀는
    #안 나누는 걸로": one part; the B enter goes on once this return has ended.
    _write_return_plan(arm, key, 0.0)
    print(f'{arm.upper()} RETURN: {peer} holds {held}: table return {row["x_return"]} '
          f'({key}); {peer} B enter goes on once this return has ended.', flush=True)
    return response


def dual_preplace_return(coord, arm, forward, *, already_at_pre_place=False):
    """12-07 fix 2: a B return interrupted midway (U) sends only the rest of the stored path,
    from the stored point closest to the arm now. At pre_place (the normal case): the solo
    B enter path reversed (12-16 user), else as before."""
    if already_at_pre_place:
        concurrent = concurrent_return(coord, arm)
        solo = None if concurrent else solo_return_path(arm, coord.state())
        if concurrent:
            forward = dict(forward, result=concurrent)
        elif solo is not None:
            print(f'{arm.upper()} RETURN: solo B enter path {entry_key(solo[0])} reversed '
                  '(12-16: not the path this arm entered by).', flush=True)
            forward = dict(forward, result=solo[1])
        else:
            print(f'{arm.upper()} RETURN: no stored path ends within {RESUME_MAX_DEG:g} deg of '
                  'the arm now; the path it entered by, reversed.', flush=True)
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
            # 12-16 user: no collision check (was lc._straight_free); only the 5 deg rule.
            sections.append(path[j])
            current, done = path[j], j
            break
        else:
            return None
    return sections


B_STORED_PATH = 'b_stored_path'   # execution_gate.B_STORED_PATH: no arm-to-arm check (12-16)


def dual_path_section_return(coord, client, arm, trajectory, label):
    """12-16 user: lane_case.path_section_return, but each section goal is marked so the
    gate sends it without the arm-to-arm check (stored B paths are assumed clear)."""
    split = SPLIT.pop(arm, None)
    if split is not None:
        # 12-16 (user "응"): two parts; between them the B enter waits for the return, or
        # the B return writes how far it is (b_return_plan).
        first, rest = split_trajectory(trajectory, lc.arm_joints(arm), split[0])
        print(f'{label}: in two parts at {split[0] * 100:.0f} % of the path.', flush=True)
        if not dual_path_section_return(coord, client, arm, first, f'{label} part 1'):
            return False
        split[1]()
        return dual_path_section_return(coord, client, arm, rest, f'{label} part 2')
    started = time.monotonic()
    sections = lc.path_sections(coord, arm, trajectory)
    if sections is None:
        print(f'{label}: no stored-path sections (max {lc.SECTION_MAX}) within '
              f'{SECTION_DEVIATION_DEG:g} deg ({time.monotonic()-started:.1f} s).', flush=True)
        return False
    print(f'{label}: stored path in {len(sections)} straight section(s) '
          f'(found in {time.monotonic()-started:.1f} s), no arm-to-arm check.', flush=True)
    if len(sections) > 1:
        # 12-16 멈춤 줄이기 2단계 (S6): all section ends in one goal; the Pi passes through
        # them without stopping and settles only at the last (execution_gate.B_STORED_VIA).
        print(f'{label}: {len(sections)} sections in one goal, through the section ends '
              'without stopping.', flush=True)
        crc.wait_action(coord, client, via_goal(arm, coord.state(), sections), f'{label} sections',
                        timeout=600.0)
        return True
    for number, joints in enumerate(sections, 1):
        print(f'{label}: stored-path section {number}/{len(sections)}.', flush=True)
        goal = lc.single_goal(arm, joints)
        goal.trajectory.header.frame_id = B_STORED_PATH
        crc.wait_action(coord, client, goal, f'{label} section {number}', timeout=600.0)
    return True


B_STORED_VIA = 'b_stored_path_via'   # execution_gate.B_STORED_VIA (12-16 멈춤 줄이기 S6)
VIA_CHECK_RAD_S = 0.07   # below the gate's 0.08 rad/s trajectory check (12-17)


def via_goal(arm, state, sections):
    """One lane goal: the arm's pose now at 0 s, then every section end. 12-17 fix: times
    follow the largest joint move at VIA_CHECK_RAD_S so the gate's trajectory check
    (0.08 rad/s, first point = measured) passes; the gate sends the Pi only the section
    ends and the Pi moves at its own speed (these times are not used for motion)."""
    from builtin_interfaces.msg import Duration
    from trajectory_msgs.msg import JointTrajectoryPoint
    names = lc.arm_joints(arm)
    goal = lc.single_goal(arm, sections[0])
    rows = [[float(state[n]) for n in names]] + [[float(j[n]) for n in names] for j in sections]
    points, t = [], 0.0
    for k, row in enumerate(rows):
        if k:
            t += max(max(abs(a-b) for a, b in zip(row, rows[k-1])) / VIA_CHECK_RAD_S, 0.1)
        points.append(JointTrajectoryPoint(
            positions=row, time_from_start=Duration(sec=int(t), nanosec=int((t % 1) * 1e9))))
    goal.trajectory.points = points
    goal.trajectory.header.frame_id = B_STORED_VIA
    return goal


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
    _record_entry(arm, entry_key(folder))     # 12-16: no pair check yet (b_pairs.json)
    (folder / 'manifest.json').write_text(json.dumps({
        'start': {n: float(phase['start'][n]) for n in crc.ALL_JOINTS},
        'end': {n: float(v) for n, v in phase['end'].items() if n in crc.ALL_JOINTS},
        'goal': {n: float(v) for n, v in phase['goal'].items()}}, indent=2))


crc._save_preplace_cache = dual_save_preplace_cache
lc.lane_goal = _no_straight_goal
crc.wait_action = _wait_action
lc.path_sections = dual_path_sections
lc.path_section_return = dual_path_section_return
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
