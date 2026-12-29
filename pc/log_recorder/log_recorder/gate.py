"""상태 토픽 거르기: 값이 바뀔 때와 1초마다 한 번. ROS 없이 동작한다.

(/rosout 수준 거르기는 node.py가 구독 · 콜백에서 한다.)
"""
import json
import threading

STATE_PERIOD_S = 1.0


def _strip_stamp(value):
    if isinstance(value, dict):
        return {k: _strip_stamp(v) for k, v in value.items() if k != "stamp"}
    if isinstance(value, list):
        return [_strip_stamp(v) for v in value]
    return value


def fingerprint(data: dict) -> str:
    """깊이와 상관없이 "stamp" 키를 뺀 뒤 정렬된 JSON 문자열로 만든다."""
    return json.dumps(_strip_stamp(data), sort_keys=True, default=str)


CHANGED = "changed"  # 값이 바뀜(처음 받은 값 포함): 하나도 덮이면 안 됨
PERIOD = "period"    # 같은 값, 1초 주기 통과: 토픽별 한 칸이면 됨


class StateGate:
    """토픽별로 마지막 저장한 값과 시각을 기억한다.

    admit은 저장할 이유("changed" | "period")를, 거를 때는 None을 돌려준다.
    """

    def __init__(self, period_s: float = STATE_PERIOD_S):
        self._period_s = period_s
        self._last: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def admit(self, topic: str, data: dict, now_s: float) -> str | None:
        fp = fingerprint(data)
        with self._lock:
            prev = self._last.get(topic)
            if prev is None or prev[0] != fp:
                reason = CHANGED
            elif now_s - prev[1] >= self._period_s:
                reason = PERIOD
            else:
                return None
            self._last[topic] = (fp, now_s)
            return reason
