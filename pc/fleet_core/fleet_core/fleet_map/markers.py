# ---- 도킹 마커 표: 마커 자리와 거리로 도크 자리와 도크 앞 자리 계산 (S7-2 · 3 · 4) ----
from __future__ import annotations

import math
from dataclasses import dataclass

from .model import AT_DOCK, FORK, PARKING, PASS, SHARED, FleetMapError

SIDE, PARK, FRONT = 1, 2, 3  # 마커 ID: 1 측면 도킹, 2 주차(후진), 3 정면 도킹
WALLS = ("east", "west", "north", "south")
DOCK_KINDS = (AT_DOCK, PARKING)
ON_LINE_M = 0.005  # 있는 노드를 앞 자리로 쓸 때 마커 수직선에서 벗어나도 되는 거리
ASIDE_MAX_RAD = math.radians(30.0)  # 앞 자리에서 마커를 비스듬히 볼 수 있는 한계(도킹 노드가 찾는 범위 안)


# 도크 하나: 도킹이 끝나는 자리(dock)와 로봇이 서서 마커를 정면으로 보는 자리(node)
@dataclass(frozen=True)
class Front:
    dock: str
    node: str
    yaw: float           # 앞 자리에서 마커를 보는 방향
    marker: int
    marker_xy: tuple[float, float]
    made: bool           # 앞 자리 노드를 이 표가 만들었다(도킹 전용 자리)


@dataclass(frozen=True)
class _Dist:
    camera_m: float
    wall_m: float
    step_m: float
    approach_m: float
    park_camera_m: float
    reverse_m: float
    front_camera_m: float


# ---- 벽: 벽에서 경기장 안쪽 방향(라디안)과 마커 중심 ----
def _wall(bounds, wall: str, at: float):
    x0, y0, x1, y1 = bounds
    if wall == "east":
        return math.pi, (x1, at)
    if wall == "west":
        return 0.0, (x0, at)
    if wall == "north":
        return -math.pi / 2, (at, y1)
    return math.pi / 2, (at, y0)


def _length(raw: dict, key: str, what: str) -> float:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= value < 1.0:
        raise FleetMapError(f"{what}: {key} must be a length from 0 to 1 m, got {value!r}")
    return float(value)


def _dists(raw: dict) -> _Dist:
    side, park, front = raw.get("side") or {}, raw.get("park") or {}, raw.get("front") or {}
    return _Dist(_length(raw, "camera_m", "dock_markers"),
                 _length(side, "wall_m", "dock_markers side"),
                 _length(side, "step_m", "dock_markers side"),
                 _length(side, "approach_m", "dock_markers side"),
                 _length(park, "camera_m", "dock_markers park"),
                 _length(park, "reverse_m", "dock_markers park"),
                 # 정면(ID 3) 거리는 ID 3 도크가 있을 때만 쓴다(그 전에 기록한 지도는 front가 없다)
                 _length(front, "camera_m", "dock_markers front") if front else math.nan)


# ---- 도킹이 끝나는 자리: 도킹 노드 기본값으로 계산(마커 기준) ----
# ID 1: 카메라~벽 wall_m에서 왼쪽으로 90° 돌아 step_m 간다(이상적 경우 h >= 0)
# ID 2: 카메라~마커 park_camera_m에서 180° 돌아 reverse_m 후진한다
# ID 3: 마커를 본 채 카메라~마커 front_camera_m에서 끝난다(돌지 않음)
def _end_pose(d: _Dist, marker: int, normal: float, mx: float, my: float):
    nx, ny = math.cos(normal), math.sin(normal)
    if marker == SIDE:
        out, tx, ty = d.wall_m + d.camera_m, math.sin(normal), -math.cos(normal)
        return mx + out * nx + d.step_m * tx, my + out * ny + d.step_m * ty, normal - math.pi / 2
    if marker == FRONT:
        _need_front(d)
        out = d.front_camera_m + d.camera_m
        return mx + out * nx, my + out * ny, normal + math.pi
    out = d.park_camera_m + d.camera_m - d.reverse_m
    return mx + out * nx, my + out * ny, normal


# 도킹을 시작할 수 있는 가장 가까운 로봇 중심~마커 거리(앞 자리는 이보다 멀어야 한다)
def _need_front(d: _Dist) -> None:
    if math.isnan(d.front_camera_m):
        raise FleetMapError("dock_markers front: camera_m is needed for an ID 3 dock")


def _start(d: _Dist, marker: int) -> float:
    if marker == FRONT:
        _need_front(d)
    gap = {SIDE: d.approach_m, PARK: d.park_camera_m, FRONT: d.front_camera_m}[marker]
    return gap + d.camera_m


def _wrap(angle: float) -> float:
    return math.remainder(angle, math.tau)


def _deg(angle: float) -> float:
    deg = math.degrees(_wrap(angle))
    return 180.0 if deg <= -180.0 + 1e-9 else deg


