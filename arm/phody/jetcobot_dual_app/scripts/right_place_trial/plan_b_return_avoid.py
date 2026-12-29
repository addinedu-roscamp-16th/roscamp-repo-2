#!/usr/bin/env python3
"""12-16 user: plan the B return (X: pre_place -> see_center) that keeps out of the other
arm's B enter (Y: see_center -> pre_place, its shortest stored path for the held object),
so both may start together: Y goes the easy way, X goes around (only if it has to).

For X in (left, right), Y = the other arm, each held object of Y:
  1. Y's path: the shortest stored see_center -> pre_place path for that object (the one a
     B enter picks), 21 samples by joint travel.
  2. k_stop: first Y sample that collides with X still at pre_place (the two pre_places are
     next to each other). Y may run up to sample k_stop - 1 at once; the rest waits for X.
  3. Y's swept space up to k_stop - 1 as spheres around its links (MoveIt FK) is added to
     the scene; samples whose spheres touch X at pre_place / see_center or Y at see_center
     are left out. X's return is planned around it (PLAN_ATTEMPTS RRT plans, planning margin).
  4. Every candidate (the new plans + X's stored paths reversed) is checked exactly with the
     two arms (planning margin, Y holding its object, no spheres):
       every Y sample before k_stop x every X sample (no speed assumption), and
       Y from k_stop - 1 on x X from sample m on: m = smallest index that is clear.
     The shortest passing candidate is saved.
Result: preplace_cache/b_avoid/<X>_return_with_<Y>_<held>/{phase.cdr, manifest.json}
(phase.cdr: X's path pre_place -> see_center; manifest: Y path, k_stop, m, travel).
A combination already saved is skipped (rerun after Ctrl-C continues).

Plan only: no arm goal is sent. PC system up, pick app OFF, both grippers empty in MoveIt.
  python3 plan_b_return_avoid.py
"""
import copy
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_case_dual as d  # noqa: E402
from check_b_pairs import Checker, entries  # noqa: E402

crc = d.crc
OUT = crc.PREPLACE_CACHE / 'b_avoid'
Y_STEPS = 20            # Y samples: 0, 5, ... 100 %
X_STEPS = 40            # X samples on a candidate return
PLAN_ATTEMPTS = 6
MARGIN_M = 0.015        # same planning margin as every B enter planning
SWEEP_ID = 'b_return_sweep'
# Sphere radius (m) per link of the entering arm; midpoints of the chain get the smaller
# of the two ends. Rough link sizes of the JetCobot; the exact check in step 4 decides.
# 12-16 first run: with links 1-3 every sample touched the entering arm's own base (it is
# always there), so all samples were left out and nothing was planned. Only the links that
# sweep through the space between the arms: 4 .. TCP.
SWEEP_LINKS = {'4_Link': .04, '5_Link': .04, '6_Link': .04, 'jetcocam': .04,
               'gripper_base': .045, 'TCP': .05}
CHAIN = ('4_Link', '5_Link', '6_Link', 'gripper_base', 'TCP')


def travel_deg(path, names):
    return sum(max(abs(math.degrees(b[n] - a[n])) for n in names)
               for a, b in zip(path, path[1:]))


def trajectory_path(trajectory, names):
    index = [trajectory.joint_names.index(n) for n in names]
    return [{n: float(p.positions[i]) for n, i in zip(names, index)} for p in trajectory.points]


def reversed_response(response):
    """MotionPlanResponse with the joint trajectory reversed (times mirrored)."""
    from builtin_interfaces.msg import Duration
    from trajectory_msgs.msg import JointTrajectoryPoint
    out = copy.deepcopy(response)
    source = response.trajectory.joint_trajectory
    last = source.points[-1].time_from_start
    total = last.sec + last.nanosec / 1e9
    points = []
    for point in reversed(source.points):
        t = total - (point.time_from_start.sec + point.time_from_start.nanosec / 1e9)
        points.append(JointTrajectoryPoint(positions=list(point.positions),
                                           time_from_start=Duration(sec=int(t),
                                                                    nanosec=int((t % 1) * 1e9))))
    out.trajectory.joint_trajectory.points = points
    return out


