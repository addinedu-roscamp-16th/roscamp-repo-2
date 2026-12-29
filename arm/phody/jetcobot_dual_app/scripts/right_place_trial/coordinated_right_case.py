#!/usr/bin/env python3
"""Reach the case with the left arm held or yielded before the right passes.

Default is plan only. --execute closes the right gripper and replans later
phases from fresh measured joints through the combined gate.
There is no case insertion or gripper opening.
"""
import argparse
import json
import math
import time
from pathlib import Path

import numpy as np

import sys
# Append (not insert): moveit_pick has same-named older modules
# (dual_arm_coordinator_real.py, move_right_sam_yaw.py) that must not shadow ours.
sys.path.append(str(Path(__file__).resolve().parents[1] / 'moveit_pick'))
import held_object  # noqa: E402
from dual_arm_coordinator_real import DualArmCoordinator
from move_right_sam_yaw import GRASP_CLOSED_TIP_OFFSET_MM, tcp_down_tilt_deg
from place_right_in_case import (
    CASE_CONFIG, URDF, RIGHT_JOINTS,
    case_arrival_pose, case_center_and_rim, check_case_scene, close_gripper, measured_tcp,
    right_see_center, wait_action,
)
from paired_progress_route import (sample_arm, first_safe_overlap, make_phase,
                                   PlanningMargin)

ALL_JOINTS = tuple(f'{side}_{index}_Joint'
                   for side in ('left', 'right') for index in range(1, 7))

_T0 = time.monotonic()
_T_LAST = [_T0]


def mark(label):
    """Timing line: time since the previous mark and since start (2026-11-19)."""
    now = time.monotonic()
    print(f'TIME {label}: {now-_T_LAST[0]:.1f} s (total {now-_T0:.1f} s)', flush=True)
    _T_LAST[0] = now


def save_checked_plan(folder, arm, held_type, case_xy, rim_z_mm, strategy, phases):
    """Persist only an already checked arrival route; no motion is sent."""
    from rclpy.serialization import serialize_message
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, phase in enumerate(phases, 1):
        name = f'phase_{index:02d}.cdr'
        (folder / name).write_bytes(serialize_message(phase['result']))
        rows.append({key: phase[key] for key in ('side', 'goal', 'label',
                                                  'start', 'end')} | {'file': name})

    def json_numpy(value):
        if isinstance(value, (np.ndarray, np.generic)):
            return value.tolist()
        raise TypeError(f'Cannot serialize {type(value).__name__}')

    manifest = {'arm': arm, 'held_type': held_type,
                'case_xy_m': case_xy.tolist(), 'rim_z_mm': rim_z_mm,
                'strategy': strategy, 'phases': rows}
    (folder / 'manifest.json').write_text(json.dumps(manifest, indent=2,
                                                    default=json_numpy))


def load_checked_plan(folder, coord, state, arm, held_type, case_xy, rim_z_mm):
    """Recheck a saved route against fresh measured joints and the live scene."""
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    manifest = json.loads((folder / 'manifest.json').read_text())
    if (manifest['arm'] != arm or manifest['held_type'] != held_type or
            np.linalg.norm(np.asarray(manifest['case_xy_m']) - case_xy) > 1e-6 or
            abs(manifest['rim_z_mm'] - rim_z_mm) > 1e-6):
        raise RuntimeError('Cached case plan target does not match this run')
    rows = manifest['phases']
    if not rows or not coord.valid(state, group_name='both_arms'):
        raise RuntimeError('Cached case plan is empty or current arms collide')
    phases = []
    projected = state.copy()
    for index, row in enumerate(rows):
        start = row['start']
        drift = max(abs(math.degrees(projected[name] - start[name]))
                    for name in ALL_JOINTS)
        if drift > 5.0:
            raise RuntimeError(f'Cached phase {index+1} start differs by {drift:.1f} deg')
        result = deserialize_message((folder / row['file']).read_bytes(),
                                     MotionPlanResponse)
        trajectory = result.trajectory.joint_trajectory
        if (set(trajectory.joint_names) != set(ALL_JOINTS) or
                not trajectory.points):
            raise RuntimeError('Cached route lacks a complete 12-joint path')
        if any(abs(float(value) - float(row['end'][name])) > 1e-5
               for name, value in zip(trajectory.joint_names,
                                      trajectory.points[-1].positions)):
            raise RuntimeError('Cached route endpoint does not match its manifest')
        if index == 0 and drift > 0:
            steps = max(1, math.ceil(math.radians(drift) / math.radians(1.0)))
            connection = []
            for step in range(steps+1):
                fraction = step / steps
                q = projected.copy()
                q.update({name: projected[name] + fraction * (start[name] - projected[name])
                          for name in ALL_JOINTS})
                connection.append(q)
            if not coord.valid_many(connection, group_name='both_arms'):
                raise RuntimeError('Measured-to-cached start connection collides')
        coord.check_trajectory(trajectory, projected, group_name='both_arms',
                               geometric_only=True)
        phase = {'side': row['side'], 'goal': row['goal'],
                 'label': row['label'], 'result': result,
                 'start': start, 'end': row['end']}
        phases.append(phase)
        projected = row['end'].copy()
    return manifest['strategy'], phases


def require_coordinated_gate(coord):
    from rcl_interfaces.srv import GetParameters
    client = coord.node.create_client(
        GetParameters, '/jetcobot_dual/selected_arm_execution_gate/get_parameters')
    if not client.wait_for_service(timeout_sec=6.0):
        raise RuntimeError('Coordinated execution gate unavailable')
    response = coord.wait(client.call_async(GetParameters.Request(
        names=['execution_arm', 'trajectory_backend', 'coordinated_execution'])), 8.0)
    values = response.values
    if (len(values) != 3 or values[0].string_value != 'both' or
            values[1].string_value != 'sdk_drag_hybrid' or
            not values[2].bool_value):
        raise RuntimeError('Restart MoveIt with coordinated_execution:=true')


