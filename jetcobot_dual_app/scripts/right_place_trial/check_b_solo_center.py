#!/usr/bin/env python3
"""12-16 user: every stored B path of each arm (see_center -> pre_place, also used reversed
for the solo B return) checked with the OTHER arm standing at see_center holding an object.
19:56 run: left solo B enter left_mentos_pair/entry_1796627620683 (planned with the right
arm 136 deg away) met the right arm at see_center (gate monitor stopped it; no touch).

As executed: the stored path is followed in straight sections (lane_case_dual
dual_path_sections, 5 deg rule, start = the path start); each section is checked every
2 deg. Execution padding (the same as the gate monitor), no planning margin. The arm holds
the object of its folder; the other arm holds chocobar, mentos_pair and mnms in turn
(a path must be clear with all three).
Plan only, no arm goal is sent, nothing is deleted: the FAIL list is printed and saved in
preplace_cache/b_solo_center.json; the user decides (12-16: "아닌건 지우자").
PC system up, pick app OFF, both grippers empty in MoveIt.

  python3 check_b_solo_center.py
"""
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'moveit_pick'))
import lane_case_dual as d  # noqa: E402
from check_b_pairs import Checker  # noqa: E402

crc = d.crc
HELD = ('chocobar', 'mentos_pair', 'mnms')
STEP_DEG = 2.0
OUT = crc.PREPLACE_CACHE / 'b_solo_center.json'


def sections_from_start(path, names):
    """dual_path_sections with the arm at the path start (no coord)."""
    current, sections, done = path[0], [], -1
    while done != len(path) - 1:
        for j in range(len(path) - 1, done, -1):
            if j > done + 1 and any(d._deviation_deg(current, path[j], path[k], names) >
                                    d.SECTION_DEVIATION_DEG for k in range(done + 1, j)):
                continue
            sections.append(path[j])
            current, done = path[j], j
            break
    return sections


def executed_states(path, names):
    """Joint dicts every STEP_DEG along the straight sections from the path start."""
    states, current = [path[0]], path[0]
    for end in sections_from_start(path, names):
        span = max(abs(math.degrees(end[n] - current[n])) for n in names)
        steps = max(1, int(math.ceil(span / STEP_DEG)))
        states += [{n: current[n] + (end[n] - current[n]) * k / steps for n in names}
                   for k in range(1, steps + 1)]
        current = end
    return states


def see_center(coord):
    from rcl_interfaces.srv import GetParameters
    from return_see_center import parse_see_center
    client = coord.node.create_client(GetParameters, '/jetcobot_dual/move_group/get_parameters')
    if not client.wait_for_service(timeout_sec=5.0):
        raise RuntimeError('MoveIt semantic model unavailable')
    reply = coord.wait(client.call_async(GetParameters.Request(
        names=['robot_description_semantic'])), 8.0)
    return parse_see_center(reply.values[0].string_value)


def main():
    import held_object
    coord = crc.DualArmCoordinator(crc.URDF, velocity=.10, acceleration=.10,
                                   plan_time=8.0, max_plans=4, planning_budget=40.0)
    wait = lambda f, t: coord.wait(f, t)  # noqa: E731
    measured = coord.ready()
    for arm in ('left', 'right'):
        if held_object.held_type(coord.node, wait, arm):
            raise RuntimeError(f'{arm} arm has a held object in MoveIt; empty both first')
    centers = see_center(coord)
    check = Checker(coord)
    started = time.monotonic()
    results, attached = {}, set()
    try:
        for arm in ('left', 'right'):
            peer = 'right' if arm == 'left' else 'left'
            names = d.lc.arm_joints(arm)
            for held in HELD:
                folders = list(crc._preplace_entries(arm, held))
                paths = {}
                for folder in folders:
                    path = d.stored_path(folder, names)
                    if path and len(path) > 1:
                        paths[d.entry_key(folder)] = executed_states(path, names)
                for peer_held in HELD:
                    for side in list(attached):
                        held_object.apply(coord.node, wait, arm=side, remove=True)
                        attached.discard(side)
                    held_object.apply(coord.node, wait, held, arm)
                    held_object.apply(coord.node, wait, peer_held, peer)
                    attached |= {arm, peer}
                    base = dict(measured)
                    base.update(centers[peer])
                    for side in (arm, peer):
                        base[f'{side}_gripper_controller'] = held_object.planning_grip_value(
                            coord.node, wait, side)
                    for key, states in paths.items():
                        row = results.setdefault(key, {'fail_with': []})
                        bad = None
                        for i, q in enumerate(states):
                            state = dict(base)
                            state.update(q)
                            if not check.valid(state):
                                bad = i
                                break
                        if bad is not None:
                            row['fail_with'].append(
                                {'peer_held': peer_held, 'at': round(bad / (len(states) - 1), 2)})
                    print(f'{arm.upper()} {held} x {peer} at see_center holding {peer_held}: '
                          f'{sum(any(f["peer_held"] == peer_held for f in results[k]["fail_with"]) for k in paths)}'
                          f' of {len(paths)} paths hit.', flush=True)
                OUT.write_text(json.dumps(results, indent=1))
    finally:
        coord.stop = False
        for side in attached:
            held_object.apply(coord.node, wait, arm=side, remove=True)
        OUT.write_text(json.dumps(results, indent=1))
    fails = sorted(k for k, r in results.items() if r['fail_with'])
    for key in sorted(results):
        r = results[key]['fail_with']
        print(f'{"FAIL" if r else "OK  "} {key}' + (
            ' (' + ', '.join(f'with {f["peer_held"]} at {f["at"] * 100:.0f} %' for f in r) + ')'
            if r else ''), flush=True)
    print(f'DONE in {time.monotonic() - started:.0f} s; {check.calls} checks; '
          f'{len(fails)} of {len(results)} paths hit the other arm at see_center; {OUT}',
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
