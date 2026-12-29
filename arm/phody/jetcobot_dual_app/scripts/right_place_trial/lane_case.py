#!/usr/bin/env python3
"""Stage 2 (B) worker copy for lane path goals (2026-11-30, pick_mult only).

Same command line and flow as coordinated_right_case.py (not changed). User goal
(11-26, corrected 11-30): while one arm does C -> B return, the other arm keeps doing A.

  - B enter: unchanged (combined goal, the other arm waits; stored path as before).
  - B return: the stored enter path reversed, sent as ONE ARM's goal
    (/jetcobot_dual/guarded_joint_goal). The gate (lane_path_goals:=true) moves it as
    one straight endpoint to see_center, checked against the other arm's remaining
    A path (blocked while it moves -> wait for its goal, check again).
  - Blocked (12-02 user decisions): stay at pre_place; each time the other arm stands still,
    the same lane goal again, and if still blocked a fresh MoveIt plan around it right then
    (no deadlock when it stays there); if that fails, wait for its next stop (max 180 s).
  - Still blocked after that (12-01 user decision): wait until the other arm stands still,
    then a fresh MoveIt plan to see_center around it (combined goal); if that fails, the old
    stored-path combined return once.
"""
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coordinated_right_case as crc  # noqa: E402

LANE_ACTION = '/jetcobot_dual/guarded_joint_goal/follow_joint_trajectory'
ORIGINAL_EXECUTE = crc.execute_phases
ORIGINAL_RETURN = crc.preplace_return


def arm_joints(arm):
    return tuple(f'{arm}_{i}_Joint' for i in range(1, 7))


def lane_preplace_return(coord, arm, forward, *, already_at_pre_place=False):
    """Stage 2 return: the stored path reversed as a lane goal."""
    if not already_at_pre_place:
        return ORIGINAL_RETURN(coord, arm, forward, already_at_pre_place=False)
    import copy
    from builtin_interfaces.msg import Duration
    from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
    see_center = crc.named_goals(coord, 'see_center')[arm]
    source = forward['result'].trajectory.joint_trajectory
    total = source.points[-1].time_from_start.sec + source.points[-1].time_from_start.nanosec / 1e9
    reverse = JointTrajectory()
    reverse.joint_names = list(source.joint_names)
    for point in reversed(source.points):
        t = total - (point.time_from_start.sec + point.time_from_start.nanosec / 1e9)
        reverse.points.append(JointTrajectoryPoint(
            positions=list(point.positions),
            time_from_start=Duration(sec=int(t), nanosec=int((t % 1.0) * 1e9))))
    result = copy.deepcopy(forward['result'])
    result.trajectory.joint_trajectory = reverse
    state = coord.state()
    start = state.copy()
    start.update(dict(zip(reverse.joint_names, reverse.points[0].positions)))
    end = state.copy()
    end.update({n: v for n, v in zip(reverse.joint_names, reverse.points[-1].positions)
                if n in arm_joints(arm)})
    print(f'{arm.upper()} RETURN: stored pre_place path reversed as a lane goal '
          '(the gate checks it against the other arm).', flush=True)
    return [{'side': arm, 'goal': see_center, 'label': f'{arm.upper()} PRE_PLACE->SEE_CENTER',
             'result': result, 'start': start, 'end': end, 'reusable': True, 'lane': True}]


OTHER_STILL_S = 1.5          # 12-01: the other arm counts as stopped after this long still
OTHER_STILL_DEG = 0.5
OTHER_STILL_TIMEOUT_S = 60.0


def wait_other_still(coord, arm):
    """Wait until the other arm's joints stay within 0.5 deg for 1.5 s (its goal ended)."""
    other = arm_joints('right' if arm == 'left' else 'left')
    reference = coord.state()
    started = since = time.monotonic()
    while time.monotonic() - started < OTHER_STILL_TIMEOUT_S:
        time.sleep(0.2)
        state = coord.state()
        now = time.monotonic()
        if max(abs(math.degrees(state[n] - reference[n])) for n in other) > OTHER_STILL_DEG:
            reference, since = state, now
        elif now - since >= OTHER_STILL_S:
            return True
    return False


LANE_WAIT_TIMEOUT_S = 180.0  # 12-02: wait for the other arm's pick (A ~40 s) before giving up