def plan_phase(coord, state, side, goal, label, *, pose_goal=None):
    """Plan one moving arm and validate it with the peer held in the scene."""
    if not coord.valid(state, group_name='both_arms'):
        # 12-04 user decision (나): say what collides (log only).
        try:
            pairs = ', '.join(coord.contacts(state, group_name='both_arms')) or 'none reported'
        except Exception as exc:
            pairs = f'unknown ({exc})'
        print(f'{label}: start state collides: {pairs}.', flush=True)
        raise RuntimeError(f'{label}: measured combined state collides in MoveIt scene')
    if goal is not None and not coord.valid(dict(state, **goal), group_name='both_arms'):
        print(f'{label}: target collides with held arm or case.', flush=True)
        return None
    attempts = 1 if pose_goal is not None or side == 'both' else 3
    for attempt in range(1, attempts+1):
        print(f'{label}: plan attempt {attempt}/{attempts}', flush=True)
        started = time.monotonic()
        if pose_goal is not None:
            result = coord.plan_pose_goal(side, state, *pose_goal, orientation_tolerance_deg=4.0)
        elif side == 'both':
            result = plan_both(coord, state, goal)
        else:
            result = coord.plan_joint_goal(side, state, goal)
        if result is None:
            print(f'{label}: planner returned no path in '
                  f'{time.monotonic()-started:.1f}s.', flush=True)
            continue
        trajectory = result.trajectory.joint_trajectory
        try:
            coord.check_trajectory(trajectory, state, group_name='both_arms',
                                   geometric_only=True)
        except RuntimeError as exc:
            if str(exc) != 'Planned trajectory collides after retiming':
                raise
            continue
        end = state.copy()
        end.update(zip(trajectory.joint_names, trajectory.points[-1].positions))
        print(f'{label}: checked path in {time.monotonic()-started:.1f}s.',
              flush=True)
        if goal is None:
            goal = {name: end[name] for name in trajectory.joint_names}
        return {'side': side, 'goal': goal, 'label': label,
                'result': result, 'start': state.copy(), 'end': end}
    return None


def plan_both(coord, state, goal):
    """Request one joint-space plan in which both arms have distinct goals."""
    from moveit_msgs.msg import Constraints, JointConstraint
    from moveit_msgs.srv import GetMotionPlan
    request = GetMotionPlan.Request()
    motion = request.motion_plan_request
    motion.group_name = 'both_arms'
    motion.pipeline_id = 'ompl'
    motion.planner_id = 'RRTConnectkConfigDefault'
    motion.start_state = coord.robot_state(state)
    motion.num_planning_attempts = 2
    motion.allowed_planning_time = 8.0
    motion.max_velocity_scaling_factor = .10
    motion.max_acceleration_scaling_factor = .10
    motion.goal_constraints = [Constraints(joint_constraints=[JointConstraint(
        joint_name=name, position=float(goal[name]), tolerance_above=.004,
        tolerance_below=.004, weight=1.0) for name in ALL_JOINTS])]
    response = coord.wait(coord.planner.call_async(request), timeout=26.0).motion_plan_response
    if response.error_code.val != 1:
        return None
    if set(response.trajectory.joint_trajectory.joint_names) != set(ALL_JOINTS):
        raise RuntimeError('MoveIt returned incomplete dual-arm trajectory')
    return response


def execute_phases(coord, phases):
    """Use the freshly checked first plan; replan after later arm moves."""
    from control_msgs.action import FollowJointTrajectory
    from rclpy.action import ActionClient
    client = ActionClient(coord.node, FollowJointTrajectory,
        '/jetcobot_dual/guarded_both_controller/follow_joint_trajectory')
    for index, phase in enumerate(phases, 1):
        state = coord.state()
        side, goal, label = phase['side'], phase['goal'], phase['label']
        # Moving arm only: in concurrent mode the other arm may still be picking.
        # The gate runs this phase alone and checks it against the other arm's
        # measured pose after that arm has stopped.
        drift = max(abs(math.degrees(state[name]-phase['start'][name]))
                    for name in ALL_JOINTS if side == 'both' or name.startswith(side + '_'))
        reusable = index == 1 or phase.get('reusable', False)
        if reusable and drift <= (5.0 if index == 1 else 3.0) and coord.valid(state, group_name='both_arms'):
            if index > 1:
                # Collision-check only (no planning) from the measured start.
                coord.check_trajectory(phase['result'].trajectory.joint_trajectory, state,
                                       group_name='both_arms', geometric_only=True)
            print(f'PHASE {index}/{len(phases)}: use freshly checked {label} '
                  f'plan; start drift={drift:.1f} deg.', flush=True)
            current = phase
        else:
            print(f'PHASE {index}/{len(phases)}: replan {label} from measured arms.',
                  flush=True)
            current = plan_phase(coord, state, side, goal, label)
        if current is None:
            raise RuntimeError(f'{label}: no path from measured arms; '
                               'remaining phases were not sent')
        wait_action(coord, client, FollowJointTrajectory.Goal(
            trajectory=current['result'].trajectory.joint_trajectory),
            label, timeout=600.0)
        measured = coord.state()
        error = max(abs(math.degrees(measured[joint]-goal[joint])) for joint in goal)
        print(f'{label}: measured goal difference {error:.1f} deg.', flush=True)
        if error > 5.0:
            raise RuntimeError(f'{label}: measured goal differs by {error:.1f} deg; '
                               'remaining phases were not sent')


