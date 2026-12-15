"""Conservative local path precheck for the Gazebo LiDAR avoidance demo.

The result is permission to TRY the existing short-step controller, never a
command to drive the path returned by this search. Unknown geometry fails shut.
"""

import heapq
import math

import cv2
import numpy as np


# Exact local_costmap outline from pode_nav_config/params/nav2_params.yaml.
FOOTPRINT = np.array([
    (.040, .021), (.036, .031), (.029, .056), (-.029, .056),
    (-.049, .049), (-.071, .042), (-.076, .037), (-.076, -.037),
    (-.071, -.042), (-.049, -.049), (-.029, -.056),
    (.029, -.056), (.036, -.031), (.040, -.021),
], dtype=float)
REAR_EXTENT_M = .076
GRID_M = .005
HEADING_STEPS = 36  # 10 degrees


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


def _pose_offsets(yaw, padding, resolution):
    radius = 40
    center = np.array([radius, radius])
    c, s = math.cos(yaw), math.sin(yaw)
    rotation = np.array([[c, -s], [s, c]])
    vertices = FOOTPRINT @ rotation.T
    pixels = np.rint(vertices / resolution + center).astype(np.int32)
    mask = np.zeros((2 * radius + 1, 2 * radius + 1), np.uint8)
    cv2.fillPoly(mask, [pixels], 1)
    if padding > 0:
        cell_radius = math.ceil(padding / resolution)
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (2 * cell_radius + 1, 2 * cell_radius + 1))
        mask = cv2.dilate(mask, kernel)
    return np.argwhere(mask) - center


def _grid_from_map(info, cells, obstacle_points, lidar_xy, hidden_depth):
    if abs(info.origin.orientation.z) > 1e-5 or abs(info.origin.orientation.w - 1.0) > 1e-5:
        return None
    resolution = float(info.resolution)
    factor = round(resolution / GRID_M)
    if resolution > .02 or factor < 1 or abs(factor * GRID_M - resolution) > 1e-6:
        return None
    occupied = np.repeat(np.repeat(np.asarray(cells) != 0, factor, axis=0),
                         factor, axis=1).astype(np.uint8)
    ox, oy = info.origin.position.x, info.origin.position.y
    def pixel(x, y):
        return (round((x - ox) / GRID_M - .5),
                round((y - oy) / GRID_M - .5))
    lx, ly = lidar_xy
    polygon = []
    for px, py in obstacle_points:
        polygon.append(pixel(px, py))
        angle = math.atan2(py - ly, px - lx)
        polygon.append(pixel(px + hidden_depth * math.cos(angle),
                             py + hidden_depth * math.sin(angle)))
    if len(polygon) < 3:
        return None
    hull = cv2.convexHull(np.asarray(polygon, dtype=np.int32))
    cv2.fillConvexPoly(occupied, hull, 1)
    return occupied, pixel


def local_route_exists(info, cells, lidar_pose, obstacle_points, *,
                       clearance_m=.015, lateral_m=.10, max_forward_m=.65,
                       max_path_m=.80, hidden_depth_m=.07):
    """Find a path past an observed box within a local travel envelope.

    Returns (exists, reason, expanded). The world map and LiDAR cluster must
    describe the same fixed scene. Zone and peer permissions are checked by
    the ROS adapter before calling this function.
    """
    lx, ly, lidar_yaw = lidar_pose
    base_yaw = math.atan2(math.sin(lidar_yaw - math.pi),
                          math.cos(lidar_yaw - math.pi))
    bx = lx + .017 * math.cos(base_yaw)
    by = ly + .017 * math.sin(base_yaw)
    grid = _grid_from_map(info, cells, obstacle_points, (lx, ly), hidden_depth_m)
    if grid is None:
        return False, 'MAP_OR_OBSTACLE_UNKNOWN', 0
    occupied, pixel = grid
    height, width = occupied.shape
    start_c, start_r = pixel(bx, by)
    start_heading = round(base_yaw / (2 * math.pi / HEADING_STEPS)) % HEADING_STEPS
    start = (start_r, start_c, start_heading)
    cos0, sin0 = math.cos(base_yaw), math.sin(base_yaw)
    projections = [(cos0 * (x - bx) + sin0 * (y - by),
                    -sin0 * (x - bx) + cos0 * (y - by))
                   for x, y in obstacle_points]
    far_side = max(p[0] for p in projections) + hidden_depth_m
    required_forward = max(.30, far_side + REAR_EXTENT_M + clearance_m)
    if required_forward > max_forward_m:
        return False, 'OUTSIDE_LOCAL_ENVELOPE', 0

    offsets = [_pose_offsets(k * 2 * math.pi / HEADING_STEPS,
                             clearance_m, GRID_M) for k in range(HEADING_STEPS)]
    cache = {}
    def valid(state):
        if state in cache:
            return cache[state]
        r, c, k = state
        points = offsets[k]
        rr, cc = r + points[:, 0], c + points[:, 1]
        ok = bool(np.all((rr >= 0) & (rr < height) & (cc >= 0) & (cc < width)))
        if ok:
            ok = not bool(np.any(occupied[rr, cc]))
        if ok:
            x = info.origin.position.x + (c + .5) * GRID_M
            y = info.origin.position.y + (r + .5) * GRID_M
            lateral = -sin0 * (x - bx) + cos0 * (y - by)
            forward = cos0 * (x - bx) + sin0 * (y - by)
            ok = abs(lateral) <= lateral_m and -.12 <= forward <= max_forward_m
        cache[state] = ok
        return ok
    if not valid(start):
        return False, 'START_CLEARANCE', 0

    frontier = [(0.0, start)]
    cost = {start: 0.0}
    expanded = 0
    while frontier and expanded < 60000:
        _, state = heapq.heappop(frontier)
        expanded += 1
        r, c, k = state
        x = info.origin.position.x + (c + .5) * GRID_M
        y = info.origin.position.y + (r + .5) * GRID_M
        forward = cos0 * (x - bx) + sin0 * (y - by)
        heading_error = min((k - start_heading) % HEADING_STEPS,
                            (start_heading - k) % HEADING_STEPS)
        if forward >= required_forward and heading_error <= 1:
            return True, 'LOCAL_PATH', expanded
        yaw = k * 2 * math.pi / HEADING_STEPS
        # 1 cm forward/backward or 10 degree in-place rotation.
        dc = round(2 * math.cos(yaw))
        dr = round(2 * math.sin(yaw))
        neighbors = [(r, c, (k + 1) % HEADING_STEPS, .008),
                     (r, c, (k - 1) % HEADING_STEPS, .008),
                     (r + dr, c + dc, k, .010),
                     (r - dr, c - dc, k, .012)]
        for rr, cc, kk, step_cost in neighbors:
            other = (rr, cc, kk)
            if other == state or not valid(other):
                continue
            new_cost = cost[state] + step_cost
            if new_cost > max_path_m or new_cost >= cost.get(other, math.inf):
                continue
            cost[other] = new_cost
            heuristic = max(0.0, required_forward - forward)
            heapq.heappush(frontier, (new_cost + heuristic, other))
    return False, ('SEARCH_LIMIT' if frontier else 'NO_LOCAL_PATH'), expanded
