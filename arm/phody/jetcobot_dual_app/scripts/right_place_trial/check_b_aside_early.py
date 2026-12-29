#!/usr/bin/env python3
"""12-16 user (나), plan only: how early may the right B enter start while the left B return
is still moving to its aside pose (b_concurrent.json mode "aside")?

The left arm goes to the aside pose as ONE straight joint section (12-16 18:56 log: "part 1:
1 straight section"): L(t) = start + t (aside - start), t 0..1. Wanted: the smallest t* such
that the left arm anywhere on t* .. 1 is clear of the right arm anywhere on its whole path
(no speed assumption: the right arm may start once the left is past t*). Also printed:
whether the left 0 .. t* is clear of the right arm at see_center (it waits there).
MoveIt, planning margin 15 mm, right arm holding its object. Saved:
preplace_cache/b_aside_early.json. No arm goal is sent; the runtime is unchanged.
PC system up, pick app OFF, both grippers empty in MoveIt.

  python3 check_b_aside_early.py
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_case_dual as d  # noqa: E402
from check_b_pairs import Checker  # noqa: E402
from plan_b_return_avoid import MARGIN_M  # noqa: E402

crc = d.crc
T_STEPS = 40
Y_STEPS = 20
OUT = crc.PREPLACE_CACHE / 'b_aside_early.json'


def earliest(clear, line, y):
    """Smallest index k with line[k..] x all y clear (None: not even the aside pose)."""
    k = len(line) - 1
    while k >= 0 and all(clear(line[k], q) for q in y):
        k -= 1
    k += 1
    return None if k >= len(line) else k


def main():
    import held_object
    table = json.loads(d.CONCURRENT_FILE.read_text())
    coord = crc.DualArmCoordinator(crc.URDF, velocity=.10, acceleration=.10,
                                   plan_time=8.0, max_plans=4, planning_budget=40.0)
    wait = lambda f, t: coord.wait(f, t)
    measured = coord.ready()
    for arm in ('left', 'right'):
        if held_object.held_type(coord.node, wait, arm):
            raise RuntimeError(f'{arm} arm has a held object in MoveIt; empty both first')
    check = Checker(coord)
    started = time.monotonic()
    x_names, y_names = d.lc.arm_joints('left'), d.lc.arm_joints('right')
    results = {}
    held_now = None
    try:
        with crc.PlanningMargin(coord, MARGIN_M):
            for held in ('chocobar', 'mentos_pair', 'mnms'):
                key = f'left_return_right_{held}'
                row = table.get(key)
                if not row or row.get('mode') != 'aside':
                    print(f'{key}: not an aside row; skipped.', flush=True)
                    continue
                path = d.stored_path(crc.PREPLACE_CACHE / row['x_return'], x_names)
                if row.get('x_reversed', True):
                    path = list(reversed(path))
                start, aside = path[0], d.at_progress(path, x_names, float(row['x_aside']))
                line = [{n: start[n] + (aside[n] - start[n]) * k / T_STEPS for n in x_names}
                        for k in range(T_STEPS + 1)]
                y_path = d.stored_path(crc.PREPLACE_CACHE / row['y_entry'], y_names)
                y = [d.at_progress(y_path, y_names, k / Y_STEPS) for k in range(Y_STEPS + 1)]
                if held_now:
                    held_object.apply(coord.node, wait, arm=held_now, remove=True)
                held_object.apply(coord.node, wait, held, 'right')
                held_now = 'right'
                base = dict(measured)
                base['right_gripper_controller'] = held_object.planning_grip_value(
                    coord.node, wait, 'right')

                def clear(xq, yq):
                    state = dict(base)
                    state.update(xq)
                    state.update(yq)
                    return check.valid(state)
                k = earliest(clear, line, y)
                first_ok = (None if k is None else
                            all(clear(q, y[0]) for q in line[:k + 1]))
                results[key] = {'x_return': row['x_return'], 'x_aside': row['x_aside'],
                                'y_entry': row['y_entry'],
                                't_start': None if k is None else k / T_STEPS,
                                'left_line_clear_of_right_at_see_center': first_ok}
                if k is None:
                    print(f'{key}: even the aside pose is not clear of the right path '
                          '(table aside pose is from the stored path; check).', flush=True)
                elif k == 0:
                    print(f'{key}: the right arm may start AT ONCE (the whole left move to the '
                          'aside pose is clear of the right path).', flush=True)
                else:
                    print(f'{key}: the right arm may start once the left move to the aside '
                          f'pose is {k / T_STEPS * 100:.0f} % done '
                          f'(left 0..that clear of right at see_center: {first_ok}).',
                          flush=True)
                OUT.write_text(json.dumps(results, indent=1))
    finally:
        coord.stop = False
        if held_now:
            held_object.apply(coord.node, wait, arm=held_now, remove=True)
        OUT.write_text(json.dumps(results, indent=1))
        print(f'DONE in {time.monotonic() - started:.0f} s; {check.calls} checks; {OUT}',
              flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print('INTERRUPTED.', flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f'ERROR {type(exc).__name__}: {exc}', flush=True)
        raise SystemExit(1)
