# ---- 팀 검출(vision/detections) 메시지 읽기. ROS를 import하지 않는다 ----
from __future__ import annotations

import math

from pode_fsm.person_watch import KINDS, LOST, UNKNOWN, Seen


def read(msg, score_min: float) -> list[Seen] | None:
    """Detection3DArray -> 로봇 기준(앞 +x, 왼쪽 +y) Seen 목록. 카메라 · 스캔 끊김을 알리면 None."""
    out = []
    for d in msg.detections:
        if not d.results:
            continue
        h, p = d.results[0].hypothesis, d.bbox.center.position
        if h.class_id in LOST:
            return None
        if not (math.isfinite(p.x) and math.isfinite(p.y)):
            continue
        known = h.class_id in KINDS and h.score >= score_min
        out.append(Seen(h.class_id if known else UNKNOWN, float(p.x), float(p.y)))
    return out


def to_map(items, pose) -> list[Seen]:
    """로봇 기준 자리를 지금 자세로 map에 옮긴다."""
    x0, y0, yaw = pose[:3]
    c, s = math.cos(yaw), math.sin(yaw)
    return [Seen(d.kind, x0 + c * d.x - s * d.y, y0 + s * d.x + c * d.y) for d in items]
