#!/usr/bin/env python3
"""12-05 dual A 3a copy (sam_multi_dual_a.py): move_dual_sam_yaw_real.py with the execute lock
per arm instead of one for the PC. The original lock (/tmp/jetcobot_dual_auto_<domain>.lock)
let one approach execution worker run at a time, so the second arm of a pair failed at once
("Another dual auto execution worker is active"). Here: one lock per coordinator node name
(dual_arm_coordinator_left / _right, set by the app per arm) -> still one worker per arm.
Everything else is the original worker (imported, not copied).
"""
import fcntl
import os
import sys
from pathlib import Path

import move_dual_sam_yaw_real as worker


def lock_plan_folder(locks, folder, *, execute):
    def acquire(path, error):
        handle = locks.enter_context(path.open('a'))
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(error) from exc

    if execute:
        domain = os.environ.get('ROS_DOMAIN_ID', '0')
        name = os.environ.get('JETCOBOT_COORD_NODE', 'dual_arm_coordinator')
        acquire(Path('/tmp') / f'jetcobot_dual_auto_{domain}_{name}.lock',
                f'Another dual auto execution worker of {name} is active')
    acquire(folder / '.approach_plan.lock', 'Another worker is using this saved plan')


worker.lock_plan_folder = lock_plan_folder

if __name__ == '__main__':
    try:
        sys.exit(worker.main())
    except worker.StopRequested:
        print('DUAL AUTO STOP REQUESTED', flush=True)
        sys.exit(130)
    except Exception as exc:
        print(f'DUAL AUTO ERROR {type(exc).__name__}: {exc}', flush=True)
        sys.exit(1)
