#!/usr/bin/env python3
"""12-16 user (3): B enter (Y) waits at a midway point while the other arm's B return (X)
leaves the basket; X returns by its solo path (its shortest stored path, reversed).

For X in (left, right), Y = the other arm, each held object of Y, and each stored Y path
for that object (the shortest = the usual B enter; the others = "not straight", user
question 12-16):
  w: the farthest Y sample such that Y anywhere on 0..w is clear of X anywhere on its
     return (no speed assumption): both start together, Y goes to w and may stand there.
  m: the first X sample such that Y from w to pre_place is clear of X from m on: Y goes on
     once X is past m.
Exact MoveIt check of the two arms, planning margin (15 mm), Y holding its object.
Printed per combination: the shortest Y path, and the Y paths that let Y go farthest / go
on earliest. Saved: preplace_cache/b_waypoint.json. Plan only, no arm goal is sent.

12-16 (user "응", chocobar): Y's paths of EVERY held object are tried with each held object
(all paths start at see_center and end at the same pre_place), so left chocobar may use a
mentos / mnms detour.
Then the runtime table preplace_cache/b_concurrent.json (lane_case_dual.concurrent_plan):
  key '<X>_return_<Y>_<held>': X's return path + Y's path + y_go_until + x_past, or null
  (Y waits until X's return has ended).
  X = left (user: the left return detours): preplace_cache/b_avoid/<X>_return_with_<Y>_<held>
      (plan_b_return_avoid.py) if there, else as X = right.
  X = right (user: the right return stays short, the left enter detours): X's solo return
      and the Y path that goes farthest at once (then: X past earliest, shortest).
PC system up, pick app OFF, both grippers empty in MoveIt.

  python3 check_b_waypoint.py
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_case_dual as d  # noqa: E402
from check_b_pairs import Checker, entries  # noqa: E402
from plan_b_return_avoid import MARGIN_M, travel_deg  # noqa: E402

crc = d.crc
Y_STEPS = 20
X_STEPS = 40
OUT = crc.PREPLACE_CACHE / 'b_waypoint.json'
TABLE = crc.PREPLACE_CACHE / 'b_concurrent.json'
AVOID = crc.PREPLACE_CACHE / 'b_avoid'


def concurrent_table(results):
    """b_concurrent.json rows from b_waypoint.json results and b_avoid manifests."""
    table = {}
    for name, row in results.items():
        y_arm, rest = name.split('_enter_', 1)
        held, x_arm = rest.rsplit('_with_', 1)
        x_arm = x_arm[:-len('_return')]
        key = f'{x_arm}_return_{y_arm}_{held}'
        avoid = AVOID / f'{x_arm}_return_with_{y_arm}_{held}' / 'manifest.json'
        if x_arm == 'left' and avoid.exists():
            m = json.loads(avoid.read_text())
            table[key] = {'x_return': f'b_avoid/{avoid.parent.name}', 'x_reversed': False,
                          'y_entry': m['y_entry'], 'y_go_until': m['y_go_until'],
                          'x_past': m['x_past']}
            continue
        usable = [r for r in row['y_paths'] if r['x_past'] is not None]
        if not usable:
            table[key] = None
            continue
        best = max(usable, key=lambda r: (r['y_go_until'], -r['x_past'], -r['y_travel_deg']))
        table[key] = {'x_return': row['x_return'], 'x_reversed': True,
                      'y_entry': best['y_entry'], 'y_go_until': best['y_go_until'],
                      'x_past': best['x_past']}
    return table


def waypoint(check, base, y_samples, x_samples):
    """(w, m): w = last Y index with Y[0..w] x all X clear (-1: none); m = first X index
    with Y[w..] x X[m..] clear (None: none)."""
    def clear(y, x):
        state = dict(base)
        state.update(y)
        state.update(x)
        return check.valid(state)
    w = -1
    for y in y_samples:
        if not all(clear(y, x) for x in x_samples):
            break
        w += 1
    if w < 0:
        return -1, None
    tail = y_samples[w:]
    m = len(x_samples) - 1
    while m >= 0 and all(clear(y, x_samples[m]) for y in tail):
        m -= 1
    m += 1
    return w, (None if m >= len(x_samples) else m)


def main():
    import held_object
    coord = crc.DualArmCoordinator(crc.URDF, velocity=.10, acceleration=.10,
                                   plan_time=8.0, max_plans=4, planning_budget=40.0)
    wait = lambda f, t: coord.wait(f, t)
    measured = coord.ready()
    for arm in ('left', 'right'):
        if held_object.held_type(coord.node, wait, arm):
            raise RuntimeError(f'{arm} arm has a held object in MoveIt; empty both first')
    check = Checker(coord)
    started = time.monotonic()
    results = {}
    held_now = None
    try:
        with crc.PlanningMargin(coord, MARGIN_M):
            for x_arm in ('left', 'right'):
                y_arm = crc.other(x_arm)
                x_names, y_names = d.lc.arm_joints(x_arm), d.lc.arm_joints(y_arm)
                x_paths = [(travel_deg(d.stored_path(crc.PREPLACE_CACHE / k, x_names), x_names),
                            k, d.stored_path(crc.PREPLACE_CACHE / k, x_names))
                           for k, _, _ in entries(x_arm)]
                x_travel, x_key, x_path = min(x_paths, key=lambda r: r[0])
                x_samples = [d.at_progress(x_path, x_names, 1.0 - k / X_STEPS)
                             for k in range(X_STEPS + 1)]
                print(f'{x_arm.upper()} solo return: {x_key} reversed ({x_travel:.0f} deg).',
                      flush=True)
                y_rows = entries(y_arm)
                for held in sorted({h for _, h, _ in y_rows}):
                    if held_now:
                        held_object.apply(coord.node, wait, arm=held_now, remove=True)
                    held_object.apply(coord.node, wait, held, y_arm)
                    held_now = y_arm
                    base = dict(measured)
                    base[f'{y_arm}_gripper_controller'] = held_object.planning_grip_value(
                        coord.node, wait, y_arm)
                    rows = []
                    for key, _, _ in y_rows:     # 12-16: every held object's path
                        path = d.stored_path(crc.PREPLACE_CACHE / key, y_names)
                        y_samples = [d.at_progress(path, y_names, k / Y_STEPS)
                                     for k in range(Y_STEPS + 1)]
                        w, m = waypoint(check, base, y_samples, x_samples)
                        rows.append({'y_entry': key, 'y_travel_deg': round(travel_deg(path, y_names), 1),
                                     'y_go_until': w / Y_STEPS if w >= 0 else None,
                                     'x_past': None if m is None else m / X_STEPS})
                    rows.sort(key=lambda r: r['y_travel_deg'])
                    results[f'{y_arm}_enter_{held}_with_{x_arm}_return'] = {
                        'x_return': x_key, 'x_travel_deg': round(x_travel, 1), 'y_paths': rows}
                    label = f'{y_arm.upper()} {held} enter x {x_arm.upper()} return'

                    def show(tag, r):
                        go = '-' if r['y_go_until'] is None else f'{r["y_go_until"] * 100:.0f} %'
                        past = 'never' if r['x_past'] is None else f'{r["x_past"] * 100:.0f} %'
                        print(f'  {tag}: {r["y_entry"]} {r["y_travel_deg"]:.0f} deg: '
                              f'{y_arm} goes to {go} at once, the rest once {x_arm} is past '
                              f'{past}', flush=True)
                    print(f'{label}:', flush=True)
                    show('shortest', rows[0])
                    usable = [r for r in rows if r['x_past'] is not None]
                    if usable:
                        show('goes on earliest', min(usable, key=lambda r: (r['x_past'],
                                                                            r['y_travel_deg'])))
                        show('goes farthest', max(usable, key=lambda r: (r['y_go_until'],
                                                                         -r['y_travel_deg'])))
                    OUT.write_text(json.dumps(results, indent=1))
    finally:
        coord.stop = False
        if held_now:
            held_object.apply(coord.node, wait, arm=held_now, remove=True)
        OUT.write_text(json.dumps(results, indent=1))
        table = concurrent_table(results)
        from check_b_aside import aside_rows
        for aside_file in (crc.PREPLACE_CACHE / 'b_aside.json',
                           crc.PREPLACE_CACHE / 'b_aside_right.json'):
            if aside_file.exists():           # 12-16: keep the aside rows (check_b_aside.py)
                table.update(aside_rows(json.loads(aside_file.read_text())))
        TABLE.write_text(json.dumps(table, indent=1))
        for key, row in sorted(table.items()):
            if row is None:
                print(f'TABLE {key}: none (the enter waits until the return has ended)',
                      flush=True)
            else:
                print(f'TABLE {key}: return {row["x_return"]}, enter {row["y_entry"]} to '
                      f'{row["y_go_until"] * 100:.0f} % at once, the rest once the return is '
                      f'past {row["x_past"] * 100:.0f} %', flush=True)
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