class Scene:
    def __init__(self, coord):
        import held_object
        from moveit_msgs.srv import ApplyPlanningScene, GetPositionFK
        self.coord = coord
        self.apply_client = held_object.cached_client(coord.node, ApplyPlanningScene,
                                                      '/jetcobot_dual/apply_planning_scene')
        self.fk_client = held_object.cached_client(coord.node, GetPositionFK,
                                                   '/jetcobot_dual/compute_fk')
        self.present = False
        self.acm = None          # the scene's own ACM while ours is applied
        self.allowed = None      # (arm, extra ids) re-applied after every sweep change

    def _scene_acm(self):
        from moveit_msgs.msg import PlanningSceneComponents
        from moveit_msgs.srv import GetPlanningScene
        import held_object
        client = held_object.cached_client(self.coord.node, GetPlanningScene,
                                           '/jetcobot_dual/get_planning_scene')
        request = GetPlanningScene.Request()
        request.components.components = PlanningSceneComponents.ALLOWED_COLLISION_MATRIX
        return self.coord.wait(client.call_async(request), 8.0,
                               stoppable=False).scene.allowed_collision_matrix

    def _send_acm(self, acm):
        from moveit_msgs.msg import PlanningScene
        from moveit_msgs.srv import ApplyPlanningScene
        request = ApplyPlanningScene.Request()
        request.scene = PlanningScene()
        request.scene.is_diff = True
        request.scene.robot_state.is_diff = True
        request.scene.allowed_collision_matrix = acm
        if not self.coord.wait(self.apply_client.call_async(request), 8.0,
                               stoppable=False).success:
            raise RuntimeError('MoveIt rejected the collision matrix change')

    def allow_own(self, arm, extra_ids=()):
        """12-16 diag: the entering arm standing at see_center touched its own swept spheres
        (links 3-5), so every sample was left out. The sweep may touch that arm (and its
        held object): the scene's ACM plus one entry; restore() puts the scene's own back
        (MoveIt replaces the whole matrix)."""
        import copy as _copy
        from moveit_msgs.msg import AllowedCollisionEntry
        if self.acm is None:
            self.acm = self._scene_acm()
        orig = self.acm
        names = list(orig.entry_names)
        extras = [x for x in extra_ids if x not in names]
        full = names + extras + [SWEEP_ID]
        ok = {n for n in names if n.startswith(f'{arm}_')} | set(extra_ids)
        rows = []
        for i, name in enumerate(full):
            if i < len(names):
                enabled = list(orig.entry_values[i].enabled) + [False] * len(extras)
            elif name != SWEEP_ID:
                enabled = [False] * (len(full) - 1)
            else:
                enabled = [n in ok for n in full[:-1]]
            rows.append(AllowedCollisionEntry(enabled=enabled + [name in ok or name == SWEEP_ID]))
        acm = _copy.deepcopy(orig)
        acm.entry_names = full
        acm.entry_values = rows
        self.allowed = (arm, tuple(extra_ids))
        self._send_acm(acm)

    def restore(self):
        self.allowed = None
        if self.acm is not None:
            self._send_acm(self.acm)
            self.acm = None

    def fk(self, state, links):
        from moveit_msgs.srv import GetPositionFK
        request = GetPositionFK.Request()
        request.header.frame_id = 'right_base_link'
        request.fk_link_names = list(links)
        request.robot_state = self.coord.robot_state(state)
        reply = self.coord.wait(self.fk_client.call_async(request), 8.0)
        if reply.error_code.val != 1:
            raise RuntimeError('MoveIt FK failed')
        return {link: (p.pose.position.x, p.pose.position.y, p.pose.position.z)
                for link, p in zip(links, reply.pose_stamped)}

    def spheres(self, arm, state):
        links = [f'{arm}_{k}' for k in SWEEP_LINKS]
        at = self.fk(state, links)
        out = [(at[f'{arm}_{k}'], r) for k, r in SWEEP_LINKS.items()]
        for a, b in zip(CHAIN, CHAIN[1:]):
            pa, pb = at[f'{arm}_{a}'], at[f'{arm}_{b}']
            out.append((tuple((x + y) / 2 for x, y in zip(pa, pb)),
                        min(SWEEP_LINKS[a], SWEEP_LINKS[b])))
        return out

    def _send(self, obj):
        from moveit_msgs.msg import PlanningScene
        from moveit_msgs.srv import ApplyPlanningScene
        request = ApplyPlanningScene.Request()
        request.scene = PlanningScene()
        request.scene.is_diff = True
        request.scene.robot_state.is_diff = True
        request.scene.world.collision_objects = [obj]
        if not self.coord.wait(self.apply_client.call_async(request), 8.0,
                               stoppable=False).success:
            raise RuntimeError('MoveIt rejected the sweep object change')

    def set(self, spheres):
        from geometry_msgs.msg import Pose
        from moveit_msgs.msg import CollisionObject
        from shape_msgs.msg import SolidPrimitive
        obj = CollisionObject()
        obj.id = SWEEP_ID
        obj.header.frame_id = 'right_base_link'
        obj.operation = CollisionObject.ADD
        for (x, y, z), radius in spheres:
            obj.primitives.append(SolidPrimitive(type=SolidPrimitive.SPHERE,
                                                 dimensions=[float(radius)]))
            pose = Pose()
            pose.position.x, pose.position.y, pose.position.z = float(x), float(y), float(z)
            pose.orientation.w = 1.0
            obj.primitive_poses.append(pose)
        self._send(obj)
        self.present = True
        if self.allowed is not None:
            # 12-16 run 3: MoveIt drops an object's ACM entry when the object is removed
            # (every plan saw the entering arm touch the sweep again): apply it once more.
            self.allow_own(*self.allowed)

    def clear(self):
        from moveit_msgs.msg import CollisionObject
        if not self.present:
            return
        obj = CollisionObject()
        obj.id = SWEEP_ID
        obj.header.frame_id = 'right_base_link'
        obj.operation = CollisionObject.REMOVE
        self._send(obj)
        self.present = False