def wait_other_stop(coord, arm, deadline, need_move):
    """12-02: wait until the other arm stands still for 1.5 s (need_move: it must move first,
    i.e. its next stop). False at the deadline."""
    other = arm_joints('right' if arm == 'left' else 'left')
    reference = coord.state()
    moved, since = not need_move, time.monotonic()
    while time.monotonic() < deadline:
        time.sleep(0.2)
        state = coord.state()
        now = time.monotonic()
        if max(abs(math.degrees(state[n] - reference[n])) for n in other) > OTHER_STILL_DEG:
            reference, since, moved = state, now, True
        elif moved and now - since >= OTHER_STILL_S:
            return True
    return False


def lane_goal(trajectory, arm):
    """The moving arm's joints of a stored 12-joint path, same timing."""
    from control_msgs.action import FollowJointTrajectory
    from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
    own = arm_joints(arm)
    index = [trajectory.joint_names.index(name) for name in own]
    goal = FollowJointTrajectory.Goal()
    goal.trajectory = JointTrajectory()
    goal.trajectory.joint_names = list(own)
    for point in trajectory.points:
        goal.trajectory.points.append(JointTrajectoryPoint(
            positions=[float(point.positions[i]) for i in index],
            time_from_start=point.time_from_start))
    return goal


# 2026-12-03 user decision (A): a blocked B return first tries lift -> rotate J1 -> lower
# before the fresh RRT plan. 12:15 the RRT return stretched the left arm over the right base
# (J3 -4.4) and hit the right upper arm; MoveIt showed this lift path collision-free there.
# Upright (J2..J5 = 0): MoveIt collision-free for left return with right picking obj3 or at
# see_center, and for right return with left at see_center (J3 -20 / J4 -10 hit right_4_Link).
LIFT_DEG = {2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}   # joint index (1-based): deg; J1, J6 kept


def single_goal(arm, joints):
    """One-point lane goal for this arm (the gate checks it against the other arm path)."""
    from builtin_interfaces.msg import Duration
    from control_msgs.action import FollowJointTrajectory
    from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
    goal = FollowJointTrajectory.Goal()
    goal.trajectory = JointTrajectory()
    goal.trajectory.joint_names = list(arm_joints(arm))
    goal.trajectory.points = [JointTrajectoryPoint(
        positions=[float(joints[n]) for n in arm_joints(arm)], time_from_start=Duration(sec=1))]
    return goal


def lift_rotate_return(coord, client, arm, see_center, label):
    """Lift, rotate J1/J6 to see_center, lower. False when a section is blocked by the other
    arm (the arm stays where it is; the caller then plans the fresh RRT return as before)."""
    names = arm_joints(arm)
    lift = {n: coord.state()[n] for n in names}
    for index, degrees in LIFT_DEG.items():
        lift[names[index - 1]] = math.radians(degrees)
    rotate = dict(lift)
    for index in (1, 6):
        rotate[names[index - 1]] = see_center[names[index - 1]]
    sections = (('lift', lift), ('rotate', rotate), ('lower', {n: see_center[n] for n in names}))
    for number, (name, joints) in enumerate(sections, 1):
        print(f'{label}: lift-rotate-lower {number}/3 ({name}).', flush=True)
        try:
            crc.wait_action(coord, client, single_goal(arm, joints),
                            f'{label} lift-rotate-lower {name}', timeout=600.0)
        except RuntimeError as exc:
            if 'collides with the other arm path; no Pi goal sent' not in str(exc):
                raise
            print(f'{label}: lift-rotate-lower {name} blocked ({exc}); fresh planned return.',
                  flush=True)
            return False
    return True


# 2026-12-03 user decision (나): the gate moves a lane goal as ONE straight line to its end,
# and that line hits the other arm (15:28 run: all three B returns blocked -> lift-rotate,
# 14-21 s). The stored path itself goes around the other arm. When the straight return is
# blocked, first follow the stored path as a few straight sections: from where the arm is,
# the farthest stored-path point reachable by a straight joint line that MoveIt finds
# collision-free with the other arm where it stands now. All sections are found before any
# motion; more than SECTION_MAX needed -> no motion, lift-rotate-lower as before. Each section
# is still a one-point goal the gate checks against the other arm's remaining path.
SECTION_MAX = 3
SECTION_STEP_DEG = 2.0        # interpolation step of the straight-line check
SECTION_CANDIDATES = 15       # stored-path points tried as section ends (evenly spaced)


