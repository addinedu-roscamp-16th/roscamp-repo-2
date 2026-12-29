# ---- ROS 메시지를 JSON으로 바꾸기 (타입마다 코드를 쓰지 않는다) ----
from __future__ import annotations

import math

from rosidl_runtime_py.convert import message_to_ordereddict

MAX_SKEW_NS = 3600 * 10**9


def sanitize(value):
    """JSON(allow_nan=False)에 그대로 들어가고 PostgreSQL jsonb가 받는 값으로 바꾼다."""
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, str):
        return value.replace("\x00", "�")
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, dict):
        return {k: sanitize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize(v) for v in value]
    if hasattr(value, "tolist"):  # numpy 배열 · 스칼라
        return sanitize(value.tolist())
    if hasattr(value, "typecode"):  # array.array
        return sanitize(value.tolist())
    return value


def to_jsonable(msg) -> dict:
    return sanitize(message_to_ordereddict(msg))


def _stamp_ns(stamp) -> int | None:
    if not isinstance(stamp, dict):
        return None
    sec, nanosec = stamp.get("sec"), stamp.get("nanosec")
    if not isinstance(sec, int) or not isinstance(nanosec, int):
        return None
    return sec * 10**9 + nanosec


def pick_ts(data: dict, recv_ns: int) -> tuple[int, str]:
    """시각 순서: header.stamp -> 맨 위 stamp -> 받은 시각. 0이거나 받은 시각과 1시간 넘게 다르면 받은 시각."""
    header = data.get("header")
    candidates = (
        (_stamp_ns(header.get("stamp")) if isinstance(header, dict) else None, "header"),
        (_stamp_ns(data.get("stamp")), "stamp"),
    )
    for ns, source in candidates:
        if ns is None:
            continue
        if ns == 0 or abs(ns - recv_ns) > MAX_SKEW_NS:
            return recv_ns, "recv"
        return ns, source
    return recv_ns, "recv"