def check_arrival_geometry(coord, end, case_xy, rim_z_mm, arm='right'):
    pose = measured_tcp(coord, end, f'{arm}_TCP')
    xyz = np.array([pose.position.x, pose.position.y, pose.position.z])
    xy_error = float(np.linalg.norm(xyz[:2] - case_xy) * 1000.0)
    tip_above = (xyz[2] * 1000.0 - GRASP_CLOSED_TIP_OFFSET_MM[arm]
                 - rim_z_mm)
    q = pose.orientation
    down_tilt = tcp_down_tilt_deg([q.x, q.y, q.z, q.w])
    y_parallel = math.degrees(math.acos(min(1.0, abs(1.0-2.0*(q.x*q.x+q.z*q.z)))))
    print(f'COORDINATED GOAL: {arm} TCP mm={np.round(xyz*1000,1).tolist()}, '
          f'XY error={xy_error:.1f} mm, tips above rim={tip_above:.1f} mm, '
          f'down tilt={down_tilt:.1f} deg, Y parallel error={y_parallel:.1f} deg.',
          flush=True)
    # Hardware-scale limits (user: ~10 mm errors are normal).
    if (xy_error > 15.0 or not 20.0 <= tip_above <= 45.0 or
            down_tilt > 10.0 or y_parallel > 10.0):
        raise RuntimeError('Combined arrival geometry outside case range')


def joint_travel(phase):
    trajectory = phase['result'].trajectory.joint_trajectory
    previous = [phase['start'][name] for name in trajectory.joint_names]
    total = 0.0
    for point in trajectory.points:
        total += sum(abs(b-a) for a, b in zip(previous, point.positions))
        previous = point.positions
    return total


def travel_ratio(phase):
    trajectory = phase['result'].trajectory.joint_trajectory
    start = [phase['start'][name] for name in trajectory.joint_names]
    direct = sum(abs(b-a) for a, b in zip(start, trajectory.points[-1].positions))
    return joint_travel(phase) / max(direct, math.radians(1.0))


def simple_enough(phase):
    """Reject a winding 12-joint RRT path before it can reach the gate."""
    trajectory = phase['result'].trajectory.joint_trajectory
    names = trajectory.joint_names
    start = [phase['start'][name] for name in names]
    goal = list(trajectory.points[-1].positions)
    direct = sum(abs(b-a) for a, b in zip(start, goal))
    previous = start
    travel = 0.0
    for point in trajectory.points:
        current = point.positions
        travel += sum(abs(b-a) for a, b in zip(previous, current))
        previous = current
    ratio = travel / max(direct, math.radians(1.0))
    if ratio > 1.6:
        print(f'{phase["label"]}: winding route rejected '
              f'(joint travel {ratio:.2f}x direct); trying simpler sequence.',
              flush=True)
        return False
    return True


ARM_JOINTS = {side: tuple(f'{side}_{i}_Joint' for i in range(1, 7))
              for side in ('left', 'right')}


def other(arm):
    return 'left' if arm == 'right' else 'right'


def paired_validity(coord, state, order):
    """valid(q)/valid.many(rows) for tuples laid out as `order` joint names."""
    def valid(q):
        combined = state.copy()
        combined.update(zip(order, q))
        return coord.valid(combined, group_name='both_arms')

    def valid_many(rows):
        states = []
        for q in rows:
            combined = state.copy()
            combined.update(zip(order, q))
            states.append(combined)
        return coord.valid_many(states, group_name='both_arms')
    valid.many = valid_many
    return valid


# Yield candidates as (J1, J2, J3) deltas in rad; J1 sign "away" is the
# existing wide_yield direction (+ for left, - for right). wide_yield first.
YIELD_DELTAS = {
    'wide_yield':     (0.50, -0.30, 0.35),
    'rotate_away':    (0.50, 0.00, 0.00),
    'rotate_far':     (0.75, -0.15, 0.20),
    'rotate_mid':     (0.30, -0.30, 0.35),
    'lean_back':      (0.00, -0.40, 0.60),
    'lean_rotate':    (0.30, -0.50, 0.70),
    'rotate_toward':  (-0.40, -0.30, 0.35),
    'small_rotate':   (0.25, -0.15, 0.20),
}


def choose_faster_yield(coord, state, arm, peer, mover_phase, order):
    """Score yield poses by how long the placing arm must wait.

    Each candidate: straight joint move of the peer from its current pose.
    Rejected if the straight move collides with the placing arm still at its
    start, or if the final pose collides with the placing arm's path. Score =
    peer steps the placing arm must wait (first_safe_overlap), then peer
    travel. Coarse (every 3rd placing-arm sample) for speed; the chosen pose
    is re-planned and checked in full afterwards. All checks use the planning
    margin that is active in the caller.
    """
    direction = 1.0 if peer == 'left' else -1.0
    names = ARM_JOINTS[peer]
    start = tuple(state[n] for n in names)
    mover_points = sample_arm(mover_phase, ARM_JOINTS[arm])
    coarse_mover = mover_points[::3] + ([mover_points[-1]] if (len(mover_points)-1) % 3 else [])
    mover_start = mover_points[0]
    valid = paired_validity(coord, state, order)
    results = []
    for name, (d1, d2, d3) in YIELD_DELTAS.items():
        goal = list(start)
        for index, delta in ((0, direction*d1), (1, d2), (2, d3)):
            lo, hi = coord.limits[names[index]]
            goal[index] = min(hi, max(lo, goal[index] + delta))
        steps = max(1, math.ceil(max(abs(a-b) for a, b in zip(start, goal)) / math.radians(5.0)))
        peer_points = [tuple(a + (b-a)*i/steps for a, b in zip(start, goal)) for i in range(steps+1)]
        if not valid.many([q + mover_start for q in peer_points]):
            results.append((name, None, 'yield move blocked'))
            continue
        try:
            wait = first_safe_overlap(peer_points, coarse_mover, valid)
        except ValueError:
            results.append((name, None, 'blocks the placing path'))
            continue
        travel = sum(abs(a-b) for a, b in zip(start, goal))
        results.append((name, (wait, travel, dict(zip(names, goal))),
                        f'wait {wait}/{steps} steps'))
    print('YIELD CANDIDATES: ' + '; '.join(f'{n}: {info}' for n, _, info in results), flush=True)
    scored = [(score[0], score[1], name, score[2]) for name, score, _ in results if score]
    if not scored:
        return None, None
    _, _, best_name, best_goal = min(scored)
    return best_name, best_goal