def _straight_free(coord, state, arm, start, end, cache):
    names = arm_joints(arm)
    span = max(abs(math.degrees(end[n] - start[n])) for n in names)
    steps = max(1, int(math.ceil(span / SECTION_STEP_DEG)))
    for k in range(1, steps + 1):
        q = dict(state)
        q.update({n: start[n] + (end[n] - start[n]) * k / steps for n in names})
        key = tuple(round(q[n], 4) for n in names)
        if key not in cache:
            cache[key] = coord.valid(q, group_name='both_arms')
        if not cache[key]:
            return False
    return True


def path_sections(coord, arm, trajectory):
    """Section ends (own-arm joint dicts) along the stored path, or None."""
    names = arm_joints(arm)
    index = [trajectory.joint_names.index(n) for n in names]
    path = [{n: float(p.positions[i]) for n, i in zip(names, index)} for p in trajectory.points]
    stride = max(1, len(path) // SECTION_CANDIDATES)
    candidates = list(range(stride, len(path) - 1, stride)) + [len(path) - 1]
    state = coord.state()
    current = {n: state[n] for n in names}
    cache, sections, done = {}, [], -1
    while not sections or done != len(path) - 1:
        if len(sections) == SECTION_MAX:
            return None
        for j in reversed([c for c in candidates if c > done]):
            if _straight_free(coord, state, arm, current, path[j], cache):
                sections.append(path[j])
                current, done = path[j], j
                break
        else:
            return None
    return sections


def path_section_return(coord, client, arm, trajectory, label):
    """Follow the stored path in straight sections. False: none found or the gate blocked
    one (the arm stays where it is; the caller goes on with lift-rotate-lower)."""
    started = time.monotonic()
    sections = path_sections(coord, arm, trajectory)
    if sections is None:
        print(f'{label}: no stored-path sections (max {SECTION_MAX}) clear of the other arm '
              f'({time.monotonic()-started:.1f} s).', flush=True)
        return False
    print(f'{label}: stored path in {len(sections)} straight section(s) '
          f'(found in {time.monotonic()-started:.1f} s).', flush=True)
    for number, joints in enumerate(sections, 1):
        print(f'{label}: stored-path section {number}/{len(sections)}.', flush=True)
        try:
            crc.wait_action(coord, client, single_goal(arm, joints),
                            f'{label} section {number}', timeout=600.0)
        except RuntimeError as exc:
            if 'collides with the other arm path; no Pi goal sent' not in str(exc):
                raise
            print(f'{label}: section {number} blocked ({exc}).', flush=True)
            return False
    return True


def lane_execute_phases(coord, phases):
    """Lane phases: one-arm path goal. Other phases: unchanged combined execution."""
    from control_msgs.action import FollowJointTrajectory
    from rclpy.action import ActionClient
    if not any(phase.get('lane') for phase in phases):
        return ORIGINAL_EXECUTE(coord, phases)
    if not all(phase.get('lane') for phase in phases):
        # Stage-2 enter/return have one stored phase; never mix the two ways.
        raise RuntimeError('Lane and combined phases in one stage; no motion sent')
    client = None
    for index, phase in enumerate(phases, 1):
        if client is None:
            client = ActionClient(coord.node, FollowJointTrajectory, LANE_ACTION)
        arm, goal, label = phase['side'], phase['goal'], phase['label']
        print(f'PHASE {index}/{len(phases)}: {label} as a {arm} lane path goal.', flush=True)
        started = time.monotonic()
        try:
            crc.wait_action(coord, client, lane_goal(phase['result'].trajectory.joint_trajectory, arm),
                            label, timeout=600.0)
        except RuntimeError as exc:
            if 'collides with the other arm path; no Pi goal sent' not in str(exc):
                raise
            # 12-02 user decisions: the other arm's pick blocks this return (its path or this
            # arm's see_center). Stay at pre_place. Each time the other arm stands still: send
            # the same lane goal again; still blocked while it stands -> plan a fresh return
            # around it now (it may stay there, e.g. holding and waiting for the basket ->
            # no deadlock); if that fails too, wait for its next move and stop.
            # 12-03 user decision: blocked at once -> lift-rotate-lower right away (no 1.5 s
            # stand-still wait and no resend of the same straight goal first). If that is
            # blocked too (the other arm moving), the wait loop below runs as before.
            print(f'{label}: lane blocked by the other arm ({exc}); stored-path sections, '
                  'else lift-rotate-lower now.', flush=True)
            cleared = (path_section_return(coord, client, arm,
                                           phase['result'].trajectory.joint_trajectory, label)
                       or lift_rotate_return(coord, client, arm, goal, label))
            if not cleared:
                print(f'{label}: lift-rotate-lower blocked too; waiting where the arm is '
                      'until the other arm stands still.', flush=True)
            deadline = time.monotonic() + LANE_WAIT_TIMEOUT_S
            need_move = False
            lane_start = phase['result'].trajectory.joint_trajectory
            lane_start = dict(zip(lane_start.joint_names, lane_start.points[0].positions))
            while not cleared and wait_other_stop(coord, arm, deadline, need_move):
                need_move = True
                # 12-03 fix: a lift-rotate-lower blocked midway leaves the arm off pre_place;
                # the stored straight path starts at pre_place (the gate rejects a start
                # > 5 deg away), so only resend it while the arm is still there.
                state = coord.state()
                at_start = max(abs(math.degrees(state[n] - lane_start[n]))
                               for n in arm_joints(arm)) <= 5.0
                if at_start:
                    try:
                        crc.wait_action(coord, client,
                                        lane_goal(phase['result'].trajectory.joint_trajectory, arm),
                                        label, timeout=600.0)
                        cleared = True
                        break
                    except RuntimeError as again:
                        if 'collides with the other arm path; no Pi goal sent' not in str(again):
                            raise
                print(f'{label}: still blocked while the other arm stands; lift-rotate-lower, '
                      'then a fresh planned return around it.', flush=True)
                if lift_rotate_return(coord, client, arm, goal, label):
                    cleared = True
                    break
                fresh = crc.plan_phase(coord, coord.state(), arm, goal, f'{label} (fresh plan)')
                if fresh is not None:
                    try:
                        ORIGINAL_EXECUTE(coord, [fresh])
                        cleared = True
                        break
                    except RuntimeError as fresh_exc:
                        print(f'{label}: fresh planned return failed ({fresh_exc}).', flush=True)
                print(f'{label}: waiting for the other arm to move and stop again.', flush=True)
            if cleared:
                measured = coord.state()
                error = max(abs(math.degrees(measured[joint]-goal[joint])) for joint in goal)
                print(f'{label}: measured goal difference {error:.1f} deg '
                      f'({time.monotonic()-started:.1f} s incl. waiting).', flush=True)
                if error > 5.0:
                    raise RuntimeError(f'{label}: measured goal differs by {error:.1f} deg; '
                                       'remaining phases were not sent')
                continue
            # 12-01 user decision (now after the wait above): wait until the other arm stands
            # still, plan a fresh MoveIt return to see_center around it (combined goal, the
            # other arm held), and only if that fails the old stored-path combined return once.
            print(f'{label}: still blocked after {LANE_WAIT_TIMEOUT_S:g} s; '
                  'then a fresh planned return.', flush=True)
            fresh = None
            if wait_other_still(coord, arm):
                if lift_rotate_return(coord, client, arm, goal, label):
                    continue
                fresh = crc.plan_phase(coord, coord.state(), arm, goal,
                                       f'{label} (fresh plan)')
            else:
                print(f'{label}: the other arm did not stop within {OTHER_STILL_TIMEOUT_S:g} s.',
                      flush=True)
            if fresh is not None:
                try:
                    ORIGINAL_EXECUTE(coord, [fresh])
                    continue
                except RuntimeError as fresh_exc:
                    print(f'{label}: fresh planned return failed ({fresh_exc}).', flush=True)
            print(f'{label}: old stored-path combined return once.', flush=True)
            ORIGINAL_EXECUTE(coord, [dict(phase, lane=False)])
            continue
        measured = coord.state()
        error = max(abs(math.degrees(measured[joint]-goal[joint])) for joint in goal)
        print(f'{label}: measured goal difference {error:.1f} deg '
              f'({time.monotonic()-started:.1f} s with gate check).', flush=True)
        if error > 5.0:
            raise RuntimeError(f'{label}: measured goal differs by {error:.1f} deg; '
                               'remaining phases were not sent')


crc.preplace_return = lane_preplace_return
crc.execute_phases = lane_execute_phases

if __name__ == '__main__':
    try:
        raise SystemExit(crc.main())
    except KeyboardInterrupt:
        print('INTERRUPTED; inspect both robots before retrying.', flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f'ERROR {type(exc).__name__}: {exc}', flush=True)
        raise SystemExit(1)
