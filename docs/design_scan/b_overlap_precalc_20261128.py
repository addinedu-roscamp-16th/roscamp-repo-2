"""11-28: would a one-arm B (stored pre_place path) pass the gate's pair check against the
other arm's A goals? Same check as the gate (independent_arms_valid: every sample pair),
validity from the running MoveIt (/jetcobot_dual/check_state_validity). No robot motion."""
import glob, json, math, sys
from pathlib import Path
import rclpy
from rclpy.serialization import deserialize_message
from moveit_msgs.msg import MotionPlanResponse, RobotState
from moveit_msgs.srv import GetStateValidity
from sensor_msgs.msg import JointState
from jetcobot_dual_control.coordinated_route import independent_arms_valid

APP = Path('/home/ane/pinky_ws/src/jetcobot_dual/jetcobot_dual_app/scripts')
SEE = {'left': (-103.53, 54.31, -72.86, -44.12, -10.37, -11.07), 'right': (160.75, 47.54, -69.16, -49.57, -5.62, -2.54)}
SEE = {k: tuple(math.radians(v) for v in q) for k, q in SEE.items()}
GRIP = {'open': math.radians(30.7), 'closed': math.radians(-47.6)}
NAMES = [f'{s}_{i}_Joint' for s in ('left', 'right') for i in range(1, 7)]

rclpy.init(); node = rclpy.create_node('b_overlap_precalc')
cli = node.create_client(GetStateValidity, '/jetcobot_dual/check_state_validity')
assert cli.wait_for_service(timeout_sec=5)
cache, calls = {}, [0]
def make_valid(b_arm):
    grips = {f'{b_arm}_gripper_controller': GRIP['closed'],
             f'{"right" if b_arm == "left" else "left"}_gripper_controller': GRIP['open']}
    def valid(q):
        key = (b_arm, tuple(round(v, 4) for v in q))
        if key not in cache:
            js = JointState(name=NAMES + list(grips), position=list(q) + list(grips.values()))
            f = cli.call_async(GetStateValidity.Request(robot_state=RobotState(joint_state=js), group_name='both_arms'))
            rclpy.spin_until_future_complete(node, f, timeout_sec=5); calls[0] += 1
            r = f.result(); cache[key] = (r.valid, [(c.contact_body_1, c.contact_body_2) for c in r.contacts][:1])
        return cache[key][0]
    return valid

def b_path(arm):
    entries = sorted(glob.glob(str(APP / f'right_place_trial/preplace_cache/{arm}_chocobar/entry_*')))
    folder = Path(entries[-1])
    res = deserialize_message((folder / 'phase.cdr').read_bytes(), MotionPlanResponse)
    jt = res.trajectory.joint_trajectory; idx = [jt.joint_names.index(f'{arm}_{i}_Joint') for i in range(1, 7)]
    return folder.name, [tuple(p.positions[i] for i in idx) for p in jt.points]

def a_records(arm, limit=6):
    out = []
    for run in sorted(glob.glob(str(APP / 'sam_yaw_output/multi_capture_2026112*/run_*')), reverse=True):
        try:
            ap = json.load(open(f'{run}/approach_complete.json')); de = json.load(open(f'{run}/descend_complete.json'))
        except Exception:
            continue
        if ap['arm'] != arm:
            continue
        q = lambda d: tuple(d['endpoint_rad'][f'{arm}_{i}_Joint'] for i in range(1, 7))
        out.append((Path(run).parent.name[-13:] + '/' + Path(run).name, q(ap), q(de)))
        if len(out) >= limit:
            break
    return out

for b_arm in ('left', 'right'):
    a_arm = 'right' if b_arm == 'left' else 'left'
    entry, bp = b_path(b_arm)
    valid = make_valid(b_arm)
    print(f'== B {b_arm} ({entry}, {len(bp)} points) vs {a_arm} A goals')
    tally = {}
    for name, approach, descend in a_records(a_arm):
        row = []
        for seg, (s, e) in (('see_center->approach', (SEE[a_arm], approach)),
                            ('approach->descend', (approach, descend)),
                            ('approach->see_center', (approach, SEE[a_arm]))):
            left, right = (bp, [s, e]) if b_arm == 'left' else ([s, e], bp)
            ok = independent_arms_valid(left, right, valid)
            tally.setdefault(seg, []).append(ok); row.append('OK ' if ok else 'BLOCK')
        print(f'   {name:40s} ' + '  '.join(row))
    for seg, oks in tally.items():
        print(f'   {seg:22s}: {sum(oks)}/{len(oks)} pass')
    bad = {}
    for (arm, _), (ok, contact) in cache.items():
        if arm == b_arm and not ok and contact:
            bad[contact[0]] = bad.get(contact[0], 0) + 1
    print('   colliding pairs (count of sample states):', sorted(bad.items(), key=lambda kv: -kv[1])[:5])
print('validity calls', calls[0])