def checked_goal(coord, state, case_xy, rim_z_mm, allow_staged=False, arm='right'):
    peer = other(arm)
    # The small-yield dual route entered the padded collision geometry of
    # left_2_Link and right_gripper_left1 on 2026-11-19. Do not retry it.
    candidates = [(name, goal) for name, goal in
                  coord.yield_candidates(peer, state)
                  if name == 'wide_yield']
    # Plan each arm in a stable held-peer scene, then use a progress grid to
    # overlap only their independently safe suffixes. No 12-DOF random RRT
    # route or home fallback is used for this case approach.
    for name, peer_goal in candidates:
        print(f'PAIRED PLAN: {arm} places, {peer}={name}', flush=True)
        projected = state.copy()
        # RRT is random: a winding result is replanned instead of ending the run.
        peer_phase = None
        for _ in range(3):
            peer_phase = plan_phase(coord, projected, peer, peer_goal,
                                    f'{peer.upper()} YIELD ({name})')
            if peer_phase is None or simple_enough(peer_phase):
                break
            peer_phase = None
        if peer_phase is None:
            continue
        projected = peer_phase['end']
        # Keep the shortest of several simple RRT results so the placing arm
        # does not take an unnecessarily wide swing.
        label = f'{arm.upper()} CASE ARRIVAL'
        options, winding = [], []
        for attempt in range(5):
            pose = case_arrival_pose(case_xy, rim_z_mm, arm, reverse_y=attempt % 2 == 1)
            option = plan_phase(coord, projected, arm, None, label, pose_goal=pose)
            if option is None:
                continue
            if simple_enough(option):
                options.append(option)
                # Planning is now ~1 s per try, so keep the shortest of up to
                # 3 simple paths: a 429-deg first path cost ~6 s of motion.
                if len(options) >= 3:
                    break
            else:
                winding.append(option)
        if not options and winding:
            # Rather than failing the pick, accept the least winding route if
            # it is not extreme (2.5x direct joint travel).
            best = min(winding, key=travel_ratio)
            if travel_ratio(best) <= 2.5:
                print(f'{label}: no simple path; using least winding '
                      f'({travel_ratio(best):.2f}x direct).', flush=True)
                options = [best]
        if not options:
            continue
        mover_phase = min(options, key=joint_travel)
        print(f'{label}: shortest of {len(options)} simple path(s) '
              f'({math.degrees(joint_travel(mover_phase)):.0f} deg joint travel).',
              flush=True)
        check_arrival_geometry(coord, mover_phase['end'], case_xy, rim_z_mm, arm)
        order = ARM_JOINTS[peer] + ARM_JOINTS[arm]
        fallback = (peer_phase, name)
        best_name, best_goal = choose_faster_yield(coord, state, arm, peer, mover_phase, order)
        if best_name and best_name != name:
            better = plan_phase(coord, state.copy(), peer, best_goal,
                                f'{peer.upper()} YIELD ({best_name})')
            if better is not None and simple_enough(better):
                print(f'YIELD: using {best_name} instead of {name}.', flush=True)
                peer_phase, name = better, best_name
            else:
                print(f'YIELD: {best_name} could not be planned simply; keeping {name}.', flush=True)
        mover_points = sample_arm(mover_phase, ARM_JOINTS[arm])
        try:
            peer_points = sample_arm(peer_phase, ARM_JOINTS[peer])
            overlap = first_safe_overlap(peer_points, mover_points,
                                         paired_validity(coord, state, order))
        except ValueError:
            if peer_phase is fallback[0]:
                raise
            print(f'YIELD: {name} failed the full check; back to {fallback[1]}.', flush=True)
            peer_phase, name = fallback
            peer_points = sample_arm(peer_phase, ARM_JOINTS[peer])
            overlap = first_safe_overlap(peer_points, mover_points,
                                         paired_validity(coord, state, order))
        simultaneous = len(peer_points)-1-overlap
        print(f'PAIRED PROGRESS: {peer} yield {overlap}/{len(peer_points)-1} steps '
              f'before {arm} starts; {simultaneous} {peer} steps can overlap.',
              flush=True)
        if simultaneous == 0 and not allow_staged:
            raise RuntimeError('No independently safe simultaneous portion; '
                               'use --allow-staged for the simple sequential route')
        phase = make_phase(coord, state, peer_phase, mover_phase, overlap,
                           peer_points, mover_points, order)
        coord.check_trajectory(phase['result'].trajectory.joint_trajectory,
                               state, group_name='both_arms', geometric_only=True)
        check_arrival_geometry(coord, phase['end'], case_xy, rim_z_mm, arm)
        return f'paired {name}', [phase]
    raise RuntimeError('No simple paired case route in the live MoveIt scene')


PREPLACE_CACHE = Path(__file__).resolve().parent / 'preplace_cache'
REPLY_WAIT_S = 1.5     # 12-23 user: a MoveIt reply missing this long is asked again