# ---- 표 읽기: 더할 노드(이름 -> nodes 항목)와 앞 자리 표 ----
def read_dock_markers(raw, bounds, zone_of) -> tuple[dict, dict[str, Front]]:
    """zone_of(x, y) -> (구역 이름, 구역 종류). 표가 없으면 ({}, {})."""
    if raw is None:
        return {}, {}
    if not isinstance(raw, dict) or not isinstance(raw.get("docks"), dict) or not raw["docks"]:
        raise FleetMapError("dock_markers needs distances and a docks table")
    d = _dists(raw)
    add: dict[str, dict] = {}
    fronts: dict[str, Front] = {}
    for name, entry in raw["docks"].items():
        what = f"dock_markers {name}"
        name = str(name)
        if not isinstance(entry, dict):
            raise FleetMapError(f"{what}: needs id, wall, kind, at and front")
        marker, wall, kind = entry.get("id"), entry.get("wall"), entry.get("kind")
        if marker not in (SIDE, PARK, FRONT):
            raise FleetMapError(f"{what}: id must be {SIDE} (side), {PARK} (parking) or {FRONT} (front)")
        if wall not in WALLS:
            raise FleetMapError(f"{what}: wall must be one of {WALLS}, got {wall!r}")
        if kind not in DOCK_KINDS:
            raise FleetMapError(f"{what}: kind must be one of {DOCK_KINDS}, got {kind!r}")
        at = entry.get("at")
        if isinstance(at, bool) or not isinstance(at, (int, float)):
            raise FleetMapError(f"{what}: at must be the marker centre along the wall")
        normal, (mx, my) = _wall(bounds, wall, float(at))
        x, y, yaw = _end_pose(d, marker, normal, mx, my)
        add[name] = {"x": round(x, 4), "y": round(y, 4), "kind": kind,
                     "yaw_deg": _deg(yaw)}
        front = entry.get("front")
        if not isinstance(front, str) or not front or front == name:
            raise FleetMapError(f"{what}: front must name the spot in front of the marker")
        start = _start(d, marker)
        facing = _wrap(normal + math.pi)
        if "front_m" in entry:
            gap = _length(entry, "front_m", what)
            fx, fy = mx + gap * math.cos(normal), my + gap * math.sin(normal)
            if "front_at" in entry:
                # 마커 정면이 아닌 앞 자리: 벽을 따라 front_at인 곳에 서서 마커 중심을 본다
                beside = entry["front_at"]
                if isinstance(beside, bool) or not isinstance(beside, (int, float)):
                    raise FleetMapError(f"{what}: front_at must be the front spot along the wall")
                _, (ox, oy) = _wall(bounds, wall, float(beside))
                fx, fy = ox + gap * math.cos(normal), oy + gap * math.sin(normal)
                facing = math.atan2(my - fy, mx - fx)
                if abs(_wrap(facing - normal - math.pi)) > ASIDE_MAX_RAD:
                    raise FleetMapError(f"{what}: front_at {beside} turns the robot more than "
                                        f"{math.degrees(ASIDE_MAX_RAD):.0f} deg off the marker normal")
                # 측면 도킹은 늘 왼쪽으로 돈다: 앞 자리가 끝 자세 쪽에 있으면 도킹 노드가 반대로 돈다
                if marker == SIDE and (fx - mx) * math.cos(yaw) + (fy - my) * math.sin(yaw) > 1e-9:
                    raise FleetMapError(f"{what}: front_at {beside} is on the wrong side of the marker, "
                                        "the side dock would turn the other way")
            zone, zone_kind = zone_of(fx, fy)
            if not zone:
                raise FleetMapError(f"{what}: front {front} at ({fx:.3f}, {fy:.3f}) is in no zone")
            add[front] = {"x": round(fx, 4), "y": round(fy, 4),
                          "kind": FORK if zone_kind == SHARED else PASS,
                          "yaw_deg": _deg(facing)}
        elif "front_at" in entry:
            raise FleetMapError(f"{what}: front_at needs front_m")
        else:
            gap = None  # 있는 노드: nodes를 읽은 뒤 check_fronts가 자리를 본다
        if gap is not None and gap < start - 1e-9:
            raise FleetMapError(f"{what}: front_m {gap} is closer than the docking start "
                                f"{start:.3f} m (approach plus camera)")
        fronts[name] = Front(name, front, facing, marker, (mx, my), gap is not None)
    clash = sorted(set(add) & {f.node for f in fronts.values() if not f.made})
    if clash:
        raise FleetMapError(f"dock_markers: {clash} is both a made node and a front to reuse")
    return add, fronts


# ---- 있는 노드를 앞 자리로 쓸 때: 마커 수직선 위, 도킹 시작 거리보다 멀다 ----
def check_fronts(fronts: dict[str, Front], nodes: dict, raw: dict | None) -> None:
    if not fronts:
        return
    d = _dists(raw)
    for front in fronts.values():
        if front.made:
            continue
        if front.node not in nodes:
            raise FleetMapError(f"dock_markers {front.dock}: front {front.node} is not a node")
        node = nodes[front.node]
        mx, my = front.marker_xy
        normal = _wrap(front.yaw + math.pi)
        dx, dy = node.x - mx, node.y - my
        along = dx * math.cos(normal) + dy * math.sin(normal)
        aside = -dx * math.sin(normal) + dy * math.cos(normal)
        start = _start(d, front.marker)
        if abs(aside) > ON_LINE_M:
            raise FleetMapError(f"dock_markers {front.dock}: front {front.node} is {aside:.3f} m "
                                "off the line straight out of the marker")
        if along < start - 1e-9:
            raise FleetMapError(f"dock_markers {front.dock}: front {front.node} is {along:.3f} m "
                                f"from the wall, closer than the docking start {start:.3f} m")
