"""12-09 user: an object whose open finger would land on a neighbour goes last.

Finger (measured, not URDF): 8 mm thick along the closing axis, 15 mm wide along the
object's long axis; fingers open 50 mm (inner faces), so each finger centre is
50 / 2 + 8 / 2 = 29 mm from the object centre along the closing axis.
mnms is not checked (12-10 user: big enough, it is gripped anyway); it still counts
as a neighbour. Footprints: centre, long yaw and estimated_footprint_mm per object.
"""
import cv2
import numpy as np

FINGER_THICK_MM = 8.0
FINGER_WIDTH_MM = 15.0
FINGER_OPEN_MM = 50.0
SKIP_CLASSES = ('mnms',)
DEFAULT_FOOTPRINT_MM = (90.0, 35.0)     # same fallback as the top-down map


def _rect(centre, long_yaw_deg, length, width):
    yaw = np.deg2rad(long_yaw_deg)
    u = np.array([np.cos(yaw), np.sin(yaw)])
    v = np.array([-u[1], u[0]])
    return np.array([centre + a * length / 2 * u + b * width / 2 * v
                     for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))], np.float32)


def footprint(obj):
    length, width = (obj.get('estimated_footprint_mm') or DEFAULT_FOOTPRINT_MM)[:2]
    return _rect(np.asarray(obj['center_xyz_mm'][:2], float),
                 float(obj['object_long_yaw_deg']), float(length), float(width))


def fingers(obj):
    centre = np.asarray(obj['center_xyz_mm'][:2], float)
    long_yaw = float(obj['object_long_yaw_deg'])
    yaw = np.deg2rad(long_yaw + 90.0)          # closing axis
    w = np.array([np.cos(yaw), np.sin(yaw)])
    offset = FINGER_OPEN_MM / 2 + FINGER_THICK_MM / 2
    # length along the long axis = finger width, width along the closing axis = thickness
    return [_rect(centre + s * offset * w, long_yaw, FINGER_WIDTH_MM, FINGER_THICK_MM)
            for s in (1, -1)]


def _overlap(a, b):
    area, _ = cv2.intersectConvexConvex(a, b)
    return area > 0.0


def blocked_by(obj, others):
    """IDs of neighbours a finger of obj overlaps ([] for mnms)."""
    if obj.get('class_name') in SKIP_CLASSES:
        return []
    hits = []
    for other in others:
        if other['id'] == obj['id']:
            continue
        shape = footprint(other)
        if any(_overlap(finger, shape) for finger in fingers(obj)):
            hits.append(other['id'])
    return hits


def mark(objects):
    """Set obj['finger_blocked'] on every object (all scanned objects are neighbours)."""
    for obj in objects:
        hits = blocked_by(obj, objects)
        obj['finger_blocked'] = bool(hits)
        if hits:
            print(f'FINGER CLEARANCE {obj["id"]}: finger on {hits} -> picked last', flush=True)
    return objects
