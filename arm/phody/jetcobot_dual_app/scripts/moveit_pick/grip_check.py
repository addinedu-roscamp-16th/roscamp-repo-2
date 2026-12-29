"""12-10 grip check (fleet only): is the gripper holding something?

User decisions (12-09 / 12-10, fleet reply 2026-12-10):
  - /{side}/gripper_value is 0 when nothing is held, never 0 when anything is held.
  - Checked once the arm has stopped: after the 5 cm lift (1), at see_center (2), at
    pre_place (3). The Pi reads the gripper only while the arm is idle.
  - No new valid value within 2 s (or only -1 = read failure) -> 'unknown' = treated as held.
  - Every check writes one /rosout line (fleet request RQ-H7).
On 'empty' the worker opens the gripper, removes the held-object model and exits with
GRIP_EMPTY_EXIT (1, missed) or GRIP_DROPPED_EXIT (2 / 3, dropped while carrying).
"""
import time

GRIP_EMPTY_EXIT = 76
GRIP_DROPPED_EXIT = 77
# 12-16 user (가): the TCP after fine alignment is outside the reach grid (G descent would
# find no IK): the worker returns this arm to see_center (nothing held) and exits with this.
UNREACHABLE_EXIT = 78


def reach_grid_ok(side, xy_mm):
    """multi_pick/reach_check._cell without its imports: the 10 mm reach grid
    (config/reach_grid_20261202.json, right_base_link mm) says `side` reaches xy."""
    import json
    from pathlib import Path
    grid = json.loads((Path(__file__).resolve().parents[2] / 'config' /
                       'reach_grid_20261202.json').read_text())
    xs, ys, step = grid['x_mm'], grid['y_mm'], grid['step_mm']
    i = int(round((xy_mm[0] - xs[0]) / step))
    j = int(round((xy_mm[1] - ys[0]) / step))
    if not (0 <= i < len(xs) and 0 <= j < len(ys)):
        return False
    return bool(grid[side][j][i])
GRIP_WAIT_S = 2.0
OPEN_POSITION = 0.535          # same open value as return_see_center.py


def grip_state(node, side, spin, where, timeout=GRIP_WAIT_S):
    """'empty' | 'held' | 'unknown' from gripper values received after this call."""
    from std_msgs.msg import Int32
    values = []
    sub = node.create_subscription(Int32, f'/{side}/gripper_value',
                                   lambda msg: values.append(int(msg.data)), 10)
    try:
        end = time.monotonic() + timeout
        while time.monotonic() < end and not any(v >= 0 for v in values):
            spin(0.05)
    finally:
        node.destroy_subscription(sub)
    valid = [v for v in values if v >= 0]
    if not valid:
        state, value = 'unknown', (values[-1] if values else None)
    else:
        value = valid[0]
        state = 'empty' if value == 0 else 'held'
    text = (f'GRIP CHECK {side} {where}: {state} (gripper_value={value}'
            + ('; no valid value in 2 s -> counted as held' if state == 'unknown' else '') + ')')
    print(text, flush=True)
    node.get_logger().info(text)
    return state


def release(node, side, spin, wait):
    """Nothing held: open the gripper and remove the held-object model."""
    from builtin_interfaces.msg import Duration
    from control_msgs.action import FollowJointTrajectory
    from trajectory_msgs.msg import JointTrajectoryPoint
    import held_object
    client = held_object.cached_action(
        node, FollowJointTrajectory,
        f'/jetcobot_dual/guarded_{side}_gripper_controller/follow_joint_trajectory')
    if not client.wait_for_server(timeout_sec=8.0):
        raise RuntimeError(f'{side} gripper controller unavailable')
    goal = FollowJointTrajectory.Goal()
    goal.trajectory.joint_names = [f'{side}_gripper_controller']
    goal.trajectory.points = [JointTrajectoryPoint(positions=[OPEN_POSITION],
                                                   time_from_start=Duration(sec=3))]
    print(f'GRIP CHECK {side}: nothing held -> open gripper, remove held-object model.',
          flush=True)
    # Same retry as the other gripper goals: the gate rejects until a fresh reading.
    for attempt in range(8):
        handle = wait(client.send_goal_async(goal), 12.0)
        if handle.accepted:
            reply = wait(handle.get_result_async(), 45.0)
            if reply.result.error_code != 0:
                raise RuntimeError(f'{side} gripper open failed: {reply.result.error_string}')
            break
        if attempt == 7:
            raise RuntimeError(f'{side} gripper open goal rejected')
        time.sleep(1.0)
    held_object.apply(node, wait, arm=side, remove=True)
