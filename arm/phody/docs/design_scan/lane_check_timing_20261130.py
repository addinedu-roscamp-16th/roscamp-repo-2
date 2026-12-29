"""11-30: how long does the gate's lane path check take? No robot motion.

Same as the gate (execution_gate.execute_arm_path + _lane_paths_valid): the stored B
path reduced to the Pi drag polyline (system.launch: drag step 8 deg, deviation 1.5,
corner trim 0), every sample pair at coordinated_check_step_deg 2.0 against the other
arm's A goals (11-2x records), MoveIt check_state_validity in batches of 8.
Needs the PC system running (plan only is enough):
  ros2 launch jetcobot_dual_control system.launch.py tin_case_enabled:=false execution_arm:=none coordinated_execution:=false
"""
import glob, json, math, sys, time
from pathlib import Path
import rclpy
from rclpy.serialization import deserialize_message
from moveit_msgs.msg import MotionPlanResponse
from moveit_msgs.srv import GetStateValidity
from ament_index_python.packages import get_package_share_directory
from jetcobot_dual_control import coordinated_route as route
from jetcobot_dual_control.coordinated_route import ALL_JOINTS, independent_arms_valid

route.CHECK_STEP = math.radians(2.0)
sys.path.insert(0, str(Path(get_package_share_directory('jetcobot_dual_bridge')) / 'scripts'))
from trajectory_waypoints import select_waypoints, round_joint_path  # noqa: E402

APP = Path('/home/ane/pinky_ws/src/jetcobot_dual/jetcobot_dual_app/scripts')
SEE = {'left': (-103.53, 54.31, -72.86, -44.12, -10.37, -11.07), 'right': (160.75, 47.54, -69.16, -49.57, -5.62, -2.54)}
SEE = {k: tuple(math.radians(v) for v in q) for k, q in SEE.items()}

rclpy.init(); node = rclpy.create_node('lane_check_timing')
cli = node.create_client(GetStateValidity, '/jetcobot_dual/check_state_validity')
assert cli.wait_for_service(timeout_sec=5), 'start the PC system first'


def valid_many(states, cache):
    todo = [tuple(q) for q in dict.fromkeys(tuple(q) for q in states) if tuple(q) not in cache]
    for begin in range(0, len(todo), 8):
        futures = []
        for key in todo[begin:begin+8]:
            req = GetStateValidity.Request(group_name='both_arms')
            req.robot_state.is_diff = True
            req.robot_state.joint_state.name = list(ALL_JOINTS)
            req.robot_state.joint_state.position = list(key)
            futures.append((key, cli.call_async(req)))
        for key, f in futures:
            rclpy.spin_until_future_complete(node, f, timeout_sec=6)
            cache[key] = bool(f.result().valid)
            if not cache[key]:
                return False
    return all(cache[tuple(q)] for q in states)


def reduced_b(arm):
    folder = Path(sorted(glob.glob(str(APP / f'right_place_trial/preplace_cache/{arm}_chocobar/entry_*')))[-1])
    jt = deserialize_message((folder / 'phase.cdr').read_bytes(), MotionPlanResponse).trajectory.joint_trajectory
    idx = [jt.joint_names.index(f'{arm}_{i}_Joint') for i in range(1, 7)]
    source, t, prev = [], 0.0, None
    for p in jt.points:
        q = tuple(p.positions[i] for i in idx)
        if prev is not None:
            t += max(.01, max(abs(a-b) for a, b in zip(prev, q))/.06)
        source.append((t, q)); prev = q
    chosen = round_joint_path(select_waypoints(source, 8.0, 1.5), 0.0)
    return folder.name, len(jt.points), [q for _, q in chosen]


def a_records(arm, limit=2):
    out = []
    for run in sorted(glob.glob(str(APP / 'sam_yaw_output/multi_capture_2026112*/run_*')), reverse=True):
        try:
            ap = json.load(open(f'{run}/approach_complete.json'))
        except Exception:
            continue
        if ap['arm'] == arm:
            out.append((Path(run).parent.name[-13:], tuple(ap['endpoint_rad'][f'{arm}_{i}_Joint'] for i in range(1, 7))))
        if len(out) >= limit:
            break
    return out


for b_arm in ('left', 'right'):
    a_arm = 'right' if b_arm == 'left' else 'left'
    entry, raw, bp = reduced_b(b_arm)
    print(f'== B {b_arm} {entry}: {raw} MoveIt points -> {len(bp)} Pi drag points', flush=True)
    peer_still = [SEE[a_arm]] * 2
    cache = {}
    for label, peer in [(f'{a_arm} still at see_center', peer_still)] + [
            (f'{a_arm} see_center->approach {name}', [SEE[a_arm], approach]) for name, approach in a_records(a_arm)]:
        cache.clear()
        left, right = (bp, peer) if b_arm == 'left' else (peer, bp)
        valid = lambda q: valid_many([q], cache)
        valid.many = lambda states: valid_many(states, cache)
        n = len(route.sampled_arm_path([q + (0.0,)*6 for q in left], 0)) * len(route.sampled_arm_path([(0.0,)*6 + q for q in right], 6))
        started = time.monotonic()
        ok = independent_arms_valid(left, right, valid)
        print(f'   {label:45s} pairs {n:5d}  checked {len(cache):5d}  '
              f'{"OK   " if ok else "BLOCK"}  {time.monotonic()-started:5.1f} s', flush=True)
