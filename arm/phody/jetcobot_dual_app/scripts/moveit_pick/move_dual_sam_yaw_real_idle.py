#!/usr/bin/env python3
"""12-17 user (설계안_A_일꾼_미리띄우기_2026-12-17.md): an A approach worker started before it is
needed. It imports and builds the coordinator (ROS node, MoveIt/gate connections) at once, then
waits for its go file. The go file (JSON) holds the arguments the app would have started
move_dual_sam_yaw_real_lane.py with, and the app's log path. With them it runs the same main()
(plan, or --execute-saved-plan) with the coordinator built already; output goes to that log.
No go within --wait-s: it ends (exit 0) and the app starts a worker as before.

  move_dual_sam_yaw_real_idle.py --go-file <path> [--wait-s 100]
"""
import json
import os
import sys
import time

import move_dual_sam_yaw_real_lane as lane   # timing log + per-arm lock, patches the worker

worker = lane.worker
URDF = '/home/ane/jetcobot_moveit2_real_upload/test_urdf/urdf/jetcobot_dual_real.urdf'
# main(): DualArmCoordinator(urdf, velocity_scale, acceleration_scale, plan_time, max_plans,
# planning_budget_sec) with its argparse defaults.
DEFAULTS = (.10, .10, 3., 2, 25.)


def same_build(a, k):
    return not k and len(a) == 6 and str(a[0]) == URDF and tuple(a[1:]) == DEFAULTS


def read_go(path):
    """The go payload, or None while it is not written yet."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    argv, log = data.get('argv'), data.get('log')
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise RuntimeError('A idle go file: argv must be a list of strings')
    if not isinstance(log, str) or not log:
        raise RuntimeError('A idle go file: log path missing')
    return argv, log


def to_log(log):
    """Send this process's stdout/stderr to the app's log for this worker."""
    sys.stdout.flush()
    sys.stderr.flush()
    fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    os.close(fd)


def main(argv):
    if len(argv) not in (2, 4) or argv[0] != '--go-file' or (len(argv) == 4 and argv[2] != '--wait-s'):
        raise SystemExit('usage: move_dual_sam_yaw_real_idle.py --go-file <path> [--wait-s S]')
    go = lane.Path(argv[1])
    wait_s = float(argv[3]) if len(argv) == 4 else 100.0
    real = worker.DualArmCoordinator
    built = real(URDF, *DEFAULTS)          # the app passes no scale args -> main()'s defaults
    print(f'A IDLE: coordinator ready ({os.environ.get("JETCOBOT_COORD_NODE")}); '
          f'waiting up to {wait_s:g} s for {go}', flush=True)
    deadline = time.monotonic() + wait_s
    payload = None
    while payload is None:
        if time.monotonic() > deadline:
            print('A IDLE: no go; ending.', flush=True)
            built.close()
            return 0
        payload = read_go(go)
        if payload is None:
            time.sleep(.05)
    args, log = payload
    to_log(log)
    lane._T['last'] = time.time()
    print(f'A IDLE: go received ({os.environ.get("JETCOBOT_COORD_NODE")}); running '
          f'{" ".join(args)}', flush=True)

    def coordinator(*a, **k):
        # Built already with the same arguments -> use it; otherwise build as before.
        if same_build(a, k):
            return built
        built.close()
        return real(*a, **k)

    worker.DualArmCoordinator = coordinator
    sys.argv = [str(lane.Path(lane.__file__)), *args]
    return worker.main()


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except worker.StopRequested:
        print('DUAL AUTO STOP REQUESTED', flush=True)
        sys.exit(130)
    except Exception as exc:
        print(f'DUAL AUTO ERROR {type(exc).__name__}: {exc}', flush=True)
        sys.exit(1)
