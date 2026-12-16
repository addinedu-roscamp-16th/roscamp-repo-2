#!/usr/bin/env python3
"""12-16 user (나): how far the other arm's B return must be before this arm's B enter starts.

One arm (Y) runs a stored see_center -> pre_place path (B enter, holding its object) while
the other arm (X) runs one of its own stored paths reversed (B return, gripper empty).
Progress of a path = share of its joint travel (0..1, STEPS samples). For a lead L, Y at
progress p is checked against X at p + L within +-TOLERANCE (12-16 user: +-10 %); the
smallest L for which every sample pair is collision-free is stored (null: none, Y waits
for the whole return). 12-16 diag: same progress collides at 35-55 % (the paths cross),
a lead of ~60 % was clear.

Paths whose samples are all within GROUP_DEG of each other are checked once (Y: same held
object too). MoveIt check with the execution padding (no planning margin); one request at a
time, a lost reply is resent after RESEND_S. Plan only: no arm goal is sent.
Run with the PC system up and the pick app OFF, both grippers empty in MoveIt.
Result: preplace_cache/b_leads.json ({"<Y>_enter": {Y entry: {X entry: lead|null}}}),
written after every Y group; a rerun skips what is already in it (resume after Ctrl-C).

  python3 check_b_pairs.py
"""
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_case_dual as d  # noqa: E402

crc = d.crc
STEPS = 20          # progress 0, 0.05, ... 1
TOLERANCE = 2       # samples: +-10 % (12-16 user)
GROUP_DEG = 3.0
RESEND_S = 0.5
LEADS_FILE = d.crc.PREPLACE_CACHE / 'b_leads.json'   # 12-16: no longer read at run time


def entries(arm):
    """[(key, held type, sampled own-arm joint dicts)] for every stored path of this arm."""
    names = d.lc.arm_joints(arm)
    rows = []
    for base in sorted(crc.PREPLACE_CACHE.glob(f'{arm}_*')):
        held = base.name[len(arm) + 1:]
        for folder in crc._preplace_entries(arm, held):
            path = d.stored_path(folder, names)
            if path and len(path) > 1:
                rows.append((d.entry_key(folder), held,
                             [d.at_progress(path, names, k / STEPS) for k in range(STEPS + 1)]))
    return rows


def groups(rows, names, by_held):
    """[[representative samples, held, [keys]]]: all samples within GROUP_DEG."""
    out = []
    for key, held, samples in rows:
        for group in out:
            if ((not by_held or group[1] == held) and
                    max(abs(math.degrees(a[n] - b[n]))
                        for a, b in zip(samples, group[0]) for n in names) <= GROUP_DEG):
                group[2].append(key)
                break
        else:
            out.append([samples, held, [key]])
    return out


class Checker:
    def __init__(self, coord):
        from moveit_msgs.srv import GetStateValidity
        self.coord, self.srv, self.calls, self.resent = coord, GetStateValidity, 0, 0

    def valid(self, values):
        req = self.srv.Request()
        req.robot_state = self.coord.robot_state(values)
        while True:
            future = self.coord.validity.call_async(req)
            end = time.monotonic() + RESEND_S
            while not future.done() and time.monotonic() < end:
                self.coord.spin()
                if self.coord.stop:
                    raise KeyboardInterrupt
            if future.done() and future.result() is not None:
                self.calls += 1
                return future.result().valid
            future.cancel()
            self.resent += 1


def lead_for(check, enter, back, base, arm, grip):
    """Smallest lead (samples) clear for all of Y's path, or None. Binary search, then the
    found lead is the one fully checked (a larger lead is assumed no worse)."""
    cache = {}

    def clear(i, j):
        if (i, j) not in cache:
            state = dict(base)
            state.update(enter[i])
            state.update(back[j])
            state[f'{arm}_gripper_controller'] = grip
            cache[(i, j)] = check.valid(state)
        return cache[(i, j)]

    def passes(lead):
        for i in range(STEPS + 1):
            for j in range(i + lead - TOLERANCE, i + lead + TOLERANCE + 1):
                if not clear(i, max(0, min(STEPS, j))):
                    return False
        return True

    if not passes(STEPS):
        return None
    low, high = 0, STEPS                 # passes(high) is True
    while low < high:
        mid = (low + high) // 2
        if passes(mid):
            high = mid
        else:
            low = mid + 1
    return high


