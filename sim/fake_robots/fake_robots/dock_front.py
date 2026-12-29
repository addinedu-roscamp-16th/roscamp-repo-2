"""도킹 마커 표가 있는 도크(S7-2): 어디서 부른 Dock을 받고 로봇을 어디로 옮기나.

가짜 Pode(fake_pode_node)와 헤드리스 세계(world/apply.py)가 같은 규칙을 쓴다.
"""
from __future__ import annotations

import math

# 도크 자리 · 앞 자리에 섰다고 보는 거리, 마커가 보이는 방향 차이
DOCK_AT_M = 0.05
FRONT_AT_M = 0.05
MARKER_SEEN_RAD = math.radians(15.0)


def dock_node(site, dock_id: str) -> str:
    """Dock 목표(스테이션 이름이나 주차 칸 노드)의 도크 자리 노드."""
    return site.stations[dock_id].dock if dock_id in site.stations else dock_id


def dock_way(site, dock_id: str, x: float, y: float, yaw: float):
    """(옮길 도크 자세, 마커 못 봄). 마커 표가 없거나 이미 도크 자리면 (None, False)."""
    node = dock_node(site, dock_id)
    front = getattr(site, "fronts", {}).get(node)
    if front is None:
        return None, False
    dock, spot = site.nodes[node], site.nodes[front.node]
    if math.dist((x, y), (dock.x, dock.y)) <= DOCK_AT_M:
        return None, False  # 도크 앞 자리를 끈 관제가 도크 자리까지 몰고 왔다
    seen = (math.dist((x, y), (spot.x, spot.y)) <= FRONT_AT_M
            and abs(math.remainder(yaw - front.yaw, math.tau)) <= MARKER_SEEN_RAD)
    if not seen:
        return None, True
    return (dock.x, dock.y, dock.yaw), False
