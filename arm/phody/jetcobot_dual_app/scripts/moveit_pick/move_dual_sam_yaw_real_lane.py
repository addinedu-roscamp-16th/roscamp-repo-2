#!/usr/bin/env python3
"""12-05 dual A 3a copy (sam_multi_dual_a.py): move_dual_sam_yaw_real.py with the execute lock
per arm instead of one for the PC. The original lock (/tmp/jetcobot_dual_auto_<domain>.lock)
let one approach execution worker run at a time, so the second arm of a pair failed at once
("Another dual auto execution worker is active"). Here: one lock per coordinator node name
(dual_arm_coordinator_left / _right, set by the app per arm) -> still one worker per arm.
Everything else is the original worker (imported, not copied).
"""
import time
_T = {'last': time.time()}   # 12-07 (나) timing log only: before the heavy imports
import fcntl
import os
import sys
from pathlib import Path


def _stamp(t):
    return time.strftime('%H:%M:%S', time.localtime(t)) + f'.{int(t % 1 * 1000):03d}'


def _time(label):
    now = time.time()
    print(f'TIME approach worker {label}: {now - _T["last"]:.2f} s (at {_stamp(now)})', flush=True)
    _T['last'] = now


try:   # process creation time (before the interpreter started)
    _ticks = int(open('/proc/self/stat').read().rsplit(')', 1)[1].split()[19])
    _uptime = float(open('/proc/uptime').read().split()[0])
    _born = time.time() - (_uptime - _ticks / os.sysconf('SC_CLK_TCK'))
    print(f'TIME approach worker process start -> script: {_T["last"] - _born:.2f} s '
          f'(process at {_stamp(_born)})', flush=True)
except OSError:
    pass

import move_dual_sam_yaw_real as worker  # noqa: E402
_time('imports')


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


class _TimedCoordinator(worker.DualArmCoordinator):
    """12-07 (나) timing log only: the same coordinator, each step timed."""
    def __init__(self, *a, **k):
        _time('args + target read')
        super().__init__(*a, **k)
        _time('coordinator start (ROS node, MoveIt/gate connections)')

    def ready(self, *a, **k):
        out = super().ready(*a, **k)
        _time('fresh joint state')
        return out

    def choose(self, *a, **k):
        out = super().choose(*a, **k)
        _time('plan (choose)')
        return out

    def execute(self, *a, **k):
        try:
            return super().execute(*a, **k)
        finally:
            _time('execute (gate check + Pi motion + arrival)')

    def close(self, *a, **k):
        out = super().close(*a, **k)
        _time('close')
        return out


worker.DualArmCoordinator = _TimedCoordinator

if __name__ == '__main__':
    try:
        sys.exit(worker.main())
    except worker.StopRequested:
        print('DUAL AUTO STOP REQUESTED', flush=True)
        sys.exit(130)
    except Exception as exc:
        print(f'DUAL AUTO ERROR {type(exc).__name__}: {exc}', flush=True)
        sys.exit(1)