def named_goals(coord, state_name):
    """{side: {joint: rad}} for an SRDF group_state of the running MoveIt."""
    import xml.etree.ElementTree as ET
    from rcl_interfaces.srv import GetParameters
    client = coord.node.create_client(
        GetParameters, '/jetcobot_dual/move_group/get_parameters')
    if not client.wait_for_service(timeout_sec=6.0):
        raise RuntimeError('MoveIt semantic model unavailable')
    # 12-23 user: the first reply to a new client can be lost (11:08 run, move_group 'client
    # will not receive response'): ask once more after REPLY_WAIT_S, then 8 s as before.
    for wait_s in (REPLY_WAIT_S, 8.0):
        future = client.call_async(GetParameters.Request(names=['robot_description_semantic']))
        try:
            response = coord.wait(future, wait_s)
            break
        except RuntimeError as exc:
            if 'timed out' not in str(exc) or wait_s == 8.0:
                raise
            future.cancel()
            print('NAMED GOALS RETRY: MoveIt reply missing; asking again', flush=True)
    root = ET.fromstring(response.values[0].string_value)
    goals = {}
    for side in ('left', 'right'):
        rows = [row for row in root.findall('group_state')
                if row.get('name') == state_name and row.get('group') == f'arm_{side}']
        if len(rows) != 1:
            raise RuntimeError(f'MoveIt has no unique {side} {state_name} state '
                               '(rebuild jetcobot_dual_control and restart MoveIt)')
        goals[side] = {j.get('name'): float(j.get('value')) for j in rows[0].findall('joint')}
    return goals


def _preplace_entries(arm, held_type):
    base = PREPLACE_CACHE / f'{arm}_{held_type or "none"}'
    # Older single-entry layout (manifest.json directly in base) counts as one entry.
    return [d for d in sorted(base.glob('entry_*')) if (d / 'manifest.json').is_file()] + \
        ([base] if (base / 'manifest.json').is_file() else [])


def _load_preplace_cache(coord, start, arm, held_type, label):
    """Reuse a stored see_center -> pre_place path: drift + collision check only.

    One entry per peer pose (the peer may wait at see_center or in a yield pose);
    the closest entry within 3 deg of the current 12-joint start is used.
    """
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    best = None
    for folder in _preplace_entries(arm, held_type):
        try:
            row = json.loads((folder / 'manifest.json').read_text())
            drift = max(abs(math.degrees(start[n] - row['start'][n])) for n in ALL_JOINTS)
        except Exception:
            continue
        if best is None or drift < best[0]:
            best = (drift, folder, row)
    if best is None:
        return None
    drift, folder, row = best
    if drift > 3.0:
        print(f'{label}: no cached path for this peer pose (closest {drift:.1f} deg); planning.',
              flush=True)
        return None
    try:
        result = deserialize_message((folder / 'phase.cdr').read_bytes(), MotionPlanResponse)
        coord.check_trajectory(result.trajectory.joint_trajectory, start,
                               group_name='both_arms', geometric_only=True)
    except Exception as exc:  # stale or colliding cache -> replan
        print(f'{label}: cached path unusable ({exc}); replanning.', flush=True)
        return None
    end = start.copy()
    end.update(row['end'])
    print(f'{label}: reused cached path (collision-checked, start drift {drift:.1f} deg).',
          flush=True)
    return {'side': arm, 'goal': row['goal'], 'label': label, 'result': result,
            'start': start.copy(), 'end': end, 'reusable': True}


def _save_preplace_cache(phase, arm, held_type):
    from rclpy.serialization import serialize_message
    base = PREPLACE_CACHE / f'{arm}_{held_type or "none"}'
    entries = sorted(base.glob('entry_*'))
    for old in entries[:-4]:  # keep at most 5 peer poses
        for f in old.iterdir():
            f.unlink()
        old.rmdir()
    folder = base / f'entry_{int(time.time()*1000)}'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'phase.cdr').write_bytes(serialize_message(phase['result']))
    (folder / 'manifest.json').write_text(json.dumps({
        'start': {n: float(phase['start'][n]) for n in ALL_JOINTS},
        'end': {n: float(v) for n, v in phase['end'].items() if n in ALL_JOINTS},
        'goal': {n: float(v) for n, v in phase['goal'].items()}}, indent=2))


def preplace_route(coord, state, arm, held_type, use_cache=True, *, from_center=False,
                   cache_only=False):
    """Lift pose -> see_center -> pre_place with the peer held where it is.

    Single-arm joint goals only: no pose-goal RRT retries, no yield search, no
    paired progress grid. The see_center -> pre_place leg is cached and only
    collision-checked on later cycles. Returns phases, or None to fall back.
    """
    see_center = named_goals(coord, 'see_center')[arm]
    pre_place = named_goals(coord, 'pre_place')[arm]
    if not coord.valid(dict(state, **pre_place), group_name='both_arms'):
        print(f'PRE_PLACE: {arm} pre_place collides with the {other(arm)} arm where it is now.',
              flush=True)
        return None
    phases = []
    projected = state.copy()
    # Stage 2 entry starts at see_center (the pick already returned there).
    if not from_center and max(abs(math.degrees(state[n] - v)) for n, v in see_center.items()) > 3.0:
        label = f'{arm.upper()} LIFT->SEE_CENTER'
        phase = None
        for _ in range(3):
            phase = plan_phase(coord, projected, arm, see_center, label)
            if phase is None or simple_enough(phase):
                break
            phase = None
        if phase is None:
            return None
        phases.append(phase)
        projected = phase['end']
    label = f'{arm.upper()} SEE_CENTER->PRE_PLACE'
    phase = _load_preplace_cache(coord, projected, arm, held_type, label) if use_cache else None
    if phase is None and cache_only:
        return None    # 12-03: no usable stored path; the caller plans with the margin
    if phase is None:
        for _ in range(3):
            phase = plan_phase(coord, projected, arm, pre_place, label)
            if phase is None or simple_enough(phase):
                break
            phase = None
        if phase is None:
            return None
        phase['reusable'] = True
        # 12-19 user: store only a path that starts at see_center (same 3 deg as above). A U
        # resume from mid-path planned from there was stored as see_center -> pre_place and,
        # reversed for a B return, ended 86 deg off see_center (16:06 run).
        away = max(abs(math.degrees(projected[n] - v)) for n, v in see_center.items())
        if use_cache and away <= 3.0:
            _save_preplace_cache(phase, arm, held_type)
            print(f'{label}: path saved for reuse.', flush=True)
        elif use_cache:
            print(f'{label}: path not saved (starts {away:.1f} deg from see_center).',
                  flush=True)
    phases.append(phase)
    return phases


