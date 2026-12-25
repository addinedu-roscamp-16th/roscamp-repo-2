# ---- 로봇단 교착 처리에 쓰는 상대 로봇과 후진 거리 계산 ----
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from pode_fsm.geometry import Point, Polyline

# ---- 우선순위와 양보 단계 상수, 상대 로봇(Peer) 자료형 ----
NO_PRIORITY = -1
ARM_KIND = "ARM"
CLEAN_TASK = "CLEAN"  # 관제가 청소 로봇 줄에 넣는 task_type
WAIT, BACKUP, RETRY = "wait", "backup", "retry"


@dataclass(frozen=True)
class Peer:
    name: str
    x: float
    y: float
    priority: int = NO_PRIORITY
    cleaner: bool = False


# ---- 앞을 막는 상대 로봇 찾기와 양보 여부 판정 ----
def peers_from(rows) -> list[Peer]:
    return [Peer(str(r.robot_id), float(r.x), float(r.y),
                 int(getattr(r, "priority", NO_PRIORITY)),
                 getattr(r, "task_type", "") == CLEAN_TASK) for r in rows
            if getattr(r, "kind", "") != ARM_KIND]


def blocking_peer(ahead: Sequence[Point], peers: Iterable[Peer], me: str,
                  near_m: float) -> Peer | None:
    if not ahead:
        return None
    found = [p for p in peers
             if p.name != me and any(math.dist((p.x, p.y), q) <= near_m for q in ahead)]
    if not found:
        return None
    return min(found, key=lambda p: (math.dist((p.x, p.y), ahead[0]), p.name))


def yields_to(me: str, my_priority: int, peer: Peer) -> bool:
    if my_priority < 0 or peer.priority < 0 or my_priority == peer.priority:
        return me < peer.name
    return my_priority < peer.priority


def yields_to_role(me: str, my_priority: int, my_cleaner: bool, peer: Peer) -> bool:
    """yields_to에 앞서 역할을 본다: 청소 로봇은 운반 로봇에게 늘 양보한다.

    우선순위가 없거나(-1) 같으면 yields_to는 이름 순으로 정해 pode1 · pode2가 pode3(청소)에게
    양보하게 된다. 역할이 다르면 우선순위 · 이름을 보지 않는다."""
    if my_cleaner != peer.cleaner:
        return my_cleaner
    return yields_to(me, my_priority, peer)


# ---- 닿기 전 양보(early_yield): 앞길 가까이에서 다가오는 상대 ----
def approaching_peer(line: Polyline, here_s: float, here: Point, me: str, my_priority: int,
                     my_cleaner: bool, peers: Iterable[Peer], earlier: Mapping[str, Point],
                     corridor_m: float, ahead_m: float, close_m: float) -> Peer | None:
    """내가 서서 양보할 상대. 없으면 None.

    line은 지금 달리는 길이고 here_s는 그 위 내 자리다. 상대 중심이 here_s 앞 ahead_m 안(길 따라)에서
    길 가운데 선으로부터 corridor_m 안에 있고, earlier[상대]에서 지금 자리로 오는 사이 내 자리(here)에
    close_m 넘게 다가왔으며, 역할 · 우선순위로 내가 낮은 쪽이면 고른다. 둘 이상이면 길 따라 가까운 것.
    내 옆이나 뒤(길 위로 내 자리에 붙는 점)는 앞이 아니다. 서 있는 상대는 다가오지 않으므로 고르지 않는다."""
    found = []
    for p in peers:
        if p.name == me or p.name not in earlier:
            continue
        s, off = line.project((p.x, p.y), s_min=here_s)
        along = s - here_s
        if along <= 1e-3 or along > ahead_m or off > corridor_m:
            continue
        if math.dist(earlier[p.name], here) - math.dist((p.x, p.y), here) <= close_m:
            continue
        if yields_to_role(me, my_priority, my_cleaner, p):
            found.append((along, p.name, p))
    return min(found)[2] if found else None


# ---- 지나온 궤적으로 곧게 후진할 거리 계산과 궤적 기록 ----
def straight_back_m(trail: Sequence[Point], pose: Sequence[float], max_m: float,
                    lateral_m: float) -> float:
    ux, uy = math.cos(pose[2]), math.sin(pose[2])
    best = 0.0
    for qx, qy in reversed(trail):
        dx, dy = qx - pose[0], qy - pose[1]
        behind = -(dx * ux + dy * uy)
        side = abs(-dx * uy + dy * ux)
        if side > lateral_m:
            break
        if behind < best - lateral_m:
            break
        best = max(best, behind)
        if best >= max_m:
            return max_m
    return max(0.0, min(best, max_m))


def extend_trail(trail: list[Point], here: Sequence[float], step_m: float,
                 keep_m: float) -> float:
    p = (float(here[0]), float(here[1]))
    if trail and math.dist(trail[-1], p) < step_m:
        return 0.0
    gained = math.dist(trail[-1], p) if trail else 0.0
    trail.append(p)
    length = sum(math.dist(a, b) for a, b in zip(trail, trail[1:], strict=False))
    while len(trail) > 2 and length - math.dist(trail[0], trail[1]) >= keep_m:
        length -= math.dist(trail[0], trail[1])
        trail.pop(0)
    return gained
