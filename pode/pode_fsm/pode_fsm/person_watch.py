# ---- 비전 연결(vision_link): 사람 앞 기다리기의 설정값과 순수 계산 ----
from __future__ import annotations

from dataclasses import dataclass

from pode_fsm.geometry import Point, Polyline

# 팀 검출(avoid_node)의 class_id. unknown은 카메라 판단과 짝이 없는 라이다 덩어리
PERSON, ROBOT, OBJECT, UNKNOWN = "person", "robot", "object", "unknown"
KINDS = (PERSON, ROBOT, OBJECT)
# 사람 앞에서만 기다린다. 다른 로봇은 관제 구역 잠금과 다른 로봇 층이 다룬다
WAITS_FOR = (PERSON,)
LOST = ("camera_lost", "scan_lost")  # 검출이 아니라 끊김을 알리는 값


# ---- 설정(기본 꺼짐) ----
@dataclass(frozen=True)
class PersonParams:
    enabled: bool = False
    stop_m: float = 0.65  # 길을 따라 이 안이면 선다
    wait_s: float = 3.0  # 한 상대 앞에서 기다리는 합의 한도
    corridor_m: float = 0.12  # 길에서 옆으로 이 안이면 길 위
    plan_bend_m: float = 0.15  # Nav2 길은 물체를 비켜 그려지므로 폭을 이만큼 넓힌다
    clear_s: float = 0.5  # 이만큼 길 위에 안 보이면 비켰다고 본다
    forget_s: float = 5.0  # 이만큼 안 보인 상대는 잊는다(다시 만나면 처음부터 기다림)
    near_m: float = 0.25  # 이 안에서 다시 보이면 같은 상대
    stale_s: float = 1.0  # 검출이 이만큼 끊기면 지금 동작(라이다만)
    score_min: float = 0.5
    match_m: float = 0.15  # 막은 자리에서 이 안의 검출 종류를 알린다


# ---- 검출 한 개(map 틀) ----
@dataclass(frozen=True)
class Seen:
    kind: str
    x: float
    y: float


# ---- 길 위 여부: 로봇에서 길을 따라 잰 거리, 길 밖이면 None ----
def along_on(line: Polyline, here_s: float, point: Point, corridor_m: float,
             reach_m: float) -> float | None:
    s, off = line.project(point, s_min=here_s)
    along = s - here_s
    if off > corridor_m or along > reach_m:
        return None
    return along
