"""Pure helpers of the three-zone scan (sam_multi_scan.py); no robot, no ROS."""
import numpy as np

ZONES = ('center', 'left', 'right')
SAME_BAR_MM = 30.0   # 11-27 / 11-28 user decision


def merge_zone_objects(by_zone, same_mm=SAME_BAR_MM):
    """Zone results -> one list. Centre first; a later zone's object of the same class
    whose XY centre is within same_mm of a kept one is dropped. Returns (kept, dropped)."""
    kept, dropped = [], []
    for zone in ZONES:
        for obj in by_zone.get(zone, ()):
            xy = np.asarray(obj['center_xyz_mm'][:2], float)
            twin = next((k for k in kept if k.get('class_name') == obj.get('class_name') and
                         np.linalg.norm(np.asarray(k['center_xyz_mm'][:2], float) - xy) < same_mm),
                        None)
            if twin is None:
                kept.append(obj)
            else:
                dropped.append((obj['id'], twin['id']))
    return kept, dropped


def zone_rank(obj, arm):
    """0 centre, 1 the arm's own zone, 2 the other zone (helping)."""
    zone = obj.get('zone', 'center')
    return 0 if zone == 'center' else (1 if zone == arm else 2)


def order_by_zone(objects, assignments, bases):
    """Each turn: lowest zone rank, then the object most on that arm's side
    (the old _order_by_side score)."""
    remaining, queue = list(objects), []
    for arm in assignments:
        if not remaining:
            break
        other = 'left' if arm == 'right' else 'right'

        def key(obj):
            xy = np.asarray(obj['center_xyz_mm'][:2], float)
            side = np.linalg.norm(xy - bases[arm]) - np.linalg.norm(xy - bases[other])
            return zone_rank(obj, arm), side
        best = min(remaining, key=key)
        remaining.remove(best)
        queue.append(dict(best, assigned_arm=arm))
    return queue