def preplace_descend(coord, case_xy, rim_z_mm, arm):
    """Straight descent from pre_place to the release (arrival) pose."""
    import place_steps
    place_steps.ARM = arm
    place_steps.ARM_JOINTS = tuple(f'{arm}_{i}_Joint' for i in range(1, 7))
    (x, y, z), _ = case_arrival_pose(case_xy, rim_z_mm, arm)
    place_steps.move_to(coord, (x, y, z), f'{arm.upper()} PRE_PLACE DESCENT',
                        tol_mm=5.0, max_moves=2, final_xy_mm=12.0, final_z_mm=10.0)


def preplace_return(coord, arm, forward, *, already_at_pre_place=False):
    """After release: rise to pre_place height, then the stored see_center -> pre_place
    path played backwards (collision-checked against the measured arms; no RRT)."""
    import copy
    import place_steps
    from builtin_interfaces.msg import Duration
    from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
    place_steps.ARM = arm
    place_steps.ARM_JOINTS = tuple(f'{arm}_{i}_Joint' for i in range(1, 7))
    pre_place = named_goals(coord, 'pre_place')[arm]
    see_center = named_goals(coord, 'see_center')[arm]
    state = coord.state()
    now = measured_tcp(coord, state, f'{arm}_TCP')
    target_state = state.copy()
    target_state.update(pre_place)
    target = measured_tcp(coord, target_state, f'{arm}_TCP')
    rise_mm = (target.position.z - now.position.z) * 1000.0
    if not already_at_pre_place and rise_mm > 2.0:
        place_steps.vertical_move(coord, min(rise_mm, 55.0), f'{arm.upper()} RISE TO PRE_PLACE')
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
    coord.check_trajectory(reverse, state, group_name='both_arms', geometric_only=True)
    end = state.copy()
    end.update(dict(zip(reverse.joint_names, reverse.points[-1].positions)))
    print(f'{arm.upper()} RETURN: stored pre_place path reversed (collision-checked, no planning).',
          flush=True)
    return [{'side': arm, 'goal': see_center, 'label': f'{arm.upper()} PRE_PLACE->SEE_CENTER',
             'result': result, 'start': start, 'end': end, 'reusable': True}]


