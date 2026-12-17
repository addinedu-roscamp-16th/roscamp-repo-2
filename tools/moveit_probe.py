#!/usr/bin/env python3
"""12-17 diagnosis only (no arm or gripper command): why MoveIt state-validity checks run ~4x
slower while an arm moves (gate TIME check: 1.85 ms/state vs 0.46 ms idle).

Every 0.25 s: one batch of 8 /jetcobot_dual/check_state_validity requests (the gate's batch size)
with the latest measured joints -> round-trip ms. Every 0.5 s: CPU % of the busiest processes.
If this probe also slows down in the gate's slow window -> MoveIt/CPU side; if it stays fast
while the gate is slow -> the gate's own waiting.

  python3 moveit_probe.py            (Ctrl+C to stop) -> ~/moveit_probe_HHMM.log: CPU only
  python3 moveit_probe.py --moveit   also the validity batches. 12-17 10:36 run: a second client
      sending validity requests made MoveIt replies go missing for the gate too (resend after
      6 s, ~40 times, order 239 s) -> do not use --moveit during a robot run.
"""
import sys
import time
from pathlib import Path

import psutil
import rclpy
from moveit_msgs.srv import GetStateValidity
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState

NAMES = [f'{s}_{i}_Joint' for s in ('left', 'right') for i in range(1, 7)]
BATCH = 8


def label(proc):
    try:
        cmd = ' '.join(proc.cmdline()[:3])
    except (psutil.Error, OSError):
        return None
    for key, name in (('move_group', 'move_group'), ('execution_gate', 'gate'),
                      ('selected_arm_execution', 'gate'), ('state_aggregator', 'aggregator'),
                      ('sam_multi', 'app'), ('pick_app', 'app'), ('serve-worker', 'fine_server'),
                      ('move_dual_sam_yaw_real', 'A_worker'), ('lane_case', 'B_worker'),
                      ('rviz', 'rviz'), ('robot_state_publisher', 'rsp'),
                      ('moveit_probe', 'probe')):
        if key in cmd:
            return name
    return None


def main():
    out = Path.home() / f'moveit_probe_{time.strftime("%H%M")}.log'
    rclpy.init()
    node = rclpy.create_node('moveit_probe_diag')
    client = node.create_client(GetStateValidity, '/jetcobot_dual/check_state_validity')
    latest = {}
    for side in ('left', 'right'):
        node.create_subscription(
            JointState, f'/{side}/real_joint_states',
            lambda msg, side=side: latest.update({f'{side}_{n}': p for n, p in zip(msg.name, msg.position)}),
            qos_profile_sensor_data)
    if not client.wait_for_service(timeout_sec=10.):
        raise SystemExit('check_state_validity not available')
    procs = {}
    for proc in psutil.process_iter():
        procs[proc.pid] = proc
        try:
            proc.cpu_percent(None)
        except psutil.Error:
            pass
    next_cpu = 0.0
    with out.open('w') as log:
        print(f'writing {out}; Ctrl+C to stop', flush=True)
        log.write('# wall_time kind values\n')
        try:
            while rclpy.ok():
                rclpy.spin_once(node, timeout_sec=0.0)
                now = time.time()
                kind = 'measured' if len(latest) == 12 else 'zero'   # zero: no Pi joints (bridges off)
                if '--moveit' in sys.argv:
                    q = ([float(latest[n]) for n in NAMES] if kind == 'measured' else [0.0] * 12)
                    started = time.monotonic()
                    futures = []
                    for _ in range(BATCH):
                        req = GetStateValidity.Request()
                        req.group_name = 'both_arms'
                        req.robot_state.is_diff = True
                        req.robot_state.joint_state.name = NAMES
                        req.robot_state.joint_state.position = q
                        futures.append(client.call_async(req))
                    deadline = started + 6.0
                    while not all(f.done() for f in futures) and time.monotonic() < deadline:
                        rclpy.spin_once(node, timeout_sec=0.001)
                    ms = (time.monotonic() - started) * 1000
                    done = sum(f.done() for f in futures)
                    log.write(f'{now:.3f} batch8_ms {ms:.1f} done {done} {kind}\n')
                if now >= next_cpu:
                    next_cpu = now + 0.5
                    sums = {}
                    for proc in psutil.process_iter():
                        if proc.pid not in procs:
                            procs[proc.pid] = proc
                            try:
                                proc.cpu_percent(None)
                            except psutil.Error:
                                pass
                            continue
                        name = label(proc)
                        if name is None:
                            continue
                        try:
                            sums[name] = sums.get(name, 0.0) + proc.cpu_percent(None)
                        except psutil.Error:
                            pass
                    total = psutil.cpu_percent(None)
                    log.write(f'{now:.3f} cpu total {total:.0f} ' +
                              ' '.join(f'{k} {v:.0f}' for k, v in sorted(sums.items())) + '\n')
                log.flush()
                time.sleep(max(0.0, 0.25 - (time.time() - now)))
        except KeyboardInterrupt:
            pass
    if rclpy.ok():
        node.destroy_node()
        rclpy.shutdown()
    print(f'saved {out}', flush=True)


if __name__ == '__main__':
    main()