def check_candidate(check, base, y_samples, k_stop, x_samples):
    """m (X sample index) or None. All Y samples before k_stop x all X samples clear, and
    Y from k_stop - 1 on x X from m on clear."""
    def clear(y, x):
        state = dict(base)
        state.update(y)
        state.update(x)
        return check.valid(state)
    for y in y_samples[:k_stop]:
        for x in x_samples:
            if not clear(y, x):
                return None
    if k_stop > Y_STEPS:
        return 0
    tail = y_samples[k_stop - 1:]
    m = len(x_samples) - 1
    while m >= 0 and all(clear(y, x_samples[m]) for y in tail):
        m -= 1
    m += 1                       # X samples m.. (a contiguous end part) are clear of the tail
    return None if m >= len(x_samples) else m


def plan_one(coord, scene, check, x_arm, y_arm, held, y_key, y_path, measured, grip):
    import held_object  # noqa: F401
    x_names, y_names = d.lc.arm_joints(x_arm), d.lc.arm_joints(y_arm)
    pre_place = crc.named_goals(coord, 'pre_place')[x_arm]
    see_center = crc.named_goals(coord, 'see_center')[x_arm]
    y_samples = [d.at_progress(y_path, y_names, k / Y_STEPS) for k in range(Y_STEPS + 1)]
    base = dict(measured)
    base[f'{y_arm}_gripper_controller'] = grip
    label = f'{x_arm.upper()} RETURN AVOIDING {y_arm.upper()} {held}'
    started = time.monotonic()

    def state_with(y, x):
        state = dict(base)
        state.update(y)
        state.update(x)
        return state
    k_stop = next((i for i, y in enumerate(y_samples) if not check.valid(state_with(y, pre_place))),
                  Y_STEPS + 1)
    print(f'{label}: {y_arm} path {y_key} ({travel_deg(y_path, y_names):.0f} deg); '
          f'it may go up to {min(k_stop - 1, Y_STEPS) * 100 // Y_STEPS} % with {x_arm} '
          'still at pre_place.', flush=True)
    if k_stop == 0:
        print(f'{label}: {y_arm} at see_center collides with {x_arm} at pre_place; skipped.',
              flush=True)
        return None
    candidates = []
    start_state = state_with(y_samples[0], pre_place)
    # Step 3: plan around Y's swept space.
    import held_object
    scene.allow_own(y_arm, [held_object.held_id(y_arm)])
    kept = []
    for i in range(1, k_stop):
        spheres = scene.spheres(y_arm, state_with(y_samples[i], pre_place))
        scene.set(spheres)
        if (check.valid(start_state) and check.valid(state_with(y_samples[0], see_center))):
            kept.append((i, spheres))
    scene.clear()
    print(f'{label}: sweep of {len(kept)}/{max(k_stop - 1, 0)} {y_arm} samples as obstacles '
          f'(left out: touching the end poses).', flush=True)
    if kept:
        scene.set([s for _, spheres in kept for s in spheres])
        try:
            for attempt in range(1, PLAN_ATTEMPTS + 1):
                try:
                    phase = crc.plan_phase(coord, start_state, x_arm, see_center,
                                           f'{label} plan {attempt}/{PLAN_ATTEMPTS}')
                except RuntimeError as exc:
                    print(f'{label}: plan {attempt} failed: {exc}', flush=True)
                    phase = None
                if phase is not None:
                    candidates.append(('planned', phase['result']))
        finally:
            scene.clear()
    scene.restore()
    # Step 4 candidates: X's stored paths reversed.
    from rclpy.serialization import deserialize_message
    from moveit_msgs.msg import MotionPlanResponse
    for key, _, _ in entries(x_arm):
        response = deserialize_message((crc.PREPLACE_CACHE / key / 'phase.cdr').read_bytes(),
                                       MotionPlanResponse)
        candidates.append((f'stored {key}', reversed_response(response)))
    ranked = []
    for source, response in candidates:
        path = trajectory_path(response.trajectory.joint_trajectory, x_names)
        if max(abs(math.degrees(path[0][n] - pre_place[n])) for n in x_names) <= d.RESUME_MAX_DEG:
            ranked.append((travel_deg(path, x_names), source, response, path))
    best = None
    for travel, source, response, path in sorted(ranked, key=lambda r: r[0]):  # shortest first
        x_samples = [d.at_progress(path, x_names, k / X_STEPS) for k in range(X_STEPS + 1)]
        m = check_candidate(check, base, y_samples, k_stop, x_samples)
        if m is not None:
            best = (travel, source, response, m)
            break
    if best is None:
        print(f'{label}: no clear return ({len(candidates)} candidates, '
              f'{time.monotonic() - started:.0f} s).', flush=True)
        return None
    travel, source, response, m = best
    print(f'{label}: {source}, {travel:.0f} deg; {y_arm} waits at '
          f'{min(k_stop - 1, Y_STEPS) * 100 // Y_STEPS} % until {x_arm} is past '
          f'{m * 100 // X_STEPS} % of this return ({len(candidates)} candidates, '
          f'{time.monotonic() - started:.0f} s).', flush=True)
    return {'source': source, 'response': response, 'x_travel_deg': round(travel, 1),
            'y_entry': y_key, 'y_travel_deg': round(travel_deg(y_path, y_names), 1),
            'y_go_until': min(k_stop - 1, Y_STEPS) / Y_STEPS, 'x_past': m / X_STEPS}


