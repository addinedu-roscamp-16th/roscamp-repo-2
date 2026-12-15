"""Body outline distance used for Nav2-to-avoidance handoff."""

import math

import numpy as np


FOOTPRINT = np.array([
    (.040, .021), (.036, .031), (.029, .056), (-.029, .056),
    (-.049, .049), (-.071, .042), (-.076, .037), (-.076, -.037),
    (-.071, -.042), (-.049, -.049), (-.029, -.056),
    (.029, -.056), (.036, -.031), (.040, -.021),
], dtype=float)


def signed_footprint_distance(points, x=0.0, y=0.0, yaw=0.0, padding=0.0):
    """Signed point-to-body distances; negative values are inside the body."""
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    if len(pts) == 0:
        return np.empty(0, dtype=float)
    c, s = math.cos(yaw), math.sin(yaw)
    dx, dy = pts[:, 0] - x, pts[:, 1] - y
    local = np.column_stack((c * dx + s * dy, -s * dx + c * dy))
    a = FOOTPRINT
    b = np.roll(a, -1, axis=0)
    edge = b - a
    rel = local[:, None, :] - a[None, :, :]
    cross = edge[None, :, 0] * rel[:, :, 1] - edge[None, :, 1] * rel[:, :, 0]
    inside = np.all(cross >= -1e-10, axis=1)
    t = np.clip(np.sum(rel * edge[None, :, :], axis=2) /
                np.sum(edge * edge, axis=1)[None, :], 0.0, 1.0)
    closest = a[None, :, :] + t[:, :, None] * edge[None, :, :]
    distance = np.min(np.linalg.norm(local[:, None, :] - closest, axis=2), axis=1)
    distance[inside] *= -1.0
    return distance - padding
