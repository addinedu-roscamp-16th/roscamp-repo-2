#!/usr/bin/env python3
"""12-16 user: left B return (X) + right B enter (Y): the left arm goes part of a return
path to an aside pose and stands there; the right arm goes from see_center to pre_place
without stopping (then C); once the right B enter has ended the left arm goes on to
see_center (it may arrive late).

Left return candidates: every stored left path reversed (any held object; they all start
at pre_place and end at see_center) and the left b_avoid detours. The aside pose is a
point p of such a path (user: it may be any pose, not only on the present path).
Right path: the table's right path for that held object (b_concurrent.json).
p must satisfy (MoveIt, planning margin 15 mm, right arm holding its object):
  1. left 0..p clear of the right arm at see_center (start of its path);
  2. left at p clear of the right arm anywhere on its path;
  3. left p..end clear of the right arm at pre_place (end of its path).
  (Right C is not checked here: the gate checks it against the left arm as now.)
Chosen per held object: the smallest left joint travel to p (the right arm leaves first).
Saved: preplace_cache/b_aside.json. Plan only, no arm goal is sent.
Then (user "그렇게 고쳐줘") the left return rows of b_concurrent.json become mode "aside" with
ONE left path for all held objects: among the paths that work for all, the smallest largest
travel to the aside pose, then the shortest (check_b_waypoint.py keeps them when it remakes
the table).
PC system up, pick app OFF, both grippers empty in MoveIt.

12-16 user: the same for right B return (X) + left B enter (Y) with --x right: the right arm
stands aside, the left arm goes to pre_place first (then C). Saved: b_aside_right.json; the
right_return_left_* rows become mode "aside" (one right path for all held objects).
12-16 19:42 run (right 215 deg detour hit the floor; left used the table's 178 deg detour)
-> user (가): with --x right the left enter is the left arm's solo path (shortest stored
path of that held object, as own_arm_cache picks it); the right path is the shortest in
total first, then the least travel to the aside pose. The table is NOT written by the
run: check the printout, then --x right --table-only writes it.

  python3 check_b_aside.py              # X = left (as before)
  python3 check_b_aside.py --x right    # X = right
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_case_dual as d  # noqa: E402
from check_b_pairs import Checker  # noqa: E402
from plan_b_return_avoid import MARGIN_M, travel_deg  # noqa: E402

crc = d.crc
X_STEPS = 40
Y_STEPS = 20
OUT = crc.PREPLACE_CACHE / 'b_aside.json'
OUT_RIGHT = crc.PREPLACE_CACHE / 'b_aside_right.json'   # 12-16: X = right


def out_file(x_arm):
    return OUT if x_arm == 'left' else OUT_RIGHT


def x_returns(x_arm='left'):
    """[(key, reversed?, return path pre_place -> see_center)] of the X arm."""
    names = d.lc.arm_joints(x_arm)
    rows = []
    for base in sorted(crc.PREPLACE_CACHE.glob(f'{x_arm}_*')):
        for folder in crc._preplace_entries(x_arm, base.name[len(x_arm) + 1:]):
            path = d.stored_path(folder, names)
            if path and len(path) > 1:
                rows.append((d.entry_key(folder), True, list(reversed(path))))
    for folder in sorted((crc.PREPLACE_CACHE / 'b_avoid').glob(f'{x_arm}_return_with_*')):
        path = d.stored_path(folder, names)
        if path and len(path) > 1:
            rows.append((f'b_avoid/{folder.name}', False, path))
    return rows


def aside(clear, x, y):
    """Smallest p (X index) meeting conditions 1-3, or None."""
    first = 0
    while first < len(x) and clear(x[first], y[0]):
        first += 1
    limit = first - 1                       # condition 1: p <= limit
    if limit < 0:
        return None
    last = len(x) - 1
    while last >= 0 and clear(x[last], y[-1]):
        last -= 1
    start = last + 1                        # condition 3: p >= start
    for p in range(start, limit + 1):
        if all(clear(x[p], q) for q in y):  # condition 2
            return p
    return None


def solo_entry(arm, held):
    """Key of the arm's solo B enter path for this held object: shortest stored path."""
    names = d.lc.arm_joints(arm)
    best = None
    for folder in crc._preplace_entries(arm, held):
        path = d.stored_path(folder, names)
        if path and len(path) > 1:
            total = travel_deg(path, names)
            if best is None or total < best[0]:
                best = (total, d.entry_key(folder))
    return best[1] if best else None


def aside_rows(results):
    """{table key: aside row} with one X-arm path for every held object, or {}.
    X = left: least largest travel to the aside pose, then shortest (as before).
    X = right (12-16 user (가)): shortest in total first, then least travel to the aside."""
    by_path = {}
    for key, result in results.items():
        for c in result['candidates']:
            by_path.setdefault(c['x_return'], {})[key] = c
    common = [(max(c['to_aside_deg'] for c in rows.values()),
               next(iter(rows.values()))['x_travel_deg'], path, rows)
              for path, rows in by_path.items() if len(rows) == len(results)]
    if not results or not common:
        return {}
    right = all(key.startswith('right_return_') for key in results)
    _, _, path, rows = min(common, key=lambda r: (r[1], r[0]) if right else (r[0], r[1]))
    return {key: {'mode': 'aside', 'x_return': path, 'x_reversed': c['x_reversed'],
                  'x_aside': c['x_aside'], 'y_entry': results[key]['y_entry']}
            for key, c in rows.items()}