def main():
    import held_object
    from rclpy.serialization import serialize_message
    coord = crc.DualArmCoordinator(crc.URDF, velocity=.10, acceleration=.10,
                                   plan_time=8.0, max_plans=4, planning_budget=40.0)
    wait = lambda f, t: coord.wait(f, t)
    measured = coord.ready()
    for arm in ('left', 'right'):
        if held_object.held_type(coord.node, wait, arm):
            raise RuntimeError(f'{arm} arm has a held object in MoveIt; empty both first')
    check = Checker(coord)
    scene = Scene(coord)
    started = time.monotonic()
    done = {'saved': 0, 'none': 0, 'skipped': 0}
    held_now = None
    try:
        with crc.PlanningMargin(coord, MARGIN_M):
            for x_arm in ('left', 'right'):
                y_arm = crc.other(x_arm)
                y_rows = entries(y_arm)
                for held in sorted({h for _, h, _ in y_rows}):
                    folder = OUT / f'{x_arm}_return_with_{y_arm}_{held}'
                    if (folder / 'manifest.json').is_file():
                        done['skipped'] += 1
                        continue
                    y_names = d.lc.arm_joints(y_arm)
                    best_y = None
                    for key, h, _ in y_rows:
                        if h != held:
                            continue
                        path = d.stored_path(crc.PREPLACE_CACHE / key, y_names)
                        if path and (best_y is None or travel_deg(path, y_names) < best_y[0]):
                            best_y = (travel_deg(path, y_names), key, path)
                    if best_y is None:
                        continue
                    if held_now:
                        held_object.apply(coord.node, wait, arm=held_now, remove=True)
                    held_object.apply(coord.node, wait, held, y_arm)
                    held_now = y_arm
                    grip = held_object.planning_grip_value(coord.node, wait, y_arm)
                    result = plan_one(coord, scene, check, x_arm, y_arm, held, best_y[1],
                                      best_y[2], measured, grip)
                    if result is None:
                        done['none'] += 1
                        continue
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / 'phase.cdr').write_bytes(serialize_message(result.pop('response')))
                    (folder / 'manifest.json').write_text(json.dumps(result, indent=1))
                    done['saved'] += 1
    finally:
        coord.stop = False      # Ctrl-C must not leave the sweep or the held object behind
        try:
            scene.clear()
            scene.restore()
        finally:
            if held_now:
                held_object.apply(coord.node, wait, arm=held_now, remove=True)
        print(f'DONE in {time.monotonic() - started:.0f} s: {done}; {check.calls} checks, '
              f'{check.resent} resent; {OUT}', flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print('INTERRUPTED; rerun to continue (saved combinations are kept).', flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f'ERROR {type(exc).__name__}: {exc}', flush=True)
        raise SystemExit(1)