def write_json_atomic(path, record):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(record))
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case-config', type=Path, default=CASE_CONFIG)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--arm', choices=('left', 'right'), default='right',
                        help='Arm that carries the object to the case (the other yields)')
    parser.add_argument('--from-pick', action='store_true',
                        help='Called by the pick UI after lift: start from the lifted pose '
                             '(not see_center) with the gripper already closed on the object')
    parser.add_argument('--held-object', choices=('chocobar', 'mentos_pair', 'mnms'),
                        help='Attach this object to right_TCP before planning (stand-alone test '
                             'without the camera pick; the pick UI attaches it automatically)')
    parser.add_argument('--place', action='store_true',
                        help='With --execute: after arrival descend, open slightly, lift, return to see_center')
    parser.add_argument('--below-rim-mm', type=float, default=-13.0,
                        help='Closed fingertips this far below the case rim at release; '
                             'negative = above. Default -13: object bottom ~10 mm above the rim '
                             '(drop release, user 2026-11-19)')
    parser.add_argument('--release-gap-mm', type=float, default=None,
                        help='Model finger gap when releasing (default object width + 5 mm, max 45)')
    parser.add_argument('--lift-mm', type=float, default=30.0)
    parser.add_argument('--descent-method', choices=('moveit', 'sdk'), default='moveit',
                        help='moveit: straight path via gate (default); sdk: Pi MoveL with grasp-pose compensation')
    parser.add_argument('--planning-extra-mm', type=float, default=15.0,
                        help='Extra gripper/camera padding used only while planning (execution keeps the launch value)')
    parser.add_argument('--allow-staged', action='store_true',
                        help='Allow the paired planner to choose no overlap if simultaneous motion is unsafe')
    parser.add_argument('--save-plan', type=Path,
                        help='Save a checked case-arrival plan for later execution; plan only')
    parser.add_argument('--use-plan', type=Path,
                        help='Recheck a saved arrival plan against the current scene before executing')
    parser.add_argument('--route', choices=('preplace', 'paired'), default='preplace',
                        help='preplace (2026-11-24): lift -> see_center -> pre_place -> vertical '
                             'descent, falls back to paired; paired: previous RRT + yield route')
    parser.add_argument('--no-preplace-cache', action='store_true',
                        help='Always replan see_center -> pre_place instead of reusing the stored path')
    parser.add_argument('--checkpoint', type=Path,
                        help='Record completed placement stages for the scheduler')
    parser.add_argument('--transport-stage', choices=('enter', 'return'))
    parser.add_argument('--grip-check', action='store_true',
                        help='12-10 fleet: check the gripper at pre_place (enter stage)')
    parser.add_argument('--go-file', type=Path,
                        help='12-03 prestart: connect first, then wait for this file '
                             '(the app writes it when this B stage is due)')
    args = parser.parse_args()

    def checkpoint(stage):
        if args.checkpoint is not None:
            write_json_atomic(args.checkpoint, {'stage': stage, 'arm': args.arm})
    if args.transport_stage and (not args.execute or not args.checkpoint):
        parser.error('--transport-stage requires --execute and --checkpoint')
    if args.place and not args.execute:
        parser.error('--place requires --execute')
    if args.save_plan and args.execute:
        parser.error('--save-plan is plan only')
    case_xy, rim_z_mm = case_center_and_rim(args.case_config)
    coord = DualArmCoordinator(URDF, velocity=.10, acceleration=.10,
                               plan_time=8.0, max_plans=4, planning_budget=40.0)
    try:
        state = coord.ready()
        require_coordinated_gate(coord)
        check_case_scene(coord, case_xy, args.case_config, allow_absent=True)
        if args.go_file is not None:
            # 12-03 user decision (가): started early by the app; the checkpoint, the held
            # object and the arms are read only after go (they change until then).
            from trial_scan_pose import wait_go
            mark('connect (prestarted)')
            wait_go(coord, args.go_file)
            mark('waiting for the go file')
            state = coord.state()
        arm = args.arm
        wait = lambda f, t: coord.wait(f, t)
        if args.transport_stage == 'return':
            from moveit_msgs.msg import MotionPlanResponse
            from rclpy.serialization import deserialize_message
            progress = json.loads(args.checkpoint.read_text())
            result = deserialize_message(args.checkpoint.with_suffix('.cdr').read_bytes(), MotionPlanResponse)
            phases = preplace_return(coord, arm, {'result': result}, already_at_pre_place=True)
            # The app plans the next arm's approach from this endpoint during the return.
            print('SEE_CENTER_RETURN_ENDPOINT ' + json.dumps({
                name: float(phases[-1]['end'][name]) for name in ALL_JOINTS
            }), flush=True)
            execute_phases(coord, phases)
            write_json_atomic(args.checkpoint, dict(progress, stage='returned'))
            return 0
        if not args.from_pick:
            from coordinated_see_center import see_center_goals
            reference = see_center_goals(coord)[arm]
            error = max(abs(math.degrees(state[name]-reference[name])) for name in reference)
            if error > 5.0:
                raise RuntimeError(f'{arm} arm must start at see_center; max error {error:.1f} deg')
        if args.held_object:
            held_object.apply(coord.node, wait, args.held_object, arm)
        own_held_type = held_object.held_type(coord.node, wait, arm)
        if not own_held_type:
            print(f'WARNING: no held object modeled on {arm}_TCP; planning without it.',
                  flush=True)
            if args.save_plan or args.use_plan:
                raise RuntimeError('Cached placement requires a modeled held object')
        if args.from_pick:
            start_pose = 'see_center' if args.transport_stage == 'enter' else 'the lifted pose'
            print(f'FROM PICK: {arm} gripper already closed on the object; '
                  f'starting from {start_pose}.', flush=True)
        elif args.execute:
            close_gripper(coord, arm)
            state = coord.state()
        else:
            print(f'PLAN ONLY assumes the {arm} gripper is closed for collision '
                  'checking; no gripper command sent.', flush=True)
        state[f'{arm}_gripper_controller'] = held_object.planning_grip_value(
            coord.node, wait, arm)
        mark('setup (gate/scene checks, gripper)')
        print('STATE PLACE PLANNING BEGIN', flush=True)
        phases = None
        strategy = None
        if args.use_plan:
            try:
                strategy, phases = load_checked_plan(
                    args.use_plan, coord, state, arm, own_held_type, case_xy, rim_z_mm)
                print(f'PREPLANNED CASE: {arm} {len(phases)} phase(s) rechecked '
                      'against current scene.', flush=True)
            except Exception as exc:
                print(f'PREPLANNED CASE unusable: {exc}; planning from measured state.',
                      flush=True)
                phases = None
        via_preplace = False
        if phases is None and args.route == 'preplace' and not args.save_plan:
            # 12-03 user decision (가): turning the planning margin on/off costs ~3.5 s
            # (MoveIt padding + held-object inflation, then restore) while the stored
            # see_center -> pre_place check itself takes 0.4 s. B enter (start = see_center):
            # try the stored path first under the execution padding (it was planned with the
            # margin for a peer pose within 3 deg; the gate checks it again before motion).
            # No usable stored path -> plan with the margin exactly as before.
            if args.transport_stage == 'enter' and not args.no_preplace_cache:
                phases = preplace_route(coord, state, arm, own_held_type, use_cache=True,
                                        from_center=True, cache_only=True)
                mark('stored pre_place path (execution padding)')
            if phases is None:
                mark('before planning margin')  # 12-03 timing log
                try:
                    with PlanningMargin(coord, args.planning_extra_mm/1000.0):
                        mark('planning margin on')
                        phases = preplace_route(coord, state, arm, own_held_type,
                                                use_cache=not args.no_preplace_cache,
                                                from_center=args.transport_stage == 'enter')
                        mark('pre_place route (cache or plan)')
                    mark('planning margin off')
                except RuntimeError as exc:
                    # 12-04 user decision (가), same as the B return: the start pose is inside
                    # the enlarged planning margin (10:57 right arm holding a chocobar at
                    # see_center) -> plan with the execution padding only. Both arms, any item.
                    if 'measured combined state collides' not in str(exc):
                        raise
                    print('PRE_PLACE: start pose is inside the enlarged planning margin; '
                          'replanning with execution padding only.', flush=True)
                    with PlanningMargin(coord, 0.0):
                        phases = preplace_route(coord, state, arm, own_held_type,
                                                use_cache=not args.no_preplace_cache,
                                                from_center=args.transport_stage == 'enter')
                    mark('pre_place route (execution padding only)')
            if phases is None:
                if args.transport_stage == 'enter':
                    raise RuntimeError('No checked stage 2 route from see_center to pre_place')
                print('PRE_PLACE route unavailable; falling back to the paired case route.',
                      flush=True)
            else:
                strategy, via_preplace = 'held at its pose (pre_place route)', True
                preplace_forward = phases[-1]
        if phases is None:
            with PlanningMargin(coord, args.planning_extra_mm/1000.0):
                strategy, phases = checked_goal(coord, state, case_xy, rim_z_mm,
                                                allow_staged=args.allow_staged, arm=arm)
        print('STATE PLACE PLANNING END', flush=True)
        mark('plan case arrival (RRT + paired checks)')
        if args.save_plan:
            save_checked_plan(args.save_plan, arm, own_held_type, case_xy,
                              rim_z_mm, strategy, phases)
            print(f'PREPLANNED CASE SAVED: {args.save_plan}', flush=True)
        print(f'COORDINATED CASE PLAN: {arm} carries, {other(arm)}={strategy}; '
              + ' -> '.join(phase['label'] for phase in phases), flush=True)
        print('Both arms have one paired path. The gate independently checks '
              'its Pi endpoint/drag sections before sending any arm command.',
              flush=True)
        held = held_object.attached_messages(coord.node, lambda f, t: coord.wait(f, t))
        for phase in phases:  # show the held object on the RViz path preview
            phase['result'].trajectory_start.attached_collision_objects = held
        coord.display({'phases': [dict(side=phase['side'], result=phase['result'],
                                       start=phase['start'], route='coordinated')
                                  for phase in phases]})
        if not args.execute:
            print('COORDINATED PLAN ONLY COMPLETE; no arm or gripper command sent.', flush=True)
            return 0
        if args.transport_stage == 'enter':
            # 12-02 (pick_mult): the app plans the other arm's pick from this endpoint while
            # this arm moves to pre_place. Apps that do not read it ignore the line.
            print('PRE_PLACE_ENDPOINT ' + json.dumps({
                name: float(phases[-1]['end'][name]) for name in ALL_JOINTS
            }), flush=True)
        execute_phases(coord, phases)
        if args.transport_stage == 'enter':
            from rclpy.serialization import serialize_message
            args.checkpoint.with_suffix('.cdr').write_bytes(serialize_message(preplace_forward['result']))
            checkpoint('at_pre_place')
            if args.grip_check:
                # 12-10 (fleet only): dropped while carrying? (grip_check.py). The checkpoint
                # above stays, so the app's B return runs as after a placement.
                import grip_check
                spin = lambda t: coord.ros.spin_once(coord.node, timeout_sec=t)  # noqa: E731
                if grip_check.grip_state(coord.node, arm, spin, 'at pre_place') == 'empty':
                    grip_check.release(coord.node, arm, spin, coord.wait)
                    print('CARRY DROPPED before pre_place.', flush=True)
                    return grip_check.GRIP_DROPPED_EXIT
            return 0
        if via_preplace:
            preplace_descend(coord, case_xy, rim_z_mm, arm)
        mark('execute case arrival (gate preflight + motion)')
        print(f'COORDINATED ARRIVAL COMPLETE; {arm} gripper remains closed.', flush=True)
        if args.place:
            import place_steps
            from coordinated_see_center import see_center_goals, choose_return
            place_steps.place(coord, case_xy, rim_z_mm, below_rim_mm=args.below_rim_mm,
                              release_gap_mm=args.release_gap_mm, up_mm=args.lift_mm,
                              descent_method=args.descent_method, arm=arm, checkpoint=checkpoint)
            mark('place (center, lower, release, lift)')
            state = coord.state()
            goals = see_center_goals(coord)
            print('STATE PLACE PLANNING BEGIN', flush=True)
            phases = None
            if via_preplace:
                try:
                    phases = preplace_return(coord, arm, preplace_forward)
                    strategy = f'{arm} only (reversed pre_place path)'
                except Exception as exc:
                    print(f'RETURN via pre_place unavailable ({exc}); planning a return.', flush=True)
                    phases = None
            if phases is None:
                state = coord.state()
                try:
                    with PlanningMargin(coord, args.planning_extra_mm/1000.0):
                        strategy, phases = choose_return(coord, state, goals, arm)
                except RuntimeError as exc:
                    if 'measured combined state collides' not in str(exc):
                        raise
                    print('RETURN: start pose is inside the enlarged planning margin; '
                          'replanning with execution padding only.', flush=True)
                    with PlanningMargin(coord, 0.0):
                        strategy, phases = choose_return(coord, state, goals, arm)
            print('STATE PLACE PLANNING END', flush=True)
            mark('plan return to see_center')
            print(f'RETURN PLAN: {strategy}', flush=True)
            print('SEE_CENTER_RETURN_ENDPOINT ' + json.dumps({
                name: float(phases[-1]['end'][name]) for name in ALL_JOINTS
            }), flush=True)
            execute_phases(coord, phases)
            checkpoint('returned')
            mark('execute return to see_center')
            print('PLACE AND RETURN COMPLETE.', flush=True)
        return 0
    finally:
        coord.close()


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print('INTERRUPTED; inspect both robots before retrying.', flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f'ERROR {type(exc).__name__}: {exc}', flush=True)
        raise SystemExit(1)
