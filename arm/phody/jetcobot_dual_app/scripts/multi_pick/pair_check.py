"""Two-arm simultaneous A: pair check (2026-12-05, step 1 of docs/설계안_A_동시.md 3절 / 7절).

For a (left-zone bar -> left arm, right-zone bar -> right arm) pair:
  - IK per arm with MoveIt /jetcobot_dual/compute_ik, the same request as the approach joint
    goal (moveit_pick/joint_goal.py pose_joint_goal): TCP above the bar (+above_mm) and at the
    grasp height (move_right_sam_yaw.grasp_tcp_target_z_m), closing-axis yaw and yaw + 180
    (dual_arm_coordinator_real.approach_goals). Seed: both arms at see_center.
  - Collision check of the four combinations (L approach / grasp x R approach / grasp) with
    /jetcobot_dual/check_state_validity, group both_arms. Padding: the planning scene's
    (no extra number here).
No robot motion. One ROS node in its own context inside the app process (like fleet_link),
so no new process has to discover the services.
"""
import math
import time

from reach_check import SEE_DEG
from move_right_sam_yaw import closing_axis_to_tcp_orientation, grasp_tcp_target_z_m

IK_SERVICE = '/jetcobot_dual/compute_ik'
VALIDITY_SERVICE = '/jetcobot_dual/check_state_validity'
NAMES = {side: [f'{side}_{i}_Joint' for i in range(1, 7)] for side in ('left', 'right')}


def _see_center():
    return {name: math.radians(deg) for side in ('left', 'right')
            for name, deg in zip(NAMES[side], SEE_DEG[side])}


class PairChecker:
    def __init__(self, above_mm, closing_axis, yaw_offset_deg):
        self.above_mm = float(above_mm)
        self.closing_axis = closing_axis
        self.yaw_offset_deg = float(yaw_offset_deg)
        self._node = None
        self._ik_cache = {}

    # ------------------------------------------------------------------ ROS
    def _start(self):
        if self._node is not None:
            return
        import rclpy
        from rclpy.executors import SingleThreadedExecutor
        from moveit_msgs.srv import GetPositionIK, GetStateValidity
        self._context = rclpy.Context()
        rclpy.init(context=self._context)
        self._node = rclpy.create_node('dual_a_pair_check', context=self._context)
        self._executor = SingleThreadedExecutor(context=self._context)
        self._executor.add_node(self._node)
        self._ik = self._node.create_client(GetPositionIK, IK_SERVICE)
        self._validity = self._node.create_client(GetStateValidity, VALIDITY_SERVICE)
        for client, name in ((self._ik, IK_SERVICE), (self._validity, VALIDITY_SERVICE)):
            if not client.wait_for_service(timeout_sec=5.0):
                raise RuntimeError(f'{name} unavailable')

    def _call(self, client, request):
        future = client.call_async(request)
        self._executor.spin_until_future_complete(future, timeout_sec=5.0)
        if not future.done() or future.result() is None:
            raise RuntimeError(f'{client.srv_name} timed out')
        return future.result()

    def close(self):
        if self._node is not None:
            import rclpy
            self._executor.shutdown()
            self._node.destroy_node()
            rclpy.shutdown(context=self._context)
            self._node = None

    def warm(self):
        """12-07 user (가): connect and send one IK + one validity request while the app
        is idle. 20:18 the first request of the new node lost its reply (move_group: 'failed
        to send response ... client will not receive response'), the pair check was skipped
        and the queue went one arm at a time. Replies here are not used."""
        started = time.monotonic()
        self._start()
        seed = _see_center()
        self._solve('left', (-0.15, 0.15, 0.10), (1.0, 0.0, 0.0, 0.0), seed)
        self._valid(seed)
        return time.monotonic() - started

    # ------------------------------------------------------------------ IK
    def _solve(self, side, position_m, quaternion, seed):
        from builtin_interfaces.msg import Duration
        from moveit_msgs.srv import GetPositionIK
        request = GetPositionIK.Request()
        ik = request.ik_request
        ik.group_name = f'arm_{side}'
        ik.ik_link_name = f'{side}_TCP'
        ik.avoid_collisions = True
        ik.timeout = Duration(sec=1)
        ik.robot_state.is_diff = True
        ik.robot_state.joint_state.name = list(seed)
        ik.robot_state.joint_state.position = [float(q) for q in seed.values()]
        ik.pose_stamped.header.frame_id = 'right_base_link'
        pose = ik.pose_stamped.pose
        pose.position.x, pose.position.y, pose.position.z = map(float, position_m)
        (pose.orientation.x, pose.orientation.y, pose.orientation.z,
         pose.orientation.w) = map(float, quaternion)
        reply = self._call(self._ik, request)
        if reply.error_code.val != 1:
            return None
        solution = dict(zip(reply.solution.joint_state.name, reply.solution.joint_state.position))
        if any(n not in solution for n in NAMES[side]):
            return None
        return {n: solution[n] for n in NAMES[side]}

    def poses(self, side, obj, object_type):
        """[(approach joints, grasp joints)] for yaw and yaw + 180 (only the flips with both)."""
        key = (side, obj['id'])
        if key in self._ik_cache:
            return self._ik_cache[key]
        x, y, z = (v / 1000.0 for v in obj['center_xyz_mm'])
        yaw = float((obj.get('yaw_by_side') or {}).get(side, {}).get(
            'closing_axis_yaw_deg', obj['closing_axis_yaw_deg']))
        found = []
        # 12-10: mnms (tetrahedron) has three grip directions, 60 deg apart (approach tries all).
        flips = ((0.0, 60.0, 120.0, 180.0, 240.0, 300.0) if obj.get('class_name') == 'mnms'
                 else (0.0, 180.0))
        for flip in flips:
            quaternion, _ = closing_axis_to_tcp_orientation(yaw + flip, self.closing_axis,
                                                            self.yaw_offset_deg)
            seed = _see_center()
            approach = self._solve(side, (x, y, z + self.above_mm / 1000.0), quaternion, seed)
            if approach is None:
                continue
            seed.update(approach)
            grasp = self._solve(side, (x, y, grasp_tcp_target_z_m(side, object_type)),
                                quaternion, seed)
            if grasp is not None:
                found.append((approach, grasp))
        self._ik_cache[key] = found
        return found

    # ------------------------------------------------------------------ pair
    def _valid(self, values):
        from moveit_msgs.srv import GetStateValidity
        request = GetStateValidity.Request()
        request.group_name = 'both_arms'
        request.robot_state.is_diff = True
        request.robot_state.joint_state.name = list(values)
        request.robot_state.joint_state.position = [float(q) for q in values.values()]
        return bool(self._call(self._validity, request).valid)

    def check(self, left_obj, right_obj, left_type, right_type):
        """(ok, reason). ok when one IK choice per arm keeps all four combinations valid."""
        self._start()
        left = self.poses('left', left_obj, left_type)
        right = self.poses('right', right_obj, right_type)
        if not left:
            return False, f'left IK none for {left_obj["id"]}'
        if not right:
            return False, f'right IK none for {right_obj["id"]}'
        for l_poses in left:
            for r_poses in right:
                bad = None
                for li, lq in zip(('approach', 'grasp'), l_poses):
                    for ri, rq in zip(('approach', 'grasp'), r_poses):
                        if not self._valid({**lq, **rq}):
                            bad = f'L {li} x R {ri} collides'
                            break
                    if bad:
                        break
                if bad is None:
                    return True, 'all four combinations valid'
        return False, bad