def write_table(results, x_arm='left'):
    rows = aside_rows(results)
    if not rows:
        print(f'TABLE: no {x_arm} path works for every held object; table unchanged.', flush=True)
        return
    table = json.loads(d.CONCURRENT_FILE.read_text())
    table.update(rows)
    d.CONCURRENT_FILE.write_text(json.dumps(table, indent=1))
    for key, row in sorted(rows.items()):
        y_arm = 'right' if x_arm == 'left' else 'left'
        print(f'TABLE {key}: aside, {x_arm} {row["x_return"]} stands at '
              f'{row["x_aside"] * 100:.0f} %, {y_arm} {row["y_entry"]} to pre_place.', flush=True)


def main(x_arm='left'):
    import held_object
    y_arm = 'right' if x_arm == 'left' else 'left'
    out = out_file(x_arm)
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
    x_names, y_names = d.lc.arm_joints(x_arm), d.lc.arm_joints(y_arm)
    candidates = [(key, rev, path, travel_deg(path, x_names),
                   [d.at_progress(path, x_names, k / X_STEPS) for k in range(X_STEPS + 1)])
                  for key, rev, path in x_returns(x_arm)]
    print(f'{len(candidates)} {x_arm} return paths.', flush=True)
    results = {}
    held_now = None
    try:
        with crc.PlanningMargin(coord, MARGIN_M):
            for held in ('chocobar', 'mentos_pair', 'mnms'):
                row = table.get(f'{x_arm}_return_{y_arm}_{held}')
                if x_arm == 'right':          # 12-16 user (가): the left solo enter path
                    row = {'y_entry': solo_entry(y_arm, held)} if solo_entry(y_arm, held) else None
                if not row:
                    print(f'{y_arm.upper()} {held}: no table path; skipped.', flush=True)
                    continue
                y_path = d.stored_path(crc.PREPLACE_CACHE / row['y_entry'], y_names)
                y = [d.at_progress(y_path, y_names, k / Y_STEPS) for k in range(Y_STEPS + 1)]
                if held_now:
                    held_object.apply(coord.node, wait, arm=held_now, remove=True)
                held_object.apply(coord.node, wait, held, y_arm)
                held_now = y_arm
                base = dict(measured)
                base[f'{y_arm}_gripper_controller'] = held_object.planning_grip_value(
                    coord.node, wait, y_arm)

                def clear(xq, yq):
                    state = dict(base)
                    state.update(xq)
                    state.update(yq)
                    return check.valid(state)
                found = []
                for key, rev, path, total, x in candidates:
                    p = aside(clear, x, y)
                    if p is not None:
                        found.append({'x_return': key, 'x_reversed': rev,
                                      'x_aside': p / X_STEPS,
                                      'to_aside_deg': round(total * p / X_STEPS, 1),
                                      'x_travel_deg': round(total, 1)})
                found.sort(key=lambda r: (r['to_aside_deg'], r['x_travel_deg']))
                results[f'{x_arm}_return_{y_arm}_{held}'] = {'y_entry': row['y_entry'],
                                                        'y_travel_deg': round(travel_deg(
                                                            y_path, y_names), 1),
                                                        'candidates': found}
                print(f'{y_arm.upper()} {held} enter ({row["y_entry"]}): {len(found)} of '
                      f'{len(candidates)} {x_arm} paths have an aside pose.', flush=True)
                for r in found[:3]:
                    print(f'  {r["x_return"]} ({r["x_travel_deg"]:.0f} deg): {x_arm} goes '
                          f'{r["to_aside_deg"]:.0f} deg ({r["x_aside"] * 100:.0f} %), stands; '
                          f'{y_arm} goes to pre_place; {x_arm} goes on.', flush=True)
                out.write_text(json.dumps(results, indent=1))
    finally:
        coord.stop = False
        if held_now:
            held_object.apply(coord.node, wait, arm=held_now, remove=True)
        out.write_text(json.dumps(results, indent=1))
        if x_arm == 'right':                  # 12-16 user (가): shown first, written on request
            for key, row in sorted(aside_rows(results).items()):
                print(f'PROPOSED {key}: right {row["x_return"]} stands at '
                      f'{row["x_aside"] * 100:.0f} %, left {row["y_entry"]} to pre_place '
                      '(not written; --x right --table-only writes it).', flush=True)
        else:
            write_table(results, x_arm)
        print(f'DONE in {time.monotonic() - started:.0f} s; {check.calls} checks; {out}',
              flush=True)
    return 0


if __name__ == '__main__':
    args = sys.argv[1:]
    x_arm = 'right' if args[:2] == ['--x', 'right'] else 'left'
    if x_arm == 'right':
        args = args[2:]
    if args == ['--table-only']:     # remake the table rows from b_aside(_right).json
        write_table(json.loads(out_file(x_arm).read_text()), x_arm)
        raise SystemExit(0)
    try:
        raise SystemExit(main(x_arm))
    except KeyboardInterrupt:
        print('INTERRUPTED.', flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f'ERROR {type(exc).__name__}: {exc}', flush=True)
        raise SystemExit(1)
