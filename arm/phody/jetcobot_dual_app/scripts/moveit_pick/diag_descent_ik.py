#!/usr/bin/env python3
"""12-16 diagnosis (user "진단 스크립트 짜줘"): why the G descent IK found no solution.

From a run folder: the arm joints where the descent started (align_complete.json, else
approach_complete.json). FK gives the TCP pose there; the descent target is the same pose
with TCP Z = --z-mm (the log line "G calibrated TCP Z target"). IK is asked for the same
9 orientations as the app (exact, 2.5 / 5 deg about world +-x / +-y), each twice:
collisions ON (as the app) and OFF. The other arm is at see_center (as in A).
Printed per try: solution joints (deg) and the joint closest to its limit, or the code.
Plan only, no arm goal is sent. PC system up (MoveIt); the app may be off.

  python3 diag_descent_ik.py <run folder> --z-mm 36
"""
import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def tilted(quat, tilt, ax, ay):
    x, y, z, w = quat
    half = math.radians(tilt) / 2.0
    s, c = math.sin(half), math.cos(half)
    rx, ry, rz, rw = ax * s, ay * s, 0.0, c
    return (rw*x + rx*w + ry*z - rz*y, rw*y - rx*z + ry*w + rz*x,
            rw*z + rx*y - ry*x + rz*w, rw*w - rx*x - ry*y - rz*z)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('run', type=Path)
    parser.add_argument('--z-mm', type=float, required=True)
    args = parser.parse_args()
    import rclpy
    from rclpy.node import Node
    from builtin_interfaces.msg import Duration
    from moveit_msgs.srv import GetPositionFK, GetPositionIK
    from jetcobot_dual_control.model import LEFT_LIMITS_DEG, LIMITS_DEG

    source = args.run / 'align_complete.json'
    if not source.exists():
        source = args.run / 'approach_complete.json'
    data = json.loads(source.read_text())
    arm = data['arm']
    other = 'left' if arm == 'right' else 'right'
    joints = data['endpoint_rad']
    see = {'left': (-103.53, 54.31, -72.86, -44.12, -10.37, -11.07),
           'right': (70.75, 47.54, -69.16, -49.57, -5.62, -2.54)}   # reach_check.SEE_DEG
    state = dict(joints)
    state.update({f'{other}_{i}_Joint': math.radians(v) for i, v in enumerate(see[other], 1)})
    limits = LEFT_LIMITS_DEG if arm == 'left' else LIMITS_DEG
    print(f'{arm} start ({source.name}) deg: '
          f'{[round(math.degrees(joints[f"{arm}_{i}_Joint"]), 1) for i in range(1, 7)]}')
    print(f'{arm} limits deg: {limits}')

    rclpy.init()
    node = Node('diag_descent_ik')

    def call(srv, name, request):
        client = node.create_client(srv, name)
        if not client.wait_for_service(timeout_sec=5.0):
            raise RuntimeError(f'{name} unavailable')
        future = client.call_async(request)
        rclpy.spin_until_future_complete(node, future, timeout_sec=10.0)
        if not future.done():
            raise RuntimeError(f'{name}: no reply')
        return future.result()

    fk = GetPositionFK.Request()
    fk.header.frame_id = 'right_base_link'
    fk.fk_link_names = [f'{arm}_TCP']
    fk.robot_state.joint_state.name = list(state)
    fk.robot_state.joint_state.position = [float(v) for v in state.values()]
    pose = call(GetPositionFK, '/jetcobot_dual/compute_fk', fk).pose_stamped[0].pose
    quat = (pose.orientation.x, pose.orientation.y, pose.orientation.z, pose.orientation.w)
    target = (pose.position.x, pose.position.y, args.z_mm / 1000.0)
    print(f'TCP at start [m]: {[round(pose.position.x, 4), round(pose.position.y, 4), round(pose.position.z, 4)]}'
          f' -> target Z {args.z_mm:.1f} mm')

    candidates = [('exact', quat)]
    for tilt in (2.5, 5.0):
        for name, (ax, ay) in (('+x', (1, 0)), ('-x', (-1, 0)), ('+y', (0, 1)), ('-y', (0, -1))):
            candidates.append((f'{tilt:g} deg about world {name}', tilted(quat, tilt, ax, ay)))
    for collisions in (True, False):
        print(f'--- collisions {"ON (as the app)" if collisions else "OFF"}')
        for label, q in candidates:
            request = GetPositionIK.Request()
            ik = request.ik_request
            ik.group_name = f'arm_{arm}'
            ik.ik_link_name = f'{arm}_TCP'
            ik.avoid_collisions = collisions
            ik.timeout = Duration(sec=1)
            ik.robot_state.joint_state.name = list(state)
            ik.robot_state.joint_state.position = [float(v) for v in state.values()]
            ik.pose_stamped.header.frame_id = 'right_base_link'
            p = ik.pose_stamped.pose
            p.position.x, p.position.y, p.position.z = map(float, target)
            p.orientation.x, p.orientation.y, p.orientation.z, p.orientation.w = map(float, q)
            reply = call(GetPositionIK, '/jetcobot_dual/compute_ik', request)
            if reply.error_code.val != 1:
                print(f'  {label}: no solution (code {reply.error_code.val})')
                continue
            sol = dict(zip(reply.solution.joint_state.name, reply.solution.joint_state.position))
            deg = [math.degrees(sol[f'{arm}_{i}_Joint']) for i in range(1, 7)]
            room = min(((min(v - lo, hi - v), f'J{i + 1}')
                        for i, (v, (lo, hi)) in enumerate(zip(deg, limits))))
            print(f'  {label}: {[round(v, 1) for v in deg]}; closest {room[1]} '
                  f'{room[0]:.1f} deg from its limit')
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