def main():
    import held_object
    coord = crc.DualArmCoordinator(crc.URDF, velocity=.10, acceleration=.10,
                                   plan_time=8.0, max_plans=4, planning_budget=40.0)
    wait = lambda f, t: coord.wait(f, t)
    results = json.loads(LEADS_FILE.read_text()) if LEADS_FILE.is_file() else {}
    started = time.monotonic()
    measured = coord.ready()
    for arm in ('left', 'right'):
        if held_object.held_type(coord.node, wait, arm):
            raise RuntimeError(f'{arm} arm has a held object in MoveIt; empty both first')
    check = Checker(coord)
    plan = {}
    for arm in ('left', 'right'):
        peer = crc.other(arm)
        plan[arm] = (groups(entries(arm), d.lc.arm_joints(arm), True),
                     groups(entries(peer), d.lc.arm_joints(peer), False))
    total = sum(len(e) * len(r) for e, r in plan.values())
    print(f'groups: left enter {len(plan["left"][0])} x right return {len(plan["left"][1])}, '
          f'right enter {len(plan["right"][0])} x left return {len(plan["right"][1])}; '
          f'{total} pairs, {STEPS + 1} samples per path, tolerance +-{TOLERANCE * 5} %',
          flush=True)
    done = 0
    held_now = None
    try:
        for arm in ('left', 'right'):              # arm = Y (B enter), peer = X (B return)
            table = results.setdefault(f'{arm}_enter', {})
            enters, returns = plan[arm]
            for samples, held, keys in sorted(enters, key=lambda g: g[1]):
                if held_now != (arm, held):
                    if held_now:
                        held_object.apply(coord.node, wait, arm=held_now[0], remove=True)
                    held_object.apply(coord.node, wait, held, arm)
                    held_now = (arm, held)
                    grip = held_object.planning_grip_value(coord.node, wait, arm)
                leads = []
                for back_samples, _, peer_keys in returns:
                    done += 1
                    if peer_keys[0] in table.get(keys[0], {}):
                        leads.append(table[keys[0]][peer_keys[0]])
                        continue
                    lead = lead_for(check, samples, back_samples[::-1], measured, arm, grip)
                    value = None if lead is None else lead / STEPS
                    leads.append(value)
                    for key in keys:
                        row = table.setdefault(key, {})
                        for peer_key in peer_keys:
                            row[peer_key] = value
                LEADS_FILE.write_text(json.dumps(results, indent=1))
                spent = time.monotonic() - started
                ok = [x for x in leads if x is not None]
                print(f'{arm} enter {keys[0]} (+{len(keys) - 1} alike): lead '
                      f'{min(ok) * 100:.0f}-{max(ok) * 100:.0f} %' if ok else
                      f'{arm} enter {keys[0]} (+{len(keys) - 1} alike): no lead clears it',
                      f'| {done}/{total} pairs, {check.calls} checks, {check.resent} resent, '
                      f'{spent:.0f} s, ~{spent / done * (total - done):.0f} s left', flush=True)
    finally:
        coord.stop = False          # 12-16: Ctrl-C must not leave the held object attached
        if held_now:
            held_object.apply(coord.node, wait, arm=held_now[0], remove=True)
        LEADS_FILE.write_text(json.dumps(results, indent=1))
        print(f'DONE in {time.monotonic() - started:.0f} s; {LEADS_FILE}', flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print('INTERRUPTED; rerun to continue (done pairs are kept).', flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f'ERROR {type(exc).__name__}: {exc}', flush=True)
        raise SystemExit(1)
