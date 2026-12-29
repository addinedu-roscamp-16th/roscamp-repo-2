"""본문 나누기와 줄 검사 (CL-12). 표준 라이브러리만 쓴다.

보내는 도구도 한도 상수(MAX_LINES · MAX_BODY)를 가져가므로
fastapi · psycopg · uvicorn을 가져오지 않는다.
"""
import json
import math
from datetime import datetime, timedelta

MAX_BODY = 1_048_576        # 본문 바이트
MAX_LINES = 1000            # 한 요청의 줄 수
MAX_LINE = 4096             # 한 줄 바이트(줄바꿈 뺀 길이)
TEXT_MAX = 200              # 글자 칸 글자 수
TS_PAST = timedelta(days=15)
TS_FUTURE = timedelta(days=1)
INT32_MAX = 2**31 - 1
INT64_MAX = 2**63 - 1

FIELDS = ("v", "ts", "seq", "host", "node", "boot_id", "up_s", "system_mode",
          "kind", "side", "name", "target", "ref", "attempt", "phase",
          "result", "reason", "ms", "limit_ms")

_TEXT_FIELDS = frozenset((
    "host", "node", "boot_id", "system_mode", "kind", "side", "name",
    "target", "ref", "phase", "result", "reason"))
_ENUMS = {
    "system_mode": ("NORMAL", "TEST", "UNKNOWN"),
    "kind": ("srv",),
    "side": ("client", "server"),
}


class BodyError(Exception):
    """본문 전체를 거절하는 사유. reason은 응답에 그대로 나간다."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def split_body(body: bytes) -> list[bytes]:
    """본문을 줄(바이트, `\\n` 뺀 것)로 나눈다. 모양이 틀리면 BodyError."""
    if not body:
        raise BodyError("empty")
    try:
        body.decode("utf-8")
    except UnicodeDecodeError:
        raise BodyError("utf8") from None
    if not body.endswith(b"\n"):
        raise BodyError("no_newline")
    lines = body[:-1].split(b"\n")
    if len(lines) > MAX_LINES:
        raise BodyError("too_many_lines")
    return lines


def _reject_constant(name):
    raise ValueError(f"NaN/Infinity 거절: {name}")


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _check_field(name: str, val):
    """칸 하나를 검사한다. 통과하면 None, 아니면 사유."""
    if name == "v":
        if not _is_int(val):
            return "type:v"
        return None if val == 1 else "range:v"
    if name == "seq":
        if not _is_int(val):
            return "type:seq"
        return None if 1 <= val <= INT64_MAX else "range:seq"
    if name == "attempt":
        if val is None:
            return None
        if not _is_int(val):
            return "type:attempt"
        return None if 1 <= val <= INT32_MAX else "range:attempt"
    if name == "limit_ms":
        if not _is_int(val):
            return "type:limit_ms"
        return None if 0 <= val <= INT32_MAX else "range:limit_ms"
    if name in ("up_s", "ms"):
        if val is None:
            return None
        if not _is_num(val):
            return f"type:{name}"
        try:
            finite = math.isfinite(val)
        except OverflowError:       # float로 못 바꾸는 큰 정수
            finite = False
        if not finite:
            return f"range:{name}"
        if name == "ms" and val < 0:
            return "range:ms"
        return None
    if name in _TEXT_FIELDS:
        if val is None and name == "ref":
            return None
        if not isinstance(val, str):
            return f"type:{name}"
        if "\x00" in val:
            return f"nul:{name}"
        if len(val) > TEXT_MAX:
            return f"range:{name}"
        try:
            val.encode("utf-8")
        except UnicodeEncodeError:  # 짝 없는 서로게이트는 DB에 넣을 수 없다
            return f"range:{name}"
        if name in _ENUMS and val not in _ENUMS[name]:
            return f"range:{name}"
        return None
    return None


def check_line(raw: bytes, now: datetime) -> tuple[dict | None, str | None]:
    """한 줄을 검사한다. 통과하면 (row, None), 아니면 (None, 사유).

    칸은 FIELDS 순서로 검사하고 처음 걸린 사유를 돌려준다.
    row의 ts는 시간대가 있는 datetime이다.
    """
    if len(raw) > MAX_LINE:
        return None, "too_long"
    try:
        obj = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return None, "json"
    if not isinstance(obj, dict):
        return None, "fields"
    if obj.get("kind") == "header":
        return None, "header"
    if set(obj) != set(FIELDS):
        return None, "fields"
    row = {}
    for name in FIELDS:
        val = obj[name]
        if name == "ts":
            if not isinstance(val, str):
                return None, "type:ts"
            try:
                ts = datetime.fromisoformat(val)
            except ValueError:
                return None, "ts_format"
            if ts.tzinfo is None:
                return None, "ts_format"
            if not (now - TS_PAST <= ts <= now + TS_FUTURE):
                return None, "ts_range"
            row[name] = ts
            continue
        why = _check_field(name, val)
        if why:
            return None, why
        row[name] = val
    return row, None
